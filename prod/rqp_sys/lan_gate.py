"""Tiny LAN passphrase gate (REPREQ copy of the ROM CAT gate, which copies cc.srf; cookie rqp_lan).

Requests from this PC (loopback) always pass. Anyone else enters the passphrase
once on a small form and gets an HttpOnly cookie signed with that passphrase,
so changing the passphrase signs everyone out. The passphrase itself lives only
in a git-ignored *.local file.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import re
import time
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
LOGIN = "/__lan/login"
LOGOUT = "/__lan/logout"   # RQP_POCKET 20261130: forget this phone's cookie (to sign in under another name)
MAX_AGE = 30 * 24 * 3600


def is_local(h: Any) -> bool:
    try:
        return str(h.client_address[0]) in LOOPBACK
    except (AttributeError, IndexError, TypeError):
        return False


def clean_name(raw: str) -> str:
    name = re.sub(r"[^a-z0-9-]+", "-", str(raw or "").strip().lower()).strip("-")[:24]
    return name or "guest"


def _sign(secret: str, name: str) -> str:
    return hmac.new(secret.encode("utf-8"), ("lan:" + name).encode("utf-8"), hashlib.sha256).hexdigest()


def _cookies(h: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in str(h.headers.get("Cookie") or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def viewer(h: Any, secret: str, cookie: str) -> str | None:
    """'host' for this PC, the guest's name for a good cookie, else None."""
    if is_local(h):
        return "host"
    if not secret:
        return None
    val = _cookies(h).get(cookie, "")
    if "." not in val:
        return None
    name, sig = val.rsplit(".", 1)
    if name != clean_name(name) or name == "host":
        return None
    return name if hmac.compare_digest(sig, _sign(secret, name)) else None


def _send(h: Any, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
    h.close_connection = True
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Cache-Control", "no-store")
    for k, v in (extra or {}).items():
        h.send_header(k, v)
    h.end_headers()
    if h.command != "HEAD":
        h.wfile.write(body)


def send_redirect(h: Any, where: str) -> None:
    """A plain 303 to a same-site path."""
    _send(h, 303, b"", "text/plain", {"Location": _safe_next(where)})


def _safe_next(raw: str) -> str:
    nxt = str(raw or "/")
    return nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else "/"


def _form(title: str, nxt: str, err: str = "") -> bytes:
    """Phone-sized passphrase form. The pocket page is Owner's, so its name box starts as 'owner'
    (a LAN viewer named owner may seal and move lanes, the same as the desk). DEX DARK, no red."""
    t = html.escape(title)
    e = f'<p class="err" role="alert">{html.escape(err)}</p>' if err else ""
    pocket = nxt.startswith("/pocket")
    name_val = ' value="owner"' if pocket else ""
    icons = ('<link rel="apple-touch-icon" sizes="180x180" href="/pocket/apple-touch-icon.png">'
             '<link rel="icon" type="image/svg+xml" href="/pocket/favicon.svg">'
             '<meta name="apple-mobile-web-app-capable" content="yes">'
             f'<meta name="apple-mobile-web-app-title" content="{t}">') if pocket else ""
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0e1016"><meta name="color-scheme" content="dark">{icons}
<title>{t} · come in</title>
<style>
:root {{ --bg:#0e1016; --card:#171c28; --line:rgba(150,165,200,.16); --ink:#e4e8f0; --dim:#8a93a8; --acc:#8ea7dc;
  --acc-ink:#0e1016; --warn:#d6a84e; --font:"Segoe UI",system-ui,-apple-system,sans-serif; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; min-height:100vh; min-height:100dvh; display:grid; place-items:center; background:var(--bg); color:var(--ink);
  font:17px/1.5 var(--font); padding:24px 18px; }}
form {{ background:var(--card); border:1px solid var(--line); border-radius:16px; padding:28px 22px; width:min(380px,100%);
  display:grid; gap:14px; }}
h1 {{ margin:0; font-size:22px; letter-spacing:.06em; font-family:"Special Elite","Courier New",monospace; font-weight:400; }}
p {{ margin:0; color:var(--dim); font-size:15px; }}
label {{ display:grid; gap:6px; font-size:14px; color:var(--dim); }}
input {{ min-height:52px; padding:12px 14px; border-radius:10px; border:1px solid var(--line); background:var(--bg); color:var(--ink);
  font:inherit; font-size:17px; }}
input:focus {{ outline:2px solid var(--acc); outline-offset:1px; }}
button {{ min-height:56px; border:0; border-radius:10px; background:var(--acc); color:var(--acc-ink); font:inherit; font-weight:700;
  font-size:18px; cursor:pointer; margin-top:4px; }}
.err {{ color:var(--warn); }}
</style></head><body>
<form method="post" action="{LOGIN}">
<h1>{t}</h1><p>This desk is shared on the home network. Enter the passphrase to come in.</p>{e}
<label>Name<input name="name" placeholder="your name" autocomplete="nickname" autocapitalize="none" maxlength="24"{name_val}></label>
<label>Passphrase<input name="pass" type="password" placeholder="passphrase" autocomplete="current-password" autofocus required></label>
<input type="hidden" name="next" value="{html.escape(nxt, quote=True)}">
<button type="submit">Come in</button>
</form></body></html>"""
    return page.encode("utf-8")


def gate(h: Any, secret: str, cookie: str, title: str) -> bool:
    """Call after parse_request. True = let the request through.
    False = this answered it (login form, login result, or a refusal)."""
    path = urlparse(h.path).path
    if path == LOGOUT and not is_local(h):
        _send(h, 303, b"", "text/plain", {
            "Location": LOGIN + "?next=" + quote(_safe_next((parse_qs(urlparse(h.path).query).get("next") or ["/"])[0])),
            "Set-Cookie": f"{cookie}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
        })
        return False
    if path == LOGIN:
        if h.command == "POST":
            try:
                n = min(int(h.headers.get("Content-Length") or 0), 8192)
            except ValueError:
                n = 0
            form = parse_qs(h.rfile.read(n).decode("utf-8", "replace")) if n > 0 else {}
            given = (form.get("pass") or [""])[0]
            nxt = _safe_next((form.get("next") or ["/"])[0])
            if secret and hmac.compare_digest(given.encode("utf-8"), secret.encode("utf-8")):
                name = clean_name((form.get("name") or [""])[0])
                if name == "host":
                    name = "guest"
                val = f"{name}.{_sign(secret, name)}"
                _send(h, 303, b"", "text/plain", {
                    "Location": nxt,
                    "Set-Cookie": f"{cookie}={val}; Path=/; Max-Age={MAX_AGE}; HttpOnly; SameSite=Lax",
                })
                return False
            time.sleep(1.0)  # slow down guessing
            _send(h, 401, _form(title, nxt, "That passphrase didn't match."), "text/html; charset=utf-8")
            return False
        _send(h, 200, _form(title, _safe_next((parse_qs(urlparse(h.path).query).get("next") or ["/"])[0])),
              "text/html; charset=utf-8")
        return False
    if viewer(h, secret, cookie) is not None:
        return True
    if h.command in ("GET", "HEAD") and not path.startswith("/api/"):
        _send(h, 200, _form(title, _safe_next(h.path)), "text/html; charset=utf-8")
    else:
        _send(h, 401, b'{"ok":false,"error":"passphrase needed"}', "application/json; charset=utf-8",
              {"Location": LOGIN + "?next=" + quote(path)})
    return False
