"""Shared by the tests: the add-on put together with an engine, in a folder of its own."""

from __future__ import annotations

import atexit
import os
import shutil
import signal
import sys
from typing import Callable

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(os.path.dirname(HERE), "rwkv_review")


def engines_dir() -> str:
    """Where the engines and the weights are: $RWKV_ENGINES, or ../engines."""
    path = os.environ.get("RWKV_ENGINES") or os.path.join(os.path.dirname(HERE), "engines")
    if not os.path.isdir(path):
        sys.exit(f"no engines in {path}: set RWKV_ENGINES to the folder with rwkv-sim-* and the weights (sm113.bin, sm130io.bin, sm99.bin, sm118.bin, sm130th.bin, legacy.bin, sm92.bin)")
    return path


def assemble(parent: str) -> str:
    """Copies the add-on into `parent`/rwkv_review with engines and weights,
    as the packaged add-on has them. Returns the add-on's folder."""
    target = os.path.join(parent, "rwkv_review")
    os.makedirs(os.path.join(target, "bin"))
    os.makedirs(os.path.join(target, "models"))
    for name in os.listdir(SOURCE):
        if name.endswith((".py", ".js", ".json", ".md")):
            shutil.copy(os.path.join(SOURCE, name), target)
    engines = engines_dir()
    for name in os.listdir(engines):
        if name.startswith("rwkv-sim-"):
            # copied without its permissions, as Anki unpacks an add-on
            shutil.copyfile(os.path.join(engines, name), os.path.join(target, "bin", name))
        elif name.endswith(".bin"):
            shutil.copyfile(os.path.join(engines, name), os.path.join(target, "models", name))
    return target


def keep_logs(folder: str, keep: tuple[str, ...] = ()) -> list[str]:
    """Removes everything in `folder` but logs (`*.log`) and the files named
    in `keep`: collections, media, model states, Anki's backups and the
    add-on put together with its engines are what fills the disk. The
    folder itself goes if nothing is left in it. Returns what was kept."""
    kept = []
    for root, dirs, files in os.walk(folder, topdown=False):
        for name in files:
            path = os.path.join(root, name)
            if name.endswith(".log") or name in keep:
                kept.append(path)
                continue
            try:
                os.remove(path)
            except OSError:
                pass  # (still open, on Windows)
        for name in dirs:
            path = os.path.join(root, name)
            try:
                if os.path.islink(path):
                    os.remove(path)
                else:
                    os.rmdir(path)  # emptied above, unless something was kept in it
            except OSError:
                pass
    if not kept:
        try:
            os.rmdir(folder)
        except OSError:
            pass
    return kept


def keep_logs_on_exit(folder: str, keep: tuple[str, ...] = ()) -> Callable[[], None]:
    """`keep_logs(folder)` however the test ends: a failed check (sys.exit),
    an error, the end of the run, or a SIGTERM. The folder is named in the
    output when something is left, so that a failure can still be read.
    Returns the call that does it, for a test to make before its last line
    (it is not done twice)."""
    done = []

    def tidy() -> None:
        if done:
            return
        done.append(True)
        kept = keep_logs(folder, keep)
        if kept:
            print(f"logs kept in {folder}: {', '.join(sorted(os.path.relpath(path, folder) for path in kept))}", flush=True)

    atexit.register(tidy)
    if hasattr(signal, "SIGTERM"):
        try:
            signal.signal(signal.SIGTERM, lambda number, _frame: sys.exit(128 + number))
        except ValueError:
            pass  # (not the main thread)
    return tidy
