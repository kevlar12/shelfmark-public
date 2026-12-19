-- 0003: box sets.
-- A box set is a physical thing I own, like a copy: it has its own code (S0001),
-- photos, ISBN and location. Copies can belong to one set, at a position in it.
-- The set's location is the location of every book in it.

CREATE TABLE box_set (
    set_id            INTEGER PRIMARY KEY,
    set_code          TEXT NOT NULL UNIQUE,   -- e.g. 'S0001'
    title             TEXT NOT NULL,
    subtitle          TEXT,
    isbn13            TEXT,                   -- the set's own ISBN, if it has one
    publisher         TEXT,
    publication_year  INTEGER,
    location          TEXT,
    notes             TEXT,
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at        TEXT NOT NULL DEFAULT (datetime('now'))
);

ALTER TABLE copy ADD COLUMN set_id INTEGER REFERENCES box_set(set_id) ON DELETE SET NULL;
ALTER TABLE copy ADD COLUMN set_position INTEGER;     -- 1, 2, 3… within the set

-- Photos now belong to a copy or to a set (exactly one).
CREATE TABLE image_new (
    image_id        INTEGER PRIMARY KEY,
    copy_id         INTEGER REFERENCES copy(copy_id) ON DELETE CASCADE,
    set_id          INTEGER REFERENCES box_set(set_id) ON DELETE CASCADE,
    view            TEXT NOT NULL CHECK (view IN
                      ('front','back','spine','imprint','barcode','other')),
    path            TEXT NOT NULL UNIQUE,   -- relative to <data_dir>/images/
    sha256          TEXT NOT NULL,
    original_name   TEXT,
    width           INTEGER,
    height          INTEGER,
    taken_at        TEXT,
    added_at        TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK ((copy_id IS NULL) <> (set_id IS NULL))
);

INSERT INTO image_new (image_id, copy_id, view, path, sha256, original_name, width, height, taken_at, added_at)
SELECT image_id, copy_id, view, path, sha256, original_name, width, height, taken_at, added_at FROM image;

DROP TABLE image;
ALTER TABLE image_new RENAME TO image;

CREATE UNIQUE INDEX image_one_per_main_view ON image(copy_id, view) WHERE view <> 'other' AND copy_id IS NOT NULL;
CREATE UNIQUE INDEX set_image_one_per_main_view ON image(set_id, view) WHERE view <> 'other' AND set_id IS NOT NULL;
CREATE INDEX image_sha256 ON image(sha256);
CREATE INDEX copy_set ON copy(set_id);
