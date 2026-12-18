"""Baostock 估值历史 vendor(CN 日频 PE/PB/PS/PCF)。

BaoStock 使用全局 TCP 会话。本 vendor 在进程内串行查询，并在整个登录会话
期间持有共享 OS 文件锁，避免同一主机上的另一个进程同时登录。检测到黑名单后
持久化打开熔断器；首次冷却 6 小时，短期内再次触发时逐级延长，且不会自动重试。

数据口径:
- ``peTTM`` / ``pbMRQ`` / ``psTTM`` / ``pcfNcfTTM`` 由 Baostock 直接给出;
- ``turn`` 是换手率(%); BaoStock 的查询字段名也必须使用 ``turn``;
- ``tradestatus`` 1=正常交易、0=停牌;
- ``isST`` 1=ST、0=非 ST。

不支持北交所;调用方应把缺失当作缺失,不要用 0 或相邻日期填充。
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from marketdata.errors import VendorError
from marketdata.symbol import Market, Symbol
from marketdata.types import ValuationPoint
from marketdata.vendors.base import ValuationHistoryVendor

logger = logging.getLogger(__name__)

_FIELDS = "date,code,peTTM,pbMRQ,psTTM,pcfNcfTTM,turn,tradestatus,isST"
_SESSION_LOCK = threading.Lock()
_logged_in = False
_SOCKET_TIMEOUT_SECONDS = 30.0
_PROCESS_LOCK_HANDLE = None
_PROCESS_LOCK_PATH = ""
_PROCESS_LOCK_PID = 0
_PROCESS_BUSY_UNTIL = 0.0
_DAILY_BUDGET_RESERVATION = 100
_BAOSTOCK_DAILY_SAFETY_LIMIT = 40_000
_DAILY_BUDGET_DAY = ""
_DAILY_BUDGET_PATH = ""
_DAILY_BUDGET_PID = 0
_DAILY_BUDGET_LIMIT = 0
_DAILY_BUDGET_REMAINING = 0
_DAILY_BUDGET_LOCAL_LOCK = threading.Lock()


class BaostockBlockedError(VendorError):
    """BaoStock has blocked this client; do not retry until the circuit cools down."""

    def __init__(self, message: str, *, newly_blocked: bool = False, circuit_open: bool = False):
        super().__init__(message)
        self.newly_blocked = newly_blocked
        self.circuit_open = circuit_open


class BaostockDailyQuotaExceededError(BaostockBlockedError):
    """PanWatch's daily request budget is exhausted; use another provider."""

    def __init__(self, used: int, limit: int):
        super().__init__(
            f"BaoStock PanWatch 日请求预算已用尽 ({used}/{limit})，本日停止请求并使用备用源",
            circuit_open=True,
        )


def _is_blocked(code: str, message: str) -> bool:
    return code == "10001011" or "黑名单用户" in str(message or "")


def _lock_path(config: dict) -> Path:
    configured = str((config or {}).get("lock_path") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(tempfile.gettempdir()) / "panwatch" / "baostock-valuation.lock"


def _unlock_os_file(handle) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (OSError, ImportError):
        pass


def _release_process_lock() -> None:
    global _PROCESS_LOCK_HANDLE, _PROCESS_LOCK_PATH, _PROCESS_LOCK_PID
    handle = _PROCESS_LOCK_HANDLE
    _PROCESS_LOCK_HANDLE = None
    _PROCESS_LOCK_PATH = ""
    _PROCESS_LOCK_PID = 0
    if handle is not None:
        _unlock_os_file(handle)
        try:
            handle.close()
        except OSError:
            pass


def _acquire_process_lock(config: dict):
    """Hold a shared OS file lock for the lifetime of BaoStock's TCP session.

    The in-process mutex protects BaoStock's global socket; this second lock also
    prevents another PanWatch process on the same host from opening a simultaneous
    session. A short timeout lets the market-data engine use its configured fallback.
    """
    global _PROCESS_LOCK_HANDLE, _PROCESS_LOCK_PATH, _PROCESS_LOCK_PID, _PROCESS_BUSY_UNTIL, _logged_in
    path = _lock_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    if (
        _PROCESS_LOCK_HANDLE is not None
        and _PROCESS_LOCK_PATH == str(path)
        and _PROCESS_LOCK_PID == os.getpid()
    ):
        return _PROCESS_LOCK_HANDLE
    if _PROCESS_LOCK_HANDLE is not None:
        # A forked child must not reuse the parent's Python session/descriptor.
        if _PROCESS_LOCK_PID != os.getpid():
            _logged_in = False
        _release_process_lock()

    now = time.monotonic()
    if now < _PROCESS_BUSY_UNTIL:
        raise BaostockBlockedError(
            "BaoStock session lock is busy; using configured fallback", circuit_open=True
        )

    handle = path.open("a+", encoding="utf-8")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write("{}\n")
        handle.flush()
    timeout = max(0.0, float((config or {}).get("lock_timeout_seconds", 1.0)))
    deadline = time.monotonic() + timeout
    while True:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            _PROCESS_LOCK_HANDLE = handle
            _PROCESS_LOCK_PATH = str(path)
            _PROCESS_LOCK_PID = os.getpid()
            return handle
        except (OSError, ImportError):
            if time.monotonic() >= deadline:
                handle.close()
                _PROCESS_BUSY_UNTIL = time.monotonic() + max(
                    1.0, float((config or {}).get("busy_cooldown_seconds", 60.0))
                )
                raise BaostockBlockedError(
                    "BaoStock session is active in another process; using configured fallback",
                    circuit_open=True,
                )
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))


def _read_lock_state(handle) -> dict:
    handle.seek(0)
    try:
        raw = handle.read()
        if not raw.strip():
            raise BaostockBlockedError(
                "BaoStock shared lock state is empty; refusing requests until it is repaired",
                circuit_open=True,
            )
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise BaostockBlockedError(
                "BaoStock shared lock state has an invalid shape; refusing requests",
                circuit_open=True,
            )
        has_budget_date = "daily_budget_date" in value
        has_budget_count = "daily_budget_reserved" in value
        if has_budget_date != has_budget_count:
            raise BaostockBlockedError(
                "BaoStock daily request budget state is incomplete; refusing requests",
                circuit_open=True,
            )
        if has_budget_date and (
            not isinstance(value.get("daily_budget_date"), str)
            or isinstance(value.get("daily_budget_reserved"), bool)
            or not isinstance(value.get("daily_budget_reserved"), int)
            or value.get("daily_budget_reserved", 0) < 0
        ):
            raise BaostockBlockedError(
                "BaoStock daily request budget state is invalid; refusing requests",
                circuit_open=True,
            )
        if has_budget_date:
            try:
                date.fromisoformat(value["daily_budget_date"])
            except ValueError as exc:
                raise BaostockBlockedError(
                    "BaoStock daily request budget date is invalid; refusing requests",
                    circuit_open=True,
                ) from exc
        return value
    except (json.JSONDecodeError, OSError) as exc:
        if isinstance(exc, json.JSONDecodeError):
            raise BaostockBlockedError(
                "BaoStock shared lock state is corrupt; refusing requests until it is repaired",
                circuit_open=True,
            ) from exc
        raise BaostockBlockedError(
            "BaoStock shared lock state is unreadable; refusing requests",
            circuit_open=True,
        ) from exc


def _write_lock_state(handle, state: dict) -> None:
    handle.seek(0)
    handle.truncate()
    handle.write(json.dumps(state, ensure_ascii=False, separators=(",", ":")) + "\n")
    handle.flush()
    os.fsync(handle.fileno())


def _record_block(handle, config: dict, error: str) -> float:
    state = _read_lock_state(handle)
    now = time.time()
    previous = float(state.get("last_blocked_at") or 0)
    blocks = int(state.get("block_count") or 0)
    if previous and now - previous > 30 * 86400:
        blocks = 0
    blocks += 1
    base = max(1.0, float((config or {}).get("block_cooldown_hours", 6.0)))
    maximum = max(base, float((config or {}).get("max_block_cooldown_hours", 168.0)))
    cooldown_hours = min(maximum, base * (2 ** min(blocks - 1, 10)))
    blocked_until = now + cooldown_hours * 3600
    state.update(
        {
            "block_count": blocks,
            "last_blocked_at": now,
            "blocked_until": blocked_until,
            "last_error": str(error)[:300],
        }
    )
    _write_lock_state(handle, state)
    return blocked_until


def _check_block_circuit(handle) -> None:
    state = _read_lock_state(handle)
    until = float(state.get("blocked_until") or 0)
    if until > time.time():
        remaining = int(until - time.time())
        raise BaostockBlockedError(
            f"BaoStock 熔断中，预计 {remaining // 3600} 小时 {remaining % 3600 // 60} 分钟后再探测",
            circuit_open=True,
        )


def consume_baostock_request(config: dict | None = None) -> None:
    """Reserve one daily BaoStock query from the shared per-IP safety budget.

    The lock file is already held for the lifetime of a BaoStock session. Calls
    reserve in small chunks to avoid fsyncing the state file for every symbol;
    unused reserved calls are conservatively counted if the process exits early.
    """
    global _DAILY_BUDGET_DAY, _DAILY_BUDGET_PATH, _DAILY_BUDGET_PID, _DAILY_BUDGET_LIMIT, _DAILY_BUDGET_REMAINING
    handle = _PROCESS_LOCK_HANDLE
    if handle is None:
        raise VendorError("BaoStock daily request budget requires the shared session lock")
    configured_limit = int((config or {}).get("max_requests_per_day") or _BAOSTOCK_DAILY_SAFETY_LIMIT)
    limit = max(1, min(configured_limit, _BAOSTOCK_DAILY_SAFETY_LIMIT))
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    path = _PROCESS_LOCK_PATH
    pid = os.getpid()
    with _DAILY_BUDGET_LOCAL_LOCK:
        if (
            _DAILY_BUDGET_DAY == today
            and _DAILY_BUDGET_PATH == path
            and _DAILY_BUDGET_PID == pid
            and _DAILY_BUDGET_LIMIT == limit
            and _DAILY_BUDGET_REMAINING > 0
        ):
            _DAILY_BUDGET_REMAINING -= 1
            return

        state = _read_lock_state(handle)
        used = int(state.get("daily_budget_reserved") or 0) if state.get("daily_budget_date") == today else 0
        if used >= limit:
            raise BaostockDailyQuotaExceededError(used, limit)
        reserve = min(_DAILY_BUDGET_RESERVATION, limit - used)
        state["daily_budget_date"] = today
        state["daily_budget_reserved"] = used + reserve
        state["daily_budget_limit"] = limit
        _write_lock_state(handle, state)
        _DAILY_BUDGET_DAY = today
        _DAILY_BUDGET_PATH = path
        _DAILY_BUDGET_PID = pid
        _DAILY_BUDGET_LIMIT = limit
        _DAILY_BUDGET_REMAINING = reserve - 1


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
        symbol=symbol.code,
    )


def _ensure_login(bs, config: dict | None = None) -> None:
    global _logged_in
    config = config or {}
    if _logged_in:
        _set_socket_timeout()
        return
    if _PROCESS_LOCK_HANDLE is None:
        _acquire_process_lock(config)
    handle = _PROCESS_LOCK_HANDLE
    if handle is None:
        raise VendorError("BaoStock process lock is not held")
    _check_block_circuit(handle)
    consume_baostock_request(config)
    result = bs.login()
    code = str(getattr(result, "error_code", "0"))
    if code != "0":
        message = str(getattr(result, "error_msg", code))
        if _is_blocked(code, message):
            raise BaostockBlockedError(
                f"baostock login blocked (error_code={code}): {message}", newly_blocked=True
            )
        raise VendorError(f"baostock login failed (error_code={code}): {message}")
    _logged_in = True
    _set_socket_timeout()


def _handle_blocked_session(bs, config: dict | None, error: BaostockBlockedError) -> None:
    handle = _PROCESS_LOCK_HANDLE
    if handle is not None and error.newly_blocked:
        _record_block(handle, config or {}, str(error))
    _logout(bs)


@contextmanager
def baostock_session(bs, config: dict | None = None):
    """Serialize a short direct BaoStock workflow under the shared lock/circuit."""
    options = config or {}
    with _SESSION_LOCK:
        try:
            _ensure_login(bs, options)
            yield bs
        except BaostockBlockedError as exc:
            _handle_blocked_session(bs, options, exc)
            raise
        finally:
            if _logged_in or _PROCESS_LOCK_HANDLE is not None:
                _logout(bs)


def _set_socket_timeout() -> None:
    """Bound BaoStock's blocking socket reads; its client library sets no timeout."""
    try:
        context = importlib.import_module("baostock.common.context")
        sock = getattr(context, "default_socket", None)
        if sock is not None:
            sock.settimeout(_SOCKET_TIMEOUT_SECONDS)
    except Exception as exc:  # optional dependency fakes may not expose the socket module
        logger.debug("BaoStock socket timeout unavailable: %s", exc)


def _logout(bs) -> None:
    global _logged_in
    if _logged_in:
        try:
            bs.logout()
        except Exception:  # noqa: BLE001 - 注销失败不覆盖原始错误
            pass
    _logged_in = False
    _release_process_lock()


def _query(bs, symbol: Symbol, start_date: str, end_date: str, config: dict | None = None) -> list[ValuationPoint]:
    consume_baostock_request(config)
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
        message = str(getattr(result, "error_msg", code))
        if _is_blocked(code, message):
            raise BaostockBlockedError(
                f"baostock query blocked (error_code={code}): {message}", newly_blocked=True
            )
        raise VendorError(f"baostock query failed (error_code={code}): {message}")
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
            try:
                _acquire_process_lock(config)
                _ensure_login(bs, config)
                for symbol in cn_symbols:
                    try:
                        out.extend(_query(bs, symbol, start_date, end_date, config))
                    except BaostockBlockedError:
                        raise
                    except VendorError:
                        # 普通会话错误最多重建一次;黑名单错误不重试并会打开熔断。
                        _logout(bs)
                        _acquire_process_lock(config)
                        _ensure_login(bs, config)
                        out.extend(_query(bs, symbol, start_date, end_date, config))
            except BaostockBlockedError as exc:
                _handle_blocked_session(bs, config, exc)
                raise
            except Exception:
                _logout(bs)
                raise
        return out
