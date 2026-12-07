# 秘密の SSoT（単一の正本）

Nous が使う共有トークン・鍵を、**どこが正本で、どこが写しなのか**を決めたもの。
写しを増やした瞬間に「どれが本当か」が分からなくなるので、増やすときはこの表を直す。

## 一覧

| 名前 | 正本 | 写し（写してよい場所） | 備考 |
|---|---|---|---|
| `NOUS_SANDBOX_MANAGER_TOKEN` | **Portainer スタック 37 の Stack env** | スタック 83（s6test）の Stack env。値は別 | 環境ごとに別の値。共有しない。2026-12-02 に本番をローテーション済み（下記） |
| `NOUS_*__API_KEY`（LiteLLM 鍵） | スタック 37 の Stack env | スタック 83 の Stack env。値は別 | |
| `NOUS_API_KEY` | スタック 37 の Stack env | スタック 83（s6test）の Stack env。値は別 | 両方とも `:?` で必須化（#214）。空鍵は dev pass-through で、Bearer がペルソナ名として通る |
| Persona 毎の上書き | `/data/config/config_overrides.json`（ボリューム） | — | 中に LLM の鍵が入り得る |
| `auth.json`（pi のモデル認証） | `/data/pi/agent/auth.json`（ボリューム） | — | 0600 root |
| リポジトリに入る設定 | `.env.example`（**値は例示だけ**） | — | 実値は入れない |

正本は **`docker-compose.yml` ではなく Portainer の Stack env**。リポジトリの
`docker-compose.yml` は `${VAR}` 参照だけを持ち、実値を持たない。Portainer が
`${VAR}` を Stack env で置換して `docker compose` に渡す。したがって実値の置き場は
Portainer の環境変数一覧ひとつで、`.env` ファイルは存在しなくてよい。

## 決めたこと

- **環境ごとに別の値を持つ。** テストスタックと本番で同じトークンを共有しない。
  共有すると、テスト側から本番の API を叩けてしまい、漏洩時の影響範囲が環境を跨ぐ。
  2026-12-02 の実測: 本番 37 は 48 文字の乱数、テスト 83 は `s6test-shared-token`。別の値。
- **compose は `${VAR}` 参照だけにする。** 例外は秘密でないスイッチ（`NOUS_PROBE_DIALOG`）。
- **コードに既定値を埋めない。** 既定値があると「未設定」と「既定値」が区別できず、
  設定漏れが本番で静かに動き続ける。`NOUS_SANDBOX_MANAGER_TOKEN` は
  `docker-compose.yml:52` で `${NOUS_SANDBOX_MANAGER_TOKEN:?...}` として**必須**にしてある
  （未設定なら compose が起動を拒否する）。`NOUS_API_KEY` はまだ既定空のまま（#214）。
- **ファイル権限で守る。** 秘密を含むファイルは `0600`。`/data/config/config_overrides.json`
  は 2026-12-02 時点で `0755` だった。中に鍵が入るなら `0600` にする。

## 確認手順

デプロイ前に、平文が散っていないかを見る。

```bash
# リポジトリに実値が入っていないか（マスク済みの値・例示値は除く）
git grep -nE '(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})' -- . ':!*.md'

# compose が ${VAR} 参照になっているか（実値の直書きを探す）
grep -nE '^[[:space:]]+[A-Z_]+: [^$]' docker-compose.yml

# 稼働中のコンテナの env に秘密が入っていないか（名前だけ見る。値は出さない）
docker inspect nous --format '{{range .Config.Env}}{{println .}}{{end}}' | cut -d= -f1 | sort
```

最後のコマンドは**名前だけ**を出す。値を端末に出すと、その端末の履歴に秘密が残る。

Portainer 経由なら `portainer_stack_inspect(stack_id, reveal_env=False)` が
`*PASSWORD` `*SECRET` `*TOKEN` `*KEY` を `[REDACTED]` にして返す。reveal_env=True は
compose を更新するときだけ使う（マスクされた compose は保存時に拒否されるため）。

## 漏れたとき

1. 値をローテーションする（旧値を無効化する。消すだけでは足りない）
2. スタック 37 / 83 の Stack env を更新して再デプロイ
3. `git log -S<旧値>` で履歴に入っていないか確認。入っていたら履歴ごと書き換えるのではなく、
   **その値を失効させる**（履歴の書き換えは共同作業者全員の clone を壊す）

## 現在の状態（2026-12-07 時点で意図的に空のまま）

本番スタック 37 の `NOUS_API_KEY` は**空**で、`/api/*`（検索・記憶・チャット）は
無認証で叩ける。`GET /health` は自分でその状態を申告する:

```json
{"status":"ok","build":"0cc64784…","security":{"status":"warn",
 "warnings":["public_bind_without_api_key"]}}
```

**これは設定漏れではなく、ユーザーの判断**（2026-12-07、カード #261）。LAN 内利用を前提に、
閉じるより先に「鍵を配る先」を確定させる方を選んだ。勝手に閉じないこと。

### 閉じるときに何が 401 になるか

| 経路 | 今の挙動 | 閉じた後 |
|---|---|---|
| Pi 拡張 `pi/extensions/nous-events.ts` → `/api/search?inject=1` | `~/.pi/agent/nous.json` の `apiKey` を Bearer で送る | **その鍵を本番と同じ値にしないと 401** |
| 計測スクリプト（`/tmp/measure*.py`、`scripts/eval_search_quality.py`） | ヘッダ無し | 401。`Authorization: Bearer $KEY` を足す |
| カンバン GUI のダッシュボード経路 | 無認証 | `?token=$KEY` を付ける |
| `nous/services/dev_worker.py` の子プロセス | 意図的に空鍵 | **空のままでよい**（strict 化後はワーカーから見えないのが正しい） |

`~/.pi/agent/nous.json` には既に鍵（`a0cca1f6…`）が入っている。**これを Stack env に
同じ値で入れるなら、クライアント側の変更は不要**。新しい乱数を入れるなら、nous.json と
上表のスクリプトを同時に更新する（片方だけ直すと無言で 401 になる）。

手順は上の「空鍵のままの既存デプロイを必須化へ移行する」節と同じ。

## 空鍵のままの既存デプロイを必須化へ移行する（2026-12-02、#214）

本番 compose の `NOUS_API_KEY` を `${NOUS_API_KEY:?...}` に変えた。
**空のまま再デプロイするとスタックは起動しない**（`:?` は未設定だけでなく
空文字でも deploy を止める — busybox の使い捨てスタックで実測）。

### 手順

```bash
# 1. 鍵を作る（16文字以上 — admin の下限に合わせる）
KEY=$(openssl rand -hex 32)

# 2. スタック 37 の Stack env に NOUS_API_KEY=$KEY を入れて再デプロイ
#    （compose が要求するので、先に入れないと起動しない）

# 3. config_overrides.json に空の api_key が残っていないか確認
#    残っていてもコードが読み込み時に落とすが、ファイルも消しておく
python3 - <<'EOF'
import json, pathlib
p = pathlib.Path("/data/config/config_overrides.json")
d = json.loads(p.read_text())
d.get("general", {}).pop("api_key", None)
p.write_text(json.dumps(d, indent=2, ensure_ascii=False))
EOF
```

### なぜ override も消すのか

`general.api_key` の**空文字 override は最優先**で、env より勝っていた
（本番の `/data/config/config_overrides.json` がまさに `{"general":{"api_key":""}}`）。
つまり compose で `:?` を満たしても、起動後に override が pass-through へ戻す。
ランタイム側で「空文字の `api_key` override は未設定として扱う」ように直したので
（`nous/config/runtime_config.py` の `_drop_blank_api_key_override`）、
手作業の掃除を忘れても穴は開かない。api_key 以外の空 override は従来どおり有効。

### 移行後、必ず測る

| 何を | 期待 |
|---|---|
| `GET /api/memories/herta` に `Bearer herta` | **401**（以前は 200） |
| 同上に `Bearer $KEY` | 200 |
| `POST /api/events/ingest`（plugin 鍵） | 200（別平面なので影響なし） |
| GUI を `?token=$KEY` で開く | 全タブが読める |

### 鍵を変えたときに壊れるもの（無言で壊れるので先に直す）

- `~/.pi/agent/nous.json` の `apiKey` — 検索と MCP が 401 になる
- sandbox 内の Pi 拡張の `NOUS_API_KEY` / `NOUS_PLUGIN__API_KEY`
- `nous/services/dev_worker.py` は意図的に `NOUS_API_KEY: ""` を子へ渡す
  （ワーカーに鍵を渡さない設計）。strict 化でこの空が効くようになるので、
  **ワーカーから Nous への経路は閉じたまま**が正しい

## 実際にやったローテーション（2026-12-02、#216）

`NOUS_SANDBOX_MANAGER_TOKEN` が本番で `PLACEHOLDER`（11文字）のまま動いていた。
`docker sock` を持つ sandbox-manager の鍵がこれでは、`nous-net` 内の任意の
コンテナから `http://nous-sandbox-manager:8080/list` を叩けた。

手順と結果:

```text
openssl rand -hex 24                       # 48文字
portainer_stack_update(37, env={NOUS_SANDBOX_MANAGER_TOKEN: <新値>})
→ nous と sandbox-manager が同時に再作成（両方が同じ ${VAR:?} を参照しているため）
```

検証（3状態）:

| 送る値 | `/list` の応答 |
|---|---|
| 新しいトークン | 200 `{"sandboxes":[…]}` |
| ヘッダ無し | 401 `sandbox token mismatch` |
| 旧 `PLACEHOLDER` | 401 `sandbox token mismatch` |

実経路も通した。`nous` コンテナから `POST /exec`（persona=herta）が 200・
`exit_code=0`・stdout `TOKEN_OK` を返し、新トークンで end-to-end が閉じることを確認。

**注意: `settings.sandbox_manager_token` は空になる。** 正本は Stack env だが、
nous の `Settings` には `sandbox_manager_token` というフィールドが無い（`getattr` で
空になる）。実経路は `nous/application/chat/tools/sandbox.py:31` の
`or os.environ.get("NOUS_SANDBOX_MANAGER_TOKEN", "")` フォールバックで動いている。
つまり**env が唯一の経路**で、config.json 側で上書きされると env が負ける
（`config` 優先の `or` の順序）。ローテーション時は config 側に古い値が
残っていないか確認すること。

### 死んでいる Stack env（掃除候補）

スタック 37 の Stack env には `NOUS_PLUGIN__API_KEY` と
`NOUS_MEMORY_ENRICHMENT__API_KEY` が `PLACEHOLDER` で残っているが、
**本番の compose はこの2つを参照していない**（コンテナの `Config.Env` に存在しない
ことを実測）。値を入れても何も起きない死んだ行。勘違いを生むので消してよいが、
消すと再デプロイがもう一度走る（今回はトークン変更の再デプロイに相乗りさせる形で
残した）。
