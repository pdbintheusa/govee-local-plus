"""UDP transport and one object per controller. No Home Assistant imports."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
import contextlib
import logging
import time

from . import effects, protocol
from .protocol import RGB

_LOGGER = logging.getLogger(__name__)

MULTICAST = "239.255.255.250"
SCAN_PORT, REPLY_PORT, COMMAND_PORT = 4001, 4002, 4003
STREAM_FPS = 15
CONFIRM_SECONDS = 4


class Hub(asyncio.DatagramProtocol):
    """The one socket Govee devices reply to (they always answer to UDP 4002)."""

    def __init__(self) -> None:
        """Start closed."""
        self.can_listen = False
        self.users = 0
        self._closed = asyncio.Event()
        self._transport: asyncio.DatagramTransport | None = None
        self._devices: dict[str, GoveeDevice] = {}
        self._found: dict[str, dict] = {}
        self._scan_lock = asyncio.Lock()

    @property
    def is_open(self) -> bool:
        """Whether there is a socket."""
        return self._transport is not None

    async def open(self) -> None:
        """Bind the reply port, or fall back to sending only if it is taken."""
        self._closed.clear()
        self.can_listen = False
        loop = asyncio.get_running_loop()
        try:
            await loop.create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", REPLY_PORT))
            self.can_listen = True
        except OSError as err:
            _LOGGER.warning(
                "UDP port %s is in use (%s), probably by the built-in 'Govee lights local' "
                "integration or govee2mqtt. Commands will be sent, but state can't be read",
                REPLY_PORT,
                err,
            )
            await loop.create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", 0))

    async def close(self) -> None:
        """Close the socket and wait until the port is free again."""
        if self._transport:
            self._transport.close()
            await self._closed.wait()
            self._transport = None

    def connection_lost(self, exc: Exception | None) -> None:
        """Note that the port is free."""
        self._closed.set()

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:
        """Keep the transport."""
        self._transport = transport

    def error_received(self, exc: Exception) -> None:
        """Ignore ICMP errors; the device is then simply unavailable."""
        _LOGGER.debug("UDP error: %s", exc)

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        """Route a reply to its device."""
        if not (parsed := protocol.parse(data)):
            return
        cmd, body = parsed
        if cmd == "scan":
            self._found[addr[0]] = body
            self._follow(str(body.get("device", "")).upper(), addr[0])
        elif cmd == "devStatus" and (device := self._devices.get(addr[0])):
            device.handle_status(body)

    def send(self, host: str, datagram: bytes, port: int | None = None) -> None:
        """Send one datagram."""
        if self._transport and not self._transport.is_closing():
            self._transport.sendto(datagram, (host, port or COMMAND_PORT))

    async def scan(self, host: str | None = None, timeout: float = 6) -> dict[str, dict]:
        """Find devices by multicast, or ask one address. Returns {ip: details}.

        Controllers miss many requests, so keep asking. Every reply also
        moves a known light to the address it now answers from.
        """
        async with self._scan_lock:
            self._found = {}
            request = protocol.message("scan", {"account_topic": "reserve"})
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                self.send(host or MULTICAST, request, SCAN_PORT)
                await asyncio.sleep(0.4)
                if host and host in self._found:
                    break
            return dict(self._found)

    def _follow(self, device_id: str, host: str) -> None:
        """A light answered a scan: if it is one of ours at a new address, move it."""
        if not device_id:
            return
        for device in list(self._devices.values()):
            if device.device_id == device_id and device.host != host:
                _LOGGER.info("%s (%s) is now at %s", device_id, device.host, host)
                self._devices.pop(device.host, None)
                device.host = host
                self._devices[host] = device
                if device.on_moved:
                    device.on_moved(host)

    def add(self, device: GoveeDevice) -> None:
        """Start routing replies to a device."""
        self._devices[device.host] = device

    def remove(self, device: GoveeDevice) -> None:
        """Stop routing replies to a device."""
        self._devices.pop(device.host, None)


class GoveeDevice:
    """One controller."""

    def __init__(
        self, hub: Hub, host: str, lights: int, segments: int, device_id: str = ""
    ) -> None:
        """Set up; no I/O. device_id is Govee's fixed ID, used to find the light if its IP changes."""
        self.hub, self.host = hub, host
        self.device_id = device_id.upper()
        self.on_moved: Callable[[str], None] | None = None
        self.lights, self.segments = lights, segments
        self.on = False
        self.brightness = 100
        self.rgb: RGB = (255, 255, 255)
        self.kelvin = 0
        self.effect: str | None = None
        self.last_seen: float | None = None
        self.speed = 1.0
        self.palette: list[RGB] | None = None  # None: each effect's own colors
        self.listeners: set[Callable[[], None]] = set()
        # Told when the whole run changes: ("off" | "solid" | "unknown", segments or None for all)
        self.run_listeners: set[Callable[[str, Sequence[int] | None], None]] = set()
        self._status = asyncio.Event()
        self._lock = asyncio.Lock()
        self._stream: asyncio.Task | None = None
        self._stream_lock = asyncio.Lock()
        self.play_lock = asyncio.Lock()

    def notify(self) -> None:
        """Tell the entities that something changed."""
        for listener in list(self.listeners):
            listener()

    def run_changed(self, how: str, segments: Sequence[int] | None = None) -> None:
        """Tell the segment entities what happened to the lights under them."""
        for listener in list(self.run_listeners):
            listener(how, segments)

    @property
    def available(self) -> bool:
        """Heard from recently, or unknown because we can't listen."""
        if not self.hub.can_listen:
            return True
        return self.last_seen is not None and time.monotonic() - self.last_seen < 90

    # --- state -------------------------------------------------------------

    def handle_status(self, body: dict) -> None:
        """Take in a devStatus reply."""
        color = body.get("color") or {}
        was_on, known = self.on, self.last_seen is not None
        self.on = bool(body.get("onOff", self.on))
        self.brightness = int(body.get("brightness", self.brightness))
        # During a stream the reported color is not meaningful.
        if not self._stream:
            self.rgb = tuple(int(color.get(k, 0)) for k in "rgb")
            self.kelvin = int(body.get("colorTemInKelvin") or 0)
        self.last_seen = time.monotonic()
        self._status.set()
        if known and self.on != was_on:
            # Switched by us, the app or a schedule. Back on, it shows whatever it had.
            self.run_changed("unknown" if self.on else "off")
        self.notify()

    async def refresh(self, attempts: int = 8, wait: float = 0.4) -> bool:
        """Ask for the state until it answers."""
        if not self.hub.can_listen:
            return False
        for _ in range(attempts):
            self._status.clear()
            self.hub.send(self.host, protocol.message("devStatus", {}))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._status.wait(), wait)
                return True
        return False

    # --- documented commands: sent until the device reports the new state ---

    async def _confirmed(self, cmd: str, data: dict, done: Callable[[], bool]) -> None:
        """Repeat until confirmed: these controllers can miss most packets."""
        datagram = protocol.message(cmd, data)
        if not self.hub.can_listen:
            for _ in range(4):
                self.hub.send(self.host, datagram)
                await asyncio.sleep(0.1)
            return
        end = time.monotonic() + CONFIRM_SECONDS
        while time.monotonic() < end:
            self.hub.send(self.host, datagram)
            await asyncio.sleep(0.05)
            if await self.refresh(attempts=2, wait=0.15) and done():
                return
        _LOGGER.debug("%s: no confirmation of %s %s", self.host, cmd, data)

    async def turn(self, on: bool) -> None:
        """Switch on or off."""
        if not on:
            await self.stop_stream()
        async with self._lock:
            await self._confirmed("turn", {"value": int(on)}, lambda: self.on == on)
            if not self.hub.can_listen:
                self.on = on
        if not on:
            self.run_changed("off")

    async def set_brightness(self, percent: int) -> None:
        """Set overall brightness, 1-100."""
        percent = max(1, min(100, percent))
        async with self._lock:
            await self._confirmed(
                "brightness", {"value": percent}, lambda: self.brightness == percent
            )
            if not self.hub.can_listen:
                self.brightness = percent

    async def set_color(self, rgb: RGB) -> None:
        """One color everywhere."""
        await self._color(tuple(rgb), 0)

    async def set_white(self, kelvin: int) -> None:
        """One white everywhere."""
        await self._color((0, 0, 0), max(2000, min(9000, kelvin)))

    async def _color(self, rgb: RGB, kelvin: int) -> None:
        await self.stop_stream()
        self.effect = None
        data = {"color": dict(zip("rgb", rgb, strict=True)), "colorTemInKelvin": kelvin}

        def done() -> bool:
            return self.kelvin == kelvin if kelvin else not self.kelvin and self.rgb == rgb

        async with self._lock:
            await self._confirmed("colorwc", data, done)
            if not self.hub.can_listen:
                self.rgb, self.kelvin = rgb, kelvin
        self.run_changed("solid")

    # --- undocumented commands: the device gives no confirmation ------------

    async def send_frames(
        self, frames: Sequence[bytes], segments: Sequence[int] | None = None, tell: bool = True
    ) -> None:
        """Send ptReal frames three times, because single packets are often missed.

        segments: the ones these frames change (None: the whole run). tell=False when
        the segment entity sending them keeps track itself.
        """
        await self.stop_stream()
        if not self.on:
            await self.turn(True)
        datagram = protocol.pt_real(frames)
        async with self._lock:
            for _ in range(3):
                self.hub.send(self.host, datagram)
                await asyncio.sleep(0.15)
        if tell:
            self.run_changed("unknown", segments)

    async def play_scene(self, name: str, code: int, param: str) -> None:
        """Play one of Govee's scenes."""
        await self.send_frames(protocol.scene(code, param))
        self.effect = name

    async def show_picture(self, colors: Sequence[RGB], speed: int = 0) -> None:
        """Store one color per light in the controller."""
        await self.send_frames(protocol.picture(colors, speed))
        self.effect = None

    # --- live streaming ------------------------------------------------------

    async def play_live(
        self, name: str, colors: Sequence[RGB] | None = None, speed: float | None = None
    ) -> None:
        """Render an effect here and stream it."""
        if speed is not None:
            self.speed = speed
        await self._start_stream(lambda t: effects.render(name, t, self.lights, colors))
        self.effect = name

    async def stream_still(self, colors: Sequence[RGB]) -> None:
        """Hold one fixed frame by streaming it."""
        still = list(colors)
        await self._start_stream(lambda t: still)
        self.effect = None

    async def _start_stream(self, draw: Callable[[float], Sequence[RGB]]) -> None:
        async with self._stream_lock:
            await self.stop_stream()
            if not self.on:
                await self.turn(True)
            self._stream = asyncio.create_task(self._run_stream(draw))
        self.run_changed("unknown")

    async def _run_stream(self, draw: Callable[[float], Sequence[RGB]]) -> None:
        try:
            # Only at the start: repeating this mid-stream makes the lights flash.
            for _ in range(3):
                self.hub.send(self.host, protocol.razer(protocol.RAZER_ON))
                await asyncio.sleep(0.05)
            position, before = 0.0, time.monotonic()
            while True:
                now = time.monotonic()
                position += (now - before) * self.speed
                before = now
                frame = protocol.stream_frame(draw(position))
                self.hub.send(self.host, protocol.razer(frame))
                await asyncio.sleep(1 / STREAM_FPS)
        except Exception:
            _LOGGER.exception("%s: live effect stopped", self.host)
            raise

    async def stop_stream(self) -> None:
        """Stop a live effect and hand control back to the controller."""
        task, self._stream = self._stream, None
        if not task:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        self.effect = None
        # A lost "stop" leaves the last frame showing, so repeat it.
        for _ in range(5):
            self.hub.send(self.host, protocol.razer(protocol.RAZER_OFF))
            await asyncio.sleep(0.04)
