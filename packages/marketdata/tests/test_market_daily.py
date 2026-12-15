"""TDX 盘后日线包:记录解析、日期严格匹配、包完整性与客户端路由。"""

from __future__ import annotations

import io
import os
import struct
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from marketdata.client import MarketData
from marketdata.defaults import StaticConfigProvider
from marketdata.ports import SourceConfig
from marketdata.symbol import Symbol
from marketdata.vendors import tdx_market_daily as tdx


def _day(value: str) -> int:
    return int(value.replace("-", ""))


def _record(
    value: str,
    *,
    close: float = 10.0,
    open_: float = 9.8,
    high: float = 10.2,
    low: float = 9.7,
    amount: float = 123456.78,
    volume: int = 10000,
) -> bytes:
    return struct.pack(
        "<IIIIIfII",
        _day(value),
        int(round(open_ * 100)),
        int(round(high * 100)),
        int(round(low * 100)),
        int(round(close * 100)),
        amount,
        volume,
        0,
    )


def _day_file(*records: bytes) -> bytes:
    return b"".join(records)


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_parse_day_file_returns_exact_date_with_prev_close():
    data = _day_file(
        _record("2026-01-05", close=9.5, volume=2000),
        _record("2026-01-06", close=10.0, volume=10000, amount=999.13),
    )

    bar = tdx.parse_day_file(data, symbol="600519", date="2026-01-06")

    assert bar is not None
    assert bar.symbol == "600519"
    assert bar.date == "2026-01-06"
    assert (bar.open, bar.high, bar.low, bar.close) == (9.8, 10.2, 9.7, 10.0)
    assert bar.prev_close == 9.5
    assert bar.volume == 10000.0
    assert bar.turnover == 999.13
    assert bar.trade_status == "trading"


def test_parse_day_file_never_falls_back_to_neighbouring_date():
    data = _day_file(_record("2026-01-05"), _record("2026-01-07"))

    assert tdx.parse_day_file(data, symbol="600519", date="2026-01-06") is None


def test_parse_day_file_marks_suspended_when_no_trade():
    data = _day_file(_record("2026-01-06", close=0.0, open_=0.0, high=0.0, low=0.0, volume=0))

    bar = tdx.parse_day_file(data, symbol="600519", date="2026-01-06")

    assert bar is not None
    assert bar.close is None
    assert bar.trade_status == "suspended"


def test_parse_day_file_ignores_trailing_partial_record():
    data = _day_file(_record("2026-01-06")) + b"\x00" * 7

    assert tdx.parse_day_file(data, symbol="600519", date="2026-01-06") is not None


def test_parse_market_daily_filters_indices_and_non_stock_codes():
    files = {
        "sh600519.day": _day_file(_record("2026-01-06")),
        "sz000001.day": _day_file(_record("2026-01-06")),
        "bj430047.day": _day_file(_record("2026-01-06")),
        "sh000001.day": _day_file(_record("2026-01-06")),  # 上证指数
        "sz399001.day": _day_file(_record("2026-01-06")),  # 深证成指
        "sh510300.day": _day_file(_record("2026-01-06")),  # ETF
        "readme.txt": b"not a day file",
    }

    bars = tdx.parse_market_daily(files.items(), date="2026-01-06", min_symbols=3)

    assert [bar.symbol for bar in bars] == ["000001", "430047", "600519"]


def test_parse_market_daily_filters_requested_symbols():
    files = {
        "sh600519.day": _day_file(_record("2026-01-06")),
        "sz000001.day": _day_file(_record("2026-01-06")),
    }

    bars = tdx.parse_market_daily(
        files.items(), date="2026-01-06", min_symbols=0, symbols={"000001"}
    )

    assert [bar.symbol for bar in bars] == ["000001"]


def test_parse_market_daily_marks_requested_symbols_absent():
    files = {"sh600519.day": _day_file(_record("2026-01-06"))}

    bars = tdx.parse_market_daily(
        files.items(), date="2026-01-06", min_symbols=0, symbols={"000001", "600519"}
    )

    assert [(bar.symbol, bar.trade_status) for bar in bars] == [
        ("000001", "missing"),
        ("600519", "trading"),
    ]
    missing = bars[0]
    assert missing.close is None and missing.volume == 0.0


def test_parse_market_daily_raises_on_date_mismatch():
    files = {"sh600519.day": _day_file(_record("2026-01-05"))}

    with pytest.raises(tdx.VendorError, match="2026-01-06"):
        tdx.parse_market_daily(files.items(), date="2026-01-06", min_symbols=0)


def test_parse_market_daily_raises_when_below_min_symbols():
    files = {
        "sh600519.day": _day_file(_record("2026-01-06")),
        "sz000001.day": _day_file(_record("2026-01-06")),
    }

    with pytest.raises(tdx.VendorError, match="不完整"):
        tdx.parse_market_daily(files.items(), date="2026-01-06", min_symbols=3)


def test_vendor_symbol_filter_skips_package_threshold(tmp_path):
    path = tmp_path / "daily.zip"
    path.write_bytes(_zip({"sh600519.day": _day_file(_record("2026-01-06"))}))

    bars = tdx.TdxMarketDailyVendor().fetch(
        [Symbol.parse("600519", market="CN")],
        {"date": "2026-01-06", "zip_path": str(path), "min_symbols": 1000},
    )

    assert [bar.symbol for bar in bars] == ["600519"]


def test_vendor_downloads_url_zip_once_for_multiple_dates(monkeypatch, tmp_path):
    payload = _zip(
        {
            r"sh\lday\sh600519.day": _day_file(
                _record("2026-01-05"), _record("2026-01-06")
            ),
            r"sz\lday\sz000001.day": _day_file(_record("2026-01-06")),
        }
    )
    downloaded: list[str] = []

    def fake_download(url, dest, **kwargs):
        assert url.endswith("hsjday.zip")
        downloaded.append(dest)
        with open(dest, "wb") as handle:
            handle.write(payload)
        return dest

    monkeypatch.setattr(tdx, "market_download", fake_download)
    config = {
        "zip_url": "https://data.example/hsjday.zip",
        "min_symbols": 0,
        "cache_dir": str(tmp_path),
    }

    first = tdx.TdxMarketDailyVendor().fetch([], {**config, "date": "2026-01-06"})
    second = tdx.TdxMarketDailyVendor().fetch([], {**config, "date": "2026-01-05"})
    third = tdx.TdxMarketDailyVendor().fetch([], {**config, "date": "2026-01-06"})

    assert [bar.symbol for bar in first] == ["000001", "600519"]
    assert [bar.symbol for bar in second] == ["600519"]
    assert [bar.symbol for bar in third] == ["000001", "600519"]
    assert len(downloaded) == 1
    digest = tdx.hashlib.sha1(b"https://data.example/hsjday.zip").hexdigest()[:12]
    cached = Path(downloaded[0]).parent / f"tdx-{digest}.zip"
    assert cached.is_file() and cached.stat().st_size == len(payload)
    assert not list(tmp_path.glob("*.part-*"))


def test_should_refresh_today_before_package_ready(monkeypatch, tmp_path):
    tz = tdx._package_timezone({})
    path = tmp_path / "package.zip"
    path.write_bytes(b"x")
    before_ready = datetime(2026, 1, 6, 15, 30, tzinfo=tz)
    after_ready = datetime(2026, 1, 6, 16, 30, tzinfo=tz)

    os.utime(path, (before_ready.timestamp(), before_ready.timestamp()))
    monkeypatch.setattr(tdx, "_now", lambda config: before_ready)
    assert tdx._should_refresh(path, "2026-01-06", {}) is True

    os.utime(path, (after_ready.timestamp(), after_ready.timestamp()))
    monkeypatch.setattr(tdx, "_now", lambda config: after_ready)
    assert tdx._should_refresh(path, "2026-01-06", {}) is False
    # 历史日期直接复用更晚的包,不再重复下载。
    assert tdx._should_refresh(path, "2026-01-05", {}) is False
    # 包比请求日期更旧时必须刷新。
    monkeypatch.setattr(
        tdx, "_now", lambda config: datetime(2026, 1, 8, 10, 0, tzinfo=tz)
    )
    assert tdx._should_refresh(path, "2026-01-07", {}) is True


def test_should_refresh_rejects_future_date(monkeypatch, tmp_path):
    tz = tdx._package_timezone({})
    path = tmp_path / "package.zip"
    path.write_bytes(b"x")
    monkeypatch.setattr(tdx, "_now", lambda config: datetime(2026, 1, 6, 16, 30, tzinfo=tz))

    with pytest.raises(tdx.VendorError, match="未来"):
        tdx._should_refresh(path, "2026-01-07", {})


def test_vendor_requires_explicit_date():
    with pytest.raises(tdx.VendorError, match="date"):
        tdx.TdxMarketDailyVendor().fetch([], {})


def test_vendor_rejects_bad_date():
    with pytest.raises(tdx.VendorError, match="格式错误"):
        tdx.TdxMarketDailyVendor().fetch([], {"date": "2026/01/06"})


def test_vendor_requires_configured_source():
    with pytest.raises(tdx.VendorError, match="zip_url / zip_path"):
        tdx.TdxMarketDailyVendor().fetch([], {"date": "2026-01-06"})


def test_vendor_reads_local_zip(tmp_path):
    path = tmp_path / "daily.zip"
    path.write_bytes(
        _zip(
            {
                "vipdoc/sh/lday/sh600519.day": _day_file(_record("2026-01-06")),
                "vipdoc/sz/lday/sz000001.day": _day_file(_record("2026-01-06")),
            }
        )
    )

    bars = tdx.TdxMarketDailyVendor().fetch(
        [], {"date": "2026-01-06", "zip_path": str(path), "min_symbols": 0}
    )

    assert [bar.symbol for bar in bars] == ["000001", "600519"]


def test_vendor_reads_local_directory(tmp_path):
    root = tmp_path / "vipdoc"
    (root / "sh" / "lday").mkdir(parents=True)
    (root / "sh" / "lday" / "sh600519.day").write_bytes(_day_file(_record("2026-01-06")))

    bars = tdx.TdxMarketDailyVendor().fetch(
        [], {"date": "2026-01-06", "zip_path": str(root), "min_symbols": 0}
    )

    assert [bar.symbol for bar in bars] == ["600519"]


def test_vendor_reports_missing_local_package(tmp_path):
    with pytest.raises(tdx.VendorError, match="不存在"):
        tdx.TdxMarketDailyVendor().fetch(
            [], {"date": "2026-01-06", "zip_path": str(tmp_path / "missing.zip")}
        )


def test_vendor_rejects_invalid_zip(tmp_path):
    path = tmp_path / "daily.zip"
    path.write_bytes(b"not-a-zip")

    with pytest.raises(tdx.VendorError, match="zip"):
        tdx.TdxMarketDailyVendor().fetch(
            [], {"date": "2026-01-06", "zip_path": str(path), "min_symbols": 0}
        )


def test_client_market_daily_routes_by_date_and_caches(tmp_path):
    path = tmp_path / "daily.zip"
    path.write_bytes(
        _zip({"sh600519.day": _day_file(_record("2026-01-06", close=12.34))})
    )
    md = MarketData(
        config=StaticConfigProvider(
            {
                "market_daily": [
                    SourceConfig(
                        vendor="tdx",
                        priority=1,
                        config={
                            "zip_path": str(path),
                            "min_symbols": 0,
                        },
                    )
                ]
            }
        )
    )

    first = md.market_daily("2026-01-06")
    second = md.market_daily("2026-01-06")

    assert [bar.symbol for bar in first] == ["600519"]
    assert first[0].close == 12.34
    assert second == first
    assert md.market_daily_response("2026-01-07").ok is False


def test_client_market_daily_returns_empty_on_failure(tmp_path):
    md = MarketData(
        config=StaticConfigProvider(
            {"market_daily": [SourceConfig(vendor="tdx", priority=1, config={})]}
        )
    )

    assert md.market_daily("2026-01-06") == []
    assert md.market_daily_response("2026-01-06").ok is False


def test_client_market_daily_passes_symbol_filter(tmp_path):
    path = tmp_path / "daily.zip"
    path.write_bytes(
        _zip(
            {
                "sh600519.day": _day_file(_record("2026-01-06")),
                "sz000001.day": _day_file(_record("2026-01-06")),
            }
        )
    )
    md = MarketData(
        config=StaticConfigProvider(
            {
                "market_daily": [
                    SourceConfig(
                        vendor="tdx",
                        priority=1,
                        config={"zip_path": str(path), "min_symbols": 0},
                    )
                ]
            }
        )
    )

    bars = md.market_daily("2026-01-06", symbols=["600519"])

    assert [bar.symbol for bar in bars] == ["600519"]


def test_client_market_daily_cache_keeps_at_most_five_dates(tmp_path):
    dates = [f"2026-01-{day:02d}" for day in range(5, 11)]
    path = tmp_path / "daily.zip"
    path.write_bytes(
        _zip(
            {
                "sh600519.day": _day_file(
                    *[_record(day, close=10.0 + index) for index, day in enumerate(dates)]
                )
            }
        )
    )
    md = MarketData(
        config=StaticConfigProvider(
            {
                "market_daily": [
                    SourceConfig(
                        vendor="tdx",
                        priority=1,
                        config={"zip_path": str(path), "min_symbols": 0},
                    )
                ]
            }
        )
    )

    for day in dates:
        assert md.market_daily(day)

    assert len(md._market_daily_engine.cache) == 5


def test_vendor_filters_by_symbol_objects(tmp_path):
    path = tmp_path / "daily.zip"
    path.write_bytes(
        _zip(
            {
                "sh600519.day": _day_file(_record("2026-01-06")),
                "sz000001.day": _day_file(_record("2026-01-06")),
            }
        )
    )

    bars = tdx.TdxMarketDailyVendor().fetch(
        [Symbol.parse("000001", market="CN")],
        {"date": "2026-01-06", "zip_path": str(path), "min_symbols": 0},
    )

    assert [bar.symbol for bar in bars] == ["000001"]
