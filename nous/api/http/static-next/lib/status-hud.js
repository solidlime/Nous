/* ペルソナの状態 HUD（ギャルゲー風ステータス窓）。
 * 表示は overview の context/stats を hudStateFromOverview で正規化した値だけ。
 * 値の取得やタイミングは呼び出し側（dev.js）が持ち、ここは DOM と演出だけ。 */

const NS = "http://www.w3.org/2000/svg";
const HEART_PATH =
  "M16 27C16 27 3 19.5 3 10.5A7 7 0 0 1 16 6.2 7 7 0 0 1 29 10.5C29 19.5 16 27 16 27Z";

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

function svgEl(doc, tag, attrs = {}) {
  const el = doc.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

function icon(doc, path, cls = "hud-ico") {
  const svg = svgEl(doc, "svg", {
    class: cls,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  svg.append(svgEl(doc, "path", { d: path }));
  return svg;
}

function starIcon(doc) {
  const svg = svgEl(doc, "svg", {
    class: "hud-plate-star",
    viewBox: "0 0 24 24",
    fill: "currentColor",
    stroke: "none",
    "aria-hidden": "true",
  });
  svg.append(svgEl(doc, "path", { d: "M12 2l2.4 6.6L21 11l-6.6 2.4L12 20l-2.4-6.6L3 11l6.6-2.4L12 2z" }));
  return svg;
}

function heartSvg(doc) {
  const wrap = doc.createElement("span");
  wrap.className = "hud-heart";
  wrap.setAttribute("aria-hidden", "true");
  const svg = svgEl(doc, "svg", { viewBox: "0 0 32 30" });
  const pulse = svgEl(doc, "path", { class: "heart-pulse", d: HEART_PATH });
  const base = svgEl(doc, "path", { class: "heart-base", d: HEART_PATH });
  const fill = svgEl(doc, "path", { class: "heart-fill", d: HEART_PATH });
  const shine = svgEl(doc, "path", {
    class: "heart-shine",
    d: "M9.4 9.6c1.2-1.6 3.2-1.8 4.2-.9-1.8.3-3 1.3-3.5 2.7-.3.7-1.2.2-.7-1.8Z",
  });
  svg.append(pulse, base, fill, shine);
  wrap.append(svg);
  return { wrap, fill };
}

function ensureHeartGradient(doc) {
  if (doc.getElementById("hudHeartGrad")) return;
  const svg = svgEl(doc, "svg", {
    width: "0",
    height: "0",
    "aria-hidden": "true",
  });
  svg.style.position = "absolute";
  const defs = svgEl(doc, "defs");
  const grad = svgEl(doc, "linearGradient", {
    id: "hudHeartGrad",
    x1: "0",
    y1: "0",
    x2: "1",
    y2: "1",
  });
  for (const [offset, color] of [
    ["0", "#fff0f8"],
    [".45", "#ffb3d9"],
    ["1", "#c9b6ff"],
  ]) {
    grad.append(svgEl(doc, "stop", { offset, "stop-color": color }));
  }
  defs.append(grad);
  svg.append(defs);
  (doc.body || doc.documentElement).append(svg);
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

const intensityPct = (v) => (v === null ? 0 : Math.round(clamp(v, 0, 1) * 100));
const heartClip = (v) => {
  if (v === null) return "inset(100% 0 0 0)";
  const pct = Math.round((1 - clamp(v, 0, 1)) * 1000) / 10;
  return `inset(${pct}% 0 0 0)`;
};

export function createStatusHud(container, opts = {}) {
  const {
    doc = typeof document === "undefined" ? undefined : document,
    win = typeof window === "undefined" ? undefined : window,
    name,
  } = opts;
  if (!doc) throw new Error("createStatusHud requires document");
  const displayName = typeof name === "string" && name.trim() ? name : "ヘルタ";

  ensureHeartGradient(doc);

  const root = doc.createElement("div");
  root.className = "avatar-status hud-galgame";
  if (win?.matchMedia?.("(max-width: 640px)")?.matches) root.classList.add("hud-mobile");
  root.setAttribute("aria-label", "ペルソナの状態");

  const plate = doc.createElement("div");
  plate.className = "hud-plate";
  plate.append(
    starIcon(doc),
    span(doc, "hud-plate-name", displayName),
    span(doc, "hud-plate-sub", "Persona Status"),
  );

  const emoEl = doc.createElement("div");
  emoEl.className = "hud-emotion";
  emoEl.dataset.stat = "emotion";
  emoEl.dataset.emotion = "neutral";
  emoEl.setAttribute("role", "meter");
  emoEl.setAttribute("aria-label", "感情 neutral");
  emoEl.setAttribute("aria-valuemin", "0");
  emoEl.setAttribute("aria-valuemax", "100");
  emoEl.setAttribute("aria-valuenow", "0");

  const heart = heartSvg(doc);
  heart.fill.style.clipPath = heartClip(null);

  const evalEl = doc.createElement("b");
  evalEl.className = "hud-eval";
  evalEl.textContent = "neutral";
  const evalNum = span(doc, "hud-num hud-eval-num", "—");
  const emoLine = doc.createElement("div");
  emoLine.className = "hud-emo-line";
  emoLine.append(evalEl, evalNum);

  const gauge = span(doc, "hud-gauge");
  gauge.setAttribute("aria-hidden", "true");
  const gaugeFill = doc.createElement("i");
  gaugeFill.style.width = "0%";
  gauge.append(gaugeFill);

  const emoMain = doc.createElement("div");
  emoMain.className = "hud-emo-main";
  emoMain.append(emoLine, gauge);

  const emoDelta = span(doc, "hud-delta");
  emoDelta.setAttribute("aria-hidden", "true");
  emoEl.append(heart.wrap, emoMain, emoDelta);

  const grid = doc.createElement("div");
  grid.className = "hud-grid";
  const statEls = {};
  for (const st of STATS) {
    const el = doc.createElement("div");
    el.className = st.extra ? "hud-stat extra" : "hud-stat";
    el.dataset.stat = st.key;
    el.setAttribute("role", "meter");
    el.setAttribute("aria-label", st.label);
    el.setAttribute("aria-valuemin", "0");
    el.setAttribute("aria-valuemax", "100");
    el.setAttribute("aria-valuenow", "0");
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
  root.append(plate, emoEl, grid);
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
      emoEl.setAttribute("aria-label", `感情 ${next.emotion}`);
      evalEl.textContent = next.emotion;
      const pct = intensityPct(next.intensity);
      gaugeFill.style.width = `${pct}%`;
      heart.fill.style.clipPath = heartClip(next.intensity);
      emoEl.setAttribute("aria-valuenow", String(pct));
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
      el.setAttribute("aria-valuenow", String(to === null ? 0 : clamp(to, 0, 100)));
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
