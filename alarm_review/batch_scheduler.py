"""Persistent, bounded-concurrency scheduler for review batches."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable

from .domain import AlarmRecord
from .storage import LocalStore

logger = logging.getLogger(__name__)


class RetryableAnalysisError(RuntimeError):
    """An analyzer failure that can be retried."""


class FinalAnalysisError(RuntimeError):
    """An analyzer failure that must not be retried."""


Analyzer = Callable[[AlarmRecord], Awaitable[dict]]


def configured_concurrency() -> int:
    raw_value = os.getenv("ALARM_REVIEW_AI_CONCURRENCY", "3")
    try:
        value = int(raw_value)
    except ValueError:
        logger.warning("Invalid ALARM_REVIEW_AI_CONCURRENCY=%r, using default 3", raw_value)
        value = 3
    if value <= 0:
        logger.warning("ALARM_REVIEW_AI_CONCURRENCY=%r must be positive, using default 3", raw_value)
        return 3
    return value


class BatchScheduler:
    RETRY_DELAYS = (5, 30, 180)

    def __init__(self, store: LocalStore, analyzer: Analyzer | None,
                 concurrency: int | None = None):
        self.store = store
        self.analyzer = analyzer
        self.concurrency = concurrency or configured_concurrency()
        self._workers: list[asyncio.Task] = []
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self.store.recover_running_items()
        self._workers = [asyncio.create_task(self._worker()) for _ in range(self.concurrency)]

    def stop(self) -> None:
        for worker in self._workers:
            worker.cancel()
        self._workers.clear()
        self._started = False

    async def enqueue(self) -> None:
        if not self._started:
            self.start()
        await asyncio.sleep(0)

    async def _worker(self) -> None:
        while True:
            item = self.store.claim_next_batch_item()
            if item is None:
                await asyncio.sleep(0.25)
                continue
            await self._run_item(item)

    async def _run_item(self, item: dict) -> None:
        batch_id = item["batch_id"]
        alarm_id = item["alarm_id"]
        if self.analyzer is None:
            self.store.complete_batch_item(batch_id, alarm_id, "failed_final",
                                           "AI_ANALYZER_NOT_CONFIGURED")
            return
        alarm = self.store.get_alarm(alarm_id)
        if alarm is None:
            self.store.complete_batch_item(batch_id, alarm_id, "failed_final", "ALARM_NOT_FOUND")
            return
        job_id = self.store.save_analysis_job(alarm_id, "running")
        try:
            result = await self.analyzer(alarm)
        except asyncio.CancelledError:
            raise
        except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
            if self._is_cancelled(batch_id, alarm_id):
                self.store.save_analysis_job(alarm_id, "cancelled", error=str(exc), job_id=job_id)
                self.store.complete_batch_item(batch_id, alarm_id, "cancelled")
                return
            self.store.save_analysis_job(alarm_id, "failed", error=str(exc), job_id=job_id)
            attempts = int(item["attempts"])
            if self._retryable(exc) and attempts < len(self.RETRY_DELAYS):
                self.store.retry_batch_item(batch_id, alarm_id, self.RETRY_DELAYS[attempts], str(exc))
            else:
                self.store.complete_batch_item(batch_id, alarm_id, "failed_final", str(exc))
            return
        if self._is_cancelled(batch_id, alarm_id):
            self.store.complete_batch_item(batch_id, alarm_id, "cancelled")
        else:
            self.store.save_analysis_job(alarm_id, "completed", result=result, job_id=job_id)
            self.store.complete_batch_item(batch_id, alarm_id, "completed")

    def _is_cancelled(self, batch_id: str, alarm_id: str) -> bool:
        result = self.store.get_batch(batch_id)
        return result is None or self.store.get_batch_item_status(batch_id, alarm_id) == "cancelled" \
            or result[0].status == "cancelling"

    @staticmethod
    def _retryable(error: Exception) -> bool:
        if isinstance(error, RetryableAnalysisError):
            return True
        if isinstance(error, FinalAnalysisError):
            return False
        text = str(error).lower()
        return any(token in text for token in (
            "timeout", "429", "500", "502", "503", "504", "tempor",
            "network", "connection", "connection refused", "reset by peer",
            "transport", "remoteprotocolerror",
        ))

