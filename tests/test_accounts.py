from __future__ import annotations

import io
import json
import re
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from studio.accounts import SESSION_SECONDS, Accounts, Sessions
from studio.update import PREVIOUS_VERSION, Updates
from support import StudioHTTPTestCase, TemporaryDirectoryTestCase


def write_users(user_data: Path) -> None:
    user_data.mkdir(parents=True, exist_ok=True)
    (user_data / 'users.json').write_text(json.dumps({'users': {'ana': {'password': 'first secret', 'admin': True}, 'bruno': {'password': 'second secret'}}}), encoding='utf-8')


class AccountStoreTests(TemporaryDirectoryTestCase):
    def test_accounts_reload_when_the_file_changes(self) -> None:
        write_users(self.user_data)
        accounts = Accounts(self.user_data / 'users.json')
        self.assertTrue(accounts.verify('ana', 'first secret').admin)
        self.assertIsNone(accounts.verify('ana', 'wrong'))
        self.assertFalse(accounts.account('bruno').admin)
        (self.user_data / 'users.json').write_text(json.dumps({'users': {'carla': {'password': 'third secret'}}}), encoding='utf-8')
        self.assertIsNone(accounts.account('ana'))
        self.assertEqual(accounts.names(), ['carla'])

    def test_invalid_accounts_are_rejected(self) -> None:
        self.user_data.mkdir()
        (self.user_data / 'users.json').write_text(json.dumps({'users': {'Ana Maria': {'password': 'x'}}}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Invalid user name'):
            Accounts(self.user_data / 'users.json').check()

    def test_sessions_persist_and_renew(self) -> None:
        sessions = Sessions(self.user_data / 'sessions.json')
        token = sessions.create('ana')
        stored = self.user_data.joinpath('sessions.json').read_text(encoding='utf-8')
        self.assertNotIn(token, stored)
        self.assertEqual(self.user_data.joinpath('sessions.json').stat().st_mode & 0o777, 0o600)
        reloaded = Sessions(self.user_data / 'sessions.json')
        session, renewed = reloaded.find(token)
        self.assertEqual(session.user, 'ana')
        self.assertFalse(renewed)
        session.expires = time.time() + SESSION_SECONDS / 2
        self.assertTrue(reloaded.find(token)[1])
        reloaded.remove(token)
        self.assertIsNone(Sessions(self.user_data / 'sessions.json').find(token))


class ServerModeTests(StudioHTTPTestCase):
    server_mode = True

    def prepare_user_data(self) -> None:
        write_users(self.user_data)

    def raw(self, route: str, method: str = 'GET', data: bytes | None = None, headers: dict[str, str] | None = None, cookie: str = '') -> Any:
        request = urllib.request.Request(self.base + route, method=method, data=data, headers={**(headers or {}), **({'Cookie': cookie} if cookie else {})})
        return urllib.request.urlopen(request, timeout=10)

    def sign_in(self, name: str, password: str) -> tuple[str, str]:
        request = urllib.request.Request(self.base + '/api/sign-in', method='POST', data=json.dumps({'username': name, 'password': password}).encode(), headers={'Content-Type': 'application/json', 'X-Studio-Token': self.server.csrf})
        with urllib.request.urlopen(request, timeout=5) as response:
            cookie = response.headers['Set-Cookie']
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Lax', cookie)
        pair = cookie.split(';')[0]
        with self.raw('/', cookie=pair) as response:
            token = re.search(r'name="studio-token" content="([^"]+)"', response.read().decode()).group(1)
        return pair, token

    def act_as(self, session: tuple[str, str]) -> None:
        self.cookie, self.token = session

    def error(self, route: str, method: str = 'GET', data: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.request(route, method, data)
        return raised.exception.code, json.load(raised.exception)

    def test_visitors_see_the_interface_but_not_the_workspace(self) -> None:
        with self.raw('/') as response:
            self.assertIn(f'content="{self.server.csrf}"', response.read().decode())
        self.assertEqual(self.request('/api/account'), {'mode': 'server', 'user': None, 'admin': False})
        self.assertEqual(self.request('/api/health')['revision'], 0)
        code, body = self.error('/api/state')
        self.assertEqual((code, body['signedOut']), (401, True))
        code, _ = self.error('/api/presentations', 'POST', {'name': 'Denied'})
        self.assertEqual(code, 401)
        code, body = self.error('/api/sign-in', 'POST', {'username': 'ana', 'password': 'wrong'})
        self.assertEqual((code, body['error']), (400, 'Wrong user name or password'))

    def test_users_share_saves_and_resolve_conflicts(self) -> None:
        ana, bruno = self.sign_in('ana', 'first secret'), self.sign_in('bruno', 'second secret')
        self.act_as(ana)
        self.assertEqual(self.request('/api/account'), {'mode': 'server', 'user': 'ana', 'admin': True})
        self.request('/api/presentations', 'POST', {'name': 'Overview'})
        self.act_as(bruno)
        self.assertEqual(self.request('/api/state')['presentations'], [])
        self.act_as(ana)
        self.request('/api/save', 'POST', {})
        self.act_as(bruno)
        state = self.request('/api/state')
        self.assertEqual([item['id'] for item in state['presentations']], ['overview'])
        self.assertEqual((state['updatedBy'], state['savedRevision'], state['newerSave']), ('ana', 1, None))
        self.request('/api/facts', 'POST', {'category': 'People', 'key': 'count', 'value': '10', 'updated': '2026'})
        self.act_as(ana)
        self.request('/api/facts', 'POST', {'category': 'People', 'key': 'count', 'value': '20', 'updated': '2026'})
        self.request('/api/save', 'POST', {})
        self.act_as(bruno)
        self.assertEqual(self.request('/api/state')['newerSave']['by'], 'ana')
        code, body = self.error('/api/save', 'POST', {})
        self.assertEqual((code, body['conflict'], body['savedBy']), (409, True, 'ana'))
        self.request('/api/save', 'POST', {'overwrite': True})
        saved = json.loads((self.workspace / 'facts.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['categories']['People']['count']['value'], '10')
        self.act_as(ana)
        self.request('/api/facts', 'POST', {'category': 'People', 'key': 'count', 'value': '30', 'updated': '2026'})
        code, _ = self.error('/api/save', 'POST', {})
        self.assertEqual(code, 409)
        self.request('/api/save/discard', 'POST', {})
        state = self.request('/api/state')
        self.assertEqual((state['dirty'], state['canUndo'], state['facts']['categories']['People']['count']['value']), (False, False, '10'))

    def test_signing_out_ends_the_session(self) -> None:
        self.act_as(self.sign_in('bruno', 'second secret'))
        self.request('/api/sign-out', 'POST', {})
        code, _ = self.error('/api/state')
        self.assertEqual(code, 401)

    def test_server_panel_is_for_administrators(self) -> None:
        self.act_as(self.sign_in('bruno', 'second secret'))
        self.request('/api/presentations', 'POST', {'name': 'Draft'})
        code, body = self.error('/api/admin/status')
        self.assertEqual(code, 400)
        self.assertIn('administrators', body['error'])
        self.act_as(self.sign_in('ana', 'first secret'))
        status = self.request('/api/admin/status')
        users = {user['name']: user for user in status['users']}
        self.assertTrue(users['ana']['connected'] and users['ana']['admin'])
        self.assertTrue(users['bruno']['unsaved'])
        self.assertIn('memory', status['machine'])
        self.request('/api/presentations', 'POST', {'name': 'Overview'})
        self.request('/api/save', 'POST', {})
        with self.raw('/api/admin/download?item=workspace', cookie=self.cookie) as response:
            self.assertEqual(response.headers['Content-Type'], 'application/zip')
            names = zipfile.ZipFile(io.BytesIO(response.read())).namelist()
        self.assertIn('workspace/presentations/overview/source.qmd', names)
        with self.raw('/api/admin/download?item=user-data', cookie=self.cookie) as response:
            self.assertIn('user-data/users.json', zipfile.ZipFile(io.BytesIO(response.read())).namelist())
        self.assertIn('text', self.request('/api/admin/logs?lines=20'))


class UpdateTests(TemporaryDirectoryTestCase):
    def archive(self, files: dict[str, str]) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            for name, text in files.items():
                archive.writestr(name, text)
        return buffer.getvalue()

    def test_update_replaces_application_files_and_keeps_data(self) -> None:
        application = self.root / 'application'
        (application / 'workspace').mkdir(parents=True)
        (application / 'workspace' / 'facts.json').write_text('kept', encoding='utf-8')
        (application / 'app.py').write_text('old', encoding='utf-8')
        (application / 'obsolete.py').write_text('old', encoding='utf-8')
        updates = Updates(application, frozenset({'workspace', 'user-data', 'logs'}))
        self.addCleanup(updates.discard)
        content = self.archive({'app.py': 'new', 'tests/test_ok.py': 'import unittest\n\nclass Ok(unittest.TestCase):\n    def test_ok(self) -> None:\n        pass\n', 'workspace/facts.json': 'replaced'})
        result = updates.receive(io.BytesIO(content), len(content))
        self.assertTrue(result['passed'], result['output'])
        updates.apply(result['id'])
        self.assertEqual((application / 'app.py').read_text(encoding='utf-8'), 'new')
        self.assertEqual((application / 'workspace' / 'facts.json').read_text(encoding='utf-8'), 'kept')
        self.assertFalse((application / 'obsolete.py').exists())
        self.assertEqual((application / PREVIOUS_VERSION / 'obsolete.py').read_text(encoding='utf-8'), 'old')

    def test_temporary_folder_inside_the_application_is_kept(self) -> None:
        import tempfile
        application = self.root / 'application'
        temporary = application / 'temporary-files'
        temporary.mkdir(parents=True)
        (application / 'app.py').write_text('old', encoding='utf-8')
        previous_tempdir = tempfile.tempdir
        tempfile.tempdir = str(temporary)
        self.addCleanup(setattr, tempfile, 'tempdir', previous_tempdir)
        updates = Updates(application, frozenset())
        self.addCleanup(updates.discard)
        content = self.archive({'app.py': 'new', 'tests/test_ok.py': 'import unittest\n\nclass Ok(unittest.TestCase):\n    def test_ok(self) -> None:\n        pass\n'})
        result = updates.receive(io.BytesIO(content), len(content))
        updates.apply(result['id'])
        self.assertEqual((application / 'app.py').read_text(encoding='utf-8'), 'new')
        self.assertTrue(temporary.is_dir())

    def test_failing_tests_block_the_update(self) -> None:
        updates = Updates(self.root, frozenset())
        self.addCleanup(updates.discard)
        content = self.archive({'release/app.py': 'new', 'release/tests/test_fail.py': 'import unittest\n\nclass Fail(unittest.TestCase):\n    def test_fail(self) -> None:\n        self.fail()\n'})
        result = updates.receive(io.BytesIO(content), len(content))
        self.assertFalse(result['passed'])
        with self.assertRaisesRegex(ValueError, 'failed'):
            updates.apply(result['id'])
        without_application = self.archive({'readme.txt': ''})
        with self.assertRaisesRegex(ValueError, 'app.py'):
            updates.receive(io.BytesIO(without_application), len(without_application))


if __name__ == '__main__':
    unittest.main()
