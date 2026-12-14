"""
Visor Colour Changer - core engine.

Reads and writes the identification-colour strings embedded in Titanfall 2's
bin/x64_retail/Client.dll.  The strings live in a string pool; each colour
value is immediately followed by the convar name it belongs to, e.g.

    0.34 0.59 0.86 8   idcolor_ally
    0.8 0.25 0.15 8    idcolor_enemy
    1.0 1.0 1.0 0.6    idcolor_neutral

The 4th float is preserved.  We only ever rewrite bytes inside the existing
slot (the padding between the value and its name), so surrounding game data
is never touched.

Public helpers here are shared by the GUI and the elevated helper process, so
their names and argument shapes are part of the app's internal API.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

log = logging.getLogger("visorcolourchanger")

APP_NAME = "Visor Colour Changer"
# Per-user state lives under LOCALAPPDATA; the fallback keeps source checkouts
# usable when the variable is absent.
APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "VisorColourChanger"
BACKUP_DIR = APP_DIR / "backups"
SETTINGS_PATH = APP_DIR / "settings.json"
LOG_PATH = APP_DIR / "visorcolourchanger.log"

CLIENT_RELATIVE = Path("bin") / "x64_retail" / "Client.dll"


# --------------------------------------------------------------------------
# Colour definitions
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ColourSpec:
    """One convar-backed colour value plus the metadata used to display it."""

    key: str
    label: str
    group: str
    blurb: str
    default_rgb: tuple[int, int, int]


# Defaults are the original retail values (vector -> 8 bit, rounded).
# Only the "team" group is shown in the UI. The other entries stay here so the
# parser can measure each slot's capacity from its neighbouring strings.
COLOUR_SPECS: tuple[ColourSpec, ...] = (
    ColourSpec("ally", "Ally", "team", "Friendly pilots and titans", (87, 150, 219)),
    ColourSpec("enemy", "Enemy", "team", "Hostile pilots and titans", (204, 64, 38)),
    ColourSpec("neutral", "Neutral", "team", "Unassigned targets", (255, 255, 255)),
    ColourSpec("ally_cb1", "Ally · CB1", "colourblind", "Colourblind palette 1", (61, 128, 245)),
    ColourSpec("ally_cb2", "Ally · CB2", "colourblind", "Colourblind palette 2", (0, 148, 196)),
    ColourSpec("ally_cb3", "Ally · CB3", "colourblind", "Colourblind palette 3", (71, 133, 247)),
    ColourSpec("enemy_cb1", "Enemy · CB1", "colourblind", "Colourblind palette 1", (227, 199, 0)),
    ColourSpec("enemy_cb2", "Enemy · CB2", "colourblind", "Colourblind palette 2", (255, 160, 173)),
    ColourSpec("enemy_cb3", "Enemy · CB3", "colourblind", "Colourblind palette 3", (209, 189, 15)),
    ColourSpec("impact_ally", "Ally impact", "impact", "Friendly hit / impact FX", (125, 194, 255)),
    ColourSpec("impact_enemy", "Enemy impact", "impact", "Hostile hit / impact FX", (232, 66, 66)),
    ColourSpec("impact_neutral", "Neutral impact", "impact", "Neutral impact FX", (219, 219, 219)),
)

SPEC_BY_KEY = {s.key: s for s in COLOUR_SPECS}

# Exact offsets of the value strings in the current retail build.  These are
# only used as a fallback if the name-based locator cannot find an entry.
KNOWN_LAYOUT: dict[str, tuple[int, int]] = {
    # key: (value_offset, name_offset)
    "ally": (0x90FAA0, 0x90FAB8),
    "ally_cb1": (0x90FAC8, 0x90FAE0),
    "ally_cb2": (0x90FAF8, 0x90FB08),
    "ally_cb3": (0x90FB20, 0x90FB38),
    "enemy": (0x90FB50, 0x90FB60),
    "enemy_cb1": (0x90FB70, 0x90FB80),
    "enemy_cb2": (0x90FB98, 0x90FBB0),
    "enemy_cb3": (0x90FBC8, 0x90FBE0),
    "neutral": (0x90FBF8, 0x90FC08),
    "impact_ally": (0x90FC18, 0x90FC30),
    "impact_enemy": (0x90FC40, 0x90FC58),
    "impact_neutral": (0x90FC68, 0x90FC80),
}

COVAR_NAMES = {
    "ally": b"idcolor_ally",
    "ally_cb1": b"idcolor_ally_cb1",
    "ally_cb2": b"idcolor_ally_cb2",
    "ally_cb3": b"idcolor_ally_cb3",
    "enemy": b"idcolor_enemy",
    "enemy_cb1": b"idcolor_enemy_cb1",
    "enemy_cb2": b"idcolor_enemy_cb2",
    "enemy_cb3": b"idcolor_enemy_cb3",
    "neutral": b"idcolor_neutral",
    "impact_ally": b"fx_impact_ally",
    "impact_enemy": b"fx_impact_enemy",
    "impact_neutral": b"fx_impact_neutral",
}

_TOKEN = rb"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
VALUE_RE = re.compile(rb"^\s*" + _TOKEN + rb"(?:\s+" + _TOKEN + rb"){2,6}\s*$")


class VisorError(Exception):
    """Base error whose message is safe to show to the user."""


class DllNotFoundError(VisorError):
    """Raised when Client.dll is missing at the requested path."""


class UnsupportedDllError(VisorError):
    """Raised when a colour string cannot be located in Client.dll."""


class FileChangedError(VisorError):
    """Raised when the loaded Client.dll differs from the file on disk."""


class PatchConflictError(VisorError):
    """Raised when colour bytes changed after a patch plan was built."""


class ElevationCancelled(VisorError):
    """Raised when the user declines the administrator prompt."""


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

@dataclass
class ColourEntry:
    """A parsed colour string and the exact slot it occupies in Client.dll."""

    spec: ColourSpec
    offset: int
    capacity: int
    raw: str
    vector: tuple[float, float, float]
    tail: str
    slot_old: bytes
    source: str = "name"

    @property
    def rgb(self) -> tuple[int, int, int]:
        """Return the vector converted to clamped 8-bit RGB."""
        return tuple(_clamp8(round(v * 255.0)) for v in self.vector)  # type: ignore[return-value]


@dataclass
class ClientFile:
    """A Client.dll snapshot: bytes, identity metadata, and parsed colours."""

    path: Path
    data: bytes
    mtime_ns: int
    size: int
    sha256: str
    entries: dict[str, ColourEntry]

    def rgb_map(self) -> dict[str, tuple[int, int, int]]:
        """Return a key-to-RGB mapping for every parsed colour."""
        return {k: e.rgb for k, e in self.entries.items()}


def _clamp8(v: float) -> int:
    return max(0, min(255, int(v)))


def _valid_value(raw: bytes) -> bool:
    if not raw or len(raw) > 96:
        return False
    if any(b < 32 or b > 126 for b in raw):
        return False
    if not VALUE_RE.match(raw):
        return False
    try:
        nums = [float(t) for t in raw.split()]
    except ValueError:
        return False
    if len(nums) < 3 or len(nums) > 7:
        return False
    if any(not (0.0 <= n <= 4.0) for n in nums[:3]):
        return False
    if any(not (-1000.0 <= n <= 1000.0) for n in nums[3:]):
        return False
    return True


def _parse_value(raw: bytes) -> tuple[tuple[float, float, float], str] | None:
    if not _valid_value(raw):
        return None
    parts = raw.decode("ascii").split()
    vec = (float(parts[0]), float(parts[1]), float(parts[2]))
    tail = " ".join(parts[3:])
    return vec, tail


def _value_before(data: bytes, name_off: int) -> tuple[int, int, bytes] | None:
    """Find a colour string that ends just before *name_off*.

    Returns (start_offset, capacity, raw_string_bytes).  Capacity is the
    number of bytes from the start of the value up to the name (i.e. the
    value's whole pool slot).
    """
    if name_off <= 0 or name_off >= len(data):
        return None

    # Walk backwards over the slot padding (the value is NUL terminated and
    # padded with zeros up to the next string).
    i = name_off - 1
    while i >= 0 and data[i] == 0:
        i -= 1
    if i < 0 or name_off - i > 64:
        return None

    end = i + 1  # exclusive, points just past the last value character
    # Find the NUL before the value.
    prev_nul = data.rfind(b"\0", max(0, end - 64), end)
    if prev_nul < 0:
        return None
    start = prev_nul + 1
    raw = data[start:end]
    if _parse_value(raw) is None:
        return None

    # Capacity: distance to the next non-zero byte (normally the name).
    limit = end
    while limit < len(data) and data[limit] == 0:
        limit += 1
    if limit > name_off:
        limit = name_off
    capacity = limit - start
    if capacity <= len(raw):
        return None
    return start, capacity, raw


def _value_after(data: bytes, name_end: int) -> tuple[int, int, bytes] | None:
    """Alternative layout (name then value) used only as a fallback."""
    start = name_end
    while start < len(data) and data[start] == 0:
        start += 1
    if start >= len(data):
        return None
    end = data.find(b"\0", start, min(len(data), start + 64))
    if end < 0:
        return None
    raw = data[start:end]
    if _parse_value(raw) is None:
        return None
    return start, end - start + 1, raw


def _build_entry(spec: ColourSpec, offset: int, capacity: int, raw: bytes,
                 data: bytes, source: str) -> ColourEntry:
    parsed = _parse_value(raw)
    assert parsed is not None
    vec, tail = parsed
    return ColourEntry(
        spec=spec,
        offset=offset,
        capacity=capacity,
        raw=raw.decode("ascii"),
        vector=vec,
        tail=tail,
        slot_old=data[offset:offset + capacity],
        source=source,
    )


def parse_colours(data: bytes) -> dict[str, ColourEntry]:
    entries: dict[str, ColourEntry] = {}
    for spec in COLOUR_SPECS:
        name = COVAR_NAMES[spec.key]
        found: ColourEntry | None = None

        # Preferred: the value string immediately precedes the name.
        pos = 0
        while True:
            idx = data.find(name, pos)
            if idx < 0:
                break
            pos = idx + 1
            after = idx + len(name)
            if after >= len(data) or data[after] != 0:
                continue
            hit = _value_before(data, idx)
            if hit:
                start, cap, raw = hit
                found = _build_entry(spec, start, cap, raw, data, "name")
                break

        if found is None:
            # Fallback: name then value.
            pos = 0
            while True:
                idx = data.find(name, pos)
                if idx < 0:
                    break
                pos = idx + 1
                after = idx + len(name)
                if after >= len(data) or data[after] != 0:
                    continue
                hit = _value_after(data, after + 1)
                if hit:
                    start, cap, raw = hit
                    found = _build_entry(spec, start, cap, raw, data, "name-after")
                    break

        if found is None and spec.key in KNOWN_LAYOUT:
            voff, noff = KNOWN_LAYOUT[spec.key]
            if data[noff:noff + len(name)] == name:
                end = data.find(b"\0", voff, voff + 64)
                if end >= 0:
                    raw = data[voff:end]
                    if _parse_value(raw):
                        found = _build_entry(spec, voff, noff - voff, raw, data, "offset")

        if found is None:
            raise UnsupportedDllError(
                f"Could not locate the {spec.label} colour in this Client.dll.\n\n"
                "The game may have received an update that changed the string table."
            )
        entries[spec.key] = found
    return entries


def read_client(path: str | Path) -> ClientFile:
    """Read and parse Client.dll, recording its size, mtime, and SHA-256."""
    path = Path(path)
    if not path.is_file():
        raise DllNotFoundError(f"Client.dll not found:\n{path}")
    data = path.read_bytes()
    stat = path.stat()
    sha = hashlib.sha256(data).hexdigest()
    entries = parse_colours(data)
    return ClientFile(path=path, data=data, mtime_ns=stat.st_mtime_ns,
                      size=stat.st_size, sha256=sha, entries=entries)


def parse_colours_from_bytes(data: bytes) -> dict[str, ColourEntry]:
    """Parse colour entries from an in-memory Client.dll image."""
    return parse_colours(data)


# --------------------------------------------------------------------------
# Formatting / patch planning
# --------------------------------------------------------------------------

def _fmt_num(value: float, decimals: int, compact: bool) -> str:
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("", "-0"):
        text = "0"
    if compact and text.startswith("0."):
        text = text[1:]
    return text


def format_value(rgb: tuple[int, int, int], tail: str, max_len: int) -> str:
    """Format an RGB triple as a game colour string, preserving the 4th token."""
    r, g, b = (_clamp8(v) / 255.0 for v in rgb)
    suffix = (" " + tail.strip()) if tail.strip() else ""
    candidates: list[str] = []
    # Try the most precise forms first; shorter slots fall back to fewer decimals.
    for decimals, compact in ((3, False), (2, False), (2, True),
                              (1, False), (1, True)):
        body = (f"{_fmt_num(r, decimals, compact)} "
                f"{_fmt_num(g, decimals, compact)} "
                f"{_fmt_num(b, decimals, compact)}")
        candidates.append(body + suffix)
    # Last resort: drop the 4th token if a slot is unusually tight.
    for decimals, compact in ((2, False), (2, True), (1, True)):
        body = (f"{_fmt_num(r, decimals, compact)} "
                f"{_fmt_num(g, decimals, compact)} "
                f"{_fmt_num(b, decimals, compact)}")
        candidates.append(body)

    for candidate in candidates:
        raw = candidate.encode("ascii")
        if len(raw) <= max_len and _valid_value(raw):
            return candidate
    raise VisorError("The selected colour cannot fit in the game's string slot.")


@dataclass
class Patch:
    """A fixed-size slot replacement: old bytes, new bytes, and file offset."""

    offset: int
    slot_old: bytes
    slot_new: bytes
    key: str = ""

    def as_spec(self) -> dict:
        """Return the JSON-safe patch payload passed to the elevated helper."""
        return {
            "offset": self.offset,
            "slot_old": self.slot_old.hex(),
            "slot_new": self.slot_new.hex(),
            "key": self.key,
        }


def build_patches(client: ClientFile,
                   target_rgb: dict[str, tuple[int, int, int]]) -> list[Patch]:
    """Plan slot rewrites for requested colours, skipping unchanged values."""
    patches: list[Patch] = []
    for spec in COLOUR_SPECS:
        if spec.key not in target_rgb:
            continue
        entry = client.entries[spec.key]
        new_raw = format_value(target_rgb[spec.key], entry.tail, entry.capacity - 1)
        if new_raw == entry.raw:
            continue
        encoded = new_raw.encode("ascii")
        slot_new = encoded + b"\0"
        if len(slot_new) > entry.capacity:
            raise VisorError(f"Internal error: {spec.label} value is too long.")
        slot_new = slot_new.ljust(entry.capacity, b"\0")
        patches.append(Patch(entry.offset, entry.slot_old, slot_new, spec.key))
    return patches


def apply_patches_direct(path: str | Path, patches: Iterable[Patch]) -> None:
    """Apply planned patches in place, restoring old bytes if any write fails."""
    path = Path(path)
    patches = list(patches)
    if not patches:
        return
    applied: list[tuple[int, bytes]] = []
    try:
        with open(path, "r+b") as f:
            for patch in patches:
                f.seek(patch.offset)
                current = f.read(len(patch.slot_old))
                if len(current) != len(patch.slot_old) or current != patch.slot_old:
                    raise PatchConflictError(
                        "The colour data changed on disk while applying. "
                        "Please reload the game file and try again."
                    )
                f.seek(patch.offset)
                f.write(patch.slot_new)
                applied.append((patch.offset, patch.slot_old))
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        # Best-effort rollback of anything we already wrote.
        try:
            with open(path, "r+b") as f:
                for off, old in reversed(applied):
                    f.seek(off)
                    f.write(old)
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            log.exception("Rollback after failed patch failed")
        raise

    # Verify the write after closing the file, so stale buffers are not masked.
    data = path.read_bytes()
    for patch in patches:
        end = patch.offset + len(patch.slot_new)
        if data[patch.offset:end] != patch.slot_new:
            raise VisorError(
                "The game file did not accept the change (verification failed). "
                "Restore a backup if the game misbehaves."
            )


# --------------------------------------------------------------------------
# Backups
# --------------------------------------------------------------------------

@dataclass
class BackupInfo:
    """One saved Client.dll copy and the metadata stored beside it."""

    path: Path
    created: datetime
    reason: str
    size: int
    sha256: str
    is_original: bool = False

    @property
    def display(self) -> str:
        """Return the backup timestamp in the sidebar's display format."""
        return self.created.strftime("%b %d, %Y · %H:%M:%S")

    @property
    def size_mb(self) -> float:
        """Return the backup size in mebibytes."""
        return self.size / (1024 * 1024)


def _meta_path(dll: Path) -> Path:
    return dll.with_suffix(".json")


def list_backups() -> list[BackupInfo]:
    """Return saved backups, newest first, using sidecar JSON when present."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    out: list[BackupInfo] = []
    for backup_path in BACKUP_DIR.glob("Client*.dll"):
        meta = _meta_path(backup_path)
        reason = "Manual backup"
        created = datetime.fromtimestamp(backup_path.stat().st_mtime)
        sha = ""
        is_original = "_original_" in backup_path.name
        if meta.exists():
            try:
                meta_data = json.loads(meta.read_text(encoding="utf-8"))
                created = datetime.fromisoformat(meta_data["created"])
                reason = meta_data.get("reason", reason)
                sha = meta_data.get("sha256", "")
                is_original = bool(meta_data.get("is_original", is_original))
            except (OSError, ValueError, KeyError):
                pass
        out.append(BackupInfo(
            backup_path, created, reason, backup_path.stat().st_size,
            sha, is_original,
        ))
    out.sort(key=lambda backup: backup.created, reverse=True)
    return out


def _prune_backups(keep_recent: int = 6) -> None:
    """Keep the newest backups plus the first original; ignore unlink failures."""
    backups = list_backups()
    original = [backup for backup in backups if backup.is_original]
    recent = [backup for backup in backups if not backup.is_original]
    for backup in recent[keep_recent:]:
        for path in (backup.path, _meta_path(backup.path)):
            try:
                path.unlink()
            except OSError:
                pass
    # Never delete the original, and never delete the newest backup.
    if len(original) > 1:
        for backup in original[1:]:
            for path in (backup.path, _meta_path(backup.path)):
                try:
                    path.unlink()
                except OSError:
                    pass


def create_backup(dll_path: str | Path, reason: str = "Manual backup") -> BackupInfo | None:
    """Save a new backup unless the newest one already has identical bytes."""
    dll_path = Path(dll_path)
    if not dll_path.is_file():
        raise DllNotFoundError(f"Client.dll not found:\n{dll_path}")
    data = dll_path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    existing = list_backups()
    if existing and existing[0].sha256 == sha:
        # Already have this exact file backed up.
        return existing[0]

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    is_original = not any(backup.is_original for backup in existing)
    stem = "Client_original" if is_original else "Client"
    stamp = now.strftime("%Y-%m-%d_%H-%M-%S")
    target = BACKUP_DIR / f"{stem}_{stamp}.dll"
    n = 2
    while target.exists():
        target = BACKUP_DIR / f"{stem}_{stamp}_{n}.dll"
        n += 1
    target.write_bytes(data)
    meta = {
        "created": now.isoformat(timespec="seconds"),
        "reason": reason,
        "sha256": sha,
        "size": len(data),
        "is_original": is_original,
        "source": str(dll_path),
    }
    _meta_path(target).write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _prune_backups()
    return BackupInfo(target, now, reason, len(data), sha, is_original)


def open_backup_folder() -> None:
    """Open the per-user backup folder in Windows Explorer."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    os.startfile(str(BACKUP_DIR))  # type: ignore[attr-defined]


# --------------------------------------------------------------------------
# Game / path detection
# --------------------------------------------------------------------------

def _client_from_root(root: str | Path) -> Path | None:
    root = Path(root)
    for candidate in (
        root / CLIENT_RELATIVE,
        root / "Titanfall2" / CLIENT_RELATIVE,
        root / "Client.dll",
        root / "bin" / "x64_retail" / "client.dll",
    ):
        if candidate.is_file():
            return candidate
    return None


def _registry_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        import winreg  # type: ignore
    except ImportError:
        return roots
    keys = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey in keys:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, name) as sub:
                            def val(n: str) -> str:
                                try:
                                    return str(winreg.QueryValueEx(sub, n)[0])
                                except OSError:
                                    return ""
                            display = val("DisplayName")
                            if "titanfall" in display.lower():
                                loc = val("InstallLocation")
                                if loc:
                                    roots.append(Path(loc))
                    except OSError:
                        continue
        except OSError:
            continue

    for hive, subkey in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Electronic Arts\EA Games\Titanfall2"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Electronic Arts\EA Games\Titanfall2"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Electronic Arts\EA Games\Titanfall2"),
    ):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                for val_name in ("Install Dir", "InstallDir", "InstallLocation", "Install Location"):
                    try:
                        raw = str(winreg.QueryValueEx(key, val_name)[0])
                        if raw:
                            roots.append(Path(raw.strip('"')))
                    except OSError:
                        pass
        except OSError:
            pass
    return roots


def _steam_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        import winreg  # type: ignore
    except ImportError:
        return roots
    steam_paths: list[Path] = []
    for hive, subkey, value in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                steam_paths.append(Path(str(winreg.QueryValueEx(key, value)[0])))
        except OSError:
            pass
    libs: list[Path] = []
    for sp in steam_paths:
        libs.append(sp)
        vdf = sp / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                    p = Path(m.group(1).replace("\\\\", "\\"))
                    if p not in libs:
                        libs.append(p)
            except OSError:
                pass
    for lib in libs:
        roots.append(lib / "steamapps" / "common" / "Titanfall2")
    return roots


def _common_roots() -> list[Path]:
    roots: list[Path] = []
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            for sub in (Path("EA Games") / "Titanfall2",
                        Path("Origin Games") / "Titanfall2",
                        Path("Electronic Arts") / "Titanfall2"):
                roots.append(Path(base) / sub)
    for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        drive_root = Path(f"{drive}:\\")
        if not drive_root.exists():
            continue
        for sub in (Path("SteamLibrary") / "steamapps" / "common" / "Titanfall2",
                    Path("Games") / "Titanfall2",
                    Path("EA Games") / "Titanfall2",
                    Path("Origin Games") / "Titanfall2"):
            roots.append(drive_root / sub)
    return roots


def detect_client_dll() -> Path | None:
    """Find Client.dll via registry, Steam libraries, and common install roots."""
    seen: set[str] = set()
    for root in _registry_roots() + _steam_roots() + _common_roots():
        key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        hit = _client_from_root(root)
        if hit:
            return hit
    return None


def resolve_client_path(path: str | Path) -> Path | None:
    """Accept a DLL, game executable, or install folder; return Client.dll if found."""
    candidate = Path(path)
    if candidate.is_file() and candidate.name.lower() == "client.dll":
        return candidate
    hit = _client_from_root(candidate)
    if hit:
        return hit
    if candidate.is_file() and candidate.suffix.lower() in (".exe", ".dll"):
        # Allow selecting e.g. Titanfall2.exe from the game folder.
        hit = _client_from_root(candidate.parent)
        if hit:
            return hit
        if candidate.suffix.lower() == ".dll":
            return candidate
    return None


def running_game_processes() -> list[str]:
    """Return the names of running Titanfall 2 processes."""
    names: list[str] = []
    try:
        TH32CS_SNAPPROCESS = 0x00000002
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snapshot = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snapshot in (0, INVALID_HANDLE_VALUE):
            return names
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
            targets = {"titanfall2.exe", "titanfall2_trial.exe"}
            while ok:
                exe = entry.szExeFile.lower()
                if exe in targets:
                    names.append(entry.szExeFile)
                ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snapshot)
    except OSError:
        pass
    return names


# --------------------------------------------------------------------------
# Elevated writes
# --------------------------------------------------------------------------

def is_admin() -> bool:
    """Return whether the current process has administrator rights."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def can_write(path: str | Path) -> bool:
    """Probe whether the file can be opened for updating in place."""
    try:
        with open(path, "r+b"):
            return True
    except OSError:
        return False


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", ctypes.c_ulong),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def _elevation_command() -> tuple[str, str]:
    """Return (exe, prefix_args) used to relaunch this app elevated."""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    if pyw.is_file():
        exe = pyw
    script = str(Path(__file__).resolve().parent / "app.py")
    return str(exe), subprocess.list2cmdline([script])


def _shell_execute_runas(exe: str, params: str, timeout_ms: int = 300000) -> int:
    """Launch the helper with ShellExecuteEx and return its process exit code."""
    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(sei)
    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SEE_MASK_NOASYNC = 0x00000100
    # Ask for a process handle so the helper's exit code can be read below.
    sei.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    sei.lpVerb = "runas"
    sei.lpFile = exe
    sei.lpParameters = params
    sei.nShow = 1  # SW_SHOWNORMAL
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.get_last_error()
        if err == 1223:  # ERROR_CANCELLED
            raise ElevationCancelled("Administrator permission was cancelled.")
        raise VisorError(f"Could not start the elevated helper (Windows error {err}).")
    if not sei.hProcess:
        raise VisorError("The elevated helper did not start.")
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        wait = k32.WaitForSingleObject(sei.hProcess, timeout_ms)
        if wait == 0x00000102:  # WAIT_TIMEOUT
            raise VisorError("The elevated helper timed out.")
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
        return int(code.value)
    finally:
        ctypes.WinDLL("kernel32").CloseHandle(sei.hProcess)


def _send_elevated_spec(spec: dict, tag: str) -> dict:
    """Exchange a temp spec/result pair with the elevated helper process.

    The helper reads the JSON spec and writes a sibling ``.result.json``; both
    files are removed in ``finally`` even when elevation is cancelled.
    """
    tmp = Path(tempfile.gettempdir()) / "VisorColourChanger"
    tmp.mkdir(parents=True, exist_ok=True)
    stamp = f"{os.getpid()}_{int(time.time() * 1000)}"
    spec_path = tmp / f"{tag}_{stamp}.json"
    result_path = tmp / f"{tag}_{stamp}.result.json"
    spec = dict(spec)
    spec["result_path"] = str(result_path)
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    try:
        exe, prefix = _elevation_command()
        args = [a for a in (prefix, "--elevated-apply", str(spec_path)) if a]
        params = subprocess.list2cmdline(args)
        code = _shell_execute_runas(exe, params)
        result: dict
        if result_path.exists():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                result = {"ok": code == 0}
        else:
            result = {
                "ok": code == 0,
                "error": "The elevated helper returned no result." if code else None,
            }
    finally:
        for path in (spec_path, result_path):
            try:
                path.unlink()
            except OSError:
                pass
    if not result.get("ok"):
        raise VisorError(result.get("error") or "The elevated write failed.")
    return result


def request_elevated_apply(dll_path: str | Path, patches: Iterable[Patch]) -> dict:
    """Ask the elevated helper to apply a patch list to Client.dll."""
    patches = list(patches)
    return _send_elevated_spec({
        "action": "apply",
        "dll_path": str(dll_path),
        "patches": [p.as_spec() for p in patches],
    }, "apply")


def request_elevated_restore(dll_path: str | Path, backup_path: str | Path) -> dict:
    """Ask the elevated helper to replace Client.dll with a backup copy."""
    return _send_elevated_spec({
        "action": "restore",
        "dll_path": str(dll_path),
        "source_path": str(backup_path),
    }, "restore")


def run_elevated_spec(spec_path: str | Path) -> int:
    """Entry point for the elevated helper process."""
    spec_path = Path(spec_path)
    result_path: Path | None = None
    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        result_path = Path(spec["result_path"])
        action = spec.get("action")
        if action == "apply":
            patches = [
                Patch(int(p["offset"]), bytes.fromhex(p["slot_old"]),
                      bytes.fromhex(p["slot_new"]), p.get("key", ""))
                for p in spec["patches"]
            ]
            apply_patches_direct(spec["dll_path"], patches)
        elif action == "restore":
            apply_restore_direct(spec["dll_path"], spec["source_path"])
        else:
            raise VisorError("Unknown elevated action.")
        result_path.write_text(json.dumps({"ok": True}), encoding="utf-8")
        return 0
    except Exception as exc:  # noqa: BLE001 - must report any failure to the UI
        log.exception("Elevated helper failed")
        if result_path is not None:
            try:
                result_path.write_text(
                    json.dumps({"ok": False, "error": str(exc)}), encoding="utf-8")
            except OSError:
                pass
        return 1


# --------------------------------------------------------------------------
# Restore
# --------------------------------------------------------------------------

def apply_restore_direct(dll_path: str | Path, source_path: str | Path) -> None:
    """Replace the whole Client.dll with a backup copy."""
    dst = Path(dll_path)
    src = Path(source_path)
    data = src.read_bytes()
    if not data:
        raise VisorError("That backup file is empty.")
    expected = hashlib.sha256(data).hexdigest()
    try:
        with open(dst, "r+b") as f:
            f.seek(0)
            f.write(data)
            f.truncate()
            f.flush()
            os.fsync(f.fileno())
    except OSError as exc:
        raise VisorError(f"Could not write Client.dll:\n{exc}") from exc
    actual = hashlib.sha256(dst.read_bytes()).hexdigest()
    if actual != expected:
        raise VisorError(
            "The restored file did not verify correctly. "
            "Try restoring again, or verify the game files through EA App."
        )


@dataclass
class RestoreResult:
    """Backup used for a restore, any safety backup, and elevation status."""

    source: Path
    safety: BackupInfo | None
    elevated: bool


def restore_backup(backup_path: str | Path,
                   dll_path: str | Path) -> RestoreResult:
    """Replace Client.dll with a validated backup, backing up the current file first."""
    backup_path = Path(backup_path)
    dll_path = Path(dll_path)
    if not dll_path.is_file():
        raise DllNotFoundError(f"Client.dll not found:\n{dll_path}")
    if not backup_path.is_file():
        raise VisorError("That backup file no longer exists.")
    # Make sure the backup is a readable, supported Client.dll before we
    # overwrite anything.
    parse_colours(backup_path.read_bytes())

    safety = create_backup(dll_path, f"Before restoring {backup_path.name}")
    elevated = False
    if can_write(dll_path):
        apply_restore_direct(dll_path, backup_path)
    else:
        if is_admin():
            raise VisorError(
                "Client.dll is not writable even with administrator rights.\n"
                "Close Titanfall 2 / the EA App and try again."
            )
        request_elevated_restore(dll_path, backup_path)
        elevated = True
    return RestoreResult(backup_path, safety, elevated)


# --------------------------------------------------------------------------
# High level operations
# --------------------------------------------------------------------------

@dataclass
class ApplyResult:
    """Patch count, automatic backup, and elevation status for an apply."""

    patches: int
    backup: BackupInfo | None
    elevated: bool


def apply_rgb_map(client: ClientFile,
                   target_rgb: dict[str, tuple[int, int, int]],
                   reason: str = "Before applying colours") -> ApplyResult:
    """Verify the loaded snapshot, back it up, then apply the colour patches."""
    patches = build_patches(client, target_rgb)
    if not patches:
        return ApplyResult(0, None, False)

    # Make sure the file is still the one we read.
    stat = client.path.stat()
    if stat.st_size != client.size or stat.st_mtime_ns != client.mtime_ns:
        raise FileChangedError(
            "Client.dll changed on disk since it was loaded (EA App update?).\n"
            "Reload the file and try again."
        )
    current = client.path.read_bytes()
    for patch in patches:
        if current[patch.offset:patch.offset + len(patch.slot_old)] != patch.slot_old:
            raise PatchConflictError(
                "The colour data no longer matches what was loaded. "
                "Reload the game file and try again."
            )

    backup = create_backup(client.path, reason)
    elevated = False
    if can_write(client.path):
        apply_patches_direct(client.path, patches)
    else:
        if is_admin():
            raise VisorError(
                "Client.dll is not writable even with administrator rights.\n"
                "Close Titanfall 2 / the EA App and try again."
            )
        request_elevated_apply(client.path, patches)
        elevated = True
    return ApplyResult(len(patches), backup, elevated)


def colours_from_backup(backup_path: str | Path) -> dict[str, tuple[int, int, int]]:
    """Return all colour values stored in a backup DLL."""
    data = Path(backup_path).read_bytes()
    entries = parse_colours(data)
    return {key: entry.rgb for key, entry in entries.items()}
