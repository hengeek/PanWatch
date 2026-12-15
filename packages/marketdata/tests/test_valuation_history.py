import sys
from types import SimpleNamespace

import pytest

from marketdata import MarketData, SourceConfig, StaticConfigProvider
from marketdata.errors import VendorError
from marketdata.symbol import Symbol
import marketdata.vendors.baostock_valuation as bv


class _Result:
    def __init__(self, rows=None, *, error_code="0", error_msg=""):
        self.fields = list(bv._FIELDS.split(","))
        self._rows = list(rows or [])
        self._index = -1
        self.error_code = error_code
        self.error_msg = error_msg

    def next(self):
        self._index += 1
        return self._index < len(self._rows)

    def get_row_data(self):
        return self._rows[self._index]


class _FakeBaostock:
    def __init__(self, rows=None, *, login_error="0", query_errors=None):
        self.rows = rows or []
        self.login_error = login_error
        self.query_errors = list(query_errors or [])
        self.calls = []
        self.login_calls = 0
        self.logout_calls = 0

    def login(self):
        self.login_calls += 1
        return _Result(error_code=self.login_error, error_msg="login failed")

    def logout(self):
        self.logout_calls += 1
        return _Result()

    def query_history_k_data_plus(self, code, fields, **kwargs):
        self.calls.append((code, fields, kwargs))
        error = self.query_errors.pop(0) if self.query_errors else "0"
        return _Result(self.rows, error_code=error, error_msg="query failed")


def _install(monkeypatch, fake):
    monkeypatch.setitem(sys.modules, "baostock", fake)
    monkeypatch.setattr(bv, "_logged_in", False)


def test_baostock_valuation_parses_rows_and_maps_cn_exchange(monkeypatch):
    fake = _FakeBaostock([
        ["2026-11-10", "sh.600519", "21.5", "7.2", "10.1", "20.3", "0.42", "1", "0"],
        ["2026-11-11", "sh.600519", "", "7.3", "", "", "", "0", "1"],
    ])
    _install(monkeypatch, fake)

    points = bv.BaostockValuationVendor().fetch(
        [Symbol.parse("600519", market="CN")],
        {"start_date": "2026-01-01", "end_date": "2026-11-11"},
    )

    assert fake.calls[0][0] == "sh.600519"
    assert fake.calls[0][1] == bv._FIELDS
    assert fake.calls[0][2] == {
        "start_date": "2026-01-01",
        "end_date": "2026-11-11",
        "frequency": "d",
        "adjustflag": "3",
    }
    assert len(points) == 2
    first, second = points
    assert first.date == "2026-11-10"
    assert first.pe_ttm == 21.5
    assert first.pb == 7.2
    assert first.ps_ttm == 10.1
    assert first.pcf == 20.3
    assert first.turnover_rate == 0.42
    assert first.trade_status == "trading"
    assert first.is_st is False
    assert first.source == "baostock"
    assert second.pe_ttm is None
    assert second.trade_status == "suspended"
    assert second.is_st is True


def test_baostock_valuation_skips_beijing_symbols_without_query(monkeypatch):
    fake = _FakeBaostock([["2026-11-11", "sz.000001", "8.0", "0.8", "1.2", "2.0", "1.1", "1", "0"]])
    _install(monkeypatch, fake)

    points = bv.BaostockValuationVendor().fetch(
        [Symbol.parse("920001", market="CN"), Symbol.parse("000001", market="CN")],
        {"start_date": "2026-01-01", "end_date": "2026-11-11"},
    )

    assert [call[0] for call in fake.calls] == ["sz.000001"]
    assert len(points) == 1


def test_baostock_valuation_requires_installed_optional_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "baostock", None)
    with pytest.raises(VendorError, match="not installed"):
        bv.BaostockValuationVendor().fetch([Symbol.parse("600519", market="CN")], {})


def test_baostock_valuation_login_failure_is_explicit(monkeypatch):
    fake = _FakeBaostock(login_error="10001")
    _install(monkeypatch, fake)
    with pytest.raises(VendorError, match="login failed"):
        bv.BaostockValuationVendor().fetch([Symbol.parse("600519", market="CN")], {})


def test_baostock_valuation_rebuilds_session_once_after_query_error(monkeypatch):
    fake = _FakeBaostock(
        [["2026-11-11", "sz.000001", "8.0", "0.8", "1.2", "2.0", "1.1", "1", "0"]],
        query_errors=["10002"],
    )
    _install(monkeypatch, fake)

    points = bv.BaostockValuationVendor().fetch(
        [Symbol.parse("000001", market="CN")],
        {"start_date": "2026-01-01", "end_date": "2026-11-11"},
    )

    assert fake.logout_calls == 1
    assert fake.login_calls == 2
    assert fake.calls[0][0] == "sz.000001"
    assert len(points) == 1


def test_marketdata_client_routes_valuation_history(monkeypatch):
    fake = _FakeBaostock([
        ["2026-11-11", "sh.600519", "20.0", "7.0", "9.0", "19.0", "0.4", "1", "0"],
    ])
    _install(monkeypatch, fake)
    md = MarketData(StaticConfigProvider({
        "valuation_history": [
            SourceConfig(vendor="baostock", priority=0),
        ],
    }))

    points = md.valuation_history(
        "600519", market="CN", start_date="2026-01-01", end_date="2026-11-11"
    )

    assert len(points) == 1
    assert points[0].pe_ttm == 20.0
    assert fake.calls[0][0] == "sh.600519"
