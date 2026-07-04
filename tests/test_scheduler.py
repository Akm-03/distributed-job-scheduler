from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scheduler.db import connect, migrate
from scheduler.retry import retry_delay_seconds
from scheduler.service import (
    claim_job,
    complete_execution,
    create_job,
    create_project,
    create_queue,
    fail_execution,
    list_jobs,
    register,
    register_worker,
)


class SchedulerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "test.db")
        migrate(self.db_path)
        self.conn = connect(self.db_path)
        self.user = register(self.conn, "test@example.com", "password123", "Test Org")
        self.project = create_project(self.conn, self.user["org_id"], "Core", "")
        self.queue = create_queue(
            self.conn,
            self.user["org_id"],
            {"project_id": self.project["id"], "name": "jobs", "concurrency_limit": 1},
        )

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_retry_backoff_strategies(self) -> None:
        self.assertEqual(retry_delay_seconds("fixed", 3, 5, 60), 5)
        self.assertEqual(retry_delay_seconds("linear", 3, 5, 60), 15)
        self.assertEqual(retry_delay_seconds("exponential", 4, 5, 60), 40)
        self.assertEqual(retry_delay_seconds("exponential", 8, 5, 60), 60)

    def test_atomic_claim_prevents_duplicate_execution(self) -> None:
        create_job(self.conn, self.user["org_id"], {"queue_id": self.queue["id"], "type": "echo"})
        worker_a = register_worker(self.conn, "worker-a")
        worker_b = register_worker(self.conn, "worker-b")
        claimed: list[int] = []

        def attempt(worker_id: int) -> None:
            conn = connect(self.db_path)
            job = claim_job(conn, worker_id)
            if job:
                claimed.append(job["id"])
            conn.close()

        threads = [threading.Thread(target=attempt, args=(worker_a["id"],)), threading.Thread(target=attempt, args=(worker_b["id"],))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(claimed, [1])

    def test_failure_moves_to_dead_letter_after_max_attempts(self) -> None:
        job = create_job(
            self.conn,
            self.user["org_id"],
            {"queue_id": self.queue["id"], "type": "fail", "payload": {"message": "boom"}, "max_attempts": 1},
        )
        worker = register_worker(self.conn, "worker-a")
        claimed = claim_job(self.conn, worker["id"])
        fail_execution(self.conn, claimed, claimed["execution_id"], "boom", 10)
        stored = list_jobs(self.conn, self.user["org_id"], {"status": "dead"})["items"][0]
        dlq = self.conn.execute("SELECT * FROM dead_letter_queue WHERE job_id=?", (job["id"],)).fetchone()
        self.assertEqual(stored["status"], "dead")
        self.assertIsNotNone(dlq)

    def test_successful_job_records_execution(self) -> None:
        create_job(self.conn, self.user["org_id"], {"queue_id": self.queue["id"], "type": "echo"})
        worker = register_worker(self.conn, "worker-a")
        claimed = claim_job(self.conn, worker["id"])
        complete_execution(self.conn, claimed, claimed["execution_id"], 7)
        row = self.conn.execute("SELECT status, duration_ms FROM job_executions WHERE job_id=?", (claimed["id"],)).fetchone()
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["duration_ms"], 7)


if __name__ == "__main__":
    unittest.main()
