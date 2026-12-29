"""scripts/portable-drive.sh, with stand-ins for lsblk, udisksctl and make-drive.sh."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "portable-drive.sh"

LSBLK = """#!/usr/bin/env python3
import json, os, sys
here = os.environ["FAKE"]
disks = json.load(open(here + "/disks.json"))
if "--json" in sys.argv:
    print(json.dumps({"blockdevices": disks}))
    sys.exit()
every = [d for disk in disks for d in [disk, *disk.get("children", [])]]
device = next(d for d in every if d["path"] == sys.argv[-1])
if "UUID" in sys.argv:
    print(open(here + "/swapped").read() if os.path.exists(here + "/swapped") else device["uuid"])
else:
    print(open(here + "/mounted").read().replace(" ", "\\\\x20"))
"""
UDISKSCTL = """#!/usr/bin/env bash
echo "$*" >> "$FAKE/calls"
[ "$1" != "${FAIL:-}" ] || exit 1
if [ "$1" = mount ]; then printf %s "$FAKE/My Drive" > "$FAKE/mounted"; fi
"""
MAKE_DRIVE = """#!/usr/bin/env bash
echo "make $1" >> "$FAKE/calls"
exit "${MAKE_EXIT:-0}"
"""


def stick(path="/dev/sdd", **changes):
    return {"name": path[5:], "path": path, "type": "disk", "size": "14.6G", "fstype": "exfat",
            "label": "ShelfMark-P", "uuid": "1234-ABCD", "mountpoint": None, "rm": True,
            "tran": "usb", "model": "Cruzer", **changes}


@pytest.fixture
def run(tmp_path):
    repo, tools = tmp_path / "repo", tmp_path / "bin"
    (repo / "scripts").mkdir(parents=True)
    tools.mkdir()
    (tmp_path / "My Drive").mkdir()
    shutil.copy(SCRIPT, repo / "scripts")
    for path, text in {tools / "lsblk": LSBLK, tools / "udisksctl": UDISKSCTL,
                       tools / "uv": "#!/bin/sh\n", repo / "scripts/make-drive.sh": MAKE_DRIVE}.items():
        path.write_text(text)
        path.chmod(0o755)

    def go(disks, typed="", **env):
        (tmp_path / "disks.json").write_text(json.dumps(disks))
        base = {k: v for k, v in os.environ.items() if k != "BACKUP_USB_UUID"}
        done = subprocess.run([repo / "scripts/portable-drive.sh"], input=typed, text=True, capture_output=True,
                              env={**base, "PATH": f"{tools}:{os.environ['PATH']}", "FAKE": str(tmp_path), **env})
        calls = tmp_path / "calls"
        return done.returncode, done.stdout + done.stderr, calls.read_text().splitlines() if calls.exists() else []

    go.folder = tmp_path
    return go


def test_mounts_prepares_and_unmounts(run):
    code, out, calls = run([stick()], "1\n")
    assert code == 0, out
    assert calls == ["mount -b /dev/sdd", f"make {run.folder}/My Drive",
                     "unmount -b /dev/sdd", "power-off -b /dev/sdd"]
    assert "You can unplug the drive" in out


def test_a_partition_is_mounted_and_the_whole_disk_switched_off(run):
    disk = stick(fstype=None, uuid=None, children=[stick("/dev/sdd1", type="part", tran=None)])
    _, _, calls = run([disk], "1\n")
    assert calls[0] == "mount -b /dev/sdd1"
    assert calls[-2:] == ["unmount -b /dev/sdd1", "power-off -b /dev/sdd"]


@pytest.mark.parametrize("typed", ["", "\n", "2\n", "0\n", "y\n"])
def test_nothing_happens_without_a_right_number(run, typed):
    code, out, calls = run([stick()], typed)
    assert code == 1 and calls == [] and "Nothing was changed" in out


@pytest.mark.parametrize("disk", [
    stick(tran="sata"),                                           # an internal disk
    stick(rm=False),                                              # a USB hard disk
    stick(size="0B"),                                             # an empty card reader
])
def test_other_disks_are_never_listed(run, disk):
    code, out, calls = run([disk], "1\n")
    assert code == 1 and calls == [] and "No exFAT USB stick found" in out and "Cruzer" not in out


@pytest.mark.parametrize("disk, reason", [
    (stick(uuid="AAAA-1111"), "your backup stick"),
    (stick(mountpoint="/mnt/films"), "in use at /mnt/films"),
    (stick(fstype="ext4"), "not exFAT (ext4)"),
    (stick(fstype=None), "not exFAT (not formatted)"),
])
def test_unsuitable_sticks_are_named_but_not_offered(run, disk, reason):
    code, out, calls = run([disk], "1\n", BACKUP_USB_UUID="aaaa-1111")
    assert code == 1 and calls == [] and reason in out


def test_the_backup_stick_is_read_from_env_file(run):
    (run.folder / "repo/.env").write_text("BACKUP_USB_UUID=1234-ABCD\n")
    code, out, calls = run([stick()], "1\n")
    assert code == 1 and calls == [] and "your backup stick" in out


def test_the_number_picks_the_right_one_of_several(run):
    _, _, calls = run([stick("/dev/sda", tran="sata"), stick(), stick("/dev/sde", label="Gift")], "2\n")
    assert calls[0] == "mount -b /dev/sde"


def test_a_drive_swapped_meanwhile_is_refused(run):
    (run.folder / "swapped").write_text("9999-0000")
    code, out, calls = run([stick()], "1\n")
    assert code == 1 and calls == [] and "changed while you were choosing" in out


def test_a_failure_still_unmounts_and_says_so(run):
    code, out, calls = run([stick()], "1\n", MAKE_EXIT="3")
    assert code == 3 and calls[-1] == "unmount -b /dev/sdd"
    assert "NOT finished" in out and "You can unplug the drive" not in out


def test_a_drive_that_will_not_unmount(run):
    code, out, _ = run([stick()], "1\n", FAIL="unmount")
    assert code == 1 and "don't unplug it yet" in out and "You can unplug the drive" not in out


def test_a_backup_drive_is_refused_once_mounted(run):
    (run.folder / "My Drive/shelfmark-backup").mkdir()
    code, out, calls = run([stick()], "1\n")
    assert code == 1 and "holds ShelfMark backups" in out
    assert calls == ["mount -b /dev/sdd", "unmount -b /dev/sdd"]
