"""Portable mode: shelfmark running from a USB drive on someone's laptop.

The laptop runs the catalogue; phones on the same Wi-Fi join by scanning a QR code on
the laptop's start page. Nothing is installed on the laptop and the data stays on the drive.

What this module keeps on the drive, next to the catalogue (portable.json):
  access_code   a long random code, made once. The QR code carries it; a phone that
                scanned it keeps it in a cookie. Other devices on the network get nothing.
  contact       an email address for Wikidata and Wikipedia (they refuse anonymous apps),
                entered on the start page. Optional.

Database copies go to snapshots/, on start and on stop, the last few kept.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from shelfmark.config import Paths

SETTINGS_FILE = "portable.json"
KEEP_BACKUPS = 10
BACKUP_PREFIX = "shelfmark-portable-"


@dataclass
class Portable:
    """What the web app needs to know when running in portable mode."""
    access_code: str
    port: int
    lan_address: str | None          # e.g. 192.168.1.23; None when not on a network
    hostname: str
    settings_file: Path
    stop: object = None              # set by the command: called by the Stop button

    @property
    def local_url(self) -> str:
        return f"http://localhost:{self.port}"

    @property
    def phone_url(self) -> str | None:
        """What the QR code holds: the address on the network, with the access code."""
        if not self.lan_address:
            return None
        return f"http://{self.lan_address}:{self.port}/join?code={self.access_code}"


def load_settings(paths: Paths) -> dict:
    """The settings on the drive, made on first use (with a new access code)."""
    file = paths.data_dir / SETTINGS_FILE
    try:
        settings = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    if not settings.get("access_code"):
        settings["access_code"] = secrets.token_urlsafe(24)
        save_settings(paths, settings)
    return settings


def save_settings(paths: Paths, settings: dict) -> None:
    file = paths.data_dir / SETTINGS_FILE
    temporary = file.with_suffix(".tmp")
    temporary.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(temporary, file)                      # never a half-written file


def lan_address() -> str | None:
    """This computer's address on the local network, or None.

    Asks the system which interface it would use to reach the internet; no packet is sent.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))              # a documentation address: never routed
            address = s.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") or address == "0.0.0.0" else address


def free_port(preferred: int, tries: int = 20) -> int:
    """The preferred port if it is free, otherwise the next free one."""
    for port in range(preferred, preferred + tries):
        with socket.socket() as s:
            try:
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    raise OSError(f"no free port between {preferred} and {preferred + tries - 1}")


def make_server(app, port: int, threads: int = 4):
    """A waitress server on IPv4 and IPv6 (so 'localhost' works whichever one it means),
    or IPv4 alone where the computer has no IPv6."""
    from waitress import create_server
    listen = f"0.0.0.0:{port} [::]:{port}" if has_ipv6() else f"0.0.0.0:{port}"
    return create_server(app, listen=listen, threads=threads)


def has_ipv6() -> bool:
    """Whether this computer can open an IPv6 socket. Checked first: waitress would
    otherwise hold the IPv4 port when IPv6 fails, and a second try would collide with it."""
    if not socket.has_ipv6:
        return False
    try:
        socket.socket(socket.AF_INET6, socket.SOCK_STREAM).close()
        return True
    except OSError:
        return False


def backup(paths: Paths, why: str) -> Path | None:
    """A consistent copy of the database in snapshots/, using SQLite's own backup.

    Keeps the last KEEP_BACKUPS portable copies (other snapshots are left alone).
    """
    if not paths.db.exists():
        return None
    paths.snapshots.mkdir(parents=True, exist_ok=True)
    target = paths.snapshots / f"{BACKUP_PREFIX}{time.strftime('%Y%m%d-%H%M%S')}-{why}.db"
    source = sqlite3.connect(paths.db)
    copy = sqlite3.connect(target)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    for old in sorted(paths.snapshots.glob(f"{BACKUP_PREFIX}*.db"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return target


def settle(paths: Paths) -> None:
    """Fold the write-ahead log back into the database file, so the drive can be unplugged."""
    if paths.db.exists():
        conn = sqlite3.connect(paths.db)
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
