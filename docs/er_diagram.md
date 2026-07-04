# ER Diagram and Database Design

```mermaid
erDiagram
  ORGANIZATIONS ||--o{ USERS : owns
  ORGANIZATIONS ||--o{ PROJECTS : owns
  PROJECTS ||--o{ QUEUES : contains
  RETRY_POLICIES ||--o{ QUEUES : configures
  QUEUES ||--o{ JOBS : receives
  JOBS ||--o{ JOB_EXECUTIONS : records
  JOBS ||--o{ JOB_LOGS : emits
  JOBS ||--o{ SCHEDULED_JOBS : schedules
  WORKERS ||--o{ JOB_EXECUTIONS : runs
  WORKERS ||--o{ WORKER_HEARTBEATS : sends
  QUEUES ||--o{ DEAD_LETTER_QUEUE : stores
  JOBS ||--o{ DEAD_LETTER_QUEUE : fails_into
```

## Key Design Notes

- Primary keys are integer surrogate keys for compact indexes and fast joins.
- Foreign keys use cascading deletes where child records should disappear with their owner, such as projects under organizations or jobs under queues.
- Worker references use `ON DELETE SET NULL` for historical execution records.
- `UNIQUE(queue_id, idempotency_key)` prevents duplicate logical job submission for clients that retry API requests.
- `idx_jobs_claimable(status, run_at, priority, created_at)` supports the worker polling path.
- `idx_jobs_queue_status` supports queue statistics and job explorer filters.
- `idx_executions_job` and `idx_logs_job` support detailed job inspection.

## Normalization

The schema separates retry policies, queue configuration, execution attempts, logs, workers, and dead-letter entries. Jobs store mutable lifecycle state, while `job_executions` and `job_logs` preserve append-only operational history.

## Performance Considerations

SQLite WAL mode is enabled for concurrent readers and one writer. For a production deployment, the same schema can move to PostgreSQL and replace the claim transaction with `SELECT ... FOR UPDATE SKIP LOCKED` or an atomic `UPDATE ... RETURNING` CTE.
