-- Adds the app and the open section to appUsageMinute (VBM-926).
-- app: 'desktop', 'mini-app' or 'bot'; section: one fixed name such as 'reading', 'video', 'chat', 'words'.
-- '' = unknown (rows written before this file, older clients, unknown values); my-nest-voc owns both lists.
-- Not part of the sorting key: one minute keeps one row and the last written one survives, so read them with FINAL.
-- ADD COLUMN IF NOT EXISTS keeps this file idempotent, so apply_ddl.py may re-run it on every deploy.
ALTER TABLE appUsageMinute
    ADD COLUMN IF NOT EXISTS `app` LowCardinality(String) DEFAULT '',
    ADD COLUMN IF NOT EXISTS `section` LowCardinality(String) DEFAULT ''
