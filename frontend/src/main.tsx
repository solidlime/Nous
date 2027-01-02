/** Nous WebUI v5 — Astral Observatory エントリポイント。 */
import { render } from "preact";
import { useEffect } from "preact/hooks";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/components.css";
import { CommandPalette } from "./components/CommandPalette";
import { MemoryInspector } from "./components/MemoryInspector";
import { Shell } from "./components/Shell";
import { setState, setTab, tabFromHash, triggerRefresh, useStore } from "./state/store";
import { ConfigView } from "./views/ConfigView";
import { EquipmentView } from "./views/EquipmentView";
import { MemoryView } from "./views/MemoryView";
import { OverviewView } from "./views/OverviewView";
import { WikiView } from "./views/WikiView";

function App() {
  const s = useStore();

  useEffect(() => {
    const onHash = () => setTab(tabFromHash(location.hash));
    const onRefresh = () => triggerRefresh();
    window.addEventListener("hashchange", onHash);
    window.addEventListener("nous:refresh", onRefresh);
    return () => {
      window.removeEventListener("hashchange", onHash);
      window.removeEventListener("nous:refresh", onRefresh);
    };
  }, []);

  const view =
    s.tab === "memory" ? (
      <MemoryView />
    ) : s.tab === "equipment" ? (
      <EquipmentView />
    ) : s.tab === "wiki" ? (
      <WikiView />
    ) : s.tab === "config" ? (
      <ConfigView />
    ) : (
      <OverviewView />
    );

  return (
    <>
      <Shell inspector={<MemoryInspector onChanged={() => triggerRefresh()} />}>
        {view}
      </Shell>
      <CommandPalette />
    </>
  );
}

function mount() {
  const host = document.getElementById("app");
  if (!host) return;
  const initialPersona = host.dataset.persona || null;
  if (initialPersona) setState({ persona: initialPersona });
  render(<App />, host);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", mount);
} else {
  mount();
}
