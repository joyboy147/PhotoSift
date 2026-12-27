"""Folder selection using the desktop's available dialog."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tkinter import filedialog

from photosift.desktop import desktop_environment


def choose_folder(*, title, initialdir=None, parent=None) -> str:
    start = Path(initialdir).expanduser() if initialdir else Path.home()
    if not start.is_dir():
        start = Path.home()
    if sys.platform.startswith("linux"):
        zenity = shutil.which("zenity")
        kdialog = shutil.which("kdialog")
        commands = []
        if zenity:
            commands.append([
                zenity, "--file-selection", "--directory", "--title", title,
                "--filename", os.path.join(str(start), ""),
            ])
        if kdialog:
            command = [kdialog, "--title", title, "--getexistingdirectory", str(start)]
            if "kde" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower():
                commands.insert(0, command)
            else:
                commands.append(command)
        for command in commands:
            try:
                result = subprocess.run(
                    command, capture_output=True, text=True, env=desktop_environment(),
                )
            except (OSError, UnicodeError):
                continue
            if result.returncode == 1:
                return ""
            if result.returncode == 0:
                selected = result.stdout.removesuffix("\n")
                return selected if selected and Path(selected).is_dir() else ""

    # Tk delegates directory selection to the Windows shell on Windows.
    return filedialog.askdirectory(
        title=title, initialdir=str(start), parent=parent, mustexist=True
    ) or ""
