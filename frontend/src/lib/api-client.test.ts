import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { apiToken, saveToken, get, upload, fetchHealth, post } from "../api/client";

const okJson = (data: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  statusText: status === 401 ? "Unauthorized" : "OK",
  text: async () => JSON.stringify(data),
});

describe("api client", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    localStorage.removeItem("nousApiKey");
    history.replaceState(null, "", "/");
    (window as unknown as { prompt: () => string }).prompt = () => "";
  });
  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("captures ?token= from URL, saves it, and strips it from the address bar", () => {
    history.replaceState(null, "", "/?token=tok%20123&tab=memory");
    expect(apiToken()).toBe("tok 123");
    expect(localStorage.getItem("nousApiKey")).toBe("tok 123");
    expect(location.search).not.toContain("token=");
    expect(location.search).toContain("tab=memory");
  });

  it("401 on get clears old token, prompts, and retries once with new token", async () => {
    saveToken("old");
    const prompt = vi.fn().mockReturnValue("new-token");
    (window as unknown as { prompt: typeof prompt }).prompt = prompt;
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(okJson({ error: { message: "Invalid API key" } }, 401))
      .mockResolvedValueOnce(okJson({ hello: "world" }));
    vi.stubGlobal("fetch", fetchMock);

    const res = await get<{ hello: string }>("/api/personas");
    expect(res).toEqual({ ok: true, data: { hello: "world" } });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(prompt).toHaveBeenCalledTimes(1);
    const secondHeaders = fetchMock.mock.calls[1][1].headers as Headers;
    expect(secondHeaders.get("Authorization")).toBe("Bearer new-token");
  });

  it("401 on upload retries once after re-prompt", async () => {
    saveToken("old");
    const prompt = vi.fn().mockReturnValue("fresh");
    (window as unknown as { prompt: typeof prompt }).prompt = prompt;
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(okJson({ detail: "Invalid API key" }, 401))
      .mockResolvedValueOnce(okJson({ id: "file-1" }));
    vi.stubGlobal("fetch", fetchMock);

    const file = new Blob(["x"], { type: "text/plain" });
    const res = await upload<{ id: string }>("/api/files", file);
    expect(res).toEqual({ ok: true, data: { id: "file-1" } });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][1].body).toBeInstanceOf(FormData);
  });

  it("passes AbortSignal to fetch for get, post and upload", async () => {
    saveToken("t");
    const fetchMock = vi.fn().mockImplementation(async () => okJson({}));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();
    const { signal } = controller;

    await get("/api/x", signal);
    expect(fetchMock.mock.calls[0][1].signal).toBe(signal);

    await post("/api/x", { a: 1 }, signal);
    expect(fetchMock.mock.calls[1][1].signal).toBe(signal);

    await upload("/api/up", new Blob(["a"]), "file", signal);
    expect(fetchMock.mock.calls[2][1].signal).toBe(signal);
  });

  it("returns ok:false on 401 without a token instead of throwing", async () => {
    const fetchMock = vi.fn().mockResolvedValue(okJson({ detail: "nope" }, 401));
    vi.stubGlobal("fetch", fetchMock);
    const res = await get("/api/x");
    expect(res.ok).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("fetchHealth returns data on ok and null on failure", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(okJson({ status: "ok" }))
      .mockResolvedValueOnce(okJson({ detail: "down" }, 500));
    vi.stubGlobal("fetch", fetchMock);
    expect(await fetchHealth()).toEqual({ status: "ok" });
    expect(await fetchHealth()).toBeNull();
  });
});
