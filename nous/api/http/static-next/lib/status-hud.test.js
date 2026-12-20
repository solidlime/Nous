import { describe, expect, it, vi } from "vitest";

import { createStatusHud, hudStateFromOverview } from "./status-hud.js";

describe("hudStateFromOverview", () => {
  it("overview の context/stats を HUD 状態へ写す", () => {
    const hud = hudStateFromOverview({
      context: { emotion: "joy", emotion_intensity: 0.78 },
      stats: { fatigue: 0.52, warmth: 0.53, heart_rate: 0.64, pain: 0.03 },
    });
    expect(hud).toEqual({
      emotion: "joy",
      intensity: 0.78,
      fatigue: 52,
      heartRate: 64,
      temp: 53,
      pain: 3,
    });
  });

  it("欠損は null と neutral に落とす", () => {
    expect(hudStateFromOverview({})).toEqual({
      emotion: "neutral",
      intensity: null,
      fatigue: null,
      heartRate: null,
      temp: null,
      pain: null,
    });
    expect(hudStateFromOverview(null).intensity).toBeNull();
  });

  it("既に >1 の値はそのまま 0..100 に clamp する", () => {
    const hud = hudStateFromOverview({
      context: { emotion_intensity: 0.6 },
      stats: { fatigue: 52, warmth: 130, heart_rate: -5, pain: 0.004 },
    });
    expect(hud.fatigue).toBe(52);
    expect(hud.temp).toBe(100);
    expect(hud.heartRate).toBe(0);
    expect(hud.pain).toBe(0);
  });
});

function mount(opts = {}) {
  const root = document.createElement("div");
  document.body.append(root);
  const hud = createStatusHud(root, opts);
  return { root, hud };
}

const base = {
  emotion: "neutral",
  intensity: 0.6,
  fatigue: 52,
  heartRate: 50,
  temp: 50,
  pain: 0,
};

describe("createStatusHud", () => {
  it("モックと同じクラス・data 属性で DOM を組む", () => {
    const { root, hud } = mount();
    expect(root.querySelector(".avatar-status")).toBe(hud.el);
    const emo = hud.el.querySelector(".hud-row.hud-emotion");
    expect(emo.dataset.stat).toBe("emotion");
    expect(emo.querySelector(".hud-eval")).not.toBeNull();
    expect(emo.querySelector(".hud-gauge > i")).not.toBeNull();
    expect(emo.querySelector(".hud-ico")).not.toBeNull();
    expect(emo.querySelector(".hud-lbl")).not.toBeNull();
    expect(emo.querySelector(".hud-delta")).not.toBeNull();
    expect(emo.querySelector(".hud-eval-num")).not.toBeNull();
    for (const stat of ["fatigue", "heartRate", "temp", "pain"]) {
      const el = hud.el.querySelector(`.hud-stat[data-stat="${stat}"]`);
      expect(el).not.toBeNull();
      expect(el.querySelector(".hud-top .hud-num")).not.toBeNull();
      expect(el.querySelector(".hud-bar > i")).not.toBeNull();
    }
    hud.dispose();
    expect(root.querySelector(".avatar-status")).toBeNull();
  });

  it("初回 update（animate:false）は無演出で値を反映する", () => {
    const { hud } = mount();
    hud.update(base, { animate: false });
    expect(hud.el.querySelector(".hud-eval").textContent).toBe("neutral");
    expect(hud.el.querySelector(".hud-eval-num").textContent).toBe("0.60");
    expect(hud.el.querySelector(".hud-gauge > i").style.width).toBe("60%");
    expect(hud.el.querySelector('.hud-stat[data-stat="fatigue"] .hud-num').textContent).toBe("52");
    expect(hud.el.querySelector('.hud-stat[data-stat="fatigue"] .hud-bar > i').style.width).toBe("52%");
    expect(hud.el.querySelector(".hud-flash")).toBeNull();
    expect(hud.el.querySelector(".hud-delta.show")).toBeNull();
    hud.dispose();
  });

  it("animate の update は差分のある項目だけフラッシュと差分表示を付ける", () => {
    const { hud } = mount();
    hud.update(base, { animate: false });
    hud.update(
      { ...base, emotion: "joy", intensity: 0.78, fatigue: 58, heartRate: 64, pain: 3 },
      { animate: true },
    );
    const emo = hud.el.querySelector(".hud-emotion");
    expect(emo.dataset.emotion).toBe("joy");
    expect(emo.querySelector(".hud-eval").textContent).toBe("joy");
    expect(emo.classList.contains("hud-flash")).toBe(true);
    expect(emo.querySelector(".hud-delta").textContent).toBe("+0.18");
    expect(emo.querySelector(".hud-delta").classList.contains("show")).toBe(true);

    const fatigue = hud.el.querySelector('.hud-stat[data-stat="fatigue"]');
    expect(fatigue.classList.contains("hud-flash")).toBe(true);
    expect(fatigue.querySelector(".hud-delta").textContent).toBe("+6");
    expect(fatigue.querySelector(".hud-bar > i").style.width).toBe("58%");

    const temp = hud.el.querySelector('.hud-stat[data-stat="temp"]');
    expect(temp.classList.contains("hud-flash")).toBe(false);
    expect(temp.querySelector(".hud-delta").classList.contains("show")).toBe(false);
    hud.dispose();
  });

  it("reduced-motion では演出なしで即時反映する", () => {
    const win = { matchMedia: () => ({ matches: true }) };
    const { hud } = mount({ win });
    hud.update(base, { animate: false });
    hud.update({ ...base, fatigue: 58, emotion: "joy" }, { animate: true });
    expect(hud.el.querySelector(".hud-flash")).toBeNull();
    expect(hud.el.querySelector(".hud-delta.show")).toBeNull();
    expect(hud.el.querySelector('.hud-stat[data-stat="fatigue"] .hud-num').textContent).toBe("58");
    hud.dispose();
  });

  it("欠損値は — とバー0で表示し、数値との差分演出をしない", () => {
    const { hud } = mount();
    hud.update({ ...base, fatigue: null }, { animate: false });
    const fatigue = hud.el.querySelector('.hud-stat[data-stat="fatigue"]');
    expect(fatigue.querySelector(".hud-num").textContent).toBe("—");
    expect(fatigue.querySelector(".hud-bar > i").style.width).toBe("0%");
    hud.update({ ...base, fatigue: 58 }, { animate: true });
    expect(fatigue.classList.contains("hud-flash")).toBe(false);
    expect(fatigue.querySelector(".hud-num").textContent).toBe("58");
    hud.dispose();
  });

  it("連打しても rAF をキャンセルして壊れない", () => {
    const cancel = vi.fn();
    const raf = vi.fn(() => 1);
    vi.useFakeTimers();
    try {
      const { hud } = mount({ win: { requestAnimationFrame: raf, cancelAnimationFrame: cancel, performance: { now: () => 0 } } });
      hud.update(base, { animate: false });
      hud.update({ ...base, fatigue: 55 }, { animate: true });
      hud.update({ ...base, fatigue: 58 }, { animate: true });
      hud.update({ ...base, fatigue: 60 }, { animate: true });
      expect(cancel).toHaveBeenCalled();
      hud.dispose();
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });
});
