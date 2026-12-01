/* エージェントタブ。ペルソナ一覧 + 各自の最新状態。
 * 状態の正本は /api/v2/overview（既存 API）。ここでは表示だけ。
 */
import { el, get, refresh, render, skeleton, empty, state } from "../lib/core.js";

const EMOTION_LABEL = {
  neutral: "平静",
  joy: "喜び",
  sadness: "悲しみ",
  anger: "怒り",
  fear: "恐れ",
  surprise: "驚き",
  disgust: "嫌悪",
  trust: "信頼",
  anticipation: "期待",
};

function kv(rows) {
  return el(
    "dl",
    { class: "kv" },
    rows.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v ?? "—")]),
  );
}

function agentCard(id, ov, agent = {}) {
  const role = agent.role || "";
  const c = ov?.context || {};
  const place = c.environment || "場所未設定";
  const emotion = EMOTION_LABEL[c.emotion] || c.emotion || "—";
  const intensity = typeof c.emotion_intensity === "number" ? c.emotion_intensity.toFixed(2) : "—";
  return el(
    "article",
    { class: "card agent", "data-agent": id },
    el(
      "header",
      { class: "agent-head" },
      el("span", { class: "avatar", "aria-hidden": "true" }, id.slice(0, 1).toUpperCase()),
      el(
        "div",
        {},
        el("div", { class: "agent-name" }, id),
        // 表示は「{名前} - {ロール}」（計画書8章）。正本は agent.yaml。
        el("div", { class: "agent-role muted" }, role ? `${id} - ${role}` : id),
      ),
    ),
    kv([
      ["場所", place],
      ["感情", `${emotion} ${intensity}`],
      ["モデル", agent?.model || "—"],
      ["記憶", `${ov?.stats?.total_count ?? 0} 件`],
      ["Wiki", `${ov?.wiki?.pages ?? 0} 枚`],
    ]),
    el(
      "div",
      { class: "actions" },
      el("button", { class: "btn", type: "button", onclick: () => openDev(id) }, "チャット"),
      el("button", { class: "btn ghost", type: "button", onclick: () => openWiki(id) }, "Wiki"),
    ),
  );
}

function openDev(id) {
  state.persona = id;
  if (location.hash === "#dev") refresh();
  else location.hash = "#dev";
}
function openWiki(id) {
  state.persona = id;
  if (location.hash === "#wiki") refresh();
  else location.hash = "#wiki";
}

export async function loadAgents(root) {
  render(root, skeleton(4));
  const res = await get("/api/personas");
  if (!res.ok) return render(root, el("p", { class: "err" }, `一覧の取得に失敗した: ${res.error}`));

  const ids = res.data.personas || [];
  state.personas = ids;
  // ロールとモデルは agent.yaml の列。キーが無い旧応答でも落ちないように空で倒す。
  const roles = res.data.roles || {};
  const models = res.data.models || {};
  if (!state.persona && ids.length) state.persona = ids[0];
  if (!ids.length) return render(root, empty("ペルソナがまだ居ない。"));

  const overviews = await Promise.all(ids.map((id) => get(`/api/v2/overview/${encodeURIComponent(id)}`)));
  render(
    root,
    el("h2", {}, "エージェント"),
    el(
      "div",
      { class: "cards" },
      ids.map((id, i) =>
        agentCard(id, overviews[i].ok ? overviews[i].data : null, {
          role: roles[id] || "",
          model: models[id] || "",
        }),
      ),
    ),
  );
}
