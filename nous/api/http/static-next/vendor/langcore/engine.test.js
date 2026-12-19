// @vitest-environment node
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));

describe("vendored LangCore bundle", () => {
  it(" exposes the engine API", async () => {
    const mod = await import("./engine.js");
    expect(typeof mod.parseRigManifest).toBe("function");
    expect(typeof mod.Live2DWebGLRenderer).toBe("function");
    expect(typeof mod.createDefaultParams).toBe("function");
  });

  it("does not reference blocked capabilities (MediaPipe, network, assets)", () => {
    const src = readFileSync(join(here, "engine.js"), "utf8");
    for (const needle of ["mediapipe", "public/characters", "from \"react\"", "from 'react'"]) {
      expect(src.toLowerCase()).not.toContain(needle);
    }
    expect(src).not.toContain("await fetch(");
  });

  it("parses a minimal schema 2 rig", async () => {
    const { parseRigManifest } = await import("./engine.js");
    const rig = parseRigManifest({ schema: 2, modelName: "fixture", version: "1.0.0", canvasWidth: 256, canvasHeight: 256,
      headPivot: [128, 80], neckPivot: [128, 180], eyeLCenter: [104, 110], eyeRCenter: [152, 110], mouthCenter: [128, 140],
      parts: [{ id: "face_base", group: "face", zIndex: 0, pivot: [128, 128], meshCols: 4, meshRows: 4, src: "parts/face.png", bounds: { x: 64, y: 64, w: 128, h: 128 } }],
    }, "fixture");
    expect(rig.parts.map((p) => p.id)).toEqual(["face_base"]);
  });

  it("parses the synthetic fixture pack rig and returns 6 parts", async () => {
    const { parseRigManifest } = await import("./engine.js");
    const raw = JSON.parse(
      readFileSync(join(here, "../../../../../../tests/fixtures/avatar-pack/rig.json"), "utf8"),
    );
    const rig = parseRigManifest(raw, "fixture");
    expect(rig.parts).toHaveLength(6);
    expect(rig.parts.map((p) => p.id)).toEqual([
      "body_base",
      "face_base",
      "eye_L_sclera",
      "eye_R_sclera",
      "mouth_cavity",
      "mouth_closed",
    ]);
  });
});
