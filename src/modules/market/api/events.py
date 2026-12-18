"""Structured corporate-event query and synchronization API."""
from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from src.modules.market.event_service import (
    EVENT_TYPES,
    EventSyncService,
    event_to_dict,
    list_events,
    normalize_event_types,
)
from src.platform.persistence.database import get_db
from src.platform.persistence.models import Stock

router = APIRouter()


class EventSyncRequest(BaseModel):
    symbols: list[str] | None = Field(default=None, max_length=200)
    since_days: int = Field(default=30, ge=1, le=3650)
    event_types: list[str] | None = Field(default=None, max_length=len(EVENT_TYPES))


def _date_arg(value: str | None, name: str) -> str | None:
    if not value:
        return None
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{name} must be YYYY-MM-DD") from exc
    return value


@router.get("")
def get_events(
    symbol: str | None = Query(default=None, description="A-share code, e.g. 600519"),
    event_type: str | None = Query(default=None, description="Comma-separated event types"),
    since: str | None = Query(default=None, description="Notice date lower bound, YYYY-MM-DD"),
    until: str | None = Query(default=None, description="Notice date upper bound, YYYY-MM-DD"),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    """Query synced corporate events by symbol, type and notice-date window."""
    since = _date_arg(since, "since")
    until = _date_arg(until, "until")
    if since and until and since > until:
        raise HTTPException(status_code=400, detail="since must not be later than until")

    types = [
        item.strip()
        for item in str(event_type or "").split(",")
        if item.strip()
    ]
    unknown = [item for item in types if item not in EVENT_TYPES]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"unsupported event_type: {', '.join(unknown)}",
        )
    valid_types = normalize_event_types(types)
    if len(valid_types) > 1:
        # The response is a flat event list; a single type keeps the filter explicit.
        rows = []
        for item in valid_types:
            rows.extend(
                list_events(
                    db,
                    symbol=symbol,
                    event_type=item,
                    since=since,
                    until=until,
                    limit=limit,
                )
            )
        rows.sort(
            key=lambda row: (row.notice_date or "", row.importance, row.id),
            reverse=True,
        )
        rows = rows[:limit]
    else:
        rows = list_events(
            db,
            symbol=symbol,
            event_type=valid_types[0] if valid_types else None,
            since=since,
            until=until,
            limit=limit,
        )

    return {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "count": len(rows),
        "items": [event_to_dict(row) for row in rows],
    }


@router.post("/sync")
def sync_events(payload: EventSyncRequest, db: Session = Depends(get_db)):
    """Sync recent events for explicit symbols or, by default, the CN watchlist."""
    symbols = payload.symbols
    if not symbols:
        symbols = [
            row.symbol
            for row in db.query(Stock).filter(Stock.market == "CN", Stock.watched.is_(True)).all()
            if row.symbol
        ]
    result = EventSyncService(db).sync(
        symbols,
        since_days=payload.since_days,
        event_types=payload.event_types,
    )
    return result
