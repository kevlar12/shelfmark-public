-- Where a book is, in two levels: place (a house, a city) and location (the shelf or room).
-- Existing locations stay as they are; places start empty.
ALTER TABLE copy ADD COLUMN place TEXT;
ALTER TABLE box_set ADD COLUMN place TEXT;

-- Loans: who has it and since when (free text like acquired_date, optional).
-- Only kept while status is 'lent'. The place and location stay: where it comes back to.
ALTER TABLE copy ADD COLUMN lent_to TEXT;
ALTER TABLE copy ADD COLUMN lent_since TEXT;

-- Have I read this copy? (Goodreads keeps the reading log; this is just a flag.)
ALTER TABLE copy ADD COLUMN read INTEGER NOT NULL DEFAULT 0 CHECK (read IN (0, 1));
