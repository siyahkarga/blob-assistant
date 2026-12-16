/* Blob Assistant — Local-First WebApp & Mobile PWA Controller (v3 Pro UI) */

const state = {
  auth: null,
  personas: [],
  activePersonaId: "ass",
  activeView: "chat",
  activeSettingsTab: "general",
  contacts: [],
  selectedContactId: null,
  drafts: [],
  system: null,
  aiPoweredOn: true,
  editingPersonaId: "ass",
  ws: null,
  streamingMsgEl: null,
  lastUserTurnEl: null,
  pendingApproval: null,
  pendingPinTarget: null,
  mediaRecorder: null,
  audioChunks: [],
  pendingAttachments: [],
  uploadingCount: 0,
  dragDepth: 0,
  toolLogs: [],
  logsPanelOpen: false,
  unreadLogs: 0,
  logFileHint: "",
  projects: [],
  expandedProjects: {},
  sessionsByPersona: {},
  activeSessionByPersona: {},
  activeProjectId: null,
  lastWorkspaceByPersona: {},
  defaultProjectsDir: "~/Documents/BlobAssistant/projects",
  editingProjectMdId: null,
  effort: localStorage.getItem("my_assistant_effort") || "medium",
  permissionMode: localStorage.getItem("my_assistant_perm") || "auto",
  harnessMode: localStorage.getItem("my_assistant_harness") || "auto",
  pendingQuestions: [],
  pendingWatchers: [],
  watcherTickTimer: null,
  proactiveConfig: { enabled: false, idle_minutes: 8, watch_processes: true },
  activeProactiveNudge: null,
  turnNodes: [],
  minimapRaf: null,
  ctxMenuSession: null,
  ctxMenuRowEl: null,
  showArchived: false,
  contextStats: null,
  workbenchTab: "logs",
  termCwd: "",
  termHistory: [],
  termHistIdx: -1,
  browserState: null,
  browserWheelTimer: null,
  slashActiveIdx: 0,
  slashMatches: [],
  isChatBusy: false,
  activeChatReqId: null,
  restAbortCtrl: null,
  liveWorkExpanded: false,
  liveWorkStartedAt: 0,
  liveWorkTimer: null,
  liveWorkSteps: [],
  liveWorkThinking: "",
  liveWorkTokens: 0,
  liveWorkPhase: "working",
  liveSubagents: {},
  runningSessions: {},
  waitingSessions: {},
  unseenErrorSessions: new Set(),
  fsRootsData: null,
  fsCurrentPath: "",
  fsParentPath: null,
  fsAllDirs: [],
  fsSelectedPath: "",
  fsCurrentDisk: null,
  npMode: "auto",
  npAutoPath: "",
  npShowAllRecent: false,
  npShowHidden: false,
  npCrumbMenuOpen: false,
  projAutoNamed: true,
  sidebarCollapsed: localStorage.getItem("my_assistant_sidebar_collapsed") === "1",
  sidebarSearch: "",
  sidebarSearchMatches: { projects: 0, agents: 0 },
  sidebarFilterOpen: false,
  sidebarFilter: {
    date: "all",
    dateFrom: "",
    dateTo: "",
    sources: [],
    pinned: false,
    active: false,
    archived: false,
    existingFolder: false,
    sort: "newest",
    view: "grouped",
  },
  sidebarFlatLimit: 60,
  pinnedCollapsed: localStorage.getItem("my_assistant_pinned_collapsed") === "1",
  archivedCollapsed: localStorage.getItem("my_assistant_archived_collapsed") !== "0",
  termInfo: { user: "user", host: "localhost", os: "linux", home: "", cwd: "~" },
  termInfoLoaded: false,
  projCtxMenuProject: null,
  projCtxMenuRowEl: null,
  changingFolderProjectId: null,
  chatPromptHistory: (() => {
    try { return JSON.parse(localStorage.getItem("my_assistant_prompt_history") || "[]") || []; }
    catch (_) { return []; }
  })(),
  chatPromptHistIdx: -1,
  chatPromptDraft: "",
  mediaSourceFilter: "all",
  mediaTypeFilter: "all",
  mediaViewMode: localStorage.getItem("my_assistant_media_view") || "grid",
  mediaZoomPx: parseInt(localStorage.getItem("my_assistant_media_zoom") || "132", 10) || 132,
  mediaItems: [],
  selectedMediaIds: new Set(),
  queuedMessages: [],
  queueCollapsed: false,
  modelPickerTab: "local",
  remoteProviders: [],
  expandedRemoteProvider: null,
  editingKeyProvider: null,
  remoteModelFilter: "",
  wsHasConnectedOnce: false,
  browserResizeTimer: null,
  lastBrowserResizeKey: "",
  lastBrowserTabsKey: "",
  pendingSecretReq: null,
};

const $ = (id) => document.getElementById(id);

/* ── Reusable Minimalist SVG Icons ────────────────────────────── */

const SVG = {
  send: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>`,
  stop: `<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><rect x="5" y="5" width="14" height="14" rx="2.5"/></svg>`,
  copy: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`,
  check: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`,
  edit: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>`,
  speaker: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>`,
  stopSq: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/></svg>`,
  folder: `<svg class="proj-folder-svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`,
  chevRight: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>`,
  chevDown: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>`,
};

async function api(url, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (opts.body && !(opts.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(url, { credentials: "same-origin", ...opts, headers });
  if (res.status === 401) {
    showAuthOverlay();
    throw new Error("Unauthorized");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `HTTP ${res.status}`);
    err.status = res.status;
    err.detail = data.detail;
    throw err;
  }
  return data;
}

async function copyText(txt) {
  try {
    await navigator.clipboard.writeText(txt);
  } catch (_) {
    const ta = document.createElement("textarea");
    ta.value = txt;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
}

/* ── Pro Unified Toast & Modal Dialogs (Zero ugly native alert/confirm/prompt) */

function uiToast(message, type = "info", durationMs = 3600) {
  const stack = $("ui-toast-stack");
  if (!stack) return;
  const icons = { info: "ℹ️", success: "✅", warn: "⚠️", error: "❌" };
  const item = document.createElement("div");
  item.className = `toast-item ${type}`;
  item.innerHTML = `<span>${icons[type] || "ℹ️"}</span><span style="flex:1;white-space:pre-wrap;">${escapeHtml(message)}</span>`;
  const dismiss = () => {
    item.style.opacity = "0";
    item.style.transform = "translateY(6px)";
    item.style.transition = "opacity 0.15s ease, transform 0.15s ease";
    setTimeout(() => item.remove(), 160);
  };
  item.onclick = dismiss;
  stack.appendChild(item);
  setTimeout(dismiss, durationMs);
}

/* Popups open where you clicked, on top of the app as it is: no dark, blurred veil over everything (that looked as if
   the program had closed or broken). A popup opened by a click sits next to that spot; one that opens by itself
   (an approval, a sign-in) sits in the middle with only a light shade behind it. The lock screen and the "stopped"
   screen keep their full cover on purpose. */
const _lastPoint = { x: 0, y: 0, t: 0 };
// The popup appears on top of the button you pressed (a menu's Delete too), centred on it
const _MENU_SEL = ".ctx-menu, .ct-menu, .popover-panel, .np-crumb-menu, [role='menu']";
const _menuOpen = () => [...document.querySelectorAll(_MENU_SEL)].some((m) => m.offsetParent !== null);
document.addEventListener("pointerdown", (e) => {
  _lastPoint.x = e.clientX; _lastPoint.y = e.clientY; _lastPoint.t = Date.now();
}, true);
document.addEventListener("keydown", (e) => {
  if (_menuOpen()) { _lastPoint.t = Date.now(); return; } // a menu's letter shortcut (D = delete …): where the menu was opened
  if (e.key !== "Enter" && e.key !== " ") return;
  const el = document.activeElement;
  if (!el || el === document.body) return;
  const r = el.getBoundingClientRect();
  _lastPoint.x = r.left + r.width / 2; _lastPoint.y = r.bottom - 4; _lastPoint.t = Date.now();
}, true);
const _FULL_COVER = new Set(["auth-overlay", "shutdown-done", "lightbox-modal"]);
const _popupResize = typeof ResizeObserver === "function" ? new ResizeObserver((entries) => {
  for (const en of entries) {
    const ov = en.target.parentElement;
    if (ov && ov.classList.contains("anchored") && !ov.classList.contains("hidden") && ov.isConnected) _clampPopup(ov);
  }
}) : null;

function _popupCard(ov) {
  return [...ov.children].find((c) => !c.classList.contains("hidden")) || null;
}
function _clampPopup(ov) {
  const card = _popupCard(ov);
  if (!card) return;
  const ax = Number(ov.dataset.ax), ay = Number(ov.dataset.ay);
  const vw = window.innerWidth, vh = window.innerHeight, m = 12;
  const r = card.getBoundingClientRect();
  // Use unscaled offset dimensions so popupNear's initial scale(0.96) cannot under-measure and clip the right edge!
  const w = Math.max(card.offsetWidth || 0, Math.ceil(r.width || 0));
  const h = Math.max(card.offsetHeight || 0, Math.ceil(r.height || 0));
  if (!w || !h) return;
  if (w > vw - 2 * m || h > vh - 2 * m) {
    // Too big to sit beside the button: keep it in the middle (still without the dark veil)
    ov.classList.remove("anchored");
    ov.classList.add("light");
    card.style.left = card.style.top = "";
    return;
  }
  // Centred on the spot you pressed, so it sits right where the button was (the confirm button itself lands
  // away from the pointer, so a double click cannot confirm by accident)
  let left = ax - w / 2;
  let top = ay - h / 2;
  left = Math.max(m, Math.min(left, vw - w - m));
  top = Math.max(m, Math.min(top, vh - h - m));
  card.style.left = `${Math.round(left)}px`;
  card.style.top = `${Math.round(top)}px`;
  card.style.transformOrigin = `${Math.round(ax - left)}px ${Math.round(ay - top)}px`;
}
function _placePopup(ov) {
  if (_FULL_COVER.has(ov.id)) return;
  const card = _popupCard(ov);
  ov.classList.remove("anchored", "light");
  if (card) { card.style.left = card.style.top = ""; }
  if (!card) return;
  const fromClick = Date.now() - _lastPoint.t < 1500;
  if (!fromClick) { ov.classList.add("light"); return; }
  ov.dataset.ax = String(_lastPoint.x);
  ov.dataset.ay = String(_lastPoint.y);
  ov.classList.add("anchored");
  _clampPopup(ov);
  requestAnimationFrame(() => { if (ov.isConnected && ov.classList.contains("anchored")) _clampPopup(ov); });
  if (_popupResize) _popupResize.observe(card);
}
// Popups that must be answered (an agent asking for approval, a password or PIN) do not close on a click beside them
const _NO_DISMISS = new Set(["auth-overlay", "shutdown-done", "approval-modal", "secret-prompt-modal", "pin-modal"]);
const _CLOSE_BTN = "#new-proj-close-btn, #project-md-close, #shutdown-cancel-x, #sig-close, .qa-x, .grp-cancel, .cp-close, .sub-cancel, #lightbox-close, [data-popup-close], button[id$='-close'], button[id$='-cancel']";
function _watchPopup(ov) {
  if (ov.__popupWatched) return;
  ov.__popupWatched = true;
  // The app stays visible behind a popup, so a click beside it closes it (like Cancel) instead of doing nothing
  ov.addEventListener("click", (e) => {
    if (e.target !== ov || _NO_DISMISS.has(ov.id) || ov.onclick) return;
    const btn = ov.querySelector(_CLOSE_BTN);
    if (btn) btn.click();
  });
  new MutationObserver((muts) => {
    for (const m of muts) {
      const was = (m.oldValue || "").split(/\s+/).includes("hidden");
      if (was && !ov.classList.contains("hidden")) _placePopup(ov);
    }
  }).observe(ov, { attributes: true, attributeFilter: ["class"], attributeOldValue: true });
  if (!ov.classList.contains("hidden")) _placePopup(ov);
}
function _initPopups() {
  document.querySelectorAll("body > .overlay").forEach(_watchPopup);
  new MutationObserver((muts) => {
    for (const m of muts) for (const n of m.addedNodes) {
      if (n.nodeType === 1 && n.classList.contains("overlay")) _watchPopup(n);
    }
  }).observe(document.body, { childList: true });
  window.addEventListener("resize", () => {
    document.querySelectorAll("body > .overlay.anchored:not(.hidden)").forEach(_clampPopup);
  });
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", _initPopups);
else _initPopups();

function uiDialog({ title = "", message = "", icon = "ℹ️", danger = false, confirmText = null, cancelText = null, fields = null }) {
  return new Promise((resolve) => {
    const modal = $("ui-dialog-modal");
    const iconEl = $("ui-dialog-icon");
    const titleEl = $("ui-dialog-title");
    const msgEl = $("ui-dialog-msg");
    const fieldsEl = $("ui-dialog-fields");
    const okBtn = $("ui-dialog-ok");
    const cancelBtn = $("ui-dialog-cancel");
    if (!modal || !okBtn || !cancelBtn) { resolve(null); return; }

    iconEl.textContent = icon;
    iconEl.classList.toggle("danger", Boolean(danger));
    titleEl.textContent = title || window.t("confirm") || "Confirm";
    msgEl.textContent = message || "";
    msgEl.classList.toggle("hidden", !message);

    okBtn.textContent = confirmText || (danger ? window.t("delete") : window.t("save"));
    okBtn.className = danger ? "btn-danger small" : "btn-primary small";
    cancelBtn.textContent = cancelText || window.t("cancel");

    fieldsEl.innerHTML = "";
    const inputs = {};
    if (Array.isArray(fields) && fields.length) {
      fieldsEl.classList.remove("hidden");
      for (const f of fields) {
        const lbl = document.createElement("label");
        lbl.className = "field-label";
        if (f.label) {
          const sp = document.createElement("span");
          sp.textContent = f.label;
          lbl.appendChild(sp);
        }
        const inp = document.createElement("input");
        inp.type = f.type || "text";
        inp.value = f.value || "";
        inp.placeholder = f.placeholder || "";
        inputs[f.name] = inp;
        lbl.appendChild(inp);
        fieldsEl.appendChild(lbl);
      }
    } else {
      fieldsEl.classList.add("hidden");
    }

    const cleanup = (val) => {
      modal.classList.add("hidden");
      document.removeEventListener("keydown", onKey);
      modal.onclick = null;
      okBtn.onclick = null;
      cancelBtn.onclick = null;
      resolve(val);
    };

    const submit = () => {
      if (Array.isArray(fields) && fields.length) {
        const res = {};
        for (const f of fields) res[f.name] = inputs[f.name].value.trim();
        cleanup(res);
      } else {
        cleanup(true);
      }
    };

    const onKey = (e) => {
      if (e.key === "Escape") { e.preventDefault(); cleanup(null); }
      if (e.key === "Enter") { e.preventDefault(); submit(); }
    };

    okBtn.onclick = submit;
    cancelBtn.onclick = () => cleanup(null);
    modal.onclick = (e) => { if (e.target === modal) cleanup(null); };
    document.addEventListener("keydown", onKey);
    modal.classList.remove("hidden");

    const firstInput = fields?.length ? inputs[fields[0].name] : null;
    setTimeout(() => {
      if (firstInput) { firstInput.focus(); firstInput.select(); }
      else okBtn.focus();
    }, 30);
  });
}

async function uiConfirm(message, { title = "", danger = false, confirmText = null, icon = null } = {}) {
  const res = await uiDialog({
    title: title || (danger ? window.t("delete") : window.t("confirm")),
    message,
    icon: icon || (danger ? "🗑️" : "❓"),
    danger,
    confirmText: confirmText || (danger ? window.t("delete") : window.t("confirm")),
  });
  return Boolean(res);
}

async function uiPrompt(title, defaultValue = "", placeholder = "") {
  const res = await uiDialog({
    title,
    icon: "✏️",
    confirmText: window.t("save"),
    fields: [{ name: "val", value: defaultValue, placeholder }],
  });
  return res ? res.val : null;
}

function formatFullTimestamp(iso) {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleString([], {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function formatRelativeTime(iso, { compact = false } = {}) {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
  if (compact) {
    if (diffSec < 10) return "now";
    if (diffSec < 60) return `${diffSec}s`;
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h`;
    const days = Math.floor(diffSec / 86400);
    if (days < 30) return `${days}d`;
    if (days < 365) return `${Math.floor(days / 30)}mo`;
    return `${Math.floor(days / 365)}y`;
  }
  if (diffSec < 5) return "just now";
  if (diffSec < 60) return `${diffSec}s ago`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  const days = Math.floor(diffSec / 86400);
  if (days < 30) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ago`;
}

function formatDurationShort(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  if (!s) return "";
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  if (m < 60) return rem ? `${m}m ${rem}s` : `${m}m`;
  const h = Math.floor(m / 60);
  const rm = m % 60;
  return rm ? `${h}h ${rm}m` : `${h}h`;
}

function refreshAllRelativeTimestamps() {
  document.querySelectorAll("[data-rel-ts]").forEach((el) => {
    const iso = el.dataset.relTs;
    if (!iso) return;
    const compact = el.dataset.relCompact === "1";
    el.textContent = formatRelativeTime(iso, { compact });
  });
}
setInterval(refreshAllRelativeTimestamps, 15000);

/* ── Safe Markdown Renderer ──────────────────────────────────── */

function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function _unescapeBasic(s) {
  return String(s || "")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
}

function _isLocalImagePath(raw) {
  const s = String(raw || "").trim().replace(/^['"]|['"]$/g, "");
  if (!s || s.length > 340 || s.includes("\n")) return false;
  if (/^(https?:|data:|blob:)/i.test(s)) return false;
  if (!/\.(png|jpe?g|webp|gif|bmp)$/i.test(s)) return false;
  return s.includes("/") || s.startsWith("~") || /^[A-Za-z0-9._-]+\.(png|jpe?g|webp|gif|bmp)$/i.test(s);
}

function _makeImgPathChipHtml(rawPath) {
  const clean = String(rawPath || "").trim().replace(/^['"]|['"]$/g, "");
  const base = clean.split("/").filter(Boolean).pop() || clean;
  return `<button type="button" class="img-path-chip" data-img-path="${escapeHtml(clean)}" title="${escapeHtml(clean)} · Hover to preview, click to zoom">🖼️ ${escapeHtml(base)}</button>`;
}

function _makeShareChipHtml(shareId, rawName) {
  const sid = String(shareId || "").trim();
  const name = String(rawName || sid).trim();
  const isImg = /\.(png|jpe?g|webp|gif|bmp|svg)$/i.test(name);
  const ico = isImg ? "🖼️" : "📄";
  return `<button type="button" class="media-share-chip" data-share-id="${escapeHtml(sid)}" data-share-url="/api/media/s/${escapeHtml(sid)}" data-share-name="${escapeHtml(name)}" data-is-img="${isImg ? "1" : "0"}" title="Shared media (${escapeHtml(name)}) · Click to open">🔗 ${ico} ${escapeHtml(name)}</button>`;
}

function _renderUserTextHtml(rawText) {
  const esc = escapeHtml(String(rawText || ""));
  return esc.replace(/mya-media:\/\/(m_[a-f0-9]+)\/([^\s"'<>()`]+)/gi, (_, sid, fname) =>
    _makeShareChipHtml(sid, _unescapeBasic(fname))
  );
}

function resolveLocalImagePath(rawPath) {
  const clean = String(rawPath || "").trim().replace(/^['"]|['"]$/g, "");
  if (!clean) return "";
  if (clean.startsWith("/") || clean.startsWith("~")) return clean;
  const activeSid = getActiveSessionId("age");
  const activeSess = (state.sessionsByPersona.age || []).find((s) => s.id === activeSid);
  const proj = state.projects.find((p) => p.id === (activeSess?.project_id || state.activeProjectId));
  const ws = proj?.workspace_dir || activeSess?.workspace_dir || state.lastWorkspaceByPersona.age || "";
  if (ws) return `${ws.replace(/\/+$/, "")}/${clean.replace(/^\.\/+/, "")}`;
  return clean;
}

function renderInlineMarkdown(escaped) {
  let out = escaped;
  const codeSlots = [];
  out = out.replace(/`([^`\n]+)`/g, (_, inner) => {
    const idx = codeSlots.length;
    const raw = _unescapeBasic(inner).trim();
    const sm = raw.match(/^mya-media:\/\/(m_[a-f0-9]+)\/([^\s"'<>()`]+)$/i);
    if (sm) {
      codeSlots.push(_makeShareChipHtml(sm[1], sm[2]));
    } else if (_isLocalImagePath(raw)) {
      codeSlots.push(_makeImgPathChipHtml(raw));
    } else {
      codeSlots.push(`<code>${inner}</code>`);
    }
    return `\u0000CODE${idx}\u0000`;
  });
  out = out.replace(/\*\*\*([^*\n]+)\*\*\*/g, "<strong><em>$1</em></strong>");
  out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  out = out.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  out = out.replace(/mya-media:\/\/(m_[a-f0-9]+)\/([^\s"'<>()`]+)/gi, (_, sid, fname) =>
    _makeShareChipHtml(sid, _unescapeBasic(fname))
  );
  out = out.replace(/(^|[\s(>])((?:~\/|\/)[^\s"'<>()`]+\.(?:png|jpe?g|webp|gif|bmp))(?=[\s),.;:!?<]|$)/gi, (_, pre, pth) => {
    const raw = _unescapeBasic(pth);
    return `${pre}${_makeImgPathChipHtml(raw)}`;
  });
  out = out.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeSlots[Number(i)] || "");
  return out;
}

function _splitMdTableRow(line) {
  let s = String(line || "").trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  return s.split("|").map((c) => c.trim());
}

function _parseMdTableSep(line) {
  const s = String(line || "").trim();
  if (!s.includes("|") || !/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$/.test(s)) return null;
  return _splitMdTableRow(s).map((cell) => {
    const l = cell.startsWith(":");
    const r = cell.endsWith(":");
    if (l && r) return "center";
    if (r) return "right";
    return "left";
  });
}

function renderMarkdown(raw) {
  const text = String(raw || "");
  if (!text.trim()) return "";
  const fences = [];
  const withPlaceholders = text.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = fences.length;
    const cleanCode = code.replace(/\n$/, "");
    const cleanLang = (lang || "").trim().toLowerCase();
    if ((cleanLang === "mya-widget" || cleanLang === "widget") && typeof window.renderRichWidgetHtml === "function") {
      try {
        const parsed = JSON.parse(cleanCode);
        const wHtml = window.renderRichWidgetHtml(parsed);
        if (wHtml) {
          fences.push(wHtml);
          return `\n\u0000FENCE${idx}\u0000\n`;
        }
      } catch (_) {}
    }
    const isShell = ["bash", "sh", "shell", "zsh", "console", "terminal"].includes(cleanLang);
    const runBtnHtml = isShell
      ? `<button type="button" class="md-code-btn run-term" data-code-act="run" title="Run in OS Terminal">▶ Run in Terminal</button>`
      : "";
    fences.push(
      `<div class="md-code-wrap" data-code-lang="${escapeHtml(cleanLang || "text")}">` +
        `<div class="md-code-bar">` +
          `<span class="mono">${escapeHtml(cleanLang || "code")}</span>` +
          `<span class="md-code-acts">${runBtnHtml}<button type="button" class="md-code-btn" data-code-act="copy" title="Copy code">Copy</button></span>` +
        `</div>` +
        `<pre class="md-code"><code>${escapeHtml(cleanCode)}</code></pre>` +
      `</div>`
    );
    return `\n\u0000FENCE${idx}\u0000\n`;
  });

  const lines = withPlaceholders.split(/\r?\n/);
  const html = [];
  let inUl = false;
  let inOl = false;

  const closeLists = () => {
    if (inUl) { html.push("</ul>"); inUl = false; }
    if (inOl) { html.push("</ol>"); inOl = false; }
  };

  for (let i = 0; i < lines.length; i++) {
    const trimmed = lines[i].trim();
    const fenceMatch = trimmed.match(/^\u0000FENCE(\d+)\u0000$/);
    if (fenceMatch) { closeLists(); html.push(fences[Number(fenceMatch[1])] || ""); continue; }
    if (!trimmed) { closeLists(); continue; }

    // GFM Markdown Table (tolerates optional blank lines between header/separator/rows!)
    if (trimmed.includes("|") && !_parseMdTableSep(trimmed)) {
      let sepIdx = i + 1;
      while (sepIdx < lines.length && sepIdx <= i + 2 && !lines[sepIdx].trim()) sepIdx++;
      const aligns = sepIdx < lines.length ? _parseMdTableSep(lines[sepIdx]) : null;
      if (aligns && aligns.length >= 2) {
        closeLists();
        const headers = _splitMdTableRow(trimmed);
        const bodyRows = [];
        let j = sepIdx + 1;
        while (j < lines.length) {
          const cur = lines[j].trim();
          if (!cur) {
            // Look ahead 1 line: if the next line is still a pipe row, keep going inside this table
            if (j + 1 < lines.length && lines[j + 1].trim().includes("|") && !_parseMdTableSep(lines[j + 1])) {
              j++;
              continue;
            }
            break;
          }
          if (!cur.includes("|") || _parseMdTableSep(cur)) break;
          bodyRows.push(_splitMdTableRow(cur));
          j++;
        }
        const thHtml = headers
          .map((h, ci) => `<th style="text-align:${aligns[ci] || "left"}">${renderInlineMarkdown(escapeHtml(h))}</th>`)
          .join("");
        const tbHtml = bodyRows
          .map(
            (r) =>
              "<tr>" +
              headers
                .map((_, ci) => `<td style="text-align:${aligns[ci] || "left"}">${renderInlineMarkdown(escapeHtml(r[ci] ?? ""))}</td>`)
                .join("") +
              "</tr>"
          )
          .join("");
        html.push(
          `<div class="md-table-wrap"><table class="md-table"><thead><tr>${thHtml}</tr></thead><tbody>${tbHtml}</tbody></table></div>`
        );
        i = j - 1;
        continue;
      }
    }

    if (/^---+$|^\*\*\*+$/.test(trimmed)) { closeLists(); html.push("<hr/>"); continue; }
    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      closeLists();
      const lvl = hMatch[1].length;
      html.push(`<h${lvl}>${renderInlineMarkdown(escapeHtml(hMatch[2]))}</h${lvl}>`);
      continue;
    }
    if (trimmed.startsWith("> ")) {
      closeLists();
      html.push(`<blockquote>${renderInlineMarkdown(escapeHtml(trimmed.slice(2)))}</blockquote>`);
      continue;
    }
    const ulMatch = trimmed.match(/^[-*•]\s+(.+)$/);
    if (ulMatch) {
      if (inOl) { html.push("</ol>"); inOl = false; }
      if (!inUl) { html.push("<ul>"); inUl = true; }
      html.push(`<li>${renderInlineMarkdown(escapeHtml(ulMatch[1]))}</li>`);
      continue;
    }
    const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
    if (olMatch) {
      if (inUl) { html.push("</ul>"); inUl = false; }
      if (!inOl) { html.push("<ol>"); inOl = true; }
      html.push(`<li>${renderInlineMarkdown(escapeHtml(olMatch[1]))}</li>`);
      continue;
    }
    closeLists();
    html.push(`<p>${renderInlineMarkdown(escapeHtml(trimmed))}</p>`);
  }
  closeLists();
  return html.join("");
}

function attachWidgetsToContainer(containerEl, widgets) {
  if (!containerEl || !Array.isArray(widgets) || !widgets.length) return;
  if (typeof window.renderRichWidgetHtml !== "function") return;
  const wrap = document.createElement("div");
  wrap.className = "msg-widgets-stack";
  let added = 0;
  for (const w of widgets) {
    const wHtml = window.renderRichWidgetHtml(w);
    if (wHtml) {
      const slot = document.createElement("div");
      slot.innerHTML = wHtml;
      if (slot.firstElementChild) {
        wrap.appendChild(slot.firstElementChild);
        added++;
      }
    }
  }
  if (added > 0) containerEl.appendChild(wrap);
}

let _taskTrackerExpanded = false;

function renderTaskTrackerBar(tasks) {
  const bar = $("task-tracker-bar");
  if (!bar) return;
  const list = Array.isArray(tasks) ? tasks : [];
  if (!list.length) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  const done = list.filter((t) => t.status === "done").length;
  const active = list.find((t) => t.status === "in_progress") || list.find((t) => t.status === "pending");
  const pct = Math.round((done / list.length) * 100);
  const icons = { done: "✅", in_progress: "⏳", pending: "○", error: "❌" };
  const rowsHtml = list
    .map(
      (t) =>
        `<div class="tt-row st-${escapeHtml(t.status || "pending")}">` +
        `<span class="tt-ico">${icons[t.status] || "○"}</span>` +
        `<span class="tt-title">${escapeHtml(t.title || "")}</span>` +
        (t.note ? `<span class="tt-note">${escapeHtml(t.note)}</span>` : "") +
        `</div>`
    )
    .join("");
  bar.classList.remove("hidden");
  bar.innerHTML =
    `<div class="tt-head">` +
      `<span class="tt-head-left">` +
        `<span class="tt-badge">📋 ${done}/${list.length}</span>` +
        `<span class="tt-active-lbl">${escapeHtml(active ? active.title : "All tasks completed")}</span>` +
      `</span>` +
      `<span class="tt-head-right">` +
        `<span class="tt-mini-track"><span class="tt-mini-fill" style="width:${pct}%"></span></span>` +
        `<span class="tt-chev">${_taskTrackerExpanded ? "▾" : "▸"}</span>` +
        `<button type="button" class="tt-clear-btn" title="Clear task list">✕</button>` +
      `</span>` +
    `</div>` +
    `<div class="tt-list ${_taskTrackerExpanded ? "" : "hidden"}">${rowsHtml}</div>`;
  bar.querySelector(".tt-head").onclick = (e) => {
    if (e.target.closest(".tt-clear-btn")) return;
    _taskTrackerExpanded = !_taskTrackerExpanded;
    renderTaskTrackerBar(list);
  };
  bar.querySelector(".tt-clear-btn").onclick = async (e) => {
    e.stopPropagation();
    const sid = getActiveSessionId("age") || "";
    const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
    renderTaskTrackerBar([]);
    try { await api(`/api/personas/age/tasks${q}`, { method: "DELETE" }); } catch (_) {}
  };
}

async function loadActiveSessionTasks() {
  const pid = state.activePersonaId || "age";
  if (pid !== "age") { renderTaskTrackerBar([]); return; }
  const sid = getActiveSessionId("age") || "";
  try {
    const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
    const res = await api(`/api/personas/age/tasks${q}`);
    renderTaskTrackerBar(res?.tasks || []);
  } catch (_) {
    renderTaskTrackerBar([]);
  }
}

/* ── Popover Manager ─────────────────────────────────────────── */

const POPOVER_PAIRS = [
  ["voice-popover", "btn-voice-popover"],
  ["facts-drawer", "btn-persona-facts"],
  ["hdr-add-proj-menu", "hdr-add-proj-btn"],
  ["composer-plus-menu", "composer-plus-btn"],
  ["persona-picker-menu", "btn-persona-picker"],
  ["project-picker-menu", "btn-project-picker"],
  ["context-picker-menu", "btn-context-picker"],
  ["model-picker-menu", "btn-model-picker"],
  ["perm-picker-menu", "btn-perm-picker"],
];

function closeAllPopovers(exceptMenuId = null) {
  for (const [menuId, btnId] of POPOVER_PAIRS) {
    if (menuId === exceptMenuId) continue;
    $(menuId)?.classList.add("hidden");
    $(btnId)?.classList.remove("active");
  }
}

function togglePopover(menuId, btnId, onOpen = null) {
  const menu = $(menuId);
  const btn = $(btnId);
  if (!menu) return;
  const willOpen = menu.classList.contains("hidden");
  closeAllPopovers(willOpen ? menuId : null);
  menu.classList.toggle("hidden", !willOpen);
  btn?.classList.toggle("active", willOpen);
  if (willOpen && onOpen) onOpen();
}

/* ── Boot & Auth ─────────────────────────────────────────────── */

function initUiLanguageSelector() {
  const sel = $("ui-language-select");
  if (!sel || !window.SUPPORTED_UI_LANGS) return;
  sel.innerHTML = "";
  for (const l of window.SUPPORTED_UI_LANGS) {
    const opt = document.createElement("option");
    opt.value = l.code;
    opt.textContent = `${l.flag} ${l.label}`;
    sel.appendChild(opt);
  }
  sel.value = window.getUiLang();
  window.applyI18n();
}

function toggleSidebarCollapsed(forceState = null) {
  state.sidebarCollapsed = forceState === null ? !state.sidebarCollapsed : Boolean(forceState);
  localStorage.setItem("my_assistant_sidebar_collapsed", state.sidebarCollapsed ? "1" : "0");
  $("app-shell")?.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
}

async function boot() {
  initUiLanguageSelector();
  initResizablePanes();
  initBrowserResizeObserver();
  applyMediaViewAndZoom();
  toggleSidebarCollapsed(state.sidebarCollapsed);
  bindStaticEvents();
  syncEffortAndPermUI();
  const status = await fetch("/api/auth/status", { credentials: "same-origin" }).then((r) => r.json());
  state.auth = status;
  renderLockModeCard();
  if (!status.authenticated) {
    showAuthOverlay(status.needs_setup);
  } else {
    await enterApp();
  }
}

function showAuthOverlay(isSetup = false) {
  $("app-shell").classList.add("hidden");
  $("auth-overlay").classList.remove("hidden");
  $("auth-title").textContent = isSetup ? window.t("auth_setup_title") : window.t("auth_login_title");
  $("auth-submit").textContent = isSetup ? window.t("auth_setup_btn") : window.t("auth_login_btn");
  $("auth-pin").classList.toggle("hidden", !isSetup);
  const isLocal = Boolean(state.auth?.is_localhost) || ["127.0.0.1", "localhost", "::1"].includes(location.hostname);
  $("auth-local-note")?.classList.toggle("hidden", !isLocal);
  $("auth-local-enter-btn")?.classList.toggle("hidden", !isLocal);
  $("auth-error").textContent = "";
}

async function handleLocalEnter() {
  try {
    const res = await fetch("/api/auth/local-enter", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ disable_lock: true }),
    });
    const data = await res.json();
    if (!res.ok) {
      $("auth-error").textContent = data.detail || "Local enter failed";
      return;
    }
    state.auth = { ...(state.auth || {}), authenticated: true, local_bypass_enabled: true };
    $("auth-overlay").classList.add("hidden");
    renderLockModeCard();
    await enterApp();
  } catch (e) {
    $("auth-error").textContent = e.message;
  }
}

function renderLockModeCard() {
  const el = $("lock-status-text");
  if (!el) return;
  const bypass = Boolean(state.auth?.local_bypass_enabled);
  el.textContent = bypass
    ? `🔓 ${window.t("lock_off_desc")}`
    : `🔒 ${window.t("lock_on_desc")}`;
}

/* ── Resizable Pane Splitters (Sidebar, Logs Drawer, Inbox) ──── */

function initResizablePanes() {
  const savedSb = parseInt(localStorage.getItem("my_assistant_w_sidebar") || "", 10);
  if (savedSb >= 195 && savedSb <= 460) document.documentElement.style.setProperty("--sidebar-w", `${savedSb}px`);
  const savedLogs = parseInt(localStorage.getItem("my_assistant_w_logs") || "", 10);
  if (savedLogs >= 260 && savedLogs <= 1100) document.documentElement.style.setProperty("--logs-w", `${savedLogs}px`);
  const savedSide = parseInt(localStorage.getItem("my_assistant_w_side") || "", 10);
  if (savedSide >= 280 && savedSide <= 1600) document.documentElement.style.setProperty("--side-w", `${savedSide}px`);
  const savedInbox = parseInt(localStorage.getItem("my_assistant_w_inbox") || "", 10);
  if (savedInbox >= 210 && savedInbox <= 500) document.documentElement.style.setProperty("--inbox-w", `${savedInbox}px`);

  const bindSplitter = (id, cssVar, storageKey, defaultPx, calcFn) => {
    const handle = $(id);
    if (!handle) return;
    handle.ondblclick = () => {
      document.documentElement.style.setProperty(cssVar, `${defaultPx}px`);
      localStorage.removeItem(storageKey);
    };
    handle.onmousedown = (e) => {
      e.preventDefault();
      handle.classList.add("dragging");
      document.body.classList.add("resizing-col");
      const onMove = (ev) => {
        const nextPx = calcFn(ev);
        if (nextPx !== null) {
          document.documentElement.style.setProperty(cssVar, `${nextPx}px`);
          localStorage.setItem(storageKey, String(nextPx));
        }
      };
      const onUp = () => {
        handle.classList.remove("dragging");
        document.body.classList.remove("resizing-col");
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    };
  };

  bindSplitter("resizer-sidebar", "--sidebar-w", "my_assistant_w_sidebar", 266, (ev) =>
    Math.round(Math.max(195, Math.min(460, ev.clientX)))
  );
  bindSplitter("resizer-side", "--side-w", "my_assistant_w_side", 380, (ev) => {
    const panel = $("side-chat-panel");
    if (!panel) return null;
    const right = panel.getBoundingClientRect().right;
    return Math.round(Math.max(280, Math.min(window.innerWidth * 0.7, right - ev.clientX)));
  });
  bindSplitter("resizer-logs", "--logs-w", "my_assistant_w_logs", 430, (ev) =>
    Math.round(Math.max(260, Math.min(window.innerWidth * 0.72, window.innerWidth - ev.clientX)))
  );
  bindSplitter("resizer-inbox", "--inbox-w", "my_assistant_w_inbox", 300, (ev) => {
    const grid = $("contacts-list")?.parentElement;
    if (!grid) return null;
    const rect = grid.getBoundingClientRect();
    return Math.round(Math.max(210, Math.min(500, ev.clientX - rect.left)));
  });
}

async function handleAuthSubmit() {
  const pw = $("auth-password").value.trim();
  const pin = $("auth-pin").value.trim();
  if (!pw) return;
  const endpoint = state.auth?.needs_setup ? "/api/auth/setup" : "/api/auth/login";
  try {
    const res = await fetch(endpoint, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: pw, pin }),
    });
    const data = await res.json();
    if (!res.ok) {
      $("auth-error").textContent = data.detail || window.t("auth_failed");
      return;
    }
    $("auth-overlay").classList.add("hidden");
    $("auth-password").value = "";
    await enterApp();
  } catch (e) {
    $("auth-error").textContent = e.message;
  }
}

async function enterApp() {
  $("app-shell").classList.remove("hidden");
  api("/api/system/ui-lang", { method: "POST", body: { lang: window.getUiLang ? window.getUiLang() : "en" } }).catch(() => {});
  const savedLang = localStorage.getItem("my_assistant_language") || "auto";
  if ($("global-language") && [...$("global-language").options].some((o) => o.value === savedLang)) {
    $("global-language").value = savedLang;
  }
  // Render the active chat immediately once personas & sessions arrive; never block first paint
  // on slow CLI/provider discovery or secondary panels (they hydrate in the background).
  await Promise.all([
    loadPersonas(),
    loadPersonaSessions("age"),
  ]);
  const lastPid = localStorage.getItem("my_assistant_active_persona") || "age";
  const safePid = state.personas.some((p) => p.id === lastPid && !p.pin_protected) ? lastPid : "age";
  await selectPersona(safePid);
  connectWebSocket();
  startGpuLivePolling();
  pollGpuLive();
  if (localStorage.getItem("my_assistant_logs_open") === "1") {
    setLogsPanelOpen(true);
  }
  Promise.allSettled([
    loadSystemStatus(),
    loadRemoteProviders(),
    loadVoiceProfiles(),
    loadContacts(),
    loadDrafts(),
    loadToolsStatus({ quiet: true }),
    loadProactiveConfig(),
    loadVersionInfo(),
  ]);
}

/* ── AI Power ON/OFF & Emergency Stop ────────────────────────── */

function updatePowerUI(poweredOn) {
  state.aiPoweredOn = Boolean(poweredOn);
  const dot = $("power-dot");
  const pill = $("sidebar-power-btn");
  const banner = $("standby-banner");
  const eff = getActiveChatModelConfig();
  const usingRemote = isRemoteBackend(eff?.backend || "ollama");
  if (dot) {
    dot.classList.toggle("on", state.aiPoweredOn);
    dot.classList.toggle("off", !state.aiPoweredOn);
  }
  if (pill) {
    pill.classList.toggle("on", state.aiPoweredOn);
    pill.classList.toggle("off", !state.aiPoweredOn);
    pill.setAttribute("aria-checked", state.aiPoweredOn ? "true" : "false");
    pill.dataset.tip = state.aiPoweredOn ? "pg_local_tip_on" : "pg_local_tip_off";
    pill.setAttribute("aria-label", window.t(pill.dataset.tip));
    if (_powerTipFor === pill) _showPowerTip(pill);
  }
  if (state.lastGpu) updateGpuDisplay(state.lastGpu, state.lastGpuLoaded);
  // Never nag with a Standby banner while the user is chatting with a Remote API model (Claude/Gemini/OpenAI)!
  if (banner) banner.classList.toggle("hidden", state.aiPoweredOn || usingRemote);
}

/* One explanation line under the Local models · Stop · Quit group, shown at once when you point at a part */
var _powerTipFor = null;
function _showPowerTip(btn) {
  const tip = $("power-tip");
  if (!tip) return;
  _powerTipFor = btn || null;
  if (!btn) { tip.classList.add("hidden"); return; }
  tip.textContent = window.t(btn.dataset.tip);
  tip.classList.remove("hidden");
}

function bindPowerGroup() {
  document.querySelectorAll(".power-group .pg-btn").forEach((btn) => {
    btn.setAttribute("aria-label", window.t(btn.dataset.tip));
    btn.addEventListener("mouseenter", () => _showPowerTip(btn));
    btn.addEventListener("focus", () => _showPowerTip(btn));
    btn.addEventListener("mouseleave", () => _showPowerTip(null));
    btn.addEventListener("blur", () => _showPowerTip(null));
  });
}

async function setAiPower(enabled) {
  const statusEl = $("settings-power-status");
  if (statusEl) statusEl.textContent = enabled ? "⏳ Waking Local GPU…" : "⏳ Unloading Local GPU VRAM (Remote APIs unaffected)…";
  try {
    const res = await api("/api/system/power", { method: "POST", body: { enabled: Boolean(enabled) } });
    updatePowerUI(res.powered_on);
    if (res.gpu_after) updateGpuDisplay(res.gpu_after);
    if (statusEl) {
      const mb = res.gpu_after?.used_mb ?? "?";
      statusEl.textContent = res.powered_on
        ? `✅ Local GPU ON (VRAM: ${mb} MB)`
        : `💤 Local GPU Standby — unloaded ${(res.unloaded_ollama || []).length} Ollama model(s), TTS & STT (VRAM: ${mb} MB · Remote APIs still active)`;
    }
    await loadSystemStatus();
  } catch (e) {
    if (statusEl) statusEl.textContent = `❌ ${e.message}`;
  }
}

/* ── Full shutdown (closes everything the assistant started, then the assistant itself) ── */

async function openShutdownDialog() {
  const list = $("shutdown-preview");
  list.innerHTML = `<li>${escapeHtml(window.t("shutdown_closing").replace("…", ""))}…</li>`;
  $("shutdown-modal").classList.remove("hidden");
  try {
    const p = await api("/api/system/shutdown/preview");
    const items = [];
    if (p.running_tasks) items.push(`${p.running_tasks} ${window.t("shutdown_running_tasks")}`);
    if (p.browser_open) items.push(window.t("shutdown_browser"));
    for (const b of p.background_processes || []) items.push(`${window.t("shutdown_background")}: ${b.label}`);
    for (const sv of p.services || []) items.push(`${window.t("shutdown_service")}: ${sv.label}`);
    for (const a of p.apps || []) items.push(`${window.t("shutdown_app")}: ${a.label} (PID ${a.pid})`);
    if ((p.loaded_models || []).length) items.push(`${window.t("shutdown_models")}: ${p.loaded_models.join(", ")}`);
    list.innerHTML = (items.length ? items : [window.t("shutdown_nothing_extra")])
      .map((x) => `<li>${escapeHtml(x)}</li>`)
      .join("");
    $("shutdown-close-apps").closest("label").classList.toggle("hidden", !(p.apps || []).length);
  } catch (e) {
    list.innerHTML = `<li>${escapeHtml(e.message)}</li>`;
  }
}

function closeShutdownDialog() {
  $("shutdown-modal").classList.add("hidden");
}

async function confirmShutdown() {
  const btn = $("shutdown-confirm");
  btn.disabled = true;
  btn.textContent = window.t("shutdown_closing");
  state.shutDown = true;
  try {
    const res = await api("/api/system/shutdown", { method: "POST", body: { close_apps: $("shutdown-close-apps").checked } });
    showShutdownDone(res);
  } catch (e) {
    // The server may already be gone before the response arrives — that is the goal
    showShutdownDone({});
  }
}

function waitForRestartThenReload() {
  // The assistant is restarting (update or "Restart"): wait until a NEW server process answers, then reload
  const oldBoot = state.versionInfo?.boot_id || "";
  const started = Date.now();
  let sawDown = false;
  const tick = async () => {
    try {
      const r = await fetch("/api/system/version", { credentials: "same-origin", cache: "no-store" });
      if (r.ok) {
        const v = await r.json();
        if ((oldBoot && v.boot_id && v.boot_id !== oldBoot) || (!oldBoot && sawDown)) {
          location.reload();
          return;
        }
      } else if (r.status === 401 && sawDown) {
        location.reload();
        return;
      }
    } catch (_) {
      sawDown = true;
    }
    if (Date.now() - started > 180000 && $("shutdown-done-hint")) $("shutdown-done-hint").textContent = window.t("restart_slow");
    setTimeout(tick, 1500);
  };
  setTimeout(tick, 1500);
}

function showShutdownDone(info) {
  state.shutDown = true;
  closeShutdownDialog();
  if (info?.restarting || state.expectRestart) {
    $("shutdown-done-title").textContent = window.t("restarting_title");
    $("shutdown-done-hint").textContent = window.t("restarting_hint");
    $("shutdown-done-detail").textContent = "";
    $("shutdown-done").classList.remove("hidden");
    try { state.ws?.close(); } catch (_) {}
    if (!state.restartWatch) {
      state.restartWatch = true;
      waitForRestartThenReload();
    }
    return;
  }
  const parts = [];
  const closed = [...(info?.closed_programs || []), ...(info?.background_processes || [])];
  if (closed.length) parts.push(closed.join(", "));
  if ((info?.unloaded_models || []).length) parts.push(`VRAM: ${info.unloaded_models.join(", ")}`);
  $("shutdown-done-detail").textContent = parts.join(" · ");
  $("shutdown-done").classList.remove("hidden");
  try { state.ws?.close(); } catch (_) {}
}

/* ── Side chat (read-only conversation next to the main chat) ─── */

function renderSideMessages(msgs) {
  const box = $("side-chat-messages");
  if (!box) return;
  box.innerHTML = "";
  for (const m of msgs || []) {
    const el = appendSideMessage(m.sender_role === "user" ? "user" : "assistant", m.content || "");
    if (m.attachment_path || m.attachment_url || m.meta?.attachments) attachMediaToContainer(el, m);
  }
  box.scrollTop = box.scrollHeight;
}

function appendSideMessage(role, text, pending = false) {
  const box = $("side-chat-messages");
  const el = document.createElement("div");
  el.className = `side-msg ${role}${pending ? " pending" : ""}`;
  if (role === "user") el.textContent = text;
  else el.innerHTML = renderMarkdown(text);
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el;
}

function renderSideAttach() {
  const bar = $("side-chat-attach");
  const sc = state.sideChat;
  if (!bar) return;
  const items = sc?.pending || [];
  bar.innerHTML = "";
  bar.classList.toggle("hidden", !items.length && !(sc?.uploading > 0));
  items.forEach((a, idx) => {
    const chip = document.createElement("div");
    chip.className = "side-attach-chip";
    if (a.kind === "image") {
      const img = document.createElement("img");
      img.src = a.url;
      img.alt = a.filename || "";
      chip.appendChild(img);
    }
    const name = document.createElement("span");
    name.className = "side-attach-name";
    name.textContent = a.filename || "file";
    chip.appendChild(name);
    const rm = document.createElement("button");
    rm.type = "button";
    rm.textContent = "✕";
    rm.onclick = () => {
      sc.pending.splice(idx, 1);
      renderSideAttach();
    };
    chip.appendChild(rm);
    bar.appendChild(chip);
  });
  if (sc?.uploading > 0) {
    const up = document.createElement("div");
    up.className = "side-attach-chip";
    up.textContent = `⏳ ${sc.uploading}…`;
    bar.appendChild(up);
  }
}

async function uploadSideAttachments(fileList) {
  const sc = state.sideChat;
  const files = Array.from(fileList || []).filter(Boolean);
  if (!sc || !files.length) return;
  sc.pending = sc.pending || [];
  sc.uploading = (sc.uploading || 0) + files.length;
  renderSideAttach();
  for (const file of files) {
    const fd = new FormData();
    fd.append("file", file, file.name || `paste_${Date.now()}.png`);
    try {
      sc.pending.push(await api("/api/upload", { method: "POST", body: fd }));
    } catch (e) {
      uiToast(`Upload error (${file.name || "file"}): ${e.message}`, "error");
    } finally {
      sc.uploading = Math.max(0, (sc.uploading || 1) - 1);
      renderSideAttach();
    }
  }
  $("side-chat-input")?.focus();
}

async function openSideChat() {
  const sid = state.activePersonaId === "age" ? getActiveSessionId("age") : null;
  if (!sid) {
    uiToast(window.t("side_chat_need_chat"), "warn");
    return;
  }
  $("side-chat-panel").classList.remove("hidden");
  $("resizer-side")?.classList.remove("hidden");
  $("btn-side-chat")?.classList.add("active");
  try {
    const res = await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}/side`, { method: "POST" });
    state.sideChat = { parentId: sid, sessionId: res.session.id, busy: false, pending: [], uploading: 0 };
    renderSideAttach();
    renderSideMessages(res.messages || []);
    $("side-chat-input")?.focus();
  } catch (e) {
    uiToast(e.message, "error");
  }
}

function syncSideChat() {
  if (!state.sideChat) return;
  const sid = state.activePersonaId === "age" ? getActiveSessionId("age") : null;
  if (!sid) closeSideChat();
  else if (sid !== state.sideChat.parentId) openSideChat();
}

function closeSideChat() {
  $("side-chat-panel").classList.add("hidden");
  $("resizer-side")?.classList.add("hidden");
  $("btn-side-chat")?.classList.remove("active");
  state.sideChat = null;
  renderSideAttach();
}

async function sendSideChat() {
  const input = $("side-chat-input");
  const text = (input.value || "").trim();
  const sc = state.sideChat;
  if (!sc || sc.busy || sc.uploading > 0) return;
  const atts = [...(sc.pending || [])];
  if (!text && !atts.length) return;
  input.value = "";
  sc.pending = [];
  renderSideAttach();
  const imgs = atts.filter((a) => a.kind === "image");
  const files = atts.filter((a) => a.kind !== "image");
  const userEl = appendSideMessage("user", text || atts.map((a) => a.filename).join(", "));
  if (atts.length) {
    attachMediaToContainer(userEl, {
      attachment_url: atts.length === 1 ? atts[0].url : null,
      attachment_kind: atts.length === 1 ? atts[0].kind : null,
      attachment_name: atts.length === 1 ? atts[0].filename : null,
      meta: atts.length > 1 ? { attachments: atts.map((a) => ({ url: a.url, kind: a.kind, name: a.filename })) } : {},
    });
  }
  const pending = appendSideMessage("assistant", "…", true);
  sc.busy = true;
  sc.pendingEl = pending;
  try {
    const body = { text, session_id: sc.sessionId, effort: "medium" };
    if (imgs.length) {
      body.image_path = imgs[0].path;
      body.image_paths = imgs.map((a) => a.path);
    }
    if (files.length) {
      body.file_path = files[0].path;
      body.file_paths = files.map((a) => ({ path: a.path, name: a.filename }));
      body.file_name = files[0].filename;
    }
    const res = await api("/api/personas/age/chat", { method: "POST", body });
    pending.classList.remove("pending");
    pending.innerHTML = renderMarkdown(res.text || "");
  } catch (e) {
    pending.classList.remove("pending");
    pending.textContent = `❌ ${e.message}`;
  } finally {
    sc.busy = false;
    sc.pendingEl = null;
    $("side-chat-messages").scrollTop = $("side-chat-messages").scrollHeight;
  }
}

/* ── Version, About & in-app update ─────────────────────────── */

function renderUpdateInfo(upd, installKind) {
  const st = $("about-update-status");
  const btn = $("about-update-btn");
  const badge = $("sidebar-update-badge");
  const available = Boolean(upd && upd.update_available);
  const show = available && installKind !== "dev";
  if (available) state.updateInfo = upd;
  if (btn) btn.classList.toggle("hidden", !show);
  if (badge) {
    badge.classList.toggle("hidden", !show);
    badge.title = show ? `${window.t("about_update_available")}: v${upd.latest}` : "";
  }
  $("sidebar-footer")?.classList.toggle("has-update", show);
  // Say it once per version, also when it comes out while the app is open
  if (show && localStorage.getItem("update_told") !== upd.latest) {
    localStorage.setItem("update_told", upd.latest);
    uiToast(window.t("update_toast").replace("{v}", upd.latest), "info", 12000);
  }
  if (!st) return;
  if (installKind === "dev") st.textContent = window.t("about_dev_copy");
  else if (available) st.textContent = `${window.t("about_update_available")}: v${upd.latest}`;
  else if (upd && upd.latest) st.textContent = window.t("about_up_to_date");
  else if (upd && upd.error) st.textContent = upd.error;
  else st.textContent = "";
}

async function loadVersionInfo() {
  try {
    const v = await api("/api/system/version");
    state.versionInfo = v;
    if ($("sidebar-version-text")) $("sidebar-version-text").textContent = `${v.product} v${v.version}`;
    if ($("about-version")) $("about-version").textContent = v.version;
    if ($("about-repo") && v.repo_url) $("about-repo").href = v.repo_url;
    renderUpdateInfo(v.update, v.install_kind);
  } catch (_) {}
}

async function checkForUpdates() {
  const st = $("about-update-status");
  if (st) st.textContent = "…";
  try {
    const res = await api("/api/system/update/check", { method: "POST" });
    renderUpdateInfo(res, res.install_kind);
  } catch (e) {
    if (st) st.textContent = e.message;
  }
}

function openUpdateModal() {
  const upd = state.updateInfo || state.versionInfo?.update || {};
  $("update-modal-title").textContent = window.t("update_modal_title")
    .replace("{v}", upd.latest || "")
    .replace("{cur}", state.versionInfo?.version || upd.current || "");
  $("update-modal-notes").innerHTML = upd.notes ? renderMarkdown(upd.notes) : "";
  $("update-modal-status").textContent = "";
  $("update-modal-apply").disabled = false;
  $("update-modal").classList.remove("hidden");
}

function closeUpdateModal() {
  $("update-modal").classList.add("hidden");
}

async function applyUpdate() {
  const st = $("about-update-status");
  const mst = $("update-modal-status");
  $("update-modal-apply").disabled = true;
  for (const el of [st, mst]) if (el) el.textContent = window.t("about_updating");
  uiToast(window.t("about_updating"), "info", 8000);
  try {
    const res = await api("/api/system/update/apply", { method: "POST" });
    if (res && res.ok === false) {
      for (const el of [st, mst]) if (el) el.textContent = res.error || "Update failed";
      $("update-modal-apply").disabled = false;
    }
  } catch (e) {
    for (const el of [st, mst]) if (el) el.textContent = e.message;
    $("update-modal-apply").disabled = false;
  }
}

async function triggerEmergencyStop() {
  try {
    const res = await api("/api/kill-switch", { method: "POST" });
    updatePowerUI(false);
    if (res.gpu_after) updateGpuDisplay(res.gpu_after);
    clearWorkingBubble();
    await loadSystemStatus();
    const mb = res.gpu_after?.used_mb ?? "?";
    const done = window.t("emergency_stop_done");
    uiToast(done.includes("{mb}") ? done.replace("{mb}", mb) : `${done} (VRAM: ${mb} MB)`, "warn", 8000);
  } catch (e) {
    uiToast(e.message, "error");
  }
}

/* ── Right-Side Live Agent & Tool Logs Drawer ────────────────── */

function getActiveSessionId(pid = state.activePersonaId) {
  return state.activeSessionByPersona[pid] || null;
}

function setLogsPanelOpen(open, tabName = null) {
  state.logsPanelOpen = Boolean(open);
  if (tabName) state.workbenchTab = tabName;
  localStorage.setItem("my_assistant_logs_open", state.logsPanelOpen ? "1" : "0");
  $("logs-panel")?.classList.toggle("hidden", !state.logsPanelOpen);
  $("resizer-logs")?.classList.toggle("hidden", !state.logsPanelOpen);

  const curTab = state.workbenchTab || "logs";
  $("btn-open-media")?.classList.toggle("active", state.logsPanelOpen && curTab === "media");
  $("btn-tool-logs")?.classList.toggle("active", state.logsPanelOpen && curTab === "logs");
  $("btn-open-terminal")?.classList.toggle("active", state.logsPanelOpen && curTab === "terminal");
  $("btn-open-browser")?.classList.toggle("active", state.logsPanelOpen && curTab === "browser");
  $("btn-open-tools")?.classList.toggle("active", state.logsPanelOpen && curTab === "tools");
  document.querySelectorAll(".wb-tab[data-wb-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.wbTab === curTab);
  });
  document.querySelectorAll(".wb-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `wb-pane-${curTab}`);
  });

  if (state.logsPanelOpen) {
    if (curTab === "media") {
      rebuildChatMediaRail();
    } else if (curTab === "logs") {
      state.unreadLogs = 0;
      updateLogBadge();
      renderLogsPanel();
      loadRecentLogs();
    } else if (curTab === "terminal") {
      initNativeTerminal(false);
      setTimeout(() => $("term-input")?.focus(), 40);
    } else if (curTab === "browser") {
      loadBrowserState();
      setTimeout(() => {
        syncBrowserViewportSize(true);
        $("br-url-input")?.focus();
      }, 60);
    } else if (curTab === "tools") {
      loadToolsStatus();
    }
  }
}

function toggleWorkbenchTab(tabName) {
  if (state.logsPanelOpen && state.workbenchTab === tabName) {
    setLogsPanelOpen(false);
  } else {
    setLogsPanelOpen(true, tabName);
  }
}

/* ── Pure Native OS-Style Terminal (Decoupled from Agent Logs) ─ */

function formatTermCwd(cwd) {
  const raw = String(cwd || "~");
  const home = String(state.termInfo?.home || "").replace(/\/+$/, "");
  if (home && raw === home) return "~";
  if (home && raw.startsWith(home + "/")) return "~" + raw.slice(home.length);
  return raw;
}

function renderOsPromptHtml(cwd) {
  const info = state.termInfo || { user: "user", host: "localhost", os: "linux" };
  const shownCwd = formatTermCwd(cwd || state.termCwd || "~");
  if (info.os === "windows") {
    return `<span class="os-t-win">PS ${escapeHtml(shownCwd)}&gt;</span>`;
  }
  return `<span class="os-t-user">${escapeHtml(info.user)}@${escapeHtml(info.host)}</span>:<span class="os-t-cwd">${escapeHtml(shownCwd)}</span><span class="os-t-sym">$</span>`;
}

function createPtyRenderer(outputEl, screenEl) {
  const MAX_LINES = 1500;
  let rows = [];
  let rowIdx = 0;
  let minEditableRow = 0;
  let col = 0;
  let curCls = "";
  let escBuf = "";
  let pendingEcho = null;
  let rafId = null;

  const newRow = () => {
    const el = document.createElement("div");
    el.className = "os-term-line";
    outputEl.appendChild(el);
    const r = { cells: [], el, dirty: true, fixed: false };
    rows.push(r);
    while (rows.length > MAX_LINES) {
      const old = rows.shift();
      old?.el?.remove();
      rowIdx = Math.max(0, rowIdx - 1);
      minEditableRow = Math.max(0, minEditableRow - 1);
    }
    return r;
  };

  const ensureRow = (idx) => {
    while (rows.length <= idx) newRow();
    return rows[idx];
  };

  const renderCellsHtml = (arr) => {
    if (!arr.length) return "";
    let html = "";
    let runCls = arr[0].cls;
    let buf = arr[0].c;
    const flush = () => {
      if (!buf) return;
      html += runCls ? `<span class="${runCls}">${escapeHtml(buf)}</span>` : escapeHtml(buf);
    };
    for (let i = 1; i < arr.length; i++) {
      if (arr[i].cls === runCls) buf += arr[i].c;
      else { flush(); runCls = arr[i].cls; buf = arr[i].c; }
    }
    flush();
    return html;
  };

  const flushDom = () => {
    rafId = null;
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      if (!r.dirty || r.fixed) continue;
      r.el.innerHTML = renderCellsHtml(r.cells);
      r.dirty = false;
    }
    if (screenEl) screenEl.scrollTop = screenEl.scrollHeight;
  };

  const scheduleFlush = () => {
    if (!rafId) rafId = requestAnimationFrame(flushDom);
  };

  const applySgr = (paramsStr) => {
    const nums = (paramsStr || "0").split(";").map((x) => parseInt(x || "0", 10));
    let clsSet = new Set(curCls ? curCls.split(" ") : []);
    for (const n of nums) {
      if (n === 0 || Number.isNaN(n)) { clsSet.clear(); }
      else if (n === 1) clsSet.add("ansi-bold");
      else if (n === 2) clsSet.add("ansi-dim");
      else if (n === 22) { clsSet.delete("ansi-bold"); clsSet.delete("ansi-dim"); }
      else if ((n >= 30 && n <= 37) || (n >= 90 && n <= 97)) {
        for (const c of [...clsSet]) { if (/^ansi-(3|9)\d$/.test(c)) clsSet.delete(c); }
        clsSet.add(`ansi-${n}`);
      } else if (n === 39) {
        for (const c of [...clsSet]) { if (/^ansi-(3|9)\d$/.test(c)) clsSet.delete(c); }
      }
    }
    curCls = [...clsSet].join(" ");
  };

  const clear = () => {
    if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
    outputEl.innerHTML = "";
    rows = [];
    rowIdx = 0;
    minEditableRow = 0;
    col = 0;
    curCls = "";
    escBuf = "";
    pendingEcho = null;
  };

  const appendPromptCmd = (promptHtml, cmdText) => {
    // Drop trailing empty placeholder row before inserting the prompt line
    while (rows.length && !rows[rows.length - 1].fixed && !rows[rows.length - 1].cells.length) {
      rows.pop()?.el?.remove();
    }
    const r = newRow();
    r.fixed = true;
    r.dirty = false;
    r.el.innerHTML = `${promptHtml} <span>${escapeHtml(cmdText)}</span>`;
    rowIdx = rows.length;
    minEditableRow = rows.length;
    col = 0;
    pendingEcho = cmdText;
    if (screenEl) screenEl.scrollTop = screenEl.scrollHeight;
  };

  const advanceLine = () => {
    const cur = ensureRow(rowIdx);
    if (pendingEcho !== null) {
      const plain = cur.cells.map((x) => x.c).join("");
      const expected = pendingEcho;
      pendingEcho = null;
      if (plain.trim() === expected.trim()) {
        cur.cells = [];
        cur.dirty = true;
        col = 0;
        return;
      }
    }
    rowIdx += 1;
    col = 0;
    ensureRow(rowIdx);
  };

  const write = (chunk) => {
    const s = escBuf + String(chunk || "");
    escBuf = "";
    let i = 0;
    while (i < s.length) {
      const ch = s[i];
      if (ch === "\x1b") {
        const next = s[i + 1];
        if (!next) { escBuf = s.slice(i); break; }
        if (next === "[") {
          let k = i + 2;
          while (k < s.length && !/[@-~]/.test(s[k])) k++;
          if (k >= s.length) { escBuf = s.slice(i); break; }
          const body = s.slice(i + 2, k);
          const fin = s[k];
          const nArg = parseInt(body || "1", 10) || 1;
          if (fin === "m") applySgr(body);
          else if (fin === "G") {
            col = Math.max(0, nArg - 1);
          } else if (fin === "A") {
            rowIdx = Math.max(minEditableRow, rowIdx - nArg);
          } else if (fin === "B") {
            rowIdx = Math.min(Math.max(minEditableRow, rows.length - 1), rowIdx + nArg);
          } else if (fin === "F") {
            rowIdx = Math.max(minEditableRow, rowIdx - nArg);
            col = 0;
          } else if (fin === "E") {
            rowIdx = Math.min(Math.max(minEditableRow, rows.length - 1), rowIdx + nArg);
            col = 0;
          } else if (fin === "D") {
            col = Math.max(0, col - nArg);
          } else if (fin === "C") {
            col += nArg;
          } else if (fin === "K") {
            const mode = parseInt(body || "0", 10) || 0;
            const r = ensureRow(rowIdx);
            if (mode === 0) r.cells.length = Math.min(r.cells.length, col);
            else if (mode === 2) { r.cells = []; col = 0; }
            else if (mode === 1) { for (let p = 0; p < Math.min(col, r.cells.length); p++) r.cells[p] = { c: " ", cls: "" }; }
            r.dirty = true;
          } else if (fin === "J") {
            const mode = parseInt(body || "0", 10) || 0;
            if (mode === 2 || mode === 3) {
              clear();
            } else if (mode === 0) {
              const r = ensureRow(rowIdx);
              r.cells.length = Math.min(r.cells.length, col);
              r.dirty = true;
              while (rows.length > rowIdx + 1) {
                rows.pop()?.el?.remove();
              }
            }
          }
          i = k + 1;
          continue;
        }
        if (next === "]") {
          const bel = s.indexOf("\x07", i + 2);
          const st = s.indexOf("\x1b\\", i + 2);
          let end = -1;
          let step = 1;
          if (bel !== -1 && (st === -1 || bel < st)) { end = bel; step = 1; }
          else if (st !== -1) { end = st; step = 2; }
          if (end === -1) { escBuf = s.slice(i); break; }
          i = end + step;
          continue;
        }
        i += 2;
        continue;
      }
      if (ch === "\r") { col = 0; i++; continue; }
      if (ch === "\n") { advanceLine(); i++; continue; }
      if (ch === "\b") { col = Math.max(0, col - 1); i++; continue; }
      if (ch === "\x07") { i++; continue; }
      const r = ensureRow(rowIdx);
      while (r.cells.length < col) r.cells.push({ c: " ", cls: "" });
      r.cells[col] = { c: ch, cls: curCls };
      r.dirty = true;
      col++;
      i++;
    }
    scheduleFlush();
  };

  return { write, clear, appendPromptCmd, flush: flushDom };
}

function syncTerminalInputMode() {
  const promptEl = $("os-term-prompt");
  const input = $("term-input");
  const ctrlCBtn = $("term-ctrlc-btn");
  const running = Boolean(state.termRunning);
  const secret = Boolean(state.termSecret);
  if (ctrlCBtn) ctrlCBtn.classList.toggle("hidden", !running);
  if (promptEl) {
    if (secret) {
      promptEl.innerHTML = `<span class="os-term-secret-sym">🔒</span>`;
    } else if (running) {
      promptEl.innerHTML = `<span class="os-term-running-sym">›</span>`;
    } else {
      promptEl.innerHTML = renderOsPromptHtml(state.termCwd);
    }
  }
  if (input) {
    const wantType = secret ? "password" : "search";
    if (input.type !== wantType) input.type = wantType;
    input.placeholder = secret ? window.t("term_password_ph") : "";
  }
  if ($("term-cwd-label")) $("term-cwd-label").textContent = formatTermCwd(state.termCwd || "~");
}

function refreshTerminalPrompt() {
  syncTerminalInputMode();
}

function syncTerminalWorkspaceCwd() {
  if (!state.termCwd) {
    const activeSid = getActiveSessionId("age");
    const activeSess = (state.sessionsByPersona.age || []).find((s) => s.id === activeSid);
    const proj = state.projects.find((p) => p.id === (activeSess?.project_id || state.activeProjectId));
    state.termCwd = proj?.workspace_dir || activeSess?.workspace_dir || state.lastWorkspaceByPersona.age || "~";
  }
  refreshTerminalPrompt();
}

function _calcTermColsRows() {
  const scr = $("os-term-screen");
  if (!scr) return { cols: 110, rows: 30 };
  const r = scr.getBoundingClientRect();
  const cols = Math.max(48, Math.min(240, Math.floor((r.width - 28) / 7.8) || 110));
  const rows = Math.max(12, Math.min(100, Math.floor((r.height - 28) / 19.2) || 30));
  return { cols, rows };
}

function _ensureTermRenderer() {
  if (!state.termRenderer && $("term-output")) {
    state.termRenderer = createPtyRenderer($("term-output"), $("os-term-screen"));
  }
  return state.termRenderer;
}

function connectTerminalWs(forceReconnect = false) {
  if (state.termPtyUnsupported) return;
  if (state.termWs && !forceReconnect && (state.termWs.readyState === WebSocket.OPEN || state.termWs.readyState === WebSocket.CONNECTING)) {
    return;
  }
  if (state.termWs) {
    try { state.termWs.close(); } catch (_) {}
    state.termWs = null;
  }
  const renderer = _ensureTermRenderer();
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const sid = getActiveSessionId("age") || "";
  const { cols, rows } = _calcTermColsRows();
  const qs = new URLSearchParams({
    cwd: state.termCwd && state.termCwd !== "~" ? state.termCwd : "",
    session_id: sid,
    cols: String(cols),
    rows: String(rows),
  });
  const ws = new WebSocket(`${proto}//${location.host}/ws/terminal?${qs.toString()}`);
  state.termWs = ws;
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (msg.type === "unsupported") {
      state.termPtyUnsupported = true;
      state.termPtyReady = false;
      return;
    }
    if (msg.type === "ready") {
      state.termPtyReady = true;
      state.termRunning = false;
      state.termSecret = false;
      if (msg.cwd) state.termCwd = msg.cwd;
      syncTerminalInputMode();
      return;
    }
    if (msg.type === "data") {
      renderer?.write(msg.text || "");
      return;
    }
    if (msg.type === "cwd" && msg.cwd) {
      state.termCwd = msg.cwd;
      syncTerminalInputMode();
      return;
    }
    if (msg.type === "prompt") {
      state.termRunning = false;
      state.termSecret = false;
      syncTerminalInputMode();
      return;
    }
    if (msg.type === "secret") {
      state.termSecret = Boolean(msg.enabled);
      syncTerminalInputMode();
      if (state.termSecret) $("term-input")?.focus();
      return;
    }
    if (msg.type === "exit") {
      state.termRunning = false;
      state.termSecret = false;
      renderer?.write(`\r\n[Shell exited with code ${msg.code ?? 0}]\r\n`);
      syncTerminalInputMode();
    }
  };
  ws.onclose = () => {
    if (state.termWs === ws) {
      state.termWs = null;
      state.termPtyReady = false;
      state.termRunning = false;
      state.termSecret = false;
      syncTerminalInputMode();
    }
  };

  if (!state._termResizeObserved && $("os-term-screen") && typeof ResizeObserver !== "undefined") {
    state._termResizeObserved = true;
    const ro = new ResizeObserver(() => {
      if (state.termWs && state.termWs.readyState === WebSocket.OPEN) {
        const sz = _calcTermColsRows();
        state.termWs.send(JSON.stringify({ type: "resize", ...sz }));
      }
    });
    ro.observe($("os-term-screen"));
  }
}

function sendTerminalSignal(seq) {
  if (state.termWs && state.termWs.readyState === WebSocket.OPEN) {
    state.termWs.send(JSON.stringify({ type: "input", data: seq }));
  }
}

function restartTerminalPty() {
  const renderer = _ensureTermRenderer();
  renderer?.clear();
  state.termRunning = false;
  state.termSecret = false;
  if (state.termWs && state.termWs.readyState === WebSocket.OPEN) {
    state.termWs.send(JSON.stringify({ type: "restart", cwd: state.termCwd || "" }));
  } else {
    state.termPtyUnsupported = false;
    connectTerminalWs(true);
  }
  syncTerminalInputMode();
  $("term-input")?.focus();
}

async function initNativeTerminal(forceSyncCwd = false) {
  syncTerminalWorkspaceCwd();
  const ti = $("term-input");
  if (ti && document.activeElement !== ti && !ti.dataset.userTyped) {
    ti.value = "";
  }
  if (!state.termInfoLoaded || forceSyncCwd) {
    try {
      const sid = getActiveSessionId("age") || "";
      const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
      const info = await api(`/api/terminal/info${q}`);
      state.termInfo = { ...state.termInfo, ...info };
      state.termInfoLoaded = true;
      if (!state.termCwd || state.termCwd === "~" || forceSyncCwd) {
        state.termCwd = info.cwd || state.termCwd;
      }
    } catch (_) {}
  }
  refreshTerminalPrompt();
  connectTerminalWs(false);
}

function appendTerminalOutput(entry) {
  const box = $("term-output");
  const screen = $("os-term-screen");
  if (!box) return;
  const promptCwd = entry.prompt_cwd || state.termCwd || "~";
  const div = document.createElement("div");
  div.className = "os-term-block";
  div.innerHTML =
    `<div>${renderOsPromptHtml(promptCwd)} <span>${escapeHtml(entry.command || "")}</span></div>` +
    (entry.stdout ? `<pre class="os-term-out">${escapeHtml(entry.stdout)}</pre>` : "") +
    (entry.stderr ? `<pre class="os-term-out err">${escapeHtml(entry.stderr)}</pre>` : "");
  box.appendChild(div);
  if (entry.cwd) {
    state.termCwd = entry.cwd;
  }
  refreshTerminalPrompt();
  if (screen) screen.scrollTop = screen.scrollHeight;
}

async function runTerminalCommand(rawCmd = null) {
  const input = $("term-input");
  const rawVal = rawCmd !== null ? rawCmd : (input?.value || "");

  // Real PTY WebSocket path (Linux/macOS: live streaming, sudo password masking, interactive stdin, no 60s timeout)
  if (!state.termPtyUnsupported) {
    if (!state.termWs || state.termWs.readyState !== WebSocket.OPEN) {
      connectTerminalWs(true);
      await new Promise((res) => setTimeout(res, 220));
    }
    if (state.termWs && state.termWs.readyState === WebSocket.OPEN) {
      const renderer = _ensureTermRenderer();
      if (input && rawCmd === null) input.value = "";
      if (state.termSecret) {
        // Send hidden password verbatim to PTY without echoing or storing in history
        state.termWs.send(JSON.stringify({ type: "input", data: rawVal + "\n" }));
        return;
      }
      if (state.termRunning) {
        // Interactive stdin while a command is running (e.g. [Y/n], python, etc.)
        state.termWs.send(JSON.stringify({ type: "input", data: rawVal + "\n" }));
        return;
      }
      const cmd = rawVal.trim();
      if (!cmd) return;
      if (cmd === "clear") {
        renderer?.clear();
        syncTerminalInputMode();
        input?.focus();
        return;
      }
      state.termHistory.unshift(cmd);
      if (state.termHistory.length > 60) state.termHistory.pop();
      state.termHistIdx = -1;
      renderer?.appendPromptCmd(renderOsPromptHtml(state.termCwd), cmd);
      state.termRunning = true;
      syncTerminalInputMode();
      state.termWs.send(JSON.stringify({ type: "input", data: cmd + "\n" }));
      return;
    }
  }

  // Fallback one-shot execution (Windows or non-PTY environments)
  const cmd = rawVal.trim();
  if (!cmd) return;
  if (input && rawCmd === null) input.value = "";
  if (cmd === "clear") {
    if ($("term-output")) $("term-output").innerHTML = "";
    refreshTerminalPrompt();
    input?.focus();
    return;
  }
  state.termHistory.unshift(cmd);
  if (state.termHistory.length > 60) state.termHistory.pop();
  state.termHistIdx = -1;

  const promptCwd = state.termCwd || "~";
  const btn = $("term-run-btn");
  if (btn) btn.disabled = true;
  if (input) input.disabled = true;
  try {
    const res = await api("/api/terminal/exec", {
      method: "POST",
      body: { command: cmd, cwd: state.termCwd || "", session_id: getActiveSessionId("age") },
    });
    appendTerminalOutput({ ...res, prompt_cwd: promptCwd });
  } catch (e) {
    appendTerminalOutput({ command: cmd, prompt_cwd: promptCwd, exit_code: 1, stderr: e.message });
  } finally {
    if (btn) btn.disabled = false;
    if (input) {
      input.disabled = false;
      input.focus();
    }
  }
}

/* ── Live Autonomous Chrome Browser Panel ────────────────────── */

function computeTargetBrowserViewport() {
  const stage = $("br-stage");
  if (!stage) return null;
  const rect = stage.getBoundingClientRect();
  if (rect.width < 120 || rect.height < 120) return null;
  // Exact 1:1 CSS pixels matching the drawer panel so pages reflow responsively
  // on both wide and narrow panels and fill 100% edge-to-edge top-to-bottom!
  const targetW = Math.round(Math.max(360, Math.min(1920, rect.width)));
  const targetH = Math.round(Math.max(300, Math.min(1600, rect.height)));
  return { width: targetW, height: targetH };
}

function syncBrowserViewportSize(force = false) {
  if (!state.logsPanelOpen || state.workbenchTab !== "browser") return;
  const dims = computeTargetBrowserViewport();
  if (!dims) return;
  const curVp = state.browserState?.viewport;
  if (!force && curVp && Math.abs((curVp.width || 0) - dims.width) < 10 && Math.abs((curVp.height || 0) - dims.height) < 10) {
    return;
  }
  const key = `${dims.width}x${dims.height}`;
  if (!force && key === state.lastBrowserResizeKey) return;
  state.lastBrowserResizeKey = key;
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify({ action: "browser_input", kind: "resize", width: dims.width, height: dims.height }));
  } else if (state.browserState?.open) {
    sendBrowserAction({ action: "resize", width: dims.width, height: dims.height });
  }
}

function initBrowserResizeObserver() {
  const stage = $("br-stage");
  if (!stage || typeof ResizeObserver === "undefined") return;
  const ro = new ResizeObserver(() => {
    if (!state.logsPanelOpen || state.workbenchTab !== "browser") return;
    clearTimeout(state.browserResizeTimer);
    state.browserResizeTimer = setTimeout(() => syncBrowserViewportSize(false), 120);
  });
  ro.observe(stage);
}

async function loadBrowserState() {
  try {
    const st = await api("/api/browser/state");
    updateBrowserUI(st);
    syncBrowserViewportSize(false);
  } catch (_) {}
}

function renderBrowserTabs(tabs = [], activeTabId = "") {
  const strip = $("br-tabs-strip");
  if (!strip) return;
  const list = Array.isArray(tabs) ? tabs : [];
  // NEVER destroy & rebuild tab buttons 18×/sec during live video frames unless tabs actually changed!
  const sig = list.map((t) => `${t.id}|${t.title || ""}|${t.active || (activeTabId && t.id === activeTabId) ? 1 : 0}`).join(";;") || "__empty__";
  if (sig === state.lastBrowserTabsKey && strip.children.length > 0) return;
  state.lastBrowserTabsKey = sig;

  strip.innerHTML = "";
  if (!list.length) {
    const emptyTab = document.createElement("div");
    emptyTab.className = "br-tab-item active";
    emptyTab.innerHTML = `<span style="font-size:11px;">🌐</span><span class="br-tab-title">New Tab</span>`;
    strip.appendChild(emptyTab);
    return;
  }
  for (const t of list) {
    const isAct = Boolean(t.active || (activeTabId && t.id === activeTabId));
    const item = document.createElement("div");
    item.className = `br-tab-item ${isAct ? "active" : ""}`;
    item.title = t.url || t.title || "Tab";
    item.innerHTML = `
      <span style="font-size:11px;flex-shrink:0;">🌐</span>
      <span class="br-tab-title">${escapeHtml(t.title || "New Tab")}</span>
      <button type="button" class="br-tab-close" title="Close tab">✕</button>
    `;
    item.onclick = (e) => {
      if (e.target.closest(".br-tab-close")) return;
      if (!isAct) sendBrowserAction({ action: "switch_tab", tab_id: t.id });
    };
    item.querySelector(".br-tab-close").onclick = (e) => {
      e.stopPropagation();
      state.lastBrowserTabsKey = "";
      sendBrowserAction({ action: "close_tab", tab_id: t.id });
    };
    strip.appendChild(item);
  }
}

function syncBrowserMuteBtn(muted) {
  const btn = $("br-mute-btn");
  if (!btn) return;
  const isMuted = Boolean(muted);
  btn.textContent = isMuted ? "🔇" : "🔊";
  btn.classList.toggle("muted", isMuted);
  btn.title = isMuted ? "Browser Audio Muted — Click to Unmute" : "Browser Audio Active — Click to Mute";
}

function syncBrowserGpuBtn(enabled) {
  const btn = $("br-gpu-btn");
  if (!btn) return;
  const isGpu = Boolean(enabled);
  btn.textContent = isGpu ? "🎮" : "⚡";
  btn.classList.toggle("gpu-on", isGpu);
  btn.title = isGpu
    ? "Graphics: GPU (fast, ~100 MB video memory) — click for CPU-only mode"
    : "Graphics: CPU only (no video memory, heavy pages are slow) — click to use the GPU";
}

function applyShowThinkingPref() {
  const show = localStorage.getItem("my_assistant_show_thinking") !== "0";
  document.body.classList.toggle("hide-thinking", !show);
  const cb = $("toggle-show-thinking");
  if (cb) cb.checked = show;
}

let _brWs = null;
let _brWsReconnectTimer = null;
let _brDecoding = false;
let _brPendingBlob = null;
let _brFrameTimes = [];
let _brFpsIdleTimer = null;

function _recordBrowserFpsTick() {
  const now = performance.now();
  _brFrameTimes.push(now);
  while (_brFrameTimes.length && now - _brFrameTimes[0] > 1000) _brFrameTimes.shift();
  const pill = $("br-fps-pill");
  if (pill) {
    const fps = _brFrameTimes.length;
    if (fps >= 4) {
      pill.textContent = `${fps} fps`;
      pill.classList.remove("hidden");
    }
    clearTimeout(_brFpsIdleTimer);
    _brFpsIdleTimer = setTimeout(() => {
      _brFrameTimes = [];
      $("br-fps-pill")?.classList.add("hidden");
    }, 1800);
  }
}

async function _drainBrowserBinaryQueue() {
  if (_brDecoding) return;
  _brDecoding = true;
  try {
    while (_brPendingBlob) {
      const blob = _brPendingBlob;
      _brPendingBlob = null;
      const canvas = $("br-canvas");
      if (!canvas || typeof createImageBitmap !== "function") continue;
      const bmp = await createImageBitmap(blob);
      try {
        if (canvas.width !== bmp.width || canvas.height !== bmp.height) {
          canvas.width = bmp.width;
          canvas.height = bmp.height;
        }
        const ctx = canvas.getContext("2d", { alpha: false });
        if (ctx) ctx.drawImage(bmp, 0, 0);
        canvas.classList.remove("hidden");
        $("br-screen-img")?.classList.add("hidden");
        $("br-empty")?.classList.add("hidden");
        $("browser-live-dot")?.classList.remove("hidden");
        _recordBrowserFpsTick();
      } finally {
        bmp.close();
      }
    }
  } catch (_) {
    // Ignore transient decode errors on partial/aborted frames
  } finally {
    _brDecoding = false;
    if (_brPendingBlob) _drainBrowserBinaryQueue();
  }
}

function connectBrowserBinaryWS() {
  clearTimeout(_brWsReconnectTimer);
  if (_brWs && (_brWs.readyState === WebSocket.OPEN || _brWs.readyState === WebSocket.CONNECTING)) return;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const bws = new WebSocket(`${proto}://${location.host}/ws/browser`);
  bws.binaryType = "blob";
  _brWs = bws;
  bws.onmessage = (ev) => {
    if (ev.data instanceof Blob) {
      _brPendingBlob = ev.data;
      _drainBrowserBinaryQueue();
    }
  };
  bws.onclose = () => {
    if (_brWs === bws) _brWs = null;
    if (state.shutDown) return;
    _brWsReconnectTimer = setTimeout(connectBrowserBinaryWS, 2500);
  };
  bws.onerror = () => {
    try { bws.close(); } catch (_) {}
  };
}

function updateBrowserUI(st) {
  if (!st) return;
  state.browserState = { ...(state.browserState || {}), ...st };
  const open = Boolean(st.open);
  $("browser-live-dot")?.classList.toggle("hidden", !open);
  if (typeof st.muted === "boolean") syncBrowserMuteBtn(st.muted);
  if (typeof st.gpu_enabled === "boolean") syncBrowserGpuBtn(st.gpu_enabled);
  if (Array.isArray(st.tabs)) {
    renderBrowserTabs(st.tabs, st.active_tab_id || "");
  }
  const urlInput = $("br-url-input");
  if (urlInput && document.activeElement !== urlInput && st.url) {
    urlInput.value = st.url;
  }
  const statusEl = $("br-status-line");
  if (statusEl) {
    statusEl.classList.add("hidden");
    statusEl.textContent = open ? (st.title || st.url || "Loaded") : "Browser idle";
  }
  const canvas = $("br-canvas");
  const img = $("br-screen-img");
  const empty = $("br-empty");
  const canvasActive = Boolean(canvas && !canvas.classList.contains("hidden") && canvas.width > 0);
  if (open) {
    connectBrowserBinaryWS();
    if (!canvasActive && (st.b64 || st.screenshot_url)) {
      if (img) {
        img.src = st.b64 ? `data:image/jpeg;base64,${st.b64}` : st.screenshot_url;
        img.classList.remove("hidden");
      }
      empty?.classList.add("hidden");
    } else if (canvasActive) {
      empty?.classList.add("hidden");
    }
  } else {
    canvas?.classList.add("hidden");
    if (canvas) { canvas.width = 0; canvas.height = 0; }
    img?.classList.add("hidden");
    $("br-fps-pill")?.classList.add("hidden");
    empty?.classList.remove("hidden");
    renderBrowserTabs([], "");
  }
}

function handleBrowserLiveFrame(frame) {
  if (!frame) return;
  state.browserState = {
    ...(state.browserState || {}),
    open: true,
    url: frame.url || state.browserState?.url,
    viewport: frame.viewport || state.browserState?.viewport,
    muted: typeof frame.muted === "boolean" ? frame.muted : state.browserState?.muted,
  };
  $("browser-live-dot")?.classList.remove("hidden");
  if (typeof frame.muted === "boolean") syncBrowserMuteBtn(frame.muted);
  if (Array.isArray(frame.tabs)) renderBrowserTabs(frame.tabs, frame.active_tab_id || "");
  if (frame.b64) {
    const img = $("br-screen-img");
    if (img) {
      img.src = `data:image/jpeg;base64,${frame.b64}`;
      img.classList.remove("hidden");
    }
    $("br-canvas")?.classList.add("hidden");
    $("br-empty")?.classList.add("hidden");
  }
  const urlInput = $("br-url-input");
  if (urlInput && document.activeElement !== urlInput && frame.url) {
    urlInput.value = frame.url;
  }
}

async function navigateBrowser(rawUrl = null) {
  const input = $("br-url-input");
  const url = (rawUrl !== null ? rawUrl : (input?.value || "")).trim();
  if (!url) return;
  const stEl = $("br-status-line");
  if (stEl) {
    stEl.textContent = `⏳ Loading ${url}…`;
    stEl.classList.remove("hidden");
  }
  try {
    // Sync viewport to exact 1:1 drawer pixels BEFORE navigating so first paint fills 100%!
    const dims = computeTargetBrowserViewport();
    if (dims) {
      await api("/api/browser/action", { method: "POST", body: { action: "resize", width: dims.width, height: dims.height } }).catch(() => {});
      state.lastBrowserResizeKey = `${dims.width}x${dims.height}`;
    }
    const st = await api("/api/browser/navigate", { method: "POST", body: { url } });
    updateBrowserUI(st);
  } catch (e) {
    if (stEl) {
      stEl.textContent = `❌ ${e.message}`;
      stEl.classList.remove("hidden");
    }
  }
}

async function sendBrowserAction(payload) {
  const stEl = $("br-status-line");
  if (payload.action !== "resize" && stEl) {
    stEl.textContent = `⏳ ${payload.action}…`;
    stEl.classList.remove("hidden");
  }
  try {
    const st = await api("/api/browser/action", { method: "POST", body: payload });
    updateBrowserUI(st);
  } catch (e) {
    if (stEl) {
      stEl.textContent = `❌ ${e.message}`;
      stEl.classList.remove("hidden");
    }
  }
}

function updateLogBadge() {
  const badge = $("log-badge");
  if (!badge) return;
  const n = state.logsPanelOpen ? 0 : state.unreadLogs;
  badge.textContent = String(n);
  badge.classList.toggle("hidden", n <= 0);
}

function updateBlenderStatusPill(connected) {
  const dot = $("tools-live-dot");
  if (dot && connected) dot.classList.remove("hidden");
}

async function refreshBlenderPill() {
  await loadToolsStatus({ quiet: true });
}

async function loadToolsStatus({ quiet = false } = {}) {
  const pid = state.activePersonaId || "age";
  try {
    const data = await api(`/api/tools/status?persona_id=${encodeURIComponent(pid)}`);
    state.toolsStatus = data;
    const dot = $("tools-live-dot");
    if (dot) dot.classList.toggle("hidden", !(data.connected_count > 0));
    const cnt = $("tools-count-pill");
    if (cnt) cnt.textContent = String(data.total_tools || 0);
    if (!quiet || (state.logsPanelOpen && state.workbenchTab === "tools")) {
      renderToolsPanel();
    }
  } catch (_) {}
}

function renderToolsPanel() {
  const data = state.toolsStatus;
  const brEl = $("tools-bridges-list");
  const pbEl = $("tools-playbooks-list");
  const grEl = $("tools-groups-list");
  if (!brEl || !grEl) return;
  if (!data) {
    brEl.innerHTML = `<div class="muted small">Loading bridges…</div>`;
    return;
  }

  brEl.innerHTML = (data.bridges || [])
    .map((b) => {
      const cls = b.connected ? "is-live" : "is-idle";
      return (
        `<div class="tools-bridge-card ${cls}">` +
          `<div class="tools-bridge-top">` +
            `<span class="tools-bridge-name"><span class="tools-dot ${cls}"></span>${escapeHtml(b.name)}</span>` +
            `<span class="tools-bridge-status ${cls}">${escapeHtml(b.status_text || "")}</span>` +
          `</div>` +
          `<div class="tools-bridge-meta"><span class="mono">${escapeHtml(b.endpoint || "")}</span> · ${escapeHtml(b.detail || "")}</div>` +
        `</div>`
      );
    })
    .join("");

  if (pbEl) {
    const pbs = data.playbooks || [];
    pbEl.innerHTML = pbs.length
      ? pbs
          .map(
            (p) =>
              `<span class="tools-pb-chip" title="${escapeHtml(p.title)}">${escapeHtml(p.app)}${p.preferred_method ? ` <span class="muted">· ${escapeHtml(p.preferred_method)}</span>` : ""}</span>`
          )
          .join("")
      : `<span class="muted small">No playbooks</span>`;
  }

  const q = ($("tools-filter-input")?.value || "").trim().toLowerCase();
  const groups = (data.groups || [])
    .map((g) => {
      const tools = q
        ? g.tools.filter((t) => t.name.toLowerCase().includes(q) || (t.description || "").toLowerCase().includes(q) || g.group.toLowerCase().includes(q))
        : g.tools;
      return { ...g, tools };
    })
    .filter((g) => g.tools.length > 0);

  if (!groups.length) {
    grEl.innerHTML = `<div class="muted small">No matching tools.</div>`;
    return;
  }

  grEl.innerHTML = groups
    .map(
      (g) =>
        `<details class="tools-group-card"${q ? " open" : ""}>` +
          `<summary class="tools-group-head">` +
            `<span class="tools-group-name">${escapeHtml(g.group)}</span>` +
            `<span class="tools-group-badge ${g.enabled ? "on" : "off"}">${g.tools.length}</span>` +
          `</summary>` +
          `<div class="tools-group-list">` +
            g.tools
              .map(
                (t) =>
                  `<div class="tools-item-row ${t.enabled ? "" : "dim"}">` +
                    `<span class="tools-item-name mono">${escapeHtml(t.name)}</span>` +
                    `<span class="tools-item-desc">${escapeHtml(t.description || "")}</span>` +
                  `</div>`
              )
              .join("") +
          `</div>` +
        `</details>`
    )
    .join("");
}

async function loadRecentLogs() {
  const pid = state.activePersonaId || "age";
  const sid = getActiveSessionId(pid) || "";
  try {
    const res = await api(`/api/logs/recent?persona_id=${encodeURIComponent(pid)}&session_id=${encodeURIComponent(sid)}&limit=120`);
    state.logFileHint = res.log_file || "";
    if ($("logs-file-hint")) {
      $("logs-file-hint").textContent = state.logFileHint ? `📄 ${state.logFileHint}` : "";
    }
    state.toolLogs = (res.logs || [])
      .filter((x) => x.kind !== "assistant_reply")
      .map((x) => ({
        time: (x.ts || "").split(" ").pop() || "",
        persona_id: x.persona_id || pid,
        step: x.step || "",
        tool: x.tool || x.kind || "log",
        args: x.args || null,
        status: x.status || "done",
        preview: x.preview || "",
      }));
    renderLogsPanel();
  } catch (_) {}
}

function formatLogsTranscript() {
  if (!state.toolLogs.length) return window.t("logs_empty");
  const blocks = [];
  for (const item of state.toolLogs) {
    const icon = item.status === "running" ? "⏳" : item.status === "error" ? "❌" : "✅";
    const stepTag = item.step ? `#${item.step} ` : "";
    let b = `━━━ [${item.time}] ${icon} ${stepTag}${item.tool} (/${item.persona_id}) ━━━`;
    if (item.args && Object.keys(item.args).length) {
      b += `\nARGS:\n${JSON.stringify(item.args, null, 2)}`;
    }
    if (item.preview) {
      b += `\nOUTPUT:\n${item.preview}`;
    } else if (item.status === "running") {
      b += `\n(running…)`;
    }
    blocks.push(b);
  }
  return blocks.join("\n\n");
}

function appendToolLog(data) {
  if (state.sideChat && data && data.session_id === state.sideChat.sessionId) {
    if (state.sideChat.pendingEl && data.tool) state.sideChat.pendingEl.textContent = `… ${data.tool}`;
    return;
  }
  const now = new Date().toLocaleTimeString([], { hour12: false });
  const entry = {
    time: now,
    persona_id: data.persona_id || state.activePersonaId,
    step: data.step || "",
    tool: data.tool || "tool",
    args: data.args || null,
    status: data.status || "running",
    preview: data.preview || "",
  };
  const activeSid = state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "";
  const sameSession = entry.persona_id !== "age" || !data.session_id || data.session_id === "default" || !activeSid || data.session_id === activeSid;
  if (entry.persona_id === "age" && data.session_id && data.session_id !== "default") {
    const tSid = data.session_id;
    const prevRun = state.runningSessions[tSid];
    const cleanTool = String(entry.tool || "").replace(/^\[[^\]]+\]\s*/, "");
    const nextCoding = isCodingToolName(cleanTool) || Boolean(prevRun?.isCoding);
    const prevKind = prevRun ? (prevRun.isCoding ? "coding" : "working") : "idle";
    state.runningSessions[tSid] = {
      ...(prevRun || {}),
      session_id: tSid,
      tool: entry.tool,
      isCoding: nextCoding,
      phase: nextCoding ? "coding" : "working",
    };
    const nextKind = nextCoding ? "coding" : "working";
    if (prevKind !== nextKind) {
      renderProjectsTree();
      updateWindowTitleBadges();
    }
  }
  if (entry.persona_id === state.activePersonaId && sameSession) {
    if (!state.streamingMsgEl && (entry.status === "running" || state.chatBusy)) {
      setChatBusy(true, state.activeChatReqId || null);
      ensureStreamingBubble();
      startLiveWorkTimer(state.liveWorkStartedAt || Date.now());
    }
    if (state.streamingMsgEl) {
      const act = entry.args?.action ? `(${entry.args.action})` : "";
      const subName = String(data.subagent || "").trim();
      if (subName) {
        const curSub = state.liveSubagents[subName] || { name: subName, status: "running", tool: "", steps: 0, thinking: "" };
        if (entry.tool === `subagent:${subName}`) {
          curSub.status = entry.status;
          if (entry.status === "running" && entry.args?.focus) curSub.focus = entry.args.focus;
          if (entry.status !== "running" && entry.preview) curSub.summary = entry.preview.slice(0, 140);
        } else {
          curSub.status = "running";
          curSub.tool = `${entry.tool.replace(/^\[[^\]]+\]\s*/, "")}${act}`;
          if (entry.status !== "running") curSub.steps = (curSub.steps || 0) + 1;
        }
        state.liveSubagents[subName] = curSub;
      }
      const statusTxt = entry.status === "running"
        ? `Running #${entry.step || 1}: ${entry.tool}${act}`
        : `${entry.status === "error" ? "Error" : "Done"} #${entry.step || 1}: ${entry.tool}${act}`;
      pushLiveWorkStep(entry);
      updateWorkingIndicator(statusTxt);
    }
  }
  if (entry.status !== "running") {
    for (let i = state.toolLogs.length - 1; i >= 0; i--) {
      const prev = state.toolLogs[i];
      if (prev.status === "running" && prev.tool === entry.tool && prev.persona_id === entry.persona_id) {
        prev.status = entry.status;
        prev.preview = entry.preview;
        prev.time = entry.time;
        if (entry.args && !prev.args) prev.args = entry.args;
        if (!state.logsPanelOpen) { state.unreadLogs += 1; updateLogBadge(); }
        renderLogsPanel();
        if (String(entry.tool).startsWith("blender_") || entry.tool === "blob_matter_action") refreshBlenderPill();
        return;
      }
    }
  }
  state.toolLogs.push(entry);
  if (state.toolLogs.length > 140) state.toolLogs.shift();
  if (!state.logsPanelOpen) { state.unreadLogs += 1; updateLogBadge(); }
  renderLogsPanel();
  if (entry.status !== "running" && (String(entry.tool).startsWith("blender_") || entry.tool === "blob_matter_action")) {
    refreshBlenderPill();
  }
}

function renderLogsPanel() {
  const el = $("logs-transcript");
  if (!el) return;
  const rows = (state.toolLogs || []).filter((x) => x.tool && x.tool !== "user");
  const cntEl = $("logs-count-pill");
  if (cntEl) cntEl.textContent = String(rows.length);
  if (!rows.length) {
    el.innerHTML = `<div class="muted small" style="padding:12px;">${escapeHtml(window.t("logs_empty"))}</div>`;
    return;
  }
  const html = rows
    .map((item, idx) => {
      const ico = item.status === "running" ? "⏳" : item.status === "error" ? "❌" : "✅";
      const stepTag = item.step ? `#${item.step}` : "";
      let argSummary = "";
      if (item.args && typeof item.args === "object") {
        for (const k of ["action", "path", "command", "pattern", "query", "url", "target", "name", "task"]) {
          if (item.args[k]) {
            argSummary = `${k}=${String(item.args[k]).replace(/\s+/g, " ").slice(0, 72)}`;
            break;
          }
        }
      }
      const argsJson = item.args && Object.keys(item.args).length ? JSON.stringify(item.args, null, 2) : "";
      const outTxt = String(item.preview || "").trim();
      const isErr = item.status === "error";
      return (
        `<details class="log-entry ${isErr ? "is-error" : ""}"${isErr || idx === rows.length - 1 ? " open" : ""}>` +
          `<summary class="log-entry-head">` +
            `<span class="log-ico">${ico}</span>` +
            `<span class="log-tool">${escapeHtml(item.tool)}</span>` +
            (argSummary ? `<span class="log-arg">${escapeHtml(argSummary)}</span>` : "") +
            `<span class="log-meta">${escapeHtml(stepTag)} ${escapeHtml(item.time || "")}</span>` +
          `</summary>` +
          `<div class="log-entry-body">` +
            (argsJson ? `<pre class="log-pre args">${escapeHtml(argsJson)}</pre>` : "") +
            (outTxt ? `<pre class="log-pre out">${escapeHtml(outTxt)}</pre>` : `<div class="muted small">(running…)</div>`) +
          `</div>` +
        `</details>`
      );
    })
    .join("");
  el.innerHTML = html;
  el.scrollTop = el.scrollHeight;
}

async function copyAllLogs() {
  await copyText(formatLogsTranscript());
  const btn = $("logs-copy-btn");
  if (btn) {
    const prev = btn.innerHTML;
    btn.innerHTML = `${SVG.check}<span>${escapeHtml(window.t("copied"))}</span>`;
    setTimeout(() => (btn.innerHTML = prev), 1600);
  }
}

/* ── Flat Sidebar Projects & Multi-Chat Tree + PROJECT.md ────── */

async function loadPersonaSessions(pid = "age") {
  const res = await api(`/api/personas/${pid}/sessions`);
  state.sessionsByPersona[pid] = res.sessions || [];
  if (pid === "age") state.projects = res.projects || [];
  state.lastWorkspaceByPersona[pid] = res.last_workspace || "";
  if (res.default_projects_dir) state.defaultProjectsDir = res.default_projects_dir;

  const saved = localStorage.getItem(`my_assistant_session_${pid}`) || "";
  const list = state.sessionsByPersona[pid];
  if (saved && list.some((s) => s.id === saved)) {
    state.activeSessionByPersona[pid] = saved;
  } else if (list.length) {
    state.activeSessionByPersona[pid] = list[0].id;
  } else {
    state.activeSessionByPersona[pid] = null;
  }

  const activeSess = list.find((s) => s.id === state.activeSessionByPersona[pid]);
  state.activeProjectId = activeSess ? (activeSess.project_id || null) : (state.projects.find((p) => !p.archived)?.id || null);
  if (state.activeProjectId && state.expandedProjects[state.activeProjectId] === undefined) {
    state.expandedProjects[state.activeProjectId] = true;
  }

  renderProjectsTree();
  renderProjectHeaderCrumb();
  renderProjectPickerMenu();
  if (state.activePersonaId === pid) {
    refreshActivePersonaHeader();
    syncEffortAndPermUI();
  }
  if (pid === "age" && !state.ag?.loaded) loadAgentChats();
}

/* ── Other agents' chats (Claude Code, …) in their own sidebar section ────────────────────────────────────────
   Nothing is shown until you press Import: that reads the agent's chat list once and keeps it. Each agent has its own
   section (folders → chats), apart from your own projects; ✕ closes it again. The chats stay in the agent's own files:
   they are only read here, and "Continue in terminal" opens the agent itself. */
const AG_SHOW = 6;
const AG_ICON = { claude_code: "✳", codex: "◎", antigravity: "▲", opencode: "◇" };
function _ag() {
  if (!state.ag) state.ag = { agents: [], loaded: false, open: JSON.parse(localStorage.getItem("ag_open") || "{}"), showAll: {}, active: null };
  return state.ag;
}
async function loadAgentChats() {
  const ag = _ag();
  try {
    const r = await api("/api/agent-chats");
    ag.agents = r.agents || [];
    ag.loaded = true;
  } catch (_) {
    ag.agents = [];
  }
  renderAgentChats();
}
function _agSaveOpen() { localStorage.setItem("ag_open", JSON.stringify(_ag().open)); }

async function importAgentChats(agents, btn) {
  if (btn) { btn.disabled = true; btn.classList.add("busy"); }
  try {
    const r = await api("/api/agent-chats/import", { method: "POST", body: agents ? { agents } : {} });
    const labels = Object.fromEntries(_ag().agents.map((a) => [a.id, a.label]));
    const parts = Object.entries(r.imported || {}).map(([a, n]) => `${labels[a] || a} ${n}`);
    uiToast(`${window.t("ag_imported_toast")}: ${parts.join(" · ")}`, "success", 5000);
    await loadAgentChats();
  } catch (err) {
    uiToast(err.message || String(err), "error");
  } finally {
    if (btn) { btn.disabled = false; btn.classList.remove("busy"); }
  }
}

async function closeAgentChats(agent) {
  await api(agent ? `/api/agent-chats/${encodeURIComponent(agent)}` : "/api/agent-chats", { method: "DELETE" });
  if (state.activeView === "agentchat" && (!agent || _ag().active?.agent === agent)) switchView("chat");
  uiToast(window.t("ag_closed_toast"), "info", 3000);
  await loadAgentChats();
}

function _agTime(it) {
  return formatRelativeTime(new Date((it.mtime || 0) * 1000).toISOString(), { compact: true });
}

function _agFolders(items) {
  const groups = new Map();
  for (const it of items) {
    const key = it.folder_exists ? it.base : "__gone";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(it);
  }
  const sortMode = _sf().sort || "newest";
  const out = [...groups.entries()].map(([key, list]) => {
    const sortedItems = _sfSortItems(
      list,
      (x) => (x.mtime || 0) * 1000,
      (x) => x.title || x.id,
    );
    const times = list.map((x) => x.mtime || 0);
    return {
      key,
      name: key === "__gone" ? window.t("ag_no_folder") : (key.split("/").filter(Boolean).pop() || key),
      path: key === "__gone" ? "" : key,
      items: sortedItems,
      latest: Math.max(...times),
      earliest: Math.min(...times),
    };
  });
  out.sort((a, b) => {
    const goneDiff = (a.key === "__gone") - (b.key === "__gone");
    if (goneDiff) return goneDiff;
    if (sortMode === "oldest") return a.earliest - b.earliest;
    if (sortMode === "name") return a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
    if (sortMode === "count") return (b.items.length - a.items.length) || (b.latest - a.latest);
    return b.latest - a.latest;
  });
  return out;
}

function _agActBtn(text, title, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "ag-act";
  b.title = title;
  b.textContent = text;
  b.onclick = (e) => { e.stopPropagation(); onClick(b); };
  return b;
}

function _sidebarNorm(s) {
  return String(s || "")
    .toLocaleLowerCase()
    .replace(/ı/g, "i")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
}

function _sidebarSearchTokens() {
  const q = _sidebarNorm(state.sidebarSearch || "").trim();
  return q ? q.split(/\s+/).filter(Boolean) : [];
}

function _sidebarMatches(tokens, ...fields) {
  if (!tokens.length) return true;
  const hay = _sidebarNorm(fields.filter(Boolean).join(" "));
  return tokens.every((tk) => hay.includes(tk));
}

function _sf() {
  return state.sidebarFilter;
}

function _sfDateActive() {
  const f = _sf();
  return f.date !== "all" && (f.date !== "custom" || Boolean(f.dateFrom || f.dateTo));
}

function _sfActiveCount() {
  const f = _sf();
  let n = 0;
  if (_sfDateActive()) n++;
  if (f.sources.length) n += f.sources.length;
  if (f.pinned) n++;
  if (f.active) n++;
  if (f.archived) n++;
  if (f.existingFolder) n++;
  if (f.sort !== "newest") n++;
  if (f.view !== "grouped") n++;
  return n;
}

function _sfHasNarrowing() {
  const f = _sf();
  return _sidebarSearchTokens().length > 0
    || _sfDateActive()
    || f.sources.length > 0
    || f.pinned
    || f.active
    || f.archived
    || f.existingFolder;
}

function _sfParseLocalDay(str, endOfDay = false) {
  if (!str) return null;
  const parts = String(str).split("-").map(Number);
  if (parts.length !== 3 || parts.some((x) => Number.isNaN(x))) return null;
  const [y, m, d] = parts;
  return endOfDay
    ? new Date(y, m - 1, d, 23, 59, 59, 999).getTime()
    : new Date(y, m - 1, d, 0, 0, 0, 0).getTime();
}

function _sfSessionTs(s) {
  const raw = s?.updated_at || s?.created_at || "";
  if (!raw) return 0;
  const t = Date.parse(raw);
  return Number.isNaN(t) ? 0 : t;
}

function _sfMatchesDate(tsMs) {
  const f = _sf();
  if (f.date === "all") return true;
  if (!tsMs || Number.isNaN(tsMs)) return false;
  const now = new Date();
  const nowMs = now.getTime();
  if (f.date === "today") {
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    return tsMs >= start;
  }
  if (f.date === "7d") return tsMs >= nowMs - 7 * 86400000;
  if (f.date === "30d") return tsMs >= nowMs - 30 * 86400000;
  if (f.date === "older") return tsMs < nowMs - 30 * 86400000;
  if (f.date === "custom") {
    const fromMs = _sfParseLocalDay(f.dateFrom, false);
    const toMs = _sfParseLocalDay(f.dateTo, true);
    if (fromMs !== null && tsMs < fromMs) return false;
    if (toMs !== null && tsMs > toMs) return false;
    return true;
  }
  return true;
}

function _sfAllowsSource(srcId) {
  const f = _sf();
  return !f.sources.length || f.sources.includes(srcId);
}

function _sfSortItems(list, getTs, getName, getCount = null) {
  const mode = _sf().sort || "newest";
  const copy = [...list];
  copy.sort((a, b) => {
    if (mode === "oldest") {
      const ta = getTs(a) || Number.MAX_SAFE_INTEGER;
      const tb = getTs(b) || Number.MAX_SAFE_INTEGER;
      return ta - tb;
    }
    if (mode === "name") {
      return String(getName(a) || "").localeCompare(String(getName(b) || ""), undefined, { sensitivity: "base" });
    }
    if (mode === "count" && getCount) {
      const diff = getCount(b) - getCount(a);
      if (diff) return diff;
    }
    return (getTs(b) || 0) - (getTs(a) || 0);
  });
  return copy;
}

function _sfAgentChatMatches(it, agent, tokens) {
  const f = _sf();
  if (f.active || f.archived) return false;
  if (f.pinned && !it.pinned) return false;
  if (!_sfAllowsSource(agent.id)) return false;
  if (f.existingFolder && !it.folder_exists) return false;
  if (!_sfMatchesDate((it.mtime || 0) * 1000)) return false;
  return _sidebarMatches(tokens, it.title, it.cwd, it.base, agent.label);
}

function _renderHighlightedText(el, text, tokens) {
  if (!el) return;
  const str = String(text || "");
  el.textContent = "";
  if (!tokens || !tokens.length || !str) {
    el.textContent = str;
    return;
  }
  const chars = Array.from(str);
  let norm = "";
  const map = [];
  for (let i = 0; i < chars.length; i++) {
    const piece = _sidebarNorm(chars[i]);
    for (let k = 0; k < piece.length; k++) {
      norm += piece[k];
      map.push(i);
    }
  }
  const ranges = [];
  for (const tk of tokens) {
    let from = 0;
    while (from < norm.length) {
      const idx = norm.indexOf(tk, from);
      if (idx < 0) break;
      ranges.push([map[idx], map[idx + tk.length - 1] + 1]);
      from = idx + tk.length;
    }
  }
  if (!ranges.length) {
    el.textContent = str;
    return;
  }
  ranges.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const merged = [ranges[0]];
  for (let i = 1; i < ranges.length; i++) {
    const prev = merged[merged.length - 1];
    if (ranges[i][0] <= prev[1]) prev[1] = Math.max(prev[1], ranges[i][1]);
    else merged.push(ranges[i]);
  }
  let cur = 0;
  for (const [s, e] of merged) {
    if (s > cur) el.appendChild(document.createTextNode(chars.slice(cur, s).join("")));
    const mk = document.createElement("mark");
    mk.className = "sb-hl";
    mk.textContent = chars.slice(s, e).join("");
    el.appendChild(mk);
    cur = e;
  }
  if (cur < chars.length) el.appendChild(document.createTextNode(chars.slice(cur).join("")));
}

function updateSidebarSearchEmpty() {
  const empty = $("sidebar-search-empty");
  const countEl = $("sf-count");
  const narrowing = _sfHasNarrowing() || _sf().view === "flat";
  const total = (state.sidebarSearchMatches?.projects || 0) + (state.sidebarSearchMatches?.agents || 0);
  if (empty) empty.classList.toggle("hidden", !narrowing || total > 0);
  if (countEl) {
    countEl.classList.toggle("hidden", !narrowing);
    if (narrowing) countEl.textContent = window.t("sf_results").replace("{n}", total);
  }
}

function syncSidebarSearchChrome() {
  const inp = $("sidebar-search-input");
  const clr = $("sidebar-search-clear");
  const kbd = $("sidebar-search-kbd");
  const hasVal = !!(state.sidebarSearch && state.sidebarSearch.length > 0);
  const focused = inp && document.activeElement === inp;
  clr?.classList.toggle("hidden", !hasVal);
  kbd?.classList.toggle("hidden", hasVal || focused);
}

function _sfDateLabel() {
  const f = _sf();
  if (f.date === "today") return window.t("sf_date_today");
  if (f.date === "7d") return window.t("sf_date_7d");
  if (f.date === "30d") return window.t("sf_date_30d");
  if (f.date === "older") return window.t("sf_date_older");
  if (f.date === "custom") {
    if (f.dateFrom && f.dateTo) return `${f.dateFrom} → ${f.dateTo}`;
    if (f.dateFrom) return `≥ ${f.dateFrom}`;
    if (f.dateTo) return `≤ ${f.dateTo}`;
  }
  return "";
}

function renderSidebarFilterUI() {
  const f = _sf();
  const n = _sfActiveCount();
  const btn = $("sidebar-filter-btn");
  const badge = $("sidebar-filter-badge");
  const panel = $("sidebar-filter-panel");
  const resetBtn = $("sf-reset-btn");
  const strip = $("sidebar-active-filters");

  if (btn) {
    btn.classList.toggle("open", state.sidebarFilterOpen);
    btn.classList.toggle("has-filters", n > 0);
    btn.setAttribute("aria-expanded", state.sidebarFilterOpen ? "true" : "false");
  }
  if (badge) {
    badge.classList.toggle("hidden", n === 0);
    badge.textContent = String(n);
  }
  if (panel) panel.classList.toggle("hidden", !state.sidebarFilterOpen);
  if (resetBtn) resetBtn.classList.toggle("hidden", n === 0);

  document.querySelectorAll("#sf-date-pills [data-sf-date]").forEach((el) => {
    el.classList.toggle("active", el.dataset.sfDate === f.date);
  });
  const fromInp = $("sf-date-from");
  const toInp = $("sf-date-to");
  if (fromInp && fromInp.value !== f.dateFrom) fromInp.value = f.dateFrom;
  if (toInp && toInp.value !== f.dateTo) toInp.value = f.dateTo;

  const srcBox = $("sf-source-pills");
  if (srcBox) {
    srcBox.innerHTML = "";
    const importedAgents = (state.ag?.agents || []).filter((a) => a.imported);
    // Drop stale source selections only after agent chats have loaded
    if (state.ag?.loaded) {
      const validIds = new Set(["blob", ...importedAgents.map((a) => a.id)]);
      f.sources = f.sources.filter((id) => validIds.has(id));
    }

    const addPill = (id, label, iconHtml = "") => {
      const b = document.createElement("button");
      b.type = "button";
      const isActive = id === "all" ? f.sources.length === 0 : f.sources.includes(id);
      b.className = `sf-pill ${isActive ? "active" : ""}`;
      if (iconHtml) b.innerHTML = `${iconHtml}<span></span>`;
      else b.innerHTML = "<span></span>";
      b.querySelector("span:last-child").textContent = label;
      b.onclick = () => {
        if (id === "all") {
          f.sources = [];
        } else {
          const i = f.sources.indexOf(id);
          if (i >= 0) f.sources.splice(i, 1);
          else f.sources.push(id);
        }
        applySidebarFilters();
      };
      srcBox.appendChild(b);
    };
    addPill("all", window.t("sf_source_all"));
    addPill("blob", window.t("sf_source_blob"));
    for (const a of importedAgents) {
      addPill(a.id, a.label, `<span class="ag-icon ag-icon-${escapeHtml(a.id)}">${AG_ICON[a.id] || "◆"}</span>`);
    }
  }

  document.querySelectorAll("#sf-status-pills [data-sf-flag]").forEach((el) => {
    el.classList.toggle("active", !!f[el.dataset.sfFlag]);
  });
  document.querySelectorAll("#sf-sort-pills [data-sf-sort]").forEach((el) => {
    el.classList.toggle("active", el.dataset.sfSort === f.sort);
  });
  document.querySelectorAll("#sf-view-pills [data-sf-view]").forEach((el) => {
    el.classList.toggle("active", el.dataset.sfView === f.view);
  });

  if (strip) {
    strip.innerHTML = "";
    const chips = [];
    if (_sfDateActive()) {
      chips.push({ label: _sfDateLabel(), clear: () => { f.date = "all"; f.dateFrom = ""; f.dateTo = ""; } });
    }
    const agLabels = Object.fromEntries((state.ag?.agents || []).map((a) => [a.id, a.label]));
    for (const sid of f.sources) {
      const lbl = sid === "blob" ? window.t("sf_source_blob") : (agLabels[sid] || sid);
      chips.push({ label: lbl, clear: () => { f.sources = f.sources.filter((x) => x !== sid); } });
    }
    if (f.pinned) chips.push({ label: window.t("sf_pinned"), clear: () => { f.pinned = false; } });
    if (f.active) chips.push({ label: window.t("sf_active"), clear: () => { f.active = false; } });
    if (f.archived) chips.push({ label: window.t("sf_archived"), clear: () => { f.archived = false; } });
    if (f.existingFolder) chips.push({ label: window.t("sf_existing_folder"), clear: () => { f.existingFolder = false; } });
    if (f.sort !== "newest") {
      chips.push({ label: window.t(`sf_sort_${f.sort}`), clear: () => { f.sort = "newest"; } });
    }
    if (f.view !== "grouped") {
      chips.push({ label: window.t("sf_view_flat"), clear: () => { f.view = "grouped"; } });
    }
    strip.classList.toggle("hidden", chips.length === 0);
    for (const ch of chips) {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "sf-chip";
      el.innerHTML = `<span class="sf-chip-lbl"></span><span class="sf-chip-x" aria-hidden="true">✕</span>`;
      el.querySelector(".sf-chip-lbl").textContent = ch.label;
      el.onclick = () => { ch.clear(); applySidebarFilters(); };
      strip.appendChild(el);
    }
    if (chips.length > 1) {
      const r = document.createElement("button");
      r.type = "button";
      r.className = "sf-chip-reset";
      r.textContent = window.t("sf_reset");
      r.onclick = () => resetSidebarFilters();
      strip.appendChild(r);
    }
  }
}

function applySidebarFilters() {
  state.sidebarFlatLimit = 60;
  renderSidebarFilterUI();
  renderProjectsTree();
  renderAgentChats();
  renderSidebarFlatResults();
}

function resetSidebarFilters() {
  Object.assign(state.sidebarFilter, {
    date: "all",
    dateFrom: "",
    dateTo: "",
    sources: [],
    pinned: false,
    active: false,
    archived: false,
    existingFolder: false,
    sort: "newest",
    view: "grouped",
  });
  applySidebarFilters();
}

function setSidebarSearch(val) {
  state.sidebarSearch = String(val || "");
  const inp = $("sidebar-search-input");
  if (inp && inp.value !== state.sidebarSearch) inp.value = state.sidebarSearch;
  syncSidebarSearchChrome();
  state.sidebarFlatLimit = 60;
  renderProjectsTree();
  renderAgentChats();
  renderSidebarFlatResults();
}

function renderSidebarFlatResults() {
  const box = $("sidebar-flat-results");
  if (!box) return;
  const f = _sf();
  if (f.view !== "flat") {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const tokens = _sidebarSearchTokens();
  const activeSid = state.activeView === "chat" && state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "";
  const ag = _ag();
  const projects = state.projects || [];
  const projById = Object.fromEntries(projects.map((p) => [p.id, p]));
  const items = [];

  if (_sfAllowsSource("blob")) {
    const allSess = state.sessionsByPersona.age || [];
    for (const s of allSess) {
      if (f.archived ? !s.archived : s.archived) continue;
      if (f.pinned && !s.pinned) continue;
      const act = getChatActivityState(s);
      if (f.active && act.kind === "idle") continue;
      const ts = _sfSessionTs(s);
      if (!_sfMatchesDate(ts)) continue;
      const proj = s.project_id ? projById[s.project_id] : null;
      if (!_sidebarMatches(tokens, s.title, proj?.name, proj?.workspace_dir)) continue;
      items.push({
        kind: "blob",
        id: s.id,
        title: s.title || s.id.slice(0, 8),
        folder: proj?.name || "",
        tooltip: proj?.workspace_dir || s.title || "",
        ts,
        pinned: !!s.pinned,
        session: s,
        projId: s.project_id || null,
        act,
      });
    }
  }

  if (!f.active && !f.archived) {
    for (const a of (ag.agents || []).filter((x) => x.imported)) {
      for (const it of (a.items || [])) {
        if (!_sfAgentChatMatches(it, a, tokens)) continue;
        const folder = it.folder_exists
          ? ((it.base || "").split("/").filter(Boolean).pop() || it.base || "")
          : window.t("ag_no_folder");
        items.push({
          kind: "agent",
          agent: a.id,
          agentLabel: a.label,
          id: it.id,
          title: it.title || it.id.slice(0, 8),
          folder,
          tooltip: `${a.label} · ${it.cwd || ""}`,
          ts: (it.mtime || 0) * 1000,
          pinned: !!it.pinned,
          item: it,
        });
      }
    }
  }

  const sorted = _sfSortItems(items, (x) => x.ts, (x) => x.title);
  state.sidebarSearchMatches.projects = sorted.length;
  state.sidebarSearchMatches.agents = 0;
  updateSidebarSearchEmpty();

  box.innerHTML = "";
  box.classList.toggle("hidden", sorted.length === 0);
  if (!sorted.length) return;

  const head = document.createElement("div");
  head.className = "nav-label-row";
  head.innerHTML = `<span class="nav-label"></span><span class="ag-count">${sorted.length}</span>`;
  head.querySelector(".nav-label").textContent = window.t("sf_view_flat").toUpperCase();
  box.appendChild(head);

  const list = document.createElement("div");
  list.className = "sf-flat-list";
  const shown = sorted.slice(0, state.sidebarFlatLimit);
  for (const entry of shown) {
    const row = document.createElement("div");
    const isAct = entry.kind === "blob"
      ? entry.id === activeSid
      : (state.activeView === "agentchat" && ag.active?.agent === entry.agent && ag.active?.id === entry.id);
    row.className = `proj-chat-row sf-flat-row ${isAct ? "active" : ""}`;
    row.title = entry.tooltip;
    const iso = entry.ts ? new Date(entry.ts).toISOString() : "";
    const rel = iso ? formatRelativeTime(iso, { compact: true }) : "";
    const iconHtml = entry.kind === "agent"
      ? `<span class="ag-icon ag-icon-${escapeHtml(entry.agent)}" title="${escapeHtml(entry.agentLabel)}">${AG_ICON[entry.agent] || "◆"}</span>`
      : `<span class="pinned-chat-ico" aria-hidden="true">&lt;/&gt;</span>`;
    row.innerHTML = `
      <span class="proj-chat-left">
        ${iconHtml}
        ${entry.pinned ? PROJ_PIN_SVG : ""}
        <span class="proj-chat-title"></span>
        ${entry.folder ? `<span class="pinned-proj-tag"></span>` : ""}
      </span>
      <span class="proj-chat-time"></span>
    `;
    _renderHighlightedText(row.querySelector(".proj-chat-title"), entry.title, tokens);
    const ftag = row.querySelector(".pinned-proj-tag");
    if (ftag) {
      ftag.title = entry.folder;
      _renderHighlightedText(ftag, entry.folder, tokens);
    }
    const tEl = row.querySelector(".proj-chat-time");
    tEl.textContent = rel;
    if (iso) tEl.title = formatFullTimestamp(iso);
    row.onclick = () => {
      if (entry.kind === "agent") {
        openAgentChat(entry.agent, entry.id);
      } else {
        if (entry.session.unread || state.unseenErrorSessions.has(entry.id)) {
          api(`/api/personas/age/sessions/${encodeURIComponent(entry.id)}`, { method: "PATCH", body: { unread: false } }).catch(() => {});
          setSessionUnreadLocal(entry.id, false);
          updateWindowTitleBadges();
        }
        openAgentProjectChat(entry.id, entry.projId);
      }
    };
    list.appendChild(row);
  }
  box.appendChild(list);

  if (sorted.length > state.sidebarFlatLimit) {
    const left = sorted.length - state.sidebarFlatLimit;
    const more = document.createElement("button");
    more.type = "button";
    more.className = "sf-flat-more";
    more.textContent = window.t("sf_show_more").replace("{n}", left);
    more.onclick = () => {
      state.sidebarFlatLimit += 80;
      renderSidebarFlatResults();
    };
    box.appendChild(more);
  }
}

function renderAgentChats() {
  const root = $("agent-chats-root");
  if (!root) return;
  const ag = _ag();
  const f = _sf();
  const tokens = _sidebarSearchTokens();
  const narrowing = _sfHasNarrowing();
  renderSidebarFilterUI();
  root.innerHTML = "";
  if (f.view === "flat") {
    renderSidebarFlatResults();
    return;
  }
  const shown = ag.agents.filter((a) => a.available || a.imported);
  if (!shown.length) {
    state.sidebarSearchMatches.agents = 0;
    updateSidebarSearchEmpty();
    return;
  }
  const imported = shown.filter((a) => a.imported);
  if (f.active || f.archived) {
    state.sidebarSearchMatches.agents = 0;
    updateSidebarSearchEmpty();
    return;
  }
  const filteredImported = narrowing
    ? imported
        .map((a) => ({
          ...a,
          items: (a.items || []).filter((it) => _sfAgentChatMatches(it, a, tokens)),
        }))
        .filter((a) => a.items.length > 0)
    : imported;

  state.sidebarSearchMatches.agents = narrowing
    ? filteredImported.reduce((sum, a) => sum + a.items.length, 0)
    : 0;
  updateSidebarSearchEmpty();
  if (narrowing && !filteredImported.length) return;

  const sec = document.createElement("div");
  sec.className = "sidebar-section ag-section";
  // one header for every agent: Import brings them all in, ⟳ again, ✕ closes them all
  const head = document.createElement("div");
  head.className = "nav-label-row ag-head";
  head.innerHTML = `<span class="nav-label"></span><span class="ag-actions"></span>`;
  head.querySelector(".nav-label").textContent = window.t("ag_section");
  const acts = head.querySelector(".ag-actions");
  if (imported.length) {
    acts.append(
      _agActBtn("⟳", window.t("ag_refresh"), (b) => importAgentChats(null, b)),
      _agActBtn("✕", window.t("ag_close_title"), () => closeAgentChats(null)),
    );
  } else {
    const imp = document.createElement("button");
    imp.type = "button";
    imp.className = "ag-import-btn";
    imp.title = window.t("ag_import_title").replace("{agents}", shown.map((a) => a.label).join(", "));
    imp.textContent = window.t("ag_import");
    imp.onclick = () => importAgentChats(null, imp);
    acts.appendChild(imp);
  }
  sec.appendChild(head);

  for (const a of filteredImported) {
    const open = narrowing ? true : ag.open[a.id] === true;
    const row = document.createElement("div");
    row.className = `ag-agent ${open ? "open" : ""}`;
    row.innerHTML = `
      <button type="button" class="ag-agent-toggle">
        <span class="ag-chev">${open ? "▾" : "▸"}</span>
        <span class="ag-icon ag-icon-${escapeHtml(a.id)}">${AG_ICON[a.id] || "◆"}</span>
        <span class="ag-agent-name"></span>
        <span class="ag-count">${a.items.length}</span>
      </button>`;
    _renderHighlightedText(row.querySelector(".ag-agent-name"), a.label, tokens);
    row.querySelector(".ag-agent-toggle").onclick = () => {
      if (narrowing) return;
      ag.open[a.id] = !open;
      _agSaveOpen();
      renderAgentChats();
    };
    row.appendChild(_agActBtn("✕", window.t("ag_close_one").replace("{agent}", a.label), () => closeAgentChats(a.id)));
    sec.appendChild(row);
    if (!open) continue;
    const list = document.createElement("div");
    list.className = "ag-folders";
    if (!a.items.length) list.innerHTML = `<div class="muted small" style="padding:3px 22px;">${escapeHtml(window.t("ag_none"))}</div>`;

    const pinnedItems = _sfSortItems(
      (a.items || []).filter((it) => it.pinned),
      (x) => (x.mtime || 0) * 1000,
      (x) => x.title || x.id,
    );
    if (pinnedItems.length) {
      const pkey = `${a.id}|__pinned`;
      const popen = (narrowing || f.pinned) ? true : (ag.open[pkey] !== false);
      const pr = document.createElement("button");
      pr.type = "button";
      pr.className = `ag-folder ag-pinned-folder ${popen ? "open" : ""}`;
      pr.innerHTML = `<span class="ag-chev">${popen ? "▾" : "▸"}</span>${PROJ_PIN_SVG}<span class="ag-folder-name"></span><span class="ag-count">${pinnedItems.length}</span>`;
      pr.querySelector(".ag-folder-name").textContent = window.t("ag_pinned");
      pr.onclick = () => {
        if (narrowing || f.pinned) return;
        ag.open[pkey] = !popen;
        _agSaveOpen();
        renderAgentChats();
      };
      list.appendChild(pr);
      if (popen) {
        const pall = narrowing || f.pinned || !!ag.showAll[pkey];
        const pLimit = Math.max(AG_SHOW, 10);
        for (const it of pall ? pinnedItems : pinnedItems.slice(0, pLimit)) {
          const r = document.createElement("div");
          const isActive = state.activeView === "agentchat" && ag.active?.agent === a.id && ag.active?.id === it.id;
          const fldName = it.folder_exists
            ? ((it.base || "").split("/").filter(Boolean).pop() || it.base || "")
            : window.t("ag_no_folder");
          r.className = `proj-chat-row ag-row ag-pinned-row ${isActive ? "active" : ""}`;
          r.title = it.cwd;
          r.innerHTML = `
            <span class="proj-chat-left">
              ${PROJ_PIN_SVG}
              <span class="proj-chat-title"></span>
              ${fldName ? `<span class="pinned-proj-tag"></span>` : ""}
            </span>
            <span class="proj-chat-time"></span>`;
          _renderHighlightedText(r.querySelector(".proj-chat-title"), it.title || it.id.slice(0, 8), tokens);
          const ptag = r.querySelector(".pinned-proj-tag");
          if (ptag) {
            ptag.title = fldName;
            _renderHighlightedText(ptag, fldName, tokens);
          }
          r.querySelector(".proj-chat-time").textContent = _agTime(it);
          r.onclick = () => openAgentChat(a.id, it.id);
          list.appendChild(r);
        }
        if (!pall && pinnedItems.length > pLimit) {
          const more = document.createElement("button");
          more.type = "button";
          more.className = "ag-more";
          more.textContent = window.t("ag_show_more").replace("{n}", pinnedItems.length);
          more.onclick = () => { ag.showAll[pkey] = true; renderAgentChats(); };
          list.appendChild(more);
        }
      }
    }

    const folders = f.pinned ? [] : _agFolders(a.items);
    const autoExpandFolders = tokens.length > 0 || (narrowing && folders.length <= 10);
    for (const fld of folders) {
      const fkey = `${a.id}|${fld.key}`;
      const fopen = autoExpandFolders ? true : !!ag.open[fkey];
      const fr = document.createElement("button");
      fr.type = "button";
      fr.className = `ag-folder ${fopen ? "open" : ""}`;
      fr.title = fld.path;
      fr.innerHTML = `<span class="ag-chev">${fopen ? "▾" : "▸"}</span>${fld.key === "__gone" ? "" : SVG.folder}<span class="ag-folder-name"></span><span class="ag-count">${fld.items.length}</span>`;
      _renderHighlightedText(fr.querySelector(".ag-folder-name"), fld.name, tokens);
      fr.onclick = () => {
        if (autoExpandFolders) return;
        ag.open[fkey] = !fopen;
        _agSaveOpen();
        renderAgentChats();
      };
      list.appendChild(fr);
      if (!fopen) continue;
      const all = narrowing || !!ag.showAll[fkey];
      for (const it of all ? fld.items : fld.items.slice(0, AG_SHOW)) {
        const r = document.createElement("div");
        const isActive = state.activeView === "agentchat" && ag.active?.agent === a.id && ag.active?.id === it.id;
        r.className = `proj-chat-row ag-row ${isActive ? "active" : ""}`;
        r.title = it.cwd;
        r.innerHTML = `<span class="proj-chat-left">${it.pinned ? PROJ_PIN_SVG : ""}<span class="proj-chat-title"></span></span><span class="proj-chat-time"></span>`;
        _renderHighlightedText(r.querySelector(".proj-chat-title"), it.title || it.id.slice(0, 8), tokens);
        r.querySelector(".proj-chat-time").textContent = _agTime(it);
        r.onclick = () => openAgentChat(a.id, it.id);
        list.appendChild(r);
      }
      if (!all && fld.items.length > AG_SHOW) {
        const more = document.createElement("button");
        more.type = "button";
        more.className = "ag-more";
        more.textContent = window.t("ag_show_more").replace("{n}", fld.items.length);
        more.onclick = () => { ag.showAll[fkey] = true; renderAgentChats(); };
        list.appendChild(more);
      }
    }
    sec.appendChild(list);
  }
  root.appendChild(sec);
}

/* An imported chat drawn like the agent's own app: your messages in bubbles, the agent's replies as plain text,
   each run of tool steps as one line ("Ran 2 commands, read 3 files, and 2 more actions") that opens into every
   step with its command or file and the start of its output; a date line where the day changes. */
const AG_STEP_ICON = { command: "›_", read: "▤", search: "⌕", edit: "✎", web: "◍", browser: "◫", agent: "◉", plan: "☑", memory: "◈", other: "•" };
const AG_STEP_ORDER = ["command", "read", "edit", "search", "web", "browser", "agent", "memory", "plan"];

function _agStepsLabel(tools) {
  const counts = {};
  const first = {};
  tools.forEach((x, i) => {
    const k = AG_STEP_ORDER.includes(x.kind) ? x.kind : "other";
    counts[k] = (counts[k] || 0) + 1;
    if (!(k in first)) first[k] = i;
  });
  const named = Object.keys(counts).filter((k) => k !== "other")
    .sort((p, q) => counts[q] - counts[p] || first[p] - first[q]);
  const shown = named.slice(0, 2);
  const rest = tools.length - shown.reduce((n, k) => n + counts[k], 0);
  const bits = shown.map((k) => (counts[k] === 1 ? window.t(`ag_k_${k}_1`) : window.t(`ag_k_${k}_n`).replace("{n}", counts[k])));
  if (rest > 0) bits.push(rest === 1 ? window.t("ag_k_more_1") : window.t("ag_k_more_n").replace("{n}", rest));
  const and = window.t("ag_and");
  let text = bits.length < 3 ? bits.join(` ${and} `) : `${bits.slice(0, -1).join(", ")}${window.getUiLang() === "en" ? "," : ""} ${and} ${bits[bits.length - 1]}`;
  text = text.charAt(0).toLocaleUpperCase() + text.slice(1);
  return text;
}

function _agImgUrl(agent, cid, img) {
  return `/api/agent-chats/${encodeURIComponent(agent)}/${encodeURIComponent(cid)}/image?u=${encodeURIComponent(img.u)}&n=${img.n}`;
}

function _agThumbs(agent, cid, imgs, cls) {
  const wrap = document.createElement("div");
  wrap.className = cls;
  for (const img of imgs) {
    const el = document.createElement("img");
    el.loading = "lazy";
    el.alt = "";
    el.src = _agImgUrl(agent, cid, img);
    el.onerror = () => {
      // the agent kept only a path to the picture and the file is gone (often a temporary paste)
      const gone = document.createElement("span");
      gone.className = "ag-img-gone";
      gone.textContent = "🖼";
      gone.title = window.t("ag_img_gone");
      el.replaceWith(gone);
    };
    el.onclick = (ev) => { ev.stopPropagation(); openLightbox(el.src); };
    wrap.appendChild(el);
  }
  return wrap;
}

function _agSteps(tools, agent, cid) {
  const box = document.createElement("div");
  box.className = "ag-steps";
  const head = document.createElement("button");
  head.type = "button";
  head.className = "ag-steps-head";
  head.innerHTML = `<span class="ag-steps-label"></span>${SVG.chevRight}`;
  head.querySelector(".ag-steps-label").textContent = _agStepsLabel(tools);
  const list = document.createElement("div");
  list.className = "ag-steps-list hidden";
  for (const x of tools) {
    const row = document.createElement("div");
    row.className = `ag-step${x.error ? " error" : ""}`;
    const rh = document.createElement("button");
    rh.type = "button";
    rh.className = "ag-step-head";
    rh.innerHTML = `<span class="ag-step-ico"></span><span class="ag-step-name"></span><span class="ag-step-detail"></span>`;
    rh.querySelector(".ag-step-ico").textContent = AG_STEP_ICON[x.kind] || AG_STEP_ICON.other;
    rh.querySelector(".ag-step-name").textContent = x.name || "";
    rh.querySelector(".ag-step-detail").textContent = x.detail || "";
    row.appendChild(rh);
    if (x.images?.length) row.appendChild(_agThumbs(agent, cid, x.images, "ag-step-imgs"));
    if (x.result) {
      const out = document.createElement("pre");
      out.className = "ag-step-out hidden";
      out.textContent = x.result;
      rh.classList.add("has-out");
      rh.onclick = () => out.classList.toggle("hidden");
      row.appendChild(out);
    }
    list.appendChild(row);
  }
  head.onclick = () => head.classList.toggle("open", list.classList.toggle("hidden") === false);
  const top = document.createElement("div");
  top.className = "ag-steps-top";
  top.appendChild(head);
  const pics = tools.flatMap((x) => x.images || []).slice(0, 4);
  if (pics.length) top.appendChild(_agThumbs(agent, cid, pics, "ag-steps-thumbs"));
  box.append(top, list);
  return box;
}

function _agDayLabel(d) {
  const lang = window.getUiLang ? window.getUiLang() : undefined;
  return d.toLocaleDateString(lang, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}

function _agRenderMessages(box, messages, agent, cid, label) {
  let lastDay = "";
  let prevRole = "";
  for (const m of messages) {
    if (m.ts) {
      const d = new Date(m.ts);
      if (!Number.isNaN(d.getTime())) {
        const day = d.toDateString();
        if (day !== lastDay) {
          const sep = document.createElement("div");
          sep.className = "ag-day";
          sep.innerHTML = "<span></span>";
          sep.querySelector("span").textContent = _agDayLabel(d);
          box.appendChild(sep);
          lastDay = day;
          prevRole = "";
        }
      }
    }
    const turn = document.createElement("div");
    if (m.role === "summary") {
      // the agent summarised the chat so far when it ran out of room: a step line you can open
      turn.className = "msg-turn assistant-turn ag-turn";
      const wrap = document.createElement("div");
      wrap.className = "ag-steps";
      const b = document.createElement("button");
      b.type = "button";
      b.className = "ag-steps-head";
      b.innerHTML = `<span class="ag-steps-label"></span>${SVG.chevRight}`;
      b.querySelector(".ag-steps-label").textContent = window.t("ag_summary").replace("{agent}", label);
      const body = document.createElement("div");
      body.className = "ag-summary-text hidden";
      body.textContent = m.text;
      b.onclick = () => { body.classList.toggle("hidden"); b.classList.toggle("open"); };
      wrap.append(b, body);
      turn.appendChild(wrap);
      if (prevRole === "assistant") turn.classList.add("ag-cont");
      prevRole = "assistant";
    } else if (m.role === "user") {
      turn.className = "msg-turn user-turn ag-turn";
      const bubble = document.createElement("div");
      bubble.className = "msg-bubble-user ag-user";
      if (m.images?.length) bubble.appendChild(_agThumbs(agent, cid, m.images, "ag-user-imgs"));
      if (m.text) {
        const t = document.createElement("div");
        t.className = "ag-user-text ag-clamp";
        t.textContent = m.text;
        bubble.appendChild(t);
        const more = document.createElement("button");
        more.type = "button";
        more.className = "ag-more hidden";
        more.textContent = window.t("ag_show_more_text");
        more.onclick = () => {
          const open = t.classList.toggle("ag-clamp") === false;
          more.textContent = window.t(open ? "ag_show_less_text" : "ag_show_more_text");
        };
        bubble.appendChild(more);
      }
      turn.appendChild(bubble);
      const foot = document.createElement("div");
      foot.className = "msg-foot-actions";
      const copyBtn = document.createElement("button");
      copyBtn.className = "msg-icon-btn";
      copyBtn.title = window.t("copy");
      copyBtn.innerHTML = SVG.copy;
      copyBtn.onclick = async () => {
        await copyText(m.text || "");
        copyBtn.innerHTML = SVG.check;
        setTimeout(() => (copyBtn.innerHTML = SVG.copy), 1500);
      };
      foot.appendChild(copyBtn);
      if (m.ts) {
        const tm = document.createElement("span");
        tm.className = "msg-time";
        tm.title = formatFullTimestamp(m.ts);
        tm.textContent = new Date(m.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        foot.appendChild(tm);
      }
      turn.appendChild(foot);
      prevRole = "user";
    } else {
      turn.className = "msg-turn assistant-turn ag-turn";
      if (prevRole === "assistant") turn.classList.add("ag-cont");
      const plain = document.createElement("div");
      plain.className = "msg-assistant-plain";
      if (m.ts) plain.title = formatFullTimestamp(m.ts);
      if (m.text) {
        const body = document.createElement("div");
        body.className = "msg-body md";
        body.innerHTML = renderMarkdown(m.text);
        plain.appendChild(body);
      }
      if ((m.tools || []).length) plain.appendChild(_agSteps(m.tools.map((x) => (typeof x === "string" ? { name: x, kind: "other" } : x)), agent, cid));
      turn.appendChild(plain);
      prevRole = "assistant";
    }
    box.appendChild(turn);
  }
  // long messages of yours fold to a few lines with "Show more", as in the agent's app
  requestAnimationFrame(() => {
    box.querySelectorAll(".ag-user-text.ag-clamp").forEach((t) => {
      if (t.scrollHeight > t.clientHeight + 4) t.parentElement.querySelector(".ag-more")?.classList.remove("hidden");
    });
    box.scrollTop = box.scrollHeight;
    _updateScrollNavPair(box, $("ag-scroll-top-btn"), $("ag-scroll-bottom-btn"));
  });
}

async function openAgentChat(agent, cid, limit = 300) {
  const ag = _ag();
  ag.active = { agent, id: cid };
  const a = ag.agents.find((x) => x.id === agent);
  const it = a?.items.find((x) => x.id === cid);
  switchView("agentchat");
  renderAgentChats();
  $("ag-view-kicker").textContent = a?.label || "";
  $("ag-view-icon").textContent = AG_ICON[agent] || "◆";
  $("ag-view-title").textContent = it?.title || "";
  $("ag-view-path").textContent = it?.cwd || "";
  const when = it?.mtime ? new Date(it.mtime * 1000).toISOString() : "";
  $("ag-view-when").textContent = when ? `${window.t("ag_last_used")}: ${formatFullTimestamp(when)}` : "";
  $("ag-view-note").textContent = window.t("ag_readonly").replace("{agent}", a?.label || "");
  const box = $("ag-view-msgs");
  box.innerHTML = `<div class="muted small ag-loading">${escapeHtml(window.t("ag_loading"))}</div>`;
  let tr;
  try {
    tr = await api(`/api/agent-chats/${encodeURIComponent(agent)}/${encodeURIComponent(cid)}?limit=${limit}`);
  } catch (err) {
    box.innerHTML = "";
    uiToast(err.message || String(err), "error");
    return;
  }
  if (ag.active?.id !== cid) return;
  if (tr.title) $("ag-view-title").textContent = tr.title;
  box.innerHTML = "";
  if (tr.omitted) {
    const om = document.createElement("div");
    om.className = "ag-omitted";
    om.innerHTML = `<span></span> <button type="button" class="btn-ghost small"></button>`;
    om.querySelector("span").textContent = window.t("ag_omitted").replace("{n}", tr.omitted);
    const b = om.querySelector("button");
    b.textContent = window.t("ag_load_all");
    b.onclick = () => openAgentChat(agent, cid, 2000);
    box.appendChild(om);
  }
  _agRenderMessages(box, tr.messages || [], agent, cid, a?.label || "");
  box.scrollTop = box.scrollHeight;
  $("ag-copy-btn").onclick = async () => { await copyText(tr.command); uiToast(window.t("ag_copied"), "success", 2200); };
  $("ag-resume-btn").onclick = async () => {
    try {
      const r = await api(`/api/agent-chats/${encodeURIComponent(agent)}/${encodeURIComponent(cid)}/resume`, { method: "POST" });
      if (r.ok) uiToast(window.t("ag_terminal_opened"), "success", 3000);
      else { await copyText(r.command); uiToast(`${r.error} — ${window.t("ag_copied")}`, "warn", 6000); }
    } catch (err) { uiToast(err.message || String(err), "error"); }
  };
  const contWrap = $("ag-continue-wrap");
  const modelSel = $("ag-model-select");
  const effortSel = $("ag-effort-select");
  const blobBtn = $("ag-blob-btn");
  if (contWrap && blobBtn) {
    const canBlob = Boolean(tr.cli_id);
    contWrap.classList.toggle("hidden", !canBlob);
    blobBtn.disabled = false;
    blobBtn.title = tr.cli_installed ? "" : `${a?.label || agent} CLI not detected yet — install it or set its path in Settings → Providers & Keys`;
    const cliModels = Array.isArray(tr.cli_models) && tr.cli_models.length
      ? tr.cli_models
      : [{ name: "default", label: "Default", tier: "Auto", effort_levels: [], effort_fixed: true }];

    const syncAgEffort = () => {
      if (!effortSel || !modelSel) return;
      const chosen = cliModels.find((m) => m.name === modelSel.value) || cliModels[0];
      const lvls = Array.isArray(chosen?.effort_levels) ? chosen.effort_levels : [];
      effortSel.innerHTML = "";
      if (!lvls.length || chosen?.effort_fixed) {
        const opt = document.createElement("option");
        opt.value = "default";
        opt.textContent = "Effort: Default";
        effortSel.appendChild(opt);
        effortSel.disabled = true;
        effortSel.title = "This model uses a fixed reasoning profile";
        return;
      }
      effortSel.disabled = false;
      effortSel.title = "Reasoning effort for the selected model";
      const rec = chosen.default_effort || lvls.find((l) => l.recommended)?.id || lvls[0].id;
      for (const l of lvls) {
        const opt = document.createElement("option");
        opt.value = l.id;
        opt.textContent = `Effort: ${l.label}`;
        if (l.id === rec) opt.selected = true;
        effortSel.appendChild(opt);
      }
    };

    if (modelSel) {
      modelSel.innerHTML = "";
      for (const m of cliModels) {
        const opt = document.createElement("option");
        opt.value = m.name;
        const badge = m.tier && m.tier !== "Auto" ? ` [${m.tier}]` : "";
        opt.textContent = `${m.label || m.name}${badge}`;
        modelSel.appendChild(opt);
      }
      modelSel.onchange = syncAgEffort;
      syncAgEffort();
    }

    blobBtn.onclick = async () => {
      blobBtn.disabled = true;
      try {
        const chosenModel = modelSel ? modelSel.value : "default";
        const chosenEffort = effortSel && !effortSel.disabled ? effortSel.value : "default";
        const res = await api(`/api/agent-chats/${encodeURIComponent(agent)}/${encodeURIComponent(cid)}/continue-in-blob`, {
          method: "POST",
          body: { model: chosenModel, effort: chosenEffort },
        });
        const sess = res.session;
        if (sess?.id) {
          state.activeSessionByPersona.age = sess.id;
          localStorage.setItem("my_assistant_session_age", sess.id);
          if (!state.remoteProviders.length) await loadRemoteProviders();
          await loadPersonaSessions("age");
          await openAgentProjectChat(sess.id, sess.project_id || null);
          syncEffortAndPermUI();
          uiToast((window.t("ag_continued_in_blob") || "Opened in Blob").replace("{agent}", a?.label || agent), "success", 3500);
          $("chat-input")?.focus();
        }
      } catch (err) {
        uiToast(err.message || String(err), "error", 5000);
      } finally {
        blobBtn.disabled = false;
      }
    };
  }
}

function startInlineRename(titleEl, currentValue, onCommit) {
  if (!titleEl || titleEl.dataset.renaming === "1") return;
  const orig = String(currentValue || titleEl.textContent || "").trim();
  titleEl.dataset.renaming = "1";
  const parentRow = titleEl.closest(".proj-head, .proj-chat-row");
  parentRow?.classList.add("is-renaming");

  const inp = document.createElement("input");
  inp.type = "text";
  inp.className = "inline-rename-input";
  inp.value = orig;
  inp.autocomplete = "off";
  inp.spellcheck = false;

  // Replace span text with inline input right in place (zero modal / zero backdrop blur!)
  const prevText = titleEl.textContent;
  titleEl.textContent = "";
  titleEl.appendChild(inp);

  let finished = false;
  const finish = async (save) => {
    if (finished) return;
    finished = true;
    const next = inp.value.trim();
    delete titleEl.dataset.renaming;
    parentRow?.classList.remove("is-renaming");
    titleEl.textContent = (save && next) ? next : prevText;
    if (save && next && next !== orig) {
      try {
        await onCommit(next);
      } catch (e) {
        titleEl.textContent = prevText;
        uiToast(`Rename failed: ${e.message}`, "error", 3200);
      }
    }
  };

  inp.onclick = (e) => e.stopPropagation();
  inp.ondblclick = (e) => e.stopPropagation();
  inp.onmousedown = (e) => e.stopPropagation();
  inp.onkeydown = (e) => {
    e.stopPropagation();
    if (e.key === "Enter") {
      e.preventDefault();
      finish(true);
    } else if (e.key === "Escape") {
      e.preventDefault();
      finish(false);
    }
  };
  inp.onblur = () => finish(true);

  requestAnimationFrame(() => {
    inp.focus();
    const len = inp.value.length;
    inp.setSelectionRange(len, len); // Blinking caret right at the end of the name!
  });
}

const CODING_TOOL_NAMES = new Set([
  "write_file", "append_file", "patch_file", "multi_edit_file",
  "run_shell", "git_write", "file_ops",
  "blender_exec_python", "blob_matter_action", "call_app_api",
]);

function isCodingToolName(toolName) {
  const clean = String(toolName || "").replace(/^\[[^\]]+\]\s*/, "").trim();
  return CODING_TOOL_NAMES.has(clean);
}

function getChatActivityState(s) {
  if (!s || !s.id) return { kind: "idle", tooltip: "" };
  const waitKind = state.waitingSessions?.[s.id];
  if (waitKind) {
    const wLbl = waitKind === "question" ? "Waiting for your choice"
      : waitKind === "watcher" ? "Watching condition / waiting for you"
      : "Waiting for approval";
    return { kind: "waiting", tooltip: wLbl };
  }
  const run = state.runningSessions?.[s.id];
  if (run) {
    const toolPart = run.tool ? ` · ${run.tool}` : "";
    const mdlPart = run.model ? ` (${formatModelDisplayName(run.backend || "ollama", run.model)})` : "";
    if (run.isCoding) {
      return { kind: "coding", tooltip: `Coding / executing${mdlPart}${toolPart}` };
    }
    return { kind: "working", tooltip: `Working${mdlPart}${toolPart}` };
  }
  if (s.unread) {
    if (state.unseenErrorSessions?.has(s.id)) {
      return { kind: "unread_error", tooltip: "Finished with error (unread)" };
    }
    return { kind: "unread", tooltip: "Finished — unread reply" };
  }
  return { kind: "idle", tooltip: "" };
}

function renderChatRightStatusHtml(act, relTxt, activeIso, fullTs) {
  if (act.kind === "waiting") {
    return `<span class="chat-status-badge waiting" title="${escapeHtml(act.tooltip)}"><span class="cs-dot"></span></span>`;
  }
  if (act.kind === "coding" || act.kind === "working") {
    return `<span class="chat-live-grid ${act.kind}" title="${escapeHtml(act.tooltip)}" aria-label="${escapeHtml(act.tooltip)}"><i></i><i></i><i></i><i></i></span>`;
  }
  if (relTxt) {
    return `<span class="proj-chat-time" data-rel-ts="${escapeHtml(activeIso)}" data-rel-compact="1" title="${escapeHtml(fullTs)}">${escapeHtml(relTxt)}</span>`;
  }
  return "";
}

function renderChatLeftBadgeHtml(act) {
  if (act.kind === "waiting") {
    return `<span class="proj-chat-status-dot waiting" title="${escapeHtml(act.tooltip)}"></span>`;
  }
  if (act.kind === "coding") {
    return `<span class="proj-chat-status-dot coding" title="${escapeHtml(act.tooltip)}"></span>`;
  }
  if (act.kind === "working") {
    return `<span class="proj-chat-status-dot working" title="${escapeHtml(act.tooltip)}"></span>`;
  }
  if (act.kind === "unread_error") {
    return `<span class="proj-chat-status-dot unread-err" title="${escapeHtml(act.tooltip)}"></span>`;
  }
  if (act.kind === "unread") {
    return `<span class="proj-chat-status-dot unread-done" title="${escapeHtml(act.tooltip)}"></span>`;
  }
  return "";
}

function setSessionUnreadLocal(sid, unread, { isError = false } = {}) {
  if (!sid) return;
  for (const s of (state.sessionsByPersona?.age || [])) {
    if (s.id === sid) s.unread = Boolean(unread);
  }
  for (const p of (state.projects || [])) {
    for (const s of (p.sessions || [])) {
      if (s.id === sid) s.unread = Boolean(unread);
    }
  }
  if (unread && isError) state.unseenErrorSessions.add(sid);
  else if (!unread) state.unseenErrorSessions.delete(sid);
}

function updateWindowTitleBadges() {
  const runCnt = Object.keys(state.runningSessions || {}).length;
  const waitCnt = Object.keys(state.waitingSessions || {}).length;
  const unreadCnt = (state.sessionsByPersona?.age || []).filter((s) => s.unread && !s.archived).length;
  const tags = [];
  if (waitCnt > 0) tags.push(`?${waitCnt}`);
  if (runCnt > 0) tags.push(`⚡${runCnt}`);
  if (unreadCnt > 0) tags.push(`●${unreadCnt}`);
  document.title = tags.length ? `(${tags.join(" · ")}) Blob Assistant` : "Blob Assistant";
}

function buildChatRowElement(s, projId, activeSid) {
  const row = document.createElement("div");
  const isAct = s.id === activeSid;
  const activeIso = s.updated_at || s.created_at || "";
  const relTxt = activeIso ? formatRelativeTime(activeIso, { compact: true }) : "";
  const fullTs = activeIso ? formatFullTimestamp(activeIso) : "";
  const act = getChatActivityState(s);
  row.className = `proj-chat-row ${isAct ? "active" : ""} ${s.unread ? "unread" : ""} status-${act.kind}`;
  row.dataset.sessionId = s.id;
  row.innerHTML = `
    <span class="proj-chat-left">
      ${s.pinned ? `<span class="proj-chat-pin" title="Pinned">📌</span>` : ""}
      ${renderChatLeftBadgeHtml(act)}
      <span class="proj-chat-title" title="${escapeHtml(s.title)}${act.tooltip ? " — " + escapeHtml(act.tooltip) : ""}">${escapeHtml(s.title)}</span>
    </span>
    <span class="proj-chat-right">
      ${renderChatRightStatusHtml(act, relTxt, activeIso, fullTs)}
      <button class="proj-chat-more" title="Chat options">•••</button>
    </span>
  `;
  row.onclick = (e) => {
    if (e.target.closest(".proj-chat-more, .inline-rename-input")) return;
    if (s.unread || state.unseenErrorSessions.has(s.id)) {
      api(`/api/personas/age/sessions/${encodeURIComponent(s.id)}`, { method: "PATCH", body: { unread: false } }).catch(() => {});
      setSessionUnreadLocal(s.id, false);
      updateWindowTitleBadges();
    }
    openAgentProjectChat(s.id, projId);
  };
  const titleEl = row.querySelector(".proj-chat-title");
  if (titleEl) {
    titleEl.ondblclick = (e) => {
      e.stopPropagation();
      startInlineRename(titleEl, s.title || "", async (next) => {
        await api(`/api/personas/age/sessions/${encodeURIComponent(s.id)}`, { method: "PATCH", body: { title: next } });
        await loadPersonaSessions("age");
        renderProjectHeaderCrumb();
      });
    };
  }
  row.oncontextmenu = (e) => {
    e.preventDefault();
    e.stopPropagation();
    openChatContextMenu(s, row, e);
  };
  row.querySelector(".proj-chat-more").onclick = (e) => {
    e.stopPropagation();
    openChatContextMenu(s, row, e);
  };
  return row;
}

function buildPinnedChatRowElement(s, projName, activeSid) {
  const row = document.createElement("div");
  const isAct = s.id === activeSid;
  const activeIso = s.updated_at || s.created_at || "";
  const relTxt = activeIso ? formatRelativeTime(activeIso, { compact: true }) : "";
  const fullTs = activeIso ? formatFullTimestamp(activeIso) : "";
  const act = getChatActivityState(s);
  row.className = `proj-chat-row ${isAct ? "active" : ""} ${s.unread ? "unread" : ""} status-${act.kind}`;
  row.dataset.sessionId = s.id;
  row.innerHTML = `
    <span class="proj-chat-left">
      <span class="pinned-chat-ico" aria-hidden="true">&lt;/&gt;</span>
      ${renderChatLeftBadgeHtml(act)}
      <span class="proj-chat-title" title="${escapeHtml(s.title)}${act.tooltip ? " — " + escapeHtml(act.tooltip) : ""}">${escapeHtml(s.title)}</span>
      ${projName ? `<span class="pinned-proj-tag" title="${escapeHtml(projName)}">${escapeHtml(projName)}</span>` : ""}
    </span>
    <span class="proj-chat-right">
      ${renderChatRightStatusHtml(act, relTxt, activeIso, fullTs)}
      <button class="proj-chat-more" title="Chat options">•••</button>
    </span>
  `;
  row.onclick = (e) => {
    if (e.target.closest(".proj-chat-more, .inline-rename-input")) return;
    if (s.unread || state.unseenErrorSessions.has(s.id)) {
      api(`/api/personas/age/sessions/${encodeURIComponent(s.id)}`, { method: "PATCH", body: { unread: false } }).catch(() => {});
      setSessionUnreadLocal(s.id, false);
      updateWindowTitleBadges();
    }
    openAgentProjectChat(s.id, s.project_id || null);
  };
  const titleEl = row.querySelector(".proj-chat-title");
  if (titleEl) {
    titleEl.ondblclick = (e) => {
      e.stopPropagation();
      startInlineRename(titleEl, s.title || "", async (next) => {
        await api(`/api/personas/age/sessions/${encodeURIComponent(s.id)}`, { method: "PATCH", body: { title: next } });
        await loadPersonaSessions("age");
        renderProjectHeaderCrumb();
      });
    };
  }
  row.oncontextmenu = (e) => {
    e.preventDefault();
    e.stopPropagation();
    openChatContextMenu(s, row, e);
  };
  row.querySelector(".proj-chat-more").onclick = (e) => {
    e.stopPropagation();
    openChatContextMenu(s, row, e);
  };
  return row;
}

const PROJ_PIN_SVG = `<svg class="proj-pin-ico" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>`;

function renderProjectsTree() {
  const tree = $("projects-tree");
  if (!tree) return;
  const f = _sf();
  const tokens = _sidebarSearchTokens();
  const narrowing = _sfHasNarrowing();
  const dateActive = _sfDateActive();
  const pinnedSec = $("pinned-sidebar-section");
  const pinnedList = $("pinned-chats-list");
  const pinnedToggle = $("pinned-toggle-btn");
  const projSec = $("projects-sidebar-section");
  const newProjBtn = $("btn-new-project");
  const stSec = $("standalone-chats-section");
  const stList = $("standalone-chats-list");
  const archSec = $("archived-sidebar-section");
  const archList = $("archived-items-list");
  const archToggle = $("archived-toggle-btn");
  const archCount = $("archived-count-pill");

  if (f.view === "flat") {
    pinnedSec?.classList.add("hidden");
    projSec?.classList.add("hidden");
    stSec?.classList.add("hidden");
    archSec?.classList.add("hidden");
    renderSidebarFlatResults();
    return;
  }

  $("sidebar-flat-results")?.classList.add("hidden");
  if (!_sfAllowsSource("blob")) {
    pinnedSec?.classList.add("hidden");
    projSec?.classList.add("hidden");
    stSec?.classList.add("hidden");
    archSec?.classList.add("hidden");
    state.sidebarSearchMatches.projects = 0;
    updateSidebarSearchEmpty();
    return;
  }

  const activeSid = state.activeView === "chat" && state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "";
  const projects = state.projects || [];
  const activeProjects = projects.filter((p) => !p.archived);
  const archivedProjectsAll = projects.filter((p) => p.archived);
  const allAgentSessions = state.sessionsByPersona.age || [];
  const projNameById = Object.fromEntries(projects.map((p) => [p.id, p.name]));

  // 1. Dedicated collapsible Pinned section at top of sidebar
  const pinnedChatsAll = f.archived ? [] : allAgentSessions.filter((s) => s.pinned && !s.archived);
  const pinnedChatsFiltered = narrowing
    ? pinnedChatsAll.filter((s) => {
      if (f.active && getChatActivityState(s).kind === "idle") return false;
      if (!_sfMatchesDate(_sfSessionTs(s))) return false;
      return _sidebarMatches(tokens, s.title, projNameById[s.project_id]);
    })
    : pinnedChatsAll;
  const pinnedChats = _sfSortItems(pinnedChatsFiltered, (s) => _sfSessionTs(s), (s) => s.title);
  if (pinnedSec && pinnedList) {
    pinnedSec.classList.toggle("hidden", pinnedChats.length === 0);
    const pinCol = !narrowing && state.pinnedCollapsed;
    pinnedToggle?.classList.toggle("collapsed", pinCol);
    pinnedList.classList.toggle("collapsed", pinCol);
    pinnedList.innerHTML = "";
    for (const s of pinnedChats) {
      const row = buildPinnedChatRowElement(s, projNameById[s.project_id] || "", activeSid);
      if (tokens.length) {
        _renderHighlightedText(row.querySelector(".proj-chat-title"), s.title, tokens);
        const tag = row.querySelector(".pinned-proj-tag");
        if (tag) _renderHighlightedText(tag, projNameById[s.project_id] || "", tokens);
      }
      pinnedList.appendChild(row);
    }
  }

  // 2. Active Projects Tree (hover shows ONLY '+' and '•••' — NO PROJECT.md or dangerous Delete!)
  const projEntries = [];
  if (!f.archived) {
    for (const proj of activeProjects) {
      const allNonArch = (proj.sessions || []).filter((s) => !s.archived);
      const unpinned = allNonArch.filter((s) => !s.pinned);
      const latestTs = Math.max(0, ...allNonArch.map(_sfSessionTs));
      const earliestTs = allNonArch.length ? Math.min(...allNonArch.map((s) => _sfSessionTs(s) || Number.MAX_SAFE_INTEGER)) : 0;
      if (!narrowing) {
        const sortedChats = _sfSortItems(unpinned, (s) => _sfSessionTs(s), (s) => s.title);
        projEntries.push({ proj, allNonArch, chats: sortedChats, latestTs, earliestTs });
        continue;
      }
      if (f.pinned && !proj.pinned) continue;
      const projMatch = _sidebarMatches(tokens, proj.name, proj.workspace_dir);
      const matchedChatsRaw = unpinned.filter((s) => {
        if (f.pinned && !proj.pinned) return false;
        if (f.active && getChatActivityState(s).kind === "idle") return false;
        if (!_sfMatchesDate(_sfSessionTs(s))) return false;
        return _sidebarMatches(tokens, s.title, proj.name, proj.workspace_dir);
      });
      const matchedChats = _sfSortItems(matchedChatsRaw, (s) => _sfSessionTs(s), (s) => s.title);
      const emptyProjAllowed = projMatch && !f.active && (!dateActive || _sfMatchesDate(latestTs));
      if (matchedChats.length > 0 || emptyProjAllowed) {
        const mTimes = matchedChats.map(_sfSessionTs);
        projEntries.push({
          proj,
          allNonArch,
          chats: matchedChats,
          latestTs: mTimes.length ? Math.max(...mTimes) : latestTs,
          earliestTs: mTimes.length ? Math.min(...mTimes) : earliestTs,
        });
      }
    }
  }
  if (f.sort !== "newest") {
    projEntries.sort((a, b) => {
      if (f.sort === "oldest") {
        return (a.earliestTs || Number.MAX_SAFE_INTEGER) - (b.earliestTs || Number.MAX_SAFE_INTEGER);
      }
      if (f.sort === "name") {
        return String(a.proj.name || "").localeCompare(String(b.proj.name || ""), undefined, { sensitivity: "base" });
      }
      if (f.sort === "count") {
        return (b.chats.length - a.chats.length) || (b.latestTs - a.latestTs);
      }
      return b.latestTs - a.latestTs;
    });
  }

  if (projSec) projSec.classList.toggle("hidden", (narrowing || f.archived) && projEntries.length === 0);
  if (newProjBtn) newProjBtn.classList.toggle("hidden", narrowing || f.archived);

  tree.innerHTML = "";
  if (!narrowing && !f.archived && !activeProjects.length) {
    tree.innerHTML = `<div class="muted small" style="padding:4px 8px;">${escapeHtml(window.t("no_projects_yet"))}</div>`;
  } else {
    for (const { proj, allNonArch, chats } of projEntries) {
      const isExpanded = narrowing ? true : state.expandedProjects[proj.id] !== false;
      const isProjActive = state.activeView === "chat" && state.activePersonaId === "age" && proj.id === state.activeProjectId;
      const grp = document.createElement("div");
      grp.className = `proj-group ${isProjActive ? "active" : ""}`;

      const head = document.createElement("div");
      head.className = "proj-head";
      head.dataset.projectId = proj.id;
      // Rollup badge on collapsed projects so running / waiting / finished-unread chats inside are NEVER missed!
      let rollupHtml = "";
      if (!isExpanded) {
        const psess = (proj.sessions || []).filter((s) => !s.archived);
        const states = psess.map((s) => getChatActivityState(s));
        const nWait = states.filter((st) => st.kind === "waiting").length;
        const nCoding = states.filter((st) => st.kind === "coding").length;
        const nWork = states.filter((st) => st.kind === "working").length;
        const nUnread = states.filter((st) => st.kind === "unread" || st.kind === "unread_error").length;
        if (nWait > 0) {
          rollupHtml = `<span class="proj-rollup-badge waiting" title="${nWait} chat waiting for you"></span>`;
        } else if (nCoding > 0 || nWork > 0) {
          rollupHtml = `<span class="chat-live-grid ${nCoding > 0 ? "coding" : "working"}" title="${nCoding + nWork} active chat running"><i></i><i></i><i></i><i></i></span>`;
        } else if (nUnread > 0) {
          rollupHtml = `<span class="proj-rollup-badge unread" title="${nUnread} finished unread chat${nUnread > 1 ? "s" : ""}">${nUnread > 1 ? nUnread : ""}</span>`;
        }
      }
      head.innerHTML = `
        <span class="proj-name" title="${escapeHtml(proj.workspace_dir)}">
          <span class="proj-chev">${isExpanded ? "▾" : "▸"}</span>
          ${proj.pinned ? PROJ_PIN_SVG : ""}
          ${SVG.folder}
          <span class="proj-name-text">${escapeHtml(proj.name)}</span>
          ${rollupHtml}
        </span>
        <span class="proj-actions">
          <button class="pa-new" title="${escapeHtml(window.t("btn_new_chat"))}">+</button>
          <button class="pa-more" title="Project options">•••</button>
        </span>
      `;
      head.onclick = (e) => {
        if (e.target.closest(".proj-actions, .inline-rename-input")) return;
        if (narrowing) return;
        state.expandedProjects[proj.id] = !isExpanded;
        renderProjectsTree();
      };
      const pnameEl = head.querySelector(".proj-name-text");
      if (pnameEl) {
        if (tokens.length) _renderHighlightedText(pnameEl, proj.name || "", tokens);
        pnameEl.ondblclick = (e) => {
          e.stopPropagation();
          startInlineRename(pnameEl, proj.name || "", async (next) => {
            await api(`/api/projects/${encodeURIComponent(proj.id)}`, { method: "PATCH", body: { name: next } });
            await loadPersonaSessions("age");
            renderProjectHeaderCrumb();
          });
        };
      }
      head.oncontextmenu = (e) => {
        e.preventDefault();
        e.stopPropagation();
        openProjectContextMenu(proj, head, e);
      };
      head.querySelector(".pa-new").onclick = (e) => { e.stopPropagation(); createChatInProject(proj.id); };
      head.querySelector(".pa-more").onclick = (e) => { e.stopPropagation(); openProjectContextMenu(proj, head, e); };
      grp.appendChild(head);

      if (isExpanded) {
        const list = document.createElement("div");
        list.className = "proj-chats";
        if (!chats.length) {
          if (!narrowing) {
            const hint = allNonArch.length > 0 ? "Pinned above" : window.t("no_chats_yet");
            list.innerHTML = `<div class="muted small" style="padding:3px 6px;">${escapeHtml(hint)}</div>`;
          }
        } else {
          for (const s of chats) {
            const row = buildChatRowElement(s, proj.id, activeSid);
            if (tokens.length) _renderHighlightedText(row.querySelector(".proj-chat-title"), s.title, tokens);
            list.appendChild(row);
          }
        }
        if (list.childNodes.length) grp.appendChild(list);
      }
      tree.appendChild(grp);
    }
  }

  // 3. Dedicated Standalone Projectless CHATS section (Image #8 — populated by + New Chat)
  const standaloneChatsAll = (f.archived || f.pinned)
    ? []
    : allAgentSessions.filter((s) => !s.project_id && !s.archived && !s.pinned);
  const standaloneChatsFiltered = narrowing
    ? standaloneChatsAll.filter((s) => {
      if (f.active && getChatActivityState(s).kind === "idle") return false;
      if (!_sfMatchesDate(_sfSessionTs(s))) return false;
      return _sidebarMatches(tokens, s.title);
    })
    : standaloneChatsAll;
  const standaloneChats = _sfSortItems(standaloneChatsFiltered, (s) => _sfSessionTs(s), (s) => s.title);
  if (stSec && stList) {
    stSec.classList.toggle("hidden", standaloneChats.length === 0);
    stList.innerHTML = "";
    for (const s of standaloneChats) {
      const row = buildChatRowElement(s, null, activeSid);
      if (tokens.length) _renderHighlightedText(row.querySelector(".proj-chat-title"), s.title, tokens);
      stList.appendChild(row);
    }
  }

  // 4. Collapsible Archived Section (Archived Projects + Archived Chats with one-click Restore)
  const archivedProjectsFiltered = (f.active || (f.pinned && !f.archived))
    ? []
    : archivedProjectsAll.filter((p) => {
      if (f.pinned && !p.pinned) return false;
      if (dateActive) {
        const latestArch = Math.max(0, ...(p.sessions || []).map(_sfSessionTs));
        if (!_sfMatchesDate(latestArch)) return false;
      }
      return _sidebarMatches(tokens, p.name, p.workspace_dir);
    });
  const archivedProjects = _sfSortItems(
    archivedProjectsFiltered,
    (p) => Math.max(0, ...(p.sessions || []).map(_sfSessionTs)),
    (p) => p.name,
    (p) => (p.sessions || []).length,
  );
  const archivedChatsAll = (f.active || (f.pinned && !f.archived))
    ? []
    : allAgentSessions.filter((s) => s.archived);
  const archivedChatsFiltered = narrowing
    ? archivedChatsAll.filter((s) => {
      if (f.pinned && !s.pinned) return false;
      if (!_sfMatchesDate(_sfSessionTs(s))) return false;
      return _sidebarMatches(tokens, s.title);
    })
    : archivedChatsAll;
  const archivedChats = _sfSortItems(archivedChatsFiltered, (s) => _sfSessionTs(s), (s) => s.title);
  const totalArchived = archivedProjects.length + archivedChats.length;
  if (archSec && archList) {
    archSec.classList.toggle("hidden", totalArchived === 0);
    if (archCount) archCount.textContent = String(totalArchived);
    const archCol = !narrowing && !f.archived && state.archivedCollapsed;
    archToggle?.classList.toggle("collapsed", archCol);
    archList.classList.toggle("collapsed", archCol);
    archList.innerHTML = "";
    for (const p of archivedProjects) {
      const row = document.createElement("div");
      row.className = "archived-row";
      row.innerHTML = `
        <span class="archived-row-label" title="${escapeHtml(p.workspace_dir)}">${SVG.folder}<span>${escapeHtml(p.name)}</span></span>
        <button class="restore-pill-btn" type="button">Restore</button>
      `;
      if (tokens.length) _renderHighlightedText(row.querySelector(".archived-row-label > span"), p.name, tokens);
      row.querySelector(".restore-pill-btn").onclick = async (e) => {
        e.stopPropagation();
        await api(`/api/projects/${encodeURIComponent(p.id)}`, { method: "PATCH", body: { archived: false } });
        await loadPersonaSessions("age");
        uiToast(`Restored project: ${p.name}`, "success", 2200);
      };
      archList.appendChild(row);
    }
    for (const s of archivedChats) {
      const row = document.createElement("div");
      row.className = "archived-row";
      row.innerHTML = `
        <span class="archived-row-label" title="${escapeHtml(s.title)}">💬 <span>${escapeHtml(s.title)}</span></span>
        <button class="restore-pill-btn" type="button">Restore</button>
      `;
      if (tokens.length) _renderHighlightedText(row.querySelector(".archived-row-label > span"), s.title, tokens);
      row.onclick = () => openAgentProjectChat(s.id, s.project_id || null);
      row.querySelector(".restore-pill-btn").onclick = async (e) => {
        e.stopPropagation();
        await api(`/api/personas/age/sessions/${encodeURIComponent(s.id)}`, { method: "PATCH", body: { archived: false } });
        await loadPersonaSessions("age");
        uiToast(`Restored chat: ${s.title}`, "success", 2200);
      };
      archList.appendChild(row);
    }
  }

  const projChatCount = projEntries.reduce((sum, e) => sum + Math.max(e.chats.length, e.chats.length === 0 ? 1 : 0), 0);
  state.sidebarSearchMatches.projects = narrowing
    ? pinnedChats.length + projChatCount + standaloneChats.length + totalArchived
    : 0;
  updateSidebarSearchEmpty();
}

/* ── Floating Project Context Menu + Open In Submenu (Images #6 & #7) ── */

function closeProjectContextMenu() {
  $("project-context-menu")?.classList.add("hidden");
  $("project-open-submenu")?.classList.add("hidden");
  $("pctx-act-open")?.classList.remove("active-sub");
  if (state.projCtxMenuRowEl) state.projCtxMenuRowEl.classList.remove("menu-open");
  state.projCtxMenuProject = null;
  state.projCtxMenuRowEl = null;
}

function positionProjectOpenSubmenu() {
  const menu = $("project-context-menu");
  const sub = $("project-open-submenu");
  const item = $("pctx-act-open");
  if (!menu || !sub || !item || menu.classList.contains("hidden")) return;
  sub.classList.remove("hidden");
  item.classList.add("active-sub");
  const mr = menu.getBoundingClientRect();
  const ir = item.getBoundingClientRect();
  const sw = sub.offsetWidth || 195;
  const sh = sub.offsetHeight || 156;
  let left = mr.right + 6;
  if (left + sw > window.innerWidth - 10) left = Math.max(10, mr.left - sw - 6);
  let top = ir.top - 5;
  if (top + sh > window.innerHeight - 10) top = Math.max(10, window.innerHeight - sh - 10);
  sub.style.left = `${left}px`;
  sub.style.top = `${top}px`;
}

function openProjectContextMenu(proj, rowEl, ev) {
  closeAllPopovers();
  closeChatContextMenu();
  closeProjectContextMenu();
  state.projCtxMenuProject = proj;
  state.projCtxMenuRowEl = rowEl;
  rowEl?.classList.add("menu-open");

  const menu = $("project-context-menu");
  if (!menu) return;
  if ($("pctx-pin-label")) $("pctx-pin-label").textContent = proj.pinned ? "Unpin project" : "Pin project";
  if ($("pctx-archive-label")) $("pctx-archive-label").textContent = proj.archived ? "Unarchive" : "Archive";

  menu.classList.remove("hidden");
  const mw = menu.offsetWidth || 220;
  const mh = menu.offsetHeight || 250;
  const rect = rowEl?.getBoundingClientRect();
  let left = ev?.type === "contextmenu" ? ev.clientX : (rect ? rect.right + 6 : 260);
  let top = ev?.type === "contextmenu" ? ev.clientY : (rect ? rect.top : 140);
  if (left + mw > window.innerWidth - 10) left = Math.max(10, window.innerWidth - mw - 10);
  if (top + mh > window.innerHeight - 10) top = Math.max(10, window.innerHeight - mh - 10);
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

async function execProjectContextAction(action) {
  const proj = state.projCtxMenuProject;
  const rowEl = state.projCtxMenuRowEl;
  if (!proj) return;
  if (action === "open_sub") {
    positionProjectOpenSubmenu();
    return;
  }
  closeProjectContextMenu();
  try {
    if (action === "open_fm") {
      await api(`/api/projects/${encodeURIComponent(proj.id)}/open-in`, { method: "POST", body: { target: "file_manager" } });
      uiToast(`Opened in File manager: ${_npShortPath(proj.workspace_dir)}`, "info", 2200);
    } else if (action === "open_term") {
      state.termCwd = proj.workspace_dir || "~";
      setLogsPanelOpen(true, "terminal");
      await initNativeTerminal(false);
      refreshTerminalPrompt();
      $("term-input")?.focus();
      uiToast(`Terminal cd → ${_npShortPath(proj.workspace_dir)}`, "info", 1800);
    } else if (action === "open_vscode") {
      await api(`/api/projects/${encodeURIComponent(proj.id)}/open-in`, { method: "POST", body: { target: "vscode" } });
      uiToast(`Opening VS Code: ${proj.name}`, "info", 2200);
    } else if (action === "open_copy") {
      await copyText(proj.workspace_dir || "");
      uiToast(`Copied path: ${_npShortPath(proj.workspace_dir)}`, "info", 1800);
    } else if (action === "pin") {
      await api(`/api/projects/${encodeURIComponent(proj.id)}`, { method: "PATCH", body: { pinned: !proj.pinned } });
      await loadPersonaSessions("age");
      uiToast(proj.pinned ? `Unpinned ${proj.name}` : `Pinned ${proj.name}`, "info", 1800);
    } else if (action === "rename") {
      const targetRow = rowEl || document.querySelector(`.proj-head[data-project-id="${CSS.escape(proj.id)}"]`);
      const titleEl = targetRow?.querySelector(".proj-name-text");
      if (titleEl) {
        startInlineRename(titleEl, proj.name || "", async (next) => {
          await api(`/api/projects/${encodeURIComponent(proj.id)}`, { method: "PATCH", body: { name: next } });
          await loadPersonaSessions("age");
          renderProjectHeaderCrumb();
          uiToast(`Renamed to ${next}`, "success", 1800);
        });
      }
    } else if (action === "change_folder") {
      await openChangeFolderModal(proj);
    } else if (action === "archive") {
      await api(`/api/projects/${encodeURIComponent(proj.id)}`, { method: "PATCH", body: { archived: !proj.archived } });
      await loadPersonaSessions("age");
      uiToast(proj.archived ? `Restored ${proj.name}` : `Archived ${proj.name}`, "info", 2200);
    } else if (action === "delete") {
      await deleteProject(proj.id);
    }
  } catch (e) {
    uiToast(e.message, "error", 3600);
  }
}

/* ── Floating Per-Chat Context Menu (Pin, Unread, Rename, Fork, Move, Compact, Export, Archive, Delete) */

function closeChatContextMenu() {
  $("chat-context-menu")?.classList.add("hidden");
  $("chat-move-submenu")?.classList.add("hidden");
  if (state.ctxMenuRowEl) state.ctxMenuRowEl.classList.remove("menu-open");
  state.ctxMenuSession = null;
  state.ctxMenuRowEl = null;
}

function openChatContextMenu(sess, rowEl, ev) {
  closeAllPopovers();
  closeProjectContextMenu();
  if (state.ctxMenuRowEl) state.ctxMenuRowEl.classList.remove("menu-open");
  state.ctxMenuSession = sess;
  state.ctxMenuRowEl = rowEl;
  rowEl?.classList.add("menu-open");

  const menu = $("chat-context-menu");
  const sub = $("chat-move-submenu");
  if (!menu) return;
  if ($("ctx-pin-label")) $("ctx-pin-label").textContent = sess.pinned ? window.t("chat_unpin") : window.t("chat_pin");
  if ($("ctx-unread-label")) $("ctx-unread-label").textContent = sess.unread ? window.t("chat_read") : window.t("chat_unread");
  if ($("ctx-archive-label")) $("ctx-archive-label").textContent = sess.archived ? window.t("chat_unarchive") : window.t("chat_archive");

  if (sub) {
    sub.classList.add("hidden");
    sub.innerHTML = "";
    for (const proj of (state.projects || []).filter((p) => !p.archived)) {
      const b = document.createElement("button");
      b.className = `ctx-sub-item ${proj.id === sess.project_id ? "current" : ""}`;
      b.textContent = `📁 ${proj.name}${proj.id === sess.project_id ? " ✓" : ""}`;
      b.onclick = async (e) => {
        e.stopPropagation();
        closeChatContextMenu();
        await api(`/api/personas/age/sessions/${encodeURIComponent(sess.id)}`, {
          method: "PATCH",
          body: { project_id: proj.id },
        });
        await loadPersonaSessions("age");
        renderProjectHeaderCrumb();
        uiToast(`Moved chat to ${proj.name}`, "success", 2000);
      };
      sub.appendChild(b);
    }
    if (sess.project_id) {
      const rmBtn = document.createElement("button");
      rmBtn.className = "ctx-sub-item";
      rmBtn.textContent = "💬 Move to Standalone Chats";
      rmBtn.onclick = async (e) => {
        e.stopPropagation();
        closeChatContextMenu();
        await api(`/api/personas/age/sessions/${encodeURIComponent(sess.id)}`, {
          method: "PATCH",
          body: { project_id: "" },
        });
        await loadPersonaSessions("age");
        renderProjectHeaderCrumb();
      };
      sub.appendChild(rmBtn);
    }
  }

  menu.classList.remove("hidden");
  const mw = 230;
  const mh = menu.offsetHeight || 340;
  const rect = rowEl?.getBoundingClientRect();
  let left = ev?.type === "contextmenu" ? ev.clientX : (rect ? rect.right - 20 : 220);
  let top = ev?.type === "contextmenu" ? ev.clientY : (rect ? rect.bottom + 4 : 120);
  if (left + mw > window.innerWidth - 10) left = Math.max(10, window.innerWidth - mw - 10);
  if (top + mh > window.innerHeight - 10) top = Math.max(10, window.innerHeight - mh - 10);
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

async function execChatContextAction(action) {
  const sess = state.ctxMenuSession;
  const rowEl = state.ctxMenuRowEl;
  if (!sess) return;
  if (action === "move") {
    $("chat-move-submenu")?.classList.toggle("hidden");
    return;
  }
  closeChatContextMenu();
  const sid = sess.id;
  if (action === "pin") {
    await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}`, { method: "PATCH", body: { pinned: !sess.pinned } });
    await loadPersonaSessions("age");
  } else if (action === "unread") {
    await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}`, { method: "PATCH", body: { unread: !sess.unread } });
    await loadPersonaSessions("age");
  } else if (action === "rename") {
    const targetRow = rowEl || document.querySelector(`.proj-chat-row[data-session-id="${CSS.escape(sid)}"]`);
    const titleEl = targetRow?.querySelector(".proj-chat-title");
    if (titleEl) {
      startInlineRename(titleEl, sess.title || "", async (next) => {
        await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}`, { method: "PATCH", body: { title: next } });
        await loadPersonaSessions("age");
        renderProjectHeaderCrumb();
      });
    }
  } else if (action === "fork") {
    const forked = await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}/fork`, { method: "POST", body: {} });
    await loadPersonaSessions("age");
    if (forked?.id) await openAgentProjectChat(forked.id, forked.project_id || null);
  } else if (action === "compact") {
    if (getActiveSessionId("age") !== sid || state.activePersonaId !== "age") {
      await openAgentProjectChat(sid, sess.project_id || null);
    }
    await runCompactContext("", sid);
  } else if (action === "checkpoints") {
    openCheckpointsDialog("age", sid);
  } else if (action === "export") {
    const res = await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}/export`);
    const blob = new Blob([res.content || ""], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = res.filename || "chat.md";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } else if (action === "archive") {
    await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}`, { method: "PATCH", body: { archived: !sess.archived } });
    await loadPersonaSessions("age");
  } else if (action === "delete") {
    await deleteAgentSession(sid);
  }
}

async function openAgentProjectChat(sid, projectId) {
  state.activePersonaId = "age";
  localStorage.setItem("my_assistant_active_persona", "age");
  switchView("chat");
  refreshActivePersonaHeader();
  await switchAgentSession(sid, projectId);
}

function _shortenMiddlePath(p) {
  const s = _npShortPath(p || "");
  if (s.length <= 26) return s;
  const sep = s.includes("\\") && !s.includes("/") ? "\\" : "/";
  const parts = s.split(/[\\/]/).filter(Boolean);
  if (parts.length <= 2) return s;
  const prefix = s.startsWith("~") ? "~" : (/^[a-zA-Z]:/.test(parts[0]) ? parts[0] : "");
  return `${prefix}${sep}...${sep}${parts[parts.length - 1]}`;
}

function _currentChatCarryoverConfig() {
  const eff = getActiveChatModelConfig();
  return {
    backend: eff.backend || "",
    model: eff.model || "",
    effort: eff.effort || state.effort || "medium",
    permission_mode: eff.permissionMode || state.permissionMode || "auto",
    harness_mode: eff.harnessMode || state.harnessMode || "auto",
  };
}

function _isCurrentAgentChatEmpty() {
  if (state.activePersonaId !== "age") return false;
  const sid = getActiveSessionId("age");
  if (!sid) return false;
  if (state.runningSessions[sid] || state.streamingMsgEl) return false;
  return document.querySelectorAll("#chat-messages .msg-turn").length === 0;
}

function renderHdrAddToProjMenu() {
  const menu = $("hdr-add-proj-menu");
  const activeSid = getActiveSessionId("age");
  if (!menu) return;
  menu.innerHTML = "";
  const activeProjs = (state.projects || []).filter((p) => !p.archived);
  for (const proj of activeProjs) {
    const b = document.createElement("button");
    b.className = "ctx-item";
    b.title = proj.workspace_dir ? `${proj.name}\n${proj.workspace_dir}` : proj.name;
    b.innerHTML = `<span class="pctx-left">${SVG.folder}<span>${escapeHtml(proj.name)}</span></span>`;
    b.onclick = async () => {
      closeAllPopovers();
      if (!activeSid) return;
      await api(`/api/personas/age/sessions/${encodeURIComponent(activeSid)}`, {
        method: "PATCH",
        body: { project_id: proj.id },
      });
      state.activeProjectId = proj.id;
      state.expandedProjects[proj.id] = true;
      await loadPersonaSessions("age");
      renderProjectHeaderCrumb();
      uiToast(`Added chat to project: ${proj.name}`, "success", 2200);
    };
    menu.appendChild(b);
  }
  const sep = document.createElement("div");
  sep.className = "ctx-sep";
  menu.appendChild(sep);
  const np = document.createElement("button");
  np.className = "ctx-item";
  np.innerHTML = `<span class="pctx-left"><span>+ Create New Project…</span></span>`;
  np.onclick = () => { closeAllPopovers(); openNewProjectModal(); };
  menu.appendChild(np);
}

function renderProjectHeaderCrumb() {
  const personaCrumb = $("hdr-persona-crumb");
  const wrap = $("active-project-crumb");
  const pickerWrap = $("project-picker-wrap");
  const menuMd = $("menu-open-project-md");
  const isAgent = state.activePersonaId === "age";
  personaCrumb?.classList.toggle("hidden", isAgent);
  wrap?.classList.toggle("hidden", !isAgent);
  pickerWrap?.classList.toggle("hidden", !isAgent);

  const activeSid = getActiveSessionId("age");
  const activeSess = (state.sessionsByPersona.age || []).find((s) => s.id === activeSid);
  const proj = activeSess?.project_id
    ? state.projects.find((p) => p.id === activeSess.project_id)
    : null;

  if (menuMd) menuMd.classList.toggle("hidden", !(isAgent && proj));
  if (!isAgent) return;

  const projBtn = $("crumb-project-btn");
  const projNameEl = $("crumb-project-name");
  const sepEl = $("crumb-sep");
  const chatTitleEl = $("crumb-chat-title");
  const pathChip = $("crumb-path-chip");
  const mdBtn = $("crumb-project-md-btn");
  const addWrap = $("hdr-add-proj-wrap");

  if (proj) {
    projBtn?.classList.remove("hidden");
    if (projNameEl) projNameEl.textContent = proj.name;
    if (projBtn) projBtn.title = proj.workspace_dir;
    sepEl?.classList.remove("hidden");
    if (chatTitleEl) chatTitleEl.textContent = activeSess?.title || "New Chat";
    if (pathChip) {
      pathChip.classList.toggle("hidden", !proj.workspace_dir);
      pathChip.textContent = _shortenMiddlePath(proj.workspace_dir);
      pathChip.dataset.fullPath = proj.workspace_dir;
      pathChip.title = `${proj.workspace_dir} (Click to copy)`;
    }
    mdBtn?.classList.remove("hidden");
    addWrap?.classList.add("hidden");
    if ($("picker-project-label")) $("picker-project-label").textContent = proj.name;
    if ($("btn-project-picker")) $("btn-project-picker").title = proj.workspace_dir ? `${proj.name} — ${proj.workspace_dir}` : proj.name;
    document.title = `Blob Assistant — ${proj.name}${activeSess?.title ? ` · ${activeSess.title}` : ""}`;
  } else {
    projBtn?.classList.add("hidden");
    sepEl?.classList.add("hidden");
    if (chatTitleEl) chatTitleEl.textContent = `💬 ${activeSess?.title || "New Chat"}`;
    pathChip?.classList.add("hidden");
    mdBtn?.classList.add("hidden");
    addWrap?.classList.toggle("hidden", !activeSess);
    if ($("picker-project-label")) $("picker-project-label").textContent = "No Project";
    if ($("btn-project-picker")) $("btn-project-picker").title = window.t("picker_project_tip") || "Switch project";
    document.title = `Blob Assistant — ${activeSess?.title || "Local AI Hub"}`;
  }
}

function renderProjectPickerMenu() {
  const list = $("project-picker-list");
  if (!list) return;
  list.innerHTML = "";
  for (const proj of (state.projects || []).filter((p) => !p.archived)) {
    const btn = document.createElement("button");
    btn.className = `up-menu-item ${proj.id === state.activeProjectId ? "active" : ""}`;
    btn.title = proj.workspace_dir ? `${proj.name}\n${proj.workspace_dir}` : proj.name;
    btn.innerHTML = `
      <div class="up-menu-text">
        <span class="up-menu-title"><span class="up-menu-title-txt">${escapeHtml(proj.name)}</span></span>
        <span class="up-menu-desc">${(proj.sessions || []).filter((s) => !s.archived).length} chats</span>
      </div>
      <span class="up-check">✓</span>
    `;
    btn.onclick = async () => {
      closeAllPopovers();
      const activeSid = getActiveSessionId("age");
      const activeSess = (state.sessionsByPersona.age || []).find((s) => s.id === activeSid);
      // If user configured a model/effort on a fresh empty chat and then picks a project,
      // attach THIS empty chat to the project instead of switching away and losing their model!
      if (activeSess && _isCurrentAgentChatEmpty() && activeSess.project_id !== proj.id) {
        await api(`/api/personas/age/sessions/${encodeURIComponent(activeSid)}`, {
          method: "PATCH",
          body: { project_id: proj.id },
        });
        state.activeProjectId = proj.id;
        state.expandedProjects[proj.id] = true;
        await loadPersonaSessions("age");
        renderProjectsTree();
        renderProjectHeaderCrumb();
        renderProjectPickerMenu();
        refreshActivePersonaHeader();
        syncEffortAndPermUI();
        uiToast(`Project: ${proj.name}`, "success", 2000);
        return;
      }
      state.activeProjectId = proj.id;
      state.expandedProjects[proj.id] = true;
      const firstChat = (proj.sessions || []).find((s) => !s.archived);
      if (firstChat) await openAgentProjectChat(firstChat.id, proj.id);
      else await createChatInProject(proj.id);
    };
    list.appendChild(btn);
  }
  const sep = document.createElement("div");
  sep.className = "up-menu-sep";
  list.appendChild(sep);

  const newChatBtn = document.createElement("button");
  newChatBtn.className = "up-menu-item";
  newChatBtn.innerHTML = `<div class="up-menu-text"><span class="up-menu-title"><span class="up-menu-title-txt">+ ${escapeHtml(window.t("btn_new_chat"))}</span></span></div>`;
  newChatBtn.onclick = () => { closeAllPopovers(); createStandaloneChat(); };
  list.appendChild(newChatBtn);

  const newProjBtn = document.createElement("button");
  newProjBtn.className = "up-menu-item";
  newProjBtn.innerHTML = `<div class="up-menu-text"><span class="up-menu-title"><span class="up-menu-title-txt">+ ${escapeHtml(window.t("btn_new_project"))}</span></span></div>`;
  newProjBtn.onclick = () => { closeAllPopovers(); openNewProjectModal(); };
  list.appendChild(newProjBtn);
}

const NP_ICONS = {
  folder: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/></svg>`,
  home: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`,
  briefcase: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="14" x="2" y="7" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/></svg>`,
  server: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><rect width="20" height="8" x="2" y="2" rx="2"/><rect width="20" height="8" x="2" y="14" rx="2"/><line x1="6" x2="6.01" y1="6" y2="6"/><line x1="6" x2="6.01" y1="18" y2="18"/></svg>`,
  drive: `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><line x1="22" x2="2" y1="12" y2="12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/></svg>`,
  clock: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`,
  jump: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 17L17 7M7 7h10v10"/></svg>`,
  check: `<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>`,
  chevron: `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>`,
};

function _npSlugify(str) {
  return String(str || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

function _npJoinPath(base, name) {
  const b = String(base || "");
  if (b === "/") return `/${name}`;
  const sep = b.includes("\\") && !b.includes("/") ? "\\" : "/";
  return `${b.replace(/[\\/]+$/, "")}${sep}${name}`;
}

function _npShortPath(p) {
  return String(p || "").replace(/^\/home\/[^/]+/, "~");
}

function _npProjectsRoot() {
  return state.fsRootsData?.projects_root || state.defaultProjectsDir || "~/Documents/BlobAssistant/projects";
}

function _npResolvedWorkspace() {
  const projRoot = _npProjectsRoot();
  const slug = _npSlugify($("new-proj-name")?.value || "");
  if (state.npMode === "auto") {
    const base = state.npAutoPath || projRoot;
    if (base === projRoot) {
      return { base, full: slug ? _npJoinPath(base, slug) : base, suffix: slug, isAutoDefault: true };
    }
    return { base, full: base, suffix: "", isAutoDefault: false };
  }
  const chosen = state.fsSelectedPath || state.fsCurrentPath || projRoot;
  return { base: chosen, full: chosen, suffix: "", isAutoDefault: false };
}

async function openNewProjectModal() {
  state.changingFolderProjectId = null;
  if ($("np-modal-title")) $("np-modal-title").textContent = window.t("new_project_title");
  if ($("new-proj-create-btn")) $("new-proj-create-btn").textContent = window.t("create_project_btn");
  $("new-proj-name").value = "";
  $("new-proj-name").disabled = false;
  $("new-proj-workspace").value = "";
  $("fs-filter-input").value = "";
  state.npMode = "auto";
  state.npShowAllRecent = false;
  state.npShowHidden = false;
  state.npCrumbMenuOpen = false;
  state.fsSelectedPath = "";
  state.projAutoNamed = true;
  closeInlineNewFolder();
  $("new-project-modal").classList.remove("hidden");
  await loadFsRoots();
  setTimeout(() => $("new-proj-name").focus(), 40);
}

async function openChangeFolderModal(proj) {
  if (!proj) return;
  state.changingFolderProjectId = proj.id;
  if ($("np-modal-title")) $("np-modal-title").textContent = `Change Folder — ${proj.name}`;
  if ($("new-proj-create-btn")) $("new-proj-create-btn").textContent = "Save Folder";
  $("new-proj-name").value = proj.name || "";
  $("new-proj-name").disabled = false;
  $("fs-filter-input").value = "";
  state.npMode = "choose";
  state.npShowAllRecent = false;
  state.npShowHidden = false;
  state.npCrumbMenuOpen = false;
  state.fsSelectedPath = "";
  state.projAutoNamed = false;
  closeInlineNewFolder();
  $("new-project-modal").classList.remove("hidden");
  await loadFsRoots(proj.workspace_dir || "");
}

async function loadFsRoots(initialPath = "") {
  try {
    const data = await api("/api/fs/roots");
    state.fsRootsData = data;
    state.npAutoPath = data.projects_root || state.defaultProjectsDir;
    if ($("np-default-path")) {
      $("np-default-path").textContent = data.projects_root || state.defaultProjectsDir;
      $("np-default-path").title = data.projects_root || state.defaultProjectsDir;
    }
    const startPath = initialPath || data.default_path || data.projects_root || "/";
    await browseFsPath(startPath, false);
    syncNewProjectModalUI();
  } catch (e) {
    uiToast(`Could not load folders: ${e.message}`, "error");
  }
}

function renderNpDestination() {
  const dest = _npResolvedWorkspace();
  if ($("new-proj-workspace")) {
    $("new-proj-workspace").value = dest.isAutoDefault ? "" : dest.full;
  }
  const prev = $("np-dest-preview");
  if (prev) {
    prev.title = dest.full;
    if (dest.suffix) {
      prev.innerHTML = `${escapeHtml(dest.base.replace(/\/+$/, ""))}<span class="np-dest-suffix">/${escapeHtml(dest.suffix)}</span>`;
    } else {
      prev.textContent = dest.full;
    }
  }
  const slugHint = $("np-slug-hint");
  const slugVal = $("np-slug-val");
  if (slugHint && slugVal) {
    slugHint.classList.toggle("visible", Boolean(dest.suffix && dest.isAutoDefault));
    slugVal.textContent = dest.suffix || "";
  }
  const createBtn = $("new-proj-create-btn");
  const modeNote = $("np-existing-note");
  const isExistingOpen = !dest.isAutoDefault && !dest.suffix;
  if (createBtn && !state.editingProjectFolderId) {
    createBtn.textContent = isExistingOpen ? "Open Workspace" : window.t("create_project_btn");
  }
  if (modeNote) {
    modeNote.classList.toggle("hidden", !isExistingOpen);
  }
}

function renderRecentProjectDirs(recent) {
  const sec = $("proj-recent-section");
  const grid = $("proj-recent-list");
  const toggleBtn = $("np-toggle-recent-btn");
  if (!sec || !grid) return;
  grid.innerHTML = "";
  const all = (recent || []).slice(0, 10);
  if (!all.length) {
    sec.classList.add("hidden");
    return;
  }
  sec.classList.remove("hidden");
  if (toggleBtn) {
    toggleBtn.classList.toggle("hidden", all.length <= 3);
    toggleBtn.textContent = state.npShowAllRecent ? "Show less" : `Show all (${all.length})`;
  }
  const shown = state.npShowAllRecent ? all : all.slice(0, 3);
  for (const item of shown) {
    const isSel = state.npAutoPath === item.path;
    const card = document.createElement("div");
    card.className = `np-recent-card ${isSel ? "selected" : ""}`;
    card.tabIndex = 0;
    card.role = "button";
    card.title = item.path;
    card.innerHTML = `
      <div class="np-recent-card-top">
        <div class="np-recent-name-wrap">
          <span class="np-recent-folder-icon">${NP_ICONS.folder}</span>
          <span class="np-recent-name">${escapeHtml(item.name)}</span>
        </div>
        <div class="np-recent-actions">
          <button type="button" class="np-recent-jump-btn" title="Open in folder browser">${NP_ICONS.jump}</button>
          <span class="np-recent-check" aria-hidden="true">${NP_ICONS.check}</span>
        </div>
      </div>
      <div class="np-recent-path">${escapeHtml(_npShortPath(item.path))}</div>
    `;
    const pick = () => {
      state.npAutoPath = item.path;
      const nameInput = $("new-proj-name");
      if (nameInput && (state.projAutoNamed || !nameInput.value.trim())) {
        nameInput.value = item.name;
        state.projAutoNamed = true;
      }
      syncNewProjectModalUI();
    };
    card.onclick = pick;
    card.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } };
    card.querySelector(".np-recent-jump-btn").onclick = async (e) => {
      e.stopPropagation();
      state.npMode = "choose";
      await browseFsPath(item.path, false);
      syncNewProjectModalUI();
    };
    grid.appendChild(card);
  }
}

function renderNpSidebar() {
  const recentEl = $("np-side-recent");
  const recentWrap = $("np-side-recent-wrap");
  const locEl = $("np-side-locations");
  const drvEl = $("np-side-drives");
  const drvWrap = $("np-side-drives-wrap");
  const target = state.fsSelectedPath || state.fsCurrentPath || "";
  const recent = (state.fsRootsData?.recent || []).slice(0, 5);
  const disks = state.fsRootsData?.disks || [];

  if (recentEl && recentWrap) {
    recentWrap.classList.toggle("hidden", !recent.length);
    recentEl.innerHTML = "";
    for (const r of recent) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `np-sidebar-item ${target === r.path ? "active" : ""}`;
      btn.title = r.path;
      btn.innerHTML = `
        <span class="np-sidebar-row">
          <span class="np-sidebar-icon">${NP_ICONS.clock}</span>
          <span class="np-sidebar-label is-mono">${escapeHtml(r.name)}</span>
        </span>
      `;
      btn.onclick = () => browseFsPath(r.path, false);
      recentEl.appendChild(btn);
    }
  }

  const locations = disks.filter((d) => d.kind === "shortcut" || d.kind === "root");
  const drives = disks.filter((d) => d.kind === "mount");

  if (locEl) {
    locEl.innerHTML = "";
    for (const loc of locations) {
      const ico = loc.label === "Home" ? NP_ICONS.home : (loc.label === "Works" ? NP_ICONS.briefcase : (loc.kind === "root" ? NP_ICONS.server : NP_ICONS.folder));
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `np-sidebar-item ${state.fsCurrentPath === loc.path ? "active" : ""}`;
      btn.title = `${loc.path} (${loc.free_gb} GB free)`;
      btn.innerHTML = `
        <span class="np-sidebar-row">
          <span class="np-sidebar-icon">${ico}</span>
          <span class="np-sidebar-label">${escapeHtml(loc.label === "/" ? "Root (/)" : loc.label)}</span>
          <span class="np-sidebar-free">${loc.free_gb}G</span>
        </span>
      `;
      btn.onclick = () => browseFsPath(loc.path, false);
      locEl.appendChild(btn);
    }
  }

  if (drvEl && drvWrap) {
    drvWrap.classList.toggle("hidden", !drives.length);
    drvEl.innerHTML = "";
    for (const drv of drives) {
      const isAct = state.fsCurrentPath === drv.path || state.fsCurrentPath.startsWith(drv.path + "/");
      const lvl = drv.used_pct >= 98 ? "crit" : (drv.used_pct >= 92 ? "warn" : "");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `np-sidebar-item ${isAct ? "active" : ""}`;
      btn.title = `${drv.path} (${drv.free_gb} GB free / ${drv.total_gb} GB total)`;
      btn.innerHTML = `
        <span class="np-sidebar-row">
          <span class="np-sidebar-icon">${NP_ICONS.drive}</span>
          <span class="np-sidebar-label">${escapeHtml(drv.label)}</span>
          <span class="np-sidebar-free ${lvl}">${drv.free_gb}G</span>
        </span>
        <span class="np-micro-bar-track">
          <span class="np-micro-bar-fill ${lvl}" style="width:${Math.min(100, Math.max(2, drv.used_pct || 0))}%"></span>
        </span>
      `;
      btn.onclick = () => browseFsPath(drv.path, false);
      drvEl.appendChild(btn);
    }
  }
}

function syncNewProjectModalUI() {
  const isAuto = state.npMode === "auto";
  $("np-tab-auto")?.classList.toggle("active", isAuto);
  $("np-tab-auto")?.setAttribute("aria-selected", String(isAuto));
  $("np-tab-choose")?.classList.toggle("active", !isAuto);
  $("np-tab-choose")?.setAttribute("aria-selected", String(!isAuto));
  $("np-view-auto")?.classList.toggle("active", isAuto);
  $("np-view-choose")?.classList.toggle("active", !isAuto);

  const projRoot = _npProjectsRoot();
  $("np-default-card")?.classList.toggle("selected", state.npAutoPath === projRoot);
  if ($("fs-up-btn")) $("fs-up-btn").disabled = !state.fsParentPath;
  if ($("fs-hidden-btn")) {
    $("fs-hidden-btn").classList.toggle("active", state.npShowHidden);
    $("fs-hidden-btn").setAttribute("aria-pressed", String(state.npShowHidden));
  }

  renderRecentProjectDirs(state.fsRootsData?.recent || []);
  renderNpSidebar();
  renderFsDirList();
  renderNpDestination();
}

async function browseFsPath(path, autoSelectCurrent = false) {
  const listEl = $("fs-dir-list");
  if (listEl) listEl.innerHTML = `<div class="muted small" style="padding:18px;text-align:center;">Loading...</div>`;
  try {
    const res = await api(`/api/fs/browse?path=${encodeURIComponent(path || "")}&show_hidden=${state.npShowHidden}`);
    state.fsCurrentPath = res.path;
    state.fsParentPath = res.parent || null;
    state.fsAllDirs = res.dirs || [];
    state.fsCurrentDisk = res.disk || null;
    state.fsSelectedPath = autoSelectCurrent ? res.path : "";
    state.npCrumbMenuOpen = false;
    closeInlineNewFolder();

    renderFsBreadcrumbs(res.breadcrumbs || []);
    if ($("fs-status-disk") && res.disk?.total_gb) {
      $("fs-status-disk").textContent = `${res.disk.free_gb} GB free / ${res.disk.total_gb} GB`;
      const fill = $("np-status-bar-fill");
      if (fill) {
        fill.style.width = `${Math.min(100, res.disk.used_pct || 0)}%`;
        fill.className = "np-status-bar-fill" + (res.disk.used_pct >= 98 ? " crit" : (res.disk.used_pct >= 92 ? " warn" : ""));
      }
    }
    if (autoSelectCurrent) {
      const nameInput = $("new-proj-name");
      if (nameInput && (state.projAutoNamed || !nameInput.value.trim()) && res.name && res.name !== "/") {
        nameInput.value = res.name;
        state.projAutoNamed = true;
      }
    }
    syncNewProjectModalUI();
  } catch (e) {
    if (listEl) listEl.innerHTML = `<div class="muted small" style="padding:18px;color:#fca5a5;">${escapeHtml(e.message)}</div>`;
  }
}

function renderFsBreadcrumbs(crumbs) {
  const el = $("fs-breadcrumbs");
  if (!el) return;
  let hiddenSegs = [];
  let shownSegs = crumbs;
  if (crumbs.length > 4) {
    hiddenSegs = crumbs.slice(0, crumbs.length - 3);
    shownSegs = crumbs.slice(-3);
  }
  el.innerHTML = "";

  if (hiddenSegs.length) {
    const ovBtn = document.createElement("button");
    ovBtn.type = "button";
    ovBtn.className = "np-crumb-btn";
    ovBtn.textContent = "…";
    ovBtn.title = "Show parent folders";

    const menu = document.createElement("div");
    menu.className = `np-crumb-menu ${state.npCrumbMenuOpen ? "open" : ""}`;
    for (const s of hiddenSegs) {
      const mi = document.createElement("button");
      mi.type = "button";
      mi.className = "np-crumb-menu-item";
      mi.textContent = s.path;
      mi.onclick = (e) => {
        e.stopPropagation();
        state.npCrumbMenuOpen = false;
        browseFsPath(s.path, false);
      };
      menu.appendChild(mi);
    }
    ovBtn.onclick = (e) => {
      e.stopPropagation();
      state.npCrumbMenuOpen = !state.npCrumbMenuOpen;
      menu.classList.toggle("open", state.npCrumbMenuOpen);
    };
    const sep = document.createElement("span");
    sep.className = "np-crumb-sep";
    sep.textContent = "/";
    el.appendChild(ovBtn);
    el.appendChild(sep);
    el.appendChild(menu);
  }

  shownSegs.forEach((c, idx) => {
    const isLast = idx === shownSegs.length - 1;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `np-crumb-btn ${isLast ? "current" : ""}`;
    btn.textContent = c.name === "/" ? "/" : c.name;
    btn.title = c.path;
    btn.onclick = (e) => {
      e.stopPropagation();
      browseFsPath(c.path, false);
    };
    el.appendChild(btn);
    if (!isLast && c.path !== "/") {
      const sep = document.createElement("span");
      sep.className = "np-crumb-sep";
      sep.textContent = "/";
      el.appendChild(sep);
    }
  });
}

function renderFsDirList() {
  const listEl = $("fs-dir-list");
  if (!listEl) return;
  const q = ($("fs-filter-input")?.value || "").trim().toLowerCase();
  const dirs = q ? state.fsAllDirs.filter((d) => d.name.toLowerCase().includes(q)) : state.fsAllDirs;
  const curName = state.fsCurrentPath === "/" ? "/" : (state.fsCurrentPath.split("/").filter(Boolean).pop() || "folder");
  listEl.innerHTML = "";
  if (!dirs.length) {
    listEl.innerHTML = `
      <div class="np-empty-state">
        <div class="np-empty-icon">${NP_ICONS.folder}</div>
        <div class="np-empty-title">${q ? `No folders matching "${escapeHtml(q)}"` : `No subfolders in ${escapeHtml(curName)}`}</div>
        <div class="np-empty-sub">${q ? "Clear your filter or create a new subfolder." : "This folder is ready to use as your workspace, or click + Folder to create one."}</div>
      </div>
    `;
    return;
  }
  for (const d of dirs) {
    const isSel = state.fsSelectedPath === d.path;
    const isHidden = d.name.startsWith(".");
    const row = document.createElement("div");
    row.className = `np-folder-row ${isSel ? "selected" : ""}`;
    row.role = "option";
    row.tabIndex = 0;
    row.title = `${d.path}\nClick: select · Double-click: open`;
    const badgesHtml = (d.badges || []).slice(0, 3).map((b) => {
      const low = b.toLowerCase();
      const cls = low === "rust" ? "rust" : (low.includes("api") || low.includes("project") ? "api" : (low === "git" ? "git" : ""));
      return `<span class="fs-badge ${cls}">${escapeHtml(b)}</span>`;
    }).join("");
    const cntStr = typeof d.sub_dirs === "number" && d.sub_dirs >= 0
      ? (d.sub_dirs === 0 ? "empty" : `${d.sub_dirs} ${d.sub_dirs === 1 ? "dir" : "dirs"}`)
      : "";
    row.innerHTML = `
      <div class="np-folder-row-left">
        <span class="np-folder-row-icon">${NP_ICONS.folder}</span>
        <span class="np-folder-row-name ${isHidden ? "hidden-dir" : ""}">${escapeHtml(d.name)}</span>
      </div>
      <div class="np-folder-row-right">
        ${badgesHtml}
        ${cntStr ? `<span>${cntStr}</span>` : ""}
        ${NP_ICONS.chevron}
      </div>
    `;
    row.onclick = (e) => {
      e.stopPropagation();
      state.fsSelectedPath = d.path;
      const nameInput = $("new-proj-name");
      if (nameInput && (state.projAutoNamed || !nameInput.value.trim())) {
        nameInput.value = d.name;
        state.projAutoNamed = true;
      }
      renderFsDirList();
      renderNpSidebar();
      renderNpDestination();
    };
    row.ondblclick = (e) => {
      e.stopPropagation();
      if ($("fs-filter-input")) $("fs-filter-input").value = "";
      browseFsPath(d.path, false);
    };
    row.onkeydown = (e) => {
      if (e.key === "Enter") { e.preventDefault(); browseFsPath(d.path, false); }
    };
    listEl.appendChild(row);
  }
}

function openInlineNewFolder() {
  const row = $("np-inline-new-row");
  const inp = $("np-new-folder-input");
  if (!row || !inp) return;
  row.classList.add("open");
  inp.value = "";
  setTimeout(() => inp.focus(), 20);
}

function closeInlineNewFolder() {
  $("np-inline-new-row")?.classList.remove("open");
  if ($("np-new-folder-input")) $("np-new-folder-input").value = "";
}

async function commitInlineNewFolder() {
  const parent = state.fsCurrentPath;
  const name = ($("np-new-folder-input")?.value || "").trim().replace(/[/\\]/g, "");
  if (!parent || !name) { closeInlineNewFolder(); return; }
  try {
    const res = await api("/api/fs/mkdir", { method: "POST", body: { parent, name } });
    closeInlineNewFolder();
    uiToast(`Created folder: ${res.name}`, "success", 2200);
    await browseFsPath(parent, false);
    state.fsSelectedPath = res.path;
    const nameInput = $("new-proj-name");
    if (nameInput && (state.projAutoNamed || !nameInput.value.trim())) {
      nameInput.value = res.name;
      state.projAutoNamed = true;
    }
    syncNewProjectModalUI();
  } catch (e) {
    uiToast(`Folder creation failed: ${e.message}`, "error");
  }
}

async function createNewProject() {
  const name = $("new-proj-name").value.trim();
  const dest = _npResolvedWorkspace();
  const ws = dest.isAutoDefault ? "" : dest.full;
  try {
    if (state.changingFolderProjectId) {
      const targetId = state.changingFolderProjectId;
      const newDir = dest.full || ws;
      if (!newDir) { uiToast("Choose a valid folder first.", "warn"); return; }
      await api(`/api/projects/${encodeURIComponent(targetId)}`, {
        method: "PATCH",
        body: { ...(name ? { name } : {}), workspace_dir: newDir },
      });
      state.changingFolderProjectId = null;
      $("new-project-modal").classList.add("hidden");
      await loadPersonaSessions("age");
      renderProjectHeaderCrumb();
      uiToast(`Folder updated → ${_npShortPath(newDir)}`, "success", 2500);
      return;
    }
    const carry = _currentChatCarryoverConfig();
    const activeSid = getActiveSessionId("age");
    const activeSess = (state.sessionsByPersona.age || []).find((s) => s.id === activeSid);
    const reuseEmptyStandalone = Boolean(activeSess && !activeSess.project_id && _isCurrentAgentChatEmpty());
    const fallbackName = ws ? ws.split(/[\\/]/).filter(Boolean).pop() : "";
    const res = await api("/api/projects", {
      method: "POST",
      body: {
        name: name || fallbackName,
        workspace_dir: ws,
        create_initial_session: !reuseEmptyStandalone,
        ...carry,
      },
    });
    $("new-project-modal").classList.add("hidden");
    const proj = res.project;
    let sess = res.session;
    if (proj && reuseEmptyStandalone && activeSid) {
      sess = await api(`/api/personas/age/sessions/${encodeURIComponent(activeSid)}`, {
        method: "PATCH",
        body: { project_id: proj.id },
      });
    }
    if (proj) {
      state.activeProjectId = proj.id;
      state.expandedProjects[proj.id] = true;
    }
    if (sess) {
      state.activeSessionByPersona.age = sess.id;
      localStorage.setItem("my_assistant_session_age", sess.id);
    }
    await loadPersonaSessions("age");
    if (sess) await openAgentProjectChat(sess.id, proj?.id);
  } catch (e) {
    uiToast(`Create project failed: ${e.message}`, "error");
  }
}

let _creatingChat = false;
async function createStandaloneChat() {
  if (_creatingChat) return;
  _creatingChat = true;
  switchView("chat"); // show the chat screen at once (from Contacts or Settings too), even before the server answers
  let created;
  try {
    created = await api("/api/personas/age/sessions", {
      method: "POST",
      body: { title: window.t("btn_new_chat"), standalone: true, ..._currentChatCarryoverConfig() },
    });
  } catch (err) {
    uiToast(err.message || String(err), "error");
    return;
  } finally {
    _creatingChat = false;
  }
  state.activeProjectId = null;
  state.activeSessionByPersona.age = created.id;
  localStorage.setItem("my_assistant_session_age", created.id);
  await loadPersonaSessions("age");
  await openAgentProjectChat(created.id, null);
  $("chat-input")?.focus();
}

async function createChatInProject(projectId) {
  if (!projectId) return createStandaloneChat();
  if (_creatingChat) return;
  _creatingChat = true;
  switchView("chat");
  let created;
  try {
    created = await api("/api/personas/age/sessions", {
      method: "POST",
      body: { title: window.t("btn_new_chat"), project_id: projectId, ..._currentChatCarryoverConfig() },
    });
  } catch (err) {
    uiToast(err.message || String(err), "error");
    return;
  } finally {
    _creatingChat = false;
  }
  state.activeProjectId = created.project_id || projectId;
  if (state.activeProjectId) state.expandedProjects[state.activeProjectId] = true;
  state.activeSessionByPersona.age = created.id;
  localStorage.setItem("my_assistant_session_age", created.id);
  await loadPersonaSessions("age");
  await openAgentProjectChat(created.id, state.activeProjectId);
  $("chat-input")?.focus();
}

async function switchAgentSession(sid, projectId = undefined) {
  const prevProj = state.activeProjectId;
  state.activeSessionByPersona.age = sid || null;
  localStorage.setItem("my_assistant_session_age", sid || "");
  syncSideChat();
  if (projectId !== undefined) state.activeProjectId = projectId;
  else {
    const found = (state.sessionsByPersona.age || []).find((s) => s.id === sid);
    if (found?.project_id) state.activeProjectId = found.project_id;
  }
  if (state.activeProjectId && state.activeProjectId !== prevProj) {
    state.termCwd = "";
    if (state.logsPanelOpen && state.workbenchTab === "terminal") {
      initNativeTerminal(true);
    }
  }
  renderProjectsTree();
  renderProjectHeaderCrumb();
  renderProjectPickerMenu();
  refreshActivePersonaHeader();
  syncEffortAndPermUI();
  renderTaskTrackerBar([]); // Immediately clear previous chat's tasks before fetching new chat's tasks!
  const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
  const msgs = await api(`/api/personas/age/messages${q}`);
  renderChatMessages(msgs);
  loadContextStats();
  await loadRecentLogs();
}

async function deleteAgentSession(sid) {
  if (!sid) return;
  if (!(await uiConfirm(window.t("confirm_delete_chat"), { title: window.t("delete"), danger: true }))) return;
  await api(`/api/personas/age/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" });
  if (state.activeSessionByPersona.age === sid) localStorage.removeItem("my_assistant_session_age");
  await loadPersonaSessions("age");
  await switchAgentSession(state.activeSessionByPersona.age || "");
  uiToast("Chat deleted.", "info");
}

async function deleteProject(projectId) {
  if (!projectId) return;
  if (!(await uiConfirm(window.t("confirm_delete_project"), { title: window.t("delete"), danger: true }))) return;
  await api(`/api/projects/${encodeURIComponent(projectId)}`, { method: "DELETE" });
  if (state.activeProjectId === projectId) state.activeProjectId = null;
  await loadPersonaSessions("age");
  await switchAgentSession(state.activeSessionByPersona.age || "");
  uiToast("Project removed from list (files on disk kept).", "info");
}

async function openProjectMdModal(projectId) {
  const pid = projectId || state.activeProjectId;
  if (!pid) return;
  const res = await api(`/api/projects/${encodeURIComponent(pid)}/memory`);
  state.editingProjectMdId = pid;
  $("project-md-path").textContent = res.path || res.workspace_dir || "";
  $("project-md-editor").value = res.content || "";
  $("project-md-status").textContent = "";
  $("project-md-modal").classList.remove("hidden");
}

async function saveProjectMdModal() {
  if (!state.editingProjectMdId) return;
  await api(`/api/projects/${encodeURIComponent(state.editingProjectMdId)}/memory`, {
    method: "PUT",
    body: { content: $("project-md-editor").value },
  });
  $("project-md-status").textContent = `✅ ${window.t("project_md_saved")}`;
  setTimeout(() => ($("project-md-status").textContent = ""), 2500);
}

/* ── Composer Sub-bar: Persona, Model, Effort & Permission ───── */

function localizedPersonaName(p) {
  const key = `persona_${p.id}`;
  const tr = window.t(key);
  return tr !== key ? tr : p.name;
}

function renderPersonaPickerMenu() {
  const list = $("persona-picker-list");
  if (!list) return;
  list.innerHTML = "";
  for (const p of state.personas) {
    const active = p.id === state.activePersonaId;
    const btn = document.createElement("button");
    btn.className = `up-menu-item ${active ? "active" : ""}`;
    btn.innerHTML = `
      <div class="up-menu-text">
        <span class="up-menu-title">
          <span>${p.emoji}</span>
          <span>${escapeHtml(localizedPersonaName(p))}</span>
          <span class="muted small mono">${p.command}</span>
          ${p.pin_protected ? `<span class="small" title="PIN Protected">🔒</span>` : ""}
        </span>
        <span class="up-menu-desc">${escapeHtml(p.model)}</span>
      </div>
      <span class="up-check">✓</span>
    `;
    btn.onclick = () => {
      closeAllPopovers();
      selectPersona(p.id);
    };
    list.appendChild(btn);
  }
}

function isRemoteBackend(backend) {
  return Boolean(backend && backend !== "ollama" && backend !== "openai_compat");
}

function isCliProvider(prov) {
  return Boolean(prov && prov.auth === "cli");
}

function isCliBackend(backend) {
  if (!backend) return false;
  if ((state.remoteProviders || []).some((p) => p.id === backend && p.auth === "cli")) return true;
  return String(backend).endsWith("_cli");
}

const DEFAULT_EFFORT_PROFILES = {
  local: [
    { id: "low", label: "Low", desc: "Fastest response, minimal local thinking" },
    { id: "medium", label: "Medium", recommended: true, desc: "Balanced speed & reasoning" },
    { id: "high", label: "High", desc: "Deep local thinking & more tool steps" },
  ],
  anthropic: [
    { id: "low", label: "Low", desc: "Fastest answers, no extended thinking" },
    { id: "medium", label: "Medium", recommended: true, desc: "Balanced extended thinking (4K budget)" },
    { id: "high", label: "High", desc: "Thorough extended thinking (12K budget)" },
    { id: "extra", label: "Extra", desc: "Very deep multi-step analysis (24K budget)" },
    { id: "max", label: "Max", warn: "8×+", desc: "Maximum thinking budget (48K tokens · high usage)" },
  ],
  openai: [
    { id: "low", label: "Low", desc: "Quickest reasoning" },
    { id: "medium", label: "Medium", recommended: true, desc: "Balanced reasoning" },
    { id: "high", label: "High", desc: "Deep multi-step reasoning" },
    { id: "extra", label: "Extra", desc: "Maximum reasoning effort" },
  ],
  cloud: [
    { id: "low", label: "Low", desc: "Fast & concise" },
    { id: "medium", label: "Medium", recommended: true, desc: "Balanced speed & depth" },
    { id: "high", label: "High", desc: "Deep reasoning & verification" },
    { id: "max", label: "Max", desc: "Maximum depth & step budget" },
  ],
};

function getEffortLevelsForBackend(backend, modelId = "") {
  const b = (backend || "ollama").toLowerCase();
  if (!isRemoteBackend(b)) return DEFAULT_EFFORT_PROFILES.local;
  const prov = (state.remoteProviders || []).find((p) => p.id === b);
  // Per-model effort levels take precedence (e.g. OpenCode variants, Codex supported_reasoning_levels, Claude Haiku)
  if (prov && Array.isArray(prov.models) && prov.models.length) {
    const target = String(modelId || "default").trim() || "default";
    const mHit = prov.models.find((m) => m.name === target);
    if (mHit) {
      if (mHit.effort_fixed || (Array.isArray(mHit.effort_levels) && mHit.effort_levels.length === 0)) {
        return [{ id: "default", label: "Default", desc: "Fixed reasoning profile for this model (no selectable effort variants)", fixed: true }];
      }
      if (Array.isArray(mHit.effort_levels) && mHit.effort_levels.length) {
        return mHit.effort_levels;
      }
    }
  }
  if (prov && Array.isArray(prov.effort_levels) && prov.effort_levels.length) {
    return prov.effort_levels;
  }
  if (isCliProvider(prov)) {
    return [{ id: "default", label: "Default", desc: "Uses this CLI model's default reasoning profile", fixed: true }];
  }
  if (b === "anthropic") return DEFAULT_EFFORT_PROFILES.anthropic;
  if (b === "openai") return DEFAULT_EFFORT_PROFILES.openai;
  return DEFAULT_EFFORT_PROFILES.cloud;
}

function formatModelDisplayName(backend, modelId) {
  const raw = String(modelId || "").trim();
  if (!raw) return "";
  if (isCliBackend(backend)) {
    const prov = (state.remoteProviders || []).find((p) => p.id === backend);
    const cliName = prov ? subDisplayName(prov) : backend;
    if (raw === "default" || raw === "auto") return cliName;
    const hit = (prov?.models || []).find((m) => m.name === raw);
    return `${cliName} · ${hit?.label || raw}`;
  }
  if (isRemoteBackend(backend)) {
    const prov = (state.remoteProviders || []).find((p) => p.id === backend);
    const hit = (prov?.models || []).find((m) => m.name === raw);
    if (hit?.label) return hit.label;
    // Clean fallback formatting even before /api/providers finishes loading (strips -20250514 dates!)
    if (backend === "anthropic" || raw.toLowerCase().startsWith("claude-")) {
      const cleaned = raw.toLowerCase().replace(/^claude[-_]/, "").replace(/(?:[-_]20\d{6})+$/, "");
      const fam = ["fable", "opus", "sonnet", "haiku"].find((f) => cleaned.includes(f));
      const nums = (cleaned.match(/(?<![0-9])\d{1,2}(?![0-9])/g) || []).slice(0, 2);
      if (fam) {
        const ver = nums.length === 2 ? `${nums[0]}.${nums[1]}` : (nums[0] || "");
        return `${fam[0].toUpperCase()}${fam.slice(1)} ${ver}`.trim();
      }
    }
    return raw.replace(/(?:[-_](?:20\d{6}|20\d{2}-\d{2}-\d{2}))+$/, "");
  }
  return raw;
}

function getActiveChatModelConfig() {
  const activeP = state.personas.find((x) => x.id === state.activePersonaId);
  const pid = state.activePersonaId || "age";
  const fallbackBackend = activeP?.backend || "ollama";
  const fallbackModel = activeP?.model || "";
  if (pid === "age") {
    const sid = getActiveSessionId("age");
    const sess = (state.sessionsByPersona.age || []).find((s) => s.id === sid);
    if (sess) {
      return {
        backend: (sess.backend || "").trim() || fallbackBackend,
        model: (sess.model || "").trim() || fallbackModel,
        effort: (sess.effort || "").trim() || "medium",
        permissionMode: (sess.permission_mode || "").trim() || "auto",
        harnessMode: (sess.harness_mode || "").trim() || "auto",
        sessionId: sess.id,
        isPerChat: true,
      };
    }
  }
  return {
    backend: fallbackBackend,
    model: fallbackModel,
    effort: localStorage.getItem(`my_assistant_effort_${pid}`) || "medium",
    permissionMode: localStorage.getItem(`my_assistant_perm_${pid}`) || "auto",
    harnessMode: localStorage.getItem(`my_assistant_harness_${pid}`) || "auto",
    sessionId: null,
    isPerChat: false,
  };
}

function setActiveChatEffort(levelId, { persist = true } = {}) {
  const lvl = String(levelId || "medium").trim().toLowerCase();
  state.effort = lvl;
  const pid = state.activePersonaId || "age";
  if (pid === "age") {
    const sid = getActiveSessionId("age");
    const sess = (state.sessionsByPersona.age || []).find((s) => s.id === sid);
    if (sess) {
      sess.effort = lvl;
      if (persist) {
        api(`/api/personas/age/sessions/${encodeURIComponent(sess.id)}`, {
          method: "PATCH",
          body: { effort: lvl },
        }).catch(() => {});
      }
      return;
    }
  }
  if (persist) localStorage.setItem(`my_assistant_effort_${pid}`, lvl);
}

function setActiveChatPerm(permId, { persist = true } = {}) {
  const perm = String(permId || "auto").trim().toLowerCase();
  state.permissionMode = perm;
  const pid = state.activePersonaId || "age";
  if (pid === "age") {
    const sid = getActiveSessionId("age");
    const sess = (state.sessionsByPersona.age || []).find((s) => s.id === sid);
    if (sess) {
      sess.permission_mode = perm;
      if (persist) {
        api(`/api/personas/age/sessions/${encodeURIComponent(sess.id)}`, {
          method: "PATCH",
          body: { permission_mode: perm },
        }).catch(() => {});
      }
      return;
    }
  }
  if (persist) localStorage.setItem(`my_assistant_perm_${pid}`, perm);
}

function setActiveChatHarness(modeId, { persist = true } = {}) {
  const hm = String(modeId || "auto").trim().toLowerCase();
  const clean = ["auto", "freehand", "guided"].includes(hm) ? hm : "auto";
  state.harnessMode = clean;
  const pid = state.activePersonaId || "age";
  if (pid === "age") {
    const sid = getActiveSessionId("age");
    const sess = (state.sessionsByPersona.age || []).find((s) => s.id === sid);
    if (sess) {
      sess.harness_mode = clean;
      if (persist) {
        api(`/api/personas/age/sessions/${encodeURIComponent(sess.id)}`, {
          method: "PATCH",
          body: { harness_mode: clean },
        }).catch(() => {});
      }
      return;
    }
  }
  if (persist) localStorage.setItem(`my_assistant_harness_${pid}`, clean);
}

async function loadRemoteProviders() {
  try {
    const res = await api("/api/providers");
    state.remoteProviders = res.providers || [];
    refreshActivePersonaHeader();
    syncEffortAndPermUI();
    if (!$("model-picker-menu")?.classList.contains("hidden") && (state.modelPickerTab === "remote" || state.modelPickerTab === "cli")) {
      renderQuickModelList();
    }
    if (state.activeView === "settings" && state.activeSettingsTab === "personas") {
      renderEditorBackendModels(false);
    }
    if (state.activeView === "settings" && state.activeSettingsTab === "providers") {
      renderSettingsProvidersVault();
    }
  } catch (_) {}
}

async function switchPersonaModel(backend, modelName) {
  const activeP = state.personas.find((x) => x.id === state.activePersonaId);
  if (!activeP) return;
  const eff = getActiveChatModelConfig();
  if (eff.backend === backend && eff.model === modelName) {
    closeAllPopovers();
    return;
  }
  try {
    let res = null;
    if (eff.isPerChat && eff.sessionId) {
      // Save independently on THIS chat session so each chat can use its own Local or Remote model!
      res = await api(`/api/personas/age/sessions/${encodeURIComponent(eff.sessionId)}`, {
        method: "PATCH",
        body: { backend, model: modelName },
      });
      const sess = (state.sessionsByPersona.age || []).find((s) => s.id === eff.sessionId);
      if (sess) {
        sess.backend = backend;
        sess.model = modelName;
      }
    } else {
      res = await api(`/api/personas/${activeP.id}`, {
        method: "PUT",
        body: { backend, model: modelName },
      });
      activeP.backend = backend;
      activeP.model = modelName;
    }
    closeAllPopovers();
    refreshActivePersonaHeader();
    syncEffortAndPermUI();
    loadContextStats();
    loadSystemStatus().catch(() => {});
    const freed = Array.isArray(res?.unloaded_models) && res.unloaded_models.length
      ? ` · Freed VRAM (${res.unloaded_models.join(", ")})`
      : "";
    const niceName = formatModelDisplayName(backend, modelName);
    const tag = isCliBackend(backend) ? `💻 ${niceName}` : (isRemoteBackend(backend) ? `☁️ ${niceName}` : niceName);
    const scopeNote = eff.isPerChat ? " (this chat)" : "";
    uiToast(`Switched to ${tag}${scopeNote}${freed}`, "success", 3200);
  } catch (e) {
    uiToast(`Model switch failed: ${e.message}`, "error");
  }
}

function renderQuickModelList() {
  const list = $("quick-model-list");
  if (!list) return;
  const eff = getActiveChatModelConfig();
  const currentModel = eff.model || "";
  const currentBackend = eff.backend || "ollama";
  const tab = state.modelPickerTab || "local";
  const isRemoteTab = tab === "remote";
  const isCliTab = tab === "cli";

  syncEffortAndPermUI();
  $("model-tab-local")?.classList.toggle("active", !isRemoteTab && !isCliTab);
  $("model-tab-remote")?.classList.toggle("active", isRemoteTab);
  $("model-tab-cli")?.classList.toggle("active", isCliTab);

  list.innerHTML = "";
  if (!isRemoteTab && !isCliTab) {
    const ollamaModels = [...(state.system?.available_models?.ollama || [])]
      .sort((a, b) => (Number(b.size_gb) || 0) - (Number(a.size_gb) || 0));
    const names = ollamaModels.map((m) => ({ name: m.name, meta: m.size_gb ? `${m.size_gb} GB · Local GPU` : "Ollama Local" }));
    if (!isRemoteBackend(currentBackend) && currentModel && !names.some((x) => x.name === currentModel)) {
      names.unshift({ name: currentModel, meta: currentBackend });
    }
    if (!names.length) {
      list.innerHTML = `<div class="muted small" style="padding:10px;">No local Ollama models detected.</div>`;
      return;
    }
    for (const m of names) {
      const active = !isRemoteBackend(currentBackend) && m.name === currentModel;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `up-menu-item ${active ? "active" : ""}`;
      btn.innerHTML = `
        <div class="up-menu-text">
          <span class="up-menu-title">${escapeHtml(m.name)}</span>
          <span class="up-menu-desc">${escapeHtml(m.meta)}</span>
        </div>
        <span class="up-check">✓</span>
      `;
      btn.onclick = (e) => {
        e.stopPropagation();
        switchPersonaModel("ollama", m.name);
      };
      list.appendChild(btn);
    }
    return;
  }

  // Remote API or Official CLI Agents tab
  const allProvs = state.remoteProviders || [];
  if (!allProvs.length) {
    list.innerHTML = `<div class="muted small" style="padding:10px;">Loading providers…</div>`;
    loadRemoteProviders();
    return;
  }
  const providers = isCliTab ? allProvs.filter(isCliProvider) : allProvs.filter((p) => !isCliProvider(p));

  for (const prov of providers) {
    const isExpanded = state.expandedRemoteProvider === prov.id;
    const isEditing = state.editingKeyProvider === prov.id;
    const isActiveProv = currentBackend === prov.id;
    const isCli = isCliProvider(prov);
    const card = document.createElement("div");
    card.className = `remote-prov-card ${isExpanded ? "open" : ""}`;

    const head = document.createElement("button");
    head.type = "button";
    head.className = "remote-prov-head";
    const isSub = isSubscriptionProvider(prov);
    const rightBadge = isCli
      ? (prov.configured
          ? `<span class="remote-key-hint" title="${escapeHtml(prov.exe || prov.exe_name || "")}">${escapeHtml(prov.key_hint || window.t("cli_installed") || "Installed")}</span>`
          : `<span class="muted" style="font-size:10.8px;">${escapeHtml(window.t("cli_not_installed") || "Not installed")}</span>`)
      : isSub && prov.needs_reauth
        ? `<span class="sub-badge warn">${escapeHtml(window.t("sub_reauth"))}</span>`
        : prov.configured
          ? `<span class="remote-key-hint" title="${isSub ? escapeHtml(window.t("sub_connected")) : "Encrypted API key saved"}">${escapeHtml(prov.key_hint || "Configured")}</span>`
          : `<span class="muted" style="font-size:10.8px;">${isSub ? escapeHtml(window.t("sub_signin_short")) : "+ API key"}</span>`;
    head.innerHTML = `
      <span class="remote-prov-left">
        <span class="remote-status-dot ${prov.configured ? "on" : ""}"></span>
        <span>${escapeHtml(prov.name)}</span>
        ${isActiveProv ? `<span class="count-pill" style="font-size:9.5px;">Active</span>` : ""}
      </span>
      <span style="display:inline-flex;align-items:center;gap:6px;flex-shrink:0;">
        ${rightBadge}
        <span class="muted" style="font-size:10px;">${isExpanded ? "▾" : "▸"}</span>
      </span>
    `;
    head.onclick = (e) => {
      e.stopPropagation();
      state.expandedRemoteProvider = isExpanded ? null : prov.id;
      if (state.expandedRemoteProvider !== state.editingKeyProvider) state.editingKeyProvider = null;
      state.remoteModelFilter = "";
      renderQuickModelList();
    };
    card.appendChild(head);

    if (isExpanded) {
      const body = document.createElement("div");
      body.className = "remote-prov-body";
      body.onclick = (e) => e.stopPropagation();

      if (isCli && (!prov.configured || isEditing)) {
        const note = document.createElement("div");
        note.className = "remote-key-note";
        note.innerHTML = `${formatInlineCodeText(prov.account_hint || "")}<br><span class="mono">${escapeHtml(prov.install_hint || "")}</span><br>${formatInlineCodeText(prov.login_hint || "")}`;
        body.appendChild(note);

        const pathRow = document.createElement("div");
        pathRow.className = "remote-key-row";
        const pathInp = document.createElement("input");
        pathInp.type = "text";
        pathInp.autocomplete = "off";
        pathInp.spellcheck = false;
        pathInp.placeholder = window.t("cli_path_placeholder") || `Path to ${prov.exe_name} (optional)…`;
        pathInp.value = prov.custom_exe || "";
        const savePathBtn = document.createElement("button");
        savePathBtn.type = "button";
        savePathBtn.className = "btn-primary small";
        savePathBtn.textContent = window.t("cli_detect") || "Detect";
        const doSaveCli = async () => {
          savePathBtn.disabled = true;
          savePathBtn.textContent = "…";
          try {
            const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/cli-config`, {
              method: "POST",
              body: { exe: pathInp.value.trim() },
            });
            state.remoteProviders = res.providers || state.remoteProviders;
            state.editingKeyProvider = null;
            const found = res.provider?.configured;
            uiToast(found ? `💻 ${prov.name} ready (${res.provider.exe})` : `${prov.name} (\`${prov.exe_name}\`) not found yet`, found ? "success" : "warn", 3200);
            renderQuickModelList();
            if (state.activeView === "settings" && state.activeSettingsTab === "providers") renderSettingsProvidersVault();
          } catch (err) {
            uiToast(err.message || String(err), "error");
            savePathBtn.disabled = false;
            savePathBtn.textContent = window.t("cli_detect") || "Detect";
          }
        };
        savePathBtn.onclick = doSaveCli;
        pathInp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); doSaveCli(); } };
        pathRow.appendChild(pathInp);
        pathRow.appendChild(savePathBtn);
        if (isEditing) {
          const cancelBtn = document.createElement("button");
          cancelBtn.type = "button";
          cancelBtn.className = "remote-mini-btn";
          cancelBtn.textContent = "✕";
          cancelBtn.onclick = () => { state.editingKeyProvider = null; renderQuickModelList(); };
          pathRow.appendChild(cancelBtn);
        }
        body.appendChild(pathRow);
      } else if (isSub && (!prov.configured || prov.needs_reauth)) {
        const note = document.createElement("div");
        note.className = "remote-key-note";
        note.textContent = prov.plan_hint || "";
        body.appendChild(note);
        const sbtn = document.createElement("button");
        sbtn.type = "button";
        sbtn.className = "btn-primary small";
        sbtn.textContent = prov.signin_label || window.t("sub_signin_btn");
        sbtn.onclick = (e) => { e.stopPropagation(); startSubscriptionSignIn(prov); };
        body.appendChild(sbtn);
      } else if (!prov.configured || isEditing) {
        const note = document.createElement("div");
        note.className = "remote-key-note";
        note.innerHTML = `🔐 Encrypted at rest (AES-Fernet) · Never stored in browser${prov.docs_hint ? ` · <span class="mono">${escapeHtml(prov.docs_hint)}</span>` : ""}`;
        body.appendChild(note);

        let baseInput = null;
        if (prov.needs_base_url) {
          baseInput = document.createElement("input");
          baseInput.type = "text";
          baseInput.autocomplete = "off";
          baseInput.spellcheck = false;
          baseInput.setAttribute("data-lpignore", "true");
          baseInput.placeholder = "Base URL (e.g. https://api.example.com/v1)";
          baseInput.value = prov.base_url || "";
          baseInput.style.cssText = "font-size:11.5px;padding:6px 8px;";
          body.appendChild(baseInput);
        }

        const keyRow = document.createElement("div");
        keyRow.className = "remote-key-row";
        const keyInp = document.createElement("input");
        keyInp.type = "text";
        keyInp.className = "secret-mask";
        keyInp.autocomplete = "off";
        keyInp.spellcheck = false;
        keyInp.setAttribute("data-lpignore", "true");
        keyInp.setAttribute("data-1p-ignore", "true");
        keyInp.placeholder = prov.key_placeholder || "Paste API key…";

        const saveBtn = document.createElement("button");
        saveBtn.type = "button";
        saveBtn.className = "btn-primary small";
        saveBtn.textContent = "Save";
        const doSaveKey = async () => {
          const apiKey = keyInp.value.trim();
          const baseUrl = baseInput ? baseInput.value.trim() : null;
          if (!prov.needs_base_url && !apiKey) {
            uiToast(`Enter your ${prov.name} API key first.`, "warn");
            keyInp.focus();
            return;
          }
          saveBtn.disabled = true;
          saveBtn.textContent = "…";
          try {
            const payload = { api_key: apiKey };
            if (baseUrl !== null) payload.base_url = baseUrl;
            const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/key`, {
              method: "POST",
              body: payload,
            });
            keyInp.value = "";
            state.remoteProviders = res.providers || state.remoteProviders;
            state.editingKeyProvider = null;
            state.expandedRemoteProvider = prov.id;
            const cnt = res.provider?.models?.length || 0;
            uiToast(`🔐 ${prov.name} saved (encrypted) · ${cnt} model${cnt === 1 ? "" : "s"} ready`, "success", 3200);
            renderQuickModelList();
          } catch (err) {
            uiToast(`Failed to save key: ${err.message}`, "error", 3600);
            saveBtn.disabled = false;
            saveBtn.textContent = "Save";
          }
        };
        saveBtn.onclick = doSaveKey;
        keyInp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); doSaveKey(); } };
        keyRow.appendChild(keyInp);
        keyRow.appendChild(saveBtn);
        if (isEditing) {
          const cancelBtn = document.createElement("button");
          cancelBtn.type = "button";
          cancelBtn.className = "remote-mini-btn";
          cancelBtn.textContent = "✕";
          cancelBtn.onclick = () => { state.editingKeyProvider = null; renderQuickModelList(); };
          keyRow.appendChild(cancelBtn);
        }
        body.appendChild(keyRow);
        setTimeout(() => (baseInput && !baseInput.value ? baseInput : keyInp).focus(), 20);
      } else {
        // Configured provider: toolbar + searchable models list + custom model slug
        const bar = document.createElement("div");
        bar.className = "remote-prov-bar";
        bar.innerHTML = isCli
          ? `<span>💻 <span class="mono" title="${escapeHtml(prov.exe || "")}">${escapeHtml(prov.key_hint || prov.exe_name || "CLI")}</span></span>`
          : isSub
            ? `<span>✅ ${escapeHtml(window.t("sub_using_plan").replace("{name}", subDisplayName(prov)))}${prov.usage_url ? ` · <a href="${escapeHtml(prov.usage_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(window.t("sub_manage_usage"))}</a>` : ""}</span>`
            : `<span>🔐 Key: <span class="mono">${escapeHtml(prov.key_hint || "saved")}</span></span>`;
        const barActs = document.createElement("span");
        barActs.style.cssText = "display:inline-flex;gap:4px;";

        const refBtn = document.createElement("button");
        refBtn.type = "button";
        refBtn.className = "remote-mini-btn";
        refBtn.title = "Fetch live model list from provider";
        refBtn.textContent = "↻ Refresh";
        refBtn.onclick = async () => {
          refBtn.textContent = "…";
          try {
            const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/refresh`, { method: "POST" });
            state.remoteProviders = res.providers || state.remoteProviders;
            uiToast(`${prov.name}: ${res.provider?.models?.length || 0} models synced`, "success", 2200);
            renderQuickModelList();
          } catch (err) {
            uiToast(`Refresh failed: ${err.message}`, "error");
            refBtn.textContent = "↻ Refresh";
          }
        };

        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "remote-mini-btn";
        editBtn.title = "Update encrypted API key";
        editBtn.textContent = "🔑 Key";
        editBtn.onclick = () => { state.editingKeyProvider = prov.id; renderQuickModelList(); };

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "remote-mini-btn danger";
        delBtn.title = "Delete stored API key";
        delBtn.textContent = "🗑";
        delBtn.onclick = async () => {
          if (!(await uiConfirm(`Remove encrypted API key for ${prov.name}?`, { title: prov.name, danger: true }))) return;
          const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/key`, { method: "DELETE" });
          state.remoteProviders = res.providers || [];
          uiToast(`Removed ${prov.name} API key`, "info", 2200);
          renderQuickModelList();
        };

        barActs.appendChild(refBtn);
        if (isCli) {
          const pathBtn = document.createElement("button");
          pathBtn.type = "button";
          pathBtn.className = "remote-mini-btn";
          pathBtn.title = "Set custom executable path";
          pathBtn.textContent = "⚙ Path";
          pathBtn.onclick = () => { state.editingKeyProvider = prov.id; renderQuickModelList(); };
          barActs.appendChild(pathBtn);
        } else if (isSub) {
          const outBtn = document.createElement("button");
          outBtn.type = "button";
          outBtn.className = "remote-mini-btn danger";
          outBtn.textContent = window.t("sub_signout_btn");
          outBtn.onclick = (e) => { e.stopPropagation(); signOutSubscription(prov); };
          barActs.appendChild(outBtn);
        } else {
          barActs.appendChild(editBtn);
          barActs.appendChild(delBtn);
        }
        bar.appendChild(barActs);
        body.appendChild(bar);

        const allModels = prov.models || [];
        const modelsWrap = document.createElement("div");
        modelsWrap.className = "remote-models-wrap";

        const renderModelBtns = (qStr = "") => {
          modelsWrap.innerHTML = "";
          const q = qStr.trim().toLowerCase();
          const filtered = q ? allModels.filter((m) => (m.name || "").toLowerCase().includes(q) || (m.label || "").toLowerCase().includes(q)) : allModels;
          if (!filtered.length) {
            modelsWrap.innerHTML = `<div class="muted small" style="padding:6px;">No matching models. Enter a custom model ID below.</div>`;
            return;
          }
          for (const m of filtered.slice(0, 60)) {
            const active = currentBackend === prov.id && currentModel === m.name;
            const mb = document.createElement("button");
            mb.type = "button";
            mb.className = `up-menu-item ${active ? "active" : ""}`;
            mb.title = m.name;
            const niceLabel = m.label || formatModelDisplayName(prov.id, m.name);
            const tier = m.tier || "";
            const tierCls = /^free$/i.test(tier) ? "free" : (/flagship|reason/i.test(tier) ? "flagship" : (/fast/i.test(tier) ? "fast" : ""));
            mb.innerHTML = `
              <div class="up-menu-text">
                <span class="up-menu-title" style="display:flex;align-items:center;">
                  <span>${escapeHtml(niceLabel)}</span>
                  ${tier ? `<span class="model-tier-pill ${tierCls}">${escapeHtml(tier)}</span>` : ""}
                </span>
              </div>
              <span class="up-check">✓</span>
            `;
            mb.onclick = () => switchPersonaModel(prov.id, m.name);
            modelsWrap.appendChild(mb);
          }
        };

        if (allModels.length > 7) {
          const searchInp = document.createElement("input");
          searchInp.type = "search";
          searchInp.autocomplete = "off";
          searchInp.placeholder = `Filter ${allModels.length} ${prov.name} models…`;
          searchInp.value = state.remoteModelFilter || "";
          searchInp.style.cssText = "font-size:11.2px;padding:5px 8px;";
          searchInp.oninput = () => {
            state.remoteModelFilter = searchInp.value;
            renderModelBtns(searchInp.value);
          };
          body.appendChild(searchInp);
        }

        renderModelBtns(state.remoteModelFilter || "");
        body.appendChild(modelsWrap);

        // Quick custom model ID row (for newly released models!)
        const customRow = document.createElement("div");
        customRow.className = "remote-key-row";
        const customInp = document.createElement("input");
        customInp.type = "text";
        customInp.autocomplete = "off";
        customInp.placeholder = "Custom model ID…";
        const useBtn = document.createElement("button");
        useBtn.type = "button";
        useBtn.className = "remote-mini-btn";
        useBtn.textContent = "Use";
        const applyCustom = () => {
          const slug = customInp.value.trim();
          if (slug) switchPersonaModel(prov.id, slug);
        };
        useBtn.onclick = applyCustom;
        customInp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); applyCustom(); } };
        customRow.appendChild(customInp);
        customRow.appendChild(useBtn);
        body.appendChild(customRow);
      }

      card.appendChild(body);
    }

    list.appendChild(card);
  }
}

function syncEffortAndPermUI() {
  const effCfg = getActiveChatModelConfig();
  const activeBackend = effCfg.backend || "ollama";
  // Always load THIS active chat's own effort, permission mode & harness mode (never leak across chats!)
  state.effort = effCfg.effort || "medium";
  state.permissionMode = effCfg.permissionMode || "auto";
  state.harnessMode = effCfg.harnessMode || "auto";

  const levels = getEffortLevelsForBackend(activeBackend, effCfg.model);
  const waitingForRemoteMeta = isRemoteBackend(activeBackend) && !(state.remoteProviders || []).length;
  // Clamp current chat's effort if the selected model supports a different set of reasoning levels
  // (but never overwrite a saved remote/CLI effort while `/api/providers` is still loading on boot!)
  let activeLevel = levels.find((l) => l.id === state.effort);
  if (!activeLevel && !waitingForRemoteMeta) {
    const rec = levels.find((l) => l.recommended);
    const highAlt = (state.effort === "extra" || state.effort === "xhigh" || state.effort === "max" || state.effort === "ultra")
      ? (levels.find((l) => l.id === "xhigh") || levels.find((l) => l.id === "high"))
      : null;
    activeLevel = highAlt || rec || levels.find((l) => l.id === "medium") || levels[0];
    setActiveChatEffort(activeLevel?.id || "default", { persist: true });
  }

  if ($("picker-effort-label")) {
    const fallbackLabel = state.effort ? state.effort.charAt(0).toUpperCase() + state.effort.slice(1) : "Medium";
    $("picker-effort-label").textContent = activeLevel?.label || fallbackLabel;
  }
  // Keep Local GPU Standby banner visibility synced with whether THIS chat uses Local vs Remote API!
  const banner = $("standby-banner");
  if (banner) banner.classList.toggle("hidden", state.aiPoweredOn || isRemoteBackend(activeBackend));
  const provTag = $("effort-provider-tag");
  if (provTag) {
    const prov = (state.remoteProviders || []).find((p) => p.id === activeBackend);
    provTag.textContent = isRemoteBackend(activeBackend) ? (prov?.name || activeBackend) : "Local GPU";
  }
  const descEl = $("effort-desc-line");
  if (descEl) {
    descEl.textContent = activeLevel?.desc || "";
  }
  const wrap = $("effort-pills-wrap");
  if (wrap) {
    wrap.innerHTML = "";
    for (const lvl of levels) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `effort-dyn-btn ${lvl.id === state.effort ? "active" : ""}`;
      btn.dataset.effort = lvl.id;
      btn.title = lvl.desc || lvl.label;
      btn.innerHTML =
        `<span>${escapeHtml(lvl.label)}</span>` +
        (lvl.recommended ? `<span class="effort-rec-dot" title="Recommended"></span>` : "") +
        (lvl.warn ? `<span class="effort-warn-tag">⚠ ${escapeHtml(lvl.warn)}</span>` : "");
      btn.onclick = (e) => {
        e.stopPropagation();
        setActiveChatEffort(lvl.id, { persist: true });
        syncEffortAndPermUI();
      };
      wrap.appendChild(btn);
    }
  }

  const permKey = `perm_${state.permissionMode}`;
  if ($("picker-perm-label")) $("picker-perm-label").textContent = window.t(permKey);
  const dot = $("picker-perm-dot");
  if (dot) dot.className = `perm-dot ${state.permissionMode}`;
  document.querySelectorAll(".perm-opt").forEach((b) => {
    b.classList.toggle("active", b.dataset.perm === state.permissionMode);
  });
  document.querySelectorAll(".harness-pill").forEach((b) => {
    const isAct = b.dataset.harness === state.harnessMode;
    b.classList.toggle("active", isAct);
    if (b.dataset.harness === "auto") {
      const resolved = isRemoteBackend(activeBackend) ? "Freehand" : "Guided";
      b.textContent = `Auto (${resolved})`;
    }
  });
}

/* ── Voice Profiles ──────────────────────────────────────────── */

async function loadVoiceProfiles() {
  try {
    const data = await api("/api/voice/profiles");
    state.voiceProfiles = data;
    populateVoiceSelects();
    renderVoiceProfilesCard();
  } catch (_) {}
}

function populateVoiceSelects() {
  const data = state.voiceProfiles || { local: [], piper: [] };
  const buildOptions = (sel) => {
    if (!sel) return;
    const prev = sel.value;
    sel.innerHTML = "";
    if ((data.local || []).length) {
      const grp = document.createElement("optgroup");
      grp.label = "🎤 Local Voices (/sounds)";
      for (const v of data.local) {
        const opt = document.createElement("option");
        opt.value = v.id;
        opt.textContent = `🎤 ${v.label}`;
        grp.appendChild(opt);
      }
      sel.appendChild(grp);
    }
    if ((data.piper || []).length) {
      const grp = document.createElement("optgroup");
      grp.label = "⚡ Piper Voices (0 VRAM)";
      for (const v of data.piper) {
        const opt = document.createElement("option");
        opt.value = v.id;
        opt.textContent = `⚡ ${v.label}`;
        grp.appendChild(opt);
      }
      sel.appendChild(grp);
    }
    const fishGrp = document.createElement("optgroup");
    fishGrp.label = "🐟 Fish Native";
    for (const [val, lbl] of [
      ["native", "🐟 Fish Native (Default)"],
      ["seed:101", "🐟 Fish Native (Seed 101)"],
      ["seed:777", "🐟 Fish Native (Seed 777)"],
    ]) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = lbl;
      fishGrp.appendChild(opt);
    }
    sel.appendChild(fishGrp);
    if (prev && [...sel.options].some((o) => o.value === prev)) sel.value = prev;
  };
  buildOptions($("global-voice-profile"));
  buildOptions($("ed-tts-voice"));
}

function _voiceProfileLabel(v) {
  const pretty = v.pretty || v.id || "";
  if (v.kind === "file") {
    return `${pretty} (${window.t("voice_single_clip")})`;
  }
  if (v.kind === "folder") {
    const langs = Array.isArray(v.languages) && v.languages.length ? v.languages.join(", ") : "multi";
    const count = v.file_count || (Array.isArray(v.languages) ? v.languages.length : 1);
    return `${pretty} (${window.t("voice_multi_lang").replace("{n}", count).replace("{langs}", langs)})`;
  }
  return v.label || pretty;
}

function renderVoiceProfilesCard() {
  const box = $("voice-profiles-list");
  if (!box) return;
  const data = state.voiceProfiles || { sounds_dir: "", local: [] };
  if ($("sounds-dir-label") && data.sounds_dir) $("sounds-dir-label").textContent = data.sounds_dir;
  box.innerHTML = "";
  if (!(data.local || []).length) {
    box.innerHTML = `<div class="muted small">${escapeHtml(window.t("voices_empty"))}</div>`;
    return;
  }
  for (const v of data.local) {
    const row = document.createElement("div");
    row.className = "bench-row";
    const enc = encodeURIComponent(v.preview_file).replace(/%2F/g, "/");
    row.innerHTML = `
      <div>
        <strong>🎤 ${escapeHtml(v.id)}</strong>
        <span class="muted small">— ${escapeHtml(_voiceProfileLabel(v))}</span>
        ${v.has_transcript ? `<span class="chan-tag">S1-mini + Chatterbox</span>` : `<span class="chan-tag">Chatterbox</span>`}
      </div>
      <audio controls preload="none" src="/api/voice/profiles/file/${enc}"></audio>
    `;
    box.appendChild(row);
  }
}

/* ── WebSocket Live Sync ─────────────────────────────────────── */

function connectWebSocket() {
  if (state.ws) try { state.ws.close(); } catch (_) {}
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  state.ws = ws;
  ws.onopen = async () => {
    connectBrowserBinaryWS();
    notifyActiveFocus();
    const reconnected = state.wsHasConnectedOnce;
    state.wsHasConnectedOnce = true;
    if (reconnected && state.versionInfo?.boot_id) {
      // The assistant restarted while this window stayed open (update, restart): load the new interface
      try {
        const v = await api("/api/system/version");
        if (v.boot_id && v.boot_id !== state.versionInfo.boot_id) {
          location.reload();
          return;
        }
      } catch (_) {}
    }
    // Sync both saved DB messages AND any still-running background LLM turn on connect/reconnect!
    if (reconnected && state.activeView === "chat") {
      try {
        const pid = state.activePersonaId;
        const sid = pid === "age" ? getActiveSessionId("age") : null;
        const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
        const msgs = await api(`/api/personas/${pid}/messages${q}`);
        renderChatMessages(msgs);
        loadContextStats();
      } catch (_) {}
    } else if (state.activeView === "chat") {
      syncActiveLiveRun();
    }
  };
  ws.onmessage = (ev) => handleLiveEvent(JSON.parse(ev.data));
  ws.onclose = () => {
    if (state.isChatBusy) {
      // Preserve any live steps already executed instead of letting them vanish on disconnect!
      if (state.streamingMsgEl && state.liveWorkSteps.length > 0) {
        const plain = state.streamingMsgEl.querySelector(".msg-assistant-plain") || state.streamingMsgEl;
        plain.querySelector(".work-accordion")?.remove();
        attachStepsHeader(plain, state.liveWorkSteps.length, "", state.liveWorkThinking || "", [...state.liveWorkSteps], true);
        const bodyEl = plain.querySelector(".msg-body");
        if (bodyEl && bodyEl.dataset.working === "1") {
          bodyEl.dataset.working = "0";
          bodyEl.className = "msg-body md";
          bodyEl.innerHTML = renderMarkdown("⏳ **Connection interrupted** — reconnecting to sync the final result…");
        }
        state.streamingMsgEl = null;
      }
      setChatBusy(false, null, { skipQueueDrain: true });
      stopLiveWorkTimer();
    }
    if (state.shutDown) return;
    setTimeout(connectWebSocket, 3000);
  };
}

function handleLiveEvent(evt) {
  const { type, data } = evt;
  if (type === "component_progress") {
    const el = document.querySelector(`[data-component-progress="${CSS.escape(data?.id || "")}"]`);
    if (el) el.textContent = data?.step || "";
    if (data?.done) {
      uiToast(data.step || "", data.error ? "error" : "success", 4000);
      if (state.activeSettingsTab === "addons") loadAddons();
    }
    return;
  }
  if (type === "model_pull_progress") {
    const el = document.querySelector(`[data-pull-progress="${CSS.escape(data?.name || "")}"]`);
    if (el) el.textContent = data?.pct >= 0 ? `${data.status || ""} ${data.pct}%` : (data?.status || "");
    if (data?.done) {
      if (data.error) uiToast(`${data.name}: ${data.status}`, "error", 6000);
      if (state.activeSettingsTab === "addons") loadAddons();
      loadPersonas().catch(() => {});
    }
    return;
  }
  if (type === "update_available") {
    renderUpdateInfo(data, state.versionInfo?.install_kind || data?.install_kind);
    return;
  }
  if (type === "update_progress") {
    if ($("about-update-status")) $("about-update-status").textContent = data?.step || "";
    if (data?.restarting) {
      state.expectRestart = true;
      uiToast(window.t("about_updating"), "info", 8000);
    }
    return;
  }
  if (type === "system_shutdown") {
    if (data?.phase === "exiting") showShutdownDone(data);
    return;
  }
  if (type === "chat_run_started") {
    if (data?.persona_id === "age" && data.session_id) {
      state.runningSessions[data.session_id] = {
        req_id: data.req_id || "",
        session_id: data.session_id,
        model: data.model || "",
        backend: data.backend || "ollama",
        phase: data.phase || "working",
        tool: "",
        isCoding: false,
        started_at_ms: Number(data.started_at_ms) || Date.now(),
      };
      delete state.waitingSessions[data.session_id];
      renderProjectsTree();
      updateWindowTitleBadges();
      if (data.incoming) {
        const am = data.incoming.meta?.agent_message || {};
        const viewing = state.activePersonaId === "age" && getActiveSessionId("age") === data.session_id && state.activeView === "chat";
        if (viewing) {
          appendChatMessage({ sender_role: "user", content: data.incoming.content || "", meta: data.incoming.meta || {}, created_at: new Date().toISOString() });
          setChatBusy(true, data.req_id || null);
          ensureStreamingBubble();
          startLiveWorkTimer(Number(data.started_at_ms) || Date.now());
          const box = $("chat-messages");
          if (box) box.scrollTop = box.scrollHeight;
        } else if (am.from_title) {
          const toTitle = (state.sessionsByPersona?.age || []).find((x) => x.id === data.session_id)?.title || "Chat";
          uiToast(`🤖 “${am.from_title}” → “${toTitle}”`, "info", 3500);
        }
      }
    }
    return;
  }
  if (type === "stream_delta") {
    const activeSid = state.activePersonaId === "age" ? getActiveSessionId("age") : null;
    const sameSession = !data.session_id || data.persona_id !== "age" || data.session_id === activeSid;
    if (data.persona_id === state.activePersonaId && sameSession) {
      const turn = ensureStreamingBubble();
      const bodyEl = turn.querySelector(".msg-body");
      if (bodyEl) {
        if (bodyEl.dataset.working === "1") {
          bodyEl.dataset.working = "0";
          bodyEl.dataset.rawText = "";
        }
        bodyEl.dataset.rawText = (bodyEl.dataset.rawText || "") + data.delta;
        bodyEl.className = "msg-body md";
        if (!bodyEl._mdFlushTimer) {
          bodyEl._mdFlushTimer = setTimeout(() => {
            bodyEl._mdFlushTimer = null;
            if (!bodyEl.isConnected) return;
            const box = $("chat-messages");
            const nearBottom = _isNearChatBottom(box);
            bodyEl.innerHTML = renderMarkdown(bodyEl.dataset.rawText || "");
            if (nearBottom) scrollChatBottom(true);
          }, 64);
        }
      }
    }
  } else if (type === "stream_done") {
    const activeSid = state.activePersonaId === "age" ? getActiveSessionId("age") : null;
    const sameSession = !data.session_id || data.persona_id !== "age" || data.session_id === activeSid;
    const doneSid = data.persona_id === "age" ? (data.session_id || "") : "";
    if (doneSid) {
      delete state.runningSessions[doneSid];
      delete state.waitingSessions[doneSid];
    }
    const viewingThisChatLive = (data.persona_id === state.activePersonaId && sameSession && state.activeView === "chat" && !document.hidden);
    if (doneSid && !viewingThisChatLive && !data.cancelled && !data.cleared) {
      setSessionUnreadLocal(doneSid, true, { isError: Boolean(data.error || data.kind === "error") });
      if (!data.unread) {
        api(`/api/personas/age/sessions/${encodeURIComponent(doneSid)}`, { method: "PATCH", body: { unread: true } }).catch(() => {});
      }
      const finSess = (state.sessionsByPersona?.age || []).find((x) => x.id === doneSid);
      const finTitle = finSess?.title || "Chat";
      uiToast(
        (data.error || data.kind === "error") ? `❌ "${finTitle}" finished with an error` : `✅ "${finTitle}" finished`,
        (data.error || data.kind === "error") ? "error" : "success",
        3400
      );
    }
    if (data.persona_id === state.activePersonaId && sameSession) {
      const wasLiveOpen = Boolean(state.liveWorkExpanded);
      const savedThinking = (data.thinking || state.liveWorkThinking || "").trim();
      const savedLiveSteps = (Array.isArray(data.steps) && data.steps.length) ? data.steps : [...(state.liveWorkSteps || [])];
      if (data.user_message_id && state.lastUserTurnEl && !state.lastUserTurnEl.dataset.messageId) {
        state.lastUserTurnEl.dataset.messageId = data.user_message_id;
      }
      if (data.cleared) {
        const box = $("chat-messages");
        if (box) box.innerHTML = "";
        state.streamingMsgEl = null;
      }
      const turn = ensureStreamingBubble();
      if (data.message_id) turn.dataset.messageId = data.message_id;
      const plain = turn.querySelector(".msg-assistant-plain") || turn;
      const liveAcc = plain.querySelector(".work-accordion");
      if (liveAcc) liveAcc.remove();
      const elapsedS = Number(data.elapsed_s) || (state.liveWorkStartedAt ? Math.round((Date.now() - state.liveWorkStartedAt) / 1000) : 0);
      if ((data.tool_count || 0) > 0 || data.tools_summary || savedThinking || savedLiveSteps.length > 0 || elapsedS >= 2) {
        attachStepsHeader(
          plain,
          data.tool_count || savedLiveSteps.length,
          data.tools_summary || "",
          savedThinking,
          savedLiveSteps,
          wasLiveOpen,
          elapsedS
        );
      }
      // Refresh sidebar last-active timestamp immediately to "now"
      if (activeSid && state.sessionsByPersona?.age) {
        const curS = state.sessionsByPersona.age.find((x) => x.id === activeSid);
        if (curS) {
          curS.updated_at = data.created_at || new Date().toISOString();
          renderProjectsTree();
        }
      }
      const bodyEl = plain.querySelector(".msg-body");
      if (bodyEl) {
        if (bodyEl._mdFlushTimer) {
          clearTimeout(bodyEl._mdFlushTimer);
          bodyEl._mdFlushTimer = null;
        }
        bodyEl.dataset.working = "0";
        bodyEl.dataset.rawText = data.text || "";
        bodyEl.className = "msg-body md";
        bodyEl.innerHTML = renderMarkdown(data.text || "");
      }
      if (Array.isArray(data.widgets) && data.widgets.length) {
        attachWidgetsToContainer(plain, data.widgets);
      }
      attachOutputsToContainer(plain, data.outputs);
      if (data.attachment_url && data.kind === "image") {
        const img = document.createElement("img");
        img.className = "chat-img";
        img.src = data.attachment_url;
        img.onclick = () => openLightbox(data.attachment_url);
        plain.appendChild(img);
      }
      attachAssistantFooter(
        plain,
        data.text || "",
        data.created_at || new Date().toISOString(),
        $("voice-reply-toggle")?.checked || false
      );
      state.streamingMsgEl = null;
      state.liveWorkSteps = [];
      state.liveWorkThinking = "";
      state.liveWorkStatusNote = "";
      stopLiveWorkTimer();
      setChatBusy(false);
      scrollChatBottom(false);
      rebuildTurnMinimap();
      rebuildChatMediaRail();
      if (data.context) renderContextMeter(data.context);
      else loadContextStats();
      if (state.activePersonaId === "age") {
        loadPersonaSessions("age");
        loadActiveSessionTasks();
      }
      updateWindowTitleBadges();
    } else if (data.persona_id === "age") {
      // Background chat finished while user was viewing another chat — DO NOT disturb the active chat's live state!
      renderProjectsTree();
      updateWindowTitleBadges();
      loadPersonaSessions("age");
    }
  } else if (type === "agent_progress") {
    handleAgentProgress(data);
  } else if (type === "tool_activity") {
    appendToolLog(data);
  } else if (type === "browser_update") {
    updateBrowserUI(data);
  } else if (type === "browser_frame") {
    handleBrowserLiveFrame(data);
  } else if (type === "task_list_update") {
    const activeSid = state.activePersonaId === "age" ? getActiveSessionId("age") : null;
    if (data.persona_id === state.activePersonaId && (!data.session_id || data.session_id === activeSid)) {
      renderTaskTrackerBar(data.tasks || []);
    }
  } else if (type === "context_auto_compacted") {
    if (data.context) renderContextMeter(data.context);
    uiToast(`🧹 Auto-compacted older context (-${data.saved_tokens || 0} tokens)`, "info", 3200);
  } else if (type === "inbox_message") {
    if (state.selectedContactId === data.contact_id) appendInboxMessage(data.message);
    loadContacts();
  } else if (type === "contact_updated") {
    if (data && data.deleted && state.selectedContactId === data.id) {
      state.selectedContactId = null;
      $("contact-detail").innerHTML = `<div class="empty-state">${escapeHtml(window.t("inbox_select_contact"))}</div>`;
    }
    loadContacts();
  } else if (type === "channels_updated") {
    refreshInboxChannels();
  } else if (type === "contact_groups_updated") {
    loadContactGroups();
  } else if (type === "signal_contacts_imported") {
    loadContacts();
    if (data.added) uiToast(window.t("sig_imported_later").replace("{added}", data.added), "info", 5000);
  } else if (type === "draft_created" || type === "draft_resolved") {
    loadDrafts();
  } else if (type === "approval_required") {
    showApprovalModal(data);
  } else if (type === "secret_required") {
    showSecretPromptModal(data);
  } else if (type === "secret_resolved") {
    if (state.pendingSecretReq && state.pendingSecretReq.id === data.id) {
      $("secret-prompt-modal")?.classList.add("hidden");
      state.pendingSecretReq = null;
    }
  } else if (type === "user_question_required") {
    const activeSid = state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "";
    const sameChat = !data.persona_id || (data.persona_id === state.activePersonaId && (data.persona_id !== "age" || !data.session_id || data.session_id === activeSid));
    if (data.persona_id === "age" && data.session_id) {
      state.waitingSessions[data.session_id] = "question";
      renderProjectsTree();
      updateWindowTitleBadges();
    }
    if (sameChat) {
      state.pendingQuestions = state.pendingQuestions.filter((q) => q.id !== data.id);
      state.pendingQuestions.push(data);
      renderInteractionStack();
      scrollChatBottom(false);
    }
  } else if (type === "user_question_resolved") {
    state.pendingQuestions = state.pendingQuestions.filter((q) => q.id !== data.id);
    if (data.session_id) {
      delete state.waitingSessions[data.session_id];
      renderProjectsTree();
      updateWindowTitleBadges();
    }
    renderInteractionStack();
  } else if (type === "watcher_started") {
    const activeSid = state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "";
    const sameChat = !data.persona_id || (data.persona_id === state.activePersonaId && (data.persona_id !== "age" || !data.session_id || data.session_id === activeSid));
    if (data.persona_id === "age" && data.session_id) {
      state.waitingSessions[data.session_id] = "watcher";
      renderProjectsTree();
      updateWindowTitleBadges();
    }
    if (sameChat) {
      state.pendingWatchers = state.pendingWatchers.filter((w) => w.id !== data.id);
      state.pendingWatchers.push(data);
      renderInteractionStack();
      scrollChatBottom(false);
    }
  } else if (type === "watcher_resolved") {
    state.pendingWatchers = state.pendingWatchers.filter((w) => w.id !== data.id);
    if (data.session_id) {
      delete state.waitingSessions[data.session_id];
      renderProjectsTree();
      updateWindowTitleBadges();
    }
    renderInteractionStack();
  } else if (type === "proactive_nudge") {
    const activeSid = state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "";
    const sameChat = !data.persona_id || (data.persona_id === state.activePersonaId && (data.persona_id !== "age" || !data.session_id || data.session_id === activeSid));
    if (sameChat) {
      state.activeProactiveNudge = data;
      renderProactiveNudge();
    }
  } else if (type === "proactive_config") {
    state.proactiveConfig = data || state.proactiveConfig;
    applyProactiveConfigUI();
  } else if (type === "vram_status") {
    updateGpuDisplay(data);
  } else if (type === "system_power") {
    updatePowerUI(Boolean(data.powered_on));
    if (data.gpu_after) updateGpuDisplay(data.gpu_after);
  } else if (type === "persona_updated") {
    loadPersonas();
  } else if (type === "schedule_updated") {
    refreshScheduledTasksCache();
    if (state.activeSettingsTab === "schedules" && $("stab-schedules")?.classList.contains("active")) loadSchedules();
  } else if (type === "contact_receipt") {
    applyContactReceiptEvent(data);
  } else if (type === "contact_typing") {
    applyContactTypingEvent(data);
  } else if (type === "agent_chats_updated") {
    loadAgentChats();
  } else if (type === "session_updated") {
    if (data.persona_id === "age") loadPersonaSessions("age");
    else if (data.persona_id && data.session) loadPersonaSessions(data.persona_id).catch(() => {});
  } else if (type === "error" && data.code === "PIN_REQUIRED") {
    openPinModal(data.persona_id);
  }
}

/* ── 4 Isolated Personas ─────────────────────────────────────── */

async function loadPersonas() {
  state.personas = await api("/api/personas");
  renderPersonaPickerMenu();
  refreshActivePersonaHeader();
  if (state.activeView === "settings" && state.activeSettingsTab === "personas") {
    renderEditorTabs();
  }
}

function refreshActivePersonaHeader() {
  const p = state.personas.find((x) => x.id === state.activePersonaId);
  if (!p) return;
  document.documentElement.style.setProperty("--accent", p.accent_color || "#38bdf8");
  const name = localizedPersonaName(p);
  if ($("active-persona-emoji")) $("active-persona-emoji").textContent = p.emoji;
  if ($("active-persona-name")) $("active-persona-name").textContent = name;
  if ($("active-persona-cmd")) $("active-persona-cmd").textContent = p.command;
  if ($("picker-persona-emoji")) $("picker-persona-emoji").textContent = p.emoji;
  if ($("picker-persona-label")) $("picker-persona-label").textContent = name;
  const eff = getActiveChatModelConfig();
  if ($("picker-model-label")) {
    const niceName = formatModelDisplayName(eff.backend, eff.model);
    $("picker-model-label").textContent = isCliBackend(eff.backend) ? `💻 ${niceName}` : (isRemoteBackend(eff.backend) ? `☁️ ${niceName}` : niceName);
    $("picker-model-label").title = eff.model || "";
  }
  syncEffortAndPermUI();

  const ttsSel = $("global-tts-engine");
  if (ttsSel) {
    const targetEng = (p.tts_engine && p.tts_engine !== "auto")
      ? normalizeTtsEngine(p.tts_engine)
      : normalizeTtsEngine(localStorage.getItem("my_assistant_tts_engine") || ttsSel.value);
    if ([...ttsSel.options].some((o) => o.value === targetEng)) ttsSel.value = targetEng;
  }
  const voiceSel = $("global-voice-profile");
  if (voiceSel) {
    const targetVoice = p.tts_voice || localStorage.getItem("my_assistant_tts_voice") || "woman";
    if ([...voiceSel.options].some((o) => o.value === targetVoice)) voiceSel.value = targetVoice;
  }
  renderPersonaPickerMenu();
  renderQuickModelList();
  renderProjectHeaderCrumb();
}

const TTS_LABELS = {
  chatterbox: "🎙️ Chatterbox",
  qwen3_tts: "✨ Qwen3-TTS TR",
  piper: "⚡ Piper (0 VRAM)",
  fish_s1: "🐟 OpenAudio S1-mini",
  fish_15: "🐠 Fish Speech 1.5",
};

function normalizeTtsEngine(val) {
  if (val === "fish_speech") return "fish_s1";
  if (val === "edge_tts" || !val) return "chatterbox";
  return val;
}

async function selectPersona(pid) {
  const p = state.personas.find((x) => x.id === pid);
  if (!p) return;
  if (pid !== "age" && state.sideChat) closeSideChat();
  try {
    state.activePersonaId = pid;
    localStorage.setItem("my_assistant_active_persona", pid);
    if (pid === "age") await loadPersonaSessions(pid);
    const sid = pid === "age" ? getActiveSessionId(pid) : null;
    const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
    const msgs = await api(`/api/personas/${pid}/messages${q}`);
    switchView("chat");
    refreshActivePersonaHeader();
    renderProjectsTree();
    $("facts-drawer").classList.add("hidden");
    renderChatMessages(msgs);
    loadContextStats();
    if (state.logsPanelOpen) loadRecentLogs();
  } catch (e) {
    if (e.detail === "PIN_REQUIRED") openPinModal(pid);
  }
}

/* ── Chat Rendering (Box ONLY for User, Borderless Assistant) ── */

function openLightbox(url) {
  $("lightbox-img").src = url;
  $("lightbox-modal").classList.remove("hidden");
}

function pushChatPromptHistory(text) {
  const clean = String(text || "").trim();
  if (!clean) return;
  if (state.chatPromptHistory[0] !== clean) {
    state.chatPromptHistory.unshift(clean);
    if (state.chatPromptHistory.length > 80) state.chatPromptHistory.pop();
    try { localStorage.setItem("my_assistant_prompt_history", JSON.stringify(state.chatPromptHistory)); } catch (_) {}
  }
  state.chatPromptHistIdx = -1;
  state.chatPromptDraft = "";
}

function classifyMediaType(filename) {
  const low = String(filename || "").toLowerCase();
  if (/\.(png|jpe?g|webp|gif|bmp|svg|ico|tiff?)$/.test(low)) return "img";
  if (/\.(mp4|webm|mov|mkv|avi|m4v|flv|wmv)$/.test(low)) return "video";
  if (/\.(zip|tar|gz|tgz|7z|rar|bz2|xz|zst)$/.test(low)) return "zip";
  if (/\.(txt|md|markdown|json|ya?ml|csv|tsv|log|xml|ini|toml|pdf|docx?|rtf|py|jsx?|tsx?|rs|go|c|cpp|h|html?|css|sh|sql)$/.test(low)) return "txt";
  return "other";
}

function _mediaExtBadge(filename) {
  const low = String(filename || "").toLowerCase();
  if (low.endsWith(".tar.gz")) return "TAR.GZ";
  const parts = String(filename || "").split(".");
  return parts.length > 1 ? parts.pop().slice(0, 6).toUpperCase() : "FILE";
}

async function reattachMediaToComposer(rawItems) {
  const list = (rawItems || []).filter(Boolean);
  if (!list.length) return;
  let added = 0;
  for (const item of list) {
    try {
      const res = await api("/api/media/reattach", {
        method: "POST",
        body: { url: item.url || "", path: item.fullPath || item.path || "", filename: item.name || item.filename || "" },
      });
      if (!state.pendingAttachments.some((x) => x.path === res.path)) {
        state.pendingAttachments.push(res);
        added += 1;
      }
    } catch (e) {
      uiToast(`Could not attach ${item.name || "file"}: ${e.message}`, "error", 2800);
    }
  }
  if (added > 0) {
    renderAttachPreview();
    $("chat-input")?.focus();
    uiToast(`Attached ${added} media item${added > 1 ? "s" : ""} to chat`, "success", 2000);
  }
}

function applyMediaViewAndZoom() {
  const grid = $("chat-media-list");
  const isList = state.mediaViewMode === "list";
  const px = Math.max(88, Math.min(220, Number(state.mediaZoomPx) || 132));
  $("media-view-grid")?.classList.toggle("active", !isList);
  $("media-view-list")?.classList.toggle("active", isList);
  $("media-zoom-wrap")?.classList.toggle("hidden", isList);
  if ($("media-zoom-slider")) $("media-zoom-slider").value = String(px);
  if (grid) {
    grid.classList.toggle("list-mode", isList);
    grid.style.setProperty("--media-card-min", `${px}px`);
    grid.style.setProperty("--media-thumb-h", `${Math.round(px * 0.68)}px`);
  }
}

async function shareMediaItem(item) {
  if (!item) return;
  const proj = state.projects.find((p) => p.id === state.activeProjectId);
  try {
    const res = await api("/api/media/share", {
      method: "POST",
      body: {
        url: item.url || "",
        path: item.fullPath || "",
        filename: item.name || "",
        source_project: proj?.name || "",
      },
    });
    const ref = res.share_ref || res.url || "";
    if (ref) {
      await copyText(ref);
      uiToast(`🔗 Copied share link: ${ref}\nPaste it into ANY project chat!`, "success", 3400);
    }
  } catch (e) {
    uiToast(`Share failed: ${e.message}`, "error", 3000);
  }
}

function updateMediaSelectionBar() {
  const bar = $("media-select-bar");
  const lbl = $("media-selected-label");
  if (!bar) return;
  const n = state.selectedMediaIds.size;
  bar.classList.toggle("hidden", n === 0);
  if (lbl) lbl.textContent = `${n} selected`;
}

function renderMediaVaultGrid() {
  const list = $("chat-media-list");
  if (!list) return;
  applyMediaViewAndZoom();
  const all = state.mediaItems || [];
  const inCount = all.filter((x) => x.source === "input").length;
  const outCount = all.filter((x) => x.source === "output").length;

  const badge = $("media-count-badge");
  if (badge) {
    badge.textContent = String(all.length);
    badge.classList.toggle("hidden", all.length === 0);
  }
  if ($("media-cnt-all")) $("media-cnt-all").textContent = String(all.length);
  if ($("media-cnt-in")) $("media-cnt-in").textContent = String(inCount);
  if ($("media-cnt-out")) $("media-cnt-out").textContent = String(outCount);

  document.querySelectorAll(".media-src-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mediaSrc === state.mediaSourceFilter);
  });

  const srcFiltered = state.mediaSourceFilter === "all"
    ? all
    : all.filter((x) => x.source === state.mediaSourceFilter);

  const typeCounts = { all: srcFiltered.length, img: 0, video: 0, zip: 0, txt: 0, other: 0 };
  for (const it of srcFiltered) typeCounts[it.type] = (typeCounts[it.type] || 0) + 1;
  const typeNames = { all: "All", img: "Img", video: "Video", zip: "Zip", txt: "Txt", other: "Other" };
  document.querySelectorAll(".media-type-chip").forEach((b) => {
    const t = b.dataset.mediaType;
    b.classList.toggle("active", t === state.mediaTypeFilter);
    const c = typeCounts[t] || 0;
    b.textContent = t === "all" ? `${typeNames[t]} (${c})` : (c > 0 ? `${typeNames[t]} ${c}` : typeNames[t]);
  });

  const visible = state.mediaTypeFilter === "all"
    ? srcFiltered
    : srcFiltered.filter((x) => x.type === state.mediaTypeFilter);

  list.innerHTML = "";
  if (!visible.length) {
    list.innerHTML = `<div class="media-empty-box">No ${state.mediaSourceFilter === "all" ? "" : state.mediaSourceFilter + " "}${state.mediaTypeFilter === "all" ? "media" : state.mediaTypeFilter.toUpperCase()} items in this chat yet.</div>`;
    updateMediaSelectionBar();
    return;
  }

  for (const item of visible) {
    const isSel = state.selectedMediaIds.has(item.id);
    const card = document.createElement("div");
    card.className = `media-card ${isSel ? "selected" : ""}`;
    card.draggable = true;
    card.dataset.mediaId = item.id;
    card.title = `${item.fullPath || item.name}\nDrag to chat to re-attach · Click 🔗 for cross-project share link`;
    if (item.type === "img") {
      card.dataset.imgUrl = item.url;
      card.dataset.imgCaption = item.fullPath ? _npShortPath(item.fullPath) : item.name;
    }

    const typeIcon = item.type === "img" ? "🖼️" : (item.type === "video" ? "🎬" : (item.type === "zip" ? "🗜️" : (item.type === "txt" ? "📄" : "📦")));
    const previewHtml = item.type === "img"
      ? `<img class="media-card-thumb" src="${escapeHtml(item.url)}" alt="${escapeHtml(item.name)}" loading="lazy" draggable="false" />`
      : `<div class="media-card-icon-box ${item.type}"><span style="font-size:1.3rem;">${typeIcon}</span><span>${escapeHtml(item.ext)}</span></div>`;

    card.innerHTML = `
      <div class="media-card-preview">
        ${previewHtml}
        <button type="button" class="media-card-check" title="Select for multi-drag / attach">${isSel ? "✓" : ""}</button>
        <span class="media-card-src ${item.source}">${item.source === "input" ? "IN" : "OUT"}</span>
        <div class="media-card-actions">
          <button type="button" class="media-card-act mc-share" title="Copy cross-project share link">🔗</button>
          <button type="button" class="media-card-act mc-add" title="Add to chat">+</button>
          <button type="button" class="media-card-act mc-jump" title="Jump to message">↗</button>
        </div>
      </div>
      <div class="media-card-list-left">
        <button type="button" class="media-card-check" style="position:static;opacity:1;" title="Select">${isSel ? "✓" : ""}</button>
        <span class="media-card-src ${item.source}" style="position:static;">${item.source === "input" ? "IN" : "OUT"}</span>
        <span style="font-size:12px;">${typeIcon}</span>
      </div>
      <div class="media-card-meta">
        <div class="media-card-name">${escapeHtml(item.name)}</div>
        <div class="media-card-sub">${escapeHtml(item.ext)} · ${item.source === "input" ? "User" : "Agent"}</div>
      </div>
      <div class="media-card-list-actions">
        <button type="button" class="media-card-act mc-share" title="Copy cross-project share link">🔗</button>
        <button type="button" class="media-card-act mc-add" title="Add to chat">+</button>
        <button type="button" class="media-card-act mc-jump" title="Jump to message">↗</button>
      </div>
    `;

    card.querySelectorAll(".media-card-check").forEach((el) => {
      el.onclick = (e) => {
        e.stopPropagation();
        if (state.selectedMediaIds.has(item.id)) state.selectedMediaIds.delete(item.id);
        else state.selectedMediaIds.add(item.id);
        renderMediaVaultGrid();
      };
    });
    card.querySelectorAll(".mc-share").forEach((el) => {
      el.onclick = (e) => {
        e.stopPropagation();
        shareMediaItem(item);
      };
    });
    card.querySelectorAll(".mc-add").forEach((el) => {
      el.onclick = (e) => {
        e.stopPropagation();
        reattachMediaToComposer([item]);
      };
    });
    card.querySelectorAll(".mc-jump").forEach((el) => {
      el.onclick = (e) => {
        e.stopPropagation();
        item.turnEl?.scrollIntoView({ behavior: "smooth", block: "center" });
        item.turnEl?.classList.add("flash-highlight");
        setTimeout(() => item.turnEl?.classList.remove("flash-highlight"), 1100);
      };
    });
    card.onclick = (e) => {
      if (e.target.closest(".media-card-check") || e.target.closest(".media-card-act")) return;
      if (e.ctrlKey || e.metaKey || e.shiftKey) {
        if (state.selectedMediaIds.has(item.id)) state.selectedMediaIds.delete(item.id);
        else state.selectedMediaIds.add(item.id);
        renderMediaVaultGrid();
        return;
      }
      $("img-hover-preview")?.classList.add("hidden");
      if (item.type === "img") openLightbox(item.url);
      else window.open(item.url, "_blank", "noopener");
    };
    card.addEventListener("dragstart", (e) => {
      $("img-hover-preview")?.classList.add("hidden");
      card.classList.add("dragging");
      const draggingItems = (state.selectedMediaIds.has(item.id) && state.selectedMediaIds.size > 1)
        ? all.filter((x) => state.selectedMediaIds.has(x.id))
        : [item];
      const payload = draggingItems.map((x) => ({
        url: x.url,
        path: x.fullPath || "",
        name: x.name,
        type: x.type,
      }));
      e.dataTransfer.effectAllowed = "copy";
      e.dataTransfer.setData("application/x-mya-media", JSON.stringify(payload));
      e.dataTransfer.setData("text/plain", draggingItems.map((x) => x.fullPath || x.name).join("\n"));
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      state.dragDepth = 0;
      $("view-chat")?.classList.remove("drop-active");
    });

    list.appendChild(card);
  }
  updateMediaSelectionBar();
}

function rebuildChatMediaRail() {
  const box = $("chat-messages");
  if (!box) return;

  const seen = new Set();
  const items = [];
  const addItem = (source, url, name, fullPath, turnEl) => {
    const key = `${source}:${url}`;
    if (!url || seen.has(key)) return;
    seen.add(key);
    items.push({
      id: key,
      source,
      url,
      name: name || "file",
      fullPath: fullPath || "",
      type: classifyMediaType(name || fullPath || url),
      ext: _mediaExtBadge(name || fullPath || url),
      turnEl,
    });
  };

  box.querySelectorAll(".msg-turn").forEach((turn) => {
    const source = turn.classList.contains("user-turn") ? "input" : "output";

    turn.querySelectorAll("img.chat-img").forEach((img) => {
      const url = img.getAttribute("src") || "";
      let name = "image.png";
      let fullPath = "";
      try {
        const u = new URL(url, location.origin);
        const qp = u.searchParams.get("path");
        if (qp) fullPath = qp;
        name = (qp || u.pathname).split("/").filter(Boolean).pop() || name;
      } catch (_) {}
      addItem(source, url, name, fullPath, turn);
    });

    turn.querySelectorAll("button.img-path-chip").forEach((chip) => {
      const raw = chip.dataset.imgPath || "";
      const resolved = resolveLocalImagePath(raw);
      if (!resolved) return;
      const url = `/api/media/preview?path=${encodeURIComponent(resolved)}`;
      const name = resolved.split("/").filter(Boolean).pop() || raw;
      addItem(source, url, name, resolved, turn);
    });

    turn.querySelectorAll("button.media-share-chip").forEach((chip) => {
      const url = chip.dataset.shareUrl || "";
      const name = chip.dataset.shareName || chip.dataset.shareId || "shared_file";
      if (url) addItem(source, url, name, "", turn);
    });

    turn.querySelectorAll("a.file-badge").forEach((a) => {
      const url = a.getAttribute("href") || "";
      const name = a.dataset.fileName || (a.textContent || "").replace(/^📎\s*/, "").trim() || url.split("/").pop() || "file";
      let fullPath = "";
      try {
        const u = new URL(url, location.origin);
        fullPath = u.searchParams.get("path") || "";
      } catch (_) {}
      addItem(source, url, name, fullPath, turn);
    });

    if (source === "output") {
      turn.querySelectorAll(".msg-body code").forEach((c) => {
        const raw = (c.textContent || "").trim();
        if (!raw || raw.length > 320 || raw.includes("\n") || /^(https?:|data:)/i.test(raw)) return;
        if (!(raw.startsWith("/") || raw.startsWith("~/"))) return;
        if (!/\.(mp4|webm|mov|mkv|avi|zip|tar\.gz|tgz|7z|rar|txt|md|pdf|csv|json|html?|blend|mp3|wav|ogg|glb|fbx|obj)$/i.test(raw)) return;
        const resolved = resolveLocalImagePath(raw);
        const url = `/api/media/file?path=${encodeURIComponent(resolved)}`;
        const name = resolved.split("/").filter(Boolean).pop() || raw;
        addItem("output", url, name, resolved, turn);
      });
    }
  });

  state.mediaItems = items;
  // Prune stale selections not in current chat
  const validIds = new Set(items.map((x) => x.id));
  for (const sid of [...state.selectedMediaIds]) {
    if (!validIds.has(sid)) state.selectedMediaIds.delete(sid);
  }
  renderMediaVaultGrid();
}

function renderChatMessages(msgs) {
  if (activeStreamStopper) activeStreamStopper();
  audioBarResetters.length = 0;
  state.streamingMsgEl = null;
  state.lastUserTurnEl = null;
  const box = $("chat-messages");
  box.innerHTML = "";
  if (!msgs.length) {
    const p = state.personas.find((x) => x.id === state.activePersonaId);
    box.innerHTML = `<div class="empty-state">${p?.emoji || "🤖"} <strong>${escapeHtml(p ? localizedPersonaName(p) : "")}</strong> ${escapeHtml(window.t("chat_ready_title"))}<br/><span class="small muted">${escapeHtml(window.t("chat_ready_sub"))}</span></div>`;
    renderTaskTrackerBar([]);
    loadActiveSessionTasks();
    rebuildTurnMinimap();
    rebuildChatMediaRail();
    updateScrollBottomBtn();
    syncActiveLiveRun();
    return;
  }
  for (const m of msgs) appendChatMessage(m);
  loadActiveSessionTasks();
  if (!state.chatPromptHistory.length) {
    const userPrompts = msgs.filter((m) => m.sender_role === "user" && m.content?.trim()).map((m) => m.content.trim()).reverse();
    if (userPrompts.length) state.chatPromptHistory = userPrompts.slice(0, 80);
  }
  scrollChatBottom(true);
  rebuildTurnMinimap();
  rebuildChatMediaRail();
  syncActiveLiveRun();
}

async function syncActiveLiveRun() {
  const pid = state.activePersonaId || "age";
  const sid = pid === "age" ? (getActiveSessionId("age") || "") : "";
  notifyActiveFocus();
  syncPendingInteractions();
  try {
    const res = await api(`/api/chat/active?persona_id=${encodeURIComponent(pid)}&session_id=${encodeURIComponent(sid)}`);
    // Hydrate ALL active running & waiting chats across the entire sidebar (even after page refresh!)
    const nextRunning = {};
    for (const r of (res?.runs || [])) {
      if (r && r.persona_id === "age" && r.session_id) {
        const lastStep = Array.isArray(r.steps) && r.steps.length ? r.steps[r.steps.length - 1] : null;
        const anyCoding = Array.isArray(r.steps) && r.steps.some((st) => isCodingToolName(st.tool));
        nextRunning[r.session_id] = {
          req_id: r.req_id || "",
          session_id: r.session_id,
          model: r.model || "",
          backend: r.backend || "ollama",
          phase: anyCoding ? "coding" : (r.phase || "working"),
          tool: lastStep?.tool || "",
          isCoding: anyCoding,
          started_at_ms: Number(r.started_at_ms) || Date.now(),
        };
      }
    }
    state.runningSessions = nextRunning;
    const nextWaiting = {};
    const pi = res?.pending_interactions || {};
    for (const q of (pi.questions || [])) {
      if (q?.session_id) nextWaiting[q.session_id] = "question";
    }
    for (const w of (pi.watchers || [])) {
      if (w?.session_id) nextWaiting[w.session_id] = "watcher";
    }
    state.waitingSessions = nextWaiting;
    renderProjectsTree();
    updateWindowTitleBadges();

    const run = res?.active;
    if (!run || !run.req_id) {
      if (state.isChatBusy && !state.streamingMsgEl) {
        setChatBusy(false, null, { skipQueueDrain: true });
        stopLiveWorkTimer();
      }
      return;
    }
    // Re-attach live working card seamlessly after page refresh or switching back to this chat!
    setChatBusy(true, run.req_id);
    const turn = ensureStreamingBubble();
    state.liveWorkStartedAt = Number(run.started_at_ms) || Date.now();
    state.liveWorkPhase = run.phase || "working";
    state.liveWorkTokens = Number(run.tokens) || 0;
    state.liveWorkThinking = String(run.thinking || "");
    state.liveWorkSteps = Array.isArray(run.steps) ? [...run.steps] : [];
    state.liveWorkExpanded = true;
    const acc = turn.querySelector(".work-accordion");
    if (acc) acc.classList.add("open");
    const eff = getActiveChatModelConfig();
    const niceModel = formatModelDisplayName(run.backend || eff.backend, run.model || eff.model) || run.model || eff.model || "model";
    const statusLabel = run.phase === "thinking"
      ? `Thinking (${niceModel} · ${run.effort || state.effort})…`
      : `Working (${niceModel} · ${run.effort || state.effort})…`;
    updateWorkingIndicator(statusLabel);
    if (run.streamed_text) {
      const bodyEl = turn.querySelector(".msg-body");
      if (bodyEl) {
        bodyEl.dataset.working = "0";
        bodyEl.dataset.rawText = run.streamed_text;
        bodyEl.className = "msg-body md";
        bodyEl.innerHTML = renderMarkdown(run.streamed_text);
      }
    }
    renderLiveWorkAccordion();
    startLiveWorkTimer(state.liveWorkStartedAt);
    scrollChatBottom(true);
  } catch (_) {}
}

/* ── Inline ask_user Cards, Reactive OS Watchers & Active-Chat Proactive Pulse ─ */

function notifyActiveFocus() {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
  const pid = state.activePersonaId || "age";
  const sid = pid === "age" ? (getActiveSessionId("age") || "") : "";
  try {
    state.ws.send(JSON.stringify({ action: "active_focus", persona_id: pid, session_id: sid }));
  } catch (_) {}
}

async function syncPendingInteractions() {
  const pid = state.activePersonaId || "age";
  const sid = pid === "age" ? (getActiveSessionId("age") || "") : "";
  try {
    const res = await api(`/api/interaction/pending?persona_id=${encodeURIComponent(pid)}&session_id=${encodeURIComponent(sid)}`);
    state.pendingQuestions = Array.isArray(res?.questions) ? res.questions : [];
    state.pendingWatchers = Array.isArray(res?.watchers) ? res.watchers : [];
    renderInteractionStack();
  } catch (_) {}
}

function renderInteractionStack() {
  const host = $("interaction-stack");
  if (!host) return;
  const qs = state.pendingQuestions || [];
  const ws = state.pendingWatchers || [];
  if (state.watcherTickTimer) {
    clearInterval(state.watcherTickTimer);
    state.watcherTickTimer = null;
  }
  if (!qs.length && !ws.length) {
    host.classList.add("hidden");
    host.innerHTML = "";
    return;
  }
  host.classList.remove("hidden");
  host.innerHTML = "";

  // 1. Live OS Condition Watchers (`wait_for_condition`)
  for (const w of ws) {
    const card = document.createElement("div");
    card.className = "watcher-card";
    const kindNice = String(w.kind || "watch").replace(/_/g, " ");
    const startMs = Number(w.started_at_ms) || Date.now();
    const elapsedS = Math.max(0, Math.floor((Date.now() - startMs) / 1000));
    card.innerHTML = `
      <div class="watcher-head">
        <span class="watcher-pulse-dot"></span>
        <span class="watcher-title">Watching · ${escapeHtml(kindNice)}</span>
        <code class="watcher-target">${escapeHtml(w.target || "")}</code>
        <span class="watcher-elapsed mono" data-start-ms="${startMs}">${elapsedS}s</span>
      </div>
      <div class="watcher-msg">${escapeHtml(w.message || "")}</div>
      <div class="watcher-actions">
        <button class="btn-primary small watcher-cont-btn" type="button">✓ Continue Now</button>
        <button class="btn-ghost small watcher-cancel-btn" type="button">Cancel</button>
      </div>
    `;
    card.querySelector(".watcher-cont-btn").onclick = () => resolveWatcherAction(w.id, "continue");
    card.querySelector(".watcher-cancel-btn").onclick = () => resolveWatcherAction(w.id, "cancel");
    host.appendChild(card);
  }

  // 2. Inline Interactive A / B / C / Other / Skip Questions (`ask_user`)
  for (const q of qs) {
    const card = document.createElement("div");
    card.className = "ask-user-card";
    const optsHtml = (q.options || []).map((o) => `
      <button class="ask-opt-btn" type="button" data-choice="${escapeHtml(o.key + ": " + o.label)}">
        <span class="ask-opt-key">${escapeHtml(o.key)}</span>
        <span class="ask-opt-label">${escapeHtml(o.label)}</span>
      </button>
    `).join("");
    const otherHtml = q.allow_other ? `
      <div class="ask-other-row">
        <input type="text" class="ask-other-input" placeholder="Other — type a custom instruction or path…" autocomplete="off" />
        <button class="btn-primary small ask-other-send" type="button">Send</button>
      </div>
    ` : "";
    const skipHtml = q.allow_skip ? `<button class="btn-ghost small ask-skip-btn" type="button">Skip</button>` : "";
    card.innerHTML = `
      <div class="ask-head">
        <span class="ask-badge">Question</span>
        <span class="ask-title">${escapeHtml(q.question || "")}</span>
        ${skipHtml}
      </div>
      ${q.context ? `<div class="ask-context">${escapeHtml(q.context)}</div>` : ""}
      <div class="ask-options">${optsHtml}</div>
      ${otherHtml}
    `;
    card.querySelectorAll(".ask-opt-btn").forEach((btn) => {
      btn.onclick = () => submitUserQuestionAnswer(q.id, { choice: btn.dataset.choice });
    });
    const otherInp = card.querySelector(".ask-other-input");
    const otherBtn = card.querySelector(".ask-other-send");
    if (otherInp && otherBtn) {
      const sendOther = () => {
        const val = otherInp.value.trim();
        if (!val) { otherInp.focus(); return; }
        submitUserQuestionAnswer(q.id, { custom_text: val });
      };
      otherBtn.onclick = sendOther;
      otherInp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); sendOther(); } };
    }
    const skipBtn = card.querySelector(".ask-skip-btn");
    if (skipBtn) skipBtn.onclick = () => submitUserQuestionAnswer(q.id, { skipped: true });
    host.appendChild(card);
  }

  if (ws.length) {
    state.watcherTickTimer = setInterval(() => {
      host.querySelectorAll(".watcher-elapsed[data-start-ms]").forEach((el) => {
        const s = Math.max(0, Math.floor((Date.now() - Number(el.dataset.startMs || Date.now())) / 1000));
        el.textContent = `${s}s`;
      });
    }, 1000);
  }
}

async function submitUserQuestionAnswer(qid, { choice = "", custom_text = "", skipped = false } = {}) {
  try {
    await api("/api/interaction/answer", {
      method: "POST",
      body: { id: qid, choice, custom_text, skipped },
    });
    state.pendingQuestions = state.pendingQuestions.filter((q) => q.id !== qid);
    renderInteractionStack();
    const note = skipped ? "Skipped question" : (custom_text ? `Sent: ${custom_text.slice(0, 48)}` : `Selected ${choice.slice(0, 48)}`);
    uiToast(`✓ ${note}`, "success", 2000);
  } catch (e) {
    uiToast(`Failed to submit answer: ${e.message}`, "error");
  }
}

async function resolveWatcherAction(wid, action) {
  try {
    await api("/api/interaction/watcher", {
      method: "POST",
      body: { id: wid, action },
    });
    state.pendingWatchers = state.pendingWatchers.filter((w) => w.id !== wid);
    renderInteractionStack();
  } catch (e) {
    uiToast(`Watcher action failed: ${e.message}`, "error");
  }
}

function renderProactiveNudge() {
  const el = $("proactive-nudge-banner");
  if (!el) return;
  const n = state.activeProactiveNudge;
  if (!n) {
    el.classList.add("hidden");
    el.innerHTML = "";
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = `
    <div class="proactive-left">
      <span class="proactive-dot"></span>
      <div class="proactive-text">
        <strong>${escapeHtml(n.title || "Check-in")}</strong>
        <span class="muted small">${escapeHtml(n.message || "")}</span>
      </div>
    </div>
    <div class="proactive-actions">
      <button id="proactive-act-continue" class="btn-primary small" type="button">Continue</button>
      <button id="proactive-act-dismiss" class="btn-ghost small" type="button">Dismiss</button>
    </div>
  `;
  const cont = el.querySelector("#proactive-act-continue");
  const dism = el.querySelector("#proactive-act-dismiss");
  if (cont) {
    cont.onclick = () => {
      const prompt = n.suggested_prompt || "Continue from where we left off.";
      state.activeProactiveNudge = null;
      renderProactiveNudge();
      if ($("chat-input")) {
        $("chat-input").value = prompt;
        sendChatMessage();
      }
    };
  }
  if (dism) {
    dism.onclick = () => {
      state.activeProactiveNudge = null;
      renderProactiveNudge();
    };
  }
}

async function loadProactiveConfig() {
  try {
    const cfg = await api("/api/proactive/config");
    state.proactiveConfig = cfg || { enabled: false, idle_minutes: 8, watch_processes: true };
    applyProactiveConfigUI();
  } catch (_) {}
}

function applyProactiveConfigUI() {
  const cfg = state.proactiveConfig || { enabled: false, idle_minutes: 8, watch_processes: true };
  if ($("proactive-enabled-toggle")) $("proactive-enabled-toggle").checked = Boolean(cfg.enabled);
  if ($("proactive-idle-min")) $("proactive-idle-min").value = String(cfg.idle_minutes || 8);
  if ($("proactive-watch-procs")) $("proactive-watch-procs").checked = cfg.watch_processes !== false;
}

async function saveProactiveConfig() {
  const enabled = Boolean($("proactive-enabled-toggle")?.checked);
  const idle_minutes = Math.max(1, Math.min(120, parseInt($("proactive-idle-min")?.value || "8", 10) || 8));
  const watch_processes = Boolean($("proactive-watch-procs")?.checked);
  try {
    const res = await api("/api/proactive/config", {
      method: "POST",
      body: { enabled, idle_minutes, watch_processes },
    });
    state.proactiveConfig = res;
    if ($("proactive-save-status")) {
      $("proactive-save-status").textContent = enabled
        ? `✅ Active-chat pulse ON (idle ${res.idle_minutes}m · 0 background VRAM reload)`
        : "⏸ Active-chat pulse OFF";
    }
  } catch (e) {
    if ($("proactive-save-status")) $("proactive-save-status").textContent = `❌ ${e.message}`;
  }
}

// Files the agent produced in this turn (renders, images, videos, exports): thumbnails / file chips.
// They also appear in the Media panel under Output (it collects chat images and file chips).
function attachOutputsToContainer(container, outputs) {
  if (!container || !Array.isArray(outputs) || !outputs.length) return;
  container.querySelector(".msg-outputs")?.remove();
  const wrap = document.createElement("div");
  wrap.className = "msg-outputs";
  const head = document.createElement("div");
  head.className = "msg-outputs-head";
  head.textContent = `📦 ${window.t("outputs_title")} (${outputs.length})`;
  wrap.appendChild(head);
  const grid = document.createElement("div");
  grid.className = "msg-attachments-grid";
  const previewable = new Set(["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg"]);
  const icons = { image: "🖼️", video: "🎬", audio: "🎵", model: "🧊", document: "📄", archive: "🗜️" };
  for (const o of outputs) {
    if (!o || !o.path) continue;
    const ext = String(o.name || o.path).split(".").pop().toLowerCase();
    if (o.kind === "image" && previewable.has(ext)) {
      const url = `/api/media/preview?path=${encodeURIComponent(o.path)}`;
      const img = document.createElement("img");
      img.className = "chat-img";
      img.src = url;
      img.loading = "lazy";
      img.title = o.path;
      img.alt = o.name || "";
      img.onclick = () => openLightbox(url);
      grid.appendChild(img);
    } else {
      const a = document.createElement("a");
      a.className = "file-badge";
      a.href = `/api/media/file?path=${encodeURIComponent(o.path)}`;
      a.target = "_blank";
      a.rel = "noopener";
      a.title = o.path;
      a.dataset.fileName = o.name || "";
      a.textContent = `${icons[o.kind] || "📎"} ${o.name || o.path}`;
      grid.appendChild(a);
    }
  }
  wrap.appendChild(grid);
  container.appendChild(wrap);
}

function attachMediaToContainer(container, m) {
  const multi = Array.isArray(m.meta?.attachments) && m.meta.attachments.length ? m.meta.attachments : null;
  if (multi) {
    const grid = document.createElement("div");
    grid.className = "msg-attachments-grid";
    for (const item of multi) {
      if (item.kind === "image" && item.url) {
        const img = document.createElement("img");
        img.className = "chat-img";
        img.src = item.url;
        img.loading = "lazy";
        img.onclick = () => openLightbox(item.url);
        grid.appendChild(img);
      } else if (item.url) {
        const a = document.createElement("a");
        a.className = "file-badge";
        a.href = item.url;
        a.target = "_blank";
        a.rel = "noopener";
        a.textContent = `📎 ${item.name || "Attachment"}`;
        grid.appendChild(a);
      }
    }
    container.appendChild(grid);
    return;
  }
  if (!m.attachment_url && !m.attachment_path) return;
  let url = m.attachment_url || "";
  let fname = m.attachment_name || "";
  if (!url && m.attachment_path) {
    const parts = m.attachment_path.split("/");
    const folder = parts[parts.length - 2];
    fname = fname || parts[parts.length - 1];
    if (m.attachment_kind === "image") {
      url = `/api/media/preview?path=${encodeURIComponent(m.attachment_path)}`;
    } else {
      url = `/api/media/${folder}/${parts[parts.length - 1]}`;
    }
  }
  if (m.attachment_kind === "image" && url) {
    const img = document.createElement("img");
    img.className = "chat-img";
    img.src = url;
    img.loading = "lazy";
    img.onclick = () => openLightbox(url);
    container.appendChild(img);
  } else if (url) {
    const a = document.createElement("a");
    a.className = "file-badge";
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener";
    a.textContent = `📎 ${fname || "Attachment"}`;
    container.appendChild(a);
  }
}

function attachStepsHeader(plainEl, toolCount, toolsSummary, thinkingText = "", liveSteps = [], _defaultOpen = false, elapsedSec = 0) {
  const existing = plainEl.querySelector(".steps-wrap");
  if (existing) existing.remove();
  const count = Number(toolCount) || (liveSteps ? liveSteps.length : 0) || (toolsSummary ? toolsSummary.split(",").filter(Boolean).length : 0);
  const hasThinking = Boolean((thinkingText || "").trim());
  const hasSteps = count > 0 || (liveSteps && liveSteps.length > 0);
  const durTxt = formatDurationShort(elapsedSec);
  if (!hasSteps && !hasThinking && !durTxt) return;

  // Clean, calm, ZERO-JUMP chat header:
  //   - Thought process is an independent collapsible pill (respects `Show Thinking` toggle)
  //   - Duration + tool actions route straight to the Logs drawer (no 43-row command wall in chat!)
  const wrap = document.createElement("div");
  wrap.className = "steps-wrap";

  const pillRow = document.createElement("div");
  pillRow.className = "steps-pill-row";

  let thinkDetail = null;
  if (hasThinking) {
    const tBtn = document.createElement("button");
    tBtn.type = "button";
    tBtn.className = "steps-pill-btn think-pill";
    tBtn.innerHTML = `<span>💭 Thought process</span>${SVG.chevRight}`;
    thinkDetail = document.createElement("div");
    thinkDetail.className = "steps-thinking-block hidden";
    thinkDetail.innerHTML = `<div class="steps-thinking-hdr">💭 Thought Process</div>${escapeHtml(thinkingText)}`;
    tBtn.onclick = () => {
      const open = thinkDetail.classList.contains("hidden");
      thinkDetail.classList.toggle("hidden", !open);
      tBtn.innerHTML = `<span>💭 Thought process</span>${open ? SVG.chevDown : SVG.chevRight}`;
    };
    pillRow.appendChild(tBtn);
  }

  if (hasSteps) {
    const sBtn = document.createElement("button");
    sBtn.type = "button";
    sBtn.className = "steps-pill-btn logs-pill";
    const stepLbl = count === 1
      ? window.t("ran_steps_one")
      : window.t("ran_steps_many").replace("{n}", String(count));
    const durSeg = durTxt ? ` · Worked ${escapeHtml(durTxt)}` : "";
    sBtn.innerHTML = `<span>⚡ ${escapeHtml(stepLbl)}${durSeg} · ${escapeHtml(window.t("btn_logs"))} →</span>`;
    sBtn.title = "Open full tool commands & outputs in the Logs drawer";
    sBtn.onclick = () => setLogsPanelOpen(true, "logs");
    pillRow.appendChild(sBtn);
  } else if (durTxt) {
    const dSpan = document.createElement("span");
    dSpan.className = "steps-worked-tag";
    dSpan.textContent = `Worked for ${durTxt}`;
    pillRow.appendChild(dSpan);
  }

  wrap.appendChild(pillRow);
  if (thinkDetail) wrap.appendChild(thinkDetail);
  plainEl.prepend(wrap);
}

function appendChatMessage(m) {
  const box = $("chat-messages");
  const empty = box.querySelector(".empty-state");
  if (empty) empty.remove();

  const isUser = m.sender_role === "user";
  const turn = document.createElement("div");
  turn.className = `msg-turn ${isUser ? "user-turn" : "assistant-turn"}`;
  if (m.id) turn.dataset.messageId = m.id;
  turn.dataset.rawText = m.content || "";

  const agentMsg = isUser && m.meta && typeof m.meta === "object" ? m.meta.agent_message : null;
  if (agentMsg) {
    turn.classList.add("agent-msg-turn");
    const head = document.createElement("button");
    head.type = "button";
    head.className = "agent-msg-head";
    head.title = window.t("agent_msg_open_source");
    head.textContent = `🤖 ${window.t("agent_msg_from")} “${agentMsg.from_title || "Agent"}”`;
    head.onclick = () => agentMsg.from_session && switchAgentSession(agentMsg.from_session);
    turn.appendChild(head);
  }
  if (isUser) {
    const bubble = document.createElement("div");
    bubble.className = agentMsg ? "msg-bubble-user agent-msg-bubble" : "msg-bubble-user";
    if (/mya-media:\/\/m_[a-f0-9]+\//i.test(m.content || "")) {
      bubble.innerHTML = _renderUserTextHtml(m.content || "");
    } else {
      bubble.textContent = m.content || "";
    }
    attachMediaToContainer(bubble, m);
    turn.appendChild(bubble);

    const actions = document.createElement("div");
    actions.className = "msg-foot-actions";

    const copyBtn = document.createElement("button");
    copyBtn.className = "msg-icon-btn";
    copyBtn.title = window.t("copy");
    copyBtn.innerHTML = SVG.copy;
    copyBtn.onclick = async () => {
      await copyText(turn.dataset.rawText || "");
      copyBtn.innerHTML = SVG.check;
      setTimeout(() => (copyBtn.innerHTML = SVG.copy), 1500);
    };

    const editBtn = document.createElement("button");
    editBtn.className = "msg-icon-btn";
    editBtn.title = window.t("edit_msg");
    editBtn.innerHTML = SVG.edit;
    editBtn.onclick = () => startInlineEditUserMessage(turn);

    actions.appendChild(copyBtn);
    actions.appendChild(editBtn);
    const uIso = m.created_at || new Date().toISOString();
    const uTime = document.createElement("span");
    uTime.className = "msg-time";
    uTime.dataset.relTs = uIso;
    uTime.title = formatFullTimestamp(uIso);
    uTime.textContent = formatRelativeTime(uIso);
    actions.appendChild(uTime);
    turn.appendChild(actions);
    state.lastUserTurnEl = turn;
  } else {
    const plain = document.createElement("div");
    const meta = m.meta || {};
    plain.className = `msg-assistant-plain ${meta.compacted ? "compacted-banner" : ""}`;
    if (meta.tool_count || meta.tools_summary || meta.thinking || (Array.isArray(meta.steps) && meta.steps.length) || meta.elapsed_s) {
      attachStepsHeader(plain, meta.tool_count || 0, meta.tools_summary || "", meta.thinking || "", meta.steps || [], false, meta.elapsed_s || 0);
    }
    const body = document.createElement("div");
    body.className = "msg-body md";
    body.dataset.rawText = m.content || "";
    body.innerHTML = renderMarkdown(m.content || "");
    plain.appendChild(body);
    if (Array.isArray(meta.widgets) && meta.widgets.length) {
      attachWidgetsToContainer(plain, meta.widgets);
    }
    attachMediaToContainer(plain, m);
    attachOutputsToContainer(plain, meta.outputs);
    if (m.content) {
      attachAssistantFooter(plain, m.content, m.created_at, false);
    }
    turn.appendChild(plain);
  }

  box.appendChild(turn);
  return turn;
}

function startInlineEditUserMessage(turnEl) {
  if (turnEl.querySelector(".edit-msg-box")) return;
  const origBubble = turnEl.querySelector(".msg-bubble-user");
  const origActions = turnEl.querySelector(".msg-foot-actions");
  if (!origBubble) return;
  const origText = turnEl.dataset.rawText || origBubble.textContent || "";

  origBubble.classList.add("hidden");
  origActions?.classList.add("hidden");

  const editor = document.createElement("div");
  editor.className = "edit-msg-box";
  const ta = document.createElement("textarea");
  ta.value = origText;
  ta.rows = Math.min(8, Math.max(2, origText.split("\n").length));
  const row = document.createElement("div");
  row.className = "edit-msg-actions";

  const cancelBtn = document.createElement("button");
  cancelBtn.className = "btn-ghost small";
  cancelBtn.textContent = window.t("cancel");
  cancelBtn.onclick = () => {
    editor.remove();
    origBubble.classList.remove("hidden");
    origActions?.classList.remove("hidden");
  };

  const saveBtn = document.createElement("button");
  saveBtn.className = "btn-primary small";
  saveBtn.textContent = window.t("save_resend");
  saveBtn.onclick = async () => {
    const newText = ta.value.trim();
    if (!newText) return;
    const msgId = turnEl.dataset.messageId || "";
    const pid = state.activePersonaId;
    const sid = pid === "age" ? getActiveSessionId("age") : null;
    try {
      if (msgId) {
        const params = new URLSearchParams();
        if (sid) params.set("session_id", sid);
        params.set("from_message_id", msgId);
        await api(`/api/personas/${pid}/messages?${params.toString()}`, { method: "DELETE" });
      }
      // Remove this turn and all following turns from the DOM
      let cur = turnEl;
      while (cur) {
        const next = cur.nextElementSibling;
        cur.remove();
        cur = next;
      }
      rebuildTurnMinimap();
      $("chat-input").value = newText;
      autoResizeComposer();
      await sendChatMessage();
    } catch (e) {
      uiToast(`Edit failed: ${e.message}`, "error");
    }
  };

  ta.onkeydown = (e) => {
    if (e.key === "Escape") cancelBtn.click();
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) saveBtn.click();
  };

  row.appendChild(cancelBtn);
  row.appendChild(saveBtn);
  editor.appendChild(ta);
  editor.appendChild(row);
  turnEl.appendChild(editor);
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}

function _formatLiveStepRow(st) {
  const ico = st.status === "running" ? "⏳" : (st.status === "error" ? "❌" : "✅");
  let argSnippet = "";
  if (st.args && typeof st.args === "object") {
    const firstKey = st.args.action ? "action" : (st.args.path ? "path" : (st.args.url ? "url" : (st.args.command ? "command" : (st.args.target ? "target" : (st.args.query ? "query" : Object.keys(st.args)[0])))));
    if (firstKey && st.args[firstKey] !== undefined) {
      const val = String(st.args[firstKey]);
      argSnippet = `${firstKey}=${val.length > 64 ? val.slice(0, 64) + "…" : val}`;
    }
  }
  const prev = st.preview && st.status !== "running"
    ? `<div class="muted" style="font-size:0.71rem;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(String(st.preview).replace(/\s+/g, " ").slice(0, 120))}</div>`
    : "";
  return `<div class="work-step-row"><span class="st-ico">${ico}</span><div class="st-main"><span class="st-name">${escapeHtml(st.tool || "step")}</span>${argSnippet ? `<span class="st-arg">${escapeHtml(argSnippet)}</span>` : ""}${prev}</div></div>`;
}

function setChatBusy(busy, reqId = null, opts = {}) {
  const wasBusy = state.isChatBusy;
  state.isChatBusy = Boolean(busy);
  state.activeChatReqId = busy ? (reqId || state.activeChatReqId) : null;
  const btn = $("send-btn");
  if (btn) {
    if (state.isChatBusy) {
      btn.classList.add("is-stop");
      btn.innerHTML = SVG.stop;
      btn.title = "Stop active generation";
    } else {
      btn.classList.remove("is-stop");
      btn.innerHTML = SVG.send;
      btn.title = window.t("send");
    }
  }
  syncQueueSendButton();
  if (wasBusy && !state.isChatBusy && !opts.skipQueueDrain && state.queuedMessages.length > 0) {
    setTimeout(() => drainNextQueuedMessage(), 240);
  }
}

function syncQueueSendButton() {
  const qBtn = $("queue-send-btn");
  const ta = $("chat-input");
  if (!qBtn) return;
  const hasDraft = Boolean((ta?.value || "").trim() || state.pendingAttachments.length > 0);
  qBtn.classList.toggle("hidden", !(state.isChatBusy && hasDraft));
}

function renderQueuedMessages() {
  const panel = $("queued-messages-panel");
  const list = $("queued-messages-list");
  const cnt = $("queued-count-pill");
  if (!panel || !list) return;
  const q = state.queuedMessages || [];
  panel.classList.toggle("hidden", q.length === 0);
  panel.classList.toggle("collapsed", state.queueCollapsed);
  if (cnt) cnt.textContent = String(q.length);
  list.innerHTML = "";

  q.forEach((item, idx) => {
    const row = document.createElement("div");
    row.className = "queued-row";
    const imgAtt = (item.attachments || []).find((a) => a.kind === "image" && a.url);
    const attBadge = !imgAtt && (item.attachments || []).length
      ? `<span class="count-pill">📎 ${item.attachments.length}</span>`
      : "";
    const label = item.text || (item.attachments?.length ? `Attached ${item.attachments.length} file(s)` : "");
    row.innerHTML = `
      <div class="queued-row-left">
        ${imgAtt ? `<img class="queued-thumb" src="${escapeHtml(imgAtt.url)}" alt="queued" />` : attBadge}
        <span class="queued-text" title="${escapeHtml(label)}">${escapeHtml(label)}</span>
      </div>
      <div class="queued-actions">
        <button type="button" class="queued-act-btn qa-now" title="Stop current & send now">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="5" y1="12" x2="19" y2="12"/><polyline points="12 5 19 12 12 19"/></svg>
        </button>
        <button type="button" class="queued-act-btn qa-edit" title="Edit queued message">
          <svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>
        </button>
        <button type="button" class="queued-act-btn danger qa-del" title="Remove from queue">
          <svg width="13.5" height="13.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/></svg>
        </button>
      </div>
    `;
    row.querySelector(".qa-now").onclick = () => {
      const [picked] = state.queuedMessages.splice(idx, 1);
      if (picked) state.queuedMessages.unshift(picked);
      renderQueuedMessages();
      if (state.isChatBusy) stopActiveChat();
      else drainNextQueuedMessage();
    };
    row.querySelector(".qa-edit").onclick = () => {
      const [picked] = state.queuedMessages.splice(idx, 1);
      renderQueuedMessages();
      if (!picked) return;
      if ($("chat-input")) $("chat-input").value = picked.text || "";
      if (picked.attachments?.length) {
        state.pendingAttachments = [...picked.attachments, ...state.pendingAttachments];
        renderAttachPreview();
      }
      autoResizeComposer();
      $("chat-input")?.focus();
    };
    row.querySelector(".qa-del").onclick = () => {
      state.queuedMessages.splice(idx, 1);
      renderQueuedMessages();
    };
    list.appendChild(row);
  });
}

function enqueueChatMessage(text, atts, sttLang = null) {
  if (!text && !(atts && atts.length)) return;
  if (text) pushChatPromptHistory(text);
  state.queuedMessages.push({
    id: `q_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`,
    text,
    attachments: [...(atts || [])],
    sttLang,
    personaId: state.activePersonaId,
    sessionId: state.activePersonaId === "age" ? getActiveSessionId("age") : null,
  });
  if ($("chat-input")) $("chat-input").value = "";
  clearPendingAttachment();
  autoResizeComposer();
  renderQueuedMessages();
}

async function drainNextQueuedMessage() {
  if (state.isChatBusy || !state.queuedMessages.length) return;
  const next = state.queuedMessages.shift();
  renderQueuedMessages();
  if (!next) return;
  if ($("chat-input")) $("chat-input").value = next.text || "";
  if (next.attachments?.length) {
    state.pendingAttachments = [...next.attachments];
    renderAttachPreview();
  }
  autoResizeComposer();
  await sendChatMessage(next.sttLang || null);
}

function stopActiveChat() {
  if (!state.isChatBusy) return;
  updateWorkingIndicator("Stopping...");
  if (state.restAbortCtrl) {
    try { state.restAbortCtrl.abort(); } catch (_) {}
    state.restAbortCtrl = null;
  }
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify({
      action: "cancel_chat",
      req_id: state.activeChatReqId || "",
      persona_id: state.activePersonaId || "age",
      session_id: state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "",
    }));
  } else {
    if (state.streamingMsgEl && state.liveWorkSteps.length > 0) {
      const plain = state.streamingMsgEl.querySelector(".msg-assistant-plain") || state.streamingMsgEl;
      plain.querySelector(".work-accordion")?.remove();
      attachStepsHeader(plain, state.liveWorkSteps.length, "", state.liveWorkThinking || "", [...state.liveWorkSteps], true);
      const bodyEl = plain.querySelector(".msg-body");
      if (bodyEl && bodyEl.dataset.working === "1") {
        bodyEl.dataset.working = "0";
        bodyEl.className = "msg-body md";
        bodyEl.innerHTML = renderMarkdown("⏹ **Stopped** — completed steps preserved above.");
      }
      state.streamingMsgEl = null;
    }
    setChatBusy(false);
    stopLiveWorkTimer();
  }
}

function startLiveWorkTimer(startedAtMs = null) {
  stopLiveWorkTimer();
  state.liveWorkStartedAt = Number(startedAtMs) || Date.now();
  const updateMeta = () => {
    const metaEl = state.streamingMsgEl?.querySelector(".work-acc-meta");
    if (!metaEl) return;
    const sec = Math.max(0, Math.floor((Date.now() - state.liveWorkStartedAt) / 1000));
    const tokStr = state.liveWorkTokens > 0 ? `${state.liveWorkTokens} tok · ` : "";
    metaEl.textContent = `${tokStr}${sec}s`;
  };
  updateMeta();
  state.liveWorkTimer = setInterval(updateMeta, 500);
}

function stopLiveWorkTimer() {
  if (state.liveWorkTimer) {
    clearInterval(state.liveWorkTimer);
    state.liveWorkTimer = null;
  }
}

function pushLiveWorkStep(entry) {
  const existingIdx = state.liveWorkSteps.findIndex(
    (x) => x.step === entry.step && x.tool === entry.tool && x.status === "running"
  );
  if (existingIdx >= 0 && entry.status !== "running") {
    state.liveWorkSteps[existingIdx] = entry;
  } else {
    state.liveWorkSteps.push(entry);
    if (state.liveWorkSteps.length > 24) state.liveWorkSteps.shift();
  }
  renderLiveWorkAccordion();
}

function handleAgentProgress(data) {
  if (!data || data.persona_id !== state.activePersonaId) return;
  const activeSid = state.activePersonaId === "age" ? (getActiveSessionId("age") || "") : "";
  if (data.persona_id === "age" && data.session_id && data.session_id !== "default" && activeSid && data.session_id !== activeSid) return;
  // Auto-attach streaming bubble if progress arrives right after a browser refresh!
  if (!state.streamingMsgEl) {
    setChatBusy(true, state.activeChatReqId || null);
    ensureStreamingBubble();
    startLiveWorkTimer(state.liveWorkStartedAt || Date.now());
  }
  const subName = String(data.subagent || "").trim();
  if (subName) {
    const curSub = state.liveSubagents[subName] || { name: subName, status: "running", tool: "", steps: 0, thinking: "" };
    curSub.status = "running";
    if (data.thinking) curSub.thinking = String(data.thinking).slice(-320);
    if (data.tool_names?.length) curSub.tool = `Preparing: ${data.tool_names.join(", ")}`;
    else if (data.phase === "thinking") curSub.tool = curSub.tool || "Thinking…";
    state.liveSubagents[subName] = curSub;
    if (data.tokens) state.liveWorkTokens = Number(data.tokens) || state.liveWorkTokens;
    updateWorkingIndicator(`🤖 Subagent ${subName}: ${data.phase === "thinking" ? "Thinking…" : (data.tool_names?.join(", ") || "Working…")}`);
    renderLiveWorkAccordion();
    return;
  }

  state.liveWorkPhase = data.phase || "working";
  if (data.tokens) state.liveWorkTokens = Number(data.tokens) || state.liveWorkTokens;
  if (data.thinking) state.liveWorkThinking = String(data.thinking);
  if (data.status_note !== undefined) state.liveWorkStatusNote = String(data.status_note || "");

  const eff = getActiveChatModelConfig();
  const niceModel = formatModelDisplayName(eff.backend, data.model || eff.model) || data.model || eff.model || "model";
  const pLabel = data.phase === "thinking"
    ? `Thinking (${niceModel} · ${data.effort || state.effort})…`
    : (data.phase === "tool_call" && data.tool_names?.length)
      ? `Running tool: ${data.tool_names.join(", ")}…`
      : `Generating (${niceModel})…`;
  updateWorkingIndicator(pLabel);
  renderLiveWorkAccordion();
}

function _formatToolArgHint(args) {
  if (!args || typeof args !== "object") return "";
  const raw = args.command || args.cmd || args.filePath || args.file_path || args.path || args.pattern || args.query || args.url || "";
  if (!raw) return "";
  const s = String(raw).replace(/\s+/g, " ").trim();
  return s.length > 52 ? `${s.slice(0, 51)}…` : s;
}

function renderLiveWorkAccordion() {
  const acc = state.streamingMsgEl?.querySelector(".work-accordion");
  if (!acc) return;
  const bodyEl = acc.querySelector(".work-acc-body");
  if (!bodyEl) return;

  // ZERO-JITTER IN-PLACE DOM UPDATES:
  // Never destroy/rebuild innerHTML on stream ticks! Update persistent nodes via `.textContent`
  // so the Thinking box keeps a rock-steady height and never bounces or flickers!
  let thinkBox = bodyEl.querySelector(".work-thinking-box");
  let thinkPre = bodyEl.querySelector(".work-thinking-pre");
  let subBox = bodyEl.querySelector(".work-subagents-box");
  let subHdr = bodyEl.querySelector(".work-sub-hdr");
  let subList = bodyEl.querySelector(".work-sub-list");
  let latestBar = bodyEl.querySelector(".work-latest-bar");
  let latestTxt = bodyEl.querySelector(".work-latest-txt");
  let idleLine = bodyEl.querySelector(".work-idle-line");

  if (!thinkBox) {
    bodyEl.innerHTML = `
      <div class="work-thinking-box hidden">
        <div class="steps-thinking-hdr">💭 Thought Process</div>
        <div class="work-thinking-pre"></div>
      </div>
      <div class="work-subagents-box hidden">
        <div class="work-sub-hdr">🤖 Live Subagents</div>
        <div class="work-sub-list"></div>
      </div>
      <div class="work-latest-bar hidden">
        <span class="work-latest-txt"></span>
        <button type="button" class="work-logs-link">Open Logs →</button>
      </div>
      <div class="work-idle-line muted small mono hidden"></div>
    `;
    thinkBox = bodyEl.querySelector(".work-thinking-box");
    thinkPre = bodyEl.querySelector(".work-thinking-pre");
    subBox = bodyEl.querySelector(".work-subagents-box");
    subHdr = bodyEl.querySelector(".work-sub-hdr");
    subList = bodyEl.querySelector(".work-sub-list");
    latestBar = bodyEl.querySelector(".work-latest-bar");
    latestTxt = bodyEl.querySelector(".work-latest-txt");
    idleLine = bodyEl.querySelector(".work-idle-line");
    const logBtn = bodyEl.querySelector(".work-logs-link");
    if (logBtn) logBtn.onclick = (e) => { e.stopPropagation(); setLogsPanelOpen(true, "logs"); };
  }

  const showThinking = $("toggle-show-thinking")?.checked !== false;
  const hasThinking = Boolean(showThinking && state.liveWorkThinking);
  thinkBox.classList.toggle("hidden", !hasThinking);
  if (hasThinking && thinkPre) {
    const wasNearBottom = (thinkPre.scrollHeight - thinkPre.scrollTop - thinkPre.clientHeight) < 36;
    if (thinkPre.textContent !== state.liveWorkThinking) {
      thinkPre.textContent = state.liveWorkThinking;
    }
    if (wasNearBottom) thinkPre.scrollTop = thinkPre.scrollHeight;
  }

  const subEntries = Object.values(state.liveSubagents || {});
  subBox.classList.toggle("hidden", subEntries.length === 0);
  if (subEntries.length > 0 && subList) {
    subHdr.textContent = `🤖 Live Subagents (${subEntries.length})`;
    for (const s of subEntries) {
      const safeKey = String(s.name || "worker").replace(/[^a-zA-Z0-9_-]/g, "_");
      let row = subList.querySelector(`[data-sub-key="${safeKey}"]`);
      if (!row) {
        row = document.createElement("div");
        row.className = "work-sub-row";
        row.dataset.subKey = safeKey;
        row.innerHTML = `<div class="work-sub-top"><span class="ws-ico">⏳</span><span class="work-sub-name"></span><span class="work-sub-tool mono"></span></div>`;
        subList.appendChild(row);
      }
      const ico = s.status === "done" ? "✅" : s.status === "error" ? "❌" : "⏳";
      const detail = s.tool || (s.status === "done" ? `${s.steps || 0} tool calls completed` : "Working…");
      row.querySelector(".ws-ico").textContent = ico;
      row.querySelector(".work-sub-name").textContent = s.name;
      row.querySelector(".work-sub-tool").textContent = detail;
    }
  }

  const nSteps = state.liveWorkSteps.length;
  latestBar.classList.toggle("hidden", nSteps === 0);
  if (nSteps > 0 && latestTxt) {
    const latest = state.liveWorkSteps[nSteps - 1];
    const ico = latest.status === "running" ? "⏳" : latest.status === "error" ? "❌" : "✅";
    const argHint = _formatToolArgHint(latest.args);
    latestTxt.textContent = `${ico} ${latest.tool}${argHint ? `: ${argHint}` : ""} (${nSteps} tool call${nSteps === 1 ? "" : "s"})`;
  }

  const isIdle = !hasThinking && subEntries.length === 0 && nSteps === 0;
  idleLine.classList.toggle("hidden", !isIdle);
  if (isIdle) {
    const eff = getActiveChatModelConfig();
    const niceModel = formatModelDisplayName(eff.backend, eff.model) || eff.model || "local";
    idleLine.textContent = state.liveWorkStatusNote
      || `Model: ${niceModel} · Effort: ${state.effort} · Waiting for first tokens or tool call…`;
  }
}

function ensureStreamingBubble() {
  if (!state.streamingMsgEl) {
    const box = $("chat-messages");
    const empty = box.querySelector(".empty-state");
    if (empty) empty.remove();
    state.liveWorkSteps = [];
    state.liveWorkThinking = "";
    state.liveWorkStatusNote = "";
    state.liveWorkTokens = 0;
    state.liveSubagents = {};
    // Auto-open live Thought Process & Subagents card whenever Show Thinking is enabled!
    state.liveWorkExpanded = $("toggle-show-thinking")?.checked !== false;

    const turn = document.createElement("div");
    turn.className = "msg-turn assistant-turn";
    const plain = document.createElement("div");
    plain.className = "msg-assistant-plain";

    const acc = document.createElement("div");
    acc.className = `work-accordion ${state.liveWorkExpanded ? "open" : ""}`;
    acc.innerHTML = `
      <div class="work-acc-head" title="Click to inspect live model thinking & tool steps">
        <div class="work-acc-left">
          <span class="spinner-dot"></span>
          <span class="work-acc-title">${escapeHtml(window.t("agent_working"))}</span>
        </div>
        <div class="work-acc-right">
          <span class="work-acc-meta">0s</span>
          <button type="button" class="work-stop-btn" title="Stop generation">■ Stop</button>
          <span class="work-acc-chev">▸</span>
        </div>
      </div>
      <div class="work-acc-body ${state.liveWorkExpanded ? "" : "hidden"}"></div>
    `;
    const head = acc.querySelector(".work-acc-head");
    const accBody = acc.querySelector(".work-acc-body");
    const stopMini = acc.querySelector(".work-stop-btn");
    stopMini.onclick = (e) => {
      e.stopPropagation();
      stopActiveChat();
    };
    head.onclick = () => {
      const willOpen = accBody.classList.contains("hidden");
      state.liveWorkExpanded = willOpen;
      acc.classList.toggle("open", willOpen);
      accBody.classList.toggle("hidden", !willOpen);
      renderLiveWorkAccordion();
    };
    plain.appendChild(acc);

    const body = document.createElement("div");
    body.className = "msg-body";
    body.dataset.working = "1";
    body.innerHTML = "";
    plain.appendChild(body);
    turn.appendChild(plain);
    box.appendChild(turn);
    state.streamingMsgEl = turn;
    startLiveWorkTimer();
    renderLiveWorkAccordion();
  }
  return state.streamingMsgEl;
}

function _isNearChatBottom(box, threshold = 140) {
  if (!box) return true;
  return (box.scrollHeight - box.scrollTop - box.clientHeight) <= threshold;
}

function updateWorkingIndicator(label) {
  const el = state.streamingMsgEl;
  if (!el) return;
  const titleEl = el.querySelector(".work-acc-title");
  if (titleEl && titleEl.textContent !== label) {
    titleEl.textContent = label;
    const box = $("chat-messages");
    if (box && _isNearChatBottom(box) && box.scrollHeight !== box._lastAutoScrollH) {
      box._lastAutoScrollH = box.scrollHeight;
      scrollChatBottom(true);
    }
  }
}

function clearWorkingBubble() {
  stopLiveWorkTimer();
  setChatBusy(false);
  if (state.streamingMsgEl) {
    const body = state.streamingMsgEl.querySelector(".msg-body");
    if (body && body.dataset.working === "1") state.streamingMsgEl.remove();
    state.streamingMsgEl = null;
  }
}

function scrollChatBottom(instant = false) {
  const box = $("chat-messages");
  if (!box) return;
  if (instant) {
    box.scrollTop = box.scrollHeight;
  } else {
    box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
  }
  updateScrollBottomBtn();
}

function _updateScrollNavPair(box, topBtn, bottomBtn) {
  if (!box) return;
  const maxScroll = Math.max(0, box.scrollHeight - box.clientHeight);
  if (maxScroll <= 140) {
    if (topBtn) topBtn.classList.add("hidden");
    if (bottomBtn) bottomBtn.classList.add("hidden");
    return;
  }
  const distBottom = maxScroll - box.scrollTop;
  let showTop = false;
  let showBottom = false;
  if (distBottom <= 140) {
    // At/near bottom -> only Jump-to-Top
    showTop = true;
  } else if (box.scrollTop <= 140) {
    // At/near top -> only Jump-to-Bottom
    showBottom = true;
  } else if (box._scrollNavDir === "up") {
    // Middle scrolling upward -> only Jump-to-Top
    showTop = true;
  } else {
    // Middle scrolling downward (or default) -> only Jump-to-Bottom
    showBottom = true;
  }
  if (topBtn) topBtn.classList.toggle("hidden", !showTop);
  if (bottomBtn) bottomBtn.classList.toggle("hidden", !showBottom);
}

function updateScrollBottomBtn() {
  _updateScrollNavPair($("chat-messages"), $("scroll-top-btn"), $("scroll-bottom-btn"));
}

function _bindScrollNav(box, topBtn, bottomBtn, { onBottomClick = null } = {}) {
  if (!box) return;
  const stack = topBtn?.closest(".scroll-nav-stack") || bottomBtn?.closest(".scroll-nav-stack") || null;
  const host = stack?.parentElement || box;
  let hideTimer = null;
  let hoveringStack = false;
  let lastScrollTop = box.scrollTop || 0;
  box._scrollNavDir = "down";

  const hasAnyBtn = () => (topBtn && !topBtn.classList.contains("hidden")) || (bottomBtn && !bottomBtn.classList.contains("hidden"));
  const hideNow = () => {
    clearTimeout(hideTimer);
    if (stack) stack.classList.remove("visible");
  };
  const scheduleHide = () => {
    clearTimeout(hideTimer);
    if (!stack || hoveringStack) return;
    hideTimer = setTimeout(() => {
      if (!hoveringStack) stack.classList.remove("visible");
    }, 1000);
  };
  const reveal = () => {
    if (!stack) return;
    if (!hasAnyBtn()) {
      hideNow();
      return;
    }
    stack.classList.add("visible");
    scheduleHide();
  };
  const sync = () => {
    const cur = box.scrollTop || 0;
    if (cur < lastScrollTop - 6) box._scrollNavDir = "up";
    else if (cur > lastScrollTop + 6) box._scrollNavDir = "down";
    lastScrollTop = cur;
    _updateScrollNavPair(box, topBtn, bottomBtn);
    if (!hasAnyBtn()) hideNow();
  };

  if (topBtn) topBtn.onclick = () => { box._scrollNavDir = "down"; box.scrollTo({ top: 0, behavior: "smooth" }); scheduleHide(); };
  if (bottomBtn) bottomBtn.onclick = () => {
    box._scrollNavDir = "up";
    if (typeof onBottomClick === "function") onBottomClick();
    else box.scrollTo({ top: box.scrollHeight, behavior: "smooth" });
    scheduleHide();
  };

  if (stack) {
    stack.addEventListener("mouseenter", () => {
      hoveringStack = true;
      clearTimeout(hideTimer);
      if (hasAnyBtn()) stack.classList.add("visible");
    });
    stack.addEventListener("mouseleave", () => {
      hoveringStack = false;
      scheduleHide();
    });
  }

  host.addEventListener("mousemove", (e) => {
    if (!stack || !hasAnyBtn()) return;
    const r = host.getBoundingClientRect();
    const nearBottom = e.clientY >= r.bottom - 120 && e.clientY <= r.bottom + 8;
    const centerX = r.left + r.width / 2;
    const nearCenter = Math.abs(e.clientX - centerX) <= Math.max(150, r.width * 0.22);
    if (nearBottom && nearCenter) reveal();
  }, { passive: true });
  host.addEventListener("mouseleave", () => {
    hoveringStack = false;
    scheduleHide();
  });

  box.addEventListener("wheel", (e) => {
    if (e.deltaY < 0) box._scrollNavDir = "up";
    else if (e.deltaY > 0) box._scrollNavDir = "down";
    sync();
    if (hasAnyBtn()) reveal();
  }, { passive: true });
  box.addEventListener("touchmove", () => { sync(); if (hasAnyBtn()) reveal(); }, { passive: true });
  box.addEventListener("scroll", sync, { passive: true });
  sync();
  return sync;
}

/* ── Universal In-Chat Search (Project/Standalone Chats, Contact Chats, Imported Agent Chats) ─ */

function createChatFinder(barEl, containerEl, textSelectors = ".msg-body, .ib-text, .ag-msg-body, .msg-text", triggerBtn = null) {
  if (!barEl || !containerEl) return null;
  let marks = [];
  let idx = -1;
  let btnEl = triggerBtn || null;
  const syncBtnActive = (isOn) => {
    if (btnEl) btnEl.classList.toggle("active", !!isOn);
  };

  const clearMarks = () => {
    for (const m of containerEl.querySelectorAll("mark.chat-find-hl")) {
      const parent = m.parentNode;
      if (!parent) continue;
      parent.replaceChild(document.createTextNode(m.textContent || ""), m);
      parent.normalize();
    }
    marks = [];
    idx = -1;
  };

  barEl.innerHTML = `
    <span class="chat-find-ico" aria-hidden="true"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/></svg></span>
    <input class="chat-find-input" type="search" autocomplete="off" spellcheck="false" />
    <span class="chat-find-count muted small"></span>
    <button class="chat-find-btn chat-find-prev" type="button">▲</button>
    <button class="chat-find-btn chat-find-next" type="button">▼</button>
    <button class="chat-find-btn chat-find-close" type="button">✕</button>`;
  const input = barEl.querySelector(".chat-find-input");
  const countEl = barEl.querySelector(".chat-find-count");
  const prevBtn = barEl.querySelector(".chat-find-prev");
  const nextBtn = barEl.querySelector(".chat-find-next");
  const closeBtn = barEl.querySelector(".chat-find-close");

  const syncLabels = () => {
    input.placeholder = window.t("chat_find_ph");
    prevBtn.title = window.t("chat_find_prev");
    nextBtn.title = window.t("chat_find_next");
    closeBtn.title = window.t("close");
  };
  syncLabels();

  const jumpTo = (nextIdx) => {
    if (!marks.length) {
      idx = -1;
      countEl.textContent = input.value.trim() ? window.t("chat_find_none") : "";
      return;
    }
    marks.forEach((m) => m.classList.remove("current"));
    idx = ((nextIdx % marks.length) + marks.length) % marks.length;
    const cur = marks[idx];
    cur.classList.add("current");
    cur.scrollIntoView({ behavior: "smooth", block: "center" });
    countEl.textContent = `${idx + 1} / ${marks.length}`;
  };

  const runSearch = () => {
    clearMarks();
    const raw = input.value.trim();
    const needle = _sidebarNorm(raw);
    if (!needle) { countEl.textContent = ""; return; }
    const roots = [...containerEl.querySelectorAll(textSelectors)];
    const targets = roots.length ? roots : [containerEl];
    for (const root of targets) {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      const nodes = [];
      let n;
      while ((n = walker.nextNode())) {
        if (!n.nodeValue || !n.nodeValue.trim()) continue;
        if (n.parentElement && n.parentElement.closest("script, style, button, .chat-find-bar")) continue;
        nodes.push(n);
      }
      for (const tn of nodes) {
        const str = tn.nodeValue;
        const chars = Array.from(str);
        let norm = "";
        const map = [];
        for (let i = 0; i < chars.length; i++) {
          const piece = _sidebarNorm(chars[i]);
          for (let k = 0; k < piece.length; k++) { norm += piece[k]; map.push(i); }
        }
        const ranges = [];
        let from = 0;
        while (from < norm.length) {
          const hit = norm.indexOf(needle, from);
          if (hit < 0) break;
          ranges.push([map[hit], map[hit + needle.length - 1] + 1]);
          from = hit + needle.length;
        }
        if (!ranges.length) continue;
        const frag = document.createDocumentFragment();
        let pos = 0;
        for (const [s, e] of ranges) {
          if (s > pos) frag.appendChild(document.createTextNode(chars.slice(pos, s).join("")));
          const mk = document.createElement("mark");
          mk.className = "chat-find-hl";
          mk.textContent = chars.slice(s, e).join("");
          frag.appendChild(mk);
          marks.push(mk);
          pos = e;
        }
        if (pos < chars.length) frag.appendChild(document.createTextNode(chars.slice(pos).join("")));
        tn.parentNode?.replaceChild(frag, tn);
      }
    }
    jumpTo(0);
  };

  const open = () => {
    syncLabels();
    barEl.classList.remove("hidden");
    syncBtnActive(true);
    input.focus();
    input.select();
    if (input.value.trim()) runSearch();
  };
  const close = () => {
    clearMarks();
    input.value = "";
    countEl.textContent = "";
    barEl.classList.add("hidden");
    syncBtnActive(false);
  };
  const toggle = () => {
    if (barEl.classList.contains("hidden")) open();
    else close();
  };

  input.oninput = runSearch;
  input.onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); jumpTo(idx + (e.shiftKey ? -1 : 1)); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  };
  prevBtn.onclick = () => jumpTo(idx - 1);
  nextBtn.onclick = () => jumpTo(idx + 1);
  closeBtn.onclick = close;
  return {
    open,
    close,
    toggle,
    clear: clearMarks,
    syncLabels,
    setTrigger: (el) => { btnEl = el || null; syncBtnActive(!barEl.classList.contains("hidden")); },
    isOpen: () => !barEl.classList.contains("hidden"),
  };
}

/* ── Right-Edge Conversation Turn Minimap (Screenshots #6 & #7) ─ */

function rebuildTurnMinimap() {
  const mapEl = $("turn-minimap");
  const ticksEl = $("minimap-ticks");
  const listEl = $("minimap-list");
  const tipEl = $("minimap-tooltip");
  if (!mapEl || !ticksEl || !listEl) return;

  const box = $("chat-messages");
  const userTurns = box ? [...box.querySelectorAll(".msg-turn.user-turn")] : [];
  state.turnNodes = userTurns;
  ticksEl.innerHTML = "";
  listEl.innerHTML = "";
  if (tipEl) tipEl.classList.add("hidden");

  if (userTurns.length < 2) {
    mapEl.classList.add("hidden");
    return;
  }
  mapEl.classList.remove("hidden");

  userTurns.forEach((turnEl, idx) => {
    const fullText = (turnEl.dataset.rawText || "").trim() || `Message #${idx + 1}`;
    const shortLabel = fullText.replace(/\s+/g, " ").slice(0, 34) + (fullText.length > 34 ? "…" : "");

    const tick = document.createElement("div");
    tick.className = "minimap-tick";
    tick.dataset.turnIdx = String(idx);
    tick.onclick = () => jumpToTurn(idx);
    ticksEl.appendChild(tick);

    const row = document.createElement("button");
    row.className = "minimap-row";
    row.dataset.turnIdx = String(idx);
    row.innerHTML = `<span class="minimap-row-label">${escapeHtml(shortLabel)}</span><span class="minimap-row-dash"></span>`;
    row.onclick = () => jumpToTurn(idx);
    row.onmouseenter = () => {
      if (!tipEl) return;
      const snippet = fullText.length > 360 ? fullText.slice(0, 360) + "…" : fullText;
      tipEl.textContent = snippet;
      const mapRect = mapEl.getBoundingClientRect();
      const rowRect = row.getBoundingClientRect();
      const relTop = Math.max(0, rowRect.top - mapRect.top - 8);
      tipEl.style.top = `${relTop}px`;
      tipEl.classList.remove("hidden");
    };
    listEl.appendChild(row);
  });

  mapEl.onmouseleave = () => {
    if (tipEl) tipEl.classList.add("hidden");
  };

  updateActiveMinimapTurn();
}

function jumpToTurn(idx) {
  const target = state.turnNodes[idx];
  if (!target) return;
  target.scrollIntoView({ behavior: "smooth", block: "start" });
  target.classList.add("flash-highlight");
  setTimeout(() => target.classList.remove("flash-highlight"), 950);
  setActiveMinimapIndex(idx);
}

function setActiveMinimapIndex(activeIdx) {
  const ticks = $("minimap-ticks")?.children || [];
  const rows = $("minimap-list")?.children || [];
  for (let i = 0; i < ticks.length; i++) ticks[i].classList.toggle("active", i === activeIdx);
  for (let i = 0; i < rows.length; i++) rows[i].classList.toggle("active", i === activeIdx);
}

function updateActiveMinimapTurn() {
  const box = $("chat-messages");
  const turns = state.turnNodes;
  if (!box || turns.length < 2) return;
  const boxTop = box.getBoundingClientRect().top;
  let activeIdx = 0;
  for (let i = 0; i < turns.length; i++) {
    const rect = turns[i].getBoundingClientRect();
    if (rect.top - boxTop <= box.clientHeight * 0.42) activeIdx = i;
  }
  if (box.scrollHeight - box.scrollTop - box.clientHeight < 28) {
    activeIdx = turns.length - 1;
  }
  setActiveMinimapIndex(activeIdx);
}

/* ── Sentence-Pipelined Local TTS & Assistant Footer Icons ───── */

function splitSentencesForStreaming(text) {
  const plain = String(text || "").replace(/[#*`>_~]+/g, " ");
  const lines = plain.split(/\r?\n+/).map((l) => l.trim()).filter(Boolean);
  const normalized = lines.map((l) => (/[.!?…,:;]$/.test(l) ? l : `${l}.`)).join(" ").replace(/\s+/g, " ").trim();
  if (!normalized) return [];
  const raw = normalized.split(/(?<=[.!?…])\s+/).map((s) => s.trim()).filter(Boolean);
  const chunks = [];
  let buf = "";
  for (const s of raw) {
    const maxLen = chunks.length === 0 ? 110 : 190;
    if (buf && (buf.length + s.length + 1) > maxLen) {
      chunks.push(buf);
      buf = s;
    } else {
      buf = buf ? `${buf} ${s}` : s;
    }
  }
  if (buf) chunks.push(buf);
  return chunks.length ? chunks : [normalized];
}

let activeStreamStopper = null;
let activeStreamReplayer = null;
const audioBarResetters = [];

function resetAllMessageAudios(hint = "") {
  const wasPlayingReplayer = activeStreamReplayer;
  if (activeStreamStopper) activeStreamStopper();
  for (const fn of audioBarResetters) { try { fn(hint); } catch (_) {} }
  if (wasPlayingReplayer) setTimeout(() => wasPlayingReplayer(), 30);
}

function attachAssistantFooter(plainEl, text, createdAt = null, autoplay = false) {
  const existing = plainEl.querySelector(".msg-foot-actions");
  if (existing) existing.remove();
  if (!text || !text.trim()) return;

  const bar = document.createElement("div");
  bar.className = "msg-foot-actions";

  // Copy icon button
  const copyBtn = document.createElement("button");
  copyBtn.className = "msg-icon-btn";
  copyBtn.title = window.t("copy");
  copyBtn.innerHTML = SVG.copy;
  copyBtn.onclick = async () => {
    await copyText(text);
    copyBtn.innerHTML = SVG.check;
    setTimeout(() => (copyBtn.innerHTML = SVG.copy), 1500);
  };

  // Listen / Stop icon button
  const speakBtn = document.createElement("button");
  speakBtn.className = "msg-icon-btn";
  speakBtn.title = window.t("listen");
  speakBtn.innerHTML = SVG.speaker;

  const tag = document.createElement("span");
  tag.className = "tts-tag";

  const tsIso = createdAt || new Date().toISOString();
  const timeEl = document.createElement("span");
  timeEl.className = "msg-time";
  timeEl.dataset.relTs = tsIso;
  timeEl.title = formatFullTimestamp(tsIso);
  timeEl.textContent = formatRelativeTime(tsIso);

  let audioEl = null;
  let playing = false;
  let cancelled = false;

  const ensureAudio = () => {
    if (!audioEl) {
      audioEl = document.createElement("audio");
      audioEl.controls = true;
      plainEl.appendChild(audioEl);
    }
    return audioEl;
  };

  const stopPlayback = () => {
    cancelled = true;
    playing = false;
    if (audioEl) { audioEl.pause(); audioEl.currentTime = 0; }
    speakBtn.innerHTML = SVG.speaker;
    speakBtn.title = window.t("listen");
    speakBtn.classList.remove("playing");
    if (activeStreamStopper === stopPlayback) {
      activeStreamStopper = null;
      activeStreamReplayer = null;
    }
  };

  const resetAudio = (hint = "") => {
    stopPlayback();
    if (audioEl) { audioEl.remove(); audioEl = null; }
    if (tag.textContent) tag.textContent = hint;
  };
  audioBarResetters.push(resetAudio);

  const startStreamingPlayback = async () => {
    if (playing) { stopPlayback(); return; }
    if (activeStreamStopper) activeStreamStopper();
    activeStreamStopper = stopPlayback;
    activeStreamReplayer = startStreamingPlayback;

    const eng = normalizeTtsEngine($("global-tts-engine")?.value || "auto");
    const activePersona = state.personas.find((x) => x.id === state.activePersonaId);
    const activeVoice = $("global-voice-profile")?.value || activePersona?.tts_voice || null;
    const chosenLang = $("global-language")?.value || "auto";
    const ttsLang = chosenLang === "auto" ? null : chosenLang;
    const chunks = splitSentencesForStreaming(text);
    playing = true;
    cancelled = false;
    speakBtn.innerHTML = SVG.stopSq;
    speakBtn.title = window.t("stop");
    speakBtn.classList.add("playing");
    const t0 = performance.now();

    const fetchChunk = (chunkText) =>
      api("/api/voice/tts", { method: "POST", body: { text: chunkText, engine: eng, voice: activeVoice, lang: ttsLang } });

    try {
      let usedEngine = eng;
      let nextPromise = fetchChunk(chunks[0]);
      for (let i = 0; i < chunks.length; i++) {
        if (cancelled) break;
        tag.textContent = `⏳ ${TTS_LABELS[eng] || eng} (${i + 1}/${chunks.length})…`;
        const res = await nextPromise;
        if (cancelled) break;
        usedEngine = res.engine || eng;
        if (i + 1 < chunks.length) nextPromise = fetchChunk(chunks[i + 1]);
        const ttfa = i === 0 ? ` • ${((performance.now() - t0) / 1000).toFixed(1)}s` : "";
        tag.textContent = `${TTS_LABELS[usedEngine] || usedEngine} (${i + 1}/${chunks.length})${ttfa}`;
        const a = ensureAudio();
        await new Promise((resolve) => {
          a.onended = resolve;
          a.onerror = resolve;
          a.src = res.audio_url;
          a.play().catch(resolve);
        });
      }
      if (!cancelled) tag.textContent = `✓ ${TTS_LABELS[usedEngine] || usedEngine}`;
    } catch (e) {
      if (!cancelled) tag.textContent = `❌ ${e.message}`;
    } finally {
      playing = false;
      speakBtn.innerHTML = SVG.speaker;
      speakBtn.title = window.t("listen");
      speakBtn.classList.remove("playing");
      if (activeStreamStopper === stopPlayback) {
        activeStreamStopper = null;
        activeStreamReplayer = null;
      }
    }
  };

  speakBtn.onclick = startStreamingPlayback;
  if (autoplay) startStreamingPlayback();

  bar.appendChild(copyBtn);
  bar.appendChild(speakBtn);
  if (timeEl.textContent) bar.appendChild(timeEl);
  bar.appendChild(tag);
  plainEl.appendChild(bar);
}

/* ── Attachments, Auto-Grow Composer & Sending Messages ──────── */

function autoResizeComposer() {
  const ta = $("chat-input");
  const sendBtn = $("send-btn");
  if (!ta) return;
  ta.style.height = "auto";
  ta.style.height = `${Math.min(180, Math.max(32, ta.scrollHeight))}px`;
  if (sendBtn) {
    const ready = Boolean(ta.value.trim() || state.pendingAttachments.length > 0);
    sendBtn.classList.toggle("ready", ready);
  }
  syncQueueSendButton();
}

function renderAttachPreview() {
  const bar = $("chat-attach-preview");
  if (!bar) return;
  const list = state.pendingAttachments || [];
  if (!list.length && state.uploadingCount <= 0) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    autoResizeComposer();
    return;
  }
  bar.classList.remove("hidden");
  bar.innerHTML = "";
  list.forEach((att, idx) => {
    const kb = Math.max(1, Math.round((att.size_bytes || 0) / 1024));
    const chip = document.createElement("div");
    chip.className = "attach-chip";
    chip.innerHTML = `
      ${att.kind === "image" ? `<img src="${att.url}" alt="attachment" />` : `<span>📄</span>`}
      <span><strong>${escapeHtml(att.filename)}</strong> <span class="muted small">(${kb} KB)</span></span>
      <button class="btn-ghost small rm-att-btn" title="Remove">✕</button>
    `;
    chip.querySelector(".rm-att-btn").onclick = () => {
      state.pendingAttachments.splice(idx, 1);
      renderAttachPreview();
    };
    bar.appendChild(chip);
  });
  if (state.uploadingCount > 0) {
    const up = document.createElement("div");
    up.className = "attach-chip";
    up.textContent = `⏳ Uploading ${state.uploadingCount} file(s)…`;
    bar.appendChild(up);
  }
  autoResizeComposer();
}

function clearPendingAttachment() {
  state.pendingAttachments = [];
  if ($("chat-file-input")) $("chat-file-input").value = "";
  renderAttachPreview();
}

async function uploadChatAttachments(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length) return;
  state.uploadingCount += files.length;
  renderAttachPreview();
  for (const file of files) {
    const fd = new FormData();
    fd.append("file", file, file.name || `upload_${Date.now()}.png`);
    try {
      const res = await api("/api/upload", { method: "POST", body: fd });
      state.pendingAttachments.push(res);
    } catch (e) {
      uiToast(`Upload error (${file.name || "file"}): ${e.message}`, "error");
    } finally {
      state.uploadingCount = Math.max(0, state.uploadingCount - 1);
      renderAttachPreview();
    }
  }
  $("chat-input")?.focus();
}

/* ── Live Context Window Meter & /compact ────────────────────── */

async function loadContextStats() {
  const pid = state.activePersonaId || "age";
  const sid = pid === "age" ? getActiveSessionId("age") : null;
  const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
  try {
    const stats = await api(`/api/personas/${pid}/context${q}`);
    renderContextMeter(stats);
  } catch (_) {}
}

function renderContextMeter(stats) {
  if (!stats) return;
  state.contextStats = stats;
  const pct = Math.max(0, Math.min(100, Number(stats.used_pct || 0)));
  const ring = $("ctx-ring-fill");
  const bar = $("ctx-bar-fill");
  const level = pct >= 85 ? "danger" : pct >= 65 ? "warn" : "";
  if (ring) {
    const circ = 47.12;
    ring.setAttribute("stroke-dashoffset", (circ * (1 - pct / 100)).toFixed(2));
    ring.classList.toggle("warn", level === "warn");
    ring.classList.toggle("danger", level === "danger");
  }
  if (bar) {
    bar.style.width = `${pct}%`;
    bar.classList.toggle("warn", level === "warn");
    bar.classList.toggle("danger", level === "danger");
  }
  if ($("ctx-pct-label")) $("ctx-pct-label").textContent = `${Math.round(pct)}%`;
  if ($("ctx-model-tag")) $("ctx-model-tag").textContent = stats.model || "";
  if ($("ctx-tokens-label")) {
    $("ctx-tokens-label").textContent = `${Number(stats.used_tokens || 0).toLocaleString()} / ${Number(stats.max_tokens || 16384).toLocaleString()} tokens (${pct}%)`;
  }
  if ($("ctx-sys-tokens")) $("ctx-sys-tokens").textContent = `${Number(stats.system_tokens || 0).toLocaleString()} tok`;
  if ($("ctx-hist-tokens")) $("ctx-hist-tokens").textContent = `${Number(stats.history_tokens || 0).toLocaleString()} tok`;
  if ($("ctx-msg-count")) $("ctx-msg-count").textContent = `${stats.window_messages || 0} / ${stats.max_window_messages || 16} (total ${stats.message_count || 0})`;
}

/* ── Interactive Slash Command Palette (/compact, /clear, /terminal, /browser + one entry per persona) */

const SLASH_BASE_COMMANDS = [
  { cmd: "/compact", desc: "Summarize chat & shrink context window tokens", instant: true },
  { cmd: "/clear", desc: "Save progress to PROJECT.md & clear chat history", instant: true },
  { cmd: "/undo", desc: "Checkpoints: put project files back to before an Agent turn", instant: true },
  { cmd: "/media", desc: "Open Chat Media drawer (Input / Output, filters, drag-to-chat)", instant: true },
  { cmd: "/terminal", desc: "Open interactive project bash Terminal", instant: true },
  { cmd: "/browser", desc: "Open live Chrome Browser (optional: /browser <url>)", instant: false },
];

// Persona switch commands come from the personas actually installed (built-in + the user's private ones)
function slashCommands() {
  const personaCmds = (state.personas || []).map((p) => ({
    cmd: p.command || `/${p.id}`,
    desc: `Switch to ${p.name}${p.pin_protected ? " (PIN protected)" : ""}`,
    instant: true,
  }));
  refreshSkillsCache();
  const skillCmds = (state.skills || []).map((s) => ({
    cmd: `/${s.name}`,
    desc: `🧩 ${s.description}`.slice(0, 140),
    instant: false,
  }));
  return [...SLASH_BASE_COMMANDS, ...personaCmds, ...skillCmds];
}

// Skills (SKILL.md) for the slash menu: refreshed in the background, at most every 15 s
function refreshSkillsCache(force = false) {
  const sid = getActiveSessionId(state.activePersonaId) || "";
  const key = `${state.activePersonaId}|${sid}`;
  const fresh = state.skillsLoadedAt && Date.now() - state.skillsLoadedAt < 15000 && state.skillsKey === key;
  if ((fresh && !force) || state.skillsLoading) return;
  state.skillsLoading = true;
  api(`/api/skills${sid ? `?session_id=${encodeURIComponent(sid)}` : ""}`)
    .then((res) => {
      const changed = JSON.stringify(res.skills || []) !== JSON.stringify(state.skills || []);
      state.skills = res.skills || [];
      state.skillsLoadedAt = Date.now();
      state.skillsKey = key;
      if (changed && !$("slash-menu")?.classList.contains("hidden")) updateSlashMenu();
    })
    .catch(() => {})
    .finally(() => { state.skillsLoading = false; });
}

function hideSlashMenu() {
  $("slash-menu")?.classList.add("hidden");
  state.slashMatches = [];
  state.slashActiveIdx = 0;
}

function updateSlashMenu() {
  const input = $("chat-input");
  const menu = $("slash-menu");
  if (!input || !menu) return;
  const val = input.value;
  const caret = input.selectionStart ?? val.length;
  const before = val.slice(0, caret);
  // Match BOTH leading `/cmd` AND inline `bir tane /bro` right before cursor!
  const m = before.match(/(?:^|\s)(\/[a-z0-9-]*)$/i);
  if (!m) {
    hideSlashMenu();
    return;
  }
  const token = m[1].toLowerCase();
  const isInline = before.trimStart().length > token.length;
  const pool = isInline
    ? SLASH_BASE_COMMANDS.filter((c) => ["/browser", "/terminal", "/media"].includes(c.cmd))
    : slashCommands();
  const matches = pool.filter((c) => c.cmd.startsWith(token));
  if (!matches.length) {
    hideSlashMenu();
    return;
  }
  state.slashMatches = matches;
  state.slashActiveIdx = Math.min(state.slashActiveIdx, matches.length - 1);
  menu.innerHTML = "";
  matches.forEach((item, idx) => {
    const btn = document.createElement("button");
    btn.className = `slash-item ${idx === state.slashActiveIdx ? "active" : ""}`;
    btn.innerHTML = `<span class="slash-cmd">${escapeHtml(item.cmd)}</span><span class="slash-desc">${escapeHtml(item.desc)}</span>`;
    btn.onmousedown = (e) => {
      e.preventDefault();
      applySlashSelection(item, !isInline);
    };
    menu.appendChild(btn);
  });
  menu.classList.remove("hidden");
}

function applySlashSelection(item, runNow = false) {
  const input = $("chat-input");
  if (!input || !item) return;
  hideSlashMenu();
  const val = input.value;
  const caret = input.selectionStart ?? val.length;
  const before = val.slice(0, caret);
  const after = val.slice(caret);
  const isInline = before.trimStart().length > (before.match(/(\/[a-z]*)$/i)?.[1]?.length || 0);
  if (isInline) {
    const replacedBefore = before.replace(/(\/[a-z]*)$/i, `${item.cmd} `);
    input.value = replacedBefore + after;
    autoResizeComposer();
    input.focus();
    input.setSelectionRange(replacedBefore.length, replacedBefore.length);
    return;
  }
  if (runNow && item.instant) {
    input.value = item.cmd;
    autoResizeComposer();
    sendChatMessage();
  } else {
    input.value = `${item.cmd} `;
    autoResizeComposer();
    input.focus();
  }
}

async function runCompactContext(focusText = "", overrideSid = null) {
  const pid = state.activePersonaId;
  const sid = overrideSid !== null ? overrideSid : (pid === "age" ? getActiveSessionId("age") : null);
  const statusEl = $("ctx-compact-status");
  if (statusEl) statusEl.textContent = `⏳ ${window.t("ctx_compacting")}`;

  // Always show immediate visible working indicator inside the chat stream!
  closeAllPopovers();
  state.streamingMsgEl = null;
  ensureStreamingBubble();
  updateWorkingIndicator(`🗜️ ${window.t("ctx_compacting")}`);
  scrollChatBottom(false);

  try {
    const res = await api(`/api/personas/${pid}/compact`, {
      method: "POST",
      body: { session_id: sid, focus: (focusText || "").trim() },
    });
    clearWorkingBubble();
    if (res.context) renderContextMeter(res.context);
    else await loadContextStats();
    const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
    const msgs = await api(`/api/personas/${pid}/messages${q}`);
    renderChatMessages(msgs);
    if (!res.compacted) {
      appendChatMessage({
        sender_role: "assistant",
        content: `### 🗜️ Context Compact\n\n- ${res.reason || "Too few messages to compact yet."}`,
        created_at: new Date().toISOString(),
        meta: { compacted: true },
      });
      scrollChatBottom(false);
    }
    if (statusEl) {
      statusEl.textContent = res.compacted
        ? `✅ Compacted: ~${res.before_tokens} → ~${res.after_tokens} tok (saved ~${res.saved_tokens})`
        : `ℹ️ ${res.reason || "Nothing to compact yet."}`;
      setTimeout(() => { if (statusEl) statusEl.textContent = ""; }, 4000);
    }
    if ($("ctx-compact-focus")) $("ctx-compact-focus").value = "";
    if (pid === "age") loadPersonaSessions("age");
  } catch (e) {
    clearWorkingBubble();
    appendChatMessage({ sender_role: "assistant", content: `### ❌ Compact Error\n\n\`${e.message}\`` });
    if (statusEl) statusEl.textContent = `❌ ${e.message}`;
  }
}

async function runClearWithMemory(skipConfirm = false) {
  const pid = state.activePersonaId;
  const sid = pid === "age" ? getActiveSessionId("age") : null;
  if (!skipConfirm) {
    const msg = pid === "age" ? window.t("confirm_clear_project") : window.t("confirm_clear_chat");
    if (!(await uiConfirm(msg, { title: "/clear", icon: "🧹", confirmText: "Clear" }))) return;
  }
  const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
  try {
    const res = await api(`/api/personas/${pid}/clear${q}`, { method: "POST" });
    renderChatMessages([]);
    if (res.deleted > 0) {
      const mdLine = res.project_md_path
        ? `\n- Updated **\`${res.project_md_path}\`** so the Agent keeps all core project context.`
        : "";
      appendChatMessage({
        sender_role: "assistant",
        content: `### 🧹 Context Cleared\n\n- Cleared **${res.deleted}** messages.${mdLine}`,
        created_at: new Date().toISOString(),
        meta: { compacted: true },
      });
    }
    if (res.context) renderContextMeter(res.context);
    else loadContextStats();
    if (pid === "age") loadPersonaSessions("age");
    $("chat-input")?.focus();
  } catch (e) {
    appendChatMessage({ sender_role: "assistant", content: `### ❌ Clear Error\n\n\`${e.message}\`` });
  }
}

async function sendChatMessage(sttLang = null) {
  hideSlashMenu();
  const validSttLang = typeof sttLang === "string" ? sttLang : null;
  const input = $("chat-input");
  const text = input.value.trim();
  const atts = [...(state.pendingAttachments || [])];
  const hasAtts = atts.length > 0;
  if (!text && !hasAtts) return;
  if (state.isChatBusy) {
    enqueueChatMessage(text, atts, validSttLang);
    return;
  }
  if (text) pushChatPromptHistory(text);

  const low = text.toLowerCase();
  if ((low === "/clear" || low === "/reset") && !hasAtts) {
    input.value = "";
    autoResizeComposer();
    return runClearWithMemory(true);
  }
  if (["/undo", "/geri", "/geri-al"].includes(low) && !hasAtts) {
    input.value = "";
    autoResizeComposer();
    return openCheckpointsDialog(state.activePersonaId, getActiveSessionId(state.activePersonaId));
  }
  if ((low === "/compact" || low.startsWith("/compact ")) && !hasAtts) {
    const focus = text.slice(8).trim();
    input.value = "";
    autoResizeComposer();
    return runCompactContext(focus);
  }
  if (low === "/media" && !hasAtts) {
    input.value = "";
    autoResizeComposer();
    setLogsPanelOpen(true, "media");
    return;
  }
  if (low === "/terminal" && !hasAtts) {
    input.value = "";
    autoResizeComposer();
    setLogsPanelOpen(true, "terminal");
    return;
  }
  if ((low === "/browser" || low.startsWith("/browser ")) && !hasAtts) {
    const rest = text.slice(8).trim();
    setLogsPanelOpen(true, "browser");
    if (!rest) {
      input.value = "";
      autoResizeComposer();
      return;
    }
    // Only navigate programmatically if the user gave a direct URL/domain (no spaces);
    // natural-language tasks like `/browser suan ki yapay zeka haberlerini bul` go to the LLM Agent!
    const looksLikeDirectUrl = !/\s/.test(rest) && (/^(https?:\/\/|about:|localhost)/i.test(rest) || /\.[a-z]{2,}(\/|$)/i.test(rest));
    if (looksLikeDirectUrl) {
      input.value = "";
      autoResizeComposer();
      navigateBrowser(rest);
      return;
    }
    // Rewrite cleanly as a live browser agent instruction and continue into sendChatMessage flow!
    input.value = `[Canlı Tarayıcı Görevi] ${rest}`;
    autoResizeComposer();
    return sendChatMessage(validSttLang);
  }
  // Inline `/browser`, `/terminal`, `/media` anywhere inside a natural sentence (e.g. `bir tane /browser aç ...`)
  if (!hasAtts && /(?:^|\s)\/browser(?:\s|$)/i.test(text) && !low.startsWith("/browser")) {
    setLogsPanelOpen(true, "browser");
  } else if (!hasAtts && /(?:^|\s)\/terminal(?:\s|$)/i.test(text) && !low.startsWith("/terminal")) {
    setLogsPanelOpen(true, "terminal");
  } else if (!hasAtts && /(?:^|\s)\/media(?:\s|$)/i.test(text) && !low.startsWith("/media")) {
    setLogsPanelOpen(true, "media");
  }

  const cmdMatch = low.match(/^\/(ass|age|par|sex)(?:\s+([\s\S]+))?$/);
  if (cmdMatch && !hasAtts) {
    const targetPid = cmdMatch[1];
    const rest = (cmdMatch[2] || "").trim();
    input.value = "";
    autoResizeComposer();
    await selectPersona(targetPid);
    if (!rest) return;
    input.value = rest;
    autoResizeComposer();
    return sendChatMessage(validSttLang);
  }

  input.value = "";
  autoResizeComposer();
  const imgAtts = atts.filter((a) => a.kind === "image");
  const fileAtts = atts.filter((a) => a.kind !== "image");
  const displayText = text || (
    imgAtts.length > 1 ? `Inspect these ${imgAtts.length} images.` :
    imgAtts.length === 1 ? "Inspect this image." :
    `Inspect attached file(s): ${fileAtts.map((f) => f.filename).join(", ")}`
  );
  appendChatMessage({
    sender_role: "user",
    content: displayText,
    attachment_url: atts.length === 1 ? atts[0].url : null,
    attachment_kind: atts.length === 1 ? atts[0].kind : null,
    attachment_name: atts.length === 1 ? atts[0].filename : null,
    meta: atts.length > 1 ? { attachments: atts.map((a) => ({ url: a.url, kind: a.kind, name: a.filename })) } : {},
  });
  clearPendingAttachment();
  scrollChatBottom(false);
  rebuildTurnMinimap();
  rebuildChatMediaRail();

  const wantsVoice = $("voice-reply-toggle").checked;
  const ttsEngine = $("global-tts-engine")?.value || "auto";
  const lang = $("global-language")?.value || "auto";
  const imagePath = imgAtts[0]?.path || null;
  const imagePaths = imgAtts.map((a) => a.path);
  const filePath = fileAtts[0]?.path || null;
  const filePaths = fileAtts.map((a) => ({ path: a.path, name: a.filename }));
  const fileName = fileAtts[0]?.filename || null;
  const sessionId = state.activePersonaId === "age" ? getActiveSessionId("age") : null;

  const reqId = `req_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
  if (state.activePersonaId === "age" && sessionId) {
    const effM = getActiveChatModelConfig();
    state.runningSessions[sessionId] = {
      req_id: reqId,
      session_id: sessionId,
      model: effM.model || "",
      backend: effM.backend || "ollama",
      phase: "working",
      tool: "",
      isCoding: false,
      started_at_ms: Date.now(),
    };
    renderProjectsTree();
    updateWindowTitleBadges();
  }
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    state.streamingMsgEl = null;
    ensureStreamingBubble();
    setChatBusy(true, reqId);
    scrollChatBottom(false);
    state.ws.send(JSON.stringify({
      action: "chat",
      req_id: reqId,
      persona_id: state.activePersonaId,
      session_id: sessionId,
      text: displayText,
      wants_voice: false,
      tts_engine: ttsEngine,
      lang,
      stt_lang: validSttLang,
      image_path: imagePath,
      image_paths: imagePaths,
      file_path: filePath,
      file_paths: filePaths,
      file_name: fileName,
      effort: state.effort,
      permission_mode: state.permissionMode,
      harness_mode: state.harnessMode,
    }));
  } else {
    state.streamingMsgEl = null;
    ensureStreamingBubble();
    setChatBusy(true, reqId);
    state.restAbortCtrl = new AbortController();
    try {
      const res = await api(`/api/personas/${state.activePersonaId}/chat`, {
        method: "POST",
        signal: state.restAbortCtrl.signal,
        body: {
          text: displayText,
          session_id: sessionId,
          wants_voice: wantsVoice,
          tts_engine: ttsEngine,
          lang,
          stt_lang: validSttLang,
          image_path: imagePath,
          image_paths: imagePaths,
          file_path: filePath,
          file_paths: filePaths,
          file_name: fileName,
          effort: state.effort,
          permission_mode: state.permissionMode,
          harness_mode: state.harnessMode,
        },
      });
      state.restAbortCtrl = null;
      if (res.user_message_id && state.lastUserTurnEl) state.lastUserTurnEl.dataset.messageId = res.user_message_id;
      clearWorkingBubble();
      appendChatMessage({
        id: res.message_id,
        sender_role: "assistant",
        content: res.text,
        attachment_url: res.attachment_url,
        attachment_kind: res.kind,
        created_at: res.created_at || new Date().toISOString(),
        meta: {
          tool_count: res.tool_count || 0,
          tools_summary: res.tools_summary || "",
          thinking: res.thinking || "",
          steps: res.steps || [],
        },
      });
      if (res.context) renderContextMeter(res.context);
      else loadContextStats();
    } catch (e) {
      state.restAbortCtrl = null;
      clearWorkingBubble();
      if (e.name === "AbortError") {
        appendChatMessage({ sender_role: "assistant", content: "⏹ **Stopped** — generation was cancelled." });
      } else {
        appendChatMessage({ sender_role: "assistant", content: `### ❌ Error\n\n\`${e.message}\`` });
      }
    }
    scrollChatBottom(false);
    rebuildTurnMinimap();
  }
}

/* ── Isolated Facts Drawer ───────────────────────────────────── */

async function toggleFactsDrawer() {
  const d = $("facts-drawer");
  if (!d.classList.contains("hidden")) { d.classList.add("hidden"); return; }
  d.classList.remove("hidden");
  await loadFactsForActivePersona();
}

async function loadFactsForActivePersona() {
  const facts = await api(`/api/personas/${state.activePersonaId}/facts`);
  const badge = $("facts-count-badge");
  if (badge) {
    badge.textContent = String(facts.length);
    badge.classList.toggle("hidden", facts.length === 0);
  }
  const list = $("facts-list");
  if (!list) return;
  list.innerHTML = "";
  if (!facts.length) {
    list.innerHTML = `<div class="muted small">${escapeHtml(window.t("facts_empty"))}</div>`;
    return;
  }
  for (const f of facts) {
    const row = document.createElement("div");
    row.className = "fact-item";
    row.innerHTML = `<span><strong>[${escapeHtml(f.category)}]</strong> ${escapeHtml(f.content)}</span>`;
    const del = document.createElement("button");
    del.className = "btn-ghost small";
    del.textContent = "🗑️";
    del.onclick = async () => { await api(`/api/facts/${f.id}`, { method: "DELETE" }); loadFactsForActivePersona(); };
    row.appendChild(del);
    list.appendChild(row);
  }
}

/* ── Contacts & Live Inbox (Sidebar + Full View) ─────────────── */

async function loadContacts() {
  state.contacts = await api("/api/contacts");
  if (!state.contactGroups) loadContactGroups();
  if (!state.scheduledTasks) refreshScheduledTasksCache();
  renderSidebarContacts();
  renderContactsList();
  if (state.selectedContactId) {
    const still = state.contacts.find((c) => c.id === state.selectedContactId);
    if (still) renderContactDetail(still, false);
  }
}

async function refreshScheduledTasksCache() {
  try {
    const res = await api("/api/schedules");
    state.scheduledTasks = res.tasks || [];
    state.scheduleChannels = res.channels || {};
  } catch (_) {
    return;
  }
  renderSidebarContacts();
  renderSidebarActions();
  renderContactsList();
  refreshOpenContactTimedPanel();
  if (typeof state._qaRefreshTimed === "function") state._qaRefreshTimed();
}

function contactTimedMessages(cid) {
  return (state.scheduledTasks || []).filter(
    (t) => Array.isArray(t.target_ids) && t.target_ids.includes(cid)
  );
}

function contactsTimedMessages(ids) {
  const set = new Set(ids || []);
  return (state.scheduledTasks || []).filter(
    (t) => Array.isArray(t.target_ids) && t.target_ids.some((id) => set.has(id))
  );
}

function renderSidebarActions() {
  const list = $("sidebar-actions-list");
  if (!list) return;
  const tasks = [...(state.scheduledTasks || [])].sort((a, b) => (b.enabled ? 1 : 0) - (a.enabled ? 1 : 0));
  const activeCount = tasks.filter((t) => t.enabled).length;
  const badge = $("sidebar-actions-badge");
  if (badge) {
    badge.textContent = String(activeCount);
    badge.classList.toggle("hidden", activeCount === 0);
  }
  list.innerHTML = "";
  if (!tasks.length) {
    const empty = document.createElement("button");
    empty.type = "button";
    empty.className = "sb-contact-row";
    empty.innerHTML = `<span class="muted small">${escapeHtml(window.t("nav_actions_empty"))} →</span>`;
    empty.onclick = () => { switchView("settings"); switchSettingsTab("schedules"); };
    list.appendChild(empty);
    return;
  }
  for (const t of tasks.slice(0, 6)) {
    const isContact = Array.isArray(t.target_ids) && t.target_ids.length > 0;
    const isAi = t.mode === "ai" || t.persona_id !== "msg";
    const row = document.createElement("div");
    row.className = `sb-action-row ${t.enabled ? "" : "paused"}`;
    row.title = `${t.name} · ${t.schedule_text || t.schedule}\n${t.prompt || ""}`;
    row.innerHTML = `
      <span class="sb-action-main">
        <span class="sb-action-title">
          <span class="sb-action-dot ${t.enabled ? "on" : "off"}"></span>
          <span class="sb-action-ico">${isAi ? "🤖" : "⏰"}</span>
          <span class="sb-action-name"></span>
        </span>
        <span class="sb-action-sub muted small"></span>
      </span>
      <span class="sb-action-btns"></span>`;
    const cleanName = String(t.name || "").replace(/^(?:✉️|🤖)\s*/, "");
    row.querySelector(".sb-action-name").textContent = cleanName || t.name;
    row.querySelector(".sb-action-sub").textContent = `${t.schedule_text || t.schedule} · ${(t.prompt || "").slice(0, 40)}`;
    const btns = row.querySelector(".sb-action-btns");
    const mk = (txt, tip, fn, cls = "sb-act-btn") => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = cls;
      b.textContent = txt;
      b.title = tip;
      b.onclick = async (e) => {
        e.stopPropagation();
        b.disabled = true;
        try { await fn(); await refreshScheduledTasksCache(); }
        catch (err) { uiToast(err.message || String(err), "error", 5000); }
        b.disabled = false;
      };
      btns.appendChild(b);
    };
    mk(
      t.enabled ? "⏸" : "▶",
      t.enabled ? window.t("sch_pause") : window.t("sch_resume"),
      () => api(`/api/schedules/${encodeURIComponent(t.id)}`, { method: "PATCH", body: { enabled: !t.enabled } }),
    );
    if (isContact) {
      mk("✎", window.t("ct_timed_edit"), () => openEditTimedMessageModal(t));
    }
    mk("🗑", window.t("sch_delete"), async () => {
      if (!(await uiConfirm(window.t("sch_delete_confirm").replace("{name}", t.name), { title: window.t("sch_delete"), danger: true, icon: "⏰" }))) return;
      await api(`/api/schedules/${encodeURIComponent(t.id)}`, { method: "DELETE" });
    }, "sb-act-btn danger");
    row.onclick = async () => {
      if (isContact && t.target_ids[0]) {
        switchView("inbox");
        await selectContact(t.target_ids[0]);
      } else {
        switchView("settings");
        switchSettingsTab("schedules");
      }
    };
    list.appendChild(row);
  }
  const allBtn = document.createElement("button");
  allBtn.type = "button";
  allBtn.className = "sb-contact-row sb-contact-all";
  allBtn.innerHTML = `<span class="muted small">${escapeHtml(window.t("nav_actions_all").replace("{n}", tasks.length))} →</span>`;
  allBtn.onclick = () => { switchView("settings"); switchSettingsTab("schedules"); };
  list.appendChild(allBtn);
}

function _tickHtml(status) {
  if (status === "read") return `<span class="ib-tick read" title="${escapeHtml(window.t("ct_status_read"))}">✓✓</span>`;
  if (status === "delivered") return `<span class="ib-tick delivered" title="${escapeHtml(window.t("ct_status_delivered"))}">✓✓</span>`;
  if (status === "sent") return `<span class="ib-tick sent" title="${escapeHtml(window.t("ct_status_sent"))}">✓</span>`;
  return "";
}

function applyContactReceiptEvent(data) {
  const cid = data?.contact_id;
  const ids = new Set(data?.message_ids || []);
  const status = data?.status || "";
  if (!cid || !ids.size || !status) return;
  if (state.selectedContactId !== cid) return;
  const list = $("inbox-msgs");
  if (!list) return;
  for (const id of ids) {
    const el = list.querySelector(`.ib-msg[data-msg-id="${CSS.escape(id)}"] .ib-tick`);
    if (el) {
      el.className = `ib-tick ${status}`;
      el.textContent = status === "sent" ? "✓" : "✓✓";
      el.title = window.t(`ct_status_${status}`);
    }
  }
}

function applyContactTypingEvent(data) {
  const cid = data?.contact_id;
  if (!cid) return;
  if (!state.contactTyping) state.contactTyping = {};
  if (!state._typingTimers) state._typingTimers = {};
  clearTimeout(state._typingTimers[cid]);
  const isTyping = Boolean(data?.typing);
  if (isTyping) {
    state.contactTyping[cid] = true;
    state._typingTimers[cid] = setTimeout(() => {
      delete state.contactTyping[cid];
      _syncContactTypingUI(cid);
    }, 15000);
  } else {
    delete state.contactTyping[cid];
  }
  _syncContactTypingUI(cid);
}

function _syncContactTypingUI(cid) {
  const isTyping = Boolean(state.contactTyping?.[cid]);
  if (state.selectedContactId === cid) {
    const hdr = $("cd-typing");
    if (hdr) {
      hdr.textContent = isTyping ? `· ${window.t("ct_typing")}` : "";
      hdr.classList.toggle("hidden", !isTyping);
    }
    const row = $("ib-typing-row");
    if (row) {
      row.classList.toggle("hidden", !isTyping);
      const lbl = row.querySelector(".ib-typing-label");
      if (lbl) lbl.textContent = window.t("ct_typing");
      if (isTyping) {
        const list = $("inbox-msgs");
        if (list && list.scrollHeight - list.scrollTop - list.clientHeight < 180) {
          list.scrollTop = list.scrollHeight;
        }
      }
    }
  }
  if (state.activeView === "inbox") renderContactsList();
}

/* ── Contacts: shared helpers ── */

const CT_CHANNELS = ["signal", "whatsapp", "telegram"];
const CT_CHANNEL_LABEL = { signal: "Signal", whatsapp: "WhatsApp", telegram: "Telegram" };
const CT_CHANNEL_SVG = {
  signal: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="12" fill="#3a76f0"/><path d="M12 5.7c-3.6 0-6.4 2.6-6.4 5.8 0 1.3.45 2.5 1.2 3.4l-.65 2.7 2.75-.95c.9.5 2 .78 3.1.78 3.6 0 6.4-2.6 6.4-5.9S15.6 5.7 12 5.7z" fill="#fff"/></svg>',
  whatsapp: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="12" fill="#25d366"/><path d="M9.4 7.3c-.2-.4-.4-.4-.6-.4h-.5c-.2 0-.5.1-.7.3-.3.3-.9.9-.9 2.2s.9 2.5 1.1 2.7c.1.2 1.8 2.9 4.5 4 2.2.9 2.7.7 3.2.7.5-.1 1.5-.6 1.7-1.2.2-.6.2-1.1.2-1.2-.1-.1-.2-.2-.5-.3l-1.7-.8c-.2-.1-.4-.1-.6.1l-.8 1c-.1.2-.3.2-.5.1-.3-.1-1.1-.4-2-1.3-.8-.7-1.3-1.5-1.4-1.8-.2-.3 0-.4.1-.5l.4-.4c.1-.2.2-.3.3-.5v-.5l-.7-1.7z" fill="#fff"/></svg>',
  telegram: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="12" fill="#2aabee"/><path d="M5.5 11.7l10.8-4.2c.5-.2 1 .1.8.9l-1.85 8.75c-.13.6-.5.75-1 .47l-2.8-2.07-1.35 1.3c-.15.15-.28.28-.57.28l.2-2.88 5.2-4.7c.23-.2-.05-.31-.35-.11l-6.43 4.05-2.77-.87c-.6-.19-.61-.6.13-.9z" fill="#fff"/></svg>',
};
function chIcon(ch, size = 14) {
  const el = document.createElement("span");
  el.className = "ch-ico";
  el.style.width = el.style.height = `${size}px`;
  el.title = CT_CHANNEL_LABEL[ch] || ch;
  el.innerHTML = CT_CHANNEL_SVG[ch] || "";
  return el;
}
// The bare logo shapes in one quiet colour, for rows: a filled coloured circle at this size read as an "online" dot
const CT_CHANNEL_GLYPH = {
  signal: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 3.2c-4.9 0-8.8 3.5-8.8 7.9 0 1.75.62 3.37 1.68 4.68L3.8 20.3l4.55-1.5c1.08.5 2.3.78 3.65.78 4.9 0 8.8-3.6 8.8-8.4 0-4.4-3.9-7.98-8.8-7.98z"/></svg>',
  whatsapp: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" d="M12 3.4a8.6 8.6 0 0 0-7.4 13l-1.1 4.2 4.3-1.1A8.6 8.6 0 1 0 12 3.4z"/><path fill="currentColor" d="M9.5 7.9c-.17-.38-.35-.39-.52-.4h-.44c-.15 0-.4.06-.61.29-.21.23-.8.78-.8 1.9s.82 2.2.93 2.36c.12.15 1.58 2.53 3.9 3.44 1.93.76 2.32.61 2.74.57.42-.04 1.36-.56 1.55-1.1.19-.53.19-.99.13-1.09-.06-.1-.21-.15-.44-.27l-1.5-.74c-.21-.08-.36-.11-.51.12l-.71.88c-.13.15-.26.17-.49.06-.23-.12-.96-.35-1.83-1.13-.68-.6-1.13-1.35-1.27-1.58-.13-.23 0-.35.1-.46l.35-.4c.11-.14.15-.23.23-.39.07-.15.04-.29-.02-.4l-.69-1.66z"/></svg>',
  telegram: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M3.4 11.3l15.9-6.2c.74-.28 1.38.17 1.14 1.3l-2.7 12.8c-.2.9-.74 1.12-1.5.7l-4.1-3.03-1.98 1.9c-.22.22-.4.4-.83.4l.3-4.2 7.62-6.9c.33-.3-.07-.46-.51-.17l-9.42 5.93-4.06-1.27c-.88-.27-.9-.88.18-1.3z"/></svg>',
};
function chGlyphs(c) {
  const wrap = document.createElement("span");
  wrap.className = "ch-glyphs";
  const chans = _ctChannels(c);
  wrap.title = chans.map((ch) => CT_CHANNEL_LABEL[ch] || ch).join(" · ");
  for (const ch of chans) {
    const g = document.createElement("span");
    g.className = `ch-glyph ch-glyph-${ch}`;
    g.innerHTML = CT_CHANNEL_GLYPH[ch] || "";
    wrap.appendChild(g);
  }
  return wrap;
}
function chIcons(c, size = 14) {
  const wrap = document.createElement("span");
  wrap.className = "ch-icons";
  for (const ch of _ctChannels(c)) wrap.appendChild(chIcon(ch, size));
  return wrap;
}

function _ctChannels(c) { return [...new Set((c.identities || []).map((i) => i.channel))]; }
function _ctLastTs(c) { return Math.max(c.last_message_at || 0, (c.last && c.last.ts) || 0); }
// Like Signal: the people you talked to most recently first; people you never wrote with after them, newest added first
function _ctSorted(list) {
  return [...list].sort((a, b) => {
    const ta = _ctLastTs(a), tb = _ctLastTs(b);
    if (ta || tb) return tb - ta;
    return (Date.parse(b.created_at || "") || 0) - (Date.parse(a.created_at || "") || 0);
  });
}
function _ctHue(name) { let h = 0; for (const ch of name || "?") h = (h * 31 + ch.codePointAt(0)) % 360; return h; }
function _ctInitials(name) {
  const parts = (name || "?").trim().split(/\s+/).filter(Boolean);
  return ((parts[0] || "?").charAt(0) + (parts.length > 1 ? parts[parts.length - 1].charAt(0) : "")).toUpperCase();
}
// Avatar: the Signal photo when there is one, otherwise coloured initials (a photo that fails is not asked again)
const _ctNoPhoto = new Set();
function ctAvatar(c, size = 36) {
  const el = document.createElement("span");
  el.className = "ct-avatar";
  el.style.width = el.style.height = `${size}px`;
  el.style.fontSize = `${Math.round(size * 0.38)}px`;
  el.style.background = `hsl(${_ctHue(c.name)} 42% 32%)`;
  el.textContent = _ctInitials(c.name);
  if (_ctChannels(c).includes("signal") && !_ctNoPhoto.has(c.id)) {
    // In the page from the start (over the initials, invisible until it arrives) so the browser only asks for the
    // photos that are on screen, not for all contacts at once
    const img = document.createElement("img");
    img.alt = "";
    img.loading = "lazy";
    img.decoding = "async";
    img.className = "ct-avatar-img";
    img.onload = () => img.classList.add("ready");
    img.onerror = () => { _ctNoPhoto.add(c.id); img.remove(); };
    img.src = `/api/contacts/${encodeURIComponent(c.id)}/avatar`;
    el.appendChild(img);
  }
  return el;
}
function ctTime(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const now = new Date();
  const lang = (window.getUiLang && window.getUiLang()) || undefined;
  const startOfDay = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOfDay(now) - startOfDay(d)) / 86400000);
  if (days <= 0) return d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" });
  if (days === 1) return window.t("ct_yesterday");
  if (days < 7) return d.toLocaleDateString(lang, { weekday: "short" });
  return d.toLocaleDateString(lang, { day: "2-digit", month: "2-digit", year: "2-digit" });
}
function ctPreview(c) {
  const l = c.last;
  if (!l) return window.t("ct_no_messages");
  const media = { image: "📷 ", audio: "🎤 ", video: "🎬 ", file: "📎 " }[l.kind] || "";
  let text = (l.text || "").replace(/\s+/g, " ").trim();
  if (text === "(medya)") text = "";
  const who = l.role === "owner" ? `${window.t("ct_you")}: ` : l.role === "agent" ? "🤖 " : "";
  return `${who}${media}${text || (media ? window.t("ct_media") : "")}`;
}
function ctModeBadge(c) {
  if (c.reply_mode === "draft") return `<span class="ct-mode draft" title="${escapeHtml(window.t("mode_help_draft"))}">📝</span>`;
  if (c.reply_mode === "auto") return `<span class="ct-mode auto" title="${escapeHtml(window.t("mode_help_auto"))}">✅</span>`;
  return "";
}

async function deleteContact(c) {
  const ok = await uiConfirm(window.t("ct_delete_confirm").replace("{name}", c.name), {
    title: window.t("ct_delete"), danger: true, confirmText: window.t("ct_delete"), icon: "🗑",
  });
  if (!ok) return;
  try {
    await api(`/api/contacts/${encodeURIComponent(c.id)}`, { method: "DELETE" });
  } catch (err) {
    uiToast(err.message || String(err), "error", 5000);
    return;
  }
  if (state.selectedContactId === c.id) {
    state.selectedContactId = null;
    $("contact-detail").innerHTML = `<div class="empty-state">${escapeHtml(window.t("inbox_select_contact"))}</div>`;
  }
  await loadContacts();
  uiToast(window.t("ct_deleted").replace("{name}", c.name), "info", 3000);
}

function ctMenu(anchor, c) {
  document.querySelectorAll(".ct-menu").forEach((m) => m.remove());
  const menu = document.createElement("div");
  menu.className = "ct-menu";
  const items = [
    ["⚡", window.t("qa_title_short"), () => openPeopleActions([c.id], null, "task")],
    ["⏰", window.t("qa_timed"), () => openPeopleActions([c.id], null, "timed")],
    ["✉️", window.t("qa_send_now_short"), () => openPeopleActions([c.id], null, "msg")],
    ["☑", window.t("sel_mode"), () => {
      if (state.activeView !== "inbox") switchView("inbox");
      state.ctSelecting = true;
      (state.ctSelected || (state.ctSelected = new Set())).add(c.id);
      renderContactsList();
    }],
    ["🧹", window.t("ct_clear_notes"), async () => { await api(`/api/contacts/${encodeURIComponent(c.id)}/profile`, { method: "DELETE" }); loadContacts(); }],
    ["🗑", window.t("ct_delete"), () => deleteContact(c), "danger"],
  ];
  for (const [icon, label, fn, cls] of items) {
    const b = document.createElement("button");
    b.className = `ct-menu-item ${cls || ""}`;
    b.textContent = `${icon}  ${label}`;
    b.onclick = (e) => { e.stopPropagation(); menu.remove(); fn(); };
    menu.appendChild(b);
  }
  document.body.appendChild(menu);
  const r = anchor.getBoundingClientRect();
  menu.style.top = `${Math.min(r.bottom + 4, window.innerHeight - menu.offsetHeight - 8)}px`;
  menu.style.left = `${Math.max(8, Math.min(r.right - menu.offsetWidth, window.innerWidth - menu.offsetWidth - 8))}px`;
  setTimeout(() => document.addEventListener("click", () => menu.remove(), { once: true }), 0);
}

/* ── Sidebar: one small section per channel, the 3 latest people in each ── */

function renderSidebarContacts() {
  const el = $("sidebar-contacts-list");
  if (!el) return;
  el.innerHTML = "";
  if (!state.contacts.length) {
    const emptyBtn = document.createElement("button");
    emptyBtn.className = "sb-contact-row";
    emptyBtn.innerHTML = `<span class="muted small">${escapeHtml(window.t("no_contacts_short"))} — ${escapeHtml(window.t("open_inbox"))} →</span>`;
    emptyBtn.onclick = () => switchView("inbox");
    el.appendChild(emptyBtn);
    return;
  }
  const PER_CHANNEL = 3;
  for (const ch of CT_CHANNELS) {
    const people = _ctSorted(state.contacts.filter((c) => _ctChannels(c).includes(ch)));
    if (!people.length) continue;
    const head = document.createElement("button");
    head.className = "sb-chan-head";
    head.innerHTML = `<span>${CT_CHANNEL_LABEL[ch]}</span><span class="sb-chan-count">${people.length}</span>`;
    head.prepend(chIcon(ch, 12));
    head.title = window.t("ct_show_all_channel").replace("{ch}", CT_CHANNEL_LABEL[ch]);
    head.onclick = () => { state.contactsFilter = ch; switchView("inbox"); renderContactsList(); };
    el.appendChild(head);
    for (const c of people.slice(0, PER_CHANNEL)) {
      const row = document.createElement("div");
      const isSel = state.activeView === "inbox" && state.selectedContactId === c.id;
      row.className = `sb-contact-row ${isSel ? "active" : ""}`;
      row.setAttribute("role", "button");
      row.tabIndex = 0;
      const left = document.createElement("span");
      left.className = "sb-contact-left";
      left.appendChild(ctAvatar(c, 22));
      const nm = document.createElement("span");
      nm.className = "sb-contact-name";
      nm.textContent = c.name;
      left.appendChild(nm);
      row.appendChild(left);

      const right = document.createElement("span");
      right.className = "sb-contact-right";
      const timed = contactTimedMessages(c.id);
      if (timed.length) {
        const activeCount = timed.filter((t) => t.enabled).length;
        const tb = document.createElement("button");
        tb.type = "button";
        tb.className = `sb-timed-pill ${activeCount ? "active" : "paused"}`;
        tb.textContent = activeCount > 1 ? `⏰${activeCount}` : "⏰";
        tb.title = window.t("ct_timed_badge_tip").replace("{n}", timed.length);
        tb.onclick = (e) => { e.stopPropagation(); openPeopleActions([c.id], null, "timed"); };
        right.appendChild(tb);
      }
      if (c.reply_mode && c.reply_mode !== "off") {
        const dot = document.createElement("span");
        dot.className = `sb-mode-dot ${c.reply_mode}`;
        dot.title = window.t(`mode_help_${c.reply_mode}`);
        right.appendChild(dot);
      }
      const more = document.createElement("button");
      more.type = "button";
      more.className = "sb-contact-more";
      more.textContent = "⋯";
      more.title = window.t("ct_more");
      more.onclick = (e) => { e.stopPropagation(); ctMenu(more, c); };
      right.appendChild(more);
      row.appendChild(right);

      row.onclick = async () => { switchView("inbox"); await selectContact(c.id); };
      row.onkeydown = async (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); switchView("inbox"); await selectContact(c.id); }
      };
      row.oncontextmenu = (e) => { e.preventDefault(); ctMenu(more, c); };
      el.appendChild(row);
    }
  }
  const allBtn = document.createElement("button");
  allBtn.className = "sb-contact-row sb-contact-all";
  allBtn.innerHTML = `<span class="muted small">${escapeHtml(window.t("all_contacts").replace("{n}", state.contacts.length))} →</span>`;
  allBtn.onclick = () => { state.contactsFilter = "all"; switchView("inbox"); renderContactsList(); };
  el.appendChild(allBtn);
}

/* ── Inbox list: compact rows like a messenger, newest first ── */

function renderContactFilter() {
  const bar = $("contacts-filter");
  if (!bar) return;
  const present = CT_CHANNELS.filter((ch) => state.contacts.some((c) => _ctChannels(c).includes(ch)));
  bar.classList.remove("hidden");
  bar.innerHTML = "";
  for (const ch of ["all", ...present]) {
    const n = ch === "all" ? state.contacts.length : state.contacts.filter((c) => _ctChannels(c).includes(ch)).length;
    const b = document.createElement("button");
    b.className = `ct-filter ${(state.contactsFilter || "all") === ch ? "active" : ""}`;
    b.textContent = `${ch === "all" ? window.t("ct_all") : CT_CHANNEL_LABEL[ch]} ${n}`;
    if (ch !== "all") b.prepend(chIcon(ch, 12));
    b.onclick = () => { state.contactsFilter = ch; renderContactsList(); };
    bar.appendChild(b);
  }
  for (const g of state.contactGroups || []) {
    const b = document.createElement("button");
    b.className = `ct-filter group ${state.contactsFilter === `group:${g.id}` ? "active" : ""}`;
    b.textContent = `👥 ${g.name} ${g.members.length}`;
    b.onclick = () => { state.contactsFilter = `group:${g.id}`; renderContactsList(); };
    bar.appendChild(b);
  }
  const add = document.createElement("button");
  add.className = "ct-filter ct-filter-add";
  add.textContent = `+ ${window.t("grp_new")}`;
  add.onclick = async () => {
    const name = await uiPrompt(window.t("grp_new_title"), "", window.t("grp_name_ph"));
    if (!name || !name.trim()) return;
    try {
      const g = await api("/api/contact-groups", { method: "POST", body: { name: name.trim(), add: [...(state.ctSelected || [])] } });
      await loadContactGroups();
      state.contactsFilter = `group:${g.id}`;
      renderContactsList();
      if (!g.members.length) openGroupMembers(g);
    } catch (err) { uiToast(err.message || String(err), "error", 5000); }
  };
  bar.appendChild(add);
}

async function loadContactGroups() {
  try { state.contactGroups = await api("/api/contact-groups"); } catch (_) { state.contactGroups = []; }
  renderContactsList();
}

function renderContactsList() {
  const el = $("contacts-list");
  if (!el) return;
  renderContactFilter();
  el.innerHTML = "";
  if (!state.contacts.length) {
    el.innerHTML = `<div class="muted small" style="padding:12px;">${escapeHtml(window.t("inbox_empty_contacts"))}</div>`;
    return;
  }
  const q = ($("contacts-search")?.value || "").trim().toLocaleLowerCase();
  let f = state.contactsFilter || "all";
  const group = f.startsWith("group:") ? (state.contactGroups || []).find((g) => `group:${g.id}` === f) : null;
  if (f.startsWith("group:") && !group) { f = state.contactsFilter = "all"; }
  let list = f === "all" ? state.contacts
    : group ? state.contacts.filter((c) => group.members.includes(c.id))
    : state.contacts.filter((c) => _ctChannels(c).includes(f));
  renderGroupStrip(group, list);
  if (q) list = list.filter((c) => (c.name || "").toLocaleLowerCase().includes(q) || (c.identities || []).some((i) => (i.external_id || "").includes(q)));
  list = _ctSorted(list);
  if (!list.length) {
    el.innerHTML = `<div class="muted small" style="padding:12px;">${escapeHtml(window.t("contacts_no_match"))}</div>`;
    return;
  }
  const sel = state.ctSelected || (state.ctSelected = new Set());
  for (const c of list) {
    const row = document.createElement("div");
    row.className = `ct-row ${state.selectedContactId === c.id ? "active" : ""} ${state.ctSelecting && sel.has(c.id) ? "checked" : ""}`;
    if (state.ctSelecting) {
      const cb = document.createElement("span");
      cb.className = `ct-check ${sel.has(c.id) ? "on" : ""}`;
      cb.textContent = sel.has(c.id) ? "✓" : "";
      row.appendChild(cb);
    }
    row.appendChild(ctAvatar(c, 40));
    const main = document.createElement("div");
    main.className = "ct-main";
    const timed = contactTimedMessages(c.id);
    const activeTimed = timed.filter((t) => t.enabled).length;
    const timedHtml = timed.length
      ? `<span class="ct-timed-chip ${activeTimed ? "active" : "paused"}" title="${escapeHtml(window.t("ct_timed_badge_tip").replace("{n}", timed.length))}">⏰${timed.length > 1 ? timed.length : ""}</span>`
      : "";
    main.innerHTML = `<div class="ct-top"><span class="ct-name"></span><span class="ct-time"></span></div><div class="ct-bottom"><span class="ct-preview"></span>${timedHtml}${ctModeBadge(c)}<button class="ct-more" title=""></button></div>`;
    main.querySelector(".ct-name").textContent = c.name;
    // Which app(s) the person is on: the bare logo shapes in grey right after the name (a coloured circle at the
    // row's end looked like "online"); not repeated when the list is already filtered to one app
    if (!CT_CHANNELS.includes(f) && _ctChannels(c).length) {
      main.querySelector(".ct-name").after(chGlyphs(c));
    }
    main.querySelector(".ct-time").textContent = ctTime((c.last && c.last.ts) || c.last_message_at);
    const prevEl = main.querySelector(".ct-preview");
    if (state.contactTyping?.[c.id]) {
      prevEl.textContent = window.t("ct_typing");
      prevEl.classList.add("typing");
    } else {
      prevEl.textContent = ctPreview(c);
      prevEl.classList.remove("typing");
    }
    const more = main.querySelector(".ct-more");
    more.textContent = "⋯";
    more.title = window.t("ct_more");
    more.onclick = (e) => { e.stopPropagation(); ctMenu(more, c); };
    row.appendChild(main);
    row.onclick = () => {
      if (state.ctSelecting) {
        if (sel.has(c.id)) sel.delete(c.id); else sel.add(c.id);
        renderContactsList();
        return;
      }
      selectContact(c.id);
    };
    row.oncontextmenu = (e) => { e.preventDefault(); ctMenu(more, c); };
    el.appendChild(row);
  }
  renderSelectBar(list);
}

function renderGroupStrip(group, list) {
  const strip = $("contacts-group-strip");
  if (!strip) return;
  if (!group) { strip.classList.add("hidden"); strip.innerHTML = ""; return; }
  strip.classList.remove("hidden");
  strip.innerHTML = `<span class="grp-title"></span><span class="grp-acts"></span>`;
  strip.querySelector(".grp-title").textContent = `👥 ${group.name} · ${window.t("grp_people").replace("{n}", group.members.length)}`;
  const acts = strip.querySelector(".grp-acts");
  const mk = (label, title, fn) => { const b = document.createElement("button"); b.className = "btn-ghost small"; b.textContent = label; b.title = title; b.onclick = fn; acts.appendChild(b); };
  mk(`+ ${window.t("grp_add_people")}`, window.t("grp_add_people"), () => openGroupMembers(group));
  if (group.members.length) mk(`⚡ ${window.t("qa_title_short")}`, window.t("qa_title_short"), () => openPeopleActions(group.members, group));
  mk("✎", window.t("grp_rename"), async () => {
    const name = await uiPrompt(window.t("grp_rename"), group.name);
    if (!name || !name.trim()) return;
    await api(`/api/contact-groups/${group.id}`, { method: "PATCH", body: { name: name.trim() } });
    loadContactGroups();
  });
  mk("✕", window.t("grp_delete"), async () => {
    if (!(await uiConfirm(window.t("grp_delete_confirm").replace("{name}", group.name), { title: window.t("grp_delete"), danger: true, icon: "👥" }))) return;
    await api(`/api/contact-groups/${group.id}`, { method: "DELETE" });
    state.contactsFilter = "all";
    loadContactGroups();
  });
}

function openGroupMembers(group) {
  document.getElementById("grp-members-modal")?.remove();
  const chosen = new Set(group.members || []);
  const ov = document.createElement("div");
  ov.id = "grp-members-modal";
  ov.className = "overlay";
  ov.innerHTML = `<div class="qa-card grp-card">
      <div class="qa-head"><div><div class="qa-name"></div><div class="qa-sub muted small"></div></div><button class="btn-ghost small qa-x">✕</button></div>
      <input class="grp-search" type="search" autocomplete="off" />
      <div class="grp-list"></div>
      <div class="qa-row"><button class="btn-ghost small grp-cancel"></button><button class="btn-primary small grp-save"></button></div>
    </div>`;
  const card = ov.querySelector(".grp-card");
  card.querySelector(".qa-name").textContent = `👥 ${group.name}`;
  const sub = card.querySelector(".qa-sub");
  const search = card.querySelector(".grp-search");
  search.placeholder = window.t("contacts_search");
  const listEl = card.querySelector(".grp-list");
  const draw = () => {
    sub.textContent = window.t("grp_people").replace("{n}", chosen.size);
    const q = search.value.trim().toLocaleLowerCase();
    listEl.innerHTML = "";
    const people = _ctSorted(state.contacts).filter((c) => !q || c.name.toLocaleLowerCase().includes(q));
    for (const c of people) {
      const row = document.createElement("label");
      row.className = `grp-row ${chosen.has(c.id) ? "on" : ""}`;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = chosen.has(c.id);
      cb.onchange = () => { if (cb.checked) chosen.add(c.id); else chosen.delete(c.id); row.classList.toggle("on", cb.checked); sub.textContent = window.t("grp_people").replace("{n}", chosen.size); };
      row.appendChild(cb);
      row.appendChild(ctAvatar(c, 28));
      const nm = document.createElement("span");
      nm.className = "grp-row-name";
      nm.textContent = c.name;
      row.appendChild(nm);
      row.appendChild(chGlyphs(c));
      listEl.appendChild(row);
    }
  };
  search.oninput = draw;
  draw();
  const close = () => ov.remove();
  card.querySelector(".qa-x").onclick = close;
  const cancel = card.querySelector(".grp-cancel");
  cancel.textContent = window.t("cancel");
  cancel.onclick = close;
  const save = card.querySelector(".grp-save");
  save.textContent = window.t("save");
  save.onclick = async () => {
    const before = new Set(group.members || []);
    const add = [...chosen].filter((id) => !before.has(id));
    const remove = [...before].filter((id) => !chosen.has(id));
    save.disabled = true;
    try {
      if (add.length || remove.length) await api(`/api/contact-groups/${group.id}`, { method: "PATCH", body: { add, remove } });
      close();
      await loadContactGroups();
    } catch (err) { uiToast(err.message || String(err), "error"); save.disabled = false; }
  };
  ov.onclick = (e) => { if (e.target === ov) close(); };
  document.body.appendChild(ov);
  setTimeout(() => search.focus(), 30);
}

function renderSelectBar(list) {
  const bar = $("contacts-select-bar");
  const toggle = $("contacts-select-toggle");
  if (toggle) toggle.classList.toggle("active", !!state.ctSelecting);
  if (!bar) return;
  if (!state.ctSelecting) { bar.classList.add("hidden"); return; }
  const sel = state.ctSelected;
  bar.classList.remove("hidden");
  bar.innerHTML = `<span class="sel-count"></span><span class="sel-acts"></span>`;
  bar.querySelector(".sel-count").textContent = window.t("sel_count").replace("{n}", sel.size);
  const acts = bar.querySelector(".sel-acts");
  const mk = (label, fn, cls = "btn-ghost small") => { const b = document.createElement("button"); b.className = cls; b.textContent = label; b.onclick = fn; acts.appendChild(b); return b; };
  mk(window.t("sel_all"), () => { for (const c of list) sel.add(c.id); renderContactsList(); });
  const go = mk(`⚡ ${window.t("qa_title_short")}`, () => openPeopleActions([...sel]), "btn-primary small");
  go.disabled = !sel.size;
  mk("✕", () => { state.ctSelecting = false; sel.clear(); renderContactsList(); });
}

/* ── Quick actions for one person, a selection or a group ── */

function _assistantIsLocal() {
  // The server always runs the Assistant on a local model (contacts wall), whatever its settings say
  return (state.personas || []).some((x) => x.id === "ass");
}

async function _peopleTask(ids, task) {
  if (!_assistantIsLocal()) { uiToast(window.t("qa_remote_blocked"), "error", 7000); return false; }
  const people = ids.map((id) => state.contacts.find((c) => c.id === id)).filter(Boolean);
  const who = people.map((c) => `${c.name} (${_ctChannels(c).map((ch) => CT_CHANNEL_LABEL[ch]).join(", ")})`).join("; ");
  await selectPersona("ass");
  const input = $("chat-input");
  if (!input) return false;
  input.value = `${task.trim()}\n\n[${window.t("qa_people_label")}: ${who}]`;
  sendChatMessage();
  return true;
}

function _scheduleFrom(form) {
  const rep = form.querySelector(".qa-repeat").value;
  if (rep === "every") {
    const n = Math.max(1, parseInt(form.querySelector(".qa-every-n")?.value || "30", 10) || 1);
    const unit = form.querySelector(".qa-every-u")?.value || "s";
    return `every ${n}${unit}`;
  }
  const time = form.querySelector(".qa-time").value || "10:00";
  const [hh, mm] = time.split(":").map((x) => parseInt(x, 10));
  if (rep === "once") {
    const day = form.querySelector(".qa-date").value;
    if (!day) throw new Error(window.t("qa_pick_date"));
    return `once ${day} ${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
  }
  if (rep === "daily") return `${mm} ${hh} * * *`;
  if (rep === "weekdays") return `${mm} ${hh} * * 1-5`;
  return `${mm} ${hh} * * ${form.querySelector(".qa-weekday").value}`;
}

function _buildScheduleControls(container) {
  const today = new Date();
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  container.innerHTML = `
    <select class="qa-repeat"></select>
    <span class="qa-every-wrap hidden">
      <input class="qa-every-n" type="number" min="15" max="999" value="30" />
      <select class="qa-every-u"></select>
    </span>
    <input class="qa-date" type="date" />
    <select class="qa-weekday hidden"></select>
    <input class="qa-time" type="time" value="10:00" />`;
  const rep = container.querySelector(".qa-repeat");
  for (const [v, k] of [["once", "qa_once"], ["every", "qa_every"], ["daily", "qa_daily"], ["weekdays", "qa_weekdays"], ["weekly", "qa_weekly"]]) rep.add(new Option(window.t(k), v));
  rep.value = "daily";
  const everyWrap = container.querySelector(".qa-every-wrap");
  const everyN = container.querySelector(".qa-every-n");
  const everyU = container.querySelector(".qa-every-u");
  for (const [v, k] of [["s", "qa_unit_s"], ["m", "qa_unit_m"], ["h", "qa_unit_h"]]) everyU.add(new Option(window.t(k), v));
  everyU.value = "s";
  everyU.onchange = () => {
    const minVal = everyU.value === "s" ? 15 : 1;
    everyN.min = String(minVal);
    if ((parseInt(everyN.value, 10) || 0) < minVal) everyN.value = String(minVal);
  };
  const wd = container.querySelector(".qa-weekday");
  const lang = (window.getUiLang && window.getUiLang()) || undefined;
  for (let i = 1; i <= 7; i++) wd.add(new Option(new Date(2024, 0, i).toLocaleDateString(lang, { weekday: "long" }), String(i % 7)));
  const dateIn = container.querySelector(".qa-date");
  const timeIn = container.querySelector(".qa-time");
  dateIn.value = iso(new Date(today.getTime() + 86400000));
  dateIn.min = iso(today);
  const syncWhen = () => {
    const isEvery = rep.value === "every";
    dateIn.classList.toggle("hidden", rep.value !== "once");
    wd.classList.toggle("hidden", rep.value !== "weekly");
    timeIn.classList.toggle("hidden", isEvery);
    everyWrap.classList.toggle("hidden", !isEvery);
  };
  rep.onchange = syncWhen;
  syncWhen();
  return { rep, everyWrap, everyN, everyU, wd, dateIn, timeIn, syncWhen };
}

function _populateScheduleControls(ctrls, sched) {
  const s = String(sched || "").trim();
  const mEvery = s.match(/^every\s+(\d+)\s*([smhd])$/i);
  if (mEvery) {
    ctrls.rep.value = "every";
    const u = mEvery[2].toLowerCase();
    ctrls.everyU.value = u === "d" ? "h" : u;
    ctrls.everyN.value = u === "d" ? String(parseInt(mEvery[1], 10) * 24) : mEvery[1];
    ctrls.everyU.onchange();
    ctrls.syncWhen();
    return;
  }
  const mOnce = s.match(/^once\s+(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})$/i);
  if (mOnce) {
    ctrls.rep.value = "once";
    ctrls.dateIn.min = "";
    ctrls.dateIn.value = mOnce[1];
    ctrls.timeIn.value = mOnce[2];
    ctrls.syncWhen();
    return;
  }
  const parts = s.split(/\s+/);
  if (parts.length === 5 && /^\d+$/.test(parts[0]) && /^\d+$/.test(parts[1])) {
    const hh = String(parseInt(parts[1], 10)).padStart(2, "0");
    const mm = String(parseInt(parts[0], 10)).padStart(2, "0");
    ctrls.timeIn.value = `${hh}:${mm}`;
    if (parts[4] === "*") ctrls.rep.value = "daily";
    else if (parts[4] === "1-5") ctrls.rep.value = "weekdays";
    else if (/^[0-7]$/.test(parts[4])) {
      ctrls.rep.value = "weekly";
      ctrls.wd.value = String(parseInt(parts[4], 10) % 7);
    }
    ctrls.syncWhen();
  }
}

const TIMED_FORMAT_OPTIONS = [
  ["auto", "✨", "qa_fmt_auto"],
  ["news", "📰", "qa_fmt_news"],
  ["weather", "🌤️", "qa_fmt_weather"],
  ["market", "📈", "qa_fmt_market"],
  ["reminder", "🔔", "qa_fmt_reminder"],
  ["summary", "📋", "qa_fmt_summary"],
  ["casual", "💬", "qa_fmt_casual"],
];

function _timedFormatBadge(fmt) {
  const f = (fmt || "auto").toLowerCase();
  const hit = TIMED_FORMAT_OPTIONS.find(([v]) => v === f) || TIMED_FORMAT_OPTIONS[0];
  return `${hit[1]} ${window.t(hit[2])}`;
}

function _buildTimedFormatRow(initialFormat = "auto") {
  const row = document.createElement("div");
  row.className = "qa-row qa-fmt-row";
  const lab = document.createElement("span");
  lab.className = "small muted qa-fmt-label";
  lab.textContent = window.t("qa_fmt_label");
  const sel = document.createElement("select");
  sel.className = "qa-format";
  for (const [val, emo, key] of TIMED_FORMAT_OPTIONS) {
    sel.add(new Option(`${emo} ${window.t(key)}`, val));
  }
  sel.value = TIMED_FORMAT_OPTIONS.some(([v]) => v === initialFormat) ? initialFormat : "auto";
  row.append(lab, sel);
  return { el: row, sel, getFormat: () => sel.value || "auto" };
}

function _buildAllowStopRow(initialChecked = false) {
  const lab = document.createElement("label");
  lab.className = "qa-stop-opt small";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.className = "qa-allow-stop";
  cb.checked = !!initialChecked;
  let userTouched = false;
  cb.addEventListener("change", () => { userTouched = true; });
  const txt = document.createElement("span");
  txt.textContent = window.t("qa_allow_stop_label");
  lab.append(cb, txt);
  return {
    el: lab,
    cb,
    isChecked: () => !!cb.checked,
    setDefault: (val) => { if (!userTouched) cb.checked = !!val; },
  };
}

function _buildTimedModeSeg(initialMode = "static", onChange = null) {
  const wrap = document.createElement("div");
  wrap.className = "qa-mode-toggle";
  let cur = initialMode === "ai" ? "ai" : "static";
  const bStatic = document.createElement("button");
  bStatic.type = "button";
  bStatic.className = `qa-mode-opt ${cur === "static" ? "active" : ""}`;
  bStatic.textContent = `⏰ ${window.t("qa_timed_mode_static")}`;
  const bAi = document.createElement("button");
  bAi.type = "button";
  bAi.className = `qa-mode-opt ${cur === "ai" ? "active" : ""}`;
  bAi.textContent = `🤖 ${window.t("qa_timed_mode_ai")}`;
  const setMode = (m) => {
    cur = m === "ai" ? "ai" : "static";
    bStatic.classList.toggle("active", cur === "static");
    bAi.classList.toggle("active", cur === "ai");
    if (typeof onChange === "function") onChange(cur);
  };
  bStatic.onclick = () => setMode("static");
  bAi.onclick = () => setMode("ai");
  wrap.append(bStatic, bAi);
  return { el: wrap, getMode: () => cur, setMode };
}

function openEditTimedMessageModal(task, onSaved = null) {
  document.getElementById("qa-edit-timed-modal")?.remove();
  const ov = document.createElement("div");
  ov.id = "qa-edit-timed-modal";
  ov.className = "overlay";
  const card = document.createElement("div");
  card.className = "qa-card";
  ov.appendChild(card);

  const head = document.createElement("div");
  head.className = "qa-head";
  const ht = document.createElement("div");
  ht.innerHTML = `<div class="qa-name">⏰ ${escapeHtml(window.t("ct_timed_edit"))}</div><div class="qa-sub muted small"></div>`;
  ht.querySelector(".qa-sub").textContent = (task.targets && task.targets.length) ? task.targets.join(", ") : task.name;
  head.appendChild(ht);
  const x = document.createElement("button");
  x.className = "btn-ghost small qa-x";
  x.textContent = "✕";
  x.onclick = () => ov.remove();
  head.appendChild(x);
  card.appendChild(head);

  const body = document.createElement("div");
  body.className = "qa-body";
  const pane = document.createElement("div");
  pane.className = "qa-pane";
  const initMode = (task.mode === "ai" || task.persona_id !== "msg") ? "ai" : "static";
  pane.innerHTML = `<div class="qa-mode-slot"></div><div class="qa-fmt-slot"></div><div class="small muted qa-help"></div><textarea class="qa-text" rows="3"></textarea><div class="qa-row qa-when"></div><div class="qa-stop-slot"></div><div class="qa-row"><button class="btn-primary small qa-go"></button><button class="btn-ghost small qa-cancel"></button></div>`;
  const helpEl = pane.querySelector(".qa-help");
  const ta = pane.querySelector(".qa-text");
  ta.value = task.prompt || "";
  const fmtCtrl = _buildTimedFormatRow(task.msg_format || "auto");
  pane.querySelector(".qa-fmt-slot").appendChild(fmtCtrl.el);
  const initStop = task.allow_stop !== undefined ? !!task.allow_stop : initMode === "ai";
  const stopCtrl = _buildAllowStopRow(initStop);
  pane.querySelector(".qa-stop-slot").appendChild(stopCtrl.el);
  const syncModeUI = (m, isInit = false) => {
    helpEl.textContent = m === "ai" ? window.t("qa_timed_ai_help") : window.t("qa_timed_help");
    ta.placeholder = m === "ai" ? window.t("qa_timed_ai_ph") : window.t("qa_msg_ph");
    fmtCtrl.el.classList.toggle("hidden", m !== "ai");
    if (!isInit) stopCtrl.setDefault(m === "ai");
  };
  const modeSeg = _buildTimedModeSeg(initMode, (m) => syncModeUI(m, false));
  pane.querySelector(".qa-mode-slot").appendChild(modeSeg.el);
  syncModeUI(initMode, true);
  const ctrls = _buildScheduleControls(pane.querySelector(".qa-when"));
  const syncStopVis = () => stopCtrl.el.classList.toggle("hidden", ctrls.rep.value === "once");
  const origSyncWhen = ctrls.syncWhen;
  ctrls.syncWhen = () => { origSyncWhen(); syncStopVis(); };
  ctrls.rep.onchange = ctrls.syncWhen;
  _populateScheduleControls(ctrls, task.schedule);
  syncStopVis();
  const saveBtn = pane.querySelector(".qa-go");
  saveBtn.textContent = window.t("save");
  const cancelBtn = pane.querySelector(".qa-cancel");
  cancelBtn.textContent = window.t("cancel");
  cancelBtn.onclick = () => ov.remove();

  saveBtn.onclick = async () => {
    const prompt = ta.value.trim();
    if (!prompt) { ta.focus(); return; }
    let schedule;
    try { schedule = _scheduleFrom(pane); } catch (err) { uiToast(err.message, "error", 4000); return; }
    saveBtn.disabled = true;
    try {
      await api(`/api/schedules/${encodeURIComponent(task.id)}`, {
        method: "PATCH",
        body: {
          prompt,
          schedule,
          mode: modeSeg.getMode(),
          msg_format: fmtCtrl.getFormat(),
          allow_stop: ctrls.rep.value !== "once" && stopCtrl.isChecked(),
        },
      });
      uiToast(window.t("ct_timed_saved"), "success", 3000);
      ov.remove();
      await refreshScheduledTasksCache();
      if (typeof onSaved === "function") onSaved();
    } catch (err) {
      uiToast(err.message || String(err), "error", 6000);
    }
    saveBtn.disabled = false;
  };
  body.appendChild(pane);
  card.appendChild(body);
  ov.onclick = (e) => { if (e.target === ov) ov.remove(); };
  document.body.appendChild(ov);
  setTimeout(() => ta.focus(), 30);
}

function _renderTimedMessageList(container, tasks, { onChanged = null } = {}) {
  container.innerHTML = "";
  for (const t of tasks) {
    const row = document.createElement("div");
    row.className = `cd-timed-row ${t.enabled ? "" : "paused"}`;
    const isAi = t.mode === "ai" || t.persona_id !== "msg";
    const isShort = /\b\d+\s*s\b|seconds/i.test(`${t.schedule || ""} ${t.schedule_text || ""}`);
    const stoppedByRecip = !t.enabled && t.last_status === "stopped_by_recipient";
    const nextTxt = t.enabled
      ? `${window.t("ct_timed_next")}: ${_schFmt(t.next_run_ts, isShort)}`
      : (stoppedByRecip ? window.t("ct_timed_stopped_by_recipient") : window.t("ct_timed_paused"));
    const statusLabel = t.enabled
      ? window.t("ct_timed_active")
      : (stoppedByRecip ? `⏹ ${window.t("ct_timed_stopped_by_recipient")}` : window.t("ct_timed_paused"));
    const modeBadge = isAi
      ? `<span class="cd-timed-mode ai">🤖 ${escapeHtml(window.t("ct_timed_badge_ai"))}</span><span class="cd-timed-fmt">${escapeHtml(_timedFormatBadge(t.msg_format))}</span>`
      : `<span class="cd-timed-mode fixed">⏰ ${escapeHtml(window.t("ct_timed_badge_fixed"))}</span>`;
    const stopBadge = t.allow_stop
      ? `<span class="cd-timed-stop-tag" title="${escapeHtml(window.t("qa_allow_stop_label"))}">🛑</span>`
      : "";
    row.innerHTML = `
      <div class="cd-timed-main">
        <div class="cd-timed-top">
          <span class="cd-timed-pill ${t.enabled ? "active" : (stoppedByRecip ? "stopped" : "paused")}">${escapeHtml(statusLabel)}</span>
          ${modeBadge}${stopBadge}
          <span class="cd-timed-when"></span>
          <span class="cd-timed-next muted small"></span>
        </div>
        <div class="cd-timed-msg"></div>
      </div>
      <div class="cd-timed-acts"></div>`;
    row.querySelector(".cd-timed-when").textContent = t.schedule_text || t.schedule;
    row.querySelector(".cd-timed-next").textContent = nextTxt;
    row.querySelector(".cd-timed-msg").textContent = t.prompt || "";
    const acts = row.querySelector(".cd-timed-acts");
    const mkBtn = (label, title, fn, cls = "btn-ghost small") => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = cls;
      b.textContent = label;
      b.title = title;
      b.onclick = async (e) => {
        e.stopPropagation();
        b.disabled = true;
        try {
          await fn();
          await refreshScheduledTasksCache();
          if (typeof onChanged === "function") onChanged();
        } catch (err) {
          uiToast(err.message || String(err), "error", 5000);
        }
        b.disabled = false;
      };
      acts.appendChild(b);
    };
    mkBtn(
      t.enabled ? `⏸ ${window.t("sch_pause")}` : `▶ ${window.t("sch_resume")}`,
      t.enabled ? window.t("sch_pause") : window.t("sch_resume"),
      () => api(`/api/schedules/${encodeURIComponent(t.id)}`, { method: "PATCH", body: { enabled: !t.enabled } }),
    );
    mkBtn(`✎ ${window.t("ct_edit")}`, window.t("ct_timed_edit"), () => openEditTimedMessageModal(t, onChanged));
    mkBtn(
      "🗑",
      window.t("sch_delete"),
      async () => {
        if (!(await uiConfirm(window.t("sch_delete_confirm").replace("{name}", t.name), { title: window.t("sch_delete"), danger: true, icon: "⏰" }))) return;
        await api(`/api/schedules/${encodeURIComponent(t.id)}`, { method: "DELETE" });
      },
      "btn-ghost small danger",
    );
    container.appendChild(row);
  }
}

function openPeopleActions(ids, group = null, initialTab = "task") {
  ids = [...new Set(ids)].filter((id) => state.contacts.some((c) => c.id === id));
  if (!ids.length) { uiToast(window.t("qa_none"), "info", 3000); return; }
  document.getElementById("qa-modal")?.remove();
  state._qaRefreshTimed = null;
  const one = ids.length === 1 ? state.contacts.find((c) => c.id === ids[0]) : null;
  const ov = document.createElement("div");
  ov.id = "qa-modal";
  ov.className = "overlay";
  const closeModal = () => { state._qaRefreshTimed = null; ov.remove(); };
  const card = document.createElement("div");
  card.className = "qa-card";
  ov.appendChild(card);
  const head = document.createElement("div");
  head.className = "qa-head";
  if (one) { head.appendChild(ctAvatar(one, 40)); }
  const ht = document.createElement("div");
  ht.innerHTML = `<div class="qa-name"></div><div class="qa-sub muted small"></div>`;
  ht.querySelector(".qa-name").textContent = one ? one.name : group ? `👥 ${group.name}` : window.t("sel_count").replace("{n}", ids.length);
  ht.querySelector(".qa-sub").textContent = one ? _ctChannels(one).map((ch) => CT_CHANNEL_LABEL[ch]).join(" · ")
    : ids.map((id) => state.contacts.find((c) => c.id === id)?.name).filter(Boolean).slice(0, 6).join(", ") + (ids.length > 6 ? ` +${ids.length - 6}` : "");
  head.appendChild(ht);
  const x = document.createElement("button");
  x.className = "btn-ghost small qa-x";
  x.textContent = "✕";
  x.onclick = closeModal;
  head.appendChild(x);
  card.appendChild(head);

  const tabs = document.createElement("div");
  tabs.className = "qa-tabs";
  const body = document.createElement("div");
  body.className = "qa-body";
  card.appendChild(tabs);
  card.appendChild(body);
  const panes = {};
  const tabMap = {};
  const addTab = (key, label) => {
    const b = document.createElement("button");
    b.className = "qa-tab";
    b.textContent = label;
    b.onclick = () => { tabs.querySelectorAll(".qa-tab").forEach((t) => t.classList.toggle("active", t === b)); Object.entries(panes).forEach(([k, p]) => p.classList.toggle("hidden", k !== key)); };
    tabs.appendChild(b);
    const p = document.createElement("div");
    p.className = "qa-pane hidden";
    body.appendChild(p);
    panes[key] = p;
    tabMap[key] = { b, p };
    return { b, p };
  };

  // Task for the (local) Assistant
  const tTask = addTab("task", `🤖 ${window.t("qa_task")}`);
  tTask.p.innerHTML = `<div class="small muted qa-help"></div><textarea class="qa-text" rows="3"></textarea><div class="qa-chips"></div><div class="qa-row"><button class="btn-primary small qa-go"></button></div>`;
  tTask.p.querySelector(".qa-help").textContent = _assistantIsLocal() ? window.t("qa_task_help") : window.t("qa_remote_blocked");
  const taskText = tTask.p.querySelector(".qa-text");
  taskText.placeholder = window.t("qa_task_ph");
  const chips = one ? ["qa_s_summary", "qa_s_draft", "qa_s_todo", "qa_s_birthday"] : ["qa_s_group_summary", "qa_s_group_invite", "qa_s_group_todo"];
  for (const k of chips) {
    const c = document.createElement("button");
    c.className = "qa-chip";
    c.textContent = window.t(k);
    c.onclick = () => { taskText.value = window.t(k); taskText.focus(); };
    tTask.p.querySelector(".qa-chips").appendChild(c);
  }
  const goTask = tTask.p.querySelector(".qa-go");
  goTask.textContent = window.t("qa_task_go");
  goTask.disabled = !_assistantIsLocal();
  goTask.onclick = async () => {
    if (!taskText.value.trim()) { taskText.focus(); return; }
    if (await _peopleTask(ids, taskText.value)) ov.remove();
  };

  // Message now (to everyone separately)
  const tMsg = addTab("msg", `✉️ ${window.t("qa_msg")}`);
  tMsg.p.innerHTML = `<div class="small muted qa-help"></div><textarea class="qa-text" rows="3"></textarea><div class="qa-row"><button class="btn-primary small qa-go"></button></div>`;
  tMsg.p.querySelector(".qa-help").textContent = one ? window.t("qa_msg_help_one") : window.t("qa_msg_help_many").replace("{n}", ids.length);
  const msgText = tMsg.p.querySelector(".qa-text");
  msgText.placeholder = window.t("qa_msg_ph");
  const goMsg = tMsg.p.querySelector(".qa-go");
  goMsg.textContent = window.t("send");
  goMsg.onclick = async () => {
    const text = msgText.value.trim();
    if (!text) { msgText.focus(); return; }
    if (ids.length > 1 && !(await uiConfirm(window.t("qa_msg_confirm").replace("{n}", ids.length), { title: window.t("qa_msg"), icon: "✉️", confirmText: window.t("send") }))) return;
    goMsg.disabled = true;
    try {
      const r = await api("/api/contacts/bulk-send", { method: "POST", body: { ids, text } });
      if (r.failed && r.failed.length) uiToast(window.t("qa_msg_partial").replace("{sent}", r.sent).replace("{n}", ids.length) + "\n" + r.failed.slice(0, 4).map((f) => `${f.name}: ${f.why}`).join("\n"), "error", 9000);
      else uiToast(window.t("qa_msg_done").replace("{n}", r.sent), "info", 3500);
      if (r.sent) ov.remove();
    } catch (err) { uiToast(err.message || String(err), "error", 6000); }
    goMsg.disabled = false;
  };

  // Timed message (supports both fixed text and AI-generated dynamic messages!)
  const tTime = addTab("timed", `⏰ ${window.t("qa_timed")}`);
  tTime.p.innerHTML = `<div class="qa-mode-slot"></div><div class="qa-fmt-slot"></div><div class="small muted qa-help"></div><textarea class="qa-text" rows="3"></textarea>
    <div class="qa-row qa-when"></div>
    <div class="qa-stop-slot"></div>
    <div class="qa-row"><button class="btn-primary small qa-go"></button></div>
    <div class="qa-timed-existing hidden"><div class="qa-timed-existing-title small muted"></div><div class="qa-timed-existing-list"></div></div>`;
  const tHelp = tTime.p.querySelector(".qa-help");
  const timedText = tTime.p.querySelector(".qa-text");
  const tFmtCtrl = _buildTimedFormatRow("auto");
  tTime.p.querySelector(".qa-fmt-slot").appendChild(tFmtCtrl.el);
  const tStopCtrl = _buildAllowStopRow(false);
  tTime.p.querySelector(".qa-stop-slot").appendChild(tStopCtrl.el);
  const syncTimedModeUI = (m) => {
    tHelp.textContent = m === "ai" ? window.t("qa_timed_ai_help") : window.t("qa_timed_help");
    timedText.placeholder = m === "ai" ? window.t("qa_timed_ai_ph") : window.t("qa_msg_ph");
    tFmtCtrl.el.classList.toggle("hidden", m !== "ai");
    tStopCtrl.setDefault(m === "ai");
  };
  const tModeSeg = _buildTimedModeSeg("static", syncTimedModeUI);
  tTime.p.querySelector(".qa-mode-slot").appendChild(tModeSeg.el);
  syncTimedModeUI("static");
  const tCtrls = _buildScheduleControls(tTime.p.querySelector(".qa-when"));
  const { rep, wd, dateIn, timeIn } = tCtrls;
  const syncTStopVis = () => tStopCtrl.el.classList.toggle("hidden", rep.value === "once");
  const origTSync = tCtrls.syncWhen;
  tCtrls.syncWhen = () => { origTSync(); syncTStopVis(); };
  rep.onchange = tCtrls.syncWhen;
  syncTStopVis();
  const existingWrap = tTime.p.querySelector(".qa-timed-existing");
  const existingTitle = tTime.p.querySelector(".qa-timed-existing-title");
  const existingList = tTime.p.querySelector(".qa-timed-existing-list");
  const renderExistingTimed = () => {
    const mine = contactsTimedMessages(ids);
    existingWrap.classList.toggle("hidden", !mine.length);
    if (!mine.length) return;
    existingTitle.textContent = `${window.t("ct_timed_existing")} (${mine.length})`;
    _renderTimedMessageList(existingList, mine, { onChanged: renderExistingTimed });
  };
  state._qaRefreshTimed = renderExistingTimed;
  renderExistingTimed();
  refreshScheduledTasksCache();
  const goTime = tTime.p.querySelector(".qa-go");
  goTime.textContent = window.t("qa_timed_go");
  goTime.onclick = async () => {
    const text = timedText.value.trim();
    if (!text) { timedText.focus(); return; }
    let schedule;
    try { schedule = _scheduleFrom(tTime.p); } catch (err) { uiToast(err.message, "error", 4000); return; }
    goTime.disabled = true;
    try {
      const t = await api("/api/contacts/timed-message", {
        method: "POST",
        body: {
          ids,
          text,
          schedule,
          mode: tModeSeg.getMode(),
          msg_format: tFmtCtrl.getFormat(),
          allow_stop: rep.value !== "once" && tStopCtrl.isChecked(),
        },
      });
      const when = rep.value === "every"
        ? (t.schedule_text || schedule)
        : [rep.options[rep.selectedIndex].text, rep.value === "once" ? dateIn.value : rep.value === "weekly" ? wd.options[wd.selectedIndex].text : "", timeIn.value].filter(Boolean).join(" · ");
      uiToast(window.t("qa_timed_done").replace("{when}", when || t.schedule_text || schedule), "info", 6000);
      timedText.value = "";
      await refreshScheduledTasksCache();
    } catch (err) { uiToast(err.message || String(err), "error", 6000); }
    goTime.disabled = false;
  };

  // Groups
  const tGrp = addTab("groups", `👥 ${window.t("qa_groups")}`);
  const renderGroupsPane = () => {
    tGrp.p.innerHTML = `<div class="small muted qa-help"></div><div class="qa-groups"></div><div class="qa-row"><input class="qa-newgroup" type="text" /><button class="btn-ghost small qa-addgroup"></button></div>`;
    tGrp.p.querySelector(".qa-help").textContent = window.t("qa_groups_help");
    const box = tGrp.p.querySelector(".qa-groups");
    const groups = state.contactGroups || [];
    if (!groups.length) box.innerHTML = `<div class="muted small">${escapeHtml(window.t("grp_none"))}</div>`;
    for (const g of groups) {
      const inAll = ids.every((id) => g.members.includes(id));
      const lab = document.createElement("label");
      lab.className = "qa-group-row";
      lab.innerHTML = `<input type="checkbox" /> <span></span>`;
      lab.querySelector("span").textContent = `${g.name} (${g.members.length})`;
      const cb = lab.querySelector("input");
      cb.checked = inAll;
      cb.onchange = async () => {
        await api(`/api/contact-groups/${g.id}`, { method: "PATCH", body: cb.checked ? { add: ids } : { remove: ids } });
        await loadContactGroups();
        renderGroupsPane();
      };
      box.appendChild(lab);
    }
    const nm = tGrp.p.querySelector(".qa-newgroup");
    nm.placeholder = window.t("grp_name_ph");
    const ab = tGrp.p.querySelector(".qa-addgroup");
    ab.textContent = `+ ${window.t("grp_new")}`;
    ab.onclick = async () => {
      if (!nm.value.trim()) { nm.focus(); return; }
      try {
        await api("/api/contact-groups", { method: "POST", body: { name: nm.value.trim(), add: ids } });
        await loadContactGroups();
        renderGroupsPane();
      } catch (err) { uiToast(err.message || String(err), "error", 5000); }
    };
  };
  renderGroupsPane();

  // Reply mode for everyone
  const tMode = addTab("mode", `🔁 ${window.t("qa_mode")}`);
  tMode.p.innerHTML = `<div class="small muted qa-help"></div><div class="mode-seg qa-mode-seg"></div>`;
  tMode.p.querySelector(".qa-help").textContent = window.t("qa_mode_help");
  const curModes = new Set(ids.map((id) => state.contacts.find((c) => c.id === id)?.reply_mode));
  for (const m of ["off", "draft", "auto"]) {
    const b = document.createElement("button");
    b.className = `mode-seg-btn ${m} ${curModes.size === 1 && curModes.has(m) ? "active" : ""}`;
    b.textContent = window.t(`mode_${m}`);
    b.title = window.t(`mode_help_${m}`);
    b.onclick = async () => {
      await api("/api/contacts/bulk-mode", { method: "POST", body: { ids, mode: m } });
      tMode.p.querySelectorAll(".mode-seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      loadContacts();
    };
    tMode.p.querySelector(".qa-mode-seg").appendChild(b);
  }

  if (!one) {
    const tDel = addTab("delete", `🗑 ${window.t("qa_delete")}`);
    tDel.p.innerHTML = `<div class="small muted qa-help"></div><div class="qa-row"><button class="btn-danger small qa-go"></button></div>`;
    tDel.p.querySelector(".qa-help").textContent = window.t("qa_delete_help").replace("{n}", ids.length);
    const gd = tDel.p.querySelector(".qa-go");
    gd.textContent = window.t("qa_delete_go").replace("{n}", ids.length);
    gd.onclick = async () => {
      if (!(await uiConfirm(window.t("qa_delete_confirm").replace("{n}", ids.length), { title: window.t("qa_delete"), danger: true, icon: "🗑" }))) return;
      for (const id of ids) { try { await api(`/api/contacts/${encodeURIComponent(id)}`, { method: "DELETE" }); } catch (_) {} }
      state.ctSelected?.clear();
      state.ctSelecting = false;
      ov.remove();
      await loadContacts();
      loadContactGroups();
    };
  }

  (tabMap[initialTab]?.b || tabs.querySelector(".qa-tab")).click();
  ov.onclick = (e) => { if (e.target === ov) closeModal(); };
  document.body.appendChild(ov);
  setTimeout(() => {
    const focusEl = initialTab === "timed" ? timedText : initialTab === "msg" ? msgText : taskText;
    focusEl?.focus();
  }, 30);
}

async function setContactMode(cid, mode, durationMinutes = null) {
  await api(`/api/contacts/${cid}/mode`, { method: "PATCH", body: { mode, duration_minutes: durationMinutes } });
  await loadContacts();
}

async function selectContact(cid) {
  state.selectedContactId = cid;
  renderContactsList();
  renderSidebarContacts();
  const contact = state.contacts.find((c) => c.id === cid);
  if (contact) await renderContactDetail(contact, true);
}

function _ctModeControl(contact) {
  const wrap = document.createElement("div");
  wrap.className = "mode-seg-wrap";
  const seg = document.createElement("div");
  seg.className = "mode-seg";
  for (const m of ["off", "draft", "auto"]) {
    const b = document.createElement("button");
    b.className = `mode-seg-btn ${m} ${contact.reply_mode === m ? "active" : ""}`;
    b.textContent = window.t(`mode_${m}`);
    b.title = window.t(`mode_help_${m}`);
    b.onclick = () => setContactMode(contact.id, m);
    seg.appendChild(b);
  }
  wrap.appendChild(seg);
  const info = document.createElement("button");
  info.className = "mode-info";
  info.textContent = "?";
  info.title = window.t("mode_help_title");
  info.onclick = () => {
    const box = $("cd-mode-help");
    if (box) box.classList.toggle("hidden");
  };
  wrap.appendChild(info);
  if (contact.reply_mode === "auto" && contact.reply_until) {
    const until = document.createElement("span");
    until.className = "muted small";
    until.textContent = window.t("mode_until").replace("{t}", new Date(contact.reply_until * 1000).toLocaleTimeString((window.getUiLang && window.getUiLang()) || undefined, { hour: "2-digit", minute: "2-digit" }));
    wrap.appendChild(until);
  }
  return wrap;
}

function _buildContactTimedSection(contact) {
  const tasks = contactTimedMessages(contact.id);
  const d = document.createElement("details");
  d.className = `cd-timed ${tasks.length ? "" : "hidden"}`;
  d.id = "cd-timed";
  d.open = true;
  if (!tasks.length) return d;
  const activeCount = tasks.filter((t) => t.enabled).length;
  const sum = document.createElement("summary");
  sum.className = "cd-timed-sum";
  sum.innerHTML = `
    <span class="cd-timed-sum-left">
      ⏰ <strong>${escapeHtml(window.t("ct_timed_title"))}</strong>
      <span class="cd-timed-count">${activeCount}/${tasks.length}</span>
    </span>`;
  const addBtn = document.createElement("button");
  addBtn.type = "button";
  addBtn.className = "btn-ghost small cd-timed-add";
  addBtn.textContent = `+ ${window.t("add")}`;
  addBtn.title = window.t("ct_timed_add");
  addBtn.onclick = (e) => { e.preventDefault(); e.stopPropagation(); openPeopleActions([contact.id], null, "timed"); };
  sum.appendChild(addBtn);
  d.appendChild(sum);
  const body = document.createElement("div");
  body.className = "cd-timed-body";
  _renderTimedMessageList(body, tasks);
  d.appendChild(body);
  return d;
}

function refreshOpenContactTimedPanel() {
  if (!state.selectedContactId) return;
  const contact = (state.contacts || []).find((c) => c.id === state.selectedContactId);
  const old = $("cd-timed");
  if (!contact || !old) return;
  const wasOpen = old.open;
  const next = _buildContactTimedSection(contact);
  if (!old.classList.contains("hidden")) next.open = wasOpen;
  old.replaceWith(next);
}

async function renderContactDetail(contact, fetchMsgs = true) {
  const box = $("contact-detail");
  const head = () => {
    const h = document.createElement("div");
    h.className = "cd-head";
    h.id = "cd-head";
    const who = document.createElement("div");
    who.className = "cd-who";
    who.appendChild(ctAvatar(contact, 40));
    const names = document.createElement("div");
    names.innerHTML = `<div class="cd-name"></div><div class="cd-sub"></div>`;
    names.querySelector(".cd-name").textContent = contact.name;
    const sub = names.querySelector(".cd-sub");
    for (const ch of _ctChannels(contact)) { const it = document.createElement("span"); it.className = "cd-ch"; it.appendChild(chIcon(ch, 13)); it.append(CT_CHANNEL_LABEL[ch] || ch); sub.appendChild(it); }
    const typingEl = document.createElement("span");
    typingEl.id = "cd-typing";
    typingEl.className = `cd-typing ${state.contactTyping?.[contact.id] ? "" : "hidden"}`;
    typingEl.textContent = state.contactTyping?.[contact.id] ? `· ${window.t("ct_typing")}` : "";
    sub.appendChild(typingEl);
    who.appendChild(names);
    who.classList.add("clickable");
    who.title = window.t("qa_open_hint");
    who.onclick = () => openPeopleActions([contact.id]);
    h.appendChild(who);
    const right = document.createElement("div");
    right.className = "cd-right";
    const findBtn = document.createElement("button");
    findBtn.type = "button";
    findBtn.className = "hdr-round-btn cd-find";
    findBtn.innerHTML = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/></svg>`;
    findBtn.title = window.t("chat_find_btn");
    findBtn.setAttribute("aria-label", window.t("chat_find_btn"));
    findBtn.onclick = (e) => { e.stopPropagation(); state._inboxFinder?.setTrigger(findBtn); state._inboxFinder?.toggle(); };
    right.appendChild(findBtn);
    right.appendChild(_ctModeControl(contact));
    const more = document.createElement("button");
    more.className = "btn-ghost small cd-more";
    more.textContent = "⋯";
    more.title = window.t("ct_more");
    more.onclick = (e) => { e.stopPropagation(); ctMenu(more, contact); };
    right.appendChild(more);
    h.appendChild(right);
    return h;
  };
  const help = () => {
    const d = document.createElement("div");
    d.id = "cd-mode-help";
    d.className = "cd-mode-help hidden";
    d.innerHTML = ["off", "draft", "auto"].map((m) => `<div><strong>${escapeHtml(window.t(`mode_${m}`))}</strong> — ${escapeHtml(window.t(`mode_help_${m}`))}</div>`).join("")
      + `<div class="cd-auto1h"><button class="btn-ghost small" id="cd-auto-1h">⏱ ${escapeHtml(window.t("mode_auto_1h"))}</button></div>`;
    return d;
  };
  const notes = () => {
    const p = contact.profile || {};
    const st = contact.owner_style || {};
    const d = document.createElement("details");
    d.className = "ai-notes";
    d.id = "cd-notes";
    const has = !!(p.summary || st.tone);
    d.innerHTML = `<summary>🧠 ${escapeHtml(window.t("ai_notes"))}<span class="muted small"> — ${escapeHtml(has ? window.t("ai_notes_who") : window.t("ai_notes_none"))}</span></summary><div class="ai-notes-body"></div>`;
    const body = d.querySelector(".ai-notes-body");
    const add = (label, text) => { if (!text || (Array.isArray(text) && !text.length)) return; const r = document.createElement("div"); r.innerHTML = `<strong></strong> <span></span>`; r.querySelector("strong").textContent = `${label}:`; r.querySelector("span").textContent = Array.isArray(text) ? text.join(", ") : text; body.appendChild(r); };
    add(window.t("ai_notes_summary"), p.summary);
    add(window.t("ai_notes_relationship"), p.relationship);
    add(window.t("ai_notes_their_style"), p.communication_style);
    add(window.t("ai_notes_your_style"), [st.tone, st.patterns].filter(Boolean).join(" — "));
    add(window.t("ai_notes_plans"), (p.commitments || []).filter(Boolean));
    const actions = document.createElement("div");
    actions.className = "row-gap mt-8";
    actions.innerHTML = `<button class="btn-ghost small" id="cd-refresh-prof">⟳ ${escapeHtml(window.t("ai_notes_refresh"))}</button>`;
    body.appendChild(actions);
    return d;
  };

  if (fetchMsgs || !box.querySelector("#inbox-msgs")) {
    box.innerHTML = "";
    box.appendChild(head());
    box.appendChild(help());
    box.appendChild(_buildContactTimedSection(contact));
    box.appendChild(notes());
    const streamWrap = document.createElement("div");
    streamWrap.className = "ib-stream-wrap";
    streamWrap.innerHTML = `
      <div id="ib-find-bar" class="chat-find-bar hidden" role="search"></div>
      <div id="inbox-msgs" class="chat-messages ib-list"></div>
      <div class="scroll-nav-stack">
        <button id="ib-scroll-top-btn" class="scroll-nav-btn hidden" type="button" title="${escapeHtml(window.t("scroll_top"))}">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>
        </button>
        <button id="ib-scroll-bottom-btn" class="scroll-nav-btn hidden" type="button" title="${escapeHtml(window.t("scroll_bottom"))}">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><polyline points="19 12 12 19 5 12"/></svg>
        </button>
      </div>`;
    box.appendChild(streamWrap);
    const msgs = $("inbox-msgs");
    state._inboxFinder = createChatFinder($("ib-find-bar"), msgs, ".ib-text", document.querySelector("#contact-detail .cd-find"));
    state._syncInboxScrollNav = _bindScrollNav(msgs, $("ib-scroll-top-btn"), $("ib-scroll-bottom-btn"));
    const comp = document.createElement("div");
    comp.className = "ib-composer";
    comp.innerHTML = `
      <div id="ib-file-chip" class="ib-file-chip hidden"><span></span><button class="ib-file-x" title="">✕</button></div>
      <div class="ib-compose-row">
        <button id="ib-attach" class="ib-attach" title=""><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" fill="none"/></svg></button>
        <input id="ib-file" type="file" class="hidden" />
        <textarea id="inbox-reply-input" rows="1"></textarea>
        <button id="inbox-reply-send" class="btn-primary ib-send">${escapeHtml(window.t("send"))}</button>
      </div>`;
    box.appendChild(comp);
    const input = $("inbox-reply-input");
    input.placeholder = window.t("ct_message_to").replace("{name}", contact.name);
    $("ib-attach").title = window.t("ct_attach");
    const fileIn = $("ib-file");
    const chip = $("ib-file-chip");
    const showFile = () => {
      const f = fileIn.files && fileIn.files[0];
      chip.classList.toggle("hidden", !f);
      if (f) chip.querySelector("span").textContent = `📎 ${f.name} · ${Math.max(1, Math.round(f.size / 1024))} KB`;
    };
    $("ib-attach").onclick = () => fileIn.click();
    fileIn.onchange = showFile;
    chip.querySelector(".ib-file-x").onclick = () => { fileIn.value = ""; showFile(); };
    input.oninput = () => { input.style.height = "auto"; input.style.height = `${Math.min(input.scrollHeight, 140)}px`; };
    input.addEventListener("paste", (e) => {
      const f = [...(e.clipboardData?.files || [])][0];
      if (f) { const dt = new DataTransfer(); dt.items.add(f); fileIn.files = dt.files; showFile(); e.preventDefault(); }
    });
    const sendInbox = async () => {
      const btn = $("inbox-reply-send");
      const val = input.value.trim();
      const f = fileIn.files && fileIn.files[0];
      if ((!val && !f) || btn.disabled) return;
      if (!f) {
        // A text shows in the chat at once as "sending…" and you can type the next one; texts go out one after
        // another in the order you wrote them (Signal can take a few seconds to confirm each)
        input.value = "";
        input.oninput();
        const pend = appendPendingInbox(val);
        const cid = contact.id;
        _ibSendQueue = _ibSendQueue.then(async () => {
          try {
            await api(`/api/contacts/${cid}/send`, { method: "POST", body: { text: val } });
          } catch (err) {
            if (!input.value.trim() && state.selectedContactId === cid) { input.value = val; input.oninput(); }
            uiToast(err.message || String(err), "error", 6000);
            if (err.status === 409 && /signal/i.test(err.message || "")) refreshInboxChannels();
          } finally {
            pend.remove();
          }
        });
        input.focus();
        return;
      }
      btn.disabled = true;
      input.value = "";
      input.oninput();
      try {
        if (f) {
          const fd = new FormData();
          fd.append("file", f);
          fd.append("text", val);
          const r = await fetch(`/api/contacts/${encodeURIComponent(contact.id)}/send-media`, { method: "POST", body: fd, credentials: "same-origin" });
          if (!r.ok) {
            let msg = `${r.status}`;
            try { msg = (await r.json()).detail || msg; } catch (_) {}
            const err = new Error(msg); err.status = r.status; throw err;
          }
          fileIn.value = "";
          showFile();
        } else {
          await api(`/api/contacts/${contact.id}/send`, { method: "POST", body: { text: val } });
        }
      } catch (err) {
        input.value = val;
        input.oninput();
        uiToast(err.message || String(err), "error", 6000);
        if (err.status === 409 && /signal/i.test(err.message || "")) refreshInboxChannels();
      } finally {
        btn.disabled = false;
        input.focus();
      }
    };
    $("inbox-reply-send").onclick = sendInbox;
    input.onkeydown = (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendInbox(); }
    };
    const list = await api(`/api/contacts/${contact.id}/messages`);
    msgs.innerHTML = "";
    for (const m of list) appendInboxMessage(m, contact.id);
    const typingRow = document.createElement("div");
    typingRow.id = "ib-typing-row";
    typingRow.className = `ib-msg theirs ib-typing-bubble ${state.contactTyping?.[contact.id] ? "" : "hidden"}`;
    typingRow.innerHTML = `<span class="ib-typing-dots"><span></span><span></span><span></span></span><span class="ib-typing-label small muted">${escapeHtml(window.t("ct_typing"))}</span>`;
    msgs.appendChild(typingRow);
    msgs.scrollTop = msgs.scrollHeight;
    if (typeof state._syncInboxScrollNav === "function") state._syncInboxScrollNav();
  } else {
    // Refresh only the header, timed messages, help and notes (the messages and what you are typing stay)
    const oldHead = $("cd-head");
    if (oldHead) oldHead.replaceWith(head());
    refreshOpenContactTimedPanel();
    const oldNotes = $("cd-notes");
    if (oldNotes) { const open = oldNotes.open; const n = notes(); n.open = open; oldNotes.replaceWith(n); }
  }
  const a1h = $("cd-auto-1h");
  if (a1h) a1h.onclick = () => setContactMode(contact.id, "auto", 60);
  const rp = $("cd-refresh-prof");
  if (rp) rp.onclick = async () => {
    rp.textContent = "⏳…";
    rp.disabled = true;
    const r = await api(`/api/contacts/${contact.id}/profile/refresh`, { method: "POST" });
    if (!r.ok) uiToast(window.t("ai_notes_too_few"), "info", 5000);
    await loadContacts();
  };
}

function appendInboxMessage(m, cid = state.selectedContactId) {
  const list = $("inbox-msgs");
  if (!list) return;
  const mine = m.sender_role !== "contact";
  const div = document.createElement("div");
  div.className = `ib-msg ${mine ? "mine" : "theirs"} ${m.sender_role === "agent" ? "agent" : ""}`;
  if (m.id) div.dataset.msgId = m.id;
  if (m.attachment_kind && m.id && cid) {
    const url = `/api/contacts/${encodeURIComponent(cid)}/messages/${encodeURIComponent(m.id)}/file`;
    if (m.attachment_kind === "image") {
      const a = document.createElement("a");
      a.href = url; a.target = "_blank"; a.rel = "noopener";
      const img = document.createElement("img");
      img.className = "ib-img"; img.loading = "lazy"; img.alt = ""; img.src = url;
      img.onerror = () => { a.replaceWith(Object.assign(document.createElement("div"), { className: "muted small", textContent: `📷 ${window.t("ct_file_gone")}` })); };
      a.appendChild(img);
      div.appendChild(a);
    } else if (m.attachment_kind === "audio") {
      const au = document.createElement("audio");
      au.controls = true; au.preload = "none"; au.src = url; au.className = "ib-audio";
      div.appendChild(au);
    } else {
      const a = document.createElement("a");
      a.href = url; a.target = "_blank"; a.rel = "noopener"; a.className = "ib-file";
      a.textContent = `📎 ${window.t("ct_open_file")}`;
      div.appendChild(a);
    }
  }
  const text = (m.content || "").trim();
  if (text && text !== "(medya)") {
    const t = document.createElement("div");
    t.className = "ib-text";
    t.textContent = text;
    div.appendChild(t);
  }
  const meta = document.createElement("div");
  meta.className = "ib-time";
  const tickStatus = mine ? ((m.meta && m.meta.status) || (m.channel === "signal" ? "sent" : "")) : "";
  meta.innerHTML = `<span>${escapeHtml(`${m.sender_role === "agent" ? "🤖 " : ""}${ctTime(m.created_ts)}`)}</span>${_tickHtml(tickStatus)}`;
  div.appendChild(meta);
  const typingRow = $("ib-typing-row");
  if (typingRow && typingRow.parentNode === list) list.insertBefore(div, typingRow);
  else list.appendChild(div);
  list.scrollTop = list.scrollHeight;
  if (typeof state._syncInboxScrollNav === "function") state._syncInboxScrollNav();
}

let _ibSendQueue = Promise.resolve();
function appendPendingInbox(text) {
  const list = $("inbox-msgs");
  const div = document.createElement("div");
  div.className = "ib-msg mine pending";
  const t = document.createElement("div");
  t.className = "ib-text";
  t.textContent = text;
  const meta = document.createElement("div");
  meta.className = "ib-time";
  meta.textContent = `🕓 ${window.t("ct_sending")}`;
  div.append(t, meta);
  if (list) { list.appendChild(div); list.scrollTop = list.scrollHeight; }
  return div;
}

async function loadDrafts() {
  state.drafts = await api("/api/drafts");
  const badge = $("draft-badge");
  if (badge) {
    badge.textContent = String(state.drafts.length);
    badge.classList.toggle("hidden", state.drafts.length === 0);
  }
  const panel = $("drafts-panel");
  const list = $("drafts-list");
  panel.classList.toggle("hidden", state.drafts.length === 0);
  list.innerHTML = "";
  for (const d of state.drafts) {
    const card = document.createElement("div");
    card.className = "draft-card";
    card.innerHTML = `
      <div class="small"><strong>${escapeHtml(d.contact_name)}</strong> <span class="chan-tag">${d.channel}</span>: <span class="muted">"${escapeHtml(d.incoming_text)}"</span></div>
      <textarea rows="2" class="draft-edit">${escapeHtml(d.draft_text)}</textarea>
      <div class="row-gap">
        <button class="btn-success small d-ok">✅ ${escapeHtml(window.t("send"))}</button>
        <button class="btn-danger small d-no">❌ ${escapeHtml(window.t("cancel"))}</button>
      </div>
    `;
    card.querySelector(".d-ok").onclick = async () => {
      await api(`/api/drafts/${d.id}/approve`, { method: "POST", body: { edited_text: card.querySelector(".draft-edit").value } });
      loadDrafts();
    };
    card.querySelector(".d-no").onclick = async () => { await api(`/api/drafts/${d.id}/reject`, { method: "POST" }); loadDrafts(); };
    list.appendChild(card);
  }
}

/* ── Settings Tabs & Persona Editor ──────────────────────────── */

function switchSettingsTab(tabName) {
  state.activeSettingsTab = tabName;
  document.querySelectorAll(".settings-tab").forEach((b) => b.classList.toggle("active", b.dataset.settingsTab === tabName));
  document.querySelectorAll(".settings-pane").forEach((p) => p.classList.toggle("active", p.id === `stab-${tabName}`));
  if (tabName === "providers") {
    loadRemoteProviders().then(renderSettingsProvidersVault);
    loadSettingsBlindSecrets();
  }
  if (tabName === "personas") {
    state.editingPersonaId = state.activePersonaId;
    populateVoiceSelects();
    loadRemoteProviders();
    renderEditorTabs();
  }
  if (tabName === "voice" || tabName === "general") {
    loadSystemStatus();
    loadVoiceProfiles();
  }
  if (tabName === "general") loadSafetyCard();
  if (tabName === "addons") { loadAddons(); loadSkillsCard(); loadMcpServerCard(); }
  if (tabName === "schedules") loadSchedules();
}

/* ── Settings → Add-ons & local models ─────────────────────── */

async function loadAddons() {
  try {
    renderAddons(await api("/api/addons"));
  } catch (e) {
    if ($("addons-ollama-status")) $("addons-ollama-status").textContent = e.message;
  }
}

function _addonsRow(main, sub, right, extra = "") {
  return `<div class="addons-row" ${extra}><div class="addons-main"><div class="addons-name">${main}</div>${sub ? `<div class="addons-sub">${sub}</div>` : ""}</div>${right}</div>`;
}

function renderAddons(d) {
  const t = window.t;
  const st = $("addons-ollama-status");
  if (st) {
    st.textContent = d.ollama?.running
      ? `Ollama ${d.ollama.version || ""} · ${d.memory_source}${d.memory_gb ? `: ${d.memory_gb} GB` : ""}`
      : t("addons_no_ollama");
  }
  const models = d.models || [];
  $("addons-models").innerHTML = d.ollama?.running && !models.length
    ? `<div class="muted small">${escapeHtml(t("addons_no_models"))}</div>`
    : models.map((m) => {
        const badges = [
          m.name === d.default_model ? `<span class="addons-badge default">${escapeHtml(t("addons_default"))}</span>` : "",
          m.tools ? `<span class="addons-badge ok">tools</span>` : `<span class="addons-badge warn">${escapeHtml(t("addons_no_tools"))}</span>`,
          m.vision ? `<span class="addons-badge">vision</span>` : "",
          m.fits ? "" : `<span class="addons-badge warn">${escapeHtml(t("addons_too_big"))}</span>`,
        ].join("");
        const btn = m.name === d.default_model ? "" : `<button class="btn-ghost small" data-addon-default="${escapeHtml(m.name)}">${escapeHtml(t("addons_use_default"))}</button>`;
        return _addonsRow(`${escapeHtml(m.name)} ${badges}`, `${m.size_gb} GB${m.parameter_size ? ` · ${escapeHtml(m.parameter_size)}` : ""}`, btn);
      }).join("");
  const rec = d.recommended || [];
  $("addons-recommended-wrap").classList.toggle("hidden", !rec.length);
  $("addons-recommended").innerHTML = rec.map((r) =>
    _addonsRow(
      `${escapeHtml(r.name)}${r.fits ? "" : ` <span class="addons-badge warn">${escapeHtml(t("addons_too_big"))}</span>`}`,
      `${r.size_gb} GB · ${escapeHtml(r.note || "")}<div class="addons-progress" data-pull-progress="${escapeHtml(r.name)}"></div>`,
      `<button class="btn-primary small" data-addon-pull="${escapeHtml(r.name)}">${escapeHtml(t("addons_download"))}</button>`
    )
  ).join("");
  $("addons-components").innerHTML = (d.components || []).map((c) => {
    const right = c.installed
      ? `<span class="addons-badge ok">✓ ${escapeHtml(t("addons_installed"))}</span>`
      : c.installing
        ? `<span class="muted small">${escapeHtml(t("addons_installing"))}</span>`
        : `<button class="btn-primary small" data-addon-install="${escapeHtml(c.id)}">${escapeHtml(t("addons_install"))} · ~${c.size_mb} MB</button>`;
    return _addonsRow(
      escapeHtml(c.label),
      `${escapeHtml(c.description)}${c.error ? `<div class="addons-progress" style="color:#fca5a5">${escapeHtml(c.error)}</div>` : ""}<div class="addons-progress" data-component-progress="${escapeHtml(c.id)}"></div>`,
      right
    );
  }).join("");
  document.querySelectorAll("[data-addon-install]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    b.textContent = t("addons_installing");
    try { await api(`/api/addons/components/${encodeURIComponent(b.dataset.addonInstall)}/install`, { method: "POST" }); }
    catch (e) { uiToast(e.message, "error"); b.disabled = false; }
  }));
  document.querySelectorAll("[data-addon-pull]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    try { await api("/api/addons/models/pull", { method: "POST", body: { name: b.dataset.addonPull } }); }
    catch (e) { uiToast(e.message, "error"); b.disabled = false; }
  }));
  document.querySelectorAll("[data-addon-default]").forEach((b) => (b.onclick = async () => {
    try {
      await api("/api/addons/models/default", { method: "POST", body: { name: b.dataset.addonDefault } });
      await loadPersonas();
      loadAddons();
    } catch (e) { uiToast(e.message, "error"); }
  }));
}

function renderEditorTabs() {
  const wrap = $("editor-tabs");
  if (!wrap) return;
  wrap.innerHTML = "";
  for (const p of state.personas) {
    const btn = document.createElement("button");
    btn.className = p.id === state.editingPersonaId ? "btn-primary small" : "btn-ghost small";
    btn.textContent = `${p.emoji} ${localizedPersonaName(p)} (${p.command})`;
    btn.onclick = () => populateEditor(p.id);
    wrap.appendChild(btn);
  }
  populateEditor(state.editingPersonaId);
}

async function loadSettingsBlindSecrets() {
  const listEl = $("settings-blind-secrets-list");
  if (!listEl) return;
  try {
    const res = await api("/api/secrets/names");
    const items = res.secrets || [];
    listEl.innerHTML = "";
    if (!items.length) {
      listEl.innerHTML = `<div class="muted small">No saved blind terminal secrets yet. When the Agent needs a password/token via <code>request_secret_input</code>, it appears here (names only, never values).</div>`;
      return;
    }
    for (const s of items) {
      const row = document.createElement("div");
      row.className = "bench-row";
      row.innerHTML = `
        <div>
          <strong class="mono">$${escapeHtml(s.env_var)}</strong>
          <span class="muted small"> · ${s.persisted ? "🔐 Encrypted on disk" : "RAM session only"}</span>
        </div>
        <button type="button" class="remote-mini-btn danger">🗑 Remove</button>
      `;
      row.querySelector("button").onclick = async () => {
        await api(`/api/secrets/${encodeURIComponent(s.env_var)}`, { method: "DELETE" });
        uiToast(`Removed blind secret $${s.env_var}`, "info", 2000);
        loadSettingsBlindSecrets();
      };
      listEl.appendChild(row);
    }
  } catch (_) {}
}

/* ── Subscription sign-in (ChatGPT, GitHub Copilot, …) ───────────────── */

function isSubscriptionProvider(prov) {
  return Boolean(prov && prov.auth === "subscription");
}

function subDisplayName(prov) {
  return String(prov?.name || "").replace(/\s*\(.*\)$/, "");
}

function subscriptionProviderById(pid) {
  return (state.remoteProviders || []).find((p) => p.id === pid) || null;
}

function afterSubscriptionChange(res) {
  if (res && Array.isArray(res.providers)) state.remoteProviders = res.providers;
  if (state.activeView === "settings" && state.activeSettingsTab === "providers") renderSettingsProvidersVault();
  if (state.activeView === "settings" && state.activeSettingsTab === "personas") renderEditorBackendModels(false);
  if (!$("model-picker-menu")?.classList.contains("hidden") && state.modelPickerTab === "remote") renderQuickModelList();
  refreshActivePersonaHeader();
}

async function signOutSubscription(prov) {
  if (!(await uiConfirm(window.t("sub_signout_confirm").replace("{name}", prov.name), { title: prov.name, danger: true }))) return;
  try {
    const res = await api(`/api/subscriptions/${encodeURIComponent(prov.id)}`, { method: "DELETE" });
    uiToast(res.note || window.t("sub_signed_out").replace("{name}", prov.name), res.note ? "warn" : "info", res.note ? 6000 : 2400);
    afterSubscriptionChange(res);
  } catch (e) {
    uiToast(e.message, "error");
  }
}

function showSubscriptionWelcome(prov) {
  // OpenAI UI guideline: confirm plan use once, after the first sign-in
  uiDialog({
    title: window.t("sub_welcome_title").replace("{name}", subDisplayName(prov)),
    message: window.t("sub_welcome_text").replace(/\{name\}/g, subDisplayName(prov)),
    icon: "✅",
    confirmText: window.t("sub_got_it"),
    cancelText: window.t("sub_manage_usage"),
  }).then((ok) => {
    if (ok === null && prov.usage_url) window.open(prov.usage_url, "_blank", "noopener");
  });
}

function startSubscriptionSignIn(prov, opts = {}) {
  if (!prov) return;
  document.getElementById("sub-signin-modal")?.remove();
  const modal = document.createElement("div");
  modal.id = "sub-signin-modal";
  modal.className = "overlay";
  modal.innerHTML = `
    <div class="pro-dialog-card sub-signin-card" role="dialog" aria-modal="true">
      <div class="pro-dialog-head">
        <span class="pro-dialog-icon">🔑</span>
        <div class="pro-dialog-title-wrap">
          <h3></h3>
          <p class="muted small sub-plan"></p>
        </div>
      </div>
      <div class="sub-notice hidden"></div>
      <div class="sub-body"><div class="muted small">${escapeHtml(window.t("sub_starting"))}</div></div>
      <div class="sub-status muted small"></div>
      <div class="pro-dialog-actions">
        <button type="button" class="btn-ghost small sub-cancel">${escapeHtml(window.t("cancel"))}</button>
      </div>
    </div>`;
  document.body.appendChild(modal);
  modal.querySelector("h3").textContent = window.t("sub_signin_title").replace("{name}", subDisplayName(prov));
  modal.querySelector(".sub-plan").textContent = prov.plan_hint || "";
  if (prov.notice) {
    const n = modal.querySelector(".sub-notice");
    n.textContent = prov.notice;
    n.classList.remove("hidden");
  }
  const body = modal.querySelector(".sub-body");
  const statusEl = modal.querySelector(".sub-status");
  let loginId = null;
  let closed = false;
  let timer = null;

  const close = async (cancel = true) => {
    if (closed) return;
    closed = true;
    if (timer) clearTimeout(timer);
    document.removeEventListener("keydown", onKey);
    modal.remove();
    if (cancel && loginId) {
      try { await api(`/api/subscriptions/login/${encodeURIComponent(loginId)}`, { method: "DELETE" }); } catch (_) {}
    }
  };
  const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); close(true); } };
  document.addEventListener("keydown", onKey);
  modal.querySelector(".sub-cancel").onclick = () => close(true);

  const showError = (msg) => {
    statusEl.textContent = "";
    body.innerHTML = "";
    const err = document.createElement("div");
    err.className = "sub-error";
    err.textContent = msg;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn-primary small";
    retry.textContent = window.t("sub_try_again");
    retry.onclick = () => { close(false); startSubscriptionSignIn(prov); };
    body.appendChild(err);
    body.appendChild(retry);
  };

  const poll = async () => {
    if (closed || !loginId) return;
    try {
      const res = await api(`/api/subscriptions/login/${encodeURIComponent(loginId)}`);
      const lg = res.login || {};
      if (lg.status === "done") {
        loginId = null;
        await close(false);
        const cnt = res.provider?.models?.length || 0;
        uiToast(window.t("sub_signed_in").replace("{name}", prov.name).replace("{account}", lg.account || "").replace("{n}", cnt), "success", 3600);
        afterSubscriptionChange(res);
        if (lg.welcome) showSubscriptionWelcome(res.provider || prov);
        return;
      }
      if (lg.status === "error") { loginId = null; showError(lg.error || window.t("sub_failed")); return; }
      if (lg.status === "cancelled") { await close(false); return; }
    } catch (e) {
      if (e.status === 400) { loginId = null; showError(e.message); return; }
    }
    timer = setTimeout(poll, 2000);
  };

  const renderBrowser = (lg) => {
    body.innerHTML = "";
    const open = document.createElement("a");
    open.className = "btn-primary sub-open-btn";
    open.href = lg.auth_url;
    open.target = "_blank";
    open.rel = "noopener noreferrer";
    open.textContent = prov.signin_label || window.t("sub_open_signin").replace("{name}", subDisplayName(prov));
    if (prov.signin_label) open.classList.add("sub-signin-btn");
    body.appendChild(open);
    const hint = document.createElement("div");
    hint.className = "muted small";
    hint.textContent = window.t("sub_browser_hint");
    body.appendChild(hint);

    const det = document.createElement("details");
    det.className = "sub-paste";
    if (!lg.callback_ready) det.open = true;
    const sum = document.createElement("summary");
    sum.textContent = window.t("sub_other_device");
    det.appendChild(sum);
    const how = document.createElement("div");
    how.className = "muted small";
    how.textContent = window.t("sub_paste_hint");
    det.appendChild(how);
    const row = document.createElement("div");
    row.className = "remote-key-row";
    const inp = document.createElement("input");
    inp.type = "text";
    inp.autocomplete = "off";
    inp.spellcheck = false;
    inp.placeholder = "http://localhost:…/…?code=…";
    const go = document.createElement("button");
    go.type = "button";
    go.className = "btn-primary small";
    go.textContent = window.t("sub_continue");
    const submit = async () => {
      const v = inp.value.trim();
      if (!v) { inp.focus(); return; }
      go.disabled = true;
      try {
        await api(`/api/subscriptions/login/${encodeURIComponent(loginId)}/redirect`, { method: "POST", body: { redirect: v } });
        statusEl.textContent = window.t("sub_finishing");
      } catch (e) {
        uiToast(e.message, "error", 4200);
      } finally {
        go.disabled = false;
      }
    };
    go.onclick = submit;
    inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } };
    row.appendChild(inp);
    row.appendChild(go);
    det.appendChild(row);
    body.appendChild(det);
    if (!opts.fresh && lg.returning) {
      const other = document.createElement("button");
      other.type = "button";
      other.className = "sub-link-btn small";
      other.textContent = window.t("sub_different_account");
      other.onclick = () => { close(true); startSubscriptionSignIn(prov, { fresh: true }); };
      body.appendChild(other);
    }
    statusEl.textContent = window.t("sub_waiting");
  };

  const renderDevice = (lg) => {
    body.innerHTML = "";
    const step1 = document.createElement("div");
    step1.className = "muted small";
    step1.textContent = window.t("sub_device_step");
    body.appendChild(step1);
    const codeRow = document.createElement("div");
    codeRow.className = "sub-code-row";
    const code = document.createElement("span");
    code.className = "sub-user-code mono";
    code.textContent = lg.user_code || "";
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "remote-mini-btn";
    copy.textContent = window.t("copy") || "Copy";
    copy.onclick = async () => { await copyText(lg.user_code || ""); uiToast(window.t("sub_code_copied"), "success", 1600); };
    codeRow.appendChild(code);
    codeRow.appendChild(copy);
    body.appendChild(codeRow);
    const open = document.createElement("a");
    open.className = "btn-primary sub-open-btn";
    open.href = lg.verification_uri_complete || lg.verification_uri;
    open.target = "_blank";
    open.rel = "noopener noreferrer";
    open.textContent = window.t("sub_open_page").replace("{url}", (lg.verification_uri || "").replace(/^https?:\/\//, ""));
    open.onclick = () => copyText(lg.user_code || "");
    body.appendChild(open);
    statusEl.textContent = window.t("sub_waiting");
  };

  (async () => {
    try {
      const res = await api(`/api/subscriptions/${encodeURIComponent(prov.id)}/login`, { method: "POST", body: { fresh: Boolean(opts.fresh) } });
      if (closed) {
        try { await api(`/api/subscriptions/login/${encodeURIComponent(res.login.login_id)}`, { method: "DELETE" }); } catch (_) {}
        return;
      }
      const lg = res.login || {};
      loginId = lg.login_id;
      if (lg.flow === "device") renderDevice(lg);
      else renderBrowser(lg);
      timer = setTimeout(poll, 2000);
    } catch (e) {
      showError(e.message);
    }
  })();
}

function renderSubscriptionCard(prov) {
  const card = document.createElement("div");
  card.className = `prov-vault-card sub-card ${prov.configured ? "configured" : ""} ${prov.needs_reauth ? "reauth" : ""}`;
  const cnt = (prov.models || []).length;
  card.innerHTML = `
    <div class="prov-vault-head">
      <span class="prov-vault-name">
        <span class="remote-status-dot ${prov.configured && !prov.needs_reauth ? "on" : ""}"></span>
        <span>${escapeHtml(prov.name)}</span>
      </span>
      <span class="sub-state"></span>
    </div>
    <div class="prov-vault-sub sub-plan-line"></div>
  `;
  const st = card.querySelector(".sub-state");
  if (prov.needs_reauth) st.innerHTML = `<span class="sub-badge warn">${escapeHtml(window.t("sub_reauth"))}</span>`;
  else if (prov.configured) st.innerHTML = `<span class="remote-key-hint">${escapeHtml(prov.key_hint || window.t("sub_connected"))}</span>`;
  else st.innerHTML = `<span class="muted small">${escapeHtml(window.t("sub_not_connected"))}</span>`;
  card.querySelector(".sub-plan-line").textContent = prov.configured
    ? `${cnt} ${window.t("sub_models_ready")}${prov.plan_hint ? " · " + prov.plan_hint : ""}`
    : (prov.plan_hint || "");
  if (prov.notice && !prov.configured) {
    const n = document.createElement("div");
    n.className = "sub-notice small";
    n.textContent = prov.notice;
    card.appendChild(n);
  }
  const row = document.createElement("div");
  row.className = "remote-key-row";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = prov.configured && !prov.needs_reauth ? "btn-ghost small" : "btn-primary small";
  btn.textContent = prov.configured && !prov.needs_reauth ? window.t("sub_switch_account") : (prov.signin_label || window.t("sub_signin_btn"));
  btn.onclick = () => startSubscriptionSignIn(prov, { fresh: Boolean(prov.configured && !prov.needs_reauth) });
  if (!(prov.configured && !prov.needs_reauth)) btn.classList.add("sub-signin-btn");
  row.appendChild(btn);
  if (prov.configured) {
    const refBtn = document.createElement("button");
    refBtn.type = "button";
    refBtn.className = "remote-mini-btn";
    refBtn.title = "Refresh live models";
    refBtn.textContent = "↻";
    refBtn.onclick = async () => {
      try {
        const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/refresh`, { method: "POST" });
        uiToast(`${prov.name}: ${res.provider?.models?.length || 0} models synced`, "success", 2200);
        afterSubscriptionChange(res);
      } catch (e) {
        uiToast(e.message, "error");
      }
    };
    const outBtn = document.createElement("button");
    outBtn.type = "button";
    outBtn.className = "remote-mini-btn danger";
    outBtn.textContent = window.t("sub_signout_btn");
    outBtn.onclick = () => signOutSubscription(prov);
    row.appendChild(refBtn);
    row.appendChild(outBtn);
  }
  if (prov.configured && prov.usage_url) {
    const u = document.createElement("a");
    u.className = "sub-docs-link small";
    u.href = prov.usage_url;
    u.target = "_blank";
    u.rel = "noopener noreferrer";
    u.textContent = window.t("sub_manage_usage");
    row.appendChild(u);
  }
  if (prov.docs_url) {
    const a = document.createElement("a");
    a.className = "sub-docs-link small";
    a.href = prov.docs_url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = window.t("sub_about");
    row.appendChild(a);
  }
  card.appendChild(row);
  return card;
}

function renderKeyGuide(prov) {
  const steps = prov.key_guide || [];
  if (!steps.length) return null;
  const det = document.createElement("details");
  det.className = "key-guide";
  const sum = document.createElement("summary");
  sum.textContent = window.t("key_guide_title");
  det.appendChild(sum);
  const ol = document.createElement("ol");
  for (const s of steps) {
    const li = document.createElement("li");
    // Steps may contain one link written as [text](https://…)
    const m = /\[([^\]]+)\]\((https:\/\/[^)\s]+)\)/.exec(s);
    if (m) {
      li.appendChild(document.createTextNode(s.slice(0, m.index)));
      const a = document.createElement("a");
      a.href = m[2];
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = m[1];
      li.appendChild(a);
      li.appendChild(document.createTextNode(s.slice(m.index + m[0].length)));
    } else {
      li.textContent = s;
    }
    ol.appendChild(li);
  }
  det.appendChild(ol);
  return det;
}

function formatInlineCodeText(text) {
  return escapeHtml(String(text || "")).replace(/`([^`]+)`/g, '<code class="cli-inline-code">$1</code>');
}

function renderCliProviderCard(prov) {
  const card = document.createElement("div");
  card.className = `prov-vault-card ${prov.configured ? "configured" : ""}`;
  card.innerHTML = `
    <div class="prov-vault-head">
      <span class="prov-vault-name">
        <span class="remote-status-dot ${prov.configured ? "on" : ""}"></span>
        <span>${escapeHtml(prov.name)}</span>
      </span>
      <span style="display:inline-flex;align-items:center;gap:6px;">
        ${prov.configured
          ? `<span class="remote-key-hint" title="${escapeHtml(prov.exe || "")}">${escapeHtml(prov.key_hint || window.t("cli_installed") || "Installed")}</span>`
          : `<span class="muted small">${escapeHtml(window.t("cli_not_installed") || "Not installed")}</span>`}
      </span>
    </div>
    <div class="prov-vault-sub">${formatInlineCodeText(prov.account_hint || "")}</div>
    ${prov.exe
      ? `<div class="prov-vault-sub mono" style="font-size:10.5px;opacity:0.8;word-break:break-all;">${escapeHtml(prov.exe)}</div>`
      : `<div class="prov-vault-sub mono" style="font-size:10.5px;opacity:0.85;">${escapeHtml(prov.install_hint || "")}</div>`}
    <div class="prov-vault-sub" style="font-size:11px;opacity:0.9;">${formatInlineCodeText(prov.login_hint || "")}${prov.docs_url ? ` · <a class="cli-docs-link" href="${escapeHtml(prov.docs_url)}" target="_blank" rel="noopener noreferrer">Docs ↗</a>` : ""}</div>
  `;
  const row = document.createElement("div");
  row.className = "remote-key-row";
  const pathInp = document.createElement("input");
  pathInp.type = "text";
  pathInp.autocomplete = "off";
  pathInp.spellcheck = false;
  pathInp.placeholder = window.t("cli_path_placeholder") || `Custom path to ${prov.exe_name} (optional)…`;
  pathInp.value = prov.custom_exe || "";
  const detectBtn = document.createElement("button");
  detectBtn.type = "button";
  detectBtn.className = "btn-primary small";
  detectBtn.textContent = window.t("cli_detect") || "Detect";
  const doDetect = async () => {
    detectBtn.disabled = true;
    detectBtn.textContent = "…";
    try {
      const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/cli-config`, {
        method: "POST",
        body: { exe: pathInp.value.trim() },
      });
      state.remoteProviders = res.providers || state.remoteProviders;
      const ok = res.provider?.configured;
      uiToast(ok ? `💻 ${prov.name} detected (${res.provider.exe})` : `${prov.name} (\`${prov.exe_name}\`) not found`, ok ? "success" : "warn", 3200);
      renderSettingsProvidersVault();
    } catch (err) {
      uiToast(err.message || String(err), "error");
      detectBtn.disabled = false;
      detectBtn.textContent = window.t("cli_detect") || "Detect";
    }
  };
  detectBtn.onclick = doDetect;
  pathInp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); doDetect(); } };
  row.appendChild(pathInp);
  row.appendChild(detectBtn);
  card.appendChild(row);
  return card;
}

function renderSettingsProvidersVault() {
  const grid = $("settings-providers-grid");
  if (!grid) return;
  const allProviders = state.remoteProviders || [];
  grid.innerHTML = "";
  const subGrid = $("settings-subscriptions-grid");
  if (subGrid) subGrid.innerHTML = "";
  const cliGrid = $("settings-cli-grid");
  if (cliGrid) cliGrid.innerHTML = "";
  if (!allProviders.length) {
    grid.innerHTML = `<div class="muted small">Loading providers…</div>`;
    return;
  }
  for (const prov of allProviders.filter(isSubscriptionProvider)) {
    (subGrid || grid).appendChild(renderSubscriptionCard(prov));
  }
  for (const prov of allProviders.filter(isCliProvider)) {
    (cliGrid || grid).appendChild(renderCliProviderCard(prov));
  }
  const providers = allProviders.filter((p) => !isSubscriptionProvider(p) && !isCliProvider(p));
  for (const prov of providers) {
    const card = document.createElement("div");
    card.className = `prov-vault-card ${prov.configured ? "configured" : ""}`;
    const effLabels = (prov.effort_levels || []).map((e) => e.label).join(" · ");
    const cnt = (prov.models || []).length;
    card.innerHTML = `
      <div class="prov-vault-head">
        <span class="prov-vault-name">
          <span class="remote-status-dot ${prov.configured ? "on" : ""}"></span>
          <span>${escapeHtml(prov.name)}</span>
        </span>
        <span style="display:inline-flex;align-items:center;gap:6px;">
          ${prov.configured
            ? `<span class="remote-key-hint">${escapeHtml(prov.key_hint || "Saved")}</span>`
            : `<span class="muted small">Not set</span>`}
        </span>
      </div>
      <div class="prov-vault-sub">
        ${prov.configured ? `${cnt} models active` : `Docs: ${escapeHtml(prov.docs_hint || prov.base_url)}`}
        ${effLabels ? ` · Effort: ${escapeHtml(effLabels)}` : ""}
      </div>
    `;
    let baseInp = null;
    if (prov.needs_base_url) {
      baseInp = document.createElement("input");
      baseInp.type = "text";
      baseInp.autocomplete = "off";
      baseInp.spellcheck = false;
      baseInp.setAttribute("data-lpignore", "true");
      baseInp.placeholder = "Base URL (https://api.example.com/v1)";
      baseInp.value = prov.base_url || "";
      card.appendChild(baseInp);
    }
    const row = document.createElement("div");
    row.className = "remote-key-row";
    const keyInp = document.createElement("input");
    keyInp.type = "text";
    keyInp.className = "secret-mask";
    keyInp.autocomplete = "off";
    keyInp.spellcheck = false;
    keyInp.setAttribute("data-lpignore", "true");
    keyInp.setAttribute("data-1p-ignore", "true");
    keyInp.placeholder = prov.configured ? `Replace key (${prov.key_hint})…` : (prov.key_placeholder || "Paste API key…");

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn-primary small";
    saveBtn.textContent = "Save";
    const doSave = async () => {
      const apiKey = keyInp.value.trim();
      const baseUrl = baseInp ? baseInp.value.trim() : null;
      if (!prov.needs_base_url && !apiKey) { keyInp.focus(); return; }
      saveBtn.disabled = true;
      saveBtn.textContent = "…";
      try {
        const body = { api_key: apiKey };
        if (baseUrl !== null) body.base_url = baseUrl;
        const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/key`, { method: "POST", body });
        keyInp.value = "";
        state.remoteProviders = res.providers || state.remoteProviders;
        uiToast(`🔐 ${prov.name} saved (${res.provider?.models?.length || 0} models)`, "success", 2800);
        renderSettingsProvidersVault();
        renderEditorBackendModels(false);
      } catch (e) {
        uiToast(e.message, "error");
        saveBtn.disabled = false;
        saveBtn.textContent = "Save";
      }
    };
    saveBtn.onclick = doSave;
    keyInp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); doSave(); } };
    row.appendChild(keyInp);
    row.appendChild(saveBtn);
    if (prov.configured) {
      const refBtn = document.createElement("button");
      refBtn.type = "button";
      refBtn.className = "remote-mini-btn";
      refBtn.title = "Refresh live models";
      refBtn.textContent = "↻";
      refBtn.onclick = async () => {
        const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/refresh`, { method: "POST" });
        state.remoteProviders = res.providers || state.remoteProviders;
        uiToast(`${prov.name}: ${res.provider?.models?.length || 0} models synced`, "success", 2200);
        renderSettingsProvidersVault();
      };
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "remote-mini-btn danger";
      delBtn.title = "Remove encrypted key";
      delBtn.textContent = "🗑";
      delBtn.onclick = async () => {
        if (!(await uiConfirm(`Remove encrypted key for ${prov.name}?`, { title: prov.name, danger: true }))) return;
        const res = await api(`/api/providers/${encodeURIComponent(prov.id)}/key`, { method: "DELETE" });
        state.remoteProviders = res.providers || [];
        renderSettingsProvidersVault();
        renderEditorBackendModels(false);
      };
      row.appendChild(refBtn);
      row.appendChild(delBtn);
    }
    card.appendChild(row);
    const guide = renderKeyGuide(prov);
    if (guide) card.appendChild(guide);
    grid.appendChild(card);
  }
}

function renderEditorBackendModels(autoSwitchModel = false) {
  const backend = ($("ed-backend")?.value || "ollama").trim();
  const dl = $("installed-models-list");
  const modelSel = $("ed-model-select");
  const modelInp = $("ed-model");
  const panel = $("ed-remote-key-panel");
  const isRemote = isRemoteBackend(backend);

  const localModels = [...(state.system?.available_models?.ollama || [])]
    .sort((a, b) => (Number(b.size_gb) || 0) - (Number(a.size_gb) || 0))
    .map((m) => ({
      name: m.name,
      label: m.size_gb ? `${m.name} (${m.size_gb} GB)` : m.name,
      tier: "",
    }));
  const prov = (state.remoteProviders || []).find((p) => p.id === backend);
  const srcModels = isRemote ? (prov?.models || []) : localModels;

  if (dl) {
    dl.innerHTML = "";
    for (const m of srcModels) {
      const opt = document.createElement("option");
      opt.value = m.name;
      opt.label = m.label || m.name;
      dl.appendChild(opt);
    }
  }

  let curVal = (modelInp?.value || "").trim();
  if (autoSwitchModel && modelInp) {
    const names = srcModels.map((m) => m.name);
    if (names.length && (!curVal || !names.includes(curVal))) {
      curVal = names[0];
      modelInp.value = curVal;
    }
  }

  // Clean human-named dropdown `<select id="ed-model-select">` (sorted Strongest -> Fastest, NO raw date IDs!)
  if (modelSel) {
    modelSel.innerHTML = "";
    if (!srcModels.length && isRemote && !prov?.configured) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = isSubscriptionProvider(prov)
        ? `Sign in to ${prov?.name || backend} below to load models…`
        : `Enter ${prov?.name || backend} API key below to load models…`;
      modelSel.appendChild(opt);
    } else {
      for (const m of srcModels) {
        const opt = document.createElement("option");
        opt.value = m.name;
        const nice = m.label || formatModelDisplayName(backend, m.name);
        opt.textContent = m.tier ? `${nice}  ·  ${m.tier}` : nice;
        modelSel.appendChild(opt);
      }
    }
    const customOpt = document.createElement("option");
    customOpt.value = "__custom__";
    customOpt.textContent = "✏️ Custom model ID…";
    modelSel.appendChild(customOpt);

    if (curVal && srcModels.some((m) => m.name === curVal)) {
      modelSel.value = curVal;
      modelInp?.classList.add("hidden");
    } else if (!curVal && srcModels.length) {
      modelSel.value = srcModels[0].name;
      if (modelInp) modelInp.value = srcModels[0].name;
      modelInp?.classList.add("hidden");
    } else {
      modelSel.value = "__custom__";
      modelInp?.classList.remove("hidden");
    }
  }

  if (!panel) return;
  if (!isRemote) {
    panel.classList.add("hidden");
    return;
  }
  panel.classList.remove("hidden");
  const titleEl = $("ed-rk-title");
  const statusEl = $("ed-rk-status");
  const baseRow = $("ed-rk-base-row");
  const baseInp = $("ed-rk-base-input");
  const keyInp = $("ed-rk-key-input");
  const delBtn = $("ed-rk-delete-btn");

  const provName = prov?.name || backend;
  if (titleEl) titleEl.textContent = `☁️ ${provName} — Encrypted API Key`;
  if (statusEl) {
    statusEl.textContent = prov?.configured
      ? `🟢 Encrypted key active (${prov.key_hint || "saved"}) · ${srcModels.length} models synced · AES-Fernet at rest`
      : `⚠️ API key required for ${provName}. Enter below — encrypted locally with AES-Fernet.`;
  }
  if (baseRow) baseRow.classList.toggle("hidden", !prov?.needs_base_url);
  if (baseInp && prov?.needs_base_url && document.activeElement !== baseInp) {
    baseInp.value = prov.base_url || "";
  }
  if (keyInp) {
    keyInp.placeholder = prov?.configured
      ? `Replace saved key (${prov.key_hint || "••••"})…`
      : (prov?.key_placeholder || "Paste API key…");
  }
  if (delBtn) delBtn.classList.toggle("hidden", !prov?.configured);

  // Subscription providers: a sign-in button instead of the key field
  const keyRow = keyInp ? keyInp.closest(".remote-key-row") : null;
  const isSub = isSubscriptionProvider(prov);
  if (keyRow) keyRow.classList.toggle("hidden", isSub);
  let subRow = $("ed-sub-row");
  if (isSub) {
    if (!subRow) {
      subRow = document.createElement("div");
      subRow.id = "ed-sub-row";
      subRow.className = "remote-key-row";
      panel.appendChild(subRow);
    }
    subRow.classList.remove("hidden");
    subRow.innerHTML = "";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = prov.configured && !prov.needs_reauth ? "btn-ghost small" : "btn-primary small";
    btn.textContent = prov.configured && !prov.needs_reauth ? window.t("sub_switch_account") : (prov.signin_label || window.t("sub_signin_btn"));
    btn.onclick = () => startSubscriptionSignIn(prov);
    subRow.appendChild(btn);
    if (titleEl) titleEl.textContent = `🔑 ${provName}`;
    if (statusEl) {
      statusEl.textContent = prov.needs_reauth
        ? window.t("sub_reauth")
        : prov.configured
          ? `🟢 ${prov.key_hint || window.t("sub_connected")} · ${srcModels.length} ${window.t("sub_models_ready")}`
          : (prov.plan_hint || "");
    }
    if (delBtn) delBtn.classList.add("hidden");
  } else if (subRow) {
    subRow.classList.add("hidden");
  }
}

function populateEditor(pid) {
  const p = state.personas.find((x) => x.id === pid);
  if (!p) return;
  state.editingPersonaId = pid;
  for (const b of $("editor-tabs").children) {
    b.className = b.textContent.includes(p.command) ? "btn-primary small" : "btn-ghost small";
  }
  $("ed-name").value = p.name;
  $("ed-emoji").value = p.emoji;
  $("ed-backend").value = p.backend;
  $("ed-model").value = p.model;
  $("ed-temp").value = p.temperature;
  $("ed-temp-val").textContent = p.temperature;
  $("ed-max-tools").value = p.max_tool_calls;
  $("ed-tts-engine").value = p.tts_engine === "auto" ? "auto" : normalizeTtsEngine(p.tts_engine);
  const edVoice = $("ed-tts-voice");
  if (edVoice) {
    if (p.tts_voice && ![...edVoice.options].some((o) => o.value === p.tts_voice)) {
      const opt = document.createElement("option");
      opt.value = p.tts_voice;
      opt.textContent = p.tts_voice;
      edVoice.appendChild(opt);
    }
    edVoice.value = p.tts_voice || "woman";
  }
  $("ed-tool-groups").value = (p.tool_groups || []).join(", ");
  $("ed-prompt").value = p.system_prompt;
  renderEditorBackendModels(false);
}

async function savePersonaEdits() {
  const groups = $("ed-tool-groups").value.split(",").map((s) => s.trim()).filter(Boolean);
  const patch = {
    name: $("ed-name").value.trim(),
    emoji: $("ed-emoji").value.trim(),
    backend: $("ed-backend").value,
    model: $("ed-model").value.trim(),
    temperature: parseFloat($("ed-temp").value),
    max_tool_calls: parseInt($("ed-max-tools").value, 10) || 0,
    tts_engine: $("ed-tts-engine").value,
    tts_voice: $("ed-tts-voice").value.trim(),
    tool_groups: groups,
    system_prompt: $("ed-prompt").value,
  };
  const res = await api(`/api/personas/${state.editingPersonaId}`, { method: "PUT", body: patch });
  const freedNote = Array.isArray(res?.unloaded_models) && res.unloaded_models.length
    ? ` (freed VRAM: ${res.unloaded_models.join(", ")})`
    : "";
  $("ed-save-status").textContent = `✅ ${window.t("ed_saved")}${freedNote}`;
  if (freedNote) {
    loadSystemStatus().catch(() => {});
    uiToast(`Model updated${freedNote}`, "success", 3200);
  }
  setTimeout(() => ($("ed-save-status").textContent = ""), 3000);
  await loadPersonas();
  if (state.editingPersonaId === state.activePersonaId) {
    if (patch.tts_engine && patch.tts_engine !== "auto") localStorage.setItem("my_assistant_tts_engine", normalizeTtsEngine(patch.tts_engine));
    if (patch.tts_voice) localStorage.setItem("my_assistant_tts_voice", patch.tts_voice);
    refreshActivePersonaHeader();
    resetAllMessageAudios();
  }
}

async function applyTtsToAllPersonas() {
  const eng = $("ed-tts-engine").value;
  const voice = $("ed-tts-voice").value.trim();
  for (const p of state.personas) {
    await api(`/api/personas/${p.id}`, { method: "PUT", body: { tts_engine: eng, tts_voice: voice } });
  }
  if (eng && eng !== "auto") localStorage.setItem("my_assistant_tts_engine", normalizeTtsEngine(eng));
  if (voice) localStorage.setItem("my_assistant_tts_voice", voice);
  await loadPersonas();
  refreshActivePersonaHeader();
  resetAllMessageAudios();
  $("ed-save-status").textContent = `✅ ${TTS_LABELS[eng] || eng} (${voice || "default"}) → 4 personas`;
  setTimeout(() => ($("ed-save-status").textContent = ""), 3000);
}

/* ── System Status, VRAM, Voice Lab & Mic STT ────────────────── */

async function loadSystemStatus() {
  const sys = await api("/api/system/status");
  state.system = sys;
  updatePowerUI(sys.ai_powered_on !== false);
  updateGpuDisplay(sys.gpu);
  updateBlenderStatusPill(Boolean(sys.blender_mcp_connected));
  renderQuickModelList();
  renderEditorBackendModels(false);
  if ($("loaded-models-detail")) {
    $("loaded-models-detail").textContent = sys.loaded_models?.length
      ? window.t("vram_loaded").replace("{models}", sys.loaded_models.join(", "))
      : window.t("vram_idle");
  }
  const chBox = $("channels-detail");
  if (chBox) {
    chBox.innerHTML = "";
    for (const [name, info] of Object.entries(sys.channels || {})) {
      const line = document.createElement("div");
      line.className = "row-gap";
      const dot = info.connected ? "🟢" : info.enabled ? "🟡" : "⚪";
      const stLabel = info.connected ? window.t("ch_connected") : info.enabled ? window.t("ch_waiting") : window.t("ch_disabled");
      line.innerHTML = `<span>${dot} <strong>${name.toUpperCase()}</strong></span><span class="muted small">${escapeHtml(stLabel)}</span>`;
      chBox.appendChild(line);
    }
  }
}

async function pollGpuLive() {
  if (document.visibilityState === "hidden") return;
  try {
    const res = await api("/api/system/gpu");
    if (res?.gpu) {
      updateGpuDisplay(res.gpu, res.loaded_details || []);
      if (state.system) {
        state.system.gpu = res.gpu;
        state.system.loaded_models = res.loaded_models || [];
      }
      if ($("loaded-models-detail")) {
        const dets = res.loaded_details || [];
        $("loaded-models-detail").textContent = dets.length
          ? window.t("vram_loaded").replace("{models}", dets.map((d) => `${d.name}${d.vram_gb ? ` (${d.vram_gb} GB)` : ""}`).join(", "))
          : window.t("vram_idle");
      }
    }
  } catch (_) {}
}

let _gpuPollTimer = null;
function startGpuLivePolling() {
  if (_gpuPollTimer) return;
  _gpuPollTimer = setInterval(pollGpuLive, 4000);
}

function updateGpuDisplay(gpu, loadedDetails = []) {
  if (!gpu) return;
  state.lastGpu = gpu;
  state.lastGpuLoaded = loadedDetails;
  const pct = Math.min(100, gpu.used_pct || 0);
  const vramTight = Boolean(gpu.available && (pct >= 88 || (typeof gpu.free_mb === "number" && gpu.free_mb <= 1500)));
  document.body.classList.toggle("vram-tight", vramTight);
  if ($("gpu-mini")) {
    const loadedNames = (loadedDetails || []).map((d) => d.name).filter(Boolean);
    const activeSuffix = loadedNames.length ? ` · ${loadedNames[0]}` : "";
    const off = state.aiPoweredOn === false;
    const mem = gpu.available ? `${(gpu.used_mb / 1024).toFixed(1)} / ${(gpu.total_mb / 1024).toFixed(1)} GB` : "";
    $("gpu-mini").textContent = off
      ? `${window.t("pg_local_off_line")}${mem ? ` · ${mem}` : ""}`
      : gpu.available
        ? `${window.t("gpu_mem")} ${mem} (${pct}%) • ${gpu.temp_c}°C${activeSuffix}`
        : "GPU N/A";
    $("gpu-mini").classList.toggle("local-off", off);
    $("gpu-mini").title = loadedDetails?.length
      ? `Active in VRAM: ${loadedDetails.map((d) => `${d.name} (${d.vram_gb} GB VRAM)`).join(", ")}`
      : `${gpu.gpu_name || "GPU"}: ${gpu.used_mb} / ${gpu.total_mb} MB (Util ${gpu.util_pct || 0}%)`;
  }
  const setVramBar = (el) => {
    if (!el) return;
    el.style.width = `${pct}%`;
    el.classList.toggle("high", pct >= 82 && pct < 92);
    el.classList.toggle("critical", pct >= 92);
  };
  setVramBar($("mini-vram-bar"));
  if ($("vram-detail")) {
    $("vram-detail").textContent = gpu.available
      ? `${gpu.gpu_name}: ${gpu.used_mb} / ${gpu.total_mb} MB (${pct}%) • Util ${gpu.util_pct}% • ${gpu.temp_c}°C`
      : "nvidia-smi unavailable";
  }
  setVramBar($("vram-bar"));
}

async function runBenchmark() {
  const box = $("bench-results");
  box.innerHTML = `<div class="muted small">⏳ Generating local TTS samples…</div>`;
  const res = await api("/api/voice/benchmark", {
    method: "POST",
    body: { lang: $("bench-lang").value, text: $("bench-text").value.trim() || null },
  });
  box.innerHTML = "";
  for (const r of res) {
    const row = document.createElement("div");
    row.className = "bench-row";
    if (!r.available) {
      row.innerHTML = `<div><strong>${TTS_LABELS[r.engine] || r.engine}</strong> <span class="muted small">— ${escapeHtml(r.best_for || "")}</span></div><span class="muted small">Unavailable</span>`;
    } else {
      row.innerHTML = `
        <div><strong>${TTS_LABELS[r.engine] || r.engine}</strong> <span class="muted small">(${r.latency_sec}s)</span></div>
        ${r.audio_url ? `<audio controls src="${r.audio_url}"></audio>` : `<span class="error-msg">${escapeHtml(r.error || "Failed")}</span>`}
      `;
    }
    box.appendChild(row);
  }
}

async function toggleMicRecording() {
  const btn = $("mic-btn");
  if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
    state.mediaRecorder.stop();
    btn.classList.remove("recording");
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.audioChunks = [];
    const mr = new MediaRecorder(stream);
    state.mediaRecorder = mr;
    mr.ondataavailable = (e) => state.audioChunks.push(e.data);
    mr.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(state.audioChunks, { type: "audio/webm" });
      const fd = new FormData();
      fd.append("file", blob, "voice.webm");
      const res = await api("/api/voice/stt", { method: "POST", body: fd });
      if (res.text) {
        $("chat-input").value = res.text;
        autoResizeComposer();
        $("voice-reply-toggle").checked = true;
        sendChatMessage(res.lang || null);
      }
    };
    mr.start();
    btn.classList.add("recording");
  } catch (e) {
    uiToast(`Microphone permission error: ${e.message}`, "error");
  }
}

/* ── PIN, Approval & View Navigation ─────────────────────────── */

function refreshWsAuth(token) {
  if (token && state.ws && state.ws.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify({ action: "refresh_auth", token }));
  } else {
    connectWebSocket();
  }
}

function openPinModal(targetPid) {
  state.pendingPinTarget = targetPid;
  $("pin-verify-input").value = "";
  $("pin-error").textContent = "";
  $("pin-modal").classList.remove("hidden");
  setTimeout(() => $("pin-verify-input").focus(), 50);
}

function showApprovalModal(data) {
  state.pendingApproval = data;
  $("approval-reason").textContent = data.reason || "High-risk action approval";
  $("approval-args").textContent = JSON.stringify(data.args || {}, null, 2);
  $("approval-modal").classList.remove("hidden");
}

function showSecretPromptModal(data) {
  if (!data || !data.id) return;
  state.pendingSecretReq = data;
  if ($("secret-prompt-desc")) $("secret-prompt-desc").textContent = data.prompt || "Enter secret credential:";
  if ($("secret-prompt-env")) $("secret-prompt-env").textContent = `$${data.env_var || "SECRET"}`;
  const cmdEl = $("secret-prompt-cmd");
  if (cmdEl) {
    if (data.command_preview) {
      cmdEl.textContent = data.command_preview;
      cmdEl.classList.remove("hidden");
    } else {
      cmdEl.textContent = "";
      cmdEl.classList.add("hidden");
    }
  }
  if ($("secret-prompt-input")) $("secret-prompt-input").value = "";
  if ($("secret-prompt-persist")) $("secret-prompt-persist").checked = false;
  $("secret-prompt-modal")?.classList.remove("hidden");
  setTimeout(() => $("secret-prompt-input")?.focus(), 40);
}

async function resolveSecretPrompt(cancelled = false) {
  const req = state.pendingSecretReq;
  if (!req) return;
  const val = cancelled ? "" : ($("secret-prompt-input")?.value || "");
  const persist = Boolean($("secret-prompt-persist")?.checked);
  if (!cancelled && !val) {
    uiToast("Enter a secret value or click Cancel.", "warn");
    $("secret-prompt-input")?.focus();
    return;
  }
  if ($("secret-prompt-input")) $("secret-prompt-input").value = "";
  $("secret-prompt-modal")?.classList.add("hidden");
  state.pendingSecretReq = null;
  try {
    await api(`/api/secrets/resolve/${encodeURIComponent(req.id)}`, {
      method: "POST",
      body: { value: val, cancelled, persist },
    });
    if (!cancelled) {
      uiToast(`🔐 $${req.env_var} injected blindly (hidden from LLM & logs)`, "success", 2800);
    }
  } catch (e) {
    uiToast(`Secret submit error: ${e.message}`, "error");
  }
}

function switchView(viewName) {
  if (viewName === "inbox") setTimeout(refreshInboxChannels, 0);
  state.activeView = viewName;
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  $(`view-${viewName}`)?.classList.add("active");
  $("footer-settings-btn")?.classList.toggle("active", viewName === "settings");
  renderProjectsTree();
  renderSidebarContacts();
  if (viewName === "inbox") { loadContacts(); loadDrafts(); }
  if (viewName === "settings") { switchSettingsTab(state.activeSettingsTab || "general"); }
}

function bindStaticEvents() {
  $("auth-submit").onclick = handleAuthSubmit;
  $("auth-password").onkeydown = (e) => { if (e.key === "Enter") handleAuthSubmit(); };
  $("auth-local-enter-btn").onclick = handleLocalEnter;

  // Settings: Local Access & Password Lock controls
  $("btn-lock-disable").onclick = async () => {
    await api("/api/auth/lock-mode", { method: "POST", body: { enabled: false } });
    state.auth = { ...(state.auth || {}), local_bypass_enabled: true };
    renderLockModeCard();
  };
  $("btn-lock-enable").onclick = async () => {
    await api("/api/auth/lock-mode", { method: "POST", body: { enabled: true } });
    state.auth = { ...(state.auth || {}), local_bypass_enabled: false };
    renderLockModeCard();
  };
  $("btn-lock-now").onclick = async () => {
    await api("/api/auth/lock-mode", { method: "POST", body: { enabled: true } });
    await fetch("/api/auth/logout", { method: "POST" });
    location.reload();
  };

  // Sidebar Top Action (+ New Chat -> Standalone CHATS!), Search, Collapse Toggle, Pinned & Archived Sections
  $("footer-new-chat-btn").onclick = () => createStandaloneChat();
  const sbSearchInp = $("sidebar-search-input");
  const sbSearchClr = $("sidebar-search-clear");
  if (sbSearchInp) {
    sbSearchInp.addEventListener("input", () => setSidebarSearch(sbSearchInp.value));
    sbSearchInp.addEventListener("focus", () => syncSidebarSearchChrome());
    sbSearchInp.addEventListener("blur", () => syncSidebarSearchChrome());
    sbSearchInp.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (state.sidebarSearch) setSidebarSearch("");
        sbSearchInp.blur();
      }
    });
  }
  if (sbSearchClr) {
    sbSearchClr.onclick = () => {
      setSidebarSearch("");
      sbSearchInp?.focus();
    };
  }
  const sbFilterBtn = $("sidebar-filter-btn");
  if (sbFilterBtn) {
    sbFilterBtn.onclick = () => {
      state.sidebarFilterOpen = !state.sidebarFilterOpen;
      renderSidebarFilterUI();
    };
  }
  const sfResetBtn = $("sf-reset-btn");
  if (sfResetBtn) sfResetBtn.onclick = () => resetSidebarFilters();
  document.querySelectorAll("#sf-date-pills [data-sf-date]").forEach((el) => {
    el.onclick = () => {
      const f = _sf();
      f.date = el.dataset.sfDate || "all";
      f.dateFrom = "";
      f.dateTo = "";
      applySidebarFilters();
    };
  });
  const sfFrom = $("sf-date-from");
  const sfTo = $("sf-date-to");
  const onCustomDate = () => {
    const f = _sf();
    f.dateFrom = sfFrom?.value || "";
    f.dateTo = sfTo?.value || "";
    f.date = (f.dateFrom || f.dateTo) ? "custom" : "all";
    applySidebarFilters();
  };
  sfFrom?.addEventListener("change", onCustomDate);
  sfTo?.addEventListener("change", onCustomDate);
  document.querySelectorAll("#sf-status-pills [data-sf-flag]").forEach((el) => {
    el.onclick = () => {
      const key = el.dataset.sfFlag;
      const f = _sf();
      f[key] = !f[key];
      applySidebarFilters();
    };
  });
  document.querySelectorAll("#sf-sort-pills [data-sf-sort]").forEach((el) => {
    el.onclick = () => {
      _sf().sort = el.dataset.sfSort || "newest";
      applySidebarFilters();
    };
  });
  document.querySelectorAll("#sf-view-pills [data-sf-view]").forEach((el) => {
    el.onclick = () => {
      _sf().view = el.dataset.sfView || "grouped";
      applySidebarFilters();
    };
  });
  renderSidebarFilterUI();
  $("sidebar-toggle-btn").onclick = () => toggleSidebarCollapsed();
  $("pinned-toggle-btn").onclick = () => {
    state.pinnedCollapsed = !state.pinnedCollapsed;
    localStorage.setItem("my_assistant_pinned_collapsed", state.pinnedCollapsed ? "1" : "0");
    $("pinned-toggle-btn")?.classList.toggle("collapsed", state.pinnedCollapsed);
    $("pinned-chats-list")?.classList.toggle("collapsed", state.pinnedCollapsed);
  };
  $("archived-toggle-btn").onclick = () => {
    state.archivedCollapsed = !state.archivedCollapsed;
    localStorage.setItem("my_assistant_archived_collapsed", state.archivedCollapsed ? "1" : "0");
    $("archived-toggle-btn")?.classList.toggle("collapsed", state.archivedCollapsed);
    $("archived-items-list")?.classList.toggle("collapsed", state.archivedCollapsed);
  };
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || (e.ctrlKey && e.altKey)) && e.key.toLowerCase() === "n") {
      e.preventDefault();
      createStandaloneChat();
    } else if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
      const inp = $("sidebar-search-input");
      if (!inp) return;
      e.preventDefault();
      if (state.sidebarCollapsed) toggleSidebarCollapsed(false);
      inp.focus();
      inp.select();
    } else if (e.key === "Escape" && state.sidebarFilterOpen && !state.projCtxMenuProject && !state.ctxMenuSession) {
      state.sidebarFilterOpen = false;
      renderSidebarFilterUI();
    }
  });

  // Floating Project Context Menu + Open In Submenu (Images #6 & #7)
  $("pctx-act-open").onmouseenter = () => positionProjectOpenSubmenu();
  $("pctx-act-open").onclick = (e) => { e.stopPropagation(); positionProjectOpenSubmenu(); };
  ["pctx-act-pin", "pctx-act-rename", "pctx-act-folder", "pctx-act-archive", "pctx-act-delete"].forEach((id) => {
    $(id)?.addEventListener("mouseenter", () => {
      $("project-open-submenu")?.classList.add("hidden");
      $("pctx-act-open")?.classList.remove("active-sub");
    });
  });
  $("pctx-open-fm").onclick = () => execProjectContextAction("open_fm");
  $("pctx-open-term").onclick = () => execProjectContextAction("open_term");
  $("pctx-open-vscode").onclick = () => execProjectContextAction("open_vscode");
  $("pctx-open-copy").onclick = () => execProjectContextAction("open_copy");
  $("pctx-act-pin").onclick = () => execProjectContextAction("pin");
  $("pctx-act-rename").onclick = () => execProjectContextAction("rename");
  $("pctx-act-folder").onclick = () => execProjectContextAction("change_folder");
  $("pctx-act-archive").onclick = () => execProjectContextAction("archive");
  $("pctx-act-delete").onclick = () => execProjectContextAction("delete");
  document.addEventListener("keydown", (e) => {
    if (!state.projCtxMenuProject) return;
    const k = e.key.toLowerCase();
    if (k === "escape") { closeProjectContextMenu(); return; }
    const subOpen = !$("project-open-submenu")?.classList.contains("hidden");
    if (subOpen) {
      const subMap = { "1": "open_fm", "2": "open_term", "3": "open_vscode", "4": "open_copy" };
      if (subMap[k]) { e.preventDefault(); execProjectContextAction(subMap[k]); return; }
    }
    const pMap = { p: "pin", r: "rename", a: "archive", d: "delete" };
    if (pMap[k]) { e.preventDefault(); execProjectContextAction(pMap[k]); }
  });

  // Floating Per-Chat Context Menu actions + keyboard shortcuts
  $("ctx-act-pin").onclick = () => execChatContextAction("pin");
  $("ctx-act-unread").onclick = () => execChatContextAction("unread");
  $("ctx-act-rename").onclick = () => execChatContextAction("rename");
  $("ctx-act-fork").onclick = () => execChatContextAction("fork");
  $("ctx-act-move").onclick = (e) => { e.stopPropagation(); execChatContextAction("move"); };
  $("ctx-act-compact").onclick = () => execChatContextAction("compact");
  $("ctx-act-export").onclick = () => execChatContextAction("export");
  $("ctx-act-checkpoints").onclick = () => execChatContextAction("checkpoints");
  $("ctx-act-archive").onclick = () => execChatContextAction("archive");
  $("ctx-act-delete").onclick = () => execChatContextAction("delete");
  document.addEventListener("keydown", (e) => {
    if (!state.ctxMenuSession) return;
    const k = e.key.toLowerCase();
    if (k === "escape") { closeChatContextMenu(); return; }
    const map = { p: "pin", u: "unread", r: "rename", f: "fork", a: "archive", d: "delete" };
    if (map[k]) { e.preventDefault(); execChatContextAction(map[k]); }
  });

  // View triggers (Sidebar Inbox header/icon, Footer Settings, Back-to-Chat)
  $("btn-open-inbox").onclick = () => switchView("inbox");
  $("sidebar-inbox-open-icon").onclick = () => switchView("inbox");
  $("footer-settings-btn").onclick = () => switchView("settings");
  $("inbox-back-chat-btn").onclick = () => switchView("chat");
  $("settings-back-chat-btn").onclick = () => switchView("chat");

  document.querySelectorAll(".settings-tab[data-settings-tab]").forEach((b) => {
    b.onclick = () => switchSettingsTab(b.dataset.settingsTab);
  });

  // UI Language switcher (10 languages, live instant switch)
  $("ui-language-select").onchange = () => {
    const lang = window.setUiLang($("ui-language-select").value);
    api("/api/system/ui-lang", { method: "POST", body: { lang } }).catch(() => {});
    refreshActivePersonaHeader();
    renderSidebarFilterUI();
    renderProjectsTree();
    renderAgentChats();
    renderSidebarFlatResults();
    renderSidebarContacts();
    renderSidebarActions();
    renderContactsList();
    state._chatFinder?.syncLabels();
    state._inboxFinder?.syncLabels();
    state._agFinder?.syncLabels();
    renderVoiceProfilesCard();
    renderLockModeCard();
    syncEffortAndPermUI();
    updatePowerUI(state.aiPoweredOn);
    if (state.selectedContactId) {
      const sel = (state.contacts || []).find((c) => c.id === state.selectedContactId);
      if (sel) renderContactDetail(sel, false);
    }
    if (state.activeView === "inbox") refreshInboxChannels();
    if (state.activeView === "settings") {
      loadSystemStatus();
      if (state.activeSettingsTab === "schedules") loadSchedules();
      if (state.activeSettingsTab === "providers") loadRemoteProviders();
    }
  };

  // Power ON/OFF & Emergency Stop
  $("sidebar-power-btn").onclick = () => setAiPower(!state.aiPoweredOn);
  $("standby-wake-btn").onclick = () => setAiPower(true);
  $("settings-power-on-btn").onclick = () => setAiPower(true);
  $("settings-power-off-btn").onclick = () => setAiPower(false);
  $("btn-unload-vram-now").onclick = () => setAiPower(false);
  $("kill-switch-btn").onclick = triggerEmergencyStop;
  $("shutdown-btn").onclick = openShutdownDialog;
  $("about-check-btn").onclick = checkForUpdates;
  $("btn-side-chat").onclick = () => ($("side-chat-panel").classList.contains("hidden") ? openSideChat() : closeSideChat());
  $("side-chat-close").onclick = closeSideChat;
  $("side-chat-send").onclick = sendSideChat;
  $("side-chat-attach-btn").onclick = () => $("side-chat-file-input").click();
  $("side-chat-file-input").onchange = (e) => {
    uploadSideAttachments(e.target.files);
    e.target.value = "";
  };
  $("side-chat-input").addEventListener("paste", (e) => {
    const pasted = [];
    for (const item of e.clipboardData?.items || []) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f) pasted.push(f);
      }
    }
    if (pasted.length) {
      e.preventDefault();
      uploadSideAttachments(pasted);
    }
  });
  {
    // Drops on the side chat go to the side chat, not to the main chat behind it
    const panel = $("side-chat-panel");
    let depth = 0;
    panel.addEventListener("dragenter", (e) => { e.preventDefault(); e.stopPropagation(); depth += 1; panel.classList.add("drop-active"); });
    panel.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
    panel.addEventListener("dragleave", (e) => { e.stopPropagation(); depth = Math.max(0, depth - 1); if (!depth) panel.classList.remove("drop-active"); });
    panel.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      depth = 0;
      panel.classList.remove("drop-active");
      if (e.dataTransfer?.files?.length) uploadSideAttachments(e.dataTransfer.files);
    });
  }
  $("side-chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      sendSideChat();
    }
  });
  $("about-update-btn").onclick = openUpdateModal;
  $("sidebar-update-badge").onclick = openUpdateModal;
  $("update-modal-apply").onclick = applyUpdate;
  $("update-modal-later").onclick = closeUpdateModal;
  $("update-modal-x").onclick = closeUpdateModal;
  bindPowerGroup();
  $("shutdown-cancel").onclick = closeShutdownDialog;
  $("shutdown-cancel-x").onclick = closeShutdownDialog;
  $("shutdown-confirm").onclick = confirmShutdown;

  // Popovers (Voice + Header Add-to-Project + Composer +, Persona, Project, Context Window, Model/Effort, Permission Mode)
  $("btn-voice-popover").onclick = (e) => { e.stopPropagation(); togglePopover("voice-popover", "btn-voice-popover"); };
  $("hdr-add-proj-btn").onclick = (e) => { e.stopPropagation(); togglePopover("hdr-add-proj-menu", "hdr-add-proj-btn", renderHdrAddToProjMenu); };
  $("composer-plus-btn").onclick = (e) => { e.stopPropagation(); togglePopover("composer-plus-menu", "composer-plus-btn"); };
  $("btn-persona-picker").onclick = (e) => { e.stopPropagation(); togglePopover("persona-picker-menu", "btn-persona-picker", renderPersonaPickerMenu); };
  $("btn-project-picker").onclick = (e) => { e.stopPropagation(); togglePopover("project-picker-menu", "btn-project-picker", renderProjectPickerMenu); };
  $("btn-context-picker").onclick = (e) => { e.stopPropagation(); togglePopover("context-picker-menu", "btn-context-picker", loadContextStats); };
  $("btn-model-picker").onclick = (e) => {
    e.stopPropagation();
    togglePopover("model-picker-menu", "btn-model-picker", () => {
      const eff = getActiveChatModelConfig();
      state.modelPickerTab = isCliBackend(eff.backend) ? "cli" : (isRemoteBackend(eff.backend) ? "remote" : "local");
      if (isRemoteBackend(eff.backend)) state.expandedRemoteProvider = eff.backend;
      renderQuickModelList();
      loadRemoteProviders();
    });
  };
  $("model-tab-local").onclick = (e) => {
    e.stopPropagation();
    state.modelPickerTab = "local";
    renderQuickModelList();
  };
  $("model-tab-remote").onclick = (e) => {
    e.stopPropagation();
    state.modelPickerTab = "remote";
    renderQuickModelList();
    if (!state.remoteProviders.length) loadRemoteProviders();
  };
  if ($("model-tab-cli")) {
    $("model-tab-cli").onclick = (e) => {
      e.stopPropagation();
      state.modelPickerTab = "cli";
      renderQuickModelList();
      if (!state.remoteProviders.length) loadRemoteProviders();
    };
  }
  $("btn-perm-picker").onclick = (e) => { e.stopPropagation(); togglePopover("perm-picker-menu", "btn-perm-picker", syncEffortAndPermUI); };

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".popover-anchor") && !e.target.closest(".up-popover-anchor")) {
      closeAllPopovers();
    }
    if (!e.target.closest("#chat-context-menu") && !e.target.closest(".proj-chat-more")) {
      closeChatContextMenu();
    }
    if (!e.target.closest("#project-context-menu") && !e.target.closest("#project-open-submenu") && !e.target.closest(".pa-more")) {
      closeProjectContextMenu();
    }
  });

  // Composer + Menu & Context Window Popover actions
  $("menu-attach-file").onclick = () => { closeAllPopovers(); $("chat-file-input")?.click(); };
  $("menu-open-project-md").onclick = () => { closeAllPopovers(); openProjectMdModal(state.activeProjectId); };
  $("menu-compact-chat").onclick = () => { closeAllPopovers(); runCompactContext(""); };
  $("menu-clear-chat").onclick = () => { closeAllPopovers(); runClearWithMemory(false); };
  $("btn-run-compact").onclick = () => runCompactContext($("ctx-compact-focus")?.value || "");
  $("btn-run-clear").onclick = () => { closeAllPopovers(); runClearWithMemory(false); };

  // Effort & Permission selectors (strictly per-chat!)
  document.querySelectorAll(".effort-opt").forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      setActiveChatEffort(btn.dataset.effort || "medium", { persist: true });
      syncEffortAndPermUI();
    };
  });
  document.querySelectorAll(".perm-opt").forEach((btn) => {
    btn.onclick = () => {
      setActiveChatPerm(btn.dataset.perm || "auto", { persist: true });
      syncEffortAndPermUI();
      closeAllPopovers();
    };
  });

  $("voice-reply-toggle").onchange = () => {
    $("voice-auto-dot")?.classList.toggle("hidden", !$("voice-reply-toggle").checked);
  };

  // Sidebar Actions quick access
  const openSchedulesView = () => { switchView("settings"); switchSettingsTab("schedules"); };
  if ($("btn-open-schedules")) $("btn-open-schedules").onclick = openSchedulesView;
  if ($("sidebar-actions-open-icon")) $("sidebar-actions-open-icon").onclick = openSchedulesView;

  // In-chat search & Jump-to-Top / Jump-to-Bottom across Chat + Imported Agent Chat
  state._chatFinder = createChatFinder($("chat-find-bar"), $("chat-messages"), ".msg-body, .msg-text, .assistant-prose, .user-bubble", $("btn-chat-find"));
  if ($("btn-chat-find")) $("btn-chat-find").onclick = () => state._chatFinder?.toggle();
  state._agFinder = createChatFinder($("ag-find-bar"), $("ag-view-msgs"), ".ag-text, .ag-bubble", $("ag-find-btn"));
  if ($("ag-find-btn")) $("ag-find-btn").onclick = () => state._agFinder?.toggle();
  _bindScrollNav($("ag-view-msgs"), $("ag-scroll-top-btn"), $("ag-scroll-bottom-btn"));

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "f") {
      if (state.activeView === "chat" && state._chatFinder) {
        e.preventDefault();
        state._chatFinder.open();
      } else if (state.activeView === "inbox" && state.selectedContactId && state._inboxFinder) {
        e.preventDefault();
        state._inboxFinder.open();
      } else if (state.activeView === "agentchat" && state._agFinder) {
        e.preventDefault();
        state._agFinder.open();
      }
    }
  });

  // Scroll-to-top / Scroll-to-bottom buttons (centered, proximity reveal + 1s auto-hide) & Minimap scroll sync
  _bindScrollNav($("chat-messages"), $("scroll-top-btn"), $("scroll-bottom-btn"), { onBottomClick: () => scrollChatBottom(false) });
  $("chat-messages").addEventListener("scroll", () => {
    if (!state.minimapRaf) {
      state.minimapRaf = requestAnimationFrame(() => {
        state.minimapRaf = null;
        updateActiveMinimapTurn();
      });
    }
  });

  // Composer, Auto-Grow, Queued Messages, Slash Command Palette, Drag-Drop & Paste
  $("queue-send-btn").onclick = () => sendChatMessage();
  $("queued-toggle-btn").onclick = () => {
    state.queueCollapsed = !state.queueCollapsed;
    renderQueuedMessages();
  };
  $("send-btn").onclick = () => {
    if (state.isChatBusy) stopActiveChat();
    else sendChatMessage();
  };
  $("chat-input").oninput = () => {
    state.chatPromptHistIdx = -1;
    autoResizeComposer();
    updateSlashMenu();
  };
  $("chat-input").onkeydown = (e) => {
    const inp = $("chat-input");
    const menuOpen = !$("slash-menu")?.classList.contains("hidden") && state.slashMatches.length > 0;
    if (menuOpen) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.slashActiveIdx = (state.slashActiveIdx + 1) % state.slashMatches.length;
        updateSlashMenu();
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        state.slashActiveIdx = (state.slashActiveIdx - 1 + state.slashMatches.length) % state.slashMatches.length;
        updateSlashMenu();
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        hideSlashMenu();
        return;
      }
      if (e.key === "Tab") {
        e.preventDefault();
        applySlashSelection(state.slashMatches[state.slashActiveIdx], false);
        return;
      }
      if (e.key === "Enter" && !e.shiftKey) {
        const curText = inp.value.trim();
        const picked = state.slashMatches[state.slashActiveIdx];
        const caret = inp.selectionStart ?? inp.value.length;
        const tokMatch = inp.value.slice(0, caret).match(/(?:^|\s)(\/[a-z]*)$/i);
        const curTok = tokMatch ? tokMatch[1].toLowerCase() : "";
        if (picked && !curText.includes(" ")) {
          e.preventDefault();
          applySlashSelection(picked, true);
          return;
        }
        // Inline partial slash like `bir tane /bro`: autocomplete to `bir tane /browser `
        if (picked && curTok && curTok !== picked.cmd) {
          e.preventDefault();
          applySlashSelection(picked, false);
          return;
        }
      }
    } else if (!e.shiftKey && !e.ctrlKey && !e.metaKey) {
      // Safe terminal-style prompt history:
      // - NEVER hijacks ArrowUp/ArrowDown when the user typed or pasted their own text (chatPromptHistIdx === -1 && inp.value !== "")!
      // - Unmodified ArrowUp enters history ONLY from an empty composer.
      // - While browsing history (chatPromptHistIdx >= 0):
      //     * Single visual line: ArrowUp / ArrowDown cycle directly.
      //     * Multi-line / wrapped: ArrowUp cycles ONLY at caret === 0; ArrowDown cycles ONLY at caret === end;
      //       otherwise native cursor movement works freely across lines without touching the mouse!
      //     * Escape exits history and restores draft.
      // - Alt+ArrowUp / Alt+ArrowDown works anytime as an explicit history shortcut.
      const isSingleVisualLine = !inp.value.includes("\n") && inp.scrollHeight <= 48;
      const selStart = inp.selectionStart ?? 0;
      const selEnd = inp.selectionEnd ?? 0;
      const collapsed = selStart === selEnd;

      if (e.key === "Escape" && state.chatPromptHistIdx >= 0) {
        e.preventDefault();
        state.chatPromptHistIdx = -1;
        inp.value = state.chatPromptDraft || "";
        autoResizeComposer();
        inp.setSelectionRange(inp.value.length, inp.value.length);
        return;
      }

      if (e.key === "ArrowUp" && state.chatPromptHistory.length > 0) {
        const canCycleUp = e.altKey
          || (state.chatPromptHistIdx === -1 && inp.value.length === 0)
          || (state.chatPromptHistIdx >= 0 && collapsed && (isSingleVisualLine || selStart === 0));
        if (canCycleUp) {
          e.preventDefault();
          if (state.chatPromptHistIdx === -1) state.chatPromptDraft = inp.value;
          state.chatPromptHistIdx = Math.min(state.chatPromptHistory.length - 1, state.chatPromptHistIdx + 1);
          inp.value = state.chatPromptHistory[state.chatPromptHistIdx] || "";
          autoResizeComposer();
          const recalledMulti = inp.value.includes("\n") || inp.scrollHeight > 48;
          // Place caret at 0 for multi-line recalls so pressing ArrowUp again keeps cycling history
          // while ArrowDown steps smoothly down into the text to edit!
          const caretPos = recalledMulti ? 0 : inp.value.length;
          inp.setSelectionRange(caretPos, caretPos);
          return;
        }
      } else if (e.key === "ArrowDown" && state.chatPromptHistIdx >= 0) {
        const canCycleDown = e.altKey
          || (collapsed && (isSingleVisualLine || selEnd === inp.value.length));
        if (canCycleDown) {
          e.preventDefault();
          state.chatPromptHistIdx -= 1;
          inp.value = state.chatPromptHistIdx >= 0 ? (state.chatPromptHistory[state.chatPromptHistIdx] || "") : state.chatPromptDraft;
          autoResizeComposer();
          inp.setSelectionRange(inp.value.length, inp.value.length);
          return;
        }
      }
    }
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendChatMessage(); }
  };
  $("chat-file-input").onchange = (e) => {
    if (e.target.files?.length) uploadChatAttachments(e.target.files);
    e.target.value = "";
  };
  $("chat-input").addEventListener("paste", (e) => {
    const pastedFiles = [];
    for (const item of e.clipboardData?.items || []) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f) pastedFiles.push(f);
      }
    }
    if (pastedFiles.length) {
      e.preventDefault();
      uploadChatAttachments(pastedFiles);
    }
  });
  const chatView = $("view-chat");
  if (chatView) {
    chatView.addEventListener("dragenter", (e) => {
      e.preventDefault();
      state.dragDepth += 1;
      if (state.dragDepth === 1) chatView.classList.add("drop-active");
    });
    chatView.addEventListener("dragover", (e) => { e.preventDefault(); });
    chatView.addEventListener("dragleave", () => {
      state.dragDepth = Math.max(0, state.dragDepth - 1);
      if (state.dragDepth === 0) chatView.classList.remove("drop-active");
    });
    chatView.addEventListener("drop", (e) => {
      e.preventDefault();
      state.dragDepth = 0;
      chatView.classList.remove("drop-active");
      const mediaJson = e.dataTransfer?.getData("application/x-mya-media");
      if (mediaJson) {
        try {
          const parsed = JSON.parse(mediaJson);
          if (Array.isArray(parsed) && parsed.length) {
            reattachMediaToComposer(parsed);
            return;
          }
        } catch (_) {}
      }
      if (e.dataTransfer?.files?.length) uploadChatAttachments(e.dataTransfer.files);
    });
  }
  $("mic-btn").onclick = toggleMicRecording;

  // 5-Tab Right Utility Drawer (Media | Terminal | Browser | Logs | Tools)
  $("btn-open-media").onclick = () => toggleWorkbenchTab("media");
  $("btn-tool-logs").onclick = () => toggleWorkbenchTab("logs");
  $("btn-open-terminal").onclick = () => toggleWorkbenchTab("terminal");
  $("btn-open-browser").onclick = () => toggleWorkbenchTab("browser");
  $("btn-open-tools").onclick = () => toggleWorkbenchTab("tools");
  $("tools-refresh-btn").onclick = () => loadToolsStatus();
  $("tools-close-btn").onclick = () => setLogsPanelOpen(false);
  $("tools-filter-input").oninput = () => renderToolsPanel();
  document.querySelectorAll(".wb-tab[data-wb-tab]").forEach((b) => {
    b.onclick = () => setLogsPanelOpen(true, b.dataset.wbTab);
  });
  $("media-close-btn").onclick = () => setLogsPanelOpen(false);
  document.querySelectorAll(".media-src-btn").forEach((b) => {
    b.onclick = () => {
      state.mediaSourceFilter = b.dataset.mediaSrc || "all";
      renderMediaVaultGrid();
    };
  });
  document.querySelectorAll(".media-type-chip").forEach((b) => {
    b.onclick = () => {
      state.mediaTypeFilter = b.dataset.mediaType || "all";
      renderMediaVaultGrid();
    };
  });
  $("media-view-grid").onclick = () => {
    state.mediaViewMode = "grid";
    localStorage.setItem("my_assistant_media_view", "grid");
    applyMediaViewAndZoom();
  };
  $("media-view-list").onclick = () => {
    state.mediaViewMode = "list";
    localStorage.setItem("my_assistant_media_view", "list");
    applyMediaViewAndZoom();
  };
  $("media-zoom-slider").oninput = () => {
    const px = parseInt($("media-zoom-slider").value, 10) || 132;
    state.mediaZoomPx = px;
    localStorage.setItem("my_assistant_media_zoom", String(px));
    applyMediaViewAndZoom();
  };
  $("media-clear-select-btn").onclick = () => {
    state.selectedMediaIds.clear();
    renderMediaVaultGrid();
  };
  $("media-attach-selected-btn").onclick = async () => {
    const chosen = (state.mediaItems || []).filter((x) => state.selectedMediaIds.has(x.id));
    await reattachMediaToComposer(chosen);
    state.selectedMediaIds.clear();
    renderMediaVaultGrid();
  };
  $("logs-copy-btn").onclick = copyAllLogs;
  $("logs-close-btn").onclick = () => setLogsPanelOpen(false);
  $("term-close-btn").onclick = () => setLogsPanelOpen(false);
  $("br-panel-close-btn").onclick = () => setLogsPanelOpen(false);
  $("logs-clear-btn").onclick = () => { state.toolLogs = []; state.unreadLogs = 0; updateLogBadge(); renderLogsPanel(); };
  $("logs-refresh-btn").onclick = () => { refreshBlenderPill(); loadRecentLogs(); };

  // Pure OS-Native Interactive PTY Terminal Controls
  $("term-run-btn").onclick = () => runTerminalCommand();
  if ($("term-ctrlc-btn")) $("term-ctrlc-btn").onclick = () => { sendTerminalSignal("\x03"); $("term-input")?.focus(); };
  if ($("term-restart-btn")) $("term-restart-btn").onclick = () => restartTerminalPty();
  $("term-clear-btn").onclick = () => {
    if (state.termRenderer) state.termRenderer.clear();
    else if ($("term-output")) $("term-output").innerHTML = "";
    $("term-input")?.focus();
  };
  $("term-copy-btn").onclick = () => {
    copyText($("os-term-screen")?.innerText || $("term-output")?.innerText || "");
    uiToast("Copied terminal output", "info", 1500);
  };
  $("os-term-screen").onclick = () => {
    const sel = window.getSelection?.()?.toString() || "";
    if (!sel) $("term-input")?.focus();
  };
  $("term-input").oninput = () => { $("term-input").dataset.userTyped = "1"; };
  $("term-input").onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); runTerminalCommand(); }
    else if (e.ctrlKey && e.key.toLowerCase() === "c") {
      const sel = window.getSelection?.()?.toString() || "";
      const inp = $("term-input");
      const hasInpSel = inp && inp.selectionStart !== inp.selectionEnd;
      if (!sel && !hasInpSel) {
        e.preventDefault();
        if (state.termRunning || state.termSecret) sendTerminalSignal("\x03");
        else if (inp) inp.value = "";
      }
    } else if (e.ctrlKey && e.key.toLowerCase() === "d") {
      if (state.termRunning && !$("term-input").value) {
        e.preventDefault();
        sendTerminalSignal("\x04");
      }
    } else if (e.ctrlKey && e.key.toLowerCase() === "l") {
      e.preventDefault();
      if (state.termRenderer) state.termRenderer.clear();
      else if ($("term-output")) $("term-output").innerHTML = "";
    } else if (e.key === "ArrowUp") {
      if (state.termSecret || state.termRunning || !state.termHistory.length) return;
      e.preventDefault();
      state.termHistIdx = Math.min(state.termHistory.length - 1, state.termHistIdx + 1);
      $("term-input").value = state.termHistory[state.termHistIdx];
    } else if (e.key === "ArrowDown") {
      if (state.termSecret || state.termRunning || state.termHistIdx < 0) return;
      e.preventDefault();
      state.termHistIdx -= 1;
      $("term-input").value = state.termHistIdx >= 0 ? state.termHistory[state.termHistIdx] : "";
    }
  };

  // Live Autonomous Multi-Tab Chrome Browser Controls
  $("br-new-tab-btn").onclick = () => sendBrowserAction({ action: "new_tab", url: "" });
  $("br-go-btn").onclick = () => navigateBrowser();
  $("br-url-input").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); navigateBrowser(); } };
  $("br-back-btn").onclick = () => sendBrowserAction({ action: "back" });
  $("br-forward-btn").onclick = () => sendBrowserAction({ action: "forward" });
  $("br-reload-btn").onclick = () => sendBrowserAction({ action: "reload" });
  $("br-gpu-btn").onclick = () => sendBrowserAction({ action: "toggle_gpu" });
  $("br-mute-btn").onclick = () => sendBrowserAction({ action: "toggle_mute" });
  $("toggle-show-thinking")?.addEventListener("change", (e) => {
    localStorage.setItem("my_assistant_show_thinking", e.target.checked ? "1" : "0");
    applyShowThinkingPref();
  });
  applyShowThinkingPref();
  $("br-close-btn").onclick = () => sendBrowserAction({ action: "close" });
  $("br-kb-toggle-btn").onclick = () => {
    const bar = $("br-type-bar");
    if (!bar) return;
    const willShow = bar.classList.contains("hidden");
    bar.classList.toggle("hidden", !willShow);
    if (willShow) $("br-type-input")?.focus();
    setTimeout(() => syncBrowserViewportSize(true), 40);
  };
  $("br-type-send").onclick = () => {
    const val = $("br-type-input").value;
    $("br-type-input").value = "";
    if (val) sendBrowserAction({ action: "type", text: val, press_enter: true });
    else sendBrowserAction({ action: "key", key: "Enter" });
  };
  $("br-type-input").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("br-type-send").click(); } };
  // ── Live browser input: real mouse (hover, drag, double-click, right-click), smooth wheel, keyboard ──
  const sendBrInput = (ev) => {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      state.ws.send(JSON.stringify({ action: "browser_input", ...ev }));
      return true;
    }
    return false;
  };
  const brPoint = (e, el) => {
    const rect = el.getBoundingClientRect();
    const rawW = el.tagName === "CANVAS" ? el.width : el.naturalWidth;
    const rawH = el.tagName === "CANVAS" ? el.height : el.naturalHeight;
    const vp = state.browserState?.viewport || { width: rawW || 1200, height: rawH || 760 };
    const natW = rawW || vp.width;
    const natH = rawH || vp.height;
    const scale = Math.min(rect.width / Math.max(1, natW), rect.height / Math.max(1, natH));
    const drawW = natW * scale;
    const drawH = natH * scale;
    const offX = (rect.width - drawW) / 2;
    const relX = Math.max(0, Math.min(drawW, e.clientX - rect.left - offX));
    const relY = Math.max(0, Math.min(drawH, e.clientY - rect.top));
    return { x: Math.round((relX / Math.max(1, drawW)) * vp.width), y: Math.round((relY / Math.max(1, drawH)) * vp.height) };
  };
  const BTN = ["left", "middle", "right"];
  const br = { down: null, lastDownAt: 0, lastDownPos: null, clicks: 1, movePending: null, moveRaf: 0, wheel: null, wheelRaf: 0, touch: null };
  const flushMove = () => {
    br.moveRaf = 0;
    if (br.movePending) sendBrInput({ kind: "move", ...br.movePending });
    br.movePending = null;
  };
  const flushWheel = () => {
    br.wheelRaf = 0;
    const w = br.wheel;
    br.wheel = null;
    if (w && (w.dx || w.dy)) sendBrInput({ kind: "wheel", x: w.x, y: w.y, dx: Math.round(w.dx), dy: Math.round(w.dy) });
  };
  for (const surface of [$("br-canvas"), $("br-screen-img")]) {
    if (!surface) continue;
    surface.style.touchAction = "none";
    surface.addEventListener("contextmenu", (e) => e.preventDefault());
    surface.addEventListener("pointerdown", (e) => {
      if (!state.browserState?.open) return;
      e.preventDefault();
      $("br-stage")?.focus({ preventScroll: true });
      const p = brPoint(e, surface);
      if (e.pointerType === "touch") {
        br.touch = { start: p, last: p, moved: false };
        return;
      }
      try { surface.setPointerCapture(e.pointerId); } catch (_) {}
      const now = performance.now();
      const near = br.lastDownPos && Math.hypot(p.x - br.lastDownPos.x, p.y - br.lastDownPos.y) < 6;
      br.clicks = now - br.lastDownAt < 450 && near ? Math.min(3, br.clicks + 1) : 1;
      br.lastDownAt = now;
      br.lastDownPos = p;
      br.down = { button: BTN[e.button] || "left" };
      if (!sendBrInput({ kind: "down", ...p, button: br.down.button, clicks: br.clicks })) {
        sendBrowserAction({ action: "click_xy", x: p.x, y: p.y });
      }
    });
    surface.addEventListener("pointermove", (e) => {
      if (!state.browserState?.open) return;
      const p = brPoint(e, surface);
      if (e.pointerType === "touch" && br.touch) {
        // A finger drag scrolls the page; a tap clicks
        const dy = br.touch.last.y - p.y;
        const dx = br.touch.last.x - p.x;
        if (Math.abs(p.y - br.touch.start.y) + Math.abs(p.x - br.touch.start.x) > 8) br.touch.moved = true;
        br.touch.last = p;
        if (br.touch.moved) {
          br.wheel = { x: p.x, y: p.y, dx: (br.wheel?.dx || 0) + dx, dy: (br.wheel?.dy || 0) + dy };
          if (!br.wheelRaf) br.wheelRaf = requestAnimationFrame(flushWheel);
        }
        return;
      }
      br.movePending = p;
      if (!br.moveRaf) br.moveRaf = requestAnimationFrame(flushMove);
    });
    const endPointer = (e) => {
      if (e.pointerType === "touch") {
        if (br.touch && !br.touch.moved) sendBrInput({ kind: "click", ...br.touch.start });
        br.touch = null;
        return;
      }
      if (!br.down) return;
      const p = brPoint(e, surface);
      if (br.moveRaf) { cancelAnimationFrame(br.moveRaf); flushMove(); }
      sendBrInput({ kind: "up", ...p, button: br.down.button, clicks: br.clicks });
      br.down = null;
      try { surface.releasePointerCapture(e.pointerId); } catch (_) {}
    };
    surface.addEventListener("pointerup", endPointer);
    surface.addEventListener("pointercancel", endPointer);
    surface.addEventListener("wheel", (e) => {
      if (!state.browserState?.open) return;
      e.preventDefault();
      const p = brPoint(e, surface);
      const unit = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 800 : 1;
      br.wheel = { x: p.x, y: p.y, dx: (br.wheel?.dx || 0) + e.deltaX * unit, dy: (br.wheel?.dy || 0) + e.deltaY * unit };
      if (!br.wheelRaf) br.wheelRaf = requestAnimationFrame(flushWheel);
    }, { passive: false });
  }

  $("br-stage").addEventListener("keydown", (e) => {
    if (!state.browserState?.open) return;
    if (document.activeElement !== $("br-stage")) return;
    const mods = [e.ctrlKey && "Control", e.altKey && "Alt", e.metaKey && "Meta"].filter(Boolean);
    // Paste goes through the paste event below (it can read the clipboard)
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "v") return;
    if (["Control", "Shift", "Alt", "Meta", "CapsLock"].includes(e.key)) return;
    e.preventDefault();
    if (!mods.length && e.key.length === 1) {
      if (!sendBrInput({ kind: "text", text: e.key })) sendBrowserAction({ action: "type", text: e.key, press_enter: false });
      return;
    }
    const keyName = e.key === " " ? "Space" : e.key.length === 1 ? e.key.toLowerCase() : e.key;
    const combo = [...mods, e.shiftKey && e.key.length > 1 ? "Shift" : null, keyName].filter(Boolean).join("+");
    if (!sendBrInput({ kind: "key", key: combo })) sendBrowserAction({ action: "key", key: combo });
  });
  $("br-stage").addEventListener("paste", (e) => {
    if (!state.browserState?.open) return;
    const text = e.clipboardData?.getData("text/plain") || "";
    if (text) {
      e.preventDefault();
      sendBrInput({ kind: "text", text });
    }
  });

  // Projects & PROJECT.md Modals + Linear-style 2-Mode Workspace Picker
  $("btn-new-project").onclick = openNewProjectModal;
  $("new-proj-create-btn").onclick = createNewProject;
  $("new-proj-cancel-btn").onclick = () => $("new-project-modal").classList.add("hidden");
  $("new-proj-close-btn").onclick = () => $("new-project-modal").classList.add("hidden");
  $("new-proj-name").oninput = () => { state.projAutoNamed = false; renderNpDestination(); };
  $("new-proj-name").onkeydown = (e) => { if (e.key === "Enter") createNewProject(); };
  $("np-tab-auto").onclick = () => { state.npMode = "auto"; syncNewProjectModalUI(); };
  $("np-tab-choose").onclick = () => { state.npMode = "choose"; syncNewProjectModalUI(); };
  $("np-default-card").onclick = () => { state.npAutoPath = _npProjectsRoot(); syncNewProjectModalUI(); };
  $("np-change-default-btn").onclick = (e) => {
    e.stopPropagation();
    state.npMode = "choose";
    browseFsPath(state.npAutoPath || _npProjectsRoot(), false);
  };
  $("np-toggle-recent-btn").onclick = () => {
    state.npShowAllRecent = !state.npShowAllRecent;
    renderRecentProjectDirs(state.fsRootsData?.recent || []);
  };
  $("fs-up-btn").onclick = () => { if (state.fsParentPath) browseFsPath(state.fsParentPath, false); };
  $("fs-filter-input").oninput = () => renderFsDirList();
  $("fs-hidden-btn").onclick = () => {
    state.npShowHidden = !state.npShowHidden;
    if (state.fsCurrentPath) browseFsPath(state.fsCurrentPath, false);
  };
  $("fs-mkdir-btn").onclick = openInlineNewFolder;
  $("np-confirm-folder-btn").onclick = commitInlineNewFolder;
  $("np-cancel-folder-btn").onclick = closeInlineNewFolder;
  $("np-new-folder-input").onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); commitInlineNewFolder(); }
    else if (e.key === "Escape") { e.preventDefault(); closeInlineNewFolder(); }
  };
  $("np-folder-list").onclick = () => {
    if (state.fsSelectedPath) {
      state.fsSelectedPath = "";
      syncNewProjectModalUI();
    }
  };
  document.addEventListener("click", () => {
    if (state.npCrumbMenuOpen) {
      state.npCrumbMenuOpen = false;
      document.querySelectorAll(".np-crumb-menu.open").forEach((m) => m.classList.remove("open"));
    }
  });
  $("crumb-project-btn").onclick = () => { if (state.activeProjectId) openProjectMdModal(state.activeProjectId); else openNewProjectModal(); };
  $("crumb-path-chip").onclick = async () => {
    const p = $("crumb-path-chip")?.dataset.fullPath || "";
    if (!p) return;
    await copyText(p);
    uiToast(`Copied path: ${_npShortPath(p)}`, "info", 1800);
  };
  $("crumb-project-md-btn").onclick = () => openProjectMdModal(state.activeProjectId);
  $("project-md-save").onclick = saveProjectMdModal;
  $("project-md-close").onclick = () => $("project-md-modal").classList.add("hidden");
  $("project-md-cancel").onclick = () => $("project-md-modal").classList.add("hidden");

  // Lightbox + Floating Hover Thumbnail Preview for Image Paths in Chat
  $("lightbox-close").onclick = () => $("lightbox-modal").classList.add("hidden");
  $("lightbox-modal").onclick = (e) => { if (e.target === $("lightbox-modal")) $("lightbox-modal").classList.add("hidden"); };

  const hoverBox = $("img-hover-preview");
  const hoverImg = $("img-hover-src");
  const hoverCap = $("img-hover-caption");
  const chatBox = $("chat-messages");
  const positionHoverPreview = (ev) => {
    if (!hoverBox || hoverBox.classList.contains("hidden")) return;
    const pad = 16;
    const boxW = hoverBox.offsetWidth || 340;
    const boxH = hoverBox.offsetHeight || 240;
    let left = ev.clientX + pad;
    let top = ev.clientY - boxH - pad;
    if (left + boxW > window.innerWidth - 10) left = Math.max(10, ev.clientX - boxW - pad);
    if (top < 10) top = Math.min(window.innerHeight - boxH - 10, ev.clientY + pad);
    hoverBox.style.left = `${left}px`;
    hoverBox.style.top = `${Math.max(10, top)}px`;
  };
  if (chatBox && hoverBox && hoverImg && hoverCap) {
    chatBox.addEventListener("mouseover", (ev) => {
      const shareChip = ev.target.closest?.(".media-share-chip");
      if (shareChip) {
        if (shareChip.dataset.isImg !== "1") return;
        const url = shareChip.dataset.shareUrl || "";
        if (!url) return;
        if (hoverImg.dataset.lastUrl !== url) {
          hoverImg.dataset.lastUrl = url;
          hoverImg.src = url;
        }
        hoverCap.textContent = `🔗 ${shareChip.dataset.shareName || "Shared image"}`;
        hoverBox.classList.remove("hidden");
        positionHoverPreview(ev);
        return;
      }
      const chip = ev.target.closest?.(".img-path-chip");
      if (!chip) return;
      const resolved = resolveLocalImagePath(chip.dataset.imgPath || "");
      if (!resolved) return;
      const url = `/api/media/preview?path=${encodeURIComponent(resolved)}`;
      if (hoverImg.dataset.lastUrl !== url) {
        hoverImg.dataset.lastUrl = url;
        hoverImg.src = url;
      }
      hoverCap.textContent = _npShortPath(resolved);
      hoverBox.classList.remove("hidden");
      positionHoverPreview(ev);
    });
    chatBox.addEventListener("mousemove", (ev) => {
      if (!hoverBox.classList.contains("hidden")) positionHoverPreview(ev);
    });
    chatBox.addEventListener("mouseout", (ev) => {
      const chip = ev.target.closest?.(".img-path-chip, .media-share-chip");
      if (!chip) return;
      if (!chip.contains(ev.relatedTarget)) hoverBox.classList.add("hidden");
    });
    chatBox.addEventListener("click", (ev) => {
      const codeBtn = ev.target.closest?.(".md-code-btn");
      if (codeBtn) {
        const wrap = codeBtn.closest(".md-code-wrap");
        const codeTxt = (wrap?.querySelector("pre code")?.textContent || "").trim();
        if (!codeTxt) return;
        const act = codeBtn.dataset.codeAct;
        if (act === "copy") {
          copyText(codeTxt);
          const orig = codeBtn.textContent;
          codeBtn.textContent = "✓ Copied";
          setTimeout(() => (codeBtn.textContent = orig), 1400);
        } else if (act === "run") {
          setLogsPanelOpen(true, "terminal");
          initNativeTerminal(false).then(() => runTerminalCommand(codeTxt));
        }
        return;
      }
      const shareChip = ev.target.closest?.(".media-share-chip");
      if (shareChip) {
        const url = shareChip.dataset.shareUrl || "";
        if (!url) return;
        hoverBox.classList.add("hidden");
        if (shareChip.dataset.isImg === "1") openLightbox(url);
        else window.open(url, "_blank", "noopener");
        return;
      }
      const chip = ev.target.closest?.(".img-path-chip");
      if (!chip) return;
      const resolved = resolveLocalImagePath(chip.dataset.imgPath || "");
      if (!resolved) return;
      hoverBox.classList.add("hidden");
      openLightbox(`/api/media/preview?path=${encodeURIComponent(resolved)}`);
    });
    hoverImg.onerror = () => {
      hoverBox.classList.add("hidden");
    };
  }
  const mediaListEl = $("chat-media-list");
  if (mediaListEl && hoverBox && hoverImg && hoverCap) {
    mediaListEl.addEventListener("mouseover", (ev) => {
      // ONLY show floating preview in compact Names (`list`) mode — redundant over big Thumbs!
      if (state.mediaViewMode !== "list") {
        hoverBox.classList.add("hidden");
        return;
      }
      const card = ev.target.closest?.(".media-card[data-img-url]");
      if (!card) return;
      const url = card.dataset.imgUrl || "";
      if (!url) return;
      if (hoverImg.dataset.lastUrl !== url) {
        hoverImg.dataset.lastUrl = url;
        hoverImg.src = url;
      }
      hoverCap.textContent = card.dataset.imgCaption || "";
      hoverBox.classList.remove("hidden");
      positionHoverPreview(ev);
    });
    mediaListEl.addEventListener("mousemove", (ev) => {
      if (!hoverBox.classList.contains("hidden")) positionHoverPreview(ev);
    });
    mediaListEl.addEventListener("mouseout", (ev) => {
      const card = ev.target.closest?.(".media-card[data-img-url]");
      if (!card) return;
      if (!card.contains(ev.relatedTarget)) hoverBox.classList.add("hidden");
    });
  }

  // Compact Memory Popover (top-right, like Voice)
  $("btn-persona-facts").onclick = (e) => {
    e.stopPropagation();
    togglePopover("facts-drawer", "btn-persona-facts", loadFactsForActivePersona);
  };
  $("close-facts-drawer").onclick = () => {
    $("facts-drawer")?.classList.add("hidden");
    $("btn-persona-facts")?.classList.remove("active");
  };
  const submitNewFact = async () => {
    const val = $("new-fact-input").value.trim();
    if (!val) return;
    await api(`/api/personas/${state.activePersonaId}/facts`, { method: "POST", body: { content: val, pinned: true } });
    $("new-fact-input").value = "";
    loadFactsForActivePersona();
  };
  $("add-fact-btn").onclick = submitNewFact;
  $("new-fact-input").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); submitNewFact(); } };

  // Contacts
  $("btn-signal-connect").onclick = () => openSignalModal();
  $("btn-settings-signal").onclick = () => openSignalModal();
  $("btn-signal-import").onclick = async () => {
    const b = $("btn-signal-import");
    b.disabled = true;
    try {
      const r = await api("/api/channels/signal/import-contacts", { method: "POST" });
      uiToast(window.t("sig_imported").replace("{added}", r.added).replace("{updated}", r.updated), "success", 4000);
      loadContacts();
    } catch (err) {
      uiToast(err.message || String(err), "error");
    } finally {
      b.disabled = false;
    }
  };
  $("contacts-search").oninput = () => renderContactsList();
  $("contacts-select-toggle").onclick = () => {
    state.ctSelecting = !state.ctSelecting;
    if (!state.ctSelecting) state.ctSelected?.clear();
    renderContactsList();
  };
  $("btn-add-contact").onclick = async () => {
    const vals = await uiDialog({
      title: window.t("add_contact"),
      icon: "👤",
      confirmText: window.t("add"),
      fields: [
        { name: "name", label: "Contact Name", placeholder: "e.g. Kaya" },
        { name: "channel", label: "Channel", value: "signal", placeholder: "signal / whatsapp / telegram" },
        { name: "external_id", label: "Phone or ID", placeholder: "+90... / +49... / @user" },
      ],
    });
    if (!vals || !vals.name || !vals.external_id) return;
    await api("/api/contacts", {
      method: "POST",
      body: { name: vals.name, channel: vals.channel || "signal", external_id: vals.external_id, reply_mode: "draft" },
    });
    loadContacts();
    uiToast(`Contact '${vals.name}' added.`, "success");
  };

  // Persona Editor & Settings Inline Remote API Key Vault
  $("ed-backend").onchange = () => renderEditorBackendModels(true);
  $("ed-model-select").onchange = () => {
    const val = $("ed-model-select").value;
    if (val === "__custom__") {
      $("ed-model")?.classList.remove("hidden");
      $("ed-model")?.focus();
    } else {
      if ($("ed-model")) $("ed-model").value = val;
      $("ed-model")?.classList.add("hidden");
    }
  };
  $("ed-rk-save-btn").onclick = async () => {
    const pid = ($("ed-backend")?.value || "").trim();
    const apiKey = ($("ed-rk-key-input")?.value || "").trim();
    const baseUrl = $("ed-rk-base-row")?.classList.contains("hidden") ? null : ($("ed-rk-base-input")?.value || "").trim();
    if (!isRemoteBackend(pid)) return;
    if (pid !== "custom" && !apiKey) {
      uiToast("Paste your API key first.", "warn");
      $("ed-rk-key-input")?.focus();
      return;
    }
    try {
      const body = { api_key: apiKey };
      if (baseUrl !== null) body.base_url = baseUrl;
      const res = await api(`/api/providers/${encodeURIComponent(pid)}/key`, { method: "POST", body });
      if ($("ed-rk-key-input")) $("ed-rk-key-input").value = "";
      state.remoteProviders = res.providers || state.remoteProviders;
      renderEditorBackendModels(true);
      const cnt = res.provider?.models?.length || 0;
      uiToast(`🔐 Encrypted API key saved · ${cnt} model${cnt === 1 ? "" : "s"} active`, "success", 3000);
    } catch (e) {
      uiToast(`Key save failed: ${e.message}`, "error");
    }
  };
  $("ed-rk-key-input").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("ed-rk-save-btn")?.click(); } };
  $("ed-rk-refresh-btn").onclick = async () => {
    const pid = ($("ed-backend")?.value || "").trim();
    if (!isRemoteBackend(pid)) return;
    try {
      const res = await api(`/api/providers/${encodeURIComponent(pid)}/refresh`, { method: "POST" });
      state.remoteProviders = res.providers || state.remoteProviders;
      renderEditorBackendModels(false);
      uiToast(`Synced ${res.provider?.models?.length || 0} models`, "success", 2200);
    } catch (e) {
      uiToast(`Refresh failed: ${e.message}`, "error");
    }
  };
  $("ed-rk-delete-btn").onclick = async () => {
    const pid = ($("ed-backend")?.value || "").trim();
    if (!isRemoteBackend(pid)) return;
    const subProv = subscriptionProviderById(pid);
    if (isSubscriptionProvider(subProv)) { signOutSubscription(subProv); return; }
    if (!(await uiConfirm(`Remove encrypted API key for ${pid}?`, { title: "Remove API Key", danger: true }))) return;
    const res = await api(`/api/providers/${encodeURIComponent(pid)}/key`, { method: "DELETE" });
    state.remoteProviders = res.providers || [];
    renderEditorBackendModels(false);
    uiToast("Encrypted API key removed.", "info");
  };
  $("ed-temp").oninput = () => ($("ed-temp-val").textContent = $("ed-temp").value);
  $("ed-save-btn").onclick = savePersonaEdits;
  $("ed-apply-tts-all-btn").onclick = applyTtsToAllPersonas;
  $("ed-back-chat-btn").onclick = () => selectPersona(state.editingPersonaId || state.activePersonaId);

  $("global-language").onchange = () => {
    localStorage.setItem("my_assistant_language", $("global-language").value || "auto");
    resetAllMessageAudios();
  };
  $("global-tts-engine").onchange = async () => {
    const eng = normalizeTtsEngine($("global-tts-engine").value);
    const v = $("global-voice-profile")?.value || "";
    localStorage.setItem("my_assistant_tts_engine", eng);
    const p = state.personas.find((x) => x.id === state.activePersonaId);
    if (p) { p.tts_engine = eng; if (v) p.tts_voice = v; }
    resetAllMessageAudios();
    if (p) { try { await api(`/api/personas/${p.id}`, { method: "PUT", body: { tts_engine: eng, ...(v ? { tts_voice: v } : {}) } }); } catch (_) {} }
  };
  $("global-voice-profile").onchange = async () => {
    const eng = normalizeTtsEngine($("global-tts-engine")?.value || "auto");
    const v = $("global-voice-profile").value;
    localStorage.setItem("my_assistant_tts_voice", v);
    const p = state.personas.find((x) => x.id === state.activePersonaId);
    if (p) { p.tts_voice = v; p.tts_engine = eng; }
    resetAllMessageAudios();
    if (p) { try { await api(`/api/personas/${p.id}`, { method: "PUT", body: { tts_engine: eng, tts_voice: v } }); } catch (_) {} }
  };

  $("voice-upload-btn").onclick = async () => {
    const fileInput = $("voice-upload-file");
    const f = fileInput?.files?.[0];
    if (!f) { $("voice-upload-status").textContent = "Select an audio file first (.mp3/.wav)."; return; }
    $("voice-upload-status").textContent = "⏳ Uploading…";
    const fd = new FormData();
    fd.append("file", f);
    fd.append("profile_name", $("voice-upload-name").value.trim());
    fd.append("lang", $("voice-upload-lang").value.trim());
    try {
      const res = await api("/api/voice/profiles/upload", { method: "POST", body: fd });
      $("voice-upload-status").textContent = `✅ Added: ${res.profile_id}`;
      fileInput.value = ""; $("voice-upload-name").value = ""; $("voice-upload-lang").value = "";
      await loadVoiceProfiles();
    } catch (e) {
      $("voice-upload-status").textContent = `❌ ${e.message}`;
    }
  };
  $("refresh-status-btn").onclick = () => {
    loadSystemStatus();
    loadVoiceProfiles();
    loadRemoteProviders();
    if (state.activeSettingsTab === "providers") loadSettingsBlindSecrets();
  };
  $("bench-run-btn").onclick = runBenchmark;

  $("btn-wa-qr").onclick = async () => {
    const box = $("wa-qr-box");
    box.classList.remove("hidden");
    box.textContent = window.t("wa_qr_fetching");
    try {
      const res = await api("/api/channels/whatsapp/qr");
      if (res && res.code === "bridge_unreachable") {
        box.textContent = window.t("wa_bridge_unreachable");
      } else if (res && res.error && Object.keys(res).length <= 2) {
        box.textContent = String(res.error);
      } else {
        box.textContent = JSON.stringify(res, null, 2);
      }
    } catch (_) {
      box.textContent = window.t("wa_bridge_unreachable");
    }
  };

  $("set-pin-btn").onclick = async () => {
    const res = await api("/api/auth/pin/set", { method: "POST", body: { pin: $("set-pin-input").value } });
    refreshWsAuth(res.token);
    $("set-pin-status").textContent = res.pin_enabled ? `✅ ${window.t("pin_enabled_msg")}` : `🔓 ${window.t("pin_disabled_msg")}`;
    $("set-pin-input").value = "";
  };
  $("clear-pin-btn").onclick = async () => {
    const res = await api("/api/auth/pin/set", { method: "POST", body: { pin: "" } });
    refreshWsAuth(res.token);
    $("set-pin-status").textContent = `🔓 ${window.t("pin_disabled_msg")}`;
    $("set-pin-input").value = "";
  };

  const doPinVerify = async () => {
    try {
      const res = await api("/api/auth/pin/verify", { method: "POST", body: { pin: $("pin-verify-input").value } });
      refreshWsAuth(res.token);
      $("pin-modal").classList.add("hidden");
      $("pin-error").textContent = "";
      if (state.pendingPinTarget) selectPersona(state.pendingPinTarget);
    } catch (_) {
      $("pin-error").textContent = window.t("pin_wrong");
    }
  };
  $("pin-verify-btn").onclick = doPinVerify;
  $("pin-verify-input").onkeydown = (e) => { if (e.key === "Enter") doPinVerify(); };
  $("pin-cancel-btn").onclick = () => $("pin-modal").classList.add("hidden");

  $("approval-accept").onclick = async () => {
    if (!state.pendingApproval) return;
    await api(`/api/approvals/${state.pendingApproval.id}/resolve`, { method: "POST", body: { approved: true } });
    $("approval-modal").classList.add("hidden");
  };
  $("approval-reject").onclick = async () => {
    if (!state.pendingApproval) return;
    await api(`/api/approvals/${state.pendingApproval.id}/resolve`, { method: "POST", body: { approved: false } });
    $("approval-modal").classList.add("hidden");
  };

  // Zero-Knowledge Secret Prompt Modal
  $("secret-prompt-submit").onclick = () => resolveSecretPrompt(false);
  $("secret-prompt-cancel").onclick = () => resolveSecretPrompt(true);
  $("secret-prompt-input").onkeydown = (e) => {
    if (e.key === "Enter") { e.preventDefault(); resolveSecretPrompt(false); }
    else if (e.key === "Escape") { e.preventDefault(); resolveSecretPrompt(true); }
  };

  // Per-chat Adaptive Harness Mode selector (Auto / Freehand / Guided)
  document.querySelectorAll(".harness-pill").forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      setActiveChatHarness(btn.dataset.harness, { persist: true });
      syncEffortAndPermUI();
    };
  });

  // Optional Active-Chat Proactive Pulse settings
  if ($("proactive-enabled-toggle")) $("proactive-enabled-toggle").onchange = saveProactiveConfig;
  if ($("proactive-idle-min")) $("proactive-idle-min").onchange = saveProactiveConfig;
  if ($("proactive-watch-procs")) $("proactive-watch-procs").onchange = saveProactiveConfig;

  // Clear unread indicator automatically when user returns to the browser tab viewing a finished chat!
  const clearFocusedUnread = () => {
    if (document.hidden || state.activeView !== "chat" || state.activePersonaId !== "age") return;
    const curSid = getActiveSessionId("age");
    if (!curSid) return;
    const curSess = (state.sessionsByPersona?.age || []).find((s) => s.id === curSid);
    if (curSess && (curSess.unread || state.unseenErrorSessions.has(curSid))) {
      setSessionUnreadLocal(curSid, false);
      api(`/api/personas/age/sessions/${encodeURIComponent(curSid)}`, { method: "PATCH", body: { unread: false } }).catch(() => {});
      renderProjectsTree();
      updateWindowTitleBadges();
    }
  };
  window.addEventListener("focus", clearFocusedUnread);
  document.addEventListener("visibilitychange", clearFocusedUnread);
}

boot();

/* ── Checkpoints: put project files back to before an Agent turn (/undo) ── */

function _cpTime(ts) {
  const d = new Date((Number(ts) || 0) * 1000);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

async function openCheckpointsDialog(pid, sid) {
  pid = pid || "age";
  document.getElementById("cp-modal")?.remove();
  const modal = document.createElement("div");
  modal.id = "cp-modal";
  modal.className = "overlay";
  modal.innerHTML = `
    <div class="pro-dialog-card cp-card" role="dialog" aria-modal="true">
      <div class="pro-dialog-head">
        <span class="pro-dialog-icon">↶</span>
        <div class="pro-dialog-title-wrap">
          <h3>${escapeHtml(window.t("cp_title"))}</h3>
          <p class="muted small">${escapeHtml(window.t("cp_desc"))}</p>
        </div>
      </div>
      <div class="cp-list"><div class="muted small">${escapeHtml(window.t("cp_loading"))}</div></div>
      <div class="pro-dialog-actions">
        <button type="button" class="btn-ghost small cp-close">${escapeHtml(window.t("cancel"))}</button>
      </div>
    </div>`;
  document.body.appendChild(modal);
  const close = () => { document.removeEventListener("keydown", onKey); modal.remove(); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  modal.onclick = (e) => { if (e.target === modal) close(); };
  modal.querySelector(".cp-close").onclick = close;
  const list = modal.querySelector(".cp-list");

  let rows = [];
  try {
    const q = sid ? `?session_id=${encodeURIComponent(sid)}` : "";
    rows = (await api(`/api/personas/${encodeURIComponent(pid)}/checkpoints${q}`)).checkpoints || [];
  } catch (err) {
    list.innerHTML = `<div class="sub-error">${escapeHtml(err.message || String(err))}</div>`;
    return;
  }
  if (!rows.length) {
    list.innerHTML = `<div class="muted small">${escapeHtml(window.t("cp_empty"))}</div>`;
    return;
  }
  list.innerHTML = "";
  rows.forEach((r, i) => {
    const item = document.createElement("div");
    item.className = "cp-item";
    const changes = Array.isArray(r.changes) ? r.changes : null;
    const label = r.kind === "backup" ? window.t("cp_backup") : (r.label || "").trim() || "—";
    const head = document.createElement("div");
    head.className = "cp-head";
    head.innerHTML = `<span class="cp-when muted small"></span><span class="cp-label"></span>`;
    head.querySelector(".cp-when").textContent = _cpTime(r.created_ts);
    head.querySelector(".cp-label").textContent = r.kind === "backup" ? `↺ ${label}` : `“${label.slice(0, 140)}”`;
    item.appendChild(head);
    const info = document.createElement("div");
    info.className = "cp-changes muted small";
    if (changes) {
      if (!changes.length) {
        info.textContent = i === 0 ? window.t("cp_no_changes_now") : window.t("cp_no_changes");
      } else {
        const counts = { added: 0, modified: 0, deleted: 0 };
        changes.forEach((c) => { counts[c.status] = (counts[c.status] || 0) + 1; });
        const parts = [];
        if (counts.modified) parts.push(window.t("cp_modified").replace("{n}", counts.modified));
        if (counts.added) parts.push(window.t("cp_added").replace("{n}", counts.added));
        if (counts.deleted) parts.push(window.t("cp_deleted").replace("{n}", counts.deleted));
        info.textContent = `${i === 0 ? window.t("cp_since_now") : window.t("cp_in_turn")}: ${parts.join(", ")}`;
        const files = document.createElement("div");
        files.className = "cp-files";
        files.textContent = changes.slice(0, 8).map((c) => `${c.status === "added" ? "+" : c.status === "deleted" ? "−" : "~"} ${c.path}`).join("\n")
          + (changes.length > 8 ? `\n… +${changes.length - 8}` : "");
        info.appendChild(files);
      }
    } else if (r.changes_error) {
      info.textContent = r.changes_error;
    }
    item.appendChild(info);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn-secondary small cp-restore";
    btn.textContent = r.kind === "backup" ? window.t("cp_restore_backup") : window.t("cp_restore");
    btn.onclick = async () => {
      const ok = await uiConfirm(window.t("cp_confirm"), { title: window.t("cp_title"), icon: "↶", confirmText: window.t("cp_restore") });
      if (!ok) return;
      btn.disabled = true;
      try {
        const res = await api(`/api/checkpoints/${encodeURIComponent(r.id)}/restore`, { method: "POST", body: {} });
        const n = (res.restored || []).length + (res.removed || []).length;
        uiToast(n ? window.t("cp_done").replace("{n}", n) : window.t("cp_nothing"), n ? "success" : "info", 5000);
        close();
      } catch (err) {
        btn.disabled = false;
        uiToast(err.message || String(err), "error", 6000);
      }
    };
    item.appendChild(btn);
    list.appendChild(item);
  });
}

/* ── Settings → General → Safety (sandbox, checkpoints, outbound guard) ── */

async function loadSafetyCard() {
  const card = $("safety-card");
  if (!card) return;
  let st;
  try { st = await api("/api/safety"); } catch (_) { return; }
  const sb = st.sandbox || {};
  const sbBox = $("safety-sandbox");
  sbBox.checked = sb.mode === "workspace";
  sbBox.disabled = !sb.available && sb.mode !== "workspace";
  $("safety-sandbox-net").checked = Boolean(sb.network);
  $("safety-checkpoints").checked = Boolean(st.checkpoints?.enabled);
  $("safety-guard").checked = Boolean(st.outbound_guard?.enabled);
  const stEl = $("safety-sandbox-status");
  if (sb.available) {
    stEl.textContent = sb.mode === "workspace"
      ? window.t("safety_sb_on").replace("{engine}", sb.engine === "bwrap" ? "bubblewrap" : sb.engine === "seatbelt" ? "Seatbelt" : sb.engine)
      : window.t("safety_sb_off");
  } else {
    stEl.textContent = `${window.t("safety_sb_unavailable")} ${sb.reason || ""}`.trim();
  }
  const save = async (body) => {
    try { await api("/api/safety", { method: "POST", body }); uiToast(window.t("safety_saved"), "success", 1800); }
    catch (err) { uiToast(err.message || String(err), "error"); }
    loadSafetyCard();
  };
  sbBox.onchange = () => save({ sandbox_mode: sbBox.checked ? "workspace" : "off" });
  $("safety-sandbox-net").onchange = (e) => save({ sandbox_network: e.target.checked });
  $("safety-checkpoints").onchange = (e) => save({ checkpoints: e.target.checked });
  $("safety-guard").onchange = (e) => save({ outbound_guard: e.target.checked });
  const rs = $("safety-remote-screen");
  if (rs) {
    rs.checked = Boolean(st.contacts_wall?.remote_screen);
    rs.onchange = async () => {
      if (rs.checked && !(await uiConfirm(window.t("wall_remote_confirm"), { title: window.t("wall_title"), danger: true, icon: "🔒" }))) {
        rs.checked = false;
        return;
      }
      save({ remote_screen_with_contacts: rs.checked });
    };
  }
}

/* ── Settings → Add-ons → Skills (SKILL.md) ── */

async function loadSkillsCard() {
  const list = $("skills-list");
  if (!list) return;
  let res;
  try { res = await api("/api/skills"); } catch (err) { list.textContent = err.message || String(err); return; }
  $("skills-user-dir").textContent = res.user_dir || "";
  const skills = res.skills || [];
  if (!skills.length) {
    list.innerHTML = `<div class="muted small">${escapeHtml(window.t("skills_empty"))}</div>`;
    return;
  }
  list.innerHTML = "";
  for (const s of skills) {
    const row = document.createElement("div");
    row.className = "skill-row";
    row.innerHTML = `<div class="skill-name"></div><div class="skill-desc muted small"></div><div class="skill-path muted small"></div>`;
    row.querySelector(".skill-name").textContent = `/${s.name}`;
    row.querySelector(".skill-desc").textContent = s.description;
    row.querySelector(".skill-path").textContent = `${s.source === "project" ? window.t("skills_src_project") : window.t("skills_src_user")} · ${s.path}`;
    list.appendChild(row);
  }
}

/* ── Settings → Add-ons → MCP server ── */

async function loadMcpServerCard(state0 = null) {
  if (!$("mcp-server-card")) return;
  let st = state0;
  if (!st) {
    try { st = await api("/api/mcp-server"); } catch (_) { return; }
  }
  const save = async (body) => {
    try { await loadMcpServerCard(await api("/api/mcp-server", { method: "POST", body })); }
    catch (err) { uiToast(err.message || String(err), "error"); }
  };
  $("mcps-enabled").checked = Boolean(st.enabled);
  $("mcps-enabled").onchange = (e) => save({ enabled: e.target.checked });
  $("mcps-body").classList.toggle("hidden", !st.enabled);
  if (!st.enabled) return;
  const gWrap = $("mcps-groups");
  gWrap.innerHTML = "";
  for (const g of st.all_groups || []) {
    const lbl = document.createElement("label");
    lbl.className = "mcps-group";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = (st.groups || []).includes(g);
    cb.onchange = () => {
      const next = new Set(st.groups || []);
      if (cb.checked) next.add(g); else next.delete(g);
      save({ groups: [...next] });
    };
    lbl.appendChild(cb);
    lbl.appendChild(document.createTextNode(` ${g}`));
    gWrap.appendChild(lbl);
  }
  $("mcps-tools").textContent = window.t("mcps_tool_count").replace("{n}", (st.tools || []).length);
  $("mcps-token").textContent = st.token_hint || "—";
  $("mcps-rotate").onclick = async () => {
    if (!(await uiConfirm(window.t("mcps_rotate_confirm"), { title: window.t("mcps_rotate"), icon: "🔌", confirmText: window.t("mcps_rotate") }))) return;
    save({ rotate: true });
  };
  const sn = st.snippets || {};
  const box = $("mcps-snippets");
  box.innerHTML = "";
  const rows = [
    ["Claude Code", sn.claude_code],
    ["Codex (~/.codex/config.toml)", sn.codex],
    ["OpenCode (opencode.json)", sn.opencode],
    [window.t("mcps_other"), sn.stdio],
  ];
  for (const [title, code] of rows) {
    if (!code) continue;
    const wrap = document.createElement("div");
    wrap.className = "mcps-snippet";
    const head = document.createElement("div");
    head.className = "mcps-snippet-head";
    head.innerHTML = `<span class="small"></span><button type="button" class="btn-ghost small"></button>`;
    head.querySelector("span").textContent = title;
    const btn = head.querySelector("button");
    btn.textContent = window.t("mcps_copy");
    btn.onclick = async () => {
      try { await navigator.clipboard.writeText(code); uiToast(window.t("mcps_copied"), "success", 1500); } catch (_) {}
    };
    const pre = document.createElement("pre");
    pre.textContent = code;
    wrap.appendChild(head);
    wrap.appendChild(pre);
    box.appendChild(wrap);
  }
}

/* ── Settings → Scheduled tasks ── */

function _schFmt(ts, withSeconds = false) {
  if (!ts) return "—";
  const lang = (window.getUiLang && window.getUiLang()) || undefined;
  return new Date(ts * 1000).toLocaleString(lang, { dateStyle: "medium", timeStyle: withSeconds ? "medium" : "short" });
}

async function openScheduledChat(t) {
  if (!t.session_id) return;
  $("settings-back-chat-btn")?.click();
  const pid = t.persona_id || "age";
  if (pid === "age") {
    if (state.activePersonaId !== "age") await selectPersona("age");
    await loadPersonaSessions("age");
    await switchAgentSession(t.session_id);
  } else {
    localStorage.setItem(`my_assistant_session_${pid}`, t.session_id);
    state.activeSessionByPersona[pid] = t.session_id;
    await selectPersona(pid);
  }
}

async function loadSchedules() {
  const list = $("sch-list");
  if (!list) return;
  let res;
  try { res = await api("/api/schedules"); } catch (err) { list.textContent = err.message || String(err); return; }
  state.scheduleChannels = res.channels || {};
  const tasks = res.tasks || [];
  list.innerHTML = tasks.length ? "" : `<div class="muted small">${escapeHtml(window.t("sch_empty"))}</div>`;
  for (const t of tasks) {
    const row = document.createElement("div");
    row.className = `sch-item ${t.enabled ? "" : "sch-off"}`;
    const status = t.running ? window.t("sch_running") : (t.last_status || "—");
    row.innerHTML = `
      <div class="sch-head"><strong class="sch-name"></strong><span class="sch-when muted small"></span></div>
      <div class="sch-prompt small"></div>
      <div class="sch-meta muted small"></div>
      <div class="sch-result small hidden"></div>
      <div class="sch-actions"></div>`;
    row.querySelector(".sch-name").textContent = t.persona_id === "msg" ? t.name : `${t.persona_id === "age" ? "🤖" : "💬"} ${t.name}`;
    row.querySelector(".sch-when").textContent = t.schedule_text;
    row.querySelector(".sch-prompt").textContent = t.prompt.length > 220 ? `${t.prompt.slice(0, 219)}…` : t.prompt;
    row.querySelector(".sch-meta").textContent =
      `${window.t("sch_next")}: ${t.enabled ? _schFmt(t.next_run_ts) : window.t("sch_paused")} · ` +
      `${window.t("sch_last")}: ${_schFmt(t.last_run_ts)} (${status})` +
      (t.deliver ? ` · → ${t.deliver}` : "") +
      (t.targets ? ` · → ${t.targets.join(", ")}` : "");
    if (t.last_result) {
      const r = row.querySelector(".sch-result");
      r.textContent = t.last_result.length > 400 ? `${t.last_result.slice(0, 399)}…` : t.last_result;
      r.classList.remove("hidden");
    }
    const acts = row.querySelector(".sch-actions");
    const btn = (label, fn, cls = "btn-ghost small") => {
      const b = document.createElement("button");
      b.className = cls;
      b.textContent = label;
      b.onclick = async () => {
        b.disabled = true;
        try { await fn(); } catch (err) { uiToast(err.message || String(err), "error"); }
        b.disabled = false;
        loadSchedules();
      };
      acts.appendChild(b);
    };
    btn(window.t("sch_run_now"), () => api(`/api/schedules/${t.id}/run`, { method: "POST" }));
    btn(t.enabled ? window.t("sch_pause") : window.t("sch_resume"),
      async () => { await api(`/api/schedules/${t.id}`, { method: "PATCH", body: { enabled: !t.enabled } }); refreshScheduledTasksCache(); });
    if (t.persona_id === "msg" || (Array.isArray(t.target_ids) && t.target_ids.length)) {
      btn(`✎ ${window.t("ct_edit")}`, () => openEditTimedMessageModal(t, () => loadSchedules()));
    }
    if (t.session_id) btn(window.t("sch_open_chat"), () => openScheduledChat(t));
    btn(window.t("sch_delete"), async () => {
      if (!(await uiConfirm(window.t("sch_delete_confirm").replace("{name}", t.name), { title: window.t("sch_delete"), danger: true, icon: "⏰" }))) return;
      await api(`/api/schedules/${t.id}`, { method: "DELETE" });
      refreshScheduledTasksCache();
    }, "btn-ghost small danger");
    list.appendChild(row);
  }
  _initScheduleForm();
}

function _initScheduleForm() {
  const preset = $("sch-preset");
  if (!preset || preset.dataset.ready) return;
  preset.dataset.ready = "1";
  const pSel = $("sch-persona");
  pSel.innerHTML = "";
  const runners = (state.personas || []).filter((x) => ["age", "ass"].includes(x.id));
  runners.sort((a, b) => (a.id === "age" ? -1 : b.id === "age" ? 1 : 0));
  for (const p of runners) {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = `${p.emoji || ""} ${p.name}`.trim();
    pSel.appendChild(o);
  }
  if (!pSel.options.length) pSel.innerHTML = `<option value="age">Agent</option>`;
  const d = new Date(Date.now() + 86400000);
  $("sch-date").value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const sync = () => {
    const v = preset.value;
    $("sch-time-wrap").classList.toggle("hidden", v === "every 1h" || v === "custom");
    $("sch-date-wrap").classList.toggle("hidden", v !== "once");
    $("sch-custom-wrap").classList.toggle("hidden", v !== "custom");
  };
  preset.onchange = sync;
  sync();
  $("sch-deliver").onchange = () => {
    const ch = $("sch-deliver").value;
    $("sch-deliver-note").classList.toggle("hidden", !ch || Boolean((state.scheduleChannels || {})[ch]));
  };
  $("sch-add").onclick = async () => {
    const prompt = $("sch-prompt").value.trim();
    if (!prompt) { uiToast(window.t("sch_need_prompt"), "error"); return; }
    const v = preset.value;
    const [hh, mm] = ($("sch-time").value || "09:00").split(":").map((x) => parseInt(x, 10) || 0);
    let schedule = v;
    if (v === "custom") schedule = $("sch-custom").value.trim();
    else if (v === "once") schedule = `once ${$("sch-date").value} ${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
    else if (v !== "every 1h") schedule = `${mm} ${hh} ${v.split(" ").slice(2).join(" ")}`;
    try {
      await api("/api/schedules", {
        method: "POST",
        body: {
          name: $("sch-name").value.trim() || prompt.split("\n")[0].slice(0, 40),
          prompt,
          schedule,
          persona_id: $("sch-persona").value || "age",
          deliver: $("sch-deliver").value,
        },
      });
      $("sch-name").value = "";
      $("sch-prompt").value = "";
      uiToast(window.t("sch_added"), "success", 1800);
      loadSchedules();
    } catch (err) {
      uiToast(err.message || String(err), "error");
    }
  };
}

/* ── Contacts: channel status strip + Connect Signal dialog ── */

async function refreshInboxChannels() {
  const strip = $("inbox-channels");
  if (!strip) return;
  let sig;
  try { sig = await api("/api/channels/signal"); } catch (_) { return; }
  state.signal = sig;
  const st = sig.status || {};
  const on = Boolean(st.connected);
  $("btn-signal-connect").classList.toggle("hidden", on);
  $("btn-signal-import").classList.toggle("hidden", !on);
  strip.innerHTML = "";
  const chip = document.createElement("span");
  chip.className = `chan-chip ${on ? "ok" : "off"}`;
  chip.textContent = on
    ? `🟢 Signal · ${st.account || ""}`
    : st.enabled ? `🟡 Signal · ${window.t("sig_not_running")}` : `⚪ Signal · ${window.t("sig_not_connected")}`;
  strip.appendChild(chip);
  if (!on && st.last_error) {
    const err = document.createElement("span");
    err.className = "muted small";
    err.textContent = st.last_error;
    strip.appendChild(err);
  }
}

let _sigPoll = null;

function _sigMsg(text, kind = "info") {
  const m = $("sig-msg");
  m.textContent = text || "";
  m.className = `small sig-msg ${kind}${text ? "" : " hidden"}`;
}

let _sigConnecting = false;

async function _sigConnect(number) {
  if (_sigConnecting) return;
  _sigConnecting = true;
  if (_sigPoll) { clearInterval(_sigPoll); _sigPoll = null; }
  // The QR code has done its job: show only the progress from here
  const body = $("sig-body");
  body.innerHTML = "";
  const row = document.createElement("div");
  row.className = "sig-row";
  row.innerHTML = `<span>⏳ <strong class="mono"></strong></span>`;
  row.querySelector("strong").textContent = number;
  body.appendChild(row);
  _sigMsg(window.t("sig_connecting"));
  try {
    const r = await api("/api/channels/signal/connect", { method: "POST", body: { account: number } });
    const imp = r.imported || {};
    let text = window.t("sig_connected");
    if (imp.error) text += ` ${window.t("sig_import_failed")}: ${imp.error}`;
    else if (imp.added || imp.updated) text += ` ${window.t("sig_imported").replace("{added}", imp.added || 0).replace("{updated}", imp.updated || 0)}`;
    else text += ` ${window.t("sig_contacts_coming")}`;
    _sigMsg(text, "ok");
    loadContacts();
    refreshInboxChannels();
    renderSignalModal(r);
  } catch (err) {
    _sigMsg(err.message || String(err), "error");
    try { renderSignalModal(await api("/api/channels/signal")); } catch (_) {}
  } finally {
    _sigConnecting = false;
  }
}

function renderSignalModal(sig) {
  const body = $("sig-body");
  body.innerHTML = "";
  const st = sig.status || {};
  if (!sig.cli_installed) {
    body.innerHTML = `<div class="small">${escapeHtml(window.t("sig_no_cli"))}</div>`;
    return;
  }
  if (st.connected) {
    const row = document.createElement("div");
    row.className = "sig-row";
    row.innerHTML = `<span>🟢 <strong></strong></span><button class="btn-ghost small danger"></button>`;
    row.querySelector("strong").textContent = `${window.t("sig_connected_as")} ${st.account}`;
    const b = row.querySelector("button");
    b.textContent = window.t("sig_disconnect");
    b.onclick = async () => {
      const r = await api("/api/channels/signal/disconnect", { method: "POST" });
      refreshInboxChannels();
      renderSignalModal(r);
    };
    body.appendChild(row);
    return;
  }
  const accounts = sig.accounts || [];
  if (accounts.length) {
    const h = document.createElement("div");
    h.className = "small sig-h";
    h.textContent = window.t("sig_found");
    body.appendChild(h);
    for (const num of accounts) {
      const row = document.createElement("div");
      row.className = "sig-row";
      row.innerHTML = `<span class="mono"></span><button class="btn-primary small"></button>`;
      row.querySelector("span").textContent = num;
      const b = row.querySelector("button");
      b.textContent = window.t("sig_use");
      b.onclick = () => _sigConnect(num);
      body.appendChild(row);
    }
  }
  for (const num of sig.stale_accounts || []) {
    const warn = document.createElement("div");
    warn.className = "small sig-msg error";
    warn.textContent = window.t("sig_stale").replace("{num}", num);
    body.appendChild(warn);
  }
  const h2 = document.createElement("div");
  h2.className = "small sig-h";
  h2.textContent = accounts.length ? window.t("sig_or_link") : window.t("sig_link_intro");
  body.appendChild(h2);
  const link = sig.link || {};
  if (link.status === "waiting" && link.uri) {
    const box = document.createElement("div");
    box.className = "sig-qr-wrap";
    box.innerHTML = `${link.qr_svg ? `<div class="sig-qr">${link.qr_svg}</div>` : ""}<ol class="small sig-steps"></ol>`;
    const ol = box.querySelector("ol");
    for (const k of ["sig_step1", "sig_step2", "sig_step3"]) {
      const li = document.createElement("li");
      li.textContent = window.t(k);
      ol.appendChild(li);
    }
    if (!link.qr_svg) {
      const code = document.createElement("code");
      code.className = "sig-uri";
      code.textContent = link.uri;
      box.appendChild(code);
    }
    body.appendChild(box);
    const cancel = document.createElement("button");
    cancel.className = "btn-ghost small";
    cancel.textContent = window.t("cancel");
    cancel.onclick = async () => { await api("/api/channels/signal/link", { method: "DELETE" }); openSignalModal(); };
    body.appendChild(cancel);
    _sigStartPoll();
    return;
  }
  if (link.status === "error") _sigMsg(`${window.t("sig_link_failed")}: ${link.error || ""}`, "error");
  const b = document.createElement("button");
  b.className = accounts.length ? "btn-ghost small" : "btn-primary small";
  b.textContent = window.t("sig_link_btn");
  b.onclick = async () => {
    b.disabled = true;
    _sigMsg(window.t("sig_link_starting"));
    try {
      const r = await api("/api/channels/signal/link", { method: "POST" });
      _sigMsg("");
      renderSignalModal(r);
    } catch (err) {
      _sigMsg(err.message || String(err), "error");
      b.disabled = false;
    }
  };
  body.appendChild(b);
}

function _sigStartPoll() {
  if (_sigPoll) return;
  _sigPoll = setInterval(async () => {
    if ($("signal-modal").classList.contains("hidden")) { clearInterval(_sigPoll); _sigPoll = null; return; }
    if (_sigConnecting) return;
    let r;
    try { r = await api("/api/channels/signal"); } catch (_) { return; }
    const ls = (r.link || {}).status;
    if (ls === "done" && r.link.number) {
      clearInterval(_sigPoll); _sigPoll = null;
      _sigConnect(r.link.number);
    } else if (ls !== "waiting") {
      clearInterval(_sigPoll); _sigPoll = null;
      renderSignalModal(r);
    }
  }, 2000);
}

async function openSignalModal() {
  const modal = $("signal-modal");
  modal.classList.remove("hidden");
  _sigMsg("");
  $("sig-close").onclick = () => modal.classList.add("hidden");
  modal.onclick = (e) => { if (e.target === modal) modal.classList.add("hidden"); };
  try {
    renderSignalModal(await api("/api/channels/signal"));
  } catch (err) {
    _sigMsg(err.message || String(err), "error");
  }
}
