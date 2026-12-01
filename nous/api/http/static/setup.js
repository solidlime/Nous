/* 初回セットアップ画面（ペルソナ0件のとき）の作成フォーム。
 *
 * 以前はインライン <script> と onsubmit= で書かれていたが、CSP が
 * script-src 'self'（'unsafe-inline' なし）なのでブラウザが両方とも拒否し、
 * ボタンを押しても何も起きなかった（カード#193）。
 */
(function () {
  "use strict";

  if (typeof lucide !== "undefined") lucide.createIcons();

  var form = document.getElementById("setup-form");
  if (!form) return;

  form.addEventListener("submit", async function (e) {
    e.preventDefault();
    var name = document.getElementById("persona-name").value.trim();
    var errEl = document.getElementById("error-msg");
    var btn = document.getElementById("create-btn");
    if (!name) return;

    btn.disabled = true;
    btn.textContent = "Creating...";
    var ctrl = new AbortController();
    var timer = setTimeout(function () {
      ctrl.abort();
    }, 60000);
    try {
      var res = await fetch("/api/personas", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name }),
        signal: ctrl.signal,
      });
      clearTimeout(timer);
      var data = await res.json();
      if (!res.ok) {
        errEl.textContent = data.error || "Failed to create persona";
        errEl.style.display = "block";
        btn.disabled = false;
        btn.textContent = "Create Persona";
        return;
      }
      // 名前は input の pattern で縛ってあるが、DOM 経由の改変に備えて再検証してから遷移する。
      if (!/^[a-zA-Z0-9_-]{1,50}$/.test(name)) {
        errEl.textContent = "Invalid persona name";
        errEl.style.display = "block";
        btn.disabled = false;
        btn.textContent = "Create Persona";
        return;
      }
      window.location.href = "/dashboard/" + encodeURIComponent(name);
    } catch (err) {
      clearTimeout(timer);
      errEl.textContent =
        err.name === "AbortError"
          ? "Request timed out (60s). Is Qdrant running?"
          : "Network error: " + err.message;
      errEl.style.display = "block";
      btn.disabled = false;
      btn.textContent = "Create Persona";
    }
  });
})();
