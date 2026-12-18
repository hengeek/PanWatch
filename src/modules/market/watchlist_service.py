"""关注列表成员状态的跨模块操作。

``stocks`` 记录同时承载「标的档案」和「关注」两层含义：持仓通过
``positions.stock_id`` 引用同一行。为了让「持仓」与「关注」互斥，用
``stocks.watched`` 标记该标的是否在关注列表中：

- 标的进入持仓时调用 :func:`enter_holding`，暂时退出关注列表；
- 最后一条持仓被删除时调用 :func:`restore_watchlist_if_unheld`，自动回到关注列表，
  并刷新关注基准价与加入时间。
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.platform.marketdata.marketdata_client import md_quote_rows
from src.platform.persistence.models import Position, Stock

logger = logging.getLogger(__name__)


def capture_watch_baseline(symbol: str, market: str) -> tuple[float | None, datetime | None]:
    """尽力采集一次关注基准价；行情供应商失败不能阻止加入关注。"""
    try:
        rows = md_quote_rows([symbol], market)
        row = next((item for item in rows if str(item.get("symbol")) == symbol), None)
        price = float(row.get("current_price")) if row else 0.0
        if not math.isfinite(price) or price <= 0:
            return None, None
        # 该时间记录 PanWatch 采集基准价的时刻，而非供应商成交时间。
        captured_at = datetime.now(timezone.utc).replace(tzinfo=None)
        return price, captured_at
    except Exception as exc:  # pragma: no cover - 供应商异常仅记录
        logger.warning("关注标的 %s %s 时未能采集关注参考价: %s", market, symbol, exc)
        return None, None


def enter_holding(db: Session, stock: Stock) -> None:
    """标的进入持仓后退出关注列表（调用方负责提交事务）。"""
    if stock is None:
        return
    if getattr(stock, "watched", True) is not False:
        stock.watched = False


def restore_watchlist_if_unheld(db: Session, stock_id: int) -> bool:
    """最后一条持仓删除后把标的放回关注列表。

    返回 ``True`` 表示本次确实恢复了关注状态。读取剩余持仓在前，避免在无持仓时
    还去访问行情；基准价采集失败时仍会恢复关注，只是「加入以来」暂不可用。
    """
    remaining = (
        db.query(Position.id)
        .filter(Position.stock_id == stock_id)
        .first()
    )
    if remaining is not None:
        return False

    stock = db.query(Stock).filter(Stock.id == stock_id).first()
    if stock is None or getattr(stock, "watched", True) is not False:
        return False

    price, captured_at = capture_watch_baseline(stock.symbol, stock.market)
    stock.watched = True
    stock.watch_price = price
    stock.watch_price_at = captured_at
    # 回到关注列表的时间即「加入关注时间」，用于分组与排序。
    stock.created_at = datetime.now(timezone.utc).replace(tzinfo=None)
    max_order = db.query(func.max(Stock.sort_order)).scalar() or 0
    stock.sort_order = int(max_order) + 1
    try:
        db.commit()
    except Exception as exc:  # pragma: no cover - 极端情况下保持数据可用
        db.rollback()
        logger.warning("恢复关注状态失败 stock_id=%s: %s", stock_id, exc)
        return False
    return True
