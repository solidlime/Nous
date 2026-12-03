/* =================================================================
   API HELPER
   ================================================================= */
;(function(N) {

/* Error text from a response body. The body has one shape (kanban #218):
   {error: {code, message}, detail: "..."}. `detail` is the deprecated string
   mirror kept until v5; prefer error.message and fall back to it. */
N.Core.errText = function errText(body) {
  if (!body) return "";
  var e = body.error;
  if (e && typeof e === "object") return e.message || "";
  return e || body.detail || "";
};

N.Core.api = async function api(path, opts) {
  opts = opts || {};
  /* Default 30s timeout unless caller passes its own signal */
  var signal = opts.signal;
  if (!signal && typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
    try { signal = AbortSignal.timeout(30000); } catch (_) { signal = undefined; }
  }
  try {
    var method = (opts.method || "GET").toUpperCase();
    var headers = Object.assign({}, opts.headers || {});
    /* GET/HEAD carry no body — a JSON Content-Type is meaningless there and
       can trip strict CORS preflight / proxy handling. */
    if (method !== "GET" && method !== "HEAD" &&
        !headers["Content-Type"] && !headers["content-type"]) {
      headers["Content-Type"] = "application/json";
    }
    var resp = await fetch(path, {
      headers: headers,
      method: opts.method,
      body: opts.body,
      signal: signal,
    });
    if (!resp.ok) {
      var err = await resp.json().catch(function() { return { error: resp.statusText }; });
      /* Error body has one shape (kanban #218): error.message carries the text.
         detail is the deprecated string mirror kept until v5. */
      var msg = N.Core.errText(err);
      var httpErr = new Error(msg || resp.statusText);
      /* Tag the HTTP status so callers can special-case expected states
         (e.g. 409 turn-already-running) without parsing the message. */
      httpErr.status = resp.status;
      throw httpErr;
    }
    /* JSON guard: only parse as JSON when the server says it is JSON */
    var ctype = "";
    try { ctype = resp.headers ? (resp.headers.get("content-type") || "") : ""; } catch (_) {}
    if (ctype && ctype.indexOf("application/json") === -1) {
      var text = await resp.text();
      throw new Error("Expected JSON, got " + (ctype.split(";")[0] || "unknown") + ": " + String(text).slice(0, 120));
    }
    return await resp.json();
  } catch (e) {
    /* suppressErrorToast は「この失敗は想定内」の表明（背景 404 / エンジン断等）。
       その場合は devtool への console.error も出さない。 */
    if (!opts.suppressErrorToast) console.error("API error:", path, e);
    /* Cancel/timeout aborts are not user-facing failures — skip the global
       hook + api:error toast so navigation/timeout races don't flash a toast. */
    if (e && (e.name === "AbortError" || e.name === "TimeoutError")) {
      throw e;
    }
    var detail = { path: path, message: e.message, error: e };
    /* Callers may opt out of the global toast for expected failures
       (e.g. a background lookup of a memory key that no longer exists). */
    if (!opts.suppressErrorToast) {
      /* Global hook */
      if (typeof N.Core.api._onError === "function") {
        N.Core.api._onError(detail);
      }
      /* Dispatch custom event for loose coupling */
      try {
        window.dispatchEvent(new CustomEvent("api:error", { detail: detail }));
      } catch (_) {}
    }
    throw e;
  }
};

/* Default error hook */
N.Core.api._onError = null;

/* Thin fetch surface for calls that cannot use api(): streaming bodies,
   FormData uploads, non-JSON responses (#106). Header injection only —
   resp.ok checks, JSON parsing and the api:error dispatch stay with the
   caller (their UX is bespoke by design). Authorization is added by the
   global auth.js fetch wrap, not here. Centralized so future auth changes
   (e.g. cookie migration) touch one function, not four raw fetches. */
N.Core.api.rawFetch = function rawFetch(path, opts) {
  opts = opts || {};
  var headers = Object.assign({}, opts.headers || {});
  var method = (opts.method || "GET").toUpperCase();
  /* Unlike api() (which injects on every non-GET/HEAD), rawFetch types only
     string bodies — streaming/blob/null bodies pass through untouched. */
  if (method !== "GET" && method !== "HEAD" && typeof opts.body === "string" &&
      !headers["Content-Type"] && !headers["content-type"]) {
    headers["Content-Type"] = "application/json";
  }
  /* Forwards exactly headers / method / body / signal — nothing else. */
  return fetch(path, {
    headers: headers,
    method: opts.method,
    body: opts.body,
    signal: opts.signal,
  });
};

})(window.Nous);
