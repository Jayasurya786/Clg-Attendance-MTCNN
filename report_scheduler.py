import os
import time
from datetime import date, datetime, timedelta

from redis import Redis
from rq import Queue, Retry

from services.config import load_settings


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SETTINGS = load_settings(BASE_DIR)
REDIS = Redis.from_url(SETTINGS['REDIS_URL'])
QUEUE = Queue(SETTINGS['REPORT_QUEUE_NAME'], connection=REDIS)


def _now_local():
    return datetime.now()


def _to_bool(value):
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _parse_hhmm(raw, fallback='18:00'):
    text = (raw or fallback).strip()
    try:
        return datetime.strptime(text, '%H:%M').time()
    except ValueError:
        return datetime.strptime(fallback, '%H:%M').time()


def _today_key(label):
    return f'report_scheduler:{label}:{date.today().isoformat()}'


def _acquire_daily_lock(label, ttl_sec=36 * 3600):
    return bool(REDIS.set(_today_key(label), '1', nx=True, ex=ttl_sec))


def _enqueue(report_type, start_date, end_date):
    retries = int(SETTINGS['REPORT_RETRY_MAX'])
    retry_gap = int(SETTINGS['REPORT_RETRY_INTERVAL_SEC'])
    timeout = int(SETTINGS['REPORT_JOB_TIMEOUT_SEC'])

    job = QUEUE.enqueue(
        'services.report_jobs.generate_and_send_report_job',
        BASE_DIR,
        report_type,
        start_date.isoformat(),
        end_date.isoformat(),
        retry=Retry(max=retries, interval=[retry_gap] * retries),
        job_timeout=timeout,
        result_ttl=24 * 3600,
        failure_ttl=7 * 24 * 3600,
    )
    print(f'[{datetime.now().isoformat(timespec="seconds")}] Enqueued {report_type} report job: {job.id}')


def _should_run(now, target_time):
    return now.hour == target_time.hour and now.minute == target_time.minute


def _handle_daily(now):
    target = _parse_hhmm(SETTINGS.get('DAILY_REPORT_TIME', '18:00'))
    if _should_run(now, target) and _acquire_daily_lock('daily'):
        _enqueue('daily', now.date(), now.date())


def _handle_weekly(now):
    target = _parse_hhmm(SETTINGS.get('WEEKLY_REPORT_TIME', '18:00'))
    target_day = int(SETTINGS.get('WEEKLY_REPORT_DAY', 0))
    if now.weekday() != target_day:
        return
    if _should_run(now, target) and _acquire_daily_lock('weekly'):
        # Weekly report covers the previous full week (Mon..Sun).
        end_date = now.date() - timedelta(days=now.weekday() + 1)
        start_date = end_date - timedelta(days=6)
        _enqueue('weekly', start_date, end_date)


def _handle_monthly(now):
    target = _parse_hhmm(SETTINGS.get('MONTHLY_REPORT_TIME', '18:00'))
    target_day = int(SETTINGS.get('MONTHLY_REPORT_DAY', 1))
    if now.day != target_day:
        return
    if _should_run(now, target) and _acquire_daily_lock('monthly'):
        # Monthly report covers previous calendar month.
        first_of_month = now.date().replace(day=1)
        end_date = first_of_month - timedelta(days=1)
        start_date = end_date.replace(day=1)
        _enqueue('monthly', start_date, end_date)


def main():
    print('Report scheduler started. Press Ctrl+C to stop.')
    print(f'Redis queue: {SETTINGS["REPORT_QUEUE_NAME"]}')
    while True:
        try:
            if _to_bool(SETTINGS.get('AUTO_REPORTS_ENABLED', False)):
                current = _now_local()
                _handle_daily(current)
                _handle_weekly(current)
                _handle_monthly(current)
            time.sleep(30)
        except KeyboardInterrupt:
            print('Report scheduler stopped.')
            break
        except Exception as exc:
            print(f'Report scheduler error: {exc}')
            time.sleep(30)


if __name__ == '__main__':
    main()
