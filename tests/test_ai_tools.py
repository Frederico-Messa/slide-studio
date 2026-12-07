from __future__ import annotations

import unittest
from pathlib import Path

from studio.ai.tools import OPERATIONS, TOOLS, apply_operations, find_tool, tool_definitions, tools_reference
from studio.ai.tools.reading import read_workspace, workspace_index
from support import ProjectTestCase

ROOT = Path(__file__).resolve().parents[1]


class ToolRegistryTests(unittest.TestCase):
    def test_edit_tool_is_offered_only_when_editing_is_allowed(self) -> None:
        reading = {entry['function']['name'] for entry in tool_definitions(False)}
        editing = {entry['function']['name'] for entry in tool_definitions(True)}
        self.assertEqual(editing - reading, {'apply_edits'})
        self.assertNotIn('write_note', editing)
        self.assertIn('read_note', reading)

    def test_every_operation_is_described_in_the_edit_tool(self) -> None:
        description = find_tool('apply_edits').description
        for name in OPERATIONS:
            self.assertIn(f'- {name} {{', description)
        self.assertEqual(find_tool('apply_edits').definition()['function']['parameters']['properties']['edits']['items']['properties']['op']['enum'], list(OPERATIONS))

    def test_tool_reference_document_is_current(self) -> None:
        self.assertEqual((ROOT / 'docs' / 'ai-tools.md').read_text(encoding='utf-8'), tools_reference())

    def test_tool_names_are_unique(self) -> None:
        self.assertEqual(len({tool.name for tool in TOOLS}), len(TOOLS))


class ReadingTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')
        self.project.update_source(self.pid, self.project.source(self.pid) + '\n## {{pt-BR}}Dados{{en}}Data{{/}} {#data}\n\n{{fact:Students.count}}\n')
        self.project.set_fact('Students', 'count', '100', None, 'Enrolled students')

    def read(self, name: str, **arguments: str) -> dict:
        return read_workspace(self.project, name, find_tool(name).check_text_arguments(arguments), baseline=self.project)

    def test_index_lists_navigation_without_contents(self) -> None:
        index = workspace_index(self.project)
        slides = index['presentations'][0]['slides']
        self.assertEqual([slide['id'] for slide in slides], ['opening', 'data'])
        self.assertEqual(slides[1]['titles'], {'pt-BR': 'Dados', 'en': 'Data'})
        self.assertNotIn('Students', str(index))

    def test_sources_facts_and_stylesheet(self) -> None:
        self.assertIn('{{pt-BR}}Dados{{en}}Data{{/}}', self.read('read_slide_source', presentation=self.pid, slide='data')['source'])
        self.assertEqual(self.read('list_all_facts'), {'tables': {'Students': ['count']}})
        self.assertEqual(self.read('read_facts_metadata', prefix='Students.count')['facts']['Students']['count']['value'], '100')
        with self.assertRaisesRegex(ValueError, 'not found'):
            self.read('read_facts_metadata', prefix='Students.missing')
        self.assertEqual(self.read('read_stylesheet', presentation=self.pid)['stylesheet']['path'], f'presentations/{self.pid}/theme.css')

    def test_notes_are_readable(self) -> None:
        self.project.set_note('slide', 'data', 'Check the enrollment figure', self.pid)
        self.assertEqual(self.read('read_note', element='slide', id='data', presentation=self.pid), {'note': 'Check the enrollment figure'})
        self.assertEqual(self.read('read_note', element='fact_table', id='Students'), {'note': ''})

    def test_workspace_diff_lists_then_reads(self) -> None:
        self.project.save()
        self.project.set_fact('Students', 'count', '120', None, 'Enrolled students')
        self.assertEqual(self.read('read_workspace_diff')['changed_files'], ['facts.json'])
        self.assertIn('+', self.read('read_workspace_diff', path='facts.json')['diffs'][0]['diff'])
        self.assertIn('-', self.read('read_workspace_diff', against='previous', path='facts.json')['diffs'][0]['diff'])
        for path in ('/etc/passwd', '../facts.json', 'a/../b'):
            with self.assertRaisesRegex(ValueError, 'path'):
                self.read('read_workspace_diff', path=path)

    def test_arguments_are_checked(self) -> None:
        with self.assertRaisesRegex(ValueError, 'Invalid arguments'):
            find_tool('read_slide_source').check_text_arguments({'presentation': self.pid})
        with self.assertRaisesRegex(ValueError, 'Invalid arguments'):
            find_tool('read_script').check_text_arguments({'id': 'x', 'path': '/etc'})


class OperationTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')
        self.project.update_source(self.pid, self.project.source(self.pid) + '\nShared text\n\n## Second {#second}\n\nShared text\n')

    def test_operations_across_resources_are_one_undoable_transaction(self) -> None:
        position = self.project.position
        apply_operations(self.project, [
            {'op': 'replace_text', 'presentation': self.pid, 'target': 'slide', 'slide_ids': ['opening', 'second'], 'find': 'Shared text', 'replace': 'New text'},
            {'op': 'create_table', 'table': 'Students'},
            {'op': 'set_fact', 'table': 'Students', 'key': 'count', 'values': {'pt-BR': 'cem', 'en': 'one hundred'}, 'permanent': True},
            {'op': 'set_slide_description', 'presentation': self.pid, 'slide_id': 'second', 'description': 'Numbers'},
        ])
        self.assertEqual(self.project.position, position + 1)
        self.assertEqual(self.project.source(self.pid).count('New text'), 2)
        self.assertEqual(self.project.facts()['categories']['Students']['count']['values']['en'], 'one hundred')
        self.assertEqual(self.project.slide_descriptions(self.pid)['second'], 'Numbers')
        self.project.history_move(-1)
        self.assertNotIn('Students', self.project.facts()['categories'])

    def test_failure_leaves_the_workspace_unchanged(self) -> None:
        before = self.project.source(self.pid)
        with self.assertRaisesRegex(ValueError, 'appears 2 times'):
            apply_operations(self.project, [{'op': 'create_table', 'table': 'Students'}, {'op': 'replace_text', 'presentation': self.pid, 'target': 'document', 'find': 'Shared text', 'replace': 'x'}])
        self.assertEqual(self.project.source(self.pid), before)
        self.assertNotIn('Students', self.project.facts()['categories'])

    def test_presentation_operations_name_their_presentation(self) -> None:
        with self.assertRaisesRegex(ValueError, 'identify its presentation'):
            apply_operations(self.project, [{'op': 'delete_slide', 'slide_id': 'second'}])
        with self.assertRaisesRegex(ValueError, 'unknown operation'):
            apply_operations(self.project, [{'op': 'write_note'}])

    def test_unsafe_presentation_content_is_rejected(self) -> None:
        for edit in (
            {'op': 'replace_text', 'presentation': self.pid, 'target': 'slide', 'slide_ids': ['second'], 'find': 'Shared text', 'replace': '<script>alert(1)</script>'},
            {'op': 'replace_text', 'presentation': self.pid, 'target': 'preamble', 'find': 'execute:', 'replace': 'filters: [x]\nexecute:'},
            {'op': 'replace_stylesheet', 'presentation': self.pid, 'source': '@import url(https://example.com/a.css);'},
        ):
            with self.subTest(edit=edit['op']), self.assertRaises(ValueError):
                apply_operations(self.project, [edit])

    def test_stylesheet_replacement_uses_the_named_stylesheet(self) -> None:
        folder = self.project.presentation_path(self.pid)
        apply_operations(self.project, [{'op': 'replace_stylesheet', 'presentation': self.pid, 'source': '.reveal h2 {color: red}'}])
        self.assertEqual((folder / 'theme.css').read_text(), '.reveal h2 {color: red}')
        self.assertFalse((folder / 'studio.css').exists())
        self.project.update_source(self.pid, self.project.source(self.pid).replace('css: theme.css', 'css: slides.css'))
        apply_operations(self.project, [{'op': 'replace_stylesheet', 'presentation': self.pid, 'source': '.reveal {color: blue}'}])
        self.assertEqual((folder / 'slides.css').read_text(), '.reveal {color: blue}')
        self.project.update_source(self.pid, self.project.source(self.pid).replace('    css: slides.css\n', ''))
        apply_operations(self.project, [{'op': 'replace_stylesheet', 'presentation': self.pid, 'source': '.reveal {color: green}'}])
        self.assertIn('    css: theme.css\n', self.project.source(self.pid))
        self.assertEqual((folder / 'theme.css').read_text(), '.reveal {color: green}')

    def test_renaming_a_table_moves_its_note(self) -> None:
        apply_operations(self.project, [{'op': 'create_table', 'table': 'Students'}])
        self.project.set_note('fact_table', 'Students', 'Source: registrar')
        apply_operations(self.project, [{'op': 'rename_table', 'table': 'Students', 'new_table': 'Enrollment'}])
        self.assertEqual(self.project.note('fact_table', 'Enrollment'), 'Source: registrar')
        self.assertEqual(self.project.note('fact_table', 'Students'), '')

    def test_scripts_recipes_and_assets(self) -> None:
        self.project.set_asset('Photos/hall', 'hall.png', b'png', '', 'Photos')
        apply_operations(self.project, [
            {'op': 'create_script', 'id': 'refresh', 'source': 'print(1)\n', 'metadata': {'name': 'Refresh', 'description': '', 'parameters': []}},
            {'op': 'replace_script_text', 'id': 'refresh', 'find': 'print(1)', 'replace': 'print(2)'},
            {'op': 'create_recipe', 'id': 'review', 'instructions': 'Review the slides.', 'metadata': {'name': 'Review', 'description': ''}},
            {'op': 'move_asset', 'alias': 'Photos/hall', 'destination': 'Photos/main-hall'},
        ])
        self.assertEqual((self.project.current / 'scripts' / 'refresh' / 'main.py').read_text(), 'print(2)\n')
        self.assertTrue((self.project.current / 'recipes' / 'review' / 'instructions.md').is_file())
        self.assertIn('Photos/main-hall', self.project.assets()['assets'])

    def test_an_operation_that_changes_nothing_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, 'did not change'):
            apply_operations(self.project, [{'op': 'set_presentation_name', 'presentation': self.pid, 'name': 'Example'}])


if __name__ == '__main__':
    unittest.main()
