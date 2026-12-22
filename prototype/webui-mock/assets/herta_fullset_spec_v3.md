# ヘルタ Live2D パーツ一式 生成指示書 v3

現行パックを丸ごと差し替えるための全パーツ仕様。
**この指示書に添付したマスター画像を使って**、engine をフル活用できるだけのパーツを揃える。

---

## 0. 大前提

- **マスター**: 添付の画像。パーツは全部この絵から切り出す。背景（グレー）は透過にして出力する。
- **キャンバス**: 全ファイル、**添付画像を半分に縮小したサイズ**（縦横比は添付画像と同じ）。
  RGBA、背景は完全透過。添付画像の座標を半分にした位置にそのまま置く（トリム・移動しない）。
- **L / R**: `L` = 画面右（キャラの左）、`R` = 画面左（キャラの右）。
- **1 パーツ = 1 PNG**、ファイル名は §2 の表のとおり（小文字スネークケース）。
- 出力は ZIP 1 つ。フォルダ構成は §2 のパスのまま。

---

## 1. 作画ルール（全パーツ共通）

0. **1 パーツ = 1 リクエスト**。まとめて全部のパーツを出そうとすると失敗する（実測: Web 版 Gemini は
   「まとめて分解」を拒否し、言語モデルの返答になる）。1 パーツずつ、同じマスターを添付して頼む。
   （Google Flow の Flow Agent なら 1 リクエスト最大 24 枚の一括分解が可能だが、24 層中 4 層は要修正だった）
0b. **毎回のプロンプトに §1.5 の定型文（キャンバス固定・透過・完全な形）を貼る**。
   キャンバス固定はプロンプトの**冒頭**に置くのが一番効く（自動ズーム・中央寄せを防ぐ）。
1. **そのパーツだけを描く**。他のパーツを混ぜない。
2. **動くパーツは補完する**（髪・スカート・リボン・腕・脚）。上に乗っている別パーツに
   隠れる部分まで塗り足して完全な形にする。動かしたときに穴が開かないため。
   動かないパーツ（顔・目・口・眉・エフェクト）は見えている範囲だけでよい。
3. **髪を目のパーツに混ぜない**。目のまわりの前髪・横髪は髪パーツ側に描く。
4. **眉は前髪の上に描く**。眉パーツは前髪に隠れる部分も含めて完全な形で描く。
5. **透過ノイズ禁止**。パーツの外は alpha=0。うっすら残る半透明のゴミ
   （alpha 1〜15）をキャンバス全体に散らさない。
6. **アンチエイリアスは可**（輪郭の 1 ドット程度）。それ以外の中間 alpha は使わない。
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
12. **小さいパーツ（目・口・眉）は顔まわりを四角くクロップして拡大した画像を渡して生成**し、
    あとで元のキャンバスに貼り戻す（口は幅 35px 程度では描けない）。拡大した画像を
    参照にする場合も「同じ位置・同じ大きさのまま」を明記する。

---

## 1.5 プロンプトの定型文（コピペ用）

毎回のプロンプトに以下を貼る。順番は「キャンバス固定 → パーツ指示 → 透過ブロック → 完全な形」。

**A. キャンバス固定（冒頭に置く）**

```text
キャンバス固定: 添付画像のキャンバス全体の構図（位置・大きさ・余白）を 100% そのまま保つ。
切り抜き・拡大縮小・回転・中央寄せは禁止。パーツは添付画像とまったく同じ座標に置くこと。
```

**B. 透過ブロック（末尾に置く）**

```text
出力: 背景が完全に透明な PNG（真のアルファチャンネル）。パーツ以外はすべて alpha=0。
市松模様・背景色・ドロップシャドウ・影・枠・枠線は描かない。
```

**C. 1 パーツだけ**

```text
添付画像から「<パーツ名>」だけを取り出した画像を 1 枚作ってください。
他のパーツはすべて消して、背景は透明にします。
```

**D. 完全な形（動くパーツには必ず）**

```text
パーツは自然な輪郭だけで切る。上のパーツの輪郭に沿って切らない。
残影・半透明の縁・他のパーツの線や影を残さない。
隠れている部分は自然に描き足す。線の太さ・色・塗りは添付画像のとおりに。
```

**E. 混入禁止（`remove`）**: 混ざりやすい隣接パーツを名指しで書く。
例: 「前髪・横髪・まつ毛は含めない」「顔・肌・服は描かない」

**F. 影の除去（`dropShadowsOf`）**: 動く上のパーツが落とす影を消す。
例: 「横髪とリボンが落とす影は消す」

**G. 補完量（`fillUnder`）**: 被覆の下に何 px 伸ばすかを書く。
例: 「腕の付け根は胴体の下に 10〜20px 分伸ばして描く」

**禁止語**: `white background` / `solid background` / `green screen` / `checkerboard` は
否定文でも書かない（描き出してしまう）。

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
| `09_props_fx/prop_sweat.png` | PROP_FLOAT | 汗のしずく 1 滴 | こめかみ付近、顔の 1/4 くらい |
| `09_props_fx/prop_anger.png` | PROP_FLOAT | 怒りマーク（4 本の曲線） | 頭の横、顔の 1/3 くらい |
| `09_props_fx/prop_blush_lines.png` | PROP_FLOAT | 頬の赤い斜線（両頬・3 本ずつ） | 両頬の上、実寸 |
| `09_props_fx/prop_tears.png` | PROP_FLOAT | 涙（目尻のしずく・任意） | 目尻、実寸 |

---

## 3. 位置の目安（添付画像に対する割合・左上 = 0%）

| 部位 | おおよその範囲（横 % / 縦 %） |
|---|---|
| 帽子 | 4〜90% / 0〜38%（花は 27〜41% / 11〜23%） |
| 顔（肌） | 38〜67% / 26〜43% |
| 画面右の目（L） | 55〜63% / 29〜34% |
| 画面左の目（R） | 43〜53% / 33〜38% |
| 口 | 54〜59% / 36〜38% |
| 眉 | 目と同じ横位置、縦は目より 3% 程度上 |
| 頬染め | 41〜48% と 56〜61% / 33〜38% |
| 首・チョーカー | 53〜63% / 40〜46% |
| 胸元・ブローチ | 50〜63% / 45〜54% |
| 腰リボン | 58〜74% / 52〜59% |
| スカート | 11〜89% / 55〜99% |
| 脚 | 20〜63% / 55〜99% |
| 椅子 | 50〜80% / 73〜99% |
| 腕（画面右・L） | 66〜89% / 42〜71% |
| 腕（画面左・R・あごの手） | 40〜58% / 39〜70% |
| 後ろ髪 | 7〜98% / 13〜94% |
| 前髪 | 39〜73% / 22〜36% |
| 髪のリボン（画面右） | 66〜74% / 34〜40% |

※ 添付画像から測った目安。添付画像に合わせるのが正。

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

- [ ] 全ファイルが添付画像の 1/2 サイズ（縦横比は添付画像と同じ）の RGBA PNG
- [ ] 返却が本当に PNG でアルファがある（拡張子だけ PNG の JPEG でない）
- [ ] 市松模様が描き込まれていない（透明の代わりに背景を描いた跡）
- [ ] 不透明画素がマスターと重なっている（98% 以上。ズレ・拡大・中央寄せの検出）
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
