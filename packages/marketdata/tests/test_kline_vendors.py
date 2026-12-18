import marketdata.vendors.kline as kv
import pytest
from marketdata.symbol import Symbol
from marketdata.types import Bar


def test_tencent_kline_parses(monkeypatch):
    js = 'kline_dayqfq={"data":{"sh600519":{"day":[["2026-07-01","1","3","4","0.5","100"],["2026-07-02","3","5","6","2","200"]]}}};'
    monkeypatch.setattr(kv, "market_get", lambda *a, **k: js)
    out = kv.TencentKlineVendor().fetch([Symbol.parse("600519")], {"days": 60})
    assert len(out) == 2 and isinstance(out[0], Bar)
    assert out[0].date == "2026-07-01" and out[0].close == 3.0 and out[1].volume == 200.0


def test_eastmoney_kline_parses(monkeypatch):
    payload = {"data": {"klines": ["2026-07-01,1,3,4,0.5,100", "2026-07-02,3,5,6,2,200"]}}
    monkeypatch.setattr(kv, "market_get", lambda *a, **k: payload)
    out = kv.EastmoneyKlineVendor().fetch([Symbol.parse("600519")], {"days": 60})
    assert len(out) == 2 and out[1].high == 6.0


@pytest.mark.parametrize(
    ("code", "market"),
    [("600519", "17"), ("000807", "33"), ("920001", "151")],
)
def test_ths_a_share_kline_parses_adjusted_daily_bars(monkeypatch, code, market):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from marketdata.vendors import ths_kline

    timestamp = int(datetime(2026, 12, 15, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000)
    captured = {}

    def fake_post(url, **kwargs):
        captured.update(url=url, **kwargs)
        return {
            "status_code": 0,
            "data": {
                "quote_data": [{
                    "market": market,
                    "code": code,
                    "data_fields": ["1", "7", "8", "9", "11", "13", "19"],
                    "value": [[timestamp, 7.1, 7.5, 7.0, 7.3, 12345, 90000]],
                }]
            },
        }

    monkeypatch.setattr(ths_kline, "market_post", fake_post)
    out = ths_kline.ThsKlineVendor().fetch([Symbol.parse(code, "CN")], {"days": 1001})
    assert len(out) == 1
    assert out[0].date == "2026-12-15" and out[0].close == 7.3 and out[0].volume == 12345
    assert captured["json_body"]["adjust_type"] == "forward"
    assert captured["json_body"]["code_list"] == [{"codes": [code], "market": market}]
    assert captured["json_body"]["begin_time"] > 0


def test_ths_kline_skips_unsupported_and_non_cn_symbols(monkeypatch):
    from marketdata.vendors import ths_kline

    monkeypatch.setattr(ths_kline, "market_post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unexpected call")))
    assert ths_kline.ThsKlineVendor().fetch([Symbol.parse("500001", "CN")], {}) == []
    assert ths_kline.ThsKlineVendor().fetch([Symbol.parse("AAPL", "US")], {}) == []


def test_stooq_kline_parses(monkeypatch):
    csv = "Date,Open,High,Low,Close,Volume\n2026-07-01,1,4,0.5,3,100\n2026-07-02,3,6,2,5,200\n"
    monkeypatch.setattr(kv, "market_get", lambda *a, **k: csv)
    out = kv.StooqKlineVendor().fetch([Symbol.parse("AAPL")], {})
    assert len(out) == 2 and out[0].close == 3.0 and out[1].close == 5.0


def test_tencent_us_kline_resolves_exchange_suffix(monkeypatch):
    """腾讯美股日K:裸符号只回退化数据(2根)→ 自动试 .OQ/.N 后缀并记忆命中,二次直达。"""
    import json as _j

    kv._US_SUFFIX_CACHE.clear()
    calls = []

    def fake(url, **k):
        param = k["params"]["param"]
        calls.append(param)
        tsym = param.split(",")[0]
        if tsym == "usBABA.N":  # 纽交所后缀才是对的
            days = [[f"2026-07-{i:02d}", "1", "2", "3", "0.5", "10"] for i in range(1, 11)]
        elif tsym in ("usBABA.OQ", "usBABA"):  # 错后缀/裸符号 → 退化 2 根
            days = [["2011-06-02", "1", "2", "3", "0.5", "10"],
                    ["2026-07-31", "1", "2", "3", "0.5", "10"]]
        else:
            days = []
        return "k=" + _j.dumps({"data": {tsym: {"day": days}}})

    monkeypatch.setattr(kv, "market_get", fake)
    v = kv.TencentKlineVendor()
    out = v.fetch([Symbol.parse("BABA", market="US")], {"days": 30})
    assert len(out) == 10
    assert calls[0].startswith("usBABA.OQ")  # 先试纳斯达克
    assert kv._US_SUFFIX_CACHE.get("BABA") == ".N"

    calls.clear()
    out2 = v.fetch([Symbol.parse("BABA", market="US")], {"days": 30})
    assert len(out2) == 10 and len(calls) == 1  # 记忆后缀后一次请求直达
    kv._US_SUFFIX_CACHE.clear()


def test_tencent_etf_kline_resolves_amex_and_caches_suffix(monkeypatch):
    kv._US_SUFFIX_CACHE.clear()
    calls = []
    bars = [Bar(date=f"2026-07-{i:02d}", open=1, close=2, high=3, low=1, volume=10) for i in range(1, 11)]
    def fetch(symbol, days):
        calls.append(symbol)
        return bars if symbol == "usSPY.AM" else bars[:1]
    monkeypatch.setattr(kv, "fetch_tencent_kline_raw", fetch)
    vendor = kv.TencentKlineVendor()
    assert len(vendor.fetch([Symbol.parse("SPY", "US")], {"days": 30})) == 10
    assert calls == ["usSPY.OQ", "usSPY.N", "usSPY.AM"]
    calls.clear()
    assert len(vendor.fetch([Symbol.parse("SPY", "US")], {"days": 30})) == 10
    assert calls == ["usSPY.AM"]
    kv._US_SUFFIX_CACHE.clear()


def test_sse_dayk_parses_and_trims(monkeypatch):
    payload = {"code": "600519", "total": 3,
               "kline": [[20261215, 10.0, 10.5, 9.8, 10.2, 12345, 12600000],
                         [20261216, 10.2, 10.9, 10.1, 10.8, 15000, 16000000],
                         [20261217, 10.8, 11.0, 10.7, 10.9, 16000, 17200000]]}
    captured = {}

    def fake_get(url, **kwargs):
        captured.update(url=url, **kwargs)
        return payload

    monkeypatch.setattr(kv, "market_get", fake_get)
    out = kv.SseDailyKlineVendor().fetch([Symbol.parse("600519", "CN")], {"days": 2})
    assert len(out) == 2  # days=2 只保留最近两根
    assert out[-1].date == "2026-12-17" and out[-1].close == 10.9
    assert out[-1].volume == 16000
    assert "yunhq.sse.com.cn" in captured["url"] and "/sh1/dayk/600519" in captured["url"]


def test_sse_dayk_routes_sz_and_rejects_bj(monkeypatch):
    urls = []
    monkeypatch.setattr(kv, "market_get", lambda url, **k: urls.append(url) or {"kline": []})
    kv.SseDailyKlineVendor().fetch([Symbol.parse("000001", "CN")], {"days": 5})
    assert any("/sz1/dayk/000001" in u for u in urls)
    # 北交所/新三板代码不发起请求
    assert kv.SseDailyKlineVendor().fetch([Symbol.parse("920001", "CN")], {"days": 5}) == []
    assert kv.SseDailyKlineVendor().fetch([Symbol.parse("AAPL", "US")], {"days": 5}) == []


def test_sse_dayk_empty_or_bad_payload_returns_empty(monkeypatch):
    monkeypatch.setattr(kv, "market_get", lambda url, **k: None)
    assert kv.SseDailyKlineVendor().fetch([Symbol.parse("600519", "CN")], {"days": 5}) == []
    monkeypatch.setattr(kv, "market_get", lambda url, **k: {"kline": "bad"})
    assert kv.SseDailyKlineVendor().fetch([Symbol.parse("600519", "CN")], {"days": 5}) == []
