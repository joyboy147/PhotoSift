"""Launch desktop helpers with the system library search path."""

import os
import sys


def desktop_environment() -> dict[str, str]:
    env = os.environ.copy()
    # PyInstaller prepends private libraries that may conflict with GTK or Qt.
    if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original is None:
            env.pop("LD_LIBRARY_PATH", None)
        else:
            env["LD_LIBRARY_PATH"] = original
    return env
