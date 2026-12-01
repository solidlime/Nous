# S7-4: チャットのみせかた（カード #210）

改訂23 のモックを正本として、`nous/api/http/static-next/` のチャットを pi-web の
下限まで引き上げる。今回の主目的は **A. チャット表示**。

## 現状（実測）

| 事実 | 場所 |
|---|---|
| 吹き出しは `あなた` / `エージェント` の2種だけで、誰の発言か分からない | `tabs/dev.js:46` `bubble()` |
| 本文は `textContent` に積むだけ（Markdown は生テキスト） | `tabs/dev.js:330-336` |
| `thinking_delta` は受けて捨てている | `tabs/dev.js:337` |
| `tool_call` / `tool_result` は `onEvent` の `default` で落ちる | `tabs/dev.js:359` |
| 履歴は `segments` を返す（text/thinking/tool_call/tool_result の順序付き） | `nous/application/chat/session_manager.py:210-222` |
| `done` は `usage`（prompt/completion/total）を運ぶ | `nous/application/chat/events.py:65-80` |
| セッション一覧 API は無い | `nous/api/http/routers/chat/__init__.py` |
| 添付アップロード API はある | `/api/chat/{persona}/attachment/upload` |
| 記憶検索 API はある（`#` 参照の土台） | `/api/search/{persona}?q=` |

## 方針

1. **新しい通信層を作らない。** `lib/core.js` の `get`/`post`、`lib/events.js` の購読をそのまま使う。
2. **XSS の閉じ込め。** Markdown レンダラは `innerHTML` を一切使わず、`el()` でノードを組む
   （CSP `script-src 'self'` と既存の setAttribute 原則を守る）。危険箇所はここ1本だけ。
3. **外部 CDN を使わない。** シンタックスハイライトは自前の小さなトークナイザ。
4. **仮想化は CSS に任せる。** `content-visibility: auto` + 末尾からの段階読み込み
   （既存の `limit`/`offset` ページング）。JS で窓計算を書かない。

## 触るファイル

- `nous/api/http/static-next/lib/markdown.js`（新規）— Markdown → DOM。純関数、テスト可能。
- `nous/api/http/static-next/lib/markdown.test.js`（新規）
- `nous/api/http/static-next/lib/chatmsg.js`（新規）— メッセージ1件の組み立て（チップ・状態・セグメント）。
- `nous/api/http/static-next/lib/chatmsg.test.js`（新規）
- `nous/api/http/static-next/tabs/dev.js` — `bubble()` を差し替え、`onEvent` に
  `thinking_delta` / `tool_call` / `tool_result` / `usage` を配線、コンポーザを拡張。
- `nous/api/http/static-next/next.css` — チップ・セグメント・コードブロック・「最新へ」ボタン。
- `docs/ui-chat-parity.md`（新規）— A〜C のチェックリスト（実装済み／対象外（理由）／未了）。

触らない: `static/`（旧画面）、`nous/application/**`、`nous/api/http/routers/**`。

## 状態モデル

1つの吹き出し = 1メッセージ。状態は `pending | streaming | done | error | interrupted`。

- `turn_started` で assistant の器を作り `streaming`。
- `text_delta` は最後の text セグメントへ、`thinking_delta` は thinking セグメントへ。
- `tool_call` はセグメントを足し、`tool_result` は id で突き合わせて成否と所要を埋める。
- `done` で `done` + usage を表示。`error` で `error`。

## テスト

- vitest（jsdom）: `markdown.test.js` は XSS（`<img onerror>` / `javascript:` リンク）と
  表・コード・リストを固定。`chatmsg.test.js` はチップ名・状態・ツール成否・画像インライン。
- 実ブラウザ: Playwright でペルソナ名とキャラチップが出た状態のスクリーンショット。
- 1000件: `content-visibility` の効きを実測（スクロール時の frame 時間）。

## 受け入れ（カードの完了条件）

- [x] `docs/ui-chat-parity.md` に A〜C の全項目と判定
- [x] 実ブラウザのスクリーンショット（`docs/evidence/s7-4-chat-display-2026-12-02.png`）
- [x] 1000件でスクロールが引っかからない実測値（p95 25.2ms）

## 結果（30dbfa8c）

3つの完了条件はすべて満たした。ただし A〜C には **未了 13 項目**が残っている
（`docs/ui-chat-parity.md` の「未了」）。主なもの: コスト表示、添付のプレビュー、
ドラッグ&ドロップ、セッション検索、別セッションへの分岐、中断からの再開、
D 群（ファイル閲覧・subagents ビュー・通知）。追い番で起票した。

実測で分かったこと: スクロールの重さは `content-visibility` ではなく
`.dpanel` の `backdrop-filter` だった。推測で直していたら効かない修正を入れていた。
