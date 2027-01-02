import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { get } from "../api/client";
import type { MemoryItem, SearchResponse } from "../api/types";
import { Icon } from "../lib/icons";
import { displayName, mainName } from "../lib/persona-meta";
import { setState, setTab, store, switchPersona, useStore, type TabId } from "../state/store";

interface Entry {
  id: string;
  kind: "view" | "persona" | "action" | "memory";
  label: string;
  hint?: string;
  icon: string;
  run: () => void;
}

const VIEWS: Array<{ id: TabId; label: string; icon: string }> = [
  { id: "overview", label: "観測", icon: "overview" },
  { id: "memory", label: "記憶", icon: "memory" },
  { id: "equipment", label: "装備", icon: "equipment" },
  { id: "wiki", label: "Wiki", icon: "wiki" },
  { id: "config", label: "設定", icon: "config" },
];

function goto(tab: TabId) {
  setTab(tab);
  try {
    history.replaceState(null, "", `#${tab}`);
  } catch {
    /* noop */
  }
}

function extractResults(data: SearchResponse | null | undefined): Array<{ memory: MemoryItem; score?: number; source?: string }> {
  const raw = Array.isArray(data?.results) ? data!.results : [];
  const out: Array<{ memory: MemoryItem; score?: number; source?: string }> = [];
  for (const item of raw as unknown[]) {
    if (!item || typeof item !== "object") continue;
    const obj = item as Record<string, unknown>;
    const mem = (obj.memory && typeof obj.memory === "object" ? obj.memory : obj) as MemoryItem;
    if (!mem || (!mem.content && !mem.key)) continue;
    out.push({
      memory: mem,
      score: typeof obj.score === "number" ? obj.score : undefined,
      source: typeof obj.source === "string" ? obj.source : undefined,
    });
  }
  return out;
}

export function CommandPalette() {
  const s = useStore();
  const open = s.cmdkOpen;
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [hits, setHits] = useState<Array<{ memory: MemoryItem; score?: number; source?: string }>>([]);
  const [searching, setSearching] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  // ホットキーはここで一元管理（Shell 側では登録しない）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setState({ cmdkOpen: !store.cmdkOpen });
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActive(0);
    setHits([]);
    const t = window.setTimeout(() => inputRef.current?.focus(), 0);
    const onEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setState({ cmdkOpen: false });
      }
    };
    document.addEventListener("keydown", onEsc);
    return () => {
      window.clearTimeout(t);
      document.removeEventListener("keydown", onEsc);
    };
  }, [open]);

  const persona = s.persona || "";
  useEffect(() => {
    if (!open) return;
    const q = query.trim();
    if (!q || !persona) {
      setHits([]);
      setSearching(false);
      return;
    }
    const controller = new AbortController();
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(async () => {
      const res = await get<SearchResponse>(
        `/api/search/${encodeURIComponent(persona)}?q=${encodeURIComponent(q)}&limit=8`,
        controller.signal,
      );
      if (cancelled) return;
      setSearching(false);
      if (!res.ok) {
        setHits([]);
        return;
      }
      setHits(extractResults(res.data));
    }, 200);
    return () => {
      cancelled = true;
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [open, query, persona]);

  const close = () => setState({ cmdkOpen: false });

  const entries = useMemo<Entry[]>(() => {
    const needle = query.trim().toLowerCase();
    const match = (text: string) => !needle || text.toLowerCase().includes(needle);
    const out: Entry[] = [];
    for (const v of VIEWS) {
      if (match(v.label) || match(v.id)) {
        out.push({
          id: `view-${v.id}`,
          kind: "view",
          label: v.label,
          hint: `#${v.id}`,
          icon: v.icon,
          run: () => {
            goto(v.id);
            close();
          },
        });
      }
    }
    const ids = store.personas.map((p) => (typeof p === "string" ? p : p?.id)).filter(Boolean) as string[];
    for (const id of ids) {
      const nm = mainName(id);
      const role = store.personaRoles?.[id] || "";
      const label = displayName(id, role);
      if (match(label) || match(id)) {
        out.push({
          id: `persona-${id}`,
          kind: "persona",
          label: nm,
          hint: role || id,
          icon: "user",
          run: () => {
            if (!store.configDirty) switchPersona(id);
            close();
          },
        });
      }
    }
    const actionLabel = "新しい記憶を記録";
    if (match(actionLabel) || match("new memory")) {
      out.push({
        id: "action-new-memory",
        kind: "action",
        label: actionLabel,
        hint: "記録",
        icon: "plus",
        run: () => {
          goto("memory");
          setState({ inspectorOpen: true, inspectorMemory: null });
          close();
        },
      });
    }
    return out;
  }, [query, s.personas, s.personaRoles]);

  const memoryEntries = useMemo<Entry[]>(
    () =>
      hits.map((h, i) => ({
        id: `memory-${h.memory.key || i}`,
        kind: "memory" as const,
        label: String(h.memory.content || h.memory.summary || h.memory.key || "").slice(0, 100),
        hint: h.score !== undefined ? `${h.score.toFixed(2)}${h.source ? ` · ${h.source}` : ""}` : h.source,
        icon: "memory",
        run: () => {
          setState({ inspectorOpen: true, inspectorMemory: h.memory, cmdkOpen: false });
        },
      })),
    [hits],
  );

  const flat = [...entries, ...memoryEntries];
  const total = flat.length;

  useEffect(() => {
    if (active >= total) setActive(total ? total - 1 : 0);
  }, [total, active]);

  if (!open) return null;

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (total) setActive((a) => (a + 1) % total);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (total) setActive((a) => (a - 1 + total) % total);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const hit = flat[active] || flat[0];
      if (hit) hit.run();
    } else if (e.key === "Escape") {
      e.preventDefault();
      close();
    }
  };

  const groupLabel: Record<Entry["kind"], string> = {
    view: "ビュー",
    persona: "ペルソナ",
    action: "アクション",
    memory: persona ? `記憶検索 — ${mainName(persona)}` : "記憶検索",
  };

  let idx = -1;
  const sections: Array<{ kind: Entry["kind"]; items: Entry[] }> = [];
  for (const kind of ["view", "persona", "action", "memory"] as Entry["kind"][]) {
    const items = flat.filter((x) => x.kind === kind);
    if (items.length) sections.push({ kind, items });
  }

  return (
    <div
      class="palette-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div class="palette" role="dialog" aria-modal="true" aria-label="コマンドパレット" onKeyDown={onKeyDown}>
        <input
          ref={inputRef}
          class="palette-input"
          type="search"
          value={query}
          placeholder="ビュー・ペルソナ・記憶を検索…"
          aria-label="コマンドを検索"
          aria-controls="palette-list"
          autocomplete="off"
          onInput={(e) => {
            setQuery((e.currentTarget as HTMLInputElement).value);
            setActive(0);
          }}
        />
        <div class="palette-list" id="palette-list" role="listbox" aria-label="候補">
          {sections.map((sec) => (
            <div key={sec.kind}>
              <div class="palette-group">{groupLabel[sec.kind]}</div>
              {sec.items.map((item) => {
                idx += 1;
                const isActive = idx === active;
                return (
                  <button
                    key={item.id}
                    class={`palette-item${isActive ? " active" : ""}`}
                    type="button"
                    role="option"
                    aria-selected={isActive}
                    onMouseEnter={() => setActive(flat.indexOf(item))}
                    onClick={() => item.run()}
                  >
                    <Icon name={item.icon} size={14} />
                    <span class="wrap" style="min-width:0">{item.label}</span>
                    {item.hint ? <span class="hint">{item.hint}</span> : null}
                  </button>
                );
              })}
            </div>
          ))}
          {searching ? <div class="palette-group">検索中…</div> : null}
          {!total && !searching ? (
            <div class="empty-state" style="margin:8px">該当なし。</div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

export default CommandPalette;
