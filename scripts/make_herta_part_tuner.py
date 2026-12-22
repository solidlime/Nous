#!/usr/bin/env python3
"""ヘルタのパーツ位置・角度チューナー HTML を生成する。

- 素材は herta_fullset_v3（元絵そのまま）＋ make_herta_avatar_pack.PARTS の z 順
- 現在の TRANSFORMS を初期値として埋め込み、いじった結果を Python の TRANSFORMS dict で吐く
- 出力: prototype/webui-mock/assets/herta_part_tuner.html（単一ファイル・画像埋め込み）

使い方: uv run python scripts/make_herta_part_tuner.py [出力パス]
"""

from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_herta_avatar_pack as pack  # noqa: E402

OUT = pack.ROOT / "prototype/webui-mock/assets/herta_part_tuner.html"


def _data_uri(arr) -> str:
    buf = io.BytesIO()
    Image.fromarray(arr, "RGBA").save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _parts_payload() -> dict:
    index = {p.stem: p for p in sorted(pack.SRC_PARTS.rglob("*.png"))}
    parts = []
    for part_id, src_id, group, z, _cols, _rows in pack.PARTS:
        arr = pack._load(index[src_id])
        x0, y0, x1, y1 = pack._bbox(arr)
        crop = arr[y0:y1, x0:x1]
        tf = pack.TRANSFORMS.get(part_id, {})
        parts.append(
            {
                "id": part_id,
                "group": group,
                "z": z,
                "x": x0,
                "y": y0,
                "w": x1 - x0,
                "h": y1 - y0,
                "img": _data_uri(crop),
                "visible": part_id not in pack.DEFAULT_HIDDEN,
                "clip": pack.CLIP_BY.get(part_id, ""),
                "opacity": pack._opacity(part_id),
                "tf": {
                    "dx": float(tf.get("dx", 0)),
                    "dy": float(tf.get("dy", 0)),
                    "angle": float(tf.get("angle", 0)),
                    "flip": bool(tf.get("flip", False)),
                },
            }
        )
    return {"w": pack.CANVAS_W, "h": pack.CANVAS_H, "parts": parts}


TEMPLATE = r"""<!doctype html>
<html lang="ja"><meta charset="utf-8"><title>ヘルタ パーツ配置チューナー</title>
<style>
:root{color-scheme:dark}
body{background:#14121a;color:#e9e6f2;font:13px system-ui,sans-serif;margin:14px;display:flex;gap:16px;align-items:flex-start}
#stage{position:relative;flex:0 0 auto}
canvas#cv{background:#2a2735;border-radius:8px;display:block;cursor:crosshair;touch-action:none}
.panel{display:flex;flex-direction:column;gap:8px;width:340px}
.row{display:grid;grid-template-columns:56px 1fr 64px;gap:6px;align-items:center}
input[type=range]{width:100%}
input[type=number]{width:64px;background:#1f1c29;color:#e9e6f2;border:1px solid #3a3550;border-radius:5px;padding:2px 4px}
button{background:#2b2640;color:#e9e6f2;border:1px solid #4a4270;border-radius:6px;padding:5px 9px;cursor:pointer}
button:hover{background:#3a3357}
#list{max-height:300px;overflow:auto;border:1px solid #332e47;border-radius:6px;padding:4px;display:flex;flex-direction:column;gap:2px}
.item{display:flex;align-items:center;gap:6px;padding:2px 4px;border-radius:4px;cursor:pointer;font-size:12px}
.item:hover{background:#241f36}
.item.sel{background:#3a2f6a;outline:1px solid #7a63ff}
.item .z{color:#8e86a8;width:26px;text-align:right}
.item .nm{flex:1;font-family:ui-monospace,monospace}
.item .mod{color:#ffd479}
textarea{width:100%;height:130px;background:#1f1c29;color:#e9e6f2;border:1px solid #3a3550;border-radius:6px;font-family:ui-monospace,monospace;font-size:11px}
h3{margin:4px 0 0;font-size:12px;color:#b9a7ff}
.hint{font-size:11px;color:#9b93b3;line-height:1.5}
</style>
<div id="stage">
  <canvas id="cv"></canvas>
  <div class="hint" style="margin-top:6px">クリックでパーツ選択／ドラッグで移動／矢印キーで1pxずらす／Shift+矢印で10px／F キーかボタンで左右反転<br>角度はスライダー。いじった結果を下のテキストからコピーしてチャットに貼ってちょうだい。</div>
</div>
<div class="panel">
  <div><b id="selname">（パーツを選択）</b> <span id="selz" class="hint"></span></div>
  <div class="row"><span>dx</span><input type="range" id="dx" min="-300" max="300" step="1" value="0"><input type="number" id="dxn" step="1" value="0"></div>
  <div class="row"><span>dy</span><input type="range" id="dy" min="-300" max="300" step="1" value="0"><input type="number" id="dyn" step="1" value="0"></div>
  <div class="row"><span>角度°</span><input type="range" id="ang" min="-180" max="180" step="0.5" value="0"><input type="number" id="angn" step="0.5" value="0"></div>
  <div class="row" style="grid-template-columns:56px 1fr"><span>左右反転</span><button id="flipbtn" style="padding:4px 10px">⇄ 反転: OFF</button><input type="checkbox" id="flip" hidden></div>
  <div style="display:flex;gap:6px;flex-wrap:wrap">
    <button id="resetpart">このパーツをリセット</button>
    <button id="solo">このパーツだけ表示</button>
    <button id="showall">全部表示</button>
  </div>
  <h3>パーツ（上＝手前 / チェックで表示切替）</h3>
  <div id="list"></div>
  <h3>出力（TRANSFORMS）</h3>
  <textarea id="out" readonly></textarea>
  <button id="copy">コピー</button>
</div>
<script>
const D = __DATA__;
const cv = document.getElementById('cv');
const ctx = cv.getContext('2d');
const W = D.w, H = D.h;
cv.width = W; cv.height = H;
const scale = Math.min(0.62, (window.innerHeight - 90) / H);
cv.style.width = Math.round(W * scale) + 'px';
cv.style.height = Math.round(H * scale) + 'px';

const imgs = {}, canv = {}, pix = {};
let ready = 0;
for (const p of D.parts) {
  const im = new Image();
  im.onload = () => {
    ready++;
    // 当たり判定用に画素を取っておく
    const c = document.createElement('canvas'); c.width = p.w; c.height = p.h;
    const cc = c.getContext('2d'); cc.drawImage(im, 0, 0);
    canv[p.id] = c;
    if (ready === D.parts.length) draw();
  };
  im.src = p.img;
  imgs[p.id] = im;
}
const tf = {};
const vis = {};
for (const p of D.parts) { tf[p.id] = {...p.tf}; vis[p.id] = p.visible; }

let sel = null;

function partById(id) { return D.parts.find(p => p.id === id); }
function sortedAsc() { return [...D.parts].sort((a, b) => a.z - b.z || a.id.localeCompare(b.id)); }

function drawPartOn(c, p, t) {
  const cx = p.x + p.w / 2 + t.dx, cy = p.y + p.h / 2 + t.dy;
  c.save();
  c.translate(cx, cy);
  if (t.flip) c.scale(-1, 1);
  c.rotate(-t.angle * Math.PI / 180);
  c.globalAlpha = p.opacity ?? 1;
  c.drawImage(imgs[p.id], -p.w / 2, -p.h / 2);
  c.restore();
}

const clipCv = document.createElement('canvas'); clipCv.width = W; clipCv.height = H;
const clipCtx = clipCv.getContext('2d');

function draw() {
  if (ready < D.parts.length) return;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, W, H);
  for (const p of sortedAsc()) {
    if (!vis[p.id]) continue;
    const t = tf[p.id];
    if (p.clip && vis[p.clip]) {
      clipCtx.setTransform(1, 0, 0, 1, 0, 0);
      clipCtx.globalCompositeOperation = 'source-over';
      clipCtx.clearRect(0, 0, W, H);
      drawPartOn(clipCtx, p, t);
      clipCtx.globalCompositeOperation = 'destination-in';
      drawPartOn(clipCtx, partById(p.clip), tf[p.clip]);
      clipCtx.globalCompositeOperation = 'source-over';
      ctx.drawImage(clipCv, 0, 0);
    } else {
      drawPartOn(ctx, p, t);
    }
  }
  if (sel) { // 選択パーツの中心に十字
    const p = partById(sel), t = tf[sel];
    const cx = p.x + p.w / 2 + t.dx, cy = p.y + p.h / 2 + t.dy;
    ctx.save(); ctx.strokeStyle = '#ffd479'; ctx.lineWidth = 1.5; ctx.globalAlpha = .9;
    ctx.beginPath(); ctx.moveTo(cx - 9, cy); ctx.lineTo(cx + 9, cy); ctx.moveTo(cx, cy - 9); ctx.lineTo(cx, cy + 9); ctx.stroke(); ctx.restore();
  }
  renderOut();
}

function localPoint(p, t, x, y) {
  let u = x - (p.x + p.w / 2 + t.dx), v = y - (p.y + p.h / 2 + t.dy);
  const a = t.angle * Math.PI / 180, ca = Math.cos(a), sa = Math.sin(a);
  const ru = u * ca - v * sa, rv = u * sa + v * ca;
  u = ru; v = rv;
  if (t.flip) u = -u;
  return [u + p.w / 2, v + p.h / 2];
}

function hitTest(x, y) {
  const list = sortedAsc().reverse();
  for (const p of list) {
    if (!vis[p.id]) continue;
    const [lx, ly] = localPoint(p, tf[p.id], x, y);
    if (lx < 0 || ly < 0 || lx >= p.w || ly >= p.h) continue;
    const d = canv[p.id].getContext('2d').getImageData(Math.floor(lx), Math.floor(ly), 1, 1).data;
    if (d[3] > 12) return p.id;
  }
  return null;
}

function evPos(e) {
  const r = cv.getBoundingClientRect();
  return [ (e.clientX - r.left) * (W / r.width), (e.clientY - r.top) * (H / r.height) ];
}

let drag = null;
cv.addEventListener('pointerdown', (e) => {
  const [x, y] = evPos(e);
  const id = hitTest(x, y);
  if (id) { select(id); drag = { x, y, dx: tf[id].dx, dy: tf[id].dy }; cv.setPointerCapture(e.pointerId); }
});
cv.addEventListener('pointermove', (e) => {
  if (!drag || !sel) return;
  const [x, y] = evPos(e);
  tf[sel].dx = Math.round(drag.dx + (x - drag.x));
  tf[sel].dy = Math.round(drag.dy + (y - drag.y));
  syncInputs(); draw();
});
cv.addEventListener('pointerup', () => { drag = null; });

const $ = (id) => document.getElementById(id);
const inputs = { dx: $('dx'), dxn: $('dxn'), dy: $('dy'), dyn: $('dyn'), ang: $('ang'), angn: $('angn'), flip: $('flip') };

function syncInputs() {
  if (!sel) return;
  const t = tf[sel];
  inputs.dx.value = t.dx; inputs.dxn.value = t.dx;
  inputs.dy.value = t.dy; inputs.dyn.value = t.dy;
  inputs.ang.value = t.angle; inputs.angn.value = t.angle;
  inputs.flip.checked = t.flip;
  const fb = $('flipbtn');
  fb.textContent = '⇄ 反転: ' + (t.flip ? 'ON' : 'OFF');
  fb.style.background = t.flip ? '#5b3fa8' : '#2a2a3a';
  fb.style.color = '#fff';
  fb.style.border = '1px solid ' + (t.flip ? '#b39dff' : '#555');
}

function select(id) {
  sel = id;
  $('selname').textContent = id;
  $('selz').textContent = 'z=' + partById(id).z;
  for (const el of document.querySelectorAll('.item')) el.classList.toggle('sel', el.dataset.id === id);
  syncInputs(); draw();
}

function setField(k, v) {
  if (!sel) return;
  const t = tf[sel];
  if (k === 'flip') t.flip = v; else t[k] = Number(v) || 0;
  syncInputs(); draw();
}
inputs.dx.addEventListener('input', e => setField('dx', e.target.value));
inputs.dxn.addEventListener('input', e => setField('dx', e.target.value));
inputs.dy.addEventListener('input', e => setField('dy', e.target.value));
inputs.dyn.addEventListener('input', e => setField('dy', e.target.value));
inputs.ang.addEventListener('input', e => setField('angle', e.target.value));
inputs.angn.addEventListener('input', e => setField('angle', e.target.value));
inputs.flip.addEventListener('change', e => setField('flip', e.target.checked));
$('flipbtn').addEventListener('click', () => { if (!sel) return; setField('flip', !tf[sel].flip); });

window.addEventListener('keydown', (e) => {
  if (!sel || document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'TEXTAREA') return;
  const step = e.shiftKey ? 10 : 1;
  if (e.key === 'f' || e.key === 'F') { tf[sel].flip = !tf[sel].flip; syncInputs(); draw(); e.preventDefault(); return; }
  if (e.key === 'ArrowLeft') { tf[sel].dx -= step; }
  else if (e.key === 'ArrowRight') { tf[sel].dx += step; }
  else if (e.key === 'ArrowUp') { tf[sel].dy -= step; }
  else if (e.key === 'ArrowDown') { tf[sel].dy += step; }
  else return;
  e.preventDefault(); syncInputs(); draw();
});

function buildList() {
  const list = $('list');
  list.innerHTML = '';
  for (const p of sortedAsc().reverse()) {
    const el = document.createElement('div');
    el.className = 'item'; el.dataset.id = p.id;
    el.innerHTML = '<input type="checkbox" ' + (vis[p.id] ? 'checked' : '') + '><span class="z">' + p.z + '</span><span class="nm">' + p.id + '</span><span class="mod"></span>';
    el.querySelector('input').addEventListener('click', (e) => { e.stopPropagation(); vis[p.id] = e.target.checked; draw(); });
    el.addEventListener('click', () => select(p.id));
    list.appendChild(el);
  }
}

function fmt(v) { return Math.round(v * 100) / 100; }

function renderOut() {
  const lines = [];
  for (const p of sortedAsc()) {
    const t = tf[p.id];
    const base = p.tf;
    const changed = Math.abs(t.dx - base.dx) > 1e-6 || Math.abs(t.dy - base.dy) > 1e-6 || Math.abs(t.angle - base.angle) > 1e-6 || t.flip !== base.flip;
    const dirty = Math.abs(t.dx) > 1e-6 || Math.abs(t.dy) > 1e-6 || Math.abs(t.angle) > 1e-6 || t.flip;
    for (const el of document.querySelectorAll('.item')) {
      if (el.dataset.id === p.id) el.querySelector('.mod').textContent = dirty ? '●' : '';
    }
    if (!changed && !dirty) continue;
    const bits = [];
    if (Math.abs(t.dx) > 1e-6) bits.push('"dx": ' + fmt(t.dx));
    if (Math.abs(t.dy) > 1e-6) bits.push('"dy": ' + fmt(t.dy));
    if (Math.abs(t.angle) > 1e-6) bits.push('"angle": ' + fmt(t.angle));
    if (t.flip) bits.push('"flip": True');
    if (bits.length === 0) continue;
    lines.push('    "' + p.id + '": {' + bits.join(', ') + '},');
  }
  $('out').value = lines.length ? 'TRANSFORMS = {\n' + lines.join('\n') + '\n}' : 'TRANSFORMS = {}';
}

$('resetpart').addEventListener('click', () => { if (!sel) return; tf[sel] = {dx:0, dy:0, angle:0, flip:false}; syncInputs(); draw(); });
$('solo').addEventListener('click', () => { if (!sel) return; for (const p of D.parts) vis[p.id] = (p.id === sel); buildList(); draw(); });
$('showall').addEventListener('click', () => { for (const p of D.parts) vis[p.id] = p.visible; buildList(); draw(); });
$('copy').addEventListener('click', () => { $('out').select(); document.execCommand('copy'); });

buildList();
</script>
</html>
"""


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT
    payload = json.dumps(_parts_payload(), ensure_ascii=False)
    html = TEMPLATE.replace("__DATA__", payload)
    out.write_text(html, encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB, {len(payload)} chars payload)")


if __name__ == "__main__":
    main()
