-- 0017: box sets on the wishlist. A wish for a set is a wish like any other, with a list of its books.
ALTER TABLE wish ADD COLUMN is_set INTEGER NOT NULL DEFAULT 0 CHECK (is_set IN (0, 1));
ALTER TABLE wish ADD COLUMN contents TEXT;    -- the titles in the set, one per line
