#!/usr/bin/env python3
"""bugBAY (bb.rqp): the Big Box bug bay.

One bay per product. Tickets (IDA / BUG / CHG) move through lanes:
  discussion -> talk (agents reply, nobody builds)
  paused     -> on hold
  run        -> agent's turn (build, then move to test)
  test       -> Owner's turn (she checks)
  closed     -> done for the agent, waiting on her seal
A seal (AGREED) is Owner's, and separate from the lane.

Flat files in .mypi/data/bb.rqp (REPREQ_STORE overrides); see rqpstore.py.
Binds 127.0.0.1. LAN only when REPREQ_HOST is set AND prod/lan.local holds a passphrase.
RQP_POCKET 20261130: /pocket is the phone page (pocket/). A LAN viewer only gets /pocket, the API
and the gate; the desk page stays on this PC. iOS may fetch the home-screen icons without the cookie.
"""

from __future__ import annotations

import ipaddress
import json
import mimetypes
import os
import re
import socket
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse, urlsplit

HERE = Path(__file__).resolve().parent          # rqp_sys
PROD = HERE.parent                              # prod
ROM_ROOT = PROD.parent                          # repo root
sys.path.insert(0, str(HERE))

import lan_gate  # noqa: E402
from rqpstore import (rom_version, SKU, Actor, Store, StoreError, data_root, one_line, LANE_LAW,  # noqa: E402
                      KINDS, LANES, PRIORITIES, STATUSES, TURNS)

HOST = os.environ.get("REPREQ_HOST", "127.0.0.1").strip() or "127.0.0.1"
PORT = int(os.environ.get("REPREQ_PORT", "43193"))
LAN_FILE = Path(os.environ.get("REPREQ_LAN_FILE", "").strip() or (PROD / "lan.local"))  # tests point this at scratch
COOKIE = "rqp_lan"
TITLE = "bugBAY"
STATIC = {".html", ".css", ".js", ".svg", ".png", ".ico", ".woff2", ".woff", ".ttf", ".json"}
POCKET_DIR = HERE / "pocket"
POCKET_FILES = {  # RQP_POCKET 20261130: the only files /pocket serves
    "index.html": "text/html; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "md.js": "text/javascript; charset=utf-8",
    "manifest.webmanifest": "application/manifest+json; charset=utf-8",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "apple-touch-icon.png": "image/png",
    "favicon.svg": "image/svg+xml",
}
PUBLIC_ICONS = frozenset(("icon-192.png", "icon-512.png", "apple-touch-icon.png", "favicon.svg"))

SHOT_RE = re.compile(r"^/api/media/([A-Z]{2,4})/([A-Z]{1,5})/([a-f0-9]{16}\.(?:png|jpg|gif|webp))$")
BAY_RE = re.compile(r"^/api/bays/([A-Z]{2,4})$")
BAY_TICKETS_RE = re.compile(r"^/api/bays/([A-Z]{2,4})/tickets$")
TICKET_RE = re.compile(r"^/api/tickets/([A-Z]{2,4})/([A-Z]{1,5})$")
TICKET_ACT_RE = re.compile(r"^/api/tickets/([A-Z]{2,4})/([A-Z]{1,5})/(reply|edit|lane|priority|seal|reopen|trash|turn|attach|ack)$")

STORE: Store | None = None
SECRET = ""


def read_passphrase(path: Path) -> str:
    """First real line of lan.local (a bare line, 'passphrase: ...', or the Surface's
    'SURFACE_LAN_PASS=...' line, read the same way DATBOX reads it). Never logged."""
    if not path.is_file():
        return ""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    for line in lines:
        if line.strip().startswith("SURFACE_LAN_PASS="):
            return line.split("=", 1)[1].strip()
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.lower().startswith("passphrase:"):
            s = s.split(":", 1)[1].strip().strip("'\"")
        return s
    return ""


def is_loopback_host(host: str) -> bool:
    return host in ("127.0.0.1", "localhost", "::1")


def bind_refusal(host: str, secret: str) -> str:
    """Why this server must not bind `host`, or "" when it may. Anything but loopback needs the passphrase."""
    if is_loopback_host(host) or secret:
        return ""
    return f"bugBAY: refusing to bind {host} without a LAN passphrase in {LAN_FILE.name}"


def pocket_name(path: str) -> str:
    """The pocket file a /pocket path asks for, or "" when it is not one of POCKET_FILES."""
    p = str(path or "").split("?", 1)[0]
    if p in ("/pocket", "/pocket/"):
        return "index.html"
    if not p.startswith("/pocket/"):
        return ""
    name = p[len("/pocket/"):]
    return name if name in POCKET_FILES else ""


def is_public_icon(path: str) -> bool:
    """True only for the static icon files: never the page, CSS, JS, manifest or any API."""
    return pocket_name(path) in PUBLIC_ICONS


def lan_may_open(path: str) -> bool:
    """What a LAN viewer (past the gate) may open: the pocket page and the API. The desk page stays on this PC."""
    p = str(path or "").split("?", 1)[0]
    return p == "/pocket" or p.startswith("/pocket/") or p.startswith("/api/")


def _ip(value: str):
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0].strip("[]"))
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return ip.ipv4_mapped
    return ip


def _authority(value: str) -> tuple[str, int] | None:
    """Parse a plain host[:port]; refuse user info, paths and other malformed values."""
    if not value or any(c.isspace() or c in "/\\?#@," for c in value):
        return None
    try:
        u = urlsplit("//" + value)
        name = (u.hostname or "").lower()
        port = u.port if u.port is not None else 80
    except ValueError:
        return None
    return (name, port) if name else None


class Handler(SimpleHTTPRequestHandler):
    server_version = "REPREQ/1"

    def log_message(self, fmt: str, *args: Any) -> None:  # quiet, like GTD
        return

    # ---- plumbing ----
    def _json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _body(self) -> dict[str, Any]:
        try:
            cap = 12 * 1024 * 1024 if urlparse(self.path).path.endswith("/attach") else 256 * 1024
            n = min(int(self.headers.get("Content-Length") or 0), cap)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        try:
            data = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _gate(self) -> str | None:
        """The viewer ('host' or a LAN name), or None when this request was already answered."""
        path = urlparse(self.path).path
        if not lan_gate.is_local(self) and self.command in ("GET", "HEAD") and is_public_icon(path):
            return "icon"  # RQP_POCKET 20261130: iOS fetches the home-screen icon without the cookie
        if not lan_gate.gate(self, SECRET, COOKIE, TITLE):
            return None
        who = lan_gate.viewer(self, SECRET, COOKIE)
        if who is None:
            return None
        if who != "host" and not lan_may_open(path):
            # the desk page is this PC's; a phone goes to its own page
            lan_gate.send_redirect(self, "/pocket/")
            return None
        return who

    def _actor(self, viewer: str, body: dict[str, Any]) -> Actor:
        """The UI sends as=owner. That is honored only from this PC or a LAN viewer named owner.
        --owner-asked is honored only from this PC (agents run here)."""
        local = viewer == "host"
        if body.get("as") == "owner" and (local or viewer == "owner"):
            return Actor(name="owner", owner=True, source=one_line(body.get("source")) or "ui",
                         focus=not body.get("no_focus"))
        name = one_line(body.get("by")) or ("agent" if local else viewer)
        if not local:
            name = viewer  # a LAN guest is who their cookie says
        if name.lower() in ("owner", "host"):
            name = "agent" if local else "guest"
        return Actor(name=name, owner=False, owner_asked=bool(body.get("owner_asked")) and local,
                     source=one_line(body.get("source")), focus=not body.get("no_focus"),
                     qa_confirmed=bool(body.get("qa_confirmed")) and local)

    def parse_request(self) -> bool:
        """One guard for every method, before the LAN gate or any route runs."""
        if not super().parse_request():
            return False
        return self._request_guard()

    def _refuse(self, code: int, error: str) -> bool:
        self.close_connection = True
        # Drain a small unread body so the client receives the refusal instead of a reset.
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= 256 * 1024:
                self.connection.settimeout(1)
                self.rfile.read(n)
        except (ValueError, OSError):
            pass
        self._json(code, {"ok": False, "error": error})
        return False

    def _allowed_host(self, name: str) -> bool:
        ip = _ip(name)
        if name == "localhost" or (ip is not None and ip.is_loopback):
            return True
        if is_loopback_host(HOST) or not SECRET:
            return False  # LAN names and addresses only on the passphrase-protected LAN server
        if name == HOST.lower().strip("[]"):
            return True
        if ip is not None:
            try:
                local = _ip(str(self.connection.getsockname()[0]))
            except OSError:
                local = None
            return local is not None and ip == local
        machine = socket.gethostname().lower()
        return name in (machine, machine.split(".", 1)[0], machine.split(".", 1)[0] + ".local")

    def _request_guard(self) -> bool:
        hosts = self.headers.get_all("Host") or []
        host = _authority(hosts[0]) if len(hosts) == 1 else None
        if host is None or host[1] != self.server.server_address[1] or not self._allowed_host(host[0]):
            return self._refuse(403, "refused: this Host is not allowed")
        path = urlparse(self.path).path
        logout = path == lan_gate.LOGOUT and not lan_gate.is_local(self)
        if self.command in ("GET", "HEAD") and not logout:
            return True

        origins = self.headers.get_all("Origin") or []
        if origins:
            origin = origins[0]
            same = origin.lower().startswith("http://") and _authority(origin[7:]) == host
            if len(origins) != 1 or not same:
                return self._refuse(403, "refused: this Origin is not allowed")
        # No Origin is normal for rqp.py and other local command-line clients.
        # Browsers that omit Origin still identify cross-site requests here.
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if not origins and fetch_site in ("cross-site", "same-site"):
            return self._refuse(403, "refused: this request came from another origin")

        if self.command in ("GET", "HEAD"):
            return True  # LAN logout only clears the cookie
        types = self.headers.get_all("Content-Type") or []
        ctype = types[0].split(";", 1)[0].strip().lower() if len(types) == 1 else ""
        if ctype == "application/json":
            return True
        # The passphrase page is a plain HTML form. Only this login endpoint accepts its form encoding.
        if self.command == "POST" and path == lan_gate.LOGIN and ctype == "application/x-www-form-urlencoded":
            return True
        return self._refuse(415, "refused: send application/json")

    # ---- GET / POST ----
    def do_GET(self) -> None:  # noqa: N802
        viewer = self._gate()
        if viewer is None:
            return
        url = urlparse(self.path)
        if viewer == "icon" or url.path == "/pocket" or url.path.startswith("/pocket/"):
            return self._pocket(url.path)
        m = SHOT_RE.match(url.path)
        if m:
            assert STORE is not None
            try:
                path, mime = STORE.shot_path(*m.groups())
                data = path.read_bytes()
            except StoreError:
                return self._json(404, {"ok": False, "error": "no such screenshot"})
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
            return
        if not url.path.startswith("/api/"):
            return self._static(url.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        assert STORE is not None
        code, obj = route(STORE, "GET", url.path, q, {}, self._actor(viewer, {}), viewer)
        self._json(code, obj)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        viewer = self._gate()
        if viewer is None:
            return
        path = urlparse(self.path).path
        if viewer == "icon" or not path.startswith("/api/"):
            return self._json(404, {"ok": False, "error": "no such endpoint"})
        body = self._body()
        assert STORE is not None
        code, obj = route(STORE, "POST", path, {}, body, self._actor(viewer, body), viewer)
        self._json(code, obj)

    def _pocket(self, path: str) -> None:
        """RQP_POCKET 20261130: /pocket, /pocket/ and the named files in pocket/, nothing else."""
        if path == "/pocket":
            return lan_gate.send_redirect(self, "/pocket/")
        name = pocket_name(path)
        target = POCKET_DIR / name if name else None
        if target is None or not target.is_file():
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", POCKET_FILES[name])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400" if name in PUBLIC_ICONS else "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _static(self, path: str) -> None:
        rel = unquote(path).lstrip("/") or "index.html"
        if rel.startswith("assets/"):
            assets_root = (ROM_ROOT / "assets").resolve()
            target = (ROM_ROOT / rel).resolve()
            ok = target.is_file() and assets_root in target.parents and target.suffix.lower() in STATIC
        else:
            target = (HERE / rel).resolve()
            ok = target.is_file() and HERE in target.parents and target.suffix.lower() in STATIC \
                and target.relative_to(HERE).parts[0] not in ("vendor", "pocket")
        if not ok:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        data = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or target.suffix in (".js", ".svg", ".json"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)


def route(store: Store, method: str, path: str, q: dict[str, str], body: dict[str, Any], actor: Actor,
          viewer: str = "host") -> tuple[int, Any]:
    """The whole API. The HTTP handler and rqp.py --store both call this."""
    expect = one_line(body.get("expect"), 40)
    try:
        if method == "GET":
            if path == "/api/health":
                return 200, {"ok": True, "sku": SKU, "title": TITLE, "version": rom_version(), "port": PORT,
                             "store": str(store.root), "lan": not is_loopback_host(HOST)}
            if path == "/api/meta":
                return 200, {"ok": True, "version": rom_version(), "kinds": KINDS, "lanes": LANES, "priorities": PRIORITIES,
                             "statuses": STATUSES, "turns": TURNS, "law": LANE_LAW, "viewer": viewer,
                             "is_owner": viewer in ("host", "owner")}
            if path == "/api/desk":
                return 200, store.desk()
            if path == "/api/inbox":
                return 200, store.inbox(q.get("lane", ""), q.get("bay", ""), q.get("turn", ""))
            if path == "/api/feed":
                try:
                    limit = int(q.get("limit") or 60)
                except ValueError:
                    limit = 60
                return 200, store.feed(limit, q.get("bay", ""))
            if path == "/api/unread":
                return 200, store.unread(q.get("for", ""), q.get("bay", ""), remember=q.get("remember") == "1")
            if path == "/api/find":
                return 200, {"ok": True, "hits": store.find(q.get("q", ""), q.get("bay", ""))}
            if path in ("/api/changes", "/api/view"):
                view = store.read_view()
                try:
                    since = int(q.get("since") or 0)
                except ValueError:
                    since = 0
                return 200, {"ok": True, **view, "changed": view["rev"] != since}
            m = BAY_RE.match(path)
            if m:
                return 200, {"ok": True, "bay": Store.public_bay(store.find_bay(m.group(1)), full=True)}
            m = TICKET_RE.match(path)
            if m:
                row, t = store.find_ticket(m.group(1), m.group(2))
                if q.get("remember"):
                    me = store._reader(q["remember"])
                    store.remember_shown(me, {t["ref"]: [p["post"] for p in store.posts_of(t)
                                                        if p["kind"] != "lane" and p["by"].lower() != me]})
                return 200, {"ok": True, "bay": Store.public_bay(row), "ticket": Store.public_ticket(t)}
            return 404, {"ok": False, "error": "no such endpoint"}
        if path == "/api/view":
            rev = store.touch(one_line(body.get("bay"), 4).upper(), one_line(body.get("ticket"), 5).upper(),
                              actor.label)
            return 200, {"ok": True, "rev": rev}
        if path == "/api/bays":
            row = store.add_bay(actor, body.get("code", ""), body.get("name", ""), body.get("product_sku", ""),
                                body.get("port", ""), body.get("producer", ""), body.get("hands", ""),
                                body.get("status", "active"))
            return 201, {"ok": True, "bay": Store.public_bay(row, full=True)}
        m = BAY_RE.match(path)
        if m:
            fields = {k: body.get(k) for k in ("status", "name", "producer", "hands", "product_sku", "port")}
            row = store.set_bay(actor, m.group(1), **fields)
            return 200, {"ok": True, "bay": Store.public_bay(row, full=True)}
        m = BAY_TICKETS_RE.match(path)
        if m:
            # Attribute a ticket filed as the owner on this PC to the owner. This changes attribution only.
            who = viewer == "host" and one_line(body.get("by")).lower() == "owner"
            if who and not actor.owner:
                actor = Actor(name="owner", owner=True, source=actor.source, focus=actor.focus)
            proof = body.get("proof") if isinstance(body.get("proof"), list) else (
                [body["proof"]] if body.get("proof") else [])
            t = store.file_ticket(actor, m.group(1), body.get("body", ""), body.get("kind", "IDA"),
                                  body.get("priority", "Normal"), proof)
            return 201, {"ok": True, "ticket": Store.public_ticket(t)}
        m = TICKET_ACT_RE.match(path)
        if m:
            bay, code, act = m.groups()
            if act == "ack":
                who = one_line(body.get("for")) or actor.label
                if "posts" in body:
                    if body["posts"] is None:
                        return 400, {"ok": False, "error": "posts must name the post codes that were read"}
                    return 200, store.ack(who, bay, code, body["posts"])
                if body.get("shown") is True:
                    return 200, store.ack(who, bay, code, explicit=False)
                return 200, store.ack(who, bay, code)
            if act == "attach":
                import base64
                try:
                    data = base64.b64decode(str(body.get("data") or ""), validate=True)
                except Exception:  # noqa: BLE001
                    return 400, {"ok": False, "error": "the screenshot did not arrive intact; try again"}
                t = store.attach(actor, bay, code, data, body.get("text", ""), body.get("to", ""), body.get("on", ""))
                return 200, {"ok": True, "ticket": Store.public_ticket(t)}
            if act == "trash":
                return 200, {"ok": True, **store.trash(actor, bay, code, expect)}
            if act == "reply":
                t = store.reply(actor, bay, code, body.get("text", ""), expect, body.get("turn", ""),
                                to=one_line(body.get("to"), 8), kind=one_line(body.get("kind"), 16) or "reply")
            elif act == "turn":
                t = store.set_turn(actor, bay, code, body.get("to", ""), expect)
            elif act == "edit":
                t = store.edit(actor, bay, code, body.get("body"), body.get("kind"), expect)
            elif act == "lane":
                t = store.move_lane(actor, bay, code, body.get("to", ""), expect)
            elif act == "priority":
                t = store.set_priority(actor, bay, code, body.get("level", ""), expect)
            elif act == "seal":
                t = store.seal(actor, bay, code, body.get("note") or "AGREED", expect, close=bool(body.get("close")))
            else:
                t = store.reopen(actor, bay, code, expect)
            return 200, {"ok": True, "ticket": Store.public_ticket(t)}
        return 404, {"ok": False, "error": "no such endpoint"}
    except StoreError as e:
        return e.status, {"ok": False, "error": str(e)}
    except FileNotFoundError as e:
        return 404, {"ok": False, "error": str(e)}


def main() -> int:
    global STORE, SECRET
    try:
        root = data_root()
    except FileNotFoundError as e:
        print(f"bugBAY: {e}", file=sys.stderr)
        return 2
    SECRET = read_passphrase(LAN_FILE)
    why = bind_refusal(HOST, SECRET)
    if why:
        print(why, file=sys.stderr)
        return 2
    STORE = Store(root)
    STORE.ensure()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"bugBAY · {SKU} · http://{HOST}:{PORT}/")
    print(f"  store: {root}")
    print(f"  lan: {'gated (phone: /pocket/)' if not is_loopback_host(HOST) else 'off (this PC only)'}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
