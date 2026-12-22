# ヘルタ (chibi) Live2D パーツ実装仕様書

このドキュメントは、Live2D実装エージェント（Cubism / Web Canvas リグ等）へパーツ構成・描画順・ピボット・物理演算・差分切替ルールを正確に引き継ぐための仕様書です。
機械可読なJSON版は同封の `layer_order.json` を参照してください。

## 1. キャンバス・座標・命名規約
- **キャンバスサイズ**: `985 × 1232 px` (RGBA 透過PNG、全パーツ同一サイズでピクセル位置合わせ済み)
- **元イラスト**: `985 × 1232 px` (4:5) と等倍（1:1スケール）
- **左右の命名規約（重要）**:
  - **`L`** = 画面**右**側（キャラクター本人の**左**）
  - **`R`** = 画面**左**側（キャラクター本人の**右**）
- **顔の基準傾き角度**: 目頭/白目中心線（`eye_R_sclera` `(468.8, 445.4)` → `eye_L_sclera` `(597.0, 384.4)`）で **`-25.49°`**（閉目・微笑み目・口パーツはこの角度に整合済み）
- **眉の不透明度**: 前髪（`hair_bangs`）の**前面**に **`alpha = 0.82`** で描画する（透け眉表現）

## 2. 描画順（背面 → 前面）とピボット・追従ルール

| 順 | レイヤー / ファイルパス | ピボット (x, y) | 備考・追従ルール |
|---:|---|---|---|
| 1 | `01_chair/chair_stool_complete.png` | 固定 | 背景の椅子 |
| 2 | `08_hat_accessories/hat_back.png` | `(492, 400)` | `headDX + pHat*0.75`, `headRot*1.05 + pHat*0.008` |
| 3 | `02_hair/hair_back_core.png` | `(492, 350)` | `headDX*0.6 + pBackHair`, `headDY*0.5 + torsoDY*0.4` |
| 4 | `02_hair/hair_back_sheen.png` | `(492, 350)` | 同上（後ろ髪ツヤ） |
| 5 | `03_body_limbs/skirt_pleated.png` | `(492, 780)` | `pSkirt*0.55`, `torsoDY`, `scaleY=torsoSY` |
| 6 | `03_body_limbs/body_base.png` | `(492, 660)` | `curX*0.18`, `torsoDY`, `headRot*0.12`, `scaleY=torsoSY` |
| 7 | `03_body_limbs/neck_shadow.png` | `(492, 660)` | 首・顎下の薄影のみ（`body_base`と同追従） |
| 8 | `08_hat_accessories/acc_chest_gem.png` | `(544, 536)` | 胸元の鍵・装飾。`pChestGem`で微揺れ |
| 9 | `03_body_limbs/leg_L.png` | `(492, 740)` | 組んでいない奥の脚（`useDownLegs`時は `leg_L_down.png`） |
| 10 | `03_body_limbs/shoe_L.png` | `(492, 740)` | 奥のブーツ（`useDownLegs`時は非表示） |
| 11 | `03_body_limbs/leg_R.png` | `(420, 740)` | 組んでいる手前の脚（`useDownLegs`時は `leg_R_down.png`） |
| 12 | `03_body_limbs/shoe_R.png` | `(420, 740)` | 手前のブーツ（`useDownLegs`時は非表示） |
| 13 | `03_body_limbs/skirt_frill.png` | `(492, 760)` | 白フリル。`useDownLegs`時は `dx=+12, dy=+28, rot=+0.14rad` |
| 14 | `08_hat_accessories/waist_ribbon.png` | `(630, 680)` | 腰リボン。`pWaistRib`で揺れ |
| 15 | `08_hat_accessories/acc_skirt_ribbon_R.png` | `(200, 880)` | スカート右リボン。`pSkirtRibR`で揺れ |
| 16 | `02_hair/hair_side_R.png` | `(380, 350)` | **腕より背面**。`pSideR`で揺れ |
| 17 | `02_hair/hair_side_L.png` | `(610, 350)` | **腕より背面**。`pSideL`で揺れ |
| 18 | `03_body_limbs/arm_R.png` (or `arm_R_pose2.png`) | `(400, 580)` | 画面左の腕。横髪より前面 |
| 19 | `03_body_limbs/arm_L.png` (or `arm_L_pose2.png`) | `(680, 570)` | 画面右の腕。手ふり時はここを回転・上下 |
| 20 | `04_head_face/face_base.png` | `(492, 420)` | 顔ベース |
| 21 | `04_head_face/blush_R.png` | `(492, 420)` | 頬染め（画面左）。`alpha = blush` |
| 22 | `04_head_face/blush_L.png` | `(492, 420)` | 頬染め（画面右）。`alpha = blush` |
| 23 | `07_mouth/mouth_*.png` | `(492, 420)` | 表情・母音差分を切替 |
| 24 | `05_eyes/eye_R_*` | `(472, 416)` | 画面左の目パーツ群（下記 §3） |
| 25 | `05_eyes/eye_L_*` | `(584, 416)` | 画面右の目パーツ群（下記 §3） |
| 26 | `09_props_fx/prop_blush_lines.png` | `(492, 420)` | 照れ線（表示時 `alpha=0.92`） |
| 27 | `09_props_fx/prop_tears.png` | `(492, 420)` | 涙（表示時 `alpha=0.95`、上下に微揺れ） |
| 28 | `02_hair/hair_bangs.png` | `(492, 280)` | 前髪。`pBangs`で揺れ |
| 29 | `02_hair/hair_side_L_ribbon.png` | `(610, 350)` | 前髪・左横髪リボン。`pHairRibL`で揺れ |
| 30 | `06_brows/brow_R*.png` | `(492, 420)` | **前髪前面・`alpha=0.82`** |
| 31 | `06_brows/brow_L*.png` | `(492, 420)` | **前髪前面・`alpha=0.82`** |
| 32 | `08_hat_accessories/hat_front.png` | `(492, 400)` | 帽子のつば・前面（前髪・眉より前面） |
| 33 | `08_hat_accessories/acc_hat_flower.png` | `(340, 240)` | 帽子花飾り。`pHatFlower`で揺れ |
| 34 | `09_props_fx/prop_sweat.png` | `(492, 420)` | 汗マーク（最前面FX） |
| 35 | `09_props_fx/prop_anger.png` | `(350, 320)` | 怒りマーク（最前面FX、拍動スケール） |

## 3. 目の内部レイヤー順（`side` = `R` または `L`）
- 閉目・微笑み目・ジト目時は専用単一PNGに切替：
  - `eye_{side}_closed.png`
  - `eye_{side}_closed_smile.png`
  - `eye_{side}_half.png`
- 開目時の重ね順（背面 → 前面）：
  1. `eye_{side}_sclera.png`（`scaleY = effOpen`）
  2. `eye_{side}_iris.png`（視線追従 `eyeX, eyeY` + `scaleY`）
  3. `eye_{side}_highlight_main.png`（`eyeX*0.65, eyeY*0.65` + `scaleY`）
  4. `eye_{side}_starry.png`（FX有効時のみ）
  5. `eye_{side}_lashes_lower.png`
  6. `eye_{side}_lashes_upper.png`（`dy = (1 - effOpen) * 6`）
  7. `eye_{side}_crease.png`（`dy = (1 - effOpen) * 3`）
- **自動まばたきガード**: `wink` / `smile` / `pout` の表情中は自動まばたきを無効化し、手動 `eyeOpen` のみ適用。

## 4. 脚差分のクリップ・反転ルール
- **デフォルト脚組み**: `leg_L` + `shoe_L` → `leg_R` + `shoe_R` の順で描画。
- **脚組みなおし（左右反転）**: `y >= 724` で矩形クリップし、`x = 415.0` を軸に `scaleX = -1` で水平反転。
- **脚下ろし差分（`useDownLegs`）**: `y >= 736` で矩形クリップし、`leg_L_down.png` / `leg_R_down.png` を `dx = +36, dy = +8` で描画。連動して `skirt_frill.png` を `dx = +12, dy = +28, rot = +0.14 rad` へ下ろす。

## 5. ばね物理演算（12チャンネル）
シミュレータで使用している2次ばね定数（`acc = -k*x - d*v - headVelX*inp + gust + extraForce`）：

| チャンネル | k (剛性) | d (減衰) | inp (頭部速度入力) | 連結・備考 |
|---|---:|---:|---:|---|
| `bangs` | 44 | 6.2 | 0.09 | `hair_bangs` |
| `sideL` | 30 | 4.8 | 0.15 | `hair_side_L` |
| `sideR` | 27 | 4.6 | 0.16 | `hair_side_R` |
| `backHair` | 18 | 3.8 | 0.22 | `hair_back_core` / `hair_back_sheen` |
| `hat` | 36 | 5.8 | 0.11 | `hat_back` / `hat_front` |
| `hatFlower` | 48 | 6.5 | 0.07 | `extraForce = pHat * 1.8` |
| `skirt` | 24 | 4.2 | 0.14 | `extraForce = bodyBounce * 0.12 * 3.5` |
| `frill` | 32 | 4.4 | 0.18 | `extraForce = pSkirt * 2.2 + pBounce * 4.5` |
| `waistRib` | 38 | 3.6 | 0.22 | `extraForce = pFrill * 1.5` |
| `skirtRibR` | 34 | 3.4 | 0.25 | `extraForce = pFrill * 1.8` |
| `hairRibL` | 42 | 3.8 | 0.20 | `extraForce = pSideL * 2.4` |
| `chestGem` | 52 | 4.8 | 0.08 | `extraForce = -headVelX * 0.04 + pBounce * 2.0` |

## 6. 表情プリセット対応表（主な差分）
- `idle`: `brow_R/L`, `mouth_closed`, 通常目
- `nod`: `mouth_closed_smirk`, 頷きピーク時に閉目
- `tilt`: `brow_R_raised`, `mouth_closed_smirk`, 首傾げ `Z=+8.5°`
- `wink`: `eye_L_closed_smile`, `brow_R/L_raised`, `mouth_tongue_out`
- `smile`: `eye_R/L_closed_smile`, `brow_R/L_raised`, `mouth_vowel_e`, `prop_blush_lines`
- `pout`: `eye_R/L_half`, `brow_R/L_angry`, `mouth_pout`, `prop_blush_lines`
- `angry`: `brow_R/L_angry`, `mouth_closed_frown`, `prop_anger`

## 7. 予備・未使用フォルダについて
- `10_rig_v4/` は別案（素体＋分離衣装）の検証用アセットで、現在のv3シミュレータでは使用していません。
- `08_hat_accessories/ribbon_L.png` / `ribbon_R.png`、`04_head_face/nose.png`、`05_eyes/eye_*_pupil.png` / `eye_*_highlight_sub.png`、`07_mouth/mouth_cavity.png` / `mouth_teeth.png` / `mouth_tongue.png` はZIPに同梱されていますが、現行シミュレータでは未使用の拡張用素材です。
