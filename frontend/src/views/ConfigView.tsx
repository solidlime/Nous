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
  { id: "general", label: "一般", groups: ["general", "server", "cors", "mcp_security", "plugin"] },
  {
    id: "model",
    label: "モデル・検索",
    groups: [
      "memory_enrichment",
      "embedding",
      "reranker",
      "search",
      "qdrant",
      "api_keys",
      "memory",
      "mcp_client",
    ],
  },
  { id: "wiki", label: "Wiki", groups: ["wiki"] },
  { id: "persona", label: "ペルソナ設定", groups: [] },
  { id: "agents", label: "エージェント", groups: [] },
  { id: "skills", label: "スキル", groups: [] },
  { id: "mcp", label: "MCP", groups: [] },
  { id: "system", label: "システム", groups: [] },
];

const ROOT_BASIC_KEYS = new Set([
  "general.timezone",
  "general.api_key",
  "general.log_level",
  "general.session_silence_hours",
  "memory_enrichment.enabled",
  "memory_enrichment.provider",
  "memory_enrichment.model",
  "memory_enrichment.base_url",
  "memory_enrichment.api_key",
  "embedding.model",
  "embedding.dimensions",
  "embedding.device",
  "reranker.enabled",
  "reranker.model",
  "search.rerank_enabled",
  "search.recency_lambda",
  "qdrant.url",
  "wiki.enabled",
  "wiki.run_at_hour",
  "wiki.provider",
  "wiki.model",
  "wiki.base_url",
  "wiki.api_key",
  "wiki.journal_enabled",
  "wiki.life_enabled",
  "wiki.research_enabled",
]);

interface CalibrationStatus {
  calibrated?: boolean;
  stale?: boolean;
  floor?: number | null;
  null_mean?: number | null;
  null_std?: number | null;
  sample_size?: number | null;
  corpus_size?: number | null;
  current_corpus_size?: number | null;
  measured_at?: string | null;
  model?: string | null;
  dimensions?: number | null;
}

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
  hiddenLegacyCount: number;
  gen: number;
}

const CHAT_BASIC_GROUPS: Array<[string, string[]]> = [
  ["モデル接続", ["provider", "model", "base_url", "api_key"]],
  ["ペルソナ基本", ["role", "language", "system_prompt", "auto_extract", "extract_model"]],
  [
    "記憶と想起",
    [
      "memory_digest_count",
      "memory_preload_count",
      "memory_min_score",
      "injection_excerpt_chars",
      "context_compression_mode",
    ],
  ],
];

const CHAT_ADVANCED_GROUPS: Array<[string, string[]]> = [
  [
    "推論・補助モデル",
    [
      "reasoning_enabled",
      "reasoning_effort",
      "extract_max_tokens",
      "brain_llm_dedicated",
      "brain_llm_provider",
      "brain_llm_model",
      "brain_llm_base_url",
      "brain_llm_api_key",
      "brain_reasoning_enabled",
      "brain_reasoning_effort",
      "brain_max_tokens",
      "item_llm_dedicated",
      "item_llm_provider",
      "item_llm_model",
      "item_llm_base_url",
      "item_llm_api_key",
    ],
  ],
  [
    "記憶グラフ・判定",
    [
      "brain_decision_enabled",
      "brain_decision_model",
      "brain_decision_threshold",
      "brain_decision_max_hops",
      "brain_decision_time_weight",
      "brain_link_separation_threshold",
      "brain_graph_flash_enabled",
    ],
  ],
  [
    "想起・感情・内省",
    [
      "memory_relative_min_score",
      "reflection_injection_min_similarity",
      "reflection_injection_margin",
      "mental_model_enabled",
      "mental_model_min_samples",
      "emotion_hint_low",
      "emotion_hint_high",
      "emotion_hint_texts",
      "emotion_decay_half_life_hours",
      "emotion_decay_threshold",
      "emotion_neutral_threshold",
      "fill_silence_hours",
      "autonomy_quiet_hours",
    ],
  ],
  ["ツール・スキル", ["enabled_skills", "disabled_tools"]],
];

const CHAT_LIVE_KEYS = new Set([
  ...CHAT_BASIC_GROUPS.flatMap(([, keys]) => keys),
  ...CHAT_ADVANCED_GROUPS.flatMap(([, keys]) => keys),
]);
const CHAT_DERIVED = new Set([
  "is_configured",
  "effective_model",
  "effective_base_url",
  "persona",
  "updated_at",
]);
const CHAT_HIDDEN = new Set(["mcp_servers", "mcp_enabled"]);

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
  const [advOpen, setAdvOpen] = useState(false);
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
    let hiddenLegacyCount = 0;
    for (const [k, v] of Object.entries(raw)) {
      if (CHAT_DERIVED.has(k) || CHAT_HIDDEN.has(k)) continue;
      if (!CHAT_LIVE_KEYS.has(k)) {
        hiddenLegacyCount += 1;
        continue;
      }
      live.set(k, v);
    }
    setConfig({ target, live, hiddenLegacyCount, gen: ++genRef.current });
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
  const matches = (k: string) =>
    !q ||
    k.toLowerCase().includes(q) ||
    chatLabel(k).toLowerCase().includes(q) ||
    chatDesc(k).toLowerCase().includes(q);
  const pickGroups = (defs: Array<[string, string[]]>) =>
    defs
      .map(([label, list]): [string, string[]] => [
        label,
        list.filter((k) => config?.live.has(k) && matches(k)),
      ])
      .filter(([, list]) => list.length > 0);
  const basicGroups = config ? pickGroups(CHAT_BASIC_GROUPS) : [];
  const advGroups = config ? pickGroups(CHAT_ADVANCED_GROUPS) : [];
  const basicCount = basicGroups.reduce((sum, [, list]) => sum + list.length, 0);
  const advCount = advGroups.reduce((sum, [, list]) => sum + list.length, 0);

  const renderChatCard = (label: string, list: string[]) => (
    <div key={label} class="card">
      <h3 style="margin-top:0">{label}</h3>
      {list.map((k) => (
        <FieldRow
          key={`${config!.target}.${config!.gen}.chat.${k}`}
          uid={`${config!.target}|chat|${k}`}
          section="chat"
          keyName={k}
          meta={{
            value: config!.live.get(k),
            source: "file",
            masked: isSecretKey(k),
            label: chatLabel(k),
            desc: chatDesc(k),
          }}
          read={() => config!.live.get(k)}
          write={(v) => config!.live.set(k, v)}
          onSave={(_sec, key, val) => saveChat(config!.target, key, val)}
          reportDirty={reportDirty}
        />
      ))}
    </div>
  );

  return (
    <div class="stack gap-16">
      <div class="config-filter-bar">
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
        <Icon name="search" size={13} />
        <input
          type="search"
          value={filter}
          aria-label="項目を絞り込む"
          placeholder="項目を絞り込む（キー / 名前 / 説明）"
          onInput={(e) => setFilter((e.currentTarget as HTMLInputElement).value)}
        />
        {config ? (
          <span class="config-filter-meta">
            表示 {basicCount + advCount} 件
            {config.hiddenLegacyCount > 0
              ? `（未使用の旧項目 ${config.hiddenLegacyCount} 件は非表示）`
              : ""}
          </span>
        ) : null}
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
      ) : basicCount + advCount === 0 ? (
        <div class="empty-state">該当する項目が無い。</div>
      ) : (
        <>
          {basicGroups.map(([label, list]) => renderChatCard(label, list))}
          {advCount > 0 ? (
            <details
              key={`persona-adv-${picked}`}
              class="config-advanced"
              open={q ? true : advOpen}
              onToggle={(e) => {
                if (!q) setAdvOpen((e.currentTarget as HTMLDetailsElement).open);
              }}
            >
              <summary>詳細設定（{advCount}件）</summary>
              <div class="config-advanced-body">
                {advGroups.map(([label, list]) => renderChatCard(label, list))}
              </div>
            </details>
          ) : null}
        </>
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
  const [calibration, setCalibration] = useState<CalibrationStatus | null>(null);
  const [calErr, setCalErr] = useState("");
  const [recalBusy, setRecalBusy] = useState(false);
  const [recalMsg, setRecalMsg] = useState<{ text: string; kind: "" | "err" | "ok" }>({
    text: "",
    kind: "",
  });
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const mountedRef = useRef(true);

  const loadCalibration = async (signal?: AbortSignal) => {
    const cr = await get<CalibrationStatus>("/api/settings/calibration", signal);
    if (!mountedRef.current || signal?.aborted) return;
    if (cr.ok && cr.data && typeof cr.data === "object") {
      setCalibration(cr.data);
      setCalErr("");
    } else {
      setCalErr(`較正状態の取得に失敗した: ${cr.ok ? "不正な応答" : cr.error}`);
    }
  };

  useEffect(() => {
    mountedRef.current = true;
    const ctrl = new AbortController();
    let cancelled = false;
    void (async () => {
      const [dr, sr, cr] = await Promise.all([
        get<DiagnosticsResponse>("/api/settings/diagnostics", ctrl.signal),
        get<ReloadStatus>("/api/settings/status", ctrl.signal),
        get<CalibrationStatus>("/api/settings/calibration", ctrl.signal),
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
      if (cr.ok && cr.data && typeof cr.data === "object") {
        setCalibration(cr.data);
        setCalErr("");
      } else {
        setCalErr(`較正状態の取得に失敗した: ${cr.ok ? "不正な応答" : cr.error}`);
      }
    })();
    return () => {
      mountedRef.current = false;
      cancelled = true;
      ctrl.abort();
    };
  }, []);

  const recalibrate = async () => {
    if (recalBusy) return;
    setRecalBusy(true);
    setRecalMsg({ text: "較正を実行中…", kind: "" });
    const r = await post<{ status?: string; floor?: number; error?: string; reason?: string }>(
      "/api/settings/recalibrate",
      { force: true },
    );
    if (!mountedRef.current) return;
    setRecalBusy(false);
    if (!r.ok || r.data?.status === "error") {
      setRecalMsg({
        text: `再較正に失敗した: ${r.ok ? r.data?.error || "error" : r.error}`,
        kind: "err",
      });
      return;
    }
    if (r.data?.status === "skipped") {
      setRecalMsg({ text: `スキップ: ${r.data?.reason || "条件未達"}`, kind: "" });
    } else {
      const f = typeof r.data?.floor === "number" ? r.data.floor.toFixed(4) : "—";
      setRecalMsg({ text: `再較正した（floor=${f}）`, kind: "ok" });
      pushToast(`セマンティック下限を再較正した（${f}）`, "ok");
    }
    await loadCalibration();
  };

  const reloadEntries = Object.entries(reloadStatus);
  const fmt = (v: number | null | undefined, digits = 4) =>
    typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "—";

  return (
    <div class="stack gap-16">
      {err ? <p class="err">{err}</p> : null}
      <div class="card">
        <div class="row wrap-row" style="justify-content:space-between;gap:8px;align-items:center">
          <h3 style="margin:0">セマンティック下限較正</h3>
          <button
            type="button"
            class="btn ghost small"
            disabled={recalBusy}
            onClick={() => void recalibrate()}
          >
            {recalBusy ? "実行中…" : "再較正を実行"}
          </button>
        </div>
        {calErr ? (
          <p class="err" style="font-size:11.5px;margin:8px 0 0">
            {calErr}
          </p>
        ) : null}
        {loading ? (
          <div class="skeleton" style="height:48px;margin-top:8px" />
        ) : !calibration ? (
          !calErr ? (
            <p class="muted" style="margin:8px 0 0">較正状態を取得できなかった。</p>
          ) : null
        ) : (
          <>
            <div class="row wrap-row" style="gap:6px;margin-top:8px;font-size:11.5px">
              <span class={`badge ${calibration.calibrated ? (calibration.stale ? "warn" : "astral") : "muted"}`}>
                {!calibration.calibrated ? "未較正" : calibration.stale ? "再較正推奨" : "最新"}
              </span>
              {calibration.model ? (
                <span class="mono muted">{calibration.model}</span>
              ) : null}
              {calibration.measured_at ? (
                <span class="muted">計測: {String(calibration.measured_at).slice(0, 19).replace("T", " ")}</span>
              ) : null}
            </div>
            <div class="config-cal-grid">
              <div class="config-cal-stat">
                <small>下限 (floor)</small>
                <strong>{fmt(calibration.floor)}</strong>
              </div>
              <div class="config-cal-stat">
                <small>null 平均</small>
                <strong>{fmt(calibration.null_mean)}</strong>
              </div>
              <div class="config-cal-stat">
                <small>サンプル数</small>
                <strong>{calibration.sample_size ?? "—"}</strong>
              </div>
              <div class="config-cal-stat">
                <small>コーパス件数</small>
                <strong>
                  {calibration.corpus_size ?? "—"}
                  {typeof calibration.current_corpus_size === "number"
                    ? ` / 現在 ${calibration.current_corpus_size}`
                    : ""}
                </strong>
              </div>
            </div>
          </>
        )}
        {recalMsg.text ? (
          <p
            class={recalMsg.kind === "err" ? "err" : recalMsg.kind === "ok" ? "ok" : "muted"}
            style="font-size:11.5px;margin:8px 0 0"
          >
            {recalMsg.text}
          </p>
        ) : null}
      </div>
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
  const [rootFilter, setRootFilter] = useState("");
  const [rootAdvOpen, setRootAdvOpen] = useState(false);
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
      return gid === "system" ? null : (
        <div class="empty-state">このセクションに項目は無い。</div>
      );
    }
    const q = rootFilter.trim().toLowerCase();
    const matchRoot = (sec: string, k: string, meta: SettingField) => {
      if (!q) return true;
      const full = `${sec}.${k}`.toLowerCase();
      return (
        full.includes(q) ||
        settingLabel(sec, k).toLowerCase().includes(q) ||
        settingDesc(sec, k).toLowerCase().includes(q) ||
        String(meta.description || "").toLowerCase().includes(q)
      );
    };

    const basicBuckets: Array<[string, Array<[string, SettingField]>]> = [];
    const advBuckets: Array<[string, Array<[string, SettingField]>]> = [];
    let basicCount = 0;
    let advCount = 0;
    for (const [sec, fields] of groups) {
      const m = cfg.live.get(sec);
      if (!m) continue;
      const b: Array<[string, SettingField]> = [];
      const a: Array<[string, SettingField]> = [];
      for (const [k, meta] of Object.entries(fields)) {
        if (!matchRoot(sec, k, meta)) continue;
        if (ROOT_BASIC_KEYS.has(`${sec}.${k}`)) b.push([k, meta]);
        else a.push([k, meta]);
      }
      if (b.length) {
        basicBuckets.push([sec, b]);
        basicCount += b.length;
      }
      if (a.length) {
        advBuckets.push([sec, a]);
        advCount += a.length;
      }
    }

    const renderCard = (sec: string, entries: Array<[string, SettingField]>) => {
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
          {entries.map(([k, meta]) => (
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
    };

    return (
      <div class="stack gap-16">
        <div class="config-filter-bar">
          <Icon name="search" size={13} />
          <input
            type="search"
            value={rootFilter}
            aria-label="項目を絞り込む"
            placeholder="項目を絞り込む（キー / 名前 / 説明）"
            onInput={(e) => setRootFilter((e.currentTarget as HTMLInputElement).value)}
          />
          <span class="config-filter-meta">
            基本 {basicCount} / 詳細 {advCount}
          </span>
        </div>

        {basicCount + advCount === 0 ? (
          <div class="empty-state">該当する項目が無い。</div>
        ) : (
          <>
            {basicBuckets.map(([sec, entries]) => renderCard(sec, entries))}
            {advCount > 0 ? (
              <details
                key={`root-adv-${gid}`}
                class="config-advanced"
                open={q ? true : rootAdvOpen}
                onToggle={(e) => {
                  if (!q) setRootAdvOpen((e.currentTarget as HTMLDetailsElement).open);
                }}
              >
                <summary>詳細設定（{advCount}件）</summary>
                <div class="config-advanced-body">
                  {advBuckets.map(([sec, entries]) => renderCard(sec, entries))}
                </div>
              </details>
            ) : null}
          </>
        )}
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
                onClick={() => {
                  setRootFilter("");
                  setRootAdvOpen(false);
                  setActive(sec.id);
                }}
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
