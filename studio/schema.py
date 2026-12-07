from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Union

from .dates import check_date
from .project_shared import LANGUAGES, SLUG
from .store import asset_file_name

if TYPE_CHECKING:
    from .project import Project

Item = Union[str, "Document", "Field", None]


@dataclass(frozen=True)
class Field:
    name: str
    kind: str
    description: str
    required: bool = True
    item: Item = None


@dataclass(frozen=True)
class Document:
    title: str
    location: str
    fields: tuple[Field, ...] = field(default_factory=tuple)


PRESENTATION = Document('Presentation', 'presentations/<id>/presentation.json', (
    Field('name', 'string', 'Presentation name, 1–100 characters.'),
    Field('description', 'string', 'Description, up to 2,000 characters.', required=False),
))
SLIDES = Document('Slides', 'presentations/<id>/slides.json', (
    Field('descriptions', 'map', 'Slide descriptions by slide identifier, up to 2,000 characters each, shared by both languages.', item='string'),
))
VARIANT = Document('Variant', 'each entry of variants', (
    Field('name', 'string', 'Variant name, 1–80 characters.'),
    Field('description', 'string', 'Description, up to 2,000 characters.'),
    Field('width', 'integer', 'Slide width in pixels, 320–8192.'),
    Field('height', 'integer', 'Slide height in pixels, 320–8192.'),
    Field('slide_numbers', 'boolean', 'Whether slides show their number, counting only the visible slides; false when absent.', required=False),
    Field('hidden_slides', 'list', 'Identifiers of the slides this variant hides. At least one slide stays visible.', required=False, item='string'),
))
VARIANTS = Document('Variants', 'presentations/<id>/variants.json', (
    Field('default', 'string', 'Identifier of the default variant.'),
    Field('variants', 'map', 'Variants by identifier, a lowercase identifier. At least one.', item=VARIANT),
))
FACT_VALUES = Document('Fact values', 'values of a fact', tuple(Field(language, 'string', f'Text in {language}.') for language in LANGUAGES))
FACT = Document('Fact', 'each fact of a table', (
    Field('value', 'string', 'Text used by both languages. A fact has either value or values.', required=False),
    Field('values', 'object', 'Text for each language: ' + ', '.join(f'`{language}`' for language in LANGUAGES) + '.', required=False, item=FACT_VALUES),
    Field('permanent', 'boolean', 'Marks data not expected to change, such as a founding year; false when absent.', required=False),
    Field('description', 'string', 'What the fact holds.', required=False),
    Field('updated', 'date', 'Date the value was last verified, or null.', required=False),
))
FACTS = Document('Facts', 'facts.json', (
    Field('categories', 'map', 'Fact tables by name, each mapping fact keys (lowercase identifiers) to facts. Table names have 1–60 characters, without `.`, `{`, `}`, `/` or `\\`.', item=Field('table', 'map', 'Facts by key.', item=FACT)),
))
ASSET = Document('Asset', 'each entry of assets', (
    Field('file', 'string', 'Image file in the asset store: `assets/` followed by a file name of letters, digits, `.`, `_` and `-`.'),
    Field('description', 'string', 'What the image shows.'),
    Field('category', 'string', 'Folder of the asset; the alias without its last component.'),
    Field('updated', 'date', 'Date the asset was last updated, or null.'),
))
ASSETS = Document('Assets', 'assets.json', (
    Field('assets', 'map', 'Assets by alias, such as `Folder/subfolder/name`; the last component is a lowercase identifier.', item=ASSET),
    Field('folders', 'list', 'Folder paths, including empty folders.', item='string'),
))
SCRIPT_PARAMETER = Document('Script parameter', 'each entry of parameters', (
    Field('name', 'string', 'Parameter identifier, a lowercase identifier.'),
    Field('label', 'string', 'Label shown in the run dialog, up to 100 characters; the name when absent.', required=False),
    Field('type', 'string', '`text`, `number` or `boolean`; text when absent.', required=False),
    Field('default', 'scalar', 'Default value, or null.', required=False),
    Field('required', 'boolean', 'Whether a value must be given; false when absent.', required=False),
))
SCRIPT = Document('Script', 'scripts/<id>/script.json', (
    Field('name', 'string', 'Script name, 1–100 characters.'),
    Field('description', 'string', 'Description, up to 2,000 characters.', required=False),
    Field('parameters', 'list', 'Up to 30 parameters.', required=False, item=SCRIPT_PARAMETER),
))
RECIPE = Document('Recipe', 'recipes/<id>/recipe.json', (
    Field('name', 'string', 'Recipe name, 1–100 characters.'),
    Field('description', 'string', 'Description, up to 2,000 characters.', required=False),
))
DOCUMENTS = (PRESENTATION, SLIDES, VARIANTS, VARIANT, FACTS, FACT, FACT_VALUES, ASSETS, ASSET, SCRIPT, SCRIPT_PARAMETER, RECIPE)


def check(document: Document, data: Any, where: str) -> None:
    if not isinstance(data, dict):
        raise ValueError(f'{where} must be a JSON object')
    known = {item.name for item in document.fields}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ValueError(f'{where}: unknown field {unknown[0]!r}')
    for item in document.fields:
        if item.name in data:
            check_value(item.kind, item.item, data[item.name], f'{where}, {item.name}')
        elif item.required:
            raise ValueError(f'{where}: missing field {item.name!r}')


def check_value(kind: str, item: Item, value: Any, where: str) -> None:
    valid = {
        'string': isinstance(value, str),
        'integer': type(value) is int,
        'boolean': type(value) is bool,
        'scalar': value is None or type(value) in (str, int, float, bool),
        'list': isinstance(value, list),
        'map': isinstance(value, dict) and all(isinstance(key, str) for key in value),
        'object': isinstance(value, dict),
        'date': value is None or isinstance(value, str),
    }[kind]
    if not valid:
        raise ValueError(f'{where} must be {"a date or null" if kind == "date" else ("an " if kind[0] in "aeiou" else "a ") + kind}')
    if kind == 'date' and value:
        try:
            check_date(value)
        except ValueError as exc:
            raise ValueError(f'{where}: {exc}') from exc
    if kind == 'object' and isinstance(item, Document):
        check(item, value, where)
    elif kind in ('list', 'map'):
        entries = enumerate(value) if kind == 'list' else value.items()
        for key, entry in entries:
            label = f'{where}[{key}]' if kind == 'list' else f'{where} {key!r}'
            if isinstance(item, Document):
                check(item, entry, label)
            elif isinstance(item, Field):
                check_value(item.kind, item.item, entry, label)
            elif isinstance(item, str):
                check_value(item, None, entry, label)


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8'))


def check_workspace(project: Project) -> None:
    root = project.current
    for path, document in ((root / 'facts.json', FACTS), (root / 'assets.json', ASSETS)):
        if path.is_file():
            data = read(path)
            check(document, data, path.name)
            if document is ASSETS:
                for alias, entry in data['assets'].items():
                    try:
                        asset_file_name(entry['file'])
                    except ValueError as exc:
                        raise ValueError(f'assets.json {alias!r}, file must be assets/ followed by a file name') from exc
    for presentation in project.presentations():
        folder = project.presentation_path(presentation['id'])
        for name, document in (('presentation.json', PRESENTATION), ('slides.json', SLIDES), ('variants.json', VARIANTS)):
            if (folder / name).is_file():
                check(document, read(folder / name), f'presentations/{folder.name}/{name}')
    for kind, name, document in (('scripts', 'script.json', SCRIPT), ('recipes', 'recipe.json', RECIPE)):
        for path in sorted((root / kind).glob(f'*/{name}')):
            if SLUG.fullmatch(path.parent.name):
                check(document, read(path), f'{kind}/{path.parent.name}/{name}')


LABELS = {'string': 'string', 'integer': 'integer', 'boolean': 'boolean', 'scalar': 'string, number, boolean or null', 'date': 'date or null', 'object': 'object'}


def kind_label(kind: str, item: Item) -> str:
    if kind in ('list', 'map'):
        inner = item.title.lower() if isinstance(item, Document) else kind_label(item.kind, item.item) if isinstance(item, Field) else kind_label(str(item), None)
        return f'list of: {inner}' if kind == 'list' else f'object of: {inner}'
    if kind == 'object' and isinstance(item, Document):
        return item.title.lower()
    return LABELS[kind]


def field_table(document: Document) -> str:
    lines = ['| Field | Type | Required | Meaning |', '| --- | --- | --- | --- |']
    for item in document.fields:
        lines.append(f'| `{item.name}` | {kind_label(item.kind, item.item)} | {"yes" if item.required else "no"} | {item.description} |')
    return '\n'.join(lines)


TABLE = re.compile(r'(<!-- fields: (?P<title>[^>]+?) -->\n)(.*?)(\n<!-- /fields -->)', re.DOTALL)


def document_tables(text: str) -> str:
    documents = {document.title: document for document in DOCUMENTS}

    def replace(match: re.Match[str]) -> str:
        return match.group(1) + field_table(documents[match.group('title')]) + match.group(4)

    return TABLE.sub(replace, text)


if __name__ == '__main__':
    reference = Path(__file__).resolve().parents[1] / 'docs' / 'workspace.md'
    reference.write_text(document_tables(reference.read_text(encoding='utf-8')), encoding='utf-8')
