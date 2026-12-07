from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from .dates import optional_date
from typing import Any

SLUG = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
SLIDE = re.compile(r"(?m)^## [^\n]*?\{#([a-z][a-z0-9_-]*)\}[ \t]*$")
LANGUAGES = ("pt-BR", "en")
SOURCE_FILE = "source.qmd"
MAX_HISTORY = 100


def validate_folder(name: str) -> str:
    if not isinstance(name, str) or len(name) > 220 or not name or any(not component or component in (".", "..") or len(component) > 60 or any(char in component for char in "\\{}:\r\n") for component in name.split("/")):
        raise ValueError("Invalid category path")
    return name


def validate_table_name(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name) <= 60 or name != name.strip() or any(char in name for char in ".{}/\\\r\n\x00"):
        raise ValueError("Fact table names have 1–60 characters, without surrounding spaces or . { } / \\")
    return name


def validate_asset_alias(alias: str) -> str:
    if not isinstance(alias, str):
        raise ValueError("Invalid asset identifier")
    folder, separator, basename = alias.rpartition("/")
    if separator:
        validate_folder(folder)
    if not SLUG.fullmatch(basename):
        raise ValueError("Asset basename must be a lowercase identifier")
    return alias


def fact_entry(fields: dict[str, Any]) -> dict[str, Any]:
    values = fields.get("values")
    value = fields.get("value")
    permanent = fields.get("permanent", False)
    updated = fields.get("updated") or None
    description = fields.get("description", "")
    if not isinstance(permanent, bool) or not (updated is None or isinstance(updated, str)) or not isinstance(description, str):
        raise ValueError("Invalid fact fields")
    optional_date(updated)
    if values is None:
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError("Fact value must be a string")
        content: dict[str, Any] = {"value": value}
    else:
        if value is not None:
            raise ValueError("Give a fact either one value or per-language values")
        if not isinstance(values, dict) or set(values) != set(LANGUAGES) or not all(isinstance(text, str) for text in values.values()):
            raise ValueError("Per-language fact values need one string for each language: " + ", ".join(LANGUAGES))
        content = {"values": {language: values[language] for language in LANGUAGES}}
    return content | {"permanent": permanent, "updated": updated, "description": description}


def fact_text(fact: dict[str, Any], language: str) -> str:
    values = fact.get("values")
    return str(values.get(language, "")) if isinstance(values, dict) else str(fact.get("value", ""))

YAML_HEADER = """---
format:
  revealjs:
    theme: simple
    css: theme.css
    slide-level: 2
    slide-number: c/t
    transition: none
    controls: true
    hash: true
    pdf-separate-fragments: false
execute:
  enabled: false
---

"""


def load_json(path: Path, fallback: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return copy.deepcopy(fallback)
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Invalid JSON object: {path.name}")
    return value


def save_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def split_qmd(text: str) -> tuple[str, list[dict[str, str]]]:
    if not text.startswith("---\n"):
        raise ValueError("Presentation is missing its YAML header")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValueError("Presentation has an invalid YAML header")
    prefix = text[:end + 5]
    body = text[end + 5:].strip()
    matches = list(SLIDE.finditer(body))
    if not matches or body[:matches[0].start()].strip():
        raise ValueError("Presentation must contain slides with '## Title {#slide-id}' headings")
    slides = []
    for index, match in enumerate(matches):
        finish = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        slides.append({"id": match.group(1), "source": body[match.start():finish].strip()})
    ids = [slide["id"] for slide in slides]
    if len(set(ids)) != len(ids):
        raise ValueError("Slide identifiers must be unique")
    return prefix, slides
