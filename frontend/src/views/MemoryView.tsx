import { useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { apiToken, del, get, post } from "../api/client";
import type {
  GraphNode,
  GraphResponse,
  MemoriesPageResponse,
  MemoryItem,
  Observation,
  ProjectContext,
  SearchResponse,
  SearchResultItem,
  WikiPageSummary,
} from "../api/types";
import { ConfirmModal } from "../components/Modal";
import {
  FLASH_MS,
  edgeColor,
  edgeIndex,
  edgeLabel,
  edgeWidth,
  fitToCanvas,
  flashKeys,
  hitTest,
  nodeColor,
  nodeRadius,
  seedPositions,
  stepLayout,
} from "../lib/graph";
import type { IndexedEdge, Position } from "../lib/graph";
import { Icon } from "../lib/icons";
import { ensurePersona, pushToast, setState, triggerRefresh, useStore } from "../state/store";

type SubTab = "stream" | "search" | "observations" | "graph" | "context";

const TABS: Array<{ id: SubTab; label: string }> = [
  { id: "stream", label: "ストリーム" },
  { id: "search", label: "探索" },
  { id: "observations", label: "観測" },
  { id: "graph", label: "関係グラフ" },
  { id: "context", label: "文脈" },
];

const PER_PAGE = 20;

interface ObservationsResponse {
  memories?: Observation[];
  observations?: Observation[];
  total_pages?: number;
  total_count?: number;
  [k: string]: unknown;
}

interface PersonaConfigResponse {
  brain_graph_flash_enabled?: boolean;
  [k: string]: unknown;
}

function memoryTitle(m: MemoryItem | Observation | null | undefined): string {
  const text = String(m?.content ?? m?.summary ?? "").replace(/\s+/g, " ").trim();
  return text.length > 90 ? `${text.slice(0, 90)}…` : text || "(空)";
}

function metaItems(m: MemoryItem | Observation): string[] {
  const out: string[] = [];
  if (typeof m?.importance === "number") out.push(`重要度 ${m.importance.toFixed(2)}`);
  if (m?.emotion && m.emotion !== "neutral") out.push(String(m.emotion));
  if (Array.isArray(m?.tags) && m.tags.length) out.push(m.tags.join(", "));
  if (m?.created_at) out.push(String(m.created_at).slice(0, 16).replace("T", " "));
  return out;
}

function pageLabel(page: number, totalPages: number): string {
  const total = Math.max(1, Number(totalPages) || 1);
  const now = Math.min(Math.max(1, Number(page) || 1), total);
  return `${now}/${total}`;
}

function inspectMemory(m: MemoryItem | Observation) {
  setState({ inspectorMemory: m, inspectorOpen: true });
}

function MemoryRow({
  item,
  onDelete,
}: {
  item: MemoryItem | Observation;
  onDelete?: () => void;
}) {
  const open = () => inspectMemory(item);
  const meta = metaItems(item);
  return (
    <div
      class="memory-row"
      role="button"
      tabIndex={0}
      onClick={open}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          open();
        }
      }}
    >
      <div class="memory-content">{memoryTitle(item)}</div>
      <div class="memory-meta">
        {meta.map((t, i) => (
          <span key={i}>{t}</span>
        ))}
        {onDelete ? (
          <button
            class="btn ghost small"
            type="button"
            style="margin-left:auto"
            onClick={(e) => {
              e.stopPropagation();
              onDelete();
            }}
          >
            <Icon name="trash" size={12} />
            削除
          </button>
        ) : null}
      </div>
    </div>
  );
}

function StreamPane({ persona, refreshKey }: { persona: string; refreshKey: number }) {
  const [offset, setOffset] = useState(0);
  const [rows, setRows] = useState<MemoryItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const seqRef = useRef(0);

  const [content, setContent] = useState("");
  const [importance, setImportance] = useState("0.5");
  const [tags, setTags] = useState("");
  const [busy, setBusy] = useState(false);
  const [createErr, setCreateErr] = useState("");
  const [pendingDelete, setPendingDelete] = useState<MemoryItem | null>(null);

  useEffect(() => {
    setOffset(0);
  }, [persona]);

  useEffect(() => {
    let cancelled = false;
    const ac = new AbortController();
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    void get<MemoriesPageResponse>(
      `/api/memories/${encodeURIComponent(persona)}?limit=${PER_PAGE}&offset=${offset}`,
      ac.signal,
    ).then((res) => {
      if (cancelled || seq !== seqRef.current) return;
      setLoading(false);
      if (!res.ok) {
        setErr(`取得に失敗した: ${res.error}`);
        setRows([]);
        return;
      }
      const list = Array.isArray(res.data?.memories) ? res.data.memories : [];
      const t = Number(res.data?.total ?? res.data?.total_count ?? list.length);
      setRows(list);
      setTotal(Number.isFinite(t) ? t : list.length);
    });
    return () => {
      cancelled = true;
      ac.abort();
    };
  }, [persona, refreshKey, offset]);

  const create = async () => {
    const text = content.trim();
    if (!text) return;
    setBusy(true);
    setCreateErr("");
    const impRaw = Number(importance);
    const imp = Number.isFinite(impRaw) ? Math.max(0, Math.min(1, impRaw)) : 0.5;
    const tagList = tags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    const res = await post<MemoryItem>(`/api/memories/${encodeURIComponent(persona)}`, {
      content: text,
      importance: imp,
      tags: tagList,
    });
    setBusy(false);
    if (!res.ok) {
      setCreateErr(`追加に失敗した: ${res.error}`);
      return;
    }
    setContent("");
    setTags("");
    pushToast("記憶を記録した", "ok");
    if (offset === 0) triggerRefresh();
    else setOffset(0);
  };

  const doDelete = async () => {
    if (!pendingDelete) return;
    const key = String(pendingDelete.key ?? "");
    if (!key) {
      setPendingDelete(null);
      return;
    }
    setBusy(true);
    const res = await del(
      `/api/memories/${encodeURIComponent(persona)}/${encodeURIComponent(key)}`,
    );
    setBusy(false);
    setPendingDelete(null);
    if (!res.ok) {
      setErr(`削除に失敗した: ${res.error}`);
      return;
    }
    pushToast("記憶を削除した", "ok");
    triggerRefresh();
  };

  const totalPages = Math.max(1, Math.ceil(total / PER_PAGE));
  const page = Math.floor(offset / PER_PAGE) + 1;

  return (
    <div>
      <div class="composer">
        <div class="field">
          <span>本文</span>
          <textarea
            rows={3}
            value={content}
            placeholder="覚えておくこと"
            aria-label="記憶の本文"
            onInput={(e) => setContent((e.currentTarget as HTMLTextAreaElement).value)}
          />
        </div>
        <div class="form-grid" style="margin-top:8px">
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
        {createErr ? <p class="err">{createErr}</p> : null}
        <div class="row" style="margin-top:8px">
          <button class="btn primary" type="button" disabled={busy} onClick={() => void create()}>
            <Icon name="plus" size={14} />
            追加
          </button>
          <span class="spacer" />
          <span class="muted" style="font-size:11px">
            {`${total} 件（${pageLabel(page, totalPages)}）`}
          </span>
        </div>
      </div>

      {err ? <p class="err">{err}</p> : null}

      {loading ? (
        <div class="stack">
          <div class="skeleton" style="height:56px" />
          <div class="skeleton" style="height:56px" />
          <div class="skeleton" style="height:56px" />
        </div>
      ) : !rows.length ? (
        <div class="empty-state">記憶がまだ無い。</div>
      ) : (
        <div class="memory-list">
          {rows.map((m, i) => (
            <MemoryRow
              key={String(m.key ?? i)}
              item={m}
              onDelete={() => setPendingDelete(m)}
            />
          ))}
        </div>
      )}

      <div class="pagination">
        <button
          class="btn ghost small"
          type="button"
          disabled={offset === 0 || loading}
          onClick={() => setOffset(Math.max(0, offset - PER_PAGE))}
        >
          前へ
        </button>
        <span>{pageLabel(page, totalPages)}</span>
        <button
          class="btn ghost small"
          type="button"
          disabled={offset + PER_PAGE >= total || loading}
          onClick={() => setOffset(offset + PER_PAGE)}
        >
          次へ
        </button>
      </div>

      <ConfirmModal
        open={Boolean(pendingDelete)}
        title="記憶を削除する"
        message={<p class="muted">この記憶は元に戻せない。削除する？</p>}
        confirmLabel="削除する"
        danger
        busy={busy}
        onCancel={() => setPendingDelete(null)}
        onConfirm={() => void doDelete()}
      />
    </div>
  );
}

function SearchPane({ persona }: { persona: string }) {
  const [q, setQ] = useState("");
  const [mode, setMode] = useState<"hybrid" | "semantic" | "keyword">("hybrid");
  const [rows, setRows] = useState<SearchResultItem[]>([]);
  const [note, setNote] = useState("語を入れて探す。");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const seqRef = useRef(0);
  const acRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setRows([]);
    setNote("語を入れて探す。");
    setErr("");
    setLoading(false);
    return () => {
      acRef.current?.abort();
      seqRef.current++;
    };
  }, [persona]);

  const run = async () => {
    const term = q.trim();
    if (!term) return;
    acRef.current?.abort();
    const ac = new AbortController();
    acRef.current = ac;
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    const res = await get<SearchResponse>(
      `/api/search/${encodeURIComponent(persona)}?q=${encodeURIComponent(term)}&limit=20&mode=${encodeURIComponent(mode)}`,
      ac.signal,
    );
    if (seq !== seqRef.current || ac.signal.aborted) return;
    setLoading(false);
    if (!res.ok) {
      setRows([]);
      setErr(`検索に失敗した: ${res.error}`);
      return;
    }
    const results = Array.isArray(res.data?.results) ? res.data.results : [];
    setRows(results);
    setNote(`${results.length} 件（${mode}）`);
  };

  return (
    <div>
      <div class="frow">
        <label>検索語</label>
        <div class="ctl">
          <input
            type="search"
            value={q}
            placeholder="語彙で探す（例: 模擬宇宙）"
            aria-label="検索語"
            onInput={(e) => setQ((e.currentTarget as HTMLInputElement).value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void run();
            }}
          />
          <select
            value={mode}
            aria-label="検索モード"
            onChange={(e) =>
              setMode((e.currentTarget as HTMLSelectElement).value as "hybrid" | "semantic" | "keyword")
            }
          >
            <option value="hybrid">hybrid</option>
            <option value="semantic">semantic</option>
            <option value="keyword">keyword</option>
          </select>
          <button class="btn" type="button" disabled={loading} onClick={() => void run()}>
            <Icon name="search" size={14} />
            探す
          </button>
        </div>
      </div>

      <p class="muted" style="font-size:11.5px">
        {loading ? "検索中…" : note}
      </p>
      {err ? <p class="err">{err}</p> : null}

      {loading ? (
        <div class="skeleton" style="height:56px" />
      ) : !rows.length ? (
        q.trim() && note !== "語を入れて探す。" ? (
          <div class="empty-state">当たらなかった。</div>
        ) : null
      ) : (
        <div class="memory-list">
          {rows.map((r, i) => {
            const m = r.memory || {};
            const open = () => inspectMemory(m);
            const meta = metaItems(m);
            return (
              <div
                key={String(m.key ?? i)}
                class="memory-row"
                role="button"
                tabIndex={0}
                onClick={open}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    open();
                  }
                }}
              >
                <div class="memory-content">{memoryTitle(m)}</div>
                <div class="memory-meta">
                  {meta.map((t, j) => (
                    <span key={j}>{t}</span>
                  ))}
                  <span class="mono data">score {Number(r.score ?? 0).toFixed(3)}</span>
                  {r.source ? <span class="badge cyan">{String(r.source)}</span> : null}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function ObservationsPane({ persona, refreshKey }: { persona: string; refreshKey: number }) {
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<Observation[]>([]);
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const seqRef = useRef(0);

  useEffect(() => {
    setPage(1);
  }, [persona]);

  useEffect(() => {
    let cancelled = false;
    const ac = new AbortController();
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    void get<ObservationsResponse>(
      `/api/observations/${encodeURIComponent(persona)}?page=${page}&per_page=${PER_PAGE}&sort=desc`,
      ac.signal,
    ).then((res) => {
      if (cancelled || seq !== seqRef.current) return;
      setLoading(false);
      if (!res.ok) {
        setErr(`取得に失敗した: ${res.error}`);
        setRows([]);
        return;
      }
      const list = Array.isArray(res.data?.memories)
        ? res.data.memories
        : Array.isArray(res.data?.observations)
          ? res.data.observations
          : [];
      setRows(list);
      setTotalPages(Math.max(1, Number(res.data?.total_pages ?? 1) || 1));
      setTotalCount(Number(res.data?.total_count ?? list.length) || list.length);
    });
    return () => {
      cancelled = true;
      ac.abort();
    };
  }, [persona, refreshKey, page]);

  return (
    <div>
      <p class="muted" style="font-size:11.5px">
        {`${totalCount} 件（${pageLabel(page, totalPages)}）`}
      </p>
      {err ? <p class="err">{err}</p> : null}
      {loading ? (
        <div class="stack">
          <div class="skeleton" style="height:56px" />
          <div class="skeleton" style="height:56px" />
        </div>
      ) : !rows.length ? (
        <div class="empty-state">観測の記録がまだ無い。</div>
      ) : (
        <div class="memory-list">
          {rows.map((o, i) => (
            <MemoryRow key={String(o.id ?? o.key ?? i)} item={o} />
          ))}
        </div>
      )}
      <div class="pagination">
        <button
          class="btn ghost small"
          type="button"
          disabled={page <= 1 || loading}
          onClick={() => setPage(Math.max(1, page - 1))}
        >
          前へ
        </button>
        <span>{pageLabel(page, totalPages)}</span>
        <button
          class="btn ghost small"
          type="button"
          disabled={page >= totalPages || loading}
          onClick={() => setPage(page + 1)}
        >
          次へ
        </button>
      </div>
    </div>
  );
}

function GraphPane({ persona, refreshKey }: { persona: string; refreshKey: number }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const mountedRef = useRef(true);
  useLayoutEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);
  const [nodes, setNodes] = useState<GraphNode[]>([]);
  const [edges, setEdges] = useState<IndexedEdge[]>([]);
  const [topTags, setTopTags] = useState<Array<[string, number]>>([]);
  const [counts, setCounts] = useState({ nodes: 0, edges: 0 });
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [flashNote, setFlashNote] = useState("");
  const [detail, setDetail] = useState<{ title: string; kind: string; lines: string[] } | null>(null);

  useEffect(() => {
    let cancelled = false;
    const ac = new AbortController();
    setLoading(true);
    setErr("");
    setFlashNote("");
    void get<GraphResponse>(`/api/graph/${encodeURIComponent(persona)}?limit=200`, ac.signal).then(
      (res) => {
        if (cancelled) return;
        setLoading(false);
        if (!res.ok) {
          setErr(`取得に失敗した: ${res.error}`);
          setNodes([]);
          setEdges([]);
          return;
        }
        const rawNodes = Array.isArray(res.data?.nodes) ? res.data.nodes : [];
        const rawEdges = Array.isArray(res.data?.edges) ? res.data.edges : [];
        const indexed = edgeIndex(rawNodes, rawEdges);
        const tagCounts = new Map<string, number>();
        for (const n of rawNodes) {
          for (const t of n?.tags || []) {
            const key = String(t);
            tagCounts.set(key, (tagCounts.get(key) || 0) + 1);
          }
        }
        setNodes(rawNodes);
        setEdges(indexed);
        setTopTags([...tagCounts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12));
        setCounts({
          nodes: Number(res.data?.node_count ?? rawNodes.length),
          edges: Number(res.data?.edge_count ?? rawEdges.length),
        });
      },
    );
    return () => {
      cancelled = true;
      ac.abort();
    };
  }, [persona, refreshKey]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !nodes.length) return;
    const g2d = canvas.getContext?.("2d");
    if (!g2d) {
      setErr("この環境では canvas が使えない");
      return;
    }

    let cancelled = false;
    const ac = new AbortController();
    const dpr = (typeof window !== "undefined" && window.devicePixelRatio) || 1;
    let W = canvas.clientWidth || 720;
    let H = canvas.clientHeight || 460;
    const nowMs = () =>
      typeof performance !== "undefined" && typeof performance.now === "function"
        ? performance.now()
        : Date.now();

    const buildLayout = (w: number, h: number): Position[] => {
      let pos = seedPositions(nodes, { width: w, height: h });
      const settle = Math.min(160, 40 + nodes.length * 2);
      let a = 1;
      for (let i = 0; i < settle; i++) {
        pos = stepLayout(pos, edges, { width: w, height: h, alpha: a });
        a *= 0.955;
      }
      return fitToCanvas(pos, { width: w, height: h });
    };

    const sizeCanvas = (w: number, h: number) => {
      W = w;
      H = h;
      canvas.width = Math.max(1, Math.round(W * dpr));
      canvas.height = Math.max(1, Math.round(H * dpr));
      g2d.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    sizeCanvas(W, H);
    let pos = buildLayout(W, H);

    const flashUntil = new Map<number, number>();
    let raf = 0;
    let stopped = false;
    let es: EventSource | null = null;

    const draw = () => {
      const now = nowMs();
      g2d.clearRect(0, 0, W, H);
      g2d.font = "10px sans-serif";
      g2d.textAlign = "center";
      g2d.textBaseline = "middle";
      for (const e of edges) {
        const a = pos[e.source];
        const b = pos[e.target];
        if (!a || !b) continue;
        g2d.strokeStyle = edgeColor({ type: e.type });
        g2d.lineWidth = edgeWidth({ type: e.type });
        g2d.beginPath();
        g2d.moveTo(a.x, a.y);
        g2d.lineTo(b.x, b.y);
        g2d.stroke();
        const label = edgeLabel({ type: e.type, relation: e.relation });
        if (label) {
          g2d.fillStyle = "rgba(200,190,255,0.75)";
          g2d.fillText(label, (a.x + b.x) / 2, (a.y + b.y) / 2);
        }
      }
      for (let i = 0; i < pos.length; i++) {
        const p = pos[i];
        const r = nodeRadius(nodes[i]);
        const lit = (flashUntil.get(i) || 0) > now;
        if (lit) {
          g2d.beginPath();
          g2d.arc(p.x, p.y, r + 6, 0, Math.PI * 2);
          g2d.fillStyle = "rgba(255,255,255,0.22)";
          g2d.fill();
        }
        g2d.beginPath();
        g2d.arc(p.x, p.y, r, 0, Math.PI * 2);
        g2d.fillStyle = lit ? "#ffffff" : nodeColor(nodes[i]);
        g2d.fill();
      }
    };

    const schedule = (fn: () => void): number =>
      typeof requestAnimationFrame === "function" ? requestAnimationFrame(fn) : 0;

    const tick = () => {
      if (stopped) return;
      draw();
      const flashing = [...flashUntil.values()].some((t) => t > nowMs());
      raf = flashing ? schedule(tick) : 0;
    };
    const wake = () => {
      if (!raf && !stopped) raf = schedule(tick);
    };

    draw();

    const at = new Map<string, number>();
    nodes.forEach((n, i) => at.set(n.key, i));

    const onClick = (ev: MouseEvent) => {
      const rect = canvas.getBoundingClientRect();
      const i = hitTest(pos, nodes, ev.clientX - rect.left, ev.clientY - rect.top);
      if (i < 0) return;
      const n = nodes[i];
      flashUntil.set(i, nowMs() + FLASH_MS);
      wake();
      if (n.kind === "entity") {
        const rels = edges
          .filter((e) => e.type === "ontology" && (e.source === i || e.target === i))
          .slice(0, 20);
        const endpoint = (idx: number) => String(nodes[idx]?.key || "").replace(/^ent:/, "");
        setDetail({
          title: String(n.label || n.key),
          kind: String(n.entity_type ?? "種類不明"),
          lines: rels.map(
            (e) => `${endpoint(e.source)} —${String(e.relation ?? "")}→ ${endpoint(e.target)}`,
          ),
        });
      } else {
        setDetail(null);
        inspectMemory({
          key: n.key,
          content: n.content,
          importance: n.importance,
          emotion: n.emotion,
          tags: n.tags,
        });
      }
    };
    canvas.addEventListener("click", onClick);

    let ro: ResizeObserver | null = null;
    const onResize = () => {
      const w = canvas.clientWidth || 720;
      const h = canvas.clientHeight || 460;
      if (w === W && h === H) return;
      sizeCanvas(w, h);
      pos = buildLayout(W, H);
      draw();
    };
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(onResize);
      ro.observe(canvas);
    }

    // 発火の購読。設定を読んでから EventSource を開く。離脱中は開かない（#16）。
    void (async () => {
      const cfg = await get<PersonaConfigResponse>(
        `/api/personas/${encodeURIComponent(persona)}/config`,
        ac.signal,
      );
      if (cancelled || ac.signal.aborted || !mountedRef.current || !canvas.isConnected) return;
      if (cfg.ok && cfg.data?.brain_graph_flash_enabled === false) {
        setFlashNote("発火の表示は設定で切られている");
        return;
      }
      try {
        const q = new URLSearchParams({ persona });
        const token = apiToken();
        if (token) q.set("token", token);
        es = new EventSource(`/api/memory/wiring/stream?${q.toString()}`);
        es.addEventListener("wiring", (msg) => {
          let ev: unknown;
          try {
            ev = JSON.parse(String((msg as MessageEvent).data));
          } catch {
            return;
          }
          let hit = false;
          for (const key of flashKeys(ev)) {
            const i = at.get(key);
            if (i === undefined) continue;
            flashUntil.set(i, nowMs() + FLASH_MS);
            hit = true;
          }
          if (hit) wake();
        });
      } catch {
        /* 購読できなくてもグラフは見える */
      }
    })();

    return () => {
      cancelled = true;
      ac.abort();
      stopped = true;
      ro?.disconnect();
      canvas.removeEventListener("click", onClick);
      if (raf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(raf);
      raf = 0;
      es?.close();
    };
  }, [nodes, edges, persona]);

  return (
    <div>
      <p class="muted" style="font-size:11.5px">
        {loading
          ? "読み込み中…"
          : `${counts.nodes} ノード / ${counts.edges} 辺。押すと本文が出る。書込みに合わせて光る。`}
        {flashNote ? `（${flashNote}）` : ""}
      </p>
      {err ? <p class="err">{err}</p> : null}

      {loading && !nodes.length ? (
        <div class="skeleton" style="height:320px" />
      ) : !nodes.length ? (
        !err ? (
          <div class="empty-state">記憶が溜まるとここに形が出る。</div>
        ) : null
      ) : (
        <>
          <div class="graph-bar">
            <div class="graph-legend">
              {topTags.map(([tag, n]) => (
                <span key={tag} class="badge">
                  {tag} {n}
                </span>
              ))}
            </div>
            <span class="badge astral">
              {counts.nodes} / {counts.edges}
            </span>
          </div>
          <div class="graph-wrap">
            <canvas ref={canvasRef} aria-label="記憶の関係グラフ">
              関係グラフ
            </canvas>
          </div>
          {detail ? (
            <div class="card graph-detail">
              <h3 style="margin-top:0">{detail.title}</h3>
              <p class="muted" style="font-size:11px">
                {detail.kind}
              </p>
              {detail.lines.length ? (
                <ul class="md-list">
                  {detail.lines.map((l, i) => (
                    <li key={i}>{l}</li>
                  ))}
                </ul>
              ) : (
                <p class="muted">関係は無い。</p>
              )}
            </div>
          ) : (
            <p class="muted graph-detail" style="font-size:11px">
              ノードを押すと本文が出る。
            </p>
          )}
        </>
      )}
    </div>
  );
}

function ContextPane({ persona }: { persona: string }) {
  const [slug, setSlug] = useState("");
  const [note, setNote] = useState("プロジェクト名を入れる。");
  const [data, setData] = useState<ProjectContext | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const seqRef = useRef(0);
  const acRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setData(null);
    setNote("プロジェクト名を入れる。");
    setErr("");
    setLoading(false);
    return () => {
      acRef.current?.abort();
      seqRef.current++;
    };
  }, [persona]);

  const run = async () => {
    const name = slug.trim();
    if (!name) return;
    acRef.current?.abort();
    const ac = new AbortController();
    acRef.current = ac;
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    setNote("読み込み中…");
    const res = await get<ProjectContext>(
      `/api/project/${encodeURIComponent(persona)}/${encodeURIComponent(name)}/context`,
      ac.signal,
    );
    if (seq !== seqRef.current || ac.signal.aborted) return;
    setLoading(false);
    if (!res.ok) {
      setData(null);
      setNote(`取得に失敗した: ${res.error}`);
      return;
    }
    setData(res.data);
    setNote(`${res.data?.tag || name} の集約`);
  };

  const listCard = (title: string, items: Array<MemoryItem | WikiPageSummary | string>) => (
    <section class="card" style="margin-top:10px">
      <h3 style="margin-top:0">{title}</h3>
      {items.length ? (
        <ul class="md-list">
          {items.map((it, i) => (
            <li key={i} class="wrap">
              {typeof it === "string"
                ? it
                : String(
                    (it as MemoryItem).content ??
                      (it as WikiPageSummary).title ??
                      (it as WikiPageSummary).slug ??
                      it,
                  ).slice(0, 200)}
            </li>
          ))}
        </ul>
      ) : (
        <p class="muted">無し。</p>
      )}
    </section>
  );

  const counts = data?.counts || {};

  return (
    <div>
      <div class="frow">
        <label>プロジェクト名</label>
        <div class="ctl">
          <input
            type="text"
            value={slug}
            placeholder="プロジェクト名（例: nous）"
            aria-label="プロジェクト名"
            onInput={(e) => setSlug((e.currentTarget as HTMLInputElement).value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void run();
            }}
          />
          <button class="btn" type="button" disabled={loading} onClick={() => void run()}>
            <Icon name="branch" size={14} />
            見る
          </button>
        </div>
      </div>
      <p class="muted" style="font-size:11.5px">
        {note}
      </p>
      {err ? <p class="err">{err}</p> : null}

      {data ? (
        <>
          <section class="card">
            <dl class="kv">
              <dt>記憶</dt>
              <dd>{String(counts.memories ?? 0)}</dd>
              <dt>決定</dt>
              <dd>{String(counts.decisions ?? 0)}</dd>
              <dt>未解決の問い</dt>
              <dd>{String(counts.open_questions ?? 0)}</dd>
              <dt>Wiki</dt>
              <dd>{String(counts.wiki ?? 0)}</dd>
            </dl>
          </section>
          {listCard("決定事項", data.decisions || [])}
          {listCard("未解決の問い", data.open_questions || [])}
          {listCard(
            "Wiki",
            (data.wiki || []).map((w) => String(w.title ?? w.slug ?? "")),
          )}
          {listCard("最近の記憶", data.timeline || [])}
        </>
      ) : null}
    </div>
  );
}

export function MemoryView() {
  const s = useStore();
  const persona = s.persona;
  const refreshKey = s.refreshKey;
  const [sub, setSub] = useState<SubTab>("stream");

  useEffect(() => {
    if (!s.persona) void ensurePersona();
  }, [s.persona, refreshKey]);

  return (
    <div class="view">
      <div class="view-head">
        <h1>記憶</h1>
        <span class="view-sub">{persona ? `${persona} の観測記録` : ""}</span>
        <span class="spacer" />
        <button class="btn ghost small" type="button" onClick={() => triggerRefresh()}>
          <Icon name="refresh" size={13} />
          再読込
        </button>
      </div>

      <div class="tabs" role="tablist" aria-label="記憶の見方">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            class={sub === t.id ? "tab-btn active" : "tab-btn"}
            aria-selected={sub === t.id}
            onClick={() => setSub(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {!persona ? (
        <div class="empty-state">ペルソナがまだ居ない。</div>
      ) : sub === "stream" ? (
        <StreamPane persona={persona} refreshKey={refreshKey} />
      ) : sub === "search" ? (
        <SearchPane persona={persona} />
      ) : sub === "observations" ? (
        <ObservationsPane persona={persona} refreshKey={refreshKey} />
      ) : sub === "graph" ? (
        <GraphPane persona={persona} refreshKey={refreshKey} />
      ) : (
        <ContextPane persona={persona} />
      )}
    </div>
  );
}

export default MemoryView;
