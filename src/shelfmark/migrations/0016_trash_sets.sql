-- 0016: box sets go to the recycle bin too.
-- Apart from trash, which needs a copy and an edition. A set has neither.
CREATE TABLE trash_set (
    set_id      INTEGER PRIMARY KEY,     -- the set's own id and code, not given to another set meanwhile
    set_code    TEXT NOT NULL UNIQUE,
    deleted_at  TEXT NOT NULL DEFAULT (datetime('now')),
    data_json   TEXT NOT NULL            -- the rows from box_set and image, and which books were in it
);
