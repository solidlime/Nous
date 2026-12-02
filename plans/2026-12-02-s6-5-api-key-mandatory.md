# S6-5 / G7 前提: NOUS_API_KEY の必須化と、空鍵で開いている3つの穴 — カード #214

対象: 本番 `docker-compose.yml`。`#196` の実測で「`NOUS_API_KEY` が空だと dev
pass-through になり、Bearer がペルソナ名として解釈される」ことが分かっている。
つまり**共有 sandbox の中からトークン無しで任意ペルソナの記憶を読み書きできる**。
本番を共有 sandbox に切り替える前に必ず閉じる。

テストスタック `docker-compose.s6test.yml` は既に `${NOUS_API_KEY:?}` で起動を止める。
本番はまだ既定値で起動する。

---

## 0. 実測（2026-12-02、本番スタック `nous` の実コンテナ）

### 0.1 本番は今この瞬間に開いている

```text
GET /api/memories/herta      Authorization: Bearer herta        -> 200
POST /api/memories/doll03    Authorization: Bearer doll03       -> 201
GET /api/memories/herta      Authorization: なし                 -> 401（これは path_param が先に効くため）
```

`/data/config/config_overrides.json`:

```json
{"general": {"api_key": ""}}
```

`docker inspect` の env に `NOUS_API_KEY` は**存在しない**。
つまり穴は env ではなく、**override の空文字が全経路で最優先される**ことで開いている。

### 0.2 空鍵は「未設定」と違う

| 経路 | 空鍵のとき | 備考 |
|---|---|---|
| `SecuritySettings.api_key`（pydantic-settings） | 空文字 | `NOUS_API_KEY` 未設定でも `""` になる |
| `RuntimeConfigManager.get_effective_value("general","api_key")` | `("", "override")` | **override が env に勝つ** |
| `resolve_persona()`（middleware.py:147 以降） | dev pass-through | Bearer をペルソナ名として受理 |
| `_require_admin()`（admin.py:43） | 素通し | 設定 API が無認証で書き換え可能 |
| `_api_key_gate()`（admin.py:68） | 素通し | 空鍵を**新たに書ける**（下げ方向の変更は塞がれていない） |

### 0.3 `:?` は空文字でも止まる（実測）

使い捨てスタック（busybox）で確認した。`env: {K: ""}` を渡すと

```text
failed to load the compose file : error while interpolating
services.probe.environment.K: required variable K is missing a value: must set K
```

スタックは `Status: 4`（deploy 失敗）で起動しない。**`:?` だけで「未設定」も「空文字」も止まる。**
これは `docker compose config` の仕様（`:-` と違い `:?` は empty もエラー）。

---

## 1. 直し方

### 1.1 compose: 本番を `:?` で必須化

`docker-compose.yml` の `nous.environment` に1行足す。既存の
`NOUS_SANDBOX_MANAGER_TOKEN: ${...:?}` と同じ形に揃える。

```yaml
NOUS_API_KEY: ${NOUS_API_KEY:?set NOUS_API_KEY (shared sandbox needs auth)}
```

置き場所は `NOUS_QDRANT__URL` の直後、`NOUS_SANDBOX_MANAGER_TOKEN` の並び。

### 1.2 override が env を空で上書きする経路を塞ぐ

`get_effective_value` は override を無条件で優先する（runtime_config.py:364）。
`{"general": {"api_key": ""}}` が残っている限り、compose で `:?` を満たしても
**起動後にまた pass-through に戻る**。これは #214 の本丸。

直し方は「空文字の `api_key` override を保存しない・読み込まない」にした。
`get_effective_value` に例外を入れる案は捨てた（読み手が増えると、どこか1か所
`_overrides` を直接見た瞬間に穴が戻る）。代わりに**境界で落とす**:

```python
# _load_overrides の末尾と、_persist_override の保存直前で呼ぶ
def _drop_blank_api_key_override(self) -> None:
    general = self._overrides.get("general")
    if isinstance(general, dict) and not str(general.get("api_key") or "").strip():
        general.pop("api_key", None)
```

読み込みで落とすので、既に `{"general": {"api_key": ""}}` が残っている本番は
**手作業なしで無効化される**。保存側で落とすので、UI から空にしても再起動で戻らない。
`api_key` だけに絞るのは、`wiki.api_key` のような「意図的に空にする」用途を
壊さないため（テストで固定した）。

### 1.3 空鍵を「新たに書く」のを禁止する — **やらないと決めた**

当初は `_api_key_gate` で「既に鍵があるなら空への更新を 400」を入れる予定だった。
やめた理由: `_api_key_gate` は**旧鍵を Bearer で提示できた者しか通さない**。
つまりこれは外部から穴を開ける経路ではなく、既に全権を持つ管理者の操作。
塞ぐと `test_clear_restores_bootstrap` が示す「単独運用で鍵を初期化して
やり直す」正規の手順まで壊れる。

代わりに 1.2 が「空にしても env の鍵へ戻る」ことを保証するので、
**穴は開かないし、初期化の道も残る**。優先順位はこの順で正しい。

### 1.4 起動時の警告を強くする

`security_diagnostics.py` の `public_bind_without_api_key` は既にあるが
severity は `warning` で起動は止める。**compose が `:?` で止めるので、
アプリ側は「起動してしまったが空鍵」を大声で出すだけでよい。**
`/health` に `auth: "passthrough"` を出す（既にあるかは実装時に確認）。

---

## 2. 移行手順（既存デプロイの鍵が空だった場合）

`:?` を入れると**空のまま再起動したスタックは起動しない**。手順を docs に書く。

```bash
# 1. 鍵を作る（16文字以上 — admin の下限に合わせる）
KEY=$(openssl rand -hex 32)

# 2. スタックの env に登録（Portainer UI でもよい）
#    本番スタック nous の Env に NOUS_API_KEY=$KEY を追加

# 3. override を消す（残っていると空が優先される。1.2 を入れれば不要だが、掃除する）
#    /data/config/config_overrides.json の general.api_key を削除

# 4. 再デプロイ
```

**注意**: `NOUS_API_KEY` を変えると、既存の Pi 拡張（`nous-events.ts`）と
MCP クライアントは 401 になる。`~/.pi/agent/nous.json` の `apiKey` と
sandbox 内の `NOUS_API_KEY` も同じ値に更新する。ここを忘れると
「イベントが記録されない」「recall が効かない」が無言で起きる。

---

## 3. 権限分離（#208 との境目）

| 資格情報 | 守る面 | 誰が持つか |
|---|---|---|
| `NOUS_API_KEY`（general） | `/api/*`, `/mcp` | 人間、ホスト側の Pi 拡張 |
| `plugin.api_key` | `/api/events/ingest`, `/api/wiki/run` | sandbox 内の Pi 拡張 |
| `NOUS_SANDBOX_MANAGER_TOKEN` | sandbox-manager の管理 API | nous 本体のみ |

G7 の判定は「**管理トークンから私的記憶へ迂回できない**」。manager のトークンを
持つ sandbox が `NOUS_API_KEY` を推測・入手できないことが条件。`:?` 化と
空 override の除去はその前提。**鍵の長さ（16文字以上）と生成方法（乱数）も
ここで担保する** — 短い鍵は総当たりで破れるので、`_API_KEY_MIN_LENGTH` を
compose 側でも要求できない以上、手順書で担保する。

---

## 4. 検証

| # | 何を | どう | 合格 |
|---|---|---|---|
| 1 | 空で起動しない | 使い捨てスタックに空 env を渡す | deploy 失敗（実測済み） |
| 2 | 空 override が無視される | `get_effective_value` の単体テスト | env の値が返る |
| 3 | 空鍵で更新しても穴が戻らない | 空 override を保存 → `get_effective_value` | env の値が返る |
| 4 | 本番が strict | スタック再デプロイ後 `Bearer herta` | 401 |
| 5 | 正しい鍵は通る | `Bearer $KEY` で `/api/memories/herta` | 200 |
| 6 | 拡張が壊れていない | 再起動後に `nous-events` の ingest | ログに 401 が出ない |

12 と 6 は**実機**。テストスタックではなく本番で測る（G7 の前提条件なので）。

### 実測結果（2026-12-02）

| # | 状態 | 根拠 |
|---|---|---|
| 1 | 済 | 使い捨てスタック（busybox）で `env: {K: ""}` → deploy 失敗（0.3） |
| 2 | 済 | `test_blank_api_key_override_does_not_beat_env`。env の鍵が返る |
| 3 | 済 | 同上。空で `update()` してもファイルに `api_key` が残らない |
| 3b | 済 | `test_blank_non_api_key_override_is_kept`（api_key 以外は従来どおり空で有効） |
| 4 | **未** | 本番の再デプロイが必要。“:`?` を満たす鍵を Stack env に入れる” が前提 |
| 5 | **未** | 同上 |
| 6 | **未** | 同上 |

4〜6 は本番の再デプロイを伴うので、このカードでは踏まない（デプロイは人の判断）。
**このコードが入ったまま本番を再デプロイすると、Stack env に鍵が無い限り起動しない。**
それが意図した状態で、移行手順は `docs/ops/secrets-ssot.md` にある。

---

## 5. 触らないもの

- `nous/services/dev_worker.py` の `NOUS_API_KEY: ""`（ワーカーに鍵を渡さない設計。
  strict 化後もこれは正しい。むしろ strict でないと意味が無い）
- `pi_rpc_bridge.py` の `_general_api_key()`（子プロセスへ鍵を渡す経路。
  strict 化で値が入るようになるが、ロジックは変えない）
- `docker-compose.s6test.yml`（既に `:?`、変更不要）
- `NOUS_PLUGIN__API_KEY`（別平面。#208 の範囲）
