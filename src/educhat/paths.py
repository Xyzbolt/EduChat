"""Application data locations for the desktop build."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir(override: str | Path | None = None) -> Path:
    if override is not None:
        return Path(override).expanduser()
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "share"
    return root / "educhat"


def ensure_data_dir(override: str | Path | None = None) -> Path:
    directory = data_dir(override)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def identity_path(override: str | Path | None = None) -> Path:
    return data_dir(override) / "identity.json"


def state_path(override: str | Path | None = None) -> Path:
    return data_dir(override) / "state.json"


def tracker_public_key_path(override: str | Path | None = None) -> Path:
    return data_dir(override) / "tracker_public_key"


def tracker_identity_path(override: str | Path | None = None) -> Path:
    return data_dir(override) / "tracker_identity.json"
