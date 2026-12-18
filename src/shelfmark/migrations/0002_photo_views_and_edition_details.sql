-- 0002: photo types for the web form, and edition details from the imprint page.

-- Edition details printed on the imprint (copyright) page.
ALTER TABLE edition ADD COLUMN edition_statement TEXT;   -- e.g. 'First edition', 'Gollancz SF Masterworks edition'
ALTER TABLE edition ADD COLUMN printing TEXT;            -- e.g. '5th printing', '10 9 8 7 6 5'

-- Photo types: 'copyright_page' becomes 'imprint', and 'barcode' is new.
-- SQLite cannot change a CHECK constraint in place, so the table is rebuilt.
CREATE TABLE image_new (
    image_id        INTEGER PRIMARY KEY,
    copy_id         INTEGER NOT NULL REFERENCES copy(copy_id) ON DELETE CASCADE,
    view            TEXT NOT NULL CHECK (view IN
                      ('front','back','spine','imprint','barcode','other')),
    path            TEXT NOT NULL UNIQUE,   -- relative to <data_dir>/images/
    sha256          TEXT NOT NULL,          -- of the stored file
    original_name   TEXT,                   -- file name as uploaded
    width           INTEGER,
    height          INTEGER,
    taken_at        TEXT,                   -- from EXIF, read before EXIF is removed
    added_at        TEXT NOT NULL DEFAULT (datetime('now'))
);

INSERT INTO image_new (image_id, copy_id, view, path, sha256, original_name, width, height, taken_at, added_at)
SELECT image_id, copy_id,
       CASE view WHEN 'copyright_page' THEN 'imprint' ELSE view END,
       path, sha256, original_name, width, height, taken_at, added_at
  FROM image;

DROP TABLE image;
ALTER TABLE image_new RENAME TO image;

-- At most one of each main view per copy; extras use 'other'.
CREATE UNIQUE INDEX image_one_per_main_view
    ON image(copy_id, view) WHERE view <> 'other';
CREATE INDEX image_sha256 ON image(sha256);
