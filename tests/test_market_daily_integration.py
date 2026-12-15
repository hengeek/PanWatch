"""盘后全市场日线的发现种子与回测截面接入。"""

from __future__ import annotations

import pytest

from marketdata import MarketBar
from src.platform.marketdata.models import MarketCode, StockData
from src.platform.scheduling import trading_calendar as tc


class _FakeQuery:
    def filter(self, *_args, **_kwargs):
        return self

    def all(self):
        return []


class _FakeSession:
    def query(self, *_args, **_kwargs):
        return _FakeQuery()

    def close(self):
        return None


class _FakeMarketData:
    def __init__(self, bars):
        self.bars = bars
        self.calls: list[tuple[str, tuple[str, ...] | None]] = []

    def market_daily(self, date, *, market="CN", symbols=None):
        self.calls.append((date, tuple(symbols) if symbols else None))
        return list(self.bars)


@pytest.fixture(autouse=True)
def _fixed_trade_date(monkeypatch):
    monkeypatch.setattr(tc, "latest_completed_trading_day", lambda market, dt=None: "2026-11-10")


@pytest.fixture(autouse=True)
def _fake_session(monkeypatch):
    import src.modules.strategy.entry_candidates as ec

    monkeypatch.setattr(ec, "SessionLocal", lambda: _FakeSession())


def test_load_market_daily_seed_inputs_maps_bars(monkeypatch):
    import src.modules.strategy.entry_candidates as ec

    fake = _FakeMarketData(
        [
            MarketBar(
                symbol="600519",
                date="2026-11-10",
                close=1710.0,
                prev_close=1705.0,
                volume=1000.0,
                turnover=1_710_000.0,
                trade_status="trading",
            ),
            MarketBar(symbol="000001", date="2026-11-10", close=None),
        ]
    )
    monkeypatch.setattr(ec, "get_market_data", lambda: fake)

    out = ec._load_market_daily_seed_inputs(
        market="CN", symbols=["600519", "000001"], limit=10
    )

    assert list(out) == ["CN:600519"]
    item = out["CN:600519"]
    assert item["quote_seed"]["current_price"] == 1710.0
    assert item["quote_seed"]["change_pct"] == pytest.approx(0.2933, abs=1e-4)
    assert item["quote_seed"]["turnover"] == 1_710_000.0
    assert item["meta"]["source"] == "market_scan_market_daily"
    assert item["meta"]["trade_date"] == "2026-11-10"
    assert item["meta"]["universe"] == "full_market"
    assert fake.calls == [("2026-11-10", None)]


def test_load_market_daily_seed_inputs_ranks_full_market_beyond_seed_symbols(monkeypatch):
    import src.modules.strategy.entry_candidates as ec

    fake = _FakeMarketData(
        [
            MarketBar(
                symbol="600519",
                date="2026-11-10",
                close=1710.0,
                prev_close=1705.0,
                volume=1000.0,
                turnover=1_710_000.0,
                trade_status="trading",
            ),
            MarketBar(
                symbol="300750",
                date="2026-11-10",
                close=250.0,
                prev_close=240.0,
                volume=5000.0,
                turnover=9_000_000.0,
                trade_status="trading",
            ),
        ]
    )
    monkeypatch.setattr(ec, "get_market_data", lambda: fake)

    out = ec._load_market_daily_seed_inputs(market="CN", symbols=["600519"], limit=1)

    # 种子池之外的全市场标的也应被消费,且全市场请求不带 symbols 过滤。
    assert list(out) == ["CN:300750"]
    assert out["CN:300750"]["meta"]["activity_score"] == pytest.approx(1.0)
    assert fake.calls == [("2026-11-10", None)]


def test_load_market_daily_seed_inputs_falls_back_to_seed_symbols(monkeypatch):
    import src.modules.strategy.entry_candidates as ec

    class _FallbackMarketData(_FakeMarketData):
        def market_daily(self, date, *, market="CN", symbols=None):
            self.calls.append((date, tuple(symbols) if symbols else None))
            if symbols is None:
                raise RuntimeError("full package unavailable")
            return list(self.bars)

    fake = _FallbackMarketData(
        [
            MarketBar(
                symbol="600519",
                date="2026-11-10",
                close=1710.0,
                prev_close=1705.0,
                volume=1000.0,
                turnover=1_710_000.0,
                trade_status="trading",
            )
        ]
    )
    monkeypatch.setattr(ec, "get_market_data", lambda: fake)

    out = ec._load_market_daily_seed_inputs(
        market="CN", symbols=["600519", "000001"], limit=10
    )

    assert list(out) == ["CN:600519"]
    assert out["CN:600519"]["meta"]["universe"] == "seed_symbols"
    assert fake.calls == [
        ("2026-11-10", None),
        ("2026-11-10", ("600519", "000001")),
    ]


def test_load_market_daily_seed_inputs_skips_other_markets(monkeypatch):
    import src.modules.strategy.entry_candidates as ec

    fake = _FakeMarketData([])
    monkeypatch.setattr(ec, "get_market_data", lambda: fake)

    assert ec._load_market_daily_seed_inputs(market="HK", symbols=["00700"], limit=5) == {}
    assert fake.calls == []


def test_market_scan_seed_prefers_market_daily_and_fills_names(monkeypatch):
    import src.modules.strategy.entry_candidates as ec

    fake = _FakeMarketData(
        [
            MarketBar(
                symbol="600519",
                date="2026-11-10",
                close=1710.0,
                prev_close=1705.0,
                volume=1000.0,
                turnover=1_710_000.0,
                trade_status="trading",
            )
        ]
    )
    monkeypatch.setattr(ec, "get_market_data", lambda: fake)
    monkeypatch.setattr(
        ec,
        "md_stock_data",
        lambda symbols, market: [
            StockData(
                symbol="600519",
                name="贵州茅台",
                market=MarketCode(market),
                current_price=1800.0,
                change_pct=1.2,
                change_amount=20.0,
                volume=999.0,
                turnover=1.0,
                open_price=1780.0,
                high_price=1820.0,
                low_price=1770.0,
                prev_close=1780.0,
            ),
            StockData(
                symbol="601318",
                name="中国平安",
                market=MarketCode(market),
                current_price=50.0,
                change_pct=-0.5,
                change_amount=-0.25,
                volume=2000.0,
                turnover=100_000.0,
                open_price=50.2,
                high_price=50.5,
                low_price=49.8,
                prev_close=50.25,
            ),
        ],
    )

    out = ec._load_market_scan_seed_inputs(market="CN", limit=15)

    assert out["CN:600519"]["stock_name"] == "贵州茅台"
    assert out["CN:600519"]["quote_seed"]["current_price"] == 1710.0
    assert out["CN:600519"]["meta"]["source"] == "market_scan_market_daily"
    assert out["CN:601318"]["quote_seed"]["current_price"] == 50.0
    assert out["CN:601318"]["meta"]["source"] == "market_scan_seed_universe"


def test_market_scan_seed_falls_back_when_daily_unavailable(monkeypatch):
    import src.modules.strategy.entry_candidates as ec

    monkeypatch.setattr(ec, "get_market_data", lambda: _FakeMarketData([]))
    monkeypatch.setattr(
        ec,
        "md_stock_data",
        lambda symbols, market: [
            StockData(
                symbol=symbols[0],
                name="",
                market=MarketCode(market),
                current_price=50.0,
                change_pct=0.0,
                change_amount=0.0,
                volume=1.0,
                turnover=2.0,
                open_price=50.0,
                high_price=50.0,
                low_price=50.0,
                prev_close=50.0,
            )
        ],
    )

    out = ec._load_market_scan_seed_inputs(market="CN", limit=15)

    symbol = ec.MARKET_SCAN_SEED_SYMBOLS["CN"][0]
    assert out[f"CN:{symbol}"]["quote_seed"]["current_price"] == 50.0
    assert out[f"CN:{symbol}"]["meta"]["source"] == "market_scan_seed_universe"


def test_load_market_snapshot_maps_tradable_bars(monkeypatch):
    import src.platform.marketdata.marketdata_client as mc
    from src.modules.strategy.backtest.data_adapter import load_market_snapshot

    class _Fake:
        def market_daily(self, date):
            assert date == "2026-11-10"
            return [
                MarketBar(
                    symbol="600519",
                    date=date,
                    open=1700.0,
                    high=1720.0,
                    low=1690.0,
                    close=1710.0,
                    volume=1000.0,
                    trade_status="trading",
                ),
                MarketBar(
                    symbol="000001",
                    date=date,
                    open=10.0,
                    high=10.0,
                    low=10.0,
                    close=10.0,
                    volume=0.0,
                    trade_status="suspended",
                ),
                MarketBar(symbol="600036", date=date, close=30.0),
            ]

    monkeypatch.setattr(mc, "get_market_data", lambda: _Fake())

    snapshot = load_market_snapshot("2026-11-10")

    assert set(snapshot) == {"600519", "000001"}
    assert snapshot["600519"].close == 1710.0
    assert snapshot["600519"].tradable is True
    assert snapshot["000001"].tradable is False


def test_load_market_factors_marks_universe_missing(monkeypatch):
    import src.platform.marketdata.marketdata_client as mc
    from src.modules.strategy.backtest import load_market_factors

    class _Fake:
        def market_daily(self, date):
            assert date == "2026-11-10"
            return [
                MarketBar(
                    symbol="600519",
                    date=date,
                    open=1700.0,
                    high=1720.0,
                    low=1690.0,
                    close=1710.0,
                    prev_close=1705.0,
                    volume=1000.0,
                    turnover=1_710_000.0,
                    trade_status="trading",
                ),
                MarketBar(
                    symbol="000001",
                    date=date,
                    open=10.0,
                    high=10.0,
                    low=10.0,
                    close=10.0,
                    prev_close=10.0,
                    volume=0.0,
                    turnover=0.0,
                    trade_status="suspended",
                ),
            ]

    monkeypatch.setattr(mc, "get_market_data", lambda: _Fake())

    factors = load_market_factors("2026-11-10", universe=["600519", "000001", "600036"])

    assert factors["600519"].is_tradable is True
    assert factors["600519"].change_pct == pytest.approx(0.2933, abs=1e-4)
    assert factors["000001"].trade_status == "suspended"
    assert factors["600036"].trade_status == "missing"
    assert factors["600036"].is_tradable is False


def test_load_market_snapshot_returns_empty_without_date_or_source(monkeypatch):
    import src.platform.marketdata.marketdata_client as mc
    from src.modules.strategy.backtest.data_adapter import load_market_snapshot

    class _Boom:
        def market_daily(self, date):
            raise RuntimeError("no package")

    assert load_market_snapshot("") == {}
    monkeypatch.setattr(mc, "get_market_data", lambda: _Boom())
    assert load_market_snapshot("2026-11-10") == {}
