-- An edition can have its own Wikidata entry too (e.g. Lourenço's Odisseia, Q140761857),
-- besides its work's (the Odyssey, Q35160). Entries cached in authority_record, as before.
ALTER TABLE edition ADD COLUMN wikidata_id TEXT;
