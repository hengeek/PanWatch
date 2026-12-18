"""Regression coverage for databases created before the latest left-side fields."""

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from src.modules.strategy.left_side import rankings
from src.platform.persistence.database import Base
from src.platform.persistence.migrations import (
    _m147_left_side_snapshot_counters_and_pe_observation,
    _m149_left_side_pe_percentile,
    _m150_left_side_consensus,
    _m161_left_side_score_data,
)
from src.platform.persistence.models import LeftSideCandidateReview, LeftSideRankingItem, LeftSideRankingSnapshot


def test_m147_repairs_existing_left_side_tables_and_preserves_rows():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add_all([
                LeftSideRankingSnapshot(
                    id="legacy-snapshot",
                    status="partial",
                    phase="published",
                    message="preserve this snapshot",
                    signal_date="2026-11-09",
                ),
                LeftSideRankingItem(
                    snapshot_id="legacy-snapshot",
                    symbol="600000",
                    name="legacy candidate",
                    signal_close=10,
                    pe_ttm=12,
                    pe_source="fixture",
                ),
            ])
            db.commit()

        # Recreate the real pre-v147 schema: populated tables without these fields.
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE left_side_ranking_snapshots DROP COLUMN fundamentals_errors"))
            conn.execute(text("ALTER TABLE left_side_ranking_snapshots DROP COLUMN history_errors"))
            conn.execute(text("ALTER TABLE left_side_ranking_items DROP COLUMN pe_observed_at"))
            _m147_left_side_snapshot_counters_and_pe_observation(conn)
            _m147_left_side_snapshot_counters_and_pe_observation(conn)

        inspector = inspect(engine)
        assert {"fundamentals_errors", "history_errors"} <= {
            column["name"] for column in inspector.get_columns("left_side_ranking_snapshots")
        }
        assert "pe_observed_at" in {
            column["name"] for column in inspector.get_columns("left_side_ranking_items")
        }

        with Session(engine) as db:
            snapshot = db.query(LeftSideRankingSnapshot).filter_by(id="legacy-snapshot").one()
            item = db.query(LeftSideRankingItem).filter_by(snapshot_id="legacy-snapshot").one()
            serialized = rankings.serialize_snapshot(snapshot)
            assert snapshot.message == "preserve this snapshot"
            assert snapshot.fundamentals_errors == 0
            assert snapshot.history_errors == 0
            assert item.symbol == "600000"
            assert item.pe_observed_at == ""
            assert serialized["snapshot_id"] == "legacy-snapshot"
    finally:
        engine.dispose()


def test_m150_adds_consensus_fields_to_items_and_reviews_idempotently():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add_all([
                LeftSideRankingSnapshot(id="legacy-snapshot", status="partial", signal_date="2026-11-09"),
                LeftSideRankingItem(
                    snapshot_id="legacy-snapshot", symbol="600000", name="legacy candidate",
                    signal_close=10, pe_ttm=12, pe_source="fixture",
                ),
                LeftSideCandidateReview(snapshot_id="legacy-snapshot", symbol="600000", name="legacy candidate"),
            ])
            db.commit()

        item_columns = ("forward_pe", "peg", "consensus_eps", "consensus_year", "analyst_count", "consensus_source", "consensus_observed_at")
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE left_side_ranking_snapshots DROP COLUMN consensus_checked"))
            conn.execute(text("ALTER TABLE left_side_ranking_snapshots DROP COLUMN consensus_errors"))
            for table in ("left_side_ranking_items", "left_side_candidate_reviews"):
                for column in item_columns:
                    conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
            _m150_left_side_consensus(conn)
            _m150_left_side_consensus(conn)

        inspector = inspect(engine)
        assert {"consensus_checked", "consensus_errors"} <= {
            column["name"] for column in inspector.get_columns("left_side_ranking_snapshots")
        }
        for table in ("left_side_ranking_items", "left_side_candidate_reviews"):
            assert set(item_columns) <= {column["name"] for column in inspector.get_columns(table)}

        with Session(engine) as db:
            snapshot = db.query(LeftSideRankingSnapshot).filter_by(id="legacy-snapshot").one()
            item = db.query(LeftSideRankingItem).filter_by(snapshot_id="legacy-snapshot").one()
            review = db.query(LeftSideCandidateReview).filter_by(snapshot_id="legacy-snapshot").one()
            assert snapshot.consensus_checked == 0
            assert snapshot.consensus_errors == 0
            for row in (item, review):
                assert row.forward_pe is None
                assert row.peg is None
                assert row.consensus_eps is None
                assert row.consensus_year is None
                assert row.analyst_count is None
                assert row.consensus_source == ""
                assert row.consensus_observed_at == ""
    finally:
        engine.dispose()


def test_m149_adds_valuation_percentile_fields_idempotently():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add_all([
                LeftSideRankingSnapshot(id="legacy-snapshot", status="partial", signal_date="2026-11-09"),
                LeftSideRankingItem(
                    snapshot_id="legacy-snapshot",
                    symbol="600000",
                    name="legacy candidate",
                    signal_close=10,
                    pe_ttm=12,
                    pe_source="fixture",
                ),
            ])
            db.commit()

        with engine.begin() as conn:
            for column in ("valuation_checked", "valuation_errors", "pe_percentile_passed", "pe_percentile_missing", "valuation_coverage"):
                conn.execute(text(f"ALTER TABLE left_side_ranking_snapshots DROP COLUMN {column}"))
            for column in (
                "pe_percentile", "pe_percentile_window", "pe_percentile_samples", "pe_percentile_status",
                "pe_history_start", "pe_history_observed_at", "pe_history_value", "pe_history_source",
            ):
                conn.execute(text(f"ALTER TABLE left_side_ranking_items DROP COLUMN {column}"))
            _m149_left_side_pe_percentile(conn)
            _m149_left_side_pe_percentile(conn)

        inspector = inspect(engine)
        assert {
            "valuation_checked", "valuation_errors", "pe_percentile_passed",
            "pe_percentile_missing", "valuation_coverage",
        } <= {column["name"] for column in inspector.get_columns("left_side_ranking_snapshots")}
        assert {
            "pe_percentile", "pe_percentile_window", "pe_percentile_samples", "pe_percentile_status",
            "pe_history_start", "pe_history_observed_at", "pe_history_value", "pe_history_source",
        } <= {column["name"] for column in inspector.get_columns("left_side_ranking_items")}

        with Session(engine) as db:
            snapshot = db.query(LeftSideRankingSnapshot).filter_by(id="legacy-snapshot").one()
            item = db.query(LeftSideRankingItem).filter_by(snapshot_id="legacy-snapshot").one()
            assert snapshot.valuation_checked == 0
            assert snapshot.valuation_errors == 0
            assert snapshot.pe_percentile_passed == 0
            assert snapshot.pe_percentile_missing == 0
            assert snapshot.valuation_coverage == {}
            assert item.pe_percentile is None
            assert item.pe_percentile_status == "pending"
            assert item.pe_history_start == ""
            assert item.pe_history_source == ""
            serialized = rankings.serialize_snapshot(snapshot)
            assert serialized["valuation_checked"] == 0
            assert serialized["valuation_errors"] == 0
            assert serialized["pe_percentile_passed"] == 0
            assert serialized["pe_percentile_missing"] == 0
            assert serialized["valuation_coverage"] == {}
    finally:
        engine.dispose()


def test_m161_adds_snapshot_score_data_idempotently():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add(LeftSideRankingSnapshot(id="legacy-snapshot", status="partial", signal_date="2026-11-09"))
            db.add(LeftSideRankingItem(
                snapshot_id="legacy-snapshot", symbol="600000", name="legacy candidate",
                signal_close=10, pe_ttm=12,
            ))
            db.commit()

        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE left_side_ranking_items DROP COLUMN score_data"))
            _m161_left_side_score_data(conn)
            _m161_left_side_score_data(conn)

        assert "score_data" in {column["name"] for column in inspect(engine).get_columns("left_side_ranking_items")}
        with Session(engine) as db:
            item = db.query(LeftSideRankingItem).filter_by(snapshot_id="legacy-snapshot").one()
            assert item.symbol == "600000"
            assert item.score_data == {}
    finally:
        engine.dispose()
