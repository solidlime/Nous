# PLAN: 人間的な記憶・感情・体調・注入・検索の改善 (Tracks ① → ④)

- Date: 2027-01-02
- Base commit: `2756d57d` (`main`)
- Constraints:
  - **DDL マイグレーションなし**（既存の `context_state` / `memory_strength` テーブルを再利用）
  - **後方互換性維持**（既存テスト・モック・MCP/REST 契約テストを維持）
  - **順次実行・検証**（Track ① → ② → ③ → ④、各トラック後に unit test + ruff + mypy）
  - **最終ゲート**（全テスト・カバレッジ・typecheck・bandit・docs-drift/sync・search-quality-smoke + ルアン・メェイ Oracle REVIEW `PASS`）

## Track ①: 壊れた配線と時間整合の修復
- `nous/models/persona.py` / `nous/infrastructure/sqlite/persona_repo.py`: `context_state.valid_from` から `PersonaState.state_updated_at` を構築
- `nous/domain/persona/service.py`: `neutral` 感情時の強度上限を `0.2` にクランプ
- `nous/domain/persona/state_preview.py` (new): DB 書き込みゼロ・元状態非破壊の仮想プレビュー (`preview_state_at`)
- `nous/application/memory/recall/context_loader.py`: `neutral（落ち着いている）` 表記、`physical_state` (6h TTL + 低疲労矛盾抑制) / `mental_state` (8h TTL) の失効
- `nous/application/hooks/memory_extraction.py`: `kind` / `felt` タグ / `source_type` / `emotion_intensity` / `place` / `body_state` の保存、`is_state_marker` 除外、calm-down での `neutral` 遷移許可
- `nous/domain/search/{models,ranker,engine}.py` + `nous/api/http/routers/memory/search.py`: `SearchQuery.mood_emotion` / `mood_intensity` によるスレッドセーフな `EmotionRecallBiasRanker` 復活（`rank_policy` は `_query_cache_key` 末尾を維持）、`GET /api/search` の仮想プレビュー接続

## Track ②: 人間的な生理・感情モデル
- `nous/domain/persona/body_decay.py`: 2-Process 身体モデル（睡眠帯 `00:00-07:00` 回復 / 覚醒帯ベースライン蓄積）+ `compute_turn_body_load`
- `nous/domain/persona/coupling.py` (new): 感情↔身体の双方向カップリング（初期化済みメトリクスのみ更新、高疲労/痛み時の情動変調）
- `nous/models/persona.py` / `nous/infrastructure/sqlite/persona_repo.py`: `secondary_emotion` / `secondary_emotion_intensity` 余韻スロット（`context_state` キー流用）
- `nous/domain/persona/emotion_decay.py`: 負感情の反芻（rumination）半減期延長（最大 1.5x）+ 余韻スロットの 0.5x 高速減衰
- `nous/domain/persona/service.py`: `update_emotion` に身体変調・余韻降格・感情→身体カップリングを接続
- `nous/api/http/routers/events_ingest.py`: 非内部 `turn.completed` のターン負荷適用
- `nous/application/memory/recall/context_loader.py`: `（余韻: ...）` 表示

## Track ③: `[NOUS CONTEXT]` 注入の人間化
- `nous/domain/persona/body.py`: 感覚語の日本語身体叙述 `format_body_narrative`
- `nous/application/memory/recall/context_loader.py`: `<core_memory>` 文脈ゲート＋鮮度/アクセス重み付け、`query_text` 伝播による reflection 類似フィルタ復活、時間行への `drift_reason` 統合
- `nous/application/memory/recall/injection.py`: `<recent_memory>` から自動監査/チェック/未検証ログのノイズ除去
- `nous/api/http/routers/memory/search.py`: `_build_context_section` への `project` / `query_text`、`_build_time_context` への `drift_reason` 受け渡し

## Track ④: 検索・記憶強化の改善
- `nous/application/memory/recall/query_context.py` (new): 挨拶・相槌ゲートと直近ターンによるクエリ文脈補完（`inject=1` 時のみ）
- `nous/infrastructure/sqlite/memory_stats_mixin.py`: `record_recall`（10 分間隔ゲート・testing effect）と `get_strengths`
- `nous/domain/memory/recall_annotator.py`: 想起回数・安定度による確信度保持と長期未想起減衰
- `nous/domain/search/scoring.py`: `compute_strength_signal`, `infer_query_kind_intent`, `mmr_select`
- `nous/domain/search/policy.py` / `nous/domain/search/engine.py`: `strength_weight`, `kind_boost_weight`, `mmr_lambda`（`from_weight_args` で 0.75 有効化）
- `nous/api/mcp/_tools_memory.py` / `nous/api/http/routers/memory/search.py` / `nous/application/memory/recall/injection.py`: `MEMORY_SEARCH_IMPORTANCE_WEIGHT_DEFAULT = 0.1` の MCP/REST 統一、読取/注入時の `record_recall`、`strength_map` による注釈連動

## 検証・レビュー方針
- 各トラック: 専用 unit test 追加 + 影響テスト群 + `uv run ruff check nous tests` + `uv run mypy nous`
- 最終: `uv run ruff check . && uv run ruff format --check .`, `make typecheck`, `make bandit`, `make docs-drift`, `make docs-sync`, `make search-quality-smoke`, `uv run pytest tests/unit/ -q` + coverage, Oracle (`ルアン・メェイ`) 独立 REVIEW (`PASS` 必須)
- 注意: 既存未追跡ファイル（`herta_live2d_*.zip`, `prototype/webui-mock/assets/herta_base_full.png`）はステージ・削除しない
