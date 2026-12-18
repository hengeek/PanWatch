"""关注基准价(watch_price)的手动填写与修改。

- 创建时不填 → 后端采集当前行情价(原有行为,采集失败可为空)
- 创建时填写 → 直接采用,不再采集行情
- 更新接口可修正关注价,基准时间同步刷新
- 非正数 / 非有限值一律 400
"""

import math
from types import SimpleNamespace

import pytest

from src.modules.market.api import stocks as stocks_api


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from src.platform.persistence.database import Base, get_db

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    app = FastAPI()
    app.include_router(stocks_api.router, prefix="/stocks")
    app.dependency_overrides[get_db] = lambda: session
    yield TestClient(app), session
    session.close()
    engine.dispose()


@pytest.fixture
def capture_quote(monkeypatch):
    """替换行情采集,记录调用并返回固定价;返回调用记录列表。"""
    calls: list[list[str]] = []

    def fake_quote_rows(symbols, market):
        calls.append(list(symbols))
        return [{"symbol": s, "current_price": 12.34, "change_pct": 1.0} for s in symbols]

    monkeypatch.setattr(stocks_api, "md_quote_rows", fake_quote_rows)
    return calls


def test_create_without_watch_price_captures_current_quote(api, capture_quote):
    client, db = api
    resp = client.post("/stocks", json={"symbol": "600519", "name": "贵州茅台", "market": "CN"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["watch_price"] == pytest.approx(12.34)
    assert body["watch_price_at"]
    assert capture_quote == [["600519"]]


def test_create_with_manual_watch_price_skips_quote_capture(api, capture_quote):
    client, db = api
    resp = client.post("/stocks", json={
        "symbol": "000807", "name": "云铝股份", "market": "CN", "watch_price": 8.57,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["watch_price"] == pytest.approx(8.57)
    assert body["watch_price_at"]
    # 用户已给基准价,不应再采集行情
    assert capture_quote == []


@pytest.mark.parametrize("bad", [0, -1, -0.01])
def test_create_rejects_non_positive_watch_price(api, capture_quote, bad):
    client, db = api
    resp = client.post("/stocks", json={
        "symbol": "600000", "name": "浦发银行", "market": "CN", "watch_price": bad,
    })
    assert resp.status_code == 400


def test_update_watch_price_refreshes_baseline_and_keeps_rest(api, capture_quote):
    client, db = api
    stock_id = client.post("/stocks", json={"symbol": "000889", "name": "中嘉博创", "market": "CN"}).json()["id"]
    original_at = client.get("/stocks").json()[0]["watch_price_at"]

    resp = client.put(f"/stocks/{stock_id}", json={"watch_price": 9.9})
    assert resp.status_code == 200
    body = resp.json()
    assert body["watch_price"] == pytest.approx(9.9)
    # 基准时间被刷新
    assert body["watch_price_at"] != original_at
    assert client.get("/stocks").json()[0]["watch_price"] == pytest.approx(9.9)


def test_update_rejects_non_positive_watch_price(api, capture_quote):
    client, db = api
    stock_id = client.post("/stocks", json={"symbol": "000066", "name": "中国长城", "market": "CN"}).json()["id"]
    resp = client.put(f"/stocks/{stock_id}", json={"watch_price": 0})
    assert resp.status_code == 400


def test_update_without_watch_price_keeps_baseline_untouched(api, capture_quote):
    client, db = api
    created = client.post("/stocks", json={"symbol": "002498", "name": "汉缆股份", "market": "CN"}).json()
    original_at = created["watch_price_at"]

    resp = client.put(f"/stocks/{created['id']}", json={"name": "汉缆股份A"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["watch_price"] == pytest.approx(12.34)
    assert body["watch_price_at"] == original_at
