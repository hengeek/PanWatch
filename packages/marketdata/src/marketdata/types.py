"""请求 / 响应 / 行情数据类型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True)
class Request:
    """一次数据请求。frozen=True 便于做缓存键。"""

    symbols: tuple[str, ...] = ()
    market: str = "CN"
    timeframe: str = "day"
    limit: int = 120
    since_hours: int = 12
    extra: tuple[tuple[str, Any], ...] = ()

    def cache_key(self, datatype: str) -> str:
        sym = ",".join(self.symbols)
        extra = ",".join(f"{k}={v}" for k, v in self.extra)
        return f"{datatype}|{self.market}|{self.timeframe}|{self.limit}|{self.since_hours}|{sym}|{extra}"


@dataclass
class Quote:
    """标准化实时报价。字段对齐 _parse_tencent_line 的产出。"""

    symbol: str
    market: str
    current_price: float
    name: str = ""
    prev_close: float | None = None
    open_price: float | None = None
    high_price: float | None = None
    low_price: float | None = None
    change_amount: float | None = None
    change_pct: float | None = None
    volume: float | None = None
    turnover: float | None = None
    turnover_rate: float | None = None
    volume_ratio: float | None = None
    pe_ratio: float | None = None
    circulating_market_value: float | None = None
    total_market_value: float | None = None
    timestamp: datetime = field(default_factory=datetime.now)
    # Source trading date, distinct from the time at which a quote was fetched.
    quote_date: date | None = None
    source_timestamp: datetime | None = None
    source: str = ""


@dataclass
class Bar:
    """标准化日K(对齐 PanWatch KlineData:date/open/close/high/low/volume)。"""

    date: str
    open: float
    close: float
    high: float
    low: float
    volume: float = 0.0
    source: str = ""


@dataclass
class CapitalFlow:
    """资金流向(对齐 PanWatch src/collectors/capital_flow_collector.CapitalFlow)。"""

    symbol: str
    name: str
    main_net_inflow: float | None = None      # 主力净流入
    main_net_inflow_pct: float | None = None   # 主力净流入占比
    super_net_inflow: float | None = None      # 超大单净流入
    big_net_inflow: float | None = None        # 大单净流入
    mid_net_inflow: float | None = None        # 中单净流入
    small_net_inflow: float | None = None      # 小单净流入
    main_net_5d: float | None = None           # 5日主力净流入
    date: str = ""                            # 最新资金流交易日
    source: str = ""                          # 返回该记录的数据源


@dataclass(frozen=True)
class HotStock:
    """热门/异动股(对齐 PanWatch src/collectors/discovery_collector.HotStock)。"""

    symbol: str
    market: str
    name: str
    price: float | None
    change_pct: float | None
    turnover: float | None
    volume: float | None


@dataclass(frozen=True)
class HotBoard:
    """热门板块(对齐 PanWatch src/collectors/discovery_collector.HotBoard)。"""

    code: str
    name: str
    change_pct: float | None
    change_amount: float | None
    turnover: float | None


@dataclass
class EventItem:
    """结构化事件(对齐 PanWatch src/collectors/events_collector.EventItem)。"""

    source: str
    external_id: str
    event_type: str
    title: str
    publish_time: datetime
    symbols: list[str]
    importance: int
    url: str


@dataclass
class CorporateEvent:
    """结构化公司事件(东财数据中心:业绩预告/调研/增减持/回购/质押/IPO)。

    事件日期与公告日期分列:前者是该事件对应的业务日期(报告期、接待日、
    变动截止日、统计日、申购日),后者是源侧披露日期。缺失字段保持空值,
    不从标题或其他类型事件推断。
    """

    source: str
    external_id: str
    event_type: str
    symbol: str = ""
    name: str = ""
    title: str = ""
    summary: str = ""
    event_date: str | None = None
    notice_date: str | None = None
    importance: int = 0
    url: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class ListingInfo:
    """上市/退市基础信息(Baostock,CN)。

    `ipo_date` / `out_date` 为源侧实际日期;缺失保持 None。
    `status` 归一为 listed / delisted / unknown。
    """

    symbol: str
    name: str = ""
    ipo_date: str | None = None
    out_date: str | None = None
    status: str = "unknown"
    source: str = ""


@dataclass
class IndustryHistoryPoint:
    """申万行业分类历史区间。

    `start_date` 是本次分类生效日;区间结束由同一 symbol 的下一条记录推导。
    源未提供名称时保留空字符串,不根据代码猜测名称。
    """

    symbol: str
    industry_code: str = ""
    l1_code: str = ""
    l2_code: str = ""
    l1_name: str = ""
    l2_name: str = ""
    start_date: str = ""
    update_date: str | None = None
    source: str = ""


@dataclass
class MarketBar:
    """单日全市场日线(通达信盘后包,CN)。

    `volume` 与 `turnover` 使用源侧口径(股/元),不做手数换算。
    `exchange` 为 SH / SZ / BJ。
    `prev_close` 是同一文件中请求日期前一条原始收盘价;没有前一条时为 None。
    `trade_status` 为 trading / suspended / missing / unknown。`missing` 表示
    请求日期在该标的历史区间内,但源文件没有对应记录;不能单独据此认定停牌。
    """

    symbol: str
    date: str
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    volume: float | None = None
    turnover: float | None = None
    prev_close: float | None = None
    trade_status: str = "unknown"
    exchange: str = ""


@dataclass
class RiskWarningStock:
    """风险警示板/ST 名单条目。`observed_at` 为名单观测日或抓取时间。"""

    symbol: str
    name: str = ""
    observed_at: str = ""
    source: str = ""


@dataclass(frozen=True)
class SecurityStatus:
    """独立证券状态快照(沪/深/北交所目录 + 指定交易日停复牌记录)。

    交易所名录是当前目录,不是历史名录;`observed_at` 保留抓取时间。
    只有目录中明确存在的代码才可判为当前正常/风险警示,目录缺失不推断退市。
    `trading_status` 只在精确日期停复牌接口成功时取 trading/suspended。
    """

    symbol: str
    name: str = ""
    security_status: str = "unknown"
    trading_status: str = "unknown"
    trade_date: str = ""
    observed_at: str = ""
    security_source: str = ""
    trading_source: str = ""
    halt_reason: str = ""
    halt_period: str = ""
    trading_error: str = ""
    security_evidence_url: str = ""
    trading_evidence_url: str = ""


@dataclass
class Fundamentals:
    """标准化基本面/财务数据(按 symbol)。估值类字段/财报类字段来源不同、可能分批到位,
    拿不到的字段一律 None,不伪造。"""

    symbol: str
    market: str
    name: str = ""
    # —— 估值类 ——
    pe_ttm: float | None = None                    # 市盈率(TTM)
    pe_static: float | None = None                  # 市盈率(静态)
    pb: float | None = None                         # 市净率
    ps_ttm: float | None = None                     # 市销率(TTM)
    total_market_value: float | None = None         # 总市值(亿)
    circulating_market_value: float | None = None   # 流通市值(亿)
    dividend_yield: float | None = None             # 股息率(%)
    total_shares: float | None = None               # 总股本(股)
    float_shares: float | None = None                # 流通股本(股)
    # —— 财报类 ——
    eps: float | None = None                        # 每股收益
    bps: float | None = None                        # 每股净资产
    roe: float | None = None                        # 净资产收益率(%)
    revenue: float | None = None                    # 营业收入
    net_profit: float | None = None                 # 归母净利润
    gross_margin: float | None = None               # 毛利率(%)
    net_margin: float | None = None                 # 净利率(%)
    revenue_yoy: float | None = None                # 营收同比增长(%)
    net_profit_yoy: float | None = None             # 净利润同比增长(%)
    report_date: str = ""                           # 报告期(原样字符串,不做日期解析)
    source: str = ""                                 # 实际返回该对象的 provider
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class ValuationPoint:
    """个股日频估值历史点(Baostock / Eastmoney,CN)。

    只承载源侧实际返回的字段;缺失一律 None,不用 0 或推测值填充。
    trade_status 归一为 trading / suspended / unknown。
    """

    date: str
    pe_ttm: float | None = None
    pb: float | None = None
    ps_ttm: float | None = None
    pcf: float | None = None
    turnover_rate: float | None = None
    trade_status: str = "unknown"
    is_st: bool | None = None
    source: str = ""
    symbol: str = ""


@dataclass
class ConsensusForecast:
    """机构一致预期(同花顺 F10,按财年)。

    只保留页面明确给出年度、均值 EPS 和机构数的记录;缺失字段保持 None,
    不把页面缺失推断成 0 或沿用相邻年度。
    """

    symbol: str = ""
    fiscal_year: int = 0
    eps_avg: float | None = None
    analyst_count: int | None = None
    source: str = ""
    observed_at: str = ""


@dataclass
class DragonTigerItem:
    """龙虎榜(东财每日龙虎榜明细,市场级,按 date 过滤)。字段待实抓校准。"""

    trade_date: str
    symbol: str
    name: str = ""
    reason: str | None = None          # 上榜原因
    close: float | None = None         # 收盘价
    change_pct: float | None = None    # 涨跌幅(%)
    net_buy: float | None = None       # 龙虎榜净买额(元)
    buy_amt: float | None = None       # 龙虎榜买入额(元)
    sell_amt: float | None = None      # 龙虎榜卖出额(元)
    turnover_pct: float | None = None  # 换手率(%)


@dataclass
class MarginItem:
    """融资融券(东财 datacenter,按 symbol,取最新一条快照)。字段待实抓校准。"""

    date: str
    symbol: str
    rz_balance: float | None = None     # 融资余额(元)
    rz_buy: float | None = None         # 融资买入额(元)
    rz_repay: float | None = None       # 融资偿还额(元)
    rq_balance: float | None = None     # 融券余额(元)
    rq_sell_vol: float | None = None    # 融券卖出量(股)
    rq_repay_vol: float | None = None   # 融券偿还量(股)
    total_balance: float | None = None  # 两融余额(元)


@dataclass
class ShareholderItem:
    """股东户数(东财 datacenter,按 symbol,取最新一期)。字段待实抓校准。"""

    report_date: str
    symbol: str
    holder_num: int | None = None      # 股东户数
    change_num: int | None = None      # 户数变化(较上期)
    change_ratio: float | None = None  # 户数环比变化(%)
    avg_shares: float | None = None    # 户均持股(股)


@dataclass
class DividendItem:
    """分红(东财 datacenter,按 symbol,返回该只全部历史)。字段待实抓校准。"""

    ex_date: str
    symbol: str
    dividend_per_share: float | None = None  # 每股派息(税前,元)
    transfer_ratio: float | None = None      # 每10股转增(股)
    bonus_ratio: float | None = None         # 每10股送股(股)
    progress: str = ""                       # 方案进度


@dataclass
class NorthboundItem:
    """北向资金(同花顺 hexin 当日分钟累计净买入,市场级,取当日末值快照)。
    字段待实抓校准(沙箱代理拦截,无法验证真实响应结构)。"""

    date: str
    hgt_net: float | None = None   # 沪股通净买入(亿元)
    sgt_net: float | None = None   # 深股通净买入(亿元)⚠️ 近期不可靠(可能 NaN/量级异常),需容错
    total_net: float | None = None  # 北向合计=hgt_net+sgt_net;任一为 None 则 None(不臆造)
    time: str = ""                  # 末值对应的分钟时间点(可选)


@dataclass
class FlashNews:
    """快讯(7×24,对齐 cls/sina/eastmoney 快讯流)。市场级,symbols 可空。"""

    source: str
    external_id: str
    title: str
    content: str
    publish_time: datetime
    symbols: list[str] = field(default_factory=list)
    importance: int = 0
    url: str = ""


@dataclass
class NewsArticle:
    """新闻资讯(个股新闻+公告,对齐 PanWatch src/collectors/news_collector.NewsItem)。
    来源可为 xueqiu(雪球个股新闻)/ eastmoney_news(东财个股新闻搜索)/ eastmoney(东财公告)。"""

    source: str
    external_id: str
    title: str
    content: str
    publish_time: datetime
    symbols: list[str] = field(default_factory=list)
    importance: int = 0
    url: str = ""


@dataclass
class Response:
    """Engine 返回:承载 payload + 命中的 vendor/延迟。"""

    ok: bool
    data: Any = None
    error: str = ""
    vendor: str = ""
    latency_ms: int = 0
    attempted_vendors: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        if self.data is None:
            return True
        if isinstance(self.data, (list, tuple, dict, set)) and len(self.data) == 0:
            return True
        return False
