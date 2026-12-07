from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any, BinaryIO
from uuid import uuid4

LOGGER = logging.getLogger("studio.update")
MAX_UPDATE_SIZE = 512 * 1024 * 1024
PREVIOUS_VERSION = "previous-version"
TEST_TIMEOUT_SECONDS = 900
OUTPUT_LIMIT = 20000


@dataclass
class PreparedUpdate:
    identifier: str
    release: Path
    temporary: tempfile.TemporaryDirectory[str]
    passed: bool


def archive_prefix(names: list[str]) -> str:
    if "app.py" in names:
        return ""
    candidates = [name[:-len("app.py")] for name in names if name.endswith("/app.py") and name.count("/") == 1]
    if len(candidates) != 1:
        raise ValueError("The .zip must contain app.py at its top level or inside a single folder")
    return candidates[0]


class Updates:
    def __init__(self, root: Path, preserved: frozenset[str]):
        self.root = root
        self.preserved = preserved | {PREVIOUS_VERSION, ".git"}
        self.lock = RLock()
        self.prepared: PreparedUpdate | None = None

    def discard(self) -> None:
        with self.lock:
            if self.prepared is not None:
                self.prepared.temporary.cleanup()
                self.prepared = None

    def _extract(self, archive: Path, release: Path) -> None:
        try:
            with zipfile.ZipFile(archive) as bundle:
                prefix = archive_prefix(bundle.namelist())
                for member in bundle.infolist():
                    if not member.filename.startswith(prefix):
                        continue
                    relative = member.filename[len(prefix):]
                    if not relative or relative.split("/")[0] in self.preserved:
                        continue
                    target = (release / relative).resolve()
                    if not target.is_relative_to(release):
                        raise ValueError(f"Unsafe path in the .zip: {member.filename}")
                    if member.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(member) as source, target.open("wb") as output:
                        shutil.copyfileobj(source, output)
        except zipfile.BadZipFile as exc:
            raise ValueError("The upload is not a valid .zip") from exc

    def receive(self, stream: BinaryIO, length: int) -> dict[str, Any]:
        if not 0 < length <= MAX_UPDATE_SIZE:
            raise ValueError("The update must be a .zip of at most 512 MB")
        with self.lock:
            self.discard()
            temporary = tempfile.TemporaryDirectory(prefix="studio-update-")
            try:
                folder = Path(temporary.name)
                archive = folder / "update.zip"
                remaining = length
                with archive.open("wb") as output:
                    while remaining:
                        chunk = stream.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise ValueError("The upload was interrupted")
                        output.write(chunk)
                        remaining -= len(chunk)
                release = (folder / "release").resolve()
                release.mkdir()
                self._extract(archive, release)
                archive.unlink()
                if not (release / "tests").is_dir():
                    passed, output = False, "The .zip has no tests folder."
                else:
                    LOGGER.info("Running the tests of an uploaded update")
                    try:
                        result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=release, capture_output=True, text=True, timeout=TEST_TIMEOUT_SECONDS, check=False)
                        passed, output = result.returncode == 0, (result.stdout + result.stderr)[-OUTPUT_LIMIT:]
                    except subprocess.TimeoutExpired:
                        passed, output = False, f"The tests did not finish within {TEST_TIMEOUT_SECONDS} seconds."
                LOGGER.info("Uploaded update tests %s", "passed" if passed else "failed")
            except Exception:
                temporary.cleanup()
                raise
            self.prepared = PreparedUpdate(uuid4().hex, release, temporary, passed)
            return {"id": self.prepared.identifier, "passed": passed, "output": output}

    def check(self, identifier: str) -> None:
        with self.lock:
            if self.prepared is None or self.prepared.identifier != identifier:
                raise ValueError("Upload the update again")
            if not self.prepared.passed:
                raise ValueError("The tests of this update failed")

    def kept_names(self) -> set[str]:
        kept = set(self.preserved)
        try:
            kept.add(Path(tempfile.gettempdir()).resolve().relative_to(self.root.resolve()).parts[0])
        except (ValueError, IndexError):
            pass
        return kept

    def apply(self, identifier: str) -> None:
        with self.lock:
            self.check(identifier)
            assert self.prepared is not None
            kept = self.kept_names()
            previous = self.root / PREVIOUS_VERSION
            if previous.exists():
                shutil.rmtree(previous)
            previous.mkdir()
            for entry in sorted(self.root.iterdir()):
                if entry.name not in kept:
                    shutil.move(str(entry), str(previous / entry.name))
            for entry in sorted(self.prepared.release.iterdir()):
                if entry.name not in kept:
                    shutil.move(str(entry), str(self.root / entry.name))
            self.discard()
            LOGGER.info("Update applied; the replaced files are in %s", previous)
