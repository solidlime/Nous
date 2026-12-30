# チャット・コーダー機能の完全削除（記憶統合管理システムへ集中）

## 決定（ユーザー）
- 残す: 記憶CRUD/検索/Wiki/session_begin/update_context/装備(equipment)。MCPツール（登録済み20個）とスキルは外部参照用に残す。設定・metrics・ペルソナ管理画面も残す。
- 消す: チャット（AizuchiMate へ分離）、コーダー開発系すべて（dev worker/sandbox/orchestrator/approvals/kanban/inbox/dev系HTTP/MCP dev・approval・schedule tools/開発タブ）、住居・TTS・画像生成・アバター生成。
- DBテーブルとデータは残す（DROP 無し）。コミットは ①移設・切り離し → ②削除本体 の 2 つ、push は 1 回。

## ① 切り離し（機能削除なし）
- 記憶注入整形: `application/chat/pipeline/{aliveness,injection,context_loader}.py` → `application/memory/recall/`。`_passes_min_score` は `recall/policy.py`。`routers/memory/search.py` の import 差し替え。
- 記憶抽出: `application/chat/{memory_extractor,memory_llm,memory_prompts,pattern_detector,response_validator}.py` → `application/memory/extraction.py`（1 モジュール）。`hooks/memory_extraction.py` 差し替え。
- brain LLM パラメータ: `application/chat/introspection.py` の `BrainLLMParams` / `_resolve_brain_llm_params` → `application/brain/params.py`。
- `AGENT_TASK_TAG` を `domain/memory/tags.py` へ移し wiki/journal から参照。
- HTTP: `routers/persona/persona_settings.py` 新設（`GET/POST /api/personas/{persona}/config`、chat_management の config 実装を移設）。`routers/events_ingest.py` 新設（ingest のみ。SSE と summarizer は②で削除）。`routers/chat/session_events.py` → `routers/session/`、`routers/chat/project_context.py` → `routers/memory/`。
- `persona_crud.py`: InboxService/OrchestratorLedger/TurnHub 依存を除去（`AppContextRegistry.deleting` のみで busy 判定）。
- `persona_views.py` / `persona_dashboard_v2.py`: chat 画像配信 URL 依存を除去。
- フロント: config/memory タブの config URL を `/api/personas/{persona}/config` へ。agents.js の inbox timeline 依存、config.js の approval policy 節、app.js の承認バッジを除去。
- テストの import 追従。

## ② 削除本体
- `application/chat/` 全体、`api/http/routers/chat/` 残り、`routers/{dev,dev_files,inbox,kanban,orchestrator,pi_extensions}.py`、`routers/media/`。
- `services/` の coder 系全部、`application/workers/` の {activity,proactive,prospective,scheduler,announce,autonomy}。
- MCP: `_tools_dev.py`, `_tools_approval.py`, `_tools_persona._tool_schedule_task`, `_tools_skill.py`, dispatch から dev_workspace/approval/schedule_task。
- `main.py`: ChatService/TurnHub/PiRpcBridge/worker/scheduler 配線、shutdown bridge。`use_cases.py`: AppContext の chat フィールド・hub コールバック。`event_handlers.py` の TurnHub publish。`session_event_recorder.py` の CHAT_* 購読。
- フロント: tabs/{dev.js,dev/,housing.js,timeline.js}、lib の chat/avatar/voice/approval/dock/events 等、vendor/chibi、app.js TABS 5 タブ化 + chatmsg の名称は維持。
- pi/extensions の approval-gate.ts / probe-dialog.ts、docs、scripts、compose の sandbox service、meta テスト更新、再導入防止メタテスト 1 本追加。
- テスト: chat/coder 専用テストを削除、混在テストを修正。

## 検証
- `pytest tests/unit` / `tests/integration` / `tests/meta`、`node --check` + `node --test`、`ruff check` / `ruff format --check`。
