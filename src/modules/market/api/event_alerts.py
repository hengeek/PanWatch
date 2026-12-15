"""Event-alert rule CRUD, hit history and delivery retry API."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from src.modules.market.event_alert_delivery import (
    retry_delivery,
    serialize_delivery,
)
from src.modules.market.event_alert_service import (
    create_event_alert_rule,
    delete_event_alert_rule,
    get_event_alert_rule,
    list_event_alert_rules,
    serialize_event_alert_rule,
    update_event_alert_rule,
)
from src.platform.persistence.database import get_db
from src.platform.persistence.models import (
    EventAlertDelivery,
    EventAlertHit,
    EventAlertRule,
)
from src.platform.runtime.config import Settings
from src.web.errors import api_error

router = APIRouter()


class EventAlertCreate(BaseModel):
    name: str = ""
    enabled: bool = True
    scope: str = "all_watchlist"
    symbols: list[str] = Field(default_factory=list, max_length=200)
    event_types: list[str] = Field(
        default_factory=lambda: [
            "earnings_forecast",
            "holder_trade",
            "buyback",
            "pledge",
        ],
        max_length=6,
    )
    min_importance: int = 1
    notify_channel_ids: list[int] = Field(default_factory=list, max_length=20)
    cooldown_minutes: int = 60
    max_triggers_per_day: int = 5
    expire_at: str | None = None


class EventAlertUpdate(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    scope: str | None = None
    symbols: list[str] | None = Field(default=None, max_length=200)
    event_types: list[str] | None = Field(default=None, max_length=6)
    min_importance: int | None = None
    notify_channel_ids: list[int] | None = Field(default=None, max_length=20)
    cooldown_minutes: int | None = None
    max_triggers_per_day: int | None = None
    expire_at: str | None = None


class ToggleBody(BaseModel):
    enabled: bool


def _format_datetime(value) -> str:
    if not value:
        return ""
    tz_name = Settings().app_timezone or "UTC"
    try:
        tzinfo = ZoneInfo(tz_name)
    except Exception:
        tzinfo = UTC
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(tzinfo).isoformat()


def _deliveries(db: Session, hit_id: int) -> list[EventAlertDelivery]:
    return (
        db.query(EventAlertDelivery)
        .filter(EventAlertDelivery.hit_id == hit_id)
        .order_by(EventAlertDelivery.id)
        .all()
    )


def _hit_payload(db: Session, hit: EventAlertHit) -> dict:
    event = hit.event
    return {
        "id": hit.id,
        "rule_id": hit.rule_id,
        "event_id": hit.event_id,
        "created_at": _format_datetime(hit.created_at),
        "trigger_snapshot": hit.trigger_snapshot or {},
        "notify_success": bool(hit.notify_success),
        "notify_error": hit.notify_error or "",
        "event": {
            "id": event.id,
            "source": event.source,
            "external_id": event.external_id,
            "event_type": event.event_type,
            "symbol": event.symbol,
            "name": event.name,
            "title": event.title,
            "summary": event.summary,
            "event_date": event.event_date,
            "notice_date": event.notice_date,
            "importance": event.importance,
            "url": event.url,
        }
        if event
        else None,
        "deliveries": [
            serialize_delivery(row) for row in _deliveries(db, hit.id)
        ],
    }


def _rule_or_404(db: Session, rule_id: int) -> EventAlertRule:
    row = get_event_alert_rule(db, rule_id)
    if row is None:
        raise api_error(404, "event_alert_not_found", "事件提醒不存在")
    return row


@router.get("")
def list_rules(
    enabled: bool | None = Query(default=None),
    db: Session = Depends(get_db),
):
    rows = list_event_alert_rules(db, enabled=enabled, limit=None)
    return [serialize_event_alert_rule(row) for row in rows]


@router.post("")
def create_rule(body: EventAlertCreate, db: Session = Depends(get_db)):
    try:
        row = create_event_alert_rule(
            db,
            name=body.name,
            enabled=body.enabled,
            scope=body.scope,
            symbols=body.symbols,
            event_types=body.event_types,
            min_importance=body.min_importance,
            notify_channel_ids=body.notify_channel_ids,
            cooldown_minutes=body.cooldown_minutes,
            max_triggers_per_day=body.max_triggers_per_day,
            expire_at=body.expire_at,
        )
    except ValueError as exc:
        raise api_error(400, "event_alert_invalid", str(exc)) from exc
    return serialize_event_alert_rule(row)


@router.put("/{rule_id}")
def update_rule(
    rule_id: int, body: EventAlertUpdate, db: Session = Depends(get_db)
):
    updates = body.model_dump(exclude_unset=True)
    try:
        row = update_event_alert_rule(db, rule_id, updates)
    except LookupError as exc:
        raise api_error(404, "event_alert_not_found", "事件提醒不存在") from exc
    except ValueError as exc:
        raise api_error(400, "event_alert_invalid", str(exc)) from exc
    return serialize_event_alert_rule(row)


@router.post("/{rule_id}/toggle")
def toggle_rule(
    rule_id: int, body: ToggleBody, db: Session = Depends(get_db)
):
    row = _rule_or_404(db, rule_id)
    row.enabled = bool(body.enabled)
    db.commit()
    db.refresh(row)
    return serialize_event_alert_rule(row)


@router.delete("/{rule_id}")
def delete_rule(rule_id: int, db: Session = Depends(get_db)):
    try:
        delete_event_alert_rule(db, rule_id)
    except LookupError as exc:
        raise api_error(404, "event_alert_not_found", "事件提醒不存在") from exc
    return {"ok": True}


@router.get("/hits/recent")
def recent_hits(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(EventAlertHit)
        .order_by(EventAlertHit.created_at.desc(), EventAlertHit.id.desc())
        .limit(limit)
        .all()
    )
    return [_hit_payload(db, row) for row in rows]


@router.get("/{rule_id}/hits")
def list_hits(
    rule_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    _rule_or_404(db, rule_id)
    rows = (
        db.query(EventAlertHit)
        .filter(EventAlertHit.rule_id == rule_id)
        .order_by(EventAlertHit.created_at.desc(), EventAlertHit.id.desc())
        .limit(limit)
        .all()
    )
    return [_hit_payload(db, row) for row in rows]


@router.post("/deliveries/{delivery_id}/retry")
def retry_event_delivery(delivery_id: int, db: Session = Depends(get_db)):
    try:
        return retry_delivery(db, delivery_id)
    except LookupError as exc:
        raise api_error(404, "delivery_not_found", "投递记录不存在") from exc
    except ValueError as exc:
        raise api_error(409, str(exc), "投递正在进行、已经成功或渠道不可用") from exc


@router.get("/health")
def event_alert_health(db: Session = Depends(get_db)):
    counts: dict[str, int] = {}
    for status, count in (
        db.query(EventAlertDelivery.status, func.count())
        .group_by(EventAlertDelivery.status)
        .all()
    ):
        counts[str(status)] = int(count)
    latest_hit = (
        db.query(EventAlertHit)
        .order_by(EventAlertHit.created_at.desc(), EventAlertHit.id.desc())
        .first()
    )
    return {
        "rule_count": db.query(EventAlertRule).count(),
        "hit_count": db.query(EventAlertHit).count(),
        "delivery_counts": counts,
        "latest_hit_at": _format_datetime(latest_hit.created_at)
        if latest_hit
        else None,
        "observed_at": datetime.now(UTC).isoformat(),
    }


@router.post("/evaluate")
async def evaluate_now(
    rule_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
):
    if rule_id is not None:
        _rule_or_404(db, rule_id)
    from src.modules.market.event_alert_scheduler import EventAlertScheduler

    scheduler = EventAlertScheduler()
    try:
        return await scheduler.trigger_once(rule_id)
    finally:
        scheduler.shutdown()
