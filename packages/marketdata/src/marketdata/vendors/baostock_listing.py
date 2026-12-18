"""Baostock 上市信息与风险警示名单(CN)。

`query_stock_basic` 逐只返回 ipoDate/outDate/status;`query_all_stock` 返回
指定交易日的全市场代码与简称,用于按名称识别 ST/*ST。Baostock 不覆盖北交所,
调用方应把缺失当作未知,不要用当前名称或相邻日期填补。

Baostock 使用进程级全局会话,本模块复用估值 vendor 的锁与登录状态,避免并发登录。
"""

from __future__ import annotations

import importlib
import logging
import re
import unicodedata
from datetime import date, timedelta

from marketdata.errors import VendorError
from marketdata.symbol import Market, Symbol
from marketdata.types import ListingInfo, RiskWarningStock
from marketdata.vendors.baostock_valuation import (
    BaostockBlockedError,
    _bs_code,
    _ensure_login,
    _is_beijing,
    _logout,
    consume_baostock_request,
    baostock_session,
)
from marketdata.vendors.base import ListingInfoVendor, RiskWarningVendor

logger = logging.getLogger(__name__)

_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")
_ST_RE = re.compile(r"^(?:\*?ST|SST|S\*ST)")


def _clean(value) -> str:
    return str(value or "").strip()


def _status(value) -> str:
    text = _clean(value)
    if text == "1":
        return "listed"
    if text == "0":
        return "delisted"
    return "unknown"


def is_st_name(name: str) -> bool:
    normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(name or ""))).upper()
    return bool(_ST_RE.match(normalized)) or "退市" in normalized or normalized.endswith("退")


def _row_values(result) -> list[str]:
    return list(result.get_row_data() or [])


def _query_all_listing(bs, requested_codes: dict[str, str], config: dict | None = None) -> list[ListingInfo]:
    """Read BaoStock's complete basic-security catalog in one request."""
    consume_baostock_request(config)
    result = bs.query_stock_basic()
    code = str(getattr(result, "error_code", "0"))
    if code != "0":
        message = str(getattr(result, "error_msg", code))
        if code == "10001011" or "黑名单用户" in message:
            raise BaostockBlockedError(
                f"baostock query_stock_basic blocked (error_code={code}): {message}", newly_blocked=True
            )
        raise VendorError(f"baostock query_stock_basic failed: {message}")
    out: list[ListingInfo] = []
    while result.next():
        row = _row_values(result)
        if len(row) < len(_FIELDS):
            continue
        full_code = _clean(row[0]).lower()
        symbol = requested_codes.get(full_code)
        if not symbol:
            continue
        out.append(
            ListingInfo(
                symbol=symbol,
                name=_clean(row[1]),
                ipo_date=_clean(row[2]) or None,
                out_date=_clean(row[3]) or None,
                status=_status(row[5]),
                source="baostock",
            )
        )
    return out


class BaostockListingInfoVendor(ListingInfoVendor):
    name = "baostock"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[ListingInfo]:
        cn_symbols = [
            s for s in symbols if s.market == Market.CN and not _is_beijing(s)
        ]
        if not cn_symbols:
            return []
        try:
            bs = importlib.import_module("baostock")
        except ImportError as exc:
            raise VendorError("baostock is not installed") from exc

        out: list[ListingInfo] = []
        with baostock_session(bs, config):
            try:
                requested_codes = {_bs_code(symbol).lower(): symbol.code for symbol in cn_symbols}
                out = _query_all_listing(bs, requested_codes, config)
            except BaostockBlockedError:
                raise
            except VendorError:
                _logout(bs)
                _ensure_login(bs, config)
                requested_codes = {_bs_code(symbol).lower(): symbol.code for symbol in cn_symbols}
                out = _query_all_listing(bs, requested_codes, config)
        return out


def _query_risk_warning(bs, day: date, config: dict | None = None) -> tuple[list[RiskWarningStock], bool]:
    """Return (stocks, day_was_available). Empty rows usually mean a non-trading day."""
    consume_baostock_request(config)
    result = bs.query_all_stock(day=day.isoformat())
    code = str(getattr(result, "error_code", "0"))
    if code != "0":
        message = str(getattr(result, "error_msg", code))
        if code == "10001011" or "黑名单用户" in message:
            raise BaostockBlockedError(
                f"baostock query_all_stock blocked (error_code={code}): {message}", newly_blocked=True
            )
        raise VendorError(f"baostock query_all_stock failed: {message}")
    stocks: list[RiskWarningStock] = []
    saw_rows = False
    while result.next():
        row = _row_values(result)
        if len(row) < 3:
            continue
        saw_rows = True
        symbol = _clean(row[0]).split(".")[-1]
        name = _clean(row[2])
        if len(symbol) == 6 and symbol.isdigit() and is_st_name(name):
            stocks.append(
                RiskWarningStock(
                    symbol=symbol,
                    name=name,
                    observed_at=day.isoformat(),
                    source="baostock",
                )
            )
    return stocks, saw_rows


class BaostockRiskWarningVendor(RiskWarningVendor):
    """按全市场简称识别 ST/*ST/退市整理股票。

    这是名称规则的可验证实现;若宿主另有交易所风险警示板名单,应优先使用该名单。
    """

    name = "baostock"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[RiskWarningStock]:
        try:
            bs = importlib.import_module("baostock")
        except ImportError as exc:
            raise VendorError("baostock is not installed") from exc

        try:
            start = date.fromisoformat(str(config.get("day") or ""))
        except ValueError:
            start = date.today()

        with baostock_session(bs, config):
            for offset in range(10):
                day = start - timedelta(days=offset)
                stocks, saw_rows = _query_risk_warning(bs, day, config)
                if saw_rows:
                    return stocks
        return []
