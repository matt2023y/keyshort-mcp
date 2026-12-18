"""Locate build tools in PATH or conventional macOS installation paths."""

import os
from pathlib import Path
import shutil
import sys


def resolve_tool(command):
    found = shutil.which(command)
    if found:
        return os.path.abspath(found)
    # Conda and non-login shells may omit Homebrew and the Go installer.
    # Only fall back for standard names, preserving explicit custom paths.
    if sys.platform == "darwin" and command in ("go", "upx"):
        candidates = [Path("/opt/homebrew/bin") / command,
                      Path("/usr/local/bin") / command]
        if command == "go":
            candidates.append(Path("/usr/local/go/bin/go"))
        for candidate in candidates:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    variable = "GO" if command == "go" else "UPX_BIN" if command == "upx" else "GO or UPX_BIN"
    raise FileNotFoundError(
        f"Build tool {command!r} not found. Install it or set {variable} to its executable path."
    )
