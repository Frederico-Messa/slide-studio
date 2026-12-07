from __future__ import annotations

import json
import logging
import math
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path
from threading import BoundedSemaphore, Lock, RLock, Thread
from typing import Any, Callable
from uuid import uuid4

from .chrome import HeadlessChrome
from .images import image_dimensions

LOGGER = logging.getLogger("studio.scaling")
BROWSER_NAMES = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
SCALED_SUFFIXES = (".jpg", ".jpeg", ".png")
TARGET_WIDTH = 3840
TARGET_HEIGHT = 2160
MINIMUM_REDUCTION = 0.9
JPEG_QUALITY = "85"
INDEX_FILE = "index.json"
UNUSED_DAYS = 30
ASSET_REFERENCE = re.compile(r"\.\./\.\./assets/([A-Za-z0-9][A-Za-z0-9._-]*)")

MEASURE_IMAGES = """() => {
  const assetName = (url) => {
    const match = /\\/measure\\/([^?#"')]+)\\.svg/.exec(url || '');
    return match ? decodeURIComponent(match[1]) : null;
  };
  const section = document.querySelector('.reveal .slides .pdf-page section');
  const scale = section ? section.getBoundingClientRect().width / Reveal.getConfig().width : 1;
  const results = [];
  const add = (name, rect, mode) => {
    if (name && rect.width > 0 && rect.height > 0) results.push({name, w: rect.width / scale, h: rect.height / scale, mode});
  };
  for (const image of document.querySelectorAll('.reveal img')) {
    const fit = getComputedStyle(image).objectFit;
    add(assetName(image.currentSrc || image.src), image.getBoundingClientRect(), fit === 'cover' ? 'cover' : (fit === 'contain' || fit === 'scale-down') ? 'contain' : 'fill');
  }
  for (const image of document.querySelectorAll('.reveal svg image')) {
    const ratio = image.getAttribute('preserveAspectRatio') || '';
    add(assetName(image.href.baseVal), image.getBoundingClientRect(), ratio.includes('slice') ? 'cover' : ratio.startsWith('none') ? 'fill' : 'contain');
  }
  for (const element of document.querySelectorAll('.reveal *')) {
    const style = getComputedStyle(element);
    for (const match of style.backgroundImage.matchAll(/url[(]"?([^")]*)"?[)]/g)) {
      add(assetName(match[1]), element.getBoundingClientRect(), style.backgroundSize === 'contain' ? 'contain' : 'cover');
    }
  }
  return results;
}"""


def find_browser() -> str | None:
    return next((found for found in map(shutil.which, BROWSER_NAMES) if found), None)


def image_tool() -> list[str] | None:
    if shutil.which("magick"):
        return ["magick"]
    if shutil.which("convert"):
        return ["convert"]
    return None


def scalable_files(files: dict[str, Path]) -> dict[str, tuple[int, int]]:
    natural = dict[str, tuple[int, int]]()
    for name, path in files.items():
        if path.suffix.lower() in SCALED_SUFFIXES:
            width, height = image_dimensions(path)
            if width and height:
                natural[name] = (width, height)
    return natural


def target_sizes(measurements: list[dict[str, Any]], natural: dict[str, tuple[int, int]], canvas: tuple[int, int]) -> dict[str, tuple[int, int]]:
    factor = min(TARGET_WIDTH / canvas[0], TARGET_HEIGHT / canvas[1])
    needed = dict[str, float]()
    for item in measurements:
        name = item.get("name")
        if name not in natural or not isinstance(item.get("w"), (int, float)) or not isinstance(item.get("h"), (int, float)):
            continue
        width, height = natural[name]
        ratios = (item["w"] / width, item["h"] / height)
        shown = min(ratios) if item.get("mode") == "contain" else max(ratios)
        needed[name] = max(needed.get(name, 0.0), shown * factor)
    targets = dict[str, tuple[int, int]]()
    for name, scale in needed.items():
        if scale >= MINIMUM_REDUCTION:
            continue
        width, height = natural[name]
        target_width = min(width, max(16, math.ceil(width * scale / 16) * 16))
        targets[name] = (target_width, max(1, round(height * target_width / width)))
    return targets


def measure_images(page: Path, natural: dict[str, tuple[int, int]], canvas: tuple[int, int]) -> dict[str, tuple[int, int]]:
    browser = find_browser()
    if browser is None or image_tool() is None or not natural:
        return {}
    placeholders = page.parents[2] / "measure"
    placeholders.mkdir(exist_ok=True)
    for name, (width, height) in natural.items():
        (placeholders / f"{name}.svg").write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"></svg>', encoding="utf-8")
    source = ASSET_REFERENCE.sub(lambda match: f"../../measure/{match.group(1)}.svg" if match.group(1) in natural else match.group(0), page.read_text(encoding="utf-8"))
    measured = page.with_name(page.stem + "-measure.html")
    measured.write_text(source, encoding="utf-8")
    try:
        with HeadlessChrome(browser, timeout=120) as chrome:
            session = chrome.open(measured.as_uri() + "?print-pdf")
            chrome.wait_for_print_layout(session)
            measurements = chrome.evaluate(session, f"({MEASURE_IMAGES})()")
    except (OSError, ValueError) as exc:
        LOGGER.warning("Measuring the images of %s failed: %s", page.name, exc)
        return {}
    return target_sizes(measurements if isinstance(measurements, list) else [], natural, canvas)


class ImageCache:
    def __init__(self, folder: Path, source_exists: Callable[[str], bool] | None = None):
        self.folder = folder
        self.index = folder / INDEX_FILE
        self.lock = RLock()
        self.key_locks = dict[str, Lock]()
        self.slots = BoundedSemaphore(2)
        self.failed = set[str]()
        self.entries = dict[str, dict[str, Any]]()
        self._load(source_exists)

    @staticmethod
    def key(source: Path, size: tuple[int, int]) -> str:
        return f"{source.name}:{size[0]}x{size[1]}"

    def _load(self, source_exists: Callable[[str], bool] | None) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(self.index.read_text(encoding="utf-8"))
            entries = data.get("copies", {}) if isinstance(data, dict) else {}
        except (OSError, ValueError):
            entries = {}
        today = date.today()
        kept = dict[str, dict[str, Any]]()
        for key, entry in entries.items() if isinstance(entries, dict) else []:
            try:
                unused = (today - date.fromisoformat(entry["lastUsed"])).days > UNUSED_DAYS
                source, file = entry["source"], entry["file"]
            except (KeyError, TypeError, ValueError):
                continue
            if unused or (source_exists is not None and not source_exists(source)) or (file is not None and not (self.folder / file).is_file()):
                continue
            kept[key] = entry
        referenced = {entry["file"] for entry in kept.values() if entry["file"]}
        for path in self.folder.iterdir():
            if path.name != INDEX_FILE and path.name not in referenced:
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
        self.entries = kept
        self._write()

    def _write(self) -> None:
        temporary = self.index.with_name(f".{INDEX_FILE}.tmp")
        temporary.write_text(json.dumps({"copies": self.entries}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(self.index)

    def _lookup(self, key: str, source: Path) -> Path | None:
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            if entry["file"] is not None and not (self.folder / entry["file"]).is_file():
                del self.entries[key]
                self._write()
                return None
            today = date.today().isoformat()
            if entry["lastUsed"] != today:
                entry["lastUsed"] = today
                self._write()
            return self.folder / entry["file"] if entry["file"] else source

    def copy(self, source: Path, size: tuple[int, int]) -> Path:
        key = self.key(source, size)
        found = self._lookup(key, source)
        if found is not None:
            return found
        tool = image_tool()
        if tool is None or key in self.failed:
            return source
        with self.lock:
            key_lock = self.key_locks.setdefault(key, Lock())
        with key_lock:
            found = self._lookup(key, source)
            if found is not None:
                return found
            width, height = size
            suffix = source.suffix.lower()
            temporary = self.folder / f".{uuid4().hex}{suffix}"
            quality = ["-quality", JPEG_QUALITY] if suffix in (".jpg", ".jpeg") else []
            command = [*tool, "-define", f"jpeg:size={2 * width}x{2 * height}", str(source), "-auto-orient", "-resize", f"{width}x{height}>", *quality, str(temporary)]
            with self.slots:
                try:
                    result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
                except subprocess.TimeoutExpired:
                    result = None
            if result is None or result.returncode or not temporary.is_file():
                LOGGER.warning("Scaling %s failed: %s", source.name, result.stderr.strip()[-300:] if result else "timed out")
                temporary.unlink(missing_ok=True)
                with self.lock:
                    self.failed.add(key)
                return source
            file: str | None = None
            stored = source.stat().st_size
            if temporary.stat().st_size < stored:
                file = f"{uuid4().hex}{suffix}"
                stored = temporary.stat().st_size
                temporary.replace(self.folder / file)
            else:
                temporary.unlink()
            with self.lock:
                self.entries[key] = {"source": source.name, "width": width, "height": height, "file": file, "bytes": stored, "lastUsed": date.today().isoformat()}
                self._write()
            return self.folder / file if file else source

    def prepare(self, items: list[tuple[Path, tuple[int, int]]]) -> None:
        if items and image_tool() is not None:
            Thread(target=lambda: [self.copy(source, size) for source, size in items], daemon=True, name="studio-image-cache").start()
