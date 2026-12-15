"""Structured corporate events: idempotent sync, type isolation, migration and queries."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from marketdata import CorporateEvent
from src.modules.market.event_service import EventSyncService, event_to_dict, list_events
from src.platform.persistence.database import Base
from src.platform.persistence.migrations import _m151_market_events
from src.platform.persistence.models import MarketEvent


def _event(event_type="earnings_forecast", external_id="earnings:1", symbol="600519"):
    return CorporateEvent(
        source="eastmoney",
        external_id=external_id,
        event_type=event_type,
        symbol=symbol,
        name="贵州茅台",
        title="贵州茅台 业绩预告：预增",
        summary="预计同比增加",
        event_date="2026-09-30",
        notice_date="2026-10-20",
        importance=3,
        url="https://data.eastmoney.com/yjyg/",
        payload={"forecast_type": "预增"},
    )


class _FakeMarketData:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def corporate_events_response(
        self,
        symbols,
        *,
        market="CN",
        since_days=30,
        since_date=None,
        event_types=None,
    ):
        event_type = (event_types or ["unknown"])[0]
        self.calls.append((event_type, tuple(symbols)))
        response = self.responses.get(event_type)
        if isinstance(response, Exception):
            raise response
        items = response or []
        return SimpleNamespace(
            ok=bool(items),
            data=items,
            error="" if items else "empty",
        )


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def test_sync_inserts_once_and_updates_on_repeat(db):
    fake = _FakeMarketData({"earnings_forecast": [_event()]})
    service = EventSyncService(db, market_data=fake)

    first = service.sync(["600519"], event_types=["earnings_forecast"])
    second = service.sync(["600519"], event_types=["earnings_forecast"])

    assert first["types"]["earnings_forecast"]["inserted"] == 1
    assert second["types"]["earnings_forecast"]["inserted"] == 0
    assert second["types"]["earnings_forecast"]["updated"] == 1
    assert db.query(MarketEvent).count() == 1


def test_one_event_type_failure_does_not_roll_back_others(db):
    fake = _FakeMarketData({
        "earnings_forecast": [_event()],
        "institution_survey": RuntimeError("survey source down"),
    })
    service = EventSyncService(db, market_data=fake)

    result = service.sync(
        ["600519"],
        event_types=["earnings_forecast", "institution_survey"],
    )

    assert result["types"]["earnings_forecast"]["status"] == "ok"
    assert result["types"]["institution_survey"]["status"] == "failed"
    assert "survey source down" in result["types"]["institution_survey"]["error"]
    assert result["failed_types"] == ["institution_survey"]
    assert [row.event_type for row in db.query(MarketEvent).all()] == ["earnings_forecast"]


def test_ipo_sync_does_not_require_symbols_and_other_types_skip(db):
    fake = _FakeMarketData({
        "ipo": [_event("ipo", "ipo:301999", "301999")],
    })
    service = EventSyncService(db, market_data=fake)

    result = service.sync([], event_types=["ipo", "earnings_forecast"])

    assert result["types"]["ipo"]["status"] == "ok"
    assert result["types"]["ipo"]["inserted"] == 1
    assert result["types"]["earnings_forecast"]["status"] == "skipped"
    assert fake.calls == [("ipo", ())]


def _row(event_type="earnings_forecast", external_id="earnings:1", symbol="600519"):
    event = _event(event_type, external_id, symbol)
    return MarketEvent(
        source=event.source,
        external_id=event.external_id,
        event_type=event.event_type,
        symbol=event.symbol,
        name=event.name,
        title=event.title,
        summary=event.summary,
        event_date=event.event_date,
        notice_date=event.notice_date,
        importance=event.importance,
        url=event.url,
        payload=event.payload,
    )


def test_list_events_filters_symbol_type_and_notice_window(db):
    db.add_all([
        _row("earnings_forecast", "earnings:1", "600519"),
        _row("holder_trade", "holder:1", "600519"),
        _row("earnings_forecast", "earnings:2", "000001"),
    ])
    db.commit()

    rows = list_events(
        db,
        symbol="600519",
        event_type="earnings_forecast",
        since="2026-10-01",
        until="2026-10-31",
    )
    assert [row.external_id for row in rows] == ["earnings:1"]
    assert list_events(db, symbol="bad-symbol") == []


def test_signal_pack_loads_synced_events_by_symbol(monkeypatch, db):
    from src.modules.research.signals.signal_pack import SignalPackBuilder
    import src.platform.persistence.database as database

    db.add(_row("earnings_forecast", "earnings:1", "600519"))
    db.commit()
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    try:
        loaded = SignalPackBuilder._load_corporate_events({"600519", "000001"}, 3650)
    finally:
        pass

    assert [item["external_id"] for item in loaded["600519"]] == ["earnings:1"]
    assert loaded["600519"][0]["event_type"] == "earnings_forecast"
    assert "000001" not in loaded


def test_event_to_dict_includes_notice_date_source_and_link():
    item = _event()
    payload = event_to_dict(
        MarketEvent(
            id=1,
            source=item.source,
            external_id=item.external_id,
            event_type=item.event_type,
            symbol=item.symbol,
            name=item.name,
            title=item.title,
            summary=item.summary,
            event_date=item.event_date,
            notice_date=item.notice_date,
            importance=item.importance,
            url=item.url,
            payload=item.payload,
        )
    )
    assert payload["notice_date"] == "2026-10-20"
    assert payload["source"] == "eastmoney"
    assert payload["url"].startswith("https://")


def test_migration_creates_market_events_and_is_idempotent():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            _m151_market_events(conn)
            _m151_market_events(conn)

        inspector = inspect(engine)
        assert "market_events" in inspector.get_table_names()
        columns = {column["name"] for column in inspector.get_columns("market_events")}
        assert {"source", "external_id", "event_type", "symbol", "notice_date", "payload"} <= columns
        indexes = {index["name"] for index in inspector.get_indexes("market_events")}
        assert "ux_market_events_source_external" in indexes

        with Session(engine) as db:
            db.add(MarketEvent(source="eastmoney", external_id="dup", event_type="ipo"))
            db.commit()
            db.add(MarketEvent(source="eastmoney", external_id="dup", event_type="ipo"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
    finally:
        engine.dispose()
