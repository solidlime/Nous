import { useEffect, useState } from "preact/hooks";
import { get, put, upload } from "../api/client";
import type {
  AgentSettings,
  McpServer,
  McpServersResponse,
  PersonaListResponse,
  SkillItem,
} from "../api/types";
import { FACES, displayName } from "../lib/persona-meta";
import { pushToast } from "../state/store";
import { Modal } from "./Modal";

const ALL_TOOLS = "全ツール（既定）";
const READ_ONLY = "read のみ（読取専用）";
const READ_ONLY_TOOLS = ["bash", "edit", "write"];
const CUSTOM = "カスタム（個別指定）";
const ALL_SKILLS = "すべて";
const NO_SKILLS = "なし";

interface SkillsPayload {
  skills?: Array<string | SkillItem>;
}

function asList(v: unknown): string[] {
  if (Array.isArray(v)) return v.map((s) => String(s).trim()).filter(Boolean);
  return String(v ?? "")
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function normalizeSkills(data: unknown): string[] {
  const raw = Array.isArray(data) ? data : ((data as SkillsPayload | null)?.skills ?? []);
  if (!Array.isArray(raw)) return [];
  return raw
    .map((s) => (typeof s === "string" ? s : String((s as SkillItem)?.name ?? "")))
    .filter(Boolean);
}

export interface AgentSettingsModalProps {
  persona: string | null;
  onClose: () => void;
  onSaved?: () => void;
  onOpenConfigTab?: () => void;
}

export function AgentSettingsModal({
  persona,
  onClose,
  onSaved,
  onOpenConfigTab,
}: AgentSettingsModalProps) {
  const [loading, setLoading] = useState(false);
  const [loadErr, setLoadErr] = useState("");
  const [name, setName] = useState("");
  const [model, setModel] = useState("");
  const [role, setRole] = useState("");
  const [face, setFace] = useState("");
  const [faceOptions, setFaceOptions] = useState<string[]>([...FACES]);
  const [faceStatus, setFaceStatus] = useState("");
  const [faceErr, setFaceErr] = useState(false);
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [roleOptions, setRoleOptions] = useState<string[]>([]);
  const [skillNames, setSkillNames] = useState<string[]>([]);
  const [toolsPreset, setToolsPreset] = useState(ALL_TOOLS);
  const [toolsCustom, setToolsCustom] = useState("");
  const [skillsPreset, setSkillsPreset] = useState(ALL_SKILLS);
  const [skillsCustom, setSkillsCustom] = useState("");
  const [mcpServers, setMcpServers] = useState<McpServer[]>([]);
  const [mcpIds, setMcpIds] = useState<string[]>([]);
  const [mcpOk, setMcpOk] = useState(false);
  const [systemPrompt, setSystemPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [saveErr, setSaveErr] = useState("");

  useEffect(() => {
    if (!persona) return;
    let cancelled = false;
    const ac = new AbortController();

    setLoading(true);
    setLoadErr("");
    setSaveErr("");
    setFaceStatus("");
    setFaceErr(false);

    void (async () => {
      const [settingsRes, peopleRes, skillsRes, mcpRes] = await Promise.all([
        get<AgentSettings>(`/api/agents/${encodeURIComponent(persona)}/settings`, ac.signal),
        get<PersonaListResponse>("/api/personas", ac.signal),
        get<SkillsPayload | Array<string | SkillItem>>("/api/skills", ac.signal),
        get<McpServersResponse>("/api/mcp/servers", ac.signal),
      ]);
      if (cancelled) return;

      const cur: AgentSettings =
        settingsRes.ok && settingsRes.data && typeof settingsRes.data === "object"
          ? settingsRes.data
          : {};
      if (!settingsRes.ok) {
        setLoadErr(`設定を読めなかった（HTTP ${settingsRes.status}）。保存すると新しく作られる。`);
      }

      setName(String(cur.name ?? ""));
      setModel(String(cur.model ?? ""));
      setRole(String(cur.role ?? ""));
      setFace(String(cur.face ?? ""));
      setSystemPrompt(String(cur.system_prompt ?? ""));

      const faces = [...FACES];
      if (cur.face && !faces.includes(String(cur.face))) faces.push(String(cur.face));
      setFaceOptions(faces);

      const tools = asList(cur.disabled_tools);
      const isReadOnly =
        tools.length > 0 &&
        READ_ONLY_TOOLS.every((t) => tools.includes(t)) &&
        tools.length === READ_ONLY_TOOLS.length;
      setToolsPreset(tools.length === 0 ? ALL_TOOLS : isReadOnly ? READ_ONLY : CUSTOM);
      setToolsCustom(tools.join("\n"));

      const enabled = asList(cur.enabled_skills);
      setSkillsPreset(enabled.length === 0 ? ALL_SKILLS : CUSTOM);
      setSkillsCustom(enabled.join("\n"));

      if (peopleRes.ok) {
        const models = [...new Set(Object.values(peopleRes.data?.models || {}))].filter(Boolean);
        const roles = [...new Set(Object.values(peopleRes.data?.roles || {}))].filter(Boolean);
        setModelOptions(models.map(String));
        setRoleOptions(roles.map(String));
      } else {
        setModelOptions([]);
        setRoleOptions([]);
      }

      setSkillNames(skillsRes.ok ? normalizeSkills(skillsRes.data) : []);

      if (mcpRes.ok) {
        const servers = Array.isArray(mcpRes.data?.servers) ? mcpRes.data.servers : [];
        const assigned = mcpRes.data?.assignments?.[persona];
        setMcpServers(servers);
        setMcpIds(Array.isArray(assigned) ? assigned.map(String) : []);
        setMcpOk(true);
      } else {
        setMcpServers([]);
        setMcpIds([]);
        setMcpOk(false);
      }
      setLoading(false);
    })();

    return () => {
      cancelled = true;
      ac.abort();
    };
  }, [persona]);

  const serverId = (s: McpServer) => String(s.id || s.name || "");

  const onFaceFile = async (file: File | null | undefined) => {
    if (!persona || !file) return;
    setFaceStatus("アップロード中…");
    setFaceErr(false);
    const r = await upload<{ face?: string }>(
      `/api/agents/${encodeURIComponent(persona)}/face-upload`,
      file,
    );
    if (!r.ok) {
      setFaceErr(true);
      setFaceStatus(r.error || `アップロードできなかった（HTTP ${r.status}）`);
      return;
    }
    const next = r.data && typeof r.data.face === "string" ? r.data.face : "";
    if (!next) {
      setFaceErr(true);
      setFaceStatus("アップロード結果に face が無かった");
      return;
    }
    setFaceOptions((prev) => (prev.includes(next) ? prev : [...prev, next]));
    setFace(next);
    setFaceStatus("アップロードした（保存でこの人に効く）");
  };

  const toggleMcp = (id: string) => {
    if (!id) return;
    setMcpIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const save = async () => {
    if (!persona) return;
    let disabled: string[];
    if (toolsPreset === ALL_TOOLS) disabled = [];
    else if (toolsPreset === READ_ONLY) disabled = [...READ_ONLY_TOOLS];
    else disabled = asList(toolsCustom);
    const enabledSkills =
      skillsPreset === ALL_SKILLS || skillsPreset === NO_SKILLS ? [] : asList(skillsCustom);
    const body: AgentSettings = {
      name: name.trim(),
      model,
      role,
      face,
      disabled_tools: disabled,
      enabled_skills: enabledSkills,
      system_prompt: systemPrompt,
    };
    setBusy(true);
    setSaveErr("");
    const r = await put(`/api/agents/${encodeURIComponent(persona)}/settings`, body);
    if (!r.ok) {
      setBusy(false);
      setSaveErr(r.error || `保存できなかった（HTTP ${r.status}）`);
      return;
    }
    if (mcpOk) {
      const ids = mcpServers.map(serverId).filter((id) => id && mcpIds.includes(id));
      const mr = await put(`/api/mcp/assignments/${encodeURIComponent(persona)}`, { servers: ids });
      if (!mr.ok) {
        setBusy(false);
        setSaveErr(`設定は保存したがMCPわりあてに失敗した: ${mr.error || mr.status}`);
        return;
      }
    }
    setBusy(false);
    pushToast("設定を保存した（次のターンから効く）", "ok");
    onSaved?.();
    onClose();
  };

  const title = `設定 — ${name || (persona ? displayName(persona) : "")}`;

  return (
    <Modal
      open={Boolean(persona)}
      title={title}
      onClose={onClose}
      wide
      footer={
        <>
          <span class="muted" style="font-size:11px;margin-right:auto">
            {busy ? "保存中…" : ""}
          </span>
          {onOpenConfigTab ? (
            <button
              class="btn ghost"
              type="button"
              disabled={busy}
              onClick={() => {
                onClose();
                onOpenConfigTab();
              }}
            >
              設定タブを開く
            </button>
          ) : null}
          <button class="btn ghost" type="button" disabled={busy} onClick={onClose}>
            閉じる
          </button>
          <button class="btn primary" type="button" disabled={busy || !persona} onClick={() => void save()}>
            保存
          </button>
        </>
      }
    >
      {loading ? (
        <div class="stack">
          <div class="skeleton" style="height:28px;width:45%" />
          <div class="skeleton" style="height:64px" />
          <div class="skeleton" style="height:64px" />
        </div>
      ) : (
        <div>
          <p class="muted" style="font-size:11.5px;margin-bottom:10px">
            {persona ? `正本は config/agents/${persona}/agent.yaml。ここは読み書きの導線で、二重管理しない。` : ""}
          </p>
          {loadErr ? <p class="err">{loadErr}</p> : null}

          <div class="frow">
            <label>名前</label>
            <div class="ctl">
              <input
                type="text"
                value={name}
                placeholder={persona ? displayName(persona) : ""}
                onInput={(e) => setName((e.currentTarget as HTMLInputElement).value)}
              />
            </div>
          </div>

          <div class="frow">
            <label>モデル</label>
            <div class="ctl">
              <input
                type="text"
                value={model}
                list="agent-model-list"
                onInput={(e) => setModel((e.currentTarget as HTMLInputElement).value)}
              />
              <datalist id="agent-model-list">
                {modelOptions.map((m) => (
                  <option key={m} value={m} />
                ))}
              </datalist>
            </div>
          </div>

          <div class="frow">
            <label>ロール</label>
            <div class="ctl">
              <input
                type="text"
                value={role}
                list="agent-role-list"
                onInput={(e) => setRole((e.currentTarget as HTMLInputElement).value)}
              />
              <datalist id="agent-role-list">
                {roleOptions.map((r) => (
                  <option key={r} value={r} />
                ))}
              </datalist>
            </div>
          </div>

          <div class="frow">
            <label>キャラチップ</label>
            <div class="ctl">
              <select value={face} onChange={(e) => setFace((e.currentTarget as HTMLSelectElement).value)}>
                <option value="">（自動）</option>
                {faceOptions.map((f) => (
                  <option key={f} value={f}>
                    {f}
                  </option>
                ))}
              </select>
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp"
                aria-label="キャラチップ画像をアップロード"
                onChange={(e) => {
                  const input = e.currentTarget as HTMLInputElement;
                  void onFaceFile(input.files?.[0]);
                }}
              />
              <span class="muted" style="font-size:11px">
                PNG / JPEG / WebP を 512px の WebP に変換して置く
              </span>
              {faceStatus ? (
                <span class={faceErr ? "err" : "muted"} data-role="face-upload-status">
                  {faceStatus}
                </span>
              ) : null}
            </div>
          </div>

          <div class="frow">
            <label>使用可能ツール</label>
            <div class="ctl">
              <select
                value={toolsPreset}
                onChange={(e) => setToolsPreset((e.currentTarget as HTMLSelectElement).value)}
              >
                <option value={ALL_TOOLS}>{ALL_TOOLS}</option>
                <option value={READ_ONLY}>{READ_ONLY}</option>
                <option value={CUSTOM}>{CUSTOM}</option>
              </select>
              {toolsPreset === CUSTOM ? (
                <textarea
                  rows={2}
                  aria-label="無効化するツール（1行1つ or カンマ区切り）"
                  value={toolsCustom}
                  onInput={(e) => setToolsCustom((e.currentTarget as HTMLTextAreaElement).value)}
                />
              ) : null}
            </div>
          </div>

          <div class="frow">
            <label>スキル</label>
            <div class="ctl">
              <select
                value={skillsPreset}
                onChange={(e) => setSkillsPreset((e.currentTarget as HTMLSelectElement).value)}
              >
                <option value={ALL_SKILLS}>{ALL_SKILLS}</option>
                <option value={NO_SKILLS}>{NO_SKILLS}</option>
                <option value={CUSTOM}>{CUSTOM}</option>
              </select>
              {skillsPreset === CUSTOM ? (
                <textarea
                  rows={3}
                  aria-label="有効化するスキル（1行1つ or カンマ区切り）"
                  value={skillsCustom}
                  onInput={(e) => setSkillsCustom((e.currentTarget as HTMLTextAreaElement).value)}
                />
              ) : null}
              {skillNames.length ? (
                <span class="muted" style="font-size:11px">
                  {skillNames.slice(0, 6).join(" / ")}
                </span>
              ) : null}
            </div>
          </div>

          <div class="frow">
            <label>MCPサーバ</label>
            <div class="ctl">
              {!mcpOk ? (
                <span class="err">MCP一覧を読めなかったため、MCPわりあては保存しない。</span>
              ) : mcpServers.length ? (
                mcpServers.map((s) => {
                  const id = serverId(s);
                  return (
                    <label key={id} class="muted">
                      <input
                        type="checkbox"
                        checked={mcpIds.includes(id)}
                        onChange={() => toggleMcp(id)}
                      />{" "}
                      {String(s.name || id)}
                    </label>
                  );
                })
              ) : (
                <span class="muted">登録なし（設定タブのMCPで登録）</span>
              )}
              <span class="muted" style="font-size:11px">
                このペルソナにわりあてるMCP
              </span>
            </div>
          </div>

          <div class="frow">
            <label>
              プロンプト（核人格・本人と人間のみ）
            </label>
            <div class="ctl">
              <textarea
                rows={5}
                aria-label="システムプロンプト"
                value={systemPrompt}
                onInput={(e) => setSystemPrompt((e.currentTarget as HTMLTextAreaElement).value)}
              />
            </div>
          </div>

          {saveErr ? <p class="err">{saveErr}</p> : null}
        </div>
      )}
    </Modal>
  );
}

export default AgentSettingsModal;
