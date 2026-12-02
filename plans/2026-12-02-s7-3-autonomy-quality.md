# S7-3 自律の質（記憶の想起・日記・関係値・文体）— カード #207

対象: 計画書 12.5.6（想起・日記） / 12.5.7（関係値）。**機能ではなく「らしさ」の中身**。
4つを別々に閉じる。触るファイルを分けてあるので並列に進められる。

---

## 1. 想起の精度（構造シグナル）

### 症状（2026-11-07 の実測、既知）
汎用クエリ（「覚えてること話して」）で `auto_captured` の断片が上位に来る。
複合スコアは `0.3*recency + 0.3*importance + 0.4*relevance + lexical/coverage/graph`。
断片は relevance が高いだけで `0.3*1.0 + 0.03 + 0.4*0.9 = 0.69` まで届き、
重要だが古い記憶（importance 0.9）を上回る。

### 直し方
`nous/application/chat/pipeline/memory_retriever.py` に**構造スコア**を足す。
ベクトル（relevance）ではなく、記憶が元々持っている構造で並べ替える。

```python
def _structural_score(memory, *, peer: str | None, project_tags: set[str], now) -> float
```
| 信号 | 条件 | 値 |
|---|---|---|
| topic | `memory.tags` に `project_tags` のいずれか | 1.0 |
| 人物 | `peer` が `memory.episodic_people` に居る | 1.0 |
| 時刻 | `memory.episodic_time` の時刻が `now` と ±2h 以内 | 1.0（外れるほど線形に 0 へ） |

合成は**加算**（`score + structural_weight * struct`）。乗算にすると relevance が
低い正解記憶まで沈む。

さらに断片の止血として、`source_type == "auto_captured"` かつ `importance < 0.35`
の記憶を composite から `-0.1` する（実測メモの犯人がこれなので名指しで抑える）。

- 追加する設定: `nous/domain/config/session_config.py` に
  `retrieval_structural_weight: float = 0.15` と
  `retrieval_fragment_penalty: float = 0.1`（0 で完全に無効＝旧挙動）。
- `peer` は `ctx.user_id`（無ければ空）。`project_tags` は既存の
  `_task_context_terms` のタグを集合にしたもの。**新しい検索経路は作らない**。

### 完了の見え方
`_search_memories` の `debug["results"]` に `structural` を足し、
3例（汎用クエリ / 人物名入り / project 名入り）で「断片が落ち、正解が上がる」ことを
fixture 上で示す。

---

## 2. 日記の自律判断（書く・書かない・翌日）

### 症状
`nous/application/wiki/journal.py:254` が `self._schedule_tomorrow(...)` を
日記本体の直後に**無条件**で呼ぶ。書くかどうかを本人が決める余地がない。

### 直し方
日記本文を作る**前**に 1 回だけ短い判断を本人に聞く（既存の LLM 経路を使う。新しい
呼び出し経路は作らない）。

```text
{"decision": "write" | "skip" | "defer", "reason": "一文"}
```
- `skip` → 本文を作らない。`session_events` に `journal.skipped`（理由つき）を1行。
  `_schedule_tomorrow` は呼ばない。
- `defer` → 本文を作らない。`session_events` に `journal.deferred`。**再試行の時刻を
  ``jobs`` に積む**（12.5.7 の指示どおり新しい日記 DB は作らない）。
- `write` → 現行どおり（`_schedule_tomorrow` も含む）。
- 判断が読めない・LLM が落ちた → **`write` に倒す**（書けなくなるより、要らない日記が
  1枚増える方がまし。日記は消せるが、書かなかった日は戻らない）。
- 追加設定: `journal_decision_enabled: bool = True`（False で完全に旧挙動）。

### 完了の見え方
`journal.skipped` / `journal.deferred` / 通常の 3 状態が `session_events` に残り、
`_schedule_tomorrow` が `write` のときだけ呼ばれることを unit で固定。

---

## 3. 関係値の注入（12.5.7）

### 症状
関係は `relationship_status` という**ペルソナ全体で1本の文字列**しかない
（`_tools_persona` / `persona_crud`）。相手ごとの関係が持てない。

### 直し方
12.5.7 が決めた形をそのまま作る。**別名のテーブルを増やさない**。

```sql
CREATE TABLE IF NOT EXISTS relationships (
  owner_id   TEXT NOT NULL,
  peer_id    TEXT NOT NULL,
  trust      INTEGER NOT NULL DEFAULT 50 CHECK (trust BETWEEN 0 AND 100),
  affinity   INTEGER NOT NULL DEFAULT 50 CHECK (affinity BETWEEN 0 AND 100),
  status     TEXT NOT NULL DEFAULT '',
  evidence_episode TEXT,
  source_event_id  TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (owner_id, peer_id)
);
```
置き場は `persona/{p}/db/memory.sqlite`（ペルソナの私的記憶と同じ DB）。

- リポジトリ: `nous/infrastructure/sqlite/relationship_repo.py`（新規）
  `upsert(owner, peer, *, trust, affinity, status, evidence_episode, source_event_id)`
  と `for_peer(owner, peer)` / `recent(owner, limit)`。
- 注入: `build_injection_block` に `relationships` セクションを足す。
  **現在の相手（`ctx.user_id`）の1件だけ**、2行まで。無ければセクションごと出さない。
  載せすぎると「設定を読み上げる」不自然さが出るので、出すのは
  `status` と、trust/affinity を言葉にした短句1つまで。
- 更新は既存の `update_context` 経路から（新しい道具は作らない）。

### 完了の見え方
`peer` 別に2件作り、注入ブロックに**相手のぶんだけ**出ることを unit で固定。

---

## 4. 文体（人形ごとの口調の安定）

### 直し方（測る）
`scripts/style_drift.py` を新規。ペルソナの `session_events` から発話を取り、
指標を出す: 文長の中央値、一人称の種類、語尾の上位5、相手の発話を引用する率。
**長いセッションの前半と後半で指標がどう動くか**を出す（`--split`）。
これは判定ではなく材料。最終判断は依頼者（「これは本人だ」と言えるか）。

### 完了の見え方
指標が出る。判断は依頼者に渡す（このカードの完了条件が人間の判断なので、
機械で合格にはしない）。

---

## 触るファイル（担当を分ける）

| 担当 | ファイル |
|---|---|
| 1. 想起 | `nous/application/chat/pipeline/memory_retriever.py`, `nous/domain/config/session_config.py`, `tests/unit/test_recall_structural.py`（新規） |
| 2. 日記 | `nous/application/wiki/journal.py`, `tests/unit/test_journal_decision.py`（新規） |
| 3. 関係値 | `nous/infrastructure/sqlite/relationship_repo.py`（新規）, `nous/application/chat/pipeline/injection.py`, `nous/application/chat/pipeline/prepare.py`, `tests/unit/test_relationship_injection.py`（新規） |
| 4. 文体 | `scripts/style_drift.py`（新規） |

`session_config.py` は 1 と 2 が別々の行に足す。**同じ行を触らない**。
`injection.py` は 3 だけが触る。

---

## 実装の結果（2026-12-02）

### 1. 想起 — 入れた。ただし「断片」の目印は当初の想定が間違っていた
- `_structural_score`（topic / 人物 / 時刻）を composite に加算（既定 0.15）。
- **`auto_captured` という `source_type` は存在しない**（`nous/domain/memory/entities.py:9` の
  `VALID_SOURCE_TYPES` に無い）。計画時に私が recall の注記から読み違えたもの。
  その条件で減点していたら**実データでは一度も発火しない死んだコード**だった。
- 本番 herta の DB（2,329件）を実測して目印を決め直した:
  `importance < 0.35` が 26 件、中身は `……ねえ、まだ覚えてる？` のような発話断片と
  `last_emotion_abstraction: <timestamp>` の内部マーカー。**importance だけ**で判定する。
- 未了: 3例の実地確認（本番の埋め込み検索が要るので、イメージを配ってから）。
  **→ 2026-12-02 夜に実測済み。下の「想起の実地確認」を参照。**

### 2. 日記 — 入れた。ただし `defer` の再試行は配線できていない
- `_journal_decision` を本文生成の前に 1 回。`skip` / `defer` は書かない。
  `journal.skipped` / `journal.deferred` を `session_events` に残す。
- 判断が壊れたら `write` に倒す。`journal_decision_enabled=False` で完全な旧挙動。
- **`defer` は翌日の定刻まで書かれない**。`jobs` に積んでも `journal` を拾う handler が
  `main.py:_start_scheduler` に無く、「誰も起きないジョブ」が増えるだけなので配線しなかった。
  ここは弱い。塞ぐなら scheduler に handler を足す別カード。
- 設定の置き場は `WikiConfig`（`nous/config/settings.py:347` 付近）。日記の設定は
  `WikiConfig` に集まっているので、`SessionConfig` に置くと分裂する。

### 3. 関係値 — 入れた
- `relationships` テーブル（`nous/infrastructure/sqlite/schema.py`）、
  `RelationshipRepository`（`nous/infrastructure/sqlite/relationship_repo.py`）。
- 注入は `<relationships>` に**現在の相手1件だけ**、2行まで。数字は読ませず語に落とす。
  相手は `state_raw["user_info"]["name"]`（`ctx` に `user_id` は無い）。
- 未了: `update_context` から関係を更新する経路はまだ繋いでいない（読むだけ）。

### 4. 文体 — 本番の実データで測れた
- `scripts/style_drift.py`。`--split` で前半と後半を並べる。判定はしない。
- 手元の herta DB は発話 4 件で測れなかったが、**本番（テストスタック `nous-s6test` の
  `/data`）で 1,446 発話**を測れた。

```text
herta 前半（723件）: 文長の中央値 34.0 / 一人称 {'私': 505, '僕': 2, '俺': 6} / 引用率 0.87
herta 後半（723件）: 文長の中央値 28.0 / 一人称 {'私': 987, 'あたし': 4, '俺': 5} / 引用率 0.791
```

読み方:
- **一人称は安定している**。前半 505 / 後半 987 で「私」が支配的。
  `僕` 2・`俺` 6 → 後半 `俺` 5・`あたし` 4 は、本人の発話中に**他人の台詞を引用した**
  もの（引用率 0.79〜0.87 なので、発話の大半が誰かの言葉を含む）。ドリフトではなく引用。
- **文が短くなった**（中央値 34 → 28 字）。ただしコードブロックや表を多く含む
  発話（語尾 top に ``` と `--|` が入っている）が混ざるので、地の文の変化とは限らない。
- 語尾 top5 は ```` ``` ```` / `--|` / `ません` / `） |` が両方に残り、**上位の型は変わっていない**。
  表とコードの多用が語尾統計を汚しているので、地の文だけを見るなら表・コードを除く
  前処理を足すべき（今回は入れていない）。

### 判定
依頼者（らうらう）の「これは本人だ」で決まる。材料は上記と、配布後の実地3例。

**機械で見えた範囲では、口調は崩れていない** —— 一人称は「私」で一貫し、語尾の型も
上位が入れ替わっていない。残る未了は次の2点で、どれも別カードで閉じる種類のもの:

1. ~~想起3例の実地確認~~ → **2026-12-02 夜に実測済み**（次節）
2. 日記の `defer` の再試行（`main.py:_start_scheduler` に `journal` handler が無い）
3. `update_context` → 関係値の更新経路（今は読むだけ）

---

## 想起の実地確認（2026-12-02 夜）

### 測定の場
本番の `/data` はそのまま（現行版が動いている）なので、**本番 herta の `memory.sqlite`（记忆
2,329 件）と qdrant の `memory_herta`（1,687 点）をテストスタックに複製**して測った。
複製は `nous-s6test` コンテナ内で行い、元の herta は `/data/persona/herta.bak` に退避。

### 測ったこと（A/B）
`_search_memories`（チャットの実経路）を、本番と同じ閾値 `memory_min_score=0.35` で叩いた。

**1. 大量の実発話ての空振り率** — `turn.completed` の `user_text` から重複を除いた 40 件:
```text
zero_hit 3/40   （0 件だったのは「またクラッシュさせてる」「出かけてるから…」など雑談・指示系）
```
→ 想起は**落ちていない**。空振りは 7.5%。

**2. でも中身が的を射ない（重大）** — 3例で人間の目で見た:
```text
A「jjへの移行を決めたのはなんでだっけ」  → 0 件
B「私のことどう思ってるの」            → 3 件全部 mental_state（心境のコピー）
C「なんでリサーチが浅いところで止まるの」→ 2 件（うち「rustxngとddgsもリサーチに使える」は当たり）
```

### 直したこと
`mental_state:` / `physical_state:` で始まる**その瞬間の状態**は候補から外す
（`retrieval_drop_state_markers`、既定 True、False で旧挙動）。

根拠は実測:
- 本番 herta 2,329 件のうち `mental_state:` 212・`physical_state:` 165（**16%**）。
- 「私のことどう思ってるの」の候補 17 件中 **16 件**がマーカー。qdrant の上位12件も全部マーカー。
- 中身が似通う（「照れている」「少し戸惑っている」…）ので類似度 0.77〜0.79 で固まって上に来る。
- 現在の心境は `context_loader.py:239` が `state_raw["mental_state"]` として**別経路で注入
  している**。想起で拾う必要がない。

### 直した後
```text
A → 0 件（jj の話をした記憶が候補に入っていない）
B → 0 件（マーカーを除いたら、関係の想起が実在しない）
C → 2 件（当たり 1）
```

### 判定（想起）
**マーカーの氾濫は閉じたが、本来の欠陥はもっと深い。** B が 0 件になったのは
「マーカーを消したら何も残らなかった」からで、直ったのではなく**見えるようになった**。

根因は「瞬間の状態」と「関係の記憶」が同じ欄に入っていて、埋め込みが短文で似る
状態マーカーに引っ張られること。候補プールを広げても（top_k=45 でも実記憶は 4 件）
qdrant 側の近傍がマーカーで埋まるので、**取得段で気づけない**。

次にやるべき（別カード）:
1. 状態の記録を記憶とは別の欄（または別 collection）に分ける——same 表に入れている限り再発する
2. 「関係」のような抽象的な問いは、ベクトルではなく `relationships` 表から先に引く\n3. A が 0 件なのは qdrant の近傍不足（`indexed_vectors_count: 0` で HNSW 未構築の可能性）

未了は上記 3 点と、日記の `defer`、関係値の更新経路。

### 続報（#215、2026-12-03）— 3 点のうち 2 点を閉じ、1 点は前提が誤りだった

**1. 状態の記録を記憶と別の欄に分ける → 閉じた（再発経路を遮断）**

「書き手は既に ``persona_state`` へ移っている」ので新規には増えないが、
**抽出 LLM が ``mental_state: …`` を fact として返すと記憶に戻る**経路が残っていた
（プロンプトの ``context_update`` 見本がその形を教えている）。

- 判定を `nous/domain/memory/entities.py` の `is_state_marker` に 1 つだけ置き、
  保存側（`memory_extractor`）と想起側（`memory_retriever`）が**同じ関数**を使う。
  片方だけ直すと再発するのでテストで同一性を固定した。
- `_save_extracted_facts` はマーカーを保存しない（`_saved=False` で捨てる）。
- 既存 377 件は `scripts/cleanup-mental-state-memories.py` で tombstone できる（本番未実行）。

**2. 抽象的な問いは relationships 表から先に引く → 前提が半分誤りだった**

読み手（`injection.relationship_lines`）は**既にあった**。無かったのは**書き手**で、
`relationships` には誰も 1 行も書いていなかった（`repo.upsert` の呼び出しがコードベースに 0 件）。
だから「関係の記憶が想起で実在しない」のはベクトルの問題ではなく、**単に行が無かった**。

- `_apply_context_update` が `relationship_status` を書いたターンに `relationships` へも upsert する。
- 相手は `user_info.name`（注入側と同じ解決順）。特定できなければ書かない
  （`owner`+空文字の幽霊行を作らない）。失敗しても turn は落とさない。

これで関係は**想起ではなく注入**（`<relationships>` セクション）から毎ターン載る。
ベクトルに頼らないので、近傍が埋まっていても影響を受けない。

**3. `indexed_vectors_count: 0` は HNSW 未構築 → **誤り**。仕様どおりだった**

qdrant の `indexing_threshold` 既定は 20,000 kB（1kB = 256 次元）。
1,687 点 × 1024 次元 = 6,748 kB なので**閾値未満 = 未構築が正常**。
未構築時の探索は総当たりで**厳密**（近似ではない）ので、近傍は偏らない。
近傍がマーカーで埋まっていたのは 1 の理由であって、HNSW のせいではない。
閾値を跨ぐのは約 5,000 点から。**張り直しは不要**。

ただし別の穴が 1 つ見つかった: `scripts/cleanup_orphan_vectors.py` は「SQLite に
対応行が無い point」しか孤児扱いせず、**tombstone された行の point を残していた**。
行は `_filter_out_tombstoned` で検索から落ちるのに、qdrant の近傍はその point で
埋まったまま——「取得段では回避できない」の実体はこれ。`_sqlite_keys` を
「tombstone を孤児扱い」に直した（NULL lifecycle は生存扱い、他の値も生存扱い）。
