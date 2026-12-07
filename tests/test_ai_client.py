from __future__ import annotations

import contextlib
import io
import json
import time
import unittest
from threading import Event
from unittest.mock import Mock, patch

from studio.ai.jobs import AIJobs
from studio.ai.client import OpenRouter, clean_usage, reasoning_settings, request_stream_worker
from studio.cancellation import Cancelled
from support import TemporaryDirectoryTestCase


class ModelCatalogTests(TemporaryDirectoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.router = OpenRouter(self.user_data)
        self.router.update(key='test-key')

    def test_model_metadata_and_effort(self) -> None:
        catalog = {'data': [
            {'id':'vendor/reasoning','name':'Reasoning','context_length':16384,'reasoning':{'supported_efforts':['low','high']},'architecture':{'input_modalities':['text','image'],'output_modalities':['text']}},
            {'id':'vendor/text','name':'Text','context_length':4096,'architecture':{'input_modalities':['text'],'output_modalities':['text']}},
        ]}
        with patch('studio.ai.client.request_http', return_value=catalog) as request:
            models = self.router.models()
            self.assertEqual(self.router.models(), models)
            request.assert_called_once()
        self.assertEqual(models[0]['reasoningEfforts'], ['low', 'high'])
        self.assertEqual(models[0]['contextLength'], 16384)
        self.assertIsNone(models[1]['reasoningEfforts'])
        self.assertEqual(reasoning_settings('default'), {})
        self.assertEqual(reasoning_settings('max'), {'reasoning':{'effort':'max'}})
        with self.assertRaises(ValueError):
            reasoning_settings('infinite')

    def test_model_list_uses_unsaved_key_without_persisting(self) -> None:
        self.router.update(remove_key=True)
        with patch('studio.ai.client.request_http', return_value={'data': [{'id': 'vendor/vision', 'architecture': {'input_modalities': ['text', 'image'], 'output_modalities': ['text']}}, {'id': 'vendor/text', 'architecture': {'input_modalities': ['text'], 'output_modalities': ['text']}}]}) as request:
            models = self.router.models('unsaved-api-key')
        self.assertEqual(request.call_args.args[0], 'unsaved-api-key')
        self.assertTrue(models[1]['imageInput'])
        self.assertFalse(models[0]['imageInput'])
        self.assertFalse(self.router.status()['hasKey'])

    def test_usage_requires_actual_values(self) -> None:
        self.assertIsNone(clean_usage(None))
        self.assertIsNone(clean_usage({'prompt_tokens':'100','completion_tokens':2}))
        self.assertEqual(clean_usage({'prompt_tokens':123,'completion_tokens':456}),{'prompt_tokens':123,'completion_tokens':456})


class StreamingTests(unittest.TestCase):
    def test_streamed_reasoning_and_content(self) -> None:
        def line(item: dict) -> bytes:
            return ("data: " + json.dumps(item) + "\n").encode()
        class Stream:
            def __enter__(self):
                return iter([
                    b": keep alive\n",
                    line({"choices": [{"delta": {"reasoning_details": [{"type": "reasoning.text", "text": "Thinking..."}]}}]}),
                    line({"choices": [{"delta": {"content": '{"pt-BR":"sample",'}}]}),
                    line({"choices": [{"delta": {"content": '"en":"sample"}'}, "finish_reason": "stop"}]}),
                    b"data: [DONE]\n",
                ])
            def __exit__(self, *args):
                return None
        receiver = Mock()
        with patch("studio.ai.client.urllib.request.urlopen", return_value=Stream()) as urlopen:
            request_stream_worker(receiver, "secret", {"model": "provider/test", "messages": []})
        events = [call.args[0] for call in receiver.send.call_args_list]
        self.assertIn(("reasoning", "Thinking..."), events)
        self.assertEqual(events[-1][0], "complete")
        self.assertEqual(json.loads(events[-1][1]["choices"][0]["message"]["content"]), {"pt-BR": "sample", "en": "sample"})
        body = json.loads(urlopen.call_args.args[0].data)
        self.assertIs(body["stream"], True)
        self.assertNotIn("reasoning", body)
        self.assertIsNone(urlopen.call_args.kwargs["timeout"])

    def test_missing_done_is_an_error_not_partial_edit(self) -> None:
        class Stream:
            def __enter__(self):
                return iter([b'data: {"choices":[{"delta":{"content":"hello"}}]}\n'])
            def __exit__(self, *args):
                return None
        receiver = Mock()
        with patch("studio.ai.client.urllib.request.urlopen", return_value=Stream()):
            request_stream_worker(receiver, "secret", {"model": "test"})
        self.assertEqual(receiver.send.call_args.args[0][0], "error")
        self.assertIn("without [DONE]", receiver.send.call_args.args[0][1])


class LoggingTests(TemporaryDirectoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.router = OpenRouter(self.user_data)
        self.router.update(key="my-example-api-key")

    def test_streaming_has_no_overall_timeout_and_redacts_key_from_logs(self) -> None:
        receiver = Mock()
        receiver.poll.return_value = True
        receiver.recv.side_effect = [("reasoning", "Working"), ("content", 5), ("complete", {"choices": [{"message": {"content": "hello"}}]})]
        worker = Mock()
        worker.is_alive.return_value = True
        context = Mock()
        context.Pipe.return_value = (receiver, Mock())
        context.Process.return_value = worker
        payload = {"model": "provider/test", "messages": [{"role": "system", "content": "hello"}, {"role": "user", "content": "hello world"}]}
        with patch("studio.ai.client.multiprocessing.get_context", return_value=context):
            with self.assertLogs("studio.ai.client", level="INFO") as log, contextlib.redirect_stdout(io.StringIO()) as stream:
                result = self.router.completion(payload, Event())
        self.assertEqual(result["choices"][0]["message"]["content"], "hello")
        self.assertIn("Working", stream.getvalue())
        self.assertIn("OpenRouter streaming request", "\n".join(log.output))
        self.assertNotIn("my-example-api-key", "\n".join(log.output))
        receiver.close.assert_called_once()


class AIJobTests(unittest.TestCase):
    def test_job_cancel_and_result(self) -> None:
        jobs = AIJobs()
        def operation(cancelled: Event) -> dict:
            while not cancelled.is_set():
                time.sleep(0.01)
            raise Cancelled()
        job_id = jobs.start(operation)
        jobs.cancel(job_id)
        for _ in range(100):
            if jobs.status(job_id)['status'] == 'cancelled':
                break
            time.sleep(0.02)
        self.assertEqual(jobs.status(job_id)['status'], 'cancelled')
        self.assertEqual(jobs.active, None)

    def test_job_failure_is_logged_with_elapsed_time(self) -> None:
        jobs = AIJobs()

        def fail(cancelled: Event) -> dict[str, object]:
            raise ValueError("The provider declined the request")

        with self.assertLogs("studio.ai", level="ERROR") as log:
            job_id = jobs.start(fail)
            for attempt in range(100):
                if jobs.status(job_id)["status"] == "failed":
                    break
                time.sleep(0.01)
        self.assertEqual(jobs.status(job_id)["status"], "failed")
        self.assertIn("ValueError", "\n".join(log.output))
        self.assertIn("elapsed=", "\n".join(log.output))


if __name__ == '__main__':
    unittest.main()
