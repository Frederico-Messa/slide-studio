from __future__ import annotations

from typing import Any

from ...languages import slide_titles
from ...notes import NOTE_KINDS, read_note
from ...project import Project, split_qmd
from ...recipes import get_recipe, list_recipes
from ...scripts import get_script, list_scripts
from .presentations import stylesheet_path
from .registry import IDENTIFIER, Tool

PREFIX = {'type': 'string', 'description': 'Optional prefix; omit it to retrieve everything.'}

READ_TOOLS: tuple[Tool, ...] = (
    Tool('list_all_facts', 'List all fact tables and fact identifiers, without values or metadata.'),
    Tool('list_all_assets', 'List all asset aliases by folder, without metadata or images.'),
    Tool('read_slide_source', 'Read the shared source of one slide, with its language groups, and its description.', {'presentation': IDENTIFIER, 'slide': IDENTIFIER}),
    Tool('read_presentation_source', 'Read the shared source of a whole presentation, with its language groups. It may be large; prefer single slides when they are enough.', {'presentation': IDENTIFIER}),
    Tool('read_facts_metadata', 'Read facts with their shared or per-language values, permanent flags, descriptions and last-verified dates. Give a table name, or table.key for one fact.', {}, {'prefix': PREFIX}),
    Tool('read_assets_metadata', 'Read asset aliases with descriptions, dates, file sizes and dimensions. Give a folder path for its descendants, or an alias for one asset.', {}, {'prefix': PREFIX}),
    Tool('read_script', 'Read the source and metadata of a script.', {'id': IDENTIFIER}),
    Tool('read_recipe', 'Read the instructions and metadata of a recipe.', {'id': IDENTIFIER}),
    Tool('read_variants', 'Read the variant configuration of a presentation.', {'presentation': IDENTIFIER}),
    Tool('read_stylesheet', 'Read the stylesheet named in the presentation source header.', {'presentation': IDENTIFIER}),
    Tool('read_note', "Read the user's note on a slide, fact table, asset folder, script or recipe. Notes are written by the user and cannot be edited through tools.",
         {'element': {'type': 'string', 'enum': list(NOTE_KINDS)}, 'id': {'type': 'string', 'description': 'Slide identifier, table name, folder path, script or recipe identifier.'}},
         {'presentation': {'type': 'string', 'description': 'Presentation identifier, required for slides.'}}),
    Tool('read_workspace_diff', 'List changed workspace files, or read unified diffs for one file or folder. Compares the working state with the last Save, or with the previous undo/redo state. Omit path to list the changed files first.', {},
         {'against': {'type': 'string', 'enum': ['saved', 'previous'], 'description': 'Comparison baseline; saved when omitted.'}, 'path': {'type': 'string', 'description': 'Workspace-relative file or folder path.'}}),
)


def workspace_index(project: Project) -> dict[str, Any]:
    with project.lock:
        presentations = list[dict[str, Any]]()
        for entry in project.presentations():
            identifier = entry['id']
            variants = project.variants(identifier)
            descriptions = project.slide_descriptions(identifier)
            presentations.append({
                'id': identifier, 'name': entry['name'], 'description': entry['description'],
                'default_variant': variants['default'],
                'variants': [{'id': key, 'name': variant['name'], 'description': variant['description']} for key, variant in variants['variants'].items()],
                'slides': [{'id': slide, 'titles': titles, 'description': descriptions.get(slide, '')} for slide, titles in slide_titles(project.source(identifier)).items()],
            })
        scripts = [{'id': entry['id'], 'name': entry['name'], 'description': entry['description']} for entry in list_scripts(project)]
        recipes = [{'id': entry['id'], 'name': entry['name'], 'description': entry['description']} for entry in list_recipes(project)]
        return {'presentations': presentations, 'scripts': scripts, 'recipes': recipes}


def check_diff_arguments(arguments: dict[str, str]) -> None:
    if arguments.get('against', 'saved') not in ('saved', 'previous'):
        raise ValueError('Invalid diff baseline')
    path = arguments.get('path')
    if path is not None and (path.startswith(('/', '\\')) or '\\' in path or any(part in ('', '.', '..') for part in path.rstrip('/').split('/'))):
        raise ValueError('Invalid workspace-relative path')


def workspace_diff(project: Project, baseline: Project, arguments: dict[str, str]) -> dict[str, Any]:
    with baseline.lock, project.lock:
        against = arguments.get('against', 'saved')
        previous = baseline.workspace if against == 'saved' else baseline.last_state
        prefix = arguments.get('path')
        changes = Project.compare_files(previous, project.current, path_prefix=prefix, include_diff=prefix is not None) if previous is not None else []
        if prefix is None:
            return {'against': against, 'changed_files': [item['path'] for item in changes], 'note': 'Give a path to read its diff.'}
        matches = [item for item in changes if item['path'] == prefix or item['path'].startswith(prefix.rstrip('/') + '/')]
        return {'against': against, 'path': prefix, 'diffs': matches} if matches else {'against': against, 'path': prefix, 'diffs': [], 'note': 'No changes under this path.'}


def list_assets(project: Project) -> dict[str, Any]:
    registry = project.assets()
    folders: dict[str, list[str]] = {'': []}

    def register(path: str) -> None:
        parts = path.split('/') if path else []
        for index in range(1, len(parts) + 1):
            folders.setdefault('/'.join(parts[:index]), [])

    for folder in registry.get('folders', []):
        register(folder)
    for alias in registry.get('assets', {}):
        parent = alias.rpartition('/')[0]
        register(parent)
        folders.setdefault(parent, []).append(alias)
    return {'folders': {folder: sorted(aliases) for folder, aliases in sorted(folders.items())}}


def facts_metadata(project: Project, prefix: str) -> dict[str, Any]:
    tables = project.facts()['categories']
    if not prefix:
        return {'facts': tables}
    if prefix in tables:
        return {'facts': {prefix: tables[prefix]}}
    table, separator, key = prefix.rpartition('.')
    if separator and table in tables and key in tables[table]:
        return {'facts': {table: {key: tables[table][key]}}}
    raise ValueError('Fact table or identifier not found')


def assets_metadata(project: Project, prefix: str) -> dict[str, Any]:
    assets = project.asset_state()['assets']
    if not prefix:
        return {'assets': assets}
    if prefix in assets:
        return {'assets': {prefix: assets[prefix]}}
    selected = {alias: entry for alias, entry in assets.items() if alias.startswith(prefix.rstrip('/') + '/')}
    if not selected and prefix.rstrip('/') not in project.assets().get('folders', []):
        raise ValueError('Asset folder or identifier not found')
    return {'assets': selected}


def read_workspace(project: Project, name: str, arguments: dict[str, str], baseline: Project) -> dict[str, Any]:
    if name == 'read_workspace_diff':
        check_diff_arguments(arguments)
        return workspace_diff(project, baseline, arguments)
    with project.lock:
        if name == 'list_all_facts':
            return {'tables': {table: list(entries) for table, entries in project.facts()['categories'].items()}}
        if name == 'list_all_assets':
            return list_assets(project)
        if name == 'read_slide_source':
            pid, slide_id = arguments['presentation'], arguments['slide']
            slide = next((item for item in split_qmd(project.source(pid))[1] if item['id'] == slide_id), None)
            if slide is None:
                raise ValueError('Slide not found')
            return {'presentation': pid, 'slide': slide_id, 'source': slide['source'], 'description': project.slide_descriptions(pid).get(slide_id, '')}
        if name == 'read_presentation_source':
            return {'presentation': arguments['presentation'], 'source': project.source(arguments['presentation'])}
        if name == 'read_stylesheet':
            pid = arguments['presentation']
            path = stylesheet_path(project.presentation_path(pid), project.source(pid))
            if not path.is_file():
                raise ValueError('The presentation has no stylesheet')
            return {'presentation': pid, 'stylesheet': {'path': path.relative_to(project.current.resolve()).as_posix(), 'source': path.read_text(encoding='utf-8')}}
        if name == 'read_variants':
            return {'variants': project.variants(arguments['presentation'])}
        if name == 'read_script':
            return get_script(project, arguments['id'])
        if name == 'read_recipe':
            return get_recipe(project, arguments['id'])
        if name == 'read_facts_metadata':
            return facts_metadata(project, arguments.get('prefix', ''))
        if name == 'read_assets_metadata':
            return assets_metadata(project, arguments.get('prefix', ''))
        if name == 'read_note':
            return {'note': read_note(project.current, arguments['element'], arguments['id'], arguments.get('presentation', ''))}
    raise ValueError(f'Unknown tool: {name}')
