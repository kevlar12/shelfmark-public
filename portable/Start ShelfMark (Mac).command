#!/bin/bash
# Start ShelfMark from this drive: double-click this file in Finder.
#
# The catalogue stays on the drive (ShelfMark-data). Python and ShelfMark's packages
# are kept on this Mac, in ~/Library/Caches/ShelfMark: the drive's format can't hold
# them, and a USB drive would be slow. That folder can be deleted at any time; it is
# made again on the next start (which then needs internet).

cd "$(dirname "$0")" || exit 1
DRIVE="$(pwd)"
APP="$DRIVE/ShelfMark-program/app"
HERE="$HOME/Library/Caches/ShelfMark"
case "$(uname -m)" in arm64) ARCH=mac-arm64 ;; *) ARCH=mac-x64 ;; esac

mkdir -p "$HERE"
cmp -s "$DRIVE/ShelfMark-program/uv/$ARCH/uv" "$HERE/uv" || cp "$DRIVE/ShelfMark-program/uv/$ARCH/uv" "$HERE/uv"
chmod +x "$HERE/uv"
xattr -d com.apple.quarantine "$HERE/uv" 2>/dev/null

export UV_CACHE_DIR="$HERE/cache" UV_PYTHON_INSTALL_DIR="$HERE/python" UV_PROJECT_ENVIRONMENT="$HERE/env"
export UV_PYTHON_PREFERENCE=only-managed UV_LINK_MODE=copy

clear
echo "ShelfMark is starting..."
if [ "$(cat "$HERE/build" 2>/dev/null)" != "$(cat "$APP/BUILD")" ]; then
    echo "Getting ShelfMark ready on this Mac. The first time this needs internet and takes a minute or two."
    rm -rf "$HERE/env"
fi
PYTHON_VERSION="$(cat "$APP/PYTHON" 2>/dev/null || echo 3.12)"     # exact version: see make-drive.sh
if ! "$HERE/uv" sync --quiet --frozen --no-dev --no-editable --project "$APP" --python "$PYTHON_VERSION"; then
    echo
    echo "ShelfMark could not get ready. Check this Mac is connected to the internet, then try again."
    read -r -p "Press Enter to close."
    exit 1
fi
cp "$APP/BUILD" "$HERE/build"

"$HERE/uv" run --quiet --frozen --no-sync --project "$APP" shelfmark portable --data-dir "$DRIVE/ShelfMark-data"
echo
echo "You can close this window."
