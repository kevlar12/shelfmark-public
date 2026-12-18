#!/usr/bin/env bash
# Back up shelfmark to a USB drive. Run by hand on the server.
#
#   scripts/backup-usb.sh /media/<user>/<DRIVE>
#
# 1. Checks the target is a mounted drive (not an empty folder on the system disk).
# 2. Makes a safe snapshot of the database with SQLite's backup API, and checks it.
# 3. Copies images/, snapshots/ and cache/ to <DRIVE>/shelfmark-backup/ with rsync.
#
# Nothing is ever deleted on the drive.
# Needs only python3 and rsync on the host. It does not use the Docker image.

set -euo pipefail

usage() { echo "Usage: $0 <usb-mount-point>" >&2; exit 2; }
[[ $# -eq 1 ]] || usage
MOUNT="${1%/}"

# DATA_DIR: from the environment, else the project's .env, else ~/shelfmark-data.
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -z "${DATA_DIR:-}" && -f "$REPO_DIR/.env" ]]; then
    DATA_DIR="$(grep -E '^DATA_DIR=' "$REPO_DIR/.env" | tail -n1 | cut -d= -f2-)"
fi
DATA_DIR="${DATA_DIR:-$HOME/shelfmark-data}"
DATA_DIR="${DATA_DIR%/}"
DB="$DATA_DIR/shelfmark.db"

# 1. Target checks
[[ -d "$MOUNT" ]] || { echo "Not a folder: $MOUNT" >&2; exit 1; }
if [[ "${ALLOW_UNMOUNTED:-0}" != "1" ]] && ! mountpoint -q "$MOUNT"; then
    echo "Not a mount point: $MOUNT — is the USB drive plugged in and mounted?" >&2
    exit 1
fi
[[ -f "$DB" ]] || { echo "Database not found: $DB" >&2; exit 1; }

# FAT and exFAT drives cannot store Linux owners or permissions,
# so on those only files and their modification times are copied.
FSTYPE="$(findmnt -no FSTYPE --target "$MOUNT" 2>/dev/null || true)"
case "$FSTYPE" in
    vfat|exfat|msdos|fuseblk) RSYNC_OPTS=(-rt --modify-window=2) ;;
    *)                        RSYNC_OPTS=(-a) ;;
esac
echo "Drive file system: ${FSTYPE:-unknown} (rsync ${RSYNC_OPTS[*]})"

TARGET="$MOUNT/shelfmark-backup"
mkdir -p "$TARGET" "$DATA_DIR/snapshots"

# 2. Database snapshot (safe even while the database is in use)
STAMP="$(date +%Y%m%d-%H%M%S)"
SNAP="$DATA_DIR/snapshots/shelfmark-$STAMP.db"
python3 - "$DB" "$SNAP" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
result = dst.execute("PRAGMA integrity_check").fetchone()[0]
src.close(); dst.close()
if result != "ok":
    sys.exit(f"Snapshot failed integrity check: {result}")
PY
echo "Snapshot: $SNAP (integrity ok)"

# 3. Copy to the drive. No --delete: the drive only ever gains files.
for sub in images snapshots cache; do
    if [[ -d "$DATA_DIR/$sub" ]]; then
        rsync "${RSYNC_OPTS[@]}" --human-readable --info=stats1 "$DATA_DIR/$sub/" "$TARGET/$sub/"
    fi
done
cp -p "$REPO_DIR/.env" "$TARGET/env.backup" 2>/dev/null || true

sync
echo "Backup complete: $TARGET"
echo "You can now unmount the drive."
