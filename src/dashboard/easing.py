"""Custom animation easing curves and magnetic desktop border-snapping math."""

from __future__ import annotations

import math


def ease_in_out_cubic(t: float) -> float:
    """Classic smooth S-curve easing."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def ease_out_expo(t: float) -> float:
    """Snappy exponential ease-out."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return 1.0 - math.pow(2.0, -10.0 * t)


def ease_out_back(t: float) -> float:
    """Subtle spring overshoot curve."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def evaluate_easing(name: str, t: float, custom_curves: dict | None = None) -> float:
    if name == "none":
        return 1.0
    if isinstance(custom_curves, dict) and name in custom_curves:
        from .fx_engine import evaluate_custom_curve
        return evaluate_custom_curve(custom_curves[name], t)
    if name == "linear":
        return max(0.0, min(1.0, t))
    if name == "expo_out":
        return ease_out_expo(t)
    if name == "back_out":
        return ease_out_back(t)
    if name in ("overshoot", "liquid_glide", "bouncy_spring", "jelly_spring", "snappy_spring"):
        from .fx_engine import BUILTIN_CURVES, evaluate_custom_curve
        return evaluate_custom_curve(BUILTIN_CURVES[name], t)
    return ease_in_out_cubic(t)


def snap_position(
    x: int,
    y: int,
    width: int,
    height: int,
    area_x: int,
    area_y: int,
    area_w: int,
    area_h: int,
    margin_x: int = 12,
    margin_y: int = 12,
    threshold: int = 22,
    enabled: bool = True,
) -> tuple[int, int]:
    """Clamp widget inside monitor workarea and magnetically snap to desktop borders."""
    left_edge = area_x + margin_x
    right_edge = area_x + area_w - width - margin_x
    top_edge = area_y + margin_y
    bottom_edge = area_y + area_h - height - margin_y

    clamped_x = max(area_x, min(x, max(area_x, area_x + area_w - width)))
    clamped_y = max(area_y, min(y, max(area_y, area_y + area_h - height)))

    if not enabled:
        return clamped_x, clamped_y

    if abs(clamped_x - left_edge) <= threshold:
        clamped_x = left_edge
    elif abs(clamped_x - right_edge) <= threshold:
        clamped_x = right_edge

    if abs(clamped_y - top_edge) <= threshold:
        clamped_y = top_edge
    elif abs(clamped_y - bottom_edge) <= threshold:
        clamped_y = bottom_edge

    return clamped_x, clamped_y
