"""Pluggable public tunnel / proxy manager for Velpane's Coaching MCP server.

Supports:
  - ngrok (recommended free default; reads live HTTPS URL from 127.0.0.1:4040/api/tunnels)
  - cloudflared (parses trycloudflare.com URL from stderr)
  - custom (user-supplied command template with {port} or static public URL)
  - none (localhost-only mode)

Automatically tears down spawned tunnel processes on stop() or interpreter exit.
"""

from __future__ import annotations

import atexit
import json
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from typing import Any

URL_RE = re.compile(r"https://[a-zA-Z0-9._-]+(?:\.[a-zA-Z]{2,})(?::\d+)?")


class CoachingTunnelManager:
    """Lifecycle manager for an optional public HTTPS tunnel in front of localhost MCP."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._provider: str = "none"
        self._public_url: str = ""
        self._last_error: str = ""
        self._port: int = 17421
        atexit.register(self.stop)

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            if self._provider == "custom" and self._public_url and self._proc is None:
                running = True
            return {
                "provider": self._provider,
                "running": running,
                "port": self._port,
                "public_url": self._public_url,
                "mcp_endpoint": f"{self._public_url.rstrip('/')}/mcp" if self._public_url else "",
                "last_error": self._last_error,
            }

    def start(
        self,
        *,
        port: int,
        provider: str = "ngrok",
        custom_cmd: str = "",
        static_public_url: str = "",
        wait_timeout_sec: float = 8.0,
    ) -> dict[str, Any]:
        self.stop()
        prov = str(provider or "none").strip().lower()
        with self._lock:
            self._provider = prov
            self._port = int(port)
            self._public_url = ""
            self._last_error = ""

        if prov == "none":
            return {"ok": True, **self.status()}

        if prov == "custom":
            static_clean = str(static_public_url or "").strip().rstrip("/")
            cmd_template = str(custom_cmd or "").strip()
            if static_clean and not cmd_template:
                with self._lock:
                    self._public_url = static_clean
                return {"ok": True, **self.status()}
            if not cmd_template:
                return self._fail("Custom tunnel selected, but neither command nor public URL is set.")
            cmd = shlex.split(cmd_template.replace("{port}", str(int(port))))
            return self._spawn_and_discover(
                cmd,
                static_fallback=static_clean,
                discover_fn=self._discover_from_stderr,
                wait_timeout_sec=wait_timeout_sec,
            )

        if prov == "ngrok":
            ngrok_bin = shutil.which("ngrok")
            if not ngrok_bin:
                return self._fail(
                    "ngrok not found in PATH. Install ngrok (free tier) or switch tunnel provider in Coaching Settings."
                )
            cmd = [ngrok_bin, "http", f"127.0.0.1:{int(port)}", "--log=stdout"]
            return self._spawn_and_discover(
                cmd,
                static_fallback="",
                discover_fn=self._discover_ngrok_api,
                wait_timeout_sec=wait_timeout_sec,
            )

        if prov == "cloudflared":
            cf_bin = shutil.which("cloudflared")
            if not cf_bin:
                return self._fail(
                    "cloudflared not found in PATH. Install cloudflared or switch tunnel provider."
                )
            cmd = [cf_bin, "tunnel", "--url", f"http://127.0.0.1:{int(port)}"]
            return self._spawn_and_discover(
                cmd,
                static_fallback="",
                discover_fn=self._discover_from_stderr,
                wait_timeout_sec=wait_timeout_sec,
            )

        return self._fail(f"Unsupported tunnel provider: {prov}")

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._public_url = ""
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass

    def _fail(self, msg: str) -> dict[str, Any]:
        with self._lock:
            self._last_error = msg
        return {"ok": False, "error": msg, **self.status()}

    def _spawn_and_discover(
        self,
        cmd: list[str],
        *,
        static_fallback: str,
        discover_fn: Any,
        wait_timeout_sec: float,
    ) -> dict[str, Any]:
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            return self._fail(f"Failed to launch tunnel command: {exc}")

        with self._lock:
            self._proc = proc

        url = discover_fn(proc, wait_timeout_sec) or static_fallback
        if not url:
            self.stop()
            return self._fail("Tunnel started, but no public HTTPS URL was detected before timeout.")

        with self._lock:
            self._public_url = url.rstrip("/")
        return {"ok": True, **self.status()}

    @staticmethod
    def _discover_ngrok_api(proc: subprocess.Popen[str], timeout_sec: float) -> str:
        deadline = time.monotonic() + max(1.0, timeout_sec)
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return ""
            try:
                with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=1.0) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                    for tunnel in payload.get("tunnels") or []:
                        pub = str(tunnel.get("public_url") or "")
                        if pub.startswith("https://"):
                            return pub
            except (urllib.error.URLError, TimeoutError, ValueError, OSError):
                pass
            time.sleep(0.25)
        return ""

    @staticmethod
    def _discover_from_stderr(proc: subprocess.Popen[str], timeout_sec: float) -> str:
        found: list[str] = []

        def _reader() -> None:
            if proc.stdout is None:
                return
            for line in proc.stdout:
                match = URL_RE.search(line)
                if match and not found:
                    found.append(match.group(0))
                    return

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()
        thread.join(timeout=max(1.0, timeout_sec))
        return found[0] if found else ""
