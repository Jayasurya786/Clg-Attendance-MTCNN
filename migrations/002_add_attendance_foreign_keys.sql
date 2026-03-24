-- Migration: 002_add_attendance_foreign_keys.sql
-- Purpose: Add role-specific FK constraints from attendance tables to role user tables.
-- Note: Requires username columns in user tables to remain UNIQUE.

ALTER TABLE attendance
    ADD CONSTRAINT fk_attendance_users_username
    FOREIGN KEY (username) REFERENCES users(username)
    ON UPDATE CASCADE
    ON DELETE RESTRICT;

ALTER TABLE staff_attendance
    ADD CONSTRAINT fk_staff_attendance_staff_users_username
    FOREIGN KEY (username) REFERENCES staff_users(username)
    ON UPDATE CASCADE
    ON DELETE RESTRICT;

ALTER TABLE hod_attendance
    ADD CONSTRAINT fk_hod_attendance_hod_users_username
    FOREIGN KEY (username) REFERENCES hod_users(username)
    ON UPDATE CASCADE
    ON DELETE RESTRICT;
