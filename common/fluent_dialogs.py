# -*- coding: utf-8 -*-
"""
Native Fluent secondary dialogs (qfluentwidgets MessageBoxBase), zero hand-written QSS.
  - AddGameDialog           : add a local game (drop zone / folder / running process / manual exe)
  - RunningProcessPickerDialog : task-manager style running-process picker
  - ModernRHIGuideDialog    : ReShade / RHI path assistant
Theme (dark/light) and the single accent colour are driven globally by qfluentwidgets.
"""

from __future__ import annotations

import os
import subprocess
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QHeaderView,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, ComboBox, FluentIcon as FIF, IndeterminateProgressBar,
    LineEdit, MessageBoxBase, PrimaryPushButton, ProgressBar, PushButton,
    SearchLineEdit, SimpleCardWidget, StrongBodyLabel, SubtitleLabel, TableWidget,
    isDarkTheme,
)


def _host_window(parent: Optional[QWidget]):
    w = None
    if parent is not None and hasattr(parent, "window"):
        try:
            w = parent.window()
        except Exception:
            w = None
    if w is not None:
        return w, None
    active = QApplication.activeWindow()
    if active is not None:
        return active, None
    host = QWidget()
    host.resize(960, 700)
    return host, host


class _FluentDropZone(SimpleCardWidget):
    """Drop target card accepting folders, .exe and .lnk files."""

    def __init__(self, on_path_dropped, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._on_path_dropped = on_path_dropped
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(104)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(6)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_main = StrongBodyLabel("将游戏主文件夹、.exe 主程序或桌面快捷方式拖到此处", self)
        self.lbl_main.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.lbl_main)
        self.lbl_sub = CaptionLabel("支持自动递归识别虚幻引擎 Binaries/Win64、Unity、bin/x64 真实游戏主程序", self)
        self.lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sub.setWordWrap(True)
        lay.addWidget(self.lbl_sub)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local and self._on_path_dropped:
                self._on_path_dropped(local)
                event.acceptProposedAction()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and hasattr(self, "on_click") and self.on_click:
            self.on_click()


class FrostedMessageBoxBase(MessageBoxBase):
    """
    Shared Fluent modal base (`MessageBoxBase` subclass) with wallpaper frosted-glass surface:
    - Rounded 12px `QPainterPath` clip + `WA_TranslucentBackground`
    - Aligned Gaussian-blurred active wallpaper crop relative to host window (cached, zero per-frame blur)
    - Translucent dark/light glass tint + 1px highlight border + `rgba(0, 0, 0, 0.45)` modal dimming mask
    - Layered translucent glass card/input tokens (zero opaque gray surfaces)
    """

    def __init__(self, parent=None, is_dark: Optional[bool] = None):
        super().__init__(parent)
        self._frosted_is_dark_hint = is_dark
        self._frosted_cache_key = None
        self._frosted_bg_pixmap = None

        self.widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.widget.setAutoFillBackground(False)
        self.widget.installEventFilter(self)

        # Modal dim backdrop & soft elevated shadow
        self.setMaskColor(QColor(0, 0, 0, 115))
        self.setShadowEffect(48, (0, 12), QColor(0, 0, 0, 140))

        self._apply_frosted_tokens()
        try:
            from common.dm_ui_core import DM_THEME_SIGNAL
            DM_THEME_SIGNAL.theme_changed.connect(self._on_frosted_theme_changed)
        except Exception:
            pass

    def _effective_is_dark(self) -> bool:
        try:
            return bool(isDarkTheme())
        except Exception:
            return True if self._frosted_is_dark_hint is None else bool(self._frosted_is_dark_hint)

    def _on_frosted_theme_changed(self, *_args) -> None:
        self._frosted_cache_key = None
        self._apply_frosted_tokens()
        self.widget.update()

    def _apply_frosted_tokens(self) -> None:
        dark = self._effective_is_dark()
        self.windowMask.setStyleSheet("background: rgba(0, 0, 0, 0.45);")
        if dark:
            card_bg = "rgba(255, 255, 255, 0.055)"
            card_border = "rgba(255, 255, 255, 0.09)"
            input_bg = "rgba(0, 0, 0, 0.28)"
            input_hover = "rgba(255, 255, 255, 0.20)"
            sep_col = "rgba(255, 255, 255, 0.10)"
            fg_col = "#F3F4F6"
        else:
            card_bg = "rgba(255, 255, 255, 0.58)"
            card_border = "rgba(0, 0, 0, 0.08)"
            input_bg = "rgba(255, 255, 255, 0.72)"
            input_hover = "rgba(0, 0, 0, 0.18)"
            sep_col = "rgba(0, 0, 0, 0.08)"
            fg_col = "#18181B"

        self.widget.setStyleSheet(
            f"QFrame#centerWidget {{ background: transparent; border: none; }}"
            f"QFrame#buttonGroup {{ background: transparent; border: none; }}"
            f"QFrame#centerWidget SimpleCardWidget, QFrame#centerWidget ElevatedCardWidget {{"
            f"  background-color: {card_bg}; border: 1px solid {card_border}; border-radius: 10px;"
            f"}}"
            f"QFrame#centerWidget LineEdit, QFrame#centerWidget SearchLineEdit, "
            f"QFrame#centerWidget ComboBox, QFrame#centerWidget TextBrowser, QFrame#centerWidget TableWidget {{"
            f"  background-color: {input_bg}; border: 1px solid {card_border}; border-radius: 6px; color: {fg_col};"
            f"}}"
            f"QFrame#centerWidget LineEdit:hover, QFrame#centerWidget ComboBox:hover {{"
            f"  border: 1px solid {input_hover};"
            f"}}"
            f"QFrame#centerWidget HorizontalSeparator {{"
            f"  background-color: {sep_col}; border: none; max-height: 1px;"
            f"}}"
        )

    def _ensure_frosted_pixmap(self):
        from common.wallpaper_manager import (
            compose_frosted_dialog_pixmap,
            get_cached_blurred_wallpaper_qimage,
            load_wallpaper_config,
            resolve_cached_image_path,
        )

        w, h = self.widget.width(), self.widget.height()
        if w <= 0 or h <= 0:
            return None
        try:
            dpr = float(self.widget.devicePixelRatioF() or 1.0)
        except Exception:
            dpr = 1.0

        dark = self._effective_is_dark()
        cfg = {}
        try:
            cfg = load_wallpaper_config("launcher")
        except Exception:
            cfg = {}
        enabled = bool(cfg.get("enabled", True))
        tint_dark = float(cfg.get("tint_opacity_dark", 0.60))
        tint_light = float(cfg.get("tint_opacity_light", 0.55))

        resolved = resolve_cached_image_path(str(cfg.get("cached_image_path", ""))) if enabled else None
        resolved_str = str(resolved) if (resolved and resolved.exists()) else ""

        host = self.parentWidget()
        host_w = host.width() if host is not None and host.width() > 0 else max(1200, w)
        host_h = host.height() if host is not None and host.height() > 0 else max(760, h)
        if host is not None:
            try:
                rel = self.widget.mapTo(host, QPoint(0, 0))
                crop_x, crop_y = rel.x(), rel.y()
            except Exception:
                crop_x = (host_w - w) // 2
                crop_y = (host_h - h) // 2
        else:
            crop_x = (host_w - w) // 2
            crop_y = (host_h - h) // 2

        key = (
            resolved_str,
            host_w,
            host_h,
            crop_x,
            crop_y,
            w,
            h,
            round(dpr, 2),
            dark,
            round(tint_dark, 3),
            round(tint_light, 3),
        )
        if key == self._frosted_cache_key and self._frosted_bg_pixmap is not None:
            return self._frosted_bg_pixmap

        blurred = get_cached_blurred_wallpaper_qimage(resolved, blur_radius=28) if resolved_str else None
        self._frosted_bg_pixmap = compose_frosted_dialog_pixmap(
            blurred_image=blurred,
            host_width=host_w,
            host_height=host_h,
            crop_x=crop_x,
            crop_y=crop_y,
            dialog_w=w,
            dialog_h=h,
            is_dark=dark,
            tint_dark=tint_dark,
            tint_light=tint_light,
            corner_radius=12.0,
            dpr=dpr,
        )
        self._frosted_cache_key = key
        return self._frosted_bg_pixmap

    def eventFilter(self, obj, event):
        if obj is getattr(self, "widget", None) and event.type() == QEvent.Type.Paint:
            pix = self._ensure_frosted_pixmap()
            if pix is not None and not pix.isNull():
                painter = QPainter(self.widget)
                painter.drawPixmap(0, 0, pix)
                painter.end()
                return True
        return super().eventFilter(obj, event)

    def closeEvent(self, event):
        try:
            from common.dm_ui_core import DM_THEME_SIGNAL
            DM_THEME_SIGNAL.theme_changed.disconnect(self._on_frosted_theme_changed)
        except Exception:
            pass
        super().closeEvent(event)


class RunningProcessPickerDialog(FrostedMessageBoxBase):
    """Lists running processes with a visible window; returns the chosen executable path."""

    def __init__(self, parent=None, is_dark: bool = True):
        host, owned = _host_window(parent)
        super().__init__(host)
        self._owned_host = owned
        self.is_dark = is_dark
        self._selected_path = ""
        self._all_rows: List[Dict[str, Any]] = []

        self.widget.setMinimumSize(780, 520)
        self.viewLayout.addWidget(SubtitleLabel("从运行中的进程添加游戏", self))
        tip = CaptionLabel("列出当前正在运行、且带可见窗口的程序；选中后会自动识别游戏目录并加入游戏库。", self)
        tip.setWordWrap(True)
        self.viewLayout.addWidget(tip)

        search_row = QHBoxLayout()
        self.edit_search = SearchLineEdit(self)
        self.edit_search.setPlaceholderText("搜索进程名或路径…")
        self.edit_search.textChanged.connect(self._populate)
        search_row.addWidget(self.edit_search, 1)
        btn_refresh = PushButton("刷新", self, FIF.SYNC)
        btn_refresh.clicked.connect(self._reload)
        search_row.addWidget(btn_refresh)
        self.viewLayout.addLayout(search_row)

        self.table = TableWidget(self)
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["进程", "PID", "可执行文件路径"])
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda *_: self._accept_selected())
        self.viewLayout.addWidget(self.table, 1)

        self.yesButton.setText("添加选中进程")
        self.cancelButton.setText("取消")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._accept_selected)
        self._reload()

    def _reload(self):
        try:
            from common.process_scanner import list_running_processes
            self._all_rows = list_running_processes()
        except Exception:
            self._all_rows = []
        self._populate()

    def _populate(self):
        keyword = (self.edit_search.text() or "").strip().lower()
        rows = self._all_rows
        if keyword:
            rows = [r for r in rows if keyword in r["name"].lower() or keyword in r["path"].lower()]
        self.table.setRowCount(0)
        for row in rows:
            idx = self.table.rowCount()
            self.table.insertRow(idx)
            path_item = QTableWidgetItem(row["path"])
            path_item.setData(Qt.ItemDataRole.UserRole, row["path"])
            for col, item in enumerate((QTableWidgetItem(row["name"]), QTableWidgetItem(str(row["pid"])), path_item)):
                self.table.setItem(idx, col, item)

    def _accept_selected(self):
        row = self.table.currentRow()
        if row < 0:
            return
        item = self.table.item(row, 2)
        if item is None:
            return
        self._selected_path = item.data(Qt.ItemDataRole.UserRole) or item.text()
        self.accept()

    def selected_path(self) -> str:
        return self._selected_path

    @property
    def selected_exe_path(self) -> str:
        return self._selected_path


class AddGameDialog(FrostedMessageBoxBase):
    """Smart add-game dialog. Sets `selected_exe_path` / `selected_game_name` on accept."""

    def __init__(self, is_dark: bool = True, initial_path: Optional[str] = None, parent: Optional[QWidget] = None):
        host, owned = _host_window(parent)
        super().__init__(host)
        self._owned_host = owned
        self.is_dark = is_dark
        self.selected_exe_path: Optional[str] = None
        self.selected_game_name: str = ""
        self._candidates: List[Dict[str, Any]] = []

        self.widget.setMinimumWidth(640)
        self.viewLayout.addWidget(SubtitleLabel("添加本地游戏到游戏库", self))

        self.drop_zone = _FluentDropZone(self._inspect_path, self)
        self.drop_zone.on_click = self._pick_folder
        self.viewLayout.addWidget(self.drop_zone)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_pick_folder = PrimaryPushButton("选择游戏主文件夹（自动找 exe）", self, FIF.FOLDER)
        self.btn_pick_folder.clicked.connect(self._pick_folder)
        btn_row.addWidget(self.btn_pick_folder, 2)
        self.btn_pick_process = PushButton("从运行中进程", self, FIF.APPLICATION)
        self.btn_pick_process.clicked.connect(self._pick_process)
        btn_row.addWidget(self.btn_pick_process, 1)
        self.btn_pick_exe = PushButton("手动选 .exe", self, FIF.GAME)
        self.btn_pick_exe.clicked.connect(self._pick_exe)
        btn_row.addWidget(self.btn_pick_exe, 1)
        self.viewLayout.addLayout(btn_row)

        self.result_card = SimpleCardWidget(self)
        rl = QVBoxLayout(self.result_card)
        rl.setContentsMargins(16, 14, 16, 14)
        rl.setSpacing(8)
        self.lbl_detect_status = StrongBodyLabel("请选择游戏主文件夹、拖入目录或从运行中的进程捕获", self.result_card)
        self.lbl_detect_status.setWordWrap(True)
        rl.addWidget(self.lbl_detect_status)

        name_row = QHBoxLayout()
        lbl_nm = BodyLabel("游戏名称:", self.result_card)
        lbl_nm.setFixedWidth(80)
        name_row.addWidget(lbl_nm)
        self.edit_game_name = LineEdit(self.result_card)
        self.edit_game_name.setPlaceholderText("自动识别游戏名称（可自定义修改）")
        name_row.addWidget(self.edit_game_name, 1)
        rl.addLayout(name_row)

        cand_row = QHBoxLayout()
        lbl_cd = BodyLabel("识别主程序:", self.result_card)
        lbl_cd.setFixedWidth(80)
        cand_row.addWidget(lbl_cd)
        self.combo_candidates = ComboBox(self.result_card)
        self.combo_candidates.setMinimumWidth(380)
        self.combo_candidates.currentIndexChanged.connect(self._on_candidate_changed)
        cand_row.addWidget(self.combo_candidates, 1)
        rl.addLayout(cand_row)

        self.lbl_full_path = CaptionLabel("", self.result_card)
        self.lbl_full_path.setWordWrap(True)
        rl.addWidget(self.lbl_full_path)
        self.viewLayout.addWidget(self.result_card)

        self.yesButton.setText("添加到游戏库")
        self.cancelButton.setText("取消")
        self.yesButton.setEnabled(False)
        self.btn_confirm = self.yesButton
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._on_confirm)

        if initial_path:
            self._inspect_path(initial_path)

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
            dlg = RunningProcessPickerDialog(parent=self, is_dark=self.is_dark)
            if dlg.exec() and dlg.selected_exe_path:
                self._inspect_path(dlg.selected_exe_path)
        except Exception:
            pass

    def _inspect_path(self, path_str: str):
        from common.add_game_dialog import resolve_smart_game_path
        best_exe, cands, gname = resolve_smart_game_path(path_str)
        self._candidates = cands
        self.combo_candidates.blockSignals(True)
        self.combo_candidates.clear()
        if cands:
            for c in cands[:12]:
                tags_str = f" [{' · '.join(c['tags'])}]" if c.get("tags") else ""
                label = f"{c['rel_path']}  ({c['size_mb']:.1f} MB){tags_str}"
                self.combo_candidates.addItem(label, userData=c)
            self.combo_candidates.setCurrentIndex(0)
            self.edit_game_name.setText(gname)
            self.selected_exe_path = best_exe
            self.lbl_detect_status.setText(
                f"已自动识别主程序（共发现 {len(cands)} 个候选可执行文件，已按引擎与 DLSS 特征置顶最优项）"
                if len(cands) > 1
                else "已精准识别目标游戏主程序，可直接点击「添加到游戏库」"
            )
            self.lbl_full_path.setText(f"主程序路径：{best_exe}")
            self.yesButton.setEnabled(True)
        else:
            self.selected_exe_path = None
            self.edit_game_name.setText(gname)
            self.lbl_detect_status.setText("未在该目录中检测到有效的游戏主程序 (.exe)，请尝试选择上一级主目录或手动指定 .exe")
            self.lbl_full_path.setText("")
            self.yesButton.setEnabled(False)
        self.combo_candidates.blockSignals(False)

    def _on_candidate_changed(self, idx: int):
        data = self.combo_candidates.itemData(idx)
        if isinstance(data, dict) and data.get("exe_path"):
            self.selected_exe_path = data["exe_path"]
            self.lbl_full_path.setText(f"主程序路径：{self.selected_exe_path}")
            self.yesButton.setEnabled(True)

    def _on_confirm(self):
        if not self.selected_exe_path:
            return
        self.selected_game_name = self.edit_game_name.text().strip()
        self.accept()


class ModernRHIGuideDialog(FrostedMessageBoxBase):
    """ReShade / RHI path navigation assistant (copy exe path / folder path / open explorer)."""

    def __init__(self, parent=None, game_info=None, rhi_installer=None, is_dark: bool = False):
        host, owned = _host_window(parent)
        super().__init__(host)
        self._owned_host = owned
        self.game = game_info
        self.rhi = rhi_installer
        self.is_dark = is_dark

        self.widget.setMinimumSize(760, 560)
        self.viewLayout.addWidget(SubtitleLabel("ReShade / RHI 模组底座安装与路径直达助手", self))
        sub = CaptionLabel("一键秒速定位游戏主程序，解决 Windows 文件选择框地址栏无法直接跳转 .exe 的问题", self)
        sub.setWordWrap(True)
        self.viewLayout.addWidget(sub)

        game_name = self.game.name if self.game else "未选择游戏"
        exe_path = self.game.exe_path if self.game else ""
        info = SimpleCardWidget(self)
        il = QVBoxLayout(info)
        il.setContentsMargins(16, 12, 16, 12)
        il.setSpacing(4)
        il.addWidget(StrongBodyLabel(f"当前目标游戏：{game_name}", info))
        lbl_path = CaptionLabel(f"主程序路径：{exe_path}", info)
        lbl_path.setWordWrap(True)
        il.addWidget(lbl_path)
        self.viewLayout.addWidget(info)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_copy_file = PrimaryPushButton("复制主程序完整路径 (推荐)", self, FIF.COPY)
        self.btn_copy_file.clicked.connect(self._copy_exe_path)
        row.addWidget(self.btn_copy_file)
        self.btn_copy_dir = PushButton("复制所在文件夹路径", self, FIF.FOLDER)
        self.btn_copy_dir.clicked.connect(self._copy_dir_path)
        row.addWidget(self.btn_copy_dir)
        self.btn_open_folder = PushButton("在资源管理器中打开", self, FIF.LINK)
        self.btn_open_folder.clicked.connect(self._open_in_explorer)
        row.addWidget(self.btn_open_folder)
        self.viewLayout.addLayout(row)

        guide = SimpleCardWidget(self)
        gl = QVBoxLayout(guide)
        gl.setContentsMargins(16, 14, 16, 14)
        gl.setSpacing(8)
        gl.addWidget(StrongBodyLabel("为什么在文件选择窗口顶部的地址栏粘贴会无法跳转？", guide))
        t1 = BodyLabel(
            "Windows 文件选择窗口最顶部的地址栏只接受“文件夹路径”。把带 .exe 文件名的完整路径粘贴到顶部，"
            "会被误当作文件夹而无法跳转。", guide)
        t1.setWordWrap(True)
        gl.addWidget(t1)
        gl.addWidget(StrongBodyLabel("正确跳转方法（任选其一）", guide))
        t2 = BodyLabel(
            "方法 1（推荐）：点击上方【复制主程序完整路径】，在 RHI 文件选择器最下方【文件名】框内按 Ctrl+V，回车即可精确选中。\n"
            "方法 2：点击【复制所在文件夹路径】，粘贴到窗口顶部【地址栏】回车进入文件夹，再双击游戏 exe。", guide)
        t2.setWordWrap(True)
        gl.addWidget(t2)
        gl.addWidget(StrongBodyLabel("RHI 安装关键注意", guide))
        t3 = BodyLabel(
            "选中游戏后，渲染 API 请按游戏选择 DirectX 11/12，并务必勾选【ReShade with full add-on support】。"
            "安装完毕进入游戏，按键盘【Home】键即可看到 RenoDX 插帧插件已激活。", guide)
        t3.setWordWrap(True)
        gl.addWidget(t3)
        self.viewLayout.addWidget(guide, 1)

        self.yesButton.setText("立即拉起 RHI 程序")
        self.cancelButton.setText("我知道了")
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._launch_rhi_action)

    def _copy_exe_path(self):
        if self.game and self.game.exe_path:
            QApplication.clipboard().setText(self.game.exe_path)
            self.btn_copy_file.setText("已复制主程序路径 (去底部【文件名】框粘贴)")
            QTimer.singleShot(2500, lambda: self.btn_copy_file.setText("复制主程序完整路径 (推荐)"))

    def _copy_dir_path(self):
        if self.game and self.game.target_dir:
            QApplication.clipboard().setText(self.game.target_dir)
            self.btn_copy_dir.setText("已复制文件夹路径 (去顶部【地址栏】粘贴)")
            QTimer.singleShot(2500, lambda: self.btn_copy_dir.setText("复制所在文件夹路径"))

    def _open_in_explorer(self):
        if self.game and self.game.exe_path and os.path.exists(self.game.exe_path):
            try:
                subprocess.Popen(f'explorer.exe /select,"{os.path.normpath(self.game.exe_path)}"')
            except Exception:
                try:
                    os.startfile(self.game.target_dir)
                except Exception:
                    pass
        elif self.game and self.game.target_dir and os.path.exists(self.game.target_dir):
            try:
                os.startfile(self.game.target_dir)
            except Exception:
                pass

    def _launch_rhi_action(self):
        self._copy_exe_path()
        if self.rhi:
            ok, msg = self.rhi.launch_rhi()
            if not ok:
                from common.dm_ui_core import ModernDialog
                ModernDialog.error(self, "启动 RHI 失败", msg, self.is_dark)
                return
        self.accept()


class DMDownloadProgressCard(SimpleCardWidget):
    """Reusable native Fluent inline download progress card with progress bar, speed, and cancel button."""

    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVisible(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.lbl_title = StrongBodyLabel("正在下载更新...", self)
        top.addWidget(self.lbl_title, 1)

        self.btn_cancel = PushButton("取消下载", self, FIF.CLOSE)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        top.addWidget(self.btn_cancel)
        lay.addLayout(top)

        self.lbl_stage = CaptionLabel("准备中...", self)
        self.lbl_stage.setWordWrap(True)
        lay.addWidget(self.lbl_stage)

        bar_row = QHBoxLayout()
        bar_row.setSpacing(10)
        self.bar_det = ProgressBar(self)
        self.bar_det.setRange(0, 100)
        self.bar_det.setValue(0)
        self.bar_det.setVisible(False)
        bar_row.addWidget(self.bar_det, 1)

        self.bar_indet = IndeterminateProgressBar(self)
        self.bar_indet.stop()
        bar_row.addWidget(self.bar_indet, 1)

        self.lbl_percent = StrongBodyLabel("...", self)
        self.lbl_percent.setMinimumWidth(48)
        self.lbl_percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bar_row.addWidget(self.lbl_percent)
        lay.addLayout(bar_row)

        self.lbl_detail = CaptionLabel("正在连接服务器...", self)
        self.lbl_detail.setWordWrap(True)
        lay.addWidget(self.lbl_detail)

    def _on_cancel_clicked(self) -> None:
        self.mark_cancelling()
        self.cancelled.emit()

    def start_task(self, title: str, stage: str = "正在准备...") -> None:
        self.lbl_title.setText(title)
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.setText("取消下载")
        self.set_indeterminate(stage, "正在连接下载服务器...")
        self.setVisible(True)

    def set_indeterminate(self, stage: str, detail: str = "") -> None:
        self.bar_det.setVisible(False)
        self.bar_indet.setVisible(True)
        self.bar_indet.start()
        self.lbl_percent.setText("...")
        if stage:
            self.lbl_stage.setText(stage)
        if detail is not None:
            self.lbl_detail.setText(detail)

    def set_progress(
        self,
        downloaded: int,
        total: int,
        speed_bps: float,
        stage: Optional[str] = None,
    ) -> None:
        from common.addon_updater_core import format_download_progress
        pct, detail = format_download_progress(downloaded, total, speed_bps)
        if stage is not None:
            self.lbl_stage.setText(stage)
        if total and total > 0:
            self.bar_indet.stop()
            self.bar_indet.setVisible(False)
            self.bar_det.setVisible(True)
            self.bar_det.setValue(pct)
            self.lbl_percent.setText(f"{pct}%")
        else:
            self.bar_det.setVisible(False)
            self.bar_indet.setVisible(True)
            self.bar_indet.start()
            self.lbl_percent.setText("...")
        self.lbl_detail.setText(detail)

    def mark_cancelling(self) -> None:
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setText("正在取消...")
        self.lbl_stage.setText("正在取消下载并清理临时文件...")

    def finish_task(self, hide: bool = True) -> None:
        self.bar_indet.stop()
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.setText("取消下载")
        if hide:
            self.setVisible(False)
