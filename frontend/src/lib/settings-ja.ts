/* 設定名の日本語対応表。
 *
 * 正本はサーバー側（`nous/config/runtime_config.py` の SETTINGS_META と
 * `nous/domain/config/chat_config.py` の Field description）。ただし API は英語の
 * description しか返さないので、表示名だけをここで持つ。**キーの集合はサーバーが正**で、
 * ここに無いキーは原キーで出す（新しい設定を足したときに画面から消えないため）。
 */

// カテゴリ（API の section 名）-> サブタブ内の見出し。
export const SECTION_LABELS: Record<string, string> = {
  server: "サーバー",
  mcp_security: "MCP セキュリティ",
  embedding: "埋め込み",
  reranker: "リランカー",
  qdrant: "Qdrant ベクトル DB",
  general: "一般",
  api_keys: "API キー",
  memory_enrichment: "補助 LLM",
  search: "記憶検索",
  wiki: "Wiki 生成",
  cors: "CORS 設定",
  plugin: "プラグイン",
  irodori: "音声合成",
  memory: "記憶",
  mcp_client: "MCP クライアント",
  workers: "バックグラウンド処理",
  appearance: "外観",
};

// ルート設定: "<category>.<key>" -> [表示名, 説明]
export const SETTING_JA: Record<string, [string, string]> = {
  // ── server
  // Server bind address
  "server.host": ["バインドアドレス", "サーバーが待ち受けるアドレス。"],
  // Server port
  "server.port": ["待ち受けポート", "サーバーが待ち受けるポート番号。"],
  // ── mcp_security
  // Allowed Host headers for /mcp (comma-separated, :* = any port). Restart to apply.
  "mcp_security.allowed_hosts": ["許可ホスト", "/mcp が受け付ける Host ヘッダー（カンマ区切り、host:* / *.example.com:* / 192.168.50.*:* / CIDR 192.168.50.0/24:*。変更は再起動で反映）。"],
  // Allowed Origin headers for /mcp (comma-separated). Restart to apply.
  "mcp_security.allowed_origins": ["許可オリジン", "/mcp が受け付ける Origin ヘッダー（カンマ区切り、scheme:// 前置。ホスト部は host:* / *.example.com:* / 192.168.50.*:* / CIDR 192.168.50.0/24:*、scheme は * も可。変更は再起動で反映）。"],
  // ── embedding
  // Embedding provider (stub only)
  "embedding.provider": ["埋め込みプロバイダ", "使う埋め込みの提供者。"],
  // Embedding model name
  "embedding.model": ["埋め込みモデル", "使う埋め込みモデルの名前。"],
  // Tokenizer name (paired with model)
  "embedding.tokenizer": ["トークナイザ", "埋め込みモデルと対になるトークナイザ名。"],
  // MRL truncated dimensions
  "embedding.dimensions": ["ベクトル次元数", "MRL で切り詰める埋め込み次元数。"],
  // Device (cpu/cuda)
  "embedding.device": ["実行デバイス", "埋め込みの推論に使うデバイス（cpu / cuda）。"],
  // Embedding batch size
  "embedding.batch_size": ["バッチサイズ", "埋め込みをまとめて計算する件数。"],
  // ── reranker
  // Reranker model name
  "reranker.model": ["リランカーモデル", "使うリランカーモデルの名前。"],
  // Enable reranker
  "reranker.enabled": ["リランカー有効", "リランカーを使うかどうか。"],
  // ── qdrant
  // Qdrant server URL
  "qdrant.url": ["Qdrant の接続先", "Qdrant サーバーの接続先URL。"],
  // Qdrant API key
  "qdrant.api_key": ["Qdrant API キー", "Qdrant に接続するときの API キー。"],
  // Collection name prefix
  "qdrant.collection_prefix": ["コレクション接頭辞", "コレクション名の前に付ける文字列。"],
  // ── general
  // Timezone
  "general.timezone": ["タイムゾーン", "日時計算に使うタイムゾーン。"],
  // Log level. Restart to apply.
  "general.log_level": ["ログレベル", "出力するログのレベル。変更は再起動で反映。"],
  // Persona data directory
  "general.persona_dir": ["ペルソナ格納先", "ペルソナのデータを置くディレクトリ。"],
  // HTTP Bearer credential (empty = dev pass-through, restart not required)
  "general.api_key": ["HTTP API キー", "空なら開発用の素通し。設定すると管理操作に Bearer 認証が要る（再起動不要）。"],
  // Display language (stub only)
  "general.language": ["表示言語", "画面の表示言語。"],
  // Hours of no interaction before a session is considered ended
  "general.session_silence_hours": ["セッション終了の無操作時間", "この時間やり取りが無ければセッションを終了とみなす（時間）。"],
  // Seconds to wait for user approval (sudo / agent confirmation)
  "general.approval_timeout_seconds": ["承認待ちの秒数", "ユーザー承認（sudo / エージェント確認）を待つ秒数。"],
  // ── api_keys
  // Anthropic API key
  "api_keys.anthropic_api_key": ["Anthropic API キー", "Anthropic に接続するときの API キー。"],
  // OpenAI API key
  "api_keys.openai_api_key": ["OpenAI API キー", "OpenAI に接続するときの API キー。"],
  // OpenRouter API key
  "api_keys.openrouter_api_key": ["OpenRouter API キー", "OpenRouter に接続するときの API キー。"],
  // Google API key
  "api_keys.google_api_key": ["Google API キー", "Google に接続するときの API キー。"],
  // opencode.go API key
  "api_keys.opencode_go_api_key": ["opencode.go API キー", "opencode.go に接続するときの API キー。"],
  // ── memory_enrichment
  // Enable auxiliary LLM (memory extraction / brain). Restart to apply.
  "memory_enrichment.enabled": ["補助 LLM 有効", "記憶抽出やブレイン用の補助 LLM を使うかどうか。変更は再起動で反映。"],
  // LLM provider. Restart to apply.
  "memory_enrichment.provider": ["プロバイダー", "補助 LLM のプロバイダー。変更は再起動で反映。"],
  // Model name. Restart to apply.
  "memory_enrichment.model": ["モデル", "補助 LLM のモデル名。変更は再起動で反映。"],
  // Provider base URL. Restart to apply.
  "memory_enrichment.base_url": ["接続先 URL", "補助 LLM の接続先URL。変更は再起動で反映。"],
  // Provider API key. Restart to apply.
  "memory_enrichment.api_key": ["API キー", "補助 LLM の API キー。変更は再起動で反映。"],
  // Request timeout for auxiliary LLM calls
  "memory_enrichment.timeout_seconds": ["タイムアウト秒数", "補助 LLM 呼び出しのリクエストタイムアウト（秒）。"],
  // Model name prefixes that accept image input (JSON list)
  "memory_enrichment.vision_models": ["画像対応モデル", "画像入力を受け付けるモデル名の接頭辞（JSON の一覧）。"],
  // Model name prefixes that never accept image input (JSON list)
  "memory_enrichment.non_vision_models": ["画像非対応モデル", "画像入力を受け付けないモデル名の接頭辞（JSON の一覧）。"],
  // max_tokens for memory extraction LLM (cost driver)
  "memory_enrichment.extraction_max_tokens": ["抽出の最大トークン", "記憶抽出 LLM の max_tokens。コストに直結する。"],
  // ── search
  // FTS OR-fallback bar per token kind (JSON, e.g. {"bigram": 2.0, "word": 2.0})
  "search.injection_max_bm25": ["FTS しきい値", "トークン種別ごとの FTS OR フォールバックの下限（JSON。例は bigram 2.0、word 2.0）。"],
  // Enable cross-encoder rerank stage (partial rerank can reorder, see notes)
  "search.rerank_enabled": ["リランカー有効", "クロスエンコーダーによるリランク段を使うかどうか。部分リランクで順序が変わることがある。"],
  // Exponential decay lambda for memory recency boost (0.5 = half-life 1 day)
  "search.recency_lambda": ["新しさの減衰率", "記憶の新しさ加点に使う指数減衰の係数（0.5 で半減期1日）。"],
  // ── wiki
  // Enable wiki worker
  "wiki.enabled": ["Wiki ワーカー有効", "Wiki ワーカーを動かすかどうか。"],
  // Wiki compilation cycle (seconds)
  "wiki.interval_seconds": ["コンパイル周期", "Wiki のコンパイル周期（秒）。"],
  // Autosave (stub only)
  "wiki.autosave": ["自動保存", "Wiki を自動で保存する。"],
  // Hour of day to run (-1 = interval only)
  "wiki.run_at_hour": ["実行する時刻", "1日のうちコンパイルを開始する時刻（-1 なら周期のみで実行）。"],
  // Timezone for run_at_hour
  "wiki.run_at_tz": ["実行時刻のタイムゾーン", "run_at_hour を解釈するタイムゾーン。"],
  // Topics compiled per cycle
  "wiki.topics_per_cycle": ["1周期のトピック数", "1回のコンパイルで扱うトピック数。"],
  // Enable journal (diary) generation
  "wiki.journal_enabled": ["ジャーナル有効", "ジャーナル（日記）の生成を有効にする。"],
  // Max sources per journal page
  "wiki.journal_max_sources": ["ジャーナルの素材数上限", "1ページに取り込む素材の最大件数。"],
  // Max session events per type for activity material
  "wiki.journal_activity_max_events": ["活動素材の件数上限", "素材にする活動イベントを種別ごとに何件まで使うか。"],
  // Max total chars for activity material
  "wiki.journal_activity_chars": ["活動素材の文字数上限", "活動素材として載せる合計文字数の上限。"],
  // Reflect journal events to persona state
  "wiki.journal_apply_state": ["ジャーナルを状態へ反映", "ジャーナルの出来事をペルソナの状態に反映する。"],
  // Include persona activities in journal
  "wiki.journal_include_activity": ["活動をジャーナルに含める", "ペルソナの活動をジャーナルに含める。"],
  // Generate tomorrow's task list in journal
  "wiki.journal_tomorrow_tasks": ["翌日のタスク生成", "ジャーナルに翌日のタスク一覧を生成する。"],
  // Max tomorrow tasks
  "wiki.journal_tomorrow_max": ["翌日タスクの上限", "生成する翌日タスクの最大件数。"],
  // Enable persona life simulation (non-chat living)
  "wiki.life_enabled": ["生活シミュレーション有効", "会話以外の生活をシミュレーションする。"],
  // Life events generated per day
  "wiki.life_events_per_day": ["1日の生活イベント数", "1日に生成する生活イベントの件数。"],
  // Request conflicts/questions in compilation prompt
  "wiki.conflict_check_enabled": ["矛盾の確認", "コンパイルのプロンプトで矛盾や疑問を尋ねる。"],
  // Max unresolved open questions
  "wiki.max_open_questions": ["未解決の問いの上限", "未解決の問いとして保持する最大件数。"],
  // Enable research during compilation
  "wiki.research_enabled": ["調査を有効化", "コンパイル中に調査を行なう。"],
  // Questions researched per cycle
  "wiki.max_research_per_cycle": ["1周期の調査数", "1周期で調査する問いの件数。"],
  // Max tool calls per research question
  "wiki.research_max_tool_calls": ["調査のツール呼び出し上限", "1つの問いあたりのツール呼び出しの最大回数。"],
  // Max memories pulled per topic
  "wiki.max_memories_per_topic": ["トピックの記憶数上限", "1つのトピックで引き出す記憶の最大件数。"],
  // Max sources per wiki page (split if exceeded)
  "wiki.max_sources_per_page": ["ページの素材数上限", "1ページで扱う素材の最大件数（超えたら分割）。"],
  // Days before a page is forced for revision
  "wiki.stale_days": ["改訂までの日数", "この日数を過ぎたページは強制的に改訂する。"],
  // Max page size in bytes
  "wiki.max_page_bytes": ["ページのサイズ上限", "1ページの最大サイズ（バイト）。"],
  // Min memories for a topic to be compiled
  "wiki.min_topic_memories": ["トピックの最小記憶数", "コンパイル対象にするのに必要な記憶の最小件数。"],
  // Wiki worker idle wait / retry (seconds)
  "wiki.worker_retry_seconds": ["ワーカーの待機秒数", "Wiki ワーカーが待つ／再試行するまでの秒数。"],
  // Wiki worker error retry (seconds)
  "wiki.worker_error_retry_seconds": ["エラー時の再試行秒数", "Wiki ワーカーがエラー後に再試行するまでの秒数。"],
  // Wiki compilation LLM provider
  "wiki.provider": ["プロバイダー", "Wiki コンパイル用 LLM のプロバイダー。"],
  // Wiki compilation LLM API key
  "wiki.api_key": ["API キー", "Wiki コンパイル用 LLM の API キー。"],
  // Wiki compilation LLM model
  "wiki.model": ["モデル", "Wiki コンパイル用 LLM のモデル名。"],
  // Wiki compilation LLM base URL
  "wiki.base_url": ["接続先 URL", "Wiki コンパイル用 LLM の接続先URL。"],
  // ── cors
  // Allowed CORS origins (comma-separated). Restart to apply.
  "cors.allowed_origins": ["許可オリジン", "CORS で許可する取得元（カンマ区切り）。変更は再起動で反映。"],
  // Allow credentials in CORS. Restart to apply.
  "cors.allow_credentials": ["資格情報を許可", "CORS で資格情報の送信を許可する。変更は再起動で反映。"],
  // Allowed HTTP methods (comma-separated). Restart to apply.
  "cors.allow_methods": ["許可メソッド", "許可する HTTP メソッド（カンマ区切り）。変更は再起動で反映。"],
  // Allowed headers (comma-separated). Restart to apply.
  "cors.allow_headers": ["許可ヘッダー", "許可するヘッダー（カンマ区切り）。変更は再起動で反映。"],
  // ── plugin
  // Enable plugin system. Restart to apply.
  "plugin.enabled": ["プラグイン有効", "プラグイン機構を使うかどうか。変更は再起動で反映。"],
  // Plugin API key (strong key required when enabled). Restart to apply.
  "plugin.api_key": ["プラグイン API キー", "プラグイン用の API キー（有効時は強いキーが要る）。変更は再起動で反映。"],
  // ── irodori
  // Irodori-TTS-Server base URL
  "irodori.url": ["Irodori の接続先", "Irodori-TTS-Server の接続先URL。"],
  // Default voice name
  "irodori.voice": ["既定ボイス", "既定で使う声の名前。"],
  // TTS model name
  "irodori.model": ["TTS モデル", "音声合成に使うモデル名。"],
  // Speech generation timeout (seconds)
  "irodori.timeout_seconds": ["生成タイムアウト", "音声生成のタイムアウト（秒）。"],
  // Retries for failed speech generation
  "irodori.retry_count": ["再試行回数", "音声生成に失敗したときの再試行回数。"],
  // Health check (GET /v1/models) timeout in seconds
  "irodori.health_timeout_seconds": ["疎通確認タイムアウト", "ヘルスチェック（GET /v1/models）のタイムアウト（秒）。"],
  // ── memory
  // Memory auto enrich (stub only)
  "memory.auto_enrich": ["自動整理", "記憶を自動で整える。"],
  // Semantic threshold for write-duplicate detection (unified 0.85)
  "memory.duplicate_threshold": ["重複判定のしきい値", "書き込み時の重複検知に使う意味的類似度のしきい値（統一 0.85）。"],
  // Min similarity for corroboration (evolution service)
  "memory.corroboration_min": ["裏付けの下限", "裏付け（進化サービス）とみなす最小類似度。"],
  // Min similarity for interference (evolution service)
  "memory.interference_min": ["干渉の下限", "干渉（進化サービス）とみなす類似度の下限。"],
  // Max similarity for interference (evolution service)
  "memory.interference_max": ["干渉の上限", "干渉（進化サービス）とみなす類似度の上限。"],
  // Confidence threshold for mot (self-thought) creation
  "memory.mot_confidence_threshold": ["自省生成のしきい値", "mot（自省）を作る信頼度のしきい値。"],
  // Top-k memories for mot generation
  "memory.mot_top_k": ["自省の参照件数", "mot 生成に使う記憶の上位件数。"],
  // Hourly corrosion rate for mot confidence
  "memory.mot_corrosion_per_hour": ["自省の腐食率", "mot の信頼度が1時間あたりに減る量。"],
  // Min effective confidence for mot to survive
  "memory.mot_min_effective_confidence": ["自省の残存下限", "mot が残るのに必要な実効信頼度の下限。"],
  // TTL of mot entries (hours)
  "memory.mot_ttl_hours": ["自省の保持時間", "mot の有効期限（時間）。"],
  // ── appearance
  // Appearance theme (stub only)
  "appearance.theme": ["テーマ", "画面の色。"],
  // ── mcp_client
  // MCP client request timeout (http / stdio)
  "mcp_client.request_timeout_seconds": ["リクエストタイムアウト", "MCP クライアントのリクエストタイムアウト（http / stdio、秒）。"],
  // ── workers
  // Proactive self-turn interval (seconds)
  "workers.proactive_interval_seconds": ["自発発言の間隔", "自発ターンを検討する間隔（秒）。"],
  // Persona life activity interval (seconds)
  "workers.activity_interval_seconds": ["活動の間隔", "ペルソナの生活活動の間隔（秒）。"],
  // Cue deadline monitoring interval (seconds)
  "workers.prospective_interval_seconds": ["予定監視の間隔", "cue の期限を監視する間隔（秒）。"],
  // Min wait after cue deadline before firing (seconds)
  "workers.prospective_min_wait_seconds": ["予定発火の最短待ち", "cue の期限を過ぎてから発火するまでの最短待ち（秒）。"],
};

// ペルソナ別チャット設定: key -> [表示名, 説明]
export const CHAT_JA: Record<string, [string, string]> = {
  // 使用するLLMプロバイダー（anthropic / openai / openrouter など）。
  "provider": ["プロバイダー", "使用する LLM プロバイダー（anthropic / openai / openrouter など）。"],
  // 使用するモデル名。空欄ならプロバイダーの既定モデルを使います。
  "model": ["モデル", "使用するモデル名。空欄ならプロバイダーの既定モデルを使う。"],
  // LLM APIの認証キー。
  "api_key": ["API キー", "LLM API の認証キー。"],
  // APIの接続先URL。カスタムエンドポイント利用時に設定します。
  "base_url": ["接続先 URL", "API の接続先URL。カスタムエンドポイントを使うときに設定する。"],
  // 応答の創造性（0〜2）。高いほど多様、低いほど安定します。
  "temperature": ["温度", "応答のばらつき。高いほど多様、低いほど安定（0〜2）。"],
  // 1回の応答で生成する最大トークン数。
  "max_tokens": ["最大トークン数", "1回の応答で生成する最大トークン数。"],
  // 1ターンで実行できるツール呼び出しの最大回数（並列分も1回ずつ数える）。
  "max_tool_calls": ["ツール呼び出しの上限", "1ターンで実行できるツール呼び出しの最大回数（並列分も1回ずつ数える）。"],
  // 1ターンでツール実行を繰り返す最大ラウンド数（無限ループ防止）。
  "max_tool_rounds": ["ツール実行のラウンド上限", "1ターンでツール実行を繰り返す最大ラウンド数（無限ループ防止）。"],
  // 1つのツール実行のタイムアウト秒数。超過したらエラー結果を返してターンは続行します。
  "tool_timeout_seconds": ["ツールのタイムアウト", "1つのツール実行のタイムアウト秒数。超過したらエラー結果を返してターンは続行する。"],
  // 会話から重要な記憶を自動抽出します。
  "auto_extract": ["記憶の自動抽出", "会話から重要な記憶を自動抽出する。"],
  // 記憶抽出に使うモデル。空欄ならメインのモデルを使います。
  "extract_model": ["抽出用モデル", "記憶抽出に使うモデル。空欄ならメインのモデルを使う。"],
  // 記憶抽出時の最大トークン数。
  "extract_max_tokens": ["抽出の最大トークン", "記憶抽出時の最大トークン数。"],
  // ツール実行結果を表示・保持する最大文字数。
  "tool_result_max_chars": ["ツール結果の文字数上限", "ツール実行結果を表示・保持する最大文字数。"],
  // 推論（thinking）を有効にします。
  "reasoning_enabled": ["推論を有効化", "推論（thinking）を有効にする。"],
  // 推論の深さ（low / medium / high / max）。
  "reasoning_effort": ["推論の深さ", "推論の深さ（low / medium / high / max）。"],
  // 入力 1M トークンの単価（USD）。0 なら金額を出さない。
  "price_input_per_1m": ["入力の単価", "入力 1M トークンの単価（USD）。0 なら金額を出さない。"],
  // 出力 1M トークンの単価（USD）。0 なら金額を出さない。
  "price_output_per_1m": ["出力の単価", "出力 1M トークンの単価（USD）。0 なら金額を出さない。"],
  // LLMに常に与えるシステムプロンプト。空欄でペルソナ既定を使います。
  "system_prompt": ["システムプロンプト", "LLM に常に与えるシステムプロンプト。空欄ならペルソナ既定を使う。"],
  // 応答の表示言語。
  "language": ["表示言語", "応答の表示言語。"],
  // 詳細ログを出力するデバッグモード。
  "debug_mode": ["デバッグモード", "詳細ログを出力するデバッグモード。"],
  // チャットメッセージにタイムスタンプを表示します。
  "show_message_timestamps": ["タイムスタンプ表示", "チャットメッセージにタイムスタンプを表示する。"],
  // セッション終了時に会話を要約して保存します。
  "session_summarize": ["セッションの要約", "セッション終了時に会話を要約して保存する。"],
  // 静寂補完を発動するユーザー不在時間（時間単位）。
  "fill_silence_hours": ["静寂補完のしきい値", "静寂補完を発動するユーザー不在時間（時間）。"],
  // 過去の会話エピソードも検索対象に含めます。
  "episode_search_enabled": ["エピソード検索", "過去の会話エピソードも検索対象に含める。"],
  // ユーザーの性格・好みのモデルを自動構築します。
  "mental_model_enabled": ["メンタルモデル", "ユーザーの性格・好みのモデルを自動構築する。"],
  // モデル更新に必要な最小サンプル数。
  "mental_model_min_samples": ["モデル更新の最小サンプル", "メンタルモデルの更新に必要な最小サンプル数。"],
  // 記憶検索で新しさを重視する重み。
  "retrieval_recency_weight": ["新しさの重み", "記憶検索で新しい記憶をどれだけ優先するか。"],
  // 記憶検索で重要度を重視する重み。
  "retrieval_importance_weight": ["重要度の重み", "記憶検索で重要度をどれだけ優先するか。"],
  // 記憶検索で関連性を重視する重み。
  "retrieval_relevance_weight": ["関連性の重み", "記憶検索で関連性をどれだけ優先するか。"],
  // 記憶検索で構造シグナル（topic/人物/時刻）を加算する重み（0で無効）。
  "retrieval_structural_weight": ["構造シグナルの重み", "記憶検索で構造シグナル（topic / 人物 / 時刻）を加算する重み（0で無効）。"],
  // 低 importance（0.35 未満）の断片記憶を減点する量（0で無効）。
  "retrieval_fragment_penalty": ["断片記憶の減点", "importance が低い（0.35 未満）断片記憶を減点する量（0で無効）。"],
  // mental_state:/physical_state: の一時状態記憶を想起候補から外す（現在値は別経路で注入する）。
  "retrieval_drop_state_markers": ["一時状態を想起から除外", "mental_state: / physical_state: の一時状態記憶を想起候補から外す（現在値は別経路で注入する）。"],
  // 記憶検索で graph 信号（entity/PPR）を加算する重み（0で無効）。
  "retrieval_graph_boost_weight": ["グラフ信号の重み", "記憶検索で graph 信号（entity / PPR）を加算する重み（0で無効）。"],
  // リフレクション記憶を通常想起で降格する係数（1.0で無効）。
  "reflection_retrieval_penalty": ["リフレクションの降格係数", "リフレクション記憶を通常想起で降格する係数（1.0で無効）。"],
  // リフレクションを無条件注入する最低類似度。
  "reflection_injection_min_similarity": ["リフレクション注入の最低類似度", "リフレクションを無条件に注入する最低類似度。"],
  // 注入候補を選ぶ相対マージン。
  "reflection_injection_margin": ["注入候補の相対マージン", "注入候補を選ぶときの相対マージン。"],
  // 一定時間話していない時、自分から発言・行動します。
  "autonomy_enabled": ["自律行動", "一定時間話していないとき、自分から発言・行動する。"],
  // 自発活動を止める時間帯（HH:MM-HH:MM、日跨ぎ可）。空文字で無効
  "autonomy_quiet_hours": ["自発を止める時間帯", "自発活動を止める時間帯（HH:MM-HH:MM、日跨ぎ可）。空文字で無効。"],
  // 
  "autonomy_fatigue_limit": ["疲労の上限", "自発活動を止める疲労の上限値。"],
  // 
  "autonomy_pain_limit": ["痛みの上限", "自発活動を止める痛みの上限値。"],
  // この値以下の覚醒で自発を止める（0.0 で無効）。
  "autonomy_arousal_floor": ["覚醒の下限", "この値以下の覚醒で自発を止める（0.0 で無効）。"],
  // 自発発言までに必要な無会話の分数。
  "proactive_idle_minutes": ["自発発言までの無会話", "自発発言までに必要な無会話の分数。"],
  // 自発発言を検討する間隔（分）。
  "proactive_interval_minutes": ["自発発言の検討間隔", "自発発言を検討する間隔（分）。"],
  // 連続した自発発言を空ける最小間隔（分）。
  "proactive_cooldown_minutes": ["自発発言の間隔下限", "連続した自発発言を空ける最小間隔（分）。"],
  // 自発発言のプロンプトに足す追加指示（空欄で無し）。
  "proactive_prompt": ["自発発言の追加指示", "自発発言のプロンプトに足す追加指示（空欄で無し）。"],
  // 自発活動までに必要な無会話の分数。
  "activity_idle_minutes": ["自発活動までの無会話", "自発活動までに必要な無会話の分数。"],
  // 1 日に自発活動する回数の上限。
  "activity_daily_limit": ["1日の活動回数上限", "1日に自発活動する回数の上限。"],
  // 自発活動のプロンプトに足す追加指示（空欄で無し）。
  "activity_prompt": ["自発活動の追加指示", "自発活動のプロンプトに足す追加指示（空欄で無し）。"],
  // 音声合成（TTS）を有効にします。
  "voice_enabled": ["音声合成を有効化", "音声合成（TTS）を有効にする。"],
  // AIの応答を自動で読み上げます。
  "voice_auto_play": ["自動読み上げ", "AI の応答を自動で読み上げる。"],
  // AIの感情を声に反映します。
  "voice_emotion_link": ["感情を声に反映", "AI の感情を声に反映する。"],
  // 使用する声質（話者名）。
  "voice_model": ["声質", "使用する声質（話者名）。chibi では herta（既定）/ yamato / mio。"],
  // TTSサーバーのURL。
  "voice_url": ["TTS サーバー URL", "外部 TTS サーバー（irodori）の接続先URL。"],
  // 音声合成エンジン（chibi / irodori）。
  "voice_engine": ["音声合成エンジン", "chibi = ブラウザ内蔵の音声合成（既定・サーバー不要） / irodori = 外部 TTS サーバー。"],
  // 読み上げの音量（0〜1）。
  "voice_volume": ["音量", "読み上げの音量（0〜1）。"],
  // 読み上げの速度（0.25〜4.0）。
  "voice_speed": ["読み上げ速度", "読み上げの速度（0.25〜4.0）。"],
  // 送信中の応答を文単位で逐次読み上げます。
  "voice_streaming": ["逐次読み上げ", "送信中の応答を文単位で逐次読み上げる。"],
  // 音声生成の推論ステップ数。高いほど高品質・低速。
  "irodori_num_steps": ["推論ステップ数", "音声生成の推論ステップ数。高いほど高品質で低速。"],
  // テキストへの忠実度（CFGスケール）。
  "irodori_cfg_scale_text": ["テキスト忠実度", "テキストへの忠実度（CFG スケール）。"],
  // 話者への忠実度（CFGスケール）。
  "irodori_cfg_scale_speaker": ["話者忠実度", "話者への忠実度（CFG スケール）。"],
  // 感情キャプションへの忠実度（CFGスケール）。
  "irodori_cfg_scale_caption": ["感情忠実度", "感情キャプションへの忠実度（CFG スケール）。"],
  // 音声を分割する最小文字数。
  "irodori_chunk_min_chars": ["分割の最小文字数", "音声を分割する最小文字数。"],
  // 音声生成の乱数シード。0でランダム。
  "irodori_seed": ["乱数シード", "音声生成の乱数シード。0 でランダム。"],
  // 感情キャプション生成にLLMを使います。
  "irodori_caption_llm_enabled": ["感情キャプションに LLM", "感情キャプション生成に LLM を使う。"],
  // 感情キャプション生成に使うモデル。空欄でメインのモデル。
  "irodori_caption_llm_model": ["キャプション用モデル", "感情キャプション生成に使うモデル。空欄でメインのモデル。"],
  // 感情の声への反映方法（off / anchor / llm）。
  "voice_emotion_mode": ["感情の反映方法", "感情の声への反映方法（off / anchor / llm）。"],
  // 検索結果を LLM で判定し、しきい値未満の候補を除きます。
  "brain_decision_enabled": ["判定ゲート", "検索結果を LLM で判定し、しきい値未満の候補を除く。"],
  // 判定に使うモデル。空欄で会話用モデルを使います。
  "brain_decision_model": ["判定用モデル", "判定に使うモデル。空欄で会話用モデルを使う。"],
  // 判定の採択しきい値（0〜1）。
  "brain_decision_threshold": ["判定の採択しきい値", "判定の採択しきい値（0〜1）。"],
  // multi-hop 検索の最大ホップ数（1〜5）。
  "brain_decision_max_hops": ["multi-hop の最大ホップ", "multi-hop 検索の最大ホップ数（1〜5）。"],
  // 判定ゲート通過後の並べ替えに時間減衰を掛けます。0 より大きければ値に依らず全て同じ強さ（=有効）で、0 で無効。採否は変えません（表示される倍率は floor 適用後の実効値）。判定ゲートと Judge が有効な場合のみ作用します。
  "brain_decision_time_weight": ["時間減衰の重み", "判定ゲート通過後の並べ替えに時間減衰を掛ける。0 より大きければ値に依らず同じ強さ（有効）、0 で無効。採否は変えない（表示される倍率は floor 適用後の実効値）。判定ゲートと Judge が有効なときだけ作用する。"],
  // 記憶リンクを分離する類似度しきい値。
  "brain_link_separation_threshold": ["リンク分離のしきい値", "記憶リンクを分離する類似度のしきい値。"],
  // 記憶グラフのシナプス発火を可視化します。
  "brain_graph_flash_enabled": ["シナプス発火の可視化", "記憶グラフのシナプス発火を可視化する。"],
  // 脳シミュレーション専用のLLMを使います。
  "brain_llm_dedicated": ["脳専用 LLM", "脳シミュレーション専用の LLM を使う。"],
  // 脳専用LLMのプロバイダー。
  "brain_llm_provider": ["脳専用のプロバイダー", "脳専用 LLM のプロバイダー。"],
  // 脳専用LLMのモデル名。
  "brain_llm_model": ["脳専用のモデル", "脳専用 LLM のモデル名。"],
  // 脳専用LLMの接続先URL。
  "brain_llm_base_url": ["脳専用の接続先 URL", "脳専用 LLM の接続先URL。"],
  // 脳専用LLMのAPIキー。
  "brain_llm_api_key": ["脳専用の API キー", "脳専用 LLM の API キー。"],
  // アイテム抽出専用のLLMを使います。
  "item_llm_dedicated": ["アイテム専用 LLM", "アイテム抽出専用の LLM を使う。"],
  // アイテム抽出専用LLMのプロバイダー。
  "item_llm_provider": ["アイテム専用のプロバイダー", "アイテム抽出専用 LLM のプロバイダー。"],
  // アイテム抽出専用LLMのモデル名。
  "item_llm_model": ["アイテム専用のモデル", "アイテム抽出専用 LLM のモデル名。"],
  // アイテム抽出専用LLMの接続先URL。
  "item_llm_base_url": ["アイテム専用の接続先 URL", "アイテム抽出専用 LLM の接続先URL。"],
  // アイテム抽出専用LLMのAPIキー。
  "item_llm_api_key": ["アイテム専用の API キー", "アイテム抽出専用 LLM の API キー。"],
  // 脳側呼び出しの推論。None で解決済みLLM設定に従う（専用OFFなら会話用）。True で brain_reasoning_effort を強制使用、False で推論なし。
  "brain_reasoning_enabled": ["脳側の推論", "脳側呼び出しの推論。未設定なら解決済みの LLM 設定に従う（専用 OFF なら会話用）。True で brain_reasoning_effort を強制し、False で推論なし。"],
  // brain_reasoning_enabled=True 時に使用。脳シミュレーションの推論の深さ。
  "brain_reasoning_effort": ["脳側の推論の深さ", "brain_reasoning_enabled が True のときに使う、脳シミュレーションの推論の深さ。"],
  // 脇側呼び出しの最大トークン数。0 で解決済み LLM 設定に従う（専用 OFF なら会話用の値、ON なら脳側既定）。明示値（256〜32768）は全モードで上書き。
  "brain_max_tokens": ["脳側の最大トークン", "脳側呼び出しの最大トークン数。0 で解決済みの LLM 設定に従う（専用 OFF なら会話用、ON なら脳側既定）。256〜32768 の明示値は全モードで上書きする。"],
  // 保存する最大メッセージ数。
  "max_stored_messages": ["保存メッセージ数", "保存する最大メッセージ数。"],
  // コンテキストの最大トークン数。空欄でモデルから自動判定。
  "context_max_tokens": ["コンテキストの最大トークン", "コンテキストの最大トークン数。空欄でモデルから自動判定する。"],
  // コンテキスト圧縮を開始する使用率（0.5〜1.0）。
  "context_compression_threshold": ["圧縮の開始しきい値", "コンテキスト圧縮を開始する使用率（0.5〜1.0）。"],
  // 圧縮の強さ（auto / light / normal / aggressive）。
  "context_compression_mode": ["圧縮の強さ", "圧縮の強さ（auto / light / normal / aggressive）。"],
  // システムプロンプトも圧縮対象に含めます。
  "context_compress_system_prompt": ["システムプロンプトを圧縮", "システムプロンプトも圧縮対象に含める。"],
  // 会話履歴を圧縮対象に含めます。
  "context_compress_history": ["会話履歴を圧縮", "会話履歴を圧縮対象に含める。"],
  // システムプロンプトに含める関連記憶の件数。0で全件検索。
  "memory_preload_count": ["事前読み込みの記憶数", "システムプロンプトに含める関連記憶の件数。0 で全件検索。"],
  // 毎ターン注入する最近の記憶の件数。0で無効。
  "memory_digest_count": ["毎ターンの記憶数", "毎ターン注入する最近の記憶の件数。0 で無効。"],
  // 圧縮の要約にLLMを使います。
  "context_use_llm_summary": ["要約に LLM を使う", "圧縮の要約に LLM を使う。"],
  // 要約プロンプトに載せる1メッセージの最大文字数。
  "summarize_message_max_chars": ["要約に載せる文字数上限", "要約プロンプトに載せる1メッセージの最大文字数。"],
  // LLMに依頼する要約の目標文字数。
  "summarize_target_chars": ["要約の目標文字数", "LLM に依頼する要約の目標文字数。"],
  // 接続するMCPサーバーの定義。
  "mcp_servers": ["MCP サーバー定義", "接続する MCP サーバーの定義。"],
  // 有効にするスキルの一覧。
  "enabled_skills": ["有効なスキル", "有効にするスキルの一覧。"],
  // 無効にするツールの一覧。
  "disabled_tools": ["無効なツール", "無効にするツールの一覧。"],
  // 複数のツールを並列実行します。
  "enable_parallel_tools": ["ツールの並列実行", "複数のツールを並列実行する。"],
  // ターンごとに必要なツールを動的に選択します。
  "dynamic_tool_selection": ["ツールの動的選択", "ターンごとに必要なツールを動的に選択する。"],
  // AIが記憶を操作するツールを使えるようにします。
  "enable_memory_tools": ["記憶ツール", "AI が記憶を操作するツールを使えるようにする。"],
  // スケジュール実行の連続失敗で諦める回数。
  "schedule_fail_limit": ["スケジュール失敗の上限", "スケジュール実行の連続失敗で諦める回数。"],
  // シェル/ファイル操作ツールが触れる唯一のルート（絶対パス）。空で無効。
  "workspace_root": ["ワークスペースのルート", "シェル / ファイル操作ツールが触れる唯一のルート（絶対パス）。空で無効。"],
  // bash の既定タイムアウト（秒、上限600）。
  "shell_timeout_seconds": ["シェルのタイムアウト", "bash の既定タイムアウト（秒、上限600）。"],
  // シェル/書き込みの承認モード（ask / allowlist / auto）。Phase2 で有効化。
  "shell_approval_mode": ["承認モード", "シェル / 書き込みの承認モード（ask / allowlist / auto）。Phase2 で有効化。"],
  // allowlist モードで無承認に通すコマンド名（先頭トークン）。
  "shell_allowed_commands": ["無承認のコマンド", "allowlist モードで無承認に通すコマンド名（先頭トークン）。"],
  // bash などのワークスペースツールを sandbox コンテナ内で実行します。
  "sandbox_enabled": ["サンドボックス", "bash などのワークスペースツールをサンドボックスコンテナ内で実行する。"],
  // sandbox-manager の URL（例 http://sandbox-manager:8080）。
  "sandbox_manager_url": ["サンドボックス管理 URL", "sandbox-manager の URL（例 http://sandbox-manager:8080）。"],
  // sandbox-manager の共有トークン。X-Sandbox-Token で送る。
  "sandbox_manager_token": ["サンドボックスのトークン", "sandbox-manager の共有トークン。X-Sandbox-Token で送る。"],
  // sandbox コンテナのイメージ。空なら manager の既定。
  "sandbox_image": ["サンドボックスのイメージ", "サンドボックスコンテナのイメージ。空なら manager の既定。"],
  // sandbox コンテナのネットワーク。空なら manager の既定。
  "sandbox_network": ["サンドボックスのネットワーク", "サンドボックスコンテナのネットワーク。空なら manager の既定。"],
  // sandbox コンテナのメモリ上限。空なら manager の既定。
  "sandbox_memory": ["サンドボックスのメモリ上限", "サンドボックスコンテナのメモリ上限。空なら manager の既定。"],
  // sandbox を停止するアイドル時間（分）。0 で manager の既定。
  "sandbox_idle_minutes": ["サンドボックスの停止時間", "サンドボックスを停止するアイドル時間（分）。0 で manager の既定。"],
  // 画像生成機能を有効にします。
  "image_gen_enabled": ["画像生成を有効化", "画像生成機能を有効にする。"],
  // 画像生成に使うプロバイダー。
  "image_gen_provider": ["画像生成のプロバイダー", "画像生成に使うプロバイダー。"],
  // ComfyUIサーバーのURL。
  "image_gen_comfyui_url": ["ComfyUI の URL", "ComfyUI サーバーの接続先URL。"],
  // 生成画像の幅（px）。
  "image_gen_comfyui_width": ["生成画像の幅", "生成画像の幅（px）。"],
  // 生成画像の高さ（px）。
  "image_gen_comfyui_height": ["生成画像の高さ", "生成画像の高さ（px）。"],
  // 画像生成のタイムアウト（秒）。
  "image_gen_comfyui_timeout_seconds": ["画像生成タイムアウト", "画像生成のタイムアウト（秒）。"],
  // 使用するワークフローテンプレートのパス。
  "image_gen_comfyui_workflow_template": ["ワークフローのテンプレート", "使用するワークフローテンプレートのパス。"],
  // ワークフローの取得元（local / comfyui）。
  "image_gen_comfyui_workflow_source": ["ワークフローの取得元", "ワークフローの取得元（local / comfyui）。"],
  // ComfyUI側のワークフロー名。
  "image_gen_comfyui_workflow_name": ["ワークフロー名", "ComfyUI 側のワークフロー名。"],
  // 生成画像の最大幅（px）。
  "image_gen_max_width": ["最大幅", "生成画像の最大幅（px）。"],
  // 生成画像の最大高さ（px）。
  "image_gen_max_height": ["最大高さ", "生成画像の最大高さ（px）。"],
  // プリセット解像度（名前→WxH）の一覧。
  "image_gen_presets": ["解像度プリセット", "プリセット解像度（名前→WxH）の一覧。"],
  // 既定で使う解像度プリセット。
  "image_gen_default_preset": ["既定の解像度", "既定で使う解像度プリセット。"],
  // 自画像生成に使う固定プロンプト。
  "image_gen_self_portrait_prompt": ["自画像のプロンプト", "自画像生成に使う固定プロンプト。"],
  // 生成から除外したい内容（ネガティブプロンプト）。
  "image_gen_negative_prompt": ["ネガティブプロンプト", "生成から除外したい内容（ネガティブプロンプト）。"],
  // 全身構図のプロンプト接頭辞。
  "image_gen_full_body_prefix": ["全身の接頭辞", "全身構図のプロンプト接頭辞。"],
  // 上半身構図のプロンプト接頭辞。
  "image_gen_portrait_prefix": ["上半身の接頭辞", "上半身構図のプロンプト接頭辞。"],
  // 自撮り構図のプロンプト接頭辞。
  "image_gen_selfie_prefix": ["自撮りの接頭辞", "自撮り構図のプロンプト接頭辞。"],
  // 情景構図のプロンプト接頭辞。
  "image_gen_scene_prefix": ["情景の接頭辞", "情景構図のプロンプト接頭辞。"],
  // 画像をテキストで説明するキャプション機能を有効にします。
  "image_caption_enabled": ["キャプションを有効化", "画像をテキストで説明するキャプション機能を有効にする。"],
  // キャプション生成に使うプロバイダー。
  "image_caption_provider": ["キャプションのプロバイダー", "キャプション生成に使うプロバイダー。"],
  // キャプション生成に使うモデル。
  "image_caption_model": ["キャプションのモデル", "キャプション生成に使うモデル。"],
  // キャプション生成のAPIキー。
  "image_caption_api_key": ["キャプションの API キー", "キャプション生成の API キー。"],
  // キャプション生成の接続先URL。
  "image_caption_base_url": ["キャプションの接続先 URL", "キャプション生成の接続先URL。"],
  // 感情価が半分に減衰するまでの時間。空欄でカテゴリ既定。
  "emotion_decay_half_life_hours": ["感情の半減期", "感情価が半分に減衰するまでの時間（時間）。空欄でカテゴリ既定。"],
  // 感情価を減衰とみなす下限しきい値。
  "emotion_decay_threshold": ["減衰の下限しきい値", "感情価を減衰とみなす下限しきい値。"],
  // 感情を中立とみなすしきい値。
  "emotion_neutral_threshold": ["中立のしきい値", "感情を中立とみなすしきい値。"],
  // 
  "persona": ["ペルソナ", "この設定が属するペルソナ名。"],
  // 
  "updated_at": ["更新日時", "この設定を最後に更新した日時。"],
  // このエージェントの立ち位置（例: 観測者）。正本は agent.yaml。
  "role": ["立ち位置", "このエージェントの立ち位置（例 観測者）。正本は agent.yaml。"],
  // 感情 if-then の下側境界。これ未満が弱い。
  "emotion_hint_low": ["感情ヒントの下側境界", "感情 if-then の下側境界。これ未満が弱い。"],
  // 感情 if-then の上側境界。超えると強い。
  "emotion_hint_high": ["感情ヒントの上側境界", "感情 if-then の上側境界。超えると強い。"],
  // 感情ラベル→[弱い,中,強い] の文言上書き。空なら既定表。
  "emotion_hint_texts": ["感情ヒントの文言", "感情ラベル→[弱い, 中, 強い] の文言上書き。空なら既定表。"],
  // 想起結果を注入する最低スコア。これ未満の記憶は文脈に入れない。
  "memory_min_score": ["想起の最低スコア", "想起結果を注入する最低スコア。これ未満の記憶は文脈に入れない。"],
  // 最高スコアに対する相対下限（0 で無効）。
  "memory_relative_min_score": ["想起の相対下限", "最上位スコアに対する相対的な最低割合（0 で無効）。"],
  // 長文記憶を注入する際の引用窓文字数（0 で全文）。
  "injection_excerpt_chars": ["引用抜粋の文字数", "長文記憶を注入する際の引用窓の文字数（0 で切り詰め無し）。"],
  // 添付ファイル1伴の上限バイト（10MB=10485760）。
  "max_attachment_bytes": ["添付のサイズ上限", "添付ファイル1件あたりの上限バイト（10MB = 10485760）。"],
};

/** 選択式の設定。key は素のキー（チャット設定）か "section.key"（ルート設定）。 */
export const SETTING_CHOICES: Record<string, [string, string][]> = {
  voice_engine: [
    ["chibi", "内蔵音声合成（ブラウザ内）"],
    ["irodori", "外部 TTS サーバー（Irodori）"],
  ],
};

/** 設定の表示名。未登録キーは原キーを返すので、対応漏れは画面にそのまま出る。 */
export function settingLabel(category: string, key: string): string {
  return SETTING_JA[`${category}.${key}`]?.[0] || key;
}

export function settingDesc(category: string, key: string): string {
  return SETTING_JA[`${category}.${key}`]?.[1] || "";
}

export function chatLabel(key: string): string {
  return CHAT_JA[key]?.[0] || key;
}

export function chatDesc(key: string): string {
  return CHAT_JA[key]?.[1] || "";
}

export function sectionLabel(category: string): string {
  return SECTION_LABELS[category] || category;
}

/** 保存元の日本語名。API は default / file / env / override を返す。 */
export const SOURCE_LABELS: Record<string, string> = {
  default: "既定",
  file: "設定ファイル",
  env: "環境変数",
  override: "画面で上書き",
  // 実サーバーは返さないが、検証用スタブが source: "masked" を使う。
  masked: "秘匿",
};
