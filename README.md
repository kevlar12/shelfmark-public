# ShelfMark

A personal catalogue of the physical books I own.

I add books from my phone or desktop, in a small web page served from a home server.
Each book gets photos: front, back, and optionally spine, imprint page and a barcode close-up.
If there is an ISBN, the details are looked up in open sources and filled in for me.
I check the form, add what is missing, and save.
Everything goes into one SQLite file, with the photos next to it.

> **Status:** in daily use for a collection of a few hundred books, in English and Portuguese.

## What it does

- **Cataloguing.** Scan a barcode from a photo, look the ISBN up, check and save. Works on a phone.
- **A proper data model.** A *work* (the Odyssey) has *editions* (Lourenço's translation, Pope's),
  and I own *copies* of them. Authors, translators and illustrators are people, not text.
- **Several sources, in a sensible order.** PORBASE (Portugal's national catalogue) first for
  Portuguese ISBNs, then Open Library, Google Books and the National Library of Scotland.
  Each source only fills fields that are still empty.
- **Provenance.** Every lookup answer is stored as received, and every field remembers where
  its value came from: a source, or typed by hand.
- **People and works linked to Wikidata.** Short bios, other names (Homer = Homero),
  and a closed "From Wikipedia · may contain spoilers" section on book pages.
- **Synopsis and edition notes kept apart.** One synopsis per work and language;
  "About this edition" for what makes an edition distinct.
- **Series, box sets, places and shelves, loans, read and collectible flags.**
- **Duplicates.** One list of the books you own more than once.
- **Batch tools.** Edit many books at once, look them up again, find them on Wikipedia, export to CSV or JSON.

## Core ideas

- **Manual first.** Automation only where it is cheap and reliable.
- **The copy is the record.** An ISBN names an edition, not my book.
- **Keep the evidence.** Raw answers are kept, and nothing overwrites what I typed.
- **Plain files.** SQLite and JPEG, easy to back up and read without the app.

## Documents

| File | What it covers |
|---|---|
| [docs/install.md](docs/install.md) | Installing: on a USB drive or a home server; updates and backups |
| [docs/user-guide.md](docs/user-guide.md) | Using it: adding, finding, lending, series and sets, export |
| [docs/concept.md](docs/concept.md) | Goal, workflow, architecture, roadmap |
| [docs/data-model.md](docs/data-model.md) | Entities, relationships, provenance |
| [docs/decisions.md](docs/decisions.md) | Every design decision, and why |
| [src/shelfmark/migrations/](src/shelfmark/migrations/) | Database schema, as numbered migrations |
| [compose.yaml](compose.yaml), [Dockerfile](Dockerfile) | Container setup |
| [scripts/backup-usb.sh](scripts/backup-usb.sh) | On-demand backup to a USB drive |

## Running it

It runs in Docker on a home server. I reach it over Tailscale. With an admin password set,
anyone who can open it can browse, and only the admin can change things. Without one, anyone who
can open it can change things too. Either way, keep it to your own network, not the open internet.

The simplest way is `scripts/install.sh`, which asks a few questions and does the rest:
see [docs/install.md](docs/install.md). By hand:

```sh
cp .env.example .env              # then edit it: see the settings below
docker compose build
docker compose up -d web          # the web page, on port 8095 by default
```

Then open `http://<server>:8095`.

Settings in `.env`:

| Setting | What it is for |
|---|---|
| `DATA_DIR`, `UID`, `GID` | Where the catalogue and photos live, and who owns the files |
| `SHELFMARK_PORT`, `SHELFMARK_BIND` | Port and address to listen on |
| `SHELFMARK_CONTACT` | **Your** email address. Wikimedia (Wikidata, Wikipedia) refuses apps that give no contact details |
| `GOOGLE_BOOKS_API_KEY` | Optional. **Your own** key; without one, Google sometimes refuses with "too many requests" |
| `SHELFMARK_NLS`, `SHELFMARK_PORBASE` | Switch the library catalogues on or off |
| `SHELFMARK_BIO_LANGUAGES` | Languages for bios and Wikipedia text, e.g. `en,pt` |
| `BACKUP_USB_UUID` | The USB drive used by the backup script |

Never commit `.env`: it holds your key and your email. It is in `.gitignore`.

After pulling changes: `docker compose build && docker compose up -d web`.

To set the admin password, or a new one: `docker compose run --rm shelfmark set-password`.

During development, directly on the host:

```sh
uv run pytest
uv run shelfmark serve --host 0.0.0.0
```

Backup, after a cataloguing session: `scripts/backup-usb.sh /media/<user>/<DRIVE>`.

## Demo catalogue

To try ShelfMark without your own books, or to take screenshots:

```sh
uv run shelfmark demo --data-dir /tmp/shelfmark-demo
uv run shelfmark serve --data-dir /tmp/shelfmark-demo
```

Fifteen public-domain books (Camões, Pessoa, Eça, Wells, Shelley, Conan Doyle, Austen…) with
places, shelves, a loan, a story series and a box set. No internet is needed. The covers are
drawn by plain code: rectangles, lines and text. No ISBNs, and the publisher is made up
("Demo Press"). The list is in `src/shelfmark/demo/books.toml`; see decision D38.

## Portable version

ShelfMark can also run from a USB drive, for someone who catalogues on their phone and has
no server. Double-click "Start ShelfMark" on a Mac or Windows laptop; phones on the same
Wi-Fi join by scanning a QR code on the laptop's start page. The catalogue stays on the drive.

- **From a release (Mac, Windows or Linux):** download *ShelfMark-drive-kit* from the
  [Releases](../../releases) page, unzip it, and copy everything inside onto an exFAT USB drive.
- **From this repository (Linux):**
  ```sh
  scripts/portable-drive.sh                       # find a USB stick, mount it, prepare or update it, unmount it
  scripts/make-drive.sh /media/<user>/<DRIVE>     # the same for a drive you mounted yourself
  scripts/make-drive.sh --kit                     # build the drive kit zip, for a release
  ```

Step by step: [docs/install.md](docs/install.md). See also `READ ME FIRST.txt` on the drive,
[docs/releasing.md](docs/releasing.md), and decisions D34, D35 and D37.

## Outside services

ShelfMark asks these services for data. Their terms apply to whoever runs it:
use your own key and contact details, and keep requests to personal use.

- [Open Library](https://openlibrary.org/developers/api) (Internet Archive)
- [Google Books API](https://developers.google.com/books)
- [PORBASE](https://porbase.bnportugal.gov.pt), Biblioteca Nacional de Portugal, over Z39.50
- [National Library of Scotland](https://www.nls.uk), over Z39.50
- [Wikidata](https://www.wikidata.org) (CC0) and [Wikipedia](https://www.wikipedia.org) (CC BY-SA;
  text is shown with a link to its article, and never copied into the catalogue)

No catalogue data, photos or keys are in this repository.

## How this was built

I built ShelfMark with Claude, Anthropic's AI assistant, over many working sessions.
I want to be clear about who did what.

**My part.** The idea and what it should do. The cataloguing rules and the data model
decisions: work, edition and copy; provenance; keeping my own text apart from Wikipedia's;
how Portuguese records should be handled. Testing everything against my own collection,
and finding the edge cases that shaped it: box sets, translations, a 1937 facsimile with a
different text, records in old library character sets. Reviewing every change, and applying
and committing it myself.

**Claude's part.** Writing the code and the tests. Proposing designs and alternatives,
which I chose between. Diagnosing bugs from my logs and screenshots. Checking each change
against the full test suite before handing it to me.

**How we worked.** Claude never had access to this repository. Each change came to me as a
patch file, tested beforehand on a copy of my code. I read it, applied it, ran the tests
and committed it. So every commit here was made by me, and I know what is in each one.
[docs/decisions.md](docs/decisions.md) records each decision and its reasons, as it happened.

## Contributions

This is a personal project. Issues are welcome, but I am not accepting pull requests.

## Licence

Released under the [MIT Licence](LICENSE). Copyright © 2026 Kevlar12.
