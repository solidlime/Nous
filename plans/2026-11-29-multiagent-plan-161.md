# カード161: マルチエージェント構築計画書の追加要件を完成させる

対象: `マルチエージェント環境 構築計画書.md` と `research/multiagent-oss/`。文書だけを変更し、サービス導入・アプリ実装・本番操作は行わない。cwd外のファイルを作成・変更しない。追加依頼として、処理フロー・プロジェクト構造・DB構造・ペルソナ保有ディレクトリの配置を本計画書に記載する。

## 確定した要件

- UIはNous WebUI、OrchestratorはNous Python、Piは `pi --mode rpc`。既定人格はヘルタ・ルアン・既存人形全員で差し替え可能。アバターは素材不要の2D表示基盤だけ。
- 現行sandbox-managerを共有化。全エージェントが同じ開発領域・ブラウザ・ツール基盤を利用し、実行者と競合を追跡する。
- Wiki.jsを共通知識の正本として導入。Nousの自動編纂とQdrant意味検索を維持する。日記・プロフィールは本人と人間だけが閲覧できる私的ページに残す（今回のユーザー確認）。
- 日記は本人が書く・見送るを判断する。体調・感情が判断と文体に影響する。日記を見送っても状態保守と翌日の予定処理は止めない。
- 所持品・context_note・mental_state・physical_stateは、明示ツール＋終端抽出＋変更/確認日時＋失敗の再試行で更新漏れを検知する。変更がないことも正常結果にする。
- 関係値は有向の親密度・信頼と根拠エピソード。権限や承認を関係値で変更しない。
- DS920+はユーザー最新申告のRAM24GBを計画前提とする。以前の20GB記録を優先しない。CPU4コアを考慮し初期同時実行数を低く設定、実機検証で調整する。
- フェーズ1.5の撤去条件は、①会話・ツール・中断/再開 ②記憶・所持品/状態・ペルソナ分離 ③履歴永続化・障害復旧、の3群に確定（今回のユーザー確認）。
- 移行後は、既存のディレクトリに縛られず整理した構造にしてよい（ユーザー追加了承）。ソース・私的な永続データ・共有workspace・一時データ・秘密を用途別に配置する。互換APIとデータ保全を守り、整理だけのために機能や依存を増やさない。

## 作業順序と担当

1. オーケストレーター: 既存文書・ユーザー決定・調査報告を照合し、本計画を作る（完了）。
2. #042: Wiki.jsの版別API・actor・コメント・DB・差分同期とsteel-browserの既知条件を一次資料で確認。新規 `research/multiagent-oss/integration-check.md` のみ担当（完了。採用本線はv3.6.1 REST/PAT/PostgreSQL 17+）。
3. #011: 上の決定を本文・決定表・ロードマップ・セッション割当・完了条件に一貫して反映。`マルチエージェント環境 構築計画書.md` のみ担当。調査の推測を確定事実にしない。
4. オーケストレーター: 最終選定を `research/multiagent-oss/README.md` にまとめ、古いリサーチのRAM/候補/ライセンス推測が正本でないことを明記する。#042と#011のファイルには並列で書き込まない。
5. 追加の構造設計（今回のユーザー依頼）: #009の読み取り専用探索をDB/ペルソナ保存先と、実行入口/ソース構造/コンテナ配置の2担当に分ける。オーケストレーターが結果を照合して第14〜17章の設計を決め、#011が直前の修正を終えてから同じ計画書だけに追記する。現行と新設を明示し、会話・自律/Inbox・日記/状態保守・共有Wiki/検索・開発/承認の流れ、ソース配置、NASホスト↔コンテナのマウント、既存/新設テーブルと主キー・参照・再送キー、ペルソナ定義/DB/セッション/素材/私有homeと共有workspaceの関係を記載する。秘密値やユーザー実データは読まない。
6. 文書検証: 決定と反する残記述、相対リンク、表/コードフェンス、空白、機密、変更対象を確認。実装のない文書変更なのでアプリテスト・型・カバレッジはN/A。
7. ルアン・メェイ: 独立した文脈で、要件の充足・運用可能性・未確認事項の扱い・章間の矛盾を審査。追加4章と既存章の接続も対象。PASS以外は修正する。
8. 検証・審査後に文書をコミットし、成果物を提示してカード161をDONEへ移す。外部公開/pushは行わない。

## 検証の完了条件

- 追加6要件すべてに構成・データの所有者・実装担当セッション・確認方法がある。
- Wiki.jsの自動編纂と索引同期に、更新者、手編集、競合、削除、障害/復旧の経路がある。コメントの投稿者も識別できる。
- 日記を連続で見送っても、記憶・状態保守・翌日の予定が止まらず、強制日記にならない。
- 状態に変化がない/再送/空抽出/失敗を区別し、取得・消費・装備を二重適用しない設計を明記する。
- 非公開記憶と共有開発基盤の境界が明示され、root・共有ブラウザ・管理トークンから迂回できないことを実装時の必須検証に含める。
- RAM24GB、既定人格全員、2Dのみ、Nous WebUI維持、parity gate3群が一貫している。
- 残る項目は仕様の穴として放置せず、担当・試験・不合格時の対応を持つ実装前ゲートにする。
- 追加4章には実コードの根拠と現行/計画の区別を付ける。各データの正本・実体パス・読書き主体・マウント先が分かり、共有workspaceやブラウザから私的DB/日記/資格情報へアクセスできない配置にする。
- DBは既存SQLiteとWiki.js管理のPostgreSQL、Qdrantの役割を分ける。新しいOrchestrator台帳と状態メタのテーブルは設計案として列・一意キー・状態遷移・再送/復旧方法を記載し、同じ正本を二重に作らない。

## 追加4章の設計決定（オーケストレーター作成、2026-11-30）

以下を第14〜17章として本計画書に追記する。実装済みと読めないように、冒頭で現行の根拠と移行先の設計を区別する。ディレクトリ名・新設テーブルは採用する設計案として具体化し、実装セッションのmigrationで固定する。

（工程の整合修正）新配置・agent定義・Node/Pi同梱・RPC最小経路はS5の担当とする。S2はカンバンの棚卸し、S4はカンバンのサービス化だけを扱う。Orchestrator制御台帳はScheduler/Inbox/leaseの実装と合わせてS6へ置く。以下の旧割当もこの修正を優先し、主計画書と揃える。

### 第14章: 処理フロー

- 物理配置を確定: 既存NousコンテナにNode/Piを同梱する（DockerfileはS5で変更予定）。Python Orchestratorが会話・自律用Piを同コンテナ内の子プロセスとして必要時に起こす。別の常駐Orchestratorやpi-webは追加しない。開発用Piだけsandbox-manager経由で共有sandboxのworktree内に起こす（stdin/stdout RPC中継はmanagerの追加実装）。Nous本体にdocker.sockを足さない。
- 会話のsequence図: WebUI→既存chat API→Orchestrator（actor確定、予算予約、persona/session lease）→Pi RPC→nous-events拡張→既存searchで私的+共有の認可済み文脈→Pi返信/ツールイベント→Orchestrator→SSE/UI。モデルのactor引数は受け付けずプロセスに束縛。終了時にdurableイベント保存→状態保守job→予算確定→lease解放。会話Piのbuiltin shell/read/write/editと自動ロードの拡張を許可しない。信頼済みの記憶/共有サービス用拡張だけを登録する。
- `session_events.id`は現状連番であり重複排除にならない。新設の `source_event_id` UNIQUEで同じRPCイベントを再送可能にする。Pi JSONLは会話の正本、SQLiteイベント/セッション一覧は派生の観測・検索用。片方だけ二重書き成功する問題はJSONL/保存済みeventからreplayして補う。
- 5つの表または図: Inbox/Schedulerの起床→ack/lease/retry→報告→休眠／定時日記のwrite・skip・deferと独立した状態/翌日予定／WikiのAPI更新・コメント・durable同期job・reconcile・Qdrant索引（API完了前にjob意図を保存し、結果不明時は再照合して重複ページ/コメントを避ける）／共有browserのlease・context分離・期限切れ／dev依頼→worktree→diff hash/base commit固定→人間承認→再検証→merge（差分変更で承認失効）。
- エラーの行き先: UI切断でもjob状態を残す、Pi停止は失敗/再開可能にする、外部API/索引停止は再試行、skipは成功扱い・deferは再予約。追加の未承認サービスや新たなLLM往復を増やさない。

### 第15章: ソースの配置

- 既存レイヤー `nous/api/http/`、`nous/application/`、`nous/domain/`、`nous/infrastructure/` を生かす。backend/frontendへ全体を引っ越す作業は入れない。APIルートとSSEの互換を保つ。
- 具体ツリー: `nous/main.py`（組立だけ）、`nous/api/http/routers/agents.py`・`approvals.py`（新設）、既存chat/events・memory/wiki・personaルート、`static/features/`（agent/housing/approval画面の追加）。
- 新設 `nous/application/orchestrator/{service,registry,scheduler,inbox,jobs}.py`（起床/予算/lease/承認はこの責務）。既存workers・wiki/journal・hooksは用途を維持し、ターン実行とジョブ受付をここへ接続。必要な共通型だけ `nous/domain/agents/` に置く。
- `nous/infrastructure/pi/rpc_client.py`（新設、JSONL/子プロセスとmanager経由transport）、`nous/infrastructure/sqlite/`（既存repo/migrationsに制御台帳・状態メタを追加）、既存 `nous/infrastructure/wiki/` の `wikijs_client.py`（新設、v3 API接続だけ）。Pi拡張は既存 `pi/extensions/nous-events.ts` を維持、共有サービスのツールは同ディレクトリへ追加。
- `nous/services/sandbox_manager.py` を共有sandbox/非rootexec/RPC中継の境界にする。compose/Dockerfile、backup/migration scripts、tests、docsの配置を示す。初期agent定義は `config/agent-defaults/<id>/` のテンプレート（新設）、利用者の正本は下記data/configに1つだけ。
- 現行からの移動対応表: chat推論pipeline→Pi、session管理→Pi JSONL+観測DB、context injection/補助LLM/wiki workerは維持（第12章の依存表を参照）。旧chatルートはadapter化してS8で推論実装のみ撤去。

### 第16章: DB設計

- 正本/派生表: 各personaのmemory.sqlite（記憶/状態/関係値）、inventory.sqlite（所持品/装備）、Pi JSONL（会話）、私的wikiファイル（日記/自己情報）、PostgreSQL（共有ページ/作者/コメント）、共有 `data/runtime/orchestrator.sqlite`（新設、Inbox/job/lease/承認/予算）と共有kanbanの既存DB（仕事の状態、二重実装しない）、Qdrant（再構築可能な検索索引）。SQLiteを全ペルソナ1ファイルに統合しない。
- 既存表は実コードの名前/PK/用途を列挙（少なくともmemories・memory_strength/FTS・context_state・persona_info/user_info・emotion/body_state_history・entities/entity_relations/memory_entities/memory_links・memory_versions・session_events・chat_sessions・memory_blocks・curation_runs・items/equipment_slots/equipment_history）。context_note=persona_info、mental_state/physical_stateと数値体調=context_state。現状のrelationship_statusはユーザーとの1値で、agent間の関係と混ぜない。session_eventsのPK=id、chat_sessionsのPK=(persona,session_id)。memory_blocksはmigration定義。
- 新設control台帳の表（主キー/主要列/一意制約/索引を1表に）: `inbox_messages`（message_id PK、sender/recipient/correlation_id/idempotency_key/status/lease_until/attempts/available_at/body_json/attachment_refs、UNIQUE sender+idempotency_key、sender/recipient/管理者だけ閲覧可）；`jobs`（job_id PK、kind/owner_id/source_event_id/inbox_message_id/target_ref/status/lease_until/attempts/next_run_at/result_ref、UNIQUE kind+owner+source_event_id、新規source_event_id必須で手動はrequest_id・定時はagent+kind+対象日から固定キー）；`resource_leases`（resource_key PK、job_id/owner_id/generation/expires_at、行を再利用してgeneration単調増加、古いgenerationはgatewayで操作拒否）；`approvals`（approval_id PK、job_id/base_commit/diff_hash/status/reviewer/decided_at、承認対象のhashを固定）；`agent_usage`（PK agent_id+local_date、tokens/wakeups/reserved_tokens）；`wiki_sync_state`（page_id PK、source_hash/indexed_hash/deleted_at/last_synced_at、共有ページだけ）。agent定義のコピー表は作らずYAMLを正本にする。
- personaに追加: 第12.5.7で決めた `relationships`（PK owner_id+peer_id、trust/affinity CHECK0..100、status/evidence_episode/source_event_id/updated_at、本人から相手への向き）を使い、別名の関係テーブルは増やさない。`state_update_meta`（field PK、revision/updated_at/last_checked_at/source_session/source_turn/source_event_id/status、変更無しの確認も残す）、`applied_updates`（source_event_id+operation_key PK、applied_at、同じDBの更新と同じtransaction）を追加。抽出時に読んだrevisionと適用時のrevisionを照合し、手動更新後に到着した古い抽出を拒否する。stateメタとreceiptはmemory.sqliteとinventory.sqliteの該当する側に置き、別DBをまたぐ原子的transactionとは書かない。日記の実行/skip/deferはjobsと私的session_eventsに記録し、新しい日記DBは増やさない。
- 監査eventに `source_event_id UNIQUE` を追加する案と既存行backfillの扱い（既存はNULL許容、新規は必須）、source_session/turn/actorの保存。Qdrantは `memory_<id>`・`wiki_<id>`（既存）と `wiki_shared`（新設）、`tool_definitions`（既存共通）を分ける。Wiki.jsの内部テーブルはAPI所有としてSQL直書きしない。
- 状態遷移: Inbox pending→leased→acked（期限切れ再queue、上限failed）、jobs queued→running→succeeded/deferred/failed、approvals pending→approved/rejected/expired。SQLiteはWAL/foreign_keys/短いtransaction、跨DBと外部APIはjob+reconcileで復旧。ERまたは矢印表を添える。秘密と全文私的記憶をcontrol台帳/共有索引へ複製しない。

### 第17章: 永続データ/保有ディレクトリ/マウント

- パス記法を固定: ホスト `APP_ROOT=${DATA_ROOT}/data`、Nousコンテナ `/data`（NOUS_DATA_ROOT=/data）。別サービスの実体は運用ルート `SERVICE_ROOT` 配下とし実機S1で固定、既存 `/volume1/docker/qdrant` はまず維持。NASの未確認絶対パスを実測扱いにしない。
- 整理後のhostツリー: APP_ROOT/config/agents/<id>/{agent.yaml,persona.md}（新設、設定/人格の正本）、config/policy/（共通規律）、config/secrets/（管理側のみ）、runtime/orchestrator.sqlite（新設）、shared/workspace/{projects,worktrees,artifacts}（新設共有）、shared/kanban/（既存板の保存先集約）、sandbox-homes/<id>/（新設private home、DB/鍵無し）、persona/<id>/{config.json,db,pi/sessions,pi/generated/SYSTEM.md,wiki,media,uploads,_legacy}、cache/import/sudachi。Pi JSONLとSYSTEMは新設。
- agent.yaml/persona.md と旧 config.json.system_prompt は初回migrationで一本化。config.jsonにはモデルの選択・会話表示・補助機能・quiet_hours等既存runtime設定だけを残し、許可/核人格/秘密の正本にしない。現行のproviderキーは管理側secretsへ移し設定は参照にする（既存repository/API/workerの呼び先もS1/S5/S8で更新）。既定テンプレートは初回作成だけ、利用者の変更を上書きしない。
- ペルソナ単体の詳細ツリー: db/memory.sqlite+inventory.sqlite、pi/sessions/<session>.jsonl（正本）、pi/generated/SYSTEM.md（再生成可・model編集不可）、wiki/journal-YYYY-MM-DD.md・personaページと履歴（私的正本）、media/{avatar,images,tts_cache}（2D素材は後差し・素材なしはfallback）、uploads（元は私的、公開対象はartifactへ明示コピー）、config.json、_legacy（削除せず退避）。旧persona/workspaceは共有workspaceへコピー/比較し移行完了まで保管、共有に出せないものは管理側の_legacyへ退避し、秘密・DB・日記をsandbox-homeへ移さない。
- マウント表: Nous=APP_ROOTを読む管理側（Piは許可済みの拡張のみ）、manager=docker.sock+必要なworkspace/homeだけ（APP_ROOTまるごとは廃止）、shared sandbox=workspace→/workspaceとsandbox-homes→/home/agents、DB/config/wiki/PIセッション無し、browser=独立profilevolume（Nous data無い、資格情報gatewayから明示供給）、Wiki.js=専用設定/アップロードvolume、PG=専用PGDATA、Qdrant=現行専用storage、kanban gateway=共有boarddirだけ。共有APIは内部network、管理口・PG・Qdrantへsandbox/browserから到達不可のnetwork分割を記載する（現状全てnous-netのままでは不可）。mcp-hubは現状docker.sockありの特権サービスで、一般ツール用と管理用を分離しエージェントから管理ルートへ到達させない。
- 権限: private metadata/config/persona root=管理側0700/0600、sandbox-home=各UID0700、共有workspace=共通group02775+umask002。setgidは悪意ある相互隔離ではない。DBはNous経由のみ。ブラウザcontextには他personaのstorage_stateを引き継がない。
- 移行順: S1で現行パス/UID/版/秘密を実測、backup一覧固定→S3状態メタ→S5で新配置読込とRPC最小経路→S6でcontrol DB・workspace移行・network/権限→S7Wiki.js切替とprivate/shared分離→S8で旧実装削除。データ移行はジョブ停止/SQLite online backupまたは停止後snapshot、パス対応manifest・hash・件数比較、両方あれば自動上書き禁止。移行元と新設ファイルを同じmigration単位で戻せるようにし、S8までは旧正本を削除しない。
- ソースツリーは実在する `nous/api/http/routers/chat/{chat_stream,events,session_events}.py`、`routers/memory/{memory,search,wiki}.py`、`routers/persona/`、`nous/api/http/static/{features,core/sse.js}` を使う。架空の `routers/events.py`、`api/http/sse/`、repoルートの `static/` は既存と書かない。
- Wikiの順序は「durableな書込意図job→API→結果照合→索引」。結果不明の非冪等なコメントは自動再送せず、人間の照合待ちにする。ERの関係は実在列と一致させ、FKのない図は論理フローと明記する。
- `relationship_status` は `context_state` の値、`context_note` は `persona_info`。arousal=0は有効な平常値、floor=0は覚醒ゲート無効、未設定はNone。これらを混同しない。
- 旧 `persona/<id>/workspace` とwiki履歴・設定の退避、サービス別のPGDATA/アップロード/profileの実体をツリーと移行表へ追加する。共有workspaceへ移す前に秘密/私的データを除き、DBや秘密をsandbox-homeへも移さない。
- S5以前の終端保守は既存session_eventsをdurableジョブとして利用し、S6で共通制御台帳を追加する。S6の前に未実装jobsテーブルへ依存させない。
- 第10/13章にも第14〜17章の担当と成果物（S1配置/schema棚卸し、S5RPC/設定、S3state meta、S6control DB・shared配置、S7Wiki、S8撤去）を短く結ぶ。冒頭/目次代わりの参照表で4章へ案内する。カード161の完了は文書の完成であり実稼働は未着手と明記する。
