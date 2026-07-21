"""Pure-Python technical indicators computed over Kite historical candles.

Input is the list of candle dicts returned by KiteClient.historical() — each
with keys: date, open, high, low, close, volume. No numpy/pandas dependency so
the toolkit stays install-light.

compute_all() returns a compact summary the analyst agent can reason over
directly (latest indicator values + a short trend read), rather than dumping
full per-candle series.
"""

from __future__ import annotations

from typing import Any, Optional


def _closes(candles: list[dict]) -> list[float]:
    return [float(c["close"]) for c in candles]


def sma(values: list[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return round(sum(values[-period:]) / period, 2)


def ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def ema(values: list[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return round(ema_series(values, period)[-1], 2)


def rsi(values: list[float], period: int = 14) -> Optional[float]:
    if len(values) <= period:
        return None
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        delta = values[i] - values[i - 1]
        gains += max(delta, 0)
        losses += max(-delta, 0)
    avg_gain, avg_loss = gains / period, losses / period
    for i in range(period + 1, len(values)):
        delta = values[i] - values[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(delta, 0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-delta, 0)) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100 - (100 / (1 + rs)), 2)


def macd(values: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> dict:
    if len(values) < slow + signal:
        return {"macd": None, "signal": None, "histogram": None}
    fast_e = ema_series(values, fast)
    slow_e = ema_series(values, slow)
    macd_line = [f - s for f, s in zip(fast_e, slow_e)]
    signal_line = ema_series(macd_line, signal)
    m, sig = macd_line[-1], signal_line[-1]
    return {"macd": round(m, 2), "signal": round(sig, 2), "histogram": round(m - sig, 2)}


def bollinger(values: list[float], period: int = 20, mult: float = 2.0) -> dict:
    if len(values) < period:
        return {"upper": None, "middle": None, "lower": None}
    window = values[-period:]
    mid = sum(window) / period
    var = sum((v - mid) ** 2 for v in window) / period
    sd = var ** 0.5
    return {
        "upper": round(mid + mult * sd, 2),
        "middle": round(mid, 2),
        "lower": round(mid - mult * sd, 2),
    }


def atr(candles: list[dict], period: int = 14) -> Optional[float]:
    if len(candles) <= period:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l = float(candles[i]["high"]), float(candles[i]["low"])
        pc = float(candles[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr_val = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr_val = (atr_val * (period - 1) + tr) / period
    return round(atr_val, 2)


def compute_all(candles: list[dict]) -> dict[str, Any]:
    """Latest-value snapshot of the common indicators plus a plain-English
    trend read. Safe on short series (returns None fields)."""
    if not candles:
        return {"error": "no candles"}
    closes = _closes(candles)
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    vols = [float(c.get("volume", 0)) for c in candles]
    last = closes[-1]

    sma50, sma200 = sma(closes, 50), sma(closes, 200)
    rsi14 = rsi(closes, 14)
    macd_d = macd(closes)
    boll = bollinger(closes)

    # 52-week extremes (approx: last 252 trading days if available)
    window = candles[-252:] if len(candles) >= 252 else candles
    hi_52 = max(float(c["high"]) for c in window)
    lo_52 = min(float(c["low"]) for c in window)

    signals = []
    if sma50 and sma200:
        if sma50 > sma200:
            signals.append("50DMA above 200DMA (uptrend / golden-cross regime)")
        else:
            signals.append("50DMA below 200DMA (downtrend / death-cross regime)")
    if sma200:
        signals.append(f"price {'above' if last > sma200 else 'below'} 200DMA")
    if rsi14 is not None:
        if rsi14 >= 70:
            signals.append(f"RSI {rsi14} overbought")
        elif rsi14 <= 30:
            signals.append(f"RSI {rsi14} oversold")
        else:
            signals.append(f"RSI {rsi14} neutral")
    if macd_d["histogram"] is not None:
        signals.append(
            f"MACD histogram {'positive' if macd_d['histogram'] > 0 else 'negative'}"
        )
    pct_from_high = round((last - hi_52) / hi_52 * 100, 1) if hi_52 else None

    vol_avg20 = sma(vols, 20)
    return {
        "as_of": candles[-1]["date"],
        "last_close": round(last, 2),
        "sma_20": sma(closes, 20),
        "sma_50": sma50,
        "sma_100": sma(closes, 100),
        "sma_200": sma200,
        "ema_20": ema(closes, 20),
        "ema_50": ema(closes, 50),
        "rsi_14": rsi14,
        "macd": macd_d,
        "bollinger_20_2": boll,
        "atr_14": atr(candles),
        "high_52w": round(hi_52, 2),
        "low_52w": round(lo_52, 2),
        "pct_from_52w_high": pct_from_high,
        "volume_last": vols[-1] if vols else None,
        "volume_avg_20": vol_avg20,
        "volume_vs_avg20_x": round(vols[-1] / vol_avg20, 2) if vol_avg20 else None,
        "candles_analyzed": len(candles),
        "signals": signals,
    }
