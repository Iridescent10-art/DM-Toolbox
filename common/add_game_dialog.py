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


class _DropZoneFrame(QFrame):
    """Interactive WinUI 3 Drag & Drop zone accepting folders, .exe, and .lnk files."""

    def __init__(self, on_path_dropped, is_dark: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._on_path_dropped = on_path_dropped
        self._is_dark = is_dark
        self._drag_hover = False
        self.setObjectName("AddGameDropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(112)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(6)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        pal = fluent_palette(is_dark)
        self.lbl_icon = QLabel(self)
        self.lbl_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_icon.setPixmap(fluent_pixmap("folder", pal["accent"], size=28, stroke=1.6))
        lay.addWidget(self.lbl_icon)

        self.lbl_main = QLabel("将游戏主文件夹、.exe 主程序或桌面快捷方式拖到此处", self)
        self.lbl_main.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_main.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {pal['text']}; background: transparent; border: none;")
        lay.addWidget(self.lbl_main)

        self.lbl_sub = QLabel("支持自动递归识别虚幻引擎 Binaries/Win64、Unity、bin/x64 真实游戏主程序（智能跳过启动器与崩溃进程）", self)
        self.lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sub.setWordWrap(True)
        self.lbl_sub.setStyleSheet(f"font-size: 11px; color: {'#B8B8B8' if is_dark else '#555555'}; background: transparent; border: none;")
        lay.addWidget(self.lbl_sub)

        self._refresh_style()

    def _refresh_style(self):
        pal = fluent_palette(self._is_dark)
        if self._drag_hover:
            bg = "rgba(96, 205, 255, 0.14)" if self._is_dark else "rgba(0, 103, 192, 0.08)"
            bd = pal["accent"]
        else:
            bg = "#2B2B2B" if self._is_dark else "#F8F8F8"
            bd = "#4A4A4A" if self._is_dark else "#CCCCCC"
        self.setStyleSheet(f"""
            QFrame#AddGameDropZone {{
                background-color: {bg};
                border: 1.5px dashed {bd};
                border-radius: 8px;
            }}
        """)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._drag_hover = True
            self._refresh_style()

    def dragLeaveEvent(self, event):
        self._drag_hover = False
        self._refresh_style()

    def dropEvent(self, event: QDropEvent):
        self._drag_hover = False
        self._refresh_style()
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local and self._on_path_dropped:
                self._on_path_dropped(local)
                event.acceptProposedAction()


class AddGameDialog(QDialog):
    """
    WinUI 3 Smart Add-Game Modal:
      1. Drag & drop folder / .exe / .lnk
      2. Pick game root folder -> auto-discover & rank main .exe candidates
      3. Pick running game process
      4. Pick .exe directly
    Sets `self.selected_exe_path` and `self.selected_game_name` on accept.
    """

    def __init__(
        self,
        is_dark: bool = True,
        initial_path: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.is_dark = is_dark
        self.selected_exe_path: Optional[str] = None
        self.selected_game_name: str = ""
        self._candidates: List[Dict[str, Any]] = []
        self._drag_pos: Optional[QPoint] = None

        self.setWindowTitle("添加游戏到游戏库")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(620)

        self._build_ui()
        if initial_path:
            self._inspect_path(initial_path)

    def showEvent(self, event):
        super().showEvent(event)
        animate_dialog_entrance(self, duration_ms=155)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 56:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def _build_ui(self):
        pal = fluent_palette(self.is_dark)
        sub_c = "#C6C6C6" if self.is_dark else "#555555"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)

        self._card = QFrame(self)
        self._card.setObjectName("AddGameRoot")
        outer.addWidget(self._card)

        lay = QVBoxLayout(self._card)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        ico = QLabel(self._card)
        ico.setPixmap(fluent_pixmap("add", pal["accent"], size=18, stroke=2.0))
        hdr.addWidget(ico)
        lbl_t = QLabel("添加本地游戏到游戏库", self._card)
        lbl_t.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {pal['text']};")
        hdr.addWidget(lbl_t)
        hdr.addStretch()
        btn_x = QPushButton(self._card)
        btn_x.setObjectName("TopCloseBtn")
        btn_x.setIcon(fluent_icon("close", sub_c, size=14))
        btn_x.setFixedSize(30, 30)
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.clicked.connect(self.reject)
        hdr.addWidget(btn_x)
        lay.addLayout(hdr)

        # Drag & Drop Zone
        self.drop_zone = _DropZoneFrame(self._inspect_path, is_dark=self.is_dark, parent=self._card)
        self.drop_zone.mousePressEvent = lambda _ev: self._pick_folder()
        lay.addWidget(self.drop_zone)

        # Three quick pick buttons (folder auto-find, running process, manual exe)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_pick_folder = QPushButton("选择游戏主文件夹（自动找 exe）", self._card)
        self.btn_pick_folder.setIcon(fluent_icon("folder", "#FFFFFF", size=14))
        self.btn_pick_folder.setFixedHeight(36)
        self.btn_pick_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_folder.setStyleSheet(fluent_button_qss("primary", self.is_dark))
        self.btn_pick_folder.clicked.connect(self._pick_folder)
        btn_row.addWidget(self.btn_pick_folder, 2)

        self.btn_pick_process = QPushButton("从运行中进程", self._card)
        self.btn_pick_process.setIcon(fluent_icon("monitor", pal["text"], size=14))
        self.btn_pick_process.setFixedHeight(36)
        self.btn_pick_process.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_process.setStyleSheet(fluent_button_qss("secondary", self.is_dark))
        self.btn_pick_process.clicked.connect(self._pick_process)
        btn_row.addWidget(self.btn_pick_process, 1)

        self.btn_pick_exe = QPushButton("手动选 .exe", self._card)
        self.btn_pick_exe.setIcon(fluent_icon("gamepad", pal["text"], size=14))
        self.btn_pick_exe.setFixedHeight(36)
        self.btn_pick_exe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_exe.setStyleSheet(fluent_button_qss("secondary", self.is_dark))
        self.btn_pick_exe.clicked.connect(self._pick_exe)
        btn_row.addWidget(self.btn_pick_exe, 1)

        lay.addLayout(btn_row)

        # Result Preview Panel
        self.result_card = QFrame(self._card)
        self.result_card.setObjectName("AddGameResultCard")
        rl = QVBoxLayout(self.result_card)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(8)

        self.lbl_detect_status = QLabel("请选择游戏主文件夹、拖入目录或从运行中的进程捕获", self.result_card)
        self.lbl_detect_status.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {sub_c};")
        self.lbl_detect_status.setWordWrap(True)
        rl.addWidget(self.lbl_detect_status)

        name_row = QHBoxLayout()
        name_row.setSpacing(10)
        lbl_nm = QLabel("游戏名称:", self.result_card)
        lbl_nm.setFixedWidth(74)
        lbl_nm.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {pal['text']};")
        name_row.addWidget(lbl_nm)
        self.edit_game_name = QLineEdit(self.result_card)
        self.edit_game_name.setPlaceholderText("自动识别游戏名称（可自定义修改）")
        name_row.addWidget(self.edit_game_name, 1)
        rl.addLayout(name_row)

        cand_row = QHBoxLayout()
        cand_row.setSpacing(10)
        lbl_cd = QLabel("识别主程序:", self.result_card)
        lbl_cd.setFixedWidth(74)
        lbl_cd.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {pal['text']};")
        cand_row.addWidget(lbl_cd)
        self.combo_candidates = QComboBox(self.result_card)
        self.combo_candidates.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_candidates.currentIndexChanged.connect(self._on_candidate_changed)
        cand_row.addWidget(self.combo_candidates, 1)
        rl.addLayout(cand_row)

        self.lbl_full_path = QLabel("", self.result_card)
        self.lbl_full_path.setStyleSheet(f"font-size: 11px; color: {sub_c};")
        self.lbl_full_path.setWordWrap(True)
        rl.addWidget(self.lbl_full_path)

        lay.addWidget(self.result_card)

        # Footer
        foot = QHBoxLayout()
        foot.addStretch()
        btn_cancel = QPushButton("取消", self._card)
        btn_cancel.setFixedHeight(34)
        btn_cancel.setMinimumWidth(82)
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.setStyleSheet(fluent_button_qss("secondary", self.is_dark))
        btn_cancel.clicked.connect(self.reject)
        foot.addWidget(btn_cancel)

        self.btn_confirm = QPushButton("添加到游戏库", self._card)
        self.btn_confirm.setIcon(fluent_icon("check", "#FFFFFF", size=14))
        self.btn_confirm.setFixedHeight(34)
        self.btn_confirm.setEnabled(False)
        self.btn_confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm.setStyleSheet(fluent_button_qss("primary", self.is_dark))
        self.btn_confirm.clicked.connect(self._on_confirm)
        foot.addWidget(self.btn_confirm)
        lay.addLayout(foot)

        self._card.setStyleSheet(
            fluent_controls_qss(self.is_dark) + f"""
            QFrame#AddGameRoot {{
                background-color: {pal['bg0']};
                border: 1px solid {pal['border_strong']};
                border-radius: 10px;
            }}
            QFrame#AddGameResultCard {{
                background-color: {'#2B2B2B' if self.is_dark else '#FFFFFF'};
                border: 1px solid {'#3A3A3A' if self.is_dark else '#E3E3E3'};
                border-radius: 8px;
            }}
            QPushButton#TopCloseBtn {{
                background: transparent;
                border: none;
                border-radius: 6px;
            }}
            QPushButton#TopCloseBtn:hover {{
                background-color: #C42B1C;
            }}
        """
        )

    def _pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "选择游戏主文件夹（自动查找主程序 .exe）")
        if folder:
            self._inspect_path(folder)

    def _pick_exe(self):
        exe, _ = QFileDialog.getOpenFileName(self, "手动选择游戏主程序", "", "可执行文件 (*.exe)")
        if exe:
            self._inspect_path(exe)

    def _pick_process(self):
        try:
            from common.process_picker_dialog import RunningProcessPickerDialog
            dlg = RunningProcessPickerDialog(parent=self, is_dark=self.is_dark)
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_exe_path:
                self._inspect_path(dlg.selected_exe_path)
        except Exception:
            pass

    def _inspect_path(self, path_str: str):
        best_exe, cands, gname = resolve_smart_game_path(path_str)
        self._candidates = cands
        self.combo_candidates.blockSignals(True)
        self.combo_candidates.clear()

        if cands:
            for c in cands[:12]:
                tags_str = f" [{' · '.join(c['tags'])}]" if c.get("tags") else ""
                label = f"{c['rel_path']}  ({c['size_mb']:.1f} MB){tags_str}"
                self.combo_candidates.addItem(label, c)
            self.combo_candidates.setCurrentIndex(0)
            self.edit_game_name.setText(gname)
            self.selected_exe_path = best_exe
            self.lbl_detect_status.setText(
                f"已自动识别主程序（共发现 {len(cands)} 个候选可执行文件，已按引擎与 DLSS 特征置顶最优项）"
                if len(cands) > 1
                else "已精准识别目标游戏主程序，可直接点击「添加到游戏库」"
            )
            self.lbl_detect_status.setStyleSheet(
                f"font-size: 12px; font-weight: 600; color: {'#6CCB5F' if self.is_dark else '#0F7B0F'};"
            )
            self.lbl_full_path.setText(f"主程序路径：{best_exe}")
            self.btn_confirm.setEnabled(True)
        else:
            self.selected_exe_path = None
            self.edit_game_name.setText(gname)
            self.lbl_detect_status.setText("未在该目录中检测到有效的游戏主程序 (.exe)，请尝试选择上一级主目录或手动指定 .exe")
            self.lbl_detect_status.setStyleSheet(
                f"font-size: 12px; font-weight: 600; color: {'#F87171' if self.is_dark else '#C42B1C'};"
            )
            self.lbl_full_path.setText("")
            self.btn_confirm.setEnabled(False)

        self.combo_candidates.blockSignals(False)

    def _on_candidate_changed(self, idx: int):
        data = self.combo_candidates.itemData(idx)
        if isinstance(data, dict) and data.get("exe_path"):
            self.selected_exe_path = data["exe_path"]
            self.lbl_full_path.setText(f"主程序路径：{self.selected_exe_path}")
            self.btn_confirm.setEnabled(True)

    def _on_confirm(self):
        if not self.selected_exe_path:
            return
        self.selected_game_name = self.edit_game_name.text().strip()
        self.accept()
