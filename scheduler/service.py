from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .auth import hash_password, verify_password
from .cron import next_run_from_cron, parse_utc, to_utc_string
from .db import connect, rows_to_dicts
from .retry import retry_delay_seconds


class AppError(Exception):
    def __init__(self, status: int, message: str, code: str = "error"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def _json(data: Any) -> str:
    return json.dumps(data or {}, separators=(",", ":"))


def register(conn: sqlite3.Connection, email: str, password: str, organization: str) -> dict:
    if not email or "@" not in email:
        raise AppError(422, "valid email is required", "validation_error")
    if len(password) < 8:
        raise AppError(422, "password must be at least 8 characters", "validation_error")
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR IGNORE INTO organizations(name) VALUES (?)", (organization,))
        org = conn.execute("SELECT * FROM organizations WHERE name = ?", (organization,)).fetchone()
        conn.execute(
            "INSERT INTO users(org_id, email, password_hash, role) VALUES (?,?,?,?)",
            (org["id"], email.lower(), hash_password(password), "admin"),
        )
        user = conn.execute("SELECT id, org_id, email, role FROM users WHERE email = ?", (email.lower(),)).fetchone()
        conn.commit()
        return dict(user)
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise AppError(409, "email already exists", "conflict") from exc


def login(conn: sqlite3.Connection, email: str, password: str) -> dict:
    user = conn.execute("SELECT * FROM users WHERE email = ?", (email.lower(),)).fetchone()
    if not user or not verify_password(password, user["password_hash"]):
        raise AppError(401, "invalid credentials", "unauthorized")
    return {"id": user["id"], "org_id": user["org_id"], "email": user["email"], "role": user["role"]}


def list_projects(conn: sqlite3.Connection, org_id: int) -> list[dict]:
    return rows_to_dicts(conn.execute("SELECT * FROM projects WHERE org_id = ? ORDER BY id DESC", (org_id,)))


def create_project(conn: sqlite3.Connection, org_id: int, name: str, description: str = "") -> dict:
    try:
        cur = conn.execute(
            "INSERT INTO projects(org_id, name, description) VALUES (?,?,?) RETURNING *",
            (org_id, name, description),
        )
        return dict(cur.fetchone())
    except sqlite3.IntegrityError as exc:
        raise AppError(409, "project already exists", "conflict") from exc


def list_retry_policies(conn: sqlite3.Connection) -> list[dict]:
    return rows_to_dicts(conn.execute("SELECT * FROM retry_policies ORDER BY id"))


def create_queue(conn: sqlite3.Connection, org_id: int, data: dict) -> dict:
    project = conn.execute("SELECT * FROM projects WHERE id = ? AND org_id = ?", (data.get("project_id"), org_id)).fetchone()
    if not project:
        raise AppError(404, "project not found", "not_found")
    retry_policy_id = data.get("retry_policy_id") or 1
    try:
        cur = conn.execute(
            """
            INSERT INTO queues(project_id, retry_policy_id, name, priority, concurrency_limit)
            VALUES (?,?,?,?,?) RETURNING *
            """,
            (
                project["id"],
                retry_policy_id,
                data["name"],
                int(data.get("priority", 0)),
                int(data.get("concurrency_limit", 1)),
            ),
        )
        return dict(cur.fetchone())
    except sqlite3.IntegrityError as exc:
        raise AppError(409, "queue already exists or retry policy missing", "conflict") from exc


def list_queues(conn: sqlite3.Connection, org_id: int) -> list[dict]:
    return rows_to_dicts(
        conn.execute(
            """
            SELECT q.*, p.name AS project_name,
              SUM(CASE WHEN j.status IN ('queued','scheduled') THEN 1 ELSE 0 END) AS pending_jobs,
              SUM(CASE WHEN j.status = 'running' THEN 1 ELSE 0 END) AS running_jobs,
              SUM(CASE WHEN j.status = 'dead' THEN 1 ELSE 0 END) AS dead_jobs
            FROM queues q
            JOIN projects p ON p.id = q.project_id
            LEFT JOIN jobs j ON j.queue_id = q.id
            WHERE p.org_id = ?
            GROUP BY q.id
            ORDER BY q.priority DESC, q.id DESC
            """,
            (org_id,),
        )
    )


def set_queue_paused(conn: sqlite3.Connection, org_id: int, queue_id: int, paused: bool) -> dict:
    row = conn.execute(
        """
        UPDATE queues SET paused = ?
        WHERE id = ? AND project_id IN (SELECT id FROM projects WHERE org_id = ?)
        RETURNING *
        """,
        (1 if paused else 0, queue_id, org_id),
    ).fetchone()
    if not row:
        raise AppError(404, "queue not found", "not_found")
    return dict(row)


def create_job(conn: sqlite3.Connection, org_id: int, data: dict) -> dict:
    queue = conn.execute(
        """
        SELECT q.*, rp.max_attempts FROM queues q
        JOIN projects p ON p.id = q.project_id
        JOIN retry_policies rp ON rp.id = q.retry_policy_id
        WHERE q.id = ? AND p.org_id = ?
        """,
        (data.get("queue_id"), org_id),
    ).fetchone()
    if not queue:
        raise AppError(404, "queue not found", "not_found")
    run_at = data.get("run_at")
    schedule_type = data.get("schedule_type", "immediate")
    cron_expr = data.get("cron_expr")
    if schedule_type == "delayed":
        run_at = to_utc_string(datetime.now(timezone.utc) + timedelta(seconds=int(data.get("delay_seconds", 0))))
    elif schedule_type == "cron":
        if not cron_expr:
            raise AppError(422, "cron_expr is required for recurring jobs", "validation_error")
        run_at = to_utc_string(next_run_from_cron(cron_expr))
    elif run_at:
        run_at = to_utc_string(parse_utc(run_at))
    else:
        run_at = to_utc_string(datetime.now(timezone.utc))
    status = "queued" if parse_utc(run_at) <= datetime.now(timezone.utc) else "scheduled"
    try:
        cur = conn.execute(
            """
            INSERT INTO jobs(queue_id, type, payload, status, priority, idempotency_key, run_at, cron_expr, batch_id, max_attempts)
            VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING *
            """,
            (
                queue["id"],
                data.get("type", "echo"),
                _json(data.get("payload")),
                status,
                int(data.get("priority", queue["priority"])),
                data.get("idempotency_key"),
                run_at,
                cron_expr,
                data.get("batch_id"),
                int(data.get("max_attempts", queue["max_attempts"])),
            ),
        )
        job = dict(cur.fetchone())
        if status == "scheduled":
            conn.execute(
                "INSERT INTO scheduled_jobs(job_id, schedule_type, expression, next_run_at) VALUES (?,?,?,?)",
                (job["id"], "cron" if cron_expr else schedule_type, cron_expr, run_at),
            )
        log_job(conn, job["id"], None, "INFO", f"job created with status={status}")
        return job
    except sqlite3.IntegrityError as exc:
        raise AppError(409, "duplicate idempotency key for queue", "conflict") from exc


def create_batch(conn: sqlite3.Connection, org_id: int, data: dict) -> dict:
    batch_id = data.get("batch_id") or str(uuid.uuid4())
    jobs = []
    for item in data.get("jobs", []):
        merged = {**item, "queue_id": data["queue_id"], "batch_id": batch_id}
        jobs.append(create_job(conn, org_id, merged))
    return {"batch_id": batch_id, "jobs": jobs}


def list_jobs(conn: sqlite3.Connection, org_id: int, query: dict) -> dict:
    filters = ["p.org_id = ?"]
    args: list[Any] = [org_id]
    for key in ("queue_id", "status", "batch_id"):
        if query.get(key):
            filters.append(f"j.{key} = ?")
            args.append(query[key])
    limit = min(int(query.get("limit", 50)), 200)
    offset = max(int(query.get("offset", 0)), 0)
    where = " AND ".join(filters)
    total = conn.execute(
        f"SELECT COUNT(*) AS n FROM jobs j JOIN queues q ON q.id=j.queue_id JOIN projects p ON p.id=q.project_id WHERE {where}",
        args,
    ).fetchone()["n"]
    rows = conn.execute(
        f"""
        SELECT j.*, q.name AS queue_name, p.name AS project_name
        FROM jobs j JOIN queues q ON q.id=j.queue_id JOIN projects p ON p.id=q.project_id
        WHERE {where}
        ORDER BY j.created_at DESC LIMIT ? OFFSET ?
        """,
        [*args, limit, offset],
    )
    return {"items": rows_to_dicts(rows), "total": total, "limit": limit, "offset": offset}


def get_job_detail(conn: sqlite3.Connection, org_id: int, job_id: int) -> dict:
    job = conn.execute(
        """
        SELECT j.* FROM jobs j
        JOIN queues q ON q.id=j.queue_id JOIN projects p ON p.id=q.project_id
        WHERE j.id=? AND p.org_id=?
        """,
        (job_id, org_id),
    ).fetchone()
    if not job:
        raise AppError(404, "job not found", "not_found")
    return {
        "job": dict(job),
        "executions": rows_to_dicts(conn.execute("SELECT * FROM job_executions WHERE job_id=? ORDER BY id", (job_id,))),
        "logs": rows_to_dicts(conn.execute("SELECT * FROM job_logs WHERE job_id=? ORDER BY id", (job_id,))),
    }


def retry_dead_job(conn: sqlite3.Connection, org_id: int, job_id: int) -> dict:
    row = conn.execute(
        """
        UPDATE jobs SET status='queued', attempts=0, last_error=NULL, claimed_by=NULL,
          run_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
        WHERE id=? AND status IN ('failed','dead')
          AND queue_id IN (SELECT q.id FROM queues q JOIN projects p ON p.id=q.project_id WHERE p.org_id=?)
        RETURNING *
        """,
        (job_id, org_id),
    ).fetchone()
    if not row:
        raise AppError(404, "failed/dead job not found", "not_found")
    log_job(conn, job_id, None, "INFO", "job manually retried")
    return dict(row)


def register_worker(conn: sqlite3.Connection, name: str) -> dict:
    conn.execute(
        """
        INSERT INTO workers(name, status) VALUES (?, 'online')
        ON CONFLICT(name) DO UPDATE SET status='online', last_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
        """,
        (name,),
    )
    return dict(conn.execute("SELECT * FROM workers WHERE name=?", (name,)).fetchone())


def heartbeat(conn: sqlite3.Connection, worker_id: int, active_jobs: int, capacity: int) -> None:
    conn.execute("UPDATE workers SET status='online', last_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (worker_id,))
    conn.execute("INSERT INTO worker_heartbeats(worker_id, active_jobs, capacity) VALUES (?,?,?)", (worker_id, active_jobs, capacity))


def drain_worker(conn: sqlite3.Connection, worker_id: int) -> None:
    conn.execute("UPDATE workers SET status='draining', last_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (worker_id,))


def offline_worker(conn: sqlite3.Connection, worker_id: int) -> None:
    conn.execute("UPDATE workers SET status='offline', last_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (worker_id,))


def promote_scheduled(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        """
        UPDATE jobs SET status='queued', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
        WHERE status='scheduled' AND run_at <= strftime('%Y-%m-%dT%H:%M:%fZ','now')
        """
    )
    return cur.rowcount


def claim_job(conn: sqlite3.Connection, worker_id: int) -> dict | None:
    promote_scheduled(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            """
            SELECT j.id
            FROM jobs j JOIN queues q ON q.id=j.queue_id
            WHERE j.status='queued'
              AND j.run_at <= strftime('%Y-%m-%dT%H:%M:%fZ','now')
              AND q.paused=0
              AND (
                SELECT COUNT(*) FROM jobs r
                WHERE r.queue_id=q.id AND r.status IN ('claimed','running')
              ) < q.concurrency_limit
            ORDER BY q.priority DESC, j.priority DESC, j.created_at ASC
            LIMIT 1
            """
        ).fetchone()
        if not row:
            conn.rollback()
            return None
        job = conn.execute(
            """
            UPDATE jobs SET status='claimed', claimed_by=?, claimed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
              attempts=attempts+1, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE id=? AND status='queued'
            RETURNING *
            """,
            (worker_id, row["id"]),
        ).fetchone()
        if not job:
            conn.rollback()
            return None
        execution = conn.execute(
            "INSERT INTO job_executions(job_id, worker_id, attempt, status) VALUES (?,?,?,'claimed') RETURNING *",
            (job["id"], worker_id, job["attempts"]),
        ).fetchone()
        log_job(conn, job["id"], execution["id"], "INFO", f"claimed by worker {worker_id}")
        conn.commit()
        result = dict(job)
        result["execution_id"] = execution["id"]
        return result
    except Exception:
        conn.rollback()
        raise


def start_execution(conn: sqlite3.Connection, job_id: int, execution_id: int) -> None:
    conn.execute(
        """
        UPDATE jobs SET status='running', started_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?
        """,
        (job_id,),
    )
    conn.execute(
        "UPDATE job_executions SET status='running', started_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
        (execution_id,),
    )


def complete_execution(conn: sqlite3.Connection, job: dict, execution_id: int, duration_ms: int) -> None:
    conn.execute(
        """
        UPDATE jobs SET status='completed', completed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
          updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?
        """,
        (job["id"],),
    )
    conn.execute(
        """
        UPDATE job_executions SET status='completed', finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), duration_ms=?
        WHERE id=?
        """,
        (duration_ms, execution_id),
    )
    log_job(conn, job["id"], execution_id, "INFO", "job completed")
    if job.get("cron_expr"):
        next_run = to_utc_string(next_run_from_cron(job["cron_expr"]))
        conn.execute(
            """
            INSERT INTO jobs(queue_id, type, payload, status, priority, run_at, cron_expr, batch_id, max_attempts)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (job["queue_id"], job["type"], job["payload"], "scheduled", job["priority"], next_run, job["cron_expr"], job["batch_id"], job["max_attempts"]),
        )


def fail_execution(conn: sqlite3.Connection, job: dict, execution_id: int, error: str, duration_ms: int) -> None:
    policy = conn.execute(
        """
        SELECT rp.* FROM retry_policies rp
        JOIN queues q ON q.retry_policy_id=rp.id
        WHERE q.id=?
        """,
        (job["queue_id"],),
    ).fetchone()
    conn.execute(
        """
        UPDATE job_executions SET status='failed', finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), duration_ms=?, error=?
        WHERE id=?
        """,
        (duration_ms, error, execution_id),
    )
    if job["attempts"] < job["max_attempts"]:
        delay = retry_delay_seconds(policy["strategy"], job["attempts"], policy["base_delay_seconds"], policy["max_delay_seconds"])
        run_at = to_utc_string(datetime.now(timezone.utc) + timedelta(seconds=delay))
        conn.execute(
            """
            UPDATE jobs SET status='scheduled', run_at=?, last_error=?, claimed_by=NULL,
              updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?
            """,
            (run_at, error, job["id"]),
        )
        conn.execute(
            "INSERT INTO scheduled_jobs(job_id, schedule_type, expression, next_run_at) VALUES (?,?,?,?)",
            (job["id"], "delayed", f"retry after {delay}s", run_at),
        )
        log_job(conn, job["id"], execution_id, "WARN", f"attempt failed; retry scheduled in {delay}s: {error}")
    else:
        conn.execute(
            """
            UPDATE jobs SET status='dead', last_error=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?
            """,
            (error, job["id"]),
        )
        conn.execute(
            "INSERT INTO dead_letter_queue(job_id, queue_id, reason, failed_attempts, payload_snapshot) VALUES (?,?,?,?,?)",
            (job["id"], job["queue_id"], error, job["attempts"], job["payload"]),
        )
        log_job(conn, job["id"], execution_id, "ERROR", f"job moved to dead letter queue: {error}")


def log_job(conn: sqlite3.Connection, job_id: int, execution_id: int | None, level: str, message: str) -> None:
    conn.execute(
        "INSERT INTO job_logs(job_id, execution_id, level, message) VALUES (?,?,?,?)",
        (job_id, execution_id, level, message),
    )


def metrics(conn: sqlite3.Connection, org_id: int) -> dict:
    statuses = rows_to_dicts(
        conn.execute(
            """
            SELECT j.status, COUNT(*) AS count
            FROM jobs j JOIN queues q ON q.id=j.queue_id JOIN projects p ON p.id=q.project_id
            WHERE p.org_id=?
            GROUP BY j.status
            """,
            (org_id,),
        )
    )
    throughput = rows_to_dicts(
        conn.execute(
            """
            SELECT substr(completed_at, 1, 16) AS minute, COUNT(*) AS completed
            FROM jobs j JOIN queues q ON q.id=j.queue_id JOIN projects p ON p.id=q.project_id
            WHERE p.org_id=? AND j.status='completed'
            GROUP BY substr(completed_at, 1, 16)
            ORDER BY minute DESC LIMIT 30
            """,
            (org_id,),
        )
    )
    workers = rows_to_dicts(conn.execute("SELECT * FROM workers ORDER BY last_seen_at DESC"))
    dead = rows_to_dicts(conn.execute("SELECT * FROM dead_letter_queue ORDER BY id DESC LIMIT 50"))
    return {"status_counts": statuses, "throughput": throughput, "workers": workers, "dead_letter": dead}


def run_builtin_job(job: dict) -> None:
    payload = json.loads(job["payload"] or "{}")
    job_type = job["type"]
    if job_type == "echo":
        return
    if job_type == "sleep":
        time.sleep(min(float(payload.get("seconds", 1)), 10))
        return
    if job_type == "fail":
        raise RuntimeError(payload.get("message", "requested failure"))
    if job_type == "fail_n_times":
        fail_until = int(payload.get("fail_until_attempt", 1))
        if int(job["attempts"]) <= fail_until:
            raise RuntimeError(f"intentional failure through attempt {fail_until}")
        return
    raise RuntimeError(f"unknown job type: {job_type}")
