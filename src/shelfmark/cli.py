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
