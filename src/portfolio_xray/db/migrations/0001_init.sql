CREATE TABLE accounts (
  account_key        TEXT PRIMARY KEY,
  institution        TEXT NOT NULL,
  label              TEXT NOT NULL,
  account_type       TEXT,
  authoritative_source TEXT NOT NULL,
  status             TEXT NOT NULL DEFAULT 'open',
  closed_on          TEXT,
  duplicate_of       TEXT REFERENCES accounts(account_key),
  number_hash        TEXT                     -- salted hash of the number alone, for cross-institution duplicates
);

CREATE TABLE import_files (
  file_hash    TEXT PRIMARY KEY,
  filename     TEXT NOT NULL,
  source_id    TEXT,
  status       TEXT NOT NULL,
  error        TEXT,
  imported_at  TEXT NOT NULL
);

-- A name the user gave, in the web app, to the account of a file that has no account number.
-- The next sync reads it; the web app never imports.
CREATE TABLE file_account_names (
  file_hash   TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  created_at  TEXT NOT NULL
);

CREATE TABLE sync_runs (
  run_id      INTEGER PRIMARY KEY,
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  status      TEXT NOT NULL DEFAULT 'running',   -- running | done | failed | interrupted
  pid         INTEGER,
  heartbeat_at TEXT,                             -- a running sync touches this; a stale one is dead
  stage       TEXT,                              -- the slow step now running: identifiers only
  stage_done  INTEGER,
  stage_total INTEGER,
  eta_seconds INTEGER,                           -- NULL until a rate is known
  report      TEXT                               -- JSON run report
);

-- One row per file in a run: what the web app draws as a bar. Never holds an amount.
CREATE TABLE sync_files (
  run_id      INTEGER NOT NULL REFERENCES sync_runs(run_id) ON DELETE CASCADE,
  position    INTEGER NOT NULL,                  -- order in the run
  file_hash   TEXT NOT NULL,
  name        TEXT NOT NULL,                     -- display name; long digit runs masked
  size_bytes  INTEGER,
  source_id   TEXT,                              -- detected brokerage, NULL when none matched
  status      TEXT NOT NULL,                     -- waiting | working | done | held | failed
  step        TEXT,                              -- reading | classifying | looking up funds | NULL
  done        INTEGER NOT NULL DEFAULT 0,
  total       INTEGER NOT NULL DEFAULT 0,
  detail      TEXT,                              -- why a file is held or failed
  updated_at  TEXT NOT NULL,
  PRIMARY KEY (run_id, position)
);

-- What the app is doing now, in plain text: tickers and identifiers only.
CREATE TABLE sync_activity (
  activity_id INTEGER PRIMARY KEY,
  run_id      INTEGER NOT NULL REFERENCES sync_runs(run_id) ON DELETE CASCADE,
  at          TEXT NOT NULL,
  text        TEXT NOT NULL
);
CREATE INDEX idx_sync_activity_run ON sync_activity(run_id, activity_id);

CREATE TABLE snapshots (
  snapshot_id    INTEGER PRIMARY KEY,
  account_key    TEXT NOT NULL REFERENCES accounts(account_key),
  statement_date TEXT NOT NULL,
  date_source    TEXT NOT NULL,
  source_id      TEXT NOT NULL,
  file_hash      TEXT REFERENCES import_files(file_hash),
  run_id         INTEGER REFERENCES sync_runs(run_id),
  status         TEXT NOT NULL,               -- building | active | held | incomplete
  cash_included  INTEGER NOT NULL DEFAULT 1,
  imported_at    TEXT NOT NULL
);
-- one visible snapshot per account and date; one `building` row may exist beside the one it replaces
CREATE UNIQUE INDEX idx_snapshots_visible  ON snapshots(account_key, statement_date) WHERE status != 'building';
CREATE UNIQUE INDEX idx_snapshots_building ON snapshots(account_key, statement_date) WHERE status = 'building';

CREATE TABLE positions (
  position_id       INTEGER PRIMARY KEY,
  snapshot_id       INTEGER NOT NULL REFERENCES snapshots(snapshot_id) ON DELETE CASCADE,
  symbol            TEXT,
  cusip             TEXT,
  isin              TEXT,
  description       TEXT NOT NULL,
  security_type     TEXT,
  quantity          TEXT,
  price             TEXT,
  market_value_cents INTEGER,
  currency          TEXT NOT NULL DEFAULT 'USD',
  cost_basis_cents  INTEGER,
  flag              TEXT,                     -- NULL | no_value | non_ordinary | non_usd
  raw_row           TEXT NOT NULL
);
CREATE INDEX idx_positions_snapshot ON positions(snapshot_id);

CREATE TABLE securities (
  security_id  TEXT PRIMARY KEY,
  figi TEXT, ticker TEXT, cusip TEXT, isin TEXT,
  name         TEXT,
  security_type TEXT,
  country      TEXT,
  sector       TEXT,
  market_cap   INTEGER,
  maturity_date TEXT,
  provider     TEXT,
  fetched_at   TEXT
);

CREATE TABLE fund_profiles (
  fund_ticker        TEXT PRIMARY KEY,
  name               TEXT,
  category           TEXT,
  asset_classes      TEXT,
  sector_weightings  TEXT,
  top_holdings       TEXT,
  fetched_at         TEXT
);

CREATE TABLE exposures (
  exposure_id     INTEGER PRIMARY KEY,
  snapshot_id     INTEGER NOT NULL REFERENCES snapshots(snapshot_id) ON DELETE CASCADE,
  position_id     INTEGER NOT NULL REFERENCES positions(position_id) ON DELETE CASCADE,
  source_holding  TEXT NOT NULL,
  security_id     TEXT REFERENCES securities(security_id),
  underlying_name TEXT NOT NULL,
  asset_class     TEXT NOT NULL,
  region TEXT, market_type TEXT, cap TEXT, style TEXT, sector TEXT,
  bond_type TEXT, maturity_bucket TEXT,
  alt_type TEXT,
  method          TEXT NOT NULL,
  estimate        INTEGER NOT NULL DEFAULT 0,  -- 1 = from an override marked "estimate"
  value_cents     INTEGER NOT NULL,
  data_as_of      TEXT,
  note            TEXT
);
CREATE INDEX idx_exposures_snapshot ON exposures(snapshot_id);
CREATE INDEX idx_exposures_position ON exposures(position_id);

CREATE TABLE review_items (
  item_id     INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL,
  ref         TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'open',
  created_at  TEXT NOT NULL,
  resolved_at TEXT
);

-- Latest active or incomplete snapshot per open account, joined to its exposure rows.
-- Phase 2: look-through
CREATE TABLE funds (
  fund_ticker TEXT PRIMARY KEY,
  cik TEXT, series_id TEXT, class_id TEXT,
  fetched_at TEXT
);
CREATE INDEX idx_funds_series ON funds(series_id);

CREATE TABLE fund_filings (                   -- one row per period; never overwritten
  filing_id    INTEGER PRIMARY KEY,
  series_id    TEXT NOT NULL,
  period_date  TEXT NOT NULL,
  accession_no TEXT NOT NULL,
  other_derivatives_weight REAL,
  fetched_at   TEXT NOT NULL,
  UNIQUE (series_id, period_date)
);

CREATE TABLE fund_holdings (
  filing_id      INTEGER NOT NULL REFERENCES fund_filings(filing_id) ON DELETE CASCADE,
  line_no        INTEGER NOT NULL,
  security_id    TEXT REFERENCES securities(security_id),
  name           TEXT NOT NULL,
  cusip TEXT, isin TEXT,
  value_cents    INTEGER NOT NULL,
  bucket         TEXT NOT NULL,               -- included | other | lending_collateral
  weight         REAL,
  asset_category TEXT, issuer_category TEXT, country TEXT, maturity_date TEXT,
  payoff_profile TEXT,
  child_series_id TEXT,
  PRIMARY KEY (filing_id, line_no)
);

CREATE TABLE identifier_map (                 -- OpenFIGI results, including misses
  id_type TEXT NOT NULL, id_value TEXT NOT NULL,
  security_id TEXT,                           -- NULL = looked up, not found
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (id_type, id_value)
);

CREATE TABLE reference_sets (
  set_name TEXT NOT NULL,
  security_id TEXT NOT NULL,
  period_date TEXT NOT NULL,
  PRIMARY KEY (set_name, security_id)
);

CREATE VIEW v_current_snapshots AS
SELECT s.*, a.institution, a.account_type, a.label
FROM snapshots s
JOIN accounts a ON a.account_key = s.account_key
WHERE a.status = 'open'
  AND s.status IN ('active', 'incomplete')
  AND s.statement_date = (
    SELECT MAX(s2.statement_date) FROM snapshots s2
    WHERE s2.account_key = s.account_key AND s2.status IN ('active', 'incomplete')
  );

CREATE VIEW v_current_exposures AS
SELECT e.*, cs.account_key, cs.account_type, cs.institution, cs.statement_date, cs.label
FROM exposures e
JOIN v_current_snapshots cs ON cs.snapshot_id = e.snapshot_id;
