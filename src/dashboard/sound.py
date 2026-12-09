"""Zero-bloat pure-Python WAV chime synthesizer and non-blocking player."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

from .config import AppPaths

SAMPLE_RATE = 22050

# Pack -> Event -> list of (freq_hz, duration_sec, start_offset_sec)
SOUND_RECIPES: dict[str, dict[str, list[tuple[float, float, float]]]] = {
    "glass": {
        "refresh": [(587.33, 0.14, 0.0), (880.0, 0.20, 0.07)],
        "check": [(659.25, 0.09, 0.0), (987.77, 0.14, 0.05)],
        "add": [(523.25, 0.11, 0.0), (783.99, 0.15, 0.06)],
        "alarm": [
            (783.99, 0.18, 0.00), (1046.50, 0.28, 0.14),
            (783.99, 0.18, 0.50), (1046.50, 0.28, 0.64),
            (1318.51, 0.42, 0.96),
        ],
    },
    "cyber": {
        "refresh": [(440.0, 0.07, 0.0), (660.0, 0.07, 0.06), (1100.0, 0.12, 0.12)],
        "check": [(740.0, 0.06, 0.0), (1108.73, 0.10, 0.045)],
        "add": [(554.37, 0.08, 0.0), (830.61, 0.11, 0.05)],
        "alarm": [
            (880.00, 0.14, 0.00), (1174.66, 0.20, 0.12),
            (880.00, 0.14, 0.44), (1174.66, 0.20, 0.56),
            (1567.98, 0.36, 0.88),
        ],
    },
    "minimal": {
        "refresh": [(720.0, 0.07, 0.0)],
        "check": [(880.0, 0.05, 0.0)],
        "add": [(640.0, 0.06, 0.0)],
        "alarm": [
            (880.0, 0.16, 0.00),
            (880.0, 0.16, 0.35),
            (1174.66, 0.32, 0.70),
        ],
    },
}


def synthesize_wav(target: Path, notes: list[tuple[float, float, float]], volume: float = 0.6) -> Path:
    """Generate a tiny soft-enveloped mono 16-bit WAV file using stdlib wave+math."""
    vol = max(0.05, min(1.0, volume))
    total_sec = max((start + dur for _f, dur, start in notes), default=0.1) + 0.03
    total_samples = int(SAMPLE_RATE * total_sec)
    mix = [0.0] * total_samples

    for freq, dur, start in notes:
        s0 = int(start * SAMPLE_RATE)
        n = int(dur * SAMPLE_RATE)
        for i in range(n):
            idx = s0 + i
            if idx >= total_samples:
                break
            t = i / SAMPLE_RATE
            # Smooth attack + exponential decay envelope
            env = min(1.0, i / max(1, int(0.012 * SAMPLE_RATE))) * math.exp(-5.0 * (i / max(1, n)))
            sample = math.sin(2.0 * math.pi * freq * t) + 0.25 * math.sin(4.0 * math.pi * freq * t)
            mix[idx] += sample * env * 0.45 * vol

    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        frames = bytearray()
        for val in mix:
            clamped = max(-1.0, min(1.0, val))
            frames.extend(struct.pack("<h", int(clamped * 32767)))
        wf.writeframes(bytes(frames))
    return target



def synthesize_prism_wav(target: Path, event: str, volume: float = 0.65) -> Path:
    """Modern, warm, low-pitched resonant UI audio pack (Prism Resonance)."""
    vol = max(0.05, min(1.0, volume))
    recipes = {
        "refresh": [
            (196.00, 220.00, 0.36, 0.00, 0.45),
            (293.66, 293.66, 0.38, 0.06, 0.32),
            (369.99, 369.99, 0.42, 0.11, 0.22),
        ],
        "check": [
            (220.00, 185.00, 0.09, 0.00, 0.50),
            (329.63, 329.63, 0.24, 0.03, 0.35),
        ],
        "add": [
            (246.94, 293.66, 0.22, 0.00, 0.42),
            (392.00, 392.00, 0.28, 0.06, 0.28),
        ],
        "alarm": [
            (392.00, 392.00, 0.24, 0.00, 0.52),
            (523.25, 523.25, 0.32, 0.15, 0.48),
            (392.00, 392.00, 0.24, 0.52, 0.52),
            (523.25, 523.25, 0.32, 0.67, 0.48),
            (659.25, 659.25, 0.48, 0.98, 0.55),
        ],
    }
    voices = recipes.get(event, recipes["refresh"])
    total_sec = max(start + dur for _f0, _f1, dur, start, _g in voices) + 0.04
    total_samples = int(SAMPLE_RATE * total_sec)
    mix = [0.0] * total_samples
    attack_n = max(1, int(0.025 * SAMPLE_RATE))

    for f0, f1, dur, start, gain in voices:
        s0 = int(start * SAMPLE_RATE)
        n = int(dur * SAMPLE_RATE)
        phase = 0.0
        for i in range(n):
            idx = s0 + i
            if idx >= total_samples:
                break
            frac = i / max(1, n - 1)
            freq = f0 + (f1 - f0) * (1.0 - (1.0 - frac) ** 2)
            phase += 2.0 * math.pi * freq / SAMPLE_RATE
            att = 0.5 * (1.0 - math.cos(math.pi * min(1.0, i / attack_n)))
            dec = math.exp(-4.2 * frac)
            sig = 0.82 * math.sin(phase) + 0.18 * math.sin(0.5 * phase)
            mix[idx] += sig * att * dec * gain * vol

    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        frames = bytearray()
        for val in mix:
            clamped = max(-1.0, min(1.0, val * 0.85))
            frames.extend(struct.pack("<h", int(clamped * 32767)))
        wf.writeframes(bytes(frames))
    return target



def synthesize_alarm_wav(
    target: Path,
    pack: str = "glass",
    volume: float = 1.0,
    repeats: int = 3,
) -> Path:
    """Synthesize a loud, multi-cycle resonant study alarm WAV (~5.5s default)."""
    vol = max(0.10, min(1.0, float(volume)))
    reps = max(1, min(5, int(repeats)))

    # (freq_hz, dur_sec, start_offset_sec) within one 1.85s ring cycle
    cycle_map: dict[str, list[tuple[float, float, float]]] = {
        "glass": [
            (783.99, 0.24, 0.00), (1046.50, 0.34, 0.16),
            (783.99, 0.24, 0.56), (1046.50, 0.34, 0.72),
            (1318.51, 0.55, 1.08),
        ],
        "cyber": [
            (880.00, 0.20, 0.00), (1174.66, 0.26, 0.15),
            (880.00, 0.20, 0.52), (1174.66, 0.26, 0.67),
            (1567.98, 0.52, 1.02),
        ],
        "minimal": [
            (880.00, 0.26, 0.00),
            (880.00, 0.26, 0.42),
            (1174.66, 0.52, 0.84),
        ],
        "prism": [
            (523.25, 0.26, 0.00), (659.25, 0.34, 0.16),
            (523.25, 0.26, 0.56), (659.25, 0.34, 0.72),
            (783.99, 0.58, 1.08),
        ],
    }
    cycle = cycle_map.get(pack, cycle_map["glass"])
    cycle_len = 1.85
    total_sec = reps * cycle_len + 0.10
    total_samples = int(SAMPLE_RATE * total_sec)
    mix = [0.0] * total_samples

    for r in range(reps):
        base_t = r * cycle_len
        for freq, dur, start in cycle:
            s0 = int((base_t + start) * SAMPLE_RATE)
            n = int(dur * SAMPLE_RATE)
            att_n = max(1, int(0.010 * SAMPLE_RATE))
            for i in range(n):
                idx = s0 + i
                if idx >= total_samples:
                    break
                t = i / SAMPLE_RATE
                env = min(1.0, i / att_n) * math.exp(-2.8 * (i / max(1, n)))
                # Rich, loud bell harmonics so it cuts through headphones/speakers clearly
                sample = (
                    0.72 * math.sin(2.0 * math.pi * freq * t)
                    + 0.26 * math.sin(4.0 * math.pi * freq * t)
                    + 0.12 * math.sin(6.0 * math.pi * freq * t)
                )
                mix[idx] += sample * env * 0.92 * vol

    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        frames = bytearray()
        for val in mix:
            # Soft saturation ceiling for louder perceived volume without harsh clipping
            shaped = math.tanh(val * 1.15)
            clamped = max(-1.0, min(1.0, shaped))
            frames.extend(struct.pack("<h", int(clamped * 32767)))
        wf.writeframes(bytes(frames))
    return target


def ensure_sound_file(
    paths: AppPaths,
    pack: str,
    event: str,
    volume: float,
    *,
    alarm_repeats: int = 3,
) -> Path:
    if event == "alarm":
        pack_key = pack if pack in ("prism", "glass", "cyber", "minimal") else "glass"
        vol_bucket = int(round(max(0.1, min(1.0, volume)) * 10))
        reps = max(1, min(5, int(alarm_repeats)))
        wav_path = paths.sounds_dir / f"{pack_key}_alarm_v{vol_bucket}_r{reps}.wav"
        if not wav_path.exists():
            synthesize_alarm_wav(wav_path, pack_key, volume=vol_bucket / 10.0, repeats=reps)
        return wav_path
    if pack == "prism":
        vol_bucket = int(round(max(0.1, min(1.0, volume)) * 10))
        wav_path = paths.sounds_dir / f"prism_{event}_v{vol_bucket}.wav"
        if not wav_path.exists():
            synthesize_prism_wav(wav_path, event, volume=vol_bucket / 10.0)
        return wav_path
    pack_key = pack if pack in SOUND_RECIPES else "glass"
    event_key = event if event in SOUND_RECIPES[pack_key] else "refresh"
    vol_bucket = int(round(max(0.1, min(1.0, volume)) * 10))
    wav_path = paths.sounds_dir / f"{pack_key}_{event_key}_v{vol_bucket}.wav"
    if not wav_path.exists():
        synthesize_wav(wav_path, SOUND_RECIPES[pack_key][event_key], volume=vol_bucket / 10.0)
    return wav_path


def play_event_sound(paths: AppPaths, config: dict[str, Any], event: str, force: bool = False) -> bool:
    """Play a synthesized UI sound non-blocking via paplay/aplay. Never blocks or raises."""
    snd = config.get("sounds", {})
    if not force:
        if not snd.get("enabled", True):
            return False
        event_flag = {"refresh": "on_refresh", "check": "on_task_check", "add": "on_task_add"}.get(event)
        if event_flag and not snd.get(event_flag, True):
            return False

    pack = str(snd.get("pack", "glass"))
    if event == "alarm":
        volume = float(snd.get("alarm_volume", 1.0))
        alarm_repeats = int(snd.get("alarm_repeats", 3))
    else:
        volume = float(snd.get("volume", 0.65))
        alarm_repeats = 3
    try:
        wav_path = ensure_sound_file(paths, pack, event, volume, alarm_repeats=alarm_repeats)
    except OSError:
        return False

    player = shutil.which("paplay") or shutil.which("aplay")
    if not player:
        return False

    try:
        subprocess.Popen(
            [player, str(wav_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False
