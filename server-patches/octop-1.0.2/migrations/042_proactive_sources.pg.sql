ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS care_enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS milestone_enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS news_enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS diary_enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS milestone_lead_days INTEGER NOT NULL DEFAULT 7;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS news_lookback_hours INTEGER NOT NULL DEFAULT 72;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS diary_lookback_days INTEGER NOT NULL DEFAULT 3;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS care_cooldown_hours INTEGER NOT NULL DEFAULT 24;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS milestone_cooldown_hours INTEGER NOT NULL DEFAULT 24;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS news_cooldown_hours INTEGER NOT NULL DEFAULT 12;
ALTER TABLE proactive_care_config ADD COLUMN IF NOT EXISTS diary_cooldown_hours INTEGER NOT NULL DEFAULT 48;

CREATE TABLE IF NOT EXISTS proactive_push_log (
  id           TEXT PRIMARY KEY,
  agent_id     TEXT NOT NULL,
  user_id      INTEGER NOT NULL DEFAULT 0,
  source_type  TEXT NOT NULL,
  source_key   TEXT NOT NULL,
  title        TEXT NOT NULL DEFAULT '',
  session_key  TEXT NOT NULL DEFAULT '',
  pushed_at    INTEGER NOT NULL,
  UNIQUE(agent_id, source_type, source_key)
);

CREATE INDEX IF NOT EXISTS idx_proactive_push_log_agent_time
  ON proactive_push_log(agent_id, pushed_at DESC);

CREATE INDEX IF NOT EXISTS idx_proactive_push_log_agent_source
  ON proactive_push_log(agent_id, source_type, pushed_at DESC);

UPDATE _schema_version SET version = 42;
