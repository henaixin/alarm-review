"""Application service that joins CRIP alarms with local review state."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from copy import deepcopy
from typing import Any

from .crip import AlarmSearchResult, CripAdapter, OptionItem
from .domain import AlarmRecord
from .storage import LocalStore

QUERY_CACHE_TTL_SECONDS = 30
DIRECTORY_CACHE_TTL_SECONDS = 300


class AlarmQueryService:
    def __init__(self, crip: CripAdapter, store: LocalStore):
        self.crip = crip
        self.store = store
        self._configuration_version = 0
        self._cache_lock = threading.RLock()
        self._search_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._candidate_cache: dict[str, tuple[float, AlarmSearchResult]] = {}
        self._inflight_search: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._directory_cache: (
            tuple[float, int, dict[str, list[dict[str, str]]]] | None
        ) = None

    def invalidate_cache(self) -> None:
        """Drop local query results after configuration or review state changes."""
        with self._cache_lock:
            self._configuration_version += 1
            self._search_cache.clear()
            self._candidate_cache.clear()
            self._directory_cache = None

    def _cache_key(self, kind: str, query: dict[str, Any]) -> str:
        serialized = json.dumps(query, sort_keys=True, separators=(",", ":"), default=str)
        return f"{kind}:{self._configuration_version}:{serialized}"

    def _get_search_cache(self, key: str) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._cache_lock:
            entry = self._search_cache.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= now:
                self._search_cache.pop(key, None)
                return None
            return deepcopy(value)

    def _set_search_cache(self, key: str, value: dict[str, Any]) -> None:
        with self._cache_lock:
            self._search_cache[key] = (time.monotonic() + QUERY_CACHE_TTL_SECONDS, deepcopy(value))

    def _get_candidate_cache(self, key: str) -> AlarmSearchResult | None:
        now = time.monotonic()
        with self._cache_lock:
            entry = self._candidate_cache.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= now:
                self._candidate_cache.pop(key, None)
                return None
            return AlarmSearchResult(
                items=list(value.items),
                total=value.total,
                candidate_total=value.candidate_total,
                truncated=value.truncated,
            )

    def _set_candidate_cache(self, key: str, value: AlarmSearchResult) -> None:
        with self._cache_lock:
            self._candidate_cache[key] = (
                time.monotonic() + QUERY_CACHE_TTL_SECONDS,
                AlarmSearchResult(
                    items=list(value.items),
                    total=value.total,
                    candidate_total=value.candidate_total,
                    truncated=value.truncated,
                ),
            )

    async def load_candidates(self, query: dict[str, Any]) -> AlarmSearchResult:
        human_review = query.get("human_review")
        filters = {
            key: value
            for key, value in query.items()
            if key not in {"human_review", "current", "page_size"}
        }
        cache_key = self._cache_key("candidates", filters)
        candidates = self._get_candidate_cache(cache_key)
        if candidates is None:
            candidates = await self.crip.search_candidates(filters)
            self._set_candidate_cache(cache_key, candidates)

        items = candidates.items
        if human_review:
            reviews = self.store.get_review_map([alarm.alarm_id for alarm in items])
            completed = human_review == "completed"
            items = [
                alarm
                for alarm in items
                if (alarm.alarm_id in reviews) == completed
            ]
        return AlarmSearchResult(
            items=items,
            total=candidates.total if not human_review else len(items),
            candidate_total=candidates.candidate_total,
            truncated=candidates.truncated,
        )

    async def search(self, query: dict[str, Any]) -> dict[str, Any]:
        cache_key = self._cache_key("page", query)
        cached = self._get_search_cache(cache_key)
        if cached is not None:
            return cached

        with self._cache_lock:
            task = self._inflight_search.get(cache_key)
            if task is None:
                task = asyncio.create_task(self._fetch_search(query, cache_key))
                self._inflight_search[cache_key] = task
                task.add_done_callback(
                    lambda completed: self._remove_inflight_search(cache_key, completed)
                )
        return deepcopy(await asyncio.shield(task))

    def _remove_inflight_search(self, key: str, task: asyncio.Task[dict[str, Any]]) -> None:
        with self._cache_lock:
            if self._inflight_search.get(key) is task:
                self._inflight_search.pop(key, None)

    async def _fetch_search(self, query: dict[str, Any], cache_key: str) -> dict[str, Any]:
        page = max(1, int(query.get("current", 1)))
        page_size = max(1, int(query.get("page_size", 50)))
        human_review = query.get("human_review")
        if human_review:
            candidates = await self.load_candidates(query)
            start = (page - 1) * page_size
            page_items = candidates.items[start:start + page_size]
            result = self._page_response(
                page_items,
                total=candidates.total,
                candidate_total=candidates.candidate_total,
                truncated=candidates.truncated,
                page=page,
                page_size=page_size,
            )
        else:
            remote_query = {key: value for key, value in query.items() if key != "human_review"}
            alarms, total = await self.crip.search(remote_query)
            result = self._page_response(
                alarms[:page_size],
                total=total,
                candidate_total=total,
                truncated=False,
                page=page,
                page_size=page_size,
            )
        self._set_search_cache(cache_key, result)
        return result

    def _page_response(
        self,
        alarms: list[AlarmRecord],
        *,
        total: int,
        candidate_total: int,
        truncated: bool,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        items = self.public_items(alarms)
        total_pages = (total + page_size - 1) // page_size
        return {
            "items": items,
            "total": total,
            "candidate_total": candidate_total,
            "available_total": total,
            "truncated": truncated,
            "truncation_message": (
                "匹配结果超过 10,000 条候选上限，仅加载前 10,000 条，请缩小筛选范围。"
                if truncated else None
            ),
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "has_next": page < total_pages,
        }

    async def options(self) -> dict[str, list[dict[str, str]]]:
        now = time.monotonic()
        with self._cache_lock:
            if (
                self._directory_cache
                and self._directory_cache[0] > now
                and self._directory_cache[1] == self._configuration_version
            ):
                return deepcopy(self._directory_cache[2])
        cameras, algorithms, tasks = await asyncio.gather(
            self.crip.cameras(), self.crip.algorithms(), self.crip.tasks()
        )
        result = {
            "cameras": [self._option(item) for item in cameras],
            "algorithms": [self._option(item, algorithm=True) for item in algorithms],
            "tasks": [self._option(item) for item in tasks],
        }
        with self._cache_lock:
            self._directory_cache = (
                time.monotonic() + DIRECTORY_CACHE_TTL_SECONDS,
                self._configuration_version,
                deepcopy(result),
            )
        return result

    def public_items(self, alarms: list[AlarmRecord]) -> list[dict[str, Any]]:
        if not alarms:
            return []
        self.store.upsert_alarms(alarms)
        statuses = self.store.get_alarm_statuses([alarm.alarm_id for alarm in alarms])
        return [self._public_alarm(alarm, statuses.get(alarm.alarm_id)) for alarm in alarms]

    @staticmethod
    def _option(item: OptionItem, *, algorithm: bool = False) -> dict[str, str]:
        name = f"{item.id}:{item.name}" if algorithm else item.name
        return {"id": item.id, "name": name}

    def _public_alarm(
        self,
        alarm: AlarmRecord,
        status: dict[str, dict | None] | None = None,
    ) -> dict[str, Any]:
        status = status or self.store.get_alarm_statuses([alarm.alarm_id]).get(
            alarm.alarm_id, {"analysis": None, "review": None}
        )
        analysis = status["analysis"]
        human_review = status["review"]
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
