# ADR-004: アバターを Live2D風（LangCore エンジン）へ移行し AGPL-3.0-only とする

- 日付: 2026-12-19
- 状態: 採用
- 関連: `THIRD_PARTY_NOTICES`、`README.md`、`マルチエージェント環境 構築計画書.md`

## 背景

Nous WebUI のアバターは旧 VRM 実装（`nous/api/http/routers/chat/avatar_models.py`・`prototype/vrm-avatar`）を持っていたが、
画面から読む導線が無く、3D 表示には three.js を要する。一方で要件は「1枚絵から Live2D 風に表示し、感情・発話に応じて動かす」ことで、
既存の静止画 7 枚（`assets/char-*.webp`）から始められる軽量な描画基盤が要る。

外部の描画エンジンとして Misakago/langcore-live2d-studio（AGPL-3.0-only、pinned commit
`862be4da95f6ff88416370db070e20014f9efa2e`）の利用を検討した。このエンジンは単一絵からの Live2D 風表示に必要な
リグ・変形・口パクを備える。

## 決定

- **LangCore Live2D Studio の描画エンジンを vendor し、vanilla JS ステージで使う。** 対象は `src/engine/**` の必要ファイル＋型＋
  `src/characters/parseRig.ts` 等で、M1-B で `nous/api/http/static-next/vendor/langcore/` に配置済み。
- **ライセンスを MIT から AGPL-3.0-only に変更した。** `LICENSE` を AGPL-3.0-only の正式全文に差し替え、`README.md` と
  `THIRD_PARTY_NOTICES` を追随させた。
- **旧 VRM 実装を削除した。** `avatar_models.py`、`prototype/vrm-avatar/`、関連テスト、旧 HTTP 経路、計器・stub の残参照を消す。

## 理由

1. **1枚絵＋Live2D 風表示の要件**を満たすため。既存パックの表示＋JSON manifest で始め、撮影やリグ生成を待たずに動かせる。
2. **iframe 埋め込みは不可**。Nous のレスポンスは `X-Frame-Options: DENY` と `frame-ancestors 'none'` を返すため、
   外部エンジンを iframe で隔離して読み込む構成を採れない。よって描画エンジンを vendor して同一オリジンの vanilla JS ステージで動かす。
3. **MediaPipe face tracking は不可**。CSP と `Permissions-Policy: camera=(), microphone=()` によりカメラ・マイクを使えないため、
   顔追従機能は捨てる。
4. **AGPL 互換**。LangCore エンジンは AGPL-3.0-only であり、vendor して配布する以上、Nous 全体を AGPL-3.0-only にする必要がある。

## 帰結

- 2026-12-19 より前に配布された MIT のコピーには遡及しない（既存コピーは MIT のまま利用できる）。
- 対応ソースコードは public リポジトリ（この Nous リポジトリ）で公開する。
- ベンダリングは無改造を原則とし、`VENDOR.json` で pinned SHA（`862be4da95f6ff88416370db070e20014f9efa2e`）を管理する。
- 同梱の Live2D モデル素材（`src/characters/public` 等、CC BY-NC-ND 4.0）は一切取り込まない。
- 顔追従（カメラ・マイク入力）は提供しない。
- ネットワーク越しの利用者に Corresponding Source を提示するため、media タブのアバターステージにソースリポジトリ（https://github.com/solidlime/Nous ）への恒久リンク「ソースコード (AGPL-3.0)」を常設済み（AGPL §13 対応）。

## 実装の分割

- **M1-A（本改訂）**: 旧 VRM 削除＋ライセンス変更（AGPL-3.0-only）＋法務（`LICENSE`・`THIRD_PARTY_NOTICES`・本 ADR）＋ドキュメント追随。
- **M1-B（実装済み・デプロイ済み）**: vendor（`nous/api/http/static-next/vendor/langcore/`＋`VENDOR.json`）＋ manifest API ＋ media タブのステージ＋ステージ内に AGPL §13 のソース提示リンク。
- **M1.5（実装済み）**: 口パク。`AnalyserNode` は data: URL の `<audio>` で `createMediaElementSource` に繋ぐとブラウザ次第で無音になるため採らず、サーバーが返す WAV の振幅エンベロープを `audio.currentTime` で引く方式にした。
- **M2（実装済み）**: 1枚絵からのアバター生成。Gemini キー未設定環境では生成 UI を出さない。

## 参照

- LangCore Live2D Studio: https://github.com/Misakago/langcore-live2d-studio （commit `862be4da95f6ff88416370db070e20014f9efa2e`）
- GNU AGPL-3.0: https://www.gnu.org/licenses/agpl-3.0.txt
