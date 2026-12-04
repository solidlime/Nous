#!/usr/bin/env python3
"""デプロイ後に「Pi 経路が本当に繋がっている」ことを機械的に確かめる。

背景(2026-12-01 の事故): Dockerfile は拡張を `/home/nous/.pi/agent/extensions/` に
焼くが、実効の agentDir は `NOUS_PI_AGENT_DIR`(ホストマウント)なので、拡張が
一度もロードされていないのに誰も気づかなかった。`/api/events/ingest` が 200 を
返し続けても、それは「pi が拡張を読んだ」ことを意味しない。ここでは
セッション JSONL を直接見て、nous の道具が実際にモデルへ渡ったことを確かめる。

使い方(イメージにも同梱しているので、コンテナ内から直接叩ける):
    docker exec nous python3.12 /app/scripts/verify_deploy.py \
        --url http://127.0.0.1:26262 --persona herta
    make verify-deploy   # repo から。agentDir が見えるホストでのみ動く(拡張の存在だけ確認)

`--url` を渡すと実際に 1 ターン回し、**投入前から増えた分の**セッション記録に
nous の道具呼び出しが現れるかを見る。既存の履歴では合格しない。

終了コード: 0 = OK / 1 = 失敗(何が欠けているかを stderr に出す)。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

# pi のローダーと同じ規則(loader.js の isExtensionFile)。
EXT_SUFFIXES = (".ts", ".js")


def _fail(message: str) -> int:
    print(f"FAIL: {message}", file=sys.stderr)
    return 1


def check_build_sha(url: str, expected: str) -> str | None:
    """配備されている版が期待と違えば理由を返す。合えば None。

    2026-12-04 の事故: 本番は 11-30 のイメージのままだった（`#199` の
    `turn_events` 一本化より前）。自発ターンは `.chat()` を直に呼ぶので
    `NOUS_CHAT_BACKEND=pi` でも旧経路に落ちていたのに、それを確かめる
    口が無かった（計画書 8章）。

    `unknown` は「sha が焼かれていないイメージ」= 判定不能。ここで通すと
    同じ見落としが再発するので失敗にする。
    """
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/health", timeout=10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        return f"/health を読めない ({url}): {exc}"
    actual = str(body.get("build") or "")
    if actual in ("", "unknown"):
        return f"/health が版を返さない（{actual or '空'}）。イメージに NOUS_BUILD_SHA が焼かれていない"
    if not actual.startswith(expected):
        return f"配備されている版が古い: 実測={actual[:12]} 期待={expected[:12]}"
    return None


def check_extensions(agent_dir: Path) -> list[str]:
    """拡張の実体が agentDir に居るか。ここが空なら pi は何も読まない。"""
    ext_dir = agent_dir / "extensions"
    if not ext_dir.is_dir():
        raise SystemExit(_fail(f"拡張ディレクトリが無い: {ext_dir}"))
    files = sorted(p.name for p in ext_dir.iterdir() if p.name.endswith(EXT_SUFFIXES))
    if not files:
        raise SystemExit(_fail(f"拡張が空: {ext_dir}（イメージ側の seed が効いていない）"))
    return files


def session_dirs(agent_dir: Path, persona: str) -> list[Path]:
    """そのペルソナのセッションディレクトリ。

    bridge は `agent_dir/<persona>/sessions` に書く(失敗時は `agent_dir` に落ちる)。
    **ここをペルソナに絞らないと、他ペルソナの最新ファイルをベースラインに取り、
    対象の追記が「新規ファイル」に見えて過去の成功で合格する**(検証器の自己凍結)。
    """
    dirs: list[Path] = []
    for candidate in (agent_dir / persona / "sessions", agent_dir / "sessions"):
        if candidate.is_dir() and candidate not in dirs:
            dirs.append(candidate)
    return dirs


def latest_session(agent_dir: Path, persona: str) -> Path | None:
    """そのペルソナの最新セッション JSONL。他ペルソナは見ない。"""
    candidates: list[tuple[float, Path]] = []
    for directory in session_dirs(agent_dir, persona):
        for path in directory.rglob("*.jsonl"):
            try:
                candidates.append((path.stat().st_mtime, path))
            except OSError:
                continue  # 消えた/読めないファイルは候補から落とす
    return max(candidates)[1] if candidates else None


def check_session_tools(session: Path, offset: int = 0) -> tuple[int, list[str]]:
    """セッションに nous の道具呼び出しが記録されているか。

    offset バイト以降だけを見る。**既存の履歴で合格してはいけない** —
    検証器が過去の成功を数えると、初回から何も検証せずに緑になる。
    """
    calls: list[str] = []
    try:
        with session.open("rb") as fh:
            fh.seek(offset)
            chunk = fh.read()
    except OSError:
        return 0, []
    for raw in chunk.splitlines():
        try:
            entry = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        # 数値・文字列・配列も妥当な JSON なので、型を確かめずに .get を呼ばない。
        if not isinstance(entry, dict):
            continue
        message = entry.get("message")
        if not isinstance(message, dict) or message.get("role") != "toolResult":
            continue
        name = str(message.get("toolName") or "")
        if name.startswith("mcp__nous__"):
            calls.append(name)
    return len(calls), calls


def session_baseline(agent_dir: Path, persona: str) -> tuple[Path | None, int]:
    """ターン投入前の最新セッションとそのサイズ。ここから増えた分だけを数える。"""
    session = latest_session(agent_dir, persona)
    if session is None:
        return None, 0
    try:
        return session, session.stat().st_size
    except OSError:
        return None, 0


def run_turn(url: str, persona: str, session_id: str, timeout: float) -> int:
    """1 ターン回して道具を呼ばせる。HTTP が通るだけでは足りないので本文も見る。"""
    payload = {
        "message": (
            "memory_search を query=nous top_k=1 で1回だけ呼び、"
            "返ってきた1件目の key を1行で答えよ。道具が無ければ NOTOOL とだけ答えよ。"
        ),
        "session_id": session_id,
    }
    headers = {"content-type": "application/json"}
    # strict モード(general.api_key 設定時)では Bearer が要る。G6 の設計は
    # 子プロセスへ NOUS_API_KEY を配る前提なので、同じ鍵をここでも使う。
    api_key = os.environ.get("NOUS_API_KEY", "").strip()
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/chat/{persona}",
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(_fail(f"ターン投入に失敗: {exc}")) from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--agent-dir",
        default=os.environ.get("NOUS_PI_AGENT_DIR", "/data/pi/agent"),
        help="pi の実効 agentDir（既定: NOUS_PI_AGENT_DIR か /data/pi/agent）",
    )
    parser.add_argument("--persona", default=os.environ.get("NOUS_PERSONA", "herta"))
    parser.add_argument("--url", default="", help="指定すると 1 ターン実際に回す")
    parser.add_argument("--session-id", default="verify-deploy")
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--wait", type=float, default=30.0, help="ターン後に JSONL を待つ秒数")
    parser.add_argument(
        "--expect-sha",
        default=os.environ.get("NOUS_EXPECT_SHA", ""),
        help="配備されているはずの commit sha。--url と一緒に渡すと /health と照合する",
    )
    args = parser.parse_args()

    agent_dir = Path(args.agent_dir)
    print(f"agentDir: {agent_dir}")

    # 版の照合を最初にやる。古いイメージでターンを回すと「動いた」ように見えて、
    # 実は直したい修正が入っていない（2026-12-04 の見落とし）。
    if args.url and args.expect_sha:
        stale = check_build_sha(args.url, args.expect_sha)
        if stale:
            return _fail(stale)
        print(f"OK 版 {args.expect_sha[:12]}")

    # 拡張はターン spawn 時にイメージから seed される。--url モードでは順序を守るため
    # ここでは判定せず、ターンの後に見る（先に見ると初回デプロイで必ず偽 FAIL になる）。
    if not args.url:
        files = check_extensions(agent_dir)
        print(f"OK 拡張 {len(files)} 件: {', '.join(files)}")
    if not args.url:
        # 拡張の存在だけ確認するモード（ターンを回さない）。履歴は参考として出すだけで、
        # 合否には使わない — 過去の成功や他人のセッションで緑になってはいけない。
        session = latest_session(agent_dir, args.persona)
        if session is None:
            print("SKIP ターン記録なし（--url を渡すと実際に 1 ターン回して検証する）")
            return 0
        count, calls = check_session_tools(session)
        print(f"参考: 最新セッション {session.name} / nous 道具呼び出し {count} 件（合否には使わない）")
        if calls:
            print(f"参考: {', '.join(sorted(set(calls)))}")
        return 0

    # ターン前の状態を控える。ここから増えた分だけを数える(過去の履歴で合格しない)。
    baseline_path, baseline_size = session_baseline(agent_dir, args.persona)
    if baseline_path is not None:
        print(f"baseline: {baseline_path.name} ({baseline_size} bytes)")

    status = run_turn(args.url, args.persona, args.session_id, args.timeout)
    if status not in (200, 202):
        hint = ""
        if status == 401:
            hint = (
                "（strict モード: NOUS_API_KEY が実際の general.api_key と違う。"
                "`docker exec -e NOUS_API_KEY=<現行鍵> …` で渡すか、回転後の鍵を確認する）"
            )
        return _fail(f"chat が {status} を返した{hint}")
    print(f"OK ターン投入 ({status})")

    import time

    deadline = time.time() + args.wait
    while time.time() < deadline:
        session = latest_session(agent_dir, args.persona)
        if session is not None:
            offset = baseline_size if session == baseline_path else 0
            count, calls = check_session_tools(session, offset)
            if count:
                print(f"OK {session.name} に nous 道具 {count} 件: {', '.join(sorted(set(calls)))}")
                # ターンが走った = 拡張が seed され pi に読まれた、をここで確かめる。
                seeded = check_extensions(agent_dir)
                print(f"OK 拡張 {len(seeded)} 件: {', '.join(seeded)}")
                return 0
        time.sleep(2.0)
    return _fail(
        f"{args.wait}秒以内に nous 道具の呼び出しが現れない"
        "（モデルが呼ばなかったか、道具が渡っていない。セッション JSONL を見ること）"
    )


if __name__ == "__main__":
    raise SystemExit(main())
