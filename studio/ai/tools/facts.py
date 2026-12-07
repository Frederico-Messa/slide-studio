from __future__ import annotations

from typing import Any

from ...merging import merge_fact_entries
from ...notes import move_notes
from ...project import SLUG, Project, save_json
from ...project_shared import fact_entry, validate_table_name


def apply_fact_edits(project: Project, edits: list[dict[str, Any]]) -> None:
    facts = project.facts()
    tables = facts.setdefault('categories', {})
    for edit in edits:
        kind = edit['op']
        if kind == 'merge_facts':
            merge_fact_entries(project, facts, edit.get('entries'), edit.get('survivor'))
            continue
        table = validate_table_name(edit.get('table'))
        if kind == 'create_table':
            if table in tables:
                raise ValueError('Table already exists')
            tables[table] = {}
        elif kind == 'delete_table':
            if table not in tables:
                raise ValueError('Table not found')
            del tables[table]
        elif kind == 'rename_table':
            destination = validate_table_name(edit.get('new_table'))
            if table not in tables or destination in tables:
                raise ValueError('Table not found or destination table already exists')
            tables[destination] = tables.pop(table)
            project._rewrite_references({f'{{{{fact:{table}.{key}}}}}': f'{{{{fact:{destination}.{key}}}}}' for key in tables[destination]})
            move_notes(project.current, 'fact_table', table, destination)
        elif kind in ('set_fact', 'rename_fact', 'delete_fact'):
            key = edit.get('key')
            if not isinstance(key, str) or not SLUG.fullmatch(key):
                raise ValueError('Invalid fact identifier')
            if table not in tables:
                raise ValueError('Table not found')
            if kind == 'set_fact':
                tables[table][key] = fact_entry({name: edit[name] for name in ('value', 'values', 'permanent', 'updated', 'description') if name in edit})
            elif key not in tables[table]:
                raise ValueError(f'Fact not found: {table}.{key}')
            elif kind == 'delete_fact':
                del tables[table][key]
            else:
                destination = edit.get('new_key')
                if not isinstance(destination, str) or not SLUG.fullmatch(destination) or destination in tables[table]:
                    raise ValueError('Invalid or existing destination fact')
                tables[table][destination] = tables[table].pop(key)
                project._rewrite_references({f'{{{{fact:{table}.{key}}}}}': f'{{{{fact:{table}.{destination}}}}}'})
        else:
            raise ValueError(f'Unsupported fact operation: {kind}')
    save_json(project.current / 'facts.json', facts)
