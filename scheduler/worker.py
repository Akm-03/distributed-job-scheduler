from __future__ import annotations

import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

from .db import connect, migrate
from .service import (
    claim_job,
    complete_execution,
    drain_worker,
    fail_execution,
    heartbeat,
    offline_worker,
    register_worker,
    run_builtin_job,
    start_execution,
)


class WorkerRuntime:
    def __init__(self, name: str, concurrency: int, poll_interval: float):
        self.name = name
        self.concurrency = concurrency
        self.poll_interval = poll_interval
        self.stop = threading.Event()
        self.active = 0
        self.active_lock = threading.Lock()
        self.worker_id: int | None = None

    def run(self) -> None:
        migrate()
        conn = connect()
        try:
            self.worker_id = register_worker(conn, self.name)["id"]
        finally:
            conn.close()
        signal.signal(signal.SIGINT, self._signal)
        signal.signal(signal.SIGTERM, self._signal)
        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            while not self.stop.is_set():
                conn = connect()
                try:
                    heartbeat(conn, self.worker_id, self.active, self.concurrency)
                    claimed = None
                    if self.active < self.concurrency:
                        claimed = claim_job(conn, self.worker_id)
                finally:
                    conn.close()
                if claimed:
                    with self.active_lock:
                        self.active += 1
                    pool.submit(self._execute, claimed)
                else:
                    time.sleep(self.poll_interval)
            conn = connect()
            try:
                drain_worker(conn, self.worker_id)
            finally:
                conn.close()
            while self.active > 0:
                time.sleep(0.2)
        conn = connect()
        try:
            offline_worker(conn, self.worker_id)
        finally:
            conn.close()

    def _execute(self, job: dict) -> None:
        started = perf_counter()
        execution_id = job["execution_id"]
        try:
            conn = connect()
            try:
                start_execution(conn, job["id"], execution_id)
            finally:
                conn.close()
            run_builtin_job(job)
            duration_ms = int((perf_counter() - started) * 1000)
            conn = connect()
            try:
                complete_execution(conn, job, execution_id, duration_ms)
            finally:
                conn.close()
        except Exception as exc:
            duration_ms = int((perf_counter() - started) * 1000)
            conn = connect()
            try:
                fail_execution(conn, job, execution_id, str(exc), duration_ms)
            finally:
                conn.close()
        finally:
            with self.active_lock:
                self.active -= 1

    def _signal(self, *_args) -> None:
        print("graceful shutdown requested")
        self.stop.set()


def main() -> None:
    import argparse
    import socket

    parser = argparse.ArgumentParser(description="Run a distributed scheduler worker")
    parser.add_argument("--name", default=f"worker-{socket.gethostname()}")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--poll-interval", type=float, default=0.5)
    args = parser.parse_args()
    WorkerRuntime(args.name, args.concurrency, args.poll_interval).run()


if __name__ == "__main__":
    main()
