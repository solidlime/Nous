# S6-4 開発ワーカーと承認キュー（カード #190）

正本は `マルチエージェント環境 構築計画書.md` 第7章 / 12.5.3 / 16.3 / 16.5 / 17.9。この文書は S6-4 の実装契約だけを持つ。

## 完了条件（カード）

依頼 → diff 提示 → 承認 → マージ の一連が実機で通り、**diff_hash 不一致でマージが拒否される**。

## 決定（このカードで固定する。実測の根拠つき）

### D1. VCS は git にする。jj は S8 送りにする

計画書 17.9 は jj を正本に定めているが、`git` すらイメージに入っていない状態から jj を入れるのは段数が多すぎる（jj は `git >= 2.42` を要求し、この環境の git は 2.39.5 で `jj workspace add` が落ちる。回避に `git.colocate=false` が要る——17.9 の実測に記録済み）。

- **このカードでは git worktree + reset/apply で通す**。承認キュー・diff_hash 固定・manager だけが正本を書く、という**構造は jj でも同じ**なので、VCS の差し替えは後からできる
- jj への移行は別カード（#198 の移行作業と同じ層）。ここで jj を入れると、承認機構の検証と VCS の検証が混ざってどちらが壊れたか分からなくなる
- この決定は計画書 17.9 の「jj を正本」を**否定しない**。順序を「git で承認機構を先に閉じ、jj へは同じ構造のまま差し替える」に変えるだけ

### D2. 編集はワーカー、diff の固定と着地は manager

計画書 171 行 / 916 行の分担をそのまま実装する。ワーカー（開発 Pi）は自分の worktree を編集するだけ。**`add` / diff の固定 / `merge` は manager が実行する**。

- ワーカー: `pi --cwd /workspace/worktrees/<task>-<actor>` を manager の `/shared/run` で actor 権限で走らせる。編集以外（commit / 正本への書き込み）はさせない
- manager: 作業後に `git add -A` → `git diff --cached` で**固定した unified diff を取る** → `sha256` を `approvals.diff_hash` に、`git write-tree` の結果を `tree_hash` に書く → patch を `artifacts/` に保存 → worktree を `git reset --hard` で元に戻す
- 正本 `projects/<p>` は group 読み取りのみ（2750）。ワーカーが直接 commit する経路は権限で存在しない（S6-1 の実装済み）

### D3. merge は `git apply` で base_commit に再適用し、tree を照合する

`git merge` を使うと、承認時と着地時の間に行が動いた場合に**承認した diff と違うものが入る**（コンフリクト解決の結果が人間の見ていない形になる）。計画書 16.5 の「承認後に中身が変われば失効」を構造で守るには、こうする:

1. 正本 `projects/<p>` の現在 HEAD が `base_commit` と一致するか確かめる（**動いていたら 409。rebase はしない**）
2. `approvals.diff_hash` と手元の hash を比べる（**不一致なら 409 で拒否**）
3. 一時 index に `git apply --cached` で当て、`git write-tree` の結果が `approvals.tree_hash` と一致するか見る
4. 緑なら `git commit-tree` + `git update-ref` で branch を進め、作業ツリーを `git checkout` で揃える

「diff が変わったら失効」を、**hash の比較2箇所**（diff と tree）で判定できる形にする。

### D4. 検証は manager が回す。ワーカーの自己申告を信じない

計画書 916 行: 「再検証 → manager が merge」。merge の直前に、`projects/<p>` の検証コマンド（リポジトリ直下の `.nous/verify.sh` があればそれ）を実行し、非0なら merge しない。ワーカーが「テストは通りました」と言う経路は作らない。

**`.nous/verify.sh` が無ければ検証は skip し、その事実を応答に含める**（`{"merged": true, "commit": ..., "verified": false}`）。`pytest` を勝手に叩くと、プロジェクトごとに言語も回し方も違うので外す。

### D5. 予算と lease は既存を再利用する

- 開発ワーカーは `resource_key='worker:dev'` の lease を取る（**同時1**。計画書 12.5.3 の初期値）
- 作業自体は `worktree:<task>` の lease を別に取る（ファイル単位の排他）
- 予算は `OrchestratorLedger.check_budget` を使う。新しい予算機構を作らない
- ワーカーの Pi プロセスは `SchedulerWorker` の `job` として走らせ、`kind="dev"` にする（`recur` を張らないので1回で閉じる。#189 で踏んだ「永久再武装」を繰り返さない）

## 台帳スキーマ（`runtime/orchestrator.sqlite` に追加）

計画書 16.3 の `approvals` を、このカードで実際に使う列に絞って作る。

```sql
CREATE TABLE IF NOT EXISTS approvals (
    approval_id   TEXT PRIMARY KEY,
    job_id        TEXT NOT NULL,
    project       TEXT NOT NULL,
    base_commit   TEXT NOT NULL,
    diff_hash     TEXT NOT NULL,
    tree_hash     TEXT NOT NULL,          -- 適用後の木。merge で照合する
    patch_ref     TEXT NOT NULL,          -- artifacts 配下の unified diff
    summary       TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending/approved/rejected/merged/expired
    reviewer      TEXT,
    decided_at    TEXT,
    expires_at    TEXT NOT NULL,          -- 期限切れ pending は expired で確定（16.5）
    created_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS approvals_pending_job
    ON approvals(job_id) WHERE status = 'pending';
```

- 行は**不変**。差し替えは新しい行（16.3）
- `expires_at` の既定は 24h（人間が寝ている間に承認待ちが無限に溜まらない）

## HTTP 契約（nous サーバー側。既存 `_resolve_request` の認証に乗せる）

```
POST /api/dev/task          {persona, project, instruction}
  202 {job_id, worktree, lease_resource}
  409 {detail: "worker busy"}      # worker:dev の lease が取れない
  400 {detail: ...}                # project 不在 / 命令が空

GET  /api/dev/approvals?project=
  200 {approvals: [{approval_id, project, base_commit, diff_hash, tree_hash,
                    summary, status, created_at, expires_at}]}
  # 既定は active project のみ。?project=__all__ で横断（計画書 8章の決定）

POST /api/dev/approvals/{approval_id}/decide   {decision: "allow"|"deny", reviewer}
  200 {approval_id, status}
  404 未知 / 409 既に決定済み / 410 期限切れ

POST /api/dev/approvals/{approval_id}/merge    {diff_hash}
  200 {merged: true, commit}
  409 {detail: "diff hash mismatch"}     # ★完了条件の核心
  422 {detail: "verification failed", ...}
  409 {detail: "not approved"}
```

## 実装ファイル

| ファイル | 役割 |
|---|---|
| `nous/services/approvals.py` [新] | `approvals` 表の口（計画書 981 行の想定位置）。`request` / `decide` / `pending` / `expire` / `claim_for_merge` |
| `nous/services/dev_worker.py` [新] | worktree 作成・patch 適用・diff 固定・検証・merge。**git を叩くのはここだけ** |
| `nous/api/http/routers/dev.py` [新] | 上の4 EP |
| `nous/api/mcp/_tools_approval.py` [新] | `approval(op=request|decide|merge)`（権限クラスをまたがない。12.5.9） |
| `nous/main.py` | `kind="dev"` のハンドラ登録 |
| `nous/api/http/static-next/tabs/dev.js` | 承認キューの表示と decide/merge の配線 |

## 検証（実機。テスト緑では判定しない）

テストスタック `nous-s6test-v2`（or 新タグのイメージ）で:

1. `POST /api/dev/task` で依頼 → worktree ができる
2. ワーカーが patch を返し、`diff_hash` が固定される
3. `GET /api/dev/approvals` に1件出る
4. **diff_hash を偽って merge → 409 で拒否される**（完了条件）
5. 正しい hash で decide(allow) → merge → 正本の branch が進む
6. 正本を直接 `git commit` しようとする操作が権限で失敗する（ワーカーは RO）

## 引き継ぎログ

### 2026-12-02 04:5x / 実 HTTP で完走。D1 は jj 移行で上書き済み（実測）

**D1 の「git worktree で通す」は `plans/2026-12-01-s6-4-jj-adoption.md` が上書きした。**
jj は必須（ユーザー判断）。ワーカーの workspace と diff の凍結は `jj workspace add` /
`jj diff --from <base> --to @` / `jj restore --from <base>` で行い、git は「正本の HEAD」
「`apply --cached` → `write-tree` → `commit-tree` → `update-ref`」の出口として残る。
`collect_diff` の `tree_hash` は jj の `@` から `rev-parse <commit>^{tree}` で取るので、
D3 の二重照合はそのまま成立する（実測で git 配管の木と一致）。

#### 実測（コンテナ `nous-s6test`、jj 0.47.1 / git 2.47.3、commit `aca7ea3b`）

サーバーを実際に立て（`NOUS_WORKERS__SCHEDULER_ENABLED=false`、uvicorn +
`mcp.streamable_http_app`）、curl だけで以下の順を踏んだ。**テストではなく実 HTTP。**

| # | 操作 | 結果 |
|---|---|---|
| 1 | `POST /api/dev/projects {project: e2e}` | 201 `created: true` |
| 2 | `POST /api/dev/task` | 202 `use_jj: true`、`worktree=…/worktrees/<task>-e2e` |
| 3 | 同時に2件目の `POST /api/dev/task` | **409 `worker busy`**（同時1） |
| 4 | ワーカー1サイクル（`SchedulerWorker.run_cycle` + `main._run_dev_job`） | ジョブ `done`、`diff_ready` |
| 5 | `GET /api/dev/approvals?project=e2e` | `pending` 1件、`diff_hash` / `tree_hash` / `patch_ref` 付き |
| 6 | 未承認で `merge` | 409 `not approved` |
| 7 | `decide {decision: allow}` | 200 `approved` |
| 8 | **承認済み + 誤った `diff_hash` で `merge`** | **409 `diff hash mismatch`**（完了条件の核心） |
| 9 | 拒否直後の正本 | HEAD は base のまま（ref を動かさない = D4） |
| 10 | 正しい `diff_hash` で `merge` | 200 `{merged: true, commit}`, 正本が進み中身も反映 |
| 11 | 同じ approval を再 `merge` | 409 `not approved` |

**承認後の改竄は着地に入らない。** 承認後に worktree の README へ行を追記してから
`merge` すると、`merge` は凍結 patch（`approvals/<job>.patch`）を `base_commit` に
当てて `tree_hash` を照合するので、追記は正本に入らず承認済みの内容だけが着地した。
「承認後に中身が変われば失効」は `diff_hash`（呼び出し側が提示）と `tree_hash`
（patch が承認時の木を再現するか）の二段で担保されている。

#### この検証で見つけて直した2つの穴

1. **dev 依頼が自律設定と静穏時間で黙って止まる**（`scheduler_worker.py`）。`_assert_awake`
   が `INBOX_JOB_KIND` 以外すべてに autonomy を課していたので、`work_start=-1`（夜だけ動く）
   の人形は日中 `outside_active_hours` で defer され、`_in_quiet_hours` は dev も
   静穏時間に巻き込んでいた。inbox と dev は「人間か他のペルソナが積んだ依頼」なので
   autonomy を通さない（`respect_autonomy=kind != INBOX_JOB_KIND` → 両方 False）。
2. **worker busy で依頼が消える**（`main._run_dev_job`）。`WorkerBusy` を
   `{"action": "busy"}` の**正常結果**で返していたため、`run_cycle` が成功と見て
   `JOB_DONE` で閉じ、依頼が黙って消えた。`QuietHoursError`（=後回し）へ投げ直し、
   PENDING のまま次の巡回で lease が明けていれば走るようにした。
3. （追加）**`worktrees/` が無いデータ root で `jj workspace add` が落ちる**。
   layout を作る `shared_sandbox._ensure_layout()` は sandbox コンテナを起こすときしか
   呼ばれないので、一度も sandbox を踏んでいない root では空だった。`start_task` の
   入口で冪等に呼ぶ（mode は契約どおり 2775 = setgid）。

#### 残っている穴（このカードの外）

- なし（`due_jobs` の ISO 文字列比較は本コミットで塞いだ。下記）。

4. （追加）**`due_jobs` が ISO 文字列で期限を比べていた**。保存は `get_now()` の
   `+09:00` 付き ISO なので本番は揃うが、`now` に別オフセット（UTC）を渡すと
   `"...+00:00" <= "...+09:00"` が辞書順で嘘になり、期限の来たジョブを丸ごと
   見落とす（実 HTTP の検証スクリプトで踏んだ）。`datetime.fromisoformat` で
   実時刻として比べる（保存形式は変えない）。
