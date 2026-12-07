from __future__ import annotations

import unittest

from studio.branding import Branding
from support import TemporaryDirectoryTestCase


class BrandingTests(TemporaryDirectoryTestCase):
    def test_stock_defaults_and_configured_appearance(self) -> None:
        stock = Branding.load(self.root)
        self.assertEqual(stock.name, "Slide Studio")
        self.assertEqual(stock.mark, "")
        self.assertEqual(stock.mark_html(), "")
        (self.root / "branding.toml").write_text('name = "Name only"\n')
        self.assertEqual(Branding.load(self.root).mark, "")
        self.assertIn(stock.slide_accent, stock.presentation_stylesheet())
        (self.root / "branding.toml").write_text('name = "Example Studio"\nmark = "XY."\naccent_light = "#224466"\naccent_dark = "#6688aa"\nslide_accent = "#335577"\n')
        configured = Branding.load(self.root)
        self.assertEqual(configured.name, "Example Studio")
        self.assertEqual(configured.mark_html(), 'XY<span>.</span>')
        self.assertIn("#224466", configured.stylesheet())
        self.assertIn("#335577", configured.presentation_stylesheet())

    def test_logo_and_invalid_branding_are_rejected_or_resolved(self) -> None:
        folder = self.root / "branding"
        folder.mkdir()
        (folder / "logo.svg").write_text("<svg></svg>")
        (self.root / "branding.toml").write_text('logo = "branding/logo.svg"\n')
        branding = Branding.load(self.root)
        self.assertEqual(branding.logo_path(self.root), folder / "logo.svg")
        self.assertIn('src="/branding/logo"', branding.mark_html())
        (self.root / "branding.toml").write_text('logo = "../secret.svg"\n')
        with self.assertRaisesRegex(ValueError, "Branding logo"):
            Branding.load(self.root)
        (self.root / "branding.toml").write_text('accent_light = "not-a-color"\n')
        with self.assertRaisesRegex(ValueError, "Branding colors"):
            Branding.load(self.root)


if __name__ == '__main__':
    unittest.main()
