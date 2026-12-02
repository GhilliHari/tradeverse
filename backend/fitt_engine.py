"""
Tradeverse FITT Dynamic Strategy Matrix Engine (SHADOW / OBSERVATORY ONLY)
==========================================================================
Applies the FITT (Frequency, Intensity, Time, Type) adaptive optimization framework
to Indian Index F&O trading across NIFTY, BANKNIFTY, FINNIFTY, and MIDCPNIFTY.

Design Guarantees:
1. STRICTLY SHADOW / OBSERVATORY ONLY: Never invokes live broker order placement,
   never mutates live positions or live RiskEngine limits.
2. ALL PARAMETERS DYNAMIC: Frequency (trades/day, cool-off, house-money unlocks),
   Intensity (Kelly capital %, winner pyramiding, deload), Time (session window,
   DTE-adaptive max hold, stall exit), Type (10 single-leg & multi-leg structures),
   Stop-Loss (ATR/VIX calibrated), Multi-Stage Trailing Stop-Loss (TSL), Target 1/2,
   R:R Ratio, and Win-Rate vs. R:R Expectancy Matrix (Bayesian empirical updating).
3. ACCOUNT-AWARE CAPITAL PHYSICS: Independently evaluates and shadow-tracks both
   Doss (small-cap single-leg + defined-risk debit spreads) and Daya (full 10-strategy
   library including hedged credit spreads, Iron Condor, Iron Fly, and 1x2 Ratio Backspread).
4. REALISTIC NSE F&O COST MODEL: Deducts ₹20/order brokerage + STT + exchange/SEBI/GST
   per leg and enforces a 4x round-trip fee expectancy gate before shadow entry.
"""

from __future__ import annotations

import json
import math
import logging
import uuid
from dataclasses import dataclass, asdict, field
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

logger = logging.getLogger("FITTEngine")

IST = ZoneInfo("Asia/Kolkata")
EXECUTION_MODE = "SHADOW_OBSERVATORY"  # Hard safety guard — never live orders

# 2026 SEBI NSE Index F&O Specs
INDEX_SPECS: Dict[str, Dict[str, Any]] = {
    "NIFTY": {"lot": 65, "step": 50, "expiry_weekday": 1, "weekly": True},
    "BANKNIFTY": {"lot": 30, "step": 100, "expiry_weekday": 1, "weekly": False},
    "FINNIFTY": {"lot": 60, "step": 50, "expiry_weekday": 1, "weekly": False},
    "MIDCPNIFTY": {"lot": 120, "step": 25, "expiry_weekday": 1, "weekly": False},
}

# Default Shadow Accounts matching live capital structure
DEFAULT_SHADOW_ACCOUNTS: Dict[str, Dict[str, Any]] = {
    "DOSS_SHADOW": {"account_id": "AACB779182", "name": "Doss (Shadow)", "capital": 10629.0, "daily_loss_pct": 0.10},
    "DAYA_SHADOW": {"account_id": "AACN642714", "name": "Daya (Shadow)", "capital": 50000.0, "daily_loss_pct": 0.10},
}

# All 10 Distinct Option Strategy Archetypes (Single-Leg + Multi-Leg Hybrid)
STRATEGY_LIBRARY: Dict[str, Dict[str, Any]] = {
    "ITM_MOMENTUM_BUY": {
        "name": "Slight-ITM Trend Momentum Buy",
        "category": "SINGLE_LEG_DIRECTIONAL",
        "legs_count": 1,
        "min_capital_inr": 4500.0,
        "theta_profile": "LOW_DECAY_LONG_DELTA",
        "delta_target": 0.62,
        "prior_win_rate": 0.56,
        "base_rr": 2.4,
        "base_sl_pct": -14.0,
        "base_hold_mins": 50,
        "ideal_regimes": ["TREND_EXPANSION", "EARLY_ORB_SPRINT"],
        "entry_style": "PULLBACK_LIMIT_CHASE",
        "supports_pyramiding": True,
    },
    "ATM_BREAKOUT_BUY": {
        "name": "ATM Momentum Breakout Buy",
        "category": "SINGLE_LEG_DIRECTIONAL",
        "legs_count": 1,
        "min_capital_inr": 3500.0,
        "theta_profile": "MODERATE_DECAY_GAMMA",
        "delta_target": 0.50,
        "prior_win_rate": 0.52,
        "base_rr": 2.6,
        "base_sl_pct": -15.0,
        "base_hold_mins": 40,
        "ideal_regimes": ["TREND_EXPANSION", "EARLY_ORB_SPRINT", "SQUEEZE_BREAKOUT"],
        "entry_style": "BREAKOUT_LIMIT_CHASE",
        "supports_pyramiding": True,
    },
    "OTM_GAMMA_BOOSTER": {
        "name": "0DTE/1DTE OTM Gamma-Squeeze Booster",
        "category": "SINGLE_LEG_CONVEX",
        "legs_count": 1,
        "min_capital_inr": 2000.0,
        "theta_profile": "HIGH_GAMMA_ASYMMETRIC",
        "delta_target": 0.30,
        "prior_win_rate": 0.36,
        "base_rr": 4.2,
        "base_sl_pct": -20.0,
        "base_hold_mins": 22,
        "ideal_regimes": ["TREND_EXPANSION", "EXPIRY_GAMMA_PIN", "SQUEEZE_BREAKOUT"],
        "entry_style": "FAST_GAMMA_SNIPER",
        "supports_pyramiding": False,
    },
    "GEX_VWAP_MEAN_REVERT": {
        "name": "GEX-Wall / VWAP Mean-Reversion Scalp",
        "category": "SINGLE_LEG_MEAN_REVERSION",
        "legs_count": 1,
        "min_capital_inr": 3500.0,
        "theta_profile": "QUICK_SCALP_REVERSION",
        "delta_target": 0.50,
        "prior_win_rate": 0.64,
        "base_rr": 1.6,
        "base_sl_pct": -11.0,
        "base_hold_mins": 18,
        "ideal_regimes": ["RANGE_MEAN_REVERT", "LUNCH_THETA_LULL", "HIGH_IV_VOLATILE"],
        "entry_style": "EXTREME_FADE_LIMIT",
        "supports_pyramiding": False,
    },
    "DIRECTIONAL_DEBIT_SPREAD": {
        "name": "Bull Call / Bear Put Debit Spread",
        "category": "MULTILEG_DEBIT_SPREAD",
        "legs_count": 2,
        "min_capital_inr": 3000.0,
        "theta_profile": "THETA_SHIELDED_DIRECTIONAL",
        "delta_target": 0.30,
        "prior_win_rate": 0.58,
        "base_rr": 1.9,
        "base_sl_pct": -22.0,
        "base_hold_mins": 55,
        "ideal_regimes": ["TREND_EXPANSION", "HIGH_IV_VOLATILE", "LUNCH_THETA_LULL"],
        "entry_style": "BASKET_LONG_FIRST",
        "supports_pyramiding": True,
    },
    "LONG_VOL_STRANGLE": {
        "name": "Long Volatility Squeeze Strangle",
        "category": "MULTILEG_LONG_VOL",
        "legs_count": 2,
        "min_capital_inr": 6500.0,
        "theta_profile": "LONG_VEGA_GAMMA_EXPANSION",
        "delta_target": 0.35,
        "prior_win_rate": 0.42,
        "base_rr": 3.0,
        "base_sl_pct": -18.0,
        "base_hold_mins": 35,
        "ideal_regimes": ["SQUEEZE_BREAKOUT", "EARLY_ORB_SPRINT"],
        "entry_style": "SQUEEZE_DUAL_LEG_LIMIT",
        "supports_pyramiding": False,
    },
    "CREDIT_SPREAD_INCOME": {
        "name": "Bull Put / Bear Call Credit Spread",
        "category": "MULTILEG_CREDIT_SPREAD",
        "legs_count": 2,
        "min_capital_inr": 36000.0,
        "theta_profile": "POSITIVE_THETA_DIRECTIONAL",
        "delta_target": -0.25,
        "prior_win_rate": 0.72,
        "base_rr": 1.25,
        "base_sl_pct": -32.0,  # % of credit collected (risk-managed)
        "base_hold_mins": 75,
        "ideal_regimes": ["RANGE_MEAN_REVERT", "HIGH_IV_VOLATILE", "TREND_EXPANSION"],
        "entry_style": "SEBI_HEDGE_WING_FIRST",
        "supports_pyramiding": False,
    },
    "IRON_CONDOR_THETA": {
        "name": "Delta-Neutral Iron Condor Harvester",
        "category": "MULTILEG_NEUTRAL_THETA",
        "legs_count": 4,
        "min_capital_inr": 40000.0,
        "theta_profile": "POSITIVE_THETA_NEUTRAL",
        "delta_target": 0.0,
        "prior_win_rate": 0.75,
        "base_rr": 1.15,
        "base_sl_pct": -30.0,
        "base_hold_mins": 90,
        "ideal_regimes": ["RANGE_MEAN_REVERT", "LUNCH_THETA_LULL", "HIGH_IV_VOLATILE"],
        "entry_style": "SEBI_WINGS_FIRST_4LEG",
        "supports_pyramiding": False,
    },
    "IRON_FLY_PIN": {
        "name": "Expiry Max-Pain Iron Fly Pin",
        "category": "MULTILEG_PIN_THETA",
        "legs_count": 4,
        "min_capital_inr": 42000.0,
        "theta_profile": "MAX_THETA_EXPIRY_PIN",
        "delta_target": 0.0,
        "prior_win_rate": 0.68,
        "base_rr": 1.45,
        "base_sl_pct": -28.0,
        "base_hold_mins": 60,
        "ideal_regimes": ["EXPIRY_GAMMA_PIN", "LUNCH_THETA_LULL"],
        "entry_style": "SEBI_WINGS_FIRST_ATM_PIN",
        "supports_pyramiding": False,
    },
    "RATIO_BACKSPREAD_CONVEX": {
        "name": "1x2 Convex Ratio Backspread",
        "category": "MULTILEG_CONVEX_TAIL",
        "legs_count": 3,
        "min_capital_inr": 38000.0,
        "theta_profile": "TAIL_CONVEXITY_EXPLOSION",
        "delta_target": 0.40,
        "prior_win_rate": 0.38,
        "base_rr": 4.5,
        "base_sl_pct": -22.0,
        "base_hold_mins": 50,
        "ideal_regimes": ["TREND_EXPANSION", "SQUEEZE_BREAKOUT", "HIGH_IV_VOLATILE"],
        "entry_style": "SEBI_LONG_2X_FIRST",
        "supports_pyramiding": False,
    },
}

# Frequency Tempo Tiers (5 modes)
FREQUENCY_MODES: Dict[str, Dict[str, Any]] = {
    "REST_RECOVERY": {"max_trades_day": 0, "cool_off_mins": 30, "min_ev_fee_multiple": 99.0, "house_money_bonus": 0},
    "SNIPER_SELECTIVE": {"max_trades_day": 2, "cool_off_mins": 12, "min_ev_fee_multiple": 4.5, "house_money_bonus": 1},
    "ACTIVE_ROTATION": {"max_trades_day": 5, "cool_off_mins": 6, "min_ev_fee_multiple": 4.0, "house_money_bonus": 2},
    "HIGH_VELOCITY_SCALP": {"max_trades_day": 8, "cool_off_mins": 3, "min_ev_fee_multiple": 4.0, "house_money_bonus": 3},
    "COMPOUND_RUNNER": {"max_trades_day": 10, "cool_off_mins": 4, "min_ev_fee_multiple": 3.8, "house_money_bonus": 4},
}

# Intensity Tiers (5 modes)
INTENSITY_MODES: Dict[str, Dict[str, Any]] = {
    "MICRO_PROBE": {"base_capital_pct": 0.22, "kelly_cap": 0.25, "pyramid_add_pct": 0.0},
    "DEFENSIVE_DELOAD": {"base_capital_pct": 0.35, "kelly_cap": 0.35, "pyramid_add_pct": 0.0},
    "STANDARD_BALANCED": {"base_capital_pct": 0.55, "kelly_cap": 0.55, "pyramid_add_pct": 0.20},
    "HIGH_CONVICTION": {"base_capital_pct": 0.78, "kelly_cap": 0.80, "pyramid_add_pct": 0.15},
    "PYRAMID_MAX": {"base_capital_pct": 0.50, "kelly_cap": 0.95, "pyramid_add_pct": 0.45},
}

# Time Session Windows (6 modes)
TIME_WINDOWS: Dict[str, Dict[str, Any]] = {
    "ORB_SPRINT": {"start": (9, 20), "end": (9, 45), "hold_mult": 0.75, "sl_mult": 1.10, "rr_mult": 1.15},
    "MORNING_TREND": {"start": (9, 45), "end": (11, 30), "hold_mult": 1.15, "sl_mult": 1.00, "rr_mult": 1.10},
    "LUNCH_HARVEST": {"start": (11, 30), "end": (13, 15), "hold_mult": 1.25, "sl_mult": 0.85, "rr_mult": 0.85},
    "POWER_HOUR_GAMMA": {"start": (13, 15), "end": (14, 35), "hold_mult": 0.80, "sl_mult": 0.95, "rr_mult": 1.25},
    "LATE_PIN_SCALP": {"start": (14, 35), "end": (15, 15), "hold_mult": 0.45, "sl_mult": 0.80, "rr_mult": 0.90},
    "OFF_HOURS": {"start": (15, 15), "end": (9, 20), "hold_mult": 0.50, "sl_mult": 1.00, "rr_mult": 1.00},
}


def _ist_now() -> datetime:
    return datetime.now(IST)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _bsm_option_price(spot: float, strike: float, dte_days: float, vix_pct: float, opt_type: str) -> float:
    """Fast Black-Scholes-Merton theoretical option price for shadow simulation valuation."""
    if spot <= 0 or strike <= 0:
        return 10.0
    T = max(0.05, float(dte_days)) / 365.0
    sigma = max(0.08, float(vix_pct) / 100.0)
    r = 0.07
    sqrt_t = math.sqrt(T)
    d1 = (math.log(spot / strike) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    if opt_type.upper() == "CE":
        price = spot * _norm_cdf(d1) - strike * math.exp(-r * T) * _norm_cdf(d2)
    else:
        price = strike * math.exp(-r * T) * _norm_cdf(-d2) - spot * _norm_cdf(-d1)
    return round(max(1.5, price), 2)


def _estimate_nse_fno_roundtrip_fees(legs_count: int, turnover_inr: float) -> float:
    """
    Realistic Angel One + NSE F&O round-trip fee estimator:
    - Brokerage: ₹20 per executed order leg x 2 (entry + exit)
    - STT (0.1% on sell side option premium), NSE txn (~0.053%), SEBI, Stamp, 18% GST
    """
    brokerage = 20.0 * max(1, legs_count) * 2.0
    statutory = max(0.0, turnover_inr) * 0.0018
    gst = (brokerage + (turnover_inr * 0.00055)) * 0.18
    return round(brokerage + statutory + gst, 2)


def _compute_dte_days(symbol: str, now_ist: datetime) -> float:
    """Computes approximate calendar DTE based on 2026 SEBI Tuesday expiry rules."""
    spec = INDEX_SPECS.get(symbol.upper(), INDEX_SPECS["NIFTY"])
    weekday = now_ist.weekday()  # Mon=0, Tue=1, ...
    if spec.get("weekly", False):
        days_ahead = (spec["expiry_weekday"] - weekday) % 7
        if days_ahead == 0:
            # Intraday fraction remaining on 0DTE expiry day
            mins_left = max(15.0, (15 * 60 + 30) - (now_ist.hour * 60 + now_ist.minute))
            return round(mins_left / (6.25 * 60.0), 3)
        return float(days_ahead)
    # Monthly last-Tuesday expiry approximation
    next_month = (now_ist.replace(day=28) + timedelta(days=4)).replace(day=1)
    last_day = next_month - timedelta(days=1)
    while last_day.weekday() != 1:
        last_day -= timedelta(days=1)
    delta_days = (last_day.date() - now_ist.date()).days
    if delta_days <= 0:
        return 0.5
    return float(delta_days)


@dataclass
class MarketTelemetry:
    symbol: str
    timestamp: str
    spot_price: float
    vix: float = 15.0
    iv_percentile: float = 40.0
    atr_pct: float = 0.25          # 5m ATR as % of spot
    adx: float = 22.0              # Trend strength proxy (0-60)
    ema_slope_pct: float = 0.0     # (EMA9 - EMA21) / Spot * 100
    vwap_distance_pct: float = 0.0 # (Spot - VWAP) / VWAP * 100
    vwap_crosses_today: int = 2    # High count => choppy range
    rsi: float = 50.0
    bb_squeeze_ratio: float = 1.0  # < 0.72 => compression squeeze
    orb_width_vs_atr: float = 1.0  # > 1.4 => expansion; < 0.7 => tight range
    pcr: float = 1.0
    call_wall: float = 0.0
    put_wall: float = 0.0
    bias: str = "NEUTRAL"          # BULLISH, BEARISH, NEUTRAL
    signal_confidence: float = 0.55
    dte_days: float = 3.0
    constituent_alignment: float = 0.0  # -1.0 to +1.0
    futures_basis_pct: float = 0.15


@dataclass
class DynamicRiskRewardSpec:
    sl_pct: float
    target_1_pct: float
    target_2_pct: float
    scale_out_ratio: float
    rr_ratio: float
    expected_win_rate: float
    breakeven_win_rate: float
    edge_margin_pct: float
    expectancy_r: float
    kelly_fraction: float
    tsl_breakeven_trigger_pct: float
    tsl_breakeven_lock_pct: float
    tsl_stage1_trigger_pct: float
    tsl_stage1_gap_pct: float
    tsl_stage2_trigger_pct: float
    tsl_stage2_gap_pct: float
    tsl_stage3_trigger_pct: float
    tsl_stage3_gap_pct: float
    max_hold_minutes: int
    stall_exit_minutes: int


@dataclass
class FITTShadowTrade:
    trade_id: str
    account_key: str
    account_name: str
    symbol: str
    strategy_type: str
    strategy_name: str
    category: str
    direction: str                  # BULLISH, BEARISH, NEUTRAL
    regime: str
    time_window: str
    frequency_mode: str
    intensity_mode: str
    entry_timestamp: str
    entry_spot: float
    entry_vix: float
    dte_days: float
    legs: List[Dict[str, Any]]
    lot_size: int
    lots: int
    capital_deployed_inr: float
    margin_required_inr: float
    entry_net_value: float          # Net debit (>0) or net credit (>0) per unit
    is_credit_strategy: bool
    estimated_fees_inr: float
    rr_spec: Dict[str, Any]
    pyramid_allowed: bool = False
    pyramided: bool = False
    target_1_scaled: bool = False
    remaining_ratio: float = 1.0
    realized_partial_pnl_inr: float = 0.0
    peak_pnl_pct: float = 0.0
    worst_pnl_pct: float = 0.0
    active_sl_pct: float = -15.0
    status: str = "OPEN"            # OPEN, CLOSED
    exit_timestamp: Optional[str] = None
    exit_spot: Optional[float] = None
    exit_reason: Optional[str] = None
    gross_pnl_inr: float = 0.0
    net_pnl_inr: float = 0.0
    net_pnl_pct: float = 0.0
    realized_r: float = 0.0
    holding_minutes: float = 0.0


class FITTStrategyEngine:
    """
    Exponential FITT (Frequency x Intensity x Time x Type) Dynamic Strategy Router
    & Shadow Observatory Evaluator.
    """

    def __init__(self, data_dir: Optional[str] = None):
        base = Path(data_dir) if data_dir else (Path(__file__).resolve().parent / "observatory_data")
        self.data_dir = base
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.execution_mode = EXECUTION_MODE
        self.empirical_stats: Dict[str, Dict[str, float]] = {}
        self.open_shadow_trades: Dict[str, FITTShadowTrade] = {}
        self.completed_shadow_trades: List[FITTShadowTrade] = []
        self.account_daily_state: Dict[str, Dict[str, Any]] = {}
        self._load_today_state()
        self._load_historical_empirical_stats()

    # ------------------------------------------------------------------
    # 1. Session & Regime Classification
    # ------------------------------------------------------------------
    def get_time_window(self, now_ist: Optional[datetime] = None) -> str:
        dt = now_ist or _ist_now()
        t = dt.time()
        if time(9, 20) <= t < time(9, 45):
            return "ORB_SPRINT"
        if time(9, 45) <= t < time(11, 30):
            return "MORNING_TREND"
        if time(11, 30) <= t < time(13, 15):
            return "LUNCH_HARVEST"
        if time(13, 15) <= t < time(14, 35):
            return "POWER_HOUR_GAMMA"
        if time(14, 35) <= t <= time(15, 15):
            return "LATE_PIN_SCALP"
        return "OFF_HOURS"

    def classify_regime(self, tel: MarketTelemetry, now_ist: Optional[datetime] = None) -> Dict[str, Any]:
        """Objective intraday regime classification driving all 4 FITT pillars."""
        tw = self.get_time_window(now_ist)
        abs_slope = abs(tel.ema_slope_pct)
        abs_vwap = abs(tel.vwap_distance_pct)

        if tw == "ORB_SPRINT" and (tel.adx >= 20 or abs_slope >= 0.08):
            regime = "EARLY_ORB_SPRINT"
        elif tel.bb_squeeze_ratio <= 0.72 and tel.adx < 22:
            regime = "SQUEEZE_BREAKOUT"
        elif tel.dte_days <= 1.0 and tw in ("POWER_HOUR_GAMMA", "LATE_PIN_SCALP") and abs_slope < 0.06:
            regime = "EXPIRY_GAMMA_PIN"
        elif tel.vix >= 18.5 or tel.iv_percentile >= 75.0:
            regime = "HIGH_IV_VOLATILE"
        elif tel.adx >= 26.0 and abs_slope >= 0.07 and tel.vwap_crosses_today <= 3:
            regime = "TREND_EXPANSION"
        elif tw == "LUNCH_HARVEST" and tel.adx < 22.0:
            regime = "LUNCH_THETA_LULL"
        elif tel.vwap_crosses_today >= 6 and tel.adx < 16.0 and tel.signal_confidence < 0.62:
            regime = "WHIPSAW_REST"
        elif tel.adx < 22.0 or abs_vwap <= 0.35:
            regime = "RANGE_MEAN_REVERT"
        else:
            regime = "TREND_EXPANSION" if abs_slope >= 0.06 else "RANGE_MEAN_REVERT"

        return {
            "regime": regime,
            "time_window": tw,
            "volatility_state": "HIGH" if tel.vix >= 18.0 else ("LOW" if tel.vix <= 12.5 else "NORMAL"),
            "trend_strength": round(tel.adx, 2),
            "is_expiry_window": tel.dte_days <= 1.0,
        }

    # ------------------------------------------------------------------
    # 2. Dynamic Frequency & Intensity Resolution
    # ------------------------------------------------------------------
    def resolve_frequency_mode(
        self,
        regime: str,
        time_window: str,
        account_pnl_pct: float = 0.0,
        loss_streak: int = 0,
    ) -> Dict[str, Any]:
        if regime == "WHIPSAW_REST" or loss_streak >= 3:
            mode_key = "REST_RECOVERY"
        elif account_pnl_pct >= 5.0 and regime in ("TREND_EXPANSION", "EARLY_ORB_SPRINT", "SQUEEZE_BREAKOUT"):
            mode_key = "COMPOUND_RUNNER"
        elif regime in ("RANGE_MEAN_REVERT", "EXPIRY_GAMMA_PIN") and time_window in ("MORNING_TREND", "POWER_HOUR_GAMMA"):
            mode_key = "HIGH_VELOCITY_SCALP"
        elif regime in ("TREND_EXPANSION", "EARLY_ORB_SPRINT", "LUNCH_THETA_LULL", "SQUEEZE_BREAKOUT"):
            mode_key = "ACTIVE_ROTATION"
        else:
            mode_key = "SNIPER_SELECTIVE"

        spec = dict(FREQUENCY_MODES[mode_key])
        bonus = spec["house_money_bonus"] if account_pnl_pct >= 5.0 else 0
        eff_max_trades = max(0, spec["max_trades_day"] + bonus - (1 if loss_streak == 2 else 0))
        return {
            "frequency_mode": mode_key,
            "max_trades_day": eff_max_trades,
            "cool_off_mins": spec["cool_off_mins"] + (5 * loss_streak),
            "min_ev_fee_multiple": spec["min_ev_fee_multiple"],
            "house_money_unlocked": account_pnl_pct >= 5.0,
        }

    def resolve_intensity_mode(
        self,
        confidence: float,
        expectancy_r: float,
        kelly_fraction: float,
        account_pnl_pct: float = 0.0,
        loss_streak: int = 0,
        supports_pyramiding: bool = False,
    ) -> Dict[str, Any]:
        # Automatic multi-day / intraday deload after losses
        if loss_streak >= 2 or account_pnl_pct <= -4.0:
            mode_key = "DEFENSIVE_DELOAD"
        elif confidence >= 0.80 and expectancy_r >= 0.35 and supports_pyramiding:
            mode_key = "PYRAMID_MAX"
        elif confidence >= 0.76 and expectancy_r >= 0.25:
            mode_key = "HIGH_CONVICTION"
        elif confidence >= 0.65 and expectancy_r >= 0.12:
            mode_key = "STANDARD_BALANCED"
        else:
            mode_key = "MICRO_PROBE"

        spec = dict(INTENSITY_MODES[mode_key])
        # Blend Fractional Kelly (half-Kelly bounded cleanly) with base intensity
        half_kelly = max(0.15, min(spec["kelly_cap"], kelly_fraction * 0.50)) if kelly_fraction > 0 else spec["base_capital_pct"]
        eff_capital_pct = round(min(spec["kelly_cap"], max(0.18, 0.55 * spec["base_capital_pct"] + 0.45 * half_kelly)), 3)

        # Deload multiplier if currently red today
        if account_pnl_pct < -2.0:
            eff_capital_pct = round(max(0.18, eff_capital_pct * 0.65), 3)

        return {
            "intensity_mode": mode_key,
            "initial_capital_pct": eff_capital_pct,
            "pyramid_allowed": supports_pyramiding and spec["pyramid_add_pct"] > 0 and loss_streak == 0,
            "pyramid_add_pct": spec["pyramid_add_pct"] if supports_pyramiding else 0.0,
            "pyramid_trigger_pct": 12.0,
            "deload_active": loss_streak >= 2 or account_pnl_pct <= -4.0,
        }

    # ------------------------------------------------------------------
    # 3. Dynamic SL, Multi-Stage TSL, Entry/Exit & Win-Rate vs R:R Matrix
    # ------------------------------------------------------------------
    def _get_bayesian_win_rate_and_rr(
        self,
        strategy_type: str,
        regime: str,
        tel: MarketTelemetry,
    ) -> Tuple[float, float]:
        """
        Blends strategy prior Win-Rate & R:R with live empirical Observatory outcomes
        via Beta-Binomial / shrinkage updating, modulated by live signal confidence,
        regime fit, constituent alignment, and VIX/DTE.
        """
        meta = STRATEGY_LIBRARY[strategy_type]
        prior_wr = float(meta["prior_win_rate"])
        prior_rr = float(meta["base_rr"])

        # Regime compatibility boost / penalty
        if regime in meta["ideal_regimes"]:
            prior_wr = min(0.84, prior_wr + 0.05)
            prior_rr = round(prior_rr * 1.12, 2)
        else:
            prior_wr = max(0.24, prior_wr - 0.06)
            prior_rr = round(prior_rr * 0.88, 2)

        # Confidence & constituent alignment modulation
        conf_delta = (float(tel.signal_confidence) - 0.60) * 0.25
        align_delta = abs(float(tel.constituent_alignment)) * 0.04 if "DIRECTIONAL" in meta["category"] else 0.0
        adj_wr = max(0.22, min(0.85, prior_wr + conf_delta + align_delta))

        # Empirical Bayesian blend if shadow trades exist for this (strategy, regime)
        key = f"{strategy_type}|{regime}"
        emp = self.empirical_stats.get(key) or self.empirical_stats.get(strategy_type)
        if emp and emp.get("count", 0) >= 3:
            n = float(emp["count"])
            prior_weight = 8.0
            emp_wr = float(emp.get("win_rate", adj_wr))
            emp_rr = float(emp.get("avg_rr", prior_rr))
            adj_wr = (prior_weight * adj_wr + n * emp_wr) / (prior_weight + n)
            if emp_rr > 0.3:
                prior_rr = (prior_weight * prior_rr + n * emp_rr) / (prior_weight + n)

        return round(adj_wr, 4), round(max(0.75, min(6.5, prior_rr)), 2)

    def build_dynamic_rr_and_tsl(
        self,
        strategy_type: str,
        regime: str,
        time_window: str,
        tel: MarketTelemetry,
    ) -> DynamicRiskRewardSpec:
        """
        Dynamically synthesizes SL, Target-1, Target-2, R:R ratio, multi-stage TSL,
        hold duration, stall exit, and Win-Rate vs. R:R Expectancy/Kelly metrics.
        """
        meta = STRATEGY_LIBRARY[strategy_type]
        tw_cfg = TIME_WINDOWS.get(time_window, TIME_WINDOWS["MORNING_TREND"])

        # 1. Dynamic SL calibrated to 5m ATR%, VIX, time window, and DTE
        vix_mult = max(0.82, min(1.30, tel.vix / 15.0))
        atr_mult = max(0.85, min(1.30, tel.atr_pct / 0.25)) if tel.atr_pct > 0 else 1.0
        dte_sl_mult = 1.15 if tel.dte_days <= 1.0 else 1.0
        raw_sl = float(meta["base_sl_pct"]) * vix_mult * (0.6 + 0.4 * atr_mult) * tw_cfg["sl_mult"] * dte_sl_mult

        is_credit = meta["category"] in ("MULTILEG_CREDIT_SPREAD", "MULTILEG_NEUTRAL_THETA", "MULTILEG_PIN_THETA")
        if is_credit:
            sl_pct = -round(min(45.0, max(18.0, abs(raw_sl))), 1)
        else:
            sl_pct = -round(min(26.0, max(8.0, abs(raw_sl))), 1)

        # 2. Dynamic Win-Rate vs R:R Optimization
        exp_wr, base_rr = self._get_bayesian_win_rate_and_rr(strategy_type, regime, tel)
        dyn_rr = round(max(0.90, min(6.0, base_rr * tw_cfg["rr_mult"] * (1.12 if tel.dte_days <= 1.0 and not is_credit else 1.0))), 2)

        # Enforce positive Win-Rate vs R:R equilibrium: if WR is lower, require higher R:R!
        breakeven_wr = round(1.0 / (1.0 + dyn_rr), 4)
        if exp_wr <= breakeven_wr + 0.03 and not is_credit:
            # Dynamically widen R:R target to restore positive expectancy when WR is modest
            min_needed_rr = round(((1.0 - exp_wr) / max(0.15, exp_wr)) * 1.25, 2)
            dyn_rr = min(6.0, max(dyn_rr, min_needed_rr))
            breakeven_wr = round(1.0 / (1.0 + dyn_rr), 4)

        # 3. Dynamic Target 1 & Target 2 derived directly from |SL| * R:R
        abs_sl = abs(sl_pct)
        if is_credit:
            # For credit strategies, profits are % of max credit collected (capped at 85% before pin risk)
            target_2_pct = round(min(82.0, max(32.0, abs_sl * dyn_rr)), 1)
            target_1_pct = round(min(target_2_pct * 0.60, 48.0), 1)
            scale_out_ratio = 0.50
        else:
            target_2_pct = round(min(140.0, max(18.0, abs_sl * dyn_rr)), 1)
            target_1_pct = round(max(12.0, min(target_2_pct * 0.45, abs_sl * 1.45)), 1)
            scale_out_ratio = 0.50 if dyn_rr >= 2.0 else 0.40

        # 4. Dynamic Multi-Stage Trailing Stop-Loss (TSL) Ladder
        be_trigger = round(max(8.0, target_1_pct * 0.62), 1)
        be_lock = 2.0 if not is_credit else 5.0
        st1_trigger = round(target_1_pct, 1)
        st1_gap = round(max(5.0, abs_sl * (0.55 if is_credit else 0.65)), 1)
        st2_trigger = round(target_1_pct + (target_2_pct - target_1_pct) * 0.45, 1)
        st2_gap = round(max(6.0, abs_sl * (0.65 if is_credit else 0.80)), 1)
        st3_trigger = round(target_1_pct + (target_2_pct - target_1_pct) * 0.78, 1)
        st3_gap = round(max(7.0, abs_sl * (0.75 if is_credit else 0.95)), 1)

        # 5. Dynamic Time-Stop & Stall Exit
        dte_hold_mult = 0.65 if (tel.dte_days <= 1.0 and not is_credit) else 1.0
        max_hold_mins = int(max(8, min(120, round(meta["base_hold_mins"] * tw_cfg["hold_mult"] * dte_hold_mult))))
        stall_exit_mins = int(max(6, round(max_hold_mins * 0.45)))

        # 6. Expectancy (in R-multiples) & Kelly Fraction
        expectancy_r = round((exp_wr * dyn_rr) - (1.0 - exp_wr), 4)
        kelly = round(max(0.0, expectancy_r / max(0.5, dyn_rr)), 4)
        edge_margin_pct = round((exp_wr - breakeven_wr) * 100.0, 2)

        return DynamicRiskRewardSpec(
            sl_pct=sl_pct,
            target_1_pct=target_1_pct,
            target_2_pct=target_2_pct,
            scale_out_ratio=scale_out_ratio,
            rr_ratio=dyn_rr,
            expected_win_rate=exp_wr,
            breakeven_win_rate=breakeven_wr,
            edge_margin_pct=edge_margin_pct,
            expectancy_r=expectancy_r,
            kelly_fraction=kelly,
            tsl_breakeven_trigger_pct=be_trigger,
            tsl_breakeven_lock_pct=be_lock,
            tsl_stage1_trigger_pct=st1_trigger,
            tsl_stage1_gap_pct=st1_gap,
            tsl_stage2_trigger_pct=st2_trigger,
            tsl_stage2_gap_pct=st2_gap,
            tsl_stage3_trigger_pct=st3_trigger,
            tsl_stage3_gap_pct=st3_gap,
            max_hold_minutes=max_hold_mins,
            stall_exit_minutes=stall_exit_mins,
        )

    # ------------------------------------------------------------------
    # 4. Option Structure & Leg Pricing Across All 10 Types
    # ------------------------------------------------------------------
    def _construct_strategy_legs(
        self,
        strategy_type: str,
        tel: MarketTelemetry,
    ) -> Dict[str, Any]:
        """Constructs exact NFO option legs, direction, debit/credit pricing, and margin."""
        sym = tel.symbol.upper()
        spec = INDEX_SPECS.get(sym, INDEX_SPECS["NIFTY"])
        step = int(spec["step"])
        lot = int(spec["lot"])
        spot = float(tel.spot_price)
        atm = int(round(spot / step) * step)
        vix = float(tel.vix)
        dte = float(tel.dte_days)

        # Determine directional bias (Mean-Reversion fades extended VWAP/RSI; others follow trend)
        if strategy_type == "GEX_VWAP_MEAN_REVERT":
            if tel.vwap_distance_pct > 0.20 or tel.rsi >= 62:
                direction = "BEARISH"
            elif tel.vwap_distance_pct < -0.20 or tel.rsi <= 38:
                direction = "BULLISH"
            else:
                direction = "BEARISH" if tel.bias == "BULLISH" else "BULLISH"
        elif strategy_type in ("LONG_VOL_STRANGLE", "IRON_CONDOR_THETA", "IRON_FLY_PIN"):
            direction = "NEUTRAL"
        else:
            if tel.bias in ("BULLISH", "BEARISH"):
                direction = tel.bias
            else:
                direction = "BULLISH" if tel.ema_slope_pct >= 0 else "BEARISH"

        legs: List[Dict[str, Any]] = []
        is_credit = False
        margin_per_lot = 0.0

        def add_leg(side: str, strike: int, opt_type: str, ratio: int = 1, role: str = "CORE"):
            prem = _bsm_option_price(spot, strike, dte, vix, opt_type)
            legs.append({
                "side": side,
                "strike": int(strike),
                "option_type": opt_type,
                "ratio": int(ratio),
                "entry_price": prem,
                "role": role,
                "tradingsymbol": f"{sym}{int(strike)}{opt_type}",
            })

        if strategy_type == "ITM_MOMENTUM_BUY":
            opt = "CE" if direction == "BULLISH" else "PE"
            k = (atm - step) if opt == "CE" else (atm + step)
            add_leg("BUY", k, opt, 1, "ITM_CORE")
            net_val = legs[0]["entry_price"]
            margin_per_lot = net_val * lot

        elif strategy_type == "ATM_BREAKOUT_BUY":
            opt = "CE" if direction == "BULLISH" else "PE"
            add_leg("BUY", atm, opt, 1, "ATM_CORE")
            net_val = legs[0]["entry_price"]
            margin_per_lot = net_val * lot

        elif strategy_type == "OTM_GAMMA_BOOSTER":
            opt = "CE" if direction == "BULLISH" else "PE"
            k = (atm + 2 * step) if opt == "CE" else (atm - 2 * step)
            add_leg("BUY", k, opt, 1, "OTM_GAMMA")
            net_val = legs[0]["entry_price"]
            margin_per_lot = net_val * lot

        elif strategy_type == "GEX_VWAP_MEAN_REVERT":
            opt = "CE" if direction == "BULLISH" else "PE"
            add_leg("BUY", atm, opt, 1, "REVERT_SCALP")
            net_val = legs[0]["entry_price"]
            margin_per_lot = net_val * lot

        elif strategy_type == "DIRECTIONAL_DEBIT_SPREAD":
            opt = "CE" if direction == "BULLISH" else "PE"
            short_k = (atm + 2 * step) if opt == "CE" else (atm - 2 * step)
            add_leg("BUY", atm, opt, 1, "LONG_DEBIT")
            add_leg("SELL", short_k, opt, 1, "SHORT_CAP_THETA_SHIELD")
            net_val = max(5.0, round(legs[0]["entry_price"] - legs[1]["entry_price"], 2))
            # Hedged debit spread requires approx net debit + minor SEBI execution buffer
            margin_per_lot = max(net_val * lot * 1.15, 3200.0)

        elif strategy_type == "LONG_VOL_STRANGLE":
            add_leg("BUY", atm + step, "CE", 1, "LONG_CALL_VOL")
            add_leg("BUY", atm - step, "PE", 1, "LONG_PUT_VOL")
            net_val = round(legs[0]["entry_price"] + legs[1]["entry_price"], 2)
            margin_per_lot = net_val * lot

        elif strategy_type == "CREDIT_SPREAD_INCOME":
            is_credit = True
            if direction == "BULLISH":
                # Bull Put Credit Spread: Buy OTM PE first (hedge), Sell closer PE
                add_leg("BUY", atm - 3 * step, "PE", 1, "HEDGE_WING")
                add_leg("SELL", atm - step, "PE", 1, "SHORT_INCOME")
            else:
                # Bear Call Credit Spread: Buy OTM CE first (hedge), Sell closer CE
                add_leg("BUY", atm + 3 * step, "CE", 1, "HEDGE_WING")
                add_leg("SELL", atm + step, "CE", 1, "SHORT_INCOME")
            net_val = max(4.0, round(legs[1]["entry_price"] - legs[0]["entry_price"], 2))
            width_risk = max(step, abs(legs[1]["strike"] - legs[0]["strike"]) - net_val) * lot
            margin_per_lot = max(36000.0, width_risk * 1.15)

        elif strategy_type == "IRON_CONDOR_THETA":
            is_credit = True
            # Buy protective wings first (SEBI margin lock), then sell inner wings
            add_leg("BUY", atm + 4 * step, "CE", 1, "CE_HEDGE_WING")
            add_leg("BUY", atm - 4 * step, "PE", 1, "PE_HEDGE_WING")
            add_leg("SELL", atm + 2 * step, "CE", 1, "CE_SHORT_BODY")
            add_leg("SELL", atm - 2 * step, "PE", 1, "PE_SHORT_BODY")
            net_val = max(6.0, round((legs[2]["entry_price"] + legs[3]["entry_price"]) - (legs[0]["entry_price"] + legs[1]["entry_price"]), 2))
            margin_per_lot = 40000.0

        elif strategy_type == "IRON_FLY_PIN":
            is_credit = True
            add_leg("BUY", atm + 3 * step, "CE", 1, "CE_HEDGE_WING")
            add_leg("BUY", atm - 3 * step, "PE", 1, "PE_HEDGE_WING")
            add_leg("SELL", atm, "CE", 1, "CE_ATM_PIN")
            add_leg("SELL", atm, "PE", 1, "PE_ATM_PIN")
            net_val = max(10.0, round((legs[2]["entry_price"] + legs[3]["entry_price"]) - (legs[0]["entry_price"] + legs[1]["entry_price"]), 2))
            margin_per_lot = 42000.0

        else:  # RATIO_BACKSPREAD_CONVEX
            opt = "CE" if direction == "BULLISH" else "PE"
            long_k = (atm + 2 * step) if opt == "CE" else (atm - 2 * step)
            add_leg("BUY", long_k, opt, 2, "LONG_2X_CONVEX")
            add_leg("SELL", atm, opt, 1, "SHORT_1X_FINANCER")
            net_val = max(6.0, round(abs(2.0 * legs[0]["entry_price"] - legs[1]["entry_price"]), 2))
            margin_per_lot = 38000.0

        return {
            "direction": direction,
            "legs": legs,
            "lot_size": lot,
            "entry_net_value": round(net_val, 2),
            "is_credit": is_credit,
            "margin_per_lot_inr": round(margin_per_lot, 2),
        }

    def _mark_strategy_to_market(self, trade: FITTShadowTrade, current_spot: float, current_vix: float, elapsed_mins: float) -> Tuple[float, float]:
        """Re-prices every leg via BSM with live spot, VIX, and elapsed intraday theta decay."""
        rem_dte = max(0.02, float(trade.dte_days) - (elapsed_mins / (6.25 * 60.0)))
        pnl_per_unit = 0.0
        for leg in trade.legs:
            cur_p = _bsm_option_price(current_spot, leg["strike"], rem_dte, current_vix, leg["option_type"])
            ratio = int(leg.get("ratio", 1))
            if leg["side"] == "BUY":
                pnl_per_unit += (cur_p - float(leg["entry_price"])) * ratio
            else:
                pnl_per_unit += (float(leg["entry_price"]) - cur_p) * ratio

        active_qty = trade.lot_size * trade.lots * trade.remaining_ratio
        open_gross_pnl = round(pnl_per_unit * active_qty, 2)
        total_gross_pnl = round(trade.realized_partial_pnl_inr + open_gross_pnl, 2)

        # Denominator: net premium value * full qty (for credit: credit collected; for debit: debit paid)
        denom = max(100.0, float(trade.entry_net_value) * trade.lot_size * trade.lots)
        pnl_pct = round((total_gross_pnl / denom) * 100.0, 2)
        return total_gross_pnl, pnl_pct

    # ------------------------------------------------------------------
    # 5. Full FITT Prescription & All-10 Matrix Ranking
    # ------------------------------------------------------------------
    def generate_fitt_prescription(
        self,
        tel: MarketTelemetry,
        accounts: Optional[Dict[str, Dict[str, Any]]] = None,
        now_ist: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Evaluates ALL 10 strategy types across Frequency x Intensity x Time x Type
        for the given MarketTelemetry and returns:
        - Dynamic regime classification
        - Full ranked 10-strategy Win-Rate vs. R:R & EV Matrix
        - Account-specific prescriptions for Doss & Daya
        """
        dt = now_ist or _ist_now()
        accts = accounts or DEFAULT_SHADOW_ACCOUNTS
        regime_info = self.classify_regime(tel, dt)
        regime = regime_info["regime"]
        tw = regime_info["time_window"]

        ranked_matrix: List[Dict[str, Any]] = []
        for s_key, meta in STRATEGY_LIBRARY.items():
            rr_spec = self.build_dynamic_rr_and_tsl(s_key, regime, tw, tel)
            struct = self._construct_strategy_legs(s_key, tel)
            est_turnover = sum(float(l["entry_price"]) * int(l["ratio"]) * struct["lot_size"] for l in struct["legs"]) * 2.0
            est_fees = _estimate_nse_fno_roundtrip_fees(meta["legs_count"], est_turnover)

            # Expected 1-lot rupee target & rupee EV net of fees
            unit_notional = struct["entry_net_value"] * struct["lot_size"]
            risk_1lot_inr = round(unit_notional * (abs(rr_spec.sl_pct) / 100.0), 2)
            target_1lot_inr = round(unit_notional * (rr_spec.target_2_pct / 100.0), 2)
            gross_ev_1lot = round(risk_1lot_inr * rr_spec.expectancy_r, 2)
            net_ev_1lot = round(gross_ev_1lot - est_fees, 2)
            fee_multiple = round(target_1lot_inr / max(1.0, est_fees), 2)

            eligible_accounts = []
            for acc_key, acc in accts.items():
                cap = float(acc["capital"])
                if cap >= max(meta["min_capital_inr"], struct["margin_per_lot_inr"] * 0.95):
                    eligible_accounts.append(acc_key)

            ranked_matrix.append({
                "strategy_type": s_key,
                "strategy_name": meta["name"],
                "category": meta["category"],
                "legs_count": meta["legs_count"],
                "direction": struct["direction"],
                "entry_style": meta["entry_style"],
                "ideal_regime_match": regime in meta["ideal_regimes"],
                "eligible_accounts": eligible_accounts,
                "margin_per_lot_inr": struct["margin_per_lot_inr"],
                "entry_net_value": struct["entry_net_value"],
                "is_credit": struct["is_credit"],
                "estimated_fees_1lot_inr": est_fees,
                "fee_target_multiple": fee_multiple,
                "risk_1lot_inr": risk_1lot_inr,
                "target_1lot_inr": target_1lot_inr,
                "net_ev_1lot_inr": net_ev_1lot,
                "rr_spec": asdict(rr_spec),
                "legs": struct["legs"],
            })

        # Sort highest Net Expectancy (with regime-match tiebreak) first
        ranked_matrix.sort(
            key=lambda x: (x["ideal_regime_match"], x["rr_spec"]["expectancy_r"], x["net_ev_1lot_inr"]),
            reverse=True,
        )

        # Build per-account dynamic FITT prescription
        account_prescriptions: Dict[str, Any] = {}
        for acc_key, acc in accts.items():
            st = self._get_account_daily_state(acc_key, acc)
            pnl_pct = round((st["net_pnl_inr"] / max(1.0, st["starting_capital"])) * 100.0, 2)
            freq = self.resolve_frequency_mode(regime, tw, account_pnl_pct=pnl_pct, loss_streak=st["loss_streak"])

            acc_candidates = [c for c in ranked_matrix if acc_key in c["eligible_accounts"] and c["net_ev_1lot_inr"] > 0 and c["fee_target_multiple"] >= freq["min_ev_fee_multiple"]]
            top = acc_candidates[0] if acc_candidates else None
            if top:
                meta = STRATEGY_LIBRARY[top["strategy_type"]]
                intensity = self.resolve_intensity_mode(
                    confidence=tel.signal_confidence,
                    expectancy_r=top["rr_spec"]["expectancy_r"],
                    kelly_fraction=top["rr_spec"]["kelly_fraction"],
                    account_pnl_pct=pnl_pct,
                    loss_streak=st["loss_streak"],
                    supports_pyramiding=meta["supports_pyramiding"],
                )
            else:
                intensity = self.resolve_intensity_mode(tel.signal_confidence, 0.0, 0.0, pnl_pct, st["loss_streak"], False)

            account_prescriptions[acc_key] = {
                "account_name": acc["name"],
                "capital_inr": round(st["current_capital"], 2),
                "daily_pnl_inr": round(st["net_pnl_inr"], 2),
                "daily_pnl_pct": pnl_pct,
                "trades_taken_today": st["trades_today"],
                "frequency": freq,
                "intensity": intensity,
                "time_window": tw,
                "top_strategy": top["strategy_type"] if top else "HOLD_REST",
                "eligible_positive_ev_count": len(acc_candidates),
            }

        return {
            "execution_mode": self.execution_mode,
            "symbol": tel.symbol,
            "timestamp": dt.isoformat(),
            "regime_info": regime_info,
            "combinatorial_space": {
                "frequency_modes": len(FREQUENCY_MODES),
                "intensity_modes": len(INTENSITY_MODES),
                "time_windows": len(TIME_WINDOWS),
                "strategy_types": len(STRATEGY_LIBRARY),
                "total_matrix_combinations": len(FREQUENCY_MODES) * len(INTENSITY_MODES) * len(TIME_WINDOWS) * len(STRATEGY_LIBRARY),
            },
            "account_prescriptions": account_prescriptions,
            "strategy_matrix": ranked_matrix,
        }

    # ------------------------------------------------------------------
    # 6. Shadow Observatory Tick: Enter & Manage ALL 10 Strategy Types
    # ------------------------------------------------------------------
    def _get_account_daily_state(self, acc_key: str, acc_cfg: Dict[str, Any]) -> Dict[str, Any]:
        today = _ist_now().strftime("%Y-%m-%d")
        st = self.account_daily_state.get(acc_key)
        if not st or st.get("date") != today:
            cap = float(acc_cfg["capital"])
            st = {
                "date": today,
                "account_id": acc_cfg["account_id"],
                "name": acc_cfg["name"],
                "starting_capital": cap,
                "current_capital": cap,
                "net_pnl_inr": 0.0,
                "daily_loss_limit_inr": round(cap * float(acc_cfg.get("daily_loss_pct", 0.10)), 2),
                "trades_today": 0,
                "wins_today": 0,
                "losses_today": 0,
                "loss_streak": 0,
                "circuit_breaker": False,
                "last_exit_ts": None,
            }
            self.account_daily_state[acc_key] = st
        return st

    def step_shadow_observatory(
        self,
        tel: MarketTelemetry,
        now_ist: Optional[datetime] = None,
        shadow_all_ten: bool = True,
    ) -> Dict[str, Any]:
        """
        Executes one Shadow Observatory cycle for `tel.symbol`:
        1. Marks open shadow positions to market and triggers dynamic SL / Breakeven Lock /
           Target 1 Scale-Out / Stage 1-3 TSL / Winner Pyramiding / Stall Exit / Max-Hold / 15:20 EOD.
        2. Evaluates all 10 FITT strategies and opens shadow trades for every eligible positive-EV
           strategy cell across Doss & Daya (strictly virtual, zero live orders).
        """
        dt = now_ist or _ist_now()
        prescription = self.generate_fitt_prescription(tel, DEFAULT_SHADOW_ACCOUNTS, now_ist=dt)
        regime = prescription["regime_info"]["regime"]
        tw = prescription["regime_info"]["time_window"]

        exited_this_tick: List[Dict[str, Any]] = []
        entered_this_tick: List[Dict[str, Any]] = []
        pyramided_this_tick: List[str] = []

        # --- Step A: Update & Manage Open Shadow Positions for this symbol ---
        is_eod = dt.time() >= time(15, 20)
        for tid in list(self.open_shadow_trades.keys()):
            tr = self.open_shadow_trades[tid]
            if tr.symbol != tel.symbol:
                continue

            entry_dt = datetime.fromisoformat(tr.entry_timestamp)
            if entry_dt.tzinfo is None:
                entry_dt = entry_dt.replace(tzinfo=IST)
            elapsed_mins = max(0.0, (dt - entry_dt).total_seconds() / 60.0)
            gross_pnl, pnl_pct = self._mark_strategy_to_market(tr, tel.spot_price, tel.vix, elapsed_mins)
            tr.peak_pnl_pct = max(tr.peak_pnl_pct, pnl_pct)
            tr.worst_pnl_pct = min(tr.worst_pnl_pct, pnl_pct)
            rr = tr.rr_spec

            # Dynamic Winner Pyramiding (only when trade is green >= +12% & SL shifts to breakeven)
            if tr.pyramid_allowed and not tr.pyramided and pnl_pct >= 12.0:
                tr.pyramided = True
                tr.lots += 1
                tr.active_sl_pct = max(tr.active_sl_pct, float(rr["tsl_breakeven_lock_pct"]))
                pyramided_this_tick.append(tid)

            # Dynamic Multi-Stage Trailing Stop-Loss (TSL) Ratchet
            if tr.peak_pnl_pct >= float(rr["tsl_breakeven_trigger_pct"]):
                tr.active_sl_pct = max(tr.active_sl_pct, float(rr["tsl_breakeven_lock_pct"]))
            if tr.peak_pnl_pct >= float(rr["tsl_stage3_trigger_pct"]):
                tr.active_sl_pct = max(tr.active_sl_pct, round(tr.peak_pnl_pct - float(rr["tsl_stage3_gap_pct"]), 2))
            elif tr.peak_pnl_pct >= float(rr["tsl_stage2_trigger_pct"]):
                tr.active_sl_pct = max(tr.active_sl_pct, round(tr.peak_pnl_pct - float(rr["tsl_stage2_gap_pct"]), 2))
            elif tr.peak_pnl_pct >= float(rr["tsl_stage1_trigger_pct"]):
                tr.active_sl_pct = max(tr.active_sl_pct, round(tr.peak_pnl_pct - float(rr["tsl_stage1_gap_pct"]), 2))

            # Staged Target 1 Partial Scale-Out (or Profit-Lock for 1-lot)
            if not tr.target_1_scaled and pnl_pct >= float(rr["target_1_pct"]):
                tr.target_1_scaled = True
                if tr.lots >= 2:
                    ratio = float(rr["scale_out_ratio"])
                    tr.realized_partial_pnl_inr = round(tr.realized_partial_pnl_inr + gross_pnl * ratio, 2)
                    tr.remaining_ratio = round(max(0.25, 1.0 - ratio), 2)
                else:
                    tr.active_sl_pct = max(tr.active_sl_pct, round(float(rr["target_1_pct"]) * 0.60, 1))

            # Check Dynamic Exit Conditions
            exit_reason = None
            if is_eod:
                exit_reason = "EOD_1520_SQUAREOFF"
            elif pnl_pct >= float(rr["target_2_pct"]):
                exit_reason = f"TARGET_2_RUNNER (+{pnl_pct:.1f}%)"
            elif pnl_pct <= tr.active_sl_pct:
                exit_reason = f"DYNAMIC_TSL_HIT ({tr.active_sl_pct:+.1f}%)" if tr.active_sl_pct > 0 else f"DYNAMIC_SL_HIT ({tr.active_sl_pct:+.1f}%)"
            elif elapsed_mins >= float(rr["max_hold_minutes"]):
                exit_reason = f"TIME_STOP ({int(rr['max_hold_minutes'])}m)"
            elif elapsed_mins >= float(rr["stall_exit_minutes"]) and tr.peak_pnl_pct < 4.0 and pnl_pct <= 1.0:
                exit_reason = f"STALL_MOMENTUM_EXIT ({int(rr['stall_exit_minutes'])}m)"

            if exit_reason:
                tr.status = "CLOSED"
                tr.exit_timestamp = dt.isoformat()
                tr.exit_spot = tel.spot_price
                tr.exit_reason = exit_reason
                tr.holding_minutes = round(elapsed_mins, 1)
                tr.gross_pnl_inr = gross_pnl
                tr.net_pnl_inr = round(gross_pnl - tr.estimated_fees_inr, 2)
                tr.net_pnl_pct = round((tr.net_pnl_inr / max(100.0, tr.capital_deployed_inr)) * 100.0, 2)
                init_risk_inr = max(50.0, (tr.entry_net_value * tr.lot_size * tr.lots) * (abs(float(rr["sl_pct"])) / 100.0))
                tr.realized_r = round(tr.net_pnl_inr / init_risk_inr, 2)

                self.completed_shadow_trades.append(tr)
                del self.open_shadow_trades[tid]
                self._update_empirical_stats(tr)

                # Update shadow account state
                acc_cfg = DEFAULT_SHADOW_ACCOUNTS.get(tr.account_key, DEFAULT_SHADOW_ACCOUNTS["DAYA_SHADOW"])
                st = self._get_account_daily_state(tr.account_key, acc_cfg)
                st["net_pnl_inr"] = round(st["net_pnl_inr"] + tr.net_pnl_inr, 2)
                st["current_capital"] = round(st["starting_capital"] + st["net_pnl_inr"], 2)
                st["last_exit_ts"] = dt.isoformat()
                if tr.net_pnl_inr > 0:
                    st["wins_today"] += 1
                    st["loss_streak"] = 0
                else:
                    st["losses_today"] += 1
                    st["loss_streak"] += 1
                if st["net_pnl_inr"] <= -st["daily_loss_limit_inr"]:
                    st["circuit_breaker"] = True

                exited_this_tick.append(asdict(tr))

        # --- Step B: Shadow-Enter Eligible FITT Strategies (All 10 Types Evaluated) ---
        if not is_eod and regime != "WHIPSAW_REST":
            for acc_key, acc_cfg in DEFAULT_SHADOW_ACCOUNTS.items():
                st = self._get_account_daily_state(acc_key, acc_cfg)
                if st["circuit_breaker"]:
                    continue
                acc_presc = prescription["account_prescriptions"][acc_key]
                freq = acc_presc["frequency"]
                if freq["max_trades_day"] <= 0:
                    continue

                candidates = [
                    c for c in prescription["strategy_matrix"]
                    if acc_key in c["eligible_accounts"]
                    and c["net_ev_1lot_inr"] > 0
                    and c["fee_target_multiple"] >= freq["min_ev_fee_multiple"]
                ]
                # In Observatory shadow_all_ten mode, test every eligible positive-EV strategy type
                # (1 open shadow position per (account, symbol, strategy_type)) to build complete leaderboard!
                selected = candidates if shadow_all_ten else candidates[:1]

                for cand in selected:
                    s_type = cand["strategy_type"]
                    already_open = any(
                        t.account_key == acc_key and t.symbol == tel.symbol and t.strategy_type == s_type
                        for t in self.open_shadow_trades.values()
                    )
                    if already_open:
                        continue

                    # Per-strategy frequency cap in shadow_all_ten mode (or account cap in single-top mode)
                    s_trades_today = sum(
                        1 for t in self.completed_shadow_trades
                        if t.account_key == acc_key and t.strategy_type == s_type and t.entry_timestamp.startswith(dt.strftime("%Y-%m-%d"))
                    ) + sum(
                        1 for t in self.open_shadow_trades.values()
                        if t.account_key == acc_key and t.strategy_type == s_type
                    )
                    if s_trades_today >= freq["max_trades_day"]:
                        continue

                    rr = cand["rr_spec"]
                    meta = STRATEGY_LIBRARY[s_type]
                    pnl_pct_acc = round((st["net_pnl_inr"] / max(1.0, st["starting_capital"])) * 100.0, 2)
                    intensity = self.resolve_intensity_mode(
                        confidence=tel.signal_confidence,
                        expectancy_r=float(rr["expectancy_r"]),
                        kelly_fraction=float(rr["kelly_fraction"]),
                        account_pnl_pct=pnl_pct_acc,
                        loss_streak=st["loss_streak"],
                        supports_pyramiding=meta["supports_pyramiding"],
                    )

                    budget = st["current_capital"] * intensity["initial_capital_pct"]
                    margin_1lot = float(cand["margin_per_lot_inr"])
                    lots = max(1, int(budget // max(1.0, margin_1lot)))
                    # Cap lots cleanly so virtual margin never exceeds 95% of shadow account capital
                    max_lots_by_cap = max(1, int((st["current_capital"] * 0.95) // max(1.0, margin_1lot)))
                    lots = min(lots, max_lots_by_cap)
                    if margin_1lot * lots > st["current_capital"] * 0.98:
                        continue

                    lot_size = INDEX_SPECS.get(tel.symbol.upper(), INDEX_SPECS["NIFTY"])["lot"]
                    est_turnover = sum(float(l["entry_price"]) * int(l["ratio"]) * lot_size * lots for l in cand["legs"]) * 2.0
                    est_fees = _estimate_nse_fno_roundtrip_fees(meta["legs_count"], est_turnover)

                    tid = f"FITT_{dt.strftime('%Y%m%d_%H%M')}_{acc_key[:4]}_{tel.symbol}_{s_type}_{uuid.uuid4().hex[:4]}"
                    shadow_tr = FITTShadowTrade(
                        trade_id=tid,
                        account_key=acc_key,
                        account_name=acc_cfg["name"],
                        symbol=tel.symbol,
                        strategy_type=s_type,
                        strategy_name=meta["name"],
                        category=meta["category"],
                        direction=cand["direction"],
                        regime=regime,
                        time_window=tw,
                        frequency_mode=freq["frequency_mode"],
                        intensity_mode=intensity["intensity_mode"],
                        entry_timestamp=dt.isoformat(),
                        entry_spot=tel.spot_price,
                        entry_vix=tel.vix,
                        dte_days=tel.dte_days,
                        legs=cand["legs"],
                        lot_size=lot_size,
                        lots=lots,
                        capital_deployed_inr=round(margin_1lot * lots, 2),
                        margin_required_inr=round(margin_1lot * lots, 2),
                        entry_net_value=float(cand["entry_net_value"]),
                        is_credit_strategy=bool(cand["is_credit"]),
                        estimated_fees_inr=est_fees,
                        rr_spec=rr,
                        pyramid_allowed=bool(intensity["pyramid_allowed"]),
                        active_sl_pct=float(rr["sl_pct"]),
                    )
                    self.open_shadow_trades[tid] = shadow_tr
                    st["trades_today"] += 1
                    entered_this_tick.append(asdict(shadow_tr))

        self._persist_today_state(dt.strftime("%Y-%m-%d"))
        return {
            "execution_mode": self.execution_mode,
            "symbol": tel.symbol,
            "regime": regime,
            "time_window": tw,
            "entered_count": len(entered_this_tick),
            "exited_count": len(exited_this_tick),
            "pyramided_count": len(pyramided_this_tick),
            "open_shadow_count": len(self.open_shadow_trades),
            "entered": entered_this_tick,
            "exited": exited_this_tick,
            "prescription": prescription,
        }

    # ------------------------------------------------------------------
    # 7. Empirical Win-Rate vs. R:R Learning & Leaderboard Analytics
    # ------------------------------------------------------------------
    def _update_empirical_stats(self, tr: FITTShadowTrade):
        for key in (tr.strategy_type, f"{tr.strategy_type}|{tr.regime}"):
            rec = self.empirical_stats.get(key) or {"count": 0, "wins": 0, "win_r_sum": 0.0, "loss_r_sum": 0.0}
            rec["count"] += 1
            if tr.net_pnl_inr > 0:
                rec["wins"] += 1
                rec["win_r_sum"] += max(0.05, tr.realized_r)
            else:
                rec["loss_r_sum"] += max(0.05, abs(tr.realized_r))
            wins = max(0, rec["wins"])
            losses = max(0, rec["count"] - wins)
            rec["win_rate"] = round(wins / max(1, rec["count"]), 4)
            avg_win_r = (rec["win_r_sum"] / wins) if wins > 0 else 1.5
            avg_loss_r = (rec["loss_r_sum"] / losses) if losses > 0 else 1.0
            rec["avg_rr"] = round(avg_win_r / max(0.25, avg_loss_r), 2)
            self.empirical_stats[key] = rec

    def get_leaderboard(self, date_str: Optional[str] = None) -> Dict[str, Any]:
        """Builds full Win-Rate vs. R:R & Net P&L leaderboard across all 10 strategy types."""
        trades = self.completed_shadow_trades
        if date_str:
            trades = [t for t in trades if t.entry_timestamp.startswith(date_str)]

        by_strategy: Dict[str, List[FITTShadowTrade]] = {k: [] for k in STRATEGY_LIBRARY}
        for t in trades:
            by_strategy.setdefault(t.strategy_type, []).append(t)

        rows = []
        for s_key, meta in STRATEGY_LIBRARY.items():
            s_trades = by_strategy.get(s_key, [])
            n = len(s_trades)
            wins = [t for t in s_trades if t.net_pnl_inr > 0]
            losses = [t for t in s_trades if t.net_pnl_inr <= 0]
            wr = round((len(wins) / n) * 100.0, 2) if n > 0 else 0.0
            gross_profit = sum(t.net_pnl_inr for t in wins)
            gross_loss = abs(sum(t.net_pnl_inr for t in losses))
            pf = round(gross_profit / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_profit > 0 else 0.0)
            avg_win = (gross_profit / len(wins)) if wins else 0.0
            avg_loss = (gross_loss / len(losses)) if losses else 0.0
            realized_rr = round(avg_win / avg_loss, 2) if avg_loss > 0 else (round(meta["base_rr"], 2) if wins else 0.0)
            avg_r = round(sum(t.realized_r for t in s_trades) / n, 3) if n > 0 else 0.0
            net_pnl = round(sum(t.net_pnl_inr for t in s_trades), 2)
            total_fees = round(sum(t.estimated_fees_inr for t in s_trades), 2)
            open_cnt = sum(1 for t in self.open_shadow_trades.values() if t.strategy_type == s_key)

            rows.append({
                "strategy_type": s_key,
                "strategy_name": meta["name"],
                "category": meta["category"],
                "min_capital_inr": meta["min_capital_inr"],
                "completed_trades": n,
                "open_trades": open_cnt,
                "win_rate_pct": wr,
                "realized_rr": realized_rr,
                "expectancy_r": avg_r,
                "profit_factor": pf,
                "net_pnl_inr": net_pnl,
                "total_fees_inr": total_fees,
                "prior_win_rate_pct": round(meta["prior_win_rate"] * 100.0, 1),
                "base_rr": meta["base_rr"],
            })

        rows.sort(key=lambda r: (r["net_pnl_inr"], r["expectancy_r"], r["win_rate_pct"]), reverse=True)

        return {
            "execution_mode": self.execution_mode,
            "updated_at": _ist_now().isoformat(),
            "total_completed_shadow_trades": len(trades),
            "total_open_shadow_trades": len(self.open_shadow_trades),
            "total_shadow_net_pnl_inr": round(sum(t.net_pnl_inr for t in trades), 2),
            "accounts": self.account_daily_state,
            "leaderboard": rows,
        }

    # ------------------------------------------------------------------
    # 8. Historical Intraday Bar Shadow Backtest (All 10 Strategies)
    # ------------------------------------------------------------------
    def run_shadow_backtest_from_bars(
        self,
        symbol: str,
        bars: List[Dict[str, Any]],
        vix: float = 15.5,
        dte_days: float = 3.0,
    ) -> Dict[str, Any]:
        """
        Replays a sequence of 5-minute OHLCV bars through an isolated shadow FITTStrategyEngine
        instance (without polluting live Observatory files) to score all 10 FITT strategy types
        across dynamic regimes, SL/TSL, and Win-Rate vs. R:R profiles.
        """
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            sim = FITTStrategyEngine(data_dir=tmpdir)
            closes: List[float] = []
            vwap_num = 0.0
            vwap_den = 0.0
            vwap_crosses = 0
            prev_above_vwap: Optional[bool] = None
            orb_high = -1e18
            orb_low = 1e18

            for idx, b in enumerate(bars):
                ts = b.get("timestamp")
                dt = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=IST)
                o = float(b["open"])
                h = float(b["high"])
                l = float(b["low"])
                c = float(b["close"])
                v = max(1.0, float(b.get("volume", 1000.0)))
                closes.append(c)

                typical = (h + l + c) / 3.0
                vwap_num += typical * v
                vwap_den += v
                vwap = vwap_num / max(1.0, vwap_den)
                above = c >= vwap
                if prev_above_vwap is not None and above != prev_above_vwap:
                    vwap_crosses += 1
                prev_above_vwap = above

                if idx < 3:
                    orb_high = max(orb_high, h)
                    orb_low = min(orb_low, l)

                ema9 = sum(closes[-9:]) / min(len(closes), 9)
                ema21 = sum(closes[-21:]) / min(len(closes), 21)
                ema_slope_pct = ((ema9 - ema21) / max(1.0, c)) * 100.0
                vwap_dist_pct = ((c - vwap) / max(1.0, vwap)) * 100.0
                tr_pct = ((h - l) / max(1.0, c)) * 100.0

                # Simple directional RSI & ADX proxy
                diffs = [closes[i] - closes[i - 1] for i in range(max(1, len(closes) - 14), len(closes))]
                gains = sum(x for x in diffs if x > 0)
                losses = abs(sum(x for x in diffs if x < 0))
                rsi = 100.0 - (100.0 / (1.0 + (gains / max(1e-6, losses)))) if diffs else 50.0
                adx_proxy = min(55.0, max(10.0, abs(ema_slope_pct) * 180.0 + (12.0 if vwap_crosses <= 2 else 0.0)))

                # Bollinger squeeze ratio
                recent = closes[-15:]
                mean_r = sum(recent) / len(recent)
                std_r = math.sqrt(sum((x - mean_r) ** 2 for x in recent) / max(1, len(recent)))
                bb_squeeze = min(1.5, (std_r / max(1e-6, mean_r)) / 0.0025)

                bias = "BULLISH" if ema_slope_pct > 0.03 and c >= vwap else ("BEARISH" if ema_slope_pct < -0.03 and c <= vwap else "NEUTRAL")
                conf = min(0.92, max(0.50, 0.55 + abs(ema_slope_pct) * 1.8 + (0.08 if abs(vwap_dist_pct) > 0.15 else 0.0)))

                tel = MarketTelemetry(
                    symbol=symbol.upper(),
                    timestamp=dt.isoformat(),
                    spot_price=c,
                    vix=float(b.get("vix", vix)),
                    iv_percentile=float(b.get("iv_percentile", 45.0)),
                    atr_pct=max(0.10, tr_pct),
                    adx=adx_proxy,
                    ema_slope_pct=ema_slope_pct,
                    vwap_distance_pct=vwap_dist_pct,
                    vwap_crosses_today=vwap_crosses,
                    rsi=rsi,
                    bb_squeeze_ratio=bb_squeeze,
                    orb_width_vs_atr=max(0.5, ((orb_high - orb_low) / max(1.0, c) * 100.0) / max(0.10, tr_pct)),
                    bias=bias,
                    signal_confidence=conf,
                    dte_days=dte_days,
                    constituent_alignment=0.65 if bias == "BULLISH" else (-0.65 if bias == "BEARISH" else 0.0),
                )
                sim.step_shadow_observatory(tel, now_ist=dt, shadow_all_ten=True)

            return sim.get_leaderboard()

    def compare_systems_for_max_revenue(
        self,
        symbol: str,
        bars: List[Dict[str, Any]],
        vix: float = 15.5,
        dte_days: float = 2.0,
    ) -> Dict[str, Any]:
        """
        Head-to-head shadow comparison on identical 5-minute intraday bars to determine
        which trading architecture produces the highest net revenue (after NSE F&O fees):
        1. UPGRADED_CORE_ENGINE: Tier 1 + Tier 2 live rules (ITM/ATM directional buy only,
           strict >=82% lunch-lull lockout, 2 trades/day cap, +12% BE / +18% (+10% lock) / +20% T1)
        2. FITT_LEAN_HYBRID: FITT dynamic SL/TSL/Frequency/Intensity selecting best among
           top 4 practical structures (ITM_MOMENTUM, ATM_BREAKOUT, GEX_VWAP_MEAN_REVERT,
           DIRECTIONAL_DEBIT_SPREAD)
        3. FITT_FULL_DYNAMIC_10: FITT dynamic router selecting best across ALL 10 structures
           (including Credit Spread, Iron Condor, Iron Fly, Ratio Backspread, Long Strangle)
        """
        import tempfile

        profiles = {
            "UPGRADED_CORE_ENGINE": {
                "allowed_types": {"ITM_MOMENTUM_BUY", "ATM_BREAKOUT_BUY"},
                "max_trades_override": 2,
                "enforce_lunch_82": True,
                "single_best_only": True,
            },
            "FITT_LEAN_HYBRID_4": {
                "allowed_types": {
                    "ITM_MOMENTUM_BUY",
                    "ATM_BREAKOUT_BUY",
                    "GEX_VWAP_MEAN_REVERT",
                    "DIRECTIONAL_DEBIT_SPREAD",
                },
                "max_trades_override": None,
                "enforce_lunch_82": False,
                "single_best_only": True,
            },
            "FITT_FULL_DYNAMIC_10": {
                "allowed_types": set(STRATEGY_LIBRARY.keys()),
                "max_trades_override": None,
                "enforce_lunch_82": False,
                "single_best_only": True,
            },
        }

        comparison_rows: List[Dict[str, Any]] = []
        for prof_name, pcfg in profiles.items():
            with tempfile.TemporaryDirectory() as tmpdir:
                sim = FITTStrategyEngine(data_dir=tmpdir)
                closes: List[float] = []
                vwap_num = 0.0
                vwap_den = 0.0
                vwap_crosses = 0
                prev_above: Optional[bool] = None
                orb_high = -1e18
                orb_low = 1e18

                for idx, b in enumerate(bars):
                    ts = b.get("timestamp")
                    dt = datetime.fromisoformat(ts) if isinstance(ts, str) else ts
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=IST)
                    h = float(b["high"])
                    l = float(b["low"])
                    c = float(b["close"])
                    v = max(1.0, float(b.get("volume", 1000.0)))
                    closes.append(c)

                    typical = (h + l + c) / 3.0
                    vwap_num += typical * v
                    vwap_den += v
                    vwap = vwap_num / max(1.0, vwap_den)
                    above = c >= vwap
                    if prev_above is not None and above != prev_above:
                        vwap_crosses += 1
                    prev_above = above

                    if idx < 3:
                        orb_high = max(orb_high, h)
                        orb_low = min(orb_low, l)

                    ema9 = sum(closes[-9:]) / min(len(closes), 9)
                    ema21 = sum(closes[-21:]) / min(len(closes), 21)
                    ema_slope_pct = ((ema9 - ema21) / max(1.0, c)) * 100.0
                    vwap_dist_pct = ((c - vwap) / max(1.0, vwap)) * 100.0
                    tr_pct = ((h - l) / max(1.0, c)) * 100.0
                    diffs = [closes[i] - closes[i - 1] for i in range(max(1, len(closes) - 14), len(closes))]
                    gains = sum(x for x in diffs if x > 0)
                    losses = abs(sum(x for x in diffs if x < 0))
                    rsi = 100.0 - (100.0 / (1.0 + (gains / max(1e-6, losses)))) if diffs else 50.0
                    adx_proxy = min(55.0, max(10.0, abs(ema_slope_pct) * 180.0 + (12.0 if vwap_crosses <= 2 else 0.0)))
                    recent = closes[-15:]
                    mean_r = sum(recent) / len(recent)
                    std_r = math.sqrt(sum((x - mean_r) ** 2 for x in recent) / max(1, len(recent)))
                    bb_squeeze = min(1.5, (std_r / max(1e-6, mean_r)) / 0.0025)

                    bias = "BULLISH" if ema_slope_pct > 0.03 and c >= vwap else ("BEARISH" if ema_slope_pct < -0.03 and c <= vwap else "NEUTRAL")
                    conf = min(0.92, max(0.50, 0.55 + abs(ema_slope_pct) * 1.8 + (0.08 if abs(vwap_dist_pct) > 0.15 else 0.0)))

                    tel = MarketTelemetry(
                        symbol=symbol.upper(),
                        timestamp=dt.isoformat(),
                        spot_price=c,
                        vix=float(b.get("vix", vix)),
                        iv_percentile=float(b.get("iv_percentile", 45.0)),
                        atr_pct=max(0.10, tr_pct),
                        adx=adx_proxy,
                        ema_slope_pct=ema_slope_pct,
                        vwap_distance_pct=vwap_dist_pct,
                        vwap_crosses_today=vwap_crosses,
                        rsi=rsi,
                        bb_squeeze_ratio=bb_squeeze,
                        orb_width_vs_atr=max(0.5, ((orb_high - orb_low) / max(1.0, c) * 100.0) / max(0.10, tr_pct)),
                        bias=bias,
                        signal_confidence=conf,
                        dte_days=dte_days,
                        constituent_alignment=0.65 if bias == "BULLISH" else (-0.65 if bias == "BEARISH" else 0.0),
                    )

                    # Step exits first on open positions, then filtered single-best entry
                    sim._step_filtered_profile(
                        tel=tel,
                        now_ist=dt,
                        allowed_types=pcfg["allowed_types"],
                        max_trades_override=pcfg["max_trades_override"],
                        enforce_lunch_82=pcfg["enforce_lunch_82"],
                    )

                lb = sim.get_leaderboard()
                completed = sim.completed_shadow_trades
                wins = [t for t in completed if t.net_pnl_inr > 0]
                losses_l = [t for t in completed if t.net_pnl_inr <= 0]
                gp = sum(t.net_pnl_inr for t in wins)
                gl = abs(sum(t.net_pnl_inr for t in losses_l))
                pf = round(gp / gl, 2) if gl > 0 else (99.0 if gp > 0 else 0.0)
                wr = round((len(wins) / len(completed)) * 100.0, 2) if completed else 0.0
                avg_r = round(sum(t.realized_r for t in completed) / len(completed), 3) if completed else 0.0
                fees = round(sum(t.estimated_fees_inr for t in completed), 2)
                net_rev = round(sum(t.net_pnl_inr for t in completed), 2)
                doss_pnl = round(sum(t.net_pnl_inr for t in completed if t.account_key == "DOSS_SHADOW"), 2)
                daya_pnl = round(sum(t.net_pnl_inr for t in completed if t.account_key == "DAYA_SHADOW"), 2)

                comparison_rows.append({
                    "system_profile": prof_name,
                    "completed_trades": len(completed),
                    "win_rate_pct": wr,
                    "profit_factor": pf,
                    "expectancy_r": avg_r,
                    "total_fees_inr": fees,
                    "doss_net_pnl_inr": doss_pnl,
                    "daya_net_pnl_inr": daya_pnl,
                    "combined_net_revenue_inr": net_rev,
                    "roi_pct": round((net_rev / 60629.0) * 100.0, 2),
                    "top_strategies_used": [
                        {"strategy_type": r["strategy_type"], "trades": r["completed_trades"], "net_pnl_inr": r["net_pnl_inr"]}
                        for r in lb["leaderboard"] if r["completed_trades"] > 0
                    ],
                })

        comparison_rows.sort(key=lambda r: (r["combined_net_revenue_inr"], r["profit_factor"]), reverse=True)
        winner = comparison_rows[0]["system_profile"] if comparison_rows else "NONE"
        return {
            "execution_mode": self.execution_mode,
            "symbol": symbol.upper(),
            "bars_replayed": len(bars),
            "revenue_winner": winner,
            "systems_comparison": comparison_rows,
        }

    def _step_filtered_profile(
        self,
        tel: MarketTelemetry,
        now_ist: datetime,
        allowed_types: set,
        max_trades_override: Optional[int] = None,
        enforce_lunch_82: bool = False,
    ):
        """Helper used by compare_systems_for_max_revenue() to run a clean single-position profile."""
        prescription = self.generate_fitt_prescription(tel, DEFAULT_SHADOW_ACCOUNTS, now_ist=now_ist)
        regime = prescription["regime_info"]["regime"]
        tw = prescription["regime_info"]["time_window"]
        is_eod = now_ist.time() >= time(15, 20)

        # 1. Manage exits (reuses full dynamic TSL / T1 / EOD exit logic)
        for tid in list(self.open_shadow_trades.keys()):
            tr = self.open_shadow_trades[tid]
            if tr.symbol != tel.symbol:
                continue
            entry_dt = datetime.fromisoformat(tr.entry_timestamp)
            if entry_dt.tzinfo is None:
                entry_dt = entry_dt.replace(tzinfo=IST)
            elapsed_mins = max(0.0, (now_ist - entry_dt).total_seconds() / 60.0)
            gross_pnl, pnl_pct = self._mark_strategy_to_market(tr, tel.spot_price, tel.vix, elapsed_mins)
            tr.peak_pnl_pct = max(tr.peak_pnl_pct, pnl_pct)
            rr = tr.rr_spec

            if tr.peak_pnl_pct >= float(rr["tsl_breakeven_trigger_pct"]):
                tr.active_sl_pct = max(tr.active_sl_pct, float(rr["tsl_breakeven_lock_pct"]))
            if tr.peak_pnl_pct >= 18.0:
                tr.active_sl_pct = max(tr.active_sl_pct, 10.0)
            if elapsed_mins >= 30.0 and tr.peak_pnl_pct >= 12.0 and pnl_pct > 5.0:
                tr.active_sl_pct = max(tr.active_sl_pct, round(tr.peak_pnl_pct - 6.0, 2))
            if tr.peak_pnl_pct >= float(rr["tsl_stage2_trigger_pct"]):
                tr.active_sl_pct = max(tr.active_sl_pct, round(tr.peak_pnl_pct - float(rr["tsl_stage2_gap_pct"]), 2))
            elif tr.peak_pnl_pct >= float(rr["tsl_stage1_trigger_pct"]):
                tr.active_sl_pct = max(tr.active_sl_pct, round(tr.peak_pnl_pct - float(rr["tsl_stage1_gap_pct"]), 2))

            if not tr.target_1_scaled and pnl_pct >= min(20.0, float(rr["target_1_pct"])):
                tr.target_1_scaled = True
                if tr.lots >= 2:
                    ratio = float(rr["scale_out_ratio"])
                    tr.realized_partial_pnl_inr = round(tr.realized_partial_pnl_inr + gross_pnl * ratio, 2)
                    tr.remaining_ratio = round(max(0.25, 1.0 - ratio), 2)
                else:
                    tr.active_sl_pct = max(tr.active_sl_pct, 15.0)

            exit_reason = None
            if is_eod:
                exit_reason = "EOD_1520_SQUAREOFF"
            elif pnl_pct >= float(rr["target_2_pct"]):
                exit_reason = f"TARGET_2_RUNNER (+{pnl_pct:.1f}%)"
            elif pnl_pct <= tr.active_sl_pct:
                exit_reason = f"TSL_OR_SL_HIT ({tr.active_sl_pct:+.1f}%)"
            elif elapsed_mins >= float(rr["max_hold_minutes"]):
                exit_reason = f"TIME_STOP ({int(rr['max_hold_minutes'])}m)"
            elif elapsed_mins >= float(rr["stall_exit_minutes"]) and tr.peak_pnl_pct < 4.0 and pnl_pct <= 1.0:
                exit_reason = f"STALL_EXIT ({int(rr['stall_exit_minutes'])}m)"

            if exit_reason:
                tr.status = "CLOSED"
                tr.exit_timestamp = now_ist.isoformat()
                tr.exit_spot = tel.spot_price
                tr.exit_reason = exit_reason
                tr.holding_minutes = round(elapsed_mins, 1)
                tr.gross_pnl_inr = gross_pnl
                tr.net_pnl_inr = round(gross_pnl - tr.estimated_fees_inr, 2)
                tr.net_pnl_pct = round((tr.net_pnl_inr / max(100.0, tr.capital_deployed_inr)) * 100.0, 2)
                init_risk = max(50.0, (tr.entry_net_value * tr.lot_size * tr.lots) * (abs(float(rr["sl_pct"])) / 100.0))
                tr.realized_r = round(tr.net_pnl_inr / init_risk, 2)
                self.completed_shadow_trades.append(tr)
                del self.open_shadow_trades[tid]
                self._update_empirical_stats(tr)

                acc_cfg = DEFAULT_SHADOW_ACCOUNTS[tr.account_key]
                st = self._get_account_daily_state(tr.account_key, acc_cfg)
                st["net_pnl_inr"] = round(st["net_pnl_inr"] + tr.net_pnl_inr, 2)
                st["current_capital"] = round(st["starting_capital"] + st["net_pnl_inr"], 2)
                if tr.net_pnl_inr > 0:
                    st["wins_today"] += 1
                    st["loss_streak"] = 0
                else:
                    st["losses_today"] += 1
                    st["loss_streak"] += 1
                if st["net_pnl_inr"] <= -st["daily_loss_limit_inr"]:
                    st["circuit_breaker"] = True

        # 2. Single-best entry per account within allowed_types
        if is_eod or regime == "WHIPSAW_REST":
            return
        is_lunch = (now_ist.hour == 11 and now_ist.minute >= 30) or (now_ist.hour == 12) or (now_ist.hour == 13 and now_ist.minute < 15)
        if enforce_lunch_82 and is_lunch and (tel.signal_confidence * 100.0) < 82.0:
            return
        if now_ist.hour == 14 and now_ist.minute >= 35:
            return

        for acc_key, acc_cfg in DEFAULT_SHADOW_ACCOUNTS.items():
            st = self._get_account_daily_state(acc_key, acc_cfg)
            if st["circuit_breaker"]:
                continue
            if any(t.account_key == acc_key for t in self.open_shadow_trades.values()):
                continue
            freq = prescription["account_prescriptions"][acc_key]["frequency"]
            max_day = max_trades_override if max_trades_override is not None else freq["max_trades_day"]
            if st["trades_today"] >= max_day:
                continue

            cands = [
                c for c in prescription["strategy_matrix"]
                if c["strategy_type"] in allowed_types
                and acc_key in c["eligible_accounts"]
                and c["net_ev_1lot_inr"] > 0
                and c["fee_target_multiple"] >= freq["min_ev_fee_multiple"]
            ]
            if not cands:
                continue
            cand = cands[0]
            s_type = cand["strategy_type"]
            meta = STRATEGY_LIBRARY[s_type]
            rr = cand["rr_spec"]
            pnl_pct_acc = round((st["net_pnl_inr"] / max(1.0, st["starting_capital"])) * 100.0, 2)
            intensity = self.resolve_intensity_mode(
                confidence=tel.signal_confidence,
                expectancy_r=float(rr["expectancy_r"]),
                kelly_fraction=float(rr["kelly_fraction"]),
                account_pnl_pct=pnl_pct_acc,
                loss_streak=st["loss_streak"],
                supports_pyramiding=meta["supports_pyramiding"],
            )
            budget = st["current_capital"] * intensity["initial_capital_pct"]
            margin_1lot = float(cand["margin_per_lot_inr"])
            if st["current_capital"] <= 15000.0 and margin_1lot <= st["current_capital"] * 0.98:
                budget = max(budget, margin_1lot)
            lots = max(1, min(int(budget // max(1.0, margin_1lot)), max(1, int((st["current_capital"] * 0.95) // max(1.0, margin_1lot)))))
            if margin_1lot * lots > st["current_capital"] * 0.98:
                continue

            lot_size = INDEX_SPECS.get(tel.symbol.upper(), INDEX_SPECS["NIFTY"])["lot"]
            est_turnover = sum(float(l["entry_price"]) * int(l["ratio"]) * lot_size * lots for l in cand["legs"]) * 2.0
            est_fees = _estimate_nse_fno_roundtrip_fees(meta["legs_count"], est_turnover)
            tid = f"CMP_{now_ist.strftime('%H%M')}_{acc_key[:4]}_{s_type}_{uuid.uuid4().hex[:4]}"
            self.open_shadow_trades[tid] = FITTShadowTrade(
                trade_id=tid,
                account_key=acc_key,
                account_name=acc_cfg["name"],
                symbol=tel.symbol,
                strategy_type=s_type,
                strategy_name=meta["name"],
                category=meta["category"],
                direction=cand["direction"],
                regime=regime,
                time_window=tw,
                frequency_mode=freq["frequency_mode"],
                intensity_mode=intensity["intensity_mode"],
                entry_timestamp=now_ist.isoformat(),
                entry_spot=tel.spot_price,
                entry_vix=tel.vix,
                dte_days=tel.dte_days,
                legs=cand["legs"],
                lot_size=lot_size,
                lots=lots,
                capital_deployed_inr=round(margin_1lot * lots, 2),
                margin_required_inr=round(margin_1lot * lots, 2),
                entry_net_value=float(cand["entry_net_value"]),
                is_credit_strategy=bool(cand["is_credit"]),
                estimated_fees_inr=est_fees,
                rr_spec=rr,
                pyramid_allowed=bool(intensity["pyramid_allowed"]),
                active_sl_pct=float(rr["sl_pct"]),
            )
            st["trades_today"] += 1

    # ------------------------------------------------------------------
    # 9. Persistence Helpers (Shadow Observatory Files Only)
    # ------------------------------------------------------------------
    def _persist_today_state(self, date_str: str):
        try:
            daily_path = self.data_dir / f"fitt_shadow_{date_str}.json"
            payload = {
                "execution_mode": self.execution_mode,
                "date": date_str,
                "updated_at": _ist_now().isoformat(),
                "accounts": self.account_daily_state,
                "open_trades": [asdict(t) for t in self.open_shadow_trades.values()],
                "completed_trades": [asdict(t) for t in self.completed_shadow_trades if t.entry_timestamp.startswith(date_str)],
            }
            tmp_path = daily_path.with_suffix(".tmp")
            with open(tmp_path, "w") as f:
                json.dump(payload, f, indent=2)
            tmp_path.replace(daily_path)

            lb_path = self.data_dir / "fitt_leaderboard.json"
            lb_tmp = lb_path.with_suffix(".tmp")
            with open(lb_tmp, "w") as f:
                json.dump(self.get_leaderboard(), f, indent=2)
            lb_tmp.replace(lb_path)
        except Exception as e:
            logger.debug(f"FITT shadow persist warning: {e}")

    def _load_today_state(self):
        try:
            today = _ist_now().strftime("%Y-%m-%d")
            daily_path = self.data_dir / f"fitt_shadow_{today}.json"
            if not daily_path.exists():
                return
            with open(daily_path, "r") as f:
                data = json.load(f)
            self.account_daily_state = data.get("accounts") or {}
            for item in data.get("open_trades") or []:
                tr = FITTShadowTrade(**item)
                self.open_shadow_trades[tr.trade_id] = tr
            for item in data.get("completed_trades") or []:
                self.completed_shadow_trades.append(FITTShadowTrade(**item))
        except Exception as e:
            logger.debug(f"FITT shadow load warning: {e}")

    def _load_historical_empirical_stats(self):
        try:
            for p in sorted(self.data_dir.glob("fitt_shadow_*.json"))[-20:]:
                with open(p, "r") as f:
                    data = json.load(f)
                for item in data.get("completed_trades") or []:
                    try:
                        self._update_empirical_stats(FITTShadowTrade(**item))
                    except Exception:
                        continue
        except Exception as e:
            logger.debug(f"FITT empirical stats load warning: {e}")


# Singleton Shadow Observatory Instance
fitt_engine = FITTStrategyEngine()
