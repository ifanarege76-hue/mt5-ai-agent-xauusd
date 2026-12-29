"""Market data providers for XAUUSD (Mock, Yahoo Finance GC=F, TwelveData, MetaApi)."""

from __future__ import annotations

import json
import math
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .config import AppConfig

TIMEFRAME_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}

YAHOO_INTERVAL_MAP = {
    "M1": ("1m", "2d"),
    "M5": ("5m", "5d"),
    "M15": ("15m", "5d"),
    "M30": ("30m", "1mo"),
    "H1": ("60m", "1mo"),
    "H4": ("60m", "3mo"),
    "D1": ("1d", "1y"),
}

TWELVEDATA_INTERVAL_MAP = {
    "M1": "1min",
    "M5": "5min",
    "M15": "15min",
    "M30": "30min",
    "H1": "1h",
    "H4": "4h",
    "D1": "1day",
}

METAAPI_TIMEFRAME_MAP = {
    "M1": "1m",
    "M5": "5m",
    "M15": "15m",
    "M30": "30m",
    "H1": "1h",
    "H4": "4h",
    "D1": "1d",
}


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "mt5-ai-agent/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _aggregate_h4(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not candles:
        return []
    buckets: dict[int, list[dict[str, Any]]] = {}
    for c in candles:
        bucket = (int(c["time"]) // 14400) * 14400
        buckets.setdefault(bucket, []).append(c)
    result = []
    for ts in sorted(buckets):
        group = buckets[ts]
        result.append(
            {
                "time": ts,
                "open": group[0]["open"],
                "high": max(x["high"] for x in group),
                "low": min(x["low"] for x in group),
                "close": group[-1]["close"],
                "volume": sum(x.get("volume", 0.0) for x in group),
            }
        )
    return result


class MarketDataError(RuntimeError):
    """Raised when a market data provider fails."""


class MockMarketDataProvider:
    """Deterministic + smoothly evolving synthetic XAUUSD feed for offline testing."""

    def __init__(self, base_price: float = 2642.50):
        self.base_price = base_price

    def fetch(self, symbol: str, timeframe: str, count: int = 120) -> tuple[list[dict[str, Any]], str]:
        tf_sec = TIMEFRAME_SECONDS.get(timeframe, 900)
        now = int(time.time())
        end_bucket = (now // tf_sec) * tf_sec

        # Seed smoothly per minute so refreshes feel alive while staying coherent.
        step_index = now // 5
        candles: list[dict[str, Any]] = []
        price = self.base_price - 18.0
        for i in range(count):
            t = end_bucket - (count - 1 - i) * tf_sec
            # Deterministic wave + gentle drift + micro-randomness tied to bar timestamp.
            rng = random.Random(t // tf_sec + (step_index if i == count - 1 else 0))
            wave = math.sin(i / 8.5) * 2.1 + math.cos(i / 17.0) * 1.4
            drift = 0.14 if i > count // 2 else -0.05
            volatility = 2.8 if tf_sec <= 900 else (5.5 if tf_sec <= 3600 else 10.5)
            delta = (rng.uniform(-0.8, 0.8) * volatility * 0.6) + (wave * 0.25) + drift
            open_p = price
            close_p = max(1800.0, open_p + delta)
            wick_up = abs(rng.gauss(0.55, 0.35)) * volatility * 0.45
            wick_down = abs(rng.gauss(0.55, 0.35)) * volatility * 0.45
            high_p = max(open_p, close_p) + wick_up
            low_p = min(open_p, close_p) - wick_down
            candles.append(
                {
                    "time": t,
                    "open": round(open_p, 2),
                    "high": round(high_p, 2),
                    "low": round(low_p, 2),
                    "close": round(close_p, 2),
                    "volume": round(rng.uniform(450, 1850), 1),
                }
            )
            price = close_p

        return candles, "SIMULASI"


class YahooFinanceProvider:
    """Fetches XAU gold futures (GC=F) OHLCV from Yahoo Finance chart API."""

    def fetch(self, symbol: str, timeframe: str, count: int = 120) -> tuple[list[dict[str, Any]], str]:
        yahoo_sym = "GC=F" if "XAU" in symbol.upper() else symbol
        interval, rng = YAHOO_INTERVAL_MAP.get(timeframe, ("15m", "5d"))
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(yahoo_sym)}"
            f"?interval={interval}&range={rng}"
        )
        data = _http_get_json(url, timeout=8.0)
        result = (data.get("chart", {}).get("result") or [None])[0]
        if not result:
            raise MarketDataError("Yahoo Finance tidak mengembalikan data chart.")

        timestamps = result.get("timestamp") or []
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []

        candles: list[dict[str, Any]] = []
        for ts, o, h, l, c, v in zip(timestamps, opens, highs, lows, closes, volumes):
            if None in (o, h, l, c):
                continue
            candles.append(
                {
                    "time": int(ts),
                    "open": round(float(o), 2),
                    "high": round(float(h), 2),
                    "low": round(float(l), 2),
                    "close": round(float(c), 2),
                    "volume": float(v or 0.0),
                }
            )

        if timeframe == "H4":
            candles = _aggregate_h4(candles)
        if len(candles) < 30:
            raise MarketDataError("Data Yahoo Finance terlalu sedikit.")
        return candles[-count:], "YAHOO (GC=F)"


class TwelveDataProvider:
    """Fetches spot XAU/USD candles via TwelveData API (requires TWELVEDATA_API_KEY)."""

    def __init__(self, api_key: str):
        self.api_key = api_key

    def fetch(self, symbol: str, timeframe: str, count: int = 120) -> tuple[list[dict[str, Any]], str]:
        if not self.api_key:
            raise MarketDataError("TWELVEDATA_API_KEY belum diisi.")
        td_symbol = "XAU/USD" if symbol.upper() == "XAUUSD" else symbol
        interval = TWELVEDATA_INTERVAL_MAP.get(timeframe, "15min")
        params = urllib.parse.urlencode(
            {
                "symbol": td_symbol,
                "interval": interval,
                "outputsize": count,
                "apikey": self.api_key,
            }
        )
        data = _http_get_json(f"https://api.twelvedata.com/time_series?{params}", timeout=8.0)
        values = data.get("values")
        if not values:
            raise MarketDataError(data.get("message", "TwelveData tidak mengembalikan candle."))
        candles = []
        for row in reversed(values):
            candles.append(
                {
                    "time": int(time.mktime(time.strptime(row["datetime"], "%Y-%m-%d %H:%M:%S"))),
                    "open": round(float(row["open"]), 2),
                    "high": round(float(row["high"]), 2),
                    "low": round(float(row["low"]), 2),
                    "close": round(float(row["close"]), 2),
                    "volume": float(row.get("volume", 0.0) or 0.0),
                }
            )
        if len(candles) < 30:
            raise MarketDataError("Data TwelveData terlalu sedikit.")
        return candles[-count:], "TWELVEDATA"


class MetaApiMarketDataProvider:
    """Fetches live MT5 candles via MetaApi Cloud REST API."""

    def __init__(self, token: str, account_id: str, region: str = "new-york"):
        self.token = token
        self.account_id = account_id
        self.region = region

    def fetch(self, symbol: str, timeframe: str, count: int = 120) -> tuple[list[dict[str, Any]], str]:
        if not (self.token and self.account_id):
            raise MarketDataError("METAAPI_TOKEN / METAAPI_ACCOUNT_ID belum diisi.")
        tf = METAAPI_TIMEFRAME_MAP.get(timeframe, "15m")
        url = (
            f"https://mt-market-data-client-api-v1.{self.region}.agiliumtrade.ai"
            f"/users/current/accounts/{self.account_id}/historical-market-data"
            f"/symbols/{urllib.parse.quote(symbol)}/timeframes/{tf}/candles?limit={count}"
        )
        raw = _http_get_json(url, headers={"auth-token": self.token, "User-Agent": "mt5-ai-agent/1.0"}, timeout=10.0)
        if not isinstance(raw, list) or len(raw) < 30:
            raise MarketDataError("MetaApi tidak mengembalikan cukup candle.")
        candles = []
        for c in raw:
            iso = str(c["time"]).replace("Z", "+00:00")
            from datetime import datetime

            ts = int(datetime.fromisoformat(iso).timestamp())
            candles.append(
                {
                    "time": ts,
                    "open": round(float(c["open"]), 2),
                    "high": round(float(c["high"]), 2),
                    "low": round(float(c["low"]), 2),
                    "close": round(float(c["close"]), 2),
                    "volume": float(c.get("tickVolume", 0.0) or 0.0),
                }
            )
        return candles[-count:], "METAAPI MT5"


class MarketDataService:
    """Selects provider according to config with clear labeling and safe fallback."""

    def __init__(self, config: AppConfig):
        self.config = config
        self.mock = MockMarketDataProvider()
        self.yahoo = YahooFinanceProvider()
        self.twelvedata = TwelveDataProvider(config.twelvedata_api_key)
        self.metaapi = MetaApiMarketDataProvider(config.metaapi_token, config.metaapi_account_id, config.metaapi_region)

    def get_candles(self, symbol: str, timeframe: str, count: int = 120) -> tuple[list[dict[str, Any]], str]:
        mode = self.config.data_provider
        if mode == "mock":
            return self.mock.fetch(symbol, timeframe, count)

        providers: list[Any] = []
        if mode == "metaapi":
            providers = [self.metaapi, self.mock]
        elif mode == "twelvedata":
            providers = [self.twelvedata, self.mock]
        elif mode == "yahoo":
            providers = [self.yahoo, self.mock]
        else:  # auto
            if self.config.has_metaapi:
                providers.append(self.metaapi)
            if self.config.twelvedata_api_key:
                providers.append(self.twelvedata)
            providers.append(self.yahoo)
            providers.append(self.mock)

        for provider in providers:
            try:
                return provider.fetch(symbol, timeframe, count)
            except (MarketDataError, urllib.error.URLError, TimeoutError, ValueError, KeyError):
                continue

        return self.mock.fetch(symbol, timeframe, count)
