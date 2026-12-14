# #295 名前メイン統一＋畳みパネル直し

## 問題（実測）
1. ロール主表示の残り: `tabs/agents.js:62`（名前とロールが同格の1行）、`agents.js:66`（`${id} - ${role}` の重複表示）、関係/使用量セクションの見出しと peer が生ID（`agents.js:299,319,472` 付近）、設定タブの agent 一覧が生ID＋ロール（`tabs/config.js:526`）、会話の宛先セレクト（`tabs/dev.js:191`）、住居チップと群像チップ（`tabs/housing.js:396`, `lib/group.js:156,191`）。
2. 畳んだ棚が空箱: `.dpanel{min-height:120px}`（next.css L557 と L1124 の2コピー）のため、折りたたみ済みパネルが120pxの空箱になる。行リサイザも残る。

## 直し方
- 表示の正: 名前（mainName）= 主表示、ロール（roleSuffix）= 従表示として別行/小さく。生ID表示は displayName に置換。セレクト等の単一行要素は mainName のみ。
- 畳み状態は `collapsed` クラスをパネルに付け（dock.js の初期折りたたみ・トグル・loadDock 復元の3経路）、CSS で `.dpanel.collapsed{min-height:0}`＋リサイザ非表示。
- PC/モバイル両方で崩れないこと（390px と 1440px で実ブラウザ確認）。

## 受け入れ
- vitest 全緑（新規/更新テスト含む）
- スタブ実ブラウザで数値確認: 畳みパネル高 ≒ ヘッダのみ、名前が主表示になっている箇所のスクショ＋DOM確認
