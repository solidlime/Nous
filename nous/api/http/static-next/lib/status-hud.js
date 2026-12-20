/* ペルソナの状態 HUD（ゲーム風ステータス窓）。
 * 表示は overview の context/stats を hudStateFromOverview で正規化した値だけ。
 * 値の取得やタイミングは呼び出し側（dev.js）が持ち、ここは DOM と演出だけ。 */

const STATS = [
  {
    key: "fatigue",
    label: "疲労",
    path: "M12 3c1 3 4 4 4 8a4 4 0 0 1-8 0c0-1.5.6-2.4 1.4-3.4C10.2 9.3 11 6.5 12 3z",
  },
  {
    key: "heartRate",
    label: "心拍",
    path: "M2 12h4l2-5 4 10 2-5h8",
  },
  {
    key: "temp",
    label: "体温",
    path: "M12 3c3 4 5 6 5 9a5 5 0 0 1-10 0c0-3 2-5 5-9z",
    extra: true,
  },
  {
    key: "pain",
    label: "痛み",
    path: "M13 2 4 14h6l-1 8 9-12h-6l1-8z",
    extra: true,
  },
];

const EMOTION_PATH = "M12 20s-7-4.5-7-10a4 4 0 0 1 7-2.5A4 4 0 0 1 19 10c0 5.5-7 10-7 10z";

const numOrNull = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

function clampPct(v) {
  const n = numOrNull(v);
  if (n === null) return null;
  const scaled = n >= 0 && n <= 1 ? n * 100 : n;
  return clamp(scaled, 0, 100);
}

export function hudStateFromOverview(data) {
  const ctx = data?.context || {};
  const stats = data?.stats || {};
  const emotion =
    typeof ctx.emotion === "string" && ctx.emotion.trim()
      ? ctx.emotion.trim().toLowerCase()
      : "neutral";
  const rawIntensity = numOrNull(ctx.emotion_intensity);
  const pct = (v) => {
    const n = clampPct(v);
    return n === null ? null : Math.round(n);
  };
  return {
    emotion,
    intensity: rawIntensity === null ? null : clamp(rawIntensity, 0, 1),
    fatigue: pct(stats.fatigue),
    heartRate: pct(stats.heart_rate),
    temp: pct(stats.warmth),
    pain: pct(stats.pain),
  };
}

function icon(doc, path) {
  const svg = doc.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [k, v] of Object.entries({
    class: "hud-ico",
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  })) {
    svg.setAttribute(k, v);
  }
  const p = doc.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", path);
  svg.append(p);
  return svg;
}

const span = (doc, cls, text) => {
  const n = doc.createElement("span");
  n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

const normalize = (s) => ({
  emotion: typeof s?.emotion === "string" && s.emotion ? s.emotion : "neutral",
  intensity: numOrNull(s?.intensity),
  fatigue: numOrNull(s?.fatigue),
  heartRate: numOrNull(s?.heartRate),
  temp: numOrNull(s?.temp),
  pain: numOrNull(s?.pain),
});

export function createStatusHud(container, opts = {}) {
  const {
    doc = typeof document === "undefined" ? undefined : document,
    win = typeof window === "undefined" ? undefined : window,
  } = opts;
  if (!doc) throw new Error("createStatusHud requires document");

  const root = doc.createElement("div");
  root.className = "avatar-status";
  root.setAttribute("aria-label", "ペルソナの状態");

  const emoEl = doc.createElement("div");
  emoEl.className = "hud-row hud-emotion";
  emoEl.dataset.stat = "emotion";
  emoEl.dataset.emotion = "neutral";
  const evalEl = doc.createElement("b");
  evalEl.className = "hud-eval";
  evalEl.textContent = "neutral";
  const gauge = span(doc, "hud-gauge");
  gauge.setAttribute("aria-hidden", "true");
  const gaugeFill = doc.createElement("i");
  gauge.append(gaugeFill);
  const emoDelta = span(doc, "hud-delta");
  emoDelta.setAttribute("aria-hidden", "true");
  const evalNum = span(doc, "hud-num hud-eval-num", "—");
  emoEl.append(
    icon(doc, EMOTION_PATH),
    span(doc, "hud-lbl", "感情"),
    evalEl,
    gauge,
    emoDelta,
    evalNum,
  );

  const grid = doc.createElement("div");
  grid.className = "hud-grid";
  const statEls = {};
  for (const st of STATS) {
    const el = doc.createElement("div");
    el.className = st.extra ? "hud-stat extra" : "hud-stat";
    el.dataset.stat = st.key;
    const top = doc.createElement("div");
    top.className = "hud-top";
    const delta = span(doc, "hud-delta");
    delta.setAttribute("aria-hidden", "true");
    const num = span(doc, "hud-num", "—");
    top.append(icon(doc, st.path), span(doc, "hud-lbl", st.label), delta, num);
    const bar = span(doc, "hud-bar");
    bar.setAttribute("aria-hidden", "true");
    const fill = doc.createElement("i");
    fill.style.width = "0%";
    bar.append(fill);
    el.append(top, bar);
    grid.append(el);
    statEls[st.key] = { el, delta, num, fill };
  }
  root.append(emoEl, grid);
  container?.append(root);

  const rafIds = new Map();
  const flashTimers = new Map();
  const floatTimers = new Map();
  let disposed = false;

  const isReduced = () => Boolean(win?.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
  const now = () => win?.performance?.now?.() ?? performance.now();

  const cancelCount = (num) => {
    const id = rafIds.get(num);
    if (id == null) return;
    if (win?.cancelAnimationFrame) win.cancelAnimationFrame(id);
    else if (typeof cancelAnimationFrame === "function") cancelAnimationFrame(id);
    rafIds.delete(num);
  };

  const countTo = (num, from, to) => {
    cancelCount(num);
    if (isReduced() || from === to) {
      num.textContent = String(to);
      return;
    }
    const raf =
      win?.requestAnimationFrame?.bind(win) ??
      (typeof requestAnimationFrame === "function" ? requestAnimationFrame : null);
    if (!raf) {
      num.textContent = String(to);
      return;
    }
    const t0 = now();
    const dur = 320;
    const step = (t) => {
      rafIds.delete(num);
      if (disposed) return;
      const k = Math.min(1, (t - t0) / dur);
      const e = 1 - Math.pow(1 - k, 3);
      num.textContent = String(Math.round(from + (to - from) * e));
      if (k < 1) rafIds.set(num, raf(step));
      else num.textContent = String(to);
    };
    rafIds.set(num, raf(step));
  };

  const flash = (target) => {
    const prev = flashTimers.get(target);
    if (prev != null) clearTimeout(prev);
    target.classList.remove("hud-flash");
    void target.offsetWidth;
    target.classList.add("hud-flash");
    const id = setTimeout(() => {
      flashTimers.delete(target);
      target.classList.remove("hud-flash");
    }, 760);
    flashTimers.set(target, id);
  };

  const float = (deltaEl, text) => {
    const prev = floatTimers.get(deltaEl);
    if (prev != null) clearTimeout(prev);
    deltaEl.textContent = text;
    deltaEl.classList.remove("show");
    void deltaEl.offsetWidth;
    deltaEl.classList.add("show");
    const id = setTimeout(() => {
      floatTimers.delete(deltaEl);
      deltaEl.classList.remove("show");
    }, 950);
    floatTimers.set(deltaEl, id);
  };

  let prev = normalize(null);
  let hasPrev = false;

  const update = (state, { animate = false } = {}) => {
    if (disposed) return;
    const next = normalize(state);
    const change = animate && hasPrev && !isReduced();

    if (next.emotion !== prev.emotion || next.intensity !== prev.intensity) {
      emoEl.dataset.emotion = next.emotion;
      evalEl.textContent = next.emotion;
      gaugeFill.style.width = `${
        next.intensity === null ? 0 : Math.round(clamp(next.intensity, 0, 1) * 100)
      }%`;
      evalNum.textContent = next.intensity === null ? "—" : next.intensity.toFixed(2);
      if (change) {
        flash(emoEl);
        if (prev.intensity !== null && next.intensity !== null && next.intensity !== prev.intensity) {
          const did = next.intensity - prev.intensity;
          float(emoDelta, (did >= 0 ? "+" : "") + did.toFixed(2));
        }
      }
    }

    for (const key of ["fatigue", "heartRate", "temp", "pain"]) {
      if (next[key] === prev[key]) continue;
      const { el, delta, num, fill } = statEls[key];
      const to = next[key];
      const from = prev[key];
      fill.style.width = `${to === null ? 0 : clamp(to, 0, 100)}%`;
      if (change && from !== null && to !== null) {
        flash(el);
        float(delta, (to - from > 0 ? "+" : "") + (to - from));
        countTo(num, from, to);
      } else {
        cancelCount(num);
        num.textContent = to === null ? "—" : String(to);
      }
    }

    prev = next;
    hasPrev = true;
  };

  return {
    el: root,
    update,
    dispose() {
      if (disposed) return;
      disposed = true;
      for (const id of rafIds.values()) {
        if (win?.cancelAnimationFrame) win.cancelAnimationFrame(id);
        else if (typeof cancelAnimationFrame === "function") cancelAnimationFrame(id);
      }
      rafIds.clear();
      for (const id of flashTimers.values()) clearTimeout(id);
      flashTimers.clear();
      for (const id of floatTimers.values()) clearTimeout(id);
      floatTimers.clear();
      root.remove();
    },
  };
}
