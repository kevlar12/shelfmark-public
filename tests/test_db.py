import sqlite3

import pytest
from typer.testing import CliRunner

from shelfmark.cli import app
from shelfmark.config import get_paths
from shelfmark.core import db


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "test.db")
    db.migrate(connection)
    yield connection
    connection.close()


def test_migrate_sets_latest_version(conn):
    assert db.schema_version(conn) == len(db.available_migrations())


def test_migrate_is_idempotent(conn):
    assert db.migrate(conn) == []


def test_foreign_keys_enforced(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO edition (work_id, title) VALUES (999, 'Orphan')")


def test_isbn13_must_be_13_digits(conn):
    conn.execute("INSERT INTO work (title) VALUES ('A work')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO edition (work_id, isbn13, title) VALUES (1, '97800000X0000', 't')")


def test_series_entry_needs_exactly_one_target(conn):
    conn.execute("INSERT INTO work (title) VALUES ('A work')")
    conn.execute("INSERT INTO edition (work_id, title) VALUES (1, 'An edition')")
    conn.execute("INSERT INTO series (name, kind) VALUES ('S', 'narrative')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO series_entry (series_id, work_id, edition_id) VALUES (1, 1, 1)")


def test_cli_init_creates_folders_and_db(tmp_path):
    result = CliRunner().invoke(app, ["init", "--data-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    paths = get_paths(tmp_path)
    assert paths.db.exists()
    for folder in (paths.inbox, paths.images, paths.cache, paths.snapshots):
        assert folder.is_dir()

    again = CliRunner().invoke(app, ["init", "--data-dir", str(tmp_path)])
    assert "already up to date" in again.output
