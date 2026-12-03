import operator
import importlib.metadata
# Polyfill for Python 3.9 compatibility
if not hasattr(importlib.metadata, 'packages_distributions'):
    importlib.metadata.packages_distributions = lambda: {}

# Patch importlib.metadata.distribution to handle zope.interface normalization issue in Python 3.9
_orig_distribution = importlib.metadata.distribution
def _patched_distribution(distribution_name, *args, **kwargs):
    if distribution_name == "zope.interface":
        distribution_name = "zope-interface"
    return _orig_distribution(distribution_name, *args, **kwargs)
importlib.metadata.distribution = _patched_distribution

import numpy as np
from typing import Annotated, List, Dict, Optional, Any
import pandas as pd
from typing_extensions import TypedDict
from datetime import datetime, timedelta
from langgraph.graph import StateGraph, END
import google.generativeai as genai
import os
from news_scraper import NewsScraper
# Imports moved inside class for lazy loading
# from broker_factory import get_broker_client
# from risk_engine import RiskEngine
# from model_engine import ModelEngine
# TFTEngine and RLTradingAgent are imported lazily inside __init__
# from data_pipeline import DataPipeline
import logging

logger = logging.getLogger(__name__)

# Define the State for our Intelligence Graph
class AgentState(TypedDict):
    symbol: str
    news_context: List[Dict]
    technical_context: Dict
    sentiment_analysis: Annotated[str, operator.add]
    sentiment_label: str # POSITIVE, NEGATIVE, NEUTRAL
    technical_analysis: Annotated[str, operator.add]
    pcr: float
    oi_change: float
    ai_prediction: str # UP, DOWN
    tft_prediction: str # UP, DOWN
    rl_action: int # 0: Hold, 1: Buy, 2: Sell
    order_flow_signal: str # UP, DOWN, NEUTRAL
    order_flow_confidence: float
    sentiment_score: float # -1.0 to 1.0
    risk_approval: bool
    final_signal: str
    confidence: float
    regime: str
    trade_recommendation: Dict # { instrument, action, strike, option_type, reasoning, exit_plan }
    is_expiry: bool # Expiry Day status for context
    model_scores: Annotated[Dict, operator.ior] # Raw component scores
    positions: List[Dict] # Current open positions for monitoring
    exit_signals: Annotated[List[Dict], operator.add] # Recommendations for exiting active trades
    df: Any # Cleaned data with features passed between nodes
    custom_df: Any # For offline backtesting
    macro_context: Dict # USDINR, Brent, DXY
    macro_signal: str # BULLISH, BEARISH, NEUTRAL
    macro_confidence: float
    macro_analysis: Annotated[str, operator.add]

from token_manager import TokenManager
from config import config


class IntelligenceLayer:
    """
    LangGraph-based Committee of Agents logic for Tradeverse.
    """
    def __init__(self, gemini_api_key: str):
        self.api_key = gemini_api_key or config.GEMINI_API_KEY
        if self.api_key:
            try:
                genai.configure(api_key=self.api_key, transport="rest")
            except Exception as e:
                logger.warning(f"genai.configure failed: {e}")
        from gemini_service import ModelRouter
        self.scanner_model, self.scanner_model_name = ModelRouter.get_scanner_model(self.api_key)
        self.sentiment_model, self.sentiment_model_name = ModelRouter.get_sentiment_model(self.api_key)
        self.strategy_model, self.strategy_model_name = ModelRouter.get_strategy_model(self.api_key)
        self.model = self.scanner_model
        self.model_name = self.scanner_model_name
        self.scraper = NewsScraper()
        
        # Core flags and status
        self._kite = None
        self._risk_engine = None
        self._model_engine = None
        self._tft_engine = None
        self._rl_agent = None
        self.features = []
        
        # COR Upgrade Components (Weeks 4-6) - Lazy Loaded
        self._causality_engine = None
        self._regime_engine = None
        self._feature_optimizer = None
        self._stability_filters = None
        
        # Structural Alpha Components (Week 10) - Lazy Loaded
        self._component_tracker = None
        self._gex_engine = None
        self._meta_labeler = None
        self._order_flow_engine = None
        
        self.workflow = self._create_workflow()
        self.token_manager = TokenManager()
        
        logger.info("⚡ IntelligenceLayer Initialized (LITE/Lazy Mode)")

    @property
    def kite(self):
        if self._kite is None:
            try:
                from broker_factory import get_broker_client
                self._kite = get_broker_client()
            except Exception as e:
                logger.error(f"Lazy Load Kite Failed: {e}")
        return self._kite

    @property
    def risk_engine(self):
        if self._risk_engine is None:
            try:
                from risk_engine import RiskEngine
                self._risk_engine = RiskEngine()
            except Exception as e:
                logger.error(f"Lazy Load RiskEngine Failed: {e}")
        return self._risk_engine

    @property
    def model_engine(self):
        if self._model_engine is None:
            try:
                from model_engine import ModelEngine
                self._model_engine = ModelEngine()
                self._model_engine.load_artifacts()
                self.features = self._model_engine.features
                logger.info("✅ Classic AI Engine Loaded")
            except Exception as e:
                logger.error(f"Lazy Load ModelEngine Failed: {e}")
        return self._model_engine

    @property
    def tft_engine(self):
        if getattr(self, "_tft_unavailable", False):
            return None
        if self._tft_engine is None and self.features:
            try:
                from tft_engine import TFTEngine
                engine = TFTEngine(self.features)
                if engine.load_model():
                    self._tft_engine = engine
                    logger.info("✅ TFT Engine Loaded")
                else:
                    logger.warning("⚠️ TFT Engine available but model file missing or mismatched. Will train on next cycle.")
            except (ImportError, ModuleNotFoundError) as e:
                self._tft_unavailable = True
                logger.info(f"ℹ️ TFT Engine disabled on this host (optional dependency missing: {e}).")
            except Exception as e:
                logger.error(f"Lazy Load TFTEngine Failed: {e}")
        return self._tft_engine

    @property
    def rl_agent(self):
        if getattr(self, "_rl_unavailable", False):
            return None
        if self._rl_agent is None and self.features:
            try:
                from rl_trading_agent import RLTradingAgent
                agent = RLTradingAgent(None, self.features)
                if agent.load_model():
                    self._rl_agent = agent
                    logger.info("✅ RL agent Loaded")
                else:
                    logger.warning("⚠️ RL Agent available but model file missing or mismatched. Will train on next cycle.")
            except (ImportError, ModuleNotFoundError) as e:
                self._rl_unavailable = True
                logger.info(f"ℹ️ RL Agent disabled on this host (optional dependency missing: {e}).")
            except Exception as e:
                logger.error(f"Lazy Load RL agent Failed: {e}")
        return self._rl_agent

    @property
    def causality_engine(self):
        if self._causality_engine is None:
            try:
                from causality_engine import BankNiftyCausalityEngine
                self._causality_engine = BankNiftyCausalityEngine()
            except: pass
        return self._causality_engine

    @property
    def regime_engine(self):
        if self._regime_engine is None:
            try:
                from regime_engine import IntradayRegimeEngine
                self._regime_engine = IntradayRegimeEngine()
                self._regime_engine.load_model()
            except: pass
        return self._regime_engine

    @property
    def feature_optimizer(self):
        if self._feature_optimizer is None:
            try:
                from feature_optimizer import FeatureOptimizer
                self._feature_optimizer = FeatureOptimizer()
            except: pass
        return self._feature_optimizer

    @property
    def stability_filters(self):
        if self._stability_filters is None:
            try:
                from stability_filters import StabilityFilters
                self._stability_filters = StabilityFilters()
            except: pass
        return self._stability_filters

    @property
    def component_tracker(self):
        if self._component_tracker is None:
            try:
                from component_causality import ComponentTracker
                self._component_tracker = ComponentTracker(self.kite)
            except: pass
        return self._component_tracker

    @property
    def gex_engine(self):
        if self._gex_engine is None:
            try:
                from gex_engine import GEXEngine
                self._gex_engine = GEXEngine()
            except: pass
        return self._gex_engine

    @property
    def meta_labeler(self):
        if self._meta_labeler is None:
            try:
                from meta_labeler import MetaLabeler
                self._meta_labeler = MetaLabeler()
            except: pass
        return self._meta_labeler

    @property
    def order_flow_engine(self):
        if self._order_flow_engine is None:
            try:
                from order_flow_engine import OrderFlowEngine
                self._order_flow_engine = OrderFlowEngine()
            except: pass
        return self._order_flow_engine

    @property
    def pattern_engine(self):
        if not hasattr(self, '_pattern_engine') or self._pattern_engine is None:
            try:
                from pattern_engine import PatternEngine
                self._pattern_engine = PatternEngine()
            except: self._pattern_engine = None
        return self._pattern_engine

    @property
    def astro_engine(self):
        if not hasattr(self, '_astro_engine') or self._astro_engine is None:
            try:
                from astro_engine import AstroEngine
                self._astro_engine = AstroEngine()
            except: self._astro_engine = None
        return self._astro_engine

    @property
    def component_leader_engine(self):
        if not hasattr(self, '_component_leader_engine') or self._component_leader_engine is None:
            try:
                from component_leader_engine import ComponentLeaderEngine
                self._component_leader_engine = ComponentLeaderEngine()
            except: self._component_leader_engine = None
        return self._component_leader_engine

        self.workflow = self._create_workflow()
        self.token_manager = TokenManager() # Initialize Token Manager

    @property
    def sentiment_engine(self):
        if getattr(self, "_sentiment_engine", None) is None:
            try:
                from news_sentiment_engine import NewsSentimentEngine
                self._sentiment_engine = NewsSentimentEngine(getattr(self, "api_key", None))
            except Exception as e:
                logger.error(f"Lazy Load NewsSentimentEngine Failed: {e}")
                self._sentiment_engine = None
        return self._sentiment_engine

    def _sentiment_agent(self, state: AgentState):
        """Analyzes market sentiment from live multi-source news and retail social feeds."""
        sym = state.get('symbol', 'BANKNIFTY')
        try:
            if self.sentiment_engine:
                sent_res = self.sentiment_engine.analyze_news_sentiment(sym)
                score = float(sent_res.get('sentiment_score', 0.0))
                label = "POSITIVE" if score >= 0.20 else ("NEGATIVE" if score <= -0.20 else "NEUTRAL")
                reason = f"Synthesized from {sent_res.get('headlines_count', 0)} headlines via {sent_res.get('engine', 'Engine')}. Top: {sent_res.get('top_headline', '')[:80]}"
                res_text = f"SENTIMENT: {label}, SCORE: {score:+.3f}, REASON: {reason}"
                news = sent_res.get('news_context') or []
                return {
                    "sentiment_analysis": res_text,
                    "sentiment_label": label,
                    "sentiment_score": score,
                    "news_context": news
                }
        except Exception as se:
            logger.warning(f"Specialized sentiment engine warning ({se}). Falling back to baseline news scraper.")

        # Fallback to direct scraper if engine fails
        news = self.scraper.fetch_latest_news(sym)
        label = "NEUTRAL"
        score = 0.0
        res_text = "SENTIMENT: NEUTRAL, REASON: Scraper Baseline"
        return {"sentiment_analysis": res_text, "sentiment_label": label, "sentiment_score": score, "news_context": news}

    def _options_agent(self, state: AgentState):
        """Analyzes Put-Call Ratio and Open Interest for institutional bias."""
        # In a real scenario, this would fetch from a broker's option chain
        # For Bank Nifty, PCR > 1.2 is often Overbought (reversal), PCR < 0.7 is Oversold.
        # Here we simulate based on the committee context or fetch if available.
        pcr = 1.0 # Default Neutral
        oi_change = 0.0
        
        if self.kite:
            chain = self.kite.get_option_chain(state['symbol'])
            total_ce_oi = sum(s.get('oi_ce', 0) for s in chain)
            total_pe_oi = sum(s.get('oi_pe', 0) for s in chain)
            if total_ce_oi > 0:
                pcr = total_pe_oi / total_ce_oi
            
            # Use GEX Engine for deep mapping
            if self.gex_engine:
                 spot = state.get('technical_context', {}).get('ltp', 50000)
                 gex_res = self.gex_engine.analyze_chain(chain, spot)
                 analysis = f"Options Matrix: PCR={pcr:.2f}. " \
                            f"Call Wall: {gex_res.get('call_wall')}, Put Wall: {gex_res.get('put_wall')}, " \
                            f"Max Pain: {gex_res.get('max_pain')}."
                 return {"pcr": pcr, "oi_change": oi_change, "technical_analysis": state['technical_analysis'] + " " + analysis, "gex_data": gex_res}
        
        analysis = f"Options Matrix: PCR={pcr:.2f}. Institutional bias is {'BULLISH' if pcr < 0.9 else 'BEARISH' if pcr > 1.1 else 'NEUTRAL'}."
        return {"pcr": pcr, "oi_change": oi_change, "technical_analysis": state['technical_analysis'] + " " + analysis}

    def _technical_agent(self, state: AgentState):
        """Analyzes technical data using the trained 12-year AI Model."""
        # Normalize symbol for pipeline if it's Nifty Bank
        symbol = "^NSEBANK" if "BANK" in state['symbol'].upper() else state['symbol']
        
        prediction_str = "UNKNOWN"
        conviction = "LOW"
        prob = 0.5
        is_ood = False
        
        prediction_str = "UNKNOWN"
        conviction = "LOW"
        prob = 0.5
        is_ood = False
        regime = "NOMINAL"
        pred_data = {}
        causal_strength = 0.5
        causal_factors = []
        component_data = {"score": 0, "status": "NEUTRAL"}
        
        try:
            from data_pipeline import DataPipeline
            pipeline = DataPipeline(symbol, lookback_days=300)
            pipeline.raw_data = pd.DataFrame() # Defensive init
            pipeline.cleaned_data = pd.DataFrame() 
            
            # Priority: Use custom_df if provided (Backtest Mode)
            success = False
            if state.get('custom_df') is not None:
                pipeline.cleaned_data = state['custom_df'].copy()
                pipeline.raw_data = pipeline.cleaned_data # Ensure raw_data is available for causality
                success = True
            
            # Priority: Use Broker data if LIVE, fallback to yfinance
            elif config.ENV == "LIVE" and self.kite and hasattr(self.kite, 'is_connected') and self.kite.is_connected():
                logger.info("Intelligence Layer fetching live data via Broker...")
                # For live inference, we need enough buffer for 200-period indicators
                end_date = datetime.now()
                start_date = end_date - timedelta(days=7) 
                success = pipeline.fetch_live_data_broker(self.kite, start_date, end_date)
            
            if not success:
                logger.info("Intelligence Layer falling back to yfinance data...")
                # run_full_pipeline already handles the logic internally
                success = pipeline.run_full_pipeline()

            if success:
                # --- NEW COR UPGRADE PIPELINE ---
                
                # 1. Apply Stability Filtering (Kalman) to close prices
                if self.stability_filters and not pipeline.cleaned_data.empty and not getattr(self, "_kalman_unavailable", False):
                    # Smoothing price action for better signal detection
                    try:
                        pipeline.cleaned_data['Close_Smoothed'] = self.stability_filters.apply_kalman_filter(pipeline.cleaned_data['Close'])
                    except (ImportError, ModuleNotFoundError) as k_err:
                        self._kalman_unavailable = True
                        logger.info(f"ℹ️ Kalman Filter disabled on this host (optional dependency missing: {k_err}).")
                        pipeline.cleaned_data['Close_Smoothed'] = pipeline.cleaned_data['Close']
                    except Exception as k_err:
                        if "No module named" in str(k_err):
                            self._kalman_unavailable = True
                            logger.info(f"ℹ️ Kalman Filter disabled on this host ({k_err}).")
                        else:
                            logger.warning(f"Kalman Filter failed: {k_err}. Skipping smoothing.")
                        pipeline.cleaned_data['Close_Smoothed'] = pipeline.cleaned_data['Close']
                elif not pipeline.cleaned_data.empty and 'Close_Smoothed' not in pipeline.cleaned_data.columns:
                    pipeline.cleaned_data['Close_Smoothed'] = pipeline.cleaned_data['Close']
                
                # 2. Detect Current Regime
                current_regime = "NOMINAL"
                if self.regime_engine and not pipeline.cleaned_data.empty:
                    # In true live mode, we'd ensure it's fitted. 
                    # Assuming pre-loaded or fit-on-fly capability.
                    current_regime = self.regime_engine.classify_regime(datetime.now(), pipeline.cleaned_data.iloc[-1])
                
                # 3. Detect Causal Strength (Futures/VIX lead signals)
                causal_strength = 0.5
                causal_factors = []
                if self.causality_engine and not pipeline.raw_data.empty:
                     causal_res = self.causality_engine.detect_causal_relationships(pipeline.raw_data)
                     causal_strength = causal_res.get('overall_causal_strength', 0.5)
                     causal_factors = self.causality_engine.get_causal_factors()

                # --- NEW: Component Alpha (Phase 5) ---
                if self.component_tracker:
                     # Fetch prices first (uses mock broker if in backtest)
                     self.component_tracker.fetch_live_data() 
                     component_data = self.component_tracker.calculate_component_score()
                     logger.info(f"Component Alpha: Score={component_data['score']}, Status={component_data['status']}")

                # 4. Model Prediction
                features = pipeline.cleaned_data.iloc[-1:]
                pred_data = {}
                if self.model_engine and not features.empty:
                    # Confidence scoring uses causal factor + regime boost
                    pred_data = self.model_engine.predict_with_confidence(features, regime=current_regime, causal_strength=causal_strength)
                    
                    if pred_data:
                        prediction_str = "UP" if pred_data['prediction'] == 1 else "DOWN"
                        conviction = pred_data.get('conviction', 'LOW')
                        prob = pred_data.get('probability', 0.5)
                        is_ood = pred_data.get('is_ood', False)
                        regime = pred_data.get('regime_provided', current_regime)
                        confidence = pred_data.get('confidence', 0.0)
                else:
                    regime = "LITE_MODE"
                    confidence = 0.0
                    
        except Exception as e:
            logger.exception(f"Technical Agent Error: {e}")
        
        # Get current LTP
        price_data = self.kite.ltp(state['symbol']) if self.kite else {}
        ltp = price_data.get(state['symbol'], {}).get('last_price', 0)
        
        regime = pred_data.get('regime_provided', 'NOMINAL') if success and pred_data else 'NOMINAL'
        confidence = pred_data.get('confidence', 0.0) if success and pred_data else 0.0
        
        analysis = f"COR Augmented Engine: Pred={prediction_str}, Conf={confidence:.1f}%, Regime={regime}, Causal={causal_strength:.2f}."
        if is_ood: analysis += " [OOD WARNING]"
        
        # Capture levels and additional metrics for frontend
        levels = pred_data.get('levels', {}) if success and pred_data else {}
        atr = pred_data.get('atr', 0) if success and pred_data else 0
        rsi = pipeline.cleaned_data['RSI'].iloc[-1] if success and not pipeline.cleaned_data.empty and 'RSI' in pipeline.cleaned_data else 50

        # Extract specific Greeks for the ATM strike from the pipeline
        latest_row = pipeline.cleaned_data.iloc[-1] if success and not pipeline.cleaned_data.empty else {}
        greeks = {
            "ce_delta": float(latest_row.get('CE_Delta', 0)),
            "pe_delta": float(latest_row.get('PE_Delta', 0)),
            "gamma": float(latest_row.get('CE_Gamma', 0)), # Gamma is same for C/P
            "theta": float(latest_row.get('CE_Theta', 0)),
            "vega": float(latest_row.get('CE_Vega', 0)),
            "iv": float(latest_row.get('VIX', 15.0))
        }

        return {
            "technical_analysis": analysis, 
            "ai_prediction": prediction_str, 
            "regime": regime,
            "confidence": confidence,
            "df": pipeline.cleaned_data if success else None,
            "technical_context": {
                "ltp": ltp, 
                "conviction": conviction, 
                "prob": prob, 
                "is_ood": is_ood, 
                "regime": regime,
                "confidence": confidence,
                "causal_strength": causal_strength,
                "causal_factors": causal_factors,
                "component_alpha": component_data, 
                "levels": levels,
                "atr": atr,
                "rsi": rsi,
                "greeks": greeks
            },
            "macro_context": {
                "usdinr": float(latest_row.get('USDINR', 83.0)),
                "nifty": float(latest_row.get('Nifty50', 0)),
                "brent": float(latest_row.get('Brent', 80.0)),
                "dxy": float(latest_row.get('DXY', 100.0)),
                "ratio": float(latest_row.get('BN_Nifty_Ratio', 1.0))
            }
        }

    def _macro_agent(self, state: AgentState):
        """Analyzes global macro cues (USDINR, Brent, DXY) and their causality."""
        macro = state.get('macro_context', {})
        usdinr = macro.get('usdinr', 83.0)
        brent = macro.get('brent', 80.0)
        dxy = macro.get('dxy', 100.0)
        
        # Heuristic Logic for Indian Markets (specifically Bank Nifty)
        # 1. Rising USDINR is negative for Indian stocks (capital outflow)
        # 2. Rising Brent Crude is negative (fiscal deficit/inflation)
        # 3. Rising DXY is negative (global risk-off)
        
        score = 0
        if usdinr > 83.5: score -= 1
        if brent > 90: score -= 1
        if dxy > 105: score -= 1
        
        signal = "NEUTRAL"
        if score <= -2: signal = "BEARISH"
        elif score >= 1: signal = "BULLISH" # Rare for all to be favorable
        
        prompt = f"Given the following macro data: USD-INR={usdinr}, Brent Crude=${brent}, DXY={dxy}.\n" \
                 f"1. What is the institutional outlook for the Indian Index (specifically Bank Nifty)?\n" \
                 f"2. How do these factors interact with retail sentiment?\n" \
                 f"Format: ANALYSIS: [Text], SIGNAL: [Label], CONFIDENCE: [0-100]"
        
        try:
             # Lazy Gemini Logic
             response = self.model.generate_content(prompt)
             res_text = response.text
             
             # Simple extraction (mocking for now as we don't want to rely solely on LLM for signal)
             macro_signal = "NEUTRAL"
             if "BULLISH" in res_text.upper(): macro_signal = "BULLISH"
             elif "BEARISH" in res_text.upper(): macro_signal = "BEARISH"
             
             conf = 70.0 # Default
             if "CONFIDENCE:" in res_text.upper():
                  try: conf = float(res_text.upper().split("CONFIDENCE:")[1].strip().split("\n")[0])
                  except: pass
        except:
             res_text = f"Baseline Macro Analysis: USDINR {usdinr}, Brent {brent}, DXY {dxy}."
             macro_signal = signal
             conf = 60.0

        return {
            "macro_analysis": res_text, 
            "macro_signal": macro_signal, 
            "macro_confidence": conf
        }

    def _tft_agent(self, state: AgentState):
        """Deep Temporal Context Analysis using TFT (with CPU-native MTF sequence fallback)."""
        df = state.get('df')
        if df is None or df.empty:
            try:
                from data_pipeline import DataPipeline
                pipeline = DataPipeline(state['symbol'], lookback_days=60)
                pipeline.run_full_pipeline()
                df = pipeline.cleaned_data
            except Exception:
                df = None

        tft_pred = "NEUTRAL"
        if self.tft_engine and df is not None and len(df) >= 30:
            try:
                recent = df.tail(30)
                prob = self.tft_engine.predict(recent)
                tft_pred = "UP" if prob > 0.55 else "DOWN" if prob < 0.45 else "NEUTRAL"
            except Exception as te:
                logger.warning(f"TFT inference skipped: {te}")
                tft_pred = "NEUTRAL"
        elif df is not None and len(df) >= 21 and 'Close' in df.columns:
            # Rule #34: Pure-NumPy CPU-native sequence & swing-structure fallback when PyTorch TFT is unavailable
            try:
                closes = df['Close'].astype(float)
                e5_s = closes.ewm(span=5, adjust=False).mean()
                e13_s = closes.ewm(span=13, adjust=False).mean()
                e21_s = closes.ewm(span=21, adjust=False).mean()
                e5, e5_prev = float(e5_s.iloc[-1]), float(e5_s.iloc[-2])
                e13, e13_prev = float(e13_s.iloc[-1]), float(e13_s.iloc[-2])
                e21 = float(e21_s.iloc[-1])

                ema_score = 1.0 if (e5 > e13 > e21) else (-1.0 if (e5 < e13 < e21) else 0.0)
                slope_score = 1.0 if (e5 > e5_prev and e13 >= e13_prev) else (-1.0 if (e5 < e5_prev and e13 <= e13_prev) else 0.0)

                swing_score = 0.0
                if len(df) >= 6 and 'High' in df.columns and 'Low' in df.columns:
                    recent_high = float(df['High'].iloc[-3:].max())
                    prev_high = float(df['High'].iloc[-6:-3].max())
                    recent_low = float(df['Low'].iloc[-3:].min())
                    prev_low = float(df['Low'].iloc[-6:-3].min())
                    if recent_high > prev_high and recent_low > prev_low:
                        swing_score = 1.0
                    elif recent_high < prev_high and recent_low < prev_low:
                        swing_score = -1.0

                seq_score = 0.45 * ema_score + 0.30 * slope_score + 0.25 * swing_score
                tft_pred = "UP" if seq_score >= 0.30 else ("DOWN" if seq_score <= -0.30 else "NEUTRAL")
                return {
                    "tft_prediction": tft_pred,
                    "technical_analysis": state.get('technical_analysis', '') + f" [MTF-Seq Context: {tft_pred} ({seq_score:+.2f})]"
                }
            except Exception as se:
                logger.debug(f"CPU-native MTF sequence fallback skipped: {se}")

        return {"tft_prediction": tft_pred, "technical_analysis": state.get('technical_analysis', '') + f" [TFT Context: {tft_pred}]"}

    def _rl_sniper(self, state: AgentState):
        """Reinforcement Learning Sniper node for entry/exit timing."""
        if not self.rl_agent:
            return {"rl_action": 0}
        
        df = state.get('df')
        if df is None or df.empty:
            try:
                 from data_pipeline import DataPipeline
                 pipeline = DataPipeline(state['symbol'], lookback_days=60)
                 pipeline.run_full_pipeline()
                 df = pipeline.cleaned_data
            except:
                 return {"rl_action": 0}
        
        rl_action = 0
        if self.rl_agent and self.model_engine and df is not None and not df.empty:
            try:
                latest_row = df.tail(1).reindex(columns=self.model_engine.features, fill_value=0.0).replace([np.inf, -np.inf], 0.0).fillna(0.0)
                obs = latest_row.values[0]
                obs = np.append(obs, [1.0, 0.0]).astype(np.float32)
                rl_action = self.rl_agent.get_action(obs)
            except Exception as re_err:
                logger.warning(f"RL sniper inference skipped: {re_err}")
                rl_action = 0
            
        return {"rl_action": rl_action}

    def _order_flow_agent(self, state: AgentState):
        """Analyzes real-time Level-2 Bid/Ask pressure."""
        flow_signal = "NEUTRAL"
        flow_conf = 0.0
        
        # Check if the Observatory injected a synthetic order book
        order_book = None
        tech_ctx = state.get('technical_context', {})
        if 'order_book' in tech_ctx:
            order_book = tech_ctx['order_book']
        
        # Try fetching real if not synthetic (mock logic)
        # if not order_book and self.kite:
        #    order_book = self.kite.get_market_depth(state['symbol'])
            
        if order_book and self.order_flow_engine:
            flow_signal, flow_conf = self.order_flow_engine.analyze_flow(order_book)
            
        return {"order_flow_signal": flow_signal, "order_flow_confidence": flow_conf}

    def _risk_auditor(self, state: AgentState):
        """Validates if the signal is safe."""
        risk_check = self.risk_engine.get_risk_status()
        is_safe = risk_check['circuit_breaker_status'] == "NOMINAL"
        return {"risk_approval": is_safe}
    def _aggregator(self, state: AgentState):
        """Final consensus node - weight-based decision masking."""
        u_symbol = state['symbol'].upper()
        from datetime import datetime
        now = datetime.now()
        is_expiry = False
        if "BANK" in u_symbol:
            is_expiry = now.weekday() == 2 # Wednesday
        elif "FIN" in u_symbol:
            is_expiry = now.weekday() == 1 # Tuesday
        elif "MID" in u_symbol:
            is_expiry = now.weekday() == 0 # Monday
        elif "NSEI" in u_symbol or "NIFTY" in u_symbol:
            is_expiry = now.weekday() == 3 # Thursday

        target_strikes = []
        
        greedy = state.get('greedy', False)
        regime = state.get('regime', 'NOMINAL')
        tech_pred = state['ai_prediction']
        tft_pred = state.get('tft_prediction', 'NEUTRAL')
        rl_action = state.get('rl_action', 0)
        sent_score = state.get('sentiment_score', 0.0)
        pcr = state.get('pcr', 1.0)
        risk_safe = state['risk_approval']

        from strategy_optimizer import StrategyOptimizer

        # 1. Fetch multi-pillar engine scores
        pattern_res = self.pattern_engine.analyze_patterns(state.get('df')) if self.pattern_engine else {}
        astro_res = self.astro_engine.get_astro_analysis() if self.astro_engine else {}
        comp_lead_res = self.component_leader_engine.get_live_component_returns() if self.component_leader_engine else {}
        
        # 2. Convergence Scoring
        sig_data = {
            "tech_pred": tech_pred,
            "tft_pred": tft_pred,
            "rl_action": rl_action,
            "sentiment_score": sent_score,
            "pcr": pcr,
            "order_flow_signal": state.get('order_flow_signal', 'NEUTRAL'),
            "macro_signal": state.get('macro_signal', 'NEUTRAL'),
            "tech_context": state.get('technical_context', {}),
            "pattern_score": pattern_res.get('pattern_score', 0.0),
            "astro_score": astro_res.get('astro_score', 0.0),
            "component_lead_score": comp_lead_res.get('lead_score', 0.0)
        }
        convergence_score, component_scores = StrategyOptimizer.calculate_convergence_score(sig_data, regime=regime)
        
        # Dynamic Signal Generation based on Convergence
        final_signal = "HOLD"
        
        # Calculate CORTEX Committee Conviction Score (%)
        tech_ctx = state.get('technical_context', {})
        tech_conf = tech_ctx.get('confidence', 0.0) or state.get('confidence', 0.0)
        conv_conf = round(min(98.5, max(15.0, abs(convergence_score) * 100)), 1)
        
        current_confidence = max(tech_conf, conv_conf)
        confidence = current_confidence
        reasoning = ""
        
        # Calibrated score thresholds for active signal generation (Post-Mortem 16-Nov-2026 Enhanced)
        req_score = 0.50 # Default
        
        if regime in ["NOMINAL", "RANGE_BOUND", "TRENDING_INTRADAY", "POWER_HOUR_TREND", "LUNCH_LULL"]:
            req_score = 0.40
        elif regime in ["VOLATILE", "OPENING_VOLATILITY"]:
            req_score = 0.50
            
        if greedy:
            req_score = 0.1 # Very low threshold for simulation density
            
        if abs(convergence_score) >= req_score and confidence >= 68.0 and risk_safe:
            # --- NEW: Phase 5 Meta-Labeling Gate ---
            current_confidence = state.get('confidence', 0.0)
            tech_ctx = state.get('technical_context', {})
            component_alpha = tech_ctx.get('component_alpha', {})
            gex_data = state.get('gex_data', {})
            
            raw_signal = "BUY" if convergence_score > 0 else "SELL"
            
            # Meta-labeling vetting
            vetted_signal = raw_signal
            success_prob = 1.0 # Default if meta-labeler fails
            
            if self.meta_labeler and not greedy:
                features_row = None
                try:
                    df_state = state.get('df')
                    if df_state is not None and not df_state.empty and self.model_engine:
                        features_row = self.model_engine.scaler.transform(df_state.tail(1)[self.model_engine.features])[0]
                except Exception:
                    features_row = None
                vetted_signal, success_prob = self.meta_labeler.get_vetted_signal(
                    raw_signal, 
                    current_confidence, 
                    tech_ctx, 
                    component_alpha, 
                    gex_data,
                    threshold=0.55, # Institutional Calibrated Threshold
                    features_row=features_row
                )

            # --- NEW: GEX Safety Gate (Week 10) ---
            gex_gate = {"allow": True, "reason": "Path clear"}
            if self.gex_engine:
                 ltp = tech_ctx.get('ltp', 0)
                 gex_gate = self.gex_engine.get_safety_gate(vetted_signal, ltp)

            if vetted_signal != "HOLD" and gex_gate['allow']:
                final_signal = vetted_signal
                confidence = current_confidence
                reasoning = f"Vetted Alpha: Success Prob {success_prob:.2f} | Confidence {current_confidence:.1f}%"
            else:
                final_signal = "HOLD"
                confidence = current_confidence 
                if vetted_signal == "HOLD":
                    reasoning = f"Signal Refused (Meta-Labeler): Prob {success_prob:.2f} below threshold."
                elif not gex_gate['allow']:
                    reasoning = f"GEX Block: {gex_gate['reason']}"
                else:
                    reasoning = f"Signal Gated: Convergence/Risk check failed."
        
        # 2. Exit Plan Generation (Targets & SL)
        ltp = state['technical_context'].get('ltp', 0)
        atr = state['technical_context'].get('atr', ltp * 0.01) # Default 1% ATR
        
        exit_plan = {}
        target_strikes = []
        
        if final_signal != "HOLD":
            # 3. Dynamic Stop Loss & Target Engineering (ATR-based)
            technical_context = state.get('technical_context', {})
            atr = technical_context.get('atr', 100)
            # We pass is_expiry to trigger "Aggressive" target scaling in Option Mode
            targets = StrategyOptimizer.calculate_targets(ltp, final_signal, atr, regime=regime, gex_data=gex_data, is_expiry=is_expiry)
            sl_price = StrategyOptimizer.calculate_tsl(ltp, ltp, final_signal, atr, regime=regime)
            

            
            # Determine Strike Step for the index
            u_symbol = state['symbol'].upper()
            strike_step = 100
            if "FIN" in u_symbol or "NSEI" in u_symbol or "NIFTY" in u_symbol:
                strike_step = 50
            if "MID" in u_symbol:
                strike_step = 25
            
            strike_offset = 0
            position_type = "ATM (Delta ≈ 0.50 - Balanced Standard)"
            
            # Dynamic Moneyness Selection (Optimization #4):
            # High Conviction Trend (Conf >= 72% or Trending Regime): Select Slight ITM (Delta ≈ 0.60)
            # - For BUY (Calls): strike_offset = -strike_step (e.g. 57,800 CE when spot is 57,900)
            # - For SELL (Puts): strike_offset = +strike_step (e.g. 58,000 PE when spot is 57,900)
            # Intrinsic value protection + lower theta decay rate on expiry.
            # Nominal / Scalp: Select ATM (Delta ≈ 0.50)
            if confidence >= 72 or regime in ["TRENDING_INTRADAY", "POWER_HOUR_TREND", "TRENDING_EXPANSION"]:
                strike_offset = -strike_step if final_signal == "BUY" else strike_step
                position_type = "SLIGHT_ITM (Delta ≈ 0.60 - Intrinsic Value & Low Theta Cushion)"
            else:
                strike_offset = 0
                position_type = "ATM (Delta ≈ 0.50 - Balanced Standard)"


            
            strike = (round(ltp / strike_step) * strike_step) + strike_offset

            option_type = "CE" if final_signal == "BUY" else "PE"
            instrument = f"{state['symbol'].replace('^', '')} {strike} {option_type}"
            
            # -- Equity Curve Protection (Position Sizing) --
            qty_reasoning = "Normal Size"
            if regime in ["VOLATILE", "OPENING_VOLATILITY"]:
                qty_reasoning = "REDUCED QTY (Regime: Volatile)"
            elif is_expiry:
                if confidence < 75 or regime == "VOLATILE":
                    qty_reasoning = "MINIMUM QTY (Expiry Protection: High Whipsaw Risk)"
                else:
                    qty_reasoning = "HALF SIZE (Expiry Exposure Limit)"
            elif not risk_safe:
                qty_reasoning = "1-LOT TEST (Risk Engine Warning)"

            # --- Deep Hedging / Options Spread Optimizer ---
            if regime in ["VOLATILE", "OPENING_VOLATILITY", "RANGE_BOUND"] and confidence < 85:
                sell_strike = strike + strike_step if final_signal == "BUY" else strike - strike_step
                instrument = f"Spread: BUY {strike} {option_type} | SELL {sell_strike} {option_type}"
                options_strategy = "Bull Call Spread" if final_signal == "BUY" else "Bear Put Spread"
                position_type = f"Hedged {position_type} ({options_strategy})"
                qty_reasoning = "Normal Size (Risk is Capped by Spread)"
            elif is_expiry and regime == "RANGE_BOUND" and confidence < 60:
                instrument = f"Iron Fly / Condor around {strike}"
                position_type = "Theta Collection (Expiry Range-Bound)"
                qty_reasoning = "Risk-Defined Hedged Size"

            exit_plan = {
                "initial_sl": round(sl_price, 2),
                "trailing_sl_active": True,
                "targets": [round(t, 2) for t in targets],
                "position_profile": position_type,
                "recommended_qty": qty_reasoning
            }

            
            trade_recommendation = {
                "instrument": instrument,
                "action": "BUY" if final_signal != "HOLD" else "WAIT", # In options we always BUY the contract
                "strike": strike,
                "option_type": option_type,
                "reasoning": reasoning,
                "exit_plan": exit_plan
            }
        else:
             trade_recommendation = {
                "instrument": "WAITING FOR SIGNAL",
                "action": "WAIT",
                "strike": 0,
                "option_type": "N/A",
                "reasoning": reasoning,
                "exit_plan": {}
            }

        # Append regime info to reasoning if not already there
        reasoning += f" | Regime: {regime} (Convergence: {convergence_score:.2f} vs Req: {req_score})"
        if not risk_safe: reasoning = "Trade Blocked by Risk Engine."

        return {
            "final_signal": final_signal, 
            "confidence": confidence,
            "is_expiry": is_expiry,
            "trade_recommendation": trade_recommendation,
            "exit_signals": [], # Empty list to initialize state
            "model_scores": component_scores
        }

    def _exit_monitor(self, state: AgentState):
        """
        Monitors open positions for exit signals (TSL hit, Target hit, Regime flip).
        """
        from strategy_optimizer import StrategyOptimizer
        positions = state.get('positions', [])
        ltp = state['technical_context'].get('ltp', 0)
        atr = state['technical_context'].get('atr', ltp * 0.01)
        regime = state.get('regime', 'NOMINAL')
        
        exit_recommendations = []
        logger.info(f"Exit Monitor: Checking {len(positions)} positions at LTP {ltp}...")
        
        for pos in positions:
            side = pos.get('side')
            entry = pos.get('entry_price')
            current_sl = pos.get('stop_loss')
            is_option = "CE" in pos.get('instrument', '') or "PE" in pos.get('instrument', '')
            
            # Calculate PnL Pct for Alpha Lock
            profit_pct = 0.0
            if entry > 0:
                if side == "BUY" or is_option: # Options are always held long
                    profit_pct = ((ltp - entry) / entry) * 100
                else: # Short Spot
                    profit_pct = ((entry - ltp) / entry) * 100
            
            # 1. Update/Check Trailing Stop (Pass profit_pct)
            new_tsl = StrategyOptimizer.calculate_tsl(
                entry, ltp, side, atr, 
                regime=regime, 
                is_premium=is_option, 
                profit_pct=profit_pct
            )

            
            should_exit = False
            reason = ""
            
            # --- NEW: EOD Auto-Square-off (3:15 PM) ---
            now = datetime.now()
            if now.hour == 15 and now.minute >= 15:
                should_exit = True
                reason = "EOD AUTO-SQUARE-OFF: Capital preservation at 3:15 PM."
            
            if not should_exit:
                if side == "BUY":
                    if ltp <= current_sl:
                        should_exit = True
                        reason = f"Stop Loss Hit (LTP {ltp} <= SL {current_sl})"
                    elif regime == "CRASH":
                        should_exit = True
                        reason = "Regime Flip: CRASH detected"
                else: # SELL
                    if ltp >= current_sl:
                        should_exit = True
                        reason = f"Stop Loss Hit (LTP {ltp} >= SL {current_sl})"
                    elif regime == "NOMINAL" and ltp < entry: # Exit if Sell in bullish flip
                        should_exit = True
                        reason = "Regime Flip: Bearish trade invalidated by bullish NOMINAL regime."

                    
            if should_exit:
                logger.warning(f"🚨 EXIT SIGNAL: {pos['instrument']} - {reason}")
                exit_recommendations.append({"instrument": pos['instrument'], "reason": reason})
        
        return {"exit_signals": exit_recommendations}

    def _create_workflow(self):
        workflow = StateGraph(AgentState)
        
        # Add Nodes
        workflow.add_node("sentiment", self._sentiment_agent)
        workflow.add_node("technical", self._technical_agent)
        workflow.add_node("options", self._options_agent)
        workflow.add_node("tft", self._tft_agent)
        workflow.add_node("rl_sniper", self._rl_sniper)
        workflow.add_node("order_flow", self._order_flow_agent)
        workflow.add_node("macro", self._macro_agent)
        workflow.add_node("risk", self._risk_auditor)
        workflow.add_node("exit_monitor", self._exit_monitor)
        workflow.add_node("aggregator", self._aggregator)

        # entry point starts parallel execution of data-gathering agents
        # actually, langgraph entry point is usually a single node. 
        # I'll create a 'coordinator' node that branches out.
        def _coordinator(state: AgentState):
            return state
        
        workflow.add_node("coordinator", _coordinator)
        workflow.set_entry_point("coordinator")
        
        # Parallel branches
        workflow.add_edge("coordinator", "sentiment")
        workflow.add_edge("coordinator", "technical")
        workflow.add_edge("coordinator", "options")
        workflow.add_edge("coordinator", "order_flow")
        workflow.add_edge("coordinator", "macro")
        
        # Sequential dependencies (if any, but let's try to keep them mostly parallel)
        # Technical results might be needed by TFT/RL
        workflow.add_edge("technical", "tft")
        workflow.add_edge("technical", "rl_sniper")
        
        # Converge at Risk Auditor
        workflow.add_edge("sentiment", "risk")
        workflow.add_edge("tft", "risk")
        workflow.add_edge("rl_sniper", "risk")
        workflow.add_edge("options", "risk")
        workflow.add_edge("order_flow", "risk")
        workflow.add_edge("macro", "risk")
        
        # Risk feeds into Aggregator and Exit Monitor
        workflow.add_edge("risk", "aggregator")
        workflow.add_edge("risk", "exit_monitor")
        
        workflow.add_edge("aggregator", END)
        workflow.add_edge("exit_monitor", END)

        return workflow.compile()

    def run_analysis(self, symbol: str, positions: List[Dict] = [], custom_df=None, greedy: bool = False):
        """Starts the agentic committee analysis process."""
        initial_state = {
            "symbol": symbol,
            "positions": positions,
            "custom_df": custom_df,
            "greedy": greedy,
            "df": None,
            "exit_signals": [],
            "news_context": [],
            "technical_context": {},
            "sentiment_analysis": "",
            "sentiment_label": "NEUTRAL",
            "technical_analysis": "",
            "tft_prediction": "NEUTRAL",
            "rl_action": 0,
            "order_flow_signal": "NEUTRAL",
            "order_flow_confidence": 0.0,
            "risk_approval": False,
            "final_signal": "HOLD",
            "confidence": 0.0,
            "trade_recommendation": {},
            "is_expiry": False,
            "model_scores": {},
            "regime": "NOMINAL"
        }
        return self.workflow.invoke(initial_state)

if __name__ == "__main__":
    # Test (requires GEMINI_API_KEY in env)
    api_key = os.getenv("GEMINI_API_KEY", "MOCK_KEY")
    intel = IntelligenceLayer(api_key)
    result = intel.run_analysis("^NSEBANK")
    print(f"Final Signal: {result['final_signal']} (Conf: {result['confidence']})")
    print(f"Details: {result['sentiment_label']} | Conviction: {result['technical_context'].get('conviction')}")
