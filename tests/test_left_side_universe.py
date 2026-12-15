"""Left-side ST/list-age universe filters and point-in-time industry grouping."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

from src.modules.strategy.left_side import financial_data
from src.modules.strategy.left_side.rankings import (
    _filter_new_listings,
    _resolve_universe_st,
)
from src.platform.persistence.migrations import _m153_left_side_universe_filters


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
            SimpleNamespace(symbol="600519", ipo_date="2001-08-27"),
            SimpleNamespace(symbol="301999", ipo_date="2026-01-01"),
            SimpleNamespace(symbol="688999", ipo_date="2025-11-13"),
        ]
    )
    eligible = [
        _item("600519", "贵州茅台"),
        _item("301999", "新股"),
        _item("688999", "一年内"),
        _item("000001", "平安银行"),
    ]

    kept, excluded, source = _filter_new_listings(
        provider, eligible, "2026-11-12", 365
    )

    assert [item["symbol"] for item in kept] == ["600519", "000001"]
    assert excluded == 2
    assert source == "baostock"


def test_listing_source_failure_keeps_all_symbols():
    class Broken(_Provider):
        def listing_info(self, symbols, *, market="CN"):
            raise RuntimeError("baostock down")

    eligible = [_item("301999", "新股")]
    kept, excluded, source = _filter_new_listings(
        Broken(), eligible, "2026-11-12", 365
    )

    assert kept == eligible
    assert excluded == 0
    assert source == "unavailable"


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
