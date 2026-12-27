"""Is the nightly cloud backup still working? scripts/cloud-backup.py leaves its status in
cloud-backup.json in the data folder; there is no such file when the backup isn't set up."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from shelfmark.config import Paths

WARN_AFTER = timedelta(days=3)       # a night or two can fail without a fuss


def warning(paths: Paths, now: datetime | None = None) -> str | None:
    """What to tell the person when the backup hasn't worked for days, or None."""
    try:
        status = json.loads((paths.data_dir / "cloud-backup.json").read_text(encoding="utf-8"))
        last_ok = datetime.fromisoformat(status["last_ok"]) if status.get("last_ok") else None
        problem = status.get("problem")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, AttributeError):
        return "The cloud backup's status can't be read. On the server, run scripts/cloud-backup.py status."
    if last_ok and (now or datetime.now(timezone.utc)) - last_ok < WARN_AFTER:
        return None
    since = f"hasn't worked since {last_ok.day} {last_ok:%B %Y}" if last_ok else "hasn't worked yet"
    return f"The cloud backup {since}. {problem or 'On the server, run scripts/cloud-backup.py run to see why.'}"
