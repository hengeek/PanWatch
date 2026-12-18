"""Public instrument catalog operations used by business modules."""

from __future__ import annotations

import re

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.platform.marketdata.instruments import infer_asset_type
from src.platform.marketdata.stock_list import search_stocks
from src.platform.persistence.models import Stock

MARKETS = ("CN", "HK", "US")
# 行情源的名称会带除权除息标记(XD/XR/DR),截图里通常是干净简称。
# 人民币柜台等 -R 后缀保留,否则会和主板代码一起变成歧义匹配。
_NAME_PREFIX = re.compile(r"^(?:XD|XR|DR)(?=[一-鿿])")


def _normalize_name(value: str) -> str:
    text = _NAME_PREFIX.sub("", str(value or "").strip().upper())
    return re.sub(r"[\s\-_·•.,，。()（）/]+", "", text)


def _display_name(value: str) -> str:
    return _NAME_PREFIX.sub("", str(value or "").strip())


def _name_matches(candidate: str, target: str) -> bool:
    left, right = _normalize_name(candidate), _normalize_name(target)
    if not left or not right:
        return False
    if left == right:
        return True
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    return len(shorter) >= 2 and shorter in longer


def instrument_names_match(candidate: str, target: str) -> bool:
    """Compare a screenshot name with its catalog name after safe normalization."""
    return _name_matches(candidate, target)


def _prefer_exact_name(candidates: list[dict], target: str) -> list[dict]:
    """行情源的名称常带后缀(ETF 全称、-R 柜台),优先取名称完全一致的候选。"""
    normalized = _normalize_name(target)
    exact = [item for item in candidates if _normalize_name(item["name"]) == normalized]
    return exact or candidates


def _catalog_item(item: dict) -> dict:
    symbol = str(item.get("symbol") or "").strip().upper()
    name = _display_name(str(item.get("name") or "")) or symbol
    return {
        "symbol": symbol,
        "name": name,
        "market": str(item.get("market") or "").strip().upper(),
        "asset_type": infer_asset_type(name, item.get("asset_type")),
    }


def _unique(candidates: list[dict]) -> dict | None:
    matches = {(item["market"], item["symbol"]): item for item in candidates}
    if len(matches) != 1:
        return None
    return next(iter(matches.values()))


def resolve_import_instrument(
    *, symbol: str = "", name: str = "", market: str = ""
) -> dict | None:
    """Resolve a screenshot row to exactly one catalog instrument.

    A holdings screenshot often shows only a name, or a code without its
    market. The code is the stronger signal, so an exact code match wins;
    otherwise the visible name is searched across markets. Only an
    unambiguous result is accepted, so the user still picks manually when a
    name maps to several listings.
    """
    normalized_symbol = str(symbol or "").strip().upper()
    normalized_name = str(name or "").strip()
    normalized_market = str(market or "").strip().upper()
    market_hint = normalized_market if normalized_market in MARKETS else None

    def search(query: str, market_filter: str | None) -> list[dict]:
        try:
            items = search_stocks(query, market_filter or "", limit=100)
        except Exception:
            return []
        results = []
        for item in items:
            catalog = _catalog_item(item)
            if catalog["market"] not in MARKETS or not catalog["symbol"]:
                continue
            if market_filter and catalog["market"] != market_filter:
                continue
            results.append(catalog)
        return results

    if normalized_symbol:
        matched = _unique([item for item in search(normalized_symbol, market_hint) if item["symbol"] == normalized_symbol])
        if not matched and market_hint:
            # A vision model can misread the exchange while reading the ticker correctly.
            matched = _unique([item for item in search(normalized_symbol, None) if item["symbol"] == normalized_symbol])
        if matched:
            return matched
    if normalized_name and normalized_name.upper() != normalized_symbol:
        matched = [item for item in search(normalized_name, None) if _name_matches(item["name"], normalized_name)]
        normalized_target = _normalize_name(normalized_name)
        exact = [item for item in matched if _normalize_name(item["name"]) == normalized_target]
        # A global exact name is stronger evidence than a fuzzy hit in the
        # model-reported market (for example, an ADR name containing a company
        # name). Use the market hint only to break an exact-name ambiguity.
        if exact:
            resolved = _unique(exact)
            if not resolved and market_hint:
                resolved = _unique([item for item in exact if item["market"] == market_hint])
        else:
            resolved = None
            if market_hint:
                market_matches = [item for item in search(normalized_name, market_hint) if _name_matches(item["name"], normalized_name)]
                resolved = _unique(_prefer_exact_name(market_matches, normalized_name))
            if not resolved:
                resolved = _unique(matched)
        if resolved:
            # 名称是用户截图里看到的,优先保留;行情源名称可能带 XD/-R 等临时后缀。
            resolved = {**resolved, "name": normalized_name}
        return resolved
    return None


def find_exact_catalog_instrument(symbol: str, market: str) -> dict | None:
    """Return an exact market-catalog instrument match, if one is available."""
    normalized = symbol.strip().upper()
    for item in search_stocks(normalized, market, limit=50):
        if (
            str(item.get("symbol", "")).strip().upper() == normalized
            and str(item.get("market", "")).strip().upper() == market.upper()
        ):
            return {
                "symbol": normalized,
                "name": str(item.get("name") or normalized),
                "market": market.upper(),
                "asset_type": infer_asset_type(
                    str(item.get("name") or ""), item.get("asset_type")
                ),
            }
    return None


def get_or_create_import_instrument(db: Session, item: dict) -> Stock:
    """Resolve an existing stock or stage a new holdings-only instrument.

    导入持仓时新建的标的属于「仅在持仓中」，默认不加入关注列表；调用方之后
    会通过 :func:`enter_holding` 统一处理关注状态。
    """
    symbol = item["symbol"].strip().upper()
    market = item["market"].strip().upper()
    stock = (
        db.query(Stock)
        .filter(func.upper(Stock.symbol) == symbol, func.upper(Stock.market) == market)
        .order_by(Stock.id.asc())
        .first()
    )
    if stock:
        return stock

    max_order = db.query(func.max(Stock.sort_order)).scalar() or 0
    stock = Stock(
        symbol=symbol,
        name=item["name"].strip() or symbol,
        market=market,
        asset_type=infer_asset_type(item["name"], item.get("asset_type")),
        watched=False,
        sort_order=int(max_order) + 1,
    )
    db.add(stock)
    db.flush()
    return stock
