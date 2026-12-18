#!/usr/bin/env bash
# One-step backup to the USB stick: mount, back up, check, unmount.
#
#   scripts/backup.sh
#
# The stick is found by its UUID (BACKUP_USB_UUID in .env), so it works whichever
# USB port is used. If the stick is already mounted, that mount is used and left alone.
# Asks for your sudo password to mount and unmount.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MOUNT_POINT="/mnt/usb"

# BACKUP_USB_UUID: from the environment, else from .env.
if [[ -z "${BACKUP_USB_UUID:-}" && -f "$REPO_DIR/.env" ]]; then
    BACKUP_USB_UUID="$(grep -E '^BACKUP_USB_UUID=' "$REPO_DIR/.env" | tail -n1 | cut -d= -f2-)"
fi
[[ -n "${BACKUP_USB_UUID:-}" ]] || { echo "Set BACKUP_USB_UUID in .env (see: lsblk -f)." >&2; exit 1; }

DEVICE="/dev/disk/by-uuid/$BACKUP_USB_UUID"
[[ -e "$DEVICE" ]] || { echo "USB stick $BACKUP_USB_UUID not found. Is it plugged in?" >&2; exit 1; }

# Use an existing mount if there is one; otherwise mount it ourselves and unmount at the end.
MOUNTED_HERE=0
TARGET="$(findmnt -n -o TARGET --source "$DEVICE" 2>/dev/null | head -n1 || true)"
if [[ -z "$TARGET" ]]; then
    TARGET="$MOUNT_POINT"
    sudo mkdir -p "$TARGET"
    FSTYPE="$(lsblk -no FSTYPE "$DEVICE")"
    case "$FSTYPE" in
        vfat|exfat|ntfs) sudo mount -o "uid=$(id -u),gid=$(id -g)" "$DEVICE" "$TARGET" ;;
        *)               sudo mount "$DEVICE" "$TARGET" ;;
    esac
    MOUNTED_HERE=1
    echo "Mounted $FSTYPE stick at $TARGET"
fi

unmount() {
    if [[ "$MOUNTED_HERE" == "1" ]]; then
        sync
        sudo umount "$TARGET" && echo "Unmounted $TARGET. You can remove the stick."
    fi
}
trap unmount EXIT          # runs at the end, also if the backup fails

"$REPO_DIR/scripts/backup-usb.sh" "$TARGET"

# Check that the copy can be read back.
python3 - "$TARGET/shelfmark-backup" <<'PY'
import glob, sqlite3, sys
from pathlib import Path
backup = Path(sys.argv[1])
snap = sorted(glob.glob(str(backup / "snapshots" / "*.db")))[-1]
c = sqlite3.connect(snap)
copies = c.execute("SELECT count(*) FROM copy").fetchone()[0]
print(f"Check: {Path(snap).name} integrity {c.execute('PRAGMA integrity_check').fetchone()[0]}, "
      f"{copies} copies, {sum(1 for p in (backup / 'images').iterdir() if p.is_dir())} photo folders")
PY
