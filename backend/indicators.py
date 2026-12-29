"""Pure Python technical indicator calculations for XAUUSD OHLCV data."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def ema_series(values: list[float], period: int) -> list[float | None]:
    """Compute Exponential Moving Average series aligned to input length."""
    n = len(values)
    result: list[float | None] = [None] * n
    if n < period or period <= 0:
        return result
    multiplier = 2.0 / (period + 1)
    sma = sum(values[:period]) / period
    result[period - 1] = sma
    prev = sma
    for i in range(period, n):
        prev = (values[i] - prev) * multiplier + prev
        result[i] = prev
    return result


def rsi_series(closes: list[float], period: int = 14) -> list[float | None]:
    """Compute Wilder's RSI series aligned to input length."""
    n = len(closes)
    result: list[float | None] = [None] * n
    if n <= period or period <= 0:
        return result

    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    result[period] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))

    for i in range(period + 1, n):
        delta = closes[i] - closes[i - 1]
        gain = max(delta, 0.0)
        loss = max(-delta, 0.0)
        avg_gain = ((avg_gain * (period - 1)) + gain) / period
        avg_loss = ((avg_loss * (period - 1)) + loss) / period
        if avg_loss == 0:
            result[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            result[i] = 100.0 - (100.0 / (1.0 + rs))
    return result


def atr_series(candles: list[dict[str, Any]], period: int = 14) -> list[float | None]:
    """Compute Wilder's Average True Range series."""
    n = len(candles)
    result: list[float | None] = [None] * n
    if n <= period or period <= 0:
        return result

    trs: list[float] = [0.0]
    for i in range(1, n):
        high = float(candles[i]["high"])
        low = float(candles[i]["low"])
        prev_close = float(candles[i - 1]["close"])
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)

    atr = sum(trs[1 : period + 1]) / period
    result[period] = atr
    for i in range(period + 1, n):
        atr = ((atr * (period - 1)) + trs[i]) / period
        result[i] = atr
    return result


def macd_values(closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> dict[str, float | None]:
    """Return latest MACD line, signal line, and histogram."""
    fast_ema = ema_series(closes, fast)
    slow_ema = ema_series(closes, slow)
    macd_line: list[float] = []
    for f_val, s_val in zip(fast_ema, slow_ema):
        if f_val is not None and s_val is not None:
            macd_line.append(f_val - s_val)
    if not macd_line:
        return {"macd": None, "signal": None, "histogram": None}

    sig_series = ema_series(macd_line, signal)
    last_macd = macd_line[-1]
    last_sig = sig_series[-1]
    return {
        "macd": round(last_macd, 4),
        "signal": round(last_sig, 4) if last_sig is not None else None,
        "histogram": round(last_macd - last_sig, 4) if last_sig is not None else None,
    }


def detect_support_resistance(candles: list[dict[str, Any]], lookback: int = 50) -> dict[str, list[float]]:
    """Identify recent swing high/low levels from a candle window."""
    window = candles[-lookback:] if len(candles) > lookback else candles
    highs: list[float] = []
    lows: list[float] = []
    for i in range(2, len(window) - 2):
        h = float(window[i]["high"])
        l = float(window[i]["low"])
        if h >= float(window[i - 1]["high"]) and h >= float(window[i - 2]["high"]) and h >= float(window[i + 1]["high"]) and h >= float(window[i + 2]["high"]):
            highs.append(round(h, 2))
        if l <= float(window[i - 1]["low"]) and l <= float(window[i - 2]["low"]) and l <= float(window[i + 1]["low"]) and l <= float(window[i + 2]["low"]):
            lows.append(round(l, 2))

    last_close = float(window[-1]["close"]) if window else 0.0
    resistance = sorted({p for p in highs if p >= last_close})[:3]
    support = sorted({p for p in lows if p <= last_close}, reverse=True)[:3]

    if not resistance and window:
        resistance = [round(max(float(c["high"]) for c in window), 2)]
    if not support and window:
        support = [round(min(float(c["low"]) for c in window), 2)]

    return {"support": support, "resistance": resistance}


def current_market_session(ts: int | None = None) -> str:
    """Classify current UTC hour into primary gold trading session."""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc) if ts else datetime.now(timezone.utc)
    hour = dt.hour
    if 12 <= hour < 16:
        return "Overlap London-New York (Volatilitas Tinggi)"
    if 7 <= hour < 16:
        return "London"
    if 12 <= hour < 21:
        return "New York"
    return "Asia (Likuiditas Rendah-Sedang)"


def build_snapshot(candles: list[dict[str, Any]], symbol: str, timeframe: str) -> dict[str, Any]:
    """Compute a complete indicator snapshot ready for Gemini and the UI."""
    if len(candles) < 30:
        raise ValueError("Minimal 30 candle diperlukan untuk menghitung indikator.")

    closes = [float(c["close"]) for c in candles]
    last_candle = candles[-1]
    prev_candle = candles[-2]
    last_price = closes[-1]

    e20_all = ema_series(closes, 20)
    e50_all = ema_series(closes, 50)
    e200_all = ema_series(closes, 200)
    rsi_all = rsi_series(closes, 14)
    atr_all = atr_series(candles, 14)

    e20 = round(e20_all[-1], 2) if e20_all[-1] is not None else round(last_price, 2)
    e50 = round(e50_all[-1], 2) if e50_all[-1] is not None else round(last_price, 2)
    e200 = round(e200_all[-1], 2) if e200_all[-1] is not None else None
    rsi = round(rsi_all[-1], 2) if rsi_all[-1] is not None else 50.0
    atr = round(atr_all[-1], 2) if atr_all[-1] is not None else round(max(float(last_candle["high"]) - float(last_candle["low"]), 1.5), 2)
    macd = macd_values(closes)
    levels = detect_support_resistance(candles, lookback=60)

    if last_price > e20 > e50:
        trend_bias = "BULLISH"
    elif last_price < e20 < e50:
        trend_bias = "BEARISH"
    else:
        trend_bias = "SIDEWAYS"

    change_1 = round(last_price - float(prev_candle["close"]), 2)
    change_1_pct = round((change_1 / float(prev_candle["close"])) * 100.0, 3) if float(prev_candle["close"]) else 0.0

    recent_candles = [
        {
            "t": int(c["time"]),
            "o": round(float(c["open"]), 2),
            "h": round(float(c["high"]), 2),
            "l": round(float(c["low"]), 2),
            "c": round(float(c["close"]), 2),
        }
        for c in candles[-20:]
    ]

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "price": round(last_price, 2),
        "change": change_1,
        "change_pct": change_1_pct,
        "ema20": e20,
        "ema50": e50,
        "ema200": e200,
        "rsi14": rsi,
        "atr14": atr,
        "macd": macd,
        "trend_bias": trend_bias,
        "support": levels["support"],
        "resistance": levels["resistance"],
        "session": current_market_session(int(last_candle["time"])),
        "last_candle_time": int(last_candle["time"]),
        "recent_candles": recent_candles,
        "overlays": {
            "ema20": [round(v, 2) if v is not None else None for v in e20_all],
            "ema50": [round(v, 2) if v is not None else None for v in e50_all],
        },
    }
