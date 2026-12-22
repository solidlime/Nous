# ヘルタ Live2D パーツ一式 生成指示書 v3

現行パック（49 パーツ）を丸ごと差し替えるための、全パーツ作り直し仕様。
画像生成モデルにそのまま渡せるように書いてある。

---

## 0. 大前提

- **マスター画像**: `prototype/webui-mock/assets/char-herta.png`（895 × 1108 px、透過）。
  すべてのパーツはこのマスターと同じキャンバス・同じ位置に描く。
- **キャンバス**: 全ファイル 895 × 1108 px、RGBA、背景は完全透過。
  切り出し・トリムはしない（余白込みでマスターと同じ座標）。
- **L / R の定義**: `L` = 画面右（キャラの左）、`R` = 画面左（キャラの右）。マスターの通り。
- **座標の基準**: マスターを 895 × 1108 に合わせた座標。主な位置は §4 の表に書いてある。
- **1 パーツ = 1 PNG**。ファイル名は §3 の表のとおり（小文字スネークケース）。
- 出力は ZIP 1 つ（フォルダ構成は §3 の表のパスそのまま）。

---

## 1. 作画ルール（全パーツ共通）

1. **そのパーツだけを描く**。他のパーツ（髪・服・肌など）を混ぜない。
2. **動くパーツは「補完」する**。揺れる・動くパーツ（髪、スカート、リボン、腕、脚）は、
   上に乗っている別パーツに隠れる部分まで塗り足して完全な形に描く（`_complete`）。
   動かしたときに穴が開かないようにするため。動かないパーツ（顔、目、口、眉）は
   見えている範囲だけ描く。
3. **髪を目のパーツに含めない**。目のまわりの前髪・横髪は `hair_bangs_front` /
   `hair_side_L/R` 側に描く。目・まつ毛・虹彩のパーツに髪の毛を混ぜない。
4. **眉は前髪の上に描く**。眉パーツは前髪に隠れる部分も含めて完全な形で描く
   （描画順で前髪の上に乗る）。
5. **透過ノイズ禁止**。パーツの外は alpha = 0。うっすら残る半透明のゴミ
   （alpha 1〜15 程度の画素）をキャンバス全体に散らさない。
6. **アンチエイリアスは可**（輪郭の 1px 程度）。それ以外の中間 alpha は使わない。
7. **文字・ラベル・枠・装飾は描かない**。
8. **感情エフェクト（§3 の 09_props_fx）は元絵に無いので新規描画**。
   線の太さ・色はマスターに合わせ、**最終的な大きさ・位置**で描く
   （中央に大きく描いて後で縮小、はしない）。
9. **顔ベース（`face_base_clean`）はマスターと同一位置・同一サイズ**で描く。
   縮小・拡大・移動はしない（前回はサイズがずれて位置合わせが必要だった）。

---

## 2. v3 で追加・変更する点（v2 からの差分）

- **追加パーツ**:
  - `eye_L_starry` / `eye_R_starry` — キラキラ目（瞳の上に重ねる星のハイライト）
  - `eye_L_highlight` / `eye_R_highlight` — 瞳のハイライト（白い光）を虹彩から分離
  - `eye_L_closed_smile` / `eye_R_closed_smile` — 笑顔の閉じ目（弧を描く `^_^`）
  - `mouth_vowel_a` / `_i` / `_u` / `_e` / `_o` — 口パク用の母音差分 5 種
- **変更**:
  - 口の中（歯・舌）は **`mouth_open_cavity` に 1 枚で描く**。
    `mouth_teeth` / `mouth_tongue` は**別ファイルにしない**（重ねると輪郭が二重になるため）。
  - エフェクト類は最終サイズ・最終位置で描く（v2 は中央に大きく描かれていて、
    使うときに縮小・移動が必要だった）。
  - 透過ノイズを残さない（v2 は眉・口のパーツに alpha=2 のノイズが全面に散っていた）。

---

## 3. パーツ一覧（奥 → 手前の描画順）

### 01_chair/

| ファイル | 内容 |
|---|---|
| `01_chair/chair_stool_complete.png` | スツール（椅子）。脚・座面の全部。 |

### 02_hair/

| ファイル | 内容 |
|---|---|
| `02_hair/hair_back_complete.png` | 後ろ髪。頭の後ろの長い髪。隠れる部分も補完。 |
| `02_hair/hair_side_L.png` | 画面右側のサイドの髪（キャラの左）。補完。 |
| `02_hair/hair_side_R.png` | 画面左側のサイドの髪（キャラの右）。補完。 |
| `02_hair/hair_bangs_front.png` | 前髪。額に垂れる前髪。補完。 |

### 03_body_limbs/

| ファイル | 内容 |
|---|---|
| `03_body_limbs/skirt_complete.png` | スカート。裾のフリルまで。隠れる部分も補完。 |
| `03_body_limbs/leg_L.png` | 画面右側の脚（上に乗っている脚）。**脚組みのポーズのまま**。 |
| `03_body_limbs/leg_R.png` | 画面左側の脚（下の脚）。**脚組みのポーズのまま**。 |
| `03_body_limbs/neck_shadow.png` | あごの下の首の影。半透明の影（ベタ塗りの単色にしない）。 |
| `03_body_limbs/torso_body_complete.png` | 胴体・首・チョーカー。腕と脚の付け根まで補完。 |
| `03_body_limbs/arm_L_sleeve.png` | 画面右側の腕（袖）。補完。 |
| `03_body_limbs/arm_R_chin.png` | 画面左側の腕（あごに添えた手）。補完。 |

### 04_head_face/

| ファイル | 内容 |
|---|---|
| `04_head_face/face_base_clean.png` | 顔のベース（肌・輪郭・耳）。目・口・眉・前髪は**含めない**。マスターと同一位置・同一サイズ。 |

### 05_eyes/

| ファイル | 内容 |
|---|---|
| `05_eyes/eye_sclera_both.png` | 白目（両目）。眼球の白い部分だけ。 |
| `05_eyes/eye_L_iris.png` | 画面右の目の虹彩＋瞳孔。白目・まつ毛・ハイライトは含めない。 |
| `05_eyes/eye_R_iris.png` | 画面左の目の虹彩＋瞳孔。同上。 |
| `05_eyes/eye_L_highlight.png` | 画面右の目の瞳のハイライト（白い光）。虹彩から分離したもの。 |
| `05_eyes/eye_R_highlight.png` | 画面左の目の瞳のハイライト。 |
| `05_eyes/eye_L_starry.png` | 画面右の目のキラキラ星ハイライト（新規・瞳の上に重ねる）。 |
| `05_eyes/eye_R_starry.png` | 画面左の目のキラキラ星ハイライト。 |
| `05_eyes/eye_L_lashes_upper.png` | 画面右の目の上まつ毛（目尻の跳ねまで）。 |
| `05_eyes/eye_R_lashes_upper.png` | 画面左の目の上まつ毛。 |
| `05_eyes/eye_L_lashes_lower.png` | 画面右の目の下まつ毛。 |
| `05_eyes/eye_R_lashes_lower.png` | 画面左の目の下まつ毛。 |
| `05_eyes/eye_L_closed.png` | 画面右の目の閉じ目（まばたき用・まっすぐな閉じ線）。 |
| `05_eyes/eye_R_closed.png` | 画面左の目の閉じ目（まばたき用）。 |
| `05_eyes/eye_L_closed_smile.png` | 画面右の目の笑顔の閉じ目（弧を描く `^_^`・新規）。 |
| `05_eyes/eye_R_closed_smile.png` | 画面左の目の笑顔の閉じ目（新規）。 |
| `05_eyes/eye_L_half.png` | 画面右の目の半目（ジト目）差分。 |
| `05_eyes/eye_R_half.png` | 画面左の目の半目差分。 |

### 06_brows/

| ファイル | 内容 |
|---|---|
| `06_brows/brow_L.png` / `brow_R.png` | 通常の眉。完全な形（前髪に隠れる部分も描く）。 |
| `06_brows/brow_L_angry.png` / `brow_R_angry.png` | 怒り眉。 |
| `06_brows/brow_L_worried.png` / `brow_R_worried.png` | 困り眉。 |
| `06_brows/brow_L_raised.png` / `brow_R_raised.png` | 上げ眉。 |

### 07_mouth/

| ファイル | 内容 |
|---|---|
| `07_mouth/mouth_open_cavity.png` | 開いた口。口腔＋**歯＋舌を 1 枚に描く**（別ファイルにしない）。 |
| `07_mouth/mouth_smirk.png` | ニヤリ口（閉じ）。 |
| `07_mouth/mouth_frown.png` | への字口（閉じ）。 |
| `07_mouth/mouth_o.png` | 「お」の口（縦に開いた口）。 |
| `07_mouth/mouth_vowel_a.png` | 母音「あ」の口（大きく開く）。 |
| `07_mouth/mouth_vowel_i.png` | 母音「い」の口（横に開く）。 |
| `07_mouth/mouth_vowel_u.png` | 母音「う」の口（すぼめる）。 |
| `07_mouth/mouth_vowel_e.png` | 母音「え」の口。 |
| `07_mouth/mouth_vowel_o.png` | 母音「お」の口（丸く開く）。 |

### 08_hat_accessories/

| ファイル | 内容 |
|---|---|
| `08_hat_accessories/ribbon_L.png` | 帽子の画面右側のリボン。補完。 |
| `08_hat_accessories/ribbon_R.png` | 帽子の画面左側のリボン。補完。 |
| `08_hat_accessories/hat_complete.png` | 帽子のつばの裏・後ろ側（頭の後ろに回る部分）。補完。 |
| `08_hat_accessories/hat_cutout.png` | 帽子の表側（前髪が抜かれた形）。前髪より手前に描く。 |
| `08_hat_accessories/acc_hat_flower.png` | 帽子の紫の花飾り。 |
| `08_hat_accessories/acc_chest_gem.png` | 胸元の宝石ブローチ。 |
| `08_hat_accessories/acc_skirt_ribbon_R.png` | スカートの画面左の青リボン。補完。 |
| `08_hat_accessories/waist_ribbon.png` | 腰の紫リボン。補完。 |

### 09_props_fx/（元絵に無い・新規描画）

| ファイル | 内容 | 目安の位置・サイズ |
|---|---|---|
| `09_props_fx/prop_sweat.png` | 汗のしずく 1 滴 | こめかみ付近、40〜60px 程度 |
| `09_props_fx/prop_anger.png` | 怒りマーク（4 本の曲線） | 頭の横、60〜80px 程度 |
| `09_props_fx/prop_blush_lines.png` | 頬の赤い斜線（両頬ぶん・3 本ずつ） | 両頬の上、実寸で |

---

## 4. 位置の目安（895 × 1108 キャンバス）

| 部位 | おおよその範囲 |
|---|---|
| 帽子 | x 130〜760, y 0〜330 |
| 顔（肌） | x 180〜720, y 160〜700 |
| 画面右の目（L） | x 500〜590, y 310〜365 |
| 画面左の目（R） | x 370〜460, y 365〜420 |
| 口 | x 470〜525, y 390〜440 |
| 眉 | 目と同じ x、y は目より 40〜70px 上 |
| 首・チョーカー | x 400〜500, y 640〜760 |
| 胴体・胸元 | x 300〜620, y 600〜900 |
| 腰リボン | x 300〜600, y 780〜900 |
| スカート | x 100〜800, y 700〜1108 |
| 脚 | x 140〜560, y 630〜1108 |
| 後ろ髪 | x 0〜895, y 100〜1108 |

※ 座標はマスターから測った目安。マスターに合わせるのが正。

---

## 5. 出力と検証チェックリスト

ZIP 名は任意（例: `herta_live2d_fullset_v3.zip`）。中身は §3 のパスそのまま。

生成後に確認してほしいこと:

- [ ] 全ファイルが 895 × 1108 px の RGBA PNG
- [ ] パーツの外が完全透過（alpha=0）。キャンバス全面に薄いノイズが無い
- [ ] L / R の向きがマスターと一致している（`L` = 画面右）
- [ ] 目のパーツに髪の毛が混ざっていない
- [ ] 眉は完全な形（前髪に隠れる部分も描かれている）
- [ ] `face_base_clean` がマスターと同一位置・同一サイズ（縮小されていない）
- [ ] `mouth_open_cavity` に歯と舌が含まれている（`mouth_teeth` / `mouth_tongue` は無い）
- [ ] 動くパーツ（髪・スカート・リボン・腕・脚）が補完されている
- [ ] エフェクト 3 種は最終サイズ・最終位置
- [ ] 全パーツを §3 の順に重ねると、マスターとほぼ同じ絵になる

---

## 6. 参考: 現行パック（49 パーツ）との対応

| 新ファイル | 現行のパーツ ID |
|---|---|
| `01_chair/chair_stool_complete.png` | `chair` |
| `02_hair/hair_back_complete.png` | `hair_back_core` |
| `02_hair/hair_side_L.png` / `hair_side_R.png` | `hair_side_L` / `hair_side_R`（＋リボン付き差分は現行で分割） |
| `02_hair/hair_bangs_front.png` | `hair_bangs` |
| `03_body_limbs/skirt_complete.png` | `skirt_pleated` |
| `03_body_limbs/leg_L.png` / `leg_R.png` | `leg_L` / `leg_R`（**脚組みのまま**） |
| `03_body_limbs/neck_shadow.png` | `neck_shadow` |
| `03_body_limbs/torso_body_complete.png` | `body_base` |
| `03_body_limbs/arm_L_sleeve.png` | `arm_L` |
| `03_body_limbs/arm_R_chin.png` | `arm_R` |
| `04_head_face/face_base_clean.png` | `face_base` |
| `05_eyes/eye_sclera_both.png` | `eye_L_sclera` / `eye_R_sclera`（現行は分割して保持） |
| `05_eyes/eye_L_iris.png` / `eye_R_iris.png` | `eye_L_iris` / `eye_R_iris` |
| `05_eyes/eye_L_lashes_upper.png` ほか | `eye_*_lashes_upper/lower` |
| `05_eyes/eye_L_closed.png` / `eye_R_closed.png` | `eye_L_closed` / `eye_R_closed` |
| `05_eyes/eye_L_half.png` / `eye_R_half.png` | `eye_L_half` / `eye_R_half` |
| `06_brows/brow_*.png`（8 種） | `brow_L/R` ＋ `_angry` / `_worried` / `_raised` |
| `07_mouth/mouth_open_cavity.png` | `mouth_cavity`（現行は歯・舌を焼き込み済み） |
| `07_mouth/mouth_smirk.png` / `mouth_frown.png` / `mouth_o.png` | `mouth_closed_smirk` / `mouth_closed_frown` / `mouth_closed_o` |
| `08_hat_accessories/*` | `hat_back` / `hat_front` / `hat_flower` / `ribbon_L/R` / `waist_ribbon` / `brooch_gem` / `skirt_ribbon_R` |
| `09_props_fx/prop_sweat.png` / `prop_anger.png` | `face_sweat` / `face_anger` |
| `09_props_fx/prop_blush_lines.png` | `blush_L` / `blush_R`（現行は左右分割して保持） |
| **新規**: `eye_*_starry` / `eye_*_highlight` / `eye_*_closed_smile` / `mouth_vowel_*` | 現行に無い（追加） |

---

## 7. 任意（余裕があれば）

- **腕ポーズ差分**: `arm_L_pose2.png` / `arm_R_pose2.png`（例: 手を挙げる、胸元に添える）。
  現行は 1 ポーズを回転させているだけなので、差分があると身振りが増える。
- **脚を下ろした差分**: `leg_L_down.png` / `leg_R_down.png`（脚組みをやめた通常の座り）。
- **涙**: `prop_tears.png`（泣き表情用）。
