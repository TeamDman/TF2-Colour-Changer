"""Regression test for the restore dialog's show/grab lifecycle."""

from __future__ import annotations

import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import customtkinter as ctk

import core
from widgets import RestoreDialog

ctk.set_appearance_mode("dark")

root = ctk.CTk()
root.geometry("900x700+80+80")
root.update()

errors: list[str] = []
root.report_callback_exception = lambda *a: errors.append(
    "".join(traceback.format_exception(*a)))


def pump(seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.01)


def fake_backup(name: str, original: bool = False) -> core.BackupInfo:
    return core.BackupInfo(
        path=Path("C:/backups") / name,
        created=datetime(2026, 12, 11, 12, 0),
        reason="Test backup",
        size=13_587_968,
        sha256="0" * 64,
        is_original=original,
    )


backups = [fake_backup("Client_2026-12-11_12-00-00.dll"),
           fake_backup("Client_original_2026-12-11_11-00-00.dll", True)]

# Opening the dialog must leave it visible and owning the modal grab.
dialog = RestoreDialog(root, backups, lambda path: None)
pump(1.5)
assert dialog.winfo_exists(), "dialog disappeared"
assert dialog.state() == "normal", dialog.state()
assert dialog.winfo_viewable(), "dialog is not viewable"
assert str(root.grab_current()) == str(dialog), root.grab_current()
print("dialog opens visible and modal")

# Escape must close it and release the grab.
dialog.event_generate("<Escape>", when="now")
pump(0.2)
assert not dialog.winfo_exists(), "dialog still exists after escape"
assert root.grab_current() is None, root.grab_current()
print("escape closes the dialog and releases the grab")

# Selecting a backup must close the dialog and call back with that path.
restored: list[Path] = []
dialog2 = RestoreDialog(root, backups, restored.append)
pump(1.0)
dialog2.selected.set(str(backups[1].path))
pump(0.1)
dialog2._restore()
pump(0.2)
assert restored == [backups[1].path], restored
assert not dialog2.winfo_exists(), "dialog still exists after restore"
assert root.grab_current() is None, root.grab_current()
print("restore selection closes dialog and fires callback")

root.destroy()
if errors:
    print("\n".join(errors))
    raise SystemExit("Tk callback errors above")
print("RESTORE DIALOG TEST PASSED")
