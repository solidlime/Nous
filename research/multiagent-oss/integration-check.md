# Wiki.js 統合の穴埋め調査（integration-check）

調査日: 2026-11-30 / 担当: ヘルタ人形#042
確度: confirmed=一次資料の本文・ソース実体を直接確認（出典URL+日付+バージョン付き）/ ⚠️未確認=調査したが取得できず
対象: Nousカード161（Wiki.js導入+Nous自動編纂+Qdrant維持、共有sandbox=現行manager共有化、DS920+ RAM 24GB前提）
採用判断: 正本の構築計画書は、作者を識別できる **案B（v3.6.1 / エージェント別PAT / PostgreSQL 17+）** を採る。以下は版別の調査記録であり、v2の検証候補や案Aを採用手順として扱わない。Dockerイメージの版とv3の履歴APIはG1で確認する。

## 結論

- Wiki.js の公開APIは **GraphQLのみ（v2）**。エンドポイント `/graphql`、Bearerトークン認証。v3はREST（`/_api`）+ MCP（`/_mcp`）も備える。confirmed
- **v2.x のAPIキーにrun-as/ユーザー指定は存在しない**。APIキー要求は実装上 `{ id:1, name:'API', email:'api@localhost' }` にハードコードされ、権限はキーに紐付けたグループから供給される。→ v2 API経由の編集は履歴作者が全員「API (id 1)」になる。confirmed（ソース実体）
- v3（scarlett）は **PAT（personal access token）がオーナーユーザーとして振る舞い**、編集者の帰属が解決される。システムAPIキーはv2同様ユーザー無し。confirmed（ソース実体）
- 組込コメントは v2 GraphQL で query `comments` + mutation `createComment/updateComment/deleteComment`（createはレート制限 1回/15秒）→ **エージェントから呼び出し可**。confirmed
- 差分同期は `updatedAt`（Page型, confirmed）+ `pageHistoryById`（PageHistory型, confirmed）で可能。ただし **削除は履歴に載らない**（actionType は initial/edit/move のみ）→ 削除検出は `pages.list` スナップショット差分で行う。confirmed
- DB: v2.x は PostgreSQL推奨、MySQL/MariaDB/MSSQL/SQLite も可（SQLiteは本番非推奨）。**3.x は Postgres 17+ のみ**。confirmed
- バージョン注意: **Wiki.js 3.6.1 が 2026-11-23 に stable リリース済み**（GitHub releases, prerelease: false）。docs の Requirements ページは「3.xは今後」と書いたまま未更新（公式docs内の矛盾を確認）

## カバレッジ

| チャネル | 実施 | ヒット | 備考 |
|---|---|---|---|
| docs.requarks.io（公式docs） | 実施 | 2ページ直接取得 | dev/api, install/requirements |
| GitHub リポジトリ実体（sparse clone） | 実施 | vega(v2) 05fe495 2025-11-16 / scarlett(v3) 33d88e8 2026-11-29 | スキーマ+モデル+認証コードを読んだ |
| api.github.com（branches/releases） | 実施 | 2クエリ | v3.6.1 の日付確認 |
| steel-browser compose 再取得 | 実施 | 1件 | raw docker-compose.yml, 2026-11-30 |
| gh CLI | 未実施 | - | 本環境に無い（実測）。未認証 GitHub API + clone で代替 |

## 1. GraphQL API（v2 / vegaブランチ実体）

- エンドポイント `/graphql`、`Authorization: Bearer <token>`。API Access機能は v2.2+。（https://docs.requarks.io/dev/api, 取得2026-11-30, confirmed）
- トークンは管理画面の API Access で発行。権限は**キーに紐付けたグループの permissions** で決まる（docs: "permission scopes"）。
- キーの実体は JWT（claims: `{ api: keyId, grp: groupIds }`、RS256）。（vega: `server/models/apiKeys.mjs`, confirmed）
- 認証処理で APIキー要求のユーザーは固定値: `req.user = { id: 1, email: 'api@localhost', name: 'API', permissions: <grpから供給>, ... }`。**ユーザー指定・run-as の仕組みなし**。（vega: `server/core/auth.mjs` L179-204, confirmed）

## 2. 履歴作者とエージェント帰属

| バージョン | 作者帰属 | 根拠 | 確度 |
|---|---|---|---|
| v2.x | APIキー編集は全て「API (id 1)」。エージェント個別の帰属は不可。代替: エージェントごとにローカルユーザーを作りJWTログインするか、コメントの guestName / 本文に名前を入れる | vega: server/core/auth.mjs L179-204 | confirmed |
| v3.x | PAT は「its owner acting through the API」＝オーナーとして記録される。PATはpages/assets/comments等のスコープカテゴリ制限付き（admin領域には到達不可）。システムAPIキーはユーザー無し | scarlett: backend/helpers/requester.ts, backend/models/personalTokens.ts | confirmed |

- Page の authorId/creatorId でフィルタ可能（vega: server/graph/resolvers/page.mjs, confirmed）。

## 3. コメント API

- v2 GraphQL（vega: server/graph/schemas/comment.graphql, confirmed）:
  - query: `comments(locale, path): [CommentPost]!` / `commentById(id)`
  - mutation: `createComment(pageId, replyTo, content, guestName, guestEmail)` — **@rateLimit(limit:1, duration:15)** / `updateComment` / `deleteComment`
  - CommentPost: { id, content, render, authorId, authorName, authorEmail, authorIP, createdAt, updatedAt }
  - エラー系 8xxx（CommentPostForbidden 等）→ 権限で拒否され得る（docs.requarks.io/dev/api, confirmed）
- v3 REST（scarlett: backend/api/comments.ts, confirmed）: GET（サイト/ページ単位のリスト）, POST作成, PUT編集, DELETE, 注釈(annotation)操作, resolve。PATスコープカテゴリに `comments` が存在。MCPサーフェス `/_mcp` はスコープ `mcp` が必要で read-only に絞るスイッチあり。

## 4. 差分同期・削除検出

- Page型に `createdAt` / `updatedAt`（vega: server/graph/schemas/page.graphql, confirmed）。pages.single の例で updatedAt を取得可能（docs, confirmed）。
- `pageHistoryById(id): PageHistoryResult` → trail: [{ versionId, versionDate, authorId, authorName, actionType, valueBefore, valueAfter }]（vega: schema + server/models/pageHistory.mjs, confirmed）
- **actionType は initial / edit / move のみ。削除イベントは履歴に存在しない** → 削除検出は `pages.list` の定期スナップショットとの差分（消えたid）で行う設計が必要（推論だが、履歴型にdeleteが無いこと自体はconfirmed）
- ⚠️未確認: v3 の pages REST API の revisions 取得系の詳細（backend/api/pages.ts は未精読）

## 5. 対応DB

| バージョン | 対応 | 出典 | 確度 |
|---|---|---|---|
| v2.x | PostgreSQL 9.5+（推奨, pg_trgm必要）/ MySQL / MariaDB / MS SQL Server / SQLite（本番非推奨） | https://docs.requarks.io/install/requirements （取得2026-11-30） | confirmed |
| v2→v3 | 「MySQL, MariaDB, MS SQL Server, SQLite は次のメジャーバージョンではサポートされない。移行用 export+import ツールを用意」と公式明記 | 同上 | confirmed |
| v3 | Postgres のみ。drizzle-orm/node-postgres 固定、「17 is the minimum」 | scarlett: backend/core/db.ts | confirmed |

## 6. バージョン状況（要配信）

- GitHub releases: **3.6.1 (2026-11-23, prerelease:false)**, 3.6.0 (11-22), 3.5.0 (11-20), 3.4.0 (11-15)。（https://api.github.com/repos/Requarks/wiki/releases, 取得2026-11-30, confirmed）
- リリース間隔が数日単位＝変更が速い。docs の Requirements（「3.xは将来」）は releases と矛盾、docsが遅れている。
- ⚠️未確認: Docker タグ `requarks/wiki:latest` が現時点で 2.x と 3.x のどちらを指すか（S1で `docker pull` 後のバージョン確認を推奨）

## 7. 調査時の疎通候補（v2の比較検証、採用手順ではない）

本線のS1は計画書G1に従ってv3のREST・PAT・作者・コメント・DB復元を試験する。以下のv2手順は比較調査として残し、先にv2を導入する工程は設けない。

1. **APIキー疎通**: v2 コンテナ + Postgres を起動 → 管理画面でAPIキー発行（グループ: pages read/write + comments）→ `curl -H "Authorization: Bearer …" /graphql` で `pages{list}` と `pages.single{updatedAt}`
2. **作者帰属の実測**: APIキーでページ更新 → `pageHistoryById` の authorName が "API" になることを確認（= 帰属が必要なら v3 PAT かローカルユーザー+JWTログインに切り替える判断材料）
3. **コメント疎通**: `comments(locale,path)` → `createComment`。レート制限 1/15秒 を確認（連投テストは15秒空け）
4. **差分同期**: `pages.list` スナップショットを保存 → 手動UI編集後に updatedAt 差分検出、ページ削除後にリスト欠落検出
5. **steel-browser**: `docker pull ghcr.io/steel-dev/steel-browser-api:latest`（DS920+はamd64）→ compose起動 → `/v1/health` が200

## 8. 最小接続案

**案A（不採用：作者の識別要件を満たさない）**: Wiki.js v2.5.x + Postgres コンテナ1本 + APIキー1本（グループ権限で絞る）。GraphQLでpages CRUDとcommentsは使えるが、編集作者が全員「API」になるため、本計画には使わない。
**案B（採用本線、G1で実証）**: Wiki.js v3.6.1 + Postgres 17+。エージェントごとにPAT発行（pages+commentsスコープ）→ 履歴・コメント作者がエージェント本人になる。REST+MCPが使える。リリースから日が浅いため、イメージの版とAPI契約を固定する。
→ 共通: DB は最初から Postgres（v3移行パスが公式に用意されている）。SQLite は 3.x で死ぬため選ばない。

## 9. 副題: steel-browser（既存根拠の確認のみ）

- ライセンス Apache-2.0: 既存根拠あり（README, github.md 調査 2026-11-29, confirmed済み）→ 追加調査不要
- docker-compose 同梱・依存は api+ui の2サービスのみ（DB/Redis等なし）: compose 再取得 2026-11-30 で再確認（confirmed）
- amd64イメージ: **⚠️未確認**。compose に platform 指定なし、manifest は未検証。S1 の docker pull で確認すること
- 最低依存: 上記の通り api + ui + ボリューム2つ（logs/exports）。既存の「compose同梱」記述より具体化

## 10. 出典一覧

1. https://docs.requarks.io/dev/api （取得 2026-11-30, Wiki.js 2.x時点のdocs）
2. https://docs.requarks.io/install/requirements （取得 2026-11-30）
3. https://github.com/Requarks/wiki/tree/vega — v2 stable ブランチ（05fe495, 2025-11-16）: server/graph/schemas/comment.graphql, page.graphql, server/core/auth.mjs, server/models/apiKeys.mjs, pageHistory.mjs（sparse clone で直接読取 2026-11-30）
4. https://github.com/Requarks/wiki/tree/scarlett — v3 開発ブランチ（33d88e8, 2026-11-29）: backend/api/comments.ts, backend/models/personalTokens.ts, backend/helpers/requester.ts, backend/models/apiKeys.ts, backend/core/db.ts（同上）
5. https://api.github.com/repos/Requarks/wiki/releases （取得 2026-11-30）
6. https://raw.githubusercontent.com/steel-dev/steel-browser/main/docker-compose.yml （取得 2026-11-30）

