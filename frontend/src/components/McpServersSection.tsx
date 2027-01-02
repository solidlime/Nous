import { useEffect, useRef, useState } from "preact/hooks";
import { del, get, post, put } from "../api/client";
import type { McpServer, McpServersResponse, PersonaListResponse } from "../api/types";
import { Icon } from "../lib/icons";
import { mainName } from "../lib/persona-meta";
import { pushToast, setState, store } from "../state/store";
import { ConfirmModal } from "./Modal";

function parseJsonObj(text: string, label: string): Record<string, string> {
  const t = text.trim();
  if (!t) return {};
  try {
    const v = JSON.parse(t);
    if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("not object");
    return v as Record<string, string>;
  } catch {
    throw new Error(`${label} はJSONオブジェクトで書いてちょうだい。`);
  }
}

function parseArgs(text: string): string[] {
  const t = text.trim();
  if (!t) return [];
  if (t.startsWith("[")) {
    const v = JSON.parse(t);
    if (!Array.isArray(v)) throw new Error("args はJSON配列か空白区切りで書いてちょうだい。");
    return v.map(String);
  }
  return t.split(/\s+/).filter(Boolean);
}

export function McpServersSection() {
  const [personas, setPersonas] = useState<string[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  const [servers, setServers] = useState<McpServer[]>([]);
  const [assignments, setAssignments] = useState<Record<string, string[]>>({});
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<McpServer | null>(null);

  const [name, setName] = useState("");
  const [transport, setTransport] = useState("http");
  const [url, setUrl] = useState("");
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  const [headers, setHeaders] = useState("");

  const [picked, setPicked] = useState("");
  const pickedRef = useRef("");
  pickedRef.current = picked;
  const [pickedIds, setPickedIds] = useState<string[]>([]);

  const ctrlRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const personasRef = useRef<string[]>([]);
  personasRef.current = personas;

  const nameOf = (p: string) => names[p] || store.personaNames?.[p] || mainName(p);

  const applyAssignments = (map: Record<string, string[]>, list: string[]) => {
    const preferred = pickedRef.current;
    const current = store.persona || "";
    const next = list.includes(preferred) ? preferred : list.includes(current) ? current : list[0] || "";
    pickedRef.current = next;
    setPicked(next);
    setPickedIds(Array.isArray(map[next]) ? [...map[next]] : []);
  };

  const loadServers = async (signal?: AbortSignal) => {
    const seq = ++seqRef.current;
    const r = await get<McpServersResponse>("/api/mcp/servers", signal);
    if (seq !== seqRef.current || signal?.aborted) return;
    if (!r.ok) {
      setErr(`MCP サーバーの取得に失敗した: ${r.error}`);
      return;
    }
    const list = Array.isArray(r.data?.servers) ? r.data.servers : [];
    const map =
      r.data?.assignments && typeof r.data.assignments === "object" ? r.data.assignments : {};
    setServers(list);
    setAssignments(map);
    applyAssignments(map, personasRef.current);
  };

  const reload = async () => {
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    setErr("");
    setLoading(true);
    await loadServers(ctrl.signal);
    if (!ctrl.signal.aborted) setLoading(false);
  };

  useEffect(() => {
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    let cancelled = false;
    void (async () => {
      setLoading(true);
      setErr("");
      let list = store.personas
        .map((p) => (typeof p === "string" ? p : p?.id))
        .filter((p): p is string => Boolean(p));
      if (!list.length) {
        const res = await get<PersonaListResponse>("/api/personas", ctrl.signal);
        if (cancelled) return;
        if (res.ok) {
          const data = res.data || { personas: [] };
          list = (data.personas || [])
            .map((p) => (typeof p === "string" ? p : p?.id))
            .filter((p): p is string => Boolean(p));
          const fetchedNames = data.names || {};
          setNames(fetchedNames);
          if (Object.keys(fetchedNames).length) setState({ personaNames: fetchedNames });
        }
      }
      if (cancelled) return;
      setPersonas(list);
      personasRef.current = list;
      await loadServers(ctrl.signal);
      if (!cancelled) setLoading(false);
    })();
    return () => {
      cancelled = true;
      seqRef.current++;
      ctrl.abort();
    };
  }, []);

  const serverId = (s: McpServer) => String(s.id || s.name || "");

  const toggle = async (s: McpServer) => {
    const id = serverId(s);
    if (!id) return;
    const next = s.enabled === false;
    setBusy(true);
    const r = await put(`/api/mcp/servers/${encodeURIComponent(id)}`, { enabled: next });
    setBusy(false);
    if (!r.ok) {
      pushToast(`変更に失敗した: ${r.error}`, "err");
      return;
    }
    setServers((prev) => prev.map((x) => (serverId(x) === id ? { ...x, enabled: next } : x)));
    pushToast(`${s.name || id} を${next ? "有効" : "無効"}にした`, "ok");
  };

  const remove = async () => {
    if (!pendingDelete) return;
    const id = serverId(pendingDelete);
    setBusy(true);
    const r = await del(`/api/mcp/servers/${encodeURIComponent(id)}?confirm=1`);
    setBusy(false);
    setPendingDelete(null);
    if (!r.ok) {
      pushToast(`削除に失敗した: ${r.error}`, "err");
      return;
    }
    pushToast(`${pendingDelete.name || id} を削除した`, "ok");
    setLoading(true);
    await loadServers(ctrlRef.current?.signal);
    setLoading(false);
  };

  const create = async () => {
    const nm = name.trim();
    if (!nm) {
      pushToast("名前を入力して。", "err");
      return;
    }
    let parsedArgs: string[];
    let parsedHeaders: Record<string, string>;
    try {
      parsedArgs = parseArgs(args);
      parsedHeaders = parseJsonObj(headers, "ヘッダー");
    } catch (e) {
      pushToast((e as Error).message || "入力が読めない", "err");
      return;
    }
    setBusy(true);
    const payload = {
      name: nm,
      transport,
      url: url.trim(),
      command: command.trim(),
      args: parsedArgs,
      headers: parsedHeaders,
      enabled: true,
    };
    const r = await post("/api/mcp/servers", payload);
    setBusy(false);
    if (!r.ok) {
      pushToast(`作成に失敗した: ${r.error}`, "err");
      return;
    }
    setName("");
    setUrl("");
    setCommand("");
    setArgs("");
    setHeaders("");
    pushToast(`${nm} を登録した`, "ok");
    await loadServers(ctrlRef.current?.signal);
  };

  const changePersona = (p: string) => {
    pickedRef.current = p;
    setPicked(p);
    setPickedIds(Array.isArray(assignments[p]) ? [...assignments[p]] : []);
  };

  const toggleAssign = (id: string) => {
    setPickedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const saveAssignments = async () => {
    if (!picked) return;
    setBusy(true);
    const r = await put(`/api/mcp/assignments/${encodeURIComponent(picked)}`, { servers: pickedIds });
    setBusy(false);
    if (!r.ok) {
      pushToast(`わりあての保存に失敗した: ${r.error}`, "err");
      return;
    }
    setAssignments((prev) => ({ ...prev, [picked]: pickedIds.slice() }));
    pushToast("わりあてを保存した（次のターンから効く）", "ok");
  };

  const usersOf = (id: string) =>
    Object.entries(assignments)
      .filter(([, ids]) => Array.isArray(ids) && ids.includes(id))
      .map(([p]) => nameOf(p));
  const assignedCount = (id: string) => usersOf(id).length;

  if (loading) {
    return (
      <div class="stack">
        <div class="skeleton" style="height:24px;width:40%" />
        <div class="skeleton" style="height:72px" />
        <div class="skeleton" style="height:72px" />
      </div>
    );
  }

  return (
    <div class="stack gap-16">
      <div>
        <div class="row wrap-row">
          <h2>MCP サーバー</h2>
          <span class="spacer" />
          <button class="btn ghost small" type="button" onClick={() => void reload()}>
            <Icon name="refresh" size={13} />
            再読込
          </button>
        </div>
        <p class="muted" style="font-size:11.5px">
          共有カタログ。登録しただけでは効かず、ペルソナごとにわりあてる必要がある。秘匿ヘッダーはマスク表示で、空欄のまま送れば保持される。
        </p>
        {err ? <p class="err">{err}</p> : null}
      </div>

      {!servers.length ? (
        <div class="empty-state">まだ無い。</div>
      ) : (
        <div class="table-wrap">
          <table class="data">
            <thead>
              <tr>
                <th>名前</th>
                <th>接続</th>
                <th>状態</th>
                <th>割当</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {servers.map((s) => {
                const id = serverId(s);
                const endpoint =
                  s.transport === "stdio"
                    ? [s.command, ...(Array.isArray(s.args) ? s.args : [])].filter(Boolean).join(" ")
                    : String(s.url || "");
                const enabled = s.enabled !== false;
                return (
                  <tr key={id}>
                    <td>
                      <b class="wrap">{String(s.name || id)}</b>
                      <div class="mono muted" style="font-size:10px">
                        {String(s.transport || "http")}
                      </div>
                    </td>
                    <td class="mono" style="font-size:11px">
                      {endpoint || "—"}
                    </td>
                    <td>
                      <label class="row" style="gap:5px">
                        <input
                          type="checkbox"
                          checked={enabled}
                          disabled={busy}
                          aria-label={`${String(s.name || id)} を有効にする`}
                          onChange={() => void toggle(s)}
                        />
                        <span class={enabled ? "badge ok" : "badge muted"}>{enabled ? "有効" : "無効"}</span>
                      </label>
                    </td>
                    <td class="num">{assignedCount(id)} 体</td>
                    <td>
                      <button
                        class="btn danger small"
                        type="button"
                        disabled={busy}
                        onClick={() => setPendingDelete(s)}
                      >
                        <Icon name="trash" size={12} />
                        削除
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div class="card">
        <h3 style="margin-top:0">新規登録</h3>
        <div class="form-grid">
          <label class="field">
            <span>名前</span>
            <input
              type="text"
              value={name}
              placeholder="例: mcp-hub"
              onInput={(e) => setName((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
          <label class="field">
            <span>形式</span>
            <select value={transport} onChange={(e) => setTransport((e.currentTarget as HTMLSelectElement).value)}>
              <option value="http">http（URL）</option>
              <option value="stdio">stdio（コマンド）</option>
            </select>
          </label>
          <label class="field">
            <span>URL</span>
            <input
              type="text"
              value={url}
              placeholder="http://localhost:26263/mcp"
              onInput={(e) => setUrl((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
          <label class="field">
            <span>コマンド</span>
            <input
              type="text"
              value={command}
              placeholder="uvx"
              onInput={(e) => setCommand((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
          <label class="field">
            <span>引数（空白区切り、またはJSON配列）</span>
            <input
              type="text"
              value={args}
              placeholder="空白区切り、またはJSON配列"
              onInput={(e) => setArgs((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
          <label class="field full">
            <span>ヘッダー/env (JSON)</span>
            <textarea
              rows={2}
              value={headers}
              placeholder='{"Authorization": "Bearer ..."}'
              onInput={(e) => setHeaders((e.currentTarget as HTMLTextAreaElement).value)}
            />
          </label>
        </div>
        <div class="row" style="margin-top:8px">
          <button class="btn primary" type="button" disabled={busy} onClick={() => void create()}>
            <Icon name="plus" size={14} />
            登録
          </button>
        </div>
      </div>

      <div class="card">
        <h3 style="margin-top:0">ペルソナ別わりあて</h3>
        {!personas.length ? (
          <p class="muted">ペルソナがまだ居ない。</p>
        ) : (
          <div class="stack">
            <div class="row wrap-row">
              <label class="row" style="gap:6px">
                <span class="muted" style="font-size:11px">
                  ペルソナ
                </span>
                <select
                  value={picked}
                  aria-label="ペルソナ"
                  onChange={(e) => changePersona((e.currentTarget as HTMLSelectElement).value)}
                >
                  {personas.map((p) => (
                    <option key={p} value={p}>
                      {nameOf(p)}
                    </option>
                  ))}
                </select>
              </label>
              <span class="spacer" />
              <button
                class="btn primary small"
                type="button"
                disabled={busy || !picked}
                onClick={() => void saveAssignments()}
              >
                わりあてを保存
              </button>
            </div>
            {!servers.length ? (
              <p class="muted" style="font-size:11.5px">
                割り当てられるサーバーが無い。
              </p>
            ) : (
              <div class="stack gap-4">
                {servers.map((s) => {
                  const id = serverId(s);
                  return (
                    <label key={id} class="row" style="gap:6px">
                      <input
                        type="checkbox"
                        checked={pickedIds.includes(id)}
                        aria-label={`${String(s.name || id)} を ${nameOf(picked)} にわりあてる`}
                        onChange={() => toggleAssign(id)}
                      />
                      <span class="wrap">{String(s.name || id)}</span>
                    </label>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      <ConfirmModal
        open={Boolean(pendingDelete)}
        title="MCP サーバーを削除する"
        message={
          <p class="muted">
            <b>{String(pendingDelete?.name || pendingDelete?.id || "")}</b> を完全に削除する？
            {pendingDelete && usersOf(serverId(pendingDelete)).length
              ? ` 現在 ${usersOf(serverId(pendingDelete)).join("、")} が使っている。削除するとわりあては自動で外れる。`
              : ""}
          </p>
        }
        confirmLabel="削除する"
        danger
        busy={busy}
        onCancel={() => setPendingDelete(null)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}

export default McpServersSection;
