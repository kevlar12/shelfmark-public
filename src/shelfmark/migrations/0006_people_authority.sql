-- 0006: people linked to Wikidata, their other names, and cached bios.
-- A person (contributor) can be linked to a Wikidata entry, which knows their names in
-- many languages (Homer, Homero, Homère…) and links to their Wikipedia articles.

ALTER TABLE contributor ADD COLUMN wikidata_id TEXT;      -- e.g. 'Q6691' (Homer)
CREATE UNIQUE INDEX contributor_wikidata ON contributor(wikidata_id) WHERE wikidata_id IS NOT NULL;

-- Other names a person goes by. A book or lookup naming any of them means this person.
CREATE TABLE contributor_name (
    contributor_id  INTEGER NOT NULL REFERENCES contributor(contributor_id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    source          TEXT NOT NULL CHECK (source IN ('wikidata', 'merge', 'manual')),
    PRIMARY KEY (contributor_id, name)
);
CREATE INDEX contributor_name_name ON contributor_name(name);

-- What Wikidata and Wikipedia said, kept so person pages load quickly and work offline.
CREATE TABLE authority_record (
    wikidata_id     TEXT PRIMARY KEY,
    entity_json     TEXT NOT NULL,       -- names, description, birth and death, Wikipedia page titles
    summaries_json  TEXT NOT NULL,       -- {"en": {"title", "extract", "url"}, "pt": {...}}
    fetched_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
