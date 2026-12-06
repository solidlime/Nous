# #256 recalled_memory の採用判定 v2（設計からやり直し）

status: PLAN（未実装）
決定: ユーザーが C 案（設計からやり直し）を選択。v1 の差分は破棄し、以下で組み直す。

## 症状（実測済み）

本番 `memory_herta`（Qdrant 1685 点、ruri-v3-70m 256次元）で 80 記憶を測った結果:

- cosine の全範囲は **0.7332〜0.8471**。0.35 等の低い床は no-op、0.75 で related 消失 0 / unrelated 7/24 削減。
- **related の最小 0.7536 < unrelated の最大 0.8238** で cosine 単体では分離不能。語彙類似だけで意図を読めないのが症状の正体。
- したがって「cosine の床」だけでは不完全。**採否の根拠を 1 箇所に集約し、根拠の強さを明示する**のが本設計の目的。

## 現状の構造（grep で確認した事実）

- 注入ブロックを組み立てる場所は **2 系統**ある。
  - chat: `nous/application/chat/pipeline/memory_retriever.py:256` が `format_memory_lines` を呼び `related_memories` 文字列を作る。
  - pi: `nous/api/http/routers/memory/search.py:281` が `build_injection_block` を呼ぶ（`<recalled_memory>` を描画する唯一の場所、`injection.py:458`）。
- `<recent_memory>`（digest）と `<core_memory>` を描画するのは `build_injection_block` だけ（`injection.py:453,456`）。core 本体は `context_loader._build_context_section` が作る。
- `ranker.py:44-56` はソース別 RRF 後に **key ごとに score 最大の 1 件だけ**を残す。multi-hop で問いが書き換わると、残る 1 件の cosine が「元の問いへの一致」でなくなる（engine が hop ごとに問いを差し替えるため）。
- `results[]`（debug と API 応答）は**利用者の指示（m01860）で触らない**。

## 設計

### 1. 採用判定を 1 関数に集約（`injection.py`）

```python
@dataclass(frozen=True)
class Admission:
    rows: list          # 採用した SearchResult（元の順序を保つ）
    lines: list[str]    # 整形行
    keys: set[str]      # 採用した key（重複除去と件数の唯一の根拠）
    rejected: int

def admit_memories(
    rows: list,
    *,
    min_relevance: float | None = None,   # None = 床なし
    exclude_keys: frozenset[str] = frozenset(),
    min_score: float | None = None,       # 既存 memory_min_score
) -> Admission
```

- 採否の根拠は **`admission_cosine` / `admission_lexical` のみ**（下記 2）。
- `exclude_keys` は key 比較（`str(m.key)`）で行い、整形前に落とす。
- `format_memory_lines` は `admit_memories(...)` の薄いラッパにし、既存シグネチャ（`(text, memories_list)` を返す）を維持する。**既存呼び出し元（`memory_retriever.py:256`、`search.py:256`、`tree_session.py`、`prepare.py`）はこの関数経由に統一**。

### 2. 根拠の来歴（engine / ranker）

- `nous/domain/search/models.py:97 SearchResult` に追加:
  - `admission_cosine: float | None = None`
  - `admission_lexical: float | None = None`
  - 意味: **元の問い（hop 1 の q）に対して測った値だけ**が入る。None = 根拠なし。
- engine: hop 1 の候補に `cosine` / `lexical_score` を写す。**hop > 1 で初出した候補は None**（問いが書き換わっているので元問いの根拠にならない）。
- ranker: 併合した group 内の `admission_*` の **max** を勝者に載せる（勝者の値が None でも、同じ key で hop 1 に居たなら根拠が残る）。
- 採否は `admission_cosine >= min_relevance or admission_lexical > 0`。両方 None は棄却（根拠なしは通さない）。
- `score` / `cosine` / `results[]` は無変更。`_has_relevance` の「全行 None ならゲート解除」フォールバックは**削除**（根拠なしは棄却が正しい）。

### 3. 重複除去（描画側で実キーを使う）

- `build_injection_block` は既に `_digest_lines` で digest の実キーを持つ（`injection.py:441`）。ここに core のキーを加える。
- `context_loader._build_context_section` の戻り値を `(state_body, core_body, core_keys)` に拡張（内部関数。呼び出し元は `injection.py` と `search.py` のみ）。core の選択ロジックは**再実装しない**。
- `build_injection_block` の戻り値を `(block, admission)` に拡張。`memories: str` 引数は廃止し、`recalled_rows: list` に一本化する（両方受ける二重インターフェースを残さない）。
- `prompt_inject` のイベント件数は `len(admission.keys)`（実際に描画した行数）。旧 episode フォールバックも同じ `admission` を通し、棄却済み行を再注入しない。

### 4. 手動検索は床なし

- `search.py` の `_build_injection(..., inject=True)` のときだけ `min_relevance=getattr(config, "memory_min_relevance", 0.75)` を渡す。手動検索（`inject=False`）は `None`（従来どおり無フィルタ）。設定値 `0` は「床なし」として扱う（`0` を偽値で潰さない）。

## 触るファイル

| ファイル | 変更 |
|---|---|
| `nous/application/chat/pipeline/injection.py` | `Admission`/`admit_memories` 新設、`build_injection_block` の戻り値と引数変更、`format_memory_lines` をラッパ化 |
| `nous/domain/search/models.py` | `SearchResult.admission_cosine/admission_lexical` 追加 |
| `nous/domain/search/engine.py` | hop 1 のみ根拠を写す |
| `nous/domain/search/ranker.py` | 併合 group の admission max を勝者へ |
| `nous/application/chat/pipeline/context_loader.py` | `_build_context_section` が core_keys も返す |
| `nous/application/chat/pipeline/memory_retriever.py` | `admit_memories` 経由に統一、`_has_relevance` の解除フォールバック削除 |
| `nous/application/chat/pipeline/prepare.py` | 戻り値変更の追従（`memories_list` を admission.rows から） |
| `nous/api/http/routers/memory/search.py` | `min_relevance` を `inject` 時のみ、`recalled_rows` + digest/core keys を渡す |
| `nous/application/chat/tree_session.py` | 追従 |

**触らない**: `results[]` の形（`search.py:265`）、`_injected_memory_keys`（`tree_session.py:52-54`）、pi 拡張（`pi/extensions/nous-events.ts`）、compression、`_build_digest` の再輸出（`prepare.py:26`）。

## 受け入れテスト

1. hop 2 で初出した候補（`admission_cosine=None`）は、cosine が高くても注入されない。
2. ranker 併合で hop 1 の根拠が勝者に残る（同じ key が複数ソースに居る場合）。
3. digest / core に載った key は `<recalled_memory>` 本文にも `prompt_inject` イベントにも出ない（実 HTTP 経路で検証）。
4. `min_relevance=0.75` で related（実データ 0.7536 以上）が落ちない。`test_unrelated_but_high_cosine_still_passes` は「分離できない既知の限界」として維持。
5. 手動検索（`inject=False`）は床なしで従来同じ結果。
6. 既存テスト通し（3891 件）が無変更で通る。落ちるテストは設計変更に追従して書き換える（`test_prompt_inject_only_when_inject_flag` は候補と採用を分けたフィクスチャにする）。
