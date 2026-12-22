/* lib/chat-layout.js の操作（CSS 変数・ドラッグ/キー・保存/復元）。
 * DOM とストレージは注入可能。jsdom は rect が 0 なので、モバイルのドラッグだけ
 * ステージの高さを差し替えて測る。 */
import { afterEach, describe, expect, it } from "vitest";

import { CHAT_LAYOUT_KEY, CHAT_LAYOUT_DEFAULTS, mountChatLayout } from "./chat-layout.js";

function memStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    map,
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
  };
}

function mount({ saved = null, storage = memStorage(), avatarHeight = 500 } = {}) {
  if (saved !== null) storage.setItem(CHAT_LAYOUT_KEY, saved);
  const body = document.createElement("div");
  body.className = "chat-body";
  const stage = document.createElement("div");
  stage.className = "avatar-stage";
  stage.getBoundingClientRect = () => ({ width: 300, height: avatarHeight, top: 0, left: 0, right: 300, bottom: avatarHeight });
  const main = document.createElement("div");
  main.className = "chat-main";
  body.append(stage, main);
  const head = document.createElement("header");
  head.className = "chat-head";
  document.body.append(head, body);
  const layout = mountChatLayout(body, { doc: document, storage, head });
  return { body, head, stage, layout, storage };
}

function pointer(target, type, x, y, opts = {}) {
  const buttons = opts.buttons ?? (type === "pointerup" || type === "pointercancel" ? 0 : 1);
  const ev = new MouseEvent(type, {
    clientX: x,
    clientY: y,
    button: 0,
    buttons,
    bubbles: true,
    cancelable: true,
  });
  Object.defineProperty(ev, "pointerId", { value: opts.pointerId ?? 1 });
  target.dispatchEvent(ev);
}

afterEach(() => {
  document.body.replaceChildren();
});

describe("mountChatLayout の既定値と保存", () => {
  it("既定値は avatarWidth=300 / logTop=0.8 / logMax=無制限 で CSS 変数に載る", () => {
    const { body, layout } = mount();
    expect(layout.getState()).toEqual(CHAT_LAYOUT_DEFAULTS);
    expect(CHAT_LAYOUT_DEFAULTS).toEqual({ avatarWidth: 300, logTop: 0.8, logMax: 0 });
    expect(body.style.getPropertyValue("--chat-avatar-w")).toBe("300px");
    expect(body.style.getPropertyValue("--chat-log-top")).toBe("0.8");
    expect(body.style.getPropertyValue("--chat-log-max")).toBe("");
  });

  it("localStorage から保存値を復元する", () => {
    const saved = JSON.stringify({ avatarWidth: 360, logTop: 0.65, logMax: 720 });
    const { body, head, layout } = mount({ saved });
    expect(layout.getState()).toEqual({ avatarWidth: 360, logTop: 0.65, logMax: 720 });
    expect(body.style.getPropertyValue("--chat-avatar-w")).toBe("360px");
    expect(body.style.getPropertyValue("--chat-log-top")).toBe("0.65");
    expect(body.style.getPropertyValue("--chat-log-max")).toBe("720px");
    expect(head.querySelector(".chat-width-range").value).toBe("720");
  });

  it("壊れた保存値は既定に戻す", () => {
    for (const bad of ["not json", "null", "[]", JSON.stringify({ avatarWidth: "x", logTop: {}, logMax: [] })]) {
      const { body, layout } = mount({ saved: bad });
      expect(layout.getState()).toEqual(CHAT_LAYOUT_DEFAULTS);
      expect(body.style.getPropertyValue("--chat-avatar-w")).toBe("300px");
      expect(body.style.getPropertyValue("--chat-log-top")).toBe("0.8");
    }
  });

  it("範囲外の数値は範囲に丸める", () => {
    const saved = JSON.stringify({ avatarWidth: 9999, logTop: 0.1, logMax: -5 });
    const { layout } = mount({ saved });
    expect(layout.getState()).toEqual({ avatarWidth: 520, logTop: 0.5, logMax: 0 });
  });

  it("storage が投げても落ちず既定で動く", () => {
    const storage = {
      getItem() { throw new Error("no"); },
      setItem() { throw new Error("no"); },
      removeItem() {},
    };
    const { layout } = mount({ storage });
    expect(layout.getState()).toEqual(CHAT_LAYOUT_DEFAULTS);
    expect(() => layout.setLogTop(0.7)).not.toThrow();
    expect(layout.getState().logTop).toBe(0.7);
  });
});

describe("デスクトップ: アバター幅のドラッグとキー", () => {
  it("横ハンドルをドラッグすると幅と保存値が変わる", () => {
    const { body, layout, storage } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    expect(handle.getAttribute("role")).toBe("separator");
    expect(handle.getAttribute("aria-label")).toBeTruthy();
    expect(handle.getAttribute("tabindex")).toBe("0");

    pointer(handle, "pointerdown", 400, 100);
    pointer(document, "pointermove", 460, 100);
    pointer(document, "pointerup", 460, 100);
    expect(layout.getState().avatarWidth).toBe(360);
    expect(body.style.getPropertyValue("--chat-avatar-w")).toBe("360px");
    expect(JSON.parse(storage.getItem(CHAT_LAYOUT_KEY)).avatarWidth).toBe(360);

    pointer(document, "pointermove", 600, 100);
    expect(layout.getState().avatarWidth).toBe(360);
  });

  it("pointercancel でドラッグを終える", () => {
    const { body, layout } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    pointer(handle, "pointerdown", 400, 100);
    pointer(document, "pointermove", 460, 100);
    pointer(document, "pointercancel", 460, 100);
    pointer(document, "pointermove", 600, 100);
    expect(layout.getState().avatarWidth).toBe(360);
  });

  it("別 pointerId の move / up は無視し、一致する pointerId の up で終える", () => {
    const { body, layout } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    pointer(handle, "pointerdown", 400, 100, { pointerId: 1 });
    pointer(document, "pointermove", 460, 100, { pointerId: 2 });
    expect(layout.getState().avatarWidth).toBe(300);
    pointer(document, "pointermove", 460, 100, { pointerId: 1 });
    expect(layout.getState().avatarWidth).toBe(360);
    pointer(document, "pointerup", 460, 100, { pointerId: 2 });
    pointer(document, "pointermove", 500, 100, { pointerId: 1 });
    expect(layout.getState().avatarWidth).toBe(400);
    pointer(document, "pointerup", 500, 100, { pointerId: 1 });
    pointer(document, "pointermove", 600, 100, { pointerId: 1 });
    expect(layout.getState().avatarWidth).toBe(400);
  });

  it("buttons が 0 の move はドラッグを終える（窓外で離した取りこぼし）", () => {
    const { body, layout } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    pointer(handle, "pointerdown", 400, 100);
    pointer(document, "pointermove", 460, 100, { buttons: 0 });
    pointer(document, "pointermove", 600, 100);
    expect(layout.getState().avatarWidth).toBe(300);
  });

  it("lostpointercapture でもドラッグを終える", () => {
    const { body, layout } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    pointer(handle, "pointerdown", 400, 100);
    pointer(document, "pointermove", 460, 100);
    const lost = new Event("lostpointercapture", { bubbles: true });
    Object.defineProperty(lost, "pointerId", { value: 1 });
    handle.dispatchEvent(lost);
    pointer(document, "pointermove", 600, 100);
    expect(layout.getState().avatarWidth).toBe(360);
  });

  it("横ハンドルは左右キーで動く", () => {
    const { body, layout } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true, cancelable: true }));
    expect(layout.getState().avatarWidth).toBe(316);
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
    expect(layout.getState().avatarWidth).toBe(300);
  });
});

describe("モバイル: ログ上端のドラッグとキー", () => {
  it("縦ハンドルをドラッグすると logTop と保存値が変わる", () => {
    const { body, layout, storage } = mount({ avatarHeight: 500 });
    const handle = body.querySelector(".chat-resizer-y");
    expect(handle.getAttribute("role")).toBe("separator");
    expect(handle.getAttribute("aria-orientation")).toBe("horizontal");
    expect(handle.getAttribute("aria-label")).toBeTruthy();

    pointer(handle, "pointerdown", 100, 400);
    pointer(document, "pointermove", 100, 450);
    pointer(document, "pointerup", 100, 450);
    expect(layout.getState().logTop).toBe(0.9);
    expect(body.style.getPropertyValue("--chat-log-top")).toBe("0.9");
    expect(JSON.parse(storage.getItem(CHAT_LAYOUT_KEY)).logTop).toBe(0.9);
  });

  it("縦ハンドルは上下キーで動き、0.5〜1.0 に収まる", () => {
    const { body, layout } = mount();
    const handle = body.querySelector(".chat-resizer-y");
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true, cancelable: true }));
    expect(layout.getState().logTop).toBe(0.75);
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    expect(layout.getState().logTop).toBe(0.8);
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    expect(layout.getState().logTop).toBe(1);
  });
});

describe("メッセージ列の最大幅", () => {
  it("スライダーで変わり、0 は無制限", () => {
    const { body, head, layout, storage } = mount();
    const range = head.querySelector(".chat-width-range");
    expect(range.getAttribute("aria-label")).toBeTruthy();
    range.value = "700";
    range.dispatchEvent(new Event("input", { bubbles: true }));
    expect(layout.getState().logMax).toBe(700);
    expect(body.style.getPropertyValue("--chat-log-max")).toBe("700px");
    expect(JSON.parse(storage.getItem(CHAT_LAYOUT_KEY)).logMax).toBe(700);

    range.value = "0";
    range.dispatchEvent(new Event("input", { bubbles: true }));
    expect(layout.getState().logMax).toBe(0);
    expect(body.style.getPropertyValue("--chat-log-max")).toBe("");
  });
  it("logMax は step=20 に丸める", () => {
    const saved = JSON.stringify({ logMax: 713 });
    const { layout, body } = mount({ saved });
    expect(layout.getState().logMax).toBe(720);
    expect(body.style.getPropertyValue("--chat-log-max")).toBe("720px");
  });
});

describe("dispose", () => {
  it("生成した要素とリスナを外す", () => {
    const { body, head, layout } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    const removeSpy = [];
    const origRemove = document.removeEventListener.bind(document);
    document.removeEventListener = (type, fn, opts) => {
      removeSpy.push(type);
      return origRemove(type, fn, opts);
    };
    try {
      pointer(handle, "pointerdown", 400, 100);
      layout.dispose();
      pointer(document, "pointermove", 460, 100);
      expect(layout.getState().avatarWidth).toBe(300);
      expect(removeSpy).toContain("pointermove");
      expect(removeSpy).toContain("pointerup");
    } finally {
      document.removeEventListener = origRemove;
    }
    expect(body.querySelector(".chat-resizer-x")).toBeNull();
    expect(body.querySelector(".chat-resizer-y")).toBeNull();
    expect(head.querySelector(".chat-width-range")).toBeNull();
  });

  it("dispose は chatBody の CSS 変数を外す", () => {
    const { body, layout } = mount();
    body.style.setProperty("--chat-log-max", "700px");
    layout.dispose();
    expect(body.style.getPropertyValue("--chat-avatar-w")).toBe("");
    expect(body.style.getPropertyValue("--chat-log-top")).toBe("");
    expect(body.style.getPropertyValue("--chat-log-max")).toBe("");
  });

  it("dispose 後のキーとスライダーは効かない", () => {
    const { body, head, layout } = mount();
    const handle = body.querySelector(".chat-resizer-x");
    const range = head.querySelector(".chat-width-range");
    layout.dispose();
    handle.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    range.value = "700";
    range.dispatchEvent(new Event("input", { bubbles: true }));
    expect(layout.getState()).toEqual(CHAT_LAYOUT_DEFAULTS);
  });
});
