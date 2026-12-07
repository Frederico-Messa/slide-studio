from __future__ import annotations

import shutil
from typing import Any

from ...project import Project, save_json
from ...recipes import validate_recipe_id, validate_recipe_instructions, validate_recipe_metadata
from .replacement import exact_replace


def apply_recipe_edits(project: Project, edits: list[dict[str, Any]]) -> None:
    for edit in edits:
        kind = edit['op']
        identifier = validate_recipe_id(edit.get('id'))
        folder = project.current / 'recipes' / identifier
        if kind == 'create_recipe':
            if folder.exists():
                raise ValueError('Recipe already exists')
            metadata = validate_recipe_metadata(edit.get('metadata', {}))
            instructions = validate_recipe_instructions(edit.get('instructions'))
            folder.mkdir(parents=True)
            save_json(folder / 'recipe.json', metadata)
            (folder / 'instructions.md').write_text(instructions, encoding='utf-8')
            continue
        if kind not in ('replace_recipe_text', 'replace_recipe_instructions', 'set_recipe_metadata', 'delete_recipe'):
            raise ValueError(f'Unsupported recipe operation: {kind}')
        if not (folder / 'recipe.json').is_file():
            raise ValueError('Recipe not found')
        if kind == 'delete_recipe':
            shutil.rmtree(folder)
        elif kind == 'set_recipe_metadata':
            save_json(folder / 'recipe.json', validate_recipe_metadata(edit.get('metadata', {})))
        else:
            path = folder / 'instructions.md'
            if kind == 'replace_recipe_text':
                instructions = exact_replace(path.read_text(encoding='utf-8'), edit.get('find'), edit.get('replace'), edit.get('all', False), f'recipe {identifier}')
            else:
                instructions = edit.get('instructions')
            path.write_text(validate_recipe_instructions(instructions), encoding='utf-8')
