from __future__ import annotations

import argparse
import base64
import html
import http.cookies
import json
import logging
import mimetypes
import secrets
import signal
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from studio.accounts import LOCAL_USER, SESSION_SECONDS, Account, Accounts, Session, Sessions
from studio.ai import routes as ai_routes
from studio.branding import Branding
from studio.contexts import Contexts, SaveConflict, SharedWorkspace, UserContext
from studio.logs import RunLog, log_tail
from studio.machine import CpuSampler, machine_status
from studio.notes import MissingElement
from studio.project import Project
from studio.project_shared import SOURCE_FILE
from studio.recipes import get_recipe, update_recipe, remove_recipe
from studio.render import Renderer
from studio.scaling import ImageCache
from studio.scripts import get_script, update_script, remove_script
from studio.store import ASSET_FOLDER, LINKED_SUFFIXES, content_files, copy_contents
from studio.update import Updates

ROOT = Path(__file__).resolve().parent
MAX_REQUEST_SIZE = 19 * 1024 * 1024
SESSION_COOKIE = "studio_session"
RESTART_EXIT_STATUS = 75
UNLOGGED_REQUESTS = ("/api/session", "/api/precompute", "/api/sign-in")
SCRIPTS_DISABLED = "Running scripts is disabled until scripts run in a sandbox"
STATIC_FILES = ("/static/app.js", "/static/chat.js", "/static/scripts.js", "/static/recipes.js", "/static/notes.js", "/static/explorer.js", "/static/models.js", "/static/navigation.js", "/static/source-diff.js", "/static/server.js", "/static/style.css", "/static/theme.css")
LOGGER = logging.getLogger("studio")


class SignInRequired(Exception):
    pass


def application_version(root: Path) -> str:
    try:
        for line in (root / "CHANGELOG.md").read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                return line[3:].split(" ")[0]
    except OSError:
        pass
    return ""


def top_level_name(path: Path) -> str | None:
    try:
        return path.resolve().relative_to(ROOT).parts[0]
    except (ValueError, IndexError):
        return None


class StudioServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], workspace: Path, user_data: Path = ROOT / "user-data", logs: Path = ROOT / "logs", server_mode: bool = False, cache: Path = ROOT / ".cache"):
        super().__init__(address, StudioHandler)
        self.branding = Branding.load(ROOT)
        self.instance = secrets.token_urlsafe(24)
        self.csrf = secrets.token_urlsafe(32)
        self.server_mode = server_mode
        self.user_data = user_data
        self.logs = logs
        self.version = application_version(ROOT)
        self.started = time.time()
        self.temporary = tempfile.TemporaryDirectory(prefix="slide-studio-shared-")
        self.shared = SharedWorkspace(workspace, Path(self.temporary.name) / "pending-assets", self.branding)
        self.renderer = Renderer(images=ImageCache(cache / "images", lambda name: (self.shared.workspace / ASSET_FOLDER / name).is_file()))
        self.contexts = Contexts(self.shared, self.renderer, user_data, self.server_port)
        self.accounts = Accounts(user_data / "users.json")
        self.sessions = Sessions(user_data / "sessions.json") if server_mode else None
        self.cpu = CpuSampler()
        self.updates = Updates(ROOT, frozenset(name for name in (top_level_name(workspace), top_level_name(user_data), top_level_name(logs), top_level_name(cache)) if name))
        self.pending_update = ""
        self.local: UserContext | None = None
        if server_mode:
            self.accounts.check()
            Project(self.shared.workspace, self.branding, self.shared.store).close()
        else:
            self.local = self.contexts.get(Account(LOCAL_USER, False))

    def close(self) -> None:
        self.server_close()
        self.contexts.close()
        self.updates.discard()
        self.renderer.temp.cleanup()
        self.temporary.cleanup()


class StudioHandler(BaseHTTPRequestHandler):
    server: StudioServer

    def begin(self) -> None:
        self.context: UserContext | None = None
        self.session: Session | None = None
        self.cookie_header = ""
        self.resolved = False

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def log_error(self, format: str, *args: Any) -> None:
        super().log_message(format, *args)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        status = int(code) if str(code).isdigit() else 0
        path = urllib.parse.urlsplit(self.path).path
        if (self.command != "GET" and path not in UNLOGGED_REQUESTS) or status >= 500:
            context = getattr(self, "context", None)
            LOGGER.info("%s %s %s %s", context.name if context else "-", self.command, path, code)

    def forwarded_https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https"

    def public_origin(self) -> str:
        host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_port}"
        return f"{'https' if self.forwarded_https() else 'http'}://{host}"

    def client_text(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        return forwarded or self.client_address[0]

    def cookie_token(self) -> str:
        cookie = http.cookies.SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return ""
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel else ""

    def session_cookie(self, token: str, max_age: int) -> str:
        parts = [f"{SESSION_COOKIE}={token}", f"Max-Age={max_age}", "Path=/", "HttpOnly", "SameSite=Lax"]
        if self.forwarded_https():
            parts.append("Secure")
        return "; ".join(parts)

    def resolve_context(self) -> UserContext | None:
        if self.resolved:
            return self.context
        self.resolved = True
        if self.server.local is not None:
            self.context = self.server.local
        elif self.server.sessions is not None:
            token = self.cookie_token()
            found = self.server.sessions.find(token)
            if found is not None:
                session, renewed = found
                account = self.server.accounts.account(session.user)
                if account is not None:
                    self.session = session
                    self.context = self.server.contexts.get(account)
                    if renewed:
                        self.cookie_header = self.session_cookie(token, SESSION_SECONDS)
        if self.context is not None:
            self.context.touch()
        return self.context

    def require_context(self) -> UserContext:
        context = self.resolve_context()
        if context is None:
            raise SignInRequired()
        return context

    def require_admin(self) -> UserContext:
        context = self.require_context()
        if not self.server.server_mode or not context.admin:
            raise PermissionError("The Server panel is only for administrators")
        return context

    def send_data(self, data: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400" if status == 200 and self.path.startswith("/preview/") else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        if self.cookie_header:
            self.send_header("Set-Cookie", self.cookie_header)
        if content_type.startswith("text/html") and not self.path.startswith("/preview/"):
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; frame-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'")
        if content_type.startswith("image/svg+xml"):
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox")
        if self.path.startswith("/preview/"):
            origin = self.public_origin()
            self.send_header("Content-Security-Policy", f"default-src 'none'; script-src 'unsafe-inline' {origin}; style-src 'unsafe-inline' {origin}; img-src data: blob: {origin}; font-src data: {origin}; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'")
            if content_type.startswith("font/"):
                self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def json_response(self, data: Any, status: int = 200) -> None:
        self.send_data(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def send_file(self, path: Path) -> None:
        type_name = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if type_name.startswith("text/") or type_name in ("application/javascript", "application/json", "image/svg+xml"):
            type_name += "; charset=utf-8"
        self.send_data(path.read_bytes(), type_name)

    def read_json(self) -> dict:
        count = int(self.headers.get("Content-Length", 0))
        if count <= 0 or count > MAX_REQUEST_SIZE:
            raise ValueError("Invalid request size")
        data = json.loads(self.rfile.read(count))
        if not isinstance(data, dict):
            raise ValueError("JSON object expected")
        return data

    def check_write_permission(self, json_body: bool = True) -> None:
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and urllib.parse.urlparse(origin).netloc != host:
            raise PermissionError("Cross-origin request denied")
        self.resolve_context()
        expected = self.session.csrf if self.session is not None else self.server.csrf
        if not secrets.compare_digest(self.headers.get("X-Studio-Token", ""), expected):
            raise PermissionError("Missing session token")
        if json_body and self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            raise PermissionError("JSON request required")

    def respond_to_errors(self, handler: Any) -> None:
        self.begin()
        try:
            handler()
        except SignInRequired:
            self.json_response({"error": "Sign in to open the workspace", "signedOut": True}, 401)
        except SaveConflict as exc:
            self.json_response({"error": str(exc), "conflict": True, "savedBy": exc.saved_by, "savedAt": exc.saved_at}, 409)
        except (ValueError, PermissionError, KeyError, OSError, json.JSONDecodeError) as exc:
            self.json_response({"error": str(exc)}, 400)
        except Exception:
            LOGGER.exception("Request failed: %s %s", self.command, urllib.parse.urlsplit(self.path).path)
            self.json_response({"error": "Internal server error"}, 500)

    def do_GET(self) -> None:
        self.respond_to_errors(self.handle_get)

    def do_POST(self) -> None:
        self.respond_to_errors(self.handle_post)

    def do_DELETE(self) -> None:
        self.respond_to_errors(self.handle_delete)

    def page(self) -> None:
        self.resolve_context()
        page = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        branding = self.server.branding
        page = page.replace("__CSRF_TOKEN__", self.session.csrf if self.session is not None else self.server.csrf)
        page = page.replace("__STUDIO_INSTANCE__", self.server.instance)
        page = page.replace("__STUDIO_THEME__", self.context.preferences.read().get("theme", "") if self.context is not None else "")
        branded = bool(branding.logo or branding.mark)
        header = f'<div class="brand" aria-label="{html.escape(branding.name, quote=True)}"><div class="brand-mark">{branding.mark_html()}</div></div>' if branded else ''
        page = page.replace("__STUDIO_NAME__", html.escape(branding.name, quote=True))
        page = page.replace("__STUDIO_BRAND__", header)
        page = page.replace("__STUDIO_FAVICON__", '<link rel="icon" href="/branding/favicon">' if branded else '<link rel="icon" href="data:,">')
        self.send_data(page.encode("utf-8"), "text/html; charset=utf-8")

    def handle_get(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        def first(key: str, default: str = "") -> str:
            return query.get(key, [default])[0]

        if path == "/":
            self.page()
        elif path == "/static/branding.css":
            self.send_data(self.server.branding.stylesheet().encode("utf-8"), "text/css; charset=utf-8")
        elif path in STATIC_FILES:
            self.send_file(ROOT / path.lstrip("/"))
        elif path == "/branding/favicon":
            logo = self.server.branding.logo_path(ROOT)
            if logo is not None:
                self.send_file(logo)
            elif self.server.branding.mark:
                self.send_data(self.server.branding.favicon(), "image/svg+xml; charset=utf-8")
            else:
                self.send_data(b"", "image/svg+xml; charset=utf-8", 204)
        elif path == "/branding/logo":
            logo = self.server.branding.logo_path(ROOT)
            if logo is None:
                self.json_response({"error": "Not found"}, 404)
            else:
                self.send_file(logo)
        elif path == "/api/health":
            self.resolve_context()
            self.json_response({"instance": self.server.instance, "revision": self.server.shared.revision})
        elif path == "/api/account":
            context = self.resolve_context()
            self.json_response({"mode": "server" if self.server.server_mode else "local", "user": context.name if context else None, "admin": bool(context and context.admin and self.server.server_mode)})
        elif path.startswith("/preview/"):
            _, _, token, relative = path.split("/", 3)
            self.send_file(self.server.renderer.resolve(token, urllib.parse.unquote(relative)))
        else:
            self.handle_workspace_get(path, query, first)

    def handle_workspace_get(self, path: str, query: dict[str, list[str]], first: Callable[..., str]) -> None:
        context = self.require_context()
        project = context.project
        renderer = self.server.renderer
        local_url = f"http://127.0.0.1:{self.server.server_port}"
        handled = ai_routes.get(context, path, query)
        if handled is not ai_routes.UNHANDLED:
            self.json_response(handled)
        elif path == "/api/state":
            updated_by = context.follow_saved()
            state = project.state(first("presentation"))
            state["savedRevision"] = self.server.shared.revision
            state["newerSave"] = context.newer_save()
            state["updatedBy"] = updated_by
            self.json_response(state)
        elif path == "/api/session":
            self.json_response(context.preferences.read())
        elif path == "/api/note":
            self.json_response({"text": project.note(first("element"), first("id"), first("presentation"))})
        elif path == "/api/script":
            with project.lock:
                self.json_response(get_script(project, first("id")))
        elif path == "/api/recipe":
            with project.lock:
                self.json_response(get_recipe(project, first("id")))
        elif path == "/api/scripts/status":
            self.json_response(context.scripts.status(first("job")))
        elif path == "/api/source/saved":
            presentation = first("presentation")
            with project.lock:
                project.presentation_path(presentation)
                saved_path = project.workspace / "presentations" / presentation / SOURCE_FILE
                self.json_response({"source": saved_path.read_text(encoding="utf-8") if saved_path.is_file() else ""})
        elif path == "/api/diff":
            self.json_response(project.diffs())
        elif path == "/api/preview":
            url = renderer.render(first("presentation"), first("language"), first("variant", "standard"), include_hidden=first("includeHidden", "0") == "1", source_project=project)
            self.json_response({"url": url})
        elif path == "/api/pdf":
            try:
                url = renderer.pdf(first("presentation"), first("language"), first("variant", "standard"), local_url, source_project=project)
            except Exception as exc:
                LOGGER.warning("%s could not export the PDF of %s (%s, %s): %s", context.name, first("presentation"), first("variant", "standard"), first("language"), exc)
                raise
            self.json_response({"url": url})
        elif path == "/api/slides/resources":
            self.json_response(project.slide_resources(first("presentation"), first("slide")))
        elif path == "/api/usages":
            self.json_response(project.usages(first("kind"), first("id")))
        elif path == "/api/asset-image":
            with project.lock:
                entry = project.assets().get("assets", {}).get(first("alias"))
                if not entry:
                    raise ValueError("Asset not found")
                file = project.asset_path(entry["file"])
                if file is None:
                    raise ValueError("Asset file not found")
                self.send_file(file)
        elif path == "/api/admin/status":
            self.require_admin()
            self.json_response(self.admin_status())
        elif path == "/api/admin/logs":
            self.require_admin()
            lines = first("lines", "300")
            self.json_response({"text": log_tail(self.server.logs, min(5000, int(lines)) if lines.isdigit() else 300)})
        elif path == "/api/admin/download":
            context = self.require_admin()
            self.send_archive(first("item"), context)
        else:
            self.json_response({"error": "Not found"}, 404)

    def admin_status(self) -> dict[str, Any]:
        contexts = {context.name: context for context in self.server.contexts.all()}
        users = list[dict[str, Any]]()
        for name in sorted(set(self.server.accounts.names()) | set(contexts)):
            context = contexts.get(name)
            account = self.server.accounts.account(name)
            users.append({
                "name": name,
                "admin": bool(account and account.admin),
                "connected": bool(context and context.connected()),
                "lastSeen": context.last_seen if context else 0,
                "unsaved": bool(context and context.unsaved()),
                "aiRunning": bool(context and context.jobs.active is not None),
            })
        shared = self.server.shared
        return {
            "version": self.server.version,
            "started": self.server.started,
            "now": time.time(),
            "saved": {"revision": shared.revision, "by": shared.saved_by, "at": shared.saved_at},
            "machine": machine_status(self.server.cpu, shared.workspace, Path(tempfile.gettempdir())),
            "users": users,
        }

    def send_archive(self, item: str, context: UserContext) -> None:
        folders = {"workspace": self.server.shared.workspace, "user-data": self.server.user_data, "logs": self.server.logs}
        if item not in folders:
            raise ValueError("Unknown download")
        folder = folders[item]
        if not folder.is_dir():
            raise ValueError(f"There is no {item} folder")
        with tempfile.TemporaryDirectory(prefix="studio-download-") as temporary:
            snapshot = Path(temporary)
            stored = list[Path]()
            if item == "workspace":
                with self.server.shared.lock:
                    copy_contents(folder, snapshot)
                    assets = folder / ASSET_FOLDER
                    stored = sorted(path for path in assets.iterdir() if path.is_file()) if assets.is_dir() else []
                files = list(content_files(snapshot).items()) + [(f"{ASSET_FOLDER}/{path.name}", path) for path in stored]
            else:
                files = [(path.relative_to(folder).as_posix(), path) for path in sorted(folder.rglob("*")) if path.is_file() and not path.is_symlink()]
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{item}-{time.strftime("%Y%m%d-%H%M%S")}.zip"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.close_connection = True
            LOGGER.info("%s downloads %s", context.name, item)
            try:
                with zipfile.ZipFile(self.wfile, "w") as archive:
                    for relative, path in files:
                        if path.is_file():
                            compression = zipfile.ZIP_STORED if path.suffix.lower() in LINKED_SUFFIXES else zipfile.ZIP_DEFLATED
                            archive.write(path, f"{item}/{relative}", compress_type=compression)
            except (BrokenPipeError, ConnectionResetError):
                LOGGER.warning("The download of %s was interrupted", item)

    def sign_in(self, data: dict[str, Any]) -> None:
        if self.server.sessions is None:
            raise ValueError("Signing in is only needed in server mode")
        name = str(data.get("username", "")).strip().lower()
        account = self.server.accounts.verify(name, str(data.get("password", "")))
        if account is None:
            LOGGER.warning("Failed sign-in as %r from %s", name[:40], self.client_text())
            raise ValueError("Wrong user name or password")
        token = self.server.sessions.create(account.name)
        self.cookie_header = self.session_cookie(token, SESSION_SECONDS)
        LOGGER.info("%s signed in from %s", account.name, self.client_text())
        self.json_response({"ok": True})

    def sign_out(self) -> None:
        if self.server.sessions is None:
            raise ValueError("Signing out is only possible in server mode")
        token = self.cookie_token()
        if token:
            self.server.sessions.remove(token)
        self.cookie_header = self.session_cookie("", 0)
        if self.context is not None:
            LOGGER.info("%s signed out", self.context.name)
        self.json_response({"ok": True})

    def handle_post(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/admin/update":
            self.check_write_permission(json_body=False)
            context = self.require_admin()
            LOGGER.info("%s uploads an update", context.name)
            result = self.server.updates.receive(self.rfile, int(self.headers.get("Content-Length", 0)))
            result["unsaved"] = [other.name for other in self.server.contexts.all() if other.unsaved()]
            self.json_response(result)
            return
        self.check_write_permission()
        data = self.read_json()
        if path == "/api/sign-in":
            self.sign_in(data)
            return
        if path == "/api/sign-out":
            self.sign_out()
            return
        context = self.require_context()
        project = context.project
        handled = ai_routes.post(context, path, data)
        if handled is not ai_routes.UNHANDLED:
            self.json_response(handled)
        elif path == "/api/note":
            try:
                project.set_note(str(data.get("element", "")), str(data.get("id", "")), data.get("text"), str(data.get("presentation", "")))
                self.json_response({"ok": True})
            except MissingElement as exc:
                self.json_response({"error": str(exc)}, 404)
        elif path == "/api/presentations":
            self.json_response({"id": project.create_presentation(str(data.get("name", "")), data.get("width", 1280), data.get("height", 720))})
        elif path == "/api/presentations/duplicate":
            self.json_response({"id": project.duplicate_presentation(str(data.get("presentation", "")), str(data.get("name", "")))})
        elif path == "/api/presentations/settings":
            project.update_presentation(str(data.get("presentation", "")), str(data.get("name", "")), str(data.get("description", "")))
            self.json_response({"ok": True})
        elif path == "/api/slides/description":
            project.set_slide_description(str(data.get("presentation", "")), str(data.get("slide", "")), str(data.get("description", "")))
            self.json_response({"ok": True})
        elif path == "/api/source":
            project.update_source(str(data.get("presentation", "")), data.get("source", ""))
            self.json_response({"ok": True})
        elif path == "/api/scripts":
            update_script(project, str(data.get("id", "")), data.get("metadata", {}), data.get("source", ""), data.get("previous"))
            self.json_response({"ok": True})
        elif path == "/api/recipes":
            update_recipe(project, str(data.get("id", "")), data.get("metadata", {}), data.get("instructions", ""), data.get("previous"))
            self.json_response({"ok": True})
        elif path == "/api/scripts/run":
            raise PermissionError(SCRIPTS_DISABLED)
        elif path == "/api/scripts/stop":
            self.json_response(context.scripts.stop(str(data.get("job", ""))))
        elif path == "/api/variants":
            project.update_variant(str(data.get("presentation", "")), str(data.get("id", "")), data.get("variant", {}), data.get("duplicateFrom"))
            self.json_response({"ok": True})
        elif path == "/api/slides/visibility":
            project.set_slide_hidden(str(data.get("presentation", "")), str(data.get("variant", "")), str(data.get("slide", "")), data.get("hidden"))
            self.json_response({"ok": True})
        elif path == "/api/variants/default":
            project.make_default_variant(str(data.get("presentation", "")), str(data.get("id", "")))
            self.json_response({"ok": True})
        elif path == "/api/precompute":
            self.server.renderer.schedule_precompute(project)
            self.json_response({"ok": True})
        elif path == "/api/session":
            self.json_response(context.preferences.update(data))
        elif path == "/api/facts/batch":
            project.set_facts_batch(str(data.get("category", "")), data.get("changes", []))
            self.json_response({"ok": True})
        elif path == "/api/facts":
            values = data.get("values")
            project.set_fact(str(data.get("category", "")), str(data.get("key", "")), str(data.get("value", "")) if values is None else values, str(data.get("updated", "")), str(data.get("description", "")), data.get("permanent", False))
            self.json_response({"ok": True})
        elif path == "/api/assets":
            try:
                content = base64.b64decode(data.get("content", ""), validate=True)
            except (ValueError, TypeError) as exc:
                raise ValueError("Invalid image encoding") from exc
            project.set_asset(str(data.get("alias", "")), str(data.get("filename", "")), content, str(data.get("description", "")), str(data.get("category", "")), data.get("updated"))
            self.json_response({"ok": True})
        elif path == "/api/facts/move":
            project.move_facts(data.get("entries"), str(data.get("target", "")))
            self.json_response({"ok": True})
        elif path == "/api/facts/merge":
            project.merge_facts(data.get("entries"), data.get("survivor", {}))
            self.json_response({"ok": True})
        elif path == "/api/assets/merge":
            project.merge_assets(data.get("aliases"), str(data.get("survivor", "")))
            self.json_response({"ok": True})
        elif path == "/api/assets/edit":
            raw = data.get("content")
            try:
                content = base64.b64decode(raw, validate=True) if raw is not None else None
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid image encoding") from exc
            project.edit_asset(str(data.get("alias", "")), str(data.get("destination", "")), str(data.get("description", "")), data.get("updated"), str(data.get("filename", "")), content)
            self.json_response({"ok": True})
        elif path == "/api/assets/replace-reference":
            index = data.get("index")
            content = None
            if data.get("content") is not None:
                try:
                    content = base64.b64decode(data.get("content"), validate=True)
                except (TypeError, ValueError) as exc:
                    raise ValueError("Invalid image encoding") from exc
            alias = project.replace_asset_reference(str(data.get("presentation", "")), index if type(index) is int else -1, str(data.get("expected", "")), str(data["alias"]) if data.get("alias") is not None else None, str(data.get("filename", "")), content)
            self.json_response({"alias": alias})
        elif path == "/api/assets/duplicate":
            project.duplicate_asset(str(data.get("alias", "")), str(data.get("destination", "")))
            self.json_response({"ok": True})
        elif path == "/api/assets/move":
            project.move_assets(data.get("moves", {}))
            self.json_response({"ok": True})
        elif path == "/api/assets/folders":
            project.create_asset_folder(str(data.get("folder", "")))
            self.json_response({"ok": True})
        elif path == "/api/assets/folders/move":
            project.move_asset_folder(str(data.get("old", "")), str(data.get("new", "")))
            self.json_response({"ok": True})
        elif path == "/api/facts/categories":
            project.create_fact_category(str(data.get("category", "")))
            self.json_response({"ok": True})
        elif path == "/api/facts/categories/rename":
            project.rename_fact_category(str(data.get("old", "")), str(data.get("new", "")))
            self.json_response({"ok": True})
        elif path == "/api/facts/rename":
            project.rename_fact(str(data.get("category", "")), str(data.get("key", "")), str(data.get("newCategory", "")), str(data.get("newKey", "")))
            self.json_response({"ok": True})
        elif path == "/api/assets/description":
            project.set_asset_description(str(data.get("alias", "")), str(data.get("description", "")), data.get("category"), data.get("updated"))
            self.json_response({"ok": True})
        elif path == "/api/history":
            direction = data.get("direction")
            if direction not in (-1, 1):
                raise ValueError("Invalid undo/redo direction")
            self.json_response({"moved": project.history_move(direction)})
        elif path == "/api/save":
            overwrite = data.get("overwrite") is True
            previous = self.server.shared.saved_by
            context.save(overwrite)
            if overwrite:
                LOGGER.info("%s saved the workspace over the save by %s", context.name, previous or "another person")
            else:
                LOGGER.info("%s saved the workspace", context.name)
            self.json_response({"ok": True})
        elif path == "/api/save/discard":
            context.discard()
            LOGGER.info("%s discarded their unsaved changes", context.name)
            self.json_response({"ok": True})
        elif path == "/api/admin/update/apply":
            self.require_admin()
            identifier = str(data.get("id", ""))
            self.server.updates.check(identifier)
            self.server.pending_update = identifier
            LOGGER.info("%s applies the uploaded update and restarts the server", context.name)
            self.json_response({"ok": True})
            threading.Timer(0.5, self.server.shutdown).start()
        else:
            self.json_response({"error": "Not found"}, 404)

    def handle_delete(self) -> None:
        self.check_write_permission()
        data = self.read_json()
        path = urllib.parse.urlsplit(self.path).path
        context = self.require_context()
        project = context.project
        handled = ai_routes.delete(context, path, data)
        if handled is not ai_routes.UNHANDLED:
            self.json_response(handled)
            return
        if path == "/api/presentations":
            project.remove_presentation(str(data.get("id", "")))
        elif path == "/api/scripts":
            remove_script(project, str(data.get("id", "")))
        elif path == "/api/recipes":
            remove_recipe(project, str(data.get("id", "")))
        elif path == "/api/variants":
            project.remove_variant(str(data.get("presentation", "")), str(data.get("id", "")))
        elif path == "/api/assets/folders":
            project.remove_asset_folder(str(data.get("folder", "")))
        elif path == "/api/facts/categories":
            project.remove_fact_category(str(data.get("category", "")))
        elif path == "/api/facts/bulk":
            project.remove_facts(data.get("entries"))
        elif path == "/api/assets/bulk":
            project.remove_assets(data.get("aliases"))
        elif path == "/api/facts":
            project.remove_fact(str(data.get("category", "")), str(data.get("key", "")))
        elif path == "/api/assets":
            project.remove_asset(str(data.get("alias", "")))
        else:
            self.json_response({"error": "Not found"}, 404)
            return
        self.json_response({"ok": True})


def main() -> None:
    parser = argparse.ArgumentParser(description="Slide Studio")
    parser.add_argument("--workspace", type=Path, default=ROOT / "workspace")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--server", action="store_true", help="serve the users listed in user-data/users.json, who sign in from the browser")
    args = parser.parse_args()
    run_log = RunLog(ROOT / "logs")
    run_log.start()
    try:
        server = StudioServer(("127.0.0.1", args.port), args.workspace, server_mode=args.server)
    except (OSError, ValueError) as exc:
        LOGGER.error("Cannot start: %s", exc)
        run_log.stop()
        raise SystemExit(1) from exc
    address = f"http://127.0.0.1:{server.server_port}/"
    LOGGER.info("%s %s started in %s mode at %s", server.branding.name, server.version, "server" if args.server else "local", address)
    print(f"{server.branding.name}: {address}", flush=True)
    if not args.no_browser and not args.server:
        threading.Timer(0.4, webbrowser.open, args=(address,)).start()

    def stop(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, stop)
    status = 0
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if server.pending_update:
            status = RESTART_EXIT_STATUS
            try:
                server.updates.apply(server.pending_update)
            except Exception:
                LOGGER.exception("The update could not be applied")
        server.close()
        LOGGER.info("Stopped%s", "; exiting so that the service manager starts the new version" if status else "")
        run_log.stop()
    if status:
        sys.exit(status)


if __name__ == "__main__":
    main()
