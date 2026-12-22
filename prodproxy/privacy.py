"""Keep personal and secret production data away from the agent, and give it synthetic stand-ins so the work still finishes.

Everything prodproxy reads from production goes through here before it is stored, written into CONTEXT.md, returned by a
tool, or handed to a replay script. Each field is put in a class by its name and its value:

  safe        timings, sizes, counts, status codes, levels, routes, service and operation names, heap and CPU figures,
              trace and span ids: kept as they are
  identifier  user, customer, account, session and device ids, and long numbers or UUIDs in URL paths: replaced
  contact     email addresses and phone numbers: replaced
  person      names, addresses, birth dates: replaced
  network     client IP addresses: replaced
  payment     card numbers and bank accounts: replaced with test values
  secret      passwords, tokens, API keys, cookies, authorization headers: dropped, never synthesized

Replacements are synthetic and consistent: the same real value always gets the same stand-in, in traces, logs, request
logs and replays alike, so a user who appears in a failing trace is the same (fake) user in the log line and in the
replayed request. Stand-ins keep the shape the code expects (a UUID stays a UUID, a 7-digit id stays 7 digits, an email
stays an email on example.test). They come from a keyed hash: the key lives in .prodproxy/privacy.key, which is never
committed, never shown to the agent, and makes stand-ins impossible to reverse without it.

Free text (log messages, bodies, comments) is scanned for the shapes above; a name written in a sentence can't be found
that way, so free-text fields a project knows hold names should be listed under privacy.drop or reviewed (privacy.review).

The ledger records what was changed (class, field, how many), never the values. It is what the review shows.

Settings (answers file, privacy section): mode (synthesize, the default; mask: replace with <class> tokens; off: keep
production values, recorded loudly), review (show the developer what the agent will see before it sees it), keep
(field names to treat as safe), sensitive (field names to treat as identifiers), drop (field names to remove).
A source marked `synthetic: true` (an otel-attach demo driven by its own load generator, or staging seeded with fake
data) holds no production data: it is not changed and needs no review.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import uuid
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit

CLASSES = ("safe", "identifier", "contact", "person", "network", "payment", "secret")

# --- field names -------------------------------------------------------------------------------------------------
# A field name is split into words (user_id, userId, user.id, X-User-Id -> user id); the rules match those words.
_SECRET = {"password", "passwd", "pwd", "secret", "token", "apikey", "authorization", "auth", "cookie", "credential",
           "credentials", "bearer", "otp", "pin", "cvv", "cvc", "ssn", "passport", "privatekey", "signature", "jwt"}
_CONTACT = {"email", "mail", "phone", "mobile", "msisdn", "tel", "telephone", "fax"}
_PERSON = {"firstname", "lastname", "fullname", "surname", "givenname", "address", "street", "postcode", "zip",
           "zipcode", "postal", "dob", "birthdate", "birthday", "birth"}
_IDENTITY_NOUNS = {"user", "customer", "account", "member", "enduser", "client", "patient", "employee", "buyer",
                   "seller", "subscriber", "session", "device", "visitor", "person", "profile", "owner", "tenant"}
_ID_WORDS = {"id", "ids", "uid", "uuid", "guid", "key", "name", "login", "username", "handle", "number", "no"}
_NETWORK = {"ip", "ips", "ipaddress", "remoteaddr", "forwardedfor", "xforwardedfor", "realip", "clientip", "peerip"}
_PAYMENT = {"card", "pan", "iban", "cardnumber", "creditcard", "accountnumber", "routing", "bic", "swift"}
_SAFE = {"ts", "time", "timestamp", "date", "duration", "latency", "elapsed", "ms", "status", "code", "method", "level",
         "severity", "route", "service", "operation", "span", "trace", "traceid", "spanid", "parentid", "size", "bytes",
         "count", "total", "rss", "heap", "cpu", "mem", "memory", "gc", "version", "kind", "type", "template", "event",
         "host", "hostname", "pod", "node", "region", "zone", "env", "environment", "instance", "dependency", "source",
         "rps", "rate", "p50", "p95", "p99", "max", "min", "mean", "error", "errors", "retries", "attempt", "port",
         "protocol", "scheme", "lang", "runtime", "pid", "thread", "logger", "file", "line", "function", "module"}
_FREE_TEXT = {"message", "msg", "body", "text", "comment", "description", "note", "notes", "content", "payload",
              "query", "statement", "url", "path", "target", "uri", "referer", "referrer", "useragent", "agent", "detail"}


def words(name: str) -> list[str]:
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    return [w for w in re.split(r"[^A-Za-z0-9]+", name.lower()) if w]


def field_class(name: str, keep=(), sensitive=(), drop=()) -> str | None:
    """The class a field's name puts it in, 'drop', 'free_text', or None (decide by value)."""
    n = str(name)
    if n in drop:
        return "drop"
    if n in keep:
        return "safe"
    if n in sensitive:
        return "identifier"
    w = words(n)
    joined = "".join(w)
    if not w:
        return None
    if set(w) & _SECRET or joined in _SECRET or any(joined.endswith(s) for s in ("token", "secret", "password", "apikey")):
        return "secret"
    if set(w) & _CONTACT or joined in _CONTACT:
        return "contact"
    if joined in _NETWORK or set(w) & {"ip", "ipaddress"} or (w[-1] in {"address", "addr"} and set(w) & {"client", "peer", "remote", "source", "src"}):
        return "network"
    if joined in _PERSON or set(w) & _PERSON or (set(w) & _IDENTITY_NOUNS and set(w) & {"name", "firstname", "lastname"}):
        return "person"
    if joined in _PAYMENT or set(w) & {"iban", "pan", "card"}:
        return "payment"
    if set(w) & _IDENTITY_NOUNS and (set(w) & _ID_WORDS or len(w) == 1):
        return "identifier"
    if joined in {"traceid", "spanid", "parentspanid", "parentid"} or w[-1] in {"traceid", "spanid"} or (
            len(w) >= 2 and w[-2] in {"trace", "span"} and w[-1] == "id"):
        return "safe"
    if set(w) & _FREE_TEXT:
        return "free_text"
    if set(w) <= _SAFE or w[-1] in _SAFE:
        return "safe"
    return None


# --- values ------------------------------------------------------------------------------------------------------
# Each pattern finds one kind of value inside a string. Order matters: secrets and specific shapes first.
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")   # JSON web tokens
_BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{12,}")           # Authorization header values
_KEYLIKE = re.compile(r"\b(?:sk|pk|rk|ghp|gho|xox[abp]|AKIA|AIza)[A-Za-z0-9_-]{12,}\b")   # well-known API key prefixes
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")  # email addresses
_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")  # UUIDs
_CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")                                            # 13-19 digit runs, checked with Luhn
_IPV4 = re.compile(r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b")  # IPv4 addresses
_PATH_ID = re.compile(r"(?<=/)\d{4,}(?=/|$|\?|#)")                                          # long numbers as URL path segments


def luhn(digits: str) -> bool:
    d = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    s = 0
    for i, x in enumerate(reversed(d)):
        if i % 2:
            x *= 2
            x -= 9 if x > 9 else 0
        s += x
    return s % 10 == 0


class Privacy:
    def __init__(self, config: dict | None = None, key_path: Path | None = None, key: bytes | None = None):
        c = config or {}
        self.mode = c.get("mode", "synthesize")
        if self.mode not in ("synthesize", "mask", "off"):
            raise ValueError(f"privacy.mode must be synthesize, mask or off, not {self.mode!r}")
        self.review = bool(c.get("review", False))
        self.keep, self.sensitive, self.drop = set(c.get("keep") or []), set(c.get("sensitive") or []), set(c.get("drop") or [])
        self.key = key or self._key(key_path)
        # ledger[(where, field)][class] = count; examples[class] = [synthetic stand-ins] (never the real values)
        self.ledger: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.examples: dict[str, list[str]] = defaultdict(list)

    @staticmethod
    def _key(path: Path | None) -> bytes:
        if path is None:
            return secrets.token_bytes(32)
        if path.exists():
            return bytes.fromhex(path.read_text().strip())
        path.parent.mkdir(parents=True, exist_ok=True)
        k = secrets.token_bytes(32)
        path.write_text(k.hex() + "\n")
        os.chmod(path, 0o600)
        return k

    # --- stand-ins ---
    def _h(self, cls: str, value: str) -> bytes:
        return hmac.new(self.key, f"{cls}\0{value}".encode(), hashlib.sha256).digest()

    def _note(self, where: str, field: str, cls: str, stand_in: str) -> str:
        self.ledger[(where, field)][cls] += 1
        ex = self.examples[cls]
        if len(ex) < 3 and stand_in not in ex:
            ex.append(stand_in)
        return stand_in

    def stand_in(self, cls: str, value: str) -> str:
        """A synthetic value of the same shape, the same for the same input (mode synthesize), or a <class> token."""
        if cls == "secret":
            return "<secret>"
        if self.mode == "mask":
            return f"<{cls}>"
        h = self._h(cls, value)
        n = int.from_bytes(h[:8], "big")
        if _UUID.fullmatch(value):
            return str(uuid.UUID(bytes=h[:16], version=4))
        if cls == "contact" and "@" in value:
            return f"user-{h[:4].hex()}@example.test"
        if cls == "contact":
            return f"+1-555-01{n % 100:02d}-{n % 10000:04d}"
        if cls == "network":
            try:
                if ipaddress.ip_address(value).version == 6:
                    return f"2001:db8::{n % 65536:x}"
            except ValueError:
                pass
            return f"198.51.100.{n % 254 + 1}" if n % 2 else f"203.0.113.{n % 254 + 1}"  # documentation ranges
        if cls == "payment":
            return "4111 1111 1111 1111" if " " in value else "4111111111111111"
        if cls == "person":
            first = ("Alex", "Sam", "Jordan", "Riley", "Casey", "Morgan", "Taylor", "Jamie")[n % 8]
            last = ("Doe", "Roe", "Poe", "Moe", "Lane", "Hill", "Vale", "Reed")[(n >> 8) % 8]
            return first if " " not in value.strip() else f"{first} {last}"
        # identifiers and anything else: the same shape, character by character
        out, i = [], 0
        for ch in value:
            b = h[i % len(h)]
            i += 1
            if ch.isdigit():
                out.append(str((b % 9) + 1) if not out or not any(c.isalnum() for c in out) else str(b % 10))
            elif ch.isalpha():
                base = "a" if ch.islower() else "A"
                out.append(chr(ord(base) + b % 26))
            else:
                out.append(ch)
        return "".join(out)

    # --- text ---
    def text(self, s: str, where: str, field: str = "text") -> str:
        """Find personal and secret shapes inside a string and replace them."""
        if self.mode == "off" or not s:
            return s
        s = _JWT.sub(lambda m: self._note(where, field, "secret", "<secret>"), s)
        s = _BEARER.sub(lambda m: m.group(1) + " " + self._note(where, field, "secret", "<secret>"), s)
        s = _KEYLIKE.sub(lambda m: self._note(where, field, "secret", "<secret>"), s)
        s = _EMAIL.sub(lambda m: self._note(where, field, "contact", self.stand_in("contact", m.group(0))), s)
        s = _CARD.sub(lambda m: self._note(where, field, "payment", self.stand_in("payment", m.group(0)))
                      if luhn(m.group(0)) else m.group(0), s)
        s = _IPV4.sub(lambda m: self._note(where, field, "network", self.stand_in("network", m.group(0)))
                      if not _private_or_local(m.group(0)) else m.group(0), s)
        return s

    def url(self, s: str, where: str, field: str = "url") -> str:
        """A URL or path: ids in path segments and personal query values are replaced; the route's shape is kept."""
        if self.mode == "off" or not s:
            return s
        try:
            parts = urlsplit(s)
        except ValueError:
            return self.text(s, where, field)
        path = _UUID.sub(lambda m: self._note(where, field, "identifier", self.stand_in("identifier", m.group(0))), parts.path)
        path = _PATH_ID.sub(lambda m: self._note(where, field, "identifier", self.stand_in("identifier", m.group(0))), path)
        path = self.text(path, where, field)
        q = []
        for k, v in parse_qsl(parts.query, keep_blank_values=True):
            v2 = self.value(k, v, f"{where}?", None)
            if v2 is _DROP:
                continue
            q.append(f"{quote(k)}={quote(str(v2), safe='@:<>')}")
        return urlunsplit((parts.scheme, parts.netloc, path, "&".join(q), parts.fragment))

    # --- structured data ---
    def value(self, name: str, v, where: str, cls: str | None = "auto", label: str | None = None):
        """One field's value, by its name and content. Returns _DROP when the field must be removed. label: the
        (already safe) name the ledger records the field under; a raw key such as a URL never reaches the ledger."""
        if self.mode == "off":
            return v
        cls = field_class(name, self.keep, self.sensitive, self.drop) if cls == "auto" or cls is None else cls
        name = label if label is not None else name
        if cls == "drop":
            self.ledger[(where, str(name))]["dropped"] += 1
            return _DROP
        if isinstance(v, (dict, list)):
            return self.walk(v, f"{where}.{name}")
        if v is None or isinstance(v, bool):
            return v
        if cls == "safe":
            return self.url(v, where, name) if isinstance(v, str) and v.startswith("/") else v
        if cls == "secret":
            return self._note(where, str(name), "secret", "<secret>")
        if cls in ("identifier", "contact", "person", "network", "payment"):
            if isinstance(v, (int, float)):
                s = self.stand_in(cls, str(int(v)))
                out = int(s) if s.isdigit() and isinstance(v, int) else s
                self._note(where, str(name), cls, str(out))
                return out
            return self._note(where, str(name), cls, self.stand_in(cls, str(v)))
        if isinstance(v, str):
            if cls == "free_text" and (v.startswith("/") or "://" in v):
                return self.url(v, where, str(name))
            return self.text(v, where, str(name))
        return v

    def walk(self, obj, where: str = "signal"):
        """Every string and every named field in a JSON-like structure."""
        if self.mode == "off":
            return obj
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                # keys can be data too: {"/orders/1234567": 3} counts by raw path
                k2 = (self.url(k, where, "key") if k.startswith("/") else self.text(k, where, "key")) if isinstance(k, str) else k
                v2 = self.value(k, v, where, label=k2 if k2 != k or (isinstance(k, str) and k.startswith("/")) else None)
                if v2 is _DROP:
                    continue
                if k2 in out and isinstance(out[k2], (int, float)) and isinstance(v2, (int, float)):
                    out[k2] += v2
                else:
                    out[k2] = v2
            return out
        if isinstance(obj, list):
            return [self.walk(x, where) if isinstance(x, (dict, list)) else
                    (self.text(x, where, "item") if isinstance(x, str) else x) for x in obj]
        if isinstance(obj, str):
            return self.text(obj, where)
        return obj

    # --- files handed to replay scripts ---
    def copy_file(self, src: Path, dst: Path, where: str | None = None) -> Path:
        """A synthesized copy of a production file: JSON lines field by field, other text line by line."""
        dst.parent.mkdir(parents=True, exist_ok=True)
        where = where or src.name
        with src.open(errors="replace") as fi, dst.open("w") as fo:
            for line in fi:
                raw = line.rstrip("\n")
                try:
                    obj = json.loads(raw)
                except ValueError:
                    fo.write(self.text(raw, where, "line") + "\n")
                    continue
                fo.write(json.dumps(self.walk(obj, where) if isinstance(obj, (dict, list)) else obj) + "\n")
        os.chmod(dst, 0o600)
        return dst

    # --- what changed ---
    def report(self) -> dict:
        """The ledger, for CONTEXT.md and the review: fields and classes with counts, synthetic examples only."""
        fields = defaultdict(lambda: defaultdict(int))
        totals = defaultdict(int)
        for (where, field), by in self.ledger.items():
            for cls, n in by.items():
                fields[f"{where}: {field}"][cls] += n
                totals[cls] += n
        return {"mode": self.mode, "replaced": dict(totals),
                "fields": {k: dict(v) for k, v in sorted(fields.items(), key=lambda kv: -sum(kv[1].values()))[:60]},
                "synthetic_examples": {k: v for k, v in self.examples.items() if k != "secret"}}


class _Drop:
    def __repr__(self):
        return "<dropped>"


_DROP = _Drop()


def _private_or_local(ip: str) -> bool:
    """Private, loopback and documentation addresses aren't personal: keep them (they name infrastructure)."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a.is_reserved or a.is_link_local or str(a).startswith(("198.51.100.", "203.0.113.", "192.0.2."))


def key_path(out: Path) -> Path:
    """The project's privacy key: .prodproxy/privacy.key, whether out is .prodproxy itself or a folder inside it."""
    out = Path(out).resolve()
    return (out.parent if out.parent.name == ".prodproxy" else out) / "privacy.key"


def for_project(answers: dict, out: Path) -> Privacy:
    """The project's privacy settings, with its key (created on first use, never committed)."""
    return Privacy(answers.get("privacy") or {}, key_path=key_path(out))


def is_synthetic(source: dict | None) -> bool:
    return bool((source or {}).get("synthetic"))


# --- production files and the replay ---------------------------------------------------------------------------
def production_files(answers: dict) -> dict[str, dict]:
    """Every production file the answers file names, with the source it belongs to: {path: source config}."""
    out: dict[str, dict] = {}
    for sec in ("logs", "app_logs"):
        cfg = answers.get(sec) or {}
        if cfg.get("mode") == "file":
            for k in ("path", "events"):
                if cfg.get(k):
                    out[str(cfg[k])] = cfg
    for d in answers.get("dependency_events") or []:
        if d.get("path"):
            out[str(d["path"])] = d
    return out


class Scrubbed:
    """A Store whose findings pass through the privacy layer first; everything else goes straight through."""

    def __init__(self, store, priv: Privacy):
        self._s, self._p = store, priv

    def finding(self, kind: str, key: str, value) -> None:
        self._s.finding(kind, key, self._p.walk(value, f"{kind}.{key}"))

    def __getattr__(self, name):
        return getattr(self._s, name)


def sink(store, priv: Privacy | None, source: dict | None):
    """Where a source's findings go: through the privacy layer, unless the source is synthetic or privacy is off."""
    if priv is None or priv.mode == "off" or is_synthetic(source):
        return store
    return Scrubbed(store, priv)


def sanitized_copy(priv: Privacy, src: Path, out: Path) -> Path:
    """A synthesized copy of a production file under out/sanitized/, rebuilt when the original changes."""
    src = Path(src)
    dst = Path(out) / "sanitized" / (hashlib.sha256(str(src.resolve()).encode()).hexdigest()[:10] + "-" + src.name)
    if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
        priv.copy_file(src, dst)
    return dst


def sanitize_load(load: dict, answers: dict, priv: Privacy | None, out: Path) -> dict:
    """The load settings with every production file (in load.env, and load.corpus) swapped for a synthesized copy, so
    the replica, and anything the agent reads from it, only ever holds synthetic stand-ins."""
    if priv is None or priv.mode == "off":
        return load
    files = production_files(answers)
    corpus = load.get("corpus")
    load = {**load, "env": dict(load.get("env") or {})}
    for k, v in load["env"].items():
        cfg = files.get(str(v))
        if cfg is not None and not is_synthetic(cfg) and Path(str(v)).is_file():
            load["env"][k] = str(sanitized_copy(priv, Path(str(v)), out))
    if corpus and Path(corpus).is_file() and not is_synthetic(load):
        load["corpus"] = str(sanitized_copy(priv, Path(corpus), out))
    return load
