from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from .accounts import Account
from .ai.chats import ChatStore
from .ai.client import OpenRouter
from .ai.jobs import AIJobs
from .branding import Branding
from .preferences import Preferences
from .project import Project
from .render import Renderer
from .scripts import ScriptJobs
from .store import ASSET_FOLDER, AssetStore, content_digest

CONNECTED_SECONDS = 20


class SaveConflict(Exception):
    def __init__(self, saved_by: str, saved_at: str):
        super().__init__(f"{saved_by or 'Another person'} has saved the project since your last save")
        self.saved_by = saved_by
        self.saved_at = saved_at


class SharedWorkspace:
    def __init__(self, workspace: Path, pending: Path, branding: Branding):
        self.workspace = workspace.resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.branding = branding
        self.store = AssetStore(self.workspace / ASSET_FOLDER, pending)
        self.lock = RLock()
        self.revision = 0
        self.saved_by = ""
        self.saved_at = ""
        self.digest = content_digest(self.workspace) + self.store.listing_digest()


class UserContext:
    def __init__(self, account: Account, shared: SharedWorkspace, renderer: Renderer, user_data: Path, server_port: int):
        self.name = account.name
        self.admin = account.admin
        self.shared = shared
        self.renderer = renderer
        self.server_port = server_port
        with shared.lock:
            self.project = Project(shared.workspace, shared.branding, shared.store)
            self.base_revision = shared.revision
        directory = user_data / account.name
        self.openrouter = OpenRouter(directory)
        self.preferences = Preferences(directory)
        self.chats = ChatStore(directory)
        self.jobs = AIJobs()
        self.scripts = ScriptJobs(self.project)
        self.last_seen = 0.0

    def touch(self) -> None:
        self.last_seen = time.time()

    def connected(self) -> bool:
        return time.time() - self.last_seen < CONNECTED_SECONDS

    def unsaved(self) -> bool:
        with self.project.lock:
            return self.project.digest != self.project.saved_digest

    def follow_saved(self) -> str:
        with self.shared.lock, self.project.lock:
            if self.base_revision == self.shared.revision or self.project.digest != self.project.saved_digest or self.jobs.active is not None:
                return ""
            self.project.reload_saved()
            self.base_revision = self.shared.revision
            return self.shared.saved_by

    def newer_save(self) -> dict[str, str] | None:
        with self.shared.lock:
            if self.base_revision == self.shared.revision:
                return None
            return {"by": self.shared.saved_by, "at": self.shared.saved_at}

    def save(self, overwrite: bool) -> None:
        with self.shared.lock, self.project.lock:
            if self.base_revision != self.shared.revision and not overwrite:
                raise SaveConflict(self.shared.saved_by, self.shared.saved_at)
            self.project.baseline = self.shared.digest
            self.project.save()
            self.shared.digest = self.project.baseline
            self.shared.revision += 1
            self.shared.saved_by = self.name
            self.shared.saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.base_revision = self.shared.revision

    def discard(self) -> None:
        with self.shared.lock, self.project.lock:
            self.project.reload_saved()
            self.base_revision = self.shared.revision


class Contexts:
    def __init__(self, shared: SharedWorkspace, renderer: Renderer, user_data: Path, server_port: int):
        self.shared = shared
        self.renderer = renderer
        self.user_data = user_data
        self.server_port = server_port
        self.lock = RLock()
        self.users = dict[str, UserContext]()

    def get(self, account: Account) -> UserContext:
        with self.lock:
            context = self.users.get(account.name)
            if context is None:
                context = UserContext(account, self.shared, self.renderer, self.user_data, self.server_port)
                self.users[account.name] = context
            context.admin = account.admin
            return context

    def all(self) -> list[UserContext]:
        with self.lock:
            return list(self.users.values())

    def close(self) -> None:
        with self.lock:
            for context in self.users.values():
                context.project.close()
            self.users.clear()
