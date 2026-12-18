"""Command-line interface."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from shelfmark import __version__
from shelfmark.config import get_paths
from shelfmark.core import db
from shelfmark.core.isbn import isbn13_to_10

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


STATUS_STYLE = {
    "isbn": "green", "no_barcode": "dim", "not_isbn": "yellow", "other_barcode": "yellow",
    "multiple_isbn": "yellow", "duplicate": "magenta", "unreadable": "red", "not_image": "red",
}


@app.command()
def scan(
    data_dir: DataDirOption = None,
    folder: Annotated[Optional[Path], typer.Option("--folder", help="Folder to scan. Default: the inbox.")] = None,
    per_book: Annotated[int, typer.Option("--per-book", min=1, help="Photos taken per book, for the grouping check.")] = 2,
    save_csv: Annotated[bool, typer.Option("--csv/--no-csv", help="Save a CSV report in <data>/reports.")] = True,
) -> None:
    """Pilot: find ISBN barcodes in photos. Read-only; nothing is moved or stored in the database."""
    from datetime import datetime

    from rich.console import Console
    from rich.table import Table

    from shelfmark.core.scan import group_books, scan_folder, write_csv

    console = Console()
    paths = get_paths(data_dir)
    target = (folder or paths.inbox).expanduser().resolve()
    if not target.is_dir():
        console.print(f"[red]Not a folder:[/] {target}")
        raise typer.Exit(1)

    with console.status(f"Scanning {target} …"):
        results = scan_folder(target)
    if not results:
        console.print(f"No files in {target}")
        raise typer.Exit()

    table = Table(title=f"Photos in {target}", show_lines=False)
    for col in ("#", "file", "taken", "status", "ISBN-13", "ISBN-10", "notes"):
        table.add_column(col, overflow="fold")
    for i, r in enumerate(results, 1):
        style = STATUS_STYLE.get(r.status, "")
        taken = r.taken_at.strftime("%Y-%m-%d %H:%M:%S") if r.taken_at else ""
        if r.time_source == "file" and taken:
            taken += " *"
        table.add_row(
            str(i), r.name, taken, f"[{style}]{r.status}[/]",
            r.isbn13 or "", (isbn13_to_10(r.isbn13) if r.isbn13 else "") or "",
            "\n".join(r.notes),
        )
    console.print(table)
    console.print("[dim]* no EXIF time; file date used[/]")

    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    console.print("Summary: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))

    groups, warnings = group_books(results, per_book)
    gtable = Table(title=f"Grouping check: {per_book} photos per book, in capture order")
    for col in ("book", "photos", "verdict", "ISBN-13", "why"):
        gtable.add_column(col, overflow="fold")
    for g in groups:
        colour = "green" if g.verdict == "ok" else "yellow"
        gtable.add_row(str(g.number), ", ".join(f.name for f in g.files),
                       f"[{colour}]{g.verdict}[/]", g.isbn13 or "", g.message)
    console.print(gtable)
    for w in warnings:
        console.print(f"[yellow]Warning:[/] {w}")

    if save_csv:
        out = paths.reports / f"scan-{datetime.now():%Y%m%d-%H%M%S}.csv"
        write_csv(results, out)
        console.print(f"CSV report: {out}")
