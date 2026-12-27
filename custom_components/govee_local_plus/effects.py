"""Live effects, rendered here and streamed to the controller. Pure functions of time."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import colorsys
import math
import random

RGB = tuple[int, int, int]
Frame = list[RGB]
BLACK: RGB = (0, 0, 0)


def _scale(c: RGB, k: float) -> RGB:
    k = max(0.0, min(1.0, k))
    return (round(c[0] * k), round(c[1] * k), round(c[2] * k))


def _mix(a: RGB, b: RGB, t: float) -> RGB:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b, strict=True))


def _noise(*key: int) -> float:
    """Repeatable random number in 0-1."""
    return random.Random(hash(key)).random()


def _chase(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """One pod (three beams) per colour, marching along."""
    step = int(t * 6)
    return [colors[((i - step) // 3) % len(colors)] for i in range(n)]


def _comet(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """One comet per colour, with a fading tail."""
    out = [BLACK] * n
    tail = max(4, n // 8)
    for k, color in enumerate(colors):
        head = t * 18 + k * n / len(colors)
        for i in range(n):
            behind = (head - i) % n
            if behind < tail:
                level = _scale(color, (1 - behind / tail) ** 2)
                out[i] = tuple(max(a, b) for a, b in zip(out[i], level, strict=True))
    return out


def _twinkle(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """Every light fades in and out on its own clock, in a new colour each time."""
    out = []
    for i in range(n):
        local = t * (0.25 + 0.35 * _noise(i, 1)) + _noise(i, 2)
        cycle = int(local)
        color = colors[int(_noise(i, cycle, 3) * len(colors))]
        out.append(_scale(color, 0.06 + 0.94 * math.sin((local - cycle) * math.pi) ** 4))
    return out


def _flow(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """The palette as one smooth gradient, drifting."""
    out = []
    for i in range(n):
        pos = ((i / n - t * 0.08) % 1.0) * len(colors)
        k = int(pos) % len(colors)
        out.append(_mix(colors[k], colors[(k + 1) % len(colors)], pos - int(pos)))
    return out


def _rainbow(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """Full colour wheel, drifting. Ignores the palette."""
    out = []
    for i in range(n):
        rgb = colorsys.hsv_to_rgb((i / n - t * 0.08) % 1.0, 1, 1)
        out.append(tuple(round(c * 255) for c in rgb))
    return out


def _breathe(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """The whole run swells and fades, one colour per breath."""
    phase = t * 0.25
    level = 0.05 + 0.95 * math.sin((phase % 1.0) * math.pi) ** 2
    return [_scale(colors[int(phase) % len(colors)], level)] * n


def _fire(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """Uneven flicker between palette colours."""
    out = []
    for i in range(n):
        local = t * 7 + _noise(i, 4)
        k = int(local)
        heat = _noise(i, k) + (_noise(i, k + 1) - _noise(i, k)) * (local - k)
        pos = heat * (len(colors) - 1)
        j = min(int(pos), max(0, len(colors) - 2))
        color = _mix(colors[j], colors[min(j + 1, len(colors) - 1)], pos - j)
        out.append(_scale(color, 0.35 + 0.65 * heat))
    return out


def _snow(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """First colour as a dim base, with quick sparkles of the others."""
    base, sparks = _scale(colors[0], 0.25), colors[1:] or colors
    out = [base] * n
    tick = t * 5
    for age in range(4):
        slot = int(tick) - age
        fade = 1 - (tick - slot) / 4
        for k in range(max(1, n // 24)):
            i = int(_noise(slot, k, 5) * n)
            out[i] = _mix(base, sparks[int(_noise(slot, k, 6) * len(sparks))], max(0.0, fade))
    return out


def _wipe(t: float, n: int, colors: Sequence[RGB]) -> Frame:
    """Each colour paints over the previous one."""
    phase = t * 0.35
    k, edge = int(phase), (phase % 1.0) * n
    return [colors[(k + 1 if i < edge else k) % len(colors)] for i in range(n)]


_XMAS = [(255, 0, 0), (0, 255, 0)]
_WARM = [(255, 147, 41)]

# name: (renderer, default palette)
EFFECTS: dict[str, tuple[Callable[[float, int, Sequence[RGB]], Frame], list[RGB]]] = {
    "Chase": (_chase, _XMAS),
    "Comet": (_comet, [(255, 0, 0), (255, 255, 255), (0, 0, 255)]),
    "Twinkle": (_twinkle, _WARM),
    "Color flow": (_flow, [(255, 0, 80), (80, 0, 255), (0, 160, 255)]),
    "Rainbow flow": (_rainbow, [(255, 255, 255)]),
    "Breathe": (_breathe, _WARM),
    "Fire": (_fire, [(160, 10, 0), (255, 60, 0), (255, 150, 20)]),
    "Snow sparkle": (_snow, [(20, 60, 255), (255, 255, 255)]),
    "Color wipe": (_wipe, [(255, 0, 0), (255, 255, 255), (0, 255, 0)]),
}


def render(name: str, t: float, count: int, colors: Sequence[RGB] | None = None) -> Frame:
    """One frame of an effect at time t (seconds, already multiplied by speed)."""
    func, default = EFFECTS[name]
    return func(t, count, [tuple(c) for c in colors] if colors else default)
