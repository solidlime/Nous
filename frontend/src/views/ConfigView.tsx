import { useEffect, useRef, useState } from "preact/hooks";
import { del, get, post, put } from "../api/client";
import type {
  DiagnosticsResponse,
  PersonaListResponse,
  ReloadStatus,
  SettingField,
  SettingsApiResponse,
  SkillItem,
} from "../api/types";
import { AgentSettingsModal } from "../components/AgentSettingsModal";
import { McpServersSection } from "../components/McpServersSection";
import { ConfirmModal } from "../components/Modal";
import { Icon } from "../lib/icons";
import { mainName, roleSuffix } from "../lib/persona-meta";
import {
  MASKED_MSG,
  SAME,
  coerce,
  deleteInflight,
  getInflight,
  isMaskValue,
  isSecretKey,
  masksLost,
  sameShape,
  setInflight,
  settleSaves,
  type ControlLike,
  type SaveEntry,
  type SettingValue,
} from "../lib/settings-guard";
import {
  SOURCE_LABELS,
  SETTING_CHOICES,
  chatDesc,
  chatLabel,
  sectionLabel,
  settingDesc,
  settingLabel,
} from "../lib/settings-ja";
import { pushToast, setState, store, useStore } from "../state/store";

interface SectionDef {
  id: string;
  label: string;
  groups: string[];
}

const SECTIONS: SectionDef[] = [
  { id: "general", label: "一般", groups: ["general", "server", "cors", "mcp_security"] },
  {
    id: "model",
    label: "モデル",
    groups: [
      "embedding",
      "reranker",
      "qdrant",
      "api_keys",
      "memory_enrichment",
      "search",
      "memory",
    ],
  },
  { id: "wiki", label: "Wiki", groups: ["wiki"] },
  { id: "persona", label: "ペルソナ設定", groups: [] },
  { id: "agents", label: "エージェント", groups: [] },
  { id: "skills", label: "スキル", groups: [] },
  { id: "mcp", label: "MCP", groups: [] },
  { id: "system", label: "システム", groups: ["irodori", "workers"] },
];

function groupOf(section: string): string {
  for (const s of SECTIONS) {
    if (s.groups.includes(section)) return s.id;
  }
  return "system";
}

let settingsStamp = 0;

type SaveRet = boolean | { ok: boolean; value?: SettingValue } | undefined | null;

interface RootData {
  buckets: Record<string, Array<[string, Record<string, SettingField>]>>;
  live: Map<string, Map<string, unknown>>;
}

function valueText(v: unknown): string {
  if (v === null || v === undefined) return "";
  return typeof v === "string" ? v : JSON.stringify(v) ?? String(v);
}

function jsonText(v: unknown): string {
  return JSON.stringify(v) ?? "";
}

function resultOk(res: SaveRet): boolean {
  return typeof res === "boolean" ? res : Boolean(res && typeof res === "object" && res.ok === true);
}

function resultAuthority(res: SaveRet): SettingValue | undefined {
  return res && typeof res === "object" ? res.value : undefined;
}

interface FieldRowProps {
  uid: string;
  section: string;
  keyName: string;
  meta: SettingField;
  read: () => unknown;
  write: (v: unknown) => void;
  onSave: (section: string, key: string, value: unknown) => Promise<SaveRet>;
  reportDirty: (uid: string, dirty: boolean) => void;
}

function FieldRow({
  uid,
  section,
  keyName,
  meta,
  read,
  write,
  onSave,
  reportDirty,
}: FieldRowProps) {
  const value = read();
  const isBool = typeof value === "boolean";
  const isObj = !isBool && typeof value === "object" && value !== null;
  const isSecret =
    meta.masked === true ||
    meta.source === "masked" ||
    isSecretKey(keyName) ||
    value === "***";
  const label = meta.label || settingLabel(section, keyName);
  const desc =
    meta.desc ?? (section === "chat" ? chatDesc(keyName) : settingDesc(section, keyName));
  const source = meta.source || "default";
  const choices =
    !isBool && !isObj && !isSecret
      ? SETTING_CHOICES[keyName] ?? SETTING_CHOICES[`${section}.${keyName}`]
      : null;

  const initDraft = (): string | boolean => {
    if (isBool) return Boolean(value);
    if (isSecret) return "";
    if (isObj) return jsonText(value);
    return valueText(value);
  };

  const [draft, setDraft] = useState<string | boolean>(initDraft);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ text: string; kind: "" | "err" | "ok" }>({
    text: "",
    kind: "",
  });

  const reportRef = useRef(reportDirty);
  reportRef.current = reportDirty;
  const mountedRef = useRef(true);

  useEffect(
    () => () => {
      mountedRef.current = false;
      reportRef.current(uid, false);
    },
    [uid],
  );

  const markDirty = (flag: boolean) => {
    setDirty(flag);
    reportRef.current(uid, flag);
  };

  const computeDirty = (next: string | boolean): boolean => {
    if (isBool) return Boolean(next) !== Boolean(read());
    if (isObj) return String(next) !== jsonText(read());
    if (isSecret) return next !== "";
    return String(next) !== valueText(read());
  };

  const updateDraft = (next: string | boolean) => {
    setDraft(next);
    markDirty(computeDirty(next));
  };

  const revert = () => {
    const v = read();
    const d = isBool
      ? Boolean(v)
      : isSecret
        ? ""
        : isObj
          ? jsonText(v)
          : valueText(v);
    setDraft(d);
    markDirty(false);
    setStatus({ text: "", kind: "" });
  };

  useEffect(() => {
    const running = getInflight(uid);
    if (!running) return;
    setBusy(true);
    let alive = true;
    Promise.resolve(running.promise).then(
      () => {
        if (!alive) return;
        setBusy(false);
        const res = running.result;
        if (!res || !res.ok) return;
        if (isSecret) {
          setDraft("");
          markDirty(false);
        } else if (isBool) {
          if (res.authority !== undefined) {
            setDraft(Boolean(res.authority));
            markDirty(false);
          }
        } else if (res.authority !== undefined) {
          const d =
            typeof res.authority === "string"
              ? res.authority
              : jsonText(res.authority);
          setDraft(d);
          markDirty(computeDirty(d));
        }
      },
      () => {
        if (alive) setBusy(false);
      },
    );
    return () => {
      alive = false;
    };
  }, [uid]);

  const save = async () => {
    if (busy) return;
    const ctl: ControlLike = {
      type: isBool
        ? "checkbox"
        : isObj
          ? "text"
          : typeof value === "number" && !isSecret
            ? "number"
            : "text",
      checked: isBool ? Boolean(draft) : undefined,
      value: isBool ? "" : String(draft),
      dataset: isObj ? { json: "1" } : undefined,
    };
    let newVal: unknown;
    if (!isObj && isSecret) {
      const raw = String(draft);
      if (!raw) {
        setStatus({ text: "変更なし（秘匿値は据え置き）", kind: "" });
        return;
      }
      if (isMaskValue(raw)) {
        setStatus({ text: "マスクは送れない（変更なし・据え置き）", kind: "err" });
        return;
      }
      newVal = raw;
    } else {
      try {
        newVal = coerce(ctl, String(draft));
      } catch {
        setStatus({ text: "JSON として読めない", kind: "err" });
        return;
      }
      if (isObj) {
        const orig = read();
        if (isMaskValue(newVal)) {
          setStatus({ text: MASKED_MSG, kind: "" });
          return;
        }
        if (!sameShape(orig, newVal)) {
          setStatus({ text: "配列/オブジェクトの形が違う", kind: "err" });
          return;
        }
        if (isMaskValue(orig) && masksLost(orig, newVal)) {
          setStatus({
            text: "マスク済みの値は削除・変更できない（API で更新）",
            kind: "err",
          });
          return;
        }
        if (SAME(newVal, orig)) {
          setStatus({ text: "変更なし", kind: "" });
          return;
        }
      }
    }

    setBusy(true);
    setStatus({ text: "保存中…", kind: "" });
    const entry: SaveEntry = { promise: null, result: null };
    const pending = Promise.resolve(onSave(section, keyName, newVal));
    entry.promise = pending;
    setInflight(uid, entry);
    let res: SaveRet = null;
    try {
      res = await pending;
    } finally {
      entry.result = { ok: resultOk(res), authority: resultAuthority(res) };
      deleteInflight(uid);
    }
    if (mountedRef.current) setBusy(false);
    const ok = entry.result.ok;
    const authority = entry.result.authority;
    if (!ok) {
      if (mountedRef.current) setStatus({ text: "失敗した", kind: "err" });
      return;
    }
    if (authority === undefined && isMaskValue(newVal)) {
      if (mountedRef.current) {
        setStatus({ text: "保存したが権威値が返らない（再読込してください）", kind: "err" });
      }
      return;
    }
    const finalVal = authority !== undefined ? authority : newVal;
    write(finalVal);
    if (!mountedRef.current) return;
    if (isBool) {
      setDraft(Boolean(finalVal));
    } else if (isSecret) {
      setDraft("");
    } else {
      setDraft(typeof finalVal === "string" ? finalVal : jsonText(finalVal));
    }
    markDirty(false);
    setStatus({ text: "保存した", kind: "ok" });
  };

  let control;
  if (isBool) {
    control = (
      <input
        type="checkbox"
        checked={Boolean(draft)}
        disabled={busy}
        aria-label={label}
        onChange={(e) => updateDraft((e.currentTarget as HTMLInputElement).checked)}
      />
    );
  } else if (isObj) {
    control = (
      <textarea
        rows={2}
        value={String(draft)}
        disabled={busy}
        aria-label={label}
        data-json="1"
        onInput={(e) => updateDraft((e.currentTarget as HTMLTextAreaElement).value)}
      />
    );
  } else if (isSecret) {
    control = (
      <input
        type="password"
        value={String(draft)}
        autocomplete="off"
        disabled={busy}
        aria-label={label}
        placeholder="変更する場合のみ入力（空のままなら据え置き）"
        onInput={(e) => updateDraft((e.currentTarget as HTMLInputElement).value)}
      />
    );
  } else if (choices) {
    control = (
      <select
        value={String(draft)}
        disabled={busy}
        aria-label={label}
        onChange={(e) => updateDraft((e.currentTarget as HTMLSelectElement).value)}
      >
        {choices.map(([val, lab]) => (
          <option key={val} value={val}>
            {lab}
          </option>
        ))}
      </select>
    );
  } else if (typeof value === "number" && !isSecret) {
    control = (
      <input
        type="number"
        value={String(draft)}
        disabled={busy}
        aria-label={label}
        onInput={(e) => updateDraft((e.currentTarget as HTMLInputElement).value)}
      />
    );
  } else {
    control = (
      <input
        type="text"
        value={String(draft)}
        disabled={busy}
        aria-label={label}
        onInput={(e) => updateDraft((e.currentTarget as HTMLInputElement).value)}
      />
    );
  }

  return (
    <div class="frow">
      <label title={desc || meta.description || `${section}.${keyName}`}>
        {label}
        <small class="muted">
          {section}.{keyName}
        </small>
      </label>
      <div class="ctl">
        {control}
        {desc ? <span class="desc muted">{desc}</span> : null}
        {source !== "masked" ? (
          <span class="badge muted">{SOURCE_LABELS[source] || source}</span>
        ) : null}
        {meta.hot_reload ? <span class="badge astral">即時反映</span> : null}
        {isSecret || source === "masked" ? <span class="badge warn">秘匿</span> : null}
        {dirty ? (
          <button
            type="button"
            class="btn ghost small"
            disabled={busy}
            onClick={revert}
          >
            戻す
          </button>
        ) : null}
        <button
          type="button"
          class="btn ghost small"
          disabled={busy}
          onClick={() => void save()}
        >
          保存
        </button>
        {status.text ? (
          <span
            class={status.kind === "err" ? "err" : status.kind === "ok" ? "ok" : "muted"}
            style="font-size:11px"
          >
            {status.text}
          </span>
        ) : null}
      </div>
    </div>
  );
}

function personaId(p: string | { id: string }): string {
  return typeof p === "string" ? p : String(p?.id || "");
}

interface ChatConfig {
  target: string;
  live: Map<string, unknown>;
  gen: number;
}

const CHAT_GROUPS: Array<[string, string[]]> = [
  ["記憶グラフ", ["brain_"]],
  ["アイテム", ["item_llm_", "item_"]],
  ["音声", ["voice_", "irodori_"]],
  ["画像生成", ["image_"]],
  ["サンドボックス", ["sandbox_"]],
  ["シェル", ["shell_"]],
  ["想起と記憶", ["retrieval_", "memory_", "episode_", "mental_", "reflection_"]],
  ["自律行動", ["autonomy_", "proactive_", "activity_", "fill_silence_hours"]],
  [
    "文脈と圧縮",
    ["context_", "compress", "summarize_", "max_stored_messages"],
  ],
  [
    "ツール",
    [
      "mcp_servers",
      "enabled_skills",
      "disabled_tools",
      "enable_",
      "dynamic_",
      "schedule_",
    ],
  ],
  [
    "モデル接続",
    ["price_", "reasoning_", "provider", "model", "api_key", "base_url"],
  ],
];
const CHAT_OTHER = "基本";
const CHAT_DERIVED = new Set([
  "is_configured",
  "effective_model",
  "effective_base_url",
  "persona",
  "updated_at",
]);
const CHAT_HIDDEN = new Set(["mcp_servers", "mcp_enabled"]);

function chatGroup(key: string): string {
  for (const [label, prefixes] of CHAT_GROUPS) {
    if (prefixes.some((pre) => key.startsWith(pre) || key === pre)) return label;
  }
  return CHAT_OTHER;
}

function PersonaChatSection({
  seedPersona,
  reportDirty,
}: {
  seedPersona: string | null;
  reportDirty: (uid: string, dirty: boolean) => void;
}) {
  const s = useStore();
  const [personas, setPersonas] = useState<string[]>([]);
  const [picked, setPicked] = useState("");
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [config, setConfig] = useState<ChatConfig | null>(null);

  const ctrlRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const genRef = useRef(0);

  useEffect(() => {
    const ctrl = new AbortController();
    let cancelled = false;
    void (async () => {
      let list = (store.personas || [])
        .map(personaId)
        .filter((p): p is string => Boolean(p));
      if (!list.length) {
        const r = await get<PersonaListResponse>("/api/personas", ctrl.signal);
        if (cancelled) return;
        if (r.ok) {
          list = (r.data?.personas || [])
            .map(personaId)
            .filter((p): p is string => Boolean(p));
          if (r.data?.names && Object.keys(r.data.names).length) {
            setState({ personaNames: r.data.names });
          }
        }
      }
      if (cancelled) return;
      setPersonas(list);
      if (!list.length) {
        setLoading(false);
        return;
      }
      const current = store.persona;
      const initial =
        seedPersona && list.includes(seedPersona)
          ? seedPersona
          : current && list.includes(current)
            ? current
            : list[0];
      setPicked(initial);
    })();
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, []);

  const draw = async (target: string) => {
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    await settleSaves();
    if (seq !== seqRef.current || ctrl.signal.aborted) return;
    const r = await get<Record<string, unknown>>(
      `/api/personas/${encodeURIComponent(target)}/config`,
      ctrl.signal,
    );
    if (seq !== seqRef.current || ctrl.signal.aborted) return;
    setLoading(false);
    if (!r.ok) {
      setErr(`ペルソナ設定の取得に失敗した: ${r.error}`);
      return;
    }
    const raw =
      r.data && typeof r.data === "object" && !Array.isArray(r.data) ? r.data : {};
    const live = new Map<string, unknown>();
    for (const [k, v] of Object.entries(raw)) {
      if (CHAT_DERIVED.has(k) || CHAT_HIDDEN.has(k)) continue;
      live.set(k, v);
    }
    setConfig({ target, live, gen: ++genRef.current });
  };

  useEffect(() => {
    if (picked) void draw(picked);
  }, [picked]);

  useEffect(
    () => () => {
      seqRef.current++;
      ctrlRef.current?.abort();
    },
    [],
  );

  const saveChat = async (
    target: string,
    key: string,
    value: unknown,
  ): Promise<SaveRet> => {
    const r = await post<Record<string, SettingValue>>(
      `/api/personas/${encodeURIComponent(target)}/config`,
      { [key]: value },
    );
    if (!r.ok) return { ok: false };
    const data = r.data;
    return {
      ok: true,
      value: data && typeof data === "object" ? data[key] : undefined,
    };
  };

  if (!loading && !personas.length) {
    return <div class="empty-state">ペルソナがまだ居ない。</div>;
  }

  const q = filter.trim().toLowerCase();
  const keys = config ? [...config.live.keys()] : [];
  const shown = keys.filter(
    (k) =>
      !q ||
      k.toLowerCase().includes(q) ||
      chatLabel(k).toLowerCase().includes(q),
  );
  const groups: Array<[string, string[]]> = [
    ...CHAT_GROUPS.map(([label]): [string, string[]] => [label, []]),
    [CHAT_OTHER, []],
  ];
  for (const k of shown) {
    const label = chatGroup(k);
    const bucket = groups.find(([l]) => l === label);
    if (bucket) bucket[1].push(k);
  }

  return (
    <div class="stack gap-16">
      <div class="card tight">
        <div class="row wrap-row" style="gap:8px">
          <label class="row" style="gap:6px">
            <span class="muted" style="font-size:11px">
              ペルソナ
            </span>
            <select
              value={picked}
              disabled={!personas.length}
              aria-label="ペルソナ"
              onChange={(e) => setPicked((e.currentTarget as HTMLSelectElement).value)}
            >
              {personas.map((p) => (
                <option key={p} value={p}>
                  {s.personaNames?.[p] || mainName(p)}
                </option>
              ))}
            </select>
          </label>
          <label class="field" style="flex:1;min-width:160px">
            <span>項目を絞り込む</span>
            <div class="row" style="gap:4px">
              <Icon name="search" size={13} />
              <input
                type="search"
                value={filter}
                placeholder="キー / 名前"
                onInput={(e) => setFilter((e.currentTarget as HTMLInputElement).value)}
              />
            </div>
          </label>
        </div>
      </div>

      {err ? <p class="err">{err}</p> : null}

      {loading ? (
        <div class="stack">
          <div class="skeleton" style="height:48px" />
          <div class="skeleton" style="height:48px" />
          <div class="skeleton" style="height:48px" />
        </div>
      ) : !config ? (
        <div class="empty-state">設定を読めなかった。</div>
      ) : !shown.length ? (
        <div class="empty-state">該当する項目が無い。</div>
      ) : (
        groups.map(([label, list]) => {
          if (!list.length) return null;
          return (
            <div key={label} class="card">
              <h3 style="margin-top:0">{label}</h3>
              {list.map((k) => (
                <FieldRow
                  key={`${config.target}.${config.gen}.chat.${k}`}
                  uid={`${config.target}|chat|${k}`}
                  section="chat"
                  keyName={k}
                  meta={{
                    value: config.live.get(k),
                    source: "file",
                    masked: isSecretKey(k),
                    label: chatLabel(k),
                    desc: chatDesc(k),
                  }}
                  read={() => config.live.get(k)}
                  write={(v) => config.live.set(k, v)}
                  onSave={(_sec, key, val) => saveChat(config.target, key, val)}
                  reportDirty={reportDirty}
                />
              ))}
            </div>
          );
        })
      )}
    </div>
  );
}

interface AgentRow {
  id: string;
  role: string;
  model: string;
}

function AgentsSection({
  onOpenConfigTab,
}: {
  onOpenConfigTab: (persona: string) => void;
}) {
  const [rows, setRows] = useState<AgentRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [modalTarget, setModalTarget] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    let cancelled = false;
    void (async () => {
      setLoading(true);
      setErr("");
      const r = await get<PersonaListResponse>("/api/personas", ctrl.signal);
      if (cancelled || ctrl.signal.aborted) return;
      setLoading(false);
      if (!r.ok) {
        setErr(`エージェント一覧の取得に失敗した: ${r.error}`);
        return;
      }
      const data = r.data || { personas: [] };
      if (data.names && Object.keys(data.names).length) {
        setState({ personaNames: data.names });
      }
      const roles = data.roles || {};
      const models = data.models || {};
      const list: AgentRow[] = (data.personas || [])
        .map(personaId)
        .filter((p): p is string => Boolean(p))
        .map((id) => ({
          id,
          role: String(roles[id] || ""),
          model: String(models[id] || ""),
        }));
      setRows(list);
    })();
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, [reloadKey]);

  return (
    <div class="card">
      <h3 style="margin-top:0">エージェント設定</h3>
      {loading ? (
        <div class="stack">
          <div class="skeleton" style="height:42px" />
          <div class="skeleton" style="height:42px" />
        </div>
      ) : err ? (
        <p class="err">{err}</p>
      ) : !rows.length ? (
        <div class="empty-state">エージェントがまだ居ない。</div>
      ) : (
        rows.map((row) => {
          const suffix = roleSuffix(row.id, row.role);
          const sub = [suffix, row.model].filter(Boolean).join(" / ") || "—";
          return (
            <div key={row.id} class="role-row">
              <b>{mainName(row.id)}</b>
              <span class="desc">{sub}</span>
              <button
                type="button"
                class="btn ghost small"
                onClick={() => setModalTarget(row.id)}
              >
                設定
              </button>
            </div>
          );
        })
      )}

      <AgentSettingsModal
        persona={modalTarget}
        onClose={() => setModalTarget(null)}
        onSaved={() => setReloadKey((n) => n + 1)}
        onOpenConfigTab={() => {
          if (modalTarget) onOpenConfigTab(modalTarget);
        }}
      />
    </div>
  );
}

function skillList(data: unknown): SkillItem[] {
  if (Array.isArray(data)) return data as SkillItem[];
  if (data && typeof data === "object" && Array.isArray((data as { skills?: unknown }).skills)) {
    return (data as { skills: SkillItem[] }).skills;
  }
  return [];
}

function SkillsSection() {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [source, setSource] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ text: string; kind: "" | "err" | "ok" }>({
    text: "",
    kind: "",
  });
  const [pendingDelete, setPendingDelete] = useState<SkillItem | null>(null);

  const ctrlRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);

  const load = async () => {
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    const r = await get<unknown>("/api/skills", ctrl.signal);
    if (seq !== seqRef.current || ctrl.signal.aborted) return;
    setLoading(false);
    if (!r.ok) {
      setErr(`スキル一覧の取得に失敗した: ${r.error}`);
      return;
    }
    setSkills(skillList(r.data));
  };

  useEffect(() => {
    void load();
    return () => {
      seqRef.current++;
      ctrlRef.current?.abort();
    };
  }, []);

  const install = async () => {
    const src = source.trim();
    if (!src) {
      setStatus({ text: "パスか URL を入れて。", kind: "err" });
      return;
    }
    setBusy(true);
    setStatus({ text: "インストール中…", kind: "" });
    const r = await post<{ installed?: string[] }>("/api/skills/install", {
      source: src,
    });
    setBusy(false);
    if (!r.ok) {
      setStatus({ text: `失敗した: ${r.error}`, kind: "err" });
      return;
    }
    const installed = Array.isArray(r.data?.installed) ? r.data.installed : [];
    setStatus({ text: `入れた: ${installed.join("、") || src}`, kind: "ok" });
    setSource("");
    await load();
  };

  const remove = async () => {
    if (!pendingDelete) return;
    const nm = String(pendingDelete.name || "");
    setBusy(true);
    const r = await del(`/api/skills/${encodeURIComponent(nm)}?confirm=1`);
    setBusy(false);
    setPendingDelete(null);
    if (!r.ok) {
      pushToast(`削除に失敗した: ${r.error}`, "err");
      return;
    }
    pushToast(`${nm} を削除した`, "ok");
    await load();
  };

  return (
    <div class="stack gap-16">
      <div class="card">
        <h3 style="margin-top:0">スキルを追加</h3>
        <div class="row wrap-row" style="gap:8px">
          <label class="field" style="flex:1;min-width:220px">
            <span>スキルのパス / URL</span>
            <input
              type="text"
              value={source}
              placeholder="/absolute/path/to/skill または https://github.com/owner/repo"
              onInput={(e) => setSource((e.currentTarget as HTMLInputElement).value)}
            />
          </label>
          <button
            type="button"
            class="btn primary"
            disabled={busy}
            onClick={() => void install()}
          >
            <Icon name="plus" size={14} />
            インストール
          </button>
        </div>
        {status.text ? (
          <p
            class={status.kind === "err" ? "err" : status.kind === "ok" ? "ok" : "muted"}
            style="font-size:11.5px;margin:8px 0 0"
          >
            {status.text}
          </p>
        ) : null}
      </div>

      <div class="card">
        <h3 style="margin-top:0">インストール済み</h3>
        {loading ? (
          <div class="stack">
            <div class="skeleton" style="height:34px" />
            <div class="skeleton" style="height:34px" />
          </div>
        ) : err ? (
          <p class="err">{err}</p>
        ) : !skills.length ? (
          <div class="empty-state">まだスキルが無い。</div>
        ) : (
          skills.map((sk) => {
            const nm = String(sk.name || "");
            const desc = String(sk.description || "").slice(0, 140);
            return (
              <div key={nm} class="skill-row">
                <b>{nm}</b>
                <span class="desc">{desc}</span>
                <button
                  type="button"
                  class="btn danger small"
                  disabled={busy}
                  onClick={() => setPendingDelete(sk)}
                >
                  <Icon name="trash" size={12} />
                  削除
                </button>
              </div>
            );
          })
        )}
      </div>

      <ConfirmModal
        open={Boolean(pendingDelete)}
        title="スキルを削除する"
        message={
          <p class="muted">
            <b>{String(pendingDelete?.name || "")}</b> を削除する？全ペルソナから消える。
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

function SystemExtras() {
  const [warnings, setWarnings] = useState<NonNullable<DiagnosticsResponse["warnings"]>>([]);
  const [reloadStatus, setReloadStatus] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");

  useEffect(() => {
    const ctrl = new AbortController();
    let cancelled = false;
    void (async () => {
      const [dr, sr] = await Promise.all([
        get<DiagnosticsResponse>("/api/settings/diagnostics", ctrl.signal),
        get<ReloadStatus>("/api/settings/status", ctrl.signal),
      ]);
      if (cancelled || ctrl.signal.aborted) return;
      setLoading(false);
      const errs: string[] = [];
      if (!dr.ok) errs.push(`診断の取得に失敗した: ${dr.error}`);
      if (!sr.ok) errs.push(`再読込状況の取得に失敗した: ${sr.error}`);
      setErr(errs.join(" / "));
      if (dr.ok) setWarnings(Array.isArray(dr.data?.warnings) ? dr.data.warnings : []);
      if (sr.ok) {
        const rs = sr.data?.reload_status;
        setReloadStatus(rs && typeof rs === "object" ? rs : {});
      }
    })();
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, []);

  const reloadEntries = Object.entries(reloadStatus);

  return (
    <div class="stack gap-16">
      {err ? <p class="err">{err}</p> : null}
      <div class="card">
        <h3 style="margin-top:0">診断</h3>
        {loading ? (
          <div class="skeleton" style="height:48px" />
        ) : !warnings.length ? (
          <p class="muted">警告なし。</p>
        ) : (
          <div class="stack gap-8">
            {warnings.map((w, i) => (
              <div key={`${w.code || "warn"}-${i}`} class="card tight">
                <strong>{String(w.code || "警告")}</strong>
                <p class="muted" style="margin:4px 0 0;font-size:11.5px">
                  {String(w.message || "")}
                </p>
                {w.hint ? (
                  <p class="muted" style="margin:2px 0 0;font-size:11px">
                    {String(w.hint)}
                  </p>
                ) : null}
              </div>
            ))}
          </div>
        )}
      </div>
      <div class="card">
        <h3 style="margin-top:0">再読込状況</h3>
        {loading ? (
          <div class="skeleton" style="height:48px" />
        ) : !reloadEntries.length ? (
          <p class="muted">再読込待ちは無い。</p>
        ) : (
          <div class="stack gap-8">
            {reloadEntries.map(([k, v]) => (
              <div key={k} class="card tight">
                <strong class="mono">{k}</strong>
                <p class="muted mono" style="margin:4px 0 0;font-size:11px">
                  {JSON.stringify(v)}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function ConfigView() {
  const [active, setActive] = useState("general");
  const [cfg, setCfg] = useState<RootData | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadErr, setLoadErr] = useState("");
  const [chatSeed, setChatSeed] = useState<string | null>(null);

  const dirtyRef = useRef(new Map<string, boolean>());

  const reportDirty = (uid: string, dirty: boolean) => {
    if (dirty) dirtyRef.current.set(uid, true);
    else dirtyRef.current.delete(uid);
    const any = dirtyRef.current.size > 0;
    if (store.configDirty !== any) setState({ configDirty: any });
  };

  useEffect(() => {
    if (store.configDirty) setState({ configDirty: false });
    return () => {
      dirtyRef.current.clear();
      setState({ configDirty: false });
    };
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    let cancelled = false;
    const run = async (): Promise<void> => {
      await settleSaves();
      if (cancelled || ctrl.signal.aborted) return;
      const stamp = settingsStamp;
      const r = await get<SettingsApiResponse>("/api/settings", ctrl.signal);
      if (cancelled || ctrl.signal.aborted) return;
      if (stamp !== settingsStamp) {
        await run();
        return;
      }
      setLoading(false);
      if (!r.ok) {
        setLoadErr(`設定の取得に失敗した: ${r.error}`);
        return;
      }
      const settings = r.data?.settings || {};
      const buckets: RootData["buckets"] = {};
      const live: RootData["live"] = new Map();
      const ordered = [
        ...SECTIONS.flatMap((sec) => sec.groups),
        ...Object.keys(settings),
      ];
      const seen = new Set<string>();
      for (const sec of ordered) {
        if (seen.has(sec)) continue;
        seen.add(sec);
        const fields = settings[sec];
        if (!fields || typeof fields !== "object") continue;
        const entries = Object.entries(fields).filter(
          ([, f]) => f && typeof f === "object",
        ) as Array<[string, SettingField]>;
        if (!entries.length) continue;
        const gid = groupOf(sec);
        if (!buckets[gid]) buckets[gid] = [];
        buckets[gid].push([sec, Object.fromEntries(entries)]);
        const m = new Map<string, unknown>();
        for (const [k, f] of entries) m.set(k, f.value);
        live.set(sec, m);
      }
      setCfg({ buckets, live });
    };
    void run();
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, []);

  const saveSetting = async (
    section: string,
    key: string,
    value: unknown,
  ): Promise<SaveRet> => {
    settingsStamp += 1;
    const r = await put<{ value?: SettingValue }>("/api/settings", {
      category: section,
      key,
      value,
    });
    if (!r.ok) return { ok: false };
    return { ok: true, value: r.data?.value };
  };

  const renderRoot = (gid: string) => {
    if (loading) {
      return (
        <div class="stack">
          <div class="skeleton" style="height:64px" />
          <div class="skeleton" style="height:64px" />
          <div class="skeleton" style="height:64px" />
        </div>
      );
    }
    if (loadErr) return <p class="err">{loadErr}</p>;
    if (!cfg) return null;
    const groups = cfg.buckets[gid] || [];
    if (!groups.length) {
      return <div class="empty-state">このセクションに項目は無い。</div>;
    }
    return (
      <div class="stack gap-16">
        {groups.map(([sec, fields]) => {
          const m = cfg.live.get(sec);
          if (!m) return null;
          return (
            <div key={sec} class="card">
              <h3 style="margin-top:0">
                {sectionLabel(sec)}{" "}
                <span class="mono muted" style="font-size:11px">
                  {sec}
                </span>
              </h3>
              {Object.entries(fields).map(([k, meta]) => (
                <FieldRow
                  key={`${sec}.${k}`}
                  uid={`|${sec}|${k}`}
                  section={sec}
                  keyName={k}
                  meta={meta}
                  read={() => m.get(k)}
                  write={(v) => m.set(k, v)}
                  onSave={saveSetting}
                  reportDirty={reportDirty}
                />
              ))}
            </div>
          );
        })}
      </div>
    );
  };

  return (
    <section class="view">
      <div class="view-head">
        <h1>設定</h1>
        <p class="view-sub">システム設定とペルソナ別の調整</p>
      </div>

      <div class="settings-shell">
        <div class="tabs vertical" role="tablist" aria-label="設定セクション">
          {SECTIONS.map((sec) => {
            const on = active === sec.id;
            return (
              <button
                key={sec.id}
                type="button"
                role="tab"
                class={`tab-btn${on ? " active" : ""}`}
                aria-selected={on}
                onClick={() => setActive(sec.id)}
              >
                {sec.label}
              </button>
            );
          })}
        </div>

        <div class="settings-pane">
          {active === "persona" ? (
            <PersonaChatSection seedPersona={chatSeed} reportDirty={reportDirty} />
          ) : active === "agents" ? (
            <AgentsSection
              onOpenConfigTab={(persona) => {
                setChatSeed(persona);
                setActive("persona");
              }}
            />
          ) : active === "skills" ? (
            <SkillsSection />
          ) : active === "mcp" ? (
            <McpServersSection />
          ) : active === "system" ? (
            <div class="stack gap-16">
              {renderRoot("system")}
              <SystemExtras />
            </div>
          ) : (
            renderRoot(active)
          )}
        </div>
      </div>
    </section>
  );
}

export default ConfigView;
