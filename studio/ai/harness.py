from __future__ import annotations

from functools import cache
from pathlib import Path
from string import Template

PROMPTS = Path(__file__).resolve().parent / 'prompts'
SYSTEM_PARTS = ('application', 'conversation')
EDIT_PART = 'editing'
READ_PART = 'reading'
MESSAGES = {
    'workspace-index': {'index'},
    'selection': {'selection', 'message'},
    'recipe': {'name', 'instructions'},
    'changes': {'answer', 'files'},
    'images-follow': set[str](),
    'rendered-slide': {'presentation', 'variant', 'language', 'slide'},
    'rendered-slides': set[str](),
}


@cache
def template(relative: str) -> Template:
    return Template((PROMPTS / relative).read_text(encoding='utf-8'))


def fill(relative: str, values: dict[str, str]) -> str:
    text = template(relative)
    expected = set(text.get_identifiers())
    if expected != set(values):
        raise ValueError(f'{relative} expects placeholders {sorted(expected)}, not {sorted(values)}')
    return text.substitute(values).strip()


def system_prompt(allow_edit: bool, application: str, languages: list[str], rounds: int, calls: int) -> str:
    values = {
        'application': {'application': application, 'languages': ', '.join(languages)},
        'conversation': {'rounds': str(rounds), 'calls': str(calls)},
    }
    parts = [fill(f'system/{name}.md', values[name]) for name in SYSTEM_PARTS]
    parts.append(fill(f'system/{EDIT_PART if allow_edit else READ_PART}.md', {}))
    return '\n\n'.join(parts)


def message(kind: str, /, **values: str) -> str:
    if kind not in MESSAGES:
        raise ValueError(f'Unknown message template: {kind}')
    return fill(f'messages/{kind}.md', values)


def prompt_files() -> set[str]:
    return {path.relative_to(PROMPTS).as_posix() for path in PROMPTS.rglob('*.md')}


def used_prompt_files() -> set[str]:
    return {f'system/{name}.md' for name in (*SYSTEM_PARTS, EDIT_PART, READ_PART)} | {f'messages/{name}.md' for name in MESSAGES}
