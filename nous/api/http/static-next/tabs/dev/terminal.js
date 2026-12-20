/* 端末パネル（#296）。共有 sandbox で1コマンドずつ走らせる。
 * 出力の形は exec_in_sandbox の返り値（stdout_tail / stderr_tail / exit_code）をそのまま。
 * 組み込みは clear / help の2つだけで、どちらもサーバーへは送らない。 */
import { mainName } from "../../lib/chatmsg.js";
import { el, post, state } from "../../lib/core.js";

const HELP = [
  "利用できる入力:",
  "  clear  出力を消す",
  "  help   この説明",
  "  他は sandbox（bash -lc）で実行する",
].join("\n");
const HISTORY_MAX = 50;
const HISTORY_KEY = "nous.term.history";

const loadHistory = () => {
  try {
    const raw = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
    return Array.isArray(raw) ? raw.filter((x) => typeof x === "string").slice(-HISTORY_MAX) : [];
  } catch {
    return [];
  }
};

const saveHistory = (history) => {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(history));
  } catch {
    // 保存できない環境でも履歴は画面内で辿れる。
  }
};

function terminalPanel() {
  const out = el("pre", { "aria-live": "polite" });
  const target = el("span", {});
  const status = el("span", { class: "term-status muted" });
  const input = el("input", {
    class: "txt mono",
    type: "text",
    placeholder: "コマンドを入力 (↑↓ 履歴)",
    "aria-label": "端末のコマンド",
    autocomplete: "off",
  });
  const history = loadHistory();
  let index = history.length; // history のどこを指しているか（末尾＝入力中）
  let draft = ""; // ↑ で辿り始める前の書きかけ。末尾へ戻ったら返す。
  let busy = false;

  const write = (text, cls) => {
    if (!text) return;
    out.append(cls ? el("span", { class: cls }, text) : document.createTextNode(text));
    out.scrollTop = out.scrollHeight;
  };
  const line = (text, cls) => write(text.endsWith("\n") ? text : `${text}\n`, cls);

  const run = async (command) => {
    if (!state.persona) {
      line("先に相手（ペルソナ）を選ぶ。", "term-err");
      return;
    }
    busy = true;
    input.disabled = true;
    status.textContent = "実行中…";
    target.textContent = mainName(state.persona);
    line(`$ ${command}`);
    const res = await post("/api/dev/terminal", { persona: state.persona, command });
    if (!res.ok) {
      line(res.error || "実行に失敗した", "term-err");
    } else {
      const data = res.data || {};
      line(data.stdout_tail || "");
      line(data.stderr_tail || "", "term-err");
      if (data.truncated) line("[出力は打ち切られた]", "muted");
      if (data.exit_code) line(`[exit ${data.exit_code}]`, "term-err");
    }
    busy = false;
    input.disabled = false;
    status.textContent = "";
    input.focus();
  };

  const submit = () => {
    const command = input.value.trim();
    if (!command || busy) return;
    input.value = "";
    if (history[history.length - 1] !== command) history.push(command);
    if (history.length > HISTORY_MAX) history.shift();
    saveHistory(history);
    index = history.length;
    draft = "";
    if (command === "clear") {
      out.replaceChildren();
      return;
    }
    if (command === "help") {
      line(HELP);
      return;
    }
    void run(command);
  };

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submit();
      return;
    }
    if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
    if (!history.length) return;
    e.preventDefault();
    if (e.key === "ArrowUp") {
      if (index === history.length) draft = input.value;
      index = Math.max(0, index - 1);
      input.value = history[index];
      return;
    }
    index = Math.min(history.length, index + 1);
    input.value = index === history.length ? draft : history[index];
  });

  line("help で使い方、clear で出力を消す。");
  target.textContent = mainName(state.persona);
  return el(
    "div",
    { class: "term" },
    el(
      "div",
      { class: "term-bar" },
      el("span", {}, "対象: "),
      target,
      status,
      el(
        "button",
        {
          class: "btn ghost tiny term-clear",
          type: "button",
          title: "出力を消す",
          "aria-label": "出力を消す",
          onclick: () => out.replaceChildren(),
        },
        "クリア",
      ),
    ),
    out,
    el("div", { class: "term-input" }, el("span", { class: "term-ps" }, "$"), input),
  );
}

export { terminalPanel };
