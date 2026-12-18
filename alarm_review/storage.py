"""SQLite persistence for the new core review domain."""

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .domain import AlarmRecord, ReviewBatch


def _now() -> str:
    return datetime.now(UTC).isoformat()


class LocalStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            self._create_schema(db)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @staticmethod
    def _create_schema(db: sqlite3.Connection) -> None:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS alarms (
                alarm_id TEXT PRIMARY KEY,
                platform_id TEXT,
                data_id TEXT,
                alert_id TEXT,
                created_at TEXT,
                alarm_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS review_batches (
                batch_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS review_items (
                batch_id TEXT NOT NULL REFERENCES review_batches(batch_id) ON DELETE CASCADE,
                alarm_id TEXT NOT NULL REFERENCES alarms(alarm_id) ON DELETE CASCADE,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (batch_id, alarm_id)
            );
            CREATE TABLE IF NOT EXISTS analysis_jobs (
                job_id TEXT PRIMARY KEY,
                alarm_id TEXT NOT NULL REFERENCES alarms(alarm_id) ON DELETE CASCADE,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                subject_id TEXT,
                source TEXT NOT NULL,
                detail_json TEXT,
                created_at TEXT NOT NULL
            );
            """
        )

    def upsert_alarm(self, alarm: AlarmRecord) -> str:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                """
                INSERT INTO alarms
                    (alarm_id, platform_id, data_id, alert_id, created_at, alarm_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alarm_id) DO UPDATE SET
                    platform_id=excluded.platform_id, data_id=excluded.data_id,
                    alert_id=excluded.alert_id, created_at=excluded.created_at,
                    alarm_json=excluded.alarm_json, updated_at=excluded.updated_at
                """,
                (alarm.alarm_id, alarm.platform_id, alarm.data_id, alarm.alert_id,
                 alarm.created_at, json.dumps(alarm.raw, ensure_ascii=False), timestamp),
            )
        return alarm.alarm_id

    def create_batch(self, name: str, batch_id: str | None = None) -> str:
        if not name.strip():
            raise ValueError("batch name is required")
        identifier = batch_id or uuid.uuid4().hex
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO review_batches VALUES (?, ?, 'open', ?, ?)",
                (identifier, name.strip(), timestamp, timestamp),
            )
        return identifier

    def add_to_batch(self, batch_id: str, alarms: list[AlarmRecord]) -> int:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            for alarm in alarms:
                self._upsert_alarm_connection(db, alarm, timestamp)
                db.execute(
                    "INSERT OR IGNORE INTO review_items VALUES (?, ?, 'pending', ?, ?)",
                    (batch_id, alarm.alarm_id, timestamp, timestamp),
                )
            row = db.execute(
                "SELECT COUNT(*) AS count FROM review_items WHERE batch_id=?", (batch_id,)
            ).fetchone()
        return int(row["count"])

    @staticmethod
    def _upsert_alarm_connection(db, alarm: AlarmRecord, timestamp: str) -> None:
        db.execute(
            """INSERT INTO alarms VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(alarm_id) DO UPDATE SET alarm_json=excluded.alarm_json,
            updated_at=excluded.updated_at""",
            (alarm.alarm_id, alarm.platform_id, alarm.data_id, alarm.alert_id,
             alarm.created_at, json.dumps(alarm.raw, ensure_ascii=False), timestamp),
        )

    def get_batch(self, batch_id: str) -> tuple[ReviewBatch, list[str]] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT b.*, COUNT(i.alarm_id) AS item_count FROM review_batches b "
                "LEFT JOIN review_items i ON i.batch_id=b.batch_id "
                "WHERE b.batch_id=? GROUP BY b.batch_id", (batch_id,)
            ).fetchone()
            if row is None:
                return None
            items = db.execute(
                "SELECT alarm_id FROM review_items WHERE batch_id=? ORDER BY created_at",
                (batch_id,),
            ).fetchall()
        batch = ReviewBatch(**dict(row))
        return batch, [str(item["alarm_id"]) for item in items]
