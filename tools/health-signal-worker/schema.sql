-- Kiboto health signal: one row per install per ISO week (docs/HEALTH_SIGNAL.md)
CREATE TABLE IF NOT EXISTS reports (
  id TEXT NOT NULL,          -- random install id (not derived from the machine)
  week TEXT NOT NULL,        -- e.g. 2026-W43
  version TEXT NOT NULL,
  platform TEXT NOT NULL,
  arch TEXT NOT NULL,
  variant TEXT NOT NULL,
  drives TEXT NOT NULL,      -- a range: 0, 1-2, 3-4, 5-8, 9-16, 17+
  features TEXT NOT NULL,    -- comma-separated, from a fixed list
  edition TEXT NOT NULL DEFAULT 'unknown',  -- os, companion, other; unknown from versions before 2.0.7
  channel TEXT NOT NULL DEFAULT 'unknown',  -- release, main, dev; unknown from versions before 2.1.2
  age TEXT NOT NULL DEFAULT '',             -- 0-1w, 1-4w, 1-6m, 6m+ (schema 2)
  schema INTEGER NOT NULL DEFAULT 1,
  details TEXT NOT NULL DEFAULT '',         -- the usage details as JSON, when the install sends them
  PRIMARY KEY (id, week)
);
CREATE INDEX IF NOT EXISTS idx_reports_week ON reports (week);
-- An existing D1 database, once (each line fails harmlessly if the column is there):
--   ALTER TABLE reports ADD COLUMN channel TEXT NOT NULL DEFAULT 'unknown';
--   ALTER TABLE reports ADD COLUMN age TEXT NOT NULL DEFAULT '';
--   ALTER TABLE reports ADD COLUMN schema INTEGER NOT NULL DEFAULT 1;
--   ALTER TABLE reports ADD COLUMN details TEXT NOT NULL DEFAULT '';
