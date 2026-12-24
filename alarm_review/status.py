"""Explicit Agent-authorized CRIP platform status updates."""

from __future__ import annotations

from .crip import CripAdapter
from .domain import AlarmRecord
from .storage import LocalStore


class StatusService:
    def __init__(self, crip: CripAdapter, store: LocalStore):
        self.crip = crip
        self.store = store

    async def update(
        self,
        alarm: AlarmRecord,
        *,
        degree: int | None = None,
        archived: int | None = None,
        handle_status: int | None = None,
        source: str = "agent",
        idempotency_key: str | None = None,
    ) -> dict:
        if source != "agent":
            raise ValueError("platform status updates require source=agent")
        result = await self.crip.update_status(
            alarm,
            degree=degree,
            archived=archived,
            handle_status=handle_status,
            idempotency_key=idempotency_key,
        )
        self.store.audit("platform_status_update", alarm.alarm_id, source, result)
        return result

    async def sync_review(
        self, alarm: AlarmRecord, verdict: str, *, sync_key: str | None = None
    ) -> dict:
        """Persist and synchronize one review result with an idempotent write key."""
        if verdict not in {"positive", "negative", "uncertain"}:
            return {
                "alarm_id": alarm.alarm_id,
                "verdict": verdict,
                "status": "failed",
                "error": "INVALID_REVIEW_VERDICT",
            }
        current_alarm = self.store.get_alarm(alarm.alarm_id) or alarm
        current_sync = None if sync_key else self.store.get_review_sync(alarm.alarm_id, verdict)
        sync = self.store.prepare_review_sync(
            alarm.alarm_id,
            verdict,
            sync_key or (current_sync["sync_key"] if current_sync else None),
        )
        should_sync = sync.pop("_should_sync", False)
        if not should_sync:
            return sync
        handle_status = {"positive": 1, "negative": 2}[verdict]
        archived = 1 if current_alarm.archived != 1 else None
        try:
            result = await self.update(
                current_alarm,
                archived=archived,
                handle_status=handle_status,
                source="agent",
                idempotency_key=sync["sync_key"],
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            self.store.audit(
                "platform_status_sync_failed", alarm.alarm_id, "review", {"error": error}
            )
            return self.store.mark_review_sync_failure(sync["sync_key"], error)
        self.store.audit(
            "platform_status_sync", alarm.alarm_id, "review", {"verdict": verdict, **result}
        )
        self.store.update_alarm_platform_status(
            alarm.alarm_id, archived=archived, handle_status=handle_status
        )
        return self.store.mark_review_sync_success(sync["sync_key"])
