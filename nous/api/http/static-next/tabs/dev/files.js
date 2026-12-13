/* ファイルツリー（#252）。共有 sandbox の /workspace を読む。読むだけで書かない。 */
import { el, get } from "../../lib/core.js";

/* ファイルツリー（#252）。共有 sandbox の /workspace を読む。読むだけで書かない。
 * 1階層ずつ遅延展開する——/workspace には worktrees が溜まるので、丸ごと先読みしない。 */
function filesPanel() {
  const tree = el("ul", { class: "ftree" });
  const note = el("p", { class: "muted" });
  const view = el("pre", { class: "ftree-view" }, "ファイルを選ぶと中身を出す。");
  let loading = false;

  const entryRow = (entry, parent) => {
    const path = parent ? `${parent}/${entry.name}` : entry.name;
    if (entry.type !== "dir") {
      const row = el("li", {}, el("button", { class: "ghost ftree-file", type: "button" }, entry.name));
      row.querySelector("button").onclick = async () => {
        const res = await get(`/api/dev/file?path=${encodeURIComponent(path)}`);
        view.textContent = res.ok ? res.data.text : `開けない: ${res.error}`;
      };
      return row;
    }
    const children = el("ul", {});
    children.hidden = true;
    const btn = el("button", { class: "ghost ftree-dir", type: "button" }, `▸ ${entry.name}`);
    let loaded = false;
    btn.onclick = async () => {
      if (!loaded) {
        const res = await get(`/api/dev/files?path=${encodeURIComponent(path)}`);
        if (!res.ok) {
          note.textContent = `開けない: ${res.error}`;
          return;
        }
        loaded = true;
        const kids = Array.isArray(res.data?.entries) ? res.data.entries : [];
        for (const child of kids) children.append(entryRow(child, path));
        if (!kids.length) children.append(el("li", { class: "muted" }, "空"));
      }
      children.hidden = !children.hidden;
      btn.textContent = `${children.hidden ? "▸" : "▾"} ${entry.name}`;
    };
    return el("li", {}, btn, children);
  };

  const load = async () => {
    if (loading) return;
    loading = true;
    note.textContent = "";
    tree.replaceChildren();
    const res = await get("/api/dev/files");
    loading = false;
    if (!res.ok) {
      note.textContent = `ツリーを読めない: ${res.error}`;
      return;
    }
    // 形が違いを上の層で捨てない——黙って空の木に見せない。
    const entries = Array.isArray(res.data?.entries) ? res.data.entries : null;
    if (!entries) {
      note.textContent = "ツリーの応答が想定と違う（entries が無い）。";
      return;
    }
    // path は空（根）か相対。根のときは parent を渡さない。
    for (const entry of entries) tree.append(entryRow(entry, res.data.path || ""));
    if (!entries.length) {
      note.textContent = res.data.missing
        ? "共有ワークスペースはまだ作られていない（dev_workspace を一度使うと出来る）。"
        : "ワークスペースが空。";
    }
  };

  const bar = el(
    "div",
    { class: "ftree-bar" },
    el("button", { class: "btn ghost", type: "button", onclick: load }, "再読込"),
  );
  load();
  return el("div", { class: "ftree-wrap" }, bar, note, tree, view);
}

export { filesPanel };
