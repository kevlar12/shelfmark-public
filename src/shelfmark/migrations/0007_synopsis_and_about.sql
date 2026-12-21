-- "About this edition": what makes an edition distinct (translation, introduction,
-- illustrations, binding). Often a publisher's blurb to start with.
ALTER TABLE edition ADD COLUMN about TEXT;

-- What the book is about, once per work and language, shared by every edition in that
-- language. language is the edition's code (eng, por, ...) or 'und' when it has none.
CREATE TABLE work_synopsis (
    work_id     INTEGER NOT NULL REFERENCES work(work_id) ON DELETE CASCADE,
    language    TEXT NOT NULL,
    text        TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('manual','googlebooks','openlibrary','wikipedia')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (work_id, language)
);
