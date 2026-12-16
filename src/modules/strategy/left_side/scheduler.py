"""Scheduled refresh and AI review for the left-side strategy workspace."""

from __future__ import annotations

import asyncio
import logging
import time

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.modules.strategy.left_side import rankings, workflows
from src.platform.persistence.database import SessionLocal
from src.platform.persistence.models import LeftSideRankingSnapshot
from src.platform.scheduling import trading_calendar

logger = logging.getLogger(__name__)

_TERMINAL_SNAPSHOT_STATUSES = {"succeeded", "partial", "failed", "cancelled"}


class LeftSideStrategyScheduler:
    """Run the full A-share observation scan and AI report once per day."""

    def __init__(self, timezone: str = "Asia/Shanghai"):
        self.scheduler = AsyncIOScheduler(timezone=timezone)
        self._running = False

    @staticmethod
    def _snapshot_status(snapshot_id: str) -> tuple[str, str]:
        db = SessionLocal()
        try:
            snapshot = db.get(LeftSideRankingSnapshot, snapshot_id)
            if snapshot is None:
                return "missing", "榜单快照不存在"
            return snapshot.status, snapshot.message or ""
        finally:
            db.close()

    async def _wait_for_snapshot(self, snapshot_id: str, timeout_seconds: int = 3600) -> tuple[str, str]:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            status, message = await asyncio.to_thread(self._snapshot_status, snapshot_id)
            if status in _TERMINAL_SNAPSHOT_STATUSES or status == "missing":
                return status, message
            await asyncio.sleep(10)
        return "timeout", "观察榜计算超过 60 分钟"

    async def _run_daily_refresh(self) -> None:
        if self._running:
            logger.info("[左侧策略定时任务] 上一轮仍在运行，本次跳过")
            return
        if not trading_calendar.is_trading_day("CN"):
            logger.debug("[左侧策略定时任务] 今日 A 股休市，跳过数据采集与分析")
            return

        self._running = True
        try:
            started = await asyncio.to_thread(rankings.start_snapshot, trigger_source="schedule")
            snapshot_id = str(started.get("snapshot_id") or "")
            if not snapshot_id:
                raise RuntimeError("榜单任务未返回 snapshot_id")
            logger.info(
                "[左侧策略定时任务] 观察榜采集已启动: snapshot_id=%s reused=%s",
                snapshot_id,
                bool(started.get("reused")),
            )

            status, message = await self._wait_for_snapshot(snapshot_id)
            if status not in {"succeeded", "partial"}:
                logger.warning(
                    "[左侧策略定时任务] 观察榜未完成，跳过 AI 分析: snapshot_id=%s status=%s message=%s",
                    snapshot_id,
                    status,
                    message,
                )
                return

            report = await asyncio.to_thread(workflows.generate_ai_report, snapshot_id)
            logger.info(
                "[左侧策略定时任务] AI 报告已提交: snapshot_id=%s report_id=%s status=%s",
                snapshot_id,
                report.get("report_id", ""),
                report.get("status", "unknown"),
            )
        except Exception:
            logger.exception("[左侧策略定时任务] 每日数据采集或 AI 分析失败")
        finally:
            self._running = False

    def start(self) -> None:
        self.scheduler.add_job(
            self._run_daily_refresh,
            "cron",
            hour=8,
            minute=0,
            id="left_side_daily_refresh_and_analysis",
            name="左侧策略每日数据更新与分析",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=300,
        )
        self.scheduler.start()
        from src.platform.scheduling.scheduler_registry import register

        register("left_side_strategy", self.scheduler)
        logger.info("左侧策略定时任务已启动（每天 08:00，A 股休市日跳过；使用应用时区）")

    def shutdown(self) -> None:
        try:
            self.scheduler.shutdown(wait=False)
        except Exception:
            pass
        logger.info("左侧策略定时任务已关闭")
