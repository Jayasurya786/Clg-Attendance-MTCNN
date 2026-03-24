-- Migration: 004_add_admin_email_for_reports.sql
-- Purpose: Store registered admin email addresses for automated report exports.

ALTER TABLE admins
ADD COLUMN IF NOT EXISTS email VARCHAR(100) NULL UNIQUE;
