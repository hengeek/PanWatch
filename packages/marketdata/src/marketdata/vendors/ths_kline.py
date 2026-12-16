"""同花顺 A 股前复权日 K vendor（沪市、深市、北交所）。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from marketdata.errors import VendorError
from marketdata.http import market_post
from marketdata.symbol import Market, Symbol
from marketdata.types import Bar
from marketdata.vendors.base import KlineVendor

logger = logging.getLogger(__name__)

_URL = "https://quota-h.10jqka.com.cn/fuyao/common_hq_aggr/quote/v1/single_kline"
_HOST = "quota-h.10jqka.com.cn"
_TIMEZONE = ZoneInfo("Asia/Shanghai")
_DATA_FIELDS = ["1", "7", "8", "9", "11", "13", "19"]
_MARKET_PREFIXES = (
    (("60", "68"), "17"),  # 上海
    (("00", "30"), "33"),  # 深圳
    (("92", "4", "8"), "151"),  # 北京
)


def _ths_market(code: str) -> str:
    normalized = str(code or "").strip()
    if len(normalized) != 6 or not normalized.isdigit():
        return ""
    for prefixes, market in _MARKET_PREFIXES:
        if normalized.startswith(prefixes):
            return market
    return ""


def fetch_ths_kline(code: str, config: dict | None = None) -> list[Bar]:
    """Fetch adjusted daily bars for one supported A-share code.

    The endpoint returns every bar since ``begin_time``. Five calendar years
    provide a margin over the 1,001 sessions needed by the left-side 1,000-day
    low metric while keeping responses bounded for common listings.
    """
    normalized = str(code or "").strip()
    market_code = _ths_market(normalized)
    if not market_code:
        return []

    now = datetime.now(_TIMEZONE)
    end_at = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    begin_at = end_at - timedelta(days=365 * 5)
    body = {
        "code_list": [{"codes": [normalized], "market": market_code}],
        "data_fields": _DATA_FIELDS,
        "trade_class": "intraday",
        "time_period": "day_1",
        "trade_date": -1,
        "begin_time": int(begin_at.timestamp() * 1000),
        "end_time": int(end_at.timestamp() * 1000) - 1,
        "adjust_type": "forward",
    }
    payload = market_post(
        _URL,
        host_key=_HOST,
        json_body=body,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Content-Type": "application/json",
            "Referer": "https://stock.10jqka.com.cn/",
        },
        min_interval_s=0.2,
        timeout=15,
        retries=1,
        total_timeout=30,
        parse="json",
        log_label="同花顺 A 股 K 线",
        symbol=normalized,
    )
    if not isinstance(payload, dict) or str(payload.get("status_code")) != "0":
        if payload is None:
            return []
        raise VendorError(f"ths kline returned invalid status: {str(payload)[:180]}")

    data = payload.get("data")
    quote_data = data.get("quote_data") if isinstance(data, dict) else None
    if not isinstance(quote_data, list) or not quote_data:
        return []
    record = next(
        (
            item for item in quote_data
            if isinstance(item, dict)
            and str(item.get("market")) == market_code
            and str(item.get("code")) == normalized
        ),
        None,
    )
    if record is None:
        raise VendorError(f"ths kline response did not match CN symbol {normalized}")
    fields = [str(value) for value in record.get("data_fields") or []]
    if fields and fields != _DATA_FIELDS:
        raise VendorError(f"ths kline fields changed for {normalized}: {fields}")

    bars: dict[str, Bar] = {}
    for row in record.get("value") or []:
        if not isinstance(row, (list, tuple)) or len(row) != len(_DATA_FIELDS):
            continue
        try:
            observed_at = datetime.fromtimestamp(float(row[0]) / 1000.0, _TIMEZONE)
            day = observed_at.date().isoformat()
            bar = Bar(
                date=day,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
            )
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if min(bar.open, bar.high, bar.low, bar.close) > 0:
            bars[day] = bar
    return [bars[day] for day in sorted(bars)]


class ThsKlineVendor(KlineVendor):
    name = "ths"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[Bar]:
        if not symbols:
            return []
        symbol = symbols[0]
        if symbol.market != Market.CN:
            return []
        return fetch_ths_kline(symbol.code, config)


# Keep the old import name available for installations that reference it.
ThsBeijingKlineVendor = ThsKlineVendor
fetch_ths_beijing_kline = fetch_ths_kline
