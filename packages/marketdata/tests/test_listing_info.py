"""Baostock listing info and ST name screening vendors."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from marketdata.symbol import Symbol
from marketdata.vendors import baostock_listing as bl
from marketdata.vendors import baostock_valuation as bv


class _Result:
    error_code = "0"
    error_msg = ""

    def __init__(self, rows):
        self._rows = iter(rows)
        self._row: list = []

    def next(self):
        try:
            self._row = next(self._rows)
            return True
        except StopIteration:
            return False

    def get_row_data(self):
        return self._row


class _FakeBaostock:
    def __init__(self, basics=None, all_stock=None):
        self.basics = basics or {}
        self.all_stock = all_stock or {}
        self.login_calls = 0
        self.basic_calls = []

    def login(self):
        self.login_calls += 1
        return SimpleNamespace(error_code="0", error_msg="")

    def logout(self):
        return None

    def query_stock_basic(self, code=""):
        self.basic_calls.append(code)
        rows = self.basics.get(code)
        if rows is None:
            return _Result([])
        return _Result(rows)

    def query_all_stock(self, day=""):
        return _Result(self.all_stock.get(day, []))


@pytest.fixture(autouse=True)
def _reset_session(tmp_path, monkeypatch):
    """Isolate the shared lock/circuit file so local BaoStock state never leaks in."""
    if bv._PROCESS_LOCK_HANDLE is not None:
        bv._release_process_lock()
    monkeypatch.setattr(bv, "_logged_in", False)
    monkeypatch.setattr(bv, "_PROCESS_LOCK_HANDLE", None)
    monkeypatch.setattr(bv, "_PROCESS_LOCK_PATH", "")
    monkeypatch.setattr(bv, "_PROCESS_LOCK_PID", 0)
    monkeypatch.setattr(bv, "_PROCESS_BUSY_UNTIL", 0.0)
    monkeypatch.setattr(bv, "_lock_path", lambda config: tmp_path / "baostock.lock")
    yield
    bv._logged_in = False


def _cn(code: str = "600519") -> Symbol:
    return Symbol.parse(code, market="CN")


def test_listing_info_parses_dates_and_status(monkeypatch):
    fake = _FakeBaostock(
        basics={
            "": [
                ["sh.600519", "贵州茅台", "2001-08-27", "", "1", "1"],
            ]
        }
    )
    monkeypatch.setattr(bl.importlib, "import_module", lambda name: fake)

    rows = bl.BaostockListingInfoVendor().fetch([_cn()], {})

    assert len(rows) == 1
    assert rows[0].symbol == "600519"
    assert rows[0].name == "贵州茅台"
    assert rows[0].ipo_date == "2001-08-27"
    assert rows[0].out_date is None
    assert rows[0].status == "listed"
    assert rows[0].source == "baostock"
    assert fake.basic_calls == [""]


def test_listing_info_marks_delisted_and_skips_beijing(monkeypatch):
    fake = _FakeBaostock(
        basics={
            "": [
                ["sh.000001", "上证指数", "1991-07-15", "", "2", "1"],
                ["sz.000001", "平安银行", "1991-04-03", "2026-01-05", "1", "0"],
                ["sh.600519", "贵州茅台", "2001-08-27", "", "1", "1"],
            ]
        }
    )
    monkeypatch.setattr(bl.importlib, "import_module", lambda name: fake)

    rows = bl.BaostockListingInfoVendor().fetch(
        [_cn("000001"), _cn("920001")], {}
    )

    assert [row.symbol for row in rows] == ["000001"]
    assert rows[0].status == "delisted"
    assert rows[0].out_date == "2026-01-05"
    assert fake.basic_calls == [""]


def test_st_symbols_returns_only_risk_warning_names(monkeypatch):
    fake = _FakeBaostock(
        all_stock={
            "2026-11-10": [
                ["sh.600519", "1", "贵州茅台"],
                ["sz.000004", "1", "ST国华"],
                ["sz.000005", "1", "*ST星源"],
                ["sz.000006", "1", "退市中新"],
            ]
        }
    )
    monkeypatch.setattr(bl.importlib, "import_module", lambda name: fake)

    rows = bl.BaostockRiskWarningVendor().fetch([], {"day": "2026-11-10"})

    assert {row.symbol for row in rows} == {"000004", "000005", "000006"}
    assert all(row.observed_at == "2026-11-10" for row in rows)
    assert all(row.source == "baostock" for row in rows)


def test_st_symbols_retries_previous_days_when_market_snapshot_is_empty(monkeypatch):
    fake = _FakeBaostock(
        all_stock={
            "2026-11-08": [["sz.000004", "1", "ST国华"]],
        }
    )
    monkeypatch.setattr(bl.importlib, "import_module", lambda name: fake)

    rows = bl.BaostockRiskWarningVendor().fetch([], {"day": "2026-11-10"})

    assert [(row.symbol, row.observed_at) for row in rows] == [("000004", "2026-11-08")]


def test_st_symbols_returns_empty_after_all_days_empty(monkeypatch):
    fake = _FakeBaostock(all_stock={})
    monkeypatch.setattr(bl.importlib, "import_module", lambda name: fake)

    assert bl.BaostockRiskWarningVendor().fetch([], {"day": "2026-11-10"}) == []


def test_missing_baostock_raises_vendor_error(monkeypatch):
    def missing(name):
        raise ImportError(name)

    monkeypatch.setattr(bl.importlib, "import_module", missing)

    with pytest.raises(bl.VendorError):
        bl.BaostockListingInfoVendor().fetch([_cn()], {})
    with pytest.raises(bl.VendorError):
        bl.BaostockRiskWarningVendor().fetch([], {})
