# 設定タブの実ブラウザ確認（2026-12-06）

kanban `nous#246` / `#234` の受け入れ確認。jsdom + stub では見ていない層を、実サーバー + 実 Chromium で通した。
再現は `scripts/verify_settings_ui.py`。

```
NOUS_DATA_ROOT=/tmp/nousui NOUS_SERVER__PORT=8812 NOUS_SERVER__HOST=127.0.0.1 \
    .venv/bin/python -m nous.main &
# ペルソナ2つ + 秘匿ヘッダー入りの mcp_servers を1つ保存しておく
.venv/bin/python scripts/verify_settings_ui.py --base http://127.0.0.1:8812
```

## 結果

| 確認項目 | 実測 |
|---|---|
| サブタブ 7 個・日本語 | `一般 / モデル / Wiki / チャット / スキル / プラグイン / システム` |
| 表示ラベルの日本語化 | `<label>` の非日本語は全セクション 0 件（一般 34 / モデル 34 / Wiki 31 / チャット 149 / プラグイン 3 / システム 10 行。スキルは `label` 要素を使わない描画で 0 行） |
| ペルソナ切替 | `herta` の mcp_servers に `Bear****`、`rausraus` は `[]`、戻すと `Bear****` に復帰 |
| 秘匿欄 | `chat.api_key` は `type=password` / 初期値 `""` |
| マスク付き JSON の保存 | マスク済みヘッダーを消す編集 → `マスク済みの値は削除・変更できない（API で更新）`、**POST は 0 件**（通信自体が飛ばない） |
| 保存中の絞り込み | 保存 POST を 1.5 秒遅らせて途中で絞り込み→解除。`Bear****` は残る（鍵が消えない） |

## 画像

- `subtab-1.png` — 一般（サブタブ列と日本語ラベル）
- `chat-section.png` — チャット（ペルソナ選択・絞り込み・日本語ラベル）

## 注意

サーバーは一時データルート（`/tmp/nousui`）で起動した。実データのペルソナ設定には触れていない。
