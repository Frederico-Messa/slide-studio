from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio.branding import Branding
from studio.render import Renderer
from studio.ai.tools import apply_operations
from support import ProjectTestCase, direct_quarto


class ProjectTests(ProjectTestCase):
    def test_initial_workspace_is_empty(self) -> None:
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.assertEqual(self.project.state()["presentations"], [])
        self.assertFalse(self.project.state()["dirty"])

    def test_bilingual_edit_and_save(self) -> None:
        pid = self.project.create_presentation("Visitor reception")
        self.assertEqual(self.project.state(pid)["slides"], ["opening"])
        self.assertFalse(list(self.workspace.iterdir()))
        apply_operations(self.project, [{"presentation": pid, "op": "replace_slide", "slide_id": "opening", "source": "## {{pt-BR}}Boas-vindas{{en}}Welcome{{/}} {#opening}"}])
        self.assertTrue(self.project.state()["dirty"])
        self.project.history_move(-1)
        self.assertIn("Visitor reception", self.project.source(pid))
        self.project.history_move(1)
        self.assertEqual(self.project.state(pid)["slideLabels"], {"pt-BR": {"opening": "Boas-vindas"}, "en": {"opening": "Welcome"}})
        self.assertIn("## Welcome {#opening}", self.project.language_sources(pid)["en"])
        self.project.save()
        self.assertFalse(self.project.state()["dirty"])
        self.assertEqual(sorted(path.name for path in (self.workspace / "presentations" / pid).glob("*.qmd")), ["source.qmd"])
        self.assertIn("{{pt-BR}}Boas-vindas{{en}}Welcome{{/}}", (self.workspace / "presentations" / pid / "source.qmd").read_text())

    def test_language_group_validation_and_undo(self) -> None:
        pid = self.project.create_presentation("Example")
        with self.assertRaisesRegex(ValueError, "Slide opening: Line 18: language group is not closed"):
            apply_operations(self.project, [{"presentation": pid, "op": "replace_text", "target": "slide", "slide_ids": ["opening"], "find": "{#opening}", "replace": "{#opening}\n\n{{pt-BR}}Texto"}])
        self.assertEqual(self.project.state(pid)["slides"], ["opening"])
        with self.assertRaisesRegex(ValueError, "no languages field"):
            apply_operations(self.project, [{"presentation": pid, "op": "replace_text", "target": "slide", "slide_ids": ["opening"], "languages": ["pt-BR"], "find": "Example", "replace": "Exemplo"}])
        with self.assertRaisesRegex(ValueError, "Executable"):
            apply_operations(self.project, [{"presentation": pid, "op": "replace_text", "target": "slide", "slide_ids": ["opening"], "find": "{#opening}", "replace": "{#opening}\n{{pt-BR}}<script>x</script>{{en}}{{/}}"}])
        self.project.remove_presentation(pid)
        self.assertEqual(self.project.presentations(), [])
        self.project.history_move(-1)
        self.assertEqual(len(self.project.presentations()), 1)

    def test_managed_fact_and_asset(self) -> None:
        self.project.set_fact("Students", "current_total", "2000", "2026-10-21", "Portal")
        self.project.set_asset("auditorium", "example.png", b"fakeimage", "Main auditorium")
        self.assertEqual(self.project.facts()["categories"]["Students"]["current_total"]["value"], "2000")
        self.project.set_asset_description("auditorium", "North auditorium")
        self.assertEqual(self.project.assets()["assets"]["auditorium"]["description"], "North auditorium")
        self.project.remove_asset("auditorium")
        self.assertEqual(self.project.assets()["assets"], {})
        self.project.history_move(-1)
        self.assertIn("auditorium", self.project.assets()["assets"])

    def test_preserves_git_directory(self) -> None:
        git = self.workspace / ".git"
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main")
        self.project.create_presentation("Overview")
        self.project.save()
        self.assertEqual((git / "HEAD").read_text(), "ref: refs/heads/main")

    def test_render_preprocessing_only_in_copy(self) -> None:
        pid = self.project.create_presentation("Overview")
        self.project.set_fact("Students", "count", "4200", "2026-10-21", "")
        self.project.set_asset("auditorium", "example.png", b"fakeimage", "")
        apply_operations(self.project, [{"presentation": pid, "op": "replace_slide", "slide_id": "opening", "source": "## {{pt-BR}}Olá{{en}}Hi{{/}} {#opening}\n\n{{fact:Students.count}}\n\n![]({{asset:auditorium}})"}])
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)

        def fake_render(command: list[str], cwd: Path, **kwargs) -> SimpleNamespace:
            content = (Path(cwd) / "pt-BR.qmd").read_text()
            self.assertIn("## Olá {#opening}", content)
            self.assertNotIn("{{", content)
            self.assertIn("4200", content)
            self.assertIn("../../assets/", content)
            (Path(cwd) / "pt-BR.html").write_text("<html><body>Slide</body></html>")
            return SimpleNamespace(returncode=0)

        with patch("studio.render.shutil.which", return_value="quarto"), patch("studio.sandbox.quarto_command", side_effect=direct_quarto), patch("studio.render.subprocess.run", side_effect=fake_render):
            url = renderer.render(pid, "pt-BR", "standard")
            self.assertIn("/preview/", url)
            self.assertIn("studio-slide", renderer.resolve(url.split("/")[2], f"presentations/{pid}/pt-BR.html").read_text())
        self.assertIn("{{fact:Students.count}}", self.project.source(pid))

    def test_fact_dates_render_by_precision_and_follow_renames(self) -> None:
        pid = self.project.create_presentation("Overview")
        self.project.set_fact("Rankings", "guide", "5", "2026", "")
        self.project.set_fact("Rankings", "month", "4", "2026-03", "")
        self.project.set_fact("Rankings", "undated", "3", "", "")
        apply_operations(self.project, [{"presentation": pid, "op": "replace_slide", "slide_id": "opening", "source": "## Opening {#opening}\n\nGuide {{fact:Rankings.guide:date}}, {{fact:Rankings.guide}} stars; {{fact:Rankings.month:date}}; {{fact:Rankings.undated:date}}"}])
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        compiled = dict[str, str]()

        def fake_render(command: list[str], cwd: Path, **kwargs: object) -> SimpleNamespace:
            for language in ("pt-BR", "en"):
                if (Path(cwd) / f"{language}.qmd").is_file():
                    compiled[language] = (Path(cwd) / f"{language}.qmd").read_text()
                    (Path(cwd) / f"{language}.html").write_text("<html><body>Slide</body></html>")
            return SimpleNamespace(returncode=0)

        with patch("studio.render.shutil.which", return_value="quarto"), patch("studio.sandbox.quarto_command", side_effect=direct_quarto), patch("studio.render.subprocess.run", side_effect=fake_render):
            renderer.render(pid, "pt-BR", "standard")
            renderer.render(pid, "en", "standard")
        self.assertIn("Guide 2026, 5 stars; março de 2026; [Missing date: Rankings.undated]", compiled["pt-BR"])
        self.assertIn("Guide 2026, 5 stars; March 2026; [Missing date: Rankings.undated]", compiled["en"])
        self.project.rename_fact("Rankings", "guide", "Guides", "faculty")
        self.assertIn("Guide {{fact:Guides.faculty:date}}, {{fact:Guides.faculty}} stars", self.project.source(pid))
        self.assertEqual(self.project.usages("facts", "Guides.faculty")[0]["slide"], "opening")

    def test_render_folder_holds_only_the_presentation_its_assets_and_fonts(self) -> None:
        pid = self.project.create_presentation("Overview")
        other = self.project.create_presentation("Other")
        self.project.set_asset("used", "used.png", b"used", "")
        self.project.set_asset("unused", "unused.png", b"unused", "")
        self.project.update_source(pid, self.project.source(pid) + "\n![]({{asset:used}})\n")
        (self.project.current / "fonts").mkdir()
        (self.project.current / "fonts" / "fonts.css").write_text('@font-face { font-family: "Example"; src: url("Example.woff"); }')
        (self.project.current / "fonts" / "Example.woff").write_bytes(b"font")
        (self.project.current / "notes.txt").write_text("private")
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        staged = set[str]()

        def fake_render(command: list[str], cwd: Path, **kwargs: object) -> SimpleNamespace:
            root = Path(cwd).parents[1]
            staged.update(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())
            (Path(cwd) / "pt-BR.html").write_text("<html><head></head><body>Slide</body></html>")
            return SimpleNamespace(returncode=0)

        with patch("studio.render.shutil.which", return_value="quarto"), patch("studio.sandbox.quarto_command", side_effect=direct_quarto), patch("studio.render.subprocess.run", side_effect=fake_render):
            url = renderer.render(pid, "pt-BR", "standard")
        used = self.project.assets()["assets"]["used"]["file"]
        self.assertEqual(staged, {f"presentations/{pid}/{name}" for name in ("presentation.json", "slides.json", "variants.json", "source.qmd", "theme.css", "pt-BR.qmd")} | {"fonts/fonts.css", "fonts/Example.woff"})
        self.assertNotIn(other, " ".join(staged))
        token = url.split("/")[2]
        self.assertEqual(renderer.resolve(token, used).read_bytes(), b"used")
        unused = self.project.assets()["assets"]["unused"]["file"]
        with self.assertRaisesRegex(ValueError, "File not found"):
            renderer.resolve(token, unused)
        html = renderer.resolve(url.split("/")[2], f"presentations/{pid}/pt-BR.html").read_text()
        self.assertIn('<link rel="stylesheet" href="../../fonts/fonts.css">', html)

    def test_quarto_runs_in_bubblewrap_without_network_or_other_files(self) -> None:
        pid = self.project.create_presentation("Overview")
        renderer = Renderer(self.project)
        self.addCleanup(renderer.temp.cleanup)
        installation = self.root / "quarto"
        (installation / "bin" / "tools").mkdir(parents=True)
        (installation / "share").mkdir()
        (installation / "share" / "version").write_text("1.11.9")
        executable = installation / "bin" / "quarto"
        executable.write_text("")
        locations = {"bwrap": "/usr/bin/bwrap", "quarto": str(executable)}
        commands = list[list[str]]()

        def fake_render(command: list[str], cwd: Path, **kwargs: object) -> SimpleNamespace:
            commands.append(command)
            (Path(cwd) / "en.html").write_text("<html><head></head><body></body></html>")
            return SimpleNamespace(returncode=0)

        with patch("studio.render.shutil.which", side_effect=locations.get), patch("studio.render.subprocess.run", side_effect=fake_render):
            url = renderer.render(pid, "en", "standard")
        command = commands[0]
        directory = str(renderer.locations[url.split("/")[2]])
        self.assertEqual(command[0], "/usr/bin/bwrap")
        self.assertIn("--unshare-all", command)
        self.assertIn("--clearenv", command)
        self.assertEqual(command[command.index("--") + 1:], [str(executable.resolve()), "render", "en.qmd", "--to", "revealjs"])
        self.assertEqual([command[index + 1] for index, part in enumerate(command) if part == "--bind"], [directory])
        self.assertIn(["--ro-bind", str(installation.resolve()), str(installation.resolve())], [command[index:index + 3] for index in range(len(command))])
        self.assertNotIn(str(self.workspace), " ".join(command))
        self.assertNotIn(str(self.project.current), " ".join(command))
        with patch("studio.render.shutil.which", side_effect={"quarto": str(executable)}.get):
            with self.assertRaisesRegex(ValueError, "Bubblewrap"):
                renderer.render(pid, "pt-BR", "standard")
        loose = self.root / "home" / "bin" / "quarto"
        loose.parent.mkdir(parents=True)
        loose.write_text("")
        with patch("studio.render.shutil.which", side_effect={"bwrap": "/usr/bin/bwrap", "quarto": str(loose)}.get), patch("studio.render.subprocess.run", side_effect=fake_render):
            with self.assertRaisesRegex(ValueError, "layout of a Quarto installation"):
                renderer.render(pid, "pt-BR", "standard")


class PresentationTests(ProjectTestCase):
    def test_source_edit_and_presentation_settings(self) -> None:
        pid = self.project.create_presentation("Initial")
        self.project.update_presentation(pid, "Renamed", "")
        self.assertEqual(self.project.presentations()[0]["name"], "Renamed")
        source = self.project.source(pid)
        self.project.update_source(pid, source + "\n{{pt-BR}}Olá{{en}}Hello there{{/}}\n")
        self.assertIn("Hello there", self.project.source(pid))
        with self.assertRaisesRegex(ValueError, "Line 18: \\{\\{en\\}\\} repeats a language of the group opened on line 18"):
            self.project.update_source(pid, source + "\n{{pt-BR}}A{{en}}B{{en}}C{{/}}\n")
        with self.assertRaisesRegex(ValueError, "Line 18: language group lacks \\{\\{en\\}\\}"):
            self.project.update_source(pid, source + "\n{{pt-BR}}A{{/}}\n")
        with self.assertRaisesRegex(ValueError, "closes no language group"):
            self.project.update_source(pid, source + "\nA{{/}}\n")
        with self.assertRaisesRegex(ValueError, "Slide opening: Line 18: language group is not closed"):
            self.project.update_source(pid, source + "\n{{pt-BR}}{{en}}\n## Additional {#second}\n{{/}}\n")
        with self.assertRaisesRegex(ValueError, "change the slide headings in pt-BR"):
            self.project.update_source(pid, source + "\n## Additional {#{{pt-BR}}second{{en}}third{{/}}}\n")
        with self.assertRaisesRegex(ValueError, "code execution disabled"):
            self.project.update_source(pid, source.replace("enabled: false", "enabled: true"))
        self.assertIn("Hello there", self.project.source(pid))
        self.project.save()
        self.assertEqual((self.workspace / "presentations" / pid / "presentation.json").read_text().count("Renamed"), 1)

    def test_descriptions_and_undo(self) -> None:
        pid = self.project.create_presentation('Welcome')
        self.project.update_presentation(pid, 'Welcome', 'Visitors and students')
        self.project.update_variant(pid, 'standard', {'name':'Standard','description':'Full deck','width':1280,'height':720,'hidden_slides':[]})
        self.project.set_slide_description(pid, 'opening', 'Institutional cover')
        self.assertEqual(self.project.presentations()[0]['description'], 'Visitors and students')
        self.assertEqual(self.project.variants(pid)['variants']['standard']['description'], 'Full deck')
        self.assertEqual(self.project.state(pid)['slideDescriptions']['opening'], 'Institutional cover')
        self.project.history_move(-1)
        self.assertEqual(self.project.slide_descriptions(pid)['opening'], '')


class DuplicationTests(ProjectTestCase):
    branding = Branding(slide_accent="#123456")

    def test_default_presentation_uses_branding(self) -> None:
        presentation = self.project.create_presentation("Welcome")
        source = self.project.source(presentation)
        self.assertIn("css: theme.css", source)
        self.assertIn("#123456", (self.project.presentation_path(presentation) / "theme.css").read_text())

    def test_complete_duplicate_is_independent_undoable_and_savable(self) -> None:
        original = self.project.create_presentation("Overview")
        self.project.update_presentation(original, "Overview", "Presentation description")
        self.project.set_slide_description(original, "opening", "Slide description")
        self.project.update_variant(original, "compact", {"name":"Short", "description":"Short version", "width":1280, "height":720, "hidden_slides":[]}, duplicate_from="standard")
        self.project.update_source(original, self.project.source(original) + "\nUnsaved source contents\n")
        (self.project.presentation_path(original) / "local.css").write_text(".reveal{color:blue}")
        copied = self.project.duplicate_presentation(original, "Overview copy")
        self.assertEqual(copied, "overview-copy")
        self.assertEqual(self.project.source(original), self.project.source(copied))
        self.assertEqual(self.project.variants(original), self.project.variants(copied))
        self.assertEqual(self.project.slide_descriptions(copied), {"opening": "Slide description"})
        self.assertEqual(self.project.presentations()[-1]["description"], "Presentation description")
        self.assertEqual((self.project.presentation_path(copied) / "local.css").read_text(), ".reveal{color:blue}")
        self.project.update_presentation(copied, "Copy renamed", "Different description")
        self.assertEqual(self.project.presentations()[0]["name"], "Overview")
        self.project.history_move(-1)
        self.project.history_move(-1)
        self.assertNotIn(copied, [entry["id"] for entry in self.project.presentations()])
        self.project.history_move(1)
        self.assertIn(copied, [entry["id"] for entry in self.project.presentations()])
        self.project.save()
        self.assertTrue((self.workspace / "presentations" / copied / "local.css").is_file())

    def test_duplicate_name_collisions_and_invalid_target(self) -> None:
        original = self.project.create_presentation("Overview")
        self.assertEqual(self.project.duplicate_presentation(original, "Overview"), "overview-2")
        self.assertEqual(self.project.duplicate_presentation(original, "Overview"), "overview-3")
        before = len(self.project.presentations())
        with self.assertRaisesRegex(ValueError, "Provide a presentation name"):
            self.project.duplicate_presentation(original, "  ")
        with self.assertRaisesRegex(ValueError, "Presentation not found"):
            self.project.duplicate_presentation("missing", "Copy")
        self.assertEqual(len(self.project.presentations()), before)


if __name__ == '__main__':
    unittest.main()
