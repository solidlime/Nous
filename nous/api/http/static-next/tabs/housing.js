/* 住居タブ。背景にエリア矩形を重ね、エージェントを今いる場所へ置く。
 * 場所の語彙は `nous/domain/persona/places.py` の DEFAULT_PLACES が正本（改訂16）。
 * ここに名前を書き写しているのは、画面側でサーバー定数を引く口がまだ無いため。
 * 増減したら places.py と両方直す。
 */
import { el, emptyCard, ensurePersona, get, render, state, switchPersona } from "../lib/core.js";
import { faceSrc, mainName } from "../lib/chatmsg.js";

const AREAS_KEY = "nous.housing.areas";

// places.py の DEFAULT_PLACES と同じ7箇所。座標はこの画面の初期値で、動かしてよい。
const DEFAULT_AREAS = [
  { name: "自室", left: 4, top: 8, width: 22, height: 34 },
  { name: "ラウンジ", left: 28, top: 8, width: 30, height: 34 },
  { name: "食堂", left: 60, top: 8, width: 34, height: 34 },
  { name: "観測デッキ", left: 4, top: 46, width: 28, height: 30 },
  { name: "研究区画", left: 34, top: 46, width: 28, height: 30 },
  { name: "格納庫", left: 64, top: 46, width: 30, height: 30 },
  { name: "ドック", left: 4, top: 79, width: 90, height: 16 },
];

export function defaultAreas() {
  // 必ず複製を返す。同じ配列を返すと、ドラッグが DEFAULT_AREAS を直に書き換えて
  // 「初期配置に戻す」がドラッグ後の値を復元する（実ブラウザで踏んだ）。
  return DEFAULT_AREAS.map((a) => ({ ...a }));
}

export function loadAreas() {
  try {
    const raw = JSON.parse(localStorage.getItem(AREAS_KEY) || "null");
    return Array.isArray(raw) && raw.length ? raw : defaultAreas();
  } catch {
    return defaultAreas();
  }
}

function saveAreas(areas) {
  try {
    localStorage.setItem(AREAS_KEY, JSON.stringify(areas));
  } catch {
    // 保存できない（プライベートモード等）ときはこの画面だけ動く。次回は初期値に戻る。
  }
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// ドラッグで動かし、右下のつまみで大きさを変える。編集は「割り当て」画面の仕事で、
// 見るだけのときは触れない（誤操作で配置が壊れないように）。
function makeDraggable(node, area, onCommit) {
  node.addEventListener("pointerdown", (ev) => {
    const host = node.parentElement.getBoundingClientRect();
    if (!host.width || !host.height) return;
    const resize = ev.target.classList.contains("grip");
    const startX = ev.clientX;
    const startY = ev.clientY;
    const start = { left: area.left, top: area.top, width: area.width, height: area.height };
    node.setPointerCapture(ev.pointerId);
    node.classList.add("dragging");
    ev.preventDefault();

    const move = (e) => {
      const dx = ((e.clientX - startX) / host.width) * 100;
      const dy = ((e.clientY - startY) / host.height) * 100;
      if (resize) {
        area.width = clamp(Math.round(start.width + dx), 6, 100 - area.left);
        area.height = clamp(Math.round(start.height + dy), 6, 100 - area.top);
      } else {
        area.left = clamp(Math.round(start.left + dx), 0, 100 - area.width);
        area.top = clamp(Math.round(start.top + dy), 0, 100 - area.height);
      }
      node.style.left = `${area.left}%`;
      node.style.top = `${area.top}%`;
      node.style.width = `${area.width}%`;
      node.style.height = `${area.height}%`;
    };
    const up = () => {
      node.removeEventListener("pointermove", move);
      node.removeEventListener("pointerup", up);
      node.removeEventListener("pointercancel", up);
      node.classList.remove("dragging");
      onCommit();
    };
    node.addEventListener("pointermove", move);
    node.addEventListener("pointerup", up);
    node.addEventListener("pointercancel", up);
  });
}

// environment は自由記述（「自室。部屋も外も冷えている。」）。名前を含むかで照合する。
function areaFor(place, areas) {
  if (!place) return null;
  return areas.find((a) => place.includes(a.name)) || null;
}

export async function loadHousing(root) {
  // 漂い（後述）を止める設定は開いた時に1回だけ見る。
  const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
  // 直接開いても一覧と選択が埋まるようにする（先頭のペルソナを選ばせる）。
  await ensurePersona();
  if (!state.personas.length) return render(root, emptyCard("ペルソナがまだ無い。"));

  const areas = loadAreas();
  let editing = false;
  // 背景はモックと同じ住居画像（assets/ に同梱）。無ければ CSS の単色に落ちる。
  const bg = el("div", { class: "residence-bg", style: "background-image:url(/static-next/assets/residence.webp)" });
  const actors = el("div", { class: "actors" });
  const unplaced = el("div", { class: "actors-unplaced", "aria-label": "未割り当て" });
  bg.append(actors);

  const redraw = () => {
    for (const n of bg.querySelectorAll(".area")) n.remove();
    for (const [i, a] of areas.entries()) {
      const node = el(
        "div",
        {
          class: editing ? "area editing" : "area",
          "data-area": i,
          style: `left:${a.left}%;top:${a.top}%;width:${a.width}%;height:${a.height}%`,
        },
        el("i", {}, a.name),
        editing ? el("b", { class: "grip", title: "ドラッグで大きさを変える" }) : null,
      );
      if (editing) makeDraggable(node, a, () => saveAreas(areas));
      bg.insertBefore(node, actors);
    }
  };

  const editBtn = el(
    "button",
    {
      class: "btn ghost",
      type: "button",
      onclick: () => {
        editing = !editing;
        editBtn.textContent = editing ? "編集を終える" : "エリアを割り当てる";
        editBtn.classList.toggle("on", editing);
        hint.textContent = editing
          ? "枠をドラッグで移動、右下の■ で大きさ。変更はこのブラウザに保存される。"
          : "";
        redraw();
      },
    },
    "エリアを割り当てる",
  );
  const resetBtn = el(
    "button",
    {
      class: "btn ghost",
      type: "button",
      onclick: () => {
        areas.splice(0, areas.length, ...defaultAreas());
        saveAreas(areas);
        redraw();
      },
    },
    "初期配置に戻す",
  );
  const hint = el("p", { class: "muted" });

  // ---- キャラチップ。モック 1474–1660 行の `.tok` と同じ器で組む ----------------
  // 動きは CSS の担当: .tok の left/top の transition が「歩き」、`.tok.emo-*` の
  // `.hface` animation が「感情で揺れる」。JS はクラスを当てるだけで座標を書かない。
  const EMO_LOOK = {
    joy: "joy", excitement: "joy", gratitude: "joy", love: "joy", pride: "joy",
    contentment: "joy", awe: "joy", relief: "joy", trust: "joy",
    curiosity: "thinking", anticipation: "thinking", surprise: "thinking",
    anger: "thinking", fear: "thinking",
    sadness: "tired", grief: "tired", loneliness: "tired", anxiety: "tired",
    shame: "tired", guilt: "tired", envy: "tired", contempt: "tired",
    frustration: "tired", disgust: "tired",
  };
  const EMO_JA = {
    joy: "喜び", excitement: "興奮", gratitude: "感謝", love: "愛情", pride: "誇り",
    contentment: "充足", awe: "畏怖", relief: "安堵", trust: "信頼",
    curiosity: "好奇心", anticipation: "期待", surprise: "驚き", anger: "怒り",
    fear: "恐れ", sadness: "悲しみ", grief: "悲嘆", loneliness: "孤独",
    anxiety: "不安", shame: "恥", guilt: "罪悪", envy: "妬み", contempt: "軽蔑",
    frustration: "焦り", disgust: "嫌悪", neutral: "平静",
  };
  // 役割 → ネームプレートのアイコン（モックの rico-* 7種）。当たらなければ雑務。
  const ICON_BY_ROLE = [
    ["オーケストレータ", "crown"], ["orchestr", "crown"],
    ["相談", "advice"], ["advisor", "advice"], ["助言", "advice"],
    ["実装", "build"], ["implement", "build"],
    ["探索", "scout"], ["explor", "scout"],
    ["司書", "book"], ["図書", "book"], ["librar", "book"],
    ["デザイン", "design"], ["design", "design"],
  ];
  const look = (emotion) => EMO_LOOK[String(emotion || "neutral")] || "calm";
  const jaEmotion = (e) => EMO_JA[String(e || "neutral")] || String(e || "—");
  function iconFor(id, role) {
    const s = String(role || "").toLowerCase();
    const hit = ICON_BY_ROLE.find(([k]) => s.includes(k.toLowerCase()));
    if (hit) return hit[1];
    return id === "herta" ? "crown" : "chore";
  }

  // 同じエリアの人数から、重ならない位置を決める（モックの hSlot と同じ螺旋）。
  function slot(area, idx, total) {
    const cx = area.left + area.width / 2;
    const cy = area.top + area.height / 2;
    if (total <= 1) return { x: cx, y: cy };
    const ang = -Math.PI / 2 + (idx / total) * Math.PI * 2;
    const rad = Math.min(area.width * 0.3, area.height * 0.4) * (0.55 + (0.45 * Math.min(total, 5)) / 5);
    return {
      x: clamp(cx + Math.cos(ang) * rad * 1.4, area.left + 7, area.left + area.width - 7),
      y: clamp(cy + Math.sin(ang) * rad, area.top + 12, area.top + area.height - 8),
    };
  }

  const hnow = el("ul", { class: "hnow" });
  const head = el("thead", {});
  const status = el("tbody", {});
  const toks = new Map(); // id -> { node, face, panel, last }
  const nowLines = [];

  // 「いま起きてること」。モックは変化の札だけを流すが、こちらは変化が起きた直後
  // だけでは誰がどこに居るか読めないので、変化の札（3件）の下に在席の一覧を敷く。
  function pushNow(line) {
    nowLines.unshift(line);
    nowLines.length = Math.min(nowLines.length, 3);
    renderNow();
  }
  let seated = [];
  function renderNow() {
    hnow.replaceChildren(
      ...nowLines.map((l) => el("li", {}, l)),
      ...seated.map((l) => el("li", { class: "muted" }, l)),
    );
  }

  // 変化の札（モックの hToast）。2.3秒で消える。積みすぎない。
  function toast(node, text) {
    let box = node.querySelector(".htosts");
    if (!box) {
      box = el("span", { class: "htosts" });
      node.append(box);
    }
    const t = el("span", { class: "htost" }, text);
    box.append(t);
    setTimeout(() => t.remove(), 2300);
    while (box.children.length > 3) box.firstElementChild.remove();
  }

  function chipFor(id, person, container) {
    const node = el("div", { class: "tok", id: `htok-${id}` });
    const plate = el(
      "span",
      { class: "hplate" },
      el("i", { class: `rico rico-${person.icon}` }),
      el("span", { class: "hname" }, person.name),
    );
    const face = el(
      "span",
      { class: "hface" },
      el("img", {
        class: "himg",
        src: faceSrc(id),
        alt: person.name,
        width: "76",
        height: "76",
      }),
    );
    const go = el(
      "button",
      { class: "hgo btn ghost tiny", type: "button", onclick: (ev) => {
        ev.stopPropagation();
        switchPersona(id);
        location.hash = "#dev";
      } },
      "会話を開く",
    );
    const panel = el("span", { class: "hpanel" });
    node.append(plate, face, panel);
    // クリックは詳細の固定/解除（既存挙動）。会話へはパネル内ボタンから。
    let downAt = null;
    node.addEventListener("pointerdown", (ev) => {
      downAt = { x: ev.clientX, y: ev.clientY };
    });
    node.addEventListener("click", (ev) => {
      if (ev.target.closest(".hgo")) return;
      ev.stopPropagation();
      const moved = downAt && Math.hypot(ev.clientX - downAt.x, ev.clientY - downAt.y) > 6;
      downAt = null;
      if (moved) return;
      node.classList.toggle("pinned");
    });
    node._hgo = go;
    container.append(node);
    return { node, face, panel, last: null };
  }

  function paint(person, idx, total) {
    const area = person.area;
    const parent = area ? actors : unplaced;
    const rec = toks.get(person.id) || chipFor(person.id, person, parent);
    toks.set(person.id, rec);
    if (rec.node.parentElement !== parent) parent.append(rec.node);
    const pinned = rec.node.classList.contains("pinned");
    if (area) {
      const p = slot(area, idx, total);
      // 部屋割当と感情はサーバーの実状態のまま。動きを出すのは座標だけで、poll のたびに
      // ±3%/±4% の漂いを足し、CSS の left/top transition に歩かせる。詳細を開いている
      // （pinned）チップは視線を動かさないので止める。
      if (!reduceMotion && !pinned) {
        rec.jx = (Math.random() - 0.5) * 6;
        rec.jy = (Math.random() - 0.5) * 8;
      }
      const jx = rec.jx || 0;
      const jy = rec.jy || 0;
      const x = clamp(p.x + jx, area.left + 7, area.left + area.width - 7);
      const y = clamp(p.y + jy, area.top + 12, area.top + area.height - 8);
      rec.node.style.left = `${x}%`;
      rec.node.style.top = `${y}%`;
      // low は画面の上半分に居るときで、詳細パネルを下に開く。
      rec.node.className =
        "tok" +
        ` emo-${look(person.emotion)}` +
        (y < 45 ? " low" : "") +
        (pinned ? " pinned" : "");
    } else {
      // 未割り当ては通常フローの行に並べる。絶対配置の座標を残すと行と二重になる。
      rec.jx = 0;
      rec.jy = 0;
      rec.node.style.left = "";
      rec.node.style.top = "";
      // ruan は「どの部屋にも居ない」印（モックの未割当と同じ見た目）。
      rec.node.className =
        "tok ruan" + ` emo-${look(person.emotion)}` + (pinned ? " pinned" : "");
    }
    rec.face.title = jaEmotion(person.emotion);
    const rows = [
      ["場所", area ? area.name : "未割り当て"],
      ["活動", person.activity || "—"],
      ["感情", `${jaEmotion(person.emotion)} ${person.intensity.toFixed(2)}`],
    ];
    if (person.role) rows.push(["属性", person.role]);
    rec.panel.replaceChildren(
      el("b", {}, person.name),
      ...rows.map(([k, v]) => el("span", { class: "hr" }, el("span", {}, k), el("span", {}, v))),
      rec.node._hgo,
    );
    if (rec.last) {
      if (rec.last.place !== person.place) {
        toast(rec.node, `→ ${area ? area.name : "未割り当て"}`);
        pushNow(`${person.name} が ${area ? area.name : "未割り当て"} へ移動`);
      }
      if (rec.last.emotion !== person.emotion) toast(rec.node, `→ ${jaEmotion(person.emotion)}`);
    }
    rec.last = { place: person.place, emotion: person.emotion };
  }

  render(
    root,
    el("h2", {}, "住居"),
    el("div", { class: "housing-tools" }, editBtn, resetBtn),
    hint,
    el(
      "div",
      { class: "housing-layout" },
      el(
        "div",
        {},
        bg,
        unplaced,
        el("div", { class: "card", style: "margin-top:12px" }, el("h3", {}, "いま起きてること"), hnow),
      ),
      // 右はモックの談話室ログの席。雑談ログの口がサーバーに無いので、在席と状態を出す。
      el(
        "div",
        { class: "card" },
        el("h3", {}, "在席と状態"),
        el(
          "table",
          {},
          head,
          status,
        ),
      ),
    ),
  );

  redraw();
  pushNow("住居を開いた");

  // roles は /api/personas が返す agent.yaml の列。名前とアイコンの元。
  const people = await get("/api/personas");
  const roles = people.ok ? people.data?.roles || {} : {};

  const draw = async () => {
    const ids = state.personas;
    const res = await Promise.all(ids.map((id) => get(`/api/v2/overview/${encodeURIComponent(id)}`)));
    const rows = [];
    status.replaceChildren();
    const grouped = new Map();
    const persons = ids.map((id, i) => {
      const data = res[i].ok ? res[i].data || {} : {};
      const c = data.context || {};
      const stats = data.stats || {};
      const place = c.environment ?? stats.environment ?? null;
      const area = areaFor(place, areas);
      const person = {
        id,
        // 札は名前だけ（#295）。ロールは詳細パネルの「属性」行に出す。
        name: mainName(id),
        role: roles[id] || "",
        icon: iconFor(id, roles[id]),
        // 活動は状態の自由記述（心 → 身体の順）。場所から決め打ちしない（改訂16）。
        activity: c.mental_state || c.physical_state || "",
        emotion: c.emotion ?? "neutral",
        intensity: Number(c.emotion_intensity ?? 0) || 0,
        place,
        area,
      };
      if (area) grouped.set(area.name, [...(grouped.get(area.name) || []), person]);
      rows.push([id, stats]);
      return person;
    });
    for (const members of grouped.values()) members.forEach((person, idx) => { paint(person, idx, members.length); });
    // どの部屋にも入らなかった者は下端に寄せる（モックの未割当と同じ扱い）。
    const outside = persons.filter((p) => !p.area);
    outside.forEach((person, idx) => { paint(person, idx, outside.length); });
    // 値が1つも無い列は落とす（全行「—」の空列を残さない。#306）。API は warmth /
    // place_since を返す（persona_views.py）ので、データが入ればそのまま出る。
    const num = (v) => (typeof v === "number" ? v.toFixed(2) : "—");
    const since = (v) => (typeof v === "string" && v.length >= 16 ? v.slice(11, 16) : "—");
    const cols = [
      ["疲労", (s) => num(s.fatigue)],
      ["温もり", (s) => num(s.warmth)],
      ["着いてから", (s) => since(s.place_since)],
      // 誰も居ないときまで列を削ると見出しが「誰」だけになるので、行が有るときだけ削る。
    ].filter(([, cell]) => !rows.length || rows.some(([, s]) => cell(s) !== "—"));
    head.replaceChildren(el("tr", {}, el("th", {}, "誰"), ...cols.map(([label]) => el("th", {}, label))));
    for (const [id, stats] of rows) {
      status.append(el("tr", {}, el("td", {}, mainName(id)), ...cols.map(([, cell]) => el("td", {}, cell(stats)))));
    }
    if (!ids.length) {
      seated = ["誰も居ない。"];
      renderNow();
      return;
    }
    seated = persons.map((p) => `${p.name} — ${p.area ? p.area.name : p.place || "場所未設定"}`);
    if (!persons.some((p) => p.area)) seated.unshift("誰もエリアに居ない。");
    renderNow();
  };

  await draw();
  // 6秒ごとに実データを取り直す。部屋割当や感情は実状態のまま動かさない
  // （モックの乱数タイマーは真似しない）。部屋内の微小な漂いだけを paint で足す。
  // タブを離れて root が外れたら止める。
  const timer = setInterval(() => {
    if (!root.isConnected) {
      clearInterval(timer);
      return;
    }
    void draw();
  }, 6000);
}
