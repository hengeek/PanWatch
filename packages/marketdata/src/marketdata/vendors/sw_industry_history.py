"""申万行业分类历史 vendor(XLS)。

来源文件由 DataSource 配置提供(`xls_url` 或 `xls_path`),本模块不猜测官方下载
地址。解析只接受文件里实际存在的字段;缺少代码或生效日期的行会被跳过,不做填充。

必需列(大小写/空格不敏感):
- 股票代码: 股票代码 / 证券代码 / symbol / code
- 生效日期: 开始日期 / 纳入日期 / 生效日期 / 计入日期 / start_date

可选列: 行业代码、一级/二级行业代码与名称、更新日期。若没有独立行业代码,
优先使用二级代码,其次一级代码。官方"全部行业分类"文件只有股票代码/计入日期/
行业代码/更新日期;可通过 `code_url` 或 `code_path` 指向官方行业代码表补充一二级名称。
"""

from __future__ import annotations

import importlib
import logging
import ssl
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

import certifi

from marketdata.errors import VendorError
from marketdata.http import market_get
from marketdata.symbol import Market, Symbol
from marketdata.types import IndustryHistoryPoint
from marketdata.vendors.base import IndustryHistoryVendor

logger = logging.getLogger(__name__)

_ALIASES = {
    "symbol": ("股票代码", "证券代码", "代码", "symbol", "code"),
    "industry_code": ("行业代码", "申万行业代码", "industrycode", "industry_code"),
    "l1_code": ("一级行业代码", "申万一级代码", "一级代码", "l1code", "l1_code"),
    "l2_code": ("二级行业代码", "申万二级代码", "二级代码", "l2code", "l2_code"),
    "l1_name": ("一级行业名称", "申万一级行业名称", "一级行业", "l1name", "l1_name"),
    "l2_name": ("二级行业名称", "申万二级行业名称", "二级行业", "l2name", "l2_name"),
    "start_date": (
        "开始日期", "纳入日期", "生效日期", "计入日期", "起始日期", "startdate", "start_date",
    ),
    "update_date": ("更新日期", "修改日期", "updatedate", "update_date"),
}

_CODE_ALIASES = {
    "code": ("行业代码", "申万行业代码", "code", "industrycode"),
    "l1_name": ("一级行业名称", "申万一级行业名称", "一级行业", "l1name"),
    "l2_name": ("二级行业名称", "申万二级行业名称", "二级行业", "l2name"),
}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.swsresearch.com/institute_sw/home",
}

_SWS_INTERMEDIATE_CA = (
    Path(__file__).resolve().parents[1]
    / "certs"
    / "GeoTrustG2TLSCNRSA4096SHA2562022CA1.pem"
)


@lru_cache(maxsize=1)
def _default_verify_context() -> ssl.SSLContext:
    """Use certifi roots plus SWS Research's omitted TLS intermediate CA."""
    context = ssl.create_default_context(cafile=certifi.where())
    context.load_verify_locations(cafile=str(_SWS_INTERMEDIATE_CA))
    return context


def _normalize_header(value) -> str:
    text = str(value or "").strip().lower()
    return "".join(ch for ch in text if ch.isalnum() or "一" <= ch <= "鿿")


def _column_map(headers: list[str]) -> dict[str, int]:
    normalized = [_normalize_header(item) for item in headers]
    mapping: dict[str, int] = {}
    for key, aliases in _ALIASES.items():
        for alias in aliases:
            target = _normalize_header(alias)
            if target in normalized:
                mapping[key] = normalized.index(target)
                break
    return mapping


def _text(value) -> str:
    return str(value or "").strip()


def _symbol(value) -> str:
    text = (
        str(int(value))
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else _text(value)
    )
    code = "".join(ch for ch in text if ch.isdigit())
    if not code:
        return ""
    code = code[-6:].zfill(6)
    return code if len(code) == 6 else ""


def _date_value(value, xlrd_module, datemode: int) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return xlrd_module.xldate_as_datetime(value, datemode).date().isoformat()
        except Exception:  # noqa: BLE001 - 非日期数值按文本继续尝试
            pass
    text = _text(value).replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _read_bytes(config: dict, *, path_key: str = "xls_path", url_key: str = "xls_url") -> bytes:
    raw_path = config.get(path_key)
    if path_key == "xls_path":
        raw_path = raw_path or config.get("path")
    path = _text(raw_path)
    if path:
        try:
            return Path(path).expanduser().read_bytes()
        except OSError as exc:
            raise VendorError(f"申万行业文件读取失败: {exc}") from exc
    url = _text(
        config.get(url_key) or (config.get("url") if url_key == "xls_url" else "")
    )
    if not url:
        raise VendorError(f"申万行业 xls 地址未配置({url_key} / {path_key})")
    ca_bundle = _text(config.get("ca_bundle"))
    data = market_get(
        url,
        host_key="swsresearch",
        headers=_HEADERS,
        min_interval_s=0.5,
        parse="content",
        timeout=20.0,
        total_timeout=40.0,
        verify=ca_bundle or _default_verify_context(),
        symbol="sw-industry",
        log_label="申万行业分类",
    )
    if not data:
        raise VendorError("申万行业 xls 下载失败")
    return data


def _load_xlrd(xlrd_module=None):
    if xlrd_module is not None:
        return xlrd_module
    try:
        return importlib.import_module("xlrd")
    except ImportError as exc:
        raise VendorError("xlrd is not installed; install marketdata[sw]") from exc


def _open_sheet(data: bytes, xlrd_module):
    try:
        book = xlrd_module.open_workbook(file_contents=data)
    except Exception as exc:  # noqa: BLE001 - 解析失败必须显式报错
        raise VendorError(f"申万行业 xls 解析失败: {exc}") from exc
    if not book.nsheets:
        return None, book
    return book.sheet_by_index(0), book


def parse_industry_codes(data: bytes, *, xlrd_module=None) -> dict[str, tuple[str, str, str, str]]:
    """Parse the official industry code tree into code → (l1_code, l2_code, l1_name, l2_name)."""
    module = _load_xlrd(xlrd_module)
    sheet, _book = _open_sheet(data, module)
    if sheet is None or sheet.nrows < 2:
        return {}
    columns: dict[str, int] = {}
    normalized = [_normalize_header(sheet.cell_value(0, col)) for col in range(sheet.ncols)]
    for key, aliases in _CODE_ALIASES.items():
        for alias in aliases:
            target = _normalize_header(alias)
            if target in normalized:
                columns[key] = normalized.index(target)
                break
    if "code" not in columns:
        raise VendorError("申万行业代码表缺少行业代码列")
    raw: dict[str, tuple[str, str]] = {}
    for row_index in range(1, sheet.nrows):
        def cell(key: str):
            col = columns.get(key)
            return sheet.cell_value(row_index, col) if col is not None else ""

        code = "".join(ch for ch in _text(cell("code")) if ch.isdigit())
        if len(code) != 6:
            continue
        raw[code] = (_text(cell("l1_name")), _text(cell("l2_name")))
    out: dict[str, tuple[str, str, str, str]] = {}
    for code, (l1_name, l2_name) in raw.items():
        l1_code = f"{code[:2]}0000"
        l2_code = f"{code[:4]}00"
        resolved_l1 = l1_name or raw.get(l1_code, ("", ""))[0]
        resolved_l2 = l2_name or raw.get(l2_code, ("", ""))[1]
        out[code] = (l1_code, l2_code, resolved_l1, resolved_l2)
    return out


def _apply_code_tree(points: list[IndustryHistoryPoint], tree: dict[str, tuple[str, str, str, str]]) -> None:
    for point in points:
        if not point.industry_code:
            continue
        names = tree.get(point.industry_code)
        if names is None:
            continue
        l1_code, l2_code, l1_name, l2_name = names
        point.l1_code = point.l1_code or l1_code
        point.l2_code = point.l2_code or l2_code
        point.l1_name = point.l1_name or l1_name
        point.l2_name = point.l2_name or l2_name


def parse_industry_history(
    data: bytes, *, xlrd_module=None, symbols: set[str] | None = None
) -> list[IndustryHistoryPoint]:
    xlrd_module = _load_xlrd(xlrd_module)
    sheet, book = _open_sheet(data, xlrd_module)
    if sheet is None or sheet.nrows < 2:
        return []
    columns = _column_map([sheet.cell_value(0, col) for col in range(sheet.ncols)])
    if "symbol" not in columns or "start_date" not in columns:
        raise VendorError("申万行业 xls 缺少股票代码或生效日期列")

    out: list[IndustryHistoryPoint] = []
    for row_index in range(1, sheet.nrows):
        def cell(key: str):
            col = columns.get(key)
            return sheet.cell_value(row_index, col) if col is not None else ""

        code = _symbol(cell("symbol"))
        start_date = _date_value(cell("start_date"), xlrd_module, book.datemode)
        if not code or not start_date:
            continue
        if symbols is not None and code not in symbols:
            continue
        l1_code = _text(cell("l1_code"))
        l2_code = _text(cell("l2_code"))
        out.append(
            IndustryHistoryPoint(
                symbol=code,
                industry_code=_text(cell("industry_code")) or l2_code or l1_code,
                l1_code=l1_code,
                l2_code=l2_code,
                l1_name=_text(cell("l1_name")),
                l2_name=_text(cell("l2_name")),
                start_date=start_date,
                update_date=_date_value(cell("update_date"), xlrd_module, book.datemode)
                or None,
                source="sw",
            )
        )
    return out


class SwIndustryHistoryVendor(IndustryHistoryVendor):
    name = "sw"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[IndustryHistoryPoint]:
        wanted = {
            symbol.code
            for symbol in symbols
            if symbol.market == Market.CN
        }
        points = parse_industry_history(_read_bytes(config), symbols=wanted or None)
        if points and (config.get("code_url") or config.get("code_path")):
            try:
                tree = parse_industry_codes(
                    _read_bytes(config, path_key="code_path", url_key="code_url")
                )
                _apply_code_tree(points, tree)
            except VendorError as exc:
                # 代码表只是名称补充,失败不应丢掉已解析的历史区间。
                logger.warning("申万行业代码表不可用,保留仅有行业代码的记录: %s", exc)
        return points
