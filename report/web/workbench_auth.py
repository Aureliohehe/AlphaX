"""Access tokens and browser sessions for the local workbench user."""

from __future__ import annotations

from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie
from secrets import token_urlsafe
from threading import Lock
from time import time


COOKIE_NAME = "alphax_workbench_session"
DEFAULT_TTL = 12 * 60 * 60


class WorkbenchAuth:
    def __init__(self, token: str, user: str = "local", ttl: int = DEFAULT_TTL, clock=time):
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Workbench access token must be a non-empty string")
        if not isinstance(user, str) or not user.strip():
            raise ValueError("Workbench user name must be a non-empty string")
        self.token = token
        self.user = user.strip()
        self.ttl = int(ttl)
        self._clock = clock
        self._sessions = {}
        self._lock = Lock()

    def check_token(self, candidate) -> bool:
        return isinstance(candidate, str) and compare_digest(candidate, self.token)

    def principal(self, headers):
        authorization = headers.get("Authorization")
        if authorization is not None:
            parts = authorization.split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer" and self.check_token(parts[1]):
                return self.user
            return None
        return self.verify_session(self._cookie(headers.get("Cookie")))

    @staticmethod
    def _cookie(header):
        if not header:
            return None
        jar = SimpleCookie()
        try:
            jar.load(header)
        except CookieError:
            return None
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel is not None else None

    def issue_session_cookie(self) -> str:
        value = token_urlsafe(32)
        now = int(self._clock())
        expires = now + self.ttl
        with self._lock:
            self._sessions = {key: item for key, item in self._sessions.items() if item[1] > now}
            self._sessions[value] = (self.user, expires)
        return f"{COOKIE_NAME}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={self.ttl}"

    def verify_session(self, value):
        if not value:
            return None
        with self._lock:
            record = self._sessions.get(value)
            if record is None:
                return None
            if record[1] <= int(self._clock()):
                del self._sessions[value]
                return None
            return record[0]

    def revoke_session(self, headers) -> str:
        value = self._cookie(headers.get("Cookie"))
        if value:
            with self._lock:
                self._sessions.pop(value, None)
        return self.clear_cookie_header()

    @staticmethod
    def clear_cookie_header() -> str:
        return f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
