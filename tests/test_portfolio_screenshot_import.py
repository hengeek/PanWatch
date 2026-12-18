"""真实持仓截图识别与批量导入的回归测试。"""

import asyncio
import base64
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.modules.portfolio import import_service as imports
from src.platform.persistence.database import Base
from src.platform.persistence.models import AIModel, AIService, Account, Position, Stock


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'position-import.db'}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


@pytest.fixture(autouse=True)
def catalog_search_is_mocked(monkeypatch):
    # Preview tests must never contact live quote/catalog providers.
    monkeypatch.setattr(imports, "resolve_import_instrument", lambda **kwargs: None)


def _image_body() -> imports.PreviewRequest:
    image = Image.new("RGB", (3, 3), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return imports.PreviewRequest(
        model_id=1,
        image_mime_type="image/png",
        image_base64=base64.b64encode(buffer.getvalue()).decode("ascii"),
    )


def _expected(position: Position | None):
    return imports.ExpectedPosition(**imports._position_snapshot(position)) if position else None


def test_preview_uses_only_selected_model_and_keeps_image_out_of_logs(db, monkeypatch):
    account = Account(name="Broker")
    service = AIService(name="Vision provider", base_url="https://ai.invalid", api_key="secret")
    model = AIModel(name="Vision model", model="vision", is_default=True, service=service)
    db.add_all([account, service, model])
    db.commit()

    class FakeClient:
        def __init__(self, base_url, api_key, model_name):
            assert base_url == "https://ai.invalid"
            assert api_key == "secret"
            assert model_name == "vision"
            self.client = SimpleNamespace(close=self._close)
            self.closed = False

        async def _close(self):
            self.closed = True

        async def chat_multi(self, messages, **kwargs):
            assert kwargs["log_errors"] is False
            assert messages[1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
            return json.dumps({"rows": [{
                "market": "CN", "symbol": "600519", "name": "贵州茅台",
                "quantity": 100, "cost_price": 1600, "invested_amount": 160000,
                "raw_fields": {"持仓数量": "100", "成本价": "1600"}, "issues": [],
            }]}, ensure_ascii=False)

    monkeypatch.setattr(imports, "AIClient", FakeClient)
    monkeypatch.setattr(imports, "find_exact_catalog_instrument", lambda symbol, market: {
        "symbol": symbol, "name": "贵州茅台", "market": market, "asset_type": "stock",
    })
    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))

    assert result["service_name"] == "Vision provider"
    assert result["rows"][0]["state"] == "new"
    assert result["rows"][0]["will_create_stock"] is True
    assert result["missing_existing_count"] == 0
    assert db.query(Stock).count() == 0
    assert db.query(Position).count() == 0


def test_preview_marks_zero_quantity_and_market_currency_mismatch_for_review(db, monkeypatch):
    account = Account(name="Broker")
    service = AIService(name="Vision provider", base_url="https://ai.invalid", api_key="secret")
    model = AIModel(name="Vision model", model="vision", service=service)
    db.add_all([account, service, model])
    db.commit()

    class FakeClient:
        def __init__(self, *args):
            async def close():
                return None

            self.client = SimpleNamespace(close=close)

        async def chat_multi(self, messages, **kwargs):
            return json.dumps({"rows": [{
                "market": "CN", "symbol": "600519", "name": "贵州茅台",
                "quantity": 0, "cost_price": 1600, "currency": "USD",
                "raw_fields": {"持仓数量": "0", "成本价": "1600", "币种": "USD"}, "issues": [],
            }]}, ensure_ascii=False)

    monkeypatch.setattr(imports, "AIClient", FakeClient)
    monkeypatch.setattr(imports, "find_exact_catalog_instrument", lambda symbol, market: {
        "symbol": symbol, "name": "贵州茅台", "market": market, "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]
    assert row["state"] == "needs_review"
    assert row["values"]["quantity"] is None
    assert row["currency"] == "USD"
    assert any("数量为 0" in issue for issue in row["issues"])
    assert any("识别币种为 USD" in issue for issue in row["issues"])
    assert db.query(Stock).count() == 0
    assert db.query(Position).count() == 0


def test_apply_updates_screenshot_fields_and_preserves_unprovided_values(db):
    account = Account(name="Broker")
    stock = Stock(symbol="600519", name="贵州茅台", market="CN", sort_order=4)
    db.add_all([account, stock])
    db.flush()
    position = Position(
        account_id=account.id,
        stock_id=stock.id,
        quantity=100,
        cost_price=1000,
        invested_amount=120000,
        sort_order=8,
        trading_style="long",
    )
    db.add(position)
    db.commit()
    expected = _expected(position)

    result = imports.apply_position_import(imports.ApplyRequest(
        account_id=account.id,
        items=[imports.ApplyItem(
            market="CN", symbol="600519", name="贵州茅台", stock_id=stock.id,
            values=imports.ImportValues(quantity=200, cost_price=1200, invested_amount=240000),
            expected_position=expected,
        )],
    ), db)

    db.refresh(position)
    assert result == {"success": True, "applied": 1}
    assert (position.quantity, position.cost_price, position.invested_amount) == (200, 1200, 240000)
    assert (position.sort_order, position.trading_style) == (8, "long")


def test_apply_preserves_fields_missing_from_screenshot(db):
    account = Account(name="Broker")
    stock = Stock(symbol="600519", name="贵州茅台", market="CN")
    db.add_all([account, stock])
    db.flush()
    position = Position(account_id=account.id, stock_id=stock.id, quantity=100, cost_price=1000, invested_amount=120000)
    db.add(position)
    db.commit()

    imports.apply_position_import(imports.ApplyRequest(
        account_id=account.id,
        items=[imports.ApplyItem(
            market="CN", symbol="600519", name="贵州茅台", stock_id=stock.id,
            values=imports.ImportValues(quantity=150),
            expected_position=_expected(position),
        )],
    ), db)

    db.refresh(position)
    assert (position.quantity, position.cost_price, position.invested_amount) == (150, 1000, 120000)


def test_apply_rejects_stale_preview_without_overwriting_current_position(db):
    account = Account(name="Broker")
    stock = Stock(symbol="600519", name="贵州茅台", market="CN")
    db.add_all([account, stock])
    db.flush()
    position = Position(account_id=account.id, stock_id=stock.id, quantity=100, cost_price=1000)
    db.add(position)
    db.commit()
    expected = _expected(position)
    position.quantity = 110
    db.commit()

    with pytest.raises(imports.ImportServiceError) as error:
        imports.apply_position_import(imports.ApplyRequest(
            account_id=account.id,
            items=[imports.ApplyItem(
                market="CN", symbol="600519", name="贵州茅台", stock_id=stock.id,
                values=imports.ImportValues(quantity=200, cost_price=1200),
                expected_position=expected,
            )],
        ), db)

    db.refresh(position)
    assert error.value.status_code == 409
    assert position.quantity == 110


def test_new_stock_and_positions_roll_back_as_one_batch(db, monkeypatch):
    account = Account(name="Broker")
    db.add(account)
    db.commit()
    monkeypatch.setattr(imports, "find_exact_catalog_instrument", lambda symbol, market: {
        "symbol": symbol, "name": symbol, "market": market, "asset_type": "stock",
    })
    items = [
        imports.ApplyItem(
            market="CN", symbol="600519", name="贵州茅台", stock_id=None,
            values=imports.ImportValues(quantity=100, cost_price=1500), expected_position=None,
        ),
        imports.ApplyItem(
            market="CN", symbol="000001", name="平安银行", stock_id=None,
            values=imports.ImportValues(quantity=100, cost_price=10),
            expected_position=imports.ExpectedPosition(id=999, quantity=100, cost_price=10, invested_amount=None),
        ),
    ]

    with pytest.raises(imports.ImportServiceError):
        imports.apply_position_import(imports.ApplyRequest(account_id=account.id, items=items), db)

    assert db.query(Stock).count() == 0
    assert db.query(Position).count() == 0


def test_apply_new_screenshot_position_does_not_add_stock_to_watchlist(db, monkeypatch):
    account = Account(name="Broker")
    db.add(account)
    db.commit()
    monkeypatch.setattr(imports, "find_exact_catalog_instrument", lambda symbol, market: {
        "symbol": symbol, "name": "贵州茅台", "market": market, "asset_type": "stock",
    })

    result = imports.apply_position_import(imports.ApplyRequest(
        account_id=account.id,
        items=[imports.ApplyItem(
            market="CN", symbol="600519", name="贵州茅台", stock_id=None,
            values=imports.ImportValues(quantity=100, cost_price=1500), expected_position=None,
        )],
    ), db)

    stock = db.query(Stock).filter_by(symbol="600519", market="CN").one()
    position = db.query(Position).filter_by(account_id=account.id, stock_id=stock.id).one()
    assert result == {"success": True, "applied": 1}
    assert stock.watched is False
    assert (position.quantity, position.cost_price) == (100, 1500)


def test_apply_screenshot_position_removes_existing_watchlist_stock(db):
    account = Account(name="Broker")
    stock = Stock(symbol="600519", name="贵州茅台", market="CN", watched=True)
    db.add_all([account, stock])
    db.commit()

    imports.apply_position_import(imports.ApplyRequest(
        account_id=account.id,
        items=[imports.ApplyItem(
            market="CN", symbol="600519", name="贵州茅台", stock_id=stock.id,
            values=imports.ImportValues(quantity=100, cost_price=1500), expected_position=None,
        )],
    ), db)

    db.refresh(stock)
    assert stock.watched is False
    assert db.query(Position).filter_by(account_id=account.id, stock_id=stock.id).count() == 1


def test_invalid_image_is_rejected_before_ai_call():
    body = imports.PreviewRequest(model_id=1, image_mime_type="image/png", image_base64=base64.b64encode(b"not an image").decode())
    with pytest.raises(imports.ImportServiceError) as error:
        imports._decode_image(body)
    assert error.value.status_code == 400


def test_image_mime_type_must_match_decoded_image():
    valid_png = _image_body()
    body = imports.PreviewRequest(
        model_id=1,
        image_mime_type="image/jpeg",
        image_base64=valid_png.image_base64,
    )
    with pytest.raises(imports.ImportServiceError) as error:
        imports._decode_image(body)
    assert error.value.code == "portfolio_import_image_type_mismatch"


def _seed_vision_model(db) -> Account:
    account = Account(name="Broker")
    service = AIService(name="Vision provider", base_url="https://ai.invalid", api_key="secret")
    model = AIModel(name="Vision model", model="vision", service=service)
    db.add_all([account, service, model])
    db.commit()
    return account


def _fake_client_returning(rows: list[dict]):
    class FakeClient:
        def __init__(self, *args):
            async def close():
                return None

            self.client = SimpleNamespace(close=close)

        async def chat_multi(self, messages, **kwargs):
            return json.dumps({"rows": rows}, ensure_ascii=False)

    return FakeClient


def test_preview_resolves_market_and_symbol_from_name_and_derives_currency(db, monkeypatch):
    account = _seed_vision_model(db)
    monkeypatch.setattr(
        imports,
        "AIClient",
        _fake_client_returning([{
            "market": None, "symbol": None, "name": "腾讯控股",
            "quantity": 100, "cost_price": 300, "currency": None,
            "raw_fields": {"名称": "腾讯控股", "数量": "100", "成本": "300"}, "issues": [],
        }]),
    )
    monkeypatch.setattr(imports, "resolve_import_instrument", lambda **kwargs: {
        "symbol": "00700", "name": "腾讯控股", "market": "HK", "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert (row["market"], row["symbol"], row["name"]) == ("HK", "00700", "腾讯控股")
    assert row["currency"] == "HKD"
    assert row["issues"] == []
    assert row["state"] == "new"
    assert row["will_create_stock"] is True


def test_preview_keeps_unknown_market_when_name_match_is_ambiguous(db, monkeypatch):
    account = _seed_vision_model(db)
    monkeypatch.setattr(
        imports,
        "AIClient",
        _fake_client_returning([{
            "market": None, "symbol": None, "name": "某只股票",
            "quantity": 100, "cost_price": 10, "issues": [],
        }]),
    )
    monkeypatch.setattr(imports, "resolve_import_instrument", lambda **kwargs: None)

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert row["market"] is None
    assert row["symbol"] == ""
    assert row["state"] == "needs_review"
    assert "市场无法确认" in row["issues"]
    assert "证券代码无法确认" in row["issues"]


def test_preview_derives_invested_amount_from_quantity_and_cost(db, monkeypatch):
    account = _seed_vision_model(db)
    monkeypatch.setattr(
        imports,
        "AIClient",
        _fake_client_returning([{
            "market": "CN", "symbol": "600519", "name": "贵州茅台",
            "quantity": 100, "cost_price": 1600.5, "issues": [],
        }]),
    )
    monkeypatch.setattr(imports, "find_exact_catalog_instrument", lambda symbol, market: {
        "symbol": symbol, "name": "贵州茅台", "market": market, "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert row["values"]["invested_amount"] == 160050.0
    assert row["invested_amount_derived"] is True


def test_preview_keeps_screenshot_invested_amount_when_shown(db, monkeypatch):
    account = _seed_vision_model(db)
    monkeypatch.setattr(
        imports,
        "AIClient",
        _fake_client_returning([{
            "market": "CN", "symbol": "600519", "name": "贵州茅台",
            "quantity": 100, "cost_price": 1600, "invested_amount": 158000, "issues": [],
        }]),
    )
    monkeypatch.setattr(imports, "find_exact_catalog_instrument", lambda symbol, market: {
        "symbol": symbol, "name": "贵州茅台", "market": market, "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert row["values"]["invested_amount"] == 158000
    assert row["invested_amount_derived"] is False


def test_preview_reads_composite_fields_and_does_not_use_market_value_as_invested_amount(db, monkeypatch):
    account = _seed_vision_model(db)
    monkeypatch.setattr(imports, "AIClient", _fake_client_returning([{
        "symbol": "00700.HK",
        "name": "腾讯控股",
        "raw_fields": {
            "证券名称": "腾讯控股",
            "持仓/可用": "1,800 / 1,800",
            "成本/现价": "19.609 / 16.150",
            "市值": "29,070.00",
        },
        "issues": [],
    }]))

    def resolve(**kwargs):
        assert kwargs["symbol"] == "00700"
        assert kwargs["market"] == "HK"
        return {"symbol": "00700", "name": "腾讯控股", "market": "HK", "asset_type": "stock"}

    monkeypatch.setattr(imports, "resolve_import_instrument", resolve)

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert (row["market"], row["symbol"], row["currency"]) == ("HK", "00700", "HKD")
    assert row["currency_derived"] is True
    assert row["values"]["quantity"] == 1800
    assert row["values"]["cost_price"] == 19.609
    assert row["values"]["invested_amount"] == 35296.2
    assert row["invested_amount_derived"] is True


def test_preview_keeps_model_review_notes_separate_from_blocking_validation_issues(db, monkeypatch):
    account = _seed_vision_model(db)
    note = "未显示股票代码、市场、币种；未直接显示成本金额；市值不是成本金额；数量取持仓，不取可用"
    monkeypatch.setattr(imports, "AIClient", _fake_client_returning([{
        "name": "中创智领",
        "raw_fields": {
            "证券名称": "中创智领",
            "持仓/可用": "1,800 / 1,800",
            "成本/现价": "19.609 / 16.150",
            "市值": "29,070.00",
        },
        "issues": [note],
    }]))
    monkeypatch.setattr(imports, "resolve_import_instrument", lambda **kwargs: {
        "symbol": "601717", "name": "中创智领", "market": "CN", "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert (row["market"], row["symbol"], row["currency"]) == ("CN", "601717", "CNY")
    assert row["values"] == {"quantity": 1800, "cost_price": 19.609, "invested_amount": 35296.2}
    assert row["issues"] == []
    assert row["warnings"] == [note]
    assert row["state"] == "needs_review"


def test_preview_uses_explicit_raw_invested_amount_instead_of_deriving_or_using_market_value(db, monkeypatch):
    account = _seed_vision_model(db)
    monkeypatch.setattr(imports, "AIClient", _fake_client_returning([{
        "market": "CN", "symbol": "600519", "name": "贵州茅台",
        "quantity": 1800, "cost_price": 19.609, "invested_amount": None,
        "raw_fields": {"投入金额": "35,400.00", "市值": "29,070.00"},
        "issues": [],
    }]))
    monkeypatch.setattr(imports, "find_exact_catalog_instrument", lambda symbol, market: {
        "symbol": symbol, "name": "贵州茅台", "market": market, "asset_type": "stock",
    })
    monkeypatch.setattr(imports, "resolve_import_instrument", lambda **kwargs: {
        "symbol": "600519", "name": "贵州茅台", "market": "CN", "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert row["values"]["invested_amount"] == 35400
    assert row["invested_amount_derived"] is False


def test_preview_uses_retained_cost_to_derive_invested_amount_when_screenshot_cost_is_missing(db, monkeypatch):
    account = _seed_vision_model(db)
    stock = Stock(symbol="600519", name="贵州茅台", market="CN")
    db.add(stock)
    db.flush()
    db.add(Position(
        account_id=account.id, stock_id=stock.id, quantity=1800,
        cost_price=19.609, invested_amount=29070,
    ))
    db.commit()
    monkeypatch.setattr(imports, "AIClient", _fake_client_returning([{
        "market": "CN", "symbol": "600519", "name": "贵州茅台",
        "quantity": 1900, "issues": [],
    }]))
    monkeypatch.setattr(imports, "resolve_import_instrument", lambda **kwargs: {
        "symbol": "600519", "name": "贵州茅台", "market": "CN", "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert row["values"]["cost_price"] is None
    assert row["values"]["invested_amount"] == 37257.1
    assert row["invested_amount_derived"] is True


def test_preview_code_only_match_uses_catalog_name_without_false_name_conflict(db, monkeypatch):
    account = _seed_vision_model(db)
    monkeypatch.setattr(imports, "AIClient", _fake_client_returning([{
        "market": "CN", "symbol": "600519", "quantity": 100, "cost_price": 10, "issues": [],
    }]))
    monkeypatch.setattr(imports, "resolve_import_instrument", lambda **kwargs: {
        "symbol": "600519", "name": "贵州茅台", "market": "CN", "asset_type": "stock",
    })

    result = asyncio.run(imports.preview_position_import(account.id, _image_body(), db))
    row = result["rows"][0]

    assert row["name"] == "贵州茅台"
    assert row["issues"] == []


def test_derive_invested_amount_uses_half_up_cent_rounding():
    assert imports._derive_invested_amount(3, 1.005) == 3.02
