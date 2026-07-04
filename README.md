# Distributed Job Scheduler

A production-inspired distributed job scheduling platform built for the intern assignment requirements. It includes:

- Authentication with signed bearer tokens and PBKDF2 password hashing
- Organizations, projects, queues, retry policies, jobs, executions, logs, workers, heartbeats, scheduled jobs, and dead-letter entries
- Immediate, delayed, scheduled, recurring cron-style, and batch job creation APIs
- Atomic worker job claiming with queue-level concurrency limits
- Retry strategies: fixed delay, linear backoff, exponential backoff
- Dead Letter Queue support for permanent failures
- Responsive dashboard for queues, jobs, workers, logs, metrics, pause/resume, and retry
- Architecture docs, ER diagram, API docs, design decisions, and automated tests

## Quick Start

Use Python 3.11+.

```powershell
cd outputs/distributed_job_scheduler
$env:SCHEDULER_DB = "$env:TEMP\distributed_job_scheduler\scheduler.db"
python -m scheduler.seed
python -m scheduler.api --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`.

In a second terminal, start a worker:

```powershell
cd outputs/distributed_job_scheduler
$env:SCHEDULER_DB = "$env:TEMP\distributed_job_scheduler\scheduler.db"
python -m scheduler.worker --name worker-1 --concurrency 4
```

Demo login:

```text
admin@example.com
password123
```

The app stores runtime SQLite data in the first writable location it finds. In PowerShell, force a location with:

```powershell
$env:SCHEDULER_DB = "C:\path\to\scheduler.db"
```

In `cmd.exe`, use `set SCHEDULER_DB=C:\path\to\scheduler.db`.

## Run Tests

```bash
cd outputs/distributed_job_scheduler
python -m unittest discover -s tests
```

## API Smoke Test

```bash
curl -X POST http://127.0.0.1:8000/api/auth/login ^
  -H "Content-Type: application/json" ^
  -d "{\"email\":\"admin@example.com\",\"password\":\"password123\"}"
```

Copy the returned token and send it as:

```text
Authorization: Bearer <token>
```

## Job Types

This implementation intentionally uses safe built-in job handlers instead of executing arbitrary user code.

- `echo`: completes immediately
- `sleep`: sleeps for `payload.seconds`
- `fail`: always fails with `payload.message`
- `fail_n_times`: fails until `attempt <= payload.fail_until_attempt`, then succeeds

## Important Files

- `scheduler/db.py`: schema, indexes, migrations, seed retry policies
- `scheduler/service.py`: business logic and atomic job lifecycle transitions
- `scheduler/api.py`: REST API and dashboard static file server
- `scheduler/worker.py`: polling worker with heartbeat and graceful shutdown
- `web/`: dashboard UI
- `docs/`: architecture, ER diagram, API documentation, design decisions
- `tests/`: critical reliability tests
