/* bugBAY pocket (bb.rqp): the phone's portrait page.
 * Routes: #/ (Your turn first, then the other lanes) · #/all (everything open + search, RQP·M) · "+" in the header (new ticket sheet, RQP·N) · #/t/BAY/CODE (one ticket).
 * Uses the desk's own API and the same seal / reopen / lane / reply routes. Every write carries the
 * ticket's etag, so a write based on a stale screen is refused (409) and nothing is overwritten.
 * Writes are sent as Owner; the server honours that only for this PC or a LAN viewer named owner.
 * no_focus keeps the desk window where it is. No lookbehind regex (older iPad Safari). */
(function () {
  "use strict";
  var $ = function (s, el) { return (el || document).querySelector(s); };
  var main = $("#main");
  var md = window.RqpMd;
  var esc = md.esc;
  var state = { meta: null, rev: 0, bay: localStorage.getItem("rqp.pocket.bay") || "", ticket: null, busy: false,
    my: sessionStorage.getItem("rqp.pocket.my") === "1" };

  var LANES = ["discussion", "paused", "run", "test", "closed"];
  var LANE_NAME = { discussion: "Talking", paused: "Paused", run: "Agent's turn", test: "Your turn · check it", closed: "Your turn · seal it" };
  var LANE_SUB = { discussion: "Agents reply, nobody builds", paused: "On hold", run: "The agent builds it",
    test: "You check it", closed: "Done for the agent, waiting on your seal" };
  var KIND_WORD = { IDA: "Idea", BUG: "Bug", CHG: "Change" };
  /* RQP·S: whose turn. turn_now is the stored turn, or what the lane implies. Older servers send none. */
  var TURN_NAME = { owner: "Owner", dev: "dev", qa: "QA" };
  var TURN_SUB = { owner: "You decide or check it", dev: "dev answers or builds", qa: "QA tests it" };
  function turnPill(t, big) {
    if (!t.turn_now || t.sealed) return "";
    return '<span class="pk-turn is-' + esc(t.turn_now) + (big ? " is-big" : "") + '" role="button" tabindex="0" data-turn="' + esc(t.bay) + "/" + esc(t.code) +
      '" data-now="' + esc(t.turn_now) + '"><i></i>' + esc(TURN_NAME[t.turn_now] || t.turn_now) + "</span>";
  }
  function isYours(t) { return t.turn_now !== undefined ? t.turn_now === "owner" : (t.lane === "closed" || t.lane === "test"); }
  var icon = function (id) { return '<svg aria-hidden="true"><use href="#i-' + id + '"/></svg>'; };
  var who = function (n) { return n === "owner" ? "Owner" : (n || "someone"); };
  function ago(t) {
    if (!t) return "";
    var s = Math.max(0, Date.now() / 1000 - t);
    if (s < 60) return "just now";
    if (s < 3600) return Math.round(s / 60) + "m ago";
    if (s < 86400) return Math.round(s / 3600) + "h ago";
    if (s < 86400 * 6) return Math.round(s / 86400) + "d ago";
    return new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function api(path, body) {
    var opt = { credentials: "same-origin", cache: "no-store" };
    if (body) {
      var b = { as: "owner", source: "pocket", no_focus: true };
      for (var k in body) if (Object.prototype.hasOwnProperty.call(body, k)) b[k] = body[k];
      opt.method = "POST"; opt.headers = { "Content-Type": "application/json" }; opt.body = JSON.stringify(b);
    }
    var down = function () {
      return new Error("bugBAY isn't running, so this wasn't saved. Your text is still here.");
    };
    return fetch(path, opt).catch(function (e) {
      throw body ? down() : e;
    }).then(function (res) {
      if (body && res.status === 502) throw down();
      if (res.status === 401) { location.href = "/__lan/login?next=" + encodeURIComponent("/pocket/" + location.hash); throw new Error("Passphrase needed"); }
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok || data.ok === false) {
          var err = new Error(data.error || ("bugBAY answered " + res.status));
          err.status = res.status; throw err;
        }
        return data;
      });
    });
  }

  /* ---------- toast and sheet ---------- */
  var toastTimer = 0;
  function toast(msg, actLabel, act) {
    var t = $("#toast"), b = $("#toast-btn");
    $("#toast-msg").textContent = msg;
    b.hidden = !actLabel;
    b.textContent = actLabel || "";
    b.onclick = act ? function () { t.hidden = true; act(); } : null;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.hidden = true; }, actLabel ? 6000 : 2800);
  }
  function fail(e) {
    if (e.status === 409) { toast("That changed somewhere else. Showing the newest copy."); render(); return; }
    if (e.status === 403) { toast("Only Owner can do that. Sign in with the name owner."); return; }
    toast(e.message || "Something went wrong");
  }
  function closeSheet() { $("#sheet").hidden = true; $("#sheet-body").innerHTML = ""; }
  function openSheet(title, html) {
    $("#sheet-h").textContent = title;
    $("#sheet-body").innerHTML = html;
    $("#sheet").hidden = false;
    var first = $("#sheet-body button");
    if (first) first.focus();
  }
  $("#sheet-close").onclick = closeSheet;
  $("#sheet").addEventListener("click", function (ev) { if (ev.target === $("#sheet")) closeSheet(); });
  function confirmSheet(title, text, okLabel, okIcon) {
    return new Promise(function (done) {
      openSheet(title, "<p>" + esc(text) + "</p>" +
        '<button type="button" class="pk-go" data-ok>' + icon(okIcon || "stamp") + esc(okLabel) + "</button>" +
        '<button type="button" class="pk-btn" data-no>Cancel</button>');
      var body = $("#sheet-body");
      body.onclick = function (ev) {
        var btn = ev.target.closest("button");
        if (!btn) return;
        body.onclick = null; closeSheet(); done(btn.hasAttribute("data-ok"));
      };
      $("#sheet-close").onclick = function () { closeSheet(); $("#sheet-close").onclick = closeSheet; done(false); };
    });
  }

  /* ---------- writes ---------- */
  function act(t, verb, body, msg, undo) {
    if (state.busy) return Promise.resolve();
    state.busy = true;
    var b = { expect: t.etag };
    for (var k in (body || {})) b[k] = body[k];
    return api("/api/tickets/" + t.bay + "/" + t.code + "/" + verb, b).then(function (res) {
      state.busy = false;
      toast(msg, undo ? "Undo" : "", undo ? function () { undo(res.ticket); } : null);
      return render();
    }, function (e) { state.busy = false; fail(e); });
  }
  function sealIt(t) {
    var close = t.lane !== "closed";
    return confirmSheet("Seal " + t.ref + "?", "This marks it done and agreed. It leaves Your turn, and nobody can reply until you reopen it.",
      "Seal it · done", "stamp").then(function (ok) {
      if (!ok) return;
      return act(t, "seal", { note: "AGREED", close: close }, "Sealed " + t.ref + " · done", function (nt) {
        act(nt, "reopen", {}, "Reopened " + t.ref);
      });
    });
  }
  function reopenIt(t) { return act(t, "reopen", {}, "Reopened " + t.ref); }
  function laneSheet(t) {
    var rows = ["test", "closed", "run", "discussion", "paused"].map(function (L) {
      var cur = t.lane === L && !t.sealed;
      return '<button type="button" class="pk-lane-row is-' + L + '" data-lane="' + L + '"' + (cur ? ' aria-current="true"' : "") + ">" +
        "<i></i><span><b>" + esc(LANE_NAME[L]) + "</b><small>" + esc(L === "closed" && !t.sealed ? "Seals it too: fully done" : LANE_SUB[L]) + "</small></span></button>";
    }).join("");
    openSheet("Move " + t.ref, rows);
    $("#sheet-body").onclick = function (ev) {
      var btn = ev.target.closest("[data-lane]");
      if (!btn) return;
      var L = btn.getAttribute("data-lane");
      $("#sheet-body").onclick = null; closeSheet();
      if (L === t.lane && !t.sealed) return;
      if (L === "closed" && !t.sealed) { sealIt(t); return; }
      act(t, "lane", { to: L }, t.ref + " → " + LANE_NAME[L].replace("Your turn · ", ""));
    };
  }

  /* ---------- home ---------- */
  function card(t, opts) {
    opts = opts || {};
    var why = t.sealed ? "Sealed" : t.lane === "closed" ? "Seal it" : t.lane === "test" ? "Check it" : LANE_NAME[t.lane];
    var pri = t.priority && t.priority !== "Normal" ? '<span class="pk-pri">' + esc(t.priority) + "</span>" : "";
    var meta = [esc(t.bay_name || t.bay), esc(ago(t.updated))];
    var pill = turnPill(t);
    if (pill) meta.unshift(esc(why));  /* the pill takes the top-right spot; the lane word moves down to the meta line */
    if (t.replies) meta.push(t.replies + (t.replies === 1 ? " reply" : " replies"));
    var sealBtn = opts.sealable && t.lane === "closed"
      ? '<div class="pk-card-act"><button type="button" class="pk-go" data-seal="' + esc(t.bay) + "/" + esc(t.code) + '">' + icon("stamp") + "Seal it · done</button></div>" : "";
    return '<li class="pk-card is-' + t.lane + '"><a class="pk-card-open" href="#/t/' + encodeURIComponent(t.bay) + "/" + encodeURIComponent(t.code) + '">' +
      '<div class="pk-card-top"><span class="pk-ref">' + esc(t.ref) + '</span><span class="pk-kind is-' + esc(t.kind) + '">' + esc(KIND_WORD[t.kind] || t.kind) + "</span>" + pri +
      '<span class="pk-sp"></span>' + (pill || '<span class="pk-why is-' + t.lane + '"><i></i>' + esc(why) + "</span>") + "</div>" +
      '<h3 class="pk-card-h">' + md.inline(t.headline || "(empty ticket)") + "</h3>" +
      '<p class="pk-card-meta">' + meta.join(" · ") + "</p></a>" + sealBtn + "</li>";
  }

  function renderHome() {
    return Promise.all([api("/api/desk"), api("/api/inbox")]).then(function (r) {
      var desk = r[0], inbox = r[1];
      state.rev = desk.rev;
      var front = {};
      desk.bays.forEach(function (b) { if (b.shelf === "front") front[b.code] = b; });
      if (state.bay && !front[state.bay]) state.bay = "";
      var keep = function (t) { return front[t.bay] && (!state.bay || t.bay === state.bay); };
      var lanes = {};
      LANES.forEach(function (L) { lanes[L] = (inbox.lanes[L] || []).filter(keep); });
      /* RQP·S: Your turn is whatever is Owner's move, in any lane. Built work waiting on QA or dev sits with the agent. */
      var your = [];
      ["closed", "test", "run", "discussion", "paused"].forEach(function (L) {
        lanes[L] = lanes[L].filter(function (t) { if (isYours(t)) { your.push(t); return false; } return true; });
      });
      lanes.run = lanes.run.concat(lanes.closed, lanes.test);
      var bays = desk.bays.filter(function (b) { return b.shelf === "front" && b.open > 0; });
      var chips = '<div class="pk-chips" role="group" aria-label="Bays">' +
        '<button type="button" class="pk-chip" data-my="1" aria-pressed="' + state.my + '">My turn <span class="n">' + your.length + "</span></button>" +
        '<button type="button" class="pk-chip" data-bay="" aria-pressed="' + (!state.bay) + '">All</button>' +
        bays.map(function (b) {
          var mine = b.turns ? (b.turns.owner || 0) : (b.counts.test || 0) + (b.counts.closed || 0);
          return '<button type="button" class="pk-chip" data-bay="' + esc(b.code) + '" aria-pressed="' + (state.bay === b.code) + '">' +
            esc(b.code) + (mine ? ' <span class="n">' + mine + "</span>" : "") + "</button>";
        }).join("") + "</div>";
      var yourHtml = '<section class="pk-sec"><h2 class="pk-sec-h is-you">Your turn <span class="n">' + your.length + "</span></h2>" +
        (your.length ? '<ul class="pk-cards">' + your.map(function (t) { return card(t, { sealable: true }); }).join("") + "</ul>"
          : '<p class="pk-empty">Nothing waiting on you' + (state.bay ? " in " + esc(state.bay) : "") + ".</p>") + "</section>";
      var other = ["run", "discussion", "paused"].map(function (L) {
        var list = lanes[L];
        return '<details class="pk-lane is-' + L + '" data-lane="' + L + '"' + (sessionStorage.getItem("rqp.pocket.open." + L) ? " open" : "") + ">" +
          "<summary><i></i><span>" + esc(LANE_NAME[L]) + '</span><span class="n">' + list.length + "</span>" + icon("down") + "</summary>" +
          (list.length ? '<ul class="pk-cards">' + list.map(function (t) { return card(t); }).join("") + "</ul>" : "") + "</details>";
      }).join("");
      main.innerHTML = chips + yourHtml + (state.my ? "" : '<section class="pk-sec"><h2 class="pk-sec-h">Other lanes</h2><div class="pk-lanes">' + other + "</div></section>");
      main.querySelectorAll("details.pk-lane").forEach(function (d) {
        d.addEventListener("toggle", function () {
          var key = "rqp.pocket.open." + d.getAttribute("data-lane");
          if (d.open) sessionStorage.setItem(key, "1"); else sessionStorage.removeItem(key);
        });
      });
      main.querySelector(".pk-chips").onclick = function (ev) {
        var my = ev.target.closest("[data-my]");
        if (my) { state.my = !state.my; sessionStorage.setItem("rqp.pocket.my", state.my ? "1" : ""); render(); return; }
        var c = ev.target.closest("[data-bay]");
        if (!c) return;
        state.bay = c.getAttribute("data-bay");
        localStorage.setItem("rqp.pocket.bay", state.bay);
        render();
      };
      main.querySelectorAll("[data-seal]").forEach(function (btn) {
        btn.onclick = function () {
          var p = btn.getAttribute("data-seal").split("/");
          api("/api/tickets/" + p[0] + "/" + p[1]).then(function (d) { return sealIt(d.ticket); }, fail);
        };
      });
    });
  }

  /* ---------- new ticket from the phone (RQP·N) ---------- */
  var KINDS = ["IDA", "BUG", "CHG"];
  function newTicketSheet() {
    if (state.busy) return;
    api("/api/desk").then(function (desk) {
      var bays = desk.bays.filter(function (b) { return b.shelf === "front"; });
      if (!bays.length) { toast("No bay to file in yet."); return; }
      var routeNow = route();
      var pick = { bay: (routeNow && routeNow.bay) || state.bay || (bays.length === 1 ? bays[0].code : ""), kind: "IDA" };
      if (!bays.some(function (b) { return b.code === pick.bay; })) pick.bay = bays.length === 1 ? bays[0].code : "";
      var chip = function (attr, val, label, on) {
        return '<button type="button" class="pk-chip" data-' + attr + '="' + esc(val) + '" aria-pressed="' + on + '">' + esc(label) + "</button>";
      };
      openSheet("New ticket",
        '<form class="pk-new" id="new-t" autocomplete="off">' +
        '<div class="pk-lab" id="new-bay-l">Bay</div><div class="pk-chips is-wrap" role="group" aria-labelledby="new-bay-l" id="new-bay">' +
          bays.map(function (b) { return chip("bay", b.code, b.code + " · " + b.name, pick.bay === b.code); }).join("") + "</div>" +
        '<div class="pk-lab" id="new-kind-l">Kind</div><div class="pk-chips is-wrap" role="group" aria-labelledby="new-kind-l" id="new-kind">' +
          KINDS.map(function (k) { return chip("kind", k, KIND_WORD[k], pick.kind === k); }).join("") + "</div>" +
        '<label class="pk-lab" for="new-text">What is it?</label>' +
        '<textarea id="new-text" class="pk-text" rows="4" placeholder="First line is the headline. Add more below it if you like." enterkeyhint="enter" autocapitalize="sentences"></textarea>' +
        '<p class="pk-hint" style="margin:0">It lands in Talking, like every new ticket.</p>' +
        '<button type="submit" class="pk-go" id="new-go">' + icon("send") + "File it</button></form>");
      var body = $("#sheet-body");
      body.onclick = function (ev) {
        var c = ev.target.closest("[data-bay],[data-kind]");
        if (!c) return;
        var attr = c.hasAttribute("data-bay") ? "bay" : "kind";
        pick[attr] = c.getAttribute("data-" + attr);
        body.querySelectorAll("[data-" + attr + "]").forEach(function (o) { o.setAttribute("aria-pressed", String(o === c)); });
      };
      $("#new-t").onsubmit = function (ev) {
        ev.preventDefault();
        var text = $("#new-text").value.trim();
        if (!pick.bay) { toast("Pick a bay first."); return; }
        if (!text) { $("#new-text").focus(); return; }
        if (state.busy) return;
        state.busy = true; $("#new-go").disabled = true;
        api("/api/bays/" + encodeURIComponent(pick.bay) + "/tickets", { body: text, kind: pick.kind }).then(function (res) {
          state.busy = false;
          var t = res.ticket;
          body.onclick = null; closeSheet();
          toast("Filed " + t.ref + " in Talking", "Open", function () { location.hash = "#/t/" + t.bay + "/" + t.code; });
          if (location.hash === "" || location.hash === "#/" || location.hash === "#/all") render();
        }, function (e) { state.busy = false; var g = $("#new-go"); if (g) g.disabled = false; fail(e); });
      };
      $("#new-text").focus();
    }, fail);
  }
  $("#b-new").onclick = newTicketSheet;

  /* ---------- everything open + search (RQP·M) ---------- */
  var PRI_RANK = { Urgent: 0, High: 1, Normal: 2, Low: 3 };
  var rank = function (t) { return Object.prototype.hasOwnProperty.call(PRI_RANK, t.priority) ? PRI_RANK[t.priority] : 9; };
  function cardList(list) { return '<ul class="pk-cards">' + list.map(function (t) { return card(t); }).join("") + "</ul>"; }
  function renderAll() {
    return Promise.all([api("/api/desk"), api("/api/inbox")]).then(function (r) {
      var desk = r[0], inbox = r[1];
      state.rev = desk.rev;
      var front = {};
      desk.bays.forEach(function (b) { if (b.shelf === "front") front[b.code] = b; });
      var list = [];
      LANES.forEach(function (L) { list = list.concat((inbox.lanes[L] || []).filter(function (t) { return front[t.bay]; })); });
      /* highest priority first; within a priority the one that has waited longest comes first */
      list.sort(function (a, b) { return (rank(a) - rank(b)) || ((a.created || 0) - (b.created || 0)) || (a.ref < b.ref ? -1 : 1); });
      var saved = sessionStorage.getItem("rqp.pocket.q") || "";
      main.innerHTML =
        '<div class="pk-tbar"><a class="pk-ic" href="#/" aria-label="Back">' + icon("back") + '</a><span class="pk-ref">Everything open</span></div>' +
        '<form class="pk-find" id="find" role="search" autocomplete="off"><span class="pk-find-ic">' + icon("search") + "</span>" +
        '<input type="search" id="find-q" class="pk-find-in" placeholder="Search every ticket" aria-label="Search every ticket" enterkeyhint="search" autocapitalize="none" value="' + esc(saved) + '">' +
        '<button type="button" class="pk-ic" id="find-x" aria-label="Clear search"' + (saved ? "" : " hidden") + ">" + icon("x") + "</button></form>" +
        '<section class="pk-sec" id="all-open"><h2 class="pk-sec-h">Everything open <span class="n">' + list.length + "</span></h2>" +
        '<p class="pk-hint">Highest priority first, then longest waiting.</p>' +
        (list.length ? cardList(list) : '<p class="pk-empty">Nothing open.</p>') + "</section>" +
        '<section class="pk-sec" id="all-found" hidden></section>';
      var q = $("#find-q"), found = $("#all-found"), open = $("#all-open"), x = $("#find-x"), timer = 0, seq = 0;
      function show(text) {
        var mine = ++seq;
        text = text.trim();
        x.hidden = !text;
        if (!text) { found.hidden = true; found.innerHTML = ""; open.hidden = false; return; }
        api("/api/find?q=" + encodeURIComponent(text)).then(function (res) {
          if (mine !== seq) return;
          var hits = res.hits || [];
          open.hidden = true; found.hidden = false;
          found.innerHTML = '<h2 class="pk-sec-h">Found <span class="n">' + hits.length + "</span></h2>" +
            (hits.length ? cardList(hits) : '<p class="pk-empty">No ticket matches \u201c' + esc(text) + "\u201d.</p>");
        }, function (e) { if (mine === seq) { found.hidden = false; open.hidden = true; found.innerHTML = '<p class="pk-empty">' + esc(e.message || "Search didn't answer") + "</p>"; } });
      }
      q.addEventListener("input", function () {
        sessionStorage.setItem("rqp.pocket.q", q.value);
        clearTimeout(timer); timer = setTimeout(function () { show(q.value); }, 250);
      });
      $("#find").onsubmit = function (ev) { ev.preventDefault(); clearTimeout(timer); show(q.value); q.blur(); };
      x.onclick = function () { q.value = ""; sessionStorage.removeItem("rqp.pocket.q"); show(""); q.focus(); };
      if (saved) show(saved);
    });
  }

  /* ---------- phone reply drafts ---------- */
  var phoneDrafts = {};
  var phoneOpen = {};
  function draftKey(ref, to) { return ref + "/" + to; }
  function capturePhoneDrafts() {
    Array.prototype.forEach.call(main.querySelectorAll("textarea[data-draft-ref]"), function (ta) {
      phoneDrafts[draftKey(ta.getAttribute("data-draft-ref"), ta.getAttribute("data-draft-to"))] = ta.value;
    });
  }

  /* ---------- one ticket ---------- */
  function renderTicket(bay, code) {
    return api("/api/tickets/" + encodeURIComponent(bay) + "/" + encodeURIComponent(code)).then(function (d) {
      var t = d.ticket;
      state.ticket = t;
      var lines = String(t.body || "").split("\n");
      var head = lines.shift() || "(empty ticket)";
      var rest = lines.join("\n").replace(/^\n+/, "");
      var pill = t.sealed ? '<span class="pk-lanepill is-sealed"><i></i>Sealed · done</span>'
        : '<button type="button" class="pk-lanepill is-' + t.lane + '" data-act="lane"><i></i>' + esc(LANE_NAME[t.lane]) + "</button>";
      var pri = t.priority && t.priority !== "Normal" ? '<span class="pk-pri">' + esc(t.priority) + "</span>" : "";
      var done = "";
      if (t.sealed) {
        done = '<div class="pk-done is-sealed"><p>Done · ' + esc(who(t.seal.by)) + " sealed it " + esc(ago(t.seal.at)) + "</p>" +
          '<button type="button" class="pk-btn" data-act="reopen">' + icon("unlock") + "Reopen</button></div>";
      } else if (t.lane === "closed" || t.lane === "test") {
        done = '<div class="pk-done"><p>' + (t.lane === "closed" ? "The agent is done. Seal it to mark it fully done."
          : "It's your turn to check it. Seal it when it's right, or move it back.") + "</p>" +
          '<button type="button" class="pk-go" data-act="seal">' + icon("stamp") + "Seal it · done</button>" +
          '<button type="button" class="pk-btn" data-act="lane">' + icon("lane") + "Move lane</button></div>";
      } else {
        done = '<div class="pk-done"><button type="button" class="pk-btn" data-act="lane">' + icon("lane") + "Move lane</button></div>";
      }
      var shots = function (list) {
        if (!list || !list.length) return "";
        return '<div class="pk-shots">' + list.map(function (name) {
          var url = "/api/media/" + encodeURIComponent(t.bay) + "/" + encodeURIComponent(t.code) + "/" + encodeURIComponent(name);
          return '<a href="' + esc(url) + '" target="_blank" rel="noopener"><img src="' + esc(url) + '" alt="Screenshot on ' + esc(t.ref) + '" loading="lazy"></a>';
        }).join("") + "</div>";
      };
      var laneName = function (l) { return esc(LANE_NAME[l] || l || "?"); };
      capturePhoneDrafts();
      var activeDraft = document.activeElement && document.activeElement.getAttribute && document.activeElement.getAttribute("data-draft-ref") === t.ref
        ? document.activeElement : null;
      var restoreFocus = activeDraft ? { to: activeDraft.getAttribute("data-draft-to"), start: activeDraft.selectionStart, end: activeDraft.selectionEnd } : null;
      var postReply = function (post, by, text) {
        var saved = phoneDrafts[draftKey(t.ref, post)] || "";
        if (t.sealed) {
          return saved ? '<div class="pk-inline-reply"><p>This ticket is sealed. Your unsent reply is kept here:</p>' +
            '<textarea class="pk-text" readonly aria-label="Unsent reply" data-draft-ref="' + esc(t.ref) + '" data-draft-to="' + esc(post) + '">' + esc(saved) + '</textarea></div>' : "";
        }
        var open = phoneOpen[t.ref] === post;
        var out = '<div class="pk-post-actions"><button type="button" class="pk-post-reply" data-reply-to="' + esc(post) +
          '" aria-expanded="' + open + '">' + icon("reply") + (open ? "Close" : saved ? "Reply · draft" : "Reply") + "</button></div>";
        if (open) {
          out += '<form class="pk-reply pk-inline-reply" data-inline-to="' + esc(post) + '" autocomplete="off">' +
            '<label for="pk-inline-text">In reply to /' + esc(post) + (by ? " · " + esc(who(by)) : "") + "</label>" +
            (text ? '<div class="pk-inline-excerpt">' + esc(String(text).split("\n")[0].slice(0, 110)) + "</div>" : "") +
            '<textarea id="pk-inline-text" class="pk-text" rows="2" maxlength="4000" placeholder="Write a reply…" enterkeyhint="enter" autocapitalize="sentences" data-draft-ref="' +
            esc(t.ref) + '" data-draft-to="' + esc(post) + '">' + esc(saved) + "</textarea>" +
            '<div class="pk-inline-buttons"><button type="button" class="pk-btn" data-reply-cancel>Cancel</button>' +
            '<button type="submit" class="pk-btn pk-send">' + icon("send") + "Send</button></div></form>";
        }
        return out;
      };
      var tags = { progress: "Progress", question: "Question", shot: "Screenshot" };
      var postCount = 1 + (t.thread || []).filter(function (r) { return r.kind !== "lane"; }).length;
      var slips = (t.thread || []).map(function (r) {
        if (r.kind === "lane") {
          return '<div class="pk-lane-note" data-post="' + esc(r.code) + '">' + icon("lane") +
            '<div class="pk-lane-note-text"><b>' + esc(who(r.by)) + '</b> moved this from <b>' + laneName(r.lane_from) +
            '</b> to <b>' + laneName(r.lane_to) + '</b><span>' + esc(ago(r.at)) + ' · /' + esc(r.code) + '</span></div></div>';
        }
        var quote = "";
        if (r.to) {
          var target = (t.thread || []).filter(function (m) { return m.code === r.to; })[0];
          var targetBy = r.to === "a" ? t.added_by : target && target.by;
          var targetText = r.to === "a" ? head : target ? (target.text || (target.shots && target.shots.length ? "Screenshot" : "")) : "";
          quote = '<button type="button" class="pk-quote" data-jump="' + esc(r.to) + '"><b>In reply to /' + esc(r.to) +
            (targetBy ? " · " + esc(who(targetBy)) : "") + '</b>' +
            (targetText ? '<span>' + esc(String(targetText).split("\n")[0].slice(0, 110)) + '</span>' : "") + '</button>';
        }
        return '<article class="pk-slip' + (r.by === "owner" ? " is-owner" : "") + (r.kind === "question" ? " is-question" : "") +
          '" data-post="' + esc(r.code) + '"><div class="pk-slip-who"><b>' + esc(who(r.by)) + "</b>" +
          (Object.prototype.hasOwnProperty.call(tags, r.kind) ? '<span class="pk-post-tag">' + tags[r.kind] + "</span>" : "") +
          "<span>" + esc(ago(r.at)) + '</span><span class="pk-ref">/' + esc(r.code) + "</span></div>" + quote +
          (r.text ? '<div class="pk-md">' + md.render(r.text) + "</div>" : "") + shots(r.shots) + postReply(r.code, r.by, r.text || (r.shots && r.shots.length ? "Screenshot" : "")) + "</article>";
      }).join("");
      main.innerHTML =
        '<div class="pk-tbar"><a class="pk-ic" href="#/" aria-label="Back">' + icon("back") + '</a><span class="pk-ref">' + esc(t.ref) + "</span></div>" +
        '<div class="pk-tags">' + pill + turnPill(t, true) + '<span class="pk-kind is-' + esc(t.kind) + '">' + esc(KIND_WORD[t.kind] || t.kind) + "</span>" + pri + "</div>" +
        '<h1 class="pk-h1">' + md.inline(head) + (t.seal ? '<span class="pk-stamp">' + esc(t.seal.note) + "</span>" : "") + "</h1>" +
        '<p class="pk-by">Filed by ' + esc(who(t.added_by)) + " · " + esc(ago(t.created)) + (d.bay && d.bay.name ? " · " + esc(d.bay.name) : "") + "</p>" +
        (rest ? '<div class="pk-md" data-post="a">' + md.render(rest) + "</div>" : "") +
        shots(t.first_shots) +
        '<div class="pk-first-reply">' + postReply("a", t.added_by, head) + "</div>" +
        done +
        '<section class="pk-thread"><h2 class="pk-sec-h">Thread · ' + postCount + (postCount === 1 ? " post" : " posts") + '</h2>' + (slips ? '<div class="pk-slips">' + slips + "</div>" : "") + "</section>"  +
        (t.sealed ? "" : '<form class="pk-reply" id="reply" autocomplete="off"><label for="reply-text">Reply</label>' +
          '<textarea id="reply-text" class="pk-text" rows="3" data-draft-to="" data-draft-ref="' + esc(t.ref) + '" placeholder="Reply as Owner" enterkeyhint="enter" autocapitalize="sentences"></textarea>' +
          '<button type="submit" class="pk-btn">' + icon("send") + "Send</button></form>");
      Array.prototype.forEach.call(main.querySelectorAll("textarea[data-draft-ref]"), function (ta) {
        var key = draftKey(ta.getAttribute("data-draft-ref"), ta.getAttribute("data-draft-to"));
        if (Object.prototype.hasOwnProperty.call(phoneDrafts, key)) ta.value = phoneDrafts[key];
        ta.addEventListener("input", function () { phoneDrafts[key] = ta.value; });
      });
      var findPost = function (post) {
        if (post === "a") return main.querySelector(".pk-first-reply");
        return Array.prototype.filter.call(main.querySelectorAll(".pk-slip[data-post]"), function (el) {
          return el.getAttribute("data-post") === post;
        })[0];
      };
      var closeInline = function (post, discard) {
        capturePhoneDrafts();
        var holder = findPost(post);
        var old = holder && holder.querySelector(".pk-inline-reply");
        if (old) old.remove();
        if (discard) delete phoneDrafts[draftKey(t.ref, post)];
        delete phoneOpen[t.ref];
        if (holder) {
          var button = holder.querySelector("[data-reply-to]");
          if (button) {
            button.setAttribute("aria-expanded", "false");
            button.innerHTML = icon("reply") + (phoneDrafts[draftKey(t.ref, post)] ? "Reply · draft" : "Reply");
            button.focus({ preventScroll: true });
          }
        }
        queueKeyboardFit();
      };
      main.onclick = function (ev) {
        var replyButton = ev.target.closest("[data-reply-to]");
        if (replyButton) {
          var post = replyButton.getAttribute("data-reply-to");
          if (phoneOpen[t.ref] === post) { closeInline(post, false); return; }
          capturePhoneDrafts();
          if (phoneOpen[t.ref]) {
            var previous = main.querySelector(".pk-inline-reply");
            var previousButton = main.querySelector('[data-reply-to][aria-expanded="true"]');
            if (previous) previous.remove();
            if (previousButton) {
              var prevPost = previousButton.getAttribute("data-reply-to");
              previousButton.setAttribute("aria-expanded", "false");
              previousButton.innerHTML = icon("reply") + (phoneDrafts[draftKey(t.ref, prevPost)] ? "Reply · draft" : "Reply");
            }
          }
          phoneOpen[t.ref] = post;
          var entry = post === "a" ? null : (t.thread || []).filter(function (m) { return m.code === post; })[0];
          var holder = findPost(post);
          var generated = document.createElement("div");
          generated.innerHTML = postReply(post, post === "a" ? t.added_by : entry.by,
            post === "a" ? head : (entry.text || (entry.shots && entry.shots.length ? "Screenshot" : "")));
          replyButton.parentNode.replaceWith(generated.querySelector(".pk-post-actions"));
          holder.appendChild(generated.querySelector("form"));
          bindInline();
          var field = $("#pk-inline-text");
          if (field) { field.focus({ preventScroll: true }); fitKeyboard(); queueKeyboardFit(); }
          return;
        }
        var cancel = ev.target.closest("[data-reply-cancel]");
        if (cancel) {
          if (!state.busy) closeInline(cancel.closest("form").getAttribute("data-inline-to"), true);
          return;
        }
        var jump = ev.target.closest("[data-jump]");
        if (jump) {
          var code = jump.getAttribute("data-jump");
          var target = code === "a" ? main.querySelector(".pk-h1") :
            Array.prototype.filter.call(main.querySelectorAll("[data-post]"), function (el) { return el.getAttribute("data-post") === code; })[0];
          if (target) target.scrollIntoView({ block: "center" });
          return;
        }
        var b = ev.target.closest("[data-act]");
        if (!b) return;
        var a = b.getAttribute("data-act");
        if (a === "seal") sealIt(t);
        else if (a === "reopen") reopenIt(t);
        else if (a === "lane") laneSheet(t);
      };
      function bindInline() {
        var inlineForm = main.querySelector("form.pk-inline-reply");
        if (!inlineForm) return;
        var ta = inlineForm.querySelector("textarea");
        ta.oninput = function () { phoneDrafts[draftKey(t.ref, inlineForm.getAttribute("data-inline-to"))] = ta.value; };
        inlineForm.onsubmit = function (ev) {
          ev.preventDefault();
          var to = inlineForm.getAttribute("data-inline-to");
          var text = ta.value.trim();
          if (!text) { ta.focus(); return; }
          if (state.busy) return;
          state.busy = true;
          api("/api/tickets/" + encodeURIComponent(t.bay) + "/" + encodeURIComponent(t.code) + "/reply",
              { text: text, to: to }).then(function () {
            state.busy = false;
            capturePhoneDrafts();
            delete phoneDrafts[draftKey(t.ref, to)];
            delete phoneOpen[t.ref];
            ta.value = "";
            inlineForm.remove();
            toast("Replied to /" + to);
            return render().then(function () {
              var current = route();
              if (current && current.bay === t.bay && current.code === t.code) {
                var posts = main.querySelectorAll(".pk-slip");
                if (posts.length) posts[posts.length - 1].scrollIntoView({ block: "nearest" });
              }
            });
          }, function (e) {
            state.busy = false;
            capturePhoneDrafts();
            if (e.status === 409) { fail(e); return; }
            toast(e.message || "This wasn't saved. Your text is still here.");
          });
        };
      }
      bindInline();
      if (restoreFocus) {
        var restore = Array.prototype.filter.call(main.querySelectorAll("textarea[data-draft-ref]"), function (ta) {
          return ta.getAttribute("data-draft-to") === restoreFocus.to;
        })[0];
        if (restore) {
          restore.focus({ preventScroll: true });
          restore.setSelectionRange(restoreFocus.start, restoreFocus.end);
        }
      }
      var form = $("#reply");
      if (form) form.onsubmit = function (ev) {
        ev.preventDefault();
        var ta = $("#reply-text");
        var text = ta.value.trim();
        if (!text) { ta.focus(); return; }
        if (state.busy) return;
        state.busy = true;
        api("/api/tickets/" + t.bay + "/" + t.code + "/reply", { expect: t.etag, text: text }).then(function () {
          state.busy = false;
          ta.value = "";
          delete phoneDrafts[draftKey(t.ref, "")];
          toast("Reply sent");
          return render();
        }, function (e) { state.busy = false; capturePhoneDrafts(); fail(e); });
      };
    });
  }

  /* ---------- whose turn (RQP·S) ---------- */
  function turnSheet(bay, code, now) {
    var rows = ["owner", "dev", "qa"].map(function (n) {
      return '<button type="button" class="pk-lane-row is-turn-' + n + '" data-n="' + n + '"' + (now === n ? ' aria-current="true"' : "") +
        "><i></i><span><b>" + esc(TURN_NAME[n]) + "'s turn</b><small>" + esc(TURN_SUB[n]) + "</small></span></button>";
    }).join("");
    openSheet("Whose turn · " + bay + "\u00b7" + code, rows);
    $("#sheet-body").onclick = function (ev) {
      var b = ev.target.closest("[data-n]");
      if (!b) return;
      var n = b.getAttribute("data-n");
      $("#sheet-body").onclick = null; closeSheet();
      if (n === now) return;
      act({ bay: bay, code: code, etag: "" }, "turn", { to: n }, bay + "\u00b7" + code + " is " + TURN_NAME[n] + "'s turn");
    };
  }
  /* capture phase: the pill sits inside a card link, so catch it before the link opens the ticket */
  document.addEventListener("click", function (ev) {
    var p = ev.target.closest("[data-turn]");
    if (!p) return;
    ev.preventDefault(); ev.stopPropagation();
    if (state.busy) return;
    var s = p.getAttribute("data-turn").split("/");
    turnSheet(s[0], s[1], p.getAttribute("data-now"));
  }, true);
  document.addEventListener("keydown", function (ev) {
    var p = ev.target.closest && ev.target.closest("[data-turn]");
    if (p && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); ev.stopPropagation(); p.click(); }
  }, true);

  /* ---------- room for the phone's on-screen keyboard ---------- */
  var keyboardTimer = null;
  function fitKeyboard() {
    var active = document.activeElement;
    var field = active && active.matches && active.matches("textarea[data-draft-ref]") ? active : $("#reply-text");
    var form = field ? field.closest("form") : null;
    var editing = !!field && document.activeElement === field;
    var vv = window.visualViewport;
    document.body.classList.toggle("pk-typing", editing);
    main.style.paddingBottom = "";
    if (!editing || !form) {
      document.body.style.removeProperty("--pk-keyboard");
      return;
    }
    var top = vv ? vv.offsetTop : 0;
    var height = vv ? vv.height : window.innerHeight;
    var bottom = top + height;
    // iOS overlays the keyboard without always resizing the page.
    var covered = vv ? Math.max(0, window.innerHeight - vv.height) : 0;
    main.style.paddingBottom = "calc(" + Math.round(covered + 28) + "px + env(safe-area-inset-bottom))";
    document.body.style.setProperty("--pk-keyboard", Math.round(covered) + "px");
    var rect = form.getBoundingClientRect();
    if (rect.bottom > bottom - 12) {
      var down = Math.min(rect.bottom - (bottom - 12), Math.max(0, rect.top - top - 8));
      if (down > 0) window.scrollBy(0, down);
    } else if (rect.top < top + 8) {
      window.scrollBy(0, rect.top - top - 8);
    }
  }
  function queueKeyboardFit() {
    clearTimeout(keyboardTimer);
    keyboardTimer = setTimeout(fitKeyboard, 120);
  }
  document.addEventListener("focusin", function (ev) {
    if ((ev.target.matches && ev.target.matches("textarea[data-draft-ref]"))) { fitKeyboard(); queueKeyboardFit(); }
  });
  document.addEventListener("focusout", function (ev) {
    if ((ev.target.matches && ev.target.matches("textarea[data-draft-ref]"))) queueKeyboardFit();
  });
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", queueKeyboardFit);
  }
  window.addEventListener("resize", queueKeyboardFit);
  window.addEventListener("hashchange", queueKeyboardFit);

  /* ---------- router ---------- */
  function route() {
    var m = /^#\/t\/([A-Za-z]{2,4})\/([A-Za-z]{1,5})$/.exec(location.hash);
    return m ? { bay: m[1].toUpperCase(), code: m[2].toUpperCase() } : null;
  }
  function render() {
    var r = route();
    if (!r) { main.onclick = null; state.ticket = null; }
    var all = !r && location.hash === "#/all";
    return (r ? renderTicket(r.bay, r.code) : all ? renderAll() : renderHome()).catch(function (e) {
      if (e.status === 404 && r) { toast("That ticket isn't there any more."); location.hash = "#/"; return; }
      main.innerHTML = '<p class="pk-empty">' + esc(e.message || "bugBAY didn't answer") + "</p>";
    });
  }
  window.addEventListener("hashchange", function () { closeSheet(); render().then(function () { scrollTo(0, 0); }); });
  $("#b-refresh").onclick = function () { render().then(function () { toast("Up to date"); }); };

  /* quiet refresh: only when the page is visible, nothing is open, and no reply is being typed */
  setInterval(function () {
    if (document.hidden || state.busy || !$("#sheet").hidden) return;
    var drafting = function () {
      if (phoneDrafts && main.querySelector(".pk-inline-reply")) {
        var current = route();
        if (current) return true;
      }
      return Array.prototype.some.call(main.querySelectorAll("#reply-text, #find-q, textarea[data-draft-ref]"), function (el) {
        return !!el.value || document.activeElement === el;
      });
    };
    if (drafting()) return;
    api("/api/changes?since=" + state.rev).then(function (c) {
      if (c.changed && !drafting()) render();
      else if (c.changed) return;
      state.rev = c.rev;
    }, function () { /* offline for a moment */ });
  }, 8000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden && $("#sheet").hidden) render(); });

  api("/api/meta").then(function (m) {
    state.meta = m;
    if (m.version) $("#pk-version").textContent = "bugBAY v" + m.version;
    if (!m.is_owner) {
      var w = $("#who");
      w.innerHTML = "You're signed in as <b>" + esc(m.viewer) + "</b>, so sealing and lane moves are off. " +
        '<a href="/__lan/logout?next=/pocket/">Sign in as owner</a>';
      w.hidden = false;
    }
  }, function () { /* render shows the error */ });
  render();
})();
