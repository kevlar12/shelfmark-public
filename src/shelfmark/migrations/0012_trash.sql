-- 0012: the recycle bin. A deleted book is moved here for a while, so it can be put back.
-- The row leaves the copy table, so no list, search or count has to know about the bin.
-- Its edition and work stay (see prune_orphans), and its photos stay on disk.
CREATE TABLE trash (
    copy_id     INTEGER PRIMARY KEY,     -- the copy's own id and code, not given to another book meanwhile
    copy_code   TEXT NOT NULL UNIQUE,
    edition_id  INTEGER NOT NULL REFERENCES edition(edition_id),
    deleted_at  TEXT NOT NULL DEFAULT (datetime('now')),
    data_json   TEXT NOT NULL            -- the rows from copy, image and isbn_capture, and the box set
);
CREATE INDEX trash_edition ON trash(edition_id);
