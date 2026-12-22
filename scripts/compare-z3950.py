"""Compare the old yaz route with the new Python Z39.50 client, on real books.

For books in the catalogue, asks PORBASE (Portuguese ISBNs) or NLS (the others)
both ways, and compares what shelfmark would fill in from the answers:

    old: yaz-client fetches the records, yaz-marcdump converts ISO 5426 (PORBASE)
    new: shelfmark.core.z3950 and shelfmark.core.iso5426

Needs yaz on this computer (only for the old route) and internet access.
Read-only: it changes nothing in the catalogue. One request a second, to be polite.

    uv run python scripts/compare-z3950.py /home/<user>/shelfmark-data --limit 20
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from shelfmark.config import get_paths
from shelfmark.core import nls, porbase


def old_search(pqf: str, server: str, syntax: str, charset: str | None, limit: int = nls.MAX_RECORDS) -> bytes:
    """The route shelfmark used before: yaz-client, then yaz-marcdump for ISO 5426."""
    commands = [f"format {syntax}", f"find {pqf}"] + [f"show {n}" for n in range(1, limit + 1)] + ["quit"]
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "records.mrc"
        subprocess.run(["yaz-client", "-m", str(out), server], input="\n".join(commands) + "\n",
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=nls.TIMEOUT)
        if not out.exists():
            return b""
        data = out.read_bytes()
        if charset:
            data = subprocess.run(["yaz-marcdump", "-f", charset, "-t", "UTF-8", "-o", "marc", str(out)],
                                  capture_output=True, timeout=nls.TIMEOUT).stdout
        return data


def values(isbn13: str, records) -> list[dict]:
    module = porbase if porbase.is_portuguese(isbn13) else nls
    return [module.to_values(r) for r in records if isbn13 in module.record_isbns(r)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data_dir", help="the catalogue's data folder (DATA_DIR in .env)")
    parser.add_argument("--limit", type=int, default=20, help="books per catalogue (default 20)")
    args = parser.parse_args()
    if not (shutil.which("yaz-client") and shutil.which("yaz-marcdump")):
        print("yaz is needed for the old route: sudo apt install yaz")
        return 2
    db = sqlite3.connect(f"file:{get_paths(args.data_dir).db}?mode=ro", uri=True)
    isbns = [r[0] for r in db.execute("SELECT DISTINCT isbn13 FROM edition WHERE isbn13 IS NOT NULL ORDER BY isbn13")]
    portuguese = [i for i in isbns if porbase.is_portuguese(i)][:args.limit]
    others = [i for i in isbns if not porbase.is_portuguese(i)][:args.limit]

    same = differ = errors = empty = 0
    for isbn13 in portuguese + others:
        pt = porbase.is_portuguese(isbn13)
        label = f"{'PORBASE' if pt else 'NLS':8} {isbn13}"
        pqf = f"@attr 1=7 {isbn13}"
        try:
            old = values(isbn13, nls.read_records(old_search(pqf, porbase.SERVER if pt else nls.SERVER,
                                                            "unimarc" if pt else "usmarc",
                                                            "ISO5426" if pt else None)))
            time.sleep(1)
            new = values(isbn13, porbase.by_isbn(isbn13) if pt else nls.by_isbn(isbn13))
        except Exception as exc:                     # report and go on
            errors += 1
            print(f"{label}  ERROR  {exc}")
            continue
        finally:
            time.sleep(1)
        if old == new:
            if old:
                same += 1
                print(f"{label}  same   ({len(old)} record{'s' if len(old) != 1 else ''}: {old[0].get('title')})")
            else:
                empty += 1
                print(f"{label}  same   (not in this catalogue)")
        else:
            differ += 1
            print(f"{label}  DIFFERENT")
            for i, (a, b) in enumerate(zip(old, new)):
                for key in sorted(set(a) | set(b)):
                    if a.get(key) != b.get(key):
                        print(f"    record {i + 1} {key}:\n      old {a.get(key)!r}\n      new {b.get(key)!r}")
            if len(old) != len(new):
                print(f"    old found {len(old)} records, new found {len(new)}")
    print(f"\n{same} the same, {empty} found by neither, {differ} different, {errors} errors")
    return 1 if differ or errors else 0


if __name__ == "__main__":
    sys.exit(main())
