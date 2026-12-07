from __future__ import annotations

import unittest

from studio.notes import MissingElement
from studio.recipes import update_recipe
from studio.scripts import update_script
from support import ProjectTestCase, StudioHTTPTestCase


class NoteTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')

    def test_notes_are_text_files_in_the_working_copy_and_undoable(self) -> None:
        self.project.set_note('slide', 'opening', 'Confirm the date\nwith the dean', self.pid)
        path = self.project.current / 'notes' / 'presentations' / self.pid / 'opening.txt'
        self.assertEqual(path.read_text(), 'Confirm the date\nwith the dean')
        self.assertEqual(self.project.note('slide', 'opening', self.pid), 'Confirm the date\nwith the dean')
        self.project.history_move(-1)
        self.assertEqual(self.project.note('slide', 'opening', self.pid), '')
        self.project.history_move(1)
        self.project.set_note('slide', 'opening', '  ', self.pid)
        self.assertFalse((self.project.current / 'notes').exists())

    def test_notes_require_an_existing_element(self) -> None:
        with self.assertRaises(MissingElement):
            self.project.set_note('slide', 'missing', 'Text', self.pid)
        with self.assertRaises(MissingElement):
            self.project.set_note('fact_table', 'Students', 'Text')
        with self.assertRaisesRegex(ValueError, 'Unknown note element'):
            self.project.note('presentation', self.pid)

    def test_notes_follow_renames_and_disappear_with_their_element(self) -> None:
        self.project.create_fact_category('Students')
        self.project.set_note('fact_table', 'Students', 'From the registrar')
        self.project.rename_fact_category('Students', 'Enrollment')
        self.assertEqual(self.project.note('fact_table', 'Enrollment'), 'From the registrar')
        self.project.set_asset('Photos/Campus/hall', 'hall.png', b'png', '', 'Photos/Campus')
        self.project.set_note('asset_folder', 'Photos', 'Photos by the press office')
        self.project.set_note('asset_folder', 'Photos/Campus', 'Taken in 2026')
        self.project.move_asset_folder('Photos', 'Images')
        self.assertEqual(self.project.note('asset_folder', 'Images'), 'Photos by the press office')
        self.assertEqual(self.project.note('asset_folder', 'Images/Campus'), 'Taken in 2026')
        metadata = {'name': 'Refresh', 'description': '', 'parameters': []}
        update_script(self.project, 'refresh', metadata, 'print(1)\n')
        self.project.set_note('script', 'refresh', 'Run monthly')
        update_script(self.project, 'refresh-all', metadata, 'print(1)\n', previous='refresh')
        self.assertEqual(self.project.note('script', 'refresh-all'), 'Run monthly')
        update_recipe(self.project, 'review', {'name': 'Review', 'description': ''}, 'Review it.')
        self.project.set_note('recipe', 'review', 'Works best with large models')
        self.project.remove_fact_category('Enrollment')
        self.assertEqual(self.project.note('fact_table', 'Enrollment'), '')
        self.assertEqual(self.project.note('recipe', 'review'), 'Works best with large models')

    def test_duplicating_a_presentation_copies_its_slide_notes(self) -> None:
        self.project.set_note('slide', 'opening', 'Keep short', self.pid)
        copy = self.project.duplicate_presentation(self.pid, 'Copy')
        self.assertEqual(self.project.note('slide', 'opening', copy), 'Keep short')
        self.project.remove_presentation(self.pid)
        self.assertFalse((self.project.current / 'notes' / 'presentations' / self.pid).exists())
        self.assertEqual(self.project.note('slide', 'opening', copy), 'Keep short')


class NoteHTTPTests(StudioHTTPTestCase):
    def test_note_routes(self) -> None:
        pid = self.request('/api/presentations', 'POST', {'name': 'Example'})['id']
        self.request('/api/note', 'POST', {'element': 'slide', 'id': 'opening', 'presentation': pid, 'text': 'Check figures'})
        self.assertEqual(self.request(f'/api/note?element=slide&id=opening&presentation={pid}'), {'text': 'Check figures'})
        with self.assertRaises(Exception) as context:
            self.request('/api/note', 'POST', {'element': 'slide', 'id': 'gone', 'presentation': pid, 'text': 'x'})
        self.assertEqual(getattr(context.exception, 'code', None), 404)


if __name__ == '__main__':
    unittest.main()
