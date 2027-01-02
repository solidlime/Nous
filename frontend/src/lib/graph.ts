/* 記憶の関係グラフの力学モデルと配色（graph.js の TS 移植 + Astral Observatory パレット）。 */
import type { GraphEdge, GraphNode } from "../api/types";

export interface Position {
  x: number;
  y: number;
  vx: number;
  vy: number;
}

export interface Size {
  width: number;
  height: number;
}

export interface IndexedEdge {
  source: number;
  target: number;
  type?: string;
  relation?: string;
  [k: string]: unknown;
}

/** ノードの色。感情が付いていれば感情の色、無ければ既定。 */
export function nodeColor(node: Partial<GraphNode> | null | undefined): string {
  if (node?.kind === "entity") return "#4dd9ff";
  const emo = String(node?.emotion || "").toLowerCase();
  const table: Record<string, string> = {
    joy: "#fbbf24",
    happy: "#fbbf24",
    trust: "#34d399",
    curious: "#4dd9ff",
    surprise: "#4dd9ff",
    fear: "#9d7cff",
    sadness: "#60a5fa",
    anger: "#fb7185",
    disgust: "#c084fc",
  };
  return table[emo] || "#4dd9ff";
}

export function nodeRadius(node: Partial<GraphNode> | null | undefined): number {
  if (node?.kind === "entity") {
    const raw = Number(node?.mention_count ?? 0);
    const count = Number.isFinite(raw) ? Math.max(0, raw) : 0;
    return 2.5 + Math.min(1, Math.log1p(count) / Math.log1p(100)) * 2.5;
  }
  const imp = Number(node?.importance ?? 0.5);
  const clamped = Number.isFinite(imp) ? Math.min(1, Math.max(0, imp)) : 0.5;
  return 2.5 + clamped * 3;
}

export function seedPositions(nodes: unknown[], { width, height }: Size): Position[] {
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

export function stepLayout(
  positions: Position[],
  edges: Array<{ source: number; target: number }>,
  { width, height, alpha = 1 }: Size & { alpha?: number },
): Position[] {
  const n = positions.length;
  const cx = width / 2;
  const cy = height / 2;
  const next = positions.map((p) => ({ x: p.x, y: p.y, vx: p.vx, vy: p.vy }));
  if (n === 0) return next;

  const k = Math.sqrt((width * height) / n);
  const k2 = k * k;
  const CENTER = 0.0015;
  const DAMP = 0.85;

  for (let i = 0; i < n; i++) {
    for (let j = i + 1; j < n; j++) {
      let dx = next[i].x - next[j].x;
      let dy = next[i].y - next[j].y;
      let d2 = dx * dx + dy * dy;
      if (d2 < 1e-6) {
        dx = (i - j) * 0.5 + 0.5;
        dy = (j - i) * 0.5 + 0.5;
        d2 = dx * dx + dy * dy;
      }
      const d = Math.sqrt(d2);
      const f = k2 / d;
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
    const f = (d * d) / k;
    const ux = dx / d;
    const uy = dy / d;
    a.vx += ux * f;
    a.vy += uy * f;
    b.vx -= ux * f;
    b.vy -= uy * f;
  }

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
    p.x = Math.min(width - 4, Math.max(4, p.x));
    p.y = Math.min(height - 4, Math.max(4, p.y));
  }

  return next;
}

export function edgeIndex(
  nodes: Array<Partial<GraphNode> & { key?: string }>,
  edges: GraphEdge[],
): IndexedEdge[] {
  const at = new Map<string, number>();
  nodes.forEach((n, i) => {
    if (n.key !== undefined) at.set(n.key, i);
  });
  const out: IndexedEdge[] = [];
  for (const e of edges) {
    const s = at.get(e.source);
    const t = at.get(e.target);
    if (s === undefined || t === undefined || s === t) continue;
    out.push({ ...e, source: s, target: t });
  }
  return out;
}

export function edgeColor(edge: Partial<GraphEdge> | null | undefined): string {
  return edge?.type === "ontology" ? "rgba(157,124,255,0.55)" : "rgba(77,217,255,0.18)";
}

export function edgeWidth(edge: Partial<GraphEdge> | null | undefined): number {
  return edge?.type === "ontology" ? 1.6 : 1;
}

export function edgeLabel(edge: Partial<GraphEdge> | null | undefined): string {
  return edge?.type === "ontology" ? String(edge?.relation ?? "") : "";
}

export function hitTest(
  positions: Position[],
  nodes: Array<Partial<GraphNode>>,
  x: number,
  y: number,
): number {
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

export function flashKeys(ev: unknown): string[] {
  if (!ev || typeof ev !== "object") return [];
  const e = ev as { source?: unknown; target?: unknown };
  const out: string[] = [];
  if (typeof e.source === "string" && e.source) out.push(e.source);
  if (typeof e.target === "string" && e.target) out.push(e.target);
  return out;
}

export const FLASH_MS = 900;

export function fitToCanvas(
  positions: Position[],
  { width, height, padding = 24 }: Size & { padding?: number },
): Position[] {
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
