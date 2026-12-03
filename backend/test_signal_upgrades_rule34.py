import os
import sys
import unittest
from unittest.mock import patch, MagicMock
import pandas as pd
import numpy as np

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from simulation_engine import SimulationEngine
from component_leader_engine import ComponentLeaderEngine
from strategy_optimizer import StrategyOptimizer


class TestSignalUpgradesRule34(unittest.TestCase):
    def test_daily_session_vwap_resets_across_days(self):
        # Day 1 around 26,000, Day 2 around 25,000: Day 2 VWAP must reflect ~25,000, NOT ~25,500 cumulative bleed
        idx = pd.date_range("2026-12-02 09:15", periods=10, freq="5min").append(
            pd.date_range("2026-12-03 09:15", periods=5, freq="5min")
        )
        closes = [26000.0] * 10 + [25000.0] * 5
        df = pd.DataFrame({
            "Open": closes,
            "High": [c + 10.0 for c in closes],
            "Low": [c - 10.0 for c in closes],
            "Close": closes,
            "Volume": [1000] * 10 + [1000] * 5,
        }, index=idx)
        vwap = SimulationEngine._compute_daily_session_vwap(df)
        self.assertAlmostEqual(float(vwap.iloc[9]), 26000.0, places=2)
        self.assertAlmostEqual(float(vwap.iloc[10]), 25000.0, places=2)
        self.assertAlmostEqual(float(vwap.iloc[14]), 25000.0, places=2)

        # Also test zero-volume index data (common on ^NSEI)
        df_novol = df.copy()
        df_novol["Volume"] = 0
        vwap_novol = SimulationEngine._compute_daily_session_vwap(df_novol)
        self.assertAlmostEqual(float(vwap_novol.iloc[10]), 25000.0, places=2)
        self.assertAlmostEqual(float(vwap_novol.iloc[14]), 25000.0, places=2)

    def test_mtf_sequence_signal_bullish_and_bearish(self):
        idx = pd.date_range("2026-12-01 09:15", periods=60, freq="5min")
        up_prices = np.linspace(25000.0, 25600.0, 60)
        df_up = pd.DataFrame({
            "Open": up_prices - 2.0,
            "High": up_prices + 5.0,
            "Low": up_prices - 5.0,
            "Close": up_prices,
            "Volume": [0] * 60,
        }, index=idx)
        res_up = SimulationEngine.compute_mtf_sequence_signal(df_up)
        self.assertEqual(res_up["direction"], "UP")
        self.assertGreater(res_up["score"], 0.5)
        self.assertTrue(res_up["is_15m_bullish"])
        self.assertTrue(res_up["is_30m_bullish"])

        down_prices = np.linspace(25600.0, 25000.0, 60)
        df_dn = pd.DataFrame({
            "Open": down_prices + 2.0,
            "High": down_prices + 5.0,
            "Low": down_prices - 5.0,
            "Close": down_prices,
            "Volume": [0] * 60,
        }, index=idx)
        res_dn = SimulationEngine.compute_mtf_sequence_signal(df_dn)
        self.assertEqual(res_dn["direction"], "DOWN")
        self.assertLess(res_dn["score"], -0.5)
        self.assertTrue(res_dn["is_15m_bearish"])
        self.assertTrue(res_dn["is_30m_bearish"])

    def test_anti_chase_exhaustion_veto_blocks_extreme_bear_and_bull(self):
        # Construct 60 5m bars on a single day ending with a sharp exhaustion flush -> RSI < 28 & huge ATR stretch
        idx = pd.date_range("2026-12-03 09:15", periods=60, freq="5min")
        # Gentle slide then steep vertical flush over last 15 bars
        prices = np.concatenate([
            np.linspace(25700.0, 25660.0, 45),
            np.linspace(25655.0, 25420.0, 15),
        ])
        df_bear = pd.DataFrame({
            "Open": prices + 3.0,
            "High": prices + 6.0,
            "Low": prices - 6.0,
            "Close": prices,
            "Volume": [0] * 60,
        }, index=idx)

        fake_pipeline = MagicMock()
        fake_pipeline.raw_data = df_bear

        eng = SimulationEngine()
        with patch("data_pipeline.DataPipeline", return_value=fake_pipeline), \
             patch.object(eng, "_get_vix", return_value=14.5):
            res_bear = eng.evaluate_live_intraday_signal("^NSEI")

        self.assertEqual(res_bear["signal"], "HOLD")
        self.assertEqual(res_bear["regime"], "OVEREXTENDED_BEAR_CHASE_VETO")
        self.assertLess(res_bear["rsi"], 28.0)

        # Now mirror bullish exhaustion spike -> RSI > 72
        prices_bull = np.concatenate([
            np.linspace(25400.0, 25440.0, 45),
            np.linspace(25445.0, 25680.0, 15),
        ])
        df_bull = pd.DataFrame({
            "Open": prices_bull - 3.0,
            "High": prices_bull + 6.0,
            "Low": prices_bull - 6.0,
            "Close": prices_bull,
            "Volume": [0] * 60,
        }, index=idx)
        fake_pipeline.raw_data = df_bull
        with patch("data_pipeline.DataPipeline", return_value=fake_pipeline), \
             patch.object(eng, "_get_vix", return_value=14.5):
            res_bull = eng.evaluate_live_intraday_signal("^NSEI")

        self.assertEqual(res_bull["signal"], "HOLD")
        self.assertEqual(res_bull["regime"], "OVEREXTENDED_BULL_CHASE_VETO")
        self.assertGreater(res_bull["rsi"], 72.0)

    def test_gate6_constituent_requires_active_backing(self):
        cle = ComponentLeaderEngine()

        # Reproduce Dec 3 10:44 scenario: weighted_return_pct = -0.13 (NEUTRAL) -> must VETO BUY_PE
        neutral_comp = {
            "basket": "NIFTY",
            "lead_score": -0.09,
            "leading_signal": "NEUTRAL",
            "weighted_return_pct": -0.13,
            "components": {
                "HDFCBANK": {"last_price": 1700.0, "change_pct": -0.10, "weight": 0.25},
                "ICICIBANK": {"last_price": 1280.0, "change_pct": -0.15, "weight": 0.20},
            },
        }
        with patch.object(cle, "get_live_component_returns", return_value=neutral_comp):
            pe_gate = cle.validate_constituent_confluence("^NSEI", "BUY_PE")
            ce_gate = cle.validate_constituent_confluence("^NSEI", "BUY_CE")
        self.assertFalse(pe_gate["allow"])
        self.assertIn("-0.25%", pe_gate["reason"])
        self.assertFalse(ce_gate["allow"])
        self.assertIn("+0.25%", ce_gate["reason"])

        # Active bearish constituents (-0.42%) -> must ALLOW BUY_PE
        bear_comp = dict(neutral_comp, lead_score=-0.28, leading_signal="BEARISH_LEAD", weighted_return_pct=-0.42)
        with patch.object(cle, "get_live_component_returns", return_value=bear_comp):
            self.assertTrue(cle.validate_constituent_confluence("^NSEI", "BUY_PE")["allow"])

        # Active bullish constituents (+0.40%) -> must ALLOW BUY_CE
        bull_comp = dict(neutral_comp, lead_score=0.27, leading_signal="BULLISH_LEAD", weighted_return_pct=0.40)
        with patch.object(cle, "get_live_component_returns", return_value=bull_comp):
            self.assertTrue(cle.validate_constituent_confluence("^NSEI", "BUY_CE")["allow"])

    def test_astro_zero_weight_and_macro_opposition_dampening(self):
        base_signals = {
            "tech_pred": "UP",
            "tft_pred": "UP",
            "rl_action": 1,
            "sentiment_score": 0.3,
            "pcr": 1.0,
            "order_flow_signal": "UP",
            "macro_signal": "NEUTRAL",
            "astro_score": 1.0,
        }
        score_pos_astro, details = StrategyOptimizer.calculate_convergence_score(base_signals)
        base_signals_neg = dict(base_signals, astro_score=-1.0)
        score_neg_astro, _ = StrategyOptimizer.calculate_convergence_score(base_signals_neg)
        self.assertEqual(score_pos_astro, score_neg_astro)
        self.assertEqual(details.get("astro"), 1.0)

        # Opposing macro must substantially reduce conviction score
        opposed_signals = dict(base_signals, macro_signal="BEARISH")
        score_opposed, _ = StrategyOptimizer.calculate_convergence_score(opposed_signals)
        self.assertLess(score_opposed, score_pos_astro * 0.70)

    def test_main_py_contains_rule34_guards_and_no_blind_reroute(self):
        main_path = os.path.join(BACKEND_DIR, "main.py")
        with open(main_path, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("Universal Weekly Capital-Fit Fallback", src)
        self.assertIn("Cross-Index Reroute & Capital Floor Guard", src)
        self.assertIn("Macro Opposition Veto", src)
        self.assertIn("False Breakdown Guard", src)
        self.assertIn("Order-Book Seller-Dominance Veto", src)
        self.assertIn("ob_imbalance < 0.45", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
