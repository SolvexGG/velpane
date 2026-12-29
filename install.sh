#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=0
NO_RESTART=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        --no-restart) NO_RESTART=1 ;;
    esac
done
if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] No files or services will be modified."
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/desktop-dashboard-app"
VERSIONS_DIR="$APP_HOME/versions"
BIN_DIR="$HOME/.local/bin"
CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/desktop-dashboard"
PLUGINS_DIR="$CFG_DIR/plugins"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/desktop-dashboard"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

APP_VERSION="$(python3 -c 'import re, pathlib; m=re.search(r"__version__\s*=\s*[\x27\"]([^\x27\"]+)[\x27\"]", pathlib.Path("'"$SCRIPT_DIR"'/src/dashboard/__init__.py").read_text()); print(m.group(1) if m else "9.0")' 2>/dev/null || echo "9.0")"
GIT_SHA="$(git -C "$SCRIPT_DIR" rev-parse HEAD 2>/dev/null || echo "local-$APP_VERSION")"
SHORT_SHA="${GIT_SHA:0:7}"

run_cmd() {
    if [[ "$DRY_RUN" -eq 1 ]]; then
        echo "[dry-run] $*"
    else
        "$@"
    fi
}

echo "Installing Desktop Dashboard v$APP_VERSION ($SHORT_SHA) safely via atomic versioned staging..."

run_cmd mkdir -p "$APP_HOME" "$VERSIONS_DIR" "$BIN_DIR" "$CFG_DIR" "$PLUGINS_DIR" "$STATE_DIR" "$SYSTEMD_DIR" "$AUTOSTART_DIR" "$APPS_DIR"

if [[ "$DRY_RUN" -eq 0 ]]; then
    # 1. Stage into an isolated directory and validate BEFORE touching the active installation
    STAGING_DIR="$VERSIONS_DIR/.${SHORT_SHA}-$$.staging"
    rm -rf "$STAGING_DIR"
    mkdir -p "$STAGING_DIR"
    cp -r "$SCRIPT_DIR/src/dashboard" "$STAGING_DIR/dashboard"

    if ! python3 -m compileall -q "$STAGING_DIR/dashboard"; then
        rm -rf "$STAGING_DIR"
        echo "ERROR: Syntax validation failed in staged package; existing installation untouched." >&2
        exit 1
    fi

    python3 - <<PYEOF
import json, datetime, pathlib
meta = {
    "commit": "$GIT_SHA",
    "version": "$APP_VERSION",
    "installed_at": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
}
pathlib.Path("$STAGING_DIR/version_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
PYEOF

    # 2. If a flat legacy $APP_HOME/dashboard directory exists, migrate it into versions/ first
    if [[ -d "$APP_HOME/dashboard" && ! -L "$APP_HOME/dashboard" ]]; then
        LEGACY_DIR="$VERSIONS_DIR/legacy-prev"
        rm -rf "$LEGACY_DIR"
        mkdir -p "$LEGACY_DIR"
        cp -r "$APP_HOME/dashboard" "$LEGACY_DIR/dashboard"
        ln -sfn "versions/legacy-prev" "$APP_HOME/current.tmp"
        mv -Tf "$APP_HOME/current.tmp" "$APP_HOME/current"
        mv "$APP_HOME/dashboard" "$APP_HOME/.dashboard.flat.$$.bak"
        ln -sfn "current/dashboard" "$APP_HOME/dashboard.tmp"
        mv -Tf "$APP_HOME/dashboard.tmp" "$APP_HOME/dashboard"
        rm -rf "$APP_HOME/.dashboard.flat.$$.bak"
    fi

    # 3. Promote validated staging directory and atomically flip current / previous symlinks
    TARGET_DIR="$VERSIONS_DIR/$SHORT_SHA"
    rm -rf "$TARGET_DIR"
    mv "$STAGING_DIR" "$TARGET_DIR"

    OLD_CURRENT=""
    if [[ -L "$APP_HOME/current" ]]; then
        OLD_CURRENT="$(readlink "$APP_HOME/current")"
    fi
    if [[ -n "$OLD_CURRENT" && "$OLD_CURRENT" != "versions/$SHORT_SHA" ]]; then
        ln -sfn "$OLD_CURRENT" "$APP_HOME/previous.tmp"
        mv -Tf "$APP_HOME/previous.tmp" "$APP_HOME/previous"
    fi

    ln -sfn "versions/$SHORT_SHA" "$APP_HOME/current.tmp"
    mv -Tf "$APP_HOME/current.tmp" "$APP_HOME/current"
    ln -sfn "current/dashboard" "$APP_HOME/dashboard.tmp"
    mv -Tf "$APP_HOME/dashboard.tmp" "$APP_HOME/dashboard"

    # 4. Install systemd units, autostart, and Mint Settings entry
    cp "$SCRIPT_DIR/packaging/systemd/desktop-dashboard.service" "$SYSTEMD_DIR/"
    cp "$SCRIPT_DIR/packaging/systemd/desktop-dashboard.timer" "$SYSTEMD_DIR/"
    cp "$SCRIPT_DIR/packaging/systemd/desktop-dashboard-update-check.service" "$SYSTEMD_DIR/"
    cp "$SCRIPT_DIR/packaging/systemd/desktop-dashboard-update-check.timer" "$SYSTEMD_DIR/"
    cp "$SCRIPT_DIR/packaging/autostart/desktop-dashboard.desktop" "$AUTOSTART_DIR/"
    cp "$SCRIPT_DIR/packaging/desktop/desktop-dashboard-settings.desktop" "$APPS_DIR/"
    if [[ -f "$SCRIPT_DIR/scripts/brave_study_lock.user.js" ]]; then
        cp "$SCRIPT_DIR/scripts/brave_study_lock.user.js" "$CFG_DIR/brave_study_lock.user.js"
    fi

    # 5. Write CLI wrappers (all resolve through $APP_HOME/dashboard -> current/dashboard)
    declare -A WRAPPERS=(
        ["dashboard-update"]="python3 -m dashboard.runner"
        ["dashboard-widget"]="python3 -OO -m dashboard.widget"
        ["dashboard-settings"]="python3 -m dashboard.settings_app"
        ["dashboard-news"]="python3 -m dashboard.news_cli"
        ["dashboard-agenda"]="python3 -m dashboard.agenda_cli"
        ["dashboard-hw"]="python3 -m dashboard.hardware_cli"
        ["dashboard-agent"]="python3 -OO -m dashboard.agent_widget"
        ["dashboard-diary"]="python3 -OO -m dashboard.diary_overlay"
        ["dashboard-study"]="python3 -OO -m dashboard.study_overlay"
        ["dashboard-roast"]="python3 -OO -m dashboard.roast_overlay"
        ["dashboard-doctor"]="python3 -m dashboard.doctor"
        ["dashboard-toggle"]="python3 -m dashboard.power"
        ["dashboard-updater"]="python3 -m dashboard.updater_cli"
    )
    for name in "${!WRAPPERS[@]}"; do
        cmd="${WRAPPERS[$name]}"
        cat > "$BIN_DIR/$name" <<EOF
#!/usr/bin/env bash
exec env PYTHONPATH="$APP_HOME" $cmd "\$@"
EOF
        chmod +x "$BIN_DIR/$name"
    done

    cat > "$BIN_DIR/dashboard-agent-stop" <<EOF
#!/usr/bin/env bash
exec env PYTHONPATH="$APP_HOME" python3 -c "from dashboard.config import AppPaths; from dashboard.agent_backend import stop_agent_services; stop_agent_services(AppPaths.detect())"
EOF
    chmod +x "$BIN_DIR/dashboard-agent-stop"

    cat > "$BIN_DIR/dashboard-upgrade" <<EOF
#!/usr/bin/env bash
set -euo pipefail
REPO_DIR="\${DASHBOARD_REPO_DIR:-$SCRIPT_DIR}"
BRANCH=""
PASS_ARGS=()
while [[ \$# -gt 0 ]]; do
    case "\$1" in
        --branch) BRANCH="\${2:-}"; shift 2 ;;
        *) PASS_ARGS+=("\$1"); shift ;;
    esac
done
if [[ ! -d "\$REPO_DIR/.git" ]]; then
    echo "Git repo not found at \$REPO_DIR. Clone it first or set DASHBOARD_REPO_DIR." >&2
    exit 1
fi
echo "Updating Desktop Dashboard from GitHub (\$REPO_DIR)..."
if [[ -n "\$BRANCH" ]]; then
    git -C "\$REPO_DIR" fetch origin
    git -C "\$REPO_DIR" checkout "\$BRANCH"
fi
git -C "\$REPO_DIR" pull --ff-only
exec bash "\$REPO_DIR/install.sh" "\${PASS_ARGS[@]}"
EOF
    chmod +x "$BIN_DIR/dashboard-upgrade"

    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APPS_DIR" 2>/dev/null || true
    fi

    # 6. Refresh snapshot, sync update state & enable both timers
    "$BIN_DIR/dashboard-update" --render-only || true
    "$BIN_DIR/dashboard-updater" status >/dev/null 2>&1 || true
    systemctl --user daemon-reload 2>/dev/null || true
    systemctl --user enable --now desktop-dashboard.timer 2>/dev/null || true
    systemctl --user enable --now desktop-dashboard-update-check.timer 2>/dev/null || true

    # 7. Restart running widget cleanly
    if [[ "$NO_RESTART" -eq 0 && -n "${DISPLAY:-}" ]]; then
        pkill -f "dashboard\.widget" 2>/dev/null || true
        sleep 0.4
        nohup "$BIN_DIR/dashboard-widget" >/dev/null 2>&1 &
        echo "Restarted dashboard-widget (v$APP_VERSION)."
    fi

    echo ""
    echo "Install complete (v$APP_VERSION · $SHORT_SHA)!"
    echo "  Check for updates:           dashboard-updater check"
    echo "  Switch / rollback version:   dashboard-updater switch"
    echo "  Health & RAM audit:          dashboard-doctor"
else
    echo "[dry-run] Would stage into $VERSIONS_DIR/$SHORT_SHA, validate, atomically flip current/previous symlinks, and install 12 CLI wrappers + systemd update-check timer"
fi
