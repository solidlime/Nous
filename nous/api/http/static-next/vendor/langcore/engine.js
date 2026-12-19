// nous/api/http/static-next/vendor/langcore/src/engine/eyeLayerOpacity.ts
function isClosedEyePartId(id) {
  return id.startsWith("eye_L_closed") || id.startsWith("eye_R_closed");
}
function isStarryEyePartId(id) {
  return id.startsWith("eye_L_starry") || id.startsWith("eye_R_starry");
}
function isParamDrivenEyeOverlayId(id) {
  return isClosedEyePartId(id) || isStarryEyePartId(id);
}
function normalizeManifestPartOpacity(id, rawOpacity) {
  const numeric = typeof rawOpacity === "number" && Number.isFinite(rawOpacity) ? Math.max(0, Math.min(1, rawOpacity)) : 1;
  if (numeric <= 1e-3 && isParamDrivenEyeOverlayId(id)) {
    return 1;
  }
  return numeric;
}
function computeClosedEyeOpacity(baseOpacity, eyeClosedFactor) {
  const base = Number.isFinite(baseOpacity) ? Math.max(0, Math.min(1, baseOpacity)) : 0;
  const closed = Number.isFinite(eyeClosedFactor) ? Math.max(0, Math.min(1, eyeClosedFactor)) : 0;
  return base * closed;
}
function computeStarryEyeOpacity(baseOpacity, starryParam, eyeClosedFactor, eyeOpenVal) {
  const base = Number.isFinite(baseOpacity) ? Math.max(0, Math.min(1, baseOpacity)) : 0;
  const starry = Number.isFinite(starryParam) ? Math.max(0, Math.min(1, starryParam)) : 0;
  const closed = Number.isFinite(eyeClosedFactor) ? Math.max(0, eyeClosedFactor) : 0;
  const open = Number.isFinite(eyeOpenVal) ? eyeOpenVal : 0;
  const closeFade = open < 0.16 ? Math.max(0, (open - 0.04) / 0.12) : 1;
  return base * starry * Math.max(0, 1 - closed * 1.2) * closeFade;
}

// nous/api/http/static-next/vendor/langcore/src/engine/bangsPassPlan.ts
var MAIN_PASS_MIN_OPACITY = 4e-3;
var BANGS_EFFECT_MIN_OPACITY = 0.02;
function createBangsPassPlan() {
  return {
    hasVisibleBangs: false,
    useExactBangsForShadow: false,
    overBangsTriggerPartId: null
  };
}
function isPartDrawnInMainPass(visible, liveOpacity) {
  return visible && Number.isFinite(liveOpacity) && liveOpacity > MAIN_PASS_MIN_OPACITY;
}
function isBangsEffectActive(visible, liveOpacity) {
  return visible && Number.isFinite(liveOpacity) && liveOpacity > BANGS_EFFECT_MIN_OPACITY;
}
function computeBangsShadowOpacity(shadowAlpha, casterLiveOpacity) {
  if (!Number.isFinite(shadowAlpha) || !Number.isFinite(casterLiveOpacity)) return 0;
  return Math.max(0, Math.min(1, shadowAlpha * casterLiveOpacity));
}
function resolveBangsPassPlanInto(allBangsParts, out) {
  let hasVisibleBangs = false;
  let useExactBangsForShadow = false;
  let lastDrawnBangsId = null;
  for (let i = 0; i < allBangsParts.length; i++) {
    const part = allBangsParts[i];
    if (!isPartDrawnInMainPass(part.meta.visible, part.liveOpacity)) continue;
    lastDrawnBangsId = part.meta.id;
    if (isBangsEffectActive(part.meta.visible, part.liveOpacity)) {
      hasVisibleBangs = true;
      if (part.meta.id === "hair_bangs") {
        useExactBangsForShadow = true;
      }
    }
  }
  out.hasVisibleBangs = hasVisibleBangs;
  out.useExactBangsForShadow = useExactBangsForShadow;
  out.overBangsTriggerPartId = hasVisibleBangs ? lastDrawnBangsId : null;
  return out;
}

// nous/api/http/static-next/vendor/langcore/src/engine/tongueOut.ts
var TONGUE_PROTRUDE_MIN = 0.08;
var TONGUE_MIN_MOUTH_OPEN = 0.3;
function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}
function smoothstep01(edge0, edge1, x) {
  const t = clamp((x - edge0) / (edge1 - edge0 || 1e-6), 0, 1);
  return t * t * (3 - 2 * t);
}
function isTongueOutPartId(id) {
  return id.startsWith("mouth_tongue_out");
}
function isCavityTonguePartId(id) {
  return id.startsWith("mouth_cavity_tongue");
}
function normalizeTongueManifestOpacity(id, normalizedOpacity) {
  if (isTongueOutPartId(id) && Number.isFinite(normalizedOpacity) && normalizedOpacity <= 1e-3) {
    return 1;
  }
  return normalizedOpacity;
}
function computeTongueMouthOpenFloor(tongueOut) {
  if (!Number.isFinite(tongueOut) || tongueOut <= 1e-3) return 0;
  return smoothstep01(0.02, 0.2, clamp(tongueOut, 0, 1)) * TONGUE_MIN_MOUTH_OPEN;
}
function computeTonguePoutDamping(tongueOut) {
  if (!Number.isFinite(tongueOut) || tongueOut <= 1e-3) return 1;
  return 1 - smoothstep01(0.06, 0.32, clamp(tongueOut, 0, 1));
}
function computeTongueOutPartOpacity(baseOpacity, tongueOut, openAlpha) {
  const base = Number.isFinite(baseOpacity) ? clamp(baseOpacity, 0, 1) : 0;
  const t = Number.isFinite(tongueOut) ? clamp(tongueOut, 0, 1) : 0;
  const open = Number.isFinite(openAlpha) ? clamp(openAlpha, 0, 1) : 0;
  if (base <= 0 || t <= TONGUE_PROTRUDE_MIN || open <= 0) return 0;
  return base * smoothstep01(TONGUE_PROTRUDE_MIN, 0.28, t) * open;
}
function computeInnerTongueOpacity(baseOpacity, openAlpha, poutBlend, tongueOut, hasDedicatedTongueOut, isClipped = true, hasOverLipFallback = true) {
  const base = Number.isFinite(baseOpacity) ? clamp(baseOpacity, 0, 1) : 0;
  const open = Number.isFinite(openAlpha) ? clamp(openAlpha, 0, 1) : 0;
  const pout = Number.isFinite(poutBlend) ? clamp(poutBlend, 0, 1) : 0;
  const normalOpacity = base * open * (1 - pout);
  const t = Number.isFinite(tongueOut) ? clamp(tongueOut, 0, 1) : 0;
  if (t <= 1e-3) return normalOpacity;
  if (hasDedicatedTongueOut) {
    return normalOpacity * (1 - smoothstep01(0.12, 0.38, t));
  }
  if (!isClipped && hasOverLipFallback) {
    return normalOpacity * (1 - smoothstep01(TONGUE_PROTRUDE_MIN, 0.28, t));
  }
  return base * open * Math.max(1 - pout, smoothstep01(TONGUE_PROTRUDE_MIN, 0.28, t));
}
function computeTongueFallbackPassOpacity(baseOpacity, tongueOut, openAlpha) {
  const base = Number.isFinite(baseOpacity) ? clamp(baseOpacity, 0, 1) : 0;
  const t = Number.isFinite(tongueOut) ? clamp(tongueOut, 0, 1) : 0;
  const open = Number.isFinite(openAlpha) ? clamp(openAlpha, 0, 1) : 0;
  if (base <= 0 || t <= TONGUE_PROTRUDE_MIN || open <= 0) return 0;
  return base * smoothstep01(TONGUE_PROTRUDE_MIN, 0.28, t) * open;
}
function createTonguePassPlan() {
  return {
    hasVisibleDedicatedTongueOut: false,
    useFallbackOverLipPass: false,
    overLipTriggerPartId: null
  };
}
function hasVisibleDedicatedTongueOutPart(mouthTongueOutParts) {
  for (let i = 0; i < mouthTongueOutParts.length; i++) {
    const p = mouthTongueOutParts[i];
    if (p.meta.visible && Number.isFinite(p.meta.opacity) && p.meta.opacity > MAIN_PASS_MIN_OPACITY) {
      return true;
    }
  }
  return false;
}
function hasDrawnMouthCavityPart(mouthCavityParts, openAlpha, poutBlend) {
  const open = Number.isFinite(openAlpha) ? clamp(openAlpha, 0, 1) : 0;
  const pout = Number.isFinite(poutBlend) ? clamp(poutBlend, 0, 1) : 0;
  const scale = open * (1 - pout);
  if (scale <= 0) return false;
  for (let i = 0; i < mouthCavityParts.length; i++) {
    const p = mouthCavityParts[i];
    if (Number.isFinite(p.meta.opacity) && isPartDrawnInMainPass(p.meta.visible, p.meta.opacity * scale)) {
      return true;
    }
  }
  return false;
}
function resolveTonguePassPlanInto(mouthCavityParts, mouthTongueParts, mouthTongueOutParts, tongueOut, out) {
  const hasVisibleDedicatedTongueOut = hasVisibleDedicatedTongueOutPart(mouthTongueOutParts);
  let hasVisibleInnerTongue = false;
  for (let i = 0; i < mouthTongueParts.length; i++) {
    const p = mouthTongueParts[i];
    if (p.meta.visible && Number.isFinite(p.meta.opacity) && p.meta.opacity > MAIN_PASS_MIN_OPACITY) {
      hasVisibleInnerTongue = true;
      break;
    }
  }
  let lastDrawnCavityId = null;
  for (let i = 0; i < mouthCavityParts.length; i++) {
    const p = mouthCavityParts[i];
    if (isPartDrawnInMainPass(p.meta.visible, p.liveOpacity)) {
      lastDrawnCavityId = p.meta.id;
    }
  }
  const t = Number.isFinite(tongueOut) ? clamp(tongueOut, 0, 1) : 0;
  const useFallbackOverLipPass = !hasVisibleDedicatedTongueOut && hasVisibleInnerTongue && t > TONGUE_PROTRUDE_MIN && lastDrawnCavityId !== null;
  out.hasVisibleDedicatedTongueOut = hasVisibleDedicatedTongueOut;
  out.useFallbackOverLipPass = useFallbackOverLipPass;
  out.overLipTriggerPartId = useFallbackOverLipPass ? lastDrawnCavityId : null;
  return out;
}
function applyTongueProtrusionDeltaInto(x, y, v, bounds, mouthShiftX, mouthX, tongueOut, out) {
  const t = Number.isFinite(tongueOut) ? clamp(tongueOut, 0, 1) : 0;
  if (t <= 0) {
    out[0] = x;
    out[1] = y;
    return;
  }
  const centerX = bounds.x + bounds.w * 0.5 + mouthShiftX;
  const vClamped = clamp(v, 0, 1);
  const vPow = Math.pow(vClamped, 1.35);
  const taper = 1 - t * (0.14 + 0.16 * vPow);
  const tipSwayX = mouthX * 4.5 * t * vPow;
  const rootDropY = t * bounds.h * 0.12 * (1 - vClamped);
  const droopY = t * (bounds.h * 0.52 + 8) * vPow;
  out[0] = centerX + (x - centerX) * taper + tipSwayX;
  out[1] = y + rootDropY + droopY;
}
function deformTongueVertexInto(x, y, u, v, bounds, mouthScaleX, mouthShiftX, mouthOpen, mouthPucker, mouthX, tongueOut, isDedicatedOut, out) {
  const boxCx = bounds.x + bounds.w * 0.5;
  const t = Number.isFinite(tongueOut) ? clamp(tongueOut, 0, 1) : 0;
  if (isDedicatedOut) {
    const topY2 = bounds.y + bounds.h * 0.12;
    const vClamped2 = clamp(v, 0, 1);
    const scaleX = Math.max(0.55, mouthScaleX * 0.96) * (0.76 + t * 0.24);
    const scaleY = 0.32 + t * 0.72;
    const swayX = mouthX * 4.5 * t * vClamped2 * vClamped2;
    out[0] = boxCx + (x - boxCx) * scaleX + mouthShiftX * 0.96 + swayX;
    out[1] = topY2 + (y - topY2) * scaleY + t * 3 * vClamped2 - mouthX * (u - 0.5) * 2.4;
    return;
  }
  const topY = bounds.y + bounds.h * 0.15;
  const baseScaleX = Math.max(0.5, mouthScaleX * 0.95);
  const baseY = topY + (y - topY) * (0.38 + mouthOpen * 0.8) + mouthOpen * 3.2 + mouthPucker * 2.2 - mouthX * (u - 0.5) * 3.6;
  if (t <= 0) {
    out[0] = boxCx + (x - boxCx) * baseScaleX + mouthShiftX * 0.96;
    out[1] = baseY;
    return;
  }
  const vClamped = clamp(v, 0, 1);
  const vPow = Math.pow(vClamped, 1.35);
  const widthScale = baseScaleX * (1 - t * (0.14 + 0.16 * vPow));
  const tipSwayX = mouthX * 4.5 * t * vPow;
  const rootDropY = t * bounds.h * 0.12 * (1 - vClamped);
  const droopY = t * (bounds.h * 0.52 + 8) * vPow;
  out[0] = boxCx + (x - boxCx) * widthScale + mouthShiftX * 0.96 + tipSwayX;
  out[1] = baseY + rootDropY + droopY;
}

// nous/api/http/static-next/vendor/langcore/src/accessories/userAccessories.ts
function isUserAccessoryPartId(partId) {
  return partId.startsWith("prop_user_") || partId.startsWith("badge_user_");
}

// nous/api/http/static-next/vendor/langcore/src/engine/partRole.ts
var PartRole = {
  BODY_INNER: 0,
  BODY_GENERIC: 1,
  JACKET_TORSO: 2,
  SKIRT_PLEATED: 3,
  CLOTH_SWAY: 4,
  STRAP: 5,
  HIP_POUCH: 6,
  WAIST_RIBBON: 7,
  RIBBON: 8,
  TAIL: 9,
  ARM_LIMB: 10,
  LOWER_BODY: 11,
  CHEST_ACCESSORY: 12,
  NECK_SHADOW: 13,
  TWINTAIL: 14,
  BUTTERFLY: 15,
  BACK_HAIR_WARP: 16,
  HAIR_BACK_STRAND: 17,
  CAT_EAR: 18,
  HEAD_FIN: 19,
  MAID_HEADDRESS: 20,
  EAR: 21,
  FACE_BASE: 22,
  FACE_EXTRA: 23,
  BLUSH: 24,
  NOSE: 25,
  EYE_SCLERA: 26,
  EYE_IRIS: 27,
  EYE_PUPIL: 28,
  EYE_HIGHLIGHT_MAIN: 29,
  EYE_HIGHLIGHT_SUB: 30,
  EYE_STARRY: 31,
  EYE_LASHES_UPPER: 32,
  EYE_LASHES_LOWER: 33,
  EYE_CREASE: 34,
  EYE_CLOSED: 35,
  EYE_GENERIC: 36,
  BROW: 37,
  MOUTH_CLOSED: 38,
  MOUTH_POUT: 39,
  MOUTH_CAVITY: 40,
  MOUTH_TEETH: 41,
  MOUTH_TONGUE: 42,
  MOUTH_TONGUE_OUT: 53,
  MOUTH_GENERIC: 43,
  HAIR_SIDE: 44,
  HAIR_BANGS: 45,
  AHOGE: 46,
  PROP_HEAD: 47,
  PROP_HAND: 48,
  PROP_FLOAT: 49,
  FALLBACK_HEAD: 50,
  FALLBACK_BODY: 51,
  GLASSES: 52,
  PROP_SHOULDER: 54
};
var LEGACY_TAIL_PREFIXES = ["whale_tail"];
var LEGACY_PROP_HAND_TOKENS = ["rice", "basin"];
function isTailPartId(id) {
  return id === "tail" || id.startsWith("tail_") || LEGACY_TAIL_PREFIXES.some((prefix) => id.startsWith(prefix));
}
function detectSideSign(id) {
  if (/(?:^|_)L(?:_|\d|$)/.test(id)) return 1;
  if (/(?:^|_)R(?:_|\d|$)/.test(id)) return -1;
  return 0;
}
function classifyPartRole(meta) {
  if (meta.attach !== void 0) {
    switch (meta.attach) {
      case "head":
        return { role: PartRole.PROP_HEAD, sideSign: 0, isExactId: true };
      case "head_float":
        return { role: PartRole.PROP_FLOAT, sideSign: 0, isExactId: false };
      case "shoulder_L":
        return { role: PartRole.PROP_SHOULDER, sideSign: 1, isExactId: false };
      case "shoulder_R":
        return { role: PartRole.PROP_SHOULDER, sideSign: -1, isExactId: false };
      case "hand_L":
        return { role: PartRole.ARM_LIMB, sideSign: 1, isExactId: false };
      case "hand_R":
        return { role: PartRole.ARM_LIMB, sideSign: -1, isExactId: false };
    }
  }
  const id = meta.id;
  let sideSign = detectSideSign(id);
  if (id.startsWith("prop_")) {
    if (id.includes("hat") || id.includes("helmet")) {
      return { role: PartRole.PROP_HEAD, sideSign: 0, isExactId: true };
    }
    if (id.includes("hand") || LEGACY_PROP_HAND_TOKENS.some((tok) => id.includes(tok))) {
      return { role: PartRole.PROP_HAND, sideSign, isExactId: false };
    }
    return { role: PartRole.PROP_FLOAT, sideSign, isExactId: false };
  }
  if (id.startsWith("eye_L_") || id.startsWith("eye_R_")) {
    sideSign = id.startsWith("eye_L_") ? 1 : -1;
    if (isClosedEyePartId(id)) {
      return {
        role: PartRole.EYE_CLOSED,
        sideSign,
        isExactId: id === "eye_L_closed" || id === "eye_R_closed"
      };
    }
    if (id.startsWith("eye_L_sclera") || id.startsWith("eye_R_sclera")) {
      return {
        role: PartRole.EYE_SCLERA,
        sideSign,
        isExactId: id === "eye_L_sclera" || id === "eye_R_sclera"
      };
    }
    const pupilStem = sideSign > 0 ? "eye_L_pupil" : "eye_R_pupil";
    const irisPupilStem = sideSign > 0 ? "eye_L_iris_pupil" : "eye_R_iris_pupil";
    if (id === pupilStem || id.startsWith(`${pupilStem}_`) || id === irisPupilStem || id.startsWith(`${irisPupilStem}_`)) {
      return {
        role: PartRole.EYE_PUPIL,
        sideSign,
        isExactId: id === pupilStem || id === irisPupilStem
      };
    }
    if (id.startsWith("eye_L_iris") || id.startsWith("eye_R_iris")) {
      return {
        role: PartRole.EYE_IRIS,
        sideSign,
        isExactId: id === "eye_L_iris" || id === "eye_R_iris"
      };
    }
    if (id.startsWith("eye_L_highlight_main") || id.startsWith("eye_R_highlight_main")) {
      return {
        role: PartRole.EYE_HIGHLIGHT_MAIN,
        sideSign,
        isExactId: id === "eye_L_highlight_main" || id === "eye_R_highlight_main"
      };
    }
    if (id.startsWith("eye_L_highlight_sub") || id.startsWith("eye_R_highlight_sub")) {
      return {
        role: PartRole.EYE_HIGHLIGHT_SUB,
        sideSign,
        isExactId: id === "eye_L_highlight_sub" || id === "eye_R_highlight_sub"
      };
    }
    if (isStarryEyePartId(id)) {
      return {
        role: PartRole.EYE_STARRY,
        sideSign,
        isExactId: id === "eye_L_starry" || id === "eye_R_starry"
      };
    }
    if (id.startsWith("eye_L_lashes_upper") || id.startsWith("eye_R_lashes_upper")) {
      return {
        role: PartRole.EYE_LASHES_UPPER,
        sideSign,
        isExactId: id === "eye_L_lashes_upper" || id === "eye_R_lashes_upper"
      };
    }
    if (id.startsWith("eye_L_lashes_lower") || id.startsWith("eye_R_lashes_lower")) {
      return {
        role: PartRole.EYE_LASHES_LOWER,
        sideSign,
        isExactId: id === "eye_L_lashes_lower" || id === "eye_R_lashes_lower"
      };
    }
    if (id.startsWith("eye_L_crease") || id.startsWith("eye_R_crease")) {
      return {
        role: PartRole.EYE_CREASE,
        sideSign,
        isExactId: id === "eye_L_crease" || id === "eye_R_crease"
      };
    }
    return { role: PartRole.EYE_GENERIC, sideSign, isExactId: false };
  }
  if (id.startsWith("mouth_")) {
    if (id.startsWith("mouth_closed") || id.startsWith("mouth_corner_shadow")) {
      return { role: PartRole.MOUTH_CLOSED, sideSign: 0, isExactId: id === "mouth_closed" };
    }
    if (id.startsWith("mouth_pout")) {
      return { role: PartRole.MOUTH_POUT, sideSign: 0, isExactId: id === "mouth_pout" };
    }
    if (id.startsWith("mouth_cavity") || id.startsWith("mouth_lip_open")) {
      return {
        role: PartRole.MOUTH_CAVITY,
        sideSign: 0,
        isExactId: id === "mouth_cavity" || id === "mouth_lip_open"
      };
    }
    if (id.startsWith("mouth_teeth")) {
      return { role: PartRole.MOUTH_TEETH, sideSign: 0, isExactId: id === "mouth_teeth" };
    }
    if (isTongueOutPartId(id)) return { role: PartRole.MOUTH_TONGUE_OUT, sideSign: 0, isExactId: id === "mouth_tongue_out" };
    if (id.startsWith("mouth_tongue")) {
      return { role: PartRole.MOUTH_TONGUE, sideSign: 0, isExactId: id === "mouth_tongue" };
    }
    return { role: PartRole.MOUTH_GENERIC, sideSign: 0, isExactId: false };
  }
  if (id.startsWith("brow_L")) {
    return { role: PartRole.BROW, sideSign: 1, isExactId: id === "brow_L" };
  }
  if (id.startsWith("brow_R")) {
    return { role: PartRole.BROW, sideSign: -1, isExactId: id === "brow_R" };
  }
  if (id.startsWith("nose")) {
    return { role: PartRole.NOSE, sideSign: 0, isExactId: id === "nose" };
  }
  if (id.startsWith("ear_L") || id.startsWith("ear_R")) {
    sideSign = id.startsWith("ear_L") ? 1 : -1;
    return { role: PartRole.EAR, sideSign, isExactId: id === "ear_L" || id === "ear_R" };
  }
  if (id === "face_base") {
    return { role: PartRole.FACE_BASE, sideSign: 0, isExactId: true };
  }
  if (id.startsWith("face_")) {
    return { role: PartRole.FACE_EXTRA, sideSign, isExactId: false };
  }
  if (id.startsWith("blush")) {
    return { role: PartRole.BLUSH, sideSign, isExactId: id === "blush" };
  }
  if (id.startsWith("cat_ear_L") || id.startsWith("cat_ear_R")) {
    sideSign = id.startsWith("cat_ear_L") ? 1 : -1;
    return { role: PartRole.CAT_EAR, sideSign, isExactId: id === "cat_ear_L" || id === "cat_ear_R" };
  }
  if (id.startsWith("head_fin_L") || id.startsWith("head_fin_R") || id.startsWith("fin_L") || id.startsWith("fin_R")) {
    sideSign = id.includes("_L") ? 1 : -1;
    return {
      role: PartRole.HEAD_FIN,
      sideSign,
      isExactId: id === "head_fin_L" || id === "head_fin_R"
    };
  }
  if (id === "glasses" || id.startsWith("glasses_") || id.startsWith("prop_glasses")) {
    return { role: PartRole.GLASSES, sideSign: 0, isExactId: id === "glasses" };
  }
  if (id.startsWith("maid_headdress") || id.startsWith("headdress_") || id.startsWith("bow_head_")) {
    return {
      role: PartRole.MAID_HEADDRESS,
      sideSign,
      isExactId: id === "maid_headdress" || id === "maid_headdress_base"
    };
  }
  if (id.startsWith("butterfly_L") || id.startsWith("butterfly_R")) {
    sideSign = id.startsWith("butterfly_L") ? 1 : -1;
    return {
      role: PartRole.BUTTERFLY,
      sideSign,
      isExactId: id === "butterfly_L" || id === "butterfly_R"
    };
  }
  if (id === "back_hair") {
    return { role: PartRole.BACK_HAIR_WARP, sideSign: 0, isExactId: true };
  }
  if (id.startsWith("hair_back_") || id.startsWith("back_hair_")) {
    return {
      role: PartRole.HAIR_BACK_STRAND,
      sideSign,
      isExactId: id === "hair_back_core" || id === "hair_back_sheen"
    };
  }
  if (id.startsWith("twintail_L") || id.startsWith("twintail_R")) {
    sideSign = id.startsWith("twintail_L") ? 1 : -1;
    return {
      role: PartRole.TWINTAIL,
      sideSign,
      isExactId: id === "twintail_L" || id === "twintail_R"
    };
  }
  if (id.startsWith("hair_side_L") || id.startsWith("hair_side_R")) {
    sideSign = id.startsWith("hair_side_L") ? 1 : -1;
    return {
      role: PartRole.HAIR_SIDE,
      sideSign,
      isExactId: id === "hair_side_L" || id === "hair_side_R"
    };
  }
  if (id.startsWith("hair_bangs")) {
    return { role: PartRole.HAIR_BANGS, sideSign, isExactId: id === "hair_bangs" };
  }
  if (id.startsWith("ahoge")) {
    return { role: PartRole.AHOGE, sideSign, isExactId: id === "ahoge" };
  }
  if (isTailPartId(id)) {
    return {
      role: PartRole.TAIL,
      sideSign,
      isExactId: id === "tail" || id === "tail_base" || id === "whale_tail" || id === "whale_tail_base"
    };
  }
  if (id === "body_inner") {
    return { role: PartRole.BODY_INNER, sideSign: 0, isExactId: true };
  }
  if (id.startsWith("neck_shadow")) {
    return { role: PartRole.NECK_SHADOW, sideSign: 0, isExactId: id === "neck_shadow" };
  }
  if (id.startsWith("body_")) {
    return { role: PartRole.BODY_GENERIC, sideSign, isExactId: false };
  }
  if (id.startsWith("jacket_torso")) {
    return { role: PartRole.JACKET_TORSO, sideSign, isExactId: id === "jacket_torso" };
  }
  if (id === "skirt_pleated") {
    return { role: PartRole.SKIRT_PLEATED, sideSign: 0, isExactId: true };
  }
  if (id.startsWith("skirt_") || id.startsWith("apron_") || id.startsWith("lace_")) {
    return { role: PartRole.CLOTH_SWAY, sideSign, isExactId: false };
  }
  if (id.startsWith("strap_")) {
    return {
      role: PartRole.STRAP,
      sideSign: sideSign || (id.includes("_L") ? 1 : -1),
      isExactId: id === "strap_L" || id === "strap_R"
    };
  }
  if (id.startsWith("hip_pouch_")) {
    return { role: PartRole.HIP_POUCH, sideSign, isExactId: id === "hip_pouch_ribbon_L" };
  }
  if (id.startsWith("waist_ribbon") || id.startsWith("bow_waist_")) {
    return { role: PartRole.WAIST_RIBBON, sideSign, isExactId: id === "waist_ribbon" };
  }
  if (id.startsWith("ribbon_")) {
    return { role: PartRole.RIBBON, sideSign, isExactId: id === "ribbon_R" };
  }
  if (id.startsWith("arm_L") || id.startsWith("arm_R") || id.startsWith("sleeve_") || id.startsWith("hand_")) {
    if (sideSign === 0) {
      sideSign = id.includes("left") ? 1 : id.includes("right") ? -1 : 1;
    }
    return { role: PartRole.ARM_LIMB, sideSign, isExactId: id === "arm_L" || id === "arm_R" };
  }
  if (id.startsWith("leg_") || id.startsWith("shoe_")) {
    return { role: PartRole.LOWER_BODY, sideSign, isExactId: false };
  }
  if (id.startsWith("bodice_") || id.startsWith("collar_") || id.startsWith("brooch") || id.startsWith("badge_") || id.startsWith("shoulder_lace_")) {
    return { role: PartRole.CHEST_ACCESSORY, sideSign, isExactId: false };
  }
  if (meta.group === "head" || meta.group === "face" || meta.group === "hair") {
    return { role: PartRole.FALLBACK_HEAD, sideSign, isExactId: false };
  }
  return { role: PartRole.FALLBACK_BODY, sideSign, isExactId: false };
}
function isHeadAttachedRole(role) {
  switch (role) {
    case PartRole.TWINTAIL:
    case PartRole.BUTTERFLY:
    case PartRole.BACK_HAIR_WARP:
    case PartRole.HAIR_BACK_STRAND:
    case PartRole.CAT_EAR:
    case PartRole.HEAD_FIN:
    case PartRole.MAID_HEADDRESS:
    case PartRole.GLASSES:
    case PartRole.EAR:
    case PartRole.FACE_BASE:
    case PartRole.FACE_EXTRA:
    case PartRole.BLUSH:
    case PartRole.NOSE:
    case PartRole.EYE_SCLERA:
    case PartRole.EYE_IRIS:
    case PartRole.EYE_PUPIL:
    case PartRole.EYE_HIGHLIGHT_MAIN:
    case PartRole.EYE_HIGHLIGHT_SUB:
    case PartRole.EYE_STARRY:
    case PartRole.EYE_LASHES_UPPER:
    case PartRole.EYE_LASHES_LOWER:
    case PartRole.EYE_CREASE:
    case PartRole.EYE_CLOSED:
    case PartRole.EYE_GENERIC:
    case PartRole.BROW:
    case PartRole.MOUTH_CLOSED:
    case PartRole.MOUTH_POUT:
    case PartRole.MOUTH_CAVITY:
    case PartRole.MOUTH_TEETH:
    case PartRole.MOUTH_TONGUE_OUT:
    case PartRole.MOUTH_TONGUE:
    case PartRole.MOUTH_GENERIC:
    case PartRole.HAIR_SIDE:
    case PartRole.HAIR_BANGS:
    case PartRole.AHOGE:
    case PartRole.PROP_HEAD:
    case PartRole.FALLBACK_HEAD:
      return true;
    default:
      return false;
  }
}
function isHead9AxisEligiblePart(meta) {
  if (isUserAccessoryPartId(meta.id)) return false;
  return isHeadAttachedRole(classifyPartRole(meta).role);
}

// nous/api/http/static-next/vendor/langcore/src/engine/head9Axis.ts
var HEAD_9_AXIS_POSE_KEYS = [
  "center",
  "left",
  "right",
  "up",
  "down",
  "upLeft",
  "upRight",
  "downLeft",
  "downRight"
];
var HEAD_9_AXIS_GROUP_IDS = ["hair", "head", "face", "accessory"];
var ZERO_GRID_16 = new Float32Array(16);
function clamp2(v, min, max) {
  if (!Number.isFinite(v)) return min <= 0 && max >= 0 ? 0 : min;
  return v < min ? min : v > max ? max : v;
}
function sanitizeAngle(v) {
  return Number.isFinite(v) ? v : 0;
}
function smoothstep012(edge0, edge1, x) {
  const safeX = sanitizeAngle(x);
  const t = clamp2((safeX - edge0) / (edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}
function isHead9AxisActive(enabled, capabilities) {
  return (enabled ?? true) && Boolean(capabilities?.head9Axis);
}
function computeHead9AxisBounds(rects) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (let i = 0; i < rects.length; i++) {
    const r = rects[i];
    if (r.x < minX) minX = r.x;
    if (r.y < minY) minY = r.y;
    if (r.x + r.w > maxX) maxX = r.x + r.w;
    if (r.y + r.h > maxY) maxY = r.y + r.h;
  }
  if (!Number.isFinite(minX) || maxX <= minX || maxY <= minY) return null;
  return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
}
function interpolateHead9AxisGridInto(gridSet, axNorm, ayNorm, outDx, outDy) {
  const ax = clamp2(axNorm, -1, 1);
  const ay = clamp2(ayNorm, -1, 1);
  const tx = ax < 0 ? -ax : ax;
  const ty = ay < 0 ? -ay : ay;
  const g0 = gridSet.center;
  const gx = ax < 0 ? gridSet.left : gridSet.right;
  const gy = ay < 0 ? gridSet.down : gridSet.up;
  const gxy = ax < 0 ? ay < 0 ? gridSet.downLeft : gridSet.upLeft : ay < 0 ? gridSet.downRight : gridSet.upRight;
  if (!g0 && !gx && !gy && !gxy) {
    outDx.fill(0);
    outDy.fill(0);
    return false;
  }
  const g0Dx = g0 ? g0.dx : ZERO_GRID_16;
  const g0Dy = g0 ? g0.dy : ZERO_GRID_16;
  const gxDx = gx ? gx.dx : ZERO_GRID_16;
  const gxDy = gx ? gx.dy : ZERO_GRID_16;
  const gyDx = gy ? gy.dx : ZERO_GRID_16;
  const gyDy = gy ? gy.dy : ZERO_GRID_16;
  let nonZero = false;
  if (gxy) {
    const w00 = (1 - tx) * (1 - ty);
    const w10 = tx * (1 - ty);
    const w01 = (1 - tx) * ty;
    const w11 = tx * ty;
    const gxyDx = gxy.dx;
    const gxyDy = gxy.dy;
    for (let i = 0; i < 16; i++) {
      const dx = g0Dx[i] * w00 + gxDx[i] * w10 + gyDx[i] * w01 + gxyDx[i] * w11;
      const dy = g0Dy[i] * w00 + gxDy[i] * w10 + gyDy[i] * w01 + gxyDy[i] * w11;
      outDx[i] = dx;
      outDy[i] = dy;
      if (!nonZero && (Math.abs(dx) > 1e-5 || Math.abs(dy) > 1e-5)) {
        nonZero = true;
      }
    }
  } else {
    const w0 = 1 - tx - ty;
    for (let i = 0; i < 16; i++) {
      const dx = g0Dx[i] * w0 + gxDx[i] * tx + gyDx[i] * ty;
      const dy = g0Dy[i] * w0 + gxDy[i] * tx + gyDy[i] * ty;
      outDx[i] = dx;
      outDy[i] = dy;
      if (!nonZero && (Math.abs(dx) > 1e-5 || Math.abs(dy) > 1e-5)) {
        nonZero = true;
      }
    }
  }
  return nonZero;
}
function evaluateAxisOpacity(rule, angleDeg) {
  let factor = 1;
  if (rule.fadeInStart !== void 0 && rule.fadeInEnd !== void 0) {
    factor *= smoothstep012(rule.fadeInStart, rule.fadeInEnd, angleDeg);
  }
  if (rule.fadeOutStart !== void 0 && rule.fadeOutEnd !== void 0) {
    factor *= 1 - smoothstep012(rule.fadeOutStart, rule.fadeOutEnd, angleDeg);
  }
  return clamp2(rule.minOpacity + (rule.maxOpacity - rule.minOpacity) * factor, 0, 1);
}
function evaluateAngleOpacity(rule, angleXDeg, angleYDeg, active9Axis = true) {
  const safeX = active9Axis ? sanitizeAngle(angleXDeg) : 0;
  const safeY = active9Axis ? sanitizeAngle(angleYDeg) : 0;
  let mult = 1;
  if (rule.x) {
    mult *= evaluateAxisOpacity(rule.x, safeX);
  }
  if (rule.y) {
    mult *= evaluateAxisOpacity(rule.y, safeY);
  }
  return clamp2(mult, 0, 1);
}
function computeEffectivePartZIndex(baseZIndex, zShift, angleXDeg, active9Axis) {
  if (!active9Axis || !zShift) return baseZIndex;
  const safeX = sanitizeAngle(angleXDeg);
  if (zShift.threshold <= 0) {
    if (safeX < 0) return baseZIndex + zShift.neg;
    if (safeX > 0) return baseZIndex + zShift.pos;
    return baseZIndex;
  }
  if (safeX <= -zShift.threshold) return baseZIndex + zShift.neg;
  if (safeX >= zShift.threshold) return baseZIndex + zShift.pos;
  return baseZIndex;
}
function sortDrawOrderInPlace(baseParts, outOrder, scratchZ, getBaseZ, getZShift, getBaseOrder, angleXDeg, active9Axis) {
  const n = baseParts.length;
  outOrder.length = n;
  for (let i = 0; i < n; i++) {
    const part = baseParts[i];
    outOrder[i] = part;
    scratchZ[i] = computeEffectivePartZIndex(
      getBaseZ(part),
      getZShift(part),
      angleXDeg,
      active9Axis
    );
  }
  if (!active9Axis) return;
  for (let i = 1; i < n; i++) {
    const curPart = outOrder[i];
    const curZ = scratchZ[i];
    const curOrder = getBaseOrder(curPart);
    let j = i - 1;
    while (j >= 0) {
      const prevZ = scratchZ[j];
      if (prevZ < curZ) break;
      if (prevZ === curZ && getBaseOrder(outOrder[j]) < curOrder) break;
      outOrder[j + 1] = outOrder[j];
      scratchZ[j + 1] = prevZ;
      j--;
    }
    outOrder[j + 1] = curPart;
    scratchZ[j + 1] = curZ;
  }
}

// nous/api/http/static-next/vendor/langcore/src/characters/parseRig.ts
function isRecord(v) {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}
function asNumber(v, field) {
  if (typeof v !== "number" || !Number.isFinite(v)) {
    throw new Error(`Invalid numeric field "${field}" in rig.json`);
  }
  return v;
}
function asString(v, field) {
  if (typeof v !== "string" || v.length === 0) {
    throw new Error(`Invalid string field "${field}" in rig.json`);
  }
  return v;
}
function asPair(v, field) {
  if (!Array.isArray(v) || v.length < 2) {
    throw new Error(`Invalid coordinate pair "${field}" in rig.json`);
  }
  return [asNumber(v[0], `${field}[0]`), asNumber(v[1], `${field}[1]`)];
}
function toCanvasPixels(pair, width, height) {
  if (pair[0] <= 1.5 && pair[1] <= 1.5) {
    return [pair[0] * width, pair[1] * height];
  }
  return [pair[0], pair[1]];
}
var VALID_GROUPS = /* @__PURE__ */ new Set(["hair", "head", "face", "accessory", "body"]);
var VALID_PART_ATTACH = /* @__PURE__ */ new Set([
  "head",
  "head_float",
  "shoulder_L",
  "shoulder_R",
  "hand_L",
  "hand_R"
]);
function fnv1aHash(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(16).padStart(8, "0");
}
function isBustTorsoPartId(id) {
  return id === "body_inner" || id.startsWith("body_") || id.startsWith("jacket_torso") || id.startsWith("bodice_");
}
function resolveRigBust(raw, schema, canvasWidth, canvasHeight, neckPivot, eyeLCenter, eyeRCenter, parts) {
  if (raw === false || raw === null) return null;
  if (raw !== void 0 && !isRecord(raw)) {
    throw new Error('Invalid "bust" in rig.json: expected an object, false, or null');
  }
  if (!parts.some((p) => isBustTorsoPartId(p.id))) return null;
  if (isRecord(raw)) {
    const left = asPair(raw.left, "bust.left");
    const right = asPair(raw.right, "bust.right");
    const radius = asPair(raw.radius, "bust.radius");
    const normalized = schema === 1 && left[0] <= 1.5 && left[1] <= 1.5 && right[0] <= 1.5 && right[1] <= 1.5;
    const sx = normalized ? canvasWidth : 1;
    const sy = normalized ? canvasHeight : 1;
    const rNorm = normalized && radius[0] <= 1.5 && radius[1] <= 1.5;
    const amountRaw = raw.amount === void 0 ? 1 : asNumber(raw.amount, "bust.amount");
    return {
      left: [left[0] * sx, left[1] * sy],
      right: [right[0] * sx, right[1] * sy],
      radius: [
        Math.max(4, radius[0] * (rNorm ? canvasWidth : 1)),
        Math.max(4, radius[1] * (rNorm ? canvasHeight : 1))
      ],
      amount: Math.max(0, Math.min(2, amountRaw)),
      explicit: true
    };
  }
  const eyeY = (eyeLCenter[1] + eyeRCenter[1]) * 0.5;
  const headUnit = Math.max(24, neckPivot[1] - eyeY);
  const eyeHalf = Math.max(12, Math.abs(eyeLCenter[0] - eyeRCenter[0]) * 0.5);
  const leftSign = eyeLCenter[0] >= eyeRCenter[0] ? 1 : -1;
  const halfSep = eyeHalf * 1.2;
  const cy = neckPivot[1] + headUnit * 1.05;
  const rx = halfSep * 0.95;
  return {
    left: [neckPivot[0] + leftSign * halfSep, cy],
    right: [neckPivot[0] - leftSign * halfSep, cy],
    radius: [rx, rx * 0.92],
    amount: 0.6,
    explicit: false
  };
}
var VALID_HEAD_9_AXIS_POSE_KEYS = new Set(HEAD_9_AXIS_POSE_KEYS);
var VALID_HEAD_9_AXIS_GROUP_IDS = new Set(HEAD_9_AXIS_GROUP_IDS);
var VALID_ANGLE_OPACITY_AXIS_KEYS = /* @__PURE__ */ new Set([
  "minOpacity",
  "maxOpacity",
  "fadeInStart",
  "fadeInEnd",
  "fadeOutStart",
  "fadeOutEnd"
]);
var VALID_BOUNDS_KEYS = /* @__PURE__ */ new Set(["x", "y", "w", "h"]);
function parseAngleOpacityAxisRule(raw, field) {
  if (!isRecord(raw)) {
    throw new Error(`Invalid "${field}" in rig.json: expected an object`);
  }
  for (const key of Object.keys(raw)) {
    if (!VALID_ANGLE_OPACITY_AXIS_KEYS.has(key)) {
      throw new Error(`Unknown key "${key}" in "${field}"`);
    }
  }
  const minOpacity = raw.minOpacity === void 0 ? 0 : asNumber(raw.minOpacity, `${field}.minOpacity`);
  const maxOpacity = raw.maxOpacity === void 0 ? 1 : asNumber(raw.maxOpacity, `${field}.maxOpacity`);
  if (minOpacity < 0 || minOpacity > 1 || maxOpacity < 0 || maxOpacity > 1 || minOpacity > maxOpacity) {
    throw new Error(`Invalid opacity range in "${field}": expected 0 <= minOpacity <= maxOpacity <= 1`);
  }
  const hasFadeIn = raw.fadeInStart !== void 0 || raw.fadeInEnd !== void 0;
  const hasFadeOut = raw.fadeOutStart !== void 0 || raw.fadeOutEnd !== void 0;
  if (!hasFadeIn && !hasFadeOut) {
    throw new Error(`Invalid "${field}": expected fadeInStart/fadeInEnd and/or fadeOutStart/fadeOutEnd`);
  }
  let fadeInStart;
  let fadeInEnd;
  if (hasFadeIn) {
    fadeInStart = asNumber(raw.fadeInStart, `${field}.fadeInStart`);
    fadeInEnd = asNumber(raw.fadeInEnd, `${field}.fadeInEnd`);
    if (fadeInStart >= fadeInEnd) {
      throw new Error(`Invalid "${field}": fadeInStart must be less than fadeInEnd`);
    }
  }
  let fadeOutStart;
  let fadeOutEnd;
  if (hasFadeOut) {
    fadeOutStart = asNumber(raw.fadeOutStart, `${field}.fadeOutStart`);
    fadeOutEnd = asNumber(raw.fadeOutEnd, `${field}.fadeOutEnd`);
    if (fadeOutStart >= fadeOutEnd) {
      throw new Error(`Invalid "${field}": fadeOutStart must be less than fadeOutEnd`);
    }
  }
  if (fadeInEnd !== void 0 && fadeOutStart !== void 0 && fadeInEnd > fadeOutStart) {
    throw new Error(`Invalid "${field}": fadeInEnd must be <= fadeOutStart`);
  }
  return {
    minOpacity,
    maxOpacity,
    ...fadeInStart !== void 0 ? { fadeInStart, fadeInEnd } : {},
    ...fadeOutStart !== void 0 ? { fadeOutStart, fadeOutEnd } : {}
  };
}
function parsePartAngleOpacity(raw, field) {
  if (!isRecord(raw)) {
    throw new Error(`Invalid "${field}" in rig.json: expected an object`);
  }
  for (const key of Object.keys(raw)) {
    if (key !== "x" && key !== "y") {
      throw new Error(`Unknown key "${key}" in "${field}"`);
    }
  }
  const x = raw.x !== void 0 ? parseAngleOpacityAxisRule(raw.x, `${field}.x`) : void 0;
  const y = raw.y !== void 0 ? parseAngleOpacityAxisRule(raw.y, `${field}.y`) : void 0;
  if (!x && !y) {
    throw new Error(`Invalid "${field}": expected at least one of "x" or "y"`);
  }
  return { ...x ? { x } : {}, ...y ? { y } : {} };
}
function parsePartZShiftByAngleX(raw, field) {
  if (!isRecord(raw)) {
    throw new Error(`Invalid "${field}" in rig.json: expected an object`);
  }
  for (const key of Object.keys(raw)) {
    if (key !== "neg" && key !== "pos" && key !== "threshold") {
      throw new Error(`Unknown key "${key}" in "${field}"`);
    }
  }
  const neg = raw.neg === void 0 ? 0 : asNumber(raw.neg, `${field}.neg`);
  const pos = raw.pos === void 0 ? 0 : asNumber(raw.pos, `${field}.pos`);
  const threshold = raw.threshold === void 0 ? 12 : asNumber(raw.threshold, `${field}.threshold`);
  if (threshold < 0 || threshold > 30) {
    throw new Error(`Invalid "${field}.threshold": expected a number in [0, 30]`);
  }
  if (neg === 0 && pos === 0) {
    throw new Error(`Invalid "${field}": at least one of "neg" or "pos" must be non-zero`);
  }
  return { neg, pos, threshold };
}
function parseGrid16(raw, field, maxAbsDelta) {
  if (!Array.isArray(raw) || raw.length !== 16) {
    throw new Error(`Invalid "${field}" in rig.json: expected a 16-number 4x4 grid`);
  }
  const out = new Array(16);
  for (let i = 0; i < 16; i++) {
    const val = asNumber(raw[i], `${field}[${i}]`);
    if (Math.abs(val) > maxAbsDelta) {
      throw new Error(`Invalid "${field}[${i}]": delta magnitude exceeds limit (${maxAbsDelta}px)`);
    }
    out[i] = val;
  }
  return out;
}
function parseHead9AxisGridPose(raw, field, maxAbsDelta) {
  if (!isRecord(raw)) {
    throw new Error(`Invalid "${field}" in rig.json: expected an object with dx and dy`);
  }
  for (const key of Object.keys(raw)) {
    if (key !== "dx" && key !== "dy") {
      throw new Error(`Unknown key "${key}" in "${field}"`);
    }
  }
  return {
    dx: parseGrid16(raw.dx, `${field}.dx`, maxAbsDelta),
    dy: parseGrid16(raw.dy, `${field}.dy`, maxAbsDelta)
  };
}
function parseHead9AxisGridSet(raw, field, maxAbsDelta, ignoreKeys) {
  const out = {};
  let poseCount = 0;
  for (const [key, value] of Object.entries(raw)) {
    if (ignoreKeys?.has(key) || value === void 0) continue;
    if (!VALID_HEAD_9_AXIS_POSE_KEYS.has(key)) {
      throw new Error(`Unknown pose key "${key}" in "${field}"`);
    }
    out[key] = parseHead9AxisGridPose(value, `${field}.${key}`, maxAbsDelta);
    poseCount++;
  }
  if (poseCount === 0) {
    throw new Error(`Invalid "${field}": expected at least one 3x3 pose grid`);
  }
  return out;
}
var GROUP_META_KEYS = /* @__PURE__ */ new Set(["bounds", "exclude"]);
var HEAD_9_AXIS_ROOT_KEYS = /* @__PURE__ */ new Set(["version", "parallaxScale", "groups", "parts"]);
function resolveRigHead9Axis(raw, parts, canvasWidth, canvasHeight) {
  if (raw === void 0 || raw === false || raw === null) return null;
  if (!isRecord(raw)) {
    throw new Error('Invalid "head9Axis" in rig.json: expected an object, false, or null');
  }
  for (const key of Object.keys(raw)) {
    if (!HEAD_9_AXIS_ROOT_KEYS.has(key)) {
      throw new Error(`Unknown key "${key}" in "head9Axis"`);
    }
  }
  if (raw.version !== void 0 && raw.version !== 1) {
    throw new Error(`Unsupported "head9Axis.version" in rig.json: ${String(raw.version)}`);
  }
  const parallaxScale = raw.parallaxScale === void 0 ? 1 : asNumber(raw.parallaxScale, "head9Axis.parallaxScale");
  if (parallaxScale < 0 || parallaxScale > 1) {
    throw new Error('Invalid "head9Axis.parallaxScale": expected a number in [0, 1]');
  }
  const maxAbsDelta = Math.max(canvasWidth, canvasHeight) * 2;
  const partById = new Map(parts.map((p) => [p.id, p]));
  const parsedParts = {};
  if (raw.parts !== void 0) {
    if (!isRecord(raw.parts)) {
      throw new Error('Invalid "head9Axis.parts" in rig.json: expected an object');
    }
    for (const [partId, rawGrid] of Object.entries(raw.parts)) {
      const targetPart = partById.get(partId);
      if (!targetPart) {
        throw new Error(`Unknown part "${partId}" in "head9Axis.parts"`);
      }
      if (!isHead9AxisEligiblePart(targetPart)) {
        throw new Error(
          `Invalid part "${partId}" in "head9Axis.parts": part is not bound to the head transform`
        );
      }
      if (!isRecord(rawGrid)) {
        throw new Error(`Invalid "head9Axis.parts.${partId}": expected an object`);
      }
      Object.defineProperty(parsedParts, partId, {
        value: parseHead9AxisGridSet(rawGrid, `head9Axis.parts.${partId}`, maxAbsDelta),
        enumerable: true,
        configurable: true,
        writable: true
      });
    }
  }
  const parsedGroups = {};
  if (raw.groups !== void 0) {
    if (!isRecord(raw.groups)) {
      throw new Error('Invalid "head9Axis.groups" in rig.json: expected an object');
    }
    for (const [groupKey, rawGroup] of Object.entries(raw.groups)) {
      if (!VALID_HEAD_9_AXIS_GROUP_IDS.has(groupKey)) {
        throw new Error(`Invalid group "${groupKey}" in "head9Axis.groups"`);
      }
      if (!isRecord(rawGroup)) {
        throw new Error(`Invalid "head9Axis.groups.${groupKey}": expected an object`);
      }
      let exclude;
      if (rawGroup.exclude !== void 0) {
        if (!Array.isArray(rawGroup.exclude) || rawGroup.exclude.some((id) => typeof id !== "string" || id.length === 0)) {
          throw new Error(
            `Invalid "head9Axis.groups.${groupKey}.exclude": expected an array of non-empty part IDs`
          );
        }
        for (const excludedId of rawGroup.exclude) {
          if (!partById.has(excludedId)) {
            throw new Error(
              `Unknown part "${excludedId}" in "head9Axis.groups.${groupKey}.exclude"`
            );
          }
        }
        exclude = [...rawGroup.exclude];
      }
      const excludeSet = exclude ? new Set(exclude) : null;
      let hasBindablePart = false;
      for (const p of parts) {
        if (p.group !== groupKey) continue;
        if (excludeSet?.has(p.id)) continue;
        if (!isHead9AxisEligiblePart(p)) continue;
        hasBindablePart = true;
        break;
      }
      if (!hasBindablePart) {
        throw new Error(
          `Invalid "head9Axis.groups.${groupKey}": no bindable head-attached parts found`
        );
      }
      let bounds;
      if (rawGroup.bounds !== void 0) {
        if (!isRecord(rawGroup.bounds)) {
          throw new Error(`Invalid "head9Axis.groups.${groupKey}.bounds": expected an object`);
        }
        for (const key of Object.keys(rawGroup.bounds)) {
          if (!VALID_BOUNDS_KEYS.has(key)) {
            throw new Error(`Unknown key "${key}" in "head9Axis.groups.${groupKey}.bounds"`);
          }
        }
        const bx = asNumber(rawGroup.bounds.x, `head9Axis.groups.${groupKey}.bounds.x`);
        const by = asNumber(rawGroup.bounds.y, `head9Axis.groups.${groupKey}.bounds.y`);
        const bw = asNumber(rawGroup.bounds.w, `head9Axis.groups.${groupKey}.bounds.w`);
        const bh = asNumber(rawGroup.bounds.h, `head9Axis.groups.${groupKey}.bounds.h`);
        if (bw <= 0 || bh <= 0) {
          throw new Error(`Invalid "head9Axis.groups.${groupKey}.bounds": w and h must be positive`);
        }
        bounds = { x: bx, y: by, w: bw, h: bh };
      }
      const gridSet = parseHead9AxisGridSet(
        rawGroup,
        `head9Axis.groups.${groupKey}`,
        maxAbsDelta,
        GROUP_META_KEYS
      );
      parsedGroups[groupKey] = {
        ...gridSet,
        ...bounds ? { bounds } : {},
        ...exclude && exclude.length > 0 ? { exclude } : {}
      };
    }
  }
  if (Object.keys(parsedParts).length === 0 && Object.keys(parsedGroups).length === 0) {
    throw new Error('Invalid "head9Axis" in rig.json: expected at least one part or group grid');
  }
  return {
    version: 1,
    parallaxScale,
    groups: parsedGroups,
    parts: parsedParts
  };
}
function fingerprintAxisOpacity(rule) {
  return `${rule.minOpacity.toFixed(3)},${rule.maxOpacity.toFixed(3)},${rule.fadeInStart ?? ""},${rule.fadeInEnd ?? ""},${rule.fadeOutStart ?? ""},${rule.fadeOutEnd ?? ""}`;
}
function fingerprintPartAngleOpacity(ao) {
  return `${ao.x ? `x(${fingerprintAxisOpacity(ao.x)})` : ""}${ao.y ? `y(${fingerprintAxisOpacity(ao.y)})` : ""}`;
}
function fingerprintGridSet(gridSet) {
  const tokens = [];
  for (const key of HEAD_9_AXIS_POSE_KEYS) {
    const pose = gridSet[key];
    if (!pose) continue;
    tokens.push(`${key}:${Array.from(pose.dx, (n) => n.toFixed(2)).join(",")};${Array.from(pose.dy, (n) => n.toFixed(2)).join(",")}`);
  }
  return tokens.join("/");
}
function fingerprintHead9Axis(cfg) {
  if (!cfg) return "no9axis";
  return JSON.stringify({
    v: cfg.version,
    ps: cfg.parallaxScale,
    groups: HEAD_9_AXIS_GROUP_IDS.filter((g) => cfg.groups[g]).map((g) => {
      const entry = cfg.groups[g];
      return {
        g,
        b: entry.bounds ? [entry.bounds.x, entry.bounds.y, entry.bounds.w, entry.bounds.h] : null,
        ex: entry.exclude ?? [],
        grid: fingerprintGridSet(entry)
      };
    }),
    parts: Object.keys(cfg.parts).sort().map((id) => [id, fingerprintGridSet(cfg.parts[id])])
  });
}
function deriveRigCapabilities(parts, bust = null, head9Axis = null) {
  let catEars = false;
  let tail = false;
  let headFins = false;
  let starryEyes = false;
  let hasPartHead9Axis = false;
  let hasGlowOverlay = false;
  for (const p of parts) {
    const id = p.id;
    if (id.startsWith("cat_ear")) catEars = true;
    if (isTailPartId(id)) tail = true;
    if (id.startsWith("head_fin")) headFins = true;
    if (id.endsWith("_starry")) starryEyes = true;
    if (p.angleOpacity || p.zShiftByAngleX) hasPartHead9Axis = true;
    if (p.glowOverlay) hasGlowOverlay = true;
  }
  return {
    ledGlow: catEars || hasGlowOverlay,
    tail,
    headFins,
    catEars,
    starryEyes,
    bust: bust !== null && bust.amount > 0,
    head9Axis: head9Axis !== null || hasPartHead9Axis
  };
}
var REMOTE_SAFE_PART_PATH_RE = /^[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)*\.(?:png|webp)$/i;
function isAllowedGitHubCdnOriginBase(rawUrl) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:") return false;
  return parsed.hostname === "raw.githubusercontent.com" || parsed.hostname === "cdn.jsdelivr.net" && parsed.pathname.startsWith("/gh/");
}
function rebindSameRepoFloatingUrl(parsed, cfg) {
  const targetRoot = cfg.targetRepoBaseUrl.replace(/\/+$/, "");
  if (!cfg.floatingRef || !isAllowedGitHubCdnOriginBase(targetRoot)) return null;
  const ownerLower = cfg.owner.toLowerCase();
  const repoLower = cfg.repo.toLowerCase();
  const refPrefix = `${cfg.floatingRef}/`;
  let relPath = null;
  if (parsed.hostname === "raw.githubusercontent.com") {
    const repoPrefix = `/${ownerLower}/${repoLower}/`;
    if (parsed.pathname.slice(0, repoPrefix.length).toLowerCase() === repoPrefix) {
      const rest = parsed.pathname.slice(repoPrefix.length);
      if (rest.startsWith(refPrefix)) {
        relPath = rest.slice(refPrefix.length);
      } else if (rest.startsWith(`refs/heads/${refPrefix}`)) {
        relPath = rest.slice(`refs/heads/${refPrefix}`.length);
      } else if (rest.startsWith(`refs/tags/${refPrefix}`)) {
        relPath = rest.slice(`refs/tags/${refPrefix}`.length);
      }
    }
  } else if (parsed.hostname === "cdn.jsdelivr.net") {
    const repoPrefix = `/gh/${ownerLower}/${repoLower}@`;
    if (parsed.pathname.slice(0, repoPrefix.length).toLowerCase() === repoPrefix) {
      const rest = parsed.pathname.slice(repoPrefix.length);
      if (rest.startsWith(refPrefix)) {
        relPath = rest.slice(refPrefix.length);
      }
    }
  }
  if (!relPath || relPath.startsWith("/") || relPath.includes("//")) return null;
  return `${targetRoot}/${relPath}`;
}
function resolveRemotePartSrc(rawSrc, assetBaseUrl, rebind) {
  const trimmed = rawSrc.trim();
  if (trimmed.includes("..") || trimmed.includes("\\")) {
    throw new Error(`Unsafe remote part path: "${rawSrc}"`);
  }
  if (/^https?:\/\//i.test(trimmed)) {
    let parsed;
    try {
      parsed = new URL(trimmed);
    } catch {
      throw new Error(`Invalid remote part URL: "${rawSrc}"`);
    }
    const allowedHost = parsed.hostname === "raw.githubusercontent.com" || parsed.hostname === "cdn.jsdelivr.net" && parsed.pathname.startsWith("/gh/");
    if (parsed.protocol !== "https:" || !allowedHost || !/\.(?:png|webp)$/i.test(parsed.pathname)) {
      throw new Error(`Disallowed remote part URL: "${rawSrc}"`);
    }
    if (rebind) {
      const rebound = rebindSameRepoFloatingUrl(parsed, rebind);
      if (rebound) return rebound;
    }
    return trimmed;
  }
  let rel = trimmed.replace(/^\.\//, "");
  if (rel.startsWith("/")) {
    throw new Error(`Absolute path not allowed in remote rig: "${rawSrc}"`);
  }
  const partsIdx = rel.indexOf("parts/");
  if (partsIdx > 0 && !rel.startsWith("parts/")) {
    rel = rel.slice(partsIdx);
  }
  if (!REMOTE_SAFE_PART_PATH_RE.test(rel)) {
    throw new Error(`Invalid remote part asset path: "${rawSrc}"`);
  }
  return `${assetBaseUrl.replace(/\/+$/, "")}/${rel}`;
}
function parseRigManifest(raw, packId, options) {
  if (!isRecord(raw)) {
    throw new Error("rig.json root must be an object");
  }
  const schema = raw.schema === 2 ? 2 : 1;
  const modelName = asString(raw.modelName, "modelName");
  const version = typeof raw.version === "string" && raw.version.length > 0 ? raw.version : "1.0.0";
  const canvasWidth = asNumber(raw.canvasWidth, "canvasWidth");
  const canvasHeight = asNumber(raw.canvasHeight, "canvasHeight");
  if (canvasWidth <= 0 || canvasHeight <= 0) {
    throw new Error("rig.json canvas dimensions must be positive");
  }
  if (options?.maxCanvasDim && (canvasWidth > options.maxCanvasDim || canvasHeight > options.maxCanvasDim)) {
    throw new Error(`rig.json canvas dimensions exceed limit (${options.maxCanvasDim}px)`);
  }
  const faceTurn = isRecord(raw.faceTurn) && typeof raw.faceTurn.chinHeight === "number" && raw.faceTurn.chinHeight >= 0.5 && raw.faceTurn.chinHeight <= 1.5 ? {
    chinHeight: raw.faceTurn.chinHeight,
    neckJoin: raw.faceTurn.neckJoin === void 0 ? void 0 : asPair(raw.faceTurn.neckJoin, "faceTurn.neckJoin")
  } : void 0;
  const rawHead = asPair(raw.headPivot, "headPivot");
  const headPivot = schema === 2 ? rawHead : toCanvasPixels(rawHead, canvasWidth, canvasHeight);
  const rawNeck = raw.neckPivot ? asPair(raw.neckPivot, "neckPivot") : null;
  const neckPivot = rawNeck ? schema === 2 ? rawNeck : toCanvasPixels(rawNeck, canvasWidth, canvasHeight) : [canvasWidth * 0.5, canvasHeight * 0.358];
  const rawEyeL = asPair(raw.eyeLCenter, "eyeLCenter");
  const rawEyeR = asPair(raw.eyeRCenter, "eyeRCenter");
  const rawMouth = asPair(raw.mouthCenter, "mouthCenter");
  const eyeLCenter = schema === 2 ? rawEyeL : toCanvasPixels(rawEyeL, canvasWidth, canvasHeight);
  const eyeRCenter = schema === 2 ? rawEyeR : toCanvasPixels(rawEyeR, canvasWidth, canvasHeight);
  const mouthCenter = schema === 2 ? rawMouth : toCanvasPixels(rawMouth, canvasWidth, canvasHeight);
  let expressionAxes;
  if (raw.expressionAxes !== void 0) {
    if (!isRecord(raw.expressionAxes)) throw new Error("Invalid expressionAxes in rig.json");
    const openMouth = asNumber(raw.expressionAxes.openMouth, "expressionAxes.openMouth");
    const closedMouth = asNumber(raw.expressionAxes.closedMouth, "expressionAxes.closedMouth");
    if (Math.abs(openMouth) > 90 || Math.abs(closedMouth) > 90 || eyeLCenter[0] <= eyeRCenter[0]) {
      throw new Error("Invalid expressionAxes angles or eye centers in rig.json");
    }
    expressionAxes = { openMouth, closedMouth };
  }
  if (!Array.isArray(raw.parts) || raw.parts.length === 0) {
    throw new Error("rig.json must include a non-empty parts array");
  }
  if (options?.maxParts && raw.parts.length > options.maxParts) {
    throw new Error(`rig.json parts count (${raw.parts.length}) exceeds limit (${options.maxParts})`);
  }
  const legacyLocalPivots = schema === 1 && (rawHead[0] > 1.5 || rawHead[1] > 1.5);
  const parts = raw.parts.map((entry, idx) => {
    if (!isRecord(entry)) {
      throw new Error(`Invalid part entry at index ${idx}`);
    }
    const id = asString(entry.id, `parts[${idx}].id`);
    const name = typeof entry.name === "string" && entry.name ? entry.name : id;
    const nameZh = typeof entry.nameZh === "string" && entry.nameZh ? entry.nameZh : name;
    const groupRaw = asString(entry.group, `parts[${idx}].group`);
    if (!VALID_GROUPS.has(groupRaw)) {
      throw new Error(`Invalid part group "${groupRaw}" on "${id}"`);
    }
    const zIndex = asNumber(entry.zIndex, `parts[${idx}].zIndex`);
    const rawPivot = asPair(entry.pivot, `parts[${idx}].pivot`);
    const meshCols = Math.max(1, Math.round(asNumber(entry.meshCols, `parts[${idx}].meshCols`)));
    const meshRows = Math.max(1, Math.round(asNumber(entry.meshRows, `parts[${idx}].meshRows`)));
    const rawPartSrc = asString(entry.src, `parts[${idx}].src`);
    const src = options?.assetBaseUrl ? resolveRemotePartSrc(rawPartSrc, options.assetBaseUrl, options.rebindSameRepoFloatingUrls) : rawPartSrc;
    if (!isRecord(entry.bounds)) {
      throw new Error(`Invalid bounds on part "${id}"`);
    }
    const bounds = {
      x: asNumber(entry.bounds.x, `parts[${idx}].bounds.x`),
      y: asNumber(entry.bounds.y, `parts[${idx}].bounds.y`),
      w: Math.max(1, asNumber(entry.bounds.w, `parts[${idx}].bounds.w`)),
      h: Math.max(1, asNumber(entry.bounds.h, `parts[${idx}].bounds.h`))
    };
    let pivotPx;
    if (schema === 2 || rawPivot[0] > 1.5 || rawPivot[1] > 1.5) {
      pivotPx = [rawPivot[0], rawPivot[1]];
    } else if (legacyLocalPivots) {
      pivotPx = [bounds.x + rawPivot[0] * bounds.w, bounds.y + rawPivot[1] * bounds.h];
    } else {
      pivotPx = [rawPivot[0] * canvasWidth, rawPivot[1] * canvasHeight];
    }
    const meta = {
      id,
      name,
      nameZh,
      group: groupRaw,
      zIndex,
      pivot: pivotPx,
      meshCols,
      meshRows,
      src,
      bounds,
      visible: entry.visible !== false,
      opacity: normalizeTongueManifestOpacity(id, normalizeManifestPartOpacity(id, entry.opacity))
    };
    if (typeof entry.clipBy === "string" && entry.clipBy.length > 0) {
      meta.clipBy = entry.clipBy;
    }
    if (entry.grip !== void 0) {
      const grip = entry.grip;
      if (!isRecord(grip) || !Array.isArray(grip.at) || grip.at.length !== 2) {
        throw new Error(`Invalid grip on part "${id}"`);
      }
      const part = asString(grip.part, `parts[${idx}].grip.part`);
      const at = asPair(grip.at, `parts[${idx}].grip.at`);
      if (part === id || Math.hypot(at[0] - pivotPx[0], at[1] - pivotPx[1]) < 1e-3) {
        throw new Error(`Invalid grip on part "${id}": target and anchor must be distinct from the part and pivot`);
      }
      meta.grip = { part, at };
    }
    if (entry.angleOpacity !== void 0) {
      meta.angleOpacity = parsePartAngleOpacity(entry.angleOpacity, `parts[${idx}].angleOpacity`);
    }
    if (entry.zShiftByAngleX !== void 0) {
      meta.zShiftByAngleX = parsePartZShiftByAngleX(entry.zShiftByAngleX, `parts[${idx}].zShiftByAngleX`);
    }
    if (entry.physicsScale !== void 0) {
      const physicsScale = asNumber(entry.physicsScale, `parts[${idx}].physicsScale`);
      if (physicsScale < 0 || physicsScale > 2) {
        throw new Error(`Invalid physicsScale on part "${id}": expected number in [0, 2]`);
      }
      meta.physicsScale = physicsScale;
    }
    if (entry.attach !== void 0) {
      if (typeof entry.attach !== "string" || !VALID_PART_ATTACH.has(entry.attach)) {
        throw new Error(`Invalid attach "${String(entry.attach)}" on part "${id}"`);
      }
      meta.attach = entry.attach;
    }
    if (entry.overBangs !== void 0) {
      if (typeof entry.overBangs !== "boolean") {
        throw new Error(`Invalid overBangs on part "${id}": expected boolean`);
      }
      if (entry.overBangs === false) {
        meta.overBangs = false;
      }
    }
    if (entry.glowOverlay !== void 0) {
      if (typeof entry.glowOverlay !== "boolean") {
        throw new Error(`Invalid glowOverlay on part "${id}": expected boolean`);
      }
      if (entry.glowOverlay) {
        meta.glowOverlay = true;
      }
    }
    if (entry.glowPhase !== void 0) {
      const glowPhase = asNumber(entry.glowPhase, `parts[${idx}].glowPhase`);
      meta.glowPhase = glowPhase;
    }
    return meta;
  });
  for (const source of parts) {
    const { grip } = source;
    if (!grip) continue;
    const targets = parts.filter((p) => p.id === grip.part);
    if (targets.length !== 1 || targets[0].grip) {
      throw new Error(`Invalid grip on "${source.id}": expected one unbound target "${grip.part}"`);
    }
    const [gx, gy] = grip.at;
    if (gx < 0 || gy < 0 || gx > canvasWidth || gy > canvasHeight) {
      throw new Error(`Invalid grip on "${source.id}": point outside canvas`);
    }
    for (const part of [source, targets[0]]) {
      const { x, y, w, h } = part.bounds;
      if (gx < x || gy < y || gx > x + w || gy > y + h) {
        throw new Error(`Invalid grip on "${source.id}": point outside "${part.id}" bounds`);
      }
    }
  }
  parts.sort((a, b) => a.zIndex - b.zIndex);
  const bust = resolveRigBust(
    raw.bust,
    schema,
    canvasWidth,
    canvasHeight,
    neckPivot,
    eyeLCenter,
    eyeRCenter,
    parts
  );
  const head9Axis = resolveRigHead9Axis(raw.head9Axis, parts, canvasWidth, canvasHeight);
  const hashPayload = [
    packId,
    modelName,
    version,
    `${canvasWidth}x${canvasHeight}`,
    headPivot.join(","),
    ...faceTurn ? [JSON.stringify(faceTurn)] : [],
    neckPivot.join(","),
    ...expressionAxes ? [
      eyeLCenter.join(","),
      eyeRCenter.join(","),
      mouthCenter.join(","),
      String(expressionAxes.openMouth),
      String(expressionAxes.closedMouth)
    ] : [],
    bust ? `${bust.left.join(",")}|${bust.right.join(",")}|${bust.radius.join(",")}|${bust.amount}` : "nobust",
    fingerprintHead9Axis(head9Axis),
    parts.map(
      (p) => `${p.id}:${p.group}:${p.zIndex}:${p.bounds.x},${p.bounds.y},${p.bounds.w},${p.bounds.h}:${p.pivot[0].toFixed(1)},${p.pivot[1].toFixed(1)}:${p.meshCols}x${p.meshRows}:${p.src}:${p.clipBy ?? ""}${p.grip ? `:${p.grip.part}@${p.grip.at.join(",")}` : ""}${p.angleOpacity ? `:ao(${fingerprintPartAngleOpacity(p.angleOpacity)})` : ""}${p.zShiftByAngleX ? `:zs(${p.zShiftByAngleX.neg},${p.zShiftByAngleX.pos},${p.zShiftByAngleX.threshold})` : ""}${p.physicsScale !== void 0 ? `:ps(${p.physicsScale})` : ""}${p.attach ? `:att(${p.attach})` : ""}${p.overBangs === false ? ":ob(0)" : ""}${p.glowOverlay ? ":go(1)" : ""}${p.glowPhase !== void 0 ? `:gp(${p.glowPhase})` : ""}`
    ).join("|")
  ].join("#");
  const contentHash = fnv1aHash(hashPayload);
  if (options?.cacheTagByRigHash && options.assetBaseUrl) {
    const normalizedBase = `${options.assetBaseUrl.replace(/\/+$/, "")}/`;
    const normalizedRepoBase = options.rebindSameRepoFloatingUrls?.targetRepoBaseUrl ? `${options.rebindSameRepoFloatingUrls.targetRepoBaseUrl.replace(/\/+$/, "")}/` : null;
    for (const part of parts) {
      const ownedByCurrentRepo = part.src.startsWith(normalizedBase) || normalizedRepoBase !== null && part.src.startsWith(normalizedRepoBase);
      if (ownedByCurrentRepo && !part.src.includes("?") && !part.src.includes("#")) {
        part.src = `${part.src}?v=${contentHash}`;
      }
    }
  }
  return {
    schema: 2,
    packId,
    contentHash,
    modelName,
    version,
    canvasWidth,
    canvasHeight,
    headPivot,
    faceTurn,
    neckPivot,
    eyeLCenter,
    eyeRCenter,
    mouthCenter,
    ...expressionAxes ? { expressionAxes } : {},
    parts,
    bust,
    head9Axis,
    capabilities: deriveRigCapabilities(parts, bust, head9Axis)
  };
}

// nous/api/http/static-next/vendor/langcore/src/types/live2d.ts
var DEFAULT_FACE_TRACKING_CONFIG = Object.freeze({
  mode: "cursor",
  mirror: true,
  privacyMode: true,
  smoothing: 0.35,
  headSensitivity: 1.15,
  eyeSensitivity: 1.15,
  mouthSensitivity: 1.15,
  showLandmarks: true,
  audioLipSync: false
});
var PARAM_DEFINITIONS = [
  // Head
  { id: "ParamAngleX", label: "Angle X", labelZh: "\u5DE6\u53F3\u8F6C (X)", group: "head", min: -30, max: 30, defaultValue: 0, step: 0.5, unit: "\xB0" },
  { id: "ParamAngleY", label: "Angle Y", labelZh: "\u4E0A\u4E0B\u62AC (Y)", group: "head", min: -30, max: 30, defaultValue: 0, step: 0.5, unit: "\xB0" },
  { id: "ParamAngleZ", label: "Angle Z", labelZh: "\u503E\u659C (Z)", group: "head", min: -30, max: 30, defaultValue: 0, step: 0.5, unit: "\xB0" },
  // Eyes
  { id: "ParamEyeLOpen", label: "Left Eye Open", labelZh: "\u5DE6\u773C\u5F00\u5408", group: "eyes", min: 0, max: 1.25, defaultValue: 1, step: 0.01 },
  { id: "ParamEyeROpen", label: "Right Eye Open", labelZh: "\u53F3\u773C\u5F00\u5408", group: "eyes", min: 0, max: 1.25, defaultValue: 1, step: 0.01 },
  { id: "ParamEyeLSmile", label: "Left Eye Smile", labelZh: "\u5DE6\u773C\u5FAE\u7B11", group: "eyes", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamEyeRSmile", label: "Right Eye Smile", labelZh: "\u53F3\u773C\u5FAE\u7B11", group: "eyes", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamEyeBallX", label: "Gaze X", labelZh: "\u89C6\u7EBF\u6C34\u5E73", group: "eyes", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamEyeBallY", label: "Gaze Y", labelZh: "\u89C6\u7EBF\u5782\u76F4", group: "eyes", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamEyeBallDiffX", label: "Gaze Vergence X", labelZh: "\u89C6\u7EBF\u805A\u6563 (X)", group: "eyes", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamEyeBallDiffY", label: "Gaze Offset Y", labelZh: "\u89C6\u7EBF\u9AD8\u4F4E\u5DEE (Y)", group: "eyes", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamEyeStarry", label: "Starry Eyes", labelZh: "\u661F\u661F\u773C", group: "eyes", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  // Brows
  { id: "ParamBrowLY", label: "Left Brow Y", labelZh: "\u5DE6\u7709\u9AD8\u4F4E", group: "brows", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamBrowRY", label: "Right Brow Y", labelZh: "\u53F3\u7709\u9AD8\u4F4E", group: "brows", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamBrowLAngle", label: "Left Brow Angle", labelZh: "\u5DE6\u7709\u503E\u89D2", group: "brows", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamBrowRAngle", label: "Right Brow Angle", labelZh: "\u53F3\u7709\u503E\u89D2", group: "brows", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamBrowLForm", label: "Left Brow Arch", labelZh: "\u5DE6\u7709\u5F2F\u66F2", group: "brows", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamBrowRForm", label: "Right Brow Arch", labelZh: "\u53F3\u7709\u5F2F\u66F2", group: "brows", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  // Mouth
  { id: "ParamMouthOpenY", label: "Mouth Open", labelZh: "\u5F20\u53E3\u5E45\u5EA6", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthForm", label: "Mouth Form", labelZh: "\u5634\u89D2\u5F27\u5EA6", group: "mouth", min: -1, max: 1, defaultValue: 0.25, step: 0.01 },
  { id: "ParamMouthFunnel", label: "Mouth Funnel", labelZh: "\u5706\u5507 (O)", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthPucker", label: "Mouth Pucker", labelZh: "\u561F\u5634 (U)", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthX", label: "Mouth X", labelZh: "\u5634\u89D2\u504F\u79FB", group: "mouth", min: -1, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthTongueOut", label: "Tongue Out", labelZh: "\u5410\u820C\u5E45\u5EA6", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthPress", label: "Mouth Press", labelZh: "\u62BF\u5507\u538B\u7D27", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthShrug", label: "Mouth Shrug", labelZh: "\u8038\u5507\u6487\u5634", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthUpperUp", label: "Upper Lip Up", labelZh: "\u4E0A\u5507\u6380\u5F00", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamMouthLowerDown", label: "Lower Lip Down", labelZh: "\u4E0B\u5507\u4E0B\u62C9", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamNoseSneer", label: "Nose Sneer", labelZh: "\u76B1\u9F3B", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamCheekPuff", label: "Cheek Puff", labelZh: "\u9F13\u816E", group: "mouth", min: 0, max: 1, defaultValue: 0, step: 0.01 },
  { id: "ParamCheek", label: "Cheek Blush", labelZh: "\u8138\u988A\u7EA2\u6655", group: "mouth", min: 0, max: 1, defaultValue: 0.22, step: 0.01 },
  // Body & FX
  { id: "ParamBodyAngleX", label: "Body X", labelZh: "\u8EAB\u4F53\u5DE6\u53F3\u8F6C", group: "body", min: -15, max: 15, defaultValue: 0, step: 0.5, unit: "\xB0" },
  { id: "ParamBodyAngleY", label: "Body Y", labelZh: "\u8EAB\u4F53\u524D\u540E\u4EF0", group: "body", min: -10, max: 10, defaultValue: 0, step: 0.5, unit: "\xB0" },
  { id: "ParamBodyAngleZ", label: "Body Z", labelZh: "\u8EAB\u4F53\u503E\u659C", group: "body", min: -12, max: 12, defaultValue: 0, step: 0.5, unit: "\xB0" },
  { id: "ParamBodyPosX", label: "Body Pos X", labelZh: "\u8EAB\u4F53\u5DE6\u53F3\u79FB", group: "body", min: -1, max: 1, defaultValue: 0, step: 0.02 },
  { id: "ParamBodyPosY", label: "Body Pos Y", labelZh: "\u8EAB\u4F53\u4E0A\u4E0B\u79FB", group: "body", min: -1, max: 1, defaultValue: 0, step: 0.02 },
  { id: "ParamBodyPosZ", label: "Body Lean Z", labelZh: "\u8EAB\u4F53\u524D\u540E\u63A2", group: "body", min: -1, max: 1, defaultValue: 0, step: 0.02 },
  { id: "ParamArmL", label: "Left Arm", labelZh: "\u5DE6\u81C2\u6446\u52A8", group: "body", min: -1, max: 1, defaultValue: 0, step: 0.02 },
  { id: "ParamArmR", label: "Right Arm", labelZh: "\u53F3\u81C2\u6446\u52A8", group: "body", min: -1, max: 1, defaultValue: 0, step: 0.02 },
  { id: "ParamBreath", label: "Breath", labelZh: "\u547C\u5438", group: "body", min: 0, max: 1, defaultValue: 0.5, step: 0.01 },
  { id: "ParamCatEarGlow", label: "Ear / Accent Glow", labelZh: "\u8033\u9970\u706F\u6548", group: "body", min: 0, max: 1.5, defaultValue: 0.9, step: 0.01 },
  // Physics Outputs
  { id: "ParamHairFront", label: "Bangs", labelZh: "\u524D\u5218\u6D77", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamHairSide1", label: "Side Hair Mid", labelZh: "\u4FA7\u53D1\u4E2D\u6BB5", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamHairSide2", label: "Side Hair Tip", labelZh: "\u4FA7\u53D1\u53D1\u68A2", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamHairBack1", label: "Back Hair Mid", labelZh: "\u540E\u53D1\u4E2D\u6BB5", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamHairBack2", label: "Back Hair Tip", labelZh: "\u540E\u53D1\u53D1\u5C3E", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamAhoge", label: "Ahoge", labelZh: "\u5446\u6BDB", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamCatEarBounce", label: "Ear / Fin Bounce", labelZh: "\u8033\u9970\u5F39\u6027", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamEyeJellyX", label: "Eye Jelly X", labelZh: "\u773C\u90E8\u9AD8\u5149 X", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamEyeJellyY", label: "Eye Jelly Y", labelZh: "\u773C\u90E8\u9AD8\u5149 Y", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamLashWiggle", label: "Lash Wiggle", labelZh: "\u776B\u6BDB\u5FAE\u98A4", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamSkirtSway", label: "Skirt", labelZh: "\u88D9\u6446", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamRibbonSway", label: "Ribbon", labelZh: "\u98D8\u5E26\u4E0E\u6302\u9970", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamTailSway", label: "Tail Sway", labelZh: "\u5C3E\u6446", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamBustX", label: "Bust Sway", labelZh: "\u80F8\u90E8\u5DE6\u53F3\u6447", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true },
  { id: "ParamBustY", label: "Bust Bounce", labelZh: "\u80F8\u90E8\u4E0A\u4E0B\u6447", group: "physics", min: -1.2, max: 1.2, defaultValue: 0, step: 0.01, readOnlyPhysics: true }
];
function createDefaultParams() {
  const out = {};
  for (const def of PARAM_DEFINITIONS) {
    out[def.id] = def.defaultValue;
  }
  return out;
}
var EXPRESSION_PRESETS = [
  {
    id: "default",
    name: "Neutral",
    nameZh: "\u9ED8\u8BA4",
    accent: "#2E66E5",
    description: "\u6807\u51C6 Live2D \u4E2D\u6027\u5F85\u673A\u8868\u60C5",
    params: {
      ParamEyeLOpen: 1,
      ParamEyeROpen: 1,
      ParamEyeLSmile: 0,
      ParamEyeRSmile: 0,
      ParamEyeStarry: 0,
      ParamBrowLY: 0,
      ParamBrowRY: 0,
      ParamBrowLAngle: 0,
      ParamBrowRAngle: 0,
      ParamBrowLForm: 0,
      ParamBrowRForm: 0,
      ParamMouthOpenY: 0,
      ParamMouthForm: 0.25,
      ParamMouthFunnel: 0,
      ParamMouthPucker: 0,
      ParamMouthX: 0,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0,
      ParamCheek: 0.22,
      ParamCatEarGlow: 0.9
    }
  },
  {
    id: "happy",
    name: "Happy",
    nameZh: "\u5F00\u5FC3",
    accent: "#3BA0F2",
    description: "\u5143\u6C14\u5F00\u53E3\u7B11 \xB7 \u8BBE\u5B9A\u96C6 HAPPY",
    params: {
      ParamEyeLOpen: 0.94,
      ParamEyeROpen: 0.94,
      ParamEyeLSmile: 0.72,
      ParamEyeRSmile: 0.72,
      ParamEyeStarry: 0.35,
      ParamBrowLY: 0.45,
      ParamBrowRY: 0.45,
      ParamBrowLAngle: 0.22,
      ParamBrowRAngle: 0.22,
      ParamBrowLForm: 0.35,
      ParamBrowRForm: 0.35,
      ParamMouthOpenY: 0.86,
      ParamMouthForm: 1,
      ParamMouthFunnel: 0.1,
      ParamMouthPucker: 0,
      ParamMouthX: 0,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0,
      ParamCheek: 0.85,
      ParamCatEarGlow: 1.38
    }
  },
  {
    id: "focused",
    name: "Focused",
    nameZh: "\u4E13\u6CE8",
    accent: "#1D2C59",
    description: "\u51B7\u9759\u601D\u7D22 \xB7 \u8BBE\u5B9A\u96C6 FOCUSED",
    params: {
      ParamEyeLOpen: 0.82,
      ParamEyeROpen: 0.82,
      ParamEyeLSmile: 0,
      ParamEyeRSmile: 0,
      ParamEyeStarry: 0,
      ParamBrowLY: -0.35,
      ParamBrowRY: -0.35,
      ParamBrowLAngle: -0.45,
      ParamBrowRAngle: -0.45,
      ParamBrowLForm: -0.35,
      ParamBrowRForm: -0.35,
      ParamMouthOpenY: 0,
      ParamMouthForm: -0.38,
      ParamMouthFunnel: 0,
      ParamMouthPucker: 0.18,
      ParamMouthX: 0,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0,
      ParamCheek: 0.1,
      ParamCatEarGlow: 1.05
    }
  },
  {
    id: "amused",
    name: "Amused",
    nameZh: "\u4FCF\u76AE\u7728\u773C",
    accent: "#6EF24C",
    description: "\u5355\u773C Wink + \u6B6A\u5634\u4FCF\u76AE\u7B11 \xB7 AMUSED",
    params: {
      ParamEyeLOpen: 0,
      ParamEyeROpen: 1.02,
      ParamEyeLSmile: 1,
      ParamEyeRSmile: 0.4,
      ParamEyeStarry: 0.25,
      ParamBrowLY: 0.22,
      ParamBrowRY: 0.45,
      ParamBrowLAngle: 0.32,
      ParamBrowRAngle: 0.15,
      ParamBrowLForm: 0.25,
      ParamBrowRForm: 0.35,
      ParamMouthOpenY: 0.52,
      ParamMouthForm: 0.92,
      ParamMouthFunnel: 0,
      ParamMouthPucker: 0,
      ParamMouthX: 0.45,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0,
      ParamCheek: 0.72,
      ParamCatEarGlow: 1.28
    }
  },
  {
    id: "sleepy",
    name: "Sleepy",
    nameZh: "\u56F0\u5026",
    accent: "#7E93BE",
    description: "\u8F7B\u95ED\u53CC\u773C\u5FAE\u5F20\u5634 \xB7 SLEEPY",
    params: {
      ParamEyeLOpen: 0,
      ParamEyeROpen: 0,
      ParamEyeLSmile: 0.12,
      ParamEyeRSmile: 0.12,
      ParamEyeStarry: 0,
      ParamBrowLY: -0.28,
      ParamBrowRY: -0.28,
      ParamBrowLAngle: 0.45,
      ParamBrowRAngle: 0.45,
      ParamBrowLForm: -0.15,
      ParamBrowRForm: -0.15,
      ParamMouthOpenY: 0.24,
      ParamMouthForm: -0.22,
      ParamMouthFunnel: 0.55,
      ParamMouthPucker: 0.35,
      ParamMouthX: 0,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0,
      ParamCheek: 0.52,
      ParamCatEarGlow: 0.32
    }
  },
  {
    id: "shy",
    name: "Pout / Shy",
    nameZh: "\u9F13\u816E\u5BB3\u7F9E",
    accent: "#F472B6",
    description: "\u8138\u988A\u9F13\u8D77 + \u6CDB\u7EA2\u5BB3\u7F9E\u561F\u5634",
    params: {
      ParamEyeLOpen: 0.92,
      ParamEyeROpen: 0.92,
      ParamEyeLSmile: 0.25,
      ParamEyeRSmile: 0.25,
      ParamEyeStarry: 0,
      ParamBrowLY: 0.2,
      ParamBrowRY: 0.2,
      ParamBrowLAngle: 0.55,
      ParamBrowRAngle: 0.55,
      ParamBrowLForm: 0.4,
      ParamBrowRForm: 0.4,
      ParamMouthOpenY: 0.18,
      ParamMouthForm: -0.5,
      ParamMouthFunnel: 0.4,
      ParamMouthPucker: 0.95,
      ParamMouthX: -0.25,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0.92,
      ParamCheek: 1,
      ParamCatEarGlow: 0.72
    }
  },
  {
    id: "surprised",
    name: "Starry / Wow",
    nameZh: "\u661F\u8292\u60CA\u559C",
    accent: "#5FD3F3",
    description: "\u661F\u8292\u4EAE\u773C + \u5706\u5507 O \u578B + \u8033\u9970\u9AD8\u4EAE",
    params: {
      ParamEyeLOpen: 1.22,
      ParamEyeROpen: 1.22,
      ParamEyeLSmile: 0.15,
      ParamEyeRSmile: 0.15,
      ParamEyeStarry: 1,
      ParamBrowLY: 0.9,
      ParamBrowRY: 0.9,
      ParamBrowLAngle: 0.35,
      ParamBrowRAngle: 0.35,
      ParamBrowLForm: 0.65,
      ParamBrowRForm: 0.65,
      ParamMouthOpenY: 0.82,
      ParamMouthForm: -0.25,
      ParamMouthFunnel: 0.92,
      ParamMouthPucker: 0.45,
      ParamMouthX: 0,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0,
      ParamCheek: 0.58,
      ParamCatEarGlow: 1.5
    }
  },
  {
    id: "smug",
    name: "Smug",
    nameZh: "\u5F97\u610F\u574F\u7B11",
    accent: "#A78BFA",
    description: "\u534A\u772F\u773C + \u6B6A\u5634\u81EA\u4FE1\u7B11",
    params: {
      ParamEyeLOpen: 0.72,
      ParamEyeROpen: 0.66,
      ParamEyeLSmile: 0.45,
      ParamEyeRSmile: 0.45,
      ParamEyeStarry: 0,
      ParamBrowLY: 0.32,
      ParamBrowRY: -0.22,
      ParamBrowLAngle: -0.35,
      ParamBrowRAngle: -0.15,
      ParamBrowLForm: 0.25,
      ParamBrowRForm: -0.25,
      ParamMouthOpenY: 0,
      ParamMouthForm: 0.85,
      ParamMouthFunnel: 0,
      ParamMouthPucker: 0,
      ParamMouthX: 0.72,
      ParamMouthTongueOut: 0,
      ParamMouthPress: 0,
      ParamMouthShrug: 0,
      ParamMouthUpperUp: 0,
      ParamMouthLowerDown: 0,
      ParamNoseSneer: 0,
      ParamCheekPuff: 0,
      ParamCheek: 0.32,
      ParamCatEarGlow: 1.2
    }
  }
];

// nous/api/http/static-next/vendor/langcore/src/types/petBridge.ts
function resolveCanvasPixelCoords(clientX, clientY, rect, canvasWidth, canvasHeight) {
  if (rect.width <= 0 || rect.height <= 0 || canvasWidth <= 0 || canvasHeight <= 0) {
    return null;
  }
  const relX = clientX - rect.left;
  const relY = clientY - rect.top;
  if (relX < 0 || relY < 0 || relX >= rect.width || relY >= rect.height) {
    return null;
  }
  const scaleX = canvasWidth / rect.width;
  const scaleY = canvasHeight / rect.height;
  const px = Math.min(canvasWidth - 1, Math.max(0, Math.floor(relX * scaleX)));
  const py = Math.min(canvasHeight - 1, Math.max(0, Math.floor(relY * scaleY)));
  return {
    glX: px,
    glY: canvasHeight - 1 - py
  };
}

// nous/api/http/static-next/vendor/langcore/src/engine/bezierWarp.ts
function evalCubicWarpDeltaInto(u, v, gridDx, gridDy, out) {
  const su = 1 - u;
  const su2 = su * su;
  const u2 = u * u;
  const bu0 = su2 * su;
  const bu1 = 3 * su2 * u;
  const bu2 = 3 * su * u2;
  const bu3 = u2 * u;
  const sv = 1 - v;
  const sv2 = sv * sv;
  const v2 = v * v;
  const bv0 = sv2 * sv;
  const bv1 = 3 * sv2 * v;
  const bv2 = 3 * sv * v2;
  const bv3 = v2 * v;
  out[0] = bv0 * (bu0 * gridDx[0] + bu1 * gridDx[1] + bu2 * gridDx[2] + bu3 * gridDx[3]) + bv1 * (bu0 * gridDx[4] + bu1 * gridDx[5] + bu2 * gridDx[6] + bu3 * gridDx[7]) + bv2 * (bu0 * gridDx[8] + bu1 * gridDx[9] + bu2 * gridDx[10] + bu3 * gridDx[11]) + bv3 * (bu0 * gridDx[12] + bu1 * gridDx[13] + bu2 * gridDx[14] + bu3 * gridDx[15]);
  out[1] = bv0 * (bu0 * gridDy[0] + bu1 * gridDy[1] + bu2 * gridDy[2] + bu3 * gridDy[3]) + bv1 * (bu0 * gridDy[4] + bu1 * gridDy[5] + bu2 * gridDy[6] + bu3 * gridDy[7]) + bv2 * (bu0 * gridDy[8] + bu1 * gridDy[9] + bu2 * gridDy[10] + bu3 * gridDy[11]) + bv3 * (bu0 * gridDy[12] + bu1 * gridDy[13] + bu2 * gridDy[14] + bu3 * gridDy[15]);
}
function evalBezierPath1D(u, p0, p1, p2, p3) {
  const s = 1 - u;
  const s2 = s * s;
  const t2 = u * u;
  return s2 * s * p0 + 3 * s2 * u * p1 + 3 * s * t2 * p2 + t2 * u * p3;
}
var STRAND_SUBSTEP = 1 / 480;

// nous/api/http/static-next/vendor/langcore/src/engine/hairRoots.ts
var CROWN_DEPTH_X = 0.38;
var CROWN_DEPTH_Y = 0.68;
var CROWN_PERSPECTIVE = 0.048;
function hairRootBand(bangs, back, eyeY) {
  if (!bangs || !back) return null;
  const top = Math.max(bangs.y, back.y);
  const bottom = Math.min(bangs.y + bangs.h, back.y + back.h, eyeY);
  const overlap = Math.min(bangs.x + bangs.w, back.x + back.w) - Math.max(bangs.x, back.x);
  if (overlap <= 0 || bottom <= top || !Number.isFinite(bottom - top)) return null;
  const height = bottom - top;
  return { fixedUntil: bottom + height * 0.08, freeFrom: bottom + height * 0.68 };
}
function hairRootWeight(band, y, strandV) {
  if (!band || y >= band.freeFrom || strandV >= 1) return 0;
  const release = (y - band.fixedUntil) / (band.freeFrom - band.fixedUntil);
  const t = Math.max(release, (strandV - 0.8) / 0.2);
  if (t <= 0) return 1;
  return 1 - t * t * (3 - 2 * t);
}

// nous/api/http/static-next/vendor/langcore/src/engine/gripBinding.ts
function clamp01(v) {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}
function gripAxisBreaks(breaks, count, start, length, pivot, grip) {
  const points = new Set(breaks ?? Array.from({ length: count + 1 }, (_, i) => i / count));
  points.add(clamp01((pivot - start) / length));
  points.add(clamp01((grip - start) / length));
  return [...points].sort((a, b) => a - b);
}
function locate(t, n, breaks, out, slot) {
  if (!breaks) {
    const s = t * n;
    const i2 = Math.min(n - 1, Math.max(0, Math.floor(s)));
    out[slot] = i2;
    out[slot + 1] = s - i2;
    return;
  }
  let i = 0;
  while (i < n - 1 && breaks[i + 1] < t) i++;
  const span = breaks[i + 1] - breaks[i];
  out[slot] = i;
  out[slot + 1] = span > 1e-9 ? clamp01((t - breaks[i]) / span) : 0;
}
var cell = new Float64Array(4);
function sampleGridInto(mesh, px, py, out) {
  const u = clamp01((px - mesh.x) / Math.max(1e-6, mesh.w));
  const v = clamp01((py - mesh.y) / Math.max(1e-6, mesh.h));
  locate(u, mesh.cols, mesh.uBreaks, cell, 0);
  locate(v, mesh.rows, mesh.vBreaks, cell, 2);
  const c = cell[0];
  const fu = cell[1];
  const r = cell[2];
  const fv = cell[3];
  const stride = mesh.cols + 1;
  const p = mesh.positions;
  const i00 = (r * stride + c) * 2;
  const i10 = i00 + 2;
  const i01 = i00 + stride * 2;
  const i11 = i01 + 2;
  const w11 = Math.max(0, fu + fv - 1);
  const w00 = Math.max(0, 1 - fu - fv);
  const w10 = fu - w11;
  const w01 = fv - w11;
  out[0] = p[i00] * w00 + p[i10] * w10 + p[i01] * w01 + p[i11] * w11;
  out[1] = p[i00 + 1] * w00 + p[i10 + 1] * w10 + p[i01 + 1] * w01 + p[i11 + 1] * w11;
}
function gripWeight(px, py, rootX, rootY, gripX, gripY) {
  const ax = gripX - rootX;
  const ay = gripY - rootY;
  const len2 = ax * ax + ay * ay;
  if (len2 < 1e-6) return 1;
  const t = clamp01(((px - rootX) * ax + (py - rootY) * ay) / len2);
  return t * t * (3 - 2 * t);
}
function applyGripOffsetInPlace(deformed, base, rootX, rootY, gripX, gripY, dx, dy) {
  if (Math.abs(dx) < 1e-4 && Math.abs(dy) < 1e-4) return;
  for (let i = 0; i < base.length; i += 2) {
    const w = gripWeight(base[i], base[i + 1], rootX, rootY, gripX, gripY);
    if (w <= 0) continue;
    deformed[i] += dx * w;
    deformed[i + 1] += dy * w;
  }
}

// nous/api/http/static-next/vendor/langcore/src/engine/hairKeyforms.ts
var U0 = -2.4;
var V0 = -2.4;
var STEP = 0.4;
var NU = 13;
var NV = 11;
var HALF = 7;
function sample(f, cols, x, y) {
  const fx = Math.max(0, Math.min(cols - 1.0001, x));
  const fy = Math.max(0, Math.min(NV - 1.0001, y));
  const i = Math.floor(fx), j = Math.floor(fy), a = fx - i, b = fy - j;
  const k = j * cols + i;
  return ((f[k] * (1 - a) + f[k + 1] * a) * (1 - b) + (f[k + cols] * (1 - a) + f[k + cols + 1] * a) * b) / 100;
}
function domeTurn(d, u, v) {
  const e = Math.min(1, Math.max(0, (d.equator - v) / (d.equator - d.top)));
  const a = d.width * Math.sqrt(Math.max(25e-4, 1 - e * e));
  const n = d.profile.length - 1;
  const f = (Math.max(-1, Math.min(1, u / a)) + 1) / 2 * n;
  const i = Math.min(n - 1, Math.floor(f));
  const x = d.profile[i] + (d.profile[i + 1] - d.profile[i]) * (f - i);
  const tip = Math.min(1, Math.max(0, (v - d.tipV) / (d.tipEnd - d.tipV)));
  return a * x * (1 - (1 - d.tipKeep) * tip);
}
function hairKeyformOffset(k, u, v, yaw, pitch, out, onLimb = false) {
  const t = Math.min(1, Math.abs(yaw)), sg = yaw < 0 ? -1 : 1;
  const p = Math.min(1, Math.abs(pitch)), up = pitch >= 0;
  const x = (u * sg - U0) / STEP, y = (v - V0) / STEP, xs = Math.abs(u) / STEP;
  const measured = sample(k.turn, NU, x, y);
  const level = k.dome ? domeTurn(k.dome, onLimb ? Math.sign(u * sg) * 1e3 : u * sg, v) : measured;
  const pitched = sample(up ? k.up : k.down, HALF, xs, y);
  const bothU = sample(up ? k.turnUpU : k.turnDownU, NU, x, y) - measured + level;
  const bothV = sample(up ? k.turnUpV : k.turnDownV, NU, x, y);
  out.du = sg * t * ((1 - p) * level + p * bothU);
  out.dv = (1 - t) * p * pitched + t * p * bothV;
}
var HAIR_KEYFORMS = {
  bangs: {
    turn: [
      2,
      2,
      2,
      2,
      2,
      4,
      5,
      2,
      0,
      0,
      0,
      0,
      0,
      7,
      7,
      7,
      7,
      7,
      13,
      14,
      7,
      -1,
      -1,
      -1,
      -1,
      -1,
      11,
      11,
      11,
      11,
      11,
      22,
      23,
      12,
      -2,
      -2,
      -2,
      -2,
      -2,
      18,
      18,
      18,
      18,
      37,
      56,
      64,
      44,
      17,
      -9,
      -9,
      -9,
      -9,
      33,
      33,
      33,
      33,
      59,
      76,
      82,
      61,
      29,
      -3,
      -3,
      -3,
      -3,
      41,
      41,
      41,
      41,
      67,
      82,
      83,
      62,
      29,
      -3,
      -3,
      -3,
      -3,
      46,
      46,
      46,
      46,
      64,
      76,
      75,
      56,
      26,
      -3,
      -3,
      -3,
      -3,
      49,
      49,
      49,
      49,
      59,
      66,
      62,
      46,
      23,
      -3,
      -3,
      -3,
      -3,
      55,
      55,
      55,
      55,
      55,
      55,
      55,
      36,
      18,
      18,
      18,
      18,
      18,
      55,
      55,
      55,
      55,
      55,
      55,
      55,
      36,
      18,
      18,
      18,
      18,
      18,
      55,
      55,
      55,
      55,
      55,
      55,
      55,
      36,
      18,
      18,
      18,
      18,
      18
    ],
    up: [
      -1,
      0,
      1,
      1,
      1,
      1,
      1,
      -3,
      -1,
      4,
      4,
      4,
      4,
      4,
      -4,
      -1,
      6,
      6,
      6,
      6,
      6,
      -19,
      -13,
      -2,
      12,
      12,
      12,
      12,
      -30,
      -22,
      -7,
      11,
      11,
      11,
      11,
      -31,
      -24,
      -8,
      9,
      9,
      9,
      9,
      -29,
      -24,
      -10,
      4,
      4,
      4,
      4,
      -24,
      -21,
      -13,
      -2,
      -2,
      -2,
      -2,
      -18,
      -18,
      -13,
      -13,
      -13,
      -13,
      -13,
      -18,
      -18,
      -13,
      -13,
      -13,
      -13,
      -13,
      -18,
      -18,
      -13,
      -13,
      -13,
      -13,
      -13
    ],
    down: [
      31,
      29,
      27,
      27,
      27,
      27,
      27,
      31,
      29,
      27,
      27,
      27,
      27,
      27,
      31,
      29,
      27,
      27,
      27,
      27,
      27,
      36,
      34,
      30,
      26,
      26,
      26,
      26,
      40,
      37,
      31,
      26,
      26,
      26,
      26,
      41,
      37,
      31,
      25,
      25,
      25,
      25,
      38,
      35,
      29,
      24,
      24,
      24,
      24,
      31,
      30,
      25,
      21,
      21,
      21,
      21,
      23,
      23,
      21,
      21,
      21,
      21,
      21,
      23,
      23,
      21,
      21,
      21,
      21,
      21,
      23,
      23,
      21,
      21,
      21,
      21,
      21
    ],
    turnUpU: [
      -50,
      -50,
      -50,
      -50,
      -50,
      -43,
      -38,
      -35,
      -34,
      -34,
      -34,
      -34,
      -34,
      -46,
      -46,
      -46,
      -46,
      -46,
      -34,
      -28,
      -30,
      -35,
      -35,
      -35,
      -35,
      -35,
      -41,
      -41,
      -41,
      -41,
      -41,
      -25,
      -19,
      -25,
      -35,
      -35,
      -35,
      -35,
      -35,
      -30,
      -30,
      -30,
      -30,
      -8,
      17,
      27,
      9,
      -15,
      -38,
      -38,
      -38,
      -38,
      -5,
      -5,
      -5,
      -5,
      22,
      43,
      48,
      28,
      -2,
      -31,
      -31,
      -31,
      -31,
      16,
      16,
      16,
      16,
      39,
      53,
      54,
      34,
      2,
      -28,
      -28,
      -28,
      -28,
      30,
      30,
      30,
      30,
      46,
      55,
      53,
      34,
      5,
      -23,
      -23,
      -23,
      -23,
      43,
      43,
      43,
      43,
      49,
      53,
      48,
      32,
      9,
      -17,
      -17,
      -17,
      -17,
      54,
      54,
      54,
      54,
      54,
      51,
      51,
      29,
      11,
      11,
      11,
      11,
      11,
      54,
      54,
      54,
      54,
      54,
      51,
      51,
      29,
      11,
      11,
      11,
      11,
      11,
      54,
      54,
      54,
      54,
      54,
      51,
      51,
      29,
      11,
      11,
      11,
      11,
      11
    ],
    turnUpV: [
      25,
      25,
      25,
      25,
      25,
      13,
      4,
      4,
      10,
      10,
      10,
      10,
      10,
      25,
      25,
      25,
      25,
      25,
      13,
      4,
      4,
      10,
      10,
      10,
      10,
      10,
      25,
      25,
      25,
      25,
      25,
      13,
      4,
      4,
      10,
      10,
      10,
      10,
      10,
      30,
      30,
      30,
      30,
      11,
      -6,
      -15,
      -9,
      1,
      12,
      12,
      12,
      12,
      23,
      23,
      23,
      23,
      -1,
      -20,
      -27,
      -18,
      -6,
      7,
      7,
      7,
      7,
      20,
      20,
      20,
      20,
      -5,
      -25,
      -30,
      -24,
      -13,
      -1,
      -1,
      -1,
      -1,
      15,
      15,
      15,
      15,
      -6,
      -24,
      -31,
      -28,
      -20,
      -10,
      -10,
      -10,
      -10,
      9,
      9,
      9,
      9,
      -7,
      -21,
      -28,
      -29,
      -25,
      -19,
      -19,
      -19,
      -19,
      -8,
      -8,
      -8,
      -8,
      -8,
      -18,
      -18,
      -28,
      -28,
      -28,
      -28,
      -28,
      -28,
      -8,
      -8,
      -8,
      -8,
      -8,
      -18,
      -18,
      -28,
      -28,
      -28,
      -28,
      -28,
      -28,
      -8,
      -8,
      -8,
      -8,
      -8,
      -18,
      -18,
      -28,
      -28,
      -28,
      -28,
      -28,
      -28
    ],
    turnDownU: [
      8,
      8,
      8,
      8,
      8,
      12,
      13,
      11,
      8,
      8,
      8,
      8,
      8,
      12,
      12,
      12,
      12,
      12,
      20,
      23,
      16,
      7,
      7,
      7,
      7,
      7,
      17,
      17,
      17,
      17,
      17,
      29,
      32,
      21,
      7,
      7,
      7,
      7,
      7,
      20,
      20,
      20,
      20,
      41,
      64,
      72,
      51,
      23,
      -2,
      -2,
      -2,
      -2,
      35,
      35,
      35,
      35,
      63,
      84,
      88,
      67,
      34,
      2,
      2,
      2,
      2,
      44,
      44,
      44,
      44,
      71,
      88,
      89,
      68,
      35,
      3,
      3,
      3,
      3,
      49,
      49,
      49,
      49,
      69,
      81,
      80,
      62,
      32,
      2,
      2,
      2,
      2,
      52,
      52,
      52,
      52,
      63,
      69,
      66,
      51,
      27,
      2,
      2,
      2,
      2,
      57,
      57,
      57,
      57,
      57,
      57,
      57,
      39,
      21,
      21,
      21,
      21,
      21,
      57,
      57,
      57,
      57,
      57,
      57,
      57,
      39,
      21,
      21,
      21,
      21,
      21,
      57,
      57,
      57,
      57,
      57,
      57,
      57,
      39,
      21,
      21,
      21,
      21,
      21
    ],
    turnDownV: [
      40,
      40,
      40,
      40,
      40,
      38,
      35,
      30,
      24,
      24,
      24,
      24,
      24,
      40,
      40,
      40,
      40,
      40,
      38,
      35,
      30,
      24,
      24,
      24,
      24,
      24,
      40,
      40,
      40,
      40,
      40,
      38,
      35,
      30,
      24,
      24,
      24,
      24,
      24,
      42,
      42,
      42,
      42,
      41,
      40,
      34,
      27,
      21,
      16,
      16,
      16,
      16,
      41,
      41,
      41,
      41,
      42,
      42,
      33,
      24,
      18,
      14,
      14,
      14,
      14,
      40,
      40,
      40,
      40,
      42,
      42,
      34,
      23,
      18,
      13,
      13,
      13,
      13,
      38,
      38,
      38,
      38,
      39,
      38,
      33,
      24,
      17,
      11,
      11,
      11,
      11,
      34,
      34,
      34,
      34,
      33,
      32,
      27,
      21,
      14,
      8,
      8,
      8,
      8,
      28,
      28,
      28,
      28,
      28,
      25,
      25,
      16,
      11,
      11,
      11,
      11,
      11,
      28,
      28,
      28,
      28,
      28,
      25,
      25,
      16,
      11,
      11,
      11,
      11,
      11,
      28,
      28,
      28,
      28,
      28,
      25,
      25,
      16,
      11,
      11,
      11,
      11,
      11
    ],
    dome: {
      width: 1.42,
      top: -2.15,
      equator: -0.47,
      tipV: -0.4,
      tipEnd: 0.4,
      tipKeep: 0.76,
      profile: [0.346, 0.376, 0.406, 0.436, 0.465, 0.492, 0.516, 0.536, 0.553, 0.567, 0.578, 0.587, 0.594, 0.6, 0.603, 0.605, 0.605, 0.603, 0.6, 0.596, 0.59, 0.583, 0.574, 0.563, 0.551, 0.538, 0.523, 0.506, 0.487, 0.467, 0.444, 0.419, 0.392, 0.362, 0.328, 0.292, 0.252, 0.21, 0.168, 0.125, 0.083]
    }
  },
  side: {
    turn: [
      15,
      15,
      15,
      15,
      15,
      15,
      10,
      5,
      0,
      0,
      0,
      0,
      0,
      15,
      15,
      15,
      15,
      15,
      15,
      10,
      5,
      0,
      0,
      0,
      0,
      0,
      22,
      22,
      22,
      22,
      30,
      34,
      26,
      18,
      9,
      0,
      0,
      0,
      0,
      32,
      32,
      32,
      32,
      47,
      47,
      36,
      26,
      19,
      5,
      5,
      5,
      5,
      22,
      22,
      22,
      39,
      56,
      51,
      51,
      29,
      23,
      9,
      -5,
      -5,
      -5,
      25,
      25,
      25,
      45,
      58,
      55,
      55,
      33,
      23,
      11,
      -4,
      -4,
      -4,
      27,
      27,
      27,
      46,
      62,
      59,
      59,
      36,
      26,
      10,
      -8,
      -8,
      -8,
      28,
      28,
      28,
      41,
      56,
      58,
      58,
      32,
      15,
      0,
      -14,
      -14,
      -14,
      41,
      41,
      41,
      41,
      50,
      54,
      54,
      23,
      4,
      -9,
      -9,
      -9,
      -9,
      44,
      44,
      44,
      44,
      50,
      50,
      50,
      18,
      1,
      -13,
      -13,
      -13,
      -13,
      47,
      47,
      47,
      47,
      49,
      46,
      46,
      16,
      1,
      -15,
      -15,
      -15,
      -15
    ],
    up: [
      -5,
      -4,
      -1,
      -1,
      -1,
      -1,
      -1,
      -5,
      -4,
      -1,
      -1,
      -1,
      -1,
      -1,
      -5,
      -5,
      -2,
      3,
      3,
      3,
      3,
      0,
      -1,
      -5,
      2,
      2,
      2,
      2,
      1,
      1,
      -7,
      0,
      8,
      8,
      8,
      -4,
      -4,
      -8,
      -3,
      7,
      7,
      7,
      -10,
      -10,
      -13,
      -4,
      6,
      6,
      6,
      -11,
      -11,
      -7,
      0,
      6,
      6,
      6,
      -10,
      -10,
      -2,
      1,
      1,
      1,
      1,
      -11,
      -11,
      -7,
      -2,
      -2,
      -2,
      -2,
      -13,
      -13,
      -11,
      -7,
      -7,
      -7,
      -7
    ],
    down: [
      36,
      35,
      34,
      34,
      34,
      34,
      34,
      36,
      35,
      34,
      34,
      34,
      34,
      34,
      33,
      34,
      33,
      30,
      30,
      30,
      30,
      24,
      27,
      33,
      27,
      27,
      27,
      27,
      17,
      17,
      29,
      24,
      17,
      17,
      17,
      15,
      15,
      22,
      21,
      12,
      12,
      12,
      18,
      18,
      24,
      16,
      4,
      4,
      4,
      15,
      15,
      10,
      1,
      -5,
      -5,
      -5,
      10,
      10,
      1,
      -6,
      -6,
      -6,
      -6,
      7,
      7,
      2,
      -8,
      -8,
      -8,
      -8,
      3,
      3,
      -2,
      -10,
      -10,
      -10,
      -10
    ],
    turnUpU: [
      -37,
      -37,
      -37,
      -37,
      -37,
      -37,
      -39,
      -42,
      -45,
      -45,
      -45,
      -45,
      -45,
      -37,
      -37,
      -37,
      -37,
      -37,
      -37,
      -39,
      -42,
      -45,
      -45,
      -45,
      -45,
      -45,
      -20,
      -20,
      -20,
      -20,
      -16,
      -14,
      -19,
      -26,
      -31,
      -38,
      -38,
      -38,
      -38,
      -4,
      -4,
      -4,
      -4,
      7,
      4,
      -5,
      -13,
      -18,
      -29,
      -29,
      -29,
      -29,
      -3,
      -3,
      -3,
      10,
      23,
      16,
      16,
      -4,
      -10,
      -22,
      -34,
      -34,
      -34,
      7,
      7,
      7,
      23,
      33,
      28,
      28,
      6,
      -4,
      -16,
      -29,
      -29,
      -29,
      14,
      14,
      14,
      30,
      45,
      39,
      39,
      15,
      5,
      -10,
      -27,
      -27,
      -27,
      19,
      19,
      19,
      29,
      43,
      44,
      44,
      17,
      2,
      -13,
      -27,
      -27,
      -27,
      32,
      32,
      32,
      32,
      40,
      45,
      45,
      14,
      -4,
      -16,
      -16,
      -16,
      -16,
      41,
      41,
      41,
      41,
      46,
      46,
      46,
      13,
      -3,
      -16,
      -16,
      -16,
      -16,
      50,
      50,
      50,
      50,
      52,
      48,
      48,
      16,
      1,
      -14,
      -14,
      -14,
      -14
    ],
    turnUpV: [
      26,
      26,
      26,
      26,
      26,
      14,
      8,
      3,
      0,
      0,
      0,
      0,
      0,
      26,
      26,
      26,
      26,
      26,
      14,
      8,
      3,
      0,
      0,
      0,
      0,
      0,
      35,
      35,
      35,
      35,
      18,
      6,
      4,
      2,
      -1,
      -5,
      -5,
      -5,
      -5,
      30,
      30,
      30,
      30,
      8,
      4,
      5,
      4,
      -4,
      -8,
      -8,
      -8,
      -8,
      48,
      48,
      48,
      23,
      0,
      2,
      2,
      4,
      -7,
      -13,
      -19,
      -19,
      -19,
      45,
      45,
      45,
      18,
      -5,
      -6,
      -6,
      -3,
      -10,
      -19,
      -23,
      -23,
      -23,
      41,
      41,
      41,
      15,
      -12,
      -14,
      -14,
      -12,
      -20,
      -21,
      -21,
      -21,
      -21,
      34,
      34,
      34,
      13,
      -7,
      -16,
      -16,
      -13,
      -10,
      -9,
      -13,
      -13,
      -13,
      10,
      10,
      10,
      10,
      -2,
      -13,
      -13,
      -10,
      0,
      -1,
      -1,
      -1,
      -1,
      5,
      5,
      5,
      5,
      -5,
      -12,
      -12,
      -10,
      -5,
      -2,
      -2,
      -2,
      -2,
      2,
      2,
      2,
      2,
      -4,
      -9,
      -9,
      -12,
      -10,
      -5,
      -5,
      -5,
      -5
    ],
    turnDownU: [
      22,
      22,
      22,
      22,
      22,
      25,
      21,
      16,
      9,
      9,
      9,
      9,
      9,
      22,
      22,
      22,
      22,
      22,
      25,
      21,
      16,
      9,
      9,
      9,
      9,
      9,
      27,
      27,
      27,
      27,
      39,
      47,
      38,
      29,
      18,
      6,
      6,
      6,
      6,
      36,
      36,
      36,
      36,
      57,
      62,
      51,
      38,
      27,
      10,
      10,
      10,
      10,
      21,
      21,
      21,
      44,
      68,
      67,
      67,
      40,
      30,
      14,
      -2,
      -2,
      -2,
      25,
      25,
      25,
      49,
      70,
      69,
      69,
      42,
      29,
      16,
      -1,
      -1,
      -1,
      27,
      27,
      27,
      49,
      71,
      70,
      70,
      43,
      31,
      16,
      -3,
      -3,
      -3,
      30,
      30,
      30,
      45,
      63,
      66,
      66,
      38,
      20,
      6,
      -9,
      -9,
      -9,
      46,
      46,
      46,
      46,
      56,
      61,
      61,
      30,
      10,
      -3,
      -3,
      -3,
      -3,
      52,
      52,
      52,
      52,
      58,
      58,
      58,
      25,
      8,
      -6,
      -6,
      -6,
      -6,
      56,
      56,
      56,
      56,
      58,
      55,
      55,
      24,
      9,
      -7,
      -7,
      -7,
      -7
    ],
    turnDownV: [
      38,
      38,
      38,
      38,
      38,
      40,
      39,
      37,
      35,
      35,
      35,
      35,
      35,
      38,
      38,
      38,
      38,
      38,
      40,
      39,
      37,
      35,
      35,
      35,
      35,
      35,
      34,
      34,
      34,
      34,
      40,
      42,
      38,
      32,
      28,
      26,
      26,
      26,
      26,
      32,
      32,
      32,
      32,
      42,
      37,
      30,
      24,
      24,
      19,
      19,
      19,
      19,
      20,
      20,
      20,
      31,
      41,
      30,
      30,
      14,
      16,
      13,
      8,
      8,
      8,
      16,
      16,
      16,
      30,
      36,
      27,
      27,
      11,
      9,
      5,
      -2,
      -2,
      -2,
      12,
      12,
      12,
      26,
      36,
      28,
      28,
      13,
      9,
      -4,
      -13,
      -13,
      -13,
      9,
      9,
      9,
      16,
      24,
      25,
      25,
      12,
      -1,
      -16,
      -24,
      -24,
      -24,
      12,
      12,
      12,
      12,
      17,
      20,
      20,
      9,
      -7,
      -21,
      -21,
      -21,
      -21,
      11,
      11,
      11,
      11,
      16,
      16,
      16,
      7,
      -5,
      -22,
      -22,
      -22,
      -22,
      9,
      9,
      9,
      9,
      10,
      10,
      10,
      2,
      -9,
      -24,
      -24,
      -24,
      -24
    ]
  },
  back: {
    turn: [
      -24,
      -29,
      -40,
      -40,
      -40,
      -40,
      -39,
      -39,
      -39,
      -39,
      -39,
      -30,
      -25,
      -24,
      -24,
      -24,
      -24,
      -22,
      -22,
      -24,
      -29,
      -34,
      -36,
      -36,
      -29,
      -25,
      -21,
      -18,
      -12,
      -12,
      -2,
      -7,
      -18,
      -24,
      -31,
      -36,
      -36,
      -19,
      -11,
      -22,
      -16,
      -19,
      -6,
      8,
      -12,
      -33,
      -33,
      -34,
      -39,
      -45,
      -18,
      -8,
      -22,
      -17,
      -18,
      -5,
      3,
      -27,
      -50,
      -40,
      -37,
      -42,
      -50,
      -19,
      -7,
      -20,
      -15,
      -18,
      -7,
      -4,
      -32,
      -53,
      -42,
      -40,
      -47,
      -55,
      -19,
      -4,
      -26,
      -20,
      -18,
      -8,
      -7,
      -32,
      -54,
      -46,
      -45,
      -52,
      -61,
      -17,
      0,
      -28,
      -21,
      -17,
      -7,
      -10,
      -35,
      -58,
      -52,
      -50,
      -58,
      -66,
      -40,
      -32,
      -25,
      -19,
      -14,
      -5,
      -14,
      -41,
      -63,
      -59,
      -56,
      -62,
      -70,
      -53,
      -48,
      -16,
      -13,
      -11,
      -7,
      -23,
      -51,
      -69,
      -67,
      -63,
      -65,
      -71,
      -70,
      -73,
      -5,
      -9,
      -9,
      -16,
      -37,
      -65,
      -78,
      -75,
      -72,
      -70,
      -71,
      -67,
      -65
    ],
    up: [
      27,
      28,
      30,
      30,
      30,
      30,
      30,
      24,
      24,
      26,
      27,
      27,
      27,
      27,
      26,
      23,
      21,
      23,
      23,
      23,
      23,
      36,
      30,
      17,
      20,
      24,
      24,
      24,
      45,
      37,
      19,
      19,
      23,
      23,
      23,
      46,
      39,
      21,
      20,
      24,
      24,
      24,
      46,
      40,
      25,
      23,
      26,
      26,
      26,
      47,
      42,
      31,
      29,
      30,
      30,
      30,
      49,
      45,
      38,
      34,
      34,
      34,
      34,
      52,
      49,
      42,
      38,
      36,
      35,
      35,
      56,
      54,
      46,
      40,
      37,
      35,
      34
    ],
    down: [
      16,
      16,
      17,
      17,
      17,
      17,
      17,
      14,
      16,
      18,
      20,
      20,
      20,
      20,
      10,
      16,
      20,
      20,
      20,
      20,
      20,
      15,
      17,
      21,
      19,
      17,
      17,
      17,
      17,
      14,
      18,
      17,
      15,
      15,
      15,
      13,
      9,
      14,
      14,
      11,
      11,
      11,
      7,
      3,
      8,
      10,
      7,
      7,
      7,
      1,
      -2,
      1,
      3,
      1,
      1,
      1,
      -5,
      -7,
      -6,
      -4,
      -5,
      -5,
      -5,
      -13,
      -13,
      -11,
      -10,
      -10,
      -11,
      -11,
      -23,
      -21,
      -17,
      -15,
      -14,
      -16,
      -17
    ],
    turnUpU: [
      16,
      -14,
      -74,
      -74,
      -74,
      -74,
      -73,
      -72,
      -70,
      -70,
      -70,
      -63,
      -59,
      16,
      -8,
      -57,
      -57,
      -55,
      -54,
      -55,
      -59,
      -63,
      -64,
      -64,
      -61,
      -59,
      16,
      -4,
      -42,
      -42,
      -33,
      -37,
      -47,
      -52,
      -57,
      -61,
      -61,
      -60,
      -59,
      -19,
      -24,
      -47,
      -34,
      -20,
      -39,
      -59,
      -59,
      -59,
      -62,
      -67,
      -49,
      -43,
      -35,
      -34,
      -43,
      -31,
      -23,
      -51,
      -73,
      -63,
      -59,
      -64,
      -70,
      -44,
      -35,
      -40,
      -37,
      -40,
      -30,
      -27,
      -53,
      -73,
      -63,
      -60,
      -66,
      -74,
      -37,
      -23,
      -42,
      -37,
      -37,
      -28,
      -27,
      -51,
      -72,
      -64,
      -62,
      -70,
      -77,
      -42,
      -28,
      -39,
      -34,
      -33,
      -24,
      -26,
      -51,
      -74,
      -68,
      -65,
      -73,
      -81,
      -55,
      -46,
      -34,
      -29,
      -28,
      -19,
      -28,
      -54,
      -76,
      -73,
      -69,
      -74,
      -82,
      -62,
      -56,
      -18,
      -18,
      -22,
      -18,
      -33,
      -62,
      -80,
      -78,
      -73,
      -75,
      -81,
      -84,
      -88,
      -1,
      -9,
      -17,
      -24,
      -44,
      -72,
      -85,
      -82,
      -79,
      -76,
      -77,
      -89,
      -96
    ],
    turnUpV: [
      38,
      38,
      38,
      38,
      38,
      34,
      31,
      31,
      31,
      31,
      31,
      31,
      31,
      35,
      35,
      35,
      35,
      32,
      29,
      27,
      26,
      26,
      26,
      26,
      26,
      26,
      30,
      30,
      30,
      30,
      25,
      26,
      29,
      24,
      20,
      21,
      21,
      21,
      21,
      34,
      34,
      34,
      27,
      20,
      33,
      39,
      31,
      17,
      18,
      19,
      19,
      19,
      33,
      33,
      33,
      26,
      22,
      41,
      48,
      38,
      18,
      16,
      18,
      18,
      18,
      34,
      34,
      34,
      26,
      24,
      42,
      49,
      39,
      21,
      18,
      19,
      19,
      19,
      36,
      36,
      36,
      29,
      27,
      43,
      48,
      40,
      25,
      21,
      21,
      21,
      21,
      39,
      39,
      39,
      34,
      34,
      45,
      49,
      42,
      30,
      26,
      25,
      25,
      25,
      42,
      42,
      42,
      40,
      41,
      48,
      51,
      45,
      36,
      30,
      28,
      28,
      28,
      45,
      45,
      44,
      44,
      47,
      52,
      55,
      49,
      40,
      33,
      29,
      26,
      26,
      44,
      44,
      45,
      47,
      51,
      58,
      59,
      54,
      44,
      35,
      30,
      26,
      23
    ],
    turnDownU: [
      1,
      -5,
      -17,
      -17,
      -17,
      -18,
      -16,
      -16,
      -16,
      -16,
      -16,
      -22,
      -25,
      1,
      0,
      -3,
      -3,
      -2,
      -4,
      -7,
      -10,
      -14,
      -15,
      -15,
      -22,
      -25,
      1,
      3,
      7,
      7,
      16,
      8,
      -6,
      -9,
      -13,
      -16,
      -16,
      -22,
      -25,
      -2,
      2,
      -2,
      11,
      26,
      5,
      -18,
      -17,
      -18,
      -21,
      -27,
      -19,
      -17,
      -3,
      1,
      -3,
      10,
      20,
      -10,
      -33,
      -23,
      -21,
      -27,
      -34,
      -13,
      -6,
      -6,
      -1,
      -4,
      8,
      12,
      -15,
      -37,
      -27,
      -26,
      -33,
      -42,
      -12,
      -1,
      -11,
      -6,
      -5,
      6,
      7,
      -17,
      -39,
      -32,
      -31,
      -40,
      -49,
      -10,
      5,
      -14,
      -7,
      -4,
      6,
      4,
      -21,
      -44,
      -39,
      -38,
      -47,
      -56,
      -30,
      -21,
      -13,
      -6,
      -2,
      7,
      -1,
      -28,
      -51,
      -48,
      -45,
      -52,
      -61,
      -46,
      -44,
      -6,
      -3,
      1,
      5,
      -11,
      -40,
      -58,
      -57,
      -54,
      -57,
      -64,
      -56,
      -56,
      1,
      -1,
      1,
      -7,
      -27,
      -55,
      -68,
      -67,
      -65,
      -64,
      -66,
      -52,
      -46
    ],
    turnDownV: [
      18,
      18,
      18,
      18,
      18,
      17,
      17,
      16,
      16,
      16,
      16,
      16,
      16,
      21,
      21,
      21,
      21,
      20,
      19,
      17,
      17,
      17,
      16,
      16,
      16,
      16,
      21,
      21,
      21,
      21,
      23,
      20,
      14,
      16,
      18,
      16,
      16,
      16,
      16,
      16,
      16,
      16,
      19,
      23,
      20,
      18,
      17,
      19,
      15,
      13,
      13,
      13,
      15,
      15,
      15,
      18,
      22,
      18,
      19,
      14,
      16,
      14,
      11,
      11,
      11,
      15,
      15,
      15,
      19,
      20,
      14,
      16,
      10,
      12,
      11,
      8,
      8,
      8,
      14,
      14,
      14,
      17,
      16,
      10,
      11,
      5,
      7,
      7,
      4,
      4,
      4,
      11,
      11,
      11,
      13,
      10,
      5,
      6,
      1,
      1,
      1,
      -1,
      -1,
      -1,
      7,
      7,
      7,
      8,
      4,
      1,
      1,
      -3,
      -5,
      -4,
      -6,
      -6,
      -6,
      1,
      1,
      2,
      2,
      -1,
      -4,
      -6,
      -8,
      -9,
      -9,
      -11,
      -14,
      -14,
      -1,
      -2,
      -2,
      -3,
      -7,
      -13,
      -16,
      -16,
      -13,
      -13,
      -15,
      -18,
      -21
    ]
  },
  headwear: {
    turn: [
      -11,
      -11,
      -11,
      -11,
      -11,
      -11,
      -15,
      -21,
      -21,
      -21,
      -21,
      -21,
      -21,
      -2,
      -2,
      -2,
      -2,
      -2,
      -5,
      -10,
      -19,
      -27,
      -37,
      -37,
      -37,
      -37,
      -2,
      -2,
      -2,
      2,
      4,
      5,
      -2,
      -12,
      -24,
      -38,
      -52,
      -52,
      -52,
      0,
      0,
      0,
      6,
      14,
      13,
      13,
      -6,
      -20,
      -39,
      -55,
      -55,
      -55,
      2,
      2,
      2,
      10,
      16,
      16,
      16,
      -21,
      -21,
      -40,
      -58,
      -58,
      -58,
      6,
      6,
      6,
      11,
      11,
      11,
      -24,
      -24,
      -24,
      -42,
      -60,
      -60,
      -60,
      12,
      12,
      12,
      12,
      12,
      12,
      12,
      -44,
      -44,
      -44,
      -44,
      -44,
      -44,
      12,
      12,
      12,
      12,
      12,
      12,
      12,
      -44,
      -44,
      -44,
      -44,
      -44,
      -44,
      12,
      12,
      12,
      12,
      12,
      12,
      12,
      -44,
      -44,
      -44,
      -44,
      -44,
      -44,
      12,
      12,
      12,
      12,
      12,
      12,
      12,
      -44,
      -44,
      -44,
      -44,
      -44,
      -44,
      12,
      12,
      12,
      12,
      12,
      12,
      12,
      -44,
      -44,
      -44,
      -44,
      -44,
      -44
    ],
    up: [
      22,
      23,
      23,
      23,
      23,
      23,
      23,
      18,
      21,
      25,
      30,
      30,
      30,
      30,
      15,
      17,
      22,
      28,
      33,
      33,
      33,
      14,
      14,
      19,
      26,
      31,
      31,
      31,
      17,
      17,
      17,
      23,
      29,
      29,
      29,
      17,
      17,
      17,
      21,
      26,
      26,
      26,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      19
    ],
    down: [
      7,
      7,
      7,
      7,
      7,
      7,
      7,
      12,
      12,
      10,
      7,
      7,
      7,
      7,
      19,
      18,
      12,
      6,
      0,
      0,
      0,
      21,
      21,
      16,
      6,
      -4,
      -4,
      -4,
      15,
      15,
      15,
      4,
      -9,
      -9,
      -9,
      9,
      9,
      9,
      -1,
      -13,
      -13,
      -13,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6,
      -6
    ],
    turnUpU: [
      -78,
      -78,
      -78,
      -78,
      -78,
      -78,
      -83,
      -89,
      -89,
      -89,
      -89,
      -89,
      -89,
      -59,
      -59,
      -59,
      -59,
      -60,
      -63,
      -69,
      -77,
      -83,
      -91,
      -91,
      -91,
      -91,
      -50,
      -50,
      -50,
      -47,
      -44,
      -45,
      -52,
      -62,
      -72,
      -84,
      -97,
      -97,
      -97,
      -40,
      -40,
      -40,
      -34,
      -26,
      -28,
      -28,
      -47,
      -60,
      -77,
      -92,
      -92,
      -92,
      -29,
      -29,
      -29,
      -20,
      -15,
      -15,
      -15,
      -52,
      -52,
      -70,
      -87,
      -87,
      -87,
      -17,
      -17,
      -17,
      -11,
      -11,
      -11,
      -46,
      -46,
      -46,
      -64,
      -81,
      -81,
      -81,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -57,
      -57,
      -57,
      -57,
      -57,
      -57,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -57,
      -57,
      -57,
      -57,
      -57,
      -57,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -57,
      -57,
      -57,
      -57,
      -57,
      -57,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -57,
      -57,
      -57,
      -57,
      -57,
      -57,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -2,
      -57,
      -57,
      -57,
      -57,
      -57,
      -57
    ],
    turnUpV: [
      39,
      39,
      39,
      39,
      39,
      39,
      35,
      34,
      34,
      34,
      34,
      34,
      34,
      49,
      49,
      49,
      49,
      40,
      33,
      28,
      29,
      33,
      37,
      37,
      37,
      37,
      55,
      55,
      55,
      45,
      34,
      25,
      22,
      24,
      29,
      33,
      38,
      38,
      38,
      51,
      51,
      51,
      40,
      27,
      20,
      20,
      19,
      23,
      29,
      34,
      34,
      34,
      46,
      46,
      46,
      35,
      25,
      25,
      25,
      19,
      19,
      24,
      29,
      29,
      29,
      42,
      42,
      42,
      32,
      32,
      32,
      17,
      17,
      17,
      20,
      24,
      24,
      24,
      29,
      29,
      29,
      29,
      29,
      29,
      29,
      16,
      16,
      16,
      16,
      16,
      16,
      29,
      29,
      29,
      29,
      29,
      29,
      29,
      16,
      16,
      16,
      16,
      16,
      16,
      29,
      29,
      29,
      29,
      29,
      29,
      29,
      16,
      16,
      16,
      16,
      16,
      16,
      29,
      29,
      29,
      29,
      29,
      29,
      29,
      16,
      16,
      16,
      16,
      16,
      16,
      29,
      29,
      29,
      29,
      29,
      29,
      29,
      16,
      16,
      16,
      16,
      16,
      16
    ],
    turnDownU: [
      0,
      0,
      0,
      0,
      0,
      0,
      -3,
      -10,
      -10,
      -10,
      -10,
      -10,
      -10,
      6,
      6,
      6,
      6,
      8,
      5,
      0,
      -10,
      -18,
      -28,
      -28,
      -28,
      -28,
      4,
      4,
      4,
      9,
      13,
      13,
      6,
      -4,
      -17,
      -30,
      -44,
      -44,
      -44,
      5,
      5,
      5,
      12,
      21,
      20,
      20,
      0,
      -14,
      -32,
      -49,
      -49,
      -49,
      7,
      7,
      7,
      16,
      23,
      23,
      23,
      -16,
      -16,
      -35,
      -52,
      -52,
      -52,
      10,
      10,
      10,
      17,
      17,
      17,
      -20,
      -20,
      -20,
      -38,
      -56,
      -56,
      -56,
      16,
      16,
      16,
      16,
      16,
      16,
      16,
      -41,
      -41,
      -41,
      -41,
      -41,
      -41,
      16,
      16,
      16,
      16,
      16,
      16,
      16,
      -41,
      -41,
      -41,
      -41,
      -41,
      -41,
      16,
      16,
      16,
      16,
      16,
      16,
      16,
      -41,
      -41,
      -41,
      -41,
      -41,
      -41,
      16,
      16,
      16,
      16,
      16,
      16,
      16,
      -41,
      -41,
      -41,
      -41,
      -41,
      -41,
      16,
      16,
      16,
      16,
      16,
      16,
      16,
      -41,
      -41,
      -41,
      -41,
      -41,
      -41
    ],
    turnDownV: [
      19,
      19,
      19,
      19,
      19,
      19,
      14,
      9,
      9,
      9,
      9,
      9,
      9,
      31,
      31,
      31,
      31,
      28,
      24,
      19,
      14,
      6,
      -3,
      -3,
      -3,
      -3,
      32,
      32,
      32,
      32,
      31,
      30,
      26,
      18,
      7,
      -5,
      -18,
      -18,
      -18,
      29,
      29,
      29,
      32,
      35,
      33,
      33,
      20,
      8,
      -7,
      -24,
      -24,
      -24,
      25,
      25,
      25,
      30,
      33,
      33,
      33,
      6,
      6,
      -11,
      -30,
      -30,
      -30,
      21,
      21,
      21,
      24,
      24,
      24,
      0,
      0,
      0,
      -16,
      -35,
      -35,
      -35,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      -23,
      -23,
      -23,
      -23,
      -23,
      -23,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      -23,
      -23,
      -23,
      -23,
      -23,
      -23,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      -23,
      -23,
      -23,
      -23,
      -23,
      -23,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      -23,
      -23,
      -23,
      -23,
      -23,
      -23,
      19,
      19,
      19,
      19,
      19,
      19,
      19,
      -23,
      -23,
      -23,
      -23,
      -23,
      -23
    ]
  }
};

// nous/api/http/static-next/vendor/langcore/src/engine/expressionFrame.ts
function axis(radians) {
  return { cos: Math.cos(radians), sin: Math.sin(radians) };
}
function clamp012(v) {
  return Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : 0;
}
function expressionFrame(rig) {
  const { eyeLCenter: left, eyeRCenter: right, expressionAxes: angles } = rig;
  if (!angles) return null;
  return {
    face: axis(Math.atan2(left[1] - right[1], left[0] - right[0])),
    closed: axis(angles.closedMouth * Math.PI / 180),
    open: axis(angles.openMouth * Math.PI / 180),
    mouth: rig.mouthCenter,
    left,
    right
  };
}
function scaleExpressionPoint(out, source, face, center, x, y, scaleX, scaleY, offsetX, offsetY) {
  const dx = x - center[0];
  const dy = y - center[1];
  const u = (dx * source.cos + dy * source.sin) * scaleX + offsetX;
  const v = (dy * source.cos - dx * source.sin) * scaleY + offsetY;
  out[0] = center[0] + u * face.cos - v * face.sin;
  out[1] = center[1] + u * face.sin + v * face.cos;
}
function isExpressionMouthRole(role) {
  return role === PartRole.MOUTH_CAVITY || role === PartRole.MOUTH_TEETH || role === PartRole.MOUTH_TONGUE || role === PartRole.MOUTH_TONGUE_OUT || role === PartRole.MOUTH_CLOSED || role === PartRole.MOUTH_POUT;
}
function isExpressionLidRole(role, lashBends) {
  return role === PartRole.EYE_SCLERA || role === PartRole.EYE_CREASE || !lashBends && (role === PartRole.EYE_LASHES_LOWER || role === PartRole.EYE_LASHES_UPPER);
}
function deformExpressionMouthPoint(out, frame, role, x, y, u, v, boundsHeight, mouthOpen, mouthForm, mouthFunnel, mouthPucker, mouthX, mouthPress, mouthScaleX, mouthScaleY, mouthShiftX, tongueOut, isFallbackTongue) {
  if (role === PartRole.MOUTH_TONGUE_OUT) {
    const t = clamp012(tongueOut);
    const vClamped = clamp012(v);
    const width2 = Math.max(0.55, mouthScaleX * 0.96) * (0.76 + t * 0.24);
    const height2 = 0.32 + t * 0.72;
    const offsetX2 = mouthShiftX * 0.96 + mouthX * 4.5 * t * vClamped * vClamped;
    const offsetY2 = t * 3 * vClamped - mouthX * (u - 0.5) * 2.4;
    scaleExpressionPoint(out, frame.open, frame.face, frame.mouth, x, y, width2, height2, offsetX2, offsetY2);
    return;
  }
  const closed = role === PartRole.MOUTH_CLOSED;
  const pout = role === PartRole.MOUTH_POUT;
  const press = clamp012(mouthPress);
  const source = closed ? frame.closed : pout ? frame.face : frame.open;
  let width = closed ? Math.max(0.45, 0.92 + mouthForm * 0.22 - mouthPucker * 0.36 - press * 0.14) : pout ? Math.max(0.42, 0.72 + mouthFunnel * 0.4 - mouthPucker * 0.2 - press * 0.14) : Math.max(0.42, mouthScaleX);
  const height = closed ? 1 - press * 0.42 : pout ? (0.52 + mouthOpen * 0.68 + mouthFunnel * 0.16) * (1 - press * 0.3) : mouthScaleY;
  const lift = pout ? 0 : mouthForm * evalBezierPath1D(u, 1, 0, 0, 1) * (closed ? 3.2 * (1 - press * 0.35) : 2.3);
  const tongue = role === PartRole.MOUTH_TONGUE ? 1.3 * mouthOpen * mouthOpen : 0;
  let offsetX = mouthShiftX;
  let offsetY = tongue - lift - mouthX * (u - 0.5) * 4.8;
  if (isFallbackTongue) {
    const t = clamp012(tongueOut);
    if (t > 0) {
      const vClamped = clamp012(v);
      const vPow = Math.pow(vClamped, 1.35);
      width *= 1 - t * (0.14 + 0.16 * vPow);
      offsetX += mouthX * 4.5 * t * vPow;
      offsetY += t * boundsHeight * 0.12 * (1 - vClamped) + t * (boundsHeight * 0.52 + 8) * vPow;
    }
  }
  scaleExpressionPoint(out, source, frame.face, frame.mouth, x, y, width, height, offsetX, offsetY);
}
function deformExpressionLidPoint(out, frame, role, isLeftPart, x, y, u, open, smile, axParallax, eyeBlinkScale, lashWiggle) {
  const center = isLeftPart ? frame.left : frame.right;
  const height = 0.05 + Math.max(0.04, open) * 0.95;
  const width = 1 - Math.max(0, isLeftPart ? -axParallax : axParallax) * 0.1;
  const drop = (1 - height) * 3 * eyeBlinkScale;
  const wing = role === PartRole.EYE_LASHES_UPPER ? lashWiggle * (isLeftPart ? u : 1 - u) : 0;
  scaleExpressionPoint(out, frame.face, frame.face, center, x, y, width, height, 0, drop + wing - smile * 1.6);
}

// nous/api/http/static-next/vendor/langcore/src/engine/eyeGazeConfig.ts
var DEFAULT_EYE_GAZE_LEGACY = {
  irisX: 9.5,
  irisUpY: 6.5,
  irisDownY: 6.5,
  pupilX: 9.5,
  pupilUpY: 6.5,
  pupilDownY: 6.5,
  highlightMainX: 10,
  highlightMainY: 6.8,
  highlightSubX: 9,
  highlightSubY: 6
};
var DEFAULT_EYE_GAZE_LAYERED = {
  irisX: 4.4,
  irisUpY: 2.4,
  irisDownY: 3.2,
  pupilX: 10.4,
  pupilUpY: 6.6,
  pupilDownY: 5.4,
  highlightMainX: 9.2,
  highlightMainY: 5.8,
  highlightSubX: 5,
  highlightSubY: 3.2
};
var LEGACY_STARRY_GAZE_X = 9.6;
var LEGACY_STARRY_GAZE_Y = 6.5;
function resolveEyeGazeConfig(customEyeGaze, hasIndependentPupil) {
  if (customEyeGaze) return customEyeGaze;
  return hasIndependentPupil ? DEFAULT_EYE_GAZE_LAYERED : DEFAULT_EYE_GAZE_LEGACY;
}
function resolveStarryEyeGazeX(customEyeGaze, hasIndependentPupil) {
  if (!customEyeGaze && !hasIndependentPupil) return LEGACY_STARRY_GAZE_X;
  return resolveEyeGazeConfig(customEyeGaze, hasIndependentPupil).highlightMainX;
}
function resolveStarryEyeGazeY(customEyeGaze, hasIndependentPupil) {
  if (!customEyeGaze && !hasIndependentPupil) return LEGACY_STARRY_GAZE_Y;
  return resolveEyeGazeConfig(customEyeGaze, hasIndependentPupil).highlightMainY;
}
function resolveSideEyeGaze(base, diff, isLeftPart) {
  const safeBase = Number.isFinite(base) ? base : 0;
  const safeDiff = Number.isFinite(diff) ? diff : 0;
  const raw = isLeftPart ? safeBase + safeDiff : safeBase - safeDiff;
  const clamped = raw < -1 ? -1 : raw > 1 ? 1 : raw;
  return clamped === 0 ? 0 : clamped;
}

// nous/api/http/static-next/vendor/langcore/src/engine/body6Dof.ts
function clampUnit(v) {
  if (!Number.isFinite(v)) return 0;
  if (v > 1) return 1;
  if (v < -1) return -1;
  return v === 0 ? 0 : v;
}
function createBody6DofFrame() {
  return {
    active: false,
    posX: 0,
    posY: 0,
    posZ: 0,
    canvasW: 1,
    canvasH: 1,
    pivotX: 0.5,
    pivotY: 0.88,
    focusY: 0.4,
    upperSpan: 1
  };
}
function prepareBody6DofFrame(out, posX, posY, posZ, canvasW, canvasH, bodyPivotX, bodyPivotY, neckBaseY, upperSpan) {
  const px = clampUnit(posX);
  const py = clampUnit(posY);
  const pz = clampUnit(posZ);
  out.posX = px;
  out.posY = py;
  out.posZ = pz;
  out.active = Math.abs(px) > 1e-5 || Math.abs(py) > 1e-5 || Math.abs(pz) > 1e-5;
  const safeW = Number.isFinite(canvasW) && canvasW > 1 ? canvasW : 1;
  const safeH = Number.isFinite(canvasH) && canvasH > 1 ? canvasH : 1;
  const safeUpper = Number.isFinite(upperSpan) && upperSpan > 1 ? upperSpan : 1;
  out.canvasW = safeW;
  out.canvasH = safeH;
  out.pivotX = Number.isFinite(bodyPivotX) ? bodyPivotX : safeW * 0.5;
  out.pivotY = Number.isFinite(bodyPivotY) ? bodyPivotY : safeH * 0.88;
  out.upperSpan = safeUpper;
  const safeNeckY = Number.isFinite(neckBaseY) ? neckBaseY : out.pivotY - safeUpper * 0.85;
  out.focusY = safeNeckY + safeUpper * 0.12;
}
function projectBody6DofPoint(frame, x, y, out, weight = 1) {
  const w = Number.isFinite(weight) ? weight <= 0 ? 0 : weight >= 1 ? 1 : weight : 0;
  if (!frame.active || w === 0) {
    out[0] = x;
    out[1] = y;
    return 1;
  }
  const px = frame.posX * w;
  const py = frame.posY * w;
  const pz = frame.posZ * w;
  const tRaw = (frame.pivotY - y) / (frame.upperSpan * 1.15);
  const t = tRaw <= 0 ? 0 : tRaw >= 1 ? 1 : tRaw;
  const s = t * t * (3 - 2 * t);
  const scaleX = 1 + pz * (0.055 + 0.085 * s);
  const scaleY = 1 + pz * (0.055 + 0.075 * s);
  const dx = px * frame.canvasW * (0.032 + 0.058 * s);
  const vertRef = Math.min(frame.canvasH, frame.upperSpan * 2.2);
  const dyPos = (py >= 0 ? -py * 0.042 : -py * 0.068) * vertRef * (0.45 + 0.55 * s);
  const dyLean = pz * 0.022 * vertRef * s;
  out[0] = frame.pivotX + (x - frame.pivotX) * scaleX + dx;
  out[1] = frame.focusY + (y - frame.focusY) * scaleY + dyPos + dyLean;
  return (scaleX + scaleY) * 0.5;
}

// nous/api/http/static-next/vendor/langcore/src/engine/vbridgerMouth.ts
function clamp013(v) {
  if (!Number.isFinite(v) || v <= 0) return 0;
  return v >= 1 ? 1 : v;
}
function computeMouthPressOpacityScale(mouthPress) {
  const press = clamp013(mouthPress);
  return 1 - press * 0.35;
}
function computeMouthTeethOpacityFactor(mouthPucker, mouthFunnel, mouthPress, mouthUpperUp) {
  const pucker = clamp013(mouthPucker);
  const funnel = clamp013(mouthFunnel);
  const legacy = Math.max(0.18, 1 - pucker * 0.65 - funnel * 0.35);
  const press = clamp013(mouthPress);
  const upperUp = clamp013(mouthUpperUp);
  if (press === 0 && upperUp === 0) return legacy;
  const revealed = Math.min(1, legacy + upperUp * 0.45);
  return Math.max(0.08, revealed * (1 - press * 0.55));
}
function computeFineMouthScaleY(mouthOpen, mouthFunnel, mouthPucker, mouthPress, mouthUpperUp, mouthLowerDown) {
  const open = clamp013(mouthOpen);
  const funnel = clamp013(mouthFunnel);
  const pucker = clamp013(mouthPucker);
  const baseScaleY = 0.24 + open * 0.92 + funnel * 0.24 - pucker * 0.16;
  const press = clamp013(mouthPress);
  const upperUp = clamp013(mouthUpperUp);
  const lowerDown = clamp013(mouthLowerDown);
  if (press === 0 && upperUp === 0 && lowerDown === 0) return baseScaleY;
  return (baseScaleY + upperUp * 0.12 + lowerDown * 0.16) * (1 - press * 0.28);
}
function computeFineMouthCavityDeltaY(u, v, mouthShrug, mouthUpperUp, mouthLowerDown) {
  if (!Number.isFinite(u) || !Number.isFinite(v)) return 0;
  const shrug = clamp013(mouthShrug);
  const upperUp = clamp013(mouthUpperUp);
  const lowerDown = clamp013(mouthLowerDown);
  if (shrug === 0 && upperUp === 0 && lowerDown === 0) {
    return 0;
  }
  const centerDome = evalBezierPath1D(u, 0.15, 1, 1, 0.15);
  return -upperUp * 4.6 * centerDome * (1 - v) + lowerDown * 5 * centerDome * v - shrug * 3.2 * (0.4 + 0.6 * centerDome);
}
function computeNoseSneerLocalInPlace(x, y, boxCx, boxCy, noseSneer, out) {
  const sneer = clamp013(noseSneer);
  if (sneer <= 0) {
    out[0] = x;
    out[1] = y;
    return;
  }
  const stretchX = 1 + sneer * 0.1;
  const squishY = 1 - sneer * 0.18;
  out[0] = boxCx + (x - boxCx) * stretchX;
  out[1] = boxCy + (y - boxCy) * squishY - sneer * 3.2;
}
function computeNoseSneerTipLiftY(noseSneer) {
  const sneer = clamp013(noseSneer);
  return sneer <= 0 ? 0 : -sneer * 3.2;
}

// nous/api/http/static-next/vendor/langcore/src/engine/webglRenderer.ts
var PARAM_KEYS = PARAM_DEFINITIONS.map((d) => d.id);
var PARAM_DEFAULTS = new Float32Array(PARAM_DEFINITIONS.map((d) => d.defaultValue));
var TURN_RAD = 0.66;
var TURN_ROWS = [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.94, 0.97, 0.99, 1];
var TURN_NEAR = [
  [0.172, 0.173, 0.176, 0.166, 0.134, 0.109, 0.101, 0.097, 0.094, 0.092, 0.088, 0.097, 0.111, 0.128, 0.133],
  // AngleX 15, AngleY -30
  [0.268, 0.33, 0.34, 0.331, 0.286, 0.228, 0.205, 0.198, 0.189, 0.188, 0.179, 0.199, 0.232, 0.257, 0.275],
  // AngleX 30, AngleY -30
  [0.117, 0.143, 0.151, 0.149, 0.13, 0.108, 0.09, 0.081, 0.083, 0.087, 0.09, 0.105, 0.113, 0.13, 0.136],
  // AngleX 15, AngleY -15
  [0.182, 0.276, 0.298, 0.294, 0.268, 0.219, 0.181, 0.163, 0.169, 0.177, 0.181, 0.206, 0.23, 0.263, 0.282],
  // AngleX 30, AngleY -15
  [0.055, 0.114, 0.13, 0.131, 0.124, 0.107, 0.082, 0.063, 0.072, 0.08, 0.092, 0.104, 0.119, 0.131, 0.145],
  // AngleX 15, AngleY 0
  [0.111, 0.228, 0.26, 0.262, 0.251, 0.214, 0.163, 0.127, 0.143, 0.158, 0.179, 0.205, 0.231, 0.265, 0.282],
  // AngleX 30, AngleY 0
  [0.013, 0.065, 0.082, 0.087, 0.087, 0.073, 0.058, 0.046, 0.053, 0.06, 0.069, 0.078, 0.099, 0.126, 0.139],
  // AngleX 15, AngleY 15
  [9e-3, 0.124, 0.163, 0.175, 0.175, 0.153, 0.121, 0.095, 0.099, 0.109, 0.119, 0.133, 0.175, 0.233, 0.273],
  // AngleX 30, AngleY 15
  [-0.056, 0.016, 0.038, 0.048, 0.049, 0.042, 0.034, 0.034, 0.038, 0.043, 0.046, 0.048, 0.081, 0.125, 0.14],
  // AngleX 15, AngleY 30
  [-0.108, 0.03, 0.07, 0.096, 0.102, 0.096, 0.076, 0.068, 0.064, 0.067, 0.07, 0.057, 0.073, 0.163, 0.226]
  // AngleX 30, AngleY 30
];
var TURN_FAR = [
  [0.13, 0.056, 0.025, 0.012, 7e-3, 0.012, 0.017, 0.041, 0.062, 0.072, 0.081, 0.091, 0.108, 0.121, 0.127],
  // AngleX 15, AngleY -30
  [0.216, 0.115, 0.08, 0.065, 0.062, 0.067, 0.071, 0.114, 0.148, 0.159, 0.177, 0.196, 0.225, 0.249, 0.264],
  // AngleX 30, AngleY -30
  [0.054, 0.034, 0.011, 2e-3, 2e-3, 5e-3, 0.01, 0.033, 0.056, 0.063, 0.072, 0.084, 0.107, 0.121, 0.13],
  // AngleX 15, AngleY -15
  [0.126, 0.08, 0.056, 0.049, 0.05, 0.057, 0.06, 0.097, 0.136, 0.143, 0.163, 0.185, 0.22, 0.248, 0.266],
  // AngleX 30, AngleY -15
  [0.037, 6e-3, -5e-3, -6e-3, -4e-3, 2e-3, 7e-3, 0.023, 0.05, 0.056, 0.061, 0.081, 0.104, 0.121, 0.129],
  // AngleX 15, AngleY 0
  [0.081, 0.033, 0.028, 0.032, 0.037, 0.048, 0.051, 0.08, 0.125, 0.131, 0.139, 0.173, 0.213, 0.251, 0.266],
  // AngleX 30, AngleY 0
  [-0.022, -0.042, -0.048, -0.048, -0.039, -0.034, -0.021, 4e-3, 0.034, 0.039, 0.041, 0.063, 0.096, 0.117, 0.129],
  // AngleX 15, AngleY 15
  [-0.029, -0.061, -0.059, -0.049, -0.032, -0.022, -5e-3, 0.049, 0.093, 0.097, 0.11, 0.15, 0.208, 0.249, 0.267],
  // AngleX 30, AngleY 15
  [-0.038, -0.079, -0.086, -0.083, -0.067, -0.063, -0.046, -0.017, 0.015, 0.024, 0.03, 0.048, 0.078, 0.113, 0.132],
  // AngleX 15, AngleY 30
  [-0.088, -0.141, -0.133, -0.116, -0.09, -0.077, -0.046, 0.02, 0.06, 0.067, 0.087, 0.13, 0.192, 0.248, 0.272]
  // AngleX 30, AngleY 30
];
function sampleRows(t, f) {
  f = Math.max(0, Math.min(1, f));
  let i = 0;
  while (i < TURN_ROWS.length - 2 && TURN_ROWS[i + 1] < f) i++;
  const g0 = TURN_ROWS[i], g1 = TURN_ROWS[i + 1];
  return t[i] + (t[i + 1] - t[i]) * (f - g0) / (g1 - g0);
}
function turnShift(t, yaw, pitch, f) {
  const a = Math.min(1, Math.abs(yaw));
  const pt = (Math.max(-1, Math.min(1, pitch)) + 1) * 2;
  const pi = Math.min(3, Math.floor(pt)), pf = pt - pi;
  const at = (row) => {
    const half = sampleRows(t[row * 2], f);
    return a <= 0.5 ? half * a * 2 : half + (sampleRows(t[row * 2 + 1], f) - half) * (a * 2 - 1);
  };
  return at(pi) + (at(pi + 1) - at(pi)) * pf;
}
var EYE_SWAY = [1.11, 1.02, 0.955, 0.79, 0.63];
var NOSE_SWAY = [1.13, 1.05, 0.99, 0.88, 0.79];
var MOUTH_SWAY = [1.08, 1.04, 0.99, 0.93, 0.875];
var TILT_UP = 0.154;
var TILT_DOWN = 0.906;
var BODY_ROLL_SWING = 0.54;
var BODY_ROLL_SINK = 41e-4;
var BODY_BOW_SINK = 0.43;
var BODY_BACK_RISE = 0.1;
var BODY_PITCH_NECK = 0.04;
var BODY_UPPER = 0.8;
var EYE_OPEN_UP = -0.016;
var EYE_OPEN_DOWN = 0.111;
var EYE_FAR_UP = 0.064;
var EYE_FAR_DOWN = 0.075;
var EYE_NEAR_DOWN = 0.032;
var TURN_SQUEEZE = 0.717;
var CAT_EAR_SEAT = 0.5;
function hairKindOf(role) {
  switch (role) {
    case PartRole.HAIR_BANGS:
    case PartRole.CAT_EAR:
      return "bangs";
    case PartRole.HAIR_SIDE:
      return "side";
    case PartRole.BACK_HAIR_WARP:
    case PartRole.HAIR_BACK_STRAND:
      return "back";
    case PartRole.AHOGE:
    case PartRole.HEAD_FIN:
    case PartRole.MAID_HEADDRESS:
    case PartRole.PROP_HEAD:
      return "headwear";
    default:
      return null;
  }
}
function readAlpha(img) {
  try {
    const w = img.naturalWidth, h = img.naturalHeight;
    if (!w || !h || typeof document === "undefined") return null;
    const cv = document.createElement("canvas");
    cv.width = w;
    cv.height = h;
    const ctx = cv.getContext("2d", { willReadFrequently: true });
    if (!ctx) return null;
    ctx.drawImage(img, 0, 0);
    const d = ctx.getImageData(0, 0, w, h).data;
    const a = new Uint8Array(w * h);
    for (let i = 0; i < a.length; i++) a[i] = d[i * 4 + 3];
    return { w, h, data: a };
  } catch {
    return null;
  }
}
function outlineDistances(alpha, bounds, verts) {
  const { w, h, data } = alpha;
  const sx = bounds.w / w, sy = bounds.h / h;
  const at = (i, j) => data[Math.max(0, Math.min(h - 1, j)) * w + Math.max(0, Math.min(w - 1, i))];
  const pts = [];
  const push = (fi, fj, i, j) => {
    let gx = (at(i + 1, j) - at(i - 1, j)) / sx;
    let gy = (at(i, j + 1) - at(i, j - 1)) / sy;
    const g = Math.hypot(gx, gy);
    if (g < 1e-6) return;
    gx /= g;
    gy /= g;
    pts.push(bounds.x + (fi + 0.5) * sx, bounds.y + (fj + 0.5) * sy, gx, gy);
  };
  for (let j = 0; j < h; j++) {
    for (let i = 0; i < w; i++) {
      const a = data[j * w + i] - 127.5;
      if (i + 1 < w) {
        const b = data[j * w + i + 1] - 127.5;
        if (a < 0 !== b < 0) push(i + a / (a - b), j, a > b ? i : i + 1, j);
      }
      if (j + 1 < h) {
        const b = data[(j + 1) * w + i] - 127.5;
        if (a < 0 !== b < 0) push(i, j + a / (a - b), i, a > b ? j : j + 1);
      }
    }
  }
  const out = new Float32Array(verts.length / 2 * 3);
  for (let v = 0, o = 0; v < verts.length; v += 2, o += 3) {
    const x = verts[v], y = verts[v + 1];
    let best = Infinity, k = -1;
    for (let q = 0; q < pts.length; q += 4) {
      const dd = (x - pts[q]) ** 2 + (y - pts[q + 1]) ** 2;
      if (dd < best) {
        best = dd;
        k = q;
      }
    }
    if (k < 0) {
      out[o] = 1e9;
      continue;
    }
    out[o] = (x - pts[k]) * pts[k + 2] + (y - pts[k + 1]) * pts[k + 3];
    out[o + 1] = pts[k + 2];
    out[o + 2] = pts[k + 3];
  }
  return out;
}
function measureMouthLines(parts, partMap) {
  const cavity = partMap.get("mouth_cavity");
  for (const part of parts) {
    const ref = part.role === PartRole.MOUTH_POUT ? part : part.role === PartRole.MOUTH_CAVITY ? cavity : void 0;
    part.lineDist = ref?.alpha ? outlineDistances(ref.alpha, ref.meta.bounds, part.basePositions) : null;
  }
}
function sampleTable(t, f) {
  const x = Math.max(0, Math.min(1, f)) * (t.length - 1);
  const i = Math.min(t.length - 2, Math.floor(x));
  return t[i] + (t[i + 1] - t[i]) * (x - i);
}
var SkullSurface = class {
  chin = 1;
  mouth = 0.6;
  eyeAngle = 0;
  active = false;
  x = 0;
  y = 0;
  cx = 0;
  cy = 0;
  c = 1;
  s = 0;
  size = 1;
  sinX = 0;
  cosX = 1;
  sinY = 0;
  cosY = 1;
  yaw = 0;
  pitch = 0;
  du = 0;
  dv = 0;
  profile = null;
  /** Sideways shift of the face toward the turn, in span units. */
  pivotU = 0;
  /** Sideways shift the neck gives the whole head, in span units. */
  neckU = 0;
  /** Vertical shift the neck gives the whole head when it pitches, in span units. */
  neckV = 0;
  hair = { du: 0, dv: 0 };
  /** Where a rigid part takes its offset, in span units; NaN to offset each point. */
  anchorU = NaN;
  anchorV = NaN;
  /** Moves a rigid part as one piece with the hair at a canvas point, raised by lift spans. */
  anchorAt(x, y, lift) {
    this.anchorU = ((x - this.cx) * this.c + (y - this.cy) * this.s) / this.size;
    this.anchorV = (-(x - this.cx) * this.s + (y - this.cy) * this.c) / this.size - lift;
  }
  clearAnchor() {
    this.anchorU = this.anchorV = NaN;
  }
  /** Traces the front-view face outline row by row in the eye-line frame. */
  buildProfile(a, b) {
    if (!this.active) return null;
    const corners = [[b.x, b.y], [b.x + b.w, b.y], [b.x, b.y + b.h], [b.x + b.w, b.y + b.h]];
    let uMin = Infinity, uMax = -Infinity, vMin = Infinity, vMax = -Infinity;
    for (const [x, y] of corners) {
      const u = ((x - this.cx) * this.c + (y - this.cy) * this.s) / this.size;
      const v = (-(x - this.cx) * this.s + (y - this.cy) * this.c) / this.size;
      uMin = Math.min(uMin, u);
      uMax = Math.max(uMax, u);
      vMin = Math.min(vMin, v);
      vMax = Math.max(vMax, v);
    }
    const step = 0.02, du = 8e-3;
    const n = Math.ceil((vMax - vMin) / step) + 1;
    const L = new Float32Array(n).fill(NaN), R = new Float32Array(n).fill(NaN);
    for (let i = 0; i < n; i++) {
      const v = vMin + i * step;
      for (let u = uMin; u <= uMax; u += du) {
        const x = this.cx + (u * this.c - v * this.s) * this.size;
        const y = this.cy + (u * this.s + v * this.c) * this.size;
        const px = Math.floor((x - b.x) / b.w * a.w), py = Math.floor((y - b.y) / b.h * a.h);
        if (px < 0 || py < 0 || px >= a.w || py >= a.h || a.data[py * a.w + px] < 128) continue;
        if (Number.isNaN(L[i])) L[i] = u;
        R[i] = u;
      }
    }
    let first = -1, last = -1;
    for (let i = 0; i < n; i++) if (!Number.isNaN(L[i])) {
      if (first < 0) first = i;
      last = i;
    }
    if (first < 0 || last - first < 10) return null;
    const m = last - first + 1;
    const pl = new Float32Array(m), pr = new Float32Array(m);
    let width = 0, left = Infinity, right = -Infinity;
    for (let i = 0; i < m; i++) {
      const k = first + i;
      pl[i] = Number.isNaN(L[k]) ? pl[i - 1] : L[k];
      pr[i] = Number.isNaN(R[k]) ? pr[i - 1] : R[k];
      width = Math.max(width, pr[i] - pl[i]);
      left = Math.min(left, pl[i]);
      right = Math.max(right, pr[i]);
    }
    const v0 = vMin + first * step;
    return { v0, step, L: pl, R: pr, top: v0, bot: v0 + (m - 1) * step, width, left, right };
  }
  /** Front-view outline edges at height v. */
  edgesAt(v) {
    const p = this.profile;
    const t = Math.max(0, Math.min(p.L.length - 1, (v - p.v0) / p.step));
    const i = Math.min(p.L.length - 2, Math.floor(t)), f = t - i;
    return [p.L[i] + (p.L[i + 1] - p.L[i]) * f, p.R[i] + (p.R[i + 1] - p.R[i]) * f];
  }
  prepare(m, span, yaw, pitch) {
    this.active = span > 0;
    if (!this.active) return;
    const [a, b] = m.eyeLCenter, [d, e] = m.eyeRCenter;
    this.cx = (a + d) / 2;
    this.cy = (b + e) / 2;
    this.size = span;
    const angle = Math.atan2(b - e, a - d);
    this.c = Math.cos(angle);
    this.s = Math.sin(angle);
    this.chin = m.faceTurn?.chinHeight ?? 1;
    this.mouth = Math.max(0.35, ((m.mouthCenter[1] - this.cy) * this.c - (m.mouthCenter[0] - this.cx) * this.s) / span);
    this.eyeAngle = angle;
    this.yaw = yaw;
    this.pitch = pitch;
    const lift = pitch * 0.295;
    const turn = Math.min(1, Math.abs(yaw));
    this.sinX = Math.sin(TURN_RAD) * Math.sign(yaw) * turn;
    this.cosX = 1 - (1 - TURN_SQUEEZE) * turn;
    this.sinY = Math.sin(lift);
    this.cosY = Math.cos(lift);
  }
  smooth(t) {
    t = Math.max(0, Math.min(1, t));
    return t * t * (3 - 2 * t);
  }
  strandWeight(x, y) {
    return this.smooth(((-(x - this.cx) * this.s + (y - this.cy) * this.c) / this.size + 0.55) / 1.4);
  }
  project(x, y, role, feature) {
    if (!this.yaw && !this.pitch) {
      this.x = x;
      this.y = y;
      return;
    }
    const u = ((x - this.cx) * this.c + (y - this.cy) * this.s) / this.size;
    const v = (-(x - this.cx) * this.s + (y - this.cy) * this.c) / this.size;
    this.offset(u, v, role, feature);
    let du = this.du;
    const dv = this.dv;
    const p = this.profile;
    const faceRole = role === PartRole.FACE_BASE || role === PartRole.FACE_EXTRA || role === PartRole.BLUSH;
    if (p && this.yaw && (faceRole || role === PartRole.EAR)) {
      const [l0, r0] = this.edgesAt(v);
      const f = (v - p.top) / (p.bot - p.top);
      const yaw = this.yaw, w = p.width * Math.sign(yaw);
      const near = turnShift(TURN_NEAR, yaw, this.pitch, f);
      const far = turnShift(TURN_FAR, yaw, this.pitch, f);
      this.offsetLevel(l0, v, role);
      let targetL = this.du + w * (yaw > 0 ? near : far) - this.pivotU;
      this.offsetLevel(r0, v, role);
      let targetR = this.du + w * (yaw > 0 ? far : near) - this.pivotU;
      const w0 = r0 - l0;
      const fold = 0.35 * w0 - (w0 + targetR - targetL);
      if (fold > 0) {
        targetL -= fold / 2;
        targetR += fold / 2;
      }
      this.offset(l0, v, role, false);
      const cL = targetL - this.du;
      this.offset(r0, v, role, false);
      const cR = targetR - this.du;
      const t = (u - l0) / Math.max(1e-3, w0);
      let corr = cL * (1 - this.smooth(t / 0.65)) + cR * this.smooth((t - 0.35) / 0.65);
      const narrow = 1 - this.smooth((w0 / p.width - 0.25) / 0.45);
      if (narrow > 0) {
        const tu = (u - (l0 + r0) / 2) / Math.max(w0, 0.12 * p.width) + 0.5;
        corr += (cL + (cR - cL) * this.smooth(tu) - corr) * narrow;
      }
      if (!faceRole) {
        const outside = Math.max(l0 - u, u - r0, 0);
        corr *= (1 - this.smooth(outside / 0.6)) * (1 - this.smooth((v - p.bot) / 0.5));
      }
      du += corr;
    }
    this.x = x + (du * this.c - dv * this.s) * this.size;
    this.y = y + (du * this.s + dv * this.c) * this.size;
  }
  /** offset() for the same pitch with the head facing forward. */
  offsetLevel(u, v, role) {
    const { sinX, cosX, yaw } = this;
    this.sinX = 0;
    this.cosX = 1;
    this.yaw = 0;
    this.offset(u, v, role, false);
    this.sinX = sinX;
    this.cosX = cosX;
    this.yaw = yaw;
  }
  offset(u, v, role, feature) {
    const kind = hairKindOf(role);
    if (kind) {
      const anchored = !Number.isNaN(this.anchorU);
      if (anchored) {
        u = this.anchorU;
        v = this.anchorV;
      }
      hairKeyformOffset(HAIR_KEYFORMS[kind], u, v, this.yaw, this.pitch, this.hair, anchored);
      this.du = this.hair.du - this.neckU;
      this.dv = this.hair.dv - this.neckV;
      return;
    }
    const cap = 1 - this.smooth((v + 1) / 0.85);
    const side = Math.min(1.24, Math.abs(u));
    const rim = this.smooth((side - 0.56) / 0.53);
    const jaw = this.smooth((v - 0.18) / 0.83);
    const shell = 0.32 - 0.12 * side * side;
    const temple = 0.28 + 0.06 * jaw;
    const cheek = temple + (1 - rim) * (0.43 - 0.28 * jaw);
    let z = temple;
    let curvature = 0;
    if (feature || role === PartRole.BLUSH) {
      const lipsZ = role >= PartRole.MOUTH_CLOSED && role <= PartRole.MOUTH_GENERIC || role === PartRole.MOUTH_TONGUE_OUT;
      z = 0.83 - 0.42 * side * side - 0.12 * jaw + (role === PartRole.NOSE ? 0.12 : lipsZ ? 0.07 : 0);
      curvature = 1;
    } else if (role === PartRole.FACE_BASE || role === PartRole.FACE_EXTRA) {
      z = cheek;
      curvature = 0.6;
    } else if (role === PartRole.EAR) {
      z = cheek;
    } else {
      z = 0.39;
    }
    z += (shell - z) * cap;
    const h = v + 0.34;
    const dz = z * this.cosY + h * this.sinY * 0.24;
    const flatten = feature || role === PartRole.BLUSH ? 1 : 0.42 + 0.58 * curvature * (1 - rim) * (1 - cap);
    let du = u * (this.cosX - 1) * flatten + dz * this.sinX + this.pivotU;
    const tilt = -this.sinX * (TILT_UP * Math.max(0, this.sinY) + TILT_DOWN * Math.max(0, -this.sinY));
    let dv = h * (this.cosY - 1) * 0.65 - z * this.sinY + tilt * u * 0.74;
    const up = Math.max(0, this.pitch), down = Math.max(0, -this.pitch);
    const depth = this.chin;
    const lower = this.smooth((v / depth - 0.25) / 0.73);
    const turn = this.yaw;
    const cross = tilt * u;
    const a = Math.min(1, Math.abs(turn));
    const chinLift = depth * up * a * (1.6 - 0.6 * a) * lower;
    if (feature || role === PartRole.BLUSH) {
      const nose = role === PartRole.NOSE;
      const lips = role >= PartRole.MOUTH_CLOSED && role <= PartRole.MOUTH_GENERIC || role === PartRole.MOUTH_TONGUE_OUT;
      if (feature) {
        const sway = sampleTable(nose ? NOSE_SWAY : lips ? MOUTH_SWAY : EYE_SWAY, (this.pitch + 1) / 2);
        du += dz * this.sinX * (sway - 1);
      }
      const center = lips ? this.mouth : nose ? this.mouth * 0.5 : 0;
      const eye = role >= PartRole.EYE_SCLERA && role <= PartRole.EYE_GENERIC;
      const farEye = this.smooth((u * Math.sign(this.yaw) + 0.2) / 0.4);
      const turned = Math.min(1, Math.abs(this.yaw));
      const eyeOpen = EYE_OPEN_UP * up + EYE_OPEN_DOWN * down + turned * (farEye * (EYE_FAR_UP * up - EYE_FAR_DOWN * down) + (1 - farEye) * EYE_NEAR_DOWN * down);
      const foreshorten = (v - center) * (eye ? eyeOpen : 0.11 * up * up + 0.095 * down * down);
      const arc = Math.min(1, side * side);
      const rise = nose ? 0.16 : lips ? 0.145 : 0.125;
      const fall = nose ? 0.23 : lips ? 0.2 : 0.225;
      dv = depth * ((fall - 0.066 * arc) * down - (rise - 0.095 * arc) * up) - foreshorten + cross - 0.07 * chinLift;
      if (role >= PartRole.EYE_IRIS && role <= PartRole.EYE_STARRY) {
        dv += depth * (0.022 * down - 0.012 * up);
      }
      du += turn * (nose ? 0.058 : lips ? 0.04 : 0.01);
      du -= u * (0.035 * up * up + 0.018 * down * down);
    } else if (role === PartRole.FACE_BASE || role === PartRole.FACE_EXTRA || role === PartRole.EAR) {
      const cheekBand = this.smooth((v / depth + 0.26) / 0.7);
      const contour = this.smooth((v / depth - 0.55) / 0.45);
      const faceWeight = (1 - cap) * (1 - this.smooth((side - 1.06) / 0.34)) * (1 - this.smooth((v / depth - 0.96) / 0.42));
      const jawY = depth * (down * (0.17 - 0.115 * lower) - up * (0.2 - 0.235 * lower)) * (1 - 0.8 * rim) + (this.sinY > 0 ? cross * (1 - lower) : cross * (1 - 0.6 * lower)) - 0.09 * chinLift;
      dv += faceWeight * (jawY - dv);
      const eyeBand = this.smooth((v / depth + 0.45) / 0.45) * (1 - this.smooth((v / depth - 0.3) / 0.4));
      const underJaw = this.smooth((v / depth - 0.2) / 0.45);
      du += faceWeight * (u * (0.085 * up * eyeBand + 0.145 * up * underJaw + 0.06 * up * contour - 0.035 * down * cheekBand) + turn * (0.14 * contour - 0.038 * rim));
      const far = this.smooth((u * Math.sign(turn) - 0.45) / 0.5);
      const under = this.smooth((v / depth - 0.05) / 0.3) * (1 - this.smooth((v / depth - 0.62) / 0.3));
      du -= faceWeight * turn * far * (0.075 * under - 0.03 * (1 - this.smooth((v / depth + 0.1) / 0.3)));
    }
    if (role === PartRole.FACE_BASE || role === PartRole.FACE_EXTRA) {
      const under = this.smooth((-0.95 - v) / 0.65);
      if (under > 0) {
        hairKeyformOffset(HAIR_KEYFORMS.bangs, u, v, this.yaw, this.pitch, this.hair);
        du += (this.hair.du - this.neckU - du) * under;
        dv += (this.hair.dv - this.neckV - dv) * under;
      }
    }
    this.du = du;
    this.dv = dv;
  }
};
var DEFAULT_RENDER_CONFIG = {
  bangsShadow: { alpha: 0.2, offsetY: 11 }
};
function getLoadedPartBaseZ(part) {
  return part.meta.zIndex;
}
function getLoadedPartZShift(part) {
  return part.meta.zShiftByAngleX;
}
function getLoadedPartBaseOrder(part) {
  return part.baseOrderIndex;
}
var MAX_RIG_CACHE = 2;
function smoothstep013(edge0, edge1, x) {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0 || 1e-6)));
  return t * t * (3 - 2 * t);
}
var VERT_SRC = `#version 300 es
precision highp float;
layout(location = 0) in vec2 a_pos;
layout(location = 1) in vec2 a_uv;

uniform vec2 u_canvasSize;
uniform vec2 u_viewportSize;
uniform float u_zoom;
uniform vec2 u_pan;
uniform vec2 u_offsetPx;

out vec2 v_uv;
out vec2 v_pos;

void main() {
  v_uv = a_uv;
  v_pos = a_pos;
  float modelAspect = u_canvasSize.x / u_canvasSize.y;
  float viewAspect = u_viewportSize.x / u_viewportSize.y;

  float scaleX = 1.0;
  float scaleY = 1.0;
  if (viewAspect > modelAspect) {
    scaleX = modelAspect / viewAspect;
  } else {
    scaleY = viewAspect / modelAspect;
  }

  vec2 norm = ((a_pos + u_offsetPx) / u_canvasSize) * 2.0 - 1.0;
  norm.y = -norm.y;

  vec2 fitted = vec2(norm.x * scaleX, norm.y * scaleY) * u_zoom + u_pan;
  gl_Position = vec4(fitted, 0.0, 1.0);
}
`;
var FRAG_SRC = `#version 300 es
precision highp float;
in vec2 v_uv;
in vec2 v_pos;

uniform sampler2D u_tex;
uniform float u_opacity;
uniform float u_alphaCutoff;
uniform float u_ledGlow;
uniform float u_cheekBlush;
uniform float u_sparkleBoost;
uniform vec2 u_headAngles;
uniform vec3 u_faceAxis;
uniform vec2 u_faceOrigin;
uniform vec3 u_nose;     // projected nose tip (rig px), interocular span (rig px)
uniform vec2 u_noseAxis; // cos/sin of the eye line after head roll
uniform vec2 u_faceEdge[24]; // front face outline (left, right) per row, span units
uniform vec3 u_faceRows;     // top, bottom row, 1 when the outline is known
uniform int u_mode; // 0 = normal, 1 = wireframe, 2 = stencil-mask, 3 = cast-shadow, 4 = clip mask, 5 = tongue-out fallback
uniform sampler2D u_clipMask; // screen-sized coverage of the clipping part
uniform int u_useClip;

out vec4 outColor;

void main() {
  if (u_mode == 1) {
    outColor = vec4(0.32, 0.78, 1.0, 0.44);
    return;
  }
  if (u_mode == 5) {
    // Procedural rounded anime tongue fallback for rigs without a dedicated mouth_tongue_out layer
    float dx = (v_uv.x - 0.5) * 2.0;
    float halfW = mix(0.72, 0.60, smoothstep(0.18, 0.64, v_uv.y));
    float tipY = 0.54;
    float tipR = 0.40;
    float shapeDist = v_uv.y <= tipY
      ? abs(dx) / halfW
      : length(vec2(dx / halfW, (v_uv.y - tipY) / tipR));
    float aa = max(fwidth(shapeDist), 0.03);
    float fillMask = 1.0 - smoothstep(1.0 - aa, 1.0 + aa, shapeDist);
    float topFade = smoothstep(0.18, 0.42, v_uv.y);
    float a = fillMask * topFade * u_opacity;
    if (a <= 0.002) discard;

    // Sample safe interior probes at explicit LOD 0 (spec-safe after non-uniform discard)
    vec4 s0 = textureLod(u_tex, vec2(0.5, 0.50), 0.0);
    vec4 s1 = textureLod(u_tex, vec2(0.5, 0.40), 0.0);
    vec4 s2 = textureLod(u_tex, vec2(0.5, 0.62), 0.0);
    vec4 s3 = textureLod(u_tex, vec2(0.5, 0.72), 0.0);
    vec3 rgbSum = vec3(0.0);
    float wSum = 0.0;
    if (s0.a > 0.2) { rgbSum += clamp(s0.rgb / s0.a, 0.0, 1.0) * s0.a; wSum += s0.a; }
    if (s1.a > 0.2) { rgbSum += clamp(s1.rgb / s1.a, 0.0, 1.0) * s1.a; wSum += s1.a; }
    if (s2.a > 0.2) { rgbSum += clamp(s2.rgb / s2.a, 0.0, 1.0) * s2.a; wSum += s2.a; }
    if (s3.a > 0.2) { rgbSum += clamp(s3.rgb / s3.a, 0.0, 1.0) * s3.a; wSum += s3.a; }
    vec3 baseRgb = wSum > 0.01 ? (rgbSum / wSum) : vec3(0.95, 0.58, 0.58);

    float upperShadow = (1.0 - smoothstep(0.20, 0.50, v_uv.y)) * 0.20;
    float groove = (1.0 - smoothstep(0.0, 0.14, abs(dx)))
      * smoothstep(0.26, 0.42, v_uv.y)
      * (1.0 - smoothstep(0.64, 0.80, v_uv.y)) * 0.10;
    vec2 sheenPos = vec2(dx * 1.4, (v_uv.y - 0.68) * 3.4);
    float sheen = exp(-dot(sheenPos, sheenPos)) * 0.12;
    vec3 col = baseRgb * (1.0 - upperShadow - groove) + vec3(1.0, 0.92, 0.94) * sheen;
    float rim = smoothstep(0.76, 0.96, shapeDist) * smoothstep(0.28, 0.44, v_uv.y);
    vec3 rimCol = baseRgb * vec3(0.54, 0.36, 0.40);
    col = clamp(mix(col, rimCol, rim * 0.72), 0.0, 1.0);

    outColor = vec4(col * a, a);
    return;
  }

  vec4 c = texture(u_tex, v_uv);
  if (u_mode == 2) {
    if (c.a < u_alphaCutoff) discard;
    outColor = vec4(1.0);
    return;
  }
  if (u_mode == 4) {
    // Clip mask for the screen-sized clip texture: the same alpha threshold as the stencil
    // mask, spread over one screen pixel so the clipped part ends on an anti-aliased edge.
    float m = clamp((c.a - u_alphaCutoff) / max(fwidth(c.a), 1e-4) + 0.5, 0.0, 1.0);
    outColor = vec4(m);
    return;
  }

  if (c.a <= 0.002) discard;

  // Dynamic anime bangs cast shadow (soft cool-violet skin tint)
  if (u_mode == 3) {
    float sa = c.a * u_opacity;
    vec3 shadowCol = vec3(0.24, 0.19, 0.42);
    outColor = vec4(shadowCol * sa, sa);
    return;
  }

  if (u_ledGlow > 0.001 || u_sparkleBoost > 0.001 || u_cheekBlush > 0.001) {
    vec3 rgb = clamp(c.rgb / c.a, 0.0, 1.0);

    // Optional emissive ear/headgear cyan / magenta / neon-lime LED glow
    if (u_ledGlow > 0.001) {
      float cyanMask = smoothstep(0.32, 0.85, rgb.b) * smoothstep(0.24, 0.78, rgb.g);
      float magentaMask = smoothstep(0.42, 0.90, rgb.r) * smoothstep(0.42, 0.90, rgb.b) * (1.0 - smoothstep(0.35, 0.82, rgb.g));
      float limeMask = smoothstep(0.42, 0.85, rgb.g) * (1.0 - smoothstep(0.35, 0.75, rgb.r * 0.5)) * (1.0 - smoothstep(0.45, 0.85, rgb.b));
      rgb += vec3(0.08, 0.36, 0.54) * cyanMask * u_ledGlow * 0.85;
      rgb += vec3(0.50, 0.12, 0.48) * magentaMask * u_ledGlow * 0.85;
      rgb += vec3(0.20, 0.46, 0.09) * limeMask * u_ledGlow * 0.7;
      rgb = min(rgb, vec3(1.0));
    }

    // Glossy eye jelly, iris glow & starry highlight specular boost
    if (u_sparkleBoost > 0.001) {
      rgb = min(vec3(1.0), rgb * (1.0 + u_sparkleBoost * 0.32));
    }

    // Dynamic rosy cheek blush on earless face_base
    if (u_cheekBlush > 0.001) {
      vec2 leftCheek = vec2(0.23, 0.69);
      vec2 rightCheek = vec2(0.77, 0.69);
      float dL = length((v_uv - leftCheek) * vec2(1.0, 1.55));
      float dR = length((v_uv - rightCheek) * vec2(1.0, 1.55));
      float blush = (smoothstep(0.24, 0.02, dL) + smoothstep(0.24, 0.02, dR)) * u_cheekBlush * 0.38;
      rgb = mix(rgb, vec3(1.0, 0.44, 0.54), clamp(blush, 0.0, 0.48));
    }

    c.rgb = rgb * c.a;
  }

  if (u_headAngles.x != 0.0 || u_headAngles.y != 0.0) {
    // Face-local coordinates follow the painted eye line rather than screen space.
    vec2 r = v_uv * u_faceAxis.xy + u_faceOrigin;
    float ct = cos(u_faceAxis.z), st = sin(u_faceAxis.z);
    vec2 f = vec2(ct*r.x+st*r.y, -st*r.x+ct*r.y);
    float up = max(0.0,u_headAngles.y);
    float down = max(0.0,-u_headAngles.y);
    float side = smoothstep(0.33,1.04,abs(f.x));
    float shade = down*(0.038*smoothstep(0.10,0.74,f.y)+0.045*side);
    c.rgb *= vec3(1.0)-vec3(0.62,1.0,0.88)*shade;
    if (u_faceRows.z > 0.0 && u_headAngles.x != 0.0) {
      // Near side of a turned head: a pale side plane.
      float h = clamp((f.y-u_faceRows.x)/(u_faceRows.y-u_faceRows.x), 0.0, 1.0);
      float t = h*23.0;
      int i0 = int(floor(t));
      int i1 = min(i0+1, 23);
      vec2 e = mix(u_faceEdge[i0], u_faceEdge[i1], t-float(i0));
      float s = (f.x-e.x)/max(1e-3, e.y-e.x);
      float sn = u_headAngles.x > 0.0 ? s : 1.0-s;
      float k = smoothstep(0.05, 0.85, abs(u_headAngles.x));
      float plane = (1.0-smoothstep(0.10, 0.36, sn))*smoothstep(0.08, 0.30, h)*k;
      // The painted blush already warms the lower cheek; keep the plane itself pale.
      plane *= 1.0-0.6*smoothstep(0.55, 0.75, h);
      c.rgb *= vec3(1.0) - vec3(0.0, 0.028, 0.03)*plane;
    } else if (u_faceRows.z <= 0.0) {
      c.rgb *= vec3(1.0)-vec3(0.62,1.0,0.88)*smoothstep(0.18,0.92,-f.x*u_headAngles.x)*0.105;
    }
    if (u_nose.z > 0.0 && abs(u_headAngles.x) > 0.02) {
      // Nose in profile: a fold that points toward the turn, with the bridge
      // fading upward and the side plane shaded behind it.
      vec2 d = v_pos - u_nose.xy;
      vec2 q = vec2(u_noseAxis.x*d.x + u_noseAxis.y*d.y,
                   -u_noseAxis.y*d.x + u_noseAxis.x*d.y) / u_nose.z;
      float yaw = u_headAngles.x;
      float k = smoothstep(0.08, 0.75, abs(yaw));
      q.x *= sign(yaw);
      vec2 B = vec2(-0.05*k, -0.16);
      vec2 C = vec2(-0.035*k, 0.062);
      // Drawn like the painting around it: about one art pixel wide with a soft edge of its
      // own (an art pixel is ~0.01 span), not a crisp one-screen-pixel vector line.
      float aa = max(fwidth(q.x), fwidth(q.y));
      float soft = max(0.007, aa);
      float tU = clamp(dot(q,B)/dot(B,B), 0.0, 1.0);
      float tL = clamp(dot(q,C)/dot(C,C), 0.0, 1.0);
      float lineU = (1.0-smoothstep(0.002, 0.004+1.6*soft, length(q-B*tU)))
        * (1.0-tU)*(1.0-tU) * 0.22;
      float wL = 0.0045*(1.2-0.6*tL);
      float lineL = (1.0-smoothstep(wL-0.002, wL+soft, length(q-C*tL))) * (1.0-0.5*tL);
      float line = max(lineU, lineL) * k;
      float edge = q.y < 0.0 ? B.x*(q.y/B.y) : C.x*(q.y/C.y);
      float behind = edge - q.x;
      float plane = smoothstep(0.0, 0.015, behind) * (1.0-smoothstep(0.02, 0.10, behind))
        * smoothstep(-0.18, -0.06, q.y) * (1.0-smoothstep(0.04, 0.09, q.y)) * k;
      c.rgb *= vec3(1.0) - vec3(0.30, 0.70, 0.62)*plane*0.14;
      // The warm brown of the painted mouth line, not a saturated red.
      c.rgb = mix(c.rgb, c.rgb*vec3(0.80, 0.62, 0.58), line*0.75);
    }
  }
  outColor = vec4(c.rgb * u_opacity, c.a * u_opacity);
  if (u_useClip == 1) outColor *= texelFetch(u_clipMask, ivec2(gl_FragCoord.xy), 0).a;
}
`;
function compileShader(gl, type, src) {
  const sh = gl.createShader(type);
  if (!sh) throw new Error("Failed to create shader");
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    const log = gl.getShaderInfoLog(sh);
    gl.deleteShader(sh);
    throw new Error(`Shader compile error: ${log}`);
  }
  return sh;
}
function createProgram(gl) {
  const vs = compileShader(gl, gl.VERTEX_SHADER, VERT_SRC);
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
  const prog = gl.createProgram();
  if (!prog) throw new Error("Failed to create program");
  gl.attachShader(prog, vs);
  gl.attachShader(prog, fs);
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
    throw new Error(`Program link error: ${gl.getProgramInfoLog(prog)}`);
  }
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  return prog;
}
function loadImage(url) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      if (typeof img.decode === "function") {
        img.decode().then(() => resolve(img), () => resolve(img));
      } else {
        resolve(img);
      }
    };
    img.onerror = (e) => reject(new Error(`Failed to load ${url}: ${String(e)}`));
    img.src = url;
  });
}
function hashIdToPhase(id) {
  const key = id.replace(/_(?:tip_)?(?:upper|lower)$/, "");
  let h = 2166136261;
  for (let i = 0; i < key.length; i++) {
    h ^= key.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0) % 1e3 / 500 - 1;
}
function classifyBustMode(role, meta, bust) {
  if (!bust || bust.amount <= 0) return 0 /* NONE */;
  const b = meta.bounds;
  const x0 = Math.min(bust.left[0], bust.right[0]) - bust.radius[0];
  const x1 = Math.max(bust.left[0], bust.right[0]) + bust.radius[0];
  const y0 = Math.min(bust.left[1], bust.right[1]) - bust.radius[1];
  const y1 = Math.max(bust.left[1], bust.right[1]) + bust.radius[1];
  if (b.x > x1 || b.x + b.w < x0 || b.y > y1 || b.y + b.h < y0) return 0 /* NONE */;
  switch (role) {
    case PartRole.BODY_INNER:
    case PartRole.BODY_GENERIC:
    case PartRole.JACKET_TORSO:
    case PartRole.STRAP:
      return 1 /* SOFT */;
    case PartRole.CHEST_ACCESSORY: {
      const id = meta.id;
      return id.startsWith("bodice_") || id.startsWith("shoulder_lace_") ? 1 /* SOFT */ : 2 /* RIGID */;
    }
    case PartRole.FALLBACK_BODY:
      return meta.group === "body" ? 1 /* SOFT */ : 2 /* RIGID */;
    default:
      return 0 /* NONE */;
  }
}
function buildAxisBreaks(start, len, baseCount, bandLo, bandHi, fineStep) {
  const out = [0];
  const coarse = len / baseCount;
  for (let i = 0; i < baseCount; i++) {
    const a = start + i * coarse;
    const bEnd = a + coarse;
    const overlaps = fineStep > 0 && bEnd > bandLo && a < bandHi;
    const subdiv = overlaps ? Math.max(1, Math.ceil(coarse / fineStep)) : 1;
    for (let k = 1; k <= subdiv; k++) {
      out.push((i + k / subdiv) / baseCount);
    }
  }
  out[out.length - 1] = 1;
  return out;
}
function refineAxisBreaks(breaks, start, len, bandLo, bandHi, fineStep) {
  const out = [breaks[0]];
  for (let i = 1; i < breaks.length; i++) {
    const a = breaks[i - 1], b = breaks[i];
    const pa = start + a * len, pb = start + b * len;
    const subdiv = pb > bandLo && pa < bandHi ? Math.max(1, Math.ceil((pb - pa) / fineStep)) : 1;
    for (let k = 1; k <= subdiv; k++) out.push(a + (b - a) * k / subdiv);
  }
  return out;
}
function computeUnifiedAnchors(manifest, parts, partMap) {
  const W = manifest.canvasWidth;
  const H = manifest.canvasHeight;
  const headBase0X = manifest.headPivot[0];
  const headBase0Y = manifest.headPivot[1];
  const neckBase0X = manifest.neckPivot[0];
  const neckBase0Y = manifest.neckPivot[1];
  const tailParts = parts.filter((p) => p.role === PartRole.TAIL);
  let tailSpine = {
    rootX: W * 0.5,
    rootY: H * 0.7,
    dirX: 0,
    dirY: 1,
    perpX: 1,
    perpY: 0,
    maxProj: 1
  };
  if (tailParts.length > 0) {
    const rootPart = partMap.get("tail") ?? partMap.get("tail_base") ?? partMap.get("whale_tail") ?? partMap.get("whale_tail_base") ?? tailParts[0];
    const rX = rootPart.rootX;
    const rY = rootPart.rootY;
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const tp of tailParts) {
      const b = tp.meta.bounds;
      if (b.x < minX) minX = b.x;
      if (b.y < minY) minY = b.y;
      if (b.x + b.w > maxX) maxX = b.x + b.w;
      if (b.y + b.h > maxY) maxY = b.y + b.h;
    }
    const spX = (minX + maxX) * 0.5 - rX;
    const spY = (minY + maxY) * 0.5 - rY;
    const spLen = Math.hypot(spX, spY);
    const dirX = spLen >= 4 ? spX / spLen : 0;
    const dirY = spLen >= 4 ? spY / spLen : 1;
    const perpX = dirY;
    const perpY = -dirX;
    let maxProj = 24;
    const cX0 = (minX - rX) * dirX + (minY - rY) * dirY;
    const cX1 = (maxX - rX) * dirX + (minY - rY) * dirY;
    const cX2 = (minX - rX) * dirX + (maxY - rY) * dirY;
    const cX3 = (maxX - rX) * dirX + (maxY - rY) * dirY;
    if (cX0 > maxProj) maxProj = cX0;
    if (cX1 > maxProj) maxProj = cX1;
    if (cX2 > maxProj) maxProj = cX2;
    if (cX3 > maxProj) maxProj = cX3;
    tailSpine = { rootX: rX, rootY: rY, dirX, dirY, perpX, perpY, maxProj };
  }
  const skirtPart = partMap.get("skirt_pleated");
  const backHairCore = partMap.get("hair_back_core") ?? partMap.get("back_hair");
  const bangsMain = partMap.get("hair_bangs");
  const sideHairL = partMap.get("hair_side_L");
  const sideHairR = partMap.get("hair_side_R");
  const twinPartsL = parts.filter((p) => p.role === PartRole.TWINTAIL && p.sideSign > 0);
  const twinPartsR = parts.filter((p) => p.role === PartRole.TWINTAIL && p.sideSign < 0);
  const hasMultiTwintailL = twinPartsL.length > 1;
  const hasMultiTwintailR = twinPartsR.length > 1;
  const twinAnchorL = hasMultiTwintailL ? partMap.get("twintail_L") ?? twinPartsL.reduce((a, b) => b.rootY < a.rootY ? b : a) : void 0;
  const twinAnchorR = hasMultiTwintailR ? partMap.get("twintail_R") ?? twinPartsR.reduce((a, b) => b.rootY < a.rootY ? b : a) : void 0;
  let twinLBottomY = 0;
  if (hasMultiTwintailL) {
    for (const tp of twinPartsL) {
      const bot = tp.meta.bounds.y + tp.meta.bounds.h;
      if (bot > twinLBottomY) twinLBottomY = bot;
    }
  }
  let twinRBottomY = 0;
  if (hasMultiTwintailR) {
    for (const tp of twinPartsR) {
      const bot = tp.meta.bounds.y + tp.meta.bounds.h;
      if (bot > twinRBottomY) twinRBottomY = bot;
    }
  }
  const armL = partMap.get("arm_L");
  const armR = partMap.get("arm_R");
  const finL = partMap.get("head_fin_L");
  const finR = partMap.get("head_fin_R");
  const headdressBase = partMap.get("maid_headdress_base") ?? partMap.get("maid_headdress");
  const scleraL = partMap.get("eye_L_sclera");
  const scleraR = partMap.get("eye_R_sclera");
  let eyeGazeScaleX = 1;
  let eyeGazeScaleY = 1;
  let eyeBlinkScale = 1;
  if (scleraL || scleraR) {
    const avgW = scleraL && scleraR ? (scleraL.meta.bounds.w + scleraR.meta.bounds.w) * 0.5 : (scleraL ?? scleraR).meta.bounds.w;
    const avgH = scleraL && scleraR ? (scleraL.meta.bounds.h + scleraR.meta.bounds.h) * 0.5 : (scleraL ?? scleraR).meta.bounds.h;
    eyeGazeScaleX = Math.max(0.48, Math.min(1, avgW / 64));
    eyeGazeScaleY = Math.max(0.45, Math.min(1, avgH / 48));
    eyeBlinkScale = Math.max(0.55, Math.min(1, avgH / 48));
  }
  return {
    headBase0X,
    headBase0Y,
    neckBase0X,
    neckBase0Y,
    tailSpine,
    hasSkirtBounds: Boolean(skirtPart),
    skirtX: skirtPart ? skirtPart.meta.bounds.x : 0,
    skirtY: skirtPart ? skirtPart.meta.bounds.y : 0,
    skirtW: skirtPart ? Math.max(1, skirtPart.meta.bounds.w) : 1,
    skirtH: skirtPart ? Math.max(1, skirtPart.meta.bounds.h) : 1,
    hairRoots: hairRootBand(
      bangsMain?.meta.bounds,
      backHairCore?.meta.bounds,
      (manifest.eyeLCenter[1] + manifest.eyeRCenter[1]) * 0.5
    ),
    hasBackHairBounds: Boolean(backHairCore),
    backHairTopY: backHairCore ? backHairCore.meta.bounds.y : 0,
    backHairH: backHairCore ? Math.max(1, backHairCore.meta.bounds.h) : 1,
    hasBangsBounds: Boolean(bangsMain),
    bangsTopY: bangsMain ? bangsMain.meta.bounds.y : 0,
    bangsH: bangsMain ? Math.max(1, bangsMain.meta.bounds.h) : 1,
    hasSideHairL: Boolean(sideHairL),
    sideHairLRootX: sideHairL ? sideHairL.rootX : 0,
    sideHairLRootY: sideHairL ? sideHairL.rootY : 0,
    sideHairLTopY: sideHairL ? sideHairL.meta.bounds.y : 0,
    sideHairLH: sideHairL ? Math.max(1, sideHairL.meta.bounds.h) : 1,
    hasSideHairR: Boolean(sideHairR),
    sideHairRRootX: sideHairR ? sideHairR.rootX : 0,
    sideHairRRootY: sideHairR ? sideHairR.rootY : 0,
    sideHairRTopY: sideHairR ? sideHairR.meta.bounds.y : 0,
    sideHairRH: sideHairR ? Math.max(1, sideHairR.meta.bounds.h) : 1,
    hasMultiTwintailL,
    twintailLRootX: twinAnchorL ? twinAnchorL.rootX : 0,
    twintailLRootY: twinAnchorL ? twinAnchorL.rootY : 0,
    twintailLBottomY: twinLBottomY,
    hasMultiTwintailR,
    twintailRRootX: twinAnchorR ? twinAnchorR.rootX : 0,
    twintailRRootY: twinAnchorR ? twinAnchorR.rootY : 0,
    twintailRBottomY: twinRBottomY,
    hasArmL: Boolean(armL),
    armLRootX: armL ? armL.rootX : 0,
    armLRootY: armL ? armL.rootY : 0,
    armLTopY: armL ? armL.meta.bounds.y : 0,
    armLH: armL ? Math.max(1, armL.meta.bounds.h) : 1,
    hasArmR: Boolean(armR),
    armRRootX: armR ? armR.rootX : 0,
    armRRootY: armR ? armR.rootY : 0,
    armRTopY: armR ? armR.meta.bounds.y : 0,
    armRH: armR ? Math.max(1, armR.meta.bounds.h) : 1,
    hasHeadFinL: Boolean(finL),
    headFinLRootX: finL ? finL.rootX : 0,
    headFinLRootY: finL ? finL.rootY : 0,
    hasHeadFinR: Boolean(finR),
    headFinRRootX: finR ? finR.rootX : 0,
    headFinRRootY: finR ? finR.rootY : 0,
    hasHeaddressBase: Boolean(headdressBase),
    headdressRootX: headdressBase ? headdressBase.rootX : 0,
    headdressRootY: headdressBase ? headdressBase.rootY : 0,
    eyeGazeScaleX,
    eyeGazeScaleY,
    eyeBlinkScale
  };
}
var Live2DWebGLRenderer = class {
  canvas;
  gl;
  program;
  manifest = null;
  expression = null;
  expressionPoint = new Float64Array(2);
  renderConfig = DEFAULT_RENDER_CONFIG;
  hasIndependentPupilsL = false;
  hasIndependentPupilsR = false;
  parts = [];
  partMap = /* @__PURE__ */ new Map();
  allBangsParts = [];
  exactBangsPart = null;
  frameBangsPlan = createBangsPassPlan();
  frameTonguePlan = createTonguePassPlan();
  lashThroughParts = [];
  browParts = [];
  head9AxisGroups = [];
  hasBoundHead9AxisGrids = false;
  hasDynamicZShift = false;
  hasBangsZShift = false;
  drawOrderParts = [];
  drawOrderBangsParts = [];
  drawOrderZScratch = new Float64Array(0);
  drawOrderBangsZScratch = new Float64Array(0);
  mouthCavityParts = [];
  mouthTongueParts = [];
  mouthTongueOutParts = [];
  anchors = null;
  rigCache = [];
  disposed = false;
  contextLost = false;
  hasVisibleAnimatedProp = false;
  onContextRestoredCallback = null;
  loadVersion = 0;
  // Preallocated Zero-GC scratch buffers
  faceWarpDx = new Float32Array(16);
  faceWarpDy = new Float32Array(16);
  backHairWarpDx = new Float32Array(16);
  backHairWarpDy = new Float32Array(16);
  skirtWarpDx = new Float32Array(16);
  skirtWarpDy = new Float32Array(16);
  h9PartDx = new Float32Array(16);
  h9PartDy = new Float32Array(16);
  warpOut = new Float32Array(2);
  tongueScratch = new Float32Array(2);
  tmpX = 0;
  tmpY = 0;
  lastParams = new Float32Array(PARAM_KEYS.length);
  lastParamsValid = false;
  lastHead9AxisActive = false;
  drawOrderAngleX = NaN;
  hitPixel = new Uint8Array(4);
  // Hoisted frame-constant kinematics (computed ONCE per frame — zero closures!)
  // Activated only for rigs that opt into `faceTurn` shoulder kinematics.
  neckJoin;
  skull = new SkullSurface();
  skullRole = PartRole.FACE_BASE;
  poseSpan = 0;
  shoulderLift = 0;
  shoulderSlope = 0;
  fHead9AxisActive = false;
  fHead9AxisParallaxScale = 1;
  fAx = 0;
  fAy = 0;
  fAzRad = 0;
  fBx = 0;
  fBy = 0;
  fBzRad = 0;
  fBreath = 0;
  fBodyPivotX = 0;
  fBodyPivotY = 0;
  fNeckBase0X = 0;
  fNeckBase0Y = 0;
  fNeckCollarY = 0;
  fNeckSpan = 24;
  fHeadBase0X = 0;
  fHeadBase0Y = 0;
  fUpperSpan = 1;
  fLiveNeckBaseX = 0;
  fLiveNeckBaseY = 0;
  fLiveBodyRollAtNeck = 0;
  /** Share of the body's lean the neck takes back, keeping the head upright. */
  fNeckUpright = 0;
  /** Height of the head over the chest that a forward or back lean adds, in px. */
  fNeckPitchY = 0;
  fNeckRoll = 0;
  fNeckFollowX = 0;
  /** The collar's top edge comes from the pack: below it the body, not the neck, moves it. */
  fCollarPinned = false;
  /** Where the chest's breathing swell starts (the rig's own collar line). */
  fChestTopY = 0;
  fLiveHeadPivotX = 0;
  fLiveHeadPivotY = 0;
  fCosHeadRoll = 1;
  fSinHeadRoll = 0;
  fOpenL = 1;
  fOpenR = 1;
  fSmileL = 0;
  fSmileR = 0;
  fEyeGazeLX = 0;
  fEyeGazeLY = 0;
  fEyeGazeRX = 0;
  fEyeGazeRY = 0;
  fStarry = 0;
  fMouthOpen = 0;
  fMouthForm = 0;
  fMouthFunnel = 0;
  fMouthPucker = 0;
  fMouthX = 0;
  fMouthTongueOut = 0;
  fHasVisibleDedicatedTongueOut = false;
  fHasDrawnMouthCavity = false;
  fMouthPress = 0;
  fMouthShrug = 0;
  fMouthUpperUp = 0;
  fMouthLowerDown = 0;
  fNoseSneer = 0;
  fCheekPuff = 0;
  noseOut = new Float32Array(2);
  fClosedFactorL = 0;
  fClosedFactorR = 0;
  /** The part of fClosedFactor that comes from a smile, not a blink (render.lashBend). */
  fSmileClosedL = 0;
  fSmileClosedR = 0;
  fLashBend = false;
  fMouthLine = false;
  fPoutBlend = 0;
  fOpenAlpha = 0;
  fClosedMouthAlpha = 1;
  fMouthScaleX = 1;
  fMouthScaleY = 1;
  fMouthShiftX = 0;
  fTailTravelActive = false;
  fTimeSec = 0;
  fBustActive = false;
  fBustDX = 0;
  fBustDY = 0;
  fBustSquash = 0;
  fBustLX = 0;
  fBustLY = 0;
  fBustRX = 0;
  fBustRY = 0;
  fBustInvRx = 1;
  fBustInvRy = 1;
  fBustRx = 1;
  fBustRy = 1;
  // Uniform locations
  uCanvasSize = null;
  uViewportSize = null;
  uZoom = null;
  uPan = null;
  uOffsetPx = null;
  uTex = null;
  uOpacity = null;
  uAlphaCutoff = null;
  uLedGlow = null;
  uCheekBlush = null;
  uSparkleBoost = null;
  uHeadAngles = null;
  uFaceAxis = null;
  uFaceOrigin = null;
  uNose = null;
  uNoseAxis = null;
  uFaceEdge = null;
  uFaceRows = null;
  faceEdgeData = new Float32Array(48);
  noseRest = null;
  facePass = false;
  uMode = null;
  uClipMask = null;
  uUseClip = null;
  // Screen-sized coverage of the part that clips the next draw (see drawClipMask).
  clipFbo = null;
  clipTex = null;
  clipW = 0;
  clipH = 0;
  // WebGL2 state cache
  body6Dof = createBody6DofFrame();
  body6DofOut = new Float32Array(2);
  cachedProgram = null;
  cachedVao = null;
  cachedTexUnit = -1;
  cachedBoundTexture = null;
  cachedArrayBuffer = null;
  cachedBlendEnabled = null;
  cachedBlendSrc = -1;
  cachedBlendDst = -1;
  cachedStencilTest = null;
  cachedColorMask = null;
  cachedTexUniformBound = false;
  cachedMode = -1;
  cachedOpacity = NaN;
  cachedAlphaCutoff = NaN;
  cachedLedGlow = NaN;
  cachedCheekBlush = NaN;
  cachedSparkleBoost = NaN;
  cachedOffsetX = NaN;
  cachedOffsetY = NaN;
  cachedCanvasW = NaN;
  cachedCanvasH = NaN;
  cachedViewportW = NaN;
  cachedViewportH = NaN;
  cachedZoom = NaN;
  cachedPanX = NaN;
  cachedPanY = NaN;
  cachedClientRect = null;
  canvasResizeObserver = null;
  handleViewportLayoutChange = () => {
    this.cachedClientRect = null;
  };
  handleContextLost = (e) => {
    e.preventDefault();
    this.contextLost = true;
    this.loadVersion++;
    this.rigCache = [];
    this.parts = [];
    this.partMap.clear();
    this.allBangsParts = [];
    this.exactBangsPart = null;
    this.lashThroughParts = [];
    this.browParts = [];
    this.head9AxisGroups = [];
    this.hasBoundHead9AxisGrids = false;
    this.hasDynamicZShift = false;
    this.hasBangsZShift = false;
    this.drawOrderParts = [];
    this.drawOrderBangsParts = [];
    this.drawOrderZScratch = new Float64Array(0);
    this.drawOrderBangsZScratch = new Float64Array(0);
    this.lastHead9AxisActive = false;
    this.drawOrderAngleX = NaN;
    this.mouthCavityParts = [];
    this.mouthTongueParts = [];
    this.mouthTongueOutParts = [];
    this.fMouthTongueOut = 0;
    this.fHasVisibleDedicatedTongueOut = false;
    this.fHasDrawnMouthCavity = false;
    this.lastParamsValid = false;
    this.anchors = null;
    this.clipFbo = null;
    this.clipTex = null;
    this.clipW = 0;
    this.clipH = 0;
    this.body6Dof.active = false;
    this.body6Dof.posX = 0;
    this.body6Dof.posY = 0;
    this.body6Dof.posZ = 0;
    this.resetGlStateCache();
  };
  handleContextRestored = () => {
    if (this.disposed) return;
    this.contextLost = false;
    this.initProgramAndUniforms();
    this.onContextRestoredCallback?.();
  };
  constructor(canvas, options) {
    this.canvas = canvas;
    this.onContextRestoredCallback = options?.onContextRestored ?? null;
    const gl = canvas.getContext("webgl2", {
      alpha: true,
      antialias: true,
      premultipliedAlpha: true,
      stencil: true,
      preserveDrawingBuffer: true
    });
    if (!gl) throw new Error("WebGL2 is not supported in this browser.");
    this.gl = gl;
    this.program = createProgram(gl);
    this.bindUniformLocations();
    this.resetGlStateCache();
    canvas.addEventListener("webglcontextlost", this.handleContextLost);
    canvas.addEventListener("webglcontextrestored", this.handleContextRestored);
    if (typeof ResizeObserver !== "undefined") {
      this.canvasResizeObserver = new ResizeObserver(this.handleViewportLayoutChange);
      this.canvasResizeObserver.observe(canvas);
    }
    const win = canvas.ownerDocument.defaultView;
    if (win) {
      win.addEventListener("resize", this.handleViewportLayoutChange, { passive: true });
      win.addEventListener("scroll", this.handleViewportLayoutChange, { passive: true, capture: true });
    }
  }
  initProgramAndUniforms() {
    this.program = createProgram(this.gl);
    this.bindUniformLocations();
    this.resetGlStateCache();
  }
  bindUniformLocations() {
    const gl = this.gl;
    this.uCanvasSize = gl.getUniformLocation(this.program, "u_canvasSize");
    this.uViewportSize = gl.getUniformLocation(this.program, "u_viewportSize");
    this.uZoom = gl.getUniformLocation(this.program, "u_zoom");
    this.uPan = gl.getUniformLocation(this.program, "u_pan");
    this.uOffsetPx = gl.getUniformLocation(this.program, "u_offsetPx");
    this.uTex = gl.getUniformLocation(this.program, "u_tex");
    this.uOpacity = gl.getUniformLocation(this.program, "u_opacity");
    this.uAlphaCutoff = gl.getUniformLocation(this.program, "u_alphaCutoff");
    this.uLedGlow = gl.getUniformLocation(this.program, "u_ledGlow");
    this.uCheekBlush = gl.getUniformLocation(this.program, "u_cheekBlush");
    this.uSparkleBoost = gl.getUniformLocation(this.program, "u_sparkleBoost");
    this.uHeadAngles = gl.getUniformLocation(this.program, "u_headAngles");
    this.uFaceOrigin = gl.getUniformLocation(this.program, "u_faceOrigin");
    this.uNose = gl.getUniformLocation(this.program, "u_nose");
    this.uNoseAxis = gl.getUniformLocation(this.program, "u_noseAxis");
    this.uFaceEdge = gl.getUniformLocation(this.program, "u_faceEdge");
    this.uFaceRows = gl.getUniformLocation(this.program, "u_faceRows");
    this.uFaceAxis = gl.getUniformLocation(this.program, "u_faceAxis");
    this.uMode = gl.getUniformLocation(this.program, "u_mode");
    this.uClipMask = gl.getUniformLocation(this.program, "u_clipMask");
    this.uUseClip = gl.getUniformLocation(this.program, "u_useClip");
  }
  resetGlStateCache() {
    this.cachedProgram = null;
    this.cachedVao = null;
    this.cachedTexUnit = -1;
    this.cachedBoundTexture = null;
    this.cachedArrayBuffer = null;
    this.cachedBlendEnabled = null;
    this.cachedBlendSrc = -1;
    this.cachedBlendDst = -1;
    this.cachedStencilTest = null;
    this.cachedColorMask = null;
    this.cachedTexUniformBound = false;
    this.cachedMode = -1;
    this.cachedOpacity = NaN;
    this.cachedAlphaCutoff = NaN;
    this.cachedLedGlow = NaN;
    this.cachedCheekBlush = NaN;
    this.cachedSparkleBoost = NaN;
    this.cachedOffsetX = NaN;
    this.cachedOffsetY = NaN;
    this.cachedCanvasW = NaN;
    this.cachedCanvasH = NaN;
    this.cachedViewportW = NaN;
    this.cachedViewportH = NaN;
    this.cachedZoom = NaN;
    this.cachedPanX = NaN;
    this.cachedPanY = NaN;
  }
  getRigCacheKey(manifest) {
    return `${manifest.packId}::${manifest.contentHash}`;
  }
  releaseParts(parts) {
    const gl = this.gl;
    gl.bindVertexArray(null);
    for (const old of parts) {
      gl.deleteVertexArray(old.vao);
      gl.deleteVertexArray(old.wireVao);
      gl.deleteTexture(old.texture);
      gl.deleteBuffer(old.vertexBuffer);
      gl.deleteBuffer(old.uvBuffer);
      gl.deleteBuffer(old.indexBuffer);
      gl.deleteBuffer(old.wireIndexBuffer);
    }
  }
  activateRigEntry(entry, incomingManifest) {
    const incomingMap = /* @__PURE__ */ new Map();
    for (const m of incomingManifest.parts) {
      incomingMap.set(m.id, m);
    }
    for (const p of entry.parts) {
      const m = incomingMap.get(p.meta.id);
      if (m) {
        p.meta.visible = m.visible;
        p.meta.opacity = m.opacity;
      }
      p.needsDeform = true;
      p.bufferDirty = true;
    }
    this.manifest = incomingManifest;
    this.expression = expressionFrame(incomingManifest);
    this.renderConfig = entry.renderConfig;
    this.hasIndependentPupilsL = entry.hasIndependentPupilsL;
    this.hasIndependentPupilsR = entry.hasIndependentPupilsR;
    this.parts = entry.parts;
    this.partMap = entry.partMap;
    this.allBangsParts = entry.allBangsParts;
    this.exactBangsPart = entry.exactBangsPart;
    this.lashThroughParts = entry.lashThroughParts;
    this.browParts = entry.browParts;
    this.head9AxisGroups = entry.head9AxisGroups;
    this.hasBoundHead9AxisGrids = entry.hasBoundHead9AxisGrids;
    this.hasDynamicZShift = entry.hasDynamicZShift;
    this.hasBangsZShift = entry.hasBangsZShift;
    this.drawOrderParts = entry.drawOrderParts;
    this.drawOrderBangsParts = entry.drawOrderBangsParts;
    this.drawOrderZScratch = entry.drawOrderZScratch;
    this.drawOrderBangsZScratch = entry.drawOrderBangsZScratch;
    this.mouthCavityParts = entry.mouthCavityParts;
    this.mouthTongueParts = entry.mouthTongueParts;
    this.mouthTongueOutParts = entry.mouthTongueOutParts;
    this.anchors = entry.anchors;
    this.hasVisibleAnimatedProp = entry.parts.some(
      (p) => p.meta.visible && (p.role === PartRole.PROP_FLOAT || p.role === PartRole.PROP_HAND || p.role === PartRole.PROP_SHOULDER)
    );
    this.lastParamsValid = false;
    this.lastHead9AxisActive = false;
    this.drawOrderAngleX = NaN;
    this.resetGlStateCache();
  }
  async loadRig(manifest, renderConfig = DEFAULT_RENDER_CONFIG, signal) {
    if (this.contextLost || this.disposed || signal?.aborted) return;
    const gl = this.gl;
    const version = ++this.loadVersion;
    const cacheKey = this.getRigCacheKey(manifest);
    const cachedIdx = this.rigCache.findIndex((c) => c.key === cacheKey);
    if (cachedIdx >= 0) {
      const [entry] = this.rigCache.splice(cachedIdx, 1);
      entry.renderConfig = renderConfig;
      this.rigCache.unshift(entry);
      this.activateRigEntry(entry, manifest);
      return;
    }
    const sorted = [...manifest.parts].sort((a, b) => a.zIndex - b.zIndex);
    const images = await Promise.all(sorted.map((p) => loadImage(p.src)));
    if (signal?.aborted || this.disposed || this.contextLost || version !== this.loadVersion) return;
    const recheckIdx = this.rigCache.findIndex((c) => c.key === cacheKey);
    if (recheckIdx >= 0) {
      const [entry] = this.rigCache.splice(recheckIdx, 1);
      entry.renderConfig = renderConfig;
      this.rigCache.unshift(entry);
      this.activateRigEntry(entry, manifest);
      return;
    }
    const newParts = [];
    const newPartMap = /* @__PURE__ */ new Map();
    try {
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      for (let i = 0; i < sorted.length; i++) {
        const meta = sorted[i];
        const img = images[i];
        const classified = classifyPartRole(meta);
        const faceMesh = classified.role === PartRole.FACE_BASE && manifest.faceTurn ? 28 : 0;
        const lineMesh = renderConfig.mouthLine === true && (classified.role === PartRole.MOUTH_CAVITY || classified.role === PartRole.MOUTH_POUT);
        const baseCols = Math.max(2, meta.meshCols, faceMesh, lineMesh ? Math.round(meta.bounds.w) : 0);
        const baseRows = Math.max(2, meta.meshRows, faceMesh, lineMesh ? Math.round(meta.bounds.h) : 0);
        if ((baseCols + 1) * (baseRows + 1) > 65535) {
          throw new Error(`Mesh exceeds the WebGL index limit for "${meta.id}"`);
        }
        const bustMode = classifyBustMode(classified.role, meta, manifest.bust);
        let uBreaks = null;
        let vBreaks = null;
        if (bustMode === 1 /* SOFT */ && manifest.bust) {
          const bc = manifest.bust;
          const fine = Math.max(4, Math.min(bc.radius[0], bc.radius[1]) / 5);
          const ub = buildAxisBreaks(
            meta.bounds.x,
            meta.bounds.w,
            baseCols,
            Math.min(bc.left[0], bc.right[0]) - bc.radius[0],
            Math.max(bc.left[0], bc.right[0]) + bc.radius[0],
            fine
          );
          const vb = buildAxisBreaks(
            meta.bounds.y,
            meta.bounds.h,
            baseRows,
            Math.min(bc.left[1], bc.right[1]) - bc.radius[1],
            Math.max(bc.left[1], bc.right[1]) + bc.radius[1],
            fine
          );
          const extra = meta.grip ? 2 : 0;
          if ((ub.length + extra) * (vb.length + extra) <= 65535) {
            uBreaks = ub;
            vBreaks = vb;
          }
        }
        const collarTop = renderConfig.collarTop;
        if (collarTop !== void 0 && classified.role === PartRole.BODY_INNER) {
          const cy = collarTop * manifest.canvasHeight;
          vBreaks = refineAxisBreaks(
            vBreaks ?? Array.from({ length: baseRows + 1 }, (_, i2) => i2 / baseRows),
            meta.bounds.y,
            meta.bounds.h,
            cy - 48,
            cy + 8,
            3
          );
        }
        if (meta.grip) {
          const { x, y, w, h } = meta.bounds;
          uBreaks = gripAxisBreaks(uBreaks, baseCols, x, w, meta.pivot[0], meta.grip.at[0]);
          vBreaks = gripAxisBreaks(vBreaks, baseRows, y, h, meta.pivot[1], meta.grip.at[1]);
        }
        const cols = uBreaks ? uBreaks.length - 1 : baseCols;
        const rows = vBreaks ? vBreaks.length - 1 : baseRows;
        const vertCount = (cols + 1) * (rows + 1);
        if (vertCount > 65535) throw new Error(`Mesh exceeds the WebGL index limit for "${meta.id}"`);
        const tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
        gl.generateMipmap(gl.TEXTURE_2D);
        const basePositions = new Float32Array(vertCount * 2);
        const deformedPositions = new Float32Array(vertCount * 2);
        const uvs = new Float32Array(vertCount * 2);
        let vi = 0;
        for (let r = 0; r <= rows; r++) {
          const v = vBreaks ? vBreaks[r] : r / rows;
          const py = meta.bounds.y + v * meta.bounds.h;
          for (let c = 0; c <= cols; c++) {
            const u = uBreaks ? uBreaks[c] : c / cols;
            const px = meta.bounds.x + u * meta.bounds.w;
            basePositions[vi] = px;
            basePositions[vi + 1] = py;
            deformedPositions[vi] = px;
            deformedPositions[vi + 1] = py;
            uvs[vi] = u;
            uvs[vi + 1] = v;
            vi += 2;
          }
        }
        const indices = new Uint16Array(rows * cols * 6);
        const wireIndices = new Uint16Array(rows * cols * 10);
        let ii = 0;
        let wi = 0;
        for (let r = 0; r < rows; r++) {
          for (let c = 0; c < cols; c++) {
            const tl = r * (cols + 1) + c;
            const tr = tl + 1;
            const bl = tl + (cols + 1);
            const br = bl + 1;
            indices[ii++] = tl;
            indices[ii++] = bl;
            indices[ii++] = tr;
            indices[ii++] = tr;
            indices[ii++] = bl;
            indices[ii++] = br;
            wireIndices[wi++] = tl;
            wireIndices[wi++] = tr;
            wireIndices[wi++] = tr;
            wireIndices[wi++] = br;
            wireIndices[wi++] = br;
            wireIndices[wi++] = bl;
            wireIndices[wi++] = bl;
            wireIndices[wi++] = tl;
            wireIndices[wi++] = tr;
            wireIndices[wi++] = bl;
          }
        }
        gl.bindVertexArray(null);
        this.cachedVao = null;
        const vertexBuffer = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, vertexBuffer);
        gl.bufferData(gl.ARRAY_BUFFER, deformedPositions, gl.DYNAMIC_DRAW);
        const uvBuffer = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, uvBuffer);
        gl.bufferData(gl.ARRAY_BUFFER, uvs, gl.STATIC_DRAW);
        const indexBuffer = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, indexBuffer);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STATIC_DRAW);
        const wireIndexBuffer = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, wireIndexBuffer);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, wireIndices, gl.STATIC_DRAW);
        const vao = gl.createVertexArray();
        gl.bindVertexArray(vao);
        gl.bindBuffer(gl.ARRAY_BUFFER, vertexBuffer);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, uvBuffer);
        gl.enableVertexAttribArray(1);
        gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, indexBuffer);
        const wireVao = gl.createVertexArray();
        gl.bindVertexArray(wireVao);
        gl.bindBuffer(gl.ARRAY_BUFFER, vertexBuffer);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ARRAY_BUFFER, uvBuffer);
        gl.enableVertexAttribArray(1);
        gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, wireIndexBuffer);
        gl.bindVertexArray(null);
        const rootX = meta.pivot[0];
        const rootY = meta.pivot[1];
        const head9AxisPartGrid = isHead9AxisEligiblePart(meta) && manifest.head9Axis && Object.hasOwn(manifest.head9Axis.parts, meta.id) ? manifest.head9Axis.parts[meta.id] : null;
        const loaded = {
          meta: { ...meta },
          baseOrderIndex: i,
          head9AxisPartGrid,
          head9AxisGroupIndex: -1,
          role: classified.role,
          bustMode,
          bustAnchorX: meta.bounds.x + meta.bounds.w * 0.5,
          bustAnchorY: meta.bounds.y + meta.bounds.h * 0.75,
          sideSign: classified.sideSign,
          isExactId: classified.isExactId,
          isBowHead: meta.id.startsWith("bow_head_"),
          isNeckSubPart: meta.id.includes("neck"),
          isIrisGlow: meta.id.includes("iris_glow"),
          isTailGlow: classified.role === PartRole.TAIL && meta.id.includes("glow"),
          isGlowOverlay: meta.glowOverlay === true,
          glowPhase: meta.glowPhase ?? 0,
          isSkirtPanel: meta.id.startsWith("skirt_panel_"),
          isSkirtRibbon: meta.id.startsWith("skirt_ribbon_"),
          isBackLayer: meta.id.endsWith("_back"),
          hashPhase: classified.isExactId ? 0 : hashIdToPhase(meta.id),
          rootX,
          rootY,
          texture: tex,
          vertexBuffer,
          uvBuffer,
          indexBuffer,
          wireIndexBuffer,
          vao,
          wireVao,
          indexCount: indices.length,
          wireIndexCount: wireIndices.length,
          basePositions,
          deformedPositions,
          uvs,
          grid: { positions: deformedPositions, cols, rows, uBreaks, vBreaks, ...meta.bounds },
          alpha: faceMesh || renderConfig.lashBend === true && classified.role === PartRole.EYE_SCLERA || lineMesh && (meta.id === "mouth_cavity" || classified.role === PartRole.MOUTH_POUT) ? readAlpha(img) : null,
          lineDist: null,
          liveOpacity: meta.opacity,
          liveLedGlow: 0,
          liveCheekBlush: 0,
          liveSparkleBoost: 0,
          needsDeform: true,
          bufferDirty: true,
          lastMetaOpacity: meta.opacity
        };
        newParts.push(loaded);
        newPartMap.set(meta.id, loaded);
      }
    } catch (err) {
      this.releaseParts(newParts);
      throw err;
    }
    gl.bindVertexArray(null);
    gl.bindTexture(gl.TEXTURE_2D, null);
    gl.bindBuffer(gl.ARRAY_BUFFER, null);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, null);
    if (renderConfig.mouthLine === true) measureMouthLines(newParts, newPartMap);
    const head9AxisGroups = [];
    if (manifest.head9Axis) {
      for (const groupId of HEAD_9_AXIS_GROUP_IDS) {
        const groupCfg = manifest.head9Axis.groups[groupId];
        if (!groupCfg) continue;
        const excludeSet = groupCfg.exclude && groupCfg.exclude.length > 0 ? new Set(groupCfg.exclude) : null;
        const boundParts = [];
        for (let i = 0; i < newParts.length; i++) {
          const part = newParts[i];
          if (part.meta.group === groupId && isHead9AxisEligiblePart(part.meta) && !excludeSet?.has(part.meta.id)) {
            boundParts.push(part);
          }
        }
        if (boundParts.length === 0) continue;
        const bounds = groupCfg.bounds ?? computeHead9AxisBounds(boundParts.map((p) => p.meta.bounds));
        if (!bounds) continue;
        const groupIndex = head9AxisGroups.length;
        head9AxisGroups.push({
          group: groupId,
          bounds,
          invW: 1 / Math.max(1e-6, bounds.w),
          invH: 1 / Math.max(1e-6, bounds.h),
          gridSet: groupCfg,
          liveDx: new Float32Array(16),
          liveDy: new Float32Array(16),
          active: false
        });
        for (let i = 0; i < boundParts.length; i++) {
          boundParts[i].head9AxisGroupIndex = groupIndex;
        }
      }
    }
    const allBangsParts = newParts.filter((p) => p.role === PartRole.HAIR_BANGS);
    const exactBangsPart = newPartMap.get("hair_bangs") ?? null;
    const lashThroughParts = newParts.filter(
      (p) => p.meta.overBangs !== false && (p.role === PartRole.EYE_LASHES_UPPER || p.role === PartRole.EYE_CREASE || p.role === PartRole.EYE_CLOSED)
    );
    const browParts = newParts.filter(
      (p) => p.meta.overBangs !== false && p.role === PartRole.BROW
    );
    const mouthCavityParts = newParts.filter(
      (p) => p.role === PartRole.MOUTH_CAVITY && !isCavityTonguePartId(p.meta.id)
    );
    const mouthTongueParts = newParts.filter(
      (p) => p.role === PartRole.MOUTH_TONGUE || isCavityTonguePartId(p.meta.id)
    );
    const mouthTongueOutParts = newParts.filter((p) => p.role === PartRole.MOUTH_TONGUE_OUT);
    const hasIndependentPupilsL = newParts.some(
      (p) => p.role === PartRole.EYE_PUPIL && p.sideSign > 0
    );
    const hasIndependentPupilsR = newParts.some(
      (p) => p.role === PartRole.EYE_PUPIL && p.sideSign < 0
    );
    const hasBoundHead9AxisGrids = head9AxisGroups.length > 0 || newParts.some((p) => p.head9AxisPartGrid !== null);
    const hasDynamicZShift = newParts.some((p) => p.meta.zShiftByAngleX !== void 0);
    const hasBangsZShift = allBangsParts.some((p) => p.meta.zShiftByAngleX !== void 0);
    const anchors = computeUnifiedAnchors(manifest, newParts, newPartMap);
    const newEntry = {
      key: cacheKey,
      manifest,
      renderConfig,
      parts: newParts,
      partMap: newPartMap,
      allBangsParts,
      exactBangsPart,
      lashThroughParts,
      browParts,
      head9AxisGroups,
      hasBoundHead9AxisGrids,
      hasDynamicZShift,
      hasBangsZShift,
      drawOrderParts: [...newParts],
      drawOrderBangsParts: [...allBangsParts],
      drawOrderZScratch: new Float64Array(newParts.length),
      drawOrderBangsZScratch: new Float64Array(allBangsParts.length),
      mouthCavityParts,
      mouthTongueParts,
      mouthTongueOutParts,
      hasIndependentPupilsL,
      hasIndependentPupilsR,
      anchors
    };
    this.rigCache.unshift(newEntry);
    while (this.rigCache.length > MAX_RIG_CACHE) {
      const evicted = this.rigCache.pop();
      this.releaseParts(evicted.parts);
    }
    this.activateRigEntry(newEntry, manifest);
  }
  /**
   * Moves / resizes one loaded part in place (no texture reload): rebuilds its rest-pose grid from
   * the stored UVs and re-roots its pivot. Used for live placement of user-attached accessories.
   */
  /** Rest and deformed mesh vertices of a loaded part, in rig pixels (read-only views, updated by render()). */
  getPartPositions(partId) {
    const part = this.partMap.get(partId);
    return part ? { base: part.basePositions, deformed: part.deformedPositions } : null;
  }
  updatePartGeometry(partId, bounds, pivot) {
    const part = this.partMap.get(partId);
    if (!part) return false;
    part.meta.bounds = { x: bounds.x, y: bounds.y, w: bounds.w, h: bounds.h };
    part.grid = { ...part.grid, ...part.meta.bounds };
    part.meta.pivot = [pivot[0], pivot[1]];
    part.rootX = pivot[0];
    part.rootY = pivot[1];
    const base = part.basePositions;
    const uvs = part.uvs;
    for (let i = 0; i < base.length; i += 2) {
      base[i] = bounds.x + uvs[i] * bounds.w;
      base[i + 1] = bounds.y + uvs[i + 1] * bounds.h;
    }
    part.bustAnchorX = bounds.x + bounds.w * 0.5;
    part.bustAnchorY = bounds.y + bounds.h * 0.75;
    const bustMode = classifyBustMode(part.role, part.meta, this.manifest?.bust ?? null);
    part.bustMode = bustMode === 1 /* SOFT */ ? 2 /* RIGID */ : bustMode;
    part.needsDeform = true;
    part.bufferDirty = true;
    if (this.fMouthLine && (part.role === PartRole.MOUTH_CAVITY || part.role === PartRole.MOUTH_POUT)) {
      measureMouthLines(this.parts, this.partMap);
      for (const p of this.parts) if (p.lineDist) p.needsDeform = true;
    }
    this.lastParamsValid = false;
    return true;
  }
  updatePartState(partStates) {
    let anyAnimProp = false;
    for (const p of this.parts) {
      const st = partStates[p.meta.id];
      if (st) {
        if (p.meta.visible !== st.visible) {
          p.meta.visible = st.visible;
          if (st.visible) p.needsDeform = true;
          else this.lastParamsValid = false;
          if (p.role === PartRole.MOUTH_TONGUE_OUT || p.role === PartRole.MOUTH_CAVITY) {
            this.lastParamsValid = false;
          }
        }
        if (p.meta.opacity !== st.opacity) {
          p.meta.opacity = st.opacity;
          p.needsDeform = true;
          if (p.role === PartRole.MOUTH_TONGUE_OUT || p.role === PartRole.MOUTH_CAVITY) {
            this.lastParamsValid = false;
          }
        }
      }
      if (p.meta.visible && (p.role === PartRole.PROP_FLOAT || p.role === PartRole.PROP_HAND || p.role === PartRole.PROP_SHOULDER)) {
        anyAnimProp = true;
      }
    }
    this.hasVisibleAnimatedProp = anyAnimProp;
  }
  shouldDeformFrame(p) {
    const lp = this.lastParams;
    let changed = !this.lastParamsValid;
    if (changed) {
      for (let i = 0; i < PARAM_KEYS.length; i++) {
        const raw = p[PARAM_KEYS[i]];
        lp[i] = Number.isFinite(raw) ? raw : PARAM_DEFAULTS[i];
      }
      this.lastParamsValid = true;
    } else {
      const eps = 1e-5;
      for (let i = 0; i < PARAM_KEYS.length; i++) {
        const raw = p[PARAM_KEYS[i]];
        const val = Number.isFinite(raw) ? raw : PARAM_DEFAULTS[i];
        if (Math.abs(val - lp[i]) > eps) {
          lp[i] = val;
          changed = true;
        }
      }
    }
    return changed || p.ParamEyeStarry > 1e-3 || Math.abs(p.ParamTailSway) > 2e-3 || this.hasVisibleAnimatedProp;
  }
  eyeGazeForSide(isLeftPart) {
    const hasIndependentPupil = isLeftPart ? this.hasIndependentPupilsL : this.hasIndependentPupilsR;
    return resolveEyeGazeConfig(this.renderConfig.eyeGaze, hasIndependentPupil);
  }
  rotate2DInPlace(x, y, px, py, rad) {
    const dx = x - px;
    const dy = y - py;
    const c = Math.cos(rad);
    const s = Math.sin(rad);
    this.tmpX = px + dx * c - dy * s;
    this.tmpY = py + dx * s + dy * c;
  }
  /**
   * Local bust mesh-deformation field, evaluated in rest-pose canvas space.
   *
   * Two elliptical soft-body regions (L/R) with a C1 (1 − d²)² falloff that reaches exactly zero
   * at the rim, so the deformed patch stays welded to the untouched torso. Each region:
   *  - translates by the physics offset, weighted toward the lower curve (the upper slope is
   *    tethered to the rib cage), and
   *  - squashes/stretches about its centre with ~constant area (sag = taller & narrower).
   * Every torso layer samples this same field, so shirt, jacket, straps and skin move as one.
   */
  applyBustFieldInPlace(x, y) {
    let sdx = 0;
    let sdy = 0;
    let wsum = 0;
    for (let side = 0; side < 2; side++) {
      const cx = side === 0 ? this.fBustLX : this.fBustRX;
      const cy = side === 0 ? this.fBustLY : this.fBustRY;
      const lx = (x - cx) * this.fBustInvRx;
      const ly = (y - cy) * this.fBustInvRy;
      const d2 = lx * lx + ly * ly;
      if (d2 >= 1) continue;
      const f = 1 - d2;
      const w = f * f;
      const tRaw = (ly + 1) / 1.6;
      const t = tRaw <= 0 ? 0 : tRaw >= 1 ? 1 : tRaw;
      const hang = 0.35 + 0.65 * t * t * (3 - 2 * t);
      const wh = w * hang;
      sdx += this.fBustDX * wh - lx * this.fBustRx * this.fBustSquash * 0.5 * wh;
      sdy += this.fBustDY * wh + ly * this.fBustRy * this.fBustSquash * wh;
      wsum += w;
    }
    if (wsum > 1) {
      sdx /= wsum;
      sdy /= wsum;
    }
    this.tmpX = x + sdx;
    this.tmpY = y + sdy;
  }
  evalBodyPointInPlace(xIn, yIn, depthParallax, applyBreathLift) {
    const uwRaw = (this.fBodyPivotY - yIn) / this.fUpperSpan;
    const uw = uwRaw < 0 ? 0 : uwRaw > 1.05 ? 1.05 : uwRaw;
    let chest = 0;
    if (this.poseSpan) {
      const t = Math.min(1, Math.max(0, 1 - (yIn - this.fNeckBase0Y) / (4.6 * this.poseSpan)));
      chest = t * t * (3 - 2 * t);
    }
    let nx = xIn + this.fBx * 16 * uw * depthParallax * (1 - chest);
    let lift = this.fBy * 8.5 * uw;
    if (this.poseSpan) {
      const t = Math.min(1, uw / BODY_UPPER), upper = t * t * (3 - 2 * t);
      lift = this.poseSpan * upper * (BODY_BACK_RISE * Math.max(0, this.fBy) - BODY_BOW_SINK * Math.max(0, -this.fBy) - BODY_ROLL_SINK * Math.abs(this.fBzRad) * 180 / Math.PI);
    }
    let ny = yIn - lift * depthParallax - (applyBreathLift ? this.fBreath * 7.2 * uw : 0);
    nx = this.fBodyPivotX + (nx - this.fBodyPivotX) * (1 - Math.abs(this.fBx) * 0.05 * uw);
    if (this.poseSpan) {
      const lateral = xIn - this.fNeckBase0X;
      nx += chest * lateral * this.shoulderLift * 0.14 / this.poseSpan;
      ny += chest * (this.shoulderSlope * lateral - this.shoulderLift);
    }
    const uwRoll = 0.32 + 0.68 * uw;
    const rollTheta = this.fBzRad * 0.52 * (uwRoll < 1 ? uwRoll : 1) * (this.poseSpan ? BODY_ROLL_SWING : 1);
    this.rotate2DInPlace(nx, ny, this.fBodyPivotX, this.fBodyPivotY, rollTheta);
  }
  applyHeadTransformInPlace(x, y, depthParallaxX, depthParallaxY, perspScale, facialFeature = false) {
    if (this.skull.active) {
      this.skull.project(x, y, this.skullRole, facialFeature);
      const dx = this.skull.x - this.fHeadBase0X;
      const dy = this.skull.y - this.fHeadBase0Y;
      this.tmpX = this.fLiveHeadPivotX + dx * this.fCosHeadRoll - dy * this.fSinHeadRoll;
      this.tmpY = this.fLiveHeadPivotY + dx * this.fSinHeadRoll + dy * this.fCosHeadRoll;
      return;
    }
    const ps = this.fHead9AxisParallaxScale;
    let rx = x - this.fHeadBase0X + this.fAx * 14.5 * depthParallaxX * ps;
    let ry = y - this.fHeadBase0Y - this.fAy * 10.5 * depthParallaxY * ps;
    const shrinkX = 1 - Math.abs(this.fAx) * perspScale * ps;
    const rxNorm = rx / 180;
    const symCurveY = -(rxNorm * rxNorm) * this.fAy * 2.2 * depthParallaxX * ps;
    rx *= shrinkX;
    ry += symCurveY;
    this.tmpX = this.fLiveHeadPivotX + rx * this.fCosHeadRoll - ry * this.fSinHeadRoll;
    this.tmpY = this.fLiveHeadPivotY + rx * this.fSinHeadRoll + ry * this.fCosHeadRoll;
  }
  faceProfileCache = null;
  jawCache = null;
  /** Canvas y of the face's lower edge at canvas x (rest pose), NaN past the face. */
  jawYAt(x) {
    let c = this.jawCache;
    const part = this.partMap.get("face_base");
    if (!part?.alpha) return NaN;
    if (!c || c.part !== part) {
      const { w, h, data } = part.alpha;
      let ys = new Float32Array(w).fill(NaN);
      for (let i = 0; i < w; i++) {
        for (let j = h - 1; j >= 0; j--) {
          const a0 = data[j * w + i];
          if (a0 > 127) {
            const a1 = j + 1 < h ? data[(j + 1) * w + i] : 0;
            ys[i] = j + 0.5 + (a0 - 127.5) / Math.max(1, a0 - a1);
            break;
          }
        }
      }
      for (let pass = 0; pass < 2; pass++) {
        const sm = new Float32Array(ys);
        for (let i = 1; i + 1 < w; i++) {
          if (ys[i - 1] === ys[i - 1] && ys[i + 1] === ys[i + 1]) {
            sm[i] = (ys[i - 1] + 2 * ys[i] + ys[i + 1]) / 4;
          }
        }
        ys = sm;
      }
      c = this.jawCache = { part, ys };
    }
    const b = part.meta.bounds, n = c.ys.length;
    const f = (x - b.x) / b.w * n - 0.5;
    const i0 = Math.floor(f);
    if (i0 < 0 || i0 + 1 >= n) return NaN;
    const t = f - i0;
    return b.y + (c.ys[i0] * (1 - t) + c.ys[i0 + 1] * t) / part.alpha.h * b.h;
  }
  lidCache = [];
  /**
   * The open (MOUTH_CAVITY) or rounded (MOUTH_POUT) mouth's own shape change for a rest point,
   * before the head transform, into tmpX/tmpY. u and v default to the point's place in b.
   */
  mouthShapeInPlace(role, b, px, py, u = (px - b.x) / b.w, v = (py - b.y) / b.h) {
    const cx = b.x + b.w * 0.5;
    if (role === PartRole.MOUTH_POUT) {
      const sx = Math.max(
        0.42,
        0.72 + this.fMouthFunnel * 0.4 - this.fMouthPucker * 0.2 - this.fMouthPress * 0.14 - this.fMouthShrug * 0.08
      );
      const baseSy = 0.52 + this.fMouthOpen * 0.68 + this.fMouthFunnel * 0.16 - this.fMouthPucker * 0.14;
      const sy = (baseSy + this.fMouthUpperUp * 0.1 + this.fMouthLowerDown * 0.12) * (1 - this.fMouthPress * 0.3);
      const cy = b.y + b.h * 0.5;
      this.tmpX = cx + (px - cx) * sx + this.fMouthShiftX * 0.85;
      this.tmpY = cy + (py - cy) * sy - this.fMouthShrug * 3 - this.fMouthUpperUp * 1.6 * (1 - v) + this.fMouthLowerDown * 1.8 * v;
      return;
    }
    const topY = b.y + b.h * 0.24;
    const cornerLift = evalBezierPath1D(u, 1, 0, 0, 1) * (1 - v * 0.65);
    const fineDeltaY = computeFineMouthCavityDeltaY(
      u,
      v,
      this.fMouthShrug,
      this.fMouthUpperUp,
      this.fMouthLowerDown
    );
    this.tmpX = cx + (px - cx) * Math.max(0.42, this.fMouthScaleX) + this.fMouthShiftX;
    this.tmpY = topY + (py - topY) * this.fMouthScaleY - this.fMouthForm * 4.2 * cornerLift - this.fMouthX * (u - 0.5) * 4.8 + fineDeltaY;
  }
  /**
   * Moves a mouth vertex near the outline so it keeps its rest distance to the outline after
   * mouthShapeInPlace stretches the mouth: the outline itself moves and bends as before, but
   * a line drawn along it keeps its width however wide or flat the mouth gets. Reads and
   * writes tmpX/tmpY (the vertex's plain shape change).
   */
  keepMouthLineInPlace(part, i, role, b, px, py) {
    const ld = part.lineDist;
    const k = (i >> 1) * 3;
    const d = ld[k], nx = ld[k + 1], ny = ld[k + 2];
    const ad = Math.abs(d);
    const w = ad < 1.5 ? 1 : Math.max(0, (3 - ad) / 1.5);
    if (w <= 0) return;
    const mx = this.tmpX, my = this.tmpY;
    const qx = px - d * nx, qy = py - d * ny, e = 0.5;
    this.mouthShapeInPlace(role, b, qx, qy);
    const ox = this.tmpX, oy = this.tmpY;
    this.mouthShapeInPlace(role, b, qx + e, qy);
    const a = (this.tmpX - ox) / e, c = (this.tmpY - oy) / e;
    this.mouthShapeInPlace(role, b, qx, qy + e);
    const bb = (this.tmpX - ox) / e, dd = (this.tmpY - oy) / e;
    let tx = dd * nx - c * ny, ty = -bb * nx + a * ny;
    const tl = Math.hypot(tx, ty) || 1;
    tx /= tl;
    ty /= tl;
    this.tmpX = mx + w * (ox + d * tx - mx);
    this.tmpY = my + w * (oy + d * ty - my);
  }
  /**
   * Canvas y of an eye white's top (or bottom) edge at canvas x (rest pose), smoothed over a
   * few pixels and held at its end values past the white's sides; NaN without the white's
   * alpha.
   */
  lidYAt(left, x, bottom = false) {
    const c = this.lidEdges(left);
    if (!c) return NaN;
    const ys = bottom ? c.bot : c.top;
    const b = c.part.meta.bounds, n = ys.length;
    const f = Math.max(c.i0, Math.min(c.i1, (x - b.x) / b.w * n - 0.5));
    const k = Math.min(c.i1 - 1, Math.floor(f));
    const t = Math.max(0, Math.min(1, f - k));
    const yy = k < c.i0 ? ys[c.i0] : ys[k] * (1 - t) + ys[k + 1] * t;
    return b.y + yy / c.part.alpha.h * b.h;
  }
  /** How far canvas x lies past the sides of the eye white's drawn part (0 inside). */
  lidOutside(left, x) {
    const c = this.lidEdges(left);
    if (!c) return 0;
    const b = c.part.meta.bounds, n = c.top.length;
    const xa = b.x + (c.i0 + 0.5) / n * b.w, xb = b.x + (c.i1 + 0.5) / n * b.w;
    return Math.max(0, xa - x, x - xb);
  }
  lidEdges(left) {
    const part = this.partMap.get(left ? "eye_L_sclera" : "eye_R_sclera");
    if (!part?.alpha) return null;
    let c = this.lidCache.find((e) => e.part === part);
    if (!c) {
      const { w, h, data } = part.alpha;
      const top = new Float32Array(w).fill(NaN);
      const bot = new Float32Array(w).fill(NaN);
      let i0 = -1, i1 = -1;
      for (let i = 0; i < w; i++) {
        for (let j = 0; j < h; j++) {
          const a1 = data[j * w + i];
          if (a1 > 127) {
            const a0 = j > 0 ? data[(j - 1) * w + i] : 0;
            top[i] = j + 0.5 - (a1 - 127.5) / Math.max(1, a1 - a0);
            if (i0 < 0) i0 = i;
            i1 = i;
            break;
          }
        }
        for (let j = h - 1; j >= 0; j--) {
          const a0 = data[j * w + i];
          if (a0 > 127) {
            const a1 = j + 1 < h ? data[(j + 1) * w + i] : 0;
            bot[i] = j + 0.5 + (a0 - 127.5) / Math.max(1, a0 - a1);
            break;
          }
        }
      }
      if (i0 < 0) return null;
      const r = Math.max(1, Math.round(2.5 * w / part.meta.bounds.w));
      const smooth = (ys) => {
        for (let i = i0 + 1; i <= i1; i++) if (ys[i] !== ys[i]) ys[i] = ys[i - 1];
        for (let pass = 0; pass < 2; pass++) {
          const sm = new Float32Array(ys);
          for (let i = i0; i <= i1; i++) {
            let sum = 0;
            for (let k = -r; k <= r; k++) sum += ys[Math.max(i0, Math.min(i1, i + k))];
            sm[i] = sum / (2 * r + 1);
          }
          ys.set(sm);
        }
      };
      smooth(top);
      smooth(bot);
      c = { part, top, bot, i0, i1 };
      this.lidCache = [...this.lidCache.filter((e) => this.parts.includes(e.part)), c];
    }
    return c;
  }
  /** Where face_base draws its rest point (x, y) this frame (the FACE_BASE deform). */
  faceRestToLiveInPlace(x, y) {
    const face = this.partMap.get("face_base");
    const b = face ? face.meta.bounds : { x: 0, y: 0, w: 1, h: 1 };
    const u = (x - b.x) / b.w, v = (y - b.y) / b.h;
    evalCubicWarpDeltaInto(u, v, this.faceWarpDx, this.faceWarpDy, this.warpOut);
    const chinLock = 1 - Math.pow(Math.max(0, (v - 0.58) / 0.42), 1.5) * 0.68;
    const role = this.skullRole;
    this.skullRole = PartRole.FACE_BASE;
    this.applyHeadTransformInPlace(x + this.warpOut[0], y + this.warpOut[1], 0.42 * chinLock, 0.36 * chinLock, 0.055);
    this.skullRole = role;
  }
  faceProfileFor(manifest) {
    if (!this.skull.active) return null;
    const part = this.parts.find((p) => p.role === PartRole.FACE_BASE && p.alpha);
    if (!part?.alpha) return null;
    const c = this.faceProfileCache;
    if (c && c.part === part && c.span === this.poseSpan) return c.profile;
    const yaw = this.fAx * this.fHead9AxisParallaxScale;
    const pitch = this.fAy * this.fHead9AxisParallaxScale;
    this.skull.prepare(manifest, this.poseSpan, 0, 0);
    const profile = this.skull.buildProfile(part.alpha, part.meta.bounds);
    this.skull.prepare(manifest, this.poseSpan, yaw, pitch);
    this.faceProfileCache = { part, span: this.poseSpan, profile };
    return profile;
  }
  /** Projects the painted nose tip the same way the nose part is deformed. */
  setNoseUniforms(manifest) {
    const gl = this.gl;
    if (this.noseRest?.manifest !== manifest) {
      const nose = manifest.parts.find((p) => p.id === "nose");
      this.noseRest = nose ? { manifest, x: nose.bounds.x + nose.bounds.w / 2, y: nose.bounds.y + nose.bounds.h * 0.6 } : { manifest, x: NaN, y: NaN };
    }
    const rest = this.noseRest;
    if (!Number.isFinite(rest.x)) {
      gl.uniform3f(this.uNose, 0, 0, 0);
      return;
    }
    const role = this.skullRole;
    this.skullRole = PartRole.NOSE;
    this.applyHeadTransformInPlace(
      rest.x,
      rest.y + computeNoseSneerTipLiftY(this.fNoseSneer),
      0.88,
      0.78,
      0.04,
      true
    );
    this.skullRole = role;
    let noseX = this.tmpX;
    let noseY = this.tmpY;
    let noseSpan = this.poseSpan;
    if (this.body6Dof.active) {
      const scale = projectBody6DofPoint(this.body6Dof, noseX, noseY, this.body6DofOut, 1);
      noseX = this.body6DofOut[0];
      noseY = this.body6DofOut[1];
      noseSpan *= scale;
    }
    const angle = this.skull.eyeAngle + Math.atan2(this.fSinHeadRoll, this.fCosHeadRoll);
    gl.uniform3f(this.uNose, noseX, noseY, noseSpan);
    gl.uniform2f(this.uNoseAxis, Math.cos(angle), Math.sin(angle));
  }
  relaxHairInPlace(restY) {
    if (!this.poseSpan) return;
    const below = Math.max(0, restY - this.fNeckBase0Y);
    const weight = Math.min(1, below / (2 * this.poseSpan));
    this.tmpX += below * this.fSinHeadRoll * weight * 0.58;
    this.tmpY += below * (1 - this.fCosHeadRoll) * weight * 0.58;
  }
  applyHairTransformInPlace(x, y, rootWeight, depthX, depthY, perspective) {
    this.applyHeadTransformInPlace(
      x,
      y,
      depthX + (CROWN_DEPTH_X - depthX) * rootWeight,
      depthY + (CROWN_DEPTH_Y - depthY) * rootWeight,
      perspective + (CROWN_PERSPECTIVE - perspective) * rootWeight
    );
  }
  applyNeckDeformInPlace(xIn, yIn) {
    const neckT = Math.max(0, Math.min(1.4, (this.fNeckCollarY - yIn) / this.fNeckSpan));
    if (neckT <= 1e-4) {
      this.evalBodyPointInPlace(xIn, yIn, 1, true);
      return;
    }
    const clampedT = neckT < 1 ? neckT : 1;
    const smoothW = clampedT * clampedT * (3 - 2 * clampedT);
    const overTab = neckT > 1 ? neckT - 1 : 0;
    let lx = xIn - this.fNeckBase0X;
    let ly = yIn - this.fNeckBase0Y;
    lx *= 1 - overTab * (0.14 + Math.abs(this.fAx) * 0.16);
    ly *= 1 + this.fAy * 0.14 * clampedT;
    lx += this.fNeckFollowX * smoothW;
    const localBend = this.fNeckRoll * smoothW + this.fAzRad * 0.36 * overTab;
    this.rotate2DInPlace(lx, ly, 0, 0, localBend);
    const bxLocal = this.tmpX;
    const byLocal = this.tmpY;
    this.rotate2DInPlace(bxLocal, byLocal, 0, 0, this.fLiveBodyRollAtNeck * (1 - this.fNeckUpright * smoothW));
    this.tmpX += this.fLiveNeckBaseX;
    this.tmpY += this.fLiveNeckBaseY + this.fNeckPitchY * smoothW;
    if (this.skull.active && !this.neckJoin) {
      const overlap = Math.max(0, Math.min(1, (this.fNeckCollarY - yIn) / (this.poseSpan * 0.72)));
      const bend = Math.abs(this.fAx) * 0.1 + Math.max(0, this.fAy) * 0.24 + Math.abs(this.fAzRad) * 0.09;
      this.tmpX += overlap * this.fAx * this.poseSpan * 0.115;
      this.tmpY -= overlap * bend * this.poseSpan;
    }
    if (this.fCollarPinned && smoothW < 1) {
      const nx = this.tmpX, ny = this.tmpY;
      this.evalBodyPointInPlace(xIn, yIn, 1, true);
      this.tmpX += (nx - this.tmpX) * smoothW;
      this.tmpY += (ny - this.tmpY) * smoothW;
    }
  }
  /**
   * Computes all frame-constant FK pivots, expression scalars, and shared 4x4 Bezier warp grids
   * ONCE per frame instead of 117x per frame — zero closures, zero allocations.
   */
  prepareFrameKinematics(p, manifest, anchors, timeSec, active9Axis) {
    const W = manifest.canvasWidth;
    const H = manifest.canvasHeight;
    this.fHead9AxisActive = active9Axis;
    this.fHead9AxisParallaxScale = active9Axis && manifest.head9Axis && this.hasBoundHead9AxisGrids ? manifest.head9Axis.parallaxScale : 1;
    this.fTimeSec = timeSec;
    this.fAx = p.ParamAngleX / 30;
    this.fAy = p.ParamAngleY / 30;
    if (active9Axis) {
      for (let gi = 0; gi < this.head9AxisGroups.length; gi++) {
        const group = this.head9AxisGroups[gi];
        group.active = interpolateHead9AxisGridInto(
          group.gridSet,
          this.fAx,
          this.fAy,
          group.liveDx,
          group.liveDy
        );
      }
    } else {
      for (let gi = 0; gi < this.head9AxisGroups.length; gi++) {
        this.head9AxisGroups[gi].active = false;
      }
    }
    this.fAzRad = p.ParamAngleZ * Math.PI / 180;
    this.fBx = p.ParamBodyAngleX / 15;
    this.fBy = p.ParamBodyAngleY / 10;
    this.fBzRad = p.ParamBodyAngleZ * Math.PI / 180;
    this.fBreath = p.ParamBreath;
    this.fBodyPivotX = W * 0.5;
    this.fBodyPivotY = H * 0.88;
    this.fNeckBase0X = anchors.neckBase0X;
    this.fNeckBase0Y = anchors.neckBase0Y;
    const collarTop = this.renderConfig.collarTop;
    this.fCollarPinned = collarTop !== void 0;
    this.fLashBend = this.renderConfig.lashBend === true;
    this.fMouthLine = this.renderConfig.mouthLine === true;
    this.fChestTopY = anchors.neckBase0Y + 8;
    this.fNeckCollarY = collarTop !== void 0 ? collarTop * H : this.fChestTopY;
    this.fHeadBase0X = anchors.headBase0X;
    this.fHeadBase0Y = anchors.headBase0Y;
    this.fNeckSpan = Math.max(24, this.fNeckCollarY - this.fHeadBase0Y);
    this.fUpperSpan = Math.max(1, this.fBodyPivotY - this.fHeadBase0Y);
    prepareBody6DofFrame(
      this.body6Dof,
      p.ParamBodyPosX,
      p.ParamBodyPosY,
      p.ParamBodyPosZ,
      W,
      H,
      this.fBodyPivotX,
      this.fBodyPivotY,
      this.fNeckBase0Y,
      this.fUpperSpan
    );
    this.poseSpan = manifest.faceTurn ? Math.max(40, Math.min(120, Math.hypot(
      manifest.eyeLCenter[0] - manifest.eyeRCenter[0],
      manifest.eyeLCenter[1] - manifest.eyeRCenter[1]
    ))) : 0;
    this.neckJoin = manifest.faceTurn?.neckJoin;
    const skullAx = this.fAx * this.fHead9AxisParallaxScale;
    const skullAy = this.fAy * this.fHead9AxisParallaxScale;
    this.skull.prepare(manifest, this.poseSpan, skullAx, skullAy);
    this.skull.profile = this.faceProfileFor(manifest);
    this.shoulderLift = this.poseSpan * 0.06 * this.fAy * (1 - 0.65 * Math.min(1, Math.abs(this.fBy)));
    this.skull.pivotU = this.poseSpan ? 0.075 * skullAx : 0;
    this.shoulderSlope = this.fAzRad * 0.135 * (1 - Math.min(1, Math.abs(this.fBzRad) * 4));
    this.evalBodyPointInPlace(this.fNeckBase0X, this.fNeckBase0Y, 1, true);
    this.fLiveNeckBaseX = this.tmpX;
    this.fLiveNeckBaseY = this.tmpY;
    const neckBaseUWRaw = (this.fBodyPivotY - this.fNeckBase0Y) / this.fUpperSpan;
    const neckBaseUW = neckBaseUWRaw < 0 ? 0 : neckBaseUWRaw > 1.05 ? 1.05 : neckBaseUWRaw;
    const neckRollW = 0.32 + 0.68 * neckBaseUW;
    this.fLiveBodyRollAtNeck = this.fBzRad * 0.52 * (neckRollW < 1 ? neckRollW : 1) * (this.poseSpan ? BODY_ROLL_SWING : 1);
    this.fNeckUpright = this.poseSpan ? 1 : 0;
    const bodyRollAtHead = this.fLiveBodyRollAtNeck * (1 - this.fNeckUpright);
    this.fNeckRoll = this.fAzRad * 0.32;
    this.fNeckFollowX = this.fAx * (this.skull.active ? this.poseSpan * 0.035 : 6.5);
    this.skull.neckU = this.poseSpan ? this.fNeckFollowX / this.poseSpan : 0;
    const neckLenScale = 1 + this.fAy * (this.skull.active ? 0.08 : 0.14);
    const neckVecX = this.fHeadBase0X - this.fNeckBase0X + this.fNeckFollowX;
    const neckVecY = (this.fHeadBase0Y - this.fNeckBase0Y) * neckLenScale;
    this.skull.neckV = this.poseSpan ? ((this.fHeadBase0Y - this.fNeckBase0Y) * (neckLenScale - 1) - this.shoulderLift) / this.poseSpan : 0;
    this.rotate2DInPlace(
      this.fLiveNeckBaseX + neckVecX,
      this.fLiveNeckBaseY + neckVecY,
      this.fLiveNeckBaseX,
      this.fLiveNeckBaseY,
      bodyRollAtHead + this.fNeckRoll
    );
    this.fNeckPitchY = this.poseSpan * BODY_PITCH_NECK * this.fBy;
    this.fLiveHeadPivotX = this.tmpX;
    this.fLiveHeadPivotY = this.tmpY + this.fNeckPitchY;
    const totalHeadRoll = bodyRollAtHead + this.fAzRad * (this.poseSpan ? 0.65 : 0.78);
    this.fCosHeadRoll = Math.cos(totalHeadRoll);
    this.fSinHeadRoll = Math.sin(totalHeadRoll);
    this.fOpenL = Math.max(0, Math.min(1.25, p.ParamEyeLOpen));
    this.fOpenR = Math.max(0, Math.min(1.25, p.ParamEyeROpen));
    this.fSmileL = Math.max(0, Math.min(1, p.ParamEyeLSmile));
    this.fSmileR = Math.max(0, Math.min(1, p.ParamEyeRSmile));
    this.fEyeGazeLX = resolveSideEyeGaze(p.ParamEyeBallX, p.ParamEyeBallDiffX, true);
    this.fEyeGazeLY = resolveSideEyeGaze(p.ParamEyeBallY, p.ParamEyeBallDiffY, true);
    this.fEyeGazeRX = resolveSideEyeGaze(p.ParamEyeBallX, p.ParamEyeBallDiffX, false);
    this.fEyeGazeRY = resolveSideEyeGaze(p.ParamEyeBallY, p.ParamEyeBallDiffY, false);
    this.fStarry = Math.max(0, Math.min(1, p.ParamEyeStarry));
    this.fMouthTongueOut = Number.isFinite(p.ParamMouthTongueOut) ? Math.max(0, Math.min(1, p.ParamMouthTongueOut)) : 0;
    const tongueMouthFloor = computeTongueMouthOpenFloor(this.fMouthTongueOut);
    this.fMouthOpen = Math.max(Math.max(0, Math.min(1, p.ParamMouthOpenY)), tongueMouthFloor);
    this.fMouthForm = Math.max(-1, Math.min(1, p.ParamMouthForm));
    this.fMouthFunnel = Math.max(0, Math.min(1, p.ParamMouthFunnel));
    this.fMouthPucker = Math.max(0, Math.min(1, p.ParamMouthPucker));
    this.fMouthX = Math.max(-1, Math.min(1, p.ParamMouthX));
    this.fMouthPress = Number.isFinite(p.ParamMouthPress) ? Math.max(0, Math.min(1, p.ParamMouthPress)) : 0;
    this.fMouthShrug = Number.isFinite(p.ParamMouthShrug) ? Math.max(0, Math.min(1, p.ParamMouthShrug)) : 0;
    this.fMouthUpperUp = Number.isFinite(p.ParamMouthUpperUp) ? Math.max(0, Math.min(1, p.ParamMouthUpperUp)) : 0;
    this.fMouthLowerDown = Number.isFinite(p.ParamMouthLowerDown) ? Math.max(0, Math.min(1, p.ParamMouthLowerDown)) : 0;
    this.fNoseSneer = Number.isFinite(p.ParamNoseSneer) ? Math.max(0, Math.min(1, p.ParamNoseSneer)) : 0;
    this.fCheekPuff = Math.max(0, Math.min(1, p.ParamCheekPuff));
    this.fHasVisibleDedicatedTongueOut = hasVisibleDedicatedTongueOutPart(this.mouthTongueOutParts);
    this.fSmileClosedL = this.fSmileL > 0.76 && this.fOpenL < 0.45 ? (this.fSmileL - 0.76) / 0.24 : 0;
    this.fSmileClosedR = this.fSmileR > 0.76 && this.fOpenR < 0.45 ? (this.fSmileR - 0.76) / 0.24 : 0;
    this.fClosedFactorL = Math.max(this.fOpenL < 0.32 ? (0.32 - this.fOpenL) / 0.32 : 0, this.fSmileClosedL);
    this.fClosedFactorR = Math.max(this.fOpenR < 0.32 ? (0.32 - this.fOpenR) / 0.32 : 0, this.fSmileClosedR);
    const openT = smoothstep013(0.1, 0.16, this.fMouthOpen);
    this.fOpenAlpha = openT;
    this.fClosedMouthAlpha = 1 - openT;
    const poutDriver = Math.max(this.fMouthPucker, this.fMouthFunnel);
    this.fPoutBlend = smoothstep013(0.36, 0.5, poutDriver) * computeTonguePoutDamping(this.fMouthTongueOut);
    this.fHasDrawnMouthCavity = hasDrawnMouthCavityPart(
      this.mouthCavityParts,
      this.fOpenAlpha,
      this.fPoutBlend
    );
    this.fMouthScaleX = 0.86 + this.fMouthForm * 0.28 - this.fMouthFunnel * 0.32 - this.fMouthPucker * 0.38 - this.fMouthPress * 0.14 - this.fMouthShrug * 0.1 + this.fMouthUpperUp * 0.08 + this.fMouthLowerDown * 0.06;
    this.fMouthScaleY = computeFineMouthScaleY(
      this.fMouthOpen,
      this.fMouthFunnel,
      this.fMouthPucker,
      this.fMouthPress,
      this.fMouthUpperUp,
      this.fMouthLowerDown
    );
    this.fMouthShiftX = this.fMouthX * 7.5;
    this.fTailTravelActive = Math.abs(p.ParamTailSway) > 2e-3;
    const bust = manifest.bust;
    const bustX = p.ParamBustX || 0;
    const bustY = p.ParamBustY || 0;
    if (bust && bust.amount > 0 && Math.abs(bustX) + Math.abs(bustY) > 1e-4) {
      const amt = Math.min(1.5, bust.amount);
      this.fBustActive = true;
      this.fBustLX = bust.left[0];
      this.fBustLY = bust.left[1];
      this.fBustRX = bust.right[0];
      this.fBustRY = bust.right[1];
      this.fBustRx = bust.radius[0];
      this.fBustRy = bust.radius[1];
      this.fBustInvRx = 1 / bust.radius[0];
      this.fBustInvRy = 1 / bust.radius[1];
      this.fBustDX = bustX * bust.radius[0] * 0.2 * amt;
      this.fBustDY = bustY * bust.radius[1] * 0.26 * amt;
      this.fBustSquash = bustY * 0.09 * amt;
    } else {
      this.fBustActive = false;
    }
    this.faceWarpDx.fill(0);
    this.faceWarpDy.fill(0);
    const puffX = this.fCheekPuff * 12;
    const jawDrop = this.fMouthOpen * 5.8 + this.fMouthLowerDown * 2.4 - this.fMouthShrug * 2.2;
    const midFaceLift = this.fNoseSneer > 0 || this.fMouthUpperUp > 0 ? -(this.fNoseSneer * 2 + this.fMouthUpperUp * 1.1) : 0;
    const turnCheek = this.skull.active ? 0 : this.fAx * 6.2 * this.fHead9AxisParallaxScale;
    this.faceWarpDx[8] = -puffX + turnCheek * 0.65;
    this.faceWarpDx[9] = -puffX * 0.3 + turnCheek;
    this.faceWarpDx[10] = puffX * 0.3 + turnCheek;
    this.faceWarpDx[11] = puffX + turnCheek * 0.65;
    this.faceWarpDy[8] = this.fCheekPuff * 2.5;
    this.faceWarpDy[9] = midFaceLift;
    this.faceWarpDy[10] = midFaceLift;
    this.faceWarpDy[11] = this.fCheekPuff * 2.5;
    this.faceWarpDx[12] = -puffX * 0.4 + turnCheek * 0.22;
    this.faceWarpDx[13] = turnCheek * 0.18;
    this.faceWarpDx[14] = turnCheek * 0.18;
    this.faceWarpDx[15] = puffX * 0.4 + turnCheek * 0.22;
    this.faceWarpDy[13] = jawDrop;
    this.faceWarpDy[14] = jawDrop;
    this.backHairWarpDx.fill(0);
    this.backHairWarpDy.fill(0);
    const s1 = p.ParamHairBack1 * 19;
    const s2 = p.ParamHairBack2 * 36;
    const breathSpread = this.fBreath * 5.2;
    for (let c = 0; c < 4; c++) {
      const side = (c - 1.5) / 1.5;
      this.backHairWarpDx[4 + c] = s1 * 0.5;
      this.backHairWarpDx[8 + c] = s1 * 0.95 + side * breathSpread * 0.5;
      this.backHairWarpDx[12 + c] = s2 + side * breathSpread;
      this.backHairWarpDy[8 + c] = -Math.abs(s1) * 0.14;
      this.backHairWarpDy[12 + c] = -Math.abs(s2) * 0.19;
    }
    this.skirtWarpDx.fill(0);
    this.skirtWarpDy.fill(0);
    const sway1 = p.ParamSkirtSway * 16;
    const sway2 = p.ParamSkirtSway * 34;
    const flare = Math.abs(p.ParamSkirtSway) * 15 + this.fBreath * 4;
    for (let c = 0; c < 4; c++) {
      const side = (c - 1.5) / 1.5;
      this.skirtWarpDx[4 + c] = sway1 * 0.45 + side * flare * 0.25;
      this.skirtWarpDx[8 + c] = sway1 * 0.95 + side * flare * 0.65;
      this.skirtWarpDx[12 + c] = sway2 + side * flare;
      this.skirtWarpDy[8 + c] = -Math.abs(sway1) * 0.12 - side * p.ParamSkirtSway * 3.5;
      this.skirtWarpDy[12 + c] = -Math.abs(sway2) * 0.18 - side * p.ParamSkirtSway * 6;
    }
  }
  gripTarget = new Float32Array(2);
  gripSelf = new Float32Array(2);
  /**
   * Rig-declared grip bindings (`grip: { part, at }`): after every part has been deformed this
   * frame, pull each gripping part so its `at` point lands exactly where the same rest-pose point
   * of the target part now is (e.g. a hand holding up a skirt follows the skirt sway).
   */
  applyGripBindings() {
    for (let i = 0; i < this.parts.length; i++) {
      const part = this.parts[i];
      const grip = part.meta.grip;
      if (!grip || !part.meta.visible) continue;
      const target = this.partMap.get(grip.part);
      if (!target || !target.meta.visible) continue;
      const [gx, gy] = grip.at;
      sampleGridInto(target.grid, gx, gy, this.gripTarget);
      sampleGridInto(part.grid, gx, gy, this.gripSelf);
      applyGripOffsetInPlace(
        part.deformedPositions,
        part.basePositions,
        part.rootX,
        part.rootY,
        gx,
        gy,
        this.gripTarget[0] - this.gripSelf[0],
        this.gripTarget[1] - this.gripSelf[1]
      );
      part.bufferDirty = true;
    }
  }
  deformPart(part, p, anchors) {
    const role = part.role;
    const base = part.basePositions;
    const dst = part.deformedPositions;
    const uvs = part.uvs;
    const b = part.meta.bounds;
    this.skullRole = role;
    const ax = this.skull.active ? 0 : this.fAx;
    const axParallax = ax * this.fHead9AxisParallaxScale;
    const ay = this.fAy;
    const bx = this.fBx;
    const bzRad = this.fBzRad;
    const breath = this.fBreath;
    const openL = this.fOpenL;
    const openR = this.fOpenR;
    const smileL = this.fSmileL;
    const smileR = this.fSmileR;
    const starry = this.fStarry;
    const mouthOpen = this.fMouthOpen;
    const mouthForm = this.fMouthForm;
    const mouthFunnel = this.fMouthFunnel;
    const mouthPucker = this.fMouthPucker;
    const mouthX = this.fMouthX;
    const mouthPress = this.fMouthPress;
    const mouthShrug = this.fMouthShrug;
    const mouthUpperUp = this.fMouthUpperUp;
    const mouthLowerDown = this.fMouthLowerDown;
    const noseSneer = this.fNoseSneer;
    const cheekPuff = this.fCheekPuff;
    const timeSec = this.fTimeSec;
    let opacity = part.meta.opacity;
    let ledGlow = 0;
    let cheekBlush = 0;
    let sparkleBoost = 0;
    const isLeftPart = part.sideSign >= 0;
    const eyeBallX = isLeftPart ? this.fEyeGazeLX : this.fEyeGazeRX;
    const eyeBallY = isLeftPart ? this.fEyeGazeLY : this.fEyeGazeRY;
    const lashBends = this.fLashBend && this.lidEdges(isLeftPart) !== null;
    const eyeClosedF = lashBends ? isLeftPart ? this.fSmileClosedL : this.fSmileClosedR : isLeftPart ? this.fClosedFactorL : this.fClosedFactorR;
    const frame = this.expression;
    const mouthLayer = isExpressionMouthRole(role);
    const lidLayer = isExpressionLidRole(role, lashBends);
    const isFallbackTongue = !this.fHasVisibleDedicatedTongueOut && (role === PartRole.MOUTH_TONGUE || role === PartRole.MOUTH_CAVITY && isCavityTonguePartId(part.meta.id));
    if (role === PartRole.EYE_CLOSED) {
      opacity = computeClosedEyeOpacity(part.meta.opacity, eyeClosedF);
    } else if (role === PartRole.EYE_SCLERA || role === PartRole.EYE_IRIS || role === PartRole.EYE_PUPIL || role === PartRole.EYE_HIGHLIGHT_MAIN || role === PartRole.EYE_HIGHLIGHT_SUB || role === PartRole.EYE_LASHES_UPPER || role === PartRole.EYE_LASHES_LOWER || role === PartRole.EYE_GENERIC) {
      const eyeOpenVal = isLeftPart ? openL : openR;
      const bentUpper = lashBends && role === PartRole.EYE_LASHES_UPPER;
      const closedF = lashBends && role === PartRole.EYE_LASHES_LOWER ? isLeftPart ? this.fClosedFactorL : this.fClosedFactorR : eyeClosedF;
      const closeFade = eyeOpenVal < 0.16 && !bentUpper ? Math.max(0, (eyeOpenVal - 0.04) / 0.12) : 1;
      opacity *= Math.max(0, 1 - closedF * 1.15) * closeFade;
    } else if (role === PartRole.EYE_STARRY) {
      const eyeOpenVal = isLeftPart ? openL : openR;
      opacity = computeStarryEyeOpacity(part.meta.opacity, starry, eyeClosedF, eyeOpenVal);
    } else if (role === PartRole.EYE_CREASE) {
      opacity *= Math.max(0.28, 1 - eyeClosedF * 0.7);
    }
    if (role === PartRole.MOUTH_CLOSED) {
      opacity *= this.fClosedMouthAlpha;
    } else if (role === PartRole.MOUTH_POUT) {
      opacity *= this.fOpenAlpha * this.fPoutBlend;
    } else if (role === PartRole.MOUTH_CAVITY) {
      if (isCavityTonguePartId(part.meta.id)) {
        opacity = computeInnerTongueOpacity(
          part.meta.opacity * computeMouthPressOpacityScale(mouthPress),
          this.fOpenAlpha,
          this.fPoutBlend,
          this.fMouthTongueOut,
          this.fHasVisibleDedicatedTongueOut,
          Boolean(part.meta.clipBy),
          this.fHasDrawnMouthCavity
        );
      } else {
        const pressAlpha = part.meta.id.startsWith("mouth_lip_open") ? 1 : computeMouthPressOpacityScale(mouthPress);
        opacity *= this.fOpenAlpha * (1 - this.fPoutBlend) * pressAlpha;
      }
    } else if (role === PartRole.MOUTH_TONGUE) {
      opacity = computeInnerTongueOpacity(
        part.meta.opacity * computeMouthPressOpacityScale(mouthPress),
        this.fOpenAlpha,
        this.fPoutBlend,
        this.fMouthTongueOut,
        this.fHasVisibleDedicatedTongueOut,
        Boolean(part.meta.clipBy),
        this.fHasDrawnMouthCavity
      );
    } else if (role === PartRole.MOUTH_TONGUE_OUT) {
      opacity = computeTongueOutPartOpacity(
        part.meta.opacity,
        this.fMouthTongueOut,
        this.fOpenAlpha
      );
    } else if (role === PartRole.MOUTH_TEETH) {
      opacity *= this.fOpenAlpha * (1 - this.fPoutBlend) * computeMouthTeethOpacityFactor(mouthPucker, mouthFunnel, mouthPress, mouthUpperUp);
    } else if (role === PartRole.MOUTH_GENERIC) {
      opacity *= Math.max(0.15, this.fOpenAlpha) * computeMouthPressOpacityScale(mouthPress);
    }
    if (part.isGlowOverlay) {
      const g = Math.max(0, p.ParamCatEarGlow);
      const shimmer = g > 0.12 ? 0.07 * Math.sin(timeSec * 3.1 + part.glowPhase) : 0;
      opacity *= Math.max(0, Math.min(1, g + shimmer * 0.5));
      ledGlow = Math.max(0, (g - 0.35) * 1.1 + shimmer);
    } else if (role === PartRole.CAT_EAR) {
      const hasPairedGlow = Boolean(this.partMap.get(`${part.meta.id}_glow`)?.isGlowOverlay);
      ledGlow = hasPairedGlow ? 0 : Math.max(0, (p.ParamCatEarGlow - 0.45) * 0.95);
    }
    if (role === PartRole.BUTTERFLY) {
      sparkleBoost = 0.25 + (smileL + smileR) * 0.2 + Math.abs(p.ParamCatEarBounce) * 0.35;
    }
    if (role === PartRole.FACE_BASE) {
      const hasDedicatedBlush = this.partMap.has("blush_L") || this.partMap.has("blush_R");
      cheekBlush = hasDedicatedBlush ? 0 : Math.max(0, p.ParamCheek);
    }
    if (role === PartRole.BLUSH) {
      opacity *= Math.max(0.15, Math.min(0.88, 0.2 + p.ParamCheek * 0.68));
    }
    if (role === PartRole.EYE_HIGHLIGHT_MAIN || role === PartRole.EYE_HIGHLIGHT_SUB || role === PartRole.EYE_STARRY) {
      sparkleBoost = 0.7 + (smileL + smileR) * 0.35 + starry * 0.45;
    } else if (part.isIrisGlow) {
      sparkleBoost = 0.42 + (smileL + smileR) * 0.25 + starry * 0.35;
    } else if (part.isTailGlow) {
      sparkleBoost = 0.22 + Math.abs(p.ParamTailSway) * 0.25;
    }
    if (role === PartRole.NECK_SHADOW && !this.fCollarPinned) {
      opacity *= Math.max(0.35, Math.min(1, 0.72 - ay * 0.35));
    }
    if (part.meta.angleOpacity) {
      opacity *= evaluateAngleOpacity(
        part.meta.angleOpacity,
        p.ParamAngleX,
        p.ParamAngleY,
        this.fHead9AxisActive
      );
    }
    const rootX = part.rootX;
    const rootY = part.rootY;
    const boxCx = b.x + b.w * 0.5;
    const boxCy = b.y + b.h * 0.5;
    const strandLag = part.hashPhase * 0.14;
    const pScale = part.meta.physicsScale ?? 1;
    const tailSpine = anchors.tailSpine;
    const isLeftArm = part.sideSign >= 0;
    const armShX = isLeftArm ? anchors.hasArmL ? anchors.armLRootX : rootX : anchors.hasArmR ? anchors.armRRootX : rootX;
    const armShY = isLeftArm ? anchors.hasArmL ? anchors.armLRootY : rootY : anchors.hasArmR ? anchors.armRRootY : rootY;
    const armTopY = isLeftArm ? anchors.hasArmL ? anchors.armLTopY : b.y : anchors.hasArmR ? anchors.armRTopY : b.y;
    const armH = isLeftArm ? anchors.hasArmL ? anchors.armLH : Math.max(1, b.h) : anchors.hasArmR ? anchors.armRH : Math.max(1, b.h);
    const sideParentRootX = isLeftPart ? anchors.hasSideHairL ? anchors.sideHairLRootX : rootX : anchors.hasSideHairR ? anchors.sideHairRRootX : rootX;
    const sideParentRootY = isLeftPart ? anchors.hasSideHairL ? anchors.sideHairLRootY : rootY : anchors.hasSideHairR ? anchors.sideHairRRootY : rootY;
    const hasSideParent = isLeftPart ? anchors.hasSideHairL : anchors.hasSideHairR;
    const sideParentTopY = isLeftPart ? anchors.hasSideHairL ? anchors.sideHairLTopY : b.y : anchors.hasSideHairR ? anchors.sideHairRTopY : b.y;
    const sideParentH = isLeftPart ? anchors.hasSideHairL ? anchors.sideHairLH : Math.max(1, b.h) : anchors.hasSideHairR ? anchors.sideHairRH : Math.max(1, b.h);
    const finRootX = role === PartRole.HEAD_FIN ? isLeftPart ? anchors.hasHeadFinL ? anchors.headFinLRootX : rootX : anchors.hasHeadFinR ? anchors.headFinRRootX : rootX : rootX;
    const finRootY = role === PartRole.HEAD_FIN ? isLeftPart ? anchors.hasHeadFinL ? anchors.headFinLRootY : rootY : anchors.hasHeadFinR ? anchors.headFinRRootY : rootY : rootY;
    const hdRootX = !part.isBowHead && anchors.hasHeaddressBase ? anchors.headdressRootX : rootX;
    const hdRootY = !part.isBowHead && anchors.hasHeaddressBase ? anchors.headdressRootY : rootY;
    const bustSoft = this.fBustActive && part.bustMode === 1 /* SOFT */;
    let bustRigidDx = 0;
    let bustRigidDy = 0;
    if (this.fBustActive && part.bustMode === 2 /* RIGID */) {
      this.applyBustFieldInPlace(part.bustAnchorX, part.bustAnchorY);
      bustRigidDx = (this.tmpX - part.bustAnchorX) * 0.8;
      bustRigidDy = (this.tmpY - part.bustAnchorY) * 0.8;
    }
    const h9Group = this.fHead9AxisActive && part.head9AxisGroupIndex >= 0 ? this.head9AxisGroups[part.head9AxisGroupIndex] : null;
    const h9GroupActive = h9Group !== null && h9Group.active;
    const h9PartActive = this.fHead9AxisActive && part.head9AxisPartGrid !== null && interpolateHead9AxisGridInto(
      part.head9AxisPartGrid,
      this.fAx,
      this.fAy,
      this.h9PartDx,
      this.h9PartDy
    );
    const hasH9Warp = h9GroupActive || h9PartActive;
    for (let i = 0; i < base.length; i += 2) {
      const bx0 = base[i];
      const by0 = base[i + 1];
      const u = uvs[i];
      const v = uvs[i + 1];
      let x = bx0;
      let y = by0;
      if (bustSoft) {
        this.applyBustFieldInPlace(bx0, by0);
        x = this.tmpX;
        y = this.tmpY;
      } else {
        x += bustRigidDx;
        y += bustRigidDy;
      }
      if (frame && mouthLayer) {
        deformExpressionMouthPoint(
          this.expressionPoint,
          frame,
          role,
          x,
          y,
          u,
          v,
          b.h,
          mouthOpen,
          mouthForm,
          mouthFunnel,
          mouthPucker,
          mouthX,
          mouthPress,
          this.fMouthScaleX,
          this.fMouthScaleY,
          this.fMouthShiftX,
          this.fMouthTongueOut,
          isFallbackTongue
        );
        this.applyHeadTransformInPlace(this.expressionPoint[0], this.expressionPoint[1], 0.76, 0.7, 0.05, true);
        x = this.tmpX;
        y = this.tmpY;
      } else if (frame && lidLayer) {
        deformExpressionLidPoint(
          this.expressionPoint,
          frame,
          role,
          isLeftPart,
          x,
          y,
          u,
          isLeftPart ? openL : openR,
          isLeftPart ? smileL : smileR,
          axParallax,
          anchors.eyeBlinkScale,
          p.ParamLashWiggle
        );
        this.applyHeadTransformInPlace(this.expressionPoint[0], this.expressionPoint[1], 0.73, 0.69, 0.05, true);
        x = this.tmpX;
        y = this.tmpY;
      } else switch (role) {
        case PartRole.BODY_INNER: {
          if (by0 < this.fNeckCollarY) {
            this.applyNeckDeformInPlace(x, y);
            x = this.tmpX;
            y = this.tmpY;
            if (this.neckJoin) {
              const outer = Math.min(1, Math.abs(this.fAzRad) * 4) * Math.max(0, Math.min(1, (Math.abs(bx0 - this.fNeckBase0X) / this.poseSpan - 0.65) / 1.15));
              this.evalBodyPointInPlace(bx0, by0, 1, true);
              x += (this.tmpX - x) * outer;
              y += (this.tmpY - y) * outer;
            }
          } else {
            const chestBell = Math.sin(
              Math.min(1, Math.max(0, (by0 - this.fChestTopY) / 240)) * Math.PI
            );
            x += (u - 0.5) * chestBell * breath * 4.8;
            this.evalBodyPointInPlace(x, y, 1, true);
            x = this.tmpX;
            y = this.tmpY;
          }
          break;
        }
        case PartRole.BODY_GENERIC: {
          if (part.isNeckSubPart && by0 < this.fNeckCollarY) {
            this.applyNeckDeformInPlace(x, y);
            x = this.tmpX;
            y = this.tmpY;
          } else {
            const chestBell = Math.sin(Math.min(1, Math.max(0, v)) * Math.PI);
            x += (u - 0.5) * chestBell * breath * 3.8;
            this.evalBodyPointInPlace(x, y, 1, true);
            x = this.tmpX;
            y = this.tmpY;
          }
          break;
        }
        case PartRole.JACKET_TORSO: {
          const lapelSpread = (u - 0.5) * (breath * 7.8 + Math.abs(bx) * 3.5) * (0.35 + v * 0.65);
          const hemFloat = p.ParamSkirtSway * 7 * v * Math.sqrt(v);
          x += lapelSpread + hemFloat;
          this.evalBodyPointInPlace(x, y, 1.1, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.SKIRT_PLEATED: {
          evalCubicWarpDeltaInto(u, v, this.skirtWarpDx, this.skirtWarpDy, this.warpOut);
          x += this.warpOut[0];
          y += this.warpOut[1];
          this.evalBodyPointInPlace(x, y, 1.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.CLOTH_SWAY: {
          if (anchors.hasSkirtBounds) {
            const su = Math.max(0, Math.min(1, (bx0 - anchors.skirtX) / anchors.skirtW));
            const sv = Math.max(0, Math.min(1, (by0 - anchors.skirtY) / anchors.skirtH));
            evalCubicWarpDeltaInto(su, sv, this.skirtWarpDx, this.skirtWarpDy, this.warpOut);
            const panelMult = part.isSkirtPanel ? 1 + strandLag * 0.35 : 1;
            x += this.warpOut[0] * panelMult * pScale;
            y += this.warpOut[1] * pScale;
            if (part.isBackLayer) {
              const tailSpan = Math.max(1, b.y + b.h - (anchors.skirtY + anchors.skirtH));
              const extraV = Math.max(0, (by0 - (anchors.skirtY + anchors.skirtH)) / tailSpan);
              x += p.ParamSkirtSway * 14 * extraV * pScale;
              y -= Math.abs(p.ParamSkirtSway) * 3.5 * extraV * pScale;
            }
            if (part.isSkirtRibbon) {
              const tipPow = v * Math.sqrt(v);
              x += p.ParamRibbonSway * 10 * tipPow * pScale;
              y -= Math.abs(p.ParamRibbonSway) * 2.5 * tipPow * pScale;
            }
          } else {
            const midW = Math.sin(v * Math.PI * 0.85);
            const tipPow = v * Math.sqrt(v);
            x += (p.ParamSkirtSway * (18 * midW + 26 * tipPow) + p.ParamRibbonSway * 8 * tipPow) * pScale;
            y -= Math.abs(p.ParamSkirtSway) * 5.2 * tipPow * pScale;
          }
          const depthScale = part.isBackLayer ? 0.94 : 1.05;
          this.evalBodyPointInPlace(x, y, depthScale, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.STRAP: {
          const isLeft = part.sideSign >= 0;
          const tipPow = Math.pow(v, 1.55);
          x += (p.ParamRibbonSway * 22 * tipPow + (isLeft ? 1 : -1) * breath * 2.2 * tipPow) * pScale;
          y -= Math.abs(p.ParamRibbonSway) * 4.5 * tipPow * pScale;
          this.rotate2DInPlace(x, y, rootX, rootY, -p.ParamRibbonSway * 0.05 * pScale);
          this.evalBodyPointInPlace(this.tmpX, this.tmpY, 1.14, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.HIP_POUCH: {
          const pouchWeight = Math.min(1, v / 0.42);
          const ribbonExtra = Math.pow(Math.max(0, (v - 0.32) / 0.68), 1.45);
          x += p.ParamSkirtSway * 14 * pouchWeight + p.ParamRibbonSway * 32 * ribbonExtra;
          y -= Math.abs(p.ParamRibbonSway) * 5.5 * ribbonExtra;
          this.rotate2DInPlace(
            x,
            y,
            rootX,
            rootY,
            -(p.ParamSkirtSway * 0.03 + p.ParamRibbonSway * 0.04)
          );
          this.evalBodyPointInPlace(this.tmpX, this.tmpY, 1.12, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.WAIST_RIBBON: {
          const midW = Math.sin(v * Math.PI * 0.85);
          const tipPow = Math.pow(Math.max(0, (v - 0.16) / 0.84), 1.45);
          x += (p.ParamSkirtSway * 16 * midW + p.ParamRibbonSway * 38 * tipPow + breath * 3 * tipPow) * (1 + strandLag * 0.25);
          y -= Math.abs(p.ParamRibbonSway) * 7.5 * tipPow;
          this.rotate2DInPlace(
            x,
            y,
            rootX,
            rootY,
            -(p.ParamSkirtSway * 0.03 + p.ParamRibbonSway * 0.05)
          );
          this.evalBodyPointInPlace(this.tmpX, this.tmpY, 1.09, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.RIBBON: {
          const tipPow = Math.pow(v, 1.35);
          x += (Math.sin(v * Math.PI) * p.ParamSkirtSway * 10 + p.ParamRibbonSway * 34 * tipPow) * pScale * (1 + strandLag * 0.25);
          y -= Math.abs(p.ParamRibbonSway) * 6.5 * tipPow * pScale;
          this.rotate2DInPlace(x, y, rootX, rootY, -p.ParamRibbonSway * 0.06 * pScale);
          this.evalBodyPointInPlace(this.tmpX, this.tmpY, 0.96, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.TAIL: {
          const proj = (x - tailSpine.rootX) * tailSpine.dirX + (y - tailSpine.rootY) * tailSpine.dirY;
          const s = Math.max(0, Math.min(1, proj / tailSpine.maxProj));
          const wave1 = Math.sin(s * Math.PI * 1.15);
          const sTip = Math.pow(s, 1.55);
          const travelingWave = this.fTailTravelActive ? Math.sin(s * Math.PI * 1.75 - timeSec * 2.1) * (2.6 + Math.abs(p.ParamTailSway) * 5.5) * s : 0;
          const amp1 = (p.ParamTailSway * 22 + bx * 8) * wave1;
          const amp2 = (p.ParamTailSway * 40 - bx * 10) * sTip;
          const dispPerp = amp1 + amp2 + travelingWave;
          const dispSpine = -Math.abs(p.ParamTailSway) * 6.5 * sTip + (breath - 0.5) * 3.5 * s;
          x += tailSpine.perpX * dispPerp + tailSpine.dirX * dispSpine;
          y += tailSpine.perpY * dispPerp + tailSpine.dirY * dispSpine;
          const rotBase = -p.ParamTailSway * 0.14 + bx * 0.06;
          this.rotate2DInPlace(
            x,
            y,
            tailSpine.rootX,
            tailSpine.rootY,
            rotBase * Math.min(1, s * 1.35)
          );
          this.evalBodyPointInPlace(this.tmpX, this.tmpY, 0.92, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.ARM_LIMB: {
          const armParam = isLeftArm ? p.ParamArmL : p.ParamArmR;
          const breathSwing = (breath - 0.5) * 0.048 * (isLeftArm ? -1 : 1);
          const physicsSwing = -p.ParamSkirtSway * 0.058;
          const manualSwing = armParam * 0.25 * (isLeftArm ? -1 : 1);
          const armV = Math.max(0, Math.min(1, (by0 - armTopY) / armH));
          const cuffWeight = Math.pow(armV, 1.65);
          x += p.ParamRibbonSway * 9.5 * cuffWeight;
          this.rotate2DInPlace(x, y, armShX, armShY, breathSwing + physicsSwing + manualSwing);
          const armLocalX = this.tmpX - armShX;
          const armLocalY = this.tmpY - armShY;
          this.evalBodyPointInPlace(armShX, armShY, 1, true);
          const liveShX = this.tmpX;
          const liveShY = this.tmpY;
          const shUwRaw = (this.fBodyPivotY - armShY) / this.fUpperSpan;
          const shUw = shUwRaw < 0 ? 0 : shUwRaw > 1.05 ? 1.05 : shUwRaw;
          const shRollW = 0.32 + 0.68 * shUw;
          const shRoll = bzRad * 0.52 * (shRollW < 1 ? shRollW : 1) * (this.poseSpan ? BODY_ROLL_SWING : 1);
          this.rotate2DInPlace(armLocalX, armLocalY, 0, 0, shRoll);
          x = liveShX + this.tmpX;
          y = liveShY + this.tmpY;
          break;
        }
        case PartRole.LOWER_BODY: {
          this.evalBodyPointInPlace(x, y, 0.98, false);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.CHEST_ACCESSORY: {
          x += (u - 0.5) * breath * 2.8;
          const depthScale = part.isBackLayer ? 0.94 : 1.04;
          this.evalBodyPointInPlace(x, y, depthScale, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.NECK_SHADOW: {
          const jawY = this.fCollarPinned ? this.jawYAt(x) : NaN;
          if (jawY === jawY) {
            const anchorY = jawY - 2;
            this.faceRestToLiveInPlace(x, anchorY);
            const below = y - anchorY;
            x = this.tmpX - below * this.fSinHeadRoll;
            y = this.tmpY + below * this.fCosHeadRoll;
            break;
          }
          this.applyNeckDeformInPlace(x + ax * 4.5, y - ay * 4.5);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.TWINTAIL: {
          const sideSign = isLeftPart ? 1 : -1;
          const useMultiTwin = isLeftPart ? anchors.hasMultiTwintailL : anchors.hasMultiTwintailR;
          const twinRootX = useMultiTwin ? isLeftPart ? anchors.twintailLRootX : anchors.twintailRRootX : rootX;
          const twinRootY = useMultiTwin ? isLeftPart ? anchors.twintailLRootY : anchors.twintailRRootY : rootY;
          const gv = useMultiTwin ? Math.max(
            0,
            Math.min(
              1,
              (by0 - twinRootY) / Math.max(
                1,
                (isLeftPart ? anchors.twintailLBottomY : anchors.twintailRBottomY) - twinRootY
              )
            )
          ) : v;
          const midW = Math.sin(gv * Math.PI * 0.9);
          const tipW = Math.pow(gv, 1.65);
          const asym = (isLeftPart ? 1.06 : 0.94) * (1 + strandLag * 0.25);
          const sway1 = (p.ParamHairBack1 * 22 + p.ParamHairSide1 * 10) * asym * pScale;
          const sway2 = (p.ParamHairBack2 * 48 + p.ParamHairSide2 * 18) * asym * pScale;
          const outwardBreath = sideSign * (breath * 5.5 + Math.abs(p.ParamHairBack2) * 8) * tipW * pScale;
          x += sway1 * midW + sway2 * tipW + outwardBreath;
          y -= Math.abs(sway2) * 0.14 * tipW;
          const gravityCounterRoll = useMultiTwin ? -this.fAzRad * 0.42 * tipW * pScale : 0;
          this.rotate2DInPlace(
            x,
            y,
            twinRootX,
            twinRootY,
            -p.ParamHairBack1 * 0.11 * pScale + gravityCounterRoll
          );
          const parallaxX = -0.34 + axParallax * sideSign * 0.08 + part.hashPhase * 0.03;
          this.applyHeadTransformInPlace(this.tmpX, this.tmpY, parallaxX, -0.22, 0.045);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.BUTTERFLY: {
          const sideSign = isLeftPart ? 1 : -1;
          const flutter = ((smileL + smileR) * 0.5 * 0.1 + p.ParamCatEarBounce * 0.19) * sideSign;
          const wingStretch = 1 + p.ParamCatEarBounce * 0.06;
          x = rootX + (x - rootX) * wingStretch;
          y = rootY + (y - rootY) * (1 + Math.abs(p.ParamCatEarBounce) * 0.04);
          this.rotate2DInPlace(x, y, rootX, rootY, flutter);
          this.applyHeadTransformInPlace(this.tmpX, this.tmpY, -0.22, 0.06, 0.05);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.BACK_HAIR_WARP: {
          if (pScale > 0) {
            evalCubicWarpDeltaInto(u, v, this.backHairWarpDx, this.backHairWarpDy, this.warpOut);
            x += this.warpOut[0] * pScale;
            y += this.warpOut[1] * pScale;
            if (this.skull.active) {
              const free = 1 - (1 - this.skull.strandWeight(bx0, by0)) * Math.min(1, 4 * (Math.abs(p.ParamHairBack1) + Math.abs(p.ParamHairBack2)));
              x = bx0 + (x - bx0) * free;
              y = by0 + (y - by0) * free;
            }
          }
          this.applyHairTransformInPlace(x, y, hairRootWeight(anchors.hairRoots, by0, v), -0.45, -0.32, 0.04);
          this.relaxHairInPlace(by0);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.HAIR_BACK_STRAND: {
          const gv = anchors.hasBackHairBounds ? Math.max(0, Math.min(1, (by0 - anchors.backHairTopY) / anchors.backHairH)) : v;
          const midW = Math.sin(gv * Math.PI * 0.88);
          const tipW = Math.pow(gv, 1.6);
          const phaseScale = 1 + strandLag * 0.55;
          const sway1 = p.ParamHairBack1 * 18 * phaseScale * pScale;
          const sway2 = p.ParamHairBack2 * 36 * phaseScale * pScale;
          const sideSpread = (bx0 - this.fHeadBase0X) / 220 * breath * 5 * tipW * pScale;
          x += sway1 * midW + sway2 * tipW + sideSpread;
          y -= Math.abs(sway2) * 0.15 * tipW;
          if (this.skull.active) {
            const free = 1 - (1 - this.skull.strandWeight(bx0, by0)) * Math.min(1, 4 * (Math.abs(p.ParamHairBack1) + Math.abs(p.ParamHairBack2)));
            x = bx0 + (x - bx0) * free;
            y = by0 + (y - by0) * free;
          }
          this.applyHairTransformInPlace(x, y, hairRootWeight(anchors.hairRoots, by0, gv), -0.45, -0.32, 0.04);
          this.relaxHairInPlace(by0);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.CAT_EAR:
        case PartRole.HEAD_FIN: {
          const sideSign = isLeftPart ? 1 : -1;
          const perk = ((smileL + smileR) * 0.5 * 0.12 + p.ParamCatEarBounce * 0.17) * sideSign;
          const squash = 1 + p.ParamCatEarBounce * 0.055;
          y = finRootY + (y - finRootY) * squash;
          const flex = this.skull.active && role === PartRole.CAT_EAR ? Math.max(0, Math.min(1, (finRootY - by0) / this.poseSpan)) : 1;
          y = by0 + (y - by0) * flex;
          if (this.skull.active && role === PartRole.CAT_EAR) {
            const near = -this.fAx * this.fHead9AxisParallaxScale * sideSign * flex;
            x += (x - finRootX) * near * 0.14;
            y += (y - finRootY) * near * 0.085;
          }
          this.rotate2DInPlace(x, y, finRootX, finRootY, perk * flex);
          x = finRootX + (this.tmpX - finRootX) * (1 + axParallax * sideSign * 0.09);
          y = this.tmpY;
          if (this.skull.active && role === PartRole.CAT_EAR) this.skull.anchorAt(finRootX, finRootY, CAT_EAR_SEAT);
          this.applyHeadTransformInPlace(x, y, -0.14, 0.1, 0.05);
          this.skull.clearAnchor();
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MAID_HEADDRESS: {
          const edgeFlex = Math.pow(Math.abs(u - 0.5) * 2, 1.4);
          if (part.isBowHead) {
            const wingSide = part.sideSign !== 0 ? part.sideSign : u < 0.5 ? -1 : 1;
            x = rootX + (x - rootX) * (1 + p.ParamCatEarBounce * 0.045);
            y += p.ParamCatEarBounce * 2.6 * edgeFlex;
            this.rotate2DInPlace(x, y, rootX, rootY, p.ParamCatEarBounce * 0.08 * wingSide);
          } else {
            y += p.ParamCatEarBounce * 2 * edgeFlex - breath * 1 * (1 - v);
            this.rotate2DInPlace(x, y, hdRootX, hdRootY, p.ParamCatEarBounce * 0.025);
          }
          this.applyHeadTransformInPlace(this.tmpX, this.tmpY, CROWN_DEPTH_X, CROWN_DEPTH_Y, CROWN_PERSPECTIVE);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EAR: {
          const sideSign = isLeftPart ? 1 : -1;
          x = rootX + (x - rootX) * Math.max(0.62, 1 + axParallax * sideSign * 0.2);
          this.applyHeadTransformInPlace(x, y, -0.32, -0.18, 0.04);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.FACE_BASE: {
          evalCubicWarpDeltaInto(u, v, this.faceWarpDx, this.faceWarpDy, this.warpOut);
          x += this.warpOut[0];
          y += this.warpOut[1];
          const chinLock = 1 - Math.pow(Math.max(0, (v - 0.58) / 0.42), 1.5) * 0.68;
          this.applyHeadTransformInPlace(x, y, 0.42 * chinLock, 0.36 * chinLock, 0.055);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.FACE_EXTRA: {
          this.applyHeadTransformInPlace(x, y, 0.45, 0.38, 0.05);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.BLUSH: {
          x += (u - 0.5) * cheekPuff * 4.5;
          y -= noseSneer * 2.4;
          this.applyHeadTransformInPlace(x, y, 0.58, 0.52, 0.052);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.NOSE: {
          computeNoseSneerLocalInPlace(x, y, boxCx, boxCy, noseSneer, this.noseOut);
          this.applyHeadTransformInPlace(this.noseOut[0], this.noseOut[1], 0.88, 0.78, 0.04, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.GLASSES: {
          this.applyHeadTransformInPlace(x, y, 0.84, 0.76, 0.045, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_SCLERA: {
          const open = isLeftPart ? openL : openR;
          const smile = isLeftPart ? smileL : smileR;
          const eyeCy = b.y + b.h * 0.58;
          const lidScaleY = 0.05 + Math.max(0.04, open) * 0.95;
          y = eyeCy + (y - eyeCy) * lidScaleY;
          if (smile > 0.01 && v > 0.5) {
            const arch = evalBezierPath1D(u, 0, 1, 1, 0);
            y -= smile * 4.2 * arch * ((v - 0.5) / 0.5);
          }
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.1);
          this.applyHeadTransformInPlace(x, y, 0.72, 0.68, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_IRIS: {
          const eg = this.eyeGazeForSide(isLeftPart);
          const hasIndependentPupil = isLeftPart ? this.hasIndependentPupilsL : this.hasIndependentPupilsR;
          const open = isLeftPart ? openL : openR;
          const irisScaleY = eyeBallY >= 0 ? eg.irisUpY : eg.irisDownY;
          const jellyX = hasIndependentPupil ? 0.9 : 1.2;
          const jellyY = hasIndependentPupil ? 0.8 : 1;
          const gazeX = eyeBallX * eg.irisX * anchors.eyeGazeScaleX + p.ParamEyeJellyX * jellyX * Math.max(0.55, anchors.eyeGazeScaleX);
          const gazeY = -eyeBallY * irisScaleY * anchors.eyeGazeScaleY + p.ParamEyeJellyY * jellyY * Math.max(0.55, anchors.eyeGazeScaleY);
          const pupilScale = open > 1.02 ? 1 - (open - 1.02) * 0.2 : 1;
          const jellySquashX = hasIndependentPupil ? 1 + p.ParamEyeJellyX * 0.032 - p.ParamEyeJellyY * 0.024 : 1 + p.ParamEyeJellyX * 0.038 - p.ParamEyeJellyY * 0.028;
          const jellySquashY = hasIndependentPupil ? 1 - p.ParamEyeJellyX * 0.024 + p.ParamEyeJellyY * 0.036 : 1 - p.ParamEyeJellyX * 0.028 + p.ParamEyeJellyY * 0.042;
          x = boxCx + (x - boxCx) * pupilScale * jellySquashX + gazeX;
          y = boxCy + (y - boxCy) * pupilScale * jellySquashY + gazeY;
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.09);
          this.applyHeadTransformInPlace(x, y, 0.74, 0.69, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_PUPIL: {
          const eg = this.eyeGazeForSide(isLeftPart);
          const open = isLeftPart ? openL : openR;
          const pupilScaleY = eyeBallY >= 0 ? eg.pupilUpY : eg.pupilDownY;
          const gazeX = eyeBallX * eg.pupilX * anchors.eyeGazeScaleX + p.ParamEyeJellyX * 1.5 * Math.max(0.55, anchors.eyeGazeScaleX);
          const gazeY = -eyeBallY * pupilScaleY * anchors.eyeGazeScaleY + p.ParamEyeJellyY * 1.25 * Math.max(0.55, anchors.eyeGazeScaleY);
          const blinkScale = open > 1.02 ? 1 - (open - 1.02) * 0.24 : 1;
          const gazeForeshortenX = 1 - Math.abs(eyeBallX) * 0.08;
          const gazeForeshortenY = 1 - Math.abs(eyeBallY) * 0.06;
          const jellySquashX = 1 + p.ParamEyeJellyX * 0.042 - p.ParamEyeJellyY * 0.03;
          const jellySquashY = 1 - p.ParamEyeJellyX * 0.03 + p.ParamEyeJellyY * 0.046;
          x = boxCx + (x - boxCx) * blinkScale * gazeForeshortenX * jellySquashX + gazeX;
          y = boxCy + (y - boxCy) * blinkScale * gazeForeshortenY * jellySquashY + gazeY;
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.09);
          this.applyHeadTransformInPlace(x, y, 0.74, 0.69, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_HIGHLIGHT_MAIN: {
          const eg = this.eyeGazeForSide(isLeftPart);
          const open = isLeftPart ? openL : openR;
          const gazeX = eyeBallX * eg.highlightMainX * anchors.eyeGazeScaleX + p.ParamEyeJellyX * 3.6 * Math.max(0.55, anchors.eyeGazeScaleX);
          const gazeY = -eyeBallY * eg.highlightMainY * anchors.eyeGazeScaleY + p.ParamEyeJellyY * 3 * Math.max(0.55, anchors.eyeGazeScaleY);
          const blinkSquishY = 0.68 + Math.min(1, open) * 0.32;
          const blinkSpreadX = 1 + (1 - Math.min(1, open)) * 0.18;
          x = boxCx + (x - boxCx) * blinkSpreadX + gazeX;
          y = boxCy + (y - boxCy) * blinkSquishY + gazeY;
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.09);
          this.applyHeadTransformInPlace(x, y, 0.76, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_HIGHLIGHT_SUB: {
          const eg = this.eyeGazeForSide(isLeftPart);
          x += eyeBallX * eg.highlightSubX * anchors.eyeGazeScaleX - p.ParamEyeJellyX * 1.8 * Math.max(0.55, anchors.eyeGazeScaleX);
          y += -eyeBallY * eg.highlightSubY * anchors.eyeGazeScaleY + p.ParamEyeJellyY * 2.2 * Math.max(0.55, anchors.eyeGazeScaleY);
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.09);
          this.applyHeadTransformInPlace(x, y, 0.75, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_STARRY: {
          const hasIndependentPupil = isLeftPart ? this.hasIndependentPupilsL : this.hasIndependentPupilsR;
          const twinkle = 0.62 + 0.08 * Math.sin(timeSec * 5.2 + (isLeftPart ? 0.8 : 0));
          const starRot = Math.sin(timeSec * 2.4 + (isLeftPart ? 0.5 : 0)) * 0.07;
          const gazeX = eyeBallX * resolveStarryEyeGazeX(this.renderConfig.eyeGaze, hasIndependentPupil) * anchors.eyeGazeScaleX + p.ParamEyeJellyX * 3 * Math.max(0.55, anchors.eyeGazeScaleX);
          const gazeY = -eyeBallY * resolveStarryEyeGazeY(this.renderConfig.eyeGaze, hasIndependentPupil) * anchors.eyeGazeScaleY + p.ParamEyeJellyY * 2.6 * Math.max(0.55, anchors.eyeGazeScaleY);
          x = boxCx + (x - boxCx) * twinkle;
          y = boxCy + (y - boxCy) * twinkle;
          this.rotate2DInPlace(x, y, boxCx, boxCy, starRot);
          x = this.tmpX + gazeX;
          y = this.tmpY + gazeY;
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.09);
          this.applyHeadTransformInPlace(x, y, 0.76, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_LASHES_UPPER: {
          const open = isLeftPart ? openL : openR;
          const smile = isLeftPart ? smileL : smileR;
          const closeAmt = Math.max(0, 1 - open);
          const wideAmt = Math.max(0, open - 1);
          const lid0 = this.fLashBend ? this.lidYAt(isLeftPart, x) : NaN;
          if (lid0 === lid0) {
            const sc = this.partMap.get(isLeftPart ? "eye_L_sclera" : "eye_R_sclera").meta.bounds;
            const eyeCy = sc.y + sc.h * 0.58;
            const lidScaleY = 0.05 + Math.max(0.04, open) * 0.95;
            const reach = Math.max(0, 1 - this.lidOutside(isLeftPart, x) / 10);
            const c = Math.min(1, closeAmt) * reach;
            const thin = y < lid0 ? 1 - 0.4 * c : 1 - 0.62 * c;
            const whiteLeft = (this.lidYAt(isLeftPart, x, true) - lid0) * lidScaleY;
            const cover = whiteLeft * smoothstep013(0.6, 1, c);
            y = lid0 + ((lid0 - eyeCy) * (lidScaleY - 1) + cover) * reach + (y - lid0) * thin;
          } else {
            const dropCurve = evalBezierPath1D(u, 0.55, 1.12, 1.12, 0.55);
            y += (closeAmt * 18 * dropCurve - wideAmt * 4.5 * dropCurve) * anchors.eyeBlinkScale;
          }
          if (smile > 0.01) {
            const smileArc = evalBezierPath1D(u, 0.15, -0.45, -0.45, 0.15);
            y += smile * 3.2 * smileArc;
          }
          const wingWeight = isLeftPart ? Math.pow(u, 2.2) : Math.pow(1 - u, 2.2);
          y += p.ParamLashWiggle * 3 * wingWeight;
          x += p.ParamLashWiggle * 1.1 * wingWeight * (isLeftPart ? 1 : -1);
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.1);
          this.applyHeadTransformInPlace(x, y, 0.73, 0.69, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_LASHES_LOWER: {
          const smile = isLeftPart ? smileL : smileR;
          const arch = evalBezierPath1D(u, 0.1, 1, 1, 0.1);
          const bot0 = this.fLashBend ? this.lidYAt(isLeftPart, x, true) : NaN;
          if (bot0 === bot0) {
            const open = isLeftPart ? openL : openR;
            const sc = this.partMap.get(isLeftPart ? "eye_L_sclera" : "eye_R_sclera").meta.bounds;
            const eyeCy = sc.y + sc.h * 0.58;
            const lidScaleY = 0.05 + Math.max(0.04, open) * 0.95;
            let dy = (bot0 - eyeCy) * (lidScaleY - 1);
            const vs = (bot0 - sc.y) / sc.h;
            if (smile > 0.01 && vs > 0.5) {
              const us = Math.max(0, Math.min(1, (x - sc.x) / sc.w));
              dy -= smile * 4.2 * evalBezierPath1D(us, 0, 1, 1, 0) * ((vs - 0.5) / 0.5);
            }
            const reach = Math.max(0, 1 - this.lidOutside(isLeftPart, x) / 10);
            y += dy * reach - smile * 4.2 * arch * (1 - reach);
          } else {
            y -= smile * 4.2 * arch;
          }
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.1);
          this.applyHeadTransformInPlace(x, y, 0.72, 0.68, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_CREASE: {
          const open = isLeftPart ? openL : openR;
          const smile = isLeftPart ? smileL : smileR;
          const closeAmt = Math.max(0, 1 - open);
          const wideAmt = Math.max(0, open - 1);
          const curve = evalBezierPath1D(u, 0.5, 1.08, 1.08, 0.5);
          y += (closeAmt * 11 * curve - wideAmt * 5 * curve) * anchors.eyeBlinkScale - smile * 1.8 * curve;
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.1);
          this.applyHeadTransformInPlace(x, y, 0.74, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_CLOSED: {
          const smile = isLeftPart ? smileL : smileR;
          const arch = evalBezierPath1D(u, 0.1, 1.1, 1.1, 0.1);
          y += (0.55 - smile) * 6 * arch;
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.1);
          this.applyHeadTransformInPlace(x, y, 0.73, 0.69, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.EYE_GENERIC: {
          const open = isLeftPart ? openL : openR;
          const lidScaleY = 0.25 + Math.max(0.05, open) * 0.75;
          y = boxCy + (y - boxCy) * lidScaleY;
          const sideSign = isLeftPart ? 1 : -1;
          x = boxCx + (x - boxCx) * (1 - Math.max(0, -axParallax * sideSign) * 0.1);
          this.applyHeadTransformInPlace(x, y, 0.73, 0.69, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.BROW: {
          const browY = isLeftPart ? p.ParamBrowLY : p.ParamBrowRY;
          const browAngle = isLeftPart ? p.ParamBrowLAngle : p.ParamBrowRAngle;
          const browForm = isLeftPart ? p.ParamBrowLForm : p.ParamBrowRForm;
          const archCurve = evalBezierPath1D(u, -0.3, 1, 1, -0.3);
          y -= browForm * 3.8 * archCurve;
          const angleRad = browAngle * 0.22 * (isLeftPart ? -1 : 1);
          this.rotate2DInPlace(x, y, boxCx, boxCy, angleRad);
          x = this.tmpX;
          y = this.tmpY - browY * 10.5;
          this.applyHeadTransformInPlace(x, y, 0.76, 0.74, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MOUTH_CLOSED: {
          const cornerCurve = evalBezierPath1D(u, 1, -0.15, -0.15, 1);
          const widthFactor = Math.max(
            0.45,
            0.92 + mouthForm * 0.22 - mouthPucker * 0.36 - mouthPress * 0.14 - mouthShrug * 0.1 + mouthUpperUp * 0.06
          );
          x = boxCx + (x - boxCx) * widthFactor + this.fMouthShiftX;
          if (mouthPress > 0) {
            y = boxCy + (y - boxCy) * (1 - mouthPress * 0.42);
          }
          y -= mouthForm * 5 * cornerCurve * (1 - mouthPress * 0.35);
          y -= mouthX * (u - 0.5) * 6;
          if (mouthShrug > 0) {
            const centerArch = evalBezierPath1D(u, -0.35, 1, 1, -0.35);
            y -= mouthShrug * 4.4 * centerArch;
          }
          if (mouthUpperUp > 0 || mouthLowerDown > 0) {
            y += -mouthUpperUp * 1.8 * (1 - v) + mouthLowerDown * 1.8 * v;
          }
          this.applyHeadTransformInPlace(x, y, 0.76, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MOUTH_POUT: {
          this.mouthShapeInPlace(role, b, x, y, u, v);
          if (part.lineDist && this.fMouthLine) this.keepMouthLineInPlace(part, i, role, b, x, y);
          x = this.tmpX;
          y = this.tmpY;
          this.applyHeadTransformInPlace(x, y, 0.77, 0.71, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MOUTH_CAVITY: {
          this.mouthShapeInPlace(role, b, x, y, u, v);
          if (part.lineDist && this.fMouthLine) this.keepMouthLineInPlace(part, i, role, b, x, y);
          x = this.tmpX;
          y = this.tmpY;
          if (isCavityTonguePartId(part.meta.id) && !this.fHasVisibleDedicatedTongueOut && this.fMouthTongueOut > 0) {
            applyTongueProtrusionDeltaInto(
              x,
              y,
              v,
              b,
              this.fMouthShiftX,
              mouthX,
              this.fMouthTongueOut,
              this.tongueScratch
            );
            x = this.tongueScratch[0];
            y = this.tongueScratch[1];
          }
          this.applyHeadTransformInPlace(x, y, 0.76, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MOUTH_TEETH: {
          const topY = b.y + b.h * 0.22;
          const teethScaleY = (0.55 + mouthOpen * 0.45 + mouthUpperUp * 0.18) * (1 - mouthPress * 0.26);
          x = boxCx + (x - boxCx) * Math.max(0.55, this.fMouthScaleX * 0.94) + this.fMouthShiftX * 0.96;
          y = topY + (y - topY) * teethScaleY - mouthForm * 1.5 - mouthX * (u - 0.5) * 3.6 - mouthUpperUp * 2.2 - mouthShrug * 2.2;
          this.applyHeadTransformInPlace(x, y, 0.76, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MOUTH_TONGUE: {
          deformTongueVertexInto(
            x,
            y,
            u,
            v,
            b,
            this.fMouthScaleX,
            this.fMouthShiftX,
            mouthOpen,
            mouthPucker,
            mouthX,
            this.fHasVisibleDedicatedTongueOut ? 0 : this.fMouthTongueOut,
            false,
            this.tongueScratch
          );
          this.applyHeadTransformInPlace(this.tongueScratch[0], this.tongueScratch[1], 0.76, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MOUTH_TONGUE_OUT: {
          deformTongueVertexInto(
            x,
            y,
            u,
            v,
            b,
            this.fMouthScaleX,
            this.fMouthShiftX,
            mouthOpen,
            mouthPucker,
            mouthX,
            this.fMouthTongueOut,
            true,
            this.tongueScratch
          );
          this.applyHeadTransformInPlace(this.tongueScratch[0], this.tongueScratch[1], 0.77, 0.71, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.MOUTH_GENERIC: {
          const genericScaleY = (0.4 + mouthOpen * 0.65 + mouthUpperUp * 0.1 + mouthLowerDown * 0.12) * (1 - mouthPress * 0.3);
          x = boxCx + (x - boxCx) * Math.max(0.5, this.fMouthScaleX) + this.fMouthShiftX;
          y = boxCy + (y - boxCy) * genericScaleY - mouthShrug * 2.4 - mouthUpperUp * 1.4 * (1 - v) + mouthLowerDown * 1.6 * v;
          this.applyHeadTransformInPlace(x, y, 0.76, 0.7, 0.05, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.HAIR_SIDE: {
          const gv = Math.max(0, Math.min(1, (by0 - sideParentTopY) / sideParentH));
          const midW = Math.sin(gv * Math.PI * 0.85);
          const tipW = Math.pow(gv, 1.75);
          const asym = (isLeftPart ? 1.05 : 0.95) * (1 + strandLag * 0.35);
          const swayX = (p.ParamHairSide1 * 15 * midW + p.ParamHairSide2 * 30 * tipW) * asym * pScale;
          const liftY = -Math.abs(p.ParamHairSide2) * 6 * tipW * pScale;
          const free = this.skull.active ? this.skull.strandWeight(bx0, by0) : 1;
          x += swayX * free;
          y += liftY * free;
          this.rotate2DInPlace(x, y, sideParentRootX, sideParentRootY, -p.ParamHairSide1 * 0.05 * free * pScale);
          const sideSign = isLeftPart ? 1 : -1;
          const parallaxX = 0.76 + axParallax * sideSign * 0.12;
          const rootWeight = hairRootWeight(anchors.hairRoots, by0, hasSideParent ? gv : 0);
          this.applyHairTransformInPlace(this.tmpX, this.tmpY, rootWeight, parallaxX, 0.76, 0.05);
          this.relaxHairInPlace(by0);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.HAIR_BANGS: {
          const gv = anchors.hasBangsBounds ? Math.max(0, Math.min(1, (by0 - anchors.bangsTopY) / anchors.bangsH)) : v;
          const tipW = Math.pow(Math.max(0, (gv - 0.18) / 0.82), 1.65);
          const phaseScale = 1 + strandLag * 0.4;
          x += p.ParamHairFront * 15 * tipW * phaseScale * pScale * (this.skull.active ? this.skull.strandWeight(bx0, by0) : 1);
          y -= Math.abs(p.ParamHairFront) * 2.8 * tipW * pScale;
          this.applyHairTransformInPlace(x, y, hairRootWeight(anchors.hairRoots, by0, gv), 0.88, 0.82, 0.05);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.AHOGE: {
          const tipFlex = 1 - v;
          y = rootY + (y - rootY) * (1 + p.ParamCatEarBounce * 0.085 * pScale);
          x += p.ParamAhoge * 11 * tipFlex * tipFlex * pScale;
          this.rotate2DInPlace(x, y, rootX, rootY, p.ParamAhoge * 0.36 * pScale);
          this.applyHeadTransformInPlace(this.tmpX, this.tmpY, 0.72, 0.88, 0.04);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.PROP_HEAD: {
          y -= p.ParamCatEarBounce * 5.2;
          this.rotate2DInPlace(x, y, rootX, rootY, p.ParamAhoge * 0.045);
          this.applyHeadTransformInPlace(this.tmpX, this.tmpY, 0.92, 0.94, 0.06);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.PROP_SHOULDER: {
          const bob = Math.sin(timeSec * 2 + part.hashPhase * 3.1) * 2.2 - this.fBreath * 2.4;
          const tilt = Math.sin(timeSec * 1.6 + part.hashPhase * 2.6) * 0.024 * (part.sideSign || 1);
          this.rotate2DInPlace(x, y, rootX, rootY, tilt);
          this.evalBodyPointInPlace(this.tmpX, this.tmpY + bob, 1.02, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.PROP_HAND: {
          const isRightHand = rootX < this.fHeadBase0X;
          const armSwing = isRightHand ? p.ParamArmR : p.ParamArmL;
          const bob = Math.sin(timeSec * 2.2 + part.hashPhase * 3.1) * 3.4 - this.fBreath * 3.2;
          const sway = Math.cos(timeSec * 1.5 + part.hashPhase * 2.4) * 2.2 + p.ParamRibbonSway * 5;
          this.rotate2DInPlace(x, y, rootX, rootY, armSwing * 0.14 + Math.sin(timeSec * 1.8 + part.hashPhase * 3) * 0.028);
          this.evalBodyPointInPlace(this.tmpX + sway + armSwing * 10, this.tmpY + bob - Math.abs(armSwing) * 4, 0.45, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.PROP_FLOAT: {
          const bob = Math.sin(timeSec * 2.4 + part.hashPhase * 4.2) * 5.2;
          const drift = Math.cos(timeSec * 1.6 + part.hashPhase * 2.8) * 2.4;
          const tilt = Math.sin(timeSec * 1.9 + part.hashPhase * 3.5) * 0.042 + this.fAzRad * 0.25;
          this.rotate2DInPlace(x, y, rootX, rootY, tilt);
          x = this.tmpX + drift + this.fAx * 0.26;
          y = this.tmpY + bob + this.fAy * 0.16;
          break;
        }
        case PartRole.FALLBACK_HEAD: {
          this.applyHeadTransformInPlace(x, y, 0.35, 0.35, 0.05);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
        case PartRole.FALLBACK_BODY:
        default: {
          this.evalBodyPointInPlace(x, y, 1, true);
          x = this.tmpX;
          y = this.tmpY;
          break;
        }
      }
      if (this.neckJoin && (role === PartRole.BODY_INNER || role === PartRole.NECK_SHADOW || role === PartRole.FACE_BASE)) {
        const [jx, jy] = this.neckJoin;
        const d = Math.hypot((bx0 - jx) * 0.76, by0 - jy) / this.poseSpan;
        if (d < 1.22) {
          const t = Math.min(1, Math.max(0, (1.22 - d) / 0.88));
          const w = t * t * (3 - 2 * t);
          this.skull.project(bx0, by0, PartRole.FACE_BASE, false);
          const dx = this.skull.x - this.fHeadBase0X, dy = this.skull.y - this.fHeadBase0Y;
          const hx = this.fLiveHeadPivotX + dx * this.fCosHeadRoll - dy * this.fSinHeadRoll;
          const hy = this.fLiveHeadPivotY + dx * this.fSinHeadRoll + dy * this.fCosHeadRoll;
          this.evalBodyPointInPlace(bx0, by0, 1, true);
          const gain = Math.min(1, 6 * (Math.abs(this.fAx) + Math.abs(this.fAy) + Math.abs(this.fAzRad)));
          const blend = w * gain;
          x += (hx * 0.68 + this.tmpX * 0.32 - x) * blend;
          y += (hy * 0.68 + this.tmpY * 0.32 - y) * blend;
          if (role === PartRole.BODY_INNER) {
            y -= blend * this.poseSpan * (0.095 * Math.abs(this.fAy) + 0.03 * Math.abs(this.fAx));
          }
        }
      }
      if (hasH9Warp) {
        let h9dx = 0;
        let h9dy = 0;
        if (h9GroupActive) {
          const gb = h9Group.bounds;
          let gu = (bx0 - gb.x) * h9Group.invW;
          if (gu < 0) gu = 0;
          else if (gu > 1) gu = 1;
          let gv = (by0 - gb.y) * h9Group.invH;
          if (gv < 0) gv = 0;
          else if (gv > 1) gv = 1;
          evalCubicWarpDeltaInto(gu, gv, h9Group.liveDx, h9Group.liveDy, this.warpOut);
          h9dx += this.warpOut[0];
          h9dy += this.warpOut[1];
        }
        if (h9PartActive) {
          evalCubicWarpDeltaInto(u, v, this.h9PartDx, this.h9PartDy, this.warpOut);
          h9dx += this.warpOut[0];
          h9dy += this.warpOut[1];
        }
        x += h9dx * this.fCosHeadRoll - h9dy * this.fSinHeadRoll;
        y += h9dx * this.fSinHeadRoll + h9dy * this.fCosHeadRoll;
      }
      if (this.body6Dof.active) {
        const w = role === PartRole.PROP_FLOAT ? 0.45 : 1;
        projectBody6DofPoint(this.body6Dof, x, y, this.body6DofOut, w);
        x = this.body6DofOut[0];
        y = this.body6DofOut[1];
      }
      dst[i] = x;
      dst[i + 1] = y;
    }
    part.liveOpacity = opacity;
    part.liveLedGlow = ledGlow;
    part.liveCheekBlush = cheekBlush;
    part.liveSparkleBoost = sparkleBoost;
    part.needsDeform = false;
    part.bufferDirty = true;
    part.lastMetaOpacity = part.meta.opacity;
  }
  /** Draws a clipping part's coverage into the clip texture and binds it for the next draw. */
  drawClipMask(maskPart, w, h) {
    const gl = this.gl;
    if (!this.clipFbo || !this.clipTex || this.clipW !== w || this.clipH !== h) {
      if (!this.clipTex) this.clipTex = gl.createTexture();
      if (!this.clipFbo) this.clipFbo = gl.createFramebuffer();
      gl.activeTexture(gl.TEXTURE1);
      this.cachedTexUnit = 1;
      gl.bindTexture(gl.TEXTURE_2D, this.clipTex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.bindTexture(gl.TEXTURE_2D, null);
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.clipFbo);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.clipTex, 0);
      this.clipW = w;
      this.clipH = h;
    } else {
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.clipFbo);
    }
    this.setStencilTest(false);
    this.setColorMask(true);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    this.drawPartMesh(maskPart, 1, 0, 0, 0, 4);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.activeTexture(gl.TEXTURE1);
    this.cachedTexUnit = 1;
    gl.bindTexture(gl.TEXTURE_2D, this.clipTex);
    gl.uniform1i(this.uUseClip, 1);
  }
  /** Unbinds the clip texture, so the next mask can be drawn into it. */
  endClip() {
    const gl = this.gl;
    gl.uniform1i(this.uUseClip, 0);
    gl.activeTexture(gl.TEXTURE1);
    this.cachedTexUnit = 1;
    gl.bindTexture(gl.TEXTURE_2D, null);
  }
  setStencilTest(enabled) {
    if (this.cachedStencilTest !== enabled) {
      if (enabled) this.gl.enable(this.gl.STENCIL_TEST);
      else this.gl.disable(this.gl.STENCIL_TEST);
      this.cachedStencilTest = enabled;
    }
  }
  setColorMask(writeColor) {
    if (this.cachedColorMask !== writeColor) {
      this.gl.colorMask(writeColor, writeColor, writeColor, writeColor);
      this.cachedColorMask = writeColor;
    }
  }
  setBlend(enabled, src, dst) {
    if (this.cachedBlendEnabled !== enabled) {
      if (enabled) this.gl.enable(this.gl.BLEND);
      else this.gl.disable(this.gl.BLEND);
      this.cachedBlendEnabled = enabled;
    }
    if (enabled && (this.cachedBlendSrc !== src || this.cachedBlendDst !== dst)) {
      this.gl.blendFunc(src, dst);
      this.cachedBlendSrc = src;
      this.cachedBlendDst = dst;
    }
  }
  drawPartMesh(part, opacity, ledGlow, cheekBlush, sparkleBoost, mode, offsetX = 0, offsetY = 0) {
    const gl = this.gl;
    if (mode === 0 && part.role === PartRole.FACE_BASE && this.skull.active && this.manifest) {
      const { eyeLCenter: l, eyeRCenter: r } = this.manifest;
      const b = part.meta.bounds, unit = this.poseSpan;
      gl.uniform2f(
        this.uHeadAngles,
        this.fAx * this.fHead9AxisParallaxScale,
        this.fAy * this.fHead9AxisParallaxScale
      );
      gl.uniform3f(this.uFaceAxis, b.w / unit, b.h / unit, this.skull.eyeAngle);
      gl.uniform2f(this.uFaceOrigin, (b.x - (l[0] + r[0]) / 2) / unit, (b.y - (l[1] + r[1]) / 2) / unit);
      this.setNoseUniforms(this.manifest);
      const prof = this.skull.profile;
      if (prof) {
        for (let i = 0; i < 24; i++) {
          const [el, er] = this.skull.edgesAt(prof.top + (prof.bot - prof.top) * i / 23);
          this.faceEdgeData[i * 2] = el;
          this.faceEdgeData[i * 2 + 1] = er;
        }
        gl.uniform2fv(this.uFaceEdge, this.faceEdgeData);
        gl.uniform3f(this.uFaceRows, prof.top, prof.bot, 1);
      } else {
        gl.uniform3f(this.uFaceRows, 0, 1, 0);
      }
      this.facePass = true;
    } else if (this.facePass) {
      gl.uniform2f(this.uHeadAngles, 0, 0);
      this.facePass = false;
    }
    if (part.bufferDirty) {
      if (this.cachedArrayBuffer !== part.vertexBuffer) {
        gl.bindBuffer(gl.ARRAY_BUFFER, part.vertexBuffer);
        this.cachedArrayBuffer = part.vertexBuffer;
      }
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, part.deformedPositions);
      part.bufferDirty = false;
    }
    const targetVao = mode === 1 ? part.wireVao : part.vao;
    if (this.cachedVao !== targetVao) {
      gl.bindVertexArray(targetVao);
      this.cachedVao = targetVao;
    }
    if (mode !== 1) {
      if (this.cachedTexUnit !== 0) {
        gl.activeTexture(gl.TEXTURE0);
        this.cachedTexUnit = 0;
      }
      if (this.cachedBoundTexture !== part.texture) {
        gl.bindTexture(gl.TEXTURE_2D, part.texture);
        this.cachedBoundTexture = part.texture;
      }
      if (!this.cachedTexUniformBound) {
        gl.uniform1i(this.uTex, 0);
        this.cachedTexUniformBound = true;
      }
    }
    if (this.cachedOffsetX !== offsetX || this.cachedOffsetY !== offsetY) {
      gl.uniform2f(this.uOffsetPx, offsetX, offsetY);
      this.cachedOffsetX = offsetX;
      this.cachedOffsetY = offsetY;
    }
    if (this.cachedOpacity !== opacity) {
      gl.uniform1f(this.uOpacity, opacity);
      this.cachedOpacity = opacity;
    }
    if (this.cachedAlphaCutoff !== 0.32) {
      gl.uniform1f(this.uAlphaCutoff, 0.32);
      this.cachedAlphaCutoff = 0.32;
    }
    if (this.cachedLedGlow !== ledGlow) {
      gl.uniform1f(this.uLedGlow, ledGlow);
      this.cachedLedGlow = ledGlow;
    }
    if (this.cachedCheekBlush !== cheekBlush) {
      gl.uniform1f(this.uCheekBlush, cheekBlush);
      this.cachedCheekBlush = cheekBlush;
    }
    if (this.cachedSparkleBoost !== sparkleBoost) {
      gl.uniform1f(this.uSparkleBoost, sparkleBoost);
      this.cachedSparkleBoost = sparkleBoost;
    }
    if (this.cachedMode !== mode) {
      gl.uniform1i(this.uMode, mode);
      this.cachedMode = mode;
    }
    if (mode === 1) {
      gl.drawElements(gl.LINES, part.wireIndexCount, gl.UNSIGNED_SHORT, 0);
    } else {
      gl.drawElements(gl.TRIANGLES, part.indexCount, gl.UNSIGNED_SHORT, 0);
    }
  }
  render(params, options) {
    if (this.contextLost) return;
    const gl = this.gl;
    const manifest = this.manifest;
    const anchors = this.anchors;
    if (!manifest || !anchors || this.parts.length === 0) return;
    const dpr = Math.min(this.canvas.ownerDocument.defaultView?.devicePixelRatio || window.devicePixelRatio || 1, 2);
    const displayW = Math.max(1, Math.floor(this.canvas.clientWidth * dpr));
    const displayH = Math.max(1, Math.floor(this.canvas.clientHeight * dpr));
    if (this.canvas.width !== displayW || this.canvas.height !== displayH) {
      this.canvas.width = displayW;
      this.canvas.height = displayH;
      this.cachedClientRect = null;
    }
    this.setStencilTest(false);
    this.setColorMask(true);
    gl.viewport(0, 0, displayW, displayH);
    gl.clearStencil(0);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
    if (this.cachedProgram !== this.program) {
      gl.useProgram(this.program);
      this.cachedProgram = this.program;
      this.cachedTexUniformBound = false;
      gl.uniform1i(this.uClipMask, 1);
      gl.uniform1i(this.uUseClip, 0);
    }
    if (this.cachedCanvasW !== manifest.canvasWidth || this.cachedCanvasH !== manifest.canvasHeight) {
      gl.uniform2f(this.uCanvasSize, manifest.canvasWidth, manifest.canvasHeight);
      this.cachedCanvasW = manifest.canvasWidth;
      this.cachedCanvasH = manifest.canvasHeight;
    }
    if (this.cachedViewportW !== displayW || this.cachedViewportH !== displayH) {
      gl.uniform2f(this.uViewportSize, displayW, displayH);
      this.cachedViewportW = displayW;
      this.cachedViewportH = displayH;
    }
    if (this.cachedZoom !== options.zoom) {
      gl.uniform1f(this.uZoom, options.zoom);
      this.cachedZoom = options.zoom;
    }
    if (this.cachedPanX !== options.panX || this.cachedPanY !== options.panY) {
      gl.uniform2f(this.uPan, options.panX, options.panY);
      this.cachedPanX = options.panX;
      this.cachedPanY = options.panY;
    }
    this.setBlend(true, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const timeSec = performance.now() / 1e3;
    const active9Axis = isHead9AxisActive(options.head9AxisEnabled, manifest.capabilities);
    const head9AxisChanged = active9Axis !== this.lastHead9AxisActive;
    if (head9AxisChanged) {
      this.lastHead9AxisActive = active9Axis;
    }
    const frameChanged = this.shouldDeformFrame(params) || head9AxisChanged;
    let anyDirty = frameChanged;
    if (!anyDirty) {
      for (let i = 0; i < this.parts.length; i++) {
        const part = this.parts[i];
        if (part.meta.visible && part.needsDeform) {
          anyDirty = true;
          break;
        }
      }
    }
    if (anyDirty) {
      this.prepareFrameKinematics(params, manifest, anchors, timeSec, active9Axis);
      for (let i = 0; i < this.parts.length; i++) {
        const part = this.parts[i];
        if (!part.meta.visible) continue;
        if (frameChanged || part.needsDeform || part.meta.grip) {
          this.deformPart(part, params, anchors);
        }
      }
      this.applyGripBindings();
    }
    let drawList = this.parts;
    let activeBangsList = this.allBangsParts;
    if (active9Axis && this.hasDynamicZShift) {
      const safeAngleX = Number.isFinite(params.ParamAngleX) ? params.ParamAngleX : 0;
      if (head9AxisChanged || safeAngleX !== this.drawOrderAngleX) {
        sortDrawOrderInPlace(
          this.parts,
          this.drawOrderParts,
          this.drawOrderZScratch,
          getLoadedPartBaseZ,
          getLoadedPartZShift,
          getLoadedPartBaseOrder,
          safeAngleX,
          true
        );
        if (this.hasBangsZShift) {
          sortDrawOrderInPlace(
            this.allBangsParts,
            this.drawOrderBangsParts,
            this.drawOrderBangsZScratch,
            getLoadedPartBaseZ,
            getLoadedPartZShift,
            getLoadedPartBaseOrder,
            safeAngleX,
            true
          );
        }
        this.drawOrderAngleX = safeAngleX;
      }
      drawList = this.drawOrderParts;
      if (this.hasBangsZShift) {
        activeBangsList = this.drawOrderBangsParts;
      }
    } else if (head9AxisChanged) {
      this.drawOrderAngleX = NaN;
    }
    const tonguePlan = resolveTonguePassPlanInto(
      this.mouthCavityParts,
      this.mouthTongueParts,
      this.mouthTongueOutParts,
      this.fMouthTongueOut,
      this.frameTonguePlan
    );
    const axNorm = params.ParamAngleX / 30;
    const bangsPlan = resolveBangsPassPlanInto(activeBangsList, this.frameBangsPlan);
    for (let i = 0; i < drawList.length; i++) {
      const part = drawList[i];
      if (!isPartDrawnInMainPass(part.meta.visible, part.liveOpacity)) continue;
      if (part.meta.clipBy && part.role !== PartRole.MOUTH_TONGUE_OUT) {
        const maskPart = this.partMap.get(part.meta.clipBy);
        if (maskPart && maskPart.meta.visible && maskPart.liveOpacity > 0.01) {
          if (!this.skull.active) {
            this.setStencilTest(true);
            gl.clear(gl.STENCIL_BUFFER_BIT);
            this.setColorMask(false);
            gl.stencilFunc(gl.ALWAYS, 1, 255);
            gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
            this.drawPartMesh(maskPart, 1, 0, 0, 0, 2);
            this.setColorMask(true);
            gl.stencilFunc(gl.EQUAL, 1, 255);
            gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
            this.drawPartMesh(
              part,
              part.liveOpacity,
              part.liveLedGlow,
              part.liveCheekBlush,
              part.liveSparkleBoost,
              0
            );
            this.setStencilTest(false);
          } else {
            this.drawClipMask(maskPart, displayW, displayH);
            const multiply = part.role === PartRole.NECK_SHADOW && this.fCollarPinned;
            if (multiply) this.setBlend(true, gl.DST_COLOR, gl.ONE_MINUS_SRC_ALPHA);
            this.drawPartMesh(
              part,
              part.liveOpacity,
              part.liveLedGlow,
              part.liveCheekBlush,
              part.liveSparkleBoost,
              0
            );
            if (multiply) this.setBlend(true, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
            this.endClip();
          }
        }
      } else {
        this.drawPartMesh(
          part,
          part.liveOpacity,
          part.liveLedGlow,
          part.liveCheekBlush,
          part.liveSparkleBoost,
          0
        );
      }
      if (tonguePlan.useFallbackOverLipPass && tonguePlan.overLipTriggerPartId !== null && part.meta.id === tonguePlan.overLipTriggerPartId) {
        for (let ti = 0; ti < this.mouthTongueParts.length; ti++) {
          const tp = this.mouthTongueParts[ti];
          if (!tp.meta.visible) continue;
          const fallbackAlpha = computeTongueFallbackPassOpacity(
            tp.meta.opacity,
            this.fMouthTongueOut,
            this.fOpenAlpha
          );
          if (fallbackAlpha > MAIN_PASS_MIN_OPACITY) {
            this.drawPartMesh(tp, fallbackAlpha, 0, 0, 0, 5);
          }
        }
      }
      if (part.role === PartRole.FACE_BASE && bangsPlan.hasVisibleBangs) {
        this.setStencilTest(true);
        gl.clear(gl.STENCIL_BUFFER_BIT);
        this.setColorMask(false);
        gl.stencilFunc(gl.ALWAYS, 1, 255);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
        this.drawPartMesh(part, 1, 0, 0, 0, 2);
        this.setColorMask(true);
        gl.stencilFunc(gl.EQUAL, 1, 255);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
        const bangsShadowAlpha = this.renderConfig.bangsShadow.alpha;
        const bangsShadowScale = 1 + this.body6Dof.posZ * 0.13;
        const bangsShadowOffsetX = -axNorm * 4.5 * bangsShadowScale;
        const bangsShadowOffsetY = this.renderConfig.bangsShadow.offsetY * bangsShadowScale;
        if (bangsPlan.useExactBangsForShadow && this.exactBangsPart) {
          this.drawPartMesh(
            this.exactBangsPart,
            computeBangsShadowOpacity(bangsShadowAlpha, this.exactBangsPart.liveOpacity),
            0,
            0,
            0,
            3,
            bangsShadowOffsetX,
            bangsShadowOffsetY
          );
        } else {
          for (let bi = 0; bi < activeBangsList.length; bi++) {
            const bp = activeBangsList[bi];
            if (!isBangsEffectActive(bp.meta.visible, bp.liveOpacity)) continue;
            this.drawPartMesh(
              bp,
              computeBangsShadowOpacity(bangsShadowAlpha, bp.liveOpacity),
              0,
              0,
              0,
              3,
              bangsShadowOffsetX,
              bangsShadowOffsetY
            );
          }
        }
        this.setStencilTest(false);
      }
      if (bangsPlan.overBangsTriggerPartId !== null && part.meta.id === bangsPlan.overBangsTriggerPartId) {
        this.setStencilTest(true);
        gl.clear(gl.STENCIL_BUFFER_BIT);
        this.setColorMask(false);
        gl.stencilFunc(gl.ALWAYS, 1, 255);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
        for (let bi = 0; bi < activeBangsList.length; bi++) {
          const bp = activeBangsList[bi];
          if (!isBangsEffectActive(bp.meta.visible, bp.liveOpacity)) continue;
          this.drawPartMesh(bp, 1, 0, 0, 0, 2);
        }
        this.setColorMask(true);
        gl.stencilFunc(gl.EQUAL, 1, 255);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
        for (let li = 0; li < this.lashThroughParts.length; li++) {
          const tp = this.lashThroughParts[li];
          if (tp.meta.visible && tp.liveOpacity > 0.02) {
            this.drawPartMesh(tp, tp.liveOpacity * 0.28, 0, 0, 0, 0);
          }
        }
        for (let bi = 0; bi < this.browParts.length; bi++) {
          const bp = this.browParts[bi];
          if (bp.meta.visible && bp.liveOpacity > 0.02) {
            this.drawPartMesh(bp, bp.liveOpacity * 0.68, 0, 0, 0, 0);
          }
        }
        this.setStencilTest(false);
      }
    }
    if (options.showMeshWireframe) {
      this.setBlend(true, gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      for (let i = 0; i < drawList.length; i++) {
        const part = drawList[i];
        if (!part.meta.visible || part.liveOpacity <= 0.05) continue;
        this.drawPartMesh(part, 0.45, 0, 0, 0, 1);
      }
    }
    gl.bindVertexArray(null);
    this.cachedVao = null;
  }
  isOpaqueAtClientPoint(clientX, clientY, alphaThreshold = 12) {
    if (this.disposed || this.gl.isContextLost()) return false;
    const rect = this.canvas.getBoundingClientRect();
    const coords = resolveCanvasPixelCoords(
      clientX,
      clientY,
      rect,
      this.canvas.width,
      this.canvas.height
    );
    if (!coords) return false;
    this.hitPixel[3] = 0;
    this.gl.readPixels(
      coords.glX,
      coords.glY,
      1,
      1,
      this.gl.RGBA,
      this.gl.UNSIGNED_BYTE,
      this.hitPixel
    );
    return this.hitPixel[3] >= alphaThreshold;
  }
  getCachedClientRect() {
    if (!this.cachedClientRect) {
      const r = this.canvas.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return null;
      this.cachedClientRect = { left: r.left, top: r.top, width: r.width, height: r.height };
    }
    return this.cachedClientRect;
  }
  computeEyeClientGeometry() {
    const m = this.manifest;
    if (!m || this.disposed) return null;
    const r = this.getCachedClientRect();
    if (!r) return null;
    const modelAspect = m.canvasWidth / m.canvasHeight;
    const viewAspect = r.width / r.height;
    const sx = viewAspect > modelAspect ? modelAspect / viewAspect : 1;
    const sy = viewAspect > modelAspect ? 1 : viewAspect / modelAspect;
    const zoom = Number.isFinite(this.cachedZoom) ? this.cachedZoom : 1;
    const panX = Number.isFinite(this.cachedPanX) ? this.cachedPanX : 0;
    const panY = Number.isFinite(this.cachedPanY) ? this.cachedPanY : 0;
    const ex = (m.eyeLCenter[0] + m.eyeRCenter[0]) / 2;
    const ey = (m.eyeLCenter[1] + m.eyeRCenter[1]) / 2;
    const clipX = (ex / m.canvasWidth * 2 - 1) * sx * zoom + panX;
    const clipY = -(ey / m.canvasHeight * 2 - 1) * sy * zoom + panY;
    return {
      x: r.left + (clipX + 1) / 2 * r.width,
      y: r.top + (1 - clipY) / 2 * r.height,
      rectWidth: r.width,
      rectHeight: r.height,
      modelWpx: sx * zoom * r.width,
      modelHpx: sy * zoom * r.height
    };
  }
  /** Midpoint of the eyes at rest, in client pixels, in the view last drawn. */
  faceClientPoint() {
    const geom = this.computeEyeClientGeometry();
    return geom ? { x: geom.x, y: geom.y } : null;
  }
  /** Eye midpoint and normalization radii in client pixels for pointer gaze anchoring. */
  getEyeGazeAnchor() {
    const geom = this.computeEyeClientGeometry();
    if (!geom || geom.rectWidth <= 1 || geom.rectHeight <= 1) return null;
    return {
      x: geom.x,
      y: geom.y,
      radiusX: Math.max(160, Math.min(geom.rectWidth * 0.34, geom.modelWpx * 0.55)),
      radiusY: Math.max(140, Math.min(geom.rectHeight * 0.32, geom.modelHpx * 0.35))
    };
  }
  captureSnapshot() {
    return this.canvas.toDataURL("image/png");
  }
  dispose() {
    this.loadVersion++;
    this.disposed = true;
    this.canvas.removeEventListener("webglcontextlost", this.handleContextLost);
    this.canvas.removeEventListener("webglcontextrestored", this.handleContextRestored);
    this.canvasResizeObserver?.disconnect();
    this.canvasResizeObserver = null;
    const win = this.canvas.ownerDocument.defaultView;
    if (win) {
      win.removeEventListener("resize", this.handleViewportLayoutChange);
      win.removeEventListener("scroll", this.handleViewportLayoutChange, { capture: true });
    }
    this.cachedClientRect = null;
    const gl = this.gl;
    if (!this.contextLost) {
      for (const entry of this.rigCache) {
        this.releaseParts(entry.parts);
      }
      gl.bindVertexArray(null);
      gl.bindTexture(gl.TEXTURE_2D, null);
      gl.bindBuffer(gl.ARRAY_BUFFER, null);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, null);
      gl.deleteProgram(this.program);
      if (this.clipFbo) gl.deleteFramebuffer(this.clipFbo);
      if (this.clipTex) gl.deleteTexture(this.clipTex);
    }
    this.clipFbo = null;
    this.clipTex = null;
    this.rigCache = [];
    this.parts = [];
    this.partMap.clear();
    this.allBangsParts = [];
    this.exactBangsPart = null;
    this.lashThroughParts = [];
    this.browParts = [];
    this.head9AxisGroups = [];
    this.hasBoundHead9AxisGrids = false;
    this.hasDynamicZShift = false;
    this.hasBangsZShift = false;
    this.drawOrderParts = [];
    this.drawOrderBangsParts = [];
    this.drawOrderZScratch = new Float64Array(0);
    this.drawOrderBangsZScratch = new Float64Array(0);
    this.lastHead9AxisActive = false;
    this.drawOrderAngleX = NaN;
    this.mouthCavityParts = [];
    this.mouthTongueParts = [];
    this.mouthTongueOutParts = [];
    this.fMouthTongueOut = 0;
    this.fHasVisibleDedicatedTongueOut = false;
    this.fHasDrawnMouthCavity = false;
    this.lastParamsValid = false;
    this.anchors = null;
    this.manifest = null;
    this.expression = null;
    this.body6Dof.active = false;
    this.body6Dof.posX = 0;
    this.body6Dof.posY = 0;
    this.body6Dof.posZ = 0;
    this.resetGlStateCache();
  }
};
export {
  EXPRESSION_PRESETS,
  Live2DWebGLRenderer,
  PARAM_DEFINITIONS,
  PartRole,
  classifyPartRole,
  createDefaultParams,
  parseRigManifest
};
