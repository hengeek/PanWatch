"""新闻资讯 vendor:xueqiu(雪球个股新闻)/ eastmoney_news(东财个股新闻搜索)/
eastmoney(东财公告),均 markets={"CN"}。

移植自 PanWatch src/collectors/news_collector.py 的 XueqiuNewsCollector /
EastMoneyStockNewsCollector / EastMoneyNewsCollector 抓取核(端点/params/headers/
_parse_item 字段全部照搬)。原实现是 async(httpx.AsyncClient),此处改为同步 market_get。

三者均**不做 since 时间过滤**——过滤统一放 client.news() 里做(需要一个"当下"锚点,
包内不允许偷偷调无参 datetime.now()/time.time());vendor 只管抓 + 解析,失败/空一律
返回 [],不 raise(market_get 失败已自动 record_error)。

雪球端点已知被阿里云 WAF 拦截(返回 HTML 挑战页而非 JSON),与是否带 cookie 无关——
检测到 HTML/非预期结构时直接 record_error 并返回 [],不强行解析。

**待实抓校准**(沙箱代理拦截真实端点,无法验证响应结构/WAF 特征字符串是否与实际一致)。
"""
from __future__ import annotations

import json as json_module
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from marketdata.http import market_get, market_post, record_error
from marketdata.symbol import Symbol
from marketdata.types import NewsArticle
from marketdata.vendors.base import NewsVendor as _NewsVendorBase

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str | None) -> str:
    return _HTML_TAG_RE.sub("", text or "").strip()


def _parse_epoch_millis(ms) -> datetime:
    """毫秒时间戳(雪球 created_at)→ UTC datetime;解析失败回退 EPOCH。"""
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return _EPOCH


def _parse_datetime_str(s, fmt: str = "%Y-%m-%d %H:%M:%S") -> datetime:
    """"%Y-%m-%d %H:%M:%S" 中国来源的当地时间字符串 → UTC datetime;解析失败依次回退到纯日期、
    再回退 EPOCH(照搬 news_collector.py 两级 try/except 的容错顺序)。"""
    text = str(s or "").strip()
    if not text:
        return _EPOCH
    try:
        return datetime.strptime(text, fmt).replace(tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(timezone.utc)
    except (ValueError, TypeError):
        pass
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").replace(tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(timezone.utc)
    except (ValueError, TypeError):
        return _EPOCH


# ---------------------------------------------------------------------------
# xueqiu(雪球个股新闻)
# ---------------------------------------------------------------------------

_XUEQIU_URL = "https://xueqiu.com/statuses/stock_timeline.json"
_XUEQIU_HOST = "xueqiu.com"
_XUEQIU_WAF_MARKERS = ("<textarea", "_waf_", "aliyun_waf", "<html")
_XUEQIU_WAF_MSG = "雪球被阿里云 WAF 拦截,纯 HTTP 无法通过,与 cookie 无关"


def _xueqiu_symbol_id(code: str) -> str:
    """A股 6 位代码 → 雪球 symbol_id(SH/SZ + code);雪球接口不识别 BJ,原值透传
    (照搬 XueqiuNewsCollector._get_symbol_id 的 SH/SZ/BJ 判断规则)。"""
    if len(code) == 6 and code.isdigit():
        if code.startswith("920") or code.startswith(("83", "87", "88")):
            return code  # BJ:雪球不识别,保留原值
        prefix = "SH" if code.startswith(("5", "6")) or code.startswith("900") else "SZ"
        return f"{prefix}{code}"
    return code


def _xueqiu_importance(title: str) -> int:
    if any(k in title for k in ("重磅", "突发", "紧急", "重大", "独家")):
        return 2
    if any(k in title for k in ("快讯", "公告", "研报", "业绩")):
        return 1
    return 0


def _looks_like_waf(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker.lower() in lowered for marker in _XUEQIU_WAF_MARKERS)


class XueqiuNewsVendor(_NewsVendorBase):
    name = "xueqiu"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[NewsArticle]:
        a_share = [s.code for s in symbols if len(s.code) == 6 and s.code.isdigit()]
        if not a_share:
            return []

        cookies = (config or {}).get("cookies") or ""
        headers = {
            "User-Agent": _UA,
            "Referer": "https://xueqiu.com/",
            "X-Requested-With": "XMLHttpRequest",
        }
        if cookies:
            headers["Cookie"] = cookies

        result: list[NewsArticle] = []
        for code in a_share:
            params = {
                "symbol_id": _xueqiu_symbol_id(code),
                "count": 15,
                "source": "自选股新闻",
                "page": 1,
            }
            text = market_get(
                _XUEQIU_URL,
                host_key=_XUEQIU_HOST,
                params=params,
                headers=headers,
                min_interval_s=0.2,
                timeout=8,
                retries=1,
                parse="text",
                symbol=code,
                log_label="雪球个股新闻",
            )
            if text is None:
                continue  # market_get 失败已 record_error

            if _looks_like_waf(text):
                record_error(_XUEQIU_WAF_MSG)
                continue

            try:
                data = json_module.loads(text)
            except (ValueError, TypeError):
                data = None
            if not isinstance(data, dict):
                record_error(_XUEQIU_WAF_MSG)
                continue

            items = data.get("list", []) or []
            for item in items:
                try:
                    article = _parse_xueqiu_item(item, code)
                    if article:
                        result.append(article)
                except Exception:
                    continue

        return result


def _parse_xueqiu_item(item: dict, code: str) -> NewsArticle | None:
    external_id = str(item.get("id", ""))
    if not external_id:
        return None

    title = item.get("title", "") or (item.get("description", "") or "")[:80]
    if not title:
        return None
    title = _strip_html(title)
    content = _strip_html(item.get("description", ""))

    publish_time = _parse_epoch_millis(item.get("created_at", 0))
    url = item.get("target", "") or f"https://xueqiu.com/{item.get('user_id', '')}/{external_id}"

    return NewsArticle(
        source="xueqiu",
        external_id=external_id,
        title=title,
        content=content[:300],
        publish_time=publish_time,
        symbols=[code],
        importance=_xueqiu_importance(title),
        url=url,
    )


# ---------------------------------------------------------------------------
# eastmoney_news(东财个股新闻搜索,search-api-web JSONP)
# ---------------------------------------------------------------------------

_EM_NEWS_URL = "https://search-api-web.eastmoney.com/search/jsonp"
_EM_NEWS_HOST = "search-api-web.eastmoney.com"
_EM_NEWS_HEADERS = {
    "User-Agent": _UA,
    "Referer": "https://so.eastmoney.com/",
    "Accept": "*/*",
}


def _eastmoney_news_importance(title: str) -> int:
    if any(k in title for k in ("重磅", "突发", "紧急", "重大", "独家")):
        return 2
    if any(k in title for k in ("快讯", "消息", "公告", "研报")):
        return 1
    return 0


def _build_search_params(keyword: str) -> dict:
    search_param = {
        "uid": "",
        "keyword": keyword,  # 用名称搜索效果远好于代码(照搬原逻辑)
        "type": ["cmsArticleWebOld"],
        "client": "web",
        "clientType": "web",
        "clientVersion": "curr",
        "param": {
            "cmsArticleWebOld": {
                "searchScope": "default",
                "sort": "default",
                "pageIndex": 1,
                "pageSize": 15,
                "preTag": "",
                "postTag": "",
            }
        },
    }
    return {"cb": "jQuery", "param": json_module.dumps(search_param, separators=(",", ":"))}


def _parse_jsonp(text: str) -> dict | None:
    """剥 JSONP 外壳:"jQuery({...})" -> {...}。非预期结构返回 None(不 raise)。"""
    stripped = (text or "").strip()
    if not (stripped.startswith("jQuery(") and stripped.endswith(")")):
        return None
    try:
        data = json_module.loads(stripped[len("jQuery("):-1])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


class EastmoneyStockNewsVendor(_NewsVendorBase):
    name = "eastmoney_news"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[NewsArticle]:
        if not symbols:
            return []
        names = (config or {}).get("symbol_names") or {}

        seen: set[str] = set()
        result: list[NewsArticle] = []
        for sym in symbols:
            code = sym.code
            keyword = names.get(code) or code  # 缺名 fallback 用代码搜索(照老逻辑)
            for article in self._search(keyword, code):
                if article.external_id in seen:
                    continue  # 同一新闻可能出现在多只股票搜索结果里,去重(照老逻辑)
                seen.add(article.external_id)
                result.append(article)
        return result

    @classmethod
    def fetch_by_keyword(cls, keyword: str) -> list[NewsArticle]:
        """按任意关键词(行业/主题词,如"新能源汽车")搜中文新闻,不需 symbol_names 映射。
        供 client.news_by_keyword 复用(照搬原 EastMoneyStockNewsCollector.fetch_by_keyword)。"""
        return cls()._search(keyword, keyword)

    def _search(self, keyword: str, symbol_tag: str) -> list[NewsArticle]:
        if not keyword:
            return []

        text = market_get(
            _EM_NEWS_URL,
            host_key=_EM_NEWS_HOST,
            params=_build_search_params(keyword),
            headers=_EM_NEWS_HEADERS,
            min_interval_s=0.2,
            timeout=8,
            retries=1,
            parse="text",
            verify=False,  # 对齐原 EastMoneyStockNewsCollector(verify_ssl=False)
            symbol=symbol_tag,
            log_label="东财个股新闻",
        )
        if text is None:
            return []

        data = _parse_jsonp(text)
        if not data or data.get("code") != 0:
            return []

        items = ((data.get("result") or {}).get("cmsArticleWebOld")) or []
        out: list[NewsArticle] = []
        for item in items:
            try:
                article = _parse_eastmoney_news_item(item, symbol_tag)
                if article:
                    out.append(article)
            except Exception:
                continue
        return out


def _parse_eastmoney_news_item(item: dict, symbol: str) -> NewsArticle | None:
    external_id = str(item.get("code", ""))
    if not external_id:
        return None

    title = item.get("title", "")
    if not title:
        return None
    title = _strip_html(title)
    content = _strip_html(item.get("content", ""))

    url = item.get("url", "") or f"https://finance.eastmoney.com/a/{external_id}.html"
    publish_time = _parse_datetime_str(item.get("date", ""))

    return NewsArticle(
        source="eastmoney_news",
        external_id=external_id,
        title=title,
        content=content,
        publish_time=publish_time,
        symbols=[symbol] if symbol else [],
        importance=_eastmoney_news_importance(title),
        url=url,
    )


# ---------------------------------------------------------------------------
# eastmoney(东财公告,ann API)
# ---------------------------------------------------------------------------

_EM_ANN_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
_EM_ANN_HOST = "np-anotice-stock.eastmoney.com"


def _ann_importance(title: str, column_names: list[str]) -> int:
    if any(k in title for k in ("重大", "业绩预告", "业绩快报", "年报", "半年报")):
        return 3
    if any(k in title for k in ("季报", "分红", "增持", "减持")):
        return 2
    if any("临时" in c for c in column_names):
        return 1
    return 0


class EastmoneyAnnNewsVendor(_NewsVendorBase):
    name = "eastmoney"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[NewsArticle]:
        a_share = sorted({s.code for s in symbols if len(s.code) == 6 and s.code.isdigit()})
        if not a_share:
            return []

        params = {
            "sr": -1,
            "page_size": int((config or {}).get("page_size") or 50),
            "page_index": 1,
            "ann_type": "A",
            "stock_list": ",".join(a_share),
            "f_node": 0,
            "s_node": 0,
        }
        headers = {"User-Agent": _UA}

        data = market_get(
            _EM_ANN_URL,
            host_key=_EM_ANN_HOST,
            params=params,
            headers=headers,
            min_interval_s=0.2,
            timeout=10,
            retries=1,
            parse="json",
            verify=False,  # 对齐原 EastMoneyNewsCollector(verify_ssl=False,东财 ann 端点 SSL 关闭)
            log_label="东财公告",
        )
        if not data or not data.get("success"):
            return []

        items = ((data.get("data") or {}).get("list")) or []
        result: list[NewsArticle] = []
        for item in items:
            try:
                codes = item.get("codes", []) or []
                stock_codes = [c.get("stock_code", "") for c in codes if c.get("stock_code")]
                if not stock_codes:
                    stock_codes = a_share[:1]
                article = _parse_ann_item(item, stock_codes)
                if article:
                    result.append(article)
            except Exception:
                continue
        return result


def _parse_ann_item(item: dict, symbols: list[str]) -> NewsArticle | None:
    external_id = str(item.get("art_code", ""))
    if not external_id:
        return None

    title = item.get("title", "")
    if not title:
        return None

    publish_time = _parse_datetime_str(item.get("notice_date", ""))

    columns = item.get("columns", []) or []
    column_names = [str(c.get("column_name") or "") for c in columns]
    importance = _ann_importance(title, column_names)

    symbol_for_url = symbols[0] if symbols else ""
    url = f"https://data.eastmoney.com/notices/detail/{symbol_for_url}/{external_id}.html"

    return NewsArticle(
        source="eastmoney",
        external_id=external_id,
        title=title,
        content="",  # 公告通常只有标题,内容需另外获取(照搬原逻辑)
        publish_time=publish_time,
        symbols=symbols,
        importance=importance,
        url=url,
    )


# ---------------------------------------------------------------------------
# szse(深交所官方公告备胎):深市(0/3 开头)走 szse.cn 官方 annList,沪市不覆盖
# (沪市公告东财 np-anotice 与巨潮二选一,东财被封时沪市暂无独立备胎)。
# 2026-12-17 实抓校准:POST /api/disc/announcement/annList,零鉴权,带 Referer。
# 端点来源 github.com/hengeek/a-stock-data SKILL.md(announcements_backup)。
# ---------------------------------------------------------------------------

_SZSE_ANN_URL = "https://www.szse.cn/api/disc/announcement/annList"
_SZSE_ANN_HOST = "www.szse.cn"
_SZSE_ANN_HEADERS = {
    "User-Agent": _UA,
    "Content-Type": "application/json",
    "Referer": "https://www.szse.cn/disclosure/listed/notice/index.html",
}


class SzseAnnNewsVendor(_NewsVendorBase):
    """深交所官方公告(深市 0/3 开头)。零鉴权,东财公告被封时兜底。"""

    name = "szse"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[NewsArticle]:
        sz_stocks = sorted({
            s.code for s in symbols
            if len(s.code) == 6 and s.code.isdigit() and s.code.startswith(("0", "3"))
        })
        if not sz_stocks:
            return []

        page_size = int((config or {}).get("page_size") or 50)
        result: list[NewsArticle] = []
        for code in sz_stocks:
            body = {
                "channelCode": ["listedNotice_disc"],
                "pageSize": page_size,
                "pageNum": 1,
                "stock": [code],
            }
            data = market_post(
                _SZSE_ANN_URL,
                host_key=_SZSE_ANN_HOST,
                json_body=body,
                headers=_SZSE_ANN_HEADERS,
                min_interval_s=0.3,
                timeout=10,
                retries=1,
                parse="json",
                log_label="深交所公告",
                symbol=code,
            )
            announcements = (data or {}).get("data") if isinstance(data, dict) else None
            if not isinstance(announcements, list):
                continue
            for item in announcements:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                attach_path = str(item.get("attachPath") or "").strip()
                publish_time = _parse_datetime_str(str(item.get("publishTime") or "")[:19])
                external_id = attach_path or f"szse-{code}-{publish_time.strftime('%Y%m%d%H%M%S')}"
                result.append(NewsArticle(
                    source="szse",
                    external_id=external_id,
                    title=title,
                    content="",
                    publish_time=publish_time,
                    symbols=[code],
                    importance=_ann_importance(title, []),
                    url=(f"https://disc.static.szse.cn/download{attach_path}" if attach_path
                         else "https://www.szse.cn/disclosure/listed/notice/index.html"),
                ))
        return result


# ---------------------------------------------------------------------------
# cninfo(巨潮公告备胎):沪深北全市场公告,补东财公告(被封)与深交所(仅深市)的缺口。
# 2026-12-18 实抓校准:orgId 需先拉官方映射表 szse_stock.json(6,273 只,模块级缓存;
# orgId 并非统一 gssx0{code} 格式,如 601318→9900002221、920309→9900046762,硬编码会
# 大量 601xxx 段查不到——照搬 a-stock-data SKILL #19 修复)。
# ---------------------------------------------------------------------------

_CNINFO_ORGID_URL = "http://www.cninfo.com.cn/new/data/szse_stock.json"
_CNINFO_ANN_URL = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
_CNINFO_HOST = "www.cninfo.com.cn"
_CNINFO_HEADERS = {
    "User-Agent": _UA,
    "Referer": "https://www.cninfo.com.cn/new/disclosure",
    "Origin": "https://www.cninfo.com.cn",
}

_CNINFO_ORGID_MAP: dict[str, str] = {}
_CNINFO_ORGID_LOADED = False


def _cninfo_orgid(code: str, config: dict) -> str:
    """查股票真实 orgId:官方映射表(进程级缓存)优先,查不到回退 config.orgid_map 或老格式。"""
    global _CNINFO_ORGID_MAP, _CNINFO_ORGID_LOADED
    if not _CNINFO_ORGID_LOADED:
        payload = market_get(
            _CNINFO_ORGID_URL, host_key=_CNINFO_HOST,
            headers={"User-Agent": _UA},
            timeout=15, retries=1, parse="json",
            log_label="巨潮orgId映射", symbol=code,
        )
        if isinstance(payload, dict):
            _CNINFO_ORGID_MAP = {
                str(s.get("code") or ""): str(s.get("orgId") or "")
                for s in payload.get("stockList") or []
                if s.get("code") and s.get("orgId")
            }
        _CNINFO_ORGID_LOADED = True  # 失败也标记,避免每次探测都重拉(下次进程重启再试)
    org = _CNINFO_ORGID_MAP.get(code) or str((config or {}).get("orgid_map", {}).get(code) or "")
    if org:
        return org
    # 老格式 fallback(仅部分老股票适用):gs + sh/sz/bj + 0 + code
    # 注意顺序:92/83/4/8(北交所)必须先于 9(B股 900x)/6/5(沪)判定,否则 920x 误判 sh
    if len(code) == 6 and code.isdigit():
        prefix = ("bj" if code.startswith(("92", "83", "87", "88", "4", "8"))
                  else "sh" if code.startswith(("6", "9", "5")) else "sz")
        return f"gs{prefix}0{code}"
    return ""


def _cninfo_ts_to_datetime(ts) -> datetime:
    """巨潮 announcementTime 是 Unix 毫秒;解析失败回退 EPOCH(包内无 now(),对齐其他 vendor 容错)。"""
    try:
        return datetime.fromtimestamp(int(ts) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return _EPOCH


class CninfoAnnNewsVendor(_NewsVendorBase):
    """巨潮公告(沪深北全市场):东财公告与深交所公告之外的第三条路,补沪市缺口。"""

    name = "cninfo"
    supports_markets = {"CN"}

    def fetch(self, symbols: list[Symbol], config: dict) -> list[NewsArticle]:
        a_share = sorted({s.code for s in symbols if len(s.code) == 6 and s.code.isdigit()})
        if not a_share:
            return []
        page_size = int((config or {}).get("page_size") or 50)
        result: list[NewsArticle] = []
        for code in a_share:
            org_id = _cninfo_orgid(code, config)
            if not org_id:
                continue
            form = {
                "stock": f"{code},{org_id}",
                "tabName": "fulltext",
                "pageSize": str(page_size),
                "pageNum": "1",
                "column": "",
                "category": "",
                "plate": "",
                "seDate": "",
                "searchkey": "",
                "secid": "",
                "sortName": "",
                "sortType": "",
                "isHLtitle": "true",
            }
            data = market_post(
                _CNINFO_ANN_URL,
                host_key=_CNINFO_HOST,
                form_body=form,
                headers=_CNINFO_HEADERS,
                min_interval_s=0.3,
                timeout=15,
                retries=1,
                parse="json",
                log_label="巨潮公告",
                symbol=code,
            )
            announcements = (data or {}).get("announcements") if isinstance(data, dict) else None
            if not isinstance(announcements, list):
                continue
            for item in announcements:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("announcementTitle") or "").strip()
                if not title:
                    continue
                announcement_id = str(item.get("announcementId") or "").strip()
                publish_time = _cninfo_ts_to_datetime(item.get("announcementTime"))
                external_id = announcement_id or f"cninfo-{code}-{publish_time.strftime('%Y%m%d%H%M%S')}"
                result.append(NewsArticle(
                    source="cninfo",
                    external_id=external_id,
                    title=title,
                    content="",
                    publish_time=publish_time,
                    symbols=[code],
                    importance=_ann_importance(title, []),
                    url=(f"https://www.cninfo.com.cn/new/disclosure/detail?annoId={announcement_id}"
                         if announcement_id
                         else "https://www.cninfo.com.cn/new/disclosure"),
                ))
        return result
