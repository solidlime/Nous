/* 住居タブ。背景画像にエリア矩形を重ね、エージェントを今いる場所へ置く。
 * 場所の語彙は `nous/domain/persona/places.py` が正本（改訂16）。
 * エリア割当はこの画面で定義し、保存はブラウザ側（サーバー契約は S6 で決める）。
 */
import { el, get, render, state } from "../lib/core.js";

const AREAS_KEY = "nous.housing.areas";

// 既定の割当。places.py の語彙に合わせてある（自由に動かしてよい）。
const DEFAULT_AREAS = [
  { name: "談話室", left: 5, top: 10, width: 36, height: 34 },
  { name: "研究区画", left: 56, top: 6, width: 38, height: 30 },
  { name: "格納庫", left: 8, top: 56, width: 40, height: 34 },
  { name: "観測デッキ", left: 58, top: 52, width: 34, height: 36 },
];

function loadAreas() {
  try {
    const raw = JSON.parse(localStorage.getItem(AREAS_KEY) || "null");
    return Array.isArray(raw) && raw.length ? raw : DEFAULT_AREAS;
  } catch {
    return DEFAULT_AREAS;
  }
}

// 場所名は「宇宙ステーション・談話室」のように接頭辞が付くので末尾で照合する。
function areaFor(place, areas) {
  if (!place) return null;
  return areas.find((a) => place.includes(a.name)) || null;
}

export async function loadHousing(root) {
  const areas = loadAreas();
  const bg = el("div", { class: "residence" });
  const actors = el("div", { class: "actors" });
  bg.append(actors);

  for (const a of areas) {
    bg.append(
      el(
        "div",
        { class: "area", style: `left:${a.left}%;top:${a.top}%;width:${a.width}%;height:${a.height}%` },
        el("span", { class: "area-name" }, a.name),
      ),
    );
  }

  render(
    root,
    el("h2", {}, "住居"),
    el("div", { class: "housing" }, bg),
    el("p", { class: "muted" }, "エリアの割当はこの画面で保持する。背景画像は設定タブで差し替える。"),
  );

  const ids = state.personas;
  const res = await Promise.all(ids.map((id) => get(`/api/v2/overview/${encodeURIComponent(id)}`)));
  ids.forEach((id, i) => {
    const place = res[i].ok ? res[i].data?.context?.environment : null;
    const area = areaFor(place, areas);
    if (!area) return;
    actors.append(
      el(
        "div",
        { class: "actor", style: `left:${area.left + 4}%;top:${area.top + 6}%`, title: `${id} — ${place}` },
        el("span", { class: "dot", "aria-hidden": "true" }),
        el("span", {}, id),
      ),
    );
  });

  if (!actors.childElementCount) {
    root.append(el("p", { class: "muted" }, "今どこにも居ない（場所未設定）。"));
  }
}
