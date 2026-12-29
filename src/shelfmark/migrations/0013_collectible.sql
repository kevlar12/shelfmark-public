-- Is this copy a collectible? A flag of my own, like read: it belongs to the copy, not the edition,
-- as one copy may be special (signed, numbered) and another of the same edition not.
ALTER TABLE copy ADD COLUMN collectible INTEGER NOT NULL DEFAULT 0 CHECK (collectible IN (0, 1));
