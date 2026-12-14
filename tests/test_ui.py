"""End-to-end UI test against a temporary copy of Client.dll."""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as appmod
import core

REAL = Path(r"C:\Program Files\EA Games\Titanfall2\bin\x64_retail\Client.dll")
TMP = Path(tempfile.gettempdir()) / "VisorColourChanger" / "uitest"
TMP.mkdir(parents=True, exist_ok=True)
COPY = TMP / "Client.ui-test.dll"
shutil.copy2(REAL, COPY)

# Keep backups/settings out of the real app data folder.
APPDATA = TMP / "appdata"
core.APP_DIR = APPDATA
core.BACKUP_DIR = APPDATA / "backups"
core.SETTINGS_PATH = APPDATA / "settings.json"
core.LOG_PATH = APPDATA / "visorcolourchanger.log"
shutil.rmtree(APPDATA, ignore_errors=True)

# Do not block on real game presence, dialogs, or UAC.
appmod.core.running_game_processes = lambda: []
dialogs: list[tuple[str, str]] = []
appmod.messagebox.askyesno = lambda title, message, **kw: (dialogs.append(("ask", title)), True)[1]
appmod.messagebox.showinfo = lambda title, message, **kw: dialogs.append(("info", title))
appmod.messagebox.showwarning = lambda title, message, **kw: dialogs.append(("warn", title))
appmod.messagebox.showerror = lambda title, message, **kw: dialogs.append(("error", title))

errors: list[str] = []
appmod.init_logging()
window = appmod.App(initial_path=str(COPY))


def report(exc, val, tb):
    errors.append("".join(traceback.format_exception(exc, val, tb)))


window.report_callback_exception = report


def pump(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        window.update()
        time.sleep(0.02)


pump(1.2)
assert window.client is not None, "client did not load"
assert set(window.editors) == {"ally", "enemy", "neutral"}, window.editors
assert window.client_path == COPY
print("loaded:", window.client_path)
pristine = core.read_client(COPY)
initial = pristine.rgb_map()
untouched = {key: entry.raw for key, entry in pristine.entries.items()
             if key not in {"ally", "enemy", "neutral"}}
assert window.baseline == initial, window.baseline
print("baseline ally:", initial["ally"])

# Layout sanity
pump(0.3)
print("window size:", window.winfo_width(), "x", window.winfo_height())
team = window.editors["ally"]
print("team card:", team.winfo_width(), team.winfo_height())
assert team.winfo_width() > 180 and team.winfo_height() > 240
print("apply button state:", window.apply_btn.cget("state"))
assert window.apply_btn.cget("state") == "disabled"

# Change one colour through the hex entry path.
window.editors["ally"].set_rgb((12, 200, 64))
pump(0.15)
assert window._dirty_keys() == ["ally"], window._dirty_keys()
assert window.apply_btn.cget("state") == "normal"
print("dirty status:", window.footer_status.cget("text"))

# Apply via the real worker path (writes to the temp copy).
window._apply()
deadline = time.time() + 20
while window._busy and time.time() < deadline:
    pump(0.1)
assert not window._busy, "apply timed out"
pump(0.4)
print("dialogs after apply:", dialogs)
assert ("info", "Colours applied") in dialogs, dialogs
written = core.read_client(COPY)
assert written.entries["ally"].rgb == (12, 200, 64), written.entries["ally"].rgb
for key, raw in untouched.items():
    assert written.entries[key].raw == raw, key
assert not window._dirty_keys()
assert window.apply_btn.cget("state") == "disabled"
print("apply OK, backup:", core.list_backups()[0].path.name)

# Restore the backup that was created before applying.
backups = core.list_backups()
assert backups
window._restore_backup(backups[0].path)
deadline = time.time() + 20
while window._busy and time.time() < deadline:
    pump(0.1)
assert not window._busy, "restore timed out"
pump(0.4)
print("dialogs after restore:", dialogs)
assert ("info", "Backup restored") in dialogs, dialogs
restored = core.read_client(COPY)
assert restored.entries["ally"].rgb == initial["ally"], restored.entries["ally"].rgb
assert window.baseline["ally"] == initial["ally"]
print("restore OK")

# Revert discards edits.
window.editors["enemy"].set_rgb((1, 2, 3))
window._revert()
assert not window._dirty_keys()
print("revert OK")

# Restore dialog must stay visible and keep/release the grab cleanly.
window._open_restore()
dialog = None
deadline = time.time() + 2
while time.time() < deadline:
    pump(0.05)
    dialog = next((child for child in window.winfo_children()
                   if isinstance(child, appmod.RestoreDialog)), None)
    if dialog is not None:
        break
assert dialog is not None, "restore dialog did not open"
pump(1.0)
assert dialog.state() == "normal", dialog.state()
assert dialog.winfo_viewable(), "restore dialog is hidden"
assert str(window.grab_current()) == str(dialog), window.grab_current()
dialog.event_generate("<Escape>", when="now")
pump(0.3)
assert not dialog.winfo_exists(), "restore dialog did not close"
assert window.grab_current() is None, window.grab_current()
print("restore dialog OK")

window.destroy()
if errors:
    print("\n".join(errors))
    raise SystemExit("Tk callback errors above")
print("ALL UI TESTS PASSED")
