"""Where shelfmark keeps its data.

The data folder is set by the SHELFMARK_DATA_DIR environment variable.
If it is not set, ~/shelfmark-data is used.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATA_DIR = Path.home() / "shelfmark-data"
SUBFOLDERS = ("inbox", "images", "cache", "snapshots", "reports")


@dataclass(frozen=True)
class Paths:
    data_dir: Path

    @property
    def db(self) -> Path:
        return self.data_dir / "shelfmark.db"

    @property
    def inbox(self) -> Path:
        return self.data_dir / "inbox"

    @property
    def images(self) -> Path:
        return self.data_dir / "images"

    @property
    def cache(self) -> Path:
        return self.data_dir / "cache"

    @property
    def snapshots(self) -> Path:
        return self.data_dir / "snapshots"

    @property
    def reports(self) -> Path:
        return self.data_dir / "reports"

    def ensure_folders(self) -> None:
        for name in SUBFOLDERS:
            (self.data_dir / name).mkdir(parents=True, exist_ok=True)


def get_paths(data_dir: str | Path | None = None) -> Paths:
    """Return the paths, from an explicit folder, the environment, or the default."""
    if data_dir is None:
        data_dir = os.environ.get("SHELFMARK_DATA_DIR") or DEFAULT_DATA_DIR
    return Paths(Path(data_dir).expanduser().resolve())
