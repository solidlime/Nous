// @vitest-environment node
import { describe, expect, it } from "vitest";

import { classifyPartRole, parseRigManifest, PartRole } from "./engine.js";

function part(id, group, zIndex) {
  return {
    id,
    group,
    zIndex,
    pivot: [50, 60],
    meshCols: 2,
    meshRows: 2,
    src: `parts/${id}.png`,
    bounds: { x: 10, y: 10, w: 80, h: 100 },
  };
}

const rig = {
  schema: 2,
  modelName: "fixture",
  version: "1.0.0",
  canvasWidth: 100,
  canvasHeight: 120,
  headPivot: [50, 40],
  neckPivot: [50, 90],
  eyeLCenter: [60, 50],
  eyeRCenter: [40, 50],
  mouthCenter: [50, 70],
  expressionAxes: { openMouth: -5, closedMouth: -5 },
  parts: [
    part("body_inner", "body", 4),
    part("face_base", "head", 15),
    part("eye_R_open", "face", 20),
    part("eye_L_open", "face", 21),
    part("eye_R_closed", "face", 33),
    part("eye_L_closed", "face", 34),
    part("mouth_lip_open", "face", 38),
    part("mouth_closed", "face", 40),
  ],
};

describe("parseRigManifest + classifyPartRole 実測", () => {
  const parsed = parseRigManifest(rig, "test");
  const roleOf = (id) => classifyPartRole(parsed.parts.find((p) => p.id === id)).role;

  it("parseRigManifest が rig を通す", () => {
    expect(parsed.canvasWidth).toBe(100);
    expect(parsed.canvasHeight).toBe(120);
    expect(parsed.headPivot).toEqual([50, 40]);
    expect(parsed.neckPivot).toEqual([50, 90]);
    expect(parsed.eyeLCenter).toEqual([60, 50]);
    expect(parsed.eyeRCenter).toEqual([40, 50]);
    expect(parsed.mouthCenter).toEqual([50, 70]);
    expect(parsed.expressionAxes).toEqual({ openMouth: -5, closedMouth: -5 });
    expect(parsed.parts.map((p) => [p.id, p.group, p.zIndex])).toEqual([
      ["body_inner", "body", 4],
      ["face_base", "head", 15],
      ["eye_R_open", "face", 20],
      ["eye_L_open", "face", 21],
      ["eye_R_closed", "face", 33],
      ["eye_L_closed", "face", 34],
      ["mouth_lip_open", "face", 38],
      ["mouth_closed", "face", 40],
    ]);
  });

  it("classifyPartRole が生成パックの命名を役割に分類する", () => {
    expect(roleOf("eye_R_open")).toBe(PartRole.EYE_GENERIC);
    expect(roleOf("eye_L_open")).toBe(PartRole.EYE_GENERIC);
    expect(roleOf("eye_R_closed")).toBe(PartRole.EYE_CLOSED);
    expect(roleOf("eye_L_closed")).toBe(PartRole.EYE_CLOSED);
    expect(roleOf("mouth_lip_open")).toBe(PartRole.MOUTH_CAVITY);
    expect(roleOf("mouth_closed")).toBe(PartRole.MOUTH_CLOSED);
    expect(roleOf("body_inner")).toBe(PartRole.BODY_INNER);
    expect(roleOf("face_base")).toBe(PartRole.FACE_BASE);
  });

  it("suffix なしの eye_L は EYE_GENERIC にならない（FALLBACK_HEAD）", () => {
    expect(classifyPartRole({ id: "eye_L", group: "face" }).role).toBe(PartRole.FALLBACK_HEAD);
  });

  it("eyeLCenter は eyeRCenter より右（x が大きい）", () => {
    expect(parsed.eyeLCenter[0]).toBeGreaterThan(parsed.eyeRCenter[0]);
  });
});
