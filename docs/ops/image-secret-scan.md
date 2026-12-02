# 配布イメージの秘密スキャン

配布したコンテナイメージに、ホストの秘密鍵や認証情報が焼き込まれていないかを
**pull も起動もせずに**判定する手順。2026-12-02 の #208 で手順として確定させた。

対象は `ghcr.io/solidlime/pi-agent-container` 系など、ホストの `~/.ssh` や
`~/.pi/agent/auth.json` をコピーし得る Dockerfile を持つもの。nous 本体のイメージは
`COPY` の範囲が `nous/`・`scripts/`・`pi/` に限られており、`/root/.ssh` を持ち込む経路が無い
（2026-12-02 時点の Dockerfile を確認済み）ので、この手順の主対象ではない。

## なぜ「起動せずに」なのか

sandbox の起動が 401 で塞がれている局面でも、イメージの中身は検査できる必要がある。
起動できなければ検査できない、という依存を作ると、認証が壊れた瞬間に
「配布物が安全かどうか」を誰も確かめられなくなる。

## 手順

**crane は必須ではない。** `docker save` でも同じことができる（crane が無い環境でも
判定を止めないため、ここでは crane と docker save の両方を書く）。

### 1. マニフェストと履歴

```bash
crane manifest ghcr.io/solidlime/nous:s5-next | jq .
crane config   ghcr.io/solidlime/nous:s5-next | jq '.history[].created_by'
```

`docker` しか無い場合:

```bash
docker history ghcr.io/solidlime/nous:s5-next --no-trunc --format '{{.CreatedBy}}' \
  | grep -iE 'ssh|id_rsa|id_ed25519|auth\.json|credentials|netrc'
```

履歴を見るのが一番速い。`COPY .ssh` や `ADD id_rsa` のような行があれば、
その時点で疑う。ここで見つからなくても、後段のレイヤ展開で確認する（履歴は
`--squash` や multi-stage で消えることがある）。

### 2. 全ファイルの一覧（docker save の場合）

**注意: レイヤは `layer.tar` の中にある。** `tar -tf <layer>` だけでは何も出ない（自分はこれで
一度空振りした）。

```bash
mkdir -p /tmp/imgscan && cd /tmp/imgscan
docker save ghcr.io/solidlime/nous:s5-next -o img.tar
mkdir -p layers && tar -xf img.tar -C layers
for d in layers/*/; do
  tar -tf "${d}layer.tar" 2>/dev/null \
    | grep -E '\.ssh/|id_rsa|id_ed25519|id_ecdsa|auth\.json|\.netrc' \
    | sed "s|^|${d} |"
done
```

`crane export` を使えるならこちらのほうが短い（レイヤを重ねた最終状態を 1 本の tar で返す）:

```bash
crane export ghcr.io/solidlime/nous:s5-next - | tar -tvf - | grep -E '\.ssh/|id_rsa|auth\.json'
```

### 3. 判定

何も出なければ鍵は入っていない。**ディレクトリだけ出た場合は中身を確認する**。
`root/.ssh/` というディレクトリがあるだけなら、鍵は焼かれていない（実例: 下記）。

`authorized_keys` や `known_hosts` は秘密ではないので、名前だけで判断しない。

### 4. 中身の確認（該当したときだけ）

```bash
# 単一ファイルを取り出す
tar -Oxf layers/<layerdir>/layer.tar root/.ssh/id_ed25519 | head -1
```

先頭が `-----BEGIN OPENSSH PRIVATE KEY-----` なら**私有鍵**。即座に漏洩として扱う。
`ssh-ed25519 AAAA...` で始まるなら公開鍵なので、秘密ではない。

### 5. 環境変数・履歴の残骸

```bash
crane config ghcr.io/solidlime/nous:s5-next \
  | jq -r '.config.Env[]?' | grep -iE 'key|token|secret|password'
```

イメージの `Env` に秘密を焼くと、`docker inspect` で誰でも読める。
ここに出た値は「もう漏れている」前提で扱う。

## 漏れていた場合

1. その鍵を**失効させる**（イメージの削除より先。削除してもコピーは残る）
2. `Dockerfile` から該当の `COPY` / `ADD` を消す
3. `.dockerignore` に `**/.ssh`、`**/auth.json`、`**/*.pem` を足す
4. 新しいタグで再ビルド・再発行する
5. 旧タグを GHCR から削除する（`crane delete` は manifest 単位）

## 実績（2026-12-02 に実測）

### `ghcr.io/solidlime/nous:s5-next`（本番が使っている版）

20 レイヤを `layer.tar` まで展開して走査。結果:

```text
us/local/lib/python3.12/site-packages/grpc/_cython/_credentials/roots.pem
us/local/lib/python3.12/site-packages/mcp/client/auth/extensions/client_credentials.py
us/local/lib/node_modules/.../credentials.js など（ライブラリのソース一式）
```

**すべてライブラリのソース（PKI のルート証明書と認証処理のコード）で、鍵ではない。**
`.ssh/` も `id_rsa` も `auth.json` も無い。`docker history` にも鍵を COPY する行は無い（34 ステップ）。

### `ghcr.io/solidlime/pi-agent-container:latest`（配布用）

20 レイヤを走査。ヒットは 1 件だけ:

```text
root/.ssh/
```

**ディレクトリだけ**で、中身のファイルは無い。Dockerfile の
`mkdir -p /run/sshd /root/.ssh`（sshd を入れるため）が作った空ディレクトリ。
私有鍵も公開鍵も焼かれていない。

ただし `docker history` に `COPY contrib/sh-sshd/sshd_config /etc/ssh/sshd_config.agent` が
あり、**sshd が有効なイメージ**であることは事実。中身を確認した:

```text
Port 8282
Include /etc/ssh/sshd_config
```

ベースの `sshd_config` を include し、イメージ既定（`PermitRootLogin prohibit-password` /
`PasswordAuthentication no`）をそのまま使う形。`/root` は bind mount なので、
**ホストの `/root/.ssh/authorized_keys` を置けば外から入れる**。鍵をイメージに焼いていない
ことは確認済みだが、「ホスト側の鍵次第で入れる sshd が 8282 で待っている」ことは
配布時に意識する。

### 手順そのものの落とし穴（実測で踏んだ）

1. レイヤの直下にファイルは無い。`layer.tar` を開く必要がある
2. `docker save` は 800MB〜1.5GB を書くので、1コマンドで 60 秒を超える。
   バックグラウンドで回して完了を待つか、`timeout` を長くとる
3. `grep credentials` は大量のライブラリソースにヒットする。`\.ssh/id_` や `id_rsa`
   のように**鍵のファイル名に絞る**
