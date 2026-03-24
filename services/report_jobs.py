from datetime import datetime


def generate_and_send_report_job(app_root, report_type, start_date_iso=None, end_date_iso=None):
    from rq import get_current_job
    from services.config import load_settings
    from services.reporting_service import generate_and_send_report

    job = get_current_job()
    if job is not None:
        job.meta['progress'] = 10
        job.meta['stage'] = 'starting'
        job.meta['started_at_utc'] = datetime.utcnow().isoformat(timespec='seconds') + 'Z'
        job.save_meta()

    settings = load_settings(app_root)

    if job is not None:
        job.meta['progress'] = 35
        job.meta['stage'] = 'building_report'
        job.save_meta()

    result = generate_and_send_report(settings, report_type, start_date_iso, end_date_iso)

    if job is not None:
        job.meta['progress'] = 100
        job.meta['stage'] = 'completed' if result.get('ok') else 'completed_with_warnings'
        job.meta['finished_at_utc'] = datetime.utcnow().isoformat(timespec='seconds') + 'Z'
        job.meta['result'] = result
        job.save_meta()

    return result
