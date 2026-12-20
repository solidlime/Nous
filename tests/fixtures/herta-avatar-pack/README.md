ヘルタのパーツ分解画像（`prototype/webui-mock/assets/herta_parts/`）から組んだアバターパック。

- 再生成: `uv run python scripts/make_herta_avatar_pack.py`
- 元絵の合成: `prototype/webui-mock/assets/char-herta.png`（body + arm_R + arm_L + head を重ねたもの）
- 構成: `body_base` / `arm_R` / `arm_L` / `head`（目・口・頬を抜いた下地）、`hair_bangs`、
  `eye_{L,R}_{sclera,closed,starry}`、`mouth_{closed,cavity,pout}`、`blush_{L,R}`
