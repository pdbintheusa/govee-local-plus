"""Colour palettes that can be layered onto any scene or live effect."""

from __future__ import annotations

ORIGINAL = "Original"

PALETTES: dict[str, list[tuple[int, int, int]]] = {
    "Christmas": [(255, 0, 0), (0, 255, 0)],
    "Candy cane": [(255, 0, 0), (255, 255, 255)],
    "Icy": [(0, 80, 255), (120, 200, 255), (255, 255, 255)],
    "Halloween": [(255, 80, 0), (120, 0, 255), (0, 255, 40)],
    "Autumn": [(255, 60, 0), (255, 140, 0), (160, 20, 0)],
    "Patriotic": [(255, 0, 0), (255, 255, 255), (0, 0, 255)],
    "Warm glow": [(255, 147, 41), (255, 100, 10)],
    "Sunset": [(255, 60, 0), (255, 0, 90), (110, 0, 200)],
    "Ocean": [(0, 40, 255), (0, 180, 200), (0, 255, 140)],
    "Pastel": [(255, 120, 160), (140, 160, 255), (140, 255, 190)],
}
