# Study Mode Intermission Video Plugin (Optional)

Plays fullscreen, borderless, always-on-top intermission clips (such as anime eyecatchers or custom transition animations) with audio whenever a **Velpane Study Mode** break starts or ends.

- **Optional & decoupled:** Touches zero core Velpane files, uses Python stdlib only, and has **0% overhead** when not installed or disabled.
- **Bring your own clips:** No copyrighted media is bundled in the repository. Drop any two `.mp4` clips into `~/.config/desktop-dashboard/intermission/`.
- **Upgrade-safe:** Installed into `~/.config/desktop-dashboard/intermission/` and managed as a `systemd --user` service.

## Prerequisites

Install at least one supported video player (`mpv` recommended for lowest RAM/CPU):

```bash
sudo apt install -y mpv
```

*(Also supports `vlc` and `ffplay` as automatic fallbacks.)*

## Install

```bash
cd plugins/intermission
chmod +x install.sh
./install.sh
```

Then place your two clips in `~/.config/desktop-dashboard/intermission/`:

- `velpane_break_start.mp4` — played when a Study Mode break begins
- `velpane_break_end.mp4` — played when the break ends and focus resumes

## Test & Toggle

```bash
# Verify player & clip files
./install.sh --status

# Preview clips fullscreen immediately
python3 ~/.config/desktop-dashboard/intermission/velpane_intermission_daemon.py --test-start
python3 ~/.config/desktop-dashboard/intermission/velpane_intermission_daemon.py --test-end

# Temporarily disable or re-enable
./install.sh --disable
./install.sh --enable

# Uninstall service & daemon (keeps your .mp4 clips intact)
./install.sh --uninstall
```

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `VELPANE_INTERMISSION_DIR` | `~/.config/desktop-dashboard/intermission` | Folder containing `velpane_break_start.mp4` and `velpane_break_end.mp4` |
| `VELPANE_STATUS_URL` | `http://127.0.0.1:17420/study-status` | Local Velpane Study Mode status endpoint |
| `VELPANE_INTERMISSION_POLL` | `1.0` | Poll interval in seconds |
| `VELPANE_INTERMISSION_VOLUME` | `125` | `mpv` playback volume (`0–200`) |
| `VELPANE_VIDEO_PLAYER` | *(auto)* | Force a specific player (`mpv`, `vlc`, or `ffplay`) |
