"""Account-scoped notifications for left-side paper simulation."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from src.platform.notifications.notifier import NotifierManager
from src.platform.persistence.models import LeftSideExperimentAccount, NotifyChannel

logger = logging.getLogger(__name__)


def _owned_account(db: Session, account_id: str, owner_id: str | None) -> LeftSideExperimentAccount:
    account = db.get(LeftSideExperimentAccount, account_id)
    if not account or account.owner_id != (owner_id or "local-user"):
        raise ValueError("模拟账户不存在")
    return account


def _settings(account: LeftSideExperimentAccount) -> dict[str, Any]:
    config = account.config or {}
    raw = config.get("left_side_notifications") or {}
    channel_ids = raw.get("channel_ids") or []
    return {
        "enabled": bool(raw.get("enabled", False)),
        "channel_ids": sorted({int(value) for value in channel_ids if str(value).isdigit()}),
    }


def get_settings(db: Session, account_id: str, owner_id: str | None) -> dict[str, Any]:
    account = _owned_account(db, account_id, owner_id)
    settings = _settings(account)
    channels = (
        db.query(NotifyChannel)
        .filter(NotifyChannel.enabled.is_(True))
        .order_by(NotifyChannel.is_default.desc(), NotifyChannel.name.asc())
        .all()
    )
    return {
        **settings,
        "channels": [
            {"id": channel.id, "name": channel.name, "type": channel.type, "is_default": bool(channel.is_default)}
            for channel in channels
        ],
    }


def update_settings(
    db: Session,
    account_id: str,
    owner_id: str | None,
    *,
    enabled: bool,
    channel_ids: list[int],
) -> dict[str, Any]:
    account = _owned_account(db, account_id, owner_id)
    normalized_ids = sorted(set(channel_ids))
    if any(channel_id <= 0 for channel_id in normalized_ids):
        raise ValueError("通知渠道无效")
    if normalized_ids:
        available_ids = {
            row[0]
            for row in db.query(NotifyChannel.id)
            .filter(NotifyChannel.enabled.is_(True), NotifyChannel.id.in_(normalized_ids))
            .all()
        }
        if available_ids != set(normalized_ids):
            raise ValueError("所选通知渠道不存在或已停用")
    elif enabled and not db.query(NotifyChannel.id).filter(
        NotifyChannel.enabled.is_(True),
        NotifyChannel.is_default.is_(True),
    ).first():
        raise ValueError("请先选择通知渠道或设置一个系统默认渠道")

    config = dict(account.config or {})
    config["left_side_notifications"] = {"enabled": bool(enabled), "channel_ids": normalized_ids}
    account.config = config
    account.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(account)
    return get_settings(db, account_id, owner_id)


def _selected_channels(db: Session, account: LeftSideExperimentAccount) -> list[NotifyChannel]:
    settings = _settings(account)
    query = db.query(NotifyChannel).filter(NotifyChannel.enabled.is_(True))
    if settings["channel_ids"]:
        return query.filter(NotifyChannel.id.in_(settings["channel_ids"])).all()
    return query.filter(NotifyChannel.is_default.is_(True)).all()


def _notifier(channels: list[NotifyChannel]) -> NotifierManager | None:
    if not channels:
        return None
    manager = NotifierManager()
    for channel in channels:
        manager.add_channel(channel.type, channel.config or {})
    return manager


async def send_test(db: Session, account_id: str, owner_id: str | None) -> None:
    account = _owned_account(db, account_id, owner_id)
    channels = _selected_channels(db, account)
    manager = _notifier(channels)
    if manager is None:
        raise ValueError("没有可用的通知渠道；请启用通知渠道或选择一个渠道")
    result = await manager.notify_with_result("PanWatch 左侧模拟通知测试", f"账户：{account.name}\n通知设置已连接。")
    if not result.get("success"):
        raise ValueError("测试通知发送失败，请检查通知渠道配置")


async def send_run_summary(
    db: Session,
    account_id: str,
    owner_id: str | None,
    result: dict[str, Any],
) -> None:
    """Send one aggregate notice for a run; replaying historical fills never spams per fill."""
    try:
        account = _owned_account(db, account_id, owner_id)
        settings = _settings(account)
        if not settings["enabled"] or int(result.get("trades_created") or 0) <= 0:
            return
        manager = _notifier(_selected_channels(db, account))
        if manager is None:
            logger.warning("[左侧模拟通知] 账户 %s 已启用通知，但没有可用渠道", account_id)
            return
        title = "PanWatch 左侧模拟交易更新"
        date_range = " 至 ".join(value for value in (result.get("processed_from"), result.get("processed_to")) if value)
        body = (
            f"账户：{account.name}\n"
            f"处理日期：{date_range or '无新增日期'}\n"
            f"买入：{int(result.get('buys_created') or 0)} 笔\n"
            f"卖出：{int(result.get('sells_created') or 0)} 笔"
        )
        response = await manager.notify_with_result(title, body)
        if not response.get("success"):
            logger.warning("[左侧模拟通知] 账户 %s 的运行摘要未能送达: %s", account_id, response)
    except Exception:
        logger.exception("[左侧模拟通知] 运行摘要发送失败")


async def send_live_addition_summary(
    db: Session,
    account_id: str,
    owner_id: str | None,
    actions: list[dict[str, Any]],
) -> None:
    """Send one account-scoped message for live PE-triggered additions."""
    if not actions:
        return
    try:
        account = _owned_account(db, account_id, owner_id)
        settings = _settings(account)
        if not settings["enabled"]:
            return
        manager = _notifier(_selected_channels(db, account))
        if manager is None:
            logger.warning("[左侧模拟通知] 账户 %s 已启用通知，但没有可用渠道", account_id)
            return
        lines = [
            f"{item.get('symbol', '')}：实时 PE {float(item.get('pe_ratio') or 0):.2f}，"
            f"浮亏 {float(item.get('loss_pct') or 0):.2f}%，"
            f"按 ¥{float(item.get('price') or 0):.2f} 加仓 {int(item.get('quantity') or 0)} 股"
            for item in actions
        ]
        body = f"账户：{account.name}\n盘中实时 PE 加仓：\n" + "\n".join(lines)
        response = await manager.notify_with_result("PanWatch 左侧模拟盘中加仓", body)
        if not response.get("success"):
            logger.warning("[左侧模拟通知] 账户 %s 的盘中加仓通知未能送达: %s", account_id, response)
    except Exception:
        logger.exception("[左侧模拟通知] 盘中加仓通知发送失败")
