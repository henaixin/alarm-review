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

    def save_ai(self, key, result, alarm=None):
        row = {
            "key": key,
            "alarm": json.dumps(alarm, ensure_ascii=False) if alarm else None,
            "ai": json.dumps(result, ensure_ascii=False),
            "ai_at": now(),
        }
        with closing(self.connect()) as db, db:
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
