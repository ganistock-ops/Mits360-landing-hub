"""
MITS 360 Market Intelligence - Relative Strength, Beta & Index Technical Overview

Implements:
- Section 9:
  - 1-Year Stock Relative Strength vs Nifty 50 (matched trading dates)
  - 1-Year Index Relative Strength vs Nifty 50 (matched trading dates)
  - High Beta Stocks vs Nifty 50 (sample covariance / variance on matched daily returns)
- Section 11:
  - Technical Market Overview cards for Nifty 50, Bank Nifty, and Sensex
"""

import datetime
from typing import Dict, List, Any, Optional, Tuple
import pandas as pd

from scripts.config import (
    INDEX_DEFINITIONS,
    RS_LOOKBACK_SESSIONS,
    BETA_LOOKBACK_SESSIONS,
    BETA_MIN_OBSERVATIONS,
    CARD_VIEW_ALL_LIMIT,
)
from scripts.indicators import compute_all_indicators


def _calculate_date_matched_1y_return(
    asset_candles: List[Dict[str, Any]],
    benchmark_candles: List[Dict[str, Any]],
    target_sessions: int = RS_LOOKBACK_SESSIONS,
    min_matched_sessions: int = 230,
) -> Optional[Dict[str, Any]]:
    """
    Compute 1-Year return for both an asset and Nifty 50 using exact matching
    historical trading dates.
    """
    if not asset_candles or not benchmark_candles:
        return None

    bench_map = {c["date"]: float(c["close"]) for c in benchmark_candles if float(c.get("close", 0)) > 0}
    asset_map = {c["date"]: float(c["close"]) for c in asset_candles if float(c.get("close", 0)) > 0}

    common_dates = sorted(set(bench_map.keys()) & set(asset_map.keys()))
    if len(common_dates) < min_matched_sessions:
        return None

    lookback_idx = max(0, len(common_dates) - target_sessions)
    start_date = common_dates[lookback_idx]
    end_date = common_dates[-1]

    # Ensure the matched span covers at least ~320 calendar days for a valid 1-Year return
    d_start = datetime.date.fromisoformat(start_date)
    d_end = datetime.date.fromisoformat(end_date)
    if (d_end - d_start).days < 320:
        return None

    a_start, a_end = asset_map[start_date], asset_map[end_date]
    b_start, b_end = bench_map[start_date], bench_map[end_date]
    if a_start <= 0 or b_start <= 0:
        return None

    asset_ret = round(((a_end - a_start) / a_start) * 100.0, 2)
    bench_ret = round(((b_end - b_start) / b_start) * 100.0, 2)
    rs_diff = round(asset_ret - bench_ret, 2)

    return {
        "start_date": start_date,
        "end_date": end_date,
        "matched_sessions": len(common_dates) - lookback_idx,
        "asset_return_pct": asset_ret,
        "benchmark_return_pct": bench_ret,
        "relative_strength_pct": rs_diff,
        "asset_close": round(a_end, 2),
    }


def compute_beta_vs_benchmark(
    asset_candles: List[Dict[str, Any]],
    benchmark_candles: List[Dict[str, Any]],
    lookback_sessions: int = BETA_LOOKBACK_SESSIONS,
    min_observations: int = BETA_MIN_OBSERVATIONS,
) -> Optional[Dict[str, Any]]:
    """
    Calculate historical Beta of a stock vs Nifty 50:
    Beta = Cov(r_stock, r_nifty) / Var(r_nifty) (using sample ddof=1)
    Daily returns are computed strictly on consecutive matched trading dates
    (gap <= 7 calendar days so stale gaps do not distort covariance).
    """
    if not asset_candles or not benchmark_candles:
        return None

    bench_map = {c["date"]: float(c["close"]) for c in benchmark_candles if float(c.get("close", 0)) > 0}
    asset_map = {c["date"]: float(c["close"]) for c in asset_candles if float(c.get("close", 0)) > 0}

    common_dates = sorted(set(bench_map.keys()) & set(asset_map.keys()))
    if len(common_dates) < min_observations + 1:
        return None

    window_dates = common_dates[-(lookback_sessions + 1) :]
    stock_rets: List[float] = []
    bench_rets: List[float] = []

    for i in range(1, len(window_dates)):
        d_prev = datetime.date.fromisoformat(window_dates[i - 1])
        d_curr = datetime.date.fromisoformat(window_dates[i])
        if (d_curr - d_prev).days > 7:
            continue

        s0, s1 = asset_map[window_dates[i - 1]], asset_map[window_dates[i]]
        b0, b1 = bench_map[window_dates[i - 1]], bench_map[window_dates[i]]
        if s0 <= 0 or b0 <= 0:
            continue

        stock_rets.append((s1 - s0) / s0)
        bench_rets.append((b1 - b0) / b0)

    n = len(stock_rets)
    if n < min_observations:
        return None

    mean_s = sum(stock_rets) / float(n)
    mean_b = sum(bench_rets) / float(n)

    cov = sum((rs - mean_s) * (rb - mean_b) for rs, rb in zip(stock_rets, bench_rets)) / float(n - 1)
    var_b = sum((rb - mean_b) ** 2 for rb in bench_rets) / float(n - 1)
    if var_b <= 0:
        return None

    beta = cov / var_b
    return {
        "beta": round(beta, 2),
        "observations": n,
        "start_date": window_dates[0],
        "end_date": window_dates[-1],
    }


def compute_relative_strength_suite(
    tracked_df: pd.DataFrame,
    stocks_history: Dict[str, List[Dict[str, Any]]],
    indices_history: Dict[str, List[Dict[str, Any]]],
    limit: int = CARD_VIEW_ALL_LIMIT,
) -> Dict[str, Any]:
    """
    Compute:
    - 1-Year Stock Relative Strength vs Nifty 50
    - 1-Year Index Relative Strength vs Nifty 50
    - High Beta Stocks vs Nifty 50
    """
    nifty_candles = indices_history.get("Nifty 50", [])
    if not nifty_candles:
        return {
            "benchmark_name": "Nifty 50",
            "benchmark_1y_return_pct": None,
            "stock_relative_strength": [],
            "index_relative_strength": [],
            "high_beta_stocks": [],
            "parameters": {
                "rs_lookback_sessions": RS_LOOKBACK_SESSIONS,
                "beta_lookback_sessions": BETA_LOOKBACK_SESSIONS,
                "beta_min_observations": BETA_MIN_OBSERVATIONS,
            },
        }

    # Benchmark 1Y self-return for display header
    self_rs = _calculate_date_matched_1y_return(nifty_candles, nifty_candles, target_sessions=RS_LOOKBACK_SESSIONS)
    benchmark_1y_ret = self_rs["benchmark_return_pct"] if self_rs else None

    # 1-Year Index RS vs Nifty 50
    index_rs_list: List[Dict[str, Any]] = []
    for spec in INDEX_DEFINITIONS:
        key = spec["key"]
        if key in ("Nifty 50", "India VIX"):
            continue
        candles = indices_history.get(key, [])
        rs = _calculate_date_matched_1y_return(candles, nifty_candles, target_sessions=RS_LOOKBACK_SESSIONS)
        if rs:
            index_rs_list.append({
                "name": spec["display"],
                "key": key,
                "close": rs["asset_close"],
                "index_return_pct": rs["asset_return_pct"],
                "nifty_return_pct": rs["benchmark_return_pct"],
                "relative_strength_pct": rs["relative_strength_pct"],
                "start_date": rs["start_date"],
                "end_date": rs["end_date"],
            })

    index_rs_list.sort(key=lambda x: x["relative_strength_pct"], reverse=True)

    # 1-Year Stock RS & Beta vs Nifty 50
    stock_rs_list: List[Dict[str, Any]] = []
    high_beta_list: List[Dict[str, Any]] = []

    if tracked_df is not None and not tracked_df.empty:
        for _, row in tracked_df.iterrows():
            sym = str(row["symbol"])
            candles = stocks_history.get(sym, [])
            if not candles:
                continue

            rs = _calculate_date_matched_1y_return(candles, nifty_candles, target_sessions=RS_LOOKBACK_SESSIONS)
            if rs:
                stock_rs_list.append({
                    "symbol": sym,
                    "name": str(row.get("company_name", sym)),
                    "close": round(float(row["close"]), 2),
                    "change_pct": round(float(row["change_pct"]), 2),
                    "stock_return_pct": rs["asset_return_pct"],
                    "nifty_return_pct": rs["benchmark_return_pct"],
                    "relative_strength_pct": rs["relative_strength_pct"],
                    "start_date": rs["start_date"],
                    "end_date": rs["end_date"],
                })

            beta_res = compute_beta_vs_benchmark(
                candles, nifty_candles,
                lookback_sessions=BETA_LOOKBACK_SESSIONS,
                min_observations=BETA_MIN_OBSERVATIONS,
            )
            if beta_res and beta_res["beta"] > 1.0:
                high_beta_list.append({
                    "symbol": sym,
                    "name": str(row.get("company_name", sym)),
                    "close": round(float(row["close"]), 2),
                    "change_pct": round(float(row["change_pct"]), 2),
                    "beta": beta_res["beta"],
                    "observations": beta_res["observations"],
                })

    stock_rs_list.sort(key=lambda x: x["relative_strength_pct"], reverse=True)
    high_beta_list.sort(key=lambda x: (x["beta"], abs(x["change_pct"])), reverse=True)

    return {
        "benchmark_name": "Nifty 50",
        "benchmark_1y_return_pct": benchmark_1y_ret,
        "stock_relative_strength": stock_rs_list[:limit],
        "index_relative_strength": index_rs_list[:limit],
        "high_beta_stocks": high_beta_list[:limit],
        "parameters": {
            "rs_lookback_sessions": RS_LOOKBACK_SESSIONS,
            "beta_lookback_sessions": BETA_LOOKBACK_SESSIONS,
            "beta_min_observations": BETA_MIN_OBSERVATIONS,
        },
    }


def compute_technical_market_overview(
    indices_history: Dict[str, List[Dict[str, Any]]],
    market_overview: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Build compact Technical Market Overview cards for Nifty 50, Bank Nifty, and Sensex:
    RSI(14), Moving Average Position, MACD direction, ATR(14), Bollinger Bands,
    and overall Bullish / Bearish / Neutral interpretation.
    """
    targets = [
        ("Nifty 50", "Nifty 50"),
        ("Nifty Bank", "Bank Nifty"),
        ("Sensex", "Sensex"),
    ]
    overview_map = {item["key"]: item for item in market_overview}
    cards: List[Dict[str, Any]] = []

    for idx_key, display in targets:
        candles = indices_history.get(idx_key, [])
        ov = overview_map.get(idx_key, {})
        ind = compute_all_indicators(candles) if candles else {"sessions": 0, "condition": "Insufficient Data"}

        close_val = ov.get("close") or ind.get("close")
        chg_pct = ov.get("change_pct") if ov else ind.get("daily_change_pct")

        # Moving average position summary
        ma_above = []
        ma_below = []
        for p in (20, 50, 100, 200):
            ma_val = ind.get(f"sma_{p}")
            if ma_val is not None and close_val is not None:
                if close_val >= ma_val:
                    ma_above.append(f"SMA{p}")
                else:
                    ma_below.append(f"SMA{p}")

        if not ma_above and not ma_below:
            ma_position = "Insufficient History"
        elif not ma_below:
            ma_position = "Above all key SMAs (20/50/100/200)"
        elif not ma_above:
            ma_position = "Below all key SMAs (20/50/100/200)"
        else:
            ma_position = f"Above {', '.join(ma_above)}; Below {', '.join(ma_below)}"

        macd_info = ind.get("macd") or {}
        rsi_val = ind.get("rsi_14")
        atr_val = ind.get("atr_14")
        atr_pct = ind.get("atr_pct")
        condition = ind.get("condition", "Insufficient Data")

        # Build clear, factual interpretation (no unsupported predictions)
        if condition == "Insufficient Data":
            summary = "Insufficient historical candles to evaluate technical regime."
        else:
            parts = []
            if rsi_val is not None:
                rsi_lbl = "Overbought (>70)" if rsi_val > 70 else ("Oversold (<30)" if rsi_val < 30 else ("Positive momentum" if rsi_val >= 55 else ("Weak momentum" if rsi_val <= 45 else "Neutral zone")))
                parts.append(f"RSI(14) at {rsi_val} ({rsi_lbl})")
            if macd_info:
                parts.append(f"MACD {macd_info.get('direction', 'Neutral')} ({macd_info.get('momentum', '')})".strip())
            parts.append(ma_position)
            summary = " • ".join(parts)

        cards.append({
            "key": idx_key,
            "name": display,
            "close": round(float(close_val), 2) if close_val is not None else None,
            "change_pct": round(float(chg_pct), 2) if chg_pct is not None else None,
            "sessions": ind.get("sessions", 0),
            "rsi_14": rsi_val,
            "sma_20": ind.get("sma_20"),
            "sma_50": ind.get("sma_50"),
            "sma_100": ind.get("sma_100"),
            "sma_200": ind.get("sma_200"),
            "ema_20": ind.get("ema_20"),
            "ema_50": ind.get("ema_50"),
            "dist_sma_20_pct": ind.get("dist_sma_20_pct"),
            "dist_sma_50_pct": ind.get("dist_sma_50_pct"),
            "dist_sma_200_pct": ind.get("dist_sma_200_pct"),
            "ma_position": ma_position,
            "macd": macd_info or None,
            "atr_14": atr_val,
            "atr_pct": atr_pct,
            "bollinger_bands": ind.get("bollinger_bands"),
            "condition": condition,
            "interpretation": summary,
        })

    return cards
