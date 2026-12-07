from __future__ import annotations

import unittest
from threading import Event
from unittest.mock import patch

from studio.ai.chats import ChatStore
from studio.ai.client import OpenRouter
from studio.ai.conversation import Assistant
from support import ProjectTestCase, StudioHTTPTestCase, TemporaryDirectoryTestCase


class ChatStoreTests(TemporaryDirectoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.chats = ChatStore(self.user_data)

    def test_create_branch_restore_and_persist(self) -> None:
        chat = self.chats.create('First')
        complete = self.chats.append_exchange(chat['id'], 0, 'Question', 'Answer')
        self.assertEqual(len(complete['messages']), 2)
        branch = self.chats.create('Branch', chat['id'], 2)
        self.chats.append_exchange(branch['id'], 0, 'Other', 'Response')
        self.assertEqual(len(self.chats.get(branch['id'])['messages']), 4)
        self.assertEqual(len(self.chats.get(chat['id'])['messages']), 2)
        self.chats.restore(branch['id'], 2)
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.chats.append_exchange(branch['id'], 0, 'Stale', 'Reply')
        self.assertEqual(len(ChatStore(self.user_data).get(branch['id'])['messages']), 2)
        self.assertEqual(self.chats.list()[0]['count'], 2)
        self.assertEqual(self.user_data.joinpath('chats.json').stat().st_mode & 0o777, 0o600)


class AIChatTests(ProjectTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = ChatStore(self.user_data)
        self.router = OpenRouter(self.user_data)
        self.router.update(key='test-key')
        self.assistant = Assistant(self.router, self.store, self.project)

    def test_chat_has_all_presentation_context(self) -> None:
        first = self.project.create_presentation('First')
        second = self.project.create_presentation('Second')
        self.project.set_fact('Students', 'count', '100', None, '')
        chat = self.store.create('Review')
        with patch.object(self.router, 'completion', return_value={'choices':[{'message':{'content':'I see both presentations.'}}]}) as completion:
            output = self.assistant.send(chat['id'], 'What is in the workspace?', False, 'vendor/example', 'default', None, Event())
        self.assertIn('both presentations', output['answer'])
        context = completion.call_args.args[0]['messages'][1]['content']
        self.assertIn(first, context)
        self.assertIn(second, context)
        self.assertNotIn('Students', context)
        self.assertIn('list_all_facts', [entry['function']['name'] for entry in completion.call_args.args[0]['tools']])
        self.assertIn('chat-', completion.call_args.args[0]['session_id'])
        self.assertEqual(len(self.store.get(chat['id'])['messages']), 2)

    def test_chat_only_persists_after_success_and_tracks_real_usage(self) -> None:
        self.project.create_presentation('Example')
        self.router.catalog = [{'id':'vendor/model','name':'Model','imageInput':False,'contextLength':131072,'reasoningEfforts':['low','high']}]
        usage = {'prompt_tokens':5000,'completion_tokens':120,'prompt_tokens_details':{'cached_tokens':3000}}
        with patch.object(self.router, 'completion', return_value={'choices':[{'message':{'content':'Answer'}}], 'usage':usage}) as completion:
            result = self.assistant.send('', 'Question?', False, 'vendor/model', 'low', None, Event())
        self.assertEqual(completion.call_args.args[0]['model'], 'vendor/model')
        self.assertEqual(completion.call_args.args[0]['reasoning'], {'effort':'low'})
        self.assertEqual(len(self.store.list()), 1)
        current = self.store.get(result['chat'])
        self.assertEqual(current['model'], 'vendor/model')
        self.assertEqual(current['reasoning_effort'], 'low')
        self.assertEqual(current['messages'][-1]['usage'], {'prompt_tokens':5000, 'completion_tokens':120, 'cached_tokens':3000, 'context_length':131072})
        with patch.object(self.router, 'completion', side_effect=ValueError('Network error')):
            with self.assertRaisesRegex(ValueError, 'Network error'):
                self.assistant.send('', 'Unsent', False, 'vendor/model', 'low', None, Event())
        self.assertEqual(len(self.store.list()), 1)

    def test_chat_settings_branch_and_restore_usage(self) -> None:
        item = self.store.append_new_exchange('One', 'Answer one', 'vendor/first', 'high', {'prompt_tokens':30,'completion_tokens':10})
        self.store.settings(item['id'], 'vendor/second', 'low')
        self.assertEqual(self.store.get(item['id'])['model'], 'vendor/second')
        branch = self.store.create('Branch',item['id'],2)
        self.assertEqual(branch['model'],'vendor/second')
        self.assertEqual(branch['messages'][1]['usage']['prompt_tokens'],30)
        self.store.append_exchange(branch['id'],0,'Two','Answer two',{'prompt_tokens':55,'completion_tokens':30},'vendor/second')
        self.store.restore(branch['id'],2)
        self.assertEqual(len(self.store.get(branch['id'])['messages']),2)
        with patch.object(self.router, 'completion', return_value={'choices':[{'message':{'content':'Answer three'}}]}) as completion:
            self.assistant.send(item['id'], 'Question three', False, 'vendor/second', 'default', None, Event())
        previous = completion.call_args.args[0]['messages']
        self.assertFalse(any('usage' in message for message in previous))

    def test_existing_chat_retains_model_and_reasoning_used(self) -> None:
        current = self.store.create('Existing')
        self.router.catalog = [{'id':'vendor/second', 'contextLength':8192, 'imageInput':False}]
        with patch.object(self.router, 'completion', return_value={'choices':[{'message':{'content':'Updated answer'}}], 'usage':{'prompt_tokens':140,'completion_tokens':20}}) as completion:
            self.assistant.send(current['id'], 'Updated question', False, 'vendor/second', 'medium', None, Event())
        saved = self.store.get(current['id'])
        self.assertEqual(saved['model'], 'vendor/second')
        self.assertEqual(saved['reasoning_effort'], 'medium')
        self.assertEqual(saved['messages'][-1]['usage']['context_length'],8192)
        self.assertEqual(completion.call_args.args[0]['reasoning'],{'effort':'medium'})


class ChatHTTPTests(StudioHTTPTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.context.openrouter.key = 'test-key'

    def test_first_message_is_the_creation_of_a_chat(self) -> None:
        release = Event()
        response = {'choices':[{'message':{'content':'The workspace is empty.'}}], 'usage':{'prompt_tokens':50,'completion_tokens':12}}
        def completion(*args: object) -> dict[str, object]:
            release.wait(2)
            return response
        with patch.object(self.context.openrouter, 'completion', side_effect=completion):
            started = self.request('/api/chat/message', 'POST', {'id':'','message':'What is here?','images':'none','model':'vendor/test','effort':'high'})
            self.assertEqual(self.request('/api/chats'), [])
            release.set()
            result = self.job_result(started['job'])
        self.assertEqual(result['status'],'complete')
        chat_id = result['result']['chat']
        self.assertEqual(self.request('/api/chat?id=' + chat_id)['messages'][-1]['usage']['prompt_tokens'],50)
        self.assertEqual(self.request('/api/chat?id=' + chat_id)['reasoning_effort'],'high')
        self.assertEqual(len(self.request('/api/chats')),1)
        updated = self.request('/api/chats/settings', 'POST', {'id':chat_id,'model':'vendor/other','effort':'low'})
        self.assertEqual(updated['model'],'vendor/other')
        self.assertEqual(updated['reasoning_effort'],'low')

    def test_failed_first_message_does_not_create_a_chat(self) -> None:
        with patch.object(self.context.openrouter, 'completion', side_effect=ValueError('Provider failed')):
            started = self.request('/api/chat/message', 'POST', {'id':'','message':'Hello','images':'none','model':'vendor/test','effort':'default'})
            result = self.job_result(started['job'])
        self.assertEqual(result['status'],'failed')
        self.assertEqual(self.request('/api/chats'),[])


if __name__ == '__main__':
    unittest.main()
