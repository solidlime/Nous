/* アバターステージ（M1-B-3）。
 *
 * Live2D 風アバターを media タブに載せる。描画エンジンは vendor/langcore の
 * 動的 import に閉じ込め、manifest 未設定・WebGL2 非対応・読み込み失敗は
 * すべて静止画フォールバックに落とす（画面を壊さない）。
 */
import { faceSrc as defaultFaceSrc } from "./chatmsg.js";
import { apiToken, get as coreGet } from "./core.js";
import { gestureParams } from "./gesture.js";
import { idleMotion } from "./idle-motion.js";
import { createMotionPlayer } from "./motion.js";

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

export const EMOTION_IDS = {
  neutral: "default",
  default: "default",
  calm: "default",
  happy: "happy",
  joy: "happy",
  glad: "happy",
  amused: "amused",
  focused: "focused",
  angry: "angry",
  sleepy: "sleepy",
  sad: "sad",
  shy: "shy",
  love: "shy",
  surprised: "surprised",
  smug: "smug",
  anger: "angry",
  anticipation: "happy",
  anxiety: "sweat",
  awe: "surprised",
  contempt: "smug",
  contentment: "smile_closed",
  curiosity: "focused",
  disgust: "disgust",
  envy: "smug",
  excitement: "happy",
  fear: "sweat",
  frustration: "angry",
  gratitude: "smile_closed",
  guilt: "sweat",
  loneliness: "cry",
  nostalgia: "smile_closed",
  pride: "smug",
  relief: "smile_closed",
  sadness: "cry",
  shame: "shy",
  surprise: "surprised",
  trust: "happy",
};

export const EXPRESSIONS = {
  default: { preset: "default", parts: ["brow_L", "brow_R"] },
  happy: { preset: "happy", parts: ["brow_L", "brow_R"] },
  // eye_*_half は目全体の差し替え絵。engine の EYE_GENERIC は開眼値で不透明度・縦縮みが
  // かかるので、half 目を使う表情は開眼値を 1 に固定する（preset の wink / 半眼値を打ち消す）。
  amused: {
    preset: "amused",
    parts: ["brow_L", "brow_R", "eye_L_half", "eye_R_half"],
    params: { ParamEyeLOpen: 1, ParamEyeROpen: 1 },
  },
  focused: { preset: "focused", parts: ["brow_L", "brow_R"] },
  angry: {
    preset: "focused",
    parts: ["brow_L_angry", "brow_R_angry", "mouth_closed_frown", "face_anger"],
  },
  sleepy: { preset: "sleepy", parts: ["brow_L", "brow_R"] },
  sad: {
    preset: "sleepy",
    parts: ["brow_L_worried", "brow_R_worried", "mouth_closed_frown"],
  },
  shy: {
    preset: "shy",
    parts: [
      "brow_L_worried",
      "brow_R_worried",
      "blush_L",
      "blush_R",
      "face_blush_lines",
    ],
  },
  surprised: {
    preset: "surprised",
    parts: ["brow_L_raised", "brow_R_raised", "mouth_closed_o"],
  },
  smug: {
    preset: "smug",
    parts: [
      "brow_L_raised",
      "brow_R_raised",
      "mouth_closed_smirk",
      "eye_L_half",
      "eye_R_half",
    ],
    params: { ParamEyeLOpen: 1, ParamEyeROpen: 1 },
  },
  sweat: {
    preset: "surprised",
    parts: ["brow_L_worried", "brow_R_worried", "face_sweat"],
  },
  cry: {
    preset: "sleepy",
    parts: ["brow_L_worried", "brow_R_worried", "mouth_closed_frown", "face_tears"],
  },
  // eye_*_closed_smile は engine の閉眼オーバーレイ。開眼値を 0 に固定して閉眼係数 1 を保つ。
  smile_closed: {
    preset: "happy",
    parts: ["brow_L", "brow_R", "eye_L_closed_smile", "eye_R_closed_smile"],
    params: { ParamEyeLOpen: 0, ParamEyeROpen: 0 },
  },
  disgust: {
    preset: "focused",
    parts: ["brow_L_angry", "brow_R_angry", "mouth_closed_frown", "face_sweat"],
  },
  // mouth_tongue_out は ParamMouthTongueOut が 0 だと engine が描画しない。
  tongue: {
    preset: "happy",
    parts: ["brow_L_raised", "brow_R_raised", "mouth_tongue_out"],
    params: { ParamMouthTongueOut: 1 },
  },
};

const VARIANT_GROUPS = [
  [
    "brow_L",
    "brow_R",
    "brow_L_raised",
    "brow_R_raised",
    "brow_L_angry",
    "brow_R_angry",
    "brow_L_worried",
    "brow_R_worried",
  ],
  [
    "mouth_closed",
    "mouth_closed_smirk",
    "mouth_closed_frown",
    "mouth_closed_o",
    "mouth_tongue_out",
    "mouth_vowel_a",
    "mouth_vowel_e",
    "mouth_vowel_i",
    "mouth_vowel_o",
    "mouth_vowel_u",
  ],
  ["face_sweat", "face_anger", "face_blush_lines", "face_tears"],
  ["eye_L_half", "eye_R_half"],
  ["eye_L_closed_smile", "eye_R_closed_smile"],
  ["blush_L", "blush_R"],
];

const MOUTH_VARIANTS = [
  "mouth_closed_smirk",
  "mouth_closed_frown",
  "mouth_closed_o",
  "mouth_tongue_out",
  "mouth_vowel_a",
  "mouth_vowel_e",
  "mouth_vowel_i",
  "mouth_vowel_o",
  "mouth_vowel_u",
];

const PART_OPACITY = { face_blush_lines: 0.92, face_tears: 0.95 };

export function expressionPartStates(expression) {
  const parts = EXPRESSIONS[expression]?.parts ?? [];
  const mouthVariant = MOUTH_VARIANTS.some((id) => parts.includes(id));
  const states = {};
  for (const group of VARIANT_GROUPS) {
    for (const id of group) {
      const visible = parts.includes(id) || (id === "mouth_closed" && !mouthVariant);
      const opacity = id.startsWith("brow_") ? 0.82 : (PART_OPACITY[id] ?? 1);
      states[id] = { visible, opacity };
    }
  }
  return states;
}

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
  if (resolved.pathname.startsWith(basePath) && resolved.pathname !== basePath) {
    return resolved.pathname + resolved.search + resolved.hash;
  }
  throw new Error(`avatar part src escapes base: ${s}`);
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
  fig.append(frame);
  container.replaceChildren(fig);

  const state = { emotion: null, speaking: false, mouth: null };
  // reduced は生成時の判定。OS 設定の動的切替には追従しない（再生成で反映）。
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
  const motion = createMotionPlayer();

  // ポインタ追従（視線・頭）。canvas 中心からの正規化ベクトル (-1..1)、画面座標は下が正。
  const GAZE_TAU = 0.12;
  const TOUCH_RELEASE_MS = 700;
  const pointerTarget = { x: 0, y: 0 };
  const pointerSmooth = { x: 0, y: 0 };
  let lastFrameMs = null;
  let touchReleaseTimer = null;
  let activeTouchId = null;
  const pointerHost = win || doc;
  const setPointerTarget = (event) => {
    const rect = canvas.getBoundingClientRect?.();
    if (!rect || !rect.width || !rect.height) return;
    const nx = (event.clientX - (rect.left + rect.width / 2)) / (rect.width / 2);
    const ny = (event.clientY - (rect.top + rect.height / 2)) / (rect.height / 2);
    if (!Number.isFinite(nx) || !Number.isFinite(ny)) return;
    pointerTarget.x = Math.max(-1, Math.min(1, nx));
    pointerTarget.y = Math.max(-1, Math.min(1, ny));
  };
  const clearTouchRelease = () => {
    if (touchReleaseTimer === null) return;
    clearTimeout(touchReleaseTimer);
    touchReleaseTimer = null;
  };
  const onPointerMove = (event) => setPointerTarget(event);
  // タップは pointermove が来ないので pointerdown でも注視点をセットする（touch のみ）。
  const onPointerDown = (event) => {
    if (event?.pointerType !== "touch") return;
    clearTouchRelease();
    activeTouchId = event.pointerId ?? null;
    setPointerTarget(event);
  };
  const onPointerLeave = (event) => {
    if (event?.pointerType === "touch") return;
    pointerTarget.x = 0;
    pointerTarget.y = 0;
  };
  // touch の pointerup / pointercancel は少し置いてから原点に戻す。
  const onPointerEnd = (event) => {
    if (event?.pointerType !== "touch") return;
    if (activeTouchId !== null && event.pointerId !== undefined && event.pointerId !== activeTouchId) {
      return;
    }
    activeTouchId = null;
    clearTouchRelease();
    touchReleaseTimer = setTimeout(() => {
      touchReleaseTimer = null;
      pointerTarget.x = 0;
      pointerTarget.y = 0;
    }, TOUCH_RELEASE_MS);
  };
  const onVisibilityChange = () => {
    if (doc?.visibilityState !== "hidden" && doc?.hidden !== true) return;
    clearTouchRelease();
    activeTouchId = null;
    pointerTarget.x = 0;
    pointerTarget.y = 0;
  };
  const listenPointer = (on) => {
    const method = on ? "addEventListener" : "removeEventListener";
    pointerHost?.[method]?.("pointerdown", onPointerDown);
    pointerHost?.[method]?.("pointermove", onPointerMove);
    pointerHost?.[method]?.("pointerup", onPointerEnd);
    pointerHost?.[method]?.("pointercancel", onPointerEnd);
    // pointerleave は bubble しないので doc に張る。mouseleave は pen を拾えないため併用。
    const leaveHost = doc || pointerHost;
    leaveHost?.[method]?.("pointerleave", onPointerLeave);
    leaveHost?.[method]?.("mouseleave", onPointerLeave);
    doc?.[method]?.("visibilitychange", onVisibilityChange);
  };
  if (!reduced) listenPointer(true);

  const paintStatus = () => {
    if (mode === "fallback") {
      status.textContent = fallbackMessage;
      status.hidden = false;
      return;
    }
    if (mode !== "live") {
      status.textContent = "読み込み中…";
      status.hidden = false;
      return;
    }
    const bits = [];
    if (state.speaking) bits.push("発話中");
    if (reduced) bits.push("動きなし");
    status.textContent = bits.join("・");
    status.hidden = bits.length === 0;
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

  const applyExpression = (expression) => {
    renderer?.updatePartState?.(expressionPartStates(expression));
  };

  const renderFrame = (ts) => {
    if (disposed || !renderer) return;
    const expr = emotionExpression(state.emotion);
    const preset = presetById.get(EXPRESSIONS[expr]?.preset ?? expr);
    const ms = Number.isFinite(Number(ts)) ? Number(ts) : nowMs();
    const sec = ms / 1000;
    const idle = idleMotion(sec);
    const gesture = reduced
      ? {}
      : gestureParams(sec, {
          speaking: state.speaking,
          expression: emotionExpression(state.emotion),
        });
    const params = {
      ...baseParams,
      ...(preset || {}),
      ...(EXPRESSIONS[expr]?.params || {}),
      ...idle.params,
      ...gesture,
    };
    if (!reduced) {
      const m = motion.update(sec);
      for (const [k, v] of Object.entries(m)) params[k] = (params[k] ?? 0) + v;
      // engine 宣言の範囲 -1..1 に収める（happy + wave 等で 1 を超えるため）
      for (const k of ["ParamArmL", "ParamArmR"]) {
        if (k in params) params[k] = Math.max(-1, Math.min(1, params[k]));
      }
    }
    params.ParamEyeLOpen = (params.ParamEyeLOpen ?? 1) * idle.eyeOpen;
    params.ParamEyeROpen = (params.ParamEyeROpen ?? 1) * idle.eyeOpen;
    if (!reduced) {
      const dt = lastFrameMs === null ? 1 / 60 : Math.max(0, Math.min(0.1, (ms - lastFrameMs) / 1000));
      lastFrameMs = ms;
      const alpha = 1 - Math.exp(-dt / GAZE_TAU);
      pointerSmooth.x += (pointerTarget.x - pointerSmooth.x) * alpha;
      pointerSmooth.y += (pointerTarget.y - pointerSmooth.y) * alpha;
    }
    // engine は eyeBallY 正で上を見るので画面座標（下が正）は符号反転
    params.ParamEyeBallX = pointerSmooth.x * 0.85;
    params.ParamEyeBallY = -pointerSmooth.y * 0.55;
    if (!reduced) {
      // ParamAngleX 正 = 右向き。ParamAngleY は上が正
      params.ParamAngleX = (params.ParamAngleX ?? 0) + pointerSmooth.x * 3.2;
      params.ParamAngleY = (params.ParamAngleY ?? 0) - pointerSmooth.y * 2.0;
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
        : 0.225 + 0.225 * Math.abs(Math.sin(sec * 11));
    } else {
      params.ParamMouthOpenY = 0;
    }
    const cam = reduced ? null : motion.camera(sec);
    const hasCam = Boolean(cam && (cam.zoom !== 0 || cam.panX !== 0 || cam.panY !== 0));
    const renderOpts = hasCam
      ? {
          ...RENDER_OPTIONS,
          zoom: RENDER_OPTIONS.zoom * (1 + cam.zoom),
          panX: RENDER_OPTIONS.panX + cam.panX,
          panY: RENDER_OPTIONS.panY + cam.panY,
        }
      : RENDER_OPTIONS;
    renderer.render(params, renderOpts);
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
      applyExpression(emotionExpression(state.emotion));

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
      if ("emotion" in patch) {
        state.emotion = patch.emotion;
        applyExpression(emotionExpression(state.emotion));
      }
      if ("speaking" in patch) state.speaking = Boolean(patch.speaking);
      if ("mouth" in patch) state.mouth = typeof patch.mouth === "function" ? patch.mouth : null;
      if (mode === "live") {
        paintStatus();
        if (reduced) renderFrame(nowMs());
      }
    },
    playMotion(name) {
      if (disposed || reduced) return false;
      return motion.play(name, nowMs() / 1000);
    },
    dispose() {
      if (disposed) return;
      disposed = true;
      motion.cancel();
      cancelFrame?.();
      cancelFrame = null;
      clearTouchRelease();
      if (!reduced) listenPointer(false);
      revokeAll();
      disposeRenderer();
      fig.remove();
    },
  };
}
