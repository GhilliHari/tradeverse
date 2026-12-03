"""
Unit & Multi-Regime Shadow Verification Suite for Tradeverse FITT Engine
Verifies:
1. Strict SHADOW_OBSERVATORY isolation (zero live orders)
2. 1,500-cell combinatorial FITT matrix (5F x 5I x 6T x 10 Types) across all 4 NSE F&O indices
3. Dynamic SL, Multi-Stage TSL, Trade Frequency, Intensity/Pyramiding, R:R, and Win-Rate vs. R:R Kelly math
4. Account-aware margin routing (Doss ₹10.6k vs Daya ₹50k)
5. Multi-regime intraday shadow backtest across all 10 strategies
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fitt_engine import (
    EXECUTION_MODE,
    FITTStrategyEngine,
    INDEX_SPECS,
    STRATEGY_LIBRARY,
    MarketTelemetry,
)

IST = ZoneInfo("Asia/Kolkata")


class TestFITTStrategyEngine(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.engine = FITTStrategyEngine(data_dir=self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_strict_shadow_mode_and_combinatorial_space(self):
        self.assertEqual(self.engine.execution_mode, "SHADOW_OBSERVATORY")
        self.assertEqual(EXECUTION_MODE, "SHADOW_OBSERVATORY")
        self.assertEqual(len(STRATEGY_LIBRARY), 10)
        self.assertEqual(set(INDEX_SPECS.keys()), {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"})

        now = datetime(2026, 12, 2, 10, 30, tzinfo=IST)
        tel = MarketTelemetry(
            symbol="NIFTY",
            timestamp=now.isoformat(),
            spot_price=25680.0,
            vix=15.8,
            adx=31.0,
            ema_slope_pct=0.14,
            vwap_distance_pct=0.28,
            vwap_crosses_today=1,
            rsi=64.0,
            bias="BULLISH",
            signal_confidence=0.82,
            dte_days=3.0,
            constituent_alignment=0.75,
        )
        presc = self.engine.generate_fitt_prescription(tel, now_ist=now)
        self.assertEqual(presc["execution_mode"], "SHADOW_OBSERVATORY")
        self.assertEqual(presc["combinatorial_space"]["total_matrix_combinations"], 1500)
        self.assertEqual(len(presc["strategy_matrix"]), 10)

    def test_account_capital_routing_doss_vs_daya(self):
        now = datetime(2026, 12, 2, 12, 15, tzinfo=IST)  # Lunch harvest window
        tel = MarketTelemetry(
            symbol="NIFTY",
            timestamp=now.isoformat(),
            spot_price=25700.0,
            vix=16.5,
            iv_percentile=68.0,
            adx=15.0,
            ema_slope_pct=0.01,
            vwap_distance_pct=0.08,
            vwap_crosses_today=4,
            rsi=51.0,
            bias="NEUTRAL",
            signal_confidence=0.70,
            dte_days=2.0,
        )
        presc = self.engine.generate_fitt_prescription(tel, now_ist=now)
        by_type = {row["strategy_type"]: row for row in presc["strategy_matrix"]}

        # Credit Spread, Iron Condor, Iron Fly, Ratio Backspread require >= ₹36k -> Daya only
        for multileg_credit in ("CREDIT_SPREAD_INCOME", "IRON_CONDOR_THETA", "IRON_FLY_PIN", "RATIO_BACKSPREAD_CONVEX"):
            self.assertIn("DAYA_SHADOW", by_type[multileg_credit]["eligible_accounts"])
            self.assertNotIn("DOSS_SHADOW", by_type[multileg_credit]["eligible_accounts"])

        # Debit spread & OTM gamma fit both Doss and Daya
        self.assertIn("DOSS_SHADOW", by_type["DIRECTIONAL_DEBIT_SPREAD"]["eligible_accounts"])
        self.assertIn("DAYA_SHADOW", by_type["DIRECTIONAL_DEBIT_SPREAD"]["eligible_accounts"])
        self.assertIn("DOSS_SHADOW", by_type["OTM_GAMMA_BOOSTER"]["eligible_accounts"])

    def test_dynamic_sl_tsl_rr_and_wr_vs_rr_adaptation(self):
        # Compare low-VIX range vs high-VIX trending vs 0DTE expiry
        t_morning = datetime(2026, 12, 2, 10, 15, tzinfo=IST)
        t_lunch = datetime(2026, 12, 2, 12, 15, tzinfo=IST)

        tel_low_vix = MarketTelemetry(
            symbol="BANKNIFTY", timestamp=t_morning.isoformat(), spot_price=63600.0,
            vix=12.0, atr_pct=0.18, adx=32.0, ema_slope_pct=0.15, bias="BULLISH", signal_confidence=0.84, dte_days=5.0
        )
        tel_high_vix = MarketTelemetry(
            symbol="BANKNIFTY", timestamp=t_lunch.isoformat(), spot_price=63600.0,
            vix=21.0, atr_pct=0.40, adx=16.0, ema_slope_pct=0.02, bias="NEUTRAL", signal_confidence=0.66, dte_days=0.6
        )

        rr_trend = self.engine.build_dynamic_rr_and_tsl("ITM_MOMENTUM_BUY", "TREND_EXPANSION", "MORNING_TREND", tel_low_vix)
        rr_chop = self.engine.build_dynamic_rr_and_tsl("GEX_VWAP_MEAN_REVERT", "RANGE_MEAN_REVERT", "LUNCH_HARVEST", tel_high_vix)
        rr_gamma = self.engine.build_dynamic_rr_and_tsl("OTM_GAMMA_BOOSTER", "TREND_EXPANSION", "POWER_HOUR_GAMMA", tel_high_vix)

        # SL, TSL, R:R, and hold time all differ dynamically
        self.assertNotEqual(rr_trend.sl_pct, rr_chop.sl_pct)
        self.assertNotEqual(rr_trend.rr_ratio, rr_gamma.rr_ratio)
        self.assertGreater(rr_gamma.rr_ratio, rr_chop.rr_ratio)  # Convex gamma needs much higher R:R than mean reversion
        self.assertGreater(rr_chop.expected_win_rate, rr_gamma.expected_win_rate)  # Mean reversion has higher WR
        self.assertGreater(rr_trend.tsl_stage2_trigger_pct, rr_trend.tsl_stage1_trigger_pct)
        self.assertGreater(rr_trend.tsl_stage3_trigger_pct, rr_trend.tsl_stage2_trigger_pct)
        # Positive Win-Rate vs R:R expectancy equilibrium
        self.assertAlmostEqual(rr_trend.breakeven_win_rate, round(1.0 / (1.0 + rr_trend.rr_ratio), 4), places=3)

    def test_dynamic_frequency_house_money_and_deload(self):
        # Normal trend -> ACTIVE_ROTATION
        f_base = self.engine.resolve_frequency_mode("TREND_EXPANSION", "MORNING_TREND", account_pnl_pct=0.0, loss_streak=0)
        # House money (+6% today) -> COMPOUND_RUNNER with bonus trades
        f_house = self.engine.resolve_frequency_mode("TREND_EXPANSION", "MORNING_TREND", account_pnl_pct=6.5, loss_streak=0)
        # Loss streak >= 3 -> REST_RECOVERY (0 trades)
        f_rest = self.engine.resolve_frequency_mode("TREND_EXPANSION", "MORNING_TREND", account_pnl_pct=-3.5, loss_streak=3)

        self.assertGreater(f_house["max_trades_day"], f_base["max_trades_day"])
        self.assertTrue(f_house["house_money_unlocked"])
        self.assertEqual(f_rest["frequency_mode"], "REST_RECOVERY")
        self.assertEqual(f_rest["max_trades_day"], 0)

        # Intensity deload after 2 losses vs pyramid max on high conviction
        i_pyr = self.engine.resolve_intensity_mode(0.84, 0.45, 0.30, account_pnl_pct=2.0, loss_streak=0, supports_pyramiding=True)
        i_deload = self.engine.resolve_intensity_mode(0.84, 0.45, 0.30, account_pnl_pct=-4.5, loss_streak=2, supports_pyramiding=True)
        self.assertEqual(i_pyr["intensity_mode"], "PYRAMID_MAX")
        self.assertTrue(i_pyr["pyramid_allowed"])
        self.assertEqual(i_deload["intensity_mode"], "DEFENSIVE_DELOAD")
        self.assertTrue(i_deload["deload_active"])
        self.assertLess(i_deload["initial_capital_pct"], i_pyr["initial_capital_pct"])

    def test_multi_regime_shadow_backtest_all_ten_strategies(self):
        """Replays a realistic 72-bar (09:20-15:20) trending + midday-range + power-hour breakout day."""
        start = datetime(2026, 12, 2, 9, 20, tzinfo=IST)
        bars = []
        price = 25650.0
        for i in range(73):
            dt = start + timedelta(minutes=5 * i)
            if i < 20:
                # Morning trend rally (+0.9%)
                delta = 11.5 if i % 4 != 3 else -4.0
            elif i < 46:
                # Lunch lull sideways chop around 25820
                delta = 8.0 if i % 2 == 0 else -7.5
            else:
                # Afternoon power-hour breakout rally
                delta = 14.0 if i % 5 != 4 else -5.0
            o = price
            c = round(price + delta, 2)
            h = round(max(o, c) + 12.0, 2)
            l = round(min(o, c) - 10.0, 2)
            bars.append({"timestamp": dt.isoformat(), "open": o, "high": h, "low": l, "close": c, "volume": 5000})
            price = c

        lb = self.engine.run_shadow_backtest_from_bars("NIFTY", bars, vix=15.5, dte_days=1.0)
        self.assertEqual(lb["execution_mode"], "SHADOW_OBSERVATORY")
        self.assertEqual(len(lb["leaderboard"]), 10)
        self.assertGreater(lb["total_completed_shadow_trades"], 5)
        # Verify EOD 15:20 closed all shadow positions cleanly
        self.assertEqual(lb["total_open_shadow_trades"], 0)
        # Verify both accounts participated
        self.assertIn("DOSS_SHADOW", lb["accounts"])
        self.assertIn("DAYA_SHADOW", lb["accounts"])

    def test_shadow_head_to_head_revenue_comparison(self):
        start = datetime(2026, 12, 2, 9, 20, tzinfo=IST)
        bars = []
        price = 25650.0
        for i in range(73):
            dt = start + timedelta(minutes=5 * i)
            delta = 12.0 if i < 22 else (-3.0 if i < 46 else 14.0)
            o = price
            c = round(price + delta, 2)
            bars.append({"timestamp": dt.isoformat(), "open": o, "high": max(o, c) + 10.0, "low": min(o, c) - 8.0, "close": c, "volume": 5000})
            price = c
        cmp = self.engine.compare_systems_for_max_revenue("NIFTY", bars, vix=15.5, dte_days=2.0)
        self.assertEqual(cmp["execution_mode"], "SHADOW_OBSERVATORY")
        self.assertEqual(len(cmp["systems_comparison"]), 3)
        self.assertIn(cmp["revenue_winner"], {"UPGRADED_CORE_ENGINE", "FITT_LEAN_HYBRID_4", "FITT_FULL_DYNAMIC_10"})

    def test_tier1_lunch_lull_strict_82_and_per_account_isolation(self):
        from unittest.mock import patch
        from risk_engine import RiskEngine

        re = RiskEngine(daily_loss_limit=6062.9, max_position_size=60629.0, max_open_positions=1, persist=False)
        re.sync_account_capital("AACB779182", 10629.0)  # Doss limit ₹1,062.90
        re.sync_account_capital("AACN642714", 50000.0)  # Daya limit ₹5,000.00

        # 1. Strict 82% lunch-lull gate: 78% with is_high_conviction=True MUST be rejected at 12:02 IST
        lunch_dt = datetime(2026, 12, 2, 12, 2, tzinfo=IST)
        with patch("risk_engine.get_ist_now", return_value=lunch_dt):
            res_78 = re.validate_order({
                "account_id": "AACN642714",
                "quantity": 65,
                "price": 115.0,
                "confidence": 78.0,
                "is_high_conviction": True,
                "open_positions_count": 0,
                "account_max_position_size": 25000.0,
            })
            self.assertFalse(res_78["allowed"])
            self.assertIn("82.0%", res_78["reason"])

            res_84 = re.validate_order({
                "account_id": "AACN642714",
                "quantity": 65,
                "price": 115.0,
                "confidence": 84.0,
                "is_high_conviction": True,
                "open_positions_count": 0,
                "account_max_position_size": 25000.0,
            })
            self.assertTrue(res_84["allowed"])

        # 2. Daya loses ₹2,739 (< ₹5,000 limit); Doss (green) MUST NOT be blocked even if global limit was smaller
        re.daily_loss_limit = 1062.90  # Simulate stale single-account sync
        re.update_pnl(-2739.75, trade_id="DAYA_LOSS_1", account_id="AACN642714")
        self.assertFalse(re.circuit_breaker_active)
        morning_dt = datetime(2026, 12, 2, 10, 30, tzinfo=IST)
        with patch("risk_engine.get_ist_now", return_value=morning_dt):
            doss_check = re.validate_order({
                "account_id": "AACB779182",
                "quantity": 65,
                "price": 120.0,
                "confidence": 78.0,
                "open_positions_count": 0,
                "account_max_position_size": 10416.0,
            })
            self.assertTrue(doss_check["allowed"], f"Doss should remain allowed: {doss_check}")

        # 3. Doss ₹15k 1-lot floor allows 1 lot @ ₹7,485 even on 78% confidence
        sizing = re.calculate_compounded_position_size(available_cash=10629.0, lot_size=65, option_ltp=115.15, confidence=78.0)
        self.assertEqual(sizing["lots"], 1)
        self.assertGreaterEqual(sizing["max_budget"], 7484.75)

    def test_tier2_news_48h_recency_filter(self):
        from news_scraper import _is_recent_pubdate
        self.assertFalse(_is_recent_pubdate("Mon, 10 Jan 2022 12:34:56 GMT", max_age_hours=48))
        self.assertFalse(_is_recent_pubdate("Fri, 19 Dec 2025 08:00:00 GMT", max_age_hours=48))
        self.assertTrue(_is_recent_pubdate("", max_age_hours=48))

    def test_risk_engine_midnight_rollover_on_status_check(self):
        from unittest.mock import patch
        from risk_engine import RiskEngine

        re = RiskEngine(daily_loss_limit=5871.15, max_position_size=58711.5, max_open_positions=1, persist=False)
        re.last_reset_date = "2026-12-02"
        re.current_daily_loss = 2739.75
        re.circuit_breaker_active = True
        re.trades_today_by_account = {"AACB779182": 1, "AACN642714": 2}

        next_day = datetime(2026, 12, 3, 9, 15, tzinfo=IST)
        with patch("risk_engine.get_ist_now", return_value=next_day):
            st = re.get_risk_status()
        self.assertEqual(st["circuit_breaker_status"], "NOMINAL")
        self.assertEqual(st["current_daily_loss"], 0.0)
        self.assertEqual(st["trades_today_by_account"], {})

    def test_five_pct_risk_per_trade_sizing_cap(self):
        from risk_engine import RiskEngine

        re = RiskEngine(daily_loss_limit=5000.0, max_position_size=50000.0, max_open_positions=1, persist=False)

        # 1. Daya (₹40,481) with ₹141.25 x 65 option (-16% SL, 85% conf):
        # 5% risk = ₹2,024; 1 lot risk = ₹1,469; 2 lots = ₹2,938 > ₹2,024 => MUST size strictly to 1 lot
        daya_dec3 = re.calculate_compounded_position_size(
            available_cash=40481.37,
            lot_size=65,
            option_ltp=141.25,
            confidence=85.0,
            stop_loss_pct=16.0,
            max_risk_per_trade_pct=0.05,
            account_id="AACN642714",
        )
        self.assertEqual(daya_dec3["lots"], 1)
        self.assertLessEqual(daya_dec3["estimated_trade_risk_inr"], 2025.0)

        # 2. Daya (₹50,000) with ₹100 x 65 option (-12% SL, 85% conf):
        # 5% risk = ₹2,500; risk/lot = ₹780 => 3 lots (₹2,340 risk <= ₹2,500; ₹19,500 <= ₹25,000 50% cap)
        daya_normal = re.calculate_compounded_position_size(
            available_cash=50000.0,
            lot_size=65,
            option_ltp=100.0,
            confidence=85.0,
            stop_loss_pct=12.0,
            max_risk_per_trade_pct=0.05,
            account_id="AACN642714",
        )
        self.assertEqual(daya_normal["lots"], 3)
        self.assertLessEqual(daya_normal["estimated_trade_risk_inr"], 2500.0)
        self.assertLessEqual(daya_normal["exposure"], 25000.0)

        # 3. Doss (₹9,222) with ₹135 x 65 = ₹8,775 option (-12% SL, 76% conf): keeps 1-lot floor
        doss = re.calculate_compounded_position_size(
            available_cash=9222.45,
            lot_size=65,
            option_ltp=135.0,
            confidence=76.0,
            stop_loss_pct=12.0,
            max_risk_per_trade_pct=0.05,
            account_id="AACB779182",
        )
        self.assertEqual(doss["lots"], 1)
        self.assertGreaterEqual(doss["max_budget"], 8775.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
