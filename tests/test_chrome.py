from __future__ import annotations

import unittest

from studio.chrome import HeadlessChrome
from studio.scaling import find_browser
from support import TemporaryDirectoryTestCase


class HeadlessChromeTests(TemporaryDirectoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.browser = find_browser()
        if self.browser is None:
            self.skipTest('Chromium or Chrome is not installed')

    def test_page_scripts_and_printing(self) -> None:
        page = self.root / 'page.html'
        page.write_text('<html><body><p>Printed text</p><script>window.answer = 6 * 7;</script></body></html>', encoding='utf-8')
        output = self.root / 'page.pdf'
        with HeadlessChrome(self.browser, timeout=60) as chrome:
            session = chrome.open(page.as_uri())
            self.assertEqual(chrome.evaluate(session, 'new Promise((resolve) => setTimeout(() => resolve(window.answer), 10))'), 42)
            with self.assertRaisesRegex(ValueError, 'broken'):
                chrome.evaluate(session, 'Promise.reject(new Error("broken"))')
            chrome.print_pdf(session, output)
        self.assertTrue(output.read_bytes().startswith(b'%PDF'))


if __name__ == '__main__':
    unittest.main()
