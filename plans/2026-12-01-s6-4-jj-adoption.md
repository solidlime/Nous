# S6-4 の VCS を jj に据える（カード #190 / D1 の改訂）

計画書 17.9 は「VCS は jj を正本にし、git は出口」と定めている。カード #190 の実装時に
D1 で「git worktree で通し、jj は後回し」と決めたが、ユーザーの判断で **jj を必須**とする。
この文書は、その差し替えで何が変わり、どこを触るかを実測に基づいて定める。

## 実測（2026-12-01、テストスタック nous-s6test 内）

| 項目 | 実測値 |
|---|---|
| イメージ内 git | **2.47.3**（Debian 13 trixie）。jj の最低要件 2.42.0 を満たす |
| ホストの git | 2.39.5 — **要件未満**。jj を扱うのはコンテナ内に限る |
| jj | v0.47.1（x86_64 musl 単体バイナリ）。`~/` 依存なし、追加ランタイム不要 |
| `jj git init --colocate` | 既存 `.git` を共有して成功 |
| `jj workspace add ../ws1` | **git worktree も同時に張られた**（`Created Git worktree for the new workspace.`） |
| ws1 での git | `git status` / `git add -A` / `git diff --cached` / `git write-tree` すべて動作 |

## 決定的な衝突点（実測）

jj で作業して `jj describe` + `jj new` すると、**ws1 の git HEAD は自動で進む**
（`7d5cdc94`）。一方、正本 repo の git HEAD は `f315fda8` のまま。

つまり既存の凍結・マージ契約は次の2箇所で必ず落ちる。

1. `collect_diff()` の `base_commit = _git("rev-parse", "HEAD", cwd=repo)` と、worktree 側の
   `git reset --hard base_commit` — jj の作業コミットを消してしまう（作業が消える）。
2. `merge()` の `_git("rev-parse", "HEAD", cwd=repo) != base_commit` → `GitFailed("base moved")`
   — jj が worktree の HEAD を進めた時点で、正本は動いていないのに「動いた」と誤判定する。

**「base が動いた」の意味を git の HEAD から切り離さないと、jj は載らない。**

## 決定

### jj-1. jj をイメージに入れる（`Dockerfile`）
リリースの musl tarball を取得して `/usr/local/bin/jj` に置く。バージョンは固定
（`ARG JJ_VERSION=0.47.1`）。git は既に 2.47.3 なので追加作業なし。

### jj-2. 正本 repo を colocate にする（`init_project` / 既存 repo の移行）
`jj git init --colocate` を manager 権限で1回だけ実行する。`.jj` が既にあれば何もしない
（冪等）。ワーカーに `.jj` は書かせない（2750 のまま）。

### jj-3. worktree を `jj workspace add` に替える
`start_task` の `git worktree add -b task/<task>` を `jj workspace add` に置き換える。
workspace 名は `<task>-<actor>`（jj の workspace 名は repo 内で一意）。

**base の語彙を jj に合わせる**: `base_commit` は「workspace 作成時点の `@-`（親）」の
commit id にする。これが正本の HEAD と一致する筈だが、一致検査はしない（jj の作業
コミットは親を変えないため、親の一致だけで「土台が動いていない」を言える）。

### jj-4. 凍結は `jj diff` で取り、戻しは `jj restore`
`collect_diff` は:
- `jj diff --git -r '<base>..@' --from <base> --to @` に相当する unified diff を `jj diff`
  から取る（`-r` の範囲は実装時に確定）。
- 作者情報は `jj describe` に頼らず、**凍結時に diff だけを取り、コミットは作らない**
  （承認前に正本の履歴を作らない。既存 D3 の精神を維持）。
- 戻しは `git reset --hard` + `git clean` ではなく **`jj restore`（作業コピーを親へ戻す）**
  にする。jj の作業コピーは自動スナップショットなので、`git reset` は `.jj` の
  記録と齟齬を生む。

### jj-5. マージは「jj の親が動いていないこと」を要求する
`merge()` の base 検査を `git rev-parse HEAD` から **正本の `jj log -r @-`（または
`jj log -r 'trunk()'`）** に替える。ただし**正本への着地は git の plumbing のまま**にする。

理由: 承認済み patch を index に載せ、`commit-tree` で木を作り、`update-ref` で ref を
動かす、という現行の手順は **jj の外側で木を組み立てる**ので、jj の作業コピーを汚さない。
jj はその後の import で新しい HEAD を拾う（実測: `Done importing changes from the
underlying Git repo.`）。つまり `git で着地 → jj が import` の一方向で整合する。

### jj-6. 起動時の環境変数
jj は `~/.config/jj` を要求しないが、`user.name`/`user.email` が無いと describe で落ちる。
manager が叩くときは `JJ_CONFIG` を一時ファイルに向け、`user.name=nous-manager` を固定する
（正本の config を書き換えない。`_COMMITTER` と同じ思想）。

## 触るファイル

| ファイル | 変更 |
|---|---|
| `Dockerfile` | jj の導入（`ARG JJ_VERSION`、musl tarball、`/usr/local/bin/jj`） |
| `nous/services/dev_worker.py` | `_jj()` を追加、`start_task` / `collect_diff` / `merge` を jj ベースへ |
| `tests/unit/test_dev_worker.py` | jj 経路のテスト（workspace add / restore / base 検査） |
| `tests/unit/test_dev_worker_jj.py`（新規） | jj があれば走るテスト（無ければ skip） |

## テスト方針

- **jj が無い環境では skip**（`shutil.which("jj")`）。CI の大半は jj 無しで走るので、
  既存の git 経路テストを壊さない。
- jj がある環境では、実 repo を作って `start_task → 編集 → collect_diff → merge` を
  1本通す。base が動いた場合に `GitFailed("base moved")` になることも1本。
- `diff_hash` 不一致・`tree_hash` 不一致の拒否は既存テストが担保する（変更しない）。

## 未解決（実装中に決める）

- `jj diff` の範囲指定で「base から作業コピーまで」を正しく表す書式。
  `jj diff --from <base> --to @` が候補。実装時に実機で確認する。
- `jj workspace add` の workspace 名に使える文字（`<task>-<actor>` は英数とハイフンのみ）。
- 既存 repo（`.jj` の無いもの）を colocate にする移行を、`init_project` に置くか
  別関数（`ensure_jj()`）にするか。**既存 repo を持つ利用者を壊さない**ため、後者にして
  `start_task` の入口で冪等に呼ぶ。

## 実測で確定した実装値（2026-12-01、テストスタック内）

| 項目 | 確定値 |
|---|---|
| イメージ内 git | 2.47.3（要件 2.42.0 を満たす）— **apt で入れるだけでよい** |
| jj | v0.47.1、musl tarball → `/usr/local/bin/jj`。追加ランタイム不要 |
| base の語彙 | `jj log --no-graph -r '@-' -T 'commit_id'`。workspace 側と正本側で**同じ値**になる（実測 `2618417d` が両方一致） |
| diff の書式 | `jj --repository <ws> diff --from <base> --to @ --git`。git 形式で出る |
| 二重照合の成立 | **`TREE_MATCH_OK`**。jj の diff を `git read-tree` + `git apply --cached` + `git write-tree` で base に当てた木が、jj の `@` の木と**完全一致**（`e451464e`）。新規ファイル・サブディレクトリも含めて一致 |
| 戻し | `jj restore`（引数なし）が作業コピーを `@-` へ戻す。**新規ファイルも削除**（実測 `Added 0, modified 1, removed 2`）、`@` は empty に戻る（※ 下の「実装後に実測で潰した穴」を見よ——これは半分錯覚） |
| 着地後の整合 | git の `update-ref` で ref を動かしても、jj は import 時に `Reset the working copy parent to the new Git HEAD.` と出して追従。**正本の作業コピーは汚れない** |
| `--name` | `jj workspace add --name t-1 ../ws3` が通る（workspace 名は repo 内一意） |

## 実装後に実測で潰した穴（2026-12-01、実施時の記録）

上の「実測で確定した実装値」のうち **2つが錯覚だった**。全部テストが緑のまま踏んだ。

| 錯覚 | 実際 | 直し方 |
|---|---|---|
| 戻しは `jj restore`（引数なし）でよい | 引数なしは「@ を @- へ」なので、ワーカーが `jj new` や `jj commit` で作業コミットを切っていると **何も戻らない**（`Nothing changed.`）。前のタスクの作業が次のタスクに混ざる | `jj restore --from <base> --to @`。実測で `0 files changed` まで戻る |
| `--repository <cwd>` を常に付ければ repo が確実に決まる | `jj git init --colocate` は「まだ jj repo ではない dir」を対象にするので、`--repository` 付きだと `There is no jj repo in "<repo>"` で落ちる | `--repository` を外し `cwd` で決める |

**テストが緑でも経路は繋がっていないことがある**という #189 の教訓（BLOCK 3回）が、
そのまま別の形で出た。6本が緑なのに、`jj new` を挟むという実運用の1手で全部崩れる。
実機と同じ git 2.47 環境（`/opt/git-2.47/bin` を PATH 先頭に）で初めて落ちた。

| 追加で入れた退避 | 理由 |
|---|---|
| `jj_available()` が **git >= 2.42 も見る** | jj だけ入って git が古い開発機（本ホストは git 2.39.5）で、`jj workspace add` が `Git does not recognize required option: orphan` で落ちる。全タスクが失敗する |
| `start_task` の戻り値に `use_jj` を載せる | テストが「jj 経路かどうか」を知る手段が無かった（`KeyError: 'use_jj'`） |

三構成で緑を実測: jj 無し（skip）/ jj あり・git 古い（git 経路へ退避）/ jj + git 2.47（jj 経路 7本）。

## 実機で残ること

- **イメージのビルドは本ホストからは叩けない**（docker CLI なし、gh CLI なし、CI は
  push 先が main/PR のみ）。代わりに Dockerfile の RUN 行を**同じベースイメージの中で
  そのまま実行**して確かめた: メンバ名・バイナリ・静的リンク・git の版まで一致。
  - tarball の中身は `./` `./LICENSE` `./jj` `./README.md`。ディレクトリ階層が無いので
    `tar -xz --strip-components=1 -C /usr/local/bin jj` は
    **`tar: jj: Not found in archive` で落ちる**。メンバ名は `./jj` でなければならない。
    初版の Dockerfile はまさにここを間違えていて、CI で初めて落ちるはずだった。
  - `jj 0.47.1-d16ee1fc88a72c54142241b079a34bbf3b033bc0`、statically linked。
  - ベースは `Debian GNU/Linux 13 (trixie)`、git **2.47.3**（要件 2.42.0 を満たす）。
- `init_project`（新規 project 作成分）は jj 化していない。`git init -b main` のままで、
  jj は `start_task` の入口で colocate する。

これは「jj を正本にしても、承認機構の git 配管（diff_hash + tree_hash の二重照合）が
そのまま使える」ことの実証。**jj の diff と git の木が同一**だから、片方で凍結して
もう片方で着地させてもズレない。

## 追加で塞いだ穴: 死んだ `/api/dev/projects`

`nous/api/http/routers/dev.py` に `GET/POST /api/dev/projects` が生えており、
`worker.init_project()` / `worker.list_projects()` を呼んでいたが、**`dev_worker.py` に
その2つは存在しなかった**（`grep -rn "def init_project"` が0件）。つまり管理画面から
叩いても必ず 500 になる口だった。起票は「開発ワーカーは既に git repo である project しか
受け付けないのに、それを作る口が無い」という詰まりから。

実装:

- `list_projects()` — `shared/workspace/projects/*` のうち `.git` を持つものだけ返す
  （`{project, path, head, jj}`）。`git rev-parse HEAD` が失敗する commit 前の repo は
  `head=""` で返す（一覧から消して「無い」と見えるより正直）。
- `init_project(name)` — 既にあれば `created=False` で返す（冪等）。無ければ
  `git init -b main` → README 1行 → 初回 commit まで済ませる。**空 repo を作らない**
  のが要点で、`git worktree add` も `jj workspace add` も commit を要求する。
- ルーターの `ValueError` → 400。`_project()` の検査は `ValueError` を投げるのに、
  `GitFailed` しか捕まえていなかったので、名前が不正だと 500（= サーバー障害）に見えた。

複雑度: ルートを `register_dev_routes` の中から**モジュール水準の `dev_projects`** へ出して
`mcp.custom_route(path, methods)(dev_projects)` で束ねた（`register_dev_routes` の
cc が 46 まで上がっていた。`_worker`/`_body`/`logger` はどれもモジュール水準なので出せる）。

回帰: `tests/unit/test_dev_routes.py` に GET / POST / 不正名の3本、
`tests/unit/test_dev_worker.py` に init の冪等・不正名・一覧フィルタの3本。
**このルートには今まで1本もテストが無かった**（`grep -rn register_dev_routes tests/` は
fixture の1行だけ）。

## 実機（テストスタック内）で1周させて出た3件目

コンテナに jj を置いて（`/usr/local/bin/jj`）、新しいブランチを clone し、
`init_project → start_task → 編集 → collect_diff → 承認 → merge` を実物の lease と
git 2.47.3 で流した。

最初に落ちたのが **`git commit: Author identity unknown`**。`init_project` の初回 commit を
素の `_git("commit", ...)` で呼んでいたため、git の global 設定が無いイメージでは
必ず落ちる。ローカルのテストが緑だったのは、このホストに global 設定があるから。
`merge` は `_COMMITTER` を渡していたのに、`init_project` だけ抜けていた。

- 修正: `_git(*_COMMITTER, "commit", "-q", "-m", "init", cwd=repo)`。
- 回帰: `test_init_project_needs_no_global_git_identity`（`GIT_CONFIG_GLOBAL=/dev/null`
  で作者を消して呼ぶ）。修正前はこの条件で `Author identity unknown` になることを
  コンテナで実測済み。

教訓: 「テストが緑」は「環境が揃っている」ことの証明でしかない。作者・HOME・PATH の
ように、開発機にだけある前提は3つ目が出る。

## 実機 E2E（テストスタック、2026-12-01）

コンテナに jj 0.47.1 を置き（`/usr/local/bin/jj`）、新しいブランチを clone して実物で流した。

| 段 | 結果 |
|---|---|
| `jj_available()` | `True`（git 2.47.3） |
| `init_project` | `created=True`、README 1行の初回 commit まで成功 |
| `list_projects` | 作った project が `head` 付きで出る |
| `start_task` | `use_jj=True`、worktree に `.jj` が有る |
| 編集 → `collect_diff` | `new.txt | 1 +`、patch に `+hello`、作業コピーは戻る |
| 承認 → `merge` | `merge commit == repo HEAD`、正本に `hello` が着地 |
| jj が無い経路 | 同コンテナで jj を外すと `jj_available()=False` → git 経路で同じ1周が通る |

**actor 権限での書き込みも実測**（ここが通らないと diff が常に空になる静かな失敗になる）:
worktree は `uid=20000, gid=2000` に渡り、`setpriv --reuid 20000 --regid 2000` で作った
`actor.txt` を `collect_diff` が `actor.txt | 1 +` として拾い、`restore --from base --to @`
で消えることまで確認。

## 詰まった点（記録）

- lease を使い捨ての Python プロセスから取ると解放されず、次の実行が
  `WorkerBusy: worker:dev is held by herta until ...` で止まる。TTL は 1800 秒。
  → 実測時は `resource_leases` の `released_at is null` を `ss._release()` で解放した。
  ワーカー本体（`run_worker`）は成功・失敗どちらでも解放するので、運用では起きない。
- 台帳のテーブル名は `leases` ではなく `resource_leases`（`pragma table_info` で確認）。
