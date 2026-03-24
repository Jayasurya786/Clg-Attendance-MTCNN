import os

from flask import current_app


def _redis_url():
    return current_app.config['REDIS_URL']


def _queue_name():
    return current_app.config['REPORT_QUEUE_NAME']


def _retry_max():
    return int(current_app.config['REPORT_RETRY_MAX'])


def _retry_interval():
    return int(current_app.config['REPORT_RETRY_INTERVAL_SEC'])


def _ttl():
    return int(current_app.config['REPORT_JOB_TIMEOUT_SEC'])


def _load_queue_objects():
    from redis import Redis
    from rq import Queue

    redis_conn = Redis.from_url(_redis_url())
    queue = Queue(_queue_name(), connection=redis_conn)
    return redis_conn, queue


def enqueue_report_job(report_type, start_date_iso=None, end_date_iso=None):
    from rq import Retry

    _, queue = _load_queue_objects()

    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    job = queue.enqueue(
        'services.report_jobs.generate_and_send_report_job',
        app_root,
        report_type,
        start_date_iso,
        end_date_iso,
        retry=Retry(max=_retry_max(), interval=[_retry_interval()] * _retry_max()),
        job_timeout=_ttl(),
        result_ttl=24 * 3600,
        failure_ttl=7 * 24 * 3600,
    )
    return job.id


def get_report_job_status(job_id):
    if not job_id:
        return {'found': False, 'state': 'unknown'}

    from rq.job import Job

    redis_conn, _ = _load_queue_objects()

    try:
        job = Job.fetch(job_id, connection=redis_conn)
    except Exception:
        return {'found': False, 'state': 'missing'}

    return {
        'found': True,
        'job_id': job.id,
        'state': job.get_status(refresh=True),
        'enqueued_at': job.enqueued_at.isoformat() if job.enqueued_at else None,
        'ended_at': job.ended_at.isoformat() if job.ended_at else None,
        'meta': dict(job.meta or {}),
        'result': job.result if isinstance(job.result, dict) else None,
    }
