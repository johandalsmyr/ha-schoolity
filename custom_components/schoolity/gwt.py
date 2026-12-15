"""Minimal GWT-RPC: bygga anrop och läsa svar."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789$_"


class GwtError(Exception):
    """Servern svarade med //EX."""

    def __init__(self, exc_type: str, message: str, raw: str) -> None:
        super().__init__(f"{exc_type}: {message}")
        self.exc_type = exc_type
        self.message = message
        self.raw = raw

    @property
    def not_logged_in(self) -> bool:
        return "NotLoggedIn" in self.exc_type or "logged out" in self.message.lower()

    @property
    def incompatible(self) -> bool:
        return "IncompatibleRemoteService" in self.exc_type or "IncompatibleRemoteService" in self.message


def build_request(module: str, policy: str, service: str, method: str,
                  param_types: list[str], values: list) -> str:
    """Bygg ett GWT-RPC v7-anrop.

    values: per parameter antingen None (null), str, bool, int eller
    ("raw", [token, ...]) för egen serialisering där strängar markeras
    som ("s", "text").
    """
    table: list[str] = []

    def idx(s: str) -> int:
        if s not in table:
            table.append(s)
        return table.index(s) + 1

    head = [idx(module), idx(policy), idx(service), idx(method), len(param_types)]
    head += [idx(t) for t in param_types]
    body: list[str] = []
    for t, v in zip(param_types, values):
        if isinstance(v, tuple) and v[0] == "raw":
            for tok in v[1]:
                body.append(str(idx(tok[1])) if isinstance(tok, tuple) else str(tok))
        elif v is None:
            body.append("0")
        elif t == "Z":
            body.append("1" if v else "0")
        elif t in ("I", "J"):
            body.append(str(v))
        else:
            body.append(str(idx(str(v))))
    parts = ["7", "0", str(len(table)), *table, *map(str, head), *body]
    return "|".join(parts) + "|"


@dataclass
class GwtResponse:
    data: list
    table: list[str]
    raw: str

    def string(self, i: int) -> str | None:
        return None if not i else self.table[i - 1]


def parse_response(text: str) -> GwtResponse:
    """Tolka //OK[...] eller kasta GwtError för //EX[...]."""
    if text.startswith("//EX"):
        arr = _load(text[4:])
        table = arr[-3] if len(arr) >= 3 and isinstance(arr[-3], list) else []
        etype = next((s for s in table if "Exception" in s), "UnknownException")
        msg = next((s for s in table if "Exception" not in s), "")
        raise GwtError(etype, msg, text)
    if not text.startswith("//OK"):
        raise GwtError("BadResponse", text[:200], text)
    arr = _load(text[4:])
    return GwtResponse(data=arr[:-3], table=arr[-3], raw=text)


def _load(s: str) -> list:
    # GWT kan skicka ]+[ för långa svar och 'NaN'/'Infinity'
    s = s.replace("]).concat([", ",")
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return json.loads(re.sub(r"\bNaN\b|\b-?Infinity\b", "0", s))


def decode_long(s: str) -> int:
    v = 0
    for ch in s:
        v = v * 64 + _B64.index(ch)
    return v


class Reader:
    """Läser ett GWT-svar bakifrån, som klienten gör."""

    def __init__(self, resp: GwtResponse) -> None:
        self.r = resp
        self.pos = len(resp.data)
        self.seen: list = []

    def _next(self):
        self.pos -= 1
        return self.r.data[self.pos]

    def int(self) -> int:
        return int(self._next())

    def string(self) -> str | None:
        return self.r.string(self.int())

    def type_of_next(self) -> str | None:
        """Typnamn för nästa objekt (utan att läsa)."""
        v = self.r.data[self.pos - 1]
        return self.r.string(v) if isinstance(v, int) and v > 0 else None

    def obj(self):
        """Läs ett objekt av enkel typ (Date, Integer, Long, Boolean, String)."""
        tag = self.int()
        if tag == 0:
            return None
        if tag < 0:
            return self.seen[-tag - 1] if -tag - 1 < len(self.seen) else None
        tname = self.r.string(tag) or ""
        if tname.startswith("java.util.Date"):
            v = self._next()
            val = datetime.fromtimestamp(decode_long(v) / 1000, tz=timezone.utc) if isinstance(v, str) else None
        elif tname.startswith(("java.lang.Integer", "java.lang.Double", "java.lang.Float")):
            val = self._next()
        elif tname.startswith("java.lang.Long"):
            v = self._next()
            val = decode_long(v) if isinstance(v, str) else v
        elif tname.startswith("java.lang.Boolean"):
            val = bool(self.int())
        elif tname.startswith("java.lang.String"):
            val = self.string()
        else:
            raise ValueError(f"Okänd typ {tname}")
        self.seen.append(val)
        return val


def parse_course_evaluations(resp: GwtResponse) -> list[dict]:
    """getCourseEvaluations -> [{course, id, evaluation, date, year, student}]."""
    rd = Reader(resp)
    tag = rd.int()
    if tag == 0:
        return []
    rd.seen.append("list")
    size = rd.int()
    out = []
    for _ in range(size):
        t = rd.int()
        if t <= 0:
            continue
        rd.seen.append("eval")
        rd.int()  # okänt fält (alltid 0 hittills)
        course = rd.string()
        eid = rd.string()
        evaluation = rd.string()
        date = rd.obj()
        year = rd.obj()
        student = rd.string()
        out.append({"course": course, "id": eid, "evaluation": evaluation,
                    "date": date, "year": year, "student": student})
    return out


_NOTIF_ID = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}:\d+$")


def parse_bundle_messages(resp: GwtResponse) -> list[dict]:
    """Plocka meddelanden ur loadLoginBundle (BoardMessageNotification)."""
    t = resp.table
    out = []
    for i, s in enumerate(t):
        if not _NOTIF_ID.match(s):
            continue
        j = i + 1
        kind = None
        if j < len(t) and t[j].isupper() and len(t[j]) < 20:
            kind = t[j]
            j += 1
        body = t[j] if j < len(t) else ""
        header = t[j + 1] if j + 1 < len(t) else ""
        title, _, author = header.rpartition(" - ")
        if not title:
            title, author = header, ""
        out.append({
            "id": s,
            "type": kind,
            "title": title.strip(),
            "author": author.strip(),
            "text": body.replace(" ", " ").strip(),
        })
    return out


_UUID = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")
_STUDENT = re.compile(r"^s[0-9A-Za-z$_]{6}$")


def user_id_candidates(resp: GwtResponse, email: str) -> list[str]:
    """UUID:er i bundlen, sorterade efter närhet till e-postadressen."""
    t = resp.table
    try:
        e = t.index(email)
    except ValueError:
        e = len(t)
    c = [(abs(i - e), s) for i, s in enumerate(t) if _UUID.match(s)]
    seen, out = set(), []
    for _, s in sorted(c):
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def find_students(resp: GwtResponse) -> list[dict]:
    t = resp.table
    out = []
    for i, s in enumerate(t):
        if _STUDENT.match(s) and s not in [o["id"] for o in out]:
            name = t[i + 1] if i + 1 < len(t) and t[i + 1].isalpha() else None
            out.append({"id": s, "name": name})
    return out


def find_namespaces(resp: GwtResponse) -> tuple[str | None, str | None]:
    concern = next((s for s in resp.table if s.endswith("_concern")), None)
    ns = concern[: -len("_concern")] if concern else None
    if ns and ns not in resp.table:
        ns = None
    return ns, concern


_SHORT_ID = re.compile(r"^[a-z][0-9A-Za-z$_]{6}$")


def _looks_like_name(s: str) -> bool:
    if not 2 <= len(s) <= 60 or not any(ch.isalpha() for ch in s):
        return False
    if _SHORT_ID.match(s) or _UUID.match(s) or _NOTIF_ID.match(s):
        return False
    if "/" in s or s.startswith(("java.", "schoolutil.", "com.")) or "@" in s:
        return False
    if re.match(r"^[a-z]:", s) or (":" in s and " " not in s):
        return False  # sammansatta ID:n som v:<kurs>:<elev>:<år>
    return "målen" not in s.lower()  # prognosvärden, inte kursnamn


def course_neighbourhood(tables: list[list[str]], cid: str, width: int = 3) -> list[list[str]]:
    """Strängarna runt ett kurs-ID (för debugloggen)."""
    out = []
    for t in tables:
        if cid in t:
            i = t.index(cid)
            out.append(t[max(0, i - width): i + width + 1])
    return out


def course_names(tables: list[list[str]], ids: list[str]) -> dict[str, str]:
    """Försök hitta kursnamn för kurs-ID:n i svarens strängtabeller.

    Namnet förväntas ligga strax efter ID:t; sökningen stannar vid nästa
    ID så att en grannkurs namn aldrig används. Saknas namn används ID:t.
    """
    names: dict[str, str] = {}
    for cid in ids:
        for t in tables:
            if cid not in t:
                continue
            i = t.index(cid)
            for s in t[i + 1: i + 4]:
                if cid in s:
                    continue
                if _SHORT_ID.match(s) or _UUID.match(s):
                    break
                if _looks_like_name(s):
                    names[cid] = s
                    break
            if cid in names:
                break
    return names
