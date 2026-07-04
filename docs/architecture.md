# Architecture

```mermaid
flowchart LR
  U["User / Operator"] --> D["Web Dashboard"]
  D --> A["REST API"]
  C["API Clients"] --> A
  A --> DB[("SQLite Relational DB")]
  W1["Worker 1"] --> DB
  W2["Worker N"] --> DB
  W1 --> H["Job Handlers"]
  W2 --> H
  DB --> M["Metrics, Logs, DLQ"]
  A --> M
```

## Components

- **REST API**: validates requests, authenticates users, manages projects, queues, jobs, metrics, and retries.
- **Database**: source of truth for queue configuration, job lifecycle, worker state, logs, executions, retry history, and DLQ entries.
- **Worker service**: polls claimable jobs, atomically claims work, executes concurrently, heartbeats, and shuts down gracefully.
- **Dashboard**: responsive HTML/CSS/JS UI using polling for live-ish updates.

## Job Lifecycle

```mermaid
stateDiagram-v2
  [*] --> queued: immediate job
  [*] --> scheduled: delayed/scheduled/cron job
  scheduled --> queued: run_at due
  queued --> claimed: atomic worker claim
  claimed --> running: execution starts
  running --> completed: success
  running --> scheduled: retryable failure
  running --> dead: attempts exhausted
  dead --> queued: manual retry
```

## Atomic Claiming

Workers use `BEGIN IMMEDIATE`, select a claimable job whose queue is not paused and whose running count is below the queue concurrency limit, then update that job from `queued` to `claimed` in the same transaction. This prevents two workers from executing the same job.
