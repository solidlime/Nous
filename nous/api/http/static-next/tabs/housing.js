/* 住居タブ。背景にエリア矩形を重ね、エージェントを今いる場所へ置く。
 * 場所の語彙は `nous/domain/persona/places.py` の DEFAULT_PLACES が正本（改訂16）。
 * ここに名前を書き写しているのは、画面側でサーバー定数を引く口がまだ無いため。
 * 増減したら places.py と両方直す。
 */
import { el, ensurePersona, get, render, state } from "../lib/core.js";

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
    const resize = ev.target.classList.contains("area-resize");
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

const FACES = ["herta", "ruan-mei", "doll-001", "doll-009", "doll-011", "doll-042", "doll-057"];
function faceFor(id) {
  return FACES.includes(id) ? id : "doll-001";
}

// environment は自由記述（「自室。部屋も外も冷えている。」）。名前を含むかで照合する。
function areaFor(place, areas) {
  if (!place) return null;
  return areas.find((a) => place.includes(a.name)) || null;
}

export async function loadHousing(root) {
  // 直接開いても一覧と選択が埋まるようにする（先頭のペルソナを選ばせる）。
  await ensurePersona();
  if (!state.personas.length) return render(root, el("p", { class: "muted" }, "ペルソナがまだ無い。"));

  const areas = loadAreas();
  let editing = false;
  // 背景はモックと同じ住居画像（assets/ に同梱）。無ければ CSS の単色に落ちる。
  const bg = el("div", { class: "residence-bg", style: "background-image:url(/static-next/assets/residence.webp)" });
  const actors = el("div", { class: "actors" });
  bg.append(actors);

  const redraw = () => {
    bg.querySelectorAll(".area").forEach((n) => n.remove());
    for (const [i, a] of areas.entries()) {
      const node = el(
        "div",
        {
          class: editing ? "area editing" : "area",
          "data-area": i,
          style: `left:${a.left}%;top:${a.top}%;width:${a.width}%;height:${a.height}%`,
        },
        el("span", { class: "area-name" }, a.name),
        editing ? el("span", { class: "area-resize", title: "ドラッグで大きさを変える" }) : null,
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

  // モックの「いま起きてること」。エリアに入れた者も入れなかった者も落とさない。
  const hnow = el("ul", { class: "hnow" });
  const status = el("tbody", {});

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
        el("div", { class: "card", style: "margin-top:12px" }, el("h3", {}, "いま起きてること"), hnow),
      ),
      // 右はモックの談話ログの席。ログの口がサーバーに無いので、在席者の実データだけ置く。
      el(
        "div",
        { class: "card" },
        el("h3", {}, "在席と状態"),
        el(
          "table",
          {},
          el("thead", {}, el("tr", {}, el("th", {}, "誰"), el("th", {}, "疲労"), el("th", {}, "温もり"), el("th", {}, "着いてから"))),
          status,
        ),
      ),
    ),
  );

  redraw();

  const ids = state.personas;
  const res = await Promise.all(ids.map((id) => get(`/api/v2/overview/${encodeURIComponent(id)}`)));

  // 数値は stats に平坦化して載っている（persona_views._build_stats_context）。
  const num = (v) => (typeof v === "number" ? v.toFixed(2) : "—");
  const since = (v) => (typeof v === "string" && v.length >= 16 ? v.slice(11, 16) : "—");
  ids.forEach((id, i) => {
    const data = res[i].ok ? res[i].data || {} : {};
    const stats = data.stats || {};
    const place = data.context?.environment ?? stats.environment ?? null;
    hnow.append(el("li", {}, `${id} — ${place || "場所未設定"}`));
    status.append(
      el(
        "tr",
        {},
        el("td", {}, id),
        el("td", {}, num(stats.fatigue)),
        el("td", {}, num(stats.warmth)),
        el("td", {}, since(stats.place_since)),
      ),
    );
  });
  if (!ids.length) hnow.append(el("li", { class: "muted" }, "誰も居ない。"));

  let placed = 0;
  ids.forEach((id, i) => {
    const place = res[i].ok ? res[i].data?.context?.environment : null;
    const area = areaFor(place, areas);
    if (!area) return;
    placed += 1;
    // 同じエリアに複数居ると重なるので、縦に少しずつずらす。
    const offset = actors.querySelectorAll(`[data-in="${area.name}"]`).length;
    actors.append(
      el(
        "div",
        {
          class: "actor",
          "data-in": area.name,
          style: `left:${area.left + 3}%;top:${area.top + 6 + offset * 7}%`,
          title: `${id} — ${place}`,
        },
        el("img", { class: "actor-face", src: `/static-next/assets/char-${faceFor(id)}.webp`, alt: id, loading: "lazy" }),
        el("span", {}, id),
      ),
    );
  });

  if (!placed) hnow.prepend(el("li", { class: "muted" }, "誰もエリアに居ない。"));
}
