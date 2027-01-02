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

### D11 – Entry-first web form, one book at a time (2026-12-18)
Books are added one at a time in a web form. Photos are attached to the book as it is entered.
This replaces the batch workflow of D1 and D8 (photos in an inbox, then a scan).
*Why:* no need to work out which photos belong together. Every field can be filled by hand,
so automation only has to help, never to succeed. The time goes into cataloguing, not the tool.
Closes Q2 (grouping photos into books).

### D12 – Barcode close-up instead of image analysis (2026-12-18)
An optional close-up photo of the barcode is the source for reading the ISBN.
The batch scanner, barcode finder, blur measure and grouping check are removed.
*Why:* in the pilot, full back-cover photos gave 7 of 12 ISBNs. Detecting blur was unreliable
(false alarms on 8 of 13 fronts). A close-up is reliable and needs no extra code.

### D13 – Flask web page over Tailscale (2026-12-18)
Flask with server-rendered HTML, served by `waitress`, in the shelfmark Docker project.
Reached from the phone or desktop over Tailscale. Closes Q1.
*Why:* lightweight, no front-end build, works in a phone browser with its camera.

### D14 – Photo handling (2026-12-18)
Uploaded photos are turned upright, stripped of all EXIF data (including any GPS location),
shrunk to at most 2000 px on the longest side, and saved as JPEG (quality 88), with a 400 px thumbnail.
The capture time is read from EXIF before it is removed, and kept in the database.
*Why:* readable covers at a modest size; no location data in the catalogue. Closes Q4.

### D15 – Copy codes (2026-12-18)
Copies get sequential codes: `B000001`, `B000002`, … They name each copy's photo folder.
*Why:* short, stable and sortable. Printed labels remain an open idea (Q3).

### D16 – Web service: port 8095, no login (2026-12-18)
*The login part is replaced by D42.*
The web page runs as the `web` service in Docker, on port 8095 (8085 is used by Komf), restarted automatically.
There is no login. It listens on all addresses by default; setting `SHELFMARK_BIND` to the server's
Tailscale address limits it to Tailscale.
*Why:* a personal tool on a home network and a private tailnet. A login can be added later if that changes.

### D17 – Tidy up leftovers automatically (2026-12-19)
After every save, edit and delete (and when the app starts), rows that nothing uses are removed:
editions with no copies, works with no editions, series with no books, and people with no books.
Lookup responses (`source_record`) are kept, as they work as a cache.
*Why:* a corrected typo, or a deleted book, should not live on in suggestions and lists.
The catalogue describes the copies I own; an edition without a copy is just a leftover.

### D18 – Authors are edited in one place
Each author on the Authors page has an edit page. Changing the name changes it on every book.
If the new name already belongs to another author, the two are merged.
"Sort as" overrides the default rule (last word of the name), for names like
*Ursula K. Le Guin* or *Dante Alighieri*. ALL-CAPS values from lookups are fixed by hand:
there were too few to justify an automatic rule, and styled names (qntm, MinaLima) would break.

### D19 – Series editing and batch edits
Each series has an edit page like authors: rename, merge into an existing series of the
same kind, or change its kind. Merging and moving keep each book's number.
The library has a Select mode: tick books (or "Select all" on a search or filter),
then change location, status, acquired from, publisher or series for all of them.
Empty fields mean "leave as it is", so a batch edit never blanks anything by accident.
Publisher and series belong to the edition or work, so other copies of it change too.

### D20 – Box sets, and one series of each kind
A box set is its own record in the holdings layer (S0001), with photos, ISBN and a location
that applies to all its books. Tick "This is a box set" on the Add page; attach existing books
while logging it or later from its page, or log new books straight into it.
Chosen over grouping books with a publisher series because a set is a physical object with
its own ISBN and photos, and because a series is needed for the books' own order
(The History of Middle-earth #1–12 spread over four sets of three).
The book form now has a story series and a publisher series, both optional, instead of one
series with a kind. Illustrators attach to the edition, like translators.

### D21 – Batch edit covers what books share
Batch edit groups fields like the book form: my copies (location, status, condition, bought
from, when), edition (publisher, imprint, year, language, format, edition statement), people,
series and box set. People: pick a role, then add a name, remove one, or both to replace one
with the other in its place in the credits (only on books that credit it). Per-book fields
(title, ISBN, pages, price, notes) are left out. A set's page links to batch edit for its books.

### D22 – The National Library of Scotland as a third source, and title search
NLS gets a legal deposit copy of UK books and its catalogue includes the BNB. Its Z39.50
server is open (no login); BNB records may be downloaded one by one for non-commercial
cataloguing. Library Hub Discover was tried first but sits behind a Cloudflare bot check;
the British Library's own Z39.50 needs registration, and the open BNB site has no API yet.
- ISBN lookup asks NLS after Open Library and Google, for fields still empty. NLS mostly
  adds first-published year, series, edition statement, pages and subtitle.
- "Find work by title" on the form fills only empty work-level fields (authors, subtitle,
  first published, original language, series), merged across all editions found.
  For books whose own edition is not catalogued, such as small-press limited editions.
- Looked-up names use the catalogue's existing spelling when one matches
  ('J. R. R. Tolkien' -> 'J.R.R. Tolkien', 'Malazan book of the fallen' -> 'Malazan Book of the Fallen').
- English titles from library records (sentence case) get title case.
- Needs `yaz` in the Docker image. SHELFMARK_NLS=off switches it off.
Parked: reading the imprint page with OCR; importing a record file downloaded by hand.

### D23 – Look up again, with conflicts decided by hand
Books already in the catalogue can be looked up again: from a book's page, a box set's
page, or a selection in the library (up to 25 at a time). The review page lists, per book:
missing fields that were found (ticked) and found values that differ from mine
("differs", not ticked: mine is kept unless I tick the found one). Differences only in
capitals, spacing or punctuation are ignored. Saved answers are reused unless I ask the
services again. Filled fields record the lookup as their source.
Fix made along the way: saving a book now changes provenance only for fields whose value
changed; before, every save marked every field as manual.

### D24 – Export as CSV or JSON, with chosen columns
"Export" above the library list exports the books shown (all, or the current search and
filters); "Export" in Select mode exports a selection. The export page offers CSV or
JSON, the form's fields as columns (a default set ticked; Defaults / All / None), the
separator for lists, and an Excel-friendly option (a byte-order mark, so accents survive).
The last choices are remembered in the browser, not on the server: one device, no setup.
Columns always come out in the form's order.

### D25 – PORBASE for Portuguese books
PORBASE, the Portuguese national union catalogue (National Library of Portugal and other
Portuguese libraries), is open over Z39.50 (server list at zzz.porbase.org; data CC0).
- ISBN lookup asks it first for Portuguese ISBNs (978-972, 978-989), before Open Library
  and Google: they have given wrong details for Portuguese books (French as the language of
  Memorial do convento). They and NLS then fill what PORBASE leaves empty, often the year.
- Translations: original language from 101 $c; original title from 454, or from the note
  'Tít. orig.: …' that Portuguese records usually use; translators from 702 with code 730.
- Portuguese publishers often keep one ISBN across printings ("edições"), so an ISBN can
  return several records. Only fields that all of them agree on are filled; year, edition
  and pages are left for me when they differ.
- "Find work by title" asks PORBASE and NLS together; each result says which one it is from.
- Records are UNIMARC (200 title, 205 edition, 210/214 publication, 215 pages, 225 series,
  700-702 people with role codes). Over Z39.50 they come in ISO 5426, an older library
  character set (accent before its letter); yaz-marcdump converts them to UTF-8. Records
  downloaded from the website come as Latin-1 instead, and are read as such. Accented letters
  are then put in composed form (NFC), so 'José' from a record equals 'José' typed.
  Characters the server cannot send come as codes ('U+00AA') and are turned back.
  Portuguese titles keep sentence case.
- SHELFMARK_NLS=off / SHELFMARK_PORBASE=off in .env switch a catalogue off (compose.yaml now
  passes these into the container; before, SHELFMARK_NLS never reached it).

### D26 – People pages, Wikidata links and other names
Any person (author, translator, illustrator) has a page: years, a short bio and the books
by role. A person can be linked to Wikidata (picked from a search, or confirmed in a
"suggest" run for many people at once). Linking fetches, once, and caches:
- all the names Wikidata knows for them, in every language, kept as their other names:
  a book, lookup or search using 'Homero' or 'Homère' then means the Homer already here;
- the opening paragraph of their Wikipedia article in English and Portuguese
  (SHELFMARK_BIO_LANGUAGES), shown as EN | PT tabs with a link to the article. Text only:
  no pictures, whose licences vary.
Merging two people keeps the old name as another name too, so a typo or a variant from a
lookup does not create the duplicate again. Nothing in the code lists names: the matching
comes from Wikidata and from my own merges. If another person here has one of a linked
person's names, their page offers a merge rather than merging silently.
When the search does not find someone, their Wikidata ID can be typed in, or the page
address pasted (https://www.wikidata.org/wiki/Q6691), on the linking and suggest pages.
Works (the Odyssey = Odisseia) could be linked the same way later.

## Open questions

### Q6 – Raw JSON in the database or on disk
Start in the database. Revisit if the file grows too large.

### Q8 – Backup details
How many dated database snapshots to keep on the USB drive?
Should deleted photos also be deleted on the drive? The script never deletes on the drive.

## D27 Searching the Series, Authors and Box sets pages

Each list page has its own search box (`?q=`), matched in Python with the same accent and
case folding as the library search, every word required. Authors also match their other
names (so "Homer" finds Homero); box sets match title, code and location. The lists are a
few hundred rows at most, so filtering after the query is simpler than more SQL.
The header reads "ShelfMark"; the repository, package and container keep the lowercase name.

## D28 Synopsis per work and language; About this edition per edition

What a book is about is the same for every edition, but two editions of one work can be
very different things (Lourenço's scholarly Odisseia and Pope's illustrated Odyssey). So:
- `work_synopsis` holds one synopsis per work and language (the edition's language code,
  or 'und'), with its source. The edit form shows the one in the edition's language.
- `edition.about` holds what makes an edition distinct: translation, introduction,
  illustrations, binding. It is an ordinary edition field (lookups, Look up again, export).
A Google Books description comes from one ISBN and is usually that edition's blurb, so it
fills About this edition. Using it as the synopsis is a choice: on the blurbs page, or with
"Copy to synopsis" in the form. The blurbs page reads only stored lookup answers and never
overwrites text that is already there. Open Library and Wikipedia descriptions may fill
synopses later (the source column allows them).

## D29 Browsing between books, and a photo viewer

A book page knows which list it was opened from: the links carry it as query parameters
(the library's sort and filters, `set=S0001`, or `person=<id>&role=author`). The page
rebuilds that list to find the previous and next books, so the arrows follow the order
you were looking at, and "back" returns to that list. Opened from anywhere else, the
book browses the whole library, newest first. Arrow keys and sideways swipes work too.
Photos open in a viewer on the page (book and box set pages), one at a time, with
arrows, keys and swipes, rather than as bare image files.

## D30 Place and shelf, loans, and a read flag

Books live in two countries, so where a book is has two levels: place (Glasgow, Coimbra)
and shelf or room (the existing location values, unchanged). Each can be filtered alone.
A box set's place and shelf apply to its books, as its location did before.
Loans record who has the book and, optionally, since when (some loans are years old).
Typing a borrower marks a copy lent; changing the status from lent back to owned is a
return and clears the borrower, even if the name is still in the form. The book keeps its
place and shelf: where it comes back to. Read is a yes/no flag on the copy; Goodreads
stays the reading log. The library's "Show" menu filters unread, read, on loan, gone or at home.

## D31 Works linked to Wikidata, for a "From Wikipedia" section

A work can be linked to its Wikidata entry (search by original title or title, or type the
ID), and its Wikipedia summaries are cached like people's bios. Wikipedia often retells
the plot, so the text is never copied into the synopsis or any other field: the book page
shows it in its own section, "From Wikipedia · may contain spoilers", closed until opened,
below the edition text, with the article in the edition's language first. Still to come:
merging works that link to the same entry (Odisseia and The Odyssey), and offering
Wikidata's facts (first published, original title) where they disagree, as in D28's notes.

## D32 Edition and work links; batch linking; synopsis from the book page

Wikidata separates works (the Odyssey, Q35160) from editions and translations (Lourenço's
Odisseia, Q140761857, "edition or translation of" Q35160). ShelfMark follows it: an
edition item is linked to the edition, anything else to the work, and linking an edition
item also links its work if the work has none. Both links are kept, even an entry with no
Wikipedia article yet: it records what the book is, and may be filled one day.
Several entries can be ticked at once, on a book's page or for selected books ("Find on
Wikipedia", like Look up again, 25 at a time). Nothing is ticked by default.
Text of one's own goes in the synopsis, never in the Wikipedia section, which only ever
holds Wikipedia's words. The synopsis can be written from the book page, without the edit form.

## D33 Z39.50 in Python, without yaz

PORBASE and NLS were reached through `yaz-client`, with `yaz-marcdump` converting PORBASE's
ISO 5426 text. That works on a Linux server but not on a USB drive for Mac and Windows.
shelfmark now speaks Z39.50 itself (core/z3950.py): a small BER encoder and decoder and the
four messages it needs (Init, Search, Present, Close), with PQF queries as before.
ISO 5426 is decoded in core/iso5426.py, from tables generated with yaz's own converter
byte by byte, so the text is the same. Checked: the records fetched from yaz's test server
are byte-for-byte those yaz-client saves, and the decoder matches yaz-iconv on thousands
of random byte strings. scripts/compare-z3950.py compares both routes on real books.
The Docker image no longer installs yaz. yaz is still used by some tests, when installed,
to check the new code against it. This replaces the yaz notes in D22 and D25.
PORBASE sends non-sort markers as question marks over Z39.50 ('?O ?século dos imbecis');
porbase._clean removes the pair at the start of a value. The markers say where a title files
("século"): worth using when sorting learns to skip articles (noted for the merge to main).

## D34 Portable mode

`shelfmark portable --data-dir <folder on the drive>` runs the catalogue on a laptop, for
someone who catalogues on their phone and isn't technical. The laptop shows a start page
with a QR code; a phone on the same Wi-Fi scans it and is in. Choices:
- Access: the laptop itself may do everything. Other devices need the access code, which
  the QR code carries and a cookie keeps; it is made once and stored on the drive
  (portable.json), so each phone joins once. Anyone else on the network sees "scan the code".
- Safety on the laptop: forms are only accepted from shelfmark's own pages (Origin header)
  and only under its own names (Host header), so another web page can't use the laptop's
  browser to change the catalogue, including by DNS rebinding. Start, email and Stop are
  laptop-only.
- No Google key is used, whatever the computer's settings. Wikidata and Wikipedia work once
  an email address is entered on the start page (they refuse anonymous apps).
- Stop saves a database copy (SQLite's backup, so it is consistent), folds the write-ahead
  log back in so the drive can be unplugged, and ends the program. A copy is also made on
  start. The last ten portable copies are kept in snapshots/.
- The QR code is made by segno (pure Python, no other dependencies).
The server at home is unchanged: `shelfmark serve` uses none of this.

## D35 The portable drive: launchers, and Python on the computer

A drive used on Mac and Windows is formatted exFAT, which cannot store the symbolic links a
Python environment needs on a Mac; and a USB drive is slow at the thousands of small files
Python reads when it starts. So the drive holds the catalogue (ShelfMark-data), the program
(.shelfmark/app, the committed source) and uv for each system (.shelfmark/uv). Python and
the packages are kept on each computer, in a cache folder (~/Library/Caches/ShelfMark,
%LOCALAPPDATA%\ShelfMark, ~/.cache/shelfmark): made on the first start there (internet
needed once), deletable at any time.
Each launcher copies uv to that folder, rebuilds the environment when the drive's BUILD
stamp has changed (scripts/make-drive.sh writes it), runs `uv sync`, then `shelfmark portable`.
make-drive.sh copies only committed files, checks every uv download against its published
SHA-256, writes Windows line endings for the .bat, and never touches an existing ShelfMark-data.
Tested here from a fresh home folder: first start, an update, and an offline start.
The address in the QR code is the one this computer uses to reach the internet. With a VPN on
(and especially a kill switch, which also blocks the local network) that is the VPN's, which
phones can't reach: the start page and the read-me say to turn the VPN off while using ShelfMark.
The launchers ask uv for the exact Python version (written by make-drive.sh in PYTHON), so the
program Windows Firewall allowed is the one that listens, not a version-less link folder to it.
make-drive.sh keeps a uv that is already on the drive and identical, since USB sticks write slowly.

## D36 Titles file without a leading article

Libraries file "O século dos imbecis" under S and "The Hobbit" under H. shelfmark now does
too: a leading article is skipped when sorting, chosen by the edition's language (por: o, a,
os, as, um, uma…; eng: the, a, an; also Spanish, French with l', Italian, German, Dutch).
Series and box set names have no language, so they use the English and Portuguese articles.
'As' is an article only in Portuguese, so "As I Lay Dying" still files under A.
An edition can have its own "Sort as" for exceptions. PORBASE's non-sort markers say where
a title files, so a lookup fills "Sort as" from them. Titles are always shown in full.
The sort key is title_sort_key() in core/db.py, an SQL function like fold() and name_sort_key().

## D37 Drive kit and releases

For people without Linux, `make-drive.sh --kit` builds a zip of a ready drive, published with
a GitHub release (docs/releasing.md). Unzip, copy onto an exFAT stick, done. Two layout changes
came with it, for drives made either way:
- The program folder is visible (ShelfMark-program, not .shelfmark): Finder hides dot-folders,
  so someone copying "everything" would leave the program behind. make-drive.sh removes the
  old hidden folder when updating a drive.
- The kit has no ShelfMark-data folder: copying a newer kit over a drive and choosing "Replace"
  could otherwise replace the catalogue. ShelfMark makes the folder on first start.
Downloaded files carry an "from the internet" mark, so Mac and Windows warn once on first
start; the read-me says what to click. Drives prepared with make-drive.sh (as for family) don't.
The version is now only in pyproject.toml; shelfmark.__version__ reads it. This is 0.2.0.

## D38 A demo catalogue, with covers drawn by code

`shelfmark demo --data-dir <folder>` fills an empty catalogue for trying ShelfMark and for the
user guide's screenshots. It needs no internet and refuses a catalogue that already has books.
- The books are public-domain works, listed in src/shelfmark/demo/books.toml. Titles, authors,
  years and series order are real; the copies, places, loan and publisher ("Demo Press") are not.
- No ISBNs: real ones belong to real editions, and made-up ones could collide with them. So no
  barcode photos either. To be revisited when the screenshots are made.
- Synopses and "About this edition" are left empty in the list, to be written by a person,
  not generated.
- Covers are drawn by Pillow's ImageDraw: a background, a frame, a band, lines and text, by fixed
  rules. No image model or image generation of any kind, now or later. Colours go through a short
  palette in list order, so the same list always gives the same covers.
- Pillow's built-in font has no accents (Camões came out with boxes), so the demo carries
  DejaVu Serif, cut down to Latin letters (58 KB), with its licence in FONT-LICENSE.txt.

## D39 A recycle bin

Deleting a book moves it to a recycle bin, where it can be restored for 30 days.
- The copy's rows move to their own table (`trash`, as JSON) instead of getting a "deleted" flag.
  With a flag, every list, count and search would have to leave deleted books out, and one
  forgotten query would show them. This way only the clean-up of unused editions and the
  next book code need to know about the bin.
- JSON rather than a copy of each table: the rows live at most 30 days, and later migrations
  don't have to change two sets of tables.
- Expired books are removed when ShelfMark starts and when the library is opened, so it needs no timer.
- An ISBN belongs to one edition, also while its book is in the bin. Giving it to another book is
  refused, with a message saying where it is.
- Box sets go to the bin too, in a table of their own (`trash_set`), as a set has no edition. Its books
  stay in the library, with the set's place and shelf. The bin remembers which they were, so restoring the
  set puts them back in their order, except one that is in another set by then. It works in any order
  when a set and some of its books were all deleted.

## D40 Nightly cloud backup, encrypted, to Dropbox

`scripts/cloud-backup.py` uploads the catalogue and photos every night with rclone.
- Dropbox rather than Google Drive: rclone's shared Google sign-in is being retired, so each person
  would have to register their own Google app, with a contact email and a privacy policy page.
  rclone's Proton Drive support is still experimental.
- Encrypted with rclone crypt before upload, names included. The password is chosen in setup.
- `.env` is never uploaded, and the catalogue is searched for the email address in it before each upload.
- 30 daily and 12 monthly copies of the catalogue, counted rather than dated, so a long
  break doesn't clear them out. Photos are never deleted; replaced ones are kept apart.
- Each upload is proved by downloading the catalogue again and comparing it.
- A backup that stops silently is the usual way to lose one, so the library page warns after three days.
- rclone runs from its official Docker image, at a fixed version, so there is nothing else to install.
- This is a script on the server, not part of the app: the web page never holds the Dropbox sign-in.

## D41 A collectible flag

A yes/no flag, like Read: a tick box on the book page and in the form, a choice in batch edit,
an entry in the library's "Show" menu and an export column.
It belongs to the copy, not the edition: a signed or numbered copy can be a collectible while a
reading copy of the same edition isn't. So, unlike Read, it is never offered to other copies.

## D42 An optional admin login, for changes only

Anyone who can open ShelfMark can browse and export. With an admin password set, adding, editing
and deleting need it. Edit buttons are left out for people who aren't signed in.
- One password, no accounts: one person looks after the catalogue.
- Off until a password is set, so an update changes nothing for existing installs. The installer
  offers it; `shelfmark set-password` sets it.
- Set on the server, not in the browser: otherwise the first person to open a new install could
  claim it. The same command replaces a forgotten password, since whoever can run it already has the files.
- A page is protected unless it is on the short list of browsing pages (OPEN_PAGES), so a page
  added later can't be left open by mistake.
- The password's hash and the key for sign-in cookies are in `login.json` in the data folder, not in
  the database. So they are in no backup, and a restored catalogue needs its password set again.
  If the file is damaged, nobody can make changes until a new password is set.
- A device stays signed in until it is unused for 90 days. A new password signs all devices out.
- After five wrong passwords, an address waits: 30 seconds, then longer each time, up to 15 minutes.
- Visitors see what is on the pages: notes, prices and who has a book on loan included.
- The page is plain HTTP, so the password is only as private as the network; Tailscale encrypts it.
- Portable mode doesn't use it: it has its own access code (D34).

## D43 Several editions can share an ISBN

Publishers reuse ISBNs, for example for a new printing with another cover. Until now an ISBN could
belong to one edition only, so adding a second one overwrote the first one's details.
- The ISBN is no longer unique (migration 0014).
- When a new book's ISBN is already here, the form asks: another copy of that edition, or a different
  edition? It can't be guessed safely: the lookup gives both the same details. Only a book whose
  details are all the same joins the edition without asking.
- Another copy never changes the saved details of its edition. It only fills in what is missing.
- A different edition gets an edition and a work of its own, like any other new book.
- In the edit form, a book that shares its edition can be given its own ("change only this book").
  It starts with the same details, so nothing is lost. This also repairs books mixed up before.
- Typing an ISBN that another edition has, in the edit form, still stops the save, as it is often
  a mistake. A tick box then allows it.

## D44 A wishlist, apart from the library

- A wish is not a copy with a status "wanted". It has its own tables (`wish`, `offer`, `shop`), so no
  list, count, export or tidy-up of the library has to leave it out.
- It holds the edition's details as typed, not links to the work and edition tables: those are for
  books I own, and are tidied away when no copy uses them.
- Any number of offers per wish: a product page (with a link) or a copy seen in a shop (without).
  A hold belongs to the offer, so "on hold" can never disagree with where the book is held.
- Prices are typed. Shops block programs that read their pages, and a wrong price is worse than an old one.
- Shops are typed once. A link names its own shop from its address. Only http and https links are kept.
- Visitors see a wish through one list of allowed fields (`PUBLIC_WISH`, `PUBLIC_OFFER`), so a field
  added later is private until it is listed. Photos of copies in shops are refused too.
- "Got it" goes through the normal add form, so photos, lookup and the shared-ISBN question (D43) all
  apply. The wish is removed only once the book is saved. If the ISBN in hand is another one, the
  wish's edition details are left out, and the form says so.
- A box set is a wish with a tick and a list of the titles in it, not a table of its own: the links, holds,
  shops and what visitors see are all the same. The titles are plain text, as the books aren't mine yet.
  "Got it" opens the box set form. A box set has no shop or price field, so those and the titles go in its notes.
- Most covers are copied from a shop's page, so the picture boxes also take a pasted or dragged one.
  ShelfMark never fetches a picture from an address itself: shops block that, and it would let a
  pasted link make the server open other addresses on the network.

## D45 Light and dark

- Every colour has a name at the top of base.html, once for light and once for dark. A new page or style
  uses those names, never a colour of its own. Only the photo viewer (always dark) is apart.
- Auto by default: it follows the device. The choice is kept in the browser, not on the server, as it
  belongs to the device, and visitors can have their own.
- A short script picks the colours before the page is drawn, so a dark page never flashes white.
  Without JavaScript, pages are light.
- The QR code for phones stays dark on white, or some cameras can't read it.

## D46 A list of duplicates, with no merge

"Duplicates" in the library's "Show" menu lists every book I have more than once, side by side.
- There is nothing to merge: two copies are two objects, each with its own record. To part with one,
  delete it or mark it as gone. Books that are gone don't count as duplicates.
- Copies of one edition are duplicates. So are copies in separate editions that look the same, because
  a book without an ISBN always gets an edition of its own.
- Separate editions look the same if title and authors match and no other detail disagrees. A blank
  doesn't disagree: it is usually something I didn't type. Case, accents and punctuation don't count.
- With the same ISBN on both, a blank does count. Those are apart only because I said they are
  different editions (D43), and a missing series number can be the only sign of it.
- A book's page names its other copies, with links, by the same rules as the list.
- It is worked out each time a page is opened, so nothing is stored and nothing can go stale.

## D47 One command for a portable drive

`scripts/portable-drive.sh` finds the drive, mounts it, runs make-drive.sh and unmounts it.
- It never picks a drive itself: I type a number, even if there is only one. A server has other
  disks, and /dev names change.
- It offers only removable USB sticks with exFAT. Not USB hard disks, sticks mounted somewhere
  permanent, or the backup stick. It says why a stick isn't offered, and never formats one.
- It uses udisksctl, which chooses the folder (/media or /run/media, depending on the system).
- It unmounts at the end even if something failed, or if the drive was mounted already.

## D48 A menu on phones

The top bar had grown to four links and two buttons, which took two or three lines on a phone.
- Up to 600 px wide, the name with three lines beside it (**☰ ShelfMark**) is a
  button that opens the links. The library, which the name opens on wider screens, is the first of them. The colours button shrinks to its disc,
  and **+ Add** stays: those two are wanted on any page.
- It opens under the bar and pushes the page down, rather than sliding in from the side: four or five
  links don't need more. On wider screens nothing changes.

## D49 No labels

A printed label with the copy code inside each book was an open question (Q3) from the start. Dropped:
not needed.
