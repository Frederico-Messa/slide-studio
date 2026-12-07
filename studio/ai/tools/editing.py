from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ...project import Project
from ...store import content_digest
from .assets import apply_asset_edits
from .facts import apply_fact_edits
from .presentations import apply_presentation_edits
from .recipes import apply_recipe_edits
from .scripts import apply_script_edits

MAX_EDITS = 1000


@dataclass(frozen=True)
class Operation:
    family: str
    fields: str
    effect: str


OPERATIONS: dict[str, Operation] = {
    'replace_text': Operation('presentations', 'presentation, target:slide|document|preamble|css, find, replace, slide_ids (slide target only), all?', 'Replace exact text in the listed slides, the whole shared source, its YAML preamble, or the presentation stylesheet. The text must match exactly; use all=true for several occurrences.'),
    'replace_slide': Operation('presentations', 'presentation, slide_id, source', 'Replace a complete slide, including its language groups, keeping its identifier.'),
    'insert_slide': Operation('presentations', 'presentation, slide_id, anchor?, position:before|after|end, source', 'Insert a new slide whose source covers both languages.'),
    'delete_slide': Operation('presentations', 'presentation, slide_id', 'Delete a slide.'),
    'set_presentation_name': Operation('presentations', 'presentation, name', 'Change the presentation name.'),
    'set_presentation_description': Operation('presentations', 'presentation, description', 'Change the presentation description.'),
    'set_slide_description': Operation('presentations', 'presentation, slide_id, description', 'Set the slide description, shared by both languages.'),
    'set_variant': Operation('presentations', 'presentation, id, value:{name,description,width,height,slide_numbers,hidden_slides}', 'Replace an existing variant.'),
    'set_variants': Operation('presentations', 'presentation, value:{default,variants}', 'Replace the whole variant configuration.'),
    'replace_stylesheet': Operation('presentations', 'presentation, source', 'Replace the presentation stylesheet named in the source header, or create theme.css when the header names none.'),
    'create_table': Operation('facts', 'table', 'Create a fact table.'),
    'delete_table': Operation('facts', 'table', 'Delete a fact table; references to its facts remain unresolved.'),
    'rename_table': Operation('facts', 'table, new_table', 'Rename a fact table and update all references.'),
    'set_fact': Operation('facts', 'table, key, value | values:{pt-BR,en}, permanent?, updated?, description?', 'Create or replace a fact. Give value when both languages use the same text, or values with one text per language. Set permanent to true for data not expected to change, such as founding years.'),
    'rename_fact': Operation('facts', 'table, key, new_key', 'Rename a fact and update all references.'),
    'delete_fact': Operation('facts', 'table, key', 'Delete a fact; its references remain unresolved.'),
    'merge_facts': Operation('facts', 'entries:[{category,key},...], survivor:{category,key}', "Keep the survivor's value and metadata, delete the other facts and point their references to the survivor."),
    'create_folder': Operation('assets', 'folder', 'Create an asset folder.'),
    'delete_folder': Operation('assets', 'folder', 'Delete an asset folder and everything in it; references to its assets remain unresolved.'),
    'copy_asset': Operation('assets', 'alias, from_alias, description?', "Register a new asset that uses an existing asset's image."),
    'set_asset_metadata': Operation('assets', 'alias, description?, updated?', 'Change the description or the date an asset was last updated.'),
    'move_asset': Operation('assets', 'alias, destination', 'Rename or move an asset and update all references.'),
    'delete_asset': Operation('assets', 'alias', 'Delete an asset; its references remain unresolved.'),
    'use_asset_image': Operation('assets', 'alias, from_alias', "Make an asset use another asset's image."),
    'merge_assets': Operation('assets', 'aliases:[...], survivor', "Keep the survivor's image and metadata, delete the other assets and point their references to the survivor."),
    'create_script': Operation('scripts', 'id, source, metadata:{name,description,parameters}', 'Create a Python script.'),
    'replace_script_text': Operation('scripts', 'id, find, replace, all?', 'Replace exact text in a script.'),
    'replace_script_source': Operation('scripts', 'id, source', 'Replace the complete source of a script.'),
    'set_script_metadata': Operation('scripts', 'id, metadata:{name,description,parameters}', 'Replace the metadata of a script.'),
    'delete_script': Operation('scripts', 'id', 'Delete a script.'),
    'create_recipe': Operation('recipes', 'id, instructions, metadata:{name,description}', 'Create a recipe.'),
    'replace_recipe_text': Operation('recipes', 'id, find, replace, all?', 'Replace exact text in recipe instructions.'),
    'replace_recipe_instructions': Operation('recipes', 'id, instructions', 'Replace the complete instructions of a recipe.'),
    'set_recipe_metadata': Operation('recipes', 'id, metadata:{name,description}', 'Replace the metadata of a recipe.'),
    'delete_recipe': Operation('recipes', 'id', 'Delete a recipe.'),
}

APPLIERS: dict[str, Callable[[Project, list[dict[str, Any]]], None]] = {
    'facts': apply_fact_edits,
    'assets': apply_asset_edits,
    'scripts': apply_script_edits,
    'recipes': apply_recipe_edits,
}




def operation_groups(edits: Any) -> list[tuple[str, str, list[dict[str, Any]]]]:
    if not isinstance(edits, list) or not 1 <= len(edits) <= MAX_EDITS:
        raise ValueError(f'Provide 1–{MAX_EDITS} edit operations')
    groups = list[tuple[str, str, list[dict[str, Any]]]]()
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            raise ValueError(f'Edit {index} must be an object')
        operation = OPERATIONS.get(edit.get('op'))
        if operation is None:
            raise ValueError(f"Edit {index} has an unknown operation: {edit.get('op')}")
        presentation = ''
        if operation.family == 'presentations':
            presentation = edit.get('presentation')
            if not isinstance(presentation, str) or not presentation:
                raise ValueError(f'Edit {index} must identify its presentation')
        if groups and groups[-1][:2] == (operation.family, presentation):
            groups[-1][2].append(edit)
        else:
            groups.append((operation.family, presentation, [edit]))
    return groups


def apply_operations(project: Project, edits: Any) -> None:
    groups = operation_groups(edits)

    def operation() -> None:
        before = project.digest
        for family, presentation, group in groups:
            if family == 'presentations':
                apply_presentation_edits(project, presentation, group)
            else:
                APPLIERS[family](project, group)
        if content_digest(project.current) == before:
            raise ValueError('The operations did not change the workspace')

    with project.lock:
        project._mutate(operation)


def operations_reference() -> str:
    return '\n'.join(f'- {name} {{{operation.fields}}}: {operation.effect}' for name, operation in OPERATIONS.items())
