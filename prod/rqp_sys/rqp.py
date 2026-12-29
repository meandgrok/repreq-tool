#!/usr/bin/env python3
"""bugBAY verbs: talk to the running rom (http://127.0.0.1:43193), or a scratch store.

Read:
    python rqp.py inbox [--lane run|test|discussion|paused|closed] [--bay CHI]
    python rqp.py desk
    python rqp.py bays
    python rqp.py bay show CHI
    python rqp.py ticket show CHI·A
    python rqp.py find "sprite flicker" [--bay CHI]
    python rqp.py view show

Write (one confirmation line each; the open page follows unless --no-focus):
    python rqp.py file --bay CHI --kind BUG --body "..." [--priority High] [--proof PATH ...]
    python rqp.py file --bay CHI --kind BUG --body-file ticket.txt          (or --body-file - for stdin)
    python rqp.py reply CHI·A --text "..."            (or --text-file reply.txt, or --text-file -)
    python rqp.py edit CHI·A [--body "..." | --body-file PATH] [--kind CHG]   (your own ticket, or --owner-asked)
    python rqp.py lane CHI·A --to test                            (agents: run -> test only)
    python rqp.py lane CHI·A --to run --owner-asked
    python rqp.py priority CHI·A --level High --owner-asked
    python rqp.py seal CHI·A [--note AGREED] --owner-asked
    python rqp.py seal CHI·A --qa-confirmed                    (QA confirmed it: sealed by QA)
    python rqp.py reopen CHI·A --owner-asked
    python rqp.py trash CHI·A --owner-asked
    python rqp.py bay add --code CHI --name "Sample Game" [--sku --bay-port --producer --hands] --owner-asked
    python rqp.py bay status CHI --to on_hold --owner-asked
    python rqp.py view goto CHI[·A]

Every write takes --by NAME (who you are) and --source WHERE (chat, cli, auditor ...).
--owner-asked means Owner herself asked for this exact change. Never pass it otherwise.
New tickets always land in discussion. Refs read loosely: CHI·A, CHI-A, "chi a".

Long text: --body-file / --text-file read a plain UTF-8 text file as written (first line is the
headline), so PowerShell quoting never touches it. '-' reads stdin. See DRIVE.md for the full Drive it with Grok manual.

--store PATH or REPREQ_STORE works on that folder in-process (does not talk to the rom).
Host/port: --host, --port, REPREQ_HOST, REPREQ_PORT.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rqpstore import rom_version, KINDS, LANES, PRIORITIES, STATUSES, TURNS, Actor, StoreError, parse_ref  # noqa: E402


# ---------- transport ----------

def base_url(a: argparse.Namespace) -> str:
    host = a.host or os.environ.get("REPREQ_HOST", "127.0.0.1")
    if host in ("0.0.0.0", ""):
        host = "127.0.0.1"
    port = int(a.port or os.environ.get("REPREQ_PORT", "43193"))
    return f"http://{host}:{port}"


def direct_store(a: argparse.Namespace):
    path = a.store or os.environ.get("REPREQ_STORE")
    if not path:
        return None
    from rqpstore import Store
    st = Store(Path(path))
    st.ensure()
    return st


def call(a: argparse.Namespace, method: str, path: str, q: dict[str, str] | None = None,
         body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    body = dict(body or {})
    if method == "POST":
        body.setdefault("by", a.by or os.environ.get("REPREQ_BY", "") or "agent")
        body.setdefault("source", a.source or "cli")
        if a.owner_asked:
            body["owner_asked"] = True
        if a.qa_confirmed:
            body["qa_confirmed"] = True
        if a.no_focus:
            body["no_focus"] = True
    st = direct_store(a)
    if st is not None:
        import server
        actor = Actor(name=body.get("by", "") if method == "POST" else "",
                      owner_asked=bool(body.get("owner_asked")), source=body.get("source", ""),
                      focus=not body.get("no_focus"), qa_confirmed=bool(body.get("qa_confirmed")))
        if actor.name.lower() == "owner" and method == "POST" and re.fullmatch(r"/api/bays/[A-Z]{2,4}/tickets", path):
            actor.owner = True
        elif actor.name.lower() in ("owner", "host"):
            actor.name = "agent"
        return server.route(st, method, path, q or {}, body, actor)
    import urllib.error
    import urllib.request
    url = base_url(a) + path + (("?" + urlencode(q)) if q else "")
    data = json.dumps(body).encode("utf-8") if method == "POST" else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=8) as res:
            return res.status, json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace"))
        except ValueError:
            return e.code, {"ok": False, "error": f"bugBAY answered {e.code}"}
    except urllib.error.URLError as e:
        raise SystemExit(f"bugBAY is not answering at {base_url(a)} ({e.reason}). "
                         "Use --store PATH for a scratch store.") from None


def must(code_obj: tuple[int, dict[str, Any]]) -> dict[str, Any]:
    code, obj = code_obj
    if code >= 400 or not obj.get("ok", False):
        print(f"refused: {obj.get('error') or code}", file=sys.stderr)
        raise SystemExit(1 if code != 403 else 3)
    return obj


def ref(text: str) -> tuple[str, str]:
    try:
        return parse_ref(text)
    except StoreError as e:
        raise SystemExit(str(e)) from None


def text_arg(inline: str | None, path: str | None, what: str) -> str | None:
    """RQP·B: the text of --body/--text, or of --body-file/--text-file PATH ('-' is stdin).
    Plain UTF-8, kept as written; a Notepad BOM at the start is dropped, nothing else is changed here."""
    if path is None:
        return inline
    try:
        raw = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
    except OSError as e:
        raise SystemExit(f"can't read {what} file {path}: {e.strerror or e}") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SystemExit(f"{what} file {path} is not UTF-8 text; save it as UTF-8 and try again") from None
    text = text[1:] if text.startswith("\ufeff") else text
    if not text.strip():
        raise SystemExit(f"{what} file {path} is empty")
    return text


# ---------- printing ----------

def when(epoch: Any) -> str:
    """Local time like 'Nov 3 12:05a' — no Unix-only strftime flags, so Windows is fine."""
    try:
        n = int(epoch or 0)
    except (TypeError, ValueError):
        return ""
    if not n:
        return ""
    t = dt.datetime.fromtimestamp(n)
    hour = t.hour % 12 or 12
    ap = "a" if t.hour < 12 else "p"
    return f"{t.strftime('%b')} {t.day} {hour}:{t.strftime('%M')}{ap}"


def row_line(t: dict[str, Any]) -> str:
    seal = f"  [{t['seal']['note']}]" if t.get("seal") else ""
    turn = f"  turn:{t['turn_now']}" if t.get("turn_now") else ""
    return f"  {t['ref']:<9} {t['kind']:<3} {t['lane']:<10} {t['priority']:<6} {t['headline'][:70]}{seal}{turn}"


def emit(a: argparse.Namespace, obj: Any, text: str) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2) if a.json else text)


def focus_after(a: argparse.Namespace, bay: str, code: str = "") -> None:
    if a.no_focus:
        return
    call(a, "POST", "/api/view", body={"bay": bay, "ticket": code})


# ---------- verbs ----------

def v_inbox(a):
    q = {k: v for k, v in (("lane", a.lane or ""), ("bay", (a.bay or "").upper()), ("turn", a.turn or "")) if v}
    obj = must(call(a, "GET", "/api/inbox", q))
    lines = []
    for lane in LANES:
        items = obj["lanes"].get(lane) or []
        if not items:
            continue
        lines.append(f"{lane.upper()} ({len(items)}): {obj['law'][lane]}")
        lines.extend(row_line(t) for t in items)
    emit(a, obj, "\n".join(lines) or "Nothing open.")


def v_desk(a):
    obj = must(call(a, "GET", "/api/desk"))
    t = obj["tiles"]
    lines = [f"Your turn {len(t['your_turn'])} · Agent's turn {len(t['agents_turn'])} · "
             f"Talking {len(t['talking'])} · Paused {t['paused']}"]
    for b in obj["bays"]:
        lines.append(f"  {b['code']:<5} {b['name']:<28} {b['status']:<8} open {b['open']} · sealed {b['sealed']}")
    for w in obj.get("warnings") or []:
        lines.append(f"  ! {w}")
    emit(a, obj, "\n".join(lines))


def v_bays(a):
    obj = must(call(a, "GET", "/api/desk"))
    emit(a, obj["bays"], "\n".join(f"{b['code']:<5} {b['name']} ({b['status']}, {b['total']} tickets)"
                                   for b in obj["bays"]) or "No bays yet.")


def v_bay(a):
    code = (a.code or "").upper()
    if a.bay_verb == "show":
        obj = must(call(a, "GET", f"/api/bays/{quote(code)}"))
        b = obj["bay"]
        lines = [f"{b['code']} · {b['name']} · {b['status']}",
                 f"  producer {b['producer'] or '-'} · hands {b['hands'] or '-'} · next code after {b['last_code'] or '-'}"]
        lines += [row_line(t) for t in b["tickets"]] or ["  (no tickets)"]
        emit(a, obj, "\n".join(lines))
    elif a.bay_verb == "add":
        obj = must(call(a, "POST", "/api/bays", body={
            "code": a.code_opt or code, "name": a.name, "product_sku": a.sku or "", "port": a.port_opt or "",
            "producer": a.producer or "", "hands": a.hands or ""}))
        b = obj["bay"]
        emit(a, obj, f"Opened bay {b['code']} · {b['name']}.")
    elif a.bay_verb == "status":
        obj = must(call(a, "POST", f"/api/bays/{quote(code)}", body={"status": a.to}))
        emit(a, obj, f"Bay {code} is now {obj['bay']['status']}.")


def v_ticket(a):
    bay, code = ref(a.ref)
    reader = a.by or os.environ.get("REPREQ_BY", "")
    q = {"remember": reader} if reader else None
    obj = must(call(a, "GET", f"/api/tickets/{bay}/{code}", q))
    t = obj["ticket"]
    lines = [f"{t['ref']} · {t['kind']} · {t['lane']} · {t['priority']}"
             + (f" · SEALED {t['seal']['note']} by {t['seal']['by']}" if t.get("seal") else ""),
             f"  filed by {t['added_by'] or '?'} {when(t['created'])}", "", t["body"], ""]
    for shot in t.get("first_shots") or []:
        lines.append(f"  screenshot on /a: /api/media/{t['bay']}/{t['code']}/{shot}")
    for r in t["thread"]:
        tag = "" if (r.get("kind") or "reply") == "reply" else f" [{r['kind']}]"
        ans = f" (reply to /{r['to']})" if r.get("to") else ""
        lines.append(f"  /{r['code']} {r['by']} · {when(r['at'])}{tag}{ans}")
        lines.extend("     " + ln for ln in r["text"].split("\n"))
        for shot in r.get("shots") or []:
            lines.append(f"     screenshot: /api/media/{t['bay']}/{t['code']}/{shot}")
    for p in t.get("proof") or []:
        lines.append(f"  proof: {p}")
    if a.focus:
        focus_after(a, bay, code)
    emit(a, obj, "\n".join(lines))


def v_find(a):
    q = {"q": a.query}
    if a.bay:
        q["bay"] = a.bay.upper()
    obj = must(call(a, "GET", "/api/find", q))
    emit(a, obj, "\n".join(row_line(t) for t in obj["hits"]) or "No match.")


def v_view(a):
    if a.view_verb == "show":
        obj = must(call(a, "GET", "/api/view"))
        emit(a, obj, f"rev {obj['rev']} · {obj['bay'] or '-'}{('·' + obj['ticket']) if obj['ticket'] else ''}"
                     f" · by {obj['by'] or '-'}")
    else:
        target = a.target.upper()
        try:
            bay, code = parse_ref(target)
        except StoreError:
            bay, code = target, ""
        obj = must(call(a, "POST", "/api/view", body={"bay": bay, "ticket": code}))
        emit(a, obj, f"Showing {bay}{('·' + code) if code else ''}.")


def v_file(a):
    obj = must(call(a, "POST", f"/api/bays/{a.bay.upper()}/tickets", body={
        "body": text_arg(a.body, a.body_file, "body"), "kind": a.kind, "priority": a.priority, "proof": a.proof or []}))
    t = obj["ticket"]
    emit(a, obj, f"Filed {t['ref']} ({t['kind']}, {t['priority']}) in discussion.")


def _act(a, act: str, body: dict[str, Any], done: str):
    bay, code = ref(a.ref)
    obj = must(call(a, "POST", f"/api/tickets/{bay}/{code}/{act}", body=body))
    emit(a, obj, done.format(ref=f"{bay}·{code}", t=obj.get("ticket") or {}))


def v_reply(a):
    bay, code = ref(a.ref)
    body = {"text": text_arg(a.text, a.text_file, "text")}
    if a.turn:
        body["turn"] = a.turn
    if getattr(a, "to", ""):
        body["to"] = a.to
    obj = must(call(a, "POST", f"/api/tickets/{bay}/{code}/reply", body=body))
    last = (obj["ticket"].get("thread") or [{}])[-1].get("code", "?")
    now_turn = obj["ticket"].get("turn_now")
    emit(a, obj, f"Replied on {bay}·{code} as /{last}." + (f" Turn: {now_turn}." if now_turn else ""))


def _posted(obj, bay, code, word):
    last = (obj["ticket"].get("thread") or [{}])[-1]
    now_turn = obj["ticket"].get("turn_now")
    return f"{word} on {bay}·{code} as /{last.get('code', '?')}." + (f" Turn: {now_turn}." if now_turn else "")


def v_post(a):
    bay, code = ref(a.ref)
    body = {"text": text_arg(a.text, a.text_file, "text"), "kind": "progress" if a.progress else "reply"}
    if a.to:
        body["to"] = a.to
    if a.turn:
        body["turn"] = a.turn
    obj = must(call(a, "POST", f"/api/tickets/{bay}/{code}/reply", body=body))
    emit(a, obj, _posted(obj, bay, code, "Posted progress" if a.progress else "Posted"))


def v_ask(a):
    bay, code = ref(a.ref)
    body = {"text": text_arg(a.text, a.text_file, "text"), "kind": "question"}
    if a.to:
        body["to"] = a.to
    obj = must(call(a, "POST", f"/api/tickets/{bay}/{code}/reply", body=body))
    emit(a, obj, _posted(obj, bay, code, "Asked"))


def v_attach(a):
    import base64
    bay, code = ref(a.ref)
    src = Path(a.file).expanduser()
    if not src.is_file():
        raise SystemExit(f"no file at {src}")
    if src.stat().st_size > 8 * 1024 * 1024:
        raise SystemExit("a screenshot can be up to 8 MB")
    body = {"data": base64.b64encode(src.read_bytes()).decode("ascii")}
    text = text_arg(a.text, a.text_file, "text") if (a.text or a.text_file) else ""
    if text:
        body["text"] = text
    if a.to:
        body["to"] = a.to
    if a.on:
        body["on"] = a.on
    obj = must(call(a, "POST", f"/api/tickets/{bay}/{code}/attach", body=body))
    if a.on:
        emit(a, obj, f"Attached {src.name} to the first post of {bay}·{code}.")
    else:
        emit(a, obj, _posted(obj, bay, code, f"Attached {src.name}"))


def v_feed(a):
    q = {"limit": str(a.limit)}
    if a.bay:
        q["bay"] = a.bay.upper()
    obj = must(call(a, "GET", "/api/feed", q))
    lines = []
    for p in obj["posts"]:
        tag = "" if p["kind"] in ("reply", "request") else f" [{p['kind']}]"
        first = (p["text"].split("\n", 1)[0] if p["text"] else "")[:90]
        lines.append(f"{p['ref']}/{p['post']}  {p['by']} · {when(p['at'])}{tag}  {first}")
    emit(a, obj, "\n".join(lines) or "No posts yet.")


def _who(a):
    return a.for_ or a.by or os.environ.get("REPREQ_BY", "") or "agent"


def v_unread(a):
    q = {"for": _who(a), "remember": "1"}
    if a.bay:
        q["bay"] = a.bay.upper()
    obj = must(call(a, "GET", "/api/unread", q))
    lines = []
    for item in obj["tickets"]:
        lines.append(f"{item['ref']}  {item['lane']}  {item['headline']}")
        for p in item["posts"]:
            tag = "" if p["kind"] in ("reply", "request") else f" [{p['kind']}]"
            lines.append(f"  /{p['post']} {p['by']} · {when(p['at'])}{tag}")
            lines.extend("     " + ln for ln in p["text"].split("\n"))
        if item.get("ack_posts"):
            lines.append(f"  after reading: ack {item['ref']} --posts {item['ack_posts']} --for {obj['for']}")
    head = f"{obj['count']} unread for {obj['for']}." if obj["count"] else f"Nothing unread for {obj['for']}."
    emit(a, obj, head + ("\n" + "\n".join(lines) if lines else ""))


def v_ack(a):
    bay, code = ref(a.ref)
    body: dict[str, Any] = {"for": _who(a), "no_focus": True}
    if a.posts is not None:
        body["posts"] = a.posts
    else:
        body["shown"] = True
    obj = must(call(a, "POST", f"/api/tickets/{bay}/{code}/ack", body=body))
    if "posts" not in obj:
        print("warning: this bugBAY server uses old time-based read marks; update and restart the server, then re-read the ticket",
              file=sys.stderr)
        raise SystemExit(1)
    codes = obj.get("posts") or []
    text = f"Acknowledged {bay}·{code} for {obj['for']}."
    if codes:
        text += " Posts: " + ", ".join("/" + c for c in codes) + "."
    if obj.get("remaining"):
        text += " Still unread: " + ", ".join("/" + c for c in obj["remaining"]) + "."
    emit(a, obj, text)


def v_edit(a):
    body: dict[str, Any] = {}
    text = text_arg(a.body, a.body_file, "body")
    if text is not None:
        body["body"] = text
    if a.kind:
        body["kind"] = a.kind
    _act(a, "edit", body, "Edited {ref}.")


def v_turn(a):
    _act(a, "turn", {"to": a.name}, "{ref} is " + a.name + "'s turn.")


def v_lane(a):
    bay, code = ref(a.ref)
    obj = must(call(a, "POST", f"/api/tickets/{bay}/{code}/lane", body={"to": a.to}))
    t = obj["ticket"]
    turn = t.get("turn_now") or ""
    turn = {"owner": "Owner", "dev": "dev", "qa": "QA"}.get(turn, turn) or "none"
    emit(a, obj, f"{t['ref']} is in {t['lane']} · turn: {turn} · {t['headline']}")


def v_priority(a):
    _act(a, "priority", {"level": a.level}, "{ref} is {t[priority]}.")


def v_seal(a):
    _act(a, "seal", {"note": a.note}, "Sealed {ref} ({t[seal][note]}).")


def v_reopen(a):
    _act(a, "reopen", {}, "Reopened {ref}.")


def v_trash(a):
    _act(a, "trash", {}, "Moved {ref} to the bay's trash. Its code stays used.")


# ---------- parser ----------

def _common(sub: bool) -> argparse.ArgumentParser:
    """Shared flags, accepted before or after the verb. Subparser copies use SUPPRESS so a flag
    given before the verb is not reset by the subparser's default."""
    c = argparse.ArgumentParser(add_help=False)
    d = {"default": argparse.SUPPRESS} if sub else {}
    for flag in ("--store", "--host", "--port", "--by", "--source"):
        c.add_argument(flag, **d)
    for flag in ("--owner-asked", "--qa-confirmed", "--json", "--no-focus", "--focus"):
        c.add_argument(flag, action="store_true", **d)
    return c


def build() -> argparse.ArgumentParser:
    common = _common(True)
    p = argparse.ArgumentParser(prog="rqp.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter, parents=[_common(False)])
    p.add_argument("--version", action="version", version="bugBAY " + rom_version())
    sub = p.add_subparsers(dest="verb", required=True)

    s = sub.add_parser("inbox", parents=[common]); s.add_argument("--lane", choices=LANES); s.add_argument("--bay")
    s.add_argument("--turn", choices=TURNS); s.set_defaults(fn=v_inbox)
    s = sub.add_parser("desk", parents=[common]); s.set_defaults(fn=v_desk)
    s = sub.add_parser("bays", parents=[common]); s.set_defaults(fn=v_bays)
    s = sub.add_parser("bay", parents=[common]); s.add_argument("bay_verb", choices=("show", "add", "status"))
    s.add_argument("code", nargs="?", default="")
    s.add_argument("--code", dest="code_opt"); s.add_argument("--name"); s.add_argument("--sku")
    s.add_argument("--bay-port", dest="port_opt"); s.add_argument("--producer"); s.add_argument("--hands")
    s.add_argument("--to", choices=STATUSES); s.set_defaults(fn=v_bay)
    s = sub.add_parser("ticket", parents=[common]); s.add_argument("ticket_verb", choices=("show",)); s.add_argument("ref"); s.set_defaults(fn=v_ticket)
    s = sub.add_parser("find", parents=[common]); s.add_argument("query"); s.add_argument("--bay"); s.set_defaults(fn=v_find)
    s = sub.add_parser("view", parents=[common]); s.add_argument("view_verb", choices=("show", "goto")); s.add_argument("target", nargs="?", default=""); s.set_defaults(fn=v_view)
    s = sub.add_parser("file", parents=[common]); s.add_argument("--bay", required=True); s.add_argument("--kind", choices=KINDS, default="IDA")
    g = s.add_mutually_exclusive_group(required=True); g.add_argument("--body"); g.add_argument("--body-file", metavar="PATH")
    s.add_argument("--priority", choices=PRIORITIES, default="Normal")
    s.add_argument("--proof", action="append"); s.set_defaults(fn=v_file)
    s = sub.add_parser("reply", parents=[common]); s.add_argument("ref")
    g = s.add_mutually_exclusive_group(required=True); g.add_argument("--text"); g.add_argument("--text-file", metavar="PATH")
    s.add_argument("--turn", choices=TURNS); s.add_argument("--to", help="post code this answers"); s.set_defaults(fn=v_reply)
    s = sub.add_parser("turn", parents=[common]); s.add_argument("ref"); s.add_argument("name", choices=TURNS); s.set_defaults(fn=v_turn)
    s = sub.add_parser("post", parents=[common]); s.add_argument("ref")
    g = s.add_mutually_exclusive_group(required=True); g.add_argument("--text"); g.add_argument("--text-file", metavar="PATH")
    s.add_argument("--to", help="post code this answers, like b or /b (a is the request)")
    s.add_argument("--progress", action="store_true", help="mark it as a progress note")
    s.add_argument("--turn", choices=TURNS); s.set_defaults(fn=v_post)
    s = sub.add_parser("ask", parents=[common]); s.add_argument("ref")
    g = s.add_mutually_exclusive_group(required=True); g.add_argument("--text"); g.add_argument("--text-file", metavar="PATH")
    s.add_argument("--to"); s.set_defaults(fn=v_ask)
    s = sub.add_parser("attach", parents=[common]); s.add_argument("ref"); s.add_argument("--file", required=True, metavar="IMAGE")
    s.add_argument("--text"); s.add_argument("--text-file", metavar="PATH"); s.add_argument("--to")
    s.add_argument("--on", choices=("a",), help="put the screenshot on the first post instead of a new post")
    s.set_defaults(fn=v_attach)
    s = sub.add_parser("feed", parents=[common]); s.add_argument("--limit", type=int, default=60); s.add_argument("--bay")
    s.set_defaults(fn=v_feed)
    s = sub.add_parser("unread", parents=[common]); s.add_argument("--for", dest="for_", metavar="NAME"); s.add_argument("--bay")
    s.set_defaults(fn=v_unread)
    s = sub.add_parser("ack", parents=[common]); s.add_argument("ref"); s.add_argument("--for", dest="for_", metavar="NAME")
    s.add_argument("--posts", nargs="+", metavar="POST", help="exact post codes read, like a,b,c; without it, only posts previously shown to this reader")
    s.set_defaults(fn=v_ack)
    s = sub.add_parser("edit", parents=[common]); s.add_argument("ref")
    g = s.add_mutually_exclusive_group(); g.add_argument("--body"); g.add_argument("--body-file", metavar="PATH")
    s.add_argument("--kind", choices=KINDS); s.set_defaults(fn=v_edit)
    s = sub.add_parser("lane", parents=[common]); s.add_argument("ref"); s.add_argument("--to", required=True, choices=LANES); s.set_defaults(fn=v_lane)
    s = sub.add_parser("priority", parents=[common]); s.add_argument("ref"); s.add_argument("--level", required=True, choices=PRIORITIES); s.set_defaults(fn=v_priority)
    s = sub.add_parser("seal", parents=[common]); s.add_argument("ref"); s.add_argument("--note", default="AGREED"); s.set_defaults(fn=v_seal)
    s = sub.add_parser("reopen", parents=[common]); s.add_argument("ref"); s.set_defaults(fn=v_reopen)
    s = sub.add_parser("trash", parents=[common]); s.add_argument("ref"); s.set_defaults(fn=v_trash)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build().parse_args(argv)
    if a.verb == "bay" and a.bay_verb == "add" and not a.name:
        raise SystemExit("bay add needs --name")
    if a.verb == "view" and a.view_verb == "goto" and not a.target:
        raise SystemExit("view goto needs a bay or ref")
    a.fn(a)
    return 0


if __name__ == "__main__":
    # one output encoding on every machine, so agents reading a pipe get UTF-8 (CHI·A)
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
