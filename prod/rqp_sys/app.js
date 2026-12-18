/* REPREQ (bb.rqp) front end. Read first: nothing opens as a form until asked.
 * Routes: #/  (desk) · #/bay/CHI · #/bay/CHI/A · #/find
 * Every write is sent as Owner (this window is hers) with the ticket's etag,
 * so a save based on a stale page is refused (409) instead of landing. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const main = $("#main");
  const state = { meta: null, rev: 0, follow: true, route: null, ticket: null, replying: false,
    myTurn: sessionStorage.getItem("rqp.myturn") === "1" };

  const LANE_NAME = { discussion: "Talking", paused: "Paused", run: "Agent's turn", test: "Your turn · check it", closed: "Your turn · seal it" };
  const LANE_SHORT = { discussion: "Talking", paused: "Paused", run: "Agent", test: "Check", closed: "Seal" };
  const LANE_ORDER = ["test", "closed", "run", "discussion", "paused"];
  const KIND_WORD = { IDA: "Idea", BUG: "Bug", CHG: "Change" };
  /* RQP·S: whose move it is. turn_now is the stored turn, or what the lane implies. */
  const TURN_NAME = { owner: "Owner", dev: "dev", qa: "QA" };
  const TURN_DOT = { owner: "you", dev: "agent", qa: "talk" };
  const turnPill = (t) => (t.turn_now && !t.sealed
    ? `<span class="rqp-turn is-${esc(t.turn_now)}" role="button" tabindex="0" data-turn-set="${esc(t.bay)}/${esc(t.code)}" data-turn-now="${esc(t.turn_now)}" title="${esc(TURN_NAME[t.turn_now] || t.turn_now)}'s turn. Tap to hand it over."><i></i>${esc(TURN_NAME[t.turn_now] || t.turn_now)}</span>` : "");

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (id) => `<svg aria-hidden="true"><use href="#i-${id}"/></svg>`;
  const inline = (s) => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>");
  const ago = (t) => {
    if (!t) return "";
    const s = Math.max(0, Date.now() / 1000 - t);
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.round(s / 60)}m ago`;
    if (s < 86400) return `${Math.round(s / 3600)}h ago`;
    if (s < 86400 * 6) return `${Math.round(s / 86400)}d ago`;
    return new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  };
  const who = (n) => (n === "owner" ? "Owner" : n || "someone");

  async function api(path, body) {
    const opt = body ? { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ as: "owner", source: "ui", ...body }) } : {};
    const res = await fetch(path, opt);
    let data = {};
    try { data = await res.json(); } catch (_) { /* not json */ }
    if (!res.ok || data.ok === false) {
      const err = new Error(data.error || `REPREQ answered ${res.status}`);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  /* ---------- toast, dialog, menu ---------- */
  let toastTimer = 0;
  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg; t.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 2600);
  }
  function fail(e) {
    toast(e.status === 409 ? "That changed somewhere else. Showing the newest copy." : e.message);
    if (e.status === 409) render();
  }
  function ask(title, html, okLabel = "OK") {
    return new Promise((done) => {
      const d = $("#dialog");
      $("#dialogTitle").textContent = title;
      $("#dialogBody").innerHTML = html;
      $("#dialogOk").textContent = okLabel;
      d.hidden = false; $("#dialogOk").focus();
      const close = (v) => { d.hidden = true; $("#dialogOk").onclick = $("#dialogCancel").onclick = null; done(v); };
      $("#dialogOk").onclick = () => close(true);
      $("#dialogCancel").onclick = () => close(false);
    });
  }
  function menu(anchor, items) {
    const m = $("#menu");
    m.innerHTML = items.map((it, i) => `<button type="button" role="menuitem" data-i="${i}" ${it.current ? 'aria-current="true"' : ""}
      style="${it.lane ? `--lane: var(--rqp-${it.lane})` : ""}">${it.dot ? "<i></i>" : ""}<span>${esc(it.label)}</span>${it.sub ? `<span class="sub">${esc(it.sub)}</span>` : ""}</button>`).join("");
    const r = anchor.getBoundingClientRect();
    m.hidden = false;
    m.style.top = `${r.bottom + 6}px`;
    m.style.left = `${Math.max(8, Math.min(r.right - m.offsetWidth, innerWidth - m.offsetWidth - 8))}px`;
    m.onclick = (ev) => {
      const b = ev.target.closest("button[data-i]");
      if (!b || b.getAttribute("aria-current")) return;
      m.hidden = true; items[+b.dataset.i].run();
    };
    setTimeout(() => document.addEventListener("click", function off(ev) {
      if (!m.contains(ev.target)) { m.hidden = true; document.removeEventListener("click", off); }
    }), 0);
  }
  addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    $("#menu").hidden = true;
    if (!$("#dialog").hidden) $("#dialogCancel").click();
    if (!$("#sheet").hidden) closeSheet();
  });

  /* ---------- desk ---------- */
  function tile(cls, name, law, items, emptyText) {
    const top = items.slice(0, 4);
    return `<section class="rqp-tile ${cls}">
      <div class="rqp-tile-top"><span class="rqp-tile-count">${items.length}</span>
        <div><div class="rqp-tile-name">${esc(name)}</div><div class="rqp-tile-law">${esc(law)}</div></div></div>
      ${top.length ? `<ol>${top.map((t) => `<li><a href="#/bay/${t.bay}/${t.code}"><span class="rqp-ref">${esc(t.ref)}</span><span class="h">${esc(t.headline)}</span>${turnPill(t)}</a></li>`).join("")}</ol>` : `<p class="empty">${esc(emptyText)}</p>`}
      ${items.length > top.length ? `<span class="more">and ${items.length - top.length} more</span>` : ""}
    </section>`;
  }
  function dots(c, turns) {
    const parts = [];
    const you = turns ? turns.owner || 0 : (c.test || 0) + (c.closed || 0);
    if (you) parts.push(`<span class="you"><i></i>${you} for you</span>`);
    if (c.run) parts.push(`<span class="agent"><i></i>${c.run} with the agent</span>`);
    if (c.discussion) parts.push(`<span class="talk"><i></i>${c.discussion} talking</span>`);
    if (c.paused) parts.push(`<span class="hold"><i></i>${c.paused} paused</span>`);
    return `<div class="rqp-dots">${parts.join("") || '<span class="quiet">Nothing open</span>'}</div>`;
  }
  const statusWord = (s) => ({ active: "Active", on_hold: "On hold", shelved: "Shelved", shipped: "Shipped", retired: "Retired" }[s] || s);
  function bayCard(b) {
    const people = [b.producer, b.hands].filter(Boolean).join(" · ");
    return `<a class="rqp-bay" href="#/bay/${b.code}">
      <div class="rqp-bay-top"><span class="rqp-bay-code">${esc(b.code)}</span><span class="rqp-status is-${b.status}">${esc(statusWord(b.status))}</span></div>
      <div><div class="rqp-bay-name">${esc(b.name)}</div>${people ? `<div class="rqp-bay-who">${esc(people)}</div>` : ""}</div>
      ${dots(b.counts, b.turns)}
    </a>`;
  }
  async function renderDesk() {
    const d = await api("/api/desk");
    state.rev = d.rev;
    const t = d.tiles;
    const front = d.bays.filter((b) => b.shelf === "front");
    const back = d.bays.filter((b) => b.shelf === "back");
    const open = front.reduce((n, b) => n + b.open, 0);
    main.innerHTML = `<div class="rqp-wrap">
      <div class="rqp-hero"><div class="grow"><span class="rqp-label">Big Box · bug bay</span>
        <h1>${t.your_turn.length ? `${t.your_turn.length} waiting on you` : "Nothing waiting on you"}</h1>
        <p>${open} open across ${front.length} bay${front.length === 1 ? "" : "s"}${t.paused ? ` · ${t.paused} paused` : ""}</p></div>
        <button type="button" class="rqp-btn is-primary" data-file>${icon("file")}File a ticket</button></div>
      <div class="rqp-tiles">
        ${tile("is-you", "Your turn", "check it, or seal it", t.your_turn, "Nothing to check.")}
        ${tile("is-agent", "Agent's turn", "being built, then sent to you", t.agents_turn, "No builds running.")}
        ${tile("is-talk", "Talking", "agents reply here; nobody builds yet", t.talking, "No open talk.")}
      </div>
      <div class="rqp-section-head"><h2>Bays</h2><span class="n">${front.length}</span></div>
      <div class="rqp-bays">${front.map(bayCard).join("") || '<p class="rqp-hint">No bays yet.</p>'}</div>
      ${back.length ? `<details class="rqp-shelf"><summary>${icon("shelf")}Back shelf · ${back.length} bay${back.length === 1 ? "" : "s"}</summary>
        <div class="rqp-bays">${back.map(bayCard).join("")}</div></details>` : ""}
      ${(d.warnings || []).length ? `<p class="rqp-hint" style="margin-top:30px">Skipped: ${d.warnings.map(esc).join(" · ")}</p>` : ""}
    </div>`;
  }

  /* ---------- bay + reading pane ---------- */
  function titem(t, on) {
    const sub = [t.replies ? `${t.replies} repl${t.replies === 1 ? "y" : "ies"}` : "", who(t.last_by), ago(t.updated)].filter(Boolean).join(" · ");
    return `<a class="rqp-titem ${on ? "is-on" : ""} ${t.sealed ? "is-sealed" : ""}" href="#/bay/${t.bay}/${t.code}" ${on ? 'aria-current="true"' : ""}>
      <div class="row1"><span class="rqp-ref">${esc(t.ref)}</span><span class="rqp-kind is-${t.kind}">${t.kind}</span>${t.priority !== "Normal" ? `<span class="rqp-pri is-${t.priority}">${t.priority}</span>` : ""}${turnPill(t)}</div>
      <div class="h">${esc(t.headline)}</div><div class="sub">${esc(sub)}</div></a>`;
  }
  function rail(b, current) {
    const open = b.tickets.filter((t) => !t.sealed);
    const sealed = b.tickets.filter((t) => t.sealed);
    const law = state.meta?.law || {};
    const mine = open.filter((t) => t.turn_now === "owner");
    const shown = state.myTurn ? mine : open;
    const lanes = LANE_ORDER.map((L) => {
      const list = shown.filter((t) => t.lane === L);
      if (!list.length) return "";
      return `<section class="rqp-lane is-${L}"><div class="rqp-lane-head"><span class="rqp-label">${esc(LANE_NAME[L])}</span><span class="n">${list.length}</span></div>
        <div class="rqp-lane-law">${esc(law[L] || "")}</div>${list.map((t) => titem(t, t.code === current)).join("")}</section>`;
    }).join("");
    return `<aside class="rqp-rail">
      <div class="rqp-railhead"><a class="back" href="#/">${icon("back")}Desk</a>
        <h1>${esc(b.name)}</h1>
        <div class="meta"><span class="rqp-bay-code">${esc(b.code)}</span><span class="rqp-status is-${b.status}">${esc(statusWord(b.status))}</span>
          <span>${b.open} open${b.sealed ? ` · ${b.sealed} sealed` : ""}</span></div>
        <button type="button" class="rqp-btn" data-file="${b.code}">${icon("file")}File a ticket</button>
        <button type="button" class="rqp-btn is-quiet rqp-myturn" data-myturn aria-pressed="${state.myTurn}" title="Only tickets waiting on you">My turn <span class="n">${mine.length}</span></button></div>
      ${lanes || `<p class="rqp-hint" style="padding:0 10px">${state.myTurn ? "Nothing waiting on you in this bay." : "No open tickets in this bay."}</p>`}
      ${sealed.length ? `<details class="rqp-lane is-sealed rqp-sealed" ${sealed.some((t) => t.code === current) ? "open" : ""}><summary class="rqp-lane-head"><span class="rqp-label">Sealed · done</span><span class="n">${sealed.length}</span></summary>
        ${sealed.map((t) => titem(t, t.code === current)).join("")}</details>` : ""}
    </aside>`;
  }
  function paragraphs(text) {
    return text.split(/\n{2,}/).map((p) => `<p>${inline(p).replace(/\n/g, "<br>")}</p>`).join("");
  }
  function reading(t) {
    if (!t) {
      return `<section class="rqp-read"><div class="rqp-read-empty"><div><p style="font-size:16px;color:var(--rqp-mute)">Pick a ticket to read it.</p>
        <p>Refs read like <span class="rqp-ref">CHI·A</span>. Replies are lettered <span class="rqp-ref">/b</span>, <span class="rqp-ref">/c</span>.</p></div></div></section>`;
    }
    const [head, ...rest] = t.body.split("\n");
    const restText = rest.join("\n").replace(/^\n+/, "");
    const thread = t.thread.map((r) => `<article class="rqp-slip ${r.by === "owner" ? "is-owner" : ""}">
        <span class="code">/${esc(r.code)}</span><div><div class="who">${esc(who(r.by))}<time>${esc(ago(r.at))}</time></div><div class="text">${inline(r.text)}</div></div></article>`).join("");
    const sealedBy = t.seal ? `${who(t.seal.by)} sealed it ${ago(t.seal.at)}` : "";
    return `<section class="rqp-read"><div class="rqp-paper">
      <div class="rqp-tbar">
        <span class="ref-big">${esc(t.ref)}</span><span class="rqp-kind is-${t.kind}">${esc(KIND_WORD[t.kind] || t.kind)}</span>
        ${t.sealed ? '<span class="rqp-lanepill is-sealed"><i></i>Sealed · done</span>' : `<span class="rqp-lanepill is-${t.lane}"><i></i>${esc(LANE_SHORT[t.lane])}</span>`}
        ${turnPill(t)}
        <span class="rqp-pri is-${t.priority}">${esc(t.priority)}</span>
        <div class="rqp-tools" role="toolbar" aria-label="Ticket">
          <button type="button" class="rqp-iconbtn" data-act="reply" title="Reply" aria-label="Reply" ${t.sealed ? "disabled" : ""}>${icon("reply")}</button>
          <button type="button" class="rqp-iconbtn" data-act="lane" title="Move to another lane" aria-label="Move lane">${icon("lane")}</button>
          <button type="button" class="rqp-iconbtn" data-act="priority" title="Priority" aria-label="Priority">${icon("flag")}</button>
          ${t.sealed ? `<button type="button" class="rqp-iconbtn" data-act="reopen" title="Reopen the seal" aria-label="Reopen">${icon("unlock")}</button>`
                     : `<button type="button" class="rqp-iconbtn" data-act="seal" title="Seal it: agreed" aria-label="Seal">${icon("stamp")}</button>`}
          <button type="button" class="rqp-iconbtn" data-act="copy" title="Copy ref" aria-label="Copy ref">${icon("copy")}</button>
          <button type="button" class="rqp-iconbtn" data-act="trash" title="Move to the bay's trash" aria-label="Trash">${icon("trash")}</button>
        </div>
      </div>
      <h2 class="headline">${inline(head || "(empty ticket)")}${t.seal ? `<span class="rqp-stamp">${esc(t.seal.note)}</span>` : ""}</h2>
      ${restText ? `<div class="rqp-body">${paragraphs(restText)}</div>` : ""}
      ${t.proof?.length ? `<ul class="rqp-proof">${t.proof.map((p) => `<li>${icon("clip")}${esc(p)}</li>`).join("")}</ul>` : ""}
      <p class="rqp-byline"><span>Filed by ${esc(who(t.added_by))}</span><span>·</span><span>${esc(ago(t.created))}</span>${t.source ? `<span>·</span><span>via ${esc(t.source)}</span>` : ""}</p>
      ${t.seal ? `<p class="rqp-sealnote">Done · ${esc(sealedBy)} <button type="button" class="rqp-btn is-quiet" data-act="reopen">${icon("unlock")}Reopen</button></p>`
        : t.lane === "closed" ? `<p class="rqp-sealnote">The agent is done. Seal it to mark it fully done. <button type="button" class="rqp-btn" data-act="seal">${icon("stamp")}Seal it · done</button></p>` : ""}
      <section class="rqp-thread">${t.thread.length ? `<span class="rqp-label">Thread · ${t.thread.length}</span>` : ""}${thread}
        ${state.replying ? `<form class="rqp-composer" id="replyForm"><textarea name="text" rows="4" placeholder="Reply as Owner" required></textarea>
          <footer><button type="button" class="rqp-btn is-quiet" data-act="cancel-reply">Cancel</button><button type="submit" class="rqp-btn is-primary">${icon("reply")}Post /${esc(nextReply(t))}</button></footer></form>` : ""}
      </section>
    </div></section>`;
  }
  function nextReply(t) {
    const n = (c) => [...c.toUpperCase()].reduce((a, ch) => a * 26 + ch.charCodeAt(0) - 64, 0);
    const max = Math.max(1, ...t.thread.map((r) => n(r.code)));
    let k = max + 1, s = "";
    while (k > 0) { const r = (k - 1) % 26; s = String.fromCharCode(97 + r) + s; k = Math.floor((k - 1) / 26); }
    return s;
  }
  async function renderBay(code, tcode) {
    const b = (await api(`/api/bays/${code}`)).bay;
    let t = null;
    if (tcode) {
      try { t = (await api(`/api/tickets/${code}/${tcode}`)).ticket; } catch (e) { toast(e.message); }
    }
    if (!t || t.ref !== state.ticket?.ref) state.replying = false;
    state.ticket = t;
    const readScroll = $(".rqp-read")?.scrollTop || 0;
    const railScroll = $(".rqp-rail")?.scrollTop || 0;
    main.innerHTML = `<div class="rqp-bayview">${rail(b, tcode)}${reading(t)}</div>`;
    if (state.keepScroll) { $(".rqp-read").scrollTop = readScroll; $(".rqp-rail").scrollTop = railScroll; }
    if (state.replying) $("#replyForm textarea")?.focus();
  }

  /* ---------- find ---------- */
  async function renderFind(q = "") {
    main.innerHTML = `<div class="rqp-wrap"><div class="rqp-hero"><div class="grow"><a class="rqp-label" href="#/" style="text-decoration:none">← Desk</a><h1>Find a ticket</h1></div></div>
      <div class="rqp-find"><input type="text" id="findQ" placeholder="words from the ticket or a reply" value="${esc(q)}" /></div><div id="findHits"></div></div>`;
    const input = $("#findQ");
    const run = async () => {
      const v = input.value.trim();
      const box = $("#findHits");
      if (!v) { box.innerHTML = ""; return; }
      const hits = (await api(`/api/find?q=${encodeURIComponent(v)}`)).hits;
      box.innerHTML = hits.length ? `<div class="rqp-lane">${hits.map((t) => titem(t, false)).join("")}</div>` : '<p class="rqp-hint">No match.</p>';
    };
    let timer = 0;
    input.oninput = () => { clearTimeout(timer); timer = setTimeout(run, 180); };
    input.focus(); run();
  }

  /* ---------- router ---------- */
  function parseRoute() {
    const h = location.hash.replace(/^#\/?/, "");
    const parts = h.split("/").filter(Boolean);
    if (parts[0] === "bay" && parts[1]) return { view: "bay", bay: parts[1].toUpperCase(), ticket: (parts[2] || "").toUpperCase() };
    if (parts[0] === "find") return { view: "find" };
    return { view: "desk" };
  }
  async function render(keepScroll = false) {
    state.route = parseRoute();
    state.keepScroll = keepScroll;
    try {
      if (state.route.view === "bay") await renderBay(state.route.bay, state.route.ticket);
      else if (state.route.view === "find") { if (!keepScroll) await renderFind(); }
      else await renderDesk();
    } catch (e) {
      main.innerHTML = `<div class="rqp-wrap"><h1>Can't show that</h1><p class="rqp-hint">${esc(e.message)}</p><p><a href="#/" class="rqp-btn">Back to the desk</a></p></div>`;
    }
  }
  addEventListener("hashchange", () => { render(); if (state.route?.view === "bay") tellView(); });
  function tellView() {
    const r = parseRoute();
    if (r.view === "bay") api("/api/view", { bay: r.bay, ticket: r.ticket, no_focus: false }).then((v) => { state.rev = v.rev; }).catch(() => {});
  }

  /* ---------- actions ---------- */
  async function act(kind, anchor) {
    const t = state.ticket;
    if (!t) return;
    const base = `/api/tickets/${t.bay}/${t.code}`;
    const send = async (verb, body, msg) => {
      try { await api(`${base}/${verb}`, { expect: t.etag, ...body }); toast(msg); await render(true); }
      catch (e) { fail(e); }
    };
    /* RQP·E: a seal is what makes a ticket done; the closed lane alone still waits on it */
    const sealIt = async (close) => {
      if (await ask(`Seal ${t.ref}?`, "This marks it done and agreed, and it leaves Your turn. Nobody can reply until you reopen it.", "Seal it")) {
        await send("seal", { note: "AGREED", close }, `Sealed ${t.ref} · done`);
      }
    };
    if (kind === "reply") { state.replying = true; await render(true); return; }
    if (kind === "cancel-reply") { state.replying = false; await render(true); return; }
    if (kind === "copy") { try { await navigator.clipboard.writeText(t.ref); toast(`Copied ${t.ref}`); } catch (_) { toast(t.ref); } return; }
    if (kind === "lane") {
      const law = state.meta?.law || {};
      menu(anchor, ["discussion", "run", "test", "closed", "paused"].map((L) => ({
        label: LANE_SHORT[L] === "Agent" ? "Agent's turn (run)" : { discussion: "Talking", test: "Your turn: check", closed: "Your turn: seal", paused: "Paused" }[L],
        sub: L, dot: true, current: t.lane === L && (L !== "closed" || t.sealed),
        lane: { discussion: "talk", run: "agent", test: "you", closed: "you", paused: "hold" }[L],
        run: L === "closed" && !t.sealed ? () => sealIt(true) : () => send("lane", { to: L }, `${t.ref} → ${LANE_SHORT[L]}`),
      })));
      return;
    }
    if (kind === "priority") {
      menu(anchor, ["Urgent", "High", "Normal", "Low"].map((p) => ({ label: p, current: t.priority === p,
        run: () => send("priority", { level: p }, `${t.ref} is ${p}`) })));
      return;
    }
    if (kind === "seal") {
      await sealIt(false);
      return;
    }
    if (kind === "reopen") { await send("reopen", {}, `Reopened ${t.ref}`); return; }
    if (kind === "trash") {
      if (await ask(`Trash ${t.ref}?`, "It moves to this bay's <b>_trash</b> folder. Nothing is deleted, and the letter stays used.", "Move to trash")) {
        try { await api(`${base}/trash`, { expect: t.etag }); toast(`${t.ref} is in the trash`); location.hash = `#/bay/${t.bay}`; }
        catch (e) { fail(e); }
      }
    }
  }
  /* RQP·S: tap a turn pill to hand the ticket to someone else. Not a lane move, not a seal. */
  function turnMenu(anchor) {
    const [bay, code] = anchor.dataset.turnSet.split("/");
    const now = anchor.dataset.turnNow;
    menu(anchor, ["owner", "dev", "qa"].map((n) => ({
      label: `${TURN_NAME[n]}'s turn`, dot: true, lane: TURN_DOT[n], current: now === n,
      run: async () => {
        try { await api(`/api/tickets/${bay}/${code}/turn`, { to: n }); toast(`${bay}·${code} is ${TURN_NAME[n]}'s turn`); await render(true); }
        catch (e) { fail(e); }
      },
    })));
  }
  main.addEventListener("keydown", (ev) => {
    const p = ev.target.closest?.("[data-turn-set]");
    if (p && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); ev.stopPropagation(); turnMenu(p); }
  });
  main.addEventListener("click", (ev) => {
    const tp = ev.target.closest("[data-turn-set]");
    if (tp) { ev.preventDefault(); ev.stopPropagation(); turnMenu(tp); return; }
    const mt = ev.target.closest("[data-myturn]");
    if (mt) { state.myTurn = !state.myTurn; sessionStorage.setItem("rqp.myturn", state.myTurn ? "1" : ""); render(true); return; }
    const b = ev.target.closest("[data-act]");
    if (b && !b.disabled) { ev.preventDefault(); act(b.dataset.act, b); return; }
    const f = ev.target.closest("[data-file]");
    if (f) { ev.preventDefault(); openSheet(f.dataset.file || state.route?.bay || ""); }
  });
  main.addEventListener("submit", async (ev) => {
    if (ev.target.id !== "replyForm") return;
    ev.preventDefault();
    const t = state.ticket;
    const text = ev.target.text.value.trim();
    if (!text) return;
    try {
      await api(`/api/tickets/${t.bay}/${t.code}/reply`, { text, expect: t.etag });
      state.replying = false; toast("Posted"); await render(true);
    } catch (e) { fail(e); }
  });

  /* ---------- file sheet ---------- */
  async function openSheet(bayCode) {
    const d = await api("/api/desk");
    const bays = d.bays.filter((b) => b.shelf === "front");
    if (!bays.length) { toast("Open a bay first"); return; }
    $("#fileBay").innerHTML = bays.map((b) => `<option value="${b.code}" ${b.code === bayCode ? "selected" : ""}>${esc(b.code)} · ${esc(b.name)}</option>`).join("");
    const seg = (el, name, opts, pick) => {
      el.innerHTML = `<legend>${el.querySelector("legend")?.textContent || ""}</legend>` + opts.map(([v, label]) =>
        `<label><input type="radio" name="${name}" value="${v}" ${v === pick ? "checked" : ""}><span>${esc(label)}</span></label>`).join("");
    };
    seg($("#fileKind"), "kind", [["BUG", "Bug"], ["CHG", "Change"], ["IDA", "Idea"]], "BUG");
    seg($("#filePri"), "priority", [["Low", "Low"], ["Normal", "Normal"], ["High", "High"], ["Urgent", "Urgent"]], "Normal");
    $("#fileForm").reset();
    $("#fileForm").bay.value = bayCode && bays.some((b) => b.code === bayCode) ? bayCode : bays[0].code;
    $("#sheet").hidden = false; $("#scrim").hidden = false;
    $("#fileForm").body.focus();
  }
  function closeSheet() { $("#sheet").hidden = true; $("#scrim").hidden = true; }
  $("#sheet").addEventListener("click", (ev) => { if (ev.target.closest("[data-close]")) closeSheet(); });
  $("#scrim").addEventListener("click", closeSheet);
  $("#fileForm").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const proof = f.proof.value.split("\n").map((s) => s.trim()).filter(Boolean);
    try {
      const r = await api(`/api/bays/${f.bay.value}/tickets`, { body: f.body.value, kind: f.kind.value, priority: f.priority.value, proof });
      closeSheet(); toast(`Filed ${r.ticket.ref}`);
      location.hash = `#/bay/${r.ticket.bay}/${r.ticket.code}`;
    } catch (e) { fail(e); }
  });

  /* ---------- header buttons, follow ---------- */
  $("#btnFind").onclick = () => { location.hash = "#/find"; };
  $("#btnFollow").onclick = (ev) => {
    state.follow = !state.follow;
    ev.currentTarget.classList.toggle("is-on", state.follow);
    ev.currentTarget.setAttribute("aria-pressed", String(state.follow));
    toast(state.follow ? "Following agents" : "Not following");
  };
  async function poll() {
    try {
      const v = await api(`/api/changes?since=${state.rev}`);
      if (v.changed) {
        state.rev = v.rev;
        const busy = state.replying || !$("#sheet").hidden || !$("#dialog").hidden;
        if (state.follow && v.by && v.by !== "owner" && v.bay && !busy) {
          const want = `#/bay/${v.bay}${v.ticket ? "/" + v.ticket : ""}`;
          if (location.hash !== want) { location.hash = want; return; }
        }
        if (!busy) await render(true);
      }
    } catch (_) { /* rom restarting; try again */ }
  }
  setInterval(poll, 2500);

  api("/api/meta").then((m) => { state.meta = m; }).catch(() => {}).finally(() => render());
})();
