"""Application service that joins CRIP alarms with local review state."""

from __future__ import annotations

import asyncio
from typing import Any

from .crip import CripAdapter, OptionItem
from .domain import AlarmRecord
from .storage import LocalStore


class AlarmQueryService:
    def __init__(self, crip: CripAdapter, store: LocalStore):
        self.crip = crip
        self.store = store

    async def search(self, query: dict[str, Any]) -> dict[str, Any]:
        alarms, total = await self.crip.search(query)
        items = []
        for alarm in alarms:
            self.store.upsert_alarm(alarm)
            items.append(self._public_alarm(alarm))
        return {
            "items": items,
            "total": total,
            "page": int(query.get("current", 1)),
            "page_size": int(query.get("page_size", len(items))),
        }

    async def options(self) -> dict[str, list[dict[str, str]]]:
        cameras, algorithms, tasks = await asyncio.gather(
            self.crip.cameras(), self.crip.algorithms(), self.crip.tasks()
        )
        return {
            "cameras": [self._option(item) for item in cameras],
            "algorithms": [self._option(item) for item in algorithms],
            "tasks": [self._option(item) for item in tasks],
        }

    @staticmethod
    def _option(item: OptionItem) -> dict[str, str]:
        return {"id": item.id, "name": item.name}

    def _public_alarm(self, alarm: AlarmRecord) -> dict[str, Any]:
        analysis = self.store.latest_analysis(alarm.alarm_id)
        human_review = self.store.get_review(alarm.alarm_id)
        return {
            "alarm_id": alarm.alarm_id,
            "created_at": alarm.created_at,
            "camera": {"id": alarm.camera_id, "name": alarm.camera_name},
            "algorithm": {"id": alarm.algorithm_id, "name": alarm.algorithm_name},
            "task": {"id": alarm.task_id, "name": alarm.task_name},
            "alert_type": alarm.alert_type,
            "image_available": bool(alarm.image_url),
            "platform_status": {
                "degree": alarm.degree,
                "handle_status": alarm.handle_status,
                "archived": alarm.archived,
            },
            "local_status": {
                "ai": analysis["status"] if analysis else "queued",
                "human_review": "completed" if human_review else "pending",
            },
        }
