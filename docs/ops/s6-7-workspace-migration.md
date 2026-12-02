# S6-7: 旧 sandbox から共有 sandbox への移行と rollback（計画書 12.5.3）

計画書 12.5.3 の移行5段階を、実行できる手順とテストにしたもの。実装は
`scripts/migrate_workspace_to_shared.py`、テストは
`tests/unit/test_migrate_workspace_to_shared.py`（21本）。

## 前提: 2つの workspace は同じ場所を指していた

| | 旧 `<persona>-sandbox` | 共有 `nous-shared-sandbox` |
|---|---|---|
| ホスト側 | `${DATA_ROOT}/persona/<persona>/workspace` | `${DATA_ROOT}/shared/workspace` |
| コンテナ内 | `/mnt/nous/workspace` → `/root/workspace`(symlink) | `/workspace` |
| 定義 | `nous/services/sandbox_manager.py:264-289` | `nous/services/shared_sandbox.py:62-77` |

どちらの `DATA_ROOT` も本番 compose の `${DATA_ROOT}/data:/data` の内側
（`docker-compose.yml:97`、`NOUS_DATA_ROOT: /data`）。つまり移行は
**同じボリューム内の rename 相当**で、コンテナ境界もファイルシステム境界も跨がない。
だから tar も rsync も要らず、`shutil.copytree` で足りる。

移行先の `/workspace/projects` は既存の規約（`shared_sandbox.py:62-70`）に合わせる。
プロジェクトはそこへ置き、worktree と artifacts は `/workspace/worktrees`、
`/workspace/artifacts` に残す。

## 5段階

すべて `--data-root` を1つ受け取る。journal は
`${DATA_ROOT}/shared/migration/journal.json` に置き、**宛先を書く前に**保存する
（途中で落ちても rollback が何を消すべきか知っている）。

### ① backup — 既存スクリプトを呼ぶ（書き直さない）

```bash
.venv/bin/python scripts/migrate_workspace_to_shared.py backup --data-root data --out backups/
```

内部で `scripts/backup_restore.py backup --data-root … --out …` を `subprocess` で呼ぶだけ。
戻り値はそのまま伝播する（失敗を握りつぶさない）。
**注意**: `backup_restore.py` は `persona/` と `config/` しか取らない。`shared/` は
バックアップ対象外（`EXCLUDED` `scripts/backup_restore.py:47-53`）なので、
共有側の中身は ①時点ではまだ空 = 失うものが無い。移行後に取るバックアップは
`shared/` を含まないことを意識しておく（必要になったら `--data-root` ごと別途取る）。

### ② apply — 共有してよいプロジェクトだけ移す

```bash
.venv/bin/python scripts/migrate_workspace_to_shared.py apply --data-root data --dry-run   # 下見
.venv/bin/python scripts/migrate_workspace_to_shared.py apply --data-root data
```

- **元は消さない**（写すだけ）。これが rollback の前提。
- 隠しファイル（`.git` など）も写す。落とすと「件数は合うが中身が別物」になる。
- `--persona herta` で対象を絞れる。既定は `persona/*/workspace/*` 全部。
- 2回流しても中身が同一なら何もしない（冪等）。
- **同名衝突**は中身を比べて分岐する: 同一なら何もしない、違えば
  `<persona>-<name>` で退避する（計画書 17.3）。

### ③ verify — 新旧で同じものを見ているか

```bash
.venv/bin/python scripts/migrate_workspace_to_shared.py verify --data-root data
```

`journal` の各 entry について、移行元・移行先の両方の manifest（相対パス → SHA-256）を
取り直して比べる。**件数だけでは足りない** — 1バイトの差も落とす。
報告は3種: `missing`（宛先に無い）/ `changed`（hash 違い）/ `extra`（宛先にだけある）。
加えて**移行元が消えていたら失敗**にする（rollback できない状態を緑と呼ばない）。

### ④ retire — 旧コンテナは read-only で保管

```bash
.venv/bin/python scripts/migrate_workspace_to_shared.py retire --data-root data
```

`docker stop <persona>-sandbox` のみ。**`docker rm` は決して呼ばない**
（テストで固定してある）。コンテナ名を残したまま停止して保管し、ログには
`docker start <name>` で戻せることを書く。新しい `nous-shared-sandbox` は
別名なので衝突しない。

### ⑤ rollback — 旧コンテナの起動で戻す

```bash
.venv/bin/python scripts/migrate_workspace_to_shared.py rollback --data-root data --dry-run
.venv/bin/python scripts/migrate_workspace_to_shared.py rollback --data-root data
docker start herta-sandbox        # 旧コンテナを起こせば元の workspace に戻る
```

rollback は **journal が記録した宛先だけ**を消す。具体的には:

- 移行で作ったディレクトリのみ。移行前から在ったものは触らない。
- **中身が journal と違う宛先は消さない**（手で編集したものを巻き込まない）。スキップして報告。
- 元は消していないので、旧コンテナを `start` すればそのまま元の状態に戻る。
- 終わったら journal の entries を空にする（同じ移行をもう一度通せる）。

## 実際に踏んだ記録

herta に `.git` 付きのプロジェクト（3ファイル）、doll01 に1ファイルを作って通した実出力:

```bash
$ .venv/bin/python scripts/migrate_workspace_to_shared.py apply --data-root /tmp/mig/data
[doll01] blog -> blog (new, 1 files)
[herta] demo -> demo (new, 3 files)
apply: moved=2 skipped=0
$ .venv/bin/python scripts/migrate_workspace_to_shared.py verify --data-root /tmp/mig/data
OK  doll01/blog -> shared/workspace/projects/blog (1 files)
OK  herta/demo -> shared/workspace/projects/demo (3 files)
verify: 2 件中 0 件が不一致
$ .venv/bin/python scripts/migrate_workspace_to_shared.py rollback --data-root /tmp/mig/data
rm shared/workspace/projects/demo
rm shared/workspace/projects/blog
rollback: removed=2 started=0
$ cat /tmp/mig/data/persona/herta/workspace/demo/README.md    # 元は無傷
herta demo
$ ls /tmp/mig/data/shared/workspace/projects                      # 空に戻った
```

③ の hash 比較が本当に効いているかは、1バイト変えて落ちることをテストで固定している
（`test_verify_detects_content_change`）。件数だけの比較なら緑になる差。

④ は本番 docker を止める操作なので**この環境では実行していない**（テストは `_docker`
を差し替えて「stop だけ呼び、rm は呼ばない」ことを固定している）。実機で踏むときは
`retire --dry-run` で対象を確認してから。

## やっていないこと（正直な残件）

- **ツールregistry の「共有接続先に寄せる」は、実測の結果すでに満たされていた。**
  `ToolRegistry` の構築は 200 回で 0.8ms（`ToolRegistry(tools, None)` を 200 回まわして計測）、
  `MCPClientPool([])` は 0.1ms。どちらも**純粋なメモリ上のオブジェクト**で、
  接続・ハンドシェイク・外部プロセスを起動のたびに作っていない。MCP のツール一覧も
  `nous/infrastructure/mcp_client/pool.py:18` の `_tools_cache` に TTL 60秒で載っており
  呼び出しごとの再取得は無い。timeout は
  `nous/application/chat/tools/registry.py:118` で `asyncio.timeout(tool_timeout_seconds)` として
  既に効いている。権限は actor = persona 固定（`nous/api/mcp/_tools_dev.py:4`）、
  キューと lease は manager 側の `resource_leases`。**「重いサービスを毎回作る」箇所が
  見つからなかった**ので、直すものを作らずに計測値をここへ残す。
- **lease の台帳が2つある**（`nous/services/shared_sandbox.py:79` の `sandbox_leases.sqlite` と
  `nous/services/orchestrator.py:59` の `orchestrator.sqlite` の `resource_leases`）。列も型も違う
  （前者は `expires_at REAL` + `pgid`、後者は `expires_at TEXT` + `job_id`）。
  どちらも**単独では整合している**が、計画書 16.3 の「制御台帳は1本」に照らすと
  二重になっている。統合は S6-2 側の決定（`pgid` を落とすかどうか）を含むので、
  **このカードでは触らず**、判断を残すに留めた。触るなら manager の
  `_reap_processes`（`shared_sandbox.py:226` 周辺）の移行が要る。
