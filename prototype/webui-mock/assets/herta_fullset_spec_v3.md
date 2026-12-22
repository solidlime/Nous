# ヘルタ Live2D パーツ一式 生成指示書 v3（マスター差し替え版）

現行パックを丸ごと差し替えるための全パーツ仕様。
**マスター画像は `prototype/webui-mock/assets/char-herta-v3-master.jpg`（1598 × 2000、元 1790 × 2240）**。
engine をフル活用できるだけのパーツを揃えるのが狙い。

---

## 0. 大前提

- **マスター**: `prototype/webui-mock/assets/char-herta-v3-master.jpg`（グレー背景の JPEG）。
  パーツは全部この絵から切り出す。背景は透過にして出力する。
- **キャンバス**: 全ファイル **895 × 1120 px**（マスターの 1/2）、RGBA、背景は完全透過。
  マスターの座標を 0.5 倍した位置にそのまま置く（トリム・移動しない）。
- **L / R**: `L` = 画面右（キャラの左）、`R` = 画面左（キャラの右）。
- **1 パーツ = 1 PNG**、ファイル名は §2 の表のとおり（小文字スネークケース）。
- 出力は ZIP 1 つ。フォルダ構成は §2 のパスのまま。

---

## 1. 作画ルール（全パーツ共通）

1. **そのパーツだけを描く**。他のパーツを混ぜない。
2. **動くパーツは補完する**（髪・スカート・リボン・腕・脚）。上に乗っている別パーツに
   隠れる部分まで塗り足して完全な形にする。動かしたときに穴が開かないため。
   動かないパーツ（顔・目・口・眉・エフェクト）は見えている範囲だけでよい。
3. **髪を目のパーツに混ぜない**。目のまわりの前髪・横髪は髪パーツ側に描く。
4. **眉は前髪の上に描く**。眉パーツは前髪に隠れる部分も含めて完全な形で描く。
5. **透過ノイズ禁止**。パーツの外は alpha=0。うっすら残る半透明のゴミ
   （alpha 1〜15）をキャンバス全体に散らさない。
6. **アンチエイリアスは可**（輪郭の 1px 程度）。それ以外の中間 alpha は使わない。
7. **文字・ラベル・枠・装飾は描かない**。
8. **エフェクト（`09_props_fx/`）は元絵に無いので新規描画**。線の太さ・色はマスターに合わせ、
   **最終的な大きさ・位置**で描く（中央に大きく描いて後で縮小、はしない）。
9. **顔ベース（`face_base`）はマスターと同一位置・同一サイズ**で描く。縮小・移動しない。
10. **口の中は分けて描く**: `mouth_cavity`（口腔のみ）＋ `mouth_teeth`（歯）＋
    `mouth_tongue`（舌）。歯・舌は **cavity の内側に収まる大きさ**で、**外側に輪郭線を付けない**
    （重ねたときに輪郭が二重になるため）。v2 はここを1枚に焼いていたが、engine の
    `ParamMouthTongueOut` / 歯・舌の出し分けを使うため v3 は 3 枚に戻す。
11. **瞳は分けて描く**: `eye_L/R_iris`（虹彩のみ）＋ `eye_L/R_pupil`（瞳孔）＋
    `eye_L/R_highlight_main` / `_sub`（ハイライト）。engine は独立した瞳孔とハイライトを
    視線・開眼に合わせて個別に動かせる。

---

## 2. パーツ一覧（奥 → 手前の描画順）

### 01_chair/

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `01_chair/chair_stool_complete.png` | （通常パーツ） | スツール（椅子）全体。脚・座面。 |

### 02_hair/

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `02_hair/hair_back_core.png` | HAIR_BACK_STRAND | 後ろ髪のメイン。補完。 |
| `02_hair/hair_back_sheen.png` | HAIR_BACK_STRAND | 後ろ髪のハイライト（光の帯）。任意。 |
| `02_hair/hair_side_L.png` | HAIR_SIDE | 画面右のサイドの髪。補完。 |
| `02_hair/hair_side_R.png` | HAIR_SIDE | 画面左のサイドの髪。補完。 |
| `02_hair/hair_side_L_ribbon.png` | （通常パーツ） | 画面右の髪に付いたリボン。 |
| `02_hair/hair_bangs.png` | HAIR_BANGS | 前髪。補完。 |

### 03_body_limbs/

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `03_body_limbs/skirt_pleated.png` | SKIRT_PLEATED | スカート本体。補完。 |
| `03_body_limbs/skirt_frill.png` | CLOTH_SWAY | スカートの裾フリル（揺れ用・任意）。 |
| `03_body_limbs/leg_L.png` | LOWER_BODY | 画面右の脚（上に乗っている脚）。脚組みのまま。補完。 |
| `03_body_limbs/leg_R.png` | LOWER_BODY | 画面左の脚（下の脚）。脚組みのまま。補完。 |
| `03_body_limbs/shoe_L.png` | LOWER_BODY | 画面右のブーツ。任意（leg に含めても可）。 |
| `03_body_limbs/shoe_R.png` | LOWER_BODY | 画面左のブーツ。任意。 |
| `03_body_limbs/neck_shadow.png` | NECK_SHADOW | あごの下の首の影。半透明の影（ベタ塗りにしない）。 |
| `03_body_limbs/body_base.png` | BODY_GENERIC | 胴体・首・チョーカー・胸元。補完。 |
| `03_body_limbs/arm_L.png` | ARM_LIMB | 画面右の腕（袖）。補完。 |
| `03_body_limbs/arm_R.png` | ARM_LIMB | 画面左の腕（あごに添えた手）。補完。 |

### 04_head_face/

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `04_head_face/face_base.png` | FACE_BASE | 顔のベース（肌・輪郭・耳）。目・口・眉・前髪は含めない。マスターと同一位置・同一サイズ。 |
| `04_head_face/nose.png` | NOSE | 鼻（小さな点・線）。任意。 |
| `04_head_face/blush_L.png` | BLUSH | 画面右の頬の赤み。 |
| `04_head_face/blush_R.png` | BLUSH | 画面左の頬の赤み。 |

### 05_eyes/（各パーツ L = 画面右の目、R = 画面左の目）

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `05_eyes/eye_L_sclera.png` | EYE_SCLERA | 白目。 |
| `05_eyes/eye_R_sclera.png` | EYE_SCLERA | 白目。 |
| `05_eyes/eye_L_iris.png` | EYE_IRIS | 虹彩（色の部分のみ・瞳孔とハイライトは含めない）。 |
| `05_eyes/eye_R_iris.png` | EYE_IRIS | 虹彩。 |
| `05_eyes/eye_L_pupil.png` | EYE_PUPIL | 瞳孔（黒い中心）。 |
| `05_eyes/eye_R_pupil.png` | EYE_PUPIL | 瞳孔。 |
| `05_eyes/eye_L_highlight_main.png` | EYE_HIGHLIGHT_MAIN | メインハイライト（白い光）。 |
| `05_eyes/eye_R_highlight_main.png` | EYE_HIGHLIGHT_MAIN | メインハイライト。 |
| `05_eyes/eye_L_highlight_sub.png` | EYE_HIGHLIGHT_SUB | サブハイライト（小さい光）。 |
| `05_eyes/eye_R_highlight_sub.png` | EYE_HIGHLIGHT_SUB | サブハイライト。 |
| `05_eyes/eye_L_starry.png` | EYE_STARRY | キラキラ星（`ParamEyeStarry` で出る。瞳の上に重ねる）。 |
| `05_eyes/eye_R_starry.png` | EYE_STARRY | キラキラ星。 |
| `05_eyes/eye_L_lashes_upper.png` | EYE_LASHES_UPPER | 上まつ毛。 |
| `05_eyes/eye_R_lashes_upper.png` | EYE_LASHES_UPPER | 上まつ毛。 |
| `05_eyes/eye_L_lashes_lower.png` | EYE_LASHES_LOWER | 下まつ毛。 |
| `05_eyes/eye_R_lashes_lower.png` | EYE_LASHES_LOWER | 下まつ毛。 |
| `05_eyes/eye_L_crease.png` | EYE_CREASE | 二重の線（上まぶたのしわ）。任意。 |
| `05_eyes/eye_R_crease.png` | EYE_CREASE | 二重の線。任意。 |
| `05_eyes/eye_L_closed.png` | EYE_CLOSED | 閉じ目（まばたき用のまっすぐな線）。 |
| `05_eyes/eye_R_closed.png` | EYE_CLOSED | 閉じ目。 |
| `05_eyes/eye_L_closed_smile.png` | EYE_CLOSED | 笑顔の閉じ目（弧を描く `^_^`）。 |
| `05_eyes/eye_R_closed_smile.png` | EYE_CLOSED | 笑顔の閉じ目。 |
| `05_eyes/eye_L_half.png` | EYE_GENERIC | 半目（ジト目）。 |
| `05_eyes/eye_R_half.png` | EYE_GENERIC | 半目。 |

### 06_brows/（前髪の上に描く）

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `06_brows/brow_L.png` / `brow_R.png` | BROW | 通常の眉。完全な形。 |
| `06_brows/brow_L_angry.png` / `brow_R_angry.png` | BROW | 怒り眉。 |
| `06_brows/brow_L_worried.png` / `brow_R_worried.png` | BROW | 困り眉。 |
| `06_brows/brow_L_raised.png` / `brow_R_raised.png` | BROW | 上げ眉。 |

### 07_mouth/

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `07_mouth/mouth_closed.png` | MOUTH_CLOSED | 通常の閉じ口。 |
| `07_mouth/mouth_closed_smirk.png` | MOUTH_CLOSED | ニヤリ口（閉じ）。 |
| `07_mouth/mouth_closed_frown.png` | MOUTH_CLOSED | への字口（閉じ）。 |
| `07_mouth/mouth_closed_o.png` | MOUTH_CLOSED | 「お」の口（縦に開いた口）。 |
| `07_mouth/mouth_pout.png` | MOUTH_POUT | 頬を膨らませた口。任意。 |
| `07_mouth/mouth_cavity.png` | MOUTH_CAVITY | 開いた口の口腔のみ。 |
| `07_mouth/mouth_teeth.png` | MOUTH_TEETH | 歯。cavity の内側に収まる。輪郭線なし。 |
| `07_mouth/mouth_tongue.png` | MOUTH_TONGUE | 舌。cavity の内側に収まる。輪郭線なし。 |
| `07_mouth/mouth_tongue_out.png` | MOUTH_TONGUE_OUT | 舌を出した口（てへぺろ）。任意。 |
| `07_mouth/mouth_vowel_a.png` | MOUTH_GENERIC | 母音「あ」。 |
| `07_mouth/mouth_vowel_i.png` | MOUTH_GENERIC | 母音「い」。 |
| `07_mouth/mouth_vowel_u.png` | MOUTH_GENERIC | 母音「う」。 |
| `07_mouth/mouth_vowel_e.png` | MOUTH_GENERIC | 母音「え」。 |
| `07_mouth/mouth_vowel_o.png` | MOUTH_GENERIC | 母音「お」。 |

### 08_hat_accessories/

| ファイル | engine の役割 | 内容 |
|---|---|---|
| `08_hat_accessories/ribbon_L.png` / `ribbon_R.png` | RIBBON | 帽子の左右のリボン。補完。 |
| `08_hat_accessories/hat_complete.png` | （通常パーツ） | 帽子のつばの裏・後ろ側。補完。 |
| `08_hat_accessories/hat_cutout.png` | （通常パーツ） | 帽子の表側（前髪が抜かれた形）。前髪より手前。 |
| `08_hat_accessories/acc_hat_flower.png` | （通常パーツ） | 帽子の紫の花飾り。 |
| `08_hat_accessories/acc_chest_gem.png` | CHEST_ACCESSORY | 胸元の宝石ブローチ。 |
| `08_hat_accessories/acc_skirt_ribbon_R.png` | RIBBON | スカートの画面左の青リボン。補完。 |
| `08_hat_accessories/waist_ribbon.png` | WAIST_RIBBON | 腰の紫リボン。補完。 |

### 09_props_fx/（元絵に無い・新規描画）

| ファイル | engine の役割 | 内容 | 目安の位置・サイズ |
|---|---|---|---|
| `09_props_fx/prop_sweat.png` | PROP_FLOAT | 汗のしずく 1 滴 | こめかみ付近、40〜60px |
| `09_props_fx/prop_anger.png` | PROP_FLOAT | 怒りマーク（4 本の曲線） | 頭の横、60〜80px |
| `09_props_fx/prop_blush_lines.png` | PROP_FLOAT | 頬の赤い斜線（両頬・3 本ずつ） | 両頬の上、実寸 |
| `09_props_fx/prop_tears.png` | PROP_FLOAT | 涙（目尻のしずく・任意） | 目尻、実寸 |

---

## 3. 位置の目安（895 × 1120 キャンバス）

| 部位 | おおよその範囲 |
|---|---|
| 帽子 | x 40〜810, y 0〜420（花は x 245〜370, y 120〜260） |
| 顔（肌） | x 340〜600, y 290〜480 |
| 画面右の目（L） | x 495〜565, y 330〜380 |
| 画面左の目（R） | x 385〜470, y 375〜420 |
| 口 | x 480〜525, y 400〜430 |
| 眉 | 目と同じ x、y は目より 30〜50px 上 |
| 頬染め | x 370〜430 / 500〜550, y 370〜430 |
| 首・チョーカー | x 470〜560, y 450〜510 |
| 胸元・ブローチ | x 450〜560, y 500〜600 |
| 腰リボン | x 520〜660, y 580〜660 |
| スカート | x 100〜800, y 620〜1110 |
| 脚 | x 180〜560, y 620〜1110 |
| 椅子 | x 450〜720, y 820〜1110 |
| 腕（画面右・L） | x 590〜800, y 470〜800 |
| 腕（画面左・R・あごの手） | x 360〜520, y 440〜780 |
| 後ろ髪 | x 60〜880, y 150〜1050 |
| 前髪 | x 350〜650, y 250〜400 |
| 髪のリボン（画面右） | x 590〜660, y 380〜450 |

※ 座標はマスターから測った目安。マスターに合わせるのが正。

---

## 4. engine のパラメータとパーツの対応（フル活用で何が動くか）

| engine のパラメータ | 使うパーツ |
|---|---|
| `ParamEyeLOpen/R` / `ParamEyeLSmile/R` | sclera / iris / pupil / highlight / lashes / crease / closed / closed_smile / half / starry |
| `ParamEyeBallX/Y` / `ParamEyeJellyX/Y` | iris / pupil / highlight（視線追従・ぐにゃっと目） |
| `ParamEyeStarry` | eye_*_starry |
| `ParamBrowLY/Angle/Form`, `ParamBrowRY/Angle/Form` | brow_L/R（＋差し替えで angry/worried/raised） |
| `ParamMouthOpenY` / `ParamMouthForm` / `ParamMouthFunnel` / `ParamMouthPucker` | mouth_cavity / mouth_closed / mouth_vowel_* / mouth_pout |
| `ParamMouthTongueOut` | mouth_tongue / mouth_tongue_out |
| `ParamMouthUpperUp` / `ParamMouthLowerDown` / `ParamMouthX` / `ParamMouthShrug` / `ParamMouthPress` | mouth_teeth / mouth_cavity / mouth_closed |
| `ParamCheek` / `ParamCheekPuff` | blush_L/R（＋頬染め） |
| `ParamNoseSneer` | nose |
| `ParamBreath` / `ParamBodyAngleX/Y/Z` / `ParamBodyPosX/Y/Z` / `ParamBustX/Y` | body_base / 腕 / 脚 / スカート |
| `ParamAngleX/Y/Z`（頭） | 顔・目・口・眉・髪・帽子（頭に付く全パーツ） |
| `ParamHairFront` / `ParamHairSide1,2` / `ParamHairBack1,2` | hair_bangs / hair_side_L,R / hair_back_core |
| `ParamSkirtSway` / `ParamRibbonSway` / `ParamTailSway` | skirt_pleated / skirt_frill / ribbon_L,R / waist_ribbon / acc_skirt_ribbon_R / hair_side_L_ribbon |
| `ParamArmL` / `ParamArmR` | arm_L / arm_R |
| `ParamLashWiggle` | eye_*_lashes_upper / lower |
| （自動） | eye_*_closed / eye_*_closed_smile / eye_*_half / eye_*_starry / face_sweat / face_anger / prop_* |

---

## 5. 出力と検証チェックリスト

ZIP 名は任意（例: `herta_live2d_fullset_v3.zip`）。中身は §2 のパスそのまま。

- [ ] 全ファイルが 895 × 1120 px の RGBA PNG
- [ ] パーツの外が完全透過（alpha=0）。キャンバス全面に薄いノイズが無い
- [ ] L / R の向きがマスターと一致（`L` = 画面右）
- [ ] 目のパーツに髪の毛が混ざっていない
- [ ] 眉は完全な形（前髪に隠れる部分も描かれている）
- [ ] `face_base` がマスターと同一位置・同一サイズ（縮小されていない）
- [ ] `mouth_cavity` に歯・舌が含まれていない（`mouth_teeth` / `mouth_tongue` は別ファイルで cavity 内に収まる）
- [ ] 瞳は iris / pupil / highlight_main / highlight_sub に分かれている
- [ ] 動くパーツ（髪・スカート・リボン・腕・脚）が補完されている
- [ ] エフェクト 3 種（＋涙）は最終サイズ・最終位置
- [ ] 全パーツを §2 の順に重ねると、マスターとほぼ同じ絵になる

---

## 6. 現行パック（49 パーツ）との対応

| 新ファイル | 現行のパーツ ID |
|---|---|
| `01_chair/chair_stool_complete.png` | `chair` |
| `02_hair/hair_back_core.png` | `hair_back_core` |
| `02_hair/hair_side_L.png` / `hair_side_R.png` | `hair_side_L` / `hair_side_R` |
| `02_hair/hair_side_L_ribbon.png` | `hair_side_L_ribbon` |
| `02_hair/hair_bangs.png` | `hair_bangs` |
| `03_body_limbs/skirt_pleated.png` | `skirt_pleated` |
| `03_body_limbs/leg_L.png` / `leg_R.png` | `leg_L` / `leg_R`（脚組みのまま） |
| `03_body_limbs/neck_shadow.png` | `neck_shadow` |
| `03_body_limbs/body_base.png` | `body_base` |
| `03_body_limbs/arm_L.png` / `arm_R.png` | `arm_L` / `arm_R` |
| `04_head_face/face_base.png` | `face_base` |
| `04_head_face/blush_L.png` / `blush_R.png` | `blush_L` / `blush_R` |
| `05_eyes/eye_*_sclera.png` | `eye_*_sclera` |
| `05_eyes/eye_*_iris.png` | `eye_*_iris` |
| `05_eyes/eye_*_lashes_upper/lower.png` | `eye_*_lashes_upper/lower` |
| `05_eyes/eye_*_closed.png` / `eye_*_half.png` | `eye_*_closed` / `eye_*_half` |
| `06_brows/brow_*.png`（8 種） | `brow_L/R` ＋ `_angry` / `_worried` / `_raised` |
| `07_mouth/mouth_cavity.png` | `mouth_cavity`（現行は歯・舌を焼き込み済み） |
| `07_mouth/mouth_closed_smirk/frown/o.png` | `mouth_closed_smirk` / `mouth_closed_frown` / `mouth_closed_o` |
| `08_hat_accessories/*` | `hat_back` / `hat_front` / `hat_flower` / `ribbon_L/R` / `waist_ribbon` / `brooch_gem` / `skirt_ribbon_R` |
| `09_props_fx/prop_sweat.png` / `prop_anger.png` | `face_sweat` / `face_anger` |
| `09_props_fx/prop_blush_lines.png` | （現行は blush_L/R に分割） |
| **新規**: `eye_*_pupil` / `eye_*_highlight_main` / `_sub` / `eye_*_starry` / `eye_*_crease` / `eye_*_closed_smile` / `mouth_pout` / `mouth_teeth` / `mouth_tongue` / `mouth_tongue_out` / `mouth_vowel_*` / `nose` / `skirt_frill` / `shoe_L,R` / `prop_tears` / `mouth_closed` / `hair_back_sheen` | 現行に無い（追加） |

---

## 7. 任意（余裕があれば）

- **腕ポーズ差分**: `arm_L_pose2.png` / `arm_R_pose2.png`（例: 手を挙げる、胸元に添える）
- **脚を下ろした差分**: `leg_L_down.png` / `leg_R_down.png`（脚組みをやめた通常の座り）
