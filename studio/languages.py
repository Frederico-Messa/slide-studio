from __future__ import annotations

import re

from .project_shared import LANGUAGES, split_qmd

LANGUAGE_MARKER = re.compile(r"\{\{(" + "|".join(re.escape(language) for language in LANGUAGES) + r"|/)\}\}")


def line_number(text: str, offset: int, first_line: int = 1) -> int:
    return first_line + text.count("\n", 0, offset)


def expand_language(text: str, language: str, first_line: int = 1) -> str:
    if language not in LANGUAGES:
        raise ValueError("Invalid language")
    parts = list[str]()
    position = 0
    group_start: int | None = None
    current: str | None = None
    seen = set[str]()
    for marker in LANGUAGE_MARKER.finditer(text):
        segment = text[position:marker.start()]
        if group_start is None or current == language:
            parts.append(segment)
        position = marker.end()
        name = marker.group(1)
        line = line_number(text, marker.start(), first_line)
        if name == "/":
            if group_start is None:
                raise ValueError(f"Line {line}: {{{{/}}}} closes no language group")
            missing = [item for item in LANGUAGES if item not in seen]
            if missing:
                raise ValueError(f"Line {line}: language group lacks " + ", ".join("{{" + item + "}}" for item in missing))
            group_start = None
            current = None
            seen.clear()
        else:
            if name in seen:
                raise ValueError(f"Line {line}: {{{{{name}}}}} repeats a language of the group opened on line {line_number(text, group_start, first_line)}; close that group with {{{{/}}}} first, since groups cannot be nested")
            if group_start is None:
                group_start = marker.start()
            seen.add(name)
            current = name
    if group_start is not None:
        raise ValueError(f"Line {line_number(text, group_start, first_line)}: language group is not closed with {{{{/}}}}")
    parts.append(text[position:])
    return "".join(parts)


def language_group_spans(text: str) -> list[tuple[int, int]]:
    spans = list[tuple[int, int]]()
    start: int | None = None
    for marker in LANGUAGE_MARKER.finditer(text):
        if marker.group(1) == "/":
            if start is not None:
                spans.append((start, marker.end()))
            start = None
        elif start is None:
            start = marker.start()
    return spans


def language_versions(text: str, first_line: int = 1) -> dict[str, str]:
    return {language: expand_language(text, language, first_line) for language in LANGUAGES}


def validate_source(text: str) -> list[str]:
    header, slides = split_qmd(text)
    language_versions(header)
    body_start = len(header)
    for slide in slides:
        offset = text.index(slide["source"], body_start)
        try:
            language_versions(slide["source"], line_number(text, offset))
        except ValueError as exc:
            raise ValueError(f"Slide {slide['id']}: {exc}") from None
        body_start = offset + len(slide["source"])
    ids = [slide["id"] for slide in slides]
    for language, version in language_versions(text).items():
        if [slide["id"] for slide in split_qmd(version)[1]] != ids:
            raise ValueError(f"Language markers change the slide headings in {language}")
    return ids


def slide_titles(text: str) -> dict[str, dict[str, str]]:
    titles = dict[str, dict[str, str]]()
    for slide in split_qmd(text)[1]:
        heading = slide["source"].splitlines()[0]
        label = re.sub(r"\s*\{#[^}]+\}\s*$", "", heading[3:])
        try:
            titles[slide["id"]] = {language: expand_language(label, language).strip() for language in LANGUAGES}
        except ValueError:
            titles[slide["id"]] = {language: label.strip() for language in LANGUAGES}
    return titles
