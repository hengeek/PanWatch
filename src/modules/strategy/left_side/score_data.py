"""Automatic, point-in-time score-input enrichment for left-side snapshots."""

from __future__ import annotations

import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from src.modules.strategy.left_side import financial_data
from src.platform.marketdata.collectors.kline_collector import KlineCollector
from src.platform.marketdata.marketdata_client import get_market_data
from src.platform.marketdata.models import MarketCode
from src.platform.persistence.database import SessionLocal
from src.platform.persistence.models import LeftSideRankingItem, LeftSideRankingSnapshot

logger = logging.getLogger(__name__)

_SCORE_DATA_VERSION = "left-side-score-input-v3"
_MAX_CANDIDATES = 30
_MARKET_WORKERS = 4
_MAX_COMPONENT_ATTEMPTS = 2
_FLOW_FIELDS = (
    "main_net_inflow", "main_net_inflow_pct", "super_net_inflow", "big_net_inflow",
    "mid_net_inflow", "small_net_inflow", "main_net_5d",
)
_SINA_FLOW_FIELDS = ("main_net_inflow", "main_net_inflow_pct", "super_net_inflow", "main_net_5d")


def _provider_error_text_is_transient(message: str) -> bool:
    value = str(message or "").lower()
    if any(token in value for token in (
        "429", "403", "rate limit", "ratelimit", "circuit open", "quota exceeded",
        "unsupported_market", "does not match", "date mismatch",
    )):
        return False
    if re.search(r"\b(?:408|425|500|502|503|504)\b", value):
        return True
    return any(token in value for token in (
        "timeout", "connection", "connecterror", "networkerror", "remoteprotocol",
        "remotedisconnected", "brokenpipe", "readerror", "writeerror",
    ))


def _date_text(value: Any) -> str:
    return str(value or "").strip()[:10].replace("/", "-")


def _json_value(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)


def _technical_data(symbol: str, signal_date: str, *, retry_missing: bool = False) -> dict[str, Any]:
    collector = KlineCollector(MarketCode.CN)
    from marketdata import capture_errors

    provider_errors: list[str] = []
    try:
        with capture_errors() as provider_errors:
            bars = collector.get_klines(
                symbol,
                days=120,
                required_date=signal_date,
                retry_missing=retry_missing,
            )
    except Exception as exc:
        logger.warning("Left-side signal-date kline fetch failed for %s: %s", symbol, exc)
        return {
            "status": "unavailable",
            "signal_date": signal_date,
            "source": "",
            "available_fields": [],
            "missing_fields": ["technical_indicators", "signal_date_bar"],
            "indicators": {},
            "retryable": financial_data._is_transient_source_error(exc),
        }
    eligible = [bar for bar in bars if _date_text(bar.date) and _date_text(bar.date) <= signal_date]
    eligible.sort(key=lambda bar: _date_text(bar.date))
    if not eligible or _date_text(eligible[-1].date) != signal_date:
        return {
            "status": "unavailable",
            "signal_date": signal_date,
            "source": ", ".join(dict.fromkeys(str(getattr(bar, "source", "") or "") for bar in eligible if getattr(bar, "source", ""))),
            "available_fields": [],
            "missing_fields": ["technical_indicators", "signal_date_bar"],
            "indicators": {},
            "retryable": any(_provider_error_text_is_transient(error) for error in provider_errors),
        }

    indicators = asdict(collector.get_technical_indicators(klines=eligible))
    values = {key: _json_value(value) for key, value in indicators.items() if value is not None}
    sources = list(dict.fromkeys(str(getattr(bar, "source", "") or "") for bar in eligible if getattr(bar, "source", "")))
    fields = list(values)
    return {
        "status": "available" if fields else "unavailable",
        "signal_date": signal_date,
        "source": ", ".join(sources) or "PanWatch KlineCollector",
        "bar_count": len(eligible),
        "available_fields": fields,
        "missing_fields": [key for key in indicators if indicators[key] is None],
        "indicators": values,
        # A valid same-date bar with incomplete indicator history is a data
        # coverage limit, not a transport failure; retrying repeats the same query.
        "retryable": False,
    }


def _capital_flow_data(symbol: str, signal_date: str, *, retry_missing: bool = False) -> dict[str, Any]:
    del retry_missing  # Capital-flow Engine cache is disabled; retry naturally rechecks enabled vendors.
    from marketdata import capture_errors

    provider_errors: list[str] = []
    fetch_exception: BaseException | None = None
    try:
        with capture_errors() as provider_errors:
            flow = get_market_data().capital_flow(symbol, market="CN", required_date=signal_date)
    except Exception as exc:
        logger.warning("Left-side signal-date capital-flow fetch failed for %s: %s", symbol, exc)
        fetch_exception = exc
        flow = None
    if flow is None:
        retryable = False
        if fetch_exception is not None:
            retryable = financial_data._is_transient_source_error(fetch_exception)
        else:
            retryable = any(_provider_error_text_is_transient(error) for error in provider_errors)
        return {
            "status": "unavailable",
            "signal_date": signal_date,
            "source": "",
            "observed_date": "",
            "available_fields": [],
            "missing_fields": [*_FLOW_FIELDS, "signal_date_missing"],
            "not_provided_fields": [],
            "values": {},
            "retryable": retryable,
        }

    source = str(getattr(flow, "source", "") or "")
    observed_date = _date_text(getattr(flow, "date", ""))
    declared_fields = _SINA_FLOW_FIELDS if source.casefold() == "sina" else _FLOW_FIELDS
    values = {
        key: _json_value(getattr(flow, key, None))
        for key in declared_fields
        if getattr(flow, key, None) is not None
    }
    exact_date = observed_date == signal_date
    core_available = values.get("main_net_inflow") is not None
    accepted = exact_date and core_available
    available = list(values) if accepted else []
    return {
        "status": "available" if available else (
            "stale" if observed_date and not exact_date else "unavailable"
        ),
        "signal_date": signal_date,
        "source": source,
        "observed_date": observed_date,
        "available_fields": available,
        "missing_fields": [
            *[key for key in declared_fields if key not in available],
            *([] if exact_date else ["signal_date_mismatch" if observed_date else "signal_date_missing"]),
            *([] if core_available else ["main_net_inflow_missing"]),
        ],
        "not_provided_fields": [key for key in _FLOW_FIELDS if key not in _SINA_FLOW_FIELDS] if source.casefold() == "sina" else [],
        "values": values if accepted else {},
        # Optional fields absent from a valid same-date response are not a
        # transport failure; retrying would fetch the same whole endpoint again.
        # Stale dates and absent optional/core fields are not transport errors.
        "retryable": False,
    }


def _financial_data(symbol: str, signal_date: str) -> dict[str, Any]:
    try:
        # Daily batch enrichment intentionally avoids per-symbol BaoStock logins;
        # AKShare's point-in-time statement prefill remains explicitly unapproved.
        result = financial_data.fetch_financial_prefill(symbol, signal_date, baostock_module=False)
        values = result.get("financial_data") if isinstance(result.get("financial_data"), dict) else {}
        return {
            "status": "available" if values else "unavailable",
            "signal_date": signal_date,
            "report_period": values.get("report_period") or "",
            "source": str(result.get("financial_source") or ""),
            "source_url": str(result.get("financial_evidence_url") or ""),
            "evidence": str(result.get("financial_evidence") or "")[:1200],
            "financial_status": str(result.get("financial_status") or "needs_review"),
            "available_fields": [key for key, value in values.items() if value not in (None, "", [], {})],
            "missing_fields": list(result.get("missing_fields") or []),
            "warnings": list(result.get("warnings") or []),
            "financial_data": values,
            "retryable": bool(result.get("retryable", False)),
        }
    except Exception as exc:
        logger.warning("Left-side automatic financial prefill failed for %s: %s", symbol, exc)
        return {
            "status": "unavailable",
            "signal_date": signal_date,
            "report_period": "",
            "source": "",
            "source_url": "",
            "evidence": "",
            "financial_status": "needs_review",
            "available_fields": [],
            "missing_fields": ["financial_prefill"],
            "warnings": ["自动财务预填暂不可用"],
            "financial_data": {},
            "retryable": bool(getattr(exc, "retryable", False)),
        }


def enrich_snapshot_score_inputs(snapshot_id: str, *, max_candidates: int = _MAX_CANDIDATES) -> dict[str, Any]:
    """Fetch financial and trend/flow inputs for the report's top snapshot candidates.

    Results are stored on the ranking item, tied to the snapshot. Each candidate
    fails independently; missing or stale upstream data remains explicit.
    """
    from src.modules.strategy.left_side.rankings import visible_ranking_query

    db = SessionLocal()
    try:
        snapshot = db.get(LeftSideRankingSnapshot, snapshot_id)
        if not snapshot or snapshot.status not in {"succeeded", "partial"}:
            return {"snapshot_id": snapshot_id, "status": "skipped", "reason": "snapshot_not_published"}
        query, _ = visible_ranking_query(db, snapshot_id)
        rows = query.filter(LeftSideRankingItem.low_composite.is_not(None)).order_by(
            LeftSideRankingItem.low_composite.desc(),
            LeftSideRankingItem.pe_ttm.asc(),
            LeftSideRankingItem.symbol.asc(),
        ).limit(max(1, min(int(max_candidates), _MAX_CANDIDATES))).all()
        signal_date = _date_text(snapshot.signal_date)
        candidates = [(row.id, row.symbol, dict(row.score_data or {})) for row in rows]
    finally:
        db.close()

    if not candidates:
        return {"snapshot_id": snapshot_id, "status": "empty", "candidate_count": 0}

    actions = []
    for row_id, symbol, existing in candidates:
        same_input = existing.get("version") == _SCORE_DATA_VERSION and existing.get("signal_date") == signal_date
        base = existing if same_input else {}
        attempts = base.get("retry_state") if isinstance(base.get("retry_state"), dict) else {}
        needed = {
            "earnings": _component_needs_retry(base, "earnings", attempts),
            "technical": _component_needs_retry(base, "technical", attempts),
            "capital_flow": _component_needs_retry(base, "capital_flow", attempts),
        }
        actions.append((row_id, symbol, base, needed, {**attempts}))

    if not any(any(needed.values()) for _, _, _, needed, _ in actions):
        exhausted = sum(
            1
            for _, _, base, _, attempts in actions
            for component in ("earnings", "technical", "capital_flow")
            if _component_retryable(base, component) and _attempt_count(attempts, component) >= _MAX_COMPONENT_ATTEMPTS
        )
        return {
            "snapshot_id": snapshot_id,
            "status": "partial" if exhausted else "reused",
            "candidate_count": len(candidates),
            "saved_count": 0,
            "retryable_count": 0,
            "retry_exhausted_count": exhausted,
        }

    market_data_by_id: dict[int, dict[str, Any]] = {}
    market_actions = [
        action for action in actions if action[3]["technical"] or action[3]["capital_flow"]
    ]
    with ThreadPoolExecutor(max_workers=min(_MARKET_WORKERS, len(market_actions) or 1)) as pool:
        future_map = {}
        for row_id, symbol, _, needed, attempts in market_actions:
            retry_missing = any(
                needed[key] and _attempt_count(attempts, key) > 0
                for key in ("technical", "capital_flow")
            )
            future_map[pool.submit(
                _collect_market_inputs,
                symbol,
                signal_date,
                collect_technical=needed["technical"],
                collect_flow=needed["capital_flow"],
                retry_missing=retry_missing,
            )] = (row_id, symbol, needed)
        for future in as_completed(future_map):
            row_id, symbol, needed = future_map[future]
            try:
                market_data_by_id[row_id] = future.result()
            except Exception as exc:
                logger.warning("Left-side technical/flow enrichment failed for %s: %s", symbol, exc)
                failed = {}
                if needed["technical"]:
                    failed["technical"] = {
                        "status": "unavailable", "signal_date": signal_date, "source": "",
                        "available_fields": [], "missing_fields": ["technical_indicators"],
                        "indicators": {}, "retryable": True,
                    }
                if needed["capital_flow"]:
                    failed["capital_flow"] = {
                        "status": "unavailable", "signal_date": signal_date, "source": "",
                        "observed_date": "", "available_fields": [], "missing_fields": list(_FLOW_FIELDS),
                        "not_provided_fields": [], "values": {}, "retryable": True,
                    }
                market_data_by_id[row_id] = failed

    enriched: dict[int, dict[str, Any]] = {}
    for row_id, symbol, base, needed, old_attempts in actions:
        attempts = {
            component: _attempt_count(old_attempts, component)
            for component in ("earnings", "technical", "capital_flow")
        }
        financial = dict(base.get("earnings") or {})
        technical = dict((base.get("trend_flow") or {}).get("technical") or {})
        flow = dict((base.get("trend_flow") or {}).get("capital_flow") or {})
        if needed["earnings"]:
            financial = _financial_data(symbol, signal_date)
            attempts["earnings"] += 1
            financial["attempt_count"] = attempts["earnings"]

        collected = market_data_by_id.get(row_id, {})
        if needed["technical"]:
            technical = dict(collected.get("technical") or {})
            attempts["technical"] += 1
            technical["attempt_count"] = attempts["technical"]
        if needed["capital_flow"]:
            flow = dict(collected.get("capital_flow") or {})
            attempts["capital_flow"] += 1
            flow["attempt_count"] = attempts["capital_flow"]

        trend_status = _trend_flow_status(technical, flow)
        enriched[row_id] = {
            "version": _SCORE_DATA_VERSION,
            "signal_date": signal_date,
            "refreshed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "earnings": financial,
            "trend_flow": {
                "status": trend_status,
                "signal_date": signal_date,
                "technical": technical,
                "capital_flow": flow,
            },
            "retry_state": attempts,
        }

    db = SessionLocal()
    try:
        saved = 0
        for row_id, _, _ in candidates:
            row = db.get(LeftSideRankingItem, row_id)
            if row:
                row.score_data = enriched[row_id]
                saved += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    earnings_available = sum(data["earnings"].get("status") == "available" for data in enriched.values())
    trend_available = sum(bool(data.get("trend_flow", {}).get("technical", {}).get("available_fields")) for data in enriched.values())
    flow_available = sum(bool(data.get("trend_flow", {}).get("capital_flow", {}).get("available_fields")) for data in enriched.values())
    retryable_count = sum(
        1
        for data in enriched.values()
        for component in ("earnings", "technical", "capital_flow")
        if _component_retryable(data, component)
        and _attempt_count(data.get("retry_state", {}), component) < _MAX_COMPONENT_ATTEMPTS
    )
    retry_exhausted_count = sum(
        1
        for data in enriched.values()
        for component in ("earnings", "technical", "capital_flow")
        if _component_retryable(data, component)
        and _attempt_count(data.get("retry_state", {}), component) >= _MAX_COMPONENT_ATTEMPTS
    )
    return {
        "snapshot_id": snapshot_id,
        "status": "completed" if saved == len(candidates) and not retryable_count and not retry_exhausted_count else "partial",
        "candidate_count": len(candidates),
        "saved_count": saved,
        "earnings_available": earnings_available,
        "trend_available": trend_available,
        "capital_flow_available": flow_available,
        "retryable_count": retryable_count,
        "retry_exhausted_count": retry_exhausted_count,
    }


def _attempt_count(retry_state: Any, component: str) -> int:
    try:
        return max(0, int((retry_state or {}).get(component, 0)))
    except (TypeError, ValueError, AttributeError):
        return 0


def _component_data(score_data: dict[str, Any], component: str) -> dict[str, Any]:
    if component == "earnings":
        value = score_data.get("earnings")
    else:
        trend = score_data.get("trend_flow") if isinstance(score_data.get("trend_flow"), dict) else {}
        value = trend.get("technical" if component == "technical" else "capital_flow")
    return value if isinstance(value, dict) else {}


def _component_retryable(score_data: dict[str, Any], component: str) -> bool:
    return bool(_component_data(score_data, component).get("retryable"))


def _component_needs_retry(score_data: dict[str, Any], component: str, retry_state: dict[str, Any]) -> bool:
    if not score_data:
        return True
    return (
        _component_retryable(score_data, component)
        and _attempt_count(retry_state, component) < _MAX_COMPONENT_ATTEMPTS
    )


def _trend_flow_status(technical: dict[str, Any], flow: dict[str, Any]) -> str:
    has_technical = bool(technical.get("available_fields"))
    has_flow = bool(flow.get("available_fields"))
    return "available" if has_technical and has_flow else ("partial" if has_technical or has_flow else "unavailable")


def _collect_market_inputs(
    symbol: str,
    signal_date: str,
    *,
    collect_technical: bool = True,
    collect_flow: bool = True,
    retry_missing: bool = False,
) -> dict[str, dict[str, Any]]:
    collected = {}
    if collect_technical:
        collected["technical"] = _technical_data(symbol, signal_date, retry_missing=retry_missing)
    if collect_flow:
        collected["capital_flow"] = _capital_flow_data(symbol, signal_date, retry_missing=retry_missing)
    return collected
