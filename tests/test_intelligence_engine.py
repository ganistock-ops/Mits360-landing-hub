"""
MITS 360 Market Intelligence - Independent Reference Unit Tests

Verifies all technical indicators, breadth calculations, 252-session high/low
intelligence, intraday recovery/fall, volume/turnover analytics, relative
strength, and beta against independently calculated reference values.
"""

import datetime
import json
import math
import os
import tempfile
import unittest
import pandas as pd

from eod_pipeline import (
    build_and_export_market_intelligence,
    process_bhavcopy_df,
    calculate_nifty_view_analytics,
)
from scripts.history_store import save_history_store

from scripts.indicators import (
    compute_daily_change_pct,
    compute_sma,
    compute_ema,
    compute_wilder_rsi,
    compute_macd,
    compute_atr,
    compute_bollinger_bands,
    compute_ma_distance_pct,
    compute_relative_volume,
    compute_all_indicators,
)
from scripts.breadth import compute_all_market_breadth
from scripts.intelligence import (
    build_market_overview,
    compute_performers_intelligence,
    compute_52w_high_low_intelligence,
    compute_recovery_and_fall_intelligence,
    compute_volume_turnover_intelligence,
)
from scripts.relative_strength import (
    compute_beta_vs_benchmark,
    compute_relative_strength_suite,
    compute_technical_market_overview,
)
from scripts.validation import validate_bhavcopy_df, validate_candle_series


def _make_candles(closes, highs=None, lows=None, opens=None, volumes=None, start_date="2025-01-01"):
    base = datetime.date.fromisoformat(start_date)
    out = []
    cur = base
    for i, c in enumerate(closes):
        while cur.weekday() >= 5:
            cur += datetime.timedelta(days=1)
        o = opens[i] if opens else c
        h = highs[i] if highs else max(o, c) + 2.0
        l = lows[i] if lows else min(o, c) - 2.0
        v = volumes[i] if volumes else 100000 + i * 100
        out.append({
            "date": cur.isoformat(),
            "open": float(o),
            "high": float(h),
            "low": float(l),
            "close": float(c),
            "volume": int(v),
        })
        cur += datetime.timedelta(days=1)
    return out


class TestTechnicalIndicators(unittest.TestCase):
    def test_daily_change_and_ma_distance(self):
        self.assertEqual(compute_daily_change_pct(105.0, 100.0), 5.0)
        self.assertEqual(compute_daily_change_pct(95.0, 100.0), -5.0)
        self.assertIsNone(compute_daily_change_pct(100.0, 0.0))
        self.assertEqual(compute_ma_distance_pct(110.0, 100.0), 10.0)
        self.assertIsNone(compute_ma_distance_pct(110.0, None))

    def test_sma_and_insufficient_history(self):
        closes = [float(i) for i in range(1, 21)]  # 1..20 -> mean = 10.5
        self.assertEqual(compute_sma(closes, 20), 10.5)
        self.assertIsNone(compute_sma(closes[:-1], 20))
        self.assertIsNone(compute_sma(closes, 50))

    def test_ema_reference(self):
        # 5-period EMA on [10, 11, 12, 13, 14, 15]
        # Seed SMA(5) = 12.0; k = 2/(5+1) = 1/3
        # EMA_5 = (15 - 12)*(1/3) + 12 = 13.0
        self.assertEqual(compute_ema([10, 11, 12, 13, 14, 15], 5), 13.0)
        self.assertIsNone(compute_ema([10, 11, 12, 13], 5))

    def test_wilder_rsi_textbook_reference(self):
        # Classic J. Welles Wilder 1978 RSI(14) textbook sample (StockCharts reference series)
        closes = [
            44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08,
            45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64,
        ]
        # Expected RSI(14) at index 14 (first 15 closes) = 70.46 (StockCharts Wilder RSI reference)
        rsi_first = compute_wilder_rsi(closes[:15], 14)
        self.assertAlmostEqual(rsi_first, 70.46, places=2)
        # Expected RSI(14) at end of series (20 closes) = 51.78
        # Verify manual calculation independently:
        deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
        ag = sum(max(d, 0.0) for d in deltas[:14]) / 14.0
        al = sum(max(-d, 0.0) for d in deltas[:14]) / 14.0
        for d in deltas[14:]:
            ag = (ag * 13 + max(d, 0.0)) / 14.0
            al = (al * 13 + max(-d, 0.0)) / 14.0
        expected_rsi = round(100.0 - 100.0 / (1.0 + ag / al), 2)
        self.assertEqual(compute_wilder_rsi(closes, 14), expected_rsi)
        # Insufficient data must return None
        self.assertIsNone(compute_wilder_rsi(closes[:14], 14))

    def test_macd_reference_and_warmup(self):
        # Accelerating uptrend -> EMA(12) pulls away from EMA(26), so MACD > Signal (Bullish)
        closes_up = [100.0 + 0.04 * (i ** 2) for i in range(50)]
        macd_up = compute_macd(closes_up, 12, 26, 9)
        self.assertIsNotNone(macd_up)
        self.assertGreater(macd_up["macd"], macd_up["signal"])
        self.assertGreater(macd_up["histogram"], 0.0)
        self.assertEqual(macd_up["direction"], "Bullish")

        # Accelerating downtrend -> MACD < Signal (Bearish)
        closes_dn = [500.0 - 0.04 * (i ** 2) for i in range(50)]
        macd_dn = compute_macd(closes_dn, 12, 26, 9)
        self.assertIsNotNone(macd_dn)
        self.assertLess(macd_dn["macd"], macd_dn["signal"])
        self.assertEqual(macd_dn["direction"], "Bearish")

        # Warm-up requires >= 26 + 9 - 1 = 34 closes
        self.assertIsNone(compute_macd(closes_up[:33], 12, 26, 9))

    def test_atr_wilder_reference(self):
        # 15 candles with constant High-Low = 4.0 and Close equal to prev Close -> TR = 4.0 -> ATR = 4.0
        closes = [100.0] * 16
        highs = [102.0] * 16
        lows = [98.0] * 16
        self.assertEqual(compute_atr(highs, lows, closes, 14), 4.0)
        # Gap up on final bar: prevClose=100, Low=105, High=109 -> TR = 109 - 100 = 9.0
        highs[-1], lows[-1], closes[-1] = 109.0, 105.0, 107.0
        expected = round((4.0 * 13 + 9.0) / 14.0, 2)
        self.assertEqual(compute_atr(highs, lows, closes, 14), expected)
        self.assertIsNone(compute_atr(highs[:14], lows[:14], closes[:14], 14))

    def test_bollinger_bands_reference(self):
        # Alternating 98 and 102 over 20 periods: mean = 100, std = 2.0, upper = 104.0, lower = 96.0
        closes = [98.0 if i % 2 == 0 else 102.0 for i in range(20)]
        bb = compute_bollinger_bands(closes, 20, 2.0)
        self.assertEqual(bb["middle"], 100.0)
        self.assertEqual(bb["std_dev"], 2.0)
        self.assertEqual(bb["upper"], 104.0)
        self.assertEqual(bb["lower"], 96.0)
        self.assertEqual(bb["pct_b"], 75.0)  # last close is 102 -> (102-96)/(104-96)*100 = 75%
        self.assertIsNone(compute_bollinger_bands(closes[:19], 20, 2.0))

    def test_relative_volume(self):
        vols = [1000] * 20 + [2500]
        res = compute_relative_volume(vols, window=20)
        self.assertEqual(res["avg_volume"], 1000.0)
        self.assertEqual(res["volume_ratio"], 2.5)
        self.assertIsNone(compute_relative_volume(vols[:20], window=20))


class TestMarketIntelligence(unittest.TestCase):
    def test_breadth_calculation(self):
        df = pd.DataFrame([
            {"symbol": "A", "change_pct": 2.0, "turnover_cr": 100.0, "in_nifty50": True, "in_banknifty": True, "in_nifty100": True, "in_nifty500": True, "in_nifty_midcap": False, "in_nifty_smallcap": False},
            {"symbol": "B", "change_pct": 1.0, "turnover_cr": 200.0, "in_nifty50": True, "in_banknifty": True, "in_nifty100": True, "in_nifty500": True, "in_nifty_midcap": False, "in_nifty_smallcap": False},
            {"symbol": "C", "change_pct": -1.5, "turnover_cr": 50.0, "in_nifty50": True, "in_banknifty": False, "in_nifty100": True, "in_nifty500": True, "in_nifty_midcap": True, "in_nifty_smallcap": False},
            {"symbol": "D", "change_pct": 0.0, "turnover_cr": 25.0, "in_nifty50": False, "in_banknifty": False, "in_nifty100": False, "in_nifty500": True, "in_nifty_midcap": False, "in_nifty_smallcap": True},
        ])
        cards = compute_all_market_breadth(df, {"Nifty 50": {"close": 24000, "change_pct": 0.5}})
        by_id = {c["id"]: c for c in cards}

        n50 = by_id["nifty50"]
        self.assertEqual((n50["total"], n50["adv"], n50["dec"], n50["unch"]), (3, 2, 1, 0))
        self.assertEqual(n50["adr"], 2.0)
        self.assertAlmostEqual(n50["adv_pct"], 66.67, places=2)
        self.assertAlmostEqual(n50["dec_pct"], 33.33, places=2)

        n500 = by_id["nifty500"]
        self.assertEqual((n500["total"], n500["adv"], n500["dec"], n500["unch"]), (4, 2, 1, 1))
        self.assertEqual(n500["adv_pct"], 50.0)
        self.assertEqual(n500["dec_pct"], 25.0)
        self.assertEqual(n500["unch_pct"], 25.0)

    def test_252_session_high_low_intelligence(self):
        # Stock1: 252 sessions, hits new 52W high today (high=210 > prior 200)
        c1 = _make_candles([100.0 + i * 0.3 for i in range(251)] + [208.0],
                           highs=[102.0 + i * 0.3 for i in range(251)] + [210.0],
                           lows=[98.0 + i * 0.3 for i in range(251)] + [199.0])
        # Stock2: 252 sessions, near 52W high (52W high=200, close=194 -> -3% within 5%)
        c2 = _make_candles([150.0] * 250 + [198.0, 194.0],
                           highs=[160.0] * 250 + [200.0, 196.0],
                           lows=[140.0] * 250 + [185.0, 190.0])
        # Stock3: 252 sessions, hits new 52W low today (low=80 < prior 90)
        c3 = _make_candles([120.0] * 251 + [82.0],
                           highs=[130.0] * 251 + [90.0],
                           lows=[90.0] * 251 + [80.0])
        # Stock4: Only 200 sessions -> MUST BE EXCLUDED (insufficient 252-session lookback)
        c4 = _make_candles([100.0] * 199 + [250.0], highs=[105.0] * 199 + [255.0], lows=[95.0] * 199 + [245.0])

        df = pd.DataFrame([
            {"symbol": "STK1", "company_name": "Stock 1", "close": 208.0, "high": 210.0, "low": 199.0, "change_pct": 4.0},
            {"symbol": "STK2", "company_name": "Stock 2", "close": 194.0, "high": 196.0, "low": 190.0, "change_pct": -1.0},
            {"symbol": "STK3", "company_name": "Stock 3", "close": 82.0, "high": 90.0, "low": 80.0, "change_pct": -5.0},
            {"symbol": "STK4", "company_name": "Stock 4", "close": 250.0, "high": 255.0, "low": 245.0, "change_pct": 10.0},
        ])
        res = compute_52w_high_low_intelligence(df, {"STK1": c1, "STK2": c2, "STK3": c3, "STK4": c4})
        self.assertEqual(res["evaluated_stocks"], 3)
        self.assertEqual([x["symbol"] for x in res["new_52w_high"]], ["STK1"])
        self.assertEqual([x["symbol"] for x in res["near_52w_high"]], ["STK2"])
        self.assertEqual([x["symbol"] for x in res["new_52w_low"]], ["STK3"])
        self.assertEqual(res["near_52w_low"], [])

    def test_recovery_and_fall_intelligence(self):
        df = pd.DataFrame([
            # Low=100, High=110, Close=109 -> recovery=(109-100)/100=9%, pos=90%
            {"symbol": "REC", "company_name": "Rec", "open": 102.0, "high": 110.0, "low": 100.0, "close": 109.0, "change_pct": 2.0},
            # High=200, Low=180, Close=182 -> fall=(200-182)/200=9%, pos=10%
            {"symbol": "FALL", "company_name": "Fall", "open": 198.0, "high": 200.0, "low": 180.0, "close": 182.0, "change_pct": -3.0},
        ])
        res = compute_recovery_and_fall_intelligence(df)
        self.assertEqual(res["recovery_from_low"][0]["symbol"], "REC")
        self.assertEqual(res["recovery_from_low"][0]["recovery_pct"], 9.0)
        self.assertEqual(res["recovery_from_low"][0]["range_position_pct"], 90.0)
        self.assertEqual(res["fall_from_high"][0]["symbol"], "FALL")
        self.assertEqual(res["fall_from_high"][0]["fall_pct"], 9.0)
        self.assertEqual(res["fall_from_high"][0]["range_position_pct"], 10.0)

    def test_volume_and_3day_rise(self):
        # 21 sessions: baseline 20 days = 1000 avg, last 4 volumes = [1000, 1200, 1500, 3000]
        vols = [1000] * 18 + [1200, 1500, 3000]
        c1 = _make_candles([100.0] * 21, volumes=vols)
        df = pd.DataFrame([
            {"symbol": "VRISE", "company_name": "Vol Rise", "close": 100.0, "change_pct": 1.5, "volume": 3000, "turnover_cr": 0.0}
        ])
        res = compute_volume_turnover_intelligence(df, {"VRISE": c1})
        self.assertEqual(res["volume_surge"][0]["symbol"], "VRISE")
        self.assertGreater(res["volume_surge"][0]["volume_ratio"], 2.0)
        self.assertEqual(res["volume_rise_3d"][0]["symbol"], "VRISE")
        self.assertEqual(res["volume_rise_3d"][0]["three_day_expansion_pct"], 200.0)
        self.assertTrue(res["highest_turnover"][0]["turnover_estimated"])

    def test_relative_strength_and_exact_beta(self):
        # Create 260 matched trading days where Nifty grows +0.1% on even days and -0.05% on odd days,
        # and Stock moves at exact 2x daily return multiple -> Beta must be ~2.00!
        n_closes = [10000.0]
        s_closes = [100.0]
        for i in range(1, 260):
            r_m = 0.012 if i % 2 == 0 else -0.008
            r_s = 2.0 * r_m
            n_closes.append(n_closes[-1] * (1.0 + r_m))
            s_closes.append(s_closes[-1] * (1.0 + r_s))

        nifty_c = _make_candles(n_closes, start_date="2025-09-01")
        stock_c = _make_candles(s_closes, start_date="2025-09-01")

        beta_res = compute_beta_vs_benchmark(stock_c, nifty_c, lookback_sessions=252, min_observations=120)
        self.assertIsNotNone(beta_res)
        self.assertAlmostEqual(beta_res["beta"], 2.0, places=2)

        df = pd.DataFrame([{"symbol": "HBETA", "company_name": "High Beta", "close": s_closes[-1], "change_pct": 1.0}])
        rs_suite = compute_relative_strength_suite(df, {"HBETA": stock_c}, {"Nifty 50": nifty_c})
        self.assertEqual(rs_suite["high_beta_stocks"][0]["symbol"], "HBETA")
        self.assertAlmostEqual(rs_suite["high_beta_stocks"][0]["beta"], 2.0, places=2)
        self.assertGreater(rs_suite["stock_relative_strength"][0]["relative_strength_pct"], 0.0)

    def test_validation_and_empty_qualifiers(self):
        raw_df = pd.DataFrame([
            {"symbol": "GOOD", "open": 10, "high": 12, "low": 9, "close": 11, "prev_close": 10, "volume": 100},
            {"symbol": "BAD", "open": 10, "high": 8, "low": 9, "close": 0, "prev_close": 10, "volume": 100},
        ])
        clean, stats = validate_bhavcopy_df(raw_df)
        self.assertTrue(stats["valid"])
        self.assertEqual(stats["rows_out"], 1)
        self.assertEqual(stats["dropped_rows"], 1)

        # Ensure strong bullish / bearish return empty when no stock qualifies (no forced results)
        perf = compute_performers_intelligence(
            pd.DataFrame([{"symbol": "GOOD", "company_name": "Good", "sector": "it", "open": 10, "high": 12, "low": 9, "close": 11, "prev_close": 10, "change_pct": 10.0, "volume": 100, "turnover_cr": 1.0}]),
            [],
            {"GOOD": compute_all_indicators(_make_candles([10, 11, 12]))},
        )
        self.assertEqual(perf["strong_bullish_stocks"], [])
        self.assertEqual(perf["strong_bearish_stocks"], [])


class TestEndToEndPipelineIntegration(unittest.TestCase):
    def test_full_intelligence_export_pipeline(self):
        # Build synthetic 260-session history store for 3 stocks + Nifty 50 / Bank Nifty / Sensex
        nifty_closes = [22000.0 + i * 10.0 for i in range(260)]
        bn_closes = [48000.0 + i * 20.0 for i in range(260)]
        s_bull_closes = [100.0 + i * 0.5 + (0.01 * i if i > 200 else 0.0) for i in range(260)]
        s_bear_closes = [300.0 - i * 0.5 for i in range(260)]

        history = {
            "meta": {"version": 1},
            "indices": {
                "Nifty 50": _make_candles(nifty_closes, start_date="2025-10-01"),
                "Nifty Bank": _make_candles(bn_closes, start_date="2025-10-01"),
                "Sensex": _make_candles([c * 3.25 for c in nifty_closes], start_date="2025-10-01"),
            },
            "stocks": {
                "BULLSTK": _make_candles(s_bull_closes, volumes=[100000] * 256 + [110000, 130000, 160000, 250000], start_date="2025-10-01"),
                "BEARSTK": _make_candles(s_bear_closes, volumes=[150000] * 260, start_date="2025-10-01"),
            },
        }
        last_date = datetime.date.fromisoformat(history["indices"]["Nifty 50"][-1]["date"])
        df = pd.DataFrame([
            {
                "symbol": "BULLSTK", "prev_close": s_bull_closes[-2], "open": s_bull_closes[-1] - 2.0,
                "high": s_bull_closes[-1] + 2.0, "low": s_bull_closes[-1] - 4.0, "close": s_bull_closes[-1],
                "volume": 250000, "turnover_lacs": 5000.0, "deliv_pct": 60.0, "change_pct": 1.2, "turnover_cr": 50.0,
            },
            {
                "symbol": "BEARSTK", "prev_close": s_bear_closes[-2], "open": s_bear_closes[-1] + 3.0,
                "high": s_bear_closes[-1] + 5.0, "low": s_bear_closes[-1] - 1.0, "close": s_bear_closes[-1],
                "volume": 150000, "turnover_lacs": 3000.0, "deliv_pct": 40.0, "change_pct": -1.8, "turnover_cr": 30.0,
            },
        ])
        universes = {
            "nifty50": {"BULLSTK": {"name": "Bull Stock", "industry": "IT"}, "BEARSTK": {"name": "Bear Stock", "industry": "Banks"}},
            "banknifty": {"BEARSTK": {"name": "Bear Stock", "industry": "Banks"}},
            "nifty100": {"BULLSTK": {"name": "Bull Stock", "industry": "IT"}, "BEARSTK": {"name": "Bear Stock", "industry": "Banks"}},
            "nifty500": {"BULLSTK": {"name": "Bull Stock", "industry": "IT"}, "BEARSTK": {"name": "Bear Stock", "industry": "Banks"}},
            "nifty_midcap": {},
            "nifty_smallcap": {},
            "fno": {"BULLSTK", "BEARSTK"},
        }
        index_data = {
            "Nifty 50": {"name": "Nifty 50", "close": nifty_closes[-1], "open": nifty_closes[-1] - 20, "high": nifty_closes[-1] + 30, "low": nifty_closes[-1] - 40, "prev_close": nifty_closes[-2], "points_change": 10.0, "change_pct": 0.04, "turnover_cr": 0.0, "pe": None, "pb": None, "div_yield": None},
            "Nifty Bank": {"name": "Nifty Bank", "close": bn_closes[-1], "open": bn_closes[-1] - 40, "high": bn_closes[-1] + 50, "low": bn_closes[-1] - 60, "prev_close": bn_closes[-2], "points_change": 20.0, "change_pct": 0.04, "turnover_cr": 0.0, "pe": None, "pb": None, "div_yield": None},
            "Sensex": {"name": "Sensex", "close": nifty_closes[-1] * 3.25, "open": nifty_closes[-1] * 3.25 - 50, "high": nifty_closes[-1] * 3.25 + 80, "low": nifty_closes[-1] * 3.25 - 70, "prev_close": nifty_closes[-2] * 3.25, "points_change": 32.5, "change_pct": 0.04, "turnover_cr": 0.0, "pe": None, "pb": None, "div_yield": None},
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            save_history_store(tmpdir, history)
            intel, enriched_df, hstore = build_and_export_market_intelligence(
                trade_date=last_date,
                df=df,
                universes=universes,
                index_data=index_data,
                output_dir=tmpdir,
                enable_network_backfill=False,
            )
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "market_intelligence.json")))
            self.assertEqual(len(intel["market_breadth"]), 6)
            self.assertEqual(len(intel["technical_market_overview"]), 3)
            self.assertEqual(intel["performers"]["best_stocks"][0]["symbol"], "BULLSTK")
            self.assertEqual(intel["performers"]["worst_stocks"][0]["symbol"], "BEARSTK")
            self.assertEqual(intel["volume_turnover"]["volume_rise_3d"][0]["symbol"], "BULLSTK")

            legacy = process_bhavcopy_df(enriched_df, universes, index_data, stocks_history=hstore["stocks"])
            self.assertEqual(len(legacy["stocks"]), 2)
            self.assertIsNotNone(legacy["stocks"][0]["high52"])

            nv = calculate_nifty_view_analytics(last_date, index_data, tmpdir, fallback_candles=hstore["indices"]["Nifty 50"])
            self.assertIn("prev_close", nv["meta"])
            self.assertGreater(len(nv["moving_averages"]), 0)
            self.assertIn("standard", nv["pivots"])


if __name__ == "__main__":
    unittest.main()
