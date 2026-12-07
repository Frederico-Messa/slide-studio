from __future__ import annotations

import json
import subprocess
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import scaling
from studio.images import image_dimensions
from studio.scaling import INDEX_FILE, ImageCache, image_tool, measure_images, scalable_files, target_sizes
from support import TemporaryDirectoryTestCase


class TargetSizeTests(unittest.TestCase):
    def test_targets_follow_the_largest_displayed_size_at_4k(self) -> None:
        natural = {'photo.jpg': (4000, 3000), 'portrait.jpg': (2000, 3000), 'background.png': (4000, 2250)}
        measurements = [
            {'name': 'photo.jpg', 'w': 100, 'h': 75, 'mode': 'fill'},
            {'name': 'photo.jpg', 'w': 200, 'h': 150, 'mode': 'fill'},
            {'name': 'portrait.jpg', 'w': 300, 'h': 100, 'mode': 'cover'},
            {'name': 'background.png', 'w': 960, 'h': 540, 'mode': 'cover'},
            {'name': 'unknown.jpg', 'w': 960, 'h': 540, 'mode': 'cover'},
        ]
        targets = target_sizes(measurements, natural, (960, 540))
        self.assertEqual(targets['photo.jpg'], (800, 600))
        self.assertEqual(targets['portrait.jpg'], (1200, 1800))
        self.assertNotIn('background.png', targets)
        self.assertNotIn('unknown.jpg', targets)

    def test_contain_uses_the_smaller_ratio(self) -> None:
        targets = target_sizes([{'name': 'wide.jpg', 'w': 200, 'h': 200, 'mode': 'contain'}], {'wide.jpg': (4000, 1000)}, (960, 540))
        self.assertEqual(targets['wide.jpg'], (800, 200))


class ScaledCopyTests(TemporaryDirectoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tool = image_tool()
        if self.tool is None:
            self.skipTest('ImageMagick is not installed')

    def image(self, name: str, size: str) -> Path:
        path = self.root / name
        subprocess.run([*self.tool, '-size', size, 'plasma:', str(path)], check=True, capture_output=True)
        return path

    def test_copies_are_indexed_and_survive_a_restart(self) -> None:
        source = self.image('photo.jpg', '1600x1200')
        folder = self.root / 'cache'
        cache = ImageCache(folder)
        copy = cache.copy(source, (400, 300))
        self.assertEqual(copy.parent, folder)
        self.assertEqual(image_dimensions(copy), (400, 300))
        entry = json.loads((folder / INDEX_FILE).read_text(encoding='utf-8'))['copies']['photo.jpg:400x300']
        self.assertEqual((entry['source'], entry['file'], entry['width'], entry['height']), ('photo.jpg', copy.name, 400, 300))
        self.assertEqual(ImageCache(folder).copy(source, (400, 300)), copy)
        self.assertEqual(scalable_files({'photo.jpg': source, 'drawing.svg': self.root / 'drawing.svg'}), {'photo.jpg': (1600, 1200)})

    def test_restart_removes_stray_stale_and_orphaned_copies(self) -> None:
        source = self.image('photo.jpg', '1600x1200')
        other = self.image('other.jpg', '1600x1200')
        folder = self.root / 'cache'
        cache = ImageCache(folder)
        kept, stale, orphan = cache.copy(source, (400, 300)), cache.copy(source, (200, 150)), cache.copy(other, (400, 300))
        index = json.loads((folder / INDEX_FILE).read_text(encoding='utf-8'))
        index['copies']['photo.jpg:200x150']['lastUsed'] = '2000-01-01'
        (folder / INDEX_FILE).write_text(json.dumps(index), encoding='utf-8')
        (folder / 'stray.jpg').write_bytes(b'x')
        restarted = ImageCache(folder, lambda name: name == 'photo.jpg')
        self.assertEqual(set(restarted.entries), {'photo.jpg:400x300'})
        self.assertTrue(kept.is_file())
        self.assertFalse(stale.exists() or orphan.exists() or (folder / 'stray.jpg').exists())

    def test_originals_that_do_not_shrink_are_remembered(self) -> None:
        source = self.root / 'tiny.png'
        subprocess.run([*self.tool, '-size', '64x64', 'xc:white', str(source)], check=True, capture_output=True)
        cache = ImageCache(self.root / 'cache')
        self.assertEqual(cache.copy(source, (60, 60)), source)
        self.assertIsNone(cache.entries['tiny.png:60x60']['file'])

    def test_prepare_makes_copies_in_the_background(self) -> None:
        source = self.image('photo.jpg', '1600x1200')
        cache = ImageCache(self.root / 'cache')
        cache.prepare([(source, (400, 300))])
        for _ in range(100):
            if 'photo.jpg:400x300' in cache.entries:
                break
            time.sleep(0.05)
        self.assertIn('photo.jpg:400x300', cache.entries)

    def test_measuring_without_a_browser_scales_nothing(self) -> None:
        page = self.root / 'presentations' / 'deck' / 'en.html'
        page.parent.mkdir(parents=True)
        page.write_text('<html><body></body></html>', encoding='utf-8')
        with patch.object(scaling, 'find_browser', return_value=None):
            self.assertEqual(measure_images(page, {'photo.jpg': (1600, 1200)}, (960, 540)), {})


if __name__ == '__main__':
    unittest.main()
