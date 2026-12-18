# Concept

## 1. Goal

Build a catalogue of my physical books that is:

- **complete** – every copy I own has a record and photos;
- **accurate** – edition details match the book in my hands;
- **traceable** – I can see where every value came from;
- **durable** – plain files (SQLite and JPEG) that I can back up and read without the app.

## 2. Scope

### In scope for v1

- Physical books only.
- Photos of each copy: front, back, spine (plus optional extras).
- ISBN extraction from the barcode in the back photo.
- Metadata lookup by ISBN, with a fallback chain of sources.
- Manual entry for books with no ISBN or no match.
- Copy-level details: condition, acquisition, location, notes.
- **Series and collections**, of two kinds:
  - *narrative series* – books in one story (Malazan, the Cemetery of Forgotten Books);
  - *publisher series* – a publisher's collection (SF Masterworks, numbered or not).
- Data-quality reports: missing fields, invalid ISBNs, source disagreements.
- A command-line workflow, run on the home server in Docker.
- On-demand backups to a USB drive.

### Out of scope for v1 (possible later)

- Reading log and reading status.
- Wishlist and "gaps in a series" reports.
- Links to ebooks in Calibre.
- Mobile capture or upload page.
- Loans to friends.

### Not decided

- **How to browse and edit the catalogue.**
  Option A: CLI plus [Datasette](https://datasette.io/) for browsing.
  Option B: a custom web app (for example FastAPI).
  Either would run as a service in the same Compose project.
  The core is designed as a library so that either can sit on top. See `decisions.md`.

## 3. Workflow (v1)

```
phone/camera ──► inbox/ ──► shelfmark ingest ──► review ──► catalogue
                              │
                              ├─ group photos into books
                              ├─ decode barcode from back photo
                              ├─ look up ISBN (Open Library → Google Books → ISBNdb*)
                              └─ propose a record
                                                       * optional, needs a key
```

1. **Photograph.** For each book, take three photos in a fixed order: front, back, spine.
2. **Copy to inbox.** Copy the photos into shelfmark's `inbox/` folder on the server.
3. **Ingest.** Over SSH, run `docker compose run --rm shelfmark ingest`. For each book it:
   - groups the photos (see "Grouping" below);
   - reads the barcode from the back photo;
   - checks that it is a valid ISBN (978/979 prefix and check digit);
   - looks the ISBN up, stopping at the first good match;
   - stores every raw response;
   - proposes an edition record.
4. **Review.** I confirm or correct each proposal.
   New editions, works and contributors are created as needed.
5. **File.** Photos move to `images/<copy_id>/front.jpg` and so on.
   The originals are kept unchanged.

### Grouping photos into books

This is the trickiest part of the workflow. The proposed default:

- sort photos by capture time (EXIF);
- take them in triplets: front, back, spine;
- check that a barcode is found in the second photo of each triplet;
- flag any triplet that fails, for manual sorting.

Fallback: one sub-folder per book inside `inbox/`. Any number of photos, with names that hint at the view.

### Books without a usable barcode

- Old books (before about 1970) often have no ISBN.
- Some barcodes are retailer codes, not ISBNs.
- Some books print the ISBN only on the copyright page.

In these cases the ingest step asks me to type an ISBN or skip to manual entry.

## 4. Metadata sources

| Order | Source | Cost | Notes |
|---|---|---|---|
| 1 | Open Library | Free, no key | Separates works from editions. Has a Covers API. |
| 2 | Google Books | Free, daily quota | Often better for non-English editions. |
| 3 | ISBNdb | Paid | Optional. Use for a one-off bulk fill if gaps remain. |
| – | Manual | – | Always possible. Manual values win over API values. |

Rules:

- Cache every response. Never ask the same source for the same ISBN twice, unless I ask for a refresh.
- Be polite: set a clear User-Agent and keep to a low request rate.
- Do not merge sources silently. When two sources disagree, record both and pick one with a stated rule.

## 5. Architecture

```
shelfmark/
├── core/          # no user interface code here
│   ├── db         # connection, migrations, queries
│   ├── images     # EXIF, grouping, filing, checksums
│   ├── barcode    # decode and validate ISBNs
│   ├── sources/   # one module per metadata source
│   ├── ingest     # the pipeline that ties it together
│   └── quality    # data-quality checks and reports
├── migrations/    # numbered SQL files: 0001_initial.sql, …
├── cli            # command-line interface (v1)
└── (web/)         # later, if chosen
```

Stack (see decision D10):

- Python 3.12, managed with `uv`.
- SQLite through the standard library, with simple numbered SQL migrations.
- `zxing-cpp` for barcode decoding (pip wheel, no system library needed).
- `Pillow` for EXIF and images.
- `httpx` for API calls.
- `Typer` for the CLI.
- `pytest` for tests, with a small set of sample photos.

### Deployment

shelfmark is a standalone Docker Compose project on the home server.
It shares nothing with other services on that machine: no scripts, no folders, no networks.

- **Development:** the repository is started on the desktop, then cloned to the server. Work continues there.
- **One image, two uses:**
  - `docker compose run --rm shelfmark <command>` for one-off commands (init, ingest, quality). It is interactive, so review prompts work over SSH.
  - During development, `uv run shelfmark <command>` on the host does the same, against the same data folder.
  - A long-running browsing service, added later (see Q1).
- **Updates:** `git pull && docker compose build shelfmark`. No image registry.
- **User:** the container runs with my user and group ids, so files on the host are owned by me.

### Data location

The data lives outside the repository and outside the container.
The host path is set in `.env` and mounted at `/data`:

```
<data_dir>/
├── shelfmark.db
├── images/<copy_code>/{front,back,spine}.jpg
├── inbox/
├── cache/            # raw API responses, if not kept only in the DB
└── snapshots/        # safe copies of the database, made before each backup
```

Rules for SQLite:

- The database is only opened on the server, on a local disk. Never over a network share.
- WAL mode is on, so a browsing service can read while ingest writes.
- Any browsing service opens the database read-only.

### Backup

Backups are manual and go to a USB drive (decision D9).
Run `scripts/backup-usb.sh <mount-point>` on the server after a cataloguing session. It:

1. checks that the target is a mounted drive, not an empty folder;
2. makes a database snapshot with SQLite's backup API (never a raw copy of a live file);
3. copies `images/`, `snapshots/`, `cache/` and `inbox/` to the drive with `rsync`.

Nothing is ever deleted on the drive. Old snapshots stay until I remove them.

## 6. Data quality

Checks to run on demand and before each release of the data:

- **Validity:** ISBN check digits; dates in range; known language codes.
- **Completeness:** every copy has front, back and spine photos; key edition fields are filled.
- **Consistency:** sources that disagree on title, publisher or year.
- **Uniqueness:** one edition per ISBN; no orphan images or works.
- **Traceability:** every edition field has a recorded source.

## 7. Roadmap

| Milestone | Outcome |
|---|---|
| M0 Concept | This document, data model, decisions. |
| M1 Skeleton | Package layout, config, migrations, `init` and `info` commands, Docker image builds, USB backup script, tests. |
| M2 Barcode pilot | Decode ISBNs from 20–30 real back photos. Measure the success rate. |
| M3 Lookup | Source chain with caching and raw storage. Measure hit rate per source on the pilot set. |
| M4 Ingest | Grouping, review prompts, filing of photos. First real books catalogued. |
| M5 Series | Narrative and publisher series, with ordering. |
| M6 Quality | Data-quality report command. |
| M7 Browse | Decide and build: Datasette or web app. |

The pilot set should be mixed on purpose:
English and Portuguese editions, SF Masterworks, an old book without an ISBN, and a book with a damaged barcode.
