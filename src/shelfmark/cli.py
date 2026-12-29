"""Command-line interface: setting up and checking the catalogue."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from shelfmark import __version__
from shelfmark.config import get_paths
from shelfmark.core import db

app = typer.Typer(help="shelfmark: a personal catalogue of physical books.", no_args_is_help=True)

DataDirOption = Annotated[
    Optional[Path],
    typer.Option("--data-dir", help="Data folder. Default: $SHELFMARK_DATA_DIR or ~/shelfmark-data."),
]

COUNTED_TABLES = ("work", "edition", "copy", "image", "series", "source_record")


@app.command()
def init(data_dir: DataDirOption = None) -> None:
    """Create the data folders and the database, or bring the database up to date."""
    paths = get_paths(data_dir)
    paths.ensure_folders()
    with db.connect(paths.db) as conn:
        applied = db.migrate(conn)
        version = db.schema_version(conn)
    typer.echo(f"Data folder: {paths.data_dir}")
    if applied:
        typer.echo(f"Applied: {', '.join(applied)}")
    else:
        typer.echo("Database already up to date.")
    typer.echo(f"Schema version: {version}")


@app.command()
def info(data_dir: DataDirOption = None) -> None:
    """Show where the data is and what the catalogue holds."""
    paths = get_paths(data_dir)
    typer.echo(f"shelfmark {__version__}")
    typer.echo(f"Data folder: {paths.data_dir}")
    if not paths.db.exists():
        typer.echo("No database yet. Run: shelfmark init")
        raise typer.Exit(1)
    with db.connect(paths.db) as conn:
        version = db.schema_version(conn)
        latest = len(db.available_migrations())
        typer.echo(f"Schema version: {version} (latest {latest})")
        for table in COUNTED_TABLES:
            count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            typer.echo(f"  {table:<14}{count}")


@app.command("lookup")
def lookup_cmd(
    isbn: Annotated[str, typer.Argument(help="ISBN-13 or ISBN-10; hyphens are fine.")],
    data_dir: DataDirOption = None,
    refresh: Annotated[bool, typer.Option("--refresh", help="Ask the services again, ignoring the cache.")] = False,
) -> None:
    """Look up an ISBN in Open Library and Google Books, and show what would pre-fill the form."""
    from shelfmark.core import isbn as isbn_tools
    from shelfmark.core.lookup import lookup

    code = isbn_tools.normalise(isbn)
    if isbn_tools.is_valid_isbn10(code):
        code = isbn_tools.isbn10_to_13(code)
    if not isbn_tools.is_valid_isbn13(code):
        typer.echo(f"Not a valid ISBN: {isbn}")
        raise typer.Exit(1)

    paths = get_paths(data_dir)
    with db.connect(paths.db) as conn:
        from shelfmark.core import nls, porbase
        result = lookup(conn, code, refresh=refresh, nls_isbn=nls.by_isbn, porbase_isbn=porbase.by_isbn)
        names = dict(conn.execute("SELECT record_id, source FROM source_record").fetchall())
    typer.echo(f"ISBN {code} — found in: {', '.join(result.found_in) or 'nowhere'}")
    for name, value in result.values.items():
        shown = ", ".join(value) if isinstance(value, list) else value
        typer.echo(f"  {name:<22}{shown}   [{names[result.sources[name]]}]")
    for error in result.errors:
        typer.echo(f"  problem: {error}")


@app.command()
def serve(
    data_dir: DataDirOption = None,
    host: Annotated[str, typer.Option(help="Address to listen on. 0.0.0.0 = all (needed in Docker).")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8095,
) -> None:
    """Run the web page."""
    from waitress import serve as waitress_serve

    from shelfmark.web import create_app

    typer.echo(f"shelfmark on http://{host}:{port}  (Ctrl+C to stop)")
    waitress_serve(create_app(data_dir), host=host, port=port, threads=4)


@app.command("set-password")
def set_password(data_dir: DataDirOption = None) -> None:
    """Set the admin password, or a new one if it was forgotten. Making changes then needs it."""
    from shelfmark.core import login

    paths = get_paths(data_dir)
    paths.ensure_folders()
    typer.echo(f"Choose the admin password, at least {login.MIN_LENGTH} characters. Nothing shows while you type.")
    while True:
        password = typer.prompt("Password", hide_input=True, confirmation_prompt="Again")
        try:
            login.set_password(paths, password)
            break
        except ValueError as exc:
            typer.echo(str(exc))
    typer.echo("Password set, and working from now on. Anyone who can open ShelfMark can browse it;")
    typer.echo("making changes needs the password. Devices that were signed in have to sign in again.")


@app.command("remove-password")
def remove_password(
    data_dir: DataDirOption = None,
    yes: Annotated[bool, typer.Option("--yes", help="Don't ask first.")] = False,
) -> None:
    """Switch the admin login off: anyone who can open ShelfMark can make changes."""
    from shelfmark.core import login

    paths = get_paths(data_dir)
    if not yes:
        typer.confirm("Let anyone who can open ShelfMark make changes, without a password?", abort=True)
    typer.echo("The login is off." if login.remove_password(paths) else "There was no password set.")


@app.command()
def portable(
    data_dir: Annotated[Path, typer.Option("--data-dir", help="The catalogue's folder, on the drive.")],
    port: Annotated[int, typer.Option(help="Port to try first; the next free one is used if it is taken.")] = 8095,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open the start page in the browser.")] = True,
) -> None:
    """Run from a USB drive: phones on the same Wi-Fi join by scanning a QR code."""
    import os
    import socket
    import threading
    import webbrowser

    import signal

    from shelfmark.core import portable as portable_tools
    from shelfmark.web import create_app

    paths = get_paths(data_dir)
    paths.ensure_folders()
    settings = portable_tools.load_settings(paths)
    os.environ.pop("GOOGLE_BOOKS_API_KEY", None)        # never a key from this computer's settings
    if settings.get("contact"):
        os.environ["SHELFMARK_CONTACT"] = settings["contact"]
    else:
        os.environ.pop("SHELFMARK_CONTACT", None)

    portable_tools.backup(paths, "start")
    info = portable_tools.Portable(
        access_code=settings["access_code"], port=portable_tools.free_port(port),
        lan_address=portable_tools.lan_address(), hostname=socket.gethostname().split(".")[0],
        settings_file=paths.data_dir / portable_tools.SETTINGS_FILE)
    server = portable_tools.make_server(create_app(paths.data_dir, portable=info), info.port)

    stopping = threading.Lock()

    def stop() -> None:
        if not stopping.acquire(blocking=False):
            return
        typer.echo("Saving a copy of the catalogue...")
        portable_tools.backup(paths, "stop")
        portable_tools.settle(paths)
        typer.echo("ShelfMark has stopped. The drive can be unplugged.")
        os._exit(0)

    info.stop = stop
    for name in ("SIGTERM", "SIGHUP"):          # the window closed (Mac, Linux): still save a copy
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop())
    typer.echo(f"ShelfMark is running. On this computer: {info.local_url}/start")
    if info.lan_address:
        typer.echo(f"Phones on the same Wi-Fi: scan the code on the start page ({info.lan_address}:{info.port}).")
    typer.echo("Keep this window open. To finish, press Stop on the start page (or Ctrl+C here).")
    if open_browser:
        threading.Timer(0.6, webbrowser.open, [f"{info.local_url}/start"]).start()
    try:
        server.run()
    except KeyboardInterrupt:
        stop()


@app.command()
def demo(
    data_dir: Annotated[Path, typer.Option("--data-dir", help="An empty folder (or one with no books) for the demo.")],
) -> None:
    """Fill an empty catalogue with demo books: public-domain works with drawn covers."""
    from shelfmark.demo import build

    paths = get_paths(data_dir)
    paths.ensure_folders()
    with db.connect(paths.db) as conn:
        db.migrate(conn)
        try:
            books, sets = build(conn, paths)
        except ValueError as exc:
            typer.echo(str(exc))
            raise typer.Exit(1) from None
    typer.echo(f"Demo catalogue made in {paths.data_dir}: {books} books, {sets} box set{'s' if sets != 1 else ''}.")
    typer.echo(f"See it with: shelfmark serve --data-dir {paths.data_dir}")
