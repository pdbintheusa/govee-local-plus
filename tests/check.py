import sys, importlib.util, json, base64, py_compile, glob, types
P = sys.argv[1]
for f in glob.glob(P + "/*.py"):
    py_compile.compile(f, doraise=True)
print("all files compile")
pkg = types.ModuleType("glp"); pkg.__path__ = [P]; sys.modules["glp"] = pkg
def load(name):
    spec = importlib.util.spec_from_file_location("glp." + name, f"{P}/{name}.py")
    m = importlib.util.module_from_spec(spec); sys.modules["glp." + name] = m; spec.loader.exec_module(m); return m
pr = load("protocol"); ef = load("effects"); mo = load("models")
scenes = json.load(open(P + "/scenes/H707C.json"))
ok = bad = 0
for n, (code, param) in scenes.items():
    if not param: continue
    try:
        out = pr.recolor_scene(param, [(1, 2, 3), (4, 5, 6)]); pr.scene_layers(base64.b64decode(out)); ok += 1
    except ValueError: bad += 1
print("scenes:", len(scenes), "recolorable:", ok, "unknown layout:", bad)
prof = mo.profile_for("h707c"); lights = 72 * prof.beams_per_pod
print("72 pods ->", lights, "lights,", prof.segments(72), "segments")
for name in ef.EFFECTS:
    for t in (0, 1.7, 33.3):
        fr = ef.render(name, t, lights)
        assert len(fr) == lights and all(len(c) == 3 and all(0 <= v <= 255 for v in c) for c in fr), name
print("effects render valid frames")
f = pr.stream_frame([(255, 0, 0)] * lights); print("stream frame bytes:", len(pr.razer(f)))
for k in (2, 6, 20, 72):
    try:
        fr = pr.picture(pr.pattern([(i*3 % 256, 0, 0) for i in range(k)], 3, lights)); print(f"picture {k} colors: {len(pr.pt_real(fr))} bytes ok")
    except ValueError as e: print(f"picture {k} colors: {e}")
print(pr.parse_ranges("1-3,7", 24), pr._mask([0, 23]).hex())
