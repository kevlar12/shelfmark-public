-- 0014: several editions can have the same ISBN, because publishers reuse them.
-- SQLite cannot drop a UNIQUE rule in place, so the edition table is rebuilt without it,
-- with every row and id as it was. The view that reads it is made again too.

DROP VIEW catalogue;

CREATE TABLE edition_new (
    edition_id        INTEGER PRIMARY KEY,
    work_id           INTEGER NOT NULL REFERENCES work(work_id),
    isbn13            TEXT,                 -- normalised, digits only; NULL if none; not unique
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
    edition_statement TEXT,
    printing          TEXT,
    about             TEXT,
    wikidata_id       TEXT,
    sort_title        TEXT,
    CHECK (isbn13 IS NULL OR (length(isbn13) = 13 AND isbn13 NOT GLOB '*[^0-9]*'))
);

INSERT INTO edition_new (edition_id, work_id, isbn13, isbn10, title, subtitle, publisher, imprint,
                         publication_year, language, format, pages, notes, created_at, updated_at,
                         edition_statement, printing, about, wikidata_id, sort_title)
SELECT edition_id, work_id, isbn13, isbn10, title, subtitle, publisher, imprint,
       publication_year, language, format, pages, notes, created_at, updated_at,
       edition_statement, printing, about, wikidata_id, sort_title
  FROM edition;

DROP TABLE edition;
ALTER TABLE edition_new RENAME TO edition;
CREATE INDEX edition_isbn13 ON edition(isbn13) WHERE isbn13 IS NOT NULL;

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
