from __future__ import annotations

import re
import html
import logging
import os
import signal
import time
from itertools import count
from threading import BoundedSemaphore, Event, RLock, Thread
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from . import sandbox
from .cancellation import Cancelled
from .chrome import HeadlessChrome
from .dates import format_date
from .languages import expand_language
from .project import Project, split_qmd
from .project_shared import LANGUAGES, SOURCE_FILE, fact_text
from .scaling import ImageCache, find_browser, measure_images, scalable_files
from .store import ASSET_FILE, ASSET_FOLDER, LINKED_SUFFIXES, AssetStore, asset_file_name
from .variants import displayed_slides

FACT_REF = re.compile(r"\{\{fact:([^}.]+)\.([a-z][a-z0-9_-]*)(:date)?\}\}")
ASSET_REF = re.compile(r"\{\{asset:([^{}\r\n]+)\}\}")
ASSET_TAG = "studio-asset"
FONT_FOLDER = "fonts"
FONT_STYLESHEET = "fonts.css"
LOGGER = logging.getLogger("studio.render")


def log_signal(program: str, returncode: int) -> None:
    if returncode < 0:
        try:
            name = signal.Signals(-returncode).name
        except ValueError:
            name = str(-returncode)
        LOGGER.warning("%s was killed by %s", program, name)


def number_asset_references(source: str) -> str:
    numbers = count()
    return ASSET_REF.sub(lambda match: "{{asset:" + match.group(1) + ":" + str(next(numbers)) + "}}", source)


def stage_file(origin: Path, destination: Path, link: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if link and origin.suffix.lower() in LINKED_SUFFIXES:
        try:
            os.link(origin, destination)
            return
        except OSError:
            pass
    shutil.copy2(origin, destination)


def stage_tree(origin: Path, destination: Path, link: bool) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for folder, _, files in os.walk(origin):
        for name in files:
            path = Path(folder) / name
            if path.is_file() and not path.is_symlink():
                stage_file(path, destination / path.relative_to(origin), link)
def uncounted_slide(source: str, slide_id: str) -> str:
    return source.replace("{#" + slide_id + "}", "{#" + slide_id + ' visibility="uncounted"}', 1)


BRIDGE = """<script>
(function () {
  let order = [];
  let skippedKey = '';
  function slideSections() {
    return [...document.querySelectorAll('.reveal .slides > section[id]')];
  }
  function updateMenu(kept) {
    for (const item of document.querySelectorAll('.slide-menu-items li.slide-menu-item')) {
      if (!item.hasAttribute('data-studio-original-h')) item.setAttribute('data-studio-original-h', item.getAttribute('data-slide-h'));
      const section = order[Number(item.getAttribute('data-studio-original-h'))];
      const index = kept.indexOf(section);
      item.hidden = index < 0;
      if (index >= 0) item.setAttribute('data-slide-h', String(index));
    }
  }
  function applySkipped(ids) {
    const key = JSON.stringify([...ids].sort());
    if (key === skippedKey) return;
    skippedKey = key;
    const skipped = new Set(ids);
    const container = document.querySelector('.reveal .slides');
    const current = Reveal.getCurrentSlide();
    const kept = order.filter((section) => !skipped.has(section.id));
    for (const section of order) {
      if (skipped.has(section.id)) section.remove();
    }
    for (const section of kept) container.appendChild(section);
    Reveal.sync();
    updateMenu(kept);
    const index = kept.indexOf(current);
    if (index >= 0) Reveal.slide(index);
  }
  function announce() {
    if (!window.Reveal || !Reveal.isReady()) return;
    const slide = Reveal.getCurrentSlide();
    const indices = Reveal.getIndices();
    window.parent.postMessage({type: 'studio-slide', id: slide?.id || '', index: indices.h, url:location.pathname}, '*');
  }
  async function printDeck() {
    const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
    const deadline = performance.now() + 5000;
    while (!document.querySelector('.pdf-page') && performance.now() < deadline) await frame();
    const sources = new Set(Array.from(document.querySelectorAll('.slide-art image'), image => image.getAttribute('href')).filter(source => source?.startsWith('../../assets/')));
    await Promise.all(Array.from(sources, source => {
      const image = new Image();
      image.src = source;
      return image.decode().catch(() => {});
    }));
    await document.fonts.ready;
    await frame();
    await frame();
    window.print();
  }
  function connect() {
    if (!window.Reveal || !Reveal.isReady()) { setTimeout(connect, 100); return; }
    order = slideSections();
    Reveal.on('slidechanged', announce);
    window.parent.postMessage({type: 'studio-ready', url:location.pathname}, '*');
    window.addEventListener('message', (event) => {
      if (event.source !== window.parent || event.origin !== new URL(document.baseURI).origin) return;
      if (event.data?.type === 'studio-layout') {
        requestAnimationFrame(() => { Reveal.sync(); Reveal.layout(); announce(); });
      } else if (event.data?.type === 'studio-skip' && Array.isArray(event.data.ids)) {
        applySkipped(event.data.ids.filter((id) => typeof id === 'string'));
      } else if (event.data?.type === 'studio-goto' && typeof event.data.id === 'string') {
        const slides = [...document.querySelectorAll('.reveal .slides > section[id]')];
        const index = slides.findIndex(section => section.id === event.data.id);
        if (index >= 0) Reveal.slide(index);
      }
    });
    announce();
    if (new URLSearchParams(location.search).has('autoprint')) {
      printDeck();
    }
  }
  function assetReferences(element) {
    const sources = [];
    if (element instanceof HTMLImageElement) sources.push(element.currentSrc || element.src || element.dataset.src || '');
    if (element instanceof SVGImageElement) sources.push(element.href.baseVal || '');
    for (const match of getComputedStyle(element).backgroundImage.matchAll(/url[(]"?([^")]*)"?[)]/g)) sources.push(match[1]);
    return sources.map((source) => /[?&]studio-asset=([0-9]+)/.exec(source)).filter(Boolean).map((match) => Number(match[1]));
  }
  if (window.parent !== window) {
    document.addEventListener('contextmenu', (event) => {
      const references = [];
      for (const element of document.elementsFromPoint(event.clientX, event.clientY)) {
        for (const reference of assetReferences(element)) if (!references.includes(reference)) references.push(reference);
      }
      if (!references.length) return;
      event.preventDefault();
      window.parent.postMessage({type: 'studio-asset-menu', references, x: event.clientX, y: event.clientY, url: location.pathname}, '*');
    });
  }
  connect();
})();
</script>
"""


class Renderer:
    def __init__(self, project: Project | None = None, images: ImageCache | None = None):
        self.project = project
        self.temp = tempfile.TemporaryDirectory(prefix="studio-preview-")
        self.root = Path(self.temp.name)
        self.cache: dict[tuple[str, str, str, str, bool], str] = {}
        self.locations: dict[str, Path] = {}
        self.served: dict[str, tuple[AssetStore, frozenset[str]]] = {}
        self.cache_lock = RLock()
        self.pdf_cache: dict[str, str] = {}
        self.precompute_version = 0
        self.precompute_thread: Thread | None = None
        self.precompute_project: Project | None = project
        self.targets = dict[str, dict[str, tuple[int, int]]]()
        self.images = images or ImageCache(self.root / "images")
        self.browser_slot = BoundedSemaphore(1)

    def render(self, pid: str, language: str, variant_id: str, include_hidden: bool = False, cancelled: Event | None = None, source_project: Project | None = None) -> str:
        if language not in LANGUAGES:
            raise ValueError("Invalid language")
        requirement = sandbox.missing_requirement()
        if requirement is not None:
            raise ValueError(requirement)
        current_project = source_project or self.project
        if current_project is None:
            raise ValueError("No project to render")
        started = time.monotonic()
        with current_project.lock:
            version = current_project.digest
            cache_key = (version, pid, language, variant_id, include_hidden)
            with self.cache_lock:
                if cache_key in self.cache:
                    token = self.cache[cache_key]
                    return f"/preview/{token}/presentations/{pid}/{language}.html"
            token = uuid4().hex
            directory = self.root / token
            directory.mkdir()
            workspace = current_project.current.resolve()
            folder = directory / "presentations" / pid
            stage_tree(current_project.presentation_path(pid), folder, link=False)
            if (workspace / FONT_FOLDER / FONT_STYLESHEET).is_file():
                stage_tree(workspace / FONT_FOLDER, directory / FONT_FOLDER, link=True)
            (directory / ASSET_FOLDER).mkdir()
            served = set[str]()
            entry = folder / (language + ".qmd")
            original = expand_language(number_asset_references((folder / SOURCE_FILE).read_text(encoding="utf-8")), language)
            configurations = current_project.variants(pid)
            if variant_id not in configurations["variants"]:
                raise ValueError("Variant not found")
            variant = configurations["variants"][variant_id]
            frontmatter, slides = split_qmd(original)
            hidden = set(variant["hidden_slides"])
            visible = set([slide["id"] for slide in slides] if include_hidden else displayed_slides([slide["id"] for slide in slides], configurations, variant_id))
            original = frontmatter + "\n\n".join(uncounted_slide(slide["source"], slide["id"]) if slide["id"] in hidden else slide["source"] for slide in slides if slide["id"] in visible) + "\n"
            original = re.sub(r"(?m)^    (?:width|height|slide-number|controls):[^\n]*\n", "", original)
            slide_number = "c" if variant["slide_numbers"] else "false"
            original = original.replace("  revealjs:\n", f'  revealjs:\n    width: {variant["width"]}\n    height: {variant["height"]}\n    slide-number: {slide_number}\n    controls: true\n', 1)
            facts = current_project.facts().get("categories", {})
            assets = current_project.assets().get("assets", {})

            def fact_replace(match: re.Match[str]) -> str:
                category, key = match.group(1), match.group(2)
                value = facts.get(category, {}).get(key)
                if value is None:
                    return f"[Missing fact: {category}.{key}]"
                if match.group(3):
                    return format_date(value["updated"], language) if value.get("updated") else f"[Missing date: {category}.{key}]"
                return fact_text(value, language)

            def asset_replace(match: re.Match[str]) -> str:
                alias, _, number = match.group(1).rpartition(":")
                tag = f"?{ASSET_TAG}={number}"
                asset = assets.get(alias)
                reference = str(asset.get("file", "")) if asset else ""
                origin = current_project.asset_path(reference) if ASSET_FILE.fullmatch(reference) else None
                if origin is not None:
                    served.add(asset_file_name(reference))
                    return "../../" + reference + tag
                placeholder = directory / ASSET_FOLDER / f"_missing_{uuid4().hex[:12]}.svg"
                placeholder.write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540" viewBox="0 0 960 540">'
                    '<rect width="960" height="540" fill="#f4f5f6" stroke="#6b7280" stroke-width="8"/>'
                    '<text x="480" y="270" fill="#374151" text-anchor="middle" font-family="sans-serif" font-size="27">'
                    + html.escape(f"Missing asset: {alias}") + '</text></svg>', encoding="utf-8")
                return "../../assets/" + placeholder.name + tag

            compiled = ASSET_REF.sub(asset_replace, FACT_REF.sub(fact_replace, original))
            entry.write_text(compiled, encoding="utf-8")
        protected = tuple(path for path in (directory / FONT_FOLDER,) if path.is_dir())
        command = sandbox.quarto_command(["render", entry.name, "--to", "revealjs"], directory, entry.parent, protected)
        if cancelled is not None:
            self.run_cancellable(command, entry.parent, cancelled, 90)
        else:
            try:
                result = subprocess.run(command, cwd=entry.parent, capture_output=True, text=True, timeout=90, check=False, env=None)
            except subprocess.TimeoutExpired as exc:
                LOGGER.warning("Quarto timed out rendering %s (%s, %s)", pid, variant_id, language)
                raise ValueError("Quarto rendering timed out") from exc
            log_signal("Quarto", result.returncode)
            if result.returncode:
                LOGGER.warning("Quarto failed rendering %s (%s, %s) with status %s", pid, variant_id, language, result.returncode)
                explanation = (result.stderr or result.stdout or "Unknown error").strip()
                raise ValueError("Quarto failed:\n" + explanation[-5000:])
        output = entry.with_suffix(".html")
        if not output.is_file():
            raise ValueError("Quarto did not produce the expected HTML output")
        html_source = output.read_text(encoding="utf-8")
        fonts = f'<link rel="stylesheet" href="../../{FONT_FOLDER}/{FONT_STYLESHEET}">' if (directory / FONT_FOLDER / FONT_STYLESHEET).is_file() else ""
        html_source = html_source.replace("</head>", fonts + "</head>")
        html_source = html_source.replace("</body>", BRIDGE + "\n</body>")
        output.write_text(html_source, encoding="utf-8")
        stored = {name: path for name in served if (path := current_project.asset_path(f"{ASSET_FOLDER}/{name}")) is not None}
        natural = scalable_files(stored)
        with self.browser_slot:
            targets = measure_images(output, natural, (variant["width"], variant["height"]))
        self.images.prepare([(stored[name], size) for name, size in targets.items()])
        LOGGER.info("Rendered %s (%s, %s) in %.1fs; %d of %d raster images scaled down", pid, variant_id, language, time.monotonic() - started, len(targets), len(natural))
        with self.cache_lock:
            self.cache[cache_key] = token
            self.locations[token] = directory
            self.served[token] = (current_project.store, frozenset(served))
            self.targets[token] = targets
            if len(self.locations) > 160:
                stale = next(iter(self.locations))
                self.served.pop(stale, None)
                self.targets.pop(stale, None)
                shutil.rmtree(self.locations.pop(stale), ignore_errors=True)
                self.cache = {key: value for key, value in self.cache.items() if value != stale}
        return f"/preview/{token}/presentations/{pid}/{language}.html"

    def pdf(self, pid: str, language: str, variant_id: str, base_url: str, source_project: Project | None = None) -> str:
        preview = self.render(pid, language, variant_id, include_hidden=False, source_project=source_project)
        with self.cache_lock:
            known = self.pdf_cache.get(preview)
            if known:
                return known
        browser = find_browser()
        if not browser:
            raise ValueError("Chromium or Chrome is required for PDF generation")
        token = preview.split("/")[2]
        with self.cache_lock:
            directory = self.locations[token]
        output_pdf = directory / "presentations" / pid / (language + "-export.pdf")
        self.print_preview(browser, base_url + preview + "?print-pdf", output_pdf, Event())
        if not output_pdf.is_file() or output_pdf.stat().st_size < 100:
            raise ValueError("Chromium did not generate the expected PDF")
        LOGGER.info("Exported the PDF of %s (%s, %s)", pid, variant_id, language)
        url = f"/preview/{token}/presentations/{pid}/{output_pdf.name}"
        with self.cache_lock:
            self.pdf_cache[preview] = url
        return url

    def print_preview(self, browser: str, url: str, output: Path, cancelled: Event) -> None:
        with self.browser_slot, HeadlessChrome(browser, cancelled) as chrome:
            session = chrome.open(url)
            pages = chrome.wait_for_print_layout(session)
            chrome.print_pdf(session, output)
        LOGGER.info("Printed %d pages with %s", pages, Path(browser).name)

    def schedule_precompute(self, project: Project | None = None) -> None:
        if sandbox.missing_requirement() is not None:
            return
        with self.cache_lock:
            self.precompute_project = project or self.project
            self.precompute_version += 1
            if self.precompute_thread is not None and self.precompute_thread.is_alive():
                return
            self.precompute_thread = Thread(target=self._precompute, daemon=True, name="studio-render-cache")
            self.precompute_thread.start()

    def _precompute(self) -> None:
        while True:
            with self.cache_lock:
                version = self.precompute_version
            time.sleep(0.7)
            with self.cache_lock:
                if version != self.precompute_version:
                    continue
                project = self.precompute_project
            if project is None:
                return
            with project.lock:
                presentations = [(item["id"], list(project.variants(item["id"])["variants"])) for item in project.presentations()]
            for pid, variants in presentations:
                for variant in variants:
                    for language in LANGUAGES:
                        with self.cache_lock:
                            if version != self.precompute_version:
                                break
                        try:
                            self.render(pid, language, variant, include_hidden=True, source_project=project)
                        except Exception as exc:
                            LOGGER.warning("Presentation rendering: %s (%s, %s): %s", pid, variant, language, exc)
                    else:
                        continue
                    break
                else:
                    continue
                break
            with self.cache_lock:
                if version == self.precompute_version:
                    self.precompute_thread = None
                    return

    def resolve(self, token: str, relative: str) -> Path:
        if token not in self.locations:
            raise ValueError("Preview expired")
        store, served = self.served[token]
        match = ASSET_FILE.fullmatch(relative)
        if match is not None and match.group(1) in served:
            stored = store.path(relative)
            if stored is None:
                raise ValueError("File not found")
            target = self.targets.get(token, {}).get(match.group(1))
            return self.images.copy(stored, target) if target else stored
        root = self.locations[token].resolve()
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("File not found")
        return path

    @staticmethod
    def run_cancellable(command: list[str], cwd: Path, cancelled: Event, timeout: float) -> None:
        if cancelled.is_set():
            raise Cancelled("Rendering cancelled")
        with tempfile.TemporaryFile() as error_log:
            process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.DEVNULL, stderr=error_log, start_new_session=(os.name == "posix"))
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    if cancelled.is_set():
                        raise Cancelled("Rendering cancelled")
                    if time.monotonic() > deadline:
                        raise ValueError("Slide image generation timed out")
                    time.sleep(0.12)
                log_signal(Path(command[0]).name, process.returncode)
                if process.returncode:
                    error_log.seek(0)
                    stderr = error_log.read().decode("utf-8", errors="replace")
                    raise ValueError("Slide image generation failed: " + stderr[-1500:])
            finally:
                if process.poll() is None:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGTERM)
                    else:
                        process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        if os.name == "posix":
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                        process.wait()

    def slide_images(self, pid: str, variant_id: str, scope: str, slide_id: str, base_url: str, cancelled: Event, source_project: Project | None = None) -> list[tuple[str, str, bytes]]:
        browser = find_browser()
        if not browser:
            raise ValueError("Visual context requires Chromium or Google Chrome installed locally")
        pdftoppm = shutil.which("pdftoppm")
        if not pdftoppm:
            raise ValueError("Visual context requires pdftoppm (Poppler utilities)")
        current_project = source_project or self.project
        if current_project is None:
            raise ValueError("No project to render")
        slides = current_project.state(pid)["allSlides"]
        visible = slides
        selected = visible if scope == "presentation" else [slide_id]
        collection: list[tuple[str, str, bytes]] = []
        for language in LANGUAGES:
            if cancelled.is_set():
                raise Cancelled("Rendering cancelled")
            preview_url = self.render(pid, language, variant_id, include_hidden=True, cancelled=cancelled, source_project=current_project)
            with tempfile.TemporaryDirectory(prefix="studio-images-") as temp:
                root = Path(temp)
                output_pdf = root / "slides.pdf"
                self.print_preview(browser, base_url + preview_url + "?print-pdf", output_pdf, cancelled)
                if not output_pdf.is_file() or output_pdf.stat().st_size < 100:
                    raise ValueError("Chromium did not generate a slide PDF")
                for index, current_slide in enumerate(visible, start=1):
                    if current_slide not in selected:
                        continue
                    if cancelled.is_set():
                        raise Cancelled("Rendering cancelled")
                    prefix = root / f"slide-{index}"
                    self.run_cancellable([
                        pdftoppm, "-f", str(index), "-l", str(index), "-singlefile", "-jpeg",
                        "-jpegopt", "quality=80", "-scale-to", "1280", str(output_pdf), str(prefix),
                    ], root, cancelled, 30)
                    jpg = prefix.with_suffix(".jpg")
                    if not jpg.is_file():
                        raise ValueError(f"PDF doesn't contain the expected page {index} ({language})")
                    collection.append((language, current_slide, jpg.read_bytes()))
        return collection
