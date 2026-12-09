"""Native C FFT audio-reactive visualizer bridge + Prism Fracture GLSL shaders."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..config import AppPaths

NUM_BANDS = 24

PRISM_VERT_SHADER = """#version 330 core
layout(location = 0) in vec2 a_pos;
out vec2 v_uv;
void main() {
    v_uv = a_pos * 0.5 + 0.5;
    gl_Position = vec4(a_pos, 0.0, 1.0);
}
"""

PRISM_FRAG_SHADER = """#version 330 core
in vec2 v_uv;
out vec4 fragColor;

uniform float u_time;
uniform float u_bass;
uniform float u_mid;
uniform float u_high;
uniform float u_active;
uniform float u_bands[24];

float hash21(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

float noise2d(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 3; ++i) {
        v += a * noise2d(p);
        p = p * 2.03 + vec2(13.1, 7.7);
        a *= 0.5;
    }
    return v;
}

vec3 prism_palette(float t) {
    vec3 c0 = vec3(0.22, 0.74, 0.97); // Cyan #38BDF8
    vec3 c1 = vec3(0.66, 0.33, 0.97); // Violet #A855F7
    vec3 c2 = vec3(0.96, 0.25, 0.37); // Rose #F43F5E
    vec3 c3 = vec3(0.98, 0.57, 0.24); // Amber #FB923C
    vec3 c4 = vec3(0.20, 0.83, 0.60); // Emerald #34D399
    t = clamp(t, 0.0, 1.0) * 4.0;
    if (t < 1.0) return mix(c0, c1, t);
    if (t < 2.0) return mix(c1, c2, t - 1.0);
    if (t < 3.0) return mix(c2, c3, t - 2.0);
    return mix(c3, c4, t - 3.0);
}

float sample_band(float x) {
    float idx = clamp(x * 23.0, 0.0, 23.0);
    int i0 = int(floor(idx));
    int i1 = min(23, i0 + 1);
    return mix(u_bands[i0], u_bands[i1], fract(idx));
}

void main() {
    vec2 uv = v_uv;
    float b_val = sample_band(uv.x);
    float flow = u_time * (0.45 + u_bass * 0.9);

    // Domain-warped organic flow field
    vec2 warp = vec2(
        fbm(vec2(uv.x * 3.5 + flow * 0.4, uv.y * 2.2)),
        fbm(vec2(uv.x * 3.5 - flow * 0.3, uv.y * 2.2 + 5.2))
    );

    float wave1 = 0.20 + 0.56 * b_val + 0.12 * sin(uv.x * 9.0 + flow + warp.x * 2.5) * (0.3 + u_bass);
    float wave2 = 0.16 + 0.44 * sample_band(1.0 - uv.x * 0.85) + 0.10 * cos(uv.x * 13.0 - flow * 1.2 + warp.y * 2.2) * (0.3 + u_mid);

    float d1 = abs(uv.y - wave1);
    float d2 = abs(uv.y - wave2);
    float glow1 = exp(-d1 * (16.0 - 6.0 * u_bass)) * (0.35 + 0.95 * b_val);
    float glow2 = exp(-d2 * (18.0 - 5.0 * u_mid)) * (0.28 + 0.80 * u_mid);
    float fill = smoothstep(wave1 + 0.06, wave1 - 0.12, uv.y) * (0.16 + 0.28 * b_val);

    // Dormant hairline along bottom edge when silent
    float hairline = exp(-abs(uv.y - 0.10) * 38.0) * 0.35;

    vec3 col1 = prism_palette(fract(uv.x * 0.85 + u_time * 0.06 + warp.x * 0.18));
    vec3 col2 = prism_palette(fract(uv.x * 0.85 + 0.38 - u_time * 0.05 + warp.y * 0.18));

    vec3 rgb = mix(
        col1 * hairline,
        col1 * (glow1 + fill) + col2 * glow2 + vec3(1.0) * pow(glow1, 3.0) * (0.25 + 0.35 * u_high),
        clamp(u_active, 0.0, 1.0)
    );

    // Soft horizontal edge fade so strip blends into rounded card
    float edge_x = smoothstep(0.0, 0.06, uv.x) * smoothstep(1.0, 0.94, uv.x);
    float alpha = clamp((hairline + (glow1 + glow2 + fill) * u_active) * edge_x, 0.0, 0.95);
    fragColor = vec4(rgb * edge_x, alpha);
}
"""


def _native_source_path() -> Path:
    return Path(__file__).resolve().parents[1] / "native" / "audiovis.c"


def ensure_native_library(paths: AppPaths) -> Path | None:
    """Compile audiovis.c into cache_dir/libaudiovis.so if missing or outdated."""
    src = _native_source_path()
    if not src.exists():
        return None
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    target = paths.cache_dir / "libaudiovis.so"
    try:
        if target.exists() and target.stat().st_mtime >= src.stat().st_mtime:
            return target
    except OSError:
        pass

    gcc = shutil.which("gcc") or shutil.which("cc")
    if not gcc:
        return None

    tmp_out = paths.cache_dir / f".libaudiovis.{os.getpid()}.so"
    try:
        res = subprocess.run(
            [gcc, "-O3", "-shared", "-fPIC", str(src), "-o", str(tmp_out), "-lm", "-lpthread"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        )
        if res.returncode != 0 or not tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
            return None
        os.replace(tmp_out, target)
        return target
    except (OSError, subprocess.SubprocessError):
        tmp_out.unlink(missing_ok=True)
        return None


class AudioVisEngine:
    """Zero-overhead ctypes wrapper around native libaudiovis.so."""

    def __init__(self, paths: AppPaths) -> None:
        self._paths = paths
        self._lib: ctypes.CDLL | None = None
        self._bands_buf = (ctypes.c_float * NUM_BANDS)()
        self._energy_buf = (ctypes.c_float * 3)()
        self._started = False
        self._paused = False
        self._load()

    @property
    def available(self) -> bool:
        return self._lib is not None

    def _load(self) -> None:
        so_path = ensure_native_library(self._paths)
        if so_path is None:
            return
        try:
            lib = ctypes.CDLL(str(so_path))
            lib.audiovis_start.argtypes = []
            lib.audiovis_start.restype = ctypes.c_int
            lib.audiovis_pause.argtypes = [ctypes.c_int]
            lib.audiovis_pause.restype = None
            lib.audiovis_stop.argtypes = []
            lib.audiovis_stop.restype = None
            lib.audiovis_process_pcm.argtypes = [ctypes.POINTER(ctypes.c_float), ctypes.c_int]
            lib.audiovis_process_pcm.restype = None
            lib.audiovis_get_bands.argtypes = [
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_float),
            ]
            lib.audiovis_get_bands.restype = ctypes.c_int
            self._lib = lib
        except OSError:
            self._lib = None

    def start(self) -> bool:
        if self._lib is None:
            return False
        if not self._started:
            self._started = bool(self._lib.audiovis_start())
        return self._started

    def set_paused(self, paused: bool) -> None:
        if self._lib is None or not self._started:
            return
        want = bool(paused)
        if want != self._paused:
            self._paused = want
            self._lib.audiovis_pause(1 if want else 0)

    def stop(self) -> None:
        if self._lib is not None and self._started:
            self._lib.audiovis_stop()
            self._started = False
            self._paused = False

    def process_pcm(self, samples: list[float]) -> None:
        """Feed synthetic PCM directly into C FFT (used for unit tests)."""
        if self._lib is None or not samples:
            return
        arr = (ctypes.c_float * len(samples))(*samples)
        self._lib.audiovis_process_pcm(arr, len(samples))

    def poll(self) -> tuple[bool, list[float], tuple[float, float, float]]:
        if self._lib is None:
            return False, [0.0] * NUM_BANDS, (0.0, 0.0, 0.0)
        active = bool(self._lib.audiovis_get_bands(self._bands_buf, NUM_BANDS, self._energy_buf))
        bands = [float(self._bands_buf[i]) for i in range(NUM_BANDS)]
        energy = (float(self._energy_buf[0]), float(self._energy_buf[1]), float(self._energy_buf[2]))
        return active, bands, energy
