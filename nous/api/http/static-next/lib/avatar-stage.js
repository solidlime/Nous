/* アバターステージ（M1-B-3）。
 *
 * Live2D 風アバターを media タブに載せる。描画エンジンは vendor/langcore の
 * 動的 import に閉じ込め、manifest 未設定・WebGL2 非対応・読み込み失敗は
 * すべて静止画フォールバックに落とす（画面を壊さない）。
 */
import { faceSrc as defaultFaceSrc } from "./chatmsg.js";
import { apiToken, get as coreGet } from "./core.js";

const RENDER_OPTIONS = {
  showMeshWireframe: false,
  showPivots: false,
  showBounds: false,
  head9AxisEnabled: true,
  backgroundStyle: "transparent",
  zoom: 1.06,
  panX: 0,
  panY: -0.04,
};

const RENDER_CONFIG = { bangsShadow: { alpha: 0, offsetY: 0 } };

const EMOTION_IDS = {
  neutral: "default",
  default: "default",
  calm: "default",
  happy: "happy",
  joy: "happy",
  glad: "happy",
  amused: "amused",
  focused: "focused",
  angry: "focused",
  sleepy: "sleepy",
  sad: "sleepy",
  shy: "shy",
  love: "shy",
  surprised: "surprised",
  smug: "smug",
};

export function emotionExpression(emotion) {
  const key = String(emotion ?? "").trim().toLowerCase();
  return EMOTION_IDS[key] || "default";
}

export function prefersReducedMotion(win) {
  return Boolean(win?.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
}

/** manifest の相対 src を配信 base の下に閉じる。外へ出る経路は拒否する。 */
export function resolvePartUrl(base, src) {
  const s = String(src ?? "");
  if (
    !s ||
    s.startsWith("/") ||
    s.startsWith("\\") ||
    s.includes("\\") ||
    /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(s)
  ) {
    throw new Error(`invalid avatar part src: ${s}`);
  }
  const cleaned = s.replace(/^(\.\/)+/, "");
  const baseUrl = new URL(String(base ?? ""), "http://nous.invalid");
  const basePath = baseUrl.pathname.endsWith("/") ? baseUrl.pathname : `${baseUrl.pathname}/`;
  const resolved = new URL(cleaned, baseUrl);
  if (!resolved.pathname.startsWith(basePath) || resolved.pathname === basePath) {
    throw new Error(`avatar part src escapes base: ${s}`);
  }
  return resolved.pathname + resolved.search + resolved.hash;
}

export function createAvatarStage(container, opts = {}) {
  const {
    persona = "",
    get = coreGet,
    faceSrc = defaultFaceSrc,
    engineLoader = () => import("../vendor/langcore/engine.js"),
    fetchImpl = (url, init) => fetch(url, init),
    win = typeof window !== "undefined" ? window : undefined,
    doc = typeof document !== "undefined" ? document : undefined,
  } = opts;

  const fig = doc.createElement("figure");
  fig.className = "avatar-stage";
  const frame = doc.createElement("div");
  frame.className = "avatar-stage-frame";
  frame.dataset.state = "loading";
  const canvas = doc.createElement("canvas");
  canvas.className = "avatar-stage-canvas";
  const fallbackImg = doc.createElement("img");
  fallbackImg.className = "avatar-stage-fallback";
  fallbackImg.src = faceSrc(persona);
  fallbackImg.alt = "";
  const status = doc.createElement("p");
  status.className = "avatar-stage-status muted";
  status.textContent = "読み込み中…";
  frame.append(canvas, fallbackImg, status);
  const caption = doc.createElement("figcaption");
  const sourceLink = doc.createElement("a");
  sourceLink.href = "https://github.com/solidlime/Nous";
  sourceLink.target = "_blank";
  sourceLink.rel = "noopener";
  sourceLink.textContent = "ソースコード (AGPL-3.0)";
  caption.append(sourceLink);
  fig.append(frame, caption);
  container.replaceChildren(fig);

  const state = { emotion: null, speaking: false, mouth: null };
  const reduced = prefersReducedMotion(win);
  const objectUrls = [];
  const urlApi = win?.URL || globalThis.URL;
  const nowMs = () => win?.performance?.now?.() ?? performance.now();

  let disposed = false;
  let renderer = null;
  let mode = "loading";
  let fallbackMessage = "";
  let cancelFrame = null;
  let baseParams = {};
  let presetById = new Map();

  const paintStatus = () => {
    if (mode === "fallback") {
      status.textContent = fallbackMessage;
      return;
    }
    if (mode !== "live") {
      status.textContent = "読み込み中…";
      return;
    }
    const bits = [`表情: ${state.emotion || "default"}`];
    if (state.speaking) bits.push("発話中");
    if (reduced) bits.push("動きなし");
    status.textContent = bits.join("・");
  };

  const fallback = (message) => {
    if (disposed) return;
    mode = "fallback";
    fallbackMessage = message;
    frame.dataset.state = "fallback";
    paintStatus();
  };

  const revokeAll = () => {
    for (const url of objectUrls.splice(0)) {
      try {
        urlApi.revokeObjectURL?.(url);
      } catch {
        /* revoke 失敗は無視 */
      }
    }
  };

  const disposeRenderer = () => {
    const r = renderer;
    renderer = null;
    try {
      r?.dispose?.();
    } catch {
      /* dispose 失敗は無視 */
    }
  };

  const renderFrame = (ts) => {
    if (disposed || !renderer) return;
    const preset = presetById.get(emotionExpression(state.emotion));
    const params = { ...baseParams, ...(preset || {}) };
    const ms = Number.isFinite(Number(ts)) ? Number(ts) : nowMs();
    const sec = ms / 1000;
    const blinkPhase = sec % 4.2;
    if (blinkPhase > 4.08) {
      params.ParamEyeLOpen = 0;
      params.ParamEyeROpen = 0;
    }
    if (typeof params.ParamBodyPosY === "number") {
      params.ParamBodyPosY += Math.sin(sec * 1.6) * 0.01;
    }
    if (state.speaking) {
      // mouth リーダがあれば実音声の開き具合、無ければ sin 波フォールバック
      let level = NaN;
      if (state.mouth) {
        try {
          level = Number(state.mouth());
        } catch {
          level = NaN;
        }
      }
      params.ParamMouthOpenY = Number.isFinite(level)
        ? Math.min(1, Math.max(0, level))
        : 0.45 + 0.45 * Math.abs(Math.sin(sec * 11));
    } else {
      params.ParamMouthOpenY = 0;
    }
    renderer.render(params, RENDER_OPTIONS);
  };

  const scheduleNext = () => {
    if (disposed || mode !== "live" || reduced) return;
    if (win?.requestAnimationFrame) {
      const id = win.requestAnimationFrame((ts) => {
        cancelFrame = null;
        if (disposed || mode !== "live") return;
        renderFrame(ts);
        scheduleNext();
      });
      cancelFrame = () => win.cancelAnimationFrame?.(id);
    } else {
      const id = setTimeout(() => {
        cancelFrame = null;
        if (disposed || mode !== "live") return;
        renderFrame(nowMs());
        scheduleNext();
      }, 16);
      cancelFrame = () => clearTimeout(id);
    }
  };

  const clearUrls = () => revokeAll();

  const load = async () => {
    try {
      const manifestRes = await get(
        `/api/chat/${encodeURIComponent(persona)}/avatar/manifest`,
      );
      if (disposed) return;
      if (!manifestRes || !manifestRes.ok) {
        fallback("アバター未設定（静止画）");
        return;
      }
      // 実コンテキストは renderer に取得させる（同じ canvas を二重に取らない）。
      // 対応判定は WebGL2RenderingContext の存在で行う（探りで文脈を作らない）。
      if (typeof win?.WebGL2RenderingContext === "undefined") {
        fallback("WebGL2 非対応（静止画）");
        return;
      }

      const engine = await engineLoader();
      if (disposed) return;
      const rawRig = manifestRes.data?.rig ?? manifestRes.data;
      if (!rawRig || typeof rawRig !== "object" || !Array.isArray(rawRig.parts)) {
        throw new Error("invalid avatar rig manifest");
      }

      const base = `/api/chat/${encodeURIComponent(persona)}/avatar/files/`;
      const token = apiToken();
      const headers = token ? { Authorization: `Bearer ${token}` } : {};
      const parts = await Promise.all(
        rawRig.parts.map(async (part) => {
          const url = resolvePartUrl(base, part?.src);
          const res = await fetchImpl(url, { headers });
          if (!res || !res.ok) throw new Error("avatar part fetch failed");
          const blob = await res.blob();
          if (disposed) throw new Error("disposed");
          const objectUrl = urlApi.createObjectURL(blob);
          if (disposed) {
            urlApi.revokeObjectURL?.(objectUrl);
            throw new Error("disposed");
          }
          objectUrls.push(objectUrl);
          return { ...part, src: objectUrl };
        }),
      );
      if (disposed) return;

      const rig = { ...rawRig, parts };
      const parsed = engine.parseRigManifest(rig, `nous:${persona}`);
      if (disposed) return;
      const BaseRenderer = engine.Live2DWebGLRenderer;
      renderer = new BaseRenderer(canvas);
      baseParams = typeof engine.createDefaultParams === "function" ? engine.createDefaultParams() : {};
      presetById = new Map((engine.EXPRESSION_PRESETS || []).map((p) => [p.id, p.params]));
      await renderer.loadRig(parsed, RENDER_CONFIG);
      if (disposed) return;

      mode = "live";
      frame.dataset.state = "live";
      paintStatus();
      if (reduced) {
        renderFrame(nowMs());
      } else {
        scheduleNext();
      }
    } catch {
      if (disposed) return;
      clearUrls();
      disposeRenderer();
      fallback("読み込みに失敗（静止画）");
    }
  };

  const ready = load();

  return {
    ready,
    setState(patch) {
      if (disposed || !patch || typeof patch !== "object") return;
      if ("emotion" in patch) state.emotion = patch.emotion;
      if ("speaking" in patch) state.speaking = Boolean(patch.speaking);
      if ("mouth" in patch) state.mouth = typeof patch.mouth === "function" ? patch.mouth : null;
      if (mode === "live") {
        paintStatus();
        if (reduced) renderFrame(nowMs());
      }
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      cancelFrame?.();
      cancelFrame = null;
      revokeAll();
      disposeRenderer();
      fig.remove();
    },
  };
}
