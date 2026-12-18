"""K线采集的缓存 / 单次取数(批量整治 P0)。

日K一天只定稿一次,但调度任务每轮都逐只重新联网拉 → 批量突发触发第三方限流。
按市场状态缓存 + 摘要单次取数,是止血的核心两件套。
"""

from __future__ import annotations

from src.platform.marketdata.collectors.market_http import fetch_source
from src.platform.marketdata.collectors import kline_collector
from src.platform.marketdata.models import MarketCode


def _mk_bars(n: int) -> list[kline_collector.KlineData]:
    """造 n 根有波动的日K,够算各项指标。"""
    out = []
    for i in range(n):
        close = 10.0 + (i % 7)
        out.append(
            kline_collector.KlineData(
                date=f"2026-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}",
                open=close,
                close=close,
                high=close + 1,
                low=close - 1,
                volume=100.0 + i,
            )
        )
    return out


class _FakeMarketData:
    """假的 marketdata.MarketData,只实现 klines(),记录调用次数。"""

    def __init__(self, bars):
        self.bars = bars
        self.calls = 0

    def klines(self, symbol, *, market, days, min_count=1):
        self.calls += 1
        return list(self.bars)


def test_get_klines_caches_within_ttl(monkeypatch):
    """同一只 K线在 TTL 内应命中内存缓存,不重复联网(避免批量突发触发限流)。"""
    fake = _FakeMarketData(_mk_bars(130))
    monkeypatch.setattr(kline_collector, "get_market_data", lambda: fake)

    c = kline_collector.KlineCollector(MarketCode.CN)
    c.get_klines("600519", days=120)
    c.get_klines("600519", days=120)

    assert fake.calls == 1, f"第二次应命中缓存,实际联网 {fake.calls} 次"


def test_cache_serves_shorter_request_from_longer_entry(monkeypatch):
    """缓存里已有较长序列时,更短的请求应直接切片返回,不再联网。"""
    fake = _FakeMarketData(_mk_bars(130))
    monkeypatch.setattr(kline_collector, "get_market_data", lambda: fake)

    c = kline_collector.KlineCollector(MarketCode.CN)
    c.get_klines("600519", days=120)          # 取并缓存 130 根
    out = c.get_klines("600519", days=30)     # 应从缓存切 30 根

    assert fake.calls == 1, f"更短请求应命中缓存,实际联网 {fake.calls} 次"
    assert len(out) == 30


def test_empty_result_negative_cached_then_retries(monkeypatch):
    """取数为空时进入短冷却:冷却窗口内不再联网(挡住并发/相邻消费者重复打爆源);
    冷却过后仍会重试,不把瞬时故障永久固化为空。"""
    fake = _FakeMarketData([])
    monkeypatch.setattr(kline_collector, "get_market_data", lambda: fake)

    c = kline_collector.KlineCollector(MarketCode.CN)
    assert c.get_klines("600519", days=120) == []
    assert c.get_klines("600519", days=120) == []
    assert fake.calls == 1, "冷却窗口内不应重复联网(防突发打爆数据源)"

    # 模拟冷却到期:应重新联网重试,证明瞬时故障未被永久固化为空
    kline_collector._FAIL_UNTIL.clear()
    assert c.get_klines("600519", days=120) == []
    assert fake.calls == 2, "冷却过后应重新联网重试"


def test_same_snapshot_retry_bypasses_negative_cache_for_missing_signal_date(monkeypatch):
    calls = []
    bars = _mk_bars(120)
    bars[-1].date = "2026-12-16"

    class DateAwareMarketData:
        def klines(self, symbol, *, market, days, min_count=1, required_date=None):
            calls.append(required_date)
            return [] if len(calls) == 1 else list(bars)

    monkeypatch.setattr(kline_collector, "get_market_data", lambda: DateAwareMarketData())
    collector = kline_collector.KlineCollector(MarketCode.CN)

    assert collector.get_klines("600519", days=120, required_date="2026-12-16") == []
    retried = collector.get_klines(
        "600519", days=120, required_date="2026-12-16", retry_missing=True
    )

    assert calls == ["2026-12-16", "2026-12-16"]
    assert len(retried) == 120 and retried[-1].date == "2026-12-16"


def test_same_snapshot_retry_bypasses_negative_cache_for_short_history(monkeypatch):
    calls = []
    short_bars = _mk_bars(20)
    short_bars[-1].date = "2026-12-16"
    full_bars = _mk_bars(120)
    full_bars[-1].date = "2026-12-16"

    class ShortHistoryThenFullMarketData:
        def klines(self, symbol, *, market, days, min_count=1, required_date=None):
            calls.append(required_date)
            return list(short_bars if len(calls) == 1 else full_bars)

    monkeypatch.setattr(kline_collector, "get_market_data", lambda: ShortHistoryThenFullMarketData())
    collector = kline_collector.KlineCollector(MarketCode.CN)

    first = collector.get_klines("600519", days=120, required_date="2026-12-16")
    retried = collector.get_klines(
        "600519", days=120, required_date="2026-12-16", retry_missing=True
    )

    assert len(first) == 20 and first[-1].date == "2026-12-16"
    assert calls == ["2026-12-16", "2026-12-16"]
    assert len(retried) == 120 and retried[-1].date == "2026-12-16"


def test_get_kline_summary_fetches_klines_once(monkeypatch):
    """K线摘要应只取一次 K线(原来 30天 + 120天双取),指标复用同一份。"""
    calls = {"n": 0}
    bars = _mk_bars(130)

    def fake_get_klines(self, symbol, days=60):
        calls["n"] += 1
        return list(bars)

    monkeypatch.setattr(
        kline_collector.KlineCollector, "get_klines", fake_get_klines
    )

    summary = kline_collector.KlineCollector(MarketCode.CN).get_kline_summary("600519")

    assert calls["n"] == 1, f"摘要应只取一次 K线,实际 {calls['n']} 次"
    assert summary.get("ma5") is not None, "指标应基于复用的 K线算出"


def test_fetch_source_is_visible_to_marketdata_package(monkeypatch):
    """宿主调度器标注的来源应透传到 marketdata 包的失败日志。"""
    from marketdata.http import source_suffix

    with fetch_source("outcome_eval"):
        assert source_suffix() == " [src=outcome_eval]"


def test_kline_cache_evicts_when_entry_cap_exceeded(monkeypatch):
    """全市场扫描时缓存必须有上限,否则 5000+ 标的会吃掉数 GB 内存。"""
    fake = _FakeMarketData(_mk_bars(130))
    monkeypatch.setattr(kline_collector, "get_market_data", lambda: fake)
    monkeypatch.setattr(kline_collector, "_KLINE_CACHE_MAX_ENTRIES", 3)

    c = kline_collector.KlineCollector(MarketCode.CN)
    for code in ("600519", "000001", "300750", "601318", "000858"):
        c.get_klines(code, days=120)

    assert len(kline_collector._KLINE_CACHE) == 3
    # 最早写入的条目先被淘汰,最近的仍在(近似 FIFO)
    assert "CN:000858" in kline_collector._KLINE_CACHE
    assert "CN:600519" not in kline_collector._KLINE_CACHE


def test_kline_cache_evicts_when_bar_cap_exceeded(monkeypatch):
    """条数没超但总根数超限时,同样要淘汰,避免长历史标的堆爆内存。"""
    fake = _FakeMarketData(_mk_bars(130))
    monkeypatch.setattr(kline_collector, "get_market_data", lambda: fake)
    monkeypatch.setattr(kline_collector, "_KLINE_CACHE_MAX_BARS", 260)

    c = kline_collector.KlineCollector(MarketCode.CN)
    for code in ("600519", "000001", "300750"):
        c.get_klines(code, days=120)

    total_bars = sum(entry[1] for entry in kline_collector._KLINE_CACHE.values())
    assert total_bars <= 260
    assert "CN:300750" in kline_collector._KLINE_CACHE


def test_kline_cache_keeps_entry_larger_than_bar_cap(monkeypatch):
    """单条就超总根数上限时仍要保留,不能把刚取到的数据立刻扔掉。"""
    fake = _FakeMarketData(_mk_bars(130))
    monkeypatch.setattr(kline_collector, "get_market_data", lambda: fake)
    monkeypatch.setattr(kline_collector, "_KLINE_CACHE_MAX_BARS", 10)

    c = kline_collector.KlineCollector(MarketCode.CN)
    out = c.get_klines("600519", days=120)

    assert len(out) == 120
    assert "CN:600519" in kline_collector._KLINE_CACHE
