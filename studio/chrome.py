from __future__ import annotations

import base64
import json
import os
import select
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Condition, Event, Thread
from typing import Any, Callable

from .cancellation import Cancelled

COMMAND_FD = 3
RESPONSE_FD = 4
READY_TIMEOUT_MS = 60000

PRINT_LAYOUT = """new Promise((resolve, reject) => {
  const started = Date.now();
  async function backgrounds() {
    const urls = new Set();
    for (const element of document.querySelectorAll('.reveal *')) {
      for (const match of getComputedStyle(element).backgroundImage.matchAll(/url[(]"?([^")]*)"?[)]/g)) urls.add(match[1]);
    }
    await Promise.all([...urls].map((url) => new Promise((done) => { const image = new Image(); image.onload = image.onerror = done; image.src = url; })));
  }
  async function finish(count) {
    await backgrounds();
    await document.fonts.ready;
    setTimeout(() => resolve(count), 300);
  }
  function check() {
    const pages = document.querySelectorAll('.reveal .slides .pdf-page');
    const images = [...document.images];
    if (window.Reveal && Reveal.isReady() && pages.length && images.every((image) => image.complete)) { finish(pages.length); return; }
    if (Date.now() - started > %d) { reject(new Error('The print layout did not appear')); return; }
    setTimeout(check, 100);
  }
  check();
})""" % READY_TIMEOUT_MS


def browser_arguments(browser: str, profile: str) -> list[str]:
    return [browser, "--headless=new", "--remote-debugging-pipe", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--disable-component-update", "--disable-domain-reliability", "--disable-extensions", "--disable-sync", "--disable-default-apps", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", f"--user-data-dir={profile}", "--window-size=1280,720", "about:blank"]


def attach_pipes(command_read: int, response_write: int) -> Callable[[], None]:
    def setup() -> None:
        os.dup2(command_read, 100)
        os.dup2(response_write, 101)
        os.dup2(100, COMMAND_FD)
        os.dup2(101, RESPONSE_FD)
    return setup


class HeadlessChrome:
    def __init__(self, browser: str, cancelled: Event | None = None, timeout: float = 180):
        self.browser = browser
        self.cancelled = cancelled or Event()
        self.deadline = time.monotonic() + timeout
        self.condition = Condition()
        self.results = dict[int, dict[str, Any]]()
        self.events = list[dict[str, Any]]()
        self.next_id = 0
        self.closed = False

    def __enter__(self) -> HeadlessChrome:
        self.profile = tempfile.TemporaryDirectory(prefix="studio-chrome-profile-", ignore_cleanup_errors=True)
        command_read, self.command_write = os.pipe()
        self.response_read, response_write = os.pipe()
        try:
            self.process = subprocess.Popen(browser_arguments(self.browser, self.profile.name), preexec_fn=attach_pipes(command_read, response_write), pass_fds=(COMMAND_FD, RESPONSE_FD), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            os.close(command_read)
            os.close(response_write)
        self.reader = Thread(target=self._read, daemon=True)
        self.reader.start()
        return self

    def __exit__(self, *exception: object) -> None:
        try:
            if self.process.poll() is None:
                self._send("Browser.close", {}, None)
                self.process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        os.close(self.command_write)
        self.reader.join(timeout=2)
        os.close(self.response_read)
        self.profile.cleanup()

    def _read(self) -> None:
        pending = b""
        while True:
            ready, _, _ = select.select([self.response_read], [], [], 0.5)
            if not ready:
                if self.process.poll() is not None:
                    break
                continue
            chunk = os.read(self.response_read, 1 << 20)
            if not chunk:
                break
            pending += chunk
            *messages, pending = pending.split(b"\0")
            with self.condition:
                for raw in messages:
                    message = json.loads(raw)
                    if "id" in message:
                        self.results[message["id"]] = message
                    else:
                        self.events.append(message)
                self.condition.notify_all()
        with self.condition:
            self.closed = True
            self.condition.notify_all()

    def _send(self, method: str, params: dict[str, Any], session: str | None) -> int:
        with self.condition:
            self.next_id += 1
            identifier = self.next_id
        message = {"id": identifier, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        data = json.dumps(message).encode("utf-8") + b"\0"
        while data:
            data = data[os.write(self.command_write, data):]
        return identifier

    def _wait(self, found: Callable[[], Any], what: str) -> Any:
        with self.condition:
            while True:
                value = found()
                if value is not None:
                    return value
                if self.cancelled.is_set():
                    raise Cancelled()
                if self.closed:
                    raise ValueError(f"The browser closed while {what}")
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError(f"The browser timed out while {what}")
                self.condition.wait(min(remaining, 0.5))

    def call(self, method: str, params: dict[str, Any] | None = None, session: str | None = None) -> dict[str, Any]:
        identifier = self._send(method, params or {}, session)
        message = self._wait(lambda: self.results.pop(identifier, None), f"running {method}")
        if "error" in message:
            raise ValueError(f"{method} failed: {message['error'].get('message', 'unknown error')}")
        return message.get("result", {})

    def open(self, url: str) -> str:
        target = self.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        self.call("Page.enable", session=session)
        with self.condition:
            self.events.clear()
        navigation = self.call("Page.navigate", {"url": url}, session)
        if navigation.get("errorText"):
            raise ValueError(f"The browser could not open the page: {navigation['errorText']}")

        def loaded() -> bool | None:
            return True if any(event.get("method") == "Page.loadEventFired" and event.get("sessionId") == session for event in self.events) else None

        self._wait(loaded, "loading the page")
        return session

    def evaluate(self, session: str, expression: str) -> Any:
        result = self.call("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True}, session)
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            raise ValueError(details.get("exception", {}).get("description") or details.get("text") or "The page script failed")
        return result.get("result", {}).get("value")

    def wait_for_print_layout(self, session: str) -> int:
        return int(self.evaluate(session, PRINT_LAYOUT))

    def print_pdf(self, session: str, output: Path) -> None:
        stream = self.call("Page.printToPDF", {"preferCSSPageSize": True, "printBackground": True, "displayHeaderFooter": False, "transferMode": "ReturnAsStream"}, session)["stream"]
        with output.open("wb") as file:
            while True:
                chunk = self.call("IO.read", {"handle": stream, "size": 1 << 20}, session)
                data = chunk.get("data", "")
                file.write(base64.b64decode(data) if chunk.get("base64Encoded") else data.encode("latin-1"))
                if chunk.get("eof"):
                    break
        self.call("IO.close", {"handle": stream}, session)
