"""Portable mode: settings on the drive, backups, and who may use the catalogue."""

import json
import socket
import sqlite3

import pytest

from shelfmark.config import get_paths
from shelfmark.core import db, portable
from shelfmark.core.catalogue import BookInput, save_book
from shelfmark.web import create_app

PHONE = {"REMOTE_ADDR": "192.168.1.50"}
LAN = "192.168.1.23"


@pytest.fixture
def drive(tmp_path):
    paths = get_paths(tmp_path / "ShelfMark-data")
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    save_book(conn, paths, BookInput(title="Memorial do convento", authors=["José Saramago"]))
    conn.close()
    return paths


@pytest.fixture
def site(drive):
    settings = portable.load_settings(drive)
    stops = []
    info = portable.Portable(access_code=settings["access_code"], port=8095, lan_address=LAN,
                             hostname="family-laptop", settings_file=drive.data_dir / "portable.json",
                             stop=lambda: stops.append(True))
    app = create_app(drive.data_dir, lookup_client=object(), portable=info)
    return app.test_client(), info, stops, drive


def phone_get(client, path, **kw):
    return client.get(path, base_url=f"http://{LAN}:8095", environ_base=PHONE, **kw)


# ---------------------------------------------------------------- on the drive

def test_settings_made_once_and_kept(drive):
    first = portable.load_settings(drive)
    assert len(first["access_code"]) >= 30
    assert portable.load_settings(drive)["access_code"] == first["access_code"]
    portable.save_settings(drive, {**first, "contact": "a@example.com"})
    assert json.loads((drive.data_dir / "portable.json").read_text())["contact"] == "a@example.com"


def test_backups_are_consistent_and_pruned(drive, monkeypatch):
    other = drive.snapshots / "shelfmark-20240101-0000.db"            # the USB script's: left alone
    other.write_bytes(b"x")
    stamps = iter(f"20261222-1200{n:02d}" for n in range(20))
    monkeypatch.setattr(portable.time, "strftime", lambda fmt: next(stamps))
    for _ in range(portable.KEEP_BACKUPS + 3):
        made = portable.backup(drive, "start")
    kept = sorted(drive.snapshots.glob(f"{portable.BACKUP_PREFIX}*.db"))
    assert len(kept) == portable.KEEP_BACKUPS and kept[-1] == made and other.exists()
    copy = sqlite3.connect(made)
    assert copy.execute("SELECT title FROM edition").fetchone() == ("Memorial do convento",)


def test_settle_leaves_no_write_ahead_log(drive):
    conn = db.connect(drive.db)
    conn.execute("UPDATE edition SET title = title")
    conn.commit()
    portable.settle(drive)
    conn.close()
    wal = drive.db.with_name(drive.db.name + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0


def test_free_port_skips_a_taken_one():
    with socket.socket() as taken:
        taken.bind(("0.0.0.0", 0))
        busy = taken.getsockname()[1]
        assert portable.free_port(busy, tries=5) != busy


# ---------------------------------------------------------------- who may use it

def test_the_laptop_may_do_everything(site):
    client, info, _, _ = site
    assert client.get("/").status_code == 200
    page = client.get("/start").get_data(as_text=True)
    assert "<svg" in page and "Start page" in page and f"http://{LAN}:8095" in page


def test_a_phone_needs_the_code(site):
    client, info, _, _ = site
    page = phone_get(client, "/")
    assert page.status_code == 403 and "Scan the code to join" in page.get_data(as_text=True)
    assert 'href="/series"' not in page.get_data(as_text=True)          # no menu on the locked page
    assert phone_get(client, "/join?code=wrong").status_code == 403
    joined = phone_get(client, f"/join?code={info.access_code}")
    assert joined.status_code == 302 and "HttpOnly" in joined.headers["Set-Cookie"]
    assert phone_get(client, "/").status_code == 200                    # the cookie is kept
    assert "Memorial do convento" in phone_get(client, "/").get_data(as_text=True)
    assert "Start page" not in phone_get(client, "/").get_data(as_text=True)


def test_start_and_stop_are_for_the_laptop_only(site):
    client, info, stops, _ = site
    phone_get(client, f"/join?code={info.access_code}")
    assert phone_get(client, "/start").status_code == 403
    assert client.post("/stop", base_url=f"http://{LAN}:8095", environ_base=PHONE).status_code == 403
    assert stops == []


def test_forms_from_elsewhere_and_unknown_host_names_are_refused(site):
    client, _, _, drive = site
    assert client.post("/start/contact", data={"contact": "x@example.com"},
                       headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.get("/", base_url="http://evil.example:8095").status_code == 403
    assert client.get("/", base_url="http://family-laptop.local:8095").status_code == 200
    assert "contact" not in portable.load_settings(drive)


def test_email_for_wikidata(site, monkeypatch):
    client, _, _, drive = site
    monkeypatch.setenv("SHELFMARK_CONTACT", "")                # restored after the test
    monkeypatch.delenv("SHELFMARK_CONTACT")
    client.post("/start/contact", data={"contact": "not an address"})
    assert "contact" not in portable.load_settings(drive)
    client.post("/start/contact", data={"contact": "someone@example.com"})
    assert portable.load_settings(drive)["contact"] == "someone@example.com"
    import os
    assert os.environ["SHELFMARK_CONTACT"] == "someone@example.com"


def test_stop(site, monkeypatch):
    client, _, stops, _ = site
    started = []
    monkeypatch.setattr("threading.Timer", lambda delay, fn: type("T", (), {"start": lambda self: started.append(fn)})())
    page = client.post("/stop").get_data(as_text=True)
    assert "ShelfMark has stopped" in page and len(started) == 1
    started[0]()
    assert stops == [True]


def test_normal_mode_is_unchanged(drive):
    client = create_app(drive.data_dir, lookup_client=object()).test_client()
    assert phone_get(client, "/").status_code == 200          # the server at home has no access code
    assert client.get("/start").status_code == 404


def test_server_listens_even_without_ipv6(monkeypatch):
    calls = []
    monkeypatch.setattr("waitress.create_server", lambda app, **kw: calls.append(kw) or "server")
    monkeypatch.setattr(portable, "has_ipv6", lambda: False)
    assert portable.make_server(object(), 8095) == "server"
    monkeypatch.setattr(portable, "has_ipv6", lambda: True)
    portable.make_server(object(), 8095)
    assert [c["listen"] for c in calls] == ["0.0.0.0:8095", "0.0.0.0:8095 [::]:8095"]


def test_a_real_server_starts_here():
    """Whatever this computer has (no IPv6, in some containers), a server must start."""
    port = portable.free_port(8600)
    server = portable.make_server(lambda env, start: [], port)
    server.close()
