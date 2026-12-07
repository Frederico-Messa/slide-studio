from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from typing import Any

from app import StudioServer
from studio.branding import Branding
from studio.project import Project


class TemporaryDirectoryTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / 'workspace'
        self.user_data = self.root / 'user-data'


class ProjectTestCase(TemporaryDirectoryTestCase):
    branding: Branding | None = None

    def setUp(self) -> None:
        super().setUp()
        self.project = Project(self.workspace, self.branding)
        self.addCleanup(self.project.temporary.cleanup)


class StudioHTTPTestCase(TemporaryDirectoryTestCase):
    server_mode = False

    def prepare_user_data(self) -> None:
        pass

    def setUp(self) -> None:
        super().setUp()
        self.prepare_user_data()
        self.server = StudioServer(('127.0.0.1', 0), self.workspace, self.user_data, self.root / 'logs', server_mode=self.server_mode, cache=self.root / 'cache')
        self.addCleanup(self.server.close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.context = self.server.local
        self.token = self.server.csrf
        self.cookie = ''

    def request(self, route: str, method: str = 'GET', data: dict[str, Any] | None = None, with_token: bool = True) -> Any:
        headers = {'Content-Type': 'application/json'}
        if with_token:
            headers['X-Studio-Token'] = self.token
        if self.cookie:
            headers['Cookie'] = self.cookie
        request = urllib.request.Request(self.base + route, method=method, headers=headers, data=None if data is None else json.dumps(data).encode())
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def job_result(self, job_id: str) -> dict[str, Any]:
        for _ in range(100):
            result = self.request('/api/ai/status?job=' + job_id)
            if result['status'] in ('complete', 'failed', 'cancelled'):
                return result
            time.sleep(0.01)
        raise AssertionError('Job did not complete')


def direct_quarto(arguments: list[str], writable: Path, working_directory: Path, read_only: tuple[Path, ...] = ()) -> list[str]:
    return ['quarto', *arguments]
