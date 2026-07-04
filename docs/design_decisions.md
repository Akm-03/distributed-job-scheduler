# Design Decisions

## Standard Library Implementation

The project uses Python's standard library plus SQLite. This keeps setup simple and makes the concurrency, schema, and lifecycle logic visible for evaluation. In production, the API layer would usually move to FastAPI or Django and the database to PostgreSQL.

## Database as Coordination Layer

The database is the source of truth for queue state, job status, worker assignments, heartbeats, retries, and DLQ entries. Workers do not coordinate with each other directly. This reduces distributed state and makes recovery easier.

## Atomic Claiming

Job claiming uses a transaction that checks queue pause state, queue concurrency, job status, schedule time, and priority before marking one job as claimed. This prevents duplicate execution under concurrent polling.

## Idempotency

Clients can provide an `idempotency_key` per queue. The unique constraint on `(queue_id, idempotency_key)` prevents duplicate logical jobs when clients retry failed HTTP requests.

## Retry and Dead Letter Queue

Retry policy is queue-level and supports fixed, linear, and exponential strategies. When attempts are exhausted, the job moves to `dead` and a `dead_letter_queue` row captures reason, attempts, and payload snapshot for later inspection or manual retry.

## Scheduling

Delayed and scheduled jobs are stored with `status='scheduled'` and a `run_at` timestamp. Workers promote due scheduled jobs before claiming. Recurring jobs support a focused cron subset and enqueue the next occurrence after a successful run.

## Observability

Every attempt writes `job_executions`; major lifecycle transitions write `job_logs`; workers send periodic `worker_heartbeats`; the dashboard polls metrics to visualize health.

## Trade-offs

- SQLite allows easy local evaluation but supports only one writer at a time. PostgreSQL is the natural production target.
- The worker executes safe built-in job handlers instead of arbitrary code. Real systems would dispatch to registered task modules, containers, or isolated runtimes.
- Dashboard live updates use polling. WebSockets are listed as a bonus and can be added without changing the core schema.
