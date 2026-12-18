"""Shared request pacing and provider circuit state for public data endpoints.

The source limits are conservative PanWatch defaults, not claimed upstream quotas.
State is stored outside the repository and protected by an OS file lock so separate
PanWatch processes on the same machine share provider pacing and cooldowns.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)


class ProviderCircuitOpenError(RuntimeError):
    """Raised when a provider group is cooling down after a limit response."""

    circuit_open = True

    def __init__(self, provider: str, blocked_until: float, reason: str = ""):
        self.provider = provider
        self.blocked_until = blocked_until
        self.retry_after_seconds = max(0, int(blocked_until - time.time()))
        detail = f"provider circuit open: {provider}, retry in {self.retry_after_seconds}s"
        if reason:
            detail += f" ({reason})"
        super().__init__(detail)


class ProviderRequestStateError(RuntimeError):
    """Provider state cannot be trusted, so this source must fail closed."""

    circuit_open = True


class ProviderRequestLockTimeout(TimeoutError):
    """A provider queue stayed busy too long; don't start another retry loop."""

    circuit_open = True


@dataclass(frozen=True)
class ProviderPolicy:
    key: str
    min_interval_s: float = 0.5
    cooldown_s: float = 60.0
    max_cooldown_s: float = 3600.0
    multiplier: float = 2.0


_POLICIES: dict[str, ProviderPolicy] = {
    "eastmoney_push2": ProviderPolicy("eastmoney_push2", 1.0, 300.0, 1800.0, 3.0),
    "eastmoney_data": ProviderPolicy("eastmoney_data", 0.5, 60.0, 1800.0, 2.0),
    "tencent_public": ProviderPolicy("tencent_public", 0.3, 60.0, 900.0, 2.0),
    "sina_public": ProviderPolicy("sina_public", 0.5, 60.0, 900.0, 2.0),
    "ths_public": ProviderPolicy("ths_public", 0.5, 60.0, 900.0, 2.0),
    "public_exchange": ProviderPolicy("public_exchange", 0.5, 60.0, 900.0, 2.0),
    "cls_public": ProviderPolicy("cls_public", 0.5, 60.0, 900.0, 2.0),
}

_HOST_GROUPS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("push2.eastmoney.com", "push2his.eastmoney.com", "push2delay.eastmoney.com"), "eastmoney_push2"),
    (("datacenter-web.eastmoney.com", "datacenter.eastmoney.com", "eastmoney.com", "eastmoney.com.cn"), "eastmoney_data"),
    (("qt.gtimg.cn", "web.ifzq.gtimg.cn"), "tencent_public"),
    (("sina.com.cn", "sinajs.cn"), "sina_public"),
    (("10jqka.com.cn", "hexin.cn"), "ths_public"),
    (("sse.com.cn", "szse.cn", "cninfo.com.cn"), "public_exchange"),
    (("cls.cn",), "cls_public"),
)

_STATE_DIR: Path | None = None
_LOCK_RETRY_SECONDS = 0.05
_LOCK_TIMEOUT_SECONDS = 30.0
_ESCALATION_WINDOW_SECONDS = 30 * 86400


def configure_request_state_dir(path: str | os.PathLike[str]) -> None:
    """Set the shared on-disk directory used for provider locks and cooldowns."""
    global _STATE_DIR
    _STATE_DIR = Path(path).expanduser().resolve()


def _state_dir() -> Path:
    if _STATE_DIR is not None:
        return _STATE_DIR
    configured = os.environ.get("PANWATCH_MARKETDATA_STATE_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(tempfile.gettempdir()) / "panwatch-marketdata-state"


def resolve_policy(host_key: str) -> ProviderPolicy:
    """Map endpoint aliases to a shared provider bucket and local pacing policy."""
    host = str(host_key or "unknown").strip().lower().rstrip(".")
    for suffixes, key in _HOST_GROUPS:
        if any(host == suffix or host.endswith("." + suffix) for suffix in suffixes):
            return _POLICIES[key]
    if host in _POLICIES:
        return _POLICIES[host]
    if host.startswith("eastmoney"):
        return _POLICIES["eastmoney_data"]
    safe = re.sub(r"[^a-z0-9_.-]+", "_", host)[:100] or "unknown"
    return ProviderPolicy(safe, 0.5, 60.0, 900.0, 2.0)


def _acquire_file_lock(handle, deadline: float) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        while True:
            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise ProviderRequestLockTimeout("provider request lock wait timed out")
                time.sleep(_LOCK_RETRY_SECONDS)
    else:
        import fcntl

        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ProviderRequestLockTimeout("provider request lock wait timed out")
                time.sleep(_LOCK_RETRY_SECONDS)


def _release_file_lock(handle) -> None:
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


def _read_state(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8") or "{}")
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as exc:
        raise ProviderRequestStateError(f"provider request state is corrupt: {path.name}") from exc
    except OSError as exc:
        raise ProviderRequestStateError(f"provider request state is unreadable: {path.name}") from exc
    if not isinstance(value, dict):
        raise ProviderRequestStateError(f"provider request state has an invalid shape: {path.name}")
    for key in ("blocked_until", "last_started_at", "last_blocked_at"):
        field = value.get(key)
        if field is not None and (isinstance(field, bool) or not isinstance(field, (int, float))):
            raise ProviderRequestStateError(f"provider request state has an invalid {key}: {path.name}")
    block_count = value.get("block_count")
    if block_count is not None and (isinstance(block_count, bool) or not isinstance(block_count, int)):
        raise ProviderRequestStateError(f"provider request state has an invalid block_count: {path.name}")
    return value


def _write_state(path: Path, state: dict[str, Any]) -> None:
    temporary = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise ProviderRequestStateError(f"provider request state is not writable: {path.name}") from exc


def _retry_after_seconds(headers: Any) -> float | None:
    value = str((headers or {}).get("Retry-After") or "").strip()
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return max(0.0, when.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return None


def _status_code(exc: BaseException) -> int | None:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _exception_headers(exc: BaseException) -> Any:
    return getattr(getattr(exc, "response", None), "headers", None)


def _is_remote_disconnect(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        name = type(current).__name__.lower()
        message = str(current).lower()
        if name in {"remoteprotocolerror", "connectionreseterror", "brokenpipeerror", "remotedisconnected"}:
            return True
        if any(token in message for token in (
            "remote end closed connection without response",
            "remote protocol error",
            "connection reset by peer",
            "connection reset",
        )):
            return True
        current = current.__cause__ or current.__context__
    return False


def _is_rate_limit_exception(exc: BaseException) -> bool:
    if _status_code(exc) in {403, 429}:
        return True
    name = type(exc).__name__.lower()
    message = str(exc).lower()
    return "ratelimit" in name or "rate limit" in message or "status code: 429" in message


def _open_circuit_state(
    policy: ProviderPolicy,
    state: dict[str, Any],
    reason: str,
    retry_after_s: float | None = None,
) -> None:
    now = time.time()
    previous = float(state.get("last_blocked_at") or 0)
    blocks = int(state.get("block_count") or 0)
    if previous and now - previous > _ESCALATION_WINDOW_SECONDS:
        blocks = 0
    blocks += 1
    cooldown = min(policy.max_cooldown_s, policy.cooldown_s * (policy.multiplier ** min(blocks - 1, 10)))
    if retry_after_s is not None:
        cooldown = max(cooldown, retry_after_s)
    state.update({
        "block_count": blocks,
        "last_blocked_at": now,
        "blocked_until": max(float(state.get("blocked_until") or 0), now + cooldown),
        "last_error": str(reason)[:300],
    })
    logger.warning("Provider circuit opened: %s for %.0fs (%s)", policy.key, cooldown, reason)


class ProviderRequestPermit:
    def __init__(self, policy: ProviderPolicy, state: dict[str, Any], state_path: Path, wait_s: float):
        self.policy = policy
        self.state = state
        self.state_path = state_path
        self.wait_s = wait_s
        self.stop_retry = False
        self._dirty = True
        self._circuit_opened = False

    def observe_response(self, response: Any) -> None:
        status = int(getattr(response, "status_code", 0) or 0)
        if status in {403, 429}:
            self.stop_retry = True
            _open_circuit_state(
                self.policy,
                self.state,
                f"HTTP {status}",
                _retry_after_seconds(getattr(response, "headers", None)),
            )
            self._dirty = True
            self._circuit_opened = True
        elif 400 <= status < 500:
            self.stop_retry = True

    def observe_exception(self, exc: BaseException) -> None:
        status = _status_code(exc)
        if status in {403, 429} or _is_rate_limit_exception(exc):
            self.stop_retry = True
            if not self._circuit_opened:
                _open_circuit_state(
                    self.policy,
                    self.state,
                    f"{type(exc).__name__}: {exc}",
                    _retry_after_seconds(_exception_headers(exc)),
                )
                self._dirty = True
                self._circuit_opened = True
        elif 400 <= (status or 0) < 500:
            self.stop_retry = True
        elif self.policy.key == "eastmoney_push2" and _is_remote_disconnect(exc):
            self.stop_retry = True
            if not self._circuit_opened:
                _open_circuit_state(self.policy, self.state, f"remote disconnect: {exc}")
                self._dirty = True
                self._circuit_opened = True

    def flush(self) -> None:
        if self._dirty:
            _write_state(self.state_path, self.state)
            self._dirty = False


@contextmanager
def provider_request(
    host_key: str,
    min_interval_s: float = 0.0,
    *,
    lock_timeout_s: float = _LOCK_TIMEOUT_SECONDS,
) -> Iterator[ProviderRequestPermit]:
    """Acquire a shared provider-group slot and hold it through one HTTP attempt."""
    policy = resolve_policy(host_key)
    root = _state_dir()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ProviderRequestStateError("provider request state directory is not writable") from exc
    lock_path = root / f"{policy.key}.lock"
    state_path = root / f"{policy.key}.json"
    deadline = time.monotonic() + max(0.1, lock_timeout_s)

    try:
        lock_handle = lock_path.open("a+b")
    except OSError as exc:
        raise ProviderRequestStateError(f"provider request lock is not writable: {lock_path.name}") from exc
    with lock_handle:
        lock_wait_started = time.monotonic()
        _acquire_file_lock(lock_handle, deadline)
        lock_wait_s = max(0.0, time.monotonic() - lock_wait_started)
        permit: ProviderRequestPermit | None = None
        try:
            state = _read_state(state_path)
            now = time.time()
            blocked_until = float(state.get("blocked_until") or 0)
            if blocked_until > now:
                raise ProviderCircuitOpenError(policy.key, blocked_until, str(state.get("last_error") or ""))

            interval = max(float(min_interval_s or 0.0), policy.min_interval_s)
            scheduled = max(now, float(state.get("last_started_at") or 0) + interval)
            wait_s = max(0.0, scheduled - now)
            if wait_s:
                time.sleep(wait_s)
            state["last_started_at"] = time.time()
            state["updated_at"] = state["last_started_at"]
            permit = ProviderRequestPermit(policy, state, state_path, lock_wait_s + wait_s)
            # Persist the slot before network I/O. If durable state is unavailable,
            # fail closed instead of allowing repeated requests without pacing.
            permit.flush()
            yield permit
        except BaseException as exc:
            if permit is not None:
                permit.observe_exception(exc)
            raise
        finally:
            try:
                if permit is not None:
                    permit.flush()
            finally:
                _release_file_lock(lock_handle)


def should_stop_retry(exc: BaseException) -> bool:
    """Do not retry HTTP client errors or already-open provider circuits."""
    if isinstance(exc, ProviderCircuitOpenError) or bool(getattr(exc, "circuit_open", False)):
        return True
    status = _status_code(exc)
    return status is not None and 400 <= status < 500
