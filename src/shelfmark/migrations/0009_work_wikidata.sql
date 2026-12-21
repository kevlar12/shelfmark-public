-- A work can be linked to its Wikidata entry (e.g. the Odyssey, Q35160). The entry and its
-- Wikipedia summaries are cached in authority_record, as for people. Not unique: two works
-- here may turn out to be the same work (a translation and the original) until merged.
ALTER TABLE work ADD COLUMN wikidata_id TEXT;
CREATE INDEX work_wikidata ON work(wikidata_id) WHERE wikidata_id IS NOT NULL;
