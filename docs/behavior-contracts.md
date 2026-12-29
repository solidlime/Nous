# Behavior Contracts（recall / search）

検索・想起（recall）が呼び出し側に約束する振る舞いの一覧。実装が変わってもここに
書いた契約は破らない。破る必要が出たら先にこの文書を直す。

## 1. advisory は黙って落とさない

- 検索品質が劣化している（embedding 不在・Qdrant 不在・reranker 失敗・calibration 不在など）場合、
  `SearchDiagnostics.add_advisory` に機械可読な code を記録する。同じ code は 1 回の検索で重複しない。
- 呼び出し側（MCP / REST / chat）は advisory が非空なら応答に載せる。**黙って品質を落とさない**。
- severity は `warn`（既定）または `info`。calibration artifact 不在は `info`。

## 2. trace は opt-in

- stage 別の詳細（`time_cue` / `calibration` など）は `SearchDiagnostics.trace_enabled=True` の
  ときだけ記録する。既定 off では `record()` は no-op で、regex 抽出以外の追加コストを持たない。
- trace は `{"stage": "...", ...}` の配列。cache hit でも finalize 段の記録は行われる。

## 3. time_cue は有界な昇格（ハードフィルタではない）

- クエリ中の過去方向の時間表現（今日 / 昨日 / 先週 / 先月 / 去年 / N日前 / N時間前 /
  N分前 / N週間前 / Nヶ月前 / 最近 / 先日 / 先ほど / さっき / この前）を正規表現だけで抽出し、
  tz-aware の `[start, end)` 窓を返す。未来表現は対象外。
- 窓に一致する記憶（timestamp 優先順位 `episodic_time` → `created_at` → `updated_at`）を
  top_k 内に最大 `time_cue_slots_high/medium/low`（既定 3/2/1）席だけ昇格する。
  一致しない候補を落とすことはなく、非一致候補同士の相対順は保持する。
- 既に top_k 内にある一致候補のために追加の席は使わない。昇格は決定的（同点は既存の
  スコア順・安定ソート）。`sort="updated_at"` の明示ソート時は順序を上書きしない。

## 4. calibration は semantic floor のみ

- `semantic floor` artifact はオフラインで作成した null 分布（無関係な2記憶のコサイン）から
  算出した下限。クエリ時は semantic arm の生コサインが `floor` 未満の候補だけを受け入れない。
  keyword / FTS 候補は対象外。
- artifact が無い場合は pass-through し `calibration_missing`（info）を 1 回記録する。
- artifact の `model` / `dimensions` が現行設定と不一致（stale）なら `calibration_stale` を記録し、
  ゲートを無効化する。**stale を理由に候補を勝手に落とさない**。
- artifact はモジュールキャッシュで読み、mtime 変更時のみ再読込する。
- 較正の更新は `scripts/calibrate_semantic_floor.py` の明示実行だけで行う（検索中に更新しない）。

## 5. 既存の順位互換

- 時間表現を含まないクエリ・calibration artifact が無い環境では、既存の RRF / rank_policy /
  decision gate の順位とスコアを変えない。
- フィルタ・ゲートは「採用候補（accepted）」に対してのみ作用し、落とされた候補を
  上位へ復活させない。

## 6. 性能予算

- 1 ターンの記憶取得は **1000ms 未満**を予算とする。time_cue は正規表現のみ、calibration は
  キャッシュ参照のみ、trace は既定 off でゼロコストを保つ。検索パスでモデル推論や
  ディスク走査を新規に増やさない。
