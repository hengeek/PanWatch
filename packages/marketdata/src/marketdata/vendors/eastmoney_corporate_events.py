"""结构化公司事件 vendor:东财数据中心(datacenter-web.eastmoney.com)。

移植自 a-stock-data 的事件层(reportName + filter + columns=ALL),但按 PanWatch 的
「按 symbol、近期窗口、单页」需求收敛:
- 业绩预告 / 机构调研 / 股东增减持 / 回购 / 股权质押:逐只请求,只取公告日或统计日
  不早于 `since_date` 的记录;单只失败不丢弃其他已成功标的,全部失败才抛错。
- IPO 日历是市场级数据,不按 symbol 请求;保留申购日不早于 `since_date` 的记录
  (含未来排期)。
- 外部 ID 优先使用源侧方案编号;没有时用 `event_type|symbol|notice_date|title`
  做 SHA1,保证重复同步可去重。
- 日期字段缺失保持 None,不从标题或相邻字段推断。解析不用 pandas/numpy。
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, timedelta
from typing import Any, Callable

from marketdata.http import market_get
from marketdata.symbol import Symbol
from marketdata.types import CorporateEvent
from marketdata.vendors.base import CorporateEventsVendor as _CorporateEventsVendorBase

logger = logging.getLogger(__name__)

_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_DATACENTER_HOST = "datacenter-web.eastmoney.com"
_SOURCE = "eastmoney"
_MIN_INTERVAL_S = 0.5

EVENT_TYPES: tuple[str, ...] = (
    "earnings_forecast",
    "institution_survey",
    "holder_trade",
    "buyback",
    "pledge",
    "ipo",
)

_SOURCE_PAGES = {
    "earnings_forecast": "https://data.eastmoney.com/yjyg/",
    "institution_survey": "https://data.eastmoney.com/jgdy/",
    "holder_trade": "https://data.eastmoney.com/gdzjc/",
    "buyback": "https://data.eastmoney.com/gphg/",
    "pledge": "https://data.eastmoney.com/gpzy/",
    "ipo": "https://data.eastmoney.com/xg/xg/",
}


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _day(value: Any) -> str | None:
    raw = _text(value)
    if len(raw) < 10:
        return None
    day = raw[:10]
    try:
        date.fromisoformat(day)
    except ValueError:
        return None
    return day


def _number(value: Any) -> float | None:
    if value is None or value == "" or value == "-":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int | None:
    number = _number(value)
    return int(number) if number is not None else None


def _is_beijing(code: str) -> bool:
    return code.startswith(("920", "4", "8"))


def _external_id(
    event_type: str,
    *,
    symbol: str,
    notice_date: str | None,
    title: str,
    source_id: str = "",
    extra: str = "",
) -> str:
    if source_id:
        return f"{event_type}:{source_id}"
    raw = "|".join((event_type, symbol, notice_date or "", title, extra))
    return f"{event_type}:{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:24]}"


def _clean_payload(row: dict) -> dict:
    return {
        key: value
        for key, value in row.items()
        if value not in (None, "", "-")
    }


def _datacenter_get(
    report: str,
    *,
    filter_str: str,
    sort_columns: str,
    sort_types: str,
    page_size: int = 100,
) -> list[dict]:
    resp = market_get(
        _DATACENTER_URL,
        host_key=_DATACENTER_HOST,
        params={
            "reportName": report,
            "columns": "ALL",
            "filter": filter_str,
            "pageNumber": 1,
            "pageSize": page_size,
            "sortColumns": sort_columns,
            "sortTypes": sort_types,
            "source": "WEB",
            "client": "WEB",
        },
        parse="json",
        retries=2,
        timeout=10,
        min_interval_s=_MIN_INTERVAL_S,
        log_label=f"东财公司事件/{report}",
    )
    if not resp or not isinstance(resp, dict):
        return []
    result = resp.get("result")
    if not isinstance(result, dict):
        return []
    data = result.get("data")
    return data if isinstance(data, list) else []


def _filter_for_code(code_field: str, code: str, since_date: str, date_field: str | None) -> str:
    parts = [f'({code_field}="{code}")']
    if date_field and since_date:
        parts.append(f"({date_field}>='{since_date}')")
    return "".join(parts)


def _matches_code(row: dict, code_field: str, code: str) -> bool:
    return _text(row.get(code_field)) == code


def _not_before(value: Any, since_date: str) -> bool:
    day = _day(value)
    return bool(day and day >= since_date)


# ============================== 业绩预告 ==============================

_REPORT_EARNINGS = "RPT_PUBLIC_OP_NEWPREDICT"


def _parse_earnings(row: dict, symbol: str, since_date: str) -> CorporateEvent | None:
    if not _matches_code(row, "SECURITY_CODE", symbol):
        return None
    notice_date = _day(row.get("NOTICE_DATE"))
    if not _not_before(notice_date, since_date):
        return None
    name = _text(row.get("SECURITY_NAME_ABBR"))
    report_date = _day(row.get("REPORT_DATE"))
    indicator = _text(row.get("PREDICT_FINANCE"))
    forecast_type = _text(row.get("PREDICT_TYPE"))
    content = _text(row.get("PREDICT_CONTENT"))
    reason = _text(row.get("CHANGE_REASON_EXPLAIN"))
    title_parts = [name or symbol, "业绩预告"]
    if forecast_type:
        title_parts.append(forecast_type)
    if indicator:
        title_parts.append(indicator)
    title = "：".join([title_parts[0], " ".join(title_parts[1:])])
    summary = content or reason or ""
    importance = 3 if any(key in forecast_type for key in ("预增", "预减", "扭亏", "首亏", "续亏")) else 2
    external_id = _external_id(
        "earnings_forecast",
        symbol=symbol,
        notice_date=notice_date,
        title=title,
        extra=f"{report_date or ''}|{_text(row.get('PREDICT_FINANCE_CODE'))}",
    )
    return CorporateEvent(
        source=_SOURCE,
        external_id=external_id,
        event_type="earnings_forecast",
        symbol=symbol,
        name=name,
        title=title,
        summary=summary,
        event_date=report_date,
        notice_date=notice_date,
        importance=importance,
        url=_SOURCE_PAGES["earnings_forecast"],
        payload=_clean_payload({
            "report_date": report_date,
            "indicator": indicator,
            "forecast_type": forecast_type,
            "amount_lower": _number(row.get("PREDICT_AMT_LOWER")),
            "amount_upper": _number(row.get("PREDICT_AMT_UPPER")),
            "change_pct_lower": _number(row.get("ADD_AMP_LOWER")),
            "change_pct_upper": _number(row.get("ADD_AMP_UPPER")),
            "prior_year_amount": _number(row.get("PREYEAR_SAME_PERIOD")),
            "content": content,
            "reason": reason,
        }),
    )


# ============================== 机构调研 ==============================

_REPORT_SURVEY = "RPT_ORG_SURVEYNEW"


def _parse_survey(row: dict, symbol: str, since_date: str) -> CorporateEvent | None:
    if not _matches_code(row, "SECURITY_CODE", symbol):
        return None
    notice_date = _day(row.get("NOTICE_DATE"))
    if not _not_before(notice_date, since_date):
        return None
    name = _text(row.get("SECURITY_NAME_ABBR"))
    survey_date = _day(row.get("RECEIVE_START_DATE"))
    org_count = _int(row.get("SUM"))
    title = f"{name or symbol} 机构调研"
    if org_count is not None:
        title += f"：{org_count} 家机构参与"
    ways = _text(row.get("RECEIVE_WAY_EXPLAIN"))
    place = _text(row.get("RECEIVE_PLACE"))
    summary = "；".join(part for part in (ways, place) if part)
    importance = 2 if (org_count or 0) >= 20 else 1
    external_id = _external_id(
        "institution_survey",
        symbol=symbol,
        notice_date=notice_date,
        title=title,
        extra=survey_date or "",
    )
    return CorporateEvent(
        source=_SOURCE,
        external_id=external_id,
        event_type="institution_survey",
        symbol=symbol,
        name=name,
        title=title,
        summary=summary,
        event_date=survey_date,
        notice_date=notice_date,
        importance=importance,
        url=_SOURCE_PAGES["institution_survey"],
        payload=_clean_payload({
            "survey_date": survey_date,
            "survey_end": _day(row.get("RECEIVE_END_DATE")),
            "org_count": org_count,
            "survey_way": ways,
            "place": place,
            "receptionist": _text(row.get("RECEPTIONIST")),
        }),
    )


# ============================== 股东增减持 ==============================

_REPORT_HOLDER_TRADE = "RPT_SHARE_HOLDER_INCREASE"


def _parse_holder_trade(row: dict, symbol: str, since_date: str) -> CorporateEvent | None:
    if not _matches_code(row, "SECURITY_CODE", symbol):
        return None
    notice_date = _day(row.get("NOTICE_DATE"))
    if not _not_before(notice_date, since_date):
        return None
    name = _text(row.get("SECURITY_NAME_ABBR"))
    holder = _text(row.get("HOLDER_NAME"))
    direction = _text(row.get("DIRECTION"))
    change_shares = _number(row.get("CHANGE_NUM_SYMBOL"))
    title = f"{name or symbol} 股东{direction or '持股变动'}"
    if holder:
        title += f"：{holder}"
    summary_parts = []
    if change_shares is not None:
        summary_parts.append(f"变动 {change_shares:g} 万股")
    avg_price = _number(row.get("TRADE_AVERAGE_PRICE"))
    if avg_price is not None:
        summary_parts.append(f"均价 {avg_price:g}")
    channel = _text(row.get("MARKET"))
    if channel:
        summary_parts.append(channel)
    event_date = _day(row.get("END_DATE")) or _day(row.get("START_DATE"))
    external_id = _external_id(
        "holder_trade",
        symbol=symbol,
        notice_date=notice_date,
        title=title,
        extra="|".join((holder, direction, _day(row.get("START_DATE")) or "", _day(row.get("END_DATE")) or "")),
    )
    return CorporateEvent(
        source=_SOURCE,
        external_id=external_id,
        event_type="holder_trade",
        symbol=symbol,
        name=name,
        title=title,
        summary="；".join(summary_parts),
        event_date=event_date,
        notice_date=notice_date,
        importance=2,
        url=_SOURCE_PAGES["holder_trade"],
        payload=_clean_payload({
            "holder": holder,
            "direction": direction,
            "change_shares_10k": change_shares,
            "change_pct_total": _number(row.get("AFTER_CHANGE_RATE")),
            "change_pct_float": _number(row.get("CHANGE_FREE_RATIO")),
            "after_pct_total": _number(row.get("HOLD_RATIO")),
            "after_pct_float": _number(row.get("FREE_SHARES_RATIO")),
            "avg_price": avg_price,
            "channel": channel,
            "start_date": _day(row.get("START_DATE")),
            "end_date": _day(row.get("END_DATE")),
        }),
    )


# ============================== 股票回购 ==============================

_REPORT_BUYBACK = "RPTA_WEB_GETHGLIST_NEW"
_BUYBACK_PROGRESS = {
    "001": "董事会预案",
    "002": "股东大会通过",
    "003": "股东大会否决",
    "004": "实施中",
    "005": "停止实施",
    "006": "完成实施",
}


def _parse_buyback(row: dict, symbol: str, since_date: str) -> CorporateEvent | None:
    if not _matches_code(row, "DIM_SCODE", symbol):
        return None
    notice_date = _day(row.get("UPDATEDATE")) or _day(row.get("UPD"))
    if not _not_before(notice_date, since_date):
        return None
    name = _text(row.get("SECURITYSHORTNAME"))
    progress_code = _text(row.get("REPURPROGRESS"))
    progress = _BUYBACK_PROGRESS.get(progress_code, "")
    title = f"{name or symbol} 回购" + (f"：{progress}" if progress else "")
    summary_parts = []
    amount_lower = _number(row.get("REPURAMOUNTLOWER"))
    amount_upper = _number(row.get("REPURAMOUNTLIMIT"))
    if amount_lower is not None or amount_upper is not None:
        summary_parts.append(
            "金额 "
            + "-".join(f"{value:g}" if value is not None else "?" for value in (amount_lower, amount_upper))
        )
    objective = _text(row.get("REPUROBJECTIVE"))
    if objective:
        summary_parts.append(objective)
    source_id = _text(row.get("REPURCODE"))
    external_id = _external_id(
        "buyback",
        symbol=symbol,
        notice_date=notice_date,
        title=title,
        source_id=source_id,
    )
    return CorporateEvent(
        source=_SOURCE,
        external_id=external_id,
        event_type="buyback",
        symbol=symbol,
        name=name,
        title=title,
        summary="；".join(summary_parts),
        event_date=notice_date,
        notice_date=notice_date,
        importance=2,
        url=_SOURCE_PAGES["buyback"],
        payload=_clean_payload({
            "progress": progress,
            "progress_code": progress_code,
            "plan_start": _day(row.get("REPURSTARTDATE")),
            "plan_end": _day(row.get("REPURENDDATE")),
            "price_cap": _number(row.get("REPURPRICECAP")),
            "amount_lower": amount_lower,
            "amount_upper": amount_upper,
            "done_shares": _number(row.get("REPURNUM")),
            "done_amount": _number(row.get("REPURAMOUNT")),
            "objective": objective,
        }),
    )


# ============================== 股权质押 ==============================

_REPORT_PLEDGE = "RPT_CSDC_LIST"


def _parse_pledge(row: dict, symbol: str, since_date: str) -> CorporateEvent | None:
    if not _matches_code(row, "SECURITY_CODE", symbol):
        return None
    trade_date = _day(row.get("TRADE_DATE"))
    if not _not_before(trade_date, since_date):
        return None
    name = _text(row.get("SECURITY_NAME_ABBR"))
    ratio = _number(row.get("PLEDGE_RATIO"))
    title = f"{name or symbol} 股权质押"
    if ratio is not None:
        title += f"：质押比例 {ratio:g}%"
    pledged_shares = _number(row.get("REPURCHASE_BALANCE"))
    summary_parts = []
    if pledged_shares is not None:
        summary_parts.append(f"质押 {pledged_shares:g} 万股")
    market_cap = _number(row.get("PLEDGE_MARKET_CAP"))
    if market_cap is not None:
        summary_parts.append(f"市值 {market_cap:g} 万元")
    external_id = _external_id(
        "pledge",
        symbol=symbol,
        notice_date=trade_date,
        title=title,
    )
    return CorporateEvent(
        source=_SOURCE,
        external_id=external_id,
        event_type="pledge",
        symbol=symbol,
        name=name,
        title=title,
        summary="；".join(summary_parts),
        event_date=trade_date,
        notice_date=trade_date,
        importance=2 if (ratio or 0) >= 30 else 1,
        url=_SOURCE_PAGES["pledge"],
        payload=_clean_payload({
            "trade_date": trade_date,
            "industry": _text(row.get("INDUSTRY")),
            "pledge_ratio_pct": ratio,
            "pledged_shares_10k": pledged_shares,
            "pledged_mktcap_10k": market_cap,
            "pledge_count": _int(row.get("PLEDGE_DEAL_NUM")),
            "unrestricted_pledged_10k": _number(row.get("REPURCHASE_UNLIMITED_BALANCE")),
            "restricted_pledged_10k": _number(row.get("REPURCHASE_LIMITED_BALANCE")),
        }),
    )


# ============================== IPO 日历(市场级) ==============================

_REPORT_IPO = "RPTA_APP_IPOAPPLY"


def _parse_ipo(row: dict, since_date: str) -> CorporateEvent | None:
    symbol = _text(row.get("SECURITY_CODE"))
    apply_date = _day(row.get("APPLY_DATE"))
    if not symbol or not _not_before(apply_date, since_date):
        return None
    name = _text(row.get("SECURITY_NAME"))
    title = f"新股申购：{name or symbol}（{symbol}）"
    issue_price = _number(row.get("ISSUE_PRICE")) or None
    summary_parts = []
    if issue_price is not None:
        summary_parts.append(f"发行价 {issue_price:g}")
    issue_pe = _number(row.get("AFTER_ISSUE_PE"))
    if issue_pe is not None:
        summary_parts.append(f"发行 PE {issue_pe:g}")
    market = _text(row.get("MARKET")) or _text(row.get("MARKET_TYPE_NEW"))
    if market:
        summary_parts.append(market)
    external_id = _external_id(
        "ipo",
        symbol=symbol,
        notice_date=apply_date,
        title=title,
        source_id=_text(row.get("APPLY_CODE")),
    )
    return CorporateEvent(
        source=_SOURCE,
        external_id=external_id,
        event_type="ipo",
        symbol=symbol,
        name=name,
        title=title,
        summary="；".join(summary_parts),
        event_date=apply_date,
        notice_date=None,
        importance=1,
        url=_SOURCE_PAGES["ipo"],
        payload=_clean_payload({
            "apply_code": _text(row.get("APPLY_CODE")),
            "exchange": _text(row.get("TRADE_MARKET")),
            "board": market,
            "apply_date": apply_date,
            "ballot_date": _day(row.get("BALLOT_NUM_DATE")),
            "pay_date": _day(row.get("BALLOT_PAY_DATE")),
            "listing_date": _day(row.get("LISTING_DATE")),
            "issue_price": issue_price,
            "issue_pe": issue_pe,
            "industry_pe": _number(row.get("INDUSTRY_PE")),
            "issue_shares_10k": _number(row.get("ISSUE_NUM")),
            "win_rate_pct": _number(row.get("ONLINE_ISSUE_LWR")),
        }),
    )


# ============================== 抓取编排 ==============================

_PerSymbolParser = Callable[[dict, str, str], CorporateEvent | None]


def _fetch_symbol_scoped(
    *,
    report: str,
    code_field: str,
    date_field: str,
    sort_columns: str,
    sort_types: str,
    parser: _PerSymbolParser,
    codes: list[str],
    since_date: str,
    extra_filter: str = "",
    page_size: int = 100,
) -> list[CorporateEvent]:
    out: list[CorporateEvent] = []
    failures: list[str] = []
    successes = 0
    for code in codes:
        try:
            rows = _datacenter_get(
                report,
                filter_str=extra_filter + _filter_for_code(code_field, code, since_date, date_field),
                sort_columns=sort_columns,
                sort_types=sort_types,
                page_size=page_size,
            )
            successes += 1
        except Exception as exc:  # noqa: BLE001 - keep other symbols usable
            failures.append(f"{code}: {exc}")
            logger.warning(f"[marketdata/corporate_events] {report} symbol={code} failed: {exc}")
            continue
        for row in rows:
            try:
                event = parser(row, code, since_date)
            except Exception as exc:  # noqa: BLE001 - one malformed row must not drop the rest
                logger.debug(f"[marketdata/corporate_events] parse {report} {code} failed: {exc}")
                continue
            if event is not None:
                out.append(event)
    if codes and successes == 0 and failures:
        raise RuntimeError(f"东财 {report} 全部标的请求失败: {'; '.join(failures[:3])}")
    return out


class EastmoneyCorporateEventsVendor(_CorporateEventsVendorBase):
    name = "eastmoney"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[CorporateEvent]:
        cfg = config or {}
        codes = [
            symbol.code
            for symbol in symbols
            if len(symbol.code) == 6
            and symbol.code.isdigit()
            and not _is_beijing(symbol.code)
        ]
        requested = cfg.get("event_types") or EVENT_TYPES
        if isinstance(requested, str):
            requested = (requested,)
        event_types = [item for item in requested if item in EVENT_TYPES]

        since_days = int(cfg.get("since_days") or 30)
        since_date = _text(cfg.get("since_date")) or (
            date.today() - timedelta(days=max(1, since_days))
        ).isoformat()

        out: list[CorporateEvent] = []
        for event_type in event_types:
            if event_type == "earnings_forecast":
                if codes:
                    out.extend(_fetch_symbol_scoped(
                        report=_REPORT_EARNINGS,
                        code_field="SECURITY_CODE",
                        date_field="NOTICE_DATE",
                        sort_columns="NOTICE_DATE,SECURITY_CODE,REPORT_DATE,PREDICT_FINANCE_CODE",
                        sort_types="-1,1,-1,1",
                        parser=_parse_earnings,
                        codes=codes,
                        since_date=since_date,
                    ))
            elif event_type == "institution_survey":
                if codes:
                    out.extend(_fetch_symbol_scoped(
                        report=_REPORT_SURVEY,
                        code_field="SECURITY_CODE",
                        date_field="NOTICE_DATE",
                        sort_columns="NOTICE_DATE,SECURITY_CODE,RECEIVE_START_DATE",
                        sort_types="-1,1,-1",
                        parser=_parse_survey,
                        codes=codes,
                        since_date=since_date,
                        extra_filter='(IS_SOURCE="1")(NUMBERNEW="1")',
                    ))
            elif event_type == "holder_trade":
                if codes:
                    out.extend(_fetch_symbol_scoped(
                        report=_REPORT_HOLDER_TRADE,
                        code_field="SECURITY_CODE",
                        date_field="NOTICE_DATE",
                        sort_columns="NOTICE_DATE,SECURITY_CODE,HOLDER_NAME,START_DATE,END_DATE",
                        sort_types="-1,1,1,1,1",
                        parser=_parse_holder_trade,
                        codes=codes,
                        since_date=since_date,
                    ))
            elif event_type == "buyback":
                if codes:
                    out.extend(_fetch_symbol_scoped(
                        report=_REPORT_BUYBACK,
                        code_field="DIM_SCODE",
                        date_field="",  # 源侧没有可靠的公告日过滤字段,拉回后本地按 UPDATEDATE 过滤
                        sort_columns="UPD,DIM_SCODE,REPURCODE",
                        sort_types="-1,1,1",
                        parser=_parse_buyback,
                        codes=codes,
                        since_date=since_date,
                        page_size=50,
                    ))
            elif event_type == "pledge":
                if codes:
                    out.extend(_fetch_symbol_scoped(
                        report=_REPORT_PLEDGE,
                        code_field="SECURITY_CODE",
                        date_field="TRADE_DATE",
                        sort_columns="TRADE_DATE",
                        sort_types="-1",
                        parser=_parse_pledge,
                        codes=codes,
                        since_date=since_date,
                    ))
            elif event_type == "ipo":
                rows = _datacenter_get(
                    _REPORT_IPO,
                    filter_str="",
                    sort_columns="APPLY_DATE,SECURITY_CODE",
                    sort_types="-1,-1",
                    page_size=100,
                )
                for row in rows:
                    try:
                        event = _parse_ipo(row, since_date)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug(f"[marketdata/corporate_events] parse IPO failed: {exc}")
                        continue
                    if event is not None:
                        out.append(event)

        deduped: dict[tuple[str, str], CorporateEvent] = {}
        for event in out:
            deduped[(event.source, event.external_id)] = event
        return sorted(
            deduped.values(),
            key=lambda item: (item.notice_date or item.event_date or "", item.importance),
            reverse=True,
        )
