import { useEffect, useRef, useState } from "preact/hooks";
import { get, put } from "../api/client";
import type {
  SettingsApiResponse,
  WikiListResponse,
  WikiPageDetail,
  WikiPageSummary,
} from "../api/types";
import { Icon } from "../lib/icons";
import { extractToc, renderMarkdown } from "../lib/markdown";
import {
  CATEGORY_LABELS,
  CATEGORY_ORDER,
  formatUpdated,
  mainName,
} from "../lib/persona-meta";
import { ensurePersona, useStore } from "../state/store";

function categoryOf(p: { category?: string }): string {
  const c = String(p.category || "other");
  return (CATEGORY_ORDER as readonly string[]).includes(c) ? c : "other";
}

function normSlugs(v: unknown): string[] {
  if (!Array.isArray(v)) return [];
  const out: string[] = [];
  for (const x of v) {
    const s =
      typeof x === "string"
        ? x
        : x && typeof x === "object" && "slug" in x
          ? String((x as { slug: unknown }).slug)
          : "";
    if (s && !out.includes(s)) out.push(s);
  }
  return out;
}

function stripLeadingH1(raw: string, title: string): string {
  const lines = raw.split("\n");
  let i = 0;
  while (i < lines.length && !lines[i].trim()) i++;
  if (i < lines.length) {
    const m = /^#\s+(.+?)\s*$/.exec(lines[i].trim());
    if (m && m[1].trim() === title.trim()) lines.splice(i, 1);
  }
  return lines.join("\n");
}

function pageText(p: WikiPageSummary): string {
  return p.title || p.slug;
}

export function WikiView() {
  const s = useStore();
  const persona = s.persona;

  const [pages, setPages] = useState<WikiPageSummary[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listErr, setListErr] = useState("");
  const [query, setQuery] = useState("");

  const [activeSlug, setActiveSlug] = useState<string | null>(null);
  const [detail, setDetail] = useState<WikiPageDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailErr, setDetailErr] = useState("");

  const [journalEnabled, setJournalEnabled] = useState<boolean | null>(null);
  const [journalBusy, setJournalBusy] = useState(false);
  const [journalNote, setJournalNote] = useState<{ text: string; kind: "" | "err" | "ok" }>({
    text: "",
    kind: "",
  });

  const listCtrlRef = useRef<AbortController | null>(null);
  const detailCtrlRef = useRef<AbortController | null>(null);
  const detailSeqRef = useRef(0);

  useEffect(() => {
    if (!persona) void ensurePersona();
  }, [persona]);

  useEffect(() => {
    const ctrl = new AbortController();
    let cancelled = false;
    void (async () => {
      const r = await get<SettingsApiResponse>("/api/settings", ctrl.signal);
      if (cancelled || !r.ok) return;
      const v = r.data?.settings?.wiki?.journal_enabled?.value;
      if (typeof v === "boolean") setJournalEnabled(v);
    })();
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, []);

  useEffect(() => {
    if (!persona) {
      setPages([]);
      setListLoading(false);
      return;
    }
    listCtrlRef.current?.abort();
    detailCtrlRef.current?.abort();
    detailSeqRef.current++;
    const ctrl = new AbortController();
    listCtrlRef.current = ctrl;
    let cancelled = false;
    setPages([]);
    setActiveSlug(null);
    setDetail(null);
    setDetailErr("");
    setDetailLoading(false);
    setListErr("");
    setListLoading(true);
    void (async () => {
      const r = await get<WikiListResponse>(
        `/api/wiki/${encodeURIComponent(persona)}`,
        ctrl.signal,
      );
      if (cancelled || ctrl.signal.aborted) return;
      setListLoading(false);
      if (!r.ok) {
        setListErr(`Wiki の取得に失敗した: ${r.error}`);
        return;
      }
      setPages(Array.isArray(r.data?.pages) ? r.data.pages : []);
    })();
    return () => {
      cancelled = true;
      ctrl.abort();
    };
  }, [persona]);

  useEffect(
    () => () => {
      detailSeqRef.current++;
      detailCtrlRef.current?.abort();
    },
    [],
  );

  const open = (slug: string) => {
    if (!persona || !slug) return;
    detailCtrlRef.current?.abort();
    detailSeqRef.current++;
    const seq = detailSeqRef.current;
    const ctrl = new AbortController();
    detailCtrlRef.current = ctrl;
    setActiveSlug(slug);
    setDetail(null);
    setDetailErr("");
    setDetailLoading(true);
    void (async () => {
      const r = await get<WikiPageDetail>(
        `/api/wiki/${encodeURIComponent(persona)}/${encodeURIComponent(slug)}`,
        ctrl.signal,
      );
      if (seq !== detailSeqRef.current || ctrl.signal.aborted) return;
      setDetailLoading(false);
      if (!r.ok) {
        setDetailErr(`ページの取得に失敗した: ${r.error}`);
        return;
      }
      setDetail(r.data);
    })();
  };

  const toggleJournal = async () => {
    if (journalEnabled === null || journalBusy) return;
    const prev = journalEnabled;
    const next = !prev;
    setJournalEnabled(next);
    setJournalBusy(true);
    setJournalNote({ text: "保存中…", kind: "" });
    const r = await put("/api/settings", {
      category: "wiki",
      key: "journal_enabled",
      value: next,
    });
    setJournalBusy(false);
    if (!r.ok) {
      setJournalEnabled(prev);
      setJournalNote({ text: `日記設定の保存に失敗: ${r.error}`, kind: "err" });
      return;
    }
    setJournalNote({ text: "保存した", kind: "ok" });
  };

  const titleMap = new Map<string, string>();
  for (const p of pages) titleMap.set(p.slug, pageText(p));
  if (detail && activeSlug) titleMap.set(activeSlug, detail.title || activeSlug);
  const titleFor = (slug: string) => titleMap.get(slug) || slug;

  const q = query.trim().toLowerCase();
  const filtered = pages.filter((p) => {
    if (!q) return true;
    return (
      String(p.title || "").toLowerCase().includes(q) || p.slug.toLowerCase().includes(q)
    );
  });

  const pageTitle = detail?.title || (activeSlug ? titleFor(activeSlug) : activeSlug) || "";
  const rawSource = detail
    ? detail.content ?? detail.body ?? JSON.stringify(detail, null, 2)
    : "";
  const raw = detail ? stripLeadingH1(rawSource, pageTitle) : "";
  const toc = detail
    ? extractToc(raw).filter((t) => t.level >= 2 && t.level <= 3)
    : [];
  const links = detail ? normSlugs(detail.links) : [];
  const backlinks = detail ? normSlugs(detail.backlinks) : [];
  const sources = detail && Array.isArray(detail.sources) ? detail.sources : [];

  return (
    <section class="view">
      <div class="view-head">
        <h1>Wiki</h1>
        <p class="view-sub">
          {persona ? `${mainName(persona)} が読んでいるページ` : "ペルソナを待っている…"}
        </p>
      </div>

      <div class="wiki-layout">
        <aside class="wiki-side">
          <div class="card tight">
            <label class="row" style="gap:6px;font-size:11.5px">
              <input
                type="checkbox"
                checked={journalEnabled === true}
                disabled={journalEnabled === null || journalBusy}
                onChange={() => void toggleJournal()}
              />
              <span>日記を自動でWikiに編む</span>
            </label>
            {journalNote.text ? (
              <p
                class={journalNote.kind === "err" ? "err" : journalNote.kind === "ok" ? "ok" : "muted"}
                style="font-size:10.5px;margin:4px 0 0"
              >
                {journalNote.text}
              </p>
            ) : null}
          </div>

          <label class="field" style="margin-top:10px">
            <span>ページを検索</span>
            <div class="row" style="gap:4px">
              <Icon name="search" size={13} />
              <input
                type="search"
                value={query}
                placeholder="タイトル / slug"
                onInput={(e) => setQuery((e.currentTarget as HTMLInputElement).value)}
              />
            </div>
          </label>

          {listLoading ? (
            <div class="stack">
              <div class="skeleton" style="height:18px" />
              <div class="skeleton" style="height:18px" />
              <div class="skeleton" style="height:18px" />
            </div>
          ) : listErr ? (
            <p class="err">{listErr}</p>
          ) : !pages.length ? (
            <div class="empty-state">まだページが無い。</div>
          ) : !filtered.length ? (
            <p class="muted" style="font-size:11.5px">
              見つからない。
            </p>
          ) : (
            CATEGORY_ORDER.map((cat) => {
              const items = filtered.filter((p) => categoryOf(p) === cat);
              if (!items.length) return null;
              return (
                <div key={cat} class="stack gap-4" style="margin-top:10px">
                  <div class="muted" style="font-size:10px;letter-spacing:.08em;text-transform:uppercase">
                    {CATEGORY_LABELS[cat] || cat}
                  </div>
                  {items.map((p) => (
                    <button
                      key={p.slug}
                      type="button"
                      class={`wiki-page-btn${activeSlug === p.slug ? " active" : ""}`}
                      onClick={() => open(p.slug)}
                    >
                      <span class="wrap">{pageText(p)}</span>
                    </button>
                  ))}
                </div>
              );
            })
          )}
        </aside>

        <article class="card wiki-article">
          {!activeSlug ? (
            <div class="empty-state">左からページを選ぶ。</div>
          ) : detailLoading ? (
            <div class="stack">
              <div class="skeleton" style="height:30px;width:50%" />
              <div class="skeleton" style="height:14px;width:70%" />
              <div class="skeleton" style="height:220px" />
            </div>
          ) : detailErr ? (
            <p class="err">{detailErr}</p>
          ) : detail ? (
            <>
              <div class="wiki-meta">
                {detail.updated ? <span>更新 {formatUpdated(detail.updated)}</span> : null}
                <span>{CATEGORY_LABELS[categoryOf(detail)] || categoryOf(detail)}</span>
                {detail.project ? <span>プロジェクト: {String(detail.project)}</span> : null}
                <span>出典 {sources.length}件</span>
                <span class="mono">{detail.slug || activeSlug}</span>
              </div>

              {toc.length >= 2 ? (
                <details class="toc" open>
                  <summary>目次</summary>
                  {toc.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      class={t.level === 3 ? "lvl-3" : ""}
                      onClick={() => {
                        const el = document.getElementById(t.id);
                        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
                      }}
                    >
                      {t.text}
                    </button>
                  ))}
                </details>
              ) : null}

              {renderMarkdown(raw, { onWikiLink: open, titleFor })}

              {sources.length ? (
                <details class="wiki-sources">
                  <summary>出典 {sources.length}件</summary>
                  <ul>
                    {sources.map((src, i) => (
                      <li key={`${i}-${String(src)}`}>
                        <span class="wrap">{String(src)}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}

              {links.length ? (
                <div class="stack gap-4">
                  <span class="muted" style="font-size:10.5px">
                    関連ページ
                  </span>
                  <div class="chips">
                    {links.map((slug) => (
                      <button key={slug} type="button" class="chip" onClick={() => open(slug)}>
                        {titleFor(slug)}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}

              {backlinks.length ? (
                <div class="stack gap-4">
                  <span class="muted" style="font-size:10.5px">
                    このページを参照
                  </span>
                  <div class="chips">
                    {backlinks.map((slug) => (
                      <button key={slug} type="button" class="chip" onClick={() => open(slug)}>
                        {titleFor(slug)}
                      </button>
                    ))}
                  </div>
                </div>
              ) : null}
            </>
          ) : (
            <div class="empty-state">ページを読めなかった。</div>
          )}
        </article>
      </div>
    </section>
  );
}

export default WikiView;
