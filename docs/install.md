# Installing ShelfMark

ShelfMark runs in one of two ways:

- **From a USB drive.** Plug it into a Mac or Windows laptop and double-click. Nothing is
  installed. Your phone connects over Wi-Fi.
- **On a home server.** A Linux computer that is always on, with Docker. You open
  ShelfMark from any of your devices, at home or (with Tailscale) away.

Pick one. You can move to the other later: the catalogue is the same.

## On a USB drive

You need an exFAT USB drive (it works on both Mac and Windows) with about 300 MB free,
plus room for your photos.

1. Download *ShelfMark-drive-kit* from the
   [Releases](https://github.com/kevlar12/shelfmark-public/releases) page.
2. Unzip it. Open the folder inside, select everything in it, and copy it onto the drive.
3. On the drive, double-click **Start ShelfMark (Mac)** or **Start ShelfMark (Windows)**.

A terminal window opens and stays open while ShelfMark runs. Leave it open.
Then your browser shows the start page.
The first time on each computer, ShelfMark needs internet and a minute or two to get ready.

**The first time, the computer may warn you.** This happens once per computer:

- Mac, "can't be opened" or "unidentified developer": right-click the file, choose Open,
  then Open again.
- Windows, "Windows protected your PC": choose More info, then Run anyway.
- "Allow" Python on the network (Mac or Windows): choose Allow. This lets your phone connect.

**To connect a phone:** put it on the same Wi-Fi as the laptop, point its camera at the
QR code on the start page, and tap the link. Each phone needs this once.

![The start page on the laptop, with the QR code for phones](screenshots/start.png)

**When you've finished:** on the laptop, press **Stop ShelfMark** on the start page and wait for
"ShelfMark has stopped". Then unplug the drive.

**To update:** download the newer kit and copy it onto the drive in the same way.
Choose "Replace" when asked. Your catalogue is never in the kit, so it is not touched.

**Backups:** your books and photos are in the `ShelfMark-data` folder on the drive.
Now and then, copy that folder somewhere else. ShelfMark also keeps the last ten copies
of the catalogue inside it, in `snapshots`, made each time it starts and stops.

## On a home server

You need a Linux computer with [Docker](https://docs.docker.com/engine/install/)
(including Compose) and git.

```sh
git clone https://github.com/kevlar12/shelfmark-public.git shelfmark
cd shelfmark
scripts/install.sh
```

The script asks a few questions. Press Enter to accept the suggestion in brackets.

- **Where to keep the catalogue.** A folder of your choice, with no spaces in its name.
- **Which port.** 8095 unless something else uses it.
- **Who can open it.** This computer, your home network, or only your
  [Tailscale](https://tailscale.com) devices.
- **An admin password** (optional). With one, anyone who can open ShelfMark can browse your books,
  notes and loans included, but only you can change anything. Without one, they can change things too.
- **Your email address** (optional). Wikidata and Wikipedia, used for author bios and book
  summaries, only answer apps that give one. It is sent only to those services.
- **A Google Books API key** (optional). Without one, Google sometimes says "too many
  requests" and the other sources are used.

Then it builds and starts ShelfMark and prints the addresses to open. ShelfMark starts again
by itself when the computer restarts. **To change a setting later,** for example to add your email or a Google key you skipped,
run `scripts/install.sh` again and answer **n** when it asks to keep your settings.
It asks the questions again, with your current answers as the suggestions, and restarts
ShelfMark. Your catalogue is not touched.

**The settings are saved in a file called `.env`, in the `shelfmark` folder.
<ins>Never share or commit that file</ins>, since it holds your email and key.**

**To update:**

```sh
cd shelfmark
git pull
scripts/install.sh        # keep your settings when asked
```

**The admin password:** to set one, or a new one if you forgot it, run this in the `shelfmark` folder:

```sh
docker compose run --rm shelfmark set-password
```

It works at once. It doesn't ask for the old password, your books are not touched, and every device
has to sign in again. `docker compose run --rm shelfmark remove-password` switches the login off.
The password is not in the backups: after restoring one to a new folder, set it again.

**Backups:** plug in a USB drive (a different one from any ShelfMark drive) and run:

```sh
ls /media/$USER                           # shows the drive's name
scripts/backup-usb.sh /media/$USER/<drive name>
```

If the drive isn't there, some systems put it under `/run/media/$USER` instead. If its name
has spaces, put the path in quotes: `"/media/$USER/My Drive"`.

The backup copies the catalogue and photos to `shelfmark-backup` on the drive, and never deletes
anything there.

**Nightly backup to Dropbox (optional):** everything is encrypted on the server first, so
Dropbox can't read it. A free account (2 GB) is enough for a few thousand photos.

1. If you use the server over SSH, connect like this, so the sign-in page can reach it:
   `ssh -L 53682:127.0.0.1:53682 <you>@<server>`
2. In the `shelfmark` folder, run `scripts/cloud-backup.py setup`. Open the link it shows, sign in
   to Dropbox and press **Allow**. Then choose a password for the encryption.
   **Keep that password somewhere safe**, such as a password manager. Without it the backup can't be opened.
3. Check that you can get everything back:
   `scripts/cloud-backup.py restore ~/shelfmark-restore-test`. Delete that folder afterwards.

It then runs every night at 04:10. If it stops working for three days, the library page says so.
`scripts/cloud-backup.py status` shows the copies there are, and `off` stops it. Your settings
file (`.env`), which has your email address, is never uploaded.

**If the server is lost:** install ShelfMark on the new one, run `scripts/cloud-backup.py setup` with
the same Dropbox account and password, then restore to a new folder. Run `scripts/install.sh` again
and give that folder as the place for the catalogue. Set the admin password again too: it isn't in the backup.

**A USB drive from your server:** to prepare a ShelfMark drive for someone else,
install [uv](https://docs.astral.sh/uv/), plug in an exFAT drive and run this in the `shelfmark` folder:

```sh
scripts/portable-drive.sh
```

It lists the USB sticks it finds and you type the number of the right one. Then it mounts the drive,
puts ShelfMark on it and unmounts it. Wait for "You can unplug the drive". It never formats a drive.
Run it again later to update the program on the drive. Their catalogue is not touched.

It only lists removable exFAT sticks. For any other drive, mount it yourself and run
`scripts/make-drive.sh <folder of the drive>`.

## If something goes wrong

- **The phone can't connect to the laptop.** Check both are on the same Wi-Fi. Turn off
  any VPN on the laptop, then stop and start ShelfMark again. Some guest or office networks
  block devices from seeing each other; a home network or a phone hotspot works.
- **"ShelfMark could not get ready".** The first start on each computer needs internet.
  Connect, then double-click again.
- **The server page doesn't open.** On the server, in the `shelfmark` folder,
  `docker compose ps` shows whether ShelfMark is running, and `docker compose logs web`
  shows why not.
- **Want to try it first?** `uv run shelfmark demo --data-dir /tmp/shelfmark-demo` makes a
  small demo catalogue (see the README).
