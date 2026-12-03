import React, { useState, useEffect } from 'react';
import { BookOpen, CheckCircle2, ShieldCheck, Database, Cpu, Sparkles, Search, PlusCircle, Layers, RefreshCw, AlertCircle, Zap, Target, TrendingUp, Gauge, Radio, Clock, ShieldAlert, Users } from 'lucide-react';
import HUDCard from './ui/HUDCard';
import { API_URL } from '../config/api';

const LessonsLearned = () => {
    const [ragStats, setRagStats] = useState(null);
    const [searchQuery, setSearchQuery] = useState('');
    const [selectedCollection, setSelectedCollection] = useState('all');
    const [searchResults, setSearchResults] = useState([]);
    const [searchLoading, setSearchLoading] = useState(false);

    // New Document Form State
    const [newDocContent, setNewDocContent] = useState('');
    const [newDocCollection, setNewDocCollection] = useState('trader_journal');
    const [addLoading, setAddLoading] = useState(false);
    const [addSuccess, setAddSuccess] = useState(null);

    const getUrl = (path) => `${(API_URL || '').replace(/\/$/, '')}${path}`;

    // Fetch initial RAG Stats
    const fetchRagStats = async () => {
        try {
            const res = await fetch(getUrl('/api/rag/stats'));
            const data = await res.json();
            setRagStats(data);
        } catch (err) {
            console.error("Failed to fetch RAG stats:", err);
        }
    };

    useEffect(() => {
        fetchRagStats();
    }, []);

    // Handle Search
    const handleSearch = async (e) => {
        if (e) e.preventDefault();
        if (!searchQuery.trim()) return;

        setSearchLoading(true);
        try {
            const colParam = selectedCollection !== 'all' ? `&collection=${selectedCollection}` : '';
            const res = await fetch(getUrl(`/api/rag/search?query=${encodeURIComponent(searchQuery)}${colParam}&top_k=4`));
            const data = await res.json();
            setSearchResults(data?.results || []);
        } catch (err) {
            console.error("RAG search failed:", err);
        } finally {
            setSearchLoading(false);
        }
    };

    // Handle Add Document
    const handleAddDocument = async (e) => {
        e.preventDefault();
        if (!newDocContent.trim()) return;

        setAddLoading(true);
        setAddSuccess(null);
        try {
            const res = await fetch(getUrl('/api/rag/documents'), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    content: newDocContent,
                    collection_name: newDocCollection,
                    metadata: { source: 'user_ui', timestamp: new Date().toISOString() }
                })
            });
            const data = await res.json();
            if (data?.status === 'success') {
                setAddSuccess(`✅ Successfully indexed rule into '${newDocCollection}'!`);
                setNewDocContent('');
                fetchRagStats();
            } else {
                setAddSuccess(`❌ Error: ${data?.message || 'Failed to add rule'}`);
            }
        } catch (err) {
            console.error("Failed to add document:", err);
            setAddSuccess(`❌ Connection error to RAG server`);
        } finally {
            setAddLoading(false);
        }
    };

    const lessons = [
        {
            category: "1. EMBEDDED RAG & VECTOR MEMORY",
            icon: BookOpen,
            color: "text-cyan-400",
            borderColor: "border-cyan-500/20",
            bgColor: "bg-cyan-500/5",
            items: [
                { title: "Zero-Cost Embedded ChromaDB", detail: "Vector store runs in-process with persistent SQLite/Parquet files in 'backend/knowledge_base/chroma_db'. No external database clusters or cloud charges required." },
                { title: "Quant Playbook & Regime Grounding", detail: "RAG injects verified CPR breakout rules, Gamma wall strategies, and historical event case studies directly into Gemini prompts to eliminate hallucinations." }
            ]
        },
        {
            category: "2. COST & INFRASTRUCTURE GUARANTEE",
            icon: ShieldCheck,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "Strict Zero-Cost Preference", detail: "All model training, multi-year backtests, and AI features use free tier resources (BigQuery Free Sandbox, Google AI Studio Free API)." },
                { title: "Disk Space Optimization", detail: "Multi-year data is stored in BigQuery Sandbox rather than eating local Mac disk space." }
            ]
        },
        {
            category: "3. QUANTITATIVE ACCURACY & PRECISION",
            icon: Cpu,
            color: "text-purple-400",
            borderColor: "border-purple-500/20",
            bgColor: "bg-purple-500/5",
            items: [
                { title: "3-Digit Float Precision", detail: "All PCR sentiment (e.g. 1.065) and AI Confidence metrics (e.g. 36.886%) are strictly rounded to 3 decimal places across backend APIs and UI components." },
                { title: "24/7 Resilience & GEX Fallback", detail: "When live broker feeds disconnect after market hours, Tradeverse automatically falls back to Simulation Mode so GEX scanner & option chains stay online 24/7." }
            ]
        },
        {
            category: "4. BIGQUERY 12-YEAR VALIDATION PIPELINE",
            icon: Database,
            color: "text-amber-400",
            borderColor: "border-amber-500/20",
            bgColor: "bg-amber-500/5",
            items: [
                { title: "10Y Train / 2Y Test Split", detail: "Dataset 'tradeverse-fe8ef.tradeverse_analytics' evaluates 10Y In-Sample (2014-2024) vs 2Y Out-of-Sample (2024-2026) to eliminate lookahead bias." },
                { title: "Dataplex & Auto-Cleaning Protocol", detail: "Market candle gaps are forward-filled (ffill), price spikes (>5-Sigma) are neutralized, and high/low consistency is strictly enforced." }
            ]
        },
        {
            category: "5. LIVE OPTIONS GUARDRAILS (16-NOV-2026 POST-MORTEM)",
            icon: AlertCircle,
            color: "text-rose-400",
            borderColor: "border-rose-500/20",
            bgColor: "bg-rose-500/5",
            items: [
                { title: "High-Conviction Gate (≥68% / 72% Open)", detail: "Strictly filters out weak entries (e.g. 30.7% signals) to eliminate noise shakeouts." },
                { title: "10-Min Cool-Off & Anti-Flip Lock (20m)", detail: "Enforces a mandatory 10-minute quiet period after any exit and locks out opposite PE/CE flips for 20 mins to stop opening-hour whipsaw traps." },
                { title: "Price Action Veto (Technical Alignment)", detail: "If technical score is bearish (< 0.0), Call buying is strictly vetoed regardless of bullish Macro/Sentiment scores." },
                { title: "5-Second High-Frequency Position Guard", detail: "Switches autonomous position monitor from 60s idle down to a tight 5s pulse when holding live option contracts to eliminate trailing slippage." }
            ]
        },
        {
            category: "6. RUNNER PRESERVATION & DYNAMIC TRAILING (18-NOV-2026 POST-MORTEM)",
            icon: Sparkles,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "Runner Exemption on Time-Exits", detail: "When a winning trade is locked in profit (≥ +0.8%), the 30-40 min time-exit is bypassed to capture multi-bagger +30% to +50% gamma expansion runs." },
                { title: "3-Stage Ratcheting Trailing Stop", detail: "+3% profit locks breakeven (+0.8%), +5% profit trails 2% gap, +10% trails 3% gap, and +20% trails 4% gap up to +50% max target." },
                { title: "High-Conviction Auto-Upgrade (≥72% / |Tech| ≥ 0.8)", detail: "High-conviction trend breakouts automatically promote to 'TRENDING_EXPANSION' regime, preventing restrictive low-target scalping." }
            ]
        },
        {
            category: "7. HYBRID MULTI-MODEL ROUTER (MoA F&O ARCHITECTURE)",
            icon: Layers,
            color: "text-cyan-400",
            borderColor: "border-cyan-500/20",
            bgColor: "bg-cyan-500/5",
            items: [
                { title: "Live Market Scanning: Gemini 3.8 Flash", detail: "Sub-300ms turnaround minimizes option premium slippage, eliminates 429 quota exhaustion, and streams rapid alerts across live option chains." },
                { title: "Option Greeks & Strategy: Gemini 4 Argon", detail: "Deep multi-step reasoning on IV skew, Gamma wall pinning, and multi-leg spread structures with automatic 50ms fallback to 3.8 Flash." },
                { title: "High-Frequency News: Gemini 3.5 Flash-Lite", detail: "Ultra-low latency binary classification scoring breaking macro and RBI events before market absorption." },
                { title: "EOD Synthesis & RAG: Gemini 4 Hydrogen", detail: "1M token context and 65k output buffer deployed for deep multi-week trade log auditing, vector RAG memory ingestion, and post-market journal synthesis." }
            ]
        },
        {
            category: "8. 4-INDEX F&O ROTATION & EXPIRY TOURNAMENT (19-NOV-2026 LESSON)",
            icon: Sparkles,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "4-Day Daily Expiry Alignment", detail: "Monday (Midcap Nifty), Tuesday (FinNifty), Wednesday (BankNifty), Thursday (Nifty 50) captures maximum zero-day-to-expiry (0DTE) gamma expansion." },
                { title: "Capital Efficiency Guarantee", detail: "All 4 index options require ₹1,500 - ₹3,500 margin, safely fitting within ₹7,616.56 cash margin while single-stock F&O (requiring ₹25k+) is filtered out." },
                { title: "Highest-Conviction Tournament (≥68%)", detail: "Scans all 4 indices in parallel every cycle and executes only the single highest-conviction setup across the entire market (Max 1 open position)." }
            ]
        },
        {
            category: "9. PROFIT LADDER & ATR TRAILING STOP ARCHITECTURE",
            icon: ShieldCheck,
            color: "text-amber-400",
            borderColor: "border-amber-500/20",
            bgColor: "bg-amber-500/5",
            items: [
                { title: "ATR-Adaptive Initial Stop-Loss (-14% to -18%)", detail: "Calibrated via 5m spot ATR (0.75x ATR / entry price) to absorb normal option premium noise without tripping premature shakeouts while strictly capping drawdown." },
                { title: "Breakeven Lock (+18% to +20% Peak)", detail: "Once position reaches +18-20% profit, SL automatically ratchets to +1.5% net profit. The trade becomes 100% risk-free, guaranteeing taxes and STT are covered." },
                { title: "3-Stage Profit Ladder & Runner Trail", detail: "+30% peak locks +15% profit, +50% peak locks +30% profit, and +75%+ peak trails 18% behind peak to capture explosive multi-bagger 0DTE gamma expansions." }
            ]
        },
        {
            category: "10. INSTITUTIONAL DELTA OI & PCR MOMENTUM TRAP PROTECTION",
            icon: Zap,
            color: "text-purple-400",
            borderColor: "border-purple-500/20",
            bgColor: "bg-purple-500/5",
            items: [
                { title: "Gate 5 Pre-Trade Institutional OI Veto", detail: "Evaluates real-time 11-strike option chain data from Angel One before firing orders, ensuring price breakouts are confirmed by institutional positioning." },
                { title: "Put-Call Ratio (PCR) Boundaries", detail: "Vetoes BUY_CE if PCR < 0.65 (heavy call writing ceiling). Vetoes BUY_PE if PCR > 1.45 (heavy put writing floor cushion)." },
                { title: "Delta OI Bull & Bear Trap Filter", detail: "Detects institutional writing absorbing retail breakout orders. Vetoes BUY_CE if Call writers aggressively add (+35%) into rallies; vetoes BUY_PE if Put writers build floors into dips." }
            ]
        },
        {
            category: "11. DYNAMIC MONEYNESS & DELTA STRIKE SELECTION",
            icon: Target,
            color: "text-blue-400",
            borderColor: "border-blue-500/20",
            bgColor: "bg-blue-500/5",
            items: [
                { title: "Slight ITM on High-Conviction Breakouts (Delta ≈ 0.60)", detail: "Dynamically selects 1-strike in-the-money options (atm - step for Calls, atm + step for Puts) on trending days to capture 60% delta movement with intrinsic cushion." },
                { title: "Theta Decay Defense on Afternoon 0DTE", detail: "Intrinsic value protects against rapid midday time decay, ensuring positions do not decay to zero if the underlying consolidates." },
                { title: "Elimination of Hero-or-Zero OTM Trap", detail: "Deep OTM gambling strikes are strictly prohibited by the quant engine to protect and compound small capital bases." }
            ]
        },
        {
            category: "12. FRACTIONAL KELLY COMPOUNDING & DYNAMIC RISK SCALING",
            icon: TrendingUp,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "Fractional Kelly 40% Exposure Cap", detail: "Strict mathematical ceiling: no single trade may ever commit more than 40% of cash margin (currently ₹3,046 on ₹7,616 balance), preventing catastrophic ruin." },
                { title: "Capital-Phased Sizing (1 -> 2 -> 3 Lots)", detail: "Preservation Phase (<= ₹12,000) caps size strictly at 1 lot. Growth Phase (₹12k - ₹20k) enables 2 lots, and Compounding Phase (>= ₹20k) enables 3 lots." },
                { title: "Anti-Martingale Drawdown Defense", detail: "If nursing any daily loss (> ₹0), position sizing automatically locks back to 1 lot, while the daily loss limit dynamically scales to 10% of portfolio equity (min ₹1,000)." }
            ]
        },
        {
            category: "13. CONSTITUENT LEADERSHIP, MIDDAY LOCKOUT & VIX MODULATION",
            icon: Gauge,
            color: "text-amber-400",
            borderColor: "border-amber-500/20",
            bgColor: "bg-amber-500/5",
            items: [
                { title: "Heavyweight Constituent Confluence (Gate 6)", detail: "Index breakouts are vetoed if top two heavyweight constituents (e.g. HDFC Bank & ICICI Bank controlling 51.9% of BankNifty) diverge against the spot signal. No counter-constituent entries permitted." },
                { title: "Midday Lunch-Lull Lockout (11:30 - 13:15 IST)", detail: "Blocks low-volume choppy consolidation entries during the typical 65-70% volume drop on NSE unless AI conviction exceeds 82% with an active CPR or Gamma expansion breakout." },
                { title: "India VIX Adaptive Profit Ladders & Liquidity Guard", detail: "VIX < 12.5 tightens profit targets to +35% and accelerates breakeven at +14% to combat rapid theta decay; VIX > 18.0 widens trailing distance to 18% to endure high-beta swings. Pre-flight bid-ask spread check blocks illiquid options (>3.5% spread)." }
            ]
        },
        {
            category: "14. SOCIAL MEDIA & DUAL-CORE NEWS SENTIMENT ENGINE",
            icon: Radio,
            color: "text-cyan-400",
            borderColor: "border-cyan-500/20",
            bgColor: "bg-cyan-500/5",
            items: [
                { title: "Multi-Source Official RSS Ingestion", detail: "Scrapes Google News (Targeted Index & Retail Sentiment queries), Economic Times (50 headlines), and Livemint (35 headlines) without rate limits or web scraper breaks." },
                { title: "Zero-Cost Dalal Street Financial Lexicon", detail: "Specialized rule-based sentiment weights for Indian F&O (rate cuts, FII inflows, breakouts vs rate hikes, FII dumps, bloodbaths) operating with 0ms latency and zero API cost." },
                { title: "100% Uptime Quota Fallback Defense", detail: "If Gemini API free-tier hits HTTP 429 quota exhaustion, the engine seamlessly switches to the Dalal Street Financial Lexicon, preventing blind trading during volatile news sessions." }
            ]
        },
        {
            category: "15. ZERO-ASSUMPTION TIMEZONE & MARKET HOURS ARCHITECTURE",
            icon: Clock,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "Cloud OS UTC Offset Immunity", detail: "Cloud Linux VMs default to UTC/GMT, causing naive datetime checks to read 03:45 AM at Indian market open. We permanently locked host server timedatectl to 'Asia/Kolkata' (IST)." },
                { title: "Code-Level Timezone Guarantee", detail: "All trading time checks, pre-market logins, lunch lockouts, and EOD exits enforce get_ist_now() with explicit ZoneInfo('Asia/Kolkata'), eliminating dependence on server OS settings." },
                { title: "Deterministic NSE Trading Calendar", detail: "Prevents day-of-week and holiday mismatches between overseas host servers and the National Stock Exchange." }
            ]
        },
        {
            category: "16. 24/7 CLOUD SESSION AUTO-HEALING & 08:45 AM HANDSHAKE (20-NOV-2026 POST-MORTEM)",
            icon: ShieldAlert,
            color: "text-amber-400",
            borderColor: "border-amber-500/20",
            bgColor: "bg-amber-500/5",
            items: [
                { title: "Midnight JWT Invalidation Auto-Recovery", detail: "Angel One invalidates JWT tokens every midnight (AB1007/AG8003). Expanded _is_session_expired_response to recognize all invalidation codes and force TOTP renewal automatically." },
                { title: "is_connected() Fallback Hardening", detail: "Eliminated false-positive connection checks on stale tokens. Any authentication exception now forces an immediate live re-login." },
                { title: "Automated 08:45 AM Pre-Market Daemon Reset", detail: "A root cron executes at 08:45 AM IST on the Oracle Cloud static IP (129.225.125.13) to clean memory, renew TOTP, and pre-cache NFO contracts for 09:15 AM market open." }
            ]
        },
        {
            category: "17. MULTI-ACCOUNT COPY-TRADING & INDEPENDENT MARGIN ISOLATION",
            icon: Users,
            color: "text-purple-400",
            borderColor: "border-purple-500/20",
            bgColor: "bg-purple-500/5",
            items: [
                { title: "Autonomous Parallel Fan-Out Execution", detail: "When a high-conviction AI signal passes all 6 risk gates, the trade is automatically copied and dispatched simultaneously to all active Angel One accounts with zero manual latency." },
                { title: "Independent Kelly Margin Isolation", detail: "Each account calculates position sizing strictly against its own available cash. Balances <= ₹12,000 enforce 1 lot, while a 40% margin cap prevents capital overexposure on any individual account." },
                { title: "Isolated Position Monitoring & EOD Exits", detail: "Dynamic breakeven locks (+1.5%), trailing profit ladders, and 15:20 IST EOD square-offs are tracked and executed independently per account key without cross-account interference." }
            ]
        },
        {
            category: "18. CRASH MOMENTUM, EARLY OPENING UNLOCK & RISK PAYLOAD INTEGRITY (23-NOV-2026 POST-MORTEM)",
            icon: Zap,
            color: "text-rose-400",
            borderColor: "border-rose-500/20",
            bgColor: "bg-rose-500/5",
            items: [
                { title: "09:20 AM Early Momentum & 5m ORB Unlock", detail: "Replaced flat 15m open freeze with a two-tier protocol: 09:15-09:20 AM spread guard to let option bid-ask spreads settle, and 09:20-09:30 AM early momentum unlock for high-conviction signals (>= 75% confidence) once the 1st 5-minute bar completes, capturing massive 500-1,000pt opening collapse moves." },
                { title: "Risk Dictionary Payload Integrity", detail: "Guarantees that 'confidence' and 'is_high_conviction' are strictly passed in all order payloads from main.py to risk_engine.py, eliminating bugs where 96% confidence signals were evaluated as 0.0% and falsely rejected during trend days." },
                { title: "Early Breakeven Lock (+10% Peak Trigger)", detail: "Lowered the breakeven lock trigger from +20% to +10.0% gain (locking Stop-Loss at +1.5% net profit). Winning trades become 100% risk-free immediately, eliminating profitable +12% trades from reversing into stop-outs." },
                { title: "Multi-Timeframe 15m Trend Anchor", detail: "Resamples 5m bars to 15-minute intervals to enforce the 15m EMA-20 trend anchor, automatically vetoing 5m counter-trend trades and awarding a +5% confidence boost on macro alignment." }
            ]
        },
        {
            category: "19. AUTOMATIC iMAC ↔ CLOUD HEARTBEAT FAILOVER & SCALER SCHEMA LOCK (25-NOV-2026 POST-MORTEM)",
            icon: ShieldAlert,
            color: "text-cyan-400",
            borderColor: "border-cyan-500/20",
            bgColor: "bg-cyan-500/5",
            items: [
                { title: "Automatic 45s Heartbeat Leader Handoff", detail: "When the iMac is ON, it acts as Primary (Apple Silicon speed + TFT/RL) and sends a 15s SSH lease (45s TTL) keeping Oracle Cloud (129.225.125.13) in Hot Standby. Shutting down or sleeping the iMac automatically promotes Oracle Cloud to Active Primary within 45s (<1s on graceful exit) with zero duplicate orders or JWT clashes." },
                { title: "Sub-Model Scaler Schema Binding", detail: "Binds TFTEngine and ModelEngine directly to scaler.feature_names_in_ with safe reindexing and sub-agent exception isolation so retraining primary ensembles never breaks inference at market open." }
            ]
        },
        {
            category: "20. FUNNEL TIMEFRAME SYNC, SEBI LOT ALIGNMENT & MULTI-LAYER TTL CACHING (25-NOV-2026 EOD AUDIT)",
            icon: Zap,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "Gate 4 Intraday Timeframe Synchronization", detail: "Syncs analysis.model_scores.technical with the active 5m Intraday Sniper score on verified 5m/15m ORB breakouts, eliminating false self-vetoes caused by stale 1-Day technical scores (-1.0) that previously blocked 97% of winning 5m BUY_CE setups." },
                { title: "True MIDCPNIFTY (Nifty Midcap Select) & Strict Strike Guard", detail: "Remapped MIDCPNIFTY from ^NSMIDCP (~72,778 Nifty Midcap 100) to NIFTY_MID_SELECT.NS (~14,250 Nifty Midcap Select), added a dedicated Midcap Select constituent basket (BSE, Dixon, Persistent, Coforge, Polycab), and enforced strict strike+CE/PE suffix matching." },
                { title: "2026 SEBI Lot-Size & Risk-Cap Weekly Routing", detail: "Aligned lot sizes to live NSE specs (NIFTY 65 weekly, BANKNIFTY 30, FINNIFTY 60, MIDCPNIFTY 120), bound OTM strike stepping directly to RiskEngine.max_position_size, and enabled universal fallback to liquid NIFTY weekly options for small-capital accounts." },
                { title: "Multi-Layer Rate-Limit & Latency Shield", detail: "Added TTL caches across Angel One RMS get_funds (20s), Option Chain (10s), LTP (2s), Constituent Leaders (30s), and DataPipeline YFinance CSVs (45s intraday / 15m daily), cutting scan latency by ~90% and eliminating SmartAPI rate-limit errors." }
            ]
        },
        {
            category: "21. FULL INSTITUTIONAL F&O MICROSTRUCTURE, DELTA FLOOR & FUTURES BASIS GATES (25-NOV-2026)",
            icon: ShieldAlert,
            color: "text-purple-400",
            borderColor: "border-purple-500/20",
            bgColor: "bg-purple-500/5",
            items: [
                { title: "5-Depth Option Bid-Ask & Order-Book Imbalance (AngelClient.quote)", detail: "Implemented SmartAPI FULL marketData quotes on AngelClient, activating real 5-level NFO option bid/ask spread protection (>3.5% pause, >5.0% illiquidity veto) and L2 order-book imbalance telemetry." },
                { title: "Minimum |Delta| >= 0.25–0.28 Floor on OTM Stepping", detail: "Uses exact ScripMaster contract DTE and Black-Scholes Delta during capital-fit OTM stepping so small-capital accounts never step into deep-OTM (<0.25 Delta) lottery options." },
                { title: "Gate 7 Front-Month Futures Basis & ΔOI Buildup", detail: "Tracks live NIFTY/BANKNIFTY/FINNIFTY/MIDCPNIFTY futures premium/discount (Fut - Spot) and institutional ΔOI buildup, blocking Calls in futures backwardation traps (<-0.20%) and Puts against institutional Long Buildup." },
                { title: "Gate 8 Strike IV-Crush & Vega Guard", detail: "Solves Newton-Raphson strike IV alongside 252-day India VIX percentile before order placement, blocking naked option entries when strike IV is severely bloated at >85% IVP." }
            ]
        },
        {
            category: "22. ^NSEI OPTION-CHAIN NORMALIZATION & ZERO-OI WALL GUARD (26-NOV-2026 INTRADAY FIX)",
            icon: Zap,
            color: "text-amber-400",
            borderColor: "border-amber-500/20",
            bgColor: "bg-amber-500/5",
            items: [
                { title: "^NSEI -> NIFTY Option-Chain Mapping", detail: "Explicitly matched '^NSEI' alongside 'NIFTY' in AngelClient.get_option_chain() and strike calculators so autonomous scans never misroute Nifty 50 spot (~25,950) to non-existent BANKNIFTY 26000 strikes." },
                { title: "GEX Zero-OI False-Wall Prevention", detail: "Hardened GEXEngine.get_safety_gate() to verify is_live (total_ce_oi > 0) before checking Call/Put wall proximity, preventing empty OI snapshots from creating phantom Call Walls." }
            ]
        },
        {
            category: "23. REAL-MONEY EXECUTION HARDENING & MULTI-ACCOUNT SAFETY (01-DEC-2026 POST-AUDIT)",
            icon: ShieldAlert,
            color: "text-rose-400",
            borderColor: "border-rose-500/20",
            bgColor: "bg-rose-500/5",
            items: [
                { title: "IST Monitor Integrity & Immediate Exchange SL-L", detail: "Eliminated naive-vs-aware datetime crashes in monitor_live_positions_step() and /api/cloud/pulse, registered Angel One STOPLOSS_LIMIT immediately on every autopilot fill, synced 1-lot Target 1 profit-locks to Exchange SL, and verified SL cancellation before software exits." },
                { title: "Partial-Fill Protection & Non-Blocking Async Fan-Out", detail: "Fixed zero filledshares reporting as 100% filled, offloaded SmartExecutionEngine broker I/O to threads, returned PARTIAL_FILL with true broker fill prices, and restricted emergency MARKET exit fallbacks strictly to remaining unfilled quantity." },
                { title: "Thread-Safe Source-IP Sessions & Multi-Account Kill Switch", detail: "Replaced global requests.request patching with per-instance bound HTTP sessions, expanded /api/broker/emergency & Telegram /close_all across all active accounts (cancelling STOPLOSS varieties), unified the persistent per-account RiskEngine singleton, and stripped secrets from settings.json & API responses." }
            ]
        },
        {
            category: "24. EXPONENTIAL FITT DYNAMIC STRATEGY MATRIX — SHADOW OBSERVATORY (02-DEC-2026)",
            icon: Layers,
            color: "text-cyan-400",
            borderColor: "border-cyan-500/20",
            bgColor: "bg-cyan-500/5",
            items: [
                { title: "1,500-Cell FITT Matrix (5 Frequency × 5 Intensity × 6 Time × 10 Strategy Types)", detail: "Engineered backend/fitt_engine.py to dynamically adapt Frequency (0–10 trades/day + house-money bonus + 4x NSE fee gate), Intensity (Fractional Kelly + Winner Pyramiding + loss-streak deload), Time (6 intraday/DTE windows + stall exits), and 10 single-leg & multi-leg option structures across NIFTY, BANKNIFTY, FINNIFTY, and MIDCPNIFTY." },
                { title: "Dynamic SL, Multi-Stage TSL & Bayesian Win-Rate vs. R:R Optimizer", detail: "Computes ATR/VIX/DTE-calibrated Stop-Loss, Breakeven + Stage 1/2/3 Trailing Stop-Loss ladders, dynamic Target-1/Target-2 R:R ratios, and empirical Bayesian Win-Rate vs. R:R Expectancy (R) & Kelly fraction per (strategy, regime) cell." },
                { title: "Head-to-Head Shadow Revenue Comparator (/api/observatory/fitt/compare)", detail: "Benchmarks Upgraded Core Engine vs. FITT Lean Hybrid (4 strategies) vs. FITT Full Dynamic (10 strategies) on identical 5m bars net of NSE brokerage/STT to prove which system produces maximum revenue before live promotion." }
            ]
        },
        {
            category: "25. INTRADAY POST-MORTEM TIER 1 & TIER 2 OPTIMIZATION (02-DEC-2026)",
            icon: Target,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "Strict 82% Lunch-Lull Lockout & Isolated Multi-Account Breakers", detail: "Closed the 75% ORB flag bypass that allowed a 12:02 IST 78% midday trade (-₹2,739), synced global daily_loss_limit strictly to combined Doss + Daya capital so one account's loss never halts a green sibling account, and raised Doss's 1-lot floor to ₹15,000." },
                { title: "+12% / +18% (+10% Lock) / +20% T1 Ladder & Pre-Exit SL Reduction", detail: "Eliminated the +18% to +28% TSL dead zone that turned a +20.6% winner (+₹11,856 unrealized) into +2% (+₹1,150), added 30m time-decay trail tightening, and pre-reduced Exchange SL-L quantity BEFORE Target-1 partial scale-outs to prevent Angel One margin/double-sell races." },
                { title: "OCI 10.0.0.107 Persistence, 48h News Filter & Cloud Latency Cleanup", detail: "Persisted Daya's secondary static IP (10.0.0.107 -> 129.225.113.39) via systemd ExecStartPre drop-in, enforced a 48-hour RSS recency filter in news_scraper.py, cached missing optional ML imports (torch/gymnasium/pykalman), and staggered fresh SmartAPI logins by 1.2s." }
            ]
        },
        {
            category: "26. 5% RISK-PER-TRADE SIZING CAP & OPEN-POSITION EQUITY GUARD (03-DEC-2026)",
            icon: ShieldCheck,
            color: "text-amber-400",
            borderColor: "border-amber-500/20",
            bgColor: "bg-amber-500/5",
            items: [
                { title: "5% Max Account Risk-Per-Trade & 50% Exposure Cap", detail: "Replaced 98% single-trade allocation with Risk <= 5% * Equity / (LotCost * |SL%|) and a hard 50% exposure cap (35% below 80% conviction) so a single -16% SL stop-out never breaches the 10% daily loss circuit breaker." },
                { title: "Small-Account (<= ₹15k) -12% Initial SL Clamp", detail: "Keeps Doss's 1-lot affordability floor while automatically tightening initial Exchange SL-L to -12.0% whenever 1-lot exposure exceeds 65% of account cash." },
                { title: "Open-Position Equity Sync Guard", detail: "Prevents /api/cloud/pulse and /api/broker/funds from shrinking RiskEngine daily-loss and position-size caps to residual free cash while a live trade is open." }
            ]
        },
        {
            category: "27. SIGNAL & SUB-MODEL UPGRADES #1–#5 — RULE #34 (03-DEC-2026 POST-MORTEM)",
            icon: ShieldAlert,
            color: "text-rose-400",
            borderColor: "border-rose-500/20",
            bgColor: "bg-rose-500/5",
            items: [
                { title: "Daily-Reset 09:15 IST VWAP & Anti-Chase Exhaustion Guard", detail: "Replaced the 20-day cumulative VWAP bug in simulation_engine.py with true session-reset VWAP, and vetoed chasing extremes (BUY_PE with RSI < 28 or > 1.35x ATR below EMA-9; BUY_CE with RSI > 72 or > 1.35x ATR above EMA-9)." },
                { title: "No Blind Cross-Index Rerouting + Active Gate 6/7b Confluence", detail: "Disabled BANKNIFTY/FINNIFTY/MIDCPNIFTY -> NIFTY fallback substitution (100% of Dec 2-3 losses came from rerouted trades), required <= -0.25% / >= +0.25% constituent weighting in Gate 6, and added Gate 7b blocking PE entries into PCR > 1.05 + positive futures carry." },
                { title: "Zero-Weight Astro, Macro Opposition Veto & Pure-NumPy MTF + OB Imb Guard", detail: "Zero-weighted astro (-2.4% 15d lift), added Gate 4b Macro Opposition Veto + convergence dampening (35.6% WR against macro), replaced offline PyTorch TFT with pure-NumPy 5m+15m+30m sequence scoring, and required Gate 8 5-depth OB Imb >= 0.45 on option BUYs." }
            ]
        },
        {
            category: "28. OPTION A EXIT LADDER & UNLIMITED STAGE-4 RUNNER — RULE #35 (03-DEC-2026)",
            icon: TrendingUp,
            color: "text-emerald-400",
            borderColor: "border-emerald-500/20",
            bgColor: "bg-emerald-500/5",
            items: [
                { title: "Data-Calibrated Option A Ladder (-12% SL, BE +8%->+1.5%, Mid +12%->+6%, T1 +15%)", detail: "Across 494 NIFTY trades, 96% of winners (>=+12%) never dipped below -12% and only 5.5% reached +20%. Recalibrated SL cap to -12%, BE to +8% (+1.5%), Mid to +12% (+6%), T1 to +15% (50% scale or +10% 1-lot lock), and 20m time-decay tighten, lifting NIFTY Profit Factor from 1.91 to 2.16." },
                { title: "Unlimited Stage-4 Hyper-Gamma Runner (+100% -> +200%+)", detail: "Removed hard target_pct caps (+60%/+100%) and removed the 90m time-exit cutoff once Exchange SL is locked >= +10%, adding Stage 4 (+100%+ -> Peak - 10% trail) so runners ride unconstrained until trailing SL or 15:20 IST EOD." },
                { title: "GEX Wall Trail-Tightening Instead of Force-Exit", detail: "When pnl >= +18% near a Call/Put OI wall, tightens Exchange SL to Peak - 5% instead of force-exiting immediately, capturing wall rejections while riding wall-breakout squeezes." }
            ]
        }
    ];

    return (
        <div className="space-y-6 animate-in fade-in slide-in-from-right-4 duration-500 font-mono">
            {/* Main Knowledge Base Header */}
            <HUDCard title="RAG KNOWLEDGE BASE & QUANT PLAYBOOK VECTOR ENGINE" neonColor="cyan">
                <div className="p-6 space-y-6">
                    {/* Status Banner */}
                    <div className="flex flex-wrap items-center justify-between gap-4 text-xs text-cyan-300 bg-cyan-950/40 p-4 rounded-2xl border border-cyan-800/40">
                        <div className="flex items-center space-x-3">
                            <div className="p-2 rounded-xl bg-cyan-500/20 border border-cyan-500/40">
                                <BookOpen className="w-5 h-5 text-cyan-400" />
                            </div>
                            <div>
                                <div className="font-bold text-sm text-white flex items-center gap-2">
                                    <span>CHROMADB VECTOR MEMORY</span>
                                    <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
                                </div>
                                <div className="text-[10px] text-slate-400 mt-0.5">
                                    Embedded Semantic Knowledge Base for Playbooks, Historical Regimes & Personal Rules
                                </div>
                            </div>
                        </div>

                        {/* Collection Count Pills */}
                        <div className="flex flex-wrap gap-2 text-[10px]">
                            {ragStats?.collections && Object.entries(ragStats.collections).map(([col, count]) => (
                                <div key={col} className="px-2.5 py-1 rounded-lg bg-slate-900/90 border border-cyan-500/30 flex items-center gap-1.5">
                                    <span className="text-slate-400 capitalize">{col.replace('_', ' ')}:</span>
                                    <span className="text-cyan-300 font-bold">{count} docs</span>
                                </div>
                            ))}
                            <button
                                onClick={fetchRagStats}
                                className="p-1 text-slate-400 hover:text-cyan-300 transition"
                                title="Refresh RAG Stats"
                            >
                                <RefreshCw className="w-3.5 h-3.5" />
                            </button>
                        </div>
                    </div>

                    {/* Interactive RAG Search and Ingestion Grid */}
                    <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
                        {/* Search Explorer (7 cols) */}
                        <div className="lg:col-span-7 p-4 rounded-2xl bg-slate-900/90 border border-cyan-500/20 space-y-4">
                            <div className="flex items-center justify-between border-b border-white/5 pb-2">
                                <div className="flex items-center space-x-2 text-cyan-400 font-bold text-xs">
                                    <Search className="w-4 h-4" />
                                    <span>SEMANTIC VECTOR SEARCH</span>
                                </div>
                                <span className="text-[10px] text-slate-500">Cosine Distance Metric</span>
                            </div>

                            {/* Search Bar */}
                            <form onSubmit={handleSearch} className="space-y-2">
                                <div className="flex gap-2">
                                    <input
                                        type="text"
                                        value={searchQuery}
                                        onChange={(e) => setSearchQuery(e.target.value)}
                                        placeholder="Search playbooks (e.g. 'CPR breakout' or 'Budget day IV crush')..."
                                        className="flex-1 bg-slate-950 border border-slate-700 focus:border-cyan-500 rounded-lg px-3 py-2 text-xs text-white placeholder-slate-500 outline-none transition"
                                    />
                                    <button
                                        type="submit"
                                        disabled={searchLoading || !searchQuery.trim()}
                                        className="px-4 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-slate-950 font-bold text-xs flex items-center gap-1.5 disabled:opacity-50 transition"
                                    >
                                        {searchLoading ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
                                        <span>Search</span>
                                    </button>
                                </div>

                                <div className="flex items-center gap-2 text-[10px]">
                                    <span className="text-slate-400">Target Collection:</span>
                                    {['all', 'trading_playbook', 'historical_regimes', 'banking_research', 'trader_journal'].map((col) => (
                                        <button
                                            key={col}
                                            type="button"
                                            onClick={() => setSelectedCollection(col)}
                                            className={`px-2 py-0.5 rounded capitalize transition ${
                                                selectedCollection === col
                                                    ? 'bg-cyan-500/20 border border-cyan-500/50 text-cyan-300 font-bold'
                                                    : 'text-slate-500 hover:text-slate-300'
                                            }`}
                                        >
                                            {col.replace('_', ' ')}
                                        </button>
                                    ))}
                                </div>
                            </form>

                            {/* Search Results */}
                            <div className="space-y-2.5 max-h-[260px] overflow-y-auto pr-1">
                                {searchResults.length > 0 ? (
                                    searchResults.map((res, rIdx) => (
                                        <div key={rIdx} className="p-3 rounded-xl bg-slate-950/70 border border-cyan-500/20 space-y-1.5">
                                            <div className="flex items-center justify-between text-[10px]">
                                                <span className="px-2 py-0.5 rounded bg-cyan-500/10 text-cyan-300 border border-cyan-500/30 uppercase font-bold text-[9px]">
                                                    {res.collection?.replace('_', ' ')}
                                                </span>
                                                <span className="text-emerald-400 font-bold">
                                                    Match: {Math.round((res.similarity_score || 0) * 100)}%
                                                </span>
                                            </div>
                                            <p className="text-[11px] text-slate-300 whitespace-pre-wrap leading-relaxed">
                                                {res.document}
                                            </p>
                                        </div>
                                    ))
                                ) : (
                                    <div className="p-6 text-center text-slate-500 text-xs border border-dashed border-slate-800 rounded-xl">
                                        Type a trading question or query above to test semantic retrieval across your indexed knowledge base.
                                    </div>
                                )}
                            </div>
                        </div>

                        {/* Add Rule / Document Form (5 cols) */}
                        <div className="lg:col-span-5 p-4 rounded-2xl bg-slate-900/90 border border-purple-500/20 space-y-4">
                            <div className="flex items-center justify-between border-b border-white/5 pb-2">
                                <div className="flex items-center space-x-2 text-purple-400 font-bold text-xs">
                                    <PlusCircle className="w-4 h-4" />
                                    <span>ADD RULE / PLAYBOOK ENTRY</span>
                                </div>
                                <span className="text-[10px] text-slate-500">Live Ingestion</span>
                            </div>

                            <form onSubmit={handleAddDocument} className="space-y-3">
                                <div>
                                    <label className="text-[10px] text-slate-400 block mb-1">Target Knowledge Collection</label>
                                    <select
                                        value={newDocCollection}
                                        onChange={(e) => setNewDocCollection(e.target.value)}
                                        className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 outline-none focus:border-purple-500 font-mono"
                                    >
                                        <option value="trader_journal">Trader Journal & Personal Rules</option>
                                        <option value="trading_playbook">Trading Playbook (GEX, CPR, VWAP)</option>
                                        <option value="historical_regimes">Historical Market Regimes</option>
                                        <option value="banking_research">Banking Sector Research</option>
                                    </select>
                                </div>

                                <div>
                                    <label className="text-[10px] text-slate-400 block mb-1">Rule / Playbook Content</label>
                                    <textarea
                                        rows={4}
                                        value={newDocContent}
                                        onChange={(e) => setNewDocContent(e.target.value)}
                                        placeholder="e.g. 'Rule: If Bank Nifty opens with >1% gap up into Upper Call Wall, wait for first 15-min candle pullback before entering...'"
                                        className="w-full bg-slate-950 border border-slate-700 rounded-lg p-2.5 text-xs text-slate-200 placeholder-slate-500 outline-none focus:border-purple-500 font-mono leading-relaxed"
                                    />
                                </div>

                                {addSuccess && (
                                    <div className="text-[10px] text-slate-300 bg-slate-950 p-2 rounded-lg border border-purple-500/30">
                                        {addSuccess}
                                    </div>
                                )}

                                <button
                                    type="submit"
                                    disabled={addLoading || !newDocContent.trim()}
                                    className="w-full py-2 rounded-lg bg-purple-600 hover:bg-purple-500 text-white font-bold text-xs flex items-center justify-center gap-1.5 disabled:opacity-50 transition"
                                >
                                    {addLoading ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <PlusCircle className="w-3.5 h-3.5" />}
                                    <span>Index Into ChromaDB Vector Memory</span>
                                </button>
                            </form>
                        </div>
                    </div>

                    {/* Architectural Principles & Lessons Learned Grid */}
                    <div className="pt-2">
                        <div className="text-xs font-bold text-slate-400 uppercase tracking-wider mb-4 border-b border-slate-800 pb-2">
                            PERSISTED ARCHITECTURAL PATTERNS
                        </div>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                            {lessons.map((section, idx) => {
                                const IconComponent = section.icon;
                                return (
                                    <div key={idx} className={`p-5 rounded-2xl bg-slate-900/80 border ${section.borderColor} space-y-4`}>
                                        <div className="flex items-center space-x-2 border-b border-white/5 pb-2">
                                            <IconComponent className={`w-4 h-4 ${section.color}`} />
                                            <h3 className={`text-xs font-black uppercase tracking-wider ${section.color}`}>{section.category}</h3>
                                        </div>
                                        <div className="space-y-3">
                                            {section.items.map((item, itemIdx) => (
                                                <div key={itemIdx} className="space-y-1">
                                                    <div className="text-xs font-bold text-white flex items-center gap-1.5">
                                                        <CheckCircle2 className="w-3 h-3 text-emerald-400 shrink-0" />
                                                        {item.title}
                                                    </div>
                                                    <p className="text-[10px] text-slate-400 leading-relaxed pl-4">
                                                        {item.detail}
                                                    </p>
                                                </div>
                                            ))}
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    </div>
                </div>
            </HUDCard>
        </div>
    );
};

export default LessonsLearned;
