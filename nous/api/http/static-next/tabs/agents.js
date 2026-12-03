/* エージェントタブ。ペルソナ一覧 + 各自の最新状態。
 * 状態の正本は /api/v2/overview（既存 API）。ここでは表示だけ。
 */
import { del, el, get, post, refresh, render, skeleton, state } from "../lib/core.js";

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
      // 削除は誤操作の代償が大きいので、色を変えて右端へ分ける。
      agent?.onDelete
        ? el(
            "button",
            { class: "btn ghost small danger", type: "button", onclick: agent.onDelete },
            "削除",
          )
        : null,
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

// 0..100 の値を横棒で見せる。数値だけだと 82 と 91 の差が読めない。
function meter(value, label) {
  const v = typeof value === "number" ? Math.max(0, Math.min(100, value)) : null;
  return el(
    "div",
    { class: "meter", title: `${label}: ${v ?? "—"}` },
    el("span", { class: "meter-label" }, label),
    el("span", { class: "meter-track" }, el("span", { class: "meter-fill", style: `width:${v ?? 0}%` })),
    el("span", { class: "meter-value" }, v ?? "—"),
  );
}

/** 相手ごとの関係（12.5.7）。読み取りだけ — 書くのはターン中の抽出。 */
function relationCard(id, data) {
  if (!data?.relationships?.length) {
    return el(
      "article",
      { class: "card relation", "data-relation": id },
      el("header", { class: "agent-name" }, id),
      el("p", { class: "muted" }, "関係の記録はまだ無い。会話の中で関係が動くと、そのターンに書かれる。"),
    );
  }
  return el(
    "article",
    { class: "card relation", "data-relation": id },
    el("header", { class: "agent-name" }, id),
    el(
      "div",
      { class: "relation-rows" },
      data.relationships.map((r) =>
        el(
          "div",
          { class: r.current ? "relation-row current" : "relation-row" },
          el(
            "div",
            { class: "relation-head" },
            el("span", { class: "relation-peer" }, r.peer_id),
            r.current ? el("span", { class: "badge" }, "今の相手") : null,
          ),
          r.status ? el("div", { class: "relation-status muted" }, r.status) : null,
          meter(r.trust, "信頼"),
          meter(r.affinity, "親密"),
        ),
      ),
    ),
  );
}

/** 使用量の計測（5群の残り）。プロセス内の値と永続値が混ざるので、
 *  応答の `scopes` を見て「この数字は何の範囲か」を添える。 */
function metricsCard(id, data) {
  if (!data) return el("article", { class: "card", "data-metrics": id }, el("header", { class: "agent-name" }, id), el("p", { class: "muted" }, "計測を取れなかった。"));
  const search = data.search || {};
  const tools = data.tools || {};
  const wiki = data.wiki || {};
  const wikiTotal = Object.values(wiki).reduce((a, b) => a + Number(b || 0), 0);
  const scope = data.scopes || {};
  const rows = [
    ["検索", Number(search.count ?? search.total ?? 0), scope.search],
    ["ツール", Number(tools.count ?? tools.total ?? 0), scope.tools],
    ["Wiki 編纂", wikiTotal, scope.wiki],
  ];
  return el(
    "article",
    { class: "card", "data-metrics": id },
    el("header", { class: "agent-name" }, id),
    el(
      "dl",
      { class: "kv" },
      rows.flatMap(([k, v, sc]) => [
        el("dt", { title: sc ? `${sc} の範囲` : "" }, k),
        el("dd", {}, `${v}${sc ? ` (${sc})` : ""}`),
      ]),
    ),
  );
}

/** ペルソナの追加・削除。名前の検証（英数・-・_）はサーバーの役目なので
 *  ここで先回りしない。失敗の文言はサーバーの error.message をそのまま出す。 */
function personaAdmin(reload) {
  const name = el("input", { placeholder: "新しいペルソナ名（英数・-・_）" });
  const add = el("button", { class: "btn small", type: "button" }, "作成");
  const msg = el("span", { class: "muted" }, "");

  add.addEventListener("click", async () => {
    const v = name.value.trim();
    if (!v) return;
    add.disabled = true;
    msg.className = "muted";
    msg.textContent = "作成中…";
    const res = await post("/api/personas", { name: v });
    add.disabled = false;
    if (!res.ok) {
      msg.className = "err";
      msg.textContent = `失敗: ${res.error}`;
      return;
    }
    state.persona = v;
    await reload();
  });

  return el(
    "section",
    { class: "glass tight" },
    el("h3", {}, "ペルソナを追加"),
    el("div", { class: "row" }, name, add, msg),
  );
}

/** 1人を消す。記憶も設定も消えて取り戻せないので、名前を打ち直させる。 */
export async function removePersona(id, reload) {
  if (!window.confirm(`「${id}」を削除する？ 記憶も設定も全部消える。取り消せない。`)) return;
  const typed = window.prompt(`確認のためもう一度名前を入れて:「${id}」`, "");
  if (typed !== id) return;
  const res = await del(`/api/personas/${encodeURIComponent(id)}`);
  if (!res.ok) {
    window.alert(`削除できなかった: ${res.error}`);
    return;
  }
  if (state.persona === id) state.persona = null;
  await reload();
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
  // 0 人のときも作成フォームを出す。ここで早期 return すると、最初の
  // ペルソナを作る口がこの画面から消える（旧 / の setup ページが唯一の
  // 入口だったので、/ を新画面へ切り替えた瞬間に詰む）。
  if (!ids.length) {
    return render(
      root,
      el("h2", {}, "エージェント"),
      el("p", { class: "muted" }, "まだ誰も居ない。最初の1人を作るところから始めるの。"),
      personaAdmin(() => loadAgents(root)),
    );
  }

  const overviews = await Promise.all(ids.map((id) => get(`/api/v2/overview/${encodeURIComponent(id)}`)));
  // 関係は overview に載せていない（相手の数だけ増えるので初回描画を重くする）。
  const relations = await Promise.all(
    ids.map((id) => get(`/api/v2/relationships/${encodeURIComponent(id)}`)),
  );
  // 計測は1人ずつ取る（一括の口が無い）。検索とツールはプロセス内の値なので
  // 再起動で 0 に戻る。そのことを画面に書くために scopes を一緒に返させている。
  const metrics = await Promise.all(ids.map((id) => get(`/api/metrics/${encodeURIComponent(id)}`)));
  render(
    root,
    el("h2", {}, "エージェント"),
    personaAdmin(() => loadAgents(root)),
    el(
      "div",
      { class: "cards" },
      ids.map((id, i) =>
        agentCard(
          id,
          overviews[i].ok ? overviews[i].data : null,
          {
            role: roles[id] || "",
            model: models[id] || "",
            onDelete: () => removePersona(id, () => loadAgents(root)),
          },
        ),
      ),
    ),
    el("h2", {}, "関係"),
    el(
      "p",
      { class: "muted" },
      "相手ごとの信頼と親密。ターン中に抽出された値で、画面からは編集しない。",
    ),
    el(
      "div",
      { class: "cards tight" },
      ids.map((id, i) => relationCard(id, relations[i].ok ? relations[i].data : null)),
    ),
    el("h2", {}, "使用量"),
    el(
      "p",
      { class: "muted" },
      "検索とツールはプロセス内の値（再起動で 0 に戻る）。Wiki は DB に残る。",
    ),
    el(
      "div",
      { class: "cards tight" },
      ids.map((id, i) => metricsCard(id, metrics[i].ok ? metrics[i].data : null)),
    ),
  );
}
