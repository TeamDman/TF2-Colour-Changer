"""Test the packaged helper entry point on a temp copy."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import core

REAL = Path(r"C:\Program Files\EA Games\Titanfall2\bin\x64_retail\Client.dll")
TMP = Path(tempfile.gettempdir()) / "VisorColourChanger" / "exetest"
TMP.mkdir(parents=True, exist_ok=True)
COPY = TMP / "Client.exe-test.dll"
shutil.copy2(REAL, COPY)

client = core.read_client(COPY)
patches = core.build_patches(client, {"ally": (1, 2, 3), "enemy": (250, 4, 5)})
assert len(patches) == 2
spec = TMP / "helper-spec.json"
result = TMP / "helper-result.json"
for p in (result,):
    p.unlink(missing_ok=True)
spec.write_text(json.dumps({
    "action": "apply",
    "dll_path": str(COPY),
    "patches": [p.as_spec() for p in patches],
    "result_path": str(result),
}), encoding="utf-8")

exe = Path(__file__).resolve().parent.parent / "dist" / "Visor Colour Changer.exe"
proc = subprocess.run([str(exe), "--elevated-apply", str(spec)], timeout=120)
print("helper exit:", proc.returncode)
print("result:", result.read_text(encoding="utf-8") if result.exists() else "MISSING")
verify = core.read_client(COPY)
for key, target in (("ally", (1, 2, 3)), ("enemy", (250, 4, 5))):
    got = verify.entries[key].rgb
    print(key, verify.entries[key].raw, "->", got)
    assert all(abs(a - b) <= 2 for a, b in zip(got, target)), (got, target)
print("packaged helper OK")
