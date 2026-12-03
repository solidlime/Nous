/* 認証の鍵の扱い。実際に踏んだ罠を固定する。
 *
 * 2026-12-04: `?token=<新しい鍵>` を付けて開いたのに `{"detail":"Invalid API key"}` のまま
 * だった。localStorage に古い鍵が残っていて、`apiToken()` が URL を読まずに
 * それを返していたため。localStorage を手で消すまで復帰しない。
 * 旧画面（static/core/auth.js:121）は 401 で鍵を捨てていたので、同じ振る舞いに戻す。
 */
import { apiToken, get } from "./core.js";

beforeEach(() => {
  localStorage.clear();
  vi.unstubAllGlobals();
});

function stubFetch(status, body) {
  const calls = [];
  vi.stubGlobal("fetch", (path, init) => {
    calls.push({ path, init });
    return Promise.resolve({
      ok: status >= 200 && status < 300,
      status,
      statusText: String(status),
      text: () => Promise.resolve(JSON.stringify(body)),
    });
  });
  return calls;
}

describe("apiToken", () => {
  it("URL の ?token= を拾って保存し、URL からは外す", () => {
    window.history.replaceState({}, "", "/?token=abc123");
    expect(apiToken()).toBe("abc123");
    expect(localStorage.getItem("nousApiKey")).toBe("abc123");
    expect(window.location.search).toBe("");
    window.history.replaceState({}, "", "/");
  });

  it("保存済みがあれば URL より優先する", () => {
    localStorage.setItem("nousApiKey", "saved");
    window.history.replaceState({}, "", "/?token=fromurl");
    expect(apiToken()).toBe("saved");
    window.history.replaceState({}, "", "/");
  });

  it("どちらも無ければ空文字", () => {
    window.history.replaceState({}, "", "/");
    expect(apiToken()).toBe("");
  });
});

describe("401 の扱い", () => {
  it("401 で保存済みの鍵を捨てる（次の ?token= で復帰できる）", async () => {
    localStorage.setItem("nousApiKey", "stale");
    stubFetch(401, { detail: "Invalid API key" });

    const res = await get("/api/personas");

    expect(res.ok).toBe(false);
    expect(res.status).toBe(401);
    expect(localStorage.getItem("nousApiKey")).toBeNull();
  });

  it("401 の後、URL の新しい鍵で送り直せる", async () => {
    localStorage.setItem("nousApiKey", "stale");
    stubFetch(401, { detail: "Invalid API key" });
    await get("/api/personas");

    // 鍵を捨てたので、次の ?token= が読まれる。
    window.history.replaceState({}, "", "/?token=fresh");
    expect(apiToken()).toBe("fresh");
    window.history.replaceState({}, "", "/");
  });

  it("401 の直後に新しい鍵で1回だけ送り直す", async () => {
    // 捨てるだけだと、その画面はエラー表示のまま止まる（実測）。
    localStorage.setItem("nousApiKey", "stale");
    window.history.replaceState({}, "", "/?token=fresh");
    // 1回目は 401、2回目は 200。
    let n = 0;
    const seen = [];
    vi.stubGlobal("fetch", (path, init) => {
      n += 1;
      seen.push(init?.headers?.Authorization || "");
      const status = n === 1 ? 401 : 200;
      return Promise.resolve({
        ok: status === 200,
        status,
        statusText: String(status),
        text: () => Promise.resolve(JSON.stringify(status === 200 ? { personas: [] } : { detail: "Invalid API key" })),
      });
    });

    const res = await get("/api/personas");

    expect(res.ok).toBe(true);
    expect(seen).toHaveLength(2);
    // 1回目は古い鍵、2回目は URL の新しい鍵。
    expect(seen[0]).toBe("Bearer stale");
    expect(seen[1]).toBe("Bearer fresh");
    window.history.replaceState({}, "", "/");
  });

  it("鍵が無ければ 401 でも送り直さない（無限ループにしない）", async () => {
    let n = 0;
    vi.stubGlobal("fetch", () => {
      n += 1;
      return Promise.resolve({
        ok: false,
        status: 401,
        statusText: "401",
        text: () => Promise.resolve(JSON.stringify({ detail: "Invalid API key" })),
      });
    });
    window.history.replaceState({}, "", "/");

    const res = await get("/api/personas");

    expect(res.ok).toBe(false);
    expect(n).toBe(1);
  });

  it("200 では鍵を捨てない", async () => {
    localStorage.setItem("nousApiKey", "good");
    stubFetch(200, { personas: [] });

    await get("/api/personas");

    expect(localStorage.getItem("nousApiKey")).toBe("good");
  });
});
