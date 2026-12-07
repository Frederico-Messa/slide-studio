from __future__ import annotations

import json
import time
import unittest
import urllib.error

from studio.ai.tools import apply_operations, find_tool
from studio.ai.tools.reading import read_workspace, workspace_index
from studio.scripts import ScriptJobs, get_script, update_script
from support import ProjectTestCase, StudioHTTPTestCase


class ScriptTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.metadata = {'name':'Update faculty', 'description':'Example', 'parameters':[{'name':'count','label':'Count','type':'number','default':5,'required':False}]}
        update_script(self.project, 'update-faculty', self.metadata, 'import os\nfrom pathlib import Path\nroot = Path(os.environ["SLIDE_STUDIO_WORKSPACE"])\n(root / "result.txt").write_text("done")\n')

    def test_create_edit_undo_and_save(self) -> None:
        self.assertEqual(self.project.state()['scripts'][0]['name'], 'Update faculty')
        original = get_script(self.project, 'update-faculty')
        self.assertIn('result.txt', original['source'])
        update_script(self.project, 'renamed', {**self.metadata,'name':'Other'}, original['source'].replace('done','modified'), 'update-faculty')
        self.assertEqual(self.project.state()['scripts'][0]['id'], 'renamed')
        self.project.history_move(-1)
        self.assertEqual(self.project.state()['scripts'][0]['id'], 'update-faculty')
        self.project.history_move(1)
        self.assertEqual(self.project.state()['scripts'][0]['id'], 'renamed')
        self.project.save()
        self.assertTrue((self.project.workspace / 'scripts' / 'renamed' / 'main.py').is_file())

    def test_script_execution_is_one_undoable_operation(self) -> None:
        jobs = ScriptJobs(self.project)
        job = jobs.start('update-faculty', {'count':7})
        for _ in range(200):
            result = jobs.status(job)
            if result['status'] != 'running':
                break
            time.sleep(0.03)
        self.assertEqual(result['status'], 'complete',result)
        self.assertEqual((self.project.current / 'result.txt').read_text(), 'done')
        self.assertIn('result.txt', result['changed'])
        self.assertFalse((self.project.workspace / 'result.txt').exists())
        self.project.history_move(-1)
        self.assertFalse((self.project.current / 'result.txt').exists())
        self.project.history_move(1)
        self.project.save()
        self.assertEqual((self.project.workspace / 'result.txt').read_text(), 'done')

    def test_failed_script_does_not_change_workspace(self) -> None:
        source = 'import os\nfrom pathlib import Path\nPath(os.environ["SLIDE_STUDIO_WORKSPACE"]).joinpath("result.txt").write_text("temporary")\nraise RuntimeError("failure")\n'
        update_script(self.project, 'update-faculty', self.metadata, source, 'update-faculty')
        jobs = ScriptJobs(self.project)
        job = jobs.start('update-faculty', {})
        for _ in range(200):
            result = jobs.status(job)
            if result['status'] != 'running':
                break
            time.sleep(0.03)
        self.assertEqual(result['status'], 'failed',result)
        self.assertIn('RuntimeError',result['output'])
        self.assertFalse((self.project.current / 'result.txt').exists())

    def test_stop_script(self) -> None:
        update_script(self.project, 'update-faculty', self.metadata, 'import time\ntime.sleep(20)\n', 'update-faculty')
        jobs = ScriptJobs(self.project)
        job = jobs.start('update-faculty', {})
        jobs.stop(job)
        for _ in range(200):
            result = jobs.status(job)
            if result['status'] != 'running':
                break
            time.sleep(0.03)
        self.assertEqual(result['status'], 'cancelled',result)

    def test_script_edits_are_atomic(self) -> None:
        apply_operations(self.project, [{'op':'replace_script_text','id':'update-faculty','find':'done','replace':'changed'}])
        self.assertIn('changed', get_script(self.project,'update-faculty')['source'])
        with self.assertRaises(ValueError):
            apply_operations(self.project, [{'op':'replace_script_text','id':'update-faculty','find':'changed','replace':'oops'}, {'op':'replace_script_text','id':'update-faculty','find':'not here','replace':'no'}])
        self.assertIn('changed', get_script(self.project,'update-faculty')['source'])

    def test_fact_listing_and_reference_rewrite(self) -> None:
        pid = self.project.create_presentation('Overview')
        self.project.set_fact('Students','number','120',None,'example')
        self.project.set_fact('Faculty','number','50',None,'')
        self.project.update_source(pid,self.project.source(pid)+'\n{{fact:Students.number}}\n')
        self.assertNotIn('facts', workspace_index(self.project))
        self.assertIn('Faculty', read_workspace(self.project,'list_all_facts',find_tool('list_all_facts').check_text_arguments({}),self.project)['tables'])
        apply_operations(self.project, [{'op':'rename_fact','table':'Students','key':'number','new_key':'total'}])
        self.assertIn('{{fact:Students.total}}', self.project.source(pid))


class ScriptHTTPTests(StudioHTTPTestCase):
    def test_script_routes_and_refused_execution(self) -> None:
        metadata = {'name':'Sample', 'description':'', 'parameters':[]}
        source = 'import os\nfrom pathlib import Path\nPath(os.environ["SLIDE_STUDIO_WORKSPACE"]).joinpath("output.txt").write_text("test")\n'
        self.assertEqual(self.request('/api/state')['scripts'], [])
        self.request('/api/scripts', 'POST', {'id':'sample','metadata':metadata,'source':source})
        self.assertEqual(self.request('/api/state')['scripts'][0]['id'],'sample')
        self.assertEqual(self.request('/api/script?id=sample')['source'],source)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.request('/api/scripts/run','POST',{'id':'sample','parameters':{}})
        self.assertEqual(refused.exception.code, 400)
        self.assertIn('sandbox', json.load(refused.exception)['error'])
        self.assertFalse((self.workspace / 'output.txt').exists())
        self.request('/api/scripts','DELETE',{'id':'sample'})
        self.assertEqual(self.request('/api/state')['scripts'], [])


if __name__ == '__main__':
    unittest.main()
