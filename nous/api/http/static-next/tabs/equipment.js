/* 装備タブ。所持品の一覧・追加・編集・削除・装備/解除。
 *
 * 正本は /api/v2/equipment/{persona}（装備スロット。解決済みの値が入る）と
 * /api/items/{persona}（所持品一覧・書き込み）。装備は slot -> item_name の辞書で送る。
 *
 * 装備の変更は外見（appearance）を書き換える。サーバー側が
 * recompute_appearance を呼ぶので、画面は結果を取り直すだけでよい。
 * ここで外見を自前で計算しないこと（二重の正本を作らない）。
 */
import { mainName } from "../lib/chatmsg.js";
import { del, el, emptyCard, ensurePersona, get, post, put, render } from "../lib/core.js";

/** スロットの並び。サーバーの VALID_SLOTS（nous/domain/equipment/entities.py:9）と揃える。 */
export const SLOTS = ["top", "bottom", "shoes", "outer", "head", "accessory_1", "accessory_2", "accessory_3"];

/** スロットの表示名（#305）。未知のスロットは原文のまま出す——訳の無い名前で行を壊さない。 */
export const SLOT_LABEL = {
  top: "トップス",
  bottom: "ボトムス",
  shoes: "靴",
  outer: "アウター",
  head: "頭",
  accessory_1: "アクセサリ1",
  accessory_2: "アクセサリ2",
  accessory_3: "アクセサリ3",
  // 旧データ・スタブの名前も日本語に寄せる（残すと英語が混ざる）。
  body: "胴体",
  hand: "手",
  back: "背中",
  legs: "脚",
  feet: "足",
  accessory: "アクセサリ",
};
export function slotLabel(slot) {
  return SLOT_LABEL[slot] || String(slot ?? "");
}

/** 装備中の item_name から slot を引く。当てはまらなければ null。 */
export function slotOf(equipment, itemName) {
  if (!equipment || !itemName) return null;
  for (const [slot, value] of Object.entries(equipment)) {
    if (value === itemName) return slot;
  }
  return null;
}

/** 一覧の行を「装備中が先、次に名前順」で並べる。 */
export function sortItems(items, equipment) {
  return [...(items || [])].sort((a, b) => {
    const ea = slotOf(equipment, a.item_name) ? 0 : 1;
    const eb = slotOf(equipment, b.item_name) ? 0 : 1;
    if (ea !== eb) return ea - eb;
    return String(a.item_name || "").localeCompare(String(b.item_name || ""), "ja");
  });
}

/** 数量を持たない（1未満）行は「在庫なし」として淡く出す。 */
export function stockLabel(item) {
  const q = Number(item?.quantity);
  if (!Number.isFinite(q)) return "";
  return q <= 0 ? "在庫なし" : `×${q}`;
}

export async function loadEquipment(root) {
  const persona = await ensurePersona();
  if (!persona) return render(root, emptyCard("ペルソナがまだ居ない。"));

  const body = el("div", {});
  const paint = async () => {
    body.replaceChildren(el("div", { class: "sk" }));
    const [itemsRes, v2Res] = await Promise.all([
      get(`/api/items/${encodeURIComponent(persona)}`),
      get(`/api/v2/equipment/${encodeURIComponent(persona)}`),
    ]);
    if (!itemsRes.ok) {
      return body.replaceChildren(el("p", { class: "err" }, `所持品の取得に失敗した: ${itemsRes.error}`));
    }
    const items = itemsRes.data.items || [];
    const equipment = v2Res.ok ? v2Res.data.equipment || {} : {};

    const addForm = el("div", {}, ADD_FIELDS.map(addField));
    const addBtn = el("button", { class: "btn small", type: "button" }, "追加");
    addBtn.addEventListener("click", async () => {
      const payload = {};
      for (const inp of addForm.querySelectorAll("[data-add]")) {
        const v = inp.value.trim();
        if (v !== "") payload[inp.dataset.add] = inp.dataset.add === "quantity" ? Number(v) : v;
      }
      if (!payload.item_name) return;
      addBtn.disabled = true;
      const res = await post(`/api/items/${encodeURIComponent(persona)}`, payload);
      addBtn.disabled = false;
      if (!res.ok) {
        flash(`追加に失敗した: ${res.error}`);
        return;
      }
      for (const inp of addForm.querySelectorAll("[data-add]")) inp.value = "";
      await paint();
    });

    body.replaceChildren(
      el("h2", {}, `装備 — ${mainName(persona)}`),
      el("section", { class: "card" }, el("h3", {}, "追加"), addForm, el("div", { class: "actions" }, addBtn)),
      el("section", { class: "card" }, el("h3", {}, "装備中"), slotList(equipment, paint)),
      el(
        "section",
        { class: "card" },
        el("h3", {}, `所持品 ${items.length} 件`),
        items.length
          ? itemTable(sortItems(items, equipment), equipment, paint)
          : el("p", { class: "muted" }, "まだ何も持っていない。"),
      ),
    );
  };

  const flashBox = el("p", { class: "err" });
  const flash = (text) => {
    flashBox.textContent = text;
  };

  render(root, flashBox, body);
  await paint();
}

function slotList(equipment, repaint) {
  // SLOTS の順で並べ、表に無い名前（旧データ・別環境）は後ろに回す——行ごと落とさない。
  const slots = [
    ...SLOTS.filter((s) => equipment?.[s]),
    ...Object.keys(equipment || {}).filter((s) => !SLOTS.includes(s) && equipment[s]),
  ];
  const rows = slots.map((slot) =>
    el(
      "div",
      { class: "frow" },
      el("label", {}, slotLabel(slot)),
      el(
        "div",
        { class: "ctl" },
        el("span", {}, equipment[slot]),
        el(
          "button",
          {
            class: "btn ghost small",
            type: "button",
            onclick: async () => {
              const r = await post(`/api/items/${encodeURIComponent(await ensurePersona())}/unequip`, { slots: [slot] });
              if (r.ok) await repaint();
            },
          },
          "外す",
        ),
      ),
    ),
  );
  return rows.length ? el("div", {}, rows) : el("p", { class: "muted" }, "何も装備していない。");
}

const ADD_FIELDS = [
  ["item_name", "名前", { placeholder: "名前" }],
  ["category", "分類（任意）", { placeholder: "分類（任意）" }],
  ["description", "説明", { placeholder: "説明" }],
  ["visual_desc", "見た目", { placeholder: "見た目" }],
  ["quantity", "数量", { type: "number", value: "1", min: "1" }],
];

function addField([name, label, attrs]) {
  return el(
    "div",
    { class: "frow" },
    el("label", {}, label),
    el("div", { class: "ctl" }, el("input", { ...attrs, "data-add": name })),
  );
}

/** 所持品の表。見出しセルは muted（モックの表と同じ扱い）。 */
function itemTable(items, equipment, repaint) {
  const th = (label) => el("th", { class: "muted" }, label);
  return el(
    "table",
    {},
    el("thead", {}, el("tr", {}, th("名前"), th("分類"), th("在庫"), th("説明"), th("操作"))),
    el("tbody", {}, items.map((it) => itemRow(it, equipment, repaint))),
  );
}

function itemRow(item, equipment, repaint) {
  const name = item.item_name;
  const slot = slotOf(equipment, name);
  const personaOf = async () => encodeURIComponent(await ensurePersona());

  const editBtn = el("button", { class: "btn ghost small", type: "button" }, "編集");
  editBtn.addEventListener("click", async () => {
    const next = window.prompt(`「${name}」の新しい名前（空にすると取り消し）`, name);
    if (!next || next === name) return;
    const r = await put(`/api/items/${await personaOf()}/${encodeURIComponent(name)}`, { item_name: next });
    if (r.ok) await repaint();
  });

  const delBtn = el("button", { class: "btn ghost small", type: "button" }, "削除");
  delBtn.addEventListener("click", async () => {
    if (!window.confirm(`「${name}」を捨てる？`)) return;
    const r = await del(`/api/items/${await personaOf()}/${encodeURIComponent(name)}`);
    if (r.ok) await repaint();
  });

  // 装備/解除。slot は既知のものだけ送る（サーバーの検証に先回りしない）。
  const equipBtn = slot
    ? null
    : el("button", { class: "btn small", type: "button" }, "装備");
  if (equipBtn) {
    equipBtn.addEventListener("click", async () => {
      const slotName = window.prompt(`どのスロットに装備する？（${SLOTS.join(" / ")}）`, "accessory");
      if (!slotName || !SLOTS.includes(slotName)) return;
      const r = await post(`/api/items/${await personaOf()}/equip`, { [slotName]: name });
      if (!r.ok) {
        window.alert(`装備できなかった: ${r.error}`);
        return;
      }
      await repaint();
    });
  }

  return el(
    "tr",
    { "data-item": name },
    el(
      "td",
      {},
      el("strong", {}, name),
      slot ? el("span", { class: "badge g" }, slotLabel(slot)) : null,
    ),
    el("td", {}, item.category ? el("span", { class: "badge" }, item.category) : ""),
    el("td", { class: "muted" }, stockLabel(item)),
    el("td", { class: "muted" }, item.description || ""),
    el("td", {}, el("div", { class: "actions" }, equipBtn, editBtn, delBtn)),
  );
}
