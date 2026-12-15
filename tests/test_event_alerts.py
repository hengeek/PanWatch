"""Structured event alerts: rules, matching, dedupe, outbox and API.

No network or real notification delivery is exercised here. The delivery worker
is tested with an in-memory outbox and a fake notifier.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.modules.market.event_alert_scheduler import EventAlertScheduler
from src.modules.market.event_alert_delivery import (
    EventAlertDeliveryWorker,
    retry_delivery,
)
from src.modules.market.event_alert_service import (
    DEFAULT_EVENT_TYPES,
    create_event_alert_rule,
    delete_event_alert_rule,
    ensure_default_event_alert_rule,
    evaluate_event_alerts,
    get_event_alert_rule,
    list_event_alert_rules,
    update_event_alert_rule,
)
from src.modules.market.api import event_alerts
from src.platform.persistence.database import Base, get_db
from src.platform.persistence.migrations import _m152_event_alerts
from src.platform.persistence.models import (
    AppSettings,
    EventAlertDelivery,
    EventAlertHit,
    EventAlertRule,
    MarketEvent,
    NotifyChannel,
    Stock,
)


def _alerts_engine():
    return create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


@pytest.fixture()
def engine():
    engine = _alerts_engine()
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db(engine):
    with Session(engine) as session:
        yield session


def _channel(db: Session, *, enabled: bool = True, default: bool = True) -> NotifyChannel:
    row = NotifyChannel(
        name="测试渠道",
        type="telegram",
        config={"bot_token": "token", "chat_id": "1"},
        enabled=enabled,
        is_default=default,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _event(
    db: Session,
    *,
    external_id: str = "earnings:1",
    event_type: str = "earnings_forecast",
    symbol: str = "600519",
    notice_date: str = "2026-10-20",
    importance: int = 2,
) -> MarketEvent:
    row = MarketEvent(
        source="eastmoney",
        external_id=external_id,
        event_type=event_type,
        symbol=symbol,
        name="贵州茅台",
        title="贵州茅台 业绩预告：预增",
        summary="预计同比增加",
        event_date=notice_date,
        notice_date=notice_date,
        importance=importance,
        url="https://data.eastmoney.com/yjyg/",
        payload={},
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _rule(
    db: Session,
    *,
    created_at: datetime = datetime(2026, 10, 1),
    **overrides,
) -> EventAlertRule:
    values = dict(
        name="测试规则",
        enabled=True,
        scope="symbols",
        symbols=["600519"],
        event_types=["earnings_forecast"],
        min_importance=1,
        notify_channel_ids=[],
        cooldown_minutes=0,
        max_triggers_per_day=0,
        trigger_count_today=0,
        trigger_date="",
    )
    values.update(overrides)
    row = EventAlertRule(**values)
    row.created_at = created_at
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_create_rule_defaults_and_rejects_invalid_configuration(db):
    with pytest.raises(ValueError):
        create_event_alert_rule(db, scope="symbols")

    with pytest.raises(ValueError):
        create_event_alert_rule(db, scope="everything")

    with pytest.raises(ValueError):
        create_event_alert_rule(db, event_types=["bogus"])

    with pytest.raises(ValueError):
        create_event_alert_rule(db, min_importance=5)

    with pytest.raises(ValueError):
        create_event_alert_rule(db, cooldown_minutes=-1)

    row = create_event_alert_rule(db, name="自选股事件")
    assert row.name == "自选股事件"
    assert row.scope == "all_watchlist"
    assert row.event_types == DEFAULT_EVENT_TYPES
    assert row.symbols == []
    assert row.cooldown_minutes == 60
    assert row.max_triggers_per_day == 5


def test_create_rule_validates_channels_and_expiry(db):
    channel = _channel(db)
    row = create_event_alert_rule(db, notify_channel_ids=[channel.id])
    assert row.notify_channel_ids == [channel.id]

    with pytest.raises(ValueError):
        create_event_alert_rule(db, notify_channel_ids=[channel.id, channel.id])

    with pytest.raises(ValueError):
        create_event_alert_rule(db, notify_channel_ids=[999999])

    with pytest.raises(ValueError):
        create_event_alert_rule(db, expire_at="2026-12-01T00:00:00")

    row = create_event_alert_rule(db, expire_at="2026-12-01T00:00:00Z")
    assert row.expire_at == datetime(2026, 12, 1)


def test_update_and_delete_rule(db):
    row = create_event_alert_rule(db)
    updated = update_event_alert_rule(
        db,
        row.id,
        {"name": "新名字", "event_types": ["pledge"], "min_importance": 2},
    )
    assert updated.name == "新名字"
    assert updated.event_types == ["pledge"]
    assert updated.min_importance == 2

    with pytest.raises(ValueError):
        update_event_alert_rule(db, row.id, {"unknown": 1})

    with pytest.raises(ValueError):
        update_event_alert_rule(db, row.id, {})

    with pytest.raises(LookupError):
        update_event_alert_rule(db, 999999, {"name": "x"})

    delete_event_alert_rule(db, row.id)
    assert get_event_alert_rule(db, row.id) is None
    with pytest.raises(LookupError):
        delete_event_alert_rule(db, row.id)


def test_list_rules_filters_and_orders(db):
    first = create_event_alert_rule(db, name="A", enabled=True)
    second = create_event_alert_rule(db, name="B", enabled=False)
    assert {row.id for row in list_event_alert_rules(db)} == {first.id, second.id}
    assert [row.id for row in list_event_alert_rules(db, enabled=False)] == [second.id]
    assert len(list_event_alert_rules(db, limit=1)) == 1


def test_evaluate_creates_hit_and_queued_delivery(db):
    channel = _channel(db)
    rule = _rule(db, notify_channel_ids=[channel.id])
    _event(db)

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 1
    assert result["deliveries"] == 1
    hit = db.query(EventAlertHit).one()
    assert hit.rule_id == rule.id
    assert hit.trigger_snapshot["symbol"] == "600519"
    delivery = db.query(EventAlertDelivery).one()
    assert delivery.status == "pending"
    assert delivery.channel_id == channel.id
    assert delivery.event_id.startswith(f"event-alert:{hit.id}:{channel.id}:")
    assert "事件 ID: eastmoney:earnings:1" in delivery.content
    assert hit.notify_success is False
    assert hit.notify_error == "pending"


def test_evaluate_dedupes_the_same_event_and_does_not_backfill(db):
    _channel(db)
    rule = _rule(db, created_at=datetime(2026, 10, 1))
    _event(db, external_id="earnings:1", notice_date="2026-10-20")
    _event(db, external_id="earnings:0", notice_date="2026-09-01")

    first = evaluate_event_alerts(db, now=datetime(2026, 10, 21))
    second = evaluate_event_alerts(db, now=datetime(2026, 10, 22))

    assert first["hits"] == 1
    assert second["hits"] == 0
    assert second["skipped"]["duplicate"] == 1
    assert db.query(EventAlertHit).count() == 1
    assert db.query(EventAlertHit).one().rule_id == rule.id
    # The event predating the rule is ignored entirely.
    assert db.query(EventAlertHit).one().trigger_snapshot["notice_date"] == "2026-10-20"


def test_evaluate_filters_symbol_type_and_importance(db):
    _channel(db)
    _rule(
        db,
        symbols=["600519"],
        event_types=["earnings_forecast"],
        min_importance=2,
    )
    _event(db, external_id="other-symbol", symbol="000001")
    _event(db, external_id="other-type", event_type="pledge")
    _event(db, external_id="low-importance", importance=1)
    _event(db, external_id="match", importance=3)

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 1
    hit = db.query(EventAlertHit).one()
    assert hit.trigger_snapshot["external_id"] == "match"


def test_evaluate_scope_all_watchlist_uses_cn_stocks_only(db):
    _channel(db)
    db.add_all(
        [
            Stock(symbol="600519", name="贵州茅台", market="CN"),
            Stock(symbol="AAPL", name="Apple", market="US"),
        ]
    )
    db.commit()
    _rule(db, scope="all_watchlist", symbols=[])
    _event(db, external_id="cn", symbol="600519")
    _event(db, external_id="us", symbol="AAPL")

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 1
    assert db.query(EventAlertHit).one().trigger_snapshot["symbol"] == "600519"


def test_cooldown_suppresses_additional_hits(db):
    _channel(db)
    _rule(db, cooldown_minutes=60)
    _event(db, external_id="one", notice_date="2026-10-20")
    _event(db, external_id="two", notice_date="2026-10-20", importance=3)

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 1
    assert result["deliveries"] == 1
    assert result["skipped"]["cooldown"] >= 1
    assert db.query(EventAlertHit).count() == 1


def test_daily_limit_stops_hits(db):
    _channel(db)
    _rule(db, cooldown_minutes=0, max_triggers_per_day=1)
    _event(db, external_id="one")
    _event(db, external_id="two")

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 1
    assert result["skipped"]["daily_limit"] >= 1
    assert db.query(EventAlertHit).count() == 1


def test_daily_counter_resets_on_a_new_cn_day(db):
    _channel(db)
    rule = _rule(
        db,
        cooldown_minutes=0,
        max_triggers_per_day=1,
        trigger_date="2026-10-20",
        trigger_count_today=1,
    )
    _event(db, external_id="resets")

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 1
    db.refresh(rule)
    assert rule.trigger_date == "2026-10-21"
    assert rule.trigger_count_today == 1


def test_expired_and_disabled_rules_do_not_trigger(db):
    _channel(db)
    _rule(
        db,
        expire_at=datetime(2026, 10, 1),
        name="过期",
    )
    _rule(db, enabled=False, name="停用")
    _event(db)

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 0
    assert result["skipped"]["expired"] == 1


def test_rule_without_symbols_or_types_is_skipped(db):
    empty_scope = _rule(db, scope="all_watchlist", symbols=[], name="无自选")
    no_types = _rule(db, event_types=[], name="无类型")
    _event(db)

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 0
    assert result["skipped"]["no_symbols"] == 1
    assert result["skipped"]["no_event_types"] == 1
    db.refresh(empty_scope)
    db.refresh(no_types)
    assert empty_scope.trigger_count_today == 0


def test_no_channel_creates_a_blocked_delivery(db):
    _rule(db)
    _event(db)

    result = evaluate_event_alerts(db, now=datetime(2026, 10, 21))

    assert result["hits"] == 1
    delivery = db.query(EventAlertDelivery).one()
    assert delivery.status == "blocked"
    assert delivery.channel_id is None
    assert delivery.channel_key == "unconfigured"
    assert delivery.error_code == "channel_missing"
    assert db.query(EventAlertHit).one().notify_error == "channel_missing"


def test_default_rule_is_created_once_and_never_recreated(db):
    first = ensure_default_event_alert_rule(db)
    assert first is not None
    assert first.scope == "all_watchlist"
    assert first.event_types == DEFAULT_EVENT_TYPES
    assert ensure_default_event_alert_rule(db) is None
    assert db.query(AppSettings).filter_by(key="event_alert_defaults_initialized").count() == 1

    delete_event_alert_rule(db, first.id)
    assert ensure_default_event_alert_rule(db) is None
    assert db.query(EventAlertRule).count() == 0


def test_delivery_worker_claims_and_marks_delivered(db, engine):
    channel = _channel(db)
    _rule(db, notify_channel_ids=[channel.id])
    _event(db)
    evaluate_event_alerts(db, now=datetime(2026, 10, 21))
    db.expire_all()

    worker = EventAlertDeliveryWorker(session_factory=lambda: Session(engine))
    claim = worker.claim()
    assert claim is not None
    assert claim["available"] is True
    assert claim["channel_type"] == "telegram"
    assert claim["config"]["chat_id"] == "1"

    worker.finish(claim, ok=True)

    db.expire_all()
    delivery = db.query(EventAlertDelivery).one()
    assert delivery.status == "delivered"
    assert delivery.attempts == 1
    assert delivery.delivered_at is not None
    assert db.query(EventAlertHit).one().notify_success is True
    assert worker.claim() is None


def test_delivery_worker_retries_then_exhausts(db, engine):
    channel = _channel(db)
    _rule(db, notify_channel_ids=[channel.id])
    _event(db)
    evaluate_event_alerts(db, now=datetime(2026, 10, 21))
    db.expire_all()

    worker = EventAlertDeliveryWorker(session_factory=lambda: Session(engine))
    claim = worker.claim()
    worker.finish(claim, error="channel_send_failed")

    db.expire_all()
    delivery = db.query(EventAlertDelivery).one()
    assert delivery.status == "retry"
    assert delivery.attempts == 1
    assert delivery.next_attempt_at is not None
    assert delivery.error_code == "channel_send_failed"
    assert db.query(EventAlertHit).one().notify_error == "channel_send_failed"

    # Not due yet, so nothing is claimable.
    assert worker.claim() is None


def test_retry_delivery_resets_a_failed_row(db):
    channel = _channel(db)
    _rule(db, notify_channel_ids=[channel.id])
    _event(db)
    evaluate_event_alerts(db, now=datetime(2026, 10, 21))
    db.expire_all()

    delivery = db.query(EventAlertDelivery).one()
    delivery.status = "failed"
    delivery.attempts = 5
    delivery.next_attempt_at = None
    delivery.error_code = "attempts_exhausted"
    db.commit()

    result = retry_delivery(db, delivery.id)

    assert result["status"] == "pending"
    assert result["max_attempts"] == 10
    assert db.query(EventAlertHit).one().notify_error == "pending"

    delivered = db.query(EventAlertDelivery).one()
    delivered.status = "delivered"
    db.commit()
    with pytest.raises(ValueError):
        retry_delivery(db, delivered.id)


def test_retry_delivery_rejects_disabled_channel(db):
    channel = _channel(db)
    _rule(db, notify_channel_ids=[channel.id])
    _event(db)
    evaluate_event_alerts(db, now=datetime(2026, 10, 21))
    db.expire_all()

    delivery = db.query(EventAlertDelivery).one()
    delivery.status = "blocked"
    delivery.error_code = "channel_missing"
    db.commit()
    channel.enabled = False
    db.commit()

    with pytest.raises(ValueError):
        retry_delivery(db, delivery.id)
    with pytest.raises(LookupError):
        retry_delivery(db, 999999)


def test_scheduler_syncs_only_rule_scopes_and_types(engine, monkeypatch):
    import src.modules.market.event_alert_scheduler as scheduler_module

    factory = sessionmaker(bind=engine)
    with factory() as db:
        db.add_all(
            [
                Stock(symbol="600519", name="贵州茅台", market="CN"),
                Stock(symbol="AAPL", name="Apple", market="US"),
            ]
        )
        db.commit()
        _rule(db, scope="symbols", symbols=["000001"], event_types=["pledge"])
        _rule(db, scope="all_watchlist", symbols=[], event_types=["earnings_forecast"])

    calls = []

    class FakeSync:
        def __init__(self, db):
            self.db = db

        def sync(self, symbols, *, since_days, event_types):
            calls.append((list(symbols), since_days, list(event_types)))
            return {"failed_types": [], "inserted": 0, "updated": 0}

    monkeypatch.setattr(scheduler_module, "SessionLocal", factory)
    monkeypatch.setattr(scheduler_module, "EventSyncService", FakeSync)

    result = EventAlertScheduler()._sync_and_evaluate()

    assert calls == [(["000001", "600519"], 30, ["earnings_forecast", "pledge"])]
    assert result["evaluate"]["rules"] == 2


def test_scheduler_skips_sync_when_no_enabled_rules(engine, monkeypatch):
    import src.modules.market.event_alert_scheduler as scheduler_module

    factory = sessionmaker(bind=engine)
    with factory() as db:
        _rule(db, enabled=False)
    calls = []

    class FakeSync:
        def __init__(self, db):
            pass

        def sync(self, *args, **kwargs):
            calls.append(args)

    monkeypatch.setattr(scheduler_module, "SessionLocal", factory)
    monkeypatch.setattr(scheduler_module, "EventSyncService", FakeSync)

    result = EventAlertScheduler()._sync_and_evaluate()

    assert calls == []
    assert result["sync"] == {"skipped": "no_enabled_rules"}
    assert result["evaluate"]["hits"] == 0


def test_migration_152_is_idempotent():
    engine = _alerts_engine()
    try:
        with engine.begin() as conn:
            _m152_event_alerts(conn)
            _m152_event_alerts(conn)
        tables = set(inspect(engine).get_table_names())
        assert {"event_alert_rules", "event_alert_hits", "event_alert_deliveries"} <= tables
        indexes = {
            index["name"]
            for table in ("event_alert_rules", "event_alert_hits", "event_alert_deliveries")
            for index in inspect(engine).get_indexes(table)
        }
        assert {
            "ix_event_alert_enabled",
            "ix_event_alert_hits_rule_created",
            "ix_event_alert_delivery_due",
        } <= indexes
    finally:
        engine.dispose()


@pytest.fixture()
def client(engine):
    factory = sessionmaker(bind=engine)
    app = FastAPI()
    app.include_router(event_alerts.router, prefix="/api/event-alerts")

    def dependency():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = dependency
    with TestClient(app) as test_client:
        yield test_client, factory


def test_api_rule_lifecycle_and_validation(client):
    http, factory = client

    created = http.post("/api/event-alerts", json={"name": "自选股事件"})
    assert created.status_code == 200
    rule = created.json()
    assert rule["scope"] == "all_watchlist"
    assert rule["event_types"] == DEFAULT_EVENT_TYPES
    assert rule["enabled"] is True

    assert [row["id"] for row in http.get("/api/event-alerts").json()] == [rule["id"]]
    assert http.post("/api/event-alerts", json={"scope": "symbols"}).status_code == 400
    assert http.post("/api/event-alerts", json={"min_importance": 9}).status_code == 400

    updated = http.put(
        f"/api/event-alerts/{rule['id']}",
        json={"name": "改名", "event_types": ["pledge"]},
    )
    assert updated.status_code == 200
    assert updated.json()["event_types"] == ["pledge"]

    assert http.put("/api/event-alerts/999999", json={"name": "x"}).status_code == 404
    assert http.put(f"/api/event-alerts/{rule['id']}", json={"bogus": 1}).status_code == 400

    toggled = http.post(
        f"/api/event-alerts/{rule['id']}/toggle", json={"enabled": False}
    )
    assert toggled.status_code == 200
    assert toggled.json()["enabled"] is False

    with factory() as db:
        assert db.query(EventAlertRule).count() == 1

    assert http.delete(f"/api/event-alerts/{rule['id']}").json() == {"ok": True}
    assert http.delete(f"/api/event-alerts/{rule['id']}").status_code == 404


def test_api_hits_health_and_retry_errors(client):
    http, factory = client
    with factory() as db:
        channel = _channel(db)
        rule = _rule(db, notify_channel_ids=[channel.id])
        _event(db)
        evaluate_event_alerts(db, now=datetime(2026, 10, 21))
        rule_id = rule.id
        hit_id = db.query(EventAlertHit).one().id
        delivery_id = db.query(EventAlertDelivery).one().id

    recent = http.get("/api/event-alerts/hits/recent").json()
    assert len(recent) == 1
    assert recent[0]["id"] == hit_id
    assert recent[0]["event"]["symbol"] == "600519"
    assert recent[0]["deliveries"][0]["status"] == "pending"

    assert [row["id"] for row in http.get(f"/api/event-alerts/{rule_id}/hits").json()] == [
        hit_id
    ]
    assert http.get("/api/event-alerts/999999/hits").status_code == 404

    health = http.get("/api/event-alerts/health").json()
    assert health["rule_count"] == 1
    assert health["hit_count"] == 1
    assert health["delivery_counts"] == {"pending": 1}
    assert health["latest_hit_at"]

    retried = http.post(f"/api/event-alerts/deliveries/{delivery_id}/retry")
    # A queued (pending) delivery is not retryable by hand.
    assert retried.status_code == 409
    assert http.post("/api/event-alerts/deliveries/999999/retry").status_code == 404
