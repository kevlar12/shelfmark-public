#!/usr/bin/env python3
"""Back up ShelfMark to Dropbox every night, encrypted before it leaves this computer.

  scripts/cloud-backup.py setup                    sign in, choose a password, first backup, nightly timer
  scripts/cloud-backup.py run                      back up now
  scripts/cloud-backup.py status                   when it last worked, and which copies there are
  scripts/cloud-backup.py restore <folder> [date]  bring everything back into a new folder
  scripts/cloud-backup.py off                      stop the nightly backup (copies in the cloud stay)

For the server install (Linux with Docker). Needs only Docker and python3: rclone, which does
the encrypting and uploading, runs from its official Docker image.

In the cloud, inside the ShelfMark folder, with names and contents encrypted:
  daily/shelfmark-YYYY-MM-DD.db   the catalogue, newest 30
  monthly/shelfmark-YYYY-MM.db    the first copy of each month, newest 12
  images/                         the photos; ones deleted here stay there
  images-replaced/YYYY-MM-DD/     earlier versions of photos that changed

Never uploaded: .env, which holds your settings and email address. As a second check, the
catalogue is searched for that address first, and nothing is uploaded if it is in there.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CONF = Path(os.environ.get("SHELFMARK_CLOUD_CONF") or Path.home() / ".config" / "shelfmark-cloud")
RCLONE_CONF = CONF / "rclone.conf"         # the Dropbox sign-in and the encryption password
IMAGE = "rclone/rclone:1.76.1"
CLOUD = "shelfmark:"                       # the encrypted view of dropbox:ShelfMark
MARKER = "shelfmark-backup.txt"            # readable only with the right password
KEEP_DAILY, KEEP_MONTHLY = 30, 12
CRON_TIME = "10 4 * * *"
CRON_MARK = "# shelfmark cloud backup"
DAILY = re.compile(r"shelfmark-(\d{4}-\d{2}-\d{2})\.db")
MONTHLY = re.compile(r"shelfmark-(\d{4}-\d{2})\.db")


class Problem(Exception):
    """Something to tell the person, in words they can act on."""


def setting(key: str) -> str:
    """A value from the environment or .env ('' if not set)."""
    if key in os.environ:
        return os.environ[key].strip()
    value = ""
    env = REPO / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith(key + "="):
                value = line.split("=", 1)[1].strip()
    return value


def data_dir() -> Path:
    folder = Path(setting("DATA_DIR") or Path.home() / "shelfmark-data")
    if not (folder / "shelfmark.db").exists():
        raise Problem(f"No catalogue in {folder}. Check DATA_DIR in .env.")
    return folder.resolve()


# ---------------------------------------------------------------- rclone

def rclone_command(args: list[str], read=(), write=(), network: str | None = None) -> list[str]:
    """The command line for rclone, in Docker, seeing only the folders it needs.
    Set RCLONE to use an rclone on this computer instead."""
    tail = ["--config", str(RCLONE_CONF), *args]
    if os.environ.get("RCLONE"):
        return [os.environ["RCLONE"], *tail]
    command = ["docker", "run", "--rm", "-i", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
    if network:
        command += ["--network", network]
    for folder, mode in [(CONF, ""), *((f, ":ro") for f in read), *((f, "") for f in write)]:
        command += ["-v", f"{folder}:{folder}{mode}"]
    return [*command, IMAGE, *tail]


def explain(error: str) -> str:
    """What an rclone error means, without its technical text (that is in last-error.log)."""
    text = error.lower()
    # First: without a connection, renewing the sign-in fails too, and mentions the token.
    if any(s in text for s in ("no such host", "dial tcp", "i/o timeout", "network is unreachable",
                               "connection refused", "tls handshake")):
        return "Dropbox could not be reached. Is the internet connection working?"
    if any(s in text for s in ("invalid_access_token", "expired_access_token", "invalid_grant", "empty token",
                               "refresh_token", "couldn't fetch token", "token expired")):
        return "Dropbox wants you to sign in again: run scripts/cloud-backup.py setup."
    if "insufficient_space" in text:
        return "Dropbox is full."
    if "docker daemon" in text or "docker api" in text:
        return "Docker isn't running, or you can't use it."
    return f"The upload tool reported an error. Details: {CONF / 'last-error.log'}"


def rclone(*args: str, read=(), write=(), stdin: str | None = None, progress: bool = False) -> str:
    """Run rclone and return what it printed. Raises Problem if it failed."""
    command = rclone_command([*args, "--tpslimit", "12", "--stats", "15s", "--stats-one-line",
                              "--stats-log-level", "NOTICE" if progress else "DEBUG"], read, write)
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
    except FileNotFoundError:
        raise Problem("Docker isn't installed, or isn't where this script can find it.")
    if not progress:
        out, err = process.communicate(stdin)
    else:                                          # print the progress lines as they come
        process.stdin.close()
        lines = []
        for line in process.stderr:
            lines.append(line)
            if " NOTICE: " in line and "ETA" in line and " 0 B / 0 B" not in line:
                print("    " + line.split("NOTICE:", 1)[1].strip(), flush=True)
        out, err = process.stdout.read(), "".join(lines)
        process.wait()
    if process.returncode:
        log = CONF / "last-error.log"
        log.write_text(f"{dt.datetime.now():%Y-%m-%d %H:%M} rclone {args[0]}\n{err}", encoding="utf-8")
        raise Problem(explain(err))
    return out


def names(folder: str) -> list[str]:
    """The files in a folder in the cloud, by name. Creates the folder if it isn't there."""
    rclone("mkdir", CLOUD + folder)
    return sorted(rclone("lsf", "--files-only", CLOUD + folder).split("\n")[:-1])


# ---------------------------------------------------------------- the catalogue copy

def snapshot(db: Path, target: Path) -> None:
    """A checked copy of the catalogue, safe while ShelfMark is running."""
    source, copy = sqlite3.connect(db), sqlite3.connect(target)
    try:
        with copy:
            source.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
        copy.execute("VACUUM")                     # drops what is left of deleted rows
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Problem("The catalogue copy failed its check, so nothing was uploaded.")
    finally:
        source.close()
        copy.close()


def find_text(db: Path, wanted: str) -> list[str]:
    """The tables and columns that contain some text, ignoring case."""
    wanted, found = wanted.casefold(), []
    conn = sqlite3.connect(db)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}"')
            columns = [c[0] for c in rows.description]
            hits = {columns[i] for row in rows for i, value in enumerate(row)
                    if isinstance(value, (str, bytes)) and wanted in
                    (value if isinstance(value, str) else value.decode("utf-8", "ignore")).casefold()}
            found += [f"{table}.{column}" for column in sorted(hits)]
    finally:
        conn.close()
    return found


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- status, shown by ShelfMark

def read_status(data: Path) -> dict:
    try:
        return json.loads((data / "cloud-backup.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_status(data: Path, problem: str | None) -> None:
    """ShelfMark's library page warns when last_ok is too old."""
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    status = {"last_try": now, "last_ok": read_status(data).get("last_ok") if problem else now, "problem": problem}
    temporary = data / "cloud-backup.json.new"
    temporary.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    temporary.replace(data / "cloud-backup.json")


# ---------------------------------------------------------------- commands

def back_up(data: Path, progress: bool) -> None:
    today = dt.date.today()
    with tempfile.TemporaryDirectory(prefix=".cloud-", dir=data) as folder:
        work = Path(folder)
        name = f"shelfmark-{today:%Y-%m-%d}.db"
        print("1/4 Copying the catalogue")
        snapshot(data / "shelfmark.db", work / name)
        email = setting("SHELFMARK_CONTACT")
        if email:
            where = find_text(work / name, email)
            if where:
                raise Problem("Nothing was uploaded: the email address from your settings is in the catalogue "
                              f"({', '.join(where)}). Remove it there, then run the backup again.")
            print("    Your email address isn't in it.")

        print("2/4 Uploading new photos")
        if (data / "images").is_dir():
            rclone("copy", str(data / "images"), CLOUD + "images",
                   "--backup-dir", f"{CLOUD}images-replaced/{today:%Y-%m-%d}",
                   read=[data / "images"], progress=progress)

        print("3/4 Uploading the catalogue")
        rclone("copyto", str(work / name), f"{CLOUD}daily/{name}", read=[work])
        # Bring it back and compare: proof that it can be downloaded and decrypted.
        (work / "back").mkdir()
        rclone("copyto", f"{CLOUD}daily/{name}", str(work / "back" / name), write=[work / "back"])
        if digest(work / "back" / name) != digest(work / name):
            raise Problem("The uploaded catalogue came back different. Run the backup again.")
        month = f"shelfmark-{today:%Y-%m}.db"
        if month not in names("monthly"):
            rclone("copyto", f"{CLOUD}daily/{name}", f"{CLOUD}monthly/{month}")

    print("4/4 Clearing out old copies")
    for folder, pattern, keep in (("daily", DAILY, KEEP_DAILY), ("monthly", MONTHLY, KEEP_MONTHLY)):
        for old in [n for n in names(folder) if pattern.fullmatch(n)][:-keep]:
            rclone("deletefile", f"{CLOUD}{folder}/{old}")


def need_setup() -> None:
    if not RCLONE_CONF.exists() or "[shelfmark]" not in RCLONE_CONF.read_text(encoding="utf-8"):
        raise Problem("The cloud backup isn't set up yet. Run: scripts/cloud-backup.py setup")


def run(progress: bool = False) -> None:
    need_setup()
    data = data_dir()
    with (CONF / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem("A backup is already running.")
        try:
            back_up(data, progress)
        except Problem as problem:
            write_status(data, str(problem))
            raise
        except Exception as error:
            write_status(data, f"The backup stopped unexpectedly ({type(error).__name__}).")
            raise
        write_status(data, None)
    print("Backed up, and checked by downloading the catalogue again.")


def yes(question: str, default: bool = False) -> bool:
    reply = input(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not reply else reply.startswith("y")


def sign_in() -> None:
    """rclone waits on port 53682 of this computer for Dropbox's answer. Its own output is not
    shown, because it prints the sign-in key at the end."""
    print("\n    Open this link in a browser, sign in to Dropbox and press Allow.")
    print("    If you are connected over SSH, this only works if you connected with")
    print("    -L 53682:127.0.0.1:53682 (see docs/install.md).\n")
    process = subprocess.Popen(rclone_command(["config", "create", "dropbox", "dropbox"], network="host"),
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    errors = []
    try:
        for line in process.stderr:
            link = re.search(r"http://127\.0\.0\.1:53682/\S+", line)
            if link:
                print(f"    {link.group()}\n\n    Waiting for you to sign in (Ctrl+C to stop)...", flush=True)
            errors.append(line)
        process.wait()
    except KeyboardInterrupt:
        process.terminate()
        raise Problem("Stopped. Nothing was changed.")
    if process.returncode or not has_sign_in():
        text = "".join(errors)
        if "address already in use" in text:
            raise Problem("Port 53682 is in use, perhaps by an earlier try. Close it and run setup again.")
        raise Problem("Signing in to Dropbox didn't work. Run setup again.")
    print("    Signed in.")


def has_sign_in() -> bool:
    return RCLONE_CONF.exists() and "[dropbox]" in RCLONE_CONF.read_text(encoding="utf-8")


def choose_password(existing: bool) -> None:
    """Write the encrypted remote. The password is only sent to rclone through a pipe."""
    if existing:
        print("    There is already a ShelfMark backup in this Dropbox. Type the password it was made with.")
        password = getpass.getpass("    Password: ")
    else:
        print("    Choose a password for the encryption, at least 12 characters. Make it in your password")
        print("    manager and keep it there: without it nobody, you included, can open the backup.")
        password = getpass.getpass("    Password: ")
        if len(password) < 12:
            raise Problem("That is shorter than 12 characters. Run setup again.")
        if getpass.getpass("    Again: ") != password:
            raise Problem("Those were different. Run setup again.")
    obscured = rclone("obscure", "-", stdin=password).strip()
    text = RCLONE_CONF.read_text(encoding="utf-8").rstrip("\n")
    RCLONE_CONF.write_text(f"{text}\n\n[shelfmark]\ntype = crypt\nremote = dropbox:ShelfMark\n"
                           f"password = {obscured}\n", encoding="utf-8")
    if existing and MARKER not in names(""):
        RCLONE_CONF.write_text(text + "\n", encoding="utf-8")
        raise Problem("That password doesn't open the backup in this Dropbox. Run setup again.")


def set_timer(on: bool) -> None:
    """Add or remove the line in this user's crontab, leaving the others as they are."""
    if not shutil.which("crontab"):
        if on:
            raise Problem("The backup works, but cron isn't installed, so it won't run by itself. Install it "
                          "(sudo apt install cron), then run setup again.")
        return
    current = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if current.returncode and "no crontab" not in current.stderr.lower():
        raise Problem(f"Could not read your scheduled tasks: {current.stderr.strip()}")
    lines = [line for line in current.stdout.splitlines() if CRON_MARK not in line]
    if on:
        script = shlex.quote(str(Path(__file__).resolve()))
        lines.append(f"{CRON_TIME} /usr/bin/env python3 {script} run >/dev/null 2>&1 {CRON_MARK}")
    if lines != current.stdout.splitlines():
        subprocess.run(["crontab", "-"], input="".join(f"{line}\n" for line in lines), text=True, check=True)


def setup() -> None:
    data = data_dir()
    CONF.mkdir(parents=True, exist_ok=True)
    CONF.chmod(0o700)
    print("1/3 Dropbox")
    if not os.environ.get("RCLONE"):
        print("    Getting rclone, the upload tool...")
        if subprocess.run(["docker", "pull", "--quiet", IMAGE], stdout=subprocess.DEVNULL).returncode:
            raise Problem("Could not get rclone. Is Docker running, and is the internet connection working?")
    if not has_sign_in() or yes("    You are already signed in. Sign in again?"):
        sign_in()
    RCLONE_CONF.chmod(0o600)
    print("\n2/3 Encryption")
    if "[shelfmark]" in RCLONE_CONF.read_text(encoding="utf-8"):
        print("    Keeping the password you chose before.")
    else:
        rclone("mkdir", "dropbox:ShelfMark")
        choose_password(existing=bool(rclone("lsf", "dropbox:ShelfMark").strip()))
    if MARKER not in names(""):
        rclone("rcat", CLOUD + MARKER, stdin="An encrypted ShelfMark backup. Restore with scripts/cloud-backup.py\n")
    print("\n3/3 First backup (the photos can take a while; if it stops, run setup again to go on)")
    run(progress=True)
    set_timer(True)
    print(f"\nDone. It now runs every night at 04:10. ShelfMark's library page tells you if it stops working.\n"
          f"Your Dropbox sign-in and password are in {CONF}, which only you can read.\n"
          f"Now try a restore: scripts/cloud-backup.py restore {data.parent / 'shelfmark-restore-test'}")


def status() -> None:
    need_setup()
    data = data_dir()
    state = read_status(data)
    when = lambda key: (dt.datetime.fromisoformat(state[key]).astimezone().strftime("%d %B %Y, %H:%M")
                        if state.get(key) else "never")
    print(f"Last worked:    {when('last_ok')}\nLast tried:     {when('last_try')}")
    if state.get("problem"):
        print(f"Problem:        {state['problem']}")
    for folder, pattern in (("daily", DAILY), ("monthly", MONTHLY)):
        dates = [m.group(1) for m in map(pattern.fullmatch, names(folder)) if m]
        print(f"{folder.capitalize() + ' copies:':<16}{len(dates)}" + (f" ({dates[0]} to {dates[-1]})" if dates else ""))


def restore(folder: str, date: str | None) -> None:
    need_setup()
    target = Path(folder).expanduser().resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise Problem(f"{target} isn't empty. Give a new folder, so nothing is overwritten.")
    copies = {m.group(1): f"{where}/{m.group()}" for where, pattern in (("monthly", MONTHLY), ("daily", DAILY))
              for m in map(pattern.fullmatch, names(where)) if m}
    days = sorted(d for d in copies if len(d) == 10)
    chosen = date or (days[-1] if days else None)
    if chosen not in copies:
        raise Problem("No such copy. There are: " + (", ".join(sorted(copies)) or "none") + ".")

    target.mkdir(parents=True, exist_ok=True)
    print(f"1/3 The catalogue of {chosen}")
    db = target / "shelfmark.db"
    rclone("copyto", CLOUD + copies[chosen], str(db), write=[target])
    conn = sqlite3.connect(db)
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise Problem("The catalogue came back damaged. Try another date (see: scripts/cloud-backup.py status).")
    books = conn.execute("SELECT count(*) FROM copy").fetchone()[0]
    photos = dict(conn.execute("SELECT path, sha256 FROM image"))
    tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master")}    # an older copy has fewer
    for table in {"trash", "trash_set"} & tables:                     # the recycle bin's photos too
        for (data,) in conn.execute(f"SELECT data_json FROM {table}"):
            photos.update((image["path"], image["sha256"]) for image in json.loads(data)["images"])
    if "wish" in tables:                                              # and the wishlist's
        for table in ("wish", "offer"):
            photos.update(conn.execute(f"SELECT photo, photo_sha256 FROM {table} WHERE photo IS NOT NULL"))
    conn.close()

    print("2/3 The photos")
    (target / "images").mkdir()
    thumbs = [str(Path(p).with_suffix(".thumb.jpg")) for p in photos]
    with tempfile.TemporaryDirectory(dir=CONF) as work:
        wanted = Path(work) / "photos.txt"
        wanted.write_text("".join(f"{p}\n" for p in [*photos, *thumbs]), encoding="utf-8")
        rclone("copy", CLOUD + "images", str(target / "images"), "--files-from-raw", str(wanted),
               write=[target], progress=True)

    print("3/3 Checking every photo")
    missing = [p for p in photos if not (target / "images" / p).exists()]
    changed = [p for p, sha in photos.items() if p not in missing and digest(target / "images" / p) != sha]
    print(f"\nRestored {books} books and {len(photos) - len(missing)} of {len(photos)} photos to {target}.")
    if missing:
        print(f"Missing from the backup: {', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}")
    if changed:
        print(f"Replaced since that copy, so newer than the catalogue: {', '.join(changed[:10])}"
              f"{' ...' if len(changed) > 10 else ''}\nTheir earlier versions are in images-replaced in the cloud.")
    if not missing and not changed:
        print("Every photo is exactly as it was.")
    print("To use it, run scripts/install.sh, choose not to keep your settings, and give this folder.")
    if missing:
        sys.exit(1)


def off() -> None:
    set_timer(False)
    try:
        (data_dir() / "cloud-backup.json").unlink(missing_ok=True)    # or ShelfMark would warn
    except Problem:
        pass
    print("The nightly backup is off. The copies in the cloud are still there, and so is your sign-in,\n"
          f"in {CONF}. To turn it on again: scripts/cloud-backup.py setup")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("setup", "run", "status", "off"):
        commands.add_parser(name)
    one = commands.add_parser("restore")
    one.add_argument("folder")
    one.add_argument("date", nargs="?")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.command == "restore":
            restore(args.folder, args.date)
        elif args.command == "run":
            run(progress=sys.stdout.isatty())
        else:
            {"setup": setup, "status": status, "off": off}[args.command]()
    except Problem as problem:
        sys.exit(f"\n{problem}")
    except KeyboardInterrupt:
        sys.exit("\nStopped.")


if __name__ == "__main__":
    main()
