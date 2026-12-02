# S6-6 共有ブラウザ（G2 の判定と lease 設計）

対象: 計画書 12.5.3 / 12.5.8 の G2、フェーズ2.5 の「共有ブラウザ」。
測った日: 2026-12-02。測った場: テストスタック `nous-s6test-v2`。

## 1. G2 の5項目（実測）

| # | 要求 | steel-browser | 判定 |
|---|---|---|---|
| ① | amd64 の固定タグが実在 | `ghcr.io/steel-dev/steel-browser:latest` で動いた | **可** |
| ② | 非root で Chromium sandbox が動く | **不可**。`--no-sandbox --disable-setuid-sandbox --no-zygote` で起動しており、他に手段が無い | **不可** |
| ③ | 認証状態の注入 | `POST /v1/sessions` に `userDataDir` を渡せる作りだが、API 面は未検証（②で落ちたので続行せず） | 未検証 |
| ④ | 常駐依存（DB等） | 無し。単一イメージ + nginx:9223 → chromium:9222 の proxy のみ。`Dockerfile`+`api/nginx.conf` で確認 | **可** |
| ⑤ | 実行時メモリ | 558 MiB（1920x1080、セッション1本、`docker stats`） | **可** |

### ②の実測根拠（推測ではない）

```text
$ docker exec steelprobe tr '\0' '\n' < /proc/231/cmdline | grep sandbox
--no-sandbox
--disable-setuid-sandbox
--no-zygote

$ ls /usr/lib/chromium/          # chrome-sandbox が無い
chromium  libEGL.so  ...

$ docker run --rm --user 20000:20000 ... chromium --headless=new --dump-dom about:blank
No usable sandbox! ... please install the chromium-sandbox package ...
```

**イメージの問題ではなくホストカーネルの問題**。同じホストで Playwright 側も:

```text
$ unshare -U true            # 非rootでもrootでも
unshare: unshare failed: Invalid argument
```

カーネル `4.4.302+`（Synology DSM の NAS）。user namespace が無効で、
`/proc/sys/user/max_user_namespaces` も存在しない。`--cap-add SYS_ADMIN` でも
`apparmor=unconfined` / `seccomp=unconfined` でも変わらない（全て実測）。

つまり **このホストでは Chromium の SUID/userns sandbox は原理的に張れない**。
どのブラウザイメージを選んでも同じ。`--no-sandbox` が唯一の選択肢になる。

### そのうえで steel-browser を採らない理由

`--no-sandbox` で動かす前提なら、steel-browser の利点（CDP proxy・セッション API・
開発者向け UI）は要らない。**欲しいのは「lease で1ジョブだけに貸す CDP エンドポイント」**
だけで、それは既存の Playwright で足りる。加えて steel-browser は ②の要求を
構造的に満たせない（`--no-sandbox` を焼き込んだ独自 chromium ビルド）。

→ 計画書 12.5.8 の不合格時の代替どおり **Playwright（isolated + storage-state）** に切り替える。
lease の枠組み（actor / resource_key / timeout / crash 解放）は変えない。

## 2. 何を作るか

期待する構造（`plans` と 12.5.3 から読んだ形）:

- **1つの実行サービス**を共有し、ジョブ所有者（actor）が lease を取って貸し借りする
- lease の無い操作は拒否する
- timeout とクラッシュの**両方**で解放される
- 認証 profile は「意図して共同利用する用途」ごとに分ける（全員の cookie を混ぜない）
- 同時数は初期 1

最小の形:

1. `nous/services/shared_browser.py` — `shared_sandbox.py` と同じ骨格
   - `POST /shared/browser/lease/acquire` → `resource_key="browser:default"`（または profile 名）
   - `POST /shared/browser/lease/release`
   - lease を持たない actor の `POST /shared/browser/cdp` は 403
2. 実体: 1本の Chromium（`--headless=new --no-sandbox --remote-debugging-port`）を
   `setsid` で起こし、pgid を lease 行に載せる（`shared_sandbox` と同じ手口）。
   失効 sweeper が pgid を落とす＝**timeout 解放**。
3. クラッシュ解放: ブラウザのプロセスが死んだら sweeper が `active` のままの lease を
   回収する（pgid の生存確認）。lease が残ると誰も借りられなくなるため。
4. 認証 profile: profile 名ごとに `user_data_dir` を分ける。lease の `resource_key` が
   そのまま profile 名（`browser:<profile>`）。**profile を跨いだ cookie 共有はしない**。
5. 呼び出し側: `nous/application` 側は CDP の URL を受け取って Playwright で繋ぐだけ。

**測るべきこと（このカードの完了条件）**: lease 取得 → 操作 → **timeout 解放** → **クラッシュ解放**
を実機で観測する。特にクラッシュ解放は「プロセスを kill -9 しても lease が戻る」こと。

## 3. 未決（人間に判断を仰ぐ）

- ブラウザ用イメージ: `mcr.microsoft.com/playwright:v1.62.0-noble` を別サービスで常駐させるか、
  既存の nous イメージに Playwright と Chromium を焼き込むか。前者はイメージが太る（1.7GiB 前後）、
  後者は nous 本体が太る。**S6-6 では後者を採る**（常駐サービスを増やさない。ブラウザは
  lease 待ちの間はプロセスを起こさない）
- `--no-sandbox` を許容することの明記。**これは G2 の②に対する例外**であり、
  「強い敵対境界ではない」（12.5.3 の分離と同じ位置づけ）と計画書に書く必要がある

## 4. 到達点（2026-12-02 夜）

### 4.1 G2 の判定

**不合格（②が構造的に不可）**。ただし不合格の理由が「イメージの選択ミス」ではなく
**ホストカーネルの制約**（user namespace 無効、`unshare -U` が `EINVAL`）なので、
別のブラウザ実装に替えても同じ。したがって計画書 12.5.8 の不合格時の代替に従い
**Playwright（isolated + storage-state）で続行**した。lease の枠組みは steel-browser
前提のまま通用した（actor / resource_key / timeout / crash）。

①amd64 固定タグ・④常駐依存・⑤メモリは全て可だったので、**ブラウザを共有する設計自体は
成立する**。落ちたのは Chromium の sandbox だけであり、これは 12.5.3 が既に
「強い敵対境界ではない」と位置づけている分離の話であって、lease の話ではない。

### 4.2 作ったもの

`nous/services/shared_browser.py`（722行）+ `tests/unit/test_shared_browser.py`（22ケース）。

- 台帳 `<data_root>/runtime/browser_leases.sqlite`（`shared_sandbox` と同じ骨格）
- `POST /shared/browser/lease/acquire|release`、`POST /shared/browser/cdp`、`GET /shared/browser/leases`
- `resource_key = browser:<profile>`。**profile ごとに `user_data_dir` を分ける**ので、
  cookie は跨がない（actor 識別が壊れない）
- 実体は lease 取得時に `setsid` で起こし、pgid を台帳に載せる。待機中はプロセスを起こさない
- 同時数は 1（`resource_key` の partial unique index で表現。`status='active'` のみ一意）

認証（`_auth`）は sandbox-manager のトークン判定を再利用している。規則を二重に持たない。

### 4.3 実機で測ったこと（テストスタック `nous-s6test-v2`、10/10 PASS）

`scripts/g2_shared_browser_probe.py` をコンテナ内で実行:

1. lease 取得 → Chromium 起動 → CDP で `Page.navigate` と cookie 書き込みまで通る
2. 別 actor の acquire は `409 busy`
3. lease 無しの `/shared/browser/cdp` は 403
4. **timeout 解放**: sweeper が失効 lease を回収し、pgid が死に、次の actor が借りられる
5. **クラッシュ解放**: ブラウザを `kill -9` しても sweeper が `active` を回収して次の actor が借りられる
6. プロセスグループごと死ぬ（`kill -9` 後の `_alive(pgid)` が偽）
7. `_await_exit` が実際に待つ（0.40 秒で確認）
8. profile を分けた2つの lease は衝突しない
9. 解放後も CDP に繋がらない（`_close_browser` が効いている）
10. 参考: steel-browser の `--no-sandbox` 実測（表 1）

### 4.4 実測で見つかった穴: pgid は名前空間を跨がない

**これは推測ではなく、実測で踏んだ。** 台帳は sandbox-manager と nous で共有している
（同じ `/data`）。nous 側でブラウザを起こすと nous の名前空間での pgid（例 1347）が
台帳に載る。sandbox-manager の sweeper はそれを見て**自分の**名前空間の 1347 の生死を
確かめ、居なければ「クラッシュ」と判定して lease を回収した。

実測の出力:

```text
acq ok
start ok None
before release {'status': 'crashed', 'pgid': 1347, 'cdp_url': 'http://127.0.0.1:9222'}
alive True
```

nous 側では `alive True` なのに、台帳の状態は既に `crashed`。**動いているブラウザの
cookie が消える**（profile を消すため）。同時に、別の名前空間の同じ番号の無関係な
プロセスグループを `_kill_group` が撃ち得る。

修正:

- 台帳に `pid_ns` 列（`/proc/self/ns/pid`）を足す。既存 DB には `ALTER TABLE` で後付け
- `_expire_due` は**別の名前空間の行を生死判定しない**（期限だけ見て回収する）
- `_kill_group` の入口 `_known_pgid` も名前空間を見る（殺す経路を1箇所で塞ぐ）
- 回帰テスト `test_expire_skips_rows_from_another_pid_namespace`:
  別名前空間の行に対して `_alive` も `_kill_group` も**呼ばれない**ことを assert

**残る限界**: 台帳の行を書いた側の名前空間が消えた場合（コンテナ再作成）、その行は
期限まで回収されない。`created_at` からの経過で諦める掃除は入れていない（誤爆の方が
高くつくため）。期限は既定 900 秒なので、最悪でも 15 分で自然に消える。

### 4.5 同時数

初期 1（計画書 11章の保守的な設計値）。`resource_key` の partial unique index で
構造的に保証しているので、2 本目を許すときは index を外すのではなく
`resource_key` にスロット番号を含める（`browser:default#2`）。
