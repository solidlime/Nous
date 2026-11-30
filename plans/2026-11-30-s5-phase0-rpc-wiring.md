# S5 フェーズ0 残り: Pi RPC の配線(2026-11-30)

ブランチ `feat/s5-pi-rpc-bridge`(基点 `6d7c3e36`)。計画書「引き継ぎログ」の S5 中断エントリの残り5項目が対象。

## できているもの(前提)

- `Dockerfile`: Node 24.11.0(公式tarball) + `pi-coding-agent@1.7.0` 同梱。
- `nous/application/chat/pi_rpc_bridge.py`(424行): `text_delta`/`thinking_delta` 中継、`extension_ui_request` の2分類、生死=stdout EOF、`stop`=stdin close→10s→SIGKILL(pg)、`DialogResponse.to_payload`。

## 残りと今回の設計

### ① `ChatService.chat_turn` のバックエンド分岐

- `NOUS_CHAT_BACKEND`(`legacy` 既定 / `pi`)。値は `chat_turn` 内で読む(テストで monkeypatch 可能に)。
- `pi` のときは `self.chat()`(旧パイプライン)を呼ばず、`_pi_turn_events(...)` を流す。
- 永続化は既存 `_session_manager.get_or_create` + `session.add` をそのまま使う(Pi JSONL が正本になるのは S6 以降。フェーズ0は履歴が UI に出ることを優先)。
- 空応答で終わったら `_empty_turn_text()` を残す(既存の #31 対策と同じ扱い)。
- 後処理(`_run_post_process`)は回さない(旧パイプライン専用)。

### ② `extension_ui_request` を WebUI へ

- ブリッジ: 応答必須ダイアログを `sess.dialogs[req_id] = Future` として登録し、`dialog_timeout` で必ず解決。外部から `submit_dialog(persona, req_id, DialogResponse) -> bool` で解決できる。
- サービス: `on_dialog` で `{"type":"dialog_request","id","method","title","options","placeholder","prefill"}` を `TurnHub.publish_synthetic` へ流し、Future を返す。UI が居ない/答えない場合は timeout で `cancelled`。
- API: `POST /api/chat/{persona}/dialog` body `{id, value?|confirmed?|cancelled?}` → `{"resolved": bool}`(404=期限切れ)。
- WebUI: `dialog_request` を受けたら select/input/editor は `showDialog`(新規・`core/modal.js`)、confirm は既存 `showConfirm`。**クライアント watchdog を停止してから開き、答えたら再開**(120秒待つ間に打ち切られるのを防ぐ)。

### ③ GitHub CI でビルド

`.github/workflows/docker.yml` を PR でも build のみ(`push:false`)実行する。

### ④⑤ 別スタックのデプロイと実機疎通

この環境には docker が無い(`docker: command not found`)ため、実機疎通は NAS/手元の docker 環境で行う。CI が通ったイメージを使い、既存 nous を止めずに別プロジェクト名・別ポートで 1 ターン確認する。今回のコミット対象外(手順は計画書 17.8 に従う)。

## 担当

- 実装: #011(上記ファイルのみ)。触らない: `prototype/webui-mock/**`、`Dockerfile`、`pi_rpc_bridge.py` の既存生死管理、既存パイプライン。
- 検証: `uv run ruff check` / `ruff format --check` / `uv run pytest tests/unit/chat -q`(該当分)+ 新規テスト、JS は `npm test`(vitest)。
- 審査: ルアン・メェイ(Oracle)。PASS 以外は BLOCK。
