/* 開発タブの実マウント。ドックを本物の DOM に組み終えた後で、pi の setWidget が
 * 隠しパネル（#dock-widget / #widget-body）を開いて本文を書けることを見る。
 * shell.test.js は手作り HTML で uiEvent 単体を見る。ここは「実画面の経路」だけ。 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { state } from "../lib/core.js";
import { uiEvent } from "../lib/shell.js";
import { loadDev } from "./dev.js";

// 会話タブのアバターを live 表示で観測するための偽エンジン（#327）。
// jsdom は WebGL2 非対応なので、WebGL2RenderingContext を差した時だけ使われる。
const engineLog = vi.hoisted(() => ({ renders: [], disposed: 0 }));
vi.mock("../vendor/langcore/engine.js", () => ({
  parseRigManifest: (rig, packId) => ({ rig, packId }),
  Live2DWebGLRenderer: class {
    async loadRig() {}
    render(params) {
      engineLog.renders.push(params);
    }
    dispose() {
      engineLog.disposed += 1;
    }
  },
  createDefaultParams: () => ({ ParamEyeLOpen: 1, ParamEyeROpen: 1, ParamBodyPosY: 0 }),
  EXPRESSION_PRESETS: [{ id: "default", params: {} }],
}));

// アバターのモーション再生を観測する（#378）。実体はそのまま使う。
const stageLog = vi.hoisted(() => ({ motions: [] }));
vi.mock("../lib/avatar-stage.js", async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    createAvatarStage: (...args) => {
      const s = actual.createAvatarStage(...args);
      return {
        ...s,
        playMotion: (name) => {
          stageLog.motions.push(name);
          return s.playMotion(name);
        },
      };
    },
  };
});

// 読み上げ（chibi-tts）を差し替えて、どちらの経路に入ったかだけを見る。
const chibiLog = vi.hoisted(() => ({ speak: vi.fn() }));
vi.mock("../lib/chibi-tts.js", async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, createChibiTts: () => ({ speak: chibiLog.speak }) };
});

function json(body) {
  return { ok: true, status: 200, statusText: "OK", text: async () => JSON.stringify(body) };
}

/** loadDev が踏む GET を URL 前方一致で返す。足りない口は空で返す。 */
function stubFetch() {
  return vi.fn(async (url) => {
    const u = String(url);
    if (u === "/api/personas") return json({ personas: [{ id: "herta", role: "owner" }] });
    if (u.endsWith("/sessions")) return json({ sessions: [] });
    if (u.includes("/sessions/")) return json({ messages: [] });
    if (u === "/api/inbox/timeline") return json({ threads: [] });
    if (u === "/api/dev/approvals") return json({ approvals: [] });
    return json({});
  });
}

beforeEach(() => {
  localStorage.clear();
  state.persona = null;
  state.personas = [];
  state.personaRoles = {};
  state.personaNames = {};
  state.session = "main";
  vi.stubGlobal("fetch", stubFetch());
  stageLog.motions.length = 0;
  // dev.js は購読と追従に実物を使う。jsdom には無いので最低限だけ差す。
  vi.stubGlobal(
    "EventSource",
    class {
      constructor() {}
      close() {}
    },
  );
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});

let urlRestore = null;

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
  urlRestore?.();
  urlRestore = null;
});

describe("sessionsPanel のエラー通知", () => {
  it("注入された sysmsg に保存失敗を渡す（モジュールスコープの sysmsg は無い）", async () => {
    const { sessionsPanel } = await import("./dev/sessions.js");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.endsWith("/sessions")) return json({ sessions: [{ session_id: "s1", title: "会話", count: 1 }] });
        return { ok: false, status: 500, statusText: "Server Error", text: async () => JSON.stringify({ detail: "boom" }) };
      }),
    );
    const seen = [];
    const box = sessionsPanel("herta", (t) => seen.push(t));
    document.body.append(box);
    await vi.waitFor(() => {
      if (!box.querySelector("[data-session]")) throw new Error("まだ描いていない");
    });
    box.querySelector('button[title="JSON で保存する"]').click();
    await vi.waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0]).toContain("保存に失敗: boom");
  });
});

describe("mountDock 実マウント後の setWidget", () => {
  it("隠しウィジェットを開き、題と本文を書く", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const panel = root.querySelector("#dock-widget");
    expect(panel).not.toBeNull();
    expect(panel.hidden).toBe(true);
    expect(root.querySelector("#widget-body")).not.toBeNull();

    uiEvent("setWidget", { title: "予算", content: "残 62%" });

    expect(panel.hidden).toBe(false);
    expect(panel.style.display).toBe("");
    expect(panel.querySelector(".dhead .t").textContent).toBe("予算");
    expect(root.querySelector("#widget-body").textContent).toBe("残 62%");
  });
});

/* #304: 添付ボタンが入力欄の左上に浮いていた。ツール行（.composer-tools）へ寄せる。
 * 「最新へ」はメッセージ列の外に置く（最終行に被せない）。 */
describe("コンポーザの配置（#304）", () => {
  const mount = async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    return root;
  };

  it("添付ボタンはツール行に載り、入力欄の行には残らない", async () => {
    const root = await mount();
    expect(root.querySelector(".composer-tools .attach-btn")).not.toBeNull();
    expect(root.querySelector(".composer-bar .chat-input > .attach-btn")).toBeNull();
  });

  it("送信・停止・添付はアイコンのみで、読み上げ名を aria-label と title に持つ（#363）", async () => {
    const root = await mount();
    const check = (sel, iconName, label) => {
      const b = root.querySelector(sel);
      expect(b).not.toBeNull();
      expect(b.textContent).toBe("");
      expect(b.querySelector("svg.icon").dataset.icon).toBe(iconName);
      expect(b.getAttribute("aria-label")).toBe(label);
      expect(b.getAttribute("title")).toBeTruthy();
      expect(b.classList.contains("icon-btn")).toBe(true);
    };
    check(".composer-bar .chat-input .send-btn", "send", "送信");
    check(".composer-bar .chat-input .stop-btn", "stop", "停止");
    check(".composer-tools .attach-btn", "attach", "添付");
  });

  it("憑依のボタン・バナーを持たず、状態 API も叩かない（#364）", async () => {
    const root = await mount();
    expect(root.querySelector(".possess-btn")).toBeNull();
    expect(root.querySelector(".possess-banner")).toBeNull();
    expect(root.querySelector(".composer-tools .steer-btn")).not.toBeNull();
    expect(root.querySelector(".composer-tools .follow-btn")).not.toBeNull();
    expect(fetch.mock.calls.some(([u]) => String(u).includes("/api/dev/possess"))).toBe(false);
  });

  it("「最新へ」はメッセージ列の外（流れの中）に置く", async () => {
    const root = await mount();
    const btn = root.querySelector(".jump-latest");
    expect(btn).not.toBeNull();
    expect(btn.closest(".msgs")).toBeNull();
    expect(btn.parentElement.querySelector(".msgs")).not.toBeNull();
  });
});

describe("ドックの中身（モック 470–660行の構造）", () => {
  const mount = async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    return root;
  };

  it("カンバンは読み込み前、3列の骨組みだけを出す（空を捏造しない）", async () => {
    const root = await mount();
    const k = root.querySelector("#dock-kanban .kanban");
    expect(k).not.toBeNull();
    expect([...k.querySelectorAll(".kcol h3")].map((h) => h.textContent)).toEqual([
      "TODO",
      "DOING",
      "DONE",
    ]);
    expect(k.querySelector(".kcard")).toBeNull();
    expect(root.querySelector("#dock-kanban .muted")).not.toBeNull();
  });

  it("会話の絞り込みは .card の中の .chat-input に載る（UA 既定の箱を出さない）", async () => {
    const root = await mount();
    const box = root.querySelector("#dock-sessions .card");
    expect(box).not.toBeNull();
    const row = box.querySelector(".chat-input");
    expect(row).not.toBeNull();
    const find = row.querySelector("input.sess-find");
    expect(find).not.toBeNull();
    expect(find.getAttribute("type")).toBe("text");
  });

  it("レール開閉のアイコンは文字ではなく線画（#302）", async () => {
    const root = await mount();
    const btn = root.querySelector(".rail-toggle");
    // 読み上げは今までどおり aria-label が担う（svg は aria-hidden）。
    expect(btn.getAttribute("aria-label")).toBe("会話の一覧を開閉する");
    expect(btn.querySelector("svg.icon").dataset.icon).toBe("menu");
    expect(btn.textContent).toBe("");
  });

  it("承認1件は .card.approval の3列（kv / hash / 操作）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u === "/api/personas") return json({ personas: [{ id: "herta", role: "owner" }] });
        if (u.endsWith("/sessions")) return json({ sessions: [] });
        if (u.includes("/sessions/")) return json({ messages: [] });
        if (u === "/api/inbox/timeline") return json({ threads: [] });
        if (u === "/api/dev/approvals")
          return json({
            approvals: [
              {
                approval_id: "ap1",
                project: "nous",
                summary: "job j-207 — 低残高警告の修正",
                status: "pending",
                base_commit: "5b51e95aaaaaaaa",
                diff_hash: "906e8dbbbbbbbb",
              },
            ],
          });
        return json({});
      }),
    );
    const root = await mount();
    const card = root.querySelector("#dock-approvals .card.approval");
    expect(card).not.toBeNull();
    expect(card.querySelector(".grid.three")).not.toBeNull();
    expect(card.querySelector("dl.kv dd").textContent).toBe("nous");
    expect(card.querySelector('input[type="text"]').value).toBe("906e8dbbbbbbbb");
    const btns = [...card.querySelectorAll(".actions button")];
    expect(btns.map((b) => b.className)).toEqual([
      "btn",
      "btn ghost",
      "btn ghost",
    ]);
  });
});


/* カンバン（計画書 plans/2026-12-06-nous-kanban.md の UI 節）。3列を実データで描く。 */
describe("カンバン（実データ）", () => {
  const BOARD = {
    project: "nous",
    columns: {
      todo: [{ id: 7, body: "請求書を送る", col: "todo", priority: 2, labels: "経理" }],
      doing: [],
      done: [{ id: 3, body: "見積もり", col: "done", priority: 0, labels: "" }],
    },
  };

  /** 既存の GET 群はそのまま、/api/kanban だけを差し替えて呼び出しを記録する。 */
  function kanbanStub(calls, columns = BOARD.columns) {
    const base = stubFetch();
    return vi.fn(async (url, init) => {
      const u = String(url);
      if (u === "/api/kanban") return json({ projects: ["nous"] });
      if (!u.startsWith("/api/kanban/")) return base(url, init);
      calls.push({ url: u, method: (init && init.method) || "GET", body: init && init.body });
      if (u === "/api/kanban/nous/cards") return json({ card: { id: 9 } });
      if (u.includes("/cards/")) return json({ card: { id: 7 }, removed: true });
      return json({ project: "nous", columns });
    });
  }

  const mount = async (calls, columns) => {
    localStorage.clear();
    vi.stubGlobal("fetch", kanbanStub(calls, columns));
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    return root;
  };

  it("GET の 3 列を .kcard で描く（title と meta）", async () => {
    const calls = [];
    const root = await mount(calls);
    await vi.waitFor(() => expect(root.querySelector("#dock-kanban .kcard")).not.toBeNull());

    const [todo] = root.querySelectorAll("#dock-kanban .kcol");
    const card = todo.querySelector(".kcard");
    expect(card.querySelector(".title").textContent).toBe("請求書を送る");
    const meta = card.querySelector(".meta").textContent;
    expect(meta).toContain("#7");
    expect(meta).toContain("経理");
    expect(meta).toContain("!2");
    // 移動と編集のアイコンも線画（#302）。文字（← → ✎）はフォント依存で化ける。
    const moves = ["prev", "next"].map((d) => card.querySelector(`[data-move="${d}"] svg`));
    expect(moves.map((sv) => sv && sv.dataset.icon)).toEqual(["arrowLeft", "arrowRight"]);
    expect(card.querySelector('[data-act="edit"] svg').dataset.icon).toBe("pencil");
    // 空の DOING は「空」、DONE には次の列が無いので → を押させない。
    expect(root.querySelectorAll("#dock-kanban .kcol")[1].querySelector(".muted").textContent).toBe("空");
    expect(card.querySelector('[data-move="prev"]').disabled).toBe(true);
    expect(root.querySelectorAll("#dock-kanban .kcol")[2].querySelector('[data-move="next"]').disabled).toBe(true);
    expect(calls.filter((c) => c.method === "GET" && c.url === "/api/kanban/nous")).toHaveLength(1);
  });

  it("→ は PUT /cards/{id} に {col: doing} を送り、成功後に取り直す", async () => {
    const calls = [];
    const root = await mount(calls);
    await vi.waitFor(() => expect(root.querySelector("#dock-kanban .kcard")).not.toBeNull());

    root.querySelector('#dock-kanban .kcard [data-move="next"]').click();

    await vi.waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1));
    const sent = calls.find((c) => c.method === "PUT");
    expect(sent.url).toBe("/api/kanban/nous/cards/7");
    expect(JSON.parse(sent.body)).toEqual({ col: "doing" });
    await vi.waitFor(() =>
      expect(calls.filter((c) => c.method === "GET" && c.url === "/api/kanban/nous")).toHaveLength(2),
    );
  });

  it("追加フォームは POST /cards に body を送る", async () => {
    const calls = [];
    const root = await mount(calls);
    await vi.waitFor(() => expect(root.querySelector("#dock-kanban .kcard")).not.toBeNull());

    const panel = root.querySelector("#dock-kanban");
    panel.querySelector('input[placeholder="やること"]').value = "見積もりを出す";
    panel.querySelector('[data-act="add"]').click();

    await vi.waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1));
    const sent = calls.find((c) => c.method === "POST");
    expect(sent.url).toBe("/api/kanban/nous/cards");
    expect(JSON.parse(sent.body)).toEqual({ body: "見積もりを出す" });
  });

  it("API が落ちたら理由を .muted に出し、空の列にしない", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.startsWith("/api/kanban/")) return { ok: false, status: 500, statusText: "Server Error", text: async () => "" };
        return stubFetch()(url);
      }),
    );
    await loadDev(root, {});
    await vi.waitFor(() =>
      expect(root.querySelector("#dock-kanban .muted").textContent).toContain("Server Error"),
    );
    expect(root.querySelector("#dock-kanban .kcard")).toBeNull();
  });
});

/* #287 ファイル名検索。`?q=` は根を再帰探索した結果（path は根からの相対）を返す。 */
describe("ファイル検索（#287）", () => {
  const findStub = () =>
    vi.fn(async (url) => {
      const u = String(url);
      if (u.startsWith("/api/dev/files")) {
        const q = new URL(u, "http://x").searchParams.get("q");
        if (q) {
          return json({
            path: "",
            query: q,
            truncated: true,
            entries: [{ name: "zebra.txt", path: "deep/zebra.txt", type: "file", size: 5, mtime: 0 }],
          });
        }
        return json({ path: "", entries: [{ name: "projects", type: "dir", size: 0, mtime: 0 }] });
      }
      if (u.startsWith("/api/dev/file")) return json({ path: "deep/zebra.txt", size: 5, text: "found" });
      return stubFetch()(url);
    });

  it("検索欄に入れると ?q= で引き、結果クリックで本文、空にするとツリーへ戻る", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    vi.stubGlobal("fetch", findStub());
    await loadDev(root, {});

    const panel = () => root.querySelector("#dock-ftree");
    await vi.waitFor(() => expect(panel().textContent).toContain("projects"));
    const dir = panel().querySelector(".ftree-dir");
    expect(dir.getAttribute("aria-expanded")).toBe("false");
    dir.click();
    await vi.waitFor(() => expect(dir.getAttribute("aria-expanded")).toBe("true"));
    dir.click();
    await vi.waitFor(() => expect(dir.getAttribute("aria-expanded")).toBe("false"));

    const find = panel().querySelector(".ftree-find");
    expect(find).not.toBeNull();
    find.value = "zebra";
    find.dispatchEvent(new Event("input"));

    // 300ms 待ってから引く（打鍵ごとに根を掘らない）。
    await vi.waitFor(() => expect(panel().querySelector(".ftree-file").textContent).toBe("deep/zebra.txt"));
    expect(panel().querySelector(".muted").textContent).toContain("1 件");

    panel().querySelector(".ftree-file").click();
    await vi.waitFor(() => expect(panel().querySelector(".ftree-view").textContent).toBe("found"));

    find.value = "";
    find.dispatchEvent(new Event("input"));
    await vi.waitFor(() => expect(panel().textContent).toContain("projects"));
    expect(panel().querySelector(".ftree-file")).toBeNull();
  });
});

/* #288 開発タブのカンバン拡充（project 一覧 / カード編集 / ドラッグ移動）。 */
describe("カンバン拡充（#288）", () => {
  const BOARD = {
    project: "nous",
    columns: {
      todo: [{ id: 7, body: "請求書を送る", col: "todo", priority: 2, labels: "経理" }],
      doing: [],
      done: [],
    },
  };

  function kanban288Stub(calls) {
    const base = stubFetch();
    return vi.fn(async (url, init) => {
      const u = String(url);
      if (u === "/api/kanban") return json({ projects: ["alpha", "nous"] });
      if (!u.startsWith("/api/kanban/")) return base(url, init);
      calls.push({ url: u, method: (init && init.method) || "GET", body: init && init.body });
      if (u.includes("/cards/")) return json({ card: { id: 7 } });
      return json(BOARD);
    });
  }

  const mount = async (calls) => {
    localStorage.clear();
    vi.stubGlobal("fetch", kanban288Stub(calls));
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    await vi.waitFor(() => expect(root.querySelector("#dock-kanban .kcard")).not.toBeNull());
    return root;
  };

  it("project select に一覧を入れ、選ぶとそのボードを読む（自由入力も残る）", async () => {
    const calls = [];
    const root = await mount(calls);
    const panel = root.querySelector("#dock-kanban");
    const select = panel.querySelector("select");
    await vi.waitFor(() => expect([...select.options].map((o) => o.value)).toEqual(["nous", "alpha"]));
    expect(select.value).toBe("nous");

    select.value = "alpha";
    select.dispatchEvent(new Event("change"));

    await vi.waitFor(() => expect(calls.some((c) => c.url === "/api/kanban/alpha")).toBe(true));
    expect(panel.querySelector('input[placeholder="project"]').value).toBe("alpha");
  });

  it("✎ は編集行へ切り替え、保存で body/priority/labels を PUT する", async () => {
    const calls = [];
    const root = await mount(calls);
    const card = root.querySelector("#dock-kanban .kcard");
    card.querySelector('[data-act="edit"]').click();
    const [body, priority, labels] = card.querySelectorAll("input");
    body.value = "請求書を送る（改）";
    priority.value = "5";
    labels.value = "経理,急ぎ";
    card.querySelector('[data-act="save"]').click();

    await vi.waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1));
    const sent = calls.find((c) => c.method === "PUT");
    expect(sent.url).toBe("/api/kanban/nous/cards/7");
    expect(JSON.parse(sent.body)).toEqual({ body: "請求書を送る（改）", priority: 5, labels: "経理,急ぎ" });
  });

  it("取消は編集行を閉じてカード表示へ戻す（PUT は送らない）", async () => {
    const calls = [];
    const root = await mount(calls);
    const card = root.querySelector("#dock-kanban .kcard");
    card.querySelector('[data-act="edit"]').click();
    card.querySelector('[data-act="cancel"]').click();

    expect(card.querySelector(".title").textContent).toBe("請求書を送る");
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
  });

  it("他列へドロップすると PUT {col} を送る（←→ は残る）", async () => {
    const calls = [];
    const root = await mount(calls);
    const card = root.querySelector("#dock-kanban .kcard");
    expect(card.querySelector('[data-move="next"]')).not.toBeNull();
    expect(card.getAttribute("draggable")).toBe("true");

    card.dispatchEvent(new Event("dragstart"));
    root.querySelectorAll("#dock-kanban .kcol")[1].dispatchEvent(new Event("drop", { cancelable: true }));

    await vi.waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1));
    expect(JSON.parse(calls.find((c) => c.method === "PUT").body)).toEqual({ col: "doing" });
  });

  it("一覧が取れないときは select だけ無効化し、自由入力は使える", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u === "/api/kanban") return { ok: false, status: 500, statusText: "Server Error", text: async () => "" };
        if (u.startsWith("/api/kanban/")) return json(BOARD);
        return stubFetch()(url);
      }),
    );
    await loadDev(root, {});
    await vi.waitFor(() => expect(root.querySelector("#dock-kanban select").disabled).toBe(true));
    expect(root.querySelector('#dock-kanban input[placeholder="project"]').disabled).toBe(false);
  });
});

describe("ファイルツリー（#252）", () => {
  const treeStub = () =>
    vi.fn(async (url) => {
      const u = String(url);
      if (u.startsWith("/api/dev/files")) {
        const q = new URL(u, "http://x").searchParams.get("path");
        if (!q) {
          return json({
            path: "",
            entries: [
              { name: "projects", type: "dir", size: 0, mtime: 0 },
              { name: "notes.txt", type: "file", size: 5, mtime: 0 },
            ],
          });
        }
        return json({ path: "projects", entries: [{ name: "demo", type: "dir", size: 0, mtime: 0 }] });
      }
      if (u.startsWith("/api/dev/file")) return json({ path: "notes.txt", size: 5, text: "hello" });
      return stubFetch()(url);
    });

  it("根を描き、ディレクトリを遅延展開し、ファイルを開く", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    vi.stubGlobal("fetch", treeStub());
    await loadDev(root, {});

    const panel = () => root.querySelector("#dock-ftree");
    await vi.waitFor(() => expect(panel().querySelector(".ftree-file")).not.toBeNull());
    expect(panel().textContent).toContain("projects");

    // 開閉は文字（▸/▾）ではなく .open と回転で表す（#302）。
    const dir = panel().querySelector(".ftree-dir");
    expect(dir.querySelector("svg.icon").dataset.icon).toBe("caretRight");
    expect(dir.classList.contains("open")).toBe(false);
    dir.click();
    await vi.waitFor(() => expect(panel().textContent).toContain("demo"));
    expect(dir.classList.contains("open")).toBe(true);

    panel().querySelector(".ftree-file").click();
    await vi.waitFor(() => expect(panel().querySelector(".ftree-view").textContent).toBe("hello"));
  });

  it("ツリーが読めないときは理由を出し、空の一覧を捏造しない", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.startsWith("/api/dev/files")) {
          return { ok: false, status: 500, statusText: "Server Error", text: async () => "" };
        }
        return stubFetch()(url);
      }),
    );
    await loadDev(root, {});
    await vi.waitFor(() =>
      expect(root.querySelector("#dock-ftree .muted").textContent).toContain("Server Error"),
    );
    expect(root.querySelector("#dock-ftree .ftree-file")).toBeNull();
  });
});


describe("会話タブの作り直し（#294）", () => {
  const mount = async (approvals = []) => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        if (String(url) === "/api/dev/approvals") return json({ approvals });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    return root;
  };
  const ids = (root, col) =>
    [
      ...root.querySelectorAll(
        `.dcol[data-col="${col}"] > .dpanel, .dcol[data-col="${col}"] > .dcol-body > .dpanel`,
      ),
    ].map((p) => p.id);

  it("チャットは中央、会話一覧は左、補助の棚は右。承認キューはドックの外（drawer）", async () => {
    const root = await mount();
    expect([...root.querySelectorAll(".dcol")].map((c) => c.dataset.col)).toEqual([
      "left",
      "center",
      "right",
    ]);
    expect(ids(root, "center")).toEqual(["dock-chat"]);
    expect(ids(root, "left")).toEqual(["dock-sessions", "dock-agents", "dock-group"]);
    expect(ids(root, "right")).toEqual(["dock-ftree", "dock-kanban", "dock-term", "dock-widget"]);
    // 承認キューはドックの列には残らず、drawer の中に居る。
    expect(root.querySelector(".dcol #dock-approvals")).toBeNull();
    expect(root.querySelector("#approval-drawer #dock-approvals")).not.toBeNull();
  });

  it("旧保存の群像パネルは左カラム最下部へ移る", async () => {
    localStorage.setItem(
      "nous.dock",
      JSON.stringify({
        cols: [
          { col: "left", panels: ["dock-sessions", "dock-agents"] },
          { col: "center", panels: ["dock-chat"] },
          {
            col: "right",
            panels: ["dock-ftree", "dock-group", "dock-kanban", "dock-term", "dock-widget"],
          },
        ],
        panels: {},
      }),
    );
    const root = await mount();
    expect(ids(root, "left")).toEqual(["dock-sessions", "dock-agents", "dock-group"]);
    expect(ids(root, "right")).toEqual(["dock-ftree", "dock-kanban", "dock-term", "dock-widget"]);
  });

  it("承認待ちがあれば「人の番」を出し、押すと drawer が開き、閉じるで閉じる", async () => {
    const root = await mount([{ approval_id: "a1", status: "pending", diff_hash: "h" }]);
    const badge = root.querySelector(".approvals-badge");
    await vi.waitFor(() => expect(badge.hidden).toBe(false));
    expect(badge.textContent).toBe("人の番 1");

    const drawer = root.querySelector("#approval-drawer");
    expect(drawer.hidden).toBe(true);
    badge.click();
    expect(drawer.hidden).toBe(false);
    drawer.querySelector(".drawer-head button").click();
    expect(drawer.hidden).toBe(true);
  });

  it("メッセージ行は名前が主・ロールが従・時刻は末尾（履歴の time をそのまま使う）", async () => {
    state.persona = "herta";
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/sessions/"))
          return json({ messages: [{ role: "assistant", content: "やあ", time: "12:34" }] });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const row = root.querySelector(".msgs .msg");
    expect(row.querySelector(".chip-name").textContent).not.toContain(" - ");
    expect(row.querySelector(".chip-role").textContent).toBe("owner");
    expect(row.querySelector(".msg-time").textContent).toBe("12:34");
  });

  it("別日の履歴は MM/DD HH:MM、壊れた時刻は何も出さない", async () => {
    state.persona = "herta";
    const y = new Date(Date.now() - 24 * 3600 * 1000);
    y.setMinutes(0, 0, 0);
    const pad = (n) => String(n).padStart(2, "0");
    const ts = y.toISOString();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/sessions/"))
          return json({
            messages: [
              { role: "user", content: "前の日", ts },
              { role: "assistant", content: "壊れた時刻", ts: "なにか" },
            ],
          });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const rows = [...root.querySelectorAll(".msgs .msg")];
    expect(rows[0].querySelector(".msg-time").textContent).toBe(
      `${pad(y.getMonth() + 1)}/${pad(y.getDate())} ${pad(y.getHours())}:00`,
    );
    expect(rows[1].querySelector(".msg-time")).toBeNull();
  });

  it("ツール行は1行に畳み、ヘッダを押した時だけ結果を開く", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/sessions/"))
          return json({
            messages: [
              {
                role: "assistant",
                time: "01:02",
                segments: [
                  { type: "tool_call", id: "t1", name: "bash", input: { cmd: "ls" } },
                  { type: "tool_result", id: "t1", name: "bash", result: "a.txt\nb.txt" },
                ],
              },
            ],
          });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const out = root.querySelector(".msgs .seg-tool .tool-out");
    expect(out).not.toBeNull();
    expect(out.hidden).toBe(true);
    root.querySelector(".msgs .seg-tool .tool-head").click();
    expect(out.hidden).toBe(false);
  });

  /* 宛先セレクトは廃止。ペルソナ切り替えはページヘッダー側に残す。 */
  it("チャット入力欄に select.chat-to は無い（ペルソナ切り替えはヘッダー側）", async () => {
    state.persona = "herta";
    state.personas = [{ id: "herta", role: "impl" }];
    state.personaRoles = { herta: "impl" };
    state.personaNames = { herta: "ヘルタ" };
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    expect(root.querySelector(".chat-input select.chat-to")).toBeNull();
    expect(root.querySelector("select.chat-to")).toBeNull();
  });

  it("personas が文字列配列の時も role は personaRoles から拾う（本番の /api/personas の形）", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    state.personaRoles = { herta: "impl" };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/sessions/"))
          return json({ messages: [{ role: "assistant", content: "やあ", time: "12:34" }] });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const row = root.querySelector(".msgs .msg");
    expect(row.querySelector(".chip-name").textContent).toBe("ヘルタ");
    expect(row.querySelector(".chip-role").textContent).toBe("impl");
  });
});

/* #297: 生IDを画面に出さない。会話の見出しと左のペルソナ列は表示名。
 * 名前を持たない id（旧データ・メタ無し）は mainName が id を返すので壊れない。 */
describe("ペルソナは表示名で出す（#297）", () => {
  it("チャット見出しは表示名（生IDを出さない）", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    state.personaNames = { herta: "ヘルタ" };
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    expect(root.querySelector(".chat-head .grow").textContent).toBe("ヘルタ");
  });

  it("左のペルソナ列も表示名。名前の無い id は id のまま（フォールバック）", async () => {
    const { agentsPanel } = await import("./dev/sessions.js");
    state.persona = "herta";
    state.personas = ["herta", "persona"];
    state.personaNames = { herta: "ヘルタ" };
    const box = agentsPanel("herta");
    document.body.append(box);

    const labels = [...box.querySelectorAll(".agent-mini > span:not(.badge)")].map((n) => n.textContent);
    expect(labels).toEqual(["ヘルタ", "persona"]);
  });
});

/* #299 会話一覧の行操作。改名はインライン編集、操作列は選択中／ホバー行だけに出す。
 * 3ボタン常時表示だとタイトルが潰れる（実測で「今日の雑…」まで切れていた）。 */
describe("会話一覧の行操作（#299）", () => {
  const SESSIONS = [
    { session_id: "main", title: "今日の雑談", count: 3 },
    { session_id: "s2", title: "設計の話", count: 1 },
  ];
  const stub = (calls = []) =>
    vi.fn(async (url, init) => {
      const u = String(url);
      if (u.endsWith("/sessions")) return json({ sessions: SESSIONS });
      calls.push({ url: u, method: (init && init.method) || "GET", body: init && init.body });
      if (u.includes("/sessions/")) return json({ messages: [] });
      return json({});
    });
  const mount = async (session = "main", calls = []) => {
    state.session = session;
    vi.stubGlobal("fetch", stub(calls));
    const { sessionsPanel } = await import("./dev/sessions.js");
    const box = sessionsPanel("herta", () => {});
    document.body.append(box);
    await vi.waitFor(() => {
      if (!box.querySelector("[data-session]")) throw new Error("まだ描いていない");
    });
    return box;
  };

  it("操作は .sess-ops にまとめ、表示条件は選択中の行だけ（active）", async () => {
    const box = await mount("main");
    const rows = [...box.querySelectorAll("[data-session]")];
    expect(rows.map((r) => r.classList.contains("active"))).toEqual([true, false]);
    for (const row of rows) {
      const ops = row.querySelector(".sess-ops");
      expect(ops).not.toBeNull();
      // 操作はタイトルボタンの隣に並べない（行の幅を食わない）
      expect(row.querySelector(".sess-go + .sess-ops")).not.toBeNull();
      expect([...ops.querySelectorAll("button")].map((b) => b.dataset.act)).toEqual([
        "edit",
        "export",
        "del",
      ]);
    }
    // 保存（JSON 書き出し）の意味はボタン title で残す。
    expect(box.querySelector('.sess-ops [data-act="export"]').getAttribute("title")).toBe(
      "JSON で保存する",
    );
  });

  /* 視覚的な非表示は CSS（opacity/pointer-events）が担う。jsdom は next.css を
   * 読まないので、ここでは表示条件のクラスだけを固定する（実寸はブラウザ検証）。
   * 対象行は「選択中（active）」か「編集中（editing）」の2条件だけ。 */
  it("表示条件は active と editing の2クラスだけ。active は選択行へ移る", async () => {
    const box = await mount("s2");
    const rows = [...box.querySelectorAll("[data-session]")];
    expect(rows.map((r) => r.classList.contains("active"))).toEqual([false, true]);
    expect(rows.every((r) => !r.classList.contains("editing"))).toBe(true);

    box.querySelector('[data-session="main"] [data-act="edit"]').click();
    const after = [...box.querySelectorAll("[data-session]")];
    expect(after.map((r) => r.classList.contains("editing"))).toEqual([true, false]);
    expect(after[0].querySelector(".sess-ops")).not.toBeNull();
  });

  it("改名はその行だけ入力に変わり、保存で従来の PUT を送る（window.prompt は使わない）", async () => {
    const calls = [];
    const box = await mount("main", calls);
    const prompted = vi.fn();
    vi.stubGlobal("prompt", prompted);

    box.querySelector('[data-session="s2"] [data-act="edit"]').click();

    const input = box.querySelector('[data-session="s2"] input.sess-edit');
    expect(input).not.toBeNull();
    expect(box.querySelector('[data-session="main"] input.sess-edit')).toBeNull();
    expect([...box.querySelectorAll('[data-session="s2"] .sess-ops button')].map((b) => b.dataset.act)).toEqual([
      "save",
      "cancel",
    ]);

    input.value = "設計の話（改）";
    box.querySelector('[data-session="s2"] [data-act="save"]').click();

    await vi.waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(1));
    const sent = calls.find((c) => c.method === "PUT");
    expect(sent.url).toBe("/api/chat/herta/sessions/s2/title");
    expect(JSON.parse(sent.body)).toEqual({ title: "設計の話（改）" });
    expect(prompted).not.toHaveBeenCalled();
  });

  it("キャンセルは入力を閉じ、PUT を送らない", async () => {
    const calls = [];
    const box = await mount("main", calls);
    box.querySelector('[data-session="s2"] [data-act="edit"]').click();
    box.querySelector('[data-session="s2"] [data-act="cancel"]').click();

    expect(box.querySelector('[data-session="s2"] input.sess-edit')).toBeNull();
    expect(calls.filter((c) => c.method === "PUT")).toHaveLength(0);
  });

  it("削除は行のボタンから従来の確認つき DELETE を送る", async () => {
    const calls = [];
    const box = await mount("main", calls);
    vi.stubGlobal("confirm", vi.fn(() => true));
    box.querySelector('[data-session="s2"] [data-act="del"]').click();

    await vi.waitFor(() => expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(1));
    expect(calls.find((c) => c.method === "DELETE").url).toBe("/api/chat/herta/sessions/s2");
  });
});

/* #327: 会話タブのアバターと、応答テキスト駆動の口パク。 */
describe("会話タブのアバター（#327）", () => {
  it("chat パネルの見出し直下に .chat-body があり、アバターステージと msgs が同居する", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const box = root.querySelector(".chat-pane > .chat-body");
    expect(box).not.toBeNull();
    expect(box.previousElementSibling.classList.contains("chat-head")).toBe(true);
    const stage = box.querySelector(".avatar-stage");
    const msgs = box.querySelector(".msgs");
    expect(stage).not.toBeNull();
    expect(msgs).not.toBeNull();
    expect(stage.parentElement).toBe(box);
    expect(msgs.closest(".chat-body")).toBe(box);
  });

  it("HUD は overview の値で更新され、ターン完了で再取得する", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    let overview = {
      context: { emotion: "calm", emotion_intensity: 0.4 },
      stats: { fatigue: 0.3, warmth: 0.5, heart_rate: 0.6, pain: 0.1 },
    };
    let es = null;
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          es = this;
        }
        close() {}
      },
    );
    const fetchStub = vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/api/v2/overview/")) return json(overview);
      if (u.includes("/avatar/generate")) return json({ available: false });
      return stubFetch()(url);
    });
    vi.stubGlobal("fetch", fetchStub);
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const hud = root.querySelector(".avatar-status");
    expect(hud.closest(".avatar-stage-frame")).not.toBeNull();
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("calm"));
    expect(hud.querySelector(".hud-eval-num").textContent).toBe("0.40");
    expect(hud.querySelector('.hud-stat[data-stat="fatigue"] .hud-num').textContent).toBe("30");
    expect(root.querySelector(".avatar-stage-status").textContent).not.toContain("calm");

    overview = {
      context: { emotion: "joy", emotion_intensity: 0.8 },
      stats: { fatigue: 0.6, warmth: 0.5, heart_rate: 0.7, pain: 0.1 },
    };
    es.onmessage({ data: JSON.stringify({ type: "done" }) });
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("joy"));
    expect(hud.querySelector(".hud-eval-num").textContent).toBe("0.80");
    await vi.waitFor(
      () => expect(hud.querySelector('.hud-stat[data-stat="fatigue"] .hud-num').textContent).toBe("60"),
      { timeout: 2000 },
    );
  });

  it("hud_updated で overview を再取得して HUD を更新する（#383）", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    let overview = {
      context: { emotion: "calm", emotion_intensity: 0.4 },
      stats: { fatigue: 0.3, warmth: 0.5, heart_rate: 0.6, pain: 0.1 },
    };
    let es = null;
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          es = this;
        }
        close() {}
      },
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/api/v2/overview/")) return json(overview);
        if (u.includes("/avatar/generate")) return json({ available: false });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const hud = root.querySelector(".avatar-status");
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("calm"));

    overview = {
      context: { emotion: "happy", emotion_intensity: 0.8 },
      stats: { fatigue: 0.6, warmth: 0.5, heart_rate: 0.7, pain: 0.1 },
    };
    es.onmessage({ data: JSON.stringify({ type: "hud_updated" }) });
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("happy"));
    expect(hud.querySelector(".hud-eval-num").textContent).toBe("0.80");
    await vi.waitFor(
      () => expect(hud.querySelector('.hud-stat[data-stat="fatigue"] .hud-num').textContent).toBe("60"),
      { timeout: 2000 },
    );
  });

  it("初回ロードと感情不変ではモーションを再生しない（done の nod だけ）（#378）", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    const overview = {
      context: { emotion: "neutral", emotion_intensity: 0.4 },
      stats: { fatigue: 0.3, warmth: 0.5, heart_rate: 0.6, pain: 0.1 },
    };
    let es = null;
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          es = this;
        }
        close() {}
      },
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/api/v2/overview/")) return json(overview);
        if (u.includes("/avatar/generate")) return json({ available: false });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const hud = root.querySelector(".avatar-status");
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("neutral"));
    expect(stageLog.motions).toEqual([]);

    es.onmessage({ data: JSON.stringify({ type: "done" }) });
    await vi.waitFor(() => expect(stageLog.motions).toContain("nod"));
    await new Promise((r) => setTimeout(r, 20));
    expect(stageLog.motions).toEqual(["nod"]);
  });

  it("turn_cancelled の後の done では nod を鳴らさない（#378）", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    const overview = {
      context: { emotion: "neutral", emotion_intensity: 0.4 },
      stats: { fatigue: 0.3, warmth: 0.5, heart_rate: 0.6, pain: 0.1 },
    };
    let es = null;
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          es = this;
        }
        close() {}
      },
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/api/v2/overview/")) return json(overview);
        if (u.includes("/avatar/generate")) return json({ available: false });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const hud = root.querySelector(".avatar-status");
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("neutral"));

    es.onmessage({ data: JSON.stringify({ type: "turn_cancelled" }) });
    es.onmessage({ data: JSON.stringify({ type: "done" }) });
    await new Promise((r) => setTimeout(r, 20));
    expect(stageLog.motions).toEqual([]);

    // 次のターンでは通常どおり鳴る
    es.onmessage({ data: JSON.stringify({ type: "turn_started" }) });
    es.onmessage({ data: JSON.stringify({ type: "done" }) });
    await vi.waitFor(() => expect(stageLog.motions).toEqual(["nod"]));
  });

  it("感情が変わったときだけ対応するモーションを再生する（#378）", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    let overview = {
      context: { emotion: "neutral", emotion_intensity: 0.4 },
      stats: { fatigue: 0.3, warmth: 0.5, heart_rate: 0.6, pain: 0.1 },
    };
    let es = null;
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          es = this;
        }
        close() {}
      },
    );
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url) => {
        const u = String(url);
        if (u.includes("/api/v2/overview/")) return json(overview);
        if (u.includes("/avatar/generate")) return json({ available: false });
        return stubFetch()(url);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const hud = root.querySelector(".avatar-status");
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("neutral"));

    overview = {
      ...overview,
      context: { emotion: "happy", emotion_intensity: 0.8 },
    };
    es.onmessage({ data: JSON.stringify({ type: "done" }) });
    await vi.waitFor(() => expect(stageLog.motions).toContain("wave"));
    await vi.waitFor(() => expect(hud.querySelector(".hud-eval").textContent).toBe("happy"));
    expect(stageLog.motions).toEqual(["nod", "wave"]);
  });

  it("HUD の名前プレートは選択中のペルソナ名を出す（#374）", async () => {
    state.persona = "ruan-mei";
    state.personas = ["ruan-mei"];
    state.personaNames = { "ruan-mei": "ルアン・メェイ" };
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    expect(root.querySelector(".hud-plate-name").textContent).toBe("ルアン・メェイ");
  });

  it("ヘッダのアイコントグルは既定 ON、押すと data-avatar と localStorage を切り替える", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const pane = root.querySelector(".chat-pane");
    const btn = pane.querySelector(".chat-head .avatar-toggle");
    expect(btn).not.toBeNull();
    expect(btn.classList.contains("chat-icon-btn")).toBe(true);
    expect(btn.querySelector("svg.icon")).not.toBeNull();
    expect(btn.getAttribute("aria-label")).toBe("アバター ON/OFF");
    expect(btn.getAttribute("aria-pressed")).toBe("true");
    expect(pane.dataset.avatar).toBe("1");

    btn.click();
    expect(pane.dataset.avatar).toBe("0");
    expect(btn.getAttribute("aria-pressed")).toBe("false");
    expect(localStorage.getItem("nous.avatar")).toBe("0");

    btn.click();
    expect(pane.dataset.avatar).toBe("1");
    expect(btn.getAttribute("aria-pressed")).toBe("true");
    expect(localStorage.getItem("nous.avatar")).toBe("1");
  });

  it("nous.avatar=0 なら OFF で開き、CSS は ON でメッセージアイコンを隠す", async () => {
    localStorage.setItem("nous.avatar", "0");
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const pane = root.querySelector(".chat-pane");
    expect(pane.dataset.avatar).toBe("0");
    expect(pane.querySelector(".chat-head .avatar-toggle").getAttribute("aria-pressed")).toBe("false");

    const { readFileSync } = process.getBuiltinModule("node:fs");
    const css = readFileSync("nous/api/http/static-next/next.css", "utf8");
    expect(css).toContain('.chat-pane[data-avatar="1"] .msgs .avatar-img');
    expect(css).toContain('.chat-pane[data-avatar="1"] .msgs .who{display:none}');
    expect(css).toContain('.chat-pane[data-avatar="0"] .avatar-stage{display:none}');
    expect(css).toContain('.chat-icon-btn[aria-pressed="false"]');
    expect(css).toContain('.chat-pane .chat-icon-btn { width: 30px; height: 30px; }');
  });

  it("ヘッダの右サイドバートグルで開閉し、Escape は左レールも一緒に閉じる（#356）", async () => {
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const btn = root.querySelector(".chat-head .tools-toggle");
    expect(btn).not.toBeNull();
    expect(btn.getAttribute("aria-label")).toBe("サイドバーを開閉する");
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(btn.getAttribute("aria-controls")).toBe("dev-dock-right");
    expect(btn.querySelector("svg.icon").dataset.icon).toBe("panelRight");
    const dock = root.querySelector(".dock");
    const right = dock.querySelector('.dcol[data-col="right"]');
    const close = right.querySelector(".right-close");
    expect(close.parentElement).toBe(right);
    expect(dock.id).toBe("dev-dock");
    expect(dock.classList.contains("right-open")).toBe(false);

    // 開くと先頭の ✕ へフォーカスし、Tab は ✕ と右列の中を巡回する。
    btn.click();
    expect(dock.classList.contains("right-open")).toBe(true);
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(close);
    const focusable = (n) =>
      !n.disabled && !n.hidden && !n.closest("[hidden]") && !n.closest("[inert]");
    const items = [...right.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')].filter(focusable);
    const last = items[items.length - 1];
    expect(items[0]).toBe(close);
    last.focus();
    const tab = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    last.dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(close);
    close.focus();
    const backTab = new KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true, cancelable: true });
    close.dispatchEvent(backTab);
    expect(backTab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(last);

    // ✕ で閉じると aria-expanded を戻し、トグルへフォーカスが返る。
    close.click();
    expect(dock.classList.contains("right-open")).toBe(false);
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(btn);

    // 左レールを開くときは右を閉じて aria-expanded も戻す。
    const railBtn = root.querySelector(".rail-toggle");
    btn.click();
    railBtn.click();
    expect(dock.classList.contains("rail-open")).toBe(true);
    expect(dock.classList.contains("right-open")).toBe(false);
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(railBtn);
    root.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(dock.classList.contains("rail-open")).toBe(false);

    // 左レールが開いていても右を開くと左を閉じる。
    railBtn.click();
    expect(dock.classList.contains("rail-open")).toBe(true);
    btn.click();
    expect(dock.classList.contains("right-open")).toBe(true);
    expect(dock.classList.contains("rail-open")).toBe(false);

    // Escape は trapFocus が受け、右と左を閉じてトグルへフォーカスを返す。
    close.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    expect(dock.classList.contains("rail-open")).toBe(false);
    expect(dock.classList.contains("right-open")).toBe(false);
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(btn);

    // 幕クリックでも閉じてフォーカスがトグルへ戻る。
    btn.click();
    expect(document.activeElement).toBe(close);
    dock.querySelector(".rail-backdrop").click();
    expect(dock.classList.contains("right-open")).toBe(false);
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(btn);
  });

  it("モバイルでは左列のパネルも右ドロワーへ統合する（#362）", async () => {
    const original = window.matchMedia;
    window.matchMedia = (q) => ({
      matches: String(q).includes("640px"),
      media: q,
      addEventListener: () => {},
      removeEventListener: () => {},
    });
    try {
      localStorage.clear();
      const root = document.createElement("div");
      document.body.append(root);
      await loadDev(root, {});
      const dock = root.querySelector(".dock");
      const left = dock.querySelector('.dcol[data-col="left"]');
      const right = dock.querySelector('.dcol[data-col="right"] .dcol-body');
      expect(left.querySelectorAll(".dpanel")).toHaveLength(0);
      const rightPanels = [...right.children].filter((p) => p.classList.contains("dpanel"));
      expect(rightPanels.map((p) => p.id)).toEqual([
        "dock-sessions",
        "dock-agents",
        "dock-group",
        "dock-ftree",
        "dock-kanban",
        "dock-term",
        "dock-widget",
      ]);
      const toggle = root.querySelector(".chat-head .tools-toggle");
      toggle.click();
      expect(dock.classList.contains("right-open")).toBe(true);
      dock.querySelector(".right-close").click();
      expect(dock.classList.contains("right-open")).toBe(false);
    } finally {
      window.matchMedia = original;
    }
  });

  it("アバター生成が未対応なら生成 UI は何も出さない", async () => {
    state.persona = "herta";
    state.personas = ["herta"];
    const fetchStub = vi.fn(async (url) => {
      const u = String(url);
      if (u.includes("/avatar/generate")) return json({ available: false });
      return stubFetch()(url);
    });
    vi.stubGlobal("fetch", fetchStub);
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    await vi.waitFor(() =>
      expect(fetchStub.mock.calls.some((c) => String(c[0]).includes("/avatar/generate"))).toBe(true),
    );
    expect(root.querySelector(".avatar-generate")).toBeNull();
  });

  it("text_delta で発話中になり、done の 450ms 後に消える", async () => {
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:part");
    URL.revokeObjectURL = vi.fn();
    vi.useFakeTimers();
    try {
      state.persona = "herta";
      state.personas = ["herta"];
      let es = null;
      vi.stubGlobal(
        "EventSource",
        class {
          constructor() {
            es = this;
          }
          close() {}
        },
      );
      vi.stubGlobal("WebGL2RenderingContext", function WebGL2RenderingContext() {});
      vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
      vi.stubGlobal("cancelAnimationFrame", vi.fn());
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url) => {
          const u = String(url);
          if (u.includes("/avatar/manifest"))
            return json({ rig: { schema: 2, parts: [{ src: "a.png" }] } });
          if (u.includes("/avatar/files/")) return { ok: true, blob: async () => ({}) };
          return stubFetch()(url);
        }),
      );
      const root = document.createElement("div");
      document.body.append(root);
      await loadDev(root, {});

      const frame = root.querySelector(".chat-body .avatar-stage-frame");
      const statusEl = root.querySelector(".chat-body .avatar-stage-status");
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));

      const emit = (data) => es.onmessage({ data: JSON.stringify(data) });
      emit({ type: "turn_started" });
      emit({ type: "text_delta", content: "あいう" });
      expect(statusEl.textContent).toContain("発話中");

      emit({ type: "done" });
      await vi.advanceTimersByTimeAsync(450);
      expect(statusEl.textContent).not.toContain("発話中");
    } finally {
      vi.useRealTimers();
      if (origCreate === undefined) delete URL.createObjectURL;
      else URL.createObjectURL = origCreate;
      if (origRevoke === undefined) delete URL.revokeObjectURL;
      else URL.revokeObjectURL = origRevoke;
    }
  });
  it("turn_started 直後の text_delta で口が閉じられない", async () => {
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:part");
    URL.revokeObjectURL = vi.fn();
    vi.useFakeTimers();
    try {
      state.persona = "herta";
      state.personas = ["herta"];
      let es = null;
      vi.stubGlobal(
        "EventSource",
        class {
          constructor() {
            es = this;
          }
          close() {}
        },
      );
      vi.stubGlobal("WebGL2RenderingContext", function WebGL2RenderingContext() {});
      vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
      vi.stubGlobal("cancelAnimationFrame", vi.fn());
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url) => {
          const u = String(url);
          if (u.includes("/avatar/manifest"))
            return json({ rig: { schema: 2, parts: [{ src: "a.png" }] } });
          if (u.includes("/avatar/files/")) return { ok: true, blob: async () => ({}) };
          return stubFetch()(url);
        }),
      );
      const root = document.createElement("div");
      document.body.append(root);
      await loadDev(root, {});
      const frame = root.querySelector(".chat-body .avatar-stage-frame");
      const statusEl = root.querySelector(".chat-body .avatar-stage-status");
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));

      const emit = (data) => es.onmessage({ data: JSON.stringify(data) });
      emit({ type: "turn_started" });
      await vi.advanceTimersByTimeAsync(100);
      emit({ type: "text_delta", content: "あいう" });
      expect(statusEl.textContent).toContain("発話中");
      await vi.advanceTimersByTimeAsync(400);
      expect(statusEl.textContent).toContain("発話中");
    } finally {
      vi.useRealTimers();
      if (origCreate === undefined) delete URL.createObjectURL;
      else URL.createObjectURL = origCreate;
      if (origRevoke === undefined) delete URL.revokeObjectURL;
      else URL.revokeObjectURL = origRevoke;
    }
  });

  it("口パクの ParamMouthOpenY が発話中は正、終了後は 0", async () => {
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:part");
    URL.revokeObjectURL = vi.fn();
    vi.useFakeTimers();
    try {
      engineLog.renders.length = 0;
      state.persona = "herta";
      state.personas = ["herta"];
      let es = null;
      vi.stubGlobal(
        "EventSource",
        class {
          constructor() {
            es = this;
          }
          close() {}
        },
      );
      vi.stubGlobal("WebGL2RenderingContext", function WebGL2RenderingContext() {});
      const rafQueue = [];
      vi.stubGlobal(
        "requestAnimationFrame",
        vi.fn((cb) => {
          rafQueue.push(cb);
          return rafQueue.length;
        }),
      );
      vi.stubGlobal("cancelAnimationFrame", vi.fn());
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url) => {
          const u = String(url);
          if (u.includes("/avatar/manifest"))
            return json({ rig: { schema: 2, parts: [{ src: "a.png" }] } });
          if (u.includes("/avatar/files/")) return { ok: true, blob: async () => ({}) };
          return stubFetch()(url);
        }),
      );
      const root = document.createElement("div");
      document.body.append(root);
      await loadDev(root, {});
      const frame = root.querySelector(".chat-body .avatar-stage-frame");
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      const flushRaf = (ts) => {
        for (const cb of rafQueue.splice(0)) cb(ts);
      };

      const emit = (data) => es.onmessage({ data: JSON.stringify(data) });
      emit({ type: "turn_started" });
      emit({ type: "text_delta", content: "あいう" });
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBeGreaterThan(0);

      emit({ type: "done" });
      await vi.advanceTimersByTimeAsync(450);
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBe(0);
    } finally {
      vi.useRealTimers();
      if (origCreate === undefined) delete URL.createObjectURL;
      else URL.createObjectURL = origCreate;
      if (origRevoke === undefined) delete URL.revokeObjectURL;
      else URL.revokeObjectURL = origRevoke;
    }
  });

  it("タブ離脱で sub.close と stage.dispose が両方走る", async () => {
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:part");
    URL.revokeObjectURL = vi.fn();
    vi.useFakeTimers();
    const clearSpy = vi.spyOn(globalThis, "clearTimeout");
    try {
      engineLog.disposed = 0;
      state.persona = "herta";
      state.personas = ["herta"];
      const esList = [];
      vi.stubGlobal(
        "EventSource",
        class {
          constructor() {
            this.closed = 0;
            esList.push(this);
          }
          close() {
            this.closed += 1;
          }
        },
      );
      vi.stubGlobal("WebGL2RenderingContext", function WebGL2RenderingContext() {});
      vi.stubGlobal("requestAnimationFrame", vi.fn(() => 1));
      vi.stubGlobal("cancelAnimationFrame", vi.fn());
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url) => {
          const u = String(url);
          if (u.includes("/avatar/manifest"))
            return json({ rig: { schema: 2, parts: [{ src: "a.png" }] } });
          if (u.includes("/avatar/files/")) return { ok: true, blob: async () => ({}) };
          return stubFetch()(url);
        }),
      );
      const root = document.createElement("div");
      document.body.append(root);
      const hooks = [];
      await loadDev(root, { onLeave: (fn) => hooks.push(fn) });
      const frame = root.querySelector(".chat-body .avatar-stage-frame");
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      expect(hooks).toHaveLength(5);

      for (const fn of hooks) fn();
      expect(clearSpy).toHaveBeenCalled();
      expect(esList.at(-1).closed).toBe(1);
      expect(engineLog.disposed).toBe(1);
      expect(root.querySelector(".avatar-stage")).toBeNull();
    } finally {
      clearSpy.mockRestore();
      vi.useRealTimers();
      if (origCreate === undefined) delete URL.createObjectURL;
      else URL.createObjectURL = origCreate;
      if (origRevoke === undefined) delete URL.revokeObjectURL;
      else URL.revokeObjectURL = origRevoke;
    }
  });
});



describe("読み上げエンジンの選択（chibi 既定 / irodori）", () => {
  const mountVoice = async (config, urls, opts = {}) => {
    chibiLog.speak.mockReset();
    chibiLog.speak.mockImplementation(async (_text, o) => {
      o?.onChunk?.("data:audio/wav;base64,AAA");
      return 1;
    });
    const events = [];
    vi.stubGlobal(
      "EventSource",
      class {
        constructor(url) {
          this.url = url;
          events.push(this);
        }
        close() {}
      },
    );
    // ended を外から発火できる偽 Audio（再生完了のタイミングをテストで決める）。
    const audios = [];
    vi.stubGlobal(
      "Audio",
      class {
        constructor(src) {
          this.src = src;
          this.volume = 1;
          this.listeners = {};
          audios.push(this);
        }
        addEventListener(type, fn) {
          this.listeners[type] ||= [];
          this.listeners[type].push(fn);
        }
        play() {
          return opts.rejectPlay ? Promise.reject(new Error("blocked")) : Promise.resolve();
        }
        pause() {}
        end() {
          for (const fn of this.listeners.ended || []) fn();
        }
      },
    );
    vi.stubGlobal("WebGL2RenderingContext", function WebGL2RenderingContext() {});
    const rafQueue = [];
    vi.stubGlobal(
      "requestAnimationFrame",
      vi.fn((cb) => {
        rafQueue.push(cb);
        return rafQueue.length;
      }),
    );
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:part");
    URL.revokeObjectURL = vi.fn();
    urlRestore = () => {
      if (origCreate === undefined) delete URL.createObjectURL;
      else URL.createObjectURL = origCreate;
      if (origRevoke === undefined) delete URL.revokeObjectURL;
      else URL.revokeObjectURL = origRevoke;
    };
    const base = stubFetch();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, init) => {
        const u = String(url);
        urls.push(u);
        if (u.endsWith("/config")) return json(config);
        if (opts.onFetch) {
          const res = await opts.onFetch(u, init);
          if (res) return res;
        }
        if (u.includes("/avatar/manifest"))
          return json({ rig: { schema: 2, parts: [{ src: "a.png" }] } });
        if (u.includes("/avatar/files/")) return { ok: true, blob: async () => ({}) };
        if (u.startsWith("/api/tts/")) return json({ audio_base64: "AAA", format: "wav" });
        return base(url, init);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const es = events.at(-1);
    const frame = root.querySelector(".chat-body .avatar-stage-frame");
    const statusEl = root.querySelector(".chat-body .avatar-stage-status");
    const emit = (data) => es.onmessage({ data: JSON.stringify(data), lastEventId: "" });
    const flushRaf = (ts) => {
      for (const cb of rafQueue.splice(0)) cb(ts);
    };
    if (opts.emit !== false) {
      for (const evt of [
        { type: "turn_started" },
        { type: "text_delta", content: "こんにちは。" },
        { type: "done" },
      ]) {
        emit(evt);
      }
    }
    return { root, es, frame, statusEl, audios, emit, flushRaf };
  };

  it("voice_engine 未設定なら chibi-tts で鳴らし、/api/tts は叩かない", async () => {
    const urls = [];
    await mountVoice(
      {
        voice_enabled: true,
        voice_auto_play: true,
        voice_volume: 0.8,
        voice_streaming: true,
        voice_model: "mio",
        voice_speed: 99,
      },
      urls,
    );
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(1));
    const [text, opts] = chibiLog.speak.mock.calls[0];
    expect(text).toBe("こんにちは。");
    expect(opts.voice).toBe("mio");
    expect(opts.speed).toBe(4);
    expect(typeof opts.onChunk).toBe("function");
    expect(urls.some((u) => u.includes("/api/tts"))).toBe(false);
  });

  it("voice_engine: chibi でも chibi-tts 経路", async () => {
    const urls = [];
    await mountVoice(
      {
        voice_enabled: true,
        voice_auto_play: true,
        voice_volume: 1,
        voice_streaming: false,
        voice_engine: "chibi",
      },
      urls,
    );
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(1));
    expect(urls.some((u) => u.includes("/api/tts"))).toBe(false);
  });

  it("voice_engine: irodori なら /api/tts を使い、chibi は呼ばない", async () => {
    const urls = [];
    await mountVoice(
      {
        voice_enabled: true,
        voice_auto_play: true,
        voice_volume: 1,
        voice_streaming: true,
        voice_engine: "irodori",
      },
      urls,
    );
    await vi.waitFor(() => expect(urls.some((u) => u.startsWith("/api/tts/herta"))).toBe(true));
    expect(chibiLog.speak).not.toHaveBeenCalled();
  });

  const streamConfig = {
    voice_enabled: true,
    voice_auto_play: true,
    voice_volume: 1,
    voice_streaming: true,
    voice_engine: "chibi",
  };

  const irodoriStreamConfig = {
    voice_enabled: true,
    voice_auto_play: true,
    voice_volume: 1,
    voice_streaming: true,
    voice_engine: "irodori",
  };

  const emitTurn = (emit, content = "こんにちは。") => {
    emit({ type: "turn_started" });
    emit({ type: "text_delta", content });
    emit({ type: "done" });
  };

  const sseBody = (lines = ['{"type":"tts_chunk","audio_base64":"AAA"}', '{"type":"tts_done"}']) => {
    const enc = new TextEncoder();
    const chunks = lines.map((line) => enc.encode(`data: ${line}
`));
    return {
      getReader: () => ({
        read: async () =>
          chunks.length ? { value: chunks.shift(), done: false } : { value: undefined, done: true },
      }),
    };
  };

  it("音声再生中は sin 波フォールバックで口パクし、再生完了で止まる", async () => {
    vi.useFakeTimers();
    try {
      engineLog.renders.length = 0;
      const urls = [];
      const { frame, statusEl, audios, flushRaf } = await mountVoice(streamConfig, urls);
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      await vi.waitFor(() => expect(audios).toHaveLength(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(statusEl.textContent).toContain("発話中");

      // テキスト口パクの減衰（400ms）と stopMouthSoon（450ms）を過ぎても、音声中は動く。
      await vi.advanceTimersByTimeAsync(600);
      expect(statusEl.textContent).toContain("発話中");
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBeGreaterThanOrEqual(0.225);

      audios[0].end();
      await vi.waitFor(() => expect(statusEl.textContent).not.toContain("発話中"));
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("音声再生中の turn_started と done の 450ms タイマーで口パクが止まらない", async () => {
    localStorage.removeItem("nous.tts.played");
    vi.useFakeTimers();
    try {
      const urls = [];
      const { frame, statusEl, audios, emit } = await mountVoice(streamConfig, urls, { emit: false });
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      emit({ type: "turn_started" });
      emit({ type: "text_delta", content: "こんにちは。" });
      emit({ type: "done", assistant_msg_id: "lip-1" });
      await vi.waitFor(() => expect(audios).toHaveLength(1));
      await vi.waitFor(() =>
        expect(JSON.parse(localStorage.getItem("nous.tts.played") || "[]")).toContain("lip-1"),
      );

      // 同じ発言の再 done（鳴らし直しなし）でテキスト口パクだけが走って終わっても、
      // 音声再生中の口パクは続く。
      emit({ type: "turn_started" });
      emit({ type: "text_delta", content: "あいう" });
      emit({ type: "done", assistant_msg_id: "lip-1" });
      await vi.advanceTimersByTimeAsync(500);
      expect(statusEl.textContent).toContain("発話中");

      audios[0].end();
      await vi.waitFor(() => expect(statusEl.textContent).not.toContain("発話中"));
    } finally {
      vi.useRealTimers();
      localStorage.removeItem("nous.tts.played");
    }
  });

  it("古い player の finished が新しい再生の speaking を消さない", async () => {
    vi.useFakeTimers();
    try {
      const urls = [];
      const { frame, statusEl, audios, emit } = await mountVoice(streamConfig, urls, { emit: false });
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      const emitDone = () => {
        emit({ type: "turn_started" });
        emit({ type: "text_delta", content: "こんにちは。" });
        emit({ type: "done" });
      };
      emitDone();
      await vi.waitFor(() => expect(audios).toHaveLength(1));
      await vi.advanceTimersByTimeAsync(0);

      emitDone();
      await vi.waitFor(() => expect(audios).toHaveLength(2));
      expect(statusEl.textContent).toContain("発話中");

      // 古い player の finished が遅れて解決しても、新しい再生の口パクは続く。
      audios[0].end();
      await vi.advanceTimersByTimeAsync(0);
      expect(statusEl.textContent).toContain("発話中");

      audios[1].end();
      await vi.waitFor(() => expect(statusEl.textContent).not.toContain("発話中"));
    } finally {
      vi.useRealTimers();
    }
  });

  it("音声なしのテキスト口パクは従来どおり done の 450ms 後に止まる", async () => {
    vi.useFakeTimers();
    try {
      engineLog.renders.length = 0;
      const urls = [];
      const { frame, statusEl, audios, emit, flushRaf } = await mountVoice(
        { voice_enabled: false, voice_auto_play: false, voice_streaming: true, voice_engine: "chibi" },
        urls,
        { emit: false },
      );
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      emit({ type: "turn_started" });
      emit({ type: "text_delta", content: "あいう" });
      expect(statusEl.textContent).toContain("発話中");
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBeGreaterThan(0);

      emit({ type: "done" });
      await vi.advanceTimersByTimeAsync(450);
      expect(statusEl.textContent).not.toContain("発話中");
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBe(0);
      expect(audios).toHaveLength(0);
      expect(chibiLog.speak).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("置き換えられた旧再生の遅延 chunk で口パクが開きっぱなしにならない", async () => {
    vi.useFakeTimers();
    try {
      const urls = [];
      const { frame, statusEl, audios, emit } = await mountVoice(streamConfig, urls, { emit: false });
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));

      // A: 合成が chunk を返すまで保留。
      let releaseA;
      chibiLog.speak.mockImplementationOnce(
        (_text, o) =>
          new Promise((resolve) => {
            releaseA = () => {
              o?.onChunk?.("data:audio/wav;base64,AAA");
              resolve(1);
            };
          }),
      );
      emitTurn(emit);
      await vi.waitFor(() => expect(releaseA).toBeTypeOf("function"));

      // B: 0 chunk で終了し、再生は終わっている。
      chibiLog.speak.mockImplementationOnce(async () => 0);
      emitTurn(emit);
      await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(2));
      await vi.advanceTimersByTimeAsync(500);
      expect(statusEl.textContent).not.toContain("発話中");
      expect(audios).toHaveLength(0);

      // 遅れて A の chunk が届いても、口は開かない。
      releaseA();
      await vi.advanceTimersByTimeAsync(0);
      expect(statusEl.textContent).not.toContain("発話中");
      expect(audios).toHaveLength(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("irodori 逐次再生でも再生中は口パクし、完了で止まる", async () => {
    vi.useFakeTimers();
    try {
      engineLog.renders.length = 0;
      const urls = [];
      const { frame, statusEl, audios, emit, flushRaf } = await mountVoice(
        irodoriStreamConfig,
        urls,
        {
          emit: false,
          onFetch: (u) => {
            if (u.endsWith("/stream")) return { ok: true, status: 200, body: sseBody() };
            return null;
          },
        },
      );
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      emitTurn(emit);
      await vi.waitFor(() => expect(audios).toHaveLength(1));
      expect(urls.some((u) => u.endsWith("/stream"))).toBe(true);
      expect(urls).not.toContain("/api/tts/herta");
      await vi.advanceTimersByTimeAsync(500);
      expect(statusEl.textContent).toContain("発話中");
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBeGreaterThanOrEqual(0.225);

      audios[0].end();
      await vi.waitFor(() => expect(statusEl.textContent).not.toContain("発話中"));
      flushRaf(performance.now());
      expect(engineLog.renders.at(-1).ParamMouthOpenY).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("irodori 逐次再生の遅延解決が新しい再生を上書きしない", async () => {
    vi.useFakeTimers();
    try {
      const urls = [];
      let releaseA;
      let streamCalls = 0;
      const enc = new TextEncoder();
      const { frame, statusEl, audios, emit } = await mountVoice(irodoriStreamConfig, urls, {
        emit: false,
        onFetch: (u) => {
          if (!u.endsWith("/stream")) return null;
          streamCalls += 1;
          if (streamCalls === 1) {
            // A: 最初の chunk の read() を保留。
            return {
              ok: true,
              status: 200,
              body: {
                getReader: () => {
                  let first = true;
                  return {
                    read: () =>
                      new Promise((resolve) => {
                        if (!first) return resolve({ value: undefined, done: true });
                        first = false;
                        releaseA = () =>
                          resolve({
                            value: enc.encode('data: {"type":"tts_chunk","audio_base64":"AAA"}\n'),
                            done: false,
                          });
                      }),
                  };
                },
              },
            };
          }
          return { ok: true, status: 200, body: sseBody() };
        },
      });
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));

      emitTurn(emit); // A: stream の read が保留。
      await vi.waitFor(() => expect(releaseA).toBeTypeOf("function"));
      emitTurn(emit); // B: 即座に再生開始。
      await vi.waitFor(() => expect(audios).toHaveLength(1));

      releaseA();
      await vi.advanceTimersByTimeAsync(0);
      expect(audios).toHaveLength(1); // A の音声は始まらない。
      await vi.advanceTimersByTimeAsync(500);
      expect(statusEl.textContent).toContain("発話中");

      audios[0].end();
      await vi.waitFor(() => expect(statusEl.textContent).not.toContain("発話中"));
    } finally {
      vi.useRealTimers();
    }
  });

  it("自動再生がブロックされて play() が reject しても合成保留中に口パクが閉じる", async () => {
    vi.useFakeTimers();
    try {
      const urls = [];
      const { frame, statusEl, audios, emit } = await mountVoice(streamConfig, urls, {
        emit: false,
        rejectPlay: true,
      });
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));

      let release;
      chibiLog.speak.mockImplementationOnce(
        (_text, o) =>
          new Promise((resolve) => {
            o?.onChunk?.("data:audio/wav;base64,AAA");
            release = () => {
              o?.onChunk?.("data:audio/wav;base64,BBB");
              resolve(1);
            };
          }),
      );
      emitTurn(emit);
      await vi.waitFor(() => expect(audios).toHaveLength(1));
      await vi.advanceTimersByTimeAsync(500);

      // play() が reject した時点で再生は終わり、合成が保留中でも口は閉じる。
      expect(statusEl.textContent).not.toContain("発話中");
      expect(audios).toHaveLength(1);

      release();
      await vi.advanceTimersByTimeAsync(0);
      expect(statusEl.textContent).not.toContain("発話中");
      expect(audios).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });
  it("ボイス自動再生 ON のとき text_delta でテキスト口パクを始めない", async () => {
    localStorage.removeItem("nous.tts.played");
    vi.useFakeTimers();
    try {
      const urls = [];
      const { frame, statusEl, audios, emit } = await mountVoice(streamConfig, urls, { emit: false });
      await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
      emit({ type: "turn_started" });
      emit({ type: "text_delta", content: "あいう" });
      await vi.advanceTimersByTimeAsync(0);
      expect(statusEl.textContent).not.toContain("発話中");

      // 音声が始まれば口パクは立つ。
      emit({ type: "done", assistant_msg_id: "lip-voice-1" });
      await vi.waitFor(() => expect(audios).toHaveLength(1));
      await vi.advanceTimersByTimeAsync(0);
      expect(statusEl.textContent).toContain("発話中");
    } finally {
      vi.useRealTimers();
      localStorage.removeItem("nous.tts.played");
    }
  });

  it("ボイス自動再生 OFF のとき text_delta で従来どおりテキスト口パクする", async () => {
    const urls = [];
    const { frame, statusEl, emit } = await mountVoice(
      { voice_enabled: true, voice_auto_play: false, voice_streaming: true, voice_engine: "chibi" },
      urls,
      { emit: false },
    );
    await vi.waitFor(() => expect(frame.dataset.state).toBe("live"));
    emit({ type: "turn_started" });
    emit({ type: "text_delta", content: "あいう" });
    expect(statusEl.textContent).toContain("発話中");
  });
});



describe("読み上げの重複防止と再再生（#338）", () => {
  const mount = async (config, messages = [], extraFetch = null) => {
    chibiLog.speak.mockReset();
    chibiLog.speak.mockImplementation(async (_text, opts) => {
      opts?.onChunk?.("data:audio/wav;base64,AAA");
      return 1;
    });
    let es = null;
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          es = this;
        }
        close() {}
      },
    );
    vi.stubGlobal(
      "Audio",
      class {
        constructor(src) {
          this.src = src;
          this.volume = 1;
        }
        addEventListener() {}
        play() {
          return Promise.resolve();
        }
        pause() {}
      },
    );
    const base = stubFetch();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, init) => {
        const u = String(url);
        if (u.endsWith("/config")) return json(config);
        if (extraFetch) {
          const res = await extraFetch(u, init);
          if (res) return res;
        }
        if (u.includes("/sessions/")) return json({ messages });
        return base(url, init);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    return { root, es };
  };

  const emitDone = (es, id) => {
    const emit = (data) => es.onmessage({ data: JSON.stringify(data), lastEventId: "" });
    emit({ type: "turn_started" });
    emit({ type: "text_delta", content: "こんにちは。" });
    emit({ type: "done", assistant_msg_id: id });
  };

  const autoConfig = {
    voice_enabled: true,
    voice_auto_play: true,
    voice_volume: 1,
    voice_streaming: false,
    voice_engine: "chibi",
  };

  it("同じ assistant_msg_id の done をリプレイしても2度鳴らさない", async () => {
    localStorage.removeItem("nous.tts.played");
    const { es } = await mount(autoConfig);
    emitDone(es, "dup-1");
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(1));
    emitDone(es, "dup-1");
    await new Promise((r) => setTimeout(r, 20));
    expect(chibiLog.speak).toHaveBeenCalledTimes(1);
    localStorage.removeItem("nous.tts.played");
  });

  it("別の assistant_msg_id なら鳴る", async () => {
    localStorage.removeItem("nous.tts.played");
    const { es } = await mount(autoConfig);
    emitDone(es, "diff-1");
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(1));
    emitDone(es, "diff-2");
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(2));
    localStorage.removeItem("nous.tts.played");
  });

  it("履歴の assistant 行に読み上げボタンが付き、再生済みでもクリックで鳴る", async () => {
    localStorage.removeItem("nous.tts.played");
    const { root } = await mount({}, [
      { id: "hist-1", role: "assistant", content: "やあ", ts: 1 },
    ]);
    localStorage.setItem("nous.tts.played", JSON.stringify(["hist-1"]));
    const btn = root.querySelector('.msgs button[title="この発言を読み上げる"]');
    expect(btn).not.toBeNull();
    btn.click();
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(1));
    localStorage.removeItem("nous.tts.played");
  });

  it("chibi の合成が失敗したら再生済みにしない", async () => {
    localStorage.removeItem("nous.tts.played");
    const { es } = await mount(autoConfig);
    chibiLog.speak.mockImplementationOnce(async () => {
      throw new Error("boom");
    });
    emitDone(es, "fail-chibi");
    await new Promise((r) => setTimeout(r, 20));
    expect(JSON.parse(localStorage.getItem("nous.tts.played") || "[]")).not.toContain("fail-chibi");
    emitDone(es, "fail-chibi");
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(2));
    await vi.waitFor(() =>
      expect(JSON.parse(localStorage.getItem("nous.tts.played") || "[]")).toContain("fail-chibi"),
    );
    localStorage.removeItem("nous.tts.played");
  });

  it("irodori の /api/tts が非200なら再生済みにしない", async () => {
    localStorage.removeItem("nous.tts.played");
    let fail = true;
    const { es } = await mount(
      {
        voice_enabled: true,
        voice_auto_play: true,
        voice_volume: 1,
        voice_streaming: false,
        voice_engine: "irodori",
      },
      [],
      (u) => {
        if (!u.startsWith("/api/tts/")) return null;
        if (fail) {
          return { ok: false, status: 500, statusText: "err", text: async () => JSON.stringify({ detail: "boom" }) };
        }
        return json({ audio_base64: "AAA", format: "wav" });
      },
    );
    emitDone(es, "fail-irodori");
    await new Promise((r) => setTimeout(r, 20));
    expect(JSON.parse(localStorage.getItem("nous.tts.played") || "[]")).not.toContain("fail-irodori");
    fail = false;
    emitDone(es, "fail-irodori");
    await vi.waitFor(() =>
      expect(JSON.parse(localStorage.getItem("nous.tts.played") || "[]")).toContain("fail-irodori"),
    );
    localStorage.removeItem("nous.tts.played");
  });

  it("同一 assistant_msg_id の同時 done は1回だけ鳴らす", async () => {
    localStorage.removeItem("nous.tts.played");
    const { es } = await mount(autoConfig);
    let release;
    chibiLog.speak.mockImplementationOnce(
      (_text, opts) =>
        new Promise((resolve) => {
          release = () => {
            opts?.onChunk?.("data:audio/wav;base64,AAA");
            resolve(1);
          };
        }),
    );
    emitDone(es, "race-1");
    emitDone(es, "race-1");
    await vi.waitFor(() => expect(release).toBeTypeOf("function"));
    release();
    await vi.waitFor(() => expect(chibiLog.speak).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 20));
    expect(chibiLog.speak).toHaveBeenCalledTimes(1);
    await vi.waitFor(() =>
      expect(JSON.parse(localStorage.getItem("nous.tts.played") || "[]")).toContain("race-1"),
    );
    localStorage.removeItem("nous.tts.played");
  });

  it("localStorage が投げる環境でも loadDev が落ちない", async () => {
    chibiLog.speak.mockReset();
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {}
        close() {}
      },
    );
    vi.stubGlobal("fetch", stubFetch());
    const desc = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      get() {
        throw new Error("denied");
      },
    });
    try {
      const root = document.createElement("div");
      document.body.append(root);
      await expect(loadDev(root, {})).resolves.toBeUndefined();
    } finally {
      if (desc) Object.defineProperty(globalThis, "localStorage", desc);
      else delete globalThis.localStorage;
    }
  });

  it("読み上げ本文が空なら再再生ボタンを出さない", async () => {
    localStorage.removeItem("nous.tts.played");
    const { root, es } = await mount({}, [{ id: "hist-empty", role: "assistant", content: "**", ts: 1 }]);
    expect(root.querySelector('.msgs button[title="この発言を読み上げる"]')).toBeNull();
    const emit = (data) => es.onmessage({ data: JSON.stringify(data), lastEventId: "" });
    emit({ type: "turn_started" });
    emit({ type: "text_delta", content: "**" });
    emit({ type: "done", assistant_msg_id: "live-empty" });
    expect(root.querySelector('.msgs button[title="この発言を読み上げる"]')).toBeNull();
  });

  it("タブ往復（再入）でも同じ msgId を二重に鳴らさない", async () => {
    localStorage.removeItem("nous.tts.played");
    chibiLog.speak.mockReset();
    chibiLog.speak.mockImplementation(async (_text, opts) => {
      opts?.onChunk?.("data:audio/wav;base64,AAA");
      return 1;
    });
    const events = [];
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          events.push(this);
        }
        close() {}
      },
    );
    vi.stubGlobal(
      "Audio",
      class {
        constructor(src) {
          this.src = src;
          this.volume = 1;
        }
        addEventListener() {}
        play() {
          return Promise.resolve();
        }
        pause() {}
      },
    );
    const base = stubFetch();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, init) => {
        const u = String(url);
        if (u.endsWith("/config")) return json(autoConfig);
        return base(url, init);
      }),
    );

    const root1 = document.createElement("div");
    document.body.append(root1);
    const hooks1 = [];
    await loadDev(root1, { onLeave: (fn) => hooks1.push(fn) });
    let release;
    chibiLog.speak.mockImplementationOnce(
      (_text, opts) =>
        new Promise((resolve) => {
          release = () => {
            opts?.onChunk?.("data:audio/wav;base64,AAA");
            resolve(1);
          };
        }),
    );
    emitDone(events.at(-1), "reenter-1");
    await vi.waitFor(() => expect(release).toBeTypeOf("function"));
    for (const fn of hooks1) fn();

    const root2 = document.createElement("div");
    document.body.append(root2);
    await loadDev(root2, { onLeave: () => {} });
    const es2 = events.at(-1);
    emitDone(es2, "reenter-1");
    release();
    await new Promise((r) => setTimeout(r, 20));
    emitDone(es2, "reenter-1");
    await new Promise((r) => setTimeout(r, 20));
    expect(chibiLog.speak).toHaveBeenCalledTimes(1);
    localStorage.removeItem("nous.tts.played");
  });
});

/* #347 ボイス ON/OFF トグル。 */
describe("ボイス ON/OFF トグル（#347）", () => {
  const mountChat = async () => {
    const events = [];
    vi.stubGlobal(
      "EventSource",
      class {
        constructor(url) {
          this.url = url;
          events.push(this);
        }
        close() {}
      },
    );
    chibiLog.speak.mockReset();
    chibiLog.speak.mockImplementation(async () => 1);
    const base = stubFetch();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, init) => {
        const u = String(url);
        if (u.endsWith("/config"))
          return json({
            voice_enabled: true,
            voice_auto_play: true,
            voice_volume: 1,
            voice_streaming: true,
            voice_engine: "chibi",
          });
        if (u.includes("/avatar/manifest")) return json({ rig: { schema: 2, parts: [{ src: "a.png" }] } });
        if (u.includes("/avatar/files/")) return { ok: true, blob: async () => ({}) };
        return base(url, init);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    const es = events.at(-1);
    const emitTurn = () => {
      for (const evt of [
        { type: "turn_started" },
        { type: "text_delta", content: "こんにちは。" },
        { type: "done" },
      ])
        es.onmessage({ data: JSON.stringify(evt), lastEventId: "" });
    };
    return { root, emitTurn };
  };

  it("既定 ON、押すと aria-pressed と localStorage が切り替わる", async () => {
    const { root } = await mountChat();
    const btn = root.querySelector(".chat-head .voice-toggle");
    expect(btn).not.toBeNull();
    expect(btn.classList.contains("chat-icon-btn")).toBe(true);
    expect(btn.querySelector("svg.icon")).not.toBeNull();
    expect(btn.getAttribute("aria-label")).toBe("ボイス ON/OFF");
    expect(btn.getAttribute("aria-pressed")).toBe("true");

    btn.click();
    expect(btn.getAttribute("aria-pressed")).toBe("false");
    expect(localStorage.getItem("nous.voice")).toBe("0");

    btn.click();
    expect(btn.getAttribute("aria-pressed")).toBe("true");
    expect(localStorage.getItem("nous.voice")).toBe("1");
  });

  it("ボイス OFF なら自動読み上げを抑える", async () => {
    localStorage.setItem("nous.voice", "0");
    const { root, emitTurn } = await mountChat();
    const btn = root.querySelector(".chat-head .voice-toggle");
    expect(btn.getAttribute("aria-pressed")).toBe("false");
    emitTurn();
    await new Promise((r) => setTimeout(r, 30));
    expect(chibiLog.speak).not.toHaveBeenCalled();
  });

  it("設定取得の途中で OFF にしても、遅れて届いた自動再生設定で口パクが止まらない", async () => {
    let resolveConfig;
    const pending = new Promise((r) => (resolveConfig = r));
    const events = [];
    vi.stubGlobal(
      "EventSource",
      class {
        constructor(url) {
          this.url = url;
          events.push(this);
        }
        close() {}
      },
    );
    chibiLog.speak.mockReset();
    chibiLog.speak.mockImplementation(async () => 1);
    vi.stubGlobal("WebGL2RenderingContext", function WebGL2RenderingContext() {});
    const rafQueue = [];
    vi.stubGlobal(
      "requestAnimationFrame",
      vi.fn((cb) => {
        rafQueue.push(cb);
        return rafQueue.length;
      }),
    );
    vi.stubGlobal("cancelAnimationFrame", vi.fn());
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:part");
    URL.revokeObjectURL = vi.fn();
    urlRestore = () => {
      if (origCreate === undefined) delete URL.createObjectURL;
      else URL.createObjectURL = origCreate;
      if (origRevoke === undefined) delete URL.revokeObjectURL;
      else URL.revokeObjectURL = origRevoke;
    };
    const base = stubFetch();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, init) => {
        const u = String(url);
        if (u.endsWith("/config")) return pending;
        if (u.includes("/avatar/manifest")) return json({ rig: { schema: 2, parts: [{ src: "a.png" }] } });
        if (u.includes("/avatar/files/")) return { ok: true, blob: async () => ({}) };
        return base(url, init);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    root.querySelector(".chat-head .voice-toggle").click(); // OFF のまま設定が返る
    resolveConfig(json({ voice_enabled: true, voice_auto_play: true, voice_volume: 1, voice_streaming: true, voice_engine: "chibi" }));
    await new Promise((r) => setTimeout(r, 30));
    const es = events.at(-1);
    for (const evt of [{ type: "turn_started" }, { type: "text_delta", content: "こんにちは。" }])
      es.onmessage({ data: JSON.stringify(evt), lastEventId: "" });
    // 古い voiceAuto が true のままだとテキスト口パクが抑止される。OFF なら口パクは動く。
    await vi.waitFor(() => expect(rafQueue.length).toBeGreaterThan(0));
    for (const cb of rafQueue.splice(0)) cb(0);
    await vi.waitFor(() =>
      expect(root.querySelector(".chat-body .avatar-stage-status").textContent).toContain("発話中"),
    );
  });
});


/* メッセージ下の操作アイコン（分岐・読み上げ・コピー）と消費トークン表示。 */
describe("メッセージ下の操作アイコンと消費トークン", () => {
  const mountChat = async (messages = []) => {
    const events = [];
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          events.push(this);
        }
        close() {}
      },
    );
    chibiLog.speak.mockReset();
    chibiLog.speak.mockImplementation(async () => 1);
    const base = stubFetch();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url, init) => {
        const u = String(url);
        if (u.endsWith("/config"))
          return json({
            voice_enabled: false,
            voice_auto_play: false,
            voice_volume: 1,
            voice_streaming: false,
            voice_engine: "chibi",
          });
        if (u.includes("/sessions/")) return json({ messages });
        return base(url, init);
      }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});
    return { root, es: events.at(-1) };
  };

  it("履歴の assistant 行の .msg-foot に分岐・読み上げ・コピーが付く", async () => {
    const { root } = await mountChat([{ id: "a1", role: "assistant", content: "やあ", ts: 1 }]);
    const row = root.querySelector(".msgs .msg.agent");
    const foot = row.querySelector(".msg-foot");
    expect(foot).not.toBeNull();
    expect(
      foot.querySelector('button[title="この発言の前で分岐する（以降を送り直す）"]'),
    ).not.toBeNull();
    expect(foot.querySelector('button[title="この発言を読み上げる"]')).not.toBeNull();
    expect(foot.querySelector('button[title="メッセージをコピー"]')).not.toBeNull();
    expect(row.querySelector(".who .chip-usage")).toBeNull();
    expect(foot.querySelector(".chip-usage")).not.toBeNull();
  });

  it("履歴の user 行に編集とコピーが付き、分岐・読み上げは付かない", async () => {
    const { root } = await mountChat([{ id: "u1", role: "user", content: "ねえ", ts: 1 }]);
    const row = root.querySelector(".msgs .msg.user");
    const foot = row.querySelector(".msg-foot");
    expect(
      foot.querySelector('button[title="この発言を書き換える（版が違えば 409 で弾かれる）"]'),
    ).not.toBeNull();
    expect(foot.querySelector('button[title="メッセージをコピー"]')).not.toBeNull();
    expect(
      foot.querySelector('button[title="この発言の前で分岐する（以降を送り直す）"]'),
    ).toBeNull();
    expect(foot.querySelector('button[title="この発言を読み上げる"]')).toBeNull();
  });

  it("コピーを押すと navigator.clipboard.writeText が本文で呼ばれる", async () => {
    const writeText = vi.fn(async () => {});
    const desc = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    try {
      const { root } = await mountChat([{ id: "u1", role: "user", content: "コピー本文", ts: 1 }]);
      const btn = root.querySelector('.msgs button[title="メッセージをコピー"]');
      btn.click();
      await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("コピー本文"));
    } finally {
      if (desc) Object.defineProperty(navigator, "clipboard", desc);
      else delete navigator.clipboard;
    }
  });

  it("ライブ done で assistant の操作と usage が .msg-foot に付く", async () => {
    const { root, es } = await mountChat([]);
    const emit = (data) => es.onmessage({ data: JSON.stringify(data), lastEventId: "" });
    emit({ type: "turn_started", user_message: "質問", user_msg_id: "live-u1" });
    emit({ type: "text_delta", content: "答え" });
    emit({
      type: "done",
      assistant_msg_id: "live-a1",
      user_msg_id: "live-u1",
      usage: {
        prompt_tokens: 3900,
        completion_tokens: 847,
        cache_read_tokens: 121000,
        cost_usd: 0.0014,
      },
    });
    const agentRow = [...root.querySelectorAll(".msgs .msg.agent")].at(-1);
    const foot = agentRow.querySelector(".msg-foot");
    expect(
      foot.querySelector('button[title="この発言の前で分岐する（以降を送り直す）"]'),
    ).not.toBeNull();
    expect(foot.querySelector('button[title="この発言を読み上げる"]')).not.toBeNull();
    expect(foot.querySelector('button[title="メッセージをコピー"]')).not.toBeNull();
    expect(foot.querySelector(".chip-usage").textContent).toBe("↑3.9k ↓847 R121k $0.0014");
    const userRow = root.querySelector(".msgs .msg.user");
    expect(userRow.querySelector('.msg-foot button[title="メッセージをコピー"]')).not.toBeNull();
  });

  it("id 無しの履歴 assistant 行でも読み上げとコピーは出る（分岐は出ない）", async () => {
    const { root } = await mountChat([{ role: "assistant", content: "旧形式の応答", ts: 1 }]);
    const foot = root.querySelector(".msgs .msg.agent .msg-foot");
    expect(foot).not.toBeNull();
    expect(foot.querySelector('button[title="この発言を読み上げる"]')).not.toBeNull();
    expect(foot.querySelector('button[title="メッセージをコピー"]')).not.toBeNull();
    expect(
      foot.querySelector('button[title="この発言の前で分岐する（以降を送り直す）"]'),
    ).toBeNull();
  });

  it("ライブ done はツールを挟んでもターン全文をコピーする", async () => {
    const writeText = vi.fn(async () => {});
    const desc = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    try {
      const { root, es } = await mountChat([]);
      const emit = (data) => es.onmessage({ data: JSON.stringify(data), lastEventId: "" });
      emit({ type: "turn_started", user_message: "質問" });
      emit({ type: "text_delta", content: "前半" });
      emit({ type: "tool_call", id: "t1", name: "bash", input: { cmd: "ls" } });
      emit({ type: "tool_result", id: "t1", name: "bash", result: "a.txt" });
      emit({ type: "text_delta", content: "後半" });
      emit({ type: "done", assistant_msg_id: "live-a2" });
      const agentRow = [...root.querySelectorAll(".msgs .msg.agent")].at(-1);
      const btn = agentRow.querySelector('.msg-foot button[title="メッセージをコピー"]');
      expect(btn).not.toBeNull();
      btn.click();
      await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith("前半後半"));
    } finally {
      if (desc) Object.defineProperty(navigator, "clipboard", desc);
      else delete navigator.clipboard;
    }
  });

  it("コピー失敗時は execCommand に落ち、textarea を残さず check になる", async () => {
    const clipDesc = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    const execDesc = Object.getOwnPropertyDescriptor(document, "execCommand");
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn(async () => Promise.reject(new Error("denied"))) },
    });
    Object.defineProperty(document, "execCommand", {
      configurable: true,
      writable: true,
      value: vi.fn(() => true),
    });
    try {
      const { root } = await mountChat([{ id: "u1", role: "user", content: "コピー本文", ts: 1 }]);
      const btn = root.querySelector('.msgs button[title="メッセージをコピー"]');
      const before = document.body.querySelectorAll("textarea").length;
      btn.click();
      await vi.waitFor(() => expect(btn.querySelector('svg[data-icon="check"]')).not.toBeNull());
      expect(document.execCommand).toHaveBeenCalledWith("copy");
      expect(document.body.querySelectorAll("textarea").length).toBe(before);
    } finally {
      if (clipDesc) Object.defineProperty(navigator, "clipboard", clipDesc);
      else delete navigator.clipboard;
      if (execDesc) Object.defineProperty(document, "execCommand", execDesc);
      else delete document.execCommand;
    }
  });

  it("fallback も失敗したら x アイコンになる", async () => {
    const clipDesc = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    const execDesc = Object.getOwnPropertyDescriptor(document, "execCommand");
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn(async () => Promise.reject(new Error("denied"))) },
    });
    Object.defineProperty(document, "execCommand", {
      configurable: true,
      writable: true,
      value: vi.fn(() => false),
    });
    try {
      const { root } = await mountChat([{ id: "u1", role: "user", content: "コピー本文", ts: 1 }]);
      const btn = root.querySelector('.msgs button[title="メッセージをコピー"]');
      const before = document.body.querySelectorAll("textarea").length;
      btn.click();
      await vi.waitFor(() => expect(btn.querySelector('svg[data-icon="x"]')).not.toBeNull());
      expect(document.body.querySelectorAll("textarea").length).toBe(before);
    } finally {
      if (clipDesc) Object.defineProperty(navigator, "clipboard", clipDesc);
      else delete navigator.clipboard;
      if (execDesc) Object.defineProperty(document, "execCommand", execDesc);
      else delete document.execCommand;
    }
  });
});

/* #374: 会話レイアウト調整の組み込み。 */
describe("会話レイアウト調整", () => {
  it("ハンドルとスライダーを組み込み、保存値を CSS 変数に復元し、離脱で外す", async () => {
    localStorage.setItem(
      "nous.chatLayout",
      JSON.stringify({ avatarWidth: 360, logTop: 0.65, logMax: 720 }),
    );
    const root = document.createElement("div");
    document.body.append(root);
    const hooks = [];
    await loadDev(root, { onLeave: (fn) => hooks.push(fn) });
    const body = root.querySelector(".chat-pane > .chat-body");
    expect(body.querySelector(".chat-resizer-x")).not.toBeNull();
    expect(body.querySelector(".chat-resizer-y")).not.toBeNull();
    expect(body.style.getPropertyValue("--chat-avatar-w")).toBe("360px");
    expect(body.style.getPropertyValue("--chat-log-top")).toBe("0.65");
    expect(body.style.getPropertyValue("--chat-log-max")).toBe("720px");
    const range = root.querySelector(".chat-head .chat-width-range");
    expect(range).not.toBeNull();
    expect(range.value).toBe("720");

    for (const fn of hooks) fn();
    expect(root.querySelector(".chat-resizer-x")).toBeNull();
    expect(root.querySelector(".chat-resizer-y")).toBeNull();
    expect(root.querySelector(".chat-width-range")).toBeNull();
  });
});

/* #380: 承認確認ダイアログは .chat-main の子に置く（.chat-body の枠に追従させる）。 */
describe("承認ダイアログのホスト（#380）", () => {
  it("dialog_request の .dlg-host は .chat-main の中にあり、.chat-pane 直下ではない", async () => {
    let es = null;
    vi.stubGlobal(
      "EventSource",
      class {
        constructor() {
          es = this;
        }
        close() {}
      },
    );
    const root = document.createElement("div");
    document.body.append(root);
    await loadDev(root, {});

    const host = root.querySelector(".dlg-host");
    expect(host).not.toBeNull();
    expect(host.parentElement.classList.contains("chat-main")).toBe(true);
    expect(root.querySelector(".chat-pane > .dlg-host")).toBeNull();

    es.onmessage({
      data: JSON.stringify({
        type: "dialog_request",
        id: "d1",
        method: "confirm",
        title: "確認",
      }),
    });
    await vi.waitFor(() => expect(host.querySelector(".dlg")).not.toBeNull());
  });
});
