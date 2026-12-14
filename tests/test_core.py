import os
import shutil
import sys
import tempfile
from pathlib import Path
import random

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core

REAL = Path(r"C:\Program Files\EA Games\Titanfall2\bin\x64_retail\Client.dll")
TMP = Path(tempfile.gettempdir()) / "VisorColourChanger" / "test"
TMP.mkdir(parents=True, exist_ok=True)

# The live file may have custom colours applied. Prefer the retail original
# backup for the default-value assertions, then write only to temp copies.
LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
REAL_BACKUPS = [LOCAL / "VisorColourChanger" / "backups"]
ORIGINALS = sorted(p for folder in REAL_BACKUPS if folder.exists()
                   for p in folder.glob("Client_original_*.dll"))
# Backups can themselves contain custom colours, so pick the newest one that
# still has the retail ally default (or fall back to the live file).
SOURCE = REAL
for candidate in reversed(ORIGINALS):
    try:
        if core.read_client(candidate).entries["ally"].rgb == (87, 150, 219):
            SOURCE = candidate
            break
    except Exception:
        continue
core.BACKUP_DIR = TMP / "backups"

# ---- read-only parse of the pristine file ----
c = core.read_client(SOURCE)
print("parsed", len(c.entries), "entries; sha", c.sha256[:12])
expected = {
    "ally": (87, 150, 219),
    "enemy": (204, 64, 38),
    "neutral": (255, 255, 255),
    "ally_cb1": (61, 128, 245),
    "ally_cb2": (0, 148, 196),
    "ally_cb3": (71, 133, 247),
    "enemy_cb1": (227, 199, 0),
    "enemy_cb2": (255, 160, 173),
    "enemy_cb3": (209, 189, 15),
    "impact_ally": (125, 194, 255),
    "impact_enemy": (232, 66, 66),
    "impact_neutral": (219, 219, 219),
}
for k, rgb in expected.items():
    e = c.entries[k]
    print(f"{k:16s} raw={e.raw:22s} off=0x{e.offset:X} cap={e.capacity:2d} tail={e.tail!r} rgb={e.rgb} src={e.source}")
    assert e.rgb == rgb, (k, e.rgb, rgb)

# ---- format checks ----
for key, e in c.entries.items():
    for _ in range(200):
        rgb = tuple(random.randint(0, 255) for _ in range(3))
        s = core.format_value(rgb, e.tail, e.capacity - 1)
        assert len(s.encode()) <= e.capacity - 1, (key, s, e.capacity)
        assert core._valid_value(s.encode()), (key, s)
        # parse back within 2 levels per channel
        f = [float(t) for t in s.split()][:3]
        got = tuple(round(v * 255) for v in f)
        for a, b in zip(got, rgb):
            assert abs(a - b) <= 3, (key, rgb, s, got)
    print(f"fmt ok {key}: default -> {core.format_value(e.rgb, e.tail, e.capacity - 1)!r}")

# ---- write test on a copy ----
copy = TMP / "Client.copy.dll"
shutil.copy2(SOURCE, copy)
before = copy.read_bytes()
cc = core.read_client(copy)

targets = {
    "ally": (18, 200, 255),
    "enemy": (255, 40, 120),
    "neutral": (250, 250, 250),
    "ally_cb1": (1, 2, 3),
    "ally_cb2": (255, 255, 0),
    "ally_cb3": (127, 128, 129),
    "enemy_cb1": (10, 20, 30),
    "enemy_cb2": (200, 100, 50),
    "enemy_cb3": (0, 0, 0),
    "impact_ally": (5, 250, 5),
    "impact_enemy": (99, 99, 99),
    "impact_neutral": (123, 45, 67),
}
patches = core.build_patches(cc, targets)
print("patches:", len(patches))
for p in patches:
    print(f"  {p.key:16s} off=0x{p.offset:X} old={p.slot_old} new={p.slot_new}")
core.apply_patches_direct(copy, patches)
after = copy.read_bytes()

# only slot bytes may differ
allowed = set()
for p in patches:
    allowed.update(range(p.offset, p.offset + len(p.slot_old)))
diffs = [i for i in range(len(before)) if before[i] != after[i]]
assert all(i in allowed for i in diffs), "changed bytes outside colour slots!"
print("changed bytes:", len(diffs), "all inside slots:", len(allowed))

cc2 = core.read_client(copy)
for k, rgb in targets.items():
    got = cc2.entries[k].rgb
    assert all(abs(a - b) <= 2 for a, b in zip(got, rgb)), (k, got, rgb)
print("round-trip write OK")

# ---- backup + restore colour logic ----
b = core.create_backup(copy, "unit test")
print("backup:", b.path.name, b.reason, b.is_original)
backup_colours = core.colours_from_backup(b.path)
assert backup_colours["ally"] == targets["ally"]
# now restore defaults
defaults = {s.key: s.default_rgb for s in core.COLOUR_SPECS}
p2 = core.build_patches(cc2, defaults)
core.apply_patches_direct(copy, p2)
cc3 = core.read_client(copy)
for k, rgb in defaults.items():
    got = cc3.entries[k].rgb
    assert all(abs(a - b2) <= 2 for a, b2 in zip(got, rgb)), (k, got, rgb)
print("defaults restore OK")

# ---- elevated helper (run directly, not elevated) ----
import json, os, time
spec = TMP / "spec.json"
result = TMP / "result.json"
patches2 = core.build_patches(cc3, {"ally": (1, 2, 3)})
spec.write_text(json.dumps({
    "action": "apply",
    "dll_path": str(copy),
    "patches": [p.as_spec() for p in patches2],
    "result_path": str(result),
}), encoding="utf-8")
rc = core.run_elevated_spec(spec)
print("elevated helper rc:", rc, result.read_text())
assert rc == 0 and json.loads(result.read_text())["ok"]
assert core.read_client(copy).entries["ally"].rgb == (1, 2, 3)
print("ALL CORE TESTS PASSED")
