import { gestureParams } from "./gesture.js";
import { idleMotion } from "./idle-motion.js";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  EXPRESSIONS,
  createAvatarStage,
  emotionExpression,
  expressionPartStates,
  prefersReducedMotion,
  resolvePartUrl,
} from "./avatar-stage.js";

describe("resolvePartUrl", () => {
  const base = "/api/chat/herta/avatar/files/";

  it("相対 src を base 配下に解決する", () => {
    expect(resolvePartUrl(base, "parts/body.png")).toBe(
      "/api/chat/herta/avatar/files/parts/body.png",
    );
  });

  it("./ は除去する", () => {
    expect(resolvePartUrl(base, "./head.png")).toBe("/api/chat/herta/avatar/files/head.png");
  });

  it("base の外へ出る .. は拒否する", () => {
    expect(() => resolvePartUrl(base, "../rig.json")).toThrow();
    expect(() => resolvePartUrl(base, "a/../../secret.png")).toThrow();
  });

  it("絶対 URL と // と / 始まりは拒否する", () => {
    expect(() => resolvePartUrl(base, "https://evil.example/a.png")).toThrow();
    expect(() => resolvePartUrl(base, "//evil.example/a.png")).toThrow();
    expect(() => resolvePartUrl(base, "/etc/passwd")).toThrow();
  });

  it("data: と javascript: は拒否する", () => {
    expect(() => resolvePartUrl(base, "data:image/png;base64,AAAA")).toThrow();
    expect(() => resolvePartUrl(base, "javascript:alert(1)")).toThrow();
  });
});

describe("emotionExpression", () => {
  it("既知の感情をプリセット id にする", () => {
    expect(emotionExpression("neutral")).toBe("default");
    expect(emotionExpression("joy")).toBe("happy");
    expect(emotionExpression("angry")).toBe("angry");
    expect(emotionExpression("sad")).toBe("sad");
    expect(emotionExpression("love")).toBe("shy");
    expect(emotionExpression("amused")).toBe("amused");
  });

  it("未知と null は default", () => {
    expect(emotionExpression("unknown-emo")).toBe("default");
    expect(emotionExpression(null)).toBe("default");
    expect(emotionExpression(undefined)).toBe("default");
  });
});

const CANONICAL_EMOTIONS = {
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
  joy: "happy",
  loneliness: "cry",
  love: "shy",
  neutral: "default",
  nostalgia: "smile_closed",
  pride: "smug",
  relief: "smile_closed",
  sadness: "cry",
  shame: "shy",
  surprise: "surprised",
  trust: "happy",
};

describe("expressions", () => {
  const visibleIds = (expr) =>
    Object.entries(expressionPartStates(expr))
      .filter(([, state]) => state.visible)
      .map(([id]) => id)
      .sort();

  it("新表情は該当パーツのみ表示し他を隠す", () => {
    expect(visibleIds("sweat")).toEqual(
      ["brow_L_worried", "brow_R_worried", "face_sweat", "mouth_closed"].sort(),
    );
    expect(visibleIds("cry")).toEqual(
      ["brow_L_worried", "brow_R_worried", "face_tears", "mouth_closed_frown"].sort(),
    );
    expect(visibleIds("smile_closed")).toEqual(
      [
        "brow_L",
        "brow_R",
        "eye_L_closed_smile",
        "eye_R_closed_smile",
        "mouth_closed",
      ].sort(),
    );
    expect(visibleIds("disgust")).toEqual(
      ["brow_L_angry", "brow_R_angry", "face_sweat", "mouth_closed_frown"].sort(),
    );
    expect(visibleIds("tongue")).toEqual(
      ["brow_L_raised", "brow_R_raised", "mouth_tongue_out"].sort(),
    );
  });

  it("smile_closed は閉眼、tongue は ParamMouthTongueOut を params に持つ", () => {
    expect(EXPRESSIONS.smile_closed.params).toEqual({ ParamEyeLOpen: 0, ParamEyeROpen: 0 });
    expect(EXPRESSIONS.tongue.params).toEqual({ ParamMouthTongueOut: 1 });
  });

  it("正準25感情すべてを解決する", () => {
    expect(Object.keys(CANONICAL_EMOTIONS)).toHaveLength(25);
    for (const [emotion, expr] of Object.entries(CANONICAL_EMOTIONS)) {
      expect(emotionExpression(emotion), emotion).toBe(expr);
      expect(Object.values(expressionPartStates(expr)).some((s) => s.visible), emotion).toBe(true);
    }
  });
});

describe("prefersReducedMotion", () => {
  it("matchMedia の matches を見る", () => {
    expect(prefersReducedMotion({ matchMedia: () => ({ matches: true }) })).toBe(true);
    expect(prefersReducedMotion({ matchMedia: () => ({ matches: false }) })).toBe(false);
    expect(prefersReducedMotion(null)).toBe(false);
  });
});

function makeContainer() {
  const root = document.createElement("div");
  document.body.append(root);
  return root;
}

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("createAvatarStage", () => {
  it("manifest 404 は静止画 fallback、dispose は二重でも安全", async () => {
    const root = makeContainer();
    const get = vi.fn(async () => ({ ok: false, status: 404, error: "Avatar pack not found" }));
    const stage = createAvatarStage(root, {
      persona: "herta",
      get,
      faceSrc: () => "/face/herta.webp",
    });
    await stage.ready;

    const fig = root.querySelector("figure.avatar-stage");
    expect(fig).not.toBeNull();
    const frame = fig.querySelector(".avatar-stage-frame");
    expect(frame.dataset.state).toBe("fallback");
    expect(fig.querySelector("canvas.avatar-stage-canvas")).not.toBeNull();
    const img = fig.querySelector("img.avatar-stage-fallback");
    expect(img.getAttribute("src")).toBe("/face/herta.webp");
    expect(fig.querySelector(".avatar-stage-status").textContent).toContain("アバター未設定");
    // AGPL のソース提示は画面フッター（app.js の .app-footer）に常設。
    expect(fig.querySelector("figcaption")).toBeNull();

    expect(() => stage.dispose()).not.toThrow();
    expect(() => stage.dispose()).not.toThrow();
    expect(root.querySelector(".avatar-stage")).toBeNull();
  });

  it("WebGL2 非対応なら静かに fallback する", async () => {
    const root = makeContainer();
    const get = vi.fn(async () => ({ ok: true, data: { rig: { parts: [] } } }));
    const engineLoader = vi.fn();
    const stage = createAvatarStage(root, {
      persona: "herta",
      get,
      faceSrc: () => "/face.webp",
      engineLoader,
      win: { matchMedia: () => ({ matches: false }) },
      doc: document,
    });
    await stage.ready;
    expect(engineLoader).not.toHaveBeenCalled();
    expect(root.querySelector(".avatar-stage-status").textContent).toContain("WebGL2 非対応");
    stage.dispose();
  });

  it("fake engine で loadRig し、dispose で renderer.dispose と blob URL revoke が走る", async () => {
    const root = makeContainer();
    const revoked = [];
    const createObjectURL = vi.fn((blob) => `blob:part-${blob.id}`);
    const revokeObjectURL = vi.fn((url) => revoked.push(url));
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: false }),
      requestAnimationFrame: vi.fn(() => 1),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL, revokeObjectURL },
    };
    let blobId = 0;
    const fetchImpl = vi.fn(async () => ({
      ok: true,
      blob: async () => ({ id: ++blobId }),
    }));
    const calls = { loadRig: 0, render: 0, dispose: 0, partStates: [] };
    let parsedRig = null;
    const engine = {
      parseRigManifest: vi.fn((rig, packId) => {
        parsedRig = { rig, packId };
        return parsedRig;
      }),
      Live2DWebGLRenderer: class {
        async loadRig(parsed, config) {
          calls.loadRig++;
          calls.config = config;
          calls.parsed = parsed;
        }
        updatePartState(states) {
          calls.partStates.push(states);
        }
        render() {
          calls.render++;
        }
        dispose() {
          calls.dispose++;
        }
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
      EXPRESSION_PRESETS: [{ id: "default", params: {} }],
    };
    const get = vi.fn(async () => ({
      ok: true,
      data: {
        rig: {
          schema: 2,
          parts: [{ src: "a.png" }, { src: "./b.png" }],
        },
      },
    }));

    const stage = createAvatarStage(root, {
      persona: "herta",
      get,
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl,
      win,
      doc: document,
    });
    await stage.ready;

    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(fetchImpl.mock.calls[0][0]).toBe("/api/chat/herta/avatar/files/a.png");
    expect(fetchImpl.mock.calls[1][0]).toBe("/api/chat/herta/avatar/files/b.png");
    expect(createObjectURL).toHaveBeenCalledTimes(2);
    expect(parsedRig.packId).toBe("nous:herta");
    expect(parsedRig.rig.parts.map((p) => p.src)).toEqual(["blob:part-1", "blob:part-2"]);
    expect(calls.loadRig).toBe(1);
    expect(calls.config).toEqual({ bangsShadow: { alpha: 0, offsetY: 0 } });
    expect(root.querySelector(".avatar-stage-frame").dataset.state).toBe("live");
    expect(win.requestAnimationFrame).toHaveBeenCalled();

    const lastStates = () => calls.partStates.at(-1);
    expect(calls.partStates.length).toBeGreaterThanOrEqual(1);
    expect(lastStates().brow_L.visible).toBe(true);
    expect(lastStates().brow_R.visible).toBe(true);
    expect(lastStates().brow_L_angry.visible).toBe(false);
    expect(lastStates().mouth_closed.visible).toBe(true);
    expect(lastStates().mouth_closed_smirk.visible).toBe(false);

    expect(lastStates().eye_L_half.visible).toBe(false);
    expect(lastStates().eye_R_half.visible).toBe(false);

    stage.setState({ emotion: "smug" });
    expect(lastStates().eye_L_half.visible).toBe(true);
    expect(lastStates().eye_R_half.visible).toBe(true);
    // smug は smirk を parts に明示しているので口が消えない
    expect(lastStates().mouth_closed_smirk.visible).toBe(true);
    expect(lastStates().mouth_closed.visible).toBe(false);

    stage.setState({ emotion: "angry" });
    expect(lastStates().brow_L_angry.visible).toBe(true);
    expect(lastStates().brow_R_angry.visible).toBe(true);
    expect(lastStates().mouth_closed_frown.visible).toBe(true);
    expect(lastStates().face_anger.visible).toBe(true);
    expect(lastStates().brow_L.visible).toBe(false);
    expect(lastStates().mouth_closed.visible).toBe(false);
    expect(lastStates().mouth_closed_smirk.visible).toBe(false);

    stage.setState({ emotion: "neutral" });
    expect(lastStates().brow_L.visible).toBe(true);
    expect(lastStates().brow_R.visible).toBe(true);
    expect(lastStates().mouth_closed.visible).toBe(true);
    expect(lastStates().mouth_closed_smirk.visible).toBe(false);
    expect(lastStates().brow_L_angry.visible).toBe(false);
    expect(lastStates().mouth_closed_frown.visible).toBe(false);
    expect(lastStates().face_anger.visible).toBe(false);
    // opacity: brow は 0.82、通常パーツは 1
    expect(lastStates().brow_L.opacity).toBe(0.82);
    expect(lastStates().brow_R.opacity).toBe(0.82);
    expect(lastStates().mouth_closed.opacity).toBe(1);
    expect(lastStates().face_anger.opacity).toBe(1);
    expect(lastStates().face_tears.opacity).toBe(0.95);

    stage.setState({ emotion: "shy" });
    expect(lastStates().brow_L_worried.visible).toBe(true);
    expect(lastStates().brow_R_worried.visible).toBe(true);
    expect(lastStates().blush_L.visible).toBe(true);
    expect(lastStates().blush_R.visible).toBe(true);
    expect(lastStates().face_blush_lines.visible).toBe(true);
    expect(lastStates().face_blush_lines.opacity).toBe(0.92);
    expect(lastStates().blush_L.opacity).toBe(1);
    expect(lastStates().blush_R.opacity).toBe(1);
    expect(lastStates().brow_L_worried.opacity).toBe(0.82);
    expect(lastStates().mouth_closed.visible).toBe(true);
    // mouth_pout は applyExpression が触らない（rig デフォルト visible=true のまま
    // engine の opacity 制御に委ねる）。shy 等でも visible=false にしない。
    expect(lastStates().mouth_pout).toBeUndefined();

    stage.setState({ emotion: "happy", speaking: true });
    const status = root.querySelector(".avatar-stage-status");
    expect(status.textContent).not.toContain("表情: happy");
    expect(status.textContent).toContain("発話中");
    expect(status.hidden).toBe(false);
    stage.setState({ speaking: false });
    expect(status.hidden).toBe(true);

    stage.dispose();
    expect(calls.dispose).toBe(1);
    expect(revoked).toEqual(["blob:part-1", "blob:part-2"]);
    expect(win.cancelAnimationFrame).toHaveBeenCalledWith(1);
    stage.dispose();
    expect(calls.dispose).toBe(1);
    expect(revoked).toEqual(["blob:part-1", "blob:part-2"]);
  });

  it("loadRig が reject したら fallback＋objectURL revoke＋renderer.dispose", async () => {
    const root = makeContainer();
    const revoked = [];
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: false }),
      requestAnimationFrame: vi.fn(),
      cancelAnimationFrame: vi.fn(),
      URL: {
        createObjectURL: vi.fn(() => "blob:part-1"),
        revokeObjectURL: vi.fn((url) => revoked.push(url)),
      },
    };
    let disposed = 0;
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {
          throw new Error("boom");
        }
        render() {}
        dispose() {
          disposed++;
        }
      },
      createDefaultParams: () => ({}),
      EXPRESSION_PRESETS: [],
    };
    const fetchImpl = vi.fn(async () => ({ ok: true, blob: async () => ({ id: 1 }) }));
    const get = vi.fn(async () => ({
      ok: true,
      data: { rig: { schema: 2, parts: [{ src: "a.png" }] } },
    }));
    const stage = createAvatarStage(root, {
      persona: "herta",
      get,
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl,
      win,
      doc: document,
    });
    await stage.ready;

    expect(root.querySelector(".avatar-stage-frame").dataset.state).toBe("fallback");
    expect(root.querySelector(".avatar-stage-status").textContent).toContain("読み込みに失敗");
    expect(revoked).toEqual(["blob:part-1"]);
    expect(disposed).toBe(1);
    stage.dispose();
  });

  it("reduce-motion なら RAF を回さず静止画を1回だけ描く", async () => {
    const root = makeContainer();
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: true }),
      requestAnimationFrame: vi.fn(),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params, opts) {
          rendered.push({ params, opts });
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0, ParamMouthOpenY: 0 }),
      EXPRESSION_PRESETS: [{ id: "default", params: { ParamMouthForm: 0.25 } }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    expect(win.requestAnimationFrame).not.toHaveBeenCalled();
    expect(rendered.length).toBe(1);
    expect(rendered[0].opts).toEqual({
      showMeshWireframe: false,
      showPivots: false,
      showBounds: false,
      head9AxisEnabled: true,
      backgroundStyle: "transparent",
      zoom: 1.06,
      panX: 0,
      panY: -0.04,
    });
    expect(rendered[0].params.ParamBodyPosY).toBeDefined();
    expect(rendered[0].params.ParamBreath).toBeGreaterThanOrEqual(0);
    expect(rendered[0].params.ParamBreath).toBeLessThanOrEqual(1);
    expect(rendered[0].params.ParamAngleZ).toBeDefined();
    expect(root.querySelector(".avatar-stage-status").textContent).toContain("動きなし");

    stage.setState({ speaking: true });
    expect(rendered.length).toBe(2);
    expect(rendered[1].params.ParamMouthOpenY).toBeGreaterThan(0);
    expect(rendered[1].params.ParamMouthOpenY).toBeLessThanOrEqual(0.45);
    stage.dispose();
  });
  it("mouth リーダの値を ParamMouthOpenY に使い、不正なら sin 波に落とす", async () => {
    const root = makeContainer();
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: true }),
      requestAnimationFrame: vi.fn(),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params) {
          rendered.push({ params });
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0, ParamMouthOpenY: 0 }),
      EXPRESSION_PRESETS: [{ id: "default", params: {} }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { schema: 2, parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    const lastMouth = () => rendered.at(-1).params.ParamMouthOpenY;

    stage.setState({ speaking: true, mouth: () => 0.8 });
    expect(lastMouth()).toBe(0.8);

    stage.setState({ mouth: () => 2 });
    expect(lastMouth()).toBe(1);

    stage.setState({ mouth: () => -1 });
    expect(lastMouth()).toBe(0);

    stage.setState({ mouth: () => Number.NaN });
    expect(lastMouth()).toBeGreaterThan(0);
    expect(lastMouth()).toBeLessThanOrEqual(0.45);

    stage.setState({ mouth: () => { throw new Error("x"); } });
    expect(lastMouth()).toBeGreaterThan(0);
    expect(lastMouth()).toBeLessThanOrEqual(0.45);

    stage.setState({ mouth: null });
    expect(lastMouth()).toBeGreaterThan(0);
    expect(lastMouth()).toBeLessThanOrEqual(0.45);

    stage.setState({ speaking: false });
    expect(lastMouth()).toBe(0);
    stage.dispose();
  });

  it("render に渡る params へ gesture が重なる（reduced では効かない）", async () => {
    const root = makeContainer();
    let rafCb = null;
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: false }),
      requestAnimationFrame: vi.fn((cb) => {
        rafCb = cb;
        return 1;
      }),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params) {
          rendered.push(params);
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
      EXPRESSION_PRESETS: [{ id: "happy", params: { ParamMouthForm: 1 } }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { schema: 2, parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    stage.setState({ emotion: "happy", speaking: true });
    rafCb(5000);
    const params = rendered.at(-1);
    const expected = gestureParams(5, { speaking: true, expression: "happy" });
    expect(params.ParamArmL).toBe(expected.ParamArmL);
    expect(params.ParamArmR).toBe(expected.ParamArmR);
    expect(params.ParamArmL).not.toBe(0);
    expect(params.ParamMouthForm).toBe(1);
    stage.dispose();
  });

  function makeEventTarget() {
    const active = new Map();
    return {
      addEventListener: vi.fn((type, fn) => {
        if (!active.has(type)) active.set(type, new Set());
        active.get(type).add(fn);
      }),
      removeEventListener: vi.fn((type, fn) => {
        active.get(type)?.delete(fn);
      }),
      fire(type, event) {
        for (const fn of [...(active.get(type) ?? [])]) fn(event);
      },
      activeCount: () => [...active.values()].reduce((n, set) => n + set.size, 0),
      activeTypes: () => [...active.entries()].filter(([, set]) => set.size > 0).map(([t]) => t).sort(),
    };
  }

  function makePointerStage(matchMediaMatches) {
    const root = makeContainer();
    let rafCb = null;
    const winTarget = makeEventTarget();
    const docTarget = makeEventTarget();
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: matchMediaMatches }),
      requestAnimationFrame: vi.fn((cb) => {
        rafCb = cb;
        return 1;
      }),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
      addEventListener: winTarget.addEventListener,
      removeEventListener: winTarget.removeEventListener,
    };
    const doc = {
      visibilityState: "visible",
      createElement: (tag) => document.createElement(tag),
      addEventListener: docTarget.addEventListener,
      removeEventListener: docTarget.removeEventListener,
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params) {
          rendered.push(params);
        }
        dispose() {}
      },
      createDefaultParams: () => ({
        ParamEyeLOpen: 1,
        ParamEyeROpen: 1,
        ParamBodyPosY: 0,
        ParamAngleX: 0,
        ParamAngleY: 0,
      }),
      EXPRESSION_PRESETS: [{ id: "default", params: {} }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc,
    });
    const canvas = root.querySelector("canvas.avatar-stage-canvas");
    canvas.getBoundingClientRect = () => ({
      left: 0,
      top: 0,
      width: 200,
      height: 200,
      right: 200,
      bottom: 200,
    });
    return {
      stage,
      win,
      winTarget,
      docTarget,
      doc,
      rendered,
      raf: (ts) => rafCb(ts),
      canvas,
    };
  }

  it("pointermove で視線と頭が指数補間で追従し、dt は 0.1s に clamp される", async () => {
    const { stage, rendered, raf, winTarget, docTarget } = makePointerStage(false);
    await stage.ready;

    // 画面右かつ下（canvas 中心 100,100 から +80, +80）
    winTarget.fire("pointermove", { pointerType: "mouse", clientX: 180, clientY: 180 });
    raf(1000);
    const first = rendered.at(-1);
    const alphaFirst = 1 - Math.exp(-(1 / 60) / 0.12);
    expect(first.ParamEyeBallX).toBeCloseTo(0.8 * 0.85 * alphaFirst, 4);
    // 下を見る = 画面座標 Y 正、ParamEyeBallY は上が正なので負
    expect(first.ParamEyeBallY).toBeCloseTo(-0.8 * 0.55 * alphaFirst, 4);
    const idleBase = idleMotion(1).params.ParamAngleX;
    expect(first.ParamAngleX - idleBase).toBeCloseTo(0.8 * 3.2 * alphaFirst, 3);

    // 4秒空けたフレーム: dt は 0.1s に clamp
    raf(5000);
    const alphaClamped = 1 - Math.exp(-0.1 / 0.12);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(
      first.ParamEyeBallX + (0.8 * 0.85 - first.ParamEyeBallX) * alphaClamped,
      4,
    );

    for (let i = 0; i < 60; i++) raf(5000 + i * 16 + 16);
    const settled = rendered.at(-1);
    expect(settled.ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);
    expect(settled.ParamEyeBallY).toBeCloseTo(-0.55 * 0.8, 2);
    const idleSettled = idleMotion(5.96).params;
    expect(settled.ParamAngleX).toBeCloseTo(idleSettled.ParamAngleX + 3.2 * 0.8, 1);
    expect(settled.ParamAngleY).toBeCloseTo(idleSettled.ParamAngleY - 2.0 * 0.8, 1);

    // pen の pointerleave（doc に張る）で目標が原点に戻る
    docTarget.fire("pointerleave", { pointerType: "pen" });
    for (let i = 0; i < 60; i++) raf(6000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0, 2);
    stage.dispose();
  });

  it("doc の mouseleave でも原点に戻り、touch の pointerleave は無視する", async () => {
    const { stage, rendered, raf, winTarget, docTarget } = makePointerStage(false);
    await stage.ready;
    winTarget.fire("pointermove", { pointerType: "mouse", clientX: 180, clientY: 180 });
    for (let i = 0; i < 60; i++) raf(1000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);

    docTarget.fire("pointerleave", { pointerType: "touch" });
    for (let i = 0; i < 30; i++) raf(2000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);

    docTarget.fire("mouseleave", {});
    for (let i = 0; i < 60; i++) raf(3000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0, 2);
    stage.dispose();
  });

  it("非数値座標の pointermove は無視する", async () => {
    const { stage, rendered, raf, winTarget } = makePointerStage(false);
    await stage.ready;
    winTarget.fire("pointermove", { pointerType: "mouse", clientX: Number.NaN, clientY: 180 });
    raf(1000);
    expect(rendered.at(-1).ParamEyeBallX).toBe(0);
    stage.dispose();
  });

  it("touch の pointermove でも追従し、touch の pointerup / pointercancel は 700ms 後に原点へ戻る", async () => {
    vi.useFakeTimers();
    const { stage, rendered, raf, winTarget } = makePointerStage(false);
    await stage.ready;

    winTarget.fire("pointermove", { pointerType: "touch", clientX: 180, clientY: 180 });
    raf(1000);
    const alphaFirst = 1 - Math.exp(-(1 / 60) / 0.12);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.8 * 0.85 * alphaFirst, 4);
    for (let i = 0; i < 60; i++) raf(1000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);

    winTarget.fire("pointerup", { pointerType: "touch" });
    // 直後は注視点が残る
    for (let i = 0; i < 30; i++) raf(3000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);
    vi.advanceTimersByTime(700);
    for (let i = 0; i < 60; i++) raf(4000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0, 2);

    winTarget.fire("pointermove", { pointerType: "touch", clientX: 180, clientY: 180 });
    for (let i = 0; i < 60; i++) raf(5000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);

    winTarget.fire("pointercancel", { pointerType: "touch" });
    vi.advanceTimersByTime(700);
    for (let i = 0; i < 60; i++) raf(7000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0, 2);

    // mouse の pointerup では原点に戻らない
    winTarget.fire("pointermove", { pointerType: "mouse", clientX: 180, clientY: 180 });
    for (let i = 0; i < 60; i++) raf(9000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);
    winTarget.fire("pointerup", { pointerType: "mouse" });
    vi.advanceTimersByTime(2000);
    for (let i = 0; i < 30; i++) raf(11000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);
    stage.dispose();
  });

  it("touch の pointerdown でタップ直後に注視点がセットされる", async () => {
    vi.useFakeTimers();
    const { stage, rendered, raf, winTarget } = makePointerStage(false);
    await stage.ready;

    winTarget.fire("pointerdown", { pointerType: "touch", clientX: 180, clientY: 20 });
    raf(1000);
    const alphaFirst = 1 - Math.exp(-(1 / 60) / 0.12);
    // 右かつ上（中心 100,100 から +80, -80）
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.8 * 0.85 * alphaFirst, 4);
    expect(rendered.at(-1).ParamEyeBallY).toBeCloseTo(0.8 * 0.55 * alphaFirst, 4);
    for (let i = 0; i < 60; i++) raf(1000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);
    stage.dispose();
  });

  it("待機中の touch pointerdown はタイマーをキャンセルして新しい注視点を残す", async () => {
    vi.useFakeTimers();
    const { stage, rendered, raf, winTarget } = makePointerStage(false);
    await stage.ready;

    winTarget.fire("pointerdown", { pointerType: "touch", clientX: 180, clientY: 100 });
    winTarget.fire("pointerup", { pointerType: "touch" });
    vi.advanceTimersByTime(400);
    // 待機中に左半分をタップ
    winTarget.fire("pointerdown", { pointerType: "touch", clientX: 20, clientY: 100 });
    // 元のタイマー経過点を越えても新しい点が残る
    vi.advanceTimersByTime(400);
    for (let i = 0; i < 60; i++) raf(1000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(-0.85 * 0.8, 2);
    // 指を離すと新しいタップから 700ms 後に原点に戻る
    winTarget.fire("pointerup", { pointerType: "touch" });
    vi.advanceTimersByTime(700);
    for (let i = 0; i < 60; i++) raf(3000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0, 2);
    stage.dispose();
  });

  it("touch の pointerId が一致する pointerup だけで原点へ戻す", async () => {
    vi.useFakeTimers();
    const { stage, rendered, raf, winTarget } = makePointerStage(false);
    await stage.ready;

    winTarget.fire("pointerdown", { pointerType: "touch", pointerId: 1, clientX: 180, clientY: 100 });
    for (let i = 0; i < 60; i++) raf(1000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);

    winTarget.fire("pointerup", { pointerType: "touch", pointerId: 2 });
    vi.advanceTimersByTime(1000);
    for (let i = 0; i < 30; i++) raf(3000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);

    winTarget.fire("pointerup", { pointerType: "touch", pointerId: 1 });
    vi.advanceTimersByTime(700);
    for (let i = 0; i < 60; i++) raf(4000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0, 2);
    stage.dispose();
  });

  it("visibilitychange が hidden なら原点へ戻る", async () => {
    vi.useFakeTimers();
    const { stage, rendered, raf, winTarget, docTarget, doc } = makePointerStage(false);
    await stage.ready;

    winTarget.fire("pointerdown", { pointerType: "touch", pointerId: 1, clientX: 180, clientY: 100 });
    for (let i = 0; i < 60; i++) raf(1000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0.85 * 0.8, 2);

    doc.visibilityState = "hidden";
    docTarget.fire("visibilitychange", {});
    for (let i = 0; i < 60; i++) raf(2000 + i * 16 + 16);
    expect(rendered.at(-1).ParamEyeBallX).toBeCloseTo(0, 2);
    stage.dispose();
  });

  it("mouse / pen の pointerdown は無視する", async () => {
    vi.useFakeTimers();
    const { stage, rendered, raf, winTarget } = makePointerStage(false);
    await stage.ready;

    winTarget.fire("pointerdown", { pointerType: "mouse", clientX: 180, clientY: 180 });
    winTarget.fire("pointerdown", { pointerType: "pen", clientX: 180, clientY: 180 });
    raf(1000);
    expect(rendered.at(-1).ParamEyeBallX).toBe(0);
    stage.dispose();
  });

  it("reduce-motion では追従せずリスナも張らない", async () => {
    const { stage, win, rendered, winTarget, docTarget } = makePointerStage(true);
    await stage.ready;
    expect(winTarget.activeCount()).toBe(0);
    expect(docTarget.activeCount()).toBe(0);
    winTarget.fire("pointermove", { pointerType: "mouse", clientX: 180, clientY: 180 });
    stage.setState({ speaking: false });
    expect(rendered.at(-1).ParamEyeBallX).toBe(0);
    // idle の揺れ（数度）だけに留まり、追従の +3.2 は乗らない
    expect(Math.abs(rendered.at(-1).ParamAngleX)).toBeLessThan(4);
    expect(win.requestAnimationFrame).not.toHaveBeenCalled();
    stage.dispose();
  });

  it("dispose でホスト別・type 別のリスナが全て外れる", async () => {
    const { stage, rendered, raf, winTarget, docTarget } = makePointerStage(false);
    await stage.ready;
    expect(winTarget.activeTypes()).toEqual(["pointercancel", "pointerdown", "pointermove", "pointerup"]);
    expect(docTarget.activeTypes()).toEqual(["mouseleave", "pointerleave", "visibilitychange"]);

    stage.dispose();
    expect(winTarget.activeCount()).toBe(0);
    expect(docTarget.activeCount()).toBe(0);
    expect(winTarget.activeTypes()).toEqual([]);
    expect(docTarget.activeTypes()).toEqual([]);

    // dispose 後は pointermove もフレームも描画に届かない
    const count = rendered.length;
    winTarget.fire("pointermove", { pointerType: "mouse", clientX: 180, clientY: 180 });
    raf(1000);
    expect(rendered.length).toBe(count);
  });

  it("half 目を使う表情は preset の開眼値を 1 に上書きする", async () => {
    const root = makeContainer();
    let rafCb = null;
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: false }),
      requestAnimationFrame: vi.fn((cb) => {
        rafCb = cb;
        return 1;
      }),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params) {
          rendered.push(params);
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
      EXPRESSION_PRESETS: [
        { id: "amused", params: { ParamEyeLOpen: 0, ParamEyeROpen: 1.02 } },
        { id: "smug", params: { ParamEyeLOpen: 0.72, ParamEyeROpen: 0.66 } },
      ],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { schema: 2, parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    for (const emotion of ["amused", "smug"]) {
      stage.setState({ emotion });
      rafCb(0);
      const params = rendered.at(-1);
      expect(params.ParamEyeLOpen, emotion).toBe(1);
      expect(params.ParamEyeROpen, emotion).toBe(1);
    }
    stage.dispose();
  });

  it("playMotion('nod') で ParamAngleY が idle より下がる（加算）、未知名は false", async () => {
    const root = makeContainer();
    let rafCb = null;
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: false }),
      performance: { now: () => 1000 },
      requestAnimationFrame: vi.fn((cb) => {
        rafCb = cb;
        return 1;
      }),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params) {
          rendered.push(params);
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
      EXPRESSION_PRESETS: [{ id: "default", params: {} }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    expect(stage.playMotion("nope")).toBe(false);
    expect(stage.playMotion("nod")).toBe(true);
    // t = (1212.5 - 1000) / 1000 / 0.85 = 0.25（頷きの谷）
    rafCb(1212.5);
    const params = rendered.at(-1);
    const idleY = idleMotion(1.2125).params.ParamAngleY;
    expect(params.ParamAngleY).toBeLessThan(idleY - 1);
    stage.dispose();
  });

  it("playMotion('approach') で camera が寄り、終了後に RENDER_OPTIONS へ戻る", async () => {
    const root = makeContainer();
    let rafCb = null;
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: false }),
      performance: { now: () => 1000 },
      requestAnimationFrame: vi.fn((cb) => {
        rafCb = cb;
        return 1;
      }),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params, opts) {
          rendered.push({ params, opts });
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
      EXPRESSION_PRESETS: [{ id: "default", params: {} }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    expect(stage.playMotion("approach")).toBe(true);
    // t = (1500 - 1000) / 1000 / 2.0 = 0.25
    rafCb(1500);
    const zoomed = rendered.at(-1).opts;
    expect(zoomed.zoom).toBeGreaterThan(1.06);
    expect(zoomed.panY).toBeLessThan(-0.04);
    // モーション終了後は基準値に戻る
    rafCb(3500);
    const after = rendered.at(-1).opts;
    expect(after.zoom).toBe(1.06);
    expect(after.panY).toBe(-0.04);
    stage.dispose();
  });

  it("happy + wave でも ParamArmR は 1 を超えず、1 近くまで上がる", async () => {
    const root = makeContainer();
    let rafCb = null;
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: false }),
      performance: { now: () => 1000 },
      requestAnimationFrame: vi.fn((cb) => {
        rafCb = cb;
        return 1;
      }),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params) {
          rendered.push(params);
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
      EXPRESSION_PRESETS: [{ id: "default", params: {} }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    stage.setState({ emotion: "happy" });
    expect(stage.playMotion("wave")).toBe(true);
    // t = (1583.3 - 1000) / 1000 / 1.4 ≈ 0.417（振りの山、happy の 0.28 と合わせて 1 超）
    rafCb(1583.3);
    const params = rendered.at(-1);
    expect(params.ParamArmR).toBeLessThanOrEqual(1);
    expect(params.ParamArmR).toBeGreaterThanOrEqual(0.9);
    stage.dispose();
  });

  it("reduce-motion では playMotion が false でパラメータが変わらない", async () => {
    const root = makeContainer();
    const win = {
      WebGL2RenderingContext: function WebGL2RenderingContext() {},
      matchMedia: () => ({ matches: true }),
      performance: { now: () => 2000 },
      requestAnimationFrame: vi.fn(),
      cancelAnimationFrame: vi.fn(),
      URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    };
    const rendered = [];
    const engine = {
      parseRigManifest: (rig) => rig,
      Live2DWebGLRenderer: class {
        async loadRig() {}
        render(params) {
          rendered.push(params);
        }
        dispose() {}
      },
      createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
      EXPRESSION_PRESETS: [{ id: "default", params: {} }],
    };
    const stage = createAvatarStage(root, {
      persona: "herta",
      get: async () => ({ ok: true, data: { rig: { parts: [{ src: "a.png" }] } } }),
      faceSrc: () => "/face.webp",
      engineLoader: async () => engine,
      fetchImpl: async () => ({ ok: true, blob: async () => ({}) }),
      win,
      doc: document,
    });
    await stage.ready;

    expect(stage.playMotion("nod")).toBe(false);
    stage.setState({ speaking: false });
    expect(rendered.at(-1).ParamAngleY).toBeCloseTo(idleMotion(2).params.ParamAngleY, 6);
    stage.dispose();
  });
});
