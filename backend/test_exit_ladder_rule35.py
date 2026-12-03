import asyncio
import os
import sys
import unittest
from datetime import timedelta
from unittest.mock import MagicMock, patch

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import main as tradeverse_main


class FakeBroker:
    def __init__(self, netqty=65, entry_price=100.0, ltp=100.0):
        self.netqty = netqty
        self.entry_price = entry_price
        self.ltp_price = ltp
        self.modify_calls = []

    def positions(self):
        return [{
            "tradingsymbol": "NIFTY08DEC2625500CE",
            "exchange": "NFO",
            "producttype": "INTRADAY",
            "netqty": self.netqty,
            "buyavgprice": self.entry_price,
            "sellavgprice": 0.0,
        }]

    def ltp(self, key):
        return {key: {"last_price": self.ltp_price}}

    def get_lot_size(self, exch, tsym):
        return 65

    def modify_order(self, **kwargs):
        self.modify_calls.append(kwargs)
        return {"status": True}

    def place_stoploss_order(self, **kwargs):
        return "EXCH_SL_TEST"

    def orders(self):
        return []

    def cancel_order(self, *args, **kwargs):
        return True


class TestExitLadderRule35(unittest.TestCase):
    def test_hybrid_profile_option_a_and_unlimited_runner(self):
        for reg, conf in [("TRENDING_EXPANSION", 80.0), ("BALANCED_NOMINAL", 70.0), ("VOLATILITY_DEFENSE", 72.0)]:
            p = tradeverse_main.get_hybrid_trailing_profile(reg, confidence=conf, spot_atr=45.0, entry_price=140.0)
            self.assertIsNone(p["target_pct"])
            self.assertGreaterEqual(p["stop_loss_pct"], -12.0)
            self.assertEqual(p["stage4_trigger_pct"], 100.0)
            if p["regime_profile"] == "VOLATILITY_DEFENSE":
                self.assertEqual(p["target_1_pct"], 14.0)
                self.assertEqual(p["breakeven_trigger_pct"], 7.0)
            else:
                self.assertEqual(p["target_1_pct"], 15.0)
                self.assertEqual(p["breakeven_trigger_pct"], 8.0)
                self.assertEqual(p["mid_profit_trigger_pct"], 12.0)
                self.assertEqual(p["mid_profit_lock_pct"], 6.0)

    def test_unlimited_stage4_runner_at_100_150_200_pct_and_past_90m(self):
        now = tradeverse_main.get_ist_now().replace(hour=13, minute=15, second=0, microsecond=0)
        broker = FakeBroker(netqty=65, entry_price=100.0, ltp=200.0)
        prof = tradeverse_main.get_hybrid_trailing_profile("TRENDING_EXPANSION", confidence=82.0, spot_atr=30.0, entry_price=100.0)

        acct_key = "TEST_ACCT:NIFTY08DEC2625500CE"
        tradeverse_main.active_live_positions.clear()
        tradeverse_main.active_live_positions[acct_key] = {
            "account_id": "TEST_ACCT",
            "account_name": "TestAcct",
            "tradingsymbol": "NIFTY08DEC2625500CE",
            "exchange": "NFO",
            "product": "INTRADAY",
            "quantity": 65,
            "entry_price": 100.0,
            "entry_time": now - timedelta(minutes=10),
            "peak_price": 100.0,
            "target_1_scaled": True,
            "exchange_sl_id": "SL_123",
            **prof,
        }

        with patch.object(tradeverse_main, "get_all_active_broker_clients", return_value=[("TEST_ACCT", broker, {"id": "TEST_ACCT", "name": "TestAcct"})]), \
             patch.object(tradeverse_main, "get_ist_now", return_value=now):
            # 1) At +100% peak (<20m) -> no hard target exit, Stage-4 trail locks +90% (entry 100 -> 190)
            asyncio.run(tradeverse_main.monitor_live_positions_step())
            tracked = tradeverse_main.active_live_positions[acct_key]
            self.assertEqual(tracked["stop_loss_pct"], 90.0)
            self.assertEqual(broker.modify_calls[-1]["trigger_price"], 190.0)

            # 2) At +150% peak (<20m) -> Stage-4 locks +140% (240)
            broker.ltp_price = 250.0
            asyncio.run(tradeverse_main.monitor_live_positions_step())
            self.assertEqual(tracked["stop_loss_pct"], 140.0)
            self.assertEqual(broker.modify_calls[-1]["trigger_price"], 240.0)

            # 3) At +200% peak (>90m hold: 110m) -> still open past 90m limit & 20m Time-Decay tightens to +195.5% (295.5)
            tracked["entry_time"] = now - timedelta(minutes=110)
            broker.ltp_price = 300.0
            asyncio.run(tradeverse_main.monitor_live_positions_step())
            self.assertIn(acct_key, tradeverse_main.active_live_positions)
            self.assertEqual(tracked["stop_loss_pct"], 195.5)
            self.assertEqual(broker.modify_calls[-1]["trigger_price"], 295.5)

        tradeverse_main.active_live_positions.clear()

    def test_gex_wall_tightens_trail_instead_of_force_exiting(self):
        from gex_engine import gex_engine
        now = tradeverse_main.get_ist_now().replace(hour=11, minute=15, second=0, microsecond=0)
        broker = FakeBroker(netqty=65, entry_price=100.0, ltp=125.0)
        prof = tradeverse_main.get_hybrid_trailing_profile("TRENDING_EXPANSION", confidence=82.0, spot_atr=30.0, entry_price=100.0)

        acct_key = "TEST_GEX:NIFTY08DEC2625500CE"
        tradeverse_main.active_live_positions.clear()
        tradeverse_main.active_live_positions[acct_key] = {
            "account_id": "TEST_GEX",
            "account_name": "TestGex",
            "tradingsymbol": "NIFTY08DEC2625500CE",
            "exchange": "NFO",
            "product": "INTRADAY",
            "quantity": 65,
            "entry_price": 100.0,
            "entry_time": now - timedelta(minutes=10),
            "peak_price": 125.0,
            "target_1_scaled": True,
            "exchange_sl_id": "SL_GEX",
            **prof,
        }

        prev_gex = getattr(gex_engine, "last_analysis", None)
        gex_engine.last_analysis = {"call_wall": 25500.0, "put_wall": 25200.0}
        prev_spot = tradeverse_main.autonomous_state.get("last_spot")
        tradeverse_main.autonomous_state["last_spot"] = 25495.0

        try:
            with patch.object(tradeverse_main, "get_all_active_broker_clients", return_value=[("TEST_GEX", broker, {"id": "TEST_GEX", "name": "TestGex"})]), \
                 patch.object(tradeverse_main, "get_ist_now", return_value=now):
                asyncio.run(tradeverse_main.monitor_live_positions_step())
                # Should still be open (no force exit) and SL tightened to Peak(25) - 5 = +20.0%
                self.assertIn(acct_key, tradeverse_main.active_live_positions)
                self.assertEqual(tradeverse_main.active_live_positions[acct_key]["stop_loss_pct"], 20.0)
                self.assertEqual(broker.modify_calls[-1]["trigger_price"], 120.0)
        finally:
            gex_engine.last_analysis = prev_gex
            tradeverse_main.autonomous_state["last_spot"] = prev_spot
            tradeverse_main.active_live_positions.clear()


if __name__ == "__main__":
    unittest.main(verbosity=2)
