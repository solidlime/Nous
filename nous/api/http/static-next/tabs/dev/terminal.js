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

function terminalPanel() {
  const out = el("pre", { "aria-live": "polite" });
  const target = el("span", {});
  const status = el("span", { class: "term-status muted" });
  const input = el("input", {
    class: "txt mono",
    type: "text",
    placeholder: "ls / git status / help / clear",
    "aria-label": "端末のコマンド",
    autocomplete: "off",
  });
  const history = [];
  let index = 0; // history のどこを指しているか（末尾＝入力中）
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
    index = history.length;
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
    index = Math.max(0, Math.min(history.length, index + (e.key === "ArrowUp" ? -1 : 1)));
    input.value = index === history.length ? "" : history[index];
  });

  line("help で使い方、clear で出力を消す。");
  target.textContent = mainName(state.persona);
  return el(
    "div",
    { class: "term" },
    el("div", { class: "term-bar" }, el("span", {}, "対象: "), target, status),
    out,
    el("div", { class: "term-input" }, el("span", { class: "term-ps" }, "$"), input),
  );
}

export { terminalPanel };
