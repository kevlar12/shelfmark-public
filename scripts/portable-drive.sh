#!/usr/bin/env bash
# One step for a portable ShelfMark drive: find it, mount it, prepare or update it, unmount it.
#
#   scripts/portable-drive.sh
#
# Plug the drive in first. It lists the exFAT USB sticks it finds and you choose one: it never
# chooses for you, even if there is only one. Never listed: disks that aren't removable USB
# drives, drives mounted somewhere permanent, and the backup stick (BACKUP_USB_UUID in .env).
#
# It never formats, and a catalogue already on the drive is left alone. The work itself is done
# by make-drive.sh, which can also be used directly with the folder of a drive you mounted.

set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"

fail() { printf '%s\n' "$*" >&2; exit 1; }

command -v udisksctl >/dev/null || fail "This needs udisksctl (package udisks2). Without it, mount the drive yourself and run:
    scripts/make-drive.sh <folder of the drive>"
command -v uv >/dev/null || fail "Preparing a drive needs uv. Install it from https://docs.astral.sh/uv/ and run this again."

BACKUP_UUID="${BACKUP_USB_UUID:-}"
if [ -z "$BACKUP_UUID" ] && [ -f "$REPO/.env" ]; then
    BACKUP_UUID="$(sed -n 's/^BACKUP_USB_UUID=//p' "$REPO/.env" | tail -n 1)"
fi

# ---------------------------------------------------------------- find the drives

# One line for each USB stick: ok|path|uuid|where it is mounted|whole disk|description,
# or skip|description|reason. The separator is \x1f, as a drive's name can have anything else.
FOUND="$(lsblk --json -o NAME,PATH,TYPE,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINT,RM,TRAN,MODEL \
    | BACKUP_UUID="$BACKUP_UUID" python3 -c '
import json, os, sys

backup = os.environ["BACKUP_UUID"].strip(" \"\x27").lower()

def clean(text):
    return "".join(c for c in str(text or "") if c.isprintable()).strip()

def family(device):
    yield device
    for child in device.get("children") or []:
        yield from family(child)

for disk in json.load(sys.stdin)["blockdevices"]:
    removable = disk.get("rm") in (True, 1, "1")
    if disk["type"] != "disk" or disk.get("tran") != "usb" or not removable:
        continue
    if disk["size"] in ("0B", "0", None):          # a card reader with no card in it
        continue
    everything = list(family(disk))
    mounts = [d["mountpoint"] for d in everything if d.get("mountpoint")]
    fixed = [m for m in mounts if not m.startswith(("/media/", "/run/media/"))]
    is_backup = backup and any((d.get("uuid") or "").lower() == backup for d in everything)
    for part in disk.get("children") or [disk]:     # some sticks have no partitions
        name = clean(part.get("label")) or "(no name)"
        text = ", ".join(t for t in (name, part["size"], clean(disk.get("model")), part["path"]) if t)
        reason = None
        if is_backup:
            reason = "your backup stick"
        elif fixed:
            reason = "in use at " + clean(fixed[0])
        elif part.get("fstype") != "exfat":
            reason = "not exFAT (" + (part.get("fstype") or "not formatted") + ")"
        if reason:
            print("skip", text, reason, sep="\x1f")
        else:
            print("ok", part["path"], part.get("uuid") or "", part.get("mountpoint") or "",
                  disk["path"], text, sep="\x1f")
')"

paths=() uuids=() mounts=() disks=() texts=()
while IFS=$'\x1f' read -r kind a b c d e; do
    case "$kind" in
        ok) paths+=("$a"); uuids+=("$b"); mounts+=("$c"); disks+=("$d"); texts+=("$e") ;;
        skip) echo "Not offered: $a: $b" ;;
    esac
done <<< "$FOUND"

[ "${#paths[@]}" -gt 0 ] || fail "No exFAT USB stick found. Plug it in, wait a few seconds and run this again.
(To see every disk: lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINT)"

# ---------------------------------------------------------------- you choose

echo "USB sticks:"
for i in "${!paths[@]}"; do echo "  $((i + 1))  ${texts[$i]}"; done
read -r -p "Which one should become (or already is) a ShelfMark drive? Number, or Enter to stop: " choice || true
[ -n "${choice:-}" ] || fail "Stopped. Nothing was changed."
[[ "$choice" =~ ^[1-9][0-9]?$ ]] && [ "$choice" -le "${#paths[@]}" ] || fail "There is no number $choice. Nothing was changed."
i=$((choice - 1))
DEVICE="${paths[$i]}" DISK="${disks[$i]}" FOLDER="${mounts[$i]}"

# Still the same drive? Unplugging one can give its /dev name to another.
[ "$(lsblk -ndo UUID "$DEVICE" 2>/dev/null || true)" = "${uuids[$i]}" ] \
    || fail "The drives changed while you were choosing. Nothing was changed. Run this again."

# ---------------------------------------------------------------- mount, prepare, unmount

DONE=no
finish() {                   # runs at the end, also if something fails or you press Ctrl+C
    echo "Unmounting. Don't unplug it yet (this can take a minute)..."
    if ! udisksctl unmount -b "$DEVICE" >/dev/null; then
        echo "The drive is still mounted, so don't unplug it yet. Close anything using it, then run:" >&2
        echo "    udisksctl unmount -b $DEVICE" >&2
        exit 1
    fi
    if [ "$DONE" = yes ]; then
        udisksctl power-off -b "$DISK" >/dev/null 2>&1 || true      # unmounted is enough to be safe
        echo "Finished. You can unplug the drive."
    else
        echo "The drive was NOT finished. It is unmounted: you can run this again, or unplug it." >&2
    fi
}

if [ -z "$FOLDER" ]; then
    udisksctl mount -b "$DEVICE" >/dev/null || fail "The drive could not be mounted. Nothing was changed."
    trap finish EXIT
    FOLDER="$(lsblk -nro MOUNTPOINT "$DEVICE" | head -n 1)"
    FOLDER="$(printf '%b' "$FOLDER")"                # -r writes a space as \x20
else
    trap finish EXIT
fi
[ -n "$FOLDER" ] && [ -d "$FOLDER" ] || fail "The drive's folder was not found."
echo "Mounted at $FOLDER"
[ -w "$FOLDER" ] || fail "The drive can't be written to. Check for a lock switch on it."
if [ -e "$FOLDER/shelfmark-backup" ] && [ ! -e "$FOLDER/ShelfMark-program" ]; then
    fail "This drive holds ShelfMark backups (shelfmark-backup). Use another one for a portable ShelfMark."
fi
if [ -e "$FOLDER/ShelfMark-data" ]; then
    echo "It has a ShelfMark catalogue: that stays as it is, and only the program is updated."
fi
echo

"$REPO/scripts/make-drive.sh" "$FOLDER"
echo
DONE=yes
