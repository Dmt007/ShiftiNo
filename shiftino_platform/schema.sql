PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sync_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id TEXT,
  source_key TEXT NOT NULL,
  requested_from TEXT,
  requested_to TEXT,
  status TEXT NOT NULL CHECK (status IN ('queued','running','succeeded','partial','failed')),
  started_at TEXT NOT NULL,
  finished_at TEXT,
  pages_read INTEGER NOT NULL DEFAULT 0,
  rows_read INTEGER NOT NULL DEFAULT 0,
  rows_written INTEGER NOT NULL DEFAULT 0,
  last_successful_snapshot_id INTEGER,
  retry_count INTEGER NOT NULL DEFAULT 0,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  progress_current INTEGER NOT NULL DEFAULT 0,
  progress_total INTEGER NOT NULL DEFAULT 0,
  progress_message TEXT,
  error_code TEXT,
  error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_runs_source_started ON sync_runs(source_key, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_sync_runs_batch ON sync_runs(batch_id);

CREATE TABLE IF NOT EXISTS attendance_warning_checks (
  run_id INTEGER PRIMARY KEY REFERENCES sync_runs(id) ON DELETE CASCADE,
  date_from TEXT NOT NULL,
  date_to TEXT NOT NULL,
  follow_up_count INTEGER NOT NULL,
  new_recipient_count INTEGER NOT NULL,
  tomorrow_open_shift_count INTEGER NOT NULL DEFAULT 0,
  tomorrow_open_slot_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS raw_source_snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sync_run_id INTEGER NOT NULL REFERENCES sync_runs(id),
  source_key TEXT NOT NULL,
  request_url TEXT NOT NULL,
  request_params TEXT NOT NULL DEFAULT '{}',
  captured_at TEXT NOT NULL,
  page_number INTEGER,
  payload_type TEXT NOT NULL DEFAULT 'json',
  payload_json TEXT NOT NULL,
  payload_sha256 TEXT NOT NULL,
  is_complete INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_raw_snapshots_run ON raw_source_snapshots(sync_run_id);
CREATE INDEX IF NOT EXISTS idx_raw_snapshots_source_time ON raw_source_snapshots(source_key, captured_at DESC);

CREATE TABLE IF NOT EXISTS data_quality_issues (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  severity TEXT NOT NULL CHECK (severity IN ('info','warning','blocking')),
  rule_code TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_key TEXT,
  details_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_quality_open ON data_quality_issues(resolved_at, severity);
CREATE INDEX IF NOT EXISTS idx_quality_run ON data_quality_issues(sync_run_id);

CREATE TABLE IF NOT EXISTS entity_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_type TEXT NOT NULL,
  entity_key TEXT NOT NULL,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  valid_from TEXT NOT NULL,
  valid_to TEXT,
  payload_json TEXT NOT NULL,
  payload_sha256 TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_entity_history_lookup ON entity_history(entity_type, entity_key, valid_from DESC);
CREATE INDEX IF NOT EXISTS idx_entity_history_current ON entity_history(entity_type, entity_key, valid_to);

CREATE TABLE IF NOT EXISTS shifts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_shift_id TEXT NOT NULL UNIQUE,
  task_id TEXT,
  task_name TEXT,
  title TEXT NOT NULL,
  start_at TEXT NOT NULL,
  end_at TEXT NOT NULL,
  total_capacity INTEGER NOT NULL CHECK (total_capacity >= 0),
  booked_count INTEGER NOT NULL DEFAULT 0 CHECK (booked_count >= 0),
  is_active INTEGER NOT NULL DEFAULT 0,
  canceled_at TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  source_payload TEXT NOT NULL,
  location_code TEXT,
  location_name TEXT,
  shift_key TEXT,
  shift_core_key TEXT
);

CREATE INDEX IF NOT EXISTS idx_shifts_start ON shifts(start_at);
CREATE INDEX IF NOT EXISTS idx_shifts_task_start ON shifts(task_name, start_at);
CREATE INDEX IF NOT EXISTS idx_shifts_date_task_location ON shifts(start_at, task_name, location_name, is_active);
CREATE INDEX IF NOT EXISTS idx_shifts_last_seen ON shifts(last_seen_at);

-- An older workbook may have created a local shift before the live list was synced.
CREATE VIEW IF NOT EXISTS reportable_shifts AS
SELECT s.* FROM shifts s
WHERE s.canceled_at IS NULL AND (s.source_shift_id NOT LIKE 'excel-shift:%' OR NOT EXISTS (
  SELECT 1 FROM shifts canceled
  WHERE canceled.source_shift_id NOT LIKE 'excel-shift:%' AND canceled.canceled_at IS NOT NULL
    AND canceled.shift_core_key=s.shift_core_key
    AND (canceled.shift_key=s.shift_key OR (
      (s.location_code IS NULL OR canceled.location_code IS NULL OR s.location_code=canceled.location_code)
      AND NOT EXISTS (SELECT 1 FROM shifts exact
        WHERE exact.shift_key=s.shift_key AND exact.source_shift_id NOT LIKE 'excel-shift:%')
    ))
));

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_user_id TEXT NOT NULL UNIQUE,
  name TEXT,
  mobile TEXT,
  employee_code TEXT,
  gender TEXT,
  is_active INTEGER,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  source_payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_users_name ON users(name);
CREATE INDEX IF NOT EXISTS idx_users_last_seen ON users(last_seen_at);

CREATE TABLE IF NOT EXISTS user_groups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_group_id TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  source_payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_groups_last_seen ON user_groups(last_seen_at);

CREATE TABLE IF NOT EXISTS user_group_memberships (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_group_id TEXT NOT NULL,
  source_user_id TEXT NOT NULL,
  assigned_at TEXT,
  removed_at TEXT,
  is_current INTEGER NOT NULL DEFAULT 1,
  observed_at TEXT NOT NULL,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  UNIQUE(source_group_id, source_user_id)
);

CREATE INDEX IF NOT EXISTS idx_memberships_current ON user_group_memberships(source_group_id, is_current);
CREATE INDEX IF NOT EXISTS idx_memberships_user ON user_group_memberships(source_user_id, is_current);
CREATE INDEX IF NOT EXISTS idx_memberships_observed ON user_group_memberships(observed_at);

CREATE TABLE IF NOT EXISTS shift_reservations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_reservation_id TEXT,
  workbook_reservation_id TEXT,
  source_shift_id TEXT NOT NULL,
  source_user_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'reserved',
  reserved_at TEXT,
  canceled_at TEXT,
  observed_at TEXT NOT NULL,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  source_payload TEXT NOT NULL,
  shift_key TEXT,
  shift_core_key TEXT,
  UNIQUE(source_shift_id, source_user_id)
);

CREATE INDEX IF NOT EXISTS idx_reservations_shift ON shift_reservations(source_shift_id);
CREATE INDEX IF NOT EXISTS idx_reservations_user ON shift_reservations(source_user_id);
CREATE INDEX IF NOT EXISTS idx_reservations_source ON shift_reservations(source_reservation_id,source_user_id);
CREATE INDEX IF NOT EXISTS idx_reservations_shift_status_user ON shift_reservations(source_shift_id, status, source_user_id);
CREATE INDEX IF NOT EXISTS idx_reservations_observed ON shift_reservations(observed_at);

CREATE TABLE IF NOT EXISTS attendance_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_event_id TEXT NOT NULL UNIQUE,
  source_user_id TEXT NOT NULL,
  source_shift_id TEXT,
  event_type TEXT NOT NULL,
  event_at TEXT NOT NULL,
  status TEXT,
  observed_at TEXT NOT NULL,
  sync_run_id INTEGER REFERENCES sync_runs(id),
  source_payload TEXT NOT NULL,
  shift_key TEXT,
  shift_core_key TEXT
);

CREATE INDEX IF NOT EXISTS idx_attendance_user_time ON attendance_events(source_user_id, event_at);
CREATE INDEX IF NOT EXISTS idx_attendance_shift_status_user ON attendance_events(source_shift_id, status, source_user_id);
CREATE INDEX IF NOT EXISTS idx_attendance_observed ON attendance_events(observed_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_user_shift ON attendance_events(source_user_id, source_shift_id) WHERE source_shift_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  work_date TEXT NOT NULL,
  department TEXT NOT NULL,
  location_code TEXT NOT NULL,
  shift_code TEXT NOT NULL,
  plan_value INTEGER NOT NULL CHECK (plan_value >= 0),
  capacity_plan_value INTEGER CHECK (capacity_plan_value >= 0),
  attendance_plan_value INTEGER CHECK (attendance_plan_value >= 0),
  source TEXT NOT NULL DEFAULT 'user',
  opening_batch_id INTEGER,
  opening_period TEXT CHECK (opening_period IN ('AM', 'PM')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(work_date, department, location_code, shift_code)
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,
  actor TEXT,
  request_path TEXT,
  details_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bulk_sms_templates (
  campaign TEXT PRIMARY KEY,
  message TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deactivation_notices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mobile TEXT NOT NULL,
  name TEXT NOT NULL,
  sms_gender TEXT CHECK (sms_gender IN ('male', 'female', 'unknown')),
  sent_at TEXT,
  closed INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_current_deactivation_notice
  ON deactivation_notices(mobile) WHERE closed=0;

CREATE TABLE IF NOT EXISTS deactivation_reasons (
  notice_id INTEGER NOT NULL REFERENCES deactivation_notices(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  batch_id INTEGER NOT NULL,
  action TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  absences_at_warning INTEGER,
  absences_after_warning INTEGER,
  booking_deadline TEXT,
  PRIMARY KEY (notice_id, source, batch_id)
);

CREATE TABLE IF NOT EXISTS warning_batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  date_from TEXT NOT NULL,
  date_to TEXT NOT NULL,
  reservation_unit TEXT NOT NULL CHECK (reservation_unit IN ('days', 'shifts', 'absences')),
  minimum_bookings INTEGER NOT NULL CHECK (minimum_bookings > 0),
  absence_threshold_bp INTEGER CHECK (absence_threshold_bp BETWEEN 0 AND 10000),
  additional_absences INTEGER NOT NULL CHECK (additional_absences > 0),
  message_template TEXT,
  period TEXT NOT NULL,
  excluded_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE(date_from, date_to, reservation_unit, minimum_bookings,
         absence_threshold_bp, additional_absences, message_template, period)
);

CREATE TABLE IF NOT EXISTS warning_recipients (
  batch_id INTEGER NOT NULL REFERENCES warning_batches(id),
  mobile TEXT NOT NULL,
  source_user_id TEXT NOT NULL,
  employee_code TEXT,
  name TEXT NOT NULL,
  absence_count INTEGER NOT NULL CHECK (absence_count > 0),
  reserved_days INTEGER,
  reserved_count INTEGER,
  sms_gender TEXT CHECK (sms_gender IN ('male', 'female', 'unknown')),
  account_status TEXT CHECK (account_status IN ('manual_inactive', 'verified_inactive', 'verified_active')),
  sent_at TEXT,
  PRIMARY KEY(batch_id, mobile)
);

CREATE TABLE IF NOT EXISTS warning_dispatch_history (
  batch_id INTEGER NOT NULL,
  mobile TEXT NOT NULL,
  source_user_id TEXT NOT NULL,
  employee_code TEXT,
  sent_at TEXT NOT NULL,
  PRIMARY KEY(batch_id, mobile)
);

CREATE TABLE IF NOT EXISTS warning_test_contact (
  id INTEGER PRIMARY KEY CHECK (id=1),
  name TEXT NOT NULL,
  mobile TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS first_booking_batches (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL,
  deleted_at TEXT,
  minimum_weeks INTEGER NOT NULL CHECK (minimum_weeks > 0),
  deadline_weeks INTEGER NOT NULL CHECK (deadline_weeks > 0),
  message_template TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS first_booking_recipients (
  id INTEGER PRIMARY KEY,
  batch_id INTEGER NOT NULL REFERENCES first_booking_batches(id) ON DELETE CASCADE,
  source_user_id TEXT NOT NULL,
  employee_code TEXT,
  mobile TEXT NOT NULL,
  name TEXT NOT NULL,
  gender TEXT,
  joined_at TEXT NOT NULL,
  weeks_without_booking INTEGER NOT NULL,
  exported_at TEXT,
  sent_at TEXT,
  received_at TEXT,
  deadline_at TEXT,
  account_status TEXT,
  UNIQUE(batch_id,mobile)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_first_booking_sent_user
  ON first_booking_recipients(source_user_id) WHERE sent_at IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_first_booking_sent_mobile
  ON first_booking_recipients(mobile) WHERE sent_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at DESC);

CREATE TABLE IF NOT EXISTS opening_batches (
  id INTEGER PRIMARY KEY,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opening_shifts (
  id INTEGER PRIMARY KEY,
  batch_id INTEGER NOT NULL REFERENCES opening_batches(id),
  period TEXT NOT NULL,
  title TEXT NOT NULL,
  task TEXT NOT NULL,
  template_start TEXT NOT NULL,
  start_at TEXT NOT NULL,
  end_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  message TEXT NOT NULL DEFAULT '',
  shift_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_opening_shifts_batch ON opening_shifts(batch_id,period);

CREATE TABLE IF NOT EXISTS opening_workbooks (
  batch_id INTEGER NOT NULL REFERENCES opening_batches(id),
  period TEXT NOT NULL,
  workbook BLOB NOT NULL,
  PRIMARY KEY(batch_id, period)
);
CREATE INDEX IF NOT EXISTS idx_plans_opening_batch ON plans(opening_batch_id, opening_period);

CREATE TABLE IF NOT EXISTS reservation_campaigns (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  date_from TEXT NOT NULL,
  date_to TEXT NOT NULL,
  minimum_bookings INTEGER NOT NULL CHECK (minimum_bookings > 0),
  reward_tomans INTEGER NOT NULL CHECK (reward_tomans > 0),
  budget_tomans INTEGER CHECK (budget_tomans > 0),
  created_at TEXT NOT NULL,
  CHECK (date_from <= date_to)
);

CREATE TABLE IF NOT EXISTS quests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  objective TEXT NOT NULL CHECK (objective IN ('engagement','retention','attendance','loyalty')),
  variant TEXT NOT NULL,
  audience_definition TEXT NOT NULL DEFAULT '{}',
  event_type TEXT NOT NULL CHECK (event_type IN ('attendance_confirmed','shift_completed','reservation_confirmed')),
  target_count INTEGER NOT NULL CHECK (target_count > 0),
  reward_tomans INTEGER NOT NULL CHECK (reward_tomans > 0),
  starts_at TEXT NOT NULL,
  ends_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','scheduled','active','paused','completed','cancelled')),
  sms_start_template TEXT,
  sms_progress_template TEXT,
  sms_completion_template TEXT,
  progress_mode TEXT NOT NULL DEFAULT 'count' CHECK (progress_mode IN ('count','consecutive')),
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quest_members (
  quest_id INTEGER NOT NULL REFERENCES quests(id) ON DELETE CASCADE,
  source_user_id TEXT NOT NULL,
  current_progress INTEGER NOT NULL DEFAULT 0 CHECK (current_progress >= 0),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','completed','expired','cancelled')),
  reward_status TEXT NOT NULL DEFAULT 'not_earned' CHECK (reward_status IN ('not_earned','earned','pending_approval','approved','paid','cancelled','reversed')),
  reward_tomans INTEGER NOT NULL DEFAULT 0 CHECK (reward_tomans >= 0),
  snapshot_at TEXT NOT NULL,
  completed_at TEXT,
  PRIMARY KEY (quest_id, source_user_id)
);

CREATE TABLE IF NOT EXISTS quest_progress (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  quest_id INTEGER NOT NULL,
  source_user_id TEXT NOT NULL,
  source_event_id TEXT NOT NULL,
  progress_number INTEGER NOT NULL CHECK (progress_number > 0),
  created_at TEXT NOT NULL,
  UNIQUE (quest_id, source_event_id),
  FOREIGN KEY (quest_id, source_user_id) REFERENCES quest_members(quest_id, source_user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_quest_members_user ON quest_members(source_user_id, status);
CREATE INDEX IF NOT EXISTS idx_quest_progress_member ON quest_progress(quest_id, source_user_id, created_at);

CREATE TABLE IF NOT EXISTS quest_sms_dispatches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  quest_id INTEGER NOT NULL REFERENCES quests(id) ON DELETE CASCADE,
  source_user_id TEXT NOT NULL,
  stage TEXT NOT NULL CHECK (stage IN ('start','progress','completion')),
  message TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(quest_id, source_user_id, stage, message)
);

CREATE TABLE IF NOT EXISTS sync_locks (
  lock_key TEXT PRIMARY KEY,
  source_key TEXT NOT NULL,
  acquired_at TEXT NOT NULL,
  owner TEXT NOT NULL
);
