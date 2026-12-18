-- shelfmark: draft SQLite schema (concept stage)
-- Work → Edition → Copy, with photos, series and full provenance.

PRAGMA foreign_keys = ON;

-- ───────────────────────── Bibliographic layer ─────────────────────────

-- A work: the abstract creation (e.g. "The Angel's Game"), across all editions.
CREATE TABLE work (
    work_id               INTEGER PRIMARY KEY,
    title                 TEXT NOT NULL,
    original_title        TEXT,
    original_language     TEXT,            -- ISO 639-3, e.g. 'spa'
    first_published_year  INTEGER,
    notes                 TEXT,
    created_at            TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at            TEXT NOT NULL DEFAULT (datetime('now'))
);

-- A person or organisation that contributes to works or editions.
CREATE TABLE contributor (
    contributor_id  INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,          -- as usually written
    sort_name       TEXT,                   -- e.g. 'Ruiz Zafón, Carlos'
    notes           TEXT
);

-- Creators of the work itself (author, co-author).
CREATE TABLE work_contributor (
    work_id         INTEGER NOT NULL REFERENCES work(work_id) ON DELETE CASCADE,
    contributor_id  INTEGER NOT NULL REFERENCES contributor(contributor_id),
    role            TEXT NOT NULL DEFAULT 'author',
    position        INTEGER NOT NULL DEFAULT 1,   -- order of credit
    PRIMARY KEY (work_id, contributor_id, role)
);

-- A published edition, usually identified by an ISBN.
CREATE TABLE edition (
    edition_id        INTEGER PRIMARY KEY,
    work_id           INTEGER NOT NULL REFERENCES work(work_id),
    isbn13            TEXT UNIQUE,          -- normalised, digits only; NULL if none
    isbn10            TEXT,
    title             TEXT NOT NULL,        -- as printed on this edition
    subtitle          TEXT,
    publisher         TEXT,
    imprint           TEXT,
    publication_year  INTEGER,
    language          TEXT,                 -- ISO 639-3 of this edition's text
    format            TEXT CHECK (format IN
                        ('hardback','paperback','mass_market','trade_paperback','other')),
    pages             INTEGER,
    notes             TEXT,
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at        TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK (isbn13 IS NULL OR (length(isbn13) = 13 AND isbn13 NOT GLOB '*[^0-9]*'))
);

-- Contributors specific to an edition (translator, editor, introduction, illustrator).
CREATE TABLE edition_contributor (
    edition_id      INTEGER NOT NULL REFERENCES edition(edition_id) ON DELETE CASCADE,
    contributor_id  INTEGER NOT NULL REFERENCES contributor(contributor_id),
    role            TEXT NOT NULL,
    position        INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (edition_id, contributor_id, role)
);

-- ───────────────────────── Holdings layer ─────────────────────────

-- A physical copy that I own. The main record of the catalogue.
CREATE TABLE copy (
    copy_id         INTEGER PRIMARY KEY,
    copy_code       TEXT NOT NULL UNIQUE,   -- stable human-readable id, e.g. 'B000123'
    edition_id      INTEGER NOT NULL REFERENCES edition(edition_id),
    status          TEXT NOT NULL DEFAULT 'owned'
                      CHECK (status IN ('owned','lent','gone')),
    condition       TEXT CHECK (condition IN
                      ('fine','very_good','good','fair','poor')),
    signed          INTEGER NOT NULL DEFAULT 0 CHECK (signed IN (0,1)),
    acquired_date   TEXT,                   -- ISO 8601, may be partial ('2021', '2021-04')
    acquired_from   TEXT,                   -- shop, person, website
    price_paid      REAL,
    currency        TEXT,                   -- ISO 4217, e.g. 'GBP', 'EUR'
    location        TEXT,                   -- shelf or room
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Photos of a copy. Paths are relative to <data_dir>/images/.
CREATE TABLE image (
    image_id        INTEGER PRIMARY KEY,
    copy_id         INTEGER NOT NULL REFERENCES copy(copy_id) ON DELETE CASCADE,
    view            TEXT NOT NULL CHECK (view IN
                      ('front','back','spine','copyright_page','other')),
    path            TEXT NOT NULL UNIQUE,
    sha256          TEXT NOT NULL UNIQUE,   -- detects duplicates and silent changes
    original_name   TEXT,                   -- file name as it arrived in the inbox
    width           INTEGER,
    height          INTEGER,
    taken_at        TEXT,                   -- from EXIF
    added_at        TEXT NOT NULL DEFAULT (datetime('now'))
);

-- At most one front, back and spine per copy; extras use 'other'.
CREATE UNIQUE INDEX image_one_per_main_view
    ON image(copy_id, view) WHERE view IN ('front','back','spine');

-- ───────────────────────── Series ─────────────────────────

-- Narrative series attach to works; publisher series attach to editions.
CREATE TABLE series (
    series_id   INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('narrative','publisher')),
    publisher   TEXT,                       -- for publisher series
    numbered    INTEGER NOT NULL DEFAULT 0 CHECK (numbered IN (0,1)),
    parent_id   INTEGER REFERENCES series(series_id),  -- sub-series, e.g. numbered vs unnumbered
    notes       TEXT,
    UNIQUE (name, kind)
);

CREATE TABLE series_entry (
    series_entry_id  INTEGER PRIMARY KEY,
    series_id        INTEGER NOT NULL REFERENCES series(series_id) ON DELETE CASCADE,
    work_id          INTEGER REFERENCES work(work_id),
    edition_id       INTEGER REFERENCES edition(edition_id),
    position_label   TEXT,                  -- as printed: '5', '0.5', 'II', 'Book of …'
    sort_key         REAL,                  -- numeric order for sorting
    CHECK ((work_id IS NULL) <> (edition_id IS NULL))   -- exactly one target
);

CREATE UNIQUE INDEX series_entry_work    ON series_entry(series_id, work_id)    WHERE work_id    IS NOT NULL;
CREATE UNIQUE INDEX series_entry_edition ON series_entry(series_id, edition_id) WHERE edition_id IS NOT NULL;

-- ───────────────────────── Provenance ─────────────────────────

-- Every response from every source, stored raw.
CREATE TABLE source_record (
    record_id     INTEGER PRIMARY KEY,
    source        TEXT NOT NULL CHECK (source IN
                    ('openlibrary','googlebooks','isbndb','manual')),
    query_isbn13  TEXT,
    request_url   TEXT,
    http_status   INTEGER,
    found         INTEGER NOT NULL CHECK (found IN (0,1)),
    raw_json      TEXT,                     -- NULL for manual entries
    fetched_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX source_record_isbn ON source_record(query_isbn13, source);

-- Where each field value came from. One row per (entity, field).
CREATE TABLE field_provenance (
    entity       TEXT NOT NULL CHECK (entity IN ('work','edition','contributor')),
    entity_id    INTEGER NOT NULL,
    field        TEXT NOT NULL,
    record_id    INTEGER NOT NULL REFERENCES source_record(record_id),
    rule         TEXT,                      -- why this source won, e.g. 'manual_override'
    set_at       TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (entity, entity_id, field)
);

-- How each ISBN was obtained for a copy (barcode, typed, from the copyright page).
CREATE TABLE isbn_capture (
    copy_id      INTEGER PRIMARY KEY REFERENCES copy(copy_id) ON DELETE CASCADE,
    method       TEXT NOT NULL CHECK (method IN ('barcode','typed','none')),
    image_id     INTEGER REFERENCES image(image_id),
    raw_value    TEXT,                      -- exactly what was decoded or typed
    captured_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ───────────────────────── Convenience view ─────────────────────────

CREATE VIEW catalogue AS
SELECT c.copy_code,
       e.title,
       (SELECT group_concat(p.name, '; ')
          FROM work_contributor wc JOIN contributor p USING (contributor_id)
         WHERE wc.work_id = w.work_id AND wc.role = 'author') AS authors,
       e.publisher, e.publication_year, e.language, e.format, e.isbn13,
       c.condition, c.location, c.status
  FROM copy c
  JOIN edition e USING (edition_id)
  JOIN work w    USING (work_id);
