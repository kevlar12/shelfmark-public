"""The nightly cloud backup, run for real with rclone against a folder standing in for Dropbox.

Needs rclone: on this computer, or its Docker image (which cloud-backup.py setup downloads)."""

import importlib.util
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PIL import Image

from shelfmark.config import get_paths
from shelfmark.core import catalogue, cloud, db, trash, wishlist
from shelfmark.core.catalogue import BookInput, Upload, save_book
from shelfmark.web import create_app

spec = importlib.util.spec_from_file_location("cloud_backup", Path(__file__).parent.parent / "scripts/cloud-backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


def has_rclone() -> bool:
    if shutil.which("rclone"):
        return True
    try:
        return subprocess.run(["docker", "image", "inspect", backup.IMAGE], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


needs_rclone = pytest.mark.skipif(not has_rclone(), reason="rclone isn't here")


def photo(tmp_path, colour):
    file = tmp_path / f"{colour}.jpg"
    Image.new("RGB", (60, 90), colour).save(file)
    return Upload(file.read_bytes())


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A catalogue with two books, and a backup set up with the password 'correct horse battery'."""
    paths = get_paths(tmp_path / "data")
    paths.ensure_folders()
    conn = db.connect(paths.db)
    db.migrate(conn)
    for title, colour in (("Ubik", "navy"), ("Emma", "red")):
        save_book(conn, paths, BookInput(title=title), {"front": photo(tmp_path, colour)})
    conf = tmp_path / "conf"
    (conf / "dropbox").mkdir(parents=True)
    monkeypatch.setattr(backup, "CONF", conf)
    monkeypatch.setattr(backup, "RCLONE_CONF", conf / "rclone.conf")
    monkeypatch.setenv("DATA_DIR", str(paths.data_dir))
    monkeypatch.setenv("SHELFMARK_CONTACT", "Reader@example.org")
    if shutil.which("rclone"):
        monkeypatch.setenv("RCLONE", shutil.which("rclone"))
    (conf / "rclone.conf").write_text(f"[dropbox]\ntype = alias\nremote = {conf / 'dropbox'}\n")
    passwords(monkeypatch, "correct horse battery")
    yield conn, paths, conf
    conn.close()


def passwords(monkeypatch, *typed):
    monkeypatch.setattr(backup.getpass, "getpass", lambda _prompt: typed[0])


def set_up(monkeypatch, timer=lambda on: None):
    monkeypatch.setattr(backup, "set_timer", timer)
    monkeypatch.setattr("builtins.input", lambda _prompt: "")
    monkeypatch.setattr(backup, "has_sign_in", lambda: True)
    backup.setup()


@needs_rclone
def test_backs_up_encrypted_and_restores_everything(env, tmp_path, monkeypatch, capsys):
    conn, paths, conf = env
    timers = []
    set_up(monkeypatch, timers.append)
    assert timers == [True] and backup.read_status(paths.data_dir)["problem"] is None
    assert backup.names("daily") and backup.names("monthly")
    assert not list(paths.data_dir.glob(".cloud-*"))                 # tidied up

    uploaded = [f for f in (conf / "dropbox").rglob("*") if f.is_file()]
    assert len(uploaded) == 1 + 2 + 4                                # marker, daily + monthly, photos and thumbnails
    for file in uploaded:
        assert file.read_bytes().startswith(b"RCLONE\0\0") and "shelfmark-" not in file.name and "front" not in file.name
    assert "correct horse" not in capsys.readouterr().out + (conf / "rclone.conf").read_text()

    trash.move(conn, "B000002")
    catalogue.save_set(conn, paths, catalogue.SetInput(title="Box"), {"front": photo(tmp_path, "green")})
    trash.move_set(conn, "S0001")
    backup.run()
    backup.restore(str(tmp_path / "back"), None)
    assert "Restored 1 books and 3 of 3 photos" in capsys.readouterr().out
    for photo_file in paths.images.rglob("*.jpg"):                   # the recycle bin's too
        assert (tmp_path / "back/images" / photo_file.relative_to(paths.images)).read_bytes() == photo_file.read_bytes()
    restored = db.connect(tmp_path / "back/shelfmark.db")
    assert [b["title"] for b in catalogue.list_books(restored)] == ["Ubik"] and trash.count(restored) == 2
    restored.close()
    with pytest.raises(backup.Problem, match="isn't empty"):
        backup.restore(str(tmp_path / "back"), None)
    with pytest.raises(backup.Problem, match="No such copy"):
        backup.restore(str(tmp_path / "other"), "2020-01-01")


@needs_rclone
def test_restores_the_wishlist_photos(env, tmp_path, monkeypatch, capsys):
    conn, paths, _ = env
    code = wishlist.save_wish(conn, paths, wishlist.WishInput(title="Dune"), photo(tmp_path, "gold").data)
    wishlist.save_offer(conn, paths, code, wishlist.OfferInput(shop="Voltaire"), photo(tmp_path, "pink").data)
    set_up(monkeypatch)
    backup.restore(str(tmp_path / "back"), None)
    assert "4 of 4 photos" in capsys.readouterr().out
    assert len(list((tmp_path / "back/images" / code).glob("*.jpg"))) == 4        # with thumbnails


@needs_rclone
def test_replaced_photos_are_kept(env, tmp_path, monkeypatch, capsys):
    conn, paths, conf = env
    set_up(monkeypatch)
    (paths.images / "B000001/front.jpg").write_bytes(photo(tmp_path, "green").data + b"longer")
    (paths.images / "B000002/front.jpg").unlink()
    backup.run()
    day = datetime.now().strftime("%Y-%m-%d")
    assert backup.names(f"images-replaced/{day}/B000001") == ["front.jpg"]
    assert backup.names("images/B000002") == ["front.jpg", "front.thumb.jpg"]
    backup.restore(str(tmp_path / "back"), None)
    assert "Replaced since that copy, so newer than the catalogue: B000001/front.jpg" in capsys.readouterr().out


@needs_rclone
def test_a_new_computer_needs_the_same_password(env, monkeypatch):
    conn, paths, conf = env
    set_up(monkeypatch)
    signed_in = (conf / "rclone.conf").read_text().split("[shelfmark]")[0]
    (conf / "rclone.conf").write_text(signed_in)
    passwords(monkeypatch, "wrong horse battery")
    with pytest.raises(backup.Problem, match="doesn't open the backup"):
        set_up(monkeypatch)
    assert "[shelfmark]" not in (conf / "rclone.conf").read_text()
    passwords(monkeypatch, "correct horse battery")
    set_up(monkeypatch)
    assert len(backup.names("daily")) == 1


@needs_rclone
def test_old_copies_are_cleared_out(env, monkeypatch):
    conn, paths, conf = env
    set_up(monkeypatch)
    old = conf / "old"
    for name in [f"daily/shelfmark-2025-01-{d:02}.db" for d in range(1, 32)] + \
                [f"monthly/shelfmark-2024-{m:02}.db" for m in range(1, 13)] + ["daily/mine.txt"]:
        (old / name).parent.mkdir(parents=True, exist_ok=True)
        (old / name).write_text("x")
    backup.rclone("copy", str(old), backup.CLOUD)
    backup.run()
    daily, monthly = backup.names("daily"), backup.names("monthly")
    assert "mine.txt" in daily and len(daily) == 31 and "shelfmark-2025-01-02.db" not in daily
    assert "shelfmark-2025-01-03.db" in daily and len(monthly) == 12 and "shelfmark-2024-01.db" not in monthly


@needs_rclone
def test_nothing_is_uploaded_with_the_email_in_it(env, monkeypatch):
    conn, paths, conf = env
    set_up(monkeypatch)
    before = sorted((conf / "dropbox").rglob("*"))
    last_ok = backup.read_status(paths.data_dir)["last_ok"]
    save_book(conn, paths, BookInput(title="New", notes="ask READER@example.org"), {"front": photo(paths.data_dir, "pink")})
    with pytest.raises(backup.Problem, match=r"is in the catalogue \(copy.notes\)"):
        backup.run()
    assert sorted((conf / "dropbox").rglob("*")) == before
    status = backup.read_status(paths.data_dir)
    assert status["last_ok"] == last_ok and "email address" in status["problem"] and "@" not in status["problem"]


def test_deleted_text_does_not_linger_in_the_copy(env, tmp_path):
    conn, paths, conf = env
    code = save_book(conn, paths, BookInput(title="X", notes="secret@example.org " * 50))
    conn.execute("UPDATE copy SET notes = NULL WHERE copy_code = ?", (code,))
    conn.commit()
    backup.snapshot(paths.db, tmp_path / "copy.db")
    assert b"secret@example.org" not in (tmp_path / "copy.db").read_bytes()


def test_the_timer_leaves_other_tasks_alone(tmp_path, monkeypatch):
    table = tmp_path / "crontab.txt"
    table.write_text("# mine\n0 3 * * * /home/me/other.sh\n")
    fake = tmp_path / "crontab"
    fake.write_text(f'#!/bin/sh\nif [ "$1" = -l ]; then cat {table}; else cat > {table}.new && mv {table}.new {table}; fi\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    backup.set_timer(True)
    backup.set_timer(True)                                           # once, however often setup runs
    lines = table.read_text().splitlines()
    assert lines[:2] == ["# mine", "0 3 * * * /home/me/other.sh"] and len(lines) == 3
    assert "cloud-backup.py run" in lines[2]
    backup.set_timer(False)
    assert table.read_text() == "# mine\n0 3 * * * /home/me/other.sh\n"


def test_errors_in_plain_words():
    for error, words in (("oauth2: \"invalid_grant\" \"refresh token is malformed\"", "sign in again"),
                         ("path/insufficient_space/..", "Dropbox is full"),
                         ("dial tcp: lookup api.dropboxapi.com: no such host", "could not be reached"),
                         ("couldn't fetch token: dial tcp: lookup api.dropboxapi.com: no such host", "could not be reached"),
                         ("something else", "last-error.log")):
        assert words in backup.explain(error)


def test_the_library_warns_when_backups_stop(env, tmp_path):
    conn, paths, conf = env
    page = lambda: create_app(paths.data_dir, lookup_client=object()).test_client().get("/").get_data(as_text=True)
    file = paths.data_dir / "cloud-backup.json"
    assert "cloud backup" not in page()                              # not set up: nothing to say
    now = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
    def write(**status):
        file.write_text(json.dumps(status))
    write(last_ok=(now - timedelta(days=2)).isoformat(), problem="Dropbox is full.")
    assert cloud.warning(paths, now) is None
    write(last_ok=(now - timedelta(days=4)).isoformat(), problem="Dropbox is full.")
    assert cloud.warning(paths, now) == "The cloud backup hasn't worked since 23 December 2026. Dropbox is full."
    write(last_ok=None, problem="<b>")
    assert "hasn&#39;t worked yet. &lt;b&gt;" in page()
    for broken in ("", "[]", '{"last_ok": "yesterday"}', '{"last_ok": 5}'):
        file.write_text(broken)
        assert "can&#39;t be read" in page()
