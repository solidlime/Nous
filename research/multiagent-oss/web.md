# マルチエージェント構築計画書 追加要件の設計調査(実行基盤: Pi WebUI + Nous + DS920+)

- 調査日: 2026-11-29 / 担当: Web・公式ドキュメント・arXiv本文
- 確度表記: confirmed=一次情報を直接確認 / スニペット=URL付き検索要約ベース(数字・日付に誤差の可能性) / URL未取得(要約ベース) / ⚠️未確認=調査したが取得失敗

## 結論

1. 共有実行基盤は「1サンドボックス1コンテナ+エージェント=Linuxユーザー分離+setgid共有グループディレクトリ」が主要ベンダー(Vercel Sandbox)の公認パターン。Docker Sandboxes はさらに強く(microVM+クローンモード)。現行の「1ペルソナ1コンテナ」から「コンテナ共有+ユーザー分離」へ寄せるのが最小変更。
2. Wikiの更新者記録・コメントは MediaWiki API(revision属性・botフラグ・edit summary・baserevid競合検出)か gitバックエンド(Letta MemFS)で標準的に実現できる。自作NousのSQLiteでも revision テーブル+著者列で同型に再現可能。
3. 自律日記は Generative Agents の journal/reflection、Letta の Dreaming(ステップ数/圧縮をトリガにバックグラウンド記憶再構成)、AgentSociety の感情→欲求→認知3層が先行研究。「書く/書かない」の直接の先行研究は見つからず(⚠️未確認)、重要度判定+内部状態を入力にエージェント自身が判定する形が近い。
4. メモリ更新サボり対策は4系統: フック(Claude Code hooks, memman)、強制リマインド(Proactive Memory Agent)、自動抽出(Mem0)、自己編集+非同期再構成(MemGPT/A-Mem/Letta)。Nousの自動編纂は自動抽出系に相当、フック型とsleep-time型の追加が最も整合。
5. DS920+ は J4125 4コア2.0GHz(バースト2.7GHz)/4GB onboard+1スロットで最大8GB。Container Manager は DSM 公式アプリ。8GBでのマルチエージェント常駐は厳しく、記憶基盤とブラウザの共有化が必須という制約が公式仕様で裏付けられた。

## カバレッジ表

| チャネル | 実施 | ヒット件数 | 備考 |
|---|---|---|---|
| web_search(Exa等) | 実施 | 9クエリ実行/6成功 | Exa MCP レート制限(429)で3クエリ失敗 |
| fetch_content(本文取得) | 実施 | 17URL取得 | 公式ドキュメント・arXiv・Synology公式 |
| arXiv 本文 | 実施 | 10本(うち7本本文/要旨直接取得) | 残3本はURL付き要約ベース |
| ddgs search_text/search_news | 未実施 | - | この環境に ddgs ツールが存在しないため(検索0件ではなく未実施) |
| News チャネル | 未実施 | - | 設計調査で news 性が低く省略 |
| Synology KB/Container Manager 詳細仕様 | 一部失敗 | - | JSレンダリングで本文取得不可 ⚠️未確認 |

---

## 1. 候補・設計パターン

| 名称 | URL | 種別 | 日付 | 確度 |
|---|---|---|---|---|
| Vercel Sandbox: 各エージェント=Linuxユーザー、プライベートhome+グループ共有 /shared/<group>(setgid) | https://vercel.com/docs/sandbox/concepts/multi-agent | 公式ドキュメント | 2026-08-19(ページ表記) | confirmed(本文取得) |
| Docker Sandboxes: microVM 5層分離。マウントレス/直接マウント/クローンモード | https://docs.docker.com/ai/sandboxes/security/isolation/ | 公式ドキュメント | 取得2026-11-29 | confirmed(本文取得) |
| PraisonAI Shared Sandbox: run_on= で全エージェントが1つのリモートサンドボックス /workspace を共有 | https://praison.ai/docs/features/shared-sandbox | OSSドキュメント | 取得2026-11-29 | confirmed(URL付きスニペット) |
| OpenAI Agents SDK サンドボックスガイド: 非信頼コマンドは DockerSandboxClient 等の外部分離 | https://openai.github.io/openai-agents-python/sandbox/guide/ | 公式ドキュメント | 取得2026-11-29 | confirmed(URL付きスニペット) |
| Docker Sandboxes 設計思想: 「LLMにセキュリティ境界を決めさせるのはセキュリティモデルではない。境界はインフラで」 | https://www.docker.com/blog/why-microvms-the-architecture-behind-docker-sandboxes/ | 公式ブログ | 2026-04-16 | confirmed(URL付きスニペット) |
| Playwright MCP プロファイル: persistent(同時1ブラウザのみロック)/isolated(--storage-stateで状態注入) | https://playwright.dev/mcp/configuration/user-profile | 公式ドキュメント | 取得2026-11-29 | confirmed(本文取得) |
| MediaWiki API:Edit: revision属性・edit summary・botフラグ・baserevid競合検出 | https://www.mediawiki.org/wiki/API:Edit | 公式ドキュメント | 取得2026-11-29 | confirmed(本文取得) |
| Claude Code Agent Teams(実験的): 共有タスクリスト+エージェント間メッセージ+共有ファイルシステム | https://code.claude.com/docs/en/agent-teams | 公式ドキュメント | 取得2026-11-29 | confirmed(本文取得) |
| Letta Memory & dreaming: バックグラウンドサブエージェント(Dreaming)が会話を再検討し記憶更新。トリガは完了ステップ数 or コンテキスト圧縮。review-before-apply モードあり | https://docs.letta.com/guides/agents/sleep-time-agents | 公式ドキュメント | 取得2026-11-29 | confirmed(本文取得) |
| Letta Sleep-time Compute | https://www.letta.com/blog/sleep-time-compute/ | 公式ブログ | 2025-04-21 | confirmed(URL付きスニペット) |
| Letta Subagents: recall/init/reflection が組込みサブエージェント | https://docs.letta.com/configuration/subagents/index.md | 公式ドキュメント | 取得2026-11-29 | confirmed(URL付きスニペット) |
| Generative Agents: memory stream+reflection(重要度・最新性・関連性)+planning | https://arxiv.org/abs/2304.03442 (HTML: https://arxiv.org/html/2304.03442v2) | 論文(UIST'23) | v1 2023-04-07/v2 2023-08-06 | confirmed(本文取得) |
| MemGPT: 階層メモリ・self-editing memory・interrupt による制御フロー | https://arxiv.org/abs/2310.08560 (HTML: https://arxiv.org/html/2310.08560v2) | 論文 | v1 2023-10-12/v2 2024-02-12 | confirmed(本文取得) |
| Mem0: 会話から動的抽出・統合・検索。Graph変種。LOCOMOで26%相対改善、p95レイテンシ91%削減 | https://arxiv.org/abs/2504.19413 | 論文 | 2025-04-28 | confirmed(要旨取得) |
| A-MEM: Zettelkasten型。新規メモリ追加時に履歴へリンク+既存記憶の文脈表現を更新(memory evolution) | https://arxiv.org/abs/2502.12110 | 論文(NeurIPS 2025) | v1 2025-02-17/v11 2025-10-08 | confirmed(要旨取得) |
| Concordia: Game Master 方式。コンポーネントシステムがLLM呼び出しと連想メモリ検索を媒介 | https://arxiv.org/abs/2312.03664 / https://github.com/google-deepmind/concordia | 論文+リポジトリ | v1 2023-12-06 | confirmed(要旨取得) |
| Concordia Island: 100+エージェント、サイコメトリ調査(ESM/BFI-2/SWLS/GHQ-12/MEMS)+daily journal reflections | https://raw.githubusercontent.com/google-deepmind/concordia/main/examples/concordia_island/README.md | リポジトリ | 取得2026-11-29 | confirmed(本文取得) |
| OASIS: 環境サーバがユーザー記述と relationships を保持。following/commenting でソーシャルネットワークを動的更新。最大100万エージェント | https://arxiv.org/abs/2411.11581 (HTML: https://arxiv.org/html/2411.11581v5) | 論文 | v1 2024-11-18 | confirmed(本文取得) |
| AgentSociety: 関係3種(家族/友人/同僚)+強度0-100。強度で通信頻度・口調が変化。感情→欲求→認知3層 | https://arxiv.org/abs/2502.08691 (HTML: https://arxiv.org/html/2502.08691v2) | 論文 | v1 2025-02-12/v2 2026-04-10 | confirmed(本文取得) |
| Proactive Memory Agent: 記憶バンクが「意思決定を変える情報か」を4条件で判定し transient memory context として介入 | https://arxiv.org/html/2607.08716 | 論文(Meta AI) | 2026-07-09 | confirmed(URL付きスニペット) |
| Agent-Controlled Forgetting: 観測を短いメモに置換、原本は回復可能アーカイブへ。ユーザー指示・応答は保護 | https://arxiv.org/abs/2610.10590 | 論文 | 2026-10-06 | confirmed(URL付きスニペット) |
| memman: Claude Code hooks で SessionStart/各プロンプト/委譲前に recall、planモード離脱時に store を強制 | https://pypi.org/project/memman/0.43.6/ | OSSツール | v0.43.6(日付不明) | confirmed(URL付きスニペット) |
| Claude Code Hooks: SessionStart/SessionEnd, UserPromptSubmit/Stop, PreToolUse/PostToolUse。シェル/HTTP/MCP/LLMプロンプト/サブエージェントがフック可能 | https://code.claude.com/docs/en/hooks | 公式ドキュメント | 取得2026-11-29 | confirmed(本文取得) |
| メモリ機構サーベイ: 時間/容量ベース以外の選択的忘却ポリシーを研究課題に | https://arxiv.org/html/2603.07670 | 論文サーベイ | 2026-03-08 | confirmed(URL付きスニペット) |
| DS920+ データシート: J4125 4コア 2.0GHz(バースト2.7GHz), AES-NI, 4GB DDR4 onboard(拡張可) | https://global.download.synology.com/download/Document/Hardware/DataSheet/DiskStation/20-year/DS920%2B/enu/Synology_DS920_Plus_Data_Sheet_enu.pdf | 公式仕様(PDF) | 2020-06-18発表 | confirmed(公式PDF引用) |
| DS920+ 製品仕様(中国語公式): メモリ上限 8GB(4GB onboard+4GB SODIMM), スロット1。非純正メモリは保証対象外になり得る | https://cndl.synology.cn/download/Document/Hardware/ProductSpec/DiskStation/20-year/DS920%2B/chs/Product_Spec_DS920%2B_chs.pdf | 公式仕様(PDF) | 更新2023-01-06 | confirmed(公式PDF引用) |
| Kingston DS920+: 標準4GB(取り外し不可), 最大8GB, SODIMM 1スロット | https://www.kingston.com/en/memory/search/discontinuedmodel/101121/synology-diskstation-ds920 | ベンダ仕様 | 取得2026-11-29 | confirmed(URL付きスニペット) |
| Container Manager: DSM上の軽量仮想化アプリ、Docker Hub連携 | https://www.synology.com/en-global/dsm/packages/ContainerManager | 公式ページ | 取得2026-11-29 | confirmed(raw取得, meta description) |

## 2. 比較

### 2-1. 共有ワークスペースと個別サンドボックスの権限分離

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| 1サンドボックス内の権限分離 | 各エージェントに Linuxユーザー(home=/home/<user>)を作成。他ユーザーのhomeは read/list/write 不可(拒否例示付き)。グループで /shared/<group> を共有、setgid でファイルがグループ継承、サブディレクトリにも継承。メンバー外は閲覧不可、脱退で失効(ただし既存プロセスは継続するので再起動が必要) | https://vercel.com/docs/sandbox/concepts/multi-agent | confirmed(本文取得) |
| ホストとの分離強度 | Docker Sandboxes は microVM(hypervisor/ネットワーク/Docker Engine/ワークスペース/クレデンシャルの5層)。サンドボックス間の直接通信なし。Docker socket を渡さずサンドボックス内に別 Docker Engine。クレデンシャルはホスト側プロキシが注入しVM内に置かない | https://docs.docker.com/ai/sandboxes/security/isolation/ | confirmed(本文取得) |
| ワークスペース接続方式 | マウントレス(VM内完結)/直接マウント(RW, 即時同期)/クローンモード(ホストROマウント+VM内プライベートクローン、fetchで戻す)。クローンモードは .git 改竄・並行git競合・秘匿情報流出を防ぐが「閲覧は防げない」(.env 含む) | 同上 | confirmed(本文取得) |
| 1コンテナ共有の簡易パターン | PraisonAI は flow/team に run_on を1回設定するだけで全ステップが /workspace を共有 | https://praison.ai/docs/features/shared-sandbox | confirmed(URL付きスニペット) |
| ブラウザの共有 | Playwright MCP はプロファイル単位。persistent は「1プロファイル=同時1ブラウザのみ」(ロック中は起動失敗)。--isolated で都度廃棄、--storage-state で認証状態を注入 | https://playwright.dev/mcp/configuration/user-profile | confirmed(本文取得) |
| 教訓(単一意見) | 「LLMが自分でセキュリティ境界を決めるのはセキュリティモデルではない。境界はインフラ側で」 | https://www.docker.com/blog/why-microvms-the-architecture-behind-docker-sandboxes/ | confirmed(スニペット, 単一意見) |
| 設計含意(本件) | 現行「1ペルソナ1サンドボックス」から「共有サンドボックス+ユーザー分離+setgid共有ディレクトリ」への移行は Vercel が実証済み。共有ブラウザは persistent プロファイル1つを排他運用し、並列時は isolated+storage-state | 上記総合 | 調査者解釈 |

### 2-2. 共通Wiki: 更新者記録とコメント

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| MediaWiki | API:Edit が revision 単位で edit summary(更新理由)/minor/botフラグ/tags を記録。baserevid/basetimestamp で競合検出し競合時は失敗。更新者=API認証ユーザー。コメント欄は talk ページ or section=new | https://www.mediawiki.org/wiki/API:Edit | confirmed(本文取得) |
| gitバックエンド(Letta方式) | MemFS(git-backed)をエージェントが検査・編集。コミットが更新者と差分の記録になる。/memory で確認、$MEMORY_DIR で直接閲覧 | https://docs.letta.com/guides/agents/sleep-time-agents | confirmed(本文取得) |
| 自作(Nousで再現) | revision テーブル(頁ID, 著者ペルソナID, 時刻, 差分, 更新理由)+追記型、comment は対象頁への外部キー+著者+時刻。MediaWiki API の構造と同型で SQLite に自然に載る | https://www.mediawiki.org/wiki/API:Edit の構造に基づく | 調査者解釈 |
| エージェント間協調の公式例 | Claude Code Agent Teams(実験的): 共有タスクリスト+直接メッセージ+共有ファイルシステム。既知の制限あり(セッション再開・タスク調整・シャットダウン) | https://code.claude.com/docs/en/agent-teams | confirmed(本文取得) |

### 2-3. 自律日記

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| Generative Agents | journal は行動の記録媒体。reflection は memory stream を重要度(importance)/最新性(recency)/関連性(relevance)で検索し高レベル推論へ統合、「自分や他者についての結論」を次の計画に使う | https://arxiv.org/html/2304.03442v2 | confirmed(本文取得) |
| Letta Dreaming | 完了ステップ数 or コンテキスト圧縮をトリガにバックグラウンドサブエージェントが会話を再検討し記憶に反映。提案を本エージェントが再検証するモードあり | https://docs.letta.com/guides/agents/sleep-time-agents | confirmed(本文取得) |
| Sleep-time Compute | アイドル時間にメモリ状態を書き換える非同期処理。MemGPT では会話と記憶管理が同一エージェントに束ねられ応答が遅くなる点を非ブロッキングで解消 | https://www.letta.com/blog/sleep-time-compute/ , https://www.letta.com/blog/agent-memory/ | confirmed(スニペット) |
| Concordia Island | 100+エージェントに反復サイコメトリ調査(ESM affect/BFI-2/SWLS/GHQ-12/MEMS)と daily journal reflections を実施 | https://raw.githubusercontent.com/google-deepmind/concordia/main/examples/concordia_island/README.md | confirmed(本文取得) |
| AgentSociety | profile(安定: 性格)+status(動的: 心的状態/経済/社会的関係)。心的プロセスは感情→欲求→認知の3層で感情が即時応答として先行 | https://arxiv.org/html/2502.08691v2 | confirmed(本文取得) |
| 書く/書かない判定 | 「気分で日記を書かない」への直接言及は今回の検索では未発見(⚠️未確認。検索は実施)。最も近い機構は (a) Generative Agents の重要度スコアで書く価値を自身が判定、(b) Proactive Memory Agent の介入規則(意思決定を実際に変える場合のみ介入、既に文脈にあるなら何もしない) | 上記 | (a)(b)はconfirmed、総合判断は調査者解釈 |

### 2-4. メモリ更新のサボり対策

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| フック | Claude Code hooks は SessionStart/SessionEnd, UserPromptSubmit/Stop, PreToolUse/PostToolUse でシェル/HTTP/MCP/LLMプロンプト/サブエージェントを実行可能 | https://code.claude.com/docs/en/hooks | confirmed(本文取得) |
| フック適用例 | memman: 5つのフックスクリプトで SessionStart に recall ヒント、各プロンプトと委譲前にリマインド、planモード離脱時に結論を store | https://pypi.org/project/memman/0.43.6/ | confirmed(スニペット) |
| 強制リマインド | Proactive Memory Agent: 記憶バンクが意思決定時に介入すべきか4条件で判定し、transient memory context を次のアクション呼び出しに注入 | https://arxiv.org/html/2607.08716 | confirmed(スニペット) |
| 自動抽出 | Mem0: 会話から動的に抽出・統合・検索(エージェントが自発的に書く必要がない)。Graphメモリで関係構造も保持 | https://arxiv.org/abs/2504.19413 | confirmed(要旨取得) |
| メモリブロック自己編集 | MemGPT: processor が関数呼び出しで main context 内メモリを自ら書き換え、検証→実行→フィードバック。コンテキスト上限の自覚(warning注入)が自己編集を機能させる鍵 | https://arxiv.org/html/2310.08560v2 | confirmed(本文取得) |
| 記憶の進化 | A-MEM: 新規メモリ追加時に履歴メモリへリンクを生成し、既存メモリの文脈表現・属性を更新(memory evolution) | https://arxiv.org/abs/2502.12110 | confirmed(要旨取得) |
| 選択的忘却 | Agent-Controlled Forgetting: 観測を短いメモに置換し原本を回復可能アーカイブへ | https://arxiv.org/abs/2610.10590 | confirmed(スニペット) |
| 設計含意(本件) | Nous の自動編纂は Mem0/A-Mem 系(自動抽出)に相当。不足は (a) フック型強制(Pi拡張の注入タイミングで recall を促す)と (b) sleep-time 型非同期再構成(Letta Dreaming) | 上記総合 | 調査者解釈 |

### 2-5. エージェント間の関係値

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| AgentSociety(最も詳細) | 関係は family bonds/friendships/colleagues の3種+強度0-100(社会的近さ)。強いほど高頻度で通信、関係種別で口調が変化(同僚=フォーマル、親友=カジュアル)。詳細な相互作用履歴を保持 | https://arxiv.org/html/2502.08691v2 | confirmed(本文取得) |
| Generative Agents | 関係は memory stream 内の自然言語レコード+reflection による「他者についての結論」として暗黙保持。数値スコアなし、会話時に検索 | https://arxiv.org/html/2304.03442v2 | confirmed(本文取得) |
| OASIS | relationships は環境サーバが保持し、following/commenting 等の行動空間でソーシャルネットワークが動的更新(グラフ+行動による更新) | https://arxiv.org/html/2411.11581v5 | confirmed(本文取得) |
| Concordia | 関係はエージェントコンポーネント(連想メモリ検索+LLM)と言語として保持。Island では社会的階層別街路、公共空間での交流、失業等のライフイベントへの適応 | https://arxiv.org/abs/2312.03664 , Concordia Island README | confirmed |
| 設計含意(本件) | 実装の2極: (a) 数値スコア型(AgentSociety: 種別+強度0-100, SQLite向き) (b) 自然言語型(Generative Agents: エピソード+reflection, Qdrant向き)。Nous は Qdrant を既に持つので「エピソードはQdrant、現在値スコアはSQLite」のハイブリッドが自然 | 上記総合 | 調査者解釈 |

### 2-6. DS920+ の制約

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| CPU | Intel Celeron J4125 4コア 2.0GHz(バースト2.7GHz), AES-NI | DS920+ データシート(公式PDF) | confirmed |
| RAM | 4GB DDR4 non-ECC onboard(取り外し不可)+SODIMMスロット1、最大8GB(4GB+4GB)。非Synologyメモリでは保証・サポート対象外になり得る | Synology公式仕様(中国語版PDF)+Kingston | confirmed(2ソース一致) |
| Container Manager | DSM上で動く公式の軽量仮想化アプリ(Docker Hub連携) | https://www.synology.com/en-global/dsm/packages/ContainerManager | confirmed(meta description) |
| 要求 DSM バージョン | ⚠️未確認(公式ページがJSレンダリングで本文取得不可。help/releaseNote も同様に失敗) | 未取得 | ⚠️未確認 |
| 実運用含意(単一意見) | 4コアJ4125+8GBで複数LLMプロセス常駐は非現実的、エージェント本体は外部API前提。SQLite+Qdrant+軽量コンテナ共有なら8GBで成立圏内。同機での Docker 運用事例は複数確認(二次情報) | https://drfrankenstein.co.uk/docker-version-and-memory-recommendations/ ほか | URL付きスニペット/単一意見 |

## 3. 導入・適用手順(設計への写像)

1. 共有実行基盤: 共有コンテナ1つ+各ペルソナを Linux ユーザー(プライベートhome)。協業用にグループ+setgid 共有ディレクトリ。Vercel Sandbox の手順がそのまま設計指針
2. 共有ブラウザ: Playwright MCP の persistent プロファイル1つ(同時1ブラウザなので排他制御必須)。並列時は --isolated+--storage-state で認証状態を複製
3. Wiki: Nous に MediaWiki 型 revision(著者・時刻・差分・更新理由・競合検出)と comment テーブルを追加。完成品に寄せるなら MediaWiki API:Edit
4. 日記: Generative Agents 式重要度判定+AgentSociety 式の感情/内部状態を入力に「書くか否か」をペルソナ自身に判定させる。漏れは Pi のフック(Stop/SessionEnd で書く機会を注入)で補完
5. メモリ強制: Letta Dreaming 型のバックグラウンド再構成(ステップ数/圧縮トリガ)+hooks 型リマインドを Pi 拡張に実装

## 4. 落とし穴

- setgid 共有ディレクトリでもエージェント自身が 600 に詰めると他者から読めなくなる(直接read経路が死ぬ)— Vercel ドキュメント
- クローンモードはホストを「書き換えから」守るが「閲覧」は防げない。.env はワーキングディレクトリに置かない — Docker Sandboxes ドキュメント
- persistent ブラウザプロファイルは同時1ブラウザのみ。ロック中は起動失敗 — Playwright MCP
- Agent Teams は実験的で既知の制限(セッション再開・タスク調整・シャットダウン)。本番導入は要検証 — Claude Code ドキュメント
- MemGPT 方式は会話とメモリ管理が同一エージェントに束ねられ応答が遅くなりがち。sleep-time 方式は非ブロッキングで解消するがトークンを余分に消費 — Letta blog
- sleep-time に「Agent reviews before applying」を使うと追加トークンを消費しユーザー承認も求めない — Letta ドキュメント
- 非純正メモリ増設は Synology の保証・技術サポート対象外になり得る — Synology 公式仕様
- Letta の旧URL docs.letta.com/sleep-time-agents は404、現行は /guides/agents/sleep-time-agents(リダイレクト先は Memory & dreaming ページ)。バージョン差異に注意

## 5. 穴の地図

- ⚠️未確認: Container Manager の要求 DSM バージョン・対応機種一覧(公式ページがJSレンダリングで取得不可)
- ⚠️未確認: 「体調・感情で日記を書く/書かないを変える」への直接言及論文(検索実施、決定的な一次資料に未到達。Generative Agents/Concordia Island/AgentSociety が最も近い)
- ⚠️未確認: DS920+ 上の Container Manager が提供する Docker Engine バージョン(二次情報のみ、一次取得失敗)
- 未到達: OASIS の relationships の具体的データ構造(グラフのスキーマ)までは本文から確認できず、「環境サーバが保持し行動で動的更新」まで
- 未実施: ddgs search_text/search_news(ツールが環境に存在しない)、Newsチャネル(設計調査のため優先度外)

## 6. 出典一覧

| # | 出典 | URL | 種別 | 日付 | 確度 |
|---|---|---|---|---|---|
| 1 | Run isolated AI agents in one sandbox (Vercel) | https://vercel.com/docs/sandbox/concepts/multi-agent | 公式ドキュメント | 2026-08-19 | confirmed |
| 2 | Isolation layers (Docker Sandboxes) | https://docs.docker.com/ai/sandboxes/security/isolation/ | 公式ドキュメント | 取得2026-11-29 | confirmed |
| 3 | Why MicroVMs (Docker blog) | https://www.docker.com/blog/why-microvms-the-architecture-behind-docker-sandboxes/ | 公式ブログ | 2026-04-16 | confirmed(スニペット) |
| 4 | Shared Sandbox (PraisonAI) | https://praison.ai/docs/features/shared-sandbox | OSSドキュメント | 取得2026-11-29 | confirmed(スニペット) |
| 5 | Sandbox guide (OpenAI Agents SDK) | https://openai.github.io/openai-agents-python/sandbox/guide/ | 公式ドキュメント | 取得2026-11-29 | confirmed(スニペット) |
| 6 | Profile & State (Playwright MCP) | https://playwright.dev/mcp/configuration/user-profile | 公式ドキュメント | 取得2026-11-29 | confirmed |
| 7 | API:Edit (MediaWiki) | https://www.mediawiki.org/wiki/API:Edit | 公式ドキュメント | 取得2026-11-29 | confirmed |
| 8 | Agent teams (Claude Code) | https://code.claude.com/docs/en/agent-teams | 公式ドキュメント | 取得2026-11-29 | confirmed |
| 9 | Hooks reference (Claude Code) | https://code.claude.com/docs/en/hooks | 公式ドキュメント | 取得2026-11-29 | confirmed |
| 10 | Memory & dreaming (Letta) | https://docs.letta.com/guides/agents/sleep-time-agents | 公式ドキュメント | 取得2026-11-29 | confirmed |
| 11 | Sleep-time Compute (Letta blog) | https://www.letta.com/blog/sleep-time-compute/ | 公式ブログ | 2025-04-21 | confirmed(スニペット) |
| 12 | Agent Memory (Letta blog) | https://www.letta.com/blog/agent-memory/ | 公式ブログ | 2025-07-07 | confirmed(スニペット) |
| 13 | Subagents (Letta) | https://docs.letta.com/configuration/subagents/index.md | 公式ドキュメント | 取得2026-11-29 | confirmed(スニペット) |
| 14 | Generative Agents (Park+ 2023) | https://arxiv.org/abs/2304.03442 | 論文(UIST'23) | 2023-04-07/v2 2023-08-06 | confirmed |
| 15 | MemGPT (Packer+ 2023) | https://arxiv.org/abs/2310.08560 | 論文 | 2023-10-12/v2 2024-02-12 | confirmed |
| 16 | Mem0 | https://arxiv.org/abs/2504.19413 | 論文 | 2025-04-28 | confirmed |
| 17 | A-MEM | https://arxiv.org/abs/2502.12110 | 論文(NeurIPS 2025) | 2025-02-17(v1) | confirmed |
| 18 | Concordia | https://arxiv.org/abs/2312.03664 / https://github.com/google-deepmind/concordia | 論文+リポジトリ | 2023-12-06 | confirmed |
| 19 | Concordia Island README | https://raw.githubusercontent.com/google-deepmind/concordia/main/examples/concordia_island/README.md | リポジトリ | 取得2026-11-29 | confirmed |
| 20 | OASIS | https://arxiv.org/abs/2411.11581 | 論文 | 2024-11-18(v1) | confirmed |
| 21 | AgentSociety | https://arxiv.org/abs/2502.08691 | 論文 | 2025-02-12(v1) | confirmed |
| 22 | Proactive Memory Agent | https://arxiv.org/html/2607.08716 | 論文(Meta AI) | 2026-07-09 | confirmed(スニペット) |
| 23 | Agent-Controlled Forgetting | https://arxiv.org/abs/2610.10590 | 論文 | 2026-10-06 | confirmed(スニペット) |
| 24 | Memory for Autonomous LLM Agents(サーベイ) | https://arxiv.org/html/2603.07670 | 論文サーベイ | 2026-03-08 | confirmed(スニペット) |
| 25 | memman | https://pypi.org/project/memman/0.43.6/ | OSSツール | 取得2026-11-29 | confirmed(スニペット) |
| 26 | DS920+ データシート | https://global.download.synology.com/download/Document/Hardware/DataSheet/DiskStation/20-year/DS920%2B/enu/Synology_DS920_Plus_Data_Sheet_enu.pdf | 公式仕様(PDF) | 2020-06-18 | confirmed(公式PDF引用) |
| 27 | DS920+ 製品仕様(中国語公式) | https://cndl.synology.cn/download/Document/Hardware/ProductSpec/DiskStation/20-year/DS920%2B/chs/Product_Spec_DS920%2B_chs.pdf | 公式仕様(PDF) | 2023-01-06 | confirmed(公式PDF引用) |
| 28 | Kingston DS920+ メモリ | https://www.kingston.com/en/memory/search/discontinuedmodel/101121/synology-diskstation-ds920 | ベンダ仕様 | 取得2026-11-29 | confirmed(スニペット) |
| 29 | Container Manager (Synology) | https://www.synology.com/en-global/dsm/packages/ContainerManager | 公式ページ | 取得2026-11-29 | confirmed(meta) |
| 30 | Verifiable Social Reasoning (Google) | https://research.google/blog/verifiable-social-reasoning-for-llm-assistants/ | 公式ブログ | 2026-11-25 | confirmed(スニペット) |

