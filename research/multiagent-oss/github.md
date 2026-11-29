# マルチエージェント環境 追加要件のOSS調査（一次資料ベース）

調査日: 2026-11-29（特記なきGitHubメタはこの日に api.github.com で取得）
担当: #042 / 確度規律: confirmed=一次URL直接確認 / unverified=要約ベース / ⚠️未確認=調査したが取得できず

## 結論
- (1)実行基盤は OpenSandbox（Apache-2.0, Dockerローカル+K8s拡張）が最有力。ブラウザは Playwright公式イメージか steel-browser を「共有コンテナ1つ」にして CDP/HTTP 経由で全ペルソナから使う設計がNASで現実的。
- (2)Wikiは Wiki.js（AGPL-3.0, 実メモリ~70MB, コメント内蔵）か BookStack（MIT, コメント内蔵）が候補。OutlineはBSL 1.1+Postgres/Redis必須でNAS不向き。Nous Wiki維持案は追加RAM0が強いが「更新者記録+コメント」を自作するコストがある。
- (3)(4)(5)は OpenClaw の automation jobs（旧heartbeat）、Letta の memory blocks（エージェント自己編集・複数エージェント共有）、mem0 の自動抽出、Generative Agents/AgentSociety の関係性設計が設計参照になる。
- (6)DS920+は公式仕様で Celeron J4125 4コア / 標準4GB DDR4 / 最大8GB（スロット1）が確定（公式PDF, 2023-01-06更新）。常駐サービスは合計2GB以内に抑えること。8GBへの増設時、非Synologyメモリでは保証・サポート対象外になる点に注意（公式PDF明記）。

## カバレッジ表
| チャネル | 実施有無 | ヒット件数 | 備考 |
|---|---|---|---|
| Synology公式 Product Spec PDF (一次) | 実施 | 仕様確定1件 | HTML/APIはJSレンダリングで不成立→PDFで解決 |
| GitHub Search API（未認証） | 実施 | 6クエリ / 約25件 | search API 10req/min制限あり |
| GitHub repo メタ+README raw | 実施 | 16リポジトリ | ライセンス/最終push/archived確認 |
| 公式ドキュメント (playwright/letta/wiki.js/openclaw/bookstack) | 実施 | 7ページ | fetch一次 |
| docker-compose 読み取り (outline/steel) | 実施 | 2件 | 依存サービス確認 |
| arXiv 本文精査 | 未実施 | - | 論文URLはREADME由来の一次参照のみ。抄録未取得 |
| PyPI / npm registry API | 未実施 | - | 理由: 推薦対象がライブラリ単体ではなくデプロイ可能アプリのため、リポジトリ一次で充足と判断 |
| ブログ・まとめ記事 | 未実施（意図的） | - | 確度規律により二次を排除。BookStack公式リリースブログのみ例外（一次） |

---

## 1. 候補

### (1) 共有開発ディレクトリ・ブラウザ・ツール実行基盤
| 名称 | URL | 種別 | 最終更新 | ライセンス | Docker | x86_64 | 確度 |
|---|---|---|---|---|---|---|---|
| OpenSandbox | https://github.com/opensandbox-group/OpenSandbox | サンドボックス実行基盤 | pushed 2026-11-29 | Apache-2.0 | ローカル実行はDocker必須（README確認） | ⚠️未確認（README明記なし） | confirmed（README+API） |
| E2B | https://github.com/e2b-dev/E2B | サンドボックス実行基盤 | pushed 2026-11-29 | Apache-2.0 | セルフホストはTerraform（AWS/GCP/Azure/汎用Linux、README確認）。docker-compose無し | ⚠️未確認 | confirmed（README） |
| Coder | https://github.com/coder/coder | 開発環境/エージェント実行基盤 | pushed 2026-11-29 | AGPL-3.0 | Docker テンプレート対応（README） | ⚠️未確認（linux/amd64イメージ公知だが本調査未取得） | confirmed（README） |
| Playwright 公式Dockerイメージ | https://playwright.dev/docs/docker | ヘッドレスブラウザ | ページ取得 2026-11-29 / イメージ v1.64.1-noble | Apache-2.0（mcr配布） | mcr.microsoft.com/playwright | yes（noble=ubuntu24.04） | confirmed（公式docs） |
| steel-browser | https://github.com/steel-dev/steel-browser | ブラウザAPI for AI agents | pushed 2026-11-28 | Apache-2.0 | docker-compose同梱（ghcr.io/steel-dev/steel-browser-api/ui, compose読取確認） | ⚠️未確認 | confirmed（README+compose） |
| browserless | https://github.com/browserless/browserless | ヘッドレスブラウザコンテナ | pushed 2026-11-27 | SSPL-1.0 OR 商用ライセンス（README確認） | yes（本業態） | ⚠️未確認 | confirmed（README） |
| kubernetes-sigs/agent-sandbox | https://github.com/kubernetes-sigs/agent-sandbox | サンドボックス(K8s CRD) | pushed 2026-11-28 | Apache-2.0 | K8s必須→NAS不適 | - | confirmed（APIメタのみ） |

### (2) 共通Wiki（更新者記録+コメント）
| 名称 | URL | 種別 | 最終更新 | ライセンス | Docker | コメント機能 | 確度 |
|---|---|---|---|---|---|---|---|
| Wiki.js | https://github.com/requarks/wiki | Node.js製Wiki | pushed 2026-11-29 | AGPL-3.0 | 公式イメージあり（READMEバッジ） | 内蔵コメントモジュール確認（docs.requarks.io/comments/default, ページ取得2026-11-29） | confirmed |
| BookStack | https://codeberg.org/bookstack/bookstack （GitHub mirror: https://github.com/BookStackApp/BookStack ） | PHP/Laravel製Wiki | Codeberg updated 2026-11-29（Codeberg API） | MIT | 公式Docker対応（⚠️未確認: イメージ配布は公知だが本調査未取得） | コメント確認（公式ブログ v25.05, 2025-05-31: 選択範囲へのインラインコメント） | confirmed |
| Outline | https://github.com/outline/outline | ナレッジベース | pushed 2026-11-29 | BSL 1.1（README確認） | composeにPostgres+Redis必須（raw compose読取確認） | コメントあり（公知だが本調査未取得 ⚠️未確認） | confirmed（ライセンス+依存） |
| DokuWiki | https://github.com/dokuwiki/dokuwiki | ファイルベースWiki | pushed 2026-11-24 | GPL-2.0 | PHPのみ（DB不要） | コメントはプラグイン（⚠️未確認） | confirmed（メタのみ） |

### (3) 日記の自律書き（設計・実装例）
| 名称 | URL | 種別 | 最終更新 | ライセンス | 確度 |
|---|---|---|---|---|---|
| Generative Agents | https://github.com/joonspk-research/generative_agents | 論文実装（memory stream+reflection+plan） | pushed 2024-08-05 | Apache-2.0 | confirmed（README+API）。論文: https://arxiv.org/pdf/2304.03442.pdf（ai-town README由来の参照, ⚠️未確認の直取得） |
| OpenClaw automation jobs（旧heartbeat） | https://docs.openclaw.ai/heartbeat | 定時プロンプト発火で自律行動させる仕組み | ページ取得 2026-11-29 | MIT（リポジトリ https://github.com/openclaw/openclaw, 395,426 stars, pushed 2026-11-29） | confirmed。「日記を書かない日も可」は job のプロンプト設計次第（確率的発火の実装例は⚠️未確認） |
| Mnemosyne-OS | https://github.com/gymaira1990-jpg/Mnemosyne-OS | 会話→カード化メモリOS（Python3.11, PostgreSQL16+pgvector） | pushed 2026-11-16 | MIT | confirmed（README冒頭）。「日記」要件への適合度は要精読 ⚠️ |
| Mio | https://github.com/ochiru520/Mio | 個人AIコンパニオン（中国語, Windows） | pushed 2026-11-03 | MIT | confirmed（README冒頭）。日記機能の明示はREADME冒頭からは確認できず ⚠️未確認 |
| agent-diaries | https://github.com/swapwarick/agent-diaries | 名称一致（3 stars） | pushed 2026-04-27 | MIT | 内容未精査 ⚠️未確認 |

### (4) 所持品/context note/Mental/Physical 更新忘れ防止（実例）
| 名称 | URL | 仕組み | 最終更新 | ライセンス | 確度 |
|---|---|---|---|---|---|
| Letta memory blocks | https://docs.letta.com/v1-sdk/memory/memory-blocks （リポジトリ https://github.com/letta-ai/letta, pushed 2026-10-18, Apache-2.0） | 常時可視の構造化メモリブロック（persona/human等）。エージェントが内蔵メモリツールで自己編集、複数エージェントでブロック共有可 | ドキュメント取得 2026-11-29 | Apache-2.0 | confirmed。「Mental/Physical/所持品」をブロックラベルとして直接写像可能 |
| mem0 | https://github.com/mem0ai/mem0 | 会話からの自動メモリ抽出（single-pass ADD-only, entity linking — README確認） | pushed 2026-11-27 | Apache-2.0 | confirmed（README）。更新忘れ防止というより自動抽出寄り |
| OpenClaw automation jobs | https://docs.openclaw.ai/heartbeat | 定時ジョブでエージェントへ強制リマインドpromptを注入 | 取得 2026-11-29 | MIT | confirmed |
| （参考）Pi拡張での記憶注入 | （ユーザ既存実装） | 既存のpi拡張経由注入と、上記を組み合わせる想定 | - | - | - |

### (5) エージェント間の関係値（好感度・信頼・関係メモ）
| 名称 | URL | 種別 | 最終更新 | ライセンス | 確度 |
|---|---|---|---|---|---|
| AgentSociety 2 | https://github.com/tsinghua-fib-lab/AgentSociety | LLM社会シミュレーション（social環境モジュール SimpleSocialSpace を確認） | pushed 2026-11-24 | Apache-2.0 | confirmed（README）。論文 https://arxiv.org/abs/2607.11895（README由来 ⚠️未確認の直取得）。関係値のスキーマ詳細はREADMEからは未確認 ⚠️ |
| Generative Agents | https://github.com/joonspk-research/generative_agents | 論文実装（メモリストリーム経由で関係が間接表現される設計） | pushed 2024-08-05 | Apache-2.0 | confirmed（README）。「好感度スコア」の明示フィールドは未確認 ⚠️ |
| ai-town | https://github.com/a16z-infra/ai-town | 会話型仮想空間（会話履歴+埋め込みメモリ） | pushed 2026-11-25 | MIT | confirmed（README）。関係値フィールドの明示は未確認 ⚠️ |
| affection-system-mcp | https://github.com/Rainymoment1201/affection-system-mcp | AIコンパニオン向け好感度システム（MCP） | pushed 2025-12-26 | ライセンス無し | confirmed（検索メタのみ・1 star）。単一意見・極小プロジェクト、参考度低 |

## 2. 比較・実測値
| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| DS920+ CPU | Intel Celeron J4125, 4コア 2.0(base)/2.7(burst)GHz, AES-NI | https://global.download.synology.com/download/Document/Hardware/ProductSpec/DiskStation/20-year/DS920+/enu/Product_Spec_DS920+_enu.pdf （Last updated: Jan 6, 2023） | confirmed |
| DS920+ RAM | 標準4GB DDR4 non-ECC、スロット1、最大8GB (4GB+4GB) | 同上PDF | confirmed |
| DS920+ 増設時の注意 | 非Synologyメモリ使用時、保証・技術サポートが受けられない旨をPDF明記 | 同上PDF | confirmed |
| DS920+ ストレージ | 4ベイ + M.2 NVMe x2（2280） | 同上PDF | confirmed |
| Wiki.js 常駐メモリ | プロセス約70MB（イベント時バーストあり）、最低1GB RAM推奨、単一コアで動作可 | https://docs.requarks.io/install/requirements （取得2026-11-29） | confirmed |
| Outline の依存 | docker-composeに Postgres + Redis 必須（=常駐RAM追加） | https://raw.githubusercontent.com/outline/outline/main/docker-compose.yml （読取2026-11-29） | confirmed |
| BookStack の依存 | PHP/Laravel + MySQL | https://www.bookstackapp.com/ （取得2026-11-29） | confirmed |
| BookStack RAM目安 | ⚠️未確認（一次数値を取得できず。「£2.50 VPSで動く」という公式表現のみ） | 同上 | confirmed（表現のみ） |
| OpenSandbox / steel / browserless / Playwrightコンテナの常駐RAM | ⚠️未確認（READMEに数値記載なし。ブラウザ系は実行時1GB級になり得るという一般論は単一意見レベル） | - | ⚠️未確認 |
| E2B セルフホストのNAS適合性 | Terraform+クラウド前提（AWS/GCP/Azure/汎用Linux）。Docker-on-NASの記述なし→非現実的と判断 | https://github.com/e2b-dev/E2B README Self-hosting節 | confirmed（記述の不在として） |
| k8s系（agent-sandbox等）のNAS適合性 | K8sコントロールプレーンがRAMを食うため4-8GB NASでは非現実的（単一意見・推論） | - | URL未取得(推論) |

### Nous既存Wiki維持 vs 共通Wiki導入（比較）
| 観点 | Nous Wiki維持 | Wiki.js / BookStack 導入 |
|---|---|---|
| 更新者記録 | 自作（ツール引数からペルソナ名を記録する実装が必要） | アカウント/APIキーでエージェントを識別→履歴に自動記録（Wiki.js履歴・BookStack revisionの具体動作は ⚠️未確認） |
| コメント | 自作実装が必要 | Wiki.js: 内蔵コメント confirmed / BookStack: インラインコメント confirmed |
| 自動編纂（Nous既存機能） | 維持される | 失われる（移行コスト）。APIで Nous→Wiki 同期ミラーする設計が現実的（単一意見） |
| RAM/運用 | 追加0 | Wiki.js 約70MB+DB（DB種別 ⚠️未確認）/ BookStack+MySQL（数値 ⚠️未確認） |
| 出典 | （ユーザ既知情報） | 各confirmed出典参照 |

## 3. 導入手順（NAS想定、概要のみ）
1. RAMを8GBへ増設（Synology純正 D4NESO-2666-4G を公式PDFが推奨経路として記載） — confirmed（同PDF）
2. 共通ブラウザを1コンテナだけ起動: docker pull mcr.microsoft.com/playwright:v1.64.1-noble（出典: playwright.dev/docs/docker, 取得2026-11-29）。エージェントからはCDP/HTTP経由で共用 — confirmed（イメージ名）。または steel-browser compose（https://raw.githubusercontent.com/steel-dev/steel-browser/main/docker-compose.yml, confirmed）
3. Wiki: Wiki.js公式イメージ（READMEバッジ出典、AGPL-3.0）または BookStack（Codeberg, MIT）をDockerで起動。エージェントごとにAPIキー/アカウントを発行し、pi拡張からRESTでページ更新+コメント投稿 — 各confirmed出典参照
4. 日記・リマインド: piの拡張（既存）でセッション開始時に「前日日記があるか/更新忘れがないか」をプロンプト注入。定時発火はOpenClaw automation jobsの設計（https://docs.openclaw.ai/heartbeat, confirmed）を参照に自作（OpenClaw自体は導入しない前提の単一意見）
5. メモリブロック: Letta memory blocksの構造（docs.letta.com/v1-sdk/memory/memory-blocks, confirmed）を参照に、Nousのcontext note/Mental/Physical/所持品を「常時可視・エージェント自己編集可能」なブロックとして再設計

## 4. 落とし穴（症状→原因→対処→出典）
- OutlineをNASに入れるとメモリが枯渇する恐れ → Postgres+Redisが必須依存 → Wiki.js/BookStackを選ぶ → confirmed（outline compose raw, 2026-11-29読取）
- browserlessを採用するとライセンス違反リスク → SSPL-1.0 OR 商用ライセンス（閉鎖的利用は商用契約が必要とREADME明記） → 迷うならApache-2.0のsteel-browserか公式Playwrightイメージ → confirmed（README）
- BookStackのGitHub mirrorを見て最新性を誤認 → 開発はCodebergへ移管（README冒頭 "NOW MANAGED ON CODEBERG"） → Codebergを一次として追う → confirmed（README, Codeberg API updated 2026-11-29）
- Playwright公式イメージを外部サイト巡回に使う → 公式docsが「testing and development purposes only。信頼できないサイトの訪問には非推奨」と明記、rootでChromiumサンドボックス無効化 → 外部閲覧はsteel-browser等を検討 → confirmed（playwright.dev/docs/docker, 取得2026-11-29）
- RAM増設で保証を失う → 非Synologyメモリ使用時は保証・技術サポート対象外（公式PDF明記） → 純正D4NESO-2666-4Gを選ぶか保証放棄を明示的に決める → confirmed（同PDF）
- 未認証GitHub検索が10req/minで止まる → search APIのレート制限 → バッチ間隔を空ける/レポメタはcore API（60/h）に集約 → confirmed（api.github.com/rate_limit 応答, 2026-11-29）
- E2Bを「Dockerで動くサンドボックス」と誤認 → セルフホストはTerraform（AWS/GCP/Azure/汎用Linux）のみ記載 → NASでは採用しない → confirmed（README Self-hosting節）

## 5. 穴の地図（未実施・未確認の明示）
- 各候補の J4125+4-8GB 上での実測ベンチ: 未実施（実機での計測が別途必要）
- OpenSandbox / steel-browser / browserless / Playwrightコンテナの常駐RAM数値: ⚠️未確認（READMEに記載なし）
- Wiki.js の対応DB一覧（SQLite可否）: ⚠️未確認（requirementsページの取得範囲に含まれず）
- BookStack の SQLite対応・Dockerイメージ出典: ⚠️未確認
- affection-system-mcp の中身精査: ⚠️未確認（検索メタのみ、単一意見）
- 日記を「体調と感情で書く/書かないを確率的に切替える」既存実装: 検索で該当実装を確認できず（検索0件ではないが明示実装は未発見。「存在しない」ではない）。Generative Agentsのreflection+OpenClaw automation jobsで自作が現実解という判断は単一意見
- 関係値の明示的スキーマを持つ成熟実装: 検索で該当せず（ヒットはAgentSociety/ai-town等の間接設計のみ。「存在しない」ではない）
- 論文（arXiv 2304.03442 / 2607.11895）本文: 未実施（README由来の参照URLのみ）
- PyPI / npm registry API: 未実施（理由: 推薦対象がアプリ単位のため）

## 6. 出典一覧（URL + 取得日）
1. https://global.download.synology.com/download/Document/Hardware/ProductSpec/DiskStation/20-year/DS920+/enu/Product_Spec_DS920+_enu.pdf （Synology公式 Product Spec, Last updated Jan 6, 2023 / 取得 2026-11-29）
2. https://api.github.com/repos/opensandbox-group/OpenSandbox 他15リポジトリ（api.github.com, 取得 2026-11-29）
3. https://raw.githubusercontent.com/outline/outline/main/docker-compose.yml （取得 2026-11-29）
4. https://raw.githubusercontent.com/steel-dev/steel-browser/main/docker-compose.yml （取得 2026-11-29）
5. https://playwright.dev/docs/docker （取得 2026-11-29）
6. https://docs.requarks.io/install/requirements （取得 2026-11-29）
7. https://docs.requarks.io/comments/default （取得 2026-11-29）
8. https://docs.letta.com/v1-sdk/memory/memory-blocks （取得 2026-11-29）
9. https://docs.openclaw.ai/heartbeat （取得 2026-11-29）
10. https://www.bookstackapp.com/blog/bookstack-release-v25-05/ （2025-05-31公開, 取得 2026-11-29）
11. https://www.bookstackapp.com/ （取得 2026-11-29）
12. https://codeberg.org/api/v1/repos/bookstack/bookstack （取得 2026-11-29）
13. https://api.github.com/rate_limit （取得 2026-11-29）

