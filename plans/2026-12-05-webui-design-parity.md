# WebUI 全画面をモックのデザイン規則へ寄せる

指示: 「`prototype/webui-mock/index.html` 実装をこのモックにあわせてくれ。モックにないタブとか機能も
あるだろうけど、それも全部モック側のデザイン規則にあわせてくれ」

## 実測（2026-12-05 23:4x, stub 8791 / Chrome CDP）

| 事実 | 値 |
|---|---|
| モックの inline CSS | 366行 / 31,007 bytes / セレクタ 270 |
| `static-next/next.css` | 794行 / 31,455 bytes / セレクタ 315 |
| モックだけが持つセレクタ | **169**（`.card` `.badge` `.grid.*` `.kv` `.bar` `.avatar-img` `.table` `.dlg-*` `.fpanel` 系 ほか） |
| next だけが持つセレクタ | 214（実装が足した機能。`.seg` `.grp-*` `.tl-*` `.md-*` `.attach-*` `.meter` ほか） |
| JS が使う class 203 個のうち next.css に規則が無いもの | **27**、モック CSS にも無いもの 133 |
| 画面 | agents=単列カード＋「関係」「使用量」縦積み（モックは 300px grid のカード）、wiki=素のリスト＋空の箱、dev=ドックは在るが入力欄・ボタンが素の UA 既定、housing は概ね一致 |

**根本原因は2つ**（#212 で直したのはトークン定義だけで、消費側が旧配色のまま）:
1. `next.css:1-9` の旧トークン（`--bg:#0b0d12` / `--fg` / `--muted` / `--line` / `--glass`）が全規則を支配していて、
   モックの `--bg-primary:#1c1c1e` 系は `:root` に在るだけで使われていない。
2. モックの**部品層**（card / badge / kv / grid / table / 入力 / ダイアログ）が移植されておらず、
   `static-next` 側の同種規則は旧デザインのまま。

## デザイン規則（モックから抽出した契約。以後これを基準にする）

1. 色は `--bg-{primary,secondary,tertiary}` / `--text-{primary,secondary,muted}` / `--accent-{blue,green,yellow,orange,red,teal,purple,pink}` / `--glass-{bg,border,hover,subtle}` / `--radius-{sm,md}` のみ。生 hex を書かない。
2. 面は `.card`（透明ガラス＋`--glass-border`＋`--radius-md`）。見出しは `.panel h2`（17px）→ カード内 `h3`（13.5px, `--text-secondary`）。
3. 一覧は `.grid.agents`（auto-fill minmax(300px,1fr)）/ `.grid.two`（1.4fr:1fr）/ `.grid.twoeq` / `.grid.three`。縦積み既定は `.grid`。
4. ラベルと値は `dl.kv`（72px + 1fr、dt=muted, dd=secondary）。
5. 状態は `.badge`（既定=青、`.g` `.y` `.r` `.p` `.gray`）。
6. 割合は `.bar > span`（`.ok` 緑 / `.warn` 黄）。
7. 操作は `button.btn`（既定=青、`.ghost` 灰、`.g` 緑、`.danger` 赤、`.tiny`）。素の `<button>` を画面に出さない。
8. 表は `table`（th=muted / td=secondary / 行 hover）。
9. 入力は `.chat-input input[type=text]` / `.frow` / `.dlg-input input` のいずれかに載せる。UA 既定のまま置かない。
10. 空状態は `.muted` の1行。コードは `.md-code`、差分は `.diffbox .add/.del`。

## 担当（ファイル衝突を先に切る）

| Wave | 担当 | 触るファイル | 内容 |
|---|---|---|---|
| 1 | #057 | `next.css`, `lib/css.test.js` | ① 旧トークンをモック値への別名にする（`--bg: var(--bg-primary)` 等）② モック部品層 366行を移植（セレクタ重複はモック側を正として旧規則を削る）③ 実装固有 class（`.seg` `.grp-*` `.tl-*` `.md-*` `.attach-*` `.meter` `.sess-*` ほか）に規則を書く ④ テストに「JS が使う class に規則が無い」の機械判定を足す |
| 2 | #057 | `tabs/agents.js`, `app.js` | エージェント面をモックのカード grid へ（`.grid.agents` / `avatar-img` / `dl.kv` / `.bar` / `.actions`）。関係・使用量はカード内の節に畳む |
| 2 | #011 | `tabs/dev.js`, `lib/dock.js`, `lib/chatmsg.js` | ドック内の入力欄・ボタン・吹き出し・セグメント・ツール行を `.btn` / `.chat-input` / `.msg` / `.seg` / `.toolmsg` へ。カンバン枠は 3 列の器だけ `.kanban` で作る |
| 2 | #011 | `tabs/wiki.js`, `tabs/config.js`, `tabs/housing.js`, `lib/approval.js`, `lib/approvalqueue.js` | wiki=一覧＋本文の 2 カラム（`.grid.two`）。config=`.frow`。housing=`.hpanel`。承認=`.diffbox` |
| 2 | #057 | `tabs/memory.js`, `tabs/equipment.js`, `tabs/media.js`, `tabs/timeline.js`, `lib/group.js`, `lib/graph.js`, `lib/markdown.js` | モックに無い 4 タブ＋群像＋Markdown を規則 1–10 で編む |
| 3 | #057 | `next.css` のみ | Wave2 で足りなかった class を拾う（Wave2 中は誰も `next.css` を触らない） |

`next.css` の所有者は常に1人。Wave2 の担当は CSS を書かず、必要なら Wave3 へ申し送る。

## 受け入れ（機械判定）

- `npx vitest run nous/api/http/static-next` が緑（`lib/css.test.js` に「JS が使う class に規則が無い」を追加）。
- 実ブラウザ（`scripts/ui_stub_server.py` → CDP）で全タブのスクショを撮り、モックと並べて
  規則 1–10 の逸脱が無いこと（逸脱は `docs/ui-screens-parity.md` に残す）。
- `ruff` / `mypy` は Python を触らないので変化なし。`pytest` は WebUI 非依存だが最後に通しで回す。

## 触らないもの

`nous/` の Python（API 契約は不変）、`data/`、`config/`、モック本体。`static-next/tabs/*.test.js` は
各担当が自分の分だけ更新してよい（他担当のテストは触らない）。
