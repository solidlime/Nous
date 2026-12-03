# #200 S2-3: 死にコードと重複の掃除（実測と三分類）

正本は `マルチエージェント環境 構築計画書.md` の**整理の手順 4**「死にコードの洗い出し」。
この文書はその実測記録で、**消したもの・残したもの・S8 送り**の三分類を固定する。

- 実施日: 2026-12-03
- 対象: `nous/` と `nous/api/http/static-next/`
- 方針: **迷ったら残す**。消すには「参照0」の実測を添える（計画書 手順4）。

## 使った道具

`vulture` も `knip` も入れていない（依存を増やさない方針）。代わりに自前のスキャナを
`/tmp` に置いて回した。**リポジトリには入れない**（一度きりの掃除に恒久的な道具を足さない）。

| 道具 | 何を見るか |
|---|---|
| `ruff --select F401,F811,F841` | 未使用 import・再定義・未使用ローカル変数 |
| `/tmp/deadscan2.py` | `nous/**/*.py` のトップレベル定義で、モジュール外から参照0のもの |
| `/tmp/jsdead.py` | `static-next/**/*.js` の `export` で、どこからも import されないもの |

`deadscan2.py` は次を除外する（**名前で呼ばれるので参照0でも生きている**）:
デコレータ付き（`@router.post` / `@mcp.tool` / `@property`）、`__all__` に載っている、
`_` 始まりの私有。この除外をしないと、ルート登録された関数を全部「死」と誤判定する。

ruff の結果は **0 件**だった。`F401`（未使用 import）は既に掃除済みで、今回の主戦場は
「定義はされているが誰も呼ばない」だった。

## 1. 消したもの

| 対象 | 根拠（実測） |
|---|---|
| `nous/api/http/routers/_error_handlers.py` の `error_500` | `nous/` `tests/` で参照0。同じファイルの `error_from_result` が実際に使われている（`persona/item.py` 6箇所、`memory/memory.py` 2箇所）ので、そちらに寄せた |
| `nous/api/http/routers/persona/persona_import_agents.py` の `settings_data_root` | 参照0。`get_settings().data_root` の1行ラッパーで、呼び元が直接 `get_settings()` を呼んでいる |
| `nous/application/persona/registration.py` の `agent_defaults_dir` | 参照0。定数 `AGENT_DEFAULTS_DIR` を返すだけ。定数自体は `nous/domain/config/agent_yaml.py:106` で使われているので残した（定数は削らない） |
| `nous/application/chat/pi_rpc_bridge.py` の `shutdown_bridge` | **これは死にコードではなかった**。下の「2. 配線を直したもの」を参照 |
| `nous/api/http/static-next/lib/core.js` の `frag` | `static-next/` 全体で参照0（`el()` が同じ仕事をする）。旧 `static/` の `frag` は別スコープのローカル変数で無関係 |
| `dock.js` の `saveDock` / `loadDock`、`group.js` の `HUMAN` / `groupRow` / `inboxText`、`markdown.js` の `inlineInto` | **export だけ外した**（関数は残した）。いずれも同じモジュール内で使われている。外に出していた必要が無いだけ |

`frag` を除く JS の6件は「削除」ではなく**公開面の縮小**。モジュール内で使われているので
実体は残る。テストからの参照も0件だったので `export` を外しても壊れない（vitest 533 で確認）。

## 2. 配線を直したもの（死にコードではなく「未接続」）

**S6 で3回出た「緑だが経路の終端が繋がっていない」型が、掃除の過程でもう1件見つかった。**

| 対象 | 何が起きていたか | 直し方 |
|---|---|---|
| `nous/application/chat/pi_rpc_bridge.py:740` `shutdown_bridge()` | 定義はあるが**どこからも呼ばれていない**。`nous/main.py` の `_shutdown()` はワーカー停止と `AppContextRegistry.close_all_async()` だけを行っていたので、**サーバーを止めても pi RPC の子プロセスが残っていた** | `_shutdown()` の最後に `asyncio.run(shutdown_bridge())` を足した。例外隔離の try で囲み、失敗しても他工程を飛ばさない |
| `nous/domain/memory/session_ids.py:28` `is_internal_session()` | 参照0。ただし同じ判定が `nous/infrastructure/sqlite/session_event_repo.py:182` で **SQL の `NOT LIKE` として手書き**されていた（`INTERNAL_SESSION_PREFIXES` を直接使っている）。関数は残し、定数と判定規則の正本であることを docstring で示す形にした | 削除しない（SQL 側で使えないだけで、判定規則の正本として意味がある） |

固定したテスト: `tests/unit/test_shutdown_bridge.py`（2本）。
**修正を戻すと赤になることを実測済み**（`git stash push nous/main.py` → 2 failed → `git stash pop`）。

## 3. 残したもの（意図的に残す）

| 対象 | 残す理由 |
|---|---|
| `pool.py` の `clear_tools_cache`、`orchestrator.py` の `reset_ledger_cache` | **テスト用フック**。docstring に「テスト・設定変更用」と明記されている。消すとテストがモジュール内部を直接触ることになる |
| `middleware.py` の `resolve_persona_from_token` | 明示的な**後方互換エイリアス**（`# Backward-compatible alias` のコメント付き）。外部利用者（Pi 拡張・旧クライアント）がいる可能性を潰せない。消すと静かに壊れる |
| `wiki/categories.py` の `category_label`、`profile/tokens.py` の `estimate_tokens`、`value_objects.py` の `importance_to_label` | **純関数でテストがある**。どれも「表示・見積り」のための変換で、呼び元がまだ無いだけ。`tokens.py` はモジュール全体が未使用（`TOKEN_WEIGHTS` も `DEFAULT_PROFILE_MAX_TOKENS` も参照0）だが、docstring に設計意図（日次 curation の量ゲート、既定 3000 token）が書かれており、**捨てる前に S8 の削除ゲートで判断する**（計画書 手順6「非推奨の印を付けて1〜2回様子見」に相当） |
| `sqlite/mot_thoughts.py` の `save_thought` | 参照0だが、**読み側は生きている**（`nous/domain/search/engine.py:655` の `fetch_mot_thoughts`）。書き手が居ないので表は常に空＝MoT の想起が常に空振りする。これは削除対象ではなく**未実装**（別カード #215 の想起品質と同じ根） |
| `application/chat/tools/shared_browser.py` の `SharedBrowser` | S6-6 の計画書（`plans/2026-12-02-s6-6-shared-browser.md`）に対応するクライアント。**manager 側（`nous/services/shared_browser.py`）は配線済み**で、ツール側だけ未接続。S8 送り |
| `nous/services/shared_sandbox.py` / `shared_browser.py` の同名ヘルパー群 | 2つのサービスが同じ骨格（`_auth` / `_db` / `_expire_due` / `_kill_group` / `_sweep_loop` / `_ttl` / `_iso`）を持つ。**統合しない**。S6-3 で shared_sandbox から写して作った経緯があり、統合すると片方の変更が他方の挙動を変える。挙動の差分0が完了条件のカードでは触らない |

## 4. S8 送り（新画面が代替済み・削除は parity 実測後）

**旧 `/dashboard` 配下は今回1行も削除していない**（#194 の決定）。新画面が代替済みの
ものは一覧だけ作り、削除は S8 の削除ゲートで parity を実測してから行う。

| 旧資産 | 新画面での代替 | 状態 |
|---|---|---|
| `nous/api/http/static/` の 9〜10 タブ（非 vendor 28,443行） | `static-next/` の 5 タブ + ドック | 並走中。S8 で削除判断 |
| 旧 `/dashboard` 専用ルーター約 78EP | `static-next/` 用の新ルーター | 並走中 |
| 旧 `/dashboard` の可観測性タブ | `static-next/tabs/` に未移植（`docs/ui-screens-parity.md` 6章が「設計だけ」） | S8 か別カード |
| `nous/application/chat` の旧推論経路 | Pi 経路 | **S5-4 で前倒し削除**（計画書の表） |

## 検証

| 種別 | 結果 |
|---|---|
| `ruff --select F401,F811,F841` | 0 件（変更前後とも） |
| `npx vitest run` | **533 passed**（49 files） |
| `pytest`（影響ファイル） | 71 + 2 passed（`test_wiki_categories` / `test_profile_tokens` / `test_importance_labels` / `test_agent_yaml` / `test_persona_middleware` / `test_shutdown_bridge`） |
| `node --check`（4ファイル） | OK |
| 修正を戻して赤になるか | `test_shutdown_bridge` が 2 failed → 戻すと緑（実測） |

**回していないもの**: `tests/unit/` 全体の pytest は OOM でコアダンプする（既知）。
影響ファイル単位で回した。`tests/` 全体を通しで緑にはしていない。

## 数え方の注意（次に同じ掃除をする人へ）

`deadscan2.py` の「参照0」は**文字列としての出現回数**であって、実行時の到達性ではない。
今回それを踏んだ: `shutdown_bridge` は参照0だったが、死んでいたのは関数ではなく**呼び出し**だった。
逆に `resolve_persona_from_token` は参照0だが、外部からの利用を排除できないので残した。
**参照0は削除の必要条件であって十分条件ではない。**
