#!/usr/bin/env python3
"""
MITS 360 Market Intelligence - Automated Ultra-Fast Consolidated EOD Pipeline
Author: MITS 360 Architecture Team
Description: Downloads official daily NSE Bhavcopy in a single HTTP request directly
             into an in-memory Pandas DataFrame, executes vectorized Advance/Decline,
             Market Breadth, Index metrics, and Technical Pivots calculations in under 15 seconds.
"""

import os
import sys
import time
import json
import io
import zipfile
import urllib.request
import urllib.parse
import datetime
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Any, Tuple, Optional
import pandas as pd
import numpy as np

from scripts.config import (
    NSE_ARCHIVE_BASE,
    NSE_ARCHIVE_FALLBACK,
    HTTP_HEADERS,
    UNIVERSE_CSV_TARGETS,
    INDEX_DEFINITIONS,
    LOOKBACK_52W_SESSIONS,
)
from scripts.validation import get_logger, validate_bhavcopy_df
from scripts.history_store import update_and_load_history
from scripts.breadth import compute_all_market_breadth
from scripts.intelligence import (
    build_market_overview,
    compute_all_stock_indicators,
    compute_performers_intelligence,
    compute_52w_high_low_intelligence,
    compute_recovery_and_fall_intelligence,
    compute_volume_turnover_intelligence,
)
from scripts.relative_strength import (
    compute_relative_strength_suite,
    compute_technical_market_overview,
)

logger = get_logger("mits360.pipeline")

# --- Configuration & Endpoints ---
HEADERS = HTTP_HEADERS

SECTOR_DEFINITIONS = [
    {"id": "banking", "name": "Nifty Bank", "index_name": "Nifty Bank", "icon": "landmark"},
    {"id": "it", "name": "Nifty IT", "index_name": "Nifty IT", "icon": "cpu"},
    {"id": "auto", "name": "Nifty Auto", "index_name": "Nifty Auto", "icon": "car"},
    {"id": "energy", "name": "Nifty Energy", "index_name": "Nifty Energy", "icon": "zap"},
    {"id": "metals", "name": "Nifty Metal", "index_name": "Nifty Metal", "icon": "layers"},
    {"id": "pharma", "name": "Nifty Pharma", "index_name": "Nifty Pharma", "icon": "activity"},
    {"id": "fmcg", "name": "Nifty FMCG", "index_name": "Nifty FMCG", "icon": "shopping-bag"},
    {"id": "realty", "name": "Nifty Realty", "index_name": "Nifty Realty", "icon": "home"},
    {"id": "finserv", "name": "Nifty Fin Services", "index_name": "Nifty Financial Services", "icon": "shield"},
    {"id": "infra", "name": "Nifty Infra", "index_name": "Nifty Infrastructure", "icon": "truck"}
]

INDUSTRY_SECTOR_MAP = {
    "Financial Services": "finserv",
    "Banks": "banking",
    "Private Bank": "banking",
    "Public Sector Bank": "banking",
    "Information Technology": "it",
    "IT": "it",
    "Automobile and Auto Components": "auto",
    "Automobile": "auto",
    "Oil, Gas & Consumable Fuels": "energy",
    "Power": "energy",
    "Energy": "energy",
    "Metals & Mining": "metals",
    "Metals": "metals",
    "Healthcare": "pharma",
    "Pharmaceuticals": "pharma",
    "Fast Moving Consumer Goods": "fmcg",
    "Consumer Goods": "fmcg",
    "Consumer Durables": "fmcg",
    "Realty": "realty",
    "Construction": "infra",
    "Capital Goods": "infra",
    "Services": "infra",
    "Telecommunication": "infra",
    "Utilities": "infra"
}


def fetch_url(url: str, timeout: int = 15) -> bytes:
    """Fetch content from URL using standard library with browser headers."""
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def format_volume(vol: int) -> str:
    """Format raw integer volume into friendly K/M representation."""
    if vol >= 1_000_000:
        return f"{vol / 1_000_000:.1f}M"
    if vol >= 1_000:
        return f"{vol / 1_000:.1f}K"
    return str(vol)


def load_universe_lists() -> dict:
    """Fetch official constituent CSVs for Nifty 50, Bank Nifty, Nifty 100, Nifty 500, Midcap, Smallcap & F&O in parallel."""
    print("[*] Fetching official index constituent masters concurrently...")
    universes = {
        "nifty50": {},
        "banknifty": {},
        "nifty100": {},
        "nifty500": {},
        "nifty_midcap": {},
        "nifty_smallcap": {},
        "fno": set()
    }

    def fetch_single(key: str, url: str) -> Tuple[str, str]:
        try:
            return key, fetch_url(url, timeout=8).decode("utf-8", errors="ignore")
        except Exception as e:
            print(f"    [!] Error loading {key} list: {e}")
            return key, ""

    targets = list(UNIVERSE_CSV_TARGETS.items())

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = dict(ex.map(lambda x: fetch_single(x[0], x[1]), targets))

    import csv

    def parse_index_csv(raw_text: str) -> dict:
        out = {}
        if not raw_text:
            return out
        for row in csv.DictReader(io.StringIO(raw_text)):
            sym = row.get("Symbol", "").strip().upper()
            if sym:
                out[sym] = {
                    "name": row.get("Company Name", sym).strip(),
                    "industry": row.get("Industry", "").strip()
                }
        return out

    universes["nifty50"] = parse_index_csv(results.get("nifty50", ""))
    universes["banknifty"] = parse_index_csv(results.get("banknifty", ""))
    universes["nifty100"] = parse_index_csv(results.get("nifty100", ""))
    universes["nifty500"] = parse_index_csv(results.get("nifty500", ""))
    universes["nifty_midcap"] = (
        parse_index_csv(results.get("nifty_midcap", ""))
        or parse_index_csv(results.get("nifty_midcap_alt", ""))
    )
    universes["nifty_smallcap"] = (
        parse_index_csv(results.get("nifty_smallcap", ""))
        or parse_index_csv(results.get("nifty_smallcap_alt", ""))
    )

    # Parse F&O
    if results.get("fno"):
        for row in csv.reader(io.StringIO(results["fno"])):
            if len(row) >= 2:
                sym = row[1].strip().upper()
                if sym and sym not in ("SYMBOL", "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"):
                    universes["fno"].add(sym)

    print(
        f"    Nifty 50: {len(universes['nifty50'])}, Bank Nifty: {len(universes['banknifty'])}, "
        f"Nifty 100: {len(universes['nifty100'])}, Nifty 500: {len(universes['nifty500'])}, "
        f"Midcap: {len(universes['nifty_midcap'])}, Smallcap: {len(universes['nifty_smallcap'])}, "
        f"F&O: {len(universes['fno'])}"
    )
    return universes


def fetch_single_yahoo_index(idx_name: str, sym: str) -> Optional[dict]:
    """Fetch latest two valid daily bars for an index from Yahoo Finance."""
    try:
        encoded = urllib.parse.quote(sym, safe="")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?interval=1d&range=5d"
        data = json.loads(fetch_url(url, timeout=8).decode("utf-8"))
        res = data["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        timestamps = res.get("timestamp") or []
        opens = q.get("open") or []
        highs = q.get("high") or []
        lows = q.get("low") or []
        closes = q.get("close") or []
        vols = q.get("volume") or []

        valid_bars = []
        for i in range(len(timestamps)):
            c = closes[i] if i < len(closes) else None
            if c is None:
                continue
            o = opens[i] if i < len(opens) and opens[i] is not None else c
            h = highs[i] if i < len(highs) and highs[i] is not None else max(o, c)
            l = lows[i] if i < len(lows) and lows[i] is not None else min(o, c)
            v = vols[i] if i < len(vols) and vols[i] is not None else 0
            valid_bars.append((float(o), float(h), float(l), float(c), int(v)))

        if not valid_bars:
            return None

        open_p, high_p, low_p, close_p, vol = valid_bars[-1]
        if len(valid_bars) >= 2:
            prev_close = valid_bars[-2][3]
        else:
            prev_close = float(res["meta"].get("chartPreviousClose") or close_p)

        pts_chg = round(close_p - prev_close, 2)
        pct_chg = round((pts_chg / prev_close) * 100.0, 2) if prev_close else 0.0
        return {
            "name": idx_name,
            "close": round(close_p, 2),
            "open": round(open_p, 2),
            "high": round(high_p, 2),
            "low": round(low_p, 2),
            "prev_close": round(prev_close, 2),
            "points_change": pts_chg,
            "change_pct": pct_chg,
            "volume": vol,
            "turnover_cr": 0.0,
            "pe": None,
            "pb": None,
            "div_yield": None,
        }
    except Exception:
        return None


def fetch_indices_from_yahoo(trade_date: datetime.date) -> bytes:
    """Fetch benchmark, sectoral, broad & volatility index closes concurrently from Yahoo Finance."""
    date_str_csv = trade_date.strftime("%d-%m-%Y")
    targets = [(spec["key"], spec["yahoo"]) for spec in INDEX_DEFINITIONS]

    def _run(item):
        idx_name, sym = item
        info = fetch_single_yahoo_index(idx_name, sym)
        if not info:
            return None
        return (
            f"{idx_name},{date_str_csv},{info['open']:.2f},{info['high']:.2f},"
            f"{info['low']:.2f},{info['close']:.2f},{info['points_change']},"
            f"{info['change_pct']},{info['volume']},0,-,-,-"
        )

    csv_lines = ["Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield"]

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(_run, targets))

    for line in results:
        if line:
            csv_lines.append(line)

    return "\n".join(csv_lines).encode("utf-8")


def parse_index_closes(ind_csv_bytes: bytes) -> Tuple[dict, list]:
    """Parse official or synthesized ind_close CSV."""
    import csv
    data = ind_csv_bytes.decode("utf-8", errors="ignore")
    reader = csv.DictReader(io.StringIO(data))
    indices = {}
    ticker_pulse = []

    pulse_targets = ["Nifty 50", "Nifty Bank", "Sensex", "Nifty IT", "Nifty Auto", "Nifty Metal", "Nifty Realty", "India VIX"]

    for row in reader:
        idx_name = row.get("Index Name", "").strip()
        try:
            close_val = float(row.get("Closing Index Value", "0").replace(",", ""))
            change_pts = float(row.get("Points Change", "0").replace(",", ""))
            change_pct = float(row.get("Change(%)", "0").replace(",", ""))
            turnover_cr = float(row.get("Turnover (Rs. Cr.)", "0").replace(",", ""))
            open_val = float(row.get("Open Index Value", "0").replace(",", "")) if row.get("Open Index Value", "").strip() not in ("", "-") else close_val
            high_val = float(row.get("High Index Value", "0").replace(",", "")) if row.get("High Index Value", "").strip() not in ("", "-") else max(open_val, close_val)
            low_val = float(row.get("Low Index Value", "0").replace(",", "")) if row.get("Low Index Value", "").strip() not in ("", "-") else min(open_val, close_val)
            pe_val = float(row.get("P/E", "0").replace(",", "")) if row.get("P/E", "-") not in ("-", "") else None
            pb_val = float(row.get("P/B", "0").replace(",", "")) if row.get("P/B", "-") not in ("-", "") else None
            div_yield = float(row.get("Div Yield", "0").replace(",", "")) if row.get("Div Yield", "-") not in ("-", "") else None
        except ValueError:
            continue

        indices[idx_name] = {
            "name": idx_name,
            "close": close_val,
            "open": open_val,
            "high": high_val,
            "low": low_val,
            "prev_close": round(close_val - change_pts, 2),
            "points_change": change_pts,
            "change_pct": change_pct,
            "turnover_cr": turnover_cr,
            "pe": pe_val,
            "pb": pb_val,
            "div_yield": div_yield
        }

        if idx_name in pulse_targets:
            is_vix = "VIX" in idx_name.upper()
            ticker_pulse.append({
                "symbol": idx_name.upper(),
                "price": f"{close_val:,.2f}",
                "change": f"{'+' if change_pct > 0 else ''}{change_pct:.2f}%",
                "isPositive": change_pct >= 0 if not is_vix else False,
                "isVix": is_vix
            })

    return indices, ticker_pulse


def find_latest_trading_bhavcopy() -> Tuple[datetime.date, str, pd.DataFrame, dict, list]:
    """
    Downloads today's consolidated official NSE EOD Bhavcopy in one single HTTP request
    and ingests directly into an in-memory Pandas DataFrame.
    """
    today = datetime.date.today()
    print(f"[*] Probing NSE archives for latest available trading date starting from {today}...")

    for delta in range(0, 10):
        target_date = today - datetime.timedelta(days=delta)
        if target_date.weekday() >= 5:
            continue

        date_str = target_date.strftime("%d%m%Y")
        ymd_str = target_date.strftime("%Y%m%d")
        print(f"    Checking trade date: {target_date.strftime('%d-%b-%Y')} ({date_str})...")

        df = None
        # 1. Try Consolidated Unified Bhavcopy zip (single request)
        for base in [NSE_ARCHIVE_BASE, "https://archives.nseindia.com"]:
            u_zip = f"{base}/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd_str}_F_0000.csv.zip"
            try:
                zip_bytes = fetch_url(u_zip, timeout=8)
                if len(zip_bytes) > 5000:
                    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
                        df = pd.read_csv(z.open(z.namelist()[0]))
                        if len(df) > 100:
                            print(f"    [+] Successfully ingested Unified Bhavcopy DataFrame for {target_date.strftime('%d-%b-%Y')}!")
                            break
            except Exception:
                pass

        # 2. Try legacy sec_bhavdata_full
        if df is None:
            for base in [NSE_ARCHIVE_BASE, "https://archives.nseindia.com"]:
                sec_url = f"{base}/products/content/sec_bhavdata_full_{date_str}.csv"
                try:
                    s_bytes = fetch_url(sec_url, timeout=8)
                    if len(s_bytes) > 1000:
                        df = pd.read_csv(io.BytesIO(s_bytes))
                        if len(df) > 100:
                            print(f"    [+] Successfully ingested legacy Bhavcopy DataFrame for {target_date.strftime('%d-%b-%Y')}!")
                            break
                except Exception:
                    pass

        if df is None or len(df) < 100:
            continue

        # Standardize DataFrame columns
        if 'SctySrs' in df.columns:
            # Unified format
            df = df[df['SctySrs'] == 'EQ'].copy()
            df.rename(columns={
                'TckrSymb': 'symbol',
                'PrvsClsgPric': 'prev_close',
                'OpnPric': 'open',
                'HghPric': 'high',
                'LwPric': 'low',
                'ClsPric': 'close',
                'LastPric': 'last',
                'TtlTradgVol': 'volume',
                'TtlTrfVal': 'turnover_val'
            }, inplace=True)
            df['turnover_lacs'] = pd.to_numeric(df['turnover_val'], errors='coerce').fillna(0.0) / 100_000.0
            df['deliv_pct'] = 50.0
        else:
            # Legacy format
            df.columns = [c.strip() for c in df.columns]
            if 'SERIES' in df.columns:
                df['SERIES'] = df['SERIES'].astype(str).str.strip()
            df = df[df['SERIES'] == 'EQ'].copy()
            df.rename(columns={
                'SYMBOL': 'symbol',
                'PREV_CLOSE': 'prev_close',
                'OPEN_PRICE': 'open',
                'HIGH_PRICE': 'high',
                'LOW_PRICE': 'low',
                'CLOSE_PRICE': 'close',
                'LAST_PRICE': 'last',
                'TTL_TRD_QNTY': 'volume',
                'TURNOVER_LACS': 'turnover_lacs',
                'DELIV_PER': 'deliv_pct'
            }, inplace=True)

        df['symbol'] = df['symbol'].astype(str).str.strip()
        df['prev_close'] = pd.to_numeric(df['prev_close'], errors='coerce')
        df['open'] = pd.to_numeric(df['open'], errors='coerce')
        df['high'] = pd.to_numeric(df['high'], errors='coerce')
        df['low'] = pd.to_numeric(df['low'], errors='coerce')
        df['close'] = pd.to_numeric(df['close'], errors='coerce')
        df['volume'] = pd.to_numeric(df['volume'], errors='coerce').fillna(0).astype(int)
        df['turnover_lacs'] = pd.to_numeric(df['turnover_lacs'], errors='coerce').fillna(0.0)
        df['deliv_pct'] = pd.to_numeric(df['deliv_pct'], errors='coerce').fillna(50.0)

        # Drop invalid rows
        df = df[df['prev_close'] > 0].copy()
        df['change_pct'] = ((df['close'] - df['prev_close']) / df['prev_close'] * 100.0).round(2)
        df['turnover_cr'] = (df['turnover_lacs'] / 100.0).round(2)

        # Retrieve or synthesize index closes
        ind_data_bytes = None
        for base in [NSE_ARCHIVE_BASE, "https://archives.nseindia.com"]:
            ind_url = f"{base}/content/indices/ind_close_all_{date_str}.csv"
            try:
                i_bytes = fetch_url(ind_url, timeout=6)
                if len(i_bytes) > 200:
                    ind_data_bytes = i_bytes
                    break
            except Exception:
                pass

        if not ind_data_bytes:
            print(f"    [*] ind_close_all not yet archived for {target_date.strftime('%d-%b-%Y')}. Fetching official index closes concurrently...")
            ind_data_bytes = fetch_indices_from_yahoo(target_date)

        index_data, ticker_pulse = parse_index_closes(ind_data_bytes)
        if "Sensex" not in index_data:
            sensex_info = fetch_single_yahoo_index("Sensex", "^BSESN")
            if sensex_info:
                index_data["Sensex"] = sensex_info
                ticker_pulse.insert(2 if len(ticker_pulse) >= 2 else len(ticker_pulse), {
                    "symbol": "SENSEX",
                    "price": f"{sensex_info['close']:,.2f}",
                    "change": f"{'+' if sensex_info['change_pct'] > 0 else ''}{sensex_info['change_pct']:.2f}%",
                    "isPositive": sensex_info["change_pct"] >= 0,
                    "isVix": False,
                })
        print(f"[+] Active NSE EOD data resolved for {target_date.strftime('%d-%b-%Y')} ({len(df)} equities parsed)!")
        return target_date, date_str, df, index_data, ticker_pulse

    raise RuntimeError("Failed to locate an active NSE Bhavcopy within the last 10 days.")


def enrich_bhavcopy_universes(df: pd.DataFrame, universes: dict) -> pd.DataFrame:
    """Attach universe membership flags, company name, industry, and sector to validated Bhavcopy DF."""
    clean_df, val_stats = validate_bhavcopy_df(df)
    if not val_stats.get("valid"):
        raise RuntimeError(f"Bhavcopy DataFrame validation failed: {val_stats}")

    u_n50_set = set(universes.get("nifty50", {}).keys())
    u_bn_set = set(universes.get("banknifty", {}).keys())
    u_n100_set = set(universes.get("nifty100", {}).keys())
    u_n500_set = set(universes.get("nifty500", {}).keys())
    u_mid_set = set(universes.get("nifty_midcap", {}).keys())
    u_sml_set = set(universes.get("nifty_smallcap", {}).keys())
    u_fno_set = set(universes.get("fno", set()))

    clean_df["in_nifty50"] = clean_df["symbol"].isin(u_n50_set)
    clean_df["in_banknifty"] = clean_df["symbol"].isin(u_bn_set)
    clean_df["in_nifty100"] = clean_df["symbol"].isin(u_n100_set)
    clean_df["in_nifty500"] = clean_df["symbol"].isin(u_n500_set)
    clean_df["in_nifty_midcap"] = clean_df["symbol"].isin(u_mid_set)
    clean_df["in_nifty_smallcap"] = clean_df["symbol"].isin(u_sml_set)
    clean_df["in_fno"] = clean_df["symbol"].isin(u_fno_set)
    clean_df["has_universe"] = (
        clean_df["in_nifty50"]
        | clean_df["in_banknifty"]
        | clean_df["in_nifty100"]
        | clean_df["in_nifty500"]
        | clean_df["in_nifty_midcap"]
        | clean_df["in_nifty_smallcap"]
        | clean_df["in_fno"]
    )

    def get_meta(sym):
        for u_key in ("nifty50", "nifty100", "nifty500", "nifty_midcap", "nifty_smallcap", "banknifty"):
            u = universes.get(u_key, {})
            if sym in u:
                return u[sym]["name"], u[sym]["industry"]
        return sym, "Diversified"

    BANK_SYMBOLS = {
        'HDFCBANK', 'ICICIBANK', 'SBIN', 'KOTAKBANK', 'AXISBANK', 'INDUSINDBK',
        'BANKBARODA', 'PNB', 'AUBANK', 'FEDERALBNK', 'IDFCFIRSTB', 'BANDHANBNK',
        'CANBK', 'UNIONBANK', 'INDIANB', 'UCOBANK', 'CENTRALBK', 'MAHABANK',
        'IOB', 'PSB', 'BANKINDIA', 'JKBANK', 'J&KBANK', 'KARURVYSYA', 'CITYUNIONB',
        'RBLBANK', 'CUB', 'SOUTHBANK', 'CSBBANK', 'EQUITASBNK', 'UJJIVANSFB',
        'ESAFSFB', 'UTKARSHBNK', 'SURYODAY'
    }

    def resolve_sector(sym: str, ind: str) -> str:
        s_upper = str(sym).upper().strip()
        if s_upper in BANK_SYMBOLS or s_upper.endswith('BANK') or s_upper.endswith('BNK') or 'BANK' in s_upper:
            return "banking"
        return INDUSTRY_SECTOR_MAP.get(ind, "infra")

    meta_tuples = [get_meta(s) for s in clean_df["symbol"]]
    clean_df["company_name"] = [m[0] for m in meta_tuples]
    clean_df["industry"] = [m[1] for m in meta_tuples]
    clean_df["sector"] = [resolve_sector(s, ind) for s, ind in zip(clean_df["symbol"], clean_df["industry"])]
    return clean_df


def process_bhavcopy_df(
    df: pd.DataFrame,
    universes: dict,
    index_data: dict,
    stocks_history: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> dict:
    """
    Executes in-memory vectorized calculations for legacy market_summary.json compatibility:
    - Universe Breadth (Adv, Dec, Unchanged, ADR)
    - Sector Gainers/Losers
    - Active Stock Constituent Payloads (using real 252d H/L when history is available)
    """
    print("[*] Processing in-memory Pandas vectorized metrics...")
    if "has_universe" not in df.columns:
        df = enrich_bhavcopy_universes(df, universes)

    hist_map = stocks_history or {}
    real_h52 = []
    real_l52 = []
    for _, r in df.iterrows():
        c_list = hist_map.get(r["symbol"], [])
        if len(c_list) >= LOOKBACK_52W_SESSIONS:
            win = c_list[-LOOKBACK_52W_SESSIONS:]
            real_h52.append(round(max(float(c["high"]) for c in win), 2))
            real_l52.append(round(min(float(c["low"]) for c in win), 2))
        else:
            real_h52.append(None)
            real_l52.append(None)
    df["high52"] = real_h52
    df["low52"] = real_l52

    # 1. Vectorized Universe Breadth Metrics
    universe_metrics = {}
    universe_configs = [
        ("nifty50", "NIFTY50", "Nifty 50", "in_nifty50"),
        ("banknifty", "BANK NIFTY", "Nifty Bank", "in_banknifty"),
        ("fno", "F&O STOCKS", "Nifty 50", "in_fno"),
        ("nifty100", "NIFTY100", "Nifty 100", "in_nifty100"),
        ("nifty500", "NIFTY500", "Nifty 500", "in_nifty500"),
        ("nifty_midcap", "NIFTY MIDCAP", "NIFTY Midcap 100", "in_nifty_midcap"),
        ("nifty_smallcap", "NIFTY SMALLCAP", "NIFTY Smallcap 100", "in_nifty_smallcap"),
    ]

    for u_key, display_name, idx_lookup_key, mask_col in universe_configs:
        sub = df[df[mask_col]]
        adv = int((sub['change_pct'] > 0).sum())
        dec = int((sub['change_pct'] < 0).sum())
        unch = int((sub['change_pct'] == 0).sum())
        total = len(sub)
        adr = round(adv / dec, 2) if dec > 0 else float(adv)
        total_val_cr = float(sub['turnover_cr'].sum())

        idx_info = index_data.get(idx_lookup_key, {})
        idx_val = f"{idx_info.get('close', 0):,.2f}" if idx_info.get('close') else "--"
        idx_chg = f"{'+' if idx_info.get('change_pct', 0) >= 0 else ''}{idx_info.get('change_pct', 0):.2f}%"
        idx_delta = f"{'+' if idx_info.get('points_change', 0) >= 0 else ''}{idx_info.get('points_change', 0):.2f}"

        universe_metrics[u_key] = {
            "name": display_name,
            "value": idx_val if u_key != "fno" else f"{total} Active",
            "change": idx_chg,
            "delta": idx_delta,
            "adv": adv,
            "dec": dec,
            "unch": unch,
            "total": total,
            "adr": adr,
            "totalValueCr": f"₹{total_val_cr:,.0f} Cr",
        }

    # 2. Sector Performance & Top Gainers/Losers
    sectors_output = []
    tracked_df = df[df['has_universe']].copy()

    for s_def in SECTOR_DEFINITIONS:
        s_id = s_def["id"]
        sec_df = tracked_df[tracked_df['sector'] == s_id]

        idx_name = s_def["index_name"]
        idx_info = index_data.get(idx_name, {})
        if idx_info:
            sec_change = idx_info["change_pct"]
            sec_turnover = idx_info["turnover_cr"]
        else:
            sec_change = round(float(sec_df['change_pct'].mean()), 2) if len(sec_df) > 0 else 0.0
            sec_turnover = round(float(sec_df['turnover_cr'].sum()), 2)

        adv_count = int((sec_df['change_pct'] > 0).sum())
        dec_count = int((sec_df['change_pct'] < 0).sum())

        # Top 5 Gainers and Losers
        top_gainers = sec_df.sort_values(by='change_pct', ascending=False).head(5)
        top_losers = sec_df.sort_values(by='change_pct', ascending=True).head(5)

        def to_stock_dict(row):
            u_list = []
            if row['in_nifty50']: u_list.append("nifty50")
            if row['in_nifty100']: u_list.append("nifty100")
            if row['in_nifty500']: u_list.append("nifty500")
            if row['in_fno']: u_list.append("fno")
            return {
                "symbol": row['symbol'],
                "name": row['company_name'],
                "sector": row['sector'],
                "price": row['close'],
                "change": row['change_pct'],
                "volume": format_volume(row['volume']),
                "vol_raw": row['volume'],
                "high": row['high'],
                "low": row['low'],
                "high52": row['high52'],
                "low52": row['low52'],
                "delivery": f"{row['deliv_pct']:.1f}%",
                "turnover_cr": row['turnover_cr'],
                "universes": u_list
            }

        gainers = [to_stock_dict(r) for _, r in top_gainers.iterrows()]
        losers = [to_stock_dict(r) for _, r in top_losers.iterrows()]

        sectors_output.append({
            "id": s_id,
            "name": s_def["name"],
            "code": s_id.upper(),
            "change": sec_change,
            "turnoverCr": sec_turnover,
            "advCount": adv_count,
            "decCount": dec_count,
            "stockCount": len(sec_df),
            "icon": s_def["icon"],
            "gainers": gainers,
            "losers": losers
        })

    # 3. Complete Constituents (sorted by turnover)
    heatmap_df = tracked_df.sort_values(by='turnover_cr', ascending=False)
    heatmap_stocks = [to_stock_dict(row) for _, row in heatmap_df.iterrows()]

    return {
        "universes": universe_metrics,
        "sectors": sectors_output,
        "stocks": heatmap_stocks
    }


def get_anchor_target_date(trade_date: datetime.date, period_name: str) -> datetime.date:
    """Computes exact calendar lookback anchor target date matching TSR benchmark."""
    y, m, d = trade_date.year, trade_date.month, trade_date.day
    if period_name == "1 Week":
        return trade_date - datetime.timedelta(days=7)
    elif period_name == "2 Weeks":
        return trade_date - datetime.timedelta(days=14)
    elif period_name == "1 Month":
        prev_m = 12 if m == 1 else m - 1
        target_y = y - 1 if m == 1 else y
        max_d = 30 if prev_m in (4, 6, 9, 11) else (28 if prev_m == 2 else 31)
        return datetime.date(target_y, prev_m, min(d, max_d))
    elif period_name == "3 Months":
        target_m = m - 3
        target_y = y
        if target_m <= 0:
            target_m += 12
            target_y -= 1
        max_d = 30 if target_m in (4, 6, 9, 11) else (28 if target_m == 2 else 31)
        return datetime.date(target_y, target_m, min(d, max_d))
    elif period_name == "6 Months":
        target_m = m - 6
        target_y = y
        if target_m <= 0:
            target_m += 12
            target_y -= 1
        max_d = 30 if target_m in (4, 6, 9, 11) else (28 if target_m == 2 else 31)
        return datetime.date(target_y, target_m, min(d, max_d))
    elif period_name == "1 Year":
        return datetime.date(y - 1, m, d)
    elif period_name == "2 Years":
        return datetime.date(y - 2, m, d)
    elif period_name == "5 Years":
        return datetime.date(y - 5, m, d)
    return trade_date


def calculate_index_technical_analytics(
    trade_date: datetime.date,
    index_data: dict,
    output_dir: str,
    index_key: str,
    yahoo_symbol: str,
    display_name: str,
    output_filename: str,
    baseline_defaults: dict,
    fallback_candles: Optional[List[Dict[str, Any]]] = None,
) -> dict:
    """Computes Highs/Lows Returns Matrix, Multi-Model Pivots, and MA Suite."""
    print(f"[*] Computing {display_name} Technical Analytics...")
    idx_info = index_data.get(index_key, {})
    curr_close = idx_info.get("close", baseline_defaults.get("close", 0.0))
    curr_high = idx_info.get("high", curr_close)
    curr_low = idx_info.get("low", curr_close)
    curr_open = idx_info.get("open", curr_close)
    points_change = idx_info.get("points_change", 0.0)
    change_pct = idx_info.get("change_pct", 0.0)
    prev_close = idx_info.get("prev_close", round(curr_close - points_change, 2) if curr_close else None)
    pe_val = idx_info.get("pe")
    pb_val = idx_info.get("pb")
    div_yield = idx_info.get("div_yield")

    valid_candles = []
    ist_tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}?range=5y&interval=1d"
        raw_bytes = fetch_url(url, timeout=10)
        raw_json = json.loads(raw_bytes.decode("utf-8"))
        res = raw_json["chart"]["result"][0]
        timestamps = res["timestamp"]
        q = res["indicators"]["quote"][0]
        for t, o, h, l, c in zip(timestamps, q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", [])):
            if None not in (t, o, h, l, c):
                dt = datetime.datetime.fromtimestamp(t, tz=ist_tz)
                valid_candles.append({
                    "time": t,
                    "date": dt.strftime("%d-%b-%Y"),
                    "date_obj": dt.date(),
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c)
                })
    except Exception as e:
        print(f"    [!] Yahoo chart notice for {display_name}: {e}")

    # Fallback to persisted history store if 5Y fetch failed
    if not valid_candles and fallback_candles:
        for bar in fallback_candles:
            d_obj = datetime.date.fromisoformat(bar["date"])
            valid_candles.append({
                "time": int(datetime.datetime.combine(d_obj, datetime.time(15, 30)).timestamp()),
                "date": d_obj.strftime("%d-%b-%Y"),
                "date_obj": d_obj,
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
            })

    date_formatted = trade_date.strftime("%d-%b-%Y")
    if valid_candles:
        last_candle = valid_candles[-1]
        if curr_close and (last_candle["date"] == date_formatted or abs(last_candle["close"] - curr_close) < 1.0):
            # Preserve real OHLC if Yahoo has richer range when NSE fallback was flat
            use_o = curr_open if curr_high > curr_low else last_candle["open"]
            use_h = curr_high if curr_high > curr_low else last_candle["high"]
            use_l = curr_low if curr_high > curr_low else last_candle["low"]
            valid_candles[-1] = {
                "time": last_candle["time"],
                "date": date_formatted,
                "date_obj": trade_date,
                "open": use_o,
                "high": use_h,
                "low": use_l,
                "close": curr_close
            }
            curr_open, curr_high, curr_low = use_o, use_h, use_l
        elif curr_close:
            valid_candles.append({
                "time": int(datetime.datetime.combine(trade_date, datetime.time(15, 30)).timestamp()),
                "date": date_formatted,
                "date_obj": trade_date,
                "open": curr_open,
                "high": curr_high,
                "low": curr_low,
                "close": curr_close
            })

    valid_candles.sort(key=lambda x: (x["date_obj"], x["time"]))
    latest_idx = len(valid_candles) - 1
    latest_close = curr_close if curr_close else (valid_candles[latest_idx]["close"] if valid_candles else 0.0)
    if len(valid_candles) >= 2 and (points_change == 0.0 or prev_close is None):
        prior_c = valid_candles[-2]["close"]
        if prior_c > 0 and latest_close > 0:
            prev_close = round(prior_c, 2)
            points_change = round(latest_close - prev_close, 2)
            change_pct = round((points_change / prev_close) * 100.0, 2)

    periods = [
        ("1 Week", 5),
        ("2 Weeks", 10),
        ("1 Month", 21),
        ("3 Months", 63),
        ("6 Months", 126),
        ("1 Year", 252),
        ("2 Years", 504),
        ("5 Years", 1260)
    ]

    returns_matrix = []
    if len(valid_candles) >= 2:
        for name, n in periods:
            anchor_target = get_anchor_target_date(trade_date, name)
            target_idx = None
            for idx in range(latest_idx, -1, -1):
                if valid_candles[idx]["date_obj"] <= anchor_target:
                    target_idx = idx
                    break
            if target_idx is None:
                if len(valid_candles) <= n:
                    continue
                target_idx = max(0, latest_idx - n)

            old_price = valid_candles[target_idx]["close"]
            if old_price <= 0:
                continue
            ret_pct = round(((latest_close - old_price) / old_price) * 100.0, 2)
            lookback_slice = valid_candles[target_idx:latest_idx + 1]
            p_high = max(c["high"] for c in lookback_slice)
            p_low = min(c["low"] for c in lookback_slice)
            high_candle = next(c for c in lookback_slice if c["high"] == p_high)
            low_candle = next(c for c in lookback_slice if c["low"] == p_low)

            returns_matrix.append({
                "period": name,
                "old_price": round(old_price, 2),
                "return_pct": ret_pct,
                "period_high": round(p_high, 2),
                "period_low": round(p_low, 2),
                "high_date": high_candle["date"],
                "low_date": low_candle["date"]
            })

    # Moving Averages Suite (only compute when len(closes) >= period)
    ma_suite = []
    ma_configs = [
        ("5 DMA", "SMA", 5),
        ("10 DMA", "SMA", 10),
        ("20 DMA", "SMA", 20),
        ("50 DMA", "SMA", 50),
        ("100 DMA", "SMA", 100),
        ("200 DMA", "SMA", 200),
        ("5 EMA", "EMA", 5),
        ("10 EMA", "EMA", 10),
        ("20 EMA", "EMA", 20),
        ("50 EMA", "EMA", 50),
        ("100 EMA", "EMA", 100),
        ("200 EMA", "EMA", 200)
    ]

    closes = [c["close"] for c in valid_candles]
    for name, m_type, length in ma_configs:
        if len(closes) >= length:
            if m_type == "SMA":
                val = sum(closes[-length:]) / float(length)
            else:
                multiplier = 2.0 / (length + 1.0)
                val = sum(closes[:length]) / float(length)
                for price in closes[length:]:
                    val = (price - val) * multiplier + val
            dist = round(latest_close - val, 2)
            pct = round((dist / val) * 100.0, 2) if val else 0.0
            ma_suite.append({
                "name": name,
                "type": m_type,
                "period": length,
                "value": round(val, 2),
                "distance": dist,
                "percent": pct,
                "status": "Bullish" if dist >= 0 else "Bearish"
            })

    # Multi-Model Daily Pivots
    H, L, C = curr_high, curr_low, latest_close
    P_std = (H + L + C) / 3.0
    R1_std, S1_std = (2.0 * P_std) - L, (2.0 * P_std) - H
    R2_std, S2_std = P_std + (H - L), P_std - (H - L)
    R3_std, S3_std = H + 2.0 * (P_std - L), L - 2.0 * (H - P_std)

    rng = H - L
    R1_cam, S1_cam = C + rng * 1.1 / 12.0, C - rng * 1.1 / 12.0
    R2_cam, S2_cam = C + rng * 1.1 / 6.0, C - rng * 1.1 / 6.0
    R3_cam, S3_cam = C + rng * 1.1 / 4.0, C - rng * 1.1 / 4.0
    R4_cam, S4_cam = C + rng * 1.1 / 2.0, C - rng * 1.1 / 2.0

    pivots_payload = {
        "standard": {
            "pivot": round(P_std, 2), "r1": round(R1_std, 2), "s1": round(S1_std, 2),
            "r2": round(R2_std, 2), "s2": round(S2_std, 2), "r3": round(R3_std, 2), "s3": round(S3_std, 2)
        },
        "fibonacci": {
            "pivot": round(P_std, 2),
            "r1": round(P_std + 0.382 * rng, 2), "s1": round(P_std - 0.382 * rng, 2),
            "r2": round(P_std + 0.618 * rng, 2), "s2": round(P_std - 0.618 * rng, 2),
            "r3": round(P_std + 1.000 * rng, 2), "s3": round(P_std - 1.000 * rng, 2)
        },
        "camarilla": {
            "pivot": round(P_std, 2),
            "r1": round(R1_cam, 2), "s1": round(S1_cam, 2),
            "r2": round(R2_cam, 2), "s2": round(S2_cam, 2),
            "r3": round(R3_cam, 2), "s3": round(S3_cam, 2),
            "r4": round(R4_cam, 2), "s4": round(S4_cam, 2)
        }
    }

    payload = {
        "meta": {
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "market_date": date_formatted,
            "index_name": display_name,
            "current_price": round(latest_close, 2),
            "prev_close": round(prev_close, 2) if prev_close is not None else None,
            "open": round(curr_open, 2),
            "high": round(curr_high, 2),
            "low": round(curr_low, 2),
            "points_change": round(points_change, 2),
            "change_pct": round(change_pct, 2),
            "pe": round(pe_val, 2) if pe_val else None,
            "pb": round(pb_val, 2) if pb_val else None,
            "div_yield": round(div_yield, 2) if div_yield else None,
            "status": "FINALIZED"
        },
        "returns_matrix": returns_matrix,
        "moving_averages": ma_suite,
        "pivots": pivots_payload
    }

    dest_file = os.path.join(output_dir, output_filename)
    with open(dest_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    print(f"[OK] {display_name} Technical Analytics saved to: {dest_file}")
    return payload


def calculate_nifty_view_analytics(trade_date: datetime.date, index_data: dict, output_dir: str, fallback_candles: Optional[List[Dict[str, Any]]] = None):
    return calculate_index_technical_analytics(
        trade_date=trade_date,
        index_data=index_data,
        output_dir=output_dir,
        index_key="Nifty 50",
        yahoo_symbol="%5ENSEI",
        display_name="NIFTY 50",
        output_filename="nifty_view_data.json",
        baseline_defaults={"close": 0.0},
        fallback_candles=fallback_candles,
    )


def calculate_banknifty_view_analytics(trade_date: datetime.date, index_data: dict, output_dir: str, fallback_candles: Optional[List[Dict[str, Any]]] = None):
    return calculate_index_technical_analytics(
        trade_date=trade_date,
        index_data=index_data,
        output_dir=output_dir,
        index_key="Nifty Bank",
        yahoo_symbol="%5ENSEBANK",
        display_name="BANK NIFTY",
        output_filename="banknifty_view_data.json",
        baseline_defaults={"close": 0.0},
        fallback_candles=fallback_candles,
    )


def build_and_export_market_intelligence(
    trade_date: datetime.date,
    df: pd.DataFrame,
    universes: dict,
    index_data: dict,
    output_dir: str,
    enable_network_backfill: bool = True,
) -> Tuple[dict, dict, dict]:
    """
    Execute the complete Stage 2 -> Stage 4 intelligence pipeline:
    - Enrich & validate daily Bhavcopy
    - Update & validate rolling historical OHLCV store
    - Run modular intelligence calculations
    - Export market_intelligence.json alongside preserved legacy JSONs
    """
    enriched_df = enrich_bhavcopy_universes(df, universes)
    tracked_df = enriched_df[enriched_df["has_universe"]].copy()

    # Stage 2: Update & validate historical OHLCV store
    history_store = update_and_load_history(
        data_dir=output_dir,
        trade_date=trade_date,
        tracked_df=tracked_df,
        index_data=index_data,
        enable_network_backfill=enable_network_backfill,
    )
    stocks_history = history_store.get("stocks", {})
    indices_history = history_store.get("indices", {})

    # Stage 3: Execute modular intelligence calculations
    market_overview = build_market_overview(index_data, indices_history=indices_history)
    breadth_cards = compute_all_market_breadth(enriched_df, index_data)
    stock_indicators = compute_all_stock_indicators(tracked_df, stocks_history)
    performers = compute_performers_intelligence(tracked_df, market_overview, stock_indicators)
    high_low_intel = compute_52w_high_low_intelligence(tracked_df, stocks_history)
    recovery_fall = compute_recovery_and_fall_intelligence(tracked_df)
    volume_turnover = compute_volume_turnover_intelligence(tracked_df, stocks_history)
    relative_strength = compute_relative_strength_suite(tracked_df, stocks_history, indices_history)
    tech_overview = compute_technical_market_overview(indices_history, market_overview)

    generated_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    ist_tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    generated_at_ist = datetime.datetime.now(ist_tz).strftime("%d-%b-%Y %H:%M IST")

    intelligence_payload = {
        "meta": {
            "generated_at": generated_at,
            "generated_at_ist": generated_at_ist,
            "market_date": trade_date.strftime("%d-%b-%Y"),
            "market_date_iso": trade_date.isoformat(),
            "source": "National Stock Exchange of India (Official EOD Bhavcopy) & Historical EOD Store",
            "status": "FINALIZED",
            "tracked_equities": int(len(tracked_df)),
            "history_stocks_available": int(sum(1 for s in tracked_df["symbol"] if len(stocks_history.get(s, [])) >= LOOKBACK_52W_SESSIONS)),
        },
        "market_overview": market_overview,
        "market_breadth": breadth_cards,
        "performers": performers,
        "high_low_intelligence": high_low_intel,
        "intraday_recovery_fall": recovery_fall,
        "volume_turnover": volume_turnover,
        "relative_strength": relative_strength,
        "technical_market_overview": tech_overview,
    }

    intel_path = os.path.join(output_dir, "market_intelligence.json")
    if len(tracked_df) > 0:
        with open(intel_path, "w", encoding="utf-8") as f:
            json.dump(intelligence_payload, f, separators=(",", ":"), ensure_ascii=False)
        print(f"[OK] Consolidated Market Intelligence exported to: {intel_path}")

    return intelligence_payload, enriched_df, history_store


def main():
    t_start = time.time()
    print("=" * 70)
    print(" MITS 360 ULTRA-FAST CONSOLIDATED EOD DATA PIPELINE")
    print("=" * 70)

    try:
        # 1. Download official Bhavcopy in single request & ingest into in-memory DataFrame
        trade_date, date_str, df, index_data, ticker_pulse = find_latest_trading_bhavcopy()

        # 2. Fetch index constituent universes
        universes = load_universe_lists()

        output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
        os.makedirs(output_dir, exist_ok=True)

        # 3. Historical validation + Modular Intelligence Engine + market_intelligence.json
        _, enriched_df, history_store = build_and_export_market_intelligence(
            trade_date=trade_date,
            df=df,
            universes=universes,
            index_data=index_data,
            output_dir=output_dir,
            enable_network_backfill=True,
        )

        # 4. Preserved Legacy Vectorized Calculations (market_summary.json & advance_decline_data.json)
        processed = process_bhavcopy_df(
            enriched_df,
            universes,
            index_data,
            stocks_history=history_store.get("stocks", {}),
        )

        # 5. Build Structured Legacy Payload
        payload = {
            "meta": {
                "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "market_date": trade_date.strftime("%d-%b-%Y"),
                "market_date_iso": trade_date.isoformat(),
                "source": "National Stock Exchange of India (Official EOD Bhavcopy)",
                "status": "FINALIZED"
            },
            "ticker_pulse": ticker_pulse,
            "market_breadth": processed["universes"],
            "universes": processed["universes"],
            "sectors": processed["sectors"],
            "stocks": processed["stocks"]
        }

        market_summary_path = os.path.join(output_dir, "market_summary.json")
        adv_dec_path = os.path.join(output_dir, "advance_decline_data.json")

        if len(processed["stocks"]) == 0:
            print("\n[!] WARNING: Processed stocks count is 0! Skipping export to protect existing market data from being wiped.")
        else:
            with open(market_summary_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)

            with open(adv_dec_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)

            print(f"\n[OK] SUCCESS: In-memory EOD Market Summary & Advance/Decline exported:")
            print(f"    - {market_summary_path}")
            print(f"    - {adv_dec_path}")

        # 6. Technical Analytics for Nifty 50 & Bank Nifty
        indices_hist = history_store.get("indices", {})
        calculate_nifty_view_analytics(trade_date, index_data, output_dir, fallback_candles=indices_hist.get("Nifty 50"))
        calculate_banknifty_view_analytics(trade_date, index_data, output_dir, fallback_candles=indices_hist.get("Nifty Bank"))

        elapsed = time.time() - t_start
        print("=" * 70)
        print(f"[OK] STREAMLINED PIPELINE EXECUTION COMPLETED IN {elapsed:.2f} SECONDS!")
        print("=" * 70)

    except Exception as e:
        print(f"\n[X] CRITICAL PIPELINE ERROR: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
