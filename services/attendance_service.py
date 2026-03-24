from datetime import datetime, date, timedelta
from models.db import get_db
from flask import current_app


def _parse_late_cutoff():
    raw = str(current_app.config.get('LATE_CUTOFF_TIME', '08:30')).strip()
    try:
        cutoff = datetime.strptime(raw, '%H:%M').time()
    except ValueError:
        current_app.logger.warning('Invalid LATE_CUTOFF_TIME=%s, defaulting to 08:30', raw)
        cutoff = datetime.strptime('08:30', '%H:%M').time()
    return cutoff


def _resolved_status(status, att_time):
    manual = (status or '').strip()
    # Respect explicit non-present statuses from callers.
    if manual and manual.lower() not in ('present', 'late'):
        return manual

    cutoff = _parse_late_cutoff()
    return 'Late' if att_time > cutoff else 'Present'


def attendance_table_for_role(role):
    if role == 'staff':
        return 'staff_attendance'
    if role == 'hod':
        return 'hod_attendance'
    return 'attendance'


def has_attended_today(username, role='student'):
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)
        table = attendance_table_for_role(role)
        today = date.today()
        cursor.execute(f'SELECT COUNT(*) AS cnt FROM {table} WHERE username=%s AND att_date=%s', (username, today))
        row = cursor.fetchone()
        cursor.close()
        db.close()
        return bool(row and row['cnt'] > 0)
    except Exception as exc:
        current_app.logger.exception('DB error checking attendance: %s', exc)
        return False


def mark_attendance(username, role='student', status='Present'):
    try:
        if has_attended_today(username, role):
            current_app.logger.info('Attendance already marked today for %s (role=%s)', username, role)
            return False

        db = get_db()
        cursor = db.cursor()
        now = datetime.now()
        att_date = now.date()
        att_time = now.time().replace(microsecond=0)
        resolved_status = _resolved_status(status, att_time)
        table = attendance_table_for_role(role)
        cursor.execute(
            f'INSERT INTO {table} (username, att_date, att_time, status) VALUES (%s, %s, %s, %s)',
            (username, att_date, att_time, resolved_status),
        )
        db.commit()
        cursor.close()
        db.close()
        current_app.logger.info(
            'Marked attendance for %s on %s %s into %s with status=%s',
            username,
            att_date,
            att_time,
            table,
            resolved_status,
        )
        return True
    except Exception as exc:
        current_app.logger.exception('DB error inserting attendance: %s', exc)
        return False


def get_attendance_for_user(username, role='student'):
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)
        table = attendance_table_for_role(role)
        cursor.execute(
            f'SELECT id, username, att_date, att_time, status FROM {table} WHERE username=%s ORDER BY att_date DESC, att_time DESC',
            (username,),
        )
        rows = cursor.fetchall()
        cursor.close()
        db.close()
        return rows
    except Exception as exc:
        current_app.logger.exception('DB error fetching user attendance: %s', exc)
        return []


def get_all_attendance(filter_username=None, filter_date=None, role='student'):
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)
        table = attendance_table_for_role(role)
        query = f'SELECT id, username, att_date, att_time, status FROM {table}'
        params = []
        if filter_username or filter_date:
            query += ' WHERE '
            clauses = []
            if filter_username:
                clauses.append('username=%s')
                params.append(filter_username)
            if filter_date:
                clauses.append('att_date=%s')
                params.append(filter_date)
            query += ' AND '.join(clauses)
        query += ' ORDER BY att_date DESC, att_time DESC'
        cursor.execute(query, tuple(params))
        rows = cursor.fetchall()
        cursor.close()
        db.close()
        return rows
    except Exception as exc:
        current_app.logger.exception('DB error fetching all attendance: %s', exc)
        return []


def _count_rows(cursor, table_name):
    cursor.execute(f'SELECT COUNT(*) AS cnt FROM {table_name}')
    row = cursor.fetchone()
    return int((row or {}).get('cnt', 0) or 0)


def _count_rows_for_date(cursor, table_name, target_date):
    cursor.execute(f'SELECT COUNT(*) AS cnt FROM {table_name} WHERE att_date=%s', (target_date,))
    row = cursor.fetchone()
    return int((row or {}).get('cnt', 0) or 0)


def _count_late_for_date(cursor, table_name, target_date):
    cursor.execute(
        f"SELECT COUNT(*) AS cnt FROM {table_name} WHERE att_date=%s AND LOWER(status)='late'",
        (target_date,),
    )
    row = cursor.fetchone()
    return int((row or {}).get('cnt', 0) or 0)


def _load_daily_counts(cursor, table_name, start_date, end_date):
    cursor.execute(
        f'''
        SELECT att_date, COUNT(*) AS cnt
        FROM {table_name}
        WHERE att_date BETWEEN %s AND %s
        GROUP BY att_date
        ORDER BY att_date ASC
        ''',
        (start_date, end_date),
    )
    return {row['att_date']: int(row['cnt']) for row in cursor.fetchall()}


def _load_status_counts(cursor, table_name, start_date, end_date):
    cursor.execute(
        f'''
        SELECT LOWER(status) AS status_key, COUNT(*) AS cnt
        FROM {table_name}
        WHERE att_date BETWEEN %s AND %s
        GROUP BY LOWER(status)
        ''',
        (start_date, end_date),
    )
    result = {}
    for row in cursor.fetchall():
        key = (row.get('status_key') or '').strip() or 'unknown'
        result[key] = int(row.get('cnt', 0) or 0)
    return result


def get_dashboard_analytics(days=7):
    safe_days = max(1, min(int(days or 7), 31))
    today = date.today()
    start_date = today - timedelta(days=safe_days - 1)

    role_attendance_tables = {
        'student': 'attendance',
        'staff': 'staff_attendance',
        'hod': 'hod_attendance',
    }
    role_user_tables = {
        'student': 'users',
        'staff': 'staff_users',
        'hod': 'hod_users',
    }

    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        users_by_role = {}
        today_by_role = {}
        late_by_role = {}
        status_rollup = {'present': 0, 'late': 0, 'absent': 0, 'other': 0}

        # Build a full date series so chart labels remain stable when no rows exist for a day.
        day_series = [start_date + timedelta(days=i) for i in range(safe_days)]
        daily_totals = {day.isoformat(): 0 for day in day_series}

        for role in ('student', 'staff', 'hod'):
            user_table = role_user_tables[role]
            att_table = role_attendance_tables[role]

            users_by_role[role] = _count_rows(cursor, user_table)
            today_by_role[role] = _count_rows_for_date(cursor, att_table, today)
            late_by_role[role] = _count_late_for_date(cursor, att_table, today)

            role_daily = _load_daily_counts(cursor, att_table, start_date, today)
            for day, cnt in role_daily.items():
                daily_totals[day.isoformat()] = daily_totals.get(day.isoformat(), 0) + int(cnt)

            role_status = _load_status_counts(cursor, att_table, start_date, today)
            for key, cnt in role_status.items():
                if key in ('present', 'late', 'absent'):
                    status_rollup[key] += cnt
                else:
                    status_rollup['other'] += cnt

        cursor.close()
        db.close()

        labels = [day.strftime('%d %b') for day in day_series]
        trend_values = [daily_totals.get(day.isoformat(), 0) for day in day_series]

        total_users = users_by_role['student'] + users_by_role['staff'] + users_by_role['hod']
        total_today = today_by_role['student'] + today_by_role['staff'] + today_by_role['hod']
        total_late_today = late_by_role['student'] + late_by_role['staff'] + late_by_role['hod']

        return {
            'days': safe_days,
            'period_start': start_date.isoformat(),
            'period_end': today.isoformat(),
            'users': {
                'student': users_by_role['student'],
                'staff': users_by_role['staff'],
                'hod': users_by_role['hod'],
                'total': total_users,
            },
            'today': {
                'student': today_by_role['student'],
                'staff': today_by_role['staff'],
                'hod': today_by_role['hod'],
                'total': total_today,
                'late_total': total_late_today,
            },
            'status_distribution': {
                'present': status_rollup['present'],
                'late': status_rollup['late'],
                'absent': status_rollup['absent'],
                'other': status_rollup['other'],
            },
            'trend': {
                'labels': labels,
                'totals': trend_values,
            },
        }
    except Exception as exc:
        current_app.logger.exception('Dashboard analytics query failed: %s', exc)
        return {
            'days': safe_days,
            'period_start': start_date.isoformat(),
            'period_end': today.isoformat(),
            'users': {'student': 0, 'staff': 0, 'hod': 0, 'total': 0},
            'today': {'student': 0, 'staff': 0, 'hod': 0, 'total': 0, 'late_total': 0},
            'status_distribution': {'present': 0, 'late': 0, 'absent': 0, 'other': 0},
            'trend': {'labels': [], 'totals': []},
        }
