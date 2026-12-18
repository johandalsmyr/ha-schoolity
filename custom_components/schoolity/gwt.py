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



_HASHSET = "java.util.HashSet/3273092938"

# Vanliga ämnesförkortningar i grundskolan -> fullständigt namn
SUBJECT_NAMES = {
    "Bi": "Biologi", "Bl": "Bild", "En": "Engelska", "Fy": "Fysik", "Ge": "Geografi",
    "Hi": "Historia", "Hkk": "Hem- och konsumentkunskap", "Idh": "Idrott och hälsa",
    "Ke": "Kemi", "Ma": "Matematik", "Mu": "Musik", "Mod": "Moderna språk",
    "Re": "Religionskunskap", "Sh": "Samhällskunskap", "Sl": "Slöjd", "Sv": "Svenska",
    "Sva": "Svenska som andraspråk", "Tk": "Teknik", "Ty": "Tyska", "Fr": "Franska",
    "Sp": "Spanska", "Ml": "Modersmål", "NO": "NO", "SO": "SO",
}


def parse_subject_names(resp: GwtResponse) -> dict[str, str]:
    """getCompactProject -> {ämnes-ID: förkortning}.

    Ett Subject ligger i dataströmmen som [..., HashSet, namn, id]; kurs-ID:t
    i getCourseEvaluations är ämnets ID.
    """
    t = resp.table
    try:
        hs = t.index(_HASHSET) + 1
    except ValueError:
        return {}
    d = resp.data
    out: dict[str, str] = {}
    for i in range(2, len(d)):
        if d[i - 2] != hs:
            continue
        sid, name = resp_str(resp, d[i]), resp_str(resp, d[i - 1])
        if sid and name and _SUBJECT_ID.match(sid) and sid not in out:
            out[sid] = name
    return out


_SUBJECT_ID = re.compile(r"^u[0-9A-Za-z$_]{6}$")


def resp_str(resp: GwtResponse, v) -> str | None:
    return resp.table[v - 1] if isinstance(v, int) and not isinstance(v, bool) and 0 < v <= len(resp.table) else None


def subject_display_name(abbr: str) -> str:
    return SUBJECT_NAMES.get(abbr, abbr)


# ---------- uppgifter (RPCServiceAssignment.loadChildAssignmentPosts) ----------
_DATE_T = "java.util.Date/3385151746"


def _to_dt(v) -> datetime | None:
    return datetime.fromtimestamp(decode_long(v) / 1000, tz=timezone.utc) if isinstance(v, str) else None


def html_to_text(html: str) -> str:
    """Enkel HTML -> text med radbrytningar."""
    import html as _html
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>|</h\d>", "\n", html or "")
    s = re.sub(r"<[^>]+>", "", s)
    s = _html.unescape(s).replace("\xa0", " ")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def parse_assignments(resp: GwtResponse) -> list[dict]:
    """-> [{subject_id, title, created, due, description}].

    En uppgift ligger i dataströmmen som [..., datumvärde, Date, ...(22)..., titel,
    ...(4)..., ämnes-ID, String]; förfallodatum och beskrivning följer längre fram.
    """
    t, d = resp.table, resp.data
    try:
        date_t = t.index(_DATE_T) + 1
        str_t = t.index(_STR_T) + 1
    except ValueError:
        return []
    out, seen = [], set()
    for i in range(25, len(d) - 1):
        sid = resp_str(resp, d[i])
        if not (sid and _SUBJECT_ID.match(sid) and d[i + 1] == str_t):
            continue
        title = resp_str(resp, d[i - 5])
        if not title or d[i - 24] != date_t:
            continue
        created = _to_dt(d[i - 25])
        if created is None:
            continue
        due, desc = None, ""
        for j in range(i + 1, min(i + 90, len(d) - 1)):
            if d[j] == date_t:
                v = _to_dt(d[j - 1])
                if v and v != created:
                    due = v
                    desc = resp_str(resp, d[j + 1]) or ""
                    break
        key = (title, created)
        if key in seen:
            continue
        seen.add(key)
        out.append({"subject_id": sid, "title": title, "created": created, "due": due,
                    "description": html_to_text(desc) if "<" in desc or "&" in desc else desc})
    return out


_STR_T = "java.lang.String/2004016611"


def student_user_id(resp: GwtResponse, student_id: str | None) -> str | None:
    """Elevens användar-UUID: står strax efter elev-ID:t i loadLoginBundle."""
    t = resp.table
    if not student_id or student_id not in t:
        return None
    i = t.index(student_id)
    return next((s for s in t[i + 1: i + 5] if _UUID.match(s)), None)


# ---------- matsedel (egen sida i Schoolity) ----------
_PAGE_ID = re.compile(r"^p[0-9A-Za-z$_]{6}$")
WEEKDAYS = ["Måndag", "Tisdag", "Onsdag", "Torsdag", "Fredag", "Lördag", "Söndag"]


def find_page_id(resp: GwtResponse, title_word: str) -> str | None:
    """loadCustomPages -> ID för sidan vars titel innehåller title_word."""
    t = resp.table
    for i, s in enumerate(t):
        if title_word.lower() in s.lower() and i and _PAGE_ID.match(t[i - 1]):
            return t[i - 1]
    return None


def page_html(resp: GwtResponse) -> str:
    """loadCustomPage -> sidans HTML (längsta strängen med taggar)."""
    cands = [s for s in resp.table if "<" in s and ">" in s]
    return max(cands, key=len) if cands else ""


def parse_menu(html: str) -> dict:
    """-> {"week": int|None, "days": [{"day": "Måndag", "dishes": [...]}]}."""
    week, days, cur = None, [], None
    for line in html_to_text(html).split("\n"):
        m = re.match(r"(?i)^vecka\s*(\d{1,2})\b", line)
        if m:
            week = int(m.group(1))
            continue
        day = next((w for w in WEEKDAYS if line.lower().rstrip(":") == w.lower()), None)
        if day:
            cur = {"day": day, "dishes": []}
            days.append(cur)
            continue
        if cur is None:
            continue
        if cur["dishes"] and line[:1].islower():
            cur["dishes"][-1] += " " + line  # fortsättning på föregående rätt
        else:
            cur["dishes"].append(line)
    return {"week": week, "days": days}


# ---------- betyg (RPCService.getCourseOrSubjectData) ----------
_SUBJECT_T = "schoolutil.client.Subject/3368943720"
_CID = re.compile(r"^c[0-9A-Za-z$_]{11}$")
_STR_ARR_T = "[Ljava.lang.String;/2600011424"
_GRADE = re.compile(r"^(A|B|C|D|E|F|-)$")
GRADE_SLOTS = 18  # åk 1 HT, åk 1 VT, ... åk 9 VT


def parse_subject_curricula(resp: GwtResponse) -> dict[str, str]:
    """getCompactProject -> {ämnes-ID: ämnesplans-ID (c...)}.

    Varje Subject börjar med sin typtagg; ämnesplans-ID:t ligger strax under
    taggen och ämnets [HashSet, namn, id] strax ovanför nästa Subject-tagg.
    """
    t, d = resp.table, resp.data
    try:
        subj_t = t.index(_SUBJECT_T) + 1
        hs = t.index(_HASHSET) + 1
    except ValueError:
        return {}
    tags = sorted((i for i, v in enumerate(d) if v == subj_t), reverse=True)
    out: dict[str, str] = {}
    for k, j in enumerate(tags):
        lo = tags[k + 1] if k + 1 < len(tags) else 0
        cid = next((s for x in range(j - 1, max(lo, j - 15), -1)
                    if (s := resp_str(resp, d[x])) and _CID.match(s)), None)
        sid = None
        for x in range(lo + 2, min(j, lo + 12)):
            s = resp_str(resp, d[x])
            if s and _SUBJECT_ID.match(s) and d[x - 2] == hs:
                sid = s
                break
        if cid and sid:
            out[sid] = cid
    return out


def grade_slot_name(i: int) -> str:
    return f"åk {i // 2 + 1} {'HT' if i % 2 == 0 else 'VT'}"


def parse_subject_grades(resp: GwtResponse) -> dict:
    """getCourseOrSubjectData -> {"grades": {"åk 6 HT": "E", ...}}.

    Svaret har flera String[18] (en plats per termin åk 1 HT–åk 9 VT); betygen
    är den array vars ifyllda värden alla är A–F eller -.
    """
    t, d = resp.table, resp.data
    try:
        arr_t = t.index(_STR_ARR_T) + 1
    except ValueError:
        return {"grades": {}}
    grades: dict[str, str] = {}
    for p in range(len(d) - 1, GRADE_SLOTS + 1, -1):
        if d[p] != arr_t or d[p - 1] != GRADE_SLOTS:
            continue
        vals = [resp_str(resp, d[p - 2 - x]) for x in range(GRADE_SLOTS)]
        filled = [v for v in vals if v]
        if filled and all(_GRADE.match(v) for v in filled):
            grades = {grade_slot_name(i): v for i, v in enumerate(vals) if v}
            break
    return {"grades": grades}
