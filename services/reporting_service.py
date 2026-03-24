import os
import smtplib
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from typing import Dict, List, Tuple

import mysql.connector
from openpyxl import Workbook
from openpyxl.styles import Font


ROLE_TABLES = {
    'student': ('attendance', 'users'),
    'staff': ('staff_attendance', 'staff_users'),
    'hod': ('hod_attendance', 'hod_users'),
}


def _db_connect(settings):
    return mysql.connector.connect(
        host=settings['DB_HOST'],
        user=settings['DB_USER'],
        password=settings['DB_PASSWORD'],
        database=settings['DB_NAME'],
        charset=settings.get('DB_CHARSET', 'utf8'),
    )


def _parse_iso_date(raw, fallback):
    if not raw:
        return fallback
    return datetime.strptime(raw, '%Y-%m-%d').date()


def resolve_period_dates(report_type, start_date_iso=None, end_date_iso=None):
    report_type = (report_type or '').strip().lower()
    today = date.today()

    if report_type == 'daily':
        start_date = _parse_iso_date(start_date_iso, today)
        end_date = _parse_iso_date(end_date_iso, start_date)
        return start_date, end_date

    if report_type == 'weekly':
        if start_date_iso and end_date_iso:
            return _parse_iso_date(start_date_iso, today), _parse_iso_date(end_date_iso, today)
        # Default to current week Monday..today.
        monday = today - timedelta(days=today.weekday())
        return monday, today

    if report_type == 'monthly':
        if start_date_iso and end_date_iso:
            return _parse_iso_date(start_date_iso, today), _parse_iso_date(end_date_iso, today)
        month_start = today.replace(day=1)
        return month_start, today

    raise ValueError('Unsupported report type. Use daily, weekly, or monthly.')


def fetch_attendance_rows(settings, start_date, end_date):
    rows = []
    conn = _db_connect(settings)
    try:
        cursor = conn.cursor(dictionary=True)
        for role, (att_table, user_table) in ROLE_TABLES.items():
            query = f'''
                SELECT
                    %s AS role,
                    a.username,
                    COALESCE(u.name, '') AS name,
                    COALESCE(u.email, '') AS email,
                    a.att_date,
                    a.att_time,
                    a.status
                FROM {att_table} a
                LEFT JOIN {user_table} u ON u.username = a.username
                WHERE a.att_date BETWEEN %s AND %s
                ORDER BY a.att_date ASC, a.att_time ASC, a.username ASC
            '''
            cursor.execute(query, (role, start_date, end_date))
            rows.extend(cursor.fetchall())
        cursor.close()
    finally:
        conn.close()
    return rows


def _role_status_summary(rows):
    summary = {}
    for row in rows:
        role = row.get('role', 'unknown')
        status = (row.get('status') or 'Unknown').strip() or 'Unknown'
        summary.setdefault(role, {'Present': 0, 'Late': 0, 'Absent': 0, 'Other': 0, 'Total': 0})

        if status in ('Present', 'Late', 'Absent'):
            summary[role][status] += 1
        else:
            summary[role]['Other'] += 1
        summary[role]['Total'] += 1
    return summary


def build_excel_report(settings, report_type, start_date, end_date, rows):
    reports_dir = settings['REPORTS_DIR']
    os.makedirs(reports_dir, exist_ok=True)

    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    file_name = f'attendance_{report_type}_{start_date}_{end_date}_{stamp}.xlsx'
    file_path = os.path.join(reports_dir, file_name)

    wb = Workbook()

    summary_sheet = wb.active
    summary_sheet.title = 'Summary'

    summary_sheet['A1'] = 'Attendance Report'
    summary_sheet['A1'].font = Font(bold=True, size=14)
    summary_sheet['A2'] = f'Report type: {report_type.title()}'
    summary_sheet['A3'] = f'Period: {start_date} to {end_date}'
    summary_sheet['A4'] = f'Generated at: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}'

    summary_sheet.append([])
    summary_sheet.append(['Role', 'Present', 'Late', 'Absent', 'Other', 'Total'])

    for cell in summary_sheet[6]:
        cell.font = Font(bold=True)

    summary = _role_status_summary(rows)
    for role in ('student', 'staff', 'hod'):
        bucket = summary.get(role, {'Present': 0, 'Late': 0, 'Absent': 0, 'Other': 0, 'Total': 0})
        summary_sheet.append([
            role.title(),
            bucket['Present'],
            bucket['Late'],
            bucket['Absent'],
            bucket['Other'],
            bucket['Total'],
        ])

    details = wb.create_sheet('Details')
    details.append(['Role', 'Username', 'Name', 'Email', 'Date', 'Time', 'Status'])
    for cell in details[1]:
        cell.font = Font(bold=True)

    for row in rows:
        details.append([
            row.get('role', ''),
            row.get('username', ''),
            row.get('name', ''),
            row.get('email', ''),
            str(row.get('att_date', '')),
            str(row.get('att_time', '')),
            row.get('status', ''),
        ])

    wb.save(file_path)
    return file_path


def _split_emails(raw):
    parts = [piece.strip().lower() for piece in (raw or '').split(',')]
    return [entry for entry in parts if entry]


def get_registered_recipients(settings):
    recipients = set(_split_emails(settings.get('REPORT_ADMIN_EMAILS', '')))

    conn = _db_connect(settings)
    try:
        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT email FROM staff_users WHERE email IS NOT NULL AND email <> ''")
        for row in cursor.fetchall():
            recipients.add((row.get('email') or '').strip().lower())

        cursor.execute("SELECT email FROM hod_users WHERE email IS NOT NULL AND email <> ''")
        for row in cursor.fetchall():
            recipients.add((row.get('email') or '').strip().lower())

        cursor.execute("SHOW COLUMNS FROM admins LIKE 'email'")
        if cursor.fetchone():
            cursor.execute("SELECT email FROM admins WHERE email IS NOT NULL AND email <> ''")
            for row in cursor.fetchall():
                recipients.add((row.get('email') or '').strip().lower())

        cursor.close()
    finally:
        conn.close()

    return sorted([email for email in recipients if email])


def send_report_email(settings, recipients, report_type, start_date, end_date, attachment_path):
    smtp_host = settings.get('SMTP_HOST', '').strip()
    smtp_user = settings.get('SMTP_USERNAME', '').strip()
    from_email = settings.get('SMTP_FROM_EMAIL', '').strip() or smtp_user

    missing = []
    if not smtp_host:
        missing.append('SMTP_HOST')
    if not from_email:
        missing.append('SMTP_FROM_EMAIL or SMTP_USERNAME')
    if missing:
        return False, f"Missing SMTP config: {', '.join(missing)}"

    if not recipients:
        return False, 'No recipient emails available'

    msg = EmailMessage()
    msg['Subject'] = f'Attendance {report_type.title()} Report: {start_date} to {end_date}'
    msg['From'] = from_email
    msg['To'] = ', '.join(recipients)
    msg.set_content(
        '\n'.join(
            [
                f'Please find attached the {report_type} attendance report.',
                f'Period: {start_date} to {end_date}',
                '',
                'This is an automated email from Face Attendance System.',
            ]
        )
    )

    with open(attachment_path, 'rb') as handle:
        data = handle.read()
    msg.add_attachment(
        data,
        maintype='application',
        subtype='vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        filename=os.path.basename(attachment_path),
    )

    smtp_port = int(settings.get('SMTP_PORT', 587))
    smtp_password = settings.get('SMTP_PASSWORD', '')
    use_tls = bool(settings.get('SMTP_USE_TLS', True))

    with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as smtp:
        smtp.ehlo()
        if use_tls:
            smtp.starttls()
            smtp.ehlo()
        if smtp_user:
            smtp.login(smtp_user, smtp_password)
        smtp.send_message(msg)

    return True, f'Sent to {len(recipients)} recipients'


def generate_and_send_report(settings, report_type, start_date_iso=None, end_date_iso=None):
    start_date, end_date = resolve_period_dates(report_type, start_date_iso, end_date_iso)
    rows = fetch_attendance_rows(settings, start_date, end_date)
    report_path = build_excel_report(settings, report_type, start_date, end_date, rows)

    recipients = get_registered_recipients(settings)
    sent, detail = send_report_email(settings, recipients, report_type, start_date, end_date, report_path)

    return {
        'ok': sent,
        'detail': detail,
        'report_type': report_type,
        'start_date': str(start_date),
        'end_date': str(end_date),
        'rows': len(rows),
        'recipients': len(recipients),
        'report_path': report_path,
    }
