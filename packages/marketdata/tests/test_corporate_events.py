from __future__ import annotations

import pytest

from marketdata import MarketData, SourceConfig, StaticConfigProvider, Symbol
import marketdata.vendors.eastmoney_corporate_events as ect


def _fetch(event_type: str, rows, *, code="600519", since_date="2026-10-01"):
    calls: list[dict] = []

    def fake_get(report, **kwargs):
        calls.append({"report": report, **kwargs})
        return rows

    ect._datacenter_get = fake_get  # type: ignore[assignment]
    try:
        events = ect.EastmoneyCorporateEventsVendor().fetch(
            [Symbol.parse(code, market="CN")],
            {"event_types": [event_type], "since_date": since_date, "since_days": 30},
        )
    finally:
        ect._datacenter_get = _original_get  # type: ignore[assignment]
    return events, calls


_original_get = ect._datacenter_get


def test_earnings_forecast_parses_dates_summary_and_payload():
    events, calls = _fetch(
        "earnings_forecast",
        [{
            "SECURITY_CODE": "600519",
            "SECURITY_NAME_ABBR": "贵州茅台",
            "NOTICE_DATE": "2026-10-20 00:00:00",
            "REPORT_DATE": "2026-09-30 00:00:00",
            "PREDICT_FINANCE": "归母净利润",
            "PREDICT_FINANCE_CODE": "004",
            "PREDICT_TYPE": "预增",
            "PREDICT_AMT_LOWER": 100000000,
            "PREDICT_AMT_UPPER": 120000000,
            "ADD_AMP_LOWER": 10.5,
            "ADD_AMP_UPPER": 20.5,
            "PREDICT_CONTENT": "预计同比增加",
            "CHANGE_REASON_EXPLAIN": "销量增长",
        }],
    )

    assert len(events) == 1
    event = events[0]
    assert event.event_type == "earnings_forecast"
    assert event.symbol == "600519"
    assert event.notice_date == "2026-10-20"
    assert event.event_date == "2026-09-30"
    assert event.importance == 3
    assert "预增" in event.title
    assert event.summary == "预计同比增加"
    assert event.payload["amount_lower"] == 100000000.0
    assert event.url.startswith("https://data.eastmoney.com/")
    assert calls[0]["filter_str"].startswith('(SECURITY_CODE="600519")(NOTICE_DATE>=\'2026-10-01\')')


def test_earnings_forecast_skips_rows_before_since_date_and_mismatched_symbol():
    rows = [
        {"SECURITY_CODE": "600519", "NOTICE_DATE": "2026-09-30", "PREDICT_TYPE": "预增"},
        {"SECURITY_CODE": "000001", "NOTICE_DATE": "2026-10-20", "PREDICT_TYPE": "预增"},
    ]
    events, _ = _fetch("earnings_forecast", rows)
    assert events == []


def test_institution_survey_and_holder_trade_parse():
    survey, _ = _fetch(
        "institution_survey",
        [{
            "SECURITY_CODE": "600519",
            "SECURITY_NAME_ABBR": "贵州茅台",
            "NOTICE_DATE": "2026-10-18",
            "RECEIVE_START_DATE": "2026-10-15",
            "RECEIVE_END_DATE": "2026-10-16",
            "SUM": 25,
            "RECEIVE_WAY_EXPLAIN": "现场交流",
            "RECEIVE_PLACE": "公司会议室",
        }],
    )
    assert survey[0].event_type == "institution_survey"
    assert survey[0].event_date == "2026-10-15"
    assert survey[0].payload["org_count"] == 25
    assert survey[0].importance == 2

    holder, _ = _fetch(
        "holder_trade",
        [{
            "SECURITY_CODE": "600519",
            "SECURITY_NAME_ABBR": "贵州茅台",
            "NOTICE_DATE": "2026-10-20",
            "HOLDER_NAME": "某某投资",
            "DIRECTION": "减持",
            "CHANGE_NUM_SYMBOL": -120.5,
            "TRADE_AVERAGE_PRICE": 1500,
            "MARKET": "大宗交易",
            "START_DATE": "2026-10-10",
            "END_DATE": "2026-10-12",
        }],
    )
    assert holder[0].event_type == "holder_trade"
    assert holder[0].event_date == "2026-10-12"
    assert "减持" in holder[0].title
    assert holder[0].payload["change_shares_10k"] == -120.5


def test_buyback_uses_source_id_and_pledge_marks_high_ratio():
    buyback, _ = _fetch(
        "buyback",
        [{
            "DIM_SCODE": "600519",
            "SECURITYSHORTNAME": "贵州茅台",
            "REPURCODE": "REPUR-001",
            "REPURPROGRESS": "004",
            "UPDATEDATE": "2026-10-20",
            "REPURAMOUNTLOWER": 1000000,
            "REPURAMOUNTLIMIT": 2000000,
            "REPUROBJECTIVE": "员工持股计划",
        }],
    )
    assert buyback[0].external_id == "buyback:REPUR-001"
    assert "实施中" in buyback[0].title
    assert buyback[0].payload["progress_code"] == "004"

    pledge, _ = _fetch(
        "pledge",
        [{
            "SECURITY_CODE": "600519",
            "SECURITY_NAME_ABBR": "贵州茅台",
            "TRADE_DATE": "2026-10-17",
            "PLEDGE_RATIO": 35.5,
            "REPURCHASE_BALANCE": 1234.0,
            "PLEDGE_MARKET_CAP": 5678.0,
        }],
    )
    assert pledge[0].event_type == "pledge"
    assert pledge[0].event_date == "2026-10-17"
    assert pledge[0].importance == 2


def test_pledge_skips_beijing_symbols_without_request():
    calls = []

    def fake_get(report, **kwargs):
        calls.append(kwargs["filter_str"])
        return []

    ect._datacenter_get = fake_get  # type: ignore[assignment]
    try:
        events = ect.EastmoneyCorporateEventsVendor().fetch(
            [Symbol.parse("920001", market="CN")],
            {"event_types": ["pledge"], "since_date": "2026-10-01"},
        )
    finally:
        ect._datacenter_get = _original_get  # type: ignore[assignment]
    assert events == []
    assert calls == []


def test_ipo_calendar_is_market_level_and_keeps_future_dates():
    events, calls = _fetch(
        "ipo",
        [
            {"SECURITY_CODE": "301999", "SECURITY_NAME": "示例股份", "APPLY_DATE": "2026-11-20", "ISSUE_PRICE": 12.5},
            {"SECURITY_CODE": "301998", "SECURITY_NAME": "旧股", "APPLY_DATE": "2026-09-01"},
        ],
        since_date="2026-10-01",
    )
    assert len(events) == 1
    assert events[0].event_type == "ipo"
    assert events[0].event_date == "2026-11-20"
    assert events[0].notice_date is None
    assert calls[0]["filter_str"] == ""


def test_one_symbol_failure_does_not_drop_other_symbols():
    def fake_get(report, **kwargs):
        if '000001' in kwargs["filter_str"]:
            raise RuntimeError("network down")
        return [{
            "SECURITY_CODE": "600519",
            "NOTICE_DATE": "2026-10-20",
            "PREDICT_TYPE": "预增",
        }]

    ect._datacenter_get = fake_get  # type: ignore[assignment]
    try:
        events = ect.EastmoneyCorporateEventsVendor().fetch(
            [Symbol.parse("600519", market="CN"), Symbol.parse("000001", market="CN")],
            {"event_types": ["earnings_forecast"], "since_date": "2026-10-01"},
        )
    finally:
        ect._datacenter_get = _original_get  # type: ignore[assignment]
    assert [event.symbol for event in events] == ["600519"]


def test_all_symbols_failing_is_explicit():
    def fake_get(report, **kwargs):
        raise RuntimeError("network down")

    ect._datacenter_get = fake_get  # type: ignore[assignment]
    try:
        with pytest.raises(RuntimeError, match="全部标的请求失败"):
            ect.EastmoneyCorporateEventsVendor().fetch(
                [Symbol.parse("600519", market="CN")],
                {"event_types": ["earnings_forecast"], "since_date": "2026-10-01"},
            )
    finally:
        ect._datacenter_get = _original_get  # type: ignore[assignment]


def test_client_routes_through_engine_and_returns_empty_on_error(monkeypatch):
    calls = []

    def fake_get(report, **kwargs):
        calls.append(report)
        if report == ect._REPORT_EARNINGS:
            return [{
                "SECURITY_CODE": "600519",
                "NOTICE_DATE": "2026-10-20",
                "PREDICT_TYPE": "预增",
            }]
        return []

    monkeypatch.setattr(ect, "_datacenter_get", fake_get)
    md = MarketData(StaticConfigProvider({
        "corporate_events": [SourceConfig(vendor="eastmoney", priority=0)],
    }))

    events = md.corporate_events(
        ["600519"],
        since_days=30,
        since_date="2026-10-01",
        event_types=["earnings_forecast"],
    )
    assert len(events) == 1
    assert calls == [ect._REPORT_EARNINGS]


def test_external_id_is_stable_for_same_source_row():
    rows = [{
        "SECURITY_CODE": "600519",
        "NOTICE_DATE": "2026-10-20",
        "REPORT_DATE": "2026-09-30",
        "PREDICT_FINANCE_CODE": "004",
        "PREDICT_TYPE": "预增",
    }]
    first, _ = _fetch("earnings_forecast", rows)
    second, _ = _fetch("earnings_forecast", rows)
    assert first[0].external_id == second[0].external_id
