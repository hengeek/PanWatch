"""沪深北交易所当前证券目录 + 东方财富指定日期停复牌记录。

目录经 AKShare 调用沪/深/北交易所公开代码名单,不经过 BaoStock 或 Eastmoney push2;
停复牌按精确交易日从 Eastmoney Data Center 查询。该 vendor 是市场级数据源,每轮左侧
快照只需调用一次,不能在逐股 verifier 中重复抓取。

交易所名单是当前快照而非历史成分。代码缺席时返回未知,不推断退市；停复牌接口失败时
仍返回已验证的上市/ST 信息,但 `trading_status` 保持 unknown 并附原因。
"""

from __future__ import annotations

import importlib
import json
import logging
import re
import subprocess
import sys
import threading
import time
import unicodedata
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
from datetime import date, datetime, timezone

from marketdata.errors import VendorError
from marketdata.request_policy import provider_request
from marketdata.http import market_get
from marketdata.symbol import Symbol
from marketdata.types import SecurityStatus
from marketdata.vendors.base import SecurityStatusVendor

logger = logging.getLogger(__name__)

_CODE_RE = re.compile(r"^\d{6}$")
_ST_RE = re.compile(r"^(?:\*?ST|SST|S\*ST)")
_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_DATACENTER_HOST = "datacenter-web.eastmoney.com"
_EASTMONEY_TFP_URL = "https://data.eastmoney.com/tfpxx/"
_EXCHANGE_URLS = {
    "SSE": "https://www.sse.com.cn/assortment/stock/list/share/",
    "SZSE": "https://www.szse.cn/market/product/stock/list/",
    "BSE": "https://www.bse.cn/nq/listedcompany.html",
}
_EXCHANGE_CATALOG_TTL_SECONDS = 6 * 60 * 60
_DEFAULT_TIMEOUT_SECONDS = 35.0

_CATALOG_LOCK = threading.Lock()
_CATALOG_CACHE: tuple[float, str, tuple[tuple[str, str, str], ...]] | None = None
_CATALOG_FUTURE: Future[tuple[str, tuple[tuple[str, str, str], ...]]] | None = None


def _cell(row: dict, *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None:
            text = str(value).strip()
            if text and text.lower() != "nan":
                return text
    return ""


def _code(value: object) -> str:
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    digits = re.sub(r"\D", "", text)
    return digits.zfill(6) if digits else ""


def _records(frame: object, *, code_keys: tuple[str, ...], name_keys: tuple[str, ...]) -> list[tuple[str, str]]:
    try:
        rows = frame.to_dict(orient="records")
    except Exception as exc:
        raise VendorError(f"交易所证券目录返回了无法解析的数据: {exc}") from exc
    result: list[tuple[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = _code(_cell(row, *code_keys))
        if _CODE_RE.fullmatch(symbol):
            result.append((symbol, _cell(row, *name_keys)))
    return result


def _normalize_name(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).upper()


def _security_state(name: str) -> str:
    normalized = _normalize_name(name)
    if not normalized:
        return "unknown"
    if "退市" in normalized or normalized.endswith("退"):
        return "delisting"
    if _ST_RE.match(normalized):
        return "st"
    return "normal"


def _uncached_akshare_call(ak: object, name: str, *args, **kwargs):
    function = getattr(ak, name, None)
    if function is None:
        raise VendorError(f"AKShare 缺少接口 {name}，请升级运行依赖")
    # AKShare decorates several exchange lists with an unbounded lru_cache. Bypass
    # that process-lifetime cache so our explicit six-hour snapshot TTL is honored.
    with provider_request("public_exchange", 0.5):
        return getattr(function, "__wrapped__", function)(*args, **kwargs)


def _fetch_exchange_catalog() -> tuple[str, tuple[tuple[str, str, str], ...]]:
    try:
        ak = importlib.import_module("akshare")
    except ImportError as exc:
        raise VendorError("AKShare 未安装，无法读取交易所证券目录") from exc

    try:
        feeds = [
            (
                "SSE",
                _uncached_akshare_call(ak, "stock_info_sh_name_code", symbol="主板A股"),
                ("证券代码",),
                ("证券简称",),
            ),
            (
                "SSE",
                _uncached_akshare_call(ak, "stock_info_sh_name_code", symbol="科创板"),
                ("证券代码",),
                ("证券简称",),
            ),
            (
                "SZSE",
                _uncached_akshare_call(ak, "stock_info_sz_name_code", symbol="A股列表"),
                ("A股代码", "证券代码"),
                ("A股简称", "证券简称"),
            ),
            (
                "BSE",
                _uncached_akshare_call(ak, "stock_info_bj_name_code"),
                ("证券代码", "A股代码"),
                ("证券简称", "A股简称"),
            ),
        ]
    except Exception as exc:
        raise VendorError(f"读取沪深北交易所证券目录失败: {type(exc).__name__}: {exc}") from exc

    counts = {"SSE": 0, "SZSE": 0, "BSE": 0}
    catalog: dict[str, tuple[str, str]] = {}
    for exchange, frame, code_keys, name_keys in feeds:
        rows = _records(frame, code_keys=code_keys, name_keys=name_keys)
        for symbol, name in rows:
            catalog[symbol] = (name, exchange)
            counts[exchange] += 1

    # Fail closed on empty/truncated exchange replies. Thresholds intentionally leave
    # headroom for normal delistings, while detecting a broken or partial response.
    minimums = {"SSE": 1500, "SZSE": 2000, "BSE": 250}
    short = {name: (counts[name], minimum) for name, minimum in minimums.items() if counts[name] < minimum}
    if short or len(catalog) < 4500:
        raise VendorError(f"交易所证券目录覆盖不足: counts={counts}, unique={len(catalog)}")

    observed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = tuple((symbol, name, exchange) for symbol, (name, exchange) in sorted(catalog.items()))
    return observed_at, rows


def _start_catalog_fetch(future: Future, timeout_seconds: float) -> None:
    def run() -> None:
        try:
            # Some AKShare wrappers use requests without a timeout argument. Run
            # them in a child process so a stalled exchange host cannot leave a
            # Python worker thread (and all future refreshes) stuck forever.
            script = (
                "import json; "
                "from marketdata.vendors.exchange_status import _fetch_exchange_catalog; "
                "observed, rows = _fetch_exchange_catalog(); "
                "print('PANWATCH_EXCHANGE_CATALOG=' + json.dumps({'observed_at': observed, 'rows': rows}))"
            )
            completed = subprocess.run(
                [sys.executable, "-c", script],
                capture_output=True,
                text=True,
                timeout=max(1.0, timeout_seconds),
                check=True,
            )
            marker = "PANWATCH_EXCHANGE_CATALOG="
            payload = next(
                line[len(marker):]
                for line in reversed(completed.stdout.splitlines())
                if line.startswith(marker)
            )
            decoded = json.loads(payload)
            result = (
                str(decoded["observed_at"]),
                tuple(tuple(str(value) for value in row) for row in decoded["rows"]),
            )
            future.set_result(result)
        except subprocess.TimeoutExpired as exc:
            future.set_exception(VendorError(f"读取沪深北交易所目录超过 {timeout_seconds:g} 秒"))
        except subprocess.CalledProcessError as exc:
            detail = str(exc.stderr or "").strip()[-500:]
            future.set_exception(VendorError(f"读取沪深北交易所目录失败: {detail or exc}"))
        except BaseException as exc:
            future.set_exception(exc)

    threading.Thread(target=run, name="marketdata-exchange-catalog", daemon=True).start()


def _exchange_catalog(timeout_seconds: float) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    global _CATALOG_CACHE, _CATALOG_FUTURE
    with _CATALOG_LOCK:
        now = time.monotonic()
        if _CATALOG_CACHE and now - _CATALOG_CACHE[0] < _EXCHANGE_CATALOG_TTL_SECONDS:
            return _CATALOG_CACHE[1], _CATALOG_CACHE[2]
        future = _CATALOG_FUTURE
        if future is None:
            future = Future()
            _CATALOG_FUTURE = future
            _start_catalog_fetch(future, timeout_seconds)

    try:
        # Give the child process a short grace period to exit after its deadline.
        result = future.result(timeout=max(2.0, timeout_seconds + 2.0))
    except FutureTimeoutError as exc:
        raise VendorError(f"读取交易所目录超过 {timeout_seconds:g} 秒，状态保留未知") from exc
    except Exception as exc:
        with _CATALOG_LOCK:
            if _CATALOG_FUTURE is future:
                _CATALOG_FUTURE = None
        if isinstance(exc, VendorError):
            raise
        raise VendorError(f"读取交易所证券目录失败: {type(exc).__name__}: {exc}") from exc

    with _CATALOG_LOCK:
        if _CATALOG_FUTURE is future:
            _CATALOG_CACHE = (time.monotonic(), result[0], result[1])
            _CATALOG_FUTURE = None
    return result


def _tfp_page(day: str, page: int) -> dict:
    payload = market_get(
        _DATACENTER_URL,
        host_key=_DATACENTER_HOST,
        params={
            "sortColumns": "SUSPEND_START_DATE",
            "sortTypes": "-1",
            "pageSize": 500,
            "pageNumber": page,
            "reportName": "RPT_CUSTOM_SUSPEND_DATA_INTERFACE",
            "columns": "ALL",
            "source": "WEB",
            "client": "WEB",
            "filter": f'(MARKET="全部")(DATETIME=\'{day}\')',
        },
        headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": _EASTMONEY_TFP_URL,
        },
        min_interval_s=0.2,
        timeout=8.0,
        retries=1,
        total_timeout=18.0,
        parse="json",
        log_label="东财停复牌/RPT_CUSTOM_SUSPEND_DATA_INTERFACE",
    )
    if not isinstance(payload, dict):
        raise VendorError("东财停复牌接口请求失败或返回无效 JSON")
    message = str(payload.get("message") or "").strip()
    result = payload.get("result")
    if result is None:
        if message in {"返回数据为空", "数据为空", "没有相关数据"}:
            return {"data": [], "pages": 0}
        raise VendorError(f"东财停复牌接口缺少 result: {message or 'unknown response'}")
    if not isinstance(result, dict):
        raise VendorError("东财停复牌接口 result 格式无效")
    rows = result.get("data") or []
    if not isinstance(rows, list):
        raise VendorError("东财停复牌接口 data 格式无效")
    try:
        pages = int(result.get("pages") or (1 if rows else 0))
    except (TypeError, ValueError) as exc:
        raise VendorError("东财停复牌接口 pages 格式无效") from exc
    if pages < 0 or pages > 5:
        raise VendorError(f"东财停复牌接口分页数量异常: {pages}")
    if pages > 0 and not rows:
        raise VendorError("东财停复牌接口页数非零但未返回记录")
    return {"data": rows, "pages": pages}


def _suspensions(day: str) -> list[dict]:
    first = _tfp_page(day, 1)
    rows = list(first["data"])
    for page in range(2, first["pages"] + 1):
        rows.extend(_tfp_page(day, page)["data"])
    return rows


def _suspension_details(rows: list[dict]) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = _code(_cell(row, "SECURITY_CODE", "代码", "证券代码"))
        if not _CODE_RE.fullmatch(symbol):
            continue
        result[symbol] = {
            "reason": _cell(row, "SUSPEND_REASON", "停牌原因", "SUSPEND_REASON_NAME"),
            "period": _cell(row, "SUSPEND_PERIOD", "停牌期限"),
        }
    if rows and not result:
        raise VendorError("东财停复牌接口返回了记录，但无法识别证券代码字段")
    return result


class ExchangeSecurityStatusVendor(SecurityStatusVendor):
    """交易所目录负责上市/ST 名称,Eastmoney Data Center 负责指定日停复牌。"""

    name = "exchange_status"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[SecurityStatus]:
        try:
            day = date.fromisoformat(str((config or {}).get("date") or ""))
        except ValueError as exc:
            raise VendorError("security_status 必须提供有效的 date (YYYY-MM-DD)") from exc
        day_text = day.isoformat()
        timeout = float((config or {}).get("timeout_seconds") or _DEFAULT_TIMEOUT_SECONDS)
        observed_at, catalog = _exchange_catalog(timeout)
        requested = {item.code for item in symbols} if symbols else None

        trading_error = ""
        try:
            halts = _suspension_details(_suspensions(day_text))
        except Exception as exc:
            halts = {}
            trading_error = f"{type(exc).__name__}: {exc}"[:220]
            logger.warning("独立停复牌状态不可用 %s: %s", day_text, trading_error)

        out: list[SecurityStatus] = []
        for symbol, name, exchange in catalog:
            if requested is not None and symbol not in requested:
                continue
            halt = halts.get(symbol)
            out.append(
                SecurityStatus(
                    symbol=symbol,
                    name=name,
                    security_status=_security_state(name),
                    trading_status="suspended" if halt else ("unknown" if trading_error else "trading"),
                    trade_date=day_text,
                    observed_at=observed_at,
                    security_source=f"{exchange} official catalog via AKShare",
                    trading_source="Eastmoney Data Center" if not trading_error else "",
                    halt_reason=(halt or {}).get("reason", ""),
                    halt_period=(halt or {}).get("period", ""),
                    trading_error=trading_error,
                    security_evidence_url=_EXCHANGE_URLS.get(exchange, ""),
                    trading_evidence_url=_EASTMONEY_TFP_URL,
                )
            )
        return out
