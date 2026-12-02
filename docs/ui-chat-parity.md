# チャットの見せ方 — pi-web との突き合わせ（カード #210 / S7-4）

基準は `/root/.npm-global/lib/node_modules/@agegr/pi-web`（v は `~/.pi/pi-web/current.txt`）、
README と `.next/types/app/api/**` の API 面。土台は `nous/api/http/static-next/`。

判定は3種だけ: **実装済み** / **対象外（理由）** / **未了**。
「未了」は口だけ作って繋いでいないものを含む。

---

## A. チャット表示

| 項目 | 判定 | 実体 |
|---|---|---|
| ペルソナ名の明示（herta / doll03 / あなた） | 実装済み | `lib/chatmsg.js` `displayName()` + `.msg .who` |
| キャラチップ（顔 + 名前 + 状態バッジ） | 実装済み | `lib/chatmsg.js` `faceFor()` / `messageNode()` |
| 人間側は「あなた」+ 中立アイコン | 実装済み | `chatmsg.js`（role=user は `あなた`、顔は出さない） |
| Markdown（見出し・リスト・表・コード・リンク） | 実装済み | `lib/markdown.js`（自作・依存なし） |
| シンタックスハイライト | 対象外 | 依存を増やさない方針（CSP `script-src 'self'` で CDN 不可）。`<pre class="md-pre"><code>` まで |
| thinking の折り畳み | 実装済み | `chatmsg.js` の `<details class="seg-thinking">` |
| ツール呼び出し（名前・引数要約・成否・所要） | 実装済み | `chatmsg.js` `toolCard()` / `tool_result` で id 突き合わせ |
| ツール結果が画像ならインライン | 実装済み | `chatmsg.js` `imagesIn()` → `<img>`。base64 は本文に出さない |
| ターン状態（実行中/完了/中断/承認待ち） | 実装済み | `msg.dataset.state` + `.msg-state`（`streaming/done/error`） |
| 承認待ちの表示 | 一部実装 | `chat_dialog` の承認カードは出す（`.dlg`）。ただし吹き出し単位の `awaiting` 状態は持っていない（`msg.dataset.state` は `streaming/done/error` の3種） |
| context 使用量とコスト | 一部実装 | usage（↑prompt ↓completion total）は `done` で出る。**コストは未了**（サーバーが金額を返さない） |
| スクロール追従 | 実装済み | `.msgs-end` の IntersectionObserver（pinned） |
| 「最新へ」ボタン | 実装済み | `.jump-latest` |
| 長い履歴の仮想化 | 実装済み（別手段） | `content-visibility: auto` + `.dpanel` の `backdrop-filter` 除去。**1000件で p95 25.2ms**（仮想化なしで達成） |

## B. コンポーザ

| 項目 | 判定 | 実体 |
|---|---|---|
| 送信 | 実装済み | `POST /api/chat/{p}` |
| 停止 | 対象外 | サーバーに転送中ターンの取り消し口が無い（`nous/api/http/routers/chat/` に無し）。**押させない**（押せて効かないボタンは嘘になる） |
| steer | 実装済み | `POST /api/chat/{p}/steer`（UI 接続済み） |
| follow-up | 実装済み | `POST /api/chat/{p}/follow_up` + 入力履歴に積む |
| `#` で別セッション/ペルソナ参照 | 対象外 | 文脈に他会話を混ぜる口がサーバー側に無い。S7-3（想起）の担当 |
| 添付（画像・テキスト・PDF）+ プレビュー | 一部実装 | サーバーは `application/pdf` まで受ける（`chat_management.py:32` の許可 MIME）。UI の送信と**プレビューの両方が未了** |
| 入力履歴（上下キー） | 実装済み | `sentLog` + `cursor`（キャレット位置で発火を限定） |
| 複数行 | 実装済み | textarea + Ctrl/Cmd+Enter |
| ドラッグ&ドロップ / ペースト画像 | 未了 | イベント配線だけ。`DataTransfer` → upload は未接続 |
| 送信前の宛先選択と常時表示 | 一部実装 | 宛先は `.chat-to` に常時表示（実装済み）。**切替は左の `agent-mini` からのみ**（コンポーザ内のセレクタは未了） |

## C. セッション操作

| 項目 | 判定 | 実体 |
|---|---|---|
| 一覧（新しい順・件数・自動命名） | 実装済み | `GET /api/chat/{p}/sessions` → `SessionManager.list_sessions()` |
| 検索 | 未了 | 一覧は全件。クライアント側の絞り込みもまだ無い |
| 改名 | 実装済み | `PUT /api/chat/{p}/sessions/{id}/title` |
| export | 実装済み（クライアント側） | 一覧の「保存」→ JSON を Blob で落とす（サーバーに口を増やさない） |
| 削除 | 実装済み | `DELETE /api/chat/{p}/sessions/{id}` |
| 分岐（過去発言から） | 実装済み | `POST .../rollback`（非破壊）+ 各発言の「ここから分岐」 |
| 分岐（新セッションを作る） | 未了 | ロールバックは同一セッション内。コピーして別 id を作る口は無い |
| 自動命名 | 実装済み | `SessionManager._auto_title()`（先頭の user 発言 40 文字） |
| 中断からの再開 | 未了 | `interrupted` 状態は見えるが、「続きから」を送る操作が無い |
| 失敗ターンの再試行 | 未了 | `error` 状態は出るが、再送のボタンが無い |

## E. 群像（3体以上が同じ流れに出るとき / カード #211 / S7-5）

前提: チャットのログは「1ペルソナとの会話」なので、そこに他の人格は出ない。
「誰が誰に話したか」は inbox の台帳にしか無いので、`GET /api/inbox/timeline` を
会話の形に組み直して**読み取り専用**で並べる（ack も expire も走らせない）。

| 項目 | 判定 | 実体 |
|---|---|---|
| 色にも左右にも頼らない発話者の区別 | 実装済み | 3重で示す。①名前（文字）②顔の右下のモノグラム（`H` / `003` / `あ`）③左レールの**線種**（solid / dashed / dotted / double / groove / ridge）。色は全員同じ `rgb(139,147,167)` で、濃淡にも意味を持たせていない |
| 線種の割り当て | 実装済み | `lib/group.js` `assignPatterns()`。**画面に出る全員の集合**に対して割り当てる（ハッシュ単体だと6人で衝突する）。実測: 4人 → double / solid / dotted /（human は solid）で衝突なし |
| 誰が誰に話しているか | 実装済み | `addresseeText()` → `→ ヘルタ` / `→ doll-001・doll-009・…`。自分自身と空宛先は出さない |
| 扇状送信の畳み方 | 実装済み | `collapseFanout()`。inbox は宛先ごとに1行なので、発話者+本文が同じ行を1行に畳んで宛先を連結する（行は消さない） |
| 人間の発話を同じ流れに混ぜるか | 決めた: 混ぜる | inbox の `human:*` と consult を1本の時系列に並べる。分けると「誰が誰に」を追うのに2画面を行き来することになる。人間は `あなた` + `あ` のモノグラムで、ペルソナと同じ枠組みで読める |
| 生の `human:` ID | 実装済み | `isHumanId()` で潰す。`human:rausraus` が画面に出たことは無い（実測済み） |
| 発言の順序と時刻 | 実装済み | `clock()` で `HH:MM`。並びは台帳の `created_at` 昇順 |
| 応答待ちのインジケータ | 実装済み | `pendingRow()` → `••• 返事待ち…`。**未処理（pending）が1つでも残っていれば待ちとして見せる**（配信済みと未配信が混ざるため） |
| キャラチップの省略規則 | 実装済み | `chipWidth()`。5体以上のスレッドでは名前を8文字で切り `…`、`title` に全文。実測: `doll-001-longname-test` → `doll-001-long…`（幅81px、折り返しなし） |
| 5体以上で凡例が折り返さないか | 実測済み | 7人（ヘルタ + doll5体 + あなた）で凡例の高さ 36px = 1段のまま。`flex-wrap` は付いているが実測では発動しない |
| 同時に喋る状況の再現 | 実測済み | 1体が `worktree:demo` の lease を保持したまま（`/shared/lease/acquire` 200 → 他 actor は 409 busy）、残りが別 worktree で作業し、そのやり取りが同じ流れに並ぶ形を実機で作った |

### 実測（2026-12-02、テストスタック nous-s6test-v2 / 画像 `s7-5d`）

- 3体 + 人間（`doll-003` / `ヘルタ` / `doll-042` / `あなた`）のスレッドで、誰が誰に話したかが初見で追えることを画面で確認
- 6人扇状送信（`herta` → doll5体 + あなた）は `→ doll-001・doll-009・doll-011・doll-042・doll-057・あなた` の1行に畳まれ、`••• 返事待ち…` が出る
- 宛先は最大3件で弾かれる（`409 {"error":"宛先は最大3件（6件）"}`）。6人へは2回に分けて送る実装上の制約
- 線種: `doll-003`=double / `ヘルタ`=solid / `doll-042`=dotted を `getComputedStyle` で実測（色は3者とも同一）
- スクリーンショット: `docs/evidence/s7-5-group-chat-2026-12-02.png`

### 未了（このカードの外）

- 群像パネルは**読むだけ**。ここから ack・返信・召喚はできない（`timeline.js` と同じ規則で揃えた）
- スレッドの折り畳み・検索・古いスレッドの窓化（スレッド数が増えると縦に伸びる）
- 通知（画面外に居るときに相談の到着を知らせる）は D 群のまま未了

---

## D. 周辺

| 項目 | 判定 |
|---|---|
| ファイル閲覧 / Git diff プレビュー | 未了（開発タブ側で S6-4 の承認 diff として一部あり） |
| subagents の進行ビュー | 未了 |
| 通知（承認待ち・相談の到着） | 未了（SSE は来ているが、画面外に居るときの通知が無い） |

---

## 実測（2026-12-02）

`tests/e2e/chat-display-verify.mjs`（実 Chromium、`/next/herta`）:

- 16/16 PASS
- 1000往復: 全件描画 904ms / スクロール p50 16.7ms / **p95 25.2ms** / max 26.9ms
  - 対照: 修正前は p50 82.5ms（原因は `.dpanel` の `backdrop-filter: blur(20px)`。
    除去後 16.6ms。`content-visibility` 単独では 81.5ms で効かなかった）
- スクリーンショット: `docs/evidence/s7-4-chat-display-2026-12-02.png`
  （ペルソナ名・チップ・表・コード・思考折り畳み・ツールカード・usage・「最新へ」）

## 次の手（このカードの外）

1. コスト表示 — サーバーが金額を返すようにする（S6-8 予算の台帳と合わせる）
2. 仮想化 — いまは 1000 件で足りている。5000 件を超えたら窓化を検討（実測してから）
3. `#` 参照とペルソナ切替セレクタ — S7-3 の想起と一緒に設計する
4. 中断からの再開 — `interrupted` の保存と再送の API が要る
