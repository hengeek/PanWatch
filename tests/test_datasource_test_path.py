"""数据源测试后端(quote/kline)切到 marketdata 包单源 Engine 的行为验证。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from marketdata import (
    Bar,
    ConsensusForecast,
    CorporateEvent,
    IndustryHistoryPoint,
    ListingInfo,
    MarketBar,
    Quote,
    Response,
    RiskWarningStock,
    ValuationPoint,
)
from src.modules.market.data_collector import DataCollectorManager


def _make_source(**kwargs):
    defaults = dict(
        name="测试源",
        type="quote",
        provider="tencent",
        config={},
        test_symbols=["600519"],
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


class TestQuoteSourceTestPath(unittest.IsolatedAsyncioTestCase):
    async def test_success_returns_items_and_count(self):
        """quote 测试:monkeypatch MarketData.quotes 返回固定数据,断言 count>0/items/无 error"""
        fixed_quotes = [
            Quote(
                symbol="600519",
                market="CN",
                current_price=1700.0,
                name="贵州茅台",
                change_pct=1.2,
            ),
        ]

        with mock.patch(
            "marketdata.MarketData.quotes",
            lambda self, symbols, *, market=None: fixed_quotes,
        ):
            manager = DataCollectorManager()
            source = _make_source(type="quote", provider="tencent", test_symbols=["600519"])
            result = await manager._test_quote_source(source, source.test_symbols)

        self.assertTrue(result.success)
        self.assertEqual(result.error, "")
        self.assertEqual(result.count, 1)
        self.assertEqual(
            result.data,
            [{"symbol": "600519", "name": "贵州茅台", "price": 1700.0, "change_pct": 1.2}],
        )

    async def test_unbacked_provider_returns_clean_error_not_raise(self):
        """quote 测试:provider 在包内无对应 vendor 应返回明确 error,不抛异常"""
        manager = DataCollectorManager()
        source = _make_source(
            type="quote", provider="not_a_real_vendor", test_symbols=["600519"]
        )
        result = await manager._test_quote_source(source, source.test_symbols)

        self.assertFalse(result.success)
        self.assertIn("not_a_real_vendor", result.error)
        self.assertEqual(result.count, 0)


class TestKlineSourceTestPath(unittest.IsolatedAsyncioTestCase):
    async def test_partial_results_include_symbol_level_errors(self):
        """kline 测试应保留无数据代码的原因,不能静默丢掉(例如 APPL 拼写错误)。"""
        fixed_bar = Bar(
            date="2026-07-16", open=1.1, close=1.2, high=1.3, low=1.0, volume=110.0
        )

        def fake_klines(self, symbol, *, market, days=120, min_count=1):
            return [fixed_bar] if symbol == "AAPL" else []

        with mock.patch("marketdata.MarketData.klines", fake_klines):
            manager = DataCollectorManager()
            source = _make_source(
                type="kline", provider="stooq", test_symbols=["AAPL", "APPL"]
            )
            result = await manager._test_kline_source(source, source.test_symbols)

        self.assertTrue(result.success)
        self.assertEqual(result.count, 1)
        self.assertEqual(
            result.errors,
            [{"symbol": "APPL", "market": "US", "error": "无数据"}],
        )

    def test_default_kline_symbols_cover_each_market_twice(self):
        """默认 K 线测试样本应覆盖 A/HK/US,每个市场两个代码。"""
        from src.modules.market.data_collector import DEFAULT_TEST_SYMBOLS_BY_MARKET, DEFAULT_TEST_SYMBOLS

        self.assertEqual(DEFAULT_TEST_SYMBOLS_BY_MARKET["CN"], ("600519", "601127"))
        self.assertEqual(DEFAULT_TEST_SYMBOLS_BY_MARKET["HK"], ("00700", "00386"))
        self.assertEqual(DEFAULT_TEST_SYMBOLS_BY_MARKET["US"], ("AAPL", "NVDA"))
        self.assertEqual(DEFAULT_TEST_SYMBOLS, ("600519", "601127", "00700", "00386", "AAPL", "NVDA"))

    def test_all_symbol_based_seed_tests_use_balanced_defaults(self):
        """通用源用三市场默认样本；覆盖面受限的备用源使用其覆盖代码。"""
        from server import DATA_SOURCE_SEEDS
        from src.modules.market.data_collector import DEFAULT_TEST_SYMBOLS

        for seed in DATA_SOURCE_SEEDS:
            if seed["test_symbols"]:
                if seed["type"] == "kline" and seed["provider"] == "ths":
                    self.assertEqual(seed["test_symbols"], ["920001"], seed["name"])
                    continue
                if seed["type"] == "news" and seed["provider"] == "szse":
                    self.assertEqual(seed["test_symbols"], ["000858"], seed["name"])
                    continue
                if seed["type"] == "margin" and seed["provider"] == "official_margin":
                    self.assertEqual(seed["test_symbols"], ["600519", "000858"], seed["name"])
                    continue
                if seed["type"] == "security_status" and seed["provider"] == "exchange_status":
                    self.assertEqual(seed["test_symbols"], ["920001"], seed["name"])
                    continue
                self.assertEqual(seed["test_symbols"], list(DEFAULT_TEST_SYMBOLS), seed["name"])

    async def test_empty_symbols_report_effective_defaults(self):
        """未配置 test_symbols 时,测试结果应返回实际使用的六个默认代码。"""
        fixed_bar = Bar(
            date="2026-07-16", open=1.1, close=1.2, high=1.3, low=1.0, volume=110.0
        )

        with mock.patch("marketdata.MarketData.klines", lambda *args, **kwargs: [fixed_bar]):
            manager = DataCollectorManager()
            source = _make_source(type="kline", provider="stooq", test_symbols=[])
            result = await manager.test_source(source)

        self.assertEqual(
            result.test_symbols,
            ["600519", "601127", "00700", "00386", "AAPL", "NVDA"],
        )

    async def test_success_returns_items_and_count(self):
        """kline 测试:monkeypatch MarketData.klines 返回固定数据,断言 count>0/items/无 error"""
        fixed_bars = [
            Bar(date="2026-07-15", open=1.0, close=1.1, high=1.2, low=0.9, volume=100.0),
            Bar(date="2026-07-16", open=1.1, close=1.2, high=1.3, low=1.0, volume=110.0),
        ]

        with mock.patch(
            "marketdata.MarketData.klines",
            lambda self, symbol, *, market, days=120, min_count=1: fixed_bars,
        ):
            manager = DataCollectorManager()
            source = _make_source(type="kline", provider="tencent", test_symbols=["600519"])
            result = await manager._test_kline_source(source, source.test_symbols)

        self.assertTrue(result.success)
        self.assertEqual(result.error, "")
        self.assertEqual(result.count, 1)
        self.assertEqual(
            result.data,
            [{"symbol": "600519", "last_close": 1.2, "last_date": "2026-07-16", "count": 2}],
        )

    async def test_unbacked_provider_returns_clean_error_not_raise(self):
        """kline 测试:provider 在包内无对应 vendor(如 tushare)应返回明确 error,不抛异常"""
        manager = DataCollectorManager()
        source = _make_source(type="kline", provider="tushare", test_symbols=["600519"])
        result = await manager._test_kline_source(source, source.test_symbols)

        self.assertFalse(result.success)
        self.assertIn("tushare", result.error)
        self.assertEqual(result.count, 0)


class TestValuationHistorySourceTestPath(unittest.IsolatedAsyncioTestCase):
    async def test_tests_only_cn_symbols_and_returns_latest_point(self):
        queried: list[str] = []

        def fake_valuation_history(self, symbol, *, market="CN", start_date=None, end_date=None):
            queried.append(symbol)
            return [
                ValuationPoint(date="2026-07-15", pe_ttm=20.0, source="baostock"),
                ValuationPoint(date="2026-07-16", pe_ttm=21.5, pb=3.2, source="baostock"),
            ]

        with mock.patch("marketdata.MarketData.valuation_history", fake_valuation_history):
            manager = DataCollectorManager()
            source = _make_source(
                type="valuation_history",
                provider="baostock",
                test_symbols=["AAPL", "600519", "601127"],
            )
            result = await manager._test_valuation_history_source(source)

        self.assertTrue(result.success)
        self.assertEqual(queried, ["600519", "601127"])
        self.assertEqual(result.count, 2)
        self.assertEqual(result.data[0], {
            "symbol": "600519", "date": "2026-07-16", "pe_ttm": 21.5, "pb": 3.2, "source": "baostock",
        })

    async def test_unbacked_provider_returns_clean_error(self):
        manager = DataCollectorManager()
        source = _make_source(type="valuation_history", provider="not_a_real_vendor", test_symbols=["600519"])
        result = await manager._test_valuation_history_source(source)

        self.assertFalse(result.success)
        self.assertIn("not_a_real_vendor", result.error)


class TestCorporateEventsSourceTestPath(unittest.IsolatedAsyncioTestCase):
    async def test_tests_first_cn_symbol_with_extended_window(self):
        queried: list[tuple[list[str], int]] = []

        def fake_corporate_events(self, symbols, *, market="CN", since_days=30, since_date=None, event_types=None):
            queried.append((list(symbols), since_days))
            return [
                CorporateEvent(
                    source="eastmoney",
                    external_id="earnings:1",
                    event_type="earnings_forecast",
                    symbol=symbols[0],
                    title="贵州茅台 业绩预告：预增",
                    notice_date="2026-10-20",
                    event_date="2026-09-30",
                    importance=3,
                    url="https://data.eastmoney.com/yjyg/",
                )
            ]

        with mock.patch("marketdata.MarketData.corporate_events", fake_corporate_events):
            manager = DataCollectorManager()
            source = _make_source(
                type="corporate_events",
                provider="eastmoney",
                test_symbols=["AAPL", "600519", "601127"],
            )
            result = await manager._test_corporate_events_source(source)

        self.assertTrue(result.success)
        self.assertEqual(queried, [(["600519"], 365)])
        self.assertEqual(result.data[0]["event_type"], "earnings_forecast")
        self.assertEqual(result.data[0]["notice_date"], "2026-10-20")

    async def test_unbacked_provider_returns_clean_error(self):
        manager = DataCollectorManager()
        source = _make_source(
            type="corporate_events", provider="not_a_real_vendor", test_symbols=["600519"]
        )
        result = await manager._test_corporate_events_source(source)

        self.assertFalse(result.success)
        self.assertIn("not_a_real_vendor", result.error)


class TestConsensusSourceTestPath(unittest.IsolatedAsyncioTestCase):
    async def test_returns_forecast_rows_for_first_cn_symbol(self):
        queried: list[str] = []

        def fake_consensus(self, symbol, *, market="CN"):
            queried.append(symbol)
            return [
                ConsensusForecast(symbol=symbol, fiscal_year=2026, eps_avg=5.5, analyst_count=12, source="ths", observed_at="now"),
                ConsensusForecast(symbol=symbol, fiscal_year=2027, eps_avg=6.1, analyst_count=12, source="ths", observed_at="now"),
            ]

        with mock.patch("marketdata.MarketData.consensus", fake_consensus):
            manager = DataCollectorManager()
            source = _make_source(
                type="consensus", provider="ths", test_symbols=["AAPL", "600519", "601127"]
            )
            result = await manager._test_consensus_source(source)

        self.assertTrue(result.success)
        self.assertEqual(queried, ["600519"])
        self.assertEqual(result.count, 2)
        self.assertEqual(result.data[0]["fiscal_year"], 2026)

    async def test_unbacked_provider_returns_clean_error(self):
        manager = DataCollectorManager()
        source = _make_source(type="consensus", provider="not_a_real_vendor", test_symbols=["600519"])
        result = await manager._test_consensus_source(source)

        self.assertFalse(result.success)
        self.assertIn("not_a_real_vendor", result.error)


class TestUniverseDataSourceTestPaths(unittest.IsolatedAsyncioTestCase):
    async def test_listing_info_queries_cn_symbols_only(self):
        queried: list[list[str]] = []

        def fake_listing(self, symbols, *, market="CN"):
            queried.append(list(symbols))
            return [
                ListingInfo(
                    symbol=symbols[0],
                    name="贵州茅台",
                    ipo_date="2001-08-27",
                    status="listed",
                    source="baostock",
                )
            ]

        with mock.patch("marketdata.MarketData.listing_info", fake_listing):
            manager = DataCollectorManager()
            source = _make_source(
                type="listing_info", provider="baostock", test_symbols=["AAPL", "600519", "601127"]
            )
            result = await manager._test_listing_info_source(source)

        self.assertTrue(result.success)
        self.assertEqual(queried, [["600519", "601127"]])
        self.assertEqual(result.data[0]["ipo_date"], "2001-08-27")

    async def test_listing_info_rejects_unbacked_provider(self):
        manager = DataCollectorManager()
        source = _make_source(type="listing_info", provider="not_a_real_vendor", test_symbols=["600519"])
        result = await manager._test_listing_info_source(source)
        self.assertFalse(result.success)
        self.assertIn("not_a_real_vendor", result.error)

    async def test_st_symbols_returns_market_level_rows(self):
        def fake_st(self, *, market="CN", day=None):
            return [
                RiskWarningStock(
                    symbol="000004",
                    name="ST国华",
                    observed_at="2026-11-10",
                    source="baostock",
                )
            ]

        with mock.patch("marketdata.MarketData.st_symbols", fake_st):
            manager = DataCollectorManager()
            source = _make_source(type="st_symbols", provider="baostock", test_symbols=[])
            result = await manager._test_st_symbols_source(source)

        self.assertTrue(result.success)
        self.assertEqual(result.count, 1)
        self.assertEqual(result.data[0]["observed_at"], "2026-11-10")

    async def test_industry_history_requires_configured_file(self):
        manager = DataCollectorManager()
        source = _make_source(type="industry_history", provider="sw", test_symbols=["600519"])
        result = await manager._test_industry_history_source(source)

        self.assertFalse(result.success)
        self.assertIn("xls_url", result.error)

    async def test_market_daily_requires_configured_package(self):
        manager = DataCollectorManager()
        source = _make_source(type="market_daily", provider="tdx", test_symbols=[])
        result = await manager._test_market_daily_source(source)

        self.assertFalse(result.success)
        self.assertIn("zip_url", result.error)

    async def test_market_daily_returns_rows_for_explicit_date(self):
        requested: list[str] = []

        def fake_daily(self, date, *, market="CN", symbols=None):
            requested.append(date)
            return Response(
                ok=True,
                vendor="tdx",
                data=[
                    MarketBar(
                        symbol="600519",
                        date=date,
                        open=1700.0,
                        high=1720.0,
                        low=1690.0,
                        close=1710.0,
                        volume=1000.0,
                        turnover=1_710_000.0,
                        prev_close=1705.0,
                        trade_status="trading",
                    )
                ],
            )

        with mock.patch("marketdata.MarketData.market_daily_response", fake_daily):
            manager = DataCollectorManager()
            source = _make_source(
                type="market_daily",
                provider="tdx",
                config={"zip_path": "/tmp/not-read.zip", "test_date": "2026-11-10"},
                test_symbols=[],
            )
            result = await manager._test_market_daily_source(source)

        self.assertTrue(result.success)
        self.assertEqual(requested, ["2026-11-10"])
        self.assertEqual(result.data[0]["close"], 1710.0)
        self.assertEqual(result.data[0]["trade_status"], "trading")

    async def test_market_daily_rejects_unbacked_provider(self):
        manager = DataCollectorManager()
        source = _make_source(type="market_daily", provider="not_a_real_vendor", test_symbols=[])
        result = await manager._test_market_daily_source(source)
        self.assertFalse(result.success)
        self.assertIn("not_a_real_vendor", result.error)

    async def test_industry_history_returns_rows(self):
        def fake_industry(self, symbols=None, *, market="CN", as_of=None):
            return [
                IndustryHistoryPoint(
                    symbol="600519",
                    industry_code="801120",
                    l1_name="食品饮料",
                    l2_name="白酒",
                    start_date="2014-01-01",
                    source="sw",
                )
            ]

        with mock.patch("marketdata.MarketData.industry_history", fake_industry):
            manager = DataCollectorManager()
            source = _make_source(
                type="industry_history",
                provider="sw",
                config={"xls_url": "https://example.invalid/sw.xls"},
                test_symbols=["600519"],
            )
            result = await manager._test_industry_history_source(source)

        self.assertTrue(result.success)
        self.assertEqual(result.data[0]["l2_name"], "白酒")


if __name__ == "__main__":
    unittest.main()
