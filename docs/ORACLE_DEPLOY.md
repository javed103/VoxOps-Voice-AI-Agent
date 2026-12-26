# Deploy VoxOps 24/7 on Oracle Cloud Always Free (€0/month)

Runs VoxOps (`backend`, `frontend`, and `Caddy` automatic HTTPS) on any **Oracle Cloud Always Free Ubuntu VM** (both **ARM64 Ampere** and **x86_64 AMD** supported).

## 1. Open Ports 80 & 443 in Oracle Cloud
1. **Oracle Console → Networking → Virtual Cloud Networks → Security List → Ingress Rules:**
   - Add **TCP `80`** from `0.0.0.0/0`
   - Add **TCP `443`** from `0.0.0.0/0`
2. **Inside your Oracle Ubuntu VM (SSH):**
   ```bash
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```

## 2. Install Docker
```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker
```

## 3. Clone & Configure `.env`
```bash
git clone https://github.com/javed103/VoxOps-Voice-AI-Agent.git
cd VoxOps-Voice-AI-Agent
cp .env.example .env
nano .env
```
Set your `GROQ_API_KEY` (and optional `SMTP_*` / `TWILIO_*` keys) plus a free permanent HTTPS domain using `sslip.io` (replace `<YOUR_ORACLE_IP>` with your VM's public IP):
```env
VOXOPS_DOMAIN=voxops.<YOUR_ORACLE_IP>.sslip.io
```
*(Or use your own DuckDNS / custom `.de` domain pointing an A-record to `<YOUR_ORACLE_IP>`.)*

## 4. Launch 24/7 with Automatic HTTPS
```bash
docker compose -f docker-compose.prod.yml up -d --build
```
Check status:
```bash
docker compose -f docker-compose.prod.yml ps
```

## 5. Live URLs
- **Operator Console:** `https://voxops.<YOUR_ORACLE_IP>.sslip.io/`
- **Unlimited Free Mobile Call (Doctor):** `https://voxops.<YOUR_ORACLE_IP>.sslip.io/call/praxis-dr-weber`
- **Health Check:** `https://voxops.<YOUR_ORACLE_IP>.sslip.io/api/health`
- **Twilio Inbound Webhook (when you have paying customers):** `https://voxops.<YOUR_ORACLE_IP>.sslip.io/api/telephony/twilio/incoming`
