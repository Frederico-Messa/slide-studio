from __future__ import annotations

import json
import logging
import multiprocessing
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from threading import Event, RLock
from typing import Any

from ..cancellation import Cancelled

REASONING_EFFORTS = ('default', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')


def reasoning_settings(effort: str) -> dict[str, Any]:
    if effort not in REASONING_EFFORTS:
        raise ValueError('Invalid reasoning effort')
    return {} if effort == 'default' else {'reasoning': {'effort': effort}}


def clean_usage(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    prompt = data.get('prompt_tokens')
    completion = data.get('completion_tokens')
    if not isinstance(prompt, int) or isinstance(prompt, bool) or prompt < 0 or not isinstance(completion, int) or isinstance(completion, bool) or completion < 0:
        return None
    cleaned: dict[str, Any] = {'prompt_tokens': prompt, 'completion_tokens': completion}
    details = data.get('prompt_tokens_details')
    if isinstance(details, dict) and isinstance(details.get('cached_tokens'), int) and details['cached_tokens'] >= 0:
        cleaned['cached_tokens'] = details['cached_tokens']
    return cleaned

BASE_URL = "https://openrouter.ai/api/v1"
MODELS_TIMEOUT_SECONDS = 30
LOGGER = logging.getLogger("studio.ai.client")


def request_http(key: str, endpoint: str, payload: dict[str, Any] | None = None, timeout: float = MODELS_TIMEOUT_SECONDS) -> dict[str, Any]:
    request = urllib.request.Request(
        BASE_URL + endpoint,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        error = exc.read(3000).decode("utf-8", errors="replace").replace(key, "[REDACTED]")
        request_id = exc.headers.get("x-request-id") or exc.headers.get("cf-ray") or "unknown"
        retry_after = exc.headers.get("retry-after")
        details = f"request_id={request_id}" + (f", retry_after={retry_after}" if retry_after else "")
        raise ValueError(f"OpenRouter HTTP {exc.code} ({details}): {error}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"Cannot connect to OpenRouter: {exc.reason}") from exc
    except TimeoutError as exc:
        raise TimeoutError(f"OpenRouter network timed out after {timeout:g} seconds") from exc


def request_stream_worker(connection: Any, key: str, payload: dict[str, Any]) -> None:
    request = urllib.request.Request(
        BASE_URL + "/chat/completions",
        data=json.dumps({**payload, "stream": True, "stream_options": {"include_usage": True}}, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "text/event-stream"},
        method="POST",
    )
    chunks: list[str] = []
    tool_calls: dict[int, dict[str, Any]] = {}
    saw_done = False
    finish_reason: str | None = None
    try:
        with urllib.request.urlopen(request, timeout=None) as response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload_text = line[5:].strip()
                if payload_text == "[DONE]":
                    saw_done = True
                    break
                if not payload_text:
                    continue
                item = json.loads(payload_text)
                if item.get("error"):
                    raise ValueError(f"OpenRouter streaming error: {item['error']}")
                if isinstance(item.get("usage"), dict):
                    connection.send(("usage", item["usage"]))
                for choice in item.get("choices", []):
                    delta = choice.get("delta") or {}
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
                    for item in delta.get("tool_calls", []) or []:
                        index = item.get("index", 0)
                        record = tool_calls.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        if item.get("id"):
                            record["id"] = item["id"]
                        function = item.get("function") or {}
                        for field in ("name", "arguments"):
                            if isinstance(function.get(field), str):
                                record["function"][field] += function[field]
                    content = delta.get("content")
                    if isinstance(content, str) and content:
                        chunks.append(content)
                        connection.send(("content", len(content)))
                    reasoning = delta.get("reasoning")
                    if not isinstance(reasoning, str) or not reasoning:
                        reasoning = "".join(str(part.get("text", "")) for part in delta.get("reasoning_details", []) if isinstance(part, dict) and part.get("type") in ("reasoning.text", "reasoning.summary"))
                    if reasoning:
                        connection.send(("reasoning", reasoning))
        if not saw_done:
            raise ValueError("OpenRouter stream ended without [DONE]")
        if finish_reason in ("length", "error", "content_filter"):
            raise ValueError(f"OpenRouter stopped with finish_reason={finish_reason}")
        message: dict[str, Any] = {"content": "".join(chunks)}
        if tool_calls:
            message["tool_calls"] = [tool_calls[index] for index in sorted(tool_calls)]
        connection.send(("complete", {"choices": [{"message": message}]}))
    except urllib.error.HTTPError as exc:
        body = exc.read(3000).decode("utf-8", errors="replace")
        connection.send(("error", f"OpenRouter HTTP {exc.code}: {body}".replace(key, "[REDACTED]")))
    except Exception as exc:
        connection.send(("error", f"{type(exc).__name__}: {exc}".replace(key, "[REDACTED]")))
    finally:
        connection.close()



class OpenRouter:
    def __init__(self, directory: Path):
        self.path = directory / "settings.json"
        self.key = ""
        self.lock = RLock()
        self.catalog: list[dict[str, Any]] | None = None
        self.catalog_time = 0.0
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.key = str(data.get("key", ""))

    def status(self) -> dict[str, str | bool]:
        with self.lock:
            return {"hasKey": bool(self.key)}

    def update(self, key: str | None = None, remove_key: bool = False) -> None:
        with self.lock:
            if remove_key or key is not None:
                self.catalog = None
                self.catalog_time = 0.0
            if remove_key:
                self.key = ""
            elif key is not None:
                self.key = key.strip()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            fd = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"key": self.key}, stream)
            os.replace(temporary, self.path)
            self.path.chmod(0o600)

    def models(self, temporary_key: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            key = temporary_key.strip() if temporary_key else self.key
        if not key:
            raise ValueError("Configure an OpenRouter API key")
        with self.lock:
            if not temporary_key and self.catalog is not None and time.monotonic() - self.catalog_time < 600:
                return self.catalog
        raw = request_http(key, "/models")
        items = []
        for entry in raw.get("data", []):
            architecture = entry.get("architecture", {}) or {}
            if "text" not in architecture.get("output_modalities", ["text"]):
                continue
            reasoning = entry.get('reasoning') or {}
            items.append({"id": entry["id"], "name": entry.get("name", entry["id"]), "imageInput": "image" in architecture.get("input_modalities", ["text"]),
                          "contextLength": entry.get('context_length'), "reasoningEfforts": reasoning.get('supported_efforts') if isinstance(reasoning, dict) and 'supported_efforts' in reasoning else None})
        items.sort(key=lambda item: item["id"].lower())
        if not temporary_key:
            with self.lock:
                self.catalog = items
                self.catalog_time = time.monotonic()
        return items

    def model_accepts_images(self, model: str) -> bool:
        with self.lock:
            cached = self.catalog if self.catalog and time.monotonic() - self.catalog_time < 600 else None
        if cached is None:
            cached = self.models()
        item = next((entry for entry in cached if entry["id"] == model), None)
        if item is None:
            raise ValueError("Selected model is not available on OpenRouter")
        return bool(item["imageInput"])

    def context_length(self, model: str) -> int | None:
        with self.lock:
            entry = next((item for item in (self.catalog or []) if item["id"] == model), None)
        return entry["contextLength"] if entry and isinstance(entry.get("contextLength"), int) else None

    def completion(self, payload: dict[str, Any], cancelled: Event) -> dict[str, Any]:
        with self.lock:
            key = self.key
        if not key:
            raise ValueError("Configure an OpenRouter API key")
        model = str(payload.get("model", "unknown"))
        user_content = payload.get("messages", [{}, {}])[-1].get("content", "")
        if isinstance(user_content, list):
            image_count = sum(part.get("type") == "image_url" for part in user_content if isinstance(part, dict))
            text_size = sum(len(part.get("text", "")) for part in user_content if isinstance(part, dict))
        else:
            image_count = 0
            text_size = len(user_content)
        LOGGER.info("OpenRouter streaming request: model=%s, text=%d chars, images=%d", model, text_size, image_count)
        start = time.monotonic()
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(duplex=False)
        worker = context.Process(target=request_stream_worker, args=(sender, key, payload), daemon=True)
        worker.start()
        sender.close()
        next_progress = start + 30
        generated_chars = 0
        reasoning_chars = 0
        reasoning_open = False
        first_chunk = True
        usage: dict[str, Any] | None = None
        try:
            while True:
                if cancelled.is_set():
                    raise Cancelled("Request cancelled")
                if receiver.poll(0.12):
                    try:
                        event, message = receiver.recv()
                    except EOFError as exc:
                        raise ValueError("OpenRouter stream ended unexpectedly") from exc
                    if first_chunk:
                        LOGGER.info("First OpenRouter stream event after %.1fs", time.monotonic() - start)
                        first_chunk = False
                    if event == "reasoning":
                        if not reasoning_open:
                            print("\n[OpenRouter reasoning]", flush=True)
                            reasoning_open = True
                        print(message, end="", flush=True)
                        reasoning_chars += len(message)
                    elif event == "content":
                        generated_chars += message
                        if reasoning_open:
                            print("\n[End of OpenRouter reasoning]", flush=True)
                            reasoning_open = False
                    elif event == "usage":
                        usage = clean_usage(message) or usage
                        if usage:
                            LOGGER.info("OpenRouter usage: input=%s, cached=%s, output=%s", usage['prompt_tokens'], usage.get('cached_tokens', '?'), usage['completion_tokens'])
                    elif event == "error":
                        raise ValueError(f"OpenRouter request failed: {message}")
                    elif event == "complete":
                        if cancelled.is_set():
                            raise Cancelled("Request cancelled")
                        if reasoning_open:
                            print("\n[End of OpenRouter reasoning]", flush=True)
                        LOGGER.info("OpenRouter completed: model=%s, elapsed=%.1fs, content=%d chars, reasoning=%d chars", model, time.monotonic() - start, generated_chars, reasoning_chars)
                        if usage:
                            message['usage'] = usage
                        return message
                if not worker.is_alive() and not receiver.poll():
                    raise ValueError(f"OpenRouter streaming worker exited unexpectedly (exit={worker.exitcode})")
                now = time.monotonic()
                if now >= next_progress:
                    LOGGER.info("OpenRouter streaming: model=%s, elapsed=%.0fs, response=%d chars, visible reasoning=%d chars", model, now - start, generated_chars, reasoning_chars)
                    next_progress = now + 60
        except Cancelled:
            LOGGER.info("OpenRouter request cancelled after %.1fs", time.monotonic() - start)
            raise
        finally:
            if worker.is_alive():
                worker.terminate()
            worker.join(timeout=3)
            if worker.is_alive():
                worker.kill()
                worker.join(timeout=3)
            receiver.close()

