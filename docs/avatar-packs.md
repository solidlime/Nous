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
実装は `nous/api/http/static-next/lib/lipsync.js`（メディアタブ削除に伴い現在は未使用。会話タブへの移設予定）。

メディアタブは削除され、アバター表示は会話タブに移った。会話タブでは TTS を使わず、`text_delta` の文字数に応じて `nous/api/http/static-next/lib/textlipsync.js` の `createTextMouth()` が 400ms で減衰する開き具合を作り、`ParamMouthOpenY` を駆動する。アバター生成 UI は会話タブへ移設予定。
