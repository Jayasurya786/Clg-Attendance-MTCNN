# Excel Reports and Scheduled Exports

This project now supports attendance report exports to Excel (`.xlsx`) and automatic email delivery to registered HOD/staff/admin recipients.

## What is included

- Daily/weekly/monthly report generation
- Excel output with summary + detailed attendance rows
- Email attachments through SMTP
- RQ background job support for report generation
- Scheduler process for automatic export triggers
- Attendance policy: after `08:30` marks attendance as `Late`

## Configuration

Set these in `.env`:

- Attendance policy:
  - `LATE_CUTOFF_TIME=08:30`

- Report queue:
  - `REPORT_QUEUE_NAME=reports`
  - `REPORT_RETRY_MAX=2`
  - `REPORT_RETRY_INTERVAL_SEC=60`
  - `REPORT_JOB_TIMEOUT_SEC=600`

- Scheduler:
  - `AUTO_REPORTS_ENABLED=true`
  - `DAILY_REPORT_TIME=18:00`
  - `WEEKLY_REPORT_DAY=0` (0=Monday)
  - `WEEKLY_REPORT_TIME=18:00`
  - `MONTHLY_REPORT_DAY=1`
  - `MONTHLY_REPORT_TIME=18:00`

- SMTP:
  - `SMTP_HOST`
  - `SMTP_PORT`
  - `SMTP_USERNAME`
  - `SMTP_PASSWORD`
  - `SMTP_FROM_EMAIL`
  - `SMTP_USE_TLS=true`

- Recipient fallback for admins:
  - `REPORT_ADMIN_EMAILS=admin1@example.com,admin2@example.com`

## Recipient source

Emails are collected from:

- `staff_users.email`
- `hod_users.email`
- `admins.email` (if available)
- `REPORT_ADMIN_EMAILS` fallback env list

## Run services

1. Start Redis.
2. Start Flask app.
3. Start worker (now consumes both training and reports queues):

```bash
python worker.py
```

1. Start scheduler:

```bash
python report_scheduler.py
```

## Manual report trigger (admin)

- `POST /report_export`
  - `report_type`: `daily|weekly|monthly`
  - optional `start_date`, `end_date` in `YYYY-MM-DD`

- `GET /report_status?job_id=<id>`

## Schema change

Run migration:

```sql
SOURCE migrations/004_add_admin_email_for_reports.sql;
```

This adds `admins.email` for registered admin recipients.
