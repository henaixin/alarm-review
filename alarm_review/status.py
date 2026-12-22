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
    ) -> dict:
        if source != "agent":
            raise ValueError("platform status updates require source=agent")
        result = await self.crip.update_status(
            alarm, degree=degree, archived=archived, handle_status=handle_status
        )
        self.store.audit("platform_status_update", alarm.alarm_id, source, result)
        return result
