from __future__ import annotations

import json
import unittest
from pathlib import Path

from studio.project import Project
from studio.schema import ASSETS, DOCUMENTS, VARIANTS, check, document_tables
from support import ProjectTestCase, TemporaryDirectoryTestCase

ROOT = Path(__file__).resolve().parents[1]


class SchemaTests(unittest.TestCase):
    def test_reference_tables_are_current_and_complete(self) -> None:
        text = (ROOT / 'docs' / 'workspace.md').read_text(encoding='utf-8')
        self.assertEqual(document_tables(text), text)
        for document in DOCUMENTS:
            if document.title != 'Fact values':
                self.assertIn(f'<!-- fields: {document.title} -->', text)

    def test_unknown_missing_and_mistyped_fields_are_named(self) -> None:
        asset = {'file': 'assets/a.png', 'description': '', 'category': '', 'updated': None}
        check(ASSETS, {'assets': {'logo': asset}, 'folders': []}, 'assets.json')
        with self.assertRaisesRegex(ValueError, "assets.json, assets 'logo': unknown field 'origin'"):
            check(ASSETS, {'assets': {'logo': {**asset, 'origin': 'deck.pptx'}}, 'folders': []}, 'assets.json')
        with self.assertRaisesRegex(ValueError, "missing field 'folders'"):
            check(ASSETS, {'assets': {}}, 'assets.json')
        with self.assertRaisesRegex(ValueError, 'width must be an integer'):
            check(VARIANTS, {'default': 'a', 'variants': {'a': {'name': 'A', 'description': '', 'width': '960', 'height': 540}}}, 'variants.json')
        with self.assertRaisesRegex(ValueError, "assets 'logo', updated: Dates are"):
            check(ASSETS, {'assets': {'logo': {**asset, 'updated': 'yesterday'}}, 'folders': []}, 'assets.json')
        for value in ('2026', '2026/2', '2026-03', '2026-03-15'):
            check(ASSETS, {'assets': {'logo': {**asset, 'updated': value}}, 'folders': []}, 'assets.json')


class WorkspaceValidationTests(ProjectTestCase):
    def test_changes_that_leave_unknown_fields_are_undone(self) -> None:
        pid = self.project.create_presentation('Example')
        path = self.project.presentation_path(pid) / 'presentation.json'

        def add_field() -> None:
            path.write_text(json.dumps({'name': 'Example', 'origin': 'deck'}), encoding='utf-8')

        with self.assertRaisesRegex(ValueError, f'presentations/{pid}/presentation.json: unknown field'):
            self.project._mutate(add_field)
        self.assertNotIn('origin', json.loads(path.read_text()))


class LoadingTests(TemporaryDirectoryTestCase):
    def test_workspace_with_unknown_fields_is_not_loaded(self) -> None:
        self.workspace.mkdir(parents=True, exist_ok=True)
        (self.workspace / 'facts.json').write_text(json.dumps({'categories': {}, 'notes': ''}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, "facts.json: unknown field 'notes'"):
            Project(self.workspace)


if __name__ == '__main__':
    unittest.main()
