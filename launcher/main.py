# -*- coding: utf-8 -*-
"""
DM-Toolbox 主窗体 (Win11 原生 Fluent Design 单主窗体 + 左侧导航栏架构)
====================================================================
采用「窗口合一、代码分离」模式：
- 主窗体继承 qfluentwidgets.FluentWindow，原生接管 Win11 Mica 材质、圆角与 Snap Layouts。
- 左侧 NavigationInterface 统一导航 7 个功能页面 + 底部明暗快捷切换与数据设置页。
- 所有模块页面继承 dm_ui_core.DMModulePage，仅在首次切入时懒加载，保障应用秒开。
"""

from __future__ import annotations

import ctypes
import importlib
import os
import sys
from pathlib import Path
from typing import Dict, Optional, Tuple, Type

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QWidget

# Ensure repo root is importable
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import (
    FluentWindow,
    FluentIcon as FIF,
    NavigationItemPosition,
    SimpleCardWidget,
    BodyLabel,
    InfoBar,
    InfoBarPosition,
    PushButton,
    SystemTrayMenu,
    Action,
    isDarkTheme,
)

from dm_ui_core import (
    DMModulePage,
    apply_fluent_theme,
    DM_ACCENT_COLOR,
    DM_THEME_SIGNAL,
)
from common.config_manager import get_global_theme
from common.launcher_settings import get_launcher_settings
from common.app_updater import APP_UPDATE_SIGNAL
from common.win_drop_fix import ensure_uipi_file_drop, handle_wm_dropfiles
from common.wallpaper_manager import (
    GLOBAL_WALLPAPER_NOTIFIER,
    compose_wallpaper_pixmap,
    load_source_wallpaper_image,
    load_wallpaper_config,
    resolve_cached_image_path,
)
from common.version import APP_NAME, APP_VERSION
from common.single_instance import SingleInstanceGuard, signal_existing_instance
from launcher.pages.home_page import HomePage
from launcher.pages.settings_page import SettingsPage


def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


# Retained metadata for compatibility with legacy tests and tooling
APP_EXACT_TITLES = {
    "app1_hardware": "DM工具箱 - 硬件系统配置大师",
    "app2_mfg": "DM工具箱 - DLSS多帧生成补丁",
    "app3_autohdr": "DM工具箱 - Windows Auto HDR 管理器",
    "app4_dlss": "DM工具箱 - 全架构超分与插帧水印指示器 (DLSS / XeSS / FSR / MFG)",
    "app5_jxr": "JXR HDR 转换器 - 转 Ultra HDR / PNG",
    "app6_dlss5": "DM工具箱 - DLSS 5 插件一键注入",
    "app7_gputaskman": "DM工具箱 - GPU 任务管理器",
    "app8_gpupref": "DM工具箱 - 显卡显存分配助手",
}

ALLOWED_SUBPROCESS_EXECUTABLES = {"python.exe", "pythonw.exe", "dmbox.exe", "jxrconverter.exe"}


def launch_external_exe(app_id: str, extra_args: Optional[list] = None):
    """Launch an external standalone executable declared via `exe_rel` in APPS_METADATA."""
    import subprocess
    meta = next((m for m in APPS_METADATA if m["id"] == app_id), None)
    if not meta:
        return None
    exe_rel = meta.get("exe_rel")
    if not exe_rel:
        return None
    exe_path = ROOT_DIR / exe_rel
    work_dir = ROOT_DIR / meta.get("work_dir", ".")
    if not exe_path.exists():
        return None
    cmd = [str(exe_path)] + ([str(a) for a in extra_args] if extra_args else [])
    return subprocess.Popen(
        cmd,
        cwd=str(work_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

APPS_METADATA = [
    {
        "id": "app1_hardware",
        "page_id": "hardware_page",
        "name": "全硬件配置大师",
        "tag": "硬件修改 · 驱动模拟",
        "desc": "CPU / GPU / 显存 / 主板 / 内存 / 硬盘 自定义硬件，支持游戏客户端检测。",
        "icon": "app_icon.png",
        "script_rel": "apps/app1_hardware/app.py",
        "work_dir": "apps/app1_hardware",
        "require_admin": True,
    },
    {
        "id": "app2_mfg",
        "page_id": "mfg_page",
        "name": "DLSS多帧生成补丁",
        "tag": "通用补丁 · 帧率翻倍",
        "desc": "全游戏通用 DLSS-G / FSR3 / XeSS 多帧生成注入补丁，集成 ReShade HDR 安装器与热更新组件，支持一键无损还原。",
        "icon": "mfg_icon.png",
        "script_rel": "apps/app2_mfg/app.py",
        "work_dir": "apps/app2_mfg",
    },
    {
        "id": "app3_autohdr",
        "page_id": "autohdr_page",
        "name": "Windows Auto HDR 管理器",
        "tag": "画面增强 · 动态HDR",
        "desc": "智能检测已生效游戏，一键强制为任意 DirectX 11/12 游戏开启 Windows 10-bit / 8-bit Auto HDR 超高动态范围画面增强。",
        "icon": "autohdr_icon.png",
        "script_rel": "apps/app3_autohdr/app.py",
        "work_dir": "apps/app3_autohdr",
    },
    {
        "id": "app4_dlss",
        "page_id": "indicator_page",
        "name": "全架构超分与插帧指示器",
        "tag": "全架构超分 · 水印开关",
        "desc": "支持 NVIDIA DLSS、Intel XeSS 2.0、AMD FSR 3.1 跨卡超分与 2X~6X 多帧生成倍率实时屏幕 HUD 水印指示。",
        "icon": "dlss_icon.png",
        "script_rel": "apps/app4_dlss/app.py",
        "work_dir": "apps/app4_dlss",
        "require_admin": True,
    },
    {
        "id": "app5_jxr",
        "page_id": "jxr_page",
        "name": "JXR HDR 转换器",
        "tag": "HDR 截图 · Ultra HDR",
        "desc": "把 Windows HDR 截图 (JPEG XR / .jxr) 批量转换为 Ultra HDR JPEG 或 SDR PNG，支持三种 Tone Mapping、峰值亮度与 EXIF/XMP 元数据透传。",
        "icon": "jxr_icon.png",
        "exe_rel": "apps/app5_jxr/JxrConverter.exe",
        "work_dir": "apps/app5_jxr",
    },
    {
        "id": "app6_dlss5",
        "page_id": "dlss5_page",
        "name": "DLSS 5 插件一键注入",
        "tag": "DLSS 5 · 神经渲染",
        "desc": "搭载 RenoDX DLSS 5 v11.9 旗舰版与 NVIDIA 神经重构 (DLSS-NR) 运行库，共用二号软件游戏库与 RHI 底座，支持一键独立注入与无损还原。",
        "icon": "dlss5_icon.png",
        "script_rel": "apps/app6_dlss5/app.py",
        "work_dir": "apps/app6_dlss5",
    },
    {
        "id": "app7_gputaskman",
        "page_id": "gputaskman_page",
        "name": "GPU 任务管理器",
        "tag": "显存透视 · 进程与 AI 监控",
        "desc": "实时监控多显卡显存分布、引擎负载、温控功耗与进程级资源占用，深度拆解本地 LLM 模型权重与 KV 缓存，支持 JSONL 录制与前后对比。",
        "icon": "app_icon.png",
        "script_rel": "apps/app7_gputaskman/app.py",
        "work_dir": "apps/app7_gputaskman",
    },
    {
        "id": "app8_gpupref",
        "page_id": "gpupref_page",
        "name": "显卡显存分配助手",
        "tag": "双卡分流 · 释放独显显存",
        "desc": "基于 DXGI / WDDM 实时识别独显与核显进程占用，自动保护游戏与本地 AI 引擎，将浏览器、微信、IDE 及商店应用分流至核显，释放满血独显 VRAM。",
        "icon": "app_icon.png",
        "script_rel": "apps/app8_gpupref/app.py",
        "work_dir": "apps/app8_gpupref",
    },
]


class _DeferredModulePlaceholder(DMModulePage):
    """Lightweight placeholder used only if a module page class is not yet present."""

    def __init__(self, page_id: str, title: str, subtitle: str, parent=None):
        super().__init__(page_id=page_id, title=title, subtitle=subtitle, parent=parent)

    def init_ui(self) -> None:
        from PySide6.QtWidgets import QVBoxLayout
        card = SimpleCardWidget(self.view)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lbl = BodyLabel(f"模块「{self._page_title}」正在迁移至原生 Fluent 页面架构。", card)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        self.content_layout.addWidget(card)
        self.content_layout.addStretch(1)


class _LazyModuleProxyPage(DMModulePage):
    """
    Ultra-lightweight shell mounted in FluentWindow at startup.
    Only imports and constructs the real module page class on first entry (`ensure_initialized`),
    keeping cold-start latency minimal while guaranteeing unique objectName routing.
    """

    def __init__(
        self,
        page_id: str,
        title: str,
        subtitle: str,
        module_path: str,
        class_name: str,
        parent=None,
    ):
        super().__init__(page_id=page_id, title="", subtitle="", parent=parent)
        self._proxy_title = title
        self._proxy_subtitle = subtitle
        self._module_path = module_path
        self._class_name = class_name
        self._inner_page: Optional[DMModulePage] = None

        # Remove default outer padding & scrollbar so inner DMModulePage owns SmoothScrollArea cleanly
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)

    def _resolve_inner_class(self) -> Optional[Type[DMModulePage]]:
        try:
            mod = importlib.import_module(self._module_path)
            cls = getattr(mod, self._class_name, None)
            if isinstance(cls, type) and issubclass(cls, DMModulePage):
                return cls
        except Exception:
            pass
        return None

    @property
    def inner_page(self) -> Optional[DMModulePage]:
        return self._inner_page

    def init_ui(self) -> None:
        cls = self._resolve_inner_class()
        if cls is not None:
            inner = cls(parent=self)
            # Avoid duplicate objectName conflict with proxy shell
            inner.setObjectName(f"{self.page_id}_inner")
        else:
            inner = _DeferredModulePlaceholder(
                page_id=f"{self.page_id}_inner",
                title=self._proxy_title,
                subtitle=self._proxy_subtitle,
                parent=self,
            )
        inner.navigate_requested.connect(self.navigate_requested)
        self._inner_page = inner
        # Mount inner page directly into proxy scroll viewport without double scrolling
        self.setWidget(inner)
        self.view = inner

    def init_data(self) -> None:
        if self._inner_page is not None:
            self._inner_page.ensure_initialized()

    def on_page_entered(self) -> None:
        was_init = self.is_initialized
        super().on_page_entered()
        if was_init and self._inner_page is not None:
            self._inner_page.on_page_entered()

    def on_page_left(self) -> None:
        if self._inner_page is not None and self._inner_page.is_initialized:
            self._inner_page.on_page_left()

    def cleanup(self) -> None:
        if self._inner_page is not None:
            try:
                self._inner_page.cleanup()
            except Exception:
                pass
        super().cleanup()


# Navigation table: (page_id, nav_text, icon, module_path, class_name, subtitle)
MODULE_NAV_SPECS: Tuple[Tuple[str, str, object, str, str, str], ...] = (
    (
        "mfg_page",
        "DLSS 多帧生成",
        FIF.SPEED_HIGH,
        "apps.app2_mfg.fluent_page",
        "MFGModulePage",
        "三核心多帧生成架构 · 显卡自适应模型矩阵 · 双向实时同步",
    ),
    (
        "dlss5_page",
        "DLSS 5 神经重构",
        FIF.DEVELOPER_TOOLS,
        "apps.app6_dlss5.fluent_page",
        "DLSS5ModulePage",
        "双底座神经重构 · 离线挂钩控制台 · PE 依赖自愈",
    ),
    (
        "hardware_page",
        "全硬件配置大师",
        FIF.ROBOT,
        "apps.app1_hardware.fluent_page",
        "HardwareModulePage",
        "全层级硬件标识定制 · 分板块即时生效 · 一键无损还原",
    ),
    (
        "autohdr_page",
        "Auto HDR 管理器",
        FIF.BRIGHTNESS,
        "apps.app3_autohdr.fluent_page",
        "AutoHDRModulePage",
        "Windows 10-bit / 8-bit Auto HDR 游戏规则管理",
    ),
    (
        "indicator_page",
        "超分与插帧指示器",
        FIF.VIEW,
        "apps.app4_dlss.fluent_page",
        "IndicatorModulePage",
        "DLSS / XeSS / FSR / MFG 实时屏幕叠加水印与刷新率指南",
    ),
    (
        "jxr_page",
        "JXR HDR 转换器",
        FIF.PHOTO,
        "apps.app5_jxr.fluent_page",
        "JXRModulePage",
        "JXR→Ultra HDR 转换 · 内嵌 libultrahdr 1.5.1 + libjpeg-turbo 3.2.0 原生批量工作台",
    ),
    (
        "gputaskman_page",
        "GPU 任务管理器",
        FIF.PIE_SINGLE,
        "apps.app7_gputaskman.fluent_page",
        "GpuTaskManagerPage",
        "多显卡实时显存监控 · 进程引擎负载 · LLM 权重与 KV 缓存透视",
    ),
    (
        "gpupref_page",
        "显卡显存分配助手",
        FIF.IOT,
        "apps.app8_gpupref.fluent_page",
        "GpuPrefPage",
        "双显卡显存分流 · 实时诊断独显占用 · 释放满血独显给游戏与本地 AI",
    ),
)


class _NavUpdateDotBadge(QWidget):
    """High-DPI anti-aliased notification dot anchored to the sidebar settings gear icon."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ring = QColor(24, 26, 32, 230) if isDarkTheme() else QColor(248, 250, 252, 240)
        painter.setPen(QPen(ring, 1.2))
        painter.setBrush(QColor("#FF4D4F"))
        painter.drawEllipse(1, 1, 8, 8)


class DMToolboxWindow(FluentWindow):
    """Main single-window Fluent shell hosting all DM-Toolbox pages."""

    # Safe class-level defaults for Win32 resizeEvent/paintEvent triggered inside super().__init__()
    _mica_enabled_pref: bool = True
    _wallpaper_cfg: Dict[str, object] = {}
    _wallpaper_source_path: str = ""
    _wallpaper_source_image: Optional[QImage] = None
    _wallpaper_pixmap: Optional[QPixmap] = None
    _wallpaper_cache_key: Optional[tuple] = None
    _live_tint_override: Optional[float] = None
    _pending_update_tag: str = ""
    _settings_nav_badge: Optional[_NavUpdateDotBadge] = None
    _minimize_to_tray_enabled: bool = False
    _force_quit: bool = False
    _tray_icon: Optional[QSystemTrayIcon] = None
    _tray_menu: Optional[SystemTrayMenu] = None
    _tray_notified_once: bool = False

    def __init__(self):
        super().__init__()
        self.pages: Dict[str, DMModulePage] = {}
        self._current_page: Optional[DMModulePage] = None
        self.silent_updater = None
        self.preloaded_releases = []

        self._mica_enabled_pref: bool = True
        self._wallpaper_cfg: Dict[str, object] = {}
        self._wallpaper_source_path: str = ""
        self._wallpaper_source_image: Optional[QImage] = None
        self._wallpaper_pixmap: Optional[QPixmap] = None
        self._wallpaper_cache_key: Optional[tuple] = None
        self._live_tint_override: Optional[float] = None
        self._minimize_to_tray_enabled: bool = bool(
            get_launcher_settings().get("minimize_to_tray_on_close", False)
        )
        self._force_quit: bool = False
        self._tray_icon: Optional[QSystemTrayIcon] = None
        self._tray_menu: Optional[SystemTrayMenu] = None
        self._tray_notified_once: bool = False

        self._init_window()
        self._init_navigation()
        self._connect_signals()
        if self._minimize_to_tray_enabled:
            self.set_minimize_to_tray(True)
        self.reload_wallpaper(force_reload_image=True)

        # Enter home_page immediately so landing view is ready
        self.home_page.on_page_entered()
        self._current_page = self.home_page

        # Background silent update check (skipped in headless tests)
        if os.environ.get("DM_DISABLE_AUTO_UPDATE_CHECK") != "1":
            QTimer.singleShot(800, self.start_background_update_check)

    @property
    def is_dark_mode(self) -> bool:
        return isDarkTheme()

    @staticmethod
    def _resolve_main_icon() -> QIcon:
        for rel in ("common/assets/app_icon.ico", "common/assets/app_icon.png"):
            p = ROOT_DIR / rel
            if p.exists():
                ico = QIcon(str(p))
                if not ico.isNull():
                    return ico
        return QIcon()

    def _init_window(self) -> None:
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(1200, 760)
        self.setMinimumSize(980, 640)
        self.setMicaEffectEnabled(True)

        main_icon = self._resolve_main_icon()
        if not main_icon.isNull():
            self.setWindowIcon(main_icon)
            app = QApplication.instance()
            if app is not None and app.windowIcon().isNull():
                app.setWindowIcon(main_icon)

        apply_fluent_theme()

        # Center on primary screen
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = avail.x() + max(0, (avail.width() - self.width()) // 2)
            y = avail.y() + max(0, (avail.height() - self.height()) // 2)
            self.move(x, y)

    def _init_navigation(self) -> None:
        # 1. Home page (TOP)
        self.home_page = HomePage(self, open_update_callback=self.open_update_dialog)
        self._register_page(self.home_page, FIF.HOME, "概览主页", NavigationItemPosition.TOP)

        # 2. Six separated module pages (TOP, lazy-loaded)
        for page_id, nav_text, icon, mod_path, cls_name, subtitle in MODULE_NAV_SPECS:
            proxy = _LazyModuleProxyPage(
                page_id=page_id,
                title=nav_text,
                subtitle=subtitle,
                module_path=mod_path,
                class_name=cls_name,
                parent=self,
            )
            self._register_page(proxy, icon, nav_text, NavigationItemPosition.TOP)

        # 3. Bottom quick Dark/Light toggle button (does not occupy a route page)
        self.navigationInterface.addItem(
            routeKey="theme_toggle",
            icon=FIF.CONSTRACT,
            text="切换明暗主题",
            onClick=self.toggle_theme,
            selectable=False,
            position=NavigationItemPosition.BOTTOM,
        )

        # 4. Data & Settings page (BOTTOM)
        self.settings_page = SettingsPage(
            cleanup_pages_callback=self.cleanup_all_pages,
            parent=self,
        )
        self._register_page(self.settings_page, FIF.SETTING, "数据与设置", NavigationItemPosition.BOTTOM)

        # Comfortable expanded sidebar width
        self.navigationInterface.setExpandWidth(220)

        # Attach high-DPI notification dot onto the bottom Settings gear icon
        try:
            nav_item = self.navigationInterface.widget("settings_page")
            target = getattr(nav_item, "itemWidget", None) or nav_item
            if target is not None:
                self._settings_nav_badge = _NavUpdateDotBadge(target)
                self._settings_nav_badge.move(24, 6)
                self._settings_nav_badge.hide()
        except Exception:
            self._settings_nav_badge = None

    def _register_page(
        self,
        page: DMModulePage,
        icon,
        text: str,
        position: NavigationItemPosition,
    ) -> None:
        self.pages[page.page_id] = page
        page.navigate_requested.connect(self.navigate_to)
        self.addSubInterface(page, icon, text, position)

    def _connect_signals(self) -> None:
        self.stackedWidget.currentChanged.connect(self._on_stacked_changed)
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.connect(self._on_wallpaper_changed)
        DM_THEME_SIGNAL.theme_changed.connect(self._on_theme_changed_for_wallpaper)
        APP_UPDATE_SIGNAL.update_status_changed.connect(self.set_update_available_badge)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._on_app_about_to_quit)
            app.commitDataRequest.connect(self._on_commit_data_request)

    def set_mica_preference(self, enabled: bool) -> None:
        self._mica_enabled_pref = bool(enabled)
        if not (self._wallpaper_cfg.get("enabled", True) and self._wallpaper_pixmap is not None):
            try:
                self.setMicaEffectEnabled(self._mica_enabled_pref)
            except Exception:
                pass

    def _on_wallpaper_changed(self, _subapp_id: str = "") -> None:
        self._live_tint_override = None
        self.reload_wallpaper()

    def _on_theme_changed_for_wallpaper(self, _effective: str = "") -> None:
        self._live_tint_override = None
        self._rebuild_wallpaper_pixmap()
        self.update()

    def preview_wallpaper_tint(self, tint_alpha: float) -> None:
        """Instant live overlay opacity preview without writing JSON or decoding image."""
        self._live_tint_override = max(0.0, min(0.95, float(tint_alpha)))
        self._rebuild_wallpaper_pixmap()
        self.update()

    def reload_wallpaper(self, force_reload_image: bool = False) -> None:
        try:
            cfg = load_wallpaper_config("launcher")
        except Exception:
            cfg = {}
        self._wallpaper_cfg = cfg if isinstance(cfg, dict) else {}
        enabled = bool(self._wallpaper_cfg.get("enabled", True))
        resolved = resolve_cached_image_path(str(self._wallpaper_cfg.get("cached_image_path", ""))) if enabled else None

        if not enabled or resolved is None or not resolved.exists():
            self._wallpaper_pixmap = None
            self._wallpaper_cache_key = None
            try:
                self.setMicaEffectEnabled(self._mica_enabled_pref)
            except Exception:
                pass
            self.update()
            return

        resolved_str = str(resolved)
        if force_reload_image or resolved_str != self._wallpaper_source_path or self._wallpaper_source_image is None:
            self._wallpaper_source_image = load_source_wallpaper_image(resolved)
            self._wallpaper_source_path = resolved_str
            self._wallpaper_cache_key = None

        if self._wallpaper_source_image is None or self._wallpaper_source_image.isNull():
            self._wallpaper_pixmap = None
            self._wallpaper_cache_key = None
            self.update()
            return

        try:
            if self.isMicaEffectEnabled():
                self.setMicaEffectEnabled(False)
        except Exception:
            pass
        self._rebuild_wallpaper_pixmap()
        self.update()

    def _rebuild_wallpaper_pixmap(self) -> None:
        if not self._wallpaper_cfg.get("enabled", True) or self._wallpaper_source_image is None:
            self._wallpaper_pixmap = None
            self._wallpaper_cache_key = None
            return
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        try:
            dpr = float(self.devicePixelRatioF() or 1.0)
        except Exception:
            dpr = 1.0
        dark = isDarkTheme()
        tint_dark = float(
            self._live_tint_override
            if (dark and self._live_tint_override is not None)
            else self._wallpaper_cfg.get("tint_opacity_dark", 0.60)
        )
        tint_light = float(
            self._live_tint_override
            if ((not dark) and self._live_tint_override is not None)
            else self._wallpaper_cfg.get("tint_opacity_light", 0.55)
        )
        key = (
            self._wallpaper_source_path,
            w,
            h,
            round(dpr, 2),
            dark,
            round(tint_dark, 3),
            round(tint_light, 3),
        )
        if key == self._wallpaper_cache_key and self._wallpaper_pixmap is not None:
            return
        self._wallpaper_pixmap = compose_wallpaper_pixmap(
            self._wallpaper_source_image,
            w,
            h,
            is_dark=dark,
            tint_dark=tint_dark,
            tint_light=tint_light,
            dpr=dpr,
        )
        self._wallpaper_cache_key = key

    def showEvent(self, event):
        super().showEvent(event)
        ensure_uipi_file_drop(self)

    def nativeEvent(self, eventType, message):
        handled = handle_wm_dropfiles(self, eventType, message)
        if handled is not None:
            return handled
        return super().nativeEvent(eventType, message)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cfg = getattr(self, "_wallpaper_cfg", None) or {}
        if cfg.get("enabled", True) and getattr(self, "_wallpaper_source_image", None) is not None:
            self._rebuild_wallpaper_pixmap()

    def paintEvent(self, event):
        super().paintEvent(event)
        pix = getattr(self, "_wallpaper_pixmap", None)
        if pix is not None and not pix.isNull():
            painter = QPainter(self)
            painter.drawPixmap(0, 0, pix)

    def _on_stacked_changed(self, index: int) -> None:
        new_widget = self.stackedWidget.widget(index)
        if self._current_page is not None and self._current_page is not new_widget:
            try:
                if self._current_page.is_initialized:
                    self._current_page.on_page_left()
            except Exception:
                pass
        if isinstance(new_widget, DMModulePage):
            self._current_page = new_widget
            new_widget.on_page_entered()
        else:
            self._current_page = None
        ensure_uipi_file_drop(self)

    def navigate_to(self, page_id: str) -> bool:
        page = self.pages.get(page_id)
        if page is None:
            return False
        self.switchTo(page)
        return True

    def toggle_theme(self) -> None:
        next_mode = "light" if isDarkTheme() else "dark"
        apply_fluent_theme(next_mode, save=True)

    def cleanup_all_pages(self) -> None:
        """Release all timers, background threads, and QFileSystemWatchers across loaded pages."""
        for page in self.pages.values():
            if page.is_initialized:
                try:
                    page.cleanup()
                except Exception:
                    pass

    def open_update_dialog(self) -> None:
        try:
            from common.app_updater import show_update_dialog
            show_update_dialog(self, preloaded_releases=self.preloaded_releases or None)
        except Exception:
            self.navigate_to("settings_page")

    def start_background_update_check(self) -> None:
        try:
            from common.app_updater import SilentUpdateChecker
            if self.silent_updater is None:
                self.silent_updater = SilentUpdateChecker(self.on_update_found_silently, parent=self)
            self.silent_updater.start_check()
        except Exception:
            pass

    def set_update_available_badge(self, latest_tag: str = "", releases: Optional[list] = None) -> None:
        """Show/hide sidebar settings dot badge, HomePage banner & SettingsPage highlight."""
        tag = str(latest_tag or "").strip()
        self._pending_update_tag = tag
        if releases is not None:
            self.preloaded_releases = list(releases)
        if self._settings_nav_badge is not None:
            if tag:
                self._settings_nav_badge.show()
                self._settings_nav_badge.raise_()
            else:
                self._settings_nav_badge.hide()
        if hasattr(self, "home_page") and self.home_page is not None:
            self.home_page.set_update_available(tag, self.preloaded_releases)
        if hasattr(self, "settings_page") and self.settings_page is not None:
            self.settings_page.set_preloaded_releases(tag, self.preloaded_releases)

    def on_update_found_silently(self, latest_tag: str, releases: list) -> None:
        self.set_update_available_badge(latest_tag, releases)
        bar = InfoBar.info(
            title=f"发现新版本 {latest_tag}",
            content="点击右侧按钮立即更新，或在主页顶部查看版本说明。",
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=10000,
            parent=self,
        )
        try:
            btn_now = PushButton("立即更新", bar)
            btn_now.clicked.connect(bar.close)
            btn_now.clicked.connect(self.open_update_dialog)
            bar.addWidget(btn_now)
        except Exception:
            pass
        try:
            from common.app_updater import get_updater_config
            if get_updater_config().get("auto_popup_update", False):
                QTimer.singleShot(300, self.open_update_dialog)
        except Exception:
            pass

    def _ensure_tray_icon(self) -> Optional[QSystemTrayIcon]:
        if self._tray_icon is not None:
            return self._tray_icon
        tray = QSystemTrayIcon(self._resolve_main_icon(), self)
        tray.setToolTip(f"{APP_NAME} v{APP_VERSION}")
        menu = SystemTrayMenu(parent=self)
        act_show = Action(FIF.HOME, "显示主界面", triggered=self.show_from_tray)
        act_quit = Action(FIF.POWER_BUTTON, "退出软件", triggered=self.quit_application)
        menu.addAction(act_show)
        menu.addSeparator()
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        self._tray_menu = menu
        self._tray_icon = tray
        return tray

    def _teardown_tray_icon(self) -> None:
        if self._tray_icon is not None:
            try:
                self._tray_icon.hide()
            except Exception:
                pass
            try:
                self._tray_icon.activated.disconnect(self._on_tray_activated)
            except Exception:
                pass
            try:
                self._tray_icon.deleteLater()
            except Exception:
                pass
            self._tray_icon = None
        if self._tray_menu is not None:
            try:
                self._tray_menu.close()
                self._tray_menu.deleteLater()
            except Exception:
                pass
            self._tray_menu = None

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_from_tray()

    def _on_app_about_to_quit(self) -> None:
        self._force_quit = True
        self._teardown_tray_icon()

    def _on_commit_data_request(self, _manager) -> None:
        self._force_quit = True
        self._teardown_tray_icon()

    def set_minimize_to_tray(self, enabled: bool) -> None:
        self._minimize_to_tray_enabled = bool(enabled)
        if self._minimize_to_tray_enabled:
            if QSystemTrayIcon.isSystemTrayAvailable():
                tray = self._ensure_tray_icon()
                if tray is not None:
                    tray.show()
        else:
            if self._tray_icon is not None:
                try:
                    self._tray_icon.hide()
                except Exception:
                    pass
            app = QApplication.instance()
            if app is not None:
                app.setQuitOnLastWindowClosed(True)

    def event(self, event: QEvent):
        if (
            event.type() == QEvent.Type.WindowStateChange
            and sys.platform == "win32"
        ):
            try:
                hwnd = int(self.winId())
                if not hwnd or not ctypes.windll.user32.IsWindow(hwnd):
                    return QWidget.event(self, event)
            except Exception:
                return QWidget.event(self, event)
        return super().event(event)

    def show_from_tray(self) -> None:
        was_max = bool(self.windowState() & Qt.WindowState.WindowMaximized)
        if self.isMinimized():
            self.setWindowState(
                (self.windowState() & ~Qt.WindowState.WindowMinimized)
                | Qt.WindowState.WindowActive
            )
            if was_max:
                self.showMaximized()
            else:
                self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                user32 = ctypes.windll.user32
                if hwnd and user32.IsWindow(hwnd):
                    if user32.IsIconic(hwnd):
                        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    elif not user32.IsWindowVisible(hwnd):
                        user32.ShowWindow(hwnd, 5)  # SW_SHOW
                    swp_flags = 0x0002 | 0x0001 | 0x0040  # SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
                    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, swp_flags)  # HWND_TOPMOST
                    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, swp_flags)  # HWND_NOTOPMOST
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def quit_application(self) -> None:
        self._force_quit = True
        self._teardown_tray_icon()
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(True)
        self.close()
        if app is not None:
            app.quit()

    def closeEvent(self, event):
        if self._minimize_to_tray_enabled and not self._force_quit:
            event.ignore()
            app = QApplication.instance()
            if app is not None:
                app.setQuitOnLastWindowClosed(False)
            if QSystemTrayIcon.isSystemTrayAvailable():
                tray = self._ensure_tray_icon()
                if tray is not None:
                    tray.show()
                self.hide()
                if tray is not None and not self._tray_notified_once:
                    self._tray_notified_once = True
                    try:
                        tray.showMessage(
                            APP_NAME,
                            "已最小化到系统托盘，点击托盘图标可重新打开，右键可彻底退出。",
                            self._resolve_main_icon(),
                            3000,
                        )
                    except Exception:
                        pass
            else:
                self.showMinimized()
            return

        self._teardown_tray_icon()
        app = QApplication.instance()
        sig_pairs = [
            (GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed, self._on_wallpaper_changed),
            (DM_THEME_SIGNAL.theme_changed, self._on_theme_changed_for_wallpaper),
            (APP_UPDATE_SIGNAL.update_status_changed, self.set_update_available_badge),
        ]
        if app is not None:
            sig_pairs.extend([
                (app.aboutToQuit, self._on_app_about_to_quit),
                (app.commitDataRequest, self._on_commit_data_request),
            ])
        for sig, slot in sig_pairs:
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        self.cleanup_all_pages()
        if self.silent_updater is not None:
            try:
                self.silent_updater.stop()
            except Exception:
                pass
            self.silent_updater = None
        super().closeEvent(event)


# Backwards-compatible alias
ToolboxLauncher = DMToolboxWindow


class _WakeBridge(QObject):
    """Thread-safe signal bridge forwarding Win32 wake events to the Qt GUI thread."""

    wake_requested = Signal()


def main():
    guard: Optional[SingleInstanceGuard] = None
    if os.environ.get("DM_ALLOW_MULTI_INSTANCE") != "1":
        guard = SingleInstanceGuard()
        if not guard.acquire():
            signal_existing_instance()
            return

    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Toolbox.Master.Launcher.1.0")
    except Exception:
        pass
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)

    app_icon = DMToolboxWindow._resolve_main_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    app_font = QFont("Microsoft YaHei UI", 10)
    app_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    app.setFont(app_font)

    window = DMToolboxWindow()
    wake_bridge = _WakeBridge(window)
    if guard is not None:
        wake_bridge.wake_requested.connect(window.show_from_tray, Qt.ConnectionType.QueuedConnection)
        app.aboutToQuit.connect(guard.release)
        guard.start_listening(wake_bridge.wake_requested.emit)

    window.show()
    window.showNormal()
    window.raise_()
    window.activateWindow()
    if sys.platform == "win32":
        try:
            hwnd = int(window.winId())
            if hwnd and not ctypes.windll.user32.IsWindowVisible(hwnd):
                ctypes.windll.user32.ShowWindow(hwnd, 1)  # SW_SHOWNORMAL
        except Exception:
            pass
    try:
        exit_code = app.exec()
    finally:
        if guard is not None:
            guard.release()
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
