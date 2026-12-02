"""
MITS 360 Market Intelligence - Market Breadth (Advance / Decline) Engine

Computes constituent-based Advance / Decline / Unchanged metrics across:
1. Nifty 50
2. Bank Nifty
3. Nifty 100
4. Nifty 500
5. Nifty Midcap
6. Nifty Smallcap
(Plus preserves F&O Stocks for backwards compatibility.)
"""

from typing import Dict, Any, List
import pandas as pd

from scripts.config import BREADTH_UNIVERSE_SPECS


def calculate_universe_breadth_card(
    sub_df: pd.DataFrame,
    key: str,
    display_name: str,
    index_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Calculate Advance/Decline breadth metrics from actual EOD constituent rows."""
    if sub_df is None or sub_df.empty:
        return {
            "id": key,
            "name": display_name,
            "total": 0,
            "adv": 0,
            "dec": 0,
            "unch": 0,
            "adr": 0.0,
            "adv_pct": 0.0,
            "dec_pct": 0.0,
            "unch_pct": 0.0,
            "total_turnover_cr": 0.0,
            "totalValueCr": "₹0 Cr",
            "index_close": index_info.get("close") if index_info else None,
            "index_change_pct": index_info.get("change_pct") if index_info else None,
            "available": False,
        }

    adv = int((sub_df["change_pct"] > 0).sum())
    dec = int((sub_df["change_pct"] < 0).sum())
    unch = int((sub_df["change_pct"] == 0).sum())
    total = int(len(sub_df))

    adr = round(adv / dec, 2) if dec > 0 else float(adv)
    adv_pct = round((adv / total) * 100.0, 2) if total > 0 else 0.0
    dec_pct = round((dec / total) * 100.0, 2) if total > 0 else 0.0
    unch_pct = round(max(0.0, 100.0 - adv_pct - dec_pct), 2) if total > 0 else 0.0
    total_val_cr = round(float(sub_df["turnover_cr"].sum()), 2)

    return {
        "id": key,
        "name": display_name,
        "total": total,
        "adv": adv,
        "dec": dec,
        "unch": unch,
        "adr": adr,
        "adv_pct": adv_pct,
        "dec_pct": dec_pct,
        "unch_pct": unch_pct,
        "total_turnover_cr": total_val_cr,
        "totalValueCr": f"₹{total_val_cr:,.0f} Cr",
        "index_close": round(float(index_info["close"]), 2) if index_info and index_info.get("close") is not None else None,
        "index_change_pct": round(float(index_info["change_pct"]), 2) if index_info and index_info.get("change_pct") is not None else None,
        "available": True,
    }


def compute_all_market_breadth(
    df: pd.DataFrame,
    index_data: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Compute ordered Market Breadth summary cards for the 6 core NSE universes."""
    cards: List[Dict[str, Any]] = []
    for key, display_name, idx_lookup, mask_col in BREADTH_UNIVERSE_SPECS:
        if mask_col in df.columns:
            sub = df[df[mask_col]]
        else:
            sub = df.iloc[0:0]
        idx_info = index_data.get(idx_lookup, {})
        cards.append(calculate_universe_breadth_card(sub, key, display_name, idx_info))
    return cards
