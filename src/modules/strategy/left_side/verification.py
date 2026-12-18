"""Bounded, independent PE and securities checks. Results are unsaved drafts."""
from __future__ import annotations

import importlib
import json
import logging
import math
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)
SOURCE = "BaoStock"
FALLBACK_SOURCE = "Eastmoney"
EVIDENCE_URL = "https://github.com/zxygithub/baostock/blob/master/docs/pythonAPI.md"
FALLBACK_EVIDENCE_URL = "https://data.eastmoney.com/gzfx/detail/{code}.html"


def _rows(response: Any) -> list[dict[str, str]]:
    def _raise_provider_error() -> None:
        from marketdata.vendors.baostock_valuation import BaostockBlockedError

        code = str(getattr(response, "error_code", ""))
        message = str(getattr(response, "error_msg", ""))
        if code == "10001011" or "黑名单用户" in message:
            raise BaostockBlockedError(
                f"BaoStock verification query blocked (error_code={code}): {message}",
                newly_blocked=True,
            )
        raise RuntimeError("provider_query_failed")

    if response.error_code != "0":
        _raise_provider_error()
    rows = []
    while response.next():
        rows.append(dict(zip(response.fields, response.get_row_data())))
    if response.error_code != "0":
        _raise_provider_error()
    return rows


def _query_provider(bs: Any, code: str, signal_date: str, today: str) -> dict[str, Any]:
    # Injected providers (tests) use a plain login/logout cycle; the real client
    # must go through the shared session so host-wide lock and block circuit apply.
    from marketdata.vendors.baostock_valuation import baostock_session
    from src.platform.marketdata.marketdata_client import get_baostock_lock_config
    from marketdata.vendors.baostock_valuation import BaostockBlockedError

    if getattr(bs, "__panwatch_injected__", False):
        if bs.login().error_code != "0":
            raise RuntimeError("provider_login_failed")
        try:
            return _run_provider_queries(bs, code, signal_date, today)
        finally:
            bs.logout()

    config = get_baostock_lock_config()
    with baostock_session(bs, config):
        return _run_provider_queries(bs, code, signal_date, today, config)


def _run_provider_queries(
    bs: Any,
    code: str,
    signal_date: str,
    today: str,
    config: dict | None = None,
) -> dict[str, Any]:
    from marketdata.vendors.baostock_valuation import BaostockBlockedError, consume_baostock_request

    result: dict[str, Any] = {}
    queries = {
        "signal": lambda: bs.query_history_k_data_plus(code, "date,code,peTTM,isST,tradestatus", start_date=signal_date, end_date=signal_date, frequency="d", adjustflag="3"),
        "calendar": lambda: bs.query_trade_dates(start_date=(date.fromisoformat(today) - timedelta(days=15)).isoformat(), end_date=today),
        "basic": lambda: bs.query_stock_basic(code=code),
    }
    for key, query in queries.items():
        try:
            if config is not None:
                consume_baostock_request(config)
            result[key] = _rows(query())
        except BaostockBlockedError:
            raise
        except Exception:
            result[key] = []
            result[key + "_error"] = "query_failed"
    trading_days = [r.get("calendar_date", "") for r in result["calendar"] if r.get("is_trading_day") == "1" and r.get("calendar_date", "") <= today]
    expected = max(trading_days, default="")
    result["expected_date"] = expected
    result["current"] = []
    if expected:
        try:
            if config is not None:
                consume_baostock_request(config)
            result["current"] = _rows(bs.query_history_k_data_plus(code, "date,code,isST,tradestatus", start_date=expected, end_date=expected, frequency="d", adjustflag="3"))
        except BaostockBlockedError:
            raise
        except Exception:
            result["current_error"] = "query_failed"
    return result


def _query_isolated(code: str, signal: str, today: str) -> dict[str, Any]:
    # BaoStock maintains a process-global session; a short-lived process isolates
    # it from financial cross-checks and bounds socket hangs without global settings.
    completed = subprocess.run(
        [sys.executable, "-m", __name__], input=json.dumps([code, signal, today]),
        text=True, capture_output=True, timeout=45, check=True,
    )
    marker = "PANWATCH_VERIFICATION="
    payload = next(line[len(marker):] for line in reversed(completed.stdout.splitlines()) if line.startswith(marker))
    return json.loads(payload)


def _fallback_pe_value(symbol: str, signal_date: str) -> dict[str, Any]:
    """Return {"pe": float|None, "source": str} from the Eastmoney valuation chain.

    Fallback for when BaoStock is blocked: the valuation-history engine already
    falls back to Eastmoney, which publishes same-day PE_TTM independent of the
    Tencent fundamentals source the ranking uses. It carries no ST/delist/
    suspension state, so this confirms only the PE gate; the security half
    stays `unknown` until BaoStock recovers or a human verifies it.
    """
    from src.platform.marketdata.marketdata_client import get_market_data

    provider = get_market_data()
    response = provider.valuation_history_response(
        symbol, market="CN", start_date=signal_date, end_date=signal_date,
    )
    for point in response.data or []:
        if str(getattr(point, "date", "")) == signal_date:
            pe = getattr(point, "pe_ttm", None)
            return {
                "pe": float(pe) if pe is not None and math.isfinite(float(pe)) else None,
                "source": str(getattr(point, "source", "") or response.vendor or ""),
            }
    return {"pe": None, "source": ""}


def _status_value(record: Any, key: str, default: str = "") -> str:
    value = record.get(key, default) if isinstance(record, dict) else getattr(record, key, default)
    return str(value or default)


def _merge_independent_status(current: str, independent: str, *, trading: bool = False) -> str:
    """Prefer known evidence and fail conservatively when independent sources disagree."""
    if independent in {"", "unknown"}:
        return current
    if current in {"", "unknown"} or current == independent:
        return independent
    if trading:
        # The persisted trading-status enum has no conflict value; suspension is the
        # conservative result when BaoStock and the independent source disagree.
        return "suspended"
    return "conflict"


def _apply_security_status_snapshot(
    code: str,
    signal_date: str,
    result: dict[str, Any],
    patch: dict[str, Any],
    record: Any = None,
    error: str = "",
) -> dict[str, Any]:
    """Merge one row from the once-per-snapshot independent status feed."""
    before_security = patch.get("security_status", "unknown")
    before_trading = patch.get("security_trading_status", "unknown")
    info = {
        "record": None,
        "error": error,
        "security_before": before_security,
        "trading_before": before_trading,
        "security_source": "",
        "trading_source": "",
        "observed_at": "",
        "trade_date": signal_date,
        "halt_reason": "",
        "halt_period": "",
    }
    if record is None:
        if error:
            note = f"独立证券状态源不可用：{error[:220]}"
        else:
            note = "该代码未出现在当前交易所目录；目录缺席不作为退市证据。"
        prior = patch.get("security_evidence") or ""
        patch["security_evidence"] = json.dumps(
            {"previous_evidence": prior, "independent_status": note, "trade_date": signal_date},
            ensure_ascii=False,
        )
        if before_security == "unknown" and before_trading == "unknown":
            patch["security_source"] = ""
            patch["security_evidence_url"] = ""
        return info

    security = _status_value(record, "security_status", "unknown")
    trading = _status_value(record, "trading_status", "unknown")
    info.update({
        "record": record,
        "security_source": _status_value(record, "security_source"),
        "trading_source": _status_value(record, "trading_source"),
        "observed_at": _status_value(record, "observed_at"),
        "trade_date": _status_value(record, "trade_date", signal_date) or signal_date,
        "halt_reason": _status_value(record, "halt_reason"),
        "halt_period": _status_value(record, "halt_period"),
        "error": _status_value(record, "trading_error") or error,
    })
    patch["security_status"] = _merge_independent_status(before_security, security)
    patch["security_trading_status"] = _merge_independent_status(before_trading, trading, trading=True)
    sources = []
    if before_security != "unknown" or before_trading != "unknown":
        sources.append(SOURCE)
    for source in (info["security_source"], info["trading_source"]):
        if source and source not in sources:
            sources.append(source)
    patch["security_source"] = " + ".join(sources)
    patch["security_version"] = (
        "baostock-daily-v1+exchange-status-v1" if SOURCE in sources else "exchange-status-v1"
    )
    patch["security_effective_at"] = info["trade_date"]
    if _status_value(record, "security_evidence_url"):
        patch["security_evidence_url"] = _status_value(record, "security_evidence_url")
    prior = patch.get("security_evidence") or ""
    independent_evidence = {
        "symbol": code,
        "name": _status_value(record, "name"),
        "security_status": security,
        "trading_status": trading,
        "trade_date": info["trade_date"],
        "observed_at": info["observed_at"],
        "security_source": info["security_source"],
        "trading_source": info["trading_source"],
        "security_evidence_url": _status_value(record, "security_evidence_url"),
        "trading_evidence_url": _status_value(record, "trading_evidence_url"),
        "halt_reason": info["halt_reason"],
        "halt_period": info["halt_period"],
        "trading_error": info["error"],
        "disagreement": (
            {"baostock_security": before_security, "independent_security": security}
            if before_security not in {"unknown", security} else None
        ),
        "trading_disagreement": (
            {"baostock_trading": before_trading, "independent_trading": trading}
            if before_trading not in {"unknown", trading} else None
        ),
    }
    patch["security_evidence"] = json.dumps(
        {"previous_evidence": prior, "independent_status": independent_evidence},
        ensure_ascii=False,
    )
    source_labels = [label for label in (info["security_source"], info["trading_source"]) if label]
    for source in source_labels:
        if source and source not in str(result.get("source") or ""):
            result["source"] = f"{result.get('source') or ''} + {source}".strip(" +")
    return info


def _append_security_status_checks(
    checks: list[dict[str, str]], patch: dict[str, Any], info: dict[str, Any]
) -> None:
    record = info.get("record")
    security = patch.get("security_status", "unknown")
    trading = patch.get("security_trading_status", "unknown")
    source_security = _status_value(record, "security_status", "unknown") if record is not None else "unknown"
    source_trading = _status_value(record, "trading_status", "unknown") if record is not None else "unknown"
    trade_date = info.get("trade_date") or "未知"
    observed_at = info.get("observed_at") or "未知"
    security_source = info.get("security_source") or "交易所目录"
    trading_source = info.get("trading_source") or "停复牌源"

    security_message = (
        f"{security_source}观测于 {observed_at}，源状态：{source_security}；最终采用状态：{security}。"
        if record is not None else ""
    )
    trading_message = (
        f"{trading_source}按信号日 {trade_date} 查询，源状态：{source_trading}；最终采用状态：{trading}。"
        if record is not None else ""
    )
    if not record and info.get("error"):
        reason = f"独立证券状态源不可用：{info['error']}。"
    elif not record:
        reason = "该代码未出现在当前交易所目录；不能据此认定退市。"
    else:
        reason = ""
    if not record and security != "unknown":
        security_message = f"{SOURCE}核验状态：{security}。{reason}"
    if not record and trading != "unknown":
        trading_message = f"{SOURCE}核验交易状态：{trading}。{reason}"
    if security == "unknown":
        security_reason = reason or "独立交易所目录未能确认证券状态。"
        security_message = (security_message + " " if security_message else "") + security_reason
    if trading == "unknown":
        trading_error = _status_value(record, "trading_error") if record is not None else ""
        trading_message = (trading_message + " " if trading_message else "") + (
            f"停复牌状态未能确认：{trading_error}"
            if trading_error else reason or "指定日期停复牌状态未能确认。"
        )
    elif (
        record is not None
        and source_trading == "unknown"
        and info.get("trading_before") == "unknown"
    ):
        source_error = info.get("error") or "独立停复牌源未提供确定状态"
        trading_message += f" {source_error}。"
    if security == "conflict":
        security_message += " BaoStock 与独立目录不一致，按风险冲突处理。"
    if record is not None and source_security == "unknown" and info.get("security_before") != "unknown":
        security_message += f" 独立目录未提供状态，沿用 BaoStock 核验值 {info['security_before']}。"
    elif record is not None and info.get("security_before") not in {"unknown", security}:
        security_message += f" 原 BaoStock 状态为 {info['security_before']}。"
    if record is not None and source_trading == "unknown" and info.get("trading_before") != "unknown":
        trading_message += f" 独立停复牌源未提供状态，沿用 BaoStock 核验值 {info['trading_before']}。"
    elif record is not None and info.get("trading_before") not in {"unknown", trading}:
        trading_message += f" 原 BaoStock 状态为 {info['trading_before']}，按停牌风险保守处理。"
    halt_reason = info.get("halt_reason")
    if halt_reason:
        trading_message += f" 停牌原因：{halt_reason}。"
    checks.append({
        "key": "security",
        "status": "verified" if security == "normal" else (security if security != "unknown" else "unavailable"),
        "message": security_message,
    })
    checks.append({
        "key": "trading",
        "status": "verified" if trading == "trading" else (trading if trading != "unknown" else "unavailable"),
        "message": trading_message,
    })


def _verify_with_fallback(
    code: str,
    symbol: str,
    signal_date: str,
    observed_pe: float,
    observed_source: str,
    now: datetime,
    result: dict[str, Any],
    checks: list[dict[str, str]],
    patch: dict[str, Any],
    security_status_record: Any = None,
    security_status_error: str = "",
) -> dict[str, Any]:
    """BaoStock 不可用时用东财核对 PE，并合并独立证券状态快照。

    东财估值历史不提供证券状态；状态只来自独立交易所目录和指定日停复牌源。
    若独立状态源缺失，证券状态仍保持 unknown。
    """
    result["source"] = ""
    result["evidence_url"] = FALLBACK_EVIDENCE_URL.format(code=code)
    patch["pe_evidence_url"] = FALLBACK_EVIDENCE_URL.format(code=code)
    patch["security_source"] = ""
    patch["security_evidence_url"] = ""
    patch["security_version"] = "exchange-status-v1"
    patch["security_evidence"] = "BaoStock 不可用，PE 由东财单独核对；证券状态由独立状态快照核验。"
    try:
        outcome = _fallback_pe_value(symbol, signal_date)
    except Exception:
        logger.warning("Eastmoney PE fallback failed for %s", code, exc_info=True)
        outcome = {"pe": None, "source": ""}
    if outcome["pe"] is None:
        result["source"] = "PE unavailable"
        patch["pe_source"] = ""
        status_info = _apply_security_status_snapshot(
            code, signal_date, result, patch,
            record=security_status_record,
            error=security_status_error,
        )
        reason = "自动核验数据源不可用（BaoStock 与东财兜底均失败）；本次未核验成功，可重试或补充人工证据。"
        checks.append({"key": "provider", "status": "unavailable", "message": reason})
        patch["pe_evidence"] = reason
        _append_security_status_checks(checks, patch, status_info)
        return result
    result["source"] = f"{FALLBACK_SOURCE} (PE)"
    patch["pe_source"] = outcome["source"] or FALLBACK_SOURCE
    status_info = _apply_security_status_snapshot(
        code, signal_date, result, patch,
        record=security_status_record,
        error=security_status_error,
    )
    patch["pe_verified_value"] = outcome["pe"]
    patch["pe_evidence"] = json.dumps({
        "provider": FALLBACK_SOURCE,
        "code": code,
        "signal_date": signal_date,
        "pe_ttm": outcome["pe"],
        "vendor": outcome["source"],
        "fetched_at": now.isoformat(timespec="seconds"),
        "scope": "仅独立核对 PE_TTM；证券状态来自单独状态快照",
    }, ensure_ascii=False)
    from src.modules.strategy.left_side.workflows import pe_confirmation_errors
    patch["pe_status"] = "verified"
    item = SimpleNamespace(pe_ttm=observed_pe, pe_source=observed_source)
    errors = pe_confirmation_errors(item, SimpleNamespace(**patch), signal_date)
    if "baostock" in re.sub(r"[^a-z]", "", observed_source.lower()):
        errors.append("榜单与核验来源均为 BaoStock，不满足独立来源要求")
    patch["pe_status"] = "conflict" if errors else "verified"
    checks.append({"key": "pe", "status": patch["pe_status"], "message": "；".join(errors) if errors else "东财兜底：同一信号日独立 PE_TTM 核验通过，满足 0 < PE < 30 且与榜单偏差在允许范围内。"})
    _append_security_status_checks(checks, patch, status_info)
    return result


def verify_candidate(
    symbol: str,
    signal_date: str,
    observed_pe: float,
    observed_source: str,
    *,
    today: date | None = None,
    provider: Any = None,
    security_status_record: Any = None,
    security_status_error: str = "",
) -> dict[str, Any]:
    from src.modules.strategy.left_side.workflows import pe_confirmation_errors

    code = re.sub(r"\D", "", symbol)
    if len(code) != 6:
        raise ValueError("股票代码格式无效")
    signal = date.fromisoformat(signal_date)
    now = datetime.now(timezone.utc)
    today = today or now.astimezone(ZoneInfo("Asia/Shanghai")).date()
    if signal > today:
        raise ValueError("信号日期不能晚于当前日期")
    patch: dict[str, Any] = {
        "pe_status": "unknown", "pe_verified_value": None, "pe_checked_at": signal_date,
        "pe_source": SOURCE, "pe_evidence_url": EVIDENCE_URL, "pe_evidence": "",
        "security_status": "unknown", "security_trading_status": "unknown",
        "security_checked_at": today.isoformat(), "security_valid_until": today.isoformat(),
        "security_effective_at": "", "security_version": "baostock-daily-v1",
        "security_source": SOURCE, "security_evidence_url": EVIDENCE_URL, "security_evidence": "",
    }
    checks: list[dict[str, str]] = []
    result = {"symbol": code, "signal_date": signal_date, "checked_at": now.isoformat(timespec="seconds"), "source": SOURCE, "evidence_url": EVIDENCE_URL, "patch": patch, "checks": checks}
    if not code.startswith(("0", "3", "6")):
        reason = "BaoStock 不覆盖该证券代码段，已跳过 BaoStock 查询并使用独立状态源及 PE 兜底。"
        checks.append({"key": "provider", "status": "unavailable", "message": reason})
        return _verify_with_fallback(
            code, symbol, signal_date, observed_pe, observed_source, now, result, checks, patch,
            security_status_record=security_status_record,
            security_status_error=security_status_error,
        )
    market_code = ("sh." if code.startswith("6") else "sz.") + code
    try:
        raw = _query_provider(provider, market_code, signal_date, today.isoformat()) if provider is not None else _query_isolated(market_code, signal_date, today.isoformat())
    except Exception:
        logger.warning("Independent candidate verification unavailable for %s; trying Eastmoney PE fallback", code, exc_info=True)
        return _verify_with_fallback(
            code, symbol, signal_date, observed_pe, observed_source, now, result, checks, patch,
            security_status_record=security_status_record,
            security_status_error=security_status_error,
        )

    row = next((r for r in raw.get("signal", []) if r.get("code") == market_code and r.get("date") == signal_date), None)
    if row:
        try:
            value = float(row.get("peTTM", ""))
            patch["pe_verified_value"] = value if math.isfinite(value) else None
        except (ValueError, TypeError):
            pass
        patch["pe_evidence"] = json.dumps({"provider": SOURCE, "code": market_code, "signal_row": row, "fetched_at": result["checked_at"]}, ensure_ascii=False)
        patch["pe_status"] = "verified"
        item = SimpleNamespace(pe_ttm=observed_pe, pe_source=observed_source)
        errors = pe_confirmation_errors(item, SimpleNamespace(**patch), signal_date)
        # Provider identity is compared by family, not just a display label.
        if "baostock" in re.sub(r"[^a-z]", "", observed_source.lower()):
            errors.append("榜单与核验来源均为 BaoStock，不满足独立来源要求")
        if errors:
            patch["pe_status"] = "conflict" if patch["pe_verified_value"] is not None else "unknown"
        checks.append({"key": "pe", "status": patch["pe_status"], "message": "；".join(errors) if errors else "同一信号日独立 PE_TTM 核验通过，满足 0 < PE < 30 且与榜单偏差在允许范围内。"})
    else:
        patch["pe_evidence"] = f"BaoStock 未返回 {market_code} 在 {signal_date} 的精确日期数据；未使用其他日期替代。"
        checks.append({"key": "pe", "status": "unavailable", "message": patch["pe_evidence"]})

    expected = raw.get("expected_date", "")
    basic = next((r for r in raw.get("basic", []) if r.get("code") == market_code), None)
    current = next((r for r in raw.get("current", []) if r.get("code") == market_code and r.get("date") == expected), None)
    patch["security_effective_at"] = expected
    evidence = {"provider": SOURCE, "code": market_code, "expected_session": expected, "basic": basic, "daily": current, "fetched_at": result["checked_at"], "scope": "上市/退市状态、ST标志及日线停牌状态；不覆盖日内临停和重大事件"}
    patch["security_evidence"] = json.dumps(evidence, ensure_ascii=False)
    fresh = bool(expected and timedelta(0) <= today - date.fromisoformat(expected) <= timedelta(days=4))
    name = re.sub(r"\s+", "", str((basic or {}).get("code_name", ""))).upper().replace("＊", "*").replace("ＳＴ", "ST")
    if basic and basic.get("status") == "0":
        patch["security_status"] = "delisted"
    elif "退" in name:
        patch["security_status"] = "delisting"
    elif re.match(r"^(?:S)?\*?ST", name) or (current and current.get("isST") == "1"):
        patch["security_status"] = "st"
    elif basic and basic.get("type") == "1" and basic.get("status") == "1" and not basic.get("outDate") and current and current.get("isST") == "0" and fresh:
        patch["security_status"] = "normal"
    if current and fresh and patch["security_status"] not in {"delisted", "delisting"}:
        patch["security_trading_status"] = {"1": "trading", "0": "suspended"}.get(current.get("tradestatus", ""), "unknown")
    status_info = _apply_security_status_snapshot(
        code, signal_date, result, patch,
        record=security_status_record,
        error=security_status_error,
    )
    if security_status_record is None and not security_status_error and not raw.get("expected_date"):
        status_info["error"] = "BaoStock 未返回最近应有交易日"
    _append_security_status_checks(checks, patch, status_info)
    return result


def summarize_risk_status(patch: dict[str, Any]) -> str:
    """Reduce an auto-verification patch to the item-level risk badge.

    `risk` means an adverse fact was confirmed (PE conflict, ST/delisting,
    suspension); `verified` means the independent checks all passed;
    `unknown` means the provider could not answer authoritatively. This never
    returns a financial or event conclusion — those remain human-only.
    """
    adverse = {"st", "delisting", "delisted", "suspended", "halted", "conflict"}
    security_bad = patch.get("security_status") in adverse
    trading_bad = patch.get("security_trading_status") in adverse
    pe_bad = patch.get("pe_status") == "conflict"
    if security_bad or trading_bad or pe_bad:
        return "risk"
    ok = (
        patch.get("pe_status") == "verified"
        and patch.get("security_status") == "normal"
        and patch.get("security_trading_status") == "trading"
    )
    return "verified" if ok else "unknown"


if __name__ == "__main__":
    args = json.loads(sys.stdin.read())
    data = _query_provider(importlib.import_module("baostock"), *args)
    print("PANWATCH_VERIFICATION=" + json.dumps(data, ensure_ascii=False))
