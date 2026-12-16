/* lib/core.js の器と通信。auth.test.js は鍵の扱い（保存・401・再送）だけを見るので、
 * ここは el() の組み立てと、本文からのエラー取り出し（errText）、api() の失敗形を見る。
 */
import { apiToken, clearToken, el, ensurePersona, get, post, savedPersona, state, switchPersona } from "./core.js";

beforeEach(() => {
  localStorage.clear();
  vi.unstubAllGlobals();
  window.history.replaceState({}, "", "/");
});

/** 呼ばれた回数と本文を記録する fetch の代役。 */
function stubFetch(status, body, calls = []) {
  vi.stubGlobal("fetch", (path, init) => {
    calls.push({ path, init });
    return Promise.resolve({
      ok: status >= 200 && status < 300,
      status,
      statusText: String(status),
      text: () => Promise.resolve(body == null ? "" : JSON.stringify(body)),
    });
  });
  return calls;
}

describe("apiToken", () => {
  it("token を外しても他のクエリは残す", () => {
    window.history.replaceState({}, "", "/?tab=dev&token=abc");
    expect(apiToken()).toBe("abc");
    expect(window.location.search).toBe("?tab=dev");
  });

  it("パーセントエンコードを戻し、前後の空白は捨てる", () => {
    window.history.replaceState({}, "", "/?token=%20a%2Bb%20");
    expect(apiToken()).toBe("a+b");
  });

  it("空の token は保存しない（古い鍵を空で潰さない）", () => {
    localStorage.setItem("nousApiKey", "");
    window.history.replaceState({}, "", "/?token=");
    expect(apiToken()).toBe("");
    expect(localStorage.getItem("nousApiKey")).toBe("");
  });
});

describe("clearToken", () => {
  it("保存済みの鍵を消す。二度目でも落ちない", () => {
    localStorage.setItem("nousApiKey", "old");
    clearToken();
    expect(localStorage.getItem("nousApiKey")).toBeNull();
    expect(() => clearToken()).not.toThrow();
  });
});

describe("el", () => {
  it("class は className、text は子のテキストノードにする", () => {
    const n = el("div", { class: "card wide" }, "a", 1);
    expect(n.className).toBe("card wide");
    expect(n.textContent).toBe("a1");
    expect(n.childNodes).toHaveLength(2);
    expect(n.childNodes[0].nodeType).toBe(3);
  });

  it("on* は属性ではなくリスナとして付く", () => {
    let hit = 0;
    const n = el("button", { onclick: () => (hit += 1) }, "x");
    n.click();
    expect(hit).toBe(1);
    expect(n.hasAttribute("onclick")).toBe(false);
  });

  it("true は空文字の属性、null/false は付けない", () => {
    const n = el("input", { disabled: true, "aria-label": "l", hidden: false, title: null });
    expect(n.getAttribute("disabled")).toBe("");
    expect(n.getAttribute("aria-label")).toBe("l");
    expect(n.hasAttribute("hidden")).toBe(false);
    expect(n.hasAttribute("title")).toBe(false);
  });

  it("子は配列を平坦化し、null/false を捨て、Node はそのまま入れる", () => {
    const kid = el("span", {}, "k");
    const n = el("div", {}, [kid, null, false], "t", [["nested"]]);
    expect(n.childNodes).toHaveLength(3);
    expect(n.firstChild).toBe(kid);
    expect(n.textContent).toBe("ktnested");
  });
});

describe("api() の失敗形", () => {
  it("本文の {error:{message}} を error に載せる", async () => {
    stubFetch(503, { error: { code: "busy", message: "混んでいる" }, detail: "raw" });
    const res = await get("/api/agents");
    expect(res).toEqual({ ok: false, status: 503, error: "混んでいる" });
  });

  it("error が文字列ならそれを、無ければ detail を使う", async () => {
    stubFetch(409, { error: "衝突" });
    expect((await get("/x")).error).toBe("衝突");
    stubFetch(410, { detail: "旧経路" });
    expect((await get("/x")).error).toBe("旧経路");
  });

  it("本文が空なら statusText に落ちる", async () => {
    stubFetch(500, null);
    expect((await get("/x")).error).toBe("500");
  });

  it("fetch が投げたら status 0 で返す（画面を止めない）", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new Error("offline")));
    expect(await get("/x")).toEqual({ ok: false, status: 0, error: "offline" });
  });

  it("401 が2回続いても送り直しは1回で止める", async () => {
    localStorage.setItem("nousApiKey", "stale");
    window.history.replaceState({}, "", "/?token=fresh");
    const calls = stubFetch(401, { detail: "Invalid API key" });

    const res = await get("/api/personas");

    expect(res.status).toBe(401);
    expect(calls).toHaveLength(2);
  });

  it("body があるときだけ Content-Type を付ける", async () => {
    const calls = stubFetch(200, {});
    await post("/api/x", { a: 1 });
    expect(calls[0].init.method).toBe("POST");
    expect(calls[0].init.headers["Content-Type"]).toBe("application/json");
    expect(calls[0].init.headers.Accept).toBe("application/json");
    expect(calls[0].init.body).toBe('{"a":1}');

    const calls2 = stubFetch(200, {});
    await get("/api/x");
    expect(calls2[0].init.headers["Content-Type"]).toBeUndefined();
  });
});

describe("ペルソナ選択の保存", () => {
  it("switchPersona は localStorage に保存し savedPersona で戻す", () => {
    switchPersona("alice");
    expect(savedPersona()).toBe("alice");
    expect(localStorage.getItem("nousPersona")).toBe("alice");
  });

  it("保存済みペルソナが一覧に無ければ先頭に戻す", async () => {
    localStorage.setItem("nousPersona", "ghost");
    state.persona = "ghost";
    state.personas = [];
    stubFetch(200, { personas: ["alice", "bob"] });
    expect(await ensurePersona()).toBe("alice");
  });
});
