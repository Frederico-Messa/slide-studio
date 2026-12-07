from __future__ import annotations

import os
import shutil
from pathlib import Path

SYSTEM_PATHS = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc")
SANDBOX_HOME = "/tmp/home"
FORWARDED_VARIABLES = ("PATH", "LANG", "LC_ALL", "TZ")


def missing_requirement() -> str | None:
    if shutil.which("quarto") is None:
        return "Quarto CLI not found. Install Quarto to render the slide preview"
    if shutil.which("bwrap") is None:
        return "Bubblewrap (bwrap) not found. Install Bubblewrap to render presentations in an isolated environment"
    return None


def system_mounts() -> list[str]:
    arguments = list[str]()
    for path in SYSTEM_PATHS:
        location = Path(path)
        if location.is_symlink():
            arguments += ["--symlink", os.readlink(location), path]
        elif location.is_dir():
            arguments += ["--ro-bind", path, path]
    return arguments


def quarto_command(arguments: list[str], writable: Path, working_directory: Path, read_only: tuple[Path, ...] = ()) -> list[str]:
    bubblewrap = shutil.which("bwrap")
    quarto = shutil.which("quarto")
    if bubblewrap is None or quarto is None:
        raise ValueError(missing_requirement() or "Rendering requirements are missing")
    executable = Path(quarto).resolve()
    installation = executable.parents[1]
    if not (installation / "bin" / "tools").is_dir() or not (installation / "share" / "version").is_file():
        raise ValueError(f"{installation} does not have the layout of a Quarto installation (bin/tools and share/version), so it is not mounted in the rendering sandbox")
    protected = list[str]()
    for folder in read_only:
        protected += ["--ro-bind", str(folder), str(folder)]
    environment = list[str]()
    for name in FORWARDED_VARIABLES:
        if name in os.environ:
            environment += ["--setenv", name, os.environ[name]]
    return [
        bubblewrap, "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", *environment,
        "--setenv", "HOME", SANDBOX_HOME, "--setenv", "TMPDIR", "/tmp",
        *system_mounts(), "--ro-bind", str(installation), str(installation),
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", SANDBOX_HOME,
        "--bind", str(writable), str(writable), *protected, "--chdir", str(working_directory), "--", str(executable), *arguments,
    ]
