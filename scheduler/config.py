from __future__ import annotations

import os
import tempfile
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
DEFAULT_DB_PATH = DATA_DIR / "scheduler.db"


def database_url() -> str:
    explicit = os.environ.get("SCHEDULER_DB")
    if explicit:
        return os.path.expandvars(explicit)

    candidates = [Path(tempfile.gettempdir()) / "distributed_job_scheduler" / "scheduler.db"]
    if len(BASE_DIR.parents) >= 2:
        candidates.append(BASE_DIR.parents[1] / "work" / "distributed_job_scheduler" / "scheduler.db")
    candidates.append(DEFAULT_DB_PATH)

    for candidate in candidates:
        if _parent_is_writable(candidate.parent):
            return str(candidate)
    return str(DEFAULT_DB_PATH)


def _parent_is_writable(parent: Path) -> bool:
    try:
        parent.mkdir(parents=True, exist_ok=True)
        probe = parent / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def auth_secret() -> bytes:
    return os.environ.get("SCHEDULER_SECRET", "dev-secret-change-me").encode("utf-8")


def now_utc_sql() -> str:
    return "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
