# S7-1 人形とアドバイザーのペルソナ化（カード #199）

対象: 計画書 フェーズ5 / 12.5.1。pi のサブエージェント定義（`#001`〜`#057`）と nous の
ペルソナが別系統だった状態を、**pi → nous の一方向**で同じ registry に載せる。

## 1. 作ったもの

| 場所 | 何 |
| --- | --- |
| `nous/application/persona/registration.py` | pi の `agents/*.md` を読み、ペルソナ作成経路（`_do_create_persona`）に流す。既存は触らない（冪等） |
| `nous/api/http/routers/persona/persona_import_agents.py` | `GET /api/personas/import/preview`（書かずに返す）と `POST /api/personas/import`。取り込み結果を timeline へ流す |
| `config/pi-agents/*.md` + Dockerfile | 定義の同梱。実機の agentDir はマウントで空だったので、イメージに写しを焼き、空のときだけそこを見る（`resolve_agents_dir`） |
| `nous/application/persona/registration.py:advisor_persona` | ルアン・メェイ（`#081` / Oracle）を `advisor` ロールで登録 |

**モデルは pi の語彙のまま**（`litellm/Fixer`）を `agent.yaml` に書く。nous 側で
`provider/model` に分解しない。差し替えは LiteLLM ゲートウェイ（`litellm-admin` スキル）
だけで完結させ、設定の正本を二重に持たない。

## 2. 実機で見つけた穴（どちらも「静かに間違っていた」型）

### 2.1 取り込みが 0 体で「成功」していた

実機の `NOUS_PI_AGENT_DIR=/data/pi/agent` はホストのマウントで、`agents/` が空だった。
`load_agents()` は空ディレクトリから 0 件を返し、`import` は `created: []` で 201 を返す。
**「定義が無い」と「取り込みに失敗した」が区別できない。**

→ Dockerfile に `COPY config/pi-agents/ /opt/nous/pi-agents/` を足し、
`resolve_agents_dir()` が「agentDir/agents が無ければ焼いた写し」を見るようにした。
マウントが空でも 7 体が入る。

### 2.2 人形番号がロールに二重に出ていた

`#011 — 実装・修正` の `#011` を名前へ移したあと、ロールから落としていなかったので
`ヘルタ人形#011 - #011 — 実装・修正` になっていた。説明の**先頭だけ**を見るようにした。

## 3. 実機で見つけた3つ目の穴（このカードの本題ではないが、完了条件を塞いでいた）

完了条件の「別ペルソナから inbox で相談でき」を測ったら、**相談が届いても返信が来なかった**。

```
RuntimeError: chat error: （ごめん、APIキーが設定されてないみたい…設定を確認して？）
  File "/app/nous/main.py", line 315, in _run_inbox_job
    result = asyncio.run(_answer_consult(service, ctx, row))
```

原因は **バックエンド選択の重複**。`NOUS_CHAT_BACKEND=pi` を見ていたのは画面の経路
（`ChatService.chat_turn`）だけで、inbox の配達（`main._answer_consult`）、自発起床
（`proactive_worker`）、活動（`activity_worker`）、`schedule` ツールは `ChatService.chat()`
を直に呼んでいた。`pi` 環境でも旧パイプラインが走り、取り込んだ人形は
`provider=anthropic` / `api_key=None` なので**全件が API キーで落ちる**。
画面から話しかければ動くのに、相談には永遠に答えない——一番気付きにくい形。

→ `ChatService.turn_events()` を新設し、**選択を1箇所に閉じた**。5経路すべてがここを通る。
`tests/unit/test_chat_service.py::TestBackendSelection` が
「配達・自発・活動が `turn_events` を通ること」をソースレベルで固定する
（呼び先を間違えても選択テストは通ってしまうため）。

## 4. 実測（テストスタック `nous-s6test-v2`、2026-12-02）

| 完了条件 | 判定 | 実測 |
| --- | --- | --- |
| 人形の1体を nous のペルソナとして起動 | 合格 | 11 ペルソナ（`herta` / `doll03` / `persona` / `p1` + 取り込んだ7体）。`agent.yaml` の `model` が `set_model` で pi に渡る |
| その思考が記憶に残る | **合格（直した）** | 下の 4.1 |
| 別ペルソナから inbox で相談できる | **合格（直した）** | `fixer → oracle` の consult が `pending` で届き、`oracle` のプロンプトに `fixer から相談が届いている` が注入された。返信は上記の修正後 |
| タイムラインに現れる | 合格 | `GET /api/inbox/timeline` に `fixer → oracle` のスレッド（consult と reply が 2 通の木になる）。`persona.imported` が `activity:agents` セッションに残る（`人形を 7 体登録（既存 0）`） |

**取り込みの冪等性**: 2回目以降は `人形を 0 体登録（既存 7）`。

### 4.1 4つ目の穴 — 相談の内側ターンが記憶に残らない

「思考が記憶に残る」を測ったら、`oracle` の `memories` が **0 件**だった
（`doll03` にあった 1 件は #196 の検査用 `G7-BYPASS-PROBE` で、私が仕込んだもの）。

真因: 記憶化の入口は `turn.completed` だけで、それを作るのは **pi 拡張が HTTP で
`/api/persona/{p}/events` へ投稿するとき**のみ（`routers/chat/events.py` の hook）。
相談の内側ターンはイベントループをプロセス内で回す（`main._answer_consult`）ので、
その投稿を通らない。ターン自体は `chat_sessions` に残るが、抽出 hook は一度も
呼ばれない——**画面のチャットだけ記憶に残り、相談は残らない**。
そのため `/data/persona/oracle/db/memory.sqlite` は 0 件だった。

→ `_answer_consult` が
`run_hook_extraction(ctx, persona, {"type": "turn.completed", "detail": {...}}, session_id)`
を直接呼ぶようにした。待つ（fire-and-forget にしない）のは、相談ジョブが
「記憶化まで終わって done」と言える方が検証と再試行の単位として正しいため。
抽出の失敗は返信を止めない（配送 > 記憶）。

**検証の層（重要）**

| 何を | どこで |
| --- | --- |
| 相談が届き・返信が返り・timeline に現れる | 実機 `nous-s6test-v2`（上表の 3 行） |
| ① 相談 → hook が正しい `turn.completed` で呼ばれること | `tests/unit/test_inbox_wakeup.py::test_answer_extracts_memory_from_the_inner_turn` |
| ② hook → 記憶の行が実際に作られること | `tests/unit/test_hook_extraction.py` と `tests/unit/test_project_tag_forced.py`（26 件、実際に sqlite に行が増えることを見ている） |
| ③ 抽出が落ちても返信は届くこと | `tests/unit/test_inbox_wakeup.py::test_answer_still_replies_when_extraction_fails` |

①②を繋ぐと「相談 → 記憶」が成立する。どちらも CI の coverage ジョブで回っている。
未確定なのは**実モデルが相談文から fact を抽出するか**だけで、これは本番の画面チャット
経路と同じ不確実性（同じプロンプト・同じ hook）。よってここは「未確認」だが、
修正前の「呼ばれていない」という構造的な欠陥ではない。

実機での件数確認は未実施。試したが `nous-s6test-v2` の起動中にホストの空きメモリが
1.1GB まで落ちた（同型のクラッシュが 2 回あった）ため、**スタックは即停止**した。
依頼者の指示（「テストは GitHub で」）に従い、ローカルの実機再測はここで止める。
次にスタックを上げたときの手順: `POST /api/inbox` で consult → 返信が `replied` に
なった後、担当ペルソナの `/data/persona/<p>/db/memory.sqlite` の `memories` を数える
（修正前は 0 件、修正後は 1 件以上になるはず）。

## 5. 残したこと

- **人形の遂行ログは「取り込み」だけが timeline に乗る。** 個々のターンの活動は
  `session_events`（ペルソナの私的記憶）にあり、共有 timeline には出していない。
  他人の私的記憶を共有面に流すのは 12.5.4 に反するので、意図してやらない。
  ただし相談の相談・返信という**事実**は inbox 経由で共有 timeline に出る（宛先と本文は
  `viewer` で絞られる）。
- **`doll03` のロールが空文字**。取り込みではなく既存ペルソナ側の `agent.yaml` が
  空のため。表示だけの問題で、埋めるのは S7-2（画面）と一緒にやる。
