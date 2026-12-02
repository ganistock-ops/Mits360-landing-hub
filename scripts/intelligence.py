"""
MITS 360 Market Intelligence - Core Market Intelligence Calculations

Implements:
- Section 3: Market Overview (Major Indices)
- Section 5: Best / Worst Stocks & Indices, Strong Bullish / Bearish Stocks
- Section 6: New 52W High / Low & Near 52W High / Low (252 trading sessions)
- Section 7: Recovery From Day Low / Fall From Day High (intraday OHLC)
- Section 8: Most Active / Turnover Intelligence (Volume, Avg Vol, Turnover, Surge, 3D Rise)
"""

from typing import Dict, List, Any, Optional
import pandas as pd

from scripts.config import (
    INDEX_DEFINITIONS,
    LOOKBACK_52W_SESSIONS,
    NEAR_HIGH_THRESHOLD_PCT,
    NEAR_LOW_THRESHOLD_PCT,
    MIN_RECOVERY_FROM_LOW_PCT,
    MIN_RECOVERY_RANGE_POS_PCT,
    MIN_FALL_FROM_HIGH_PCT,
    MAX_FALL_RANGE_POS_PCT,
    AVG_VOLUME_WINDOW,
    VOLUME_SURGE_MIN_RATIO,
    CONSECUTIVE_VOL_RISE_DAYS,
    BULLISH_RSI_MIN,
    BULLISH_RSI_MAX,
    BEARISH_RSI_MIN,
    BEARISH_RSI_MAX,
    CARD_VIEW_ALL_LIMIT,
)
from scripts.indicators import compute_all_indicators


def build_market_overview(
    index_data: Dict[str, Dict[str, Any]],
    indices_history: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """
    Build top-level Market Overview entries for Nifty 50, Bank Nifty, Sensex,
    sectoral, broad, and volatility indices.
    """
    overview: List[Dict[str, Any]] = []
    hist_map = indices_history or {}

    for spec in INDEX_DEFINITIONS:
        key = spec["key"]
        display = spec["display"]
        info = index_data.get(key)
        candles = hist_map.get(key, [])

        close_val = info.get("close") if info else None
        open_val = info.get("open") if info else None
        high_val = info.get("high") if info else None
        low_val = info.get("low") if info else None
        pts_chg = info.get("points_change") if info else None
        pct_chg = info.get("change_pct") if info else None
        turnover_cr = info.get("turnover_cr") if info else None

        # Backfill missing index OHLC / prior close from historical index store if needed
        if close_val is None and candles:
            last = candles[-1]
            close_val = last["close"]
            open_val = last["open"]
            high_val = last["high"]
            low_val = last["low"]

        if close_val is None or close_val <= 0:
            continue

        # If points_change is 0 and high == low == close due to weekend Yahoo range=2d, recover from prior session in history
        prev_close = None
        if len(candles) >= 2:
            # Find prior session strictly before latest candle matching close
            last_dt = candles[-1]["date"]
            prior_bar = candles[-2]
            if prior_bar["date"] < last_dt and prior_bar["close"] > 0:
                if (pts_chg is None or (pts_chg == 0.0 and high_val == low_val == close_val)):
                    prev_close = round(float(prior_bar["close"]), 2)
                    pts_chg = round(float(close_val) - prev_close, 2)
                    pct_chg = round((pts_chg / prev_close) * 100.0, 2)
                    if open_val == close_val and candles[-1]["high"] > candles[-1]["low"]:
                        open_val = candles[-1]["open"]
                        high_val = candles[-1]["high"]
                        low_val = candles[-1]["low"]

        if prev_close is None and pts_chg is not None:
            prev_close = round(float(close_val) - float(pts_chg), 2)

        overview.append({
            "key": key,
            "name": display,
            "category": spec["category"],
            "close": round(float(close_val), 2),
            "points_change": round(float(pts_chg), 2) if pts_chg is not None else 0.0,
            "change_pct": round(float(pct_chg), 2) if pct_chg is not None else 0.0,
            "prev_close": prev_close,
            "open": round(float(open_val), 2) if open_val is not None else None,
            "high": round(float(high_val), 2) if high_val is not None else None,
            "low": round(float(low_val), 2) if low_val is not None else None,
            "turnover_cr": round(float(turnover_cr), 2) if turnover_cr and turnover_cr > 0 else None,
        })

    return overview


def _stock_base_record(row: pd.Series, ind: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Standard compact stock dictionary used across dashboard cards."""
    rec = {
        "symbol": str(row["symbol"]),
        "name": str(row.get("company_name", row["symbol"])),
        "sector": str(row.get("sector", "")),
        "close": round(float(row["close"]), 2),
        "prev_close": round(float(row["prev_close"]), 2),
        "open": round(float(row["open"]), 2),
        "high": round(float(row["high"]), 2),
        "low": round(float(row["low"]), 2),
        "change_pct": round(float(row["change_pct"]), 2),
        "volume": int(row["volume"]),
        "turnover_cr": round(float(row["turnover_cr"]), 2),
    }
    if ind:
        rec["rsi_14"] = ind.get("rsi_14")
        rec["sma_20"] = ind.get("sma_20")
        rec["sma_50"] = ind.get("sma_50")
        rec["sma_200"] = ind.get("sma_200")
        rec["macd_direction"] = (ind.get("macd") or {}).get("direction")
    return rec


def compute_performers_intelligence(
    tracked_df: pd.DataFrame,
    market_overview: List[Dict[str, Any]],
    stock_indicators: Dict[str, Dict[str, Any]],
    limit: int = CARD_VIEW_ALL_LIMIT,
) -> Dict[str, Any]:
    """
    Compute Best/Worst Performing Stocks & Indices and Strong Bullish/Bearish Stocks.
    - Best/Worst Stocks: Strict positive / negative EOD % change filters.
    - Best/Worst Indices: Excludes volatility index (India VIX); strict > 0 / < 0 filters.
    - Strong Bullish Stocks:
        1) >= 200 historical sessions (all MAs, RSI, MACD valid)
        2) Close > SMA 20 > SMA 50 > SMA 200
        3) 55.0 <= RSI(14) <= 80.0
        4) MACD > Signal (Bullish)
        5) EOD daily change > 0%
    - Strong Bearish Stocks:
        1) >= 200 historical sessions
        2) Close < SMA 20 < SMA 50 < SMA 200
        3) 20.0 <= RSI(14) <= 45.0
        4) MACD < Signal (Bearish)
        5) EOD daily change < 0%
    """
    if tracked_df is None or tracked_df.empty:
        return {
            "best_stocks": [],
            "worst_stocks": [],
            "best_indices": [],
            "worst_indices": [],
            "strong_bullish_stocks": [],
            "strong_bearish_stocks": [],
            "criteria": {},
        }

    # Best & Worst Stocks
    gainers_df = tracked_df[tracked_df["change_pct"] > 0].sort_values(
        by=["change_pct", "turnover_cr"], ascending=[False, False]
    ).head(limit)
    losers_df = tracked_df[tracked_df["change_pct"] < 0].sort_values(
        by=["change_pct", "turnover_cr"], ascending=[True, False]
    ).head(limit)

    best_stocks = [_stock_base_record(r, stock_indicators.get(r["symbol"])) for _, r in gainers_df.iterrows()]
    worst_stocks = [_stock_base_record(r, stock_indicators.get(r["symbol"])) for _, r in losers_df.iterrows()]

    # Best & Worst Indices (exclude India VIX)
    tradable_indices = [idx for idx in market_overview if idx.get("category") != "volatility"]
    best_indices = sorted(
        [idx for idx in tradable_indices if idx["change_pct"] > 0],
        key=lambda x: x["change_pct"],
        reverse=True,
    )[:limit]
    worst_indices = sorted(
        [idx for idx in tradable_indices if idx["change_pct"] < 0],
        key=lambda x: x["change_pct"],
    )[:limit]

    # Strong Bullish & Strong Bearish Stocks
    bullish_candidates: List[Dict[str, Any]] = []
    bearish_candidates: List[Dict[str, Any]] = []

    for _, row in tracked_df.iterrows():
        sym = str(row["symbol"])
        ind = stock_indicators.get(sym)
        if not ind:
            continue

        close = ind.get("close")
        sma20 = ind.get("sma_20")
        sma50 = ind.get("sma_50")
        sma200 = ind.get("sma_200")
        rsi = ind.get("rsi_14")
        macd = ind.get("macd")
        chg = float(row["change_pct"])

        if None in (close, sma20, sma50, sma200, rsi, macd):
            continue

        macd_dir = macd.get("direction")

        if (
            close > sma20 > sma50 > sma200
            and BULLISH_RSI_MIN <= rsi <= BULLISH_RSI_MAX
            and macd_dir == "Bullish"
            and chg > 0
        ):
            rec = _stock_base_record(row, ind)
            dist50 = ind.get("dist_sma_50_pct") or 0.0
            rec["strength_score"] = round(chg + (rsi - 50.0) * 0.25 + min(dist50, 20.0) * 0.25, 2)
            bullish_candidates.append(rec)

        elif (
            close < sma20 < sma50 < sma200
            and BEARISH_RSI_MIN <= rsi <= BEARISH_RSI_MAX
            and macd_dir == "Bearish"
            and chg < 0
        ):
            rec = _stock_base_record(row, ind)
            dist50 = abs(ind.get("dist_sma_50_pct") or 0.0)
            rec["weakness_score"] = round(abs(chg) + (50.0 - rsi) * 0.25 + min(dist50, 20.0) * 0.25, 2)
            bearish_candidates.append(rec)

    bullish_candidates.sort(key=lambda x: x["strength_score"], reverse=True)
    bearish_candidates.sort(key=lambda x: x["weakness_score"], reverse=True)

    return {
        "best_stocks": best_stocks,
        "worst_stocks": worst_stocks,
        "best_indices": best_indices,
        "worst_indices": worst_indices,
        "strong_bullish_stocks": bullish_candidates[:limit],
        "strong_bearish_stocks": bearish_candidates[:limit],
        "criteria": {
            "strong_bullish": f"Close > SMA20 > SMA50 > SMA200, RSI(14) in [{BULLISH_RSI_MIN}, {BULLISH_RSI_MAX}], MACD > Signal, EOD Change > 0%",
            "strong_bearish": f"Close < SMA20 < SMA50 < SMA200, RSI(14) in [{BEARISH_RSI_MIN}, {BEARISH_RSI_MAX}], MACD < Signal, EOD Change < 0%",
        },
    }


def compute_52w_high_low_intelligence(
    tracked_df: pd.DataFrame,
    stocks_history: Dict[str, List[Dict[str, Any]]],
    lookback_sessions: int = LOOKBACK_52W_SESSIONS,
    near_high_pct: float = NEAR_HIGH_THRESHOLD_PCT,
    near_low_pct: float = NEAR_LOW_THRESHOLD_PCT,
    limit: int = CARD_VIEW_ALL_LIMIT,
) -> Dict[str, Any]:
    """
    Compute 252-session 52-Week High / Low Intelligence from actual historical OHLC:
    - 52W High = max(High[-252:])
    - 52W Low  = min(Low[-252:])
    - New 52W High: today's High >= max(High[-252:-1]) (breaks/matches prior 251-day peak)
    - New 52W Low:  today's Low  <= min(Low[-252:-1])  (breaks/matches prior 251-day trough)
    - Near 52W High: not New 52W High and 0 <= (52W_High - Close) / 52W_High * 100 <= near_high_pct
    - Near 52W Low:  not New 52W Low  and 0 <= (Close - 52W_Low) / 52W_Low * 100   <= near_low_pct
    Requires at least `lookback_sessions` (252) candles per stock.
    """
    new_highs: List[Dict[str, Any]] = []
    new_lows: List[Dict[str, Any]] = []
    near_highs: List[Dict[str, Any]] = []
    near_lows: List[Dict[str, Any]] = []
    qualified_universe = 0

    if tracked_df is None or tracked_df.empty:
        return {
            "lookback_sessions": lookback_sessions,
            "near_high_threshold_pct": near_high_pct,
            "near_low_threshold_pct": near_low_pct,
            "evaluated_stocks": 0,
            "new_52w_high": [],
            "new_52w_low": [],
            "near_52w_high": [],
            "near_52w_low": [],
        }

    for _, row in tracked_df.iterrows():
        sym = str(row["symbol"])
        candles = stocks_history.get(sym, [])
        if len(candles) < lookback_sessions:
            continue

        qualified_universe += 1
        window = candles[-lookback_sessions:]
        prior = window[:-1]
        latest = window[-1]

        high_52w = max(float(c["high"]) for c in window)
        low_52w = min(float(c["low"]) for c in window)
        prior_high = max(float(c["high"]) for c in prior)
        prior_low = min(float(c["low"]) for c in prior)

        close = float(row["close"])
        today_high = float(row["high"])
        today_low = float(row["low"])
        if high_52w <= 0 or low_52w <= 0:
            continue

        dist_from_high_pct = round(((close - high_52w) / high_52w) * 100.0, 2)  # <= 0
        dist_from_low_pct = round(((close - low_52w) / low_52w) * 100.0, 2)    # >= 0

        is_new_high = today_high >= prior_high and today_high >= high_52w
        is_new_low = today_low <= prior_low and today_low <= low_52w

        base = {
            "symbol": sym,
            "name": str(row.get("company_name", sym)),
            "close": round(close, 2),
            "change_pct": round(float(row["change_pct"]), 2),
            "high_52w": round(high_52w, 2),
            "low_52w": round(low_52w, 2),
            "dist_from_high_pct": dist_from_high_pct,
            "dist_from_low_pct": dist_from_low_pct,
        }

        if is_new_high:
            new_highs.append({**base, "distance_pct": dist_from_high_pct})
        elif 0.0 <= abs(dist_from_high_pct) <= near_high_pct and close <= high_52w:
            near_highs.append({**base, "distance_pct": dist_from_high_pct})

        if is_new_low:
            new_lows.append({**base, "distance_pct": dist_from_low_pct})
        elif 0.0 <= dist_from_low_pct <= near_low_pct and close >= low_52w:
            near_lows.append({**base, "distance_pct": dist_from_low_pct})

    new_highs.sort(key=lambda x: (x["change_pct"], x["dist_from_high_pct"]), reverse=True)
    new_lows.sort(key=lambda x: (x["change_pct"], x["dist_from_low_pct"]))
    near_highs.sort(key=lambda x: (abs(x["dist_from_high_pct"]), -x["change_pct"]))
    near_lows.sort(key=lambda x: (x["dist_from_low_pct"], x["change_pct"]))

    return {
        "lookback_sessions": lookback_sessions,
        "near_high_threshold_pct": near_high_pct,
        "near_low_threshold_pct": near_low_pct,
        "evaluated_stocks": qualified_universe,
        "new_52w_high": new_highs[:limit],
        "new_52w_low": new_lows[:limit],
        "near_52w_high": near_highs[:limit],
        "near_52w_low": near_lows[:limit],
    }


def compute_recovery_and_fall_intelligence(
    tracked_df: pd.DataFrame,
    min_recovery_pct: float = MIN_RECOVERY_FROM_LOW_PCT,
    min_recovery_pos_pct: float = MIN_RECOVERY_RANGE_POS_PCT,
    min_fall_pct: float = MIN_FALL_FROM_HIGH_PCT,
    max_fall_pos_pct: float = MAX_FALL_RANGE_POS_PCT,
    limit: int = CARD_VIEW_ALL_LIMIT,
) -> Dict[str, Any]:
    """
    Compute intraday Recovery From Day Low and Fall From Day High using daily OHLC:
    - recovery_pct = ((Close - Low) / Low) * 100
    - fall_pct = ((High - Close) / High) * 100
    - range_position_pct = ((Close - Low) / (High - Low)) * 100
    """
    recoveries: List[Dict[str, Any]] = []
    falls: List[Dict[str, Any]] = []

    if tracked_df is None or tracked_df.empty:
        return {
            "recovery_from_low": [],
            "fall_from_high": [],
            "criteria": {},
        }

    for _, row in tracked_df.iterrows():
        h = float(row["high"])
        l = float(row["low"])
        c = float(row["close"])
        if h <= l or l <= 0 or h <= 0 or c <= 0:
            continue

        recovery_pct = ((c - l) / l) * 100.0
        fall_pct = ((h - c) / h) * 100.0
        range_pos_pct = ((c - l) / (h - l)) * 100.0

        rec = {
            "symbol": str(row["symbol"]),
            "name": str(row.get("company_name", row["symbol"])),
            "close": round(c, 2),
            "high": round(h, 2),
            "low": round(l, 2),
            "change_pct": round(float(row["change_pct"]), 2),
            "recovery_pct": round(recovery_pct, 2),
            "fall_pct": round(fall_pct, 2),
            "range_position_pct": round(max(0.0, min(100.0, range_pos_pct)), 1),
        }

        if recovery_pct >= min_recovery_pct and range_pos_pct >= min_recovery_pos_pct:
            recoveries.append(rec)
        if fall_pct >= min_fall_pct and range_pos_pct <= max_fall_pos_pct:
            falls.append(rec)

    recoveries.sort(key=lambda x: (x["recovery_pct"], x["range_position_pct"]), reverse=True)
    falls.sort(key=lambda x: (x["fall_pct"], -x["range_position_pct"]), reverse=True)

    return {
        "recovery_from_low": recoveries[:limit],
        "fall_from_high": falls[:limit],
        "criteria": {
            "recovery": f"Recovery from Low >= {min_recovery_pct}% and Close Position in Day Range >= {min_recovery_pos_pct}%",
            "fall": f"Fall from High >= {min_fall_pct}% and Close Position in Day Range <= {max_fall_pos_pct}%",
        },
    }


def compute_volume_turnover_intelligence(
    tracked_df: pd.DataFrame,
    stocks_history: Dict[str, List[Dict[str, Any]]],
    avg_window: int = AVG_VOLUME_WINDOW,
    surge_min_ratio: float = VOLUME_SURGE_MIN_RATIO,
    consecutive_days: int = CONSECUTIVE_VOL_RISE_DAYS,
    limit: int = CARD_VIEW_ALL_LIMIT,
) -> Dict[str, Any]:
    """
    Compute Volume & Turnover Intelligence cards:
    - Highest Traded Volume (current EOD volume)
    - High Average Volume (20D baseline historical mean volume)
    - Highest Turnover (official Bhavcopy turnover_cr; fallback Close*Vol/1e7 flagged as estimated)
    - Volume Surge (current_vol / avg_vol_20d >= 1.5x)
    - Volume Rise for 3 Consecutive Days (V[t] > V[t-1] > V[t-2] > V[t-3] with positive volumes)
    """
    if tracked_df is None or tracked_df.empty:
        return {
            "highest_volume": [],
            "high_avg_volume": [],
            "highest_turnover": [],
            "volume_surge": [],
            "volume_rise_3d": [],
            "parameters": {},
        }

    highest_vol_list: List[Dict[str, Any]] = []
    high_avg_vol_list: List[Dict[str, Any]] = []
    highest_turnover_list: List[Dict[str, Any]] = []
    vol_surge_list: List[Dict[str, Any]] = []
    vol_rise_3d_list: List[Dict[str, Any]] = []

    for _, row in tracked_df.iterrows():
        sym = str(row["symbol"])
        curr_vol = int(row["volume"])
        close = float(row["close"])
        chg = float(row["change_pct"])
        raw_turnover_cr = float(row.get("turnover_cr", 0.0) or 0.0)
        turnover_estimated = False
        if raw_turnover_cr <= 0 and curr_vol > 0 and close > 0:
            raw_turnover_cr = round((close * curr_vol) / 10_000_000.0, 2)
            turnover_estimated = True

        candles = stocks_history.get(sym, [])
        volumes = [int(c.get("volume", 0)) for c in candles]

        avg_vol_20d: Optional[float] = None
        vol_ratio: Optional[float] = None
        if len(volumes) >= avg_window + 1:
            baseline = volumes[-(avg_window + 1) : -1]
            mean_v = sum(baseline) / float(avg_window)
            if mean_v > 0:
                avg_vol_20d = round(mean_v, 0)
                vol_ratio = round(curr_vol / mean_v, 2)

        item = {
            "symbol": sym,
            "name": str(row.get("company_name", sym)),
            "close": round(close, 2),
            "change_pct": round(chg, 2),
            "volume": curr_vol,
            "avg_volume_20d": int(avg_vol_20d) if avg_vol_20d is not None else None,
            "volume_ratio": vol_ratio,
            "turnover_cr": round(raw_turnover_cr, 2),
            "turnover_estimated": turnover_estimated,
        }

        if curr_vol > 0:
            highest_vol_list.append(item)
        if raw_turnover_cr > 0:
            highest_turnover_list.append(item)
        if avg_vol_20d is not None and avg_vol_20d > 0:
            high_avg_vol_list.append(item)
        if vol_ratio is not None and vol_ratio >= surge_min_ratio:
            vol_surge_list.append(item)

        # 3 Consecutive Days of Volume Rise: V[-1] > V[-2] > V[-3] > V[-4]
        req_len = consecutive_days + 1
        if len(volumes) >= req_len:
            tail = volumes[-req_len:]
            if all(v > 0 for v in tail) and all(tail[i] > tail[i - 1] for i in range(1, len(tail))):
                expansion_pct = round(((tail[-1] - tail[0]) / float(tail[0])) * 100.0, 2)
                vol_rise_3d_list.append({
                    **item,
                    "vol_day_minus_3": tail[0],
                    "vol_day_minus_2": tail[1],
                    "vol_day_minus_1": tail[2],
                    "vol_today": tail[3],
                    "three_day_expansion_pct": expansion_pct,
                })

    highest_vol_list.sort(key=lambda x: x["volume"], reverse=True)
    high_avg_vol_list.sort(key=lambda x: x["avg_volume_20d"], reverse=True)
    highest_turnover_list.sort(key=lambda x: x["turnover_cr"], reverse=True)
    vol_surge_list.sort(key=lambda x: (x["volume_ratio"], x["turnover_cr"]), reverse=True)
    vol_rise_3d_list.sort(key=lambda x: (x["three_day_expansion_pct"], x["turnover_cr"]), reverse=True)

    return {
        "highest_volume": highest_vol_list[:limit],
        "high_avg_volume": high_avg_vol_list[:limit],
        "highest_turnover": highest_turnover_list[:limit],
        "volume_surge": vol_surge_list[:limit],
        "volume_rise_3d": vol_rise_3d_list[:limit],
        "parameters": {
            "avg_volume_window_sessions": avg_window,
            "volume_surge_min_ratio": surge_min_ratio,
            "consecutive_rise_days": consecutive_days,
        },
    }


def compute_all_stock_indicators(
    tracked_df: pd.DataFrame,
    stocks_history: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Dict[str, Any]]:
    """Compute technical indicators for every tracked symbol having valid candle history."""
    out: Dict[str, Dict[str, Any]] = {}
    if tracked_df is None or tracked_df.empty:
        return out

    for sym in tracked_df["symbol"].astype(str).unique():
        candles = stocks_history.get(sym, [])
        if candles:
            out[sym] = compute_all_indicators(candles)
    return out
