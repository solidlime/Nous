# ウィキ一覧のカテゴリグルーピング（2026-12-10）

## 結論
API はカテゴリを渡してるのに WebUI が捨ててる。`wiki.js` 側でグルーピングするだけ。

## 問題
- サーバー: `nous/application/wiki/categories.py` の `categorize()` が 4 カテゴリ（`journal` / `project` / `persona` / `other`）に落とす。`GET /api/wiki/{persona}` が `category` を返す。
- WebUI: `nous/api/http/static-next/tabs/wiki.js` は `category` を受け取らない。一覧は更新順のフラットリスト。
- 導出規則が雑（参考）: 日記 > プロジェクトの優先でプロジェクト絡みの日記は日記にしか見えない。人柄は slug 一致だけ。「その他」が受け皿。

## 変更（`wiki.js` + テストのみ）
- `category` でグルーピングして表示。空のカテゴリは出さない。
- 見出しラベル: 日記 / プロジェクト / 人柄 / その他（サーバー側 `CATEGORY_LABELS` と同じ語）。
- 検索はカテゴリ見出しを含めてページを畳む。見出しに一致した場合はそのグループ全体を出す。
- 並び: カテゴリ内は更新降順（サーバーの並びを壊さない）。カテゴリ順は 日記 / プロジェクト / 人柄 / その他。

## やらないこと
- `categorize()` の規則改定（日記優先や「その他」の内訳）
- frontmatter 変更、API 変更
- `project` / `tags` の出し分け

## 検証
- `npm run test`（`nous/api/http/static-next/`）で wiki テスト
- 実ブラウザでグルーピング表示を確認
- Oracle REVIEW PASS
