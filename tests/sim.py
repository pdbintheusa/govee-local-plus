import sys, types, importlib.util, asyncio, json, py_compile, glob
D = sys.argv[1]
for f in glob.glob(D + "/*.py"): py_compile.compile(f, doraise=True)
pkg = types.ModuleType("glp"); pkg.__path__ = [D]; sys.modules["glp"] = pkg
def load(n):
    s = importlib.util.spec_from_file_location("glp." + n, f"{D}/{n}.py"); m = importlib.util.module_from_spec(s); sys.modules["glp." + n] = m; s.loader.exec_module(m); return m
load("protocol"); load("effects"); hub = load("hub")

class FakeLight:
    """Answers like a Govee controller, at whatever address it currently has."""
    def __init__(s, ip, dev): s.ip, s.dev, s.on, s.rgb, s.k, s.b = ip, dev, True, (255,255,255), 0, 100
class FakeTransport:
    def __init__(s, h, light): s.h, s.l, s.sent = h, light, []
    def is_closing(s): return False
    def close(s): s.h.connection_lost(None)
    def sendto(s, data, addr):
        s.sent.append((data, addr)); cmd, body = json.loads(data)["msg"]["cmd"], json.loads(data)["msg"]["data"]
        L = s.l
        if cmd == "scan" and addr[0] in ("239.255.255.250", L.ip):
            reply = {"ip": L.ip, "device": L.dev, "sku": "H707C"}
        elif addr[0] != L.ip: return
        elif cmd == "turn": L.on = bool(body["value"]); return
        elif cmd == "colorwc": L.rgb = tuple(body["color"][k] for k in "rgb"); L.k = body["colorTemInKelvin"]; return
        elif cmd == "devStatus": reply = {"onOff": int(L.on), "brightness": L.b, "color": dict(zip("rgb", L.rgb)), "colorTemInKelvin": L.k}
        else: return
        asyncio.get_running_loop().call_soon(s.h.datagram_received, json.dumps({"msg": {"cmd": cmd, "data": reply}}).encode(), (L.ip, 4003))

async def main():
    light = FakeLight("192.0.2.20", "12:34:56:78:9a:bc:de:f0")
    h = hub.Hub(); h.can_listen = True; t = FakeTransport(h, light); h.connection_made(t)
    d = hub.GoveeDevice(h, "192.0.2.20", 18, 2, "12:34:56:78:9A:BC:DE:F0")
    moves, runs = [], []
    d.on_moved = moves.append; d.run_listeners.add(lambda how, segs: runs.append((how, segs)))
    h.add(d)
    assert await d.refresh(); print("answers at first address")
    light.ip = "192.0.2.77"                              # DHCP hands out a new address
    assert not await d.refresh(attempts=2); print("silent at old address")
    await h.scan(timeout=1)
    assert d.host == "192.0.2.77" and moves == ["192.0.2.77"], (d.host, moves)
    assert await d.refresh(); print("found by device ID at", d.host, "- entry told:", moves)
    other = hub.GoveeDevice(h, "192.0.2.99", 3, 1, "AA:BB")      # a different light is not moved
    h.add(other); await h.scan(timeout=0.5); assert other.host == "192.0.2.99"; print("other light left alone")
    runs.clear()
    await d.set_color((255, 0, 0)); await d.turn(False)
    await d.send_frames([b"\x00" * 20], segments=[1]); await d.send_frames([b"\x00" * 20], segments=[0], tell=False)
    print("run changes:", runs)
    assert runs[0] == ("solid", None) and ("off", None) in runs and runs[-1] == ("unknown", [1]), runs
asyncio.run(main()); print("ALL OK")
