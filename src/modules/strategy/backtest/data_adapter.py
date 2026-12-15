"""回测数据适配:KlineCollector → PriceBar,交易日历对齐。

- PriceBar 定义在本模块顶层,且 **不在顶层 import KlineCollector**(延迟导入),
  使回测内核与单测不被 httpx/网络库耦合,可离线运行。
- KlineCollector 返回的已是前复权(qfq)日线,停牌日天然无 bar,交易日历 = 实际 bar 序列。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PriceBar:
    """单根日 K。

    `price_basis` 为 `qfq` (逐标的 K 线) 或 `raw` (TDX 全市场截面)。
    两类价格不能在同一收益计算中直接混用。
    """

    date: str  # YYYY-MM-DD
    open: float
    high: float
    low: float
    close: float
    volume: float
    limit_up: float | None = None
    limit_down: float | None = None
    tradable: bool = True
    price_basis: str = "qfq"


def from_klines(klines) -> list[PriceBar]:
    """KlineData 列表 → 按日期升序的 PriceBar 列表。"""
    out: list[PriceBar] = []
    for k in klines or []:
        try:
            out.append(
                PriceBar(
                    date=str(k.date)[:10],
                    open=float(k.open),
                    high=float(k.high),
                    low=float(k.low),
                    close=float(k.close),
                    volume=float(k.volume or 0),
                    limit_up=getattr(k, "limit_up", None),
                    limit_down=getattr(k, "limit_down", None),
                    tradable=getattr(k, "tradable", True),
                )
            )
        except Exception:
            continue
    out.sort(key=lambda b: b.date)
    return out


def load_price_history(symbol: str, market, days: int = 250) -> list[PriceBar]:
    """走 KlineCollector 拉历史(延迟导入,避免顶层耦合网络库)。"""
    from src.platform.marketdata.collectors.kline_collector import KlineCollector
    from src.platform.marketdata.models import MarketCode

    try:
        mc = market if isinstance(market, MarketCode) else MarketCode(str(market).upper())
    except Exception:
        mc = MarketCode.CN
    try:
        klines = KlineCollector(mc).get_klines(symbol, days=days)
    except Exception as e:
        logger.warning(f"[回测] 拉取 {symbol} K线失败: {e}")
        return []
    return from_klines(klines)


def load_market_snapshot(date: str) -> dict[str, PriceBar]:
    """单日全市场截面(不复权,盘中/非交易日或源不可用时返回空)。

    只用于横截面因子;区间回测仍走 `load_price_history` 的逐标的前复权 K 线。
    """
    from src.platform.marketdata.marketdata_client import get_market_data

    if not date:
        return {}
    try:
        bars = get_market_data().market_daily(date)
    except Exception as e:
        logger.warning(f"[回测] 拉取 {date} 全市场日线失败: {e}")
        return {}
    out: dict[str, PriceBar] = {}
    for bar in bars or []:
        if bar.close is None or bar.open is None or bar.high is None or bar.low is None:
            continue
        out[bar.symbol] = PriceBar(
            date=bar.date,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume or 0.0,
            tradable=bar.trade_status == "trading",
            price_basis="raw",
        )
    return out


def load_market_factors(date: str, *, universe=None) -> dict:
    """单日全市场横截面因子(含停牌/缺失状态),供回测因子研究使用。

    与 `load_market_snapshot` 不同,这里保留停牌与缺失标记;`universe` 传入
    股票池时,池内当日无记录的标的会得到 `trade_status="missing"`。
    """
    from src.modules.strategy.market_factors import compute_market_factors
    from src.platform.marketdata.marketdata_client import get_market_data

    if not date:
        return {}
    try:
        bars = get_market_data().market_daily(date)
    except Exception as e:
        logger.warning(f"[回测] 拉取 {date} 全市场日线失败: {e}")
        return {}
    return compute_market_factors(bars or [], universe=universe, date=date)


def first_index_after(bars: list[PriceBar], date: str) -> int | None:
    """返回第一个 date 严格大于给定日期的 bar 下标(下一交易日,防 look-ahead)。"""
    for i, b in enumerate(bars):
        if b.date > date:
            return i
    return None
