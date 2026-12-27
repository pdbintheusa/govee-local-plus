"""What each Govee model can do. Adding a light means adding a profile here.

1. Run tools/probe.py with the light in view.
2. Run tools/fetch_scenes.py <SKU> to get its scenes, if scenes worked.
3. Add a Profile with the numbers from the probe report.

A model that isn't listed gets on/off, brightness, colour and white.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    """Layout and confirmed features of a model."""

    name: str
    scenes: str | None = None  # file in scenes/, without .json
    live: bool = False  # razer streaming
    pictures: bool = False  # stored pattern, one colour per beam
    beams_per_pod: int = 1  # separately coloured lights in one housing
    pods_per_segment: int = 0  # 0: no segments
    default_pods: int = 1

    @property
    def has_layout(self) -> bool:
        """Whether the number of pods matters."""
        return bool(self.live or self.pictures or self.pods_per_segment)

    @property
    def max_pods(self) -> int:
        """One frame carries at most 255 colours."""
        return 255 // self.beams_per_pod

    def segments(self, pods: int) -> int:
        """Number of segments on a run."""
        return -(-pods // self.pods_per_segment) if self.pods_per_segment else 0


BASIC = Profile("Light")

# Measured on an H707C. The H707A and H707B are the same lights in shorter kits.
PRISM = Profile(
    "Permanent Outdoor Lights Prism",
    scenes="H707C",
    live=True,
    pictures=True,
    beams_per_pod=3,
    pods_per_segment=3,
    default_pods=72,
)

PROFILES: dict[str, Profile] = {"H707A": PRISM, "H707B": PRISM, "H707C": PRISM}


def profile_for(sku: str | None) -> Profile:
    """Return the model's profile, or basic control."""
    return PROFILES.get(str(sku or "").upper(), BASIC)
