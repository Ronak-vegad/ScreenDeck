"""Atomic JSON persistence under the current user's application data."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def data_directory() -> Path:
    base = os.environ.get("APPDATA")
    if not base:
        base = str(Path.home() / "AppData" / "Roaming")
    path = Path(base) / "ScreenDeck"
    path.mkdir(parents=True, exist_ok=True)
    return path


class JsonStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or data_directory()
        self.directory.mkdir(parents=True, exist_ok=True)

    def read(self, filename: str, default: Any) -> Any:
        path = self._path(filename)
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise ValueError(f"Could not read {path}: {exc}") from exc

    def write(self, filename: str, value: Any) -> None:
        path = self._path(filename)
        payload = json.dumps(value, indent=2, ensure_ascii=False)
        fd, temporary_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)

    def _path(self, filename: str) -> Path:
        if Path(filename).name != filename or filename in {".", ".."}:
            raise ValueError("Storage filename must be a simple file name.")
        return self.directory / filename