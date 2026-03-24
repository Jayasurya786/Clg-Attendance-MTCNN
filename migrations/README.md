# Database Migrations

Run these SQL files in order on the `face_auth` database:

1. `001_create_core_schema.sql`
2. `002_add_attendance_foreign_keys.sql`
3. `003_create_admin_auth_tables.sql`
4. `004_add_admin_email_for_reports.sql`

Example:

```sql
USE face_auth;
SOURCE migrations/001_create_core_schema.sql;
SOURCE migrations/002_add_attendance_foreign_keys.sql;
SOURCE migrations/003_create_admin_auth_tables.sql;
SOURCE migrations/004_add_admin_email_for_reports.sql;
```

## Notes

- This folder is the versioned source of truth for schema evolution.
- Keep new schema changes in a new migration file (e.g., `003_...sql`) instead of editing old migrations.
- `face_auth.sql` is kept as a bootstrap convenience snapshot.
