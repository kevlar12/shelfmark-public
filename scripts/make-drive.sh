#!/usr/bin/env bash
# Prepare a USB drive for portable ShelfMark, update the program on one, or build a drive kit.
#
#   scripts/make-drive.sh /media/<user>/<DRIVE>     write to a drive (or update one)
#                                                   (scripts/portable-drive.sh also finds, mounts and unmounts it)
#   scripts/make-drive.sh --kit                     build dist/ShelfMark-drive-kit-v<version>.zip
#
# A drive (or the kit, once copied onto one) holds:
#   Start ShelfMark (Mac).command / (Windows).bat / (Linux).sh, and READ ME FIRST.txt
#   ShelfMark-program/app    ShelfMark itself: the committed files of this repository (not tests)
#   ShelfMark-program/uv/... uv for each system, checked against the published checksums
#   ShelfMark-data/          the catalogue: made by ShelfMark on first start, never touched here
#
# The kit leaves out ShelfMark-data, so copying a newer kit over a drive can't replace a
# catalogue, and the Linux files, to keep it smaller. A drive for Mac and Windows: exFAT.

set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
UV_VERSION="${UV_VERSION:-$(uv --version | awk '{print $2}')}"
PROGRAM_DIR="ShelfMark-program"

if [ "${1:-}" = "--kit" ]; then
    MODE=kit
else
    MODE=drive
    DRIVE="${1:?usage: scripts/make-drive.sh <folder of the drive>   or   scripts/make-drive.sh --kit   (to find and mount the drive for you: scripts/portable-drive.sh)}"
    DRIVE="${DRIVE%/}"
    [ -d "$DRIVE" ] || { echo "No such folder: $DRIVE"; exit 1; }
fi

cd "$REPO"
VERSION="$(grep -m1 '^version = ' pyproject.toml | cut -d'"' -f2)"
if [ -n "$(git status --porcelain)" ]; then
    echo "Note: there are uncommitted changes. Only what is committed is used."
fi

if [ "$MODE" = kit ]; then
    STAGE="$(mktemp -d)"
    trap 'rm -rf "$STAGE"' EXIT
    TARGET="$STAGE/ShelfMark drive kit $VERSION"
    mkdir -p "$TARGET"
    SYSTEMS="mac-arm64 mac-x64 windows-x64 windows-arm64"
else
    TARGET="$DRIVE"
    SYSTEMS="mac-arm64 mac-x64 windows-x64 windows-arm64 linux-x64 linux-arm64"
fi
PROG="$TARGET/$PROGRAM_DIR"

echo "1/4 ShelfMark $VERSION ($(git rev-parse --abbrev-ref HEAD) $(git rev-parse --short HEAD))"
mkdir -p "$PROG"
rm -rf "$PROG/app.new"
mkdir -p "$PROG/app.new"
git archive HEAD pyproject.toml uv.lock README.md LICENSE src | tar -x -C "$PROG/app.new"
# The exact Python version, not just "3.12": uv would otherwise run Python through a
# version-less link folder, and Windows Firewall's "Allow" (given for the real folder)
# would not match the program that listens, so phones could not connect.
PYTHON_VERSION="$(uv python list 3.12 --only-downloads --output-format json | python3 -c '
import json, sys
found = [p["version"] for p in json.load(sys.stdin) if p.get("implementation") == "cpython"]
print(found[0] if found else "3.12")')"
echo "$PYTHON_VERSION" > "$PROG/app.new/PYTHON"
echo "$VERSION $(git rev-parse --short HEAD) python-$PYTHON_VERSION $(date -u +%Y%m%dT%H%M%SZ)" > "$PROG/app.new/BUILD"
rm -rf "$PROG/app"
mv "$PROG/app.new" "$PROG/app"
echo "    Python $PYTHON_VERSION"

echo "2/4 uv $UV_VERSION"
asset_for() {
    case "$1" in
        mac-arm64) echo uv-aarch64-apple-darwin.tar.gz ;;
        mac-x64) echo uv-x86_64-apple-darwin.tar.gz ;;
        windows-x64) echo uv-x86_64-pc-windows-msvc.zip ;;
        windows-arm64) echo uv-aarch64-pc-windows-msvc.zip ;;
        linux-x64) echo uv-x86_64-unknown-linux-gnu.tar.gz ;;
        linux-arm64) echo uv-aarch64-unknown-linux-gnu.tar.gz ;;
    esac
}
fetch() {                      # fetch <system>: download, check, and place uv unless identical
    local name="$1" asset tmp file
    asset="$(asset_for "$name")"
    local url="https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$asset"
    tmp="$(mktemp -d)"
    curl -fsSL -o "$tmp/$asset" "$url"
    curl -fsSL -o "$tmp/$asset.sha256" "$url.sha256"
    (cd "$tmp" && sha256sum --quiet -c "$asset.sha256")
    mkdir -p "$tmp/out"
    case "$asset" in
        *.zip) python3 -c 'import sys, zipfile; open(sys.argv[2] + "/uv.exe", "wb").write(zipfile.ZipFile(sys.argv[1]).read("uv.exe"))' "$tmp/$asset" "$tmp/out" ;;
        *) tar -xzf "$tmp/$asset" -C "$tmp/out" --strip-components=1 --wildcards '*/uv' ;;
    esac
    file="$(ls "$tmp/out")"
    if cmp -s "$tmp/out/$file" "$PROG/uv/$name/$file"; then
        echo "    $name: checked, already there"      # USB sticks are slow to write: skip it
    else
        rm -rf "$PROG/uv/$name"
        mkdir -p "$PROG/uv/$name"
        cp "$tmp/out/$file" "$PROG/uv/$name/$file"
        chmod +x "$PROG/uv/$name/$file" 2>/dev/null || true
        echo "    $name: checked, copied"
    fi
    rm -rf "$tmp"
}
for system in $SYSTEMS; do fetch "$system"; done

echo "3/4 Launchers and read-me"
cp "portable/Start ShelfMark (Mac).command" "$TARGET/"
chmod +x "$TARGET/Start ShelfMark (Mac).command" 2>/dev/null || true
sed 's/$/\r/' "portable/Start ShelfMark (Windows).bat" > "$TARGET/Start ShelfMark (Windows).bat"   # Windows line endings
sed 's/$/\r/' "portable/READ ME FIRST.txt" > "$TARGET/READ ME FIRST.txt"
if [ "$MODE" = drive ]; then
    cp "portable/Start ShelfMark (Linux).sh" "$TARGET/"
    chmod +x "$TARGET/Start ShelfMark (Linux).sh" 2>/dev/null || true
fi

if [ "$MODE" = kit ]; then
    echo "4/4 Zip"
    mkdir -p "$REPO/dist"
    OUT="$REPO/dist/ShelfMark-drive-kit-v$VERSION.zip"
    # Python's zipfile, so the Mac launcher and the uv programs keep their "runnable" mark.
    python3 - "$STAGE" "$OUT" <<'PY'
import os, sys, zipfile
stage, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for root, dirs, files in os.walk(stage):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            arcname = os.path.relpath(path, stage)
            info = zipfile.ZipInfo.from_file(path, arcname)
            runnable = name.endswith(".command") or name == "uv"
            info.external_attr = ((0o755 if runnable else 0o644) | 0o100000) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as f:
                z.writestr(info, f.read(), compresslevel=9)
PY
    (cd "$REPO/dist" && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256")
    echo "Done: $OUT ($(du -h "$OUT" | cut -f1)), with its checksum in $(basename "$OUT").sha256"
else
    echo "4/4 Catalogue folder"
    if [ -e "$DRIVE/.shelfmark" ]; then
        rm -rf "$DRIVE/.shelfmark"                    # the program's old, hidden folder
        echo "    Removed the old hidden program folder (.shelfmark)."
    fi
    if [ -e "$DRIVE/ShelfMark-data" ]; then
        echo "    ShelfMark-data is already there: left as it is."
    else
        mkdir -p "$DRIVE/ShelfMark-data"
        echo "    ShelfMark-data: made (empty)."
    fi
    sync
    echo "Done. The drive is ready: $DRIVE"
fi
