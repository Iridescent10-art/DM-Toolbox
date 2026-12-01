# -*- coding: utf-8 -*-
"""
Smart Game Addition Dialog & Root-Folder Automatic Main EXE Resolver.
=====================================================================
Inspired by zeXPro's effortless game onboarding (drag folder / pick root folder
with automatic main EXE discovery / pick running process / pick EXE) styled in
DLSS Swapper's WinUI 3 ContentDialog language.
"""

from __future__ import annotations

import os
import re
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from common.fluent_icons import (
    animate_dialog_entrance, fluent_button_qss, fluent_controls_qss,
    fluent_icon, fluent_palette, fluent_pixmap,
)


# Directories that never contain a game's actual main executable
_IGNORED_DIRS = {
    "__pycache__", "_commonredist", "redist", "redistributable", "redistributables",
    "directx", "dotnet", "vcredist", "installer", "installers", "support",
    "easyanticheat", "easyanticheat_eos", "battleye", "gameguard", "nprotect",
    "crashreport", "crashreporter", "thirdparty", "prerequisites", "extras",
    "sdk", "tools", "docs", "documentation", "manuals", "soundtrack", "artbook",
    "_zexpro_backup", "backup",
}

# Executable name substrings that belong to helpers, crash handlers, or installers
_EXCLUDED_EXE_KEYWORDS = (
    "unins", "uninstall", "setup", "install", "vcredist", "dxsetup", "dotnet",
    "crashreport", "crashhandler", "crashsender", "crashsight", "bugsplat",
    "bssndrpt", "werfault", "unrealcefsubprocess", "cefprocess", "webhelper",
    "easyanticheat", "battleye", "beservice", "beclient", "anticheat",
    "activationui", "cleanup", "touchup", "redist", "vc_redist", "physx",
    "directx", "oalinst", "openal", "ffmpeg", "ffprobe", "7z", "winrar",
    "updater", "autoupdate", "patcher", "repair", "diagnostic", "sysinfo",
    "modmanager", "rhi-setup", "rhi.exe", "reshade", "epicwebhelper",
    "steamwebhelper", "ealink", "eaapp", "upc.exe", "ubisoftconnect",
    "socialclubhelper", "rockstar", "rgsc", "subprocess", "helper",
)

_SOFT_PENALTY_KEYWORDS = (
    "launcher", "prelauncher", "bootstrap", "bootstrapper", "config",
    "settings", "benchmark", "editor", "server", "dedicated", "tool",
    "mod", "viewer", "compiler", "shader", "test", "console",
)


def _detect_pe_arch(exe_path: str) -> str:
    """Fast 0.1ms PE header check returning 'x64', 'x86', or ''."""
    try:
        with open(exe_path, "rb") as f:
            mz = f.read(64)
            if len(mz) < 64 or mz[:2] != b"MZ":
                return ""
            pe_off = struct.unpack_from("<I", mz, 60)[0]
            f.seek(pe_off)
            pe_hdr = f.read(6)
            if len(pe_hdr) < 6 or pe_hdr[:4] != b"PE\x00\x00":
                return ""
            machine = struct.unpack_from("<H", pe_hdr, 4)[0]
            if machine == 0x8664:
                return "x64"
            if machine == 0x014C:
                return "x86"
            if machine == 0xAA64:
                return "ARM64"
    except Exception:
        pass
    return ""


def resolve_shortcut_target(lnk_path: str) -> Optional[str]:
    """Resolve a Windows .lnk shortcut to its target file/folder path."""
    if not lnk_path or not lnk_path.lower().endswith(".lnk"):
        return lnk_path
    try:
        import subprocess
        script = (
            "$sh = New-Object -ComObject WScript.Shell; "
            f"$s = $sh.CreateShortcut('{lnk_path.replace(chr(39), chr(39)*2)}'); "
            "Write-Output $s.TargetPath"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=4,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        target = (res.stdout or "").strip()
        if target and os.path.exists(target):
            return target
    except Exception:
        pass
    return None


def _normalize_tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", (text or "").lower()) if len(t) >= 2}


def find_game_exe_candidates(folder_path: str, max_depth: int = 4) -> List[Dict[str, Any]]:
    """
    Scan a game's root folder and rank plausible main game executables.
    Handles Unreal Engine (Binaries/Win64/*-Win64-Shipping.exe), Unity (*_Data + UnityPlayer.dll),
    REDengine (bin/x64), Rockstar, RE Engine, and standard root-level games.
    """
    root = Path(folder_path)
    if not root.is_dir():
        return []

    root_name = root.name
    root_tokens = _normalize_tokens(root_name)
    candidates: List[Dict[str, Any]] = []
    root_depth = len(root.parts)

    for dirpath, dirnames, filenames in os.walk(root):
        cur_p = Path(dirpath)
        depth = len(cur_p.parts) - root_depth

        # Prune irrelevant directories in-place
        dirnames[:] = [
            d for d in dirnames
            if d.lower() not in _IGNORED_DIRS
            and not d.startswith(".")
            and not d.lower().startswith("_zexpro")
        ]
        if depth >= max_depth:
            dirnames[:] = []

        lower_files = {fn.lower() for fn in filenames}
        lower_dirs = {d.lower() for d in dirnames}
        exes = [fn for fn in filenames if fn.lower().endswith(".exe")]
        if not exes:
            continue

        # Detect engine / upscaler DLL signals in this directory
        dir_tags: List[str] = []
        has_dlss = any(k in lower_files for k in ("nvngx_dlss.dll", "nvngx_dlssg.dll", "sl.interposer.dll", "sl.dlss_g.dll"))
        has_unity = "unityplayer.dll" in lower_files
        has_gfx_dll = any(
            k in lower_files
            for k in ("amd_ags_x64.dll", "libxess.dll", "ffx_fsr2_api_x64.dll", "d3d12core.dll", "vulkan-1.dll", "bink2w64.dll", "oo2core_9_win64.dll")
        )
        if has_dlss:
            dir_tags.append("DLSS")
        if has_unity:
            dir_tags.append("Unity")

        rel_dir_lower = str(cur_p.relative_to(root)).lower() if cur_p != root else ""
        in_ue_win64 = ("binaries" in rel_dir_lower and "win64" in rel_dir_lower)
        in_bin_x64 = any(seg in rel_dir_lower for seg in ("bin\\x64", "bin/x64", "\\x64", "/x64", "win64"))

        for fn in exes:
            fn_l = fn.lower()
            stem_l = Path(fn).stem.lower()
            if any(bad in fn_l for bad in _EXCLUDED_EXE_KEYWORDS):
                continue

            full_p = cur_p / fn
            try:
                size_bytes = full_p.stat().st_size
            except OSError:
                continue
            if size_bytes < 40 * 1024:  # Skip tiny <40KB stubs
                continue

            size_mb = size_bytes / (1024.0 * 1024.0)
            arch = _detect_pe_arch(str(full_p))
            score = 0.0
            tags = list(dir_tags)

            # 1. Unreal Engine Shipping executable (gold standard)
            if fn_l.endswith("-win64-shipping.exe") or fn_l.endswith("-wingdk-shipping.exe"):
                score += 75
                tags.insert(0, "UE Shipping")
            elif in_ue_win64 and "shipping" in fn_l:
                score += 65
                tags.insert(0, "UE Shipping")
            elif in_ue_win64:
                score += 30
                tags.insert(0, "UE Win64")

            # 2. Unity sibling <Game>_Data directory
            if f"{stem_l}_data" in lower_dirs:
                score += 55
                if "Unity" not in tags:
                    tags.insert(0, "Unity")

            # 3. Graphics / upscaler DLL co-location
            if has_dlss:
                score += 42
            if has_unity:
                score += 25
            if has_gfx_dll:
                score += 18

            # 4. Architecture & common bin/x64 paths
            if arch == "x64":
                score += 15
                tags.append("x64")
            elif arch == "x86":
                tags.append("x86")
            if in_bin_x64 and not in_ue_win64:
                score += 12

            # 5. Executable size heuristic (real game binaries are usually > 5MB, UE shipping > 40MB)
            if size_mb >= 50:
                score += 28
            elif size_mb >= 15:
                score += 22
            elif size_mb >= 4:
                score += 14
            elif size_mb >= 1:
                score += 6
            else:
                score -= 15

            # 6. Name similarity with root folder
            exe_tokens = _normalize_tokens(stem_l.replace("-win64-shipping", ""))
            if root_tokens and exe_tokens and (root_tokens & exe_tokens):
                score += 22
            elif stem_l and root_name.lower().replace(" ", "") in stem_l.replace(" ", ""):
                score += 22

            # 7. Prefer shallower depth slightly unless UE Shipping
            if depth == 0 and not in_ue_win64:
                score += 6

            # 8. Soft penalties for launchers / editors / tools
            if any(pen in fn_l for pen in _SOFT_PENALTY_KEYWORDS):
                score -= 42

            rel_path = str(full_p.relative_to(root))
            candidates.append({
                "exe_path": str(full_p),
                "rel_path": rel_path,
                "name": root_name,
                "exe_name": fn,
                "score": round(score, 1),
                "size_mb": round(size_mb, 1),
                "arch": arch or "x64",
                "tags": tags[:4],
            })

    candidates.sort(key=lambda x: (x["score"], x["size_mb"]), reverse=True)
    return candidates


def resolve_smart_game_path(path_str: str) -> Tuple[Optional[str], List[Dict[str, Any]], str]:
    """
    Resolve any dropped/picked path (folder, .exe, or .lnk shortcut) into:
      (best_exe_path, candidates_list, suggested_game_name)
    """
    if not path_str:
        return None, [], ""
    resolved = resolve_shortcut_target(path_str) if path_str.lower().endswith(".lnk") else path_str
    if not resolved or not os.path.exists(resolved):
        return None, [], ""

    p = Path(resolved)
    if p.is_file() and p.suffix.lower() == ".exe":
        # Infer clean game name from parent folder (skipping Binaries/Win64/x64)
        name_p = p.parent
        for _ in range(3):
            if name_p.name.lower() in ("win64", "win32", "x64", "x86", "bin", "binaries", "shipping", "game"):
                if name_p.parent and name_p.parent != name_p:
                    name_p = name_p.parent
            else:
                break
        gname = name_p.name or p.stem
        size_mb = round(p.stat().st_size / (1024.0 * 1024.0), 1)
        arch = _detect_pe_arch(str(p)) or "x64"
        cand = {
            "exe_path": str(p),
            "rel_path": p.name,
            "name": gname,
            "exe_name": p.name,
            "score": 100.0,
            "size_mb": size_mb,
            "arch": arch,
            "tags": [arch],
        }
        return str(p), [cand], gname

    if p.is_dir():
        cands = find_game_exe_candidates(str(p))
        if cands:
            return cands[0]["exe_path"], cands, p.name
        return None, [], p.name

    return None, [], ""


# Native Fluent implementation lives in common/fluent_dialogs.py (kept importable from here)
from common.fluent_dialogs import AddGameDialog  # noqa: E402,F401
