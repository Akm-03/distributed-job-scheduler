from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Iterable

from .config import database_url


SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS organizations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'admin' CHECK (role IN ('admin','operator','viewer')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(org_id, name)
);

CREATE TABLE IF NOT EXISTS retry_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    strategy TEXT NOT NULL CHECK (strategy IN ('fixed','linear','exponential')),
    max_attempts INTEGER NOT NULL CHECK (max_attempts >= 1),
    base_delay_seconds INTEGER NOT NULL CHECK (base_delay_seconds >= 0),
    max_delay_seconds INTEGER NOT NULL CHECK (max_delay_seconds >= 0)
);

CREATE TABLE IF NOT EXISTS queues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    retry_policy_id INTEGER NOT NULL REFERENCES retry_policies(id),
    name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    concurrency_limit INTEGER NOT NULL DEFAULT 1 CHECK (concurrency_limit >= 1),
    paused INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(project_id, name)
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id INTEGER NOT NULL REFERENCES queues(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('queued','scheduled','claimed','running','completed','failed','dead')),
    priority INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT,
    run_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    cron_expr TEXT,
    batch_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    claimed_by INTEGER REFERENCES workers(id) ON DELETE SET NULL,
    claimed_at TEXT,
    started_at TEXT,
    completed_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(queue_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS job_executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    worker_id INTEGER REFERENCES workers(id) ON DELETE SET NULL,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('claimed','running','completed','failed')),
    started_at TEXT,
    finished_at TEXT,
    duration_ms INTEGER,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS job_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    execution_id INTEGER REFERENCES job_executions(id) ON DELETE CASCADE,
    level TEXT NOT NULL CHECK (level IN ('DEBUG','INFO','WARN','ERROR')),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    schedule_type TEXT NOT NULL CHECK (schedule_type IN ('delayed','scheduled','cron')),
    expression TEXT,
    next_run_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS workers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('starting','online','draining','offline')),
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS worker_heartbeats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    worker_id INTEGER NOT NULL REFERENCES workers(id) ON DELETE CASCADE,
    active_jobs INTEGER NOT NULL DEFAULT 0,
    capacity INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS dead_letter_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    queue_id INTEGER NOT NULL REFERENCES queues(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL,
    payload_snapshot TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_jobs_claimable
ON jobs(status, run_at, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_queue_status ON jobs(queue_id, status);
CREATE INDEX IF NOT EXISTS idx_executions_job ON job_executions(job_id, attempt);
CREATE INDEX IF NOT EXISTS idx_logs_job ON job_logs(job_id, created_at);
CREATE INDEX IF NOT EXISTS idx_workers_last_seen ON workers(status, last_seen_at);
"""


SEED_SQL = """
INSERT OR IGNORE INTO retry_policies(name, strategy, max_attempts, base_delay_seconds, max_delay_seconds)
VALUES
('default-exponential', 'exponential', 3, 5, 300),
('fast-fixed', 'fixed', 5, 2, 30),
('linear-standard', 'linear', 4, 10, 120);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    requested = _normalize_db_path(path or database_url())
    candidates = [requested]
    if path is None:
        candidates.append(Path(tempfile.gettempdir()) / "distributed_job_scheduler" / "scheduler.db")

    last_error: Exception | None = None
    for candidate in candidates:
        try:
            conn = _open_sqlite(candidate)
            break
        except (OSError, sqlite3.OperationalError) as exc:
            last_error = exc
    else:
        raise sqlite3.OperationalError(f"unable to open database file at {requested}: {last_error}")

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _normalize_db_path(value: str | Path) -> Path:
    expanded = Path(os.path.expanduser(os.path.expandvars(str(value))))
    if expanded.exists() and expanded.is_dir():
        return expanded / "scheduler.db"
    if str(value).endswith(("\\", "/")):
        return expanded / "scheduler.db"
    return expanded


def _open_sqlite(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(db_path, timeout=30, isolation_level=None, check_same_thread=False)


def migrate(path: str | None = None) -> None:
    conn = connect(path)
    try:
        conn.executescript(SCHEMA)
        conn.executescript(SEED_SQL)
    finally:
        conn.close()


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list[dict]:
    return [dict(row) for row in rows]
