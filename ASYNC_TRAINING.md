# Async Training Queue (RQ + Redis)

Retraining is now queued via RQ instead of running in-process threads.

## Components

- Queue enqueue/status: `services/training_queue.py`
- Job function: `services/training_jobs.py`
- Worker entrypoint: `worker.py`

## Configuration

Set in `.env`:

- `REDIS_URL`
- `TRAINING_QUEUE_NAME`
- `TRAINING_RETRY_MAX`
- `TRAINING_RETRY_INTERVAL_SEC`
- `TRAINING_JOB_TIMEOUT_SEC`

## Start services

1. Start Redis server.
2. Start Flask app.
3. Start RQ worker (training + reports queues):

```bash
python worker.py
```

## Progress tracking

Use admin endpoint:

- `GET /training_status`
- Optional query: `?job_id=<rq_job_id>`

Returned payload includes:

- queue state (`queued`, `started`, `finished`, `failed`)
- metadata (`progress`, `stage`, timestamps)
- result (when finished)

## Retry behavior

Failed training jobs are retried automatically based on configured retry count/interval.
