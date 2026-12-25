ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS project_enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS project_cooldown_hours INTEGER NOT NULL DEFAULT 6;

UPDATE _schema_version SET version = 44;
