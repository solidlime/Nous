/* 新画面の SSE 購読。サーバー再起動（epoch 交代）で沈黙しないことを固定する。
 * 2026-11-21 に旧画面で freeze した機構そのものなので、基線更新の1行を守る。
 */
import { subscribeEvents } from "./events.js";

const instances = [];

function fakeES(url) {
  const es = {
    url,
    closed: false,
    onopen: null,
    onmessage: null,
    onerror: null,
    close() {
      this.closed = true;
    },
    // id 付きイベントを1つ流す。
    emit(id, payload) {
      this.onmessage?.({ lastEventId: id, data: JSON.stringify(payload) });
    },
  };
  instances.push(es);
  return es;
}

beforeEach(() => {
  instances.length = 0;
  localStorage.clear();
  vi.stubGlobal("EventSource", function (url) {
    return fakeES(url);
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("epoch が変わってもその後のイベントは捨てられない", () => {
  const got = [];
  const status = [];
  const sub = subscribeEvents("herta", (e) => got.push(e), (s) => status.push(s));

  instances[0].emit("100:5", { type: "text_delta", content: "a" });
  // サーバー再起動で epoch が 200 に変わり、seq は 1 に戻る。
  instances[0].emit("200:1", { type: "text_delta", content: "b" });
  // 同じ epoch の続きは通る（ここが旧実装で永久に落ちていた）。
  instances[0].emit("200:2", { type: "text_delta", content: "c" });

  expect(got.map((e) => e.content)).toEqual(["a", "b", "c"]);
  expect(status).toContain("epoch-changed");
  expect(sub.lastId).toBe("200:2");
  sub.close();
});

test("再接続は現在の基線を last_seq で送る", () => {
  vi.useFakeTimers();
  const sub = subscribeEvents("herta", () => {}, () => {});
  instances[0].emit("100:5", { type: "done" });

  instances[0].onerror?.();
  vi.advanceTimersByTime(600);

  expect(instances).toHaveLength(2);
  expect(instances[1].url).toContain("last_seq=100%3A5");
  sub.close();
});
