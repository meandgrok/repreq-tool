/* bugBAY (bb.rqp) · Rosewood OS v0.1 front end.
 * Routes: #/ (desk) · #/bay/CHI · #/bay/CHI/A · #/find
 * Every write is sent as Owner with the ticket's etag (409 on stale conflict).
 * Implements Rosewood HIG Option 1 v2, collapsed rail rule, inline forms,
 * right-click menus, custom tooltips, host toast bus, sideCAB broadcast,
 * and Drive it with Grok unsaved-work query (query-dirty / dirty-state).
 */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const main = $("#main");

  const state = {
    meta: null,
    desk: null,
    bayData: null,
    rev: 0,
    follow: true,
    route: null,
    ticket: null,
    myTurn: sessionStorage.getItem("rqp.myturn") === "1",
    railCollapsed: localStorage.getItem("bb.rail.collapsed") === "1",
    replying: false,
    editing: false,
    filing: false,
    filingBay: "",
    addingBay: false,
    findQuery: "",
    cabAnnounced: null,
    replyTo: null,      // {ref, to} when an inline reply to one post is open
    drafts: {},         // ref -> {to: text}; "" is the reply box at the foot of the thread
    laneSeen: {},       // ref -> lane last drawn, to show a lane move
    moved: {},          // ref -> until-timestamp for the lane-move highlight
  };

  const LANE_NAME = {
    discussion: "Talking",
    paused: "Paused",
    run: "Agent's turn",
    test: "Your turn · check it",
    closed: "Your turn · seal it",
  };
  const LANE_SHORT = {
    discussion: "Talking",
    paused: "Paused",
    run: "Agent",
    test: "Check",
    closed: "Seal",
  };
  const LANE_ORDER = ["test", "closed", "run", "discussion", "paused"];
  const KIND_WORD = { IDA: "Idea", BUG: "Bug", CHG: "Change" };
  const TURN_NAME = { owner: "Owner", dev: "dev", qa: "QA" };
  const STATUS_LABEL = {
    active: "Active",
    on_hold: "On hold",
    shelved: "Shelved",
    shipped: "Shipped",
    retired: "Retired",
  };

  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (id) => `<svg aria-hidden="true"><use href="#${id}"/></svg>`;
  const who = (s) => (s === "owner" ? "Owner" : s || "someone");

  function ago(ts) {
    if (!ts) return "";
    const d = typeof ts === "number" ? new Date(ts * 1000) : (/^\d+$/.test(String(ts)) ? new Date(Number(ts) * 1000) : new Date(ts));
    if (isNaN(d)) return iso;
    const sec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
    if (sec < 60) return "just now";
    if (sec < 3600) return Math.floor(sec / 60) + "m ago";
    if (sec < 86400) return Math.floor(sec / 3600) + "h ago";
    if (sec < 86400 * 14) return Math.floor(sec / 86400) + "d ago";
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function splitBody(body) {
    const lines = String(body || "").replace(/\r\n/g, "\n").split("\n");
    const head = (lines.shift() || "").trim();
    const rest = lines.join("\n").trim();
    return [head, rest];
  }

  function inline(s) {
    return esc(s)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }

  function paragraphs(text) {
    return String(text || "")
      .replace(/\r\n/g, "\n")
      .split(/\n{2,}/)
      .map((p) => `<p>${inline(p.trim()).replace(/\n/g, "<br/>")}</p>`)
      .join("");
  }

  function nextReply(t) {
    const n = (t.thread ? t.thread.length : 0) + 1;
    let x = n, out = "";
    while (x >= 0) {
      out = String.fromCharCode(97 + (x % 26)) + out;
      x = Math.floor(x / 26) - 1;
    }
    return out;
  }

  function isHosted() {
    try {
      return !!(window.__DESK_EMBED || window.self !== window.top);
    } catch (_) {
      return true;
    }
  }

  /* ---------- Window Title Bar Rule ("bugBAY · item") ---------- */
  function setWindowTitle(sub) {
    const full = sub ? `bugBAY · ${sub}` : "bugBAY";
    document.title = full;
    const el = $("#winTitle");
    if (el) el.textContent = full;
  }

  /* ---------- Drive it with Grok: unsaved-work tracking & query-dirty ---------- */
  const driveSaves = { count: 0, ready: false, last: "" };

  function driveDirtyState() {
    let dirty = driveSaves.count > 0;
    let title = "";
    let item = "";

    if (state.ticket) {
      title = state.ticket.ref;
      item = `${state.ticket.bay}/${state.ticket.code}`;
    } else if (state.bayData) {
      title = state.bayData.name || state.bayData.code;
      item = state.bayData.code;
    }

    const replyBox = [...document.querySelectorAll("form[data-reply-form] textarea")].find((ta) => ta.value.trim());
    if (replyBox) {
      dirty = true;
      if (state.ticket) title = `${state.ticket.ref} (reply)`;
    }

    const editForm = $("#editForm");
    if (editForm && state.ticket) {
      const bVal = editForm.body ? editForm.body.value : "";
      const kVal = editForm.kind ? editForm.kind.value : state.ticket.kind;
      if (editForm.querySelector(".bb-conflict") ||
            bVal !== (editForm._baseBody ?? state.ticket.body ?? "") ||
            kVal !== (editForm._baseKind ?? state.ticket.kind)) {
        dirty = true;
        title = `${state.ticket.ref} (edit)`;
      }
    }

    const fileForm = $("#inlineFileForm");
    if (fileForm) {
      const bVal = fileForm.body ? fileForm.body.value.trim() : "";
      const pVal = fileForm.proof ? fileForm.proof.value.trim() : "";
      if (bVal || pVal) {
        dirty = true;
        title = "New ticket";
        item = fileForm.bay ? fileForm.bay.value : "";
      }
    }

    const bayForm = $("#inlineBayForm");
    if (bayForm) {
      const cVal = bayForm.code ? bayForm.code.value.trim() : "";
      const nVal = bayForm.name ? bayForm.name.value.trim() : "";
      const producerVal = bayForm.producer ? bayForm.producer.value.trim() : "";
      if (cVal || nVal || producerVal) {
        dirty = true;
        title = "New bay";
        item = cVal;
      }
    }

    return {
      dirty: !!dirty,
      title: String(title || "").replace(/\s+/g, " ").trim(),
      item: String(item || "").trim(),
    };
  }

  function reportDriveDirty() {
    if (!driveSaves.ready) return;
    let st;
    try {
      st = driveDirtyState();
    } catch (_) {
      st = { dirty: true, title: state.ticket ? state.ticket.ref : "bugBAY", item: "" };
    }
    document.documentElement.dataset.dirty = st.dirty ? "true" : "false";
    if (st.title) document.documentElement.dataset.documentTitle = st.title;
    else delete document.documentElement.dataset.documentTitle;
    window.__rosewoodDirty = st.dirty;

    const de = window.__DESK_EMBED;
    if (!de || !de.post || window.parent === window) return;
    const key = JSON.stringify(st);
    if (key === driveSaves.last) return;
    driveSaves.last = key;
    de.post("dirty", Object.assign({}, st));
  }

  window.addEventListener("message", (e) => {
    const de = window.__DESK_EMBED;
    const d = e && e.data;
    if (!de || !d || typeof d !== "object" || d.desk !== "cc.srf" || d.t !== "query-dirty") return;
    if (e.source !== window.parent || e.origin !== de.desk) return;
    reportDriveDirty();
    let st;
    try {
      st = driveDirtyState();
    } catch (_) {
      st = { dirty: true, title: state.ticket ? state.ticket.ref : "bugBAY", item: "" };
    }
    de.post("dirty-state", { query_id: d.query_id, dirty: st.dirty, title: st.title, item: st.item });
  });

  window.addEventListener("beforeunload", (e) => {
    let dirty = true;
    try { dirty = driveDirtyState().dirty; } catch (_) { /* warn rather than lose work */ }
    if (!dirty) return;
    e.preventDefault();
    e.returnValue = "";
    return "";
  });

  /* ---------- sideCAB Selection Broadcast ---------- */
  function announceCabinet(path) {
    const de = window.__DESK_EMBED;
    if (!de || !de.post) return;
    const p = String(path || "").trim();
    if (!p && state.cabAnnounced === null) return;
    if (p === state.cabAnnounced) return;
    state.cabAnnounced = p;
    de.post("active", { path: p });
  }

  /* ---------- API helper ---------- */
  async function api(path, body) {
    const opt = body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ as: "owner", source: "ui", ...body }) }
      : { cache: "no-store" };
    const writing = !!body && path !== "/api/view";
    if (writing) {
      driveSaves.count++;
      reportDriveDirty();
    }
    try {
      const down = () => new Error(writing
        ? "bugBAY isn't running, so this wasn't saved. Your text is still here."
        : "bugBAY isn't running.");
      let res;
      try {
        res = await fetch(path, opt);
      } catch (_) {
        throw down();
      }
      if (writing && res.status === 502) throw down();
      const data = await res.json().catch(() => ({ ok: false, error: res.statusText }));
      if (!res.ok || data.ok === false) {
        const err = new Error(data.error || `Request failed (${res.status})`);
        err.status = res.status;
        throw err;
      }
      return data;
    } finally {
      if (writing) {
        driveSaves.count = Math.max(0, driveSaves.count - 1);
        queueMicrotask(reportDriveDirty);
      }
    }
  }

  /* ---------- Standardized Toasts + Host Toast Bus ---------- */
  let toastTimer = null;
  function toast(msg, kind = "info") {
    const text = String(msg || "").trim();
    if (!text) return;
    if (isHosted()) {
      try {
        window.parent.postMessage(
          { type: "rosewood:toast", message: text, kind, rom: "bb.rqp", source: "bugBAY" },
          "*"
        );
      } catch (_) { /* ignore */ }
      return;
    }
    const el = $("#toast");
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, 2800);
  }

  function fail(e) {
    const msg = e && e.status === 409
      ? "That ticket changed while you were reading. Refreshed."
      : (e && e.message) || "Something went wrong.";
    toast(msg, "error");
    if (e && e.status === 409) render(true);
  }

  /* ---------- Custom Rosewood Tooltips ---------- */
  const tipEl = $("#rwTip");
  let tipTarget = null;
  let tipTimer = null;

  function hideTip() {
    clearTimeout(tipTimer);
    tipTarget = null;
    if (tipEl) tipEl.hidden = true;
  }

  function showTip(el) {
    const text = el && el.getAttribute("data-tip");
    if (!text) return hideTip();
    tipEl.textContent = text;
    tipEl.hidden = false;
    const r = el.getBoundingClientRect();
    const tw = tipEl.offsetWidth;
    const th = tipEl.offsetHeight;
    let left = r.left + r.width / 2 - tw / 2;
    let top = r.bottom + 7;
    if (top + th > window.innerHeight - 8) top = r.top - th - 7;
    left = Math.max(8, Math.min(window.innerWidth - tw - 8, left));
    top = Math.max(8, top);
    tipEl.style.left = left + "px";
    tipEl.style.top = top + "px";
  }

  document.addEventListener("pointerenter", (ev) => {
    const el = ev.target && ev.target.closest ? ev.target.closest("[data-tip]") : null;
    if (!el || el === tipTarget) return;
    tipTarget = el;
    clearTimeout(tipTimer);
    tipTimer = setTimeout(() => { if (tipTarget === el) showTip(el); }, 280);
  }, true);
  document.addEventListener("pointerleave", (ev) => {
    if (tipTarget && ev.target && ev.target.closest && ev.target.closest("[data-tip]") === tipTarget) hideTip();
  }, true);
  document.addEventListener("pointerdown", hideTip, true);
  document.addEventListener("scroll", hideTip, true);

  /* ---------- Custom Rosewood Dialog (no native alert/confirm/prompt) ---------- */
  function ask(title, html, okLabel = "OK", { hideCancel = false } = {}) {
    return new Promise((resolve) => {
      const dlg = $("#dialog"), scrim = $("#scrim");
      $("#dialogTitle").textContent = title;
      $("#dialogBody").innerHTML = html;
      const okBtn = $("#dialogOk");
      const cancelBtn = $("#dialogCancel");
      okBtn.textContent = okLabel;
      cancelBtn.hidden = hideCancel;
      dlg.hidden = false;
      scrim.hidden = false;
      const input = $("#dialogBody input, #dialogBody textarea");
      (input || okBtn).focus();

      function done(val) {
        dlg.hidden = true;
        scrim.hidden = true;
        okBtn.onclick = null;
        cancelBtn.onclick = null;
        scrim.onclick = null;
        document.removeEventListener("keydown", onKey);
        resolve(val);
      }
      function onKey(ev) {
        if (ev.key === "Escape") { ev.preventDefault(); done(null); }
        else if (ev.key === "Enter" && input && ev.target === input) { ev.preventDefault(); done(input.value); }
      }
      okBtn.onclick = () => done(input ? input.value : true);
      cancelBtn.onclick = () => done(null);
      scrim.onclick = () => done(null);
      document.addEventListener("keydown", onKey);
    });
  }

  function showShortcuts() {
    ask("Keyboard shortcuts", `
      <p class="bb-version" data-bb-version>${esc(state.meta && state.meta.version ? "bugBAY v" + state.meta.version : "bugBAY")}</p>
      <table class="rw-keys-table">
        <tr><td>Toggle sidebar</td><td><kbd>Ctrl</kbd> + <kbd>\</kbd></td></tr>
        <tr><td>Search tickets</td><td><kbd>/</kbd> or <kbd>Ctrl</kbd> + <kbd>K</kbd></td></tr>
        <tr><td>Go to Desk</td><td><kbd>Alt</kbd> + <kbd>H</kbd></td></tr>
        <tr><td>File a ticket</td><td><kbd>n</kbd></td></tr>
        <tr><td>Reply to open ticket</td><td><kbd>r</kbd></td></tr>
        <tr><td>Edit open ticket</td><td><kbd>e</kbd></td></tr>
        <tr><td>Next / previous ticket</td><td><kbd>j</kbd> / <kbd>k</kbd></td></tr>
        <tr><td>Close menu or form</td><td><kbd>Esc</kbd></td></tr>
      </table>
    `, "Done", { hideCancel: true });
  }

  /* ---------- Right-click & Popover Menu (HIG 04: 27px rows, 12px type, 1px rim) ---------- */
  const menuEl = $("#menu");
  let menuOff = null;

  function closeMenu() {
    menuEl.hidden = true;
    menuEl.innerHTML = "";
    if (menuOff) {
      document.removeEventListener("click", menuOff, true);
      document.removeEventListener("contextmenu", menuOff, true);
      menuOff = null;
    }
  }

  function openMenu(pos, items) {
    closeMenu();
    hideTip();
    menuEl.innerHTML = items.map((it, idx) => {
      if (it.sep) return '<div class="rw-menu-sep" role="separator"></div>';
      const cls = "rw-menu-item" + (it.on ? " is-on" : "") + (it.danger ? " is-danger" : "");
      return `<button type="button" class="${cls}" role="menuitem" data-mi="${idx}">${it.icon ? icon(it.icon) : ""}<span>${esc(it.label)}</span>${it.kbd ? `<kbd>${esc(it.kbd)}</kbd>` : ""}</button>`;
    }).join("");
    menuEl.hidden = false;

    let left = pos.x, top = pos.y;
    if (pos.anchor) {
      const r = pos.anchor.getBoundingClientRect();
      left = r.left;
      top = r.bottom + 5;
    }
    const mw = menuEl.offsetWidth, mh = menuEl.offsetHeight;
    left = Math.max(8, Math.min(window.innerWidth - mw - 8, left));
    top = Math.max(8, Math.min(window.innerHeight - mh - 8, top));
    menuEl.style.left = left + "px";
    menuEl.style.top = top + "px";

    menuEl.onclick = (ev) => {
      const btn = ev.target.closest("[data-mi]");
      if (!btn) return;
      const it = items[Number(btn.dataset.mi)];
      closeMenu();
      if (it && it.fn) it.fn();
    };
    setTimeout(() => {
      menuOff = (ev) => {
        if (!menuEl.contains(ev.target)) closeMenu();
      };
      document.addEventListener("click", menuOff, true);
      document.addEventListener("contextmenu", menuOff, true);
    }, 0);
  }

  /* ---------- Collapsible Left Rail (Anchored Toggle Rule) ---------- */
  function applyRailState() {
    const rail = $("#rail");
    const btn = $("#railToggle");
    rail.classList.toggle("is-collapsed", state.railCollapsed);
    btn.setAttribute("aria-expanded", String(!state.railCollapsed));
    btn.setAttribute("aria-label", state.railCollapsed ? "Show sidebar" : "Hide sidebar");
    btn.setAttribute("data-tip", state.railCollapsed ? "Show sidebar (Ctrl+\\)" : "Hide sidebar (Ctrl+\\)");
  }

  function toggleRail() {
    state.railCollapsed = !state.railCollapsed;
    localStorage.setItem("bb.rail.collapsed", state.railCollapsed ? "1" : "0");
    applyRailState();
  }

  function renderRail() {
    applyRailState();
    const d = state.desk;
    const isDesk = state.route && state.route.view === "desk";
    const navFeed = $("#navFeed");
    if (navFeed) navFeed.classList.toggle("is-active", !!(state.route && state.route.view === "feed"));
    const activeBay = state.route && state.route.view === "bay" ? state.route.bay : "";

    $("#navDesk").classList.toggle("is-active", !!isDesk);
    $("#navMyTurn").setAttribute("aria-pressed", String(state.myTurn));
    $("#btnNewTicket").setAttribute("aria-expanded", String(state.filing));
    $("#btnNewBay").setAttribute("aria-expanded", String(state.addingBay));

    const deskCountEl = $("#navDeskCount");
    const ownerTurnCount = d && d.tiles && Array.isArray(d.tiles.your_turn) ? d.tiles.your_turn.length : 0;
    deskCountEl.hidden = ownerTurnCount === 0;
    deskCountEl.textContent = String(ownerTurnCount);

    const bays = (d && d.bays) || [];
    const activeBays = bays.filter((b) => b.status === "active" || b.status === "on_hold");
    const shelfBays = bays.filter((b) => b.status !== "active" && b.status !== "on_hold");

    const bayRow = (b) => {
      const c = b.counts || {};
      const dots = [
        (c.test || 0) + (c.closed || 0) > 0 ? '<i class="rw-dot is-you"></i>' : "",
        (c.run || 0) > 0 ? '<i class="rw-dot is-agent"></i>' : "",
        (c.discussion || 0) > 0 ? '<i class="rw-dot is-talk"></i>' : "",
      ].join("");
      return `<button type="button" class="rw-bay-row ${activeBay === b.code ? "is-active" : ""}" data-go-bay="${esc(b.code)}" data-ctx-bay="${esc(b.code)}">
        <span class="rw-bay-code">${esc(b.code)}</span>
        <span class="rw-bay-name">${esc(b.name)}</span>
        <span class="rw-bay-dots">${dots}</span>
      </button>`;
    };

    let html = '<div class="rw-rail-section">Bays</div>';
    if (activeBays.length) {
      html += activeBays.map(bayRow).join("");
    } else {
      html += '<p class="bb-hint" style="padding:4px 9px">No active bays yet.</p>';
    }
    if (shelfBays.length) {
      html += `<details class="rw-shelf-details"><summary>${icon("i-chev")}Back shelf (${shelfBays.length})</summary>${shelfBays.map(bayRow).join("")}</details>`;
    }
    $("#railBays").innerHTML = html;
  }

  /* ---------- Inline Forms (Unified Toggle Style, Every Opener is a Closer) ---------- */
  function renderInlineFileForm(defaultBay) {
    if (!state.filing) return "";
    const bays = (state.desk && state.desk.bays) || [];
    const active = bays.filter((b) => b.status === "active" || b.status === "on_hold");
    const list = active.length ? active : bays;
    if (!list.length) {
      return `<section class="bb-inline-form">
        <div class="bb-inline-form-head"><h2>File a ticket</h2>
          <button type="button" class="rw-ghost-btn" data-act="close-file" aria-label="Close" data-tip="Close">${icon("i-x")}</button>
        </div>
        <p class="bb-hint">Create a bay first before filing a ticket.</p>
      </section>`;
    }
    const chosen = defaultBay || state.filingBay || list[0].code;
    const kinds = (state.meta && state.meta.kinds) || ["IDA", "BUG", "CHG"];
    const pris = (state.meta && state.meta.priorities) || ["Low", "Normal", "High", "Urgent"];
    return `<form class="bb-inline-form" id="inlineFileForm" autocomplete="off">
      <div class="bb-inline-form-head">
        <h2>File a ticket</h2>
        <button type="button" class="rw-ghost-btn" data-act="close-file" aria-label="Close" data-tip="Close">${icon("i-x")}</button>
      </div>
      <div class="bb-form-grid">
        <label class="bb-field"><span>Bay</span>
          <select name="bay">${list.map((b) => `<option value="${esc(b.code)}" ${b.code === chosen ? "selected" : ""}>${esc(b.code)} · ${esc(b.name)}</option>`).join("")}</select>
        </label>
      </div>
      <div class="bb-seg-row">
        <fieldset class="bb-seg"><legend>Kind</legend>
          ${kinds.map((k) => `<label><input type="radio" name="kind" value="${esc(k)}" ${k === "BUG" ? "checked" : ""}/>${esc(KIND_WORD[k] || k)}</label>`).join("")}
        </fieldset>
        <fieldset class="bb-seg"><legend>Priority</legend>
          ${pris.map((p) => `<label><input type="radio" name="priority" value="${esc(p)}" ${p === "Normal" ? "checked" : ""}/>${esc(p)}</label>`).join("")}
        </fieldset>
      </div>
      <label class="bb-field"><span>What happened</span>
        <textarea name="body" rows="5" required placeholder="First line is the headline.&#10;&#10;Then: what you expected, what you got, how to see it again."></textarea>
      </label>
      <label class="bb-field"><span>Proof <em>(File Cabinet paths, one per line, optional)</em></span>
        <textarea name="proof" rows="2" placeholder="optional"></textarea>
      </label>
      <div class="bb-form-foot">
        <p class="bb-hint">New tickets start in <strong>Talking</strong>.</p>
        <div class="bb-form-btns">
          <button type="button" class="rw-btn is-quiet" data-act="close-file">Cancel</button>
          <button type="submit" class="rw-cta-btn">${icon("i-file")}File ticket</button>
        </div>
      </div>
    </form>`;
  }

  function renderInlineBayForm() {
    if (!state.addingBay) return "";
    return `<form class="bb-inline-form" id="inlineBayForm" autocomplete="off">
      <div class="bb-inline-form-head">
        <h2>New bay</h2>
        <button type="button" class="rw-ghost-btn" data-act="close-bay" aria-label="Close" data-tip="Close">${icon("i-x")}</button>
      </div>
      <div class="bb-form-grid">
        <label class="bb-field"><span>Code <em>(2–4 capital letters)</em></span>
          <input name="code" required maxlength="4" pattern="[A-Za-z]{2,4}" placeholder="HRB" />
        </label>
        <label class="bb-field"><span>Product name</span>
          <input name="name" required placeholder="Harbor Notes" />
        </label>
        <label class="bb-field"><span>Producer <em>(optional)</em></span>
          <input name="producer" placeholder="e.g. Big Box" />
        </label>
      </div>
      <div class="bb-form-foot">
        <p class="bb-hint">One bay per product. Codes are permanent.</p>
        <div class="bb-form-btns">
          <button type="button" class="rw-btn is-quiet" data-act="close-bay">Cancel</button>
          <button type="submit" class="rw-cta-btn">${icon("i-plus")}Create bay</button>
        </div>
      </div>
    </form>`;
  }

  function turnPill(t) {
    if (!t.turn_now || t.sealed) return "";
    const label = TURN_NAME[t.turn_now] || t.turn_now;
    return `<button type="button" class="bb-turn is-${esc(t.turn_now)}" data-turn-set="${esc(t.bay)}/${esc(t.code)}" data-turn-now="${esc(t.turn_now)}" data-tip="${esc(label)}'s turn · click to hand it over"><i></i>${esc(label)}</button>`;
  }

  /* ---------- Desk View ---------- */
  function renderTile(dotCls, name, law, items, emptyText, count) {
    const shown = state.myTurn ? items.filter((t) => t.turn_now === "owner") : items;
    const rows = shown.length
      ? shown.map((t) => `<a class="bb-trow" href="#/bay/${esc(t.bay)}/${esc(t.code)}" data-ctx-ticket="${esc(t.bay)}/${esc(t.code)}">
          <span class="bb-kind is-${esc(t.kind)}">${esc(t.kind)}</span>
          <span class="bb-trow-ref">${esc(t.ref)}</span>
          <span class="bb-trow-head">${esc(t.headline || "(empty)")}</span>
          ${turnPill(t)}
        </a>`).join("")
      : `<p class="bb-tile-empty">${esc(emptyText)}</p>`;
    return `<section class="bb-tile">
      <div class="bb-tile-head">
        <span class="bb-tile-title"><i class="rw-dot ${dotCls}"></i>${esc(name)}</span>
        <span class="bb-tile-count">${count ?? shown.length}</span>
      </div>
      <p class="bb-tile-law">${esc(law)}</p>
      <div class="bb-tile-list">${rows}</div>
    </section>`;
  }

  function renderBayCard(b) {
    const c = b.counts || {};
    const open = (c.test || 0) + (c.closed || 0) + (c.run || 0) + (c.discussion || 0) + (c.paused || 0);
    const yours = (c.test || 0) + (c.closed || 0);
    return `<a class="bb-bay-card" href="#/bay/${esc(b.code)}" data-ctx-bay="${esc(b.code)}">
      <div class="bb-bay-card-top">
        <span class="bb-bay-card-code">${esc(b.code)}</span>
        <span class="bb-bay-card-status">${esc(STATUS_LABEL[b.status] || b.status)}</span>
      </div>
      <div class="bb-bay-card-name">${esc(b.name)}</div>
      <div class="bb-bay-card-meta">
        <span>${open} open${yours ? ` · ${yours} yours` : ""}</span>
        ${b.producer ? `<span>${esc(b.producer)}</span>` : ""}
      </div>
    </a>`;
  }

  async function renderDesk() {
    setWindowTitle("");
    announceCabinet("");
    state.ticket = null;
    state.bayData = null;
    const d = state.desk || (await api("/api/desk"));
    state.desk = d;
    state.rev = d.rev || state.rev;
    renderRail();

    const tiles = d.tiles || { your_turn: [], agents_turn: [], talking: [], paused: 0 };
    const pausedCount = Array.isArray(tiles.paused) ? tiles.paused.length : (typeof tiles.paused === "number" ? tiles.paused : 0);
    const activeBays = (d.bays || []).filter((b) => b.status === "active" || b.status === "on_hold");
    const shelfBays = (d.bays || []).filter((b) => b.status !== "active" && b.status !== "on_hold");

    main.innerHTML = `
      <header class="bb-head">
        <div class="bb-head-title">
          <h1>Desk</h1>
          <p class="bb-head-sub">One bay per product, where tickets move through lanes.</p>
        </div>
        <div class="bb-head-actions">
          <button type="button" class="rw-inline-toggle" data-act="toggle-bay" aria-expanded="${state.addingBay}">${icon("i-plus")}New bay</button>
          <button type="button" class="rw-cta-btn" data-act="toggle-file" aria-expanded="${state.filing}">${icon("i-file")}File a ticket</button>
        </div>
      </header>
      ${renderInlineBayForm()}
      ${renderInlineFileForm("")}
      <div class="bb-tiles">
        ${renderTile("is-you", "Your turn", "Check shipped work or seal agreed tickets", tiles.your_turn || [], "Nothing waiting on you.")}
        ${renderTile("is-agent", "Agent's turn", "Approved to build; moves to Check when shipped", tiles.agents_turn || [], "No tickets in run.")}
        ${renderTile("is-talk", "Talking", "Talk it through first; nobody builds yet", tiles.talking || [], "No open discussions.")}
        ${renderTile("is-hold", "Paused", "On hold until resumed", Array.isArray(tiles.paused) ? tiles.paused : [], pausedCount > 0 ? `${pausedCount} paused ${pausedCount === 1 ? "ticket" : "tickets"} across bays.` : "Nothing paused.", pausedCount)}
      </div>
      <h2 class="bb-section-title">Product bays</h2>
      ${activeBays.length
        ? `<div class="bb-bays-grid">${activeBays.map(renderBayCard).join("")}</div>`
        : `<div class="bb-empty"><h2>No product bays yet</h2><p>Create your first bay to start filing tickets.</p><button type="button" class="rw-inline-toggle" data-act="toggle-bay">${icon("i-plus")}New bay</button></div>`}
      ${shelfBays.length ? `<h2 class="bb-section-title" style="margin-top:26px">Back shelf</h2><div class="bb-bays-grid">${shelfBays.map(renderBayCard).join("")}</div>` : ""}
    `;
    reportDriveDirty();
  }

  /* ---------- v0.2 message-board thread ---------- */
  const POST_WORD = { progress: "Progress", question: "Question", shot: "Screenshot" };

  function clockTime(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    if (isNaN(d)) return "";
    const now = new Date();
    const time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    if (d.toDateString() === now.toDateString()) return "today " + time;
    const y = new Date(now); y.setDate(now.getDate() - 1);
    if (d.toDateString() === y.toDateString()) return "yesterday " + time;
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: d.getFullYear() === now.getFullYear() ? undefined : "numeric" }) + " · " + time;
  }

  function shotUrl(t, name) {
    return "/api/media/" + encodeURIComponent(t.bay) + "/" + encodeURIComponent(t.code) + "/" + encodeURIComponent(name);
  }

  function shotsHtml(t, shots) {
    if (!shots || !shots.length) return "";
    return '<div class="bb-shots">' + shots.map((s) => '<a class="bb-shot" href="' + shotUrl(t, s) + '" target="_blank" rel="noopener"><img src="' + shotUrl(t, s) + '" alt="Screenshot on ' + esc(t.ref) + '" loading="lazy"/></a>').join("") + "</div>";
  }

  function avatar(by) {
    const name = who(by);
    const initial = name.trim().charAt(0).toUpperCase() || "?";
    return '<span class="bb-avatar ' + (by === "owner" ? "is-owner" : "is-agent") + '" aria-hidden="true">' + esc(initial) + "</span>";
  }

  function replyFormHtml(t, to, inline) {
    const draft = (state.drafts[t.ref] && state.drafts[t.ref][to]) || "";
    const label = to === "" ? "Reply to the thread" : "Reply to /" + to;
    return '<form class="bb-inline-form bb-reply-form ' + (inline ? "is-inline" : "is-foot") + '" data-reply-form ' + (inline ? "" : 'id="replyForm" ') + 'data-to="' + esc(to) + '" data-ref="' + esc(t.ref) + '">' +
      '<label class="bb-field"><span>' + esc(label) + ' <em>as Owner</em></span>' +
      '<textarea name="text" rows="3" placeholder="' + (to === "" ? "Write a reply…" : "Answer /" + esc(to) + "…") + '">' + esc(draft) + "</textarea></label>" +
      '<div class="bb-form-foot"><div class="bb-form-btns">' +
      '<button type="button" class="rw-btn is-quiet" data-reply-cancel="' + esc(to) + '">Cancel</button>' +
      '<button type="submit" class="rw-cta-btn">' + icon("i-reply") + "Post reply</button></div></div></form>";
  }

  function postReplyButton(t, code) {
    if (t.sealed) return "";
    const open = state.replyTo && state.replyTo.ref === t.ref && state.replyTo.to === code;
    return '<button type="button" class="bb-post-reply" data-reply-to="' + esc(code) + '" aria-expanded="' + (!!open) + '">' + icon("i-reply") + (open ? "Close" : "Reply") + "</button>";
  }

  function inlineReplyHtml(t, code) {
    if (t.sealed || !state.replyTo || state.replyTo.ref !== t.ref || state.replyTo.to !== code) return "";
    return replyFormHtml(t, code, true);
  }

  function quoteHtml(t, to) {
    if (!to) return "";
    let by = "", text = "";
    if (to === "a") { by = t.added_by; text = splitBody(t.body)[0]; }
    else {
      const p = (t.thread || []).find((m) => m.code === to);
      if (!p) return '<p class="bb-quote">In reply to /' + esc(to) + "</p>";
      by = p.by; text = p.text;
    }
    const snip = String(text || "").split("\n")[0].slice(0, 110);
    return '<a class="bb-quote" href="#post-' + esc(to) + '" data-jump="' + esc(to) + '">' + icon("i-reply") + "<span>In reply to <b>/" + esc(to) + "</b> · " + esc(who(by)) + "</span><q>" + esc(snip) + "</q></a>";
  }

  function renderThread(t) {
    const [head, rest] = splitBody(t.body);
    const proofHtml = t.proof && t.proof.length
      ? '<ul class="bb-proof">' + t.proof.map((p) => {
          const isCab = /\.(rosedoc|md|markdown)$/i.test(p);
          return "<li>" + icon("i-clip") + (isCab ? '<button type="button" class="bb-proof-link" data-proof="' + esc(p) + '" data-tip="Show in sideCAB">' + esc(p) + "</button>" : esc(p)) + "</li>";
        }).join("") + "</ul>"
      : "";
    const first = '<article class="bb-post is-first ' + (t.added_by === "owner" ? "is-owner" : "") + '" id="post-a" data-post="a">' +
      avatar(t.added_by) +
      '<div class="bb-post-main"><header class="bb-post-head">' +
      '<span class="bb-post-by">' + esc(who(t.added_by)) + "</span>" +
      '<span class="bb-post-kind-tag">started this ' + esc((KIND_WORD[t.kind] || t.kind).toLowerCase()) + "</span>" +
      '<time class="bb-post-time">' + esc(clockTime(t.created)) + "</time>" +
      '<span class="bb-post-code">/a</span>' +
      (t.source ? '<span class="bb-post-via">via ' + esc(t.source) + "</span>" : "") +
      "</header>" +
      '<h2 class="bb-headline">' + inline(head || "(empty ticket)") + (t.seal ? '<span class="bb-stamp">' + esc(t.seal.note || "AGREED") + "</span>" : "") + "</h2>" +
      (rest ? '<div class="bb-body">' + paragraphs(rest) + "</div>" : "") +
      shotsHtml(t, t.first_shots) + proofHtml +
      '<div class="bb-post-foot">' + postReplyButton(t, "a") + "</div>" +
      inlineReplyHtml(t, "a") +
      "</div></article>";

    const posts = (t.thread || []).map((m) => {
      if (m.kind === "lane") {
        const laneReply = inlineReplyHtml(t, m.code);
        return '<div class="bb-lane-note" id="post-' + esc(m.code) + '" data-post="' + esc(m.code) + '">' +
          icon("i-lane") + "<span><b>" + esc(who(m.by)) + '</b> moved this from <span class="bb-lane-chip is-' + esc(m.lane_from || "") + '">' + esc(LANE_NAME[m.lane_from] || m.lane_from || "?") + '</span> to <span class="bb-lane-chip is-' + esc(m.lane_to || "") + '">' + esc(LANE_NAME[m.lane_to] || m.lane_to || "?") + "</span></span>" +
          '<span class="bb-lane-note-meta"><time>' + esc(clockTime(m.at)) + '</time><span class="bb-post-code">/' + esc(m.code) + "</span></span></div>" + (laneReply ? '<div class="bb-lane-reply">' + laneReply + "</div>" : "");
      }
      const kind = m.kind || "reply";
      const tag = POST_WORD[kind] ? '<span class="bb-post-tag is-' + esc(kind) + '">' + esc(POST_WORD[kind]) + "</span>" : "";
      return '<article class="bb-post ' + (m.by === "owner" ? "is-owner" : "") + (kind === "question" ? " is-question" : "") + '" id="post-' + esc(m.code) + '" data-post="' + esc(m.code) + '">' +
        avatar(m.by) +
        '<div class="bb-post-main"><header class="bb-post-head">' +
        '<span class="bb-post-by">' + esc(who(m.by)) + "</span>" + tag +
        '<time class="bb-post-time">' + esc(clockTime(m.at)) + "</time>" +
        '<span class="bb-post-code">/' + esc(m.code) + "</span></header>" +
        quoteHtml(t, m.to) +
        (m.text ? '<div class="bb-post-body">' + paragraphs(m.text) + "</div>" : "") +
        shotsHtml(t, m.shots) +
        '<div class="bb-post-foot">' + postReplyButton(t, m.code) + "</div>" +
        inlineReplyHtml(t, m.code) +
        "</div></article>";
    }).join("");
    const n = (t.thread || []).filter((m) => m.kind !== "lane").length;
    return '<section class="bb-board" aria-label="Thread">' +
      '<div class="bb-board-head"><span class="bb-label">Thread · ' + (n + 1) + (n === 0 ? " post" : " posts") + "</span></div>" +
      first + posts +
      (t.sealed || !state.replying ? "" : '<div class="bb-board-foot">' + replyFormHtml(t, "", false) + "</div>") +
      "</section>";
  }


  function renderTicketPane(t) {
    if (!t) {
      return `<div class="bb-empty"><h2>Pick a ticket</h2><p>Select a ticket from the bay list, or file a new one.</p></div>`;
    }
    const kinds = (state.meta && state.meta.kinds) || ["IDA", "BUG", "CHG"];
    const sealedBy = t.seal ? `Sealed (${t.seal.note || "AGREED"}) by ${who(t.seal.by)} · ${ago(t.seal.at)}` : "";

    const editFormHtml = state.editing ? `
      <form class="bb-inline-form" id="editForm" style="margin-top:14px" data-bay="${esc(t.bay)}" data-code="${esc(t.code)}" data-etag="${esc(t.etag || "")}">
        <div class="bb-inline-form-head">
          <h2>Edit ${esc(t.ref)}</h2>
          <button type="button" class="rw-ghost-btn" data-act="toggle-edit" aria-label="Close" data-tip="Close">${icon("i-x")}</button>
        </div>
        <fieldset class="bb-seg" style="margin-bottom:12px"><legend>Kind</legend>
          ${kinds.map((k) => `<label><input type="radio" name="kind" value="${esc(k)}" ${k === t.kind ? "checked" : ""}/>${esc(KIND_WORD[k] || k)}</label>`).join("")}
        </fieldset>
        <label class="bb-field"><span>Ticket text</span>
          <textarea name="body" rows="6" required>${esc(t.body || "")}</textarea>
        </label>
        <div class="bb-form-foot">
          <div class="bb-form-btns">
            <button type="button" class="rw-btn is-quiet" data-act="toggle-edit">Cancel</button>
            <button type="submit" class="rw-cta-btn">${icon("rw-ic-save")}Save changes</button>
          </div>
        </div>
      </form>` : "";

    const moved = state.moved[t.ref] && state.moved[t.ref] > Date.now();
    return `<article class="bb-paper bb-thread-paper">
      <div class="bb-paper-bar">
        <div class="bb-paper-meta">
          <span class="bb-paper-ref">${esc(t.ref)}</span>
          <span class="bb-kind is-${esc(t.kind)}">${esc(KIND_WORD[t.kind] || t.kind)}</span>
          <span class="bb-paper-lane ${moved ? "is-moved" : ""}" data-lane="${esc(t.lane)}">${esc(LANE_NAME[t.lane] || t.lane)}</span>
          ${moved ? `<span class="bb-moved-flag">moved</span>` : ""}
          ${t.priority && t.priority !== "Normal" ? `<span class="bb-pri is-${esc(t.priority)}">${esc(t.priority)}</span>` : ""}
          ${turnPill(t)}
        </div>
        <div class="bb-paper-acts">
          ${!t.sealed ? `<button type="button" class="rw-ghost-btn" data-act="toggle-reply" aria-label="Reply" data-tip="Reply (r)">${icon("i-reply")}</button>` : ""}
          <button type="button" class="rw-ghost-btn" data-act="toggle-edit" aria-expanded="${state.editing}" aria-label="Edit ticket" data-tip="Edit ticket (e)">${icon("rw-ic-edit")}</button>
          <button type="button" class="rw-ghost-btn" data-act="lane" aria-label="Move lane" data-tip="Move lane">${icon("i-lane")}</button>
          <button type="button" class="rw-ghost-btn" data-act="priority" aria-label="Priority" data-tip="Priority">${icon("i-flag")}</button>
          ${t.sealed
            ? `<button type="button" class="rw-ghost-btn" data-act="reopen" aria-label="Reopen seal" data-tip="Reopen seal">${icon("i-unlock")}</button>`
            : `<button type="button" class="rw-ghost-btn" data-act="seal" aria-label="Seal ticket" data-tip="Seal ticket">${icon("i-stamp")}</button>`}
          <button type="button" class="rw-ghost-btn" data-act="copy" aria-label="Copy ref" data-tip="Copy ref">${icon("rw-ic-copy-path")}</button>
          <button type="button" class="rw-ghost-btn is-danger" data-act="trash" aria-label="Move to trash" data-tip="Move to trash">${icon("i-trash")}</button>
        </div>
      </div>

      ${editFormHtml}

      ${t.seal
        ? `<div class="bb-sealnote"><span>${esc(sealedBy)}</span><button type="button" class="rw-btn is-quiet" data-act="reopen">${icon("i-unlock")}Reopen</button></div>`
        : t.lane === "closed"
          ? `<div class="bb-sealnote"><span>Agent work is done. Seal it when agreed.</span><button type="button" class="rw-cta-btn" data-act="seal">${icon("i-stamp")}Seal · agreed</button></div>`
          : ""}

      ${renderThread(t)}
    </article>`;
  }

  async function renderBay(code, tcode) {
    const res = await api(`/api/bays/${encodeURIComponent(code)}`);
    const b = res.bay;
    state.bayData = b;
    state.desk = await api("/api/desk").catch(() => state.desk);
    renderRail();

    const tickets = b.tickets || [];
    const shown = state.myTurn ? tickets.filter((t) => !t.sealed && t.turn_now === "owner") : tickets;
    let current = tcode ? tickets.find((t) => t.code === tcode) : shown[0] || tickets[0] || null;
    if (current) {
      const full = await api(`/api/tickets/${encodeURIComponent(code)}/${encodeURIComponent(current.code)}`);
      current = full.ticket;
    }
    state.ticket = current;
    setWindowTitle(current ? current.ref : b.name);
    announceCabinet("");

    // Detect lane moves before drawing either the list or the ticket header.
    noteLaneMoves(tickets.map((t) => ({ ref: `${b.code}·${t.code}`, lane: t.lane })));
    if (current) noteLaneMoves([current]);

    const groups = [];
    for (const lane of LANE_ORDER) {
      const list = shown.filter((t) => !t.sealed && t.lane === lane);
      if (list.length) groups.push({ title: LANE_NAME[lane], items: list });
    }
    const sealed = shown.filter((t) => t.sealed);
    if (sealed.length) groups.push({ title: "Sealed", items: sealed });

    const listHtml = groups.length
      ? groups.map((g) => `<div class="bb-lane-group">
          <h3><span>${esc(g.title)}</span><span>${g.items.length}</span></h3>
          ${g.items.map((t) => `<a class="bb-titem ${current && current.code === t.code ? "is-active" : ""} ${state.moved[`${b.code}·${t.code}`] > Date.now() ? "is-moved" : ""}" href="#/bay/${esc(b.code)}/${esc(t.code)}" data-ctx-ticket="${esc(b.code)}/${esc(t.code)}">
            <div class="bb-titem-top">
              <span class="bb-kind is-${esc(t.kind)}">${esc(t.kind)}</span>
              <span class="bb-trow-ref">${esc(t.ref)}</span>
              ${t.priority && t.priority !== "Normal" ? `<span class="bb-pri is-${esc(t.priority)}">${esc(t.priority)}</span>` : ""}
            </div>
            <div class="bb-titem-head">${esc(t.headline || "(empty)")}</div>
            <div class="bb-titem-foot">
              <span>${esc(ago(t.updated || t.created))}</span>
              ${t.replies ? `<span>· ${t.replies} ${t.replies === 1 ? "reply" : "replies"}</span>` : ""}
              ${t.sealed ? `<span>· ${esc(t.seal?.note || "SEALED")}</span>` : ""}
            </div>
          </a>`).join("")}
        </div>`).join("")
      : `<div class="bb-empty"><h2>No tickets here</h2><p>File the first ticket in ${esc(b.name)}.</p></div>`;

    const previousEdit = captureEdit();
    const focus = captureDrafts();
    // Use the latest positions: she may have scrolled while the ticket was loading.
    if (main.querySelector(".bb-bay-layout")) {
      bayScroll = {
        top: main.scrollTop,
        nested: [".bb-tlist", ".bb-ticket-col"].flatMap((selector) => {
          const el = main.querySelector(selector);
          return el ? [{ selector, top: el.scrollTop, left: el.scrollLeft }] : [];
        }),
      };
    }
    main.innerHTML = `
      <header class="bb-head">
        <div class="bb-head-title">
          <h1>${esc(b.name)} <span class="bb-bay-card-code" style="font-size:14px;vertical-align:middle">${esc(b.code)}</span></h1>
          <p class="bb-head-sub">${esc(STATUS_LABEL[b.status] || b.status)}${b.producer ? ` · ${esc(b.producer)}` : ""}${b.hands ? ` · ${esc(b.hands)}` : ""}</p>
        </div>
        <div class="bb-head-actions">
          <button type="button" class="rw-ghost-btn" data-act="bay-more" aria-label="Bay options" data-tip="Bay status & options">${icon("rw-ic-more")}</button>
          <button type="button" class="rw-cta-btn" data-act="toggle-file" data-bay="${esc(b.code)}" aria-expanded="${state.filing}">${icon("i-file")}File a ticket</button>
        </div>
      </header>
      ${renderInlineFileForm(b.code)}
      <div class="bb-bay-layout">
        <div class="bb-tlist">${listHtml}</div>
        <div class="bb-ticket-col">${renderTicketPane(current)}</div>
      </div>
    `;
    const newEdit = $("#editForm");
    if (newEdit && current) {
      // Use the browser's normalized value so line endings alone never make a form dirty.
      newEdit._baseBody = newEdit.body.value;
      newEdit._baseKind = current.kind;
    }
    restoreEdit(previousEdit);
    restoreFocus(focus);
    reportDriveDirty();
  }

  /* ---------- Front feed: latest posts across products ---------- */
  async function renderFeed() {
    setWindowTitle("Feed");
    announceCabinet("");
    state.ticket = null;
    state.bayData = null;
    state.desk = await api("/api/desk").catch(() => state.desk);
    renderRail();
    const f = await api("/api/feed?limit=80");
    state.rev = f.rev || state.rev;
    const posts = f.posts || [];
    const rows = posts.map((p) => {
      const go = `#/bay/${esc(p.bay)}/${esc(p.ticket)}`;
      const kindWord = p.kind === "request" ? `New ${(KIND_WORD[p.kind_ticket] || "").toLowerCase()}` : (POST_WORD[p.kind] || "");
      if (p.kind === "lane") {
        return `<a class="bb-feed-item is-lane" href="${go}">${icon("i-lane")}<span><b>${esc(who(p.by))}</b> moved <b>${esc(p.ref)}</b> from ${esc(LANE_NAME[p.lane_from] || p.lane_from || "?")} to ${esc(LANE_NAME[p.lane_to] || p.lane_to || "?")}</span><time>${esc(clockTime(p.at))}</time></a>`;
      }
      const [head, rest] = p.kind === "request" ? splitBody(p.text) : ["", p.text];
      const shots = (p.shots || []).length
        ? `<div class="bb-shots is-small">${p.shots.map((sh) => `<img src="${shotUrl({ bay: p.bay, code: p.ticket, ref: p.ref }, sh)}" alt="Screenshot on ${esc(p.ref)}" loading="lazy"/>`).join("")}</div>` : "";
      return `<a class="bb-feed-item ${p.by === "owner" ? "is-owner" : ""} ${p.kind === "question" ? "is-question" : ""}" href="${go}">
        ${avatar(p.by)}
        <div class="bb-feed-main">
          <div class="bb-feed-meta">
            <span class="bb-post-by">${esc(who(p.by))}</span>
            ${kindWord ? `<span class="bb-post-tag is-${esc(p.kind)}">${esc(kindWord)}</span>` : ""}
            <span>in</span><span class="bb-feed-ref">${esc(p.ref)}</span>
            <span class="bb-feed-bay">${esc(p.bay_name || p.bay)}</span>
            <span class="bb-lane-chip is-${esc(p.lane)}">${esc(LANE_SHORT[p.lane] || p.lane)}</span>
            <time>${esc(clockTime(p.at))}</time>
          </div>
          <div class="bb-feed-title">${esc(p.headline || "(empty ticket)")}</div>
          ${p.kind === "request"
            ? (rest ? `<div class="bb-feed-text">${paragraphs(rest)}</div>` : "")
            : `<div class="bb-feed-text">${p.to ? `<span class="bb-feed-to">↳ /${esc(p.to)}</span> ` : ""}${paragraphs(p.text)}</div>`}
          ${shots}
        </div>
      </a>`;
    }).join("");
    main.innerHTML = `
      <header class="bb-head">
        <div class="bb-head-title">
          <h1>Feed</h1>
          <p class="bb-head-sub">The latest posts across every product, newest first.</p>
        </div>
      </header>
      ${rows ? `<div class="bb-feed">${rows}</div>` : `<div class="bb-empty"><h2>No posts yet</h2><p>Posts show up here as tickets are filed and answered.</p></div>`}
    `;
    reportDriveDirty();
  }

  /* ---------- Edit drafts and conflicting saves ---------- */
  function editBase(f) {
    return "/api/tickets/" + encodeURIComponent(f.dataset.bay) + "/" + encodeURIComponent(f.dataset.code);
  }

  function captureDrafts() {
    document.querySelectorAll("form[data-reply-form]").forEach((f) => {
      const ref = f.dataset.ref, to = f.dataset.to || "";
      state.drafts[ref] = state.drafts[ref] || {};
      state.drafts[ref][to] = f.text.value;
    });
    const texts = [...document.querySelectorAll("form[data-reply-form] textarea")].map((ta) => ({
      ref: ta.form.dataset.ref, to: ta.form.dataset.to || "", top: ta.scrollTop, left: ta.scrollLeft,
    }));
    const a = document.activeElement;
    let focus = null;
    if (a && a.matches && a.matches("form[data-reply-form] textarea, #editForm textarea")) {
      const f = a.closest("form");
      focus = { reply: f.matches("[data-reply-form]") ? { ref: f.dataset.ref, to: f.dataset.to || "" } : null,
        edit: f.id === "editForm", start: a.selectionStart, end: a.selectionEnd,
        direction: a.selectionDirection, top: a.scrollTop, left: a.scrollLeft,
        viewportTop: a.getBoundingClientRect().top };
    }
    return { focus, texts };
  }

  function replyTextarea(ref, to) {
    return document.querySelector(`form[data-reply-form][data-ref="${CSS.escape(ref)}"][data-to="${CSS.escape(to)}"] textarea`);
  }

  function restoreFocus(saved) {
    if (!saved) return;
    for (const d of saved.texts) {
      const ta = replyTextarea(d.ref, d.to);
      if (ta) { ta.scrollTop = d.top; ta.scrollLeft = d.left; }
    }
    const focus = saved.focus;
    if (!focus) return;
    let el = null;
    if (focus.reply) el = replyTextarea(focus.reply.ref, focus.reply.to);
    else if (focus.edit) el = $("#editForm textarea");
    if (!el) return;
    el.focus({ preventScroll: true });
    try { el.setSelectionRange(focus.start, focus.end, focus.direction); } catch (_) { /* fine */ }
    pendingAnchor = { el, top: focus.viewportTop, innerTop: focus.top, innerLeft: focus.left };
    el.scrollTop = focus.top;
    el.scrollLeft = focus.left;
  }

  function noteLaneMoves(tickets) {
    const now = Date.now();
    for (const t of tickets || []) {
      const was = state.laneSeen[t.ref];
      if (was && was !== t.lane) {
        const until = now + 12000;
        state.moved[t.ref] = until;
        // Clear the highlight without redrawing, so it never interrupts a reply.
        setTimeout(() => {
          if (state.moved[t.ref] !== until) return;
          delete state.moved[t.ref];
          for (const item of main.querySelectorAll(".bb-titem.is-moved")) {
            if (item.dataset.ctxTicket.replace("/", "·") === t.ref) item.classList.remove("is-moved");
          }
          if (state.ticket && state.ticket.ref === t.ref) {
            main.querySelectorAll(".bb-paper-lane.is-moved").forEach((el) => el.classList.remove("is-moved"));
            main.querySelectorAll(".bb-moved-flag").forEach((el) => el.remove());
          }
        }, 12000);
      }
      state.laneSeen[t.ref] = t.lane;
    }
  }

  function captureEdit() {
    const f = $("#editForm");
    if (!f || !state.editing) return null;
    return { bay: f.dataset.bay, code: f.dataset.code, etag: f.dataset.etag,
      body: f.body.value, kind: f.kind.value, baseBody: f._baseBody, baseKind: f._baseKind,
      conflict: f.querySelector(".bb-conflict") };
  }

  function restoreEdit(d) {
    const f = $("#editForm");
    if (!d || !f || d.bay !== f.dataset.bay || d.code !== f.dataset.code) return;
    f.dataset.etag = d.etag;
    f._baseBody = d.baseBody;
    f._baseKind = d.baseKind;
    f.body.value = d.body;
    f.querySelectorAll('input[name="kind"]').forEach((r) => { r.checked = r.value === d.kind; });
    if (d.conflict) {
      f.querySelector(".bb-form-foot").before(d.conflict);
      f.querySelector('.bb-form-foot [type="submit"]').hidden = true;
    }
  }

  async function copyConflictText(panel, text) {
    try {
      await navigator.clipboard.writeText(text);
      toast("Copied.", "success");
    } catch (_) {
      let box = panel.querySelector(".bb-copy-fallback");
      if (!box) {
        box = document.createElement("textarea");
        box.className = "bb-copy-fallback";
        box.readOnly = true;
        box.rows = 4;
        box.setAttribute("aria-label", "Text to copy");
        panel.appendChild(box);
      }
      box.value = text;
      box.focus();
      box.select();
      toast("The text is selected so you can copy it.", "info");
    }
  }

  async function showEditConflict(f) {
    let saved = null;
    try { saved = (await api(editBase(f))).ticket; } catch (_) { /* keep the draft */ }
    const current = $("#editForm");
    if (current && current !== f && current.dataset.bay === f.dataset.bay && current.dataset.code === f.dataset.code) f = current;

    const panel = document.createElement("section");
    panel.className = "bb-conflict";
    panel.setAttribute("role", "alert");
    const copyMine = '<button type="button" class="rw-btn is-quiet" data-conflict="copy-mine">' + icon("rw-ic-copy-path") + 'Copy mine</button>';
    if (saved) {
      panel.dataset.etag = saved.etag || "";
      panel.innerHTML =
        '<h3>This ticket changed in another window. Your edit was not saved.</h3>' +
        '<p class="bb-conflict-label">Saved version · ' + esc(KIND_WORD[saved.kind] || saved.kind) + (saved.sealed ? " · Sealed" : "") + '</p>' +
        '<div class="bb-conflict-text">' + esc(saved.body || "") + '</div>' +
        (saved.sealed ? '<p class="bb-hint">The saved ticket is sealed. Copy your text, or use the saved version.</p>' : "") +
        '<div class="bb-form-btns">' +
        (saved.sealed ? "" : '<button type="button" class="rw-cta-btn" data-conflict="mine">Keep mine</button>') +
        '<button type="button" class="rw-btn is-quiet" data-conflict="saved">Use the saved one</button>' +
        copyMine +
        '<button type="button" class="rw-btn is-quiet" data-conflict="copy-saved">' + icon("rw-ic-copy-path") + 'Copy saved</button>' +
        '</div>';
    } else {
      panel.innerHTML =
        '<h3>This ticket changed in another window. Your edit was not saved.</h3>' +
        '<p class="bb-hint">The saved version could not be loaded. Your text is still in the edit box.</p>' +
        '<div class="bb-form-btns"><button type="button" class="rw-btn is-quiet" data-conflict="retry">Load saved version</button>' +
        copyMine + '</div>';
    }
    panel.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-conflict]");
      if (!btn) return;
      const live = panel.closest("form");
      if (!live) return;
      const what = btn.dataset.conflict;
      if (what === "copy-mine") return copyConflictText(panel, live.body.value);
      if (what === "copy-saved") return copyConflictText(panel, saved.body || "");
      if (live._saving) return;
      if (what === "retry") return showEditConflict(live);
      if (what === "mine") return saveEdit(live, panel.dataset.etag || "", true);
      if (what === "saved") {
        state.editing = false;
        await render(true);
      }
    });
    const old = f.querySelector(".bb-conflict");
    if (old) old.remove();
    const foot = f.querySelector(".bb-form-foot");
    foot.before(panel);
    foot.querySelector('[type="submit"]').hidden = true;
    reportDriveDirty();
  }

  async function saveEdit(f, expect, resolving = false) {
    if (f._saving) return;
    if (!resolving && f.querySelector(".bb-conflict")) return;
    f._saving = true;
    const body = f.body.value, kind = f.kind.value;
    const bay = f.dataset.bay, code = f.dataset.code;
    try {
      const result = await api(editBase(f) + "/edit", { body, kind, expect });
      const live = $("#editForm");
      const same = live && live.dataset.bay === bay && live.dataset.code === code;
      if (same && (live.body.value !== body || live.kind.value !== kind)) {
        const saved = result.ticket;
        live.dataset.etag = saved.etag;
        live._baseBody = saved.body || "";
        live._baseKind = saved.kind;
        const panel = live.querySelector(".bb-conflict");
        if (panel) panel.remove();
        live.querySelector('.bb-form-foot [type="submit"]').hidden = false;
        reportDriveDirty();
        return;
      }
      if (same) state.editing = false;
      toast("Updated " + bay + "·" + code, "success");
      await render(true);
    } catch (e) {
      if (e && e.status === 409) {
        await showEditConflict(f);
        toast("This ticket changed in another window. Your text is still here.", "warn");
      } else {
        fail(e);
      }
    } finally {
      f._saving = false;
    }
  }

  /* ---------- Find View ---------- */
  async function renderFind(q) {
    setWindowTitle("Find");
    announceCabinet("");
    state.ticket = null;
    state.bayData = null;
    state.findQuery = q;
    state.desk = state.desk || (await api("/api/desk").catch(() => null));
    renderRail();

    const hits = q.trim() ? (await api(`/api/find?q=${encodeURIComponent(q.trim())}`)).hits || [] : [];
    main.innerHTML = `
      <header class="bb-head">
        <div class="bb-head-title">
          <h1>Find</h1>
          <p class="bb-head-sub">Search ticket headlines, bodies, and replies across all bays.</p>
        </div>
      </header>
      <form class="bb-find-bar" id="findForm">
        <input name="q" type="search" value="${esc(q)}" placeholder="Search tickets…" autofocus />
        <button type="submit" class="rw-cta-btn">${icon("i-search")}Search</button>
      </form>
      <div class="bb-find-hits">
        ${!q.trim()
          ? '<p class="bb-hint">Type a word, ref, or phrase to search.</p>'
          : hits.length
            ? hits.map((h) => `<a class="bb-hit" href="#/bay/${esc(h.bay)}/${esc(h.code)}" data-ctx-ticket="${esc(h.bay)}/${esc(h.code)}">
                <div class="bb-hit-top">
                  <span class="bb-kind is-${esc(h.kind)}">${esc(h.kind)}</span>
                  <span class="bb-trow-ref">${esc(h.ref)}</span>
                  <span class="bb-trow-head">${esc(h.headline)}</span>
                  <span class="bb-paper-lane">${esc(LANE_SHORT[h.lane] || h.lane)}</span>
                </div>
                ${h.snippet ? `<p class="bb-hit-snip">${esc(h.snippet)}</p>` : ""}
              </a>`).join("")
            : '<div class="bb-empty"><h2>No matches</h2><p>Try a shorter word or bay code.</p></div>'}
      </div>
    `;
    reportDriveDirty();
  }

  /* ---------- Routing ---------- */
  function parseRoute() {
    const h = location.hash.replace(/^#\/?/, "");
    if (!h) return { view: "desk" };
    if (h === "feed") return { view: "feed" };
    if (h.startsWith("find")) {
      const m = h.match(/^find(?:\?(.*))?$/);
      const q = m && m[1] ? new URLSearchParams(m[1]).get("q") || "" : state.findQuery || "";
      return { view: "find", q };
    }
    const bm = h.match(/^bay\/([A-Za-z]{2,4})(?:\/([A-Za-z]{1,5}))?$/);
    if (bm) return { view: "bay", bay: bm[1].toUpperCase(), ticket: bm[2] ? bm[2].toUpperCase() : "" };
    return { view: "desk" };
  }

  let pendingAnchor = null;
  let bayScroll = null;

  async function render(keepScroll = false) {
    const scrollTop = keepScroll ? main.scrollTop : 0;
    pendingAnchor = null;
    bayScroll = null;
    const prevRef = state.ticket ? state.ticket.ref : "";
    state.route = parseRoute();
    const nextRef = state.route.view === "bay" && state.route.ticket ? `${state.route.bay}·${state.route.ticket}` : "";
    if (!keepScroll && prevRef !== nextRef) {
      state.replying = false;
      state.editing = false;
    }
    try {
      if (state.route.view === "desk") await renderDesk();
      else if (state.route.view === "bay") await renderBay(state.route.bay, state.route.ticket);
      else if (state.route.view === "find") await renderFind(state.route.q);
      else if (state.route.view === "feed") await renderFeed();
    } catch (e) {
      fail(e);
    }
    if (keepScroll) {
      main.scrollTop = bayScroll ? bayScroll.top : scrollTop;
      if (bayScroll) {
        for (const d of bayScroll.nested) {
          const el = main.querySelector(d.selector);
          if (el) { el.scrollTop = d.top; el.scrollLeft = d.left; }
        }
      }
      if (pendingAnchor && pendingAnchor.el.isConnected) {
        const { el, top, innerTop, innerLeft } = pendingAnchor;
        const delta = el.getBoundingClientRect().top - top;
        if (Math.abs(delta) >= 1) {
          main.scrollTop += delta;
          const rest = el.getBoundingClientRect().top - top;
          if (Math.abs(rest) > 1) window.scrollBy(0, rest);
        }
        el.scrollTop = innerTop;
        el.scrollLeft = innerLeft;
      }
    }
    pendingAnchor = null;
    bayScroll = null;
  }

  function tellView() {
    if (state.route && state.route.view === "bay") {
      api("/api/view", { bay: state.route.bay, ticket: state.route.ticket || "" }).catch(() => {});
    }
  }

  /* ---------- Ticket & Bay Actions ---------- */
  async function ticketAction(bay, code, kind, anchor) {
    let t = state.ticket && state.ticket.bay === bay && state.ticket.code === code ? state.ticket : null;
    if (!t) {
      const r = await api(`/api/tickets/${encodeURIComponent(bay)}/${encodeURIComponent(code)}`);
      t = r.ticket;
    }
    const base = `/api/tickets/${encodeURIComponent(t.bay)}/${encodeURIComponent(t.code)}`;

    if (kind === "copy") {
      try { await navigator.clipboard.writeText(t.ref); toast(`Copied ${t.ref}`, "success"); }
      catch (_) { toast(t.ref, "info"); }
      return;
    }
    if (kind === "lane") {
      const lanes = (state.meta && state.meta.lanes) || LANE_ORDER;
      openMenu(anchor ? { anchor } : { x: 200, y: 200 }, lanes.map((l) => ({
        label: LANE_NAME[l] || l,
        icon: "i-lane",
        on: t.lane === l,
        fn: async () => {
          try { await api(`${base}/lane`, { to: l, expect: t.etag }); toast(`Moved ${t.ref} to ${LANE_SHORT[l]}`, "success"); await render(true); }
          catch (e) { fail(e); }
        },
      })));
      return;
    }
    if (kind === "priority") {
      const pris = (state.meta && state.meta.priorities) || ["Low", "Normal", "High", "Urgent"];
      openMenu(anchor ? { anchor } : { x: 200, y: 200 }, pris.map((p) => ({
        label: p,
        icon: "i-flag",
        on: t.priority === p,
        fn: async () => {
          try { await api(`${base}/priority`, { level: p, expect: t.etag }); toast(`${t.ref} priority: ${p}`, "success"); await render(true); }
          catch (e) { fail(e); }
        },
      })));
      return;
    }
    if (kind === "seal") {
      const note = await ask(`Seal ${t.ref}`, `<p>Mark this ticket as agreed and close it to replies.</p><label class="bb-field"><span>Seal note</span><input value="AGREED" /></label>`, "Seal it");
      if (note === null) return;
      try { await api(`${base}/seal`, { note: note.trim() || "AGREED", expect: t.etag }); toast(`Sealed ${t.ref}`, "success"); await render(true); }
      catch (e) { fail(e); }
      return;
    }
    if (kind === "reopen") {
      try { await api(`${base}/reopen`, { expect: t.etag }); toast(`Reopened ${t.ref}`, "success"); await render(true); }
      catch (e) { fail(e); }
      return;
    }
    if (kind === "trash") {
      const ok = await ask(`Trash ${t.ref}?`, `<p>Moves <strong>${esc(t.ref)}</strong> to the bay's <code>_trash</code> folder. Nothing is permanently deleted.</p>`, "Move to trash");
      if (!ok) return;
      try {
        await api(`${base}/trash`, { expect: t.etag });
        toast(`${t.ref} moved to trash`, "success");
        if (state.route && state.route.view === "bay" && state.route.ticket === t.code) {
          location.hash = `#/bay/${t.bay}`;
        } else {
          await render(true);
        }
      } catch (e) { fail(e); }
    }
  }

  function openTurnMenu(bay, code, curTurn, pos) {
    const turns = (state.meta && state.meta.turns) || ["owner", "dev", "qa"];
    openMenu(pos, turns.map((turn) => ({
      label: `${TURN_NAME[turn] || turn}'s turn`,
      icon: "i-turn",
      on: curTurn === turn,
      fn: async () => {
        try {
          const cur = await api(`/api/tickets/${encodeURIComponent(bay)}/${encodeURIComponent(code)}`);
          await api(`/api/tickets/${encodeURIComponent(bay)}/${encodeURIComponent(code)}/turn`, { to: turn, expect: cur.ticket.etag });
          toast(`${bay}·${code} → ${TURN_NAME[turn]}'s turn`, "success");
          await render(true);
        } catch (e) { fail(e); }
      },
    })));
  }

  function openBayMenu(code, pos) {
    const statuses = (state.meta && state.meta.statuses) || ["active", "on_hold", "shelved", "shipped", "retired"];
    const b = ((state.desk && state.desk.bays) || []).find((x) => x.code === code) || (state.bayData && state.bayData.code === code ? state.bayData : null);
    openMenu(pos, [
      { label: "Open bay", icon: "i-bay", fn: () => { location.hash = `#/bay/${code}`; } },
      { label: "File a ticket here", icon: "i-file", fn: () => { state.filing = true; state.filingBay = code; render(true); } },
      { sep: true },
      ...statuses.map((st) => ({
        label: `Status: ${STATUS_LABEL[st] || st}`,
        icon: "i-check",
        on: b && b.status === st,
        fn: async () => {
          try {
            await api(`/api/bays/${encodeURIComponent(code)}`, { status: st });
            toast(`${code} marked ${STATUS_LABEL[st] || st}`, "success");
            state.desk = await api("/api/desk");
            await render(true);
          } catch (e) { fail(e); }
        },
      })),
    ]);
  }

  function openTicketContextMenu(bay, code, pos) {
    openMenu(pos, [
      { label: "Open ticket", icon: "i-file", fn: () => { location.hash = `#/bay/${bay}/${code}`; } },
      { label: "Reply", icon: "i-reply", kbd: "r", fn: () => { state.replying = true; location.hash = `#/bay/${bay}/${code}`; render(true).then(focusFootReply); } },
      { label: "Edit ticket", icon: "rw-ic-edit", kbd: "e", fn: () => { state.editing = true; location.hash = `#/bay/${bay}/${code}`; render(true); } },
      { sep: true },
      { label: "Move lane…", icon: "i-lane", fn: () => ticketAction(bay, code, "lane", null) },
      { label: "Set priority…", icon: "i-flag", fn: () => ticketAction(bay, code, "priority", null) },
      { label: "Hand turn…", icon: "i-turn", fn: () => openTurnMenu(bay, code, "", pos) },
      { sep: true },
      { label: "Seal ticket…", icon: "i-stamp", fn: () => ticketAction(bay, code, "seal", null) },
      { label: "Copy ref", icon: "rw-ic-copy-path", fn: () => ticketAction(bay, code, "copy", null) },
      { label: "Move to trash", icon: "i-trash", danger: true, fn: () => ticketAction(bay, code, "trash", null) },
    ]);
  }

  /* ---------- Event Wiring ---------- */
  $("#railToggle").onclick = toggleRail;
  $("#navDesk").onclick = () => { location.hash = "#/"; };
  if ($("#navFeed")) $("#navFeed").onclick = () => { location.hash = "#/feed"; };
  $("#navMyTurn").onclick = () => {
    state.myTurn = !state.myTurn;
    sessionStorage.setItem("rqp.myturn", state.myTurn ? "1" : "0");
    render(true);
  };
  $("#btnNewTicket").onclick = () => {
    state.filing = !state.filing;
    state.filingBay = state.route && state.route.view === "bay" ? state.route.bay : "";
    render(true);
  };
  $("#btnNewBay").onclick = () => {
    state.addingBay = !state.addingBay;
    if (state.addingBay && state.route && state.route.view !== "desk") location.hash = "#/";
    else render(true);
  };
  function toggleFollow() {
    state.follow = !state.follow;
    for (const el of document.querySelectorAll("#btnFollow, [data-mini='follow']")) {
      el.classList.toggle("is-on", state.follow);
      el.setAttribute("aria-pressed", String(state.follow));
      el.setAttribute("data-tip", state.follow ? "Following agents" : "Not following agents");
    }
    toast(state.follow ? "Following agents" : "Not following agents", "info");
  }
  $("#btnFollow").onclick = toggleFollow;
  $("#btnKeys").onclick = showShortcuts;

  $("#railMini").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-mini]");
    if (!b) return;
    const m = b.dataset.mini;
    if (m === "desk") location.hash = "#/";
    else if (m === "find") location.hash = "#/find";
    else if (m === "file") { state.filing = !state.filing; render(true); }
    else if (m === "follow") toggleFollow();
  });

  $("#railBays").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-go-bay]");
    if (b) location.hash = `#/bay/${b.dataset.goBay}`;
  });

  $("#railSearch").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      const q = ev.target.value.trim();
      state.findQuery = q;
      location.hash = q ? `#/find?q=${encodeURIComponent(q)}` : "#/find";
    }
  });

  async function copyPost(postEl, text, message) {
    try {
      await navigator.clipboard.writeText(text);
      toast(message, "success");
    } catch (_) {
      const panel = postEl.querySelector(".bb-post-main") || postEl;
      let box = panel.querySelector(".bb-copy-fallback");
      if (!box) {
        box = document.createElement("textarea");
        box.className = "bb-copy-fallback";
        box.readOnly = true;
        box.rows = 3;
        box.setAttribute("aria-label", "Text to copy");
        panel.appendChild(box);
      }
      box.value = text;
      box.focus();
      box.select();
      toast("The text is selected so you can copy it.", "info");
    }
  }

  document.addEventListener("contextmenu", (ev) => {
    if (!(ev.target instanceof Element)) return;
    const tEl = ev.target.closest("[data-ctx-ticket]");
    if (tEl) {
      ev.preventDefault();
      const [bay, code] = tEl.dataset.ctxTicket.split("/");
      openTicketContextMenu(bay, code, { x: ev.clientX, y: ev.clientY });
      return;
    }
    const bEl = ev.target.closest("[data-ctx-bay]");
    if (bEl) {
      ev.preventDefault();
      openBayMenu(bEl.dataset.ctxBay, { x: ev.clientX, y: ev.clientY });
      return;
    }
    // Keep text fields' own spelling and editing menus.
    if (ev.target.closest("textarea, input, select, form, [contenteditable='true']")) return;
    const postEl = ev.target.closest("#main .bb-board [data-post]");
    const t = state.ticket;
    if (!postEl || !t) return;
    const code = postEl.dataset.post;
    const entry = code === "a" ? { text: t.body || "" } : (t.thread || []).find((m) => m.code === code);
    if (!entry) return;
    ev.preventDefault();
    const items = [];
    if (!t.sealed) {
      items.push({ label: "Reply", icon: "i-reply", fn: () => {
        captureDrafts();
        state.replyTo = { ref: t.ref, to: code };
        render(true).then(() => {
          const ta = main.querySelector("form[data-reply-form][data-to='" + CSS.escape(code) + "'] textarea");
          if (ta) { ta.focus(); ta.scrollIntoView({ block: "nearest" }); }
        });
      } });
    }
    const fullCode = t.ref + "/" + code;
    items.push(
      { label: "Copy text", icon: "rw-ic-copy-path", fn: () => copyPost(postEl, entry.text || "", "Copied post text.") },
      { label: "Copy post code", icon: "rw-ic-copy-path", fn: () => copyPost(postEl, fullCode, "Copied " + fullCode) }
    );
    openMenu({ x: ev.clientX, y: ev.clientY }, items);
  });

  function focusFootReply() {
    const ta = main.querySelector("form[data-reply-form][data-to=''] textarea");
    if (ta) { ta.focus(); ta.scrollIntoView({ block: "nearest" }); }
  }

  main.addEventListener("click", (ev) => {
    const rb = ev.target.closest("[data-reply-to]");
    if (rb && state.ticket) {
      captureDrafts();
      const to = rb.dataset.replyTo;
      const open = state.replyTo && state.replyTo.ref === state.ticket.ref && state.replyTo.to === to;
      state.replyTo = open ? null : { ref: state.ticket.ref, to };
      render(true).then(() => {
        const ta = main.querySelector(`form[data-reply-form][data-to="${CSS.escape(to)}"] textarea`);
        if (ta) ta.focus();
      });
      return;
    }
    const rc = ev.target.closest("[data-reply-cancel]");
    if (rc) {
      const to = rc.dataset.replyCancel;
      const ref = rc.closest("form").dataset.ref;
      if (state.drafts[ref]) state.drafts[ref][to] = "";
      if (to) state.replyTo = null; else state.replying = false;
      render(true);
      return;
    }
    const jump = ev.target.closest("[data-jump]");
    if (jump) {
      ev.preventDefault();
      const el = document.getElementById("post-" + jump.dataset.jump);
      if (el) {
        el.scrollIntoView({ block: "center", behavior: "smooth" });
        el.classList.add("is-flash");
        setTimeout(() => el.classList.remove("is-flash"), 1600);
      }
      return;
    }
    const feedGo = ev.target.closest("[data-feed-go]");
    if (feedGo) { location.hash = feedGo.dataset.feedGo; return; }
    const turnBtn = ev.target.closest("[data-turn-set]");
    if (turnBtn) {
      ev.preventDefault();
      ev.stopPropagation();
      const [bay, code] = turnBtn.dataset.turnSet.split("/");
      openTurnMenu(bay, code, turnBtn.dataset.turnNow, { anchor: turnBtn });
      return;
    }
    const proofBtn = ev.target.closest("[data-proof]");
    if (proofBtn) {
      announceCabinet(proofBtn.dataset.proof);
      toast("Sent proof path to sideCAB", "info");
      return;
    }
    const actBtn = ev.target.closest("[data-act]");
    if (!actBtn) return;
    const act = actBtn.dataset.act;
    if (act === "toggle-file") {
      state.filing = !state.filing;
      state.filingBay = actBtn.dataset.bay || (state.route && state.route.bay) || "";
      render(true);
    } else if (act === "close-file") {
      state.filing = false;
      render(true);
    } else if (act === "toggle-bay") {
      state.addingBay = !state.addingBay;
      render(true);
    } else if (act === "close-bay") {
      state.addingBay = false;
      render(true);
    } else if (act === "toggle-reply") {
      captureDrafts();
      state.replying = !state.replying;
      render(true).then(() => { if (state.replying) focusFootReply(); });
      return;
      focusFootReply();
    } else if (act === "toggle-edit") {
      state.editing = !state.editing;
      render(true).then(() => { const ta = $("#editForm textarea"); if (ta) ta.focus(); });
    } else if (act === "bay-more" && state.bayData) {
      openBayMenu(state.bayData.code, { anchor: actBtn });
    } else if (state.ticket) {
      ticketAction(state.ticket.bay, state.ticket.code, act, actBtn);
    }
  });

  main.addEventListener("submit", async (ev) => {
    const f = ev.target;
    if (f.id === "inlineFileForm") {
      ev.preventDefault();
      const proof = f.proof.value.split("\n").map((s) => s.trim()).filter(Boolean);
      try {
        const r = await api(`/api/bays/${encodeURIComponent(f.bay.value)}/tickets`, {
          body: f.body.value,
          kind: f.kind.value,
          priority: f.priority.value,
          proof,
        });
        state.filing = false;
        f.reset();
        reportDriveDirty();
        toast(`Filed ${r.ticket.ref}`, "success");
        state.desk = await api("/api/desk");
        location.hash = `#/bay/${r.ticket.bay}/${r.ticket.code}`;
      } catch (e) { fail(e); }
    } else if (f.id === "inlineBayForm") {
      ev.preventDefault();
      try {
        const r = await api("/api/bays", {
          code: f.code.value.trim().toUpperCase(),
          name: f.name.value.trim(),
          producer: f.producer.value.trim(),
        });
        state.addingBay = false;
        f.reset();
        reportDriveDirty();
        toast(`Created bay ${r.bay.code}`, "success");
        state.desk = await api("/api/desk");
        location.hash = `#/bay/${r.bay.code}`;
      } catch (e) { fail(e); }
    } else if (f.matches("[data-reply-form]") && state.ticket) {
      ev.preventDefault();
      const to = f.dataset.to || "";
      if (!f.text.value.trim()) { f.text.focus(); return; }
      try {
        await api(`/api/tickets/${encodeURIComponent(state.ticket.bay)}/${encodeURIComponent(state.ticket.code)}/reply`, {
          text: f.text.value,
          to,
        });
        if (state.drafts[f.dataset.ref]) state.drafts[f.dataset.ref][to] = "";
        f.text.value = "";
        if (to) state.replyTo = null; else state.replying = false;
        toast(to ? `Replied to /${to} on ${state.ticket.ref}` : `Replied on ${state.ticket.ref}`, "success");
        await render(true);
        const last = main.querySelector(".bb-post:last-of-type, .bb-lane-note:last-of-type");
        if (last) last.scrollIntoView({ block: "nearest", behavior: "smooth" });
      } catch (e) { fail(e); }
    } else if (f.id === "editForm" && state.ticket) {
      ev.preventDefault();
      await saveEdit(f, f.dataset.etag || "");
    } else if (f.id === "findForm") {
      ev.preventDefault();
      const q = f.q.value.trim();
      state.findQuery = q;
      location.hash = q ? `#/find?q=${encodeURIComponent(q)}` : "#/find";
    }
  });

  /* ---------- Keyboard Shortcuts ---------- */
  document.addEventListener("keydown", (ev) => {
    const tag = (ev.target && ev.target.tagName) || "";
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (ev.target && ev.target.isContentEditable);

    if ((ev.ctrlKey || ev.metaKey) && ev.key === "\\") {
      ev.preventDefault();
      toggleRail();
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      if (state.railCollapsed) toggleRail();
      $("#railSearch").focus();
      return;
    }
    if (ev.altKey && ev.key.toLowerCase() === "h") {
      ev.preventDefault();
      location.hash = "#/";
      return;
    }
    if (ev.key === "Escape") {
      if (!menuEl.hidden) { closeMenu(); return; }
      if (!$("#dialog").hidden) return;
      if (state.replyTo && !driveDirtyState().dirty) { state.replyTo = null; render(true); return; }
      if (state.editing && !driveDirtyState().dirty) { state.editing = false; render(true); return; }
      if (state.filing && !driveDirtyState().dirty) { state.filing = false; render(true); return; }
      if (state.addingBay && !driveDirtyState().dirty) { state.addingBay = false; render(true); return; }
      return;
    }
    if (typing || ev.ctrlKey || ev.metaKey || ev.altKey) return;

    if (ev.key === "/") {
      ev.preventDefault();
      if (state.railCollapsed) toggleRail();
      $("#railSearch").focus();
    } else if (ev.key === "?") {
      ev.preventDefault();
      showShortcuts();
    } else if (ev.key === "n") {
      ev.preventDefault();
      state.filing = !state.filing;
      state.filingBay = state.route && state.route.bay ? state.route.bay : "";
      render(true);
    } else if (ev.key === "r" && state.ticket && !state.ticket.sealed) {
      ev.preventDefault();
      captureDrafts();
      state.replying = true;
      render(true).then(focusFootReply);
    } else if (ev.key === "e" && state.ticket) {
      ev.preventDefault();
      state.editing = !state.editing;
      render(true).then(() => { const ta = $("#editForm textarea"); if (ta) ta.focus(); });
    } else if ((ev.key === "j" || ev.key === "k") && state.bayData && state.bayData.tickets && state.bayData.tickets.length) {
      ev.preventDefault();
      const list = state.bayData.tickets;
      const idx = state.ticket ? list.findIndex((x) => x.code === state.ticket.code) : -1;
      const next = ev.key === "j" ? Math.min(list.length - 1, idx + 1) : Math.max(0, idx - 1);
      if (list[next]) location.hash = `#/bay/${state.bayData.code}/${list[next].code}`;
    }
  });

  /* ---------- Dirty-state reactive listeners ---------- */
  driveSaves.ready = true;
  const laterDirty = () => queueMicrotask(reportDriveDirty);
  ["input", "change", "compositionend", "submit", "reset"].forEach((t) => {
    document.addEventListener(t, () => { reportDriveDirty(); laterDirty(); });
  });
  ["click", "keydown", "keyup"].forEach((t) => {
    document.addEventListener(t, laterDirty, true);
  });

  /* ---------- Follow Polling & Boot ---------- */
  async function poll() {
    try {
      const v = await api(`/api/changes?since=${state.rev}`);
      if (v.changed) {
        state.rev = v.rev;
        const typing = driveDirtyState().dirty;
        const busy = typing || state.filing || state.addingBay || !$("#dialog").hidden || !menuEl.hidden;
        if (state.follow && v.by && v.by !== "owner" && v.bay && !busy) {
          const want = `#/bay/${v.bay}${v.ticket ? "/" + v.ticket : ""}`;
          if (location.hash !== want) { location.hash = want; return; }
        }
        // Redraw even while she is typing: drafts, caret and scroll are kept across the redraw.
        state.desk = await api("/api/desk").catch(() => state.desk);
        await render(true);
      }
    } catch (_) { /* rom restarting; try again */ }
  }
  setInterval(poll, 2500);

  window.addEventListener("hashchange", () => {
    render();
    if (state.route && state.route.view === "bay") tellView();
  });

  Promise.all([
    api("/api/meta").then((m) => {
      state.meta = m;
      document.querySelectorAll("[data-bb-version]").forEach((el) => { el.textContent = m.version ? "bugBAY v" + m.version : ""; });
    }).catch(() => {}),
    api("/api/desk").then((d) => { state.desk = d; state.rev = d.rev || 0; }).catch(() => {}),
  ]).finally(() => {
    render();
    reportDriveDirty();
  });
})();
