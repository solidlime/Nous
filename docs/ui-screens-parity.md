# 画面の残り — 判定と実体（カード #202 / S7-2）

計画書 12.5.5〜12.5.8 の未実装分について、「動く」か「設計だけ」かを決めた記録。
判定は3種だけ: **動く（実ブラウザ確認済）** / **設計だけ（理由付き）** / **対象外**。

基準は `nous/api/http/static-next/`。実ブラウザ確認は `/next` を実際に開いて行った
（スクショはカードに添付。データは本番 herta の DB を複製した検証用データルート）。

---

## 1. 住居ビューの背景画像＋エリア割当（12.5.8 段階4）— **動く**

| 項目 | 実体 |
|---|---|
| 背景画像 | `tabs/housing.js` `loadHousing` が `assets/residence.webp` を敷く |
| 7エリアの描画 | `DEFAULT_AREAS`（`places.py` の `DEFAULT_PLACES` と同順） |
| エリアの人手割当 | 「エリアを割り当てる」で編集モード。枠をドラッグで移動、右下■で拡縮 |
| 保存 | `localStorage["nous.housing.areas"]`。サーバーは持たない |
| 初期化 | 「初期配置に戻す」 |
| 誰がどこに居るか | `/api/v2/overview/{persona}` の `context.environment` を名前で照合 |

実測（ブラウザ）: 編集モードで `.area.editing` が7個・`.area-resize` が7個。
自室をドラッグして `4%/8%` → `13%/21%`、`localStorage` にも同じ値。
「初期配置に戻す」で `4%/8%` に復帰。編集を終えると `.area.editing` は0個になり、
同じドラッグを振っても動かない（見るだけのときに誤操作で壊れない）。

**保存先が localStorage なのは意図的**。エリア割当は「この人がどの画面で見るか」の
話で、ペルソナの状態ではない。サーバーに置くと端末間で奪い合う。共有したくなったら
`/api/v2/housing/{persona}` を足す（未着手）。

**踏んだバグ**: `loadAreas()` が初期配置をモジュール定数と同一参照で返していたため、
ドラッグが定数そのものを書き換え、「初期配置に戻す」がドラッグ後の値を復元していた。
テストは緑で画面だけ壊れていた型。`defaultAreas()` で複製を返すよう直し、
`tabs/housing.test.js` 6本で参照の独立性を固定した（バグを戻すと2本落ちることを確認済）。

## 2. 憑依（possess）の実体 — **設計だけ**

`tabs/dev.js` に `possess-btn` はあるが、押すと「憑依は未実装（サーバー側の状態機械が無い）」と
出すだけ。`grep -rn "class .*Possess\|def possess" --include=*.py nous/` は0件。

**設計だけにした理由**: 憑依は「人間がペルソナの発話主体を一時的に奪う」状態で、
必要なのは UI ではなく **ターン所有権の状態機械**（誰が喋る権利を持つか、二重凭依の拒否、
奪われた側のターンの扱い、SSE で全員にその状態を配る）。S6-3/S6-4（inbox・承認キュー）と
同じ土台を使うので、画面だけ先に作ると「押せるが何も起きない」ボタンが増える。
今は理由を出す形で止めてある（黙って何もしないのが一番悪い）。

二重凭依の拒否も同じ理由で未実装。状態機械が無いところに排他だけ足しても意味がない。

## 3. 関係値の可視化と注入（12.5.7）— **動く**

| 項目 | 実体 |
|---|---|
| API | `GET /api/v2/relationships/{persona}`（`persona_dashboard_v2._relationships`） |
| 画面 | `tabs/agents.js`「関係」節。相手ごとに信頼/親密のメーターと状態文 |
| 今の相手 | `user_info.name` と一致する行に「今の相手」バッジ（注入側と同じ解決順） |
| 注入 | `injection.relationship_lines` が `<relationships>` を毎ターン組む（既存） |

実測（ブラウザ）: `[data-relation]` 1枚、`.meter` 4本、本文に
`らうらう / 今の相手 / 長く信頼している相手 / 信頼 82 / 親密 91` と
`ルアン・メェイ / 同格の相談役 / 64 / 58`。`badge` は `["今の相手"]` の1個だけ。

**#215 との関係**: 読み手（注入）は前からあったが、書き手が誰も居らず表は常に空だった。
#215 で `_apply_context_update` が `relationship_status` を書いたターンに upsert するように
なったので、ここは初めて中身が出る。行が無い・読めない・`relationship_repo` が無い、の
3つで 500 にしないことを `tests/unit/test_persona_v2_relationships.py` 12本で固定した。

## 4. アバター（12.5.6）と表情差分 — **Live2D風へ移行中（M1）**

- `assets/char-*.webp` が7枚（静止画）。表情差分（`expr-*` 等）は**存在しない**。
- 2026-12-19 の決定で、旧 VRM 実装（`avatar_models.py`・`prototype/vrm-avatar`）は削除済み。
  アバターは LangCore Live2D Studio の描画エンジンを vendor した Live2D風ステージへ
  M1 で移行する（M1-A 削除＋法務は完了、M1-B（vendor＋manifest API＋ステージ）は実装済み（未デプロイ））。
  1枚絵からのアバター生成は M2。
- 詳細は `docs/decisions/ADR-004-live2d-avatar-langcore.md` と `THIRD_PARTY_NOTICES`。

## 5. 雑談とカンバン内包（12.5.7 / 12.5.5）— **雑談もカンバンも動く**

- **雑談**: `tabs/dev.js` の `dock-chat` が実 API（`/api/chat/{persona}`）で動く。送信・
  ストリーム・steer・中止まで実装済み。**動く**。
- **カンバン内包**: nous 独自ボードとして実装済み（#251）。nous の REST
  （`nous/api/http/routers/kanban.py`、ストアは `nous/services/kanban.py` の
  `{DATA_ROOT}/kanban.sqlite`）と MCP ツール 5 本、開発タブ `kanbanPanel()`
  （`tabs/dev.js`）の 3 列ボードで動く。詳細は `docs/http_api_reference.md` の
  Kanban 節。

**pi-web の既存ボードとは繋がない**（正本は nous 側）。別オリジン・別トークンの
まま同一オリジン API に寄せる価値が薄いので、ブリッジはしない。

## 6. 旧 `/dashboard` の可観測性タブの移植（8章 削除ゲート 5群）— **設計だけ**

8章の5群のうち、5（可観測性）が 2/4 で未了。**1（承認キュー）も閉じていない**——
UI は #194 で直ったが、`NOUS_CHAT_BACKEND=pi` の経路に承認の語彙が無く、
`request_approval` を呼ぶのは旧 `pipeline/inference.py` だけだった（2026-12-03 実測）。その後 `pi_rpc_bridge.py` へ移植し、本番で両方向（allow / deny）を実測した（2026-12-04）。旧経路は削除した。
旧画面の `activity`（活動フィード）・metrics・関係グラフ・プロジェクト文脈にあたる。
5群全体の実測値は `scripts/parity_dashboard.py` で再現できる。

- 活動フィード: `nous/api/http/routers/inbox.py` と `tabs/timeline.js` があり、
  **タイムラインタブとして動いている**（新画面の `timeline`）。
- metrics: `routers/metrics.py` はあるが、`/next` に表示する画面が無い。
- 関係グラフ: `agents.js:138` が `/api/v2/relationships/{persona}` を表形式で出している。グラフ描画は無い。
- プロジェクト文脈: `chat/project_context.py` はあるが画面が無い。

**設計だけにした理由**: 8章の方針は「5群が全部新画面で動いたら旧画面を削除」であり、
可観測性だけ先に移植しても削除には進めない。加えて metrics とプロジェクト文脈は
「見たい時に見る」もので、常設タブにするか開発タブのドック（`dock-ftree` と同じ扱い）
に置くかが未決定。**決定事項**: 常設タブは増やさない（5タブの IA を崩さない）。
置くなら `dev` のドック。

---

## 7. モック（`prototype/webui-mock/index.html`）との差分 — カード #212

基準は `nous/api/http/static-next/`。モックは設計時の資料なので、**動く口があるものから順に**寄せた。
実ブラウザ確認は CDP 上の Chrome で `/next/herta` を開いて行った（そのためのスタブは `scripts/ui_stub_server.py`。
本番は postgres/qdrant が必須で、この環境では立たない）。

| 項目 | 判定 | 実体 |
|---|---|---|
| デザイントークン | **動く**（ブラウザ確認済） | モック `prototype/webui-mock/index.html:7-20` の 20 値を `next.css:12-33` へ移植。`next.css:522` 以降の「移した器」が参照していた `--glass-*` / `--text-*` / `--accent-*` / `--radius-*` がフォールバック崩れを起こしていたのを止めた。`lib/css.test.js` が `:root` 未定義参照を機械判定 |
| `uiEvent`（notify/setStatus/setWidget） | **動く**（ブラウザ確認済） | モック `:1886-1914` 相当を `nous/api/http/static-next/lib/shell.js:76` に、SSE の `ui_event` を `tabs/dev.js` のハンドラで受ける（バックエンドは `nous/application/chat/events.py` の `UIEventSSE`） |
| Wiki 検索 | **動く**（ブラウザ確認済） | `nous/api/http/static-next/tabs/wiki.js:25` の `.wiki-search`。一覧だけ畳み本文は壊さない（モック `:944-957` と同じ規則） |
| エージェントの4モーダル | **動く**（ブラウザ確認済） | `nous/api/http/static-next/tabs/agents.js:86` `openModal(kind)`（mem/state/diary/settings）。読み取りのみ。settings の編集 UI は作らない（正本は `agent.yaml`） |
| ターミナル / ファイルツリー / カンバン / 承認プレビュー / 質問ダイアログ | カンバンは**動く**、他は設計だけ | モックの `dock-kanban` は `kanbanPanel()` が nous の Kanban REST を叩いて動く。`dock-term` / `dock-ftree` は API 側が無い（`tabs/dev/files.js` の `filesPanel()`）。承認は `diff_hash` 一行のみで diff 本文をサーバーが返さない。質問ダイアログは `dialog_request` が承認専用のため選択肢回答が無い |

**モックに寄せないと決めたもの**: `#proj-sel`（承認スコープ）は project 概念がサーバー側に無い。
`dock-widget` は `setWidget` の受け皿だけ置き、常設はしない（モックも受信時に出すだけ）。

---

## まとめ

| # | 項目 | 判定 |
|---|---|---|
| 1 | 住居の背景＋エリア割当 | **動く**（ブラウザ確認済・回帰テスト6本） |
| 2 | 凭依の実体 | 設計だけ（ターン所有権の状態機械が前提） |
| 3 | 関係値の可視化と注入 | **動く**（ブラウザ確認済・12本） |
| 4 | アバターと表情差分 | Live2D風へ移行（M1-A: 旧VRM削除・法務完了 / M1-B: vendor＋manifest API＋mediaステージ実装済み（未デプロイ）） |
| 5 | 雑談 / カンバン内包 | どちらも**動く**（カンバンは nous 独自ボード・#251） |
| 6 | 可観測性の移植 | 設計だけ（5群が揃うまで削除に進めない） |
| 7 | モックとの差分（#212） | トークン / `uiEvent` / Wiki 検索 / 4モーダルは**動く**、`dock-term` 等は設計だけ |

未着手のまま残る決定: metrics/プロジェクト文脈を常設タブにするかドックにするか（6、常設タブは増やさない方針だけ決めた）。
kanban の正本は nous 側に決着済み（5、#251）。

---

## 8. デザイン基準の一本化（カード #233 / 2026-12-05）

`prototype/webui-mock/index.html` の `<style>` を `next.css` の末尾に**逐語で移植**し、以後の正本を
モックに置いた（`next.css` 内のバナー「モック正本: …」で区切ってある）。

- トークンはモックの `:root`（`--bg-*` `--text-*` `--accent-*` `--glass-*` `--radius-*`）。
  旧アプリの `--fg` / `--ok` / `--accent` は互換エイリアスとして残している。
- 部品の語彙: `.card`（面と `h3` 見出し）/ `.grid.agents`（カードの並び）/ `.frow`（ラベル+制御）/
  `.setnav`+`.setbody`+`.setpane`（設定・記憶の縦タブ）/ `.badge`（`.y .g .r .p .gray` のみ）/
  `.btn`（`.ghost` `.g` `.danger` `.small`）/ `.actions`（押せるものの列）/ `.kv`（キーと値）/
  `.chat-input`+`.composer`（入力）/ `.md-*`（Markdown）。
- モックに無いタブ（記憶・装備・タイムライン）も同じ語彙で組んだ。固有の器
  （`.housing-layout` `.hnow` `.wiki-layout` `.settings-shell` `.skillrow` `.avatar-box`）は
  `next.css` 側に規則を持つ。

**アプリ固有でモックと違う点（意図的）**

| 箇所 | モック | 実装 | 理由 |
|---|---|---|---|
| 設定の保存 | `.setbar` で一括 | 1フィールド単位の `保存` | 一括保存は触っていない項目まで巻き戻す（`tabs/config.js` 冒頭の事故） |
| ペインの表示 | `.panel.active` | `hidden` 属性 | `app.js` のタブ切替が `hidden`。`.panel:not([hidden])` を `next.css` で受ける |
| 狭い器 | 2カラム前提 | `.dbody` / `.approval` 内は1カラム | ドック右列 340px に `.frow`（180px+1fr）を置くと値が1文字幅に潰れる |
| 住居 | 談話ログと予算 `dl` | 出さない | ログの口がサーバーに無い。でっち上げない |
| メディア（タブ削除済み） | 表情モーダル | 出さない | 表情アセットが存在しない（項目4）。アバター表示は会話タブ、生成 UI は会話タブへ移設予定 |

### 空状態の基準

正本は `nous/api/http/static-next/lib/core.js:175-177` の JSDoc。

- 画面の地（見出し・サブの下）に置く空状態は `emptyCard()`。枠の無い裸の文字は出さない（#255）。
- リストの中の空状態は `empty()` のまま（`.card` の中に `.card` を作らない）。
- この2つ以外の独自の器は増やさない。増やすなら基準を先にここへ書く。

**検証**: `npx vitest run nous/api/http/static-next` = 22 files / 543 tests pass。
実ブラウザ（`/next` + `scripts/ui_stub_server.py` のフィクスチャ）で9タブを撮って、空状態・
横スクロール・白飛びが無いことを確認した。`scripts/parity_dashboard.py` は PASS。
