"""
Universal MFG Patcher - High-DPI Modern Frameless Qt UI with Light/Dark Themes.
Updated:
- RHI (ReShade HDR Installer) Full Integration
- Beautiful Themed Secondary Dialogs (ModernDialog, no native Windows popups)
- Fixed QTableWidget black corners and empty area artifacts
- Clear Target Game status and manifest details in Restore/Backup page
- High-res Multi-Frame Generation Icons across window, taskbar, and UI badges
- Support for Domestic Games (燕云十六声, 鹰角终末地, 黑神话, WeGame, etc.)
"""

import sys
import os
import shutil
import ctypes
import json
import threading
import re
from pathlib import Path
from typing import Optional, List, Dict, Tuple, Any

# Windows Taskbar Icon AppUserModelID
if sys.platform == "win32":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("UniversalMFG.Patcher.1.0")
    except Exception:
        pass

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal, QObject, QPoint, QTimer, QEvent, QFileSystemWatcher, QSize
from PySide6.QtGui import QIcon, QPixmap, QColor, QFont, QGuiApplication, QCursor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QComboBox, QFrame, QFileDialog, QDialog,
    QGridLayout, QStackedWidget, QTableWidget, QTableWidgetItem,
    QHeaderView, QLineEdit, QScrollArea, QSizePolicy,
    QTextBrowser, QTabWidget, QCheckBox, QSlider, QButtonGroup,
    QListWidget, QListWidgetItem, QAbstractItemView
)
from ctypes import wintypes

CURRENT_DIR = Path(__file__).resolve().parent
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

# Toolbox common config & theme
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from common.config_manager import get_global_theme, set_global_theme
from common.process_picker_dialog import RunningProcessPickerDialog
from common.ui_theme import CaptionButton, CaptionButtonType, ModernProgressDialog, ProgressSignalBridge, theme_toggle_icon
from common.dm_ui_core import DMSizeGrip, apply_dm_window_frame, ModernDialog, SCROLLBAR_LIGHT_QSS, SCROLLBAR_DARK_QSS
from common.fluent_icons import (
    FluentNavRail, FluentPageHeader, FluentSectionHeader, FluentSettingsCard,
    FluentTagChip, animate_dialog_entrance, animate_page_transition,
    enable_windows_dpi_awareness, fluent_button_qss, fluent_card_surface_bg,
    fluent_controls_qss, fluent_icon, fluent_page_surface_bg, fluent_palette,
    fluent_pixmap, strip_leading_emoji,
)
from common.game_library_widget import DLSSSwapperGameLibraryWidget, GamePosterThumbnail, resolve_game_badge
from common.game_detail_dialog import GameDetailInjectDialog
from common.wallpaper_manager import (
    load_wallpaper_config, resolve_cached_image_path,
    render_wallpaper_background, get_acrylic_qss_styles,
    GLOBAL_WALLPAPER_NOTIFIER, DMWallpaperDialog,
    GLOBAL_WALLPAPER_CONFIG_PATH
)

# Core modules
from core.models import BackendType, QualificationStatus, GameInfo
from core.scanner import GameScanner
from core.game_cache import GameCacheManager
from core.updater import ComponentUpdater, DEFAULT_MIRRORS, MIRROR_SOURCES
from common.app_updater import MirrorSpeedTestWorker
from common.addon_updater_core import (
    CANCELLED_ERROR_MSG,
    DownloadCancelToken,
    DownloadSpeedTracker,
    call_with_optional_cancel,
    format_download_progress,
)
from core.patcher import PatchEngine
from core.rollback import RollbackEngine
from core.rhi_installer import RHIInstaller
from core.utils import get_system_gpu_name, is_rtx_40_or_newer, is_rtx_20_or_30_series, is_amd_gpu
from core.ini_sync import IniConfigManager
from core.optiscaler_config import (
    DEFAULT_OPTISCALER_PRESET,
    DEFAULT_RESHADE_PRESET,
    DEFAULT_MODE_A_PRESET,
    DEFAULT_DLSSG_SM86_PRESET,
    load_optiscaler_preset,
    save_optiscaler_preset,
    load_reshade_preset,
    save_reshade_preset,
    load_mode_a_preset,
    save_mode_a_preset,
    load_dlssg_sm86_preset,
    save_dlssg_sm86_preset,
    get_preset_summary,
    get_reshade_preset_summary,
    get_mode_a_preset_summary,
    get_dlssg_sm86_preset_summary
)

class WorkerSignals(QObject):
    scan_finished = Signal(list)
    update_finished = Signal(list)
    rhi_finished = Signal(bool, str)
    status_updated = Signal(str)
    progress_updated = Signal(int, str, str)  # val (0-100), text, detail
    component_catalog_ready = Signal(str, bool, list, str)  # backend_key, ok, releases, err
    single_component_done = Signal(str, bool, str)  # backend_key, ok, msg

# ----------------- CUSTOM THEMED MODAL DIALOG -----------------
# ModernDialog is now globally centralized in common.dm_ui_core for 100% unified design system.

from apps.app2_mfg.fluent_dialogs import ModernTranslationGuideDialog, OptiScalerPresetDialog  # noqa: E402,F401
from common.fluent_dialogs import ModernRHIGuideDialog  # noqa: E402,F401  (native Fluent)


# ----------------- CUSTOM MULTI-FRAME GENERATION PRESET DIALOG -----------------
# OptiScalerPresetDialog is provided by apps.app2_mfg.fluent_dialogs (native Fluent)

# ----------------- QSS THEMES -----------------
LIGHT_THEME = """
    QMainWindow {
        background: transparent;
    }
    QWidget#CentralWidget {
        background-color: #F5F5F5;
        border: none;
    border-radius: 8px;
    }
    QWidget#Sidebar {
        background-color: #FFFFFF;
        border-top-left-radius: 0px;
        border-bottom-left-radius: 16px;
        border-right: 1px solid #E5E5E5;
    }
    QWidget#TitleBar {
        background-color: #FFFFFF;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
        border-bottom: 1px solid #E5E5E5;
    }
    QLabel {
        color: #2A2B2C;
    }

    /* 图2右上角标题栏按钮 */
    QPushButton.title-btn {
        background-color: transparent;
        color: #9CA3AF;
        border: none;
        border-radius: 6px;
        font-size: 14px;
        font-weight: 600;
        min-width: 34px;
        max-width: 34px;
        min-height: 28px;
        max-height: 28px;
    }
    QPushButton#TitleBtnMax, QPushButton.TitleBtnMax {
        font-size: 17px;
        font-weight: 700;
    }
    QPushButton.title-btn:hover {
        background-color: #E5E5E5;
        color: #292929;
    }
    QPushButton.title-close-btn:hover {
        background-color: #EF4444;
        color: #FFFFFF;
    }
    QPushButton.theme-toggle-btn, QPushButton#ThemeToggleBtn {
    background-color: transparent;
    color: #3A3A3A;
    border: none;
    border-radius: 10px;
    padding: 4px 6px;
    min-height: 24px;
}
    QPushButton.theme-toggle-btn:hover, QPushButton#ThemeToggleBtn:hover { background-color: #EFEFEF; border: none; }

    /* 图1优化：现代化极简 6px 细致圆角滑动条 (全软件统一) */
    QScrollBar:vertical {
        border: none;
        background: transparent;
        width: 6px;
        margin: 0px;
        border-radius: 3px;
    }
    QScrollBar::handle:vertical {
        background: #D4D4D4;
        min-height: 24px;
        border-radius: 3px;
    }
    QScrollBar::handle:vertical:hover {
        background: #94A3B8;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
        width: 0px;
        background: transparent;
        border: none;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: transparent;
    }
    QScrollBar:horizontal {
        border: none;
        background: transparent;
        height: 0px;
        width: 0px;
        margin: 0px;
    }
    QScrollBar::handle:horizontal {
        background: transparent;
        min-width: 0px;
        height: 0px;
    }
    QScrollBar::handle:horizontal:hover {
        background: transparent;
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0px;
        height: 0px;
        background: transparent;
        border: none;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: transparent;
    }

    /* Sidebar Navigation */
    QPushButton.nav-btn {
        background-color: transparent;
        color: #9CA3AF;
        border: none;
        border-radius: 12px;
        padding: 10px 16px;
        text-align: left;
        font-size: 13px;
        font-weight: 600;
    }
    QPushButton.nav-btn:hover {
        background-color: #EFEFEF;
        color: #2A2B2C;
    }
    QPushButton.nav-btn-active {
        background-color: #E8E8E8;
        color: #1A1A1A;
        font-weight: bold;
        border-radius: 12px;
        padding: 10px 16px;
        text-align: left;
        font-size: 13px;
    }

    /* Cards */
    QFrame.card {
        background-color: #FFFFFF;
        border: 1px solid #E5E5E5;
        border-radius: 16px;
    }
    QFrame.card:hover {
        border-color: #A7F3D0;
    }

    /* Dropdowns */
    QComboBox {
        background-color: #ffffff;
        border: 1px solid #D4D4D4;
        border-radius: 8px;
        padding: 7px 12px;
        font-size: 13px;
        color: #292929;
    }
    QComboBox:hover {
        border: 1px solid #94a3b8;
    }
    /* Native chevron (see the combo helper above). */
    QComboBox QAbstractItemView,
    QComboBox QListView,
    QComboBoxPrivateContainer,
    QListView#combo_popup {
        background-color: #ffffff;
        color: #292929;
        selection-background-color: #F5F5F5;
        selection-color: #2F8F5B;
        border: 1px solid #D4D4D4;
        border-radius: 8px;
        padding: 4px;
        outline: none;
    }
    QComboBox QAbstractItemView::item,
    QComboBox QListView::item {
        min-height: 30px;
        padding: 4px 10px;
        color: #292929;
        background-color: #ffffff;
    }
    QComboBox QAbstractItemView::item:hover,
    QComboBox QListView::item:hover {
        background-color: #EFEFEF;
        color: #2F8F5B;
    }
    QComboBox QAbstractItemView::item:selected,
    QComboBox QListView::item:selected {
        background-color: #F5F5F5;
        color: #2F8F5B;
    }

    /* Buttons */
    QPushButton.card-action-btn {
        background-color: transparent;
        color: #2F8F5B;
        border: none;
        font-size: 13px;
        font-weight: bold;
        text-align: left;
    }
    QPushButton.card-action-btn:hover {
        color: #26784C;
    }
    QPushButton.primary-btn {
        background-color: #8FE3B0;
        color: #10231A;
        border: none;
        border-radius: 10px;
        padding: 11px 24px;
        font-size: 14px;
        font-weight: bold;
    }
    QPushButton.primary-btn:hover {
        background-color: #7ED9A2;
    }
    QPushButton.secondary-btn {
        background-color: #E5E5E5;
        color: #3A3A3A;
        border: none;
        border-radius: 10px;
        padding: 11px 22px;
        font-size: 13px;
        font-weight: 600;
    }
    QPushButton.secondary-btn:hover {
        background-color: #D4D4D4;
        color: #292929;
    }
    QPushButton.warning-btn {
        background-color: #fee2e2;
        color: #b91c1c;
        border: 1px solid #fca5a5;
        border-radius: 10px;
        padding: 11px 22px;
        font-size: 13px;
        font-weight: bold;
    }
    QPushButton.warning-btn:hover {
        background-color: #fecaca;
    }
    QFrame#BottomActionBar {
        background-color: #ffffff;
        border-top: 1px solid #E5E5E5;
        border-bottom-right-radius: 16px;
    }
    QStackedWidget {
        border-bottom-right-radius: 16px;
    }

    /* Table & Header - Eliminate dark corner blocks! */
    QTableWidget {
        background-color: #ffffff;
        alternate-background-color: #F5F5F5;
        border: 1px solid #E5E5E5;
        border-radius: 12px;
        gridline-color: #EFEFEF;
        color: #292929;
    }
    QHeaderView {
        background-color: #F5F5F5;
        border: none;
    }
    QHeaderView::section {
        background-color: #F5F5F5;
        color: #4A4A4A;
        font-weight: bold;
        border: none;
        border-bottom: 1px solid #E5E5E5;
        padding: 8px 10px;
    }
    QTableCornerButton::section {
        background-color: #F5F5F5;
        border: none;
    }
    QLineEdit {
        background-color: #ffffff;
        border: 1px solid #D4D4D4;
        border-radius: 8px;
        padding: 6px 12px;
        color: #292929;
    }
    QTabBar::scroller {
        width: 38px;
    }
    QTabBar QToolButton {
        background-color: #2F8F5B;
        color: #ffffff;
        border: 1px solid #26784C;
        border-radius: 6px;
        margin: 1px;
        padding: 2px;
        font-weight: bold;
        min-width: 22px;
        min-height: 22px;
    }
    QTabBar QToolButton:hover {
        background-color: #26784C;
    }
    QTabBar QToolButton:disabled {
        background-color: #E5E5E5;
        border-color: #D4D4D4;
        color: #94a3b8;
    }
"""

DARK_THEME = """
    QMainWindow {
        background: transparent;
    }
    QWidget#CentralWidget {
        background-color: #292929;
        border: none;
    border-radius: 8px;
    }
    QWidget#Sidebar {
        background-color: #2A2B2C;
        border-top-left-radius: 0px;
        border-bottom-left-radius: 16px;
        border-right: 1px solid #3A3A3A;
    }
    QWidget#TitleBar {
        background-color: #292929;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
        border-bottom: 1px solid #3A3A3A;
    }
    QLabel {
        color: #E8E8E8;
    }

    /* 图2右上角标题栏按钮 */
    QPushButton.title-btn {
        background-color: transparent;
        color: #A0A0A0;
        border: none;
        border-radius: 6px;
        font-size: 14px;
        font-weight: 600;
        min-width: 34px;
        max-width: 34px;
        min-height: 28px;
        max-height: 28px;
    }
    QPushButton#TitleBtnMax, QPushButton.TitleBtnMax {
        font-size: 17px;
        font-weight: 700;
    }
    QPushButton.title-btn:hover {
        background-color: #3A3A3A;
        color: #FFFFFF;
    }
    QPushButton.title-close-btn:hover {
        background-color: #EF4444;
        color: #FFFFFF;
    }
    QPushButton.theme-toggle-btn, QPushButton#ThemeToggleBtn {
    background-color: transparent;
    color: #E8E8E8;
    border: none;
    border-radius: 10px;
    padding: 4px 6px;
    min-height: 24px;
}
    QPushButton.theme-toggle-btn:hover, QPushButton#ThemeToggleBtn:hover { background-color: #3A3A3A; border: none; }

    /* 图1优化：现代化暗色极简 6px 细致圆角滑动条 (全软件统一) */
    QScrollBar:vertical {
        border: none;
        background: transparent;
        width: 6px;
        margin: 0px;
        border-radius: 3px;
    }
    QScrollBar::handle:vertical {
        background: #3A3A3A;
        min-height: 24px;
        border-radius: 3px;
    }
    QScrollBar::handle:vertical:hover {
        background: #4A4A4A;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
        width: 0px;
        background: transparent;
        border: none;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: transparent;
    }
    QScrollBar:horizontal {
        border: none;
        background: transparent;
        height: 0px;
        width: 0px;
        margin: 0px;
    }
    QScrollBar::handle:horizontal {
        background: transparent;
        min-width: 0px;
        height: 0px;
    }
    QScrollBar::handle:horizontal:hover {
        background: transparent;
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        width: 0px;
        height: 0px;
        background: transparent;
        border: none;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: transparent;
    }

    /* Sidebar Navigation */
    QPushButton.nav-btn {
        background-color: transparent;
        color: #A0A0A0;
        border: none;
        border-radius: 10px;
        padding: 10px 14px;
        text-align: left;
        font-size: 13px;
        font-weight: 600;
    }
    QPushButton.nav-btn:hover {
        background-color: #3A3A3A;
        color: #ffffff;
    }
    QPushButton.nav-btn-active {
        background-color: #303132;
        color: #FFFFFF;
        font-weight: bold;
        border-radius: 10px;
        padding: 10px 14px;
        text-align: left;
        font-size: 13px;
    }

    /* Cards */
    QFrame.card {
        background-color: #2A2B2C;
        border: 1px solid #3A3A3A;
        border-radius: 14px;
    }
    QFrame.card:hover {
        border: 1px solid #4A4A4A;
    }

    /* Dropdowns */
    QComboBox {
        background-color: #292929;
        border: 1px solid #4A4A4A;
        border-radius: 8px;
        padding: 7px 12px;
        font-size: 13px;
        color: #E8E8E8;
    }
    QComboBox:hover {
        border: 1px solid #8A8A8A;
    }
    /* Native chevron (see the combo helper above). */
    QComboBox QAbstractItemView,
    QComboBox QListView,
    QComboBoxPrivateContainer,
    QListView#combo_popup {
        background-color: #2A2B2C;
        color: #E8E8E8;
        selection-background-color: #1e3a8a;
        selection-color: #A7F3D0;
        border: 1px solid #4A4A4A;
        border-radius: 8px;
        padding: 4px;
        outline: none;
    }
    QComboBox QAbstractItemView::item,
    QComboBox QListView::item {
        min-height: 30px;
        padding: 4px 10px;
        color: #E8E8E8;
        background-color: #2A2B2C;
    }
    QComboBox QAbstractItemView::item:hover,
    QComboBox QListView::item:hover {
        background-color: #3A3A3A;
        color: #A7F3D0;
    }
    QComboBox QAbstractItemView::item:selected,
    QComboBox QListView::item:selected {
        background-color: #1e3a8a;
        color: #A7F3D0;
    }

    /* Buttons */
    QPushButton.card-action-btn {
        background-color: transparent;
        color: #A7F3D0;
        border: none;
        font-size: 13px;
        font-weight: bold;
        text-align: left;
    }
    QPushButton.card-action-btn:hover {
        color: #A7F3D0;
    }
    QPushButton.primary-btn {
        background-color: #8FE3B0;
        color: #10231A;
        border: none;
        border-radius: 10px;
        padding: 11px 24px;
        font-size: 14px;
        font-weight: bold;
    }
    QPushButton.primary-btn:hover {
        background-color: #7ED9A2;
    }
    QPushButton.secondary-btn {
        background-color: #3A3A3A;
        color: #DDDDDD;
        border: none;
        border-radius: 10px;
        padding: 11px 22px;
        font-size: 13px;
        font-weight: 600;
    }
    QPushButton.secondary-btn:hover {
        background-color: #4A4A4A;
        color: #ffffff;
    }
    QPushButton.warning-btn {
        background-color: #7f1d1d;
        color: #fecaca;
        border: 1px solid #b91c1c;
        border-radius: 10px;
        padding: 11px 22px;
        font-size: 13px;
        font-weight: bold;
    }
    QPushButton.warning-btn:hover {
        background-color: #991b1b;
    }
    QFrame#BottomActionBar {
        background-color: #292929;
        border-top: 1px solid #3A3A3A;
        border-bottom-right-radius: 16px;
    }
    QStackedWidget {
        border-bottom-right-radius: 16px;
    }

    /* Table & Header - Eliminate dark corner blocks! */
    QTableWidget {
        background-color: #2A2B2C;
        alternate-background-color: #292929;
        border: 1px solid #3A3A3A;
        border-radius: 12px;
        gridline-color: #3A3A3A;
        color: #E8E8E8;
    }
    QHeaderView {
        background-color: #292929;
        border: none;
    }
    QHeaderView::section {
        background-color: #292929;
        color: #A0A0A0;
        font-weight: bold;
        border: none;
        border-bottom: 1px solid #3A3A3A;
        padding: 8px 10px;
    }
    QTableCornerButton::section {
        background-color: #292929;
        border: none;
    }
    QLineEdit {
        background-color: #292929;
        border: 1px solid #4A4A4A;
        border-radius: 8px;
        padding: 6px 12px;
        color: #E8E8E8;
    }
    QTabBar::scroller {
        width: 38px;
    }
    QTabBar QToolButton {
        background-color: #6FD398;
        color: #ffffff;
        border: 1px solid #6FD398;
        border-radius: 6px;
        margin: 1px;
        padding: 2px;
        font-weight: bold;
        min-width: 22px;
        min-height: 22px;
    }
    QTabBar QToolButton:hover {
        background-color: #6FD398;
    }
    QTabBar QToolButton:disabled {
        background-color: #3A3A3A;
        border-color: #4A4A4A;
        color: #8A8A8A;
    }
"""

class ModernMFGGUI(QMainWindow):
    BORDER_SIZE = 6

    def __init__(self):
        super().__init__()
        from common.ui_theme import install_combo_arrows
        from common.wallpaper_manager import (
            load_wallpaper_config, resolve_cached_image_path,
            render_wallpaper_background, get_acrylic_qss_styles,
            GLOBAL_WALLPAPER_NOTIFIER, DMWallpaperDialog,
            GLOBAL_WALLPAPER_CONFIG_PATH
        )
        install_combo_arrows(QApplication.instance())
        self.setWindowTitle("DM工具箱 - DLSS多帧生成补丁")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.BORDER_SIZE = 7
        self.CORNER_SIZE = 20

        # Enable Windows 11 DWM native smooth rounded corners & immersive titlebar
        try:
            import ctypes
            hwnd = int(self.winId())
            corner_val = ctypes.c_int(2)  # DWMWCP_ROUND = 2
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_val), ctypes.sizeof(corner_val))
            dark_val = ctypes.c_int(1 if (get_global_theme() == "dark") else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
        except Exception:
            pass

        # Responsive screen adaptation
        screen = QGuiApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            target_w = min(int(avail.width() * 0.92), max(960, min(1200, int(avail.width() * 0.78))))
            target_h = min(int(avail.height() * 0.88), max(640, min(800, int(avail.height() * 0.80))))
            self.resize(target_w, target_h)
            min_w = min(820, max(600, int(avail.width() * 0.65)))
            min_h = min(540, max(420, int(avail.height() * 0.60)))
            self.setMinimumSize(min_w, min_h)
        else:
            self.resize(1120, 750)
            self.setMinimumSize(820, 540)

        # Drag & Resize tracking
        self._is_dragging = False
        self._drag_pos = QPoint()
        self._resize_edge = 0
        self._resize_start_pos = QPoint()
        self._resize_start_geom = self.geometry()
        self._edge_cursor_active = False

        qApp = QApplication.instance()
        if qApp:
            qApp.installEventFilter(self)

        # Base directory for persistent cache (beside .exe when frozen)
        if getattr(sys, 'frozen', False):
            self.base_dir = os.path.dirname(sys.executable)
        else:
            self.base_dir = str(Path(__file__).parent)

        # Set Window and Taskbar Icon
        icon_path = self.get_asset_path("mfg_icon.png")
        if os.path.exists(icon_path):
            app_icon = QIcon(icon_path)
            self.setWindowIcon(app_icon)
            QApplication.setWindowIcon(app_icon)

        # High-DPI font setup
        font = QtGui.QFont("Microsoft YaHei UI", 10)
        font.setStyleStrategy(QtGui.QFont.StyleStrategy.PreferAntialias)
        self.setFont(font)

        # Core logic
        self.updater = ComponentUpdater(legacy_root_dir=self.base_dir)
        self.scanner = GameScanner()
        self.patcher = PatchEngine(self.updater)
        self.rollback = RollbackEngine()
        self.rhi = RHIInstaller(cache_dir=str(self.updater.cache_dir))
        self.speed_test_worker: Optional[MirrorSpeedTestWorker] = None
        self.mirror_speed_results: Dict[str, Any] = {}
        self.best_mirror_id: str = "ghproxy_com"

        self.signals = WorkerSignals()
        self.signals.scan_finished.connect(self._on_scan_finished)
        self.signals.update_finished.connect(self._on_update_finished)
        self.signals.rhi_finished.connect(self._on_rhi_finished)
        self.signals.status_updated.connect(self._on_status_updated)
        self.signals.progress_updated.connect(self._on_progress_updated)
        self.signals.component_catalog_ready.connect(self._on_component_catalog_ready)
        self.signals.single_component_done.connect(self._on_single_component_done)

        self._component_ui_rows: Dict[str, Dict[str, Any]] = {}
        self._remote_releases_cache: Dict[str, List[Dict[str, Any]]] = {}

        self._active_progress_dlg: Optional[ModernProgressDialog] = None
        self._active_cancel_token: Optional[DownloadCancelToken] = None
        self.games: List[GameInfo] = []
        self.selected_game: Optional[GameInfo] = None
        self.is_dark_mode: bool = (get_global_theme() == "dark")
        self.drag_position = QPoint()
        self.subapp_id = "app2_mfg"
        self.wallpaper_pixmap = None
        self.wallpaper_config = load_wallpaper_config("app2_mfg")
        if self.wallpaper_config.get("enabled", False):
            img_path = resolve_cached_image_path(self.wallpaper_config.get("cached_image_path", ""))
            if img_path and img_path.exists():
                self.wallpaper_pixmap = QPixmap(str(img_path))
        self._last_wallpaper_mtime = 0
        if GLOBAL_WALLPAPER_CONFIG_PATH.exists():
            try:
                self._last_wallpaper_mtime = GLOBAL_WALLPAPER_CONFIG_PATH.stat().st_mtime
            except Exception:
                pass
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.connect(lambda _: self.reload_wallpaper())

        # Bi-directional INI synchronization engine (Stage 4)
        self._ini_watcher = QFileSystemWatcher(self)
        self._ini_watcher.fileChanged.connect(self._on_ini_file_changed)
        self._ini_watcher.directoryChanged.connect(self._on_ini_dir_changed)
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(400)
        self._debounce_timer.timeout.connect(self._on_ini_debounce_timeout)
        self._suppress_sync = False

        self._build_ui()
        self.switch_page(1)  # Default landing page: DLSS Swapper flat Game Library wall
        self._apply_theme()
        self.center_on_screen()
        self._load_cache_status()
        self._load_cached_games_instant()
        self._scan_cancelled = False
        # Automated tests and headless smoke runs disable the automatic drive scan
        # and the mirror speed test: both spawn background workers that outlive the
        # window and make the whole process unstable during teardown.
        if os.environ.get("DM_DISABLE_AUTO_SCAN") != "1":
            self.trigger_background_scan()
            self.start_mirror_speed_test()
            QTimer.singleShot(2500, self.check_all_components_silent)

        # 实时监听全局主题切换，实现全软件毫秒级无感同步
        self.theme_sync_timer = QTimer(self)
        self.theme_sync_timer.setInterval(500)
        self.theme_sync_timer.timeout.connect(self.check_external_theme_change)
        self.theme_sync_timer.start()

    def check_external_theme_change(self):
        """检查全局主题文件或壁纸是否被其他子软件或主程序切换"""
        global_mode = get_global_theme()
        should_be_dark = (global_mode == "dark")
        theme_changed = (self.is_dark_mode != should_be_dark)
        if theme_changed:
            self.is_dark_mode = should_be_dark

        wp_mtime = 0
        if GLOBAL_WALLPAPER_CONFIG_PATH.exists():
            try:
                wp_mtime = GLOBAL_WALLPAPER_CONFIG_PATH.stat().st_mtime
            except Exception:
                pass
        wp_changed = (getattr(self, "_last_wallpaper_mtime", 0) != wp_mtime)

        if theme_changed or wp_changed:
            self.reload_wallpaper()

    def get_asset_path(self, filename: str) -> str:
        """Resolve asset path, checking PyInstaller _MEIPASS first, then local assets."""
        if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
            p = os.path.join(sys._MEIPASS, "assets", filename)
            if os.path.exists(p):
                return p
        candidates = [
            os.path.join(self.base_dir, "assets", filename),
            os.path.join(str(Path(__file__).parent), "assets", filename)
        ]
        for c in candidates:
            if os.path.exists(c):
                return c
        return candidates[0]

    def _apply_theme(self):
        theme_str = DARK_THEME if self.is_dark_mode else LIGHT_THEME
        app = QApplication.instance()
        if app:
            app.setStyleSheet(theme_str + fluent_controls_qss(self.is_dark_mode))
            # Synchronize application palette to prevent OS dark palette bleedthrough
            pal = QtGui.QPalette()
            if self.is_dark_mode:
                pal.setColor(QtGui.QPalette.ColorRole.Window, QColor("#292929"))
                pal.setColor(QtGui.QPalette.ColorRole.WindowText, QColor("#F5F5F5"))
                pal.setColor(QtGui.QPalette.ColorRole.Base, QColor("#2A2B2C"))
                pal.setColor(QtGui.QPalette.ColorRole.AlternateBase, QColor("#292929"))
                pal.setColor(QtGui.QPalette.ColorRole.Text, QColor("#F5F5F5"))
                pal.setColor(QtGui.QPalette.ColorRole.Button, QColor("#2A2B2C"))
                pal.setColor(QtGui.QPalette.ColorRole.ButtonText, QColor("#F5F5F5"))
                pal.setColor(QtGui.QPalette.ColorRole.Highlight, QColor("#3E9E69"))
                pal.setColor(QtGui.QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
            else:
                pal.setColor(QtGui.QPalette.ColorRole.Window, QColor("#F5F5F5"))
                pal.setColor(QtGui.QPalette.ColorRole.WindowText, QColor("#292929"))
                pal.setColor(QtGui.QPalette.ColorRole.Base, QColor("#ffffff"))
                pal.setColor(QtGui.QPalette.ColorRole.AlternateBase, QColor("#EFEFEF"))
                pal.setColor(QtGui.QPalette.ColorRole.Text, QColor("#292929"))
                pal.setColor(QtGui.QPalette.ColorRole.Button, QColor("#ffffff"))
                pal.setColor(QtGui.QPalette.ColorRole.ButtonText, QColor("#292929"))
                pal.setColor(QtGui.QPalette.ColorRole.Highlight, QColor("#2F8F5B"))
                pal.setColor(QtGui.QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
            app.setPalette(pal)
        self.setStyleSheet(theme_str)
        has_wp = bool(getattr(self, "wallpaper_pixmap", None) and not self.wallpaper_pixmap.isNull() and getattr(self, "wallpaper_config", {}).get("enabled", False))
        card_op = max(0.50, float(getattr(self, "wallpaper_config", {}).get("card_opacity", 0.86)))
        if self.centralWidget():
            if has_wp:
                tb_bg = f"rgba(32, 32, 32, {max(card_op, 0.86):.2f})" if self.is_dark_mode else f"rgba(243, 243, 243, {max(card_op, 0.88):.2f})"
                tb_border = "rgba(255, 255, 255, 0.08)" if self.is_dark_mode else "rgba(0, 0, 0, 0.08)"
                self.centralWidget().setStyleSheet(f"""
                    QWidget#CentralWidget {{ background-color: transparent; border: none; }}
                    QWidget#TitleBar {{
                        background-color: {tb_bg};
                        border-bottom: 1px solid {tb_border};
                    }}
                    QScrollArea, QStackedWidget {{
                        background: transparent;
                        border: none;
                    }}
                """)
            else:
                self.centralWidget().setStyleSheet(theme_str)

        if hasattr(self, "btn_wallpaper"):
            text_color = "#E8E8E8" if self.is_dark_mode else "#1A1A1A"
            self.btn_wallpaper.setStyleSheet(f"""
                QPushButton#WallpaperBtn {{
                    background-color: transparent;
                    color: {text_color};
                    border: none;
                    border-radius: 10px;
                    font-size: 15px;
                    padding: 4px 6px;
                }}
                QPushButton#WallpaperBtn:hover {{
                    background-color: {'#3A3A3A' if self.is_dark_mode else '#E5E5E5'};
                }}
            """)

        if hasattr(self, "btn_theme_toggle"):
            self.btn_theme_toggle.setText("")
            self.btn_theme_toggle.setIcon(theme_toggle_icon(self.is_dark_mode))
            self.btn_theme_toggle.setIconSize(QSize(16, 16))
            self.btn_theme_toggle.setToolTip("切换为浅色白天模式" if self.is_dark_mode else "切换为暗色黑夜模式")
        if hasattr(self, "btn_min"):
            self.btn_min.set_dark_mode(self.is_dark_mode)
        if hasattr(self, "btn_max"):
            self.btn_max.set_dark_mode(self.is_dark_mode)
            self.btn_max.set_maximized_state(self.isMaximized())
        if hasattr(self, "btn_close"):
            self.btn_close.set_dark_mode(self.is_dark_mode)
        if hasattr(self, "btn_wallpaper"):
            self.btn_wallpaper.setText("")
            self.btn_wallpaper.setIcon(fluent_icon("wallpaper", "#EAEAEA" if self.is_dark_mode else "#1A1A1A", size=16))
            self.btn_wallpaper.setIconSize(QSize(16, 16))
        if hasattr(self, "nav_rail"):
            has_wp = bool(getattr(self, "wallpaper_pixmap", None) and not self.wallpaper_pixmap.isNull()
                          and getattr(self, "wallpaper_config", {}).get("enabled", False))
            card_op = max(0.55, float(getattr(self, "wallpaper_config", {}).get("card_opacity", 0.86)))
            self.nav_rail.apply_theme(self.is_dark_mode, wallpaper_active=has_wp, card_opacity=card_op)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.apply_theme(self.is_dark_mode)
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_theme(self.is_dark_mode)

        # Top alert bar dynamic styling
        if hasattr(self, "top_alert"):
            if self.is_dark_mode:
                self.top_alert.setStyleSheet("""
                    background-color: #2A2B2C;
                    color: #34D399;
                    border: 1px solid #3A3A3A;
                    border-radius: 10px;
                    padding: 8px 16px;
                    font-size: 13px;
                    font-weight: 600;
                """)
            else:
                self.top_alert.setStyleSheet("""
                    background-color: #F5F5F5;
                    color: #059669;
                    border: 1px solid #E5E5E5;
                    border-radius: 10px;
                    padding: 8px 16px;
                """)

        if hasattr(self, "card_guide"):
            self._update_entry_cards_style()

        if hasattr(self, "size_grip") and self.size_grip:
            self.size_grip.set_dark_mode(self.is_dark_mode)

        # Apply DWM hardware rounded corners and theme border
        apply_dm_window_frame(self, self.is_dark_mode)

        # 页面临时底板跟随主题刷新（高可读性 WinUI 3 材质）
        for surface in getattr(self, "_page_surfaces", []):
            try:
                surface.setStyleSheet(self._page_surface_qss())
            except Exception:
                pass

        # 刷新全部 WinUI 3 FluentPageHeader / FluentSectionHeader / FluentSettingsCard
        for hdr in self.findChildren(FluentPageHeader):
            try:
                hdr.apply_theme(self.is_dark_mode)
            except Exception:
                pass
        for sh in self.findChildren(FluentSectionHeader):
            try:
                sh.apply_theme(self.is_dark_mode)
            except Exception:
                pass
        for sc in self.findChildren(FluentSettingsCard):
            try:
                sc.apply_theme(self.is_dark_mode, wallpaper_active=has_wp, card_opacity=card_op)
            except Exception:
                pass
        if hasattr(self, "_refresh_subpage_button_themes"):
            try:
                self._refresh_subpage_button_themes()
            except Exception:
                pass

        # 仅在有壁纸且非 FluentSettingsCard 内部时微调玻璃输入控件，不破坏卡片背景
        try:
            from common.ui_theme import apply_glass_controls
            apply_glass_controls(self, self.is_dark_mode)
        except Exception:
            pass

    def open_wallpaper_settings(self):
        dlg = DMWallpaperDialog(self, subapp_id="app2_mfg")
        dlg.exec()
        self.reload_wallpaper()

    def reload_wallpaper(self):
        self.wallpaper_config = load_wallpaper_config("app2_mfg")
        if self.wallpaper_config.get("enabled", False):
            img_path = resolve_cached_image_path(self.wallpaper_config.get("cached_image_path", ""))
            if img_path and img_path.exists():
                self.wallpaper_pixmap = QPixmap(str(img_path))
            else:
                self.wallpaper_pixmap = None
        else:
            self.wallpaper_pixmap = None

        if GLOBAL_WALLPAPER_CONFIG_PATH.exists():
            try:
                self._last_wallpaper_mtime = GLOBAL_WALLPAPER_CONFIG_PATH.stat().st_mtime
            except Exception:
                pass
        self._apply_theme()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        has_wp = bool(self.wallpaper_pixmap and not self.wallpaper_pixmap.isNull() and self.wallpaper_config.get("enabled", False))
        if has_wp:
            tint_dark = float(self.wallpaper_config.get("tint_opacity_dark", 0.68))
            tint_light = float(self.wallpaper_config.get("tint_opacity_light", 0.72))
            radius = 0 if self.isMaximized() else 8
            render_wallpaper_background(
                painter, self.rect(), self.wallpaper_pixmap, self.is_dark_mode,
                tint_dark=tint_dark, tint_light=tint_light, border_radius=radius
            )
        else:
            bg_col = QColor("#292929" if self.is_dark_mode else "#F5F5F5")
            if not self.isMaximized():
                path = QPainterPath()
                path.addRoundedRect(QRectF(self.rect()), 8, 8)
                painter.fillPath(path, bg_col)
            else:
                painter.fillRect(self.rect(), bg_col)
        painter.end()
        super().paintEvent(event)

    def toggle_theme(self):
        self.is_dark_mode = not self.is_dark_mode
        set_global_theme("dark" if self.is_dark_mode else "light")
        self._apply_theme()

    def _build_ui(self):
        central_widget = QWidget()
        central_widget.setObjectName("CentralWidget")
        self.setCentralWidget(central_widget)

        root_vbox = QVBoxLayout(central_widget)
        root_vbox.setContentsMargins(0, 0, 0, 0)
        root_vbox.setSpacing(0)

        # 1. Custom Frameless Title Bar
        self.title_bar = QWidget()
        self.title_bar.setObjectName("TitleBar")
        self.title_bar.setFixedHeight(46)
        tb_layout = QHBoxLayout(self.title_bar)
        tb_layout.setContentsMargins(16, 0, 10, 0)
        tb_layout.setSpacing(10)

        # App brand logo
        icon_path = os.path.join(self.base_dir, "assets", "mfg_icon.png")
        if os.path.exists(icon_path):
            pix = QPixmap(icon_path).scaled(24, 24, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            tb_img = QLabel()
            tb_img.setPixmap(pix)
            tb_layout.addWidget(tb_img)
        else:
            tb_icon = QLabel("")
            tb_icon.setStyleSheet("color: #2F8F5B; font-size: 16px; font-weight: bold;")
            tb_layout.addWidget(tb_icon)

        tb_title = QLabel("DM工具箱 - DLSS多帧生成补丁")
        tb_title.setStyleSheet("font-size: 13px; font-weight: bold;")
        tb_layout.addWidget(tb_title)
        tb_layout.addStretch()

        # Wallpaper & theme buttons (monochrome Fluent vector icons, zero emoji)
        self.btn_wallpaper = QPushButton("")
        self.btn_wallpaper.setFixedSize(30, 30)
        self.btn_wallpaper.setIcon(fluent_icon("wallpaper", is_dark=self.is_dark_mode, size=16))
        self.btn_wallpaper.setIconSize(QSize(16, 16))
        self.btn_wallpaper.setObjectName("WallpaperBtn")
        self.btn_wallpaper.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_wallpaper.setToolTip("自定义壁纸与毛玻璃设置")
        self.btn_wallpaper.clicked.connect(self.open_wallpaper_settings)
        tb_layout.addWidget(self.btn_wallpaper)

        self.btn_theme_toggle = QPushButton("")
        self.btn_theme_toggle.setFixedSize(30, 30)
        self.btn_theme_toggle.setIcon(theme_toggle_icon(self.is_dark_mode))
        self.btn_theme_toggle.setIconSize(QSize(16, 16))
        self.btn_theme_toggle.setObjectName("ThemeToggleBtn")
        self.btn_theme_toggle.setProperty("class", "theme-toggle-btn")
        self.btn_theme_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_theme_toggle.setToolTip("切换日间 / 夜间模式 (将同步切换所有打开的软件)")
        self.btn_theme_toggle.clicked.connect(self.toggle_theme)
        tb_layout.addWidget(self.btn_theme_toggle)

        # Window controls (图1高精度居中对齐)
        self.btn_min = CaptionButton(CaptionButtonType.MINIMIZE, self)
        self.btn_min.setToolTip("最小化")
        self.btn_min.clicked.connect(self.showMinimized)
        tb_layout.addWidget(self.btn_min)

        self.btn_max = CaptionButton(CaptionButtonType.MAXIMIZE, self)
        self.btn_max.setToolTip("最大化 / 还原")
        self.btn_max.clicked.connect(self._toggle_maximize)
        tb_layout.addWidget(self.btn_max)

        self.btn_close = CaptionButton(CaptionButtonType.CLOSE, self)
        self.btn_close.setToolTip("关闭")
        self.btn_close.clicked.connect(self.close)
        tb_layout.addWidget(self.btn_close)

        root_vbox.addWidget(self.title_bar)

        # 2. Main Body (Sidebar + QStackedWidget)
        body_widget = QWidget()
        body_layout = QHBoxLayout(body_widget)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        # ------------------ DLSS SWAPPER COMPACT FLUENT NAV RAIL ------------------
        self.nav_rail = FluentNavRail(is_dark=self.is_dark_mode, expanded=False, parent=body_widget)
        self.nav_buttons: List[QPushButton] = []
        nav_items = [
            ("gamepad", "游戏库", 1, False),
            ("home", "经典概览", 0, False),
            ("sliders", "插帧引擎", 2, False),
            ("wrench", "RHI 模组生态", 3, False),
            ("cloud", "组件版本同步", 4, False),
            ("shield", "事务与还原", 5, True),
        ]
        for ico_name, label, page_idx, is_footer in nav_items:
            btn = self.nav_rail.add_item(ico_name, label, page_idx, footer=is_footer)
            btn.setProperty("page_idx", page_idx)
            self.nav_buttons.append(btn)
        self.nav_rail.item_selected.connect(self.switch_page)
        self.lbl_side_ver = QLabel("v1.5.0", self)
        self.lbl_side_ver.hide()
        self.lbl_side_hook = QLabel("核心拦截器就绪", self)
        self.lbl_side_hook.hide()
        body_layout.addWidget(self.nav_rail)

        # ------------------ STACKED MAIN CONTENT ------------------
        self.stacked_widget = QStackedWidget()

        # Page 0: 首页概览 (Dashboard)
        self.stacked_widget.addWidget(self._build_dashboard_page())

        # Page 1: 游戏库管理 (Library Table)
        self.stacked_widget.addWidget(self._build_library_page())

        # Page 2: 插帧双引擎定制
        self.stacked_widget.addWidget(self._build_engine_page())

        # Page 3: RHI 模组生态
        self.stacked_widget.addWidget(self._build_rhi_page())

        # Page 4: 组件版本同步
        self.stacked_widget.addWidget(self._build_updater_page())

        # Page 5: 系统事务与一键还原
        self.stacked_widget.addWidget(self._build_backup_page())

        body_layout.addWidget(self.stacked_widget)
        root_vbox.addWidget(body_widget)

        # 每个页面统一铺一层半透明磨砂底板（与首页卡片同一材质），
        # 避免出现「有的区域不透明、有的全透明」和文字压在壁纸上看不清。
        self._page_surfaces = []
        for i in range(self.stacked_widget.count()):
            page = self.stacked_widget.widget(i)
            try:
                page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
                page.setObjectName("PageSurface")
                page.setStyleSheet(self._page_surface_qss())
                self._page_surfaces.append(page)
            except Exception:
                continue

    def _page_surface_qss(self) -> str:
        """WinUI 3 高可读性页面底板：开启壁纸时保留温和云母通透感，同时确保文字与卡片锐利清晰。"""
        has_wp = bool(getattr(self, "wallpaper_pixmap", None) and not self.wallpaper_pixmap.isNull()
                      and getattr(self, "wallpaper_config", {}).get("enabled", False))
        card_op = max(0.50, float(getattr(self, "wallpaper_config", {}).get("card_opacity", 0.86)))
        bg = fluent_page_surface_bg(self.is_dark_mode, wallpaper_active=has_wp, card_opacity=card_op)
        bd = "rgba(255, 255, 255, 0.08)" if self.is_dark_mode else "rgba(0, 0, 0, 0.08)"
        return f"""
            QWidget#PageSurface {{
                background-color: {bg};
                border: none;
                border-top: 1px solid {bd};
                border-radius: 0px;
            }}
        """

    def _wrap_scroll(self, content_widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        content_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        content_widget.setObjectName("PageSurface")
        content_widget.setContentsMargins(0, 0, 0, 0)
        content_widget.setStyleSheet(self._page_surface_qss())
        if not hasattr(self, "_page_surfaces"):
            self._page_surfaces = []
        self._page_surfaces.append(content_widget)
        scroll.setWidget(content_widget)
        return scroll

    # ------------------ PAGE BUILDERS ------------------
    def _build_dashboard_page(self) -> QWidget:
        page_container = QWidget()
        page_container_layout = QVBoxLayout(page_container)
        page_container_layout.setContentsMargins(0, 0, 0, 0)
        page_container_layout.setSpacing(0)

        # Scrollable upper cards container
        cards_widget = QWidget()
        layout = QVBoxLayout(cards_widget)
        layout.setContentsMargins(28, 18, 28, 14)
        layout.setSpacing(14)

        # Top Alert Pill
        self.top_alert = QLabel("● 实时多帧生成环境就绪 | Streamline 拦截通道与 Ada/Blackwell 补丁已激活")
        self.top_alert.setWordWrap(True)
        self.top_alert.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.top_alert)

        # Header
        hero_layout = QHBoxLayout()
        hero_text = QVBoxLayout()
        hero_text.setSpacing(2)
        lbl_h1 = QLabel("MFG Multi-Frame Master")
        lbl_h1.setStyleSheet("font-size: 24px; font-weight: 800;")
        lbl_h2 = QLabel("高效、稳定、易用的 DLSS-G 多帧生成双引擎一键修补与还原工具 (兼容国产独立大作)")
        lbl_h2.setStyleSheet("font-size: 13px; color: #9CA3AF;")
        lbl_h2.setWordWrap(True)
        lbl_h2.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        hero_text.addWidget(lbl_h1)
        hero_text.addWidget(lbl_h2)
        hero_layout.addLayout(hero_text, 1)

        self.badge_mfg = QLabel("RTX 40 / 30 系列\nDLSS 3x~6x / XeSS")
        self.badge_mfg.setStyleSheet("""
            background-color: #E8E8E8;
            color: #2F8F5B;
            font-size: 12px;
            font-weight: bold;
            border-radius: 12px;
            padding: 8px 16px;
            qproperty-alignment: AlignCenter;
        """)
        hero_layout.addWidget(self.badge_mfg)
        layout.addLayout(hero_layout)

        # 2x2 Grid Cards
        grid = QGridLayout()
        grid.setSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        # Card 1: 目标游戏定制与选择 (Game Target Selection & Info Box)
        card1 = QFrame()
        card1.setProperty("class", "card")
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(18, 16, 18, 16)
        c1.setSpacing(10)

        # 1. Header (40x40 Icon Badge + Title/Refresh Row + Subtitle)
        header1 = QHBoxLayout()
        header1.setSpacing(12)

        self.badge_game = QLabel("🎯")
        self.badge_game.setFixedSize(40, 40)
        self.badge_game.setStyleSheet(f"""
            background-color: {'#1e3a8a' if self.is_dark_mode else '#E8E8E8'};
            color: {'#7ED9A2' if self.is_dark_mode else '#26784C'};
            border-radius: 10px;
            font-size: 18px;
            font-weight: 800;
            qproperty-alignment: AlignCenter;
            border: none;
        """)
        header1.addWidget(self.badge_game)

        text_vbox1 = QVBoxLayout()
        text_vbox1.setSpacing(2)

        title_row1 = QHBoxLayout()
        title_row1.setSpacing(8)
        lbl_title1 = QLabel("目标游戏定制与选择")
        lbl_title1.setStyleSheet("font-size: 14px; font-weight: bold;")
        lbl_title1.setWordWrap(False)
        title_row1.addWidget(lbl_title1)
        title_row1.addStretch()

        self.btn_open_poster_wall = QPushButton("海报墙")
        self.btn_open_poster_wall.setObjectName("BtnOpenPosterWall")
        self.btn_open_poster_wall.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_poster_wall.setFixedHeight(26)
        self.btn_open_poster_wall.setToolTip("打开 DLSS Swapper 风格海报游戏库选择与管理游戏")
        self.btn_open_poster_wall.clicked.connect(lambda: self.switch_page(1))
        title_row1.addWidget(self.btn_open_poster_wall)

        self.btn_rescan_header = QPushButton("刷新库")
        self.btn_rescan_header.setObjectName("BtnRescanHeader")
        self.btn_rescan_header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rescan_header.setFixedHeight(26)
        self.btn_rescan_header.clicked.connect(self.trigger_background_scan)
        title_row1.addWidget(self.btn_rescan_header)
        text_vbox1.addLayout(title_row1)

        lbl_desc1 = QLabel("DLSS Swapper 风格海报游戏库 · 自动扫描 Steam / Epic / GOG / WeGame 及本地游戏")
        lbl_desc1.setStyleSheet("font-size: 11px; color: #9CA3AF;")
        lbl_desc1.setWordWrap(True)
        text_vbox1.addWidget(lbl_desc1)

        header1.addLayout(text_vbox1, 1)
        c1.addLayout(header1)

        # 2. Game Selection Dropdown (fast switcher synced with Poster Library)
        self.combo_games = QComboBox()
        self.combo_games.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_games.setMinimumContentsLength(8)
        self.combo_games.setMinimumHeight(38)
        self.combo_games.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.combo_games.currentIndexChanged.connect(self._on_game_dropdown_changed)
        c1.addWidget(self.combo_games)

        # 3. Current Game Info Frame (CardGameInfo) with 2:3 Poster Cover Preview
        self.card_game_info = QFrame()
        self.card_game_info.setObjectName("CardGameInfo")
        info_outer = QHBoxLayout(self.card_game_info)
        info_outer.setContentsMargins(10, 10, 12, 10)
        info_outer.setSpacing(12)

        self.selected_game_poster = GamePosterThumbnail(
            width=74, height=111, mode="mfg", is_dark=self.is_dark_mode, parent=self.card_game_info
        )
        self.selected_game_poster.clicked.connect(lambda: self.switch_page(1))
        info_outer.addWidget(self.selected_game_poster, 0, Qt.AlignmentFlag.AlignTop)

        info_layout = QVBoxLayout()
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(6)
        info_outer.addLayout(info_layout, 1)

        # Row 1: Executable Path
        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        lbl_p_title = QLabel("路径:")
        lbl_p_title.setObjectName("InfoRowTitle")
        lbl_p_title.setStyleSheet("font-size: 11px; font-weight: 700;")
        lbl_p_title.setFixedWidth(46)
        path_row.addWidget(lbl_p_title)

        self.lbl_game_path = QLabel("正在检索游戏库...")
        self.lbl_game_path.setStyleSheet("font-size: 11px; line-height: 1.3;")
        self.lbl_game_path.setWordWrap(True)
        path_row.addWidget(self.lbl_game_path, 1)

        self.btn_open_game_dir = QPushButton("")
        self.btn_open_game_dir.setToolTip("在文件资源管理器中直接打开游戏所在文件夹")
        self.btn_open_game_dir.setFixedSize(26, 26)
        self.btn_open_game_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_game_dir.clicked.connect(self._on_open_selected_game_dir)
        path_row.addWidget(self.btn_open_game_dir)
        info_layout.addLayout(path_row)

        # Row 2: Architecture / Engine
        arch_row = QHBoxLayout()
        arch_row.setSpacing(6)
        lbl_a_title = QLabel("架构:")
        lbl_a_title.setObjectName("InfoRowTitle")
        lbl_a_title.setStyleSheet("font-size: 11px; font-weight: 700;")
        lbl_a_title.setFixedWidth(46)
        arch_row.addWidget(lbl_a_title)

        self.lbl_info_arch = QLabel("检测中...")
        self.lbl_info_arch.setStyleSheet("font-size: 11px; color: #2F8F5B; font-weight: 600;")
        self.lbl_info_arch.setWordWrap(True)
        arch_row.addWidget(self.lbl_info_arch, 1)
        info_layout.addLayout(arch_row)

        # Row 3: Patch Status
        patch_row = QHBoxLayout()
        patch_row.setSpacing(6)
        lbl_s_title = QLabel("状态:")
        lbl_s_title.setObjectName("InfoRowTitle")
        lbl_s_title.setStyleSheet("font-size: 11px; font-weight: 700;")
        lbl_s_title.setFixedWidth(46)
        patch_row.addWidget(lbl_s_title)

        self.lbl_info_patch = QLabel("未修补")
        self.lbl_info_patch.setStyleSheet("font-size: 11px; font-weight: 600;")
        self.lbl_info_patch.setWordWrap(True)
        patch_row.addWidget(self.lbl_info_patch, 1)
        info_layout.addLayout(patch_row)

        c1.addWidget(self.card_game_info)

        # 4. Secondary Action Pick Buttons（上下排列，宽度铺满，风格统一）
        pick_col = QVBoxLayout()
        pick_col.setSpacing(8)
        pick_col.setContentsMargins(0, 0, 0, 0)

        self.btn_pick_exe = QPushButton("手动选择主程序 (.exe)")
        self.btn_pick_exe.setObjectName("BtnPickExe")
        self.btn_pick_exe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_exe.setMinimumHeight(36)
        self.btn_pick_exe.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_pick_exe.clicked.connect(self.on_pick_exe_manually)
        pick_col.addWidget(self.btn_pick_exe)

        self.btn_pick_dir = QPushButton("手动选择游戏文件夹")
        self.btn_pick_dir.setObjectName("BtnPickDir")
        self.btn_pick_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_dir.setMinimumHeight(36)
        self.btn_pick_dir.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_pick_dir.clicked.connect(self.on_pick_dir_manually)
        pick_col.addWidget(self.btn_pick_dir)

        self.btn_pick_process = QPushButton("从运行中的进程添加")
        self.btn_pick_process.setObjectName("BtnPickProcess")
        self.btn_pick_process.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_process.setMinimumHeight(36)
        self.btn_pick_process.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_pick_process.setToolTip("从当前运行中的程序里选游戏（任务管理器式），自动识别安装目录")
        self.btn_pick_process.clicked.connect(self.on_add_from_process)
        pick_col.addWidget(self.btn_pick_process)

        c1.addLayout(pick_col)
        c1.addStretch()

        grid.addWidget(card1, 0, 0)

        # Card 2: 插帧引擎模式
        card2 = self._create_card("", "#F5F5F5", "#7e22ce", "插帧引擎后端定制", "dashdogy (模式 A) / OptiScaler (模式 B) / dlssg_for_sm86 (模式 C)")
        c2 = card2.layout()
        self.combo_backend = QComboBox()
        self.combo_backend.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_backend.setMinimumContentsLength(8)
        self.combo_backend.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.combo_backend.addItem("智能优选 (架构与环境自适应)", BackendType.SMART_AUTO)
        self.combo_backend.addItem("模式 A: dashdogy 原生多帧解锁器 (Universal 1.7.1 · 全显卡默认)", BackendType.STANDALONE)
        self.combo_backend.addItem("模式 B: OptiScaler 跨卡帧生成 (XeSS 2.0 / FSR 3.1 · 全显卡跨架构)", BackendType.OPTISCALER_FSR)
        self.combo_backend.addItem("模式 C: dlssg_for_sm86 原生插帧 (RTX 20/30 系首选 · 完美共存 DLSS 5)", BackendType.DLSSG_SM86)
        self.combo_backend.addItem("模式 D: MFGAdaUnlock-RenoDX (ReShade/RHI 插件 · RTX 40 解锁 3x/4x/6x · 可与 DLSS 5 共存)", BackendType.RESHADE_ADDON)
        
        # RTX 20/30 架构默认自动锁定为模式 C
        gpu_name = get_system_gpu_name()
        if is_rtx_20_or_30_series(gpu_name):
            idx_c = self.combo_backend.findData(BackendType.DLSSG_SM86)
            if idx_c >= 0:
                self.combo_backend.setCurrentIndex(idx_c)

        self.combo_backend.currentIndexChanged.connect(self._on_backend_dropdown_changed)
        c2.addWidget(self.combo_backend)

        self.lbl_backend_desc = QLabel("推荐机制: 全显卡默认模式 A (Universal 多帧解锁器 1.7.1)；AMD 默认使用 XeSS 多帧生成 (XeMFG)；模式 B/C 仍可手动选择")
        self.lbl_backend_desc.setStyleSheet("font-size: 11px; color: #9CA3AF; line-height: 1.3;")
        self.lbl_backend_desc.setWordWrap(True)
        c2.addWidget(self.lbl_backend_desc)

        # RTX 20/30 Series Dedicated Hardware Alert Card
        self.card_rtx20_30_notice = QFrame()
        self.card_rtx20_30_notice.setObjectName("CardRtx2030Notice")
        self.card_rtx20_30_notice.setStyleSheet("""
            QFrame#CardRtx2030Notice {
                background: rgba(245, 158, 11, 0.12);
                border: 1px solid rgba(245, 158, 11, 0.45);
                border-radius: 8px;
                padding: 6px;
            }
        """)
        c_notice_layout = QVBoxLayout(self.card_rtx20_30_notice)
        c_notice_layout.setContentsMargins(10, 8, 10, 8)
        c_notice_layout.setSpacing(4)
        
        lbl_notice_title = QLabel("硬件架构检测：NVIDIA RTX 20/30 系列显卡")
        lbl_notice_title.setStyleSheet("font-weight: bold; font-size: 12px; color: #f59e0b;")
        c_notice_layout.addWidget(lbl_notice_title)

        lbl_notice_body = QLabel(
            "• 模式 C (dlssg_for_sm86 首选推荐)：专为 Turing/Ampere 定制的高性能 SM75/SM86 本地插帧内核，与 DLSS 5 (dxgi.dll) 零冲突完美共存！\n"
            "• 模式 A (dashdogy)：基于官方标准 Proxy DLL 规范注入，通用稳定多倍插帧；\n"
            "• 模式 B (OptiScaler)：全显卡通用跨架构转译备选 (XeSS 2.0 / FSR 3.1)。"
        )
        lbl_notice_body.setStyleSheet("font-size: 11px; color: #cbd5e1; line-height: 1.4;")
        lbl_notice_body.setWordWrap(True)
        c_notice_layout.addWidget(lbl_notice_body)
        c2.addWidget(self.card_rtx20_30_notice)

        # Update visibility based on current GPU
        try:
            self.card_rtx20_30_notice.setVisible(is_rtx_20_or_30_series(get_system_gpu_name()))
        except Exception:
            self.card_rtx20_30_notice.setVisible(False)

        # 1. Frame Generation Guide Card Container
        self.card_guide = QFrame()
        self.card_guide.setObjectName("CardGuide")
        self.card_guide.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.card_guide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.card_guide.setMinimumHeight(42)
        cg_layout = QVBoxLayout(self.card_guide)
        cg_layout.setContentsMargins(10, 4, 10, 4)
        cg_layout.setSpacing(0)

        self.btn_show_guide = QPushButton("各插帧模式使用指南与英文对照 →")
        self.btn_show_guide.setProperty("class", "card-action-btn")
        self.btn_show_guide.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_show_guide.setMinimumHeight(34)
        self.btn_show_guide.clicked.connect(self.on_show_guide_click)
        cg_layout.addWidget(self.btn_show_guide)
        c2.addWidget(self.card_guide)

        # 3. Preset Multiplier Configuration Card Container
        self.card_preset = QFrame()
        self.card_preset.setObjectName("CardPreset")
        self.card_preset.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.card_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.card_preset.setMinimumHeight(54)
        cp_layout = QVBoxLayout(self.card_preset)
        cp_layout.setContentsMargins(10, 6, 10, 6)
        cp_layout.setSpacing(2)

        self.btn_preset_cfg = QPushButton("预设多帧生成参数与倍率 (中文面板) →")
        self.btn_preset_cfg.setProperty("class", "card-action-btn")
        self.btn_preset_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preset_cfg.setMinimumHeight(32)
        self.btn_preset_cfg.clicked.connect(self.on_open_preset_config_dialog)
        cp_layout.addWidget(self.btn_preset_cfg)

        self.lbl_preset_summary = QLabel()
        self.lbl_preset_summary.setStyleSheet("font-size: 11px; line-height: 1.3;")
        self.lbl_preset_summary.setWordWrap(True)
        self._update_preset_summary()
        cp_layout.addWidget(self.lbl_preset_summary)
        c2.addWidget(self.card_preset)
        self._update_entry_cards_style()

        # 明显且高度醒目的 RHI 快捷启动横幅 (响应用户“打开RHI那个选项要明显一点”需求)
        self.rhi_banner = QFrame()
        self.rhi_banner.setObjectName("RHIBanner")
        self.rhi_banner.setStyleSheet("""
            QFrame#RHIBanner {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #059669, stop:1 #047857);
                border: 1px solid #10b981;
                border-radius: 10px;
            }
        """)
        rb_layout = QVBoxLayout(self.rhi_banner)
        rb_layout.setContentsMargins(12, 10, 12, 10)
        rb_layout.setSpacing(6)

        # Row 1: Title + Icon
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        lbl_rhi_icon = QLabel("")
        lbl_rhi_icon.setStyleSheet("font-size: 16px; font-family: 'Segoe UI Emoji', 'Microsoft YaHei UI'; background: transparent; border: none;")
        top_row.addWidget(lbl_rhi_icon)

        self.lbl_rhi_t = QLabel("ReShade / RHI 模组底座")
        self.lbl_rhi_t.setStyleSheet("font-size: 13px; font-weight: bold; color: #E8E8E8; background: transparent; border: none;")
        top_row.addWidget(self.lbl_rhi_t)
        top_row.addStretch()
        rb_layout.addLayout(top_row)

        # Row 2: Wrapped hint
        self.lbl_rhi_desc_hint = QLabel("模式 B 必需组件 · 解决游戏内按键无显示 · 内置主程序路径直达助手")
        self.lbl_rhi_desc_hint.setStyleSheet("font-size: 11px; color: #a7f3d0; background: transparent; border: none; line-height: 1.3;")
        self.lbl_rhi_desc_hint.setWordWrap(True)
        rb_layout.addWidget(self.lbl_rhi_desc_hint)

        # Row 3: Prominent Full-Width Launch Button
        self.btn_launch_rhi_quick = QPushButton("立即打开 RHI 安装器 →")
        self.btn_launch_rhi_quick.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_launch_rhi_quick.setStyleSheet("""
            QPushButton {
                background-color: #ffffff;
                color: #065f46;
                border: 1px solid #a7f3d0;
                border-radius: 6px;
                padding: 7px 14px;
                font-size: 12px;
                font-weight: 800;
            }
            QPushButton:hover {
                background-color: #ecfdf5;
                color: #047857;
            }
        """)
        self.btn_launch_rhi_quick.clicked.connect(self.on_quick_launch_rhi_for_game)
        rb_layout.addWidget(self.btn_launch_rhi_quick)

        c2.addWidget(self.rhi_banner)
        card2.setMinimumHeight(480)
        grid.addWidget(card2, 0, 1)

        # Card 3: 架构与环境检测
        card3 = self._create_card("", "#ffedd5", "#c2410c", "Streamline 与 DLSS-G 状态", "NVIDIA Streamline 运行时、DLSS-G 310.x 资格与运行锁")
        c3 = card3.layout()
        self.lbl_streamline_stat = QLabel("Streamline: 待检测 | nvngx_dlssg: 待检测")
        self.lbl_streamline_stat.setStyleSheet("font-size: 13px; font-weight: 600;")
        self.lbl_streamline_stat.setWordWrap(True)
        c3.addWidget(self.lbl_streamline_stat)

        self.lbl_lock_stat = QLabel("运行状态: 未运行 (就绪)")
        self.lbl_lock_stat.setStyleSheet("font-size: 11px; color: #16a34a;")
        self.lbl_lock_stat.setWordWrap(True)
        c3.addWidget(self.lbl_lock_stat)

        btn_rescan = QPushButton("重新扫描本地游戏库 →")
        btn_rescan.setProperty("class", "card-action-btn")
        btn_rescan.setStyleSheet("color: #c2410c; font-weight: bold;")
        btn_rescan.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_rescan.clicked.connect(self.trigger_background_scan)
        c3.addWidget(btn_rescan)
        grid.addWidget(card3, 1, 0)

        # Card 4: 云端组件同步与加速
        card4 = self._create_card("", "#ccfbf1", "#0f766e", "云端组件库与热更新", "GitHub 资产热更新、智能测速与本地离线版本缓存")
        card4.setMinimumHeight(350)
        c4 = card4.layout()
        c4.setSpacing(8)

        # 1. Mirror Header Row (Label on left, Speed test button on right)
        mirror_head_row = QHBoxLayout()
        mirror_head_row.setSpacing(6)
        lbl_mirror = QLabel("加速节点与测速优选:")
        lbl_mirror.setStyleSheet("font-size: 12px; font-weight: 600;")
        mirror_head_row.addWidget(lbl_mirror)
        mirror_head_row.addStretch()

        btn_speed_color = "#8fe3b0" if self.is_dark_mode else "#0f766e"
        btn_speed_border = "#0f766e" if self.is_dark_mode else "#99f6e4"
        btn_speed_hover = "#064e3b" if self.is_dark_mode else "#ccfbf1"

        self.btn_speed_test = QPushButton("⚡ 重新测速")
        self.btn_speed_test.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_speed_test.setStyleSheet(f"""
            QPushButton {{
                background-color: transparent;
                color: {btn_speed_color};
                border: 1px solid {btn_speed_border};
                border-radius: 6px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {btn_speed_hover};
            }}
        """)
        self.btn_speed_test.setToolTip("重新对所有镜像加速节点发起并行测速，并自动优选最快节点")
        self.btn_speed_test.clicked.connect(self.start_mirror_speed_test)
        mirror_head_row.addWidget(self.btn_speed_test)
        c4.addLayout(mirror_head_row)

        # 2. Mirror Combo (Full Width, clear and spacious)
        self.combo_mirror = QComboBox()
        self.combo_mirror.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_mirror.setMinimumContentsLength(8)
        self.combo_mirror.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo_mirror.setMinimumHeight(34)
        for m in MIRROR_SOURCES:
            self.combo_mirror.addItem(m["name"], m["id"])
        self.combo_mirror.setCurrentIndex(0)
        self.combo_mirror.currentIndexChanged.connect(self._on_mirror_selection_changed)
        c4.addWidget(self.combo_mirror)

        # 3. Mirror status badge
        self.lbl_mirror_status = QLabel("正在自动测试各镜像源延迟并优选最快可用节点...")
        self.lbl_mirror_status.setStyleSheet("font-size: 11px; color: #16a34a; font-weight: 600; padding: 1px 0;")
        self.lbl_mirror_status.setWordWrap(True)
        c4.addWidget(self.lbl_mirror_status)

        # 4. Opti Channel Row (Full width dropdown)
        h_channel = QHBoxLayout()
        h_channel.setSpacing(8)
        lbl_channel = QLabel("Opti通道:")
        lbl_channel.setStyleSheet("font-size: 12px; font-weight: 600;")
        h_channel.addWidget(lbl_channel)
        self.combo_opti_channel = QComboBox()
        self.combo_opti_channel.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_opti_channel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo_opti_channel.setMinimumHeight(32)
        self.combo_opti_channel.addItem("Nightly 预览版 (推荐 · Opti 10 / 多帧)", "nightly")
        self.combo_opti_channel.addItem("Stable 稳定版 (官方传统 v0.9.4)", "stable")
        self.combo_opti_channel.setToolTip("选择 OptiScaler 云端下载通道：Nightly (Opti 10 预览) 或 Stable (v0.9.4 稳定版)")
        h_channel.addWidget(self.combo_opti_channel, 1)
        c4.addLayout(h_channel)

        # 5. Local Cache Summary
        self.lbl_cache_summary = QLabel("本地缓存: 正在读取...")
        self.lbl_cache_summary.setStyleSheet("font-size: 11px; color: #9CA3AF; line-height: 1.4;")
        self.lbl_cache_summary.setWordWrap(True)
        c4.addWidget(self.lbl_cache_summary)

        # 6. Action Buttons
        sync_btn_row = QHBoxLayout()
        sync_btn_row.setSpacing(10)

        btn_sync = QPushButton("检查并同步最新版本 →")
        btn_sync.setProperty("class", "card-action-btn")
        btn_sync.setStyleSheet(f"color: {'#8fe3b0' if self.is_dark_mode else '#0f766e'}; font-weight: bold;")
        btn_sync.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_sync.clicked.connect(self.on_sync_updates_click)
        sync_btn_row.addWidget(btn_sync)

        btn_clear_quick = QPushButton("删除缓存")
        btn_clear_quick.setProperty("class", "card-action-btn")
        btn_clear_quick.setStyleSheet("color: #dc2626; font-weight: bold;")
        btn_clear_quick.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear_quick.clicked.connect(self.on_clear_cache_click)
        sync_btn_row.addWidget(btn_clear_quick)
        sync_btn_row.addStretch()

        c4.addLayout(sync_btn_row)
        grid.addWidget(card4, 1, 1)

        layout.addLayout(grid)
        layout.addStretch()

        scroll_area = self._wrap_scroll(cards_widget)
        page_container_layout.addWidget(scroll_area, 1)

        # Bottom Action Bar (Fixed at bottom so it's always accessible without scrolling)
        bottom_bar_frame = QFrame()
        bottom_bar_frame.setObjectName("BottomActionBar")
        bottom_bar = QHBoxLayout(bottom_bar_frame)
        bottom_bar.setContentsMargins(28, 12, 28, 12)
        bottom_bar.setSpacing(14)

        self.lbl_status = QLabel("● 状态: 就绪 | 补丁状态: 未修补")
        self.lbl_status.setStyleSheet("font-size: 13px; font-weight: 500;")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bottom_bar.addWidget(self.lbl_status, 1)

        btn_restore = QPushButton("一键还原官方真实文件")
        btn_restore.setProperty("class", "secondary-btn")
        btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_restore.clicked.connect(self.on_restore_click)
        bottom_bar.addWidget(btn_restore)

        btn_patch = QPushButton("立即应用全套自定义配置 →")
        btn_patch.setProperty("class", "primary-btn")
        btn_patch.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_patch.clicked.connect(self.on_patch_click)
        bottom_bar.addWidget(btn_patch)

        self.size_grip = DMSizeGrip(self)
        self.size_grip.set_dark_mode(self.is_dark_mode)
        bottom_bar.addWidget(self.size_grip, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight)

        page_container_layout.addWidget(bottom_bar_frame, 0)
        return page_container

    def _build_library_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 14, 20, 14)
        layout.setSpacing(0)

        # Full-window DLSS Swapper Style Flat Poster Grid / List Library Widget
        self.game_library_widget = DLSSSwapperGameLibraryWidget(
            mode="mfg",
            compact_mode=False,
            show_action_buttons=True,
            is_dark=self.is_dark_mode,
            parent=page,
        )
        self.lbl_lib_count = self.game_library_widget.lbl_summary
        self.game_library_widget.game_selected.connect(self._on_library_game_clicked)
        self.game_library_widget.rescan_requested.connect(self.trigger_background_scan)
        self.game_library_widget.add_manual_requested.connect(self.on_open_add_game_dialog)
        self.game_library_widget.add_process_requested.connect(self.on_add_from_process)
        self.game_library_widget.path_dropped.connect(lambda p: self.on_open_add_game_dialog(initial_path=p))
        self.game_library_widget.library_changed.connect(self._on_library_metadata_changed)

        layout.addWidget(self.game_library_widget, 1)

        return page

    def _build_engine_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 22, 28, 24)
        layout.setSpacing(12)

        hdr = FluentPageHeader(
            "插帧四引擎深度定制与参数预设",
            "按显卡架构与 DLSS 5 共存需求选择内核，点击右侧按钮直接进入对应模式参数面板（实时同步游戏 INI）",
            is_dark=self.is_dark_mode,
        )
        layout.addWidget(hdr)

        engine_specs = [
            (
                "A", "#34D399",
                "模式 A · dashdogy / MFG-Unlocker 原生多帧解锁器",
                "Universal 1.7.1 全架构通用版，RTX 20/30/40/50 与 AMD / Intel 全显卡可用（AMD 默认走 XeSS 多帧生成），仅通过 Proxy DLL 挂载，不篡改游戏原版文件。",
                ["DLSS MFG 2X–6X / XeMFG", "Proxy DLL 挂载", "游戏内 Backspace 菜单"],
                "A",
            ),
            (
                "B", "#60CDFF",
                "模式 B · OptiScaler 跨架构转译（XeSS 2.0 / FSR 3.1）",
                "将游戏原生 DLSS 3 帧生成桥接至 Intel XeFG 或 AMD FSR 3.1 算力管线，全自动托管共存配置并避让 DLSS 5 呈现链冲突。",
                ["Intel XeFG 2X–6X / FSR 3.1 2X", "全显卡通用转译", "游戏内 Insert 菜单"],
                "B",
            ),
            (
                "C", "#F59E0B",
                "模式 C · dlssg_for_sm86 原生插帧（RTX 20 / 30 系首选）",
                "专为 Turing / Ampere 显卡研发的原生 DLSS-G 插帧内核，内置 0–3 级硬件流水线优化，不劫持 SwapChain Present，可与 DLSS 5 完美共存。",
                ["RTX 20/30 原生加速", "version.dll 完美共存 DLSS 5", "INI 双向实时同步"],
                "C",
            ),
            (
                "D", "#A78BFA",
                "模式 D · MFGAdaUnlock-RenoDX（ReShade / RHI 插件）",
                "通过 ReShade Addon（renodx-mfgunlock.addon64）解锁高倍多帧生成，与 DLSS 5 共用同一 RHI/ReShade 底座同时加载，支持动态倍率与 HDR UI 重组。",
                ["RTX 40 解锁 3X–6X", "ReShade Addon 共存 DLSS 5", "游戏内 Home 面板"],
                "D",
            ),
        ]

        self._engine_cfg_buttons = []
        for badge_txt, acc_hex, title_txt, desc_txt, chips, mode_key in engine_specs:
            card = FluentSettingsCard(
                title=title_txt,
                subtitle=desc_txt,
                badge_text=badge_txt,
                accent_hex=acc_hex,
                is_dark=self.is_dark_mode,
            )
            for idx_c, ch in enumerate(chips):
                card.add_chip(ch, accent_hex=acc_hex if idx_c == 0 else None)

            btn_cfg = QPushButton("配置参数")
            btn_cfg.setIcon(fluent_icon("sliders", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
            btn_cfg.setFixedHeight(34)
            btn_cfg.setMinimumWidth(104)
            btn_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_cfg.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
            btn_cfg.clicked.connect(lambda _=False, mk=mode_key: self.on_open_preset_config_dialog(initial_mode=mk))
            card.add_header_widget(btn_cfg)
            self._engine_cfg_buttons.append(btn_cfg)
            layout.addWidget(card)

        layout.addStretch()
        return self._wrap_scroll(page)

    def _build_rhi_page(self) -> QWidget:
        """WinUI 3 RHI (ReShade HDR Installer) page."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 22, 28, 24)
        layout.setSpacing(12)

        layout.addWidget(FluentPageHeader(
            "RHI 模组生态管理（ReShade HDR Installer）",
            "一键部署 ReShade (Addon 支持版)、RenoDX HDR 与模式 D 多帧生成插件底座",
            is_dark=self.is_dark_mode,
        ))

        card_rhi = FluentSettingsCard(
            title="RankFTW / RHI 图形与 HDR 模组安装器",
            subtitle="开源地址：github.com/RankFTW/RHI · 自动化为任意游戏部署 ReShade Addon 底座、RenoDX 与超分模组",
            icon_name="wrench",
            accent_hex="#34D399",
            is_dark=self.is_dark_mode,
        )

        self.btn_launch_rhi = QPushButton("启动 RHI 工具")
        self.btn_launch_rhi.setIcon(fluent_icon("play", "#FFFFFF", size=14))
        self.btn_launch_rhi.setFixedHeight(34)
        self.btn_launch_rhi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_launch_rhi.setStyleSheet(fluent_button_qss("primary", self.is_dark_mode))
        self.btn_launch_rhi.clicked.connect(self.on_launch_rhi_click)
        card_rhi.add_header_widget(self.btn_launch_rhi)

        self.btn_download_rhi = QPushButton("下载最新安装包")
        self.btn_download_rhi.setIcon(fluent_icon("download", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
        self.btn_download_rhi.setFixedHeight(34)
        self.btn_download_rhi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_download_rhi.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
        self.btn_download_rhi.clicked.connect(self.on_download_rhi_click)
        card_rhi.add_header_widget(self.btn_download_rhi)

        h_path = QHBoxLayout()
        h_path.setSpacing(8)
        self.line_rhi_path = QLineEdit()
        self.line_rhi_path.setReadOnly(True)
        self.line_rhi_path.setFixedHeight(34)
        self.line_rhi_path.setPlaceholderText("自动检测或手动指定 RHI.exe / RHI-Setup.exe 路径...")
        h_path.addWidget(self.line_rhi_path, 1)

        self.btn_browse_rhi = QPushButton("指定路径")
        self.btn_browse_rhi.setIcon(fluent_icon("folder", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
        self.btn_browse_rhi.setFixedHeight(34)
        self.btn_browse_rhi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse_rhi.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
        self.btn_browse_rhi.clicked.connect(self.on_browse_rhi_click)
        h_path.addWidget(self.btn_browse_rhi)

        self.btn_reset_rhi = QPushButton("自动检测")
        self.btn_reset_rhi.setIcon(fluent_icon("refresh", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
        self.btn_reset_rhi.setFixedHeight(34)
        self.btn_reset_rhi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_rhi.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
        self.btn_reset_rhi.clicked.connect(self.on_reset_rhi_click)
        h_path.addWidget(self.btn_reset_rhi)
        card_rhi.add_body_layout(h_path)

        self.lbl_rhi_status = QLabel("本地状态：正在检测 RHI...")
        self.lbl_rhi_status.setStyleSheet("font-size: 12px; font-weight: 600; color: #34D399; background: transparent; border: none;")
        card_rhi.add_body_widget(self.lbl_rhi_status)
        layout.addWidget(card_rhi)

        card_eco = FluentSettingsCard(
            title="当前选中游戏模组生态实时检测",
            subtitle="实时识别目标游戏目录的 ReShade 宿主及已部署的全部 .addon64 扩展模组",
            icon_name="layers",
            accent_hex="#A78BFA",
            is_dark=self.is_dark_mode,
        )
        self.lbl_rhi_eco_status = QLabel("正在读取当前选定游戏模组状态...")
        self.lbl_rhi_eco_status.setStyleSheet("font-size: 13px; line-height: 1.6; background: transparent; border: none;")
        self.lbl_rhi_eco_status.setWordWrap(True)
        card_eco.add_body_widget(self.lbl_rhi_eco_status)
        layout.addWidget(card_eco)

        self._refresh_rhi_display()
        layout.addStretch()
        return self._wrap_scroll(page)

    def _build_updater_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 22, 28, 24)
        layout.setSpacing(12)

        layout.addWidget(FluentPageHeader(
            "云端组件版本同步与离线缓存",
            "管理全部插帧内核版本、镜像加速节点与 AppData 离线组件库",
            is_dark=self.is_dark_mode,
        ))

        # Mirror speed test card
        self.card_mirror_info = FluentSettingsCard(
            title="云端更新源与镜像加速节点",
            subtitle="多节点实时测速与自动故障转移，保障组件下载稳定高速",
            icon_name="bolt",
            accent_hex="#F59E0B",
            is_dark=self.is_dark_mode,
        )
        self.btn_page4_speed_test = QPushButton("重新测速")
        self.btn_page4_speed_test.setIcon(fluent_icon("refresh", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
        self.btn_page4_speed_test.setFixedHeight(32)
        self.btn_page4_speed_test.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_page4_speed_test.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
        self.btn_page4_speed_test.clicked.connect(self.start_mirror_speed_test)
        self.card_mirror_info.add_header_widget(self.btn_page4_speed_test)

        self.lbl_page4_mirror_status = QLabel("正在自动测试各镜像源延迟并优选最快可用节点...")
        self.lbl_page4_mirror_status.setStyleSheet("font-size: 12px; font-weight: 600; color: #34D399; background: transparent; border: none;")
        self.lbl_page4_mirror_status.setWordWrap(True)
        self.card_mirror_info.add_body_widget(self.lbl_page4_mirror_status)
        layout.addWidget(self.card_mirror_info)

        # Local cache card
        self.card_cache_info = FluentSettingsCard(
            title="本地组件资产库与存储管理",
            subtitle="独立缓存于 AppData 目录，零污染软件本体与游戏目录",
            icon_name="folder",
            accent_hex="#34D399",
            is_dark=self.is_dark_mode,
        )
        self.btn_sync_now = QPushButton("同步最新组件")
        self.btn_sync_now.setIcon(fluent_icon("cloud", "#FFFFFF", size=14))
        self.btn_sync_now.setFixedHeight(32)
        self.btn_sync_now.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync_now.setStyleSheet(fluent_button_qss("primary", self.is_dark_mode))
        self.btn_sync_now.clicked.connect(self.on_sync_updates_click)
        self.card_cache_info.add_header_widget(self.btn_sync_now)

        self.btn_open_cache_folder = QPushButton("打开目录")
        self.btn_open_cache_folder.setIcon(fluent_icon("folder", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
        self.btn_open_cache_folder.setFixedHeight(32)
        self.btn_open_cache_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_cache_folder.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
        self.btn_open_cache_folder.clicked.connect(self.on_open_cache_dir_click)
        self.card_cache_info.add_header_widget(self.btn_open_cache_folder)

        self.btn_clear_cache = QPushButton("清空缓存")
        self.btn_clear_cache.setIcon(fluent_icon("trash", "#F87171", size=14))
        self.btn_clear_cache.setFixedHeight(32)
        self.btn_clear_cache.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_cache.setStyleSheet(fluent_button_qss("danger", self.is_dark_mode))
        self.btn_clear_cache.clicked.connect(self.on_clear_cache_click)
        self.card_cache_info.add_header_widget(self.btn_clear_cache)

        self.lbl_cache_detailed = QLabel("正在读取版本缓存索引...")
        self.lbl_cache_detailed.setStyleSheet("font-size: 12px; line-height: 1.6; background: transparent; border: none;")
        self.lbl_cache_detailed.setWordWrap(True)
        self.card_cache_info.add_body_widget(self.lbl_cache_detailed)
        layout.addWidget(self.card_cache_info)

        # Per-component Multi-Version Switcher Card
        self.card_component_versions = FluentSettingsCard(
            title="各插帧引擎模型在线升级与多版本切换",
            subtitle="支持单独检查更新、切换本地已缓存版本、下载历史/新版 Release 及本地手动导入",
            icon_name="library",
            accent_hex="#60CDFF",
            is_dark=self.is_dark_mode,
        )
        self.btn_check_all_components = QPushButton("检查全部版本")
        self.btn_check_all_components.setIcon(fluent_icon("refresh", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=14))
        self.btn_check_all_components.setFixedHeight(32)
        self.btn_check_all_components.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_all_components.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
        self.btn_check_all_components.clicked.connect(lambda: self.check_all_components_online(silent=False))
        self.card_component_versions.add_header_widget(self.btn_check_all_components)

        self.lbl_comp_check_summary = QLabel("提示：点击右上角「检查全部版本」即可拉取云端最新 Release 列表")
        self.lbl_comp_check_summary.setStyleSheet("font-size: 12px; color: #C6C6C6; background: transparent; border: none;")
        self.lbl_comp_check_summary.setWordWrap(True)
        self.card_component_versions.add_body_widget(self.lbl_comp_check_summary)

        component_specs = [
            (BackendType.STANDALONE, "模式 A · dashdogy / MFG-Unlocker", "RTX 20/30/40/50 + AMD/Intel 通用多帧解锁器", True, None),
            (BackendType.OPTISCALER_FSR, "模式 B · OptiScaler 跨架构转译", "XeSS 2.0 (XeFG) / AMD FSR 3.1 转译桥接", False, "optiscaler"),
            (BackendType.DLSSG_SM86, "模式 C · dlssg_for_sm86 原生插帧", "RTX 20/30 系原生 DLSS-G 加速内核", False, None),
            (BackendType.RESHADE_ADDON, "模式 D · RenoDX MFGUnlock 插件", "ReShade Addon（官方原版 / zeXPro 汉化通道）", True, "mfg_addon"),
            (BackendType.RHI, "RHI · ReShade HDR Installer", "RankFTW/RHI 模组底座安装工具", False, None),
        ]

        self._comp_row_frames = []
        for b_enum, b_title, b_sub, allow_import, channel_kind in component_specs:
            b_key = b_enum.value
            row_box = QFrame()
            row_box.setObjectName("CompVersionRow")
            row_box.setStyleSheet(
                "QFrame#CompVersionRow { background-color: rgba(255,255,255,0.04); "
                "border: 1px solid rgba(255,255,255,0.08); border-radius: 6px; }"
                if self.is_dark_mode else
                "QFrame#CompVersionRow { background-color: #F7F7F7; border: 1px solid #E5E5E5; border-radius: 6px; }"
            )
            self._comp_row_frames.append(row_box)
            rb_v = QVBoxLayout(row_box)
            rb_v.setContentsMargins(12, 9, 12, 9)
            rb_v.setSpacing(6)

            head_h = QHBoxLayout()
            head_h.setSpacing(8)
            lbl_n = QLabel(f"<b>{b_title}</b>  <span style='color:#B3B3B3; font-size:11px;'>{b_sub}</span>")
            lbl_n.setTextFormat(Qt.TextFormat.RichText)
            lbl_n.setWordWrap(True)
            lbl_n.setStyleSheet("background: transparent; border: none;")
            head_h.addWidget(lbl_n, 1)

            lbl_badge = QLabel("本地就绪")
            lbl_badge.setStyleSheet("font-size: 11px; font-weight: 700; color: #34D399; background: transparent; border: none;")
            head_h.addWidget(lbl_badge)
            rb_v.addLayout(head_h)

            ctrl_h = QHBoxLayout()
            ctrl_h.setSpacing(8)

            combo_ch = None
            if channel_kind == "optiscaler":
                combo_ch = QComboBox()
                combo_ch.addItem("Nightly 预览", "nightly")
                combo_ch.addItem("Stable 稳定", "stable")
                combo_ch.setMinimumWidth(115)
                combo_ch.setFixedHeight(30)
                ctrl_h.addWidget(combo_ch)
            elif channel_kind == "mfg_addon":
                combo_ch = QComboBox()
                combo_ch.addItem("zeXPro 汉化版", "zexpro_chs")
                combo_ch.addItem("官方原版", "official")
                combo_ch.setMinimumWidth(125)
                combo_ch.setFixedHeight(30)
                ctrl_h.addWidget(combo_ch)

            combo_ver = QComboBox()
            combo_ver.setFixedHeight(30)
            combo_ver.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            ctrl_h.addWidget(combo_ver, 1)

            btn_chk = QPushButton("检查")
            btn_chk.setIcon(fluent_icon("refresh", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=13))
            btn_chk.setFixedHeight(30)
            btn_chk.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_chk.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
            btn_chk.clicked.connect(lambda _=False, bk=b_key: self._check_single_component(bk, silent=False))
            ctrl_h.addWidget(btn_chk)

            btn_apply = QPushButton("应用 / 下载")
            btn_apply.setIcon(fluent_icon("download", "#FFFFFF", size=13))
            btn_apply.setFixedHeight(30)
            btn_apply.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_apply.setStyleSheet(fluent_button_qss("primary", self.is_dark_mode))
            btn_apply.clicked.connect(lambda _=False, bk=b_key: self._apply_or_download_component_version(bk))
            ctrl_h.addWidget(btn_apply)

            if allow_import:
                btn_imp = QPushButton("导入")
                btn_imp.setIcon(fluent_icon("add", "#EAEAEA" if self.is_dark_mode else "#1F1F1F", size=13))
                btn_imp.setFixedHeight(30)
                btn_imp.setToolTip("从本地导入 .dll / .addon64 文件到组件库并激活")
                btn_imp.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_imp.setStyleSheet(fluent_button_qss("secondary", self.is_dark_mode))
                btn_imp.clicked.connect(lambda _=False, bk=b_key: self._import_local_component_action(bk))
                ctrl_h.addWidget(btn_imp)

            rb_v.addLayout(ctrl_h)
            self.card_component_versions.add_body_widget(row_box)

            self._component_ui_rows[b_key] = {
                "backend": b_enum,
                "title": b_title,
                "badge": lbl_badge,
                "combo_ver": combo_ver,
                "combo_ch": combo_ch,
                "btn_chk": btn_chk,
                "btn_apply": btn_apply,
            }

        layout.addWidget(self.card_component_versions)
        layout.addStretch()
        return self._wrap_scroll(page)

    def _build_backup_page(self) -> QWidget:
        """WinUI 3 Backup & Rollback Page."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 22, 28, 24)
        layout.setSpacing(12)

        layout.addWidget(FluentPageHeader(
            "系统清单事务与一键无损还原",
            "基于 .mfg_patch_manifest.json 精准追踪注入文件，安全还原游戏原生目录",
            is_dark=self.is_dark_mode,
        ))

        card_target = FluentSettingsCard(
            title="选择还原目标游戏",
            subtitle="查看目标游戏的当前补丁状态与文件清单快照",
            icon_name="gamepad",
            accent_hex="#34D399",
            is_dark=self.is_dark_mode,
        )
        self.combo_backup_game = QComboBox()
        self.combo_backup_game.setFixedHeight(34)
        self.combo_backup_game.currentIndexChanged.connect(self._on_backup_game_changed)
        card_target.add_body_widget(self.combo_backup_game)

        self.lbl_backup_detail = QLabel("请在上方选择需要检查或还原的游戏...")
        self.lbl_backup_detail.setStyleSheet("font-size: 12px; line-height: 1.55; background: transparent; border: none;")
        self.lbl_backup_detail.setWordWrap(True)
        card_target.add_body_widget(self.lbl_backup_detail)
        layout.addWidget(card_target)

        card_action = FluentSettingsCard(
            title="一键安全纯净回滚",
            subtitle="仅清理工具箱写入的代理与配置文件，绝不误删游戏本体内容",
            icon_name="shield",
            accent_hex="#F87171",
            is_dark=self.is_dark_mode,
        )
        self.lbl_manifest_summary = QLabel("清单状态：未检测到修补快照")
        self.lbl_manifest_summary.setStyleSheet("font-size: 12px; color: #C6C6C6; background: transparent; border: none;")
        card_action.add_body_widget(self.lbl_manifest_summary)

        self.btn_execute_restore = QPushButton("还原当前选中游戏：【未选择】 到官方纯净原版")
        self.btn_execute_restore.setIcon(fluent_icon("rotate_ccw", "#F87171", size=14))
        self.btn_execute_restore.setFixedHeight(36)
        self.btn_execute_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_execute_restore.setStyleSheet(fluent_button_qss("danger", self.is_dark_mode))
        self.btn_execute_restore.clicked.connect(self.on_restore_click)
        card_action.add_body_widget(self.btn_execute_restore)
        layout.addWidget(card_action)

        layout.addStretch()
        return self._wrap_scroll(page)

    def _refresh_subpage_button_themes(self):
        """Sync monochrome icons & WinUI 3 button styles on subpages when theme toggles."""
        is_dark = self.is_dark_mode
        ic = "#EAEAEA" if is_dark else "#1F1F1F"
        sec_qss = fluent_button_qss("secondary", is_dark)
        pri_qss = fluent_button_qss("primary", is_dark)
        dan_qss = fluent_button_qss("danger", is_dark)
        for btn in getattr(self, "_engine_cfg_buttons", []):
            btn.setIcon(fluent_icon("sliders", ic, size=14))
            btn.setStyleSheet(sec_qss)
        for attr, icon_name, qss in (
            ("btn_launch_rhi", "play", pri_qss),
            ("btn_download_rhi", "download", sec_qss),
            ("btn_browse_rhi", "folder", sec_qss),
            ("btn_reset_rhi", "refresh", sec_qss),
            ("btn_page4_speed_test", "refresh", sec_qss),
            ("btn_sync_now", "cloud", pri_qss),
            ("btn_open_cache_folder", "folder", sec_qss),
            ("btn_clear_cache", "trash", dan_qss),
            ("btn_check_all_components", "refresh", sec_qss),
            ("btn_execute_restore", "rotate_ccw", dan_qss),
        ):
            btn = getattr(self, attr, None)
            if btn is not None:
                c = "#FFFFFF" if qss == pri_qss else ("#F87171" if qss == dan_qss else ic)
                btn.setIcon(fluent_icon(icon_name, c, size=14))
                btn.setStyleSheet(qss)
        for row_f in getattr(self, "_comp_row_frames", []):
            row_f.setStyleSheet(
                "QFrame#CompVersionRow { background-color: rgba(255,255,255,0.04); "
                "border: 1px solid rgba(255,255,255,0.08); border-radius: 6px; }"
                if is_dark else
                "QFrame#CompVersionRow { background-color: #F7F7F7; border: 1px solid #E5E5E5; border-radius: 6px; }"
            )
        sub_c = "#C6C6C6" if is_dark else "#555555"
        for lbl_attr in ("lbl_comp_check_summary", "lbl_manifest_summary"):
            lbl = getattr(self, lbl_attr, None)
            if lbl is not None:
                lbl.setStyleSheet(f"font-size: 12px; color: {sub_c}; background: transparent; border: none;")

    def _create_card(self, badge_char: str, badge_color: str, badge_text_color: str, title: str, desc: str) -> QFrame:
        card = QFrame()
        card.setProperty("class", "card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(10)

        badge = QLabel(badge_char)
        badge.setFixedSize(36, 36)
        badge.setStyleSheet(f"""
            background-color: {badge_color};
            color: {badge_text_color};
            border-radius: 8px;
            font-size: 16px;
            font-weight: 800;
            qproperty-alignment: AlignCenter;
            border: none;
        """)
        header.addWidget(badge)

        text_vbox = QVBoxLayout()
        text_vbox.setSpacing(2)
        lbl_title = QLabel(title)
        lbl_title.setStyleSheet("font-size: 14px; font-weight: bold;")
        lbl_title.setWordWrap(True)
        lbl_desc = QLabel(desc)
        lbl_desc.setStyleSheet("font-size: 12px; color: #B8B8B8;")
        lbl_desc.setWordWrap(True)
        text_vbox.addWidget(lbl_title)
        text_vbox.addWidget(lbl_desc)
        header.addLayout(text_vbox, 1)

        layout.addLayout(header)
        return card

    # ------------------ EVENT HANDLERS & LOGIC ------------------
    def switch_page(self, index: int):
        prev_idx = self.stacked_widget.currentIndex()
        self.stacked_widget.setCurrentIndex(index)
        if hasattr(self, "nav_rail"):
            self.nav_rail.set_active(index)
        if prev_idx != index:
            animate_page_transition(self.stacked_widget.currentWidget(), duration_ms=165)

        # Update backup page selector if switching there
        if index == 5:
            self._update_backup_page_dropdown()
        elif index == 1 and hasattr(self, "game_library_widget"):
            self.game_library_widget.refresh_statuses()

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        if hasattr(self, "btn_max"):
            self.btn_max.set_maximized_state(self.isMaximized())

    def changeEvent(self, event):
        if event.type() == event.Type.WindowStateChange:
            if hasattr(self, "btn_max"):
                self.btn_max.set_maximized_state(self.isMaximized())
        elif event.type() == event.Type.ActivationChange and self.isActiveWindow():
            self._sync_selected_game_from_cache()
        super().changeEvent(event)

    def _sync_selected_game_from_cache(self):
        try:
            from core.game_cache import GameCacheManager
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
                        self._on_game_dropdown_changed(i)
                        self.combo_games.blockSignals(False)
                    return
        except Exception:
            pass

    def _on_backend_dropdown_changed(self, index: int = 0):
        data = self.combo_backend.currentData()
        backend_str = data.value if hasattr(data, 'value') else str(data)

        if backend_str in [BackendType.STANDALONE.value, "dashdogy"]:
            self.lbl_backend_desc.setText("模式 A (dashdogy): Universal 多帧解锁器 1.7.1，全显卡可用；AMD 默认 XeSS 多帧生成，进游戏按 Backspace 呼出菜单")
            self.lbl_backend_desc.setStyleSheet("font-size: 11px; color: #2F8F5B; font-weight: 600;")
            if hasattr(self, "lbl_rhi_desc_hint"):
                self.lbl_rhi_desc_hint.setText("当前为模式 A (原生通用解锁) · 可在此处用 RHI 安装滤镜模组")
        elif backend_str in [BackendType.OPTISCALER_FSR.value, "optiscaler"]:
            self.lbl_backend_desc.setText("模式 B (OptiScaler): 跨架构显卡转译内核，支持全显卡架构（N卡/A卡/Intel），按 Insert 呼出菜单")
            self.lbl_backend_desc.setStyleSheet("font-size: 11px; color: #ea580c; font-weight: 600;")
            if hasattr(self, "lbl_rhi_desc_hint"):
                self.lbl_rhi_desc_hint.setText("当前为模式 B 跨卡转译 · 可使用 RHI 部署 HDR 高级色彩生态")
        elif backend_str in [BackendType.RESHADE_ADDON.value, "mavismmg"]:
            self.lbl_backend_desc.setText("模式 D (MFGAdaUnlock-RenoDX): 走 ReShade/RHI 插件，RTX 40 解锁 3x/4x/6x；与 DLSS 5 共用 ReShade，可同时加载；进游戏按 Home 打开 MFG Unlock 面板")
            self.lbl_backend_desc.setStyleSheet("font-size: 11px; color: #7c3aed; font-weight: 600;")
            if hasattr(self, "lbl_rhi_desc_hint"):
                self.lbl_rhi_desc_hint.setText("当前为模式 D ReShade 插件 · 与 DLSS 5 共用 RHI 底座，互不冲突")
        elif backend_str in [BackendType.DLSSG_SM86.value, "dlssg_sm86"]:
            self.lbl_backend_desc.setText("模式 C (dlssg_for_sm86): RTX 20/30 系首选！官方原生 2X 插帧内核，与 DLSS 5 (dxgi.dll) 完美共存")
            self.lbl_backend_desc.setStyleSheet("font-size: 11px; color: #10b981; font-weight: 600;")
            if hasattr(self, "lbl_rhi_desc_hint"):
                self.lbl_rhi_desc_hint.setText("当前为模式 C 原生 2X 插帧 · 零冲突共存 DLSS 5 (若需 3X/4X 多帧请选模式 A)")
        else:
            gpu_name = get_system_gpu_name()
            gpu_upper = gpu_name.upper()
            _gpu_upper = (gpu_name or "").upper()
            _is_amd = any(k in _gpu_upper for k in ("AMD", "RADEON", "ATI "))
            if _is_amd:
                self.lbl_backend_desc.setText(
                    f"智能优选 (显卡: {gpu_name}): AMD 显卡 → 默认【模式 A + XeSS 多帧生成 (XeMFG)】"
                )
                self.lbl_backend_desc.setStyleSheet("font-size: 11px; color: #b91c1c; font-weight: 600;")
            else:
                self.lbl_backend_desc.setText(
                    f"智能优选 (显卡: {gpu_name}): 默认【模式 A (Universal 多帧解锁器)】"
                    " — 1.7.1 起 RTX 20/30/40/50 全系可用"
                )
                self.lbl_backend_desc.setStyleSheet("font-size: 11px; color: #2F8F5B; font-weight: 600;")
            if hasattr(self, "lbl_rhi_desc_hint"):
                self.lbl_rhi_desc_hint.setText("各模式均已就绪 · 也可随时用 RHI 补充生态")
    def on_show_guide_click(self):
        backend = self.combo_backend.currentData()
        backend_str = backend.value if hasattr(backend, "value") else str(backend)
        if backend_str in [BackendType.OPTISCALER_FSR.value, "optiscaler"]:
            initial_tab = 1
        else:
            initial_tab = 0
        dlg = ModernTranslationGuideDialog(self, is_dark=self.is_dark_mode, initial_tab=initial_tab)
        dlg.exec()

    def _update_preset_summary(self):
        try:
            summary_a = get_mode_a_preset_summary()
            summary_b = get_preset_summary()
            summary_c = get_dlssg_sm86_preset_summary()
            if hasattr(self, "lbl_preset_summary"):
                self.lbl_preset_summary.setText(f"模式 A (dashdogy): {summary_a}\n模式 B (OptiScaler): {summary_b}\n模式 C (dlssg_for_sm86): {summary_c}")
        except Exception:
            pass

    def _update_entry_cards_style(self):
        is_dark = self.is_dark_mode
        has_wp = bool(getattr(self, "wallpaper_pixmap", None) and not self.wallpaper_pixmap.isNull() and getattr(self, "wallpaper_config", {}).get("enabled", False))
        card_op = max(0.50, float(getattr(self, "wallpaper_config", {}).get("card_opacity", 0.86)))
        card_bg = (f"rgba(26, 28, 36, {card_op:.2f})" if is_dark else f"rgba(255, 255, 255, {card_op:.2f})") if has_wp else ("#2A2B2C" if is_dark else "#FFFFFF")
        card_bd = ("rgba(255, 255, 255, 0.12)" if is_dark else "rgba(0, 0, 0, 0.08)") if has_wp else ("#3A3A3A" if is_dark else "#E5E5E5")
        card_hover_bg = (f"rgba(45, 48, 58, {card_op:.2f})" if is_dark else f"rgba(240, 243, 248, {card_op:.2f})") if has_wp else ("#343434" if is_dark else "#EFEFEF")
        if is_dark:
            guide_qss = f"""
                QFrame#CardGuide {{
                    background-color: {card_bg};
                    border: 1px solid {card_bd};
                    border-radius: 11px;
                    min-height: 42px;
                }}
                QFrame#CardGuide:hover {{
                    background-color: {card_hover_bg};
                    border: 1px solid #4A4A4A;
                }}
            """
            preset_qss = f"""
                QFrame#CardPreset {{
                    background-color: {card_bg};
                    border: 1px solid {card_bd};
                    border-radius: 11px;
                    min-height: 52px;
                }}
                QFrame#CardPreset:hover {{
                    background-color: {card_hover_bg};
                    border: 1px solid #4A4A4A;
                }}
            """
            btn_bink_qss = "QPushButton { background: transparent; color: #A0A0A0; border: none; font-size: 12px; font-weight: bold; text-align: left; padding: 6px 8px; border-radius: 8px; } QPushButton:hover { background-color: #3A3A3A; color: #E8E8E8; } QPushButton:pressed { background-color: #444444; }"
            btn_guide_qss = "QPushButton { background: transparent; color: #A0A0A0; border: none; font-size: 12px; font-weight: bold; text-align: left; padding: 6px 8px; border-radius: 8px; } QPushButton:hover { background-color: #3A3A3A; color: #E8E8E8; } QPushButton:pressed { background-color: #444444; }"
            btn_preset_qss = "QPushButton { background: transparent; color: #A0A0A0; border: none; font-size: 12px; font-weight: bold; text-align: left; padding: 6px 8px; border-radius: 8px; } QPushButton:hover { background-color: #3A3A3A; color: #E8E8E8; } QPushButton:pressed { background-color: #444444; }"
            lbl_summary_col = "#A0A0A0"
            info_qss = f"""
                QFrame#CardGameInfo {{
                    background-color: {card_bg};
                    border: 1px solid {card_bd};
                    border-radius: 10px;
                }}
            """
            btn_pick_qss = """
                QPushButton#BtnPickExe, QPushButton#BtnPickDir, QPushButton#BtnPickProcess {
                    background-color: #2A2B2C;
                    color: #A7F3D0;
                    border: 1px solid #3A3A3A;
                    border-radius: 8px;
                    font-size: 11px;
                    font-weight: 600;
                    padding: 6px 10px;
                }
                QPushButton#BtnPickExe:hover, QPushButton#BtnPickDir:hover, QPushButton#BtnPickProcess:hover {
                    background-color: #2F8F5B;
                    color: #ffffff;
                    border: 1px solid #3E9E69;
                }
            """
            btn_rescan_qss = """
                QPushButton#BtnRescanHeader, QPushButton#BtnOpenPosterWall {
                    background-color: #2A2B2C;
                    color: #7ED9A2;
                    border: 1px solid #3A3A3A;
                    border-radius: 6px;
                    font-size: 11px;
                    font-weight: 600;
                    padding: 2px 10px;
                }
                QPushButton#BtnRescanHeader:hover, QPushButton#BtnOpenPosterWall:hover {
                    background-color: #2F8F5B;
                    color: #ffffff;
                    border: 1px solid #3E9E69;
                }
            """
            btn_open_dir_qss = """
                QPushButton {
                    background-color: #3A3A3A;
                    color: #D4D4D4;
                    border: 1px solid #4A4A4A;
                    border-radius: 5px;
                    font-size: 12px;
                }
                QPushButton:hover {
                    background-color: #4A4A4A;
                    color: #ffffff;
                }
            """
            badge_game_qss = """
                background-color: #303132;
                color: #8AB4F8;
                border-radius: 10px;
                font-size: 18px;
                font-weight: 800;
                qproperty-alignment: AlignCenter;
                border: 1px solid #3A3A3A;
            """
            path_lbl_color = "#E8E8E8"
            title_lbl_color = "#A0A0A0"
        else:
            guide_qss = """
                QFrame#CardGuide {
                    background-color: #FFFFFF;
                    border: 1px solid #E5E5E5;
                    border-radius: 11px;
                    min-height: 42px;
                }
                QFrame#CardGuide:hover {
                    background-color: #EFEFEF;
                    border: 1px solid #D4D4D4;
                }
            """
            preset_qss = """
                QFrame#CardPreset {
                    background-color: #FFFFFF;
                    border: 1px solid #E5E5E5;
                    border-radius: 11px;
                    min-height: 52px;
                }
                QFrame#CardPreset:hover {
                    background-color: #EFEFEF;
                    border: 1px solid #D4D4D4;
                }
            """
            btn_bink_qss = "QPushButton { background: transparent; color: #5A5A5A; border: none; font-size: 12px; font-weight: bold; text-align: left; padding: 6px 8px; border-radius: 8px; } QPushButton:hover { background-color: #E8E8E8; color: #1A1A1A; } QPushButton:pressed { background-color: #DCDCDC; }"
            btn_guide_qss = "QPushButton { background: transparent; color: #5A5A5A; border: none; font-size: 12px; font-weight: bold; text-align: left; padding: 6px 8px; border-radius: 8px; } QPushButton:hover { background-color: #E8E8E8; color: #1A1A1A; } QPushButton:pressed { background-color: #DCDCDC; }"
            btn_preset_qss = "QPushButton { background: transparent; color: #5A5A5A; border: none; font-size: 12px; font-weight: bold; text-align: left; padding: 6px 8px; border-radius: 8px; } QPushButton:hover { background-color: #E8E8E8; color: #1A1A1A; } QPushButton:pressed { background-color: #DCDCDC; }"
            lbl_summary_col = "#5A5A5A"
            info_qss = """
                QFrame#CardGameInfo {
                    background-color: #F5F5F5;
                    border: 1px solid #E5E5E5;
                    border-radius: 10px;
                }
            """
            btn_pick_qss = """
                QPushButton#BtnPickExe, QPushButton#BtnPickDir, QPushButton#BtnPickProcess {
                    background-color: #EFEFEF;
                    color: #26784C;
                    border: 1px solid #D4D4D4;
                    border-radius: 8px;
                    font-size: 11px;
                    font-weight: 600;
                    padding: 6px 10px;
                }
                QPushButton#BtnPickExe:hover, QPushButton#BtnPickDir:hover, QPushButton#BtnPickProcess:hover {
                    background-color: #E8E8E8;
                    color: #1e40af;
                    border: 1px solid #A7F3D0;
                }
            """
            btn_rescan_qss = """
                QPushButton#BtnRescanHeader, QPushButton#BtnOpenPosterWall {
                    background-color: #F5F5F5;
                    color: #26784C;
                    border: 1px solid #D4D4D4;
                    border-radius: 6px;
                    font-size: 11px;
                    font-weight: 600;
                    padding: 2px 10px;
                }
                QPushButton#BtnRescanHeader:hover, QPushButton#BtnOpenPosterWall:hover {
                    background-color: #E8E8E8;
                    color: #1e40af;
                    border: 1px solid #3E9E69;
                }
            """
            btn_open_dir_qss = """
                QPushButton {
                    background-color: #E5E5E5;
                    color: #3A3A3A;
                    border: 1px solid #D4D4D4;
                    border-radius: 5px;
                    font-size: 12px;
                }
                QPushButton:hover {
                    background-color: #D4D4D4;
                    color: #292929;
                }
            """
            badge_game_qss = """
                background-color: #EFEFEF;
                color: #2F8F5B;
                border-radius: 10px;
                font-size: 18px;
                font-weight: 800;
                qproperty-alignment: AlignCenter;
                border: 1px solid #E5E5E5;
            """
            path_lbl_color = "#3A3A3A"
            title_lbl_color = "#8A8A8A"

        if hasattr(self, "card_guide"):
            self.card_guide.setStyleSheet(guide_qss)
        if hasattr(self, "card_preset"):
            self.card_preset.setStyleSheet(preset_qss)
        if hasattr(self, "btn_show_guide"):
            self.btn_show_guide.setStyleSheet(btn_guide_qss)
        if hasattr(self, "btn_preset_cfg"):
            self.btn_preset_cfg.setStyleSheet(btn_preset_qss)
        if hasattr(self, "lbl_preset_summary"):
            self.lbl_preset_summary.setStyleSheet(f"font-size: 11px; color: {lbl_summary_col}; line-height: 1.3;")

        if hasattr(self, "card_game_info"):
            self.card_game_info.setStyleSheet(info_qss)
        if hasattr(self, "btn_pick_exe"):
            self.btn_pick_exe.setStyleSheet(btn_pick_qss)
        if hasattr(self, "btn_pick_dir"):
            self.btn_pick_dir.setStyleSheet(btn_pick_qss)
        if hasattr(self, "btn_rescan_header"):
            self.btn_rescan_header.setStyleSheet(btn_rescan_qss)
        if hasattr(self, "btn_open_poster_wall"):
            self.btn_open_poster_wall.setStyleSheet(btn_rescan_qss)
        if hasattr(self, "btn_open_game_dir"):
            self.btn_open_game_dir.setStyleSheet(btn_open_dir_qss)
        if hasattr(self, "badge_game"):
            self.badge_game.setStyleSheet(badge_game_qss)
        if hasattr(self, "lbl_game_path"):
            self.lbl_game_path.setStyleSheet(f"font-size: 11px; color: {path_lbl_color}; line-height: 1.3;")
        if hasattr(self, "card_game_info"):
            for title_lbl in self.card_game_info.findChildren(QLabel, "InfoRowTitle"):
                title_lbl.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {title_lbl_color};")
        if hasattr(self, "selected_game") and self.selected_game and hasattr(self, "lbl_info_patch"):
            patch_text, patch_color = self._format_game_patch_status(self.selected_game)
            self.lbl_info_patch.setText(patch_text)
            self.lbl_info_patch.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {patch_color};")

        # Neutral DM-style RHI banner + GPU badge (no rainbow gradients)
        if hasattr(self, "rhi_banner") and hasattr(self, "lbl_rhi_t"):
            if is_dark:
                self.rhi_banner.setStyleSheet(
                    "QFrame#RHIBanner { background-color: #2A2B2C; border: 1px solid #3A3A3A; border-radius: 10px; }"
                )
                self.lbl_rhi_t.setStyleSheet("font-size: 13px; font-weight: bold; color: #E8E8E8; background: transparent; border: none;")
                self.lbl_rhi_desc_hint.setStyleSheet("font-size: 11px; color: #A0A0A0; background: transparent; border: none;")
                self.btn_launch_rhi_quick.setStyleSheet(
                    "QPushButton { background-color: #8FE3B0; color: #10231A; border: none; border-radius: 6px; padding: 7px 14px; font-size: 12px; font-weight: 800; }"
                    "QPushButton:hover { background-color: #7ED9A2; }"
                )
            else:
                self.rhi_banner.setStyleSheet(
                    "QFrame#RHIBanner { background-color: #FFFFFF; border: 1px solid #E5E5E5; border-radius: 10px; }"
                )
                self.lbl_rhi_t.setStyleSheet("font-size: 13px; font-weight: bold; color: #1A1A1A; background: transparent; border: none;")
                self.lbl_rhi_desc_hint.setStyleSheet("font-size: 11px; color: #8A8A8A; background: transparent; border: none;")
                self.btn_launch_rhi_quick.setStyleSheet(
                    "QPushButton { background-color: #8FE3B0; color: #10231A; border: none; border-radius: 6px; padding: 7px 14px; font-size: 12px; font-weight: 800; }"
                    "QPushButton:hover { background-color: #7ED9A2; }"
                )
        if hasattr(self, "badge_mfg"):
            if is_dark:
                self.badge_mfg.setStyleSheet(
                    "background-color: #303132; color: #8FE3B0; font-size: 12px; font-weight: bold;"
                    " border-radius: 12px; padding: 8px 16px; qproperty-alignment: AlignCenter; border: 1px solid #3A3A3A;"
                )
            else:
                self.badge_mfg.setStyleSheet(
                    "background-color: #EFEFEF; color: #2F8F5B; font-size: 12px; font-weight: bold;"
                    " border-radius: 12px; padding: 8px 16px; qproperty-alignment: AlignCenter; border: 1px solid #E5E5E5;"
                )

    def _update_ini_watcher_target(self):
        """Update file system watcher to track the selected game's directory and INI files."""
        try:
            watched_files = self._ini_watcher.files()
            if watched_files:
                self._ini_watcher.removePaths(watched_files)
            watched_dirs = self._ini_watcher.directories()
            if watched_dirs:
                self._ini_watcher.removePaths(watched_dirs)
        except Exception:
            pass

        if not self.selected_game or not self.selected_game.target_dir:
            return

        target_dir = Path(self.selected_game.target_dir)
        if not target_dir.exists():
            return

        # Watch the directory itself (to detect new INI creation by game)
        try:
            self._ini_watcher.addPath(str(target_dir))
        except Exception:
            pass

        # Watch target INI / JSON config files if they exist
        ini_candidates = [
            "OptiScaler.ini",
            "nvngx.ini",
            "ReShade.ini",
            "RTXMFG-UI.ini",
            "mfg_unlocker.ini",
            "RTXMFG-Universal.json",
        ]
        for name in ini_candidates:
            ini_p = target_dir / name
            if ini_p.exists():
                try:
                    self._ini_watcher.addPath(str(ini_p))
                except Exception:
                    pass

    def _on_ini_file_changed(self, path: str):
        if self._suppress_sync:
            return
        self._debounce_timer.start(400)

    def _on_ini_dir_changed(self, path: str):
        if self._suppress_sync:
            return
        self._update_ini_watcher_target()
        self._debounce_timer.start(400)

    def _on_ini_debounce_timeout(self):
        self._check_and_sync_from_game_ini(silent=False)

    def _check_and_sync_from_game_ini(self, silent: bool = False):
        if self._suppress_sync or not self.selected_game or not self.selected_game.target_dir:
            return

        target_dir = Path(self.selected_game.target_dir)
        if not target_dir.exists():
            return

        changed_any = False
        feedback_messages = []

        # 0. Reverse sync Mode A (RTXMFG-UI.ini / mfg_unlocker.ini)
        mode_a_data = IniConfigManager.read_mode_a_reverse(target_dir)
        if mode_a_data:
            if mode_a_data.get("xemfg_standalone"):
                self._suppress_sync = True
                try:
                    IniConfigManager.heal_mode_a_xemfg_streamline(target_dir)
                finally:
                    self._suppress_sync = False
            cur_a = load_mode_a_preset()
            diff_a = {k: v for k, v in mode_a_data.items() if cur_a.get(k) != v}
            if diff_a:
                cur_a.update(diff_a)
                save_mode_a_preset(cur_a)
                changed_any = True
                feedback_messages.append(f"dashdogy [{get_mode_a_preset_summary(cur_a)}]")

        # 1. Reverse sync Mode C (OptiScaler.ini / nvngx.ini)
        mode_c_data = IniConfigManager.read_mode_c_reverse(target_dir)
        if mode_c_data:
            cur_preset = load_optiscaler_preset()
            diff_c = {k: v for k, v in mode_c_data.items() if cur_preset.get(k) != v}
            # 防止单个旧游戏的局部反向同步将全局默认超分错误污染为 "xess"
            if "dx12_upscaler" in diff_c and diff_c["dx12_upscaler"] in ("xess", "dlss") and not cur_preset.get("user_customized_upscaler", False):
                diff_c.pop("dx12_upscaler", None)
            if diff_c:
                cur_preset.update(diff_c)
                save_optiscaler_preset(cur_preset)
                changed_any = True
                feedback_messages.append(f"OptiScaler [{get_preset_summary(cur_preset)}]")

        # 2. Reverse sync Mode B (ReShade.ini)
        mode_b_data = IniConfigManager.read_mode_b_reverse(target_dir)
        if mode_b_data:
            cur_b = load_reshade_preset()
            diff_b = {k: v for k, v in mode_b_data.items() if cur_b.get(k) != v}
            if diff_b:
                cur_b.update(diff_b)
                save_reshade_preset(cur_b)
                changed_any = True
                feedback_messages.append(f"RenoDX [{get_reshade_preset_summary(cur_b)}]")

        # 3. Reverse sync Mode C (dlssg_sm86.ini)
        mode_sm86_data = IniConfigManager.read_dlssg_sm86_reverse(target_dir)
        if mode_sm86_data:
            cur_sm86 = load_dlssg_sm86_preset()
            diff_sm86 = {k: v for k, v in mode_sm86_data.items() if cur_sm86.get(k) != v}
            if diff_sm86:
                cur_sm86.update(diff_sm86)
                save_dlssg_sm86_preset(cur_sm86)
                changed_any = True
                feedback_messages.append(f"dlssg_for_sm86 [{get_dlssg_sm86_preset_summary(cur_sm86)}]")

        if changed_any:
            self._update_preset_summary()
            details = " · ".join(feedback_messages)
            if not silent:
                if hasattr(self, "top_alert"):
                    self.top_alert.setText(f"检测到游戏内配置已变更，工具箱已实时自动同步！({details})")
                if hasattr(self, "lbl_status"):
                    self.lbl_status.setText(f"● 双向同步: 已自动同步游戏内改动 ({details})")

    def on_open_preset_config_dialog(self, initial_mode=None):
        dlg = OptiScalerPresetDialog(self, is_dark=self.is_dark_mode, game=self.selected_game, initial_mode=initial_mode)
        self._suppress_sync = True
        accepted = False
        try:
            if dlg.exec():
                accepted = True
                self._update_preset_summary()
                self._update_ini_watcher_target()
        finally:
            if accepted:
                QTimer.singleShot(800, lambda: setattr(self, "_suppress_sync", False))
            else:
                self._suppress_sync = False

            game_sync_note = ""
            if self.selected_game:
                game_sync_note = f"\n\n【双向同步执行成功】\n已直接同步更新目标游戏目录: {self.selected_game.name}\n({self.selected_game.target_dir})"

            ModernDialog.info(
                self,
                "多帧生成配置已保存并同步",
                f"预设参数已成功更新！\n\n【模式 A (dashdogy 原生多帧解锁器)】\n{get_mode_a_preset_summary()}\n\n【模式 B (OptiScaler 跨架构转译)】\n{get_preset_summary()}\n\n【模式 C (dlssg_for_sm86 原生插帧)】\n{get_dlssg_sm86_preset_summary()}{game_sync_note}\n\n【运行时生效说明】\n• 游戏未运行时：进游戏开启【DLSS 帧生成】即直接生效。\n• 游戏运行中修改：部分底层图形 DLL 仅在启动时读取一次 ini，若游戏内未自动刷新，可在游戏内按 Backspace/Insert 重载或重启游戏即可生效！",
                self.is_dark_mode
            )

    def on_quick_launch_rhi_for_game(self):
        dlg = ModernRHIGuideDialog(
            self,
            game_info=self.selected_game,
            rhi_installer=self.rhi,
            is_dark=self.is_dark_mode
        )
        dlg.exec()

    def _load_cache_status(self):
        reg = self.updater.load_registry()
        dash_tag = reg.get(BackendType.STANDALONE.value, {}).get("latest_tag", "未下载")
        mavis_tag = reg.get(BackendType.RESHADE_ADDON.value, {}).get("latest_tag", "未下载")
        opti_tag = reg.get(BackendType.OPTISCALER_FSR.value, {}).get("latest_tag", "未下载")
        sm86_tag = reg.get(BackendType.DLSSG_SM86.value, {}).get("latest_tag", "0.4.2")
        rhi_tag = reg.get(BackendType.RHI.value, {}).get("latest_tag")
        rhi_found, rhi_path = self.rhi.is_installed_or_cached()
        if not rhi_tag:
            rhi_tag = "已就绪" if rhi_found else "未下载"
        rhi_str = f"已就绪 ({os.path.basename(rhi_path)})" if rhi_found else "未下载"
        size_mb = self.updater.get_cache_size_bytes() / (1024 * 1024)

        self.lbl_cache_summary.setText(f"本地缓存: Standalone [{dash_tag}] | ReShade [{mavis_tag}] | OptiScaler [{opti_tag}] | dlssg_sm86 [{sm86_tag}] | RHI [{rhi_tag}] (占用: {size_mb:.2f} MB)")
        self.lbl_side_ver.setText(f"当前版本: {dash_tag}")

        cache_dir_display = str(self.updater.cache_dir)
        self.lbl_cache_detailed.setText(
            f"缓存存储路径: {cache_dir_display}\n"
            f"缓存占用空间: {size_mb:.2f} MB （安全存放于系统 AppData，不在软件根目录）\n\n"
            f"• 模式 A · dashdogy/MFG-Unlocker (Standalone): {dash_tag}\n"
            f"• 模式 B · optiscaler/OptiScaler (XeSS 2.0 / FSR 3.1): {opti_tag}\n"
            f"• 模式 C · dlssg_for_sm86 原生插帧 (RTX 20/30 首选): {sm86_tag}\n"
            f"• 模式 D · RenoDX MFGUnlock 插件: {mavis_tag}\n"
            f"• RankFTW/RHI 模组工具: {rhi_tag} ({rhi_str})"
        )
        self._refresh_component_version_rows()

    def on_open_cache_dir_click(self):
        cache_dir = str(self.updater.cache_dir)
        if os.path.exists(cache_dir):
            try:
                os.startfile(cache_dir)
            except Exception as e:
                ModernDialog.error(self, "打开文件夹失败", str(e), self.is_dark_mode)
        else:
            ModernDialog.warning(self, "提示", "缓存目录尚不存在！", self.is_dark_mode)

    def on_clear_cache_click(self):
        size_mb = self.updater.get_cache_size_bytes() / (1024 * 1024)
        confirm = ModernDialog.confirm(
            self,
            "清空/删除缓存确认",
            f"确定要彻底删除本地下载的全部组件缓存吗？\n\n"
            f"• 缓存目录: {self.updater.cache_dir}\n"
            f"• 将释放空间: 约 {size_mb:.2f} MB\n\n"
            f"清空后软件将恢复初始无缓存状态。后续修补前可随时点击【检查并同步最新版本】重新下载。",
            self.is_dark_mode
        )
        if not confirm:
            return

        ok, msg, freed = self.updater.clear_cache()
        if ok:
            ModernDialog.success(self, "清空缓存成功", msg, self.is_dark_mode)
            self._load_cache_status()
            self._refresh_rhi_display()
        else:
            ModernDialog.error(self, "清空缓存失败", msg, self.is_dark_mode)

    def _refresh_rhi_display(self):
        found, path = self.rhi.is_installed_or_cached()
        is_manual = self.rhi.is_manual_path()
        if hasattr(self, "btn_reset_rhi"):
            self.btn_reset_rhi.setEnabled(is_manual)

        if found:
            if hasattr(self, "line_rhi_path"):
                self.line_rhi_path.setText(path)

            if is_manual:
                self.lbl_rhi_status.setText(f"● 已配置手动指定 RHI 路径: {path}")
                self.lbl_rhi_status.setStyleSheet("font-size: 13px; font-weight: bold; color: #2F8F5B;")
            else:
                is_setup = "setup" in os.path.basename(path).lower()
                tag_name = "安装包" if is_setup else "已安装主程序"
                self.lbl_rhi_status.setText(f"● 系统自动检测就绪 ({tag_name}): {path}")
                self.lbl_rhi_status.setStyleSheet("font-size: 13px; font-weight: bold; color: #16a34a;")

            self.btn_launch_rhi.setEnabled(True)
            self.btn_download_rhi.setText("重新下载 / 更新安装包")
        else:
            if hasattr(self, "line_rhi_path"):
                self.line_rhi_path.setText("")
            self.lbl_rhi_status.setText("● 未检测到 RHI (可点击上方手动指定路径，或点击下方自动下载)")
            self.lbl_rhi_status.setStyleSheet("font-size: 13px; font-weight: bold; color: #d97706;")
            self.btn_launch_rhi.setEnabled(False)
            self.btn_download_rhi.setText("下载最新 RHI 安装包 (带 Addon 支持)")

        if hasattr(self, "lbl_rhi_eco_status"):
            if not self.selected_game:
                self.lbl_rhi_eco_status.setText("请在主界面或游戏库中选择一款目标游戏，以查看其 ReShade 框架与 Addon 模组状态。")
            else:
                g = self.selected_game
                target_dir = g.target_dir
                dxgi_p = os.path.join(target_dir, "dxgi.dll") if target_dir else ""
                has_dxgi = os.path.exists(dxgi_p)
                is_reshade = self.patcher._is_reshade_addon_dll(dxgi_p) if has_dxgi else False

                addons_found = []
                if target_dir and os.path.exists(target_dir):
                    try:
                        for f in os.listdir(target_dir):
                            lf = f.lower()
                            if lf.endswith(".addon64") or lf.endswith(".addon"):
                                addons_found.append(f)
                    except Exception:
                        pass

                if is_reshade:
                    reshade_stat_str = "<span style='color: #16a34a; font-weight: bold;'>已安装 (ReShade64 with Full Add-on Support)</span>"
                elif has_dxgi:
                    reshade_stat_str = "<span style='color: #d97706; font-weight: bold;'>已存在 dxgi.dll (非官方 Addon 版或被占用)</span>"
                else:
                    reshade_stat_str = "<span style='color: #9CA3AF;'>未安装 (可在本工具箱启用【模式 B】自动注入，或通过 RHI 部署)</span>"

                if addons_found:
                    formatted_addons = []
                    for a in addons_found:
                        if a.lower() == "renodx-mfgunlock.addon64":
                            formatted_addons.append(f"<span style='color: #7e22ce; font-weight: bold;'>{a} (多帧生成核心插件)</span>")
                        elif "hdr" in a.lower() or "renodx" in a.lower():
                            formatted_addons.append(f"<span style='color: #2F8F5B; font-weight: bold;'>{a} (HDR 画面模组)</span>")
                        else:
                            formatted_addons.append(f"<span>{a}</span>")
                    addons_str = ", ".join(formatted_addons)
                else:
                    addons_str = "<span style='color: #9CA3AF;'>未检测到任何 .addon64 模组</span>"

                coexist_tip = (
                    "<b>智能模组共存保护机制：</b><br>"
                    "• 本工具箱与 RHI 模组生态完全兼容无冲突。<br>"
                    "• 启用【模式 B】时，会自动同时注入 ReShade 6.8 框架与插帧插件。<br>"
                    "• 卸载【模式 B】时，若检测到您还安装了其他 Addon（如 HDR 模组），将<b>严格保留 ReShade 框架</b>，绝不破坏您的其他模组！"
                )

                self.lbl_rhi_eco_status.setText(
                    f"<b>目标游戏：</b> <b>{g.name}</b> ({g.source})<br>"
                    f"<b>程序目录：</b> <code>{target_dir}</code><br>"
                    f"<b>ReShade 框架：</b> {reshade_stat_str}<br>"
                    f"<b>已安装插件 ({len(addons_found)} 个)：</b> {addons_str}<br><br>"
                    f"{coexist_tip}"
                )

    def on_browse_rhi_click(self):
        """Allow user to manually locate and select RHI.exe or RHI-Setup.exe."""
        from PySide6.QtWidgets import QFileDialog
        curr_path = self.line_rhi_path.text() if hasattr(self, "line_rhi_path") else ""
        initial_dir = os.path.dirname(curr_path) if curr_path and os.path.exists(curr_path) else r"C:\Program Files"
        if not os.path.exists(initial_dir):
            initial_dir = ""

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "手动选择 RHI 可执行程序",
            initial_dir,
            "RHI 可执行文件 (*.exe);;所有文件 (*.*)"
        )
        if file_path and os.path.exists(file_path):
            self.rhi.set_manual_path(file_path)
            self._refresh_rhi_display()
            ModernDialog.success(
                self,
                "指定成功",
                f"已成功将 RHI 目标程序手动指定为:\n{file_path}\n\n该配置已保存至本地配置，后续启动将优先使用此路径。",
                self.is_dark_mode
            )

    def on_reset_rhi_click(self):
        """Reset manual override back to automatic system detection."""
        self.rhi.clear_manual_path()
        self._refresh_rhi_display()
        ModernDialog.info(
            self,
            "重置成功",
            "已清除手动指定的 RHI 路径，已恢复为 Windows 系统与注册表自动侦测模式。",
            self.is_dark_mode
        )

    def on_download_rhi_click(self):
        mirror_prefix = self.get_effective_mirror_prefix()
        cur_mirror_name = self.combo_mirror.currentText()
        self.lbl_status.setText("● 正在下载 RHI-Setup.exe...")

        token = DownloadCancelToken()
        self._active_cancel_token = token
        progress_dlg = ModernProgressDialog(
            self,
            title="下载 RHI 运行时工具包",
            description="正在连接 GitHub 与云端镜像节点...",
            is_dark=self.is_dark_mode,
            cancelable=True,
            defer_close_on_cancel=True,
        )
        progress_dlg.cancel_requested.connect(token.cancel)
        progress_dlg.set_indeterminate("正在解析 RHI 最新版本资产...", f"当前节点: {cur_mirror_name}")
        self._active_progress_dlg = progress_dlg
        tracker = DownloadSpeedTracker()

        def dl_progress(downloaded, total):
            spd = tracker.update(downloaded, total)
            if spd is None:
                return
            pct, detail = format_download_progress(downloaded, total, spd)
            self.signals.progress_updated.emit(pct if total > 0 else 50, "正在下载 RHI-Setup.exe...", detail)

        def dl_thread():
            ok, msg = call_with_optional_cancel(
                self.rhi.download_rhi,
                mirror_prefix, progress_cb=dl_progress, cancel_check=token,
            )
            self.signals.rhi_finished.emit(ok, msg)

        threading.Thread(target=dl_thread, daemon=True).start()
        progress_dlg.show()

    def _on_rhi_finished(self, ok: bool, msg: str):
        self._active_cancel_token = None
        self._refresh_rhi_display()
        self.lbl_status.setText("● 就绪")
        cancelled = (msg == CANCELLED_ERROR_MSG)
        if self._active_progress_dlg:
            self._active_progress_dlg.finish(
                ok,
                "已取消下载" if cancelled else ("RHI 工具包下载成功！" if ok else "RHI 下载遇到问题"),
                msg,
                auto_close_delay_ms=0
            )
            self._active_progress_dlg = None
        else:
            if cancelled:
                ModernDialog.info(self, "已取消下载", msg, self.is_dark_mode)
            elif ok:
                ModernDialog.success(self, "RHI 下载成功", msg, self.is_dark_mode)
            else:
                ModernDialog.error(self, "RHI 下载失败", msg, self.is_dark_mode)

    def on_launch_rhi_click(self):
        ok, msg = self.rhi.launch_rhi()
        if ok:
            ModernDialog.info(self, "启动 RHI", msg, self.is_dark_mode)
        else:
            ModernDialog.error(self, "启动失败", msg, self.is_dark_mode)

    def _load_cached_games_instant(self):
        """Cache-First Instant Startup: Restore games and last selected game from local cache in 0ms."""
        try:
            cached_games, last_exe = GameCacheManager.get_cached_games()
            if cached_games:
                self.games = cached_games
                self.combo_games.blockSignals(True)
                self.combo_games.clear()
                target_idx = 0
                for idx, g in enumerate(self.games):
                    prefix = "" if g.qualification == QualificationStatus.QUALIFIED else (
                        "" if g.qualification == QualificationStatus.MISSING_DLSSG else ""
                    )
                    patch_tag = self._format_patch_dropdown_tag(g)
                    self.combo_games.addItem(f"{prefix}{g.name} ({g.source}){patch_tag}", g)
                    if last_exe and g.exe_path.lower() == last_exe.lower():
                        target_idx = idx

                self.combo_games.blockSignals(False)
                if self.games:
                    self.combo_games.setCurrentIndex(target_idx)
                    self._on_game_dropdown_changed(target_idx)

                self._populate_library_table()
                self._update_backup_page_dropdown()
                self.lbl_status.setText(f"● 缓存就绪: 已秒开载入 {len(self.games)} 款游戏历史 (正在后台静默检查更新...)")
            else:
                self.combo_games.blockSignals(True)
                self.combo_games.clear()
                self.combo_games.addItem("正在扫描本地游戏库...", None)
                self.combo_games.blockSignals(False)
                if hasattr(self, "lbl_game_path"):
                    self.lbl_game_path.setText("正在检索系统游戏库...")
                if hasattr(self, "lbl_info_arch"):
                    self.lbl_info_arch.setText("检测中...")
                if hasattr(self, "lbl_info_patch"):
                    self.lbl_info_patch.setText("检测中...")
        except Exception:
            pass

    def trigger_background_scan(self):
        if hasattr(self, "btn_rescan_header"):
            self.btn_rescan_header.setText("正在刷新...")
            self.btn_rescan_header.setEnabled(False)
        self.lbl_status.setText("● 正在检索系统游戏库 (Steam, Epic, GOG, WeGame 及本地游戏)...")

        def scan_thread():
            games = self.scanner.scan_all_libraries()
            # The window may already be closed; emitting into a dead widget crashes.
            if getattr(self, "_scan_cancelled", False):
                return
            self.signals.scan_finished.emit(games)
        self._scan_cancelled = False
        threading.Thread(target=scan_thread, daemon=True).start()

    def _on_scan_finished(self, games: List[GameInfo]):
        if hasattr(self, "btn_rescan_header"):
            self.btn_rescan_header.setText("刷新库")
            self.btn_rescan_header.setEnabled(True)

        # 1. Retrieve custom games from cache
        cache = GameCacheManager.load_cache()
        custom_games_raw = cache.get("custom_added_games", [])
        custom_games = []
        seen_paths = set()
        for item in custom_games_raw:
            try:
                cg = GameInfo.from_dict(item)
                norm = cg.exe_path.lower()
                if norm not in seen_paths:
                    seen_paths.add(norm)
                    custom_games.append(cg)
            except Exception:
                pass

        # Also preserve any custom games in self.games not yet persisted
        for g in self.games:
            if g.source in ["手动自定义", "Custom"] and g.exe_path.lower() not in seen_paths:
                seen_paths.add(g.exe_path.lower())
                custom_games.append(g)

        # Refresh volatile fields of custom entries from the freshly scanned copy.
        # Without this a custom game kept its old "已修补-optiscaler" flag forever.
        scanned_by_exe = {sg.exe_path.lower(): sg for sg in games if sg.exe_path}
        for cg in custom_games:
            sg = scanned_by_exe.get(cg.exe_path.lower())
            if not sg:
                continue
            cg.qualification = sg.qualification
            cg.streamline_ver = sg.streamline_ver
            cg.dlssg_ver = sg.dlssg_ver
            cg.has_reshade = sg.has_reshade
            cg.is_patched = sg.is_patched
            cg.patched_backend = sg.patched_backend
            cg.installed_version = sg.installed_version

        # 2. Merge custom games and scanned games
        merged_games: List[GameInfo] = list(custom_games)
        for sg in games:
            norm = sg.exe_path.lower()
            if norm not in seen_paths:
                seen_paths.add(norm)
                merged_games.append(sg)

        # 3. Save merged list to persistent cache
        curr_exe = self.selected_game.exe_path if self.selected_game else None
        if not curr_exe and merged_games:
            curr_exe = merged_games[0].exe_path

        GameCacheManager.apply_metadata(merged_games, cache)
        GameCacheManager.save_cache(
            last_selected_exe=curr_exe,
            custom_games=custom_games,
            scanned_games=games
        )

        self.games = merged_games

        # 4. Update dropdown preserving current selected game
        self.combo_games.blockSignals(True)
        self.combo_games.clear()
        target_idx = 0
        qualified_count = 0

        for idx, g in enumerate(self.games):
            prefix = "" if g.qualification == QualificationStatus.QUALIFIED else (
                "" if g.qualification == QualificationStatus.MISSING_DLSSG else ""
            )
            patch_tag = self._format_patch_dropdown_tag(g)
            self.combo_games.addItem(f"{prefix}{g.name} ({g.source}){patch_tag}", g)
            if curr_exe and g.exe_path.lower() == curr_exe.lower():
                target_idx = idx
            if g.qualification == QualificationStatus.QUALIFIED:
                qualified_count += 1

        self.combo_games.blockSignals(False)
        self.lbl_status.setText(f"● 扫描完成: 发现 {len(self.games)} 款游戏 ({qualified_count} 款支持 DLSS-G)")

        if self.games:
            self.combo_games.setCurrentIndex(target_idx)
            self._on_game_dropdown_changed(target_idx)

        self._populate_library_table()
        self._update_backup_page_dropdown()

    def _create_cell_badge(self, text: str, bg_light: str, text_light: str, border_light: str,
                           bg_dark: str, text_dark: str, border_dark: str) -> QWidget:
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        c_layout = QHBoxLayout(container)
        c_layout.setContentsMargins(4, 2, 4, 2)
        c_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        bg = bg_dark if self.is_dark_mode else bg_light
        tc = text_dark if self.is_dark_mode else text_light
        bc = border_dark if self.is_dark_mode else border_light

        lbl = QLabel(text)
        lbl.setStyleSheet(f"""
            background-color: {bg};
            color: {tc};
            border: 1px solid {bc};
            border-radius: 6px;
            padding: 3px 8px;
            font-size: 11px;
            font-weight: 700;
        """)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c_layout.addWidget(lbl)
        return container

    def _populate_library_table(self):
        """Sync the DLSS Swapper style poster/list library view and Dashboard cover thumbnail."""
        if hasattr(self, "game_library_widget"):
            sel_exe = self.selected_game.exe_path if self.selected_game else None
            self.game_library_widget.set_games(self.games, sel_exe)
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)

    def _on_library_game_selected(self, game: GameInfo):
        """Synchronize selection state without opening modal (used programmatically & by modal)."""
        if not game:
            return
        for i in range(self.combo_games.count()):
            item = self.combo_games.itemData(i)
            if item and getattr(item, "exe_path", "").lower() == game.exe_path.lower():
                if self.combo_games.currentIndex() != i:
                    self.combo_games.setCurrentIndex(i)
                break

    def _on_library_game_clicked(self, game: GameInfo):
        """Clicking a poster card selects the game and opens the DLSS Swapper Image-2 injection modal."""
        self._on_library_game_selected(game)
        self.open_game_detail_dialog(game)

    def open_game_detail_dialog(self, game: Optional[GameInfo] = None):
        """Open Image 2 style Game Detail & Dual Injection (MFG + DLSS 5) dialog."""
        target = game or self.selected_game
        if not target:
            return
        self._on_library_game_selected(target)

        def _open_preset(_g, initial_mode=None):
            self.on_open_preset_config_dialog(initial_mode=initial_mode)

        def _open_rhi(_g):
            self.switch_page(3)

        dlg = GameDetailInjectDialog(
            game=target,
            is_dark=self.is_dark_mode,
            focus_section="mfg",
            on_open_mfg_preset=_open_preset,
            on_open_rhi=_open_rhi,
            parent=self,
        )
        dlg.game_changed.connect(self._on_detail_dialog_game_changed)
        dlg.exec()

    def _on_detail_dialog_game_changed(self, game: GameInfo):
        """Sync MFG dropdown, Dashboard info, and poster wall dual badges after modal injection/restore."""
        GameCacheManager.reconcile_patch_state(self.games)
        for i in range(self.combo_games.count()):
            item = self.combo_games.itemData(i)
            if item and getattr(item, "exe_path", "").lower() == game.exe_path.lower():
                prefix = "" if item.qualification == QualificationStatus.QUALIFIED else (
                    "" if item.qualification == QualificationStatus.MISSING_DLSSG else ""
                )
                patch_tag = self._format_patch_dropdown_tag(item)
                self.combo_games.setItemText(i, f"{prefix}{item.name} ({item.source}){patch_tag}")
                if self.combo_games.currentIndex() == i:
                    self._on_game_dropdown_changed(i)
                break
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.refresh_statuses()
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)
        self._update_backup_page_dropdown()

    def _on_library_game_activated(self, game: GameInfo):
        """Double-clicking selects the game and switches to classic Dashboard if needed."""
        self._on_library_game_selected(game)
        self.switch_page(0)

    def _on_library_metadata_changed(self):
        """Refresh Dashboard cover/dropdown when user edits favorites, custom covers, or removes a custom game."""
        cached_games, _ = GameCacheManager.get_cached_games()
        if cached_games is not None and len(cached_games) != len(self.games):
            self._load_cached_games_instant()
            return
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(self.selected_game)

    def _format_game_arch_text(self, game: GameInfo) -> str:
        """Format architecture and detected engine/frameworks for display."""
        parts = ["DirectX 12 (64-bit)"]
        if game.qualification == QualificationStatus.QUALIFIED:
            fw = []
            if game.streamline_ver:
                fw.append(f"Streamline {game.streamline_ver}")
            else:
                fw.append("Streamline 框架")
            if game.dlssg_ver:
                fw.append(f"DLSS-G {game.dlssg_ver}")
            else:
                fw.append("DLSS-G 动态库")
            parts.append(f"原生支持 DLSS-G ({' + '.join(fw)})")
        elif game.qualification == QualificationStatus.MISSING_DLSSG:
            parts.append("含 Streamline 框架 (缺少 nvngx_dlssg.dll)")
        else:
            parts.append("通用架构 (未检测到 Streamline 框架)")

        if game.has_reshade:
            parts.append("已载入 ReShade")

        return " | ".join(parts)

    @staticmethod
    def _format_backend_short_name(backend: Optional[str]) -> str:
        """Map internal backend identifier to unified short display label (模式A/B/C/D)."""
        b_lower = str(backend or "").lower()
        if "dashdogy" in b_lower or "standalone" in b_lower:
            return "模式A"
        if "optiscaler" in b_lower or "fsr" in b_lower:
            return "模式B"
        if "dlssg" in b_lower or "sm86" in b_lower:
            return "模式C"
        if "mavis" in b_lower or "reshade" in b_lower or "adaunlock" in b_lower:
            return "模式D"
        return str(backend) if backend else "未知模式"

    def _format_patch_dropdown_tag(self, game: GameInfo) -> str:
        """Format consistent dropdown badge tag for all patched modes (A/B/C/D)."""
        if not game or not game.is_patched:
            return ""
        return f" [已修补-{self._format_backend_short_name(game.patched_backend)}]"

    def _format_game_patch_status(self, game: GameInfo) -> Tuple[str, str]:
        """Format patch status text and color."""
        if game.is_patched:
            backend_str = str(game.patched_backend or "")
            b_lower = backend_str.lower()
            ver = f" (版本: {game.installed_version})" if game.installed_version else ""
            if "dlssg" in b_lower or "sm86" in b_lower:
                mode_name = "模式 C: dlssg_for_sm86 原生插帧"
            elif "optiscaler" in b_lower or "fsr" in b_lower:
                mode_name = "模式 B: OptiScaler / FSR 3.1"
            elif "standalone" in b_lower or "dashdogy" in b_lower:
                mode_name = "模式 A: dashdogy 原生多帧解锁器"
            elif "mavis" in b_lower or "reshade" in b_lower or "adaunlock" in b_lower:
                mode_name = "模式 D: MFGAdaUnlock-RenoDX (ReShade 插件)"
            else:
                mode_name = backend_str or "自定义补丁"
            color = "#16a34a" if not self.is_dark_mode else "#4ade80"
            return f"已激活 {mode_name} (已注入){ver}", color
        else:
            color = "#64748b" if not self.is_dark_mode else "#94a3b8"
            return "官方原版 (未安装补丁)", color
    def _on_open_selected_game_dir(self):
        """Open selected game directory in Windows Explorer."""
        if not hasattr(self, "selected_game") or not self.selected_game:
            ModernDialog.warning(self, "提示", "请先在下拉列表中选择一款游戏！", self.is_dark_mode)
            return
        td = self.selected_game.target_dir or os.path.dirname(self.selected_game.exe_path)
        if td and os.path.exists(td):
            try:
                os.startfile(td)
            except Exception as e:
                ModernDialog.warning(self, "打开失败", f"无法打开游戏目录: {td}\n错误: {e}", self.is_dark_mode)
        else:
            ModernDialog.warning(self, "目录不存在", f"目标游戏所在路径不存在或已被移动:\n{td}", self.is_dark_mode)

    def _on_game_dropdown_changed(self, index: int):
        if index < 0 or index >= self.combo_games.count():
            return
        game: GameInfo = self.combo_games.itemData(index)
        if not game:
            return

        self.selected_game = game
        if hasattr(self, "selected_game_poster"):
            self.selected_game_poster.set_game(game)
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.set_selected_game(game.exe_path)
        if hasattr(self, "lbl_game_path"):
            self.lbl_game_path.setText(game.exe_path)
        if hasattr(self, "lbl_info_arch"):
            self.lbl_info_arch.setText(self._format_game_arch_text(game))
        if hasattr(self, "lbl_info_patch"):
            patch_text, patch_color = self._format_game_patch_status(game)
            self.lbl_info_patch.setText(patch_text)
            self.lbl_info_patch.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {patch_color};")

        # Persist selection immediately to cache
        GameCacheManager.save_last_selected(game.exe_path)

        self._on_backend_dropdown_changed(self.combo_backend.currentIndex())

        sl_str = game.streamline_ver or "未检测到"
        dlssg_str = game.dlssg_ver or "未检测到"
        self.lbl_streamline_stat.setText(f"Streamline: {sl_str} | nvngx_dlssg: {dlssg_str}")

        if game.is_running:
            self.lbl_lock_stat.setText("运行状态: 游戏正在运行中！请先关闭后再执行修补")
            self.lbl_lock_stat.setStyleSheet("font-size: 11px; color: #dc2626; font-weight: bold;")
        else:
            self.lbl_lock_stat.setText("运行状态: 未运行 (可安全执行修补与还原)")
            self.lbl_lock_stat.setStyleSheet("font-size: 11px; color: #16a34a;")

        # 注意：renodx-mfgunlock.addon64 现在是「模式 D」的正式组件，
        # 不能再在选中游戏时当作遗留文件删除，否则模式 D 注入后会被立即移除。

        if game.is_patched:
            b_str = str(game.patched_backend).lower()
            if "optiscaler" in b_str:
                self.lbl_status.setText("● 状态: 就绪 | 补丁状态: 【已修补】后端: 模式 B (OptiScaler 跨卡转译)")
                self.top_alert.setText(f"● 游戏 '{game.name}' 已激活模式 B 跨卡帧生成 (OptiScaler 全显卡架构)")
                idx_b = self.combo_backend.findData(BackendType.OPTISCALER_FSR)
                if idx_b >= 0:
                    self.combo_backend.setCurrentIndex(idx_b)
            elif "dashdogy" in b_str or "standalone" in b_str:
                self.lbl_status.setText("● 状态: 就绪 | 补丁状态: 【已修补】后端: 模式 A (dashdogy 原生通用解锁)")
                self.top_alert.setText(f"● 游戏 '{game.name}' 已激活模式 A 原生多帧解锁 (Universal RTX 全系)")
                idx_a = self.combo_backend.findData(BackendType.STANDALONE)
                if idx_a >= 0:
                    self.combo_backend.setCurrentIndex(idx_a)
            elif "dlssg_sm86" in b_str or "sm86" in b_str:
                self.lbl_status.setText("● 状态: 就绪 | 补丁状态: 【已修补】后端: 模式 C (dlssg_for_sm86 原生多帧)")
                self.top_alert.setText(f"● 游戏 '{game.name}' 已激活模式 C 原生多帧生成 (RTX 20/30 深度适配)")
                idx_c = self.combo_backend.findData(BackendType.DLSSG_SM86)
                if idx_c >= 0:
                    self.combo_backend.setCurrentIndex(idx_c)
            elif "mavismmg" in b_str or "reshade" in b_str or "adaunlock" in b_str:
                self.lbl_status.setText("● 状态: 就绪 | 补丁状态: 【已修补】后端: 模式 D (MFGAdaUnlock-RenoDX / ReShade 插件)")
                self.top_alert.setText(f"● 游戏 '{game.name}' 已激活模式 D ReShade 多帧插件 (3x/4x/6x · 可与 DLSS 5 共存)")
                idx_d = self.combo_backend.findData(BackendType.RESHADE_ADDON)
                if idx_d >= 0:
                    self.combo_backend.setCurrentIndex(idx_d)
            else:
                game.is_patched = False
                game.patched_backend = None
                self.lbl_status.setText("● 状态: 就绪 | 补丁状态: 未修补 (已自动清除旧版遗留模式)")
                self.top_alert.setText(f"● 目标: {game.name} | 环境已就绪，推荐应用模式 C (dlssg_for_sm86 原生多帧)")
        else:
            self.lbl_status.setText("● 状态: 就绪 | 补丁状态: 未修补")
            gpu_name = get_system_gpu_name()
            if is_rtx_20_or_30_series(gpu_name):
                idx_c = self.combo_backend.findData(BackendType.DLSSG_SM86)
                if idx_c >= 0:
                    self.combo_backend.setCurrentIndex(idx_c)
                self.top_alert.setText(f"● 目标: {game.name} | 环境已就绪，推荐应用模式 C (dlssg_for_sm86 原生插帧)")
            else:
                self.top_alert.setText(f"● 目标: {game.name} | 环境已就绪，可随时应用修补")

        # Update bi-directional file watcher to target this game and perform initial reverse sync
        self._update_ini_watcher_target()
        self._check_and_sync_from_game_ini(silent=True)
        self._refresh_rhi_display()
        self._update_preset_summary()

    def _update_backup_page_dropdown(self):
        """Update the dropdown and manifest preview in the Backup/Restore page."""
        self.combo_backup_game.blockSignals(True)
        self.combo_backup_game.clear()

        selected_idx = 0
        for i, g in enumerate(self.games):
            status_text = self._format_patch_dropdown_tag(g) if g.is_patched else " [未修补]"
            self.combo_backup_game.addItem(f"{g.name}{status_text}", g)
            if self.selected_game and g.exe_path == self.selected_game.exe_path:
                selected_idx = i

        self.combo_backup_game.blockSignals(False)
        if self.games:
            self.combo_backup_game.setCurrentIndex(selected_idx)
            self._on_backup_game_changed(selected_idx)

    def _on_backup_game_changed(self, index: int):
        if index < 0 or index >= self.combo_backup_game.count():
            return
        g: GameInfo = self.combo_backup_game.itemData(index)
        if not g:
            return

        self.selected_game = g
        # Synchronize dashboard combo
        self.combo_games.setCurrentIndex(index)

        # Read manifest if exists
        manifest_path = os.path.join(g.target_dir, ".mfg_patch_manifest.json")
        has_manifest = os.path.exists(manifest_path)

        manifest_info = ""
        if has_manifest:
            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    m = json.load(f)
                created = ", ".join(m.get("created_files", [])) or "无"
                backups = ", ".join([f"{b.get('original')}->{b.get('backup')}" for b in m.get("renamed_backups", [])]) or "无"
                manifest_info = f"\n• 注入文件: {created}\n• 备份重命名: {backups}\n• 修补时间: {m.get('patch_timestamp', '-')}"
            except Exception:
                manifest_info = "\n• 清单已存在"

        short_b = self._format_backend_short_name(g.patched_backend)
        status_str = f"【已修补】后端: {short_b} ({g.patched_backend} · 版本: {g.installed_version or '最新'})" if g.is_patched else "【官方纯净原版】未安装补丁"
        self.lbl_backup_detail.setText(
            f"目标游戏: {g.name} ({g.source})\n"
            f"主程序: {g.exe_path}\n"
            f"补丁状态: {status_str}"
            f"{manifest_info}"
        )

        if g.is_patched:
            self.lbl_manifest_summary.setText(f"清单状态: 已记录修补快照 ({g.patched_backend})，可随时一键安全无损撤销。")
            self.btn_execute_restore.setText(f"立即还原 【{g.name}】 到官方纯净原版")
            self.btn_execute_restore.setEnabled(True)
        else:
            self.lbl_manifest_summary.setText("清单状态: 当前游戏未安装补丁，处于官方原始纯净状态。")
            self.btn_execute_restore.setText(f"当前游戏已是官方纯净原版 (无需还原)")
            self.btn_execute_restore.setEnabled(False)

    def on_open_add_game_dialog(self, initial_path: Optional[str] = None):
        """Open unified WinUI 3 AddGameDialog (drag folder / pick root folder auto-find exe / process / exe)."""
        from common.add_game_dialog import AddGameDialog
        dlg = AddGameDialog(is_dark=self.is_dark_mode, initial_path=initial_path, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_exe_path:
            self._process_manual_selection(
                dlg.selected_exe_path,
                is_file=True,
                custom_name=dlg.selected_game_name or None,
            )

    def on_add_from_process(self):
        """从运行中的进程里选择游戏并加入游戏库。"""
        dlg = RunningProcessPickerDialog(self, is_dark=self.is_dark_mode)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            path = dlg.selected_path()
            if path and os.path.exists(path):
                self._process_manual_selection(path, is_file=True)

    def on_pick_exe_manually(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择游戏主可执行程序", "C:\\", "可执行文件 (*.exe)"
        )
        if not file_path:
            return
        self._process_manual_selection(file_path, is_file=True)

    def on_pick_dir_manually(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择游戏安装根目录（自动查找主程序 .exe）", "C:\\")
        if not dir_path:
            return
        self._process_manual_selection(dir_path, is_file=False)

    def _process_manual_selection(self, path: str, is_file: bool, custom_name: Optional[str] = None):
        if is_file:
            info = self.scanner.get_game_info_from_exe(path)
        else:
            # Smart recursive root-folder EXE auto-discovery (UE Shipping / Unity / DLSS / x64)
            from common.add_game_dialog import find_game_exe_candidates
            cands = find_game_exe_candidates(path)
            if cands:
                info = self.scanner.get_game_info_from_exe(cands[0]["exe_path"])
                if info:
                    info.name = custom_name or os.path.basename(path) or info.name
            else:
                target_dir = path
                game_name = custom_name or os.path.basename(path)
                info = self.scanner.analyze_game_directory(game_name, "手动自定义", target_dir)
        if not info:
            ModernDialog.warning(self, "检测提示", "所选路径中未发现有效游戏主程序！", self.is_dark_mode)
            return
        if custom_name:
            info.name = custom_name

        # Persist custom game into local cache so it survives rescans & restarts
        GameCacheManager.add_custom_game(info)

        self.games.insert(0, info)
        self.combo_games.insertItem(0, f"{info.name} (手动自定义)", info)
        self.combo_games.setCurrentIndex(0)
        self._populate_library_table()
        self._update_backup_page_dropdown()
        if hasattr(self, "game_library_widget"):
            self.game_library_widget.set_games(self.games, info.exe_path)
        ModernDialog.success(self, "添加成功", f"已成功载入游戏: {info.name}\n主程序: {info.exe_path}", self.is_dark_mode)

    def _on_progress_updated(self, val: int, text: str, detail: str):
        if self._active_progress_dlg:
            self._active_progress_dlg.set_progress(val, text, detail)

    def on_sync_updates_click(self):
        mirror_prefix = self.get_effective_mirror_prefix()
        cur_mirror_name = self.combo_mirror.currentText()
        self.lbl_status.setText("● 正在云端同步最新组件版本...")

        token = DownloadCancelToken()
        self._active_cancel_token = token
        progress_dlg = ModernProgressDialog(
            self,
            title="检查与下载云端组件更新",
            description="正在连接云端发布源与镜像...",
            is_dark=self.is_dark_mode,
            cancelable=True,
            defer_close_on_cancel=True,
        )
        progress_dlg.cancel_requested.connect(token.cancel)
        progress_dlg.set_indeterminate("正在向云端检查最新组件发布...", f"当前节点: {cur_mirror_name}")
        self._active_progress_dlg = progress_dlg

        def update_thread():
            results = []
            mfg_row = self._component_ui_rows.get(BackendType.RESHADE_ADDON.value, {})
            mfg_ch_combo = mfg_row.get("combo_ch")
            mfg_channel = mfg_ch_combo.currentData() if mfg_ch_combo else "zexpro_chs"
            backends = [
                (BackendType.STANDALONE, "模式 A (dashdogy 原生通用解锁)", 0, 20),
                (BackendType.OPTISCALER_FSR, "模式 B (OptiScaler 跨架构转译)", 20, 40),
                (BackendType.DLSSG_SM86, "模式 C (dlssg_for_sm86 原生插帧)", 40, 60),
                (BackendType.RESHADE_ADDON, "模式 D (RenoDX MFGUnlock 插件)", 60, 80),
                (BackendType.RHI, "ReShade HDR (RHI 模组生态)", 80, 100)
            ]
            opti_channel = self.combo_opti_channel.currentData() if hasattr(self, "combo_opti_channel") else "nightly"
            reg = self.updater.load_registry()
            for b, name, base_pct, end_pct in backends:
                if token.is_cancelled:
                    results.append(f"{b.value}: 已取消")
                    break
                self.signals.progress_updated.emit(
                    base_pct,
                    f"正在检查 {name} 最新版本...",
                    "查询云端 Release 资产"
                )
                channel_arg = opti_channel if b == BackendType.OPTISCALER_FSR else (mfg_channel if b == BackendType.RESHADE_ADDON else None)
                ok, rel, err = self.updater.fetch_latest_release_info(b, mirror_prefix, channel=channel_arg)
                if token.is_cancelled:
                    results.append(f"{b.value}: 已取消")
                    break
                if ok:
                    tag = rel.get("tag_name", "最新版")
                    cur_tag = reg.get(b.value, {}).get("latest_tag")
                    cached_versions = reg.get(b.value, {}).get("cached_versions", {})
                    if cur_tag == tag and tag in cached_versions:
                        results.append(f"{b.value}: {tag} -> 已是最新 (本地已缓存)")
                        self.signals.progress_updated.emit(end_pct, f"{name} 已是最新 ({tag})", "跳过重复下载")
                        continue

                    tracker = DownloadSpeedTracker()

                    def item_dl_progress(downloaded, total, b_pct=base_pct, e_pct=end_pct, b_name=name, _t=tag, _trk=tracker):
                        spd = _trk.update(downloaded, total)
                        if spd is None:
                            return
                        frac = min(1.0, downloaded / total) if total > 0 else 0.5
                        pct = int(b_pct + frac * (e_pct - b_pct))
                        _, detail = format_download_progress(downloaded, total, spd)
                        self.signals.progress_updated.emit(pct, f"正在下载 {b_name} ({_t})...", detail)

                    d_ok, d_msg = call_with_optional_cancel(
                        self.updater.download_and_cache,
                        b, rel, mirror_prefix, progress_cb=item_dl_progress, cancel_check=token,
                    )
                    if token.is_cancelled or d_msg == CANCELLED_ERROR_MSG:
                        results.append(f"{b.value}: {tag} -> 用户已取消下载")
                        break
                    results.append(f"{b.value}: {tag} -> {'缓存成功' if d_ok else d_msg}")
                    self.signals.progress_updated.emit(end_pct, f"已完成 {name} 同步", tag)
                else:
                    results.append(f"{b.value}: 检查失败 ({err})")
                    self.signals.progress_updated.emit(end_pct, f"{name} 检查未通过: {err}", "保持现有本地组件")

            if token.is_cancelled:
                self.signals.progress_updated.emit(0, "已取消云端组件更新", "已完成部分保留，临时文件已清理")
            else:
                self.signals.progress_updated.emit(100, "组件同步流程已全部执行完成！", "正在刷新本地组件状态")
            self.signals.update_finished.emit(results)

        threading.Thread(target=update_thread, daemon=True).start()
        progress_dlg.show()

    def _on_update_finished(self, results: List[str]):
        was_cancelled = bool(self._active_cancel_token and self._active_cancel_token.is_cancelled)
        self._active_cancel_token = None
        self._load_cache_status()
        self._refresh_rhi_display()
        self.lbl_status.setText("● 已取消组件同步。" if was_cancelled else "● 组件同步完成。")
        if self._active_progress_dlg:
            self._active_progress_dlg.finish(
                not was_cancelled,
                "已取消云端组件更新" if was_cancelled else "云端组件同步完成！",
                f"已取消同步（{len(results)} 项记录）" if was_cancelled else f"已检查并同步 {len(results)} 个核心组件",
                auto_close_delay_ms=0
            )
            self._active_progress_dlg = None
        ModernDialog.info(self, "云端组件同步结果", "\n".join(results), self.is_dark_mode)

    def _component_channel_arg(self, backend_key: str) -> Optional[str]:
        row = self._component_ui_rows.get(backend_key)
        if not row:
            return None
        combo_ch = row.get("combo_ch")
        if combo_ch is not None:
            return combo_ch.currentData()
        if backend_key == BackendType.OPTISCALER_FSR.value and hasattr(self, "combo_opti_channel"):
            return self.combo_opti_channel.currentData()
        return None

    def _refresh_component_version_rows(self):
        """Populate local + cached remote versions in each component row's combo box."""
        for b_key, row in self._component_ui_rows.items():
            combo_ver: QComboBox = row["combo_ver"]
            b_enum: BackendType = row["backend"]
            local_data = self.updater.get_cached_versions(b_enum)
            active_tag = local_data.get("active_tag")
            local_items = local_data.get("versions", [])
            local_tags = {it["tag"] for it in local_items}
            remote_items = self._remote_releases_cache.get(b_key, [])

            prev_data = combo_ver.currentData()
            combo_ver.blockSignals(True)
            combo_ver.clear()

            for it in local_items:
                tag = it["tag"]
                mark = " [当前激活]" if it.get("is_active") else ""
                combo_ver.addItem(f"[本地] {tag}{mark}", {"kind": "local", "tag": tag})

            for rel in remote_items:
                tag = rel.get("tag_name", "")
                if not tag or tag in local_tags:
                    continue
                sz_mb = rel.get("primary_asset_size", 0) / (1024 * 1024)
                sz_str = f" ({sz_mb:.1f} MB)" if sz_mb > 0 else ""
                combo_ver.addItem(f"[云端·可下载] {tag}{sz_str}", {"kind": "remote", "tag": tag, "release": rel})

            if combo_ver.count() == 0:
                combo_ver.addItem("暂无本地缓存（点击检查/下载）", None)

            # Restore selection or select active_tag
            target_idx = 0
            if prev_data and isinstance(prev_data, dict):
                for idx in range(combo_ver.count()):
                    d = combo_ver.itemData(idx)
                    if isinstance(d, dict) and d.get("tag") == prev_data.get("tag"):
                        target_idx = idx
                        break
            elif active_tag:
                for idx in range(combo_ver.count()):
                    d = combo_ver.itemData(idx)
                    if isinstance(d, dict) and d.get("tag") == active_tag:
                        target_idx = idx
                        break
            combo_ver.setCurrentIndex(target_idx)
            combo_ver.blockSignals(False)

    def check_all_components_silent(self):
        self.check_all_components_online(silent=True)

    def check_all_components_online(self, silent: bool = False):
        if hasattr(self, "lbl_comp_check_summary"):
            self.lbl_comp_check_summary.setText("正在查询云端发布源（支持 API + 网页镜像自动回退）...")
        for b_key in self._component_ui_rows:
            self._check_single_component(b_key, silent=silent)

    def _check_single_component(self, backend_key: str, silent: bool = False):
        row = self._component_ui_rows.get(backend_key)
        if not row:
            return
        row["badge"].setText("检查中…")
        row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #0284c7;")
        row["btn_chk"].setEnabled(False)
        mirror_prefix = self.get_effective_mirror_prefix()
        channel = self._component_channel_arg(backend_key)
        b_enum = row["backend"]

        def _worker():
            ok, rels, err = self.updater.fetch_available_releases(
                b_enum, mirror_prefix=mirror_prefix, channel=channel, max_results=12
            )
            self.signals.component_catalog_ready.emit(backend_key, ok, rels, err if not silent else (err or ""))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_component_catalog_ready(self, backend_key: str, ok: bool, releases: list, err: str):
        row = self._component_ui_rows.get(backend_key)
        if not row:
            return
        row["btn_chk"].setEnabled(True)
        if ok and releases:
            self._remote_releases_cache[backend_key] = releases
            newest = releases[0]
            if newest.get("is_newer"):
                row["badge"].setText(f"发现新版本: {newest.get('tag_name')}")
                row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #d97706;")
            else:
                row["badge"].setText("已是最新")
                row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #059669;")
        else:
            row["badge"].setText("检查失败")
            row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #9CA3AF;")
            row["badge"].setToolTip("请检查网络连接或切换加速节点后重试")
        self._refresh_component_version_rows()
        if hasattr(self, "lbl_comp_check_summary"):
            has_update = any(
                (self._remote_releases_cache.get(k) or [{}])[0].get("is_newer")
                for k in self._component_ui_rows
                if self._remote_releases_cache.get(k)
            )
            self.lbl_comp_check_summary.setText(
                "检测到有可更新组件！在对应组件下拉中选择版本后点击【应用/下载】即可升级。"
                if has_update else
                "各组件云端检查完成：下拉菜单可切换本地历史版本或下载云端指定版本。"
            )

    def _apply_or_download_component_version(self, backend_key: str):
        row = self._component_ui_rows.get(backend_key)
        if not row:
            return
        b_enum: BackendType = row["backend"]
        data = row["combo_ver"].currentData()
        if not isinstance(data, dict):
            self._check_single_component(backend_key, silent=False)
            return

        if data.get("kind") == "local":
            ok, msg = self.updater.set_active_version(b_enum, data["tag"])
            self._load_cache_status()
            if ok:
                ModernDialog.success(self, "版本切换成功", msg, self.is_dark_mode)
            else:
                ModernDialog.warning(self, "版本切换失败", msg, self.is_dark_mode)
            return

        rel = data.get("release") or {}
        tag = rel.get("tag_name", "")
        mirror_prefix = self.get_effective_mirror_prefix()
        row["btn_apply"].setEnabled(False)
        row["badge"].setText(f"下载 {tag}...")
        row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #0284c7;")

        token = DownloadCancelToken()
        self._active_cancel_token = token
        progress_dlg = ModernProgressDialog(
            self,
            title=f"下载组件 · {backend_key}",
            description=f"正在下载 {backend_key} ({tag})...",
            is_dark=self.is_dark_mode,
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
                if spd is None:
                    return
                pct, detail = format_download_progress(dl, total, spd)
                self.signals.progress_updated.emit(pct if total > 0 else 50, f"正在下载 {backend_key} ({tag})...", detail)
                self.signals.status_updated.emit(f"● 正在下载 {backend_key} ({tag}): {detail}")

            ok, msg = call_with_optional_cancel(
                self.updater.download_and_cache,
                b_enum, rel, mirror_prefix=mirror_prefix, progress_cb=_prog, cancel_check=token,
            )
            self.signals.single_component_done.emit(backend_key, ok, msg)

        threading.Thread(target=_dl_worker, daemon=True).start()
        progress_dlg.show()

    def _on_single_component_done(self, backend_key: str, ok: bool, msg: str):
        self._active_cancel_token = None
        cancelled = (msg == CANCELLED_ERROR_MSG)
        row = self._component_ui_rows.get(backend_key)
        if row:
            row["btn_apply"].setEnabled(True)
            if cancelled:
                row["badge"].setText("已取消")
                row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #64748b;")
            elif ok:
                row["badge"].setText("已下载并激活")
                row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #059669;")
            else:
                row["badge"].setText("下载失败")
                row["badge"].setStyleSheet("font-size: 11px; font-weight: 700; color: #dc2626;")
        self._load_cache_status()
        self._refresh_rhi_display()
        if self._active_progress_dlg:
            self._active_progress_dlg.finish(
                ok,
                "已取消下载" if cancelled else ("组件下载并激活成功！" if ok else "组件下载失败"),
                msg,
                auto_close_delay_ms=0,
            )
            self._active_progress_dlg = None
        if cancelled:
            self.lbl_status.setText(f"● 已取消下载 {backend_key}。")
        elif ok:
            self.lbl_status.setText(f"● {backend_key} 更新并激活成功。")
            ModernDialog.success(self, "组件下载并激活成功", msg, self.is_dark_mode)
        else:
            ModernDialog.error(self, "组件下载失败", msg, self.is_dark_mode)

    def _import_local_component_action(self, backend_key: str):
        row = self._component_ui_rows.get(backend_key)
        if not row:
            return
        b_enum: BackendType = row["backend"]
        filter_str = "DLL/Addon 文件 (*.dll *.addon64)"
        file_path, _ = QFileDialog.getOpenFileName(self, f"选择本地组件文件 ({row['title']})", "", filter_str)
        if not file_path:
            return
        ok, msg = self.updater.import_local_component(b_enum, file_path)
        self._load_cache_status()
        if ok:
            ModernDialog.success(self, "本地组件导入成功", msg, self.is_dark_mode)
        else:
            ModernDialog.warning(self, "本地组件导入失败", msg, self.is_dark_mode)

    def on_patch_click(self):
        if not self.selected_game:
            ModernDialog.warning(self, "提示", "请先选择需要修补的游戏！", self.is_dark_mode)
            return

        # 反作弊游戏警告（默认取消，可强制继续）
        try:
            from common.anti_cheat import detect_anti_cheat, anti_cheat_warning_text
            _ac_hit = detect_anti_cheat(
                self.selected_game.name,
                self.selected_game.exe_path,
                self.selected_game.target_dir,
            )
            if _ac_hit and not ModernDialog.confirm(
                self, "反作弊游戏警告",
                anti_cheat_warning_text(_ac_hit),
                self.is_dark_mode,
                ok_text="强制继续", cancel_text="取消",
            ):
                self.lbl_status.setText(f"已取消：{self.selected_game.name} 带反作弊，未注入")
                return
        except Exception:
            pass

        backend = self.combo_backend.currentData()
        backend_str = backend.value if hasattr(backend, "value") else str(backend)
        backend_name_map = {
            "dashdogy": "dashdogy 原生多帧解锁器 (模式 A)",
            "optiscaler": "OptiScaler / FSR 3.1 跨卡转译 (模式 B)",
            "dlssg_sm86": "dlssg_for_sm86 原生插帧 (模式 C · RTX 20/30 首选)",
            "mavismmg": "MFGAdaUnlock-RenoDX (模式 D · ReShade/RHI 插件)",
            "smart_auto": "智能推荐自适应模式"
        }
        friendly_backend = backend_name_map.get(backend_str, backend_str)

        self.lbl_status.setText(f"● 正在修补游戏 '{self.selected_game.name}'...")

        progress_dlg = ModernProgressDialog(
            self,
            title="应用多帧生成补丁设置",
            description=f"正在为 '{self.selected_game.name}' 部署补丁...",
            is_dark=self.is_dark_mode
        )
        progress_dlg.show()
        self._active_progress_dlg = progress_dlg

        try:
            progress_dlg.set_progress(20, "正在检验游戏可执行文件与架构...", f"目录: {self.selected_game.target_dir}")
            QApplication.processEvents()

            progress_dlg.set_progress(50, f"正在准备 {friendly_backend} 核心生成组件...", "读取本地缓存与最新预设")
            QApplication.processEvents()

            progress_dlg.set_progress(80, "正在注入补丁文件并写入版本清单...", "执行文件部署与安全备份")
            QApplication.processEvents()

            gpu_name = get_system_gpu_name()
            is_rtx20_30 = is_rtx_20_or_30_series(gpu_name)
            ok, msg = self.patcher.patch_game(self.selected_game, backend)

            if ok:
                # The requested backend can be SMART_AUTO; the manifest holds what was
                # actually deployed. Always show/persist the real backend.
                actual_backend = backend_str
                try:
                    with open(os.path.join(self.selected_game.target_dir, ".mfg_patch_manifest.json"), "r", encoding="utf-8") as f:
                        actual_backend = json.load(f).get("active_backend") or backend_str
                except Exception:
                    pass

                if is_rtx20_30:
                    if actual_backend in [BackendType.DLSSG_SM86.value, "dlssg_sm86"]:
                        msg += (
                            "\n\n【RTX 20/30 系列专属模式 C 原生插帧已就绪】\n"
                            "• 已部署专为 Turing/Ampere 定制的高性能 SM75/SM86 插帧内核；\n"
                            "• 采用独立代理 (version.dll) 极简三件套注入，与 DLSS 5 (dxgi.dll) 零冲突完美共存；\n"
                            "• 默认目标帧率上限 3X (生成 2 帧)，硬件优化等级 2，FG Lite (Model C) 极速低延迟！"
                        )
                    else:
                        msg += (
                            "\n\n【RTX 20/30 系列专属优化已就绪】\n"
                            "• 已自动配置 Ampere/Turing 架构流控补偿 (Rtx30FlipMetering)；\n"
                            "• 严格遵循标准 Proxy DLL 注入规范，不修改游戏原版文件；\n"
                            "• 本配置与 DLSS 5 (dxgi.dll) 完美双轨共存，互不干扰！"
                        )
                progress_dlg.finish(True, "补丁应用成功！", msg, auto_close_delay_ms=0)
                if is_rtx20_30 and (actual_backend in [BackendType.DLSSG_SM86.value, "dlssg_sm86"]):
                    try:
                        ModernDialog.info(
                            self,
                            "RTX 20/30 系列模式 C 注入就绪",
                            f"检测到当前运行在 NVIDIA RTX 20/30 系列显卡 ({gpu_name})：\n\n"
                            "1. 已默认选用【模式 C · dlssg_for_sm86 原生插帧】方案；\n"
                            "2. 注入三件套：独立代理 (version.dll)、dlssg_sm86.ini 与专属内核目录；\n"
                            "3. 默认 3X 三倍帧率 (生成 2 帧)，FG Lite Model C 优化，与 DLSS 5 (dxgi.dll) 完美共存！",
                            self.is_dark_mode
                        )
                    except Exception:
                        pass
                elif is_rtx20_30 and (backend == BackendType.STANDALONE or backend_str == "dashdogy"):
                    try:
                        ModernDialog.info(
                            self,
                            "RTX 20/30 系列专属优化提示",
                            f"检测到当前运行在 NVIDIA RTX 20/30 系列显卡 ({gpu_name})：\n\n"
                            "1. 已为您自动应用 Ampere/Turing 架构流控补偿与显卡伪装配置；\n"
                            "2. 遵循官方标准单代理 DLL 规范注入，原版文件零篡改，并与 DLSS 5 (dxgi.dll) 完美共存！\n"
                            "3. 进入游戏后若遇到原生开关未开启，可在游戏内按 Backspace 键调节，或随时在工具箱中一键切换为【模式 C · dlssg_for_sm86 原生插帧】运行。",
                            self.is_dark_mode
                        )
                    except Exception:
                        pass
                self.selected_game.is_patched = True
                self.selected_game.patched_backend = actual_backend
                GameCacheManager.update_patch_state(
                    self.selected_game.exe_path, True, actual_backend, self.selected_game.installed_version
                )
                curr_idx = self.combo_games.currentIndex()
                if 0 <= curr_idx < self.combo_games.count():
                    prefix = "" if self.selected_game.qualification == QualificationStatus.QUALIFIED else ""
                    self.combo_games.setItemText(curr_idx, f"{prefix}{self.selected_game.name} ({self.selected_game.source}){self._format_patch_dropdown_tag(self.selected_game)}")
                self._on_game_dropdown_changed(curr_idx)
                self._populate_library_table()
                self._update_backup_page_dropdown()

                # Mode B automatically injects ReShade64.dll as dxgi.dll, no manual RHI step needed!
                if actual_backend in ["mavismmg", BackendType.RESHADE_ADDON.value]:
                    self.selected_game.has_reshade = True
            else:
                progress_dlg.finish(False, "补丁应用失败", msg, auto_close_delay_ms=0)
        except Exception as e:
            progress_dlg.finish(False, "补丁应用遇到异常", f"执行异常: {e}", auto_close_delay_ms=0)
        finally:
            self._active_progress_dlg = None

    def _prompt_reshade_install_after_patch(self):
        """Deprecated: ReShade framework is now automatically deployed by the patcher."""
        pass

    def on_restore_click(self):
        if not self.selected_game:
            ModernDialog.warning(self, "提示", "请先选择需要还原的游戏！", self.is_dark_mode)
            return

        td_path = Path(self.selected_game.target_dir)
        from core.state_cleaner import is_dlss5_present
        has_dlss5 = is_dlss5_present(td_path)

        clean_all = True
        if has_dlss5:
            res = ModernDialog.choice3(
                self,
                "多插件共存还原选择",
                f"检测到游戏【{self.selected_game.name}】同时注入了 DLSS 5 神经重构插件。\n\n"
                "请选择还原方案：\n"
                "• 彻底清除全部：清除所有注入 DLL、多帧生成、DLSS 5 插件及残留日志，恢复 100% 官方纯净状态。\n"
                "• 仅还原多帧生成：移除多帧生成补丁，保留 DLSS 5 插件与 ReShade 底座。",
                btn1_text="彻底清除全部 (推荐)",
                btn2_text="仅还原多帧生成",
                btn3_text="取消",
                is_dark=self.is_dark_mode
            )
            if res == 0:
                return
            clean_all = (res == 1)
        else:
            confirm = ModernDialog.confirm(
                self, "一键还原确认",
                f"确定要彻底还原游戏 '{self.selected_game.name}' 吗？\n将彻底清除所有注入的 DLL、配置文件、缓存及残留，恢复 100% 官方纯净状态。",
                self.is_dark_mode
            )
            if not confirm:
                return
            clean_all = True

        self.lbl_status.setText(f"● 正在还原游戏 '{self.selected_game.name}'...")

        progress_dlg = ModernProgressDialog(
            self,
            title="还原游戏原始配置",
            description=f"正在还原 '{self.selected_game.name}'...",
            is_dark=self.is_dark_mode
        )
        progress_dlg.show()
        self._active_progress_dlg = progress_dlg

        try:
            # Release any file handles held by the QFileSystemWatcher before rollback
            if hasattr(self, "_ini_watcher"):
                watched_f = self._ini_watcher.files()
                if watched_f:
                    self._ini_watcher.removePaths(watched_f)
                watched_d = self._ini_watcher.directories()
                if watched_d:
                    self._ini_watcher.removePaths(watched_d)

            progress_dlg.set_progress(30, "正在扫描已注入补丁与配置文件...", "定位 DLL 注入与 Addon 挂载")
            QApplication.processEvents()

            progress_dlg.set_progress(70, "正在清理注入文件并还原原版备份...", "恢复原始系统依赖与清单")
            QApplication.processEvents()

            ok, msg = self.rollback.rollback(self.selected_game.target_dir, self.selected_game.exe_name, clean_all=clean_all)
            if not ok and "未找到修补清单" in msg:
                # Already clean (manifest removed manually / by a previous restore): clear state.
                ok = True
                msg = "目标目录已无修补清单，补丁状态已重置为【未修补】。"

            if ok:
                progress_dlg.finish(True, "还原完成！", msg, auto_close_delay_ms=0)
                self.selected_game.is_patched = False
                self.selected_game.patched_backend = None
                self.selected_game.installed_version = None
                GameCacheManager.update_patch_state(self.selected_game.exe_path, False)
                curr_idx = self.combo_games.currentIndex()
                if 0 <= curr_idx < self.combo_games.count():
                    prefix = "" if self.selected_game.qualification == QualificationStatus.QUALIFIED else ""
                    self.combo_games.setItemText(curr_idx, f"{prefix}{self.selected_game.name} ({self.selected_game.source})")
                self._on_game_dropdown_changed(curr_idx)
                self._populate_library_table()
                self._update_backup_page_dropdown()
            else:
                progress_dlg.finish(False, "还原失败", msg, auto_close_delay_ms=0)
        except Exception as e:
            progress_dlg.finish(False, "还原遇到异常", f"执行异常: {e}", auto_close_delay_ms=0)
        finally:
            self._active_progress_dlg = None
            if hasattr(self, "_update_ini_watcher_target"):
                self._update_ini_watcher_target()

    def _on_status_updated(self, text: str):
        self.lbl_status.setText(f"● {text}")

    # -------------------------------------------------------------
    # Native Windows WM_NCHITTEST & Edge Drag Resizing (拖动放大缩小)
    # -------------------------------------------------------------
    def nativeEvent(self, eventType, message):
        return super().nativeEvent(eventType, message)

    def center_on_screen(self):
        screen = self.screen() or QGuiApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            new_x = avail.left() + max(0, (avail.width() - self.width()) // 2)
            new_y = avail.top() + max(0, (avail.height() - self.height()) // 2)
            self.move(new_x, new_y)

    def moveEvent(self, event):
        super().moveEvent(event)

    def _get_resize_edge(self, pos: QPoint) -> int:
        b = self.BORDER_SIZE
        c = getattr(self, "CORNER_SIZE", 20)
        w = self.width()
        h = self.height()

        # 4 corners first with generous hit zone (20x20px)
        if pos.x() <= c and pos.y() <= c:
            return 1 | 4  # Top-Left
        if pos.x() >= w - c and pos.y() <= c:
            return 2 | 4  # Top-Right
        if pos.x() <= c and pos.y() >= h - c:
            return 1 | 8  # Bottom-Left
        if pos.x() >= w - c and pos.y() >= h - c:
            return 2 | 8  # Bottom-Right

        edge = 0
        if pos.x() <= b: edge |= 1       # Left
        if pos.x() >= w - b: edge |= 2   # Right
        if pos.y() <= b: edge |= 4       # Top
        if pos.y() >= h - b: edge |= 8   # Bottom
        return edge

    def _update_cursor_for_edge(self, edge: int):
        if edge in (1 | 4, 2 | 8):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edge in (2 | 4, 1 | 8):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif edge in (1, 2):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif edge in (4, 8):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, event: QtGui.QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if not self.isMaximized():
                edge = self._get_resize_edge(pos)
                if edge != 0:
                    self._resize_edge = edge
                    self._resize_start_pos = event.globalPosition().toPoint()
                    self._resize_start_geom = self.geometry()
                    event.accept()
                    return
            if pos.y() <= 46:
                child = self.childAt(pos)
                is_btn = False
                p = child
                while p and p is not self:
                    if isinstance(p, QPushButton):
                        is_btn = True
                        break
                    p = p.parent()
                if not is_btn:
                    self._is_dragging = True
                    self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent):
        pos = event.position().toPoint()
        if not self.isMaximized():
            if self._resize_edge != 0 and (event.buttons() & Qt.MouseButton.LeftButton):
                delta = event.globalPosition().toPoint() - self._resize_start_pos
                rect = self._resize_start_geom
                x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
                min_w = self.minimumWidth()
                min_h = self.minimumHeight()

                if self._resize_edge & 1: # Left
                    new_w = max(min_w, w - delta.x())
                    x = rect.right() - new_w + 1
                    w = new_w
                elif self._resize_edge & 2: # Right
                    w = max(min_w, w + delta.x())

                if self._resize_edge & 4: # Top
                    new_h = max(min_h, h - delta.y())
                    y = rect.bottom() - new_h + 1
                    h = new_h
                elif self._resize_edge & 8: # Bottom
                    h = max(min_h, h + delta.y())

                self.setGeometry(x, y, w, h)
                event.accept()
                return
            elif not (event.buttons() & Qt.MouseButton.LeftButton):
                edge = self._get_resize_edge(pos)
                self._update_cursor_for_edge(edge)

        if self._is_dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent):
        self._is_dragging = False
        self._resize_edge = 0
        self.unsetCursor()
        super().mouseReleaseEvent(event)

    def eventFilter(self, watched, event):
        if not self.isVisible() or self.isMinimized():
            return super().eventFilter(watched, event)

        et = event.type()
        if self._resize_edge != 0:
            if et == QEvent.Type.MouseMove:
                delta = event.globalPosition().toPoint() - self._resize_start_pos
                rect = self._resize_start_geom
                x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
                min_w = self.minimumWidth()
                min_h = self.minimumHeight()

                if self._resize_edge & 1: # Left
                    new_w = max(min_w, w - delta.x())
                    x = rect.right() - new_w + 1
                    w = new_w
                elif self._resize_edge & 2: # Right
                    w = max(min_w, w + delta.x())

                if self._resize_edge & 4: # Top
                    new_h = max(min_h, h - delta.y())
                    y = rect.bottom() - new_h + 1
                    h = new_h
                elif self._resize_edge & 8: # Bottom
                    h = max(min_h, h + delta.y())

                self.setGeometry(x, y, w, h)
                return True

            elif et == QEvent.Type.MouseButtonRelease:
                self._resize_edge = 0
                self.unsetCursor()
                self._edge_cursor_active = False
                return True

        if not self.isMaximized() and isinstance(watched, QWidget):
            try:
                if watched.window() is self:
                    if et == QEvent.Type.MouseMove:
                        local_pos = self.mapFromGlobal(event.globalPosition().toPoint())
                        edge = self._get_resize_edge(local_pos)
                        if edge != 0:
                            self._update_cursor_for_edge(edge)
                            self._edge_cursor_active = True
                        elif getattr(self, "_edge_cursor_active", False):
                            self.unsetCursor()
                            self._edge_cursor_active = False

                    elif et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                        local_pos = self.mapFromGlobal(event.globalPosition().toPoint())
                        edge = self._get_resize_edge(local_pos)
                        if edge != 0:
                            self._resize_edge = edge
                            self._resize_start_pos = event.globalPosition().toPoint()
                            self._resize_start_geom = self.geometry()
                            return True
            except Exception:
                pass

        return super().eventFilter(watched, event)

    def _get_mirror_short_name(self, mirror_id: str) -> str:
        for m in MIRROR_SOURCES:
            if m["id"] == mirror_id:
                name = m["name"]
                return re.sub(r'\s*\(.*?\)', '', name).strip()
        return mirror_id

    def start_mirror_speed_test(self):
        """Starts asynchronous concurrent testing of all candidate mirrors for component downloads."""
        if getattr(self, "speed_test_worker", None) and self.speed_test_worker.isRunning():
            return

        test_url = "https://github.com/RankFTW/RHI/releases/download/RHI-2.8.7/RHI-Setup.exe"

        if hasattr(self, "btn_speed_test"):
            self.btn_speed_test.setEnabled(False)
        if hasattr(self, "lbl_mirror_status"):
            self.lbl_mirror_status.setText("正在自动测试各镜像源延迟并优选最快可用节点...")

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
                clean_name = re.sub(r'\s*\(.*?\)', '', base_m["name"]).strip()
                if ok:
                    tag = "极速" if latency <= 600 else "良好" if latency <= 1500 else "较慢"
                    self.combo_mirror.setItemText(idx, f"{clean_name} ({latency}ms · {tag})")
                else:
                    self.combo_mirror.setItemText(idx, f"{clean_name} (连接超时/不可用)")

    def _on_speed_test_finished(self, results: dict, best_id: str):
        self.mirror_speed_results = results
        self.best_mirror_id = best_id
        if hasattr(self, "btn_speed_test"):
            self.btn_speed_test.setEnabled(True)

        best_info = results.get(best_id, {})
        best_lat = best_info.get("latency", 0)

        # Update auto option text
        if hasattr(self, "combo_mirror"):
            idx_auto = self.combo_mirror.findData("auto")
            if idx_auto >= 0:
                self.combo_mirror.setItemText(idx_auto, f"智能测速优选 (已优选: {self._get_mirror_short_name(best_id)} · {best_lat}ms)")

            cur_id = self.combo_mirror.currentData()
            msg = ""
            if cur_id == "auto":
                msg = f"测速完成！智能优选已锁定最快可用节点: [{self._get_mirror_short_name(best_id)}] (延迟 {best_lat}ms · 即开即下)"
            elif cur_id in results and results[cur_id].get("ok"):
                msg = f"当前手动指定节点 [{self._get_mirror_short_name(cur_id)}] 连接正常 (延迟 {results[cur_id]['latency']}ms)"
            else:
                msg = f"当前手动指定节点不可用！下载时将自动无缝故障转移至可用节点: [{self._get_mirror_short_name(best_id)}]"

            if hasattr(self, "lbl_mirror_status"):
                self.lbl_mirror_status.setText(msg)
            if hasattr(self, "lbl_page4_mirror_status"):
                self.lbl_page4_mirror_status.setText(msg)

    def _on_mirror_selection_changed(self):
        if not hasattr(self, "combo_mirror") or not hasattr(self, "lbl_mirror_status"):
            return
        cur_id = self.combo_mirror.currentData()
        msg = ""
        if cur_id == "auto":
            best_info = self.mirror_speed_results.get(self.best_mirror_id, {})
            lat = best_info.get("latency", 0)
            msg = f"智能测速优选已锁定最快可用节点: [{self._get_mirror_short_name(self.best_mirror_id)}] (延迟 {lat}ms · 即开即下)"
        elif cur_id in self.mirror_speed_results:
            info = self.mirror_speed_results[cur_id]
            if info.get("ok"):
                msg = f"当前手动指定节点 [{self._get_mirror_short_name(cur_id)}] 连接正常 (延迟 {info['latency']}ms)"
            else:
                msg = f"当前手动指定节点不可用或超时！下载时将自动无缝故障转移至备用可用节点"

        if hasattr(self, "lbl_mirror_status"):
            self.lbl_mirror_status.setText(msg)
        if hasattr(self, "lbl_page4_mirror_status"):
            self.lbl_page4_mirror_status.setText(msg)

    def get_effective_mirror_prefix(self) -> str:
        """Returns the mirror prefix for currently active mirror selection (auto or manual)."""
        cur_id = self.combo_mirror.currentData() if hasattr(self, "combo_mirror") else "auto"
        target_id = self.best_mirror_id if cur_id == "auto" else cur_id
        for m in MIRROR_SOURCES:
            if m["id"] == target_id:
                return m["prefix"]
        return ""

    def closeEvent(self, event):
        # Drop the result of an in-flight library scan so it cannot be emitted into
        # a window whose Qt objects are already being destroyed.
        self._scan_cancelled = True
        if getattr(self, "speed_test_worker", None) and self.speed_test_worker.isRunning():
            try:
                self.speed_test_worker.cancel()
                self.speed_test_worker.wait(100)
            except Exception:
                pass
        qApp = QApplication.instance()
        if qApp:
            try:
                qApp.removeEventFilter(self)
            except Exception:
                pass
        super().closeEvent(event)

    def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 46:
            child = self.childAt(event.position().toPoint())
            is_btn = False
            p = child
            while p and p is not self:
                if isinstance(p, QPushButton):
                    is_btn = True
                    break
                p = p.parent()
            if not is_btn:
                self._toggle_maximize()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)


# Backwards compatibility alias
MainWindow = ModernMFGGUI


def main():
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication(sys.argv)
    font = QtGui.QFont("Microsoft YaHei UI", 10)
    font.setStyleStrategy(QtGui.QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)

    from dm_ui_core import DMStandaloneWindow
    from qfluentwidgets import FluentIcon as FIF
    from apps.app2_mfg.fluent_page import MFGModulePage

    page = MFGModulePage()
    window = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - DLSS 多帧生成补丁",
        nav_icon=FIF.SPEED_HIGH,
        nav_text="DLSS 多帧生成",
    )
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()

