# S6-1 共有 sandbox（カード #187）

正本は `マルチエージェント環境 構築計画書.md` 12.5.3 / 12.5.8 G7 / 17.3〜17.5。この文書は S6-1 の実装契約だけを持つ。

## 完了条件（カード）

2体が同じ開発領域を actor/lease 付きで使い、同じファイルの同時編集が lease で直列化される。
G7 のうち本カードが受け持つもの: **非root・setgid・lease・ワーカーが `projects`/`.git` へ書けない・期限切れ lease のプロセスグループ停止・root と管理トークンから私的記憶へ迂回不可**。
browser context の破棄は G2（共有ブラウザ）の担当なので本カードでは扱わない。

## 領域（host = `${DATA_ROOT}`、manager から `/data`）

| host | container | mode | 備考 |
|---|---|---|---|
| `shared/workspace` | `/workspace` | 02775 setgid, group agents | |
| `shared/workspace/projects/<p>` | `/workspace/projects/<p>` | 2750 root:agents, 0640 | ワーカー RO。`.git` も同様 |
| `shared/workspace/worktrees/<t>-<a>` | 同 left | sticky 3775 の親 + **本体は 0700, owner=actor** | ワーカー RW。0700 が無いと同じ group の別 actor が隣に書ける（S6-5 / #196 で実測して穴と判明。sticky は削除だけを防ぐ） |
| `shared/artifacts` | `/artifacts` | 02775 setgid | |
| `sandbox-homes/<actor>` | `/home/<actor>` | 0700 owner=actor | 私的 home |
| `runtime/sandbox_leases.sqlite` | — | 0600 | lease 台帳（下記） |

`projects` は umask 027 相当（0640/2750）で作る。`worktrees`/`artifacts`/`workspace` は umask 002 相当（0664/2775）。mode は manager が host 側で明示的に付ける（container 内 umask に依存しない）。

## actor / uid

- 共有グループ `agents` GID = `SANDBOX_SHARED_GID`（既定 2000）
- actor の UID = 20000 + 連番。割当は `shared/.actors.json` に永続化（`{actor: uid}`、追記のみ）
- actor は「ペルソナ ID」と同一視する（S6-1 では actor = persona）
- 共有コンテナ内に同名ユーザーを作る（`useradd -u <uid> -g <gid> -M -d /home/<actor>`）。既存ならスキップ

## コンテナ

- 名前 `nous-shared-sandbox`、ラベル `com.nous.shared=1`、`com.docker.compose.project=nous-sandbox`
- イメージ `SANDBOX_SHARED_IMAGE`（既定 `SANDBOX_IMAGE`）
- `--user 0:0` で `sleep infinity`。**管理操作（ユーザー作成・chown・lease 失効時の kill）だけが root**。作業用 `/shared/exec` は必ず `--user <uid>:<gid>` で落とす
- マウントは上表のみ。`persona/`・`config/`・`runtime/`・DB・鍵は渡さない
- network は既存の許可リスト機構に従う

## HTTP 契約（sandbox-manager に追加、既存 `X-Sandbox-Token` 認証）

```
POST /shared/lease/acquire  {resource_key, actor, ttl_seconds?} 
  200 {status:"ok", lease_id, generation, expires_at}
  409 {status:"busy", held_by, expires_at}
POST /shared/lease/release  {lease_id}
  200 {status:"ok"} / 404 {status:"error", message}
GET  /shared/leases         200 {leases:[{resource_key, lease_id, owner_id, generation, expires_at}]}
POST /shared/exec  {actor, command, cwd?, lease_id, timeout_seconds?}
  200 {status:"ok"|"error", exit_code, stdout_tail, stderr_tail, truncated}
  403 lease が無い/他人のもの/期限切れ
POST /shared/run   {actor, command, cwd?, lease_id}
  200 {status:"ok", pgid}   # setsid で独立プロセスグループ、失効時に kill される
GET  /shared/status        200 {container, running, gid, actors:{...}, layout:{...}}
```

`lease_id` は必須。lease の無い exec は拒否する（計画書 9 章「lease の無い操作は拒否する」）。

## lease 台帳

sqlite `runtime/sandbox_leases.sqlite`、`resource_leases(lease_id PK, resource_key, owner_id, generation, status, expires_at, released_at, pgid, created_at)`。
部分一意 `UNIQUE(resource_key) WHERE status='active'`。再貸出は新しい行で `generation` を単調増加。
`status`: active → released | expired。
`pgid` は `/shared/run` が記録する（失効時に `kill -TERM -<pgid>` → 5 秒 → `kill -KILL -<pgid>`）。

sweeper は manager の lifespan で 5 秒間隔。失効処理: pgid kill → status='expired' → `released_at` 記録。

> **計画書との差分**: 正本は `runtime/orchestrator.sqlite`（16.1）。manager は `/data` しか永続マウントを持たず `APP_ROOT/runtime` に書けないため、S6-1 では `${DATA_ROOT}/runtime/sandbox_leases.sqlite` に置く。S6-2 で orchestrator.sqlite を起こすときにこのテーブルを移す（`shortcut:` コメントをコードに残す）。

## nous 側

- `nous/application/chat/tools/shared_dev.py`: manager を叩くクライアント（`acquire` / `release` / `exec` / `run` / `leases`）。URL・token は `sandbox_settings()` と同源
- `nous/api/mcp/_tools_dev.py` + `tools.py` への登録: モデル向けツール `dev_workspace(op=lease|release|exec|status, ...)`
- 失敗は `{status:"error", message}` で返し、例外を投げない（既存 sandbox ツールと同じ契約）

## 試験

- unit（docker 無し・`_call` 差し替え）: mode/setgid の付与、uid 割当の永続化、lease 排他と 409、失効 sweeper が pgid kill を出すこと、lease 無し exec の 403、actor 不一致の 403
- e2e（テストスタック実機）: 2 actor が同一 `worktree:demo` を奪い合い 409 → 解放後に取得、同一ファイル同時編集が直列化、`/shared/run` のプロセスが lease 失効で消える、actor が `projects/` に書けない（EACCES）、私的記憶へ到達しない（DB 非マウント + 管理トークンがコンテナ env に無い + 認証なしの nous API が 401）

## 非目標

- 共有ブラウザの lease（G2）
- worktree の commit/diff/merge は manager が担う（承認キューは S6-4 / #190）
- `orchestrator.sqlite` への統合（S6-2 / #188）
