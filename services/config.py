import os


def load_env_file(env_path):
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, 'r', encoding='utf-8') as handle:
            for line in handle:
                raw = line.strip()
                if not raw or raw.startswith('#') or '=' not in raw:
                    continue
                key, value = raw.split('=', 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception:
        # Keep startup resilient if .env has malformed lines.
        pass


def required_env(name):
    value = os.getenv(name)
    if value is None or value.strip() == '':
        raise RuntimeError(f'Missing required environment variable: {name}')
    return value


def load_settings(base_dir):
    load_env_file(os.path.join(base_dir, '.env'))

    reports_dir = os.getenv('REPORTS_DIR', os.path.join(base_dir, 'reports'))
    profile_upload_dir = os.getenv('PROFILE_UPLOAD_DIR', os.path.join(base_dir, 'static', 'uploads', 'profiles'))

    settings = {
        'APP_SECRET_KEY': required_env('APP_SECRET_KEY'),
        'MAX_IMAGES_PER_PERSON': int(os.getenv('MAX_IMAGES_PER_PERSON', '50')),
        'MODEL_PATH': os.getenv('MODEL_PATH', os.path.join('model', 'lbph_face_model.yml')),
        'ENCODER_PATH': os.getenv('ENCODER_PATH', os.path.join('model', 'label_encoder.pkl')),
        'MODEL_METADATA_PATH': os.getenv('MODEL_METADATA_PATH', os.path.join('model', 'model_metadata.json')),
        'FACES_DIR': os.getenv('FACES_DIR', 'faces'),
        'FACE_ALGORITHM': os.getenv('FACE_ALGORITHM', 'lbph').strip().lower(),
        'LBPH_CONFIDENCE_MAX': float(os.getenv('LBPH_CONFIDENCE_MAX', '95.0')),
        'DB_HOST': os.getenv('DB_HOST', 'localhost'),
        'DB_USER': required_env('DB_USER'),
        'DB_PASSWORD': os.getenv('DB_PASSWORD', ''),
        'DB_NAME': os.getenv('DB_NAME', 'face_auth'),
        'DB_CHARSET': os.getenv('DB_CHARSET', 'utf8'),
        'MAX_ADMIN_LOGIN_ATTEMPTS': int(os.getenv('MAX_ADMIN_LOGIN_ATTEMPTS', '5')),
        'ADMIN_LOCKOUT_MINUTES': int(os.getenv('ADMIN_LOCKOUT_MINUTES', '15')),
        'BOOTSTRAP_ADMIN_USERNAME': os.getenv('BOOTSTRAP_ADMIN_USERNAME', '').strip(),
        'BOOTSTRAP_ADMIN_PASSWORD': os.getenv('BOOTSTRAP_ADMIN_PASSWORD', '').strip(),
        'BOOTSTRAP_ADMIN_EMAIL': os.getenv('BOOTSTRAP_ADMIN_EMAIL', '').strip(),
        'LOG_LEVEL': os.getenv('LOG_LEVEL', 'INFO').upper(),
        'LIVENESS_MOTION_MIN': float(os.getenv('LIVENESS_MOTION_MIN', '2.5')),
        'LIVENESS_MOTION_MAX': float(os.getenv('LIVENESS_MOTION_MAX', '40.0')),
        'LIVENESS_SHIFT_MIN_PX': int(os.getenv('LIVENESS_SHIFT_MIN_PX', '12')),
        'LIVENESS_REQUIRED_FRAMES': int(os.getenv('LIVENESS_REQUIRED_FRAMES', '5')),
        'LIVENESS_TIMEOUT_SEC': int(os.getenv('LIVENESS_TIMEOUT_SEC', '12')),
        'LIVENESS_FAIL_OPEN': os.getenv('LIVENESS_FAIL_OPEN', 'true').strip().lower() in ('1', 'true', 'yes', 'on'),
        'FACE_VERIFY_TIMEOUT_SEC': int(os.getenv('FACE_VERIFY_TIMEOUT_SEC', '25')),
        'FACE_MATCH_PROB_THRESHOLD': float(os.getenv('FACE_MATCH_PROB_THRESHOLD', '0.45')),
        'FACE_MATCH_CONSECUTIVE_REQUIRED': int(os.getenv('FACE_MATCH_CONSECUTIVE_REQUIRED', '2')),
        'FACE_MATCH_VOTE_WINDOW': int(os.getenv('FACE_MATCH_VOTE_WINDOW', '6')),
        'FACE_MATCH_VOTE_REQUIRED': int(os.getenv('FACE_MATCH_VOTE_REQUIRED', '4')),
        'CAMERA_INDEX': int(os.getenv('CAMERA_INDEX', '0')),
        'CAMERA_FALLBACK_INDEXES': os.getenv('CAMERA_FALLBACK_INDEXES', '1,2').strip(),
        'CAMERA_BACKEND': os.getenv('CAMERA_BACKEND', 'auto').strip().lower(),
        'CAMERA_LOCK_TIMEOUT_SEC': int(os.getenv('CAMERA_LOCK_TIMEOUT_SEC', '8')),
        'REDIS_URL': os.getenv('REDIS_URL', 'redis://localhost:6379/0'),
        'TRAINING_QUEUE_NAME': os.getenv('TRAINING_QUEUE_NAME', 'training'),
        'TRAINING_RETRY_MAX': int(os.getenv('TRAINING_RETRY_MAX', '3')),
        'TRAINING_RETRY_INTERVAL_SEC': int(os.getenv('TRAINING_RETRY_INTERVAL_SEC', '30')),
        'TRAINING_JOB_TIMEOUT_SEC': int(os.getenv('TRAINING_JOB_TIMEOUT_SEC', '900')),
        'REPORT_QUEUE_NAME': os.getenv('REPORT_QUEUE_NAME', 'reports'),
        'REPORT_RETRY_MAX': int(os.getenv('REPORT_RETRY_MAX', '2')),
        'REPORT_RETRY_INTERVAL_SEC': int(os.getenv('REPORT_RETRY_INTERVAL_SEC', '60')),
        'REPORT_JOB_TIMEOUT_SEC': int(os.getenv('REPORT_JOB_TIMEOUT_SEC', '600')),
        'REPORTS_DIR': reports_dir,
        'LATE_CUTOFF_TIME': os.getenv('LATE_CUTOFF_TIME', '08:30'),
        'AUTO_REPORTS_ENABLED': os.getenv('AUTO_REPORTS_ENABLED', 'false').strip().lower() in ('1', 'true', 'yes', 'on'),
        'DAILY_REPORT_TIME': os.getenv('DAILY_REPORT_TIME', '18:00'),
        'WEEKLY_REPORT_DAY': int(os.getenv('WEEKLY_REPORT_DAY', '0')),
        'WEEKLY_REPORT_TIME': os.getenv('WEEKLY_REPORT_TIME', '18:00'),
        'MONTHLY_REPORT_DAY': int(os.getenv('MONTHLY_REPORT_DAY', '1')),
        'MONTHLY_REPORT_TIME': os.getenv('MONTHLY_REPORT_TIME', '18:00'),
        'SMTP_HOST': os.getenv('SMTP_HOST', '').strip(),
        'SMTP_PORT': int(os.getenv('SMTP_PORT', '587')),
        'SMTP_USERNAME': os.getenv('SMTP_USERNAME', '').strip(),
        'SMTP_PASSWORD': os.getenv('SMTP_PASSWORD', ''),
        'SMTP_FROM_EMAIL': os.getenv('SMTP_FROM_EMAIL', '').strip(),
        'SMTP_USE_TLS': os.getenv('SMTP_USE_TLS', 'true').strip().lower() in ('1', 'true', 'yes', 'on'),
        'REPORT_ADMIN_EMAILS': os.getenv('REPORT_ADMIN_EMAILS', '').strip(),
        'PROFILE_UPLOAD_DIR': profile_upload_dir,
        'MAX_PROFILE_IMAGE_SIZE_MB': int(os.getenv('MAX_PROFILE_IMAGE_SIZE_MB', '3')),
    }

    os.makedirs(settings['FACES_DIR'], exist_ok=True)
    os.makedirs(os.path.dirname(settings['MODEL_PATH']), exist_ok=True)
    os.makedirs(os.path.dirname(settings['ENCODER_PATH']), exist_ok=True)
    os.makedirs(os.path.dirname(settings['MODEL_METADATA_PATH']), exist_ok=True)
    os.makedirs(settings['REPORTS_DIR'], exist_ok=True)
    os.makedirs(settings['PROFILE_UPLOAD_DIR'], exist_ok=True)
    return settings
