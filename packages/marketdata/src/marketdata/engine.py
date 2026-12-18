"""数据源主备调度器:按 ConfigProvider 的优先级链取数,首个非空即返回。

- 缓存(唯一一层,vendor 内不再各自缓存)。
- 每次取数经 MetricsSink 记录 (vendor, ok, latency, error)。
- 通过 ConfigProvider 拿源、通过注入 vendors 取实例:不依赖 web/DB。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from marketdata.cache import TTLCache
from marketdata.http import record_error
from marketdata.ports import ConfigProvider, MetricsSink
from marketdata.symbol import Market, Symbol
from marketdata.types import Request, Response
from marketdata.vendors.base import Vendor

logger = logging.getLogger(__name__)


class Engine:
    def __init__(self, *, datatype: str, vendors: dict[str, Vendor],
                 config: ConfigProvider, metrics: MetricsSink,
                 cache: TTLCache, default_ttl: float):
        self.datatype = datatype
        self.vendors = vendors
        self.config = config
        self.metrics = metrics
        self.cache = cache
        self.default_ttl = default_ttl

    def fetch(
        self,
        req: Request,
        *,
        cache_ttl_sec: float | None = None,
        min_count: int = 1,
        validate: Callable[[list], str | None] | None = None,
    ) -> Response:
        key = req.cache_key(self.datatype)
        cached = self.cache.get(key)
        if cached is not None:
            return cached

        market = req.market
        syms = [Symbol(Market(market), c) for c in req.symbols]
        sources = sorted(self.config.sources_for(self.datatype, market), key=lambda s: s.priority)

        last_err = ""
        best: Response | None = None
        attempted_vendors: list[str] = []
        provider_errors: list[str] = []
        for src in sources:
            if not src.enabled:
                continue
            vendor = self.vendors.get(src.vendor)
            if vendor is None:
                continue
            if vendor.supports_markets and market not in vendor.supports_markets:
                continue

            attempted_vendors.append(src.vendor)
            t0 = time.monotonic()
            try:
                call_config = {**(src.config or {}), "days": req.limit, **dict(req.extra)}
                data = vendor.fetch(syms, call_config)
            except Exception as e:
                latency = int((time.monotonic() - t0) * 1000)
                self.metrics.record(vendor=src.vendor, datatype=self.datatype, market=market,
                                    ok=False, count=0, latency_ms=latency, error=str(e))
                last_err = str(e)
                provider_errors.append(f"{src.vendor}: {type(e).__name__}: {e}")
                if getattr(e, "circuit_open", False):
                    logger.debug(f"[marketdata/{self.datatype}] vendor={src.vendor} skipped: {e}")
                else:
                    logger.warning(f"[marketdata/{self.datatype}] vendor={src.vendor} raised: {e}")
                    record_error(f"{src.vendor}: {type(e).__name__}: {e}")
                continue

            latency = int((time.monotonic() - t0) * 1000)
            if data:
                rejection = ""
                if validate is not None:
                    try:
                        rejection = str(validate(data) or "").strip()
                    except Exception as exc:
                        rejection = f"response validation raised {type(exc).__name__}: {exc}"
                if rejection:
                    self.metrics.record(
                        vendor=src.vendor,
                        datatype=self.datatype,
                        market=market,
                        ok=False,
                        count=len(data),
                        latency_ms=latency,
                        error=f"rejected: {rejection}",
                    )
                    last_err = rejection
                    provider_errors.append(f"{src.vendor}: rejected response: {rejection}")
                    logger.info(
                        "[marketdata/%s] vendor=%s response rejected: %s",
                        self.datatype,
                        src.vendor,
                        rejection,
                    )
                    continue

                self.metrics.record(vendor=src.vendor, datatype=self.datatype, market=market,
                                    ok=True, count=len(data), latency_ms=latency)
                resp = Response(
                    ok=True,
                    data=data,
                    vendor=src.vendor,
                    latency_ms=latency,
                    attempted_vendors=list(attempted_vendors),
                )
                if len(data) >= min_count:
                    ttl = cache_ttl_sec if cache_ttl_sec is not None else self.default_ttl
                    self.cache.set(key, resp, ttl_sec=ttl)
                    return resp
                # 非空但不足:记为候选,继续试更优
                if best is None or len(data) > len(best.data):
                    best = resp
            else:
                self.metrics.record(vendor=src.vendor, datatype=self.datatype, market=market,
                                    ok=False, count=0, latency_ms=latency, error="empty")
                last_err = "empty"

        if best is not None:
            best.attempted_vendors = list(attempted_vendors)
            ttl = cache_ttl_sec if cache_ttl_sec is not None else self.default_ttl
            self.cache.set(key, best, ttl_sec=ttl)
            return best
        return Response(
            ok=False,
            data=None,
            error="; ".join(provider_errors) or last_err or "no enabled provider",
            attempted_vendors=list(attempted_vendors),
        )
