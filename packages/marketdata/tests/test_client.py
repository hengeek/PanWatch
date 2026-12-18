from marketdata.client import MarketData
from marketdata.ports import SourceConfig
from marketdata.types import Bar, CapitalFlow, Quote


class _OneVendor:
    name = "fake"
    supports_markets: set = set()

    def fetch(self, symbols, config):
        return [Quote(symbol=s.code, market=s.market.value, current_price=1.0) for s in symbols]


class _Cfg:
    def sources_for(self, datatype, market):
        return [SourceConfig(vendor="fake", priority=1)]


def _md():
    md = MarketData(config=_Cfg())
    md._quote_engine.vendors = {"fake": _OneVendor()}   # 注入假 vendor(测试缝)
    return md


def test_quotes_returns_typed():
    out = _md().quotes(["600519"], market="CN")
    assert len(out) == 1 and isinstance(out[0], Quote) and out[0].symbol == "600519"


def test_quotes_groups_mixed_markets():
    out = _md().quotes(["600519", "00700", "AAPL"])   # 自动识别 → 3 个市场
    assert {(q.symbol, q.market) for q in out} == {("600519", "CN"), ("00700", "HK"), ("AAPL", "US")}


def test_health_after_fetch():
    md = _md()
    md.quotes(["600519"], market="CN")
    assert md.health()["fake"]["success_rate"] == 1.0


def test_klines_attach_selected_vendor_as_source():
    md = _md()
    md._kline_engine.vendors = {
        "fake": type("KlineVendor", (), {
            "name": "fake",
            "supports_markets": set(),
            "fetch": lambda self, symbols, config: [Bar("2026-12-16", 1, 1, 1, 1, 100)],
        })()
    }
    bars = md.klines("600519", market="CN", days=1)
    assert bars[0].source == "fake"


def test_klines_validate_required_date_before_selecting_source():
    class Config:
        def sources_for(self, datatype, market):
            if datatype == "kline":
                return [SourceConfig(vendor="primary", priority=0), SourceConfig(vendor="backup", priority=1)]
            return []

    calls = []

    class Vendor:
        supports_markets: set = set()

        def __init__(self, name, bar_date):
            self.name, self.bar_date = name, bar_date

        def fetch(self, symbols, config):
            calls.append(self.name)
            return [Bar(self.bar_date, 1, 1, 1, 1, 100)]

    md = MarketData(config=Config())
    md._kline_engine.vendors = {
        "primary": Vendor("primary", "2026-12-15"),
        "backup": Vendor("backup", "2026-12-16"),
    }
    bars = md.klines("600519", market="CN", days=1, required_date="2026-12-16")
    assert calls == ["primary", "backup"]
    assert len(bars) == 1 and bars[0].date == "2026-12-16" and bars[0].source == "backup"


def test_capital_flow_attaches_selected_vendor_as_source():
    md = _md()
    md._capital_flow_engine.vendors = {
        "fake": type("FlowVendor", (), {
            "name": "fake",
            "supports_markets": set(),
            "fetch": lambda self, symbols, config: [CapitalFlow(
                symbol=symbols[0].code, name="X", main_net_inflow=1, date="2026-12-16",
            )],
        })()
    }
    flow = md.capital_flow("600519", market="CN")
    assert flow is not None and flow.source == "fake" and flow.date == "2026-12-16"


def test_capital_flow_validates_date_and_core_field_before_failing_over():
    class Config:
        def sources_for(self, datatype, market):
            if datatype == "capital_flow":
                return [
                    SourceConfig(vendor="primary", priority=0),
                    SourceConfig(vendor="missing_core", priority=1),
                    SourceConfig(vendor="backup", priority=2),
                ]
            return []

    calls = []

    class Vendor:
        supports_markets: set = set()

        def __init__(self, name, flow_date, main_net):
            self.name, self.flow_date, self.main_net = name, flow_date, main_net

        def fetch(self, symbols, config):
            calls.append(self.name)
            return [CapitalFlow(
                symbol=symbols[0].code,
                name="X",
                main_net_inflow=self.main_net,
                date=self.flow_date,
            )]

    md = MarketData(config=Config())
    md._capital_flow_engine.vendors = {
        "primary": Vendor("primary", "2026-12-15", 1),
        "missing_core": Vendor("missing_core", "2026-12-16", None),
        "backup": Vendor("backup", "2026-12-16", 0),
    }
    flow = md.capital_flow("600519", market="CN", required_date="2026-12-16")
    assert calls == ["primary", "missing_core", "backup"]
    assert flow is not None and flow.date == "2026-12-16" and flow.source == "backup"
    assert flow.main_net_inflow == 0  # 零是有效观测值，不能误判为缺失
