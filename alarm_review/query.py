"""Application service that joins CRIP alarms with local review state."""

from __future__ import annotations

import asyncio
from typing import Any

from .crip import AlarmSearchResult, CripAdapter, OptionItem
from .domain import AlarmRecord
from .storage import LocalStore


class AlarmQueryService:
    def __init__(self, crip: CripAdapter, store: LocalStore):
        self.crip = crip
        self.store = store

    async def load_candidates(self, query: dict[str, Any]) -> AlarmSearchResult:
        human_review = query.get("human_review")
        filters = {key: value for key, value in query.items() if key != "human_review"}
        candidates = await self.crip.search_candidates(filters)
        items = candidates.items
        if human_review:
            items = [
                alarm for alarm in items
                if (self.store.get_review(alarm.alarm_id) is not None) == (human_review == "completed")
            ]
        return AlarmSearchResult(
            items=items,
            total=candidates.total if not human_review else len(items),
            candidate_total=candidates.candidate_total,
            truncated=candidates.truncated,
        )

    async def search(self, query: dict[str, Any]) -> dict[str, Any]:
        candidates = await self.load_candidates(query)
        items = []
        for alarm in candidates.items:
            self.store.upsert_alarm(alarm)
            items.append(self._public_alarm(alarm))
        page = max(1, int(query.get("current", 1)))
        page_size = max(1, int(query.get("page_size", 50)))
        start = (page - 1) * page_size
        available_total = len(items)
        total = candidates.total
        return {
            "items": items[start:start + page_size],
            "total": total,
            "candidate_total": candidates.candidate_total,
            "available_total": available_total,
            "truncated": candidates.truncated,
            "truncation_message": (
                "匹配结果超过 10,000 条候选上限，仅加载前 10,000 条，请缩小筛选范围。"
                if candidates.truncated else None
            ),
            "page": page,
            "page_size": page_size,
            "total_pages": (available_total + page_size - 1) // page_size,
            "has_next": start + page_size < available_total,
        }

    async def options(self) -> dict[str, list[dict[str, str]]]:
        cameras, algorithms, tasks = await asyncio.gather(
            self.crip.cameras(), self.crip.algorithms(), self.crip.tasks()
        )
        return {
            "cameras": [self._option(item) for item in cameras],
            "algorithms": [self._option(item, algorithm=True) for item in algorithms],
            "tasks": [self._option(item) for item in tasks],
        }

    @staticmethod
    def _option(item: OptionItem, *, algorithm: bool = False) -> dict[str, str]:
        name = f"{item.id}:{item.name}" if algorithm else item.name
        return {"id": item.id, "name": name}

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
