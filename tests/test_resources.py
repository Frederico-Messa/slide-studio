from __future__ import annotations

import json
import struct
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio.project import validate_asset_alias
from studio.project_shared import fact_entry, fact_text
from studio.render import Renderer
from support import ProjectTestCase, direct_quarto


class AssetTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')

    def test_root_assets_creation_move_and_references(self) -> None:
        presentation = self.project.create_presentation('Example')
        self.project.set_asset('intro', 'intro.png', b'file A', 'Introduction', '')
        self.project.set_asset('Buildings/hall', 'hall.png', b'file B', 'Hall', 'Buildings')
        self.assertEqual(self.project.assets()['assets']['intro']['category'], '')
        self.assertEqual(self.project.asset_state()['assets']['intro']['bytes'], 6)
        self.project.update_source(presentation, self.project.source(presentation) + '\n{{asset:Buildings/hall}} {{pt-BR}}{{asset:intro}}{{en}}{{asset:Buildings/hall}}{{/}}\n')
        self.project.move_assets({'Buildings/hall':'hall'})
        self.assertEqual(self.project.assets()['assets']['hall']['category'], '')
        self.assertIn('{{asset:hall}} {{pt-BR}}{{asset:intro}}{{en}}{{asset:hall}}{{/}}', self.project.source(presentation))
        self.assertNotIn('{{asset:Buildings/hall}}', self.project.source(presentation))
        self.project.history_move(-1)
        self.assertIn('Buildings/hall', self.project.assets()['assets'])
        self.project.history_move(1)
        self.project.save()
        self.assertIn('hall', json.loads((self.project.workspace / 'assets.json').read_text())['assets'])

    def test_root_alias_and_move_validation(self) -> None:
        validate_asset_alias('cover')
        validate_asset_alias('Architecture/Photos/cover')
        for invalid in ('', '/cover', 'Architecture/', '../cover', 'image with spaces'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_asset_alias(invalid)
        self.project.set_asset('cover', 'cover.png', b'png', '', '')
        self.project.set_asset('Other/cover', 'cover.png', b'png', '', 'Other')
        with self.assertRaisesRegex(ValueError, 'Destination asset already exists'):
            self.project.move_assets({'Other/cover':'cover'})
        self.project.move_assets({'cover':'Other/swap', 'Other/cover':'cover'})
        self.assertIn('cover', self.project.assets()['assets'])
        self.assertIn('Other/swap', self.project.assets()['assets'])

    def test_asset_categories_and_update_dates(self) -> None:
        self.project.set_asset("hall", "photo.png", b"png1", "The hall", "Buildings", "2022/1")
        first = self.project.assets()["assets"]["hall"]
        self.assertEqual(first["category"], "Buildings")
        self.assertEqual(first["updated"], "2022/1")
        self.assertNotIn("added", first)
        self.project.set_asset("hall", "photo.png", b"png2", "The hall", "Facilities")
        second = self.project.assets()["assets"]["hall"]
        self.assertEqual(second["updated"], date.today().isoformat())
        self.assertEqual(second["category"], "Facilities")
        self.project.set_asset_description("hall", "Better image", "Rooms", "")
        third = self.project.assets()["assets"]["hall"]
        self.assertEqual(third["updated"], None)
        self.assertEqual(third["category"], "Rooms")
        self.project.set_asset_description("hall", "Better image", None, "2023-04")
        self.assertEqual(self.project.assets()["assets"]["hall"]["updated"], "2023-04")
        self.project.edit_asset("hall", "Rooms/hall", "Moved", None)
        self.assertEqual(self.project.assets()["assets"]["Rooms/hall"]["updated"], "2023-04")
        self.project.edit_asset("Rooms/hall", "Rooms/hall", "Moved", "2024")
        self.assertEqual(self.project.assets()["assets"]["Rooms/hall"]["updated"], "2024")
        with self.assertRaisesRegex(ValueError, "Dates are"):
            self.project.set_asset_description("Rooms/hall", "Moved", None, "2024/3")
        self.project.history_move(-3)
        self.assertEqual(self.project.assets()["assets"]["hall"]["updated"], None)

    def test_nested_asset_folders_move_renames_refs_and_supports_undo(self) -> None:
        pid = self.project.create_presentation("Reception")
        self.project.create_asset_folder("Buildings/Auditoriums")
        self.project.set_asset("Buildings/Auditoriums/main", "main.png", b"PNG", "auditorium", "Buildings/Auditoriums")
        self.project.update_source(pid, self.project.source(pid) + "\n![]({{asset:Buildings/Auditoriums/main}})\n")
        self.project.move_asset_folder("Buildings/Auditoriums", "Facilities/Halls")
        self.assertIn("Facilities/Halls/main", self.project.assets()["assets"])
        self.assertIn("Facilities", self.project.assets()["folders"])
        self.assertIn("Facilities/Halls", self.project.assets()["folders"])
        self.assertIn("{{asset:Facilities/Halls/main}}", self.project.source(pid))
        self.assertNotIn("{{asset:Buildings/Auditoriums/main}}", self.project.source(pid))
        self.project.history_move(-1)
        self.assertIn("Buildings/Auditoriums/main", self.project.assets()["assets"])
        self.project.history_move(1)
        self.project.move_assets({"Facilities/Halls/main": "Facilities/Halls/entrance"})
        self.assertEqual(self.project.usage()["assets"]["Facilities/Halls/entrance"], [pid])
        self.assertFalse(self.project.state()["canRedo"])
        self.project.save()
        self.assertIn("{{asset:Facilities/Halls/entrance}}", (self.workspace / "presentations" / pid / "source.qmd").read_text())

    def test_asset_edit_is_one_undo_step_and_folder_deletion_undoable(self) -> None:
        self.project.set_asset("Rooms/campus", "old.png", b"old", "before", "Rooms")
        old = self.project.assets()["assets"]["Rooms/campus"]
        self.project.edit_asset("Rooms/campus", "Rooms/campus-new", "after", "2026-11-01", "new.jpg", b"new")
        new = self.project.assets()["assets"]["Rooms/campus-new"]
        self.assertEqual(new["description"], "after")
        self.assertEqual(self.project.asset_path(new["file"]).read_bytes(), b"new")
        self.project.history_move(-1)
        self.assertIn("Rooms/campus", self.project.assets()["assets"])
        self.assertEqual(self.project.asset_path(old["file"]).read_bytes(), b"old")
        self.project.history_move(1)
        self.project.remove_asset_folder("Rooms")
        self.assertEqual(self.project.assets()["assets"], {})
        self.project.history_move(-1)
        self.assertIn("Rooms/campus-new", self.project.assets()["assets"])

    def test_atomic_asset_moves_reject_collisions(self) -> None:
        self.project.set_asset("General/photo", "photo.png", b"png", "", "General")
        self.project.set_asset("General/other", "photo.png", b"png", "", "General")
        with self.assertRaisesRegex(ValueError, "Destination asset already exists"):
            self.project.move_assets({"General/photo": "General/other"})
        self.assertEqual(len(self.project.assets()["assets"]), 2)
        self.project.move_assets({"General/photo": "General/other", "General/other": "General/photo"})
        self.assertEqual(len(self.project.assets()["assets"]), 2)

    def test_duplicate_asset_shares_the_image_file_and_is_undoable(self) -> None:
        self.project.set_asset('People/portrait', 'portrait.png', b'first image', 'Original', 'People', '2026-01-01')
        self.project.duplicate_asset('People/portrait', 'Archive/portrait-copy')
        assets = self.project.assets()['assets']
        first = assets['People/portrait']
        second = assets['Archive/portrait-copy']
        self.assertEqual(first['file'], second['file'])
        self.assertEqual(second['description'], 'Original')
        self.assertEqual(second['category'], 'Archive')
        self.assertIn('Archive', self.project.assets()['folders'])
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.project.duplicate_asset('People/portrait', 'Archive/portrait-copy')
        with self.assertRaisesRegex(ValueError, 'Source asset not found'):
            self.project.duplicate_asset('People/unknown', 'Archive/unknown')
        self.project.set_asset('People/portrait', 'portrait.png', b'replaced image', 'Replaced', 'People')
        self.assertEqual(self.project.asset_path(second['file']).read_bytes(), b'first image')
        self.assertEqual(self.project.asset_path(self.project.assets()['assets']['People/portrait']['file']).read_bytes(), b'replaced image')
        self.project.history_move(-1)
        self.project.history_move(-1)
        self.assertNotIn('Archive/portrait-copy', self.project.assets()['assets'])

    def test_move_entire_nested_folder_to_parent_and_breadcrumb(self) -> None:
        for folder in ('Photos', 'Photos/Leadership', 'Archive', 'Archive/Old'):
            self.project.create_asset_folder(folder)
        self.project.set_asset('Photos/Leadership/dean', 'dean.png', b'portrait', 'Dean', 'Photos/Leadership')
        self.project.update_source(self.pid, self.project.source(self.pid) + '\n{{asset:Photos/Leadership/dean}}')
        self.project.move_asset_folder('Photos/Leadership', 'Archive/Leadership')
        self.assertIn('Archive/Leadership/dean', self.project.assets()['assets'])
        self.assertIn('{{asset:Archive/Leadership/dean}}', self.project.source(self.pid))
        self.project.move_asset_folder('Archive/Leadership', 'Leadership')
        self.assertIn('Leadership/dean', self.project.assets()['assets'])
        self.assertNotIn('Archive/Leadership', self.project.assets()['folders'])
        with self.assertRaisesRegex(ValueError, 'inside itself'):
            self.project.move_asset_folder('Archive', 'Archive/Old/Archive')

    def test_merge_assets_keeps_selected_file_and_updates_sources(self) -> None:
        self.project.set_asset('Buildings/first','first.png',b'aaa','First','Buildings')
        self.project.set_asset('Buildings/second','second.png',b'bbb','Second','Buildings')
        self.project.update_source(self.pid,self.project.source(self.pid)+'\n![]({{pt-BR}}{{asset:Buildings/first}}{{en}}{{asset:Buildings/second}}{{/}})')
        survivor = self.project.assets()['assets']['Buildings/second']['file']
        old = self.project.assets()['assets']['Buildings/first']['file']
        self.project.merge_assets(['Buildings/first','Buildings/second'],'Buildings/second')
        self.assertNotIn('Buildings/first',self.project.source(self.pid))
        self.assertIn('![]({{pt-BR}}{{asset:Buildings/second}}{{en}}{{asset:Buildings/second}}{{/}})',self.project.source(self.pid))
        self.assertEqual(list(self.project.assets()['assets']),['Buildings/second'])
        self.assertIsNotNone(self.project.asset_path(survivor))
        self.assertIsNotNone(self.project.asset_path(old))
        self.assertEqual(self.project.state()['assetSizes']['Buildings/second'],3)
        self.project.history_move(-1)
        self.assertEqual(len(self.project.assets()['assets']),2)

    def test_usage_details_and_image_properties(self) -> None:
        self.project.update_source(self.pid, self.project.source(self.pid) + '\n![]({{asset:cover}})')
        png = b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR' + struct.pack('>II', 128, 64) + b'\x08\x02\x00\x00\x00'
        self.project.set_asset('cover', 'cover.png', png, 'Test')
        dimensions = self.project.state()['assetDetails']['cover']
        self.assertEqual((dimensions['width'], dimensions['height']), (128,64))
        references = self.project.usages('assets', 'cover')
        self.assertEqual({item['language'] for item in references}, {'pt-BR','en'})
        self.assertTrue(all(item['slide'] == 'opening' for item in references))


class ReferenceReplacementTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')
        for alias in ('Photos/hall', 'Photos/lab', 'logo'):
            self.project.set_asset(alias, f'{alias.rpartition("/")[2]}.png', b'png', '', alias.rpartition('/')[0])
        self.project.update_source(self.pid, self.project.source(self.pid) + '\n![]({{asset:Photos/hall}})\n\n{{pt-BR}}![]({{asset:logo}}){{en}}![]({{asset:Photos/lab}}){{/}}\n\n![]({{asset:Photos/hall}})\n')

    def test_replaces_only_the_numbered_reference_as_one_undoable_change(self) -> None:
        before = self.project.source(self.pid)
        self.assertEqual(self.project.replace_asset_reference(self.pid, 3, 'Photos/hall', 'Photos/lab'), 'Photos/lab')
        source = self.project.source(self.pid)
        self.assertEqual(source.count('{{asset:Photos/hall}}'), 1)
        self.assertTrue(source.rstrip().endswith('![]({{asset:Photos/lab}})'))
        self.project.history_move(-1)
        self.assertEqual(self.project.source(self.pid), before)

    def test_refuses_stale_grouped_and_unknown_references(self) -> None:
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            self.project.replace_asset_reference(self.pid, 3, 'Photos/lab', 'logo')
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            self.project.replace_asset_reference(self.pid, 4, 'Photos/hall', 'logo')
        with self.assertRaisesRegex(ValueError, 'language group'):
            self.project.replace_asset_reference(self.pid, 1, 'logo', 'Photos/hall')
        with self.assertRaisesRegex(ValueError, 'Asset not found'):
            self.project.replace_asset_reference(self.pid, 0, 'Photos/hall', 'Photos/missing')
        with self.assertRaisesRegex(ValueError, 'Choose an existing asset or upload'):
            self.project.replace_asset_reference(self.pid, 0, 'Photos/hall')

    def test_uploaded_image_becomes_a_new_asset_in_the_same_folder(self) -> None:
        before = self.project.source(self.pid)
        assets = self.project.assets()
        self.assertEqual(self.project.replace_asset_reference(self.pid, 0, 'Photos/hall', filename='New Photo.PNG', content=b'new'), 'Photos/new-photo')
        self.assertEqual(self.project.replace_asset_reference(self.pid, 3, 'Photos/hall', filename='New Photo.PNG', content=b'other'), 'Photos/new-photo-2')
        created = self.project.assets()['assets']['Photos/new-photo']
        self.assertEqual(created['category'], 'Photos')
        self.assertEqual(self.project.asset_path(created['file']).read_bytes(), b'new')
        self.assertNotIn('{{asset:Photos/hall}}', self.project.source(self.pid))
        self.project.history_move(-2)
        self.assertEqual(self.project.source(self.pid), before)
        self.assertEqual(self.project.assets(), assets)

    def test_rendered_paths_carry_the_reference_number(self) -> None:
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        compiled = dict[str, str]()

        def fake_render(command: list[str], cwd: Path, **kwargs: object) -> SimpleNamespace:
            entry = next(part for part in command if part.endswith('.qmd'))
            compiled[entry] = (Path(cwd) / entry).read_text()
            (Path(cwd) / entry.replace('.qmd', '.html')).write_text('<html><head></head><body></body></html>')
            return SimpleNamespace(returncode=0)

        with patch('studio.render.shutil.which', return_value='quarto'), patch('studio.sandbox.quarto_command', side_effect=direct_quarto), patch('studio.render.subprocess.run', side_effect=fake_render):
            for language in ('pt-BR', 'en'):
                renderer.render(self.pid, language, 'standard')
        numbers = {entry: sorted(int(number) for number in __import__('re').findall(r'studio-asset=([0-9]+)', text)) for entry, text in compiled.items()}
        self.assertEqual(numbers, {'pt-BR.qmd': [0, 1, 3], 'en.qmd': [0, 2, 3]})
        self.assertNotIn('{{asset:', compiled['en.qmd'])


class FactTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')

    def test_fact_category_file_and_batch_updates(self) -> None:
        pid = self.project.create_presentation("Facts")
        self.project.create_fact_category("Students")
        self.project.set_fact("Students", "total", "100", "2024-01-01", "example")
        self.project.set_fact("Students", "graduates", "50", None, "")
        self.project.update_source(pid, self.project.source(pid) + "\n{{fact:Students.total}}\n")
        self.project.set_facts_batch("Students", [
            {"key": "total", "value": "150", "updated": "2026-11-01", "description": "new"},
            {"key": "graduates", "value": "70", "updated": "", "description": ""},
        ])
        self.assertEqual(self.project.facts()["categories"]["Students"]["total"]["value"], "150")
        self.project.history_move(-1)
        self.assertEqual(self.project.facts()["categories"]["Students"]["total"]["value"], "100")
        self.project.rename_fact("Students", "total", "Students", "enrollment")
        self.assertIn("{{fact:Students.enrollment}}", self.project.source(pid))
        self.project.rename_fact_category("Students", "People")
        self.assertIn("{{fact:People.enrollment}}", self.project.source(pid))
        self.project.remove_facts([{"category": "People", "key": "enrollment"}, {"category": "People", "key": "graduates"}])
        self.assertEqual(self.project.facts()["categories"]["People"], {})

    def test_move_facts_updates_sources_and_preserves_metadata(self) -> None:
        self.project.create_fact_category('Current')
        self.project.create_fact_category('Archive')
        self.project.set_fact('Current', 'dean', 'Alice', '2026-10-01', 'Dean')
        self.project.set_fact('Current', 'faculty', '900', '2026-10-02', 'Staff')
        self.project.update_source(self.pid, self.project.source(self.pid) + '\n{{fact:Current.dean}} {{fact:Current.faculty}}')
        self.project.move_facts([{'category': 'Current', 'key': 'dean'}, {'category': 'Current', 'key': 'faculty'}], 'Archive')
        self.assertEqual(sorted(self.project.facts()['categories']['Archive']), ['dean', 'faculty'])
        self.assertEqual(self.project.facts()['categories']['Archive']['dean']['description'], 'Dean')
        self.assertIn('{{fact:Archive.dean}}', self.project.source(self.pid))
        self.assertNotIn('{{fact:Current.dean}}', self.project.source(self.pid))
        self.project.history_move(-1)
        self.assertIn('dean', self.project.facts()['categories']['Current'])

    def test_fact_move_collisions_leave_state_intact(self) -> None:
        for table in ('A', 'B', 'C', 'D'):
            self.project.create_fact_category(table)
        for table in ('A', 'B'):
            self.project.set_fact(table, 'same', table, '', '')
        self.project.set_fact('C', 'same', 'C', '', '')
        revision = self.project.revision
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.project.move_facts([{'category': 'A', 'key': 'same'}], 'C')
        self.assertEqual(self.project.revision, revision)
        with self.assertRaisesRegex(ValueError, 'same destination key'):
            self.project.move_facts([{'category': 'A', 'key': 'same'}, {'category': 'B', 'key': 'same'}], 'D')
        self.assertEqual(self.project.revision, revision)
        self.assertEqual(self.project.facts()['categories']['A']['same']['value'], 'A')
        with self.assertRaisesRegex(ValueError, 'Destination table'):
            self.project.move_facts([{'category':'A', 'key':'same'}], 'Nonexistent')

    def test_merge_facts_updates_all_references_and_undo(self) -> None:
        self.project.set_fact('Students','total','120',None,'')
        self.project.set_fact('Staff','count','50',None,'')
        self.project.update_source(self.pid,self.project.source(self.pid)+'\n{{pt-BR}}{{fact:Students.total}} {{fact:Staff.count}}{{en}}{{fact:Staff.count}}{{/}}')
        self.project.merge_facts([{'category':'Staff','key':'count'},{'category':'Students','key':'total'}],{'category':'Students','key':'total'})
        versions = self.project.language_sources(self.pid)
        self.assertNotIn('{{fact:Staff.count}}',self.project.source(self.pid))
        self.assertEqual(versions['pt-BR'].count('{{fact:Students.total}}'),2)
        self.assertEqual(versions['en'].count('{{fact:Students.total}}'),1)
        self.assertNotIn('count',self.project.facts()['categories']['Staff'])
        self.project.history_move(-1)
        self.assertIn('{{fact:Staff.count}}',self.project.source(self.pid))
        with self.assertRaisesRegex(ValueError, 'Fact not found'):
            self.project.merge_facts([{'category':'Staff','key':'none'},{'category':'Students','key':'total'}],{'category':'Students','key':'total'})


    def test_per_language_values_and_permanence(self) -> None:
        self.project.set_fact('Numbers', 'students', {'pt-BR': '1.260', 'en': '1,260'}, None, 'Enrolled students')
        self.project.set_fact('Numbers', 'founded', '1934', '2026-11-01', 'Founding year', permanent=True)
        tables = self.project.facts()['categories']['Numbers']
        self.assertEqual(tables['students'], {'values': {'pt-BR': '1.260', 'en': '1,260'}, 'permanent': False, 'updated': None, 'description': 'Enrolled students'})
        self.assertEqual(tables['founded'], {'value': '1934', 'permanent': True, 'updated': '2026-11-01', 'description': 'Founding year'})
        self.assertEqual([fact_text(tables['students'], language) for language in ('pt-BR', 'en')], ['1.260', '1,260'])
        self.assertEqual([fact_text(tables['founded'], language) for language in ('pt-BR', 'en')], ['1934', '1934'])
        self.project.set_facts_batch('Numbers', [
            {'key': 'students', 'value': '1260', 'permanent': False, 'updated': '', 'description': 'Enrolled students'},
            {'key': 'founded', 'values': {'pt-BR': 'mil novecentos e trinta e quatro', 'en': 'nineteen thirty-four'}, 'permanent': True, 'updated': '2026-11-01', 'description': 'Founding year'},
        ])
        tables = self.project.facts()['categories']['Numbers']
        self.assertEqual(tables['students']['value'], '1260')
        self.assertNotIn('values', tables['students'])
        self.assertEqual(tables['founded']['values']['en'], 'nineteen thirty-four')
        self.assertTrue(tables['founded']['permanent'])

    def test_invalid_fact_contents_are_rejected(self) -> None:
        for fields in ({'values': {'pt-BR': 'só português'}}, {'value': 'a', 'values': {'pt-BR': 'a', 'en': 'a'}}, {'values': {'pt-BR': 1, 'en': '1'}}, {'value': 'a', 'permanent': 'yes'}, {'value': 3}):
            with self.assertRaises(ValueError):
                fact_entry(fields)
        revision = self.project.revision
        with self.assertRaisesRegex(ValueError, 'one string for each language'):
            self.project.set_fact('Numbers', 'broken', {'en': 'only English'}, None, '')
        self.assertEqual(self.project.revision, revision)

class ReferenceTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')

    def test_slide_resources_show_both_languages_and_unresolved_references(self) -> None:
        self.project.set_fact('Office', 'dean', 'Alice', '2026-11-01', 'Current dean')
        self.project.set_asset('People/dean', 'dean.png', b'image one', 'Portrait', 'People')
        self.project.update_source(self.pid, self.project.source(self.pid) + '\n{{fact:Office.dean}} {{asset:People/dean}} {{pt-BR}}{{asset:People/missing}}{{en}}{{fact:Office.missing}}{{/}}')
        resources = self.project.slide_resources(self.pid, 'opening')
        self.assertEqual([row['id'] for row in resources['facts']], ['Office.dean', 'Office.missing'])
        self.assertEqual(resources['facts'][0]['languages'], ['en', 'pt-BR'])
        self.assertEqual(resources['facts'][1]['languages'], ['en'])
        self.assertEqual([row['languages'] for row in resources['assets']], [['en', 'pt-BR'], ['pt-BR']])
        self.assertEqual(resources['facts'][0]['metadata']['value'], 'Alice')
        self.assertIsNone(resources['facts'][1]['metadata'])
        self.assertEqual(resources['assets'][0]['metadata']['description'], 'Portrait')
        self.assertIsNone(resources['assets'][1]['metadata'])
        with self.assertRaisesRegex(ValueError, 'Slide not found'):
            self.project.slide_resources(self.pid, 'missing')

    def test_scan_references_across_languages_and_deleted_values(self) -> None:
        first = self.project.create_presentation("First")
        second = self.project.create_presentation("Second")
        self.project.update_source(first, self.project.source(first) + "\n{{pt-BR}}{{fact:People.count}}{{en}}{{/}}\n![]({{asset:hall}})\n")
        self.project.update_source(second, self.project.source(second) + "\n{{pt-BR}}{{en}}![]({{asset:hall}}){{/}}\n")
        self.assertEqual(self.project.usages("assets", "hall"), [
            {"presentation": first, "name": "First", "language": "pt-BR", "slide": "opening"},
            {"presentation": first, "name": "First", "language": "en", "slide": "opening"},
            {"presentation": second, "name": "Second", "language": "en", "slide": "opening"},
        ])
        usage = self.project.state(first)["usage"]
        self.assertEqual(usage["facts"]["People.count"], [first])
        self.assertEqual(set(usage["assets"]["hall"]), {first, second})
        self.project.set_fact("People", "count", "42", "2026-11-01", "")
        self.project.set_asset("hall", "photo.png", b"png", "a hall")
        self.project.remove_facts([{"category": "People", "key": "count"}])
        self.project.remove_assets(["hall"])
        self.assertEqual(self.project.state(first)["usage"], usage)
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)

        def fake_render(command: list[str], cwd: Path, **kwargs: object) -> SimpleNamespace:
            content = (Path(cwd) / "pt-BR.qmd").read_text()
            self.assertIn("[Missing fact: People.count]", content)
            self.assertIn("_missing_", content)
            self.assertEqual(len(list((Path(cwd) / "../../assets").resolve().glob("_missing_*.svg"))), 1)
            (Path(cwd) / "pt-BR.html").write_text("<html><body>Preview</body></html>")
            return SimpleNamespace(returncode=0)

        with patch("studio.render.shutil.which", return_value="quarto"), patch("studio.sandbox.quarto_command", side_effect=direct_quarto), patch("studio.render.subprocess.run", side_effect=fake_render):
            self.assertIn("/preview/", renderer.render(first, "pt-BR", "standard"))

    def test_rendering_uses_the_value_of_each_language(self) -> None:
        pid = self.project.create_presentation("Rendered")
        self.project.set_fact("People", "count", {"pt-BR": "1.260", "en": "1,260"}, None, "")
        self.project.set_fact("People", "email", "office@example.org", None, "")
        self.project.update_source(pid, self.project.source(pid) + "\n{{fact:People.count}} {{fact:People.email}}\n")
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        expected = {"pt-BR": "1.260 office@example.org", "en": "1,260 office@example.org"}

        def fake_render(command: list[str], cwd: Path, **kwargs: object) -> SimpleNamespace:
            entry = next(part for part in command if part.endswith(".qmd"))
            language = entry.removesuffix(".qmd")
            self.assertIn(expected[language], (Path(cwd) / entry).read_text())
            (Path(cwd) / f"{language}.html").write_text("<html><body>Preview</body></html>")
            return SimpleNamespace(returncode=0)

        with patch("studio.render.shutil.which", return_value="quarto"), patch("studio.sandbox.quarto_command", side_effect=direct_quarto), patch("studio.render.subprocess.run", side_effect=fake_render):
            for language in ("pt-BR", "en"):
                self.assertIn("/preview/", renderer.render(pid, language, "standard"))

    def test_bulk_deletion_is_atomic_and_undoable(self) -> None:
        self.project.set_fact("People", "count", "12", None, "")
        self.project.set_fact("People", "other", "13", None, "")
        self.project.set_asset("photo", "photo.png", b"png", "")
        self.project.set_asset("logo", "logo.png", b"png", "")
        before = self.project.state()
        with self.assertRaisesRegex(ValueError, "Fact not found"):
            self.project.remove_facts([{"category": "People", "key": "count"}, {"category": "People", "key": "missing"}])
        self.assertEqual(before["facts"], self.project.facts())
        with self.assertRaisesRegex(ValueError, "Asset not found"):
            self.project.remove_assets(["photo", "unknown"])
        self.assertEqual(before["assets"], self.project.assets())
        self.project.remove_facts([{"category": "People", "key": "count"}, {"category": "People", "key": "other"}])
        self.assertEqual(self.project.facts()["categories"], {"People": {}})
        self.project.history_move(-1)
        self.assertEqual(self.project.facts(), before["facts"])
        self.project.history_move(1)
        self.project.remove_assets(["photo", "logo"])
        self.assertEqual(self.project.assets()["assets"], {})
        self.assertFalse(self.project.state()["canRedo"])
        self.project.history_move(-1)
        self.assertEqual(self.project.assets(), before["assets"])


if __name__ == '__main__':
    unittest.main()
