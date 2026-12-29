"""Filesystem locations for development and PyInstaller-frozen runs.

``config/controllers.json`` always lives in a writable project/user root so
real Bluetooth addresses never get baked into the executable or the repository.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _bundle_root() -> Path:
    """Directory that contains bundled read-only resources (assets, QSS)."""

    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[2]


def assets_dir() -> Path:
    return _bundle_root() / "assets"


def stylesheet_path() -> Path:
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) / "ui" / "styles" / "dark_theme.qss"
    return Path(__file__).resolve().parents[1] / "ui" / "styles" / "dark_theme.qss"


def config_root() -> Path:
    """Writable root that holds the ``config`` folder.

    Priority:
      1. ``SUPER_CONNECT_HOME`` (tests, demos, portable installs).
      2. Frozen: project root when the exe lives in ``dist/``, otherwise the
         current working directory or the exe folder if they contain ``config``.
      3. Development: repository root.
    """

    override = os.environ.get("SUPER_CONNECT_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()

    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        cwd = Path.cwd().resolve()
        candidates: list[Path] = []
        if exe_dir.name.lower() == "dist":
            candidates.append(exe_dir.parent)
        candidates.extend([cwd, exe_dir])
        for candidate in candidates:
            if (candidate / "config").is_dir() or (candidate / "assets").is_dir():
                return candidate
        return cwd

    return Path(__file__).resolve().parents[2]


def config_dir() -> Path:
    return config_root() / "config"


def config_file() -> Path:
    return config_dir() / "controllers.json"
