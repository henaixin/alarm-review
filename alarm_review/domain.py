"""Stable internal models for CRIP alarms and review batches."""

from dataclasses import dataclass, field
from typing import Any


def stable_alarm_id(row: dict[str, Any]) -> str:
    """Return the platform identifier used by local storage and MCP."""
    for name in ("data_id", "id", "alert_id"):
        value = row.get(name)
        if value not in (None, ""):
            return str(value)
    raise ValueError("alarm has no stable identifier")


@dataclass(frozen=True, slots=True)
class AlarmRecord:
    alarm_id: str
    platform_id: str | None = None
    data_id: str | None = None
    alert_id: str | None = None
    created_at: str | None = None
    camera_id: str | None = None
    camera_name: str | None = None
    algorithm_id: str | None = None
    algorithm_name: str | None = None
    task_id: str | None = None
    task_name: str | None = None
    alert_type: str | None = None
    image_url: str | None = None
    degree: int | None = None
    handle_status: int | None = None
    archived: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_crip(cls, row: dict[str, Any]) -> "AlarmRecord":
        return cls(
            alarm_id=stable_alarm_id(row),
            platform_id=str(row["id"]) if row.get("id") is not None else None,
            data_id=str(row["data_id"]) if row.get("data_id") is not None else None,
            alert_id=str(row["alert_id"]) if row.get("alert_id") is not None else None,
            created_at=row.get("created_at") or row.get("timepoint"),
            camera_id=str(row["camera_uuid"] or row["camera_id"])
            if row.get("camera_uuid") or row.get("camera_id")
            else None,
            camera_name=row.get("camera_name"),
            algorithm_id=cls._algorithm_id(row),
            algorithm_name=row.get("algorithm_name") or cls._algorithm_name(row),
            task_id=str(row["analysis_job_id"]) if row.get("analysis_job_id") is not None else None,
            task_name=row.get("analysis_job_name"),
            alert_type=row.get("alert_type"),
            image_url=row.get("url"),
            degree=cls._integer(row.get("degree")),
            handle_status=cls._integer(row.get("handle_status")),
            archived=cls._integer(row.get("archived")),
            raw=dict(row),
        )

    @staticmethod
    def _algorithm_name(row: dict[str, Any]) -> str | None:
        values = row.get("algorithms") or []
        if isinstance(values, list) and values:
            value = values[0]
            if isinstance(value, dict):
                name = value.get("algorithm_name") or value.get("name")
                return str(name) if name not in (None, "") else None
            return str(value)
        return None

    @staticmethod
    def _algorithm_id(row: dict[str, Any]) -> str | None:
        value = row.get("algorithm_id")
        if value is not None:
            return str(value)
        values = row.get("algorithms") or []
        if isinstance(values, list) and values and isinstance(values[0], dict):
            value = values[0].get("algorithm_id") or values[0].get("id") or values[0].get("uuid")
            return str(value) if value is not None else None
        return None

    @staticmethod
    def _integer(value: Any) -> int | None:
        try:
            return None if value in (None, "") else int(value)
        except (TypeError, ValueError):
            return None


@dataclass(frozen=True, slots=True)
class ReviewBatch:
    batch_id: str
    name: str
    status: str
    created_at: str
    updated_at: str
    item_count: int = 0
    filters: dict[str, Any] = field(default_factory=dict)
    matched_count: int = 0
    added_count: int = 0
    excluded_count: int = 0
    excluded: list[dict[str, str]] = field(default_factory=list)
    truncated: bool = False
    positive_threshold: float = 0.8
    negative_threshold: float = 0.7
