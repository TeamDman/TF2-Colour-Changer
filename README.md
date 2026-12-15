# Visor Colour Changer

A small Windows app for changing **Titanfall 2 identification colours** — ally,
enemy, and neutral — by editing the colour
strings stored in `bin\x64_retail\Client.dll`.

Simple to use: pick colours, click **Apply to game**, restart Titanfall 2. The app
creates a backup before it writes anything, and can restore it later.

![Visor Colour Changer](assets/logo.png)

<img width="1171" height="805" alt="Screenshot of the application's user interface" src="https://github.com/user-attachments/assets/0dfbffa3-d19b-44cd-9c0c-c825928006f3" />


## Quick start

Run `dist\Visor Colour Changer.exe` (no install needed). The executable is unsigned, so
if Windows SmartScreen appears, choose **More info → Run anyway**.

1. The game is detected automatically. If it isn't, click **Locate game…** and
   pick `Titanfall2.exe` (or `bin\x64_retail\Client.dll`).
2. **Close Titanfall 2.**
3. Choose colours on the cards. Use the hex field, the R/G/B sliders, or the
   round swatch button to open the Windows colour picker.
4. Click **Apply to game**. Windows will ask for administrator permission the
   first time (the game lives under `Program Files`). A backup is made
   automatically before writing.
5. Start Titanfall 2. The new colours are loaded with the game.

Use **Revert** to discard unsaved edits. **Reset** on a card restores that
colour's retail default. **Restore…** in the sidebar rolls `Client.dll` back to
any previous backup.

> EA updates can replace `Client.dll` and reset colours. Your backups stay in
> `%LOCALAPPDATA%\VisorColourChanger\backups`; restore after an update if needed.

## What it edits

Each identification colour is a string in the DLL's string pool, for example:

```text
0.34 0.59 0.86 8      idcolor_ally
0.8 0.25 0.15 8       idcolor_enemy
1.0 1.0 1.0 0.6       idcolor_neutral
```

The first three numbers are RGB in the 0–1 range. The fourth token is kept
exactly as it was (it is not a colour channel). Values are written back inside
the same fixed-size slot and the file is verified afterwards.

The app locates the values by their convar names, not by hard-coded offsets, so
it is resilient to updates. The current retail build (verified `Client.dll`
from June 2026) uses these offsets:

| Colour | Offset |
| --- | --- |
| `idcolor_ally` | `0x90FAA0` |
| `idcolor_enemy` | `0x90FB50` |
| `idcolor_neutral` | `0x90FBF8` |

The app only exposes these three colours. The colourblind variants and impact
effect colours are left untouched.

This follows the community guide at
<https://noskill.gitbook.io/titanfall2/modding/misc/ff-id-colour-change>.

## Safety

- **Close the game before applying.** The DLL is locked while Titanfall 2 runs,
  and the app disables **Apply** until it is closed.
- Only the colour-string bytes are changed; the rest of the DLL is untouched.
- Every write is preceded by an automatic backup, and verified after writing.
- Use at your own risk. Modifying game files may be against EA's terms; this is
  a client-side visual change only.

## Where things live

| Item | Path |
| --- | --- |
| Settings | `%LOCALAPPDATA%\VisorColourChanger\settings.json` |
| Backups | `%LOCALAPPDATA%\VisorColourChanger\backups` |
| Log | `%LOCALAPPDATA%\VisorColourChanger\visorcolourchanger.log` |

The newest 6 backups are kept, plus the first "original" backup.

Settings and backups are kept only in the current per-user
`VisorColourChanger` folder; the app does not read or migrate data from older
build folders.

## Build from source

Requires Python 3.11+ on Windows. Auto-detection uses the Windows registry and
common install folders; the green preset's goat image prefers the Windows emoji
font (`seguiemj.ttf`) and falls back to a simple drawn goat if it is missing.
No macOS or Linux build is currently supported.

```powershell
python -m venv .venv
.venv\Scripts\pip install customtkinter pillow pyinstaller
.venv\Scripts\python make_assets.py
.venv\Scripts\python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name "Visor Colour Changer" --icon assets\icon.ico `
  --version-file version_info.txt --add-data "assets;assets" `
  --collect-all customtkinter app.py
```

The executable is written to `dist\Visor Colour Changer.exe`.

Run from source with `.venv\Scripts\pythonw app.py`, or for logs:
`.venv\Scripts\python app.py`.

### Project layout

```text
app.py            UI, startup, apply/restore flow, elevation helpers
widgets.py        colour cards, gradient swatch, restore dialog
core.py           DLL parsing, formatting, patching, backups, detection
theme.py          palette and shared widget styles
make_assets.py    generates assets/icon.ico and assets/logo.png
tests/            automated tests
  test_core.py      engine tests against a temporary DLL copy
  test_detect.py    auto-detection, game guard, and geometry persistence
  test_restore_dialog.py  restore dialog show/grab regression test
  test_ui.py        end-to-end UI tests against a temporary DLL copy
  test_exe_helper.py  verifies the packaged elevated-helper entry point
version_info.txt  Windows exe version metadata
```

### Run the tests

```powershell
.venv\Scripts\python tests\test_core.py
.venv\Scripts\python tests\test_detect.py
.venv\Scripts\python tests\test_restore_dialog.py
.venv\Scripts\python tests\test_ui.py
.venv\Scripts\python tests\test_exe_helper.py   # after building the exe
```

The tests expect a local Titanfall 2 `Client.dll` for fixture data and prefer a
pristine original backup when one is available. `test_core.py` asserts the retail
default colours, so if you have applied custom colours it needs either a pristine
backup in `%LOCALAPPDATA%\VisorColourChanger\backups` or a reset game file. The
tests only write to temporary copies and temporary app-data folders, never to the
installed game file.

## Troubleshooting

**"Couldn't locate the colour in this Client.dll."**
The game may have received an update that changed the string layout. Verify game
files through EA App, then try again; if it persists, the layout changed and the
app needs updating.

**Apply does nothing / access denied.**
Close Titanfall 2 and the EA App. If Windows still refuses, run the app as
administrator. The app normally handles the UAC prompt itself.

**Colours reset after an update.**
EA replaced `Client.dll`. Load the game file and apply again, or use
**Restore…** if you want the old file back exactly.

**The game version isn't detected.**
Click **Locate game…** and choose your `Titanfall2.exe`.
