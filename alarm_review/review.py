"""Review workflow service with an injectable AI analyzer."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from .domain import AlarmRecord
from .status import StatusService
from .storage import LocalStore

Analyzer = Callable[[AlarmRecord], Awaitable[dict[str, Any]]]
AnalyzerFactory = Callable[[float, float], Analyzer | None]


class ReviewService:
    def __init__(
        self,
        store: LocalStore,
        analyzer: Analyzer | None = None,
        analyzer_factory: AnalyzerFactory | None = None,
        status_service: StatusService | None = None,
    ):
        self.store = store
        self.analyzer = analyzer
        self.analyzer_factory = analyzer_factory
        self.status_service = status_service

    def analyzer_for_thresholds(self, positive: float, negative: float) -> Analyzer | None:
        if self.analyzer_factory is None:
            return self.analyzer
        return self.analyzer_factory(positive, negative)

    def get_alarm(self, alarm_id: str) -> dict[str, Any] | None:
        alarm = self.store.get_alarm(alarm_id)
        if alarm is None:
            return None
        analysis = self.store.latest_analysis(alarm_id)
        review = self.store.get_review(alarm_id)
        result = self._alarm(alarm)
        sync = self.store.get_review_sync(alarm_id)
        result["local_status"] = {
            "ai": analysis["status"] if analysis else "queued",
            "human_review": "completed" if review else "pending",
        }
        result["crip_sync_status"] = (
            sync["status"] if sync else ("pending" if review and review["verdict"] != "uncertain" else "not_started")
        )
        result["crip_sync_error"] = sync["error"] if sync else None
        return {"alarm": result, "analysis": analysis}

    async def analyze(self, alarm_id: str) -> dict[str, Any]:
        if self.analyzer is None:
            raise RuntimeError("AI_ANALYZER_NOT_CONFIGURED")
        alarm = self.store.get_alarm(alarm_id)
        if alarm is None:
            raise KeyError("ALARM_NOT_FOUND")
        previous_analysis = self.store.latest_analysis(alarm_id)
        job_id = self.store.save_analysis_job(alarm_id, "running")
        try:
            result = await self.analyzer(alarm)
        except Exception as exc:
            self.store.save_analysis_job(alarm_id, "failed", error=str(exc), job_id=job_id)
            raise
        self.store.save_analysis_job(alarm_id, "completed", result=result, job_id=job_id)
        if self.status_service is not None:
            verdict = str(result.get("verdict", ""))
            previous_verdict = self._analysis_verdict(previous_analysis)
            sync_key = (
                self.store.analysis_sync_key(alarm_id, job_id)
                if previous_verdict != verdict
                else None
            )
            await self.status_service.sync_review(
                alarm, verdict, sync_key=sync_key, origin="analysis"
            )
        return {"job_id": job_id, "status": "completed", "result": result}

    async def save_review(
        self, alarm_id: str, verdict: str, note: str = "", source: str = "client"
    ) -> dict[str, Any]:
        review = self.store.save_review(alarm_id, verdict, note, source)
        sync = self.store.get_review_sync(alarm_id, verdict)
        if self.status_service is not None:
            alarm = self.store.get_alarm(alarm_id)
            if alarm is not None:
                sync = await self.status_service.sync_review(alarm, verdict, origin="human")
        return {**review, "sync": sync}

    @staticmethod
    def _analysis_verdict(analysis: dict[str, Any] | None) -> str | None:
        result = analysis.get("result") if analysis else None
        verdict = result.get("verdict") if isinstance(result, dict) else None
        return str(verdict) if verdict is not None else None

    @staticmethod
    def _alarm(alarm: AlarmRecord) -> dict[str, Any]:
        return {
            "alarm_id": alarm.alarm_id,
            "created_at": alarm.created_at,
            "camera": {"id": alarm.camera_id, "name": alarm.camera_name},
            "algorithm": {"id": alarm.algorithm_id, "name": alarm.algorithm_name},
            "task": {"id": alarm.task_id, "name": alarm.task_name},
            "alert_type": alarm.alert_type,
            "image_available": bool(alarm.image_url),
            "platform_status": {"degree": alarm.degree, "handle_status": alarm.handle_status,
                                "archived": alarm.archived},
            "local_status": {"ai": "queued", "human_review": "pending"},
        }
