# カード #212 — webui モック踏襲と、1指示からの自律協業

## 現状（実測 2026-12-05）

| 論点 | 実測 |
|---|---|
| モックの CSS | `prototype/webui-mock/index.html:7-20` のトークンが `next.css` に無い。`next.css:522-622`（「改訂22: モックから移した器」）が `--glass-bg` / `--text-muted` / `--text-secondary` / `--glass-border` / `--glass-hover` / `--accent-{green,yellow,teal,purple,red}` / `--radius-{sm,md}` / `--bg-secondary` を参照しているが `:root`（`next.css:1-9`）に定義が無い（`grep '--glass-bg:' next.css` = 0件）。**移した器がフォールバック値で崩れている** |
| uiEvent | モック `index.html:1886-1914`（notify/setStatus/setWidget）。`static-next` は `lib/shell.js:43-51` の setStatus のみ。toast-host も dock-widget も無い |
| Wiki 検索 | モック `index.html:727` + `:944-957`。`tabs/wiki.js`（54行）に検索が無い |
| 相談の起床 | `nous/main.py:436` `pending_consults()` は `kind='consult'` だけを拾う（`nous/services/inbox.py:284-295`）。`task` と `chat` は行を書いても宛先は起きない |
| 同格の種別 | `nous/api/mcp/_tools_inbox.py:18` `PEER_KINDS = ("consult","reply","report")`。`chat` は送れない |
| 雑談の生成元 | `proactive_worker.py` は「ユーザーへ届ける」専用（モジュール docstring）。peer 宛の自発発話は 0 件 |
| 実 LLM | この環境に API キーが無い（`env` に `LITELLM/OPENAI` 無し）。実モデルでの e2e は不可 |

## 決定

1. **デザインは「移した器が実際に効く」ところまで直す**。モックの `:root` を `next.css` に移植し、
   `next.css:522` 以降の参照を解決する。以後このクラスのバグは、CSS 全体の `var(--x)` が
   `:root` に存在することを検査するテストで塞ぐ（値の目視比較はしない）。
2. **モックのフィードバック経路を戻す**: `#toast-host` + `uiEvent(notify/setStatus/setWidget)`。
   自律協業の可視化（誰が誰に何をしたか）はこの経路が前提なので、機能の都合でもある。
3. **起床を種別で絞らない**: `pending_consults` を `pending_wakeups` にし、`consult`/`chat`/`follow-up` を
   同じ `kind="inbox"` ジョブで起こす。文面は種別で変える（相談＝答える、雑談＝返す、継続＝統合して返信しない）。
   実装時に `task` は落とした（下の5と同じ理由で、真にする呼び出し元が無い種別を起床経路にだけ開けない）。
4. **雑談は「新しい worker」ではなく既存の判断ターンに任せる**。`chat` を `PEER_KINDS` に足し、
   1日の起床予算（consults_sent の枠）に `chat` も数える。専用 worker を増やすと、
   判断ターンが2本になって起床予算を二重に食う。
5. **task の権限は動かさない**。`sender_is_authority` は現状 False 固定で、真にする呼び出し元が無い。
   ここを開けると「同格が task を装って起床予算を使う」穴が復活する。分割は consult で行う
   （consult は既に返信まで通る）。
6. **検証は決定的に行う**。実 LLM が無いので、`ChatService.turn_events` を差し替えた
   スクリプト人形で「1指示 → 3体へ分割 → 各自起床 → 返信 → 集約」を通しで回す統合テストを置く。
   実モデルの判断品質は未確認として明記する（確認したと書かない）。

## 担当（並列時の衝突回避）

| Wave | 担当 | 触るファイル |
|---|---|---|
| 1 | #057 | `nous/api/http/static-next/next.css`, `lib/shell.js`, `app.js`, `tabs/wiki.js`, 各 `*.test.js` |
| 1 | #011 | `nous/services/inbox.py`, `nous/api/mcp/_tools_inbox.py`, `nous/main.py`, `tests/unit/test_inbox*.py` |
| 2 | #011 | `tests/integration/test_autonomy_loop.py`（新規） |
| 3 | #057 | `tabs/dev.js`, `tabs/agents.js`, `next.css`（Wave1 完了後） |

触ってはいけない: 他 Wave のファイル、`nous/application/wiki/`、`data/`、`config/`。

## レビュー（ルアン・メェイ, BLOCK）で足した4本

初版の計画は「退出経路の開放」で止まっていた。指摘は妥当だったので、以下の4本を追加した。

| 論点 | 実装 |
|---|---|
| ユーザーターンから consult を **出せない**（`MCP_TOOLS` に inbox が無い） | `pi/extensions/nous-events.ts` の `MCP_TOOLS` へ `inbox` を追加 |
| 分割する理由がどこにも無い | `before_agent_start` の注入ブロックへ分担プロトコル3行（抱え込まず consult、返答を統合して完了、暇なら chat） |
| reply は起床対象外なので依頼元が **永久に再開しない** | correlation 単位の join。consult が全部 terminal になった時点で依頼元へ `followup` を1回だけ積む。followup ターンは自動返信しない（自動返信に戻すと A↔B が止まらなくなる） |
| 雑談の生成元が無い | `activity_worker.py:52` の `CHOICES` に `chat` を追加し、判断ターンから1宛先へ1通 |
| 予算の正本が「consult 専用」のまま | `マルチエージェント環境 構築計画書.md:143,145,151` を wake-up 予算（consult + chat で 20通/日/送信者）へ改訂 |

深さ3拒否・1日20通・連投畳みは不変。`task` の権限（`sender_is_authority`）も不変（開けると同格が task を装って起床予算を使える穴が戻る）。

## 実 LLM の e2e をこのカードに入れない理由

このコンテナには postgres/qdrant が無く（`nas:5432` refused）、Nous 本体を起こせない。LiteLLM（`nas:4000`）は生きているが 401 で、鍵は無い。
よって「実モデルが自分から分担を選ぶか」はここでは測れない。**配管の証拠を積んで、実モデル実行は後続カードへ切り分ける**（`#212` の body が「必要に応じて複数の kanban に切り分けて確認」と明示している）。
切り分けた受け入れ: 実スタック上で 1 指示 → consult 2 本以上 → 各宛先が起床して返信 → 依頼元の followup が1回 → その往復が inbox timeline に残る。
実測の痕跡（スクリーンショット・生ログ）を後続カードに貼るまで「踏襲・自律協業 完了」とは書かない。

## 受け入れ条件

- `next.css` の全 `var(--x)` が `:root` で定義されている（テストで機械判定）。
- `uiEvent("notify")` が `#toast-host` に `.toast` を出し、4秒で消える。`setWidget` が dock-widget を表示する。
- Wiki 検索がタイトルで絞り込む。
- `pending_wakeups()` が consult/chat/follow-up を返す。`chat` を同格が送れる。1日の上限に chat も数える。
- 統合テスト: 指示1本 → consult 3本 → 3体が起きて返信 → 返答が揃った時点で依頼元が1回だけ起き、
  返答本文を踏まえて統合し、**返信しない**（自動返信ループが無いこと）。介入なし。
- `pytest tests/unit`, `npx vitest run`, `ruff check nous/`, `mypy nous/`（baseline 悪化なし）。

## 未確認として残すこと

- 実モデルでの判断（自分から相談するか、雑談を選ぶか）は API キーが無く未確認。
- モックの dock-term / dock-ftree 実体 / dock-kanban は別オリジン問題と API 未実装が前提で、
  このカードでは扱わない（`docs/ui-screens-parity.md` の判定を維持）。
