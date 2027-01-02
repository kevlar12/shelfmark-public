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
- `shelfmark` – one-off commands (`init`, `info`, `lookup`, `set-password`), run with `docker compose run --rm`.

The web page is reached over Tailscale. Browsing is open; an optional admin password protects changes (decision D42).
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

Nightly, to Dropbox, encrypted: `scripts/cloud-backup.py` (optional; see docs/install.md and D40).

## 6. Roadmap

### Done

| Step | Outcome |
|---|---|
| 1 Cleanup ✓ | Scanner machinery removed; docs match the new plan. |
| 2 Data layer ✓ | Barcode photo type; save and load a book. |
| 3 Lookup ✓ | Open Library, then Google Books; raw responses kept. |
| 4 Web form ✓ | Add, list, view and edit books. |
| 5 Run ✓ | Web service in Docker; first real books catalogued. |
| 6 Catalogue tools ✓ | Search, sorting, series and authors pages, batch edit, box sets, export (CSV, JSON). |
| 7 More sources ✓ | National Library of Scotland and PORBASE over Z39.50; PORBASE first for Portuguese ISBNs; Look up again. |
| 8 People and works ✓ | Wikidata links for people (bios, other names) and for editions and works ("From Wikipedia", closed, may contain spoilers). |
| 9 Descriptions ✓ | Synopsis per work and language; About this edition; publisher blurbs harvested from stored lookups. |
| 10 Everyday use ✓ | Place › shelf, loans, read flag (also across copies of the same book), browsing between books, photo viewer, list searches, range selection. |
| 11 Public ✓ | Repository public under the MIT licence, with history rewritten to a private address and an account of how it was built. |

### Done since it went public

| Step | Outcome |
|---|---|
| 12 Z39.50 in Python ✓ | A small client for PORBASE and NLS, with ISO 5426 conversion; no more `yaz`. Same records as yaz-client, checked on real books. |
| 13 Portable version ✓ | Runs from a USB drive on Mac and Windows; phones join with a QR code and an access code; Stop saves a copy. Tested on both. |
| 14 Installer and user guide ✓ | `install.sh`, launchers and `make-drive.sh`; install and user guides with screenshots from the demo catalogue. |
| 15 Cloud backup ✓ | `scripts/cloud-backup.py` uploads the catalogue and photos to Dropbox every night, encrypted with rclone crypt. 30 daily and 12 monthly copies; a restore command; a warning in the library when it stops working. |
| 16 Sorting ✓ | Titles file without a leading article, by language; "Sort as" for exceptions, filled from PORBASE's markers. |
| 17 Recycle bin ✓ | Deleted books and box sets can be restored for 30 days, with everything they had. |
| 18 Wishlist ✓ | Books I want: which edition, links, shops and holds. "Got it" moves a book into the library. Box sets too. |
| 19 Everyday use, part 2 ✓ | Admin login, collectible flag, editions that share an ISBN, duplicates, light and dark, a menu on phones. |

### Later

ShelfMark does what I need, so it is parked after 0.4.0. If I pick it up again:

- **0.5.0: comics and data quality.** Comics that belong to several series at once: crossovers may need more
  than one story series, or reading-order lists; check the model before cataloguing DC. And a report of what
  is missing or inconsistent across the catalogue.
- **0.6.0: genres.** My own short list, with suggestions from Wikidata's genre property, then Open Library's subjects. Assigned per work, and per series for the gaps.

Not planned for a version:

- **Merging works** linked to the same Wikidata entry (Odisseia and The Odyssey become one work with two editions), and offering Wikidata's facts where they disagree.
- **Sharing.** A read-only snapshot page for family (no server, private details left out), or the server itself, where visitors can browse and only the admin can change things (D42).

## 7. Lessons from the barcode pilot

The first plan read ISBNs from full photos of back covers, in batches.
On 13 real books it read 7 of the 12 that had an ISBN; the rest were blurred or small.
Telling "blurred barcode" from "no barcode" automatically proved unreliable: it raised false alarms on 8 of 13 front covers.
A close-up photo of the barcode solves the problem more simply. See decisions D11 and D12.
