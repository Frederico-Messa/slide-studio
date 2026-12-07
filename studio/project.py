from __future__ import annotations

import difflib
import re
import shutil
import tempfile
from pathlib import Path
from threading import RLock
from uuid import uuid4
from typing import Any, Callable

from .branding import Branding
from .project_shared import SLUG, SLIDE, LANGUAGES, MAX_HISTORY, YAML_HEADER, SOURCE_FILE, validate_folder, validate_asset_alias, load_json, save_json, split_qmd
from .languages import language_versions, slide_titles, validate_source
from .notes import copy_slide_notes, prune_notes, read_note, write_note
from .schema import check_workspace
from .project_resources import ResourceMethods
from .store import ASSET_FOLDER, AssetStore, content_digest, content_files, copy_contents, referenced_files, replace_contents

class Project(ResourceMethods):
    def __init__(self, workspace: Path, branding: Branding | None = None, store: AssetStore | None = None, staged: bool = False):
        self.branding = branding or Branding()
        self.workspace = workspace.resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.temporary = tempfile.TemporaryDirectory(prefix="slide-studio-")
        self.root = Path(self.temporary.name)
        self.staged = staged
        self.store = store or AssetStore(self.workspace / ASSET_FOLDER, self.root / "pending-assets")
        self.current = self.root / "current"
        self.current.mkdir()
        copy_contents(self.workspace, self.current)
        self.history = self.root / "history"
        self.history.mkdir()
        self.states: list[Path] = []
        self.digests: list[str] = []
        self.state_files: dict[Path, frozenset[str]] = {}
        self.position = -1
        self.revision = 0
        self.last_state: Path | None = None
        self.baseline = "" if self.staged else self.workspace_digest()
        self._validate_all()
        self._checkpoint()
        self.saved_digest = "" if self.staged else self.digest
        self.store.hold(id(self), self.held_files)

    @property
    def digest(self) -> str:
        return self.digests[self.position]

    def held_files(self) -> list[frozenset[str]]:
        with self.lock:
            return [referenced_files(self.current), *self.state_files.values()]

    def workspace_digest(self) -> str:
        return content_digest(self.workspace) + self.store.listing_digest()

    def asset_path(self, relative: str) -> Path | None:
        return self.store.path(relative)

    def close(self) -> None:
        self.store.release(id(self))
        self.temporary.cleanup()

    def _checkpoint(self) -> None:
        self.last_state = self.states[self.position] if self.position >= 0 else None
        for old in self.states[self.position + 1:]:
            self.state_files.pop(old, None)
            shutil.rmtree(old)
        self.states = self.states[:self.position + 1]
        self.digests = self.digests[:self.position + 1]
        snapshot = self.history / uuid4().hex
        copy_contents(self.current, snapshot, link_binary=True)
        self.states.append(snapshot)
        self.digests.append(content_digest(snapshot))
        self.state_files[snapshot] = referenced_files(snapshot)
        self.position += 1
        if len(self.states) > MAX_HISTORY:
            oldest = self.states.pop(0)
            self.digests.pop(0)
            self.state_files.pop(oldest, None)
            shutil.rmtree(oldest)
            self.position -= 1

    def _mutate(self, fn: Callable[[], None]) -> None:
        try:
            fn()
            prune_notes(self)
            self._validate_all()
            self._checkpoint()
            self.revision += 1
        except Exception:
            replace_contents(self.states[self.position], self.current)
            raise

    def _validate_all(self) -> None:
        check_workspace(self)
        from .scripts import get_script
        scripts_dir = self.current / "scripts"
        if scripts_dir.is_dir():
            for entry in scripts_dir.iterdir():
                if not entry.is_dir() or not SLUG.fullmatch(entry.name):
                    raise ValueError("Invalid script folder")
                get_script(self, entry.name)
        from .recipes import get_recipe
        recipes_dir = self.current / "recipes"
        if recipes_dir.is_dir():
            for entry in recipes_dir.iterdir():
                if not entry.is_dir() or not SLUG.fullmatch(entry.name):
                    raise ValueError("Invalid recipe folder")
                get_recipe(self, entry.name)
        for item in self.presentations():
            self.variants(item["id"])

    def _list_scripts(self) -> list[dict[str, Any]]:
        from .scripts import list_scripts
        return list_scripts(self)

    def _list_recipes(self) -> list[dict[str, str]]:
        from .recipes import list_recipes
        return list_recipes(self)

    def presentations(self) -> list[dict[str, str]]:
        directory = self.current / "presentations"
        if not directory.exists():
            return []
        result = []
        for entry in sorted(directory.iterdir()):
            if entry.is_dir() and SLUG.fullmatch(entry.name) and (entry / "presentation.json").is_file():
                data = load_json(entry / "presentation.json", {})
                result.append({"id": entry.name, "name": str(data.get("name", entry.name)), "description": str(data.get("description", ""))})
        return result

    def presentation_path(self, pid: str) -> Path:
        if not SLUG.fullmatch(pid):
            raise ValueError("Invalid presentation identifier")
        path = self.current / "presentations" / pid
        if not (path / "presentation.json").is_file():
            raise ValueError("Presentation not found")
        return path

    def source(self, pid: str) -> str:
        return (self.presentation_path(pid) / SOURCE_FILE).read_text(encoding="utf-8")

    def language_sources(self, pid: str) -> dict[str, str]:
        return language_versions(self.source(pid))

    def slide_ids(self, pid: str) -> list[str]:
        return validate_source(self.source(pid))

    def _presentation_id(self, name: str) -> str:
        name = name.strip()
        if not 1 <= len(name) <= 100:
            raise ValueError("Provide a presentation name (1–100 characters)")
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:55]
        if not base or not base[0].isalpha():
            base = "presentation"
        candidate = base
        suffix = 2
        while (self.current / "presentations" / candidate).exists():
            candidate = f"{base}-{suffix}"
            suffix += 1
        return candidate

    def create_presentation(self, name: str, width: int = 1280, height: int = 720) -> str:
        name = name.strip()
        if not all(type(value) is int and 320 <= value <= 8192 for value in (width, height)):
            raise ValueError("Invalid presentation dimensions")
        with self.lock:
            pid = self._presentation_id(name)

            def operation() -> None:
                directory = self.current / "presentations" / pid
                directory.mkdir(parents=True)
                from .variants import default_variants
                save_json(directory / "presentation.json", {"name": name, "description": ""})
                save_json(directory / "slides.json", {"descriptions": {"opening": ""}})
                save_json(directory / "variants.json", default_variants(width, height))
                (directory / SOURCE_FILE).write_text(YAML_HEADER + f"## {name} {{#opening}}\n", encoding="utf-8")
                (directory / "theme.css").write_text(self.branding.presentation_stylesheet(), encoding="utf-8")

            self._mutate(operation)
            return pid

    def duplicate_presentation(self, source_id: str, name: str) -> str:
        name = name.strip()
        with self.lock:
            source = self.presentation_path(source_id)
            new_id = self._presentation_id(name)

            def operation() -> None:
                destination = self.current / "presentations" / new_id
                shutil.copytree(source, destination)
                metadata_path = destination / "presentation.json"
                metadata = load_json(metadata_path, {})
                metadata["name"] = name
                save_json(metadata_path, metadata)
                copy_slide_notes(self.current, source_id, new_id)

            self._mutate(operation)
            return new_id

    def variants(self, pid: str) -> dict[str, Any]:
        from .variants import normalize_variants
        directory = self.presentation_path(pid)
        ids = self.slide_ids(pid)
        data = load_json(directory / "variants.json", {})
        return normalize_variants(data, ids)

    def update_variant(self, pid: str, key: str, variant: dict[str, Any], duplicate_from: str | None = None) -> None:
        from .variants import normalize_variants
        if not SLUG.fullmatch(key):
            raise ValueError("Invalid variant identifier")
        with self.lock:
            def operation() -> None:
                data = self.variants(pid)
                if duplicate_from is not None:
                    if key in data["variants"]:
                        raise ValueError("Variant already exists")
                    if duplicate_from not in data["variants"]:
                        raise ValueError("Source variant not found")
                elif key not in data["variants"]:
                    raise ValueError("Variant not found")
                data["variants"][key] = {"name": variant.get("name"), "description": variant.get("description", ""), "width": variant.get("width"), "height": variant.get("height"), "slide_numbers": variant.get("slide_numbers", False), "hidden_slides": variant.get("hidden_slides", [])}
                ids = self.slide_ids(pid)
                normalized = normalize_variants(data, ids)
                path = self.presentation_path(pid)
                save_json(path / "variants.json", normalized)
            self._mutate(operation)

    def set_slide_hidden(self, pid: str, variant_id: str, slide_id: str, hidden: bool) -> None:
        if type(hidden) is not bool:
            raise ValueError("Invalid visibility value")
        with self.lock:
            def operation() -> None:
                configurations = self.variants(pid)
                if variant_id not in configurations["variants"]:
                    raise ValueError("Variant not found")
                ids = self.slide_ids(pid)
                if slide_id not in ids:
                    raise ValueError("Slide not found")
                variant = configurations["variants"][variant_id]
                omitted = set(variant["hidden_slides"])
                if hidden:
                    omitted.add(slide_id)
                else:
                    omitted.discard(slide_id)
                variant["hidden_slides"] = [id for id in ids if id in omitted]
                from .variants import normalize_variants
                normalized = normalize_variants(configurations, ids)
                directory = self.presentation_path(pid)
                save_json(directory / "variants.json", normalized)
            self._mutate(operation)

    def remove_variant(self, pid: str, key: str) -> None:
        with self.lock:
            def operation() -> None:
                data = self.variants(pid)
                if key not in data["variants"]:
                    raise ValueError("Variant not found")
                if len(data["variants"]) == 1:
                    raise ValueError("Cannot remove the last variant")
                del data["variants"][key]
                if data["default"] == key:
                    data["default"] = next(iter(data["variants"]))
                path = self.presentation_path(pid)
                save_json(path / "variants.json", data)
            self._mutate(operation)

    def make_default_variant(self, pid: str, key: str) -> None:
        with self.lock:
            def operation() -> None:
                data = self.variants(pid)
                if key not in data["variants"]:
                    raise ValueError("Variant not found")
                data["default"] = key
                path = self.presentation_path(pid)
                save_json(path / "variants.json", data)
            self._mutate(operation)

    def update_presentation(self, pid: str, name: str, description: str) -> None:
        name = name.strip()
        if not 1 <= len(name) <= 100:
            raise ValueError("Provide a presentation name (1–100 characters)")
        if not isinstance(description, str) or len(description) > 2000:
            raise ValueError("Invalid description")
        with self.lock:
            def operation() -> None:
                path = self.presentation_path(pid) / "presentation.json"
                data = load_json(path, {})
                data["name"] = name
                data["description"] = description
                save_json(path, data)
            self._mutate(operation)

    def slide_descriptions(self, pid: str) -> dict[str, str]:
        data = load_json(self.presentation_path(pid) / "slides.json", {"descriptions": {}})
        return data["descriptions"]

    def note(self, kind: str, identifier: str, presentation: str = "") -> str:
        with self.lock:
            return read_note(self.current, kind, identifier, presentation)

    def set_note(self, kind: str, identifier: str, text: str, presentation: str = "") -> None:
        from .notes import KIND_FOLDERS, MissingElement, existing_elements
        with self.lock:
            element = f"{presentation}/{identifier}" if kind == "slide" else identifier
            if element not in existing_elements(self).get(KIND_FOLDERS.get(kind, ""), set()):
                raise MissingElement("The element of this note no longer exists")
            if read_note(self.current, kind, identifier, presentation) == text:
                return
            self._mutate(lambda: write_note(self.current, kind, identifier, text, presentation))

    def set_slide_description(self, pid: str, slide_id: str, description: str) -> None:
        if not isinstance(description, str) or len(description) > 2000:
            raise ValueError("Invalid description")
        with self.lock:
            def operation() -> None:
                if slide_id not in self.slide_ids(pid):
                    raise ValueError("Slide not found")
                data = {"descriptions": self.slide_descriptions(pid)}
                data["descriptions"][slide_id] = description
                save_json(self.presentation_path(pid) / "slides.json", data)
            self._mutate(operation)

    def update_source(self, pid: str, content: str) -> None:
        if not isinstance(content, str) or len(content) > 16_000_000:
            raise ValueError("Invalid source size")
        prefix, _ = split_qmd(content)
        if not re.search(r"(?m)^format:\s*\n  revealjs:\s*$", prefix) or not re.search(r"(?m)^execute:\s*\n  enabled:\s*false\s*$", prefix):
            raise ValueError("Source must use Reveal.js with code execution disabled")
        validate_source(content)
        with self.lock:
            def operation() -> None:
                (self.presentation_path(pid) / SOURCE_FILE).write_text(content, encoding="utf-8")
            self._mutate(operation)

    def remove_presentation(self, pid: str) -> None:
        with self.lock:
            self._mutate(lambda: shutil.rmtree(self.presentation_path(pid)))

    def history_move(self, direction: int) -> bool:
        with self.lock:
            next_index = self.position + direction
            if not 0 <= next_index < len(self.states):
                return False
            self.last_state = self.states[self.position]
            self.position = next_index
            replace_contents(self.states[self.position], self.current)
            self.revision += 1
            return True

    @staticmethod
    def compare_files(old_root: Path, new_root: Path, path_prefix: str | None = None, include_diff: bool = True) -> list[dict[str, str]]:
        files = set(content_files(old_root)) | set(content_files(new_root))
        result: list[dict[str, str]] = []
        for file in sorted(files):
            if path_prefix is not None and file != path_prefix and not file.startswith(path_prefix.rstrip('/') + '/'):
                continue
            old = old_root / file
            new = new_root / file
            if old.is_file() and new.is_file() and old.read_bytes() == new.read_bytes():
                continue
            if not include_diff:
                result.append({"path": file})
                continue
            if Path(file).suffix.lower() not in (".qmd", ".json", ".css", ".md", ".txt", ".yml", ".yaml", ".py"):
                result.append({"path": file, "diff": "Binary asset changed"})
                continue
            before = old.read_text(encoding="utf-8").splitlines(keepends=True) if old.is_file() else []
            after = new.read_text(encoding="utf-8").splitlines(keepends=True) if new.is_file() else []
            diff = "".join(difflib.unified_diff(before, after, fromfile="before/" + file, tofile="current/" + file))
            result.append({"path": file, "diff": diff})
        return result

    def diffs(self) -> list[dict[str, str]]:
        with self.lock:
            return self.compare_files(self.workspace, self.current)

    def preceding_diffs(self) -> list[dict[str, str]]:
        with self.lock:
            if self.last_state is None:
                return []
            return self.compare_files(self.last_state, self.current)

    def save(self) -> None:
        with self.lock:
            if self.workspace_digest() != self.baseline:
                raise ValueError("Workspace changed outside the app. Restart before saving to avoid overwriting those changes")
            self.store.settle(referenced_files(self.current))
            replace_contents(self.current, self.workspace)
            self.baseline = self.workspace_digest()
            self.saved_digest = self.digest

    def reload_saved(self) -> None:
        with self.lock:
            for snapshot in self.states:
                shutil.rmtree(snapshot)
            self.states, self.digests, self.state_files = [], [], {}
            self.position = -1
            replace_contents(self.workspace, self.current)
            self.baseline = self.workspace_digest()
            self._validate_all()
            self._checkpoint()
            self.saved_digest = self.digest
            self.revision += 1

    def state(self, pid: str | None = None) -> dict[str, Any]:
        with self.lock:
            asset_details = self.asset_state()["assets"]
            result = {
                "revision": self.revision,
                "presentations": self.presentations(),
                "facts": self.facts(),
                "assets": self.assets(),
                "assetDetails": {alias: {"bytes": entry["bytes"], "width": entry["width"], "height": entry["height"]} for alias, entry in asset_details.items()},
                "assetSizes": {alias: entry["bytes"] for alias, entry in asset_details.items()},
                "usage": self.usage(),
                "dirty": self.digest != self.saved_digest,
                "canUndo": self.position > 0,
                "canRedo": self.position < len(self.states) - 1,
                "scripts": self._list_scripts(),
                "recipes": self._list_recipes(),
            }
            if pid and any(item["id"] == pid for item in result["presentations"]):
                source = self.source(pid)
                result["allSlides"] = validate_source(source)
                result["variants"] = self.variants(pid)
                titles = slide_titles(source)
                result["slideLabels"] = {language: {slide: title[language] for slide, title in titles.items()} for language in LANGUAGES}
                result["slideDescriptions"] = self.slide_descriptions(pid)
                result["slides"] = result["allSlides"]
                result["source"] = source
            return result
