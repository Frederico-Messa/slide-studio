from __future__ import annotations

from typing import Any, Protocol

from ..project import Project
from ..recipes import get_recipe
from . import harness
from .chats import ChatStore
from .client import OpenRouter
from .conversation import Assistant
from .jobs import AIJobs
from .tools.images import SlideRenderer

UNHANDLED = object()


class AIServer(Protocol):
    project: Project
    renderer: SlideRenderer
    openrouter: OpenRouter
    chats: ChatStore
    jobs: AIJobs
    server_port: int


def assistant(server: AIServer) -> Assistant:
    return Assistant(server.openrouter, server.chats, server.project, server.renderer, f'http://127.0.0.1:{server.server_port}')


def text(data: dict[str, Any], key: str, default: str = '') -> str:
    value = data.get(key, default)
    return value if isinstance(value, str) else default


def selection(data: dict[str, Any]) -> dict[str, Any] | None:
    value = data.get('selection')
    if value is not None and not isinstance(value, dict):
        raise ValueError('Invalid interface selection')
    return value


def get(server: AIServer, path: str, query: dict[str, list[str]]) -> Any:
    first = lambda key: query.get(key, [''])[0]
    if path == '/api/chats':
        return server.chats.list()
    if path == '/api/chat':
        return server.chats.get(first('id'))
    if path == '/api/settings':
        return server.openrouter.status()
    if path == '/api/models':
        return server.openrouter.models()
    if path == '/api/ai/status':
        return server.jobs.status(first('job'))
    return UNHANDLED


def post(server: AIServer, path: str, data: dict[str, Any]) -> Any:
    if path == '/api/models':
        return server.openrouter.models(text(data, 'key') or None)
    if path == '/api/settings':
        server.openrouter.update(data.get('key') if isinstance(data.get('key'), str) else None, data.get('removeKey') is True)
        return server.openrouter.status()
    if path == '/api/chats':
        return server.chats.create(text(data, 'name', 'Chat'), data.get('source'), data.get('until'), text(data, 'model'), text(data, 'effort', 'default'))
    if path == '/api/chats/settings':
        return server.chats.settings(text(data, 'id'), text(data, 'model'), text(data, 'effort', 'default'))
    if path == '/api/chats/rename':
        return server.chats.rename(text(data, 'id'), text(data, 'name'))
    if path == '/api/chats/restore':
        return server.chats.restore(text(data, 'id'), data.get('until'))
    if path == '/api/chat/message':
        chat_id, message, allow_edit = text(data, 'id'), text(data, 'message'), data.get('allowEdit') is True
        model, effort, chosen = text(data, 'model'), text(data, 'effort', 'default'), selection(data)
        if chat_id:
            server.chats.get(chat_id)
        return {'job': server.jobs.start(lambda cancelled: assistant(server).send(chat_id, message, allow_edit, model, effort, chosen, cancelled))}
    if path == '/api/recipes/run':
        model, effort, chosen = text(data, 'model'), text(data, 'effort', 'default'), selection(data)
        with server.project.lock:
            recipe = get_recipe(server.project, text(data, 'id'))
        message = harness.message('recipe', name=recipe['name'], instructions=recipe['instructions'])
        return {'job': server.jobs.start(lambda cancelled: assistant(server).send('', message, True, model, effort, chosen, cancelled, recipe['name']))}
    if path == '/api/ai/cancel':
        return server.jobs.cancel(text(data, 'job'))
    return UNHANDLED


def delete(server: AIServer, path: str, data: dict[str, Any]) -> Any:
    if path == '/api/chats':
        server.chats.delete(text(data, 'id'))
        return {'ok': True}
    return UNHANDLED
