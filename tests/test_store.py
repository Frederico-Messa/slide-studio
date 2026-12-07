from __future__ import annotations

import json
import time
import unittest
from unittest.mock import patch

from studio.project import Project
from studio.scripts import ScriptJobs, update_script
from support import ProjectTestCase


class AssetStoreTests(ProjectTestCase):
    def stored_names(self) -> set[str]:
        folder = self.workspace / 'assets'
        return {path.name for path in folder.iterdir()} if folder.is_dir() else set()

    def file_name(self, alias: str) -> str:
        return self.project.assets()['assets'][alias]['file'].removeprefix('assets/')

    def test_working_copy_and_history_hold_no_image_files(self) -> None:
        self.project.set_asset('photo', 'photo.png', b'image', '')
        self.project.set_asset('photo', 'photo.png', b'replacement', '')
        for root in (self.project.current, *self.project.states):
            self.assertFalse((root / 'assets').exists())
        self.assertEqual(self.stored_names(), set())

    def test_save_keeps_exactly_the_referenced_files_in_the_workspace(self) -> None:
        self.project.set_asset('kept', 'kept.png', b'kept', '')
        self.project.set_asset('removed', 'removed.png', b'removed', '')
        kept, removed = self.file_name('kept'), self.file_name('removed')
        self.project.remove_asset('removed')
        self.project.save()
        self.assertEqual(self.stored_names(), {kept})
        self.project.history_move(-1)
        self.assertEqual(self.project.asset_path('assets/' + removed).read_bytes(), b'removed')
        self.project.save()
        self.assertEqual(self.stored_names(), {kept, removed})

    def test_save_deletes_files_no_state_references(self) -> None:
        with patch('studio.project.MAX_HISTORY', 2):
            self.project.set_asset('photo', 'photo.png', b'first', '')
            first = self.file_name('photo')
            self.project.save()
            self.project.set_asset('photo', 'photo.png', b'second', '')
            second = self.file_name('photo')
            self.project.set_asset_description('photo', 'one')
            self.project.set_asset_description('photo', 'two')
            self.project.save()
        self.assertEqual(self.stored_names(), {second})
        self.assertIsNone(self.project.asset_path('assets/' + first))

    def test_workspace_changes_only_when_saving(self) -> None:
        self.project.set_asset('photo', 'photo.png', b'image', '')
        self.assertFalse((self.workspace / 'assets').exists())
        self.assertTrue(self.project.state()['dirty'])
        self.project.save()
        self.assertFalse(self.project.state()['dirty'])
        self.project.history_move(-1)
        self.assertTrue(self.project.state()['dirty'])
        self.project.history_move(1)
        self.assertFalse(self.project.state()['dirty'])

    def test_staged_project_shares_the_store(self) -> None:
        staged = Project(self.project.current, store=self.project.store)
        self.addCleanup(staged.close)
        staged.set_asset('photo', 'photo.png', b'staged', '')
        relative = staged.assets()['assets']['photo']['file']
        self.project.save()
        self.assertEqual(self.project.asset_path(relative).read_bytes(), b'staged')
        staged.close()
        self.project.save()
        self.assertIsNone(self.project.asset_path(relative))

    def test_invalid_asset_file_paths_are_rejected(self) -> None:
        for relative in ('../secret.png', 'assets/../x.png', 'assets/sub/x.png', 'other/x.png', 'assets/.hidden'):
            with self.assertRaisesRegex(ValueError, 'Invalid asset file'):
                self.project.asset_path(relative)

    def test_scripts_add_new_files_and_cannot_replace_stored_ones(self) -> None:
        self.project.set_asset('photo', 'photo.png', b'original', '')
        original = self.file_name('photo')
        source = '\n'.join((
            'import json, os',
            'from pathlib import Path',
            'root = Path(os.environ["SLIDE_STUDIO_WORKSPACE"])',
            'data = json.loads((root / "assets.json").read_text())',
            '(root / "assets" / "0123456789abcdef.png").write_bytes(b"from script")',
            'data["assets"]["photo"]["file"] = "assets/0123456789abcdef.png"',
            '(root / "assets.json").write_text(json.dumps(data))',
            'print((root / "assets" / "' + original + '").is_symlink())',
        ))
        update_script(self.project, 'swap', {'name': 'Swap'}, source)
        jobs = ScriptJobs(self.project)
        job = jobs.start('swap', {})
        for _ in range(200):
            status = jobs.status(job)
            if status['status'] != 'running':
                break
            time.sleep(0.05)
        self.assertEqual(status['status'], 'complete', status)
        self.assertIn('True', status['output'])
        self.assertEqual(self.project.assets()['assets']['photo']['file'], 'assets/0123456789abcdef.png')
        self.assertEqual(self.project.asset_path('assets/0123456789abcdef.png').read_bytes(), b'from script')
        self.assertEqual(self.project.asset_path('assets/' + original).read_bytes(), b'original')
        self.project.save()
        saved = json.loads((self.workspace / 'assets.json').read_text())
        self.assertEqual(saved['assets']['photo']['file'], 'assets/0123456789abcdef.png')
        self.assertIn('0123456789abcdef.png', self.stored_names())


if __name__ == '__main__':
    unittest.main()
