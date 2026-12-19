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
