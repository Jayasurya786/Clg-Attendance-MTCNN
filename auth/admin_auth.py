from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from flask import current_app
from models.db import get_db


def get_admin_lock_info(cursor, username):
    cursor.execute(
        'SELECT failed_attempts, locked_until FROM admin_login_attempts WHERE username=%s',
        (username,),
    )
    row = cursor.fetchone()
    if not row:
        return 0, None
    return row.get('failed_attempts', 0) or 0, row.get('locked_until')


def record_admin_failed_attempt(cursor, username):
    cursor.execute(
        '''
        INSERT INTO admin_login_attempts (username, failed_attempts, last_failed_at, locked_until)
        VALUES (%s, 1, NOW(), NULL)
        ON DUPLICATE KEY UPDATE
            failed_attempts = failed_attempts + 1,
            last_failed_at = NOW(),
            locked_until = IF(failed_attempts + 1 >= %s, DATE_ADD(NOW(), INTERVAL %s MINUTE), locked_until)
        ''',
        (
            username,
            current_app.config['MAX_ADMIN_LOGIN_ATTEMPTS'],
            current_app.config['ADMIN_LOCKOUT_MINUTES'],
        ),
    )


def clear_admin_lock_state(cursor, username):
    cursor.execute(
        '''
        INSERT INTO admin_login_attempts (username, failed_attempts, last_failed_at, locked_until)
        VALUES (%s, 0, NULL, NULL)
        ON DUPLICATE KEY UPDATE
            failed_attempts = 0,
            last_failed_at = NULL,
            locked_until = NULL
        ''',
        (username,),
    )


def authenticate_admin(username, password):
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        _, locked_until = get_admin_lock_info(cursor, username)
        now = datetime.now()
        if locked_until and locked_until > now:
            minutes_left = max(1, int((locked_until - now).total_seconds() // 60) + 1)
            return False, None, f'Too many failed attempts. Try again in {minutes_left} minute(s).'

        cursor.execute('SELECT username, password, is_active FROM admins WHERE username=%s', (username,))
        admin = cursor.fetchone()

        if admin and admin.get('is_active') and check_password_hash(admin['password'], password):
            clear_admin_lock_state(cursor, username)
            db.commit()
            return True, admin['username'], None

        record_admin_failed_attempt(cursor, username)
        db.commit()
        return False, None, 'Invalid admin credentials'
    finally:
        cursor.close()
        db.close()


def ensure_bootstrap_admin():
    username = current_app.config.get('BOOTSTRAP_ADMIN_USERNAME', '').strip()
    password = current_app.config.get('BOOTSTRAP_ADMIN_PASSWORD', '').strip()
    email = current_app.config.get('BOOTSTRAP_ADMIN_EMAIL', '').strip().lower()
    if not username or not password:
        return

    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute("SHOW COLUMNS FROM admins LIKE 'email'")
        has_email_column = bool(cursor.fetchone())
        cursor.execute('SELECT id FROM admins WHERE username=%s', (username,))
        existing = cursor.fetchone()
        if not existing:
            hashed = generate_password_hash(password)
            if has_email_column:
                cursor.execute(
                    'INSERT INTO admins (username, email, password, is_active) VALUES (%s, %s, %s, %s)',
                    (username, email or None, hashed, True),
                )
            else:
                cursor.execute(
                    'INSERT INTO admins (username, password, is_active) VALUES (%s, %s, %s)',
                    (username, hashed, True),
                )
            db.commit()
            current_app.logger.info("Bootstrapped admin user '%s' from environment.", username)
        elif email and has_email_column:
            cursor.execute('UPDATE admins SET email=COALESCE(email, %s) WHERE username=%s', (email, username))
            db.commit()
        cursor.close()
        db.close()
    except Exception as exc:
        current_app.logger.warning('Could not bootstrap admin user: %s', exc)
