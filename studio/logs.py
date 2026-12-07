from __future__ import annotations

import faulthandler
import logging
import os
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO

LOG_FILE = "studio.log"
FAULT_FILE = "faults.log"
MARKER_FILE = "running"
LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
TAIL_BYTES = 512 * 1024


class RunLog:
    def __init__(self, directory: Path):
        self.directory = directory
        self.faults: TextIO | None = None

    def start(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(LOG_FORMAT, "%H:%M:%S"))
        file = RotatingFileHandler(self.directory / LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=4, encoding="utf-8")
        file.setFormatter(logging.Formatter(LOG_FORMAT, "%Y-%m-%d %H:%M:%S"))
        root = logging.getLogger()
        root.handlers = [console, file]
        root.setLevel(logging.INFO)
        marker = self.directory / MARKER_FILE
        if marker.is_file():
            logging.getLogger("studio").warning("The previous run, started %s, ended without a clean stop", marker.read_text(encoding="utf-8").strip())
        marker.write_text(f"{datetime.now().isoformat(timespec='seconds')} as process {os.getpid()}\n", encoding="utf-8")
        self.faults = (self.directory / FAULT_FILE).open("a", encoding="utf-8")
        faulthandler.enable(self.faults)

    def stop(self) -> None:
        (self.directory / MARKER_FILE).unlink(missing_ok=True)
        if self.faults is not None:
            faulthandler.disable()
            self.faults.close()
            self.faults = None


def log_tail(directory: Path, lines: int) -> str:
    path = directory / LOG_FILE
    if not path.is_file():
        return ""
    with path.open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(max(0, size - TAIL_BYTES))
        text = stream.read().decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])
