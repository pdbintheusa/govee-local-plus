"""Packet encoders for Govee's LAN protocol. No I/O and no Home Assistant imports.

Documented by Govee: turn, brightness, colorwc, devStatus, scan.
Undocumented, worked out by the community on sibling models: ptReal (scenes,
segments, pictures) and razer (live pixel streaming). See README for credits.
"""

from __future__ import annotations

import base64
from collections.abc import Iterable, Sequence
import json
import re

RGB = tuple[int, int, int]

MAX_SEGMENTS = 56  # seven-byte mask
MAX_LIGHTS = 255
MAX_DATAGRAM = 1400  # stay inside one Ethernet frame

RAZER_ON = bytes.fromhex("bb0001b1010a")
RAZER_OFF = bytes.fromhex("bb0001b1000b")


def message(cmd: str, data: dict) -> bytes:
    """Wrap a command in Govee's JSON envelope."""
    return json.dumps({"msg": {"cmd": cmd, "data": data}}, separators=(",", ":")).encode()


def parse(datagram: bytes) -> tuple[str, dict] | None:
    """Return (cmd, data), or None if this isn't a Govee message."""
    try:
        msg = json.loads(datagram)["msg"]
        cmd, data = msg["cmd"], msg["data"]
    except (ValueError, KeyError, TypeError):
        return None
    return (cmd, data) if isinstance(cmd, str) and isinstance(data, dict) else None


def _xor(data: bytes) -> int:
    result = 0
    for byte in data:
        result ^= byte
    return result


def frame(body: bytes) -> bytes:
    """Pad to 19 bytes and add the XOR checksum."""
    if len(body) > 19:
        raise ValueError("frame body is longer than 19 bytes")
    body = body.ljust(19, b"\0")
    return body + bytes([_xor(body)])


def pt_real(frames: Iterable[bytes]) -> bytes:
    """Wrap 20-byte frames in a ptReal message."""
    return message("ptReal", {"command": [base64.b64encode(f).decode() for f in frames]})


def razer(packet: bytes) -> bytes:
    """Wrap a streaming packet in a razer message."""
    return message("razer", {"pt": base64.b64encode(packet).decode()})


def multi_frame(kind: int, body: bytes) -> list[bytes]:
    """Split a long body into a3 frames: a3 00 01 <count> <kind> ..., a3 01 ..., a3 ff ..."""
    payload = b"\x01\x00" + bytes([kind]) + body
    chunks = [payload[i : i + 17] for i in range(0, len(payload), 17)]
    if len(chunks) > 255:
        raise ValueError("too much data for one command")
    chunks[0] = bytes([1, len(chunks)]) + chunks[0][2:]
    last = len(chunks) - 1
    # The last frame is always numbered 0xff, even when it is the only one.
    return [frame(bytes([0xA3, 0xFF if i == last else i]) + c) for i, c in enumerate(chunks)]


def scene(code: int, param_b64: str) -> list[bytes]:
    """Frames that play an entry of Govee's scene library."""
    frames = multi_frame(2, base64.b64decode(param_b64)) if param_b64 else []
    return [*frames, frame(b"\x33\x05\x04" + code.to_bytes(2, "little"))]


# A scene is a stack of layers: <count> then, per layer, <length> and
#   5 bytes of settings, <n>, n blocks of 6 bytes (brightness), 3 bytes of settings,
#   <colour count>, <RGB...>, 7 bytes of movement settings.
# Worked out from Govee's H707C library, where all 106 scenes with parameters fit exactly.
_AFTER_COLORS = 7
_MAX_LAYER_COLORS = 8  # the most any of Govee's own layers has


def colors_at(layer: bytes) -> int:
    """Position of a layer's colour count."""
    return 9 + 6 * layer[5]


def scene_layers(param: bytes) -> list[bytes]:
    """Split scene parameters into layers, or raise ValueError if they don't fit."""
    layers, at = [], 1
    for _ in range(param[0] if param else 0):
        size = param[at] if at < len(param) else 0
        layer = param[at + 1 : at + 1 + size]
        if (
            len(layer) != size
            or size < 6
            or size <= (at_color := colors_at(layer))
            or size != at_color + 1 + 3 * layer[at_color] + _AFTER_COLORS
        ):
            raise ValueError("unknown scene layout")
        layers.append(layer)
        at += 1 + size
    if not layers or at != len(param):
        raise ValueError("unknown scene layout")
    return layers


def recolor_scene(param_b64: str, palette: Sequence[RGB]) -> str:
    """Put a palette on a scene and keep its motion.

    One-colour layers take the next palette colour, others take the whole palette.
    All-black layers stay black, since they are there to be dark.
    """
    colors = [tuple(c) for c in palette[:_MAX_LAYER_COLORS]]
    if not colors:
        raise ValueError("the palette is empty")
    out, turn = bytearray(), 0
    layers = scene_layers(base64.b64decode(param_b64))
    for layer in layers:
        start = colors_at(layer)
        count = layer[start]
        old = layer[start + 1 : start + 1 + 3 * count]
        if not any(old):
            new = old
        elif count == 1:
            new = bytes(colors[turn % len(colors)])
            turn += 1
        else:
            new = b"".join(bytes(c) for c in colors)
        body = layer[:start] + bytes([len(new) // 3]) + new + layer[-_AFTER_COLORS:]
        out += bytes([len(body)]) + body
    return base64.b64encode(bytes([len(layers)]) + out).decode()


def _mask(segments: Iterable[int]) -> bytes:
    """Zero-based segments to a little-endian bitmask."""
    mask = 0
    for seg in segments:
        if not 0 <= seg < MAX_SEGMENTS:
            raise ValueError(f"segment {seg + 1} is out of range 1-{MAX_SEGMENTS}")
        mask |= 1 << seg
    if not mask:
        raise ValueError("no segments given")
    return mask.to_bytes(7, "little")


def segment_rgb(segments: Iterable[int], rgb: Sequence[int]) -> bytes:
    """Set the colour of some segments."""
    return frame(b"\x33\x05\x15\x01" + bytes(rgb) + bytes(5) + _mask(segments))


def segment_white(segments: Iterable[int], kelvin: int) -> bytes:
    """Set some segments to true white (the RGB field must stay zero)."""
    kelvin = max(2000, min(9000, int(kelvin)))
    t = (max(2200, min(6500, kelvin)) - 2200) / 4300
    warm, cool = (0xFF, 0x98, 0x29), (0xFF, 0xF9, 0xFB)
    point = bytes(round(w + (c - w) * t) for w, c in zip(warm, cool, strict=True))
    return frame(
        b"\x33\x05\x15\x01\0\0\0" + kelvin.to_bytes(2, "big") + point + _mask(segments)
    )


def segment_brightness(segments: Iterable[int], percent: int) -> bytes:
    """Set the brightness of some segments."""
    return frame(b"\x33\x05\x15\x02" + bytes([max(0, min(100, int(percent)))]) + _mask(segments))


def picture(colors: Sequence[RGB], speed: int = 0, brightness: int = 100) -> list[bytes]:
    """One colour per light, stored by the controller. speed > 0 makes it travel."""
    if not 1 <= len(colors) <= MAX_LIGHTS:
        raise ValueError(f"a picture needs 1-{MAX_LIGHTS} lights")
    groups: dict[RGB, list[int]] = {}
    for index, color in enumerate(colors):
        groups.setdefault(tuple(color), []).append(index)
    # Every light is listed, over a near-black background, as tested on the H706B.
    body = bytes([9, max(0, min(100, speed)), max(1, min(100, brightness)), 1, 1, 1, len(groups)])
    for color, lights in groups.items():
        body += bytes([len(lights), *color, *lights])
    frames = [*multi_frame(3, body), frame(b"\x33\x05\x0a\x52\x00\x03")]
    if len(pt_real(frames)) > MAX_DATAGRAM:
        raise ValueError("too many different colours for a stored picture; use method: stream")
    return frames


def stream_frame(colors: Sequence[RGB]) -> bytes:
    """One live frame. The controller spreads N colours evenly over the whole run."""
    if not 1 <= len(colors) <= MAX_LIGHTS:
        raise ValueError(f"a stream frame needs 1-{MAX_LIGHTS} colours")
    payload = bytes([0, len(colors)]) + b"".join(bytes(c) for c in colors)
    packet = b"\xbb" + len(payload).to_bytes(2, "big") + b"\xb0" + payload
    return packet + bytes([_xor(packet)])


def parse_ranges(text: str, count: int) -> list[int]:
    """'1-3,7' to zero-based [0, 1, 2, 6]; 'all' to everything."""
    if str(text).strip().lower() == "all":
        return list(range(count))
    found: set[int] = set()
    for part in str(text).split(","):
        match = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not match:
            raise ValueError(f"'{part.strip()}' is not a number or range")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= count:
            raise ValueError(f"'{part.strip()}' is outside 1-{count}")
        found.update(range(first - 1, last))
    return sorted(found)


def parse_pixels(text: str, count: int) -> list[RGB]:
    """'1-3:ff0000 5,7:00ff00' to one colour per light; unlisted lights are off."""
    colors: list[RGB] = [(0, 0, 0)] * count
    for item in str(text).split():
        lights, sep, value = item.partition(":")
        if not sep or not re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
            raise ValueError(f"'{item}' should look like 1-3:ff0000")
        r, g, b = bytes.fromhex(value.lstrip("#"))
        for i in parse_ranges(lights, count):
            colors[i] = (r, g, b)
    return colors


def pattern(colors: Sequence[RGB], width: int, count: int) -> list[RGB]:
    """Repeat colours along the run, each `width` lights wide."""
    if not colors:
        raise ValueError("a pattern needs at least one colour")
    return [tuple(colors[(i // max(1, width)) % len(colors)]) for i in range(count)]
