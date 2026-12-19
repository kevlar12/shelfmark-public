-- 0004: the National Library of Scotland catalogue as a lookup source.
-- source_record's CHECK lists the allowed sources, so the table is rebuilt with 'nls' added.
-- raw_json holds the MARC records as JSON (pymarc's as_dict form).

CREATE TABLE source_record_new (
    record_id     INTEGER PRIMARY KEY,
    source        TEXT NOT NULL CHECK (source IN
                    ('openlibrary','googlebooks','isbndb','nls','manual')),
    query_isbn13  TEXT,
    request_url   TEXT,
    http_status   INTEGER,
    found         INTEGER NOT NULL CHECK (found IN (0,1)),
    raw_json      TEXT,                     -- NULL for manual entries
    fetched_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

INSERT INTO source_record_new SELECT * FROM source_record;
DROP TABLE source_record;
ALTER TABLE source_record_new RENAME TO source_record;
CREATE INDEX source_record_isbn ON source_record(query_isbn13, source);
