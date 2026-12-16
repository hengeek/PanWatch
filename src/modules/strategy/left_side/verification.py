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

    with baostock_session(bs, get_baostock_lock_config()):
        return _run_provider_queries(bs, code, signal_date, today)


def _run_provider_queries(bs: Any, code: str, signal_date: str, today: str) -> dict[str, Any]:
    from marketdata.vendors.baostock_valuation import BaostockBlockedError

    result: dict[str, Any] = {}
    queries = {
        "signal": lambda: bs.query_history_k_data_plus(code, "date,code,peTTM,isST,tradestatus", start_date=signal_date, end_date=signal_date, frequency="d", adjustflag="3"),
        "calendar": lambda: bs.query_trade_dates(start_date=(date.fromisoformat(today) - timedelta(days=15)).isoformat(), end_date=today),
        "basic": lambda: bs.query_stock_basic(code=code),
    }
    for key, query in queries.items():
        try:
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
) -> dict[str, Any]:
    """BaoStock 不可用时的降级核验：仅用东财估值链独立核对 PE，证券状态保持未知。

    东财估值历史不提供 ST/退市/停牌状态，因此降级结果最多是 `unknown`
    （PE 核验通过但证券状态未核验），不会给出 `verified` 或 `risk` 的
    证券结论；这保持自动结果不是买入批准的既有边界。
    """
    result["source"] = FALLBACK_SOURCE
    result["evidence_url"] = FALLBACK_EVIDENCE_URL.format(code=code)
    patch["pe_source"] = FALLBACK_SOURCE
    patch["pe_evidence_url"] = FALLBACK_EVIDENCE_URL.format(code=code)
    patch["security_source"] = FALLBACK_SOURCE
    patch["security_evidence_url"] = FALLBACK_EVIDENCE_URL.format(code=code)
    patch["security_version"] = "eastmoney-fallback-v1"
    try:
        outcome = _fallback_pe_value(symbol, signal_date)
    except Exception:
        logger.warning("Eastmoney PE fallback failed for %s", code, exc_info=True)
        outcome = {"pe": None, "source": ""}
    if outcome["pe"] is None:
        reason = "自动核验数据源不可用（BaoStock 与东财兜底均失败）；本次未核验成功，可重试或补充人工证据。"
        checks.append({"key": "provider", "status": "unavailable", "message": reason})
        patch["pe_evidence"] = patch["security_evidence"] = reason
        return result
    patch["pe_verified_value"] = outcome["pe"]
    patch["pe_evidence"] = json.dumps({
        "provider": FALLBACK_SOURCE,
        "code": code,
        "signal_date": signal_date,
        "pe_ttm": outcome["pe"],
        "vendor": outcome["source"],
        "fetched_at": now.isoformat(timespec="seconds"),
        "scope": "仅独立核对 PE_TTM；东财兜底不提供 ST/退市/停牌状态",
    }, ensure_ascii=False)
    patch["security_evidence"] = "BaoStock 不可用，降级为东财 PE 兜底；证券状态未经独立核验，保持待核验。"
    from src.modules.strategy.left_side.workflows import pe_confirmation_errors
    patch["pe_status"] = "verified"
    item = SimpleNamespace(pe_ttm=observed_pe, pe_source=observed_source)
    errors = pe_confirmation_errors(item, SimpleNamespace(**patch), signal_date)
    if "baostock" in re.sub(r"[^a-z]", "", observed_source.lower()):
        errors.append("榜单与核验来源均为 BaoStock，不满足独立来源要求")
    patch["pe_status"] = "conflict" if errors else "verified"
    checks.append({"key": "pe", "status": patch["pe_status"], "message": "；".join(errors) if errors else "东财兜底：同一信号日独立 PE_TTM 核验通过，满足 0 < PE < 30 且与榜单偏差在允许范围内。"})
    checks.append({"key": "security", "status": "unavailable", "message": "东财兜底不提供证券状态核验；ST/退市/停牌状态保持待核验，待 BaoStock 恢复或人工补充。"})
    return result


def verify_candidate(symbol: str, signal_date: str, observed_pe: float, observed_source: str, *, today: date | None = None, provider: Any = None) -> dict[str, Any]:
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
        reason = "该证券市场尚不支持 BaoStock 自动核验，请使用独立来源人工核验。"
        checks.append({"key": "provider", "status": "unavailable", "message": reason})
        patch["pe_evidence"] = patch["security_evidence"] = reason
        return result
    market_code = ("sh." if code.startswith("6") else "sz.") + code
    try:
        raw = _query_provider(provider, market_code, signal_date, today.isoformat()) if provider is not None else _query_isolated(market_code, signal_date, today.isoformat())
    except Exception:
        logger.warning("Independent candidate verification unavailable for %s; trying Eastmoney PE fallback", code, exc_info=True)
        return _verify_with_fallback(code, symbol, signal_date, observed_pe, observed_source, now, result, checks, patch)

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
    for key, value in (("security", patch["security_status"]), ("trading", patch["security_trading_status"])):
        ok = value in {"normal", "trading"}
        message = f"最近应有交易日 {expected or '未知'}，数据状态：{value}。"
        if value == "unknown":
            message += "来源缺失、过期或当日数据尚未发布，请稍后重试或人工核验。"
        checks.append({"key": key, "status": "verified" if ok else value, "message": message})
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
