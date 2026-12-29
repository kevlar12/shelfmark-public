-- 0015: the wishlist. Books I want, not books I own, so they have tables of their own:
-- no list, count or export of the library has to know about them (decision D44).

CREATE TABLE wish (
    wish_id           INTEGER PRIMARY KEY AUTOINCREMENT,   -- a code is never used again
    wish_code         TEXT NOT NULL UNIQUE,   -- e.g. 'W0001'; names the photo folder
    -- the book, as the book form names things; people are one per line
    title             TEXT NOT NULL,
    subtitle          TEXT,
    authors           TEXT,
    translators       TEXT,
    illustrators      TEXT,
    language          TEXT,
    story_series      TEXT,
    story_number      TEXT,
    -- the edition
    exact             INTEGER NOT NULL DEFAULT 0 CHECK (exact IN (0, 1)),   -- 1: this edition only
    isbn13            TEXT CHECK (isbn13 IS NULL OR (length(isbn13) = 13 AND isbn13 NOT GLOB '*[^0-9]*')),
    publisher         TEXT,
    publication_year  INTEGER,
    format            TEXT CHECK (format IN ('hardback','paperback','mass_market','trade_paperback','other')),
    edition_statement TEXT,
    printing          TEXT,
    publisher_series  TEXT,
    publisher_number  TEXT,
    recognise         TEXT,                   -- how to tell it from other editions
    photo             TEXT,                   -- its cover, relative to <data_dir>/images/
    photo_sha256      TEXT,
    -- for me only: never shown to visitors
    status            TEXT NOT NULL DEFAULT 'wanted' CHECK (status IN ('wanted','ordered')),
    priority          TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('high','normal','someday')),
    max_price         REAL,
    currency          TEXT NOT NULL DEFAULT 'GBP',
    notes             TEXT,
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at        TEXT NOT NULL DEFAULT (datetime('now'))
);

-- A shop, typed once: a website, a bookshop, or both.
CREATE TABLE shop (
    shop_id  INTEGER PRIMARY KEY,
    name     TEXT NOT NULL UNIQUE COLLATE NOCASE,
    address  TEXT,
    notes    TEXT
);

-- Somewhere a wished-for book can be had: a product page, or a copy seen in a shop.
CREATE TABLE offer (
    offer_id      INTEGER PRIMARY KEY,
    wish_id       INTEGER NOT NULL REFERENCES wish(wish_id) ON DELETE CASCADE,
    shop_id       INTEGER NOT NULL REFERENCES shop(shop_id),
    url           TEXT CHECK (url IS NULL OR url LIKE 'http://%' OR url LIKE 'https://%'),  -- NULL: in a shop
    price         REAL,
    currency      TEXT NOT NULL DEFAULT 'GBP',
    seen_on       TEXT,                       -- when the price was right, ISO 8601
    condition     TEXT CHECK (condition IN ('fine','very_good','good','fair','poor')),
    photo         TEXT,
    photo_sha256  TEXT,
    on_hold       INTEGER NOT NULL DEFAULT 0 CHECK (on_hold IN (0, 1)),
    hold_until    TEXT,
    hold_name     TEXT,
    note          TEXT
);
CREATE INDEX offer_wish ON offer(wish_id);
CREATE INDEX offer_shop ON offer(shop_id);
