"""Live System Monitor module (zero external deps, /proc/stat + /proc/meminfo + /proc/diskstats + non-blocking TCP ping)."""

from __future__ import annotations

import glob
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

# Match whole physical block devices (sda, vda, nvme0n1, mmcblk0) — skip partitions (sda1, nvme0n1p1)
WHOLE_DISK_RE = re.compile(r"^(?:sd[a-z]|vd[a-z]|hd[a-z]|xvd[a-z]|nvme\d+n\d+|mmcblk\d+)$")


class LiveSystemSampler:
    """Zero-bloat stateful sampler for CPU %, RAM, Windows-Task-Manager-style Disk Active %, and Ping."""

    def __init__(self) -> None:
        self._prev_cpu: tuple[int, int] | None = None
        self._prev_disk_io_ms: int | None = None
        self._prev_disk_ts: float | None = None
        self._ping_ms: float | None = None
        self._ping_lock = threading.Lock()
        self._ping_active = threading.Event()
        self._ping_active.set()
        self._ping_thread_started = False
        self._gpu_cache_val: int | None = None
        self._gpu_cache_ts: float = 0.0
        self._prev_gpu_idle_ms: int | None = None
        self._prev_gpu_ts: float | None = None

    def set_active(self, active: bool) -> None:
        """Pause or resume background ping probes (0 wakeups while hidden/collapsed)."""
        if active:
            self._ping_active.set()
        else:
            self._ping_active.clear()

    def _start_ping_worker(self) -> None:
        if self._ping_thread_started:
            return
        self._ping_thread_started = True

        def loop() -> None:
            while True:
                self._ping_active.wait()
                val: float | None = None
                for host, port in (("1.1.1.1", 443), ("8.8.8.8", 443)):
                    t0 = time.monotonic()
                    try:
                        with socket.create_connection((host, port), timeout=1.5):
                            val = (time.monotonic() - t0) * 1000.0
                            break
                    except OSError:
                        continue
                with self._ping_lock:
                    self._ping_ms = val
                time.sleep(10.0)

        t = threading.Thread(target=loop, name="sysmon-ping", daemon=True)
        t.start()

    def _read_cpu_pct(self) -> int:
        try:
            with open("/proc/stat", "r", encoding="utf-8") as handle:
                first = handle.readline().split()
            vals = [int(x) for x in first[1:9]]
            idle = vals[3] + vals[4]
            total = sum(vals)
        except (OSError, ValueError, IndexError):
            return 0
        if self._prev_cpu is None:
            self._prev_cpu = (idle, total)
            return 0
        prev_idle, prev_total = self._prev_cpu
        self._prev_cpu = (idle, total)
        d_total = total - prev_total
        d_idle = idle - prev_idle
        if d_total <= 0:
            return 0
        return max(0, min(100, int(round((1.0 - (d_idle / float(d_total))) * 100.0))))

    def _read_ram(self) -> tuple[float, float, int]:
        mem_total_kb = 0
        mem_avail_kb = 0
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("MemTotal:"):
                        mem_total_kb = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        mem_avail_kb = int(line.split()[1])
                    if mem_total_kb and mem_avail_kb:
                        break
        except (OSError, ValueError, IndexError):
            pass
        used_gb = max(0.0, (mem_total_kb - mem_avail_kb) / (1024 * 1024))
        total_gb = max(0.1, mem_total_kb / (1024 * 1024))
        ram_pct = int(round((used_gb / total_gb) * 100))
        return used_gb, total_gb, ram_pct

    def _read_disk_active_pct(self) -> int:
        """Compute Windows Task Manager-style Disk Active Time % from /proc/diskstats field 13 (io_time_ms)."""
        total_io_ms = 0
        now = time.monotonic()
        try:
            for line in Path("/proc/diskstats").read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) < 13:
                    continue
                if WHOLE_DISK_RE.match(parts[2]):
                    total_io_ms += int(parts[12])
        except (OSError, ValueError, IndexError):
            return 0

        if self._prev_disk_io_ms is None or self._prev_disk_ts is None:
            self._prev_disk_io_ms = total_io_ms
            self._prev_disk_ts = now
            return 0

        dt_ms = (now - self._prev_disk_ts) * 1000.0
        d_io = total_io_ms - self._prev_disk_io_ms
        self._prev_disk_io_ms = total_io_ms
        self._prev_disk_ts = now
        if dt_ms <= 0:
            return 0
        return max(0, min(100, int(round((d_io / dt_ms) * 100.0))))

    def _read_gpu_pct(self) -> int | None:
        """Read true GPU busy % from Linux sysfs (AMD gpu_busy_percent, Intel RC6 idle residency) or nvidia-smi."""
        # 1) AMD amdgpu / compatible DRM sysfs busy percentage (zero subprocesses)
        for p in sorted(glob.glob("/sys/class/drm/card*/device/gpu_busy_percent")):
            try:
                val = int(Path(p).read_text(encoding="utf-8").strip())
                return max(0, min(100, val))
            except (OSError, ValueError):
                continue

        # 2) Intel iGPU (i915 / xe) true active duty cycle via RC6/idle residency delta (same counter as turbostat)
        rc6_relpaths = (
            "gt/gt0/rc6_residency_ms",
            "power/rc6_residency_ms",
            "device/tile0/gt0/gtidle/idle_residency_ms",
        )
        for card_dir in sorted(glob.glob("/sys/class/drm/card[0-9]")):
            base = Path(card_dir)
            for rel in rc6_relpaths:
                p_rc6 = base / rel
                if p_rc6.exists():
                    try:
                        idle_ms = int(p_rc6.read_text(encoding="utf-8").strip())
                    except (OSError, ValueError):
                        continue
                    now = time.monotonic()
                    if self._prev_gpu_idle_ms is None or self._prev_gpu_ts is None:
                        self._prev_gpu_idle_ms = idle_ms
                        self._prev_gpu_ts = now
                        return 0
                    dt_ms = (now - self._prev_gpu_ts) * 1000.0
                    d_idle = idle_ms - self._prev_gpu_idle_ms
                    self._prev_gpu_idle_ms = idle_ms
                    self._prev_gpu_ts = now
                    if dt_ms <= 0.0 or d_idle < 0:
                        return 0
                    busy_pct = int(round((1.0 - (d_idle / dt_ms)) * 100.0))
                    return max(0, min(100, busy_pct))

        # 3) Fallback if RC6 residency is unavailable: Intel actual frequency (drops to 0 MHz in RC6)
        act_pairs = (
            ("gt/gt0/rps_act_freq_mhz", "gt/gt0/rps_max_freq_mhz"),
            ("gt_act_freq_mhz", "gt_max_freq_mhz"),
        )
        for card_dir in sorted(glob.glob("/sys/class/drm/card[0-9]")):
            base = Path(card_dir)
            for act_n, max_n in act_pairs:
                p_act, p_max = base / act_n, base / max_n
                if p_act.exists() and p_max.exists():
                    try:
                        f_act = float(p_act.read_text(encoding="utf-8").strip())
                        f_max = float(p_max.read_text(encoding="utf-8").strip())
                        if f_max > 0.0:
                            return max(0, min(100, int(round((f_act / f_max) * 100.0))))
                    except (OSError, ValueError):
                        continue

        # 3) NVIDIA fallback (throttled to once every 4s)
        if Path("/proc/driver/nvidia/version").exists():
            now = time.monotonic()
            if (now - self._gpu_cache_ts) < 4.0:
                return self._gpu_cache_val
            self._gpu_cache_ts = now
            smi = shutil.which("nvidia-smi")
            if smi:
                try:
                    res = subprocess.run(
                        [smi, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                        capture_output=True,
                        text=True,
                        timeout=1.0,
                        check=False,
                    )
                    if res.returncode == 0 and res.stdout.strip():
                        self._gpu_cache_val = max(0, min(100, int(res.stdout.strip().splitlines()[0].strip())))
                        return self._gpu_cache_val
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
        return None

    def sample(self, *, include_details: bool = True) -> dict[str, Any]:
        cpu_pct = self._read_cpu_pct()
        gpu_pct = self._read_gpu_pct()
        used_gb, total_gb, ram_pct = self._read_ram()
        if gpu_pct is not None:
            status = f"CPU {cpu_pct}% · GPU {gpu_pct}% · RAM {ram_pct}%"
            gpu_str = f"{gpu_pct}%"
        else:
            status = f"CPU {cpu_pct}% · RAM {ram_pct}%"
            gpu_str = "N/A"
        if not include_details:
            self.set_active(False)
            return {"status": status, "items": []}

        self.set_active(True)
        self._start_ping_worker()
        disk_pct = self._read_disk_active_pct()
        with self._ping_lock:
            ping_ms = self._ping_ms
        ping_str = f"{ping_ms:.0f} ms" if ping_ms is not None else "Offline"

        return {
            "status": status,
            "items": [
                {"label": "CPU", "value": f"{cpu_pct}%"},
                {"label": "GPU", "value": gpu_str},
                {"label": "Memory", "value": f"{used_gb:.2f} / {total_gb:.1f} GB ({ram_pct}%)"},
                {"label": "Disk Active", "value": f"{disk_pct}%"},
                {"label": "Ping", "value": ping_str},
            ],
        }


_DEFAULT_SAMPLER = LiveSystemSampler()


def read_system_stats(*, include_details: bool = True) -> dict[str, Any]:
    return _DEFAULT_SAMPLER.sample(include_details=include_details)
