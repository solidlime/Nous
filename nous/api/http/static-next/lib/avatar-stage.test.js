import { gestureParams } from "./gesture.js";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  createAvatarStage,
  emotionExpression,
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
    expect(lastStates().mouth_closed_smirk.visible).toBe(true);

    expect(lastStates().eye_L_half.visible).toBe(false);
    expect(lastStates().eye_R_half.visible).toBe(false);

    stage.setState({ emotion: "smug" });
    expect(lastStates().eye_L_half.visible).toBe(true);
    expect(lastStates().eye_R_half.visible).toBe(true);
    // smug は smirk を parts に明示しているので口が消えない
    expect(lastStates().mouth_closed_smirk.visible).toBe(true);

    stage.setState({ emotion: "angry" });
    expect(lastStates().brow_L_angry.visible).toBe(true);
    expect(lastStates().brow_R_angry.visible).toBe(true);
    expect(lastStates().mouth_closed_frown.visible).toBe(true);
    expect(lastStates().face_anger.visible).toBe(true);
    expect(lastStates().brow_L.visible).toBe(false);
    expect(lastStates().mouth_closed_smirk.visible).toBe(false);

    stage.setState({ emotion: "neutral" });
    expect(lastStates().brow_L.visible).toBe(true);
    expect(lastStates().brow_R.visible).toBe(true);
    expect(lastStates().mouth_closed_smirk.visible).toBe(true);
    expect(lastStates().brow_L_angry.visible).toBe(false);
    expect(lastStates().mouth_closed_frown.visible).toBe(false);
    expect(lastStates().face_anger.visible).toBe(false);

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
});
