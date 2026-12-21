# nanobanana 追加分（2回目）: 足りないパーツ + brow_R_raised の作り直し

前回と同じ元絵（1770x2187 の透過イラスト）を添付して、下のプロンプトをそのまま貼る。
出力キャンバスは前回と同じ **895x1108** に揃えさせる（ずれたらこっちで 895x1108 に合わせて配置し直す）。

## プロンプト（英語のまま貼る）

```
Use the attached illustration as the ONLY source of truth. It shows a chibi anime girl (Herta) with a large purple witch hat, long pale-lavender hair, purple eyes, sitting with legs crossed, dark purple dress, stockings and boots.

I already have most parts from a previous run. This time I ONLY need the 17 parts listed below.

Rules for every part:
- One PNG per part, RGBA, fully transparent background, canvas size 895x1108 (the same canvas as the previous run: the illustration scaled to height 1108).
- The part must be pixel-aligned to that 895x1108 canvas, exactly where it sits in the illustration.
- Outside the part the canvas must be completely transparent.
- Keep existing transparent gaps transparent (do not fill).
- No text, no labels, no borders, no extra decoration.
- Cut ONLY that part: where it overlaps something else, leave a transparent hole instead of including the other thing.

Parts (all 17):

1. brow_R_raised.png — the eyebrow above the VIEWER-LEFT eye (the eye lower on the canvas, around x=372-455, y=370-418 in the 895x1108 canvas). Same shape and thickness as the neutral brow above that eye, but raised / lifted higher. It must sit at the viewer-LEFT brow position (around x=370-440, y=300-345 in the 895x1108 canvas). Do NOT put it at the viewer-right brow position.
2. eye_L_iris.png — the viewer-RIGHT eye (upper-right eye, around x=500-590, y=310-365): ONLY the iris + pupil + highlight, no sclera (white), no lashes, no eyelid line.
3. eye_R_iris.png — the viewer-LEFT eye (lower-left eye, around x=372-455, y=370-418): ONLY the iris + pupil + highlight, no sclera, no lashes, no eyelid line.
4. eye_L_lashes_upper.png — the upper eyelashes of the viewer-RIGHT eye, alone.
5. eye_R_lashes_upper.png — the upper eyelashes of the viewer-LEFT eye, alone.
6. eye_L_lashes_lower.png — the lower eyelashes of the viewer-RIGHT eye, alone.
7. eye_R_lashes_lower.png — the lower eyelashes of the viewer-LEFT eye, alone.
8. mouth_teeth.png — a small set of white upper teeth drawn in the same line/color style, sized to fit inside the existing open mouth (mouth_cavity), placed at the mouth position (around x=480-520, y=395-435).
9. mouth_tongue.png — a small pink tongue in the same style, sized to fit inside the existing open mouth, placed at the mouth position.
10. neck_shadow.png — the shadow under the chin on the neck, alone (the darker area where the head casts a shadow on the neck).
11. skirt.png — the skirt part of the dress, cut out alone (transparent where the legs/arms cover it).
12. waist_ribbon.png — the bow ribbon at the waist, cut out alone.
13. ribbon_L.png — the ribbon bow on the viewer-RIGHT side of the hat, cut out alone.
14. ribbon_R.png — the ribbon bow on the viewer-LEFT side of the hat, cut out alone.
15. prop_sweat.png — a small anime sweat drop. This does NOT exist in the illustration: draw it new in the same line weight and color palette as the illustration. Place it centered in the canvas (around 60x90 px).
16. prop_anger.png — a small anime anger vein mark (four curved strokes). Same style as above. Centered in the canvas (around 70x70 px).
17. prop_blush_lines.png — small anime blush lines (three short diagonal strokes) in the same style. Centered in the canvas (around 80x50 px).

Finally:
- Put all 17 PNG files into a single ZIP named herta_parts2.zip.
- Upload herta_parts2.zip to Google Drive and share the link.
```

## 注意

- `brow_R_raised` は前回 L の位置に出てしまったので、今回は「viewer-left（キャンバス上は下側の目）の眉位置」と明記してある。座標も書いた。
- `eye_*_iris` / `eye_*_lashes_*` は切り抜きが難しいので、取れなければ後でこっちで合成する（虹彩は目全体から自動分離できる）。
- `prop_sweat` / `prop_anger` / `prop_blush_lines` は元絵に無いので新規描画。スタイルが合ってれば位置は自由（こっちで配置する）。
- `skirt` / `waist_ribbon` / `ribbon_L/R` は元絵にあるので切り抜き。
- 出力サイズが 895x1108 でなくても、縦横比さえ合っていれば 895x1108 にリサイズして使える。
