"""REPREQ (bb.rqp) flat-file store: one folder per bay, one file per ticket.

  <root>/repreq.yaml                    index: schema, sku, bay order
  <root>/view.yaml                      shared focus {rev, bay, ticket, by}
  <root>/<CODE>-<slug>.bay/
    bay.yaml                            bay code, name, status, people, last_code, ticket order
    <T>.ticket                          one ticket (YAML), its thread inside
    _trash/<YYYYMMDD-HHMMSS>/<T>.ticket a trashed ticket; its code stays used

Owner and agents may edit these files directly. Every call reads from disk fresh,
and a save refuses to land on a file that changed since it was read (Conflict).
A file that does not parse is skipped with a warning and never rewritten.
Line endings of an existing file are kept; files are written as UTF-8 with no BOM.

Ticket codes are plain letter runs per bay (A..Z, AA, AB..), minted once and never
renumbered or reused. Replies are lettered b, c, .. (the body is /a).
"""

from __future__ import annotations

import datetime as dt
import os
import re
import secrets
import contextlib
import hashlib
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
import yaml  # noqa: E402  (vendored PyYAML, pure python; same copy as GTD)

SKU = "bb.rqp"
INDEX_SCHEMA = "bb.rqp.v1"
BAY_SCHEMA = "bb.rqp.bay.v1"
TICKET_SCHEMA = "bb.rqp.ticket.v1"

KINDS = ("IDA", "BUG", "CHG")
KIND_WORDS = {"IDA": "idea / discussion", "BUG": "bug", "CHG": "change"}
LANES = ("discussion", "paused", "run", "test", "closed")
PRIORITIES = ("Low", "Normal", "High", "Urgent")
TURNS = ("owner", "dev", "qa")  # RQP·S: whose move it is
PRIORITY_RANK = {"Urgent": 0, "High": 1, "Normal": 2, "Low": 3}
STATUSES = ("active", "on_hold", "shelved", "shipped", "retired")
FRONT_SHELF = ("active", "on_hold")

BAY_CODE_RE = re.compile(r"^[A-Z]{2,4}$")
TICKET_CODE_RE = re.compile(r"^[A-Z]{1,5}$")
REF_RE = re.compile(r"^\s*([A-Za-z]{2,4})\s*[·.\-_/ :]\s*([A-Za-z]{1,5})\s*$")

# Keys this version owns. Any other key someone adds by hand is carried through saves.
TICKET_KEYS = frozenset({"ticket", "bay", "code", "kind", "lane", "priority", "body", "seal", "proof",
                         "added_by", "source", "created", "updated", "thread", "turn"})
BAY_KEYS = frozenset({"bay", "code", "name", "product_sku", "port", "producer", "hands", "status",
                      "last_code", "tickets", "created", "updated"})

MAX_BODY = 8000
MAX_REPLY = 4000
MAX_LINE = 48
MAX_PROOF = 12


# ---------- errors ----------

class StoreError(Exception):
    status = 400


class Conflict(StoreError):
    """A file changed on disk after it was read. Re-read, merge, try again."""
    status = 409


class Refused(StoreError):
    """The actor may not do this (needs Owner, or --owner-asked)."""
    status = 403


class NotFound(StoreError):
    status = 404


class Invalid(StoreError):
    status = 400


# ---------- who is acting ----------

@dataclass
class Actor:
    name: str = ""
    owner: bool = False          # Owner herself (the UI on this PC, or LAN viewer "owner")
    owner_asked: bool = False    # an agent acting on Owner's explicit ask
    qa_confirmed: bool = False  # QA confirmed it (seal only); the seal then reads sealed by QA
    source: str = ""
    focus: bool = True            # writes move the open page to what changed (GTD follow)

    @property
    def may_gate(self) -> bool:
        return self.owner or self.owner_asked

    @property
    def label(self) -> str:
        return "owner" if self.owner else (self.name or "agent")

    @property
    def role(self) -> str:
        """owner, qa (the ROM tester) or agent (dev and any other bot). Only used for turn defaults."""
        n = (self.name or "").strip().lower()
        if self.owner:
            return "owner"
        if "tester" in n or n == "qa":
            return "qa"
        return "agent"


def norm_turn(value: Any) -> str:
    """owner / dev / qa, or "" when it is none of them. 'ROM tester' counts as qa."""
    text = one_line(value).strip().lower()
    if text in ("rom tester", "tester"):
        return "qa"
    return pick(text, TURNS, "")


def turn_of(t: dict[str, Any]) -> str:
    """Whose move it is now. The stored turn wins; with none, the lane says (test/closed: Owner, run: dev).
    Sealed and paused tickets have no turn."""
    if t.get("sealed") or t.get("lane") == "paused":
        return ""
    if t.get("turn"):
        return t["turn"]
    return {"test": "owner", "closed": "owner", "run": "dev"}.get(t.get("lane", ""), "")


def need_owner(actor: Actor, what: str) -> None:
    if not actor.may_gate:
        raise Refused(f"{what} is Owner's call; pass --owner-asked only when she asked for it")


# ---------- letter codes ----------

def code_to_n(code: str) -> int:
    n = 0
    for ch in code:
        n = n * 26 + (ord(ch) - 64)
    return n


def n_to_code(n: int) -> str:
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def reply_code(index: int) -> str:
    """index 0 -> 'b' (the body is 'a')."""
    return n_to_code(index + 2).lower()


def parse_ref(text: Any) -> tuple[str, str]:
    """'CHI·A', 'chi-a', 'CHI A' -> ('CHI', 'A')."""
    m = REF_RE.match(str(text or ""))
    if not m:
        raise Invalid(f"not a ticket ref: {text!r} (looks like CHI·A)")
    return m.group(1).upper(), m.group(2).upper()


def ref_of(bay: str, code: str) -> str:
    return f"{bay}·{code}"


# ---------- small helpers ----------

def one_line(text: Any, limit: int = MAX_LINE) -> str:
    return " ".join(str(text or "").split())[:limit]


def many_lines(text: Any, limit: int) -> str:
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = "\n".join(line.rstrip() for line in s.split("\n")).strip("\n")
    return s[:limit]


def slug(text: Any, fallback: str = "bay") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’]", "", str(text or "").lower())).strip("-")[:40].strip("-")
    return s or fallback


def now() -> int:
    return int(time.time())


def to_epoch(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.astimezone()
        return int(value.timestamp())
    if isinstance(value, dt.date):
        return int(dt.datetime(value.year, value.month, value.day).timestamp())
    text = str(value or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    try:
        got = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0
    if got.tzinfo is None:
        got = got.astimezone()
    return int(got.timestamp())


def to_stamp(epoch: Any) -> str:
    n = to_epoch(epoch)
    if n <= 0:
        return ""
    return dt.datetime.fromtimestamp(n).astimezone().isoformat(timespec="seconds")


def to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def pick(value: Any, allowed: tuple[str, ...], default: str) -> str:
    text = one_line(value).strip()
    for a in allowed:
        if text.lower() == a.lower():
            return a
    return default


def to_code(value: Any, pattern: re.Pattern[str] = TICKET_CODE_RE) -> str:
    if isinstance(value, bool):  # an unquoted Y / N / ON / NO in a hand-edited file
        return ""
    text = to_text(value).strip().upper()
    return text if pattern.fullmatch(text) else ""


# ---------- yaml ----------

class _Q(str):
    """Always quoted (codes like N, Y, ON, NO would read back as booleans)."""


class _Block(str):
    """Literal block scalar for multi-line text."""


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(_Q, lambda d, v: d.represent_scalar("tag:yaml.org,2002:str", str(v), style="'"))
_Dumper.add_representer(_Block, lambda d, v: d.represent_scalar("tag:yaml.org,2002:str", str(v), style="|"))


def _text(text: str) -> Any:
    return _Block(text) if "\n" in text else text


def dump(data: dict[str, Any]) -> str:
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True,
                     default_flow_style=False, width=100)


def parse_yaml(text: str) -> dict[str, Any]:
    data = yaml.safe_load(text) if text.strip() else {}
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("top level is not a mapping")
    return data


# ---------- files ----------

Sig = tuple[int, int]


def read_file(path: Path) -> tuple[str, Sig, str]:
    raw = path.read_bytes()
    st = os.stat(path)
    text = raw.decode("utf-8-sig")  # a BOM someone else wrote is read past, never written back
    eol = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), (st.st_mtime_ns, st.st_size), eol


def sig_of(path: Path) -> Sig | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


def etag_of(sig: Sig | None) -> str:
    return f"{sig[0]:x}-{sig[1]:x}" if sig else ""


def _encode(text: str, eol: str) -> bytes:
    data = text.replace("\r\n", "\n")
    if eol == "\r\n":
        data = data.replace("\n", "\r\n")
    return data.encode("utf-8")


def _tmp_for(path: Path) -> Path:
    return path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")


def _write_tmp(path: Path, text: str, eol: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_for(path)
    with open(tmp, "wb") as fh:
        fh.write(_encode(text, eol))
        fh.flush()
        os.fsync(fh.fileno())
    return tmp


def write_atomic(path: Path, text: str, eol: str = "\n") -> Sig:
    tmp = _write_tmp(path, text, eol)
    os.replace(tmp, path)
    return sig_of(path) or (0, 0)


def write_checked(path: Path, text: str, expect: Sig | None, eol: str = "\n") -> Sig:
    """Atomic write that refuses when the file changed since it was read."""
    if sig_of(path) != expect:
        raise Conflict(f"{path.name} changed since it was read; re-read and try again")
    return write_atomic(path, text, eol)


def create_exclusive(path: Path, text: str, eol: str = "\n") -> Sig:
    """Write a new file only if nothing is there yet (FileExistsError otherwise)."""
    tmp = _write_tmp(path, text, eol)
    try:
        try:
            os.link(tmp, path)  # atomic and refuses an existing name (NTFS and POSIX)
        except (AttributeError, NotImplementedError, PermissionError, OSError) as e:
            if isinstance(e, FileExistsError):
                raise
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            with os.fdopen(fd, "wb") as fh:
                fh.write(_encode(text, eol))
                fh.flush()
                os.fsync(fh.fileno())
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return sig_of(path) or (0, 0)


# ---------- cross-process lock ----------
# The window's server and every rqp.py --store call are separate processes, so the
# in-process RLock alone cannot keep two writers apart. Each store has one lock file;
# a writer holds it from its fresh read until its save lands.

if os.name == "nt":
    import msvcrt
else:
    import fcntl


@contextlib.contextmanager
def store_lock(root: Path, timeout: float = 20.0):
    root.mkdir(parents=True, exist_ok=True)
    fh = open(root / ".bb-write.lock", "a+b")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if os.name == "nt":
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise Conflict("bugBAY is busy with another write; try again")
                time.sleep(0.02)
        yield
    finally:
        try:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        fh.close()


def rom_version() -> str:
    """The version in this ROM's manifest."""
    try:
        import json
        return str(json.loads((Path(__file__).resolve().parents[2] / "rom.manifest").read_text(encoding="utf-8-sig")).get("version") or "")
    except (OSError, ValueError, AttributeError):
        return ""


POST_KINDS = ("reply", "progress", "question", "shot", "lane")
LANE_WORDS = {"discussion": "Talking", "paused": "Paused", "run": "Agent's turn",
              "test": "Your turn · check it", "closed": "Your turn · seal it"}
SHOT_EXT = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
MAX_SHOT = 8 * 1024 * 1024
SHOT_NAME_RE = re.compile(r"^[a-f0-9]{16}\.(png|jpg|gif|webp)$")
READS_FILE = "reads.yaml"


def sniff_image(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


# ---------- the store ----------

class Store:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.index = self.root / "repreq.yaml"
        self.view_path = self.root / "view.yaml"
        self.lock = threading.RLock()

    # ---- setup ----
    def ensure(self) -> list[str]:
        """Create the index and view on first run. Never overwrites an existing file."""
        made = []
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.index.exists():
            try:
                create_exclusive(self.index, dump({"schema": INDEX_SCHEMA, "sku": SKU, "bays": []}))
                made.append(self.index.name)
            except FileExistsError:
                pass
        if not self.view_path.exists():
            try:
                create_exclusive(self.view_path, dump({"rev": 0, "bay": "", "ticket": "", "by": ""}))
                made.append(self.view_path.name)
            except FileExistsError:
                pass
        return made

    # ---- index ----
    def read_index(self) -> tuple[list[str], dict[str, Any]]:
        meta: dict[str, Any] = {"sig": None, "eol": "\n", "ok": True}
        if not self.index.is_file():
            return [], meta
        try:
            text, sig, eol = read_file(self.index)
            data = parse_yaml(text)
        except (OSError, ValueError, yaml.YAMLError) as e:
            meta["ok"] = False
            meta["warning"] = f"repreq.yaml did not parse ({type(e).__name__}); left as is"
            return [], meta
        meta.update(sig=sig, eol=eol)
        raw = data.get("bays") if isinstance(data.get("bays"), list) else []
        return [c for c in (to_code(x, BAY_CODE_RE) for x in raw) if c], meta

    def write_index(self, order: list[str], meta: dict[str, Any]) -> None:
        if not meta.get("ok", True):
            return  # never overwrite an index we could not read
        body = {"schema": INDEX_SCHEMA, "sku": SKU, "bays": [_Q(c) for c in order]}
        if meta.get("sig") is None and not self.index.exists():
            create_exclusive(self.index, dump(body))
            return
        meta["sig"] = write_checked(self.index, dump(body), meta.get("sig"), meta.get("eol", "\n"))

    # ---- reading ----
    def bay_folders(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        return sorted(p for p in self.root.iterdir() if p.is_dir() and p.name.endswith(".bay"))

    @staticmethod
    def folder_code(folder: Path) -> str:
        return to_code(folder.name[: -len(".bay")].split("-", 1)[0], BAY_CODE_RE)

    def load_all(self) -> tuple[list[dict[str, Any]], list[str]]:
        warnings: list[str] = []
        order, meta = self.read_index()
        if meta.get("warning"):
            warnings.append(meta["warning"])
        rows: dict[str, dict[str, Any]] = {}
        for folder in self.bay_folders():
            row = self.load_bay_folder(folder)
            warnings.extend(row["_warnings"])
            if row.get("_broken"):
                continue
            if row["code"] in rows:
                warnings.append(f"{folder.name}: same bay code as {rows[row['code']]['_dir'].name}; skipped")
                continue
            rows[row["code"]] = row
        ranked = [rows[c] for c in order if c in rows]
        rest = sorted((r for c, r in rows.items() if c not in order), key=lambda r: (r["created"], r["code"]))
        return ranked + rest, warnings

    def find_bay(self, code: str) -> dict[str, Any]:
        code = to_code(code, BAY_CODE_RE)
        if code:
            for folder in self.bay_folders():
                if self.folder_code(folder) == code:
                    row = self.load_bay_folder(folder)
                    if row.get("_broken"):
                        raise Invalid("; ".join(row["_warnings"]))
                    return row
        raise NotFound(f"no bay {code or '?'}")

    def load_bay_folder(self, folder: Path) -> dict[str, Any]:
        warnings: list[str] = []
        meta_path = folder / "bay.yaml"
        if not meta_path.is_file():
            return {"_broken": True, "_dir": folder, "_warnings": [f"{folder.name} has no bay.yaml; skipped"]}
        try:
            text, sig, eol = read_file(meta_path)
            data = parse_yaml(text)
        except (OSError, ValueError, yaml.YAMLError) as e:
            return {"_broken": True, "_dir": folder,
                    "_warnings": [f"{folder.name}/bay.yaml did not parse ({type(e).__name__}); bay hidden, nothing changed"]}
        fcode = self.folder_code(folder)
        code = to_code(data.get("code"), BAY_CODE_RE) or fcode
        if not code:
            return {"_broken": True, "_dir": folder, "_warnings": [f"{folder.name}: no bay code; skipped"]}
        if fcode and code != fcode:
            warnings.append(f"{folder.name}: bay.yaml says {code}, folder says {fcode}; using the folder")
            code = fcode
        raw_order = data.get("tickets") if isinstance(data.get("tickets"), list) else []
        row: dict[str, Any] = {
            "code": code,
            "name": one_line(data.get("name"), 64) or code,
            "product_sku": one_line(data.get("product_sku"), 32),
            "port": one_line(data.get("port"), 12),
            "producer": one_line(data.get("producer")),
            "hands": one_line(data.get("hands")),
            "status": pick(data.get("status"), STATUSES, "active"),
            "last_code": to_code(data.get("last_code")),
            "created": to_epoch(data.get("created")),
            "updated": to_epoch(data.get("updated")),
            "tickets": [],
            "_order": [c for c in (to_code(x) for x in raw_order) if c],
            "_dir": folder, "_sig": sig, "_eol": eol, "_raw": data, "_warnings": warnings,
        }
        tickets: dict[str, dict[str, Any]] = {}
        for path in sorted(folder.glob("*.ticket")):
            t = self.load_ticket_file(path, code, warnings)
            if t is not None:
                tickets[t["code"]] = t
        ranked = [tickets[c] for c in row["_order"] if c in tickets]
        rest = sorted((t for c, t in tickets.items() if c not in row["_order"]),
                      key=lambda t: code_to_n(t["code"]))
        row["tickets"] = ranked + rest
        row["_trashed"] = sorted({to_code(p.stem) for p in (folder / "_trash").glob("*/*.ticket")} - {""}) \
            if (folder / "_trash").is_dir() else []
        return row

    def load_ticket_file(self, path: Path, bay_code: str, warnings: list[str]) -> dict[str, Any] | None:
        code = to_code(path.stem)
        if not code:
            warnings.append(f"{path.parent.name}/{path.name}: not a letter code name; skipped")
            return None
        try:
            text, sig, eol = read_file(path)
            data = parse_yaml(text)
        except (OSError, ValueError, yaml.YAMLError) as e:
            warnings.append(f"{path.parent.name}/{path.name} did not parse ({type(e).__name__}); skipped, file left as is")
            return None
        seal = data.get("seal") if isinstance(data.get("seal"), dict) else None
        thread = []
        for i, item in enumerate(data.get("thread") if isinstance(data.get("thread"), list) else []):
            if not isinstance(item, dict):
                continue
            given = to_text(item.get("code")).strip().lower()
            rcode = given if re.fullmatch(r"[a-z]{1,4}", given) and given != "a" and given not in {r["code"] for r in thread} \
                else reply_code(max([code_to_n(r["code"].upper()) - 2 for r in thread] + [i - 1]) + 1)
            entry: dict[str, Any] = {
                "code": rcode,
                "by": one_line(item.get("by")) or "?",
                "text": many_lines(item.get("text"), MAX_REPLY),
                "at": to_epoch(item.get("at")),
            }
            kind = one_line(item.get("kind")).lower()
            if kind in POST_KINDS and kind != "reply":
                entry["kind"] = kind
            to = to_text(item.get("to")).strip().lower().lstrip("/")
            if re.fullmatch(r"[a-z]{1,4}", to):
                entry["to"] = to
            shots = [to_text(x).strip().lower() for x in (item.get("shots") if isinstance(item.get("shots"), list) else [])]
            shots = [x for x in shots if SHOT_NAME_RE.fullmatch(x)]
            if shots:
                entry["shots"] = shots
            if kind == "lane":
                entry["lane_from"] = pick(item.get("lane_from"), LANES, "")
                entry["lane_to"] = pick(item.get("lane_to"), LANES, "")
            # Anything else someone put on a post is carried through saves untouched.
            extra = {k: v for k, v in item.items()
                     if k not in ("code", "by", "text", "at", "kind", "to", "shots", "lane_from", "lane_to")}
            if extra:
                entry["_extra"] = extra
            thread.append(entry)
        proof = [one_line(p, 400) for p in (data.get("proof") if isinstance(data.get("proof"), list) else []) if one_line(p, 400)]
        body = many_lines(data.get("body"), MAX_BODY)
        return {
            "bay": bay_code,
            "code": code,
            "ref": ref_of(bay_code, code),
            "kind": pick(data.get("kind"), KINDS, "IDA"),
            "lane": pick(data.get("lane"), LANES, "discussion"),
            "priority": pick(data.get("priority"), PRIORITIES, "Normal"),
            "turn": norm_turn(data.get("turn")),
            "body": body,
            "headline": (body.split("\n", 1)[0] if body else "(empty ticket)")[:160],
            "sealed": bool(seal),
            "seal": ({"by": one_line(seal.get("by")), "at": to_epoch(seal.get("at")),
                      "note": one_line(seal.get("note"), 32) or "AGREED"} if seal else None),
            "proof": proof[:MAX_PROOF],
            "added_by": one_line(data.get("added_by")),
            "source": one_line(data.get("source")),
            "created": to_epoch(data.get("created")),
            "updated": to_epoch(data.get("updated")),
            "thread": thread,
            "first_shots": [x for x in (to_text(v).strip().lower() for v in
                                        (data.get("first_shots") if isinstance(data.get("first_shots"), list) else []))
                            if SHOT_NAME_RE.fullmatch(x)],
            "etag": etag_of(sig),
            "_path": path, "_sig": sig, "_eol": eol,
        }

    def find_ticket(self, bay_code: str, code: str) -> tuple[dict[str, Any], dict[str, Any]]:
        row = self.find_bay(bay_code)
        code = to_code(code)
        for t in row["tickets"]:
            if t["code"] == code:
                return row, t
        if code in row["_trashed"]:
            raise NotFound(f"{ref_of(row['code'], code)} is in the bay's trash")
        raise NotFound(f"no ticket {ref_of(row['code'], code or '?')}")

    # ---- writing ----
    @staticmethod
    def bay_text(row: dict[str, Any]) -> str:
        body: dict[str, Any] = {
            "bay": BAY_SCHEMA,
            "code": _Q(row["code"]),
            "name": row.get("name") or row["code"],
            "product_sku": row.get("product_sku") or "",
            "port": _Q(row.get("port") or ""),
            "producer": row.get("producer") or "",
            "hands": row.get("hands") or "",
            "status": row.get("status") or "active",
            "last_code": _Q(row.get("last_code") or ""),
            "tickets": [_Q(c) for c in row.get("_order", [])],
            "created": to_stamp(row.get("created")),
            "updated": to_stamp(row.get("updated")),
        }
        # Keep any keys someone added by hand that this version does not know.
        for k, v in (row.get("_raw") or {}).items():
            if k not in body and k not in BAY_KEYS:
                body[k] = v
        return dump(body)

    @staticmethod
    def ticket_text(t: dict[str, Any], raw: dict[str, Any] | None = None) -> str:
        body: dict[str, Any] = {
            "ticket": TICKET_SCHEMA,
            "bay": _Q(t["bay"]),
            "code": _Q(t["code"]),
            "kind": t["kind"],
            "lane": t["lane"],
            "priority": t["priority"],
            "body": _text(t.get("body") or ""),
        }
        if t.get("turn"):
            body["turn"] = t["turn"]
        if t.get("seal"):
            body["seal"] = {"by": t["seal"].get("by") or "", "at": to_stamp(t["seal"].get("at")),
                            "note": t["seal"].get("note") or "AGREED"}
        if t.get("proof"):
            body["proof"] = list(t["proof"])
        if t.get("added_by"):
            body["added_by"] = t["added_by"]
        if t.get("source"):
            body["source"] = t["source"]
        body["created"] = to_stamp(t.get("created"))
        body["updated"] = to_stamp(t.get("updated"))
        if t.get("first_shots"):
            body["first_shots"] = list(t["first_shots"])
        thread_out = []
        for r in t.get("thread") or []:
            item: dict[str, Any] = {"code": _Q(r["code"]), "by": r["by"], "text": _text(r["text"]),
                                    "at": to_stamp(r["at"])}
            if r.get("kind"):
                item["kind"] = r["kind"]
            if r.get("to"):
                item["to"] = _Q(r["to"])
            if r.get("shots"):
                item["shots"] = list(r["shots"])
            if r.get("kind") == "lane":
                item["lane_from"] = r.get("lane_from") or ""
                item["lane_to"] = r.get("lane_to") or ""
            for k, v in (r.get("_extra") or {}).items():
                if k not in item:
                    item[k] = v
            thread_out.append(item)
        body["thread"] = thread_out
        for k, v in (raw or {}).items():
            if k not in body and k not in TICKET_KEYS:
                body[k] = v
        return dump(body)

    def _raw_ticket(self, t: dict[str, Any]) -> dict[str, Any]:
        try:
            return parse_yaml(read_file(t["_path"])[0])
        except Exception:  # noqa: BLE001 - extras are best effort; the sig check guards the write
            return {}

    def save_ticket(self, t: dict[str, Any], expect_etag: str = "") -> None:
        if expect_etag and expect_etag != t["etag"]:
            raise Conflict(f"{t['ref']} changed since you opened it; re-read and try again")
        text = self.ticket_text(t, self._raw_ticket(t))
        t["_sig"] = write_checked(t["_path"], text, t["_sig"], t["_eol"])
        t["etag"] = etag_of(t["_sig"])

    def save_bay(self, row: dict[str, Any]) -> None:
        row["_sig"] = write_checked(row["_dir"] / "bay.yaml", self.bay_text(row), row["_sig"], row["_eol"])

    def _update_bay(self, code: str, fn) -> dict[str, Any]:
        """Fresh-read the bay, apply fn, save. Retries only on our own merge-safe fields."""
        for _ in range(3):
            row = self.find_bay(code)
            fn(row)
            row["updated"] = now()
            try:
                self.save_bay(row)
                return row
            except Conflict:
                time.sleep(0.05)
        raise Conflict(f"bay {code} kept changing; try again")

    # ---- view / follow ----
    def read_view(self) -> dict[str, Any]:
        try:
            data = parse_yaml(read_file(self.view_path)[0]) if self.view_path.is_file() else {}
        except Exception:  # noqa: BLE001
            data = {}
        try:
            rev = max(0, int(data.get("rev") or 0))
        except (TypeError, ValueError):
            rev = 0
        return {"rev": rev, "bay": to_code(data.get("bay"), BAY_CODE_RE),
                "ticket": to_code(data.get("ticket")), "by": one_line(data.get("by"))}

    def touch(self, bay: str = "", ticket: str = "", by: str = "", focus: bool = True) -> int:
        with self.lock:
            view = self.read_view()
            view["rev"] += 1
            if focus:
                view["bay"], view["ticket"], view["by"] = bay or view["bay"], ticket, one_line(by)
            write_atomic(self.view_path, dump({"rev": view["rev"], "bay": _Q(view["bay"]),
                                               "ticket": _Q(view["ticket"]), "by": view["by"]}))
            return view["rev"]

    # ---- bays ----
    def add_bay(self, actor: Actor, code: str, name: str, product_sku: str = "", port: str = "",
                producer: str = "", hands: str = "", status: str = "active") -> dict[str, Any]:
        need_owner(actor, "Opening a new bay")
        code = one_line(code).upper()
        if not BAY_CODE_RE.fullmatch(code):
            raise Invalid("a bay code is 2 to 4 capital letters, like CHI")
        name = one_line(name, 64)
        if not name:
            raise Invalid("a bay needs a name")
        with self.lock:
            self.ensure()
            for folder in self.bay_folders():
                if self.folder_code(folder) == code:
                    raise Invalid(f"bay {code} already exists ({folder.name})")
            folder = self.root / f"{code}-{slug(name)}.bay"
            folder.mkdir(parents=False, exist_ok=False)
            t = now()
            row = {"code": code, "name": name, "product_sku": one_line(product_sku, 32),
                   "port": one_line(port, 12), "producer": one_line(producer), "hands": one_line(hands),
                   "status": pick(status, STATUSES, "active"), "last_code": "", "_order": [],
                   "created": t, "updated": t, "_raw": {}}
            create_exclusive(folder / "bay.yaml", self.bay_text(row))
            order, meta = self.read_index()
            if code not in order:
                self.write_index(order + [code], meta)
            self.touch(code, "", actor.label, actor.focus)
            return self.find_bay(code)

    def set_bay(self, actor: Actor, code: str, **fields: Any) -> dict[str, Any]:
        need_owner(actor, "Changing a bay")
        with self.lock:
            def fn(row: dict[str, Any]) -> None:
                if "status" in fields and fields["status"] is not None:
                    st = pick(fields["status"], STATUSES, "")
                    if not st:
                        raise Invalid(f"status is one of {', '.join(STATUSES)}")
                    row["status"] = st
                for k in ("name", "producer", "hands", "product_sku", "port"):
                    if fields.get(k) is not None:
                        row[k] = one_line(fields[k], 64)
            row = self._update_bay(code, fn)
            self.touch(row["code"], "", actor.label, actor.focus)
            return row

    # ---- tickets ----
    def next_code(self, row: dict[str, Any]) -> str:
        used = [code_to_n(c) for c in [row.get("last_code") or ""] + [t["code"] for t in row["tickets"]]
                + row.get("_trashed", []) if c]
        return n_to_code(max(used, default=0) + 1)

    def file_ticket(self, actor: Actor, bay: str, body: str, kind: str = "IDA", priority: str = "Normal",
                    proof: list[str] | None = None) -> dict[str, Any]:
        body = many_lines(body, MAX_BODY)
        if not body:
            raise Invalid("a ticket needs a body")
        kind = pick(kind, KINDS, "")
        if not kind:
            raise Invalid(f"kind is one of {', '.join(KINDS)}")
        prio = pick(priority, PRIORITIES, "")
        if not prio:
            raise Invalid(f"priority is one of {', '.join(PRIORITIES)}")
        with self.lock:
            row = self.find_bay(bay)
            t = now()
            for _ in range(50):
                code = self.next_code(row)
                # RQP·S: dev (or another builder) files plan slices for Owner; QA, Owner and the auditor
                # file things for dev to answer.
                first = "owner" if actor.role == "agent" and actor.label.lower() != "auditor" else "dev"
                ticket = {"bay": row["code"], "code": code, "kind": kind, "lane": "discussion",
                          "priority": prio, "turn": first, "body": body, "seal": None,
                          "proof": [one_line(p, 400) for p in (proof or []) if one_line(p, 400)][:MAX_PROOF],
                          "added_by": actor.label, "source": one_line(actor.source),
                          "created": t, "updated": t, "thread": []}
                try:
                    create_exclusive(row["_dir"] / f"{code}.ticket", self.ticket_text(ticket))
                    break
                except FileExistsError:
                    row["last_code"] = code  # someone else took it; step past
            else:
                raise Conflict("could not claim a ticket code; try again")

            def fn(r: dict[str, Any]) -> None:
                if code_to_n(code) > code_to_n(r.get("last_code") or ""):
                    r["last_code"] = code
                if code not in r["_order"]:
                    r["_order"] = [c for c in r["_order"]] + [code]
            self._update_bay(row["code"], fn)
            self.touch(row["code"], code, actor.label, actor.focus)
            return self.find_ticket(row["code"], code)[1]

    def _change(self, actor: Actor, bay: str, code: str, fn, expect_etag: str = "",
                bump: bool = True) -> dict[str, Any]:
        with self.lock, store_lock(self.root):
            row, t = self.find_ticket(bay, code)
            fn(t)
            if bump:
                t["updated"] = now()
            self.save_ticket(t, expect_etag)
            self.touch(row["code"], t["code"], actor.label, actor.focus)
            return self.find_ticket(row["code"], t["code"])[1]

    @staticmethod
    def _next_post_code(t: dict[str, Any]) -> str:
        return reply_code(max([code_to_n(r["code"].upper()) - 2 for r in t["thread"]] + [-1]) + 1)

    @staticmethod
    def _check_to(t: dict[str, Any], to: str) -> str:
        to = one_line(to).lower().lstrip("/")
        if not to:
            return ""
        if to == "a" or any(r["code"] == to for r in t["thread"]):
            return to
        raise Invalid(f"{t['ref']} has no post /{to} to reply to")

    def reply(self, actor: Actor, bay: str, code: str, text: str, expect_etag: str = "",
              turn: str = "", to: str = "", kind: str = "reply", shots: list[str] | None = None) -> dict[str, Any]:
        """Append a post. Posts only ever add, so a reply written against an older view is
        still appended on top of whatever landed meanwhile (both writes survive)."""
        text = many_lines(text, MAX_REPLY)
        kind = one_line(kind).lower() or "reply"
        if kind not in ("reply", "progress", "question", "shot"):
            raise Invalid("a post is a reply, progress, question or shot")
        if not text and not shots:
            raise Invalid("a reply needs text")
        want = norm_turn(turn) if turn else ""
        if turn and not want:
            raise Invalid(f"turn is one of {', '.join(TURNS)}")

        def fn(t: dict[str, Any]) -> None:
            if t["sealed"]:
                raise Refused(f"{t['ref']} is sealed; it has to be reopened before anyone replies")
            entry: dict[str, Any] = {"code": self._next_post_code(t), "by": actor.label, "text": text, "at": now()}
            if kind != "reply":
                entry["kind"] = kind
            target = self._check_to(t, to)
            if target:
                entry["to"] = target
            if shots:
                entry["shots"] = list(shots)
            t["thread"].append(entry)
            if kind == "question" and not want and actor.role != "owner":
                t["turn"] = "owner"
            # RQP·S: --turn wins. Otherwise only a Talking ticket changes hands: an agent's note passes it to
            # Owner, hers passes it to dev. QA's note leaves it for QA to set (pass or fail isn't readable).
            if want:
                t["turn"] = want
            elif t["lane"] == "discussion":
                if actor.role == "owner":
                    t["turn"] = "dev"
                elif actor.role == "agent":
                    t["turn"] = "owner"
        return self._change(actor, bay, code, fn, "")

    def set_turn(self, actor: Actor, bay: str, code: str, turn: str, expect_etag: str = "",
                 bump: bool = True) -> dict[str, Any]:
        """Anyone may hand a ticket over (RQP·S). Not a lane move and not a seal."""
        want = norm_turn(turn)
        if not want:
            raise Invalid(f"turn is one of {', '.join(TURNS)}")

        def fn(t: dict[str, Any]) -> None:
            if t["sealed"]:
                raise Refused(f"{t['ref']} is sealed; it has no turn")
            t["turn"] = want
        return self._change(actor, bay, code, fn, expect_etag, bump=bump)

    def edit(self, actor: Actor, bay: str, code: str, body: str | None = None, kind: str | None = None,
             expect_etag: str = "") -> dict[str, Any]:
        def fn(t: dict[str, Any]) -> None:
            own = t["added_by"] and t["added_by"].lower() == actor.label.lower()
            if not (own or actor.may_gate):
                raise Refused(f"{t['ref']} was written by {t['added_by'] or 'someone else'}; "
                              "keep their words (edit only with --owner-asked)")
            if t["sealed"]:
                raise Refused(f"{t['ref']} is sealed; reopen it first")
            if body is not None:
                b = many_lines(body, MAX_BODY)
                if not b:
                    raise Invalid("a ticket needs a body")
                t["body"] = b
            if kind is not None:
                k = pick(kind, KINDS, "")
                if not k:
                    raise Invalid(f"kind is one of {', '.join(KINDS)}")
                t["kind"] = k
        return self._change(actor, bay, code, fn, expect_etag)

    def move_lane(self, actor: Actor, bay: str, code: str, to: str, expect_etag: str = "") -> dict[str, Any]:
        lane = pick(to, LANES, "")
        if not lane:
            raise Invalid(f"lane is one of {', '.join(LANES)}")

        expect_etag = ""  # a lane move is recorded as its own post; apply it to the fresh ticket

        def fn(t: dict[str, Any]) -> None:
            if t["lane"] == lane:
                return
            if not actor.may_gate and not (t["lane"] == "run" and lane == "test"):
                raise Refused(f"agents only move run -> test (shipped). {t['ref']} {t['lane']} -> {lane} "
                              "needs --owner-asked")
            # RQP·S: shipped work goes to QA next. Any other move drops the old turn, so the new lane's own
            # reading applies (test/closed: Owner, run: dev) instead of a stale hand-over.
            t["turn"] = "qa" if (t["lane"] == "run" and lane == "test") else ""
            was = t["lane"]
            t["lane"] = lane
            t["thread"].append({"code": self._next_post_code(t), "by": actor.label, "kind": "lane",
                                "text": f"Moved from {LANE_WORDS.get(was, was)} to {LANE_WORDS.get(lane, lane)}",
                                "at": now(), "lane_from": was, "lane_to": lane})
        return self._change(actor, bay, code, fn, expect_etag)

    def set_priority(self, actor: Actor, bay: str, code: str, level: str, expect_etag: str = "") -> dict[str, Any]:
        need_owner(actor, "Changing priority")
        prio = pick(level, PRIORITIES, "")
        if not prio:
            raise Invalid(f"priority is one of {', '.join(PRIORITIES)}")

        def fn(t: dict[str, Any]) -> None:
            t["priority"] = prio
        return self._change(actor, bay, code, fn, expect_etag)

    def seal(self, actor: Actor, bay: str, code: str, note: str = "AGREED", expect_etag: str = "",
             close: bool = False) -> dict[str, Any]:
        """Done = sealed. A sealed ticket leaves Your turn and every lane list; reopen undoes it.
        close=True also puts it in the closed lane in the same write (the UI's lane-menu seal)."""
        qa_seal = actor.qa_confirmed and not actor.may_gate
        if not qa_seal:
            need_owner(actor, "Sealing a ticket")

        def fn(t: dict[str, Any]) -> None:
            if t["sealed"]:
                raise Invalid(f"{t['ref']} is already sealed")
            if qa_seal:
                t["seal"] = {"by": "QA", "at": now(), "note": "QA confirmed"}
            else:
                t["seal"] = {"by": actor.label if actor.owner else f"{actor.label} (owner asked)",
                             "at": now(), "note": one_line(note, 32).upper() or "AGREED"}
            if close:
                t["lane"] = "closed"
        return self._change(actor, bay, code, fn, expect_etag)

    def reopen(self, actor: Actor, bay: str, code: str, expect_etag: str = "") -> dict[str, Any]:
        need_owner(actor, "Reopening a sealed ticket")

        def fn(t: dict[str, Any]) -> None:
            if not t["sealed"]:
                raise Invalid(f"{t['ref']} is not sealed")
            t["seal"] = None
        return self._change(actor, bay, code, fn, expect_etag)

    def trash(self, actor: Actor, bay: str, code: str, expect_etag: str = "") -> dict[str, Any]:
        need_owner(actor, "Trashing a ticket")
        with self.lock, store_lock(self.root):
            row, t = self.find_ticket(bay, code)
            if expect_etag and expect_etag != t["etag"]:
                raise Conflict(f"{t['ref']} changed since you opened it")
            if sig_of(t["_path"]) != t["_sig"]:
                raise Conflict(f"{t['ref']} changed since it was read")
            dest = row["_dir"] / "_trash" / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(str(t["_path"]), str(dest / t["_path"].name))
            code_ = t["code"]

            def fn(r: dict[str, Any]) -> None:
                r["_order"] = [c for c in r["_order"] if c != code_]
                if not r.get("last_code") or code_to_n(code_) > code_to_n(r["last_code"]):
                    r["last_code"] = code_
            self._update_bay(row["code"], fn)
            self.touch(row["code"], "", actor.label, actor.focus)
            return {"ref": t["ref"], "trashed_to": str(dest / t["_path"].name)}

    # ---- derived reads ----
    @staticmethod
    def public_ticket(t: dict[str, Any], full: bool = True) -> dict[str, Any]:
        out = {k: v for k, v in t.items() if not k.startswith("_")}
        out["replies"] = sum(1 for r in t.get("thread") or [] if r.get("kind") != "lane")
        out["turn_now"] = turn_of(t)
        out["last_by"] = (t["thread"][-1]["by"] if t.get("thread") else t.get("added_by")) or ""
        if not full:
            out.pop("thread", None)
            out.pop("body", None)
        return out

    @staticmethod
    def public_bay(row: dict[str, Any], full: bool = False) -> dict[str, Any]:
        open_t = [t for t in row["tickets"] if not t["sealed"]]
        counts = {lane: sum(1 for t in open_t if t["lane"] == lane) for lane in LANES}
        turns = {n: sum(1 for t in open_t if turn_of(t) == n) for n in TURNS}
        out = {k: v for k, v in row.items() if not k.startswith("_") and k != "tickets"}
        out.update(counts=counts, turns=turns, open=len(open_t), sealed=len(row["tickets"]) - len(open_t),
                   total=len(row["tickets"]), shelf="front" if row["status"] in FRONT_SHELF else "back",
                   etag=etag_of(row.get("_sig")))
        if full:
            out["tickets"] = [Store.public_ticket(t, full=False) for t in row["tickets"]]
        return out

    @staticmethod
    def _rank(t: dict[str, Any]) -> tuple:
        return (PRIORITY_RANK.get(t["priority"], 9), -t["updated"], t["ref"])

    def desk(self) -> dict[str, Any]:
        rows, warnings = self.load_all()
        your, agent, talking, paused = [], [], [], 0
        for row in rows:
            if row["status"] not in FRONT_SHELF:
                continue
            for t in row["tickets"]:
                if t["sealed"]:
                    continue
                item = self.public_ticket(t, full=False) | {"bay_name": row["name"]}
                # RQP·S: Your turn is whatever is Owner's move now, in any lane. Built work waiting on QA
                # or dev sits with the agents instead, with its turn pill.
                if item["turn_now"] == "owner":
                    item["why"] = {"test": "check it", "closed": "seal it"}.get(t["lane"], "your move")
                    your.append(item)
                elif t["lane"] in ("run", "test", "closed"):
                    agent.append(item)
                elif t["lane"] == "discussion":
                    talking.append(item)
                else:
                    paused += 1
        for lst in (your, agent, talking):
            lst.sort(key=lambda i: (PRIORITY_RANK.get(i["priority"], 9), -i["updated"], i["ref"]))
        return {
            "ok": True, "sku": SKU, "rev": self.read_view()["rev"],
            "tiles": {"your_turn": your, "agents_turn": agent, "talking": talking, "paused": paused},
            "bays": [self.public_bay(r) for r in rows],
            "warnings": warnings,
        }

    def inbox(self, lane: str = "", bay: str = "", turn: str = "") -> dict[str, Any]:
        rows, warnings = self.load_all()
        want = pick(lane, LANES, "") if lane else ""
        who = norm_turn(turn) if turn else ""
        if turn and not who:
            raise Invalid(f"turn is one of {', '.join(TURNS)}")
        out: dict[str, list[dict[str, Any]]] = {L: [] for L in LANES}
        for row in rows:
            if bay and row["code"] != bay.upper():
                continue
            for t in row["tickets"]:
                if t["sealed"] or (want and t["lane"] != want) or (who and turn_of(t) != who):
                    continue
                out[t["lane"]].append(self.public_ticket(t, full=False) | {"bay_name": row["name"]})
        for L in out:
            out[L].sort(key=lambda i: (PRIORITY_RANK.get(i["priority"], 9), -i["updated"], i["ref"]))
        return {"ok": True, "lanes": out, "law": LANE_LAW, "warnings": warnings}

    def find(self, query: str, bay: str = "", limit: int = 12) -> list[dict[str, Any]]:
        words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if w]
        if not words:
            return []
        rows, _ = self.load_all()
        hits = []
        for row in rows:
            if bay and row["code"] != bay.upper():
                continue
            for t in row["tickets"]:
                hay = " ".join([t["ref"], t["kind"], t["body"]] + [r["text"] for r in t["thread"]]).lower()
                score = sum(hay.count(w) + (3 if w in t["headline"].lower() else 0) for w in words)
                if all(w in hay for w in words):
                    score += 10
                if score:
                    hits.append((score, t))
        hits.sort(key=lambda h: (-h[0], h[1]["ref"]))
        return [self.public_ticket(t, full=False) | {"score": s} for s, t in hits[:limit]]


    # ---- v0.2 threads: screenshots, feed, unread ----

    def media_dir(self, row: dict[str, Any], code: str) -> Path:
        return row["_dir"] / "_media" / code

    def _store_shot(self, row: dict[str, Any], code: str, data: bytes) -> str:
        if not data:
            raise Invalid("the screenshot file is empty")
        if len(data) > MAX_SHOT:
            raise Invalid("a screenshot can be up to 8 MB")
        ext = sniff_image(data)
        if not ext:
            raise Invalid("a screenshot must be a PNG, JPEG, GIF or WebP image")
        name = hashlib.sha256(data).hexdigest()[:16] + "." + ext
        folder = self.media_dir(row, code)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        if not path.exists():
            write_atomic(path, "")  # placeholder replaced below with raw bytes
            tmp = _write_tmp(path, "", "\n")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        return name

    def attach(self, actor: Actor, bay: str, code: str, data: bytes, text: str = "", to: str = "",
               on: str = "") -> dict[str, Any]:
        """Put a screenshot on the thread. on='a' adds it to the first post (the request);
        otherwise it becomes a new post, optionally answering post 'to'."""
        text = many_lines(text, MAX_REPLY)
        on = one_line(on).lower().lstrip("/")
        with self.lock, store_lock(self.root):
            row, t = self.find_ticket(bay, code)
            if t["sealed"]:
                raise Refused(f"{t['ref']} is sealed; it has to be reopened before anyone posts")
            if on and on != "a":
                raise Invalid("on can only be 'a' (the first post); use --to to answer another post")
            if not on:
                self._check_to(t, to)
            name = self._store_shot(row, t["code"], data)
            if on == "a":
                shots = list(t.get("first_shots") or [])
                if name not in shots:
                    shots.append(name)
                t["first_shots"] = shots
            else:
                entry: dict[str, Any] = {"code": self._next_post_code(t), "by": actor.label,
                                         "text": text or "Screenshot", "at": now(), "kind": "shot",
                                         "shots": [name]}
                target = self._check_to(t, to)
                if target:
                    entry["to"] = target
                t["thread"].append(entry)
            t["updated"] = now()
            self.save_ticket(t, "")
            self.touch(row["code"], t["code"], actor.label, actor.focus)
            return self.find_ticket(row["code"], t["code"])[1]

    def shot_path(self, bay: str, code: str, name: str) -> tuple[Path, str]:
        name = one_line(name).lower()
        if not SHOT_NAME_RE.fullmatch(name):
            raise NotFound("no such screenshot")
        row, t = self.find_ticket(bay, code)
        path = self.media_dir(row, t["code"]) / name
        if not path.is_file():
            raise NotFound("no such screenshot")
        return path, SHOT_EXT[name.rsplit(".", 1)[1]]

    @staticmethod
    def posts_of(t: dict[str, Any], bay_name: str = "") -> list[dict[str, Any]]:
        """The thread as posts: /a is the request, then every post in order."""
        base = {"bay": t["bay"], "bay_name": bay_name, "ticket": t["code"], "ref": t["ref"],
                "headline": t["headline"], "lane": t["lane"], "kind_ticket": t["kind"], "sealed": t["sealed"]}
        first = dict(base, post="a", by=t.get("added_by") or "?", text=t.get("body") or "", at=t.get("created") or 0,
                     kind="request", shots=list(t.get("first_shots") or []))
        out = [first]
        for r in t.get("thread") or []:
            out.append(dict(base, post=r["code"], by=r["by"], text=r["text"], at=r["at"],
                            kind=r.get("kind") or "reply", to=r.get("to") or "", shots=list(r.get("shots") or []),
                            **({"lane_from": r.get("lane_from"), "lane_to": r.get("lane_to")} if r.get("kind") == "lane" else {})))
        return out

    def feed(self, limit: int = 60, bay: str = "") -> dict[str, Any]:
        rows, warnings = self.load_all()
        posts: list[dict[str, Any]] = []
        for row in rows:
            if bay and row["code"] != bay.upper():
                continue
            for t in row["tickets"]:
                posts.extend(self.posts_of(t, row["name"]))
        posts.sort(key=lambda p: (-p["at"], p["ref"], -code_to_n(p["post"].upper())))
        return {"ok": True, "posts": posts[:max(1, min(limit, 300))], "warnings": warnings, "rev": self.read_view()["rev"]}

    # ---- unread replies, per agent ----

    def _reads_path(self) -> Path:
        return self.root / READS_FILE

    def _read_reads(self) -> dict[str, Any]:
        try:
            return parse_yaml(read_file(self._reads_path())[0]) if self._reads_path().is_file() else {}
        except Exception:  # noqa: BLE001 - a broken reads file only means "nothing acknowledged yet"
            return {}

    @staticmethod
    def _reader(who: str) -> str:
        return one_line(who).lower() or "agent"

    def _shown_path(self) -> Path:
        return self.root / "shown.yaml"

    def _read_shown(self) -> dict[str, Any]:
        try:
            path = self._shown_path()
            return parse_yaml(read_file(path)[0]) if path.is_file() else {}
        except Exception:  # noqa: BLE001 - missing delivery record means nothing was shown
            return {}

    @staticmethod
    def _acknowledged(posts: list[dict[str, Any]], mark: Any) -> set[str]:
        if isinstance(mark, dict):
            values = mark.get("posts")
            return {v for v in values if isinstance(v, str)} if isinstance(values, list) else set()
        if mark is None:
            return set()
        # Earlier 0.2.0 builds kept a time in seconds. Posts from that same second
        # may never have been seen, so show them again rather than lose them.
        stamp = to_epoch(mark)
        if stamp <= 0:
            return set()
        return {p["post"] for p in posts if 0 < p["at"] < stamp}

    def unread(self, who: str, bay: str = "", remember: bool = False) -> dict[str, Any]:
        """Posts by someone other than this agent that it has not acknowledged on that ticket."""
        me = self._reader(who)
        seen = self._read_reads().get(me) or {}
        rows, _ = self.load_all()
        items = []
        for row in rows:
            if bay and row["code"] != bay.upper():
                continue
            for t in row["tickets"]:
                posts = self.posts_of(t, row["name"])
                done = self._acknowledged(posts, seen.get(t["ref"]) if isinstance(seen, dict) else None)
                fresh = [p for p in posts
                         if p["post"] not in done and p["by"].lower() != me and p["kind"] != "lane"]
                if fresh:
                    items.append({"ref": t["ref"], "headline": t["headline"], "lane": t["lane"],
                                  "turn_now": turn_of(t), "sealed": t["sealed"], "posts": fresh,
                                  "ack_posts": ",".join(p["post"] for p in fresh)})
        items.sort(key=lambda i: -max(p["at"] for p in i["posts"]))
        if remember and items:
            self.remember_shown(me, {i["ref"]: [p["post"] for p in i["posts"]] for i in items})
        return {"ok": True, "for": me, "tickets": items, "count": sum(len(i["posts"]) for i in items)}

    def remember_shown(self, who: str, delivered: dict[str, list[str]]) -> None:
        """Remember which full posts a reader was shown. This never marks anything as read."""
        me = self._reader(who)
        with self.lock, store_lock(self.root):
            data = {k: dict(v) for k, v in self._read_shown().items() if isinstance(v, dict)}
            mine = dict(data.get(me) or {})
            reads = self._read_reads().get(me) or {}
            changed = False
            for ref, codes in delivered.items():
                old = mine.get(ref) if isinstance(mine.get(ref), list) else []
                mark = reads.get(ref) if isinstance(reads, dict) else None
                already = set(mark.get("posts") or []) if isinstance(mark, dict) and isinstance(mark.get("posts"), list) else set()
                merged = list(dict.fromkeys(c for c in list(old) + list(codes)
                                            if isinstance(c, str) and c not in already))
                if list(old) != merged:
                    if merged:
                        mine[ref] = [_Q(c) for c in merged]
                    else:
                        mine.pop(ref, None)
                    changed = True
            if changed:
                data[me] = mine
                write_atomic(self._shown_path(), dump(data))

    def ack(self, who: str, bay: str, code: str, posts: Any = None, explicit: bool = True) -> dict[str, Any]:
        """Acknowledge exact post codes, or (explicit=False) only posts this reader was shown."""
        me = self._reader(who)
        with self.lock, store_lock(self.root):
            row, t = self.find_ticket(bay, code)
            all_posts = self.posts_of(t)
            existing = {p["post"] for p in all_posts}
            data = self._read_reads()
            agents = {k: v for k, v in data.items() if isinstance(v, dict)}
            mine = dict(agents.get(me) or {})
            previous = self._acknowledged(all_posts, mine.get(t["ref"]))
            shown = self._read_shown()
            shown_me = shown.get(me) if isinstance(shown.get(me), dict) else {}
            delivered = shown_me.get(t["ref"]) if isinstance(shown_me.get(t["ref"]), list) else []

            if not explicit:
                wanted = [c for c in delivered if isinstance(c, str) and c in existing and c not in previous]
            else:
                if posts is None:
                    raise Invalid("ack needs the post codes that were read; use ack REF --posts a,b with ack_posts from unread")
                values = posts if isinstance(posts, list) else [posts]
                wanted = []
                for value in values:
                    if not isinstance(value, str):
                        raise Invalid("posts must be a list of post codes, like a,b,c")
                    for part in re.split(r"[,\s]+", value.strip()):
                        if not part:
                            continue
                        c = (part[1:] if part.startswith("/") else part).lower()
                        if c not in existing:
                            raise Invalid(f"{t['ref']} has no post /{c} to acknowledge; nothing was acknowledged")
                        if c not in wanted:
                            wanted.append(c)
                if not wanted:
                    raise Invalid("ack needs at least one post code, like --posts a,b")

            done = previous | set(wanted)
            remaining = [p["post"] for p in all_posts
                         if p["post"] not in done and p["by"].lower() != me and p["kind"] != "lane"]
            if not wanted and remaining:
                raise Invalid(f"no posts on {t['ref']} have been shown to {me} since its last acknowledgement; "
                              "run unread or ticket show first, or pass --posts; nothing was acknowledged")
            if wanted:
                ordered = [p["post"] for p in all_posts if p["post"] in done]
                ordered += sorted(c for c in done if c not in existing)
                mine[t["ref"]] = {"posts": [_Q(c) for c in ordered]}
                agents[me] = mine
                write_atomic(self._reads_path(), dump(agents))
                left = [c for c in delivered if c not in done]
                if list(delivered) != left:
                    shown_me = dict(shown_me)
                    if left:
                        shown_me[t["ref"]] = [_Q(c) for c in left]
                    else:
                        shown_me.pop(t["ref"], None)
                    shown = dict(shown)
                    shown[me] = shown_me
                    try:
                        write_atomic(self._shown_path(), dump(shown))
                    except OSError:
                        pass  # reads.yaml is authoritative; leftover delivery marks are already read
        return {"ok": True, "for": me, "ref": t["ref"], "posts": wanted, "remaining": remaining}



LANE_LAW = {
    "discussion": "talk it through: agents reply, nobody builds yet",
    "paused": "on hold: no build, no reply needed",
    "run": "agent's turn: build it, then move it to test",
    "test": "Owner's turn: she checks it",
    "closed": "done for the agent: waiting on Owner's seal",
}


# ---------- where the data lives ----------

def find_mypi_yaml(start: Path) -> Path | None:
    for p in (start, *start.parents):
        cand = p / "mypi.yaml"
        if cand.is_file():
            return cand
    return None


def data_root(sku: str = SKU, start: Path | None = None) -> Path:
    """REPREQ_STORE, else <mypi root>/data/<sku>. Same shape as the planned shared
    rom_data(sku) helper (on top of .mypi/libs/cabs/find.py shared_root()); swap to it
    when that helper exists. Never falls back to a folder inside the rom."""
    env = os.environ.get("REPREQ_STORE", "").strip()
    if env:
        return Path(os.path.expandvars(os.path.expanduser(env))).resolve()
    env_root = os.environ.get("MYPI_ROOT", "").strip()
    if env_root:
        return Path(os.path.expandvars(os.path.expanduser(env_root))).resolve() / "data" / sku
    env_rw = os.environ.get("ROSEWOOD_APP_DATA_DIR", "").strip()
    if env_rw:
        return Path(os.path.expandvars(os.path.expanduser(env_rw))).resolve() / "bugBAY"
    cfg = find_mypi_yaml((start or Path(__file__)).resolve().parent)
    if cfg is None:
        raise FileNotFoundError("mypi.yaml not found above the rom; set REPREQ_STORE or MYPI_ROOT")
    raw = ""
    for line in cfg.read_text(encoding="utf-8-sig").splitlines():
        s = line.split("#", 1)[0].strip()
        if s.startswith("root:"):
            raw = s.split(":", 1)[1].strip().strip("'\"")
    if not raw:
        raise FileNotFoundError(f"{cfg} has no root:")
    root = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not root.is_absolute():
        root = cfg.parent / root
    return root.resolve() / "data" / sku
