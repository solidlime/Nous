import { useEffect, useState } from "preact/hooks";
import type { ComponentChildren } from "preact";
import { fetchHealth, get } from "../api/client";
import type { PersonaListResponse } from "../api/types";
import { Icon } from "../lib/icons";
import { displayName, faceSrc, mainName } from "../lib/persona-meta";
import {
  dismissToast,
  ensurePersona,
  setState,
  setTab,
  store,
  switchPersona,
  tabFromHash,
  useStore,
  type TabId,
} from "../state/store";
import { ConfirmModal } from "./Modal";

export interface ShellProps {
  children?: ComponentChildren;
  inspector?: ComponentChildren;
}

const NAV: Array<{ id: TabId; label: string; icon: string; code: string }> = [
  { id: "overview", label: "観測", icon: "overview", code: "01" },
  { id: "memory", label: "記憶", icon: "memory", code: "02" },
  { id: "equipment", label: "装備", icon: "equipment", code: "03" },
  { id: "wiki", label: "Wiki", icon: "wiki", code: "04" },
  { id: "config", label: "設定", icon: "config", code: "05" },
];

function navigate(tab: TabId) {
  setTab(tab);
  if (typeof location !== "undefined") {
    const next = `#${tab}`;
    if (location.hash !== next) {
      try {
        history.replaceState(null, "", next);
      } catch {
        location.hash = next;
      }
    }
  }
}

function ToastItem({ t }: { t: { id: number; text: string; kind?: string } }) {
  useEffect(() => {
    const timer = window.setTimeout(() => dismissToast(t.id), 4200);
    return () => window.clearTimeout(timer);
  }, [t.id]);
  return (
    <div class={`toast ${t.kind || "info"}`} role="status">
      <span class="wrap" style="flex:1">{t.text}</span>
      <button type="button" aria-label="通知を閉じる" onClick={() => dismissToast(t.id)}>
        <Icon name="close" size={13} />
      </button>
    </div>
  );
}

export function Shell({ children, inspector }: ShellProps) {
  const s = useStore();
  const [pendingPersona, setPendingPersona] = useState<string | null>(null);

  // 初期ロード: ペルソナ一覧・ハッシュ同期・ヘルシーポール
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const res = await get<PersonaListResponse>("/api/personas");
      if (cancelled || !res.ok) return;
      const data = res.data || { personas: [] };
      store.personas = data.personas || [];
      store.personaNames = data.names || {};
      store.personaRoles = data.roles || {};
      store.personaModels = data.models || {};
      store.personaFaces = data.faces || {};
      if (!store.persona || (store.personas.length && !store.personas.map((p) => (typeof p === "string" ? p : p?.id)).includes(store.persona))) {
        const first = store.personas[0];
        const id = typeof first === "string" ? first : first?.id;
        if (id) switchPersona(id);
      }
      await ensurePersona();
    })();

    const onHash = () => setTab(tabFromHash(location.hash));
    window.addEventListener("hashchange", onHash);
    return () => {
      cancelled = true;
      window.removeEventListener("hashchange", onHash);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let controller: AbortController | null = null;
    const poll = async () => {
      controller = new AbortController();
      const h = await fetchHealth(controller.signal);
      if (!cancelled) setState({ health: h });
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 30000);
    return () => {
      cancelled = true;
      controller?.abort();
      window.clearInterval(timer);
    };
  }, []);

  const ids = s.personas.map((p) => (typeof p === "string" ? p : p?.id)).filter(Boolean) as string[];
  const health = s.health;
  const healthClass = !health ? "offline" : health.status && /ok|healthy|up/i.test(String(health.status)) ? "ok" : "degraded";
  const healthLabel = healthClass === "ok" ? "Qdrant OK" : healthClass === "degraded" ? "Degraded" : "Offline";
  const current = s.persona || "";

  const onSelectPersona = (next: string) => {
    if (!next || next === s.persona) return;
    if (s.configDirty) {
      setPendingPersona(next);
      return;
    }
    switchPersona(next);
  };

  const confirmSwitch = () => {
    const next = pendingPersona;
    setPendingPersona(null);
    if (!next) return;
    setState({ configDirty: false });
    switchPersona(next);
  };

  return (
    <div class="shell">
      <header class="topbar">
        <div class="brand">
          <span class="brand-mark">NOUS</span>
          <span class="brand-ver">v5</span>
        </div>
        <div class="persona-switch">
          {current ? <img src={faceSrc(current)} alt="" width="24" height="24" /> : null}
          <select
            aria-label="ペルソナを切り替える"
            value={current}
            onChange={(e) => onSelectPersona((e.currentTarget as HTMLSelectElement).value)}
          >
            {!ids.length ? <option value="">ペルソナなし</option> : null}
            {ids.map((id) => {
              const role = s.personaRoles?.[id] || "";
              return (
                <option key={id} value={id}>
                  {displayName(id, role)}
                </option>
              );
            })}
          </select>
        </div>
        <button
          class="cmdk-trigger"
          type="button"
          aria-label="コマンドパレットを開く"
          aria-keyshortcuts="Meta+K Control+K"
          onClick={() => setState({ cmdkOpen: true })}
        >
          <Icon name="search" size={14} />
          <span class="cmd-k-hint">検索・移動…</span>
          <kbd>⌘K</kbd>
        </button>
        <span class="spacer" />
        <span class={`health-pill ${healthClass}`} title="観測ステーションの接続状態">
          <span class="health-dot" />
          {healthLabel}
        </span>
        <button
          class="btn ghost small icon-only inspector-toggle"
          type="button"
          aria-label="記憶インスペクタを切り替える"
          aria-pressed={s.inspectorOpen}
          onClick={() => setState({ inspectorOpen: !s.inspectorOpen, inspectorMemory: s.inspectorOpen ? null : s.inspectorMemory })}
        >
          <Icon name="panelRight" size={15} />
        </button>
      </header>

      <aside class="sidebar" aria-label="サイドバー">
        <div class="side-nav" role="tablist" aria-label="メインビュー">
          {NAV.map((n) => (
            <button
              key={n.id}
              class="nav-item"
              type="button"
              role="tab"
              aria-selected={s.tab === n.id}
              title={n.label}
              onClick={() => navigate(n.id)}
            >
              <Icon name={n.icon} size={16} />
              <span class="nav-label">{n.label}</span>
              <span class="nav-code">{n.code}</span>
            </button>
          ))}
        </div>

        {current ? (
          <div class="side-persona" title={displayName(current, s.personaRoles?.[current])}>
            <img src={faceSrc(current)} alt="" width="28" height="28" />
            <div class="meta">
              <b>{mainName(current)}</b>
              <span>{s.personaRoles?.[current] || "観測対象"}</span>
            </div>
          </div>
        ) : null}
      </aside>

      <main class="main" id="main-workspace">
        {children}
      </main>

      {inspector}

      <footer class="footer">
        <span class="mono">NOUS v5 · ASTRAL OBSERVATORY</span>
        <span class="spacer" />
        <a href="https://github.com/solidlime/Nous" target="_blank" rel="noopener noreferrer">
          ソースコード (AGPL-3.0)
        </a>
      </footer>

      <nav class="mobile-nav" role="tablist" aria-label="モバイルナビゲーション">
        {NAV.map((n) => (
          <button
            key={n.id}
            type="button"
            role="tab"
            aria-selected={s.tab === n.id}
            onClick={() => navigate(n.id)}
          >
            <Icon name={n.icon} size={18} />
            <span>{n.label}</span>
          </button>
        ))}
      </nav>

      <div class="toast-host" aria-live="polite" aria-atomic="false">
        {s.toasts.map((t) => (
          <ToastItem key={t.id} t={t} />
        ))}
      </div>

      <ConfirmModal
        open={Boolean(pendingPersona)}
        title="未保存の設定を破棄する"
        message={
          <p class="muted">
            設定に未保存の変更がある。ペルソナを <b>{pendingPersona ? mainName(pendingPersona) : ""}</b> に切り替えると、その変更は破棄される。
          </p>
        }
        confirmLabel="破棄して切り替え"
        danger
        onCancel={() => setPendingPersona(null)}
        onConfirm={confirmSwitch}
      />
    </div>
  );
}

export default Shell;
