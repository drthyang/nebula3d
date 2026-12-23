# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The computer's own file and folder windows, opened by the server.

A web page never learns where on the disk a file is, and the server has no
login, so it takes no such path from a page: it opens the window itself, on its
own computer, and what is picked there is the user's choice.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path


class NoWindow(RuntimeError):
    """No window can open on this computer; the message says why."""


def _existing(folder: Path) -> Path:
    """*folder*, or the nearest folder above it that exists (a window told to
    start in one that does not refuses to open)."""
    folder = folder.expanduser().resolve()
    return next((p for p in (folder, *folder.parents) if p.is_dir()), Path.home())


def choose_directory(initial: Path, prompt: str) -> Path | None:
    """Ask for a folder, starting at *initial*; None when the user cancels."""
    return _choose(_existing(initial), prompt, None)


def choose_file(initial: Path, prompt: str, suffixes: Sequence[str]) -> Path | None:
    """Ask for one file, starting at *initial*; None when the user cancels.
    The window may offer other files than those with *suffixes*: the caller
    checks what it gets."""
    return _choose(_existing(initial), prompt, suffixes)


def _choose(initial: Path, prompt: str, suffixes: Sequence[str] | None) -> Path | None:
    """The window itself: for a folder, or (with *suffixes*) for a file."""
    system = platform.system()
    if system == "Darwin":
        if os.environ.get("SSH_CONNECTION"):
            raise NoWindow("the server was started over SSH")
        return _ask_macos(initial, prompt, "folder" if suffixes is None else "file")
    if system != "Windows" and not (os.environ.get("DISPLAY")
                                    or os.environ.get("WAYLAND_DISPLAY")):
        raise NoWindow("the server runs without a desktop (it has no display)")
    if system == "Linux" and shutil.which("zenity"):
        return _ask_zenity(initial, prompt, suffixes)
    return _ask_tk(initial, prompt, suffixes)


def _macos_script(initial: Path, prompt: str, what: str) -> str:
    def text(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'

    # -128 is the user's Cancel.
    return (
        f"set initialFolder to POSIX file {text(str(initial))}\n"
        "try\n"
        f"  set chosen to choose {what} with prompt {text(prompt)} "
        "default location initialFolder\n"
        "  POSIX path of chosen\n"
        "on error number -128\n"
        '  return ""\n'
        "end try\n"
    )


def _ask_macos(initial: Path, prompt: str, what: str) -> Path | None:
    proc = subprocess.run(["osascript", "-e", _macos_script(initial, prompt, what)],
                          check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        raise NoWindow(proc.stderr.strip() or "macOS did not open it")
    selected = proc.stdout.rstrip("\n")
    return Path(selected) if selected else None


def _ask_zenity(initial: Path, prompt: str, suffixes: Sequence[str] | None) -> Path | None:
    args = ["zenity", "--file-selection", f"--filename={initial}/", f"--title={prompt}"]
    if suffixes is None:
        args.append("--directory")
    else:
        globs = " ".join(f"*{s}" for s in suffixes)
        args += [f"--file-filter=Volumes | {globs}", "--file-filter=All files | *"]
    proc = subprocess.run(args, check=False, capture_output=True, text=True)
    if proc.returncode == 1:
        return None
    if proc.returncode != 0:
        raise NoWindow(proc.stderr.strip() or "zenity did not open it")
    return Path(proc.stdout.rstrip("\n"))


def _ask_tk(initial: Path, prompt: str, suffixes: Sequence[str] | None) -> Path | None:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001 - no tkinter, or a display it cannot use
        raise NoWindow(f"this Python cannot open one ({exc})") from exc
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        if suffixes is None:
            selected = filedialog.askdirectory(
                initialdir=str(initial), title=prompt, mustexist=True)
        else:
            selected = filedialog.askopenfilename(
                initialdir=str(initial), title=prompt,
                filetypes=[("Volumes", " ".join(f"*{s}" for s in suffixes)),
                           ("All files", "*")])
    finally:
        root.destroy()
    return Path(selected) if selected else None
