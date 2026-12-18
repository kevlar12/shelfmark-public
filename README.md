# shelfmark

A personal catalogue of the physical books I own.

I add books one at a time in a small web page, from my phone or desktop.
Each book gets photos (front, back, and optionally spine, imprint page and a barcode close-up).
If there is an ISBN, the details are looked up in open sources and pre-filled.
I check the form, fill in the rest, and save.
Everything goes into one SQLite file, with the photos next to it.

> **Status:** in use. See the roadmap in `docs/concept.md` for what comes next.

## Core ideas

- **Manual first.** Automation only where it is cheap and reliable.
- **The copy is the record.** An ISBN names an edition, not my book.
- **Keep the evidence.** Lookup responses are stored raw, and each field remembers its source.
- **Plain files.** SQLite and JPEG, easy to back up and read without the app.

## Documents

| File | What it covers |
|---|---|
| [docs/concept.md](docs/concept.md) | Goal, workflow, architecture, roadmap |
| [docs/data-model.md](docs/data-model.md) | Entities, relationships, provenance |
| [docs/decisions.md](docs/decisions.md) | Decisions made so far, and open questions |
| [src/shelfmark/migrations/](src/shelfmark/migrations/) | Database schema, as numbered migrations |
| [compose.yaml](compose.yaml), [Dockerfile](Dockerfile) | Container setup |
| [scripts/backup-usb.sh](scripts/backup-usb.sh) | On-demand backup to a USB drive |

## Running

On the home server, in Docker:

```sh
cp .env.example .env              # set DATA_DIR, UID, GID (and optionally a Google Books key)
docker compose build
docker compose up -d web          # the web page, on port 8095, restarts with the server
```

Then open `http://<server>:8095` on the phone or desktop, over Tailscale.

One-off commands:

```sh
docker compose run --rm shelfmark info
docker compose run --rm shelfmark lookup 9780356521633
```

After `git pull`: `docker compose build && docker compose up -d web`.

During development, directly on the host (stop the container first, or use another port):

```sh
uv run pytest
uv run shelfmark serve --host 0.0.0.0
```

Backup, after a cataloguing session:

```sh
scripts/backup-usb.sh /media/<user>/<DRIVE>
```

## Licence

Private repository. All rights reserved for now.
A licence will be chosen if the project goes public.
