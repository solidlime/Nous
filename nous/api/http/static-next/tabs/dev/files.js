/* ファイルツリー（#252）。共有 sandbox の /workspace を読む。読むだけで書かない。
 * 1階層ずつ遅延展開する——/workspace には worktrees が溜まるので、丸ごと先読みしない。
 * 名前検索（#287）だけは根を再帰で掘らせる（打ち切りはサーバ側の上限）。 */
import { el, get } from "../../lib/core.js";
import { icon } from "../../lib/icons.js";

function filesPanel() {
  const tree = el("ul", { class: "ftree" });
  const note = el("p", { class: "muted" });
  const view = el("pre", { class: "ftree-view" }, "ファイルを選ぶと中身を出す。");
  const find = el("input", {
    class: "txt ftree-find",
    type: "search",
    placeholder: "ファイル名を検索",
    "aria-label": "ファイル名を検索",
  });
  let loading = false;
  // 検索は打鍵ごとに飛ぶ。古い応答が後から届いても、最新の入力の結果だけを描く。
  let seq = 0;

  const openFile = async (path) => {
    const res = await get(`/api/dev/file?path=${encodeURIComponent(path)}`);
    view.textContent = res.ok ? res.data.text : `開けない: ${res.error}`;
  };

  // 検索結果は木にせず平らに並べるので、表示名は根からの相対パス（同じ名前を区別する）。
  const fileRow = (label, path) => {
    const row = el("li", {}, el("button", { class: "ghost ftree-file", type: "button" }, label));
    row.querySelector("button").onclick = () => openFile(path);
    return row;
  };

  const entryRow = (entry, parent) => {
    const path = parent ? `${parent}/${entry.name}` : entry.name;
    if (entry.type !== "dir") return fileRow(entry.name, path);
    const children = el("ul", {});
    children.hidden = true;
    // ▸/▾ は回転で表す（文字ではなく線画。#302）。開閉は .open が正。
    const btn = el(
      "button",
      { class: "ghost ftree-dir", type: "button", "aria-expanded": "false" },
      icon("caretRight", 10),
      el("span", {}, entry.name),
    );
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
      btn.classList.toggle("open", !children.hidden);
      btn.setAttribute("aria-expanded", String(!children.hidden));
    };
    return el("li", {}, btn, children);
  };

  const load = async () => {
    if (loading) return;
    loading = true;
    seq++;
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

  const search = async (query) => {
    const mine = ++seq;
    const res = await get(`/api/dev/files?q=${encodeURIComponent(query)}`);
    if (mine !== seq) return;
    if (!res.ok) {
      note.textContent = `検索できない: ${res.error}`;
      return;
    }
    const entries = Array.isArray(res.data?.entries) ? res.data.entries : null;
    if (!entries) {
      note.textContent = "検索の応答が想定と違う（entries が無い）。";
      return;
    }
    tree.replaceChildren(...entries.map((e) => fileRow(e.path || e.name, e.path || e.name)));
    if (!entries.length) note.textContent = `「${query}」に一致するファイルは無い。`;
    else note.textContent = res.data.truncated ? `一致が多いので ${entries.length} 件だけ出している。` : "";
  };

  // 1打鍵ごとに根を掘らせない。空にしたらツリーへ戻す。
  let timer = null;
  find.addEventListener("input", () => {
    const query = find.value.trim();
    clearTimeout(timer);
    timer = setTimeout(() => (query ? search(query) : load()), 300);
  });

  const bar = el(
    "div",
    { class: "ftree-bar" },
    el("button", { class: "btn ghost", type: "button", onclick: load }, "再読込"),
    find,
  );
  load();
  return el("div", { class: "ftree-wrap" }, bar, note, tree, view);
}

export { filesPanel };
