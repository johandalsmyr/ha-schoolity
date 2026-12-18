"""Klient mot Schoolitys interna GWT-RPC."""
from __future__ import annotations

import hashlib
import logging
import time
from datetime import date

import aiohttp
from yarl import URL

from .const import (
    APP_MODULE, APP_PERMUTATION, BASE, GOAL_OK, HOME_LOGIN_POLICY, HOME_MODULE,
    HOME_PERMUTATION, POLICY_APPLOGIN, POLICY_ASSIGNMENT, POLICY_LOGIN, POLICY_RPC,
)
from .gwt import (
    GwtError, GwtResponse, build_request, find_namespaces, find_page_id, find_students,
    page_html, parse_assignments, parse_bundle_messages, parse_course_evaluations,
    parse_menu, parse_response, parse_subject_curricula,
    parse_subject_grades, parse_subject_names, student_user_id,
    subject_display_name, user_id_candidates,
)

_LOGGER = logging.getLogger(__name__)
_STR = "java.lang.String/2004016611"
GRADES_INTERVAL = 6 * 3600  # sekunder


class AuthError(Exception):
    """Fel e-post/lösenord."""


class SchoolityError(Exception):
    """Övriga fel."""


def user_token(user_id: str) -> str:
    """Samma som appen: hex(md5(md5(user_id)))."""
    return hashlib.md5(hashlib.md5(user_id.encode()).digest()).hexdigest()


def school_year(today: date | None = None) -> int:
    d = today or date.today()
    return d.year if d.month >= 7 else d.year - 1


class SchoolityClient:
    def __init__(self, session: aiohttp.ClientSession, email: str, password: str,
                 student_id: str | None = None) -> None:
        self._s = session
        self.email = email
        self._pw = password
        self.student_id = student_id or None
        self.student_name: str | None = None
        self.namespace: str | None = None
        self.concern: str | None = None
        self._token: str | None = None
        self._bundle: GwtResponse | None = None
        self._subjects: dict[str, str] = {}
        self._menu_page: str | None = None
        self._curricula: dict[str, str] = {}
        self._grades: dict[str, dict[str, str]] = {}
        self._grades_at = 0.0

    # ---------- låg nivå ----------
    def _set_cookie(self, name: str, value: str) -> None:
        self._s.cookie_jar.update_cookies({name: value}, URL(BASE + "/"))

    async def _post(self, path: str, body: str, module: str, permutation: str,
                    auth: bool = True) -> GwtResponse:
        headers = {
            "Content-Type": "text/x-gwt-rpc; charset=utf-8",
            "X-GWT-Module-Base": module,
            "X-GWT-Permutation": permutation,
            "Origin": BASE,
            "Referer": BASE + ("/app/" if module == APP_MODULE else "/login/"),
        }
        if auth:
            if self.namespace:
                headers["namespace"] = self.namespace
            if self.concern:
                headers["concernnamespace"] = self.concern
            if self._token:
                headers["user-token"] = self._token
        method = body.split("|")[6] if body.count("|") > 6 else "?"
        try:
            async with self._s.post(BASE + path, data=body.encode(), headers=headers,
                                    timeout=aiohttp.ClientTimeout(total=60)) as r:
                text = await r.text()
                status = r.status
        except aiohttp.ClientError as err:
            raise SchoolityError(f"Nätverksfel mot {path}: {err}") from err
        _LOGGER.debug("POST %s [%s] -> %s: %s", path, method, status, _redact(text[:3000], self._pw))
        if status != 200:
            raise SchoolityError(f"{path} gav HTTP {status}: {text[:200]}")
        try:
            return parse_response(text)
        except GwtError as err:
            if err.incompatible:
                _LOGGER.error(
                    "Schoolity har uppdaterats (IncompatibleRemoteServiceException för %s). "
                    "Policy-hasharna i const.py behöver uppdateras.", method)
            raise

    def _app(self, service: str, method: str, types: list[str], values: list,
             policy: str = POLICY_RPC) -> str:
        return build_request(APP_MODULE, policy, service, method, types, values)

    # ---------- inloggning ----------
    async def login(self) -> None:
        self._s.cookie_jar.clear()
        self._token = None
        self.namespace = self.concern = None

        # 1. LoginService.login(email, password, null, true)
        body = build_request(HOME_MODULE, HOME_LOGIN_POLICY, "schoolutil.home.LoginService",
                             "login", [_STR, _STR, _STR, "Z"], [self.email, self._pw, None, True])
        try:
            resp = await self._post("/loginrpc?method=0", body, HOME_MODULE, HOME_PERMUTATION, auth=False)
        except GwtError as err:
            raise AuthError(str(err)) from err
        result = next((s for s in resp.table if s.lower().startswith(self.email.lower() + ":")), None)
        if not result:
            _LOGGER.debug("Inloggningssvar utan token: %s", resp.table)
            raise AuthError("Inloggningen gav ingen session (fel e-post/lösenord?)")
        _LOGGER.debug("Steg 1 OK, cookies efter login: %s",
                      [c.key for c in self._s.cookie_jar])
        self._set_cookie("session-email", self.email)
        self._set_cookie("login-provider", "schoolity")

        # 2. RPCServiceLogin.loadNamespacesForSessionEmailOrSsn(true, true, false)
        body = self._app("schoolutil.shared.interfaces.rpc.RPCServiceLogin",
                         "loadNamespacesForSessionEmailOrSsn", ["Z", "Z", "Z"], [True, True, False],
                         policy=POLICY_LOGIN)
        resp = await self._post("/rpclogin?method=loadNamespacesForSessionEmailOrSsn", body,
                                APP_MODULE, APP_PERMUTATION)
        self.namespace, self.concern = find_namespaces(resp)
        if not self.namespace:
            raise SchoolityError(f"Hittade ingen skola i svaret: {resp.table}")
        self._set_cookie("namespace", self.namespace)
        self._set_cookie("concernnamespace", self.concern)
        _LOGGER.debug("Steg 2 OK: namespace=%s concern=%s", self.namespace, self.concern)

        # 3. RPCServiceAppLogin.loadLoginBundle(null)
        body = self._app("schoolutil.client.interfaces.rpc.RPCServiceAppLogin", "loadLoginBundle",
                         [_STR], [None], policy=POLICY_APPLOGIN)
        self._bundle = await self._post("/rpclogin?method=loadLoginBundle", body,
                                        APP_MODULE, APP_PERMUTATION)
        students = find_students(self._bundle)
        _LOGGER.debug("Steg 3 OK: elever i bundle=%s", students)
        if not self.student_id and students:
            self.student_id = students[0]["id"]
        self.student_name = next((s["name"] for s in students if s["id"] == self.student_id), None)

        # 4. Räkna ut user-token: prova användar-ID:n tills ett anrop lyckas
        for uid in user_id_candidates(self._bundle, self.email):
            self._token = user_token(uid)
            self._set_cookie("user-token", self._token)
            try:
                await self._prognoses()
            except GwtError as err:
                _LOGGER.debug("user-token från %s fungerade inte: %s", uid, err)
                continue
            _LOGGER.debug("Steg 4 OK: user-token från användar-ID %s", uid)
            return
        raise SchoolityError("Kunde inte räkna fram user-token (se debug-loggen)")

    # ---------- data ----------
    async def _prognoses(self) -> GwtResponse:
        body = self._app("schoolutil.client.RPCService", "loadPrognoses", [], [])
        return await self._post("/rpc?method=loadPrognoses", body, APP_MODULE, APP_PERMUTATION)

    async def _evaluations(self) -> list[dict]:
        if not self.student_id:
            return []
        types = ["java.util.List", _STR, _STR, "java.lang.Integer/3438268394"]
        # List = Collections$SingletonList(student_id), null, null, Integer(år)
        raw_list = ("raw", [("s", "java.util.Collections$SingletonList/1586180994"),
                            ("s", _STR), ("s", self.student_id)])
        raw_int = ("raw", [("s", "java.lang.Integer/3438268394"), school_year()])
        body = self._app("schoolutil.client.RPCService", "getCourseEvaluations", types,
                         [raw_list, None, None, raw_int])
        resp = await self._post("/rpc?method=getCourseEvaluations", body, APP_MODULE, APP_PERMUTATION)
        evals = parse_course_evaluations(resp)
        if any(e["course"] and e["course"] not in self._subjects for e in evals):
            try:
                self._subjects = await self._subject_names()
            except (GwtError, SchoolityError, ValueError, IndexError) as err:
                _LOGGER.debug("Kunde inte hämta ämnesnamn: %s", err)
        for e in evals:
            sid = e["course"]
            e["course_id"] = sid
            abbr = self._subjects.get(sid)
            e["course"] = subject_display_name(abbr) if abbr else sid
        return evals

    async def _subject_names(self) -> dict[str, str]:
        """Ämnes-ID -> förkortning, från getCompactProject(List<elev-ID>, false)."""
        if not self.student_id:
            return {}
        raw_list = ("raw", [("s", "java.util.ArrayList/4159755760"), 1,
                            ("s", _STR), ("s", self.student_id)])
        body = self._app("schoolutil.client.RPCService", "getCompactProject",
                         ["java.util.List", "Z"], [raw_list, False])
        resp = await self._post("/rpc?method=getCompactProject", body, APP_MODULE, APP_PERMUTATION)
        names = parse_subject_names(resp)
        self._curricula = parse_subject_curricula(resp)
        _LOGGER.debug("Ämnen från getCompactProject: %s, ämnesplaner: %s", names, self._curricula)
        return names

    async def _grades_for(self, subject_ids: list[str]) -> dict[str, dict[str, str]]:
        """Betyg per ämne {ämnes-ID: {"åk 6 HT": "E"}}; hämtas högst var 6:e timme."""
        if time.monotonic() - self._grades_at < GRADES_INTERVAL and self._grades:
            return self._grades
        if not self.student_id:
            return self._grades
        if not self._curricula:
            self._subjects = await self._subject_names()
        grades: dict[str, dict[str, str]] = {}
        for sid in subject_ids:
            cid = self._curricula.get(sid)
            if not cid:
                continue  # ämnen utan ämnesplan (t.ex. temadagar) har inga betyg
            # Type=0, Site=null, elev-ID, ämnesplan, läsår, false, null, false.
            # Skicka aldrig null för elev-ID/ämnesplan: då loggar Schoolity ut sessionen.
            raw_type = ("raw", [("s", "schoolutil.shared.layout.Type/924496948"), 0])
            body = self._app("schoolutil.client.RPCService", "getCourseOrSubjectData",
                             ["schoolutil.shared.layout.Type/924496948",
                              "schoolutil.client.Site/3284783684", _STR, _STR, "I", "Z", _STR, "Z"],
                             [raw_type, None, self.student_id, cid, school_year(), False, None, False])
            resp = await self._post("/rpc?method=getCourseOrSubjectData", body,
                                    APP_MODULE, APP_PERMUTATION)
            grades[sid] = parse_subject_grades(resp)["grades"]
        self._grades, self._grades_at = grades, time.monotonic()
        return grades

    async def _assignments(self) -> list[dict]:
        """Elevens uppgifter/läxor/prov för läsåret."""
        uid = student_user_id(self._bundle, self.student_id) if self._bundle else None
        if not uid:
            _LOGGER.debug("Hittade inget användar-ID för eleven, hoppar över uppgifter")
            return []
        raw_int = ("raw", [("s", "java.lang.Integer/3438268394"), school_year()])
        body = build_request(APP_MODULE, POLICY_ASSIGNMENT,
                             "schoolutil.client.interfaces.rpc.RPCServiceAssignment",
                             "loadChildAssignmentPosts",
                             ["java.lang.Integer/3438268394", _STR], [raw_int, uid])
        resp = await self._post("/rpcassignment?method=loadChildAssignmentPosts", body,
                                APP_MODULE, APP_PERMUTATION)
        items = parse_assignments(resp)
        if any(a["subject_id"] not in self._subjects for a in items):
            try:
                self._subjects = await self._subject_names()
            except (GwtError, SchoolityError, ValueError, IndexError) as err:
                _LOGGER.debug("Kunde inte hämta ämnesnamn: %s", err)
        for a in items:
            abbr = self._subjects.get(a["subject_id"])
            a["subject"] = subject_display_name(abbr) if abbr else a["subject_id"]
        items.sort(key=lambda a: a["due"] or a["created"])
        return items

    async def _menu(self) -> dict | None:
        """Matsedeln från skolans egen sida i Schoolity (titel som innehåller 'Matsedel')."""
        if not self.namespace:
            return None
        if not self._menu_page:
            body = self._app("schoolutil.client.RPCService", "loadCustomPages",
                             [_STR, "Z"], [self.namespace, False])
            resp = await self._post("/rpc?method=loadCustomPages", body, APP_MODULE, APP_PERMUTATION)
            self._menu_page = find_page_id(resp, "matsedel")
            if not self._menu_page:
                _LOGGER.debug("Skolan har ingen sida som heter Matsedel")
                return None
        body = self._app("schoolutil.client.RPCService", "loadCustomPage",
                         [_STR, _STR], [self.namespace, self._menu_page])
        resp = await self._post("/rpc?method=loadCustomPage", body, APP_MODULE, APP_PERMUTATION)
        return parse_menu(page_html(resp))

    async def _optional(self, name: str, fn, default):
        """Hämta en del som inte får stoppa resten om den går fel."""
        try:
            return await self._call(fn)
        except (SchoolityError, GwtError, ValueError, IndexError, KeyError, TypeError) as err:
            _LOGGER.warning("Kunde inte hämta %s från Schoolity: %s", name, err)
            return default

    async def _call(self, fn):
        try:
            return await fn()
        except GwtError as err:
            if not err.not_logged_in:
                raise SchoolityError(str(err)) from err
            _LOGGER.debug("Sessionen gick ut, loggar in igen")
            await self.login()
            return await fn()

    async def fetch(self) -> dict:
        if self._token is None:
            await self.login()
        else:
            # ny bundle = färska meddelanden
            async def bundle():
                body = self._app("schoolutil.client.interfaces.rpc.RPCServiceAppLogin",
                                 "loadLoginBundle", [_STR], [None], policy=POLICY_APPLOGIN)
                self._bundle = await self._post("/rpclogin?method=loadLoginBundle", body,
                                                APP_MODULE, APP_PERMUTATION)
            await self._call(bundle)

        messages = parse_bundle_messages(self._bundle) if self._bundle else []
        evals = await self._call(self._evaluations)
        with_eval = [e for e in evals if e["evaluation"]]

        async def grades():
            return await self._grades_for([e["course_id"] for e in evals if e.get("course_id")])
        all_grades = await self._optional("betyg", grades, {})
        for e in evals:
            g = all_grades.get(e.get("course_id"), {})
            e["grades"] = g
            last = list(g)[-1] if g else None  # senaste terminen med betyg
            e["grade"] = g[last] if last else None
            e["grade_term"] = last
        assignments = await self._optional("uppgifter", self._assignments, [])
        menu = await self._optional("matsedel", self._menu, None)
        return {
            "student_id": self.student_id,
            "student_name": self.student_name,
            "school": self.namespace,
            "messages": messages,
            "evaluations": evals,
            "goal_ok": sum(1 for e in with_eval if e["evaluation"] == GOAL_OK),
            "goal_risk": [e for e in with_eval if e["evaluation"] != GOAL_OK],
            "evaluated": len(with_eval),
            "assignments": assignments,
            "menu": menu,
        }


def _redact(text: str, pw: str) -> str:
    return text.replace(pw, "***") if pw else text
