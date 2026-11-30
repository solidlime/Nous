/* 設定タブ。6セクション（一般/外観/モデル/スキル/プラグイン/システム）。
 * 正本は /api/settings（読み取り専用）。ペルソナ別設定はここに置かない（改訂21）。
 *
 * 形: { <section>: { <key>: {value, default_value, source, hot_reload, description} } }
 * セクション名を6タブへ寄せる。未知のセクションは「システム」に入れる（取りこぼさない）。
 */
import { el, get, render } from "../lib/core.js";

const SECTIONS = [
  { id: "general", label: "一般", groups: ["general", "server", "cors", "mcp_security"] },
  { id: "appearance", label: "外観", groups: ["appearance", "ui", "webui"] },
  { id: "model", label: "モデル", groups: ["embedding", "reranker", "qdrant", "api_keys", "memory_enrichment", "search", "memory"] },
  { id: "skills", label: "スキル", groups: [] },
  { id: "plugins", label: "プラグイン", groups: ["plugin", "mcp_client"] },
  { id: "system", label: "システム", groups: ["wiki", "irodori", "workers"] },
];

function groupOf(section) {
  const hit = SECTIONS.find((s) => s.groups.includes(section));
  return hit ? hit.id : "system";
}

function fieldRow(group, key, meta) {
  const value = meta?.value;
  const isBool = typeof value === "boolean";
  const isList = Array.isArray(value);
  let ctl;

  if (isBool) {
    ctl = el("input", { type: "checkbox", "data-key": `${group}.${key}` });
    ctl.checked = value;
  } else if (isList || (typeof value === "object" && value !== null)) {
    ctl = el("textarea", { rows: "2", "data-key": `${group}.${key}` }, JSON.stringify(value));
  } else {
    ctl = el("input", { type: typeof value === "number" ? "number" : "text", value: value ?? "", "data-key": `${group}.${key}` });
  }

  return el(
    "div",
    { class: "frow" },
    el("label", { title: meta?.description || key }, `${group}.${key}`),
    el(
      "div",
      { class: "ctl" },
      ctl,
      el("span", { class: `src ${meta?.source || "default"}` }, meta?.source || "default"),
      meta?.hot_reload ? el("span", { class: "badge g" }, "即時反映") : null,
    ),
  );
}

export async function loadConfig(root) {
  render(root, el("div", { class: "sk" }));
  const [setRes, skillRes] = await Promise.all([get("/api/settings"), get("/api/skills")]);
  if (!setRes.ok) return render(root, el("p", { class: "err" }, `設定の取得に失敗した: ${setRes.error}`));

  // セクション -> タブ。未知のセクションもシステムへ寄せて全部出す。
  const buckets = {};
  for (const [section, keys] of Object.entries(setRes.data.settings || {})) {
    const id = groupOf(section);
    (buckets[id] ||= []).push([section, keys]);
  }

  const body = el("div", { class: "setbody" });
  const nav = el("div", { class: "setnav", role: "tablist" });

  const show = (id) => {
    for (const b of nav.querySelectorAll("button")) b.classList.toggle("active", b.dataset.set === id);
    body.replaceChildren();

    if (id === "skills") {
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
      return;
    }
    for (const [section, keys] of groups) {
      body.append(el("h3", {}, section));
      for (const [key, meta] of Object.entries(keys)) body.append(fieldRow(section, key, meta));
    }
  };

  for (const s of SECTIONS) {
    nav.append(el("button", { type: "button", role: "tab", "data-set": s.id, onclick: () => show(s.id) }, s.label));
  }

  render(
    root,
    el("h2", {}, "設定"),
    el("div", { class: "glass settings" }, el("div", { class: "settings-layout" }, nav, body)),
  );
  show(SECTIONS[0].id);
}
