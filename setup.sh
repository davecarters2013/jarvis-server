#!/bin/bash
# Richtet Jarvis IM Container ein. Wird von install.sh gestartet und darf mehrfach laufen.
set -euo pipefail
BASE="${1:?Quelle fehlt}"
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
echo "[1/4] Grundpakete"
apt-get update -qq
apt-get install -y -qq curl ca-certificates python3 nodejs npm git >/dev/null
id jarvis >/dev/null 2>&1 || useradd -m -s /bin/bash jarvis

echo "[2/4] Jarvis-Server"
install -d /opt/jarvis
install -d -o root -g jarvis -m 750 /etc/jarvis
curl -fsSL "$BASE/jarvis_server.py" -o /opt/jarvis/jarvis_server.py
curl -fsSL "$BASE/jarvis" -o /usr/local/bin/jarvis
chmod 755 /usr/local/bin/jarvis
if [ ! -s /etc/jarvis/code ]; then
  python3 -c 'import secrets; a="ABCDEFGHJKMNPQRSTUVWXYZ23456789"; print("-".join("".join(secrets.choice(a) for _ in range(4)) for _ in range(4)))' > /etc/jarvis/code
fi
chown root:jarvis /etc/jarvis/code; chmod 640 /etc/jarvis/code
cat > /etc/systemd/system/jarvis.service <<'U'
[Unit]
Description=Jarvis-Server
After=network-online.target
Wants=network-online.target

[Service]
User=jarvis
Environment=HOME=/home/jarvis
# Optional: JARVIS_CLAUDE_MODEL=..., JARVIS_CHATGPT_MODEL=..., JARVIS_GEMINI_MODEL=...
EnvironmentFile=-/etc/jarvis/modelle.env
ExecStart=/usr/bin/python3 /opt/jarvis/jarvis_server.py
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
U

echo "[3/4] Programme von Claude, ChatGPT und Gemini"
als() { runuser -u jarvis -- env -i HOME=/home/jarvis USER=jarvis SHELL=/bin/bash LANG=C.UTF-8 PATH=/home/jarvis/.local/bin:/usr/local/bin:/usr/bin:/bin "$@"; }
cd /home/jarvis
als bash -c 'command -v claude >/dev/null || curl -fsSL https://claude.ai/install.sh | bash' || echo "  Claude Code ließ sich nicht installieren."
command -v codex >/dev/null || npm install -g --no-fund --no-audit --loglevel=error @openai/codex || echo "  Codex ließ sich nicht installieren."
if [ "$(getconf PAGESIZE)" = 4096 ]; then
  als bash -c 'command -v agy >/dev/null || curl -fsSL https://antigravity.google/cli/install.sh | bash' || echo "  Antigravity ließ sich nicht installieren."
else
  echo "  Gemini übersprungen: Der Kernel nutzt keine 4-KB-Speicherseiten."
fi
for p in claude codex agy; do als bash -c "command -v $p >/dev/null && $p --version >/dev/null 2>&1" && echo "  $p: startet" || echo "  $p: startet nicht"; done
# Gemini soll nur antworten: keine Befehle, keine Dateien, keine Webseiten, keine Zusatzwerkzeuge
als mkdir -p /home/jarvis/.gemini/antigravity-cli
[ -s /home/jarvis/.gemini/antigravity-cli/settings.json ] || als tee /home/jarvis/.gemini/antigravity-cli/settings.json >/dev/null <<'J'
{
  "toolPermission": "strict",
  "enableTerminalSandbox": true,
  "permissions": { "deny": ["command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "mcp(*)"] }
}
J

echo "[4/4] Privates Netz (Tailscale)"
command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh >/dev/null
# Ohne TUN-Gerät: So sind am Proxmox-Host keine Sonderrechte nötig
sed -i 's/^FLAGS=.*/FLAGS="--tun=userspace-networking"/' /etc/default/tailscaled
systemctl daemon-reload
systemctl restart tailscaled
systemctl enable -q jarvis
systemctl restart jarvis
