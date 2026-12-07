from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from threading import RLock
from typing import Callable, Iterable
from uuid import uuid4

ASSET_FOLDER = "assets"
ASSET_FILE = re.compile(r"assets/([A-Za-z0-9][A-Za-z0-9._-]{0,127})")
LINKED_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".woff", ".woff2", ".ttf", ".otf")


def asset_file_name(relative: str) -> str:
    match = ASSET_FILE.fullmatch(relative) if isinstance(relative, str) else None
    if match is None:
        raise ValueError(f"Invalid asset file: {relative!r}")
    return match.group(1)


def content_files(root: Path) -> dict[str, Path]:
    files = dict[str, Path]()
    for folder, directories, names in os.walk(root):
        location = Path(folder)
        if location == root:
            directories[:] = [name for name in directories if name not in (".git", ASSET_FOLDER)]
        else:
            directories[:] = [name for name in directories if name != ".git"]
        for name in names:
            path = location / name
            if path.is_file() and not path.is_symlink():
                files[path.relative_to(root).as_posix()] = path
    return dict(sorted(files.items()))


def content_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for relative, path in content_files(root).items():
        digest.update(relative.encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def copy_contents(source: Path, target: Path, link_binary: bool = False) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for relative, origin in content_files(source).items():
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if link_binary and origin.suffix.lower() in LINKED_SUFFIXES:
            try:
                os.link(origin, destination)
                continue
            except OSError:
                pass
        shutil.copy2(origin, destination)


def clear_contents(root: Path) -> None:
    for entry in root.iterdir():
        if entry.name in (".git", ASSET_FOLDER):
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def replace_contents(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    clear_contents(target)
    copy_contents(source, target)


def referenced_files(root: Path) -> frozenset[str]:
    path = root / "assets.json"
    if not path.is_file():
        return frozenset()
    entries = json.loads(path.read_text(encoding="utf-8")).get("assets", {})
    names = set[str]()
    for entry in entries.values():
        try:
            names.add(asset_file_name(entry.get("file")))
        except ValueError:
            continue
    return frozenset(names)


def move_file(origin: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(origin, destination)
    except OSError:
        shutil.copy2(origin, destination)
        origin.unlink()


class AssetStore:
    def __init__(self, saved: Path, pending: Path):
        self.saved = saved
        self.pending = pending
        self.lock = RLock()
        self.holders = dict[int, Callable[[], Iterable[frozenset[str]]]]()

    def hold(self, key: int, references: Callable[[], Iterable[frozenset[str]]]) -> None:
        with self.lock:
            self.holders[key] = references

    def release(self, key: int) -> None:
        with self.lock:
            self.holders.pop(key, None)

    def path(self, relative: str) -> Path | None:
        name = asset_file_name(relative)
        for folder in (self.saved, self.pending):
            candidate = folder / name
            if candidate.is_file():
                return candidate
        return None

    def add(self, content: bytes, extension: str, name: str = "") -> str:
        name = name or f"{uuid4().hex[:16]}{extension}"
        relative = f"{ASSET_FOLDER}/{name}"
        asset_file_name(relative)
        if self.path(relative) is not None:
            raise ValueError(f"Asset file already exists: {name}")
        self.pending.mkdir(parents=True, exist_ok=True)
        (self.pending / name).write_bytes(content)
        return relative

    def held_files(self) -> set[str]:
        with self.lock:
            sources = list(self.holders.values())
        names = set[str]()
        for references in sources:
            for group in references():
                names |= group
        return names

    def settle(self, saved_files: frozenset[str]) -> None:
        with self.lock:
            held = self.held_files()
            self.saved.mkdir(parents=True, exist_ok=True)
            for name in sorted(saved_files):
                if not (self.saved / name).is_file() and (self.pending / name).is_file():
                    move_file(self.pending / name, self.saved / name)
            for path in sorted(self.saved.iterdir()):
                if path.is_file() and not path.name.startswith(".") and path.name not in saved_files:
                    if path.name in held:
                        move_file(path, self.pending / path.name)
                    else:
                        path.unlink()
            if self.pending.is_dir():
                for path in sorted(self.pending.iterdir()):
                    if path.is_file() and path.name not in held:
                        path.unlink()

    def listing_digest(self) -> str:
        digest = hashlib.sha256()
        if self.saved.is_dir():
            for path in sorted(self.saved.iterdir()):
                if path.is_file():
                    digest.update(f"{path.name}\0{path.stat().st_size}\0".encode())
        return digest.hexdigest()
