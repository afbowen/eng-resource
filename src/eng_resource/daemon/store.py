"""SQLite storage and the daemon's elapsed-time clock."""

import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from ..protocol import encode

SCHEMA = 3
SQL = """
BEGIN IMMEDIATE;
CREATE TABLE host (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1), host_id TEXT NOT NULL,
    config TEXT NOT NULL, config_revision INTEGER NOT NULL, mode TEXT NOT NULL,
    mode_revision INTEGER NOT NULL
);
CREATE TABLE resources (
    resource_id TEXT PRIMARY KEY, generation INTEGER NOT NULL,
    observation_boot TEXT NOT NULL, observed_elapsed REAL NOT NULL, observed_time TEXT NOT NULL
);
CREATE TABLE principals (principal_id TEXT PRIMARY KEY, uid INTEGER NOT NULL UNIQUE);
CREATE TABLE observation_reports (
    resource_id TEXT NOT NULL REFERENCES resources(resource_id), report_id TEXT NOT NULL,
    PRIMARY KEY(resource_id, report_id)
);
CREATE TABLE leases (
    lease_id TEXT PRIMARY KEY, principal_id TEXT NOT NULL, project TEXT NOT NULL,
    intent TEXT NOT NULL, purpose TEXT, state TEXT NOT NULL, revision INTEGER NOT NULL,
    boot_id TEXT NOT NULL, started_elapsed REAL NOT NULL, heartbeat_elapsed REAL NOT NULL, hard_elapsed REAL NOT NULL,
    heartbeat_time TEXT NOT NULL, hard_time TEXT NOT NULL, reason TEXT, claims TEXT NOT NULL
);
CREATE INDEX lease_owner ON leases(principal_id, project, lease_id);
CREATE INDEX lease_expiry ON leases(state, heartbeat_elapsed);
CREATE TABLE holds (
    domain TEXT NOT NULL, lease_id TEXT NOT NULL REFERENCES leases(lease_id),
    resource_id TEXT NOT NULL REFERENCES resources(resource_id),
    capability TEXT NOT NULL, mode TEXT NOT NULL,
    PRIMARY KEY(domain, lease_id, resource_id)
);
CREATE INDEX hold_lease ON holds(lease_id);
CREATE INDEX hold_resource ON holds(resource_id);
CREATE TABLE operations (
    principal_id TEXT NOT NULL, project TEXT NOT NULL, operation_id TEXT NOT NULL,
    digest TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY(principal_id, project, operation_id)
);
CREATE TABLE audit (
    sequence INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE, time TEXT NOT NULL,
    principal_id TEXT, project TEXT, action TEXT NOT NULL, outcome TEXT NOT NULL,
    reason TEXT NOT NULL, request_id TEXT, operation_id TEXT,
    config_revision INTEGER NOT NULL, mode_revision INTEGER NOT NULL, details TEXT NOT NULL
);
CREATE INDEX audit_project ON audit(project, sequence);
"""
JOB_SQL = """
CREATE TABLE jobs (
    job_id TEXT PRIMARY KEY, lease_id TEXT NOT NULL UNIQUE REFERENCES leases(lease_id),
    state TEXT NOT NULL, source_sha256 TEXT NOT NULL, source_b64 TEXT,
    timeout_seconds INTEGER NOT NULL, result TEXT
);
"""

P3_JOB_SQL = """
ALTER TABLE jobs RENAME COLUMN source_sha256 TO input_sha256;
ALTER TABLE jobs ADD COLUMN profile TEXT NOT NULL DEFAULT 'synthetic-python';
ALTER TABLE jobs ADD COLUMN spec TEXT;
CREATE TABLE job_artifacts (
    job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
    data BLOB NOT NULL
);
"""

@dataclass(frozen=True)
class Moment:
    boot_id: str
    elapsed: float
    wall: float

    def time(self, offset=0):
        return datetime.fromtimestamp(self.wall + offset, timezone.utc).isoformat()


class Clock:
    def __init__(self):
        self.boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def now(self):
        return Moment(self.boot_id, time.clock_gettime(time.CLOCK_BOOTTIME), time.time())


class Store:
    def __init__(self, path):
        self.path = path

    def initialize(self, config, moment):
        with self._connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA:
                return
            if version in (1, 2):
                create_jobs = JOB_SQL if version == 1 else ""
                db.executescript(f"BEGIN IMMEDIATE;\n{create_jobs}{P3_JOB_SQL}\nPRAGMA user_version = {SCHEMA};\nCOMMIT;")
                return
            if version != 0 or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise RuntimeError(f"Unsupported or unversioned database schema {version}")
            if config is None:
                raise RuntimeError("A bootstrap configuration is required for a new state database")
            db.executescript(SQL + JOB_SQL + P3_JOB_SQL)
            db.execute("INSERT INTO host VALUES (1, ?, ?, 1, 'normal', 1)", (str(uuid4()), encode(config.document)))
            db.executemany("INSERT INTO principals VALUES (?, ?)",
                           ((actor["principal_id"], uid) for uid, actor in config.actors.items()))
            for resource_id, resource in config.resources.items():
                db.execute("INSERT INTO resources VALUES (?, 1, ?, ?, ?)", (
                    resource_id, moment.boot_id, moment.elapsed, moment.time(),
                ))
                if report_id := resource["observation"].get("report_id"):
                    db.execute("INSERT INTO observation_reports VALUES (?, ?)", (resource_id, report_id))
            db.execute(f"PRAGMA user_version = {SCHEMA}")
            db.commit()

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self.path, timeout=1.0, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = FULL")
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
