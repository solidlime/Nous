# ウィキページ構成の見直し案（2026-12-10）

## 結論
現構成は壊れていない。小さく分ける方向でよい。引っかかるのはページ構成じゃなくて運用側だよ。

| 観点 | 現状 | 評価 |
|---|---|---|
| `store.py` の肥大 | `nous/infrastructure/wiki/store.py` 558行、責務が読み書き・frontmatter・履歴・リンク抽出・インデックス・日記用定数に散る | 中。大きさの主犯はインデックス再構築と履歴管理。読み書き本体は素直 |
| 適用層の複雑さ | `nous/application/wiki/` 2,863行（`journal.py` 722行、`journal_helpers.py` 345行、`journal_prompts.py` 159行、`conflicts.py` 312行、`research.py` 263行） | 高。日記は 1,226行でウィキ全体の半分近く。編纂の核なのに最も読めない |
| ページ規約の鬆さ | slug 規約 `project-<slug>-<topic>` / `<persona>-<topic>` はある。`index` は保護。`MAX_PAGE_BYTES` 8192、`MAX_INDEX_LINES` 120、`MAX_TAGS` 8 | 低。硬い |
| wikilink | `[[...]]` を `extract_links` で回収するだけ。張り先検査は無い | 中。要検証は「リンク切れ」だけ |
| `_history` | ページごとに改訂履歴を置く。`MAX_REVISIONS` 20 | 中。肥大の入口はここ |
| categories | `nous/application/wiki/categories.py` 47行、固定 | 低。変える必要はない |
| journal | プロンプトを本人視点に直した直後。日記は ページで日次分として抱える | 中。構造の問題じゃなく文体だった |

## 具体的な痛み（コードで確認済み）
- `store.py` の `MAX_PAGE_BYTES = 8192` は小さい。`MAX_INDEX_LINES = 120`、`MAX_INDEX_JOURNALS = 7` と合わせてページ規約の上限が 3 つある。
- `store.py` の `INDEX_SLUG = "index"` は保護対象だが、存在自体が動的に再構築される。保存と派生が混ざっている。
- `store.py` の `MAX_SLUG_DEPTH = 3` は深さ制限。ユーザーからは見えない上限。
- `journal.py` 722行は日記編纂の核。`_compile_journal`、`_build_journal_prompt`、営み材料の整形が同居している。日記を触らざるを得ない時、読み飛ばす量が多すぎる。
- `journal_helpers.py` 345行と `journal_prompts.py` 159行も同じ核に近い。3 ファイルで 1,226行。
- `_history` は `HISTORY_DIRNAME = "_history"` でページごとに履歴。`MAX_REVISIONS = 20` の改訂履歴は肥大方向。
- `wiki_write`（`docs/architecture.md:176`）は `index` を拒否するが、`wiki_ls` / `wiki_grep` / `wiki_read` は全部 `persona/{persona}/wiki/` の直下を走査する。サブディレクトリを作るとカードの必読ファイルが増える。

## 提案（5つ、優先順）

### 1. ページ構成はそのまま、サブディレクトリを作らない（最優先・据え置き）
ページは `persona/{persona}/wiki/{slug}.md` のまま。`journal-YYYY-MM-DD` とトピックページが同居することに問題はない。分けたい欲はコード側の責務分離で吸収する。
理由：`WikiStore` の走査が直下単一層を前提にしている。分割しても得るものがカードの必読ファイルの増加だけになる。

### 2. `journal.py` から材料整形を切り出す
`_compile_journal` の材料整形（営み行・記憶・活動）を `journal_material.py` へ。`journal.py` は編纂の骨格だけにする。
理由：いま日記を 1 行触りたいだけでも 722行を読む。切り出し後は「材料を変えたい時だけ」そのファイルを読む。

### 3. 履歴はページごとに置かない
`_history` の `MAX_REVISIONS = 20` は大きい。最近 3 件まで載せる。`_history` が肥大したら全件ではなく直近に寄せる。
理由：改訂履歴を長く持っても実務では読まない。肥大の入口がここ。

### 4. `index` の保護を運用側に寄せる
`INDEX_SLUG` の保護は `store.py` の責務として残してよい。ただし「保存と派生が混ざっている」こと自体は docs の説明で吸収する。コードの責務は変えない。
理由：3 ページずつ増えていく肥大パターン（`test_wiki_worker.py` + plugin でテスト・実測 をホスト侧実行 … のような肥大は前例がある）で、引っかかりも同じ方向。

### 5. `conflicts.py` 312行は日記が落ち着いたら切り出す
`conflicts.py` は編纂と独立して読める内容を持つ。ただし今は日記の修正直後なので無理に触らない。順序で最後。
理由：今の痛みは日記の読解コストであり、conflicts 側は実害が小さい。

## 移行計画
1. `journal.py` から材料整形を切り出す（純粋な移動、振る舞いは変えない）。
2. `MAX_REVISIONS` を 20 → 3 へ（既存履歴は即時圧縮しない。書込時に trimming）。

## 受け入れ条件
- `uv run pytest tests/unit/test_wiki_worker.py -q`
- `uv run ruff check . && uv run ruff format --check .` / `make typecheck`
- 日記が従来通り 01:00〜05:00 の間に生成される（23:00 JST サイクル）
- ルアン・メェイ REVIEW（PASS 以外は BLOCK）

## やらないこと
- ページ構成や slug 規約の変更
- `categories.py` の上書き
- 既存の日記ページの書き換え
- `memory_prompts.py` の三人称問題（別件として起票する）
- `wiki_write` / `wiki_ls` / `wiki_read` / `wiki_grep` / `wiki_delete` の仕様変更

## 残る問い
- `MAX_PAGE_BYTES = 8192` は本当に十分か。既存ページの最大サイズを当たってみる必要がある。
- 履歴を 3 件まで落とすと、復元できる期間が短くなる。削るなら理由を残す必要がある。
