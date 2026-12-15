"""单日全市场横截面因子:纯函数,不抓数、不落库。

输入是 `marketdata.MarketBar` 或同形对象。用于发现页种子排序和回测的
单日横截面研究;TDX 价格不复权,涨跌幅使用源文件的上一条原始收盘价。
区间收益仍由逐标的前复权 K 线计算,两种价格口径不能混算。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable


@dataclass(frozen=True)
class MarketFactor:
    symbol: str
    date: str
    close: float | None
    prev_close: float | None
    change_pct: float | None
    amplitude_pct: float | None
    turnover: float
    volume: float
    close_position: float | None
    trade_status: str = "unknown"
    exchange: str = ""
    turnover_percentile: float = 0.0
    change_percentile: float = 0.0
    activity_score: float = 0.0

    @property
    def is_tradable(self) -> bool:
        return self.trade_status == "trading" and self.close is not None


def _pct_change(close: float | None, prev_close: float | None) -> float | None:
    if close is None or prev_close is None or prev_close <= 0:
        return None
    return round((close - prev_close) / prev_close * 100.0, 4)


def _amplitude(high, low, prev_close) -> float | None:
    if high is None or low is None or prev_close is None or prev_close <= 0:
        return None
    return round((high - low) / prev_close * 100.0, 4)


def _close_position(close, high, low) -> float | None:
    if close is None or high is None or low is None or high <= low:
        return None
    return round((close - low) / (high - low), 4)


def _percentiles(values: dict[str, float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values.items(), key=lambda item: item[1])
    if len(ordered) == 1:
        return {ordered[0][0]: 1.0}
    denominator = len(ordered) - 1
    return {symbol: round(index / denominator, 4) for index, (symbol, _) in enumerate(ordered)}


def compute_market_factors(
    bars: Iterable,
    *,
    universe: Iterable[str] | None = None,
    date: str = "",
) -> dict[str, MarketFactor]:
    """把单日 bars 转成 symbol → 因子。缺失/停牌保留状态但不参与排名。

    `universe` 用于显式标记“股票池内但当日无记录”的标的为 `missing`;
    不传时只返回包内实际存在的标的(缺失与退市无法区分)。
    """
    factors: dict[str, MarketFactor] = {}
    for bar in bars or []:
        symbol = str(getattr(bar, "symbol", "") or "").strip()
        if not symbol:
            continue
        close = getattr(bar, "close", None)
        prev_close = getattr(bar, "prev_close", None)
        high = getattr(bar, "high", None)
        low = getattr(bar, "low", None)
        factors[symbol] = MarketFactor(
            symbol=symbol,
            date=str(getattr(bar, "date", "") or ""),
            close=close,
            prev_close=prev_close,
            change_pct=_pct_change(close, prev_close),
            amplitude_pct=_amplitude(high, low, prev_close),
            turnover=float(getattr(bar, "turnover", None) or 0.0),
            volume=float(getattr(bar, "volume", None) or 0.0),
            close_position=_close_position(close, high, low),
            trade_status=str(getattr(bar, "trade_status", "") or "unknown"),
            exchange=str(getattr(bar, "exchange", "") or ""),
        )

    if universe:
        resolved_date = date or next(
            (factor.date for factor in factors.values() if factor.date), ""
        )
        for raw in universe:
            symbol = str(raw or "").strip()
            if not symbol or symbol in factors:
                continue
            factors[symbol] = MarketFactor(
                symbol=symbol,
                date=resolved_date,
                close=None,
                prev_close=None,
                change_pct=None,
                amplitude_pct=None,
                turnover=0.0,
                volume=0.0,
                close_position=None,
                trade_status="missing",
                exchange="",
            )

    eligible = {
        symbol: factor
        for symbol, factor in factors.items()
        if factor.is_tradable
        and factor.turnover > 0
        and factor.change_pct is not None
    }
    turnover_pct = _percentiles({s: f.turnover for s, f in eligible.items()})
    change_pct = _percentiles(
        {s: abs(f.change_pct or 0.0) for s, f in eligible.items()}
    )
    for symbol, factor in eligible.items():
        factors[symbol] = replace(
            factor,
            turnover_percentile=turnover_pct.get(symbol, 0.0),
            change_percentile=change_pct.get(symbol, 0.0),
            activity_score=round(
                0.6 * turnover_pct.get(symbol, 0.0)
                + 0.4 * change_pct.get(symbol, 0.0),
                4,
            ),
        )
    return factors


def rank_market_factors(
    factors: dict[str, MarketFactor],
    *,
    limit: int,
    min_turnover: float = 0.0,
) -> list[MarketFactor]:
    """按活跃度排序;只保留正常交易、有成交额的标的。"""
    if limit <= 0:
        return []
    ranked = [
        factor
        for factor in factors.values()
        if factor.is_tradable
        and factor.turnover > min_turnover
        and factor.activity_score > 0
    ]
    ranked.sort(
        key=lambda factor: (-factor.activity_score, -factor.turnover, factor.symbol)
    )
    return ranked[: int(limit)]
