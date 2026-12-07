from __future__ import annotations

from datetime import date
from typing import Any

from ...dates import optional_date
from ...merging import merge_asset_entries
from ...project import Project, save_json, validate_asset_alias, validate_folder


def register_folders(assets: dict[str, Any], folder: str) -> None:
    parts = folder.split('/') if folder else []
    assets['folders'] = sorted(set(assets.get('folders', [])) | {'/'.join(parts[:index]) for index in range(1, len(parts) + 1)})


def apply_asset_edits(project: Project, edits: list[dict[str, Any]]) -> None:
    assets = project.assets()
    entries = assets.setdefault('assets', {})
    for edit in edits:
        kind = edit['op']
        if kind == 'merge_assets':
            merge_asset_entries(project, assets, edit.get('aliases'), edit.get('survivor'))
            continue
        if kind in ('create_folder', 'delete_folder'):
            folder = validate_folder(edit.get('folder'))
            if kind == 'create_folder':
                if folder in assets.get('folders', []):
                    raise ValueError('Folder already exists')
                register_folders(assets, folder)
                continue
            if folder not in assets.get('folders', []):
                raise ValueError('Folder not found')
            for key in [key for key in entries if key.startswith(folder + '/')]:
                del entries[key]
            assets['folders'] = [item for item in assets['folders'] if item != folder and not item.startswith(folder + '/')]
            continue
        if kind not in ('set_asset_metadata', 'move_asset', 'delete_asset', 'use_asset_image', 'copy_asset'):
            raise ValueError(f'Unsupported asset operation: {kind}')
        alias = validate_asset_alias(edit.get('alias'))
        if kind == 'copy_asset':
            source = edit.get('from_alias')
            if source not in entries or alias in entries:
                raise ValueError('Invalid asset source or destination')
            entries[alias] = {**entries[source], 'description': str(edit.get('description', '')), 'category': alias.rpartition('/')[0]}
            register_folders(assets, entries[alias]['category'])
            continue
        if alias not in entries:
            raise ValueError(f'Asset not found: {alias}')
        if kind == 'set_asset_metadata':
            if not any(key in edit for key in ('description', 'updated')):
                raise ValueError('No asset metadata provided')
            if 'description' in edit:
                if not isinstance(edit['description'], str):
                    raise ValueError('Invalid description')
                entries[alias]['description'] = edit['description']
            if 'updated' in edit:
                entries[alias]['updated'] = optional_date(edit['updated'])
        elif kind == 'move_asset':
            destination = validate_asset_alias(edit.get('destination'))
            if destination in entries:
                raise ValueError('Asset destination already exists')
            entries[destination] = {**entries.pop(alias), 'category': destination.rpartition('/')[0]}
            register_folders(assets, entries[destination]['category'])
            project._rewrite_references({f'{{{{asset:{alias}}}}}': f'{{{{asset:{destination}}}}}'})
        elif kind == 'delete_asset':
            del entries[alias]
        else:
            other = edit.get('from_alias')
            if other not in entries:
                raise ValueError('Source image not found')
            entries[alias]['file'] = entries[other]['file']
            entries[alias]['updated'] = date.today().isoformat()
    save_json(project.current / 'assets.json', assets)
