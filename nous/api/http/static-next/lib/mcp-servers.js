/* MCPセクション: 共有カタログの登録/削除/有効トグル + ペルソナ別わりあて。
 * 正本APIは /api/mcp/servers と /api/mcp/assignments/{persona}。秘匿ヘッダーは
 * マスク済みで返る。編集でマスクをそのまま送るとサーバーが実値を保持する。 */
import { mainName } from "./chatmsg.js";
import { confirmAction } from "./confirm.js";
import { del, el, get, post, put, render, state } from "./core.js";

function parseJsonObj(text, label) {
  const t = (text || "").trim();
  if (!t) return {};
  try {
    const v = JSON.parse(t);
    if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("not object");
    return v;
  } catch {
    throw new Error(`${label} はJSONオブジェクトで書いてちょうだい。`);
  }
}

function parseArgs(text) {
  // args は空白区切り（引用符の凝った解釈はしない。JSON配列で書けばそちらを優先）。
  const t = (text || "").trim();
  if (!t) return [];
  if (t.startsWith("[")) {
    const v = JSON.parse(t);
    if (!Array.isArray(v)) throw new Error("args はJSON配列か空白区切りで書いてちょうだい。");
    return v.map(String);
  }
  return t.split(/\s+/);
}

/** host へ MCPセクション一式を描く。isCurrent() が false になったら続きを書かない。 */
export async function mcpSection(host, isCurrent = () => true) {
  let personas = state.personas.length ? [...state.personas] : [];
  if (!personas.length) {
    const list = await get("/api/personas");
    if (!isCurrent()) return;
    if (list.ok) {
      personas = list.data?.personas || [];
      state.personaNames = list.data?.names || state.personaNames;
    }
  }
  if (!isCurrent()) return;

  const status = el("span", { class: "muted" });
  const listBox = el("div", {});
  const assignBox = el("div", {});
  let servers = [];
  let assignments = {};

  async function reload() {
    const res = await get("/api/mcp/servers");
    if (!isCurrent()) return;
    if (!res.ok) return render(listBox, el("p", { class: "err" }, `MCP一覧の取得に失敗した: ${res.error}`));
    servers = res.data?.servers || [];
    assignments = res.data?.assignments || {};
    paintList();
    paintAssign();
  }

  function paintList() {
    const rows = servers.map((s) => {
      const toggle = el("input", { type: "checkbox", "aria-label": `${s.name} を有効にする` });
      toggle.checked = s.enabled !== false;
      toggle.addEventListener("change", async () => {
        const r = await put(`/api/mcp/servers/${encodeURIComponent(s.id)}`, { enabled: toggle.checked });
        status.textContent = r.ok ? `${s.name} を${toggle.checked ? "有効" : "無効"}にした。` : `失敗した: ${r.error}`;
        if (!r.ok) toggle.checked = !toggle.checked;
      });
      return el(
        "div",
        { class: "skillrow" },
        el("b", {}, s.name),
        el("span", { class: "muted" }, s.transport === "http" ? s.url : [s.command, ...(s.args || [])].join(" ")),
        el("label", { class: "muted" }, toggle, "有効"),
        el(
          "button",
          {
            class: "btn ghost",
            type: "button",
            onclick: async () => {
              const users = Object.entries(assignments).filter(([, ids]) => (ids || []).includes(s.id));
              const warn = users.length
                ? `\n現在 ${users.map(([p]) => mainName(p)).join("、")} が使っている。削除するとわりあては自動で外れる。`
                : "";
              if (!(await confirmAction(`${s.name} を完全に削除する？${warn}`))) return;
              const r = await del(`/api/mcp/servers/${encodeURIComponent(s.id)}?confirm=1`);
              status.textContent = r.ok ? `${s.name} を削除した。` : `削除に失敗した: ${r.error}`;
              if (r.ok) reload();
            },
          },
          "削除",
        ),
      );
    });
    render(
      listBox,
      el("h3", {}, `登録済み（${servers.length} 件）`),
      ...(rows.length ? rows : [el("p", { class: "muted" }, "まだ無い。")]),
    );
  }

  // ペルソナ選択はこのペインのローカル（chatSection と同じく state.persona は書き換えない）。
  let picked = personas.includes(state.persona) ? state.persona : personas[0];
  let assignSeq = 0;
  function paintAssign() {
    if (!personas.length) return render(assignBox, el("p", { class: "muted" }, "ペルソナがまだ居ない。"));
    const mine = ++assignSeq;
    const current = new Set(assignments[picked] || []);
    const checks = new Map();
    const rows = servers.map((s) => {
      const cb = el("input", { type: "checkbox", "aria-label": `${s.name} を ${mainName(picked)} にわりあてる` });
      cb.checked = current.has(s.id);
      checks.set(s.id, cb);
      return el("label", { class: "muted" }, cb, ` ${s.name}`);
    });
    const sel = el("select", { class: "txt", "aria-label": "ペルソナ" }, personas.map((p) => el("option", { value: p }, mainName(p))));
    sel.value = picked;
    sel.addEventListener("change", () => {
      picked = sel.value;
      paintAssign();
    });
    render(
      assignBox,
      el("h3", {}, "ペルソナ別わりあて"),
      el("div", { class: "frow" }, el("label", {}, "ペルソナ"), el("div", { class: "ctl" }, sel)),
      el("div", {}, ...rows),
      el(
        "button",
        {
          class: "btn",
          type: "button",
          onclick: async () => {
            const ids = servers.filter((s) => checks.get(s.id)?.checked).map((s) => s.id);
            const r = await put(`/api/mcp/assignments/${encodeURIComponent(picked)}`, { servers: ids });
            status.textContent = r.ok ? `${mainName(picked)} のわりあてを保存した（次のターンから効く）。` : `保存に失敗した: ${r.error}`;
            if (r.ok && mine === assignSeq) reload();
          },
        },
        "わりあてを保存",
      ),
    );
  }

  // 登録フォーム
  const nameIn = el("input", { type: "text", class: "txt", placeholder: "例: mcp-hub" });
  const transportSel = el(
    "select",
    { class: "txt" },
    el("option", { value: "http" }, "http（URL）"),
    el("option", { value: "stdio" }, "stdio（コマンド）"),
  );
  const urlIn = el("input", { type: "text", class: "txt", placeholder: "http://localhost:26263/mcp" });
  const commandIn = el("input", { type: "text", class: "txt", placeholder: "uvx" });
  const argsIn = el("input", { type: "text", class: "txt", placeholder: "空白区切り、またはJSON配列" });
  const headersIn = el("textarea", { class: "txt", rows: "2", placeholder: '{"Authorization": "Bearer ..."}' });
  const row = (label, ctl) => el("div", { class: "frow" }, el("label", {}, label), el("div", { class: "ctl" }, ctl));
  const form = el(
    "div",
    {},
    el("h3", {}, "新規登録"),
    row("名前", nameIn),
    row("形式", transportSel),
    row("URL", urlIn),
    row("コマンド", commandIn),
    row("引数", argsIn),
    row("ヘッダー/env (JSON)", headersIn),
    el(
      "button",
      {
        class: "btn",
        type: "button",
        onclick: async () => {
          let body;
          try {
            body = {
              name: nameIn.value.trim(),
              transport: transportSel.value,
              url: urlIn.value.trim(),
              command: commandIn.value.trim(),
              args: parseArgs(argsIn.value),
              headers: parseJsonObj(headersIn.value, "ヘッダー"),
              enabled: true,
            };
          } catch (e) {
            status.className = "err";
            status.textContent = e.message;
            return;
          }
          const r = await post("/api/mcp/servers", body);
          status.className = r.ok ? "muted" : "err";
          status.textContent = r.ok ? `${body.name} を登録した。` : `登録に失敗した: ${r.error}`;
          if (r.ok) reload();
        },
      },
      "登録",
    ),
  );

  host.append(
    el("p", { class: "muted" }, "全ペルソナで共有するカタログ。登録しただけでは効かず、ペルソナごとにわりあてる必要がある。秘匿ヘッダーはマスク表示で、空欄のまま送れば保持される。"),
    listBox,
    form,
    assignBox,
    el("div", {}, status),
  );
  await reload();
}
