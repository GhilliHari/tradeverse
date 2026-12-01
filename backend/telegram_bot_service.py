import asyncio
import logging
import httpx
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from config import config
from kill_switch import KillSwitch

IST = ZoneInfo("Asia/Kolkata")
# Prevent httpx INFO logs from leaking Telegram Bot Token URLs into backend.log
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger("TelegramBotService")

class TelegramBotService:
    """
    Two-Way Interactive Telegram Command Bot for Tradeverse.
    Shares the live RiskEngine singleton from main.py and fans out /funds, /positions, /pnl,
    and /close_all across ALL active copy-trading Angel One accounts.
    """
    def __init__(self):
        self.kill_switch = KillSwitch()
        self._fallback_risk_engine = None
        self._running = False
        self._last_update_id = 0
        self._task = None

    @property
    def risk_engine(self):
        """Returns main.py's shared live RiskEngine singleton so /kill, /resume, /status, /pnl stay in sync."""
        try:
            import main as main_mod
            if getattr(main_mod, "risk_engine", None) is not None:
                return main_mod.risk_engine
        except Exception:
            pass
        if self._fallback_risk_engine is None:
            from risk_engine import RiskEngine
            self._fallback_risk_engine = RiskEngine()
        return self._fallback_risk_engine

    @property
    def bot_token(self):
        return config.TELEGRAM_BOT_TOKEN

    @property
    def authorized_chat_id(self):
        return str(config.TELEGRAM_CHAT_ID).strip() if config.TELEGRAM_CHAT_ID else None

    @property
    def enabled(self):
        return bool(self.bot_token)

    async def start(self):
        """Starts the Telegram polling daemon."""
        if not self.enabled:
            logger.info("ℹ️ Telegram Bot Service: Bot Token not configured. Polling inactive.")
            return

        self._running = True
        logger.info("🤖 Starting Two-Way Interactive Telegram Bot Daemon...")
        self._task = asyncio.create_task(self._poll_loop())

    async def stop(self):
        """Stops the Telegram polling daemon."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("🛑 Telegram Bot Service stopped.")

    async def _poll_loop(self):
        """Continuous long-polling loop against Telegram Bot API."""
        url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
        
        # Test connection & send startup alert if authorized
        if self.authorized_chat_id:
            await self._send_message(
                self.authorized_chat_id,
                "🟢 *Tradeverse Mobile Command Center Online*\n\n"
                "Interactive 2-Way control is active.\n"
                "Type `/help` to view available commands."
            )

        while self._running:
            try:
                from cluster_coordinator import is_cloud_standby
                if is_cloud_standby():
                    await asyncio.sleep(5)
                    continue
                params = {"timeout": 20, "offset": self._last_update_id + 1}
                async with httpx.AsyncClient(timeout=30.0) as client:
                    resp = await client.get(url, params=params)
                    if resp.status_code == 200:
                        data = resp.json()
                        if data.get("ok") and data.get("result"):
                            for update in data["result"]:
                                self._last_update_id = update["update_id"]
                                await self._handle_update(update)
                    else:
                        if resp.status_code == 409:
                            logger.warning("Telegram polling returned 409 Conflict (another instance active). Backing off 30s...")
                            await asyncio.sleep(30)
                        else:
                            logger.warning(f"Telegram polling returned {resp.status_code}: {resp.text}")
                            await asyncio.sleep(5)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Telegram poll loop error: {e}")
                await asyncio.sleep(5)

    async def _handle_update(self, update: dict):
        """Processes incoming Telegram messages and commands."""
        message = update.get("message")
        if not message:
            return

        chat_id = str(message.get("chat", {}).get("id"))
        text = message.get("text", "").strip()

        # Auto-bind TELEGRAM_CHAT_ID on first message if not yet set
        if not self.authorized_chat_id and chat_id:
            config.TELEGRAM_CHAT_ID = chat_id
            try:
                config.save()
            except Exception:
                pass
            logger.info(f"✅ Auto-registered Telegram Chat ID: {chat_id}")

        # Check authorization
        if self.authorized_chat_id and chat_id != self.authorized_chat_id:
            logger.warning(f"Unauthorized Telegram access attempt from Chat ID: {chat_id}")
            await self._send_message(
                chat_id,
                f"🚫 *Unauthorized Access*\nYour Chat ID `{chat_id}` is not authorized to control Tradeverse."
            )
            return

        if not text.startswith("/"):
            return

        parts = text.split()
        cmd = parts[0].lower()

        logger.info(f"📱 Processing Telegram Command: {cmd} from Chat: {chat_id}")

        if cmd in ["/start", "/help"]:
            await self._cmd_help(chat_id)
        elif cmd == "/status":
            await self._cmd_status(chat_id)
        elif cmd == "/funds":
            await self._cmd_funds(chat_id)
        elif cmd == "/pnl":
            await self._cmd_pnl(chat_id)
        elif cmd == "/bias":
            await self._cmd_bias(chat_id)
        elif cmd == "/positions":
            await self._cmd_positions(chat_id)
        elif cmd == "/mode":
            arg = parts[1].upper() if len(parts) > 1 else ""
            await self._cmd_mode(chat_id, arg)
        elif cmd == "/close_all":
            await self._cmd_close_all(chat_id)
        elif cmd == "/kill":
            await self._cmd_kill(chat_id)
        elif cmd == "/resume":
            await self._cmd_resume(chat_id)
        else:
            await self._send_message(
                chat_id,
                f"❓ Unknown command: `{cmd}`\nType `/help` to see the full command list."
            )

    async def _send_message(self, chat_id: str, text: str):
        """Sends a markdown message to the Telegram chat."""
        if not self.bot_token:
            return
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(url, json=payload)
        except Exception as e:
            logger.error(f"Failed to send Telegram reply: {e}")

    async def _cmd_help(self, chat_id: str):
        msg = (
            "🏛️ *TRADEVERSE 24/7 CLOUD COMMAND CENTER*\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "• `/status` — Live Angel One session, cloud autopilot & risk health\n"
            "• `/funds` — Real-time Angel One RMS cash & margin balance\n"
            "• `/pnl` — Today's live broker realized & unrealized P&L\n"
            "• `/positions` — Live Angel One open option positions\n"
            "• `/bias` — Live AI strategist bias & conviction\n"
            "• `/mode auto` | `/mode manual` — Switch autonomous mode\n"
            "• `/close_all` — ⚡ Emergency square-off all Angel One positions\n"
            "• `/kill` — 🔴 Engage Hard Kill Switch & pause autopilot\n"
            "• `/resume` — 🟢 Disengage Kill Switch & resume AUTO mode\n"
            "• `/help` — Show this reference menu\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        await self._send_message(chat_id, msg)

    async def _cmd_status(self, chat_id: str):
        from broker_factory import get_all_active_broker_clients
        is_kill = self.kill_switch.is_active()
        risk_stat = self.risk_engine.get_risk_status()
        now_str = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")

        active_clients = await asyncio.to_thread(get_all_active_broker_clients)
        acct_lines = []
        total_cash = 0.0
        any_conn = False
        for acct_id, broker, acct_dict in active_clients:
            is_conn = False
            cash = 0.0
            if broker and hasattr(broker, "is_connected") and "Mock" not in broker.__class__.__name__:
                is_conn = await asyncio.to_thread(broker.is_connected)
                if is_conn and hasattr(broker, "get_funds"):
                    f_res = await asyncio.to_thread(broker.get_funds)
                    cash = float((f_res or {}).get("availablecash") or 0.0)
            any_conn = any_conn or is_conn
            total_cash += cash
            icon = "🟢" if is_conn else "🔴"
            acct_lines.append(f"  {icon} *{acct_dict.get('name', acct_id)}* (`{acct_id}`): ₹{cash:,.2f}")

        status_emoji = "🔴 HALTED" if is_kill or risk_stat['circuit_breaker_status'] != "NOMINAL" else "🟢 NOMINAL"
        conn_str = "🟢 LIVE & CONNECTED" if any_conn else "🟡 RECONNECTING / STANDBY"

        msg = (
            f"📊 *TRADEVERSE 24/7 CLOUD STATUS*\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• *Broker*: Angel One SmartAPI ({len(active_clients)} accounts)\n"
            f"• *Session*: {conn_str}\n"
            + "\n".join(acct_lines) + "\n"
            f"• *Total Cash*: *₹{total_cash:,.2f}*\n"
            f"• *System Health*: {status_emoji}\n"
            f"• *Kill Switch*: {'🔴 ACTIVE' if is_kill else '🟢 DISENGAGED'}\n"
            f"• *Trading Mode*: `{config.TRADING_MODE}` / `{config.ENV}`\n"
            f"• *Daily Loss Cap*: ₹{risk_stat['daily_loss_limit']:,.2f}\n"
            f"• *Current Daily Loss*: ₹{risk_stat['current_daily_loss']:,.2f}\n"
            f"• *Timestamp*: `{now_str}`\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        await self._send_message(chat_id, msg)

    async def _cmd_funds(self, chat_id: str):
        try:
            from broker_factory import get_all_active_broker_clients
            active_clients = await asyncio.to_thread(get_all_active_broker_clients)
            lines = ["🏦 *ANGEL ONE LIVE RMS FUNDS (ALL ACCOUNTS)*\n━━━━━━━━━━━━━━━━━━━━━━━━"]
            total_avail = 0.0
            total_utilised = 0.0
            for acct_id, broker, acct_dict in active_clients:
                funds = await asyncio.to_thread(broker.get_funds) if hasattr(broker, "get_funds") else {}
                avail = float(funds.get("availablecash") or 0.0)
                utilised = float(funds.get("utiliseddebits") or 0.0)
                total_avail += avail
                total_utilised += utilised
                lines.append(f"• *{acct_dict.get('name', acct_id)}* (`{acct_id}`): *₹{avail:,.2f}* (Used: ₹{utilised:,.2f})")
            lines.append(f"• *Combined Available Cash*: `*₹{total_avail:,.2f}*`")
            lines.append(f"• *Combined Utilised*: `₹{total_utilised:,.2f}`")
            lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
            await self._send_message(chat_id, "\n".join(lines))
        except Exception as e:
            await self._send_message(chat_id, f"❌ Error fetching Angel One funds: {e}")

    async def _cmd_pnl(self, chat_id: str):
        try:
            from broker_factory import get_all_active_broker_clients
            active_clients = await asyncio.to_thread(get_all_active_broker_clients)
            total_pnl = 0.0
            realised = 0.0
            unrealised = 0.0
            open_cnt = 0
            acct_lines = []
            for acct_id, broker, acct_dict in active_clients:
                positions = await asyncio.to_thread(broker.positions) if hasattr(broker, "positions") else []
                a_pnl = sum(float(p.get("pnl") or 0.0) for p in (positions or []))
                a_real = sum(float(p.get("realised") or 0.0) for p in (positions or []))
                a_unr = sum(float(p.get("unrealised") or 0.0) for p in (positions or []))
                a_open = sum(1 for p in (positions or []) if int(p.get("netqty", 0) or 0) != 0)
                total_pnl += a_pnl
                realised += a_real
                unrealised += a_unr
                open_cnt += a_open
                acct_lines.append(f"  • *{acct_dict.get('name', acct_id)}*: `₹{a_pnl:+,.2f}` ({a_open} open)")
            risk_stat = self.risk_engine.get_risk_status()

            msg = (
                f"💰 *LIVE ANGEL ONE P&L SUMMARY*\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
                + "\n".join(acct_lines) + "\n"
                f"• *Combined Broker P&L*: `₹{total_pnl:+,.2f}`\n"
                f"• *Realized P&L*: `₹{realised:+,.2f}`\n"
                f"• *Unrealized P&L*: `₹{unrealised:+,.2f}`\n"
                f"• *Open Positions*: `{open_cnt}`\n"
                f"• *Remaining Loss Allowance*: `₹{risk_stat.get('remaining_loss_allowance', 0.0):,.2f}`\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━"
            )
            await self._send_message(chat_id, msg)
        except Exception as e:
            await self._send_message(chat_id, f"❌ Error retrieving P&L: {e}")

    async def _cmd_bias(self, chat_id: str):
        try:
            import main as main_mod
            if main_mod.intelligence and main_mod.initialization_status.get("ready"):
                res = await asyncio.to_thread(main_mod.intelligence.run_analysis, "^NSEBANK", False)
                sig = res.get("final_signal", "HOLD")
                conf = res.get("confidence", 0)
                regime = res.get("regime", "NOMINAL")
                rec = res.get("trade_recommendation", {}) or {}
                msg = (
                    f"🧠 *LIVE AI CORTEX BIAS (BANKNIFTY)*\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"• *Signal*: `{sig}`\n"
                    f"• *Conviction*: `{conf}%`\n"
                    f"• *Market Regime*: `{regime}`\n"
                    f"• *Recommended Strike*: `{rec.get('strike', 'ATM')} {rec.get('option_type', '')}`\n"
                    f"• *Reasoning*: _{rec.get('reasoning', 'Monitoring live confluence')}_\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━"
                )
            else:
                msg = "⏳ *AI Intelligence Core is still initializing...*"
            await self._send_message(chat_id, msg)
        except Exception as e:
            await self._send_message(chat_id, f"❌ Error computing AI bias: {e}")

    async def _cmd_positions(self, chat_id: str):
        try:
            from broker_factory import get_all_active_broker_clients
            active_clients = await asyncio.to_thread(get_all_active_broker_clients)
            lines = ["💼 *ACTIVE ANGEL ONE POSITIONS (ALL ACCOUNTS)*\n━━━━━━━━━━━━━━━━━━━━━━━━"]
            total_open = 0
            for acct_id, broker, acct_dict in active_clients:
                positions = await asyncio.to_thread(broker.positions) if hasattr(broker, "positions") else []
                open_pos = [p for p in (positions or []) if int(p.get("netqty", 0) or 0) != 0]
                for p in open_pos:
                    total_open += 1
                    tsym = p.get("tradingsymbol")
                    qty = int(p.get("netqty", 0))
                    avg = float(p.get("buyavgprice") or p.get("sellavgprice") or 0.0)
                    ltp = float(p.get("ltp") or 0.0)
                    pnl = float(p.get("pnl") or (ltp - avg) * qty)
                    lines.append(
                        f"• *[{acct_dict.get('name', acct_id)}] {tsym}* (`{qty} Qty`)\n"
                        f"  Entry: `₹{avg:,.2f}` | LTP: `₹{ltp:,.2f}` | P&L: `*₹{pnl:+,.2f}*`"
                    )

            if total_open == 0:
                await self._send_message(
                    chat_id,
                    "💼 *ACTIVE POSITIONS*\n━━━━━━━━━━━━━━━━━━━━━━━━\nNo open live positions on any Angel One account right now."
                )
                return

            lines.append("━━━━━━━━━━━━━━━━━━━━━━━━")
            await self._send_message(chat_id, "\n".join(lines))
        except Exception as e:
            await self._send_message(chat_id, f"❌ Error fetching positions: {e}")

    async def _cmd_mode(self, chat_id: str, mode_arg: str):
        if mode_arg not in ("AUTO", "MANUAL"):
            await self._send_message(
                chat_id,
                f"⚙️ Current Mode: `{config.TRADING_MODE}`\nUsage: `/mode auto` or `/mode manual`"
            )
            return
        config.TRADING_MODE = mode_arg
        config.save()
        await self._send_message(
            chat_id,
            f"✅ *Trading Mode Updated*\nNew Mode: `{config.TRADING_MODE}` (24/7 Cloud Offline Ready)"
        )

    async def _cmd_close_all(self, chat_id: str):
        try:
            logger.warning("⚡ TELEGRAM COMMAND: SQUARING OFF ALL ACTIVE TRADES ACROSS ALL ACCOUNTS")
            from broker_factory import get_all_active_broker_clients
            active_clients = await asyncio.to_thread(get_all_active_broker_clients)

            async def _liq_one(acct_id, broker, acct_dict):
                name = acct_dict.get("name", acct_id)
                if broker and hasattr(broker, "liquidate_all_positions"):
                    ok = await asyncio.to_thread(broker.liquidate_all_positions)
                    return f"• *{name}* (`{acct_id}`): {'✅ SQUARED OFF' if ok else '❌ FAILED — CHECK BROKER APP'}"
                return f"• *{name}* (`{acct_id}`): ⚠️ Liquidation unsupported"

            results = await asyncio.gather(
                *[_liq_one(aid, brk, ad) for aid, brk, ad in active_clients],
                return_exceptions=True
            )
            lines = [str(r) if not isinstance(r, Exception) else f"• ❌ Error: {r}" for r in results]
            await self._send_message(
                chat_id,
                "⚡ *MULTI-ACCOUNT EMERGENCY SQUARE-OFF*\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━\n"
                + "\n".join(lines) + "\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━"
            )
        except Exception as e:
            await self._send_message(chat_id, f"❌ Square-off error: {e}")

    async def _cmd_kill(self, chat_id: str):
        self.kill_switch.activate("Telegram Mobile Command")
        self.risk_engine.trigger_circuit_breaker(True, "Telegram Hard Kill Switch")
        config.TRADING_MODE = "MANUAL"
        config.save()
        logger.warning("🔴 HARD KILL SWITCH ENGAGED VIA TELEGRAM")
        await self._send_message(
            chat_id,
            "🛑 *HARD KILL SWITCH ENGAGED*\n\n"
            "• All automated order placement has been **HALTED** (`TRADING_MODE = MANUAL`).\n"
            "• Risk engine circuit breaker set to **HALTED**.\n"
            "• Send `/resume` when you are ready to restart autonomous trading."
        )

    async def _cmd_resume(self, chat_id: str):
        self.kill_switch.deactivate()
        self.risk_engine.trigger_circuit_breaker(False, "Telegram Resume Command")
        config.TRADING_MODE = "AUTO"
        config.save()
        logger.info("🟢 HARD KILL SWITCH DISENGAGED VIA TELEGRAM")
        await self._send_message(
            chat_id,
            "🟢 *SYSTEM RESUMED (AUTO / LIVE)*\n\n"
            "• Kill Switch has been **DEACTIVATED**.\n"
            "• Risk engine state is **NOMINAL**.\n"
            "• 24/7 Cloud Autonomous trade execution (`AUTO`) has resumed."
        )

# Global Singleton
telegram_bot = TelegramBotService()
