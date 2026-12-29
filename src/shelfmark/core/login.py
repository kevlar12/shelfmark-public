"""The optional admin login: anyone who can open ShelfMark may browse, changes need the password.

It is off until a password is set on the server (shelfmark set-password). login.json, in the
data folder, then holds two things, readable only by its owner:
  password   a salted scrypt hash, not the password itself
  key        signs the cookie of each signed-in device; a new password makes a new key,
             which signs every device out

The file is read on each request, so a new password works at once, without a restart.
A damaged file counts as "on, and nobody can sign in", never as "off".
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
import unicodedata

from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from shelfmark.config import Paths

LOGIN_FILE = "login.json"
MIN_LENGTH = 8
MAX_AGE = 90 * 24 * 3600         # seconds a device stays signed in without being used
RENEW_AFTER = 24 * 3600          # a device in use gets a fresh cookie, at most once a day


class LoginBroken(Exception):
    """login.json is there but can't be used."""


def _plain(password: str) -> str:
    """The same accents, whichever way a phone or a computer writes them."""
    return unicodedata.normalize("NFC", password)


def load(paths: Paths) -> dict | None:
    """The login's settings, or None when no password has been set."""
    try:
        login = json.loads((paths.data_dir / LOGIN_FILE).read_text(encoding="utf-8"))
        if all(isinstance(login[k], str) and login[k] for k in ("password", "key")):
            return login
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise LoginBroken(LOGIN_FILE)


def set_password(paths: Paths, password: str) -> None:
    """Set or replace the password. Every device has to sign in again."""
    if len(password) < MIN_LENGTH:
        raise ValueError(f"The password needs at least {MIN_LENGTH} characters.")
    login = {"password": generate_password_hash(_plain(password)), "key": secrets.token_hex(32)}
    file = paths.data_dir / LOGIN_FILE
    temporary = file.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        json.dump(login, out, indent=2)
    os.replace(temporary, file)                      # never a half-written file


def remove_password(paths: Paths) -> bool:
    """Switch the login off. False if it was off already."""
    try:
        (paths.data_dir / LOGIN_FILE).unlink()
    except FileNotFoundError:
        return False
    return True


def password_ok(login: dict, password: str) -> bool:
    return check_password_hash(login["password"], _plain(password))


def _signer(login: dict) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(login["key"], salt="shelfmark-login")


def new_token(login: dict) -> str:
    """What a signed-in device keeps in its cookie."""
    return _signer(login).dumps("admin")


def token_age(login: dict, token: str) -> float | None:
    """Seconds since the cookie was made, or None if it is no good."""
    try:
        _, made = _signer(login).loads(token, max_age=MAX_AGE, return_timestamp=True)
    except BadData:
        return None
    return time.time() - made.timestamp()


class Attempts:
    """Slows down guessing: after 5 wrong passwords an address waits 30 seconds, then twice
    as long after each further one, up to 15 minutes. Kept in memory: a restart clears it."""

    FREE, FIRST_WAIT, LONGEST_WAIT, FORGET = 5, 30, 15 * 60, 3600

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.wrong: dict[str, tuple[int, float]] = {}      # address: how many, when the last was
        self.lock = threading.Lock()

    def _wait(self, address: str) -> int:
        count, last = self.wrong.get(address, (0, 0.0))
        if count < self.FREE:
            return 0
        pause = min(self.FIRST_WAIT * 2 ** min(count - self.FREE, 10), self.LONGEST_WAIT)
        return max(0, int(last + pause - self.clock() + 0.999))

    def check(self, address: str, test) -> tuple[bool, int]:
        """(right, seconds to wait). test() is not called while the address has to wait.
        One at a time, so guesses sent together don't slip through."""
        with self.lock:
            now = self.clock()
            self.wrong = {a: (n, t) for a, (n, t) in self.wrong.items() if now - t < self.FORGET}
            wait = self._wait(address)
            if wait:
                return False, wait
            if test():
                self.wrong.pop(address, None)
                return True, 0
            self.wrong[address] = (self.wrong.get(address, (0, 0.0))[0] + 1, now)
            return False, self._wait(address)
