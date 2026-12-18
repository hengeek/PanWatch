"""对象式入口:注入 ConfigProvider(+可选 MetricsSink),对外提供 quotes()/health()。"""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta

from marketdata.cache import TTLCache
from marketdata.defaults import InMemoryMetricsSink
from marketdata.engine import Engine
from marketdata.http import record_error
from marketdata.ports import ConfigProvider, MetricsSink
from marketdata.registry import build_vendors
from marketdata.symbol import Symbol
from marketdata.types import (
    CapitalFlow,
    ConsensusForecast,
    CorporateEvent,
    DividendItem,
    DragonTigerItem,
    EventItem,
    FlashNews,
    Fundamentals,
    HotBoard,
    HotStock,
    IndustryHistoryPoint,
    ListingInfo,
    MarginItem,
    MarketBar,
    NewsArticle,
    NorthboundItem,
    Quote,
    Request,
    Response,
    RiskWarningStock,
    SecurityStatus,
    ShareholderItem,
    ValuationPoint,
)
from marketdata.vendors.discovery import DiscoveryVendor
from marketdata.vendors.news import EastmoneyStockNewsVendor

# 指数 secid(东财):指数与个股 secid 前缀规则不同,必须显式映射,否则按个股规则会取错标的。
# 美股指数东财K线不支持,未列入 → index_klines 返回空,fail-soft。
INDEX_SECID: dict[str, str] = {
    "000300": "1.000300",   # 沪深300
    "000001": "1.000001",   # 上证指数
    "399001": "0.399001",   # 深证成指
    "399006": "0.399006",   # 创业板指
    "HSI": "100.HSI",       # 恒生指数
}

# 指数的原始腾讯符号(index_klines 的腾讯兜底路径;美股指数东财无 secid,只能走这里,
# 腾讯对美股指数只返最近几根,短但可用)。
INDEX_TENCENT: dict[str, str] = {
    "000001": "sh000001",   # 上证指数
    "399001": "sz399001",   # 深证成指
    "399006": "sz399006",   # 创业板指
    "000300": "sh000300",   # 沪深300
    "HSI": "hkHSI",         # 恒生指数
    "IXIC": "usIXIC",       # 纳斯达克
    "DJI": "usDJI",         # 道琼斯
    "INX": "usINX",         # 标普500
}

# 公告类 vendor:发布频率低(常为交易日白天),news 聚合的 since 窗口统一放宽到 max(since_hours, 72)。
_ANNOUNCEMENT_VENDORS = frozenset({"eastmoney", "szse"})

# 标题归一化去重用的字符类:各家公告标题的标点/空格/前缀习惯不同
# ("五粮液:第七届..." vs "五 粮 液：第七届..." vs "第七届..."),
# 去掉标点空白后取前 N 个字符作近似键,同标的同键视为同一公告。
_TITLE_NORM_STRIP_RE = re.compile(r"[\s：:，,、.。\-\—()（）\[\]【】\"'“”«»]")
# 公告标题互为后缀判重的最短公共长度(归一化后字符数),防止"公告"这类短后缀误伤
_TITLE_SUFFIX_MIN_LEN = 8


def _normalize_trade_date(value) -> str:
    return str(value or "").strip()[:10].replace("/", "-")


class MarketData:
    def __init__(self, config: ConfigProvider, metrics: MetricsSink | None = None):
        self.config = config
        self.metrics = metrics or InMemoryMetricsSink()
        self._quote_engine = Engine(
            datatype="quote",
            vendors=build_vendors("quote"),
            config=config,
            metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=5.0),
            default_ttl=5.0,
        )
        self._kline_engine = Engine(
            datatype="kline",
            vendors=build_vendors("kline"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=0.0), default_ttl=0.0,
        )
        self._capital_flow_engine = Engine(
            datatype="capital_flow",
            vendors=build_vendors("capital_flow"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=0.0), default_ttl=0.0,
        )
        self._events_engine = Engine(
            datatype="events",
            vendors=build_vendors("events"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=0.0), default_ttl=0.0,
        )
        # 结构化公司事件由宿主按类型/标的增量同步到 DB,包内不缓存原始响应,
        # 避免同一批事件在同步与查询之间出现两套过期口径。
        self._corporate_events_engine = Engine(
            datatype="corporate_events",
            vendors=build_vendors("corporate_events"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=0.0), default_ttl=0.0,
        )
        # flash_news(快讯 7×24)是市场级(symbols 恒空),但仍走 Engine 做主备/缓存/健康度,
        # 与 discovery(不进 Engine)的区别是:flash_news 有多源竞争、需要统一 TTL 缓存。
        self._flash_news_engine = Engine(
            datatype="flash_news",
            vendors=build_vendors("flash_news"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=30.0), default_ttl=30.0,
        )
        # discovery(东财热门榜)是市场级、单源、非 symbol 模型,不进 Engine/不进 DataSource
        # taxonomy —— md 直接委托给 DiscoveryVendor。
        self._discovery = DiscoveryVendor()
        # news(新闻资讯)是聚合语义(并发查所有已启用源、结果合并去重),非失败转移
        # (找到一个就停),硬套 Engine 的主备模型是设计错配,故不进 Engine —— 只借 registry
        # 的 build_vendors 复用 vendor 实例,合并/去重/排序/since 过滤逻辑在 news() 里自己做。
        self._news_vendors = build_vendors("news")
        self._fundamentals_engine = Engine(
            datatype="fundamentals",
            vendors=build_vendors("fundamentals"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=300.0), default_ttl=300.0,
        )
        # 估值历史单只标的是数年日频序列,缓存全部标的会占用数百 MB 内存;
        # 榜单每次刷新只按股票逐只读取一次,故不缓存原始序列,由调用方保存派生结果。
        self._valuation_history_engine = Engine(
            datatype="valuation_history",
            vendors=build_vendors("valuation_history"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=0.0), default_ttl=0.0,
        )
        # 一致预期按日更新,6 小时 TTL 可避免同日重复抓取;条目很小,缓存有界。
        self._consensus_engine = Engine(
            datatype="consensus",
            vendors=build_vendors("consensus"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=21600.0), default_ttl=21600.0,
        )
        # 上市信息变化低频,按标的缓存一天;ST 名单每日可能变化,保留 1 小时。
        self._listing_info_engine = Engine(
            datatype="listing_info",
            vendors=build_vendors("listing_info"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=86400.0), default_ttl=86400.0,
        )
        self._industry_history_engine = Engine(
            datatype="industry_history",
            vendors=build_vendors("industry_history"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=21600.0), default_ttl=21600.0,
        )
        self._st_symbols_engine = Engine(
            datatype="st_symbols",
            vendors=build_vendors("st_symbols"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=3600.0), default_ttl=3600.0,
        )
        # 交易所目录在 vendor 内缓存 6h;状态响应缓存 5m,便于停复牌源失败后及时重试。
        self._security_status_engine = Engine(
            datatype="security_status",
            vendors=build_vendors("security_status"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=300.0), default_ttl=300.0,
        )
        # 盘后包按日期缓存 24 小时;最多保留 5 个日期,避免进程内存随历史日期膨胀。
        self._market_daily_engine = Engine(
            datatype="market_daily",
            vendors=build_vendors("market_daily"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=86400.0, max_size=5), default_ttl=86400.0,
        )
        # 龙虎榜/融资融券/股东户数/分红:市场/资金面,均走东财 datacenter 同构接口,
        # 更新频率低(日频/期频),沿用 fundamentals 同款 300s TTL。
        self._dragon_tiger_engine = Engine(
            datatype="dragon_tiger",
            vendors=build_vendors("dragon_tiger"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=300.0), default_ttl=300.0,
        )
        self._margin_engine = Engine(
            datatype="margin",
            vendors=build_vendors("margin"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=300.0), default_ttl=300.0,
        )
        self._shareholders_engine = Engine(
            datatype="shareholders",
            vendors=build_vendors("shareholders"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=300.0), default_ttl=300.0,
        )
        self._dividend_engine = Engine(
            datatype="dividend",
            vendors=build_vendors("dividend"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=300.0), default_ttl=300.0,
        )
        # 北向资金(同花顺 hexin 当日分钟累计净买入):市场级、单源,更新频率为分钟级
        # 但当日累计值短期内变化不大,沿用 flash_news 同款 60s TTL(比 300s 更贴合"盘中递增")。
        self._northbound_engine = Engine(
            datatype="northbound",
            vendors=build_vendors("northbound"),
            config=config, metrics=self.metrics,
            cache=TTLCache(default_ttl_sec=60.0), default_ttl=60.0,
        )

    def klines(
        self,
        symbol: str,
        *,
        market: str,
        days: int = 120,
        min_count: int = 1,
        required_date: str | None = None,
    ) -> list:
        """按 priority 主备取日K(不足则试下一个,全不足取最长)。返回 list[Bar]。
        指定 required_date 时,在选源阶段剔除未覆盖该交易日的响应。
        不在包内缓存(cache_ttl_sec=0);宿主自行缓存。"""
        req = Request(symbols=(symbol,), market=market, timeframe="day", limit=days,
                      extra=(("days", days),))
        expected = _normalize_trade_date(required_date)

        def validate(data: list) -> str | None:
            if expected and not any(_normalize_trade_date(getattr(bar, "date", "")) == expected for bar in data):
                return f"missing required trading date {expected}"
            return None

        resp = self._kline_engine.fetch(
            req,
            min_count=min_count,
            cache_ttl_sec=0,
            validate=validate if expected else None,
        )
        data = resp.data or []
        for bar in data:
            if not getattr(bar, "source", ""):
                bar.source = resp.vendor or ""
        return data

    def quotes(self, symbols: list[str | Symbol], *, market: str | None = None) -> list[Quote]:
        """批量报价。symbols 可跨市场:未显式给 market 时按代码自动识别并分组。"""
        groups: dict[str, list[Symbol]] = {}
        for raw in symbols:
            sym = raw if isinstance(raw, Symbol) else Symbol.parse(raw, market)
            groups.setdefault(sym.market.value, []).append(sym)

        out: list[Quote] = []
        for mkt, syms in groups.items():
            req = Request(symbols=tuple(s.code for s in syms), market=mkt)
            resp = self._quote_engine.fetch(req)
            if resp.ok and resp.data:
                for quote in resp.data:
                    if not quote.source:
                        quote.source = resp.vendor
                out.extend(resp.data)
        return out

    def index_quotes(self, tencent_symbols: list[str]) -> list[dict]:
        """按原始腾讯指数符号(sh000001/hkHSI/usDJI…)取行情,不经 Symbol.parse。

        指数代码可能与个股代码撞号(如 000001 既是平安银行又是上证指数),故走显式符号路径。
        返回 list[dict]。
        """
        from marketdata.vendors.tencent import fetch_raw
        return fetch_raw(list(tencent_symbols)) if tencent_symbols else []

    def index_klines(self, code: str, *, market: str, days: int = 120) -> list:
        """指数日K:东财 secid 主源;失败/未映射(如美股指数)走腾讯原始符号兜底;都无 → []。

        腾讯兜底修两类缺口:①东财 push2his 被代理/风控掐时 CN/HK 指数仍有数;
        ②美股指数(IXIC/DJI/INX)东财无 secid,腾讯可出(仅最近几根,短但可用)。返回 list[Bar]。
        """
        c = str(code).strip()
        secid = INDEX_SECID.get(c) or INDEX_SECID.get(c.upper())
        if secid:
            from marketdata.vendors.kline import fetch_eastmoney_kline
            bars = fetch_eastmoney_kline(secid, days)
            if bars:
                return bars
        tsym = INDEX_TENCENT.get(c) or INDEX_TENCENT.get(c.upper())
        if tsym:
            from marketdata.vendors.kline import fetch_tencent_kline_raw
            return fetch_tencent_kline_raw(tsym, days)
        return []

    def capital_flow(
        self,
        symbol: str,
        *,
        market: str = "CN",
        required_date: str | None = None,
    ) -> CapitalFlow | None:
        """单只股票资金流向。不在包内缓存(cache_ttl_sec=0);宿主自行缓存。"""
        req = Request(symbols=(symbol,), market=market)

        expected = _normalize_trade_date(required_date)

        def validate(data: list) -> str | None:
            if not data:
                return "empty capital-flow response"
            flow = data[0]
            observed = _normalize_trade_date(getattr(flow, "date", ""))
            if expected and observed != expected:
                return f"capital-flow date {observed or 'missing'} does not match {expected}"
            if expected and getattr(flow, "main_net_inflow", None) is None:
                return "capital-flow core field main_net_inflow is missing"
            return None

        resp = self._capital_flow_engine.fetch(
            req,
            cache_ttl_sec=0,
            validate=validate if expected else None,
        )
        data = resp.data or []
        if not data:
            return None
        result = data[0]
        if not getattr(result, "source", ""):
            result.source = resp.vendor or ""
        return result

    def events(self, symbols: list[str], *, market: str = "CN", since_days: int = 7) -> list[EventItem]:
        """结构化事件(东财公告)。批量 symbols。不在包内缓存(cache_ttl_sec=0);宿主自行缓存。"""
        req = Request(symbols=tuple(symbols), market=market, since_hours=since_days * 24,
                      extra=(("since_days", since_days),))
        resp = self._events_engine.fetch(req, cache_ttl_sec=0)
        return resp.data or []

    def corporate_events_response(
        self,
        symbols: list[str],
        *,
        market: str = "CN",
        since_days: int = 30,
        since_date: str | None = None,
        event_types: list[str] | tuple[str, ...] | None = None,
    ) -> Response:
        """结构化公司事件原始响应(含失败原因),供宿主同步服务按类型隔离错误。"""
        since = since_date
        if not since:
            since = (date.today() - timedelta(days=max(1, int(since_days)))).isoformat()
        req = Request(
            symbols=tuple(symbols),
            market=market,
            extra=(
                ("since_days", int(since_days)),
                ("since_date", since),
                ("event_types", tuple(event_types) if event_types else ()),
            ),
        )
        return self._corporate_events_engine.fetch(req, cache_ttl_sec=0)

    def corporate_events(
        self,
        symbols: list[str],
        *,
        market: str = "CN",
        since_days: int = 30,
        since_date: str | None = None,
        event_types: list[str] | tuple[str, ...] | None = None,
    ) -> list[CorporateEvent]:
        """结构化公司事件(东财数据中心)。失败或空结果返回 []。"""
        resp = self.corporate_events_response(
            symbols,
            market=market,
            since_days=since_days,
            since_date=since_date,
            event_types=event_types,
        )
        return resp.data or []

    def flash_news(self, *, market: str = "CN", limit: int = 50, keyword: str | None = None) -> list[FlashNews]:
        """快讯(7×24)。市场级,symbols 恒空。不在包内缓存额外一层——用 Engine 默认 30s TTL。"""
        req = Request(symbols=(), market=market, limit=limit)
        resp = self._flash_news_engine.fetch(req)
        data = resp.data or []
        if keyword:
            data = [x for x in data if keyword in (x.title or "") or keyword in (x.content or "")]
        return data

    def news(
        self,
        symbols: list[str],
        *,
        market: str = "CN",
        since_hours: int = 2,
        names: dict[str, str] | None = None,
        now: datetime | None = None,
    ) -> list[NewsArticle]:
        """新闻资讯(个股新闻 + 公告)—— 聚合语义,非失败转移:查询所有已启用源、结果合并去重,
        而非"找到一个就停"(这与 quotes()/klines() 的主备语义不同),故不经 Engine。

        对齐 PanWatch NewsCollector.fetch_all 的聚合语义:
        - 公告源(vendor="eastmoney")用 max(since_hours, 72) 更宽窗口(公告发布频率低,
          窗口太窄容易一条都捞不到);其余源用 since_hours。窗口值会透传进 vendor 的
          config(当前 3 个 vendor 均未读取——真正的 since 过滤在本方法做,vendor 内
          不允许调用无参 datetime.now())。
        - 合并后按 external_id 去重,保留先出现的(即优先级更高的源优先保留)。
        - 按 publish_time 倒序排列。
        - since 过滤需要"当下"锚点:传 now 才过滤(每条按其来源选窗口,规则同上);
          不传 now 则不过滤,原样返回全部合并结果(包内绝不偷偷调 datetime.now())。
        """
        syms = [Symbol.parse(s, market) for s in symbols]
        srcs = sorted(self.config.sources_for("news", market), key=lambda s: s.priority)

        all_articles: list[NewsArticle] = []
        for src in srcs:
            if not src.enabled:
                continue
            vendor = self._news_vendors.get(src.vendor)
            if vendor is None:
                continue
            if vendor.supports_markets and market not in vendor.supports_markets:
                continue

            window = max(since_hours, 72) if src.vendor in _ANNOUNCEMENT_VENDORS else since_hours
            call_config = {**(src.config or {}), "symbol_names": names or {}, "since_hours": window}

            t0 = time.monotonic()
            try:
                articles = vendor.fetch(syms, call_config) or []
            except Exception as e:
                latency = int((time.monotonic() - t0) * 1000)
                self.metrics.record(vendor=src.vendor, datatype="news", market=market,
                                    ok=False, count=0, latency_ms=latency, error=str(e))
                record_error(f"{src.vendor}: {type(e).__name__}: {e}")
                continue

            latency = int((time.monotonic() - t0) * 1000)
            if articles:
                self.metrics.record(vendor=src.vendor, datatype="news", market=market,
                                    ok=True, count=len(articles), latency_ms=latency)
            else:
                self.metrics.record(vendor=src.vendor, datatype="news", market=market,
                                    ok=False, count=0, latency_ms=latency, error="empty")
            all_articles.extend(articles)

        seen: set[str] = set()
        # sym_key -> 已保留公告的归一化标题列表(用于互为后缀判重)
        seen_titles: dict[tuple[str, ...], list[str]] = {}
        deduped: list[NewsArticle] = []
        for a in all_articles:
            if a.external_id in seen:
                continue
            seen.add(a.external_id)
            # 标题归一化去重:同标的 + 归一化标题相同视为同一公告/新闻,保留优先级更高的
            # 源(all_articles 按源优先级序 append)。个股新闻标题常带时效前缀(日期/时间),
            # 只对公告类源做标题去重,避免误杀不同天的快讯。
            # 公司名前缀各家习惯不同(巨潮无前缀、东财/深交所带"公司名:"),
            # 因此用互为后缀匹配而非精确键;"第七届…公告"是"五粮液第七届…公告"的后缀。
            if a.source in _ANNOUNCEMENT_VENDORS | {"cninfo"}:
                norm_title = _TITLE_NORM_STRIP_RE.sub("", a.title or "")
                sym_key = tuple(sorted(a.symbols))
                if norm_title and sym_key:
                    kept = seen_titles.setdefault(sym_key, [])
                    # 后缀匹配门槛:过短的公共后缀(如"公告")易误伤不同公告
                    if any(
                        nt.endswith(norm_title) or norm_title.endswith(nt)
                        for nt in kept
                        if min(len(nt), len(norm_title)) >= _TITLE_SUFFIX_MIN_LEN
                    ):
                        continue
                    kept.append(norm_title)
            deduped.append(a)

        deduped.sort(key=lambda a: a.publish_time, reverse=True)

        if now is not None:
            def _keep(a: NewsArticle) -> bool:
                w = max(since_hours, 72) if a.source in _ANNOUNCEMENT_VENDORS else since_hours
                return a.publish_time >= now - timedelta(hours=w)
            deduped = [a for a in deduped if _keep(a)]

        return deduped

    def news_by_keyword(self, keyword: str, *, market: str = "CN") -> list[NewsArticle]:
        """按任意关键词(行业/主题词,如"新能源汽车")搜中文新闻,不限股票代码。
        直接复用东财搜索 vendor 的 fetch_by_keyword,单一源、不经聚合/去重。
        market 目前未使用(该 vendor 只支持中文搜索),保留参数位供未来扩展。
        """
        return EastmoneyStockNewsVendor.fetch_by_keyword(keyword)

    def fundamentals(self, symbols: list[str | Symbol], *, market: str | None = None) -> list[Fundamentals]:
        """批量基本面/财务(按 symbol)。symbols 可跨市场:未显式给 market 时按代码自动识别并分组。
        照 quotes() 范式:按市场分组、每组建 Request、逐组 engine.fetch、合并结果。"""
        groups: dict[str, list[Symbol]] = {}
        for raw in symbols:
            sym = raw if isinstance(raw, Symbol) else Symbol.parse(raw, market)
            groups.setdefault(sym.market.value, []).append(sym)

        out: list[Fundamentals] = []
        for mkt, syms in groups.items():
            req = Request(symbols=tuple(s.code for s in syms), market=mkt)
            resp = self._fundamentals_engine.fetch(req)
            if resp.ok and resp.data:
                for row in resp.data:
                    if not row.source:
                        row.source = resp.vendor
                out.extend(resp.data)
        return out

    def valuation_history(
        self,
        symbol: str,
        *,
        market: str = "CN",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[ValuationPoint]:
        """单只标的的日频估值历史(PE/PB/PS/PCF),按日期升序。

        默认区间为截至今天(含)的 5 年;调用方应显式传入点时区间。
        返回空列表表示源无数据或不可用,调用方必须区分“缺失”和“低估值”。
        """
        return self.valuation_history_response(
            symbol,
            market=market,
            start_date=start_date,
            end_date=end_date,
        ).data or []

    def valuation_history_response(
        self,
        symbol: str,
        *,
        market: str = "CN",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> Response:
        """Return one symbol's valuation history with provider error details."""
        return self.valuation_histories_response(
            [symbol],
            market=market,
            start_date=start_date,
            end_date=end_date,
        )

    def valuation_histories_response(
        self,
        symbols: list[str] | tuple[str, ...],
        *,
        market: str = "CN",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> Response:
        """Fetch a bounded group of symbol histories and retry missing symbols individually.

        The group request lets Eastmoney return several stocks in one response. An
        individual retry for symbols absent from a partially populated response gives
        the normal provider chain a chance to fill only those gaps.
        """
        end = str(end_date or date.today().isoformat())
        try:
            start = str(start_date or (date.fromisoformat(end) - timedelta(days=365 * 5)).isoformat())
        except ValueError:
            start = str(date.today() - timedelta(days=365 * 5))
            end = date.today().isoformat()
        normalized = list(dict.fromkeys(
            raw.code if isinstance(raw, Symbol) else Symbol.parse(raw, market).code
            for raw in symbols
        ))
        if not normalized:
            return Response(ok=True, data=[], vendor="")
        req = Request(
            symbols=tuple(normalized),
            market=market,
            extra=(("start_date", start), ("end_date", end)),
        )
        response = self._valuation_history_engine.fetch(req)
        points = list(response.data or [])
        if not response.ok or len(normalized) == 1:
            return response

        found = {str(getattr(point, "symbol", "") or "") for point in points}
        missing = [symbol for symbol in normalized if symbol not in found]
        extra_vendors: set[str] = set()
        attempted_vendors = list(response.attempted_vendors or [])
        latency_ms = int(response.latency_ms or 0)
        for symbol in missing:
            single = Request(
                symbols=(symbol,),
                market=market,
                extra=(("start_date", start), ("end_date", end)),
            )
            fallback = self._valuation_history_engine.fetch(single)
            latency_ms += int(fallback.latency_ms or 0)
            for attempted in fallback.attempted_vendors or []:
                if attempted not in attempted_vendors:
                    attempted_vendors.append(attempted)
            if fallback.data:
                points.extend(fallback.data)
                if fallback.vendor:
                    extra_vendors.add(fallback.vendor)

        vendors = {str(response.vendor or ""), *extra_vendors} - {""}
        vendor = next(iter(vendors)) if len(vendors) == 1 else ("mixed" if vendors else "")
        points.sort(key=lambda point: (str(getattr(point, "symbol", "")), str(getattr(point, "date", ""))))
        return Response(
            ok=bool(points),
            data=points or None,
            error=response.error,
            vendor=vendor,
            latency_ms=latency_ms,
            attempted_vendors=attempted_vendors,
        )

    def consensus(self, symbol: str, *, market: str = "CN") -> list[ConsensusForecast]:
        """单只标的的机构一致预期(按财年升序)。缺失时返回 []。"""
        req = Request(symbols=(symbol,), market=market)
        resp = self._consensus_engine.fetch(req)
        return resp.data or []

    def listing_info(
        self, symbols: list[str] | tuple[str, ...], *, market: str = "CN"
    ) -> list[ListingInfo]:
        """上市/退市基础信息。缺失标的不会出现在结果中。"""
        if not symbols:
            return []
        req = Request(symbols=tuple(symbols), market=market)
        resp = self._listing_info_engine.fetch(req)
        return resp.data or []

    def industry_history(
        self,
        symbols: list[str] | tuple[str, ...] | None = None,
        *,
        market: str = "CN",
        as_of: str | None = None,
    ) -> list[IndustryHistoryPoint]:
        """申万行业分类历史(全量或指定标的)。`as_of` 只用于缓存区分。

        返回完整历史区间,由调用方按 `start_date` 解析信号日时点行业;
        源未配置或不可用时返回 []。
        """
        req = Request(
            symbols=tuple(symbols or ()),
            market=market,
            extra=(("as_of", as_of or ""),),
        )
        resp = self._industry_history_engine.fetch(req, cache_ttl_sec=21600)
        return resp.data or []

    def st_symbols(
        self, *, market: str = "CN", day: str | None = None
    ) -> list[RiskWarningStock]:
        """当日 ST/*ST/退市整理名单(市场级)。源不可用时返回 []。"""
        req = Request(symbols=(), market=market, extra=(("day", day or ""),))
        resp = self._st_symbols_engine.fetch(req, cache_ttl_sec=3600)
        return resp.data or []

    def security_status_response(
        self, date: str, *, market: str = "CN"
    ) -> Response:
        """指定交易日的全市场证券状态原始响应(含供应商错误与来源)。"""
        req = Request(symbols=(), market=market, extra=(("date", date),))
        return self._security_status_engine.fetch(req, cache_ttl_sec=300)

    def security_status(
        self, date: str, *, market: str = "CN"
    ) -> list[SecurityStatus]:
        """指定交易日的沪深北证券状态。失败或空结果返回 []。"""
        response = self.security_status_response(date, market=market)
        return response.data or []

    def market_daily_response(
        self,
        date: str,
        *,
        market: str = "CN",
        symbols: list[str] | tuple[str, ...] | None = None,
    ) -> Response:
        """单日全市场日线原始响应(含包缺失/日期不匹配/不完整的错误)。"""
        req = Request(
            symbols=tuple(symbols or ()),
            market=market,
            extra=(("date", date),),
        )
        return self._market_daily_engine.fetch(req, cache_ttl_sec=86400)

    def market_daily(
        self,
        date: str,
        *,
        market: str = "CN",
        symbols: list[str] | tuple[str, ...] | None = None,
    ) -> list[MarketBar]:
        """请求日期的全市场日线。失败或空结果返回 []。

        调用方必须显式给出日期;本方法不会用相邻交易日替代。
        """
        resp = self.market_daily_response(date, market=market, symbols=symbols)
        return resp.data or []

    def dragon_tiger(self, *, date: str | None = None, market: str = "CN") -> list[DragonTigerItem]:
        """龙虎榜(市场级,单日快照)。date 未给出时不猜测"今天",直接返回 []。"""
        req = Request(symbols=(), market=market, extra=(("date", date),))
        resp = self._dragon_tiger_engine.fetch(req)
        return resp.data or []

    def margin(self, symbols: list[str | Symbol], *, market: str | None = None,
               date: str | None = None) -> list[MarginItem]:
        """批量融资融券(按 symbol,取每只最新一条快照)。照 fundamentals() 分组范式。

        date(YYYY-MM-DD):指定交易日;官方源(official_margin)按日精确查询,必须传;
        东财源取最新一条,忽略该参数。不传时东财正常、官方源返回空(包内不猜"今天")。
        """
        groups: dict[str, list[Symbol]] = {}
        for raw in symbols:
            sym = raw if isinstance(raw, Symbol) else Symbol.parse(raw, market)
            groups.setdefault(sym.market.value, []).append(sym)

        out: list[MarginItem] = []
        for mkt, syms in groups.items():
            req = Request(symbols=tuple(s.code for s in syms), market=mkt,
                          extra=(("date", date),) if date else ())
            resp = self._margin_engine.fetch(req)
            if resp.ok and resp.data:
                out.extend(resp.data)
        return out

    def shareholders(self, symbols: list[str | Symbol], *, market: str | None = None) -> list[ShareholderItem]:
        """批量股东户数(按 symbol,取每只最新一期)。照 fundamentals() 分组范式。"""
        groups: dict[str, list[Symbol]] = {}
        for raw in symbols:
            sym = raw if isinstance(raw, Symbol) else Symbol.parse(raw, market)
            groups.setdefault(sym.market.value, []).append(sym)

        out: list[ShareholderItem] = []
        for mkt, syms in groups.items():
            req = Request(symbols=tuple(s.code for s in syms), market=mkt)
            resp = self._shareholders_engine.fetch(req)
            if resp.ok and resp.data:
                out.extend(resp.data)
        return out

    def dividend(self, symbols: list[str | Symbol], *, market: str | None = None) -> list[DividendItem]:
        """批量分红(按 symbol,返回每只全部历史)。照 fundamentals() 分组范式。"""
        groups: dict[str, list[Symbol]] = {}
        for raw in symbols:
            sym = raw if isinstance(raw, Symbol) else Symbol.parse(raw, market)
            groups.setdefault(sym.market.value, []).append(sym)

        out: list[DividendItem] = []
        for mkt, syms in groups.items():
            req = Request(symbols=tuple(s.code for s in syms), market=mkt)
            resp = self._dividend_engine.fetch(req)
            if resp.ok and resp.data:
                out.extend(resp.data)
        return out

    def northbound(self, *, market: str = "CN") -> list[NorthboundItem]:
        """北向资金(市场级,symbols 恒空)。照 flash_news() 无 symbols 范式。"""
        req = Request(symbols=(), market=market)
        resp = self._northbound_engine.fetch(req)
        return resp.data or []

    def health(self) -> dict[str, dict]:
        """每个 vendor 的内存健康度快照(成功率 / p50 延迟 / 最近错误)。"""
        return self.metrics.snapshot()

    def hot_stocks(self, **kw) -> list[HotStock]:
        """热门/异动股(东财榜单,市场级、不经 Engine)。"""
        return self._discovery.hot_stocks(**kw)

    def hot_boards(self, **kw) -> list[HotBoard]:
        """热门板块(东财榜单,市场级、不经 Engine)。"""
        return self._discovery.hot_boards(**kw)

    def board_stocks(self, **kw) -> list[HotStock]:
        """板块成分股榜单(东财,市场级、不经 Engine)。"""
        return self._discovery.board_stocks(**kw)
