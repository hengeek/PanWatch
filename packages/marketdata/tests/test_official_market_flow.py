"""交易所官方资金面备胎(两融/龙虎榜)vendor 测试:离线 monkeypatch market_get,不实抓。

真实响应结构 2026-12-18 已实抓校准:上交所两融 JSON(pageHelp.data,数值 int)、
深交所两融 xlsx(千分位字符串列)、深交所龙虎榜 JSON(zqdm/zqjc/plyy)、
上交所龙虎榜固定列文本("(1)  600376  首开股份  10.26%  326276242  111981.32")。
"""
from __future__ import annotations

import marketdata.vendors.official_market_flow as omf
from marketdata.symbol import Symbol
from marketdata.types import DragonTigerItem, MarginItem


# ---------------------------------------------------------------------------
# OfficialMarginVendor
# ---------------------------------------------------------------------------

def test_margin_routes_sh_to_sse(monkeypatch):
    captured = {}

    def fake_get(url, **kwargs):
        captured["url"] = url
        return {"pageHelp": {"data": [
            {"stockCode": "600519", "rzye": 4330000000, "rzmre": 168401193,
             "rqylje": None, "rqyl": "19748637"},
        ], "total": 1}}

    monkeypatch.setattr(omf, "market_get", fake_get)
    out = omf.OfficialMarginVendor().fetch([Symbol.parse("600519", "CN")], {"date": "2026-12-17"})
    assert len(out) == 1 and isinstance(out[0], MarginItem)
    assert out[0].rz_balance == 4330000000 and out[0].rq_balance is None  # 上交所融券余额常空,如实 None
    assert out[0].rq_sell_vol == 19748637  # 千分位/字符串仍可解析
    assert "query.sse.com.cn" in captured["url"]


def test_margin_routes_sz_to_szse_xlsx(monkeypatch):
    import io

    import pandas as pd

    xlsx_buf = io.BytesIO()
    pd.DataFrame({
        "证券代码": ["000001"], "证券简称": ["平安银行"],
        "融资买入额(元)": ["168,401,193"], "融资余额(元)": ["4,330,344,484"],
        "融券卖出量(股/份)": ["13,700"], "融券余量(股/份)": ["19,748,637"],
        "融券余额(元)": ["232,638,944"], "融资融券余额(元)": ["4,562,983,428"],
    }).to_excel(xlsx_buf, index=False)
    xlsx_bytes = xlsx_buf.getvalue()

    monkeypatch.setattr(omf, "market_get", lambda url, **k: xlsx_bytes)
    out = omf.OfficialMarginVendor().fetch([Symbol.parse("000001", "CN")], {"date": "2026-12-17"})
    assert len(out) == 1
    assert out[0].rz_balance == 4330344484 and out[0].rz_buy == 168401193
    assert out[0].rq_balance == 232638944


def test_margin_bj_code_skipped_without_request(monkeypatch):
    called = []
    monkeypatch.setattr(omf, "market_get", lambda url, **k: called.append(url) or {})
    out = omf.OfficialMarginVendor().fetch([Symbol.parse("920001", "CN")], {"date": "2026-12-17"})
    assert out == [] and called == []


def test_margin_no_date_returns_empty(monkeypatch):
    called = []
    monkeypatch.setattr(omf, "market_get", lambda url, **k: called.append(url) or {})
    assert omf.OfficialMarginVendor().fetch([Symbol.parse("600519", "CN")], {}) == []
    assert called == []


def test_margin_symbol_not_in_page_returns_empty(monkeypatch):
    monkeypatch.setattr(omf, "market_get", lambda url, **k: {
        "pageHelp": {"data": [{"stockCode": "600000", "rzye": 1}], "total": 1}})
    assert omf.OfficialMarginVendor().fetch([Symbol.parse("600519", "CN")], {"date": "2026-12-17"}) == []


# ---------------------------------------------------------------------------
# OfficialDragonTigerVendor
# ---------------------------------------------------------------------------

def test_lhb_szse_rows_parsed(monkeypatch):
    monkeypatch.setattr(omf, "market_get", lambda url, **k: [
        {"data": [{"zqdm": "000078", "zqjc": "ST海王", "plyy": "日价格跌幅偏离值达到-10.14%",
                   "jg": 2.31, "zdf": -10.14, "bye": 1000000, "sye": 500000, "jme": 500000}]}])
    out = omf.OfficialDragonTigerVendor().fetch([], {"date": "2026-12-17"})
    assert len(out) == 1 and isinstance(out[0], DragonTigerItem)
    assert out[0].symbol == "000078" and out[0].reason and out[0].net_buy == 500000


def test_lhb_sse_text_parsed(monkeypatch):
    text = "cb(" + __import__("json").dumps({"fileContents": [
        "            上海证券交易所每日交易信息",
        "交易日期:2026年12月17日",
        "一、有价格涨跌幅限制的日收盘价格涨幅偏离值达到7%的前五只证券:",
        " 1、A股",
        "        证券代码      证券简称      偏离值%        成交量        成交金额(万元)",
        "    (1)  600376      首开股份      10.26%       326276242          111981.32",
        "    (2)  600468      百利电气      10.23%        60221789           33461.74",
    ]}) + ")"
    monkeypatch.setattr(omf, "market_get", lambda url, **k: text if "showTradePublicFile" in url else [])
    out = omf.OfficialDragonTigerVendor().fetch([], {"date": "2026-12-17"})
    assert len(out) == 2
    assert out[0].symbol == "600376" and out[0].name == "首开股份"
    assert out[0].change_pct == 10.26 and out[0].buy_amt == 1119813200.0  # 万元 → 元
    assert "涨幅偏离值达到7%" in (out[0].reason or "")


def test_lhb_merges_both_exchanges_and_skips_failures(monkeypatch):
    def fake_get(url, **k):
        if "szse" in url:
            return [{"data": [{"zqdm": "000078", "zqjc": "ST海王"}]}]
        raise RuntimeError("sse down")

    monkeypatch.setattr(omf, "market_get", fake_get)
    out = omf.OfficialDragonTigerVendor().fetch([], {"date": "2026-12-17"})
    assert len(out) == 1 and out[0].symbol == "000078"  # 一所失败不拖垮整体


def test_lhb_no_date_returns_empty(monkeypatch):
    called = []
    monkeypatch.setattr(omf, "market_get", lambda url, **k: called.append(url) or [])
    assert omf.OfficialDragonTigerVendor().fetch([], {}) == []
    assert called == []
