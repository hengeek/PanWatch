from marketdata import MarketData, SourceConfig, StaticConfigProvider, Symbol
import marketdata.vendors.ths_consensus as tc

_HTML = """
<html><body>
<table class="m_table m_hl">
  <caption class="hltip m_cap"><span class="fr tip">单位：元</span>汇总--预测年报每股收益 </caption>
  <thead><tr><th>年度</th><th>预测机构数</th><th>最小值</th><th>均值</th><th>最大值</th><th>行业平均数</th></tr></thead>
  <tbody>
    <tr><th>2026</th><td class="tc">44</td><td>64.62</td><td>66.83</td><td>70.79</td><td>7.50</td></tr>
    <tr><th>2027</th><td class="tc">43</td><td>67.23</td><td>70.78</td><td>77.06</td><td>8.05</td></tr>
    <tr><th>2028</th><td class="tc">42</td><td>69.14</td><td>74.78</td><td>85.21</td><td>8.80</td></tr>
  </tbody>
</table>
</body></html>
"""


def test_parse_consensus_extracts_explicit_year_eps_and_analyst_count():
    records = tc.parse_consensus_html(_HTML, "600519")

    assert [record.fiscal_year for record in records] == [2026, 2027, 2028]
    assert records[0].symbol == "600519"
    assert records[0].eps_avg == 66.83
    assert records[0].analyst_count == 44
    assert records[0].source == "ths"
    assert records[0].observed_at


def test_parse_consensus_skips_rows_with_missing_eps_or_analyst_count():
    html = _HTML.replace('<td>66.83</td>', '<td>-</td>')
    html = html.replace('<th>2027</th><td class="tc">43</td>', '<th>2027</th><td class="tc">-</td>')

    records = tc.parse_consensus_html(html, "600519")

    assert [record.fiscal_year for record in records] == [2028]


def test_parse_consensus_returns_empty_when_table_structure_changes():
    assert tc.parse_consensus_html("<html><body>no tables</body></html>", "600519") == []
    assert tc.parse_consensus_html(
        "<html><table><tr><th>年度</th><th>均值</th></tr></table></html>", "600519"
    ) == []


def test_vendor_queries_cn_symbols_and_routes_through_client(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return _HTML

    monkeypatch.setattr(tc, "market_get", fake_get)
    md = MarketData(StaticConfigProvider({
        "consensus": [SourceConfig(vendor="ths", priority=0)],
    }))

    records = md.consensus("600519", market="CN")

    assert len(records) == 3
    assert calls[0][0] == "https://basic.10jqka.com.cn/new/600519/worth.html"
    assert calls[0][1]["encoding"] == "gbk"


def test_vendor_skips_non_cn_symbols(monkeypatch):
    calls = []
    monkeypatch.setattr(tc, "market_get", lambda url, **kwargs: calls.append(url) or _HTML)

    records = tc.ThsConsensusVendor().fetch([Symbol.parse("AAPL", market="US")], {})

    assert records == []
    assert calls == []
