from src.platform.marketdata.collectors import kline_collector as kc
from src.platform.marketdata.models import MarketCode


def test_beijing_short_history_is_accepted_and_cached(monkeypatch):
    kc.clear_kline_cache()
    calls = []

    class _MarketData:
        def klines(self, symbol, *, market, days, min_count):
            calls.append((symbol, market, days, min_count))
            assert min_count == 1
            return [
                type("Bar", (), {
                    "date": f"2026-01-{(index % 28) + 1:02d}",
                    "open": 1.0,
                    "close": 1.0,
                    "high": 1.0,
                    "low": 1.0,
                    "volume": 100.0,
                })()
                for index in range(962)
            ]

    monkeypatch.setattr(kc, "get_market_data", lambda: _MarketData())
    collector = kc.KlineCollector(MarketCode.CN)
    first = collector.get_klines("920001", days=1001)
    second = collector.get_klines("920001", days=1001)

    assert len(first) == 962
    assert len(second) == 962
    assert calls == [("920001", "CN", 1001, 1)]
    kc.clear_kline_cache()
