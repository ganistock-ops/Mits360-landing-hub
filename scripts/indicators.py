"""
MITS 360 Market Intelligence - Technical Indicators Calculation Engine

All indicators enforce strict minimum historical candle requirements.
When historical data is insufficient, functions return None rather than
computing distorted values on partial windows.
"""

import math
from typing import Dict, List, Optional, Any

from scripts.config import (
    RSI_PERIOD,
    SMA_PERIODS,
    EMA_PERIODS,
    MACD_FAST,
    MACD_SLOW,
    MACD_SIGNAL,
    ATR_PERIOD,
    BB_PERIOD,
    BB_STD_DEV,
    AVG_VOLUME_WINDOW,
)


def compute_daily_change_pct(close: float, prev_close: float) -> Optional[float]:
    """
    Daily Percentage Change: ((Close - PrevClose) / PrevClose) * 100
    Requires prev_close > 0 and close > 0.
    """
    if prev_close is None or close is None or prev_close <= 0 or close <= 0:
        return None
    return round(((close - prev_close) / prev_close) * 100.0, 2)


def compute_sma(closes: List[float], period: int) -> Optional[float]:
    """
    Simple Moving Average over the trailing `period` closes:
    SMA_N = (1 / N) * sum(C_{t-N+1 .. t})
    Requires len(closes) >= period.
    """
    if period <= 0 or not closes or len(closes) < period:
        return None
    window = closes[-period:]
    return round(sum(window) / float(period), 2)


def compute_ema_series(closes: List[float], period: int) -> List[Optional[float]]:
    """
    Compute full Exponential Moving Average series seeded by the first `period` SMA:
    k = 2 / (period + 1)
    EMA_0 = SMA(closes[:period])
    EMA_t = (Close_t - EMA_{t-1}) * k + EMA_{t-1}
    Indices prior to (period - 1) are None.
    """
    n = len(closes)
    if period <= 0 or n < period:
        return [None] * n

    series: List[Optional[float]] = [None] * (period - 1)
    ema = sum(closes[:period]) / float(period)
    series.append(ema)
    k = 2.0 / (period + 1.0)
    for price in closes[period:]:
        ema = (price - ema) * k + ema
        series.append(ema)
    return series


def compute_ema(closes: List[float], period: int) -> Optional[float]:
    """Latest Exponential Moving Average value. Requires len(closes) >= period."""
    series = compute_ema_series(closes, period)
    if not series or series[-1] is None:
        return None
    return round(series[-1], 2)


def compute_wilder_rsi(closes: List[float], period: int = RSI_PERIOD) -> Optional[float]:
    """
    Wilder's Smoothing Relative Strength Index (RSI):
    - Deltas: d_i = C_i - C_{i-1}
    - Initial AvgGain, AvgLoss = mean of gains/losses over first `period` deltas
    - Subsequent Wilder smoothing:
        AvgGain_t = (AvgGain_{t-1} * (period - 1) + Gain_t) / period
        AvgLoss_t = (AvgLoss_{t-1} * (period - 1) + Loss_t) / period
    - RS = AvgGain / AvgLoss
    - RSI = 100 - (100 / (1 + RS))  (100.0 if AvgLoss == 0 and AvgGain > 0; 50.0 if both == 0)
    Warm-up requirement: len(closes) >= period + 1.
    """
    if period <= 0 or not closes or len(closes) < period + 1:
        return None

    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]

    avg_gain = sum(gains[:period]) / float(period)
    avg_loss = sum(losses[:period]) / float(period)

    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / float(period)
        avg_loss = (avg_loss * (period - 1) + losses[i]) / float(period)

    if avg_loss == 0.0:
        if avg_gain == 0.0:
            return 50.0
        return 100.0

    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return round(rsi, 2)


def compute_macd(
    closes: List[float],
    fast: int = MACD_FAST,
    slow: int = MACD_SLOW,
    signal: int = MACD_SIGNAL,
) -> Optional[Dict[str, Any]]:
    """
    MACD (12, 26, 9):
    - MACD Line = EMA(fast) - EMA(slow)
    - Signal Line = EMA(signal) of valid MACD Line values
    - Histogram = MACD Line - Signal Line
    Warm-up requirement: len(closes) >= slow + signal - 1 (34 closes for 12,26,9).
    """
    min_required = slow + signal - 1
    if not closes or len(closes) < min_required:
        return None

    ema_fast = compute_ema_series(closes, fast)
    ema_slow = compute_ema_series(closes, slow)

    macd_values: List[float] = []
    for f_val, s_val in zip(ema_fast, ema_slow):
        if f_val is not None and s_val is not None:
            macd_values.append(f_val - s_val)

    if len(macd_values) < signal:
        return None

    signal_series = compute_ema_series(macd_values, signal)
    latest_macd = macd_values[-1]
    latest_signal = signal_series[-1]
    if latest_signal is None:
        return None

    prev_hist = None
    if len(macd_values) >= 2 and signal_series[-2] is not None:
        prev_hist = macd_values[-2] - signal_series[-2]

    hist = latest_macd - latest_signal
    direction = "Bullish" if latest_macd > latest_signal else ("Bearish" if latest_macd < latest_signal else "Neutral")
    momentum = (
        "Strengthening"
        if (prev_hist is not None and ((hist > 0 and hist > prev_hist) or (hist < 0 and hist < prev_hist)))
        else ("Moderating" if prev_hist is not None else "Steady")
    )

    return {
        "macd": round(latest_macd, 2),
        "signal": round(latest_signal, 2),
        "histogram": round(hist, 2),
        "direction": direction,
        "momentum": momentum,
    }


def compute_atr(
    highs: List[float],
    lows: List[float],
    closes: List[float],
    period: int = ATR_PERIOD,
) -> Optional[float]:
    """
    Average True Range (ATR 14) using Wilder's smoothing:
    - TR_t = max(H_t - L_t, |H_t - C_{t-1}|, |L_t - C_{t-1}|)
    - ATR_0 = mean(TR[0:period])
    - ATR_t = (ATR_{t-1} * (period - 1) + TR_t) / period
    Warm-up requirement: len(closes) >= period + 1 (and equal lengths for highs/lows/closes).
    """
    if (
        period <= 0
        or not highs
        or not lows
        or not closes
        or not (len(highs) == len(lows) == len(closes))
        or len(closes) < period + 1
    ):
        return None

    true_ranges: List[float] = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        true_ranges.append(tr)

    atr = sum(true_ranges[:period]) / float(period)
    for tr in true_ranges[period:]:
        atr = (atr * (period - 1) + tr) / float(period)

    return round(atr, 2)


def compute_bollinger_bands(
    closes: List[float],
    period: int = BB_PERIOD,
    num_std: float = BB_STD_DEV,
) -> Optional[Dict[str, float]]:
    """
    Bollinger Bands (20, 2):
    - Middle = SMA(period)
    - StdDev = population standard deviation (ddof=0) over trailing `period` closes
    - Upper = Middle + num_std * StdDev
    - Lower = Middle - num_std * StdDev
    - %B = (Close - Lower) / (Upper - Lower) * 100
    - Bandwidth % = (Upper - Lower) / Middle * 100
    Requires len(closes) >= period.
    """
    if period <= 0 or not closes or len(closes) < period:
        return None

    window = closes[-period:]
    mid = sum(window) / float(period)
    variance = sum((x - mid) ** 2 for x in window) / float(period)
    std = math.sqrt(variance)
    upper = mid + num_std * std
    lower = mid - num_std * std
    band_width_val = upper - lower
    pct_b = ((closes[-1] - lower) / band_width_val * 100.0) if band_width_val > 0 else 50.0
    bw_pct = (band_width_val / mid * 100.0) if mid > 0 else 0.0

    return {
        "upper": round(upper, 2),
        "middle": round(mid, 2),
        "lower": round(lower, 2),
        "std_dev": round(std, 2),
        "pct_b": round(pct_b, 2),
        "bandwidth_pct": round(bw_pct, 2),
    }


def compute_ma_distance_pct(close: float, ma_value: Optional[float]) -> Optional[float]:
    """Percentage distance from moving average: ((close - ma) / ma) * 100."""
    if ma_value is None or ma_value <= 0 or close is None:
        return None
    return round(((close - ma_value) / ma_value) * 100.0, 2)


def compute_relative_volume(volumes: List[int], window: int = AVG_VOLUME_WINDOW) -> Optional[Dict[str, float]]:
    """
    Compare latest EOD volume against historical baseline average volume
    (mean of the `window` trading sessions strictly preceding the latest day).
    Requires len(volumes) >= window + 1.
    """
    if window <= 0 or not volumes or len(volumes) < window + 1:
        return None

    baseline = volumes[-(window + 1) : -1]
    avg_vol = sum(baseline) / float(window)
    curr_vol = volumes[-1]
    if avg_vol <= 0:
        return None

    return {
        "current_volume": int(curr_vol),
        "avg_volume": round(avg_vol, 2),
        "volume_ratio": round(curr_vol / avg_vol, 2),
    }


def compute_all_indicators(candles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute the complete suite of technical indicators for a validated ascending
    candle series: [{"date", "open", "high", "low", "close", "volume"}, ...].
    """
    if not candles:
        return {"sufficient_history": False, "sessions": 0}

    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    volumes = [int(c.get("volume", 0)) for c in candles]

    latest_close = closes[-1]
    prev_close = closes[-2] if len(closes) >= 2 else None

    daily_chg = compute_daily_change_pct(latest_close, prev_close) if prev_close else None
    rsi_14 = compute_wilder_rsi(closes, RSI_PERIOD)
    macd = compute_macd(closes, MACD_FAST, MACD_SLOW, MACD_SIGNAL)
    atr_14 = compute_atr(highs, lows, closes, ATR_PERIOD)
    bb = compute_bollinger_bands(closes, BB_PERIOD, BB_STD_DEV)
    rel_vol = compute_relative_volume(volumes, AVG_VOLUME_WINDOW)

    smas = {f"sma_{p}": compute_sma(closes, p) for p in SMA_PERIODS}
    emas = {f"ema_{p}": compute_ema(closes, p) for p in EMA_PERIODS}

    distances: Dict[str, Optional[float]] = {}
    for k, val in {**smas, **emas}.items():
        distances[f"dist_{k}_pct"] = compute_ma_distance_pct(latest_close, val)

    # Documented rule-based overall technical condition
    # Score points from available confirmed indicators only:
    # +1 / -1 for Price vs SMA 20, SMA 50, SMA 200; RSI > 55 vs < 45; MACD > Signal vs < Signal
    score = 0
    signals_evaluated = 0
    for key in ("sma_20", "sma_50", "sma_200"):
        ma_val = smas.get(key)
        if ma_val is not None:
            signals_evaluated += 1
            score += 1 if latest_close > ma_val else (-1 if latest_close < ma_val else 0)

    if rsi_14 is not None:
        signals_evaluated += 1
        if rsi_14 >= 55.0:
            score += 1
        elif rsi_14 <= 45.0:
            score -= 1

    if macd is not None:
        signals_evaluated += 1
        if macd["direction"] == "Bullish":
            score += 1
        elif macd["direction"] == "Bearish":
            score -= 1

    if signals_evaluated == 0:
        condition = "Insufficient Data"
    elif score >= 2:
        condition = "Bullish"
    elif score <= -2:
        condition = "Bearish"
    else:
        condition = "Neutral"

    return {
        "sessions": len(candles),
        "close": round(latest_close, 2),
        "daily_change_pct": daily_chg,
        "rsi_14": rsi_14,
        **smas,
        **emas,
        **distances,
        "macd": macd,
        "atr_14": atr_14,
        "atr_pct": round((atr_14 / latest_close) * 100.0, 2) if (atr_14 is not None and latest_close > 0) else None,
        "bollinger_bands": bb,
        "volume_stats": rel_vol,
        "technical_score": score,
        "signals_evaluated": signals_evaluated,
        "condition": condition,
    }
