from marketdata.errors import VendorError
from marketdata.symbol import Symbol
from marketdata.vendors import eastmoney_valuation as ev


def test_eastmoney_valuation_batches_symbols_and_paginates(monkeypatch):
    calls = []

    def fake_market_get(url, *, params, **kwargs):
        calls.append((url, params, kwargs))
        if params["pageNumber"] == 1:
            return {
                "message": "ok",
                "result": {
                    "pages": 2,
                    "data": [
                        {
                            "SECURITY_CODE": "600519",
                            "TRADE_DATE": "2026-11-10 00:00:00",
                            "PE_TTM": "24.5",
                            "PB_MRQ": "6.2",
                            "PS_TTM": "8.1",
                            "PCF_OCF_TTM": "15.2",
                        },
                        {
                            "SECURITY_CODE": "000001",
                            "TRADE_DATE": "2026-11-10 00:00:00",
                            "PE_TTM": None,
                        },
                    ],
                },
            }
        return {
            "message": "ok",
            "result": {
                "pages": 2,
                "data": [{
                    "SECURITY_CODE": "600519",
                    "TRADE_DATE": "2026-11-11 00:00:00",
                    "PE_TTM": 25,
                }],
            },
        }

    monkeypatch.setattr(ev, "market_get", fake_market_get)
    points = ev.EastmoneyValuationHistoryVendor().fetch(
        [Symbol.parse("600519", market="CN"), Symbol.parse("000001", market="CN")],
        {"start_date": "2026-11-10", "end_date": "2026-11-11"},
    )

    assert len(calls) == 2
    assert calls[0][1]["filter"] == (
        '(SECURITY_CODE in ("600519","000001"))'
        "(TRADE_DATE>='2026-11-10')(TRADE_DATE<='2026-11-11')"
    )
    assert [point.symbol for point in points] == ["000001", "600519", "600519"]
    assert points[0].pe_ttm is None
    assert points[1].pe_ttm == 24.5
    assert points[1].pb == 6.2
    assert points[1].pcf == 15.2
    assert points[2].date == "2026-11-11"
    assert all(point.source == "eastmoney" for point in points)


def test_eastmoney_valuation_rejects_api_errors(monkeypatch):
    monkeypatch.setattr(
        ev,
        "market_get",
        lambda *args, **kwargs: {"message": "参数预处理错误", "result": None},
    )

    try:
        ev.EastmoneyValuationHistoryVendor().fetch(
            [Symbol.parse("600519", market="CN")],
            {"start_date": "2026-11-10", "end_date": "2026-11-11"},
        )
    except VendorError as exc:
        assert "参数预处理错误" in str(exc)
    else:
        raise AssertionError("expected VendorError")


def test_eastmoney_valuation_skips_non_cn_and_invalid_codes(monkeypatch):
    monkeypatch.setattr(
        ev,
        "market_get",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("should not fetch")),
    )
    assert ev.EastmoneyValuationHistoryVendor().fetch(
        [Symbol.parse("00700", market="HK"), Symbol.parse("AAPL", market="US")], {}
    ) == []
