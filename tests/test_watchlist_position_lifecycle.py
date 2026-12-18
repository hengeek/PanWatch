"""关注列表与持仓互斥的生命周期用例。

规则：
- 持仓导入/新建持仓 → 标的退出关注列表；
- 删除最后一条持仓 → 标的自动回到关注列表（刷新关注基准价）；
- 还有其它账户持仓时，删除一条持仓不恢复关注；
- 已在持仓中的标的可被主动重新加入关注。
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.platform.persistence.database import Base
from src.platform.persistence.models import Account, Stock
from src.modules.portfolio.api.accounts import PositionCreate, create_position, delete_position


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def baseline_quote(monkeypatch):
    calls: list[tuple[str, str]] = []
    captured_at = datetime(2026, 1, 5, tzinfo=timezone.utc).replace(tzinfo=None)

    def fake_capture(symbol: str, market: str):
        calls.append((symbol, market))
        return 9.87, captured_at

    monkeypatch.setattr("src.modules.market.watchlist_service.capture_watch_baseline", fake_capture)
    return calls


def _seed(db, symbol="600519", name="贵州茅台", market="CN"):
    account = Account(name="账户A")
    stock = Stock(symbol=symbol, name=name, market=market, watched=True)
    db.add_all([account, stock])
    db.commit()
    return account, stock


def _open_position(db, account_id, stock_id):
    return create_position(
        PositionCreate(account_id=account_id, stock_id=stock_id, cost_price=10.0, quantity=100),
        db,
    )


def test_create_position_removes_stock_from_watchlist(db):
    account, stock = _seed(db)
    _open_position(db, account.id, stock.id)

    db.refresh(stock)
    assert stock.watched is False


def test_delete_last_position_restores_watchlist_and_baseline(db, baseline_quote):
    account, stock = _seed(db)
    position = _open_position(db, account.id, stock.id)
    db.refresh(stock)
    assert stock.watched is False

    assert delete_position(position["id"], db) == {"success": True}

    db.refresh(stock)
    assert stock.watched is True
    assert stock.watch_price == pytest.approx(9.87)
    assert stock.watch_price_at is not None
    assert baseline_quote == [("600519", "CN")]


def test_delete_position_stays_unwatched_when_other_account_holds(db, baseline_quote):
    account, stock = _seed(db)
    second = Account(name="账户B")
    db.add(second)
    db.commit()
    first_position = _open_position(db, account.id, stock.id)
    second_position = _open_position(db, second.id, stock.id)

    delete_position(first_position["id"], db)
    db.refresh(stock)
    assert stock.watched is False
    assert baseline_quote == []

    delete_position(second_position["id"], db)
    db.refresh(stock)
    assert stock.watched is True
    assert baseline_quote == [("600519", "CN")]


def test_create_stock_joins_holding_stock_back_to_watchlist(db):
    from src.modules.market.api.stocks import StockCreate, create_stock

    account, stock = _seed(db)
    _open_position(db, account.id, stock.id)
    db.refresh(stock)
    assert stock.watched is False

    result = create_stock(
        StockCreate(symbol="600519", name="贵州茅台", market="CN", watch_price=11.5), db
    )
    assert result["watched"] is True
    assert result["watch_price"] == pytest.approx(11.5)
    db.refresh(stock)
    assert stock.watched is True


def test_import_instrument_defaults_to_unwatched(db):
    from src.modules.market.instrument_service import get_or_create_import_instrument

    stock = get_or_create_import_instrument(
        db, {"symbol": "00700", "name": "腾讯控股", "market": "HK"}
    )
    db.commit()
    db.refresh(stock)
    assert stock.watched is False


def test_migration_backfills_held_stocks_as_unwatched():
    from src.platform.persistence.migrations import _m163_stock_watched

    engine = create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE stocks (id INTEGER PRIMARY KEY, symbol TEXT)"))
        conn.execute(text("CREATE TABLE positions (id INTEGER PRIMARY KEY, stock_id INTEGER)"))
        conn.execute(text("INSERT INTO stocks (id, symbol) VALUES (1, '600519'), (2, '00700')"))
        conn.execute(text("INSERT INTO positions (id, stock_id) VALUES (1, 2)"))

        _m163_stock_watched(conn)

        rows = dict(conn.execute(text("SELECT id, watched FROM stocks")).all())
    engine.dispose()

    assert rows == {1: 1, 2: 0}
