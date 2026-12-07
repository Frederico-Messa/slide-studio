from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from .project_shared import SLUG, load_json, split_qmd, validate_folder, validate_table_name

if TYPE_CHECKING:
    from .project import Project

NOTES_FOLDER = "notes"
NOTE_KINDS = ("slide", "fact_table", "asset_folder", "script", "recipe")
MAX_NOTE = 200_000


class MissingElement(LookupError):
    pass


KIND_FOLDERS = {"slide": "presentations", "fact_table": "facts", "asset_folder": "assets", "script": "scripts", "recipe": "recipes"}


def note_path(root: Path, kind: str, identifier: str, presentation: str = "") -> Path:
    if kind not in NOTE_KINDS:
        raise ValueError("Unknown note element")
    if kind == "slide":
        if not SLUG.fullmatch(presentation) or not SLUG.fullmatch(identifier):
            raise ValueError("Invalid slide")
        relative = f"{presentation}/{identifier}"
    elif kind == "fact_table":
        relative = validate_table_name(identifier)
    elif kind == "asset_folder":
        relative = validate_folder(identifier)
    elif not SLUG.fullmatch(identifier):
        raise ValueError("Invalid identifier")
    else:
        relative = identifier
    return root / NOTES_FOLDER / KIND_FOLDERS[kind] / f"{relative}.txt"


def read_note(root: Path, kind: str, identifier: str, presentation: str = "") -> str:
    path = note_path(root, kind, identifier, presentation)
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def write_note(root: Path, kind: str, identifier: str, text: str, presentation: str = "") -> None:
    if not isinstance(text, str) or len(text) > MAX_NOTE or "\x00" in text:
        raise ValueError("Invalid note")
    path = note_path(root, kind, identifier, presentation)
    if text.strip():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    else:
        path.unlink(missing_ok=True)
        remove_empty_folders(path.parent, root / NOTES_FOLDER)


def move_notes(root: Path, kind: str, old: str, new: str, presentation: str = "") -> None:
    source = note_path(root, kind, old, presentation)
    destination = note_path(root, kind, new, presentation)
    moves = [(source, destination)]
    if kind == "asset_folder":
        moves.append((source.with_suffix(""), destination.with_suffix("")))
    for origin, target in moves:
        if origin.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(origin, target)
            remove_empty_folders(origin.parent, root / NOTES_FOLDER)


def copy_slide_notes(root: Path, source_presentation: str, destination_presentation: str) -> None:
    folder = root / NOTES_FOLDER / KIND_FOLDERS["slide"]
    if (folder / source_presentation).is_dir():
        shutil.copytree(folder / source_presentation, folder / destination_presentation)


def remove_empty_folders(folder: Path, limit: Path) -> None:
    while folder != limit and folder.is_relative_to(limit) and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def existing_elements(project: Project) -> dict[str, set[str]]:
    root = project.current
    slides = set[str]()
    for presentation in project.presentations():
        folder = project.presentation_path(presentation["id"])
        _, entries = split_qmd((folder / "source.qmd").read_text(encoding="utf-8"))
        slides.update(f"{presentation['id']}/{entry['id']}" for entry in entries)
    assets = load_json(root / "assets.json", {"assets": {}, "folders": []})
    folders = set(assets.get("folders", []))
    for alias in assets.get("assets", {}):
        parts = alias.split("/")[:-1]
        folders.update("/".join(parts[:index]) for index in range(1, len(parts) + 1))
    return {
        "presentations": slides,
        "facts": set(load_json(root / "facts.json", {"categories": {}}).get("categories", {})),
        "assets": folders,
        "scripts": {path.parent.name for path in (root / "scripts").glob("*/script.json")},
        "recipes": {path.parent.name for path in (root / "recipes").glob("*/recipe.json")},
    }


def prune_notes(project: Project) -> None:
    folder = project.current / NOTES_FOLDER
    if not folder.is_dir():
        return
    elements = existing_elements(project)
    for path in [path for path in folder.rglob("*") if not path.is_dir()]:
        relative = path.relative_to(folder)
        kind_folder = relative.parts[0]
        identifier = relative.relative_to(kind_folder).with_suffix("").as_posix() if len(relative.parts) > 1 else ""
        if kind_folder not in elements or path.suffix != ".txt" or identifier not in elements[kind_folder]:
            path.unlink()
    for path in sorted((path for path in folder.rglob("*") if path.is_dir()), key=lambda item: len(item.parts), reverse=True):
        if not any(path.iterdir()):
            path.rmdir()
    if not any(folder.iterdir()):
        folder.rmdir()
