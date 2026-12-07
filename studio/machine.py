from __future__ import annotations

import os
import shutil
from pathlib import Path
from threading import RLock
from typing import Any

PROC = Path("/proc")


def memory() -> dict[str, int] | None:
    try:
        lines = (PROC / "meminfo").read_text(encoding="ascii").splitlines()
    except OSError:
        return None
    values = dict[str, int]()
    for line in lines:
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name] = int(parts[0]) * 1024
    return {"total": values.get("MemTotal", 0), "available": values.get("MemAvailable", 0), "swapTotal": values.get("SwapTotal", 0), "swapFree": values.get("SwapFree", 0)}


def disk(path: Path) -> dict[str, int | str]:
    usage = shutil.disk_usage(path)
    return {"path": str(path), "total": usage.total, "free": usage.free}


def process_table() -> dict[int, tuple[int, str, int]]:
    page = os.sysconf("SC_PAGE_SIZE")
    table = dict[int, tuple[int, str, int]]()
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        name = text[text.find("(") + 1:text.rfind(")")]
        fields = text[text.rfind(")") + 2:].split()
        table[int(entry.name)] = (int(fields[1]), name, int(fields[21]) * page)
    return table


def application_processes() -> list[dict[str, Any]]:
    try:
        table = process_table()
    except (OSError, ValueError, IndexError):
        return []
    children = dict[int, list[int]]()
    for pid, (parent, _, _) in table.items():
        children.setdefault(parent, []).append(pid)
    groups = dict[str, dict[str, Any]]()
    pending = [os.getpid()]
    while pending:
        pid = pending.pop()
        if pid in table:
            _, name, resident = table[pid]
            group = groups.setdefault(name, {"name": name, "count": 0, "memory": 0})
            group["count"] += 1
            group["memory"] += resident
        pending.extend(children.get(pid, []))
    return sorted(groups.values(), key=lambda group: group["memory"], reverse=True)


class CpuSampler:
    def __init__(self) -> None:
        self.lock = RLock()
        self.previous: tuple[int, int] | None = None

    @staticmethod
    def sample() -> tuple[int, int] | None:
        try:
            fields = [int(value) for value in (PROC / "stat").read_text(encoding="ascii").splitlines()[0].split()[1:]]
        except (OSError, ValueError, IndexError):
            return None
        idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
        return idle, sum(fields)

    def usage(self) -> float | None:
        current = self.sample()
        with self.lock:
            previous, self.previous = self.previous, current
        if current is None or previous is None or current[1] <= previous[1]:
            return None
        return round(100 * (1 - (current[0] - previous[0]) / (current[1] - previous[1])), 1)


def machine_status(sampler: CpuSampler, workspace: Path, temporary: Path) -> dict[str, Any]:
    try:
        load = list(os.getloadavg())
    except OSError:
        load = None
    return {
        "cpu": {"usage": sampler.usage(), "load": load, "count": os.cpu_count()},
        "memory": memory(),
        "disks": [{"name": "Workspace", **disk(workspace)}, {"name": "Temporary files", **disk(temporary)}],
        "processes": application_processes(),
    }
