# Jarvis-Server

Verbindet die Jarvis-App mit den offiziellen Kommandozeilen-Programmen von Claude (Claude Code), ChatGPT (Codex) und Gemini (Antigravity). Angemeldet wird mit den eigenen Konten, API-Schlüssel sind nicht nötig.

In der Shell des Proxmox-Hosts:

    bash -c "$(curl -fsSL https://raw.githubusercontent.com/davecarters2013/jarvis-server/main/install.sh)"

Läuft auf Intel/AMD (amd64) und ARM (arm64, z. B. Raspberry Pi 5). Auf dem Pi 5 braucht Gemini einen Kernel mit 4-KB-Speicherseiten (`getconf PAGESIZE` zeigt 4096), das Skript weist darauf hin.

Im Container: `jarvis login`, `jarvis test`, `jarvis code`, `jarvis update`, `jarvis log`.

- Nur für die eigene Nutzung gedacht. Es gelten die Limits und Regeln der jeweiligen Abos.
- Der Server lauscht nur lokal und ist allein über das eigene Tailscale-Netz erreichbar, zusätzlich geschützt durch den Zugangscode. Nicht mit `tailscale funnel` oder einer Portfreigabe öffentlich machen.
- Dieses Verzeichnis enthält keine Zugangsdaten.
