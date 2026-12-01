# -*- coding: utf-8 -*-
"""
DLSS 5 Neural Reconstruction Plugin - Standalone One-Click Injector UI.
========================================================================
Implements the user requirements:
1. One-click injection of DLSS 5 plugin from Desktop (or local assets).
2. Shared Game Recognition (GameCacheManager & GameScanner) from App 2 (app2_mfg).
3. Shared ReShade / RHI installer & guide modal from App 2 (app2_mfg).
4. DLSS 5 injection with automatic coexistence hand-off for Mode A/B/C/D frame generation
   (see apps/app2_mfg/core/coexistence.py); the injector never steals another mode's proxy slot.
5. Fluent Modern Qt 6 UI with full DM Design System alignment (DWM round corners, dark/light theme).
"""

import os
import sys
import json
import shutil
import subprocess
import threading
import re
from pathlib import Path
from typing import Optional, List, Dict, Any

from PySide6.QtCore import Qt, QTimer, Signal, QThread, QObject
from PySide6.QtGui import QIcon, QFont, QPixmap, QColor, QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QScrollArea, QComboBox, QLineEdit,
    QFileDialog, QRadioButton, QButtonGroup, QSizePolicy,
    QCheckBox, QSpacerItem, QDialog, QStackedWidget
)

# Root directory resolution
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

APP2_DIR = ROOT_DIR / "apps" / "app2_mfg"
if str(APP2_DIR) not in sys.path:
    sys.path.insert(0, str(APP2_DIR))

# Import Design System Core SDK
from dm_ui_core import (
    DMBaseWindow, DMCardFrame, DMFooterBar, DMSizeGrip,
    DMThemeManager, ModernDialog, apply_dm_window_frame,
    get_global_theme, set_global_theme,
    SCROLLBAR_LIGHT_QSS, SCROLLBAR_DARK_QSS
)
from common.fluent_icons import FluentNavRail, fluent_icon, fluent_palette
from common.game_library_widget import (
    DLSSSwapperGameLibraryWidget,
    DLSSSwapperGamePickerDialog,
    GamePosterThumbnail,
)
from common.game_detail_dialog import GameDetailInjectDialog

# Import Shared Game Recognition and RHI from App 2
from apps.app2_mfg.core.game_cache import GameCacheManager
from apps.app2_mfg.core.scanner import GameScanner
from apps.app2_mfg.core.models import GameInfo, QualificationStatus
from apps.app2_mfg.core.rhi_installer import RHIInstaller
from apps.app2_mfg.gui_qt import ModernRHIGuideDialog

# Import DLSS 5 Injector Engine
from apps.app6_dlss5.engine.injector import (
    DLSS5Injector, check_game_dlss5_status,
    scan_plugin_source_assets, get_plugin_source_dir,
    DLSS5_PROXY_SLOTS, DEFAULT_PROXY_SLOT,
    detect_game_render_api, ALL_DLSS5_PROXY_NAMES,
    DLSS5DelayedInjector
)
from apps.app6_dlss5.engine.updater import (
    DLSS5ModelUpdater, DLSS5_CHANNEL_SPECS,
    check_lecram_fg_runtime_status, ensure_lecram_fg_runtime,
)
from apps.app6_dlss5.engine.patches import (
    REFRAMEWORK_GAMES, detect_re_engine_game, get_reframework_status,
    install_reframework, uninstall_reframework,
    get_file_patch_status, install_file_patch, uninstall_file_patch,
    get_ace_sign_status, sign_proxy_dlls_for_ace, restore_signed_proxy_dlls,
)
from common.app_updater import MIRROR_SOURCES, MirrorSpeedTestWorker
from common.addon_updater_core import (
    CANCELLED_ERROR_MSG,
    DownloadCancelToken,
    DownloadSpeedTracker,
    call_with_optional_cancel,
    format_download_progress,
)
from common.config_manager import get_real_gpu_info
from common.ui_theme import ModernProgressDialog


def _soft_wrap_path(text: str) -> str:
    """
    Insert zero-width spaces after path separators so a long Windows path can
    wrap inside a QLabel instead of forcing the whole window wider.
    """
    return text.replace("\\", "\\\u200b")



class DLSS5UpdaterSignals(QObject):
    catalog_ready = Signal(str, bool, list, str)
    download_progress = Signal(str, int, int, float)
    download_done = Signal(str, bool, str)
    lecram_rt_progress = Signal(str, int, int, float)
    lecram_rt_done = Signal(bool, str)
    refw_progress = Signal(int, int, float)
    refw_done = Signal(bool, str)


class DLSS5MonitorWorker(QThread):
    sig_status = Signal(str, str)
    sig_finished = Signal(bool, str)

    def __init__(self, exe_name: str, dll_path: str, parent=None):
        super().__init__(parent)
        self.exe_name = exe_name
        self.dll_path = dll_path
        self._stop_requested = False

    def stop(self):
        self._stop_requested = True

    def run(self):
        def log_cb(msg):
            self.sig_status.emit(msg, "#0284c7")

        ok, msg = DLSS5DelayedInjector.monitor_and_inject(
            exe_name=self.exe_name,
            dll_path=self.dll_path,
            timeout_sec=300,
            settle_delay=3.5,
            stop_check=lambda: self._stop_requested,
            log_callback=log_cb
        )
        self.sig_finished.emit(ok, msg)


class DLSS5MainWindow(DMBaseWindow):

    """
    Main Application Window for DLSS 5 Standalone One-Click Injection.
    """

    def __init__(self):
        super().__init__(
            title="DM工具箱 - DLSS 5 插件一键注入",
            width=1120,
            height=820,
            icon_filename="dlss5_icon.ico"
        )
        self.subapp_id = "app6_dlss5" 

        # Shared backend helpers from App 2
        self.rhi = RHIInstaller()
        self.scanner = GameScanner()
        self.gpu_info = get_real_gpu_info()
        self.model_updater = DLSS5ModelUpdater()

        self.games_list: List[GameInfo] = []
        self.selected_game: Optional[GameInfo] = None
        self.active_source_dir: Path = get_plugin_source_dir()
        self.monitor_worker: Optional[DLSS5MonitorWorker] = None
        self._active_progress_dlg: Optional[ModernProgressDialog] = None
        self._active_cancel_token: Optional[DownloadCancelToken] = None
        self._remote_catalogs: Dict[str, List[Dict[str, Any]]] = {}
        self.best_mirror_id: str = "auto"
        self.mirror_speed_results: Dict[str, Any] = {}
        self.updater_signals = DLSS5UpdaterSignals(self)
        self.updater_signals.catalog_ready.connect(self._on_dlss5_catalog_ready)
        self.updater_signals.download_progress.connect(self._on_dlss5_download_progress)
        self.updater_signals.download_done.connect(self._on_dlss5_download_done)
        self.updater_signals.lecram_rt_progress.connect(self._on_lecram_rt_progress)
        self.updater_signals.lecram_rt_done.connect(self._on_lecram_rt_done)
        self.updater_signals.refw_progress.connect(self._on_refw_progress)
        self.updater_signals.refw_done.connect(self._on_refw_done)

        # Build UI layout
        self._init_ui()

        # Initial data loading
        self._load_cached_games()
        self._refresh_plugin_assets()
        self._refresh_addon_version_combo()
        self._refresh_nr50_version_combo()
        self._refresh_lecram_fg_runtime_ui()
        self._refresh_patches_status_ui()
        self._update_all_states()

        if os.environ.get("DM_DISABLE_AUTO_SCAN") != "1":
            self.start_mirror_speed_test()
            QTimer.singleShot(2000, self._check_all_dlss5_updates_silent)

        # Real-time game sync timer (syncs with App 2 mfg_game_cache.json every 1.2s)
        self.game_sync_timer = QTimer(self)
        self.game_sync_timer.setInterval(1200)
        self.game_sync_timer.timeout.connect(self._sync_selected_game_from_cache)
        self.game_sync_timer.start()

    def changeEvent(self, event):
        if event.type() == event.Type.ActivationChange and self.isActiveWindow():
            self._sync_selected_game_from_cache()
        super().changeEvent(event)

    def _sync_selected_game_from_cache(self):
        """Silently syncs currently selected game from GameCacheManager if changed externally (e.g. by App 2)."""
        try:
            cache = GameCacheManager.load_cache()
            last_exe = cache.get("last_selected_exe")
            if not last_exe:
                return

            if self.selected_game and hasattr(self.selected_game, "exe_path") and self.selected_game.exe_path.lower() == last_exe.lower():
                return

            for i in range(self.combo_games.count()):
                item = self.combo_games.itemData(i)
                if item and hasattr(item, "exe_path") and item.exe_path.lower() == last_exe.lower():
                    if self.combo_games.currentIndex() != i:
                        self.combo_games.blockSignals(True)
                        self.combo_games.setCurrentIndex(i)
                        self.selected_game = item
                        self._update_selected_game_display()
                        self._update_status_card()
                        self.combo_games.blockSignals(False)
                    return

            self._load_cached_games()
        except Exception:
            pass

    def apply_theme(self):
        super().apply_theme()
        if hasattr(self, "card_game"):
            self._apply_theme_styles(self.is_dark_mode)
        try:
            from common.ui_theme import apply_glass_controls, apply_page_surface
            card_op = max(0.50, float(getattr(self, "wallpaper_config", {}).get("card_opacity", 0.86)))
            apply_page_surface(self.scroll.widget(), self.is_dark_mode, card_op)
            apply_glass_controls(self, self.is_dark_mode)
        except Exception:
            pass

    def _init_ui(self):
        is_dark = get_global_theme() == "dark"

        # -------------------------------------------------------------
        # DLSS Swapper Style Shell: Collapsible WinUI 3 FluentNavRail + Main Stack
        #   Page 0 (Default): Full Flat Game Library Poster Wall
        #   Page 1 (Advanced): DLSS 5 Cloud Models, Source Dir & Patches
        # -------------------------------------------------------------
        shell_row = QHBoxLayout()
        shell_row.setContentsMargins(0, 0, 0, 0)
        shell_row.setSpacing(0)

        self.nav_rail = FluentNavRail(is_dark=is_dark, expanded=False, parent=self)
        self.btn_nav_library = self.nav_rail.add_item("gamepad", "游戏库", 0, footer=False)
        self.btn_nav_advanced = self.nav_rail.add_item("sliders", "高级设置与模型", 1, footer=True)
        self.nav_rail.item_selected.connect(self.switch_main_view)
        shell_row.addWidget(self.nav_rail, 0)

        self.main_stack = QStackedWidget(self)
        self.main_stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")

        # ---- Page 0: Full-Window Flat DLSS Swapper Poster Wall ----
        self.library_page = QFrame(self)
        self.library_page.setObjectName("DLSS5LibraryPage")
        lib_page_l = QVBoxLayout(self.library_page)
        lib_page_l.setContentsMargins(16, 12, 16, 10)
        lib_page_l.setSpacing(0)

        self.game_library_widget = DLSSSwapperGameLibraryWidget(
            mode="dlss5",
            compact_mode=False,
            show_action_buttons=True,
            is_dark=is_dark,
            parent=self.library_page,
        )
        self.game_library_widget.game_selected.connect(self._on_library_game_clicked)
        self.game_library_widget.rescan_requested.connect(self._rescan_games_action)
        self.game_library_widget.add_manual_requested.connect(self._add_custom_game_action)
        self.game_library_widget.path_dropped.connect(lambda p: self._add_custom_game_action(initial_path=p))
        self.game_library_widget.add_process_requested.connect(self._add_from_process_action)
        self.game_library_widget.library_changed.connect(self._on_library_metadata_changed)
        lib_page_l.addWidget(self.game_library_widget, 1)
        self.main_stack.addWidget(self.library_page)

        # ---- Page 1: Advanced Config, Cloud Model Updater & Patches ----
        scroll = QScrollArea(self)
        scroll.setObjectName("DLSS5ScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setStyleSheet(SCROLLBAR_DARK_QSS if is_dark else SCROLLBAR_LIGHT_QSS)
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setStyleSheet("background: transparent;")
        self.scroll = scroll

        container = QWidget()
        container.setObjectName("DLSS5ScrollContainer")
        container.setAutoFillBackground(False)
        container.setStyleSheet("background: transparent;")
        self.container = container
        self.content_layout = QVBoxLayout(container)
        self.content_layout.setContentsMargins(6, 4, 16, 12)
        self.content_layout.setSpacing(14)
        scroll.setWidget(container)
        self.main_stack.addWidget(scroll)

        shell_row.addWidget(self.main_stack, 1)
        self.body_layout.addLayout(shell_row, 1)

        # Top banner with DLSS 5 logo and GPU badge
        banner_layout = QHBoxLayout()
        banner_layout.setContentsMargins(4, 0, 4, 4)
        banner_layout.setSpacing(14)

        icon_lbl = QLabel()
        icon_path = ROOT_DIR / "common" / "assets" / "dlss5_icon.png"
        if not icon_path.exists():
            icon_path = ROOT_DIR / "common" / "assets" / "dlss_icon.png"
        if icon_path.exists():
            pix = QPixmap(str(icon_path)).scaled(42, 42, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            icon_lbl.setPixmap(pix)
        banner_layout.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        lbl_head = QLabel("DLSS 5 插件一键注入 (神经网络渲染与画质重构)")
        lbl_head.setObjectName("dlss5_head_title")
        lbl_head.setFont(QFont("Microsoft YaHei UI", 13, QFont.Weight.Bold))
        lbl_head.setWordWrap(True)

        lbl_sub = QLabel("搭载 DLSS5 NR v15.3.0 扩展底座 (模式 B 默认) / SF PLUS 4.2.0 原生底座 (模式 A) / GITC Uplift 全 API 底座 (模式 C) · 共用二号软件游戏库与 RHI 底座 · 自动兼容多帧生成共存")
        lbl_sub.setObjectName("dlss5_sub_title")
        lbl_sub.setFont(QFont("Microsoft YaHei UI", 9))
        lbl_sub.setWordWrap(True)
        lbl_sub.setMinimumWidth(0)
        title_col.addWidget(lbl_head)
        title_col.addWidget(lbl_sub)
        banner_layout.addLayout(title_col, 1)

        # GPU badge
        self.lbl_gpu_badge = QLabel()
        self.lbl_gpu_badge.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        self.lbl_gpu_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        gpu_name = self.gpu_info.get("gpu_name", "NVIDIA RTX")
        short_gpu = gpu_name.replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")
        self.lbl_gpu_badge.setText(short_gpu)
        self.lbl_gpu_badge.setToolTip(f"物理显卡: {gpu_name}")
        self.lbl_gpu_badge.setMaximumWidth(260)
        self.lbl_gpu_badge.setFixedHeight(34)
        self.lbl_gpu_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.lbl_gpu_badge.setStyleSheet("""
            QLabel {
                background: rgba(143, 227, 176, 0.15);
                color: #2e7d32;
                border: 1px solid rgba(143, 227, 176, 0.5);
                border-radius: 8px;
                padding: 6px 14px;
            }
        """)
        banner_layout.addWidget(self.lbl_gpu_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.content_layout.addLayout(banner_layout)

        # -------------------------------------------------------------
        # Card 1: 🎮 游戏选择与海报库 (DLSS Swapper 模式 · 共用二号软件多帧生成)
        # -------------------------------------------------------------
        self.card_game = DMCardFrame()
        card_game_layout = self.card_game.card_layout
        card_game_layout.setContentsMargins(18, 16, 18, 16)
        card_game_layout.setSpacing(12)

        card_game_header = QHBoxLayout()
        card_game_header.setSpacing(6)
        lbl_g_title = QLabel("目标游戏选择与海报库")
        lbl_g_title.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        card_game_header.addWidget(lbl_g_title)
        card_game_header.addStretch(1)

        self.btn_open_library_modal = QPushButton("返回平铺游戏库")
        self.btn_open_library_modal.setIcon(fluent_icon("gamepad", is_dark=is_dark, size=14))
        self.btn_open_library_modal.setFixedHeight(28)
        self.btn_open_library_modal.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_library_modal.setToolTip("切换到 DLSS Swapper 平铺海报游戏库")
        self.btn_open_library_modal.clicked.connect(lambda: self.switch_main_view(0))
        card_game_header.addWidget(self.btn_open_library_modal)

        self.btn_toggle_wall = QPushButton("弹窗选游戏")
        self.btn_toggle_wall.setIcon(fluent_icon("grid", is_dark=is_dark, size=14))
        self.btn_toggle_wall.setFixedHeight(28)
        self.btn_toggle_wall.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_wall.setToolTip("打开独立海报库选择弹窗")
        self.btn_toggle_wall.clicked.connect(self._open_library_modal_action)
        card_game_header.addWidget(self.btn_toggle_wall)

        self.btn_rescan = QPushButton("重新扫描")
        self.btn_rescan.setIcon(fluent_icon("refresh", is_dark=is_dark, size=14))
        self.btn_rescan.setFixedHeight(28)
        self.btn_rescan.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rescan.clicked.connect(self._rescan_games_action)
        card_game_header.addWidget(self.btn_rescan)

        self.btn_add_custom = QPushButton("添加游戏")
        self.btn_add_custom.setIcon(fluent_icon("add", is_dark=is_dark, size=14))
        self.btn_add_custom.setFixedHeight(28)
        self.btn_add_custom.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_custom.setToolTip("手动选择游戏主程序 (.exe)")
        self.btn_add_custom.clicked.connect(self._add_custom_game_action)
        card_game_header.addWidget(self.btn_add_custom)

        self.btn_add_from_process = QPushButton("从进程添加")
        self.btn_add_from_process.setIcon(fluent_icon("process", is_dark=is_dark, size=14))
        self.btn_add_from_process.setFixedHeight(28)
        self.btn_add_from_process.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_from_process.setToolTip("从当前运行中的程序里选游戏，自动识别安装目录")
        self.btn_add_from_process.clicked.connect(self._add_from_process_action)
        card_game_header.addWidget(self.btn_add_from_process)

        card_game_layout.addLayout(card_game_header)

        # Selected Game Spotlight Box (2:3 Poster Cover + Quick Dropdown + Paths)
        self.game_info_frame = QFrame()
        self.game_info_frame.setObjectName("DLSS5GameInfoFrame")
        self.game_info_frame.setStyleSheet("""
            QFrame#DLSS5GameInfoFrame {
                background: rgba(125, 125, 125, 0.08);
                border-radius: 8px;
            }
        """)
        spotlight_outer = QHBoxLayout(self.game_info_frame)
        spotlight_outer.setContentsMargins(10, 10, 12, 10)
        spotlight_outer.setSpacing(14)

        self.selected_game_poster = GamePosterThumbnail(
            width=78, height=117, mode="dlss5", is_dark=is_dark, parent=self.game_info_frame
        )
        self.selected_game_poster.clicked.connect(self._open_library_modal_action)
        spotlight_outer.addWidget(self.selected_game_poster, 0, Qt.AlignmentFlag.AlignTop)

        info_box_layout = QVBoxLayout()
        info_box_layout.setContentsMargins(0, 0, 0, 0)
        info_box_layout.setSpacing(6)

        # Game combo box (synced live with DLSS Swapper poster wall & App 2 cache)
        self.combo_games = QComboBox()
        self.combo_games.setFixedHeight(34)
        self.combo_games.setFont(QFont("Microsoft YaHei UI", 10))
        self.combo_games.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_games.setMinimumContentsLength(18)
        self.combo_games.setMinimumWidth(200)
        self.combo_games.currentIndexChanged.connect(self._on_game_selected_changed)
        info_box_layout.addWidget(self.combo_games)

        self.lbl_game_path = QLabel("游戏主程序: (未选择)")
        self.lbl_game_path.setFont(QFont("Microsoft YaHei UI", 9))
        self.lbl_game_path.setWordWrap(True)
        self.lbl_game_path.setMinimumWidth(0)
        self.lbl_game_path.setTextFormat(Qt.TextFormat.PlainText)

        self.lbl_target_dir = QLabel("注入目标目录: (未选择)")
        self.lbl_target_dir.setFont(QFont("Microsoft YaHei UI", 9))
        self.lbl_target_dir.setWordWrap(True)
        self.lbl_target_dir.setMinimumWidth(0)
        self.lbl_target_dir.setTextFormat(Qt.TextFormat.PlainText)

        info_box_layout.addWidget(self.lbl_game_path)
        info_box_layout.addWidget(self.lbl_target_dir)

        # Quick action row for selected game
        game_btn_row = QHBoxLayout()
        game_btn_row.setSpacing(10)

        self.btn_open_game_dir = QPushButton("打开游戏目录")
        self.btn_open_game_dir.setIcon(fluent_icon("folder", is_dark=is_dark, size=14))
        self.btn_open_game_dir.setFixedHeight(28)
        self.btn_open_game_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_game_dir.clicked.connect(self._open_game_dir_action)
        game_btn_row.addWidget(self.btn_open_game_dir)

        self.btn_copy_exe = QPushButton("复制主程序完整路径")
        self.btn_copy_exe.setIcon(fluent_icon("copy", is_dark=is_dark, size=14))
        self.btn_copy_exe.setFixedHeight(28)
        self.btn_copy_exe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_exe.clicked.connect(self._copy_exe_action)
        game_btn_row.addWidget(self.btn_copy_exe)

        game_btn_row.addStretch(1)
        info_box_layout.addLayout(game_btn_row)

        spotlight_outer.addLayout(info_box_layout, 1)
        card_game_layout.addWidget(self.game_info_frame)

        self.content_layout.addWidget(self.card_game)

        # -------------------------------------------------------------
        # Card 2: 🛠ReShade / RHI 模组底座助手 (共用二号软件 RHI)
        # -------------------------------------------------------------
        self.card_rhi = DMCardFrame()
        card_rhi_layout = self.card_rhi.card_layout
        card_rhi_layout.setContentsMargins(18, 14, 18, 14)
        card_rhi_layout.setSpacing(10)

        rhi_head = QHBoxLayout()
        lbl_rhi_title = QLabel("ReShade / RHI 模组底座助手")
        lbl_rhi_title.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        rhi_head.addWidget(lbl_rhi_title)
        rhi_head.addStretch(1)

        self.lbl_rhi_status = QLabel("检测中...")
        self.lbl_rhi_status.setFont(QFont("Microsoft YaHei UI", 9))
        rhi_head.addWidget(self.lbl_rhi_status)

        self.btn_launch_rhi = QPushButton("启动 RHI 模组底座助手")
        self.btn_launch_rhi.setFixedHeight(28)
        self.btn_launch_rhi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_launch_rhi.clicked.connect(self._launch_rhi_action)
        rhi_head.addWidget(self.btn_launch_rhi)

        card_rhi_layout.addLayout(rhi_head)

        lbl_rhi_desc = QLabel(
            "提示：本一键注入包内置 ReShade 6.8 完整 Add-on 底座，通常点击【一键注入 DLSS 5】即可；"
            "若游戏需要其他渲染 API (如 Vulkan) 或想手动管理着色器，可通过 RHI 程序为游戏安装 ReShade 底座。"
        )
        lbl_rhi_desc.setFont(QFont("Microsoft YaHei UI", 9))
        lbl_rhi_desc.setWordWrap(True)
        lbl_rhi_desc.setStyleSheet("color: gray;")
        card_rhi_layout.addWidget(lbl_rhi_desc)

        # -------------------------------------------------------------
        # Proxy Slot & Anti-Cheat Bypass Selector Row
        # -------------------------------------------------------------
        lbl_proxy_title = QLabel("渲染底座代理槽位与防拦截模式 (自适应 / 终末地 ACE 防封):")
        lbl_proxy_title.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        card_rhi_layout.addWidget(lbl_proxy_title)

        self.combo_proxy_slot = QComboBox()
        self.combo_proxy_slot.setFixedHeight(34)
        self.combo_proxy_slot.setFont(QFont("Microsoft YaHei UI", 9))
        for key, info in DLSS5_PROXY_SLOTS.items():
            self.combo_proxy_slot.addItem(info["title"], key)
        self.combo_proxy_slot.setCurrentIndex(0)
        self.combo_proxy_slot.currentIndexChanged.connect(self._on_proxy_selection_changed)
        card_rhi_layout.addWidget(self.combo_proxy_slot)

        self.lbl_proxy_hint = QLabel()
        self.lbl_proxy_hint.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_proxy_hint.setWordWrap(True)
        self._update_proxy_hint("auto")
        card_rhi_layout.addWidget(self.lbl_proxy_hint)

        self.content_layout.addWidget(self.card_rhi)

        # -------------------------------------------------------------
        # Card 3: 🧩 DLSS 5 插件包与模型选择 (来自桌面 dlss5 插件包)
        # -------------------------------------------------------------
        self.card_plugin = DMCardFrame()
        card_plugin_layout = self.card_plugin.card_layout
        card_plugin_layout.setContentsMargins(18, 16, 18, 16)
        card_plugin_layout.setSpacing(12)

        lbl_p_title = QLabel("DLSS 5 插件包与神经网络重构模型")
        lbl_p_title.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        card_plugin_layout.addWidget(lbl_p_title)

        # Plugin source directory row
        src_row = QHBoxLayout()
        src_row.setSpacing(10)
        lbl_src_tag = QLabel("插件源目录:")
        lbl_src_tag.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        src_row.addWidget(lbl_src_tag)

        self.edit_src_dir = QLineEdit(str(self.active_source_dir))
        self.edit_src_dir.setFixedHeight(30)
        self.edit_src_dir.setReadOnly(True)
        src_row.addWidget(self.edit_src_dir, 1)

        self.btn_browse_src = QPushButton("浏览更换...")
        self.btn_browse_src.setFixedHeight(30)
        self.btn_browse_src.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse_src.clicked.connect(self._browse_source_dir_action)
        src_row.addWidget(self.btn_browse_src)

        card_plugin_layout.addLayout(src_row)

        # Detected components in plugin source
        self.lbl_src_details = QLabel("正在扫描插件资产...")
        self.lbl_src_details.setFont(QFont("Microsoft YaHei UI", 9))
        self.lbl_src_details.setWordWrap(True)
        card_plugin_layout.addWidget(self.lbl_src_details)

        lbl_portable_hint = QLabel(
            "资产自包含保障：插件包与神经网络模型已完整封装于整合包内部 (apps/app6_dlss5/assets)，"
            "复制整合包至任意其他电脑即可全机免配置即开即用！"
        )
        lbl_portable_hint.setFont(QFont("Microsoft YaHei UI", 8))
        lbl_portable_hint.setStyleSheet("color: #059669;")
        lbl_portable_hint.setWordWrap(True)
        card_plugin_layout.addWidget(lbl_portable_hint)

        # -------------------------------------------------------------
        # 2.2 DLSS 5 注入底座模式选择 (模式 A / 模式 B)
        # -------------------------------------------------------------
        lbl_mode_block_title = QLabel("DLSS 5 扩展插件底座模式 (模式 A / 模式 B):")
        lbl_mode_block_title.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        card_plugin_layout.addWidget(lbl_mode_block_title)

        self.combo_dlss5_mode = QComboBox()
        self.combo_dlss5_mode.setFixedHeight(36)
        self.combo_dlss5_mode.setFont(QFont("Microsoft YaHei UI", 9))
        self.combo_dlss5_mode.addItem(
            "模式 A — renodx-dlss.addon64 [SF PLUS 4.2.0 原生底座 · 独立控制面板 · 极速稳定]",
            "MODE_A"
        )
        self.combo_dlss5_mode.addItem(
            "模式 B (默认推荐) — DLSS5 NR v15.3.0 [Lecram 新版 · 64 位宿主 · 预设库/对比/多 pass]",
            "MODE_B"
        )
        self.combo_dlss5_mode.addItem(
            "模式 C (全 API 通用) — gitc-uplift.addon64 [GITC Uplift 2.1.0 · DX9/10/11/12/Vulkan/OpenGL · 自带显存检查与中文界面]",
            "MODE_C"
        )
        self.combo_dlss5_mode.setCurrentIndex(1)  # 默认模式 B（DLSS5 NR v15.3.0）
        self.combo_dlss5_mode.currentIndexChanged.connect(self._on_mode_selection_changed)
        card_plugin_layout.addWidget(self.combo_dlss5_mode)

        # 模式 B 底座版本（仅模式 B 时显示）
        self.combo_mode_b_variant = QComboBox()
        self.combo_mode_b_variant.setFixedHeight(32)
        self.combo_mode_b_variant.setFont(QFont("Microsoft YaHei UI", 9))
        self.combo_mode_b_variant.addItem(
            "模式 B · DLSS5 NR v15.3.0（内置最新）— 18.9 MB · 64 位宿主", "v15.1"
        )
        self.combo_mode_b_variant.setToolTip(
            "DLSS5 NR v15.3.0 为当前随包版本：64 位宿主 + 预设库/对比/多 pass；\n"
            "默认注入面部（角色 / 皮肤）重构强度 50%。"
        )
        self.combo_mode_b_variant.setCurrentIndex(0)
        self.combo_mode_b_variant.setVisible(False)
        card_plugin_layout.addWidget(self.combo_mode_b_variant)

        self.lbl_mode_hint = QLabel()
        self.lbl_mode_hint.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_mode_hint.setWordWrap(True)
        self.lbl_mode_hint.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._update_mode_hint("MODE_B")
        card_plugin_layout.addWidget(self.lbl_mode_hint)

        # -------------------------------------------------------------
        # 2.2b 在线升级、多版本切换与本地插件导入控制台 (来自 zeXPro 在线升级模型架构)
        # -------------------------------------------------------------
        self.online_update_frame = QFrame()
        self.online_update_frame.setObjectName("DLSS5OnlineUpdateFrame")
        self.online_update_frame.setStyleSheet("""
            QFrame#DLSS5OnlineUpdateFrame {
                background: rgba(125, 125, 125, 0.06);
                border: 1px solid rgba(148, 163, 184, 0.25);
                border-radius: 8px;
            }
        """)
        ou_layout = QVBoxLayout(self.online_update_frame)
        ou_layout.setContentsMargins(12, 10, 12, 10)
        ou_layout.setSpacing(8)

        # Row 1: Mirror selector + speed test
        mirror_row = QHBoxLayout()
        mirror_row.setSpacing(8)
        lbl_m_tag = QLabel("云端加速节点:")
        lbl_m_tag.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        mirror_row.addWidget(lbl_m_tag)

        self.combo_mirror = QComboBox()
        self.combo_mirror.setFixedHeight(30)
        self.combo_mirror.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for m in MIRROR_SOURCES:
            self.combo_mirror.addItem(m["name"], m["id"])
        self.combo_mirror.setCurrentIndex(0)
        self.combo_mirror.currentIndexChanged.connect(self._on_mirror_selection_changed)
        mirror_row.addWidget(self.combo_mirror, 1)

        self.btn_speed_test = QPushButton("测速")
        self.btn_speed_test.setFixedHeight(30)
        self.btn_speed_test.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_speed_test.setToolTip("并发测试所有 GitHub 镜像加速节点延迟并优选最快节点")
        self.btn_speed_test.clicked.connect(self.start_mirror_speed_test)
        mirror_row.addWidget(self.btn_speed_test)
        ou_layout.addLayout(mirror_row)

        self.lbl_mirror_status = QLabel("支持 GitHub API + 网页镜像自动回退，断网或限流时自动切换通道")
        self.lbl_mirror_status.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_mirror_status.setStyleSheet("color: #9CA3AF;")
        self.lbl_mirror_status.setWordWrap(True)
        ou_layout.addWidget(self.lbl_mirror_status)

        # Row 2: Active Mode Addon Online Upgrade & Version Switcher
        addon_hdr = QHBoxLayout()
        addon_hdr.setSpacing(8)
        self.lbl_addon_upd_title = QLabel("当前底座插件在线升级与版本切换:")
        self.lbl_addon_upd_title.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        addon_hdr.addWidget(self.lbl_addon_upd_title)
        addon_hdr.addStretch(1)

        self.lbl_addon_upd_status = QLabel("随包内置就绪")
        self.lbl_addon_upd_status.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
        self.lbl_addon_upd_status.setStyleSheet("color: #059669;")
        addon_hdr.addWidget(self.lbl_addon_upd_status)
        ou_layout.addLayout(addon_hdr)

        addon_ctrl = QHBoxLayout()
        addon_ctrl.setSpacing(8)
        self.combo_addon_version = QComboBox()
        self.combo_addon_version.setFixedHeight(32)
        self.combo_addon_version.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        addon_ctrl.addWidget(self.combo_addon_version, 1)

        self.btn_check_addon_upd = QPushButton("⟳ 检查更新")
        self.btn_check_addon_upd.setFixedHeight(32)
        self.btn_check_addon_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_addon_upd.clicked.connect(lambda: self._check_dlss5_channel_online(self._current_dlss5_mode(), silent=False))
        addon_ctrl.addWidget(self.btn_check_addon_upd)

        self.btn_apply_addon_upd = QPushButton("下载/切换")
        self.btn_apply_addon_upd.setFixedHeight(32)
        self.btn_apply_addon_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_addon_upd.clicked.connect(self._apply_or_download_active_addon)
        addon_ctrl.addWidget(self.btn_apply_addon_upd)

        self.btn_import_local_addon = QPushButton("＋ 导入")
        self.btn_import_local_addon.setFixedHeight(32)
        self.btn_import_local_addon.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import_local_addon.setToolTip("导入本地 .addon64 / .dll（自动识别 Lecram / ShortFuse / GITC Uplift / nvngx_dlssnr）")
        self.btn_import_local_addon.clicked.connect(self._import_local_dlss5_action)
        addon_ctrl.addWidget(self.btn_import_local_addon)

        self.btn_reset_builtin_cache = QPushButton("↩重置内置")
        self.btn_reset_builtin_cache.setFixedHeight(32)
        self.btn_reset_builtin_cache.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_builtin_cache.setToolTip("清理在线下载/导入缓存，恢复使用整合包内置版本")
        self.btn_reset_builtin_cache.clicked.connect(self._reset_dlss5_cache_action)
        addon_ctrl.addWidget(self.btn_reset_builtin_cache)
        ou_layout.addLayout(addon_ctrl)

        # Row 3: Architecture-aware NR Runtime Online Upgrade (auto-tracks RTX 50 vs RTX 20/30/40)
        nr_hdr = QHBoxLayout()
        nr_hdr.setSpacing(8)
        self.lbl_nr_upd_title = QLabel("神经重构运行库在线升级 (自动区分 50 系 / 20·30·40 系):")
        self.lbl_nr_upd_title.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        nr_hdr.addWidget(self.lbl_nr_upd_title)
        nr_hdr.addStretch(1)

        self.lbl_nr50_upd_status = QLabel("随包内置 310.9.16")
        self.lbl_nr50_upd_status.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
        self.lbl_nr50_upd_status.setStyleSheet("color: #059669;")
        nr_hdr.addWidget(self.lbl_nr50_upd_status)
        ou_layout.addLayout(nr_hdr)

        nr_ctrl = QHBoxLayout()
        nr_ctrl.setSpacing(8)
        self.combo_nr50_version = QComboBox()
        self.combo_nr50_version.setFixedHeight(30)
        self.combo_nr50_version.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        nr_ctrl.addWidget(self.combo_nr50_version, 1)

        self.btn_check_nr50_upd = QPushButton("⟳ 检查")
        self.btn_check_nr50_upd.setFixedHeight(30)
        self.btn_check_nr50_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_nr50_upd.clicked.connect(lambda: self._check_dlss5_channel_online(self._current_nr_channel(), silent=False))
        nr_ctrl.addWidget(self.btn_check_nr50_upd)

        self.btn_apply_nr50_upd = QPushButton("下载/切换")
        self.btn_apply_nr50_upd.setFixedHeight(30)
        self.btn_apply_nr50_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_nr50_upd.clicked.connect(self._apply_or_download_nr50)
        nr_ctrl.addWidget(self.btn_apply_nr50_upd)
        ou_layout.addLayout(nr_ctrl)

        card_plugin_layout.addWidget(self.online_update_frame)

        # -------------------------------------------------------------
        # 2.2c Lecram 内置多帧生成与 Streamline 2.14.16 运行库控制区 (仅模式 B 显示)
        # -------------------------------------------------------------
        self.lecram_fg_frame = QFrame()
        self.lecram_fg_frame.setObjectName("DLSS5LecramFgFrame")
        self.lecram_fg_frame.setStyleSheet("""
            QFrame#DLSS5LecramFgFrame {
                background: rgba(2, 132, 199, 0.06);
                border: 1px solid rgba(2, 132, 199, 0.25);
                border-radius: 8px;
            }
        """)
        lfg_layout = QVBoxLayout(self.lecram_fg_frame)
        lfg_layout.setContentsMargins(12, 10, 12, 10)
        lfg_layout.setSpacing(6)

        lfg_top = QHBoxLayout()
        lfg_top.setSpacing(8)
        self.chk_lecram_builtin_fg = QCheckBox("启用 Lecram 插件内置多帧生成 (NRFrameGen · 与外部 MFG 插件二选一)")
        self.chk_lecram_builtin_fg.setChecked(True)
        self.chk_lecram_builtin_fg.setToolTip(
            "启用后自动部署完整 dlss5-nr-host 宿主并开启 NRFrameGen=1；\n"
            "若游戏已安装 2 号软件「多帧生成(app2_mfg)」，注入时会自动关闭 Lecram 内置 FG 防冲突！\n"
            "提示：进游戏按 Home 打开 NR 面板，按 Shift + Home 打开 ReShade 原生菜单。"
        )
        lfg_top.addWidget(self.chk_lecram_builtin_fg, 1)
        lfg_layout.addLayout(lfg_top)

        lfg_rt_row = QHBoxLayout()
        lfg_rt_row.setSpacing(8)
        self.lbl_lecram_fg_rt_status = QLabel("检测中...")
        self.lbl_lecram_fg_rt_status.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
        self.lbl_lecram_fg_rt_status.setWordWrap(True)
        lfg_rt_row.addWidget(self.lbl_lecram_fg_rt_status, 1)

        self.btn_prepare_lecram_fg_rt = QPushButton("一键补齐 Streamline 2.14.16 + DLSS-G")
        self.btn_prepare_lecram_fg_rt.setFixedHeight(28)
        self.btn_prepare_lecram_fg_rt.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prepare_lecram_fg_rt.setToolTip(
            "自动将 Streamline 2.14.16 + nvngx_dlssg 310.9.16 + nvngx_dlss 310.9.16 部署至\n"
            "%LOCALAPPDATA%\\DLSS5-NR\\runtime，彻底解决 Lecram 内置多帧生成不生效问题。"
        )
        self.btn_prepare_lecram_fg_rt.clicked.connect(self._prepare_lecram_fg_runtime_action)
        lfg_rt_row.addWidget(self.btn_prepare_lecram_fg_rt)
        lfg_layout.addLayout(lfg_rt_row)

        card_plugin_layout.addWidget(self.lecram_fg_frame)

        # Architecture model selection radios
        lbl_model_tag = QLabel("神经重构模型版本 (nvngx_dlssnr.dll):")
        lbl_model_tag.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        card_plugin_layout.addWidget(lbl_model_tag)

        self.radio_group_arch = QButtonGroup(self)
        self.radio_group_arch.buttonClicked.connect(lambda *_: self._refresh_nr50_version_combo())
        arch_row = QVBoxLayout()
        arch_row.setSpacing(8)

        # Auto option with true GPU name
        is_50 = self.gpu_info.get("arch") == "rtx50"
        rec_model_name = "RTX 50 系列专用模型" if is_50 else "RTX 20/30/40 系列专用模型 (310.9.16 新版)"

        self.rb_auto = QRadioButton("智能推荐（自动匹配）")
        self.rb_auto.setToolTip(f"检测到物理硬件: {gpu_name}\n自动选择: {rec_model_name}")
        self.rb_auto.setChecked(True)
        self.radio_group_arch.addButton(self.rb_auto, 0)
        arch_row.addWidget(self.rb_auto)

        self.rb_40 = QRadioButton("RTX 20/30/40 系列模型")
        self.rb_40.setToolTip("文件: nvngx_dlssnr_310.9.16__rtx20-30-40 系列显卡专用（263.37 MB）")
        self.radio_group_arch.addButton(self.rb_40, 1)
        arch_row.addWidget(self.rb_40)

        self.rb_50 = QRadioButton("RTX 50 系列模型")
        self.rb_50.setToolTip("文件: nvngx_dlssnr-1017 新 NR 50 显卡专用（254.08 MB）")
        self.radio_group_arch.addButton(self.rb_50, 2)
        arch_row.addWidget(self.rb_50)

        card_plugin_layout.addLayout(arch_row)

        # ---- NR VRAM budget guard (防 4K + 多帧生成打爆显存导致 TDR 闪退) ----
        vram_row = QHBoxLayout()
        vram_row.setSpacing(10)
        self.chk_nr_vram_guard = QCheckBox("启用 NR 显存预算守卫（显存不足时自动降档，防 TDR 闪退）")
        self.chk_nr_vram_guard.setToolTip(
            "NR 神经重构会额外占用显存（模型 + 中间缓冲）。\n"
            "开启后 RenoDX 在分配前检查剩余显存，不足时自动降低 NR 负载，\n"
            "而不是把显存吃满触发驱动超时（0x141 TDR）。\n"
            "4K + 多帧生成同时开启时强烈建议打开。"
        )
        vram_row.addWidget(self.chk_nr_vram_guard, 1)

        lbl_margin = QLabel("预留余量:")
        vram_row.addWidget(lbl_margin)
        self.combo_nr_vram_margin = QComboBox()
        for _label, _val in [("0% (不预留)", 0), ("5% (推荐)", 5), ("10%", 10), ("15%", 15), ("20% (保守)", 20)]:
            self.combo_nr_vram_margin.addItem(_label, _val)
        self.combo_nr_vram_margin.setMinimumWidth(130)
        vram_row.addWidget(self.combo_nr_vram_margin)
        card_plugin_layout.addLayout(vram_row)

        self._load_nr_vram_settings()

        card_plugin_layout.addLayout(arch_row) if False else None
        self.content_layout.addWidget(self.card_plugin)

        # -------------------------------------------------------------
        # Card 4: ⚙DLSS 5 挂钩阶段模式配置 (防启动闪退 / 多帧插帧协同)
        # -------------------------------------------------------------
        self.card_hook = DMCardFrame()
        card_hook_layout = self.card_hook.card_layout
        card_hook_layout.setContentsMargins(18, 16, 18, 16)
        card_hook_layout.setSpacing(12)

        hook_header = QHBoxLayout()
        lbl_h_title = QLabel("DLSS 5 挂钩阶段模式配置 (防启动闪退 / 多帧插帧协同)")
        lbl_h_title.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        hook_header.addWidget(lbl_h_title)
        hook_header.addStretch(1)

        self.btn_apply_hook = QPushButton("立即应用/修改挂钩模式 (无需启动游戏)")
        self.btn_apply_hook.setFixedHeight(30)
        self.btn_apply_hook.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        self.btn_apply_hook.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_hook.setStyleSheet("""
            QPushButton {
                background-color: #0284c7;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 0 16px;
            }
            QPushButton:hover {
                background-color: #0369a1;
            }
            QPushButton:pressed {
                background-color: #075985;
            }
            QPushButton:disabled {
                background-color: rgba(148, 163, 184, 0.2);
                color: #94a3b8;
            }
        """)
        self.btn_apply_hook.clicked.connect(self._apply_hook_mode_action)
        hook_header.addWidget(self.btn_apply_hook)

        card_hook_layout.addLayout(hook_header)

        # Hook mode selection row
        hook_row = QHBoxLayout()
        hook_row.setSpacing(12)
        lbl_hook_tag = QLabel("挂钩阶段模式 (Hook Point):")
        lbl_hook_tag.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        hook_row.addWidget(lbl_hook_tag)

        self.combo_hook_point = QComboBox()
        self.combo_hook_point.setFixedHeight(34)
        self.combo_hook_point.setFont(QFont("Microsoft YaHei UI", 9))
        self.combo_hook_point.addItem("之后 (Upscaled) · 【推荐 · 防闪退 · 兼容 4X/多帧插帧与低显存】", "0")
        self.combo_hook_point.addItem("呈现 (Present) · 【纯画质呈现 · 适合原生单卡无插帧高显存环境】", "2")
        self.combo_hook_point.addItem("之前 (Before) · 【超分前原生阶段 · 原生画质处理】", "1")
        self.combo_hook_point.setCurrentIndex(0)
        hook_row.addWidget(self.combo_hook_point, 1)

        card_hook_layout.addLayout(hook_row)

        lbl_hook_explain = QLabel(
            "【模式特性说明与防闪退保障】\n"
            "• 之后 (Upscaled · 推荐)：DLSS 5 在 DLSS 超分之后、帧生成之前介入。具备完整深度与运动矢量缓冲，"
            "显存占用极小 (~600MB)，彻底根治 2077、巫师 3 开启 4X 插帧或高分辨率时的 0xc0000005 启动秒退！\n"
            "• 呈现 (Present)：在最终画面呈现交换链介入。对 4K 全分辨率二次重构，显存占用较高 (~2.5GB)，且严禁与 4X 插帧同时开启。\n"
            "• 离线修改保障：若游戏因配置冲突无法启动，直接在上方下拉框选择【之后 (Upscaled)】并点击右侧【立即应用/修改挂钩模式】，"
            "本软件将直接写入游戏配置文件，免启动游戏即可彻底修复闪退！"
        )
        lbl_hook_explain.setFont(QFont("Microsoft YaHei UI", 8))
        lbl_hook_explain.setWordWrap(True)
        lbl_hook_explain.setStyleSheet("color: #7DD3FC; background: rgba(56, 189, 248, 0.10); border: 1px solid rgba(56, 189, 248, 0.25); border-radius: 6px; padding: 8px;")
        card_hook_layout.addWidget(lbl_hook_explain)

        self.content_layout.addWidget(self.card_hook)

        # -------------------------------------------------------------
        # Card 4b: 🧰 扩展兼容补丁与 REFramework 工具 (RE引擎 / GTA5红字 / ACE签名 / 地平线6)
        # -------------------------------------------------------------
        self.card_patches = DMCardFrame()
        card_patches_layout = self.card_patches.card_layout
        card_patches_layout.setContentsMargins(18, 16, 18, 16)
        card_patches_layout.setSpacing(10)

        p_title = QLabel("扩展兼容补丁与引擎助手 (REFramework / GTA5 红字 / 反作弊签名 / 地平线 6)")
        p_title.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        card_patches_layout.addWidget(p_title)

        # Sub-block A: REFramework (Capcom RE Engine)
        self.refw_box = QFrame()
        self.refw_box.setObjectName("DLSS5RefwBox")
        self.refw_box.setStyleSheet("QFrame#DLSS5RefwBox { background: rgba(125, 125, 125, 0.06); border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 8px; }")
        refw_l = QVBoxLayout(self.refw_box)
        refw_l.setContentsMargins(12, 10, 12, 10)
        refw_l.setSpacing(8)

        refw_hdr = QHBoxLayout()
        lbl_refw_t = QLabel("一键安装 REFramework（仅卡普空 RE 引擎游戏必装 · 20+ 款游戏）")
        lbl_refw_t.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        refw_hdr.addWidget(lbl_refw_t)
        refw_hdr.addStretch(1)
        self.lbl_refw_status = QLabel("未安装")
        self.lbl_refw_status.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
        self.lbl_refw_status.setStyleSheet("color: #9CA3AF;")
        refw_hdr.addWidget(self.lbl_refw_status)
        refw_l.addLayout(refw_hdr)

        self.lbl_refw_hint = QLabel("卡普空 RE 引擎游戏（生化危机、怪猎荒野/崛起、龙之信条2、鬼泣5、街霸6等）请先装 RE 框架并确认可进游戏，再注入 DLSS 5。")
        self.lbl_refw_hint.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_refw_hint.setStyleSheet("color: #d97706;")
        self.lbl_refw_hint.setWordWrap(True)
        refw_l.addWidget(self.lbl_refw_hint)

        refw_ctrl = QHBoxLayout()
        refw_ctrl.setSpacing(8)
        self.combo_refw_game = QComboBox()
        self.combo_refw_game.setFixedHeight(32)
        self.combo_refw_game.addItem("— 请选择卡普空 RE 引擎游戏（共 %d 款）—" % len(REFRAMEWORK_GAMES), "")
        for g in REFRAMEWORK_GAMES:
            self.combo_refw_game.addItem(g["name"], g["id"])
        refw_ctrl.addWidget(self.combo_refw_game, 1)

        self.btn_refw_install = QPushButton("安装 REFramework")
        self.btn_refw_install.setIcon(fluent_icon("download", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
        self.btn_refw_install.setFixedHeight(32)
        self.btn_refw_install.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refw_install.clicked.connect(self._install_reframework_action)
        refw_ctrl.addWidget(self.btn_refw_install)

        self.btn_refw_uninstall = QPushButton("卸载")
        self.btn_refw_uninstall.setIcon(fluent_icon("trash", "#F87171", size=13))
        self.btn_refw_uninstall.setFixedHeight(32)
        self.btn_refw_uninstall.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refw_uninstall.clicked.connect(self._uninstall_reframework_action)
        refw_ctrl.addWidget(self.btn_refw_uninstall)
        refw_l.addLayout(refw_ctrl)
        card_patches_layout.addWidget(self.refw_box)

        # Sub-block B: Individual Compatibility Patches
        patch_rows_spec = [
            (
                "gta5",
                "GTA5 增强版注入后 ReShade 红字补丁",
                "解决游戏目录权限受限改不了 ini、插件报红字、配置存不下来的问题",
                "btn_patch_gta5",
                "lbl_patch_gta5",
                self._toggle_gta5_patch_action,
            ),
            (
                "ace",
                "反作弊代理 DLL 数字签名补丁（蓝色星原等 ACE 游戏）",
                "为当前游戏目录代理 DLL 补全本机受信任自签数字签名，绕过 ACE 模块校验（卸载可还原未签名原文件）",
                "btn_patch_ace",
                "lbl_patch_ace",
                self._toggle_ace_sign_action,
            ),
            (
                "fh6",
                "极限竞速：地平线 6 RNE 离线兼容补丁 (非 Steam 正版)",
                "仅用于 steamclient64.rne 离线版；Steam 正版无需安装（正版安装会导致启动闪退）",
                "btn_patch_fh6",
                "lbl_patch_fh6",
                self._toggle_fh6_patch_action,
            ),
        ]

        for _pid, p_name, p_desc, btn_attr, lbl_attr, handler in patch_rows_spec:
            p_row = QFrame()
            p_row.setObjectName("DLSS5PatchRow")
            p_row.setStyleSheet(
                "QFrame#DLSS5PatchRow { background-color: rgba(255, 255, 255, 0.04); "
                "border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 6px; }"
            )
            pr_h = QHBoxLayout(p_row)
            pr_h.setContentsMargins(12, 8, 12, 8)
            pr_h.setSpacing(10)

            pr_txt = QVBoxLayout()
            pr_txt.setSpacing(2)
            l1 = QLabel(p_name)
            l1.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
            l2 = QLabel(p_desc)
            l2.setFont(QFont("Microsoft YaHei UI", 8))
            l2.setStyleSheet("color: #9CA3AF;")
            l2.setWordWrap(True)
            pr_txt.addWidget(l1)
            pr_txt.addWidget(l2)
            pr_h.addLayout(pr_txt, 1)

            lbl_st = QLabel("未安装")
            lbl_st.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
            lbl_st.setStyleSheet("color: #9CA3AF;")
            setattr(self, lbl_attr, lbl_st)
            pr_h.addWidget(lbl_st)

            btn_act = QPushButton("安装")
            btn_act.setFixedHeight(30)
            btn_act.setMinimumWidth(90)
            btn_act.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_act.clicked.connect(handler)
            setattr(self, btn_attr, btn_act)
            pr_h.addWidget(btn_act)

            card_patches_layout.addWidget(p_row)

        self.content_layout.addWidget(self.card_patches)

        # -------------------------------------------------------------
        # Card 5: 📊 当前游戏 DLSS 5 注入状态
        # -------------------------------------------------------------
        self.card_status = DMCardFrame()
        card_status_layout = self.card_status.card_layout
        card_status_layout.setContentsMargins(18, 16, 18, 16)
        card_status_layout.setSpacing(10)

        status_header = QHBoxLayout()
        lbl_stat_title = QLabel("当前游戏 DLSS 5 注入状态")
        lbl_stat_title.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        status_header.addWidget(lbl_stat_title)
        status_header.addStretch(1)

        self.lbl_main_status_badge = QLabel("未注入")
        self.lbl_main_status_badge.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        status_header.addWidget(self.lbl_main_status_badge)

        card_status_layout.addLayout(status_header)

        # Status details items
        self.lbl_stat_reshade = QLabel("• ReShade 渲染底座: 未就绪")
        self.lbl_stat_addon = QLabel("• DLSS 5 扩展插件: 未就绪")
        self.lbl_stat_runtime = QLabel("• 神经重构模型: 未就绪")
        self.lbl_stat_hook = QLabel("• 运行挂钩阶段: 未就绪")
        for lbl in [self.lbl_stat_reshade, self.lbl_stat_addon, self.lbl_stat_runtime, self.lbl_stat_hook]:
            lbl.setFont(QFont("Microsoft YaHei UI", 9))
            card_status_layout.addWidget(lbl)

        # Guidance text
        lbl_guide = QLabel(
            "【默认设置与还原保障】\n"
            "1. 默认调优预设：注入已自动配置实机调优参数（风格[模型 C] · 版本[新版] · 分辨率[匹配游戏] · 挂钩[之后/Upscaled · 超分之后 · 防闪退防卡死] · 显存缓冲[最小/Minimal · 极致节省显存] · 预设[My look]）；\n"
            "2. 启动游戏：请在游戏图形设置中开启【DirectX 12】与【DLSS 超分辨率】；\n"
            "3. 游戏内呼出：按键盘【Home】键呼出中文面板，按【F6】键可实时开关 DLSS 5 神经重构；\n"
            "4. 彻底还原：点击【一键卸载与彻底还原】将深度净化 RHI/ReShade/DLSS 5/runtime 全套残留，100% 恢复游戏原生纯净环境。"
        )
        lbl_guide.setFont(QFont("Microsoft YaHei UI", 9))
        lbl_guide.setWordWrap(True)
        lbl_guide.setMinimumWidth(0)
        lbl_guide.setStyleSheet("color: #7DD3FC; background: rgba(56, 189, 248, 0.10); border: 1px solid rgba(56, 189, 248, 0.25); border-radius: 6px; padding: 8px;")
        card_status_layout.addWidget(lbl_guide)

        self.content_layout.addWidget(self.card_status)

        # -------------------------------------------------------------
        # Action Buttons in Footer Bar
        # -------------------------------------------------------------
        self.btn_inject = QPushButton("一键注入 DLSS 5 插件")
        self.btn_inject.setIcon(fluent_icon("sparkles", "#FFFFFF", size=15))
        self.btn_inject.setFixedHeight(34)
        self.btn_inject.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        self.btn_inject.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_inject.setStyleSheet("""
            QPushButton {
                background-color: #0078D4;
                color: #ffffff;
                border: none;
                border-radius: 6px;
                padding: 0 22px;
            }
            QPushButton:hover {
                background-color: #198CE6;
            }
            QPushButton:pressed {
                background-color: #005A9E;
            }
        """)
        self.btn_inject.clicked.connect(self._inject_action)
        self.footer_bar.add_action_widget(self.btn_inject)

        self.btn_restore = QPushButton("一键卸载与彻底还原")
        self.btn_restore.setIcon(fluent_icon("trash", "#dc2626", size=14))
        self.btn_restore.setFixedHeight(34)
        self.btn_restore.setFont(QFont("Microsoft YaHei UI", 10))
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restore.setStyleSheet("""
            QPushButton {
                background-color: rgba(239, 68, 68, 0.12);
                color: #dc2626;
                border: 1px solid rgba(239, 68, 68, 0.3);
                border-radius: 6px;
                padding: 0 18px;
            }
            QPushButton:hover {
                background-color: rgba(239, 68, 68, 0.22);
            }
            QPushButton:pressed {
                background-color: rgba(239, 68, 68, 0.32);
            }
        """)
        self.btn_restore.clicked.connect(self._restore_action)
        self.footer_bar.add_action_widget(self.btn_restore)

        # Default to Page 0: DLSS Swapper Flat Poster Wall
        self.switch_main_view(0)

        # Apply styles
        self._apply_theme_styles(get_global_theme() == "dark")

    # -----------------------------------------------------------------
    # Backend Logic & Data Loading
    # -----------------------------------------------------------------
    # ---- NR VRAM budget guard ----
    def _load_nr_vram_settings(self):
        """Load the persisted NR VRAM guard preference and wire change handlers."""
        try:
            from apps.app6_dlss5.engine.injector import load_nr_vram_settings
            settings = load_nr_vram_settings()
        except Exception:
            settings = {"guard": False, "margin": 0}
        self.chk_nr_vram_guard.setChecked(bool(settings.get("guard", False)))
        idx = self.combo_nr_vram_margin.findData(int(settings.get("margin", 0) or 0))
        if idx >= 0:
            self.combo_nr_vram_margin.setCurrentIndex(idx)
        self.chk_nr_vram_guard.toggled.connect(self._on_nr_vram_changed)
        self.combo_nr_vram_margin.currentIndexChanged.connect(self._on_nr_vram_changed)

    def _nr_vram_values(self):
        guard = bool(self.chk_nr_vram_guard.isChecked())
        try:
            margin = int(self.combo_nr_vram_margin.currentData() or 0)
        except Exception:
            margin = 0
        return guard, margin

    def _on_nr_vram_changed(self, *_args):
        """Persist the choice and push it into the currently selected game."""
        guard, margin = self._nr_vram_values()
        try:
            from apps.app6_dlss5.engine.injector import (
                save_nr_vram_settings,
                sync_nr_vram_settings,
            )
            save_nr_vram_settings(guard, margin)
            game = getattr(self, "selected_game", None)
            if game is not None:
                sync_nr_vram_settings(game.target_dir, guard, margin)
                self.set_status(
                    "NR 显存预算守卫：%s（余量 %d%%）已应用到当前游戏，重启游戏生效"
                    % ("开启" if guard else "关闭", margin)
                )
        except Exception:
            pass

    def _load_cached_games(self):
        """Loads game cache shared with App 2."""
        try:
            cached_games, last_exe = GameCacheManager.get_cached_games()
            self.games_list = cached_games or []

            self.combo_games.blockSignals(True)
            self.combo_games.clear()

            target_idx = 0
            for i, g in enumerate(self.games_list):
                tag = f"[{g.source}]" if g.source else ""
                self.combo_games.addItem(f"{tag} {g.name} - {g.exe_name}", g)
                if last_exe and g.exe_path.lower() == last_exe.lower():
                    target_idx = i

            if self.games_list:
                self.combo_games.setCurrentIndex(target_idx)
                self.selected_game = self.games_list[target_idx]
            else:
                self.combo_games.addItem("暂未扫描到游戏，请点击右侧【重新扫描】或【手动添加】", None)
                self.selected_game = None

            self.combo_games.blockSignals(False)
            if hasattr(self, "game_library_widget"):
                sel_exe = self.selected_game.exe_path if self.selected_game else None
                self.game_library_widget.set_games(self.games_list, sel_exe)
            self._update_selected_game_display()
        except Exception as e:
            self.set_status(f"加载游戏列表遇到问题: {e}")

    def switch_main_view(self, index: int):
        """Switch between Page 0 (DLSS Swapper Flat Poster Library) and Page 1 (Advanced Panel)."""
        if not hasattr(self, "main_stack"):
            return
        prev_idx = self.main_stack.currentIndex()
        self.main_stack.setCurrentIndex(index)
        if prev_idx != index:
            try:
                from common.fluent_icons import animate_page_transition
                animate_page_transition(self.main_stack.currentWidget(), duration_ms=165)
            except Exception:
                pass
        is_lib = (index == 0)
        if hasattr(self, "btn_inject"):
            self.btn_inject.setVisible(not is_lib)
        if hasattr(self, "btn_restore"):
            self.btn_restore.setVisible(not is_lib)
        if is_lib:
            self.set_status("就绪 · 点击任意游戏封面配置并一键注入多帧生成与 DLSS 5")
            if hasattr(self, "game_library_widget"):
                self.game_library_widget.refresh_statuses()
        self._style_nav_rail(self.is_dark_mode)

    def _style_nav_rail(self, is_dark: bool):
        pal = fluent_palette(is_dark)
        has_wp = bool(getattr(self, "wallpaper_pixmap", None) and not self.wallpaper_pixmap.isNull()
                      and getattr(self, "wallpaper_config", {}).get("enabled", False))
        card_op = max(0.55, float(getattr(self, "wallpaper_config", {}).get("card_opacity", 0.86)))
        if hasattr(self, "nav_rail"):
            self.nav_rail.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_op)
            if hasattr(self, "main_stack"):
                self.nav_rail.set_active(self.main_stack.currentIndex())
        if hasattr(self, "library_page"):
            from common.fluent_icons import fluent_page_surface_bg
            page_bg = fluent_page_surface_bg(is_dark, wallpaper_active=has_wp, card_opacity=card_op)
            self.library_page.setStyleSheet(f"""
                QFrame#DLSS5LibraryPage {{
                    background-color: {page_bg};
                    border: none;
                    border-radius: 0px;
                }}
            """)

    def _toggle_game_wall_action(self):
        if not hasattr(self, "main_stack"):
            return
        next_idx = 1 if self.main_stack.currentIndex() == 0 else 0
        self.switch_main_view(next_idx)

    def _open_library_modal_action(self):
        """Open spacious DLSS Swapper modal picker dialog."""
        sel_exe = self.selected_game.exe_path if self.selected_game else None
        dlg = DLSSSwapperGamePickerDialog(
            games=self.games_list,
            selected_exe=sel_exe,
            mode="dlss5",
            is_dark=self.is_dark_mode,
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.picked_game:
            self._on_library_game_selected(dlg.picked_game)
        self._load_cached_games()

    def _on_library_game_clicked(self, game: GameInfo):
        """Clicking a poster card in flat Game Library selects it and opens the Image-2 injection modal."""
        self._on_library_game_selected(game)
        self.open_game_detail_dialog(game)

    def open_game_detail_dialog(self, game: Optional[GameInfo] = None):
        """Open Image 2 style Game Detail & Dual Injection (MFG + DLSS 5) dialog."""
        target = game or self.selected_game
        if not target:
            return
        self._on_library_game_selected(target)

        def _open_rhi(_g):
            self._launch_rhi_action()

        dlg = GameDetailInjectDialog(
            game=target,
            is_dark=self.is_dark_mode,
            focus_section="dlss5",
            dlss5_source_dir=self.active_source_dir,
            on_open_rhi=_open_rhi,
            parent=self,
        )
        dlg.game_changed.connect(self._on_detail_dialog_game_changed)
        dlg.exec()

    def _on_detail_dialog_game_changed(self, game: GameInfo):
        """Sync poster badges, Spotlight, and status card after modal injection/restore."""
        GameCacheManager.reconcile_patch_state(self.games_list)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.refresh_statuses()
        self._update_selected_game_display()
        self._update_status_card()

    def _on_library_game_selected(self, game: GameInfo):
        if not game:
            return
        for i in range(self.combo_games.count()):
            item = self.combo_games.itemData(i)
            if item and getattr(item, "exe_path", "").lower() == game.exe_path.lower():
                if self.combo_games.currentIndex() != i:
                    self.combo_games.setCurrentIndex(i)
                else:
                    self._on_game_selected_changed(i)
                return

    def _on_library_metadata_changed(self):
        cached_games, _ = GameCacheManager.get_cached_games()
        if cached_games is not None and len(cached_games) != len(self.games_list):
            self._load_cached_games()
            return
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)

    def _rescan_games_action(self):
        """Triggers game scan using App 2 GameScanner and updates GameCacheManager."""
        self.set_status("正在扫描系统已安装游戏与各驱动器游戏库...")
        QApplication.processEvents()
        try:
            games = self.scanner.scan_games()
            if games:
                GameCacheManager.save_cache(
                    last_selected_exe=self.selected_game.exe_path if self.selected_game else None,
                    scanned_games=games
                )
                self._load_cached_games()
                ModernDialog.success(self, "扫描完成", f"已成功识别到 {len(games)} 款游戏！已同步至游戏列表。")
            else:
                ModernDialog.info(self, "扫描结果", "未能在标准驱动器与平台注册表中自动找到游戏，您可点击【手动添加游戏】选择游戏的 .exe 程序。")
        except Exception as e:
            ModernDialog.error(self, "扫描失败", str(e))
        finally:
            self.set_status("就绪")

    def _add_from_process_action(self):
        """从运行中的进程选择游戏（任务管理器式）。"""
        try:
            from common.process_picker_dialog import RunningProcessPickerDialog
            from common.config_manager import get_global_theme
        except Exception as exc:
            ModernDialog.warning(self, "不可用", f"进程选择器加载失败: {exc}")
            return
        dlg = RunningProcessPickerDialog(self, is_dark=(get_global_theme() == "dark"))
        if dlg.exec() == QDialog.DialogCode.Accepted:
            path = dlg.selected_path()
            if path and os.path.exists(path):
                self._add_game_by_path(path)

    def _add_custom_game_action(self, initial_path: Optional[str] = None):
        """Open unified WinUI 3 AddGameDialog (drag folder / pick root folder auto-find exe / process / exe)."""
        from common.add_game_dialog import AddGameDialog
        dlg = AddGameDialog(is_dark=self.is_dark_mode, initial_path=initial_path, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_exe_path:
            self._add_game_by_path(dlg.selected_exe_path, custom_name=dlg.selected_game_name or None)

    def _add_game_by_path(self, file_path: str, custom_name: Optional[str] = None):
        """把指定 exe 识别为游戏并加入游戏库（手动选择、文件夹自动识别与进程选择共用）。"""
        try:
            info = self.scanner.get_game_info_from_exe(file_path)
            if info:
                if custom_name:
                    info.name = custom_name
                GameCacheManager.add_custom_game(info)
                self._load_cached_games()
                # Find and select the added game
                for i in range(self.combo_games.count()):
                    item = self.combo_games.itemData(i)
                    if item and item.exe_path.lower() == info.exe_path.lower():
                        self.combo_games.setCurrentIndex(i)
                        break
                ModernDialog.success(
                    self,
                    "添加成功",
                    f"已成功添加并识别游戏:\n{info.name}\n主程序: {info.exe_path}\n注入目标目录: {info.target_dir}"
                )
            else:
                ModernDialog.warning(self, "添加失败", "所选文件无法识别为有效游戏主程序，请检查路径。")
        except Exception as e:
            ModernDialog.error(self, "添加失败", str(e))

    def _on_game_selected_changed(self, idx: int):
        data = self.combo_games.itemData(idx)
        if data is not None and (isinstance(data, GameInfo) or hasattr(data, "exe_path")):
            self.selected_game = data
            GameCacheManager.save_last_selected(data.exe_path)
            self._update_selected_game_display()
            self._update_status_card()

    def _update_selected_game_display(self):
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.set_selected_game(self.selected_game.exe_path if self.selected_game else None)

        if not self.selected_game:
            self.lbl_game_path.setText("游戏主程序: (未选择)")
            self.lbl_target_dir.setText("注入目标目录: (未选择)")
            self.btn_open_game_dir.setEnabled(False)
            self.btn_copy_exe.setEnabled(False)
            return

        self.btn_open_game_dir.setEnabled(True)
        self.btn_copy_exe.setEnabled(True)
        self.lbl_game_path.setText(_soft_wrap_path(f"游戏主程序: {self.selected_game.exe_path}"))
        self.lbl_target_dir.setText(_soft_wrap_path(f"注入目标目录: {self.selected_game.target_dir}"))
        self._update_inject_button_text()
        self._refresh_patches_status_ui()

    def _open_game_dir_action(self):
        if self.selected_game and os.path.exists(self.selected_game.target_dir):
            try:
                os.startfile(self.selected_game.target_dir)
            except Exception as e:
                ModernDialog.warning(self, "打开失败", str(e))

    def _copy_exe_action(self):
        if self.selected_game:
            QApplication.clipboard().setText(self.selected_game.exe_path)
            self.set_status("已复制主程序完整路径到剪贴板！")

    def _update_mode_hint(self, mode: str):
        """Updates the dynamic mode hint text and style for Mode A and Mode B."""
        if mode == "MODE_C":
            self.lbl_mode_hint.setText(
                "模式 C：GITC Uplift 2.1.0 · 全 API 通用 · 自动部署 addon / helper / NR 运行库 / 着色器 · "
                "进游戏按 Home → GITC Uplift → 勾选 Enable"
            )
            self.lbl_mode_hint.setStyleSheet("""
                QLabel {
                    color: #5b21b6;
                    background: rgba(196, 181, 253, 0.55);
                    border: 1px solid rgba(124, 58, 237, 0.55);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)
        elif mode == "MODE_B":
            self.lbl_mode_hint.setText("模式 B：DLSS5 NR v15.3.0（Lecram 新版）· 自动部署 dlss5-nr.addon64 + dlss5-nr-host 宿主 · 默认面部重构 50% · 进游戏按 Home 打开 NR 面板")
            self.lbl_mode_hint.setStyleSheet("""
                QLabel {
                    color: #0284c7;
                    background: rgba(2, 132, 199, 0.08);
                    border: 1px solid rgba(2, 132, 199, 0.25);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)
        else:
            self.lbl_mode_hint.setText("当前已选模式 A：SF PLUS 4.2.0 原生底座（renodx-dlss.addon64 + 独立控制面板代理），轻量稳定、兼容性最佳。")
            self.lbl_mode_hint.setStyleSheet("""
                QLabel {
                    color: #059669;
                    background: rgba(16, 185, 129, 0.08);
                    border: 1px solid rgba(16, 185, 129, 0.25);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)

    def _on_mode_selection_changed(self, idx: int):
        """Triggered when user manually switches mode combo box."""
        mode = self.combo_dlss5_mode.itemData(idx) or "MODE_B"
        if hasattr(self, "combo_mode_b_variant"):
            self.combo_mode_b_variant.setVisible(False)
        if hasattr(self, "lecram_fg_frame"):
            self.lecram_fg_frame.setVisible(mode == "MODE_B")
        self._update_mode_hint(mode)
        self._refresh_plugin_assets()
        self._refresh_addon_version_combo()

    def _sync_mode_selector(self, mode: str):
        """
        Synchronizes mode combo box without triggering re-entrant writes.
        Defaults to MODE_A if mode is unrecognized.
        """
        target_idx = {"MODE_A": 0, "MODE_B": 1, "MODE_C": 2}.get(mode, 1)
        if hasattr(self, "combo_dlss5_mode"):
            if self.combo_dlss5_mode.currentIndex() != target_idx:
                self.combo_dlss5_mode.blockSignals(True)
                self.combo_dlss5_mode.setCurrentIndex(target_idx)
                self.combo_dlss5_mode.blockSignals(False)
            self._update_mode_hint(mode if mode in ("MODE_A", "MODE_B", "MODE_C") else "MODE_B")
        if hasattr(self, "lecram_fg_frame"):
            self.lecram_fg_frame.setVisible(target_idx == 1)
        if hasattr(self, "combo_mode_b_variant"):
            self.combo_mode_b_variant.setVisible(False)
            if target_idx != 1:
                # 回到模式 A 时把 B 的版本选择复位到当前随包版本，
                # 避免上一次模式 B 的残留选择影响下一次注入。
                default_idx = self.combo_mode_b_variant.findData("v15.1")
                if default_idx >= 0 and self.combo_mode_b_variant.currentIndex() != default_idx:
                    self.combo_mode_b_variant.blockSignals(True)
                    self.combo_mode_b_variant.setCurrentIndex(default_idx)
                    self.combo_mode_b_variant.blockSignals(False)

    def _update_proxy_hint(self, proxy_key: str):
        """Updates dynamic proxy slot hint label based on selected slot and detected game."""
        if not hasattr(self, "lbl_proxy_hint"):
            return
        rec_text = ""
        if self.selected_game and hasattr(self.selected_game, "target_dir"):
            rec_proxy, rec_reason, _ = detect_game_render_api(self.selected_game.target_dir)
            rec_text = f"\n【实机智能探测】{rec_reason}"

        if proxy_key == "auto":
            hint_msg = (
                "当前模式：智能推荐。系统将根据目标游戏引擎（Unity / Unreal / 自研）与反作弊系统自适应匹配最佳底座代理。\n"
                "• 普通单机/DX12大作 -> 自动采用 dxgi.dll；\n"
                "• Unity/ACE二游 (如终末地) -> 自动推荐 d3d12.dll，彻底免去外部注入并杜绝 1051 拦截；\n"
                "• 已装 OptiScaler 跨架构多帧生成 -> 自动链式调用 ReShade64.dll，零系统图形 DLL 落地。"
            )
            if rec_text:
                hint_msg += rec_text
            self.lbl_proxy_hint.setText(hint_msg)
            self.lbl_proxy_hint.setStyleSheet("""
                QLabel {
                    color: #059669;
                    background: rgba(16, 185, 129, 0.08);
                    border: 1px solid rgba(16, 185, 129, 0.25);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)
        elif proxy_key == "d3d11.dll":
            self.lbl_proxy_hint.setText(
                "d3d11.dll：强制通过 DirectX 11 接口挂载 ReShade。适用于《明日方舟：终末地》等 Unity/ACE 反作弊二游，"
                "可完美绕过 ACE 对 dxgi.dll 的非法拦截，并彻底消除 d3d12.dll 导致的 D3D11On12 崩溃！"
            )
            self.lbl_proxy_hint.setStyleSheet("""
                QLabel {
                    color: #0284c7;
                    background: rgba(2, 132, 199, 0.08);
                    border: 1px solid rgba(2, 132, 199, 0.25);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)
        elif proxy_key == "d3d12.dll":
            self.lbl_proxy_hint.setText(
                "d3d12.dll [终末地 ACE 防拦截首选 · 进程隔离双擎加固]：\n"
                "• 独创【进程隔离双擎机制】：自动搭载顶层 ProcessFilter 防护，彻底忽略 PlatformProcess.exe 与 Qt 辅助进程，彻底杜绝辅助进程报错与游戏卡死闪退！\n"
                "• 游戏主程序 (Endfield.exe) 内部原生载入 ReShade64，免外部内存注入，彻底规避错误代码 5！\n"
                "• 点击【一键注入 DLSS 5】后，直接打开鹰角启动器点【开始游戏】，进入画面按 Home / F12 即可畅享 DLSS 5！"
            )
            self.lbl_proxy_hint.setStyleSheet("""
                QLabel {
                    color: #059669;
                    background: rgba(16, 185, 129, 0.08);
                    border: 1px solid rgba(16, 185, 129, 0.25);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)
        elif proxy_key == "ReShade64.dll":
            self.lbl_proxy_hint.setText(
                "ReShade64.dll [零系统图形DLL落地 · 延时动态注入模式]：\n"
                "• 磁盘不落地敏感图形 DLL，由工具箱在窗口建立后延时动态注入。\n"
                "• 注意：因腾讯 ACE 内核驱动会拦截外部内存操作导致“分配内存失败 (错误代码: 5)”，《终末地》请直接改用上方【d3d12.dll】原生槽位！"
            )
            self.lbl_proxy_hint.setStyleSheet("""
                QLabel {
                    color: #7c3aed;
                    background: rgba(124, 58, 237, 0.08);
                    border: 1px solid rgba(124, 58, 237, 0.25);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)
        else:  # dxgi.dll
            self.lbl_proxy_hint.setText(
                "dxgi.dll：官方标准通用劫持挂载。适用于绝大多数单机 DirectX 11 / DirectX 12 3A 大作，兼容性最佳。"
            )
            self.lbl_proxy_hint.setStyleSheet("""
                QLabel {
                    color: #059669;
                    background: rgba(16, 185, 129, 0.08);
                    border: 1px solid rgba(16, 185, 129, 0.25);
                    border-radius: 6px;
                    padding: 6px 10px;
                }
            """)

    def _on_proxy_selection_changed(self, idx: int):
        """Triggered when user manually switches proxy slot combo box."""
        proxy_key = self.combo_proxy_slot.itemData(idx) or "auto"
        self._update_proxy_hint(proxy_key)
        self._update_inject_button_text()

    def _update_inject_button_text(self):
        """Updates the inject button text and appearance depending on monitor state and proxy slot."""
        if not hasattr(self, "btn_inject"):
            return
        if self.monitor_worker and self.monitor_worker.isRunning():
            self.btn_inject.setText("正在监听启动 (点击取消)")
            self.btn_inject.setStyleSheet("""
                QPushButton {
                    background-color: #d97706;
                    color: #ffffff;
                    border: none;
                    border-radius: 8px;
                    padding: 0 24px;
                }
                QPushButton:hover {
                    background-color: #b45309;
                }
                QPushButton:pressed {
                    background-color: #92400e;
                }
            """)
        else:
            cur_proxy = self.combo_proxy_slot.currentData() if hasattr(self, "combo_proxy_slot") else "auto"
            is_delay_mode = False
            if cur_proxy == "ReShade64.dll":
                is_delay_mode = True
            elif cur_proxy == "auto" and self.selected_game:
                rec_proxy, _, _ = detect_game_render_api(self.selected_game.target_dir)
                if rec_proxy == "ReShade64.dll":
                    is_delay_mode = True

            if is_delay_mode:
                self.btn_inject.setText("一键注入并开启启动监听")
            else:
                self.btn_inject.setText("一键注入 DLSS 5 插件")
            self.btn_inject.setStyleSheet("""
                QPushButton {
                    background-color: #10b981;
                    color: #ffffff;
                    border: none;
                    border-radius: 8px;
                    padding: 0 24px;
                }
                QPushButton:hover {
                    background-color: #059669;
                }
                QPushButton:pressed {
                    background-color: #047857;
                }
            """)

    def _sync_proxy_selector(self, proxy_key: str):
        """Synchronizes proxy selector combo box without triggering re-entrant writes."""
        if not hasattr(self, "combo_proxy_slot"):
            return
        target_idx = 0
        for i in range(self.combo_proxy_slot.count()):
            if self.combo_proxy_slot.itemData(i) == proxy_key:
                target_idx = i
                break
        if self.combo_proxy_slot.currentIndex() != target_idx:
            self.combo_proxy_slot.blockSignals(True)
            self.combo_proxy_slot.setCurrentIndex(target_idx)
            self.combo_proxy_slot.blockSignals(False)
        self._update_proxy_hint(proxy_key)

    def _refresh_plugin_assets(self):
        """
        2.3 插件源目录资产清单动态刷新 (update_assets_info)
        Scans plugin source directory and updates UI with dual-mode asset status.
        """
        cur_mode = self.combo_dlss5_mode.currentData() if hasattr(self, "combo_dlss5_mode") else "MODE_B"
        assets = scan_plugin_source_assets(self.active_source_dir, mode=cur_mode)
        is_local = "app6_dlss5" in str(assets["source_dir"]) or "整合包" in str(assets["source_dir"])
        tag = "  [整合包内置便携资产 · 全机免配置]" if is_local else ""
        self.edit_src_dir.setText(f"{assets['source_dir']}{tag}")

        details = []
        if assets["dxgi_path"]:
            details.append(f"• 渲染底座: dxgi.dll ({assets['dxgi_size_mb']} MB · ReShade 6.8 64-bit)")
        else:
            details.append("• 渲染底座: <span style='color: #ef4444;'>缺失 dxgi.dll</span>")

        # Mode A addon status
        if assets.get("mode_a_path"):
            act_tag = " [当前激活]" if cur_mode == "MODE_A" else ""
            ver_a = assets.get("mode_a_version", "SF PLUS 4.2.0")
            a_name = Path(assets["mode_a_path"]).name
            details.append(f"• 模式 A 底座: {a_name} ({assets['mode_a_size_mb']} MB · {ver_a}{act_tag})")
        else:
            details.append("• 模式 A 底座: <span style='color: #ef4444;'>缺失 renodx-dlss.addon64</span>")

        if assets.get("mode_a_panel_path"):
            details.append(f"• 模式 A 控制面板: ShortFusePlus-Panel.addon64 ({assets['mode_a_panel_size_mb']} MB)")
        elif cur_mode == "MODE_A" and assets.get("mode_a_version") in ("SF PLUS 4.2.0 (内置)", ""):
            details.append("• 模式 A 控制面板: <span style='color: #ef4444;'>缺失 ShortFusePlus-Panel.addon64</span>")

        if assets.get("nr_proxy_path"):
            details.append(f"• SF PLUS 面板代理: nvngx_dlssnr.dll ({assets['nr_proxy_size_mb']} MB · 加载 nvngx_dlssnr_real.dll)")
        elif cur_mode == "MODE_A":
            details.append("• SF PLUS 面板代理: <span style='color: #9CA3AF;'>ℹ标准 ShortFuse 单底座模式（直接部署真实运行库）</span>")

        # Mode C addon status (GITC Uplift)
        if assets.get("mode_c_exists"):
            act_tag = " [当前激活]" if cur_mode == "MODE_C" else ""
            ver_c = assets.get("mode_c_version", "2.1.0")
            c_name = Path(assets["mode_c_path"]).name
            details.append(
                f"• 模式 C 底座: {c_name} ({assets['mode_c_size_mb']} MB · "
                f"GITC Uplift {ver_c} [全 API 通用]{act_tag})"
            )
        else:
            details.append("• 模式 C 底座: <span style='color: #ef4444;'>缺失 gitc-uplift.addon64</span>")

        # Mode B addon status
        if assets.get("mode_b_path"):
            act_tag = " [当前激活]" if cur_mode == "MODE_B" else ""
            v_name = Path(assets["mode_b_path"]).name
            ver_b = assets.get("mode_b_version", "v15.3.0")
            details.append(f"• 模式 B 底座: {v_name} ({assets['mode_b_size_mb']} MB · Lecram {ver_b} [默认推荐]{act_tag})")
        else:
            details.append("• 模式 B 底座: <span style='color: #ef4444;'>缺失 Lecram 底座</span>")

        if assets["nr_50_path"]:
            ver_50 = assets.get("nr_50_version", "310.9.16")
            details.append(f"• RTX 50 真实模型: nvngx_dlssnr_real.dll ({assets['nr_50_size_mb']} MB · {ver_50})")
        else:
            details.append("• RTX 50 模型: <span style='color: #ef4444;'>未检测到</span>")

        if assets["nr_20_30_40_path"]:
            ver_40 = assets.get("nr_20_30_40_version", "310.9.16")
            details.append(f"• RTX 20/30/40 真实模型: nvngx_dlssnr_real.dll ({assets['nr_20_30_40_size_mb']} MB · {ver_40})")
        else:
            details.append("• RTX 20/30/40 模型: <span style='color: #ef4444;'>未检测到</span>")

        self.lbl_src_details.setText("<br>".join(details))
        self.lbl_src_details.setTextFormat(Qt.TextFormat.RichText)

    def _browse_source_dir_action(self):
        """Allows user to select a custom plugin assets folder."""
        d = QFileDialog.getExistingDirectory(
            self,
            "选择 DLSS 5 插件包所在目录",
            str(self.active_source_dir)
        )
        if d and os.path.isdir(d):
            self.active_source_dir = Path(d)
            self._refresh_plugin_assets()

    def _update_rhi_status(self):
        """Checks RHI installation/cache status using App 2 RHIInstaller."""
        found, path = self.rhi.is_installed_or_cached()
        if found:
            self.lbl_rhi_status.setText(f"已检测到 RHI ({Path(path).name})")
            self.lbl_rhi_status.setStyleSheet("color: #10b981; font-weight: bold;")
        else:
            self.lbl_rhi_status.setText("未检测到 RHI")
            self.lbl_rhi_status.setStyleSheet("color: #9CA3AF;")

    def _launch_rhi_action(self):
        """Launches RHI or the ModernRHIGuideDialog from App 2."""
        if not self.selected_game:
            ModernDialog.warning(self, "请先选择游戏", "请先在上方游戏列表中选择目标游戏！")
            return

        # Ensure Simplified Chinese templates
        self.rhi.ensure_rhi_chinese_templates()

        # Copy game exe to clipboard for instant Ctrl+V
        QApplication.clipboard().setText(self.selected_game.exe_path)

        # Show ModernRHIGuideDialog from App 2
        try:
            is_dark = get_global_theme() == "dark"
            dlg = ModernRHIGuideDialog(
                parent=self,
                game_info=self.selected_game,
                rhi_installer=self.rhi,
                is_dark=is_dark
            )
            dlg.exec()
        except Exception:
            # Fallback direct launch
            ok, msg = self.rhi.launch_rhi()
            if not ok:
                ModernDialog.warning(self, "启动 RHI 提示", msg)

    def _update_status_card(self):
        """Checks DLSS 5 status in current game's target directory."""
        if not self.selected_game:
            self.lbl_main_status_badge.setText("未选择游戏")
            self.lbl_main_status_badge.setStyleSheet("color: #9CA3AF;")
            self.lbl_stat_reshade.setText("• ReShade 渲染底座: 未就绪")
            self.lbl_stat_addon.setText("• DLSS 5 扩展插件: 未就绪")
            self.lbl_stat_runtime.setText("• 神经重构模型: 未就绪")
            self.lbl_stat_hook.setText("• 运行挂钩阶段: 未就绪")
            if hasattr(self, "btn_apply_hook"):
                self.btn_apply_hook.setEnabled(False)
            self._sync_mode_selector("MODE_B")
            return

        stat = check_game_dlss5_status(self.selected_game.target_dir)
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.refresh_game_badge(self.selected_game)

        # 3.3 Main status badge & sync mode selector
        badge_text = stat.get("mode_status_display", "未安装 DLSS 5 插件")
        self.lbl_main_status_badge.setText(badge_text)

        detected_mode = stat.get("detected_mode")
        if detected_mode == "MODE_C":
            self.lbl_main_status_badge.setStyleSheet("color: #7c3aed; font-weight: bold;")
            self._sync_mode_selector("MODE_C")
        elif detected_mode == "MODE_B":
            self.lbl_main_status_badge.setStyleSheet("color: #0284c7; font-weight: bold;")
            self._sync_mode_selector("MODE_B")
            if hasattr(self, "combo_mode_b_variant"):
                want_variant = "v15.1"
                v_idx = self.combo_mode_b_variant.findData(want_variant)
                if v_idx >= 0:
                    self.combo_mode_b_variant.blockSignals(True)
                    self.combo_mode_b_variant.setCurrentIndex(v_idx)
                    self.combo_mode_b_variant.blockSignals(False)
                self.combo_mode_b_variant.setVisible(True)
        elif detected_mode == "MODE_A":
            if stat.get("is_legacy"):
                self.lbl_main_status_badge.setStyleSheet("color: #f59e0b; font-weight: bold;")
            else:
                self.lbl_main_status_badge.setStyleSheet("color: #10b981; font-weight: bold;")
            self._sync_mode_selector("MODE_A")
        else:
            self.lbl_main_status_badge.setStyleSheet("color: #9CA3AF;")
            self._sync_mode_selector("MODE_B")

        if stat["has_reshade"]:
            active_p = stat.get("active_proxy") or "dxgi.dll"
            self.lbl_stat_reshade.setText(f"• ReShade 渲染底座: 已就绪 ({active_p})")
            self.lbl_stat_reshade.setStyleSheet("color: #10b981;")
        else:
            self.lbl_stat_reshade.setText("• ReShade 渲染底座: 未检测到")
            self.lbl_stat_reshade.setStyleSheet("color: #9CA3AF;")

        cur_proxy_sel = self.combo_proxy_slot.currentData() if hasattr(self, "combo_proxy_slot") else "auto"
        if cur_proxy_sel == "auto":
            self._update_proxy_hint("auto")

        if stat["has_addon"]:
            names = ", ".join(stat["addon_names"])
            if detected_mode == "MODE_C":
                self.lbl_stat_addon.setText(f"• DLSS 5 扩展插件: 已就绪 ({names} · 模式 C · GITC Uplift)")
                self.lbl_stat_addon.setStyleSheet("color: #7c3aed;")
            elif detected_mode == "MODE_B":
                self.lbl_stat_addon.setText(f"• DLSS 5 扩展插件: 已就绪 ({names} · 模式 B)")
                self.lbl_stat_addon.setStyleSheet("color: #0284c7;")
            else:
                self.lbl_stat_addon.setText(f"• DLSS 5 扩展插件: 已就绪 ({names} · 模式 A)")
                self.lbl_stat_addon.setStyleSheet("color: #10b981;")
        else:
            self.lbl_stat_addon.setText("• DLSS 5 扩展插件: 未检测到")
            self.lbl_stat_addon.setStyleSheet("color: #9CA3AF;")

        if stat["has_runtime"]:
            arch_str = f" · {stat['detected_arch']}" if stat["detected_arch"] != "unknown" else ""
            self.lbl_stat_runtime.setText(f"• 神经重构模型: 已就绪 ({stat['runtime_size_mb']} MB{arch_str})")
            self.lbl_stat_runtime.setStyleSheet("color: #10b981;")
        else:
            self.lbl_stat_runtime.setText("• 神经重构模型: 未检测到")
            self.lbl_stat_runtime.setStyleSheet("color: #9CA3AF;")

        # Hook Point Status & Sync
        if stat["is_injected"]:
            self.lbl_stat_hook.setText(f"• 运行挂钩阶段: {stat.get('hook_point_label', '之后 (Upscaled)')}")
            self.lbl_stat_hook.setStyleSheet("color: #10b981;")
            if hasattr(self, "btn_apply_hook"):
                self.btn_apply_hook.setEnabled(True)
        else:
            self.lbl_stat_hook.setText("• 运行挂钩阶段: 未就绪 (注入时将应用所选配置)")
            self.lbl_stat_hook.setStyleSheet("color: #9CA3AF;")
            if hasattr(self, "btn_apply_hook"):
                self.btn_apply_hook.setEnabled(False)

        if hasattr(self, "combo_hook_point"):
            cur_hook = stat.get("hook_point", "0")
            self.combo_hook_point.blockSignals(True)
            idx = self.combo_hook_point.findData(cur_hook)
            if idx >= 0:
                self.combo_hook_point.setCurrentIndex(idx)
            self.combo_hook_point.blockSignals(False)

    def _update_all_states(self):
        self._update_rhi_status()
        self._update_status_card()

    # -----------------------------------------------------------------
    # Primary Actions: Inject & Restore
    # -----------------------------------------------------------------
    def _apply_hook_mode_action(self):
        """Immediately applies selected hook point to the game without launching it."""
        if not self.selected_game:
            ModernDialog.warning(self, "未选择游戏", "请先在上方游戏列表中选择目标游戏！")
            return

        stat = check_game_dlss5_status(self.selected_game.target_dir)
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.refresh_game_badge(self.selected_game)
        if not stat["is_injected"] and not (Path(self.selected_game.target_dir) / "ReShade.ini").exists():
            ModernDialog.warning(self, "游戏尚未注入", "当前游戏尚未注入 DLSS 5，请先点击下方的【一键注入 DLSS 5 插件】！")
            return

        chosen_hook = self.combo_hook_point.currentData() if hasattr(self, "combo_hook_point") else "0"
        self.set_status("正在修改游戏 DLSS 5 挂钩阶段模式...")
        QApplication.processEvents()

        ok, msg = DLSS5Injector.apply_hook_point(self.selected_game.target_dir, chosen_hook)
        self._update_status_card()
        self.set_status("挂钩模式修改完成" if ok else "修改失败")

        if ok:
            ModernDialog.success(self, "挂钩模式已更新", msg)
        else:
            ModernDialog.error(self, "修改失败", msg)

    def _inject_action(self):
        """Executes DLSS 5 one-click injection."""
        if not self.selected_game:
            ModernDialog.warning(self, "未选择游戏", "请先在上方下拉框中选择要注入的目标游戏！")
            return

        # 反作弊游戏警告（默认取消，可强制继续）
        try:
            from common.anti_cheat import detect_anti_cheat, anti_cheat_warning_text
            from common.config_manager import get_global_theme
            _ac_hit = detect_anti_cheat(
                self.selected_game.name,
                self.selected_game.exe_path,
                self.selected_game.target_dir,
            )
            if _ac_hit and not ModernDialog.confirm(
                self, "反作弊游戏警告",
                anti_cheat_warning_text(_ac_hit),
                get_global_theme() == "dark",
                ok_text="强制继续", cancel_text="取消",
            ):
                self.set_status(f"已取消：{self.selected_game.name} 带反作弊，未注入 DLSS 5")
                return
        except Exception:
            pass

        # Architecture choice
        if self.rb_auto.isChecked():
            arch_choice = "auto"
        elif self.rb_40.isChecked():
            arch_choice = "rtx20_30_40"
        else:
            arch_choice = "rtx50"

        chosen_hook = self.combo_hook_point.currentData() if hasattr(self, "combo_hook_point") else "0"
        chosen_mode = self.combo_dlss5_mode.currentData() if hasattr(self, "combo_dlss5_mode") else "MODE_B"
        if not chosen_mode:
            chosen_mode = "MODE_B"
        chosen_proxy = self.combo_proxy_slot.currentData() if hasattr(self, "combo_proxy_slot") else "auto"
        if not chosen_proxy:
            chosen_proxy = "auto"

        self.set_status("正在将 DLSS 5 插件及模型部署至游戏目录...")
        QApplication.processEvents()

        # If already monitoring, user clicked cancel
        if self.monitor_worker and self.monitor_worker.isRunning():
            self.monitor_worker.stop()
            self.monitor_worker.wait(2000)
            self.monitor_worker = None
            self.set_status("已停止游戏启动监听。")
            self._update_inject_button_text()
            return

        nr_guard, nr_margin = self._nr_vram_values()
        lecram_fg_opt = None
        if chosen_mode == "MODE_B" and hasattr(self, "chk_lecram_builtin_fg"):
            lecram_fg_opt = bool(self.chk_lecram_builtin_fg.isChecked())

        ok, msg = DLSS5Injector.inject(
            target_dir=self.selected_game.target_dir,
            source_dir=str(self.active_source_dir),
            arch_choice=arch_choice,
            hook_point=chosen_hook,
            mode=chosen_mode,
            proxy_choice=chosen_proxy,
            nr_vram_guard=nr_guard,
            nr_vram_margin=nr_margin,
            mode_b_variant=(
                self.combo_mode_b_variant.currentData() or "v15.1"
                if hasattr(self, "combo_mode_b_variant") else "v15.1"
            ),
            lecram_builtin_fg=lecram_fg_opt,
        )

        self._update_status_card()
        self._refresh_patches_status_ui()
        if not ok:
            self.set_status("注入失败")
            ModernDialog.error(self, "注入遇到问题", msg)
            return

        if chosen_mode == "MODE_B" and lecram_fg_opt and not check_lecram_fg_runtime_status().get("ready"):
            if ModernDialog.confirm(
                self,
                "需要补齐 Lecram 内置多帧生成运行库",
                "检测到您开启了 Lecram 内置多帧生成，但本机尚未安装 Streamline 2.14.16 + DLSS-G 310.9.16 运行库。\n\n"
                "若不补齐，进游戏后 Lecram 内置多帧生成将无法生效！\n"
                "是否立即自动下载并部署到系统运行目录？",
            ):
                self._prepare_lecram_fg_runtime_action()

        mode_tag = {
            "MODE_A": "模式 A: SF PLUS 4.2.0 (renodx-dlss.addon64)",
            "MODE_B": "模式 B: DLSS5 NR v15.3.0",
            "MODE_C": "模式 C: GITC Uplift",
        }.get(chosen_mode, chosen_mode)

        # Check if we should activate delayed injection monitor
        stat = check_game_dlss5_status(self.selected_game.target_dir)
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.refresh_game_badge(self.selected_game)
        actual_proxy = stat.get("active_proxy") or chosen_proxy
        is_delayed_proxy = (actual_proxy.lower() == "reshade64.dll")

        if is_delayed_proxy:
            reshade_path = str(Path(self.selected_game.target_dir) / "ReShade64.dll")
            self.monitor_worker = DLSS5MonitorWorker(self.selected_game.exe_name, reshade_path, parent=self)
            self.monitor_worker.sig_status.connect(lambda text_msg, color: self.set_status(text_msg))
            self.monitor_worker.sig_finished.connect(self._on_delayed_injection_finished)
            self.monitor_worker.start()
            self._update_inject_button_text()

            self.set_status(f"文件已就绪！正在监听 {self.selected_game.exe_name} 启动... 请从官方启动器开始游戏")
            ModernDialog.info(
                self,
                "启动监听已激活",
                f"DLSS 5 底座与模型已成功部署至游戏目录！\n\n"
                f"【免落地延时挂载已就绪】\n"
                f"• 游戏目录未放置任何敏感系统代理 DLL，已 100% 避开启动器与 ACE 反作弊的前置扫描；\n"
                f"• 请直接打开【鹰角启动器】点击【开始游戏】！\n\n"
                f"本工具将在检测到游戏窗口初始化完成后，自动将 ReShade64.dll 延时注入进主进程，期间请保持本工具在后台运行。"
            )
        else:
            self.set_status(f"注入成功！已部署 [{mode_tag}]")
            ModernDialog.success(self, "注入成功", msg)


    def _on_delayed_injection_finished(self, ok: bool, msg: str):
        """Callback when delayed injection monitor completes or times out."""
        self.monitor_worker = None
        self._update_inject_button_text()
        self._update_status_card()
        if ok:
            self.set_status("延时注入完成！游戏内按 Home / F12 即可畅享神经重构！")
            ModernDialog.success(self, "DLSS 5 延时注入成功", msg)
        else:
            self.set_status("启动监听结束")
            ModernDialog.warning(self, "启动监听提示", msg)

    def _restore_action(self):
        """Executes DLSS 5 one-click restore/uninstall."""
        if self.monitor_worker and self.monitor_worker.isRunning():
            self.monitor_worker.stop()
            self.monitor_worker.wait(2000)
            self.monitor_worker = None
            self._update_inject_button_text()

        if not self.selected_game:
            ModernDialog.warning(self, "未选择游戏", "请先在上方下拉框中选择要还原的目标游戏！")
            return

        stat = check_game_dlss5_status(self.selected_game.target_dir)
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.refresh_game_badge(self.selected_game)
        if not stat["is_injected"]:
            confirmed = ModernDialog.confirm(
                self,
                "清理确认",
                f"当前游戏目录未检测到 DLSS 5 注入记录，是否仍对该目录执行深度清理以清除可能的 DLL 残留？\n\n目录: {self.selected_game.target_dir}"
            )
            if not confirmed:
                return
        else:
            confirmed = ModernDialog.confirm(
                self,
                "卸载确认",
                f"确定要从当前游戏目录卸载 DLSS 5 插件并还原原始文件吗？\n\n游戏: {self.selected_game.name}\n目录: {self.selected_game.target_dir}"
            )
            if not confirmed:
                return

        self.set_status("正在卸载 DLSS 5 插件并还原游戏目录...")
        QApplication.processEvents()

        ok, msg = DLSS5Injector.restore(self.selected_game.target_dir)
        # 卸载后复位为默认模式 B（DLSS5 NR v15.1.0）
        self._sync_mode_selector("MODE_B")
        if hasattr(self, "combo_mode_b_variant"):
            _v151 = self.combo_mode_b_variant.findData("v15.1")
            if _v151 >= 0:
                self.combo_mode_b_variant.blockSignals(True)
                self.combo_mode_b_variant.setCurrentIndex(_v151)
                self.combo_mode_b_variant.blockSignals(False)
            self.combo_mode_b_variant.setVisible(False)
        self._sync_proxy_selector("auto")
        self._update_status_card()
        self._refresh_plugin_assets()
        self._refresh_addon_version_combo()
        self.set_status("还原完成" if ok else "还原遇到问题")

        if ok:
            ModernDialog.info(self, "卸载与还原完成", msg)
        else:
            ModernDialog.warning(self, "还原遇到问题", msg)

    # -----------------------------------------------------------------
    # Online Model / Addon Upgrade, Version Switching & Local Import
    # -----------------------------------------------------------------
    def _current_dlss5_mode(self) -> str:
        if hasattr(self, "combo_dlss5_mode"):
            return self.combo_dlss5_mode.currentData() or "MODE_B"
        return "MODE_B"

    def _get_mirror_short_name(self, mirror_id: str) -> str:
        for m in MIRROR_SOURCES:
            if m["id"] == mirror_id:
                return re.sub(r"\s*\(.*?\)", "", m["name"]).strip()
        return mirror_id

    def get_effective_mirror_prefix(self) -> str:
        cur_id = self.combo_mirror.currentData() if hasattr(self, "combo_mirror") else "auto"
        target_id = self.best_mirror_id if cur_id == "auto" else cur_id
        for m in MIRROR_SOURCES:
            if m["id"] == target_id:
                return m["prefix"]
        return ""

    def start_mirror_speed_test(self):
        if getattr(self, "speed_test_worker", None) and self.speed_test_worker.isRunning():
            return
        test_url = "https://github.com/RankFTW/RHI/releases/download/RHI-2.8.7/RHI-Setup.exe"
        if hasattr(self, "btn_speed_test"):
            self.btn_speed_test.setEnabled(False)
        if hasattr(self, "lbl_mirror_status"):
            self.lbl_mirror_status.setText("正在并发测试各镜像节点延迟并自动优选...")
        self.speed_test_worker = MirrorSpeedTestWorker(MIRROR_SOURCES, test_url)
        self.speed_test_worker.node_tested.connect(self._on_speed_test_node_tested)
        self.speed_test_worker.finished.connect(self._on_speed_test_finished)
        self.speed_test_worker.start()

    def _on_speed_test_node_tested(self, mirror_id: str, latency: int, ok: bool):
        if not hasattr(self, "combo_mirror"):
            return
        idx = self.combo_mirror.findData(mirror_id)
        if idx >= 0:
            base_m = next((m for m in MIRROR_SOURCES if m["id"] == mirror_id), None)
            if base_m:
                clean_name = re.sub(r"\s*\(.*?\)", "", base_m["name"]).strip()
                if ok:
                    tag = "极速" if latency <= 600 else "良好" if latency <= 1500 else "较慢"
                    self.combo_mirror.setItemText(idx, f"{clean_name} ({latency}ms · {tag})")
                else:
                    self.combo_mirror.setItemText(idx, f"{clean_name} (超时/不可用)")

    def _on_speed_test_finished(self, results: dict, best_id: str):
        self.mirror_speed_results = results
        self.best_mirror_id = best_id
        if hasattr(self, "btn_speed_test"):
            self.btn_speed_test.setEnabled(True)
        best_lat = results.get(best_id, {}).get("latency", 0)
        if hasattr(self, "combo_mirror"):
            idx_auto = self.combo_mirror.findData("auto")
            if idx_auto >= 0:
                self.combo_mirror.setItemText(
                    idx_auto, f"智能测速优选 (已选: {self._get_mirror_short_name(best_id)} · {best_lat}ms)"
                )
        self._on_mirror_selection_changed()

    def _on_mirror_selection_changed(self):
        if not hasattr(self, "combo_mirror") or not hasattr(self, "lbl_mirror_status"):
            return
        cur_id = self.combo_mirror.currentData()
        if cur_id == "auto":
            best_lat = self.mirror_speed_results.get(self.best_mirror_id, {}).get("latency", 0)
            if best_lat:
                self.lbl_mirror_status.setText(
                    f"已优选最快节点: [{self._get_mirror_short_name(self.best_mirror_id)}] (延迟 {best_lat}ms)"
                )
                self.lbl_mirror_status.setStyleSheet("color: #059669;")
        elif cur_id in self.mirror_speed_results:
            info = self.mirror_speed_results[cur_id]
            if info.get("ok"):
                self.lbl_mirror_status.setText(
                    f"手动节点 [{self._get_mirror_short_name(cur_id)}] 正常 (延迟 {info['latency']}ms)"
                )
                self.lbl_mirror_status.setStyleSheet("color: #059669;")
            else:
                self.lbl_mirror_status.setText("当前手动节点不可用，下载时将自动故障转移至可用镜像")
                self.lbl_mirror_status.setStyleSheet("color: #d97706;")

    def _populate_channel_combo(self, channel: str, combo: QComboBox):
        local_data = self.model_updater.get_local_versions(channel)
        local_items = local_data.get("versions", [])
        active_tag = local_data.get("active_tag", "builtin")
        local_tags = {it["tag"] for it in local_items}
        local_shas = {it.get("sha256", "").lower() for it in local_items if it.get("sha256")}
        remote_items = self._remote_catalogs.get(channel, [])

        combo.blockSignals(True)
        combo.clear()
        for it in local_items:
            mark = " [当前激活]" if it.get("is_active") else ""
            combo.addItem(f"[本地] {it['label']}{mark}", {"kind": "local", "tag": it["tag"]})

        for rel in remote_items:
            tag = rel.get("tag_name", "")
            sha = (rel.get("sha256") or "").lower()
            if tag in local_tags or (sha and sha in local_shas):
                continue
            sz_mb = rel.get("size", 0) / (1024 * 1024)
            sz_str = f" ({sz_mb:.1f} MB)" if sz_mb > 0 else ""
            new_mark = " " if rel.get("is_newer") else ""
            warn_mark = f" {rel['warning']}" if rel.get("warning") else ""
            combo.addItem(f"[云端·可下载] {tag}{sz_str}{new_mark}{warn_mark}", {"kind": "remote", "tag": tag, "release": rel})

        target_idx = 0
        for idx in range(combo.count()):
            d = combo.itemData(idx)
            if isinstance(d, dict) and d.get("tag") == active_tag:
                target_idx = idx
                break
        combo.setCurrentIndex(target_idx)
        combo.blockSignals(False)

    def _refresh_addon_version_combo(self):
        if not hasattr(self, "combo_addon_version"):
            return
        mode = self._current_dlss5_mode()
        self._populate_channel_combo(mode, self.combo_addon_version)
        self._update_channel_status_badge(mode, self.lbl_addon_upd_status)

    def _current_nr_channel(self) -> str:
        """Resolve active NR runtime channel ('NR_RTX50' vs 'NR_RTX20_30_40') from GPU / radio selection."""
        if hasattr(self, "rb_50") and self.rb_50.isChecked():
            return "NR_RTX50"
        if hasattr(self, "rb_40") and self.rb_40.isChecked():
            return "NR_RTX20_30_40"
        return "NR_RTX50" if self.gpu_info.get("arch") == "rtx50" else "NR_RTX20_30_40"

    def _refresh_nr50_version_combo(self):
        if not hasattr(self, "combo_nr50_version"):
            return
        nr_ch = self._current_nr_channel()
        if hasattr(self, "lbl_nr_upd_title"):
            if nr_ch == "NR_RTX50":
                self.lbl_nr_upd_title.setText("RTX 50 神经重构运行库 (nvngx_dlssnr.dll · 自动匹配当前硬件):")
            else:
                self.lbl_nr_upd_title.setText("RTX 20/30/40 神经重构运行库 (nvngx_dlssnr.dll · 自动匹配当前硬件):")
        self._populate_channel_combo(nr_ch, self.combo_nr50_version)
        self._update_channel_status_badge(nr_ch, self.lbl_nr50_upd_status)

    def _update_channel_status_badge(self, channel: str, label: QLabel):
        remote_items = self._remote_catalogs.get(channel)
        local_data = self.model_updater.get_local_versions(channel)
        active_ver = local_data.get("active_version", "")
        if remote_items is None:
            label.setText(f"当前: {active_ver or '内置'}")
            label.setStyleSheet("color: #059669;")
            return
        if not remote_items:
            label.setText(f"当前: {active_ver or '内置'}")
            label.setStyleSheet("color: #9CA3AF;")
            return
        newer_list = [r for r in remote_items if r.get("is_newer") and not r.get("is_cached")]
        if newer_list:
            label.setText(f"发现新版本: {newer_list[0].get('tag_name')}")
            label.setStyleSheet("color: #d97706;")
        else:
            label.setText(f"已是最新 ({active_ver or '内置'})")
            label.setStyleSheet("color: #059669;")

    def _check_all_dlss5_updates_silent(self):
        for ch in ("MODE_B", "MODE_A", "MODE_C", "NR_RTX50", "NR_RTX20_30_40"):
            self._check_dlss5_channel_online(ch, silent=True)

    def _check_dlss5_channel_online(self, channel: str, silent: bool = False):
        if channel == self._current_dlss5_mode() and hasattr(self, "lbl_addon_upd_status"):
            self.lbl_addon_upd_status.setText("检查中…")
            self.lbl_addon_upd_status.setStyleSheet("color: #0284c7;")
            self.btn_check_addon_upd.setEnabled(False)
        elif channel == self._current_nr_channel() and hasattr(self, "lbl_nr50_upd_status"):
            self.lbl_nr50_upd_status.setText("检查中…")
            self.lbl_nr50_upd_status.setStyleSheet("color: #0284c7;")
            self.btn_check_nr50_upd.setEnabled(False)

        mirror_prefix = self.get_effective_mirror_prefix()

        def _worker():
            ok, rels, err = self.model_updater.fetch_available_releases(
                channel, mirror_prefix=mirror_prefix, max_results=12
            )
            self.updater_signals.catalog_ready.emit(channel, ok, rels, "" if silent else err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_dlss5_catalog_ready(self, channel: str, ok: bool, releases: list, err: str):
        if channel == self._current_dlss5_mode() and hasattr(self, "btn_check_addon_upd"):
            self.btn_check_addon_upd.setEnabled(True)
        if channel == self._current_nr_channel() and hasattr(self, "btn_check_nr50_upd"):
            self.btn_check_nr50_upd.setEnabled(True)

        if ok:
            self._remote_catalogs[channel] = releases
            if channel == self._current_dlss5_mode():
                self._refresh_addon_version_combo()
            elif channel == self._current_nr_channel():
                self._refresh_nr50_version_combo()
        else:
            if channel == self._current_dlss5_mode() and hasattr(self, "lbl_addon_upd_status"):
                self.lbl_addon_upd_status.setText("检查失败" if err else "离线 (使用本地)")
                self.lbl_addon_upd_status.setStyleSheet("color: #9CA3AF;")
                self.lbl_addon_upd_status.setToolTip("检查一下网络，或切换加速节点后重试")
            elif channel == self._current_nr_channel() and hasattr(self, "lbl_nr50_upd_status"):
                self.lbl_nr50_upd_status.setText("检查失败" if err else "离线 (使用本地)")
                self.lbl_nr50_upd_status.setStyleSheet("color: #9CA3AF;")
                self.lbl_nr50_upd_status.setToolTip("检查一下网络，或切换加速节点后重试")

    def _apply_or_download_active_addon(self):
        mode = self._current_dlss5_mode()
        self._apply_or_download_dlss5_channel(mode, self.combo_addon_version, self.btn_apply_addon_upd, self.lbl_addon_upd_status)

    def _apply_or_download_nr50(self):
        self._apply_or_download_dlss5_channel(self._current_nr_channel(), self.combo_nr50_version, self.btn_apply_nr50_upd, self.lbl_nr50_upd_status)

    def _apply_or_download_dlss5_channel(self, channel: str, combo: QComboBox, btn: QPushButton, lbl: QLabel):
        data = combo.currentData()
        if not isinstance(data, dict):
            self._check_dlss5_channel_online(channel, silent=False)
            return
        if data.get("kind") == "local":
            ok, msg = self.model_updater.set_active_version(channel, data["tag"])
            self._refresh_plugin_assets()
            self._refresh_addon_version_combo()
            self._refresh_nr50_version_combo()
            if ok:
                extra = "\n\n注意：若当前游戏已注入旧版插件，请重新点击【一键注入 DLSS 5】以将新版写入游戏目录。" if self.selected_game else ""
                ModernDialog.info(self, "版本切换成功", msg + extra)
            else:
                ModernDialog.warning(self, "版本切换失败", msg)
            return

        rel = data.get("release") or {}
        tag = rel.get("tag_name", "")
        mirror_prefix = self.get_effective_mirror_prefix()
        btn.setEnabled(False)
        lbl.setText(f"下载 {tag}...")
        lbl.setStyleSheet("color: #0284c7;")

        token = DownloadCancelToken()
        self._active_cancel_token = token
        progress_dlg = ModernProgressDialog(
            self,
            title=f"在线升级 · {channel}",
            description=f"正在下载 {channel} ({tag})...",
            is_dark=getattr(self, "is_dark_mode", None),
            cancelable=True,
            defer_close_on_cancel=True,
        )
        progress_dlg.cancel_requested.connect(token.cancel)
        progress_dlg.set_indeterminate(f"正在连接下载节点 ({tag})...", "准备下载...")
        self._active_progress_dlg = progress_dlg
        tracker = DownloadSpeedTracker()

        def _dl_worker():
            def _prog(dl, total):
                spd = tracker.update(dl, total)
                if spd is not None:
                    self.updater_signals.download_progress.emit(channel, dl, total, spd)
            ok, msg = call_with_optional_cancel(
                self.model_updater.download_and_activate,
                channel, rel, mirror_prefix=mirror_prefix, progress_cb=_prog, cancel_check=token,
            )
            self.updater_signals.download_done.emit(channel, ok, msg)

        threading.Thread(target=_dl_worker, daemon=True).start()
        progress_dlg.show()

    def _on_dlss5_download_progress(self, channel: str, dl: int, total: int, speed: float):
        pct, detail = format_download_progress(dl, total, speed)
        if self._active_progress_dlg:
            self._active_progress_dlg.set_progress(pct if total > 0 else 50, f"正在下载 {channel} 模型/底座...", detail)
        if channel == self._current_dlss5_mode() and hasattr(self, "lbl_addon_upd_status"):
            self.lbl_addon_upd_status.setText(f"下载中 {detail}")
        elif channel == self._current_nr_channel() and hasattr(self, "lbl_nr50_upd_status"):
            self.lbl_nr50_upd_status.setText(f"下载中 {detail}")
        self.set_status(f"正在下载 {channel} 模型/底座: {detail}")

    def _on_dlss5_download_done(self, channel: str, ok: bool, msg: str):
        self._active_cancel_token = None
        cancelled = (msg == CANCELLED_ERROR_MSG)
        if hasattr(self, "btn_apply_addon_upd"):
            self.btn_apply_addon_upd.setEnabled(True)
        if hasattr(self, "btn_apply_nr50_upd"):
            self.btn_apply_nr50_upd.setEnabled(True)
        self._refresh_plugin_assets()
        self._refresh_addon_version_combo()
        self._refresh_nr50_version_combo()
        if self._active_progress_dlg:
            self._active_progress_dlg.finish(
                ok,
                "已取消下载" if cancelled else ("模型/底座更新成功！" if ok else "下载失败"),
                msg,
                auto_close_delay_ms=0,
            )
            self._active_progress_dlg = None
        if cancelled:
            self.set_status(f"已取消下载 {channel}")
        elif ok:
            self.set_status(f"模型/底座更新成功: {msg}")
            extra = "\n\n提示：请点击底部【一键注入 DLSS 5】将新版本写入当前游戏目录。"
            ModernDialog.info(self, "在线升级成功", msg + extra)
        else:
            self.set_status("模型/底座下载失败")
            ModernDialog.warning(self, "下载失败", msg + "\n\n请检查网络或切换镜像加速节点后重试。")

    def _import_local_dlss5_action(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "导入本地 DLSS 5 插件或运行库 (.addon64 / .dll)",
            "",
            "DLSS 5 插件/运行库 (*.addon64 *.addon32 *.dll)"
        )
        if not file_path:
            return
        ok, ch, msg = self.model_updater.import_local_file(file_path, preferred_channel=self._current_nr_channel() if file_path.lower().endswith(".dll") else self._current_dlss5_mode())
        if ok:
            if ch in ("MODE_A", "MODE_B", "MODE_C") and ch != self._current_dlss5_mode():
                self._sync_mode_selector(ch)
            self._refresh_plugin_assets()
            self._refresh_addon_version_combo()
            self._refresh_nr50_version_combo()
            ModernDialog.info(self, "本地导入成功", msg)
        else:
            ModernDialog.warning(self, "导入失败", msg)

    def _reset_dlss5_cache_action(self):
        if not ModernDialog.confirm(
            self,
            "恢复随包内置版本",
            "确定要清空在线下载/本地导入的模型与底座缓存，恢复为整合包随包内置版本吗？"
        ):
            return
        ok, msg = self.model_updater.clear_downloaded_cache()
        self._refresh_plugin_assets()
        self._refresh_addon_version_combo()
        self._refresh_nr50_version_combo()
        if ok:
            ModernDialog.info(self, "重置完成", msg)
        else:
            ModernDialog.warning(self, "重置失败", msg)

    # -----------------------------------------------------------------
    # Lecram Built-in Frame Generation Runtime & Compatibility Patches
    # -----------------------------------------------------------------
    def _refresh_lecram_fg_runtime_ui(self):
        if not hasattr(self, "lbl_lecram_fg_rt_status"):
            return
        st = check_lecram_fg_runtime_status()
        if st.get("ready"):
            self.lbl_lecram_fg_rt_status.setText("内置帧生成运行库已就绪 (Streamline + DLSS-G + DLSS)")
            self.lbl_lecram_fg_rt_status.setStyleSheet("color: #059669;")
        else:
            miss = ", ".join(st.get("missing_streamline", [])[:3])
            if not st.get("has_dlss"):
                miss = (miss + ", nvngx_dlss.dll").strip(", ")
            self.lbl_lecram_fg_rt_status.setText(f"缺少内置帧生成依赖 ({miss})，点击右侧一键补齐")
            self.lbl_lecram_fg_rt_status.setStyleSheet("color: #d97706;")

    def _prepare_lecram_fg_runtime_action(self):
        if hasattr(self, "btn_prepare_lecram_fg_rt"):
            self.btn_prepare_lecram_fg_rt.setEnabled(False)
        if hasattr(self, "lbl_lecram_fg_rt_status"):
            self.lbl_lecram_fg_rt_status.setText("正在下载并部署 Streamline 2.14.16 + DLSS-G 310.9.16...")
            self.lbl_lecram_fg_rt_status.setStyleSheet("color: #0284c7;")
        mirror_prefix = self.get_effective_mirror_prefix()

        token = DownloadCancelToken()
        self._active_cancel_token = token
        progress_dlg = ModernProgressDialog(
            self,
            title="补齐 Lecram 内置多帧生成运行库",
            description="正在下载 Streamline 2.14.16 + DLSS-G...",
            is_dark=getattr(self, "is_dark_mode", None),
            cancelable=True,
            defer_close_on_cancel=True,
        )
        progress_dlg.cancel_requested.connect(token.cancel)
        progress_dlg.set_indeterminate("正在准备下载运行库...", "连接镜像加速节点...")
        self._active_progress_dlg = progress_dlg
        tracker = DownloadSpeedTracker()

        def _worker():
            def _prog(lbl: str, dl: int, total: int):
                spd = tracker.update(dl, total)
                if spd is not None:
                    self.updater_signals.lecram_rt_progress.emit(lbl, dl, total, spd)
            ok, msg = call_with_optional_cancel(
                ensure_lecram_fg_runtime,
                mirror_prefix=mirror_prefix, progress_cb=_prog, cancel_check=token,
            )
            self.updater_signals.lecram_rt_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()
        progress_dlg.show()

    def _on_lecram_rt_progress(self, label: str, dl: int, total: int, speed: float):
        pct, detail = format_download_progress(dl, total, speed)
        if self._active_progress_dlg:
            self._active_progress_dlg.set_progress(pct if total > 0 else 50, f"正在下载 {label}...", detail)
        if hasattr(self, "lbl_lecram_fg_rt_status"):
            self.lbl_lecram_fg_rt_status.setText(f"正在下载 {label}: {detail}")
        self.set_status(f"正在补齐 Lecram 内置多帧生成运行库 ({label}): {detail}")

    def _on_lecram_rt_done(self, ok: bool, msg: str):
        self._active_cancel_token = None
        cancelled = (msg == CANCELLED_ERROR_MSG)
        if hasattr(self, "btn_prepare_lecram_fg_rt"):
            self.btn_prepare_lecram_fg_rt.setEnabled(True)
        self._refresh_lecram_fg_runtime_ui()
        if self._active_progress_dlg:
            self._active_progress_dlg.finish(
                ok,
                "已取消下载" if cancelled else ("Lecram 运行库部署成功！" if ok else "运行库补齐失败"),
                msg,
                auto_close_delay_ms=0,
            )
            self._active_progress_dlg = None
        if cancelled:
            self.set_status("已取消补齐 Lecram 运行库")
        elif ok:
            self.set_status("Lecram 内置多帧生成运行库已就绪！")
            ModernDialog.info(self, "Lecram 运行库部署成功", msg + "\n\n进游戏后按 Home 打开 NR 面板即可启用内置多帧生成（按 Shift + Home 打开 ReShade 菜单）。")
        else:
            self.set_status("Lecram 运行库下载失败")
            ModernDialog.warning(self, "运行库补齐失败", msg + "\n\n请检查网络或切换镜像加速节点后重试。")

    def _refresh_patches_status_ui(self):
        if not hasattr(self, "lbl_refw_status"):
            return
        td = self.selected_game.target_dir if self.selected_game else ""
        exe = self.selected_game.exe_name if self.selected_game else ""

        # 1. REFramework status + game auto-detection
        if td and os.path.isdir(td):
            det = detect_re_engine_game(td, exe)
            st_ref = get_reframework_status(td)
            if det.get("game_id") and hasattr(self, "combo_refw_game"):
                idx = self.combo_refw_game.findData(det["game_id"])
                if idx >= 0:
                    self.combo_refw_game.setCurrentIndex(idx)
            if st_ref.get("installed"):
                self.lbl_refw_status.setText(f"已安装 ({st_ref.get('game_name') or 'dinput8.dll'})")
                self.lbl_refw_status.setStyleSheet("color: #059669;")
                self.btn_refw_uninstall.setEnabled(True)
            else:
                self.lbl_refw_status.setText("未安装")
                self.lbl_refw_status.setStyleSheet("color: #9CA3AF;")
                self.btn_refw_uninstall.setEnabled(False)
            if det.get("is_re_engine") and det.get("supported"):
                self.lbl_refw_hint.setText(f"检测到卡普空 RE 引擎游戏！建议先安装 REFramework ({det.get('game_name') or '请确认型号'})，启动正常后再注入 DLSS 5。")
            else:
                self.lbl_refw_hint.setText("仅卡普空 RE 引擎游戏必装（若未自动识别游戏，可在下方下拉框手动选择对应游戏）。")

            # 2. GTA5 Red-Text Patch
            has_gta5 = get_file_patch_status(td, "gta5-reshade-redtext")
            self.lbl_patch_gta5.setText("已安装" if has_gta5 else "未安装")
            self.lbl_patch_gta5.setStyleSheet("color: #059669;" if has_gta5 else "color: #9CA3AF;")
            self.btn_patch_gta5.setText("卸载还原" if has_gta5 else "一键安装")

            # 3. ACE Proxy Signing Patch
            st_ace = get_ace_sign_status(td)
            has_ace = bool(st_ace.get("signed"))
            self.lbl_patch_ace.setText("已签名" if has_ace else "未签名")
            self.lbl_patch_ace.setStyleSheet("color: #059669;" if has_ace else "color: #9CA3AF;")
            self.btn_patch_ace.setText("还原未签名" if has_ace else "立即签名")

            # 4. FH6 Crash Patch
            has_fh6 = get_file_patch_status(td, "fh6-reshade-crash")
            self.lbl_patch_fh6.setText("已安装" if has_fh6 else "未安装")
            self.lbl_patch_fh6.setStyleSheet("color: #059669;" if has_fh6 else "color: #9CA3AF;")
            self.btn_patch_fh6.setText("卸载还原" if has_fh6 else "一键安装")
        else:
            self.lbl_refw_status.setText("未选择游戏")
            self.btn_refw_uninstall.setEnabled(False)
            for lbl, btn, txt in (
                (self.lbl_patch_gta5, self.btn_patch_gta5, "一键安装"),
                (self.lbl_patch_ace, self.btn_patch_ace, "立即签名"),
                (self.lbl_patch_fh6, self.btn_patch_fh6, "一键安装"),
            ):
                lbl.setText("未选择游戏")
                lbl.setStyleSheet("color: #9CA3AF;")
                btn.setText(txt)

    def _install_reframework_action(self):
        if not self.selected_game:
            ModernDialog.warning(self, "未选择游戏", "请先在顶部选择目标游戏目录！")
            return
        game_id = self.combo_refw_game.currentData() if hasattr(self, "combo_refw_game") else ""
        if not game_id:
            ModernDialog.warning(self, "请选择卡普空游戏", "请先在 REFramework 下拉框中选择对应的卡普空游戏型号！")
            return
        self.btn_refw_install.setEnabled(False)
        self.lbl_refw_status.setText("准备中...")
        self.lbl_refw_status.setStyleSheet("color: #0284c7;")
        mirror_prefix = self.get_effective_mirror_prefix()
        target_dir = self.selected_game.target_dir

        token = DownloadCancelToken()
        self._active_cancel_token = token
        progress_dlg = ModernProgressDialog(
            self,
            title="下载并安装 REFramework",
            description=f"正在下载 REFramework ({game_id})...",
            is_dark=getattr(self, "is_dark_mode", None),
            cancelable=True,
            defer_close_on_cancel=True,
        )
        progress_dlg.cancel_requested.connect(token.cancel)
        progress_dlg.set_indeterminate(f"正在准备下载 REFramework ({game_id})...", "连接镜像加速节点...")
        self._active_progress_dlg = progress_dlg
        tracker = DownloadSpeedTracker()

        def _worker():
            def _prog(dl: int, total: int):
                spd = tracker.update(dl, total)
                if spd is not None:
                    self.updater_signals.refw_progress.emit(dl, total, spd)

            ok, msg = call_with_optional_cancel(
                install_reframework,
                target_dir,
                game_id,
                mirror_prefix=mirror_prefix,
                progress_cb=_prog,
                cancel_check=token,
            )
            self.updater_signals.refw_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()
        progress_dlg.show()

    def _on_refw_progress(self, dl: int, total: int, speed: float):
        pct, detail = format_download_progress(dl, total, speed)
        if self._active_progress_dlg:
            self._active_progress_dlg.set_progress(pct if total > 0 else 50, "正在下载 REFramework...", detail)
        if hasattr(self, "lbl_refw_status"):
            self.lbl_refw_status.setText(f"下载中 {detail}")
        self.set_status(f"正在下载 REFramework: {detail}")

    def _on_refw_done(self, ok: bool, msg: str):
        self._active_cancel_token = None
        cancelled = (msg == CANCELLED_ERROR_MSG)
        if hasattr(self, "btn_refw_install"):
            self.btn_refw_install.setEnabled(True)
        self._refresh_patches_status_ui()
        if self._active_progress_dlg:
            self._active_progress_dlg.finish(
                ok,
                "已取消下载" if cancelled else ("REFramework 安装成功！" if ok else "REFramework 安装失败"),
                msg,
                auto_close_delay_ms=0,
            )
            self._active_progress_dlg = None
        if cancelled:
            self.set_status("已取消下载 REFramework")
        elif ok:
            self.set_status("REFramework 安装成功")
            ModernDialog.info(self, "REFramework 安装成功", msg)
        else:
            self.set_status("REFramework 安装失败")
            ModernDialog.warning(self, "REFramework 安装失败", msg)

    def _uninstall_reframework_action(self):
        if not self.selected_game:
            return
        ok, msg = uninstall_reframework(self.selected_game.target_dir)
        self._refresh_patches_status_ui()
        if ok:
            ModernDialog.info(self, "REFramework 已卸载", msg)
        else:
            ModernDialog.warning(self, "卸载失败", msg)

    def _toggle_gta5_patch_action(self):
        if not self.selected_game:
            ModernDialog.warning(self, "未选择游戏", "请先在顶部选择目标游戏！")
            return
        td = self.selected_game.target_dir
        if get_file_patch_status(td, "gta5-reshade-redtext"):
            ok, msg = uninstall_file_patch(td, "gta5-reshade-redtext")
        else:
            ok, msg = install_file_patch(td, "gta5-reshade-redtext")
        self._refresh_patches_status_ui()
        ModernDialog.info(self, "GTA5 增强版红字补丁", msg) if ok else ModernDialog.warning(self, "操作失败", msg)

    def _toggle_fh6_patch_action(self):
        if not self.selected_game:
            ModernDialog.warning(self, "未选择游戏", "请先在顶部选择目标游戏！")
            return
        td = self.selected_game.target_dir
        if get_file_patch_status(td, "fh6-reshade-crash"):
            ok, msg = uninstall_file_patch(td, "fh6-reshade-crash")
        else:
            from apps.app6_dlss5.engine.patches import has_rne_steamclient
            if not has_rne_steamclient(td):
                confirmed = ModernDialog.confirm(
                    self,
                    "检测到当前为 Steam 正版环境",
                    "此补丁 (version.dll + version_rne.dll) 仅适用于使用 steamclient64.rne 的离线/RNE 版本。\n\n"
                    "当前未检测到 steamclient64.rne，在 Steam 正版地平线 6 中安装该补丁会劫持 Steam 注册表句柄，"
                    "导致启动 5 秒内闪退！\n\n确定仍要强制安装吗？",
                )
                if not confirmed:
                    return
            ok, msg = install_file_patch(td, "fh6-reshade-crash")
        self._refresh_patches_status_ui()
        ModernDialog.info(self, "地平线 6 补丁", msg) if ok else ModernDialog.warning(self, "操作失败", msg)

    def _toggle_ace_sign_action(self):
        if not self.selected_game:
            ModernDialog.warning(self, "未选择游戏", "请先在顶部选择目标游戏！")
            return
        td = self.selected_game.target_dir
        if get_ace_sign_status(td).get("signed"):
            ok, msg = restore_signed_proxy_dlls(td, remove_cert=False)
        else:
            ok, msg = sign_proxy_dlls_for_ace(td)
        self._refresh_patches_status_ui()
        ModernDialog.info(self, "代理 DLL 数字签名补丁", msg) if ok else ModernDialog.warning(self, "签名操作未通过", msg)

    # -----------------------------------------------------------------
    # Theme Switching
    # -----------------------------------------------------------------
    def _on_theme_changed(self, theme_name: str):
        self._apply_theme_styles(theme_name == "dark")

    def _apply_theme_styles(self, is_dark: bool):
        try:
            apply_dm_window_frame(self, is_dark)
        except Exception:
            pass

        has_wp = bool(getattr(self, "wallpaper_pixmap", None) and not self.wallpaper_pixmap.isNull() and getattr(self, "wallpaper_config", {}).get("enabled", False))
        card_op = max(0.50, float(getattr(self, "wallpaper_config", {}).get("card_opacity", 0.86)))

        if hasattr(self, "card_game"):
            self.card_game.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_op)
        from common.fluent_icons import fluent_page_surface_bg, fluent_card_surface_bg
        card_eff_op = max(0.92, card_op)
        if hasattr(self, "card_game"):
            self.card_game.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_eff_op)
        if hasattr(self, "card_rhi"):
            self.card_rhi.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_eff_op)
        if hasattr(self, "card_plugin"):
            self.card_plugin.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_eff_op)
        if hasattr(self, "card_hook"):
            self.card_hook.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_eff_op)
        if hasattr(self, "card_patches"):
            self.card_patches.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_eff_op)
        if hasattr(self, "card_status"):
            self.card_status.apply_theme(is_dark, wallpaper_active=has_wp, card_opacity=card_eff_op)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.apply_theme(is_dark)
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_theme(is_dark)
        self._style_nav_rail(is_dark)

        from common.fluent_icons import fluent_controls_qss
        page_bg = fluent_page_surface_bg(is_dark, wallpaper_active=has_wp, card_opacity=card_op)
        if hasattr(self, "scroll") and self.scroll:
            scrollbar_qss = SCROLLBAR_DARK_QSS if is_dark else SCROLLBAR_LIGHT_QSS
            self.scroll.setStyleSheet(scrollbar_qss + "\nQScrollArea { background: transparent; border: none; }")
            self.scroll.viewport().setObjectName("DLSS5ScrollViewport")
            self.scroll.viewport().setStyleSheet(f"QWidget#DLSS5ScrollViewport {{ background-color: {page_bg}; }}")
            if self.scroll.widget():
                self.scroll.widget().setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
                self.scroll.widget().setStyleSheet(f"QWidget#DLSS5ScrollContainer {{ background-color: {page_bg}; }}")

        bg = "transparent" if has_wp else ("#202020" if is_dark else "#F3F3F3")
        input_bg = "#323232" if is_dark else "#FFFFFF"
        text_color = "#FFFFFF" if is_dark else "#1A1A1A"
        border_color = "#424242" if is_dark else "#D8D8D8"
        sub_text_color = "#C6C6C6" if is_dark else "#555555"

        if hasattr(self, "game_info_frame"):
            self.game_info_frame.setStyleSheet(f"""
                QFrame#DLSS5GameInfoFrame {{
                    background: {'#303030' if is_dark else '#F6F6F6'};
                    border: 1px solid {border_color};
                    border-radius: 6px;
                }}
            """)

        if hasattr(self, "online_update_frame"):
            self.online_update_frame.setStyleSheet(f"""
                QFrame#DLSS5OnlineUpdateFrame {{
                    background: {'#303030' if is_dark else '#F6F6F6'};
                    border: 1px solid {border_color};
                    border-radius: 6px;
                }}
            """)

        if hasattr(self, "refw_box"):
            self.refw_box.setStyleSheet(f"""
                QFrame#DLSS5RefwBox {{
                    background: {'#303030' if is_dark else '#F6F6F6'};
                    border: 1px solid {border_color};
                    border-radius: 6px;
                }}
            """)

        if hasattr(self, "lecram_fg_frame"):
            self.lecram_fg_frame.setStyleSheet(f"""
                QFrame#DLSS5LecramFgFrame {{
                    background: {'rgba(96, 205, 255, 0.10)' if is_dark else 'rgba(0, 103, 192, 0.06)'};
                    border: 1px solid {'rgba(96, 205, 255, 0.28)' if is_dark else 'rgba(0, 103, 192, 0.22)'};
                    border-radius: 6px;
                }}
            """)

        self.central_widget.setStyleSheet(
            fluent_controls_qss(is_dark) + f"""
            QWidget#RootContainer {{
                background-color: {bg};
            }}
            QScrollArea {{
                background: transparent;
                border: none;
            }}
            #dlss5_head_title {{
                color: {text_color};
            }}
            #dlss5_sub_title {{
                color: {sub_text_color};
            }}
            QPushButton {{
                background-color: {input_bg};
                color: {text_color};
                border: 1px solid {border_color};
                border-radius: 6px;
                padding: 5px 12px;
            }}
            QPushButton:hover {{
                background-color: {'#3B3B3B' if is_dark else '#EAEAEA'};
                border-color: {'#60CDFF' if is_dark else '#0067C0'};
            }}
            QLabel {{
                color: {text_color};
                background: transparent;
                border: none;
            }}
        """
        )


def main():
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication(sys.argv)
    app_font = QFont("Microsoft YaHei UI", 10)
    app_font.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
    app.setFont(app_font)

    from dm_ui_core import DMStandaloneWindow
    from qfluentwidgets import FluentIcon as FIF
    from apps.app6_dlss5.fluent_page import DLSS5ModulePage

    page = DLSS5ModulePage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - DLSS 5 插件一键注入",
        nav_icon=FIF.DEVELOPER_TOOLS,
        nav_text="DLSS 5 神经重构",
    )
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
