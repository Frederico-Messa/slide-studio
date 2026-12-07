from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any

USERNAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
LOCAL_USER = "local"
SESSION_SECONDS = 90 * 24 * 60 * 60
RENEWAL_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class Account:
    name: str
    admin: bool


@dataclass
class Session:
    user: str
    csrf: str
    expires: float


def write_private_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(temporary, path)
    path.chmod(0o600)


class Accounts:
    def __init__(self, path: Path):
        self.path = path
        self.lock = RLock()
        self.stamp: tuple[int, int] | None = None
        self.entries = dict[str, Account]()
        self.passwords = dict[str, str]()

    def _load(self) -> dict[str, Account]:
        status = self.path.stat()
        stamp = (status.st_mtime_ns, status.st_size)
        if stamp == self.stamp:
            return self.entries
        data = json.loads(self.path.read_text(encoding="utf-8"))
        users = data.get("users") if isinstance(data, dict) else None
        if not isinstance(users, dict):
            raise ValueError(f'{self.path} must hold an object with a "users" object')
        entries = dict[str, Account]()
        passwords = dict[str, str]()
        for name, entry in users.items():
            if not isinstance(name, str) or not USERNAME.fullmatch(name):
                raise ValueError(f"Invalid user name in {self.path}: {name!r}")
            if not isinstance(entry, dict) or not isinstance(entry.get("password"), str) or not entry["password"] or type(entry.get("admin", False)) is not bool:
                raise ValueError(f'User {name!r} in {self.path} needs a non-empty "password" and an optional boolean "admin"')
            entries[name] = Account(name, entry.get("admin", False))
            passwords[name] = entry["password"]
        self.entries, self.passwords, self.stamp = entries, passwords, stamp
        return entries

    def check(self) -> int:
        with self.lock:
            return len(self._load())

    def names(self) -> list[str]:
        with self.lock:
            try:
                return sorted(self._load())
            except (OSError, ValueError):
                return []

    def account(self, name: str) -> Account | None:
        with self.lock:
            try:
                return self._load().get(name)
            except (OSError, ValueError):
                return None

    def verify(self, name: str, password: str) -> Account | None:
        with self.lock:
            account = self._load().get(name)
            expected = self.passwords.get(name, "")
        if account is None or not hmac.compare_digest(expected.encode("utf-8"), password.encode("utf-8")):
            return None
        return account


class Sessions:
    def __init__(self, path: Path):
        self.path = path
        self.lock = RLock()
        self.sessions = dict[str, Session]()
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            now = time.time()
            for key, entry in (data.get("sessions", {}) if isinstance(data, dict) else {}).items():
                if isinstance(entry, dict) and isinstance(entry.get("user"), str) and isinstance(entry.get("csrf"), str) and isinstance(entry.get("expires"), (int, float)) and entry["expires"] > now:
                    self.sessions[key] = Session(entry["user"], entry["csrf"], float(entry["expires"]))

    @staticmethod
    def key(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def _write(self) -> None:
        write_private_json(self.path, {"sessions": {key: {"user": session.user, "csrf": session.csrf, "expires": session.expires} for key, session in self.sessions.items()}})

    def create(self, user: str) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            self.sessions = {key: session for key, session in self.sessions.items() if session.expires > now}
            self.sessions[self.key(token)] = Session(user, secrets.token_urlsafe(32), now + SESSION_SECONDS)
            self._write()
        return token

    def find(self, token: str) -> tuple[Session, bool] | None:
        if not token:
            return None
        key = self.key(token)
        with self.lock:
            session = self.sessions.get(key)
            if session is None:
                return None
            now = time.time()
            if session.expires <= now:
                del self.sessions[key]
                self._write()
                return None
            renewed = session.expires - now < SESSION_SECONDS - RENEWAL_SECONDS
            if renewed:
                session.expires = now + SESSION_SECONDS
                self._write()
            return session, renewed

    def remove(self, token: str) -> None:
        with self.lock:
            if self.sessions.pop(self.key(token), None) is not None:
                self._write()
