# nanobanana: ヘルタ 全パーツ分解プロンプト（全部入り最強）

元絵（1770x2187 の透過イラスト）を添付して、下のプロンプトをそのまま貼る。
今あるパーツも含めて全部作り直させる。出力は透過PNG、最後に zip にして Google Drive へ。

## プロンプト（英語のまま貼る）

```
Use the attached illustration as the ONLY source of truth. It shows a chibi anime girl (Herta) with a large purple witch hat, long pale-lavender hair, purple eyes, sitting with legs crossed, dark purple dress, stockings and boots.

Split it into the separate layer parts listed below. Every part must be cut pixel-exactly from this image: same pose, same position, same scale, same colors, same line weight, same shading. Do NOT redraw, restyle, or change anything.

Rules:
- One PNG per part, RGBA, fully transparent background, canvas size 1770x2187 (the same as the input image), aligned pixel-perfect with the input image.
- Outside the part, the canvas must be completely transparent.
- Keep all existing transparent gaps (between hair strands, between ribbon loops, inside the hat) transparent — do not fill them.
- No text, no labels, no borders, no extra decorations.
- If a part is a cutout of something that sits on top of another part (hair over body, arm over body), make the cutout contain ONLY that part, with transparent holes where the lower part shows through.

Parts to produce (all of them, including the ones that already exist):

1. body_base.png — the whole body without the head and without the arms: torso, dress, skirt, legs, boots, and all body parts. The face area is blank skin (no eyes, no eyebrows, no mouth, no blush).
2. arm_L.png — the arm on the viewer's right (hand under the chin), alone on a transparent canvas.
3. arm_R.png — the arm on the viewer's left, alone on a transparent canvas.
4. head.png — the head only (face, hat, hair around the head), with the eyes, eyebrows and mouth as in the base image. No body.
5. hair_bangs.png — the front bangs / fringe layer that overlaps the face, cut out alone.
6. hair_side_L.png — the long side hair on the viewer's right, cut out alone (transparent where the body was).
7. hair_side_R.png — the long side hair on the viewer's left, cut out alone (transparent where the body was).
8. hair_back.png — the long back hair behind the shoulders and arms, cut out alone (transparent where the body was).
9. leg_L.png — the leg on the viewer's right (stocking and boot), cut out alone.
10. leg_R.png — the leg on the viewer's left (stocking and boot), cut out alone.
11. skirt.png — the skirt part of the dress, cut out alone (transparent where the legs were).
12. waist_ribbon.png — the bow ribbon at the waist, cut out alone.
13. ribbon_L.png — the ribbon bow on the viewer's right side of the hat, cut out alone.
14. ribbon_R.png — the ribbon bow on the viewer's left side of the hat, cut out alone.
15. head_browless.png — the same head as head.png, but with the two eyebrows erased (clean skin where the brows were).
16. brow_L.png — the eyebrow of the viewer-right eye, neutral shape, alone.
17. brow_R.png — the eyebrow of the viewer-left eye, neutral shape, alone.
18. brow_L_angry.png — the viewer-right eyebrow angled down toward the nose (angry).
19. brow_R_angry.png — the viewer-left eyebrow angled down toward the nose (angry).
20. brow_L_worried.png — the viewer-right eyebrow with the inner end raised (worried / shy).
21. brow_R_worried.png — the viewer-left eyebrow with the inner end raised (worried / shy).
22. brow_L_raised.png — the viewer-right eyebrow lifted high (surprised).
23. brow_R_raised.png — the viewer-left eyebrow lifted high (surprised).
24. eye_L_sclera.png — the viewer-right eye: white of the eye only (no iris, no pupil, no lashes).
25. eye_R_sclera.png — the viewer-left eye: white of the eye only.
26. eye_L_iris.png — the viewer-right eye: iris and pupil only, same colors as the base.
27. eye_R_iris.png — the viewer-left eye: iris and pupil only.
28. eye_L_closed.png — the viewer-right eye closed (eyelid line only, same style as the base).
29. eye_R_closed.png — the viewer-left eye closed.
30. eye_L_half.png — the viewer-right eye half-lidded (jitome): upper eyelid lowered to half height, same iris, pupil, highlight and lash style.
31. eye_R_half.png — the viewer-left eye half-lidded (jitome).
32. eye_L_starry.png — the viewer-right eye starry highlight overlay (sparkles only, transparent elsewhere).
33. eye_R_starry.png — the viewer-left eye starry highlight overlay.
34. eye_L_lashes_upper.png — the upper eyelashes of the viewer-right eye, alone.
35. eye_R_lashes_upper.png — the upper eyelashes of the viewer-left eye, alone.
36. eye_L_lashes_lower.png — the lower eyelashes of the viewer-right eye, alone.
37. eye_R_lashes_lower.png — the lower eyelashes of the viewer-left eye, alone.
38. blush_L.png — the blush on the viewer-right cheek, alone.
39. blush_R.png — the blush on the viewer-left cheek, alone.
40. mouth_closed.png — the closed mouth (the default small smile), alone.
41. mouth_cavity.png — the open mouth interior (dark inside of the mouth), alone.
42. mouth_pout.png — the pouting / small pursed mouth, alone.
43. mouth_smirk.png — the closed mouth with one corner raised (smirk), alone.
44. mouth_frown.png — the closed mouth with the corners turned down, alone.
45. mouth_o.png — a small open round "o" mouth (surprised), alone.
46. mouth_teeth.png — the teeth for the open mouth, alone.
47. mouth_tongue.png — the tongue for the open mouth, alone.
48. neck_shadow.png — the shadow under the chin on the neck, alone.
49. prop_sweat.png — a small anime sweat drop, drawn in the same line and color style as the illustration.
50. prop_anger.png — a small anime anger vein mark, same style.
51. prop_blush_lines.png — small anime blush lines (three short diagonal lines per cheek), same style.

Finally:
- Put all PNG files into a single ZIP file named herta_parts.zip.
- Upload herta_parts.zip to Google Drive and share the link.
```

## 注意

- 解像度がずれても、こっちで 895x1108 に合わせて配置し直せる。
- 1回で全部出ないときは、`1〜15`（体・頭・髪・衣装）、`16〜33`（眉・目）、`34〜51`（口・頬・小物）の3回に分けて頼むと通りやすい。
- 眉は元絵に描き込まれているので `head_browless.png`（眉なしの頭）を必ず一緒に頼む。
- `L` = 見た目右、`R` = 見た目左（既存パーツの命名に合わせる）。
- 衣装揺れ用の `skirt` / `waist_ribbon` / `ribbon_*` はエンジンの `ParamSkirtSway` / `ParamRibbonSway` に乗る。
- `eye_*_iris` / `eye_*_lashes_*` / `neck_shadow` / `prop_*` はエンジンが視線・まばたき・小物として扱える。
