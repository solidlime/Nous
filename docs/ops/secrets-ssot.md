# 秘密の SSoT（単一の正本）

Nous が使う共有トークン・鍵を、**どこが正本で、どこが写しなのか**を決めたもの。
写しを増やした瞬間に「どれが本当か」が分からなくなるので、増やすときはこの表を直す。

## 一覧

| 名前 | 正本 | 写し（写してよい場所） | 備考 |
|---|---|---|---|
| `NOUS_SANDBOX_MANAGER_TOKEN` | **Portainer スタック 37 の Stack env** | スタック 83（s6test）の Stack env。値は別 | 環境ごとに別の値。共有しない |
| `NOUS_*__API_KEY`（LiteLLM 鍵） | スタック 37 の Stack env | スタック 83 の Stack env。値は別 | |
| `NOUS_API_KEY` | スタック 37 の Stack env | スタック 83 の Stack env | 必須化は #214 |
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
  実際スタック 37 と 83 で `NOUS_SANDBOX_MANAGER_TOKEN` は別の値が入っている。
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
