# Making a release

A release gives a version a name (like 0.2.0), records what changed, and offers the
portable drive kit as a download, so people without Linux can make a drive.
Releases happen only when you choose; the server keeps following `main` as before.

## Version numbers

`MAJOR.MINOR.PATCH`, e.g. 0.2.0:
- **PATCH** (0.2.0 → 0.2.1): fixes only.
- **MINOR** (0.2.1 → 0.3.0): new features, nothing that existing users must change.
- **MAJOR**: big changes people must adapt to. Before 1.0.0, anything can still change.

The version lives in one place: `version = "..."` in `pyproject.toml`.

## Steps

1. **Set the version** in `pyproject.toml`, then update the lock file and test:
   ```sh
   uv lock
   uv run pytest -q
   git add -A && git commit -m "Release 0.2.0" && git push
   ```
2. **Tag the commit.** A tag is a permanent name for one commit; the release hangs on it:
   ```sh
   git tag -a v0.2.0 -m "ShelfMark 0.2.0"
   git push origin v0.2.0
   ```
3. **Build the drive kit** (into `dist/`, which git ignores):
   ```sh
   scripts/make-drive.sh --kit
   ```
   This makes `dist/ShelfMark-drive-kit-v0.2.0.zip` and its `.sha256` checksum file.
4. **Publish on GitHub:** the repository page → **Releases** → **Draft a new release**.
   - *Choose a tag:* `v0.2.0`
   - *Title:* `ShelfMark 0.2.0`
   - *Notes:* what changed (the template below)
   - *Attach:* drag in the zip and its `.sha256` file
   - **Publish release**. GitHub adds the source code as zip and tar.gz by itself.

   Or, with the GitHub command-line tool (`gh`):
   ```sh
   gh release create v0.2.0 dist/ShelfMark-drive-kit-v0.2.0.zip dist/ShelfMark-drive-kit-v0.2.0.zip.sha256 \
       --title "ShelfMark 0.2.0" --notes-file notes.md
   ```
5. **Check** the release page: the kit downloads, and its size looks right (about 90 MB).

## Notes template

```markdown
## What's new
- ...

## Portable drive
Download **ShelfMark-drive-kit-v0.2.0.zip**, unzip it, and copy everything in the folder
onto an exFAT USB drive. To update a drive, copy the new files over the old ones and choose
"Replace": the catalogue (ShelfMark-data) is never in the kit, so it isn't touched.
See READ ME FIRST.txt for the one-time warnings on Mac and Windows.

## Server
`git pull`, then `docker compose build && docker compose up -d web`.
```

## If something goes wrong

- **Wrong file attached, or a typo in the notes:** edit the release on GitHub; that's fine.
- **The tag is on the wrong commit:** delete the release and the tag (`git push --delete origin v0.2.0`,
  `git tag -d v0.2.0`), fix, and tag again. Do this only before anyone downloads it; after that,
  make a new version (0.2.1) instead: a published version should never change.
