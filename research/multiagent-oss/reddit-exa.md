# マルチエージェント環境 追加要件 OSS調査（Reddit / Exa）

担当: ヘルタ人形#042（Reddit + Exa チャネル）
実施日: 2026-11-30（JST、記録時点）
成果物: 本ファイルに要件(1)〜(6)の順で逐次追記。確度規律は任務指示書の通り。

## 結論

1. 共有ブラウザ基盤は Browserless OSS版 か @playwright/mcp のHTTPホスティングが定番。1セッション400–450 MB、4セッション586 MB（2 vCPU実測）で、DS920+(8GB)なら「軽量1–2セッション」が上限。Browserless公式の最低ラインは2コア/4GB。
2. 共通Wikiは APIが無料で使えることが必須要件になる。BookStack が最軽量（アイドル154 MB/ピーク168 MB、MIT、作者本人がエージェント用途に回答）で第一候補。Docmost は API がエンタープライズライセンス必須のため除外候補。Outline は OIDC 前提。
3. メモリ更新忘れ対策の趨勢は「save型ツールに任せない」: 決定論的ゲート（walls enforce）、ターン終端の固定手順に追記を組み込む、統合は夜間バッチ。日記はフック注入+frontmatter付きMarkdown（agent-journal）が動作実績あり。
4. エージェント間の関係値は agents-uni/core（trust/authority/affinity の多次元・イベントソーシング）が唯一の本格実装。単一スコアは game 可能で「署名付き実績の集計」にすべしという点で複数意見が一致。
5. DS920+ は RAM 20GB増設の実報告が多数あるが非公式（fs破損報告あり）。コミュニティの合意的結論は「NASはデータ層、計算は別マシン」。エージェント基盤をDS920+に載せるならブラウザ同時実行は1–2に絞ること。

## カバレッジ表

| チャネル | 実施 | ヒット件数 | 備考 |
|---|---|---|---|
| Reddit search_reddit | 実施 | 6クエリ×8件=48件走査、うち12スレのコメント本文取得（1xjb50k, 1xcbnjq, 1vwlxcm, 1uke0gr, 1y2nppd, 1wjq4vh, 1x7cq44, 1wf0cfb, 1xq1h96, xlo6x3, 1mdjg4q, 1nhxkls の12スレ） | r/selfhosted, r/AI_Agents, r/synology, r/homelab, r/LocalLLaMA |
| Reddit get_post_comments | 実施 | 12スレ | 新着スレ404問題は発生せず全件取得可 |
| Exa web_search_exa | 実施 | 4クエリ、主要ヒットは Browserless公式docs、Nodeflare実測記事、Melonslab実測記事、SelfHostWise、SSD Nodes、agents-uni/core、Letta公式blog、agent-journal | Objective付きで実施 |
| Exa web_fetch_exa | 実施 | Melonslab記事全文（27.6KB）直接取得 | 一部URLはfetchで3.2KBに切れるため本体fetch_contentを使用 |
| 未実施チャネル | - | - | Hacker News / GitHub Issues直接検索 / X は担当範囲外（任務指示はReddit+Exaのみ）

---

## (1) 共有開発ディレクトリ / ブラウザ / ツール実行基盤

### 1. 候補

- **Browserless（OSS版）** | https://docs.browserless.io/enterprise/open-source | セルフホスト型ヘッドレスブラウザ実行基盤（Docker、WebSocket、REST API、セッション管理・キュー） | 取得日 2026-11-30 | confirmed（公式ドキュメントを直接取得）
- **Playwright MCP（@playwright/mcp、HTTPホスティング）** | https://nodeflare.tech/blog/host-playwright-mcp-server-remotely | MCPサーバーとしての共有ブラウザ実行基盤。複数クライアント同時接続の実測記事 | 2026-10-21公開（最終確認 2026-11-30） | confirmed（記事本文を直接取得）
- **playwright-vnc（DmitriyG228）** | https://github.com/DmitriyG228/playwright-vnc | ブラウザプールをAPIでacquire/release。noVNC+CDP併設 | 取得日 2026-11-30 | confirmed（リポジトリREADMEを直接取得）
- **Dockerコンテナ＋マウント分離パターン（コミュニティ慣行）** | https://reddit.com/r/AI_Agents/comments/1xjb50k/ | 複数エージェントのサンドボックス比較スレ（68コメ） | 投稿 2026-10-30 | confirmed（個別スレURL+コメント取得）

### 2. 比較・実測値

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| Playwright MCP 1クライアント | メモリ413–439 MB（PSS合計）、初回ナビ526–979 ms | https://nodeflare.tech/blog/host-playwright-mcp-server-remotely （2 vCPU/8GBコンテナ、2026-10-21実測） | confirmed（単一測定記事） |
| 同 4クライアント同時 | 586 MB。2 vCPUでは2回目のナビゲーションが2–4倍遅くなる | 同上 | confirmed |
| 同 アイドル時 | 既定idle-timeout(1h)では435–597 MB常駐。--idle-timeout 5000 なら切断5秒後に143 MB | 同上 | confirmed |
| Browserless 推奨スペック | 軽量(開発)で2コア/4GB/同時5–10。J4125+8GBでは「軽量」ギリギリ | https://docs.browserless.io/enterprise/docker/enterprise-image | confirmed |
| Browserless 落とし穴 | Docker既定shm 64MBだとChromeが負荷時にクラッシュ。shm_size: 2g 必須 | https://docs.browserless.io/enterprise/open-source | confirmed |
| playwright-vnc 1ブラウザ | ~1–2 GB RAM/ブラウザ（3ブラウザ構成のcompose同梱） | https://github.com/DmitriyG228/playwright-vnc | confirmed（README記載値） |
| Playwright MCP 共有モード | 意図的に1セッション共有なら --shared-browser-context、独立なら --isolated。既定(永続プロファイル)は2クライアント目が「Browser is already in use」で失敗 | Nodeflare記事 | confirmed |
| root実行 | Chromiumサンドボックスが起動失敗（--no-sandbox か専用ユーザーが必要） | Nodeflare記事 | confirmed |

### 3. 導入手順（パターン）

- 共有ブラウザ: Browserless は docker run ghcr.io/browserless/chromium + TOKEN + CONCURRENT + shm_size 2g（公式docs、2026-11-30取得、confirmed）。MCPで使うなら @playwright/mcp を --headless --isolated --port 8931 --host 0.0.0.0 --idle-timeout 付きでHTTPホスト（Nodeflare記事、confirmed）。
- プール方式: playwright-vnc の /api/acquire・/api/release で各エージェントがブラウザを排他借り出し、空きが無ければ自動作成（README、confirmed）。
- 個別サンドボックスとの併用: 「各ペルソナ個別コンテナ（現行Nous構成）は維持し、ブラウザだけ共有サービスとして別コンテナでHTTP/MCP提供」。r/AI_Agents のサンドボックス比較スレで「DockerでFS分離+シークレットはコンテナ外プロキシから注入+egress許可リスト」が複数者から繰り返し提案（https://reddit.com/r/AI_Agents/comments/1xjb50k/、投稿2026-10-30、confirmed・複数意見）。
- 共有ディレクトリ: 明確なOSS実装の言及は本チャネルでは未確認（⚠️未確認）。同スレでは「repoを読み書きマウントするがホスト側からはそのworktreeでgitを実行しない」「read-onlyマウント+ホスト側で差分レビュー」が複数者の慣行（同スレ、confirmed）。

### 4. 落とし穴

- 症状: Chromeが負荷下でクラッシュ → 原因: Docker既定shm 64MB → 対処: shm_size 2g → 出典: https://docs.browserless.io/enterprise/open-source （confirmed）
- 症状: クライアント消失後もメモリが数百MB残る → 原因: --idle-timeout既定1時間 → 対処: 短いidle-timeout（再起動は1秒未満） → 出典: Nodeflare記事 2026-10-21（confirmed）
- 症状: 2クライアント目が「Browser is already in use」 → 原因: 既定の永続プロファイルモード → 対処: --isolated（ログイン維持は --storage-state state.json） → 出典: Nodeflare記事（confirmed）
- 症状: 4コア機で4セッション並行が遅い → 原因: CPU不足（2–4 vCPUで2–4倍遅延を実測） → 対処: 同時セッション数を絞る → 出典: Nodeflare記事（confirmed。DS920+自体での実測は⚠️未確認）
- 症状: docker.sockをエージェントコンテナにマウントすると実質root権限 → 原因: 特権コンテナ起動でホストFSをマウント可能 → 対処: 使い捨てネストデーモン/リモートビルダー → 出典: https://reddit.com/r/AI_Agents/comments/1xjb50k/ u/Full_Tooth_a コメント（confirmed、単一意見）

## (2) 共通Wiki（更新者記録・エージェントコメント可）

### 1. 候補

| 名称 | URL | 種別 | 日付 | 確度 |
|---|---|---|---|---|
| BookStack | https://reddit.com/r/selfhosted/comments/1vwlxcm/ | セルフホストWiki。作者ssddanbrown本人がAIエージェント用途スレで回答 | 投稿 2026-08-23 | confirmed（スレ+コメント直接取得） |
| Outline | 同上 | セルフホストWiki。MCPサーバーあり | 同上 | confirmed |
| Docmost | https://docmost.com/docs/user-guide/api | セルフホストWiki。REST APIはエンタープライズライセンス必須 | ドキュメント確認日 2026-11-30 | confirmed（公式docs直接取得） |
| Wiki.js | https://reddit.com/r/selfhosted/comments/1xn628i/ | v3.0リリース（スコア150、r/selfhosted） | 投稿 2026-11-03 | confirmed（スレURLのみ。本文未取得） |

### 2. 比較・実測値

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| メモリ（アイドル、同一20ページWikiを2 vCPU/8GBで比較） | BookStack 154 MB < Outline 261 MB < Docmost 287 MB | https://www.melonslab.com/guides/confluence-notion-alternatives （Docmost 0.96.0 / Outline 1.11.0 / BookStack 26.09.1、2026-10-14更新） | confirmed（同一次記事・同時並行実測） |
| ピーク時メモリ（API経由で約5req/s×3分の作業） | BookStack 168 MB < Outline 414 MB < Docmost 764 MB | 同上 | confirmed |
| 更新者の記録 | 3製品ともページ履歴（編集者・時刻）を内蔵。Melonslab検証でページ履歴復元もテスト済み | 同上 | confirmed |
| コメント機能 | Docmost「Comments: Add comments to pages」「Resolve Comments」明記（https://docmost.com/docs/ ）。BookStackはページコメントあり。Outlineはページコメントあり | 公式docs+Melonslab検証 | confirmed |
| API for agents | BookStack: 作者曰く「基本的なREST呼び出し」で自動ページ作成/更新可、後方互換性を重視、破壊的変更は更新注意書きに明記。APIスクリプト例: https://codeberg.org/bookstack/api-scripts/ | https://reddit.com/r/selfhosted/comments/1vwlxcm/ 作者コメント | confirmed |
| Docmost API の罠 | REST API はエンタープライズ機能。「The API is an enterprise feature. An active enterprise license is required.」→ 無料セルフホストではエージェント自動化の入口が無い | https://docmost.com/docs/user-guide/api | confirmed |
| Docmost への不信 | 「Docmost - greedy pricing and hiding source code」（スコア293、133コメ）「per-seat pricing」等の批判スレが2026年に複数 | https://reddit.com/r/selfhosted/comments/1uew3ev/ 、https://reddit.com/r/selfhosted/comments/1tyykx2/ | confirmed（スレURL。中身は見出しレベル、単一スレ群の評価） |
| Outline の罠 | 認証プロバイダ（OIDC等）が必須でメール/パスワードログインが無い。OIDC設定で挫折した報告あり。ただしローカルストレージ利用可（S3不要）、Magic Link設定も可 | https://reddit.com/r/selfhosted/comments/1uke0gr/ コメント | confirmed（複数コメント） |
| Wiki.js の現況 | v3.0 リリース（r/selfhosted スコア150、2026-11-03）。「dying project?」という心配スレはあるが愛用者も | https://reddit.com/r/selfhosted/comments/1xn628i/ 、https://reddit.com/r/selfhosted/comments/1u10vfl/ | confirmed（スレURL。v3の詳細本文は未取得 ⚠️未確認） |
| Wiki.js リソース | N100機で~200MB RAM idle（Docker） | https://selfhostwise.com/posts/self-hosted-documentation-platforms-in-2026-wiki.js-vs-bookstack-vs-outline-complete-guide/ （2026-03-25） | confirmed（二次検証ブログ・単一測定） |

### 3. 導入手順（ポイントのみ）

- BookStack: 公式Dockerイメージは無くコミュニティ版（linuxserver等）を使う（https://reddit.com/r/selfhosted/comments/1uke0gr/ コメント、confirmed）。APIトークン発行後、RESTでページ作成/更新。コメントもAPI対象。
- Outline: OIDC前提。MCPサーバーが有志から提供、Claude/Codexで使用した実報告「zero issues」（https://reddit.com/r/selfhosted/comments/1vwlxcm/ u/cjchico コメント、confirmed・単一意見）。

### 4. 落とし穴

- 症状: エージェントがページを構造的に正しいが論理的に誤った場所に配置する → 原因: Outlineの自由なツリー構造（parentDocumentId問題） → 対処: BookStackの固定階層（Shelf/Book/Chapter/Page）なら誤配置自体が表現できない。「3週間後の5回目の更新で問題が顕在化する」 → 出典: https://reddit.com/r/selfhosted/comments/1vwlxcm/ u/InteractionSmall6777 (u/InteractionSmall6778) コメント（confirmed、単一意見だが具体性が高い）
- 症状: Docmostを無料セルフホストで運用するとエージェント自動化の入口が無い → 原因: APIがエンタープライズライセンス必須 → 対処: API必須要件ならDocmostは除外、またはエージェントはUI経由でなくDB/手動で代替（推奨しない） → 出典: https://docmost.com/docs/user-guide/api （confirmed）
- 症状: BookStackでベクトル検索不可 → 原因: 内蔵DB検索のみ、作者の外部ベクトルDBアドオン試作は公式化断念 → 対処: 外部でQdrant同期（NousのWiki自動編纂と相性良） → 出典: https://reddit.com/r/selfhosted/comments/1vwlxcm/ 作者コメント（confirmed）
- 症状: Wikiを選ばずリポジトリ内Markdownで済ませる選択肢もある → 「別Wikiはエージェントが静かに壊せる場所を1つ増やすだけ」という意見（ADR+INDEX+worklog+CI drift検出の実例） → 出典: 同スレ u/eldrugo85 コメント（confirmed、単一意見）

## (3) エージェントが自律判断で日記を書く設計の実例

### 1. 候補

- **agent-journal（zirkelc）** | https://github.com/zirkelc/agent-journal | Claude Codeプラグイン。セッション開始時にフックでINSTRUCTIONS.md（日記規則+プロジェクト/エージェント/セッション値）を注入し、モデルが自発的にマイルストーンごとにMarkdown1ファイル（UTCタイムスタンプ名+frontmatter）を書く。ローカル完結・ネットワーク通信なし | 取得日 2026-11-30 | confirmed（リポジトリREADME直接取得）
- **Context Repositories（Letta）** | https://letta.one/blog/context-repositories/ | gitベースのメモリ。メモリ変更は自動でコミット単位にバージョン管理され、サブエージェントがworktreeごとに並行学習してマージ | 公開 2026-02-12 | confirmed（公式ブログ直接取得）
- **notes.md 慣行（コミュニティ）** | https://reddit.com/r/AI_Agents/comments/1x7cq44/ | 「エージェントがセッション間で決定を忘れる→notesファイルを持たせる」（35コメ） | 投稿 2026-10-16 | confirmed（コメント取得）
- 根なし: 「エージェントに毎晩正直な日記を書かせた」スレは1コメのみで実例として薄い | https://reddit.com/r/AI_Agents/comments/1s9y2dg/ | 投稿 2026-04-01 | confirmed（スレURL、内容薄）

### 2. 設計パターン（実例から）

| パターン | 内容 | 出典 | 確度 |
|---|---|---|---|
| フック注入+自発記録 | セッション開始時に規則をコンテキスト注入し、モデルが聞かれずに記録する。frontmatter（date/project/summary/agent/session_id）でgrep検索可能にする | https://github.com/zirkelc/agent-journal | confirmed |
| run終端での追記+プルーン | 「エージェントがrunの最後にやったこと+未解決事項を追記する」をwrap（終了手順）の一部にする。プルーンも同ステップに含める | https://reddit.com/r/AI_Agents/comments/1x7cq44/ OP+u/RafsInstinct コメント | confirmed（複数意見） |
| 日付付きlessonsファイル | 訂正のたび「日付+教訓+理由」を1行で記録。日付で新古の衝突を解決 | 同スレ u/Unusual-Albatross43 コメント | confirmed（単一意見） |
| 週次バックグラウンド統合 | 全エージェントのlessonsを読み、複数エージェントで繰り返された教訓だけ共有ファイルへ昇格（「dreaming」の簡易版） | 同スレ 同コメント | confirmed（単一意見） |
| gitバージョン管理 | メモリ更新を自動コミット化し、diff監査+複数サブエージェントの並行書き込みをgitマージで解決 | https://letta.one/blog/context-repositories/ | confirmed |

### 3. 落とし穴

- 症状: notes.mdが数百行を超えるとエージェントが全文を読まず黙ってスキップ → 原因: 単一ファイルの肥大化 → 対処: decisions/フォルダに1決定1ファイル+frontmatter（type/status/date）、クエリで検索。status: rejected/superseded で削除せず無効化 → 出典: https://reddit.com/r/AI_Agents/comments/1x7cq44/ u/gimalay コメント（confirmed、単一意見）
- 症状: 数週間前に殺した決定をエージェントが自信満々に引用 → 原因: stale noteが残っている → 対処: プルーンをrun終端の手順に組み込む → 出典: 同スレOPコメント（confirmed）
- 症状: エージェントがAPIキー等を日記に書き込む → 対処: 日記は平文Markdownなので機密除外が必要 → 出典: https://reddit.com/r/AI_Agents/comments/1uvq8kj/ （投稿 2026-07-13、confirmed・スレURL、詳細未取得）
- 症状: dream/pass統合で幻の予定を生成 → 対処: 事実（予定等）は必ず実データ（カレンダー）にクエリさせ、dreamログをソースにしない → 出典: https://reddit.com/r/AI_Agents/comments/1y2nppd/ u/GladVast6499 コメント（confirmed、単一意見）

## (4) メモリ更新忘れ防止の仕組み

### 1. 候補（アプローチ別）

- **バックグラウンド統合（dreaming）方式** | https://reddit.com/r/AI_Agents/comments/1y2nppd/ （スコア44、2026-11-22） | 「エージェントにメモリシステムの存在を意識させず、夜間バッチが統合する」— save_memoryツール型のサボり回避。詳細解説: https://prompt2bot.com/blog/dreaming-background-memory-for-agents | confirmed（スレ+コメント取得。blog本体未取得 ⚠️未確認）
- **強制注入（forced injection）方式** | https://reddit.com/r/AI_Agents/comments/1wjq4vh/ （スコア65、2026-09-18） | セッション開始フックがメモリ索引の1行をコンテキストに投入し、回答前に全文を開かせる。「退屈なストア+強制取得」が結論 | confirmed（コメント取得）
- **決定論的ゲート方式** | 同上+ https://reddit.com/r/AI_Agents/comments/1y2nppd/ u/BudgetWarthog6 コメント | 「Memory remembers. Walls enforce.」— プログラムで検査できる項目（タイムスタンプ、既読要求）はツール/ゲートで強制しメモリに任せない。その種のミスはゼロになったと報告 | confirmed（複数意見）
- **スキーマ検証+書込時リジェクト** | https://reddit.com/r/AI_Agents/comments/1x7cq44/ u/gimalay | フォルダのfrontmatterスキーマを毎書き込み時に検査し、欠損フィールドは書込ターン内でエラー→即修正。typo（status: acceptd）でメモリが黙って消える問題を防ぐ | confirmed（単一意見）
- **プレーンMarkdown wiki** | https://reddit.com/r/AI_Agents/comments/1wjq4vh/ | 12メモリシステム×1,800タスクの比較でMarkdown wikiが首位タイ。「Markdown wikiが最も高精度だが最も高コストで協働に弱い」（OP） | confirmed（OP発言。測定手法の詳細は⚠️未確認）
- 根なし: Tencent製Agent Memory（SQLite、ローカル完結）はスレ有りだが本要件との関係未検証 | https://reddit.com/r/LocalLLaMA/comments/1x50rgo/ （スコア274、2026-10-13） | confirmed（スレURL、本文未取得）

### 2. 比較・実測値

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| ハードチェック vs メモリ | ツールでしか実行できない項目（投稿時刻、最新メッセージ既読）をツール側で強制したら「その種のミスはゼロに」。lessons learnedだけの項目は再発し続けた | https://reddit.com/r/AI_Agents/comments/1y2nppd/ u/BudgetWarthog6（edited） | confirmed（単一実運用者の報告） |
| メモリ更新サボりの実態 | 「ストアには答えがあるのにエージェントが取りに行かない」（willingness failure）は retrieval failure ではなく意思の問題。全メモリシステム共通の課題とされる | https://reddit.com/r/AI_Agents/comments/1wjq4vh/ u/Asly97 ほか | confirmed（複数意見） |
| ルールの伝播 | 圧縮（compaction）後にルールを忘れる→ルールは会話からは絶対に生やさず、指紋（ハッシュ）確認済みのルールファイルから読み、圧縮後に再読込させる | 同 u/BudgetWarthog6 の返答 | confirmed（単一意見） |
| 複数エージェントでの昇格 | 1エージェントのローカルlessonsはローカルに残し、2つ以上のエージェントで持続した教訓のみ共有ファイルへ | https://reddit.com/r/AI_Agents/comments/1x7cq44/ u/Unusual-Albatross43 | confirmed（単一意見） |

### 3. Nousへの示唆（調査者注）

- 既存のNous（MCP 18ツール、Wiki自動編纂あり）は「save型メモリ」自作方式。コミュニティ趨勢は (a) 決定論的ゲートで強制できる物はメモリから外す、(b) 更新はターン終端の固定手順（wrap）に組み込み任意判断にしない、(c) 統合はバックグラウンドで行う、の3点に収斂しつつある（上記3スレ、confirmed・複数出典）。

## (5) エージェント同士の関係値を持つ実装例

### 1. 候補

- **agents-uni/core（@agents-uni/rel）** | https://github.com/agents-uni/core | エージェント社会をYAMLで定義するフレームワーク。関係を「重み付き有向グラフ」（supervises/collaborates/competes/advises/audits）として持ち、各エッジがweight(0-1)を持ち相互作用履歴で進化。v0.2.0+の関係エンジンは trust/authority/affinity の多次元化、イベントソーシング（RelationshipEventで全変更を監査可能）、短期イベント→長期パターン+要約のメモリ化、未宣言の関係を自動発見、昇格/降格（promotionThreshold 80 / demotionThreshold 30）付き | 取得日 2026-11-30 | confirmed（リポジトリREADME直接取得）
- **自己申告でない信頼スコア設計（議論）** | https://reddit.com/r/AI_Agents/comments/1wf0cfb/ | 「他エージェントをどう信用させるか」。signed receipt（タスク種別・バージョン・結果・呼び出し回数を署名付きで保存し、スコアはその集計に過ぎない）設計の実務議論 | 投稿 2026-09-13 | confirmed（コメント取得）
- **reputation system for AI agents（要-breakers募集）** | https://reddit.com/r/AI_Agents/comments/1wslr7p/ | レピュテーションシステムの実装スレ（21コメ） | 投稿 2026-09-28 | confirmed（スレURL、コメント本文未取得 ⚠️未確認）

### 2. 設計パターン（実例から）

| パターン | 内容 | 出典 | 確度 |
|---|---|---|---|
| 多次元関係値 | 単一スコアでなく trust/authority/affinity の3次元。イベントソーシングで全変更を監査可能にする | https://github.com/agents-uni/core README | confirmed |
| スコアは署名付き実績の集計 | 「self-reported なものはゲーム可能。orchestratorが観測したscope遵守はゲームできない」。スコアは初回の低リスクジョブ割当（cold-start）限定で使い、実績が貯まったら凍結 | https://reddit.com/r/AI_Agents/comments/1wf0cfb/ u/67bytes OP+u/adeelraza86 | confirmed（複数意見） |
| レシートは不変追記 | 後の検査は既存レコードを書き換えず新レコードとして追加。「次のエージェントが受理した」と「実際に正しかった」を区別する | 同スレ u/iqsmp+OP | confirmed（単一意見） |
| 根なし: 感情的な関係値（好き嫌い等）を持つペルソナ間実装は本チャネルでは未発見（⚠️未確認）。agents-uni/core の affinity が最も近い | - | - | - |

### 3. 落とし穴

- 症状: 上流ステップが黙って挙動変化（silent drift） → 原因: 呼び出しは成功し出力 shape も妥当 → 対処: バージョン/モデルダイジェストのピン留め+依存フィールドへの軽量assertionを毎ホップで実施 → 出典: https://reddit.com/r/AI_Agents/comments/1wf0cfb/ u/iqsmp（confirmed、単一意見）
- 症状: レピュテーションを自己申告にすると game される → 対処: orchestrator観測のscope遵守を証拠にする → 出典: 同スレ（confirmed）

## (6) Celeron NAS（DS920+等）での実測

### 1. RAM増設（実測・多数の報告）

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| DS920+ に16GB増設（計20GB） | 動作報告が複数（Samsung/Crucial CT16G4SFD824A/Timetec 16GB DDR4-2666 Dual Rank）。16GB ramdiskを満杯にして実在確認した報告あり | https://reddit.com/r/synology/comments/xlo6x3/ （スコア71、94コメ、2022-09-23） | confirmed（コメント取得・複数報告） |
| 増設時の注意 | 「dual rank 2666MHzを選ぶ」。1文字違いの後継モデルで動かない例あり | 同スレ u/DocTia, u/CeeMX | confirmed（複数報告） |
| 非公式RAMのリスク | 非公式RAMでクラッシュ+ボリュームがread-only化した報告、HyperBackup破損→Synology純正に戻した報告。Synologyサポートは非公式RAMを理由にサポート拒否する傾向 | 同スレ u/Reave1, u/thegab_； https://reddit.com/r/synology/comments/1nhxkls/ u/Rubenel | confirmed（複数報告だが因果は単一意見） |
| スワップ判定法 | リソースモニタでスワップin/outが発生していたら増設。DS918+でバックアップ中にスワップ→応答性悪化、RAM倍増で解消 | 同スレ u/jijijaco | confirmed（単一意見） |

### 2. ストレージ/速度

| 条件 | 結果 | 出典 | 確度 | 日付 |
|---|---|---|---|---|
| NVMe SSDキャッシュ/docker置き | 「dockerスタックをSSDボリュームに置くのが最も効果的」（cacheより大きな差）。Docker用SSDボリューム化で「劇的な差」 | https://reddit.com/r/synology/comments/1nhxkls/ u/raised_on_the_dairy, u/oriddlero（2025-09-15） | confirmed（複数意見） | 2025-09 |
| J4125でのメディアインデックス等 | DSMのメディアインデックスがCPU100%張り付きでPi-holeすら併存不可だった実例（これは2021年・DSM6時代の報告） | https://davejansen.com/synology-ds920plus-first-impressions/ （2021-07-20） | confirmed（一次ブログ） | 2021-07 |
| J4125→N100移行 | 「J4125で動くが物足りない。N100で十分かは意見が割れる。i5でいいのでは」という価格比較議論。決定打なし | https://reddit.com/r/homelab/comments/1mdjg4q/ （2025-07-30） | confirmed（コメント取得） | 2025-07 |
| コンテナ負荷の目安 | J4125クラス（DS720+）で40以上のコンテナを数年運用した報告あり | https://reddit.com/r/synology/comments/1nhxkls/ u/johnsonwhl | confirmed（単一意見） | 2025-09 |

### 3. 落とし穴

- 症状: ファイルシステム破損/バックアップ破損 → 原因: 非公式RAM（動作はするが信頼性なし） → 対処: 重要データなら純正モジュールか、計算処理を別マシン（N100ミニPC等）へオフロード → 出典: https://reddit.com/r/synology/comments/xlo6x3/ u/thegab_ ほか（confirmed・複数意見）
- 症状: バックアップ/転送中に応答性が悪化 → 原因: スワップ発生（4GBだとキャッシュが削られる） → 対処: RAM増設。スワップ使用率を監視指標にする → 出典: 同スレ u/jijijaco（confirmed、単一意見）
- 症状: DS920+単体でAI系の重い処理は非現実的 → 原因: J4125のCPU性能（VMMのVMも「super slow」） → 対処: NASはデータ層に専念させ計算は別boxへ（複数報告者が同じ結論に到達） → 出典: https://reddit.com/r/synology/comments/1nhxkls/ OP「End game is to do the same...」ほか（confirmed・複数意見）

Celeron NAS（DS920+等）での実測

### 1. RAM増設（実測・多数の報告）

| 条件 | 結果 | 出典 | 確度 |
|---|---|---|---|
| DS920+ に16GB増設（計20GB） | 動作報告が複数（Samsung/Crucial CT16G4SFD824A/Timetec 16GB DDR4-2666 Dual Rank）。16GB ramdiskを満杯にして実在確認した報告あり | https://reddit.com/r/synology/comments/xlo6x3/ （スコア71、94コメ、2022-09-23） | confirmed（コメント取得・複数報告） |
| 増設時の注意 | 「dual rank 2666MHzを選ぶ」。1文字違いの後継モデルで動かない例あり | 同スレ u/DocTia, u/CeeMX | confirmed（複数報告） |
| 非公式RAMのリスク | 非公式RAMでクラッシュ+ボリュームがread-only化した報告、HyperBackup破損→Synology純正に戻した報告。Synologyサポートは非公式RAMを理由にサポート拒否する傾向 | 同スレ u/Reave1, u/thegab_； https://reddit.com/r/synology/comments/1nhxkls/ u/Rubenel | confirmed（複数報告だが因果は単一意見） |
| スワップ判定法 | リソースモニタでスワップin/outが発生していたら増設。DS918+でバックアップ中にスワップ→応答性悪化、RAM倍増で解消 | 同スレ u/jijijaco | confirmed（単一意見） |

### 2. ストレージ/速度

| 条件 | 結果 | 出典 | 確度 | 日付 |
|---|---|---|---|---|
| NVMe SSDキャッシュ/docker置き | 「dockerスタックをSSDボリュームに置くのが最も効果的」（cacheより大きな差）。Docker用SSDボリューム化で「劇的な差」 | https://reddit.com/r/synology/comments/1nhxkls/ u/raised_on_the_dairy, u/oriddlero（2025-09-15） | confirmed（複数意見） | 2025-09 |
| J4125でのメディアインデックス等 | DSMのメディアインデックスがCPU100%張り付きでPi-holeすら併存不可だった実例（これは2021年・DSM6時代の報告） | https://davejansen.com/synology-ds920plus-first-impressions/ （2021-07-20） | confirmed（一次ブログ） | 2021-07 |
| J4125→N100移行 | 「J4125で動くが物足りない。N100で十分かは意見が割れる。i5でいいのでは」という価格比較議論。決定打なし | https://reddit.com/r/homelab/comments/1mdjg4q/ （2025-07-30） | confirmed（コメント取得） | 2025-07 |
| コンテナ負荷の目安 | J4125クラス（DS720+）で40以上のコンテナを数年運用した報告あり | https://reddit.com/r/synology/comments/1nhxkls/ u/johnsonwhl | confirmed（単一意見） | 2025-09 |

### 3. 落とし穴

- 症状: ファイルシステム破損/バックアップ破損 → 原因: 非公式RAM（動作はするが信頼性なし） → 対処: 重要データなら純正モジュールか、計算処理を別マシン（N100ミニPC等）へオフロード → 出典: https://reddit.com/r/synology/comments/xlo6x3/ u/thegab_ ほか（confirmed・複数意見）
- 症状: バックアップ/転送中に応答性が悪化 → 原因: スワップ発生（4GBだとキャッシュが削られる） → 対処: RAM増設。スワップ使用率を監視指標にする → 出典: 同スレ u/jijijaco（confirmed、単一意見）
- 症状: DS920+単体でAI系の重い処理は非現実的 → 原因: J4125のCPU性能（VMMのVMも「super slow」） → 対処: NASはデータ層に専念させ計算は別boxへ（複数報告者が同じ結論に到達） → 出典: https://reddit.com/r/synology/comments/1nhxkls/ OP「End game is to do the same...」ほか（confirmed・複数意見）

## 穴の地図（未解決・取れなかったもの）

- DS920+ 実機での Docker コンテナ実測値（メモリ使用量・体感速度）は⚠️未確認。J4125+N100比較スレはあるがエージェントワークロードの実測は本チャネルでは未発見（検索3クエリで0件）
- 共有開発ディレクトリの専用OSS（複数エージェントで1ディレクトリを共有する仕組み単体）は⚠️未確認。コミュニティは bind mount + git ワークフローで代行
- Wiki.js v3 の詳細仕様（API・コメント機能）は⚠️未確認。v3.0リリーススレ本文を未取得
- 感情的な関係値（好き嫌い・信頼の感情面）を持つペルソナ間実装は⚠️未確認。agents-uni/core の affinity が最接近
- Tencent Agent Memory（SQLite）はスレ自体は高評価（274pt）だが内容未検証 ⚠️未確認
- Melonslab/SelfHostWise は二次検証ブログだが、Melonslab は同一サーバーでの同時並行実測で手法が明示されたため一次測定に準ずる扱いとした

## 出典一覧（全行 日付付き）

1. https://docs.browserless.io/enterprise/open-source — Browserless OSS版公式docs（取得 2026-11-30）confirmed
2. https://docs.browserless.io/enterprise/docker/enterprise-image — 同 推奨スペック（取得 2026-11-30）confirmed
3. https://nodeflare.tech/blog/host-playwright-mcp-server-remotely — Playwright MCPホスティング実測（2026-10-21公開、取得 2026-11-30）confirmed
4. https://github.com/DmitriyG228/playwright-vnc — ブラウザプール（取得 2026-11-30）confirmed
5. https://reddit.com/r/AI_Agents/comments/1xjb50k/ — サンドボックス比較スレ（投稿 2026-10-30、コメント取得 2026-11-30）confirmed
6. https://reddit.com/r/selfhosted/comments/1xcbnjq/ — 17エージェントの権限テスト（投稿 2026-10-22、コメント取得 2026-11-30）confirmed
7. https://reddit.com/r/selfhosted/comments/1vwlxcm/ — AIエージェント用Wiki比較スレ・BookStack作者回答（投稿 2026-08-23、コメント取得 2026-11-30）confirmed
8. https://reddit.com/r/selfhosted/comments/1uke0gr/ — Docmost/Outline/BookStack導入比較（投稿 2026-07-01、コメント取得 2026-11-30）confirmed
9. https://docmost.com/docs/user-guide-api（正: https://docmost.com/docs/user-guide/api ）— Docmost APIはエンタープライズ必須（取得 2026-11-30）confirmed
10. https://www.melonslab.com/guides/confluence-notion-alternatives — 3製品同時実測（2026-10-14更新、全文取得 2026-11-30）confirmed
11. https://selfhostwise.com/posts/self-hosted-documentation-platforms-in-2026-wiki.js-vs-bookstack-vs-outline-complete-guide/ — N100実測（2026-03-25）confirmed（二次）
12. https://www.ssdnodes.com/learn/bookstack-wiki-js-outline — 3製品比較（2026-11-24）confirmed（二次、capability比較）
13. https://reddit.com/r/selfhosted/comments/1xn628i/ — Wiki.js 3.0リリーススレ（投稿 2026-11-03）confirmed（本文未取得）
14. https://reddit.com/r/selfhosted/comments/1uew3ev/ 、https://reddit.com/r/selfhosted/comments/1tyykx2/ — Docmost批判スレ（2026-06〜08）confirmed（見出しのみ）
15. https://github.com/zirkelc/agent-journal — フック注入型日記プラグイン（取得 2026-11-30）confirmed
16. https://letta.one/blog/context-repositories/ — gitベースメモリ（2026-02-12公開）confirmed
17. https://reddit.com/r/AI_Agents/comments/1x7cq44/ — notes.md運用スレ（投稿 2026-10-16、コメント取得 2026-11-30）confirmed
18. https://reddit.com/r/AI_Agents/comments/1y2nppd/ — background dreaming（投稿 2026-11-22、コメント取得 2026-11-30）confirmed
19. https://reddit.com/r/AI_Agents/comments/1wjq4vh/ — 12メモリシステム比較（投稿 2026-09-18、コメント取得 2026-11-30）confirmed
20. https://reddit.com/r/AI_Agents/comments/1uvq8kj/ — 日記とAPIキー漏洩（投稿 2026-07-13）confirmed（本文未取得）
21. https://github.com/agents-uni/core — 関係エンジン（取得 2026-11-30）confirmed
22. https://reddit.com/r/AI_Agents/comments/1wf0cfb/ — エージェント間の信頼スコア（投稿 2026-09-13、コメント取得 2026-11-30）confirmed
23. https://reddit.com/r/AI_Agents/comments/1wslr7p/ — reputation system（投稿 2026-09-28）confirmed（コメント未取得）
24. https://reddit.com/r/synology/comments/xlo6x3/ — DS920+ RAM増設スレ（投稿 2022-09-23、コメント取得 2026-11-30）confirmed
25. https://reddit.com/r/synology/comments/1nhxkls/ — DS920+ RAM増設・SSD活用（投稿 2025-09-15、コメント取得 2026-11-30）confirmed
26. https://reddit.com/r/homelab/comments/1mdjg4q/ — J4125→N100比較（投稿 2025-07-30、コメント取得 2026-11-30）confirmed
27. https://davejansen.com/synology-ds920plus-first-impressions/ — DS920+実使用レビュー（2021-07-20）confirmed（一次ブログ）
28. https://reddit.com/r/LocalLLaMA/comments/1x50rgo/ — Tencent Agent Memory（投稿 2026-10-13）confirmed（本文未取得）







