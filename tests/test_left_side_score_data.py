from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.modules.strategy.left_side import score_data, workflows
from src.modules.strategy.left_side.scheduler import LeftSideStrategyScheduler
from src.modules.strategy.left_side import scheduler as left_side_scheduler
from src.platform.marketdata.collectors.kline_collector import KlineData, TechnicalIndicators
from src.platform.persistence.database import Base
from src.platform.persistence.models import LeftSideRankingItem, LeftSideRankingSnapshot


@dataclass
class _Flow:
    symbol: str = "600001"
    name: str = "测试股"
    main_net_inflow: float | None = 1000
    main_net_inflow_pct: float | None = 2.5
    super_net_inflow: float | None = 300
    big_net_inflow: float | None = 200
    mid_net_inflow: float | None = 100
    small_net_inflow: float | None = 400
    main_net_5d: float | None = 2500
    date: str = "2026-12-16"
    source: str = "eastmoney"


def _fake_financial_prefill(symbol, signal_date, *, baostock_module):
    assert signal_date == "2026-12-16"
    assert baostock_module is False
    values = {
        "annual_net_profit": 100,
        "ttm_net_profit": 90,
        "consolidated_ttm_net_profit": 100,
        "adjusted_ttm_net_profit": 80,
        "operating_cash_flow_ttm": 100,
        "debt_ratio": 60,
        "debt_peer_percentile": 40,
        "debt_peer_count": 12,
        "debt_peer_sample_mode": "full",
        "industry_group": "制造业",
        "report_period": "2026-09-30",
        "announcement_at": "2026-10-31",
        "audit_opinion": "标准无保留意见",
        "unrestricted_cash": None,
        "short_term_debt": None,
        "source_metadata": {"signal_date": signal_date, "secondary_provider": {"status": "not_requested"}},
    }
    return {
        "financial_status": "needs_review",
        "financial_source": "AKShare / 测试财报",
        "financial_evidence_url": "https://example.test/financials",
        "financial_evidence": "截至信号日的公开财报预填，需人工核验。",
        "financial_data": values,
        "missing_fields": ["unrestricted_cash", "short_term_debt"],
        "warnings": [],
    }


def _setup_snapshot(engine):
    with Session(engine) as db:
        db.add(LeftSideRankingSnapshot(
            id="snapshot-1", status="succeeded", phase="published", signal_date="2026-12-16",
            parameters={"trigger_source": "schedule"},
        ))
        for symbol, rank in (("600001", 90.0), ("600002", 80.0)):
            db.add(LeftSideRankingItem(
                snapshot_id="snapshot-1", symbol=symbol, name=f"测试{symbol}", signal_date="2026-12-16",
                signal_close=10, pe_ttm=12, low_composite=rank, low_60=70, low_250=65,
                drawdown_10=5, drawdown_30=8, drawdown_90=12, data_source="fixture kline",
            ))
        db.commit()


def test_daily_score_enrichment_freezes_point_in_time_inputs(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    _setup_snapshot(engine)
    monkeypatch.setattr(score_data, "SessionLocal", lambda: Session(engine))
    monkeypatch.setattr(score_data.financial_data, "fetch_financial_prefill", _fake_financial_prefill)

    class _Collector:
        def __init__(self, market):
            pass

        def get_klines(self, symbol, days, *, required_date=None, retry_missing=False):
            assert required_date == "2026-12-16"
            start = date(2026, 10, 8)
            return [
                KlineData(
                    date=(start + timedelta(days=index)).isoformat(),
                    open=10 + index / 100,
                    close=10 + index / 100,
                    high=10.5 + index / 100,
                    low=9.5 + index / 100,
                    volume=1000 + index * 2,
                    source="test-kline",
                )
                for index in range(70)
            ]

        def get_technical_indicators(self, *, klines):
            assert klines[-1].date == "2026-12-16"
            return TechnicalIndicators(ma5=12.5, rsi6=55.0, volume_ratio=1.2)

    monkeypatch.setattr(score_data, "KlineCollector", _Collector)
    monkeypatch.setattr(
        score_data,
        "get_market_data",
        lambda: SimpleNamespace(capital_flow=lambda symbol, market, required_date: _Flow(symbol=symbol)),
    )

    result = score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)
    assert result == {
        "snapshot_id": "snapshot-1", "status": "completed", "candidate_count": 2,
        "saved_count": 2, "earnings_available": 2, "trend_available": 2, "capital_flow_available": 2,
        "retryable_count": 0, "retry_exhausted_count": 0,
    }

    with Session(engine) as db:
        item = db.query(LeftSideRankingItem).filter_by(snapshot_id="snapshot-1", symbol="600001").one()
        assert item.score_data["signal_date"] == "2026-12-16"
        assert item.score_data["earnings"]["financial_data"]["report_period"] == "2026-09-30"
        assert item.score_data["trend_flow"]["technical"]["source"] == "test-kline"
        assert item.score_data["trend_flow"]["capital_flow"]["values"]["main_net_5d"] == 2500

        candidates, symbols = workflows._boards_payload(db, db.get(LeftSideRankingSnapshot, "snapshot-1"), ["600001"])
        assert symbols == ["600001"]
        assert candidates[0]["financial_data_mode"] == "automatic_prefill"
        assert candidates[0]["financial_quality_status"] == "single_source_estimate"
        assert candidates[0]["financial_quality_score"] is not None
        assert candidates[0]["score_data"]["trend_flow"]["technical"]["indicators"]["ma5"] == 12.5
        assert candidates[0]["score_data"]["earnings_prefill"]["report_period"] == "2026-09-30"
        assert "financial_data" not in candidates[0]["score_data"]["earnings_prefill"]
        assert "trend_flow_data" not in candidates[0]
        basis = workflows._score_data_basis(candidates[0], {"market_data_source": "fixture kline"})["trend_flow_score"]
        assert "technical_ma5" in basis["available_fields"]
        assert "flow_main_net_inflow" in basis["available_fields"]
        assert "technical_indicator_source|test-kline" in basis["sources"]
        assert "capital_flow_source|eastmoney" in basis["sources"]
        assert basis["values"]["capital_flow_observed_date"] == "2026-12-16"
        assert basis["not_provided_fields"] == []

    # A retry for the same snapshot reuses complete frozen inputs.
    calls = []
    original = score_data._financial_data
    monkeypatch.setattr(score_data, "_financial_data", lambda *args: (calls.append(args), original(*args))[1])
    assert score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)["status"] == "reused"
    assert not calls
    engine.dispose()


def test_capital_flow_rejects_data_from_another_trade_date(monkeypatch):
    monkeypatch.setattr(score_data, "get_market_data", lambda: SimpleNamespace(capital_flow=lambda *args, **kwargs: _Flow(date="2026-12-15")))
    result = score_data._capital_flow_data("600001", "2026-12-16")
    assert result["status"] == "stale"
    assert result["available_fields"] == []
    assert result["values"] == {}
    assert "main_net_inflow" in result["missing_fields"]
    assert "signal_date_mismatch" in result["missing_fields"]
    basis = workflows._score_data_basis({
        "score_data": {
            "trend_flow": {
                "signal_date": "2026-12-16",
                "technical": {"missing_fields": ["signal_date_bar"]},
                "capital_flow": result,
            },
        },
    })["trend_flow_score"]
    assert "flow_signal_date_mismatch" in basis["missing_fields"]
    assert "technical_signal_date_bar" in basis["missing_fields"]


def test_capital_flow_marks_missing_core_field_unavailable_and_retryable(monkeypatch):
    flow = _Flow(main_net_inflow=None, date="2026-12-16")
    monkeypatch.setattr(score_data, "get_market_data", lambda: SimpleNamespace(capital_flow=lambda *args, **kwargs: flow))

    result = score_data._capital_flow_data("600001", "2026-12-16")

    assert result["status"] == "unavailable"
    assert result["available_fields"] == []
    assert result["values"] == {}
    assert "main_net_inflow_missing" in result["missing_fields"]
    assert result["retryable"] is True


def test_trend_flow_status_is_partial_when_only_technical_data_is_current(monkeypatch):
    monkeypatch.setattr(score_data, "_technical_data", lambda *args, **kwargs: {
        "status": "available", "available_fields": ["ma5"], "missing_fields": [], "indicators": {"ma5": 10.0},
    })
    monkeypatch.setattr(score_data, "_capital_flow_data", lambda *args, **kwargs: {
        "status": "stale", "available_fields": [], "missing_fields": ["main_net_inflow"], "values": {},
    })

    result = score_data._collect_market_inputs("600001", "2026-12-16")
    assert score_data._trend_flow_status(result["technical"], result["capital_flow"]) == "partial"


def test_sina_unsupported_flow_fields_are_visible_in_score_basis(monkeypatch):
    flow = SimpleNamespace(
        source="sina", date="2026-12-16", main_net_inflow=100, main_net_inflow_pct=1.2,
        super_net_inflow=20, main_net_5d=200, big_net_inflow=None, mid_net_inflow=None,
        small_net_inflow=None,
    )
    monkeypatch.setattr(score_data, "get_market_data", lambda: SimpleNamespace(capital_flow=lambda *args, **kwargs: flow))
    capital_flow = score_data._capital_flow_data("600001", "2026-12-16")
    candidate = {"score_data": {"trend_flow": {"signal_date": "2026-12-16", "technical": {}, "capital_flow": capital_flow}}}

    basis = workflows._score_data_basis(candidate)["trend_flow_score"]
    assert "flow_big_net_inflow" in basis["not_provided_fields"]
    assert "flow_mid_net_inflow" in basis["not_provided_fields"]
    assert "flow_small_net_inflow" in basis["not_provided_fields"]


def test_technical_data_requires_a_bar_on_the_snapshot_signal_date(monkeypatch):
    class _StaleCollector:
        def __init__(self, market):
            pass

        def get_klines(self, symbol, days, *, required_date=None, retry_missing=False):
            assert required_date == "2026-12-16"
            return [KlineData("2026-12-15", 10, 10, 11, 9, 1000, source="test-kline")]

    monkeypatch.setattr(score_data, "KlineCollector", _StaleCollector)
    result = score_data._technical_data("600001", "2026-12-16")
    assert result["status"] == "unavailable"
    assert result["available_fields"] == []
    assert "signal_date_bar" in result["missing_fields"]


def test_same_snapshot_retries_only_transient_missing_components(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    _setup_snapshot(engine)
    monkeypatch.setattr(score_data, "SessionLocal", lambda: Session(engine))

    financial_calls = {"600001": 0, "600002": 0}
    market_calls = {"technical": 0, "flow": 0}

    def intermittent_prefill(symbol, signal_date, *, baostock_module):
        financial_calls[symbol] += 1
        if financial_calls[symbol] == 1:
            raise RuntimeError("temporary source failure")
        return _fake_financial_prefill(symbol, signal_date, baostock_module=baostock_module)

    monkeypatch.setattr(score_data.financial_data, "fetch_financial_prefill", intermittent_prefill)

    def technical(symbol, signal_date, *, retry_missing=False):
        market_calls["technical"] += 1
        return {
            "status": "available", "signal_date": signal_date, "available_fields": ["ma5"],
            "missing_fields": [], "indicators": {"ma5": 10.0}, "retryable": False,
        }

    def flow(symbol, signal_date, *, retry_missing=False):
        market_calls["flow"] += 1
        return {
            "status": "available", "signal_date": signal_date, "observed_date": signal_date,
            "source": "eastmoney", "available_fields": ["main_net_inflow"], "missing_fields": [],
            "not_provided_fields": [], "values": {"main_net_inflow": 1}, "retryable": False,
        }

    monkeypatch.setattr(score_data, "_technical_data", technical)
    monkeypatch.setattr(score_data, "_capital_flow_data", flow)

    first = score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)
    assert first["status"] == "partial" and first["retryable_count"] == 2
    assert financial_calls == {"600001": 1, "600002": 1}
    assert market_calls == {"technical": 2, "flow": 2}

    second = score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)
    assert second["status"] == "completed" and second["retryable_count"] == 0
    assert financial_calls == {"600001": 2, "600002": 2}
    assert market_calls == {"technical": 2, "flow": 2}

    assert score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)["status"] == "reused"
    assert financial_calls == {"600001": 2, "600002": 2}
    engine.dispose()


def test_same_snapshot_stops_after_one_retry_and_reports_exhausted_components(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    _setup_snapshot(engine)
    monkeypatch.setattr(score_data, "SessionLocal", lambda: Session(engine))

    calls = {"600001": 0, "600002": 0}

    def unavailable_prefill(symbol, signal_date, *, baostock_module):
        calls[symbol] += 1
        raise RuntimeError("source remains unavailable")

    monkeypatch.setattr(score_data.financial_data, "fetch_financial_prefill", unavailable_prefill)
    monkeypatch.setattr(score_data, "_collect_market_inputs", lambda *args, **kwargs: {
        "technical": {"status": "available", "available_fields": ["ma5"], "retryable": False},
        "capital_flow": {"status": "available", "available_fields": ["main_net_inflow"], "retryable": False},
    })

    first = score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)
    second = score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)
    third = score_data.enrich_snapshot_score_inputs("snapshot-1", max_candidates=2)

    assert first["retryable_count"] == 2
    assert second["retryable_count"] == 0
    assert second["retry_exhausted_count"] == 2
    assert second["status"] == "partial"
    assert third["status"] == "partial"
    assert third["retry_exhausted_count"] == 2
    assert calls == {"600001": 2, "600002": 2}
    engine.dispose()


def test_daily_scheduler_enriches_snapshot_before_submitting_report(monkeypatch):
    events = []
    scheduler = LeftSideStrategyScheduler()
    monkeypatch.setattr(left_side_scheduler.trading_calendar, "is_trading_day", lambda market: True)
    monkeypatch.setattr(left_side_scheduler.rankings, "start_snapshot", lambda *, trigger_source: {"snapshot_id": "snapshot-1"})

    async def wait_for_snapshot(snapshot_id):
        events.append(("snapshot", snapshot_id))
        return "succeeded", ""

    monkeypatch.setattr(scheduler, "_wait_for_snapshot", wait_for_snapshot)
    monkeypatch.setattr(left_side_scheduler.score_data, "enrich_snapshot_score_inputs", lambda snapshot_id: (events.append(("enrich", snapshot_id)) or {"candidate_count": 30, "status": "completed"}))
    monkeypatch.setattr(left_side_scheduler.workflows, "generate_ai_report", lambda snapshot_id: (events.append(("report", snapshot_id)) or {"report_id": "report-1", "status": "queued"}))

    asyncio.run(scheduler._run_daily_refresh())
    assert events == [("snapshot", "snapshot-1"), ("enrich", "snapshot-1"), ("report", "snapshot-1")]


def test_scheduler_registers_0800_job_in_configured_timezone(monkeypatch):
    registered = []

    class _FakeScheduler:
        def __init__(self, timezone):
            self.timezone = timezone
            self.jobs = []

        def add_job(self, function, trigger, **options):
            self.jobs.append((function, trigger, options))

        def start(self):
            pass

    monkeypatch.setattr(left_side_scheduler, "AsyncIOScheduler", _FakeScheduler)
    monkeypatch.setattr("src.platform.scheduling.scheduler_registry.register", lambda name, scheduler: registered.append((name, scheduler)))
    scheduler = LeftSideStrategyScheduler(timezone="Asia/Shanghai")
    scheduler.start()

    assert scheduler.scheduler.timezone == "Asia/Shanghai"
    daily_job = next(job for job in scheduler.scheduler.jobs if job[2]["id"] == "left_side_daily_refresh_and_analysis")
    monitor_job = next(job for job in scheduler.scheduler.jobs if job[2]["id"] == "left_side_simulation_live_pe_add_monitor")
    function, trigger, options = daily_job
    assert function == scheduler._run_daily_refresh
    assert trigger == "cron"
    assert (options["hour"], options["minute"]) == (8, 0)
    assert options["max_instances"] == 1
    monitor_function, monitor_trigger, monitor_options = monitor_job
    assert monitor_function == scheduler._run_live_addition_monitor
    assert monitor_trigger == "interval"
    assert monitor_options["seconds"] == 60
    assert monitor_options["max_instances"] == 1
    assert registered == [("left_side_strategy", scheduler.scheduler)]


def test_daily_scheduler_skips_non_trading_days_without_snapshot(monkeypatch):
    scheduler = LeftSideStrategyScheduler()
    monkeypatch.setattr(left_side_scheduler.trading_calendar, "is_trading_day", lambda market: False)
    monkeypatch.setattr(left_side_scheduler.rankings, "start_snapshot", lambda **kwargs: (_ for _ in ()).throw(AssertionError("must not start on a non-trading day")))

    asyncio.run(scheduler._run_daily_refresh())
    assert scheduler._running is False


def test_daily_scheduler_still_submits_report_when_enrichment_fails(monkeypatch):
    events = []
    scheduler = LeftSideStrategyScheduler()
    monkeypatch.setattr(left_side_scheduler.trading_calendar, "is_trading_day", lambda market: True)
    monkeypatch.setattr(left_side_scheduler.rankings, "start_snapshot", lambda *, trigger_source: {"snapshot_id": "snapshot-1"})

    async def wait_for_snapshot(snapshot_id):
        return "partial", ""

    def fail_enrichment(snapshot_id):
        events.append(("enrich", snapshot_id))
        raise RuntimeError("fixture source unavailable")

    monkeypatch.setattr(scheduler, "_wait_for_snapshot", wait_for_snapshot)
    monkeypatch.setattr(left_side_scheduler.score_data, "enrich_snapshot_score_inputs", fail_enrichment)
    monkeypatch.setattr(left_side_scheduler.workflows, "generate_ai_report", lambda snapshot_id: (events.append(("report", snapshot_id)) or {"status": "queued"}))

    asyncio.run(scheduler._run_daily_refresh())
    assert events == [("enrich", "snapshot-1"), ("report", "snapshot-1")]


def test_daily_scheduler_retries_same_snapshot_before_report(monkeypatch):
    events = []
    scheduler = LeftSideStrategyScheduler()
    monkeypatch.setattr(left_side_scheduler.trading_calendar, "is_trading_day", lambda market: True)
    monkeypatch.setattr(left_side_scheduler.rankings, "start_snapshot", lambda *, trigger_source: {"snapshot_id": "snapshot-1"})

    async def wait_for_snapshot(snapshot_id):
        return "succeeded", ""

    enrichment_results = iter([
        {"candidate_count": 1, "status": "partial", "retryable_count": 1},
        {"candidate_count": 1, "status": "completed", "retryable_count": 0, "retry_exhausted_count": 0},
    ])

    def enrich(snapshot_id):
        events.append(("enrich", snapshot_id))
        return next(enrichment_results)

    async def no_wait(_seconds):
        events.append(("retry_delay", 0))

    monkeypatch.setattr(scheduler, "_wait_for_snapshot", wait_for_snapshot)
    monkeypatch.setattr(left_side_scheduler.score_data, "enrich_snapshot_score_inputs", enrich)
    monkeypatch.setattr(left_side_scheduler.asyncio, "sleep", no_wait)
    monkeypatch.setattr(left_side_scheduler.workflows, "generate_ai_report", lambda snapshot_id: (events.append(("report", snapshot_id)) or {"status": "queued"}))

    asyncio.run(scheduler._run_daily_refresh())
    assert events == [
        ("enrich", "snapshot-1"),
        ("retry_delay", 0),
        ("enrich", "snapshot-1"),
        ("report", "snapshot-1"),
    ]
