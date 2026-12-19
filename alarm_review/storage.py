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
                attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt_at TEXT,
                claimed_at TEXT,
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
            CREATE TABLE IF NOT EXISTS human_reviews (
                alarm_id TEXT PRIMARY KEY REFERENCES alarms(alarm_id) ON DELETE CASCADE,
                verdict TEXT NOT NULL CHECK (verdict IN ('positive', 'negative', 'uncertain')),
                note TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(review_items)")}
        if "attempts" not in columns:
            db.execute("ALTER TABLE review_items ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        if "next_attempt_at" not in columns:
            db.execute("ALTER TABLE review_items ADD COLUMN next_attempt_at TEXT")
        if "claimed_at" not in columns:
            db.execute("ALTER TABLE review_items ADD COLUMN claimed_at TEXT")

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

    def get_alarm(self, alarm_id: str) -> AlarmRecord | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT alarm_json FROM alarms WHERE alarm_id=?", (str(alarm_id),)
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["alarm_json"])
        if not payload.get("data_id"):
            payload["data_id"] = str(alarm_id)
        return AlarmRecord.from_crip(payload)

    def save_analysis_job(self, alarm_id: str, status: str, result: dict | None = None,
                          error: str | None = None, job_id: str | None = None) -> str:
        identifier = job_id or uuid.uuid4().hex
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT INTO analysis_jobs
                (job_id, alarm_id, status, attempts, result_json, error, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET status=excluded.status,
                attempts=analysis_jobs.attempts+1, result_json=excluded.result_json,
                error=excluded.error, updated_at=excluded.updated_at""",
                (identifier, str(alarm_id), status,
                 json.dumps(result, ensure_ascii=False) if result is not None else None,
                 error, timestamp, timestamp),
            )
        return identifier

    def latest_analysis(self, alarm_id: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT * FROM analysis_jobs WHERE alarm_id=? ORDER BY updated_at DESC LIMIT 1",
                (str(alarm_id),),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["result"] = json.loads(result.pop("result_json")) if result["result_json"] else None
        return result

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
            batch = db.execute(
                "SELECT status FROM review_batches WHERE batch_id=?", (batch_id,)
            ).fetchone()
            if batch is None:
                raise KeyError(batch_id)
            if batch["status"] in {
                "cancelling", "completed", "completed_with_errors", "failed", "cancelled",
            }:
                raise ValueError("cannot add items to a terminal batch")
            for alarm in alarms:
                self._upsert_alarm_connection(db, alarm, timestamp)
                db.execute(
                    "INSERT OR IGNORE INTO review_items "
                    "(batch_id, alarm_id, status, attempts, created_at, updated_at) "
                    "VALUES (?, ?, 'queued', 0, ?, ?)",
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

    def get_batch_item_status(self, batch_id: str, alarm_id: str) -> str | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT status FROM review_items WHERE batch_id=? AND alarm_id=?",
                (batch_id, alarm_id),
            ).fetchone()
        return str(row["status"]) if row else None

    def get_batch_items(self, batch_id: str) -> list[dict]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT batch_id, alarm_id, status, attempts, next_attempt_at, claimed_at, "
                "created_at, updated_at FROM review_items WHERE batch_id=? ORDER BY created_at",
                (batch_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def claim_next_batch_item(self, now: str | None = None) -> dict | None:
        """Atomically claim one ready item so concurrent workers cannot duplicate it."""
        timestamp = now or _now()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT i.batch_id, i.alarm_id, i.attempts FROM review_items i "
                "JOIN review_batches b ON b.batch_id=i.batch_id "
                "WHERE i.status IN ('queued', 'retrying') "
                "AND (i.next_attempt_at IS NULL OR i.next_attempt_at <= ?) "
                "AND b.status IN ('open', 'running') ORDER BY i.created_at LIMIT 1",
                (timestamp,),
            ).fetchone()
            if row is None:
                db.commit()
                return None
            updated = db.execute(
                "UPDATE review_items SET status='running', claimed_at=?, updated_at=? "
                "WHERE batch_id=? AND alarm_id=? AND status IN ('queued', 'retrying')",
                (timestamp, timestamp, row["batch_id"], row["alarm_id"]),
            )
            if updated.rowcount != 1:
                db.rollback()
                return None
            db.execute(
                "UPDATE review_batches SET status='running', updated_at=? "
                "WHERE batch_id=? AND status='open'",
                (timestamp, row["batch_id"]),
            )
            db.commit()
            return {"batch_id": row["batch_id"], "alarm_id": row["alarm_id"],
                    "attempts": int(row["attempts"])}

    def complete_batch_item(self, batch_id: str, alarm_id: str, status: str,
                            error: str | None = None) -> None:
        if status not in {"completed", "failed_final", "cancelled"}:
            raise ValueError("invalid terminal item status")
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE review_items SET status=?, updated_at=?, claimed_at=NULL "
                "WHERE batch_id=? AND alarm_id=? AND status='running'",
                (status, timestamp, batch_id, alarm_id),
            )
            if error:
                db.execute("UPDATE analysis_jobs SET error=? WHERE alarm_id=? AND status='failed'",
                           (error, alarm_id))
            self._refresh_batch_status(db, batch_id, timestamp)

    def retry_batch_item(self, batch_id: str, alarm_id: str, delay_seconds: int,
                         error: str | None = None) -> None:
        timestamp = _now()
        due = datetime.fromisoformat(timestamp) .timestamp() + delay_seconds
        due_at = datetime.fromtimestamp(due, UTC).isoformat()
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE review_items SET status='retrying', attempts=attempts+1, "
                "next_attempt_at=?, updated_at=?, claimed_at=NULL "
                "WHERE batch_id=? AND alarm_id=? AND status='running'",
                (due_at, timestamp, batch_id, alarm_id),
            )
            if error:
                db.execute("UPDATE analysis_jobs SET error=? WHERE alarm_id=? AND status='failed'",
                           (error, alarm_id))
            db.execute("UPDATE review_batches SET status='running', updated_at=? WHERE batch_id=?",
                       (timestamp, batch_id))

    def cancel_batch(self, batch_id: str) -> bool:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            changed = db.execute(
                "UPDATE review_batches SET status='cancelling', updated_at=? "
                "WHERE batch_id=? AND status NOT IN ('completed', 'completed_with_errors', 'failed', 'cancelled')",
                (timestamp, batch_id),
            ).rowcount
            db.execute(
                "UPDATE review_items SET status='cancelled', updated_at=? "
                "WHERE batch_id=? AND status IN ('queued', 'retrying')",
                (timestamp, batch_id),
            )
            db.execute(
                "UPDATE analysis_jobs SET status='cancelled', error='BATCH_CANCELLED', updated_at=? "
                "WHERE status='running' AND alarm_id IN ("
                "SELECT alarm_id FROM review_items WHERE batch_id=?"
                ")",
                (timestamp, batch_id),
            )
            self._refresh_batch_status(db, batch_id, timestamp)
        return changed > 0

    def retry_failed_items(self, batch_id: str) -> int:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            count = db.execute(
                "UPDATE review_items SET status='queued', attempts=0, next_attempt_at=NULL, "
                "claimed_at=NULL, updated_at=? WHERE batch_id=? AND status='failed_final'",
                (timestamp, batch_id),
            ).rowcount
            if count:
                db.execute("UPDATE review_batches SET status='open', updated_at=? WHERE batch_id=?",
                           (timestamp, batch_id))
        return count

    @staticmethod
    def _refresh_batch_status(db: sqlite3.Connection, batch_id: str, timestamp: str) -> None:
        batch = db.execute(
            "SELECT status FROM review_batches WHERE batch_id=?", (batch_id,)
        ).fetchone()
        if batch is None:
            return
        statuses = [row["status"] for row in db.execute(
            "SELECT status FROM review_items WHERE batch_id=?", (batch_id,)
        )]
        if not statuses:
            if batch["status"] == "cancelling":
                db.execute(
                    "UPDATE review_batches SET status='cancelled', updated_at=? "
                    "WHERE batch_id=?",
                    (timestamp, batch_id),
                )
            return
        if any(status in {"queued", "retrying", "running"} for status in statuses):
            next_status = "cancelling" if batch["status"] == "cancelling" else "running"
        elif batch["status"] == "cancelling" or all(status == "cancelled" for status in statuses):
            next_status = "cancelled"
        elif all(status == "completed" for status in statuses):
            next_status = "completed"
        elif all(status == "failed_final" for status in statuses):
            next_status = "failed"
        else:
            next_status = "completed_with_errors"
        db.execute("UPDATE review_batches SET status=?, updated_at=? WHERE batch_id=?",
                   (next_status, timestamp, batch_id))

    def recover_running_items(self) -> int:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            count = db.execute(
                "UPDATE review_items SET status=CASE WHEN "
                "(SELECT status FROM review_batches WHERE batch_id=review_items.batch_id)="
                "'cancelling' THEN 'cancelled' ELSE 'queued' END, "
                "claimed_at=NULL, updated_at=? WHERE status='running'", (timestamp,)
            ).rowcount
            for row in db.execute("SELECT batch_id FROM review_batches WHERE status IN ('running', 'cancelling')"):
                self._refresh_batch_status(db, row["batch_id"], timestamp)
        return count

    def batch_for_alarm(self, alarm_id: str) -> str | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT batch_id FROM review_items WHERE alarm_id=? ORDER BY updated_at DESC LIMIT 1",
                (str(alarm_id),),
            ).fetchone()
        return str(row["batch_id"]) if row else None

    def update_alarm_queue_status(self, alarm_id: str, status: str) -> None:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE review_items SET status=?, updated_at=? WHERE alarm_id=?",
                (status, timestamp, str(alarm_id)),
            )

    def latest_batch(self) -> tuple[ReviewBatch, list[str]] | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT batch_id FROM review_batches ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        return self.get_batch(str(row["batch_id"])) if row else None

    def has_alarm(self, alarm_id: str) -> bool:
        with closing(self.connect()) as db:
            row = db.execute("SELECT 1 FROM alarms WHERE alarm_id=?", (alarm_id,)).fetchone()
        return row is not None

    def save_review(self, alarm_id: str, verdict: str, note: str = "", source: str = "client") -> dict:
        if verdict not in {"positive", "negative", "uncertain"}:
            raise ValueError("invalid review verdict")
        if not self.has_alarm(alarm_id):
            raise KeyError(alarm_id)
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT INTO human_reviews (alarm_id, verdict, note, source, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(alarm_id) DO UPDATE SET verdict=excluded.verdict,
                note=excluded.note, source=excluded.source, updated_at=excluded.updated_at""",
                (alarm_id, verdict, note, source, timestamp),
            )
            db.execute(
                """INSERT INTO audit_events
                (action, subject_id, source, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?)""",
                ("human_review", alarm_id, source, json.dumps({"verdict": verdict}), timestamp),
            )
        return self.get_review(alarm_id) or {}

    def get_review(self, alarm_id: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT alarm_id, verdict, note, source, updated_at FROM human_reviews WHERE alarm_id=?",
                (alarm_id,),
            ).fetchone()
        return dict(row) if row else None

    def audit(self, action: str, subject_id: str, source: str, detail: dict | None = None) -> None:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT INTO audit_events
                (action, subject_id, source, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?)""",
                (action, str(subject_id), source, json.dumps(detail or {}, ensure_ascii=False), timestamp),
            )
