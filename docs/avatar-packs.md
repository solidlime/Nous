# アバターパック

Live2D 風アバターの描画に使うリグと画像を、ペルソナごとのディレクトリに手動配置する。

## 保存先

```
{data_root}/persona/{persona}/media/avatar/
├── rig.json
└── parts/
    ├── body.png
    └── face.webp
```

- `rig.json` — LangCore rig schema 2 形式の JSON。`GET /api/chat/{persona}/avatar/manifest` がそのまま `rig` として返す
- 画像 — PNG または WebP のみ。`GET /api/chat/{persona}/avatar/files/{path}` で配信する（`parts/...` などの相対パス）
- `rig.json` が無い場合、manifest は 404 を返し、クライアントは既存の静止画フォールバック表示を使う

## 注意

- `rig.json` とファイル配信の両方で、symlink によるパック外への脱出は拒否される
- パック外を指すパス、PNG/WebP 以外の拡張子は配信されない
- 認証は既存の chat 系エンドポイントと同じ（strict モードでは未認証は 401）
- レスポンスは `Cache-Control: private, no-cache`（認証付きのため共有キャッシュ禁止）

## 生成（M2）

1 枚絵から Live2D 風アバターパック（8 パーツ PNG + `rig.json`）を生成する。
Google API キー（`NOUS_GOOGLE_API_KEY`）と Pillow が必要。

### エンドポイント

- `GET /api/chat/{persona}/avatar/generate` — `{"available": bool, "model": "gemini-nano-banana-3"}` を返す
- `POST /api/chat/{persona}/avatar/generate` — multipart `file`（PNG / JPEG / WebP、10MB 以下、最短辺 256px 以上）。
  202 `{"job_id": "..."}` を返し、バックグラウンドで 6 レイヤー（body / face_base / eyes_open / eyes_closed /
  mouth_closed / mouth_lip_open）を生成・補正・分割して保存する。同時実行はペルソナごとに 1 ジョブ（実行中は 409）
- `GET /api/chat/{persona}/avatar/generate/{job_id}` — `{"job_id", "status": "queued|running|done|failed", "step", "total": 6, "error"}`。
  ジョブは完了後 600 秒（最大 50 件）で GC される

エラー: 400（画像なし・空・小さすぎ・画像として不正）、413（10MB 超）、415（非対応形式・アニメーション）、
409（実行中）、503（API キー未設定）、404（persona / job 不明）。

### 保存先と世代管理

- 生成物は `parts/gen-<job_id 先頭8文字>-<part>.png` と `rig.json`（schema 2、`modelName: "nous-generated-nb3"`）
- `rig.json` は一時ファイル経由で原子的に置換する
- パーツは新世代と前世代の 1 つ前まで保持し、それより古い `gen-*.png` は削除する
- 作業用の `.gen-*` / `.rig-*.tmp` はドット始まりのため `/avatar/files/` からは配信されない（400）

## 口パク（M1.5）

読み上げ再生中、サーバーが返す WAV（`audio_base64`）から 60fps の振幅エンベロープを作り、
`audio.currentTime` に合わせて `ParamMouthOpenY` を駆動する。`audio_base64` が無い・解析不能・`audio_url` のみのときは従来の sin 波フォールバック。
実装は `nous/api/http/static-next/lib/lipsync.js`（メディアタブ削除に伴い現在は未使用。会話タブは本文駆動の口パクのみ）。

メディアタブは削除され、アバター表示は会話タブに移った。会話タブでは TTS を使わず、`text_delta` の文字数に応じて `nous/api/http/static-next/lib/textlipsync.js` の `createTextMouth()` が 400ms で減衰する開き具合を作り、`ParamMouthOpenY` を駆動する。アバター生成 UI は会話タブのステージ内（後述）に置く。

## 会話タブのステージとステータス HUD（#331）

- 会話タブは `.chat-body` の左にアバターステージ（`figure.avatar-stage`、デスクトップ幅 300px・高さ一杯）、
  右にメッセージ列（`.msgs`）を置く。640px 以下ではステージが上部 126px の横帯（`order:-1`）に畳まれる。
- ステータス HUD（`.avatar-status`）は `GET /api/v2/overview/{persona}` の `context.emotion` /
  `context.emotion_intensity` と `stats.fatigue` / `stats.warmth` / `stats.heart_rate` / `stats.pain` を表示する。
  値の変化時はバー幅・数値カウントアップ・フラッシュ・差分の浮遊（+6 等）で演出し、
  `prefers-reduced-motion: reduce` では演出なしで即時反映する。
- ヘッダの「アバター」トグル（`.avatar-toggle`）で表示／非表示を切り替え、`localStorage` の `nous.avatar`
  （`0` / `1`、初期値は表示）に保存する。非表示時はステージ・HUD・生成 UI をまとめて隠す。
- アバター生成 UI（`details.avatar-generate`）はステージの frame の下、HUD の上に置く。
  API キー未設定（`available:false`）のときは何も表示しない。生成完了後はステージを再作成して新しいパックを読み込む。
  モバイルの横帯では生成 UI を隠す。

## 待機モーション（アイドル）

待機中は `nous/api/http/static-next/lib/idle-motion.js` の `idleMotion(sec)` が毎フレームの値を返す（live2d-motion-vocabulary の 13 まばたき / 19・50 首かしげ / 20 体の向き / 49 呼吸）。

- 呼吸: `ParamBreath` を 3.6s で 0..1 往復
- まばたき: `ParamEyeLOpen/ROpen` を 0.07s で閉じ 0.13s で開く。間隔は 2.6〜5.4s、7 回に 1 回は 0.24s 後の二度まばたき。式（happy 等）の開き具合に乗じる
- 首・体の揺れ: `ParamAngleZ/X/Y` と `ParamBodyAngleZ` を 7〜11s 周期に ±1° 前後

乱数は使わず添字から決定的に作るので、時刻が同じなら値も同じ。`prefers-reduced-motion: reduce` では動かさない。

## ヘルタのパック（見本）

`tests/fixtures/herta-avatar-pack/` は `prototype/webui-mock/assets/herta_fullset_v3/`（フルセットの透過PNG 90枚、985x1232）から作った見本パック（72 パーツ）。
パーツは alpha の bbox で切り出し、bounds はキャンバス座標で記録する（素材が同キャンバスなので位置合わせの変換は無い）。
ピボットは同梱の `layer_order.json`、無いパーツは `headPivot` や目ごとの既定値を使う。
口は `mouth_cavity`（口腔）＋`mouth_tongue`＋`mouth_teeth` の3パーツで、舌と歯は `clipBy: mouth_cavity` で口腔にクリップする。
`mouth_pout` はエンジンが `fOpenAlpha * fPoutBlend` で不透明度を制御するので、パックでは常時 visible のまま置く。
虹彩は `clipBy` で sclera にクリップする。眉は opacity 0.82、`face_blush_lines` 0.92、`face_tears` 0.95。
再生成は `uv run python scripts/make_herta_avatar_pack.py`、本番へは `{data_root}/persona/herta/media/avatar/` に `rig.json` と `parts/` を置く。
