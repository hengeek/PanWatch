"""东方财富日频估值历史 vendor(CN, RPT_VALUEANALYSIS_DET)。

该接口按交易日返回 PE_TTM/PB_MRQ 等估值指标。单次请求支持多个证券，
调用方应限制批大小以控制响应体积；供应商接口属于公开网页 API，字段可能调整。
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta

from marketdata.errors import VendorError
from marketdata.http import market_get
from marketdata.symbol import Market, Symbol
from marketdata.types import ValuationPoint
from marketdata.vendors.base import ValuationHistoryVendor

logger = logging.getLogger(__name__)

_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_HOST = "datacenter-web.eastmoney.com"
_CODE_RE = re.compile(r"^\d{6}$")
_MAX_PAGE_SIZE = 5000
_MAX_PAGES = 20


def _number(value) -> float | None:
    if value is None or value == "" or value == "-":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _request_page(codes: list[str], start_date: str, end_date: str, page: int) -> dict:
    code_filter = ",".join(f'"{code}"' for code in codes)
    params = {
        "reportName": "RPT_VALUEANALYSIS_DET",
        "columns": "ALL",
        "quoteColumns": "",
        "source": "WEB",
        "client": "WEB",
        "filter": (
            f"(SECURITY_CODE in ({code_filter}))"
            f"(TRADE_DATE>='{start_date}')(TRADE_DATE<='{end_date}')"
        ),
        "sortColumns": "TRADE_DATE",
        "sortTypes": "1",
        "pageSize": _MAX_PAGE_SIZE,
        "pageNumber": page,
    }
    payload = market_get(
        _URL,
        host_key=_HOST,
        params=params,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://data.eastmoney.com/",
        },
        min_interval_s=0.15,
        timeout=15,
        retries=1,
        total_timeout=25,
        parse="json",
        symbol=",".join(codes),
        log_label="东财估值历史/RPT_VALUEANALYSIS_DET",
    )
    if not isinstance(payload, dict):
        raise VendorError("Eastmoney valuation request failed or returned invalid JSON")
    message = str(payload.get("message") or "")
    if message and message.lower() not in {"ok", "success"}:
        if message in {"返回数据为空", "数据为空", "没有相关数据"}:
            return {"data": [], "pages": 0}
        raise VendorError(f"Eastmoney valuation API error: {message}")
    result = payload.get("result")
    if result is None:
        return {"data": [], "pages": 0}
    if not isinstance(result, dict):
        raise VendorError("Eastmoney valuation response has invalid result")
    rows = result.get("data")
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        raise VendorError("Eastmoney valuation response has invalid data rows")
    try:
        pages = int(result.get("pages") or (1 if rows else 0))
    except (TypeError, ValueError):
        raise VendorError("Eastmoney valuation response has invalid page count")
    return {"data": rows, "pages": pages}


class EastmoneyValuationHistoryVendor(ValuationHistoryVendor):
    name = "eastmoney"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[ValuationPoint]:
        cn_symbols = [
            symbol for symbol in symbols
            if symbol.market == Market.CN and _CODE_RE.fullmatch(symbol.code)
        ]
        if not cn_symbols:
            return []

        end_date = str(config.get("end_date") or date.today().isoformat())
        start_date = str(config.get("start_date") or (date.today() - timedelta(days=365 * 5)).isoformat())
        try:
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
        except ValueError as exc:
            raise VendorError("Eastmoney valuation dates must use YYYY-MM-DD") from exc
        if start > end:
            raise VendorError("Eastmoney valuation start_date is after end_date")

        codes = list(dict.fromkeys(symbol.code for symbol in cn_symbols))
        first = _request_page(codes, start_date, end_date, 1)
        if first["pages"] > _MAX_PAGES:
            raise VendorError(f"Eastmoney valuation response exceeds {_MAX_PAGES} pages")
        rows = list(first["data"])
        for page in range(2, first["pages"] + 1):
            rows.extend(_request_page(codes, start_date, end_date, page)["data"])

        requested = set(codes)
        out: list[ValuationPoint] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("SECURITY_CODE") or "").strip()
            raw_day = str(row.get("TRADE_DATE") or "").strip()
            day = raw_day[:10]
            if code not in requested or not day:
                continue
            try:
                observed_day = date.fromisoformat(day)
            except ValueError:
                continue
            if observed_day < start or observed_day > end:
                continue
            out.append(
                ValuationPoint(
                    date=day,
                    pe_ttm=_number(row.get("PE_TTM")),
                    pb=_number(row.get("PB_MRQ")),
                    ps_ttm=_number(row.get("PS_TTM")),
                    pcf=_number(row.get("PCF_OCF_TTM")),
                    trade_status="unknown",
                    is_st=None,
                    source=self.name,
                    symbol=code,
                )
            )
        out.sort(key=lambda point: (point.symbol, point.date))
        return out
