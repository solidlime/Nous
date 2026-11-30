;(function() {
var N = window.Nous;

/* =================================================================
   STATE
   ================================================================= */
const PER_PAGE = 20;

/* v4/B6: dashCache はセクション別。各ローダは自分が必要とするキーだけ埋める
   （overview=KPI/recent, items=inventory, images=portrait+generated）。
   全量 1 本前提のままだと memories/inventory が空になる。 */
function emptyDashCache() {
  return { overview: null, items: null, images: null };
}

const S = {
  persona: null,
  tab: localStorage.getItem("mmcp-tab") || "overview",
  charts: {},
  mem: { page: 1, tag: "", q: "", perPage: PER_PAGE },
  statusPoll: null,
  dashCache: emptyDashCache(),
  initTime: Date.now(),
};
window.S = S;

/* =================================================================
   CORE — Import from modules (replaces legacy global definitions)
   ================================================================= */
var C = window.Nous.Core;
var safeSetHTML = C.safeSetHTML;

/* 複数モジュールで共有する UI の閾値・上限（core/ は別レーンなのでここに置く） */
const UI = {
  SCROLL_BOTTOM_PX: 100,     // これを超えたら「最下部付近」とみなして追従する
  PROMPT_PREVIEW_CHARS: 80,  // 画像プロンプトのプレビュー切り詰め
  SEARCH_LIMIT: 20,          // /api/search の取得件数
};
C.UI = UI;

function truncatePrompt(text) {
  return text.length > UI.PROMPT_PREVIEW_CHARS
    ? text.substring(0, UI.PROMPT_PREVIEW_CHARS) + "..."
    : text;
}
C.truncatePrompt = truncatePrompt;

/* #93: shared guidance for the no-persona path (init + loadTab) */
const NO_PERSONA_MSG = "ペルソナがありません。右上の ＋ から作成してください。";

function renderNoPersona(tab) {
  /* #93: use skeleton.js's [id$="-content"] convention. No -content child
     (chat/wiki/activity/timeline manage their own DOM) → leave the panel
     alone; replacing its root would destroy it even after a persona is
     created. */
  var c = N.Components.skeleton.panelContentEl(tab);
  if (!c) return;
  safeSetHTML(c, N.Components.skeleton.emptyState("user-plus", NO_PERSONA_MSG));
  N.Core.refreshIcons();
}

/* Persona storage helpers — write to both keys for backward compatibility */
function getStoredPersona() {
  return localStorage.getItem("mmcp-persona");
}

function setStoredPersona(persona) {
  localStorage.setItem("mmcp-persona", persona);
  localStorage.setItem("selected_persona", persona);
}


/* =================================================================
   SKELETON LOADING
   ================================================================= */
function showSkeleton(tabId) {
  N.Components.skeleton.show(tabId);
}

/* =================================================================
   TAB SWITCHING
   ================================================================= */
function switchTab(tab) {
  /* #93: tabs live on the nav — anything else (stale localStorage id,
   deleted tab) falls back to overview instead of a blank main area. */
  var allBtns = Array.from(document.querySelectorAll(".tab-btn"));
  var target = allBtns.find(function (b) { return b.dataset.tab === tab; });
  if (!target) {
    tab = "overview";
    target = allBtns.find(function (b) { return b.dataset.tab === tab; });
  }
  /* S5 (#184): a parent tab owns no panel — its first child stands in. The
     loop (not one hop) because nesting is data, not a fixed depth. */
  var hops = 0;
  while (target && target.dataset.firstChild && hops++ < 8) {
    tab = target.dataset.firstChild;
    target = allBtns.find(function (b) { return b.dataset.tab === tab; });
  }
  /* The panel that turns on is the top-level one; the child only picks the
     `.sub-panel` inside it. A sub-tab button knows its owner via DOM. */
  var ownerPanel = target ? target.closest(".parent-panel") : null;
  var ownerId = ownerPanel ? ownerPanel.id.replace(/^tab-/, "") : tab;
  S.tab = tab;
  S.tabOwner = ownerId;
  localStorage.setItem("mmcp-tab", tab);
  /* Two buttons stay lit: the leaf the user picked and the parent tab that
     owns it. Both are rendered "active" server-side, so this mirrors SSR. */
  allBtns.forEach((b) => {
    const isActive = b.dataset.tab === tab || b.dataset.tab === ownerId;
    b.classList.toggle("active", isActive);
    b.setAttribute("aria-selected", isActive);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    const isTarget = p.id === "tab-" + ownerId;
    p.classList.toggle("active", isTarget);
    // Skip animation on subsequent tab switches
    if (isTarget && S._tabSwitchCount > 0) {
      p.classList.add("no-first-anim");
    } else if (isTarget) {
      p.classList.remove("no-first-anim");
    }
  });
  document.querySelectorAll(".sub-panel").forEach((p) => {
    p.classList.toggle("active", p.id === "tab-" + tab);
  });
  /* S5 (#184): sub-tabs share one scroll container. Without this the pane
     keeps the previous view's scrollTop and the new view opens halfway down
     (a parent tab inherits that from whichever child was showing). */
  var scroller = document.querySelector(".main-content");
  if (scroller) scroller.scrollTop = 0;
  S._tabSwitchCount = (S._tabSwitchCount || 0) + 1;
  showSkeleton(tab);
  loadTab(tab);
  // Lucide.createIcons() skips already-rendered <i> tags, so this is safe to call broadly
  setTimeout(() => {
    N.Core.refreshIcons();
  }, 100);
}
N.Core.switchTab = switchTab;
/* #93 — TAB_LOADERS is gone: tab wiring (loader path / args / skeleton
   behaviour) lives on each nav button as data-* attributes emitted from
   dashboard.py's tabs list, the single source of truth. */
function resolvePathFn(path) {
  var obj = window;
  var parts = path.split(".");
  for (var i = 0; i < parts.length; i++) {
    obj = obj[parts[i]];
    if (!obj) return null;
  }
  return typeof obj === "function" ? obj : null;
}
/* Run a tab loader with its data-loader-args (fn is already resolved). */
function callLoader(tab, btn, fn) {
  /* #93: loaderArgs is a complete JSON array emitted by dashboard.py —
     guard anyway so a bad value can't kill the switch after
     showSkeleton() already ran. */
  var args;
  try {
    args = btn.dataset.loaderArgs ? JSON.parse(btn.dataset.loaderArgs) : [];
  } catch (e) {
    /* #93: args parsing runs after showSkeleton(), so this cannot change
       skeleton behavior — the warn exists because falling back to [] would
       otherwise let the loader run silently with wrong arguments
       (e.g. activity keeps its stale feed on reset=false). */
    console.warn("bad data-loader-args:", tab, e);
    args = [];
  }
  fn.apply(null, args);
}

function loadTab(tab) {
  /* #93: no persona yet (defensive path — the server usually redirects to the
     setup page): draw guidance instead of leaving showSkeleton()'s
     skeleton up forever. */
  if (!S.persona && tab !== "settings") {
    renderNoPersona(tab);
    return;
  }
  var btn = Array.from(document.querySelectorAll(".tab-btn")).find(function(b) { return b.dataset.tab === tab; }) || null;
  var path = btn && btn.dataset.loader ? btn.dataset.loader : "";
  var fn = path ? resolvePathFn(path) : null;
  if (fn) {
    callLoader(tab, btn, fn);
    return;
  }
  if (!path) {
    console.warn("[loadTab] loader not found for tab:", tab);
    return;
  }
  /* v4: a tab's sources are not in the document any more — they arrive on the
     first visit (static/core/ready.js). Resolve the loader path again once
     they land, then run it. */
  return C.loadTabScripts(tab).then(function() {
    var late = resolvePathFn(path);
    if (late) callLoader(tab, btn, late);
    else console.warn("[loadTab] loader not found for tab:", tab);
  });
}


/* =================================================================
   PAGE CLEANUP (beforeunload)
   ================================================================= */
window.addEventListener("beforeunload", function cleanupBeforeUnload() {
  if (C.disconnectSSE) C.disconnectSSE();
  else if (C._sse) {
    C._sse.close();
    C._sse = null;
  }
});

/* =================================================================
   INITIALIZATION
   ================================================================= */
async function init() {
  // Initialize centralized store
  if (window.Nous && window.Nous.Core && window.Nous.Core.store) {
    window.Nous.Core.store.init({
      persona: null,
      tab: localStorage.getItem("mmcp-tab") || "overview",
      charts: {},
      mem: { page: 1, tag: "", q: "", perPage: PER_PAGE },
      statusPoll: null,
      dashCache: emptyDashCache(),
      initTime: Date.now(),
    });
    // Bridge: bi-directional sync — S reads/writes go through store
    window.Nous.Core.store.syncFrom(S);
  }

  // Theme
  C.applyTheme();

  // Load personas
  try {
    const data = await C.api("/api/personas");
    const personas = data.personas || [];
    const sel = document.getElementById("persona-select");
    safeSetHTML(sel, "");
    if (personas.length === 0) {
      /* #93: do NOT return here — init's remaining wiring (create-persona
         button, modal bindings, tab clicks, keyboard nav) must still run. */
      safeSetHTML(sel, '<option value="">No personas found</option>');
      renderNoPersona("overview");
    } else {
    personas.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p;
      opt.textContent = p;
      sel.appendChild(opt);
    });
    // Select persona: localStorage > first available
    const savedPersona = getStoredPersona();
    let _target = null;
    if (
      savedPersona &&
      personas.some((p) => (p.id || p) === savedPersona)
    ) {
      _target = savedPersona;
    } else {
      _target = personas[0]?.id || personas[0];
    }
    S.persona = _target;
    sel.value = _target;
    syncDeleteBtn();
    C.connectSSE(_target);
    switchTab(S.tab);
    } // personas.length > 0
  } catch (e) {
    C.toast("Failed to load personas: " + e.message, "error");
  }

  // Event: Persona change
  document.getElementById("persona-select").onchange = (e) => {
    S.persona = e.target.value;
    setStoredPersona(e.target.value);
    C.connectSSE(e.target.value);
    syncDeleteBtn();
    S.dashCache = emptyDashCache();
    // Reset pagination/search without losing extended properties from memories.js
    Object.assign(S.mem, {
      page: 1,
      tag: "",
      q: "",
      perPage: PER_PAGE,
      selectMode: false,
      advOpen: false,
      dateFrom: "",
      dateTo: "",
      searchTags: [],
      emotion: "",
    });
    if (S.mem.selected instanceof Set) S.mem.selected.clear();
    loadTab(S.tab);
  };

  // Event: Tab switch
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

   // Persona delete button — show only when a real persona is selected
  function syncDeleteBtn() {
    var btn = document.getElementById('delete-persona-btn');
    var sel = document.getElementById('persona-select');
    if (btn && sel) {
      btn.style.display = (sel.value && sel.value !== 'None') ? '' : 'none';
    }
  }

   // Event: Theme toggle
  document.getElementById("dark-toggle").onclick = C.toggleTheme;

    // Event: Create persona (replaces inline onclick from base.py)
  document.getElementById("create-persona-btn").onclick = openCreatePersonaModal;

  // Event: Persona modal bindings (static DOM in base.py — bind once)
  var personaModal = document.getElementById('create-persona-modal');
  if (personaModal) {
    // Close on overlay click
    personaModal.addEventListener('click', function(e) {
      if (e.target === personaModal) closeCreatePersonaModal();
    });
    // Submit handler (replaces inline onsubmit)
    var personaForm = document.getElementById("create-persona-form");
    if (personaForm) personaForm.onsubmit = submitCreatePersona;
    // Cancel button (replaces inline onclick)
    var personaCancel = document.getElementById("create-persona-cancel");
    if (personaCancel) personaCancel.onclick = closeCreatePersonaModal;
  }

  // Event: Delete persona (replaces inline onclick from base.py)
  document.getElementById("delete-persona-btn").onclick = deleteCurrentPersona;

  // Event: Close memory modal on backdrop click (replaces inline onclick from base.py)
  document.getElementById("mem-modal-overlay").addEventListener("click", function(e) {
    if (e.target === this) {
      if (typeof N.Features.Memories.closeMemModal === "function") {
        N.Features.Memories.closeMemModal();
      }
    }
  });

  // Event delegation: .empty-state-cta buttons (dynamically created via safeSetHTML)
  document.getElementById("main-content").addEventListener("click", function(e) {
    var btn = e.target.closest(".empty-state-cta");
    if (btn && btn.dataset.tab) {
      e.preventDefault();
      switchTab(btn.dataset.tab);
    }
  });

  // ── Hamburger menu (mobile) ──
  function buildHamburgerMenu() {
    var existing = document.getElementById("hamburger-btn");
    if (existing) return; // already built

    var headerControls = document.querySelector(".header-controls");
    if (!headerControls) return;

    // Hamburger button
    var hamBtn = document.createElement("button");
    hamBtn.id = "hamburger-btn";
    hamBtn.className = "glass-btn hamburger-btn";
    hamBtn.setAttribute("aria-label", "Toggle navigation");
    hamBtn.setAttribute("aria-expanded", "false");
    hamBtn.setAttribute("role", "button");
    hamBtn.setAttribute("tabindex", "0");
    safeSetHTML(hamBtn, '<i data-lucide="menu"></i>');
    headerControls.insertBefore(hamBtn, headerControls.firstChild);

    // Backdrop
    var backdrop = document.createElement("div");
    backdrop.id = "nav-backdrop";
    backdrop.className = "nav-backdrop";

    // Drawer
    var drawer = document.createElement("nav");
    drawer.id = "nav-drawer";
    drawer.className = "nav-drawer";
    drawer.setAttribute("role", "navigation");
    drawer.setAttribute("aria-label", "Mobile navigation");

    var drawerHeader = document.createElement("div");
    drawerHeader.className = "nav-drawer-header";
    safeSetHTML(drawerHeader, '<span style="font-weight:600;font-size:1rem;color:var(--text-primary)"><i data-lucide="layout-dashboard"></i> Pages</span>' +
      '<button id="nav-drawer-close" class="glass-btn" style="padding:6px 10px;min-height:44px;min-width:44px" aria-label="Close navigation"><i data-lucide="x"></i></button>');
    drawer.appendChild(drawerHeader);

    // Build menu items from existing tab buttons
    var tabBtns = document.querySelectorAll(".tab-btn");
    var menuList = document.createElement("div");
    menuList.className = "nav-drawer-items";
    tabBtns.forEach(function(btn) {
      var item = document.createElement("button");
      item.className = "nav-drawer-item";
      item.setAttribute("data-tab", btn.dataset.tab);
      item.setAttribute("role", "menuitem");
      item.textContent = btn.textContent.trim();
      item.addEventListener("click", function() {
        switchTab(btn.dataset.tab);
        closeNavDrawer();
      });
      menuList.appendChild(item);
    });
    drawer.appendChild(menuList);
    document.body.appendChild(backdrop);
    document.body.appendChild(drawer);

    // Open / close
    hamBtn.addEventListener("click", openNavDrawer);
    hamBtn.addEventListener("keydown", function(e) {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openNavDrawer();
      }
    });
    // Guard: drawerHeader is sanitized HTML — the close button may be
    // absent when DOMPurify is unavailable (textContent fallback).
    var navCloseBtn = document.getElementById("nav-drawer-close");
    if (navCloseBtn) navCloseBtn.addEventListener("click", closeNavDrawer);
    backdrop.addEventListener("click", closeNavDrawer);

    function openNavDrawer() {
      backdrop.classList.add("visible");
      drawer.classList.add("open");
      hamBtn.setAttribute("aria-expanded", "true");
      document.body.style.overflow = "hidden";
      setTimeout(function() {
        var navCloseFocus = document.getElementById("nav-drawer-close");
        if (navCloseFocus) navCloseFocus.focus();
      }, 100);
    }

    function closeNavDrawer() {
      backdrop.classList.remove("visible");
      drawer.classList.remove("open");
      hamBtn.setAttribute("aria-expanded", "false");
      document.body.style.overflow = "";
      hamBtn.focus();
    }

    N.Core._closeNavDrawer = closeNavDrawer;

    // Escape closes drawer
    document.addEventListener("keydown", function _drawerEsc(e) {
      if (e.key === "Escape" && drawer.classList.contains("open")) {
        closeNavDrawer();
      }
    });
  }
  buildHamburgerMenu();

  // Global API error handler — toast with retry
  window.addEventListener("api:error", function _handleApiError(e) {
    var d = e.detail;
    if (!d) return;
    var known = C.toastAction || null;
        if (typeof known === "function") {
      known(d.message || "API error", "error", "再試行", function() {
        N.Core.api.rawFetch(d.path).then(function(r) {
          if (r.ok) { C.toast("再試行成功", "success"); }
        }).catch(function() {});
      });
    } else {
      C.toast(d.message || "API error", "error");
    }
  });

  // Keyboard: tab navigation
  document.addEventListener("keydown", (e) => {
    if (e.isComposing) return; // IME入力中はタブ切替無効
    if (e.altKey && ((e.key >= "1" && e.key <= "9") || e.key === "0")) {
      e.preventDefault();
      // #93: tab order comes from the nav itself — the tabs list in
      // dashboard.py is the single source of truth, no local copy.
      const tabs = Array.from(
        document.querySelectorAll(".tab-btn"),
        (b) => b.dataset.tab
      );
      const idx = e.key === "0" ? tabs.length - 1 : parseInt(e.key) - 1;
      if (idx >= 0 && idx < tabs.length) switchTab(tabs[idx]);
    }

    // Arrow key tab navigation (Left / Right)
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const tabBtns = document.querySelectorAll('.tab-btn[role="tab"]');
      let currentIdx = -1;
      tabBtns.forEach((btn, i) => {
        if (btn === document.activeElement) currentIdx = i;
      });
      if (currentIdx === -1) return;
      e.preventDefault();
      const nextIdx = e.key === "ArrowRight"
        ? (currentIdx + 1) % tabBtns.length
        : (currentIdx - 1 + tabBtns.length) % tabBtns.length;
      tabBtns[nextIdx].focus();
      switchTab(tabBtns[nextIdx].dataset.tab);
    }
  });

  // ⌘K / Ctrl+K → focus the quick command bar; Enter jumps to Chat.
  document.addEventListener("keydown", (e) => {
    if (e.isComposing) return;
    if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "k") return;
    var cmdInput = document.getElementById("md-cmdbar-input");
    if (!cmdInput) return;
    e.preventDefault();
    cmdInput.focus();
  });
  var cmdBarInput = document.getElementById("md-cmdbar-input");
  if (cmdBarInput) {
    cmdBarInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.isComposing) return;
      e.preventDefault();
      switchTab("chat");
      cmdBarInput.blur();
    });
  }
}

/* =================================================================
   STAGGERED CARD ANIMATION
   ================================================================= */
/* animateCards exported as N.Core.animateCards for settings-form.js */
function animateCards(container) {
  if (!container || !container.isConnected) return;
  /* Cancel any in-flight animation on this container before restarting */
  var pending = animateCards._timers && animateCards._timers.get(container);
  if (pending) pending.forEach(function (t) { clearTimeout(t); });
  var timers = [];
  const cards = container.querySelectorAll(".glass");
  cards.forEach(function (card, i) {
    card.style.opacity = "0";
    card.style.transform = "translateY(16px)";
    timers.push(setTimeout(function () {
      /* Skip if container was hidden/removed mid-animation */
      if (!container.isConnected || container.offsetParent === null && container.style.display === "none") return;
      card.style.transition = "opacity 0.4s ease, transform 0.4s ease";
      card.style.opacity = "1";
      card.style.transform = "translateY(0)";
    }, i * 60));
  });
  if (!animateCards._timers) animateCards._timers = new WeakMap();
  animateCards._timers.set(container, timers);
}
N.Core.animateCards = animateCards;

/* =================================================================
   KEYBOARD SHORTCUTS (Ctrl+F / Escape / ? help)
   ================================================================= */
document.addEventListener("keydown", function (e) {
  if ((e.ctrlKey || e.metaKey) && e.key === "f") {
    var searchInput = document.querySelector(
      ".tab-panel.active input[data-search]",
    );
    if (!searchInput)
      searchInput = document.querySelector(
        '.tab-panel.active input[type="text"][placeholder*="earch"]',
      );
    if (searchInput) {
      e.preventDefault();
      searchInput.focus();
    }
  }
});

/* Keyboard shortcut help overlay — toggle with ? key */
function toggleShortcutHelp() {
  var existing = document.getElementById("shortcut-help-overlay");
  if (existing) {
    existing.remove();
    return;
  }
  var overlay = document.createElement("div");
  overlay.id = "shortcut-help-overlay";
  overlay.className = "shortcut-help-overlay";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-label", "Keyboard Shortcuts");
  safeSetHTML(overlay,
    '<div class="shortcut-help-modal">' +
    '<div class="shortcut-help-header">' +
    '<span>⌨ Keyboard Shortcuts</span>' +
    '<button class="shortcut-help-close" id="shortcut-help-close-btn" aria-label="Close shortcuts"><i data-lucide="x"></i></button>' +
    "</div>" +
    '<div class="shortcut-help-body">' +
    "<table>" +
    "<tr><td><kbd>Alt+1</kbd>–<kbd>9</kbd></td><td>Switch tabs (order = nav)</td></tr>" +
    "<tr><td><kbd>Alt+0</kbd></td><td>Switch to the last tab</td></tr>" +
    "<tr><td><kbd>Ctrl+F</kbd> / <kbd>⌘F</kbd></td><td>Focus search input</td></tr>" +
    "<tr><td><kbd>Esc</kbd></td><td>Close modals / panels</td></tr>" +
    "<tr><td><kbd>?</kbd></td><td>Toggle this help</td></tr>" +
    "</table>" +
    "</div></div>");
  document.body.appendChild(overlay);
  document.getElementById("shortcut-help-close-btn").onclick = function() {
    toggleShortcutHelp();
  };
  requestAnimationFrame(function () {
    overlay.classList.add("show");
    overlay.querySelector(".shortcut-help-close").focus();
  });
  N.Core.refreshIcons();
}

/* Global ? key listener for shortcut help */
document.addEventListener("keydown", function (e) {
  /* ? or Shift+/ on US/JP keyboards */
  if (e.key === "?" || (e.key === "/" && e.shiftKey)) {
    /* Don't trigger when focused on input/textarea */
    var tag = document.activeElement && document.activeElement.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    e.preventDefault();
    toggleShortcutHelp();
  }
});
/* Close shortcut help on Escape */
document.addEventListener("keydown", function (e) {
  if (e.key === "Escape") {
    var overlay = document.getElementById("shortcut-help-overlay");
    if (overlay && overlay.classList.contains("show")) {
      e.preventDefault();
      toggleShortcutHelp();
    }
  }
});

/* =================================================================
   ARIA LABELS ON LOAD
   ================================================================= */
document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll(".tab-btn").forEach(function (btn) {
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-label", btn.textContent.trim());
    btn.title = btn.textContent.trim();
    btn.setAttribute("tabindex", "0");
  });
  document.querySelectorAll(".tab-panel").forEach(function (tab) {
    tab.setAttribute("role", "tabpanel");
  });
  var tablist = document.querySelector(".tab-bar");
  if (tablist) tablist.setAttribute("role", "tablist");
});

// Boot — defer-safe: wait for all deferred scripts to load
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init);
} else {
  init();
}

/* =================================================================
   CREATE PERSONA MODAL — static DOM (sections/base.py), opened via
   the .active class toggle (parity with ov-modal-overlay modals).
   ================================================================= */
function openCreatePersonaModal() {
  var modal = document.getElementById('create-persona-modal');
  if (!modal) return;
  modal.classList.add('active');
  setTimeout(function() {
    var input = document.getElementById('new-persona-name');
    if (input) input.focus();
  }, 100);
}

function closeCreatePersonaModal() {
  var modal = document.getElementById('create-persona-modal');
  if (modal) modal.classList.remove('active');
}

function submitCreatePersona(e) {
  e.preventDefault();
  var nameInput = document.getElementById('new-persona-name');
  var name = nameInput.value.trim();
  if (!name) return false;
  C.api('/api/personas', {method: 'POST', body: JSON.stringify({name: name})}).then(function() {
    closeCreatePersonaModal();
    var sel = document.getElementById('persona-select');
    var exists = Array.from(sel.options).some(function(o) { return o.value === name; });
    if (!exists) {
      var opt = document.createElement('option');
      opt.value = name;
      opt.textContent = name;
      sel.appendChild(opt);
    }
    sel.value = name;
    sel.dispatchEvent(new Event('change', {bubbles: true}));
    C.toast('Persona "' + name + '" created.', 'success');
  }).catch(function(err) {
    C.toast('Failed: ' + err.message, 'error');
  });
  return false;
}

function deleteCurrentPersona() {
  var sel = document.getElementById('persona-select');
  var name = sel.value;
  if (!name || name === 'None') return;
  if (!confirm('Delete persona "' + name + '"? This cannot be undone.')) return;
  C.api('/api/personas/' + encodeURIComponent(name), {method: 'DELETE'}).then(function() {
    var opt = sel.querySelector('option[value="' + name.replace(/"/g, '\\"') + '"]');
    if (opt) opt.remove();
    var first = sel.options[0];
    if (first) { sel.value = first.value; sel.dispatchEvent(new Event('change', {bubbles: true})); }
    C.toast('Persona "' + name + '" deleted.', 'success');
  }).catch(function(err) {
    C.toast('Delete failed: ' + err.message, 'error');
  });
}

// Escape key closes persona modal
document.addEventListener('keydown', function(e) {
  if (e.key === 'Escape') {
    var modal = document.getElementById('create-persona-modal');
    if (modal && modal.classList.contains('active')) closeCreatePersonaModal();
  }
});
})();
