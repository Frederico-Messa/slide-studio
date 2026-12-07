from __future__ import annotations

import copy
import json
import re
import unittest
from pathlib import Path
from threading import Event
from typing import Any, Callable

from studio.ai import harness
from studio.ai.chats import ChatStore
from studio.ai.client import OpenRouter
from studio.ai.conversation import Assistant
from studio.cancellation import Cancelled
from studio.project import Project
from support import ProjectTestCase, StudioHTTPTestCase


def tool_call(name: str, arguments: dict[str, Any], call_id: str = 'call-1') -> dict[str, Any]:
    return {'choices': [{'message': {'content': None, 'tool_calls': [{'id': call_id, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}]}}]}


def answer(text: str, usage: dict[str, Any] | None = None) -> dict[str, Any]:
    return {'choices': [{'message': {'content': text}}], **({'usage': usage} if usage else {})}


class FakeClient(OpenRouter):
    def __init__(self, directory: Path, replies: list[dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]]]):
        super().__init__(directory)
        self.replies = replies
        self.payloads = list[dict[str, Any]]()

    def completion(self, payload: dict[str, Any], cancelled: Event) -> dict[str, Any]:
        self.payloads.append(copy.deepcopy(payload))
        reply = self.replies.pop(0)
        return reply(payload) if callable(reply) else reply

    def model_accepts_images(self, model: str) -> bool:
        return True


class ConversationTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pid = self.project.create_presentation('Example')
        self.chats = ChatStore(self.user_data)

    def assistant(self, replies: list[Any], renderer: Any = None) -> tuple[Assistant, FakeClient]:
        client = FakeClient(self.user_data, replies)
        return Assistant(client, self.chats, self.project, renderer, 'http://127.0.0.1:1' if renderer else ''), client

    def rename(self, replacement: str = 'Renamed') -> dict[str, Any]:
        return tool_call('apply_edits', {'edits': [{'op': 'replace_text', 'presentation': self.pid, 'target': 'slide', 'slide_ids': ['opening'], 'find': 'Example', 'replace': replacement}]})

    def test_reading_message_has_no_edit_tool_and_stores_the_exchange(self) -> None:
        assistant, client = self.assistant([answer('It has one slide.', {'prompt_tokens': 10, 'completion_tokens': 2})])
        position = self.project.position
        result = assistant.send('', 'What is here?', False, 'vendor/model', 'default', {'presentation': self.pid, 'slide': 'opening'}, Event())
        payload = client.payloads[0]
        self.assertNotIn('apply_edits', [entry['function']['name'] for entry in payload['tools']])
        self.assertIn('does not allow editing', payload['messages'][0]['content'])
        self.assertIn(self.pid, payload['messages'][1]['content'])
        self.assertIn('"slide": "opening"', payload['messages'][-1]['content'])
        stored = self.chats.get(result['chat'])
        self.assertEqual([entry['content'] for entry in stored['messages']], ['What is here?', 'It has one slide.'])
        self.assertEqual(stored['messages'][1]['usage']['prompt_tokens'], 10)
        self.assertEqual(self.project.position, position)

    def test_edits_are_staged_inspected_and_committed_as_one_step(self) -> None:
        original = self.project.source(self.pid)
        position = self.project.position

        def inspect(payload: dict[str, Any]) -> dict[str, Any]:
            self.assertEqual(self.project.source(self.pid), original)
            return tool_call('read_slide_source', {'presentation': self.pid, 'slide': 'opening'}, 'call-3')

        assistant, client = self.assistant([self.rename(), tool_call('apply_edits', {'edits': [{'op': 'set_slide_description', 'presentation': self.pid, 'slide_id': 'opening', 'description': 'Cover'}]}, 'call-2'), inspect, answer('Renamed the title.')])
        result = assistant.send('', 'Rename the title', True, 'vendor/model', 'default', None, Event())
        self.assertIn('Renamed', json.loads(client.payloads[3]['messages'][-1]['content'])['source'])
        self.assertIn('apply_edits', [entry['function']['name'] for entry in client.payloads[0]['tools']])
        self.assertIn('allows editing', client.payloads[0]['messages'][0]['content'])
        self.assertEqual(self.project.position, position + 1)
        self.assertIn('Renamed', self.project.source(self.pid))
        self.assertEqual(result['changes'], [f'presentations/{self.pid}/slides.json', f'presentations/{self.pid}/source.qmd'])
        self.assertEqual(self.chats.get(result['chat'])['messages'][1]['changes'], result['changes'])
        self.project.history_move(-1)
        self.assertEqual(self.project.source(self.pid), original)

    def test_history_tells_the_model_which_files_changed(self) -> None:
        assistant, _ = self.assistant([self.rename(), answer('Done.')])
        first = assistant.send('', 'Rename', True, 'vendor/model', 'default', None, Event())
        assistant, client = self.assistant([answer('It was renamed.')])
        assistant.send(first['chat'], 'What changed?', False, 'vendor/model', 'default', None, Event())
        history = [entry['content'] for entry in client.payloads[0]['messages'][2:]]
        self.assertEqual(history[0], 'Rename')
        self.assertIn(f'presentations/{self.pid}/source.qmd', history[1])

    def test_a_failed_operation_returns_an_error_the_model_can_correct(self) -> None:
        wrong = tool_call('apply_edits', {'edits': [{'op': 'replace_text', 'presentation': self.pid, 'target': 'slide', 'slide_ids': ['opening'], 'find': 'Missing', 'replace': 'X'}]})
        assistant, client = self.assistant([wrong, self.rename(), answer('Fixed.')])
        assistant.send('', 'Rename', True, 'vendor/model', 'default', None, Event())
        self.assertIn('Exact text not found', client.payloads[1]['messages'][-1]['content'])
        self.assertIn('Renamed', self.project.source(self.pid))

    def test_cancellation_failure_and_concurrent_changes_discard_staged_edits(self) -> None:
        original = self.project.source(self.pid)
        cancelled = Event()

        def stop(payload: dict[str, Any]) -> dict[str, Any]:
            cancelled.set()
            return answer('Done.')

        assistant, _ = self.assistant([self.rename(), stop])
        with self.assertRaises(Cancelled):
            assistant.send('', 'Rename', True, 'vendor/model', 'default', None, cancelled)

        def fail(payload: dict[str, Any]) -> dict[str, Any]:
            raise ValueError('Provider unavailable')

        assistant, _ = self.assistant([self.rename(), fail])
        with self.assertRaisesRegex(ValueError, 'Provider unavailable'):
            assistant.send('', 'Rename', True, 'vendor/model', 'default', None, Event())

        def interfere(payload: dict[str, Any]) -> dict[str, Any]:
            self.project.set_fact('Other', 'value', '1', None, '')
            return answer('Done.')

        assistant, _ = self.assistant([self.rename(), interfere])
        with self.assertRaisesRegex(ValueError, 'workspace changed'):
            assistant.send('', 'Rename', True, 'vendor/model', 'default', None, Event())
        self.assertEqual(self.project.source(self.pid), original)
        self.assertEqual(self.chats.list(), [])

    def test_reading_message_cannot_call_the_edit_tool(self) -> None:
        assistant, client = self.assistant([self.rename(), answer('I cannot.')])
        assistant.send('', 'Rename', False, 'vendor/model', 'default', None, Event())
        self.assertIn('does not allow editing', client.payloads[1]['messages'][-1]['content'])
        self.assertNotIn('Renamed', self.project.source(self.pid))

    def test_rendered_slides_come_from_the_staged_workspace(self) -> None:
        sources = list[str]()

        class Renderer:
            def slide_images(self, pid: str, variant: str, scope: str, slide: str, base_url: str, cancelled: Event, source_project: Project | None = None) -> list[tuple[str, str, bytes]]:
                assert source_project is not None
                sources.append(source_project.source(pid))
                return [('pt-BR', slide, b'jpg'), ('en', slide, b'jpg')]

        assistant, client = self.assistant([self.rename(), tool_call('read_slide_images', {'presentation': self.pid, 'slide': 'opening'}, 'call-2'), answer('Looks fine.')], Renderer())
        result = assistant.send('', 'Rename and check', True, 'vendor/vision', 'default', None, Event())
        self.assertIn('Renamed', sources[0])
        self.assertEqual(result['images'], 2)
        images = client.payloads[2]['messages'][-1]['content']
        self.assertEqual(sum(part['type'] == 'image_url' for part in images), 2)

    def test_stale_chat_is_not_overwritten(self) -> None:
        chat = self.chats.create('Review')

        def branch(payload: dict[str, Any]) -> dict[str, Any]:
            self.chats.append_exchange(chat['id'], 0, 'Elsewhere', 'Reply')
            return answer('Done.')

        assistant, _ = self.assistant([self.rename(), branch])
        with self.assertRaisesRegex(ValueError, 'chat changed'):
            assistant.send(chat['id'], 'Rename', True, 'vendor/model', 'default', None, Event())
        self.assertNotIn('Renamed', self.project.source(self.pid))


class HarnessTests(unittest.TestCase):
    def test_every_prompt_file_is_used_with_its_declared_placeholders(self) -> None:
        self.assertEqual(harness.prompt_files(), harness.used_prompt_files())
        for name, placeholders in harness.MESSAGES.items():
            self.assertEqual(set(harness.template(f'messages/{name}.md').get_identifiers()), placeholders, name)

    def test_system_prompt_fills_every_placeholder(self) -> None:
        for allow_edit in (True, False):
            prompt = harness.system_prompt(allow_edit, 'Studio', ['pt-BR', 'en'], 48, 160)
            self.assertNotRegex(prompt, r'\$\{?[a-z_]+')
            self.assertIn('pt-BR, en', prompt)
            self.assertIn('48 rounds', prompt)

    def test_harness_text_is_not_written_in_python_code(self) -> None:
        package = Path(harness.__file__).parent
        for path in [package / 'conversation.py', package / 'routes.py']:
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(re.search(r"'(You|Answer|Treat|Use the) ", text), path.name)


class RecipeRunTests(StudioHTTPTestCase):
    def test_recipe_runs_as_a_new_editing_chat(self) -> None:
        pid = self.request('/api/presentations', 'POST', {'name': 'Example'})['id']
        self.request('/api/recipes', 'POST', {'id': 'rename', 'metadata': {'name': 'Rename title', 'description': ''}, 'instructions': 'Rename the cover.'})
        replies = [tool_call('apply_edits', {'edits': [{'op': 'replace_text', 'presentation': pid, 'target': 'slide', 'slide_ids': ['opening'], 'find': 'Example', 'replace': 'Renamed'}]}), answer('Renamed the cover.')]
        client = FakeClient(self.user_data, replies)
        self.context.openrouter = client
        result = self.job_result(self.request('/api/recipes/run', 'POST', {'id': 'rename', 'model': 'vendor/model', 'effort': 'default'})['job'])
        self.assertEqual(result['status'], 'complete', result)
        chat = self.request('/api/chat?id=' + result['result']['chat'])
        self.assertEqual(chat['name'], 'Rename title')
        self.assertIn('Rename the cover.', chat['messages'][0]['content'])
        self.assertIn('apply_edits', [entry['function']['name'] for entry in client.payloads[0]['tools']])
        self.assertIn('Renamed', self.context.project.source(pid))

    def test_chat_message_route_respects_allow_edit(self) -> None:
        pid = self.request('/api/presentations', 'POST', {'name': 'Example'})['id']
        client = FakeClient(self.user_data, [answer('Read only.'), answer('Editing allowed.')])
        self.context.openrouter = client
        first = self.job_result(self.request('/api/chat/message', 'POST', {'message': 'Hello', 'model': 'vendor/model', 'selection': {'presentation': pid}})['job'])
        second = self.job_result(self.request('/api/chat/message', 'POST', {'id': first['result']['chat'], 'message': 'Edit', 'model': 'vendor/model', 'allowEdit': True})['job'])
        self.assertEqual(second['status'], 'complete')
        self.assertEqual([('apply_edits' in [entry['function']['name'] for entry in payload['tools']]) for payload in client.payloads], [False, True])


if __name__ == '__main__':
    unittest.main()
