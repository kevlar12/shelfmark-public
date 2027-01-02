# Data model

The model has three layers, and series sit across them:

1. **Bibliographic**: what was published (work, edition, contributor).
2. **Holdings**: what I own (copy, box set, image).
3. **Provenance**: where each value came from (source record, field provenance, ISBN capture).

The schema is built by the numbered migrations in [`src/shelfmark/migrations/`](../src/shelfmark/migrations/).

```mermaid
erDiagram
    WORK ||--o{ EDITION : "is published as"
    WORK ||--o{ WORK_CONTRIBUTOR : ""
    CONTRIBUTOR ||--o{ WORK_CONTRIBUTOR : ""
    EDITION ||--o{ EDITION_CONTRIBUTOR : ""
    CONTRIBUTOR ||--o{ EDITION_CONTRIBUTOR : ""
    EDITION ||--o{ COPY : "is held as"
    COPY ||--o{ IMAGE : "is shown in"
    EDITION ||--o{ TRASH : "is kept for"
    BOX_SET ||--o{ COPY : "holds"
    BOX_SET ||--o{ IMAGE : "is shown in"
    COPY ||--o| ISBN_CAPTURE : "got its ISBN by"
    SERIES ||--o{ SERIES_ENTRY : "contains"
    SERIES_ENTRY }o--o| WORK : "narrative series"
    SERIES_ENTRY }o--o| EDITION : "publisher series"
    SERIES ||--o{ SERIES : "parent of"
    SOURCE_RECORD ||--o{ FIELD_PROVENANCE : "supplies"
```

## Entities

### Work
The abstract book, across languages and editions.
*The Angel's Game* and *El juego del ángel* are one work.
Authors attach here.

### Edition
One published form of a work. It usually has its own ISBN.
Translators, illustrators, editors and introduction writers attach here, because they differ between editions.
`isbn13` may be NULL: books with no ISBN still get an edition, created by hand.
It is not unique, because publishers reuse ISBNs: two editions can share one, each with its own details (decision D43).
`edition_statement` and `printing` record what the imprint page says (for example "First edition", "5th printing").

### Copy
**The main record.** A physical book on my shelf.
It holds everything that is mine alone: condition, signed, collectible, where and when I bought it, price, location and status.
`copy_code` (for example `B000123`) is a stable, human-readable id.
It names the photo folder.
Two copies of the same edition are two rows.

### Box set
A slipcase or box that holds several copies, for example *The Hobbit* and *The Lord of the Rings* illustrated by Alan Lee.
It is something I own, so it sits in the holdings layer beside copies, with its own code (`S0001`),
photos (in `images/S0001/`), ISBN (the set's own, if printed) and notes.
Each copy can belong to one set, at `set_position` 1, 2, 3…
**The set's location is the location of every book in it**: moving the case moves the books.
A book in a set keeps its own series, so *The Two Towers* is in the set and in *The Lord of the Rings* #2.
A set can be logged empty and filled later. Deleting a set moves it to the recycle bin and keeps its books.

Trade-off: a set's details are not shared between owners of the same set, so two copies of one box set
would mean typing its details twice. Unlikely enough not to model.

### Image
A photo of a copy or of a box set (exactly one of the two): `front`, `back`, `spine`, `imprint` or `barcode`, at most one of each. Extras use `other`.
Photos are stored upright, as JPEG, at most 2000 px, with all EXIF removed (decision D14).
`sha256` catches duplicate imports and files that change without notice.

### Trash
The recycle bin: a deleted copy, for 30 days. `data_json` holds its rows from `copy`, `image` and `isbn_capture`,
and the place of its box set, so it can be put back as it was. Its edition and work stay in their tables, and its
photos stay in its folder. Its code is not given to another book while it is there (decision D39).
`trash_set` is the same for a box set: its rows from `box_set` and `image`, and which books were in it.

### Series and series entry
There are two kinds of series, because they attach at different levels:

| Kind | Example | Attaches to | Why |
|---|---|---|---|
| `narrative` | Malazan Book of the Fallen | **work** | The story order holds for every edition. |
| `publisher` | SF Masterworks | **edition** | Only that publisher's edition belongs. |

- `position_label` keeps the number as printed ("5", "II", "0.5").
- `sort_key` gives a number to sort by.
- `parent_id` allows sub-series, for example the numbered and unnumbered runs of SF Masterworks.
- A book can be in one series of each kind, both optional. The form has a box for each.

### Wish, offer and shop
A book or box set I want, not one I own (decision D44). A `wish` holds the book and edition as typed, with a code
(`W0001`) that names its photo folder. An `offer` is somewhere to get it: a product page if it has a `url`,
otherwise a copy seen in a `shop`, perhaps on hold. They have no links to the tables above.

### Source record
Every lookup response, stored raw, including "not found" results.
Manual entries also get a record, with `source = 'manual'`. Every value then has a traceable origin.

### Field provenance
For each field of a work, edition or contributor: which source record supplied the current value, and by which rule.

Proposed rules, in order:

1. `manual_override`: a value I typed always wins.
2. `first_source`: otherwise, use the first source in the chain that has the field.
3. Disagreements are not resolved silently. The quality report lists them.

### ISBN capture
How the ISBN for a copy was obtained: decoded from a barcode (with the image), typed by hand, or none.
`raw_value` keeps exactly what was read, before it was cleaned up.

## Design notes

- **Why not key everything on ISBN?**
  ISBNs are missing on old books and sometimes reused or misprinted.
  And I may own two copies of one edition.
- **Why store raw JSON in SQLite?**
  It keeps the catalogue in one file and allows re-parsing later without new API calls.
  If the database grows too large, raw responses can move to `cache/` with a path stored instead.
- **Dates** are ISO 8601 text, and may be partial (`2021`, `2021-04`).
- **Languages** use ISO 639-3 codes; **currencies** use ISO 4217.
- **Timestamps** (`updated_at`) will be maintained by the app, not by triggers, to keep the schema simple.
