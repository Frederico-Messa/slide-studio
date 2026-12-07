from __future__ import annotations

import json
import unittest
import urllib.request

from studio.ai.tools import apply_operations, find_tool
from studio.ai.tools.reading import read_workspace, workspace_index
from studio.recipes import get_recipe, list_recipes, remove_recipe, update_recipe
from support import ProjectTestCase, StudioHTTPTestCase


class RecipeTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.first = self.project.create_presentation('First')
        self.second = self.project.create_presentation('Second')
        self.project.set_fact('Administration', 'dean', 'Alice', None, '')
        update_recipe(self.project, 'refresh-dean', {'name': 'Update dean', 'description': 'Use current facts'}, 'Read facts, update both presentations.')

    def test_recipe_lifecycle_and_retrieval(self) -> None:
        self.assertEqual(list_recipes(self.project)[0]['id'], 'refresh-dean')
        self.assertEqual(get_recipe(self.project, 'refresh-dean')['instructions'], 'Read facts, update both presentations.')
        self.assertEqual(read_workspace(self.project, 'read_recipe', find_tool('read_recipe').check_text_arguments({'id': 'refresh-dean'}), self.project)['name'], 'Update dean')
        self.assertEqual(workspace_index(self.project)['recipes'], [{'id': 'refresh-dean', 'name': 'Update dean', 'description': 'Use current facts'}])
        self.assertNotIn('Read facts, update both presentations.', json.dumps(workspace_index(self.project)))
        update_recipe(self.project, 'refresh-leadership', {'name': 'Update leadership', 'description': ''}, 'Use current data.', previous='refresh-dean')
        self.assertEqual([r['id'] for r in list_recipes(self.project)], ['refresh-leadership'])
        remove_recipe(self.project, 'refresh-leadership')
        self.assertEqual(list_recipes(self.project), [])
        self.assertTrue(self.project.history_move(-1))
        self.assertEqual(get_recipe(self.project, 'refresh-leadership')['instructions'], 'Use current data.')

    def test_ai_operations_manage_recipes(self) -> None:
        apply_operations(self.project, [{'op':'replace_recipe_text','id':'refresh-dean','find':'update','replace':'review'}])
        self.assertIn('review both', get_recipe(self.project, 'refresh-dean')['instructions'])
        apply_operations(self.project, [{'op':'create_recipe','id':'another','instructions':'Do this.', 'metadata':{'name':'Another', 'description':''}}])
        self.assertEqual(get_recipe(self.project, 'another')['instructions'], 'Do this.')

    def test_cross_presentation_and_fact_edits_are_one_atomic_change(self) -> None:
        before = self.project.position
        changes = {'edits': [
            {'op':'set_fact','table':'Administration','key':'dean','value':'Bob'},
            {'op':'set_presentation_name','presentation':self.first,'name':'First revised'},
            {'op':'set_presentation_name','presentation':self.second,'name':'Second revised'},
            {'op':'set_recipe_metadata','id':'refresh-dean','metadata':{'name':'Review leadership','description':'Latest facts'}},
        ]}
        apply_operations(self.project, changes['edits'])
        self.assertEqual(self.project.position, before + 1)
        self.assertEqual(self.project.facts()['categories']['Administration']['dean']['value'], 'Bob')
        self.assertEqual([p['name'] for p in self.project.presentations()], ['First revised','Second revised'])
        self.assertEqual(get_recipe(self.project, 'refresh-dean')['name'], 'Review leadership')
        self.project.history_move(-1)
        self.assertEqual([p['name'] for p in self.project.presentations()], ['First','Second'])
        self.assertEqual(self.project.facts()['categories']['Administration']['dean']['value'], 'Alice')
        self.project.history_move(1)
        self.assertEqual(self.project.facts()['categories']['Administration']['dean']['value'], 'Bob')

    def test_failed_batch_is_atomic(self) -> None:
        baseline = self.project.digest
        before = self.project.position
        with self.assertRaises(ValueError):
            apply_operations(self.project, [
                {'op':'set_fact','table':'Administration','key':'dean','value':'Carol'},
                {'op':'set_presentation_name','presentation':'does-not-exist','name':'No'},
            ])
        self.assertEqual(self.project.digest, baseline)
        self.assertEqual(self.project.position, before)
        with self.assertRaises(ValueError):
            apply_operations(self.project, [{'op':'set_presentation_name','name':'Missing ID'}])

    def test_invalid_recipe_instructions(self) -> None:
        with self.assertRaises(ValueError):
            update_recipe(self.project, 'empty', {'name':'Empty','description':''}, '   ')
        with self.assertRaises(ValueError):
            apply_operations(self.project, [{'op':'replace_recipe_instructions','id':'refresh-dean','instructions':'\x00'}])


class RecipeHTTPTests(StudioHTTPTestCase):
    def test_recipe_endpoints(self) -> None:
        pid = self.context.project.create_presentation('First')
        self.context.project.set_fact('People', 'dean', 'Alice', None, '')
        self.assertEqual(self.request('/api/state')['recipes'], [])
        with urllib.request.urlopen(self.base + '/static/recipes.js', timeout=5) as response:
            self.assertIn(b'openRunRecipe', response.read())
        self.request('/api/recipes', 'POST', {'id':'dean-update', 'metadata':{'name':'Dean update','description':'Use current facts'}, 'instructions':'Check facts and revise presentation text.'})
        self.assertEqual(self.request('/api/recipe?id=dean-update')['instructions'], 'Check facts and revise presentation text.')
        self.assertEqual(self.request('/api/state')['recipes'][0]['id'], 'dean-update')
        self.request('/api/recipes', 'DELETE', {'id':'dean-update'})
        self.assertEqual(self.request('/api/state')['recipes'], [])


if __name__ == '__main__':
    unittest.main()
