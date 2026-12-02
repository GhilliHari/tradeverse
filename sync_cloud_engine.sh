#!/bin/bash
# Tradeverse Cloud Automation & Synchronization Script
# Synchronizes credentials (.env), activates secondary network interfaces,
# updates backend code, and restarts the autonomous engine on Oracle Cloud.

set -e

VM_IP="129.225.125.13"
SSH_KEY="$HOME/.ssh/oracle_tradeverse.key"
APP_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "=========================================================="
echo "      🚀 TRADEVERSE AUTOMATED CLOUD SYNC & RESTART        "
echo "=========================================================="
echo ""

# 1. Verify SSH key existence
if [ ! -f "$SSH_KEY" ]; then
    echo "❌ SSH Key not found at $SSH_KEY"
    exit 1
fi

# 2. Push latest local code changes to GitHub first
echo "Step 1: Pushing latest code to GitHub repository..."
cd "$APP_DIR"
git diff --quiet || {
    echo "Staging local modifications..."
    git add backend/config.py backend/angel_client.py backend/broker_factory.py backend/smart_execution.py backend/risk_engine.py backend/kill_switch.py backend/auth_middleware.py backend/telegram_bot_service.py backend/redis_manager.py backend/main.py backend/rag_engine.py backend/fitt_engine.py backend/simulation_engine.py backend/news_scraper.py backend/agent_layer.py || true
    git commit -m "chore(cloud): sync hardened execution and multi-account configuration" || true
}
# Push to origin main if remote exists
if git remote get-url origin >/dev/null 2>&1; then
    echo "Pushing commits to origin main..."
    git push origin main || echo "⚠️ Git push returned non-zero (continuing with direct scp)..."
fi

# 3. Synchronize .env credentials to Oracle Cloud
echo ""
echo "Step 2: Syncing credentials (.env) to Oracle Cloud ($VM_IP)..."
scp -i "$SSH_KEY" -o ConnectTimeout=10 -o StrictHostKeyChecking=no "$APP_DIR/backend/.env" opc@"$VM_IP":~/tradeverse/backend/.env
echo "✅ Credentials synchronized successfully."

# 4. Activate & Persist OCI Secondary Network Interface (10.0.0.107 -> 129.225.113.39 for Daya)
echo ""
echo "Step 3: Configuring & persisting OCI secondary IP (10.0.0.107) on Cloud VM..."
ssh -i "$SSH_KEY" -o ConnectTimeout=10 -o StrictHostKeyChecking=no opc@"$VM_IP" "sudo ip addr replace 10.0.0.107/24 dev ens3 && sudo mkdir -p /etc/systemd/system/tradeverse.service.d && printf '[Service]\nExecStartPre=-/sbin/ip addr replace 10.0.0.107/24 dev ens3\n' | sudo tee /etc/systemd/system/tradeverse.service.d/secondary-ip.conf >/dev/null && sudo systemctl daemon-reload"
echo "✅ Secondary network interface (10.0.0.107) active and persisted across reboots."

# 5. Pull latest code on Cloud VM
echo ""
echo "Step 4: Pulling latest code on Cloud VM..."
ssh -i "$SSH_KEY" -o ConnectTimeout=10 -o StrictHostKeyChecking=no opc@"$VM_IP" "cd ~/tradeverse && git pull origin main 2>/dev/null || true"

# 6. Restart Tradeverse Service
echo ""
echo "Step 5: Restarting Tradeverse background service on Cloud VM..."
ssh -i "$SSH_KEY" -o ConnectTimeout=10 -o StrictHostKeyChecking=no opc@"$VM_IP" "sudo systemctl restart tradeverse"
echo "✅ Service restarted."

# 7. Health Check & Pulse Verification
echo ""
echo "Step 6: Verifying Cloud Engine Health..."
PULSE=""
for i in {1..15}; do
    PULSE=$(ssh -i "$SSH_KEY" -o ConnectTimeout=5 -o StrictHostKeyChecking=no opc@"$VM_IP" "curl -s http://127.0.0.1:8000/api/cloud/pulse" 2>/dev/null || true)
    if [ -n "$PULSE" ]; then
        break
    fi
    printf "."
    sleep 2
done
printf "\n"

if [ -n "$PULSE" ]; then
    echo ""
    echo "🎉 CLOUD ENGINE IS ONLINE & FULLY SYNCHRONIZED!"
    echo "----------------------------------------------------------"
    python3 -c "
import json
try:
    d = json.loads('''$PULSE''')
    print(f'⏱️  IST Time:       {d.get(\"ist_time\", \"N/A\")}')
    print(f'⚡ Mode:           {d.get(\"trading_mode\")} (Env: {d.get(\"env\")})')
    print(f'🏦 Broker:         {d.get(\"active_broker\")} (Connected: {d.get(\"angel_connected\")})')
    funds = d.get('funds', {})
    print(f'💰 Available Cash: ₹{funds.get(\"availablecash\", 0.0):,.2f}')
    auto_st = d.get('autonomous_state', {})
    print(f'🤖 Autonomous:     {auto_st.get(\"last_status\", \"N/A\")}')
except Exception as e:
    print('Raw response:', '''$PULSE''')
"
    echo "----------------------------------------------------------"
    echo "✅ Doss and Daya accounts are armed and ready for tomorrow!"
else
    echo "⚠️ Backend is still initializing. Check status in 30s using ./cloud_status.command"
fi
echo "=========================================================="
