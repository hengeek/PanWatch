"""Daily event-alert scheduler: sync events, evaluate rules, drain deliveries.

Runs after the A-share close (18:30 Asia/Shanghai, weekdays). A failed run is
retried up to three times with a 30-minute delay. Real notification delivery is
performed by the shared delivery worker; unconfigured channels stay blocked.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from src.modules.market.event_alert_delivery import EventAlertDeliveryWorker
from src.modules.market.event_alert_service import (
    evaluate_event_alerts,
    get_event_alert_rule,
    list_event_alert_rules,
)
from src.modules.market.event_service import EventSyncService
from src.platform.persistence.database import SessionLocal
from src.platform.persistence.models import Stock

logger = logging.getLogger(__name__)

CN_TZ = ZoneInfo("Asia/Shanghai")
MAX_RETRIES = 3


class EventAlertScheduler:
    def __init__(self, timezone: str = "Asia/Shanghai"):
        self.scheduler = AsyncIOScheduler(timezone=timezone)
        self._running = False
        self.delivery_worker = EventAlertDeliveryWorker()

    def _sync_and_evaluate(self, rule_id: int | None = None) -> dict:
        with SessionLocal() as db:
            rules = list_event_alert_rules(db, enabled=True, limit=None)
            if rule_id is not None:
                rules = [rule for rule in rules if rule.id == rule_id]

            symbols: set[str] = set()
            event_types: set[str] = set()
            watchlist_scope = False
            for rule in rules:
                event_types.update(rule.event_types or [])
                if rule.scope == "all_watchlist":
                    watchlist_scope = True
                else:
                    symbols.update(rule.symbols or [])
            if watchlist_scope:
                symbols.update(
                    row.symbol
                    for row in db.query(Stock).filter(Stock.market == "CN", Stock.watched.is_(True)).all()
                    if row.symbol
                )

            sync_result = (
                EventSyncService(db).sync(
                    sorted(symbols),
                    since_days=30,
                    event_types=sorted(event_types),
                )
                if event_types
                else {"skipped": "no_enabled_rules"}
            )
            evaluate_result = evaluate_event_alerts(db, only_rule_id=rule_id)
            return {"sync": sync_result, "evaluate": evaluate_result}

    async def _run_job(self, attempt: int = 0) -> dict:
        if self._running:
            logger.debug("[事件提醒] 上轮任务仍在执行，跳过本轮")
            return {}
        self._running = True
        try:
            result = await asyncio.to_thread(self._sync_and_evaluate)
            delivered = await self.delivery_worker.drain(limit=20)
            logger.info(
                "[事件提醒] 完成: types_failed=%s hits=%s deliveries=%s drained=%s",
                result["sync"].get("failed_types", []),
                result["evaluate"].get("hits", 0),
                result["evaluate"].get("deliveries", 0),
                delivered.get("processed", 0),
            )
            return {**result, "delivered": delivered}
        except Exception:
            logger.exception("[事件提醒] 任务失败 (attempt=%s)", attempt)
            if attempt < MAX_RETRIES:
                run_date = datetime.now(CN_TZ) + timedelta(minutes=30)
                self.scheduler.add_job(
                    self._run_job,
                    "date",
                    run_date=run_date,
                    kwargs={"attempt": attempt + 1},
                    id=f"event_alert_retry_{attempt + 1}",
                    replace_existing=True,
                    misfire_grace_time=300,
                )
                logger.warning("[事件提醒] 已安排 %s 重试", run_date.isoformat())
            return {"error": True, "attempt": attempt}
        finally:
            self._running = False

    async def trigger_once(self, rule_id: int | None = None) -> dict:
        """Manual trigger used by the API/tests; bypasses the daily cron."""
        if rule_id is not None:
            with SessionLocal() as db:
                if get_event_alert_rule(db, rule_id) is None:
                    raise LookupError("事件提醒不存在")
        result = await asyncio.to_thread(self._sync_and_evaluate, rule_id)
        delivered = await self.delivery_worker.drain(limit=20)
        return {**result, "delivered": delivered}

    def start(self):
        self.scheduler.add_job(
            self._run_job,
            CronTrigger(
                day_of_week="mon-fri",
                hour=18,
                minute=30,
                timezone=CN_TZ,
            ),
            id="event_alert_daily",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )
        self.scheduler.start()
        from src.platform.scheduling.scheduler_registry import register

        register("event_alert", self.scheduler)
        logger.info("事件提醒调度器已启动，每个交易日 18:30 (Asia/Shanghai) 执行")

    def shutdown(self):
        try:
            self.scheduler.shutdown(wait=False)
        except Exception:
            pass
        logger.info("事件提醒调度器已关闭")
