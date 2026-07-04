# API Documentation

Base URL: `http://127.0.0.1:8000`

All endpoints except health/register/login require:

```text
Authorization: Bearer <token>
```

## Auth

`POST /api/auth/register`

```json
{"email":"admin@example.com","password":"password123","organization":"Demo Org"}
```

`POST /api/auth/login`

```json
{"email":"admin@example.com","password":"password123"}
```

## Projects

- `GET /api/projects`
- `POST /api/projects`

```json
{"name":"Payments","description":"Payment background tasks"}
```

## Queues

- `GET /api/queues`
- `POST /api/queues`
- `POST /api/queues/{id}/pause`
- `POST /api/queues/{id}/resume`

```json
{"project_id":1,"name":"invoices","priority":10,"concurrency_limit":2,"retry_policy_id":1}
```

## Jobs

- `GET /api/jobs?status=queued&queue_id=1&limit=50&offset=0`
- `POST /api/jobs`
- `POST /api/jobs/batch`
- `GET /api/jobs/{id}`
- `POST /api/jobs/{id}/retry`

Immediate job:

```json
{"queue_id":1,"type":"echo","payload":{"message":"hello"}}
```

Delayed job:

```json
{"queue_id":1,"type":"sleep","schedule_type":"delayed","delay_seconds":30,"payload":{"seconds":2}}
```

Scheduled job:

```json
{"queue_id":1,"type":"echo","schedule_type":"scheduled","run_at":"2026-07-04T13:00:00Z"}
```

Recurring job:

```json
{"queue_id":1,"type":"echo","schedule_type":"cron","cron_expr":"*/5 * * * *"}
```

Batch job:

```json
{
  "queue_id": 1,
  "jobs": [
    {"type":"echo","payload":{"n":1}},
    {"type":"fail_n_times","payload":{"fail_until_attempt":1}}
  ]
}
```

## Metrics

`GET /api/metrics` returns job status counts, throughput buckets, worker state, and recent DLQ entries.

## Errors

Errors are structured:

```json
{"error":{"code":"validation_error","message":"password must be at least 8 characters"}}
```
