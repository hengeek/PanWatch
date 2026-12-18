import asyncio
import threading
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from src.modules.strategy.left_side import backtesting, notifications, rankings, workflows
from src.platform.persistence.database import Base
from src.platform.persistence.models import LeftSideAIReport, LeftSideExperimentEquitySnapshot, LeftSideExperimentPosition, LeftSideExperimentTrade, NotifyChannel
from src.platform.persistence.models import LeftSideRankingItem, LeftSideRankingSnapshot
from src.platform.persistence.models import LeftSideCandidateReview, LeftSideConditionalPlan, PaperTradingTrade


def test_left_side_name_gate_normalizes_fullwidth_st_without_overmatching():
    assert rankings._is_name_excluded(" ＊ＳＴ 示例")
    assert rankings._is_name_excluded("ST示例")
    assert rankings._is_name_excluded("示例退市整理")
    assert not rankings._is_name_excluded("退出机制科技")


def test_pe_percentile_query_stops_on_baostock_ip_blacklist():
    class _BlockedProvider:
        def valuation_history_response(self, *args, **kwargs):
            return SimpleNamespace(
                ok=False,
                error="baostock login failed: 10001011 黑名单用户，请与管理员联系",
                data=None,
            )

    with pytest.raises(rankings._BaoStockAccessBlocked, match="10001011"):
        rankings._query_pe_percentile(
            _BlockedProvider(),
            "600519",
            "2021-12-16",
            "2026-12-16",
            5,
            250,
            30,
        )


def test_pe_percentile_query_uses_fallback_attempt_before_aborting_on_blacklist():
    class _BlockedWithFallbackProvider:
        def valuation_history_response(self, *args, **kwargs):
            return SimpleNamespace(
                ok=False,
                error="baostock 10001011 黑名单用户",
                attempted_vendors=["baostock", "eastmoney"],
                data=None,
            )

    with pytest.raises(RuntimeError, match="10001011"):
        rankings._query_pe_percentile(
            _BlockedWithFallbackProvider(),
            "600519",
            "2025-12-16",
            "2026-12-16",
            1,
            180,
            30,
        )


def test_pe_percentile_query_preserves_other_provider_errors():
    class _FailedProvider:
        def valuation_history_response(self, *args, **kwargs):
            return SimpleNamespace(ok=False, error="connection reset", data=None)

    with pytest.raises(RuntimeError, match="connection reset"):
        rankings._query_pe_percentile(
            _FailedProvider(),
            "600519",
            "2021-12-16",
            "2026-12-16",
            5,
            250,
            30,
        )


def test_current_pe_percentile_uses_one_year_and_180_valid_samples():
    assert rankings.PARAMETERS["pe_percentile_window_years"] == 1
    assert rankings.PARAMETERS["pe_percentile_min_samples"] == 180
    assert rankings.PARAMETERS["valuation_batch_size"] == 16
    assert rankings.PARAMETERS["valuation_workers"] == 4


def test_pe_percentile_batch_uses_group_response_and_maps_each_symbol():
    class _BatchProvider:
        def __init__(self):
            self.calls = []

        def valuation_histories_response(self, symbols, **kwargs):
            self.calls.append((symbols, kwargs))
            return SimpleNamespace(
                ok=True,
                error="",
                vendor="eastmoney",
                data=[
                    SimpleNamespace(symbol=code, date="2026-12-16", pe_ttm=20, source="eastmoney")
                    for code in symbols
                ],
            )

    provider = _BatchProvider()
    results = rankings._query_pe_percentile_batch(
        provider,
        ["600519", "000001"],
        "2025-12-16",
        "2026-12-16",
        1,
        1,
        30,
    )

    assert len(provider.calls) == 1
    assert provider.calls[0][0] == ["600519", "000001"]
    assert set(results) == {"600519", "000001"}
    assert all(result["pe_percentile_status"] == "ok" for result in results.values())


def test_date_only_review_expiry_uses_china_market_day():
    # UTC is still the previous day when the China market date has rolled over.
    instant = datetime(2026, 11, 8, 16, 30, tzinfo=timezone.utc)
    assert workflows.market_today(instant).isoformat() == "2026-11-09"


def test_legacy_ai_report_does_not_present_ungrounded_earnings_score_as_zero():
    raw_report = {"candidate_scores": [{"symbol": "600000", "earnings_score": 0, "total_score": 60}]}
    row = SimpleNamespace(
        id="legacy-report",
        snapshot_id="snapshot-1",
        status="succeeded",
        report_version="left-side-ai-v2",
        prompt_version="market-candidates-plans-holdings-risks-watch-batched-v2",
        input_fingerprint="fingerprint",
        input_symbols=["600000"],
        model_label="test-model",
        report=raw_report,
        usage={},
        validation_status="passed",
        validation_errors=[],
        error_message="",
        created_at=None,
        finished_at=None,
    )

    serialized = workflows.serialize_report(row, {"600000": "示例科技"})
    score = serialized["report"]["candidate_scores"][0]

    assert score["name"] == "示例科技"
    assert score["earnings_score"] is None
    assert score["total_score"] is None
    assert score["financial_quality_status"] == "unverified"
    assert raw_report["candidate_scores"][0]["earnings_score"] == 0


def test_low_position_uses_prior_sample_and_equal_close_is_not_higher():
    bars = [
        SimpleNamespace(date=f"2026-01-{index:02d}", close=10.0 if index < 60 else 9.0, volume=1.0, open=9.0, high=10.0, low=8.0)
        for index in range(1, 62)
    ]
    metrics = rankings.calculate_observation_metrics(bars, 15.0)
    assert metrics is not None
    assert metrics["low_60"] == pytest.approx(100 * 59 / 60)
    assert metrics["signal_open"] == 9.0
    assert metrics["signal_high"] == 10.0
    assert metrics["signal_low"] == 8.0
    assert metrics["low_250"] is None
    assert metrics["low_composite"] is None


def _valuation_points(pes, start=date(2025, 1, 1)):
    return [
        SimpleNamespace(date=(start + timedelta(days=index)).isoformat(), pe_ttm=pe, source="baostock")
        for index, pe in enumerate(pes)
    ]


def test_pe_percentile_uses_only_prior_positive_samples():
    points = _valuation_points([10, 20, 30, 40])
    points.append(SimpleNamespace(date="2026-02-01", pe_ttm=1, source="baostock"))
    points.extend([
        SimpleNamespace(date="2025-06-01", pe_ttm=None, source="baostock"),
        SimpleNamespace(date="2025-06-02", pe_ttm=0, source="baostock"),
    ])

    result = rankings.calculate_pe_percentile(
        points, "2025-01-04", window_years=5, min_samples=4
    )

    assert result["pe_percentile_status"] == "ok"
    assert result["pe_percentile"] == 100.0
    assert result["pe_percentile_samples"] == 4
    assert result["pe_history_start"] == "2025-01-01"
    assert result["pe_history_observed_at"] == "2025-01-04"
    assert result["pe_history_value"] == 40.0
    assert result["pe_history_source"] == "baostock"


def test_pe_percentile_marks_insufficient_and_stale_samples():
    insufficient = rankings.calculate_pe_percentile(
        _valuation_points([10, 20, 30]), "2025-01-03", min_samples=10
    )
    assert insufficient["pe_percentile"] is None
    assert insufficient["pe_percentile_status"] == "insufficient_samples"
    assert insufficient["pe_percentile_samples"] == 3

    stale = rankings.calculate_pe_percentile(
        _valuation_points([10, 20, 30]), "2025-03-01", min_samples=1, max_age_days=30
    )
    assert stale["pe_percentile"] is None
    assert stale["pe_percentile_status"] == "stale"


def test_pe_percentile_defaults_to_one_year_and_180_samples():
    as_of = date(2026, 12, 15)
    points = [
        SimpleNamespace(
            date=(as_of - timedelta(days=364 - index)).isoformat(),
            pe_ttm=10.0,
            source="eastmoney",
        )
        for index in range(365)
    ]
    points.append(
        SimpleNamespace(
            date=(as_of - timedelta(days=366)).isoformat(),
            pe_ttm=1000.0,
            source="eastmoney",
        )
    )

    result = rankings.calculate_pe_percentile(points, as_of.isoformat())

    assert result["pe_percentile_window"] == 1
    assert result["pe_percentile_samples"] == 365
    assert result["pe_percentile_status"] == "ok"


def test_pe_percentile_admission_rejects_only_valid_samples_above_threshold():
    assert rankings.pe_percentile_admission(
        {"pe_percentile_status": "ok", "pe_percentile": 30.0}, max_percentile=30
    ) == "passed"
    assert rankings.pe_percentile_admission(
        {"pe_percentile_status": "ok", "pe_percentile": 30.01}, max_percentile=30
    ) == "rejected"
    for status in ("insufficient_samples", "stale", "unavailable"):
        assert rankings.pe_percentile_admission(
            {"pe_percentile_status": status, "pe_percentile": None}, max_percentile=30
        ) == "unverified"


def _forecast(year, eps, count=10):
    return SimpleNamespace(
        fiscal_year=year,
        eps_avg=eps,
        analyst_count=count,
        source="ths",
        observed_at="2026-11-12T08:00:00+00:00",
    )


def test_forward_metrics_use_signal_year_forecast_and_require_three_positive_years():
    result = rankings.calculate_forward_metrics(
        1500.0,
        [_forecast(2025, 60), _forecast(2026, 66.83, 44), _forecast(2027, 70.78), _forecast(2028, 74.78)],
        "2026-11-12",
    )

    assert result["consensus_year"] == 2026
    assert result["consensus_eps"] == 66.83
    assert result["analyst_count"] == 44
    assert result["forward_pe"] == pytest.approx(22.45, abs=0.01)
    assert result["peg"] == pytest.approx(3.88, abs=0.02)
    assert result["consensus_source"] == "ths"


def test_forward_metrics_keep_raw_consensus_but_suppress_valuation_when_coverage_is_low():
    result = rankings.calculate_forward_metrics(
        100.0,
        [_forecast(2026, 5.0, 2), _forecast(2027, 6.0, 2), _forecast(2028, 7.0, 2)],
        "2026-11-12",
    )

    assert result["consensus_eps"] == 5.0
    assert result["analyst_count"] == 2
    assert result["forward_pe"] is None
    assert result["peg"] is None


def test_forward_metrics_do_not_use_stale_years_or_non_positive_eps():
    assert rankings.calculate_forward_metrics(100.0, [_forecast(2025, 5.0)], "2026-11-12") == {
        "forward_pe": None, "peg": None, "consensus_eps": None, "consensus_year": None,
        "analyst_count": None, "consensus_source": "", "consensus_observed_at": "",
    }
    result = rankings.calculate_forward_metrics(
        100.0,
        [_forecast(2026, 0.0), _forecast(2027, 1.0), _forecast(2028, 2.0)],
        "2026-11-12",
    )
    assert result["consensus_eps"] == 0.0
    assert result["forward_pe"] is None
    assert result["peg"] is None


def test_consensus_status_labels_coverage_and_forward_pe_warnings():
    assert workflows._consensus_status(None, None) == "unavailable"
    assert workflows._consensus_status(None, 2) == "low_coverage"
    assert workflows._consensus_status(20.0, 10) == "ok"
    assert workflows._consensus_status(41.0, 10) == "high_forward_pe"


def test_financial_quality_score_requires_complete_and_valid_peer_data():
    data = {
        "annual_net_profit": 80,
        "ttm_net_profit": 100,
        "consolidated_ttm_net_profit": 100,
        "adjusted_ttm_net_profit": 50,
        "operating_cash_flow_ttm": 60,
        "debt_ratio": 40,
        "debt_peer_percentile": 40,
        "debt_peer_count": 10,
        "unrestricted_cash": 90,
        "short_term_debt": 30,
        "industry_group": "software",
        "report_period": "2025-12-31",
        "announcement_at": "2026-03-30",
        "audit_opinion": "标准无保留意见",
    }
    score, missing = workflows.quality_score(data)
    assert score == 52.5
    assert missing == []
    assert workflows.quality_score({"industry_group": "银行"})[0] is None
    assert workflows.quality_score({})[1]


def test_financial_quality_is_only_shared_with_ai_after_evidence_and_point_in_time_checks():
    financial_data = {
        "annual_net_profit": 80,
        "ttm_net_profit": 100,
        "consolidated_ttm_net_profit": 100,
        "adjusted_ttm_net_profit": 50,
        "operating_cash_flow_ttm": 60,
        "debt_ratio": 40,
        "debt_peer_percentile": 40,
        "debt_peer_count": 10,
        "unrestricted_cash": 90,
        "short_term_debt": 30,
        "industry_group": "software",
        "report_period": "2025-12-31",
        "announcement_at": "2026-03-30",
        "audit_opinion": "标准无保留意见",
    }
    review = SimpleNamespace(
        financial_data=financial_data,
        financial_status="passed",
        financial_source="annual report",
        financial_evidence="Verified against the company filing",
        financial_evidence_url="https://example.test/report",
    )

    result = workflows._financial_quality_input(review, "2026-11-09")
    future_result = workflows._financial_quality_input(
        SimpleNamespace(**{**vars(review), "financial_data": {**financial_data, "announcement_at": "2026-11-10"}}),
        "2026-11-09",
    )

    assert result["financial_quality_status"] == "verified"
    assert result["financial_quality_score"] == 52.5
    assert future_result["financial_quality_status"] == "unverified"
    assert future_result["financial_quality_score"] is None
    assert "财务数据晚于榜单信号日" in future_result["financial_quality_missing"]


def test_public_financial_prefill_can_only_create_a_provisional_score_without_liquidity_review():
    data = {
        "annual_net_profit": 80,
        "ttm_net_profit": 100,
        "consolidated_ttm_net_profit": 100,
        "adjusted_ttm_net_profit": 50,
        "operating_cash_flow_ttm": 60,
        "debt_ratio": 40,
        "debt_peer_percentile": 40,
        "debt_peer_count": 10,
        "unrestricted_cash": None,
        "short_term_debt": None,
        "industry_group": "software",
        "report_period": "2025-12-31",
        "announcement_at": "2026-03-30",
        "audit_opinion": "标准无保留意见",
        "source_metadata": {
            "signal_date": "2026-11-09",
            "secondary_provider": {
                "status": "matched",
                "report_period": "2025-12-31",
                "metrics": {"profit_difference_pct": 0, "debt_ratio_difference_pp": 0},
            },
        },
    }
    score, status, missing = workflows.provisional_quality_score(data, "2026-11-09")
    review = SimpleNamespace(
        financial_data=data,
        financial_status="needs_review",
        financial_source="AKShare / BaoStock",
        financial_evidence="Point-in-time public statement values; liquidity notes remain unchecked.",
        financial_evidence_url="https://example.test/report",
    )

    result = workflows._financial_quality_input(review, "2026-11-09")
    candidate = {"financial_quality_score": result["financial_quality_score"], "financial_quality_status": result["financial_quality_status"]}
    raw_score = {
        "symbol": "600000", "low_position_score": 20, "earnings_score": None,
        "trend_flow_score": 10, "risk_safety_score": 5, "total_score": None,
        "action": "review", "evidence": "provisional financial data",
    }
    finalized = workflows._finalize_candidate_score(raw_score, candidate)

    assert score == 52.5
    assert status == "provisional"
    assert set(missing) == {"unrestricted_cash", "short_term_debt"}
    assert result["financial_quality_status"] == "provisional"
    assert result["financial_quality_score"] == 52.5
    assert set(result["financial_quality_missing"]) >= {"unrestricted_cash", "short_term_debt"}
    assert finalized["earnings_score"] == 15.75
    assert finalized["total_score"] == 50.75
    assert not workflows._candidate_score_errors(finalized, candidate, admission_allowed=False)
    assert workflows.provisional_quality_score({**data, "industry_group": "银行Ⅱ"}, "2026-11-09")[1] == "special_model_required"
    for unqualified in ("标准无保留意见", "带强调事项段的无保留意见", "标准无保留审计意见"):
        assert workflows.provisional_quality_score({**data, "audit_opinion": unqualified}, "2026-11-09")[0] == 52.5
    for qualified in ("保留意见", "否定意见", "无法表示意见"):
        assert workflows.provisional_quality_score({**data, "audit_opinion": qualified}, "2026-11-09")[0] is None


def test_ai_earnings_score_uses_verified_quality_or_stays_blank():
    raw_score = {
        "symbol": "600000",
        "low_position_score": 20,
        "earnings_score": 30,
        "trend_flow_score": 10,
        "risk_safety_score": 5,
        "total_score": 65,
        "action": "review",
        "evidence": "fixture",
    }
    verified = {"financial_quality_status": "verified", "financial_quality_score": 80}
    missing = {"financial_quality_status": "unverified", "financial_quality_score": None}

    verified_score = workflows._finalize_candidate_score(raw_score, verified)
    missing_score = workflows._finalize_candidate_score(raw_score, missing)

    assert verified_score["earnings_score"] == 24
    assert verified_score["total_score"] == 59
    assert missing_score["earnings_score"] is None
    assert missing_score["total_score"] is None
    assert not workflows._candidate_score_errors(verified_score, verified, admission_allowed=False)
    assert not workflows._candidate_score_errors(missing_score, missing, admission_allowed=False)


def test_review_and_plan_gates_are_evidence_backed_and_coverage_strict():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        snapshot = LeftSideRankingSnapshot(
            id="snapshot-review",
            status="partial",
            phase="published",
            signal_date=date.today().isoformat(),
            coverage_status="unverified",
            parameters={"version": "test"},
        )
        item = LeftSideRankingItem(
            snapshot_id=snapshot.id,
            symbol="600000",
            name="示例科技",
            signal_close=10.0,
            pe_ttm=12.0,
            low_60=80,
            low_250=70,
            low_composite=75,
            pe_source="tencent",
            signal_date=date.today().isoformat(),
        )
        db.add_all([snapshot, item])
        db.commit()

        today = date.today().isoformat()
        complete_financials = {
            "annual_net_profit": 80,
            "ttm_net_profit": 100,
            "consolidated_ttm_net_profit": 100,
            "adjusted_ttm_net_profit": 75,
            "operating_cash_flow_ttm": 100,
            "debt_ratio": 40,
            "debt_peer_percentile": 50,
            "debt_peer_count": 12,
            "unrestricted_cash": 90,
            "short_term_debt": 30,
            "industry_group": "software",
            "report_period": "2025-12-31",
            "announcement_at": today,
            "audit_opinion": "标准无保留意见",
        }
        saved = workflows.update_review(db, snapshot.id, item.symbol, {
            "decision": "approve",
            "security_status": "normal",
            "security_trading_status": "trading",
            "security_checked_at": today,
            "security_valid_until": today,
            "security_source": "official_notice",
            "security_evidence": "risk status checked in test fixture",
            "pe_status": "verified",
            "pe_verified_value": 12.0,
            "pe_checked_at": today,
            "pe_source": "eastmoney quote",
            "pe_evidence_url": "https://quote.eastmoney.com/sh600000.html",
            "pe_evidence": "independent same-date PE evidence fixture",
            "financial_status": "passed",
            "financial_data": complete_financials,
            "financial_source": "reported_financial_statements",
            "financial_evidence": "financial evidence checked in test fixture",
            "event_status": "clear",
            "event_checked_at": today,
            "event_valid_until": today,
            "event_source": "exchange_notices",
            "event_evidence": "no unresolved material event in test fixture",
        }, actor="tester")
        assert saved["review_status"] == "approved"
        assert saved["quality_score"] is not None

        plan = workflows.create_plan(db, {
            "snapshot_id": snapshot.id,
            "symbol": item.symbol,
            "idempotency_key": "test-idempotency-key",
            "entry_band_pct": 0.01,
            "take_profit_rate": 0.03,
            "budget": 5000,
            "valid_until": (date.today() + timedelta(days=3)).isoformat(),
        }, actor="tester")
        assert plan["status"] == "pending_review"
        with pytest.raises(ValueError, match="覆盖未核实"):
            workflows.approve_plan(db, plan["id"], {"expected_version": plan["version"]}, actor="tester")


def test_coverage_verification_requires_matching_point_in_time_count_and_preserves_attestation():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        snapshot = LeftSideRankingSnapshot(
            id="snapshot-coverage",
            status="partial",
            phase="published",
            signal_date="2026-11-06",
            universe_total=3,
            excluded_st_count=1,
            fundamentals_checked=2,
            fundamentals_errors=0,
            pe_passed=1,
            history_checked=1,
            history_passed=1,
            history_errors=0,
            universe_stale=False,
            universe_catalogs={"CN": {"available": True}, "BJ": {"available": True}},
            coverage_status="unverified",
        )
        db.add(snapshot)
        db.commit()

        with pytest.raises(ValueError, match="数量不匹配"):
            workflows.verify_snapshot_coverage(db, snapshot.id, {
                "expected_total": 2,
                "as_of": "2026-11-06",
                "source": "交易所证券名录",
                "evidence_url": "https://www.example.com/official-list",
                "evidence": "fixture official count",
            }, actor="tester")
        assert snapshot.coverage_status == "unverified"

        result = workflows.verify_snapshot_coverage(db, snapshot.id, {
            "expected_total": 3,
            "as_of": "2026-11-06",
            "source": "交易所证券名录",
            "evidence_url": "https://www.example.com/official-list",
            "evidence": "fixture official count",
        }, actor="tester")
        assert result["operator_attested"] is True
        assert result["automatically_fetched_or_verified"] is False
        assert result["snapshot"]["status"] == "succeeded"
        assert result["snapshot"]["coverage_status"] == "verified"
        assert result["snapshot"]["coverage_checked_by"] == "tester"
        with pytest.raises(ValueError, match="不能覆盖"):
            workflows.verify_snapshot_coverage(db, snapshot.id, {
                "expected_total": 3,
                "as_of": "2026-11-06",
                "source": "another source",
                "evidence_url": "https://www.example.com/another-list",
                "evidence": "another fixture",
            }, actor="tester")


def test_pe_hard_gate_cannot_be_overridden_by_manual_decision():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        snapshot = LeftSideRankingSnapshot(id="snapshot-pe", status="partial", phase="published", coverage_status="unverified")
        item = LeftSideRankingItem(snapshot_id=snapshot.id, symbol="600001", name="样例公司", signal_close=10, pe_ttm=30, pe_source="tencent")
        db.add_all([snapshot, item])
        db.commit()
        result = workflows.update_review(db, snapshot.id, item.symbol, {"decision": "approve"}, actor="tester")
        assert result["review_status"] == "needs_review"
        assert "PE_TTM未通过硬条件" in result["review_note"]


def test_ai_report_validator_rejects_out_of_set_and_gate_bypass():
    candidate = {"symbol": "600000", "review_status": "pending"}
    report = {
        "market_judgment": {},
        "candidate_scores": [{
            "symbol": "999999",
            "low_position_score": 10,
            "earnings_score": 10,
            "trend_flow_score": 10,
            "risk_safety_score": 5,
            "total_score": 35,
            "action": "buy",
            "evidence": "fixture",
        }],
        "today_buy_list": ["600000"],
        "holdings_and_additions": {},
        "risks_and_discipline": {},
        "tomorrow_watch": {},
    }
    errors = workflows.validate_ai_report(report, {"600000"}, [candidate])
    assert any("输入集之外" in error for error in errors)
    assert any("不能进入买入清单" in error for error in errors)


def test_batched_ai_report_collects_every_candidate_without_a_single_large_score_response(monkeypatch):
    candidates = [{"symbol": f"600{index:03d}", "review_status": "pending"} for index in range(49)]
    calls = []

    async def fake_call(_client, _prompt, payload, *, max_tokens):
        calls.append((payload, max_tokens))
        if "top_candidates" in payload:
            return {
                "market_judgment": {"summary": "fixture"},
                "today_buy_list": [],
                "holdings_and_additions": {"summary": "no holdings data"},
                "risks_and_discipline": {"summary": "fixture"},
                "tomorrow_watch": {"summary": "fixture"},
            }
        return {"candidate_scores": [{
            "symbol": candidate["symbol"],
            "low_position_score": 10,
            "earnings_score": 10,
            "trend_flow_score": 10,
            "risk_safety_score": 5,
            "total_score": 35,
            "action": "review",
            "rationale": "fixture rationale",
            "evidence": "fixture evidence",
        } for candidate in payload["candidates"]]}

    monkeypatch.setattr(workflows, "_call_ai_json", fake_call)
    report, call_count = asyncio.run(workflows._generate_batched_ai_report(object(), {
        "snapshot_id": "snapshot-fixture",
        "signal_date": "2026-11-09",
        "parameters": {},
        "coverage_status": "unverified",
        "admission_allowed": False,
        "candidates": candidates,
        "data_boundary": "fixture",
    }))

    assert call_count == 8  # one overview and seven score batches
    assert [len(payload["candidates"]) for payload, _ in calls if "candidates" in payload] == [8, 8, 8, 8, 8, 8, 1]
    assert [max_tokens for _, max_tokens in calls] == [6000] * 7 + [4000]
    assert [score["symbol"] for score in report["candidate_scores"]] == [candidate["symbol"] for candidate in candidates]


def test_ai_report_json_repair_keeps_valid_model_values():
    class RepairClient:
        def __init__(self):
            self.responses = ['{"ok":true "score":35}', '{"ok":true,"score":35}']
            self.requests = []

        async def chat_multi(self, messages, **kwargs):
            self.requests.append((messages, kwargs))
            return self.responses.pop(0)

    client = RepairClient()
    result = asyncio.run(workflows._call_ai_json(client, "return JSON", {"fixture": True}, max_tokens=100))

    assert result == {"ok": True, "score": 35}
    assert len(client.requests) == 2
    assert client._left_side_json_repair_calls == 1
    assert client.requests[1][1]["response_format"] == {"type": "json_object"}


def test_batched_ai_report_retries_only_candidates_missing_from_a_batch(monkeypatch):
    candidates = [{"symbol": "600000", "review_status": "pending"}, {"symbol": "600001", "review_status": "pending"}]
    calls = []

    def score_for(candidate):
        return {
            "symbol": candidate["symbol"],
            "low_position_score": 10,
            "earnings_score": 10,
            "trend_flow_score": 10,
            "risk_safety_score": 5,
            "total_score": 35,
            "action": "review",
            "evidence": "fixture evidence",
        }

    async def fake_call(_client, _prompt, payload, *, max_tokens):
        calls.append(payload)
        if "top_candidates" in payload:
            return {
                "market_judgment": {"summary": "fixture"},
                "today_buy_list": [],
                "holdings_and_additions": {"summary": "no holdings data"},
                "risks_and_discipline": {"summary": "fixture"},
                "tomorrow_watch": {"summary": "fixture"},
            }
        if len(calls) == 1:
            return {"candidate_scores": [score_for(payload["candidates"][0])]}
        return {"candidate_scores": [score_for(payload["candidates"][0])]}

    monkeypatch.setattr(workflows, "_call_ai_json", fake_call)
    report, call_count = asyncio.run(workflows._generate_batched_ai_report(object(), {
        "snapshot_id": "snapshot-retry-fixture",
        "signal_date": "2026-11-09",
        "parameters": {},
        "coverage_status": "unverified",
        "admission_allowed": False,
        "candidates": candidates,
        "data_boundary": "fixture",
    }))

    assert call_count == 3
    assert [len(payload["candidates"]) for payload in calls[:2]] == [2, 1]
    assert [score["symbol"] for score in report["candidate_scores"]] == ["600000", "600001"]


def test_batched_ai_report_retries_candidate_with_incomplete_score(monkeypatch):
    candidate = {"symbol": "600000", "review_status": "pending"}
    calls = []

    async def fake_call(_client, _prompt, payload, *, max_tokens):
        calls.append(payload)
        if "top_candidates" in payload:
            return {
                "market_judgment": {"summary": "fixture"},
                "today_buy_list": [],
                "holdings_and_additions": {"summary": "no holdings data"},
                "risks_and_discipline": {"summary": "fixture"},
                "tomorrow_watch": {"summary": "fixture"},
            }
        if len(calls) == 1:
            return {"candidate_scores": [{"symbol": "600000"}]}
        return {"candidate_scores": [{
            "symbol": "600000",
            "low_position_score": 10,
            "earnings_score": 10,
            "trend_flow_score": 10,
            "risk_safety_score": 5,
            "total_score": 35,
            "action": "review",
            "evidence": "fixture evidence",
        }]}

    monkeypatch.setattr(workflows, "_call_ai_json", fake_call)
    report, call_count = asyncio.run(workflows._generate_batched_ai_report(object(), {
        "snapshot_id": "snapshot-invalid-score-fixture",
        "signal_date": "2026-11-09",
        "parameters": {},
        "coverage_status": "unverified",
        "admission_allowed": False,
        "candidates": [candidate],
        "data_boundary": "fixture",
    }))

    assert call_count == 3
    assert [len(payload["candidates"]) for payload in calls[:2]] == [1, 1]
    assert not workflows._candidate_score_errors(report["candidate_scores"][0], candidate, admission_allowed=False)


def test_independent_simulation_replays_entry_and_fixed_target_without_old_paper_trades(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        snapshot = LeftSideRankingSnapshot(
            id="snapshot-sim",
            status="succeeded",
            phase="published",
            signal_date="2026-01-01",
            coverage_status="verified",
        )
        item = LeftSideRankingItem(
            snapshot_id=snapshot.id,
            symbol="600000",
            name="示例科技",
            signal_date="2026-01-01",
            signal_close=10.0,
            pe_ttm=12.0,
            low_60=80,
            low_250=70,
            low_composite=75,
            pe_source="tencent",
        )
        review = LeftSideCandidateReview(
            snapshot_id=snapshot.id,
            symbol=item.symbol,
            name=item.name,
            security_status="normal",
            security_trading_status="trading",
            security_checked_at=date.today().isoformat(),
            security_valid_until=date.today().isoformat(),
            security_source="fixture",
            security_evidence="fixture evidence",
            pe_status="verified",
            pe_verified_value=12.0,
            pe_checked_at="2026-01-01",
            pe_source="eastmoney quote",
            pe_evidence_url="https://quote.eastmoney.com/sh600000.html",
            pe_evidence="same-date independent PE evidence fixture",
            financial_status="passed",
            financial_source="fixture",
            financial_evidence="fixture evidence",
            financial_data={
                "annual_net_profit": 80,
                "ttm_net_profit": 100,
                "consolidated_ttm_net_profit": 100,
                "adjusted_ttm_net_profit": 75,
                "operating_cash_flow_ttm": 100,
                "debt_ratio": 40,
                "debt_peer_percentile": 50,
                "debt_peer_count": 12,
                "unrestricted_cash": 90,
                "short_term_debt": 30,
                "industry_group": "software",
                "report_period": "2025-12-31",
                "announcement_at": "2026-03-30",
                "audit_opinion": "standard",
            },
            event_status="clear",
            event_checked_at=date.today().isoformat(),
            event_valid_until=date.today().isoformat(),
            event_source="fixture",
            event_evidence="no unresolved event",
            review_status="approved",
        )
        db.add_all([snapshot, item, review])
        db.commit()
        plan = workflows.create_plan(db, {
            "snapshot_id": snapshot.id,
            "symbol": item.symbol,
            "idempotency_key": "sim-test-plan-key",
            "budget": 5000,
            "valid_until": "2026-12-31",
        }, "tester")
        plan = workflows.approve_plan(db, plan["id"], {"expected_version": plan["version"]}, "tester")
        approved_plan = db.get(LeftSideConditionalPlan, plan["id"])
        approved_plan.approved_at = datetime(2026, 1, 1)
        db.commit()
        account = workflows.create_experiment_account(db, {
            "name": "fixture account",
            "starting_cash": 100000,
            "commission_rate": 0,
            "minimum_commission": 0,
            "stamp_tax_rate": 0,
            "transfer_fee_rate": 0,
        }, "tester")

        monkeypatch.setattr(workflows, "_latest_bars", lambda symbol: [
            SimpleNamespace(date="2026-01-02", open=10.0, high=10.2, low=9.9, close=10.1),
            SimpleNamespace(date="2026-01-05", open=10.1, high=10.4, low=10.0, close=10.3),
        ])
        latest_day = {"value": "2026-01-02"}
        monkeypatch.setattr(workflows, "latest_completed_trading_day", lambda _market: latest_day["value"])
        class Provider:
            def fundamentals(self, symbols, market):
                return [SimpleNamespace(pe_ttm=12.0, source="tencent")]
        monkeypatch.setattr(workflows, "get_market_data", lambda: Provider())

        live_account = workflows.run_experiment_day(db, account["id"], "tester", [plan["id"]])
        assert live_account["trades_created"] == 0
        db_account = db.get(workflows.LeftSideExperimentAccount, account["id"])
        db_account.created_at = datetime(2026, 1, 1)
        db.commit()
        entry = workflows.run_experiment_day(db, account["id"], "tester", [plan["id"]])
        assert entry["trades_created"] == 1
        assert entry["take_profit_exits"] == []
        latest_day["value"] = "2026-01-05"
        exit_result = workflows.run_experiment_day(db, account["id"], "tester", [])
        assert exit_result["trades_created"] == 1
        assert exit_result["take_profit_exits"] == [item.symbol]
        ledger = workflows.account_trades(db, account["id"], "tester")
        assert [trade["side"] for trade in reversed(ledger["trades"])] == ["buy", "sell"]
        assert ledger["account"]["cash"] == pytest.approx(100150)
        assert db.query(PaperTradingTrade).count() == 0


def test_auto_simulation_buys_only_scores_over_90_without_plan_approval(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        snapshot = LeftSideRankingSnapshot(
            id="snapshot-auto-sim",
            status="succeeded",
            phase="published",
            signal_date="2026-01-05",
            coverage_status="verified",
        )
        at_threshold = LeftSideRankingItem(
            snapshot_id=snapshot.id,
            symbol="600000",
            name="刚好90分",
            signal_date="2026-01-05",
            signal_close=10.0,
            pe_ttm=12.0,
            pe_source="tencent",
            risk_status="verified",
        )
        above_threshold = LeftSideRankingItem(
            snapshot_id=snapshot.id,
            symbol="600001",
            name="超过90分",
            signal_date="2026-01-05",
            signal_close=10.0,
            pe_ttm=12.0,
            pe_source="tencent",
            risk_status="verified",
        )
        report = LeftSideAIReport(
            id="report-auto-sim",
            snapshot_id=snapshot.id,
            status="succeeded",
            report_version="left-side-ai-v6",
            prompt_version=workflows._AI_REPORT_PROMPT_VERSION,
            input_fingerprint="auto-simulation-fixture",
            input_symbols=[at_threshold.symbol, above_threshold.symbol],
            report={"candidate_scores": [
                {"symbol": at_threshold.symbol, "name": at_threshold.name, "total_score": 90},
                {"symbol": above_threshold.symbol, "name": above_threshold.name, "total_score": 92},
            ]},
            validation_status="passed",
        )
        db.add_all([snapshot, at_threshold, above_threshold, report])
        db.commit()
        account = workflows.create_experiment_account(db, {
            "name": "automatic fixture",
            "starting_cash": 100000,
            "commission_rate": 0,
            "minimum_commission": 0,
            "stamp_tax_rate": 0,
            "transfer_fee_rate": 0,
        }, "tester")
        account_row = db.get(workflows.LeftSideExperimentAccount, account["id"])
        account_row.created_at = datetime(2026, 1, 5)
        db.commit()

        monkeypatch.setattr(workflows, "latest_completed_trading_day", lambda _market: "2026-01-06")
        monkeypatch.setattr(workflows, "_latest_bars", lambda symbol: [
            SimpleNamespace(date="2026-01-06", open=10.0, high=10.2, low=9.9, close=10.1, source="fixture")
        ])
        monkeypatch.setattr(rankings, "visible_ranking_query", lambda _db, _snapshot_id: ([], []))

        def risk_gate(_db, snapshot_id, symbol, *, require_approval=True):
            assert snapshot_id == snapshot.id
            assert require_approval is False
            item = db.query(LeftSideRankingItem).filter_by(snapshot_id=snapshot_id, symbol=symbol).one()
            return SimpleNamespace(financial_data={"industry_group": "software"}, review_status="needs_review"), item

        monkeypatch.setattr(workflows, "_review_gate", risk_gate)
        result = workflows.run_auto_experiment_day(db, account["id"], "tester")

        trades = db.query(LeftSideExperimentTrade).filter_by(account_id=account["id"]).all()
        assert result["signal_summary"]["scored_candidates"] == 2
        assert result["signal_summary"]["score_qualified_candidates"] == 1
        assert result["signal_summary"]["risk_qualified_candidates"] == 1
        assert result["buys_created"] == 1
        assert [(trade.symbol, trade.side, trade.plan_id) for trade in trades] == [(above_threshold.symbol, "buy", None)]
        assert trades[0].quantity == 500
        assert trades[0].gross_amount <= 5000


def test_auto_simulation_creates_cash_nav_baseline_when_no_candidate_qualifies(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        account = workflows.create_experiment_account(db, {
            "name": "cash baseline fixture",
            "starting_cash": 100000,
            "commission_rate": 0,
            "minimum_commission": 0,
            "stamp_tax_rate": 0,
            "transfer_fee_rate": 0,
        }, "tester")
        account_row = db.get(workflows.LeftSideExperimentAccount, account["id"])
        account_row.created_at = datetime(2026, 12, 16)
        db.commit()
        monkeypatch.setattr(workflows, "latest_completed_trading_day", lambda _market: "2026-12-16")

        result = workflows.run_auto_experiment_day(db, account["id"], "tester")
        snapshot = db.query(LeftSideExperimentEquitySnapshot).filter_by(account_id=account["id"]).one()
        ledger = workflows.account_trades(db, account["id"], "tester")

        assert result["buys_created"] == 0
        assert result["signal_summary"]["score_qualified_candidates"] == 0
        assert snapshot.trading_date == "2026-12-16"
        assert snapshot.total_equity == pytest.approx(100000)
        assert snapshot.valuation_complete is True
        assert ledger["valuation"]["max_drawdown_pct"] == 0
        assert ledger["valuation"]["drawdown_snapshot_count"] == 1


def test_live_pe_addition_uses_current_quote_and_executes_only_once(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        account = workflows.create_experiment_account(db, {
            "name": "live PE add fixture",
            "starting_cash": 100000,
            "commission_rate": 0.0003,
            "minimum_commission": 5,
            "stamp_tax_rate": 0.001,
            "transfer_fee_rate": 0.00001,
        }, "tester")
        account_row = db.get(workflows.LeftSideExperimentAccount, account["id"])
        account_row.status = "active"
        position = LeftSideExperimentPosition(
            account_id=account_row.id,
            symbol="600000",
            name="实时估值测试",
            industry="banking",
            status="open",
            quantity=500,
            entry_price=10,
            entry_fee=5,
            take_profit_price=10.3,
            strategy_version="left-side-auto-v1|snapshot=snapshot-pe-add",
            opened_at=datetime(2026, 12, 17),
        )
        db.add(position)
        db.commit()

        quote = {
            "symbol": "600000",
            "current_price": 8.9,
            "pe_ratio": 10.5,
            "quote_date": "2026-12-18",
            "source_timestamp": "2026-12-18T01:59:00+00:00",
            "source": "tencent",
        }
        monkeypatch.setattr(
            "src.platform.marketdata.marketdata_client.md_quote_rows",
            lambda symbols, market: [quote] if symbols == ["600000"] and market == "CN" else [],
        )
        now = datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc)

        result = workflows.monitor_live_experiment_additions(db, now=now)
        refreshed_position = db.get(LeftSideExperimentPosition, position.id)
        trades = db.query(LeftSideExperimentTrade).filter_by(position_id=position.id, side="buy").all()

        assert result["trades_created"] == 1
        assert result["quotes_checked"] == 1
        assert len(trades) == 1
        assert trades[0].reason == "automatic_live_pe_loss_add_once"
        assert trades[0].price == pytest.approx(8.9)
        assert trades[0].quantity == 500
        assert trades[0].quote_source == "tencent"
        assert refreshed_position.quantity == 1000
        assert refreshed_position.entry_price == pytest.approx(9.45)
        assert refreshed_position.take_profit_price == pytest.approx(9.7335)

        repeated = workflows.monitor_live_experiment_additions(db, now=now)
        assert repeated["trades_created"] == 0
        assert db.query(LeftSideExperimentTrade).filter_by(position_id=position.id, side="buy").count() == 1


def test_live_pe_addition_requires_loss_strictly_greater_than_current_pe(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        account = workflows.create_experiment_account(db, {
            "name": "live PE boundary fixture",
            "starting_cash": 100000,
            "commission_rate": 0,
            "minimum_commission": 0,
            "stamp_tax_rate": 0,
            "transfer_fee_rate": 0,
        }, "tester")
        account_row = db.get(workflows.LeftSideExperimentAccount, account["id"])
        account_row.status = "active"
        position = LeftSideExperimentPosition(
            account_id=account_row.id,
            symbol="600000",
            name="实时估值边界测试",
            status="open",
            quantity=500,
            entry_price=10,
            entry_fee=0,
            take_profit_price=10.3,
            strategy_version="left-side-auto-v1|snapshot=snapshot-pe-boundary",
            opened_at=datetime(2026, 12, 17),
        )
        db.add(position)
        db.commit()

        quote = {
            "symbol": "600000",
            "current_price": 9.0,
            "pe_ratio": 10.0,
            "quote_date": "2026-12-18",
            "source_timestamp": "2026-12-18T01:59:00+00:00",
            "source": "tencent",
        }
        monkeypatch.setattr(
            "src.platform.marketdata.marketdata_client.md_quote_rows",
            lambda _symbols, _market: [quote],
        )
        result = workflows.monitor_live_experiment_additions(
            db,
            now=datetime(2026, 12, 18, 2, 0, tzinfo=timezone.utc),
        )

        assert result["trades_created"] == 0
        assert db.query(LeftSideExperimentTrade).filter_by(position_id=position.id).count() == 0


def test_reset_left_side_simulation_clears_only_selected_account_ledger():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        account = workflows.create_experiment_account(db, {
            "name": "reset fixture",
            "starting_cash": 100000,
            "commission_rate": 0.0003,
            "minimum_commission": 5,
            "stamp_tax_rate": 0.001,
            "transfer_fee_rate": 0.00001,
        }, "tester")
        row = db.get(workflows.LeftSideExperimentAccount, account["id"])
        row.status = "paused"
        row.cash = 95000
        row.last_simulated_date = "2026-01-06"
        row.config = {**row.config, "left_side_notifications": {"enabled": True, "channel_ids": [1]}}
        position = LeftSideExperimentPosition(
            account_id=row.id,
            symbol="600000",
            name="fixture",
            industry="banking",
            status="open",
            quantity=500,
            entry_price=10,
            entry_fee=5,
            take_profit_price=10.3,
            opened_at=datetime(2026, 1, 6),
        )
        db.add(position)
        db.flush()
        db.add_all([
            LeftSideExperimentTrade(
                account_id=row.id,
                position_id=position.id,
                symbol="600000",
                side="buy",
                quantity=500,
                price=10,
                gross_amount=5000,
                fees=5,
                reason="fixture",
                idempotency_key="reset-fixture-buy",
            ),
            LeftSideExperimentEquitySnapshot(
                account_id=row.id,
                trading_date="2026-01-06",
                cash=95000,
                market_value=5000,
                total_equity=100000,
                valuation_complete=True,
            ),
        ])
        db.commit()

        result = workflows.reset_experiment_account(db, row.id, "tester")
        assert result["ok"] is True
        assert result["account"]["cash"] == pytest.approx(100000)
        assert result["account"]["last_simulated_date"] == ""
        assert result["account"]["status"] == "paused"
        assert result["account"]["config"]["left_side_notifications"] == {"enabled": True, "channel_ids": [1]}
        assert db.query(LeftSideExperimentPosition).filter_by(account_id=row.id).count() == 0
        assert db.query(LeftSideExperimentTrade).filter_by(account_id=row.id).count() == 0
        assert db.query(LeftSideExperimentEquitySnapshot).filter_by(account_id=row.id).count() == 0


def test_left_side_notification_preferences_are_account_scoped_and_validate_channels():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        account = workflows.create_experiment_account(db, {
            "name": "notify fixture",
            "starting_cash": 100000,
            "commission_rate": 0,
            "minimum_commission": 0,
            "stamp_tax_rate": 0,
            "transfer_fee_rate": 0,
        }, "tester")
        with pytest.raises(ValueError, match="通知渠道或设置一个系统默认渠道"):
            notifications.update_settings(db, account["id"], "tester", enabled=True, channel_ids=[])
        channel = NotifyChannel(name="fixture channel", type="bark", config={}, enabled=True, is_default=True)
        db.add(channel)
        db.commit()

        saved = notifications.update_settings(
            db,
            account["id"],
            "tester",
            enabled=True,
            channel_ids=[channel.id, channel.id],
        )
        assert saved["enabled"] is True
        assert saved["channel_ids"] == [channel.id]
        assert [item["id"] for item in saved["channels"]] == [channel.id]
        with pytest.raises(ValueError, match="不存在或已停用"):
            notifications.update_settings(db, account["id"], "tester", enabled=True, channel_ids=[999])
        with pytest.raises(ValueError, match="模拟账户不存在"):
            notifications.get_settings(db, account["id"], "other-user")


def _seed_backtest(db, *, hold_past_target: bool = False):
    from src.platform.scheduling.trading_calendar import is_trading_day

    dates = []
    current = date(2026, 1, 5)
    while len(dates) < 30:
        if is_trading_day("CN", current):
            dates.append(current.isoformat())
        current += timedelta(days=1)
    snapshots = []
    for index, signal_day in enumerate(dates):
        snapshot = LeftSideRankingSnapshot(
            id=f"snapshot-bt-{index:02d}",
            status="succeeded",
            phase="published",
            signal_date=signal_day,
            universe_total=1,
            excluded_st_count=0,
            fundamentals_checked=1,
            fundamentals_errors=0,
            pe_passed=1,
            history_checked=1,
            history_passed=1,
            history_errors=0,
            universe_stale=False,
            universe_catalogs={"CN": {"available": True}, "BJ": {"available": True}},
            coverage_status="verified",
            coverage_expected_total=1,
            coverage_source="fixture exchange catalog",
            coverage_evidence_url="https://www.example.com/official-list",
            coverage_evidence="synthetic point-in-time coverage fixture",
            coverage_as_of=signal_day,
            coverage_checked_at=f"{signal_day}T02:00:00+00:00",
            coverage_checked_by="tester",
        )
        snapshots.append(snapshot)
        db.add(snapshot)
        opening, high, close = 10.0, 10.2, 10.0
        if index == 2 and not hold_past_target:
            opening, high, close = 10.1, 10.4, 10.3
        if index == 2 and hold_past_target:
            opening, high, close = 10.1, 10.2, 10.1
        db.add(LeftSideRankingItem(
            snapshot_id=snapshot.id,
            symbol="600000",
            name="示例科技",
            signal_date=signal_day,
            signal_open=opening,
            signal_high=high,
            signal_low=9.8,
            signal_close=close,
            pe_ttm=12.0,
            low_60=80,
            low_250=70,
            low_composite=75,
            pe_source="tencent",
        ))

    signal_day = dates[0]
    review = LeftSideCandidateReview(
        snapshot_id=snapshots[0].id,
        symbol="600000",
        name="示例科技",
        security_status="normal",
        security_trading_status="trading",
        security_checked_at=signal_day,
        security_valid_until=dates[-1],
        security_source="fixture official source",
        security_evidence="normal status fixture",
        pe_status="verified",
        pe_verified_value=12.0,
        pe_checked_at=signal_day,
        pe_source="eastmoney quote",
        pe_evidence_url="https://quote.eastmoney.com/sh600000.html",
        pe_evidence="independent same-date PE fixture",
        financial_status="passed",
        financial_source="fixture financial statements",
        financial_evidence="financial quality fixture",
        financial_data={
            "annual_net_profit": 80,
            "ttm_net_profit": 100,
            "consolidated_ttm_net_profit": 100,
            "adjusted_ttm_net_profit": 75,
            "operating_cash_flow_ttm": 100,
            "debt_ratio": 40,
            "debt_peer_percentile": 50,
            "debt_peer_count": 12,
            "unrestricted_cash": 90,
            "short_term_debt": 30,
            "industry_group": "software",
            "report_period": "2025-12-31",
            "announcement_at": signal_day,
            "audit_opinion": "standard",
        },
        event_status="clear",
        event_checked_at=signal_day,
        event_valid_until=dates[-1],
        event_source="fixture exchange notices",
        event_evidence="no unresolved event fixture",
        review_status="approved",
        version=1,
        created_at=datetime.combine(date.fromisoformat(signal_day), datetime.min.time()) + timedelta(hours=5),
        updated_at=datetime.combine(date.fromisoformat(signal_day), datetime.min.time()) + timedelta(hours=5),
    )
    db.add(review)
    db.add(LeftSideConditionalPlan(
        id="plan-bt-1",
        idempotency_key="backtest-fixture-plan-key",
        snapshot_id=snapshots[0].id,
        symbol="600000",
        name="示例科技",
        industry="software",
        status="approved",
        entry_low=9.9,
        entry_high=10.1,
        budget=5000,
        quantity=None,
        take_profit_rate=0.03,
        target_price=10.3,
        valid_until=dates[-1],
        approved_at=datetime.combine(date.fromisoformat(signal_day), datetime.min.time()) + timedelta(hours=5),
        created_at=datetime.combine(date.fromisoformat(signal_day), datetime.min.time()) + timedelta(hours=4),
    ))
    db.commit()
    return snapshots


def test_portfolio_backtest_replays_only_persisted_approved_plans_and_suppresses_missing_marks():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        snapshots = _seed_backtest(db)
        config = {
            "starting_cash": 100000,
            "commission_rate": 0,
            "minimum_commission": 0,
            "stamp_tax_rate": 0,
            "transfer_fee_rate": 0,
        }
        result = backtesting.run_backtest(db, [row.id for row in snapshots], config, "tester")
        assert result["status"] == "succeeded"
        assert result["result"]["performance_valid"] is True
        assert result["result"]["summary"]["closed_trades"] == 1
        assert result["result"]["summary"]["realized_pnl"] == 150
        assert result["result"]["summary"]["total_return_pct"] == pytest.approx(0.15)

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        snapshots = _seed_backtest(db, hold_past_target=True)
        db.query(LeftSideRankingItem).filter_by(snapshot_id=snapshots[3].id, symbol="600000").delete()
        db.commit()
        result = backtesting.run_backtest(db, [row.id for row in snapshots], config, "tester")
        assert result["status"] == "partial"
        assert result["result"]["performance_valid"] is False
        assert result["result"]["summary"] is None
        assert result["result"]["data_gap"]["symbols"] == ["600000"]


def _consensus_bars(count: int) -> list[SimpleNamespace]:
    """造 count 根日期唯一、收盘价单调下行的日线:末根即历史最低。"""
    start = date(2020, 1, 1)
    return [
        SimpleNamespace(
            date=(start + timedelta(days=index)).isoformat(),
            close=2000.0 - index,
            open=2000.0 - index,
            high=2001.0 - index,
            low=1999.0 - index,
            volume=1.0,
        )
        for index in range(count)
    ]


def test_collect_consensus_runs_symbols_concurrently(monkeypatch):
    """一致预期阶段逐只串行时是全扫描最慢的一段,应并发执行。"""
    monkeypatch.setattr(rankings, "_update_snapshot", lambda *a, **k: None)
    monkeypatch.setitem(rankings.PARAMETERS, "consensus_workers", 4)

    active = 0
    peak = 0
    guard = threading.Lock()

    class _Provider:
        def consensus(self, symbol, *, market="CN"):
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(peak, active)
            time.sleep(0.05)
            with guard:
                active -= 1
            return [_forecast(2026, 5.0, 10), _forecast(2027, 6.0, 10), _forecast(2028, 7.0, 10)]

    results = [{"symbol": f"60000{index}", "signal_close": 100.0} for index in range(8)]
    out, errors = rankings._collect_consensus(
        _Provider(), results, "2026-11-12", snapshot_id="snap-1"
    )

    assert errors == 0
    assert len(out) == 8
    assert peak > 1, f"应并发执行,实际峰值并发 {peak}"
    assert out["600000"]["forward_pe"] == pytest.approx(20.0, abs=0.01)


def test_collect_consensus_isolates_single_symbol_failure(monkeypatch):
    """单只标的取数失败只计入 errors,其余标的仍应产出结果。"""
    monkeypatch.setattr(rankings, "_update_snapshot", lambda *a, **k: None)

    class _Provider:
        def consensus(self, symbol, *, market="CN"):
            if symbol == "600001":
                raise RuntimeError("ths unavailable")
            return [_forecast(2026, 5.0, 10)]

    results = [
        {"symbol": "600000", "signal_close": 100.0},
        {"symbol": "600001", "signal_close": 100.0},
        {"symbol": "600002", "signal_close": 100.0},
    ]
    out, errors = rankings._collect_consensus(
        _Provider(), results, "2026-11-12", snapshot_id="snap-1"
    )

    assert errors == 1
    assert set(out) == {"600000", "600002"}
    assert out["600000"]["forward_pe"] == pytest.approx(20.0, abs=0.01)


def test_collect_consensus_aborts_on_cancel(monkeypatch):
    """取消事件置位后应中断整段一致预期,不再继续等剩余标的。"""
    monkeypatch.setattr(rankings, "_update_snapshot", lambda *a, **k: None)
    cancel_event = threading.Event()
    cancel_event.set()

    class _Provider:
        def consensus(self, symbol, *, market="CN"):
            return [_forecast(2026, 5.0, 10)]

    results = [{"symbol": f"60000{index}", "signal_close": 100.0} for index in range(4)]
    with pytest.raises(InterruptedError):
        rankings._collect_consensus(
            _Provider(), results, "2026-11-12", snapshot_id="snap-1", cancel_event=cancel_event
        )


def test_collect_risk_verification_sets_status_per_symbol(monkeypatch):
    """自动风险核验阶段按标的落状态: 通过/risk/失败均不中断快照。"""
    from src.modules.strategy.left_side import verification

    monkeypatch.setattr(rankings, "_update_snapshot", lambda *a, **k: None)
    monkeypatch.setitem(rankings.PARAMETERS, "risk_workers", 4)

    def make_patch(pe_status="verified", security="normal", trading="trading"):
        return {
            "pe_status": pe_status,
            "security_status": security,
            "security_trading_status": trading,
        }

    def fake_verify(symbol, signal_date, observed_pe, observed_source, *, security_status_record=None, security_status_error=""):
        if symbol == "600001":
            return {"patch": make_patch(pe_status="conflict"), "checks": [{"key": "pe", "status": "conflict", "message": "偏差"}], "checked_at": "2026-11-12T10:00:00", "source": "BaoStock"}
        if symbol == "600002":
            raise RuntimeError("baostock unavailable")
        if symbol == "600003":
            return {"patch": make_patch(security="suspended", trading="suspended"), "checks": [], "checked_at": "2026-11-12T10:00:00", "source": "BaoStock"}
        return {"patch": make_patch(), "checks": [{"key": "pe", "status": "verified", "message": "ok"}], "checked_at": "2026-11-12T10:00:00", "source": "BaoStock"}

    monkeypatch.setattr(verification, "verify_candidate", fake_verify)
    results = [
        {"symbol": "600000", "pe_ttm": 20.0, "pe_source": "tencent"},
        {"symbol": "600001", "pe_ttm": 20.0, "pe_source": "tencent"},
        {"symbol": "600002", "pe_ttm": 20.0, "pe_source": "tencent"},
        {"symbol": "600003", "pe_ttm": 20.0, "pe_source": "tencent"},
    ]
    risk_by_symbol, risk_errors = rankings._collect_risk_verification(
        results, "2026-11-12", snapshot_id="snap-1"
    )

    assert risk_errors == 1
    assert risk_by_symbol["600000"]["risk_status"] == "verified"
    assert risk_by_symbol["600001"]["risk_status"] == "risk"
    assert risk_by_symbol["600002"]["risk_status"] == "unknown"
    assert risk_by_symbol["600003"]["risk_status"] == "risk"
    assert risk_by_symbol["600000"]["risk_source"] == "BaoStock"


def test_collect_risk_verification_aborts_on_cancel(monkeypatch):
    monkeypatch.setattr(rankings, "_update_snapshot", lambda *a, **k: None)
    cancel_event = threading.Event()
    cancel_event.set()
    results = [{"symbol": f"60000{index}", "pe_ttm": 20.0, "pe_source": "tencent"} for index in range(4)]
    with pytest.raises(InterruptedError):
        rankings._collect_risk_verification(
            results, "2026-11-12", snapshot_id="snap-1", cancel_event=cancel_event
        )


@pytest.mark.parametrize("patch, expected", [
    ({"pe_status": "verified", "security_status": "normal", "security_trading_status": "trading"}, "verified"),
    ({"pe_status": "conflict", "security_status": "normal", "security_trading_status": "trading"}, "risk"),
    ({"pe_status": "verified", "security_status": "st", "security_trading_status": "trading"}, "risk"),
    ({"pe_status": "verified", "security_status": "normal", "security_trading_status": "suspended"}, "risk"),
    ({"pe_status": "unknown", "security_status": "unknown", "security_trading_status": "unknown"}, "unknown"),
])
def test_summarize_risk_status_reduces_patch_to_badge(patch, expected):
    from src.modules.strategy.left_side.verification import summarize_risk_status

    assert summarize_risk_status(patch) == expected


def test_observation_metrics_read_parameter_windows_and_weights():
    """PARAMETERS 里的窗口/权重/PE 上限必须真的生效,不能只是摆设。"""
    bars = _consensus_bars(300)
    metrics = rankings.calculate_observation_metrics(
        bars,
        15.0,
        history_windows=(60, 250),
        drawdown_windows=(5,),
        pe_max_exclusive=50.0,
        low_weights={"pe": 0.5, "low_60": 0.3, "low_250": 0.2},
    )

    assert metrics is not None
    assert metrics["low_60"] == pytest.approx(100.0)  # 300 根单调下行,前 60 根都高于当前
    assert metrics["low_250"] == pytest.approx(100.0)
    assert "low_1000" not in metrics  # 不在请求的窗口里,不产出该键
    assert metrics["drawdown_5"] == pytest.approx(100.0 * 4 / 1705, abs=1e-6)
    assert "drawdown_10" not in metrics
    # 50 上限下 PE 15 → value_score 70;low_60=low_250=100 → 0.5*70+0.3*100+0.2*100 = 85
    assert metrics["low_composite"] == pytest.approx(85.0)


def test_observation_metrics_drop_composite_when_60_or_250_window_removed():
    """综合分口径固定依赖 60/250 日低位;窗口缺任一个时宁可为 None,不换口径。"""
    bars = _consensus_bars(300)
    metrics = rankings.calculate_observation_metrics(
        bars, 15.0, history_windows=(20, 60), drawdown_windows=(5,)
    )

    assert metrics is not None
    assert metrics["low_60"] == pytest.approx(100.0)
    assert "low_250" not in metrics
    assert metrics["low_composite"] is None


def test_observation_metrics_default_parameters_match_documented_weights():
    """默认参数必须与既有口径完全一致:PE 上限 30、权重 20/40/40、窗口 60/250/1000。"""
    assert rankings.PARAMETERS["pe_min_exclusive"] == 0
    assert rankings.PARAMETERS["pe_max_exclusive"] == 30
    assert rankings.PARAMETERS["low_weights"] == {"pe": 0.20, "low_60": 0.40, "low_250": 0.40}
    assert rankings.PARAMETERS["history_windows"] == [60, 250, 1000]
    assert rankings.PARAMETERS["drawdown_windows"] == [10, 30, 90]
    assert rankings.PARAMETERS["consensus_workers"] >= 1

    bars = _consensus_bars(1100)
    metrics = rankings.calculate_observation_metrics(bars, 15.0)

    assert metrics is not None
    assert metrics["low_60"] == pytest.approx(100.0)
    assert metrics["low_1000"] == pytest.approx(100.0)
    assert metrics["drawdown_90"] == pytest.approx(100.0 * 89 / 990, abs=1e-6)
    # value_score = 100*(30-15)/30 = 50; 0.2*50 + 0.4*100 + 0.4*100 = 90
    assert metrics["low_composite"] == pytest.approx(90.0)
