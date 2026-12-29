#!/bin/bash
# Jarvis-Server für Proxmox. In der Shell des Proxmox-Hosts ausführen.
# Legt einen neuen Container an und ändert nichts an bestehenden.
set -euo pipefail
BASE="${JARVIS_BASE:-https://raw.githubusercontent.com/davecarters2013/jarvis-server/main}"
BRIDGE="${BRIDGE:-vmbr0}"
stop() { echo "Abbruch: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || stop "Bitte als root ausführen."
command -v pct >/dev/null || stop "Das ist kein Proxmox-Host."
[ -d "/sys/class/net/$BRIDGE" ] || stop "Netzwerk $BRIDGE fehlt. Starte mit BRIDGE=<name> davor."
ARCH="$(dpkg --print-architecture)"
case "$ARCH" in arm64) MATCH='(arm64|aarch64)' ;; amd64) MATCH='amd64' ;; *) stop "Prozessor $ARCH wird nicht unterstützt." ;; esac

# Raspberry Pi 5: Der Standard-Kernel nutzt 16-KB-Speicherseiten, das Gemini-Programm braucht 4 KB
if [ "$(getconf PAGESIZE)" != 4096 ]; then
  echo "Hinweis: Dieser Kernel nutzt $(($(getconf PAGESIZE) / 1024))-KB-Speicherseiten. Gemini läuft so nicht, Claude und ChatGPT voraussichtlich schon."
  echo "Abhilfe auf dem Raspberry Pi: In /boot/firmware/config.txt unter [all] die Zeile"
  echo "    kernel=kernel8.img"
  echo "ergänzen, Pi neu starten und dieses Skript erneut ausführen. Der Neustart unterbricht alle Container."
  read -r -p "Trotzdem ohne Gemini weitermachen? [j/N] " ok
  [[ "$ok" =~ ^[jJyY]$ ]] || stop "Nichts geändert."
fi

CT="${CT:-$(pvesh get /cluster/nextid)}"
STORE="${STORE:-$(pvesm status -content rootdir | awk 'NR>1 && $3=="active"{print $1; exit}')}"
TSTORE="$(pvesm status -content vztmpl | awk 'NR>1 && $3=="active"{print $1; exit}')"
[ -n "$STORE" ] && [ -n "$TSTORE" ] || stop "Kein passender Speicher gefunden."
RAM=2048; [ "$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)" -ge 7000 ] && RAM=3072
echo "Neuer Container $CT „jarvis“ ($ARCH): 2 Kerne, $RAM MB RAM, 10 GB auf $STORE, Netzwerk $BRIDGE (DHCP)."
read -r -p "Anlegen? [j/N] " ok
[[ "$ok" =~ ^[jJyY]$ ]] || stop "Nichts geändert."

# Zuerst die Vorlagenliste von Proxmox (Debian 13, sonst 12), sonst das Debian-Abbild von linuxcontainers.org
pveam update >/dev/null || true
LIST="$(pveam available 2>/dev/null | awk '{print $2}' | grep -iE "^debian.*$MATCH" || true)"
TPL="$(grep -iE '(debian-?13|trixie)' <<<"$LIST" | sort -V | tail -1 || true)"
[ -n "$TPL" ] || TPL="$(grep -iE '(debian-?12|bookworm)' <<<"$LIST" | sort -V | tail -1 || true)"
if [ -n "$TPL" ]; then
  echo "Vorlage: $TPL"
  pveam list "$TSTORE" | grep -qF "$TPL" || pveam download "$TSTORE" "$TPL"
else
  SRC="https://images.linuxcontainers.org/images/debian/trixie/$ARCH/default"
  DAY="$(curl -fsSL "$SRC/" | grep -oE '[0-9]{8}_[0-9]{2}(:|%3A)[0-9]{2}' | sed 's/%3A/:/' | sort -u | tail -1 || true)"
  [ -n "$DAY" ] || stop "Keine Debian-Vorlage für $ARCH gefunden."
  TPL="debian-13-lxc_${DAY%%_*}_$ARCH.tar.xz"
  FILE="$(pvesm path "$TSTORE:vztmpl/$TPL")"
  echo "Vorlage: $TPL von linuxcontainers.org"
  if [ ! -s "$FILE" ]; then
    curl -fL --progress-bar "$SRC/$DAY/rootfs.tar.xz" -o "$FILE.teil"
    SUM="$(curl -fsSL "$SRC/$DAY/SHA256SUMS" | awk '$2 ~ /^[*]?rootfs.tar.xz$/{print $1}')"
    [ -n "$SUM" ] && echo "$SUM  $FILE.teil" | sha256sum -c --quiet || { rm -f "$FILE.teil"; stop "Die Prüfsumme der Vorlage stimmt nicht."; }
    mv "$FILE.teil" "$FILE"
  fi
fi
pct create "$CT" "$TSTORE:vztmpl/$TPL" --hostname jarvis --arch "$ARCH" --ostype debian --unprivileged 1 --features nesting=1 \
  --cores 2 --memory "$RAM" --swap 512 --rootfs "$STORE:10" --net0 "name=eth0,bridge=$BRIDGE,ip=dhcp" --onboot 1
pct start "$CT"
echo "Warte auf Internet im Container ..."
for _ in $(seq 1 30); do pct exec "$CT" -- getent hosts deb.debian.org >/dev/null 2>&1 && break; sleep 2; done
pct exec "$CT" -- getent hosts deb.debian.org >/dev/null || stop "Container $CT hat kein Internet."

curl -fsSL "$BASE/setup.sh" -o /tmp/jarvis-setup.sh
pct push "$CT" /tmp/jarvis-setup.sh /root/setup.sh
rm -f /tmp/jarvis-setup.sh
pct exec "$CT" -- bash /root/setup.sh "$BASE"

echo; echo "== Tailscale: Öffne den Link und melde dich an =="
pct exec "$CT" -- tailscale up --hostname=jarvis || stop "Tailscale fehlt noch. Weiter mit: pct enter $CT, dann tailscale up"
echo; echo "Falls gleich ein Link erscheint, erlaube dort HTTPS."
pct exec "$CT" -- tailscale serve --bg 8787 || echo "Später nachholen im Container: tailscale serve --bg 8787"
pct exec "$CT" -- jarvis login
echo; pct exec "$CT" -- jarvis test || true
echo; pct exec "$CT" -- jarvis code
echo; echo "Fertig. Später erreichst du alles mit: pct enter $CT, dann jarvis"
