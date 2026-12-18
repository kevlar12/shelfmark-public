# Decisions and open questions

A short log of design choices. Newest at the bottom.
Each entry says what was decided and why.

## Decided

### D1 – Physical books only, desktop capture (2026-12-18)
v1 covers physical books. Photos are taken with a phone or camera, then copied to an inbox folder on the desktop.
Processing runs from the command line.
*Why:* this is the simplest workflow that works. A mobile upload page can come later.

### D2 – The copy is the main record (2026-12-18)
The model is Work → Edition → Copy. Personal data and photos belong to the copy.
*Why:* an ISBN names an edition, not my book. Some books have no ISBN. I may own duplicates.

### D3 – Series in v1, in two kinds (2026-12-18)
Narrative series attach to works. Publisher series attach to editions.
*Why:* Malazan order holds in every edition. SF Masterworks membership depends on the edition.

### D4 – Free sources first, with full provenance (2026-12-18)
Lookup order: Open Library → Google Books → ISBNdb (optional, paid) → manual.
All responses are stored raw. Each field records its source.
*Why:* no running cost, and every value can be traced and re-checked.

### D5 – SQLite and plain files (2026-12-18)
One SQLite file plus a folder of JPEGs. Data lives outside the repository.
*Why:* easy to back up, inspect and move. No server needed.

### D6 – Private repository (2026-12-18)
The GitHub repository stays private for now. No licence until it goes public.

### D7 – Core as a library (2026-12-18)
All logic sits in `core/`, with no interface code.
*Why:* the choice of browsing interface is still open (see Q1).

### D8 – Standalone Docker project on the home server (2026-12-18)
The repository is started on the desktop, then developed and run on the home server.
It is a self-contained Docker Compose project with its own data folder.
It is **not** part of the homelab setup: no shared install, healthcheck, status or backup scripts, and no shared folders with the media library.
Photos are still taken on a phone or camera and copied over. Processing now runs on the server (this updates D1).
*Why:* a personal project, kept separate. The container keeps it apart from everything else on the machine.
Closes the old question on where the data lives.

### D9 – On-demand backups to a USB drive (2026-12-18)
No scheduled backups. A script, run by hand, copies the catalogue to a USB drive:
first a safe snapshot of the database, then the photos and snapshots with `rsync`.
*Why:* the data is not on the media drive, so the nightly mirror does not cover it. A manual step after a cataloguing session is enough.

### D10 – Python tooling and migrations (2026-12-18)
Python 3.12 with `uv`. Libraries: `typer`, `httpx`, `pillow`, `zxing-cpp`; `pytest` for tests.
The schema ships inside the package as numbered migrations (`src/shelfmark/migrations/0001_initial.sql`, …).
The applied version is kept in SQLite's `user_version`.
*Why:* `shelfmark init` can create or upgrade any database, on the host or in Docker, with no extra files.

## Open questions

### Q1 – Browsing and editing interface
- **A.** CLI + Datasette: lean, read-mostly browsing; edits through the CLI.
- **B.** Custom web app (for example FastAPI) in Docker on the home server.
- **C.** Start with A, move to B if needed.

Decide at M7, after real use of the CLI.

### Q2 – Grouping photos into books
Default proposal: capture-time order in front/back/spine triplets, checked by the barcode in the back photo.
Alternative: one sub-folder per book.
Test both during the M2 pilot.

### Q3 – Copy code format
`B000123` (sequential), or something else? Should I print labels for inside the books?

### Q4 – Image handling
Keep full-size originals only, or also make resized copies and thumbnails? Strip EXIF location data?

### Q6 – Raw JSON in the database or on disk
Start in the database. Revisit if the file grows too large.

### Q8 – Backup details
How many dated database snapshots to keep on the USB drive?
Should deleted photos also be deleted on the drive? The draft script never deletes on the drive.
