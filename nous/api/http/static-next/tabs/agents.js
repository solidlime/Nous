/* エージェントタブ。ペルソナ一覧 + 各自の最新状態。
 * 状態の正本は /api/v2/overview（既存 API）。ここでは表示だけ。
 * 器はモック prototype/webui-mock/index.html:402-468
 * （h2 + 直近イベントの .card + .grid.agents のカード群）に寄せている。
 */
import { del, el, emptyCard, get, post, refresh, render, skeleton, state, switchPersona } from "../lib/core.js";
import { displayName, faceFor, mainName, nameInText, roleSuffix } from "../lib/chatmsg.js";
import { trapFocus } from "../lib/focus-trap.js";
import { openAgentSettings } from "../lib/agent-settings.js";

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

// 種別のバッジ（モック 412-413 / 419-420 と同じ3種）。
// サーバーに種別の概念は無いので、id が読める分だけ付ける。知らない id には付けない。
function kindBadge(id) {
  if (id === "herta") return el("span", { class: "badge" }, "本体");
  if (id === "ruan-mei") return el("span", { class: "badge p" }, "アドバイザー");
  if (/^doll/i.test(id)) return el("span", { class: "badge gray" }, "人形");
  return null;
}

function agentCard(id, ov, agent = {}) {
  const role = agent.role || "";
  const c = ov?.context || {};
  const place = c.environment || "場所未設定";
  const emotion = EMOTION_LABEL[c.emotion] || c.emotion || "—";
  const intensity = typeof c.emotion_intensity === "number" ? c.emotion_intensity.toFixed(2) : "—";
  return el(
    "article",
    // 選択中のペルソナ（topbar の切替と揃える）は枠で示す（WebUI改善 Wave 1）。
    { class: "card" + (state.persona === id ? " active" : ""), "data-agent": id },
    el(
      "header",
      { class: "agent-head" },
      el("img", {
        class: "avatar-img",
        src: `/static-next/assets/char-${faceFor(id)}.webp`,
        alt: id,
        loading: "lazy",
      }),
      el(
        "div",
        {},
        // 名前が主、ロールは従行（#295）。同じ行に置くとどちらが名前か読めない。
        el("div", { class: "agent-name" }, mainName(id), " ", kindBadge(id)),
        // 従行はロールだけ。ID を繰り返さない（名前の無い id は mainName が id を返す）。
        role ? el("div", { class: "agent-role muted" }, roleSuffix(id, role)) : null,
      ),
    ),
    kv([
      ["場所", place],
      ["感情", `${emotion} ${intensity}`],
      ["モデル", agent?.model || "—"],
      ["記憶", `${ov?.stats?.total_count ?? 0} 件`],
      ["Wiki", `${ov?.wiki?.pages ?? 0} 枚`],
    ]),
    // 主操作は1つ（会話を開く）。4つのモーダルは副操作として小さく下に並べる。
    el("div", { class: "agent-cta" }, el("button", { class: "btn primary-cta", type: "button", onclick: () => openDev(id) }, "会話を開く")),
    el(
      "div",
      { class: "actions sub" },
      el("button", { class: "btn ghost", type: "button", "data-modal": "mem", "data-agent": id, onclick: () => openModal("mem", id) }, "記憶"),
      el("button", { class: "btn ghost", type: "button", "data-modal": "state", "data-agent": id, onclick: () => openModal("state", id) }, "状態"),
      el("button", { class: "btn ghost", type: "button", "data-modal": "diary", "data-agent": id, onclick: () => openModal("diary", id) }, "日記"),
      el("button", { class: "btn ghost", type: "button", "data-modal": "settings", "data-agent": id, onclick: () => openModal("settings", id) }, "設定"),
      // 削除は誤操作の代償が大きいので、色を変えて右端へ分ける。
      agent?.onDelete
        ? el(
            "button",
            { class: "btn danger", type: "button", onclick: agent.onDelete },
            "削除",
          )
        : null,
    ),
  );
}

function openDev(id) {
  switchPersona(id);
  if (location.hash === "#dev") refresh();
  else location.hash = "#dev";
}

/* ---- 直近イベント（モック 404-409 の .card + .sysmsg）。
 * 口は既存の /api/inbox/timeline（timeline タブと同じもの）。新しい口は叩かない。
 * 取れない・空のときはこのカード自体を出さない。 ---- */
function eventText(raw) {
  if (!raw) return "";
  try {
    const d = JSON.parse(raw);
    if (typeof d === "object" && d !== null)
      return String(d.message ?? d.question ?? d.text ?? d.summary ?? "");
    return String(d);
  } catch {
    return String(raw);
  }
}

function eventLine(r) {
  const t = String(r.created_at || "");
  const hhmm = (/T(\d\d:\d\d)/.exec(t) || [])[1] || t.slice(0, 16);
  const body = eventText(r.body_json);
  // 直近イベントはタイムラインへの導線も兼ねる（文言は変えない）。
  const openTimeline = () => (location.hash = "#timeline");
  return el(
    "div",
    {
      class: "sysmsg clickable",
      role: "button",
      tabindex: "0",
      title: "タイムラインを開く",
      onclick: openTimeline,
      onkeydown: (e) => {
        if (e.key === "Enter" || e.key === " ") openTimeline();
      },
    },
    `${hhmm} ${displayName(r.sender_id)} → ${displayName(r.recipient_id)} ${r.kind || ""}${body ? `「${body}」` : ""}`.trim(),
  );
}

function eventsCard(threads) {
  const rows = [];
  for (const t of threads || []) {
    if (!Array.isArray(t)) continue;
    for (const r of t) {
      rows.push(r);
      if (rows.length >= 3) break;
    }
    if (rows.length >= 3) break;
  }
  if (!rows.length) return null;
  return el("section", { class: "card" }, el("h3", {}, "直近イベント"), ...rows.map(eventLine));
}

/* ---- カードのモーダル (記憶/状態/日記/設定)。モックの openModal と同じ4種。
 * データはこの画面が既に取ったものだけ (overview + personas)。新しい口は叩かない。
 * 日誌だけは既存の /api/v2/recent を開いた瞬間に読む (一覧では取らない)。 ---- */
const MODAL_TITLES = { mem: "記憶", state: "状態", diary: "日記", settings: "設定" };

// この画面が取った overview / personas をモーダル用に残す (開くたびに取り直さない)。
const overviewById = new Map();
const metaById = new Map();

// 開いているモーダルのフォーカストラップ（Escape もここが受ける）。
let modalTrap = null;

export function closeModal() {
  if (modalTrap) {
    modalTrap.release();
    modalTrap = null;
  }
  for (const n of document.querySelectorAll(".modal-back")) n.remove();
}

// モックと同じく backdrop 押下と Esc で閉じる。開き直したら器は1つだけ残す。
export async function openModal(kind, agentKey) {
  closeModal();
  const id = String(agentKey ?? "");
  const ov = overviewById.get(id) || null;
  const back = el("div", { class: "modal-back" });
  const shut = el("button", { class: "btn ghost", type: "button", onclick: () => closeModal() }, "閉じる");
  const box = el(
    "div",
    { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": "modal-title" },
    el("div", { class: "modal-head" }, el("span", { id: "modal-title" }, `${MODAL_TITLES[kind] || "詳細"} — ${displayName(id)}`), shut),
    el("div", { class: "modal-body" }),
  );
  back.append(box);
  back.addEventListener("click", (e) => {
    if (e.target === back) closeModal();
  });
  document.body.append(back);
  modalTrap = trapFocus(box, { onEscape: closeModal });
  const body = box.querySelector(".modal-body");
  if (kind === "mem") body.append(memBody(ov));
  else if (kind === "state") body.append(stateBody(ov));
  else if (kind === "settings") {
    // 設定は編集器そのもの。器を二重に開かない（モックも単独モーダル）。
    closeModal();
    return openAgentSettings(id, { onOpenSettingsTab: openConfig });
  }
  else body.append(await diaryBody(id));
  return back;
}

// 記憶。overview の stats / wiki だけ出す (persona_dashboard_v2.py:72-80)。
function memBody(ov) {
  const stats = ov?.stats || {};
  const wiki = ov?.wiki || {};
  const total = stats.total_count ?? 0;
  const ratio = typeof stats.linked_ratio === "number" ? `${Math.round(stats.linked_ratio * 100)} %` : "—";
  const reading = Array.isArray(wiki.reading) ? wiki.reading : [];
  return el(
    "div",
    {},
    kv([
      ["記憶", `${total} 件`],
      ["紐付け率", ratio],
      ["Wiki", `${wiki.pages ?? 0} 枚 / ${wiki.projects ?? 0} 件`],
    ]),
    el("h3", {}, "今日の読み物"),
    reading.length
      ? el("ul", { class: "unplaced" }, reading.map((r) => el("li", {}, r.title || r.slug || "")))
      : el("p", { class: "muted" }, "読み物の記録はまだ無い。"),
  );
}

// 状態。overview の context / stats / state_memories だけ出す (装備の追加取得はしない)。
function stateBody(ov) {
  const c = ov?.context || {};
  const stats = ov?.stats || {};
  const sm = ov?.state_memories || {};
  const emotion = EMOTION_LABEL[c.emotion] || c.emotion || "—";
  const intensity = typeof c.emotion_intensity === "number" ? c.emotion_intensity.toFixed(2) : "—";
  const place = c.environment || "場所未設定";
  const since = stats.place_since ? ` (滞在: ${stats.place_since})` : "";
  const fatigue = c.fatigue ?? stats.fatigue ?? "—";
  const heart = c.heart_rate ?? stats.heart_rate ?? "—";
  return el(
    "div",
    {},
    kv([
      ["感情", `${emotion} ${intensity}`],
      ["場所", `${place}${since}`],
      ["体調", `疲労 ${fatigue} / 心拍 ${heart}`],
      ["外見", c.appearance || "—"],
      ["最終会話", c.last_conversation_time || "—"],
    ]),
    el("h3", {}, "体の記憶"),
    el("p", { class: "muted" }, sm.physical_state?.content || "体の記録はまだ無い。"),
    el("h3", {}, "心の記憶"),
    el("p", { class: "muted" }, sm.mental_state?.content || "心の記録はまだ無い。"),
  );
}

// 日誌。専用の口が無いので既存の /api/v2/recent を10件読む (persona_dashboard_v2.py:184)。
async function diaryBody(id) {
  const res = await get(`/api/v2/recent/${encodeURIComponent(id)}?limit=10`);
  if (!res.ok) return el("p", { class: "err" }, `日誌の取得に失敗した: ${res.error}`);
  const rows = res.data.recent || [];
  if (!rows.length) return el("p", { class: "muted" }, "日誌はまだ無い。");
  return el(
    "div",
    {},
    rows.map((m) =>
      el(
        "div",
        { class: "card" },
        el("div", { class: "muted" }, m.created_at || m.key || ""),
        el("div", {}, m.content || ""),
      ),
    ),
  );
}

// モックの「設定タブを開く」と同じ導線。モーダルを閉じて #config へ飛ぶ。
function openConfig() {
  closeModal();
  if (location.hash === "#config") refresh();
  else location.hash = "#config";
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

/* 関係と使用量は .grid.two の2枚に畳む（モックにこの節は無いので器だけ寄せる）。
 * カードの器は loadAgents が持つ。ここは中身の列だけ返す。 */
function relationContent(id, data, meta) {
  const head = el("div", { class: "agent-name" }, displayName(id, meta?.role));
  if (!data?.relationships?.length) {
    return [
      head,
      el("p", { class: "muted" }, "関係の記録はまだ無い。会話の中で関係が動くと、そのターンに書かれる。"),
    ];
  }
  return [
    head,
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
            el("span", { class: "relation-peer" }, displayName(r.peer_id)),
            r.current ? el("span", { class: "badge" }, "今の相手") : null,
          ),
          r.status ? el("div", { class: "relation-status muted" }, nameInText(r.status)) : null,
          meter(r.trust, "信頼"),
          meter(r.affinity, "親密"),
        ),
      ),
    ),
  ];
}

/** 使用量の計測（5群の残り）。プロセス内の値と永続値が混ざるので、
 *  応答の scopes を見て「この数字は何の範囲か」を添える。 */
function metricsContent(id, data, meta) {
  const head = el("div", { class: "agent-name" }, displayName(id, meta?.role));
  if (!data) return [head, el("p", { class: "muted" }, "計測を取れなかった。")];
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
  return [
    head,
    el(
      "dl",
      { class: "kv" },
      rows.flatMap(([k, v, sc]) => [
        el("dt", { title: sc ? `${sc} の範囲` : "" }, k),
        el("dd", {}, `${v}${sc ? ` (${sc})` : ""}`),
      ]),
    ),
  ];
}

/** ペルソナの追加・削除。名前の検証（英数・-・_）はサーバーの役目なので
 *  ここで先回りしない。失敗の文言はサーバーの error.message をそのまま出す。 */
function personaAdmin(reload) {
  const name = el("input", { type: "text", placeholder: "新しいペルソナ名（英数・-・_）" });
  const add = el("button", { class: "btn", type: "button" }, "作成");
  const msg = el("p", { class: "muted" }, "");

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
    { class: "card" },
    el("h3", {}, "ペルソナを追加"),
    el("div", { class: "chat-input" }, name, add),
    msg,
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
  // 表示名の正本は agent.yaml の name。chatmsg の displayName がここを見る。
  state.personaNames = res.data.names || {};
  // キャラチップの保存値（顔画像の名前）。空なら chatmsg の自動割り当てに落ちる。
  state.personaFaces = res.data.faces || {};
  if (!state.persona && ids.length) state.persona = ids[0];
  // 0 人のときも作成フォームを出す。ここで早期 return すると、最初の
  // ペルソナを作る口がこの画面から消える（旧 / の setup ページが唯一の
  // 入口だったので、/ を新画面へ切り替えた瞬間に詰む）。
  if (!ids.length) {
    return render(
      root,
      el("h2", {}, "エージェント"),
      emptyCard("まだ誰も居ない。最初の1人を作るところから始めるの。"),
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
  // 直近イベントは timeline タブと同じ口。取れない・空なら出さない（新しい口は叩かない）。
  const tl = await get("/api/inbox/timeline");
  const threads = tl.ok && Array.isArray(tl.data.threads) ? tl.data.threads : [];
  // モーダル用に残す (開くたびに取り直さない)。overview は persona 単位の正本。
  overviewById.clear();
  metaById.clear();
  ids.forEach((id, i) => {
    if (overviews[i].ok) overviewById.set(id, overviews[i].data);
    metaById.set(id, { role: roles[id] || "", model: models[id] || "" });
  });
  render(
    root,
    el("h2", {}, "エージェント"),
    eventsCard(threads),
    el(
      "div",
      { class: "grid agents" },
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
    personaAdmin(() => loadAgents(root)),
    el(
      "div",
      { class: "grid two" },
      el(
        "section",
        { class: "card" },
        el("h3", {}, "関係"),
        el(
          "p",
          { class: "muted" },
          "相手ごとの信頼と親密。ターン中に抽出された値で、画面からは編集しない。",
        ),
        ...ids.flatMap((id, i) => relationContent(id, relations[i].ok ? relations[i].data : null, metaById.get(id))),
      ),
      el(
        "section",
        { class: "card" },
        el("h3", {}, "使用量"),
        el(
          "p",
          { class: "muted" },
          "検索とツールはプロセス内の値（再起動で 0 に戻る）。Wiki は DB に残る。",
        ),
        ...ids.flatMap((id, i) => metricsContent(id, metrics[i].ok ? metrics[i].data : null, metaById.get(id))),
      ),
    ),
  );
}
