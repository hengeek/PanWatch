"""Build and persist independent left-side observation rankings.

These records are deliberately separate from StrategySignalRun and are never
consumed by the existing paper-trading entry scanner.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any

from sqlalchemy.exc import IntegrityError

from src.platform.marketdata.collectors.kline_collector import KlineCollector, kline_source
from src.platform.marketdata.instruments import infer_asset_type
from src.platform.marketdata.marketdata_client import get_market_data
from src.platform.marketdata.models import MarketCode
from src.platform.marketdata.stock_list import (
    get_current_active_a_share_symbols,
    get_stock_list,
    get_stock_list_metadata,
)
from src.platform.marketdata.cn_symbol import get_cn_exchange
from src.platform.persistence.database import SessionLocal
from src.platform.persistence.models import LeftSideCandidateReview, LeftSideRankingItem, LeftSideRankingSnapshot
from src.platform.scheduling import trading_calendar

logger = logging.getLogger(__name__)

PARAMETERS = {
    "version": "left-side-observation-v5",
    "market": "CN",
    "pe_field": "pe_ttm",
    "pe_source_allowlist": ["tencent"],
    "pe_source_field_map": "Tencent qt.gtimg fundamentals index 39; verify against live quote before production use",
    "pe_min_exclusive": 0,
    "pe_max_exclusive": 30,
    # PE 历史分位只比较最近一年估值环境;正 PE 有效样本不足时不推断低估值。
    "pe_percentile_window_years": 1,
    "pe_percentile_max": 30.0,
    "pe_percentile_min_samples": 180,
    "pe_percentile_max_age_days": 30,
    "valuation_batch_size": 16,
    "valuation_workers": 4,
    "consensus_min_analysts": 3,
    "forward_pe_warning": 40.0,
    "consensus_workers": 4,
    # 上市不足一年(按自然日)的标的暂不进入观察榜;缺失上市日期时保留并标记未知。
    "min_listing_days": 365,
    "low_weights": {"pe": 0.20, "low_60": 0.40, "low_250": 0.40},
    "history_windows": [60, 250, 1000],
    "drawdown_windows": [10, 30, 90],
    "history_workers": 4,
    "risk_workers": 4,
    "fundamentals_batch_size": 100,
    "universe_freshness": "cache age is recorded; catalog completeness remains unverified",
    "risk_status": "pending_authoritative_verification",
    "admission_status": "observation_only",
}

BOARDS = {
    "pe_percentile": ("pe_percentile", "asc"),
    "low_composite": ("low_composite", "desc"),
    "low_60": ("low_60", "desc"),
    "low_250": ("low_250", "desc"),
    "low_1000": ("low_1000", "desc"),
    "drawdown_10": ("drawdown_10", "desc"),
    "drawdown_30": ("drawdown_30", "desc"),
    "drawdown_90": ("drawdown_90", "desc"),
}

# PE 历史分位是准入条件，不作为候选池的选股来源。
CANDIDATE_BOARDS = {board: spec for board, spec in BOARDS.items() if board != "pe_percentile"}

_CN_STOCK_CODE = re.compile(r"^(?:60|68|00|30|4|8|92)\d{4}$")
_REFRESH_LOCK = threading.Lock()
_WORKER: threading.Thread | None = None
_CANCEL_EVENTS: dict[str, threading.Event] = {}
_SNAPSHOT_LEASE_MINUTES = 20


def _now_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class _BaoStockAccessBlocked(RuntimeError):
    """BaoStock denied this IP; continuing a full scan would only repeat failures."""


def _query_pe_percentile(
    provider,
    symbol: str,
    start_date: str,
    signal_date: str,
    window_years: int,
    min_samples: int,
    max_age_days: int,
) -> dict[str, Any]:
    """Fetch and reduce one symbol's PE history, preserving provider failure details."""
    response = provider.valuation_history_response(
        symbol,
        market="CN",
        start_date=start_date,
        end_date=signal_date,
    )
    error = str(response.error or "")
    attempted = set(getattr(response, "attempted_vendors", []) or [])
    if ("10001011" in error or "黑名单用户" in error) and "eastmoney" not in attempted:
        raise _BaoStockAccessBlocked(f"BaoStock 已限制当前 IP：{error}")
    if not response.ok and error and error != "empty":
        raise RuntimeError(f"估值历史数据源失败：{error}")
    return calculate_pe_percentile(
        response.data or [],
        signal_date,
        window_years=window_years,
        min_samples=min_samples,
        max_age_days=max_age_days,
    )


def _query_pe_percentile_batch(
    provider,
    symbols: list[str],
    start_date: str,
    signal_date: str,
    window_years: int,
    min_samples: int,
    max_age_days: int,
) -> dict[str, dict[str, Any]]:
    """Query a small symbol group so providers with multi-code endpoints can batch."""
    if not hasattr(provider, "valuation_histories_response"):
        return {
            symbol: _query_pe_percentile(
                provider, symbol, start_date, signal_date,
                window_years, min_samples, max_age_days,
            )
            for symbol in symbols
        }

    response = provider.valuation_histories_response(
        symbols,
        market="CN",
        start_date=start_date,
        end_date=signal_date,
    )
    error = str(response.error or "")
    attempted = set(getattr(response, "attempted_vendors", []) or [])
    if (
        not response.ok
        and ("10001011" in error or "黑名单用户" in error)
        and "eastmoney" not in attempted
    ):
        raise _BaoStockAccessBlocked(f"BaoStock 已限制当前 IP：{error}")
    if not response.ok and error and error != "empty":
        raise RuntimeError(f"估值历史数据源失败：{error}")

    points_by_symbol: dict[str, list[Any]] = {symbol: [] for symbol in symbols}
    for point in response.data or []:
        symbol = str(getattr(point, "symbol", "") or "")
        if symbol in points_by_symbol:
            points_by_symbol[symbol].append(point)
    if len(symbols) == 1 and not points_by_symbol[symbols[0]]:
        points_by_symbol[symbols[0]] = list(response.data or [])
    return {
        symbol: calculate_pe_percentile(
            points_by_symbol[symbol],
            signal_date,
            window_years=window_years,
            min_samples=min_samples,
            max_age_days=max_age_days,
        )
        for symbol in symbols
    }


def _is_name_excluded(name: str) -> bool:
    normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(name or ""))).upper()
    return normalized.startswith(("ST", "*ST", "SST", "S*ST")) or "退市" in normalized or normalized.endswith("退")


def _resolve_universe_st(
    provider, universe: list[dict[str, Any]]
) -> tuple[set[str], str, str]:
    """Resolve the ST/*ST exclusion set and record where it came from.

    The authoritative name list comes from the market-data engine. If it is
    unavailable or empty, fall back to the local name rule and say so; the
    snapshot must never imply an authoritative list was used.
    """
    name_excluded = {
        str(item.get("symbol") or "")
        for item in universe
        if _is_name_excluded(str(item.get("name") or ""))
    }
    try:
        rows = provider.st_symbols()
        if rows:
            observed = max(
                (str(getattr(row, "observed_at", "") or "") for row in rows),
                default="",
            )
            return {
                str(getattr(row, "symbol", "") or "") for row in rows
            } - {""}, "baostock_name", observed
    except Exception as exc:
        logger.warning("左侧股票池 ST 名单获取失败,回退名称规则: %s", exc)
    return name_excluded, "name_fallback", ""


def _filter_new_listings(
    provider,
    eligible: list[dict[str, Any]],
    signal_date: str,
    min_listing_days: int,
) -> tuple[list[dict[str, Any]], int, int, int, str]:
    """Filter known listings and use a live catalog only for recent missing rows.

    Current catalog membership has no historical dates, so it must not be used to
    reconstruct old universes. It is limited to the latest live scan window and
    recorded separately from authoritative delisting data.
    """
    if not eligible:
        return [], 0, 0, 0, "not_requested"
    try:
        signal_day = date.fromisoformat(signal_date)
    except ValueError:
        return eligible, 0, 0, 0, "unavailable"
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    live_scan_window = timedelta(days=3)
    can_use_current_catalog = date.min <= signal_day <= today and today - signal_day <= live_scan_window
    symbols = [str(item.get("symbol") or "") for item in eligible if item.get("symbol")]
    listing_error = False
    try:
        rows = provider.listing_info(symbols, market="CN")
    except Exception as exc:
        logger.warning("左侧股票池上市信息获取失败,保留全部标的: %s", exc)
        rows = []
        listing_error = True
    by_symbol = {
        str(getattr(row, "symbol", "") or ""): row for row in rows if getattr(row, "symbol", None)
    }
    missing = [item for item in eligible if str(item.get("symbol") or "") not in by_symbol]
    active_symbols = get_current_active_a_share_symbols() if missing and can_use_current_catalog else None
    kept: list[dict[str, Any]] = []
    excluded_new = 0
    excluded_delisted = 0
    excluded_inactive_catalog = 0
    for item in eligible:
        symbol = str(item.get("symbol") or "")
        info = by_symbol.get(symbol)
        status = str(getattr(info, "status", "") or "").strip().lower() if info else ""
        out_date = str(getattr(info, "out_date", "") or "") if info else ""
        try:
            out_day = date.fromisoformat(out_date[:10]) if out_date else None
        except ValueError:
            out_day = None
        if status == "delisted" or (out_day is not None and out_day <= signal_day):
            excluded_delisted += 1
            continue
        ipo_date = str(getattr(info, "ipo_date", "") or "") if info else ""
        try:
            ipo_day = date.fromisoformat(ipo_date) if ipo_date else None
        except ValueError:
            ipo_day = None
        if ipo_day is not None and (signal_day - ipo_day).days < min_listing_days:
            excluded_new += 1
            continue
        if (
            info is None
            and active_symbols is not None
            and get_cn_exchange(symbol) in {"SH", "SZ"}
            and symbol not in active_symbols
        ):
            excluded_inactive_catalog += 1
            continue
        kept.append(item)
    if active_symbols is not None and missing:
        source = "baostock+akshare_active_catalog" if by_symbol else "akshare_active_catalog"
    elif by_symbol and len(by_symbol) == len(symbols):
        source = "baostock"
    elif by_symbol:
        source = "baostock_partial"
    elif listing_error:
        source = "unavailable"
    elif not can_use_current_catalog:
        source = "historical_unknown"
    else:
        source = "unavailable" if listing_error or active_symbols is None else "partial"
    return kept, excluded_new, excluded_delisted, excluded_inactive_catalog, source


def financial_candidate_risks(data: dict[str, Any], *, explained: bool = False) -> list[str]:
    """Identify disclosed financial risks; missing numbers never imply a pass."""
    reasons = []
    for key, label in (("annual_net_profit", "最近年度归母利润非正"), ("ttm_net_profit", "TTM归母利润非正"), ("adjusted_ttm_net_profit", "扣非TTM利润非正")):
        value = _numeric(data.get(key))
        if value is not None and value <= 0:
            reasons.append(label)
    audit = str(data.get("audit_opinion") or "")
    if any(token in audit for token in ("否定", "无法表示")):
        reasons.append("审计意见存在重大风险")
    if not explained:
        profit, adjusted = _numeric(data.get("ttm_net_profit")), _numeric(data.get("adjusted_ttm_net_profit"))
        consolidated, cash = _numeric(data.get("consolidated_ttm_net_profit")), _numeric(data.get("operating_cash_flow_ttm"))
        if profit is not None and profit > 0 and adjusted is not None and adjusted / profit < 0.5:
            reasons.append("扣非利润占比低于50%，待专项复核")
        if consolidated is not None and consolidated > 0 and cash is not None and cash / consolidated < 0.5:
            reasons.append("经营现金流支持低于50%，待专项复核")
        peer, short_debt, available = (_numeric(data.get(k)) for k in ("debt_peer_percentile", "short_term_debt", "unrestricted_cash"))
        if peer is not None and peer >= 80 and short_debt is not None and short_debt > 0 and available is not None and available / short_debt < 1:
            reasons.append("同行高负债且非受限现金不足以覆盖短债，待专项复核")
    return reasons


def visible_ranking_query(db, snapshot_id: str):
    """Apply current known-risk overlays before ranking, counting or pagination.

    Snapshot rows remain immutable for audit. Explicit adverse decisions persist
    across snapshots until an explicit positive decision for that field replaces
    them; creating a blank/pending review cannot erase an unresolved risk.
    """
    names = dict(db.query(LeftSideRankingItem.symbol, LeftSideRankingItem.name).filter_by(snapshot_id=snapshot_id).all())
    exclusions: dict[str, list[str]] = {
        symbol: ["ST或退市名称硬过滤"] for symbol, name in names.items() if _is_name_excluded(name)
    }
    states = {
        "security_status": ({"normal", "st", "delisting", "delisted", "conflict"}, {"st", "delisting", "delisted", "conflict"}, "证券风险状态未解除"),
        "security_trading_status": ({"trading", "suspended", "halted"}, {"suspended", "halted"}, "已确认停牌或临停"),
        "pe_status": ({"verified", "conflict"}, {"conflict"}, "独立PE来源冲突未解除"),
        "financial_status": ({"passed", "rejected"}, {"rejected"}, "财务风险复核未通过"),
        "event_status": ({"clear", "risk"}, {"risk"}, "重大事件或经营风险未解除"),
        "review_status": ({"approved", "rejected"}, {"rejected"}, "已被人工标记排除"),
    }
    seen = set()
    reviews = db.query(LeftSideCandidateReview).filter(LeftSideCandidateReview.symbol.in_(list(names) or ["__none__"])).order_by(LeftSideCandidateReview.updated_at.desc(), LeftSideCandidateReview.id.desc()).all()
    for review in reviews:
        for field, (explicit, adverse, reason) in states.items():
            key = (review.symbol, field)
            value = getattr(review, field)
            if key in seen or value not in explicit:
                continue
            seen.add(key)
            if value in adverse:
                exclusions.setdefault(review.symbol, []).append(reason)
    # Pick the newest explicitly sourced report, not a newer blank review.
    financial_reviews = {}
    today = datetime.now(timezone.utc).astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
    for review in reviews:
        data = review.financial_data or {}
        period, announced = str(data.get("report_period") or "")[:10], str(data.get("announcement_at") or "")[:10]
        try:
            valid_dates = date.fromisoformat(period) <= date.fromisoformat(announced) <= date.fromisoformat(today)
        except ValueError:
            valid_dates = False
        if not valid_dates or not (review.financial_source and review.financial_evidence):
            continue
        old = financial_reviews.get(review.symbol)
        if old is None or (period, announced) > (str(old.financial_data.get("report_period"))[:10], str(old.financial_data.get("announcement_at"))[:10]):
            financial_reviews[review.symbol] = review
    for symbol, review in financial_reviews.items():
        reasons = financial_candidate_risks(review.financial_data, explained=review.financial_status == "passed" and bool(review.financial_data.get("review_explanation")))
        if reasons:
            exclusions.setdefault(symbol, []).extend(reasons)
    query = db.query(LeftSideRankingItem).filter_by(snapshot_id=snapshot_id)
    if exclusions:
        query = query.filter(LeftSideRankingItem.symbol.notin_(list(exclusions)))
    details = [{"symbol": symbol, "name": names[symbol], "reasons": reasons} for symbol, reasons in sorted(exclusions.items())]
    return query, details


def _is_cn_stock(item: dict[str, Any]) -> bool:
    symbol = str(item.get("symbol") or "").strip()
    return (
        str(item.get("market") or "").upper() == "CN"
        and infer_asset_type(str(item.get("name") or ""), item.get("asset_type")) == "stock"
        and bool(_CN_STOCK_CODE.fullmatch(symbol))
    )


def _numeric(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _timestamp_text(value: Any) -> str:
    if value is None:
        return ""
    formatter = getattr(value, "isoformat", None)
    return formatter() if callable(formatter) else str(value)


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def calculate_pe_percentile(
    points: list[Any],
    as_of: str,
    *,
    window_years: int = 1,
    min_samples: int = 180,
    max_age_days: int = 30,
) -> dict[str, Any]:
    """计算信号日 PE(TTM) 在自身历史中的分位。

    只使用 ``date <= as_of`` 且落在窗口内的正 PE;任何缺失/样本不足/数据过旧
    都返回明确状态,而不是把缺失当作低估值。
    """
    as_of_day = _day(as_of)
    result: dict[str, Any] = {
        "pe_percentile": None,
        "pe_percentile_window": int(window_years),
        "pe_percentile_samples": 0,
        "pe_percentile_status": "unavailable",
        "pe_history_start": "",
        "pe_history_observed_at": "",
        "pe_history_value": None,
        "pe_history_source": "",
    }
    if as_of_day is None:
        result["pe_percentile_status"] = "invalid_as_of"
        return result

    window_start = as_of_day - timedelta(days=365 * max(1, int(window_years)))
    valid: list[tuple[date, float, str, str]] = []
    for point in points or []:
        day = _day(getattr(point, "date", ""))
        pe = _numeric(getattr(point, "pe_ttm", None))
        if day is None or pe is None or pe <= 0:
            continue
        if day < window_start or day > as_of_day:
            continue
        valid.append((day, pe, str(getattr(point, "source", "") or ""), str(getattr(point, "date", ""))))

    if not valid:
        return result

    valid.sort(key=lambda item: item[0])
    latest_day, current_pe, source, observed_at = valid[-1]
    result["pe_percentile_samples"] = len(valid)
    result["pe_history_start"] = valid[0][0].isoformat()
    result["pe_history_observed_at"] = observed_at[:10]
    result["pe_history_value"] = current_pe
    result["pe_history_source"] = source

    if (as_of_day - latest_day).days > max(0, int(max_age_days)):
        result["pe_percentile_status"] = "stale"
        return result
    if len(valid) < max(1, int(min_samples)):
        result["pe_percentile_status"] = "insufficient_samples"
        return result

    below = sum(1 for _, pe, _, _ in valid if pe <= current_pe)
    result["pe_percentile"] = round(100.0 * below / len(valid), 2)
    result["pe_percentile_status"] = "ok"
    return result


def pe_percentile_admission(
    result: dict[str, Any],
    *,
    max_percentile: float = 30.0,
) -> str:
    """返回 passed / rejected / unverified。

    缺失或样本不足时保留标的但标记 unverified;只有拿到有效分位且高于阈值才排除。
    """
    if str(result.get("pe_percentile_status") or "") != "ok":
        return "unverified"
    percentile = _numeric(result.get("pe_percentile"))
    if percentile is None:
        return "unverified"
    return "passed" if percentile <= float(max_percentile) else "rejected"


def calculate_forward_metrics(
    signal_close: float,
    forecasts: list[Any],
    as_of: str,
    *,
    min_analysts: int = 3,
) -> dict[str, Any]:
    """计算 Forward PE / PEG;数据不足时保留一致预期原值但不产生估值结论。

    ``fiscal_year`` 取信号日当年或之后最近的预测年度。机构数低于阈值、
    EPS 非正或价格无效时,Forward PE 保持 None;PEG 还要求连续三年正 EPS。
    """
    result: dict[str, Any] = {
        "forward_pe": None,
        "peg": None,
        "consensus_eps": None,
        "consensus_year": None,
        "analyst_count": None,
        "consensus_source": "",
        "consensus_observed_at": "",
    }
    as_of_day = _day(as_of)
    price = _numeric(signal_close)
    if as_of_day is None or price is None or price <= 0:
        return result

    by_year: dict[int, dict[str, Any]] = {}
    for forecast in forecasts or []:
        try:
            year = int(getattr(forecast, "fiscal_year", 0))
        except (TypeError, ValueError):
            continue
        eps = _numeric(getattr(forecast, "eps_avg", None))
        count = _numeric(getattr(forecast, "analyst_count", None))
        if year < as_of_day.year or eps is None or count is None:
            continue
        by_year[year] = {
            "eps": eps,
            "count": int(count),
            "source": str(getattr(forecast, "source", "") or ""),
            "observed_at": str(getattr(forecast, "observed_at", "") or ""),
        }
    if not by_year:
        return result

    base_year = min(by_year)
    base = by_year[base_year]
    result.update(
        consensus_eps=base["eps"],
        consensus_year=base_year,
        analyst_count=base["count"],
        consensus_source=base["source"],
        consensus_observed_at=base["observed_at"],
    )
    if base["count"] < max(1, int(min_analysts)) or base["eps"] <= 0:
        return result

    forward_pe = price / base["eps"]
    result["forward_pe"] = round(forward_pe, 2)

    eps_two = (by_year.get(base_year + 1) or {}).get("eps")
    eps_three = (by_year.get(base_year + 2) or {}).get("eps")
    if eps_two is not None and eps_three is not None and eps_two > 0 and eps_three > 0:
        cagr = (eps_three / base["eps"]) ** 0.5 - 1
        if cagr > 0:
            result["peg"] = round(forward_pe / (cagr * 100), 2)
    return result


def _collect_consensus(
    provider,
    results: list[dict[str, Any]],
    signal_date: str,
    *,
    snapshot_id: str,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, dict[str, Any]], int]:
    """并发读取机构一致预期并计算 Forward PE / PEG。

    逐只串行时这一段是全扫描最慢的环节(每只一次 HTTP),因此用线程池并发;
    单只失败只计入 errors,不影响其余标的。
    """
    consensus_by_symbol: dict[str, dict[str, Any]] = {}
    consensus_checked = 0
    consensus_errors = 0
    min_analysts = int(PARAMETERS["consensus_min_analysts"])
    with ThreadPoolExecutor(max_workers=int(PARAMETERS["consensus_workers"])) as pool:
        futures = {
            pool.submit(provider.consensus, str(item.get("symbol") or ""), market="CN"): item
            for item in results
        }
        for future in as_completed(futures):
            if cancel_event and cancel_event.is_set():
                for pending in futures:
                    pending.cancel()
                raise InterruptedError("榜单计算已取消")
            item = futures[future]
            symbol = str(item.get("symbol") or "")
            try:
                forecasts = future.result()
                consensus_by_symbol[symbol] = calculate_forward_metrics(
                    float(item.get("signal_close") or 0),
                    forecasts,
                    signal_date,
                    min_analysts=min_analysts,
                )
            except Exception as exc:
                consensus_errors += 1
                logger.warning("左侧榜一致预期失败 %s: %s", symbol, exc)
            consensus_checked += 1
            if consensus_checked % 50 == 0 or consensus_checked == len(results):
                _update_snapshot(
                    snapshot_id,
                    consensus_checked=consensus_checked,
                    consensus_errors=consensus_errors,
                    phase="consensus",
                    message=f"一致预期 {consensus_checked}/{len(results)}",
                )
    return consensus_by_symbol, consensus_errors


def _collect_risk_verification(
    results: list[dict[str, Any]],
    signal_date: str,
    *,
    snapshot_id: str,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, dict[str, Any]], int]:
    """Fetch one independent market status snapshot, then verify each published item.

    This is the pipeline's automatic risk-verification stage (方案 A): each
    candidate's `risk_status` is set from real evidence at snapshot time
    instead of staying `pending` forever. The exchange catalog and exact-date
    suspension feed are fetched once and shared with all verifier workers;
    BaoStock remains the PE/HS-market primary and is skipped for 92-prefix BSE
    symbols. Single-symbol failures degrade to `unknown` and count as errors.
    """
    from src.modules.strategy.left_side.verification import summarize_risk_status, verify_candidate

    risk_by_symbol: dict[str, dict[str, Any]] = {}
    risk_errors = 0
    checked = 0
    if not results:
        return risk_by_symbol, risk_errors
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("榜单计算已取消")
    workers = max(1, int(PARAMETERS["risk_workers"]))
    security_status_by_symbol: dict[str, Any] = {}
    security_status_error = ""
    _update_snapshot(
        snapshot_id,
        phase="risk",
        message="获取沪深北交易所证券目录与指定日停复牌状态",
    )
    try:
        status_response = get_market_data().security_status_response(signal_date, market="CN")
        security_status_by_symbol = {
            str(item.symbol): item for item in (status_response.data or [])
        }
        if not status_response.ok or not security_status_by_symbol:
            security_status_error = status_response.error or "证券状态源未返回有效数据"
    except Exception as exc:
        security_status_error = f"{type(exc).__name__}: {exc}"
        logger.warning("左侧独立证券状态快照不可用 %s: %s", signal_date, security_status_error)
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("榜单计算已取消")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                verify_candidate,
                str(item.get("symbol") or ""),
                signal_date,
                float(item.get("pe_ttm") or 0),
                str(item.get("pe_source") or ""),
                security_status_record=security_status_by_symbol.get(str(item.get("symbol") or "")),
                security_status_error=security_status_error,
            ): item
            for item in results
        }
        for future in as_completed(futures):
            if cancel_event and cancel_event.is_set():
                for pending in futures:
                    pending.cancel()
                raise InterruptedError("榜单计算已取消")
            item = futures[future]
            symbol = str(item.get("symbol") or "")
            checked += 1
            try:
                outcome = future.result()
                patch = outcome.get("patch") or {}
                risk_by_symbol[symbol] = {
                    "risk_status": summarize_risk_status(patch),
                    "risk_checks": outcome.get("checks") or [],
                    "risk_checked_at": outcome.get("checked_at") or "",
                    "risk_source": outcome.get("source") or "",
                }
            except Exception as exc:
                risk_errors += 1
                logger.warning("左侧榜自动风险核验失败 %s: %s", symbol, exc)
                risk_by_symbol[symbol] = {
                    "risk_status": "unknown",
                    "risk_checks": [{"key": "provider", "status": "unavailable", "message": str(exc)[:200]}],
                    "risk_checked_at": "",
                    "risk_source": "",
                }
            if checked % 25 == 0 or checked == len(results):
                _update_snapshot(
                    snapshot_id,
                    risk_checked_count=checked,
                    risk_errors=risk_errors,
                    phase="risk",
                    message=f"自动风险核验 {checked}/{len(results)}",
                )
    return risk_by_symbol, risk_errors


def calculate_observation_metrics(
    bars: list[Any],
    pe_ttm: float,
    *,
    discard_signal_date: str = "",
    expected_signal_date: str = "",
    history_windows: tuple[int, ...] = (60, 250, 1000),
    drawdown_windows: tuple[int, ...] = (10, 30, 90),
    pe_max_exclusive: float = 30.0,
    low_weights: dict[str, float] | None = None,
) -> dict[str, Any] | None:
    """Calculate the documented 20/40/40 and drawdown metrics from valid bars."""
    weights = low_weights if low_weights is not None else PARAMETERS["low_weights"]
    by_date: dict[str, Any] = {}
    for bar in bars or []:
        close = _numeric(getattr(bar, "close", None))
        volume = _numeric(getattr(bar, "volume", None))
        day = str(getattr(bar, "date", "") or "")
        if day and close is not None and close > 0 and volume is not None and volume > 0:
            by_date[day] = bar
    series = [by_date[day] for day in sorted(by_date)]
    if discard_signal_date and series and str(series[-1].date) == discard_signal_date:
        series = series[:-1]
    if expected_signal_date and (not series or str(series[-1].date) != expected_signal_date):
        return None
    if not series:
        return None

    closes = [_numeric(getattr(bar, "close", None)) for bar in series]
    if not closes or any(close is None for close in closes):
        return None
    current = float(closes[-1])
    low_scores: dict[int, float | None] = {}
    for window in history_windows:
        if len(closes) >= window + 1:
            previous = closes[-window - 1:-1]
            low_scores[window] = 100.0 * sum(float(value) > current for value in previous) / window
        else:
            low_scores[window] = None

    drawdowns: dict[int, float | None] = {}
    for window in drawdown_windows:
        if len(closes) >= window:
            sample = [float(value) for value in closes[-window:]]
            peak = max(sample)
            drawdowns[window] = 100.0 * (1.0 - current / peak) if peak > 0 else None
        else:
            drawdowns[window] = None

    value_score = 100.0 * (pe_max_exclusive - pe_ttm) / pe_max_exclusive
    # 综合分固定由"当前 PE + 60 日低位 + 250 日低位"构成,权重键与 history_windows
    # 中的 60/250 两个窗口绑定;窗口被改掉时综合分自然为 None,不会悄悄换口径。
    low_60, low_250 = low_scores.get(60), low_scores.get(250)
    composite = (
        weights["pe"] * value_score + weights["low_60"] * low_60 + weights["low_250"] * low_250
        if low_60 is not None and low_250 is not None
        else None
    )
    result: dict[str, Any] = {
        "signal_date": str(series[-1].date),
        "signal_close": current,
        "signal_open": _numeric(getattr(series[-1], "open", None)),
        "signal_high": _numeric(getattr(series[-1], "high", None)),
        "signal_low": _numeric(getattr(series[-1], "low", None)),
        "pe_ttm": pe_ttm,
        "low_composite": composite,
        "sample_start": str(series[0].date),
        "sample_end": str(series[-1].date),
    }
    # 输出键随 PARAMETERS 的窗口走:改窗口必须同步改左榜列与迁移,否则写入会直接报错,
    # 而不是静默沿用旧口径。
    for window in history_windows:
        result[f"low_{window}"] = low_scores.get(window)
    for window in drawdown_windows:
        result[f"drawdown_{window}"] = drawdowns.get(window)
    return result


def _get_left_side_klines(collector: KlineCollector, symbol: str, days: int):
    """Tag daily-bar provider logs with the snapshot workflow that requested them."""
    with kline_source("left_side_ranking"):
        return collector.get_klines(symbol, days)


def get_latest_snapshot(db) -> LeftSideRankingSnapshot | None:
    return db.query(LeftSideRankingSnapshot).order_by(LeftSideRankingSnapshot.created_at.desc()).first()


def get_latest_completed_snapshot(db) -> LeftSideRankingSnapshot | None:
    return (
        db.query(LeftSideRankingSnapshot)
        .filter(LeftSideRankingSnapshot.status.in_(("succeeded", "partial")))
        .order_by(LeftSideRankingSnapshot.created_at.desc())
        .first()
    )


def _update_snapshot(snapshot_id: str, **changes: Any) -> None:
    db = SessionLocal()
    try:
        snapshot = db.get(LeftSideRankingSnapshot, snapshot_id)
        if not snapshot:
            return
        for key, value in changes.items():
            setattr(snapshot, key, value)
        if snapshot.status in {"queued", "running"}:
            snapshot.lease_expires_at = _now_utc_naive() + timedelta(minutes=_SNAPSHOT_LEASE_MINUTES)
        elif changes.get("status") in {"succeeded", "partial", "failed", "cancelled"}:
            snapshot.lease_expires_at = None
        snapshot.updated_at = _now_utc_naive()
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _collect_snapshot(snapshot_id: str, cancel_event: threading.Event | None = None) -> None:
    try:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("榜单计算已取消")
        _update_snapshot(snapshot_id, status="running", phase="universe", message="读取 A 股股票池")
        universe = [item for item in get_stock_list() if _is_cn_stock(item)]
        catalog = get_stock_list_metadata()
        catalog_age = catalog.get("age_seconds")
        catalog_stale = not bool(catalog.get("fresh"))
        catalog_observed = (
            datetime.fromtimestamp(catalog["generated_at"], timezone.utc)
            .replace(tzinfo=None)
            .isoformat()
            if catalog.get("generated_at") else ""
        )
        if not universe:
            raise RuntimeError("股票池为空，无法计算观察榜")
        provider = get_market_data()
        st_symbols, st_source, st_observed = _resolve_universe_st(provider, universe)
        candidates = [
            item
            for item in universe
            if str(item.get("symbol") or "") not in st_symbols
        ]
        _update_snapshot(
            snapshot_id,
            universe_total=len(universe),
            excluded_st_count=len(universe) - len(candidates),
            universe_observed_at=catalog_observed,
            universe_source=str(catalog.get("source") or "unknown"),
            universe_age_seconds=catalog_age,
            universe_stale=catalog_stale,
            universe_catalogs=catalog.get("catalogs") or {},
            universe_filter_source=st_source,
            universe_filter_observed_at=st_observed,
            coverage_status="unverified",
            phase="fundamentals",
            message="核对最新 TTM 市盈率",
        )

        fundamentals_by_symbol: dict[str, Any] = {}
        fundamentals_errors = 0
        batch_size = int(PARAMETERS["fundamentals_batch_size"])
        batches = [candidates[start:start + batch_size] for start in range(0, len(candidates), batch_size)]
        for index, batch in enumerate(batches, start=1):
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("榜单计算已取消")
            try:
                rows = provider.fundamentals([str(item["symbol"]) for item in batch], market="CN")
                for row in rows:
                    symbol = str(getattr(row, "symbol", "") or "")
                    if symbol:
                        fundamentals_by_symbol[symbol] = row
            except Exception as exc:
                fundamentals_errors += len(batch)
                logger.warning("左侧榜基本面批次失败 (%s/%s): %s", index, len(batches), exc)
            if index % 5 == 0 or index == len(batches):
                _update_snapshot(
                    snapshot_id,
                    fundamentals_checked=min(index * batch_size, len(candidates)),
                    fundamentals_errors=fundamentals_errors,
                    phase="fundamentals",
                    message=f"基本面批次 {index}/{len(batches)}",
                )

        eligible: list[dict[str, Any]] = []
        for item in candidates:
            fundamental = fundamentals_by_symbol.get(str(item.get("symbol") or ""))
            pe_ttm = _numeric(getattr(fundamental, "pe_ttm", None)) if fundamental else None
            pe_source = str(getattr(fundamental, "source", "") or "").lower() if fundamental else ""
            if (
                pe_ttm is not None
                and float(PARAMETERS["pe_min_exclusive"]) < pe_ttm < float(PARAMETERS["pe_max_exclusive"])
                and pe_source in PARAMETERS["pe_source_allowlist"]
            ):
                eligible.append({**item, "pe_ttm": pe_ttm, "pe_source": pe_source})
        _update_snapshot(
            snapshot_id,
            fundamentals_checked=len(candidates),
            fundamentals_errors=fundamentals_errors,
            pe_passed=len(eligible),
            phase="valuation",
            message="读取估值历史并计算 PE 分位",
        )

        from zoneinfo import ZoneInfo
        from src.platform.scheduling.trading_calendar import is_trading_day, market_status

        now_local = datetime.now(ZoneInfo("Asia/Shanghai"))
        today = now_local.date().isoformat()
        session_state = market_status(MarketCode.CN, now_local)
        expected_signal_date = today if session_state == "after_hours" and is_trading_day("CN", now_local.date()) else ""
        if not expected_signal_date:
            for day_offset in range(1, 16):
                candidate_day = now_local.date() - timedelta(days=day_offset)
                if is_trading_day("CN", candidate_day):
                    expected_signal_date = candidate_day.isoformat()
                    break
        if not expected_signal_date:
            raise RuntimeError("交易日历无法确认最近一个完整交易日，暂不发布观察榜")
        discard_today = today if expected_signal_date != today else ""
        (
            eligible,
            excluded_new_listing,
            excluded_delisted,
            excluded_inactive_catalog,
            listing_source,
        ) = _filter_new_listings(
            provider,
            eligible,
            expected_signal_date,
            int(PARAMETERS["min_listing_days"]),
        )
        _update_snapshot(
            snapshot_id,
            excluded_new_listing_count=excluded_new_listing,
            excluded_delisted_count=excluded_delisted,
            excluded_inactive_catalog_count=excluded_inactive_catalog,
            listing_filter_source=listing_source,
            pe_passed=len(eligible),
            phase="valuation",
            message=f"上市年限过滤：排除 {excluded_new_listing} 只",
        )

        valuation_start = (
            date.fromisoformat(expected_signal_date)
            - timedelta(days=365 * int(PARAMETERS["pe_percentile_window_years"]))
        ).isoformat()
        valuation_by_symbol: dict[str, dict[str, Any]] = {}
        valuation_checked = 0
        valuation_errors = 0
        valuation_batch_size = int(PARAMETERS["valuation_batch_size"])
        valuation_batches = [
            [str(item.get("symbol") or "") for item in eligible[offset:offset + valuation_batch_size]]
            for offset in range(0, len(eligible), valuation_batch_size)
        ]
        with ThreadPoolExecutor(max_workers=int(PARAMETERS["valuation_workers"])) as pool:
            futures = {
                pool.submit(
                    _query_pe_percentile_batch,
                    provider,
                    batch,
                    valuation_start,
                    expected_signal_date,
                    int(PARAMETERS["pe_percentile_window_years"]),
                    int(PARAMETERS["pe_percentile_min_samples"]),
                    int(PARAMETERS["pe_percentile_max_age_days"]),
                ): batch
                for batch in valuation_batches
            }
            for future in as_completed(futures):
                if cancel_event and cancel_event.is_set():
                    for pending in futures:
                        pending.cancel()
                    raise InterruptedError("榜单计算已取消")
                batch = futures[future]
                try:
                    valuation_by_symbol.update(future.result())
                except _BaoStockAccessBlocked:
                    for pending in futures:
                        pending.cancel()
                    raise
                except Exception as exc:
                    valuation_errors += len(batch)
                    logger.warning("左侧榜估值历史批次失败 (%s): %s", ",".join(batch), exc)
                    valuation_by_symbol.update({
                        symbol: calculate_pe_percentile([], expected_signal_date)
                        for symbol in batch
                    })
                valuation_checked += len(batch)
                if valuation_checked % 50 < len(batch) or valuation_checked == len(eligible):
                    _update_snapshot(
                        snapshot_id,
                        valuation_checked=valuation_checked,
                        valuation_errors=valuation_errors,
                        phase="valuation",
                        message=f"估值历史 {valuation_checked}/{len(eligible)}",
                    )

        valuation_eligible: list[dict[str, Any]] = []
        pe_percentile_passed = 0
        pe_percentile_missing = 0
        for item in eligible:
            result = valuation_by_symbol.get(
                str(item.get("symbol") or ""),
                calculate_pe_percentile([], expected_signal_date),
            )
            admission = pe_percentile_admission(
                result,
                max_percentile=float(PARAMETERS["pe_percentile_max"]),
            )
            if admission == "rejected":
                continue
            if admission == "passed":
                pe_percentile_passed += 1
            else:
                pe_percentile_missing += 1
            valuation_eligible.append({**item, **result})
        eligible = valuation_eligible

        _update_snapshot(
            snapshot_id,
            valuation_checked=valuation_checked,
            valuation_errors=valuation_errors,
            pe_percentile_passed=pe_percentile_passed,
            pe_percentile_missing=pe_percentile_missing,
            phase="history",
            message="获取复权日线并计算七榜",
        )
        collector = KlineCollector(MarketCode.CN)
        results: list[dict[str, Any]] = []
        history_errors = 0
        with ThreadPoolExecutor(max_workers=int(PARAMETERS["history_workers"])) as pool:
            futures = {
                pool.submit(_get_left_side_klines, collector, str(item["symbol"]), 1001): item
                for item in eligible
            }
            for index, future in enumerate(as_completed(futures), start=1):
                if cancel_event and cancel_event.is_set():
                    for pending in futures:
                        pending.cancel()
                    raise InterruptedError("榜单计算已取消")
                stock = futures[future]
                try:
                    bars = future.result()
                    metrics = calculate_observation_metrics(
                        bars,
                        float(stock["pe_ttm"]),
                        discard_signal_date=discard_today,
                        expected_signal_date=expected_signal_date,
                        history_windows=tuple(int(v) for v in PARAMETERS["history_windows"]),
                        drawdown_windows=tuple(int(v) for v in PARAMETERS["drawdown_windows"]),
                        pe_max_exclusive=float(PARAMETERS["pe_max_exclusive"]),
                        low_weights=PARAMETERS["low_weights"],
                    )
                    if metrics is not None:
                        results.append({
                            **metrics,
                            "symbol": str(stock["symbol"]),
                            "name": str(stock.get("name") or ""),
                            "risk_status": "pending",
                            "admission_status": "observation_only",
                            "pe_observed_at": _timestamp_text(
                                getattr(fundamentals_by_symbol.get(str(stock["symbol"])), "timestamp", None)
                            ),
                            "pe_source": str(getattr(fundamentals_by_symbol.get(str(stock["symbol"])), "source", "") or ""),
                            "pe_percentile": stock.get("pe_percentile"),
                            "pe_percentile_window": stock.get("pe_percentile_window"),
                            "pe_percentile_samples": stock.get("pe_percentile_samples"),
                            "pe_percentile_status": stock.get("pe_percentile_status") or "unavailable",
                            "pe_history_start": stock.get("pe_history_start") or "",
                            "pe_history_observed_at": stock.get("pe_history_observed_at") or "",
                            "pe_history_value": stock.get("pe_history_value"),
                            "pe_history_source": stock.get("pe_history_source") or "",
                            "data_source": "PanWatch marketdata fundamentals, PE valuation history and adjusted daily bars",
                        })
                    else:
                        history_errors += 1
                        valid_dates = sorted({
                            str(getattr(bar, "date", "") or "")
                            for bar in bars or []
                            if _numeric(getattr(bar, "close", None)) is not None
                            and float(getattr(bar, "close", 0) or 0) > 0
                            and _numeric(getattr(bar, "volume", None)) is not None
                            and float(getattr(bar, "volume", 0) or 0) > 0
                        })
                        reason = "empty_bars" if not bars else (
                            f"latest_bar={valid_dates[-1]}" if valid_dates else "no_valid_bars"
                        )
                        logger.warning(
                            "左侧榜日线缺失 %s expected=%s reason=%s",
                            stock.get("symbol"), expected_signal_date, reason,
                        )
                except Exception as exc:
                    history_errors += 1
                    logger.warning("左侧榜日线失败 %s: %s", stock.get("symbol"), exc)
                if index % 100 == 0 or index == len(eligible):
                    _update_snapshot(
                        snapshot_id,
                        history_checked=index,
                        history_passed=len(results),
                        history_errors=history_errors,
                        phase="history",
                        message=f"日线处理 {index}/{len(eligible)}",
                    )

        if not results:
            raise RuntimeError("未取得可计算的复权日线，未发布空白榜单")

        signal_dates = sorted({item["signal_date"] for item in results})
        signal_date = signal_dates[-1] if signal_dates else ""

        _update_snapshot(
            snapshot_id,
            phase="risk",
            message="自动核验独立 PE 与证券状态",
        )
        risk_by_symbol, risk_errors = _collect_risk_verification(
            results,
            signal_date,
            snapshot_id=snapshot_id,
            cancel_event=cancel_event,
        )

        _update_snapshot(
            snapshot_id,
            phase="consensus",
            message="读取机构一致预期并计算 Forward PE",
        )
        consensus_by_symbol, consensus_errors = _collect_consensus(
            provider,
            results,
            signal_date,
            snapshot_id=snapshot_id,
            cancel_event=cancel_event,
        )

        db = SessionLocal()
        try:
            snapshot = db.get(LeftSideRankingSnapshot, snapshot_id)
            if not snapshot:
                raise RuntimeError("观察榜任务记录已丢失")
            if cancel_event and cancel_event.is_set() or snapshot.status == "cancelled":
                raise InterruptedError("榜单计算已取消")
            db.add_all([
                LeftSideRankingItem(
                    snapshot_id=snapshot_id,
                    **{
                        **item,
                        **consensus_by_symbol.get(str(item.get("symbol") or ""), {}),
                        **risk_by_symbol.get(str(item.get("symbol") or ""), {}),
                    },
                )
                for item in results
            ])
            snapshot.signal_date = signal_date
            snapshot.history_checked = len(eligible)
            snapshot.history_passed = len(results)
            snapshot.history_errors = history_errors
            snapshot.risk_checked_count = len(results)
            snapshot.risk_errors = risk_errors
            snapshot.risk_verified_count = sum(
                1 for item in results
                if risk_by_symbol.get(str(item.get("symbol") or ""), {}).get("risk_status") == "verified"
            )
            snapshot.risk_pending_count = sum(
                1 for item in results
                if risk_by_symbol.get(str(item.get("symbol") or ""), {}).get("risk_status") != "verified"
            )
            snapshot.valuation_checked = valuation_checked
            snapshot.valuation_errors = valuation_errors
            snapshot.pe_percentile_passed = pe_percentile_passed
            snapshot.pe_percentile_missing = pe_percentile_missing
            snapshot.consensus_checked = len(results)
            snapshot.consensus_errors = consensus_errors
            valuation_sources = sorted({
                str(result.get("pe_history_source") or "")
                for result in valuation_by_symbol.values()
                if result.get("pe_history_source")
            })
            snapshot.valuation_coverage = {
                "source": valuation_sources[0] if len(valuation_sources) == 1 else "mixed",
                "sources": valuation_sources,
                "window_years": int(PARAMETERS["pe_percentile_window_years"]),
                "max_percentile": float(PARAMETERS["pe_percentile_max"]),
                "min_samples": int(PARAMETERS["pe_percentile_min_samples"]),
                "checked": valuation_checked,
                "errors": valuation_errors,
                "passed": pe_percentile_passed,
                "missing": pe_percentile_missing,
                "rejected": max(0, valuation_checked - pe_percentile_passed - pe_percentile_missing),
            }
            partial = (
                catalog_stale
                or not catalog.get("cn_catalogs_available")
                or not catalog.get("catalog_coverage_verified")
                or fundamentals_errors > 0
                or valuation_errors > 0
                or pe_percentile_missing > 0
                or consensus_errors > 0
                or history_errors > 0
                or risk_errors > 0
                or len(results) < len(eligible)
            )
            snapshot.status = "partial" if partial else "succeeded"
            snapshot.phase = "published"
            snapshot.coverage_status = "unverified"
            snapshot.message = (
                f"观察榜已发布；PE 分位有效 {pe_percentile_passed}/{valuation_checked}，"
                f"缺失 {pe_percentile_missing}；日线可计算 {len(results)}/{len(eligible)}，"
                f"未通过 {len(eligible) - len(results)}；风险核验通过 {snapshot.risk_verified_count}/{len(results)}，"
                f"失败 {risk_errors}；股票池覆盖仍待核验"
            )
            snapshot.lease_expires_at = None
            snapshot.finished_at = _now_utc_naive()
            snapshot.updated_at = snapshot.finished_at
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except Exception as exc:
        logger.exception("左侧策略观察榜计算失败: %s", exc)
        try:
            if isinstance(exc, InterruptedError):
                _update_snapshot(
                    snapshot_id,
                    status="cancelled",
                    phase="cancelled",
                    message="榜单计算已取消",
                    error_message="用户取消任务",
                    finished_at=_now_utc_naive(),
                )
                return
            _update_snapshot(
                snapshot_id,
                status="failed",
                phase="failed",
                message="观察榜计算失败",
                error_message=str(exc)[:1000],
                finished_at=_now_utc_naive(),
            )
        except Exception:
            logger.exception("无法保存左侧观察榜失败状态")
    finally:
        _CANCEL_EVENTS.pop(snapshot_id, None)


def start_snapshot(*, trigger_source: str = "manual") -> dict[str, Any]:
    global _WORKER
    with _REFRESH_LOCK:
        db = SessionLocal()
        try:
            current = get_latest_snapshot(db)
            if current and current.status in {"queued", "running"}:
                if current.lease_expires_at and current.lease_expires_at > _now_utc_naive():
                    return {"snapshot_id": current.id, "status": current.status, "reused": True}
                current.status = "failed"
                current.phase = "failed"
                current.message = "上次任务中断或超时，允许重新发起"
                current.error_message = current.error_message or "任务没有活动中的本地工作线程，或超过20分钟未更新进度"
                current.finished_at = _now_utc_naive()
                db.commit()

            snapshot_id = str(uuid.uuid4())
            parameters = dict(PARAMETERS)
            if trigger_source and trigger_source != "manual":
                parameters["trigger_source"] = trigger_source
            snapshot = LeftSideRankingSnapshot(
                id=snapshot_id,
                status="queued",
                phase="queued",
                message="等待后台计算",
                parameters=parameters,
                created_at=_now_utc_naive(),
                updated_at=_now_utc_naive(),
                lease_expires_at=_now_utc_naive() + timedelta(minutes=_SNAPSHOT_LEASE_MINUTES),
            )
            db.add(snapshot)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                active = db.query(LeftSideRankingSnapshot).filter(
                    LeftSideRankingSnapshot.status.in_(("queued", "running"))
                ).order_by(LeftSideRankingSnapshot.created_at.desc()).first()
                if active:
                    return {"snapshot_id": active.id, "status": active.status, "reused": True}
                raise
        finally:
            db.close()

        _WORKER = threading.Thread(
            target=_collect_snapshot,
            args=(snapshot_id, _CANCEL_EVENTS.setdefault(snapshot_id, threading.Event())),
            daemon=True,
            name="left-side-ranking-snapshot",
        )
        _WORKER.start()
        return {"snapshot_id": snapshot_id, "status": "queued", "reused": False}


def cancel_snapshot(snapshot_id: str) -> dict[str, Any]:
    db = SessionLocal()
    try:
        snapshot = db.get(LeftSideRankingSnapshot, snapshot_id)
        if not snapshot:
            raise ValueError("榜单任务不存在")
        if snapshot.status not in {"queued", "running"}:
            return {"snapshot_id": snapshot_id, "status": snapshot.status, "cancelled": False}
        cancel_event = _CANCEL_EVENTS.get(snapshot_id)
        if not cancel_event:
            raise ValueError("当前进程无法控制该任务，请等待租约结束或重试")
        cancel_event.set()
        snapshot.message = "已请求停止；正在等待当前行情请求结束"
        snapshot.updated_at = _now_utc_naive()
        db.commit()
        return {"snapshot_id": snapshot_id, "status": snapshot.status, "cancelled": True, "cancellation_requested": True}
    finally:
        db.close()


def recover_interrupted_snapshots() -> None:
    """Mark persisted local-thread work as interrupted after an application restart."""
    db = SessionLocal()
    try:
        active = db.query(LeftSideRankingSnapshot).filter(
            LeftSideRankingSnapshot.status.in_(("queued", "running"))
        ).all()
        if not active:
            return
        now = _now_utc_naive()
        for snapshot in active:
            snapshot.status = "failed"
            snapshot.phase = "failed"
            snapshot.message = "应用重启后发现本地任务未完成，已结束并可重新刷新"
            snapshot.error_message = "本地后台任务不能跨进程恢复；重启时已将旧租约对应任务标记中断"
            snapshot.finished_at = now
            snapshot.updated_at = now
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("恢复左侧策略中断任务失败")
    finally:
        db.close()


def serialize_snapshot(snapshot: LeftSideRankingSnapshot | None) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    return {
        "snapshot_id": snapshot.id,
        "status": snapshot.status,
        "phase": snapshot.phase,
        "message": snapshot.message or "",
        "signal_date": snapshot.signal_date or "",
        "universe_total": snapshot.universe_total or 0,
        "excluded_st_count": snapshot.excluded_st_count or 0,
        "excluded_new_listing_count": snapshot.excluded_new_listing_count or 0,
        "excluded_delisted_count": snapshot.excluded_delisted_count or 0,
        "excluded_inactive_catalog_count": snapshot.excluded_inactive_catalog_count or 0,
        "universe_filter_source": snapshot.universe_filter_source or "",
        "universe_filter_observed_at": snapshot.universe_filter_observed_at or "",
        "listing_filter_source": snapshot.listing_filter_source or "",
        "min_listing_days": int((snapshot.parameters or {}).get("min_listing_days") or 0),
        "fundamentals_checked": snapshot.fundamentals_checked or 0,
        "fundamentals_errors": snapshot.fundamentals_errors or 0,
        "pe_passed": snapshot.pe_passed or 0,
        "valuation_checked": snapshot.valuation_checked or 0,
        "valuation_errors": snapshot.valuation_errors or 0,
        "pe_percentile_passed": snapshot.pe_percentile_passed or 0,
        "pe_percentile_missing": snapshot.pe_percentile_missing or 0,
        "valuation_coverage": snapshot.valuation_coverage or {},
        "consensus_checked": snapshot.consensus_checked or 0,
        "consensus_errors": snapshot.consensus_errors or 0,
        "history_checked": snapshot.history_checked or 0,
        "history_passed": snapshot.history_passed or 0,
        "history_errors": snapshot.history_errors or 0,
        "risk_pending_count": snapshot.risk_pending_count or 0,
        "risk_checked_count": snapshot.risk_checked_count or 0,
        "risk_verified_count": snapshot.risk_verified_count or 0,
        "risk_errors": snapshot.risk_errors or 0,
        "universe_observed_at": snapshot.universe_observed_at or "",
        "universe_source": snapshot.universe_source or "",
        "universe_age_seconds": snapshot.universe_age_seconds,
        "universe_stale": bool(snapshot.universe_stale),
        "universe_catalogs": snapshot.universe_catalogs or {},
        "coverage_status": snapshot.coverage_status or "unverified",
        "coverage_expected_total": snapshot.coverage_expected_total,
        "coverage_source": snapshot.coverage_source or "",
        "coverage_evidence_url": snapshot.coverage_evidence_url or "",
        "coverage_evidence": snapshot.coverage_evidence or "",
        "coverage_as_of": snapshot.coverage_as_of or "",
        "coverage_checked_at": snapshot.coverage_checked_at or "",
        "coverage_checked_by": snapshot.coverage_checked_by or "",
        "lease_expires_at": snapshot.lease_expires_at.isoformat() if snapshot.lease_expires_at else "",
        "error_message": snapshot.error_message or "",
        "parameters": snapshot.parameters or PARAMETERS,
        "created_at": snapshot.created_at.isoformat() if snapshot.created_at else "",
        "updated_at": snapshot.updated_at.isoformat() if snapshot.updated_at else "",
        "finished_at": snapshot.finished_at.isoformat() if snapshot.finished_at else "",
    }
