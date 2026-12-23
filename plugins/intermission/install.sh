#!/usr/bin/env bash
set -euo pipefail

# Optional installer & toggle for Velpane's Study Mode Intermission Video plugin.
# Installs into ~/.config/desktop-dashboard/intermission/ and survives Velpane upgrades.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${HOME}/.config/desktop-dashboard"
INSTALL_DIR="${CONFIG_DIR}/intermission"
CONFIG_FILE="${CONFIG_DIR}/config.json"
SYSTEMD_DIR="${HOME}/.config/systemd/user"
SERVICE_NAME="velpane-intermission.service"
SERVICE_FILE="${SYSTEMD_DIR}/${SERVICE_NAME}"

usage() {
    cat <<'EOF'
Usage: ./install.sh [--install | --enable | --disable | --status | --uninstall]

  --install    Install daemon, whitelist video players, and enable systemd service (default)
  --enable     Enable and start velpane-intermission.service
  --disable    Disable and stop velpane-intermission.service (keeps clips & daemon)
  --status     Show systemd service status and clip readiness
  --uninstall  Disable service and remove installed daemon + unit file (keeps your .mp4 clips unless deleted manually)
EOF
}

ACTION="install"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --install) ACTION="install"; shift ;;
        --enable) ACTION="enable"; shift ;;
        --disable) ACTION="disable"; shift ;;
        --status) ACTION="status"; shift ;;
        --uninstall) ACTION="uninstall"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage; exit 2 ;;
    esac
done

if [[ "${ACTION}" == "enable" ]]; then
    systemctl --user enable --now "${SERVICE_NAME}"
    echo "Enabled & started ${SERVICE_NAME}."
    exit 0
fi

if [[ "${ACTION}" == "disable" ]]; then
    systemctl --user disable --now "${SERVICE_NAME}" 2>/dev/null || true
    echo "Disabled & stopped ${SERVICE_NAME}."
    exit 0
fi

if [[ "${ACTION}" == "status" ]]; then
    if [[ -f "${INSTALL_DIR}/velpane_intermission_daemon.py" ]]; then
        python3 "${INSTALL_DIR}/velpane_intermission_daemon.py" --check || true
    else
        echo "Plugin not installed in ${INSTALL_DIR}."
    fi
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user status "${SERVICE_NAME}" --no-pager || true
    fi
    exit 0
fi

if [[ "${ACTION}" == "uninstall" ]]; then
    if command -v systemctl >/dev/null 2>&1; then
        systemctl --user disable --now "${SERVICE_NAME}" 2>/dev/null || true
        rm -f "${SERVICE_FILE}"
        systemctl --user daemon-reload 2>/dev/null || true
    else
        rm -f "${SERVICE_FILE}"
    fi
    rm -f "${INSTALL_DIR}/velpane_intermission_daemon.py"
    echo "Uninstalled ${SERVICE_NAME} and removed daemon script."
    echo "Your local clips (if any) in ${INSTALL_DIR} were kept untouched."
    exit 0
fi

echo "==> Installing optional Velpane Intermission Video plugin..."

if [[ ! -f "${SCRIPT_DIR}/velpane_intermission_daemon.py" ]]; then
    echo "ERROR: Missing velpane_intermission_daemon.py in ${SCRIPT_DIR}" >&2
    exit 1
fi

# 1. Check available video player (mpv preferred, vlc or ffplay fallback)
PLAYER_FOUND=""
for candidate in mpv vlc ffplay; do
    if command -v "${candidate}" >/dev/null 2>&1; then
        PLAYER_FOUND="${candidate}"
        break
    fi
done
if [[ -z "${PLAYER_FOUND}" ]]; then
    echo "WARNING: Neither mpv, vlc, nor ffplay was found in PATH."
    echo "         Install one for playback (recommended: sudo apt install mpv)."
else
    echo "    Video player detected: ${PLAYER_FOUND}"
fi

# 2. Install daemon (and copy local clips if placed beside this script)
mkdir -p "${INSTALL_DIR}"
install -m 0755 "${SCRIPT_DIR}/velpane_intermission_daemon.py" "${INSTALL_DIR}/velpane_intermission_daemon.py"
for clip in velpane_break_start.mp4 velpane_break_end.mp4; do
    if [[ -f "${SCRIPT_DIR}/${clip}" ]]; then
        install -m 0644 "${SCRIPT_DIR}/${clip}" "${INSTALL_DIR}/${clip}"
        echo "    Installed local clip -> ${INSTALL_DIR}/${clip}"
    fi
done
echo "    Installed daemon -> ${INSTALL_DIR}/velpane_intermission_daemon.py"

# 3. Whitelist video players in Study Mode allowed_apps so Study Mode never blocks playback
mkdir -p "${CONFIG_DIR}"
python3 - "${CONFIG_FILE}" <<'PYEOF'
import json
import os
import shutil
import sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
players = ["mpv", "vlc", "ffplay"]

if cfg_path.is_file():
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    backup = cfg_path.with_suffix(".json.bak.intermission")
    if not backup.exists():
        shutil.copy2(cfg_path, backup)
else:
    data = {}

study = data.get("study")
if not isinstance(study, dict):
    study = {}
    data["study"] = study

allowed = study.get("allowed_apps")
if not isinstance(allowed, list):
    allowed = []

lower_existing = {str(x).lower() for x in allowed}
added = []
for p in players:
    if p not in lower_existing:
        allowed.append(p)
        added.append(p)

study["allowed_apps"] = allowed

tmp_path = cfg_path.with_suffix(".json.tmp")
tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
os.replace(tmp_path, cfg_path)

if added:
    print(f"    Whitelisted in Study Mode allowed_apps: {', '.join(added)}")
else:
    print("    Study Mode allowed_apps already permits video players.")
PYEOF

# 4. Install and enable user systemd service
mkdir -p "${SYSTEMD_DIR}"
DISPLAY_VAL="${DISPLAY:-:0}"
cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=Velpane Study Mode Intermission Overlay
After=graphical-session.target

[Service]
Type=simple
Environment=DISPLAY=${DISPLAY_VAL}
Environment=VELPANE_INTERMISSION_DIR=${INSTALL_DIR}
ExecStart=/usr/bin/env python3 ${INSTALL_DIR}/velpane_intermission_daemon.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

if command -v systemctl >/dev/null 2>&1; then
    systemctl --user import-environment DISPLAY XAUTHORITY PULSE_SERVER XDG_RUNTIME_DIR 2>/dev/null || true
    systemctl --user daemon-reload
    systemctl --user enable --now "${SERVICE_NAME}"
    echo "    Enabled & started systemd user service: ${SERVICE_NAME}"
else
    echo "WARNING: systemctl not found; start manually with:"
    echo "         python3 ${INSTALL_DIR}/velpane_intermission_daemon.py &"
fi

echo ""
MISSING_CLIPS=0
for clip in velpane_break_start.mp4 velpane_break_end.mp4; do
    if [[ ! -f "${INSTALL_DIR}/${clip}" ]]; then
        MISSING_CLIPS=1
    fi
done

if [[ "${MISSING_CLIPS}" -eq 1 ]]; then
    echo "Next step: place your own break-start and break-end clips in:"
    echo "  ${INSTALL_DIR}/velpane_break_start.mp4"
    echo "  ${INSTALL_DIR}/velpane_break_end.mp4"
    echo ""
fi

echo "Done! Velpane Intermission plugin is installed."
echo "Check setup:       ./install.sh --status"
echo "Test break start:  python3 ${INSTALL_DIR}/velpane_intermission_daemon.py --test-start"
echo "Test break end:    python3 ${INSTALL_DIR}/velpane_intermission_daemon.py --test-end"
echo "Toggle off/on:     ./install.sh --disable  |  ./install.sh --enable"
echo "Uninstall:         ./install.sh --uninstall"
