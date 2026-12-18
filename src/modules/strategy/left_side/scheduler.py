"""Scheduled refresh and AI review for the left-side strategy workspace."""

from __future__ import annotations

import asyncio
import logging
import time

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.modules.strategy.left_side import rankings, score_data, workflows
from src.platform.persistence.database import SessionLocal
from src.platform.persistence.models import LeftSideExperimentAccount, LeftSideRankingSnapshot
from src.platform.scheduling import trading_calendar

logger = logging.getLogger(__name__)

_TERMINAL_SNAPSHOT_STATUSES = {"succeeded", "partial", "failed", "cancelled"}
_ENRICHMENT_RETRY_DELAY_SECONDS = 3


class LeftSideStrategyScheduler:
    """Run daily A-share research, simulation replay, and live add-on monitoring."""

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

            try:
                enrichment = await asyncio.to_thread(score_data.enrich_snapshot_score_inputs, snapshot_id)
                logger.info(
                    "[左侧策略定时任务] 评分数据补齐完成: snapshot_id=%s candidates=%s earnings=%s trend=%s flow=%s retryable=%s exhausted=%s status=%s",
                    snapshot_id,
                    enrichment.get("candidate_count", 0),
                    enrichment.get("earnings_available", 0),
                    enrichment.get("trend_available", 0),
                    enrichment.get("capital_flow_available", 0),
                    enrichment.get("retryable_count", 0),
                    enrichment.get("retry_exhausted_count", 0),
                    enrichment.get("status", "unknown"),
                )
                if enrichment.get("retryable_count", 0):
                    logger.info(
                        "[左侧策略定时任务] 同快照存在可重试缺项，%s 秒后进行最后一次补齐: snapshot_id=%s retryable=%s",
                        _ENRICHMENT_RETRY_DELAY_SECONDS,
                        snapshot_id,
                        enrichment.get("retryable_count", 0),
                    )
                    await asyncio.sleep(_ENRICHMENT_RETRY_DELAY_SECONDS)
                    enrichment = await asyncio.to_thread(score_data.enrich_snapshot_score_inputs, snapshot_id)
                    logger.info(
                        "[左侧策略定时任务] 同快照重试完成: snapshot_id=%s retryable=%s exhausted=%s status=%s",
                        snapshot_id,
                        enrichment.get("retryable_count", 0),
                        enrichment.get("retry_exhausted_count", 0),
                        enrichment.get("status", "unknown"),
                    )
            except Exception:
                logger.exception("[左侧策略定时任务] 评分数据补齐失败；继续生成带缺项的 AI 报告")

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

    async def _run_live_addition_monitor(self) -> None:
        if not trading_calendar.is_trading_day("CN") or trading_calendar.market_status("CN") != "trading":
            return

        def monitor():
            db = SessionLocal()
            try:
                return workflows.monitor_live_experiment_additions(db)
            finally:
                db.close()

        try:
            result = await asyncio.to_thread(monitor)
            if not result.get("trades_created"):
                return
            logger.info(
                "[左侧模拟盘中监控] 已按实时 PE 触发加仓: accounts=%s trades=%s quotes=%s",
                len(result.get("accounts") or []),
                result.get("trades_created", 0),
                result.get("quotes_checked", 0),
            )
            from src.modules.strategy.left_side import notifications

            db = SessionLocal()
            try:
                for account_result in result.get("accounts") or []:
                    await notifications.send_live_addition_summary(
                        db,
                        str(account_result.get("account_id") or ""),
                        str(account_result.get("owner_id") or ""),
                        account_result.get("actions") or [],
                    )
            finally:
                db.close()
        except Exception:
            logger.exception("[左侧模拟盘中监控] 运行失败")

    async def _run_daily_auto_simulation(self) -> None:
        """Execute eligible left-side entries shortly after the CN open."""
        if not trading_calendar.is_trading_day("CN"):
            logger.debug("[左侧自动模拟] 今日 A 股休市，跳过每日模拟")
            return
        if trading_calendar.market_status("CN") != "trading":
            logger.info("[左侧自动模拟] 当前不在 A 股交易时段，跳过开盘后执行")
            return

        def list_active_accounts() -> list[tuple[str, str]]:
            db = SessionLocal()
            try:
                return [
                    (str(account.id), str(account.owner_id or "local-user"))
                    for account in db.query(LeftSideExperimentAccount)
                    .filter_by(status="active")
                    .order_by(LeftSideExperimentAccount.created_at.asc())
                    .all()
                ]
            finally:
                db.close()

        try:
            accounts = await asyncio.to_thread(list_active_accounts)
            if not accounts:
                logger.info("[左侧自动模拟] 没有启用中的左侧实验账户")
                return

            from src.modules.strategy.left_side import notifications

            for account_id, owner_id in accounts:
                def run_account() -> dict:
                    db = SessionLocal()
                    try:
                        return workflows.run_auto_experiment_day(db, account_id, owner_id)
                    finally:
                        db.close()

                try:
                    result = await asyncio.to_thread(run_account)
                except ValueError as exc:
                    logger.info("[左侧自动模拟] 账户跳过: account_id=%s reason=%s", account_id, exc)
                    continue
                except Exception:
                    logger.exception("[左侧自动模拟] 账户运行失败: account_id=%s", account_id)
                    continue

                summary = result.get("signal_summary") or {}
                logger.info(
                    "[左侧自动模拟] 每日执行完成: account_id=%s complete=%s processed_to=%s buys=%s sells=%s scored=%s qualified=%s risk_passed=%s risk_blocked=%s",
                    account_id,
                    bool(result.get("replay_complete")),
                    result.get("processed_to") or result.get("last_simulated_date") or "",
                    result.get("buys_created", 0),
                    result.get("sells_created", 0),
                    summary.get("scored_candidates", 0),
                    summary.get("score_qualified_candidates", 0),
                    summary.get("risk_qualified_candidates", 0),
                    summary.get("risk_blocked_candidates", 0),
                )

                db = SessionLocal()
                try:
                    await notifications.send_run_summary(db, account_id, owner_id, result)
                finally:
                    db.close()
        except Exception:
            logger.exception("[左侧自动模拟] 每日任务运行失败")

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
        self.scheduler.add_job(
            self._run_daily_auto_simulation,
            "cron",
            hour=9,
            minute=35,
            timezone="Asia/Shanghai",
            id="left_side_daily_auto_paper_simulation",
            name="左侧模拟每日开盘后自动扫描与执行",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )
        self.scheduler.add_job(
            self._run_live_addition_monitor,
            "interval",
            seconds=60,
            jitter=5,
            id="left_side_simulation_live_pe_add_monitor",
            name="左侧模拟实时 PE 加仓监控",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )
        self.scheduler.start()
        from src.platform.scheduling.scheduler_registry import register

        register("left_side_strategy", self.scheduler)
        logger.info("左侧策略定时任务已启动（每天 08:00 刷新；A 股交易日 09:35 开盘后自动模拟；盘中每 60 秒监控实时 PE 加仓）")

    def shutdown(self) -> None:
        try:
            self.scheduler.shutdown(wait=False)
        except Exception:
            pass
        logger.info("左侧策略定时任务已关闭")
