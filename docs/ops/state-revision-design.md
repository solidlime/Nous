# 状態更新の revision 方式と item 抽出の合流点 — 設計（実装は別カード）

カード #205（S1-3 / S3-1）の4点目。**ここで確定させるのは設計までで、実装は切る。**
対象は計画書 528 行（契約の固定）と 836 行（S3 の `state_update_meta` /
`applied_updates`）に対応する。

---

## 1. 現状（実測した事実）

| 事実 | 場所 |
|---|---|
| 状態は**上書きではなく bi-temporal 追記** | `nous/infrastructure/sqlite/persona_repo.py:84-118` |
| 現行値を閉じる（`valid_until=now`）→ 新行を INSERT（`valid_from=now`） | 同上 |
| PK は `(persona, key, valid_from)`。**revision 列は無い** | `nous/infrastructure/sqlite/schema.py:62-71` |
| 現行値の読み手は `valid_until IS NULL` | `nous/infrastructure/sqlite/persona_repo.py:26-33` |
| `change_source` 引数はあるが、**service の全呼び出しが渡していない**（NULL） | `nous/domain/persona/service.py:107-155` |
| 楽観ロックは無い。同 key を2人が書くと2行積まれ、後の行が現行 | 実測 |
| `user_info` / `persona_info` は**履歴なしのキー上書き** | `nous/infrastructure/sqlite/schema.py:78-92` |
| `last_state_update` は書き手多数、読み手は表示1箇所だけ | `nous/api/http/routers/persona/persona_dashboard.py:123` |

**bi-temporal なので「過去は消えない」。足りないのは「今この瞬間、誰の書いた値が
勝つか」の規則**。それが無いので、遅れて届いた抽出が新しい値を黙って上書きする。

## 2. 決めること — revision 方式

### 2.1 列

`context_state` に1列足す。

```sql
ALTER TABLE context_state ADD COLUMN revision INTEGER NOT NULL DEFAULT 0;
```

- 既存行は 0。マイグレーションは `DEFAULT` で埋まるので backfill 不要。
- `(persona, key)` ごとに単調増加。**全体の通し番号ではない**（key を跨いだ
  比較に意味は無い）。

### 2.2 書き込み API

```python
def update_state(
    self,
    persona: str,
    key: str,
    value: str,
    source: str,
    expected_revision: int | None = None,  # None = 無条件（今の挙動）
) -> Result[int, RepositoryError]:  # 成功時は新しい revision
```

- `expected_revision is None` なら今までどおり（後勝ち）。既存の呼び手を壊さない。
- 値が入っていれば `WHERE ... AND revision = ?` で一致を要求し、
  0 行更新なら `ConflictError`（**新規のエラー型**）。
- INSERT する revision は「閉じた行の revision + 1」。`BEGIN IMMEDIATE` の中で
  読むので、同時書き込みでも飛ばない。
- `source` を**必須にする**。今 NULL なのは呼び手が渡していないからで、
  誰が勝ったかを後から追えないのは revision を入れても同じ。

### 2.3 読み込み API

```python
def get_current_state_with_revision(persona, key) -> tuple[str, int] | None
```

既存の `get_current_state` は値だけ返す。revision が要る呼び手（抽出の合流点）用に
別メソッドを足す。**既存の戻り値は変えない**（多数の呼び手がいる）。

### 2.4 どの書き手が revision を使うか

全部には要らない。**読んでから書くまでに時間が空く経路だけ**。

| 書き手 | revision を使うか | 理由 |
|---|---|---|
| メインLLM の `update_context` ツール | **使う** | LLM が古い状態を読んでから書く。ターンが長いと追い越される |
| ターン後抽出（MemoryLLM） | **使う** | 同上。抽出はターンの最後に走る |
| hook 抽出（`turn.completed`） | **使う** | 上と同型。しかも非同期で遅れて届く |
| body/emotion decay | 使わない | 現在値を読まずに減衰係数を掛ける。読むなら使うべきだが、まずは範囲外 |
| circadian drift | 使わない | 同上 |
| ダッシュボードの設定画面 | 使わない | 人間の明示操作。後勝ちでよい |

**迷ったときの規則**: 「読む → 考える → 書く」の間に他の書き手が入り得るなら
revision を使う。単純な変換（今の値 × 係数）なら要らない。

### 2.5 衝突したときの振る舞い

**自動マージはしない。** 衝突したら:

1. 書き込みを諦める（例外を握り潰さず、呼び手へ返す）
2. ターン後抽出なら**次のターンに持ち越さない**（古い観測を後から書く方が有害）
3. ログに `persona / key / expected / actual` を残す

理由: 状態は単一値で、マージのしようがない（fatigue が 0.3 と 0.5 で衝突したとき
正しいのはどちらでもない）。**捨てる方が安全**。

## 3. 決めること — item 抽出の合流点（#162）

### 3.1 現状の配線

`run_memory_llm`（`nous/application/chat/memory_extractor.py:360-417`）は直列:

1. `_save_extracted_facts`（:389）
2. `_apply_context_update`（:401）
3. `_apply_inventory_update`（:406）

**状態 → item の順**。同じターンで両方走る。

### 3.2 排他の現状（フラグ単位）

`_context_update_skips`（同 :317-341）: メインLLM が `update_context` を呼んだら
emotion/body/state_text/user_* を skip、`item_*` を呼んだら inventory を skip。

**キー単位ではない**。`update_context` で fatigue だけ書いたターンでも、
抽出側の relationship_status は適用される（:311 に「安全側に倒している」と注記）。

### 3.3 決めること

**(a) `appearance` は二重書きの実在する点。** `item_equip`（MCP）と
抽出の `_apply_inventory_update` が同じ `context_state.appearance` を書く
（`nous/domain/equipment/service.py:38`）。今は item_* 呼出があったターンだけ
skip で排他しているが、pi 経路で `tool_calls_log` が欠けると効かない。

→ **`appearance` は直接書かず、`recompute_appearance()` の結果を
revision 付きで書く**。装備が変わっていなければ値も変わらないので衝突しない。

**(b) 合流点の順序は「状態 → item」を維持する。** 逆にすると、item の効果
（装備による見た目）を状態更新が上書きする。今の順序に意味があるので変えない。

**(c) `equipped_items` 列（`memories` テーブル）は触らない。** これは記憶作成時の
スナップショットで、現行装備の保存先ではない（`memory_crud_repo.py:45,83,107,474`、
importer 2件のみが書き手）。名前が紛らわしいが**別物**。混同すると
「装備を変えたのに古い記憶のスナップショットが変わる」ことになる。

**(d) skip の粒度はフラグのままにする。** キー単位にすると、
`update_context` が `environment` だけ書いたターンで抽出の `fatigue` が
適用され、かえって二重になる。**広めに skip する方が安全**という現状の判断は正しい。

## 4. 実装の切り方（別カード）

| 段階 | 内容 | 前提 |
|---|---|---|
| A | `context_state.revision` 列 + マイグレーション + 既存テスト緑 | 無し（今すぐ可） |
| B | `update_state(expected_revision=…)` と `ConflictError`、テスト | A |
| C | 3つの書き手（MCP/抽出/hook）に revision を配線 | B |
| D | `appearance` を `recompute_appearance` 経由に統一 | B |
| E | 衝突ログの観測と、実際に衝突が起きるかの実測 | C |

**A と B は独立に価値がある**（revision が入るだけで「誰が勝ったか」が追える）。
E は「本当に衝突しているか」の実測で、これが出るまで C の必要性は確定しない
——今のところ**衝突の実例は観測していない**（楽観ロックが無いので起きても
静かに通る。だから見えていないだけの可能性がある）。

## 5. 測っていないこと

- 実際に衝突が起きているか。`change_source` が全 NULL なので、今のデータからは
  「誰が書いたか」を復元できず、**衝突の証拠を遡って数えられない**。
  これは A を入れる前後で比較するしかない。
- `last_state_update` を鮮度判定に使う読み手が他にいるか（表示1箇所しか
  見つかっていないが、動的な参照は未確認）。
