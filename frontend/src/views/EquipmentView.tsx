import { useEffect, useRef, useState } from "preact/hooks";
import { del, get, post, put } from "../api/client";
import type { EquipmentResponse, Item, ItemsResponse } from "../api/types";
import { Icon } from "../lib/icons";
import { SLOTS, slotLabel } from "../lib/persona-meta";
import { ensurePersona, pushToast, useStore } from "../state/store";
import { ConfirmModal, Modal } from "../components/Modal";

function itemName(it: Item): string {
  return String(it.item_name || it.name || "");
}

function slotOf(equipment: Record<string, string | null | undefined>, name: string): string {
  for (const [slot, val] of Object.entries(equipment)) {
    if (val === name) return slot;
  }
  return "";
}

function stockLabel(quantity: unknown): string {
  const q = Number(quantity);
  if (quantity === null || quantity === undefined || quantity === "" || !Number.isFinite(q)) return "";
  return q <= 0 ? "在庫なし" : `×${q}`;
}

export function EquipmentView() {
  const s = useStore();
  const persona = s.persona;
  const personaRef = useRef(persona);
  personaRef.current = persona;

  const [items, setItems] = useState<Item[]>([]);
  const [equipment, setEquipment] = useState<Record<string, string | null | undefined>>({});
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const [addName, setAddName] = useState("");
  const [addCategory, setAddCategory] = useState("");
  const [addDesc, setAddDesc] = useState("");
  const [addVisual, setAddVisual] = useState("");
  const [addQty, setAddQty] = useState("");

  const [equipTarget, setEquipTarget] = useState<Item | null>(null);
  const [equipSlot, setEquipSlot] = useState("accessory_1");
  const [editTarget, setEditTarget] = useState<Item | null>(null);
  const [editName, setEditName] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [editQty, setEditQty] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<Item | null>(null);

  const ctrlRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  const load = async () => {
    const p = personaRef.current;
    if (!p) return;
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    const [ir, er] = await Promise.all([
      get<ItemsResponse>(`/api/items/${encodeURIComponent(p)}`, ctrl.signal),
      get<EquipmentResponse>(`/api/v2/equipment/${encodeURIComponent(p)}`, ctrl.signal),
    ]);
    if (seq !== seqRef.current || ctrl.signal.aborted) return;
    if (!ir.ok) setErr(`アイテムの取得に失敗した: ${ir.error}`);
    if (!er.ok) setErr((prev) => (prev ? `${prev} / ` : "") + `装備の取得に失敗した: ${er.error}`);
    setItems(ir.ok && Array.isArray(ir.data?.items) ? ir.data.items : []);
    setEquipment(er.ok && er.data?.equipment ? er.data.equipment : {});
    setLoading(false);
  };

  useEffect(() => {
    if (!persona) {
      void ensurePersona();
      setLoading(false);
      return;
    }
    void load();
  }, [persona]);

  useEffect(
    () => () => {
      seqRef.current++;
      ctrlRef.current?.abort();
    },
    [],
  );

  const addItem = async () => {
    const p = personaRef.current;
    if (!p) return;
    const nm = addName.trim();
    if (!nm) {
      pushToast("アイテム名を入力して。", "err");
      return;
    }
    const body: Record<string, unknown> = { item_name: nm };
    if (addCategory.trim()) body.category = addCategory.trim();
    if (addDesc.trim()) body.description = addDesc.trim();
    if (addVisual.trim()) body.visual_desc = addVisual.trim();
    const q = addQty.trim();
    const qn = Number(q);
    if (q && Number.isFinite(qn)) body.quantity = qn;
    setBusy(true);
    const r = await post(`/api/items/${encodeURIComponent(p)}`, body);
    setBusy(false);
    if (!r.ok) {
      pushToast(`追加に失敗した: ${r.error}`, "err");
      return;
    }
    setAddName("");
    setAddCategory("");
    setAddDesc("");
    setAddVisual("");
    setAddQty("");
    pushToast(`${nm} を追加した`, "ok");
    await load();
  };

  const unequip = async (slot: string) => {
    const p = personaRef.current;
    if (!p) return;
    setBusy(true);
    const r = await post(`/api/items/${encodeURIComponent(p)}/unequip`, { slots: [slot] });
    setBusy(false);
    if (!r.ok) {
      pushToast(`外すのに失敗した: ${r.error}`, "err");
      return;
    }
    pushToast(`${slotLabel(slot)} を外した`, "ok");
    await load();
  };

  const openEquip = (it: Item) => {
    setEquipSlot("accessory_1");
    setEquipTarget(it);
  };

  const confirmEquip = async () => {
    const p = personaRef.current;
    if (!p || !equipTarget) return;
    setBusy(true);
    const r = await post(`/api/items/${encodeURIComponent(p)}/equip`, {
      [equipSlot]: itemName(equipTarget),
    });
    setBusy(false);
    if (!r.ok) {
      pushToast(`装備に失敗した: ${r.error}`, "err");
      return;
    }
    pushToast(`${itemName(equipTarget)} を ${slotLabel(equipSlot)} に装備した`, "ok");
    setEquipTarget(null);
    await load();
  };

  const openEdit = (it: Item) => {
    setEditName(itemName(it));
    setEditDesc(String(it.description || ""));
    setEditQty(
      it.quantity === null || it.quantity === undefined || !Number.isFinite(Number(it.quantity))
        ? ""
        : String(it.quantity),
    );
    setEditTarget(it);
  };

  const confirmEdit = async () => {
    const p = personaRef.current;
    if (!p || !editTarget) return;
    const original = itemName(editTarget);
    const next = editName.trim();
    if (!next) {
      pushToast("アイテム名を入力して。", "err");
      return;
    }
    const body: Record<string, unknown> = { item_name: next, description: editDesc };
    const q = editQty.trim();
    const qn = Number(q);
    if (q && Number.isFinite(qn)) body.quantity = qn;
    setBusy(true);
    const r = await put(
      `/api/items/${encodeURIComponent(p)}/${encodeURIComponent(original)}`,
      body,
    );
    setBusy(false);
    if (!r.ok) {
      pushToast(`更新に失敗した: ${r.error}`, "err");
      return;
    }
    pushToast(`${next} を更新した`, "ok");
    setEditTarget(null);
    await load();
  };

  const confirmDelete = async () => {
    const p = personaRef.current;
    if (!p || !deleteTarget) return;
    const nm = itemName(deleteTarget);
    setBusy(true);
    const r = await del(`/api/items/${encodeURIComponent(p)}/${encodeURIComponent(nm)}`);
    setBusy(false);
    setDeleteTarget(null);
    if (!r.ok) {
      pushToast(`削除に失敗した: ${r.error}`, "err");
      return;
    }
    pushToast(`${nm} を削除した`, "ok");
    await load();
  };

  const knownSlots = new Set<string>(SLOTS);
  const legacySlots = Object.keys(equipment).filter((k) => !knownSlots.has(k) && equipment[k]);
  const boardSlots: string[] = [...SLOTS, ...legacySlots];

  const sorted = [...items].sort((a, b) => {
    const ea = slotOf(equipment, itemName(a)) ? 0 : 1;
    const eb = slotOf(equipment, itemName(b)) ? 0 : 1;
    if (ea !== eb) return ea - eb;
    return itemName(a).localeCompare(itemName(b), "ja");
  });

  return (
    <section class="view">
      <div class="view-head">
        <h1>装備</h1>
        <p class="view-sub">8スロットのルックと持ち物</p>
      </div>

      {err ? <p class="err">{err}</p> : null}

      {!persona ? (
        <div class="empty-state">ペルソナを待っている…</div>
      ) : loading ? (
        <div class="stack">
          <div class="skeleton" style="height:140px" />
          <div class="skeleton" style="height:180px" />
        </div>
      ) : (
        <div class="stack gap-16">
          <div class="slots-board">
            {boardSlots.map((slot) => {
              const equipped = equipment[slot] || "";
              return (
                <div key={slot} class={`slot-card${equipped ? " filled" : ""}`}>
                  <div class="slot-name">{slotLabel(slot)}</div>
                  {equipped ? (
                    <div class="row wrap-row" style="gap:6px">
                      <span class="slot-item">{String(equipped)}</span>
                      <span class="spacer" />
                      <button
                        type="button"
                        class="btn ghost small"
                        disabled={busy}
                        onClick={() => void unequip(slot)}
                      >
                        外す
                      </button>
                    </div>
                  ) : (
                    <div class="slot-item muted">未装備</div>
                  )}
                </div>
              );
            })}
          </div>

          <div class="card">
            <h3 style="margin-top:0">アイテムを追加</h3>
            <div class="form-grid">
              <label class="field">
                <span>アイテム名</span>
                <input
                  type="text"
                  value={addName}
                  placeholder="例: 星空のマント"
                  onInput={(e) => setAddName((e.currentTarget as HTMLInputElement).value)}
                />
              </label>
              <label class="field">
                <span>カテゴリ</span>
                <input
                  type="text"
                  value={addCategory}
                  placeholder="例: 衣装"
                  onInput={(e) => setAddCategory((e.currentTarget as HTMLInputElement).value)}
                />
              </label>
              <label class="field">
                <span>数量</span>
                <input
                  type="number"
                  value={addQty}
                  placeholder="1"
                  onInput={(e) => setAddQty((e.currentTarget as HTMLInputElement).value)}
                />
              </label>
              <label class="field full">
                <span>説明</span>
                <input
                  type="text"
                  value={addDesc}
                  placeholder="何に使うか"
                  onInput={(e) => setAddDesc((e.currentTarget as HTMLInputElement).value)}
                />
              </label>
              <label class="field full">
                <span>見た目の説明</span>
                <input
                  type="text"
                  value={addVisual}
                  placeholder="どんな見た目か"
                  onInput={(e) => setAddVisual((e.currentTarget as HTMLInputElement).value)}
                />
              </label>
            </div>
            <div class="actions-row" style="margin-top:8px">
              <button
                type="button"
                class="btn primary"
                disabled={busy}
                onClick={() => void addItem()}
              >
                <Icon name="plus" size={14} />
                追加
              </button>
            </div>
          </div>

          <div class="card">
            <h3 style="margin-top:0">持ち物</h3>
            {!sorted.length ? (
              <div class="empty-state">まだアイテムが無い。</div>
            ) : (
              <div class="table-wrap">
                <table class="data">
                  <thead>
                    <tr>
                      <th>名前</th>
                      <th>カテゴリ</th>
                      <th>在庫</th>
                      <th>装備</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {sorted.map((it) => {
                      const nm = itemName(it);
                      const slot = slotOf(equipment, nm);
                      const stock = stockLabel(it.quantity);
                      return (
                        <tr key={nm}>
                          <td>
                            <b class="wrap">{nm || "（無名）"}</b>
                            {it.description ? (
                              <div class="muted" style="font-size:11px">
                                {String(it.description)}
                              </div>
                            ) : null}
                          </td>
                          <td>
                            {it.category ? (
                              <span class="badge">{String(it.category)}</span>
                            ) : (
                              <span class="muted">—</span>
                            )}
                          </td>
                          <td>
                            {stock ? (
                              <span
                                class={
                                  Number(it.quantity) <= 0 ? "badge warn" : "badge"
                                }
                              >
                                {stock}
                              </span>
                            ) : (
                              <span class="muted">—</span>
                            )}
                          </td>
                          <td>
                            {slot ? (
                              <span class="badge astral">{slotLabel(slot)}</span>
                            ) : (
                              <span class="muted">—</span>
                            )}
                          </td>
                          <td>
                            <div class="actions-row">
                              {!slot ? (
                                <button
                                  type="button"
                                  class="btn ghost small"
                                  disabled={busy}
                                  onClick={() => openEquip(it)}
                                >
                                  装備
                                </button>
                              ) : null}
                              <button
                                type="button"
                                class="btn ghost small"
                                disabled={busy}
                                onClick={() => openEdit(it)}
                              >
                                <Icon name="edit" size={12} />
                                編集
                              </button>
                              <button
                                type="button"
                                class="btn danger small"
                                disabled={busy}
                                onClick={() => setDeleteTarget(it)}
                              >
                                <Icon name="trash" size={12} />
                                削除
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      <Modal
        open={Boolean(equipTarget)}
        title="装備スロットを選ぶ"
        onClose={() => setEquipTarget(null)}
        footer={
          <div class="actions-row">
            <button type="button" class="btn ghost" onClick={() => setEquipTarget(null)}>
              キャンセル
            </button>
            <button
              type="button"
              class="btn primary"
              disabled={busy}
              onClick={() => void confirmEquip()}
            >
              装備する
            </button>
          </div>
        }
      >
        <div class="stack gap-8">
          <p class="muted" style="margin:0">
            <b>{equipTarget ? itemName(equipTarget) : ""}</b> をどこに装備する？
          </p>
          <label class="field">
            <span>スロット</span>
            <select
              value={equipSlot}
              onChange={(e) => setEquipSlot((e.currentTarget as HTMLSelectElement).value)}
            >
              {SLOTS.map((slot) => (
                <option key={slot} value={slot}>
                  {slotLabel(slot)}
                </option>
              ))}
            </select>
          </label>
        </div>
      </Modal>

      <Modal
        open={Boolean(editTarget)}
        title="アイテムを編集"
        onClose={() => setEditTarget(null)}
        footer={
          <div class="actions-row">
            <button type="button" class="btn ghost" onClick={() => setEditTarget(null)}>
              キャンセル
            </button>
            <button
              type="button"
              class="btn primary"
              disabled={busy}
              onClick={() => void confirmEdit()}
            >
              保存
            </button>
          </div>
        }
      >
        <div class="stack gap-8">
          <label class="field">
            <span>アイテム名</span>
            <input
              type="text"
              value={editName}
              onInput={(e) => setEditName((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
          <label class="field">
            <span>説明</span>
            <input
              type="text"
              value={editDesc}
              onInput={(e) => setEditDesc((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
          <label class="field">
            <span>数量</span>
            <input
              type="number"
              value={editQty}
              onInput={(e) => setEditQty((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
        </div>
      </Modal>

      <ConfirmModal
        open={Boolean(deleteTarget)}
        title="アイテムを削除する"
        message={
          <p class="muted">
            <b>{deleteTarget ? itemName(deleteTarget) : ""}</b> を完全に削除する？元に戻せない。
          </p>
        }
        confirmLabel="削除する"
        danger
        busy={busy}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => void confirmDelete()}
      />
    </section>
  );
}

export default EquipmentView;
