UPDATE proactive_care_config SET news_cooldown_hours = 4 WHERE news_cooldown_hours = 12;

UPDATE _schema_version SET version = 45;
