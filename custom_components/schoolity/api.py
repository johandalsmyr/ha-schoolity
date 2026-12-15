"""Klient mot Schoolitys interna GWT-RPC."""
from __future__ import annotations

import hashlib
import logging
from datetime import date

import aiohttp
from yarl import URL

from .const import (
    APP_MODULE, APP_PERMUTATION, BASE, GOAL_OK, HOME_LOGIN_POLICY, HOME_MODULE,
    HOME_PERMUTATION, POLICY_APPLOGIN, POLICY_LOGIN, POLICY_RPC,
)
from .gwt import (
    GwtError, GwtResponse, build_request, find_namespaces, find_students,
    parse_bundle_messages, parse_course_evaluations, parse_response,
    parse_subject_names, subject_display_name, user_id_candidates,
)

_LOGGER = logging.getLogger(__name__)
_STR = "java.lang.String/2004016611"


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
        _LOGGER.debug("Ämnen från getCompactProject: %s", names)
        return names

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
        return {
            "student_id": self.student_id,
            "student_name": self.student_name,
            "school": self.namespace,
            "messages": messages,
            "evaluations": evals,
            "goal_ok": sum(1 for e in with_eval if e["evaluation"] == GOAL_OK),
            "goal_risk": [e for e in with_eval if e["evaluation"] != GOAL_OK],
            "evaluated": len(with_eval),
        }


def _redact(text: str, pw: str) -> str:
    return text.replace(pw, "***") if pw else text
