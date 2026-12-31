/* 記憶の関係グラフ。canvas 2D に自前で力学モデルを描く。
 *
 * 旧 `static/features/graph.js`（1,612行）は vis-network を unpkg の CDN から
 * 読んでいた（今の CSP は `script-src 'self'` で CDN ホストを持たない）。
 * 読んでいた。オフラインだと「インターネット接続を確認してください」としか
 * 出せない代物で、移植すると欠陥ごと持ってくることになる（#223）。
 * ここで要るのは「記憶がどう繋がっているか」と「書込みに合わせて光る」の2つだけ
 * なので、依存ゼロで書く。フィルタとドラッグは持たない（自動レイアウトのみ）。
 *
 * 描画と力学を分けてあるのは、力学を DOM 無しで検証するため。
 */

/** ノードの色。感情が付いていれば感情の色、無ければ既定。 */
export function nodeColor(node) {
  if (node?.kind === "entity") return "#7fd6c2";
  const emo = String(node?.emotion || "").toLowerCase();
  const table = {
    joy: "#e6c05a",
    happy: "#e6c05a",
    trust: "#63d29b",
    curious: "#7aa2ff",
    surprise: "#7aa2ff",
    fear: "#a58cff",
    sadness: "#6f8fd6",
    anger: "#ff8f8f",
    disgust: "#b08f7a",
  };
  return table[emo] || "#7aa2ff";
}

/** ノードの半径。重要度で太らせるが、差が出すぎないよう 2.5〜5.5 に収める。
 *  これ以上小さくするとクリックが当たらない（ヒット判定は半径 + 8px）。 */
export function nodeRadius(node) {
  if (node?.kind === "entity") {
    const raw = Number(node?.mention_count ?? 0);
    const count = Number.isFinite(raw) ? Math.max(0, raw) : 0;
    return 2.5 + Math.min(1, Math.log1p(count) / Math.log1p(100)) * 2.5;
  }
  const imp = Number(node?.importance ?? 0.5);
  const clamped = Number.isFinite(imp) ? Math.min(1, Math.max(0, imp)) : 0.5;
  return 2.5 + clamped * 3;
}

/** グラフの初期配置。円周に等間隔で置く（乱数を使わない＝毎回同じ絵になる）。 */
export function seedPositions(nodes, { width, height }) {
  // 円ではなく楕円に置く。キャンバスの縦横比に合わせておくと、力学モデルが
  // 等方でも横長の枠を埋めやすい（真円から始めると円のまま落ち着く）。
  const cx = width / 2;
  const cy = height / 2;
  const rx = width * 0.36;
  const ry = height * 0.36;
  const n = Math.max(1, nodes.length);
  return nodes.map((_, i) => {
    const a = (i / n) * Math.PI * 2;
    return { x: cx + Math.cos(a) * rx, y: cy + Math.sin(a) * ry, vx: 0, vy: 0 };
  });
}

/**
 * 力学モデルを1ステップ進める。戻り値は新しい座標（引数は壊さない）。
 *
 * Fruchterman-Reingold の形にしている。自前のばね＋反発だと自然長を短辺から
 * 決めることになり、横長のキャンバスで絵が中央に塌縮した（実測: 1375×458 で
 * 24 ノードが 80px の円に潰れた）。FR は理想距離 k = √(面積/ノード数) を
 * 基準にするので、ノード数が変わってもキャンバスを埋める。
 *
 * 決定的（乱数を使わない）。200 件なら全対で 20,000 回の距離計算。
 */
export function stepLayout(positions, edges, { width, height, alpha = 1 }) {
  const n = positions.length;
  const cx = width / 2;
  const cy = height / 2;
  const next = positions.map((p) => ({ x: p.x, y: p.y, vx: p.vx, vy: p.vy }));
  if (n === 0) return next;

  // 理想距離。ノード1つが占める面積の平方根。
  const k = Math.sqrt((width * height) / n);
  const k2 = k * k;
  const CENTER = 0.0015; // 中央への引力。強すぎると固まり、弱いと外へ押される
  const DAMP = 0.85;

  for (let i = 0; i < n; i++) {
    for (let j = i + 1; j < n; j++) {
      let dx = next[i].x - next[j].x;
      let dy = next[i].y - next[j].y;
      let d2 = dx * dx + dy * dy;
      if (d2 < 1e-6) {
        // 完全に重なった組は決定的に剥がす（乱数だと絵が揺れる）。
        dx = (i - j) * 0.5 + 0.5;
        dy = (j - i) * 0.5 + 0.5;
        d2 = dx * dx + dy * dy;
      }
      const d = Math.sqrt(d2);
      const f = k2 / d; // 反発 k²/d。d が小さいほど強い
      const ux = dx / d;
      const uy = dy / d;
      next[i].vx += ux * f;
      next[i].vy += uy * f;
      next[j].vx -= ux * f;
      next[j].vy -= uy * f;
    }
  }

  for (const e of edges) {
    const a = next[e.source];
    const b = next[e.target];
    if (!a || !b || a === b) continue;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const d = Math.hypot(dx, dy) || 1;
    const f = (d * d) / k; // 引力 d²/k。遠いほど強い
    const ux = dx / d;
    const uy = dy / d;
    a.vx += ux * f;
    a.vy += uy * f;
    b.vx -= ux * f;
    b.vy -= uy * f;
  }

  // alpha は温度。k²/d は近距離で非常に大きいので、力をそのまま足すと暴れる。
  // 1 ステップの移動量を k の半分で頭打ちにし、温度で縮める。
  const step = Math.max(0.05, alpha);
  const cap = k * 0.5;
  for (let i = 0; i < n; i++) {
    const p = next[i];
    p.vx += (cx - p.x) * CENTER;
    p.vy += (cy - p.y) * CENTER;
    p.vx *= DAMP;
    p.vy *= DAMP;
    const len = Math.hypot(p.vx, p.vy);
    const scale = len > cap ? cap / len : 1;
    p.x += p.vx * scale * step;
    p.y += p.vy * scale * step;
    // 画面外へ逃げないよう縁で止める。
    p.x = Math.min(width - 4, Math.max(4, p.x));
    p.y = Math.min(height - 4, Math.max(4, p.y));
  }

  return next;
}

/** 辺の配列を「ノード添字の組」に直す。未知のキーは落とす。 */
export function edgeIndex(nodes, edges) {
  const at = new Map();
  nodes.forEach((n, i) => at.set(n.key, i));
  const out = [];
  for (const e of edges) {
    const s = at.get(e.source);
    const t = at.get(e.target);
    if (s === undefined || t === undefined || s === t) continue;
    out.push({ ...e, source: s, target: t });
  }
  return out;
}

/** 辺の色。オントロジー辺だけ紫寄りで目立たせる。 */
export function edgeColor(edge) {
  return edge?.type === "ontology" ? "rgba(155,140,255,0.55)" : "rgba(122,162,255,0.18)";
}

/** 辺の太さ。オントロジー辺だけ太い。 */
export function edgeWidth(edge) {
  return edge?.type === "ontology" ? 1.6 : 1;
}

/** 辺のラベル。オントロジー辺は述語、それ以外は空。 */
export function edgeLabel(edge) {
  return edge?.type === "ontology" ? String(edge?.relation ?? "") : "";
}

/** クリック位置に一番近いノードの添字。半径 + 8px 以内だけ拾う。
 *  見た目より広めに取るのは、小さな点を正確に押すのは無理だから。 */
export function hitTest(positions, nodes, x, y) {
  let best = -1;
  let bestD = Infinity;
  for (let i = 0; i < positions.length; i++) {
    const d = Math.hypot(positions[i].x - x, positions[i].y - y);
    const reach = nodeRadius(nodes[i]) + 8;
    if (d <= reach && d < bestD) {
      best = i;
      bestD = d;
    }
  }
  return best;
}

/**
 * 発火（wiring）イベントから、光らせるノードのキーを集める。
 *
 * サーバーの契約（`nous/domain/memory/wiring_events.py`）では `source` が
 * 起点の記憶キー、`target` が相手。`propagate` / `converge` も同じ向き。
 */
export function flashKeys(ev) {
  if (!ev || typeof ev !== "object") return [];
  const out = [];
  if (typeof ev.source === "string" && ev.source) out.push(ev.source);
  if (typeof ev.target === "string" && ev.target) out.push(ev.target);
  return out;
}

/** 光り終わるまでのミリ秒。長すぎると常時光って「発火」に見えない。 */
export const FLASH_MS = 900;

/** 座標をキャンバスに合わせて一様に拡大し、中央へ寄せる。
 *
 * 力学モデルは等方なので、横長のキャンバスでも絵は円くなる（実測:
 * 1375×458 に 24 ノードを置くと 397×447。縦は埋まるが横は 3 割）。
 * 力をいじって横に伸ばすと形が歪むので、**形はそのまま**に一様倍率だけ
 * 掛けて収める。縦横で別々の倍率にするとグラフが歪んで距離が嘘になる。
 *
 * 潰れた配置（全部同じ点）では拡大しない。倍率が爆発して点が飛ぶため。
 */
export function fitToCanvas(positions, { width, height, padding = 24 }) {
  if (positions.length === 0) return positions;
  const xs = positions.map((p) => p.x);
  const ys = positions.map((p) => p.y);
  const minX = Math.min(...xs);
  const maxX = Math.max(...xs);
  const minY = Math.min(...ys);
  const maxY = Math.max(...ys);
  const w = maxX - minX;
  const h = maxY - minY;
  const availW = Math.max(1, width - padding * 2);
  const availH = Math.max(1, height - padding * 2);

  // 形が無い（1点 or 一直線）なら倍率を決められない。位置はそのまま。
  if (w < 1 && h < 1) return positions;
  const scale = Math.min(w > 1 ? availW / w : Infinity, h > 1 ? availH / h : Infinity);
  if (!Number.isFinite(scale) || scale <= 0) return positions;

  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  return positions.map((p) => ({
    ...p,
    x: width / 2 + (p.x - cx) * scale,
    y: height / 2 + (p.y - cy) * scale,
  }));
}
