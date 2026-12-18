"""Event-alert rules, deterministic matching and hit creation.

The price-alert delivery table is intentionally left untouched. Event alerts use
their own rule/hit/delivery tables so both subsystems can evolve separately.
Matching never treats a missing event as a negative signal; it only triggers on
stored, structured events that already satisfy the rule.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.modules.market.event_alert_delivery import update_hit_receipt
from src.modules.market.price_alert_service import (
    nonnegative_integer,
    parse_expire_at,
    validate_channel_ids,
)
from src.platform.persistence.models import (
    EventAlertDelivery,
    EventAlertHit,
    EventAlertRule,
    MarketEvent,
    NotifyChannel,
    Stock,
)

logger = logging.getLogger(__name__)

EVENT_ALERT_SCOPES = {"all_watchlist", "symbols"}
EVENT_TYPE_LABELS = {
    "earnings_forecast": "业绩预告",
    "institution_survey": "机构调研",
    "holder_trade": "股东增减持",
    "buyback": "股票回购",
    "pledge": "股权质押",
    "ipo": "新股申购",
}
DEFAULT_EVENT_TYPES = [
    "earnings_forecast",
    "holder_trade",
    "buyback",
    "pledge",
]
CN_TZ = ZoneInfo("Asia/Shanghai")


def now_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _as_utc_naive(value: datetime | None) -> datetime:
    value = value or now_utc()
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _cn_day(value: datetime) -> str:
    return value.replace(tzinfo=UTC).astimezone(CN_TZ).date().isoformat()


def _event_day(event: MarketEvent) -> str:
    return str(event.notice_date or event.event_date or "")


def _normalize_event_types(values: list[str] | None) -> list[str]:
    from src.modules.market.event_service import normalize_event_types

    types = normalize_event_types(values)
    if not types:
        raise ValueError("至少选择一个事件类型")
    return types


def _normalize_scope_symbols(
    scope: str, symbols: list[str] | None
) -> tuple[str, list[str]]:
    from src.modules.market.event_service import normalize_symbols

    normalized_scope = str(scope or "all_watchlist").strip()
    if normalized_scope not in EVENT_ALERT_SCOPES:
        raise ValueError("scope 只能是 all_watchlist 或 symbols")
    normalized_symbols = normalize_symbols(symbols)
    if normalized_scope == "symbols" and not normalized_symbols:
        raise ValueError("scope=symbols 时至少需要一个 A 股代码")
    return normalized_scope, normalized_symbols


def list_event_alert_rules(
    db: Session,
    *,
    enabled: bool | None = None,
    limit: int | None = 50,
) -> list[EventAlertRule]:
    query = db.query(EventAlertRule)
    if enabled is not None:
        query = query.filter(EventAlertRule.enabled == enabled)
    query = query.order_by(
        EventAlertRule.updated_at.desc(), EventAlertRule.id.desc()
    )
    if limit is not None:
        query = query.limit(max(1, min(int(limit), 100)))
    return query.all()


def get_event_alert_rule(db: Session, rule_id: int) -> EventAlertRule | None:
    return db.query(EventAlertRule).filter(EventAlertRule.id == rule_id).first()


def create_event_alert_rule(
    db: Session,
    *,
    name: str = "",
    enabled: bool = True,
    scope: str = "all_watchlist",
    symbols: list[str] | None = None,
    event_types: list[str] | None = None,
    min_importance: int = 1,
    notify_channel_ids: list[int] | None = None,
    cooldown_minutes: int = 60,
    max_triggers_per_day: int = 5,
    expire_at: str | datetime | None = None,
) -> EventAlertRule:
    normalized_scope, normalized_symbols = _normalize_scope_symbols(scope, symbols)
    types = _normalize_event_types(event_types or DEFAULT_EVENT_TYPES)
    importance = int(min_importance)
    if importance < 0 or importance > 3:
        raise ValueError("min_importance 必须在 0–3 之间")
    row = EventAlertRule(
        name=str(name or "").strip() or "自选股公司事件",
        enabled=bool(enabled),
        scope=normalized_scope,
        symbols=normalized_symbols,
        event_types=types,
        min_importance=importance,
        notify_channel_ids=validate_channel_ids(db, notify_channel_ids),
        cooldown_minutes=nonnegative_integer(cooldown_minutes),
        max_triggers_per_day=nonnegative_integer(max_triggers_per_day),
        expire_at=parse_expire_at(expire_at),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def update_event_alert_rule(
    db: Session, rule_id: int, updates: dict[str, Any]
) -> EventAlertRule:
    row = get_event_alert_rule(db, rule_id)
    if row is None:
        raise LookupError("事件提醒不存在")
    if not updates:
        raise ValueError("至少提供一个要修改的字段")

    allowed = {
        "name",
        "enabled",
        "scope",
        "symbols",
        "event_types",
        "min_importance",
        "notify_channel_ids",
        "cooldown_minutes",
        "max_triggers_per_day",
        "expire_at",
    }
    unknown = set(updates) - allowed
    if unknown:
        raise ValueError(f"不支持的字段: {', '.join(sorted(unknown))}")

    scope = str(updates.get("scope", row.scope) or row.scope)
    symbols = updates.get("symbols", row.symbols)
    normalized_scope, normalized_symbols = _normalize_scope_symbols(scope, symbols)
    row.scope = normalized_scope
    row.symbols = normalized_symbols

    if "name" in updates:
        row.name = str(updates["name"] or "").strip() or row.name
    if "enabled" in updates:
        row.enabled = bool(updates["enabled"])
    if "event_types" in updates:
        row.event_types = _normalize_event_types(updates["event_types"])
    if "min_importance" in updates:
        importance = int(updates["min_importance"])
        if importance < 0 or importance > 3:
            raise ValueError("min_importance 必须在 0–3 之间")
        row.min_importance = importance
    if "notify_channel_ids" in updates:
        row.notify_channel_ids = validate_channel_ids(
            db, updates["notify_channel_ids"]
        )
    if "cooldown_minutes" in updates:
        row.cooldown_minutes = nonnegative_integer(updates["cooldown_minutes"])
    if "max_triggers_per_day" in updates:
        row.max_triggers_per_day = nonnegative_integer(updates["max_triggers_per_day"])
    if "expire_at" in updates:
        row.expire_at = parse_expire_at(updates["expire_at"])
    db.commit()
    db.refresh(row)
    return row


def delete_event_alert_rule(db: Session, rule_id: int) -> None:
    row = get_event_alert_rule(db, rule_id)
    if row is None:
        raise LookupError("事件提醒不存在")
    db.delete(row)
    db.commit()


def serialize_event_alert_rule(row: EventAlertRule) -> dict:
    def iso(value):
        return value.replace(tzinfo=UTC).isoformat() if value else None

    return {
        "id": row.id,
        "name": row.name,
        "enabled": bool(row.enabled),
        "scope": row.scope,
        "symbols": list(row.symbols or []),
        "event_types": list(row.event_types or []),
        "min_importance": int(row.min_importance or 0),
        "notify_channel_ids": list(row.notify_channel_ids or []),
        "cooldown_minutes": int(row.cooldown_minutes or 0),
        "max_triggers_per_day": int(row.max_triggers_per_day or 0),
        "expire_at": iso(row.expire_at),
        "last_trigger_at": iso(row.last_trigger_at),
        "trigger_count_today": int(row.trigger_count_today or 0),
        "trigger_date": row.trigger_date or "",
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }


def format_event_alert_content(event: MarketEvent, delivery_event_id: str) -> str:
    lines = [
        f"事件类型: {EVENT_TYPE_LABELS.get(event.event_type, event.event_type)}",
        f"标题: {event.title}",
    ]
    if event.summary:
        lines.append(f"摘要: {event.summary}")
    lines.extend(
        [
            f"事件日期: {event.event_date or '未提供'}",
            f"公告日期: {event.notice_date or '未提供'}",
            f"来源: {event.source}",
            f"链接: {event.url or '未提供'}",
            f"事件 ID: {event.source}:{event.external_id}",
            f"投递 ID: {delivery_event_id}",
        ]
    )
    return "\n".join(lines)


def _enqueue_deliveries(
    db: Session, hit: EventAlertHit, rule: EventAlertRule, event: MarketEvent
) -> int:
    channel_ids = list(dict.fromkeys(rule.notify_channel_ids or []))
    if not channel_ids:
        channel_ids = [
            row.id
            for row in db.query(NotifyChannel)
            .filter(NotifyChannel.enabled == True, NotifyChannel.is_default == True)  # noqa: E712
            .all()
        ]
    created = 0
    for channel_id in channel_ids or [None]:
        key = str(channel_id) if channel_id is not None else "unconfigured"
        delivery_event_id = f"event-alert:{hit.id}:{key}:{uuid4().hex}"
        db.add(
            EventAlertDelivery(
                hit_id=hit.id,
                channel_id=channel_id,
                channel_key=key,
                event_id=delivery_event_id,
                title=f"公司事件：{event.title}"[:300],
                content=format_event_alert_content(event, delivery_event_id),
                status="pending" if channel_id is not None else "blocked",
                error_code="" if channel_id is not None else "channel_missing",
                next_attempt_at=now_utc() if channel_id is not None else None,
            )
        )
        created += 1
    return created


def _rule_symbols(db: Session, rule: EventAlertRule) -> set[str]:
    if rule.scope == "symbols":
        return set(rule.symbols or [])
    return {
        row.symbol
        for row in db.query(Stock).filter(Stock.market == "CN", Stock.watched.is_(True)).all()
        if row.symbol
    }


def evaluate_event_alerts(
    db: Session,
    *,
    now: datetime | None = None,
    lookback_days: int = 30,
    only_rule_id: int | None = None,
) -> dict:
    """Evaluate enabled rules against recently synced events.

    A hit is created at most once per `(rule, event)`; cooldown and daily limits
    are checked before creating a hit. The caller owns the session lifecycle.
    """
    current = _as_utc_naive(now)
    today = _cn_day(current)
    cutoff = (current - timedelta(days=max(1, int(lookback_days)))).date().isoformat()

    rules = list_event_alert_rules(db, enabled=True, limit=None)
    if only_rule_id is not None:
        rules = [row for row in rules if row.id == only_rule_id]

    event_day = func.coalesce(MarketEvent.notice_date, MarketEvent.event_date)
    events = (
        db.query(MarketEvent)
        .filter(event_day >= cutoff)
        .order_by(event_day.desc(), MarketEvent.importance.desc(), MarketEvent.id.desc())
        .limit(2000)
        .all()
    )

    result = {
        "evaluated_at": current.replace(tzinfo=UTC).isoformat(),
        "rules": len(rules),
        "events": len(events),
        "hits": 0,
        "deliveries": 0,
        "skipped": {},
    }

    for rule in rules:
        def skip(reason: str) -> None:
            result["skipped"][reason] = result["skipped"].get(reason, 0) + 1

        if rule.expire_at and rule.expire_at <= current:
            skip("expired")
            continue
        if row_trigger_date(rule) != today:
            rule.trigger_date = today
            rule.trigger_count_today = 0
        if (rule.max_triggers_per_day or 0) > 0 and (
            rule.trigger_count_today or 0
        ) >= rule.max_triggers_per_day:
            skip("daily_limit")
            continue
        last_trigger = rule.last_trigger_at
        if last_trigger and rule.cooldown_minutes:
            if current < last_trigger + timedelta(minutes=int(rule.cooldown_minutes)):
                skip("cooldown")
                continue

        allowed_symbols = _rule_symbols(db, rule)
        if not allowed_symbols:
            skip("no_symbols")
            continue
        allowed_types = set(rule.event_types or [])
        if not allowed_types:
            skip("no_event_types")
            continue
        created_day = _cn_day(rule.created_at) if rule.created_at else "0000-00-00"

        for event in events:
            if event.symbol not in allowed_symbols:
                continue
            if event.event_type not in allowed_types:
                continue
            if int(event.importance or 0) < int(rule.min_importance or 0):
                continue
            if _event_day(event) < created_day:
                # Do not backfill events that predate the rule.
                continue
            exists = (
                db.query(EventAlertHit.id)
                .filter(
                    EventAlertHit.rule_id == rule.id,
                    EventAlertHit.event_id == event.id,
                )
                .first()
            )
            if exists:
                skip("duplicate")
                continue
            if rule.cooldown_minutes and last_trigger:
                if current < last_trigger + timedelta(minutes=int(rule.cooldown_minutes)):
                    skip("cooldown")
                    break
            if (rule.max_triggers_per_day or 0) > 0 and (
                rule.trigger_count_today or 0
            ) >= rule.max_triggers_per_day:
                skip("daily_limit")
                break

            snapshot = {
                "rule_id": rule.id,
                "event_id": event.id,
                "source": event.source,
                "external_id": event.external_id,
                "event_type": event.event_type,
                "symbol": event.symbol,
                "title": event.title,
                "event_date": event.event_date,
                "notice_date": event.notice_date,
                "importance": event.importance,
                "url": event.url,
            }
            hit = EventAlertHit(
                rule_id=rule.id,
                event_id=event.id,
                trigger_snapshot=snapshot,
            )
            db.add(hit)
            db.flush()  # assign hit.id before building delivery identities
            result["deliveries"] += _enqueue_deliveries(db, hit, rule, event)
            db.flush()
            update_hit_receipt(db, hit.id)
            rule.last_trigger_at = current
            rule.trigger_count_today = int(rule.trigger_count_today or 0) + 1
            rule.trigger_date = today
            last_trigger = current
            result["hits"] += 1
            db.commit()
            # A rollback here would leave the session dirty; commit per hit keeps
            # unique-hit dedupe and daily counters durable across crashes.

    return result


def row_trigger_date(rule: EventAlertRule) -> str:
    return str(rule.trigger_date or "")


def default_rule_exists(db: Session) -> bool:
    return db.query(EventAlertRule.id).first() is not None


def ensure_default_event_alert_rule(db: Session) -> EventAlertRule | None:
    """Create the D-04 default rule once; never recreate after the user deletes it."""
    from src.platform.persistence.models import AppSettings

    marker_key = "event_alert_defaults_initialized"
    marker = db.query(AppSettings).filter(AppSettings.key == marker_key).first()
    if marker is not None:
        return None
    row = EventAlertRule(
        name="自选股公司事件",
        enabled=True,
        scope="all_watchlist",
        symbols=[],
        event_types=list(DEFAULT_EVENT_TYPES),
        min_importance=1,
        notify_channel_ids=[],
        cooldown_minutes=60,
        max_triggers_per_day=5,
    )
    db.add(row)
    db.add(
        AppSettings(
            key=marker_key,
            value="1",
            description="事件提醒默认规则已初始化；删除规则后不会自动重建",
        )
    )
    db.commit()
    db.refresh(row)
    return row
