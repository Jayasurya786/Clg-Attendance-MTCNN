import os
import subprocess
import sys
from datetime import datetime


def run_training_job(app_root):
    """Background job entrypoint for model retraining."""
    # Imported lazily so worker process can run this module standalone.
    from rq import get_current_job

    job = get_current_job()
    if job is not None:
        job.meta['progress'] = 5
        job.meta['stage'] = 'starting'
        job.meta['started_at_utc'] = datetime.utcnow().isoformat(timespec='seconds') + 'Z'
        job.save_meta()

    env = os.environ.copy()

    if job is not None:
        job.meta['progress'] = 20
        job.meta['stage'] = 'training'
        job.save_meta()

    proc = subprocess.run(
        [sys.executable, 'train_model.py'],
        cwd=app_root,
        env=env,
        capture_output=True,
        text=True,
    )

    if proc.returncode != 0:
        if job is not None:
            job.meta['progress'] = 100
            job.meta['stage'] = 'failed'
            job.meta['stderr'] = (proc.stderr or '')[-2000:]
            job.save_meta()
        raise RuntimeError(f'Training failed (exit={proc.returncode}). stderr={proc.stderr}')

    if job is not None:
        job.meta['progress'] = 100
        job.meta['stage'] = 'completed'
        job.meta['stdout'] = (proc.stdout or '')[-2000:]
        job.meta['finished_at_utc'] = datetime.utcnow().isoformat(timespec='seconds') + 'Z'
        job.save_meta()

    return {
        'ok': True,
        'stdout_tail': (proc.stdout or '')[-2000:],
        'finished_at_utc': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
    }
