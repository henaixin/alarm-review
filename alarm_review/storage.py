"""SQLite persistence for the new core review domain."""

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .domain import AlarmRecord, ReviewBatch
from .typesafe import DEFAULT_NEGATIVE_THRESHOLD, DEFAULT_POSITIVE_THRESHOLD, validate_thresholds

SYNC_CLAIM_TIMEOUT_SECONDS = 300
SQLITE_IN_BATCH_SIZE = 500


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
                updated_at TEXT NOT NULL,
                filters_json TEXT NOT NULL DEFAULT '{}',
                matched_count INTEGER NOT NULL DEFAULT 0,
                added_count INTEGER NOT NULL DEFAULT 0,
                excluded_count INTEGER NOT NULL DEFAULT 0,
                excluded_json TEXT NOT NULL DEFAULT '[]',
                truncated INTEGER NOT NULL DEFAULT 0,
                positive_threshold REAL NOT NULL DEFAULT 0.8,
                negative_threshold REAL NOT NULL DEFAULT 0.7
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
                revision INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS review_syncs (
                sync_key TEXT PRIMARY KEY,
                alarm_id TEXT NOT NULL REFERENCES alarms(alarm_id) ON DELETE CASCADE,
                verdict TEXT NOT NULL CHECK (verdict IN ('positive', 'negative', 'uncertain')),
                status TEXT NOT NULL,
                error TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                last_attempt_at TEXT,
                success_at TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_review_syncs_alarm_updated
                ON review_syncs(alarm_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_alarms_created_at
                ON alarms(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_review_items_batch_status_created
                ON review_items(batch_id, status, created_at);
            CREATE INDEX IF NOT EXISTS idx_review_items_alarm_batch
                ON review_items(alarm_id, batch_id);
            CREATE INDEX IF NOT EXISTS idx_analysis_jobs_alarm_updated
                ON analysis_jobs(alarm_id, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_human_reviews_updated
                ON human_reviews(updated_at DESC);
            """
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(review_items)")}
        if "attempts" not in columns:
            db.execute("ALTER TABLE review_items ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        if "next_attempt_at" not in columns:
            db.execute("ALTER TABLE review_items ADD COLUMN next_attempt_at TEXT")
        if "claimed_at" not in columns:
            db.execute("ALTER TABLE review_items ADD COLUMN claimed_at TEXT")
        review_columns = {row["name"] for row in db.execute("PRAGMA table_info(human_reviews)")}
        if "revision" not in review_columns:
            db.execute("ALTER TABLE human_reviews ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
        batch_columns = {row["name"] for row in db.execute("PRAGMA table_info(review_batches)")}
        if "filters_json" not in batch_columns:
            db.execute("ALTER TABLE review_batches ADD COLUMN filters_json TEXT NOT NULL DEFAULT '{}'")
        if "matched_count" not in batch_columns:
            db.execute("ALTER TABLE review_batches ADD COLUMN matched_count INTEGER NOT NULL DEFAULT 0")
        if "added_count" not in batch_columns:
            db.execute("ALTER TABLE review_batches ADD COLUMN added_count INTEGER NOT NULL DEFAULT 0")
        if "excluded_count" not in batch_columns:
            db.execute("ALTER TABLE review_batches ADD COLUMN excluded_count INTEGER NOT NULL DEFAULT 0")
        if "excluded_json" not in batch_columns:
            db.execute("ALTER TABLE review_batches ADD COLUMN excluded_json TEXT NOT NULL DEFAULT '[]'")
        if "truncated" not in batch_columns:
            db.execute("ALTER TABLE review_batches ADD COLUMN truncated INTEGER NOT NULL DEFAULT 0")
        if "positive_threshold" not in batch_columns:
            db.execute(
                "ALTER TABLE review_batches ADD COLUMN positive_threshold REAL NOT NULL DEFAULT 0.8"
            )
        if "negative_threshold" not in batch_columns:
            db.execute(
                "ALTER TABLE review_batches ADD COLUMN negative_threshold REAL NOT NULL DEFAULT 0.7"
            )

    def upsert_alarms(self, alarms: list[AlarmRecord]) -> list[str]:
        if not alarms:
            return []
        timestamp = _now()
        rows = [
            (
                alarm.alarm_id,
                alarm.platform_id,
                alarm.data_id,
                alarm.alert_id,
                alarm.created_at,
                json.dumps(alarm.raw, ensure_ascii=False),
                timestamp,
            )
            for alarm in alarms
        ]
        with closing(self.connect()) as db, db:
            db.executemany(
                """
                INSERT INTO alarms
                    (alarm_id, platform_id, data_id, alert_id, created_at, alarm_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alarm_id) DO UPDATE SET
                    platform_id=excluded.platform_id, data_id=excluded.data_id,
                    alert_id=excluded.alert_id, created_at=excluded.created_at,
                    alarm_json=excluded.alarm_json, updated_at=excluded.updated_at
                """,
                rows,
            )
        return [alarm.alarm_id for alarm in alarms]

    def upsert_alarm(self, alarm: AlarmRecord) -> str:
        self.upsert_alarms([alarm])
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

    def get_review_map(self, alarm_ids: list[str]) -> dict[str, dict]:
        ids = [str(alarm_id) for alarm_id in alarm_ids]
        if not ids:
            return {}
        with closing(self.connect()) as db:
            rows = []
            for start in range(0, len(ids), SQLITE_IN_BATCH_SIZE):
                chunk = ids[start:start + SQLITE_IN_BATCH_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                rows.extend(db.execute(
                    f"SELECT alarm_id, verdict, note, source, updated_at "
                    f"FROM human_reviews WHERE alarm_id IN ({placeholders})",
                    chunk,
                ).fetchall())
        return {str(row["alarm_id"]): dict(row) for row in rows}

    def get_alarm_statuses(self, alarm_ids: list[str]) -> dict[str, dict[str, dict | None]]:
        ids = [str(alarm_id) for alarm_id in alarm_ids]
        if not ids:
            return {}
        statuses = {alarm_id: {"analysis": None, "review": None} for alarm_id in ids}
        with closing(self.connect()) as db:
            review_rows = []
            analysis_rows = []
            for start in range(0, len(ids), SQLITE_IN_BATCH_SIZE):
                chunk = ids[start:start + SQLITE_IN_BATCH_SIZE]
                placeholders = ",".join("?" for _ in chunk)
                review_rows.extend(db.execute(
                    f"SELECT alarm_id, verdict, note, source, updated_at "
                    f"FROM human_reviews WHERE alarm_id IN ({placeholders})",
                    chunk,
                ).fetchall())
                analysis_rows.extend(db.execute(
                    f"SELECT job_id, alarm_id, status, attempts, result_json, error, "
                    f"created_at, updated_at FROM analysis_jobs "
                    f"WHERE alarm_id IN ({placeholders}) ORDER BY alarm_id, updated_at DESC",
                    chunk,
                ).fetchall())
        for row in review_rows:
            statuses[str(row["alarm_id"])]["review"] = dict(row)
        for row in analysis_rows:
            alarm_id = str(row["alarm_id"])
            if statuses[alarm_id]["analysis"] is not None:
                continue
            analysis = dict(row)
            analysis["result"] = (
                json.loads(analysis.pop("result_json"))
                if analysis["result_json"] else None
            )
            statuses[alarm_id]["analysis"] = analysis
        return statuses

    def update_alarm_platform_status(
        self,
        alarm_id: str,
        *,
        archived: int | None = None,
        handle_status: int | None = None,
    ) -> None:
        if archived is None and handle_status is None:
            return
        timestamp = _now()
        with closing(self.connect()) as db, db:
            row = db.execute(
                "SELECT alarm_json FROM alarms WHERE alarm_id=?", (str(alarm_id),)
            ).fetchone()
            if row is None:
                return
            payload = json.loads(row["alarm_json"])
            if archived is not None:
                payload["archived"] = archived
            if handle_status is not None:
                payload["handle_status"] = handle_status
            db.execute(
                "UPDATE alarms SET alarm_json=?, updated_at=? WHERE alarm_id=?",
                (json.dumps(payload, ensure_ascii=False), timestamp, str(alarm_id)),
            )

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

    def create_batch(
        self,
        name: str,
        batch_id: str | None = None,
        *,
        positive_threshold: float = DEFAULT_POSITIVE_THRESHOLD,
        negative_threshold: float = DEFAULT_NEGATIVE_THRESHOLD,
    ) -> str:
        if not name.strip():
            raise ValueError("batch name is required")
        positive_threshold, negative_threshold = validate_thresholds(
            positive_threshold, negative_threshold
        )
        identifier = batch_id or uuid.uuid4().hex
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO review_batches "
                "(batch_id, name, status, created_at, updated_at, positive_threshold, "
                "negative_threshold) VALUES (?, ?, 'open', ?, ?, ?, ?)",
                (
                    identifier, name.strip(), timestamp, timestamp,
                    positive_threshold, negative_threshold,
                ),
            )
        return identifier

    def add_to_batch(self, batch_id: str, alarms: list[AlarmRecord]) -> int:
        self.add_to_batch_with_summary(batch_id, alarms)
        batch = self.get_batch(batch_id)
        return batch[0].item_count if batch else 0

    def add_to_batch_with_summary(
        self,
        batch_id: str,
        alarms: list[AlarmRecord],
        *,
        filters: dict[str, Any] | None = None,
        matched_count: int | None = None,
        truncated: bool = False,
    ) -> dict[str, Any]:
        timestamp = _now()
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            summary = self._add_to_batch_connection(
                db,
                batch_id,
                alarms,
                timestamp,
                filters=filters,
                matched_count=matched_count,
                truncated=truncated,
            )
            db.commit()
        return summary

    def create_batch_from_alarms(
        self,
        name: str,
        alarms: list[AlarmRecord],
        *,
        filters: dict[str, Any],
        matched_count: int,
        truncated: bool = False,
        batch_id: str | None = None,
        positive_threshold: float = DEFAULT_POSITIVE_THRESHOLD,
        negative_threshold: float = DEFAULT_NEGATIVE_THRESHOLD,
    ) -> dict[str, Any]:
        if not name.strip():
            raise ValueError("batch name is required")
        positive_threshold, negative_threshold = validate_thresholds(
            positive_threshold, negative_threshold
        )
        timestamp = _now()
        identifier = batch_id or uuid.uuid4().hex
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO review_batches "
                "(batch_id, name, status, created_at, updated_at, positive_threshold, "
                "negative_threshold) VALUES (?, ?, 'open', ?, ?, ?, ?)",
                (
                    identifier, name.strip(), timestamp, timestamp,
                    positive_threshold, negative_threshold,
                ),
            )
            summary = self._add_to_batch_connection(
                db,
                identifier,
                alarms,
                timestamp,
                filters=filters,
                matched_count=matched_count,
                truncated=truncated,
            )
            db.commit()
        return summary

    def _add_to_batch_connection(
        self,
        db: sqlite3.Connection,
        batch_id: str,
        alarms: list[AlarmRecord],
        timestamp: str,
        *,
        filters: dict[str, Any] | None,
        matched_count: int | None,
        truncated: bool,
    ) -> dict[str, Any]:
        if truncated:
            raise ValueError("BATCH_QUERY_TRUNCATED")
        batch = db.execute(
            "SELECT status, filters_json, matched_count, added_count, excluded_count, "
            "excluded_json, truncated FROM review_batches WHERE batch_id=?",
            (batch_id,),
        ).fetchone()
        if batch is None:
            raise KeyError(batch_id)
        if batch["status"] in {
            "cancelling", "completed", "completed_with_errors", "failed", "cancelled"
        }:
            raise ValueError("BATCH_CLOSED")

        unique_alarms = list({alarm.alarm_id: alarm for alarm in alarms}.values())
        alarm_ids = [alarm.alarm_id for alarm in unique_alarms]
        alarm_id_set = set(alarm_ids)
        active_conflicts: dict[str, str] = {}
        if alarm_ids:
            rows = db.execute(
                "SELECT i.alarm_id, i.batch_id FROM review_items i "
                "JOIN review_batches b ON b.batch_id=i.batch_id "
                "WHERE i.batch_id<>? AND b.status IN ('open', 'running', 'cancelling') "
                "ORDER BY i.created_at",
                (batch_id,),
            ).fetchall()
            active_conflicts = {
                str(row["alarm_id"]): str(row["batch_id"])
                for row in rows if str(row["alarm_id"]) in alarm_id_set
            }

        existing = {
            str(row["alarm_id"])
            for row in db.execute(
                "SELECT alarm_id FROM review_items WHERE batch_id=?", (batch_id,)
            )
        }
        added_ids: list[str] = []
        excluded: list[dict[str, str]] = []
        for alarm in unique_alarms:
            if alarm.alarm_id in existing:
                excluded.append({"alarm_id": alarm.alarm_id, "reason": "already_in_batch"})
                continue
            conflict_batch = active_conflicts.get(alarm.alarm_id)
            if conflict_batch:
                excluded.append({
                    "alarm_id": alarm.alarm_id,
                    "reason": "active_batch",
                    "batch_id": conflict_batch,
                })
                continue
            self._upsert_alarm_connection(db, alarm, timestamp)
            db.execute(
                "INSERT INTO review_items "
                "(batch_id, alarm_id, status, attempts, created_at, updated_at) "
                "VALUES (?, ?, 'queued', 0, ?, ?)",
                (batch_id, alarm.alarm_id, timestamp, timestamp),
            )
            added_ids.append(alarm.alarm_id)

        item_count = int(db.execute(
            "SELECT COUNT(*) AS count FROM review_items WHERE batch_id=?", (batch_id,)
        ).fetchone()["count"])
        prior_excluded = json.loads(batch["excluded_json"] or "[]")
        if not isinstance(prior_excluded, list):
            prior_excluded = []
        all_excluded = prior_excluded + excluded
        stored_filters = filters if filters is not None else json.loads(batch["filters_json"] or "{}")
        stored_matched = matched_count if matched_count is not None else max(
            int(batch["matched_count"]), len(unique_alarms)
        )
        db.execute(
            "UPDATE review_batches SET updated_at=?, filters_json=?, matched_count=?, "
            "added_count=?, excluded_count=?, excluded_json=?, truncated=? WHERE batch_id=?",
            (
                timestamp,
                json.dumps(stored_filters, ensure_ascii=False, sort_keys=True),
                stored_matched,
                item_count,
                len(all_excluded),
                json.dumps(all_excluded, ensure_ascii=False),
                int(bool(truncated or batch["truncated"])),
                batch_id,
            ),
        )
        return {
            "batch_id": batch_id,
            "matched_count": int(stored_matched),
            "added_count": len(added_ids),
            "excluded_count": len(excluded),
            "batch_item_count": item_count,
            "added_alarm_ids": added_ids,
            "excluded": excluded,
            "truncated": bool(truncated or batch["truncated"]),
        }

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
        values = dict(row)
        values["filters"] = json.loads(values.pop("filters_json") or "{}")
        values["excluded"] = json.loads(values.pop("excluded_json") or "[]")
        values["truncated"] = bool(values["truncated"])
        batch = ReviewBatch(**values)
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
                "UPDATE analysis_jobs SET status='cancelled', updated_at=? "
                "WHERE status='running' AND alarm_id IN ("
                "SELECT alarm_id FROM review_items WHERE batch_id=? AND status='running')",
                (timestamp, batch_id),
            )
            db.execute(
                "UPDATE review_items SET status='cancelled', updated_at=? "
                "WHERE batch_id=? AND status IN ('queued', 'retrying')",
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
        timestamp = _now()
        sync_status = "not_required" if verdict == "uncertain" else "pending"
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM alarms WHERE alarm_id=?", (alarm_id,)).fetchone() is None:
                raise KeyError(alarm_id)
            previous = db.execute(
                "SELECT verdict, revision FROM human_reviews WHERE alarm_id=?", (alarm_id,)
            ).fetchone()
            revision = int(previous["revision"]) if previous else 0
            if previous is None or previous["verdict"] != verdict:
                revision = int(db.execute(
                    "SELECT COUNT(*) AS count FROM review_syncs "
                    "WHERE alarm_id=? AND verdict=?",
                    (alarm_id, verdict),
                ).fetchone()["count"]) + 1
            sync_key = self.review_sync_key(alarm_id, verdict, revision)
            db.execute(
                """INSERT INTO human_reviews
                (alarm_id, verdict, note, source, revision, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(alarm_id) DO UPDATE SET verdict=excluded.verdict,
                note=excluded.note, source=excluded.source, revision=excluded.revision,
                updated_at=excluded.updated_at""",
                (alarm_id, verdict, note, source, revision, timestamp),
            )
            db.execute(
                """INSERT INTO audit_events
                (action, subject_id, source, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?)""",
                ("human_review", alarm_id, source, json.dumps({"verdict": verdict}), timestamp),
            )
            db.execute(
                """INSERT INTO review_syncs
                (sync_key, alarm_id, verdict, status, error, attempts, updated_at)
                VALUES (?, ?, ?, ?, NULL, 0, ?)
                ON CONFLICT(sync_key) DO NOTHING""",
                (sync_key, alarm_id, verdict, sync_status, timestamp),
            )
        return self.get_review(alarm_id) or {}

    def get_review(self, alarm_id: str) -> dict | None:
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT alarm_id, verdict, note, source, updated_at FROM human_reviews WHERE alarm_id=?",
                (alarm_id,),
            ).fetchone()
        return dict(row) if row else None

    @staticmethod
    def review_sync_key(alarm_id: str, verdict: str, revision: int = 0) -> str:
        suffix = f":{revision}" if revision > 1 else ""
        value = f"alarm-review:crip-status:{alarm_id}:{verdict}{suffix}".encode("utf-8")
        return hashlib.sha256(value).hexdigest()

    @staticmethod
    def analysis_sync_key(alarm_id: str, job_id: str) -> str:
        value = f"alarm-review:crip-analysis:{alarm_id}:{job_id}".encode("utf-8")
        return hashlib.sha256(value).hexdigest()

    def get_review_sync(self, alarm_id: str, verdict: str | None = None) -> dict | None:
        with closing(self.connect()) as db:
            review = db.execute(
                "SELECT verdict, revision FROM human_reviews WHERE alarm_id=?", (alarm_id,)
            ).fetchone()
            if verdict is None and review is not None:
                verdict = str(review["verdict"])
            if verdict is None:
                row = db.execute(
                    "SELECT * FROM review_syncs WHERE alarm_id=? "
                    "ORDER BY updated_at DESC LIMIT 1", (alarm_id,)
                ).fetchone()
            elif review is not None and review["verdict"] == verdict:
                row = db.execute(
                    "SELECT * FROM review_syncs WHERE sync_key=?",
                    (self.review_sync_key(alarm_id, verdict, int(review["revision"])),),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM review_syncs WHERE alarm_id=? AND verdict=? "
                    "ORDER BY updated_at DESC LIMIT 1",
                    (alarm_id, verdict),
                ).fetchone()
        return dict(row) if row else None

    def prepare_review_sync(
        self, alarm_id: str, verdict: str, sync_key: str | None = None
    ) -> dict:
        if verdict not in {"positive", "negative", "uncertain"}:
            raise ValueError("invalid review verdict")
        timestamp = _now()
        sync_key = sync_key or self.review_sync_key(alarm_id, verdict)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM alarms WHERE alarm_id=?", (alarm_id,)).fetchone() is None:
                raise KeyError(alarm_id)
            row = db.execute(
                "SELECT * FROM review_syncs WHERE sync_key=?", (sync_key,)
            ).fetchone()
            should_sync = False
            if verdict == "uncertain":
                db.execute(
                    """INSERT INTO review_syncs
                    (sync_key, alarm_id, verdict, status, error, attempts, updated_at)
                    VALUES (?, ?, ?, 'not_required', NULL, 0, ?)
                    ON CONFLICT(sync_key) DO UPDATE SET status='not_required',
                    error=NULL, updated_at=excluded.updated_at""",
                    (sync_key, alarm_id, verdict, timestamp),
                )
            elif row is None:
                db.execute(
                    """INSERT INTO review_syncs
                    (sync_key, alarm_id, verdict, status, error, attempts,
                     last_attempt_at, success_at, updated_at)
                    VALUES (?, ?, ?, 'syncing', NULL, 1, ?, NULL, ?)""",
                    (sync_key, alarm_id, verdict, timestamp, timestamp),
                )
                should_sync = True
            elif row["status"] == "synced":
                pass
            elif row["status"] == "syncing" and not self._sync_claim_expired(row, timestamp):
                pass
            else:
                db.execute(
                    """UPDATE review_syncs SET status='syncing', error=NULL,
                    attempts=attempts+1, last_attempt_at=?, updated_at=?
                    WHERE sync_key=?""",
                    (timestamp, timestamp, sync_key),
                )
                should_sync = True
            result = db.execute(
                "SELECT * FROM review_syncs WHERE sync_key=?", (sync_key,)
            ).fetchone()
        values = dict(result)
        values["_should_sync"] = should_sync
        return values

    @staticmethod
    def _sync_claim_expired(row: sqlite3.Row, timestamp: str) -> bool:
        try:
            started = datetime.fromisoformat(str(row["last_attempt_at"]))
            current = datetime.fromisoformat(timestamp)
        except (TypeError, ValueError):
            return True
        return (current - started).total_seconds() >= SYNC_CLAIM_TIMEOUT_SECONDS

    def mark_review_sync_success(self, sync_key: str) -> dict:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                """UPDATE review_syncs SET status='synced', error=NULL,
                success_at=?, updated_at=? WHERE sync_key=?""",
                (timestamp, timestamp, sync_key),
            )
            row = db.execute(
                "SELECT * FROM review_syncs WHERE sync_key=?", (sync_key,)
            ).fetchone()
        if row is None:
            raise KeyError(sync_key)
        return dict(row)

    def mark_review_sync_failure(self, sync_key: str, error: str) -> dict:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                "UPDATE review_syncs SET status='failed', error=?, updated_at=? WHERE sync_key=?",
                (error, timestamp, sync_key),
            )
            row = db.execute(
                "SELECT * FROM review_syncs WHERE sync_key=?", (sync_key,)
            ).fetchone()
        if row is None:
            raise KeyError(sync_key)
        return dict(row)

    def audit(self, action: str, subject_id: str, source: str, detail: dict | None = None) -> None:
        timestamp = _now()
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT INTO audit_events
                (action, subject_id, source, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?)""",
                (action, str(subject_id), source, json.dumps(detail or {}, ensure_ascii=False), timestamp),
            )
