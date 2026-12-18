import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime


def now():
    return datetime.now(UTC).isoformat()


class Store:
    """SQLite persistence for manual reviews and cached AI results (one row per alarm key)."""

    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS alarm_state (
                    key TEXT PRIMARY KEY, alarm_json TEXT, verdict TEXT, note TEXT,
                    updated_at TEXT, ai_json TEXT, ai_at TEXT
                )
            """)
            self._create_domain_tables(db)

    @staticmethod
    def _create_domain_tables(db):
        """Create the persistent domain tables while retaining the legacy table."""
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS alarms (
                alarm_id TEXT PRIMARY KEY,
                platform_id TEXT,
                data_id TEXT,
                alert_id TEXT,
                alarm_json TEXT NOT NULL,
                created_at TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_alarms_created_at ON alarms(created_at);

            CREATE TABLE IF NOT EXISTS review_batches (
                batch_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS review_items (
                batch_id TEXT NOT NULL REFERENCES review_batches(batch_id) ON DELETE CASCADE,
                alarm_id TEXT NOT NULL REFERENCES alarms(alarm_id) ON DELETE CASCADE,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (batch_id, alarm_id)
            );
            CREATE INDEX IF NOT EXISTS idx_review_items_alarm ON review_items(alarm_id);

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
                source TEXT NOT NULL DEFAULT 'local',
                detail_json TEXT,
                created_at TEXT NOT NULL
            );
            """
        )

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def review_of(row):
        if row["verdict"] is None:
            return None
        return {
            "key": row["key"],
            "verdict": row["verdict"],
            "note": row["note"] or "",
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def ai_of(row):
        if row["ai_json"] is None:
            return None
        return {**json.loads(row["ai_json"]), "ai_at": row["ai_at"]}

    def rows(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT * FROM alarm_state ORDER BY key").fetchall()

    def list(self):
        """Manual reviews only, newest first."""
        reviews = [r for r in map(self.review_of, self.rows()) if r]
        return sorted(reviews, key=lambda r: (r["updated_at"], r["key"]), reverse=True)

    def state(self):
        """key -> {"review": ..., "ai": ...} for every stored alarm."""
        return {
            row["key"]: {"review": self.review_of(row), "ai": self.ai_of(row)}
            for row in self.rows()
        }

    def save(self, key, review, alarm=None):
        row = {
            "key": key,
            "alarm": json.dumps(alarm, ensure_ascii=False) if alarm else None,
            **review.model_dump(),
            "updated_at": now(),
        }
        with closing(self.connect()) as db, db:
            self._upsert_alarm(db, key, alarm)
            db.execute(
                """
                INSERT INTO alarm_state (key, alarm_json, verdict, note, updated_at)
                VALUES (:key, :alarm, :verdict, :note, :updated_at)
                ON CONFLICT(key) DO UPDATE SET verdict=excluded.verdict, note=excluded.note,
                    updated_at=excluded.updated_at,
                    alarm_json=COALESCE(excluded.alarm_json, alarm_json)
            """,
                row,
            )
        return {k: row[k] for k in ("key", "verdict", "note", "updated_at")}

    def save_alarm(self, alarm):
        """Persist one platform alarm before it is added to a review batch."""
        if not alarm:
            raise ValueError("alarm is required")
        key = str(alarm.get("data_id") or alarm.get("id") or alarm.get("alert_id") or "")
        if not key:
            raise ValueError("alarm has no stable identifier")
        with closing(self.connect()) as db, db:
            self._upsert_alarm(db, key, alarm)
        return key

    def save_ai(self, key, result, alarm=None):
        row = {
            "key": key,
            "alarm": json.dumps(alarm, ensure_ascii=False) if alarm else None,
            "ai": json.dumps(result, ensure_ascii=False),
            "ai_at": now(),
        }
        with closing(self.connect()) as db, db:
            self._upsert_alarm(db, key, alarm)
            db.execute(
                """
                INSERT INTO alarm_state (key, alarm_json, ai_json, ai_at)
                VALUES (:key, :alarm, :ai, :ai_at)
                ON CONFLICT(key) DO UPDATE SET ai_json=excluded.ai_json, ai_at=excluded.ai_at,
                    alarm_json=COALESCE(excluded.alarm_json, alarm_json)
            """,
                row,
            )
        return {**result, "ai_at": row["ai_at"]}

    @staticmethod
    def _upsert_alarm(db, key, alarm):
        if not alarm:
            return
        timestamp = now()
        db.execute(
            """
            INSERT INTO alarms
                (alarm_id, platform_id, data_id, alert_id, alarm_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(alarm_id) DO UPDATE SET
                platform_id=COALESCE(excluded.platform_id, alarms.platform_id),
                data_id=COALESCE(excluded.data_id, alarms.data_id),
                alert_id=COALESCE(excluded.alert_id, alarms.alert_id),
                alarm_json=excluded.alarm_json,
                created_at=COALESCE(excluded.created_at, alarms.created_at),
                updated_at=excluded.updated_at
            """,
            (
                str(key),
                str(alarm.get("id")) if alarm.get("id") is not None else None,
                str(alarm.get("data_id")) if alarm.get("data_id") is not None else None,
                str(alarm.get("alert_id")) if alarm.get("alert_id") is not None else None,
                json.dumps(alarm, ensure_ascii=False),
                alarm.get("created_at") or alarm.get("timepoint"),
                timestamp,
            ),
        )

    def create_batch(self, name, batch_id=None):
        """Create a durable review batch and return its identifier."""
        import uuid

        batch_id = batch_id or uuid.uuid4().hex
        timestamp = now()
        with closing(self.connect()) as db, db:
            db.execute(
                """
                INSERT INTO review_batches (batch_id, name, status, created_at, updated_at)
                VALUES (?, ?, 'open', ?, ?)
                """,
                (batch_id, name, timestamp, timestamp),
            )
        return batch_id

    def add_to_batch(self, batch_id, alarm_keys):
        """Add known alarm keys to a batch, ignoring duplicates."""
        timestamp = now()
        keys = [str(key) for key in alarm_keys]
        with closing(self.connect()) as db, db:
            for key in keys:
                db.execute(
                    """
                    INSERT OR IGNORE INTO review_items
                        (batch_id, alarm_id, status, created_at, updated_at)
                    VALUES (?, ?, 'pending', ?, ?)
                    """,
                    (batch_id, key, timestamp, timestamp),
                )
            db.execute(
                "UPDATE review_batches SET updated_at=? WHERE batch_id=?",
                (timestamp, batch_id),
            )
            row = db.execute(
                "SELECT COUNT(*) AS count FROM review_items WHERE batch_id=?",
                (batch_id,),
            ).fetchone()
        return int(row["count"])

    def batch(self, batch_id):
        with closing(self.connect()) as db:
            batch = db.execute(
                "SELECT * FROM review_batches WHERE batch_id=?", (batch_id,)
            ).fetchone()
            if batch is None:
                return None
            items = db.execute(
                "SELECT * FROM review_items WHERE batch_id=? ORDER BY created_at, alarm_id",
                (batch_id,),
            ).fetchall()
        return {"batch": dict(batch), "items": [dict(item) for item in items]}

    def export_rows(self):
        out = []
        for row in self.rows():
            alarm = json.loads(row["alarm_json"] or "{}")
            ai = self.ai_of(row) or {}
            algorithms = alarm.get("algorithms") or []
            out.append(
                {
                    "key": row["key"],
                    "created_at": alarm.get("created_at") or alarm.get("timepoint") or "",
                    "camera": alarm.get("camera_name") or alarm.get("camera_id") or "",
                    "alert_type": alarm.get("alert_type") or "",
                    "job": alarm.get("analysis_job_name") or "",
                    "algorithms": "|".join(map(str, algorithms)),
                    "degree": alarm.get("degree", ""),
                    "archived": alarm.get("archived", ""),
                    "url": alarm.get("url") or "",
                    "ai_verdict": ai.get("verdict", ""),
                    "ai_confidence": ai.get("confidence", ""),
                    "ai_box_used": ai.get("box_used", ""),
                    "ai_scene": ai.get("scene") or "",
                    "ai_at": ai.get("ai_at", ""),
                    "verdict": row["verdict"] or "",
                    "note": row["note"] or "",
                    "updated_at": row["updated_at"] or "",
                }
            )
        return out
