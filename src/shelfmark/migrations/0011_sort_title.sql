-- How an edition's title files, when the usual rule (skip a leading article in the
-- edition's language) isn't right. Optional; filled from PORBASE's non-sort markers.
ALTER TABLE edition ADD COLUMN sort_title TEXT;
