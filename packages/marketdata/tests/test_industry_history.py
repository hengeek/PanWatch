"""Shenwan industry history XLS parser and vendor."""

from __future__ import annotations

from datetime import datetime

import pytest

from marketdata.symbol import Symbol
from marketdata.vendors import sw_industry_history as sw


class _Sheet:
    def __init__(self, rows):
        self.rows = rows

    @property
    def nrows(self):
        return len(self.rows)

    @property
    def ncols(self):
        return len(self.rows[0]) if self.rows else 0

    def cell_value(self, row, col):
        return self.rows[row][col]


class _Book:
    nsheets = 1
    datemode = 0

    def __init__(self, rows):
        self.sheet = _Sheet(rows)

    def sheet_by_index(self, index):
        return self.sheet


class _FakeXlrd:
    def __init__(self, rows):
        self.book = _Book(rows)

    def open_workbook(self, file_contents):
        return self.book

    def xldate_as_datetime(self, value, datemode):
        return datetime(2026, 1, 5)


def _rows():
    return [
        ["股票代码", "行业代码", "一级行业代码", "一级行业名称", "二级行业代码", "二级行业名称", "开始日期", "更新日期"],
        ["600519", "801120", "801120", "食品饮料", "801123", "白酒", "2014-01-01", "2024-06-01"],
        ["000001", "801780", "801780", "银行", "801782", "股份制银行", "2021-01-01", ""],
        ["", "801999", "", "", "", "", "2020-01-01", ""],
        ["600519", "801120", "801120", "食品饮料", "801123", "白酒", "", ""],
    ]


def test_parse_maps_aliases_and_skips_incomplete_rows():
    points = sw.parse_industry_history(b"xlsx", xlrd_module=_FakeXlrd(_rows()))

    assert [(p.symbol, p.industry_code, p.l1_name, p.l2_name) for p in points] == [
        ("600519", "801120", "食品饮料", "白酒"),
        ("000001", "801780", "银行", "股份制银行"),
    ]
    assert points[0].start_date == "2014-01-01"
    assert points[0].update_date == "2024-06-01"
    assert points[0].source == "sw"


def test_parse_filters_requested_symbols_and_accepts_numeric_dates():
    rows = [
        ["证券代码", "申万一级行业名称", "生效日期"],
        [600519, "食品饮料", 46027],
        [1, "银行", "20250106"],
    ]
    points = sw.parse_industry_history(
        b"xlsx", xlrd_module=_FakeXlrd(rows), symbols={"600519"}
    )

    assert len(points) == 1
    assert points[0].symbol == "600519"
    assert points[0].start_date == "2026-01-05"
    assert points[0].industry_code == ""


def test_parse_rejects_missing_required_columns():
    fake = _FakeXlrd([["股票代码"], ["600519"]])
    with pytest.raises(sw.VendorError):
        sw.parse_industry_history(b"xlsx", xlrd_module=fake)


def test_parse_requires_xlrd_when_not_injected(monkeypatch):
    def missing(name):
        raise ImportError(name)

    monkeypatch.setattr(sw.importlib, "import_module", missing)
    with pytest.raises(sw.VendorError):
        sw.parse_industry_history(b"xlsx")


def test_vendor_reads_local_file_and_filters_symbols(tmp_path, monkeypatch):
    path = tmp_path / "sw.xls"
    path.write_bytes(b"fake-xls")
    fake_xlrd = _FakeXlrd(_rows())
    monkeypatch.setattr(sw.importlib, "import_module", lambda name: fake_xlrd)

    points = sw.SwIndustryHistoryVendor().fetch(
        [Symbol.parse("600519", market="CN")], {"xls_path": str(path)}
    )

    assert [p.symbol for p in points] == ["600519"]


def test_vendor_requires_configured_source():
    with pytest.raises(sw.VendorError, match="xls"):
        sw.SwIndustryHistoryVendor().fetch([Symbol.parse("600519", market="CN")], {})


def test_vendor_reports_unreadable_local_file(tmp_path):
    with pytest.raises(sw.VendorError, match="读取失败"):
        sw.SwIndustryHistoryVendor().fetch(
            [Symbol.parse("600519", market="CN")],
            {"xls_path": str(tmp_path / "missing.xls")},
        )


class _MultiBookXlrd(_FakeXlrd):
    """Choose the sheet by file bytes; lets one fake serve main + code-tree files."""

    def __init__(self, books):
        self.books = books

    def open_workbook(self, file_contents):
        return _Book(self.books[file_contents])


def test_parse_accepts_official_included_date_header():
    rows = [
        ["股票代码", "计入日期", "行业代码", "更新日期"],
        ["000001", 41691, "480301", 46006],
    ]
    points = sw.parse_industry_history(
        b"main", xlrd_module=_MultiBookXlrd({b"main": rows})
    )

    assert len(points) == 1
    assert points[0].symbol == "000001"
    assert points[0].industry_code == "480301"
    assert points[0].start_date == "2026-01-05"


def test_parse_industry_codes_derives_parent_codes_and_names():
    rows = [
        ["行业代码", "一级行业名称", "二级行业名称", "三级行业名称"],
        ["480000", "银行", "", ""],
        ["480300", "银行", "股份制银行", ""],
        ["480301", "银行", "股份制银行", "国有大型银行"],
    ]

    tree = sw.parse_industry_codes(
        b"codes", xlrd_module=_MultiBookXlrd({b"codes": rows})
    )

    assert tree["480301"] == ("480000", "480300", "银行", "股份制银行")
    assert tree["480000"] == ("480000", "480000", "银行", "")


def test_vendor_enriches_official_rows_with_code_tree(tmp_path, monkeypatch):
    main = tmp_path / "StockClassifyUse_stock.xls"
    codes = tmp_path / "SwClassCode_2021.xls"
    main.write_bytes(b"main")
    codes.write_bytes(b"codes")
    main_rows = [
        ["股票代码", "计入日期", "行业代码", "更新日期"],
        ["000001", 41691, "480301", 46006],
    ]
    code_rows = [
        ["行业代码", "一级行业名称", "二级行业名称", "三级行业名称"],
        ["480000", "银行", "", ""],
        ["480300", "银行", "股份制银行", ""],
        ["480301", "银行", "股份制银行", "国有大型银行"],
    ]
    fake = _MultiBookXlrd({b"main": main_rows, b"codes": code_rows})
    monkeypatch.setattr(sw.importlib, "import_module", lambda name: fake)

    points = sw.SwIndustryHistoryVendor().fetch(
        [Symbol.parse("000001", market="CN")],
        {"xls_path": str(main), "code_path": str(codes)},
    )

    assert len(points) == 1
    assert points[0].l1_name == "银行"
    assert points[0].l2_name == "股份制银行"
    assert points[0].l1_code == "480000"
    assert points[0].l2_code == "480300"


def test_vendor_keeps_rows_when_code_tree_is_unreadable(tmp_path, monkeypatch):
    main = tmp_path / "StockClassifyUse_stock.xls"
    main.write_bytes(b"main")
    rows = [
        ["股票代码", "计入日期", "行业代码", "更新日期"],
        ["000001", 41691, "480301", 46006],
    ]
    fake = _MultiBookXlrd({b"main": rows})
    monkeypatch.setattr(sw.importlib, "import_module", lambda name: fake)

    points = sw.SwIndustryHistoryVendor().fetch(
        [Symbol.parse("000001", market="CN")],
        {"xls_path": str(main), "code_path": str(tmp_path / "missing.xls")},
    )

    assert len(points) == 1
    assert points[0].industry_code == "480301"
    assert points[0].l2_name == ""
