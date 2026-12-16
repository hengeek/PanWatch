"""同花顺一致预期 EPS vendor(CN)。

直连 ``basic.10jqka.com.cn`` 的 F10 盈利预测页,解析“汇总--预测年报每股收益”
表格。只保留年度、均值 EPS 与预测机构数均可解析的记录;页面结构变化或字段
缺失时返回空列表并记录日志,不猜测数值、不用相邻年度填充。
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from html.parser import HTMLParser

from marketdata.http import market_get
from marketdata.symbol import Market, Symbol
from marketdata.types import ConsensusForecast
from marketdata.vendors.base import ConsensusVendor

logger = logging.getLogger(__name__)

_HOST = "basic.10jqka.com.cn"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "https://basic.10jqka.com.cn/",
}
_URL = "https://basic.10jqka.com.cn/new/{code}/worth.html"
_CAPTION_HINTS = ("预测年报每股收益", "每股收益")


class _TableParser(HTMLParser):
    """把页面中的表格解析成 caption + 行/单元格文本,忽略其它结构。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict] = []
        self._table: dict | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._caption: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self._table = {"caption": "", "rows": []}
        elif self._table is not None and tag == "caption":
            self._caption = []
        elif self._table is not None and tag == "tr":
            self._row = []
        elif self._row is not None and tag in {"td", "th"}:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            if self._row:
                self._table["rows"].append(self._row)
            self._row = None
        elif tag == "caption" and self._caption is not None and self._table is not None:
            self._table["caption"] = " ".join("".join(self._caption).split())
            self._caption = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)
        elif self._caption is not None:
            self._caption.append(data)


def _to_float(value: str) -> float | None:
    text = str(value or "").strip().replace(",", "")
    if not text or text in {"-", "--", "—"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _to_int(value: str) -> int | None:
    number = _to_float(value)
    if number is None or number < 0:
        return None
    return int(number)


def _pick_table(tables: list[dict]) -> dict | None:
    for table in tables:
        caption = str(table.get("caption") or "")
        if any(hint in caption for hint in _CAPTION_HINTS):
            return table
    return None


def parse_consensus_html(html: str, symbol: str = "") -> list[ConsensusForecast]:
    """解析 F10 盈利预测页。返回按财年升序的记录;结构不符返回空列表。"""
    parser = _TableParser()
    try:
        parser.feed(html or "")
    except Exception as exc:  # noqa: BLE001 - 页面异常按不可用处理,不猜测
        logger.warning("同花顺一致预期页面解析失败 %s: %s", symbol, exc)
        return []

    table = _pick_table(parser.tables)
    if table is None:
        logger.warning("同花顺一致预期页面未找到每股收益表格 %s", symbol)
        return []

    rows = table["rows"]
    header_index = next(
        (
            index
            for index, row in enumerate(rows)
            if any("年度" in cell for cell in row) and any("均值" in cell for cell in row)
        ),
        None,
    )
    if header_index is None:
        logger.warning("同花顺一致预期表格缺少表头 %s", symbol)
        return []

    header = rows[header_index]
    columns = {name: index for index, name in enumerate(header)}

    def find_column(*hints: str) -> int | None:
        for name, index in columns.items():
            if any(hint in name for hint in hints):
                return index
        return None

    year_index = find_column("年度")
    count_index = find_column("预测机构数", "机构数")
    eps_index = find_column("均值")
    if year_index is None or count_index is None or eps_index is None:
        logger.warning("同花顺一致预期表格字段不完整 %s", symbol)
        return []

    observed_at = datetime.now(UTC).isoformat(timespec="seconds")
    records: dict[int, ConsensusForecast] = {}
    for row in rows[header_index + 1:]:
        if len(row) <= max(year_index, count_index, eps_index):
            continue
        year_text = re.sub(r"\D", "", row[year_index])
        if len(year_text) != 4:
            continue
        year = int(year_text)
        eps_avg = _to_float(row[eps_index])
        analyst_count = _to_int(row[count_index])
        if eps_avg is None or analyst_count is None:
            continue
        records[year] = ConsensusForecast(
            symbol=symbol,
            fiscal_year=year,
            eps_avg=eps_avg,
            analyst_count=analyst_count,
            source="ths",
            observed_at=observed_at,
        )
    return [records[year] for year in sorted(records)]


class ThsConsensusVendor(ConsensusVendor):
    name = "ths"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[ConsensusForecast]:
        out: list[ConsensusForecast] = []
        timeout = float(config.get("timeout", 10.0) or 10.0)
        for symbol in symbols:
            if symbol.market != Market.CN:
                continue
            html = market_get(
                _URL.format(code=symbol.code),
                host_key=_HOST,
                headers=_HEADERS,
                encoding="gbk",
                timeout=timeout,
                min_interval_s=0.2,
                log_label=f"同花顺一致预期 {symbol.code}",
                symbol=symbol.code,
            )
            if not html:
                continue
            out.extend(parse_consensus_html(str(html), symbol.code))
        return out
