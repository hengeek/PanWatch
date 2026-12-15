"""全市场单日横截面因子:纯函数排序、分位与缺失标记。"""

from __future__ import annotations

import pytest

from marketdata import MarketBar
from src.modules.strategy.market_factors import (
    MarketFactor,
    compute_market_factors,
    rank_market_factors,
)


def _bar(
    symbol: str,
    *,
    close: float | None = 10.0,
    prev_close: float | None = 10.0,
    high: float | None = 10.2,
    low: float | None = 9.8,
    turnover: float | None = 1000.0,
    volume: float | None = 100.0,
    status: str = "trading",
    date: str = "2026-11-10",
) -> MarketBar:
    return MarketBar(
        symbol=symbol,
        date=date,
        open=low,
        high=high,
        low=low,
        close=close,
        prev_close=prev_close,
        turnover=turnover,
        volume=volume,
        trade_status=status,
    )


def test_compute_market_factors_derives_cross_section_fields():
    factors = compute_market_factors(
        [
            _bar("600519", close=11.0, prev_close=10.0, high=11.5, low=9.5),
            _bar("000001", close=10.0, prev_close=10.0, turnover=2000.0),
        ]
    )

    first = factors["600519"]
    assert first.change_pct == pytest.approx(10.0)
    assert first.amplitude_pct == pytest.approx(20.0)
    assert first.close_position == pytest.approx((11.0 - 9.5) / (11.5 - 9.5))
    assert first.turnover_percentile == 0.0
    assert factors["000001"].turnover_percentile == 1.0
    assert factors["000001"].activity_score == pytest.approx(0.6)
    assert first.activity_score == pytest.approx(0.4)


def test_compute_market_factors_excludes_suspended_and_missing_from_percentiles():
    factors = compute_market_factors(
        [
            _bar("600519", turnover=1000.0),
            _bar("000001", close=None, volume=0.0, turnover=0.0, status="suspended"),
        ]
    )

    assert factors["600519"].turnover_percentile == 1.0
    assert factors["600519"].change_percentile == 1.0
    assert factors["000001"].activity_score == 0.0


def test_compute_market_factors_marks_universe_absent_symbols_missing():
    factors = compute_market_factors(
        [_bar("600519")],
        universe=["600519", "600036", ""],
        date="2026-11-10",
    )

    missing = factors["600036"]
    assert missing.symbol == "600036"
    assert missing.date == "2026-11-10"
    assert missing.close is None
    assert missing.trade_status == "missing"
    assert missing.is_tradable is False


def test_rank_market_factors_filters_and_orders():
    factors = compute_market_factors(
        [
            _bar("600519", turnover=1_000.0, high=10.0, low=9.0),
            _bar("300750", turnover=9_000.0, high=11.0, low=9.0),
            _bar("000001", turnover=5_000.0, high=10.1, low=10.0),
            _bar("600036", close=None, turnover=0.0, status="suspended"),
            _bar("601318", turnover=20_000.0, status="unknown"),
        ]
    )

    ranked = rank_market_factors(factors, limit=2)

    assert [factor.symbol for factor in ranked] == ["300750", "000001"]
    assert all(factor.is_tradable for factor in ranked)
    assert rank_market_factors(factors, limit=0) == []
    assert [
        factor.symbol
        for factor in rank_market_factors(factors, limit=10, min_turnover=6_000.0)
    ] == ["300750"]


def test_rank_market_factors_is_deterministic_for_ties():
    def factor(symbol: str) -> MarketFactor:
        return MarketFactor(
            symbol=symbol,
            date="2026-11-10",
            close=10.0,
            prev_close=10.0,
            change_pct=0.0,
            amplitude_pct=0.0,
            turnover=1000.0,
            volume=100.0,
            close_position=0.5,
            trade_status="trading",
            activity_score=0.5,
        )

    ranked = rank_market_factors(
        {"000002": factor("000002"), "000001": factor("000001")}, limit=2
    )

    assert [item.symbol for item in ranked] == ["000001", "000002"]


def test_compute_market_factors_ignores_bars_without_symbol_and_empty_input():
    assert compute_market_factors([]) == {}
    assert compute_market_factors([_bar("")]) == {}
