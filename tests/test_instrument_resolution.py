"""标的目录按代码/名称解析的回归测试(截图导入依赖它确认市场与证券代码)。"""

import pytest

from src.modules.market import instrument_service


CATALOG = [
    {"symbol": "00700", "name": "腾讯控股", "market": "HK"},
    {"symbol": "80700", "name": "腾讯控股-R", "market": "HK"},
    {"symbol": "600519", "name": "XD贵州茅", "market": "CN"},
    {"symbol": "AAPL", "name": "苹果", "market": "US"},
    {"symbol": "AAPW", "name": "苹果周收益ETF-Roundhill", "market": "US"},
    {"symbol": "0700", "name": "腾讯控股ADR", "market": "US"},
    {"symbol": "TCEHY", "name": "腾讯控股ADR", "market": "US"},
]


@pytest.fixture
def catalog(monkeypatch):
    # 行情源的搜索是模糊匹配:"贵州茅台" 也能命中 "XD贵州茅"。
    def fake_search(query: str, market: str = "", limit: int = 20):
        q = instrument_service._normalize_name(query)
        rows = []
        for item in CATALOG:
            if market and item["market"] != market:
                continue
            code = item["symbol"].upper()
            name = instrument_service._normalize_name(item["name"])
            if q in code or q in name or (len(q) >= 2 and q[:2] in name):
                rows.append(item)
        return rows[:limit]

    monkeypatch.setattr(instrument_service, "search_stocks", fake_search)


def test_exact_code_without_market_resolves_one_listing(catalog):
    result = instrument_service.resolve_import_instrument(symbol="00700")
    assert result == {
        "symbol": "00700", "name": "腾讯控股", "market": "HK", "asset_type": "stock",
    }


def test_name_only_resolves_unique_market_and_symbol(catalog):
    result = instrument_service.resolve_import_instrument(name="贵州茅台")
    assert (result["market"], result["symbol"]) == ("CN", "600519")
    assert result["name"] == "贵州茅台"


def test_name_match_ignores_ex_dividend_prefix(catalog):
    # 行情源在除权日返回 "XD贵州茅",截图里仍是干净的 "贵州茅台"。
    assert instrument_service.resolve_import_instrument(name="贵州茅台") is not None


def test_exact_name_preferred_over_longer_etf_names(catalog):
    result = instrument_service.resolve_import_instrument(name="苹果", market="US")
    assert (result["market"], result["symbol"]) == ("US", "AAPL")


def test_share_class_suffix_selects_its_own_listing(catalog):
    result = instrument_service.resolve_import_instrument(name="腾讯控股-R")
    assert result["symbol"] == "80700"
    result = instrument_service.resolve_import_instrument(name="腾讯控股")
    assert result["symbol"] == "00700"


def test_ambiguous_name_is_not_resolved(catalog):
    assert instrument_service.resolve_import_instrument(name="腾讯控股ADR") is None


def test_market_hint_restricts_resolution(catalog):
    result = instrument_service.resolve_import_instrument(name="腾讯控股", market="HK")
    assert (result["market"], result["symbol"]) == ("HK", "00700")


def test_global_exact_name_beats_fuzzy_match_in_reported_market(catalog):
    result = instrument_service.resolve_import_instrument(name="腾讯控股", market="US")
    assert (result["market"], result["symbol"]) == ("HK", "00700")


def test_code_match_wins_over_name(catalog):
    result = instrument_service.resolve_import_instrument(symbol="600519", name="茅台")
    assert (result["market"], result["symbol"]) == ("CN", "600519")


def test_search_failure_returns_none_instead_of_raising(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("provider down")

    monkeypatch.setattr(instrument_service, "search_stocks", boom)
    assert instrument_service.resolve_import_instrument(name="贵州茅台") is None
