#!/bin/bash
# Start ShelfMark from this drive, on Linux. Python and packages are kept in ~/.cache/shelfmark.
cd "$(dirname "$0")" || exit 1
DRIVE="$(pwd)"
APP="$DRIVE/ShelfMark-program/app"
HERE="${XDG_CACHE_HOME:-$HOME/.cache}/shelfmark"
case "$(uname -m)" in aarch64|arm64) ARCH=linux-arm64 ;; *) ARCH=linux-x64 ;; esac

mkdir -p "$HERE"
cmp -s "$DRIVE/ShelfMark-program/uv/$ARCH/uv" "$HERE/uv" || cp "$DRIVE/ShelfMark-program/uv/$ARCH/uv" "$HERE/uv"
chmod +x "$HERE/uv"

export UV_CACHE_DIR="$HERE/cache" UV_PYTHON_INSTALL_DIR="$HERE/python" UV_PROJECT_ENVIRONMENT="$HERE/env"
export UV_PYTHON_PREFERENCE=only-managed UV_LINK_MODE=copy

echo "ShelfMark is starting..."
if [ "$(cat "$HERE/build" 2>/dev/null)" != "$(cat "$APP/BUILD")" ]; then
    echo "Getting ShelfMark ready on this computer. The first time this needs internet and takes a minute or two."
    rm -rf "$HERE/env"
fi
PYTHON_VERSION="$(cat "$APP/PYTHON" 2>/dev/null || echo 3.12)"     # exact version: see make-drive.sh
if ! "$HERE/uv" sync --quiet --frozen --no-dev --no-editable --project "$APP" --python "$PYTHON_VERSION"; then
    echo "ShelfMark could not get ready. Check this computer is connected to the internet, then try again."
    exit 1
fi
cp "$APP/BUILD" "$HERE/build"

"$HERE/uv" run --quiet --frozen --no-sync --project "$APP" shelfmark portable --data-dir "$DRIVE/ShelfMark-data" "$@"
