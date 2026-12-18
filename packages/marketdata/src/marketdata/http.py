"""统一 HTTP 工具:走系统代理(trust_env=True)+ 按 host 节流 + 退避重试 + 来源标记。

默认 trust_env=True —— 遵循进程 env 的 HTTP_PROXY/NO_PROXY(宿主按 UI 的 http_proxy 设置统一注入);
没配代理时即直连。个别调用可用 proxy= 显式覆盖。
"""

from __future__ import annotations

import contextvars
import logging
import random
import ssl
import threading
import time
from contextlib import contextmanager
from typing import Any

import httpx
from marketdata.request_policy import (
    ProviderCircuitOpenError,
    provider_request,
    should_stop_retry,
)

logger = logging.getLogger(__name__)

_FETCH_SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("fetch_source", default="")


@contextmanager
def fetch_source(name: str):
    """标注取数来源,写入失败日志便于定位触发方。"""
    token = _FETCH_SOURCE.set(name or "")
    try:
        yield
    finally:
        _FETCH_SOURCE.reset(token)


def source_suffix() -> str:
    src = _FETCH_SOURCE.get()
    return f" [src={src}]" if src else ""


# 失败原因收集:默认 None = 不收集(生产热路径零开销)。数据源"测试"按钮用 capture_errors()
# 包住取数调用,把 market_get / vendor 的真实失败原因收上来透到 UI,而不是只显示"无数据"。
_ERROR_SINK: contextvars.ContextVar[list | None] = contextvars.ContextVar("md_error_sink", default=None)


@contextmanager
def capture_errors():
    """进入后,market_get / record_error 的失败原因会被收集到 yield 出的 list。"""
    errs: list[str] = []
    token = _ERROR_SINK.set(errs)
    try:
        yield errs
    finally:
        _ERROR_SINK.reset(token)


def record_error(msg: str) -> None:
    """把一条失败原因写入当前 capture_errors 上下文(无上下文则忽略)。
    供 vendor 自己 catch 异常(如 yfinance 走库、不经 market_get)时也能上报真因。"""
    sink = _ERROR_SINK.get()
    if sink is not None and msg:
        sink.append(msg)


def throttle(host_key: str, min_interval_s: float, *, deadline: float | None = None) -> None:
    """保留兼容入口；所有 endpoint 共享供应商组间隔与冷却状态。"""
    del deadline  # queue time does not consume the upstream request timeout budget
    with provider_request(host_key, min_interval_s):
        pass


def market_download(
    url: str,
    dest: str,
    *,
    host_key: str,
    headers: dict | None = None,
    min_interval_s: float = 0.0,
    timeout: float = 60.0,
    retries: int = 1,
    total_timeout: float = 600.0,
    backoff: float = 1.0,
    jitter: float = 0.25,
    symbol: str = "",
    log_label: str = "",
    trust_env: bool = True,
    follow_redirects: bool = True,
    verify: bool | str | ssl.SSLContext = True,
    proxy: str | None = None,
) -> str | None:
    """流式下载到 `dest`,避免大文件(如盘后包)整包进内存。

    与 `market_get` 共享 host 节流、系统代理与退避重试语义;失败返回 None,
    并保证不留下半截文件。
    """
    from pathlib import Path

    path = Path(dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    effective_proxy = proxy
    last_err: Any = None
    deadline = time.monotonic() + max(0.0, total_timeout)
    for attempt in range(max(1, retries + 1)):
        if time.monotonic() >= deadline:
            last_err = TimeoutError("market-data retry budget exhausted")
            break
        permit = None
        try:
            with provider_request(host_key, min_interval_s) as permit:
                deadline += permit.wait_s
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    last_err = TimeoutError("market-data retry budget exhausted")
                    break
                with httpx.Client(
                    follow_redirects=follow_redirects,
                    timeout=min(timeout, remaining),
                    headers=headers,
                    trust_env=trust_env,
                    verify=verify,
                    **({"proxy": effective_proxy} if effective_proxy else {}),
                ) as client:
                    with client.stream("GET", url) as resp:
                        permit.observe_response(resp)
                        resp.raise_for_status()
                        with path.open("wb") as handle:
                            for chunk in resp.iter_bytes():
                                handle.write(chunk)
                                if time.monotonic() >= deadline:
                                    raise TimeoutError("market-data download budget exhausted")
                return str(path)
        except ProviderCircuitOpenError as exc:
            last_err = exc
            break
        except Exception as e:
            last_err = e
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
            if (permit is not None and permit.stop_retry) or should_stop_retry(e):
                break
        if attempt < retries:
            delay = min(backoff * (attempt + 1) + random.uniform(0, jitter),
                        max(0.0, deadline - time.monotonic()))
            if delay > 0:
                time.sleep(delay)

    if last_err is not None:
        label = log_label or host_key
        sym = f" symbol={symbol}" if symbol else ""
        logger.warning(f"{label} 下载失败{sym}: {last_err}{source_suffix()}")
        record_error(f"{label}{sym}: {type(last_err).__name__}: {last_err}")
    return None


def market_get(
    url: str,
    *,
    host_key: str,
    params: dict | None = None,
    headers: dict | None = None,
    min_interval_s: float = 0.0,
    timeout: float = 10.0,
    retries: int = 2,
    total_timeout: float = 20.0,
    backoff: float = 0.4,
    jitter: float = 0.25,
    parse: str = "text",   # "text" | "json" | "content"
    encoding: str | None = None,
    symbol: str = "",
    log_label: str = "",
    raise_for_status: bool = True,
    trust_env: bool = True,
    follow_redirects: bool = True,
    verify: bool | str | ssl.SSLContext = True,
    proxy: str | None = None,
) -> Any | None:
    """走系统代理(env)+ 按 host 节流 + 退避重试。成功返回解析结果,失败返回 None 并打带来源日志。

    proxy: 显式代理,仅在给了值时传给 httpx.Client 覆盖 env 代理;不传则遵循 trust_env(env)。
    """
    effective_proxy = proxy
    last_err: Any = None
    deadline = time.monotonic() + max(0.0, total_timeout)
    for attempt in range(max(1, retries + 1)):
        if time.monotonic() >= deadline:
            last_err = TimeoutError("market-data retry budget exhausted")
            break
        permit = None
        try:
            with provider_request(host_key, min_interval_s) as permit:
                deadline += permit.wait_s
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    last_err = TimeoutError("market-data retry budget exhausted")
                    break
                with httpx.Client(
                    follow_redirects=follow_redirects,
                    timeout=min(timeout, remaining),
                    headers=headers,
                    trust_env=trust_env,
                    verify=verify,
                    **({"proxy": effective_proxy} if effective_proxy else {}),
                ) as client:
                    resp = client.get(url, params=params)
                    permit.observe_response(resp)
                    if permit.stop_retry or raise_for_status:
                        resp.raise_for_status()
                    if parse == "json":
                        return resp.json()
                    if parse == "content":
                        return resp.content
                    if encoding:
                        return resp.content.decode(encoding, errors="ignore")
                    return resp.text
        except ProviderCircuitOpenError as exc:
            last_err = exc
            break
        except Exception as e:
            last_err = e
            if (permit is not None and permit.stop_retry) or should_stop_retry(e):
                break
        if attempt < retries:
            delay = min(backoff * (attempt + 1) + random.uniform(0, jitter),
                        max(0.0, deadline - time.monotonic()))
            if delay > 0:
                time.sleep(delay)

    if last_err is not None:
        label = log_label or host_key
        sym = f" symbol={symbol}" if symbol else ""
        logger.warning(f"{label} 获取失败{sym}: {last_err}{source_suffix()}")
        record_error(f"{label}{sym}: {type(last_err).__name__}: {last_err}")
    return None


def market_post(
    url: str,
    *,
    host_key: str,
    json_body: Any = None,
    form_body: dict | None = None,
    params: dict | None = None,
    headers: dict | None = None,
    min_interval_s: float = 0.0,
    timeout: float = 10.0,
    retries: int = 1,
    total_timeout: float = 20.0,
    backoff: float = 0.4,
    jitter: float = 0.25,
    parse: str = "json",
    encoding: str | None = None,
    symbol: str = "",
    log_label: str = "",
    trust_env: bool = True,
    follow_redirects: bool = True,
    verify: bool | str | ssl.SSLContext = True,
    proxy: str | None = None,
) -> Any | None:
    """POST with the same proxy, host throttle, retry, and error reporting as ``market_get``.

    json_body(JSON 序列化)与 form_body(form-encoded)二选一;同时给出时 form_body 优先。"""
    last_err: Any = None
    deadline = time.monotonic() + max(0.0, total_timeout)
    for attempt in range(max(1, retries + 1)):
        if time.monotonic() >= deadline:
            last_err = TimeoutError("market-data retry budget exhausted")
            break
        permit = None
        try:
            with provider_request(host_key, min_interval_s) as permit:
                deadline += permit.wait_s
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    last_err = TimeoutError("market-data retry budget exhausted")
                    break
                with httpx.Client(
                    follow_redirects=follow_redirects,
                    timeout=min(timeout, remaining),
                    headers=headers,
                    trust_env=trust_env,
                    verify=verify,
                    **({"proxy": proxy} if proxy else {}),
                ) as client:
                    if form_body is not None:
                        resp = client.post(url, params=params, data=form_body)
                    else:
                        resp = client.post(url, params=params, json=json_body)
                    permit.observe_response(resp)
                    resp.raise_for_status()
                    if parse == "json":
                        return resp.json()
                    if parse == "content":
                        return resp.content
                    if encoding:
                        return resp.content.decode(encoding, errors="ignore")
                    return resp.text
        except ProviderCircuitOpenError as exc:
            last_err = exc
            break
        except Exception as exc:  # noqa: BLE001 - provider failures return None and are logged
            last_err = exc
            if (permit is not None and permit.stop_retry) or should_stop_retry(exc):
                break
        if attempt < retries:
            delay = min(
                backoff * (attempt + 1) + random.uniform(0, jitter),
                max(0.0, deadline - time.monotonic()),
            )
            if delay > 0:
                time.sleep(delay)

    if last_err is not None:
        label = log_label or host_key
        sym = f" symbol={symbol}" if symbol else ""
        logger.warning(f"{label} 获取失败{sym}: {last_err}{source_suffix()}")
        record_error(f"{label}{sym}: {type(last_err).__name__}: {last_err}")
    return None
