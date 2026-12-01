import logging
import os
import time
from config import config

# Absolute path so KillSwitch works identically regardless of current working directory
KILL_SWITCH_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kill_switch.lock")

logger = logging.getLogger(__name__)

class KillSwitch:
    """
    Emergency Stop mechanism for the Trading System.
    """
    def __init__(self, broker_client=None):
        self.broker = broker_client

    def activate(self, reason="Manual Activation"):
        """
        Activates the Kill Switch:
        1. Sets system state to STOPPED via persistent lock file.
        2. Liquidates positions & cancels open orders if a broker client is attached.
        """
        logger.critical(f"🛑 KILL SWITCH ACTIVATED: {reason}")
        
        # 1. Create Lock File atomically
        tmp_path = f"{KILL_SWITCH_FILE}.tmp"
        with open(tmp_path, "w") as f:
            f.write(f"ACTIVATED at {time.ctime()}\nReason: {reason}\n")
        os.replace(tmp_path, KILL_SWITCH_FILE)
            
        # 2. Cancel Orders / Liquidate if broker attached
        if self.broker and hasattr(self.broker, "liquidate_all_positions"):
            try:
                self.broker.liquidate_all_positions()
            except Exception as e:
                logger.error(f"Failed to liquidate broker during Kill Switch: {e}")
        
    def deactivate(self):
        """
        Deactivates the Kill Switch (Manual Reset).
        """
        import os
        if os.path.exists(KILL_SWITCH_FILE):
            os.remove(KILL_SWITCH_FILE)
            logger.info("✅ Kill Switch DEACTIVATED. System resuming.")
        else:
            logger.info("Kill Switch was not active.")

    def is_active(self):
        """
        Checks if the Kill Switch is active.
        """
        import os
        return os.path.exists(KILL_SWITCH_FILE)

    def get_status(self):
        if self.is_active():
            try:
                with open(KILL_SWITCH_FILE, "r") as f:
                    details = f.read().strip()
            except: details = "Active (Unknown Reason)"
            return {"status": "KILLED", "details": details}
        return {"status": "NOMINAL", "details": "System Running"}
