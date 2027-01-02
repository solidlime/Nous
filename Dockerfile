# Multi-stage build for Nous with FastMCP - Optimized
# Frontend build stage: Vite + Preact + TypeScript -> nous/api/http/static-next/
FROM node:24-slim AS frontend-builder

WORKDIR /build-ui
COPY package.json package-lock.json vitest.config.js ./
RUN npm ci
COPY frontend/ ./frontend/
RUN npm run build:ui

# Build stage: Install dependencies
FROM python:3.12-slim AS builder

WORKDIR /build

# Build dependencies not needed for AMD64 (pre-built manylinux wheels).
# For ARM64, install gcc/g++ if sudachipy fails to build:
#   RUN apt-get update && apt-get install -y --no-install-recommends gcc g++

# Copy requirements (production-only — dev tools live in pyproject.toml [dependency-groups].dev)
COPY requirements-prod.txt ./

# Install Python dependencies (ONNX Runtime replaces PyTorch — no torch needed)
# setuptools first: `--no-build-isolation` means sdist deps (e.g. langdetect) build
# against the builder env, and python:3.12-slim no longer ships setuptools.
RUN pip install --no-cache-dir setuptools && \
    pip install --no-cache-dir --no-build-isolation -r requirements-prod.txt

# Runtime stage: Copy only necessary files
FROM python:3.12-slim

# ビルドした版。docker.yml が `NOUS_BUILD_SHA=${{ github.sha }}` を渡す。
# 既定を残すのは、ローカルビルドや build-arg 無しの経路を壊さないため。
ARG NOUS_BUILD_SHA=unknown

ENV APP_HOME=/app \
    NOUS_DATA_ROOT=/data \
    HF_HOME=/data/cache/huggingface \
    PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8 \
    TZ=UTC \
    NOUS_BUILD_SHA=${NOUS_BUILD_SHA}

# Set working directory
WORKDIR ${APP_HOME}

# Install only runtime dependencies (curl for healthcheck, tzdata for timezone)
# git: S6-4 の開発ワーカーが正本 repo を読み、manager が add/commit/diff/merge を実行する
# （計画書 12.5.3）。これが無いと承認キューは何も承認できない。
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    curl \
    git \
    tzdata \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

# Chromium: 共有ブラウザ（S6-6 / ゲートG2）。steel-browser は「非rootで sandbox」を
# 満たせず不合格（plans/2026-12-02-s6-6-shared-browser.md）。常駐サービスを増やさない
# ため、lease を取ったときにこのバイナリを直接起こす。
# --no-sandbox でしか動かないのはホストのカーネルが user namespace を無効にしている
# ため（NAS の 4.4.302+、root でも非root でも unshare -U が EINVAL）。
# fonts-noto-cjk は日本語ページの描画に要る（無いと豆腐になる）。
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    chromium \
    fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

# jj: S6-4 の VCS の正本（計画書 17.9）。git はその出口として残るが、
# ワーカーの workspace と diff の凍結は jj で行う（plans/2026-12-01-s6-4-jj-adoption.md）。
# musl の単体バイナリなので追加のランタイムは要らない。git は jj の要件
# （2.42 以上）を満たす版が apt で入る（trixie は 2.47）。
# pipefail: curl が落ちても tar が空を展開して「成功」するのを防ぐ（Node と同じ理由）。
# メンバ名は ``./jj``: tarball にディレクトリ階層は無く（中身は ./  ./LICENSE ./jj ./README.md）、
# ``jj`` を指定すると "tar: jj: Not found in archive" で落ちる——実測。
ARG JJ_VERSION=0.47.1
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN curl -fsSL "https://github.com/jj-vcs/jj/releases/download/v${JJ_VERSION}/jj-v${JJ_VERSION}-x86_64-unknown-linux-musl.tar.gz" \
    | tar -xz --strip-components=1 -C /usr/local/bin ./jj \
    && jj --version
SHELL ["/bin/sh", "-c"]

# Pi を動かすための Node。pi-coding-agent の engines は >=22.19.0。
# 本番イメージは python:3.12-slim ベースなので、Node は公式 tarball を展開する
# （nodesource の apt リポジトリを足すと Debian の版と衝突しやすい）。
# .tar.xz は xz-utils の入っていない slim で tar が落ちる(CI 実測: "xz: Cannot exec")ので .tar.gz を使う。
ARG NODE_VERSION=24.11.0
# pipefail: curl が落ちても tar が空を展開して「成功」するのを防ぐ。
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN curl -fsSL https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.gz \
    | tar -xz --strip-components=1 -C /usr/local \
    && node --version && npm --version
SHELL ["/bin/sh", "-c"]

# Pi 本体。バージョンは固定する（latest を追わない）。
# 本番で動かす Pi と CI が検証する Pi を一致させるため、タグ指定を必須にし、
# 変えるときはこの 1 行だけを変える。
ARG PI_VERSION=1.7.0
RUN npm install -g --omit=dev @earendil-works/pi-coding-agent@${PI_VERSION} \
    && pi --version \
    && npm cache clean --force

# Debian 13 split the docker CLI out of the docker.io package and ships no
# docker-cli, so the sandbox manager gets the static client instead of the daemon.
RUN curl -fsSL https://download.docker.com/linux/static/stable/x86_64/docker-29.10.0.tgz \
    | tar -xz --strip-components=1 -C /usr/local/bin docker/docker

# Copy Python packages from builder
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
# Clean up Python cache and unnecessary files to reduce image size
RUN find /usr/local/lib/python3.12/site-packages \
    \( -type d \( -name __pycache__ -o -name tests -o -name test \) -prune -exec rm -rf {} + \) , \
    \( -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*.c' -o -name '*.h' \) -delete \) \
    2>/dev/null; true && \
    python3.12 -m pip uninstall -y pip 2>/dev/null || true

# Copy application code (v2: memory_mcp package only)
COPY nous/ ${APP_HOME}/nous/
# Built WebUI v5 bundle (overwrites any stale local static-next artifacts)
RUN rm -rf ${APP_HOME}/nous/api/http/static-next
COPY --from=frontend-builder /build-ui/nous/api/http/static-next/ ${APP_HOME}/nous/api/http/static-next/
COPY pyproject.toml ${APP_HOME}/
COPY LICENSE THIRD_PARTY_NOTICES ${APP_HOME}/

# デプロイ検証スクリプト(kanban #181)。HTTP 200 は「拡張が読まれた」ことを意味しないので、
# 実機で道具呼び出しまで確かめる手段をイメージに同梱する(stdlib のみ)。
COPY scripts/verify_deploy.py ${APP_HOME}/scripts/
# G2 の実機実測（S6-6）。コンテナの中でしか測れないので一緒に焼く。
COPY scripts/g2_shared_browser_probe.py ${APP_HOME}/scripts/

# Copy global skill definitions (all skill dirs under data/skills/)
COPY data/skills/ /data/skills/
COPY data/skills/ /opt/nous/default-skills/
# 人形の定義（pi の agents/*.md）を焼く（カード #199）。取り込み元がイメージに無いと
# 何も入らない。実測: /data/pi/agent はホストのマウントで、agents/ を持っていなかった。
# 正本は dotfiles 側のままで、ここは写し。
COPY config/pi-agents/ /opt/nous/pi-agents/
# Copy bundled workflow templates (data_root=/data 前提。workflow_source="local" の初期セットアップ用)
COPY data/workflows/ /data/workflows/

# Create non-root user
RUN useradd --create-home --shell /bin/bash nous

# Pi は個人ディレクトリに設定を書く。nous ユーザーで動かすので先に作っておく。
# ここを忘れると、初回起動時に Pi が書こうとして権限で落ちる。
RUN mkdir -p /home/nous/.pi/agent && chown -R nous:nous /home/nous/.pi

# Nous 拡張(nous-events.ts)。Pi のグローバル拡張として置くと自動で読まれる。
# 設定(~/.pi/agent/nous.json)はここに焼かない。ペルソナと鍵は運用側で置く。
COPY pi/extensions/ /home/nous/.pi/agent/extensions/
# /opt/nous へ seed 用に同梱（main.py が起動時にユーザー領域へ配る）。
COPY pi/extensions/nous-events.ts /opt/nous/default-pi-extensions/nous-events.ts

# Expose FastMCP HTTP port
EXPOSE 26262

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=3 \
    CMD curl -f http://localhost:26262/health || exit 1

CMD ["python", "-m", "nous.main"]

# Notes:
# - Development tip: place environment overrides in a top-level `.env` (or use Compose `env_file:`)
#   and add to `.gitignore` to avoid checking secrets into git.
# - `docker-compose.yml` passes env via `environment:` (there is no `env_file:` line).
#   For extra vars use the compose `environment:` block.
# - pip is uninstalled to slim the image; the SBOM is requirements-prod.txt (pinned).
#   Regenerate it with `pip freeze` from a builder-stage container when auditing.
# - Runtime USER is intentionally left as root: /data is a host-mounted volume with
#   unpredictable ownership. Switching to `USER nous` needs `chown` of /app + /data
#   first — separate arch decision, do not change blindly.
