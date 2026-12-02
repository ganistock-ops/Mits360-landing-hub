"""
MITS 360 Market Intelligence - Rolling Historical EOD OHLCV Store

Maintains a compact, gzipped JSON cache (`data/eod_history.json.gz`) of
trailing daily OHLCV candles for tracked NSE equities and major indices.
- Merges today's validated NSE Bhavcopy & index closes on every run.
- Backfills missing or insufficient (< 260 sessions) symbols from Yahoo Finance
  chart API (`query1.finance.yahoo.com`) concurrently.
"""

import datetime
import gzip
import json
import os
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Any, Optional

import pandas as pd

from scripts.config import (
    HTTP_HEADERS,
    YAHOO_CHART_BASE,
    INDEX_DEFINITIONS,
    HISTORY_MAX_SESSIONS,
    HISTORY_MIN_REQUIRED_FOR_BOOTSTRAP,
    HISTORY_FILENAME,
)
from scripts.validation import get_logger, validate_candle_series

logger = get_logger("mits360.history")


def _fetch_yahoo_candles(yahoo_symbol: str, range_str: str = "2y", timeout: int = 10) -> List[Dict[str, Any]]:
    """Fetch daily OHLCV candles from Yahoo Finance v8 chart API."""
    encoded = urllib.parse.quote(yahoo_symbol, safe="")
    url = f"{YAHOO_CHART_BASE}/{encoded}?range={range_str}&interval=1d"
    req = urllib.request.Request(url, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        return []

    res = result[0]
    timestamps = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    # Yahoo timestamps for NSE/BSE markets are market-open UTC; IST (+05:30) matches local exchange date
    ist_tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    candles: List[Dict[str, Any]] = []
    for idx, ts in enumerate(timestamps):
        if ts is None:
            continue
        o = opens[idx] if idx < len(opens) else None
        h = highs[idx] if idx < len(highs) else None
        l = lows[idx] if idx < len(lows) else None
        c = closes[idx] if idx < len(closes) else None
        v = volumes[idx] if idx < len(volumes) else 0
        if None in (o, h, l, c):
            continue
        dt_str = datetime.datetime.fromtimestamp(ts, tz=ist_tz).strftime("%Y-%m-%d")
        candles.append({
            "date": dt_str,
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": int(v) if v is not None else 0,
        })

    return validate_candle_series(candles)


def load_history_store(data_dir: str) -> Dict[str, Any]:
    """Load existing gzipped OHLCV store from disk if available."""
    path = os.path.join(data_dir, HISTORY_FILENAME)
    if not os.path.exists(path):
        logger.info("No existing history store found at %s; initializing fresh store.", path)
        return {"meta": {"version": 1}, "stocks": {}, "indices": {}}

    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return {"meta": {"version": 1}, "stocks": {}, "indices": {}}
        raw.setdefault("meta", {"version": 1})
        raw.setdefault("stocks", {})
        raw.setdefault("indices", {})
        return raw
    except Exception as exc:
        logger.warning("Failed to load history store (%s); starting fresh.", exc)
        return {"meta": {"version": 1}, "stocks": {}, "indices": {}}


def save_history_store(data_dir: str, store: Dict[str, Any]) -> str:
    """Save validated rolling OHLCV history store as compact gzipped JSON."""
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, HISTORY_FILENAME)
    tmp_path = path + ".tmp"
    with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(store, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp_path, path)
    logger.info(
        "Saved rolling EOD history store (%d stocks, %d indices) to %s",
        len(store.get("stocks", {})),
        len(store.get("indices", {})),
        path,
    )
    return path


def merge_daily_bhavcopy_into_history(
    store: Dict[str, Any],
    trade_date: datetime.date,
    tracked_df: pd.DataFrame,
    index_data: Dict[str, Dict[str, Any]],
) -> None:
    """Append/update today's validated NSE Bhavcopy & index bars into the rolling store."""
    trade_iso = trade_date.isoformat()
    stocks_map = store.setdefault("stocks", {})
    indices_map = store.setdefault("indices", {})

    if tracked_df is not None and not tracked_df.empty:
        for _, row in tracked_df.iterrows():
            sym = str(row["symbol"]).strip().upper()
            bar = {
                "date": trade_iso,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": int(row["volume"]),
            }
            existing = stocks_map.get(sym, [])
            existing.append(bar)
            validated = validate_candle_series(existing)[-HISTORY_MAX_SESSIONS:]
            if validated:
                stocks_map[sym] = validated

    for spec in INDEX_DEFINITIONS:
        key = spec["key"]
        idx_info = index_data.get(key)
        if not idx_info or not idx_info.get("close") or idx_info["close"] <= 0:
            continue
        c_val = float(idx_info["close"])
        o_val = float(idx_info.get("open") or c_val)
        h_val = float(idx_info.get("high") or max(o_val, c_val))
        l_val = float(idx_info.get("low") or min(o_val, c_val))
        # Avoid overwriting good historical intraday range with flat placeholder if H == L == C and points_change == 0
        bar = {
            "date": trade_iso,
            "open": o_val,
            "high": h_val,
            "low": l_val,
            "close": c_val,
            "volume": int(idx_info.get("volume") or 0),
        }
        existing = indices_map.get(key, [])
        # Do not overwrite an existing non-flat bar for the same date with a flat bar
        same_date_existing = next((b for b in existing if b.get("date") == trade_iso), None)
        if same_date_existing and same_date_existing.get("high", 0) > same_date_existing.get("low", 0) and h_val == l_val:
            continue
        existing.append(bar)
        validated = validate_candle_series(existing)[-HISTORY_MAX_SESSIONS:]
        if validated:
            indices_map[key] = validated


def backfill_missing_history(
    store: Dict[str, Any],
    symbols: List[str],
    trade_date: datetime.date,
    min_sessions: int = HISTORY_MIN_REQUIRED_FOR_BOOTSTRAP,
    max_workers: int = 12,
    enable_network_backfill: bool = True,
) -> Dict[str, int]:
    """
    Ensure tracked equities and major indices have at least `min_sessions` historical
    candles when network backfill is enabled. Always preserves Bhavcopy values on `trade_date`.
    """
    stats = {"stocks_backfilled": 0, "stocks_failed": 0, "indices_backfilled": 0, "indices_failed": 0}
    if not enable_network_backfill:
        return stats

    stocks_map = store.setdefault("stocks", {})
    indices_map = store.setdefault("indices", {})
    trade_iso = trade_date.isoformat()

    # Check which indices need backfill (or have stale last date before trade_date)
    indices_to_fetch = []
    for spec in INDEX_DEFINITIONS:
        key = spec["key"]
        series = indices_map.get(key, [])
        if len(series) < min_sessions or (series and series[-1]["date"] < trade_iso):
            indices_to_fetch.append(spec)

    if indices_to_fetch:
        logger.info("Backfilling historical candles for %d indices via Yahoo Finance...", len(indices_to_fetch))

        def fetch_idx(spec):
            try:
                candles = _fetch_yahoo_candles(spec["yahoo"], range_str="2y", timeout=10)
                return spec["key"], candles
            except Exception:
                return spec["key"], []

        with ThreadPoolExecutor(max_workers=min(8, len(indices_to_fetch))) as ex:
            for key, candles in ex.map(fetch_idx, indices_to_fetch):
                if candles:
                    merged = validate_candle_series(candles + indices_map.get(key, []))
                    # Keep candles up to trade_date
                    merged = [c for c in merged if c["date"] <= trade_iso][-HISTORY_MAX_SESSIONS:]
                    indices_map[key] = merged
                    stats["indices_backfilled"] += 1
                else:
                    stats["indices_failed"] += 1

    # Check which stocks need backfill
    stocks_to_fetch = [
        s for s in symbols
        if len(stocks_map.get(s, [])) < min_sessions
    ]

    if stocks_to_fetch:
        logger.info("Backfilling 2Y historical OHLCV for %d stocks via Yahoo Finance...", len(stocks_to_fetch))

        def fetch_stk(sym: str):
            try:
                candles = _fetch_yahoo_candles(f"{sym}.NS", range_str="2y", timeout=10)
                return sym, candles
            except Exception:
                return sym, []

        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            for sym, candles in ex.map(fetch_stk, stocks_to_fetch):
                if candles:
                    # Merge historical Yahoo bars with any Bhavcopy bar already ingested for trade_date
                    existing = stocks_map.get(sym, [])
                    # Put Yahoo first so official NSE Bhavcopy overwrites matching dates in validate_candle_series
                    merged = validate_candle_series(candles + existing)
                    merged = [c for c in merged if c["date"] <= trade_iso][-HISTORY_MAX_SESSIONS:]
                    stocks_map[sym] = merged
                    stats["stocks_backfilled"] += 1
                else:
                    stats["stocks_failed"] += 1

        logger.info(
            "Backfill completed: %d stocks ok, %d failed; %d indices ok, %d failed.",
            stats["stocks_backfilled"],
            stats["stocks_failed"],
            stats["indices_backfilled"],
            stats["indices_failed"],
        )

    return stats


def update_and_load_history(
    data_dir: str,
    trade_date: datetime.date,
    tracked_df: pd.DataFrame,
    index_data: Dict[str, Dict[str, Any]],
    enable_network_backfill: bool = True,
) -> Dict[str, Any]:
    """
    Full Stage-2 historical workflow:
    1. Load persisted rolling OHLCV history store.
    2. Merge today's NSE Bhavcopy & index closes.
    3. Backfill any symbols/indices below 260 sessions (if enabled).
    4. Persist updated history store.
    """
    store = load_history_store(data_dir)
    merge_daily_bhavcopy_into_history(store, trade_date, tracked_df, index_data)

    symbols = (
        sorted(tracked_df["symbol"].astype(str).str.strip().str.upper().unique().tolist())
        if tracked_df is not None and not tracked_df.empty
        else []
    )
    backfill_missing_history(
        store=store,
        symbols=symbols,
        trade_date=trade_date,
        enable_network_backfill=enable_network_backfill,
    )

    # Re-apply today's Bhavcopy bars after backfill so official NSE EOD OHLCV takes precedence
    merge_daily_bhavcopy_into_history(store, trade_date, tracked_df, index_data)
    store["meta"] = {
        "version": 1,
        "last_trade_date": trade_date.isoformat(),
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    save_history_store(data_dir, store)
    return store
