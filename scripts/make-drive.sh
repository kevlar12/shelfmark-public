#!/usr/bin/env bash
# Prepare a USB drive for portable ShelfMark, or update the program on one.
#
#   scripts/make-drive.sh /media/<user>/<DRIVE>
#
# Puts on the drive:
#   Start ShelfMark (Mac).command / (Windows).bat / (Linux).sh, and READ ME FIRST.txt
#   .shelfmark/app     ShelfMark itself: the committed files of this repository (not tests)
#   .shelfmark/uv/...  uv for Mac, Windows and Linux, checked against the published checksums
#   ShelfMark-data/    an empty catalogue folder, only if there isn't one: existing data is never touched
#
# Run it again after changes to update the program; each computer then rebuilds on its next start.
# A drive used on both Mac and Windows should be formatted exFAT.

set -euo pipefail

DRIVE="${1:?usage: scripts/make-drive.sh <folder of the drive>}"
DRIVE="${DRIVE%/}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
UV_VERSION="${UV_VERSION:-$(uv --version | awk '{print $2}')}"
PROG="$DRIVE/.shelfmark"

[ -d "$DRIVE" ] || { echo "No such folder: $DRIVE"; exit 1; }
cd "$REPO"
if [ -n "$(git status --porcelain)" ]; then
    echo "Note: there are uncommitted changes. Only what is committed goes on the drive."
fi

echo "1/4 ShelfMark ($(git rev-parse --abbrev-ref HEAD) $(git rev-parse --short HEAD))"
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
echo "$(git rev-parse --short HEAD) python-$PYTHON_VERSION $(date -u +%Y%m%dT%H%M%SZ)" > "$PROG/app.new/BUILD"
rm -rf "$PROG/app"
mv "$PROG/app.new" "$PROG/app"
echo "    Python $(cat "$PROG/app/PYTHON")"

echo "2/4 uv $UV_VERSION for Mac, Windows and Linux"
fetch() {                      # fetch <folder name> <release file>
    local name="$1" asset="$2" tmp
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
    local file; file="$(ls "$tmp/out")"
    if cmp -s "$tmp/out/$file" "$PROG/uv/$name/$file"; then
        echo "    $name: checked, already on the drive"      # USB sticks are slow to write: skip it
    else
        rm -rf "$PROG/uv/$name"
        mkdir -p "$PROG/uv/$name"
        cp "$tmp/out/$file" "$PROG/uv/$name/$file"
        chmod +x "$PROG/uv/$name/$file" 2>/dev/null || true
        echo "    $name: checked, copied"
    fi
    rm -rf "$tmp"
}
fetch mac-arm64     uv-aarch64-apple-darwin.tar.gz
fetch mac-x64       uv-x86_64-apple-darwin.tar.gz
fetch windows-x64   uv-x86_64-pc-windows-msvc.zip
fetch windows-arm64 uv-aarch64-pc-windows-msvc.zip
fetch linux-x64     uv-x86_64-unknown-linux-gnu.tar.gz
fetch linux-arm64   uv-aarch64-unknown-linux-gnu.tar.gz

echo "3/4 Launchers and read-me"
cp "portable/Start ShelfMark (Mac).command" "portable/Start ShelfMark (Linux).sh" "$DRIVE/"
chmod +x "$DRIVE/Start ShelfMark (Mac).command" "$DRIVE/Start ShelfMark (Linux).sh" 2>/dev/null || true
sed 's/$/\r/' "portable/Start ShelfMark (Windows).bat" > "$DRIVE/Start ShelfMark (Windows).bat"   # Windows line endings
sed 's/$/\r/' "portable/READ ME FIRST.txt" > "$DRIVE/READ ME FIRST.txt"

echo "4/4 Catalogue folder"
if [ -e "$DRIVE/ShelfMark-data" ]; then
    echo "    ShelfMark-data is already there: left as it is."
else
    mkdir -p "$DRIVE/ShelfMark-data"
    echo "    ShelfMark-data: made (empty)."
fi
sync
echo "Done. The drive is ready: $DRIVE"
