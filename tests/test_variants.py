from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from studio.render import Renderer
from studio.ai.tools import apply_operations
from support import ProjectTestCase, direct_quarto


class VariantTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Overview', 960, 720)
        apply_operations(self.project, [
            {'presentation': self.pid, 'op':'replace_slide', 'slide_id':'opening', 'source':'## {{pt-BR}}Entrada{{en}}Entrance{{/}} {#opening}\n\nSlide A'},
            {'presentation': self.pid, 'op':'insert_slide', 'slide_id':'second', 'anchor':'opening', 'position':'after', 'source':'## Extra {#second}\n\nSlide B'},
            {'presentation': self.pid, 'op':'replace_text', 'target':'slide', 'slide_ids':['opening'], 'find':'{#opening}', 'replace':'{#first}'},
        ])

    def test_variants_and_history(self) -> None:
        self.project.update_variant(self.pid, 'full', {'name': 'Full', 'width': 1280, 'height': 720, 'hidden_slides': []}, 'standard')
        self.project.update_variant(self.pid, 'standard', {'name': 'Standard', 'width': 960, 'height': 720, 'hidden_slides': ['second']})
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['hidden_slides'], ['second'])
        self.assertEqual(self.project.variants(self.pid)['variants']['full']['width'], 1280)
        self.project.make_default_variant(self.pid, 'full')
        self.assertEqual(self.project.variants(self.pid)['default'], 'full')
        self.project.remove_variant(self.pid, 'full')
        self.assertEqual(self.project.variants(self.pid)['default'], 'standard')
        self.project.history_move(-1)
        self.assertIn('full', self.project.variants(self.pid)['variants'])
        self.project.save()
        self.assertTrue((self.project.workspace / 'presentations' / self.pid / 'variants.json').is_file())

    def test_disallow_all_hidden(self) -> None:
        with self.assertRaisesRegex(ValueError, 'At least one slide'):
            self.project.update_variant(self.pid, 'standard', {'name': 'Standard', 'width': 960, 'height': 720, 'hidden_slides': ['first', 'second']})
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['hidden_slides'], [])

    def test_ai_updates_selected_variant(self) -> None:
        current = self.project.variants(self.pid)['variants']['standard']
        updated = {**current, 'width': 1440, 'height': 900, 'hidden_slides': ['second']}
        apply_operations(self.project, [{'presentation': self.pid, 'op': 'set_variant', 'id': 'standard', 'value': updated}])
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['width'], 1440)
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['hidden_slides'], ['second'])

    def test_render_filters_hidden_slides(self) -> None:
        self.project.update_variant(self.pid, 'standard', {'name': 'Standard', 'width': 960, 'height': 540, 'hidden_slides': ['second']})
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        def fake_run(command, cwd, **kwargs):
            source = (cwd / 'en.qmd').read_text(encoding='utf-8')
            self.assertIn('height: 540', source)
            self.assertIn('## Entrance {#first}', source)
            self.assertNotIn('{#second}', source)
            (cwd / 'en.html').write_text('<html><head></head><body></body></html>', encoding='utf-8')
            return SimpleNamespace(returncode=0)
        with patch('studio.render.shutil.which', return_value='quarto'), patch('studio.sandbox.quarto_command', side_effect=direct_quarto), patch('studio.render.subprocess.run', side_effect=fake_run):
            renderer.render(self.pid, 'en', 'standard')


    def test_slide_numbers_setting_defaults_to_off_and_supports_undo(self) -> None:
        current = self.project.variants(self.pid)['variants']['standard']
        self.assertFalse(current['slide_numbers'])
        self.project.update_variant(self.pid, 'standard', {**current, 'slide_numbers': True})
        self.assertTrue(self.project.variants(self.pid)['variants']['standard']['slide_numbers'])
        self.project.history_move(-1)
        self.assertFalse(self.project.variants(self.pid)['variants']['standard']['slide_numbers'])
        apply_operations(self.project, [{'presentation': self.pid, 'op': 'set_variant', 'id': 'standard', 'value': {**current, 'slide_numbers': True}}])
        self.assertTrue(self.project.variants(self.pid)['variants']['standard']['slide_numbers'])
        with self.assertRaisesRegex(ValueError, 'true or false'):
            apply_operations(self.project, [{'presentation': self.pid, 'op': 'set_variant', 'id': 'standard', 'value': {**current, 'slide_numbers': 1}}])
        self.project.update_variant(self.pid, 'standard', {'name': 'Standard', 'width': 960, 'height': 720, 'hidden_slides': []})
        self.assertFalse(self.project.variants(self.pid)['variants']['standard']['slide_numbers'])

    def test_render_writes_slide_numbers_and_leaves_hidden_slides_uncounted(self) -> None:
        self.project.update_variant(self.pid, 'standard', {'name': 'Standard', 'width': 960, 'height': 540, 'slide_numbers': True, 'hidden_slides': ['second']})
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        sources = list[str]()
        def fake_run(command, cwd, **kwargs):
            sources.append((cwd / 'en.qmd').read_text(encoding='utf-8'))
            (cwd / 'en.html').write_text('<html><head></head><body></body></html>', encoding='utf-8')
            return SimpleNamespace(returncode=0)
        with patch('studio.render.shutil.which', return_value='quarto'), patch('studio.sandbox.quarto_command', side_effect=direct_quarto), patch('studio.render.subprocess.run', side_effect=fake_run):
            renderer.render(self.pid, 'en', 'standard', include_hidden=True)
            self.project.update_variant(self.pid, 'standard', {**self.project.variants(self.pid)['variants']['standard'], 'slide_numbers': False})
            renderer.render(self.pid, 'en', 'standard')
        numbered, plain = sources
        self.assertEqual(numbered.count('slide-number:'), 1)
        self.assertEqual(numbered.count('controls:'), 1)
        self.assertIn('    controls: true\n', numbered)
        self.assertIn('slide-number: c', numbered)
        self.assertIn('{#second visibility="uncounted"}', numbered)
        self.assertIn('{#first}', numbered)
        self.assertEqual(plain.count('slide-number:'), 1)
        self.assertIn('slide-number: false', plain)

class SlideVisibilityTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Visibility test')
        apply_operations(self.project, [{
            'presentation': self.pid, 'op': 'insert_slide', 'slide_id': 'closing', 'position': 'end',
            'source': '## {{pt-BR}}Fim{{en}}End{{/}} {#closing}\n\nText',
        }])
        self.project.save()

    def test_hide_unhide_and_undo(self) -> None:
        self.project.set_slide_hidden(self.pid, 'standard', 'closing', True)
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['hidden_slides'], ['closing'])
        self.assertEqual(self.project.state(self.pid)['slides'], ['opening', 'closing'])
        self.project.history_move(-1)
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['hidden_slides'], [])
        self.project.history_move(1)
        self.project.set_slide_hidden(self.pid, 'standard', 'closing', False)
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['hidden_slides'], [])

    def test_cannot_hide_only_visible_slide(self) -> None:
        self.project.set_slide_hidden(self.pid, 'standard', 'closing', True)
        with self.assertRaisesRegex(ValueError, 'At least one'):
            self.project.set_slide_hidden(self.pid, 'standard', 'opening', True)
        self.assertEqual(self.project.variants(self.pid)['variants']['standard']['hidden_slides'], ['closing'])

    def test_unknown_slide_and_variant(self) -> None:
        with self.assertRaisesRegex(ValueError, 'Slide not found'):
            self.project.set_slide_hidden(self.pid, 'standard', 'unknown', True)
        with self.assertRaisesRegex(ValueError, 'Variant not found'):
            self.project.set_slide_hidden(self.pid, 'unknown', 'opening', True)
        with self.assertRaisesRegex(ValueError, 'visibility'):
            self.project.set_slide_hidden(self.pid, 'standard', 'opening', 'true')

    def test_renderer_include_hidden_and_pdf_cache(self) -> None:
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        self.project.set_slide_hidden(self.pid, 'standard', 'closing', True)
        with patch('studio.render.shutil.which', return_value=None):
            with self.assertRaisesRegex(ValueError, 'Quarto'):
                renderer.render(self.pid, 'pt-BR', 'standard', include_hidden=True)
        self.assertIn('studio-ready', __import__('studio.render', fromlist=['BRIDGE']).BRIDGE)
        self.assertIn('studio-layout', __import__('studio.render', fromlist=['BRIDGE']).BRIDGE)

    def test_revision_changes_and_precompute(self) -> None:
        revision = self.project.state(self.pid)['revision']
        self.project.set_fact('Students', 'count', '45', '', '')
        self.assertGreater(self.project.state(self.pid)['revision'], revision)
        self.project.history_move(-1)
        self.assertGreater(self.project.state(self.pid)['revision'], revision)


if __name__ == '__main__':
    unittest.main()
