/* Nous WebUI next — 改訂21。器と5タブ。
 *
 * 旧 `static/`（28,443行）は S8 で削除済み。こちらが `/` で配信される本番の画面で、
 * 画面の状態は state オブジェクト1つに閉じる。フレームワークは使わない:
 * DOM をそのまま組むほうが、既存の DOM 直書き API と噛み合う。
 */
export const state = {
  persona: null,
  personas: [],
  // /api/personas の roles / models（topbar のペルソナ切替が名前と役割を出すのに使う）
  personaRoles: {},
  personaModels: {},
  personaNames: {},
  personaFaces: {},
  tab: "agents",
  project: null,
  dialogs: new Map(),
};

/** ペルソナ切替の単一入口。別人へ跨ぐときは会話セッションを main に戻す。 */
export function switchPersona(id, { resetSession = true } = {}) {
  if (!id) return false;
  const changed = state.persona !== id;
  state.persona = id;
  try { localStorage.setItem("nousPersona", id); } catch { /* 保存不可でも切替は続ける */ }
  if (changed && resetSession) state.session = "main";
  const host = document.getElementById("app");
  if (host) host.dataset.persona = id;
  window.dispatchEvent(new CustomEvent("nous:persona", { detail: { id, changed } }));
  return changed;
}

// ---- 通信。失敗は例外にせず {ok:false} を返し、画面側で出す ----
// strict モード（general.api_key 設定時）では Authorization が要る。鍵は
// localStorage → URL の ?token= の順で取る（旧 static/core/auth.js と同じ）。
const KEY = "nousApiKey";

export function apiToken() {
  try {
    const saved = (localStorage.getItem(KEY) || "").trim();
    if (saved) return saved;
  } catch {}
  try {
    const m = /[?&]token=([^&#]+)/.exec(location.search || "");
    if (!m) return "";
    const t = decodeURIComponent(m[1]).trim();
    // 保存できたら URL からは外す（履歴・Referer に残さない）。
    try {
      localStorage.setItem(KEY, t);
      const u = new URL(location.href);
      u.searchParams.delete("token");
      history.replaceState(history.state, "", u.pathname + u.search + u.hash);
    } catch {}
    return t;
  } catch {
    return "";
  }
}

/* エラー本文から人が読む文字列を取り出す。本文の形は1つ（kanban #218）:
   {error:{code,message}, detail:"..."}。detail は v5 までの互換ミラー。 */
function errText(body) {
  if (!body) return "";
  const e = body.error;
  if (e && typeof e === "object") return e.message || "";
  return e || body.detail || "";
}

/** 保存済みの鍵を捨てる。
 *
 * 鍵がローテートされると localStorage に古い鍵が残り、URL の `?token=` を
 * 読まないまま 401 を送り続ける（実際に踏んだ: `?token=` を付けても
 * `{"detail":"Invalid API key"}` のままで、localStorage を手で消すまで復帰しない）。
 * 旧画面は `static/core/auth.js:121` で同じことをしていた。
 */
export function clearToken() {
  try {
    localStorage.removeItem(KEY);
  } catch {}
}

async function api(path, init, _retried = false) {
  try {
    const token = apiToken();
    const res = await fetch(path, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.body && { "Content-Type": "application/json" }),
        ...(token && { Authorization: `Bearer ${token}` }),
        ...init?.headers,
      },
    });
    const text = await res.text();
    const data = text ? JSON.parse(text) : null;
    if (res.status === 401) {
      // 鍵が古い。捨てて、もう一度だけ送り直す。
      // 捨てるだけだとその画面はエラーのまま止まり、利用者が再読込するまで戻らない
      // （実測: 鍵を捨てても `一覧の取得に失敗した: Invalid API key` が残った）。
      // 捨てた後は `apiToken()` が URL の `?token=` を拾うので、新しい鍵で通る。
      clearToken();
      if (!_retried && apiToken()) return api(path, init, true);
    }
    if (!res.ok) return { ok: false, status: res.status, error: errText(data) || res.statusText };
    return { ok: true, data };
  } catch (err) {
    return { ok: false, status: 0, error: err.message };
  }
}

export const get = (path) => api(path);
export const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body ?? {}) });
export const put = (path, body) => api(path, { method: "PUT", body: JSON.stringify(body ?? {}) });
export const del = (path) => api(path, { method: "DELETE" });

/** multipart の投稿。`api()` は JSON 固定なので、添付のときだけここを通す。
 *  認証は `api()` と同じく localStorage のトークンを使う。 */
export async function upload(path, file, field = "file") {
  try {
    const token = apiToken();
    const form = new FormData();
    form.append(field, file);
    const res = await fetch(path, {
      method: "POST",
      headers: { Accept: "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
      body: form,
    });
    const text = await res.text();
    const data = text ? JSON.parse(text) : null;
    if (!res.ok) return { ok: false, status: res.status, error: errText(data) || res.statusText };
    return { ok: true, data };
  } catch (err) {
    return { ok: false, status: 0, error: err.message };
  }
}

export function savedPersona() {
  try { return localStorage.getItem("nousPersona") || ""; } catch { return ""; }
}

// タブを直接開くと state.persona/personas が空（エージェントタブ経由でしか埋まらない）。
// 先頭のペルソナにフォールバックする。無ければ null。
export async function ensurePersona() {
  // persona が data-persona で埋まっていても一覧は取りに行く（左列の agent-mini が空になる）。
  if (!state.personas.length) {
    const list = await get("/api/personas");
    if (list.ok) {
      state.personas = list.data.personas || [];
      state.personaRoles = list.data.roles || {};
      state.personaModels = list.data.models || {};
      state.personaNames = list.data.names || {};
      state.personaFaces = list.data.faces || {};
    }
  }
  // 保存済みペルソナが消えていたら一覧の先頭に戻す（一覧は文字列配列か {id} 配列の両方がある）
  const ids = state.personas.map((p) => (typeof p === "string" ? p : p?.id));
  if (state.persona && ids.length && !ids.includes(state.persona)) state.persona = null;
  if (state.persona) return state.persona;
  const first = state.personas[0];
  state.persona = (typeof first === "string" ? first : first?.id) || null;
  return state.persona;
}

// ---- DOM ----
export function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return n;
}

export function skeleton(rows = 3) {
  return el("div", { class: "glass" }, Array.from({ length: rows }, () => el("div", { class: "sk" })));
}

export function empty(text) {
  return el("div", { class: "empty" }, text);
}

/** 画面の地の空状態。見出し・サブの下に置くので、枠の無い裸の文字は出さない（#255）。
 *  リストの中の空状態は empty() のまま（.card の中に .card を作らない）。 */
export function emptyCard(text) {
  return el("div", { class: "card empty" }, el("p", { class: "muted" }, text));
}

// 画面全体を差し替える唯一の関数。各タブは root を丸ごと置き換えてよい。
export function render(root, ...kids) {
  root.replaceChildren(...kids.flat().filter((k) => k != null && k !== false));
}

// タブ内で state を変えたときの再描画要求。hash が変わらない遷移（同じタブ内の
// ペルソナ切替など）では hashchange が飛ばないので、明示的に知らせる。
export function refresh() {
  window.dispatchEvent(new Event("nous:refresh"));
}
