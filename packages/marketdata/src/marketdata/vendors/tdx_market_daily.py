"""通达信盘后日线包(单日全市场,CN)。

包或目录由 DataSource 配置提供(`zip_url` 或 `zip_path`),本模块不猜测下载地址。
每个 `.day` 文件为固定 32 字节记录:

    date(u32 YYYYMMDD), open, high, low, close (u32, 价格×100),
    amount(f32, 元), volume(u32, 股), reserved(u32)

只把请求日期完全匹配的记录当作可交易数据;若请求日期落在该标的历史区间内
但源文件没有对应记录,返回 `trade_status="missing"`。这表示源记录缺失,不推断
为停牌,绝不回退到相邻交易日。全市场请求按精确匹配记录数校验 `min_symbols`
(默认 1000);按 `symbols` 过滤的请求不校验包下限。

官方包约 527 MiB(解压后接近 1 GB),故 zip/URL 均按条目流式读取,不整包进内存。
URL 模式把整包缓存在 `cache_dir`(PanWatch 默认使用应用数据目录,独立使用时
回退系统临时目录),按请求日期判断是否需要重新下载:历史日期复用已有包,
当日包必须晚于 `package_ready_after`(默认 16:15,`timezone` 默认 Asia/Shanghai)
才算就绪。

传入 `symbols` 时,包内没有当日记录的标的会显式标记为 `trade_status="missing"`,
与存在零成交记录的 `suspended` 区分。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import struct
import tempfile
import threading
import zipfile
from datetime import date, datetime, time
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

from marketdata.errors import VendorError
from marketdata.http import market_download
from marketdata.symbol import Market, Symbol
from marketdata.types import MarketBar
from marketdata.vendors.base import MarketDailyVendor

logger = logging.getLogger(__name__)

_RECORD = struct.Struct("<IIIIIfII")
_FILE_RE = re.compile(r"^(sh|sz|bj)(\d{6})\.day$", re.IGNORECASE)
DEFAULT_MIN_SYMBOLS = 1000
DEFAULT_PACKAGE_READY_AFTER = "16:15"
DEFAULT_TIMEZONE = "Asia/Shanghai"

_PACKAGE_LOCKS: dict[str, threading.Lock] = {}
_PACKAGE_LOCKS_GUARD = threading.Lock()


def _is_stock_code(prefix: str, code: str) -> bool:
    if prefix == "sh":
        return code.startswith(("600", "601", "603", "605", "688", "689"))
    if prefix == "sz":
        return code.startswith(("000", "001", "002", "003", "300", "301"))
    if prefix == "bj":
        return code.startswith(("4", "8", "92"))
    return False


def _price(value: int) -> float | None:
    return round(value / 100.0, 2) if value else None


def _record_day(value: int) -> str:
    text = f"{value:08d}"
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def _day_bounds(data: bytes) -> tuple[str, str] | None:
    count = len(data) // _RECORD.size
    if count <= 0:
        return None
    first = _RECORD.unpack_from(data, 0)[0]
    last = _RECORD.unpack_from(data, (count - 1) * _RECORD.size)[0]
    return _record_day(first), _record_day(last)


def _exchange_from_code(code: str) -> str:
    if code.startswith(("4", "8", "92")):
        return "BJ"
    if code.startswith(("6",)):
        return "SH"
    if code.startswith(("0", "2", "3")):
        return "SZ"
    return ""


def parse_day_file(
    data: bytes, *, symbol: str, date: str, exchange: str = ""
) -> MarketBar | None:
    """Return the bar for `date`; None when the file has no record for that day.

    Records are ascending and files span decades, so scan from the end: a recent
    date is usually one or two records away from EOF.
    """
    count = len(data) // _RECORD.size
    for index in range(count - 1, -1, -1):
        row = _RECORD.unpack_from(data, index * _RECORD.size)
        day = _record_day(row[0])
        if day == date:
            previous = (
                _RECORD.unpack_from(data, (index - 1) * _RECORD.size)
                if index > 0
                else None
            )
            close = _price(row[4])
            volume = float(row[6])
            return MarketBar(
                symbol=symbol,
                date=day,
                exchange=exchange,
                open=_price(row[1]),
                high=_price(row[2]),
                low=_price(row[3]),
                close=close,
                volume=volume,
                turnover=round(float(row[5]), 2),
                prev_close=_price(previous[4]) if previous is not None else None,
                trade_status="trading" if volume > 0 and close else "suspended",
            )
        if day < date:
            # Requested day is newer than this file's last record.
            return None
    return None


def _basename(filename: str) -> str:
    # 通达信 zip 用 Windows 反斜杠分隔,Path.name 在 POSIX 上不会拆分。
    return filename.replace("\\", "/").rsplit("/", 1)[-1]


def _entry_code(filename: str) -> tuple[str, str] | None:
    match = _FILE_RE.match(_basename(filename))
    if not match:
        return None
    prefix, code = match.group(1).lower(), match.group(2)
    return (prefix, code) if _is_stock_code(prefix, code) else None


def _iter_zip(
    archive: zipfile.ZipFile, wanted: set[str] | None
) -> Iterable[tuple[str, bytes]]:
    for info in archive.infolist():
        if info.is_dir():
            continue
        parsed = _entry_code(info.filename)
        if parsed is None:
            continue
        code = parsed[1]
        if wanted is not None and code not in wanted:
            continue
        yield _basename(info.filename), archive.read(info)


def _package_timezone(config: dict) -> ZoneInfo:
    try:
        return ZoneInfo(str(config.get("timezone") or DEFAULT_TIMEZONE))
    except Exception:  # noqa: BLE001 - 非法时区回退默认
        return ZoneInfo(DEFAULT_TIMEZONE)


def _now(config: dict) -> datetime:
    return datetime.now(_package_timezone(config))


def _ready_after(config: dict) -> time:
    raw = str(config.get("package_ready_after") or DEFAULT_PACKAGE_READY_AFTER).strip()
    try:
        hour, minute = raw.split(":", 1)
        return time(int(hour), int(minute))
    except (TypeError, ValueError):
        return time(16, 15)


def _package_cache_dir(config: dict) -> Path:
    configured = str(config.get("cache_dir") or "").strip()
    base = (
        Path(configured).expanduser()
        if configured
        else Path(tempfile.gettempdir()) / "panwatch-tdx"
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def _cache_path(url: str, config: dict) -> Path:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    return _package_cache_dir(config) / f"tdx-{digest}.zip"


def _should_refresh(path: Path, requested_date: str, config: dict) -> bool:
    """Historical dates reuse an existing package; today requires post-ready file."""
    try:
        requested = date.fromisoformat(requested_date)
    except ValueError:
        return True
    now = _now(config)
    if requested > now.date():
        raise VendorError(f"请求日期在未来: {requested_date}")
    if not path.is_file() or path.stat().st_size <= 0:
        return True
    modified = datetime.fromtimestamp(path.stat().st_mtime, _package_timezone(config))
    if requested < modified.date():
        return False
    if requested == now.date():
        ready_at = datetime.combine(requested, _ready_after(config), tzinfo=modified.tzinfo)
        return modified < ready_at
    if requested == modified.date():
        ready_at = datetime.combine(requested, _ready_after(config), tzinfo=modified.tzinfo)
        return modified < ready_at
    return True


def _package_lock(path: Path) -> threading.Lock:
    key = str(path)
    with _PACKAGE_LOCKS_GUARD:
        lock = _PACKAGE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PACKAGE_LOCKS[key] = lock
        return lock


def _ensure_cached_package(url: str, requested_date: str, config: dict) -> Path:
    path = _cache_path(url, config)
    if not _should_refresh(path, requested_date, config):
        return path
    with _package_lock(path):
        if not _should_refresh(path, requested_date, config):
            return path
        part = path.with_name(f"{path.name}.part-{os.getpid()}")
        try:
            if not market_download(
                url,
                str(part),
                host_key="tdx",
                min_interval_s=0.5,
                timeout=60.0,
                retries=1,
                total_timeout=900.0,
                symbol="market-daily",
                log_label="通达信盘后日线",
            ):
                raise VendorError("盘后包下载失败")
            try:
                max_package_bytes = max(
                    1, int(config.get("max_package_bytes", 2 * 1024**3))
                )
            except (TypeError, ValueError):
                max_package_bytes = 2 * 1024**3
            package_bytes = part.stat().st_size
            if package_bytes > max_package_bytes:
                raise VendorError(
                    f"盘后包超过大小上限: {package_bytes} > {max_package_bytes} bytes"
                )
            if not zipfile.is_zipfile(part):
                raise VendorError("下载的盘后包不是有效 zip")
            os.replace(part, path)
        finally:
            try:
                if part.exists():
                    part.unlink()
            except OSError:
                pass
    return path


def _iter_package(
    config: dict, wanted: set[str] | None, requested_date: str
) -> Iterable[tuple[str, bytes]]:
    """Yield `.day` entries lazily: directory, local zip, or streamed URL zip."""
    path = str(config.get("zip_path") or config.get("path") or "").strip()
    if path:
        base = Path(path).expanduser()
        if base.is_dir():
            for item in base.rglob("*.day"):
                if not item.is_file():
                    continue
                parsed = _entry_code(item.name)
                if parsed is None:
                    continue
                if wanted is not None and parsed[1] not in wanted:
                    continue
                yield item.name, item.read_bytes()
            return
        if not base.is_file():
            raise VendorError(f"盘后包不存在: {base}")
        try:
            with zipfile.ZipFile(base) as archive:
                yield from _iter_zip(archive, wanted)
            return
        except zipfile.BadZipFile as exc:
            raise VendorError(f"盘后包不是有效 zip: {exc}") from exc

    url = str(config.get("zip_url") or config.get("url") or "").strip()
    if not url:
        raise VendorError("盘后包地址未配置(zip_url / zip_path)")
    cached = _ensure_cached_package(url, requested_date, config)
    try:
        with zipfile.ZipFile(cached) as archive:
            yield from _iter_zip(archive, wanted)
    except zipfile.BadZipFile as exc:
        raise VendorError(f"盘后包不是有效 zip: {exc}") from exc


def parse_market_daily(
    files: Iterable[tuple[str, bytes]],
    *,
    date: str,
    min_symbols: int = DEFAULT_MIN_SYMBOLS,
    symbols: set[str] | None = None,
) -> list[MarketBar]:
    bars: list[MarketBar] = []
    matched_count = 0
    for filename, data in files:
        parsed = _entry_code(filename)
        if parsed is None:
            continue
        prefix, code = parsed
        if symbols is not None and code not in symbols:
            continue
        bar = parse_day_file(
            data,
            symbol=code,
            date=date,
            exchange=prefix.upper(),
        )
        if bar is not None:
            matched_count += 1
            bars.append(bar)
            continue
        bounds = _day_bounds(data)
        if bounds and bounds[0] <= date <= bounds[1]:
            # The requested session falls within this instrument's file history,
            # but the source has no exact-date record. Mark the gap without
            # asserting that it was a suspension.
            bars.append(
                MarketBar(
                    symbol=code,
                    date=date,
                    exchange=prefix.upper(),
                    trade_status="missing",
                )
            )
    if symbols is not None:
        # 调用方给出股票池时,缺失标的显式标记,不把“停牌/无数据”伪装成不存在。
        found = {bar.symbol for bar in bars}
        for code in sorted(symbols - found):
            bars.append(
                MarketBar(
                    symbol=code,
                    date=date,
                    exchange=_exchange_from_code(code),
                    volume=0.0,
                    turnover=0.0,
                    trade_status="missing",
                )
            )
    if not bars:
        raise VendorError(f"盘后包不包含 {date} 的日线数据")
    if min_symbols > 0 and matched_count < min_symbols:
        raise VendorError(
            f"盘后包解析不完整: {matched_count} 只 < 下限 {min_symbols}"
        )
    bars.sort(key=lambda item: item.symbol)
    return bars


class TdxMarketDailyVendor(MarketDailyVendor):
    name = "tdx"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[MarketBar]:
        requested = str(config.get("date") or "").strip()
        if not requested:
            raise VendorError("market_daily 必须提供 date,不能猜测交易日")
        try:
            date.fromisoformat(requested)
        except ValueError as exc:
            raise VendorError(f"date 格式错误: {requested}") from exc
        try:
            min_symbols = int(config.get("min_symbols", DEFAULT_MIN_SYMBOLS))
        except (TypeError, ValueError):
            min_symbols = DEFAULT_MIN_SYMBOLS
        wanted = {symbol.code for symbol in symbols} or None
        # 只请求少量标的时,包完整性下限不适用(否则任何子集都会被判不完整)。
        effective_min = 0 if wanted is not None else min_symbols
        logger.info(
            "[marketdata/market_daily] source=%s date=%s symbols=%s min_symbols=%s",
            config.get("zip_path") or config.get("zip_url") or config.get("path") or config.get("url"),
            requested,
            len(wanted) if wanted else "all",
            effective_min,
        )
        try:
            return parse_market_daily(
                _iter_package(config, wanted, requested),
                date=requested,
                min_symbols=effective_min,
                symbols=wanted,
            )
        except VendorError as exc:
            url = str(config.get("zip_url") or config.get("url") or "").strip()
            if (
                url
                and not str(config.get("zip_path") or config.get("path") or "").strip()
                and any(
                    marker in str(exc)
                    for marker in ("不包含", "解析不完整", "有效 zip")
                )
            ):
                # A not-yet-published or invalid cached package must not be reused
                # as today's final snapshot on the next call.
                try:
                    _cache_path(url, config).unlink(missing_ok=True)
                except OSError:
                    pass
            raise
