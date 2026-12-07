from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from ...languages import validate_source
from ...project import SLIDE, Project, load_json, save_json, split_qmd
from ...project_shared import SOURCE_FILE
from ...variants import normalize_variants
from .replacement import exact_replace

UNSAFE_MARKUP = re.compile(r'(?im)<\s*(?:script|iframe|object|embed)\b|\{\{<|^\s*```\s*\{(?:python|bash|r|julia|ojs)\b')
UNSAFE_CSS = re.compile(r'(?i)@import\b|url\s*\(\s*[\'"]?\s*(?:https?:|//|data:)|expression\s*\(')
UNSAFE_YAML = re.compile(r'(?im)^\s*(?:filters|include-in-header|include-before-body|include-after-body|resource-path):')
DEFAULT_STYLESHEET = 'theme.css'


def slide_boundaries(document: str, slide_id: str) -> tuple[int, int]:
    matches = list(SLIDE.finditer(document))
    for index, match in enumerate(matches):
        if match.group(1) == slide_id:
            return match.start(), matches[index + 1].start() if index + 1 < len(matches) else len(document)
    raise ValueError(f'Slide not found: {slide_id}')


def check_source(original: str, proposed: str) -> None:
    if len(proposed) > 16_000_000:
        raise ValueError('Source exceeds maximum size')
    previous_header, _ = split_qmd(original)
    header, _ = split_qmd(proposed)
    if not re.search(r'(?m)^format:\s*\n  revealjs:\s*$', header) or not re.search(r'(?m)^execute:\s*\n  enabled:\s*false\s*$', header):
        raise ValueError('The source must use Reveal.js with code execution disabled')
    if len(UNSAFE_YAML.findall(header)) > len(UNSAFE_YAML.findall(previous_header)):
        raise ValueError('Rendering extensions or includes cannot be introduced by AI edits')
    if len(UNSAFE_MARKUP.findall(proposed)) > len(UNSAFE_MARKUP.findall(original)):
        raise ValueError('Executable markup and Quarto shortcodes cannot be introduced by AI edits')


def stylesheet_name(document: str) -> str | None:
    header, _ = split_qmd(document)
    match = re.search(r'(?m)^    css:[ \t]*(\S[^\n]*?)[ \t]*$', header)
    if match:
        return match.group(1)
    if re.search(r'(?m)^    css:[ \t]*$', header):
        raise ValueError('The presentation lists several stylesheets; stylesheet operations support a single css entry')
    return None


def stylesheet_path(folder: Path, document: str) -> Path:
    location = (folder / (stylesheet_name(document) or DEFAULT_STYLESHEET)).resolve()
    if not location.is_relative_to(folder.resolve()) or location.suffix != '.css':
        raise ValueError('The presentation stylesheet must be a .css file in the presentation folder')
    return location


def apply_presentation_edits(project: Project, pid: str, edits: list[dict[str, Any]]) -> None:
    folder = project.presentation_path(pid)
    original = (folder / SOURCE_FILE).read_text(encoding='utf-8')
    document = original
    variants = copy.deepcopy(project.variants(pid))
    metadata = load_json(folder / 'presentation.json', {})
    slide_descriptions = project.slide_descriptions(pid)
    stylesheet: str | None = None
    changed = set[str]()

    def current_stylesheet() -> str:
        if stylesheet is not None:
            return stylesheet
        location = stylesheet_path(folder, document)
        return location.read_text(encoding='utf-8') if location.is_file() else ''

    for edit in edits:
        kind = edit['op']
        if kind == 'replace_text':
            target = edit.get('target')
            if target not in ('slide', 'document', 'preamble', 'css'):
                raise ValueError('Invalid replacement target')
            if 'languages' in edit:
                raise ValueError('replace_text has no languages field; both languages share one source')
            replace_all = edit.get('all', False)
            if target == 'css':
                stylesheet = exact_replace(current_stylesheet(), edit.get('find'), edit.get('replace'), replace_all, 'presentation stylesheet')
                changed.add('stylesheet')
                continue
            slides = edit.get('slide_ids')
            if target == 'slide':
                if not isinstance(slides, list) or not slides or any(not isinstance(slide, str) for slide in slides) or len(slides) != len(set(slides)):
                    raise ValueError('A slide replacement requires slide_ids')
                for slide_id in slides:
                    start, end = slide_boundaries(document, slide_id)
                    document = document[:start] + exact_replace(document[start:end], edit.get('find'), edit.get('replace'), replace_all, f'slide {slide_id}') + document[end:]
            elif 'slide_ids' in edit:
                raise ValueError('slide_ids applies only to slide targets')
            elif target == 'preamble':
                preamble, _ = split_qmd(document)
                document = exact_replace(preamble, edit.get('find'), edit.get('replace'), replace_all, 'preamble') + document[len(preamble):]
            else:
                document = exact_replace(document, edit.get('find'), edit.get('replace'), replace_all, 'document')
        elif kind in ('replace_slide', 'insert_slide'):
            slide_id = edit.get('slide_id')
            source = edit.get('source')
            if not isinstance(slide_id, str) or not isinstance(source, str):
                raise ValueError('Slide operations require slide_id and source')
            prefix, _ = split_qmd(document)
            _, proposed_slides = split_qmd(prefix + source.strip() + '\n')
            if len(proposed_slides) != 1 or proposed_slides[0]['id'] != slide_id:
                raise ValueError(f'Invalid replacement slide {slide_id}')
            if kind == 'replace_slide':
                start, end = slide_boundaries(document, slide_id)
                document = document[:start] + source.strip() + '\n\n' + document[end:]
                continue
            position = edit.get('position', 'after')
            if position not in ('before', 'after', 'end'):
                raise ValueError('Invalid insertion position')
            if slide_id in [item['id'] for item in split_qmd(document)[1]]:
                raise ValueError(f'Slide already exists: {slide_id}')
            if position == 'end':
                document = document.rstrip() + '\n\n' + source.strip() + '\n'
            else:
                anchor = edit.get('anchor')
                if not isinstance(anchor, str):
                    raise ValueError('An insertion requires an anchor slide')
                start, end = slide_boundaries(document, anchor)
                offset = start if position == 'before' else end
                document = document[:offset] + source.strip() + '\n\n' + document[offset:]
        elif kind == 'delete_slide':
            slide_id = edit.get('slide_id')
            if not isinstance(slide_id, str):
                raise ValueError('Missing slide_id')
            start, end = slide_boundaries(document, slide_id)
            document = document[:start] + document[end:]
        elif kind == 'set_presentation_name':
            name = edit.get('name')
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
                raise ValueError('Invalid presentation name')
            metadata['name'] = name.strip()
            changed.add('metadata')
        elif kind == 'set_presentation_description':
            description = edit.get('description')
            if not isinstance(description, str) or len(description) > 2000:
                raise ValueError('Invalid presentation description')
            metadata['description'] = description
            changed.add('metadata')
        elif kind == 'set_slide_description':
            description = edit.get('description')
            slide_id = edit.get('slide_id')
            if not isinstance(description, str) or len(description) > 2000 or not isinstance(slide_id, str):
                raise ValueError('Invalid slide description')
            if slide_id not in [item['id'] for item in split_qmd(document)[1]]:
                raise ValueError('Slide not found')
            slide_descriptions[slide_id] = description
            changed.add('slides')
        elif kind == 'set_variants':
            if not isinstance(edit.get('value'), dict):
                raise ValueError('Invalid variants update')
            variants = copy.deepcopy(edit['value'])
            changed.add('variants')
        elif kind == 'set_variant':
            if not isinstance(edit.get('id'), str) or not isinstance(edit.get('value'), dict):
                raise ValueError('Invalid variant update')
            if edit['id'] not in variants.get('variants', {}):
                raise ValueError(f"Variant not found: {edit['id']}")
            variants['variants'][edit['id']] = copy.deepcopy(edit['value'])
            changed.add('variants')
        elif kind == 'replace_stylesheet':
            if not isinstance(edit.get('source'), str):
                raise ValueError('Invalid stylesheet replacement')
            stylesheet = edit['source']
            changed.add('stylesheet')
        else:
            raise ValueError(f'Unsupported presentation operation: {kind}')

    if stylesheet is not None and (len(stylesheet) > 200_000 or UNSAFE_CSS.search(stylesheet)):
        raise ValueError('Invalid stylesheet content')
    if 'stylesheet' in changed and stylesheet_name(document) is None:
        document = document.replace('  revealjs:\n', f'  revealjs:\n    css: {DEFAULT_STYLESHEET}\n', 1)
    slide_ids = validate_source(document)
    check_source(original, document)
    normalized = normalize_variants(variants, slide_ids)
    retained = {slide: text for slide, text in slide_descriptions.items() if slide in slide_ids}
    if document != original:
        (folder / SOURCE_FILE).write_text(document, encoding='utf-8')
    if 'stylesheet' in changed:
        stylesheet_path(folder, document).write_text(stylesheet or '', encoding='utf-8')
    if 'metadata' in changed:
        save_json(folder / 'presentation.json', metadata)
    if normalized != project.variants(pid):
        save_json(folder / 'variants.json', normalized)
    if retained != project.slide_descriptions(pid):
        save_json(folder / 'slides.json', {'descriptions': retained})
