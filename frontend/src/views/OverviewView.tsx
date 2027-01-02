import { useEffect, useState } from "preact/hooks";
import { del, get, post } from "../api/client";
import type {
  MemoryItem,
  MetricsResponse,
  OverviewResponse,
  PersonaListResponse,
  RecentResponse,
  RelationshipItem,
  RelationshipsResponse,
} from "../api/types";
import { AgentSettingsModal } from "../components/AgentSettingsModal";
import { ConfirmModal, Modal } from "../components/Modal";
import { Icon } from "../lib/icons";
import {
  EMOTION_LABEL,
  displayName,
  faceSrc,
  mainName,
  nameInText,
  roleSuffix,
} from "../lib/persona-meta";
import {
  pushToast,
  setState,
  setTab,
  store,
  switchPersona,
  triggerRefresh,
  useStore,
} from "../state/store";

interface FleetRow {
  id: string;
  ov: OverviewResponse | null;
  rel: RelationshipsResponse | null;
  met: MetricsResponse | null;
}

type ModalKind = "mem" | "state" | "diary";

const MODAL_TITLES: Record<ModalKind, string> = {
  mem: "記憶",
  state: "状態",
  diary: "日記",
};

function kv(rows: Array<[string, unknown]>) {
  return (
    <dl class="kv">
      {rows.flatMap(([k, v]) => [
        <dt key={`k-${k}`}>{k}</dt>,
        <dd key={`v-${k}`}>{v === null || v === undefined || v === "" ? "—" : (v as string)}</dd>,
      ])}
    </dl>
  );
}

function kindBadge(id: string) {
  if (id === "herta") return <span class="badge astral">本体</span>;
  if (id === "ruan-mei") return <span class="badge cyan">アドバイザー</span>;
  if (/^doll/i.test(id)) return <span class="badge">人形</span>;
  return null;
}

function clampMeter(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : null;
}

function meter(value: unknown, label: string) {
  const v = clampMeter(value);
  return (
    <div class="meter" title={`${label}: ${v ?? "—"}`}>
      <span class="muted">{label}</span>
      <span class="meter-track">
        <span class="meter-fill" style={`width:${v ?? 0}%`} />
      </span>
      <span class="meter-value">{v ?? "—"}</span>
    </div>
  );
}

function RelationBlock({ id, role, data }: { id: string; role: string; data: RelationshipsResponse | null }) {
  const list: RelationshipItem[] = Array.isArray(data?.relationships) ? data.relationships : [];
  return (
    <div class="stack gap-4" style="margin-top:10px">
      <div class="card-title">{displayName(id, role)}</div>
      {!list.length ? (
        <p class="muted" style="font-size:11.5px">
          関係の記録はまだ無い。会話の中で関係が動くと、そのターンに書かれる。
        </p>
      ) : (
        list.map((r, i) => {
          const peer = String(r.peer_id ?? r.target ?? "");
          return (
            <div key={`${id}-${peer}-${i}`} class="stack gap-4" style="padding-bottom:6px;border-bottom:1px solid var(--line)">
              <div class="row wrap-row">
                <span>{displayName(peer)}</span>
                {r.current ? <span class="badge astral">今の相手</span> : null}
              </div>
              {r.status ? <div class="muted" style="font-size:11.5px">{nameInText(r.status)}</div> : null}
              {meter(r.trust ?? 0, "信頼")}
              {meter(r.affinity ?? 0, "親密")}
            </div>
          );
        })
      )}
    </div>
  );
}

function MetricsBlock({ id, role, data }: { id: string; role: string; data: MetricsResponse | null }) {
  if (!data) {
    return (
      <div class="stack gap-4" style="margin-top:10px">
        <div class="card-title">{displayName(id, role)}</div>
        <p class="muted" style="font-size:11.5px">計測を取れなかった。</p>
      </div>
    );
  }
  const search = data.search || {};
  const tools = data.tools || {};
  const wiki = data.wiki || {};
  const wikiTotal = Object.values(wiki).reduce((a, b) => a + Number(b || 0), 0);
  const scope: Record<string, string> = data.scopes || {};
  const rows: Array<[string, string]> = [
    ["検索", `${Number(search.count ?? 0)}${scope.search ? ` (${scope.search})` : ""}`],
    ["ツール", `${Number(tools.count ?? 0)}${scope.tools ? ` (${scope.tools})` : ""}`],
    ["Wiki 編纂", `${wikiTotal}${scope.wiki ? ` (${scope.wiki})` : ""}`],
  ];
  return (
    <div class="stack gap-4" style="margin-top:10px">
      <div class="card-title">{displayName(id, role)}</div>
      {kv(rows)}
    </div>
  );
}

function PersonaCreateCard() {
  const [name, setName] = useState("");
  const [msg, setMsg] = useState("");
  const [errMsg, setErrMsg] = useState("");
  const [busy, setBusy] = useState(false);

  const create = async () => {
    const v = name.trim();
    if (!v) return;
    setBusy(true);
    setErrMsg("");
    setMsg("作成中…");
    const res = await post("/api/personas", { name: v });
    if (!res.ok) {
      setBusy(false);
      setMsg("");
      setErrMsg(`失敗: ${res.error}`);
      return;
    }
    setBusy(false);
    setMsg("");
    setName("");
    switchPersona(v);
    triggerRefresh();
  };

  return (
    <section class="card" style="margin-top:12px">
      <h3 style="margin-top:0">ペルソナを追加</h3>
      <div class="row wrap-row">
        <input
          type="text"
          style="min-width:min(240px,100%);flex:0 1 280px"
          value={name}
          placeholder="新しいペルソナ名（英数・-・_）"
          aria-label="新しいペルソナ名"
          onInput={(e) => setName((e.currentTarget as HTMLInputElement).value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void create();
          }}
        />
        <button class="btn" type="button" disabled={busy} onClick={() => void create()}>
          <Icon name="plus" size={14} />
          作成
        </button>
      </div>
      {msg ? <p class="muted">{msg}</p> : null}
      {errMsg ? <p class="err">{errMsg}</p> : null}
    </section>
  );
}

function personaCreateForm() {
  return <PersonaCreateCard />;
}

export function OverviewView() {
  const s = useStore();
  const refreshKey = s.refreshKey;
  const [rows, setRows] = useState<FleetRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");

  const [modal, setModal] = useState<{ kind: ModalKind; id: string } | null>(null);
  const [diary, setDiary] = useState<{ loading: boolean; error: string; rows: MemoryItem[] }>({
    loading: false,
    error: "",
    rows: [],
  });
  const [settingsFor, setSettingsFor] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<{ id: string; busy: boolean } | null>(null);

  useEffect(() => {
    let cancelled = false;
    const ac = new AbortController();
    setLoading(true);
    setErr("");

    void (async () => {
      const listRes = await get<PersonaListResponse>("/api/personas", ac.signal);
      if (cancelled) return;
      if (!listRes.ok) {
        setLoading(false);
        setLoaded(true);
        setErr(`一覧の取得に失敗した: ${listRes.error}`);
        return;
      }
      const personas = Array.isArray(listRes.data?.personas) ? listRes.data.personas : [];
      const roles = listRes.data?.roles || {};
      const models = listRes.data?.models || {};
      const names = listRes.data?.names || {};
      const faces = listRes.data?.faces || {};
      setState({
        personas,
        personaRoles: roles,
        personaModels: models,
        personaNames: names,
        personaFaces: faces,
      });
      const ids = personas
        .map((p) => (typeof p === "string" ? p : p?.id))
        .filter((p): p is string => Boolean(p));
      if (!store.persona && ids.length) switchPersona(ids[0]);
      if (!ids.length) {
        if (cancelled) return;
        setRows([]);
        setLoading(false);
        setLoaded(true);
        return;
      }
      const next = await Promise.all(
        ids.map(async (id) => {
          const [ov, rel, met] = await Promise.all([
            get<OverviewResponse>(`/api/v2/overview/${encodeURIComponent(id)}`, ac.signal),
            get<RelationshipsResponse>(`/api/v2/relationships/${encodeURIComponent(id)}`, ac.signal),
            get<MetricsResponse>(`/api/metrics/${encodeURIComponent(id)}`, ac.signal),
          ]);
          return {
            id,
            ov: ov.ok ? ov.data : null,
            rel: rel.ok ? rel.data : null,
            met: met.ok ? met.data : null,
          };
        }),
      );
      if (cancelled) return;
      setRows(next);
      setLoading(false);
      setLoaded(true);
    })();

    return () => {
      cancelled = true;
      ac.abort();
    };
  }, [refreshKey]);

  useEffect(() => {
    if (!modal || modal.kind !== "diary") return;
    let cancelled = false;
    const ac = new AbortController();
    setDiary({ loading: true, error: "", rows: [] });
    void get<RecentResponse>(
      `/api/v2/recent/${encodeURIComponent(modal.id)}?limit=10`,
      ac.signal,
    ).then((res) => {
      if (cancelled) return;
      if (!res.ok) {
        setDiary({ loading: false, error: `日誌の取得に失敗した: ${res.error}`, rows: [] });
        return;
      }
      setDiary({
        loading: false,
        error: "",
        rows: Array.isArray(res.data?.recent) ? res.data.recent : [],
      });
    });
    return () => {
      cancelled = true;
      ac.abort();
    };
  }, [modal?.kind, modal?.id]);

  const doDelete = async () => {
    if (!deleting) return;
    const id = deleting.id;
    setDeleting({ id, busy: true });
    const res = await del(`/api/personas/${encodeURIComponent(id)}`);
    if (!res.ok) {
      setDeleting(null);
      pushToast(`削除できなかった: ${res.error}`, "err");
      return;
    }
    pushToast(`「${id}」を削除した`, "ok");
    if (store.persona === id) setState({ persona: null });
    setDeleting(null);
    triggerRefresh();
  };

  const renderModalBody = () => {
    if (!modal) return null;
    const row = rows.find((r) => r.id === modal.id);
    const ov = row?.ov || null;
    if (modal.kind === "mem") {
      const stats = ov?.stats || {};
      const wiki = ov?.wiki || {};
      const total = stats.total_count ?? 0;
      const ratio =
        typeof stats.linked_ratio === "number" ? `${Math.round(stats.linked_ratio * 100)} %` : "—";
      const reading = Array.isArray(wiki.reading) ? wiki.reading : [];
      return (
        <div>
          {kv([
            ["記憶", `${total} 件`],
            ["紐付け率", ratio],
            ["Wiki", `${wiki.pages ?? 0} 枚 / ${wiki.projects ?? 0} 件`],
          ])}
          <h3>今日の読み物</h3>
          {reading.length ? (
            <ul class="md-list">
              {reading.map((r, i) => (
                <li key={`${r.slug}-${i}`}>{r.title || r.slug || ""}</li>
              ))}
            </ul>
          ) : (
            <p class="muted">読み物の記録はまだ無い。</p>
          )}
        </div>
      );
    }
    if (modal.kind === "state") {
      const c = ov?.context || {};
      const stats = ov?.stats || {};
      const sm = ov?.state_memories || {};
      const emotion = EMOTION_LABEL[String(c.emotion ?? "")] || c.emotion || "—";
      const intensity =
        typeof c.emotion_intensity === "number" ? c.emotion_intensity.toFixed(2) : "—";
      const place = c.environment || "場所未設定";
      const since = stats.place_since ? ` (滞在: ${stats.place_since})` : "";
      const fatigue = c.fatigue ?? stats.fatigue ?? "—";
      const heart = c.heart_rate ?? stats.heart_rate ?? "—";
      return (
        <div>
          {kv([
            ["感情", `${emotion} ${intensity}`],
            ["場所", `${place}${since}`],
            ["体調", `疲労 ${fatigue} / 心拍 ${heart}`],
            ["外見", c.appearance || "—"],
            ["最終会話", c.last_conversation_time || "—"],
          ])}
          <h3>体の記憶</h3>
          <p class="muted">{sm.physical_state?.content || "体の記録はまだ無い。"}</p>
          <h3>心の記憶</h3>
          <p class="muted">{sm.mental_state?.content || "心の記録はまだ無い。"}</p>
        </div>
      );
    }
    if (diary.loading) {
      return (
        <div class="stack">
          <div class="skeleton" style="height:48px" />
          <div class="skeleton" style="height:48px" />
        </div>
      );
    }
    if (diary.error) return <p class="err">{diary.error}</p>;
    if (!diary.rows.length) return <p class="muted">日誌はまだ無い。</p>;
    return (
      <div class="stack gap-4">
        {diary.rows.map((m, i) => (
          <div key={m.key || i} class="card tight">
            <div class="muted mono" style="font-size:10px">
              {m.created_at || m.key || ""}
            </div>
            <div class="wrap">{m.content || ""}</div>
          </div>
        ))}
      </div>
    );
  };

  const modalTitle = modal
    ? `${MODAL_TITLES[modal.kind]} — ${displayName(modal.id, s.personaRoles[modal.id] || "")}`
    : "";
  const ids = rows.map((r) => r.id);

  return (
    <div class="view">
      <div class="view-head">
        <h1>エージェント</h1>
        <span class="view-sub">艦隊の観測</span>
      </div>

      {err ? <p class="err">{err}</p> : null}

      {!loaded ? (
        <div class="grid-cards">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} class="skeleton" style="height:180px" />
          ))}
        </div>
      ) : !ids.length ? (
        <>
          <div class="empty-state">まだ誰も居ない。最初の1人を作るところから始めるの。</div>
          {personaCreateForm()}
        </>
      ) : (
        <>
          <div class="grid-cards">
            {rows.map(({ id, ov }) => {
              const role = s.personaRoles[id] || "";
              const model = s.personaModels[id] || "";
              const c = ov?.context || {};
              const place = c.environment || "場所未設定";
              const emotion = EMOTION_LABEL[String(c.emotion ?? "")] || c.emotion || "—";
              const intensity =
                typeof c.emotion_intensity === "number" ? c.emotion_intensity.toFixed(2) : "—";
              const pct =
                typeof c.emotion_intensity === "number"
                  ? Math.max(0, Math.min(1, c.emotion_intensity)) * 100
                  : 0;
              return (
                <article
                  key={id}
                  class={s.persona === id ? "card active" : "card"}
                  data-agent={id}
                >
                  <header class="card-head">
                    <img class="avatar" src={faceSrc(id)} alt="" loading="lazy" />
                    <div style="min-width:0">
                      <div class="card-title">
                        {mainName(id)} {kindBadge(id)}
                      </div>
                      {role ? (
                        <div class="muted" style="font-size:11px">
                          {roleSuffix(id, role)}
                        </div>
                      ) : null}
                    </div>
                  </header>
                  <dl class="kv">
                    <dt>場所</dt>
                    <dd>{place}</dd>
                    <dt>感情</dt>
                    <dd>
                      <div>
                        {emotion} {intensity}
                      </div>
                      <div class="meter" title={`感情強度: ${intensity}`}>
                        <span class="muted">強度</span>
                        <span class="meter-track">
                          <span class="meter-fill" style={`width:${pct}%`} />
                        </span>
                        <span class="meter-value">{intensity}</span>
                      </div>
                    </dd>
                    <dt>モデル</dt>
                    <dd>{model || "—"}</dd>
                    <dt>記憶</dt>
                    <dd>{`${ov?.stats?.total_count ?? 0} 件`}</dd>
                    <dt>Wiki</dt>
                    <dd>{`${ov?.wiki?.pages ?? 0} 枚`}</dd>
                  </dl>
                  <div class="actions-row">
                    <button
                      class="btn ghost small"
                      type="button"
                      onClick={() => setModal({ kind: "mem", id })}
                    >
                      記憶
                    </button>
                    <button
                      class="btn ghost small"
                      type="button"
                      onClick={() => setModal({ kind: "state", id })}
                    >
                      状態
                    </button>
                    <button
                      class="btn ghost small"
                      type="button"
                      onClick={() => setModal({ kind: "diary", id })}
                    >
                      日記
                    </button>
                    <button
                      class="btn ghost small"
                      type="button"
                      onClick={() => setSettingsFor(id)}
                    >
                      設定
                    </button>
                    <button
                      class="btn danger small"
                      type="button"
                      onClick={() => setDeleting({ id, busy: false })}
                    >
                      削除
                    </button>
                  </div>
                </article>
              );
            })}
          </div>

          {personaCreateForm()}

          <div class="view-grid-2">
            <section class="card">
              <h3 style="margin-top:0">関係</h3>
              <p class="muted" style="font-size:11.5px">
                相手ごとの信頼と親密。ターン中に抽出された値で、画面からは編集しない。
              </p>
              {rows.map(({ id, rel }) => (
                <RelationBlock key={id} id={id} role={s.personaRoles[id] || ""} data={rel} />
              ))}
            </section>
            <section class="card">
              <h3 style="margin-top:0">使用量</h3>
              <p class="muted" style="font-size:11.5px">
                検索とツールはプロセス内の値（再起動で 0 に戻る）。Wiki は DB に残る。
              </p>
              {rows.map(({ id, met }) => (
                <MetricsBlock key={id} id={id} role={s.personaRoles[id] || ""} data={met} />
              ))}
            </section>
          </div>
        </>
      )}

      <Modal open={Boolean(modal)} title={modalTitle} onClose={() => setModal(null)}>
        {renderModalBody()}
      </Modal>

      <AgentSettingsModal
        persona={settingsFor}
        onClose={() => setSettingsFor(null)}
        onSaved={() => triggerRefresh()}
        onOpenConfigTab={() => {
          try {
            location.hash = "#config";
          } catch {
            /* noop */
          }
          setTab("config");
        }}
      />

      <ConfirmModal
        open={Boolean(deleting)}
        title="ペルソナを削除する"
        message={
          <p class="muted">
            <b class="mono">{deleting?.id}</b>{" "}
            を削除する？ 記憶も設定も全部消える。取り消せない。
          </p>
        }
        confirmLabel="削除する"
        danger
        requireText={deleting?.id}
        busy={Boolean(deleting?.busy)}
        onCancel={() => setDeleting(null)}
        onConfirm={() => void doDelete()}
      />
      {loading && !loaded ? <span class="sr-only">読み込み中</span> : null}
    </div>
  );
}

export default OverviewView;
