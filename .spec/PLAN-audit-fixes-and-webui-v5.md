# PLAN: 監査指摘 #1〜#20 一括修正 ＋ WebUI v5「Astral Observatory」全面再設計

## 目的・確定要件
- 監査で確認した指摘 #1〜#20 を全件修正する（ルアン・メェイの事前アーキテクチャ審査 BLOCK 指摘 8 件の回避設計を反映）。
- **#8 (`docker-compose.yml` ポート)**: `mcp-hub:26263` / `qdrant:6333,6334` の公開ポートは**維持**し、セキュリティ警告コメントのみ追記する。
- **#17 (死コード削除)**: 本番未使用モジュール（`voice/`, `image_gen/`, `infrastructure/tools/`, `image_caption.py`, `validator.py`, `persona_import.py`, `nous/services/`, `verify_all.py`, `verify_fixes.py`）および専用テストを**全削除**する。
- **WebUI v5 全面再設計**:
  - ビジュアル: **宇宙ステーション観測室・高密度ダーク**（`#07090f` / `#0b0d14` / `#111522` / `#9d7cff` / `#4dd9ff`、1px 精密グリッド、等幅数値、`tabular-nums`、3 ペイン観測シェル＋`⌘K` コマンドパレット＋Qdrant テレメトリ）。
  - 技術構成: **Vite + Preact + TypeScript**（`frontend/src/` → `vite build` → `nous/api/http/static-next/`）。CSP `script-src 'self'` 厳守、`dangerouslySetInnerHTML` / `innerHTML` 禁止。

## Wave 構成
### Wave 1: バックエンド・インフラ修正（4 並列レーン・ファイル重複ゼロ）
- **Card A (Lane 1A)**: SQLite / Importer / Search / Timezone（`#2`, `#4(Search)`, `#5`, `#10(Repo)`, `#14(SQLite)`, `#15(Keyword)`）
- **Card B (Lane 1B)**: Qdrant / Lifecycle / Main / Shutdown（`#3`, `#4(Qdrant)`, `#6`, `#11`, `#14(/health)`, `#18`）
- **Card C (Lane 1C)**: HTTP / MCP / Wiki Store / MCP Client / Pi 拡張（`#1`, `#10(HTTP)`, `#12`, `#13`, `#15(HTTP)`, `#16(Pi Ext)`）
- **Card D (Lane 1D)**: Deploy / Security / Backup / Dead Code / Docs / Hygiene（`#7`, `#8`, `#9`, `#17`, `#19`, `#20`）

### Wave 2: 新 WebUI v5「Astral Observatory」（Card E）
- Step 2.1: ツールチェーン＆コア基盤（`package.json`, `frontend/vite.config.ts`, `frontend/tsconfig.json`, `vitest.config.js`, `api/client.ts`, `state/store.ts`, `lib/*.ts(x)`）
- Step 2.2: デザインシステム＆5 ビュー＆モーダル＆ユニットテスト実装（`frontend/src/styles/`, `components/`, `views/`, `main.tsx`）
- Step 2.3: `Dockerfile` ビルドステージ・`.github/workflows/ci.yml` `frontend` ジョブ・`tests/unit/test_setup_page_csp.py` 同期

### Wave 3: 検証・レビュー・出荷
- `npm run typecheck:ui && npm run build:ui && npm test`
- `node pi/extensions/_selfcheck.mjs`
- `make lint`, `make typecheck`（`mypy-baseline.txt` 整理後）, `uv run bandit -r nous/ scripts/ -ll`, `make docs-sync`, `make docs-drift`, `make test-all`, `make contract`, `make coverage-fail`, `make search-quality-smoke`, `docker compose config > /dev/null`
- `scripts/ui_stub_server.py` + `agent-browser` による 360/768/1024/1440px 実ブラウザ `ui-review`（スクショ目視確認）
- ルアン・メェイ（Oracle）最終 REVIEW → **PASS** 確認後に論理コミット・`RECORD`（Nous 記憶記録）・Kanban `done`
- `git push` はユーザー確認後に行う

## 受け入れ条件
- 監査指摘 #1〜#20 に回帰テストまたは機械検証が揃い、すべて green であること。
- 新 WebUI が `tests/unit/test_next_dashboard.py` 無変更で通過し、実ブラウザ 4 ブレイクポイントで横スクロール 0・コンソールエラー 0・失敗リクエスト 0 であること。
- 禁止操作（`git push --force`, `git commit --no-verify`, `DROP TABLE`, `DELETE FROM`）を使わないこと。
