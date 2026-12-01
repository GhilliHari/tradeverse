import asyncio
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests
from fastapi import HTTPException
from angel_client import AngelClient, _normalize_angel_product, _round_tick
from broker_factory import _get_credentials_hash
from risk_engine import RiskEngine, get_ist_now
from smart_execution import SmartExecutionEngine
import auth_middleware
from config import config


class TestRealMoneyAuditFixes(unittest.TestCase):
    def test_p0_3_credentials_hash_includes_source_ip(self):
        base = {
            "ANGEL_API_KEY": "k1",
            "ANGEL_CLIENT_ID": "C1",
            "ANGEL_PASSWORD": "p1",
            "ANGEL_TOTP_KEY": "t1",
            "SOURCE_IP": "10.0.0.106",
        }
        changed = dict(base, SOURCE_IP="10.0.0.107")
        self.assertNotEqual(_get_credentials_hash(base), _get_credentials_hash(changed))

    def test_p0_3_config_save_strips_secrets(self):
        from pathlib import Path
        orig_pwd = config.ANGEL_PASSWORD
        orig_key = config.ANGEL_API_KEY
        orig_totp = config.ANGEL_TOTP_KEY
        orig_tg = config.TELEGRAM_BOT_TOKEN
        try:
            config.ANGEL_PASSWORD = "SUPER_SECRET_PASSWORD"
            config.ANGEL_API_KEY = "SUPER_SECRET_KEY"
            config.ANGEL_TOTP_KEY = "SUPER_SECRET_TOTP"
            config.TELEGRAM_BOT_TOKEN = "99999:SUPER_SECRET_BOT"
            config.save()
            saved = json.loads((Path(__file__).resolve().parent / "settings.json").read_text())
            for secret_field in (
                "ANGEL_PASSWORD", "ANGEL_API_KEY", "ANGEL_TOTP_KEY",
                "TELEGRAM_BOT_TOKEN", "WHATSAPP_API_KEY", "GEMINI_API_KEY", "ANGEL_ACCOUNTS"
            ):
                self.assertNotIn(secret_field, saved, f"{secret_field} must NEVER be written to settings.json")
        finally:
            config.ANGEL_PASSWORD = orig_pwd
            config.ANGEL_API_KEY = orig_key
            config.ANGEL_TOTP_KEY = orig_totp
            config.TELEGRAM_BOT_TOKEN = orig_tg

    def test_p0_3_auth_fail_closed_on_remote_and_proxied_requests(self):
        class DummyClient:
            def __init__(self, host):
                self.host = host

        class DummyURL:
            path = "/api/order/place"

        class DummyRequest:
            def __init__(self, host, headers=None):
                self.client = DummyClient(host)
                self.headers = headers or {}
                self.url = DummyURL()

        orig_env = config.ENV
        try:
            config.ENV = "LIVE"
            # Remote external IP with no auth -> 401
            with self.assertRaises(HTTPException) as ctx1:
                asyncio.run(auth_middleware.get_current_user(DummyRequest("203.0.113.55"), None))
            self.assertEqual(ctx1.exception.status_code, 401)

            # Loopback with X-Forwarded-For (Cloudflare/Nginx tunnel) -> 401
            with self.assertRaises(HTTPException) as ctx2:
                asyncio.run(auth_middleware.get_current_user(
                    DummyRequest("127.0.0.1", {"x-forwarded-for": "198.51.100.10"}), None
                ))
            self.assertEqual(ctx2.exception.status_code, 401)

            # Direct non-proxied loopback -> allowed as local operator
            user = asyncio.run(auth_middleware.get_current_user(DummyRequest("127.0.0.1"), None))
            self.assertTrue(user.get("is_local_operator"))
        finally:
            config.ENV = orig_env

    def test_p0_4_isolated_session_never_mutates_global_requests(self):
        orig_global_request = requests.request
        client = AngelClient.__new__(AngelClient)
        client.client_id = "TEST_ISO"
        client._bound_source_ip = "10.0.0.107"

        fake_sess = MagicMock()
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = b'{"status": true, "data": {"ok": 1}}'

        def check_global(*args, **kwargs):
            # Global requests.request must remain untouched during execution!
            self.assertIs(requests.request, orig_global_request)
            return fake_resp

        fake_sess.request.side_effect = check_global

        class DummySmartApi:
            root = "https://apiconnect.angelone.in"
            _routes = {"api.test": "/rest/test"}
            access_token = "jwt123"
            disable_ssl = False
            timeout = 10
            proxies = None
            session_expiry_hook = None
            def requestHeaders(self):
                return {"Content-type": "application/json"}

        smart = DummySmartApi()
        client._attach_session_to_smart_api(smart, fake_sess)
        res = smart._request("api.test", "POST", {"a": 1})
        self.assertEqual(res, {"status": True, "data": {"ok": 1}})
        self.assertIs(requests.request, orig_global_request)

    def test_p0_5_liquidate_all_cancels_stoploss_and_checks_failures(self):
        client = AngelClient.__new__(AngelClient)
        client.api_key = "api_key"
        client.client_id = "AACB779182"
        client.login_error = None
        client._last_login_date = get_ist_now().strftime("%Y-%m-%d")
        client._last_relogin_attempt = None
        client._cached_funds = None
        client._last_funds_ts = None

        mock_api = MagicMock()
        mock_api.jwtToken = "jwt"
        mock_api.orderBook.return_value = {
            "status": True,
            "data": [
                {"orderid": "ORD_NORM", "orderstatus": "open", "variety": "NORMAL", "ordertype": "LIMIT"},
                {"orderid": "ORD_SL", "orderstatus": "trigger pending", "variety": "STOPLOSS", "ordertype": "STOPLOSS_LIMIT"},
            ]
        }
        mock_api.cancelOrder.return_value = {"status": True}
        mock_api.position.return_value = {
            "status": True,
            "data": [
                {
                    "tradingsymbol": "NIFTY01DEC2625950PE",
                    "symboltoken": "47894",
                    "exchange": "NFO",
                    "producttype": "CARRYFORWARD",
                    "netqty": "65",
                }
            ]
        }
        mock_api.placeOrder.return_value = {"status": True, "data": {"orderid": "LIQ_1"}}
        client.smart_api = mock_api

        ok = client.liquidate_all_positions()
        self.assertTrue(ok)
        # Verify BOTH NORMAL and STOPLOSS orders were cancelled with their exact variety
        cancel_calls = [c.args for c in mock_api.cancelOrder.call_args_list]
        self.assertIn(("ORD_NORM", "NORMAL"), cancel_calls)
        self.assertIn(("ORD_SL", "STOPLOSS"), cancel_calls)
        # Verify liquidation preserved CARRYFORWARD producttype (not hardcoded INTRADAY!)
        placed_params = mock_api.placeOrder.call_args.args[0]
        self.assertEqual(placed_params["producttype"], "CARRYFORWARD")
        self.assertEqual(placed_params["transactiontype"], "SELL")
        self.assertEqual(placed_params["quantity"], 65)

        # Now verify liquidation returns False if broker rejects placeOrder
        mock_api.placeOrder.return_value = {"status": False, "message": "RMS rejected"}
        ok_fail = client.liquidate_all_positions()
        self.assertFalse(ok_fail)

    def test_p0_7_orders_zero_filledshares_not_reported_as_full(self):
        client = AngelClient.__new__(AngelClient)
        client.api_key = "api_key"
        client.client_id = "AACB779182"
        client.login_error = None
        client._last_login_date = get_ist_now().strftime("%Y-%m-%d")
        client._last_relogin_attempt = None
        mock_api = MagicMock()
        mock_api.jwtToken = "jwt"
        mock_api.orderBook.return_value = {
            "status": True,
            "data": [
                {
                    "orderid": "111",
                    "status": "cancelled",
                    "tradingsymbol": "NIFTY01DEC2625950PE",
                    "exchange": "NFO",
                    "transactiontype": "SELL",
                    "ordertype": "LIMIT",
                    "quantity": "65",
                    "filledshares": "0",
                    "price": "70.3",
                    "averageprice": "0",
                    "producttype": "INTRADAY",
                    "variety": "NORMAL",
                }
            ]
        }
        client.smart_api = mock_api
        out = client.orders()
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["filled_quantity"], 0)
        self.assertEqual(out[0]["quantity"], 65)

    def test_p0_7_smart_exec_partial_fill_exit_only_sells_remaining(self):
        class FakeLiveBroker:
            def __init__(self):
                self.placed = []
                self.cancelled = []
            def ltp(self, key):
                return {key: {"last_price": 100.0}}
            def place_order(self, **kwargs):
                oid = f"OID_{len(self.placed)+1}"
                self.placed.append((oid, kwargs))
                return oid
            def modify_order(self, **kwargs):
                return {"status": True}
            def cancel_order(self, order_id, variety="NORMAL"):
                self.cancelled.append(order_id)
                return {"status": True}
            def orders(self):
                # First order partially filled 65 of 130; fallback MARKET order completes remaining 65
                out = [
                    {"order_id": "OID_1", "status": "open", "filled_quantity": 65, "average_price": 99.5}
                ]
                if len(self.placed) >= 2:
                    out.append({"order_id": "OID_2", "status": "complete", "filled_quantity": 65, "average_price": 98.5})
                return out

        broker = FakeLiveBroker()
        eng = SmartExecutionEngine(broker=broker)
        res = asyncio.run(eng.execute_smart_order(
            {
                "tradingsymbol": "NIFTY01DEC2625950PE",
                "exchange": "NFO",
                "transaction_type": "SELL",
                "quantity": 130,
                "product": "INTRADAY",
                "is_exit": True,
                "chase_steps": 1,
                "step_wait_sec": 0.01,
            },
            broker=broker,
            user_id="TEST"
        ))
        self.assertEqual(res["status"], "COMPLETE")
        self.assertEqual(res["filled_quantity"], 130)
        # Crucial: fallback MARKET exit MUST only submit remaining 65 qty, NEVER 130!
        self.assertEqual(len(broker.placed), 2)
        self.assertEqual(broker.placed[1][1]["order_type"], "MARKET")
        self.assertEqual(broker.placed[1][1]["quantity"], 65)
        self.assertAlmostEqual(res["executed_price"], 99.0, places=2)

    def test_p0_7_smart_exec_partial_entry_returns_partial_fill(self):
        class FakeEntryBroker:
            def ltp(self, key):
                return {key: {"last_price": 100.0}}
            def place_order(self, **kwargs):
                return "ENTRY_1"
            def cancel_order(self, order_id, variety="NORMAL"):
                return {"status": True}
            def orders(self):
                return [{"order_id": "ENTRY_1", "status": "cancelled", "filled_quantity": 65, "average_price": 100.2}]

        eng = SmartExecutionEngine(broker=FakeEntryBroker())
        res = asyncio.run(eng.execute_smart_order(
            {
                "tradingsymbol": "NIFTY01DEC2625950CE",
                "exchange": "NFO",
                "transaction_type": "BUY",
                "quantity": 130,
                "is_exit": False,
                "chase_steps": 1,
                "step_wait_sec": 0.01,
            }
        ))
        self.assertEqual(res["status"], "PARTIAL_FILL")
        self.assertEqual(res["filled_quantity"], 65)
        self.assertEqual(res["executed_price"], 100.2)

    def test_p1_2_product_normalization_and_tick_rounding(self):
        self.assertEqual(_normalize_angel_product("MIS"), "INTRADAY")
        self.assertEqual(_normalize_angel_product("INTRADAY"), "INTRADAY")
        self.assertEqual(_normalize_angel_product("NRML"), "CARRYFORWARD")
        self.assertEqual(_normalize_angel_product("CARRYFORWARD"), "CARRYFORWARD")
        self.assertEqual(_normalize_angel_product("CNC"), "DELIVERY")
        self.assertEqual(_round_tick(84.12), 84.1)
        self.assertEqual(_round_tick(84.13), 84.15)

    def test_p1_1_risk_engine_per_account_persistence(self):
        import risk_engine as re_mod
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_path = re_mod.RISK_STATE_FILE
            re_mod.RISK_STATE_FILE = os.path.join(tmpdir, "risk_state.json")
            try:
                r1 = RiskEngine(daily_loss_limit=5000.0, max_position_size=50000.0, persist=True)
                r1.sync_account_capital("AACB779182", 10000.0)
                r1.sync_account_capital("AACN642714", 50000.0)
                r1.record_trade_entry("AACB779182")
                with patch.object(re_mod.notifier, "notify_sync"):
                    r1.update_pnl(-1100.0, trade_id="T1", account_id="AACB779182")

                # Reload into a brand-new RiskEngine instance (simulating restart/failover)
                r2 = RiskEngine(daily_loss_limit=5000.0, max_position_size=50000.0, persist=True)
                self.assertAlmostEqual(r2.current_daily_loss, 1100.0)
                self.assertEqual(r2.trades_today_by_account.get("AACB779182"), 1)
                self.assertTrue(r2.circuit_breaker_by_account.get("AACB779182"))
                self.assertFalse(r2.circuit_breaker_by_account.get("AACN642714", False))
                status = r2.get_risk_status()
                self.assertEqual(status["remaining_loss_allowance"], 3900.0)
            finally:
                re_mod.RISK_STATE_FILE = orig_path

    def test_p0_1_p0_2_p1_4_monitor_naive_datetime_sl_and_profile_scale(self):
        import main as main_mod

        # P1-4: confidence=68.0 (0-100 scale) in VOLATILE regime must NOT force TRENDING_EXPANSION
        prof = main_mod.get_hybrid_trailing_profile(regime="VOLATILE", confidence=68.0, technical_score=0.2)
        self.assertEqual(prof["regime_profile"], "VOLATILITY_DEFENSE")

        # P0-1 & P0-2: monitor_live_positions_step must NOT crash on naive entry_time and MUST trigger SL exit
        class FakeLiveBroker:
            def __init__(self):
                self.sl_placed = []
                self.cancelled = []
                self.placed = []
            def positions(self):
                return [{
                    "tradingsymbol": "NIFTY01DEC2625950PE",
                    "exchange": "NFO",
                    "producttype": "INTRADAY",
                    "netqty": 65,
                    "buyavgprice": 84.0,
                    "ltp": 69.0,  # -17.85% < -15% SL!
                    "pnl": -975.0,
                }]
            def place_stoploss_order(self, **kwargs):
                self.sl_placed.append(kwargs)
                return "EXCH_SL_999"
            def cancel_order(self, order_id, variety="NORMAL"):
                self.cancelled.append((order_id, variety))
                return {"status": True}
            def ltp(self, key):
                return {key: {"last_price": 69.0}}
            def place_order(self, **kwargs):
                self.placed.append(kwargs)
                return "EXIT_ORD_1"
            def orders(self):
                return [{"order_id": "EXIT_ORD_1", "status": "complete", "filled_quantity": 65, "average_price": 69.0}]

        fake_broker = FakeLiveBroker()
        main_mod.active_live_positions.clear()
        # Inject naive datetime.now() to simulate pre-existing / external caller
        main_mod.active_live_positions["AACB779182:NIFTY01DEC2625950PE"] = {
            "account_id": "AACB779182",
            "account_name": "Doss",
            "tradingsymbol": "NIFTY01DEC2625950PE",
            "exchange": "NFO",
            "product": "INTRADAY",
            "quantity": 65,
            "entry_price": 84.0,
            "entry_time": datetime.now(),  # NAIVE datetime!
            "peak_price": 84.0,
            "regime_profile": "BALANCED_NOMINAL",
            "stop_loss_pct": -15.0,
            "target_1_pct": 24.0,
            "target_1_ratio": 0.5,
            "target_1_scaled": False,
            "target_pct": 40.0,
            "breakeven_trigger_pct": 16.0,
            "breakeven_lock_pct": 2.0,
            "stage1_trigger_pct": 25.0,
            "stage1_trail_gap": 10.0,
            "stage2_trigger_pct": 38.0,
            "stage2_trail_gap": 12.0,
            "stage3_trigger_pct": 58.0,
            "stage3_trail_gap": 15.0,
            "max_hold_minutes": 40,
            "exchange_sl_id": "EXCH_SL_123",
        }

        with patch.object(main_mod, "get_all_active_broker_clients", return_value=[("AACB779182", fake_broker, {"name": "Doss"})]), \
             patch.object(main_mod.notifier, "notify_sync"), \
             patch.object(main_mod, "record_live_trade_to_observatory"):
            asyncio.run(main_mod.monitor_live_positions_step())

        # Must have cancelled Exchange SL with STOPLOSS variety, exited position, and cleared tracking
        self.assertIn(("EXCH_SL_123", "STOPLOSS"), fake_broker.cancelled)
        self.assertEqual(len(fake_broker.placed), 1)
        self.assertEqual(fake_broker.placed[0]["transaction_type"], "SELL")
        self.assertEqual(fake_broker.placed[0]["quantity"], 65)
        self.assertNotIn("AACB779182:NIFTY01DEC2625950PE", main_mod.active_live_positions)


if __name__ == "__main__":
    unittest.main(verbosity=2)
