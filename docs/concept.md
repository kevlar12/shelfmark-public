# Concept

## 1. Goal

A catalogue of my physical books that takes as little effort per book as possible.
The time should go into cataloguing, not into the tool.

The catalogue should be:

- **complete** – every copy I own has a record and photos;
- **accurate** – edition details match the book in my hands;
- **traceable** – I can see where every value came from;
- **durable** – plain files (SQLite and JPEG) that I can back up and read without the app.

## 2. Adding a book

```
open the web page ──► add photos ──► ISBN? ──► pre-fill ──► review ──► save
                                       │
                                       ├─ read from the barcode close-up
                                       ├─ or typed
                                       └─ or none (old books)
```

1. **Open** shelfmark in a browser, on the phone or the desktop, over Tailscale.
2. **Add photos.** Front and back are required.
   Spine, imprint page and a barcode close-up are optional.
   On the phone, each slot opens the camera or the gallery.
   On the desktop, each slot takes a file (for example from a better camera).
3. **ISBN.** Read from the barcode close-up if there is one. Otherwise typed, or left blank.
4. **Pre-fill.** If there is an ISBN, look it up: Open Library first, then Google Books.
5. **Review.** Correct and complete the form: edition, condition, location, where I bought it, series.
6. **Save.**

## 3. What the catalogue records

- **Work** – the book itself, across editions (author, original title and language).
- **Edition** – one published form (ISBN, publisher, year, format, translator).
- **Copy** – my physical book (condition, where and when I got it, location, photos).
- **Series** – narrative series (Malazan) and publisher series (SF Masterworks).
- **Provenance** – raw lookup responses, and the source of each field.

Details are in `data-model.md`.

## 4. Design rules

- **Manual first.** Every field can be typed. Automation only fills fields, and only where it is cheap and reliable.
- **The copy is the record.** Personal data and photos belong to the copy, not the ISBN.
- **Keep the evidence.** Store lookup responses raw. Typed values win over looked-up values.
- **Lightweight.** Few dependencies, no front-end build, one container.

## 5. Architecture

```
src/shelfmark/
├── config.py        # where the data lives
├── cli.py           # init and info commands
├── core/
│   ├── db.py        # connection and migrations
│   ├── isbn.py      # ISBN checks, add-on prices
│   ├── barcode.py   # read a barcode from a photo
│   ├── lookup.py    # Open Library, Google Books           (step 3)
│   └── catalogue.py # save and load books                  (step 2)
├── migrations/      # numbered SQL files
└── web/             # Flask app and HTML templates         (step 4)
```

Stack: Python 3.12 with `uv`; SQLite; Flask, served by `waitress`; Pillow and `zxing-cpp` for photos and barcodes; `httpx` for lookups.

### Deployment

A standalone Docker Compose project on the home server. It shares nothing with other services there.

- `web` – the web page, on port 8095, restarted automatically with the server.
- `shelfmark` – one-off commands (`init`, `info`, `lookup`), run with `docker compose run --rm`.

The web page is reached over Tailscale. There is no login (decision D16).
Updates: `git pull && docker compose build && docker compose up -d web`.

### Data location

```
<data_dir>/
├── shelfmark.db
├── images/<copy_code>/{front,back,spine,imprint,barcode}.jpg
├── cache/
└── snapshots/       # safe copies of the database, made before each backup
```

The database is only opened on the server, on a local disk. WAL mode is on.

### Backup

Manual, to a USB drive: `scripts/backup-usb.sh <mount-point>`.
It checks the drive is mounted, snapshots the database safely, then copies photos and snapshots with `rsync`.
Nothing is ever deleted on the drive.

## 6. Roadmap

| Step | Outcome |
|---|---|
| 1 Cleanup ✓ | Scanner machinery removed; docs match the new plan. |
| 2 Data layer ✓ | Barcode photo type; save and load a book. |
| 3 Lookup ✓ | Open Library, then Google Books; raw responses kept. |
| 4 Web form ✓ | Add, list, view and edit books. |
| 5 Run ✓ | Web service in Docker; first real books catalogued. |
| Later | Series pages, search, data-quality report, export. |

## 7. Lessons from the barcode pilot

The first plan read ISBNs from full photos of back covers, in batches.
On 13 real books it read 7 of the 12 that had an ISBN; the rest were blurred or small.
Telling "blurred barcode" from "no barcode" automatically proved unreliable: it raised false alarms on 8 of 13 front covers.
A close-up photo of the barcode solves the problem more simply. See decisions D11 and D12.
