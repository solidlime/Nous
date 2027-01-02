import { useEffect, useState } from "preact/hooks";
import { del, post, put } from "../api/client";
import type { MemoryItem } from "../api/types";
import { Icon } from "../lib/icons";
import { pushToast, setState, triggerRefresh, useStore } from "../state/store";
import { ConfirmModal } from "./Modal";

export interface MemoryInspectorProps {
  onChanged?: () => void;
}

function asMemory(v: unknown): MemoryItem | null {
  if (!v || typeof v !== "object") return null;
  const m = v as MemoryItem;
  return m.key || m.content ? m : null;
}

export function MemoryInspector({ onChanged }: MemoryInspectorProps) {
  const s = useStore();
  const open = s.inspectorOpen;
  const sel = asMemory(s.inspectorMemory);
  const editing = Boolean(sel?.key);
  const persona = s.persona || "";
  const [content, setContent] = useState("");
  const [importance, setImportance] = useState("0.5");
  const [tags, setTags] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmDel, setConfirmDel] = useState(false);
  const [error, setError] = useState("");
  const selKey = editing ? String(sel?.key || "") : "";

  useEffect(() => {
    if (!open) return;
    setError("");
    if (sel && editing) {
      setContent(String(sel.content ?? sel.summary ?? ""));
      setImportance(String(typeof sel.importance === "number" ? sel.importance : 0.5));
      setTags(Array.isArray(sel.tags) ? sel.tags.join(", ") : "");
    } else {
      setContent("");
      setImportance("0.5");
      setTags("");
    }
  }, [open, selKey]);

  const close = () => setState({ inspectorOpen: false, inspectorMemory: null });

  const save = async () => {
    if (!persona) {
      setError("ペルソナが選択されていない。");
      return;
    }
    const text = content.trim();
    if (!text) {
      setError("内容を入力して。");
      return;
    }
    setBusy(true);
    setError("");
    const impRaw = Number(importance);
    const imp = Number.isFinite(impRaw) ? Math.max(0, Math.min(1, impRaw)) : 0.5;
    const tagList = tags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    if (editing && sel?.key) {
      const r = await put<MemoryItem>(`/api/memories/${encodeURIComponent(persona)}/${encodeURIComponent(String(sel.key))}`, {
        content: text,
        importance: imp,
        tags: tagList,
      });
      setBusy(false);
      if (!r.ok) {
        setError(`保存に失敗した: ${r.error}`);
        return;
      }
      pushToast("記憶を更新した", "ok");
      const next = { ...sel, ...(r.data as MemoryItem | null), content: text, importance: imp, tags: tagList };
      setState({ inspectorMemory: next });
      triggerRefresh();
      onChanged?.();
    } else {
      const r = await post<MemoryItem>(`/api/memories/${encodeURIComponent(persona)}`, {
        content: text,
        importance: imp,
        tags: tagList,
      });
      setBusy(false);
      if (!r.ok) {
        setError(`保存に失敗した: ${r.error}`);
        return;
      }
      pushToast("記憶を記録した", "ok");
      setState({ inspectorOpen: false, inspectorMemory: r.data && r.data.key ? r.data : null });
      triggerRefresh();
      onChanged?.();
    }
  };

  const remove = async () => {
    if (!persona || !sel?.key) return;
    setBusy(true);
    const r = await del(`/api/memories/${encodeURIComponent(persona)}/${encodeURIComponent(String(sel.key))}`);
    setBusy(false);
    setConfirmDel(false);
    if (!r.ok) {
      setError(`削除に失敗した: ${r.error}`);
      return;
    }
    pushToast("記憶を削除した", "ok");
    setState({ inspectorOpen: false, inspectorMemory: null });
    triggerRefresh();
    onChanged?.();
  };

  if (!open) return null;

  return (
    <aside class="inspector open" aria-label="記憶インスペクタ">
      <div class="inspector-head">
        <span class="inspector-title">{editing ? "記憶の観測" : "記憶の記録"}</span>
        <span class="spacer" />
        <button class="btn ghost small icon-only" type="button" aria-label="インスペクタを閉じる" onClick={close}>
          <Icon name="close" size={14} />
        </button>
      </div>

      {editing && sel ? (
        <div class="stack gap-4">
          <div>
            <div class="muted" style="font-size:10px">KEY</div>
            <div class="mono wrap" style="font-size:11px">{String(sel.key)}</div>
          </div>
          <div class="row wrap-row gap-4">
            {sel.emotion && sel.emotion !== "neutral" ? <span class="badge astral">{String(sel.emotion)}</span> : null}
            {typeof sel.importance === "number" ? (
              <span class="badge cyan num">重要度 {sel.importance.toFixed(2)}</span>
            ) : null}
            {Array.isArray(sel.tags)
              ? sel.tags.map((t) => (
                  <span class="badge" key={String(t)}>
                    #{String(t)}
                  </span>
                ))
              : null}
          </div>
          {typeof sel.importance === "number" ? (
            <div class="meter" title="重要度">
              <span class="muted">重要度</span>
              <span class="meter-track">
                <span class="meter-fill" style={`width:${Math.max(0, Math.min(1, sel.importance)) * 100}%`} />
              </span>
              <span class="meter-value">{sel.importance.toFixed(2)}</span>
            </div>
          ) : null}
          <div class="mono muted" style="font-size:10px">
            {sel.created_at ? `作成 ${String(sel.created_at).slice(0, 16)}` : ""}
            {sel.updated_at ? ` · 更新 ${String(sel.updated_at).slice(0, 16)}` : ""}
          </div>
        </div>
      ) : null}

      <div class="field">
        <span>内容</span>
        <textarea
          rows={7}
          value={content}
          aria-label="記憶の内容"
          placeholder="記録する内容…"
          onInput={(e) => setContent((e.currentTarget as HTMLTextAreaElement).value)}
        />
      </div>
      <div class="form-grid">
        <label class="field">
          <span>重要度 (0–1)</span>
          <input
            type="number"
            min="0"
            max="1"
            step="0.05"
            value={importance}
            onInput={(e) => setImportance((e.currentTarget as HTMLInputElement).value)}
          />
        </label>
        <label class="field">
          <span>タグ（カンマ区切り）</span>
          <input
            type="text"
            value={tags}
            placeholder="idea, herta"
            onInput={(e) => setTags((e.currentTarget as HTMLInputElement).value)}
          />
        </label>
      </div>

      {error ? <p class="err">{error}</p> : null}

      <div class="row wrap-row">
        <button class="btn primary" type="button" disabled={busy} onClick={save}>
          <Icon name="check" size={14} />
          {editing ? "保存" : "記録する"}
        </button>
        {editing ? (
          <button class="btn danger" type="button" disabled={busy} onClick={() => setConfirmDel(true)}>
            <Icon name="trash" size={14} />
            削除
          </button>
        ) : null}
        <span class="spacer" />
        <button class="btn ghost" type="button" onClick={close}>
          閉じる
        </button>
      </div>

      <ConfirmModal
        open={confirmDel}
        title="記憶を削除する"
        message={<p class="muted">この記憶は元に戻せない。削除する？</p>}
        confirmLabel="削除する"
        danger
        busy={busy}
        onCancel={() => setConfirmDel(false)}
        onConfirm={remove}
      />
    </aside>
  );
}

export default MemoryInspector;
