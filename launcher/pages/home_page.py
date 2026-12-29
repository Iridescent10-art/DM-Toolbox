# -*- coding: utf-8 -*-
"""
DM-Toolbox 概览主页 (home_page)
- 后台线程异步探测物理 CPU / GPU 信息与 AppData 缓存占用，保证窗口秒开。
- 展示六大功能模块卡片，点击直接通过 FluentWindow.switchTo 切换至对应侧边栏页面。
"""

from __future__ import annotations

import ctypes
import platform
from pathlib import Path
from typing import Dict, Any, List, Optional

from PySide6.QtCore import Qt, QThread, Signal, QSize
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QSizePolicy
)

from qfluentwidgets import (
    FluentIcon as FIF,
    SimpleCardWidget,
    ElevatedCardWidget,
    SubtitleLabel,
    StrongBodyLabel,
    BodyLabel,
    CaptionLabel,
    PrimaryPushButton,
    PushButton,
    TransparentToolButton,
    InfoBadge,
    IconWidget,
)

from dm_ui_core import DMModulePage, DM_THEME_SIGNAL
from common.config_manager import (
    get_real_gpu_info,
    get_total_cache_size_mb,
    get_global_theme_mode,
    TOOLBOX_ROOT,
)
from common.version import APP_VERSION

ROOT_DIR = Path(__file__).resolve().parent.parent.parent


def _is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _detect_physical_cpu() -> str:
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ) as k:
            name, _ = winreg.QueryValueEx(k, "ProcessorNameString")
            s = str(name).strip()
            if s:
                return s
    except Exception:
        pass
    return platform.processor() or "未知处理器"


class _SystemProbeWorker(QThread):
    """Background hardware & storage probe so home_page opens instantaneously."""
    probe_done = Signal(dict)

    def run(self):
        cpu_name = _detect_physical_cpu()
        try:
            gpu_info = get_real_gpu_info()
        except Exception:
            gpu_info = {"gpu_name": "检测失败", "arch": "unknown", "description": ""}
        try:
            cache_mb = get_total_cache_size_mb()
        except Exception:
            cache_mb = 0.0
        self.probe_done.emit({
            "cpu": cpu_name,
            "gpu_name": gpu_info.get("gpu_name", "未知显卡"),
            "gpu_arch": gpu_info.get("arch", ""),
            "gpu_desc": gpu_info.get("description", ""),
            "cache_mb": cache_mb,
            "is_admin": _is_admin(),
        })


HOME_MODULES: List[Dict[str, Any]] = [
    {
        "page_id": "mfg_page",
        "title": "DLSS 多帧生成",
        "tag": "模式 C / A / B · 帧率倍增",
        "desc": "通用 DLSS-G / FSR3 / XeSS 2X~6X 多帧生成注入，支持显卡自适应模型矩阵、RHI 测速更新与实时同步。",
        "icon": FIF.SPEED_HIGH,
        "badge": "核心引擎",
    },
    {
        "page_id": "dlss5_page",
        "title": "DLSS 5 神经重构",
        "tag": "SF PLUS / NR Dev · 独立槽位",
        "desc": "双底座自由切换与离线挂钩控制台，共用游戏库并自动隔离 dxgi.dll，支持 PE 依赖自愈与无损还原。",
        "icon": FIF.DEVELOPER_TOOLS,
        "badge": "神经渲染",
    },
    {
        "page_id": "hardware_page",
        "title": "全硬件配置大师",
        "tag": "CPU / GPU / 主板 / 内存 / 硬盘",
        "desc": "全层级驱动与注册表硬件定制，分板块独立即时生效，一键保存配置与无损还原官方真实硬件。",
        "icon": FIF.ROBOT,
        "badge": "系统底层",
    },
    {
        "page_id": "autohdr_page",
        "title": "Auto HDR 管理器",
        "tag": "10-bit / 8-bit · DX11/DX12",
        "desc": "快速检索与管理 Windows Auto HDR 游戏规则，支持一键开启 10-bit 广色域动态高范围画面增强。",
        "icon": FIF.BRIGHTNESS,
        "badge": "画面增强",
    },
    {
        "page_id": "indicator_page",
        "title": "超分与插帧指示器",
        "tag": "DLSS / XeSS / FSR / MFG HUD",
        "desc": "四项独立实时屏幕叠加水印开关与一键总控，附带高刷显示器帧率与多帧生成倍率速查指南。",
        "icon": FIF.VIEW,
        "badge": "HUD 诊断",
    },
    {
        "page_id": "jxr_page",
        "title": "JXR HDR 转换器",
        "tag": "JPEG XR → Ultra HDR / PNG",
        "desc": "内嵌 libultrahdr 1.5.1 + libjpeg-turbo 3.2.0 批量转换工作台，支持拖拽队列与多线程并发处理。",
        "icon": FIF.PHOTO,
        "badge": "原生工作台",
    },
    {
        "page_id": "gputaskman_page",
        "title": "GPU 任务管理器",
        "tag": "多卡显存 · 进程与 LLM 透视",
        "desc": "实时监控显卡显存、3D/编解码引擎与温控功耗，支持进程管理、LLM 权重/KV 缓存拆解与录制对比。",
        "icon": FIF.PIE_SINGLE,
        "badge": "实时监控",
    },
    {
        "page_id": "gpupref_page",
        "title": "显卡显存分配助手",
        "tag": "双卡分流 · 核显承担日常软件",
        "desc": "实时识别独显与核显进程占用，自动保护游戏与 AI 引擎，一键将日常软件迁至核显释放独显显存。",
        "icon": FIF.IOT,
        "badge": "显存优化",
    },
]


class _SummaryStatCard(SimpleCardWidget):
    """Minimal Fluent summary metric card."""

    def __init__(self, icon, title: str, value: str, caption: str, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(92)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(14)

        self.icon_widget = IconWidget(icon, self)
        self.icon_widget.setFixedSize(26, 26)
        lay.addWidget(self.icon_widget, 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)

        self.lbl_title = CaptionLabel(title, self)
        col.addWidget(self.lbl_title)

        self.lbl_value = StrongBodyLabel(value, self)
        self.lbl_value.setWordWrap(True)
        col.addWidget(self.lbl_value)

        self.lbl_caption = CaptionLabel(caption, self)
        self.lbl_caption.setWordWrap(True)
        col.addWidget(self.lbl_caption)

        lay.addLayout(col, 1)

    def set_data(self, value: str, caption: str = "", tooltip: str = "") -> None:
        self.lbl_value.setText(value)
        if caption:
            self.lbl_caption.setText(caption)
        if tooltip:
            self.setToolTip(tooltip)


class _ModuleQuickCard(ElevatedCardWidget):
    """Clickable Fluent module card switching directly to its sidebar page."""

    def __init__(self, meta: Dict[str, Any], on_open, parent=None):
        super().__init__(parent)
        self._page_id = meta["page_id"]
        self._on_open = on_open
        self.setMinimumHeight(148)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)

        ico = IconWidget(meta["icon"], self)
        ico.setFixedSize(24, 24)
        top.addWidget(ico, 0, Qt.AlignmentFlag.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title_col.addWidget(StrongBodyLabel(meta["title"], self))
        title_col.addWidget(CaptionLabel(meta["tag"], self))
        top.addLayout(title_col, 1)

        badge = InfoBadge.attension(meta["badge"], self)
        top.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)

        desc = BodyLabel(meta["desc"], self)
        desc.setWordWrap(True)
        lay.addWidget(desc, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        btn = PushButton("进入模块", self, FIF.RIGHT_ARROW)
        btn.clicked.connect(lambda: self._on_open(self._page_id))
        bottom.addWidget(btn)
        lay.addLayout(bottom)

        self.clicked.connect(lambda: self._on_open(self._page_id))


class HomePage(DMModulePage):
    """DM-Toolbox Overview Home Page."""

    def __init__(self, parent=None, open_update_callback=None):
        super().__init__(
            page_id="home_page",
            title="DM工具箱",
            subtitle=f"v{APP_VERSION} · Win11 原生 Fluent 一站式硬件定制与游戏画面优化中心",
            parent=parent,
        )
        self._probe_worker: Optional[_SystemProbeWorker] = None
        self._open_update_callback = open_update_callback
        self._pending_update_tag: str = ""
        self._preloaded_releases: List[Dict[str, Any]] = []
        self._theme_signal_connected: bool = False

    def init_ui(self) -> None:
        # Top-right header actions (max 2)
        self.btn_refresh = PushButton("刷新状态", self.header, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.refresh_system_probe)
        self.header.add_action(self.btn_refresh)

        self.btn_settings = PrimaryPushButton("数据与设置", self.header, FIF.SETTING)
        self.btn_settings.clicked.connect(lambda: self.navigate_requested.emit("settings_page"))
        self.header.add_action(self.btn_settings)

        # Persistent top update banner (shown when a newer GitHub Release is detected)
        self.card_update_banner = SimpleCardWidget(self.view)
        banner_lay = QHBoxLayout(self.card_update_banner)
        banner_lay.setContentsMargins(18, 12, 14, 12)
        banner_lay.setSpacing(12)

        banner_ico = IconWidget(FIF.UPDATE, self.card_update_banner)
        banner_ico.setFixedSize(24, 24)
        banner_lay.addWidget(banner_ico, 0, Qt.AlignmentFlag.AlignVCenter)

        banner_text_col = QVBoxLayout()
        banner_text_col.setContentsMargins(0, 0, 0, 0)
        banner_text_col.setSpacing(2)
        self.lbl_update_banner_title = StrongBodyLabel("发现官方新版本", self.card_update_banner)
        banner_text_col.addWidget(self.lbl_update_banner_title)
        self.lbl_update_banner_desc = CaptionLabel(
            "点击查看更新日志，支持一键增量热更新或完整包升级",
            self.card_update_banner,
        )
        self.lbl_update_banner_desc.setWordWrap(True)
        banner_text_col.addWidget(self.lbl_update_banner_desc)
        banner_lay.addLayout(banner_text_col, 1)

        self.btn_update_banner_now = PrimaryPushButton("立即更新", self.card_update_banner, FIF.DOWNLOAD)
        self.btn_update_banner_now.clicked.connect(self._on_open_update_clicked)
        banner_lay.addWidget(self.btn_update_banner_now, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_update_banner_close = TransparentToolButton(FIF.CLOSE, self.card_update_banner)
        self.btn_update_banner_close.setToolTip("本次暂不提示")
        self.btn_update_banner_close.clicked.connect(self.card_update_banner.hide)
        banner_lay.addWidget(self.btn_update_banner_close, 0, Qt.AlignmentFlag.AlignVCenter)

        self.card_update_banner.hide()
        self.content_layout.addWidget(self.card_update_banner)

        # Section 1: Hardware & Environment Summary
        self.content_layout.addWidget(SubtitleLabel("本机硬件与运行环境", self.view))

        stats_grid = QGridLayout()
        stats_grid.setContentsMargins(0, 0, 0, 0)
        stats_grid.setHorizontalSpacing(16)
        stats_grid.setVerticalSpacing(16)

        self.card_cpu = _SummaryStatCard(FIF.IOT, "物理处理器 (CPU)", "正在检测...", "读取注册表硬件标识", self.view)
        self.card_gpu = _SummaryStatCard(FIF.VIDEO, "物理显卡 (GPU)", "正在检测...", "DXGI 底层独显优先识别", self.view)
        self.card_env = _SummaryStatCard(
            FIF.FOLDER,
            "数据中心与权限",
            "计算中...",
            f"目录: {TOOLBOX_ROOT}",
            self.view,
        )

        stats_grid.addWidget(self.card_cpu, 0, 0)
        stats_grid.addWidget(self.card_gpu, 0, 1)
        stats_grid.addWidget(self.card_env, 0, 2)
        for col in range(3):
            stats_grid.setColumnStretch(col, 1)
        self.content_layout.addLayout(stats_grid)

        # Section 2: Modules Grid
        self.content_layout.addWidget(SubtitleLabel("功能模块", self.view))

        mod_grid = QGridLayout()
        mod_grid.setContentsMargins(0, 0, 0, 0)
        mod_grid.setHorizontalSpacing(16)
        mod_grid.setVerticalSpacing(16)

        self._module_cards: Dict[str, _ModuleQuickCard] = {}
        total_mods = len(HOME_MODULES)
        for idx, meta in enumerate(HOME_MODULES):
            card = _ModuleQuickCard(meta, on_open=self._open_module, parent=self.view)
            self._module_cards[meta["page_id"]] = card
            if total_mods % 2 == 1 and idx == total_mods - 1:
                mod_grid.addWidget(card, idx // 2, 0, 1, 2)
            else:
                mod_grid.addWidget(card, idx // 2, idx % 2)
        mod_grid.setColumnStretch(0, 1)
        mod_grid.setColumnStretch(1, 1)
        self.content_layout.addLayout(mod_grid)

        self.content_layout.addStretch(1)

    def init_data(self) -> None:
        if not self._theme_signal_connected:
            try:
                DM_THEME_SIGNAL.theme_changed.connect(self._refresh_env_card_lightweight)
                self._theme_signal_connected = True
            except Exception:
                pass
        self.refresh_system_probe()

    def set_update_available(
        self,
        latest_tag: str = "",
        releases: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        tag = str(latest_tag or "").strip()
        self._pending_update_tag = tag
        if releases is not None:
            self._preloaded_releases = list(releases)
        if not self.is_initialized or not hasattr(self, "card_update_banner"):
            return
        if tag:
            self.lbl_update_banner_title.setText(f"发现官方新版本 {tag}")
            self.lbl_update_banner_desc.setText(
                f"当前安装版本 v{APP_VERSION} · 点击「立即更新」查看更新日志并一键升级"
            )
            self.btn_update_banner_now.setText(f"升级到 {tag}")
            self.card_update_banner.show()
        else:
            self.card_update_banner.hide()

    def _on_open_update_clicked(self) -> None:
        if callable(self._open_update_callback):
            self._open_update_callback()
            return
        try:
            from common.app_updater import show_update_dialog
            show_update_dialog(self.window() or self, preloaded_releases=self._preloaded_releases or None)
        except Exception:
            self.navigate_requested.emit("settings_page")

    def on_page_entered(self) -> None:
        was_init = self.is_initialized
        super().on_page_entered()
        if was_init:
            self._refresh_env_card_lightweight()

    def _open_module(self, page_id: str) -> None:
        self.navigate_requested.emit(page_id)

    def _refresh_env_card_lightweight(self) -> None:
        try:
            mb = get_total_cache_size_mb()
            mode_map = {"auto": "跟随系统", "dark": "深色模式", "light": "浅色模式"}
            mode_txt = mode_map.get(get_global_theme_mode(), "深色模式")
            perm = "管理员权限已就绪" if _is_admin() else "标准权限（部分功能需提权）"
            self.card_env.set_data(
                f"缓存占用 {mb:.2f} MB",
                f"{perm} · {mode_txt}",
                tooltip=str(TOOLBOX_ROOT),
            )
        except Exception:
            pass

    def refresh_system_probe(self) -> None:
        if self._probe_worker is not None and self._probe_worker.isRunning():
            return
        self.btn_refresh.setEnabled(False)
        self._probe_worker = _SystemProbeWorker(self)
        self._probe_worker.probe_done.connect(self._on_probe_done)
        self._probe_worker.finished.connect(lambda: self.btn_refresh.setEnabled(True))
        self._probe_worker.start()

    def _on_probe_done(self, info: Dict[str, Any]) -> None:
        cpu = info.get("cpu", "未知处理器")
        gpu = info.get("gpu_name", "未知显卡")
        arch = info.get("gpu_arch", "")
        arch_label = "Blackwell (RTX 50)" if arch == "rtx50" else "RTX / 通用独立显卡"
        self.card_cpu.set_data(cpu, "当前系统物理处理器", tooltip=cpu)
        self.card_gpu.set_data(gpu, arch_label, tooltip=info.get("gpu_desc") or gpu)

        mb = info.get("cache_mb", 0.0)
        perm = "管理员权限已就绪" if info.get("is_admin") else "标准权限（底层模块需提权）"
        mode_map = {"auto": "跟随系统", "dark": "深色模式", "light": "浅色模式"}
        mode_txt = mode_map.get(get_global_theme_mode(), "深色模式")
        self.card_env.set_data(
            f"缓存占用 {mb:.2f} MB",
            f"{perm} · {mode_txt}",
            tooltip=str(TOOLBOX_ROOT),
        )

    def cleanup(self) -> None:
        if self._theme_signal_connected:
            try:
                DM_THEME_SIGNAL.theme_changed.disconnect(self._refresh_env_card_lightweight)
            except Exception:
                pass
            self._theme_signal_connected = False
        if self._probe_worker is not None and self._probe_worker.isRunning():
            try:
                self._probe_worker.quit()
                self._probe_worker.wait(1500)
            except Exception:
                pass
        super().cleanup()
