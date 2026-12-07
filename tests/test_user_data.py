from __future__ import annotations

import unittest

from studio.ai.client import OpenRouter
from studio.preferences import Preferences
from support import TemporaryDirectoryTestCase


class PreferenceTests(TemporaryDirectoryTestCase):
    def test_selection_persistence(self) -> None:
        values = {'presentation': 'overview', 'variant': 'complete', 'slide': 's014', 'language': 'en'}
        Preferences(self.user_data).update(values)
        self.assertEqual(Preferences(self.user_data).read(), values)
        self.assertEqual((self.user_data / 'preferences.json').stat().st_mode & 0o777, 0o600)

    def test_category_preference_persistence(self) -> None:
        Preferences(self.user_data).update({'factCategory': 'Students', 'assetCategory': 'Buildings'})
        self.assertEqual(Preferences(self.user_data).read()['assetCategory'], 'Buildings')

    def test_theme_persistence(self) -> None:
        preferences = Preferences(self.user_data)
        preferences.update({'theme': 'dark'})
        self.assertEqual(Preferences(self.user_data).read()['theme'], 'dark')
        with self.assertRaisesRegex(ValueError, 'appearance'):
            preferences.update({'theme': 'auto'})

    def test_model_choices_persistence(self) -> None:
        preferences = Preferences(self.user_data)
        preferences.update({'chatModel': 'vendor/chat', 'chatEffort': 'low'})
        values = Preferences(self.user_data).read()
        self.assertEqual(values['chatModel'], 'vendor/chat')
        self.assertEqual(values['chatEffort'], 'low')
        with self.assertRaisesRegex(ValueError, 'Invalid reasoning'):
            preferences.update({'chatEffort': 'huge'})
        with self.assertRaisesRegex(ValueError, 'Invalid preferences'):
            preferences.update({'editModel': 'vendor/edit'})


class APIKeyTests(TemporaryDirectoryTestCase):
    def test_key_persistence_and_removal(self) -> None:
        OpenRouter(self.user_data).update('test_api_key')
        stored = OpenRouter(self.user_data)
        self.assertEqual(stored.status(), {'hasKey': True})
        self.assertEqual((self.user_data / 'settings.json').stat().st_mode & 0o777, 0o600)
        stored.update(remove_key=True)
        self.assertFalse(OpenRouter(self.user_data).status()['hasKey'])


if __name__ == '__main__':
    unittest.main()
