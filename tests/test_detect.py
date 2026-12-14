"""Verify auto-detection, running-game guard, and geometry persistence."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as appmod
import core

# Keep settings/logs out of the real app data folder.
APPDATA = Path(tempfile.gettempdir()) / "VisorColourChanger" / "detect-appdata"
core.APP_DIR = APPDATA
core.BACKUP_DIR = APPDATA / "backups"
core.SETTINGS_PATH = APPDATA / "settings.json"
core.LOG_PATH = APPDATA / "visorcolourchanger.log"
shutil.rmtree(APPDATA, ignore_errors=True)

# Make the running-game guard deterministic regardless of the real process.
core.running_game_processes = lambda: ["Titanfall2.exe"]

errors: list[str] = []
window = appmod.App()
window.report_callback_exception = lambda *a: errors.append("".join(traceback.format_exception(*a)))


def pump(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        window.update()
        time.sleep(0.02)


pump(1.8)
print("detected:", window.client_path)
assert window.client_path is not None
assert Path(window.client_path).is_file()
assert "Titanfall2" in str(window.client_path)
print("status:", window.footer_status.cget("text"))
print("game running:", window._game_running)
assert window._game_running, "expected the running game to be detected"
window.editors["ally"].set_rgb((200, 10, 20))
pump(0.2)
print("dirty status:", window.footer_status.cget("text"))
assert "running" in window.footer_status.cget("text").lower()
assert window.apply_btn.cget("state") == "disabled", "apply must be blocked while game runs"
window._revert()

print("window geometry before close:", window.geometry())
window._on_close()
pump(0.1)
settings = json.loads(core.SETTINGS_PATH.read_text(encoding="utf-8"))
print("saved settings:", settings)
geometry = settings.get("geometry", "")
assert geometry, "geometry was not saved"
width, height = (int(v) for v in geometry.split("+")[0].split("x"))
assert width >= 1000 and height >= 700, geometry

# Relaunch to make sure the saved geometry is restored sanely.
second = appmod.App()
second.report_callback_exception = lambda *a: errors.append("".join(traceback.format_exception(*a)))
end = time.time() + 1.5
while time.time() < end:
    second.update()
    time.sleep(0.02)
print("second window:", second.winfo_width(), "x", second.winfo_height())
assert second.winfo_width() >= 1000 and second.winfo_height() >= 700
second._on_close()

if errors:
    print("\n".join(errors))
    raise SystemExit("Tk callback errors")
print("AUTO-DETECT TEST PASSED")
