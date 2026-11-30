/* =================================================================
   CONFIRM / ALERT MODALS
   ================================================================= */
;(function(N) {
"use strict";
var safeSetHTML = N.Core.safeSetHTML;

N.Core.showConfirm = function showConfirm(message, onConfirm, onCancel) {
  // Promise-based: showConfirm(msg) returns Promise<boolean>
  if (typeof onConfirm !== "function") {
    return new Promise(function(resolve) {
      N.Core.showConfirm(message, function() { resolve(true); }, function() { resolve(false); });
    });
  }
  var triggerEl = document.activeElement;
  var overlay = document.createElement("div");
  overlay.className = "confirm-overlay";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  safeSetHTML(overlay,
    '<div class="confirm-modal">' +
    '<h3 id="confirm-title">確認</h3>' +
    "<p>" +
    N.Core.esc(message).replace(/\n/g, "<br>") +
    "</p>" +
    '<div class="confirm-modal-actions">' +
    '<button class="glass-btn" id="confirm-cancel-btn">キャンセル</button>' +
    '<button class="glass-btn glass-btn-danger" id="confirm-ok-btn">OK</button>' +
    "</div></div>");
  overlay.setAttribute("aria-labelledby", "confirm-title");
  document.body.appendChild(overlay);
  requestAnimationFrame(function() { overlay.classList.add("show"); });

  var okBtn = document.getElementById("confirm-ok-btn");
  if (okBtn) okBtn.focus();

  function cleanup() {
    overlay.classList.remove("show");
    setTimeout(function() { overlay.remove(); }, 220);
    if (triggerEl && triggerEl.focus) triggerEl.focus();
  }
  okBtn.onclick = function() {
    cleanup();
    if (onConfirm) onConfirm();
  };
  document.getElementById("confirm-cancel-btn").onclick = function() {
    cleanup();
    if (onCancel) onCancel();
  };
  overlay.addEventListener("click", function(e) {
    if (e.target === overlay) { cleanup(); if (onCancel) onCancel(); }
  });
  overlay.addEventListener("keydown", function(e) {
    if (e.key === "Escape") { e.stopPropagation(); cleanup(); if (onCancel) onCancel(); return; }
    if (e.key === "Tab") {
      var focusable = overlay.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
      if (focusable.length === 0) return;
      var first = focusable[0];
      var last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  });
};

N.Core.showAlert = function showAlert(message) {
  var triggerEl = document.activeElement;
  var overlay = document.createElement("div");
  overlay.className = "confirm-overlay";
  overlay.setAttribute("role", "alertdialog");
  overlay.setAttribute("aria-modal", "true");
  safeSetHTML(overlay,
    '<div class="confirm-modal">' +
    '<h3 id="alert-title">通知</h3>' +
    "<p>" +
    N.Core.esc(message).replace(/\n/g, "<br>") +
    "</p>" +
    '<div class="confirm-modal-actions">' +
    '<button class="glass-btn glass-btn-success" id="alert-ok-btn">OK</button>' +
    "</div></div>");
  overlay.setAttribute("aria-labelledby", "alert-title");
  document.body.appendChild(overlay);
  requestAnimationFrame(function() { overlay.classList.add("show"); });
  var okBtn = document.getElementById("alert-ok-btn");
  if (okBtn) okBtn.focus();
  function cleanup() {
    overlay.classList.remove("show");
    setTimeout(function() { overlay.remove(); }, 220);
    if (triggerEl && triggerEl.focus) triggerEl.focus();
  }
  okBtn.onclick = cleanup;
  overlay.addEventListener("click", function(e) { if (e.target === overlay) cleanup(); });
  overlay.addEventListener("keydown", function(e) {
    if (e.key === "Escape") { e.stopPropagation(); cleanup(); }
    if (e.key === "Tab") { e.preventDefault(); okBtn.focus(); }
  });
};


/* -----------------------------------------------------------------
   showDialog — extension_ui_request (select / confirm / input / editor)
   Resolves {value} | {confirmed} | {cancelled:true}. Same DOM shape as
   showConfirm so no CSS is needed.
   ------------------------------------------------------------------ */
N.Core.showDialog = function showDialog(opts) {
  opts = opts || {};
  return new Promise(function(resolve) {
    var triggerEl = document.activeElement;
    var method = opts.method;
    if (method !== "confirm" && method !== "input" && method !== "editor") method = "select";
    var overlay = document.createElement("div");
    overlay.className = "confirm-overlay";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    var html = '<div class="confirm-modal">' +
      '<h3 id="dialog-title">' + N.Core.esc(opts.title || "質問") + "</h3>" +
      "<p>" + N.Core.esc(opts.message || "").replace(/\n/g, "<br>") + "</p>";
    if (method === "select") {
      html += '<div class="confirm-modal-actions dialog-options">';
      (opts.options || []).forEach(function(opt, i) {
        // ask_user_question embeds "1. " in the option text — the number
        // lives in the button chrome (data-value keeps the original).
        var label = String(opt).replace(/^\s*\d+[.)]\s*/, "");
        html += '<button class="glass-btn dialog-option" data-idx="' + i +
          '" data-value="' + N.Core.esc(opt) + '">' + N.Core.esc(label) + "</button>";
      });
      html += "</div>";
    } else if (method === "editor") {
      html += '<textarea class="glass-textarea" id="dialog-field" rows="8"></textarea>';
    } else if (method === "input") {
      html += '<input class="glass-input" id="dialog-field" type="text">';
    }
    html += '<div class="confirm-modal-actions">';
    if (method === "confirm") {
      html += '<button class="glass-btn glass-btn-danger" id="dialog-no-btn">いいえ</button>' +
        '<button class="glass-btn" id="dialog-ok-btn">OK</button>';
    } else {
      html += '<button class="glass-btn" id="dialog-cancel-btn">キャンセル</button>';
      if (method !== "select") html += '<button class="glass-btn" id="dialog-ok-btn">OK</button>';
    }
    html += "</div></div>";
    safeSetHTML(overlay, html);
    overlay.setAttribute("aria-labelledby", "dialog-title");
    document.body.appendChild(overlay);
    requestAnimationFrame(function() { overlay.classList.add("show"); });

    var optsWrap = overlay.querySelector(".dialog-options");
    if (optsWrap) optsWrap.style.flexWrap = "wrap";
    var field = overlay.querySelector("#dialog-field");
    if (field) {
      field.placeholder = opts.placeholder || "";
      field.value = opts.prefill || "";
    }
    var first = overlay.querySelector(".dialog-option, #dialog-field, #dialog-ok-btn");
    if (first) first.focus();

    var settled = false;
    function cleanup() {
      if (settled) return;
      settled = true;
      overlay.classList.remove("show");
      setTimeout(function() { overlay.remove(); }, 220);
      if (triggerEl && triggerEl.focus) triggerEl.focus();
    }
    function finish(result) {
      cleanup();
      resolve(result);
    }
    function cancel() { finish({ cancelled: true }); }

    Array.prototype.forEach.call(overlay.querySelectorAll(".dialog-option"), function(btn) {
      btn.onclick = function() { finish({ value: (opts.options || [])[Number(btn.dataset.idx)] }); };
    });
    var okBtn = overlay.querySelector("#dialog-ok-btn");
    if (okBtn) okBtn.onclick = function() {
      if (method === "confirm") finish({ confirmed: true });
      else finish({ value: field ? field.value : "" });
    };
    var noBtn = overlay.querySelector("#dialog-no-btn");
    if (noBtn) noBtn.onclick = function() { finish({ confirmed: false }); };
    var cancelBtn = overlay.querySelector("#dialog-cancel-btn");
    if (cancelBtn) cancelBtn.onclick = cancel;

    overlay.addEventListener("click", function(e) {
      if (e.target === overlay) cancel();
    });
    overlay.addEventListener("keydown", function(e) {
      if (e.key === "Escape") { e.stopPropagation(); cancel(); return; }
      if (e.key === "Enter" && field) {
        // Enter submits a single line input; a textarea needs Ctrl/Cmd+Enter.
        var textarea = method === "editor";
        if (!textarea || e.ctrlKey || e.metaKey) {
          e.preventDefault();
          if (okBtn) okBtn.onclick();
          return;
        }
      }
      if (e.key === "Tab") {
        var focusable = overlay.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
        if (focusable.length === 0) return;
        var f = focusable[0];
        var l = focusable[focusable.length - 1];
        if (e.shiftKey && document.activeElement === f) { e.preventDefault(); l.focus(); }
        else if (!e.shiftKey && document.activeElement === l) { e.preventDefault(); f.focus(); }
      }
    });
  });
};

/* N.Components.modal alias */
N.Components.modal = {
  confirm: N.Core.showConfirm,
  alert: N.Core.showAlert,
  showConfirm: N.Core.showConfirm,
  showAlert: N.Core.showAlert,
};
})(window.Nous);
