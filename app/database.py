from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from .settings import settings


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    profile_name TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    tenancy_id TEXT NOT NULL,
    home_region TEXT NOT NULL,
    status TEXT NOT NULL,
    regions_json TEXT NOT NULL DEFAULT '[]',
    last_error TEXT,
    last_scan_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_default_account
    ON accounts(is_default) WHERE is_default = 1;

CREATE TABLE IF NOT EXISTS scans (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    component_status_json TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS scans_account_time
    ON scans(account_id, started_at DESC);

CREATE TABLE IF NOT EXISTS config_items (
    id TEXT PRIMARY KEY,
    scan_id TEXT NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_key TEXT NOT NULL,
    normalized_json TEXT NOT NULL,
    source_ref_json TEXT NOT NULL,
    sync_supported INTEGER NOT NULL DEFAULT 0,
    UNIQUE(scan_id, resource_type, resource_key)
);
CREATE INDEX IF NOT EXISTS config_items_scan
    ON config_items(scan_id, category, resource_type);

CREATE TABLE IF NOT EXISTS sync_previews (
    id TEXT PRIMARY KEY,
    baseline_scan_id TEXT NOT NULL,
    target_scan_id TEXT NOT NULL,
    target_account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    items_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_jobs (
    id TEXT PRIMARY KEY,
    preview_id TEXT NOT NULL REFERENCES sync_previews(id) ON DELETE RESTRICT,
    target_account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS sync_items (
    id TEXT PRIMARY KEY,
    sync_job_id TEXT NOT NULL REFERENCES sync_jobs(id) ON DELETE CASCADE,
    difference_id TEXT NOT NULL,
    resource_key TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    message TEXT,
    verified_at TEXT
);

CREATE TABLE IF NOT EXISTS account_costs (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    currency TEXT,
    total_cost REAL,
    source_updated_at TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT
);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def json_load(value: str | None, default: Any = None) -> Any:
    if value is None:
        return default
    return json.loads(value)


def _connect(path: Path | None = None) -> sqlite3.Connection:
    db_path = path or settings.database_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def initialize(path: Path | None = None) -> None:
    with _connect(path) as connection:
        connection.executescript(SCHEMA)


@contextmanager
def transaction(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    connection = _connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@contextmanager
def read_connection(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    connection = _connect(path)
    try:
        yield connection
    finally:
        connection.close()


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None

