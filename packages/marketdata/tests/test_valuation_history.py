import json
import os
import sys
import time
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
    def __init__(self, rows=None, *, login_error="0", login_error_msg="login failed", query_errors=None):
        self.rows = rows or []
        self.login_error = login_error
        self.login_error_msg = login_error_msg
        self.query_errors = list(query_errors or [])
        self.calls = []
        self.login_calls = 0
        self.logout_calls = 0

    def login(self):
        self.login_calls += 1
        return _Result(error_code=self.login_error, error_msg=self.login_error_msg)

    def logout(self):
        self.logout_calls += 1
        return _Result()

    def query_history_k_data_plus(self, code, fields, **kwargs):
        self.calls.append((code, fields, kwargs))
        error = self.query_errors.pop(0) if self.query_errors else "0"
        return _Result(self.rows, error_code=error, error_msg="query failed")


def _install(monkeypatch, fake, tmp_path):
    if bv._PROCESS_LOCK_HANDLE is not None:
        bv._release_process_lock()
    monkeypatch.setitem(sys.modules, "baostock", fake)
    monkeypatch.setattr(bv, "_logged_in", False)
    monkeypatch.setattr(bv, "_PROCESS_LOCK_HANDLE", None)
    monkeypatch.setattr(bv, "_PROCESS_LOCK_PATH", "")
    monkeypatch.setattr(bv, "_PROCESS_LOCK_PID", 0)
    monkeypatch.setattr(bv, "_PROCESS_BUSY_UNTIL", 0.0)
    monkeypatch.setattr(bv, "_lock_path", lambda config: tmp_path / "baostock.lock")


def test_baostock_valuation_parses_rows_and_maps_cn_exchange(monkeypatch, tmp_path):
    fake = _FakeBaostock([
        ["2026-11-10", "sh.600519", "21.5", "7.2", "10.1", "20.3", "0.42", "1", "0"],
        ["2026-11-11", "sh.600519", "", "7.3", "", "", "", "0", "1"],
    ])
    _install(monkeypatch, fake, tmp_path)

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


def test_baostock_valuation_skips_beijing_symbols_without_query(monkeypatch, tmp_path):
    fake = _FakeBaostock([["2026-11-11", "sz.000001", "8.0", "0.8", "1.2", "2.0", "1.1", "1", "0"]])
    _install(monkeypatch, fake, tmp_path)

    points = bv.BaostockValuationVendor().fetch(
        [Symbol.parse("920001", market="CN"), Symbol.parse("000001", market="CN")],
        {"start_date": "2026-01-01", "end_date": "2026-11-11"},
    )

    assert [call[0] for call in fake.calls] == ["sz.000001"]
    assert len(points) == 1


def test_baostock_valuation_requires_installed_optional_dependency(monkeypatch, tmp_path):
    _install(monkeypatch, _FakeBaostock(), tmp_path)
    monkeypatch.setitem(sys.modules, "baostock", None)
    with pytest.raises(VendorError, match="not installed"):
        bv.BaostockValuationVendor().fetch([Symbol.parse("600519", market="CN")], {})


def test_baostock_valuation_login_failure_is_explicit(monkeypatch, tmp_path):
    fake = _FakeBaostock(login_error="10001")
    _install(monkeypatch, fake, tmp_path)
    with pytest.raises(VendorError, match="login failed"):
        bv.BaostockValuationVendor().fetch([Symbol.parse("600519", market="CN")], {})


def test_baostock_valuation_sets_socket_read_timeout_after_login(monkeypatch, tmp_path):
    fake = _FakeBaostock([
        ["2026-11-11", "sh.600519", "20.0", "7.0", "9.0", "19.0", "0.4", "1", "0"],
    ])
    _install(monkeypatch, fake, tmp_path)
    timeout_values = []
    context = SimpleNamespace(
        default_socket=SimpleNamespace(settimeout=timeout_values.append),
    )
    import_module = bv.importlib.import_module

    def fake_import_module(name, *args, **kwargs):
        if name == "baostock.common.context":
            return context
        return import_module(name, *args, **kwargs)

    monkeypatch.setattr(bv.importlib, "import_module", fake_import_module)

    bv.BaostockValuationVendor().fetch([Symbol.parse("600519", market="CN")], {})

    assert timeout_values == [bv._SOCKET_TIMEOUT_SECONDS]


def test_baostock_valuation_rebuilds_session_once_after_query_error(monkeypatch, tmp_path):
    fake = _FakeBaostock(
        [["2026-11-11", "sz.000001", "8.0", "0.8", "1.2", "2.0", "1.1", "1", "0"]],
        query_errors=["10002"],
    )
    _install(monkeypatch, fake, tmp_path)

    points = bv.BaostockValuationVendor().fetch(
        [Symbol.parse("000001", market="CN")],
        {"start_date": "2026-01-01", "end_date": "2026-11-11"},
    )

    assert fake.logout_calls == 1
    assert fake.login_calls == 2
    assert fake.calls[0][0] == "sz.000001"
    assert len(points) == 1


def test_marketdata_client_routes_valuation_history(monkeypatch, tmp_path):
    fake = _FakeBaostock([
        ["2026-11-11", "sh.600519", "20.0", "7.0", "9.0", "19.0", "0.4", "1", "0"],
    ])
    _install(monkeypatch, fake, tmp_path)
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


def test_marketdata_client_exposes_valuation_provider_error(monkeypatch, tmp_path):
    fake = _FakeBaostock(
        login_error="10001011",
        login_error_msg="黑名单用户，请与管理员联系",
    )
    _install(monkeypatch, fake, tmp_path)
    md = MarketData(StaticConfigProvider({
        "valuation_history": [
            SourceConfig(vendor="baostock", priority=0),
        ],
    }))

    response = md.valuation_history_response(
        "600519", market="CN", start_date="2026-01-01", end_date="2026-11-11"
    )

    assert response.ok is False
    assert "10001011" in response.error
    assert "黑名单用户" in response.error
    assert md.valuation_history(
        "600519", market="CN", start_date="2026-01-01", end_date="2026-11-11"
    ) == []


def test_marketdata_falls_back_to_eastmoney_when_baostock_is_blocked(monkeypatch, tmp_path):
    from marketdata.vendors import eastmoney_valuation as ev

    fake = _FakeBaostock(login_error="10001011", login_error_msg="黑名单用户，请与管理员联系")
    _install(monkeypatch, fake, tmp_path)
    monkeypatch.setattr(
        ev,
        "market_get",
        lambda *args, **kwargs: {
            "message": "ok",
            "result": {
                "pages": 1,
                "data": [{
                    "SECURITY_CODE": "600519",
                    "TRADE_DATE": "2026-11-11 00:00:00",
                    "PE_TTM": 20.5,
                    "PB_MRQ": 7.1,
                    "PS_TTM": 9.2,
                    "PCF_OCF_TTM": 18.0,
                }],
            },
        },
    )
    md = MarketData(StaticConfigProvider({
        "valuation_history": [
            SourceConfig(vendor="baostock", priority=0),
            SourceConfig(vendor="eastmoney", priority=1),
        ],
    }))

    response = md.valuation_history_response(
        "600519", market="CN", start_date="2026-01-01", end_date="2026-11-11"
    )

    assert response.ok is True
    assert response.vendor == "eastmoney"
    assert response.attempted_vendors == ["baostock", "eastmoney"]
    assert response.data[0].symbol == "600519"
    assert response.data[0].pe_ttm == 20.5
    assert fake.login_calls == 1
    # A second request consults the persisted circuit and does not attempt another login.
    md.valuation_history_response(
        "600519", market="CN", start_date="2026-01-01", end_date="2026-11-11"
    )
    assert fake.login_calls == 1


def test_query_blacklist_opens_persisted_circuit_without_retry(monkeypatch, tmp_path):
    fake = _FakeBaostock(
        query_errors=["10001011", "0"],
    )
    _install(monkeypatch, fake, tmp_path)
    vendor = bv.BaostockValuationVendor()
    symbol = Symbol.parse("600519", market="CN")

    with pytest.raises(bv.BaostockBlockedError):
        vendor.fetch([symbol], {"start_date": "2026-01-01", "end_date": "2026-11-11"})
    state = json.loads((tmp_path / "baostock.lock").read_text())
    assert state["blocked_until"] > time.time()
    assert len(fake.calls) == 1
    assert fake.login_calls == 1

    with pytest.raises(bv.BaostockBlockedError, match="熔断中"):
        vendor.fetch([symbol], {"start_date": "2026-01-01", "end_date": "2026-11-11"})
    assert len(fake.calls) == 1
    assert fake.login_calls == 1


@pytest.mark.skipif(os.name == "nt", reason="POSIX flock behavior is platform-specific")
def test_baostock_cross_process_lock_skips_login_when_another_process_owns_session(monkeypatch, tmp_path):
    import fcntl

    fake = _FakeBaostock()
    _install(monkeypatch, fake, tmp_path)
    path = tmp_path / "baostock.lock"
    path.write_text("{}\n")
    with path.open("r+") as active:
        fcntl.flock(active.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(VendorError, match="another process"):
            bv.BaostockValuationVendor().fetch(
                [Symbol.parse("600519", market="CN")],
                {"lock_timeout_seconds": 0, "start_date": "2026-01-01", "end_date": "2026-11-11"},
            )
        fcntl.flock(active.fileno(), fcntl.LOCK_UN)
    assert fake.login_calls == 0
