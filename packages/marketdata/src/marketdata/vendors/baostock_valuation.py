"""Baostock 估值历史 vendor(CN 日频 PE/PB/PS/PCF)。

Baostock 是 TCP 客户端库,内部使用进程级全局会话,不能并发调用。
本 vendor 用模块级锁把所有请求串行化,并在失败时注销后重试一次。

数据口径:
- ``peTTM`` / ``pbMRQ`` / ``psTTM`` / ``pcfNcfTTM`` 由 Baostock 直接给出;
- ``turnover`` 是换手率(%);
- ``tradestatus`` 1=正常交易、0=停牌;
- ``isST`` 1=ST、0=非 ST。

不支持北交所;调用方应把缺失当作缺失,不要用 0 或相邻日期填充。
"""

from __future__ import annotations

import importlib
import logging
import threading
from datetime import date, timedelta

from marketdata.errors import VendorError
from marketdata.symbol import Market, Symbol
from marketdata.types import ValuationPoint
from marketdata.vendors.base import ValuationHistoryVendor

logger = logging.getLogger(__name__)

_FIELDS = "date,code,peTTM,pbMRQ,psTTM,pcfNcfTTM,turnover,tradestatus,isST"
_SESSION_LOCK = threading.Lock()
_logged_in = False


def _is_beijing(symbol: Symbol) -> bool:
    """Baostock 不提供北交所数据;提前跳过,避免逐只失败并重建会话。"""
    return symbol.code.startswith(("920", "4", "8"))


def _bs_code(symbol: Symbol) -> str:
    code = symbol.code
    if code.startswith(("5", "6")) or code.startswith("900"):
        return f"sh.{code}"
    return f"sz.{code}"


def _to_float(value) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _trade_status(value) -> str:
    text = str(value or "").strip()
    if text == "1":
        return "trading"
    if text == "0":
        return "suspended"
    return "unknown"


def _is_st(value) -> bool | None:
    text = str(value or "").strip()
    if text == "1":
        return True
    if text == "0":
        return False
    return None


def _row_values(result) -> list[str]:
    fields = list(getattr(result, "fields", []) or [])
    row = list(result.get_row_data() or [])
    if fields and len(fields) == len(row):
        return row
    return row


def _parse_row(row: list[str], symbol: Symbol) -> ValuationPoint | None:
    # 字段顺序与 _FIELDS 一致;Baostock 保证返回顺序。
    if len(row) < 9:
        return None
    day = str(row[0] or "").strip()
    if not day:
        return None
    return ValuationPoint(
        date=day,
        pe_ttm=_to_float(row[2]),
        pb=_to_float(row[3]),
        ps_ttm=_to_float(row[4]),
        pcf=_to_float(row[5]),
        turnover_rate=_to_float(row[6]),
        trade_status=_trade_status(row[7]),
        is_st=_is_st(row[8]),
        source="baostock",
    )


def _ensure_login(bs) -> None:
    global _logged_in
    if _logged_in:
        return
    result = bs.login()
    code = str(getattr(result, "error_code", "0"))
    if code != "0":
        raise VendorError(f"baostock login failed: {getattr(result, 'error_msg', code)}")
    _logged_in = True


def _logout(bs) -> None:
    global _logged_in
    try:
        bs.logout()
    except Exception:  # noqa: BLE001 - 注销失败不覆盖原始错误
        pass
    _logged_in = False


def _query(bs, symbol: Symbol, start_date: str, end_date: str) -> list[ValuationPoint]:
    result = bs.query_history_k_data_plus(
        _bs_code(symbol),
        _FIELDS,
        start_date=start_date,
        end_date=end_date,
        frequency="d",
        adjustflag="3",
    )
    code = str(getattr(result, "error_code", "0"))
    if code != "0":
        raise VendorError(f"baostock query failed: {getattr(result, 'error_msg', code)}")
    points: list[ValuationPoint] = []
    while result.next():
        point = _parse_row(_row_values(result), symbol)
        if point is not None:
            points.append(point)
    return points


class BaostockValuationVendor(ValuationHistoryVendor):
    name = "baostock"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[ValuationPoint]:
        cn_symbols = [s for s in symbols if s.market == Market.CN and not _is_beijing(s)]
        if not cn_symbols:
            return []
        try:
            bs = importlib.import_module("baostock")
        except ImportError as exc:
            raise VendorError("baostock is not installed") from exc

        end_date = str(config.get("end_date") or date.today().isoformat())
        start_date = str(config.get("start_date") or (date.today() - timedelta(days=365 * 5)).isoformat())

        out: list[ValuationPoint] = []
        with _SESSION_LOCK:
            _ensure_login(bs)
            for symbol in cn_symbols:
                try:
                    out.extend(_query(bs, symbol, start_date, end_date))
                except VendorError:
                    # 会话可能因空闲/网络中断失效:注销后重建一次。
                    _logout(bs)
                    _ensure_login(bs)
                    out.extend(_query(bs, symbol, start_date, end_date))
        return out
