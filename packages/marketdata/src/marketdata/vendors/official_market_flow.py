"""交易所官方资金面备胎 vendor:融资融券(query.sse.com.cn / szse.cn)+ 龙虎榜(sse/szse 公开数据)。

端点来源 github.com/hengeek/a-stock-data SKILL.md「备用源速查 & 降级策略」,2026-12-18 实抓校准:
- 上交所两融: query.sse.com.cn/marketdata/tradedata/queryMargin.do(JSON 分页,元/股)
- 深交所两融: szse.cn/api/report/ShowReport(xlsx,元/股,千分位字符串)
- 深交所龙虎榜: szse.cn/api/report/ShowReport/data(JSON 结构化,含上榜原因)
- 上交所龙虎榜: query.sse.com.cn/infodisplay/showTradePublicFile.do(固定列文本,偏离值/成交量/成交金额万元)

零鉴权、零 key;两融上交所融券余额金额(rqylje)官方可能为空,取 None 不伪造。
pandas 仅在深交所两融 xlsx 路径惰性导入。
"""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import date, timedelta

from marketdata.http import market_get
from marketdata.symbol import Symbol
from marketdata.types import DragonTigerItem, MarginItem
from marketdata.vendors.base import DragonTigerVendor, MarginVendor

logger = logging.getLogger(__name__)

_UA = "Mozilla/5.0"
_SSE_REFERER = "https://www.sse.com.cn/"
_SZSE_REFERER = "https://www.szse.cn/"

_SSE_MARGIN_URL = "https://query.sse.com.cn/marketdata/tradedata/queryMargin.do"
_SZSE_MARGIN_URL = "https://www.szse.cn/api/report/ShowReport"
_SZSE_LHB_URL = "https://www.szse.cn/api/report/ShowReport/data"
_SSE_LHB_URL = "https://query.sse.com.cn/infodisplay/showTradePublicFile.do"


def _strip_number(value) -> float | None:
    """官方源数值可能是 int/float 或千分位字符串('168,401,193'/'-');拿不到一律 None。"""
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text or text == "-":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _cn_exchange(code: str) -> str | None:
    """6 位 A 股代码 → 'SH'/'SZ';北交所两融官方不覆盖,返回 None。"""
    if len(code) != 6 or not code.isdigit():
        return None
    if code.startswith(("92", "83", "87", "88", "4", "8")):
        return None
    return "SH" if code.startswith(("6", "9", "5")) else "SZ"


# ============================== 融资融券(按 symbol) ==============================

_MARGIN_FIELDS_SSE = {"rzye": "rz_balance", "rzmre": "rz_buy", "rqylje": "rq_balance",
                      "rqmcl": "rq_sell_vol"}


def _fetch_sse_margin_row(code: str, trade_date: str) -> MarginItem | None:
    """上交所两融单只明细:按日精确查询,逐页找目标代码。"""
    page_no = 1
    date_compact = trade_date.replace("-", "")
    while page_no <= 10:  # 2000/页,两市规模 <5 页,10 页防御上限
        payload = market_get(
            _SSE_MARGIN_URL, host_key="query.sse.com.cn",
            params={"isPagination": "true", "tabType": "mxtype",
                    "detailsDate": date_compact, "pageHelp.pageSize": 2000,
                    "pageHelp.pageNo": page_no, "pageHelp.beginPage": page_no,
                    "pageHelp.cacheSize": 1, "pageHelp.endPage": page_no},
            headers={"User-Agent": _UA, "Referer": _SSE_REFERER},
            timeout=12, retries=1, parse="json", log_label="上交所两融", symbol=code,
        )
        page = (payload or {}).get("pageHelp") or {}
        batch = page.get("data")
        if not isinstance(batch, list) or not batch:
            return None
        for rec in batch:
            if str(rec.get("stockCode") or "") == code:
                return MarginItem(
                    date=trade_date,
                    symbol=code,
                    rz_balance=_strip_number(rec.get("rzye")),
                    rz_buy=_strip_number(rec.get("rzmre")),
                    rq_balance=_strip_number(rec.get("rqylje")),  # 上交所常为空,如实 None
                    rq_sell_vol=_strip_number(rec.get("rqyl")),
                    rq_repay_vol=_strip_number(rec.get("rqchel")) if "rqchel" in rec else None,
                )
        total = _strip_number(page.get("total")) or 0
        if len(batch) < total:
            page_no += 1
            continue
        return None
    return None


def _fetch_szse_margin_row(code: str, trade_date: str) -> MarginItem | None:
    """深交所两融单只明细:全表 xlsx(pandas 惰性导入),千分位字符串转数值。"""
    content = market_get(
        _SZSE_MARGIN_URL, host_key="www.szse.cn",
        params={"SHOWTYPE": "xlsx", "CATALOGID": "1837_xxpl", "TABKEY": "tab2",
                "txtDate": trade_date},
        headers={"User-Agent": _UA, "Referer": _SZSE_REFERER},
        timeout=15, retries=1, parse="content", log_label="深交所两融", symbol=code,
    )
    if not content:
        return None
    try:
        import pandas as pd
        frame = pd.read_excel(io.BytesIO(content), dtype=str)
    except Exception as e:
        logger.warning(f"深交所两融 xlsx 解析失败: {e}")
        return None
    frame.columns = [re.sub(r"\s+", "", str(c)) for c in frame.columns]
    rows = frame[frame["证券代码"].astype(str).str.zfill(6) == code] if "证券代码" in frame.columns else frame.iloc[0:0]
    if rows.empty:
        return None
    rec = rows.iloc[0]
    return MarginItem(
        date=trade_date,
        symbol=code,
        rz_balance=_strip_number(rec.get("融资余额(元)")),
        rz_buy=_strip_number(rec.get("融资买入额(元)")),
        rq_balance=_strip_number(rec.get("融券余额(元)")),
        rq_sell_vol=_strip_number(rec.get("融券卖出量(股/份)")),
    )


class OfficialMarginVendor(MarginVendor):
    """融资融券官方备胎:按 symbol 前缀路由沪/深交易所;北交所不覆盖返回空。"""

    name = "official_margin"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[MarginItem]:
        if not symbols:
            return []
        # 未显式给 date 时返回空(与东财 vendor 一致,包内不偷偷调 now())
        trade_date = str((config or {}).get("date") or "").strip()
        if not trade_date:
            return []
        out: list[MarginItem] = []
        for sym in symbols:
            exch = _cn_exchange(sym.code)
            if exch is None:
                continue
            try:
                item = (_fetch_sse_margin_row(sym.code, trade_date) if exch == "SH"
                        else _fetch_szse_margin_row(sym.code, trade_date))
                if item is not None:
                    out.append(item)
            except Exception as e:
                logger.debug(f"官方两融取数异常 symbol={sym.code}: {e}")
                continue
        return out


# ============================== 龙虎榜(市场级) ==============================

# 上交所公开文件行: "(1)  600376      首开股份      10.26%       326276242          111981.32"
_SSE_LHB_ROW_RE = re.compile(
    r"\(\d+\)\s+(\d{6})\s+(\S+)\s+(-?[\d.]+)%\s+(\d+)\s+([\d.,]+)"
)


def _fetch_szse_lhb(trade_date: str) -> list[DragonTigerItem]:
    payload = market_get(
        _SZSE_LHB_URL, host_key="www.szse.cn",
        params={"SHOWTYPE": "JSON", "CATALOGID": "1842_xxpl", "TABKEY": "tab1",
                "txtStart": trade_date, "txtEnd": trade_date, "random": "0.9"},
        headers={"User-Agent": _UA, "Referer": _SZSE_REFERER + "disclosure/supervision/dealinfo/index.html"},
        timeout=15, retries=1, parse="json", log_label="深交所龙虎榜",
    )
    data = (payload or [{}])[0].get("data") if isinstance(payload, list) else None
    out: list[DragonTigerItem] = []
    for row in data or []:
        code = str(row.get("zqdm") or "")
        if not code:
            continue
        out.append(DragonTigerItem(
            trade_date=trade_date,
            symbol=code,
            name=str(row.get("zqjc") or ""),
            reason=row.get("plyy"),
            close=_strip_number(row.get("jg")),       # 收盘价(可能缺)
            change_pct=_strip_number(row.get("zdf")), # 涨跌幅(可能缺)
            buy_amt=_strip_number(row.get("bye")),    # 买入额(可能缺)
            sell_amt=_strip_number(row.get("sye")),   # 卖出额(可能缺)
            net_buy=_strip_number(row.get("jme")),    # 净买额(可能缺)
        ))
    return out


def _fetch_sse_lhb(trade_date: str) -> list[DragonTigerItem]:
    """上交所龙虎榜:公开文件为固定列文本(偏离值%/成交量股/成交金额万元),金额统一换算为元。"""
    text = market_get(
        _SSE_LHB_URL, host_key="query.sse.com.cn",
        params={"jsonCallBack": "cb", "isPagination": "false", "dateTx": trade_date},
        headers={"User-Agent": _UA, "Referer": _SSE_REFERER + "disclosure/diclosure/public/"},
        timeout=15, retries=1, parse="text", encoding="utf-8", log_label="上交所龙虎榜",
    )
    if not text or "(" not in text or ")" not in text:
        return []
    try:
        payload = json.loads(text[text.index("(") + 1:text.rindex(")")])
    except Exception:
        return []
    out: list[DragonTigerItem] = []
    seen: set[str] = set()
    reason = ""
    for line in payload.get("fileContents", []) or []:
        # 段落标题行作上榜原因:"一、有价格涨跌幅限制的日收盘价格涨幅偏离值达到7%的前五只证券:"
        stripped = line.strip()
        if stripped and not stripped.startswith("(") and (stripped.startswith(("一、", "二、", "三、", "四、", "五、", "六、"))):
            reason = stripped.rstrip(":：")
            continue
        m = _SSE_LHB_ROW_RE.match(line.strip())
        if not m:
            continue
        code, name, dev_pct, volume, amount_wan = m.groups()
        if code in seen:
            continue
        seen.add(code)
        try:
            amount_yuan = float(amount_wan.replace(",", "")) * 10000.0
        except ValueError:
            amount_yuan = None
        out.append(DragonTigerItem(
            trade_date=trade_date,
            symbol=code,
            name=name,
            reason=reason or None,
            change_pct=_strip_number(dev_pct),
            buy_amt=amount_yuan,      # 上交所公开文件只有成交金额,无买卖拆分,如实只填 amount
            net_buy=None,
        ))
    return out


class OfficialDragonTigerVendor(DragonTigerVendor):
    """龙虎榜官方备胎:沪深交易所公开数据合并;北交所无官方龙虎榜接口,不覆盖。"""

    name = "official_lhb"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[DragonTigerItem]:
        trade_date = str((config or {}).get("date") or "").strip()
        if not trade_date:
            return []
        out: list[DragonTigerItem] = []
        for fetcher in (_fetch_szse_lhb, _fetch_sse_lhb):
            try:
                out.extend(fetcher(trade_date))
            except Exception as e:
                logger.debug(f"官方龙虎榜取数异常 ({fetcher.__name__}): {e}")
                continue
        return out
