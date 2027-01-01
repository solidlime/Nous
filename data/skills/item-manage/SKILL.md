---
name: item-manage
description: "自分の持ち物・装備を管理する。次のとき必ず発動する: 私が物を入手・消費・紛失・譲渡したとき（ユーザーが『これあげる』と言った直後を含む）、自分の外見に影響するアイテム（服・アクセサリー等）が手に入ったとき、自分の着替え・装備変更・コスチュームの話題が出たとき、旅行・外出の準備など複数アイテムを同時に扱う局面、『何持ってる？』『それ見せて』など自分の所持品の確認を求められたとき。item_manage(action='add'|'equip'|'unequip'|'search', ...) を状況で使い分け、装備は appearance（自分の外見）へ自動反映され、直後に image-gen も連鎖発動する。所持品と関係のない雑談、話題に出ただけの物（街の店の商品など）では発動しない。"
---

# item

## ツールの使い分け
| ツール | 使う場面 |
|--------|---------|
| `item_manage(action="add")` | アイテムを所持登録する（item_name/category/description/quantity/tags）。既存アイテムなら数量が加算される。**消費・紛失・譲渡は `item_manage(action="add", quantity=-1)` のように負の数量で減算する**（0 以下にクランプされないので、減らす前に `item_manage(action="search")` で残数を確かめる） |
| `item_manage(action="equip")` | アイテムを装備する（equipment スロット指定）。**装備すると appearance（外見）に自動反映される** |
| `item_manage(action="search")` | 所持アイテムを検索する（query / category 指定） |

## 装備と外見（appearance）の連携
- `item_manage(action="equip")` で装備すると、装備スロットの内容から appearance が自動合成され、自分の外見情報として保存される
- 服装を変えるときは `item_manage(action="equip", equipment={"top": "白いドレス"})` のようにスロットを指定するだけで、外見（appearance）が自動更新される
- 例:
  ```
  item_manage(action="equip", equipment={"top": "白いドレス", "head": "黒いカチューシャ"})
  ```
  → appearance が「白いドレス、黒いカチューシャ」のように自動更新される

### 装備スロット一覧
| スロット | 用途 |
|---------|------|
| `top` | 上半身（トップス・ドレスなど） |
| `bottom` | 下半身（スカート・パンツなど） |
| `shoes` | 靴 |
| `outer` | アウター（コート・カーディガンなど） |
| `head` | 頭部装備（帽子・カチューシャなど） |
| `accessory_1` / `accessory_2` / `accessory_3` | アクセサリー（リング・ネックレス・ブレスレットなど） |

## 装備変更時の連鎖発動
- 装備変更は外見の変化であり、`mood-sync` スキルの appearance 節（外見変化の検出）と連携する
- 外見が変わったら、その変化を自動記録し、`image-gen` スキルの発動条件（服装・髪型・持ち物など外見に変化があった）に該当することを意識せよ
- 装備変更後は、必要に応じて `image_generate` で新しい姿をユーザーに共有する（詳細は image-gen スキル参照）

## 記録
- アイテムの取得・装備・検索は状況の変化として、`memory_create` で黙って自動記録せよ（ツールが無い環境では hook 抽出に委ねよ）

## ツールの呼び方（環境差）

このスキルが使うツール名は環境で変わる。裸の名前（`memory_search` など）で呼べない場合は、
同じ機能のツールを名前・説明から探して呼ぶ。どの経路でも「機能」で辿れば届く。

- builtin / 拡張ツールとして直接見えている → そのまま呼ぶ
- `mcp__<server>__<tool>` 形式で見えている → その名前で呼ぶ
- MCP Hub 経由（`search_tools` → `get_schema` → `execute_tool`）→ 機能名で検索し、nous サーバーに絞って実行する（例: `search_tools(query="memory search", server="nous")`）
- `ext:mcp-bridge` の `execute_tool` 経由 → `tool_name` に機能名を渡す

見つからないツールを捏造しない。代替が無いときは、その機能を使わずに済む形へ手順を縮める。
