"""
MITS 360 Market Intelligence - Data Validation & Logging Utilities
"""

import logging
from typing import Dict, List, Any, Tuple
import pandas as pd


def get_logger(name: str = "mits360") -> logging.Logger:
    """Configure and return a clean stdout logger."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter("[%(levelname)s] %(name)s: %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def validate_bhavcopy_df(df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Validate and sanitize the ingested daily NSE Bhavcopy DataFrame.
    Drops rows with invalid symbols or non-positive OHLC prices and reports stats.
    """
    if df is None or df.empty:
        return pd.DataFrame(), {"valid": False, "reason": "Empty DataFrame", "rows_in": 0, "rows_out": 0}

    rows_in = len(df)
    clean = df.copy()

    required_cols = ["symbol", "open", "high", "low", "close", "prev_close", "volume"]
    missing_cols = [c for c in required_cols if c not in clean.columns]
    if missing_cols:
        return pd.DataFrame(), {
            "valid": False,
            "reason": f"Missing required columns: {missing_cols}",
            "rows_in": rows_in,
            "rows_out": 0,
        }

    clean["symbol"] = clean["symbol"].astype(str).str.strip().str.upper()
    clean = clean[clean["symbol"].str.len() > 0]

    for col in ("open", "high", "low", "close", "prev_close"):
        clean[col] = pd.to_numeric(clean[col], errors="coerce")

    clean["volume"] = pd.to_numeric(clean["volume"], errors="coerce").fillna(0).astype("int64")
    if "turnover_cr" in clean.columns:
        clean["turnover_cr"] = pd.to_numeric(clean["turnover_cr"], errors="coerce").fillna(0.0)
    else:
        clean["turnover_cr"] = 0.0

    # Keep valid positive OHLC & prev_close, ensure high >= low
    valid_mask = (
        clean["close"].notna()
        & (clean["close"] > 0)
        & clean["prev_close"].notna()
        & (clean["prev_close"] > 0)
        & clean["open"].notna()
        & (clean["open"] > 0)
        & clean["high"].notna()
        & clean["low"].notna()
        & (clean["high"] >= clean["low"])
        & (clean["volume"] >= 0)
    )
    clean = clean[valid_mask].drop_duplicates(subset=["symbol"], keep="first").copy()

    stats = {
        "valid": len(clean) > 0,
        "rows_in": rows_in,
        "rows_out": len(clean),
        "dropped_rows": rows_in - len(clean),
    }
    return clean, stats


def validate_candle_series(candles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Validate and normalize a historical daily OHLCV candle list.
    Input items: {"date": "YYYY-MM-DD", "open": float, "high": float, "low": float, "close": float, "volume": int}
    Ensures strictly ascending unique dates, positive prices, high >= low, and volume >= 0.
    """
    if not candles:
        return []

    by_date: Dict[str, Dict[str, Any]] = {}
    for bar in candles:
        dt = str(bar.get("date", "")).strip()
        if len(dt) != 10:
            continue
        try:
            o = float(bar["open"])
            h = float(bar["high"])
            l = float(bar["low"])
            c = float(bar["close"])
            v = int(float(bar.get("volume", 0) or 0))
        except (KeyError, TypeError, ValueError):
            continue

        if c <= 0 or o <= 0 or h <= 0 or l <= 0 or h < l or v < 0:
            continue

        # Ensure high/low envelope covers open and close if minor feed discrepancy exists
        h_norm = max(h, o, c)
        l_norm = min(l, o, c)
        by_date[dt] = {
            "date": dt,
            "open": round(o, 2),
            "high": round(h_norm, 2),
            "low": round(l_norm, 2),
            "close": round(c, 2),
            "volume": v,
        }

    return [by_date[d] for d in sorted(by_date.keys())]
