#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=10.0.0", "numpy>=1.26.0"]
# ///
"""
Procedural minimalist animated bot-avatar generator (webxdc-native bot-avatar v1).

Generates expressive flat-geometric companion avatars (including animal rigs) in three modes:
  - lottie: 60 fps vector Lottie .tgs pack (.avatar.xdc, ~45-70 KB total, ThorVG-native) [default]
  - webp:   animated WebP fallback pack (.avatar.xdc, 15-25 fps, for raster/illustrated art)
  - static: high-resolution 512x512 transparent poster.png + flat.png (no .avatar.xdc)

Usage:
  uv run tools/bot-avatar/generate-bot-avatar.py --shape wolf --color "#7C8492" --out ./wolf.avatar.xdc
  uv run tools/bot-avatar/generate-bot-avatar.py --shape goat --color "#6B7B8C" --out ./goat.avatar.xdc
  uv run tools/bot-avatar/generate-bot-avatar.py --preset grok-blue --shape orb --mode lottie --out ./bot.avatar.xdc
  uv run tools/bot-avatar/generate-bot-avatar.py --preset violet --shape pill --mode static --out ./bot-static
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import gzip
import json
import math
from pathlib import Path
import tempfile
import zipfile

import numpy as np
from PIL import Image, ImageDraw

STATES: list[tuple[str, bool, int]] = [
    # (name, loop, webp_fps)
    ("idle", True, 14),
    ("thinking", True, 14),
    ("working", True, 16),
    ("waiting_for_user", True, 14),
    ("done", False, 16),
    ("error", False, 16),
]

SHAPES = ("orb", "squircle", "pill", "drop", "hex", "cloud", "wolf", "fox", "rabbit", "goat")
EYE_STYLES = ("capsule", "wide", "cute")

MAX_ARCHIVE_BYTES = 1024 * 1024
MAX_STATE_BYTES = 256 * 1024
MAX_POSTER_BYTES = 512 * 1024


@dataclass(frozen=True)
class Palette:
    name: str
    base_hex: str
    flat_bg_hex: str
    eye_hex: str = "#FFFFFF"


PRESETS: dict[str, Palette] = {
    "grok-blue": Palette("grok-blue", "#1D6BFF", "#0B1633", "#FFFFFF"),
    "emerald": Palette("emerald", "#10B981", "#0A2820", "#FFFFFF"),
    "violet": Palette("violet", "#7C3AED", "#1A1038", "#FFFFFF"),
    "coral": Palette("coral", "#F95738", "#2B110D", "#FFFFFF"),
    "amber": Palette("amber", "#F59E0B", "#2A1B06", "#FFFFFF"),
    "obsidian": Palette("obsidian", "#272B36", "#0D1017", "#FFFFFF"),
    "mint": Palette("mint", "#14B8A6", "#082726", "#FFFFFF"),
    "rose": Palette("rose", "#EC4899", "#2B0D1E", "#FFFFFF"),
}


@dataclass(frozen=True)
class Pose:
    # Body transform
    tx: float = 0.0          # horizontal shift (-0.2 .. 0.2)
    ty: float = 0.0          # vertical shift (-0.2 .. 0.2, positive = down)
    rot_deg: float = 0.0     # body rotation in degrees
    sx: float = 1.0          # horizontal scale (squash/stretch)
    sy: float = 1.0          # vertical scale (squash/stretch)
    # Gaze & eye expression
    yaw: float = 0.0         # horizontal look (-1 .. 1)
    pitch: float = 0.0       # vertical look (-1 .. 1, positive = down)
    blink_l: float = 0.0     # 0 = open, 1 = closed
    blink_r: float = 0.0     # 0 = open, 1 = closed
    eye_sx: float = 1.0      # eye width multiplier
    eye_sy: float = 1.0      # eye height multiplier
    eye_l_sy: float = 1.0    # left eye individual height multiplier (for comical asymmetry)
    eye_r_sy: float = 1.0    # right eye individual height multiplier
    happy: float = 0.0       # 0 = normal capsule, 1 = happy upward crescent arch
    tense: float = 0.0       # 0 = neutral, 1 = tense inward eyebrow slant (error)
    # Independent ear acting (degrees: negative = perk inward/up, positive = droop outward)
    ear_l_deg: float = 0.0
    ear_r_deg: float = 0.0


def hex_to_rgb(h: str) -> tuple[float, float, float]:
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        raise ValueError(f"Invalid hex color: {h}")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    r, g, b = (int(round(max(0.0, min(1.0, c)) * 255)) for c in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def mix_rgb(a: tuple[float, float, float], b: tuple[float, float, float], t: float) -> tuple[float, float, float]:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def derive_flat_bg(base_hex: str) -> str:
    r, g, b = hex_to_rgb(base_hex)
    return rgb_to_hex((r * 0.16, g * 0.16, b * 0.20))


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 == edge0:
        return 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def pulse_bell(t: float, center: float, half_width: float) -> float:
    d = abs(t - center)
    if d >= half_width:
        return 0.0
    u = d / half_width
    return 0.5 * (1.0 + math.cos(math.pi * u))


def _window(t: float, ramp: float = 0.16) -> float:
    """Smooth C1 envelope that is 0 at t=0 and t=1, ensuring zero-jump transitions and loops."""
    return smoothstep(0.0, ramp, t) * (1.0 - smoothstep(1.0 - ramp, 1.0, t))


def evaluate_pose(state: str, t: float) -> Pose:
    """Evaluate expressive, comical choreography guaranteed neutral at t=0 and t=1."""
    tau = 2.0 * math.pi * t
    env = _window(t, 0.16)

    if state == "idle":
        # Gentle lively breathing + cheeky right-ear flick + curious look left-right + double blink
        ty = -0.028 * math.sin(tau) * env
        rot = 3.2 * math.sin(tau) * env
        sx = 1.0 + 0.022 * math.sin(tau) * env
        sy = 1.0 - 0.022 * math.sin(tau) * env
        blink_main = pulse_bell(t, 0.28, 0.065)
        wink_r = 0.85 * pulse_bell(t, 0.78, 0.08)
        glance_l = pulse_bell(t, 0.48, 0.18)
        glance_r = pulse_bell(t, 0.74, 0.18)
        yaw = (-0.34 * glance_l + 0.36 * glance_r) * env
        pitch = (-0.12 * glance_l - 0.08 * glance_r) * env
        ear_flick = -18.0 * pulse_bell(t, 0.20, 0.09) + 8.0 * pulse_bell(t, 0.30, 0.08)
        return Pose(
            ty=ty, rot_deg=rot, sx=sx, sy=sy, yaw=yaw, pitch=pitch,
            blink_l=blink_main, blink_r=max(blink_main, wink_r),
            ear_l_deg=-4.0 * math.sin(tau) * env,
            ear_r_deg=ear_flick + 4.0 * math.sin(tau) * env,
        )

    if state == "thinking":
        # Big comical head tilt + classic asymmetric dog/wolf ears (one perked, one drooped) + pondering eye scan
        hold = _window(t, 0.20)
        rot = (-12.5 - 2.5 * math.sin(tau)) * hold
        ty = (-0.022 + 0.018 * math.cos(tau)) * hold
        sx = 1.0 + 0.028 * math.cos(tau) * hold
        sy = 1.0 - 0.028 * math.cos(tau) * hold
        # Eyes roll up and ponder left -> right
        yaw = (-0.42 + 0.72 * smoothstep(0.24, 0.68, t)) * hold
        pitch = (-0.44 - 0.08 * math.sin(tau)) * hold
        blink = pulse_bell(t, 0.56, 0.055)
        return Pose(
            ty=ty, rot_deg=rot, sx=sx, sy=sy, yaw=yaw, pitch=pitch,
            blink_l=blink, blink_r=blink,
            eye_sx=1.0 + 0.06 * hold,
            eye_sy=1.0 - 0.14 * hold,
            eye_l_sy=1.0 - 0.24 * hold,   # comical skeptical eyebrow squint on left eye
            eye_r_sy=1.0 + 0.10 * hold,   # wider right eye
            ear_l_deg=-15.0 * hold,       # left ear perks up high
            ear_r_deg=22.0 * hold,        # right ear flops/tilts out comically
        )

    if state == "working":
        # Energetic focused coding/typing bounce + rapid eye scan + alert forward ears
        hold = _window(t, 0.16)
        beat = abs(math.sin(3.0 * tau))
        ty = (0.032 - 0.055 * beat) * hold
        tx = 0.030 * math.sin(2.0 * tau) * hold
        rot = 5.5 * math.sin(2.0 * tau) * hold
        sx = 1.0 + (0.055 * (1.0 - beat) - 0.02) * hold
        sy = 1.0 - (0.055 * (1.0 - beat) - 0.02) * hold
        yaw = 0.46 * math.sin(3.0 * tau) * hold
        pitch = (0.20 + 0.08 * math.cos(3.0 * tau)) * hold
        blink = pulse_bell(t, 0.76, 0.05)
        ear_bob = (-10.0 - 8.0 * beat) * hold
        return Pose(
            tx=tx, ty=ty, rot_deg=rot, sx=sx, sy=sy, yaw=yaw, pitch=pitch,
            blink_l=blink, blink_r=blink,
            eye_sx=1.0 - 0.04 * hold,
            eye_sy=1.0 - 0.12 * hold,
            ear_l_deg=ear_bob,
            ear_r_deg=ear_bob,
        )

    if state == "waiting_for_user":
        # Adorable curious head-tilt + big eager eyes + double expectant nod + perky ears
        hold = _window(t, 0.20)
        nod1 = pulse_bell(t, 0.36, 0.13)
        nod2 = pulse_bell(t, 0.62, 0.13)
        nod = nod1 + 0.85 * nod2
        rot = (13.5 + 2.5 * nod) * hold
        ty = (-0.025 + 0.045 * nod) * hold
        sx = 1.0 + (0.04 * nod - 0.02) * hold
        sy = 1.0 - (0.04 * nod - 0.02) * hold
        yaw = 0.14 * math.sin(tau) * hold
        pitch = (-0.08 + 0.18 * nod) * hold
        blink = pulse_bell(t, 0.22, 0.055)
        return Pose(
            ty=ty, rot_deg=rot, sx=sx, sy=sy, yaw=yaw, pitch=pitch,
            blink_l=blink, blink_r=blink,
            eye_sx=1.0 + 0.10 * hold,
            eye_sy=1.0 + 0.22 * hold,
            ear_l_deg=(-14.0 - 6.0 * nod) * hold,
            ear_r_deg=(-10.0 - 6.0 * nod) * hold,
        )

    if state == "done":
        # Cartoon anticipation squash -> BIG joyful springy hop with happy ^ ^ eyes -> playful double bounce -> neutral
        dip = pulse_bell(t, 0.14, 0.13)
        hop1 = pulse_bell(t, 0.42, 0.22)
        hop2 = pulse_bell(t, 0.72, 0.14)
        ty = 0.075 * dip - 0.155 * hop1 - 0.065 * hop2
        sx = 1.0 + 0.14 * dip - 0.10 * hop1 + 0.06 * hop2
        sy = 1.0 - 0.14 * dip + 0.13 * hop1 - 0.05 * hop2
        rot = -7.5 * hop1 + 5.5 * hop2
        happy = smoothstep(0.18, 0.30, t) * (1.0 - smoothstep(0.74, 0.94, t))
        pitch = -0.18 * hop1 - 0.06 * hop2
        ears = 14.0 * dip - 18.0 * hop1 - 10.0 * hop2
        return Pose(
            ty=ty, rot_deg=rot, sx=sx, sy=sy, pitch=pitch, happy=happy,
            eye_sx=1.0 + 0.14 * happy,
            eye_sy=1.0 + 0.08 * happy,
            ear_l_deg=ears,
            ear_r_deg=ears,
        )

    if state == "error":
        # Startled big-eye shock pop -> dramatic comical head shake with flattened ears & tense eyes -> smooth settle
        pop = pulse_bell(t, 0.12, 0.11)
        shake_env = smoothstep(0.16, 0.26, t) * (1.0 - smoothstep(0.70, 0.94, t))
        shake = math.sin((t - 0.16) * 6.0 * math.pi) * shake_env
        tx = 0.095 * shake
        rot = -12.0 * shake
        ty = -0.065 * pop + 0.040 * shake_env
        sx = 1.0 - 0.08 * pop + 0.09 * shake_env * abs(shake)
        sy = 1.0 + 0.10 * pop - 0.08 * shake_env * abs(shake)
        tense = smoothstep(0.18, 0.28, t) * (1.0 - smoothstep(0.72, 0.94, t))
        ears = -16.0 * pop + 24.0 * tense
        return Pose(
            tx=tx, ty=ty, rot_deg=rot, sx=sx, sy=sy,
            yaw=-0.24 * shake,
            tense=tense,
            eye_sx=1.0 + 0.22 * pop,
            eye_sy=1.0 + 0.28 * pop - 0.26 * tense,
            ear_l_deg=ears + 6.0 * shake,
            ear_r_deg=ears - 6.0 * shake,
        )

    return Pose()


# ---------------------------------------------------------------------------
# 2.5D / 3D Studio-Shaded SDF Renderer (for WebP & Static PNG)
# ---------------------------------------------------------------------------


def _smin(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """Polynomial smooth minimum for seamless organic joins between geometric primitives."""
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0.0, 1.0)
    return b * (1.0 - h) + a * h - k * h * (1.0 - h)


def _sd_tapered_capsule(
    x: np.ndarray,
    y: np.ndarray,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    ra: float,
    rb: float,
) -> np.ndarray:
    """Signed distance to a smoothly tapered capsule from A (radius ra) to B (radius rb)."""
    pax = x - ax
    pay = y - ay
    bax = bx - ax
    bay = by - ay
    denom = bax * bax + bay * bay + 1e-8
    h = np.clip((pax * bax + pay * bay) / denom, 0.0, 1.0)
    dx = pax - bax * h
    dy = pay - bay * h
    r = ra + (rb - ra) * h
    return np.sqrt(dx * dx + dy * dy) - r


def shape_sdf(shape: str, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    """Return signed distance field (negative inside) and characteristic radius R."""
    if shape == "orb":
        r = 0.76
        return np.sqrt(x * x + y * y) - r, r

    if shape == "squircle":
        # Smooth superellipse (n=4.2) — Apple/Grok badge feel
        r = 0.75
        n = 4.2
        d = (np.abs(x) ** n + np.abs(y) ** n) ** (1.0 / n) - r
        return d, r

    if shape == "pill":
        # Smooth horizontal superellipse companion capsule (C-infinity interior, no medial crease)
        rx, ry = 0.80, 0.67
        n = 3.4
        u = (np.abs(x / rx) ** n + np.abs(y / ry) ** n) ** (1.0 / n)
        return (u - 1.0) * 0.72, 0.72

    if shape == "drop":
        # Soft organic teardrop / flame-orb (wider base, gently tapered crown)
        ys = y - 0.04
        taper = 1.0 + 0.22 * np.clip(-ys, -0.8, 0.8)
        r = 0.74
        d = np.sqrt((x * taper) ** 2 + (ys * 0.96) ** 2) - r
        return d, r

    if shape == "hex":
        # Softly rounded regular hexagon
        r = 0.62
        round_r = 0.16
        px = np.abs(x)
        py = np.abs(y)
        # Flat-top / pointy-soft hexagon distance
        d_hex = np.maximum(px * 0.8660254 + py * 0.5, py) - r
        # Blend with circle for plush rounded corners
        d_circ = np.sqrt(x * x + y * y) - (r + round_r * 0.92)
        # Smooth max via polynomial smin negated
        k = 0.18
        h = np.clip(0.5 + 0.5 * (d_circ - d_hex) / k, 0.0, 1.0)
        d = d_hex * (1.0 - h) + d_circ * h + k * h * (1.0 - h) - round_r * 0.55
        return d, 0.74

    if shape == "cloud":
        # Plush 6-lobe scalloped companion badge (smooth radial contour, zero interior dimples)
        ang = np.arctan2(y, x)
        rad_len = np.sqrt(x * x + y * y)
        r_theta = 0.72 + 0.065 * np.cos(6.0 * (ang + math.pi / 6.0))
        return rad_len - r_theta, 0.76

    if shape == "wolf":
        # Minimalist geometric wolf: noble rounded head + sturdy pointed ears + soft cheek tufts
        mx = np.abs(x)
        hy = y - 0.12
        d_head = np.sqrt((mx / 1.04) ** 2 + (hy / 0.96) ** 2) - 0.58
        # Sturdy triangular wolf ears
        d_ear = _sd_tapered_capsule(mx, y, 0.30, -0.22, 0.43, -0.76, 0.22, 0.065)
        # Soft geometric cheek fluff
        d_cheek = _sd_tapered_capsule(mx, y, 0.42, 0.14, 0.65, 0.20, 0.15, 0.065)
        d = _smin(d_head, d_ear, 0.09)
        d = _smin(d, d_cheek, 0.13)
        return d, 0.64

    if shape == "fox":
        # Minimalist geometric fox: sleek tapered head + big wide splayed ears
        mx = np.abs(x)
        hy = y - 0.15
        # Wider upper cheeks tapering cleanly toward a pointed-soft fox chin
        taper = 1.0 + 0.34 * np.clip(hy, -0.5, 0.75)
        d_head = np.sqrt((mx * taper / 1.12) ** 2 + (hy / 0.88) ** 2) - 0.57
        # Big wide splayed fox ears
        d_ear = _sd_tapered_capsule(mx, y, 0.33, -0.15, 0.62, -0.75, 0.25, 0.06)
        d = _smin(d_head, d_ear, 0.10)
        return d, 0.62

    if shape == "rabbit":
        # Minimalist geometric rabbit: chubby round head + two tall upright capsule ears
        mx = np.abs(x)
        hy = y - 0.23
        d_head = np.sqrt((mx / 1.06) ** 2 + (hy / 0.95) ** 2) - 0.54
        # Tall rounded upright ears with a gentle playful outward lean
        d_ear = _sd_tapered_capsule(mx, y, 0.20, -0.14, 0.28, -0.79, 0.145, 0.12)
        d = _smin(d_head, d_ear, 0.09)
        return d, 0.58

    if shape == "goat":
        # Minimalist geometric goat: friendly oval head + smoothly arched horns + cute side ears + soft chin tuft
        mx = np.abs(x)
        hy = y - 0.14
        d_head = np.sqrt((mx / 0.95) ** 2 + (hy / 1.02) ** 2) - 0.54
        # Smoothly arched little horns (3-point curve with generous smooth-min)
        d_h1 = _sd_tapered_capsule(mx, y, 0.17, -0.30, 0.26, -0.56, 0.10, 0.082)
        d_h2 = _sd_tapered_capsule(mx, y, 0.26, -0.56, 0.44, -0.74, 0.082, 0.05)
        d_horn = _smin(d_h1, d_h2, 0.10)
        # Soft horizontal-drooping side ears
        d_ear = _sd_tapered_capsule(mx, y, 0.44, -0.08, 0.72, 0.02, 0.115, 0.072)
        # Soft rounded chin beard tuft
        d_chin = _sd_tapered_capsule(mx, y, 0.0, 0.56, 0.0, 0.72, 0.14, 0.07)
        d = _smin(d_head, d_horn, 0.08)
        d = _smin(d, d_ear, 0.08)
        d = _smin(d, d_chin, 0.11)
        return d, 0.58

    raise ValueError(f"Unknown shape: {shape}")


def eye_capsule_sdf(
    x: np.ndarray,
    y: np.ndarray,
    cx: float,
    cy: float,
    half_w: float,
    half_h: float,
    tilt_rad: float = 0.0,
    happy: float = 0.0,
    tense: float = 0.0,
    is_left: bool = True,
) -> np.ndarray:
    """Signed distance to an expressive capsule eye (supports blinking, happy arch, tense slant)."""
    dx = x - cx
    dy = y - cy

    # Apply subtle rotation (for happy/tense or head turn)
    angle = tilt_rad + (0.20 * tense * (1.0 if is_left else -1.0))
    if abs(angle) > 1e-4:
        ca, sa = math.cos(angle), math.sin(angle)
        rx = dx * ca + dy * sa
        ry = -dx * sa + dy * ca
    else:
        rx, ry = dx, dy

    if happy > 0.02:
        # Smooth upward arch (crescent smile eye ^) blended with capsule
        arch_span = max(half_w * 1.35, 0.09)
        arch_curve = 0.55 * happy * arch_span * (1.0 - np.clip((rx / arch_span) ** 2, 0.0, 1.5))
        # Thickness tapers from full capsule to crisp crescent stroke
        thick = half_w * (1.0 - 0.52 * happy)
        ry_arch = ry + arch_curve - 0.16 * happy * arch_span
        seg_x = np.clip(rx, -arch_span * 0.75 * happy, arch_span * 0.75 * happy)
        d_arch = np.sqrt((rx - seg_x) ** 2 + ry_arch ** 2) - thick

        # Standard capsule
        rad = min(half_w, half_h)
        bx = max(half_w - rad, 0.0)
        by = max(half_h - rad, 0.0)
        qx = np.abs(rx) - bx
        qy = np.abs(ry) - by
        d_cap = np.sqrt(np.maximum(qx, 0.0) ** 2 + np.maximum(qy, 0.0) ** 2) + np.minimum(np.maximum(qx, qy), 0.0) - rad
        return d_cap * (1.0 - happy) + d_arch * happy

    rad = min(half_w, half_h)
    bx = max(half_w - rad, 0.0)
    by = max(half_h - rad, 0.0)
    qx = np.abs(rx) - bx
    qy = np.abs(ry) - by
    d_cap = np.sqrt(np.maximum(qx, 0.0) ** 2 + np.maximum(qy, 0.0) ** 2) + np.minimum(np.maximum(qx, qy), 0.0) - rad
    return d_cap


def _rounded_poly(points: list[tuple[float, float]], radius: float, steps: int = 8) -> list[tuple[float, float]]:
    """Return dense polygon vertices with smooth circular-arc rounded corners."""
    n = len(points)
    out: list[tuple[float, float]] = []
    for i in range(n):
        p0, p1, p2 = points[(i - 1) % n], points[i], points[(i + 1) % n]
        v1 = (p0[0] - p1[0], p0[1] - p1[1])
        v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < 1e-6 or l2 < 1e-6:
            out.append(p1)
            continue
        u1, u2 = (v1[0] / l1, v1[1] / l1), (v2[0] / l2, v2[1] / l2)
        dot = max(-0.999, min(0.999, u1[0] * u2[0] + u1[1] * u2[1]))
        half_ang = math.acos(dot) / 2.0
        tan_half = math.tan(half_ang)
        if tan_half < 1e-4:
            out.append(p1)
            continue
        dist = min(radius / tan_half, l1 * 0.45, l2 * 0.45)
        eff_r = dist * tan_half
        a = (p1[0] + u1[0] * dist, p1[1] + u1[1] * dist)
        b = (p1[0] + u2[0] * dist, p1[1] + u2[1] * dist)
        bx, by = u1[0] + u2[0], u1[1] + u2[1]
        bl = math.hypot(bx, by)
        if bl < 1e-6:
            out.append(p1)
            continue
        c_dist = eff_r / math.sin(half_ang)
        cx, cy = p1[0] + (bx / bl) * c_dist, p1[1] + (by / bl) * c_dist
        ang_a = math.atan2(a[1] - cy, a[0] - cx)
        ang_b = math.atan2(b[1] - cy, b[0] - cx)
        diff = ang_b - ang_a
        while diff > math.pi:
            diff -= 2.0 * math.pi
        while diff < -math.pi:
            diff += 2.0 * math.pi
        for s in range(steps + 1):
            ang = ang_a + diff * (s / steps)
            out.append((cx + eff_r * math.cos(ang), cy + eff_r * math.sin(ang)))
    return out


def _xform_pts(
    pts: list[tuple[float, float]],
    tx: float = 0.0,
    ty: float = 0.0,
    rot_deg: float = 0.0,
    sx: float = 1.0,
    sy: float = 1.0,
    piv: tuple[float, float] = (0.0, 0.0),
) -> list[tuple[float, float]]:
    rad = math.radians(rot_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    px, py = piv
    res: list[tuple[float, float]] = []
    for x, y in pts:
        dx = (x - px) * sx
        dy = (y - py) * sy
        res.append((dx * ca - dy * sa + px + tx, dx * sa + dy * ca + py + ty))
    return res


def _make_vector_eye_poly(
    cx: float, cy: float, hw: float, hh: float, rot_deg: float = 0.0, happy: float = 0.0
) -> list[tuple[float, float]]:
    if happy > 0.05:
        pts_top: list[tuple[float, float]] = []
        pts_bot: list[tuple[float, float]] = []
        span = max(hw * 1.55, 0.082)
        thick = hw * (1.0 - 0.45 * happy)
        for k in range(15):
            u = -1.0 + 2.0 * (k / 14.0)
            x = cx + u * span
            y_mid = cy - 0.58 * happy * span * (1.0 - u * u) + 0.14 * happy * span
            pts_top.append((x, y_mid - thick))
            pts_bot.append((x, y_mid + thick))
        return pts_top + list(reversed(pts_bot))
    r = min(hw, hh)
    bx, by = max(hw - r, 0.0), max(hh - r, 0.0)
    pts: list[tuple[float, float]] = []
    for ox, oy, a0, a1 in (
        (bx, -by, -math.pi / 2.0, 0.0),
        (bx, by, 0.0, math.pi / 2.0),
        (-bx, by, math.pi / 2.0, math.pi),
        (-bx, -by, math.pi, 3.0 * math.pi / 2.0),
    ):
        for k in range(7):
            a = a0 + (a1 - a0) * (k / 6.0)
            pts.append((cx + ox + r * math.cos(a), cy + oy + r * math.sin(a)))
    return _xform_pts(pts, rot_deg=rot_deg, piv=(cx, cy))


_ANIMAL_SHAPES = ("wolf", "fox", "rabbit", "goat")
_ANIMAL_SCALE = 0.85

# Raw (points, corner_radius) specs shared identically between Pillow rasterizer and 60 fps Lottie rigs
_WOLF_EARS_SPEC = [
    (
        sign,
        ([(sign * 0.20, -0.34), (sign * 0.56, -0.78), (sign * 0.66, -0.10)], 0.06),
        ([(sign * 0.30, -0.32), (sign * 0.50, -0.60), (sign * 0.54, -0.22)], 0.035),
        (sign * 0.42, -0.28),
    )
    for sign in (-1, 1)
]
_WOLF_HEAD_SPEC = (
    [
        (-0.26, -0.44), (0.26, -0.44), (0.64, -0.12), (0.78, 0.14),
        (0.64, 0.22), (0.72, 0.30), (0.34, 0.46), (0.16, 0.60),
        (-0.16, 0.60), (-0.34, 0.46), (-0.72, 0.30), (-0.64, 0.22),
        (-0.78, 0.14), (-0.64, -0.12),
    ],
    0.04,
)
_WOLF_NOSE_SPEC = ([(-0.15, 0.28), (0.15, 0.28), (0.0, 0.46)], 0.05)

_FOX_EARS_SPEC = [
    (
        sign,
        ([(sign * 0.16, -0.32), (sign * 0.64, -0.78), (sign * 0.72, -0.04)], 0.065),
        ([(sign * 0.28, -0.30), (sign * 0.54, -0.58), (sign * 0.57, -0.18)], 0.04),
        (sign * 0.44, -0.26),
    )
    for sign in (-1, 1)
]
_FOX_HEAD_SPEC = (
    [
        (-0.28, -0.40), (0.28, -0.40), (0.64, -0.10), (0.82, 0.18),
        (0.42, 0.48), (0.14, 0.62), (-0.14, 0.62), (-0.42, 0.48),
        (-0.82, 0.18), (-0.64, -0.10),
    ],
    0.055,
)
_FOX_CHEEK_L_SPEC = ([(-0.71, 0.18), (-0.28, 0.26), (-0.08, 0.50), (-0.38, 0.41)], 0.04)
_FOX_CHEEK_R_SPEC = ([(0.71, 0.18), (0.28, 0.26), (0.08, 0.50), (0.38, 0.41)], 0.04)
_FOX_CHIN_SPEC = ([(-0.32, 0.36), (0.32, 0.36), (0.11, 0.53), (-0.11, 0.53)], 0.05)
_FOX_NOSE_SPEC = ([(-0.15, 0.31), (0.15, 0.31), (0.0, 0.49)], 0.05)

_RABBIT_EARS_SPEC = [
    (
        sign,
        ([(sign * 0.14, -0.26), (sign * 0.16, -0.82), (sign * 0.42, -0.80), (sign * 0.40, -0.24)], 0.11),
        ([(sign * 0.21, -0.32), (sign * 0.23, -0.71), (sign * 0.34, -0.70), (sign * 0.33, -0.30)], 0.05),
        (sign * 0.27, -0.28),
    )
    for sign in (-1, 1)
]
_RABBIT_HEAD_SPEC = (
    [
        (-0.34, -0.32), (0.34, -0.32), (0.64, -0.04), (0.68, 0.26),
        (0.46, 0.56), (0.16, 0.64), (-0.16, 0.64), (-0.46, 0.56),
        (-0.68, 0.26), (-0.64, -0.04),
    ],
    0.14,
)
_RABBIT_NOSE_SPEC = ([(-0.11, 0.28), (0.11, 0.28), (0.0, 0.40)], 0.04)

_GOAT_HORN_HEX = "#9C7E54"  # Warm horn/beard accent: 3.7:1 on #FFFFFF and 5.6:1 on #000000
_GOAT_HORNS_SPEC = [
    (
        sign,
        (
            [
                (sign * 0.14, -0.32), (sign * 0.22, -0.64), (sign * 0.48, -0.80),
                (sign * 0.52, -0.66), (sign * 0.36, -0.50), (sign * 0.32, -0.28),
            ],
            0.055,
        ),
    )
    for sign in (-1, 1)
]
_GOAT_EARS_SPEC = [
    (
        sign,
        ([(sign * 0.38, -0.22), (sign * 0.80, -0.10), (sign * 0.78, 0.10), (sign * 0.42, 0.04)], 0.065),
        ([(sign * 0.48, -0.14), (sign * 0.70, -0.06), (sign * 0.68, 0.04), (sign * 0.48, -0.02)], 0.03),
        (sign * 0.42, -0.10),
    )
    for sign in (-1, 1)
]
_GOAT_HEAD_SPEC = (
    [
        (-0.34, -0.38), (0.34, -0.38), (0.56, -0.10), (0.54, 0.22),
        (0.34, 0.48), (0.16, 0.58), (-0.16, 0.58), (-0.34, 0.48),
        (-0.54, 0.22), (-0.56, -0.10),
    ],
    0.09,
)
_GOAT_BEARD_SPEC = ([(-0.18, 0.52), (0.18, 0.52), (0.10, 0.74), (0.0, 0.80), (-0.10, 0.74)], 0.045)
_GOAT_NOSE_SPEC = ([(-0.14, 0.29), (0.14, 0.29), (0.06, 0.44), (-0.06, 0.44)], 0.045)

_ANIMAL_EYE_LAYOUT: dict[str, tuple[float, float, float, float]] = {
    # shape: (eye_sep_x, eye_y, eye_hw, eye_hh)
    "wolf": (0.24, 0.02, 0.064, 0.118),
    "fox": (0.25, 0.01, 0.064, 0.118),
    "rabbit": (0.24, 0.08, 0.064, 0.118),
    "goat": (0.22, 0.02, 0.062, 0.115),
}

_WOLF_EARS = [(s, _rounded_poly(*o), _rounded_poly(*i), p) for s, o, i, p in _WOLF_EARS_SPEC]
_WOLF_HEAD = _rounded_poly(*_WOLF_HEAD_SPEC)
_WOLF_NOSE = _rounded_poly(*_WOLF_NOSE_SPEC)

_FOX_EARS = [(s, _rounded_poly(*o), _rounded_poly(*i), p) for s, o, i, p in _FOX_EARS_SPEC]
_FOX_HEAD = _rounded_poly(*_FOX_HEAD_SPEC)
_FOX_CHEEK_L = _rounded_poly(*_FOX_CHEEK_L_SPEC)
_FOX_CHEEK_R = _rounded_poly(*_FOX_CHEEK_R_SPEC)
_FOX_CHIN = _rounded_poly(*_FOX_CHIN_SPEC)
_FOX_NOSE = _rounded_poly(*_FOX_NOSE_SPEC)

_RABBIT_EARS = [(s, _rounded_poly(*o), _rounded_poly(*i), p) for s, o, i, p in _RABBIT_EARS_SPEC]
_RABBIT_HEAD = _rounded_poly(*_RABBIT_HEAD_SPEC)
_RABBIT_NOSE = _rounded_poly(*_RABBIT_NOSE_SPEC)

_GOAT_HORNS = [(s, _rounded_poly(*h)) for s, h in _GOAT_HORNS_SPEC]
_GOAT_EARS = [(s, _rounded_poly(*o), _rounded_poly(*i), p) for s, o, i, p in _GOAT_EARS_SPEC]
_GOAT_HEAD = _rounded_poly(*_GOAT_HEAD_SPEC)
_GOAT_BEARD = _rounded_poly(*_GOAT_BEARD_SPEC)
_GOAT_NOSE = _rounded_poly(*_GOAT_NOSE_SPEC)


def _rgba_u8(rgb: tuple[float, float, float]) -> tuple[int, int, int, int]:
    return (
        int(round(max(0.0, min(1.0, rgb[0])) * 255)),
        int(round(max(0.0, min(1.0, rgb[1])) * 255)),
        int(round(max(0.0, min(1.0, rgb[2])) * 255)),
        255,
    )


def render_layered_animal_rgba(
    size: int,
    shape: str,
    palette: Palette,
    pose: Pose,
    supersample: int = 3,
    flat_bg_hex: str | None = None,
) -> Image.Image:
    """Render any flat-geometric animal rig (wolf, fox, rabbit, goat) matching the 60 fps Lottie rig."""
    s = size * max(supersample, 2)
    bg_rgba = _rgba_u8(hex_to_rgb(flat_bg_hex)) if flat_bg_hex else (0, 0, 0, 0)
    im = Image.new("RGBA", (s, s), bg_rgba)
    d = ImageDraw.Draw(im)

    c_main = _rgba_u8(hex_to_rgb(palette.base_hex))
    c_black = (22, 25, 32, 255)
    c_white = (255, 255, 255, 255)
    c_eye = _rgba_u8(hex_to_rgb(palette.eye_hex))
    c_horn = _rgba_u8(hex_to_rgb(_GOAT_HORN_HEX))

    face_dx = pose.yaw * 0.12
    face_dy = pose.pitch * 0.09
    muz_dx = pose.yaw * 0.065
    muz_dy = pose.pitch * 0.05

    def body_px(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        xf = _xform_pts(
            pts, tx=pose.tx, ty=pose.ty, rot_deg=pose.rot_deg, sx=pose.sx * _ANIMAL_SCALE, sy=pose.sy * _ANIMAL_SCALE
        )
        return [((x * 0.5 + 0.5) * s, (y * 0.5 + 0.5) * s) for x, y in xf]

    if shape == "wolf":
        for sign, eo, ei, piv in _WOLF_EARS:
            ear_deg = pose.ear_l_deg if sign < 0 else pose.ear_r_deg
            erot = sign * ear_deg + pose.yaw * 4.0
            d.polygon(body_px(_xform_pts(eo, rot_deg=erot, piv=piv)), fill=c_main)
            d.polygon(body_px(_xform_pts(ei, rot_deg=erot, piv=piv)), fill=c_black)
        d.polygon(body_px(_WOLF_HEAD), fill=c_main)
        d.polygon(body_px(_xform_pts(_WOLF_NOSE, tx=muz_dx * 1.15, ty=muz_dy * 1.15)), fill=c_black)
    elif shape == "fox":
        for sign, eo, ei, piv in _FOX_EARS:
            ear_deg = pose.ear_l_deg if sign < 0 else pose.ear_r_deg
            erot = sign * ear_deg + pose.yaw * 4.0
            d.polygon(body_px(_xform_pts(eo, rot_deg=erot, piv=piv)), fill=c_main)
            d.polygon(body_px(_xform_pts(ei, rot_deg=erot, piv=piv)), fill=c_white)
        d.polygon(body_px(_FOX_HEAD), fill=c_main)
        d.polygon(body_px(_xform_pts(_FOX_CHEEK_L, tx=muz_dx * 0.6, ty=muz_dy * 0.5)), fill=c_white)
        d.polygon(body_px(_xform_pts(_FOX_CHEEK_R, tx=muz_dx * 0.6, ty=muz_dy * 0.5)), fill=c_white)
        d.polygon(body_px(_xform_pts(_FOX_CHIN, tx=muz_dx * 0.6, ty=muz_dy * 0.5)), fill=c_white)
        d.polygon(body_px(_xform_pts(_FOX_NOSE, tx=muz_dx * 1.15, ty=muz_dy * 1.15)), fill=c_black)
    elif shape == "rabbit":
        for sign, eo, ei, piv in _RABBIT_EARS:
            ear_deg = pose.ear_l_deg if sign < 0 else pose.ear_r_deg
            erot = sign * ear_deg + pose.yaw * 4.0
            d.polygon(body_px(_xform_pts(eo, rot_deg=erot, piv=piv)), fill=c_main)
            d.polygon(body_px(_xform_pts(ei, rot_deg=erot, piv=piv)), fill=c_black)
        d.polygon(body_px(_RABBIT_HEAD), fill=c_main)
        d.polygon(body_px(_xform_pts(_RABBIT_NOSE, tx=muz_dx * 1.15, ty=muz_dy * 1.15)), fill=c_black)
    elif shape == "goat":
        for sign, eo, ei, piv in _GOAT_EARS:
            ear_deg = pose.ear_l_deg if sign < 0 else pose.ear_r_deg
            erot = sign * ear_deg * 0.85 + pose.yaw * 3.0
            d.polygon(body_px(_xform_pts(eo, rot_deg=erot, piv=piv)), fill=c_main)
            d.polygon(body_px(_xform_pts(ei, rot_deg=erot, piv=piv)), fill=c_black)
        for _sign, horn in _GOAT_HORNS:
            d.polygon(body_px(horn), fill=c_horn)
        d.polygon(body_px(_GOAT_BEARD), fill=c_horn)
        d.polygon(body_px(_GOAT_HEAD), fill=c_main)
        d.polygon(body_px(_xform_pts(_GOAT_NOSE, tx=muz_dx * 1.15, ty=muz_dy * 1.15)), fill=c_black)

    eye_sep, eye_y, eye_hw, eye_hh = _ANIMAL_EYE_LAYOUT[shape]
    fs_l = max(0.66, 1.0 - 0.28 * max(0.0, -pose.yaw))
    fs_r = max(0.66, 1.0 - 0.28 * max(0.0, pose.yaw))
    hh_l = max(0.014, eye_hh * pose.eye_sy * pose.eye_l_sy * (1.0 - 0.90 * pose.blink_l))
    hh_r = max(0.014, eye_hh * pose.eye_sy * pose.eye_r_sy * (1.0 - 0.90 * pose.blink_r))
    el = _make_vector_eye_poly(-eye_sep + face_dx, eye_y + face_dy, eye_hw * pose.eye_sx * fs_l, hh_l, rot_deg=14.0 * pose.tense, happy=pose.happy)
    er = _make_vector_eye_poly(eye_sep + face_dx, eye_y + face_dy, eye_hw * pose.eye_sx * fs_r, hh_r, rot_deg=-14.0 * pose.tense, happy=pose.happy)
    d.polygon(body_px(el), fill=c_eye)
    d.polygon(body_px(er), fill=c_eye)

    return im.resize((size, size), Image.LANCZOS)


def render_frame_rgba(
    size: int,
    shape: str,
    palette: Palette,
    eye_style: str,
    pose: Pose,
    supersample: int = 2,
    flat_bg_hex: str | None = None,
    style: str = "flat",
) -> Image.Image:
    """Render one companion frame with 3D-projected capsule eyes (flat solid or 2.5D/3D studio-lit)."""
    if shape in _ANIMAL_SHAPES and style == "flat":
        return render_layered_animal_rgba(size, shape, palette, pose, supersample=max(supersample, 3), flat_bg_hex=flat_bg_hex)
    w = size * supersample
    coords = np.linspace(-1.0, 1.0, w, dtype=np.float32)
    gx, gy = np.meshgrid(coords, coords)

    # Inverse body transform
    px = gx - pose.tx
    py = gy - pose.ty
    rad = math.radians(-pose.rot_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    lx = (px * ca - py * sa) / max(pose.sx, 0.5)
    ly = (px * sa + py * ca) / max(pose.sy, 0.5)

    d, char_r = shape_sdf(shape, lx, ly)
    px_step = 2.0 / w

    # Soft anti-aliased silhouette alpha
    body_alpha = np.clip(0.5 - d / (px_step * 1.35), 0.0, 1.0)
    base = np.array(hex_to_rgb(palette.base_hex), dtype=np.float32)

    if style == "flat":
        body_rgb = np.broadcast_to(base[None, None, :], (w, w, 3)).copy()
    else:
        # Smooth 3D superellipsoid dome heightfield for rich studio lighting
        u = np.clip(-d / char_r, 0.0, 1.0)
        dome_p = 2.15
        z = np.power(np.clip(1.0 - np.power(1.0 - u, dome_p), 0.0, 1.0), 1.0 / dome_p)

        dz_dy, dz_dx = np.gradient(z, px_step)
        nx = -dz_dx * 0.62
        ny = -dz_dy * 0.62
        nz = np.ones_like(z)
        n_len = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
        nx /= n_len
        ny /= n_len
        nz /= n_len

        highlight_col = np.array(mix_rgb(tuple(base), (1.0, 1.0, 1.0), 0.42), dtype=np.float32)
        deep_col = np.array(mix_rgb(tuple(base), (0.04, 0.05, 0.12), 0.52), dtype=np.float32)
        rim_col = np.array(mix_rgb(tuple(base), (1.0, 1.0, 1.0), 0.58), dtype=np.float32)

        kx, ky, kz = -0.38, -0.52, 0.76
        ndotl = np.clip(nx * kx + ny * ky + nz * kz, 0.0, 1.0)
        wrap_diff = np.clip((ndotl + 0.35) / 1.35, 0.0, 1.0)
        fill = np.clip(nx * 0.45 + ny * 0.55 + nz * 0.70, 0.0, 1.0) * 0.16

        hx, hy, hz = kx, ky, kz + 1.0
        h_len = math.sqrt(hx * hx + hy * hy + hz * hz)
        hx, hy, hz = hx / h_len, hy / h_len, hz / h_len
        ndoth = np.clip(nx * hx + ny * hy + nz * hz, 0.0, 1.0)
        spec_broad = np.power(ndoth, 14.0) * 0.22
        spec_tight = np.power(ndoth, 52.0) * 0.14
        fresnel = np.power(np.clip(1.0 - nz, 0.0, 1.0), 2.4) * 0.34

        body_rgb = (
            deep_col[None, None, :] * (1.0 - wrap_diff[..., None])
            + base[None, None, :] * wrap_diff[..., None]
        )
        body_rgb = body_rgb + base[None, None, :] * fill[..., None]
        body_rgb = body_rgb + highlight_col[None, None, :] * (spec_broad + spec_tight)[..., None]
        body_rgb = body_rgb + rim_col[None, None, :] * fresnel[..., None]
        body_rgb = np.clip(body_rgb, 0.0, 1.0)

    # Per-shape face centering so eyes sit dead-center on animal silhouettes with ears/horns
    face_y_offset, face_scale = {
        "wolf": (0.12, 0.86),
        "fox": (0.14, 0.86),
        "rabbit": (0.22, 0.84),
        "goat": (0.14, 0.84),
    }.get(shape, (0.0, 1.0))

    # 3D-projected capsule eyes
    if eye_style == "wide":
        base_sep, base_hw, base_hh = 0.23, 0.105, 0.135
    elif eye_style == "cute":
        base_sep, base_hw, base_hh = 0.21, 0.10, 0.175
    else:  # capsule (classic Grok Bot proportions)
        base_sep, base_hw, base_hh = 0.225, 0.088, 0.165

    base_sep *= face_scale
    base_hw *= face_scale
    base_hh *= face_scale

    # Spherical projection: eyes sit on a virtual sphere of radius R_s = 0.70 * face_scale
    r_sphere = 0.70 * face_scale
    yaw_rad = pose.yaw * 0.52
    pitch_rad = pose.pitch * 0.42
    eye_spread_rad = math.asin(min(base_sep / r_sphere, 0.8))

    # Left and right eye angular positions on sphere
    a_l = -eye_spread_rad + yaw_rad
    a_r = eye_spread_rad + yaw_rad

    lx_e = r_sphere * math.sin(a_l)
    rx_e = r_sphere * math.sin(a_r)
    # Foreshortening as eye rotates toward the limb of the sphere
    foreshort_l = max(0.55, math.cos(a_l))
    foreshort_r = max(0.55, math.cos(a_r))

    # Slight vertical curve along the sphere with pitch + yaw
    eye_y_base = -0.02 + face_y_offset + 0.34 * face_scale * math.sin(pitch_rad)
    ly_e = eye_y_base + 0.04 * (1.0 - math.cos(a_l)) * (1.0 if pitch_rad >= 0 else -1.0)
    ry_e = eye_y_base + 0.04 * (1.0 - math.cos(a_r)) * (1.0 if pitch_rad >= 0 else -1.0)

    hw_l = base_hw * pose.eye_sx * foreshort_l
    hw_r = base_hw * pose.eye_sx * foreshort_r
    hh_l = max(0.016, base_hh * pose.eye_sy * (1.0 - 0.90 * pose.blink_l))
    hh_r = max(0.016, base_hh * pose.eye_sy * (1.0 - 0.90 * pose.blink_r))

    d_el = eye_capsule_sdf(lx, ly, lx_e, ly_e, hw_l, hh_l, happy=pose.happy, tense=pose.tense, is_left=True)
    d_er = eye_capsule_sdf(lx, ly, rx_e, ry_e, hw_r, hh_r, happy=pose.happy, tense=pose.tense, is_left=False)
    d_eyes = np.minimum(d_el, d_er)

    if style != "flat":
        # Soft micro-shadow directly under eyes on the 3D body surface
        d_el_sh = eye_capsule_sdf(lx, ly - 0.016, lx_e, ly_e, hw_l * 1.03, hh_l * 1.03, happy=pose.happy, tense=pose.tense, is_left=True)
        d_er_sh = eye_capsule_sdf(lx, ly - 0.016, rx_e, ry_e, hw_r * 1.03, hh_r * 1.03, happy=pose.happy, tense=pose.tense, is_left=False)
        d_eyes_sh = np.minimum(d_el_sh, d_er_sh)
        eye_shadow = np.clip(0.5 - d_eyes_sh / (px_step * 7.5), 0.0, 1.0) * 0.22 * body_alpha
        body_rgb = body_rgb * (1.0 - eye_shadow[..., None])

    eye_alpha = np.clip(0.5 - d_eyes / (px_step * 1.35), 0.0, 1.0) * body_alpha
    eye_col = np.array(hex_to_rgb(palette.eye_hex), dtype=np.float32)

    final_rgb = body_rgb * (1.0 - eye_alpha[..., None]) + eye_col[None, None, :] * eye_alpha[..., None]

    if flat_bg_hex:
        bg_col = np.array(hex_to_rgb(flat_bg_hex), dtype=np.float32)
        # Subtle radial studio vignette on flat background
        r2 = np.clip(gx * gx + gy * gy, 0.0, 2.0)
        bg_grad = bg_col[None, None, :] * (1.18 - 0.28 * np.sqrt(r2))[..., None]
        bg_grad = np.clip(bg_grad, 0.0, 1.0)
        # Soft drop shadow behind floating bot on flat background
        d_bg_sh, _ = shape_sdf(shape, (gx - pose.tx) * 0.98, (gy - pose.ty - 0.055) * 0.98)
        bg_shadow = np.clip(0.5 - d_bg_sh / 0.14, 0.0, 1.0) * 0.32
        bg_grad = bg_grad * (1.0 - bg_shadow[..., None])
        comp_rgb = bg_grad * (1.0 - body_alpha[..., None]) + final_rgb * body_alpha[..., None]
        rgba = np.concatenate([comp_rgb, np.ones((w, w, 1), dtype=np.float32)], axis=-1)
    else:
        rgba = np.concatenate([final_rgb, body_alpha[..., None]], axis=-1)

    img = Image.fromarray(np.clip(rgba * 255.0, 0, 255).astype(np.uint8), "RGBA")
    if supersample > 1:
        img = img.resize((size, size), Image.LANCZOS)
    return img


# ---------------------------------------------------------------------------
# 60 fps Vector Lottie (.tgs) Generator (ThorVG-compatible)
# ---------------------------------------------------------------------------


def _bezier_shape_path(shape: str, cx: float, cy: float, r: float) -> dict[str, object]:
    """Build a closed Lottie cubic-bezier path centered at (cx, cy) with radius r."""
    k_circ = 0.55228475

    if shape == "orb":
        v = [[cx, cy - r], [cx + r, cy], [cx, cy + r], [cx - r, cy]]
        o = [[r * k_circ, 0], [0, r * k_circ], [-r * k_circ, 0], [0, -r * k_circ]]
        i = [[-r * k_circ, 0], [0, -r * k_circ], [r * k_circ, 0], [0, r * k_circ]]
        return {"c": True, "v": v, "i": i, "o": o}

    if shape == "squircle":
        k = 0.72
        v = [[cx, cy - r], [cx + r, cy], [cx, cy + r], [cx - r, cy]]
        o = [[r * k, 0], [0, r * k], [-r * k, 0], [0, -r * k]]
        i = [[-r * k, 0], [0, -r * k], [r * k, 0], [0, r * k]]
        return {"c": True, "v": v, "i": i, "o": o}

    if shape == "pill":
        rx, ry = r * 1.04, r * 0.88
        kx, ky = 0.66, 0.60
        v = [[cx, cy - ry], [cx + rx, cy], [cx, cy + ry], [cx - rx, cy]]
        o = [[rx * kx, 0], [0, ry * ky], [-rx * kx, 0], [0, -ry * ky]]
        i = [[-rx * kx, 0], [0, -ry * ky], [rx * kx, 0], [0, ry * ky]]
        return {"c": True, "v": v, "i": i, "o": o}

    if shape == "drop":
        v = [[cx, cy - r * 1.03], [cx + r * 0.96, cy + r * 0.08], [cx, cy + r * 0.98], [cx - r * 0.96, cy + r * 0.08]]
        o = [[r * 0.44, r * 0.04], [0, r * 0.56], [-r * 0.58, 0], [0, -r * 0.56]]
        i = [[-r * 0.44, r * 0.04], [0, -r * 0.56], [r * 0.58, 0], [0, r * 0.56]]
        return {"c": True, "v": v, "i": i, "o": o}

    if shape == "hex":
        pts = []
        ins = []
        outs = []
        for idx in range(6):
            ang = math.radians(-90 + idx * 60)
            px = cx + r * math.cos(ang)
            py = cy + r * math.sin(ang)
            tx = -math.sin(ang) * r * 0.28
            ty = math.cos(ang) * r * 0.28
            pts.append([round(px, 2), round(py, 2)])
            ins.append([round(-tx, 2), round(-ty, 2)])
            outs.append([round(tx, 2), round(ty, 2)])
        return {"c": True, "v": pts, "i": ins, "o": outs}

    if shape == "cloud":
        # Plush 6-lobe scalloped companion badge matching shape_sdf("cloud"):
        # r(theta) = 0.72 + 0.065 * cos(6 * (theta + pi/6)), char_r = 0.76
        pts, ins, outs = [], [], []
        for idx in range(12):
            ang = -math.pi / 2.0 + idx * (math.pi / 6.0)
            rr = (0.72 + (0.065 if idx % 2 == 0 else -0.065)) / 0.76
            rad = r * rr
            px = cx + rad * math.cos(ang)
            py = cy + rad * math.sin(ang)
            # At every peak and valley dr/dtheta == 0, so tangent is strictly perpendicular to radial
            handle = rad * (math.pi / 18.0)
            tx = -math.sin(ang) * handle
            ty = math.cos(ang) * handle
            pts.append([round(px, 2), round(py, 2)])
            ins.append([round(-tx, 2), round(-ty, 2)])
            outs.append([round(tx, 2), round(ty, 2)])
        return {"c": True, "v": pts, "i": ins, "o": outs}

    return _bezier_shape_path("orb", cx, cy, r)


def _rounded_poly_to_lottie_path(
    points: list[tuple[float, float]],
    radius: float,
    scale: float,
    offset: tuple[float, float] = (0.0, 0.0),
) -> dict[str, object]:
    """Convert a rounded polygon into an exact, compact Lottie cubic-bezier path."""
    n = len(points)
    ox_off, oy_off = offset
    verts: list[list[float]] = []
    ins: list[list[float]] = []
    outs: list[list[float]] = []
    for i in range(n):
        p0, p1, p2 = points[(i - 1) % n], points[i], points[(i + 1) % n]
        v1 = (p0[0] - p1[0], p0[1] - p1[1])
        v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < 1e-6 or l2 < 1e-6:
            verts.append([round((p1[0] - ox_off) * scale, 2), round((p1[1] - oy_off) * scale, 2)])
            ins.append([0.0, 0.0])
            outs.append([0.0, 0.0])
            continue
        u1, u2 = (v1[0] / l1, v1[1] / l1), (v2[0] / l2, v2[1] / l2)
        dot = max(-0.999, min(0.999, u1[0] * u2[0] + u1[1] * u2[1]))
        half_ang = math.acos(dot) / 2.0
        tan_half = math.tan(half_ang)
        if tan_half < 1e-4:
            verts.append([round((p1[0] - ox_off) * scale, 2), round((p1[1] - oy_off) * scale, 2)])
            ins.append([0.0, 0.0])
            outs.append([0.0, 0.0])
            continue
        dist = min(radius / tan_half, l1 * 0.45, l2 * 0.45)
        eff_r = dist * tan_half
        a = (p1[0] + u1[0] * dist, p1[1] + u1[1] * dist)
        b = (p1[0] + u2[0] * dist, p1[1] + u2[1] * dist)
        bx, by = u1[0] + u2[0], u1[1] + u2[1]
        bl = math.hypot(bx, by)
        if bl < 1e-6:
            verts.append([round((p1[0] - ox_off) * scale, 2), round((p1[1] - oy_off) * scale, 2)])
            ins.append([0.0, 0.0])
            outs.append([0.0, 0.0])
            continue
        c_dist = eff_r / math.sin(half_ang)
        cx, cy = p1[0] + (bx / bl) * c_dist, p1[1] + (by / bl) * c_dist
        ang_a = math.atan2(a[1] - cy, a[0] - cx)
        ang_b = math.atan2(b[1] - cy, b[0] - cx)
        diff = ang_b - ang_a
        while diff > math.pi:
            diff -= 2.0 * math.pi
        while diff < -math.pi:
            diff += 2.0 * math.pi
        h = (4.0 / 3.0) * eff_r * math.tan(diff / 4.0) * scale
        out_a = [round(-math.sin(ang_a) * h, 2), round(math.cos(ang_a) * h, 2)]
        in_b = [round(math.sin(ang_b) * h, 2), round(-math.cos(ang_b) * h, 2)]

        verts.append([round((a[0] - ox_off) * scale, 2), round((a[1] - oy_off) * scale, 2)])
        ins.append([0.0, 0.0])
        outs.append(out_a)

        verts.append([round((b[0] - ox_off) * scale, 2), round((b[1] - oy_off) * scale, 2)])
        ins.append(in_b)
        outs.append([0.0, 0.0])

    return {"c": True, "v": verts, "i": ins, "o": outs}


def _simplify_keyframes(
    times: list[float],
    values: list[list[float]],
    tol: float,
) -> tuple[list[float], list[list[float]]]:
    """Prune redundant collinear/constant keyframes via Ramer-Douglas-Peucker while preserving extrema & holds."""
    n = len(times)
    if n <= 2 or tol <= 0.0:
        return times, values

    keep = [False] * n
    keep[0] = True
    keep[-1] = True

    # Always preserve local extrema and flat-hold boundaries on every channel
    dims = len(values[0])
    for k in range(1, n - 1):
        for c in range(dims):
            d_prev = values[k][c] - values[k - 1][c]
            d_next = values[k + 1][c] - values[k][c]
            if (d_prev * d_next < 0.0) or ((abs(d_prev) < 1e-5) != (abs(d_next) < 1e-5)):
                keep[k] = True
                break

    def rdp(start: int, end: int) -> None:
        if end - start <= 1:
            return
        t0, t1 = times[start], times[end]
        dt = t1 - t0
        if dt <= 0:
            return
        max_err = 0.0
        max_idx = -1
        for k in range(start + 1, end):
            u = (times[k] - t0) / dt
            err = 0.0
            for c in range(dims):
                interp = values[start][c] + (values[end][c] - values[start][c]) * u
                err = max(err, abs(values[k][c] - interp))
            if err > max_err:
                max_err = err
                max_idx = k
        if max_err > tol and max_idx != -1:
            keep[max_idx] = True
            rdp(start, max_idx)
            rdp(max_idx, end)

    # Run RDP between already-pinned extrema/holds
    pinned = [i for i, flag in enumerate(keep) if flag]
    for a, b in zip(pinned, pinned[1:]):
        rdp(a, b)

    out_t = [times[i] for i in range(n) if keep[i]]
    out_v = [values[i] for i in range(n) if keep[i]]
    return out_t, out_v


def _hermite_slopes(times: list[float], values: list[list[float]], *, loop: bool) -> list[list[float]]:
    """Compute monotone Fritsch-Carlson C1-continuous slopes (zero overshoot, zero stop-go)."""
    n = len(times)
    dims = len(values[0])
    slopes = [[0.0] * dims for _ in range(n)]
    if n < 2:
        return slopes

    for c in range(dims):
        secants = [
            (values[k + 1][c] - values[k][c]) / max(times[k + 1] - times[k], 1e-6)
            for k in range(n - 1)
        ]
        for k in range(1, n - 1):
            s0, s1 = secants[k - 1], secants[k]
            if s0 * s1 <= 0.0 or abs(s0) < 1e-6 or abs(s1) < 1e-6:
                slopes[k][c] = 0.0
            else:
                # Weighted harmonic mean (Fritsch-Carlson monotone C1)
                w1 = 2.0 * (times[k + 1] - times[k]) + (times[k] - times[k - 1])
                w2 = (times[k + 1] - times[k]) + 2.0 * (times[k] - times[k - 1])
                slopes[k][c] = (w1 + w2) / (w1 / s0 + w2 / s1)

        if loop and abs(values[0][c] - values[-1][c]) < 1e-4:
            s_prev = secants[-1]
            s_next = secants[0]
            if s_prev * s_next > 0.0 and abs(s_prev) >= 1e-6 and abs(s_next) >= 1e-6:
                dt_prev = times[-1] - times[-2]
                dt_next = times[1] - times[0]
                w1 = 2.0 * dt_next + dt_prev
                w2 = dt_next + 2.0 * dt_prev
                m_seam = (w1 + w2) / (w1 / s_prev + w2 / s_next)
                slopes[0][c] = m_seam
                slopes[-1][c] = m_seam
    return slopes


def _lottie_prop(
    times: list[float],
    values: list[list[float]],
    *,
    loop: bool = True,
    is_spatial: bool = False,
    is_scalar: bool = False,
    tol: float = 0.05,
) -> dict[str, object]:
    """Build a ThorVG-safe Lottie animated property with C1-continuous tangents (no stop-go pulse)."""
    dims = len(values[0])
    # Collapse constant channels to static properties
    is_const = all(
        abs(values[k][c] - values[0][c]) < 1e-4
        for k in range(1, len(values))
        for c in range(dims)
    )
    if is_const:
        if is_scalar:
            return {"a": 0, "k": round(values[0][0], 3)}
        return {"a": 0, "k": [round(v, 3) for v in values[0]]}

    if is_spatial:
        # Split animated 2D position into independent scalar x/y curves so 1D bobs keep C1 easing
        return {
            "s": True,
            "x": _lottie_prop(times, [[v[0]] for v in values], loop=loop, is_scalar=True, tol=tol),
            "y": _lottie_prop(times, [[v[1]] for v in values], loop=loop, is_scalar=True, tol=tol),
        }

    st, sv = _simplify_keyframes(times, values, tol=tol)
    slopes = _hermite_slopes(st, sv, loop=loop)
    kfs: list[dict[str, object]] = []
    n = len(st)

    for idx in range(n):
        t_val = int(round(st[idx])) if abs(st[idx] - round(st[idx])) < 1e-4 else round(st[idx], 2)
        s_val = [round(v, 3) for v in sv[idx]]
        if idx == n - 1:
            kfs.append({"t": t_val, "s": s_val})
            continue

        dt = max(st[idx + 1] - st[idx], 1e-6)
        ox_list: list[float] = []
        oy_list: list[float] = []
        ix_list: list[float] = []
        iy_list: list[float] = []
        for c in range(dims):
            dv = sv[idx + 1][c] - sv[idx][c]
            ox_list.append(0.333)
            ix_list.append(0.667)
            if abs(dv) < 1e-6:
                oy_list.append(0.333)
                iy_list.append(0.667)
            else:
                oy = max(0.0, min(1.0, (slopes[idx][c] * dt) / (3.0 * dv)))
                iy = max(0.0, min(1.0, 1.0 - (slopes[idx + 1][c] * dt) / (3.0 * dv)))
                oy_list.append(round(oy, 3))
                iy_list.append(round(iy, 3))
        kfs.append({
            "t": t_val,
            "s": s_val,
            "o": {"x": ox_list, "y": oy_list},
            "i": {"x": ix_list, "y": iy_list},
        })

    return {"a": 1, "k": kfs}


def _lottie_scale_1d(
    times: list[float],
    values: list[float],
    *,
    axis: int,
    dims: int = 3,
    loop: bool = True,
    tol: float = 0.3,
) -> dict[str, object]:
    """Emit a 1D scale property (only axis 0=sx or 1=sy varies) with uniform scalar easing across dims."""
    def vec(val: float) -> list[float]:
        v = [100.0] * dims
        v[axis] = round(val, 3)
        return v

    if all(abs(v - values[0]) < 1e-4 for v in values[1:]):
        return {"a": 0, "k": vec(values[0])}

    st, sv = _simplify_keyframes(times, [[v] for v in values], tol=tol)
    slopes = _hermite_slopes(st, sv, loop=loop)
    kfs: list[dict[str, object]] = []
    n = len(st)
    for idx in range(n):
        t_val = int(round(st[idx])) if abs(st[idx] - round(st[idx])) < 1e-4 else round(st[idx], 2)
        s_val = vec(sv[idx][0])
        if idx == n - 1:
            kfs.append({"t": t_val, "s": s_val})
            continue
        dt = max(st[idx + 1] - st[idx], 1e-6)
        dv = sv[idx + 1][0] - sv[idx][0]
        if abs(dv) < 1e-6:
            oy, iy = 0.333, 0.667
        else:
            oy = round(max(0.0, min(1.0, (slopes[idx][0] * dt) / (3.0 * dv))), 3)
            iy = round(max(0.0, min(1.0, 1.0 - (slopes[idx + 1][0] * dt) / (3.0 * dv))), 3)
        kfs.append({
            "t": t_val,
            "s": s_val,
            "o": {"x": [0.333] * dims, "y": [oy] * dims},
            "i": {"x": [0.667] * dims, "y": [iy] * dims},
        })
    return {"a": 1, "k": kfs}


def _make_static_fill_group(name: str, path: dict[str, object], rgb: tuple[float, float, float]) -> dict[str, object]:
    return {
        "ty": "gr",
        "nm": name,
        "it": [
            {"ty": "sh", "d": 1, "ks": {"a": 0, "k": path}, "nm": "Path"},
            {
                "ty": "fl",
                "c": {"a": 0, "k": [round(rgb[0], 4), round(rgb[1], 4), round(rgb[2], 4), 1]},
                "o": {"a": 0, "k": 100},
                "r": 1,
                "nm": "Fill",
            },
            {
                "ty": "tr",
                "p": {"a": 0, "k": [0, 0]},
                "a": {"a": 0, "k": [0, 0]},
                "s": {"a": 0, "k": [100, 100]},
                "r": {"a": 0, "k": 0},
                "o": {"a": 0, "k": 100},
            },
        ],
    }


def build_lottie_state_json(
    state: str,
    shape: str,
    palette: Palette,
    eye_style: str,
    style: str = "flat",
    loop: bool = True,
) -> dict[str, object]:
    """Build a 60 fps ThorVG-compatible Lottie JSON for one state (all geometric & animal shapes)."""
    w = 512
    h = 512
    cx = 256.0
    cy = 256.0
    fps = 60
    duration_s = 2.0 if state in ("working", "done", "error") else 2.4
    total_frames = int(round(duration_s * fps))
    samples = 30

    base_rgb = hex_to_rgb(palette.base_hex)
    hi_rgb = mix_rgb(base_rgb, (1.0, 1.0, 1.0), 0.36)
    deep_rgb = mix_rgb(base_rgb, (0.04, 0.05, 0.14), 0.42)
    rim_rgb = mix_rgb(base_rgb, (1.0, 1.0, 1.0), 0.45)
    eye_rgb = hex_to_rgb(palette.eye_hex)
    black_rgb = hex_to_rgb("#161920")
    white_rgb = (1.0, 1.0, 1.0)
    horn_rgb = hex_to_rgb(_GOAT_HORN_HEX)

    is_animal = shape in _ANIMAL_SHAPES
    animal_px_scale = 256.0 * _ANIMAL_SCALE

    if is_animal:
        eye_sep_u, eye_y_u, eye_hw_u, eye_hh_u = _ANIMAL_EYE_LAYOUT[shape]
        eye_w = round(eye_hw_u * 2.0 * animal_px_scale, 2)
        eye_h = round(eye_hh_u * 2.0 * animal_px_scale, 2)
    else:
        if eye_style == "wide":
            base_sep, base_hw, base_hh = 0.23, 0.105, 0.135
        elif eye_style == "cute":
            base_sep, base_hw, base_hh = 0.21, 0.10, 0.175
        else:
            base_sep, base_hw, base_hh = 0.225, 0.088, 0.165
        eye_w = round(base_hw * 2.0 * 256.0, 2)
        eye_h = round(base_hh * 2.0 * 256.0, 2)
        eye_spread_rad = math.asin(min(base_sep / 0.70, 0.8))
    eye_r = round(min(eye_w, eye_h) * 0.5, 2)

    times: list[float] = []
    body_pos: list[list[float]] = []
    body_rot: list[list[float]] = []
    body_scl: list[list[float]] = []

    eye_l_pos: list[list[float]] = []
    eye_r_pos: list[list[float]] = []
    eye_l_scl: list[list[float]] = []
    eye_r_scl: list[list[float]] = []
    eye_l_rot: list[list[float]] = []
    eye_r_rot: list[list[float]] = []
    cap_op: list[list[float]] = []
    happy_op: list[list[float]] = []

    ear_l_rot: list[list[float]] = []
    ear_r_rot: list[list[float]] = []
    nose_pos: list[list[float]] = []
    cheek_pos: list[list[float]] = []

    has_happy = False

    for idx in range(samples + 1):
        frac = idx / samples
        frame_t = frac * total_frames
        p = evaluate_pose(state, frac)
        if p.happy > 0.05:
            has_happy = True
        times.append(frame_t)

        body_pos.append([cx + p.tx * 256.0, cy + p.ty * 256.0, 0.0])
        body_rot.append([p.rot_deg])
        body_scl.append([p.sx * 100.0, p.sy * 100.0, 100.0])

        # Crossfade capsule eye <-> happy ^ arch cleanly around happy = 0.5
        c_o = 100.0 * max(0.0, min(1.0, 1.0 - (p.happy - 0.25) * 2.5))
        h_o = 100.0 * max(0.0, min(1.0, (p.happy - 0.25) * 2.5))
        cap_op.append([c_o])
        happy_op.append([h_o])

        if is_animal:
            face_dx = p.yaw * 0.12
            face_dy = p.pitch * 0.09
            muz_dx = p.yaw * 0.065
            muz_dy = p.pitch * 0.05
            fs_l = max(0.66, 1.0 - 0.28 * max(0.0, -p.yaw))
            fs_r = max(0.66, 1.0 - 0.28 * max(0.0, p.yaw))
            eye_l_pos.append([(-eye_sep_u + face_dx) * animal_px_scale, (eye_y_u + face_dy) * animal_px_scale, 0.0])
            eye_r_pos.append([(eye_sep_u + face_dx) * animal_px_scale, (eye_y_u + face_dy) * animal_px_scale, 0.0])

            sy_l = max(0.10, p.eye_sy * p.eye_l_sy * (1.0 - 0.90 * p.blink_l))
            sy_r = max(0.10, p.eye_sy * p.eye_r_sy * (1.0 - 0.90 * p.blink_r))
            eye_l_scl.append([p.eye_sx * fs_l * 100.0, sy_l * 100.0, 100.0])
            eye_r_scl.append([p.eye_sx * fs_r * 100.0, sy_r * 100.0, 100.0])

            eye_l_rot.append([14.0 * p.tense])
            eye_r_rot.append([-14.0 * p.tense])

            ear_mul = 0.85 if shape == "goat" else 1.0
            yaw_ear = 3.0 if shape == "goat" else 4.0
            ear_l_rot.append([-p.ear_l_deg * ear_mul + p.yaw * yaw_ear])
            ear_r_rot.append([p.ear_r_deg * ear_mul + p.yaw * yaw_ear])
            nose_pos.append([muz_dx * 1.15 * animal_px_scale, muz_dy * 1.15 * animal_px_scale, 0.0])
            cheek_pos.append([muz_dx * 0.6 * animal_px_scale, muz_dy * 0.5 * animal_px_scale, 0.0])
        else:
            yaw_rad = p.yaw * 0.52
            pitch_rad = p.pitch * 0.42
            a_l = -eye_spread_rad + yaw_rad
            a_r = eye_spread_rad + yaw_rad
            fs_l = max(0.55, math.cos(a_l))
            fs_r = max(0.55, math.cos(a_r))

            eye_y = -0.02 + 0.34 * math.sin(pitch_rad)
            ly = eye_y + 0.04 * (1.0 - math.cos(a_l)) * (1.0 if pitch_rad >= 0 else -1.0)
            ry = eye_y + 0.04 * (1.0 - math.cos(a_r)) * (1.0 if pitch_rad >= 0 else -1.0)

            eye_l_pos.append([0.70 * math.sin(a_l) * 256.0, ly * 256.0, 0.0])
            eye_r_pos.append([0.70 * math.sin(a_r) * 256.0, ry * 256.0, 0.0])

            sy_l = max(0.10, p.eye_sy * p.eye_l_sy * (1.0 - 0.90 * p.blink_l))
            sy_r = max(0.10, p.eye_sy * p.eye_r_sy * (1.0 - 0.90 * p.blink_r))
            eye_l_scl.append([p.eye_sx * fs_l * 100.0, sy_l * 100.0, 100.0])
            eye_r_scl.append([p.eye_sx * fs_r * 100.0, sy_r * 100.0, 100.0])

            eye_l_rot.append([12.0 * p.tense])
            eye_r_rot.append([-12.0 * p.tense])

    def make_eye_layer(ind: int, name: str, pos_vals: list[list[float]], scl_vals: list[list[float]], rot_vals: list[list[float]]) -> dict[str, object]:
        eye_shapes: list[dict[str, object]] = [
            {
                "ty": "gr",
                "nm": "Capsule",
                "it": [
                    {
                        "ty": "rc",
                        "d": 1,
                        "s": {"a": 0, "k": [eye_w, eye_h]},
                        "p": {"a": 0, "k": [0, 0]},
                        "r": {"a": 0, "k": eye_r},
                        "nm": "Rect",
                    },
                    {
                        "ty": "fl",
                        "c": {"a": 0, "k": [round(eye_rgb[0], 4), round(eye_rgb[1], 4), round(eye_rgb[2], 4), 1]},
                        "o": {"a": 0, "k": 100},
                        "r": 1,
                        "nm": "Fill",
                    },
                    {
                        "ty": "tr",
                        "p": {"a": 0, "k": [0, 0]},
                        "a": {"a": 0, "k": [0, 0]},
                        "s": {"a": 0, "k": [100, 100]},
                        "r": {"a": 0, "k": 0},
                        "o": _lottie_prop(times, cap_op, loop=loop, is_scalar=True, tol=0.5) if has_happy else {"a": 0, "k": 100},
                    },
                ],
            }
        ]
        if has_happy:
            arch_span = round(eye_w * 0.82, 2)
            arch_lift = round(eye_h * 0.28, 2)
            arch_stroke = round(max(10.0, eye_w * 0.36), 2)
            arch_path = {
                "c": False,
                "v": [[-arch_span, arch_lift * 0.5], [0.0, -arch_lift], [arch_span, arch_lift * 0.5]],
                "i": [[0.0, 0.0], [-arch_span * 0.45, 0.0], [0.0, 0.0]],
                "o": [[0.0, 0.0], [arch_span * 0.45, 0.0], [0.0, 0.0]],
            }
            eye_shapes.append({
                "ty": "gr",
                "nm": "HappyArch",
                "it": [
                    {"ty": "sh", "d": 1, "ks": {"a": 0, "k": arch_path}, "nm": "Arch"},
                    {
                        "ty": "st",
                        "c": {"a": 0, "k": [round(eye_rgb[0], 4), round(eye_rgb[1], 4), round(eye_rgb[2], 4), 1]},
                        "o": {"a": 0, "k": 100},
                        "w": {"a": 0, "k": arch_stroke},
                        "lc": 2,
                        "lj": 2,
                        "nm": "Stroke",
                    },
                    {
                        "ty": "tr",
                        "p": {"a": 0, "k": [0, 0]},
                        "a": {"a": 0, "k": [0, 0]},
                        "s": {"a": 0, "k": [100, 100]},
                        "r": {"a": 0, "k": 0},
                        "o": _lottie_prop(times, happy_op, loop=loop, is_scalar=True, tol=0.5),
                    },
                ],
            })

        # Split eye sx (layer) and sy (nested group) so ThorVG doesn't apply sx's easing curve to sy blinks
        sy_group: dict[str, object] = {
            "ty": "gr",
            "nm": "EyeScaleY",
            "it": [
                *eye_shapes,
                {
                    "ty": "tr",
                    "p": {"a": 0, "k": [0, 0]},
                    "a": {"a": 0, "k": [0, 0]},
                    "s": _lottie_scale_1d(times, [v[1] for v in scl_vals], axis=1, dims=2, loop=loop, tol=0.3),
                    "r": {"a": 0, "k": 0},
                    "o": {"a": 0, "k": 100},
                },
            ],
        }

        return {
            "ddd": 0,
            "ind": ind,
            "ty": 4,
            "nm": name,
            "parent": 1,
            "sr": 1,
            "ks": {
                "o": {"a": 0, "k": 100},
                "r": _lottie_prop(times, rot_vals, loop=loop, is_scalar=True, tol=0.15),
                "p": _lottie_prop(times, pos_vals, loop=loop, is_spatial=True, tol=0.25),
                "a": {"a": 0, "k": [0, 0, 0]},
                "s": _lottie_scale_1d(times, [v[0] for v in scl_vals], axis=0, dims=3, loop=loop, tol=0.3),
            },
            "ao": 0,
            "shapes": [sy_group],
            "ip": 0,
            "op": total_frames,
            "st": 0,
            "bm": 0,
        }

    # Build Body layer (head silhouette for animals, geometric body for orb/squircle/pill/drop/hex/cloud)
    if is_animal:
        head_spec = {
            "wolf": _WOLF_HEAD_SPEC,
            "fox": _FOX_HEAD_SPEC,
            "rabbit": _RABBIT_HEAD_SPEC,
            "goat": _GOAT_HEAD_SPEC,
        }[shape]
        body_path = _rounded_poly_to_lottie_path(head_spec[0], head_spec[1], animal_px_scale)
        body_shapes = [_make_static_fill_group("HeadGroup", body_path, base_rgb)]
    else:
        body_path = _bezier_shape_path(shape, 0.0, 0.0, 194.0)
        if style == "flat":
            body_shapes = [_make_static_fill_group("BodyGroup", body_path, base_rgb)]
        else:
            grad_stops = [
                0.0, round(hi_rgb[0], 4), round(hi_rgb[1], 4), round(hi_rgb[2], 4),
                0.52, round(base_rgb[0], 4), round(base_rgb[1], 4), round(base_rgb[2], 4),
                1.0, round(deep_rgb[0], 4), round(deep_rgb[1], 4), round(deep_rgb[2], 4),
            ]
            body_shapes = [
                {
                    "ty": "gr",
                    "nm": "BodyGroup",
                    "it": [
                        {"ty": "sh", "d": 1, "ks": {"a": 0, "k": body_path}, "nm": "Contour"},
                        {
                            "ty": "gf",
                            "t": 2,
                            "s": {"a": 0, "k": [-68, -82]},
                            "e": {"a": 0, "k": [168, 174]},
                            "g": {"p": 3, "k": {"a": 0, "k": grad_stops}},
                            "o": {"a": 0, "k": 100},
                            "r": 1,
                            "nm": "StudioGradient",
                        },
                        {
                            "ty": "st",
                            "c": {"a": 0, "k": [round(rim_rgb[0], 4), round(rim_rgb[1], 4), round(rim_rgb[2], 4), 1]},
                            "o": {"a": 0, "k": 38},
                            "w": {"a": 0, "k": 4},
                            "lc": 2,
                            "lj": 2,
                            "nm": "RimLight",
                        },
                        {
                            "ty": "tr",
                            "p": {"a": 0, "k": [0, 0]},
                            "a": {"a": 0, "k": [0, 0]},
                            "s": {"a": 0, "k": [100, 100]},
                            "r": {"a": 0, "k": 0},
                            "o": {"a": 0, "k": 100},
                        },
                    ],
                }
            ]

    body_layer = {
        "ddd": 0,
        "ind": 1,
        "ty": 4,
        "nm": "Body",
        "sr": 1,
        "ks": {
            "o": {"a": 0, "k": 100},
            "r": _lottie_prop(times, body_rot, loop=loop, is_scalar=True, tol=0.12),
            "p": _lottie_prop(times, body_pos, loop=loop, is_spatial=True, tol=0.25),
            "a": {"a": 0, "k": [0, 0, 0]},
            "s": _lottie_prop(times, body_scl, loop=loop, tol=0.2),
        },
        "ao": 0,
        "shapes": body_shapes,
        "ip": 0,
        "op": total_frames,
        "st": 0,
        "bm": 0,
    }

    layers: list[dict[str, object]] = [
        make_eye_layer(2, "EyeLeft", eye_l_pos, eye_l_scl, eye_l_rot),
        make_eye_layer(3, "EyeRight", eye_r_pos, eye_r_scl, eye_r_rot),
    ]
    next_ind = 4

    if is_animal:
        nose_spec = {
            "wolf": _WOLF_NOSE_SPEC,
            "fox": _FOX_NOSE_SPEC,
            "rabbit": _RABBIT_NOSE_SPEC,
            "goat": _GOAT_NOSE_SPEC,
        }[shape]
        nose_path = _rounded_poly_to_lottie_path(nose_spec[0], nose_spec[1], animal_px_scale)
        layers.append({
            "ddd": 0,
            "ind": next_ind,
            "ty": 4,
            "nm": "Nose",
            "parent": 1,
            "sr": 1,
            "ks": {
                "o": {"a": 0, "k": 100},
                "r": {"a": 0, "k": 0},
                "p": _lottie_prop(times, nose_pos, loop=loop, is_spatial=True, tol=0.2),
                "a": {"a": 0, "k": [0, 0, 0]},
                "s": {"a": 0, "k": [100, 100, 100]},
            },
            "ao": 0,
            "shapes": [_make_static_fill_group("NoseGroup", nose_path, black_rgb)],
            "ip": 0,
            "op": total_frames,
            "st": 0,
            "bm": 0,
        })
        next_ind += 1

        if shape == "fox":
            layers.append({
                "ddd": 0,
                "ind": next_ind,
                "ty": 4,
                "nm": "Cheeks",
                "parent": 1,
                "sr": 1,
                "ks": {
                    "o": {"a": 0, "k": 100},
                    "r": {"a": 0, "k": 0},
                    "p": _lottie_prop(times, cheek_pos, loop=loop, is_spatial=True, tol=0.2),
                    "a": {"a": 0, "k": [0, 0, 0]},
                    "s": {"a": 0, "k": [100, 100, 100]},
                },
                "ao": 0,
                "shapes": [
                    _make_static_fill_group("CheekL", _rounded_poly_to_lottie_path(*_FOX_CHEEK_L_SPEC, animal_px_scale), white_rgb),
                    _make_static_fill_group("CheekR", _rounded_poly_to_lottie_path(*_FOX_CHEEK_R_SPEC, animal_px_scale), white_rgb),
                    _make_static_fill_group("Chin", _rounded_poly_to_lottie_path(*_FOX_CHIN_SPEC, animal_px_scale), white_rgb),
                ],
                "ip": 0,
                "op": total_frames,
                "st": 0,
                "bm": 0,
            })
            next_ind += 1

        layers.append(body_layer)

        if shape == "goat":
            # Beard and arched horns sit directly behind the head silhouette
            beard_path = _rounded_poly_to_lottie_path(*_GOAT_BEARD_SPEC, animal_px_scale)
            horn_groups = [
                _make_static_fill_group(
                    "HornLeft" if sign < 0 else "HornRight",
                    _rounded_poly_to_lottie_path(hspec[0], hspec[1], animal_px_scale),
                    horn_rgb,
                )
                for sign, hspec in _GOAT_HORNS_SPEC
            ]
            layers.append({
                "ddd": 0,
                "ind": next_ind,
                "ty": 4,
                "nm": "HornsAndBeard",
                "parent": 1,
                "sr": 1,
                "ks": {
                    "o": {"a": 0, "k": 100},
                    "r": {"a": 0, "k": 0},
                    "p": {"a": 0, "k": [0, 0, 0]},
                    "a": {"a": 0, "k": [0, 0, 0]},
                    "s": {"a": 0, "k": [100, 100, 100]},
                },
                "ao": 0,
                "shapes": [_make_static_fill_group("Beard", beard_path, horn_rgb), *horn_groups],
                "ip": 0,
                "op": total_frames,
                "st": 0,
                "bm": 0,
            })
            next_ind += 1

        # Independent pivoting ears behind the head
        ears_spec = {
            "wolf": _WOLF_EARS_SPEC,
            "fox": _FOX_EARS_SPEC,
            "rabbit": _RABBIT_EARS_SPEC,
            "goat": _GOAT_EARS_SPEC,
        }[shape]
        inner_ear_rgb = white_rgb if shape == "fox" else black_rgb
        for sign, outer_spec, inner_spec, piv in ears_spec:
            ear_name = "EarLeft" if sign < 0 else "EarRight"
            rot_vals = ear_l_rot if sign < 0 else ear_r_rot
            outer_path = _rounded_poly_to_lottie_path(outer_spec[0], outer_spec[1], animal_px_scale, offset=piv)
            inner_path = _rounded_poly_to_lottie_path(inner_spec[0], inner_spec[1], animal_px_scale, offset=piv)
            # In Lottie shapes list, index 0 renders on top of index 1
            layers.append({
                "ddd": 0,
                "ind": next_ind,
                "ty": 4,
                "nm": ear_name,
                "parent": 1,
                "sr": 1,
                "ks": {
                    "o": {"a": 0, "k": 100},
                    "r": _lottie_prop(times, rot_vals, loop=loop, is_scalar=True, tol=0.15),
                    "p": {"a": 0, "k": [round(piv[0] * animal_px_scale, 2), round(piv[1] * animal_px_scale, 2), 0]},
                    "a": {"a": 0, "k": [0, 0, 0]},
                    "s": {"a": 0, "k": [100, 100, 100]},
                },
                "ao": 0,
                "shapes": [
                    _make_static_fill_group("InnerEar", inner_path, inner_ear_rgb),
                    _make_static_fill_group("OuterEar", outer_path, base_rgb),
                ],
                "ip": 0,
                "op": total_frames,
                "st": 0,
                "bm": 0,
            })
            next_ind += 1
    else:
        layers.append(body_layer)

    return {
        "v": "5.7.4",
        "fr": fps,
        "ip": 0,
        "op": total_frames,
        "w": w,
        "h": h,
        "nm": f"bot-avatar-{state}",
        "ddd": 0,
        "assets": [],
        "layers": layers,
    }


# ---------------------------------------------------------------------------
# Packing & Preview Helpers
# ---------------------------------------------------------------------------


def load_reference_index_html() -> str:
    ref = Path(__file__).resolve().parents[2] / "reference" / "bot-avatar" / "v1" / "index.html"
    if ref.exists():
        return ref.read_text(encoding="utf-8")
    return "<!doctype html><meta charset='utf-8'><title>Bot Avatar</title><p>Bot Avatar Pack</p>"


def encode_webp_frames(
    frames: list[Image.Image],
    out_path: Path,
    fps: int,
    loop: bool,
    max_bytes: int = 160 * 1024,
    prefer_lossless: bool = False,
) -> int:
    duration_ms = max(40, int(round(1000.0 / fps)))
    if prefer_lossless:
        frames[0].save(
            out_path,
            format="WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=[duration_ms] * len(frames),
            loop=0 if loop else 1,
            lossless=True,
            method=6,
            background=(0, 0, 0, 0),
        )
        if out_path.stat().st_size <= max_bytes:
            return 100
    chosen_q = 86
    for q in (86, 82, 78, 72, 66):
        frames[0].save(
            out_path,
            format="WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=[duration_ms] * len(frames),
            loop=0 if loop else 1,
            lossless=False,
            quality=q,
            method=6,
            background=(0, 0, 0, 0),
        )
        chosen_q = q
        if out_path.stat().st_size <= max_bytes:
            break
    return chosen_q


def pack_avatar_xdc(
    out_path: Path,
    name: str,
    rev: int,
    presentation: str,
    poster_path: Path,
    flat_path: Path,
    state_files: dict[str, tuple[Path, bool]],
) -> None:
    states_json: dict[str, dict[str, object]] = {}
    for st_name, (path, loop) in state_files.items():
        if path.stat().st_size > MAX_STATE_BYTES:
            raise ValueError(f"{path.name} exceeds {MAX_STATE_BYTES} bytes ({path.stat().st_size})")
        states_json[st_name] = {"file": path.name, "loop": loop}

    avatar_manifest = {
        "v": 1,
        "rev": rev,
        "poster": poster_path.name,
        "flat": flat_path.name,
        "presentation": presentation,
        "states": states_json,
    }
    native_manifest = {"schema": 1, "type": "bot-avatar", "version": 1}
    manifest_toml = f"name = {json.dumps(name)}\n"
    index_html = load_reference_index_html()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w") as zf:
        zf.writestr("manifest.toml", manifest_toml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("native.json", json.dumps(native_manifest, indent=2) + "\n", compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("avatar.json", json.dumps(avatar_manifest, indent=2) + "\n", compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("index.html", index_html, compress_type=zipfile.ZIP_DEFLATED)
        zf.write(poster_path, poster_path.name, compress_type=zipfile.ZIP_DEFLATED)
        zf.write(flat_path, flat_path.name, compress_type=zipfile.ZIP_DEFLATED)
        for _st_name, (path, _loop) in state_files.items():
            zf.write(path, path.name, compress_type=zipfile.ZIP_DEFLATED)

    comp = out_path.stat().st_size
    with zipfile.ZipFile(out_path, "r") as zf:
        uncomp = sum(info.file_size for info in zf.infolist())
    if comp > MAX_ARCHIVE_BYTES or uncomp > MAX_ARCHIVE_BYTES:
        raise ValueError(f"Archive exceeds 1 MiB cap (compressed={comp}, uncompressed={uncomp})")
    print(f"Packed {out_path} (compressed={comp / 1024:.1f} KB, uncompressed={uncomp / 1024:.1f} KB)")


def save_contact_sheet(
    shape: str,
    palette: Palette,
    eye_style: str,
    out_png: Path,
    cell: int = 160,
    style: str = "flat",
) -> None:
    """Render a Light + Dark mode contact sheet showing all 6 states at peak expression."""
    peak_t = {
        "idle": 0.72,
        "thinking": 0.25,
        "working": 0.25,
        "waiting_for_user": 0.50,
        "done": 0.44,
        "error": 0.30,
    }
    pad = 16
    cols = len(STATES)
    w = cols * cell + (cols + 1) * pad
    h = 2 * cell + 3 * pad + 28
    sheet = Image.new("RGBA", (w, h), (242, 244, 247, 255))
    draw = ImageDraw.Draw(sheet)

    # Bottom half dark background (#14171C)
    dark_y = cell + pad + pad // 2 + 14
    draw.rectangle([0, dark_y, w, h], fill=(20, 23, 28, 255))

    for col, (st_name, _loop, _fps) in enumerate(STATES):
        pose = evaluate_pose(st_name, peak_t[st_name])
        frame = render_frame_rgba(cell, shape, palette, eye_style, pose, supersample=2, style=style)
        x0 = pad + col * (cell + pad)
        y_light = pad + 18
        y_dark = dark_y + pad // 2 + 6
        sheet.alpha_composite(frame, (x0, y_light))
        sheet.alpha_composite(frame, (x0, y_dark))
        draw.text((x0 + 8, 6), st_name, fill=(40, 46, 56, 255))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png, "PNG", optimize=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Grok-Bot-style animated or static bot avatars")
    parser.add_argument("--preset", choices=sorted(PRESETS.keys()), default="grok-blue", help="Built-in color palette")
    parser.add_argument("--color", help="Custom hex color (overrides --preset base color, e.g. '#10B981')")
    parser.add_argument("--flat-bg", help="Custom hex background color for flat.png selfavatar")
    parser.add_argument("--eye-color", default="#FFFFFF", help="Eye hex color (default #FFFFFF)")
    parser.add_argument("--shape", choices=SHAPES, default="orb", help="Companion silhouette shape")
    parser.add_argument("--eyes", choices=EYE_STYLES, default="capsule", help="Capsule eye proportions")
    parser.add_argument("--style", choices=["flat", "shaded"], default="flat", help="Surface finish: flat solid (default) or 2.5D/3D shaded")
    parser.add_argument("--mode", choices=["lottie", "webp", "static"], default="lottie", help="Output mode (default: 60 fps vector lottie)")
    parser.add_argument("--presentation", choices=["floating", "circle"], default="floating")
    parser.add_argument("--size", type=int, default=160, help="Animated WebP pixel size (default 160, max 512)")
    parser.add_argument("--frames", type=int, default=24, help="WebP frames per state (default 24, max 32)")
    parser.add_argument("--name", default="Bot Avatar", help="Display name in manifest.toml (keep 'Bot Avatar' for silent push)")
    parser.add_argument("--rev", type=int, default=1, help="Monotonically increasing revision integer (>= 1)")
    parser.add_argument("--out", type=Path, required=True, help="Output .avatar.xdc path (or directory for --mode static)")
    parser.add_argument("--contact-sheet", type=Path, help="Optional PNG path for Light/Dark state audit sheet")
    args = parser.parse_args()

    if args.rev < 1:
        parser.error("--rev must be >= 1")
    if args.size < 32 or args.size > 512:
        parser.error("--size must be between 32 and 512")
    if args.frames < 4 or args.frames > 32:
        parser.error("--frames must be between 4 and 32")
    if args.mode == "webp":
        # Digues rejects WebP avatars exceeding 16 MiB total decoded RGBA RAM (including 180px poster).
        decoded_bytes = len(STATES) * args.frames * args.size * args.size * 4 + 180 * 180 * 4
        if decoded_bytes > 16 * 1024 * 1024:
            parser.error(
                f"Decoded WebP RAM ({decoded_bytes / (1024 * 1024):.2f} MiB) exceeds Digues's 16 MiB limit; "
                "use e.g. --size 144 --frames 32 or --size 160 --frames 24"
            )

    preset = PRESETS[args.preset]
    base_hex = args.color if args.color else preset.base_hex
    flat_bg = args.flat_bg if args.flat_bg else (derive_flat_bg(args.color) if args.color else preset.flat_bg_hex)
    palette = Palette(name=preset.name, base_hex=base_hex, flat_bg_hex=flat_bg, eye_hex=args.eye_color)

    neutral = Pose()

    if args.mode == "static":
        args.out.mkdir(parents=True, exist_ok=True)
        poster = render_frame_rgba(512, args.shape, palette, args.eyes, neutral, supersample=2, flat_bg_hex=None, style=args.style)
        flat = render_frame_rgba(512, args.shape, palette, args.eyes, neutral, supersample=2, flat_bg_hex=palette.flat_bg_hex, style=args.style)
        poster.save(args.out / "poster.png", "PNG", optimize=True)
        flat.save(args.out / "flat.png", "PNG", optimize=True)
        print(f"Wrote {args.out / 'poster.png'} and {args.out / 'flat.png'}")
        if args.contact_sheet:
            save_contact_sheet(args.shape, palette, args.eyes, args.contact_sheet, style=args.style)
        return 0

    with tempfile.TemporaryDirectory(prefix="gen-bot-avatar-") as td:
        tmp = Path(td)
        poster_path = tmp / "poster.png"
        flat_path = tmp / "flat.png"
        poster = render_frame_rgba(512, args.shape, palette, args.eyes, neutral, supersample=2, flat_bg_hex=None, style=args.style)
        flat = render_frame_rgba(512, args.shape, palette, args.eyes, neutral, supersample=2, flat_bg_hex=palette.flat_bg_hex, style=args.style)
        poster.save(poster_path, "PNG", optimize=True)
        flat.save(flat_path, "PNG", optimize=True)

        state_files: dict[str, tuple[Path, bool]] = {}

        if args.mode == "webp":
            for st_name, loop, fps in STATES:
                frames: list[Image.Image] = []
                # Looping states use t = idx / frames so frame N-1 leads smoothly into frame 0 with no duplicate neutral pause.
                # One-shot states use t = idx / (frames - 1) so the final resting frame lands on exact neutral.
                denom = args.frames if loop else max(args.frames - 1, 1)
                for idx in range(args.frames):
                    t = idx / denom
                    pose = evaluate_pose(st_name, t)
                    frames.append(render_frame_rgba(args.size, args.shape, palette, args.eyes, pose, supersample=2, style=args.style))
                out_webp = tmp / f"{st_name}.webp"
                q = encode_webp_frames(frames, out_webp, fps=fps, loop=loop, prefer_lossless=(args.style == "flat"))
                print(f"  {st_name}.webp: {out_webp.stat().st_size / 1024:.1f} KB (q={q}, {args.frames}f @ {fps}fps)")
                state_files[st_name] = (out_webp, loop)

        elif args.mode == "lottie":
            for st_name, loop, _fps in STATES:
                lottie_obj = build_lottie_state_json(st_name, args.shape, palette, args.eyes, style=args.style, loop=loop)
                raw = json.dumps(lottie_obj, separators=(",", ":")).encode("utf-8")
                out_tgs = tmp / f"{st_name}.tgs"
                out_tgs.write_bytes(gzip.compress(raw, compresslevel=9))
                print(f"  {st_name}.tgs: {out_tgs.stat().st_size / 1024:.1f} KB (raw {len(raw) / 1024:.1f} KB)")
                state_files[st_name] = (out_tgs, loop)

        pack_avatar_xdc(
            out_path=args.out,
            name=args.name,
            rev=args.rev,
            presentation=args.presentation,
            poster_path=poster_path,
            flat_path=flat_path,
            state_files=state_files,
        )

    if args.contact_sheet:
        save_contact_sheet(args.shape, palette, args.eyes, args.contact_sheet, style=args.style)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
