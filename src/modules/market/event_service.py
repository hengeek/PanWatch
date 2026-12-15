"""结构化公司事件的同步与查询。

`EventSyncService` 把包内 `corporate_events` datatype 的近期事件按类型写入
`market_events`。每个事件类型独立抓取、独立 savepoint:单个类型失败只记录在
返回结果里,不撤销其他类型已写入的事件。去重键为 `(source, external_id)`,
重复同步同一事件只更新字段,不新增记录。
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.platform.persistence.models import MarketEvent

logger = logging.getLogger(__name__)

EVENT_TYPES: tuple[str, ...] = (
    "earnings_forecast",
    "institution_survey",
    "holder_trade",
    "buyback",
    "pledge",
    "ipo",
)

_EVENT_TYPE_SET = frozenset(EVENT_TYPES)


def normalize_event_types(event_types: list[str] | tuple[str, ...] | None) -> list[str]:
    if not event_types:
        return list(EVENT_TYPES)
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in event_types:
        value = str(raw or "").strip()
        if value in _EVENT_TYPE_SET and value not in seen:
            seen.add(value)
            ordered.append(value)
    return ordered


def normalize_symbols(symbols: list[str] | tuple[str, ...] | None) -> list[str]:
    """Accept plain CN codes; ignore other markets because the source is CN-only."""
    seen: set[str] = set()
    result: list[str] = []
    for raw in symbols or []:
        value = str(raw or "").strip().upper()
        if ":" in value:
            value = value.rsplit(":", 1)[-1]
        if len(value) == 6 and value.isdigit() and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def event_to_dict(event: MarketEvent) -> dict:
    return {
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
        "payload": event.payload or {},
        "observed_at": event.observed_at.isoformat() if event.observed_at else None,
    }


class EventSyncService:
    def __init__(self, db: Session, market_data=None):
        self.db = db
        self._market_data = market_data

    def _md(self):
        if self._market_data is not None:
            return self._market_data
        from src.platform.marketdata.marketdata_client import get_market_data

        return get_market_data()

    def sync(
        self,
        symbols: list[str] | tuple[str, ...] | None,
        *,
        since_days: int = 30,
        event_types: list[str] | tuple[str, ...] | None = None,
    ) -> dict:
        days = max(1, min(int(since_days), 3650))
        codes = normalize_symbols(symbols)
        types = normalize_event_types(event_types)
        skipped_types = [
            str(item)
            for item in (event_types or [])
            if str(item) not in _EVENT_TYPE_SET
        ]
        since_date = (date.today() - timedelta(days=days)).isoformat()
        observed_at = datetime.now(UTC).replace(tzinfo=None)

        result: dict = {
            "observed_at": observed_at.isoformat(),
            "since_date": since_date,
            "since_days": days,
            "symbol_count": len(codes),
            "event_types": types,
            "types": {},
            "inserted": 0,
            "updated": 0,
            "failed_types": [],
            "skipped_types": skipped_types,
        }

        for event_type in types:
            if event_type != "ipo" and not codes:
                result["types"][event_type] = {
                    "status": "skipped",
                    "reason": "no_cn_symbols",
                    "inserted": 0,
                    "updated": 0,
                }
                continue

            try:
                response = self._md().corporate_events_response(
                    codes,
                    market="CN",
                    since_days=days,
                    since_date=since_date,
                    event_types=[event_type],
                )
            except Exception as exc:  # noqa: BLE001 - one type must not block the rest
                logger.warning("公司事件源 %s 抓取失败: %s", event_type, exc)
                result["types"][event_type] = {
                    "status": "failed",
                    "error": str(exc)[:500],
                    "inserted": 0,
                    "updated": 0,
                }
                result["failed_types"].append(event_type)
                continue

            # Engine 把合法空结果标记为 error="empty";这不是源故障。
            if not response.ok and response.error != "empty":
                result["types"][event_type] = {
                    "status": "failed",
                    "error": str(response.error or "source unavailable")[:500],
                    "inserted": 0,
                    "updated": 0,
                }
                result["failed_types"].append(event_type)
                continue

            events = response.data or []
            try:
                counts = self._upsert(events, observed_at)
                self.db.commit()
            except Exception as exc:  # noqa: BLE001 - roll back this type only
                self.db.rollback()
                logger.warning("公司事件 %s 入库失败: %s", event_type, exc)
                result["types"][event_type] = {
                    "status": "failed",
                    "error": f"persist failed: {exc}"[:500],
                    "inserted": 0,
                    "updated": 0,
                }
                result["failed_types"].append(event_type)
                continue

            result["types"][event_type] = {
                "status": "ok",
                "fetched": len(events),
                **counts,
            }
            result["inserted"] += counts["inserted"]
            result["updated"] += counts["updated"]

        return result

    def _upsert(self, events: list, observed_at: datetime) -> dict[str, int]:
        inserted = 0
        updated = 0
        deduped: dict[tuple[str, str], object] = {}
        for event in events:
            source = str(getattr(event, "source", "") or "").strip()
            external_id = str(getattr(event, "external_id", "") or "").strip()
            if not source or not external_id:
                continue
            deduped[(source, external_id)] = event

        for (source, external_id), event in deduped.items():
            row = (
                self.db.query(MarketEvent)
                .filter(
                    MarketEvent.source == source,
                    MarketEvent.external_id == external_id,
                )
                .one_or_none()
            )
            values = {
                "event_type": str(getattr(event, "event_type", "") or ""),
                "symbol": str(getattr(event, "symbol", "") or ""),
                "name": str(getattr(event, "name", "") or ""),
                "title": str(getattr(event, "title", "") or ""),
                "summary": str(getattr(event, "summary", "") or ""),
                "event_date": getattr(event, "event_date", None),
                "notice_date": getattr(event, "notice_date", None),
                "importance": int(getattr(event, "importance", 0) or 0),
                "url": str(getattr(event, "url", "") or ""),
                "payload": getattr(event, "payload", {}) or {},
                "observed_at": observed_at,
            }
            if row is None:
                self.db.add(MarketEvent(source=source, external_id=external_id, **values))
                inserted += 1
            else:
                for key, value in values.items():
                    setattr(row, key, value)
                updated += 1
        self.db.flush()
        return {"inserted": inserted, "updated": updated}


def list_events(
    db: Session,
    *,
    symbol: str | None = None,
    event_type: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 100,
) -> list[MarketEvent]:
    query = db.query(MarketEvent)
    if symbol:
        normalized = normalize_symbols([symbol])
        if not normalized:
            return []
        query = query.filter(MarketEvent.symbol == normalized[0])
    if event_type:
        query = query.filter(MarketEvent.event_type == event_type)
    # IPO calendar rows have no notice date; use the event date as the window basis.
    event_day = func.coalesce(MarketEvent.notice_date, MarketEvent.event_date)
    if since:
        query = query.filter(event_day >= since)
    if until:
        query = query.filter(event_day <= until)
    return (
        query.order_by(
            event_day.desc(),
            MarketEvent.importance.desc(),
            MarketEvent.id.desc(),
        )
        .limit(max(1, min(int(limit), 500)))
        .all()
    )
