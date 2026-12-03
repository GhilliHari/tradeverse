import os
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, Optional
from notifier import notifier
from kill_switch import KillSwitch
import logging

IST = ZoneInfo("Asia/Kolkata")
RISK_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "risk_state.json")

def get_ist_now() -> datetime:
    """Returns timezone-aware Indian Standard Time (IST), immune to host server clock settings."""
    return datetime.now(IST)

logger = logging.getLogger("RiskEngine")

class RiskEngine:
    """
    Automated Risk Guardrails for Tradeverse.
    Enforces per-account & global daily loss limits, crash protection, cool-off periods,
    and daily disk persistence so restarts/failovers never erase realized losses or trade counts.
    """
    def __init__(self, daily_loss_limit: Optional[float] = None, max_position_size: Optional[float] = None, max_open_positions: Optional[int] = None, persist: bool = True):
        from config import config
        self.daily_loss_limit = float(daily_loss_limit if daily_loss_limit is not None else getattr(config, "DAILY_LOSS_LIMIT", 1000.0))
        self.max_position_size = float(max_position_size if max_position_size is not None else getattr(config, "MAX_POSITION_SIZE", 10000.0))
        self.max_open_positions = int(max_open_positions if max_open_positions is not None else getattr(config, "MAX_OPEN_POSITIONS", 1))
        self.max_trades_per_day = int(getattr(config, "MAX_TRADES_PER_DAY", 2))
        self.current_daily_loss = 0.0
        self.trades_today_count = 0
        self.trades_today_by_account: Dict[str, int] = {}
        self.daily_loss_by_account: Dict[str, float] = {}
        self.daily_loss_limit_by_account: Dict[str, float] = {}
        self.max_position_size_by_account: Dict[str, float] = {}
        self.last_loss_time_by_account: Dict[str, datetime] = {}
        self.circuit_breaker_by_account: Dict[str, bool] = {}
        self.last_reset_date = get_ist_now().strftime("%Y-%m-%d")
        self.circuit_breaker_active = False
        self.kill_switch = KillSwitch()
        self.processed_trade_ids = set()
        self._persist_enabled = persist

        # --- Institutional Cool-off ---
        self.last_loss_time: Optional[datetime] = None
        self.cool_off_duration = timedelta(minutes=30) # 30 min cool-off after a loss

        if self._persist_enabled:
            self._load_state()

    def _save_state(self):
        if not self._persist_enabled:
            return
        try:
            os.makedirs(os.path.dirname(RISK_STATE_FILE), exist_ok=True)
            payload = {
                "date": self.last_reset_date,
                "current_daily_loss": round(self.current_daily_loss, 2),
                "trades_today_count": int(self.trades_today_count),
                "trades_today_by_account": self.trades_today_by_account,
                "daily_loss_by_account": {k: round(float(v), 2) for k, v in self.daily_loss_by_account.items()},
                "daily_loss_limit_by_account": {k: round(float(v), 2) for k, v in self.daily_loss_limit_by_account.items()},
                "max_position_size_by_account": {k: round(float(v), 2) for k, v in self.max_position_size_by_account.items()},
                "circuit_breaker_active": bool(self.circuit_breaker_active),
                "circuit_breaker_by_account": self.circuit_breaker_by_account,
                "last_loss_time": self.last_loss_time.isoformat() if self.last_loss_time else None,
                "last_loss_time_by_account": {
                    k: v.isoformat() for k, v in self.last_loss_time_by_account.items() if v
                },
                "processed_trade_ids": list(self.processed_trade_ids)[-200:],
            }
            tmp_path = f"{RISK_STATE_FILE}.tmp"
            with open(tmp_path, "w") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, RISK_STATE_FILE)
        except Exception as e:
            logger.debug(f"Could not persist risk state: {e}")

    def _load_state(self):
        try:
            if not os.path.exists(RISK_STATE_FILE):
                return
            with open(RISK_STATE_FILE, "r") as f:
                data = json.load(f)
            today_str = get_ist_now().strftime("%Y-%m-%d")
            if data.get("date") != today_str:
                return
            self.current_daily_loss = float(data.get("current_daily_loss") or 0.0)
            self.trades_today_count = int(data.get("trades_today_count") or 0)
            self.trades_today_by_account = {str(k): int(v) for k, v in (data.get("trades_today_by_account") or {}).items()}
            self.daily_loss_by_account = {str(k): float(v) for k, v in (data.get("daily_loss_by_account") or {}).items()}
            self.daily_loss_limit_by_account = {str(k): float(v) for k, v in (data.get("daily_loss_limit_by_account") or {}).items()}
            self.max_position_size_by_account = {str(k): float(v) for k, v in (data.get("max_position_size_by_account") or {}).items()}
            self.circuit_breaker_active = bool(data.get("circuit_breaker_active", False))
            self.circuit_breaker_by_account = {str(k): bool(v) for k, v in (data.get("circuit_breaker_by_account") or {}).items()}
            if data.get("last_loss_time"):
                dt = datetime.fromisoformat(data["last_loss_time"])
                self.last_loss_time = dt if dt.tzinfo else dt.replace(tzinfo=IST)
            for k, v in (data.get("last_loss_time_by_account") or {}).items():
                if v:
                    dt = datetime.fromisoformat(v)
                    self.last_loss_time_by_account[str(k)] = dt if dt.tzinfo else dt.replace(tzinfo=IST)
            self.processed_trade_ids = set(data.get("processed_trade_ids") or [])
            logger.info(f"🛡️ [RiskEngine] Restored today's persisted risk state ({today_str}): loss=₹{self.current_daily_loss:.2f}, trades={self.trades_today_by_account}")
        except Exception as e:
            logger.debug(f"Could not restore persisted risk state: {e}")

    def _reset_if_new_day(self, now: Optional[datetime] = None) -> bool:
        """Automatically resets daily losses, trade counts, and circuit breakers at IST midnight."""
        ref_now = now or get_ist_now()
        today_str = ref_now.strftime("%Y-%m-%d")
        if getattr(self, "last_reset_date", None) != today_str:
            self.current_daily_loss = 0.0
            self.trades_today_count = 0
            self.trades_today_by_account = {}
            self.daily_loss_by_account = {}
            self.circuit_breaker_by_account = {}
            self.last_loss_time_by_account = {}
            self.last_loss_time = None
            self.circuit_breaker_active = False
            self.last_reset_date = today_str
            self._save_state()
            logger.info(f"🌅 [RiskEngine] Midnight IST rollover complete for {today_str} — counters reset to NOMINAL.")
            return True
        return False

    def sync_account_capital(self, account_id: str, available_cash: float):
        """
        Tracks independent per-account capital caps (10% daily loss limit, floored at ₹1,000)
        without clobbering other accounts' limits.
        """
        self._reset_if_new_day()
        if account_id and available_cash > 0:
            self.daily_loss_limit_by_account[account_id] = max(1000.0, round(available_cash * 0.10, 2))
            self.max_position_size_by_account[account_id] = round(available_cash * 1.00, 2)
            self._save_state()

    def sync_with_capital(self, available_cash: float):
        """
        Dynamically scales daily risk limit and max position size as capital compounds.
        - Daily Loss Limit: 10% of portfolio, floored at ₹1,000 minimum.
        - Max Single Position Size: 100% of available cash.
        """
        if available_cash > 0:
            self.daily_loss_limit = max(1000.0, round(available_cash * 0.10, 2))
            self.max_position_size = round(available_cash * 1.00, 2)

    def record_trade_entry(self, account_id: Optional[str] = None):
        """Records an executed trade count for the account and persists state."""
        acct_key = account_id or "PRIMARY"
        self.trades_today_by_account[acct_key] = int(self.trades_today_by_account.get(acct_key, 0)) + 1
        self.trades_today_count = max(self.trades_today_by_account.values()) if self.trades_today_by_account else 0
        self._save_state()

    def calculate_compounded_position_size(
        self,
        available_cash: float,
        lot_size: int,
        option_ltp: float,
        confidence: float = 70.0,
        stop_loss_pct: float = 16.0,
        max_risk_per_trade_pct: float = 0.05,
        account_id: Optional[str] = None
    ) -> Dict:
        """
        Calculates Position Sizing bounded by BOTH Exposure Cap and 5% Max Account Risk-Per-Trade:
        - High Conviction (confidence >= 80%): 50% Max Exposure Cap (never 98%)
        - Normal Setup (confidence < 80%): 35% Max Exposure Cap
        - 5% Risk-Per-Trade Cap: Lots <= (AvailableCash * 0.05) / (LotCost * |SL%|)
        - Small-Account Floor (<= ₹15,000, e.g. Doss): 1 lot permitted when affordable
        - Per-Account Drawdown Defense: If account daily loss > 0, downsize to 1 lot immediately
        """
        if available_cash <= 0 or lot_size <= 0:
            return {
                "lots": 1,
                "quantity": max(1, lot_size),
                "exposure": 0.0,
                "phase": "PRESERVATION_DEFAULT",
                "max_budget": 0.0,
                "cost_per_lot": 0.0,
                "sizing_pct": 0.35,
                "max_risk_inr": 0.0,
                "risk_per_lot_inr": 0.0,
                "estimated_trade_risk_inr": 0.0,
            }

        opt_price = max(10.0, float(option_ltp))
        cost_per_lot = opt_price * lot_size
        sl_frac = max(0.05, min(0.30, abs(float(stop_loss_pct)) / 100.0))

        is_high_conviction = confidence >= 80.0
        sizing_pct = 0.50 if is_high_conviction else 0.35
        max_risk_inr = round(available_cash * float(max_risk_per_trade_pct), 2)
        risk_per_lot_inr = round(cost_per_lot * sl_frac, 2)
        risk_budget_cap = max_risk_inr / sl_frac
        max_trade_budget = min(available_cash * sizing_pct, risk_budget_cap)

        # For smaller accounts (<= ₹15,000, like Doss), ensure 1 lot is funded when affordable
        if available_cash <= 15000.0 and cost_per_lot <= (available_cash * 0.98):
            max_trade_budget = max(max_trade_budget, cost_per_lot)

        # Per-account drawdown defense: if nursing any daily loss today, strictly 1 lot
        acct_loss = float(self.daily_loss_by_account.get(account_id, 0.0)) if account_id else float(self.current_daily_loss)
        if acct_loss > 0:
            phase = "DRAWDOWN_DEFENSE (1 Lot Cap)"
            max_allowed_lots = 1
        else:
            phase = f"RISK_CAPPED_5%_{int(sizing_pct * 100)}% ({confidence:.0f}% Conviction)"
            max_allowed_lots = max(1, int(max_trade_budget // cost_per_lot))

        raw_lots = int(max_trade_budget // cost_per_lot) if cost_per_lot > 0 else 1
        final_lots = max(1, min(max_allowed_lots, raw_lots))
        final_quantity = final_lots * lot_size
        total_exposure = round(final_quantity * opt_price, 2)
        estimated_trade_risk_inr = round(total_exposure * sl_frac, 2)

        return {
            "lots": final_lots,
            "quantity": final_quantity,
            "exposure": total_exposure,
            "phase": phase,
            "max_budget": round(max_trade_budget, 2),
            "cost_per_lot": round(cost_per_lot, 2),
            "sizing_pct": sizing_pct,
            "max_risk_inr": max_risk_inr,
            "risk_per_lot_inr": risk_per_lot_inr,
            "estimated_trade_risk_inr": estimated_trade_risk_inr,
        }

    def validate_order(self, order_details: Dict) -> Dict:
        """
        Validates if an order complies with risk rules (both global and per-account).
        """
        now = get_ist_now()
        self._reset_if_new_day(now)

        acct_id = order_details.get("account_id")

        if self.circuit_breaker_active:
            return {"allowed": False, "reason": "Circuit breaker is ACTIVE. Trading halted."}
        if acct_id and self.circuit_breaker_by_account.get(acct_id):
            return {"allowed": False, "reason": f"Account circuit breaker ACTIVE for {acct_id}. Trading halted."}
            
        if self.kill_switch.is_active():
             return {"allowed": False, "reason": "KILL SWITCH ACTIVE. ALL TRADING STOPPED."}

        # Check Cool-off Period (per-account if account_id provided, else global)
        eff_last_loss = self.last_loss_time_by_account.get(acct_id) if acct_id else self.last_loss_time
        if eff_last_loss:
            if eff_last_loss.tzinfo is None:
                eff_last_loss = eff_last_loss.replace(tzinfo=IST)
            time_since_loss = now - eff_last_loss
            if time_since_loss < self.cool_off_duration:
                remaining = self.cool_off_duration - time_since_loss
                mins = int(remaining.total_seconds() // 60)
                return {
                    "allowed": False, 
                    "reason": f"COOL-OFF ACTIVE: Revenge trade protection in effect. Re-locks in {mins}m."
                }

        # Check Daily Loss Limit (per-account isolated when account_id provided; global otherwise)
        if acct_id:
            acct_loss = float(self.daily_loss_by_account.get(acct_id, 0.0))
            acct_limit = float(self.daily_loss_limit_by_account.get(acct_id) or self.daily_loss_limit)
            if acct_loss >= acct_limit:
                return {"allowed": False, "reason": f"Daily loss limit reached for account {acct_id} (₹{acct_loss:.2f} >= ₹{acct_limit:.2f})."}
            # Only enforce global daily loss limit against combined multi-account ceiling so one account's
            # loss never falsely blocks a green sibling account.
            combined_limit = max(self.daily_loss_limit, sum(self.daily_loss_limit_by_account.values()))
            if self.current_daily_loss >= combined_limit:
                return {"allowed": False, "reason": f"Combined portfolio daily loss limit reached (₹{self.current_daily_loss:.2f} >= ₹{combined_limit:.2f})."}
        else:
            if self.current_daily_loss >= self.daily_loss_limit:
                return {"allowed": False, "reason": "Daily loss limit reached."}

        # --- Prime Intraday Entry Window & EOD Theta-Crush Block ---
        if not order_details.get("is_exit"):
            if now.hour == 9 and now.minute < 20:
                return {"allowed": False, "reason": "OPENING SPREAD GUARD: Waiting for 09:15-09:20 IST first 5m opening bar & option bid-ask spreads to normalize."}
            elif now.hour == 9 and 20 <= now.minute < 30:
                # Early Momentum / 5m Opening Range Breakout Window (09:20 - 09:30 IST)
                # Allows explosive high-conviction trend/crash moves (>= 75% confidence) once 1st 5m bar completes
                conf = float(order_details.get("confidence") or 0.0)
                is_high_conv = bool(order_details.get("is_high_conviction", False)) or (conf >= 75.0)
                if not is_high_conv:
                    return {
                        "allowed": False,
                        "reason": "OPENING RANGE CONVICTION GUARD: Early entries between 09:20-09:30 IST require high conviction (>= 75%) to prevent gap-fades."
                    }
            if (now.hour == 14 and now.minute >= 35) or now.hour >= 15:
                return {"allowed": False, "reason": "LATE-SESSION THETA GUARD: New option-buying entries blocked after 14:35 IST to avoid 3 PM institutional whipsaw & theta crush."}
            # MIDDAY LUNCH-LULL LOCKOUT (11:30 - 13:15 IST):
            # Strictly requires confidence >= 82% (never bypassed by the 75% ORB is_high_conviction flag).
            is_lunch_lull = (now.hour == 11 and now.minute >= 30) or (now.hour == 12) or (now.hour == 13 and now.minute < 15)
            if is_lunch_lull:
                conf = float(order_details.get("confidence") or 0.0)
                if conf < 82.0:
                    return {
                        "allowed": False,
                        "reason": f"MIDDAY LUNCH-LULL LOCKOUT (11:30 - 13:15 IST): Confidence {conf:.1f}% < 82.0% required during institutional volume dry-up."
                    }
            if acct_id:
                acct_trades = int(getattr(self, "trades_today_by_account", {}).get(acct_id, 0))
            else:
                acct_trades = int(getattr(self, "trades_today_count", 0))
            if acct_trades >= getattr(self, "max_trades_per_day", 2):
                return {"allowed": False, "reason": f"FEE DISCIPLINE CAP: Max daily trades ({self.max_trades_per_day}) reached for account {acct_id or 'PRIMARY'}."}

        qty = float(order_details.get("quantity") or 0)
        price = float(order_details.get("price") or 0.0)
        if qty <= 0:
            return {"allowed": False, "reason": "Order quantity must be greater than 0."}

        if order_details.get("require_live_price") and price <= 0.0:
            return {"allowed": False, "reason": "Live order rejected: verified broker LTP is 0.0 (untradable or unmapped contract)."}

        open_count = int(order_details.get("open_positions_count") or 0)
        if not order_details.get("is_exit") and open_count >= self.max_open_positions:
            return {"allowed": False, "reason": f"Max open positions limit ({self.max_open_positions}) reached."}

        order_value = qty * price
        eff_max_pos = float(order_details.get("account_max_position_size") or self.max_position_size)

        if order_value > eff_max_pos:
            return {"allowed": False, "reason": f"Order value ({order_value:.2f}) exceeds max position size ({eff_max_pos:.2f})."}

        return {"allowed": True, "reason": "Safe to proceed."}

    def update_pnl(self, realized_pnl: float, trade_id: Optional[str] = None, account_id: Optional[str] = None):
        """
        Updates the daily PnL (per-account and global), checks loss limits, and persists state.
        """
        if trade_id:
            if trade_id in self.processed_trade_ids:
                return
            self.processed_trade_ids.add(trade_id)

        now = get_ist_now()
        if realized_pnl < 0:
            loss_amt = abs(realized_pnl)
            self.current_daily_loss += loss_amt
            if account_id:
                self.daily_loss_by_account[account_id] = float(self.daily_loss_by_account.get(account_id, 0.0)) + loss_amt
            
            # Trigger Cool-off if loss > 1% of account/global max position
            ref_pos_cap = float(self.max_position_size_by_account.get(account_id, self.max_position_size)) if account_id else self.max_position_size
            if loss_amt > (ref_pos_cap * 0.01):
                self.last_loss_time = now
                if account_id:
                    self.last_loss_time_by_account[account_id] = now
                logger.warning(f"❄️ COOL-OFF TRIGGERED ({account_id or 'GLOBAL'}): Post-loss tilt protection active for 30m.")
                notifier.notify_sync(f"❄️ *COOL-OFF* (`{account_id or 'GLOBAL'}`): Post-loss protection active. New entries paused for 30m.")

        if account_id:
            acct_loss = float(self.daily_loss_by_account.get(account_id, 0.0))
            acct_limit = float(self.daily_loss_limit_by_account.get(account_id) or self.daily_loss_limit)
            if acct_loss >= acct_limit:
                self.circuit_breaker_by_account[account_id] = True
                notifier.notify_sync(f"🚫 *RISK BREACH ({account_id})*: Account Daily Loss Limit Reached (₹{acct_loss:.2f} / ₹{acct_limit:.2f}). Account Halted.")

        combined_limit = max(self.daily_loss_limit, sum(self.daily_loss_limit_by_account.values()))
        if self.current_daily_loss >= combined_limit:
            self.circuit_breaker_active = True
            notifier.notify_sync(f"🚫 *RISK BREACH*: Combined Portfolio Daily Loss Limit Reached (₹{self.current_daily_loss:.2f} / ₹{combined_limit:.2f}). Trading Halted.")

        self._save_state()

    def trigger_circuit_breaker(self, active: bool = True, reason: str = "Manual/System Trigger"):
        """
        Manually or automatically triggers/resets the circuit breaker.
        """
        self.circuit_breaker_active = active
        if not active:
            self.circuit_breaker_by_account = {}
        self._save_state()
        status = "HALTED" if active else "ACTIVE"
        notifier.notify_sync(f"⚡ *CIRCUIT BREAKER*: {status}\nReason: {reason}")
        return {"status": status, "reason": reason}

    def get_risk_status(self) -> Dict:
        """
        Returns the current status of the risk engine (auto-resetting on a new IST calendar day).
        """
        now = get_ist_now()
        self._reset_if_new_day(now)
        cool_off_active = False
        remaining_str = "0m"
        if self.last_loss_time:
            ref_loss = self.last_loss_time if self.last_loss_time.tzinfo else self.last_loss_time.replace(tzinfo=IST)
            time_since = now - ref_loss
            if time_since < self.cool_off_duration:
                cool_off_active = True
                remaining = self.cool_off_duration - time_since
                remaining_str = f"{int(remaining.total_seconds() // 60)}m"

        remaining_loss = max(0.0, round(self.daily_loss_limit - self.current_daily_loss, 2))
        return {
            "daily_loss_limit": self.daily_loss_limit,
            "current_daily_loss": round(self.current_daily_loss, 2),
            "remaining_loss_allowance": remaining_loss,
            "daily_loss_by_account": {k: round(v, 2) for k, v in self.daily_loss_by_account.items()},
            "daily_loss_limit_by_account": {k: round(v, 2) for k, v in self.daily_loss_limit_by_account.items()},
            "trades_today_by_account": dict(self.trades_today_by_account),
            "circuit_breaker_status": "HALTED" if self.circuit_breaker_active else "NOMINAL",
            "max_position_size": self.max_position_size,
            "max_open_positions": self.max_open_positions,
            "cool_off_active": cool_off_active,
            "cool_off_remaining": remaining_str
        }

