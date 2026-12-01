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

function loadAreas() {
  try {
    const raw = JSON.parse(localStorage.getItem(AREAS_KEY) || "null");
    return Array.isArray(raw) && raw.length ? raw : DEFAULT_AREAS;
  } catch {
    return DEFAULT_AREAS;
  }
}

// 顔の絵は assets/ に居る分だけ。居ないペルソナは頭文字に落とす（404 を踏ませない）。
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
  // 背景はモックと同じ住居画像（assets/ に同梱）。無ければ CSS の単色に落ちる。
  const bg = el("div", { class: "residence", style: "background-image:url(/static-next/assets/residence.webp)" });
  const actors = el("div", { class: "actors" });
  bg.append(actors);

  for (const [i, a] of areas.entries()) {
    bg.append(
      el(
        "div",
        { class: "area", "data-area": i, style: `left:${a.left}%;top:${a.top}%;width:${a.width}%;height:${a.height}%` },
        el("span", { class: "area-name" }, a.name),
      ),
    );
  }

  const unplaced = el("ul", { class: "unplaced" });

  render(
    root,
    el("h2", {}, "住居"),
    el("div", { class: "housing" }, bg),
    unplaced,
  );

  const ids = state.personas;
  const res = await Promise.all(ids.map((id) => get(`/api/v2/overview/${encodeURIComponent(id)}`)));
  let placed = 0;
  ids.forEach((id, i) => {
    const place = res[i].ok ? res[i].data?.context?.environment : null;
    const area = areaFor(place, areas);
    if (!area) {
      unplaced.append(el("li", {}, `${id} — ${place || "場所未設定"}`));
      return;
    }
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

  if (!placed) unplaced.prepend(el("li", { class: "muted" }, "誰もエリアに居ない。"));
}
