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
