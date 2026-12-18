# shelfmark

A personal catalogue of the physical books I own.

Each book gets three photos: front, back and spine.
The ISBN is read from the barcode in the back photo.
Book details are then looked up in open sources.
Everything goes into one SQLite file, with the photos next to it.

> **Status:** concept stage. No code yet.
> The design lives in [`docs/`](docs/).

## Why

- To know what I own, in which edition, and where it is.
- To track series and publisher collections (for example, SF Masterworks).
- To keep a visual record of each copy, not just its metadata.

## Core ideas

- **The copy is the record.** An ISBN names an edition, not my book.
  My own data (condition, where I bought it, photos) belongs to the copy.
- **Photos first, metadata second.** Photos are the source of truth for what I hold.
  API data fills in the details.
- **Keep the evidence.** Every API response is stored raw, with its source and date.
  Each field remembers where its value came from.
- **Free sources first.** Open Library, then Google Books.
  ISBNdb only as an optional, paid fallback.

## Documents

| File | What it covers |
|---|---|
| [docs/concept.md](docs/concept.md) | Goals, scope, workflow, architecture, roadmap |
| [docs/data-model.md](docs/data-model.md) | Entities, relationships, provenance |
| [docs/decisions.md](docs/decisions.md) | Decisions made so far, and open questions |
| [src/shelfmark/migrations/0001_initial.sql](src/shelfmark/migrations/0001_initial.sql) | Draft SQLite schema |

## Licence

Private repository. All rights reserved for now.
A licence will be chosen if the project goes public.
