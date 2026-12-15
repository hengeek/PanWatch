"""Durable event-alert delivery with expiring worker leases.

This is intentionally separate from `alert_delivery.py`: event alerts may evolve
independently, and the price-alert outbox must not be altered by this feature.
Delivery is at least once. Provider acceptance is not proof of human read.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, or_, update

from src.platform.notifications.notifier import NotifierManager
from src.platform.persistence.database import SessionLocal
from src.platform.persistence.models import (
    EventAlertDelivery,
    EventAlertHit,
    NotifyChannel,
)


def now_utc() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value):
    return value.replace(tzinfo=UTC).isoformat() if value else None


def serialize_delivery(row: EventAlertDelivery) -> dict:
    return {
        "id": row.id,
        "event_id": row.event_id,
        "channel_id": row.channel_id,
        "status": row.status,
        "attempts": row.attempts,
        "max_attempts": row.max_attempts,
        "next_attempt_at": _iso(row.next_attempt_at),
        "delivered_at": _iso(row.delivered_at),
        "error_code": row.error_code,
    }


def update_hit_receipt(db, hit_id: int) -> None:
    rows = db.query(EventAlertDelivery).filter_by(hit_id=hit_id).all()
    hit = db.get(EventAlertHit, hit_id)
    if hit is not None and rows:
        hit.notify_success = all(row.status == "delivered" for row in rows)
        hit.notify_error = (
            ""
            if hit.notify_success
            else ",".join(
                sorted(
                    {
                        row.error_code or row.status
                        for row in rows
                        if row.status != "delivered"
                    }
                )
            )
        )


def retry_delivery(db, delivery_id: int) -> dict:
    row = db.get(EventAlertDelivery, delivery_id)
    if row is None:
        raise LookupError("delivery_not_found")
    if row.status not in {"retry", "failed", "blocked"}:
        raise ValueError("delivery_not_retryable")
    channel = db.get(NotifyChannel, row.channel_id) if row.channel_id is not None else None
    if channel is None or not channel.enabled:
        raise ValueError("delivery_channel_unavailable")
    changed = db.execute(
        update(EventAlertDelivery)
        .where(
            EventAlertDelivery.id == row.id,
            EventAlertDelivery.status.in_(["retry", "failed", "blocked"]),
        )
        .values(
            status="pending",
            error_code="",
            next_attempt_at=now_utc(),
            max_attempts=EventAlertDelivery.attempts + 5,
            lease_token="",
            lease_until=None,
        )
    ).rowcount
    if not changed:
        raise ValueError("delivery_not_retryable")
    db.expire_all()
    update_hit_receipt(db, row.hit_id)
    db.commit()
    return serialize_delivery(db.get(EventAlertDelivery, delivery_id))


class EventAlertDeliveryWorker:
    def __init__(self, session_factory=None):
        self.session_factory = session_factory or SessionLocal

    def claim(self):
        now = now_utc()
        due = or_(
            and_(
                EventAlertDelivery.status.in_(["pending", "retry"]),
                EventAlertDelivery.next_attempt_at <= now,
            ),
            and_(
                EventAlertDelivery.status == "sending",
                EventAlertDelivery.lease_until <= now,
            ),
        )
        with self.session_factory() as db:
            exhausted = (
                db.query(EventAlertDelivery)
                .filter(
                    due,
                    EventAlertDelivery.attempts
                    >= EventAlertDelivery.max_attempts,
                )
                .all()
            )
            for row in exhausted:
                changed = db.execute(
                    update(EventAlertDelivery)
                    .where(
                        EventAlertDelivery.id == row.id,
                        due,
                        EventAlertDelivery.attempts
                        >= EventAlertDelivery.max_attempts,
                    )
                    .values(
                        status="failed",
                        error_code="attempts_exhausted",
                        lease_token="",
                        lease_until=None,
                        next_attempt_at=None,
                    )
                ).rowcount
                if changed:
                    db.expire_all()
                    update_hit_receipt(db, row.hit_id)
            db.commit()
            row = (
                db.query(EventAlertDelivery)
                .filter(
                    due,
                    EventAlertDelivery.attempts < EventAlertDelivery.max_attempts,
                )
                .order_by(EventAlertDelivery.id)
                .first()
            )
            if row is None:
                return None
            token = uuid4().hex
            changed = db.execute(
                update(EventAlertDelivery)
                .where(EventAlertDelivery.id == row.id, due)
                .values(
                    status="sending",
                    lease_token=token,
                    lease_until=now + timedelta(seconds=90),
                    attempts=EventAlertDelivery.attempts + 1,
                )
            ).rowcount
            if not changed:
                db.rollback()
                return None
            db.commit()
            db.refresh(row)
            channel = (
                db.get(NotifyChannel, row.channel_id)
                if row.channel_id is not None
                else None
            )
            return {
                "id": row.id,
                "hit_id": row.hit_id,
                "token": token,
                "title": row.title,
                "content": row.content,
                "channel_type": channel.type if channel else None,
                "config": dict(channel.config or {}) if channel else {},
                "available": bool(
                    channel and channel.enabled and db.get(EventAlertHit, row.hit_id)
                ),
            }

    def finish(self, claim, *, ok=False, error=""):
        with self.session_factory() as db:
            row = db.get(EventAlertDelivery, claim["id"])
            if row is None or row.status != "sending" or row.lease_token != claim["token"]:
                return
            now = now_utc()
            status = (
                "delivered"
                if ok
                else "blocked"
                if error == "channel_unavailable"
                else "failed"
                if row.attempts >= row.max_attempts
                else "retry"
            )
            next_at = (
                now
                + timedelta(seconds=min(1800, 30 * 2 ** min(row.attempts - 1, 6)))
                if status == "retry"
                else None
            )
            changed = db.execute(
                update(EventAlertDelivery)
                .where(
                    EventAlertDelivery.id == row.id,
                    EventAlertDelivery.status == "sending",
                    EventAlertDelivery.lease_token == claim["token"],
                )
                .values(
                    status=status,
                    error_code=error,
                    delivered_at=now if ok else None,
                    next_attempt_at=next_at,
                    lease_token="",
                    lease_until=None,
                )
            ).rowcount
            if changed:
                db.expire_all()
                update_hit_receipt(db, claim["hit_id"])
            db.commit()

    async def drain(self, limit: int = 5) -> dict:
        processed = 0
        for _ in range(limit):
            claim = await asyncio.to_thread(self.claim)
            if claim is None:
                break
            if not claim["available"]:
                self.finish(claim, error="channel_unavailable")
            else:
                manager = NotifierManager()
                manager.add_channel(claim["channel_type"], claim["config"])
                try:
                    result = await asyncio.wait_for(
                        manager.notify_with_result(
                            claim["title"], claim["content"]
                        ),
                        timeout=45,
                    )
                    self.finish(
                        claim,
                        ok=bool(result.get("success")),
                        error="" if result.get("success") else "channel_send_failed",
                    )
                except TimeoutError:
                    self.finish(claim, error="delivery_timeout")
                except Exception:
                    self.finish(claim, error="channel_send_failed")
            processed += 1
        return {"processed": processed}
