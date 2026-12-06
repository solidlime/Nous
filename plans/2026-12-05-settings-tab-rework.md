# 設定タブの作り直し（日本語ラベル / Wiki 分離 / チャットのペルソナ切替）

指示（らうらう）: 「設定タブの内容を見直し。設定名を日本語化。チャット設定は設定対象のペルソナを
一覧から選んで切り替え→設定できるように。別セッションで webui デザイン修正中だから協業してすすめて」

## 実測（2026-12-05 23:4x, `static-next/tabs/config.js` 現行 + サーバー定義）

| 事実 | 値 |
|---|---|
| ルート設定 | `SETTINGS_META` = 16 カテゴリ / **93 項目**、説明は全部英語 |
| ペルソナ別チャット設定 | `ChatConfig` フラット = **149 項目**（うち 4 件は説明なし） |
| 表示名 | `<label>` に生キー `section.key`（例 `wiki.journal_max_sources`）。説明は `title` 属性だけで読めない |
| セクション振り分け | `wiki` 31 項目が「システム」に縦積み。`外観` タブは該当カテゴリが存在せず常に空 |
| チャット設定 | `ensurePersona()` の現在ペルソナ固定。切替口が無い。オブジェクト値（`mcp_servers` / `enabled_skills` / `image_gen_presets` / `emotion_hint_texts` 等）は `typeof v !== "object"` で**丸ごと非表示**（設定できない項目が黙って消えている） |

## 決めたこと

1. **日本語名はフロント側の対応表**（`lib/settings-ja.js`）に置く。Python は触らない
   （API 契約・`SETTINGS_META` の英語 description は不変。次セッションの Wave 計画も `nous/` の Python を触らない約束）。
   未登録キーは原キーへフォールバックし、取りこぼしを隠さない。
2. **ナビ再編**: 一般 / モデル / Wiki / チャット（ペルソナ別）/ スキル / プラグイン / システム。
   `wiki` は専用タブへ分離。`外観` は該当キーがサーバーに無いので落とす（空タブを残さない）。
3. **行の見せ方**: `日本語ラベル` + `category.key`（小・muted）+ 現在値 + 説明文（本文に出す）+
   出所バッジ（既定/設定ファイル/環境変数/上書き・日本語化）+ 即時反映 + 秘匿 + 保存。
4. **チャット設定**: `/api/personas` の一覧を `<select>` で選び、選んだペルソナの config を読む→書く。
   選択はこのタブ内に閉じる（`state.persona` を書き換えない＝他タブの選択を巻き込まない）。
   149 項目は接頭辞でグルーピングして見出しを付ける。オブジェクト/配列値も JSON で編集可能に出す。
5. デザインは #233 のモック規則に乗る: `.card.settings-shell` > `.settings-layout` > `.setnav` +
   `.setbody` > `.setpane` > `.frow` / `.skillrow` / `.badge` / `.btn` / `.actions`。新しい class は作らない
   （`lib/css.test.js` の「JS が使う class に規則が無い」判定に引っかからないため）。

## 担当（衝突を先に切る）

| 担当 | 触るファイル | 触らないもの |
|---|---|---|
| #011 人形A | `lib/settings-ja.js`（新規）, `lib/settings-ja.test.js`（新規） | 他のすべて |
| #011 人形B | `tabs/config.js`, `tabs/config.test.js` | 他のすべて（`lib/settings-ja.js` は読むだけ） |

`scripts/ui_stub_server.py` は #233 の検証ハーネス担当が持っているので触らない。
ブラウザ確認に入る直前に、ハーネスが空いたのを見てからフィクスチャ（settings 93 項目・chat 149 項目）を足す。

## 受け入れ（機械判定）

- `npx vitest run nous/api/http/static-next` が緑。`lib/settings-ja.test.js` が
  `SETTING_JA` 93 件 / `CHAT_JA` 149 件・全エントリが非空かつ日本語（非 ASCII を含む）であることを判定。
- `tabs/config.test.js` に: ナビに「Wiki」がある / チャットでペルソナを切り替えると
  `/api/chat/<別ペルソナ>/config` を読み直す / オブジェクト値の項目が消えない。
- 実ブラウザ（stub + CDP）で設定タブの全サブタブを開き、`labels` が日本語で出ること。

## REVIEW 記録（Oracle #081・4巡）

| 巡 | 判定 | 主な指摘 → 対応 |
|---|---|---|
| 1 | BLOCK | A-1 ペルソナ切替の競合 / A-2 `mcp_servers` のマスク済みヘッダー保存 / A-3 壊れた JSON が通る / A-4 秘匿判定が実 API とずれ / A-5 `state.persona` 汚染・古い非同期の追記 → 宛先を不変値に固定＋連番破棄、`coerce` を throw 化、`pane` を show ごとに作り直し |
| | | B-1 後段 `.modal-back{display:none}` が既存 `display:flex` を潰しモーダル4種が不可視 / B-2 `.msgs{max-height:420px}` と吹き出し `flex-direction` の漏れ → 重複ブロック削除で「DOM 挿入＝表示」に一本化、寸法はスコープ内へ |
| 2 | BLOCK | 実 API のマスクは `***`（ルート）と `<頭4文字>****`（チャット）で、`Bearer ****` 前提の正規表現では `Bear****` を拾えない / 表示用マスクを入力値に入れているため1文字の編集で鍵が壊れる / JSON 欄の型検査なし（`"[]"` が文字列で保存される）/ 比較基準が初回値のままで「保存→戻す」が効かない → `isMaskValue` を実2形式に限定、秘匿欄は `type=password` + 空初期値、`sameShape`、`lastSaved` |
| 3 | BLOCK | マスクを含む JSON の**削除・変質**（`Bear****`→`Bear***`）が `isMaskValue(newVal)` を素通りし鍵が消える → `masksLost(orig,next)` でマスク葉の位置と値を保存前に比較 |
| 4 | BLOCK | 保存後の比較元が描画時スナップショットのままで、鍵を追加→再 paint→再保存で鍵が消える／マスク無し配列の要素削除まで拒否 → `onSave` が権威値を返す形に・`isMaskValue(orig) &&` で過剰拒否を解除 |
| 5 | BLOCK | 根は同じ（比較元が closure の `lastSaved`）。同じ行での再保存・応答前の再 paint・ルート設定のサブタブ往復で旧値が復活 → **生きた正本**（`rootStore` / chat の `Map`）へ移行し、ガードは都度 `read()` を読む |
| 6 | BLOCK | 保存中にペルソナ／サブタブを往復すると、POST 完了前の GET で正本が作り直される → モジュールスコープの進行中保存台帳 `inflight` を置き、GET 直前に `settleSaves()` |
| 7 | BLOCK | 保存中に絞り込むと作り直された行の保存ボタンが有効／`/api/settings` の GET が待機前 → `inflight` をキー付き Map に・ボタンは応答まで disabled・ルート GET 前にも待機 |
| 8 | BLOCK | 作り直された行の textarea が保存前の値のまま／先行 GET の応答が後から届いて旧値で上書き → 権威値へ同期してから解禁・`settingsStamp` で古い応答を破棄 |
| 9 | BLOCK | `syncCtl` が `checked` を同期しない／保存世代を成功時に進めるため PUT 完了前の旧 GET を捨てられない → bool 分岐を追加・世代を保存開始時に前倒し |
| 10 | **PASS** | 残る指摘は FYI のみ（出荷可）。`npx vitest run nous/api/http/static-next` = 22 files / 576 tests |

検査は「実装を戻すと赤になるか」で担保した（各巡とも、修正を外すと追加テストだけが赤くなり、戻すと全緑）。`tabs/config.test.js` は 12 → 47 本。
