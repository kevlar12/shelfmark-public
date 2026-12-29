#!/usr/bin/env bash
# Install ShelfMark on a Linux computer with Docker, change its settings, or update it.
#
#   scripts/install.sh
#
# Asks a few questions, writes .env from .env.example, makes the data folder, builds and
# starts the container, checks it answers, and says where to open it. Optionally prepares
# a portable USB drive at the end.
#
# Safe to run again: it offers to keep your settings, never touches an existing catalogue,
# and keeps a copy of .env before changing it. After 'git pull', running it again (keeping
# your settings) is how to update.

set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
ME="${USER:-$(id -un)}"

say()  { printf '%s\n' "$*"; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }
ask() {                      # ask <question> [default]  -> the answer (or the default)
    local reply
    read -r -p "$1${2:+ [$2]}: " reply || true
    printf '%s' "${reply:-${2:-}}"
}
ask_secret() {               # like ask, without showing what is typed
    local reply
    read -r -s -p "$1: " reply || true
    printf '\n' >&2
    printf '%s' "$reply"
}
yes_no() {                   # yes_no <question> <Y|N default>
    local reply
    read -r -p "$1 [$( [ "$2" = Y ] && echo Y/n || echo y/N )]: " reply || true
    reply="${reply:-$2}"
    [[ "$reply" =~ ^[Yy] ]]
}
setting() {                  # setting <KEY> [default]: its value in .env, or the default
    local value=""
    [ -f .env ] && value="$(sed -n "s/^$1=//p" .env | tail -1)"
    printf '%s' "${value:-${2:-}}"
}

lan_addresses() {            # this computer's own IPv4 addresses, without Docker's, VMs' and Tailscale's
    ip -4 -o addr show scope global 2>/dev/null \
        | awk '$2 !~ /^(docker|br-|veth|virbr|tailscale)/ { sub("/.*", "", $4); print $4 }' || true
}

say "ShelfMark: installation"
say "======================="
say

# ---------------------------------------------------------------- 1. what is needed

say "1/5 Checking this computer"
[ "$(uname -s)" = Linux ] || fail "This script is for Linux. On a Mac or Windows, use the portable version (see docs/install.md)."
command -v docker >/dev/null || fail "Docker is not installed. See https://docs.docker.com/engine/install/ and run this again."
docker compose version >/dev/null 2>&1 || fail "Docker Compose is missing. Install the docker-compose-plugin package and run this again."
if ! docker info >/dev/null 2>&1; then
    fail "Docker is installed but you can't use it yet. Usually this fixes it:
    sudo usermod -aG docker \"\$USER\"
then log out and back in (or restart), and run this again."
fi
[ -f .env.example ] || fail "Run this from the ShelfMark folder (where .env.example is)."
say "    Docker: ok"

# ---------------------------------------------------------------- 2. settings

say
say "2/5 Settings"
keep=no
if [ -f .env ]; then
    say "    Settings already exist (.env)."
    if yes_no "    Keep them as they are" Y; then keep=yes; fi
fi

new_password=no
if [ "$keep" = no ]; then
    say "    Press Enter to accept the suggestion in [brackets]."
    data_dir="$(ask "    Where should the catalogue and photos be kept" "$(setting DATA_DIR "$HOME/shelfmark-data")")"
    data_dir="${data_dir/#\~/$HOME}"
    case "$data_dir" in /*) ;; *) data_dir="$REPO/$data_dir" ;; esac
    case "$data_dir" in *[[:space:]]*) fail "Please choose a folder whose path has no spaces (the backup scripts read .env as shell settings)." ;; esac

    port="$(ask "    Port for the web page" "$(setting SHELFMARK_PORT 8095)")"
    [[ "$port" =~ ^[0-9]+$ ]] && [ "$port" -ge 1024 ] && [ "$port" -le 65535 ] || fail "The port must be a number from 1024 to 65535."

    say "    Who should be able to open it? Keep it to devices you trust."
    say "      1  only this computer"
    say "      2  devices on your home network, and on Tailscale if you use it"
    tailscale_ip="$(command -v tailscale >/dev/null && tailscale ip -4 2>/dev/null | head -1 || true)"
    [ -n "$tailscale_ip" ] && say "      3  only devices on your Tailscale network ($tailscale_ip)"
    choice="$(ask "    Choose" 2)"
    case "$choice" in
        1) bind=127.0.0.1 ;;
        2) bind=0.0.0.0 ;;
        3) [ -n "$tailscale_ip" ] || fail "Tailscale isn't running here."; bind="$tailscale_ip" ;;
        *) fail "Please choose 1, 2 or 3." ;;
    esac

    if [ -f "$data_dir/login.json" ]; then
        say "    An admin password is set: making changes needs it."
        if yes_no "    Choose a new one (for example if you forgot it)" N; then new_password=yes; fi
    else
        say "    With an admin password, anyone who can open ShelfMark can browse your books, but only"
        say "    you can change them. Without one, they can change them too."
        if yes_no "    Set an admin password (you choose it in step 4)" Y; then new_password=yes; fi
    fi

    say "    Wikidata and Wikipedia (author bios, book summaries) only answer apps that give an"
    say "    email address. Yours is sent only to the services ShelfMark asks. Leave empty to skip."
    contact="$(ask "    Your email address" "$(setting SHELFMARK_CONTACT)")"

    say "    A Google Books API key is optional: without one Google sometimes says \"too many requests\"."
    if [ -n "$(setting GOOGLE_BOOKS_API_KEY)" ] && yes_no "    Keep the Google Books key you have" Y; then
        google_key="$(setting GOOGLE_BOOKS_API_KEY)"
    else
        google_key="$(ask_secret "    Google Books API key (Enter for none)")"
    fi

    if [ -f .env ]; then
        backup=".env.before-$(date +%Y%m%d-%H%M%S)"
        cp .env "$backup"
        chmod 600 "$backup"
        say "    Your previous settings are kept in $backup."
    fi
    # .env.example, with these values filled in (comments and other settings kept).
    DATA_DIR="$data_dir" UID_="$(id -u)" GID_="$(id -g)" SHELFMARK_PORT="$port" SHELFMARK_BIND="$bind" \
    SHELFMARK_CONTACT="$contact" GOOGLE_BOOKS_API_KEY="$google_key" \
    awk -F= '
        BEGIN {
            v["DATA_DIR"] = ENVIRON["DATA_DIR"]; v["UID"] = ENVIRON["UID_"]; v["GID"] = ENVIRON["GID_"]
            v["SHELFMARK_PORT"] = ENVIRON["SHELFMARK_PORT"]; v["SHELFMARK_BIND"] = ENVIRON["SHELFMARK_BIND"]
            v["SHELFMARK_CONTACT"] = ENVIRON["SHELFMARK_CONTACT"]
            v["GOOGLE_BOOKS_API_KEY"] = ENVIRON["GOOGLE_BOOKS_API_KEY"]
        }
        /^[A-Z_]+=/ && ($1 in v) { print $1 "=" v[$1]; next }
        { print }
    ' .env.example > .env.new
    if [ -f .env ]; then                 # settings the questions don't cover stay as they were
        for key in SHELFMARK_NLS SHELFMARK_PORBASE BACKUP_USB_UUID; do
            old="$(setting "$key")"
            [ -n "$old" ] && KEY="$key" VALUE="$old" awk -F= '$1 == ENVIRON["KEY"] { print $1 "=" ENVIRON["VALUE"]; next } { print }' \
                .env.new > .env.tmp && mv .env.tmp .env.new
        done
    fi
    mv .env.new .env
    chmod 600 .env                       # it may hold your key and your email
    say "    Saved in .env (only you can read it). Edit it later, or run this again."
fi

data_dir="$(setting DATA_DIR)"
port="$(setting SHELFMARK_PORT)"
bind="$(setting SHELFMARK_BIND)"
[ -n "$data_dir" ] && [ -n "$port" ] || fail ".env is missing DATA_DIR or SHELFMARK_PORT. Run this again and choose not to keep it."

# ---------------------------------------------------------------- 3. the data folder

say
say "3/5 Catalogue folder"
if [ -f "$data_dir/shelfmark.db" ]; then
    say "    $data_dir already has a catalogue: it is kept as it is."
else
    mkdir -p "$data_dir"
    say "    $data_dir is ready (a new, empty catalogue)."
fi
[ -w "$data_dir" ] || fail "You can't write to $data_dir. Choose a folder you own."

# ---------------------------------------------------------------- 4. build and start

say
say "4/5 Building and starting ShelfMark (the first time takes a few minutes)"
docker compose build --quiet
if [ "$new_password" = yes ]; then           # before it starts, so it is never open without it
    tty=(); [ -t 0 ] || tty=(-T)
    docker compose run --rm "${tty[@]}" shelfmark set-password \
        || fail "The password was not set. Run this again, or answer n to the password question."
fi
docker compose up -d web
check_host="$bind"
[ "$check_host" = 0.0.0.0 ] && check_host=127.0.0.1
answered=no
for _ in $(seq 1 60); do
    if curl -fsS -o /dev/null "http://$check_host:$port/" 2>/dev/null; then answered=yes; break; fi
    sleep 1
done
[ "$answered" = yes ] || fail "ShelfMark started but doesn't answer yet. See what it says with:
    docker compose logs web"
say "    ShelfMark is running, and starts again by itself after a restart."

# ---------------------------------------------------------------- 5. where to open it

say
say "5/5 Open ShelfMark"
case "$bind" in
    127.0.0.1) say "    On this computer:   http://localhost:$port" ;;
    0.0.0.0)
        say "    On this computer:   http://localhost:$port"
        lan="$(lan_addresses)"
        for address in $lan; do say "    On your network:    http://$address:$port"; done
        [ "$(printf '%s' "$lan" | grep -c .)" -gt 1 ] && say "    (This computer is on more than one network: if one address doesn't open, try the next.)"
        ts="$(command -v tailscale >/dev/null && tailscale ip -4 2>/dev/null | head -1 || true)"
        [ -n "$ts" ] && say "    On Tailscale:       http://$ts:$port"
        ;;
    *) say "    On Tailscale:       http://$bind:$port" ;;
esac
say
say "    Back up the catalogue now and then: scripts/backup-usb.sh /media/$ME/<drive>"
say "    Or every night to Dropbox, encrypted: scripts/cloud-backup.py setup (see docs/install.md)"
if [ -f "$data_dir/login.json" ]; then
    say "    If you forget the admin password: docker compose run --rm shelfmark set-password"
else
    say "    To let only you make changes: docker compose run --rm shelfmark set-password"
fi
say "    To update later: git pull, then run this script again and keep your settings."

say
if yes_no "Prepare a portable USB drive too (for cataloguing from a laptop)" N; then
    if ! command -v uv >/dev/null; then
        say "Preparing a drive needs uv (https://docs.astral.sh/uv/). Install it, plug the drive in, then run:"
        say "    scripts/portable-drive.sh"
    elif command -v udisksctl >/dev/null; then       # finds, mounts and unmounts it
        ask "Plug the drive in, wait a few seconds, then press Enter" >/dev/null
        scripts/portable-drive.sh || say "The drive was not prepared. ShelfMark itself is installed. To try again: scripts/portable-drive.sh"
    else
        drive="$(ask "Folder of the USB drive (e.g. /media/$ME/MYDRIVE)")"
        [ -n "$drive" ] && scripts/make-drive.sh "$drive"
    fi
fi
say "Done."
