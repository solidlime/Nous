# バックアップと復元の実測手順

カード #205（S1-3 / S3-1）。`scripts/backup_restore.py` は実装済みだったが
**一度も実環境で通しで踏まれていなかった**。ここに書くのは、実際に
バックアップ → 破壊 → 復元 → **起動** → 整合 まで流した記録と、
そのときに分かった落とし穴。

2026-12-03 実測。対象は検証用データルート（本番のデータは使っていない）。

---

## 何を守るのか

| 層 | 実体 | バックアップ手段 |
|---|---|---|
| SQLite | `persona/<p>/db/*.sqlite` | `backup`（`sqlite3` のバックアップ API） |
| wiki | `persona/<p>/wiki/**/*.md` | `backup`（ファイルコピー + sha256） |
| 設定 | `config/config_overrides.json` | `backup`（**API キーを含む**。`--no-config` で除外） |
| ベクトル | Qdrant の `memory_<persona>` | `backup`（snapshot API。`--no-qdrant` で除外） |

**Qdrant を外すと復元後に再インデックスが要る**。SQLite の記憶は戻るが、
`/api/v2/overview` のベクトル件数は 0 のままになる。オフラインで取れるのは
ファイル層だけなので、これは仕様。復元後の再インデックスは
`cmd_restore` の最後にも警告として出る。

## 手順

```bash
# 1. 取得（Qdrant を含める。含めないなら --no-qdrant --allow-partial）
.venv/bin/python scripts/backup_restore.py backup \
  --data-root /tmp/brtest/data --out /tmp/brtest/backups

# 2. 検証（manifest のハッシュ + SQLite integrity_check）
.venv/bin/python scripts/backup_restore.py verify \
  --backup /tmp/brtest/backups/nous-backup-20261203-063038

# 3. 復元（既存データがあると --force 無しでは拒否される）
.venv/bin/python scripts/backup_restore.py restore \
  --backup /tmp/brtest/backups/nous-backup-20261203-063038 \
  --data-root /tmp/brtest/data --force --with-config

# 4. 起動して読ませる（ここまでやって初めて「復元できた」と言える）
NOUS_DATA_ROOT=/tmp/brtest/data NOUS_SERVER__PORT=18083 \
  .venv/bin/python -m nous.main &
curl -s http://127.0.0.1:18083/health
curl -s http://127.0.0.1:18083/api/v2/overview/herta
```

## 実測結果

| 段階 | 結果 |
|---|---|
| 元データ | memories **50 行** / テーブル **26** / wiki **3 ページ**（`index.md` 込みで 4 ファイル） |
| backup | exit 0。306,470 bytes。`integrity=ok`（`memory.sqlite` 274,432 / `inventory.sqlite` 28,672） |
| verify | exit 0。`manifest` のハッシュ・`integrity_check` すべて一致 |
| 破壊 | `rm -rf /tmp/brtest/data` → ディレクトリごと消えた |
| restore | exit 0。`inventory.sqlite` / `memory.sqlite` / `wiki (3 pages)` を復元 |
| 起動 | `/health` = `{"status":"ok","version":"4.0.1"}`（`qdrant: unavailable` は想定内） |
| 整合 | `PRAGMA integrity_check` = `ok` / テーブル 26 / memories 50 / 中身も一致 |

**新規復元では `_pre_restore_*` は作られない**（退避するものが無いので）。
既存データがある状態で `--force` を付けたときだけ
`_pre_restore_20261203-063134/` が作られ、そこに旧 `db/` と `wiki/` が丸ごと入る。

## 落とし穴（実際に踏んだもの）

1. **`--force` 無しの復元は exit 1 で止まる。** これは正しい。止まったとき
   `exists: <path>` が1行出るので、どこが衝突しているかは分かる。
   ただし**パイプの後ろで `$?` を見ると `tail` の終了コードになる**ので、
   `| tail -3; echo $?` では 0 に見える。`cmd` の終了コードは
   最後の `[restore] exit=1` 行で読むこと。

2. **`--with-config` を付けないと `config_overrides.json` は戻らない。**
   API キーを含むので既定で外してある。復元しても設定が既定に戻り、
   一見「壊れた」ように見える。意図して外しているので、戻すなら明示する。

3. **wiki の件数は `manifest` の `pages` と実ファイル数が違う。**
   `pages=3` は `topics/p0..p2` で、`index.md` は数えていない。`rglob("*.md")` は 4。
   件数照合をするときはどちらを見ているかを揃えないと、正しい復元を
   「1件足りない」と誤判定する。

4. **`--allow-partial` を付けないと Qdrant 抜きのバックアップは exit 2。**
   オフライン検証で `--no-qdrant` だけ付けると失敗に見える。両方付ける。

## まだ測っていないこと

- **Qdrant snapshot の取得と復元**（`--with-qdrant`）。本番 Qdrant に触るので
  この検証では外した。復元後の再インデックスも未実測。
- **本番規模**。50 行 / 306KB で通しただけ。実データは数千行・数 MB あるので、
  時間とディスクは別に測る必要がある。
- **失敗時の回復**。`restore` の途中で落ちたときの `_pre_restore_*` からの
  手動復帰は、コードを読んで経路があることまでは確認したが踏んでいない。

## Wiki.js の PostgreSQL（G1 ⑥）

計画書 12.5.4 / 12.5.7。**この手順には含まれない**。理由は、`backup_restore.py` が
Nous 側のファイル層だけを対象にしていて、Wiki.js は別コンテナ・別 DB
（PostgreSQL 17+）だから。取得は `pg_dump`、復元は空 DB へ流してから
API 経由で本文・作者・コメントを照合する形になり、#201 の G1 判定と同じ場所で測る。
ここに混ぜると「Nous のバックアップは通った」が「Wiki.js も通った」に
読み替えられる危険があるので、分けてある。
