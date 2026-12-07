from __future__ import annotations

import json
import logging
from threading import Event
from typing import Any

from ..cancellation import Cancelled
from ..project import LANGUAGES, Project
from . import harness
from .chats import ChatStore
from .client import OpenRouter, clean_usage, reasoning_settings
from .session import EditSession
from .tools import IMAGE_TOOL_NAMES, find_tool, tool_definitions
from .tools.images import SlideRenderer, render_images
from .tools.reading import read_workspace, workspace_index

MAX_ROUNDS = 48
MAX_TOOL_CALLS = 160
MAX_REPEATS = 3
LOGGER = logging.getLogger('studio.ai')


def current_selection(project: Project, selection: Any) -> dict[str, str]:
    if not isinstance(selection, dict) or not isinstance(selection.get('presentation'), str):
        return {}
    identifier = selection['presentation']
    with project.lock:
        if identifier not in {item['id'] for item in project.presentations()}:
            return {}
        current = {'presentation': identifier}
        if selection.get('language') in LANGUAGES:
            current['language'] = selection['language']
        variant = selection.get('variant')
        if isinstance(variant, str) and variant in project.variants(identifier)['variants']:
            current['variant'] = variant
        slide = selection.get('slide')
        if isinstance(slide, str) and slide in project.slide_ids(identifier):
            current['slide'] = slide
        return current


def history_messages(chat: dict[str, Any] | None) -> list[dict[str, Any]]:
    messages = list[dict[str, Any]]()
    for entry in (chat or {}).get('messages', []):
        content = entry['content']
        if entry['role'] == 'assistant' and entry.get('changes'):
            content = harness.message('changes', answer=content, files=', '.join(entry['changes']))
        messages.append({'role': entry['role'], 'content': content})
    return messages


class Assistant:
    def __init__(self, client: OpenRouter, chats: ChatStore, project: Project, renderer: SlideRenderer | None = None, base_url: str = ''):
        self.client = client
        self.chats = chats
        self.project = project
        self.renderer = renderer
        self.base_url = base_url

    def send(self, chat_id: str, text: str, allow_edit: bool, model: str, effort: str, selection: Any, cancelled: Event, name: str = 'Chat') -> dict[str, Any]:
        if not model or len(model) > 256:
            raise ValueError('Choose an OpenRouter model')
        if not text.strip():
            raise ValueError('Provide a message')
        reasoning_settings(effort)
        chat = self.chats.get(chat_id) if chat_id else None
        selected = current_selection(self.project, selection)
        content = harness.message('selection', selection=json.dumps(selected, ensure_ascii=False), message=text) if selected else text
        messages = [
            {'role': 'system', 'content': harness.system_prompt(allow_edit, self.project.branding.name, list(LANGUAGES), MAX_ROUNDS, MAX_TOOL_CALLS)},
            {'role': 'user', 'content': harness.message('workspace-index', index=json.dumps(workspace_index(self.project), ensure_ascii=False))},
            *history_messages(chat),
            {'role': 'user', 'content': content},
        ]
        session_id = 'chat-' + (chat_id or 'new')
        session = EditSession(self.project) if allow_edit else None
        try:
            result, images = self.converse(messages, model, effort, session_id, cancelled, session)
            answer = result['choices'][0]['message'].get('content')
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError('The model did not return an answer')
            if cancelled.is_set():
                raise Cancelled('Request cancelled')
            if chat is not None:
                self.chats.check_revision(chat['id'], chat['revision'])
            changes = session.commit(cancelled) if session is not None else []
            LOGGER.info('AI message finished: edits_allowed=%s, edit_calls=%d, changed_files=%d, rendered_images=%d', allow_edit, session.revisions if session else 0, len(changes), images)
        finally:
            if session is not None:
                session.close()
        usage = clean_usage(result.get('usage'))
        context_length = self.client.context_length(model)
        if usage and context_length:
            usage['context_length'] = context_length
        if chat is not None:
            stored = self.chats.append_exchange(chat['id'], chat['revision'], text, answer, usage, model, effort, changes)
        else:
            stored = self.chats.append_new_exchange(text, answer, model, effort, usage, name, changes)
        return {'chat': stored['id'], 'answer': answer, 'images': images, 'usage': usage, 'changes': changes}

    def converse(self, messages: list[dict[str, Any]], model: str, effort: str, session_id: str, cancelled: Event, session: EditSession | None) -> tuple[dict[str, Any], int]:
        definitions = tool_definitions(session is not None)
        calls_made = 0
        images = 0
        repeated = dict[str, int]()
        for _ in range(MAX_ROUNDS):
            if cancelled.is_set():
                raise Cancelled('Request cancelled')
            result = self.client.completion({'model': model, 'session_id': session_id, 'messages': messages, 'tools': definitions, 'tool_choice': 'auto', **reasoning_settings(effort)}, cancelled)
            response = result['choices'][0]['message']
            calls = response.get('tool_calls') or []
            if not calls:
                return result, images
            calls_made += len(calls)
            if calls_made > MAX_TOOL_CALLS:
                raise ValueError(f'More than {MAX_TOOL_CALLS} tool calls in one message')
            messages.append({'role': 'assistant', 'content': response.get('content') or None, 'tool_calls': calls})
            visual_parts = list[dict[str, Any]]()
            for call in calls:
                try:
                    reply, parts = self.run_tool(call, model, cancelled, session, repeated)
                    visual_parts.extend(parts)
                    images += sum(part['type'] == 'image_url' for part in parts)
                except Cancelled:
                    raise
                except (KeyError, TypeError, ValueError, json.JSONDecodeError, OSError) as exc:
                    reply = {'error': str(exc)}
                messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': json.dumps(reply, ensure_ascii=False)})
            if visual_parts:
                messages.append({'role': 'user', 'content': [{'type': 'text', 'text': harness.message('rendered-slides')}, *visual_parts]})
        raise ValueError(f'The model used more than {MAX_ROUNDS} rounds of tool calls')

    def run_tool(self, call: dict[str, Any], model: str, cancelled: Event, session: EditSession | None, repeated: dict[str, int]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        tool = find_tool(call['function']['name'])
        arguments = json.loads(call['function']['arguments'] or '{}')
        if tool.edits:
            if session is None:
                raise ValueError('This message does not allow editing')
            if not isinstance(arguments, dict) or set(arguments) != {'edits'}:
                raise ValueError('apply_edits takes only an edits array')
            repeated.clear()
            return session.apply(arguments['edits'], cancelled), []
        arguments = tool.check_text_arguments(arguments)
        signature = json.dumps([tool.name, arguments], sort_keys=True)
        repeated[signature] = repeated.get(signature, 0) + 1
        if repeated[signature] > MAX_REPEATS:
            raise ValueError('This read was already made; use its earlier result')
        current = session.current() if session is not None else self.project
        if tool.name in IMAGE_TOOL_NAMES:
            if self.renderer is None or not self.base_url:
                raise ValueError('Slide rendering is unavailable')
            if not self.client.model_accepts_images(model):
                raise ValueError('The selected model does not accept images')
            return render_images(current, tool.name, arguments, self.renderer, self.base_url, cancelled)
        return read_workspace(current, tool.name, arguments, baseline=self.project), []
