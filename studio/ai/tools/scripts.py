from __future__ import annotations

import shutil
from typing import Any

from ...project import Project, save_json
from ...scripts import MAX_SOURCE, validate_script_id, validate_script_metadata
from .replacement import exact_replace


def valid_source(source: Any) -> str:
    if not isinstance(source, str) or len(source) > MAX_SOURCE or '\x00' in source:
        raise ValueError('Invalid script source')
    return source


def apply_script_edits(project: Project, edits: list[dict[str, Any]]) -> None:
    for edit in edits:
        kind = edit['op']
        identifier = validate_script_id(edit.get('id'))
        folder = project.current / 'scripts' / identifier
        if kind == 'create_script':
            if folder.exists():
                raise ValueError('Script already exists')
            source = valid_source(edit.get('source'))
            metadata = validate_script_metadata(edit.get('metadata', {}))
            folder.mkdir(parents=True)
            (folder / 'main.py').write_text(source, encoding='utf-8')
            save_json(folder / 'script.json', metadata)
            continue
        if kind not in ('replace_script_text', 'replace_script_source', 'set_script_metadata', 'delete_script'):
            raise ValueError(f'Unsupported script operation: {kind}')
        if not (folder / 'script.json').is_file():
            raise ValueError('Script not found')
        if kind == 'delete_script':
            shutil.rmtree(folder)
        elif kind == 'set_script_metadata':
            save_json(folder / 'script.json', validate_script_metadata(edit.get('metadata', {})))
        else:
            path = folder / 'main.py'
            if kind == 'replace_script_text':
                source = exact_replace(path.read_text(encoding='utf-8'), edit.get('find'), edit.get('replace'), edit.get('all', False), f'script {identifier}')
            else:
                source = edit.get('source')
            path.write_text(valid_source(source), encoding='utf-8')
