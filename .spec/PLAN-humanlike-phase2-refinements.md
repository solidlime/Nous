# PLAN: 人間的な記憶の磨き込み Phase 2 (Proposals ① → ④)

- Date: 2027-01-02
- Base commit: `465c423f` (`main`)
- Constraints:
  - **DDL マイグレーションなし**（既存の `persona_info.updated_at` / `memories.last_consumed_at` / `memory_strength.strength` / `memory_strength.last_utility` を流用）
  - **後方互換性維持**（既存テスト・モック・MCP/REST 契約テストを維持）
  - **既存未追跡 4 ファイル（zip 3 件 + `herta_base_full.png`）には触れない**
  - **push / deploy はユーザー確認後のみ**

## Pass 1: Proposals ① & ②
- **①a `context_note` TTL 失効**: `nous/models/persona.py` (`persona_info_updated_at`), `nous/infrastructure/sqlite/persona_repo.py` (`SELECT key, value, updated_at`), `nous/application/memory/recall/context_loader.py` (`CONTEXT_NOTE_TTL_HOURS = 12.0`、恒久キーは対象外)
- **①b `journal:carry` 会話消化**: `nous/infrastructure/sqlite/memory_stats_mixin.py` (`mark_consumed`), `nous/application/memory/recall/feedback.py` (new: `_salient_terms`, `is_memory_referenced`, `find_addressed_carry_keys`), `nous/api/http/routers/events_ingest.py` (重複除去済みの新規 `turn.completed` のみで消化)
- **② `<core_memory>` 枠分離**: `nous/application/memory/recall/context_loader.py`（`identity_pool` → `重要:`、`promise_pool` → 条件一致または 14 日以内かつ非 project 時のみ最大 1 枠を `約束:` として表示。`project` 指定時は無関係な約束で埋めない）
- Test: `tests/unit/test_phase2_memo_carry_and_core.py` (new)

## Pass 2: Proposals ③ & ④
- **③ `<curiosity_queue>` 頭の片隅スロット**: `nous/application/memory/recall/injection.py` (`BLOCK_INTRO` 更新、`build_curiosity_queue`、`build_injection_block(..., open_questions="")`、`<recalled_memory>` 重複排除), `nous/api/http/routers/memory/search.py`
- **④ 注入未使用記憶の負フィードバック減衰ループ**: `nous/application/memory/recall/feedback.py` (スレッドセーフな `record_injected_turn` / `pop_pending_injection`), `nous/infrastructure/sqlite/memory_stats_mixin.py` (`record_unused_injection`, `decay_factor=0.88`, `floor=0.15`, 10分間隔ゲート), `nous/domain/search/scoring.py` & `engine.py` (`compute_strength_signal(..., strength=...)`), `nous/api/http/routers/memory/search.py` (注入時は `record_injected_turn` へ移行), `nous/api/http/routers/events_ingest.py` (応答本文で参照有無を判定し `record_recall` / `record_unused_injection` へ振分)
- Test: `tests/unit/test_phase2_curiosity_and_feedback.py` (new)

## 検証・レビュー方針
- Pass 1 / Pass 2 それぞれの関連 pytest + `ruff check nous tests` + 対象 `mypy`
- 最終ゲート: `ruff format --check .`, `ruff check .`, `make typecheck`, `make bandit`, `make docs-drift`, `make docs-sync`, `make search-quality-smoke`, `uv run pytest tests/unit/ -q`
- 独立 Oracle (`ルアン・メェイ`) REVIEW `PASS` 必須
- 2 本の非重複コミット（`--no-verify` 禁止）
