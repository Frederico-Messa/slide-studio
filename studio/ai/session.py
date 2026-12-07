from __future__ import annotations

import os
import shutil
from pathlib import Path
from threading import Event
from typing import Any

from ..cancellation import Cancelled
from ..project import Project
from ..store import content_files
from .tools import apply_operations


def changed_paths(old_root: Path, new_root: Path) -> list[str]:
    old, new = content_files(old_root), content_files(new_root)
    changed = list[str]()
    for relative in sorted(set(old) | set(new)):
        before, after = old.get(relative), new.get(relative)
        if before is None or after is None:
            changed.append(relative)
        elif not os.path.samefile(before, after) and (before.stat().st_size != after.stat().st_size or before.read_bytes() != after.read_bytes()):
            changed.append(relative)
    return changed


def remove_empty_parents(path: Path, root: Path) -> None:
    folder = path.parent
    while folder != root and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


class EditSession:
    def __init__(self, project: Project):
        self.project = project
        with project.lock:
            self.revision = project.revision
        self.staged: Project | None = None
        self.revisions = 0

    def current(self) -> Project:
        return self.staged or self.project

    def verify_baseline(self) -> None:
        if self.project.revision != self.revision:
            raise ValueError('The workspace changed while the AI was working, so its changes were not applied')

    def _ensure_staged(self) -> Project:
        if self.staged is None:
            with self.project.lock:
                self.verify_baseline()
                self.staged = Project(self.project.current, branding=self.project.branding, store=self.project.store, staged=True)
        return self.staged

    def apply(self, edits: Any, cancelled: Event) -> dict[str, Any]:
        if cancelled.is_set():
            raise Cancelled('Request cancelled')
        staged = self._ensure_staged()
        apply_operations(staged, edits)
        self.revisions += 1
        return {'status': 'applied', 'changed_files': self.changed_files()}

    def changed_files(self) -> list[str]:
        return changed_paths(self.project.current, self.staged.current) if self.staged is not None else []

    def commit(self, cancelled: Event) -> list[str]:
        files = self.changed_files()
        if not files or self.staged is None:
            return []
        source, target = self.staged.current, self.project.current

        def operation() -> None:
            for relative in files:
                origin, destination = source / relative, target / relative
                if origin.is_file():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(origin, destination)
                else:
                    destination.unlink(missing_ok=True)
                    remove_empty_parents(destination, target)

        with self.project.lock:
            self.verify_baseline()
            if cancelled.is_set():
                raise Cancelled('Request cancelled')
            self.project._mutate(operation)
        return files

    def close(self) -> None:
        if self.staged is not None:
            self.staged.close()
            self.staged = None

    def __enter__(self) -> EditSession:
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        self.close()
