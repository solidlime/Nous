/* 端末パネル（#296）の JS 単体。実 fetch は使わず、DOM の振る舞いだけを見る。 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { state } from "../../lib/core.js";
import { terminalPanel } from "./terminal.js";

function json(body, status = 200) {
  return { ok: status < 400, status, statusText: "OK", text: async () => JSON.stringify(body) };
}

const mount = () => {
  const root = document.createElement("div");
  document.body.append(root);
  root.append(terminalPanel());
  return { root, input: root.querySelector("input"), out: root.querySelector("pre") };
};

const submit = (input, value) => {
  input.value = value;
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
};

const press = (input, key) => input.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));

beforeEach(() => {
  localStorage.clear();
  state.persona = "herta";
  state.personaNames = { herta: "ヘルタ" };
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

describe("端末パネル", () => {
  it("clear は出力を消してサーバーへ送らない", () => {
    const fetchMock = vi.fn(async () => json({ status: "ok", exit_code: 0, stdout_tail: "x\n" }));
    vi.stubGlobal("fetch", fetchMock);
    const { input, out } = mount();

    submit(input, "clear");

    expect(fetchMock).not.toHaveBeenCalled();
    expect(out.textContent).toBe("");
  });

  it("help は使い方を出してサーバーへ送らない", () => {
    const fetchMock = vi.fn(async () => json({ status: "ok" }));
    vi.stubGlobal("fetch", fetchMock);
    const { input, out } = mount();

    submit(input, "help");

    expect(fetchMock).not.toHaveBeenCalled();
    expect(out.textContent).toContain("clear");
  });

  it("空のコマンドは無視する", () => {
    const fetchMock = vi.fn(async () => json({ status: "ok" }));
    vi.stubGlobal("fetch", fetchMock);
    const { input } = mount();

    submit(input, "   ");

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("入力欄の案内とクリアボタンがある", () => {
    const { root, input, out } = mount();
    expect(input.getAttribute("placeholder")).toBe("コマンドを入力 (↑↓ 履歴)");
    const btn = root.querySelector(".term-bar .term-clear");
    expect(btn).not.toBeNull();
    expect(btn.getAttribute("aria-label")).toBe("出力を消す");
    out.append(document.createTextNode("残骸"));
    btn.click();
    expect(out.textContent).toBe("");
  });

  it("履歴は localStorage に残り、次の端末でも辿れる", () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ status: "ok", exit_code: 0, stdout_tail: "" })));
    const first = mount();
    submit(first.input, "help");
    expect(JSON.parse(localStorage.getItem("nous.term.history"))).toEqual(["help"]);
    document.body.innerHTML = "";

    const second = mount();
    press(second.input, "ArrowUp");
    expect(second.input.value).toBe("help");
  });

  it("書きかけを保ったまま履歴を下りると書きかけへ戻る", () => {
    const { input } = mount();
    submit(input, "help");
    input.value = "ls -la";
    press(input, "ArrowUp");
    expect(input.value).toBe("help");
    press(input, "ArrowDown");
    expect(input.value).toBe("ls -la");
  });

  it("履歴を ↑↓ で辿る", () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ status: "ok", exit_code: 0, stdout_tail: "" })));
    const { input } = mount();

    submit(input, "help");
    submit(input, "clear");
    press(input, "ArrowUp");
    expect(input.value).toBe("clear");
    press(input, "ArrowUp");
    expect(input.value).toBe("help");
    press(input, "ArrowDown");
    expect(input.value).toBe("clear");
    press(input, "ArrowDown");
    expect(input.value).toBe("");
  });

  it("実行中は二重送信しない", () => {
    const pending = [];
    const fetchMock = vi.fn(
      () =>
        new Promise((resolve) => {
          pending.push(() =>
            resolve(json({ status: "ok", exit_code: 0, stdout_tail: "ok\n", stderr_tail: "" })),
          );
        }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { root, input } = mount();

    submit(input, "ls");
    submit(input, "ls");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(root.textContent).toContain("実行中");
    expect(input.disabled).toBe(true);
    pending.forEach((done) => done());
  });

  it("HTTP 失敗は赤系の行で出し、UI を壊さない", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ error: { message: "sandbox unavailable" } }, 503)));
    const { input, out } = mount();

    submit(input, "ls");
    await vi.waitFor(() => expect(out.querySelector(".term-err")).not.toBeNull());

    expect(out.querySelector(".term-err").textContent).toContain("sandbox unavailable");
    expect(input.disabled).toBe(false);
  });
});
