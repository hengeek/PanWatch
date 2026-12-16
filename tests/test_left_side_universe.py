"""Left-side ST/list-age universe filters and point-in-time industry grouping."""

from __future__ import annotations

from concurrent.futures import Future
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

from src.modules.strategy.left_side import financial_data
from src.modules.strategy.left_side.workflows import backtest_readiness
from src.modules.strategy.left_side.rankings import (
    _filter_new_listings,
    _resolve_universe_st,
)
from src.platform.persistence.migrations import (
    _m153_left_side_universe_filters,
    _m156_left_side_delisted_filter_count,
    _m157_left_side_active_catalog_filter_count,
)
from src.platform.marketdata import stock_list


class _Provider:
    def __init__(self, st=None, listings=None, st_error=None):
        self._st = st or []
        self._listings = listings or []
        self._st_error = st_error

    def st_symbols(self):
        if self._st_error:
            raise self._st_error
        return self._st

    def listing_info(self, symbols, *, market="CN"):
        wanted = set(symbols)
        return [row for row in self._listings if row.symbol in wanted]


def _item(symbol: str, name: str) -> dict:
    return {"symbol": symbol, "name": name}


def test_st_symbols_use_authoritative_list_and_record_source():
    provider = _Provider(
        st=[
            SimpleNamespace(symbol="000004", observed_at="2026-11-10"),
            SimpleNamespace(symbol="000005", observed_at="2026-11-11"),
        ]
    )
    universe = [_item("600519", "贵州茅台"), _item("000004", "ST国华"), _item("000006", "退市中新")]

    excluded, source, observed = _resolve_universe_st(provider, universe)

    assert excluded == {"000004", "000005"}
    assert source == "baostock_name"
    assert observed == "2026-11-11"


def test_st_symbols_fall_back_to_names_and_mark_source():
    provider = _Provider(st_error=RuntimeError("source down"))
    universe = [_item("600519", "贵州茅台"), _item("000004", "ST国华"), _item("000006", "退市中新")]

    excluded, source, observed = _resolve_universe_st(provider, universe)

    assert excluded == {"000004", "000006"}
    assert source == "name_fallback"
    assert observed == ""


def test_empty_authoritative_list_falls_back_to_names():
    universe = [_item("000004", "*ST国华")]
    excluded, source, _ = _resolve_universe_st(_Provider(st=[]), universe)
    assert excluded == {"000004"}
    assert source == "name_fallback"


def test_new_listings_are_excluded_and_missing_dates_are_kept():
    provider = _Provider(
        listings=[
            SimpleNamespace(symbol="600519", ipo_date="2001-08-27", status="listed"),
            SimpleNamespace(symbol="301999", ipo_date="2026-01-01", status="listed"),
            SimpleNamespace(symbol="688999", ipo_date="2025-11-13", status="listed"),
            SimpleNamespace(symbol="600002", ipo_date="1993-01-01", out_date="2006-04-21", status="delisted"),
            SimpleNamespace(symbol="601028", ipo_date="2011-11-07", out_date="2025-05-27", status="listed"),
        ]
    )
    eligible = [
        _item("600519", "贵州茅台"),
        _item("301999", "新股"),
        _item("688999", "一年内"),
        _item("000001", "平安银行"),
        _item("600002", "齐鲁石化"),
        _item("601028", "玉龙股份"),
    ]

    kept, excluded_new, excluded_delisted, excluded_inactive, source = _filter_new_listings(
        provider, eligible, "2026-11-12", 365
    )

    assert [item["symbol"] for item in kept] == ["600519", "000001"]
    assert excluded_new == 2
    assert excluded_delisted == 2
    assert excluded_inactive == 0
    assert source == "baostock_partial"


def test_listing_source_failure_keeps_all_symbols():
    class Broken(_Provider):
        def listing_info(self, symbols, *, market="CN"):
            raise RuntimeError("baostock down")

    eligible = [_item("301999", "新股")]
    kept, excluded_new, excluded_delisted, excluded_inactive, source = _filter_new_listings(
        Broken(), eligible, "2026-11-12", 365
    )

    assert kept == eligible
    assert excluded_new == 0
    assert excluded_delisted == 0
    assert excluded_inactive == 0
    assert source == "unavailable"


def test_current_catalog_fallback_excludes_missing_sh_sz_but_keeps_bj(monkeypatch):
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    eligible = [
        _item("600519", "茅台"),
        _item("000001", "平安银行"),
        _item("600002", "目录中不存在的沪市代码"),
        _item("000002", "目录中不存在的深市代码"),
        _item("920001", "北交所未知代码"),
    ]
    monkeypatch.setattr(
        "src.modules.strategy.left_side.rankings.get_current_active_a_share_symbols",
        lambda: frozenset({"600519", "000001"}),
    )

    kept, excluded_new, excluded_delisted, excluded_inactive, source = _filter_new_listings(
        _Provider(), eligible, today, 365
    )

    assert [item["symbol"] for item in kept] == ["600519", "000001", "920001"]
    assert excluded_new == 0
    assert excluded_delisted == 0
    assert excluded_inactive == 2
    assert source == "akshare_active_catalog"


def test_current_catalog_fallback_is_not_used_for_historical_universe(monkeypatch):
    monkeypatch.setattr(
        "src.modules.strategy.left_side.rankings.get_current_active_a_share_symbols",
        lambda: (_ for _ in ()).throw(AssertionError("historical catalog lookup is unsafe")),
    )
    eligible = [_item("600002", "历史样本")]

    kept, excluded_new, excluded_delisted, excluded_inactive, source = _filter_new_listings(
        _Provider(), eligible, "2020-01-02", 365
    )

    assert kept == eligible
    assert (excluded_new, excluded_delisted, excluded_inactive) == (0, 0, 0)
    assert source == "historical_unknown"


def test_active_catalog_helper_validates_and_caches_results(monkeypatch):
    monkeypatch.setattr(stock_list, "_ACTIVE_CN_CATALOG_CACHE", None)
    monkeypatch.setattr(stock_list, "_MIN_ACTIVE_CN_CATALOG_SIZE", 3)
    calls = []
    rows = [
        {"symbol": symbol, "name": "股票", "market": "CN"}
        for symbol in ("600519", "000001", "920001")
    ]

    def fallback():
        calls.append(1)
        future = Future()
        future.set_result(rows)
        return future

    monkeypatch.setattr(stock_list, "_akshare_fallback", fallback)
    assert stock_list.get_current_active_a_share_symbols() == frozenset(
        {"600519", "000001", "920001"}
    )
    assert stock_list.get_current_active_a_share_symbols() == frozenset(
        {"600519", "000001", "920001"}
    )
    assert len(calls) == 1


def test_active_catalog_helper_rejects_incomplete_results(monkeypatch):
    monkeypatch.setattr(stock_list, "_ACTIVE_CN_CATALOG_CACHE", None)
    monkeypatch.setattr(stock_list, "_MIN_ACTIVE_CN_CATALOG_SIZE", 3)
    future = Future()
    future.set_result([{"symbol": "600519", "name": "股票", "market": "CN"}])
    monkeypatch.setattr(stock_list, "_akshare_fallback", lambda: future)

    assert stock_list.get_current_active_a_share_symbols() is None


def test_delisted_count_migration_is_repeatable():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                text("CREATE TABLE left_side_ranking_snapshots (id VARCHAR PRIMARY KEY)")
            )
            _m156_left_side_delisted_filter_count(conn)
            _m156_left_side_delisted_filter_count(conn)
            _m157_left_side_active_catalog_filter_count(conn)
            _m157_left_side_active_catalog_filter_count(conn)
        columns = {
            column["name"]
            for column in inspect(engine).get_columns("left_side_ranking_snapshots")
        }
        assert "excluded_delisted_count" in columns
        assert "excluded_inactive_catalog_count" in columns
    finally:
        engine.dispose()


def test_current_catalog_fallback_snapshots_are_rejected_for_historical_backtest(monkeypatch):
    monkeypatch.setattr("src.platform.scheduling.trading_calendar.calendar_known", lambda *_: True)
    monkeypatch.setattr("src.platform.scheduling.trading_calendar.is_trading_day", lambda *_: False)
    start = date(2025, 1, 1)
    snapshots = [
        SimpleNamespace(
            id=f"snapshot-{i}",
            status="succeeded",
            coverage_status="verified",
            listing_filter_source=("akshare_active_catalog" if i == 0 else "baostock"),
            signal_date=(start + timedelta(days=i)).isoformat(),
            coverage_as_of=(start + timedelta(days=i)).isoformat(),
            coverage_checked_by="operator",
            coverage_source="official",
            coverage_evidence_url="https://example.test/evidence",
            coverage_evidence="checked",
            coverage_expected_total=5000,
            universe_total=5000,
        )
        for i in range(30)
    ]

    class Query:
        def filter(self, *_):
            return self

        def all(self):
            return snapshots

    class DB:
        def query(self, *_):
            return Query()

    result = backtest_readiness(DB(), [row.id for row in snapshots])

    assert not result["ready"]
    assert any("当前 A 股目录补上市状态" in issue for issue in result["issues"])


def test_sw_industry_map_uses_latest_start_before_signal_date(monkeypatch):
    rows = [
        SimpleNamespace(symbol="600519", start_date="2014-01-01", l1_name="食品饮料", l2_name="白酒"),
        SimpleNamespace(symbol="600519", start_date="2024-06-01", l1_name="食品饮料", l2_name="饮料"),
        SimpleNamespace(symbol="600519", start_date="2027-01-01", l1_name="食品饮料", l2_name="未来分类"),
    ]
    monkeypatch.setattr(
        "src.platform.marketdata.marketdata_client.get_market_data",
        lambda: SimpleNamespace(industry_history=lambda as_of=None: rows),
    )
    financial_data._INDUSTRY_CACHE.clear()

    mapping = financial_data._sw_industry_map(date(2026, 11, 12))

    assert mapping == {"600519": "饮料"}


def test_sw_industry_map_falls_back_to_industry_code(monkeypatch):
    rows = [
        SimpleNamespace(
            symbol="600519", start_date="2014-01-01", industry_code="480301",
            l1_name="", l2_name="",
        ),
    ]
    monkeypatch.setattr(
        "src.platform.marketdata.marketdata_client.get_market_data",
        lambda: SimpleNamespace(industry_history=lambda as_of=None: rows),
    )
    financial_data._INDUSTRY_CACHE.clear()

    mapping = financial_data._sw_industry_map(date(2026, 11, 12))

    assert mapping == {"600519": "480301"}


def test_sw_industry_map_failure_returns_empty_and_does_not_raise(monkeypatch):
    def broken():
        raise RuntimeError("no source")

    monkeypatch.setattr(
        "src.platform.marketdata.marketdata_client.get_market_data", broken
    )
    financial_data._INDUSTRY_CACHE.clear()

    assert financial_data._sw_industry_map(date(2026, 11, 12)) == {}


def test_peer_metrics_prefers_signal_date_sw_industry():
    as_of = date(2025, 9, 1)
    debt_rows = [
        {
            "股票代码": "600519",
            "公告日期": "2025-08-01",
            "资产负债率": 20.0,
            "资产-货币资金": 100.0,
        },
        {
            "股票代码": "000001",
            "公告日期": "2025-08-01",
            "资产负债率": 40.0,
            "资产-货币资金": 50.0,
        },
    ]
    results_rows = [
        {
            "股票代码": "600519",
            "公告日期": "2025-08-01",
            "所处行业": "旧分类",
        },
        {
            "股票代码": "000001",
            "公告日期": "2025-08-01",
            "所处行业": "旧分类",
        },
    ]

    ratio, peers, percentile, cash, industry = financial_data._peer_metrics(
        "600519",
        date(2025, 6, 30),
        as_of,
        debt_rows,
        results_rows,
        {"600519": "白酒", "000001": "白酒"},
    )

    assert ratio == 20.0
    assert peers == 1
    assert percentile == 0.0  # candidate 20% is lower than the only peer at 40%
    assert cash == 100.0
    assert industry == "白酒"


def test_migration_153_is_idempotent():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    try:
        with engine.begin() as conn:
            conn.execute(
                text("CREATE TABLE left_side_ranking_snapshots (id VARCHAR PRIMARY KEY)")
            )
            _m153_left_side_universe_filters(conn)
            _m153_left_side_universe_filters(conn)
        columns = {
            column["name"]
            for column in inspect(engine).get_columns("left_side_ranking_snapshots")
        }
        assert {
            "excluded_new_listing_count",
            "universe_filter_source",
            "universe_filter_observed_at",
            "listing_filter_source",
        } <= columns
    finally:
        engine.dispose()
