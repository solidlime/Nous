/* 設定タブ。6セクション（一般/外観/モデル/スキル/プラグイン/システム）+ チャット。
 * 正本は /api/settings（読み取り）と PUT /api/settings（書き込み）。
 * ペルソナ別のチャット設定だけは別系統（/api/chat/{persona}/config）。
 *
 * 形: { <section>: { <key>: {value, default_value, source, hot_reload, description} } }
 * セクション名を6タブへ寄せる。未知のセクションは「システム」に入れる（取りこぼさない）。
 *
 * S8 で書き込みを足した（#219）。以前は表示だけで、値を変える口が新画面に無かった。
 * 保存は 1 フィールド単位。フォーム全体を送ると、触っていない項目まで
 * 巻き戻す事故が起きるため。
 */
import { el, ensurePersona, get, post, put, render, state } from "../lib/core.js";

const SECTIONS = [
  { id: "general", label: "一般", groups: ["general", "server", "cors", "mcp_security"] },
  { id: "appearance", label: "外観", groups: ["appearance", "ui", "webui"] },
  { id: "model", label: "モデル", groups: ["embedding", "reranker", "qdrant", "api_keys", "memory_enrichment", "search", "memory"] },
  { id: "skills", label: "スキル", groups: [] },
  { id: "chat", label: "チャット", groups: [] },
  { id: "plugins", label: "プラグイン", groups: ["plugin", "mcp_client"] },
  { id: "system", label: "システム", groups: ["wiki", "irodori", "workers"] },
];

function groupOf(section) {
  const hit = SECTIONS.find((s) => s.groups.includes(section));
  return hit ? hit.id : "system";
}

/** 入力の生値を、サーバーが期待する型へ寄せる。 */
export function coerce(ctl, value) {
  if (ctl.type === "checkbox") return ctl.checked;
  if (ctl.type === "number") {
    const n = Number(value);
    return Number.isFinite(n) ? n : value;
  }
  if (ctl.dataset.json === "1") {
    try {
      return JSON.parse(value);
    } catch {
      return value; // 壊れた JSON はそのまま送り、サーバーの検証に任せる
    }
  }
  return value;
}

function fieldRow(section, key, meta, onSave) {
  const value = meta?.value;
  const isBool = typeof value === "boolean";
  const isObj = Array.isArray(value) || (typeof value === "object" && value !== null);
  const isSecret = meta?.source === "masked" || /^\*+$/.test(String(value ?? ""));
  let ctl;

  if (isBool) {
    ctl = el("input", { type: "checkbox", "data-key": `${section}.${key}` });
    ctl.checked = value;
  } else if (isObj) {
    ctl = el("textarea", { rows: "2", "data-key": `${section}.${key}`, "data-json": "1" }, JSON.stringify(value));
  } else {
    ctl = el("input", {
      type: typeof value === "number" ? "number" : "text",
      value: value ?? "",
      "data-key": `${section}.${key}`,
    });
  }

  const status = el("span", { class: "muted" }, "");
  const save = el("button", { class: "btn ghost small", type: "button" }, "保存");
  save.addEventListener("click", async () => {
    save.disabled = true;
    status.className = "muted";
    status.textContent = "保存中…";
    const ok = await onSave(section, key, coerce(ctl, ctl.value));
    save.disabled = false;
    status.className = ok ? "muted" : "err";
    status.textContent = ok ? "保存した" : "失敗した";
  });

  return el(
    "div",
    { class: "frow" },
    el("label", { title: meta?.description || key }, `${section}.${key}`),
    el(
      "div",
      { class: "ctl" },
      ctl,
      el("span", { class: `src ${meta?.source || "default"}` }, meta?.source || "default"),
      meta?.hot_reload ? el("span", { class: "badge g" }, "即時反映") : null,
      isSecret ? el("span", { class: "badge" }, "秘匿") : null,
      save,
      status,
    ),
  );
}

/** ルート設定の1項目を書く。成功で true。 */
async function saveSetting(section, key, value) {
  const res = await put("/api/settings", { category: section, key, value });
  return res.ok;
}

// ---- ペルソナ別チャット設定。平らな dict なので1項目ずつ保存する。 ----
async function chatSection(body) {
  const persona = await ensurePersona();
  if (!persona) {
    body.append(el("p", { class: "muted" }, "ペルソナがまだ居ない。"));
    return;
  }
  body.append(el("div", { class: "sk" }));
  const res = await get(`/api/chat/${encodeURIComponent(persona)}/config`);
  body.replaceChildren();
  if (!res.ok) {
    body.append(el("p", { class: "err" }, `チャット設定の取得に失敗した: ${res.error}`));
    return;
  }
  const data = res.data || {};
  const q = el("input", { type: "search", placeholder: "項目名で絞る（例: temperature）" });
  const rows = el("div", {});
  const all = Object.entries(data).filter(([, v]) => typeof v !== "object" || v === null);

  const paint = () => {
    const needle = q.value.trim().toLowerCase();
    rows.replaceChildren(
      ...all
        .filter(([k]) => !needle || k.toLowerCase().includes(needle))
        .map(([k, v]) =>
          fieldRow("chat", k, { value: v, source: "file" }, async (_section, key, val) => {
            const r = await post(`/api/chat/${encodeURIComponent(persona)}/config`, { [key]: val });
            return r.ok;
          }),
        ),
    );
  };
  q.addEventListener("input", paint);
  body.append(
    el("p", { class: "muted" }, `${persona} のチャット設定。秘匿項目はマスク済みの値が返る（変更しなければ据え置き）。`),
    q,
    rows,
  );
  paint();
}

// ---- システム: 診断と再読込状態 ----
async function systemExtras() {
  const box = el("div", {});
  const [diag, status] = await Promise.all([
    get("/api/settings/diagnostics"),
    get("/api/settings/status"),
  ]);

  const warn = diag.ok ? diag.data || {} : null;
  box.append(
    el(
      "h3",
      {},
      "診断",
    ),
    !diag.ok
      ? el("p", { class: "err" }, `診断に失敗した: ${diag.error}`)
      : warn?.ok
        ? el("p", { class: "muted" }, "警告なし。")
        : el(
            "div",
            { class: "cards tight" },
            (warn?.warnings || []).map((w) =>
              el("div", { class: "card" }, el("strong", {}, w.code || "警告"), el("p", { class: "muted" }, w.message || "")),
            ),
          ),
  );

  const reloads = status.ok ? Object.entries(status.data?.reload_status || {}) : [];
  box.append(
    el("h3", {}, "再読込の状態"),
    !status.ok
      ? el("p", { class: "err" }, `状態の取得に失敗した: ${status.error}`)
      : reloads.length
        ? el(
            "div",
            { class: "cards tight" },
            reloads.map(([k, v]) =>
              el("div", { class: "card" }, el("strong", {}, k), el("p", { class: "muted" }, JSON.stringify(v))),
            ),
          )
        : el("p", { class: "muted" }, "再読込待ちは無い。"),
  );
  return box;
}

export async function loadConfig(root) {
  render(root, el("div", { class: "sk" }));
  const setRes = await get("/api/settings");
  if (!setRes.ok) return render(root, el("p", { class: "err" }, `設定の取得に失敗した: ${setRes.error}`));

  // セクション -> タブ。未知のセクションもシステムへ寄せて全部出す。
  const buckets = {};
  for (const [section, keys] of Object.entries(setRes.data.settings || {})) {
    const id = groupOf(section);
    (buckets[id] ||= []).push([section, keys]);
  }

  const body = el("div", { class: "setbody" });
  const nav = el("div", { class: "setnav", role: "tablist" });

  const show = async (id) => {
    for (const b of nav.querySelectorAll("button")) b.classList.toggle("active", b.dataset.set === id);
    body.replaceChildren();

    if (id === "chat") {
      await chatSection(body);
      return;
    }
    if (id === "skills") {
      const skillRes = await get("/api/skills");
      const skills = skillRes.ok ? skillRes.data || [] : [];
      body.append(
        el("p", { class: "muted" }, `${skills.length} 件（読み取り専用）`),
        el(
          "div",
          { class: "cards tight" },
          skills.map((s) => el("div", { class: "card" }, el("strong", {}, s.name || "—"), el("p", { class: "muted" }, (s.description || "").slice(0, 140)))),
        ),
      );
      return;
    }
    if (id === "appearance") {
      body.append(el("p", { class: "muted" }, "外観の設定はまだサーバーに無い。住居の背景は住居タブ側で持つ。"));
    }

    const groups = buckets[id] || [];
    if (!groups.length && id !== "appearance") {
      body.append(el("p", { class: "muted" }, "このセクションに項目は無い。"));
    }
    for (const [section, keys] of groups) {
      body.append(el("h3", {}, section));
      for (const [key, meta] of Object.entries(keys)) body.append(fieldRow(section, key, meta, saveSetting));
    }
    if (id === "system") body.append(await systemExtras());
  };

  for (const s of SECTIONS) {
    nav.append(el("button", { type: "button", role: "tab", "data-set": s.id, onclick: () => show(s.id) }, s.label));
  }

  render(
    root,
    el("h2", {}, "設定"),
    el("div", { class: "glass settings" }, el("div", { class: "settings-layout" }, nav, body)),
  );
  await show(SECTIONS[0].id);
  // 参照だけの変数を残さない（state は将来のフィルタ用に読む想定が無いので触らない）。
  void state;
}
