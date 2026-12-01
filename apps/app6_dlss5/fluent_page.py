# -*- coding: utf-8 -*-
"""
App 6 Fluent Page: DLSS 5 神经重构 (dlss5_page)
===============================================
完整保留 apps.app6_dlss5.engine 全部业务逻辑与边界保护：
- 与 app2_mfg 共享游戏库（GameCacheManager）并双向同步选中与状态
- 多底座切换（模式 A SF PLUS 4.2.0 / 模式 B DLSS5 NR v15.3.0 / 模式 C GITC Uplift）
- 代理槽位选择（auto / dxgi.dll / d3d12.dll / d3d11.dll / ReShade64.dll 延时挂载监听）
- 显存预算守卫（NR VRAM Guard + 余量）与默认面部重构 50% 调优预设
- 离线挂钩模式控制台（之后 Upscaled / 呈现 Present / 之前 Before，免启动游戏即时改写）
- 扩展兼容补丁（REFramework / GTA5 红字 / ACE 代理签名 / 地平线 6 RNE）
- 云端模型升级、镜像测速、本地导入与无损还原（含 PE 依赖自愈）
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QObject, QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget,
    QFileDialog, QDialog, QSizePolicy
)

CURRENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = CURRENT_DIR.parent.parent
APP2_DIR = ROOT_DIR / "apps" / "app2_mfg"
for p in (str(ROOT_DIR), str(APP2_DIR), str(CURRENT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from qfluentwidgets import (
    FluentIcon as FIF,
    SegmentedWidget,
    SimpleCardWidget,
    HeaderCardWidget,
    SettingCardGroup,
    PushSettingCard,
    SwitchSettingCard,
    PrimaryPushButton,
    PushButton,
    ComboBox,
    LineEdit,
    StrongBodyLabel,
    BodyLabel,
    CaptionLabel,
    InfoBadge,
    StateToolTip,
    isDarkTheme,
)

from dm_ui_core import (
    DMModulePage,
    DMComboSettingCard,
    DMStandaloneWindow,
    DM_THEME_SIGNAL,
)
from common.app_updater import MIRROR_SOURCES, MirrorSpeedTestWorker
from common.addon_updater_core import (
    CANCELLED_ERROR_MSG,
    DownloadCancelToken,
    DownloadSpeedTracker,
    call_with_optional_cancel,
    format_speed_text,
)
from common.config_manager import get_real_gpu_info, detect_vram_overcommit
from common.fluent_dialogs import DMDownloadProgressCard
from common.game_library_widget import DLSSSwapperGameLibraryWidget
from common.game_detail_dialog import GameDetailInjectDialog

from apps.app2_mfg.core.game_cache import GameCacheManager
from apps.app2_mfg.core.scanner import GameScanner
from apps.app2_mfg.core.models import GameInfo
from apps.app2_mfg.core.rhi_installer import RHIInstaller

from apps.app6_dlss5.engine.injector import (
    DLSS5Injector,
    check_game_dlss5_status,
    scan_plugin_source_assets,
    get_plugin_source_dir,
    DLSS5_PROXY_SLOTS,
    detect_game_render_api,
    DLSS5DelayedInjector,
    load_nr_vram_settings,
    save_nr_vram_settings,
    sync_nr_vram_settings,
)
from apps.app6_dlss5.engine.updater import (
    DLSS5ModelUpdater,
    check_lecram_fg_runtime_status,
    ensure_lecram_fg_runtime,
)
from apps.app6_dlss5.engine.patches import (
    REFRAMEWORK_GAMES,
    detect_re_engine_game,
    get_reframework_status,
    install_reframework,
    uninstall_reframework,
    get_file_patch_status,
    install_file_patch,
    uninstall_file_patch,
    get_ace_sign_status,
    sign_proxy_dlls_for_ace,
    restore_signed_proxy_dlls,
    has_rne_steamclient,
)


CLOUD_CHANNEL_ROWS = (
    ("MODE_A", "模式 A · SF PLUS 底座"),
    ("MODE_B", "模式 B · DLSS5 NR Dev 底座"),
    ("MODE_C", "模式 C · GITC Uplift 底座"),
    ("NR_RTX20_30_40", "RTX 20/30/40 神经重构模型运行库（nvngx_dlssnr.dll）"),
    ("NR_RTX50", "RTX 50 (Blackwell) 神经重构模型运行库（nvngx_dlssnr.dll）"),
)


class _DLSS5Signals(QObject):
    scan_done = Signal(list)
    inject_done = Signal(bool, str, str, bool)  # ok, msg, mode, check_lecram_rt
    restore_done = Signal(bool, str)
    catalog_ready = Signal(str, bool, list, str)
    download_progress = Signal(str, int, int, float)  # channel, dl, total, speed_bps
    download_done = Signal(str, bool, str)
    lecram_rt_progress = Signal(str, int, int, float)  # label, dl, total, speed_bps
    lecram_rt_done = Signal(bool, str)
    refw_progress = Signal(int, int, float)  # dl, total, speed_bps
    refw_done = Signal(bool, str)
    batch_progress = Signal(str)
    batch_dl_progress = Signal(str, int, int, str, int, int, float)  # ch, idx, tot_n, stage, dl, tot, spd
    batch_done = Signal(int, int, int, dict)


class _DelayedMonitorWorker(QThread):
    sig_status = Signal(str)
    sig_finished = Signal(bool, str)

    def __init__(self, exe_name: str, dll_path: str, parent=None):
        super().__init__(parent)
        self.exe_name = exe_name
        self.dll_path = dll_path
        self._stop_requested = False

    def stop(self):
        self._stop_requested = True

    def run(self):
        ok, msg = DLSS5DelayedInjector.monitor_and_inject(
            exe_name=self.exe_name,
            dll_path=self.dll_path,
            timeout_sec=300,
            settle_delay=3.5,
            stop_check=lambda: self._stop_requested,
            log_callback=lambda m: self.sig_status.emit(str(m)),
        )
        self.sig_finished.emit(ok, msg)


class DLSS5ModulePage(DMModulePage):
    """DMModulePage for App 6: DLSS 5 Neural Reconstruction Injector."""

    def __init__(self, parent=None):
        super().__init__(
            page_id="dlss5_page",
            title="DLSS 5 神经重构",
            subtitle="三底座自由切换（SF PLUS / DLSS5 NR Dev / GITC Uplift）· 离线挂钩控制台 · PE 依赖自愈 · 共享多帧生成游戏库",
            parent=parent,
        )
        self.rhi = RHIInstaller()
        self.scanner = GameScanner()
        self.gpu_info = get_real_gpu_info()
        self.model_updater = DLSS5ModelUpdater()

        self.games_list: List[GameInfo] = []
        self.selected_game: Optional[GameInfo] = None
        self.active_source_dir: Path = get_plugin_source_dir()

        self.monitor_worker: Optional[_DelayedMonitorWorker] = None
        self.speed_test_worker: Optional[MirrorSpeedTestWorker] = None
        self.best_mirror_id: str = "auto"
        self.mirror_speed_results: Dict[str, Any] = {}
        self._remote_catalogs: Dict[str, List[Dict[str, Any]]] = {}
        self._state_tip: Optional[StateToolTip] = None
        self._sub_pages: Dict[str, QWidget] = {}
        self._syncing_vram = False

        self._signals = _DLSS5Signals(self)
        self._signals.scan_done.connect(self._on_scan_done)
        self._signals.inject_done.connect(self._on_inject_done)
        self._signals.restore_done.connect(self._on_restore_done)
        self._signals.catalog_ready.connect(self._on_catalog_ready)
        self._signals.download_progress.connect(self._on_cloud_download_progress)
        self._signals.download_done.connect(self._on_download_done)
        self._signals.lecram_rt_progress.connect(self._on_lecram_rt_progress)
        self._signals.lecram_rt_done.connect(self._on_lecram_rt_done)
        self._signals.refw_progress.connect(self._on_refw_progress)
        self._signals.refw_done.connect(self._on_refw_done)
        self._signals.batch_progress.connect(self._on_batch_progress)
        self._signals.batch_dl_progress.connect(self._on_batch_dl_progress)
        self._signals.batch_done.connect(self._on_batch_done)
        self._batch_running = False
        self._active_cancel_token: Optional[DownloadCancelToken] = None
        self._active_single_channel: Optional[str] = None
        self._lecram_cancel_token: Optional[DownloadCancelToken] = None
        self._refw_cancel_token: Optional[DownloadCancelToken] = None
        self._cloud_rows: Dict[str, Dict[str, Any]] = {}

    def init_ui(self) -> None:
        # Page header actions (max 2)
        self.btn_restore_top = PushButton("一键卸载还原", self.header, FIF.DELETE)
        self.btn_restore_top.clicked.connect(self._on_restore_clicked)
        self.header.add_action(self.btn_restore_top)

        self.btn_inject_top = PrimaryPushButton("一键注入 DLSS 5", self.header, FIF.PLAY)
        self.btn_inject_top.clicked.connect(self._on_inject_clicked)
        self.header.add_action(self.btn_inject_top)

        # Internal SegmentedWidget
        self.pivot = SegmentedWidget(self.view)
        self.sub_stack = QStackedWidget(self.view)

        self._add_sub_tab("library", "游戏库", self._build_library_tab())
        self._add_sub_tab("inject", "底座与模型", self._build_inject_tab())
        self._add_sub_tab("hook_patches", "离线挂钩与补丁", self._build_hook_patches_tab())
        self._add_sub_tab("cloud", "云端升级", self._build_cloud_tab())

        self.pivot.currentItemChanged.connect(self._switch_tab)
        self.sub_stack.currentChanged.connect(self._on_sub_stack_changed)
        self._switch_tab("library")

        self.content_layout.addWidget(self.pivot)
        self.content_layout.addWidget(self.sub_stack, 1)

        DM_THEME_SIGNAL.theme_changed.connect(self._on_theme_changed)

    def _add_sub_tab(self, route_key: str, text: str, widget: QWidget) -> None:
        widget.setObjectName(f"dlss5_tab_{route_key}")
        self._sub_pages[route_key] = widget
        self.sub_stack.addWidget(widget)
        self.pivot.addItem(
            routeKey=route_key,
            text=text,
            onClick=lambda _checked=False, k=route_key: self._switch_tab(k),
        )

    def _on_sub_stack_changed(self, index: int) -> None:
        widget = self.sub_stack.widget(index)
        for key, page_widget in self._sub_pages.items():
            if page_widget is widget:
                if self.pivot.currentRouteKey() != key:
                    self.pivot.setCurrentItem(key)
                break

    def _switch_tab(self, route_key: str) -> None:
        if not isinstance(route_key, str):
            return
        w = self._sub_pages.get(route_key)
        if w is None:
            return
        for key, page_widget in self._sub_pages.items():
            policy = QSizePolicy.Policy.Preferred if key == route_key else QSizePolicy.Policy.Ignored
            page_widget.setSizePolicy(policy, policy)
        if self.sub_stack.currentWidget() is not w:
            self.sub_stack.setCurrentWidget(w)
        self.sub_stack.updateGeometry()
        if self.pivot.currentRouteKey() != route_key:
            self.pivot.setCurrentItem(route_key)
        if route_key == "hook_patches":
            self._refresh_patches_status()
        elif route_key == "cloud":
            self._refresh_cloud_combos()

    # ------------------------------------------------------------------
    # Tab 1: Shared DLSS Swapper Poster Library
    # ------------------------------------------------------------------
    def _build_library_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(12)

        self.game_library_widget = DLSSSwapperGameLibraryWidget(
            mode="dlss5",
            compact_mode=False,
            show_action_buttons=True,
            is_dark=isDarkTheme(),
            parent=page,
        )
        self.game_library_widget.setMinimumHeight(520)
        self.game_library_widget.game_selected.connect(self._on_library_game_clicked)
        self.game_library_widget.rescan_requested.connect(self._trigger_scan)
        self.game_library_widget.add_manual_requested.connect(self._add_custom_game_action)
        self.game_library_widget.path_dropped.connect(lambda p: self._add_custom_game_action(initial_path=p))
        self.game_library_widget.add_process_requested.connect(self._add_from_process_action)
        self.game_library_widget.library_changed.connect(self._load_cached_games)
        lay.addWidget(self.game_library_widget, 1)
        return page

    # ------------------------------------------------------------------
    # Tab 2: Base Mode, Proxy Slot, NR Model & VRAM Guard
    # ------------------------------------------------------------------
    def _build_inject_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        # Selected Game & Live Status Card
        game_card = SimpleCardWidget(page)
        g_lay = QVBoxLayout(game_card)
        g_lay.setContentsMargins(20, 16, 20, 16)
        g_lay.setSpacing(10)

        g_top = QHBoxLayout()
        g_top.addWidget(StrongBodyLabel("当前目标游戏（与多帧生成双向同步）", game_card))
        self.status_badge_holder = QHBoxLayout()
        self.status_badge_holder.setContentsMargins(0, 0, 0, 0)
        g_top.addLayout(self.status_badge_holder)
        g_top.addStretch(1)

        btn_scan = PushButton("重新扫描", game_card, FIF.SYNC)
        btn_scan.clicked.connect(self._trigger_scan)
        g_top.addWidget(btn_scan)

        btn_add = PushButton("添加游戏", game_card, FIF.ADD)
        btn_add.clicked.connect(self._add_custom_game_action)
        g_top.addWidget(btn_add)
        g_lay.addLayout(g_top)

        self.combo_games = ComboBox(game_card)
        self.combo_games.currentIndexChanged.connect(self._on_game_combo_changed)
        g_lay.addWidget(self.combo_games)

        self.lbl_game_status_detail = CaptionLabel("未选择游戏", game_card)
        self.lbl_game_status_detail.setWordWrap(True)
        g_lay.addWidget(self.lbl_game_status_detail)

        g_btns = QHBoxLayout()
        g_btns.setSpacing(8)
        btn_detail = PrimaryPushButton("游戏详情与共存面板", game_card, FIF.GAME)
        btn_detail.clicked.connect(lambda: self._open_game_detail(self.selected_game))
        g_btns.addWidget(btn_detail)

        btn_open_dir = PushButton("打开游戏目录", game_card, FIF.FOLDER)
        btn_open_dir.clicked.connect(self._open_game_dir)
        g_btns.addWidget(btn_open_dir)

        btn_rhi = PushButton("启动 RHI 助手", game_card, FIF.DEVELOPER_TOOLS)
        btn_rhi.clicked.connect(self._launch_rhi)
        g_btns.addWidget(btn_rhi)
        g_btns.addStretch(1)
        g_lay.addLayout(g_btns)
        lay.addWidget(game_card)

        # Base Engine & Model Settings Group
        self.grp_base = SettingCardGroup("底座切换、代理槽位与神经重构模型", page)

        self.card_mode = DMComboSettingCard(
            FIF.DEVELOPER_TOOLS,
            "DLSS 5 注入底座模式",
            "模式 B (默认推荐) 自动部署面部重构 50% 预设；模式 A 为 SF PLUS 原生底座；模式 C 全 API 通用",
            parent=self.grp_base,
        )
        self.card_mode.comboBox.setMinimumWidth(340)
        self.card_mode.comboBox.addItem("模式 A · SF PLUS 4.2.0 (renodx-dlss.addon64)", userData="MODE_A")
        self.card_mode.comboBox.addItem("模式 B (默认) · DLSS5 NR v15.3.0 (Lecram 64位宿主)", userData="MODE_B")
        self.card_mode.comboBox.addItem("模式 C · GITC Uplift 2.1.0 (全 API 通用)", userData="MODE_C")
        self.card_mode.comboBox.setCurrentIndex(1)
        self.card_mode.comboBox.currentIndexChanged.connect(self._on_mode_changed)
        self.grp_base.addSettingCard(self.card_mode)

        self.card_proxy = DMComboSettingCard(
            FIF.LINK,
            "渲染代理 DLL 槽位",
            "自动隔离多帧生成槽位，支持 dxgi.dll / d3d12.dll / d3d11.dll / ReShade64.dll 延时挂载",
            parent=self.grp_base,
        )
        self.card_proxy.comboBox.setMinimumWidth(340)
        for key, info in DLSS5_PROXY_SLOTS.items():
            self.card_proxy.comboBox.addItem(info["title"], userData=key)
        self.card_proxy.comboBox.currentIndexChanged.connect(self._on_proxy_changed)
        self.grp_base.addSettingCard(self.card_proxy)

        self.card_arch = DMComboSettingCard(
            FIF.IOT,
            "神经重构模型架构 (nvngx_dlssnr.dll)",
            f"检测到物理显卡：{self.gpu_info.get('gpu_name', 'NVIDIA RTX')}",
            parent=self.grp_base,
        )
        self.card_arch.comboBox.setMinimumWidth(260)
        self.card_arch.comboBox.addItem("智能推荐（自动匹配物理显卡）", userData="auto")
        self.card_arch.comboBox.addItem("RTX 20 / 30 / 40 系列专用模型", userData="rtx20_30_40")
        self.card_arch.comboBox.addItem("RTX 50 系列专用模型 (Blackwell)", userData="rtx50")
        self.card_arch.comboBox.currentIndexChanged.connect(lambda _: self._refresh_cloud_combos())
        self.grp_base.addSettingCard(self.card_arch)

        self.sw_lecram_fg = SwitchSettingCard(
            FIF.SPEED_HIGH,
            "启用 Lecram 插件内置多帧生成 (NRFrameGen)",
            "仅模式 B 生效；若已安装多帧生成补丁，注入时自动避让防止冲突",
            parent=self.grp_base,
        )
        self.sw_lecram_fg.setChecked(True)
        self.grp_base.addSettingCard(self.sw_lecram_fg)

        self.card_lecram_rt = PushSettingCard(
            "一键补齐运行库",
            FIF.DOWNLOAD,
            "Streamline 2.14.16 + DLSS-G 运行库",
            "正在检测 %LOCALAPPDATA%\\DLSS5-NR\\runtime 状态...",
            parent=self.grp_base,
        )
        self.card_lecram_rt.clicked.connect(self._prepare_lecram_rt)
        self.grp_base.addSettingCard(self.card_lecram_rt)

        self.sw_vram_guard = SwitchSettingCard(
            FIF.CERTIFICATE,
            "NR 显存预算守卫（防 4K + 多帧生成 TDR 闪退）",
            "显存不足时自动降档 NR 负载，防止驱动超时 (0x141)",
            parent=self.grp_base,
        )
        self.sw_vram_guard.checkedChanged.connect(self._on_vram_settings_changed)
        self.grp_base.addSettingCard(self.sw_vram_guard)

        self.card_vram_margin = DMComboSettingCard(
            FIF.PIE_SINGLE,
            "显存守卫预留余量",
            "开启显存预算守卫时为系统保留的显存安全百分比",
            parent=self.grp_base,
        )
        for lbl, val in [("0% (不预留)", 0), ("5% (推荐)", 5), ("10%", 10), ("15%", 15), ("20% (保守)", 20)]:
            self.card_vram_margin.comboBox.addItem(lbl, userData=val)
        self.card_vram_margin.comboBox.currentIndexChanged.connect(self._on_vram_settings_changed)
        self.grp_base.addSettingCard(self.card_vram_margin)

        lay.addWidget(self.grp_base)

        self.lecram_dl_card = DMDownloadProgressCard(page)
        self.lecram_dl_card.cancelled.connect(self._cancel_lecram_rt)
        lay.addWidget(self.lecram_dl_card)

        # Plugin Source Assets Overview Card
        self.card_assets = HeaderCardWidget(page)
        self.card_assets.setTitle("内置自包含插件资产清单")
        a_col = QVBoxLayout()
        a_col.setSpacing(8)
        src_row = QHBoxLayout()
        self.edit_src_dir = LineEdit(self.card_assets)
        self.edit_src_dir.setReadOnly(True)
        src_row.addWidget(self.edit_src_dir, 1)
        btn_src = PushButton("更换源目录", self.card_assets, FIF.FOLDER)
        btn_src.clicked.connect(self._browse_source_dir)
        src_row.addWidget(btn_src)
        a_col.addLayout(src_row)

        self.lbl_assets_info = CaptionLabel("正在扫描内置资产...", self.card_assets)
        self.lbl_assets_info.setWordWrap(True)
        a_col.addWidget(self.lbl_assets_info)

        self.card_assets.viewLayout.addLayout(a_col)
        lay.addWidget(self.card_assets)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 3: Offline Hook Mode Console & Compatibility Patches
    # ------------------------------------------------------------------
    def _build_hook_patches_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        # Offline Hook Mode Console Card
        hook_card = HeaderCardWidget(page)
        hook_card.setTitle("离线挂钩模式控制台（无需启动游戏即时修复闪退）")
        h_col = QVBoxLayout()
        h_col.setSpacing(10)

        h_row = QHBoxLayout()
        h_row.setSpacing(10)
        self.combo_hook_point = ComboBox(hook_card)
        self.combo_hook_point.addItem("之后 (Upscaled) · 推荐防闪退 · 兼容 4X 多帧插帧与低显存", userData="0")
        self.combo_hook_point.addItem("呈现 (Present) · 纯画质呈现 · 适合无插帧高显存环境", userData="2")
        self.combo_hook_point.addItem("之前 (Before) · 超分前原生阶段处理", userData="1")
        h_row.addWidget(self.combo_hook_point, 1)

        self.btn_apply_hook = PrimaryPushButton("立即离线应用挂钩模式", hook_card, FIF.ACCEPT)
        self.btn_apply_hook.clicked.connect(self._apply_hook_offline)
        h_row.addWidget(self.btn_apply_hook)
        h_col.addLayout(h_row)

        lbl_hook_desc = CaptionLabel(
            "默认调优预设：模型 C / 新版 / 分辨率匹配游戏 / 挂钩 Upscaled / 显存缓冲 Minimal / 面部重构强度 50%。"
            "若游戏因挂钩冲突闪退，直接切换为「之后 (Upscaled)」并点击右侧离线应用即可免启动修复。"
            "游戏内按 Home 打开面板，按 F6 实时开关神经重构。",
            hook_card,
        )
        lbl_hook_desc.setWordWrap(True)
        h_col.addWidget(lbl_hook_desc)
        hook_card.viewLayout.addLayout(h_col)
        lay.addWidget(hook_card)

        # REFramework Card
        refw_card = HeaderCardWidget(page)
        refw_card.setTitle("REFramework 一键助手（卡普空 RE 引擎 20+ 款游戏）")
        r_col = QVBoxLayout()
        r_col.setSpacing(10)

        self.lbl_refw_hint = CaptionLabel("生化危机 / 怪猎荒野 / 龙之信条 2 / 鬼泣 5 等 RE 引擎游戏请先安装 REFramework。", refw_card)
        self.lbl_refw_hint.setWordWrap(True)
        r_col.addWidget(self.lbl_refw_hint)

        r_row = QHBoxLayout()
        r_row.setSpacing(8)
        self.combo_refw = ComboBox(refw_card)
        self.combo_refw.addItem(f"— 请选择卡普空 RE 引擎游戏（共 {len(REFRAMEWORK_GAMES)} 款）—", userData="")
        for g in REFRAMEWORK_GAMES:
            self.combo_refw.addItem(g["name"], userData=g["id"])
        r_row.addWidget(self.combo_refw, 1)

        self.btn_refw_install = PrimaryPushButton("安装 REFramework", refw_card, FIF.DOWNLOAD)
        self.btn_refw_install.clicked.connect(self._install_reframework)
        r_row.addWidget(self.btn_refw_install)

        self.btn_refw_uninstall = PushButton("卸载", refw_card, FIF.DELETE)
        self.btn_refw_uninstall.clicked.connect(self._uninstall_reframework)
        r_row.addWidget(self.btn_refw_uninstall)
        r_col.addLayout(r_row)

        self.refw_dl_card = DMDownloadProgressCard(refw_card)
        self.refw_dl_card.cancelled.connect(self._cancel_refw_download)
        r_col.addWidget(self.refw_dl_card)

        refw_card.viewLayout.addLayout(r_col)
        lay.addWidget(refw_card)

        # Compatibility Patches Group
        grp_patches = SettingCardGroup("专项兼容补丁与 PE / 签名修复", page)

        self.card_patch_gta5 = PushSettingCard(
            "一键安装",
            FIF.EDIT,
            "GTA5 增强版 ReShade 红字补丁",
            "解决目录权限受限导致 INI 无法写入与插件红字报错",
            parent=grp_patches,
        )
        self.card_patch_gta5.clicked.connect(self._toggle_gta5_patch)
        grp_patches.addSettingCard(self.card_patch_gta5)

        self.card_patch_ace = PushSettingCard(
            "立即签名",
            FIF.CERTIFICATE,
            "反作弊代理 DLL 自签数字签名补丁",
            "为当前游戏目录代理 DLL 补全受信任自签数字签名（可无损还原）",
            parent=grp_patches,
        )
        self.card_patch_ace.clicked.connect(self._toggle_ace_sign)
        grp_patches.addSettingCard(self.card_patch_ace)

        self.card_patch_fh6 = PushSettingCard(
            "一键安装",
            FIF.GAME,
            "极限竞速：地平线 6 RNE 离线兼容补丁",
            "仅限 steamclient64.rne 离线版使用，Steam 正版切勿安装",
            parent=grp_patches,
        )
        self.card_patch_fh6.clicked.connect(self._toggle_fh6_patch)
        grp_patches.addSettingCard(self.card_patch_fh6)

        lay.addWidget(grp_patches)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 4: Cloud Model / Addon Updater & Mirror Speedtest
    # ------------------------------------------------------------------
    def _build_cloud_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        grp_m = SettingCardGroup("云端镜像测速优选", page)
        self.card_mirror = DMComboSettingCard(
            FIF.GLOBE,
            "GitHub 加速节点",
            "自动回退保障，支持国内高速镜像与官方直连",
            parent=grp_m,
        )
        self.card_mirror.comboBox.setMinimumWidth(280)
        for m in MIRROR_SOURCES:
            self.card_mirror.comboBox.addItem(m["name"], userData=m["id"])
        grp_m.addSettingCard(self.card_mirror)

        self.card_speed = PushSettingCard(
            "并发测速优选",
            FIF.SPEED_HIGH,
            "测速并锁定最快镜像节点",
            "点击并发测试所有镜像源延迟",
            parent=grp_m,
        )
        self.card_speed.clicked.connect(self.start_mirror_speed_test)
        grp_m.addSettingCard(self.card_speed)
        lay.addWidget(grp_m)

        # 3 base addons + 2 neural-reconstruction runtimes (all listed independently)
        addon_card = HeaderCardWidget(page)
        addon_card.setTitle("3 个底座插件与 2 个神经重构运行库云端升级")
        c_col = QVBoxLayout()
        c_col.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.lbl_cloud_summary = CaptionLabel("支持 3 个底座 + 2 个架构模型独立检查、下载、切换与导入", addon_card)
        self.lbl_cloud_summary.setWordWrap(True)
        top_bar.addWidget(self.lbl_cloud_summary, 1)

        self.btn_check_all = PushButton("全部检查更新", addon_card, FIF.UPDATE)
        self.btn_check_all.clicked.connect(self._check_all_channels)
        top_bar.addWidget(self.btn_check_all)

        self.btn_update_all = PrimaryPushButton("一键全部更新", addon_card, FIF.DOWNLOAD)
        self.btn_update_all.clicked.connect(self._update_all_channels)
        top_bar.addWidget(self.btn_update_all)

        btn_open_cache = PushButton("打开缓存目录", addon_card, FIF.FOLDER)
        btn_open_cache.clicked.connect(self._open_cache_dir)
        top_bar.addWidget(btn_open_cache)
        c_col.addLayout(top_bar)

        self.dl_progress_card = DMDownloadProgressCard(addon_card)
        self.dl_progress_card.cancelled.connect(self._cancel_cloud_download)
        c_col.addWidget(self.dl_progress_card)

        for channel, title in CLOUD_CHANNEL_ROWS:
            row_card = SimpleCardWidget(addon_card)
            r_lay = QHBoxLayout(row_card)
            r_lay.setContentsMargins(14, 10, 14, 10)
            r_lay.setSpacing(10)

            lbl_t = StrongBodyLabel(title, row_card)
            lbl_t.setMinimumWidth(240)
            lbl_t.setWordWrap(True)
            r_lay.addWidget(lbl_t, 2)

            combo_ver = ComboBox(row_card)
            combo_ver.setMinimumWidth(380)
            r_lay.addWidget(combo_ver, 5)

            lbl_st = CaptionLabel("本地就绪", row_card)
            r_lay.addWidget(lbl_st)

            btn_chk = PushButton("检查", row_card)
            btn_chk.clicked.connect(lambda _=False, ch=channel: self._check_channel_online(ch))
            r_lay.addWidget(btn_chk)

            btn_apply = PrimaryPushButton("应用/下载", row_card)
            btn_apply.clicked.connect(lambda _=False, ch=channel: self._apply_or_download_channel(ch, self._cloud_rows[ch]["combo"]))
            r_lay.addWidget(btn_apply)

            btn_imp = PushButton("导入", row_card)
            btn_imp.clicked.connect(lambda _=False, ch=channel: self._import_local_file(ch))
            r_lay.addWidget(btn_imp)

            self._cloud_rows[channel] = {
                "title": title,
                "row_card": row_card,
                "combo": combo_ver,
                "status": lbl_st,
                "btn_chk": btn_chk,
                "btn_apply": btn_apply,
                "btn_imp": btn_imp,
            }
            c_col.addWidget(row_card)

        r3 = QHBoxLayout()
        r3.setSpacing(8)
        btn_reset_builtin = PushButton("清理缓存并恢复随包内置版本", addon_card, FIF.HISTORY)
        btn_reset_builtin.clicked.connect(self._reset_builtin_cache)
        r3.addWidget(btn_reset_builtin)
        r3.addStretch(1)
        c_col.addLayout(r3)

        addon_card.viewLayout.addLayout(c_col)
        lay.addWidget(addon_card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Lifecycle & State Synchronization
    # ------------------------------------------------------------------
    def init_data(self) -> None:
        self._load_vram_prefs()
        self._load_cached_games()
        self._refresh_plugin_assets()
        self._refresh_lecram_rt_status()
        self._refresh_cloud_combos()
        self._refresh_patches_status()

    def on_page_entered(self) -> None:
        was_init = self.is_initialized
        super().on_page_entered()
        if was_init:
            self._load_cached_games()
            self._refresh_patches_status()

    def _on_theme_changed(self, effective_theme: str) -> None:
        if self.is_initialized and hasattr(self, "game_library_widget"):
            try:
                self.game_library_widget.apply_theme(effective_theme == "dark")
            except Exception:
                pass

    def _current_mode(self) -> str:
        return self.card_mode.comboBox.currentData() or "MODE_B"

    def _current_nr_channel(self) -> str:
        arch = self.card_arch.comboBox.currentData() or "auto"
        if arch == "rtx50":
            return "NR_RTX50"
        if arch == "rtx20_30_40":
            return "NR_RTX20_30_40"
        return "NR_RTX50" if self.gpu_info.get("arch") == "rtx50" else "NR_RTX20_30_40"

    def _load_vram_prefs(self) -> None:
        self._syncing_vram = True
        try:
            st = load_nr_vram_settings()
        except Exception:
            st = {"guard": False, "margin": 0}
        try:
            self.sw_vram_guard.setChecked(bool(st.get("guard", False)))
            idx = self.card_vram_margin.comboBox.findData(int(st.get("margin", 0) or 0))
            if idx >= 0:
                self.card_vram_margin.comboBox.setCurrentIndex(idx)
        finally:
            self._syncing_vram = False

    def _on_vram_settings_changed(self, *_) -> None:
        if self._syncing_vram:
            return
        guard = bool(self.sw_vram_guard.isChecked())
        margin = int(self.card_vram_margin.comboBox.currentData() or 0)
        try:
            save_nr_vram_settings(guard, margin)
            if self.selected_game:
                sync_nr_vram_settings(self.selected_game.target_dir, guard, margin)
                self.show_info("显存守卫已更新", f"{'已开启' if guard else '已关闭'}（余量 {margin}%），重启游戏生效。")
        except Exception:
            pass

    def _load_cached_games(self) -> None:
        try:
            cached, last_exe = GameCacheManager.get_cached_games()
            self.games_list = cached or []
            GameCacheManager.reconcile_patch_state(self.games_list)

            self.combo_games.blockSignals(True)
            self.combo_games.clear()
            target_idx = 0
            for i, g in enumerate(self.games_list):
                tag = f"[{g.source}] " if g.source else ""
                self.combo_games.addItem(f"{tag}{g.name} - {g.exe_name}", userData=g)
                if last_exe and g.exe_path.lower() == last_exe.lower():
                    target_idx = i
            if self.games_list:
                self.combo_games.setCurrentIndex(target_idx)
                self.selected_game = self.games_list[target_idx]
            else:
                self.combo_games.addItem("暂未扫描到游戏，请点击「重新扫描」或「添加游戏」", userData=None)
                self.selected_game = None
            self.combo_games.blockSignals(False)

            if hasattr(self, "game_library_widget"):
                sel_exe = self.selected_game.exe_path if self.selected_game else None
                self.game_library_widget.set_games(self.games_list, sel_exe)
            self._refresh_selected_game_status()
        except Exception as exc:
            self.show_warning("读取游戏库失败", str(exc))

    def _on_game_combo_changed(self, idx: int) -> None:
        data = self.combo_games.itemData(idx)
        if data is not None and hasattr(data, "exe_path"):
            self.selected_game = data
            GameCacheManager.save_last_selected(data.exe_path)
            if hasattr(self, "game_library_widget"):
                self.game_library_widget.set_selected_game(data.exe_path)
            self._refresh_selected_game_status()
            self._refresh_patches_status()

    def _on_library_game_clicked(self, game: GameInfo) -> None:
        for i in range(self.combo_games.count()):
            item = self.combo_games.itemData(i)
            if item and getattr(item, "exe_path", "").lower() == game.exe_path.lower():
                self.combo_games.setCurrentIndex(i)
                break
        self._open_game_detail(game)

    def _open_game_detail(self, game: Optional[GameInfo]) -> None:
        target = game or self.selected_game
        if not target:
            self.show_warning("未选择游戏", "请先选择一款目标游戏。")
            return
        dlg = GameDetailInjectDialog(
            game=target,
            is_dark=isDarkTheme(),
            focus_section="dlss5",
            dlss5_source_dir=self.active_source_dir,
            on_open_rhi=lambda _g: self._launch_rhi(),
            parent=self.window() or self,
        )
        dlg.game_changed.connect(lambda _g: self._load_cached_games())
        dlg.exec()

    def _refresh_selected_game_status(self) -> None:
        while self.status_badge_holder.count():
            item = self.status_badge_holder.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self.selected_game:
            self.status_badge_holder.addWidget(InfoBadge.info("未选择", self.view))
            self.lbl_game_status_detail.setText("请在游戏库或下拉列表中选择目标游戏。")
            self.btn_apply_hook.setEnabled(False)
            return

        stat = check_game_dlss5_status(self.selected_game.target_dir)
        badge_txt = stat.get("mode_status_display", "未注入")
        if stat.get("is_injected"):
            self.status_badge_holder.addWidget(InfoBadge.success(badge_txt, self.view))
        else:
            self.status_badge_holder.addWidget(InfoBadge.info(badge_txt, self.view))

        reshade_s = f"已就绪 ({stat.get('active_proxy') or 'dxgi.dll'})" if stat.get("has_reshade") else "未检测到"
        addon_s = ", ".join(stat.get("addon_names") or []) if stat.get("has_addon") else "未检测到"
        rt_s = f"已就绪 ({stat.get('runtime_size_mb')} MB)" if stat.get("has_runtime") else "未检测到"
        hook_s = stat.get("hook_point_label", "未就绪") if stat.get("is_injected") else "注入时生效"
        self.lbl_game_status_detail.setText(
            f"目录：{self.selected_game.target_dir}\n"
            f"ReShade 底座：{reshade_s}  |  扩展插件：{addon_s}\n"
            f"神经重构模型：{rt_s}  |  挂钩阶段：{hook_s}"
        )

        # Sync mode & hook combos
        det_mode = stat.get("detected_mode")
        if det_mode in ("MODE_A", "MODE_B", "MODE_C"):
            idx_m = self.card_mode.comboBox.findData(det_mode)
            if idx_m >= 0:
                self.card_mode.comboBox.blockSignals(True)
                self.card_mode.comboBox.setCurrentIndex(idx_m)
                self.card_mode.comboBox.blockSignals(False)
        self.sw_lecram_fg.setVisible(self._current_mode() == "MODE_B")
        self.card_lecram_rt.setVisible(self._current_mode() == "MODE_B")

        cur_hook = stat.get("hook_point", "0")
        idx_h = self.combo_hook_point.findData(cur_hook)
        if idx_h >= 0:
            self.combo_hook_point.setCurrentIndex(idx_h)
        self.btn_apply_hook.setEnabled(
            bool(stat.get("is_injected") or (Path(self.selected_game.target_dir) / "ReShade.ini").exists())
        )
        self._update_proxy_description()
        self._update_inject_btn_label()

    def _on_mode_changed(self, *_) -> None:
        is_b = self._current_mode() == "MODE_B"
        self.sw_lecram_fg.setVisible(is_b)
        self.card_lecram_rt.setVisible(is_b)
        self._refresh_plugin_assets()
        self._refresh_cloud_combos()

    def _on_proxy_changed(self, *_) -> None:
        self._update_proxy_description()
        self._update_inject_btn_label()

    def _update_proxy_description(self) -> None:
        key = self.card_proxy.comboBox.currentData() or "auto"
        rec_note = ""
        if self.selected_game and os.path.isdir(self.selected_game.target_dir):
            _, reason, _ = detect_game_render_api(self.selected_game.target_dir)
            if reason:
                rec_note = f"（实机探测：{reason}）"
        desc_map = {
            "auto": f"智能推荐：普通 DX12 用 dxgi.dll，ACE 二游用 d3d12.dll，已装 OptiScaler 自动链式挂载{rec_note}",
            "dxgi.dll": "标准通用挂载，适合绝大多数单机 DX11/DX12 3A 大作",
            "d3d12.dll": "进程隔离双擎加固，原生载入避开 ACE 拦截",
            "d3d11.dll": "强制通过 DX11 接口挂载 ReShade",
            "ReShade64.dll": "零系统 DLL 落地，窗口建立后延时动态注入",
        }
        self.card_proxy.setContent(desc_map.get(key, desc_map["auto"]))

    def _update_inject_btn_label(self) -> None:
        if self.monitor_worker and self.monitor_worker.isRunning():
            self.btn_inject_top.setText("停止启动监听")
            return
        key = self.card_proxy.comboBox.currentData() or "auto"
        is_delay = (key == "ReShade64.dll")
        if key == "auto" and self.selected_game and os.path.isdir(self.selected_game.target_dir):
            rec_proxy, _, _ = detect_game_render_api(self.selected_game.target_dir)
            if rec_proxy == "ReShade64.dll":
                is_delay = True
        self.btn_inject_top.setText("注入并开启监听" if is_delay else "一键注入 DLSS 5")

    def _refresh_plugin_assets(self) -> None:
        assets = scan_plugin_source_assets(self.active_source_dir, mode=self._current_mode())
        self.edit_src_dir.setText(str(assets.get("source_dir", self.active_source_dir)))
        parts = [
            f"渲染底座 dxgi.dll：{'已就绪 (' + str(assets['dxgi_size_mb']) + ' MB)' if assets.get('dxgi_path') else '缺失'}",
            f"模式 A (SF PLUS)：{assets.get('mode_a_version', '就绪') if assets.get('mode_a_path') else '缺失'}",
            f"模式 B (DLSS5 NR)：{assets.get('mode_b_version', '就绪') if assets.get('mode_b_path') else '缺失'}",
            f"模式 C (GITC Uplift)：{assets.get('mode_c_version', '就绪') if assets.get('mode_c_exists') else '缺失'}",
            f"RTX 50 模型：{assets.get('nr_50_version', '就绪') if assets.get('nr_50_path') else '未检测到'}  |  "
            f"RTX 20/30/40 模型：{assets.get('nr_20_30_40_version', '就绪') if assets.get('nr_20_30_40_path') else '未检测到'}",
        ]
        self.lbl_assets_info.setText("\n".join(parts))

    def _browse_source_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择 DLSS 5 插件源目录", str(self.active_source_dir))
        if d and os.path.isdir(d):
            self.active_source_dir = Path(d)
            self._refresh_plugin_assets()

    # ------------------------------------------------------------------
    # Actions: Scan, Add, Inject, Restore, Offline Hook, Patches
    # ------------------------------------------------------------------
    def _trigger_scan(self) -> None:
        self._show_state_tip("正在扫描游戏库", "正在扫描 Steam / Epic / WeGame 及本地游戏目录...")

        def _worker():
            try:
                games = self.scanner.scan_games()
                self._signals.scan_done.emit(games or [])
            except Exception:
                self._signals.scan_done.emit([])

        threading.Thread(target=_worker, daemon=True).start()

    def _on_scan_done(self, games: list) -> None:
        self._finish_state_tip("扫描完成", f"识别到 {len(games)} 款游戏")
        if games:
            GameCacheManager.save_cache(
                last_selected_exe=self.selected_game.exe_path if self.selected_game else None,
                scanned_games=games,
            )
            self._load_cached_games()
            self.show_success("游戏库已更新", f"识别到 {len(games)} 款游戏，已与多帧生成模块同步。")

    def _add_custom_game_action(self, initial_path: Optional[str] = None) -> None:
        from common.add_game_dialog import AddGameDialog
        dlg = AddGameDialog(is_dark=isDarkTheme(), initial_path=initial_path, parent=self.window() or self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_exe_path:
            self._add_game_by_path(dlg.selected_exe_path, custom_name=dlg.selected_game_name or None)

    def _add_from_process_action(self) -> None:
        from common.process_picker_dialog import RunningProcessPickerDialog
        dlg = RunningProcessPickerDialog(self.window() or self, is_dark=isDarkTheme())
        if dlg.exec() == QDialog.DialogCode.Accepted:
            p = dlg.selected_path()
            if p and os.path.exists(p):
                self._add_game_by_path(p)

    def _add_game_by_path(self, fp: str, custom_name: Optional[str] = None) -> None:
        info = self.scanner.get_game_info_from_exe(fp)
        if not info:
            self.show_warning("识别失败", "所选文件不是有效的游戏主程序。")
            return
        if custom_name:
            info.name = custom_name
        GameCacheManager.add_custom_game(info)
        self._load_cached_games()
        self.show_success("已添加游戏", info.name)

    def _open_game_dir(self) -> None:
        if self.selected_game and os.path.exists(self.selected_game.target_dir):
            try:
                os.startfile(self.selected_game.target_dir)
            except Exception as exc:
                self.show_error("打开失败", str(exc))

    def _launch_rhi(self) -> None:
        if not self.selected_game:
            self.show_warning("未选择游戏", "请先选择目标游戏。")
            return
        self.rhi.ensure_rhi_chinese_templates()
        QApplication.clipboard().setText(self.selected_game.exe_path)
        try:
            from apps.app2_mfg.gui_qt import ModernRHIGuideDialog
            dlg = ModernRHIGuideDialog(self.window() or self, game_info=self.selected_game, rhi_installer=self.rhi, is_dark=isDarkTheme())
            dlg.exec()
        except Exception:
            ok, msg = self.rhi.launch_rhi()
            if not ok:
                self.show_warning("启动 RHI 失败", msg)

    def _on_inject_clicked(self) -> None:
        # Cancel active delayed monitor if running
        if self.monitor_worker and self.monitor_worker.isRunning():
            self.monitor_worker.stop()
            self.monitor_worker.wait(1500)
            self.monitor_worker = None
            self._update_inject_btn_label()
            self.show_info("已停止监听", "已停止 DLSS 5 延时启动监听。")
            return

        if not self.selected_game:
            self.show_warning("未选择游戏", "请先在游戏库或下拉框中选择要注入的目标游戏。")
            return

        # Anti-cheat warning
        try:
            from common.anti_cheat import detect_anti_cheat, anti_cheat_warning_text
            hit = detect_anti_cheat(
                self.selected_game.name,
                self.selected_game.exe_path,
                self.selected_game.target_dir,
            )
            if hit and not self.confirm_action("反作弊游戏警告", anti_cheat_warning_text(hit), yes_text="强制继续", cancel_text="取消"):
                return
        except Exception:
            pass

        vram_warn = detect_vram_overcommit()
        if vram_warn:
            self.show_warning("显存伪装提醒", vram_warn, duration=7000)

        mode = self._current_mode()
        proxy = self.card_proxy.comboBox.currentData() or "auto"
        arch = self.card_arch.comboBox.currentData() or "auto"
        hook = self.combo_hook_point.currentData() or "0"
        nr_guard = bool(self.sw_vram_guard.isChecked())
        nr_margin = int(self.card_vram_margin.comboBox.currentData() or 0)
        lecram_fg = bool(self.sw_lecram_fg.isChecked()) if mode == "MODE_B" else None
        target_dir = self.selected_game.target_dir
        src_dir = str(self.active_source_dir)

        self.btn_inject_top.setEnabled(False)
        self._show_state_tip("正在注入 DLSS 5 插件", f"正在为 {self.selected_game.name} 部署神经重构组件与 PE 依赖检查...")

        def _worker():
            ok, msg = DLSS5Injector.inject(
                target_dir=target_dir,
                source_dir=src_dir,
                arch_choice=arch,
                hook_point=hook,
                mode=mode,
                proxy_choice=proxy,
                nr_vram_guard=nr_guard,
                nr_vram_margin=nr_margin,
                mode_b_variant="v15.1",
                lecram_builtin_fg=lecram_fg,
            )
            need_rt = bool(ok and mode == "MODE_B" and lecram_fg and not check_lecram_fg_runtime_status().get("ready"))
            self._signals.inject_done.emit(ok, msg, mode, need_rt)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_inject_done(self, ok: bool, msg: str, mode: str, need_rt: bool) -> None:
        self.btn_inject_top.setEnabled(True)
        self._finish_state_tip("注入成功" if ok else "注入失败", msg[:90])
        self._load_cached_games()
        self._refresh_patches_status()
        if not ok:
            self.show_error("注入失败", msg)
            return

        if need_rt and self.confirm_action(
            "补齐 Lecram 内置多帧生成运行库",
            "检测到开启了 Lecram 内置多帧生成，但本机尚未安装 Streamline 2.14.16 + DLSS-G 运行库。\n是否立即自动补齐？",
            yes_text="立即补齐",
            cancel_text="稍后",
        ):
            self._prepare_lecram_rt()

        # Check if delayed monitor should start
        if self.selected_game:
            stat = check_game_dlss5_status(self.selected_game.target_dir)
            actual_proxy = stat.get("active_proxy") or (self.card_proxy.comboBox.currentData() or "auto")
            if str(actual_proxy).lower() == "reshade64.dll":
                rs_path = str(Path(self.selected_game.target_dir) / "ReShade64.dll")
                self.monitor_worker = _DelayedMonitorWorker(self.selected_game.exe_name, rs_path, parent=self)
                self.monitor_worker.sig_status.connect(lambda m: self.show_info("延时挂载监听", m))
                self.monitor_worker.sig_finished.connect(self._on_delayed_monitor_done)
                self.monitor_worker.start()
                self._update_inject_btn_label()
                self.show_info("启动监听已激活", f"请启动 {self.selected_game.name}，工具箱将自动延时挂载 ReShade64.dll。")
                return

        self.show_success("DLSS 5 注入成功", msg)

    def _on_delayed_monitor_done(self, ok: bool, msg: str) -> None:
        self.monitor_worker = None
        self._update_inject_btn_label()
        self._refresh_selected_game_status()
        (self.show_success if ok else self.show_warning)("延时挂载结果", msg)

    def _on_restore_clicked(self) -> None:
        if self.monitor_worker and self.monitor_worker.isRunning():
            self.monitor_worker.stop()
            self.monitor_worker.wait(1500)
            self.monitor_worker = None
            self._update_inject_btn_label()

        if not self.selected_game:
            self.show_warning("未选择游戏", "请先选择要卸载还原的目标游戏。")
            return
        if not self.confirm_action(
            "确认卸载与无损还原",
            f"确定要从【{self.selected_game.name}】目录卸载 DLSS 5 插件并还原原始文件吗？\n\n目录：{self.selected_game.target_dir}",
            yes_text="立即卸载还原",
            cancel_text="取消",
        ):
            return

        target_dir = self.selected_game.target_dir
        self.btn_restore_top.setEnabled(False)
        self._show_state_tip("正在卸载与无损还原", f"正在清理 {self.selected_game.name} 的 DLSS 5 文件...")

        def _worker():
            ok, msg = DLSS5Injector.restore(target_dir)
            self._signals.restore_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_restore_done(self, ok: bool, msg: str) -> None:
        self.btn_restore_top.setEnabled(True)
        self._finish_state_tip("还原完成" if ok else "还原提示", msg[:90])
        self._load_cached_games()
        self._refresh_patches_status()
        (self.show_success if ok else self.show_warning)("卸载与还原", msg)

    def _apply_hook_offline(self) -> None:
        if not self.selected_game:
            self.show_warning("未选择游戏", "请先选择目标游戏。")
            return
        hook = self.combo_hook_point.currentData() or "0"
        ok, msg = DLSS5Injector.apply_hook_point(self.selected_game.target_dir, hook)
        self._refresh_selected_game_status()
        (self.show_success if ok else self.show_error)("离线挂钩模式", msg)

    # ------------------------------------------------------------------
    # Lecram Runtime & Compatibility Patches
    # ------------------------------------------------------------------
    def _refresh_lecram_rt_status(self) -> None:
        st = check_lecram_fg_runtime_status()
        if st.get("ready"):
            self.card_lecram_rt.setContent("已就绪（Streamline 2.14.16 + DLSS-G + DLSS 运行库完整）")
        else:
            miss = ", ".join(st.get("missing_streamline", [])[:3])
            self.card_lecram_rt.setContent(f"缺少内置多帧生成依赖 ({miss or 'Streamline'})，点击右侧一键补齐")

    def _prepare_lecram_rt(self) -> None:
        if self._lecram_cancel_token is not None:
            self._cancel_lecram_rt()
            return
        if self.sub_stack.currentWidget() is not self._sub_pages.get("inject"):
            self._switch_tab("inject")
        token = DownloadCancelToken()
        self._lecram_cancel_token = token
        self.card_lecram_rt.button.setText("取消下载")
        self.card_lecram_rt.setContent("正在下载 Streamline 2.14.16 + DLSS-G 运行库...")
        self.lecram_dl_card.start_task("补齐 Lecram 内置多帧生成运行库", "正在检查缺失组件...")
        prefix = self._get_mirror_prefix()
        tracker = DownloadSpeedTracker()

        def _worker():
            def _prog(label: str, dl: int, total: int):
                spd = tracker.update(dl, total)
                if spd is not None:
                    self._signals.lecram_rt_progress.emit(label, dl, total, spd)

            ok, msg = call_with_optional_cancel(
                ensure_lecram_fg_runtime,
                mirror_prefix=prefix,
                progress_cb=_prog,
                cancel_check=token,
            )
            self._signals.lecram_rt_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _cancel_lecram_rt(self) -> None:
        token = self._lecram_cancel_token
        if token is not None and not token.is_cancelled:
            token.cancel()
            self.lecram_dl_card.mark_cancelling()
            self.card_lecram_rt.button.setEnabled(False)
            self.card_lecram_rt.button.setText("取消中...")

    def _on_lecram_rt_progress(self, label: str, dl: int, total: int, speed: float) -> None:
        if self._lecram_cancel_token is None:
            return
        self.lecram_dl_card.set_progress(dl, total, speed, stage=f"正在下载 {label}")
        if total > 0:
            pct = int(min(100, (dl * 100) / total))
            self.card_lecram_rt.setContent(f"正在下载 {label}: {pct}% · {format_speed_text(speed)}")
        else:
            self.card_lecram_rt.setContent(f"正在下载 {label}: {dl / 1048576:.1f} MB · {format_speed_text(speed)}")

    def _on_lecram_rt_done(self, ok: bool, msg: str) -> None:
        self._lecram_cancel_token = None
        self.lecram_dl_card.finish_task(hide=True)
        self.card_lecram_rt.button.setEnabled(True)
        self.card_lecram_rt.button.setText("一键补齐运行库")
        self._refresh_lecram_rt_status()
        if msg == CANCELLED_ERROR_MSG:
            self.show_info("已取消下载", "已取消补齐 Lecram 内置多帧生成运行库。")
        else:
            (self.show_success if ok else self.show_warning)("Lecram 运行库", msg)

    def _refresh_patches_status(self) -> None:
        if not hasattr(self, "card_patch_gta5"):
            return
        td = self.selected_game.target_dir if self.selected_game else ""
        exe = self.selected_game.exe_name if self.selected_game else ""
        if td and os.path.isdir(td):
            det = detect_re_engine_game(td, exe)
            st_ref = get_reframework_status(td)
            if det.get("game_id"):
                idx = self.combo_refw.findData(det["game_id"])
                if idx >= 0:
                    self.combo_refw.setCurrentIndex(idx)
            self.btn_refw_uninstall.setEnabled(bool(st_ref.get("installed")))
            self.lbl_refw_hint.setText(
                f"REFramework 状态：{'已安装 (' + (st_ref.get('game_name') or 'dinput8.dll') + ')' if st_ref.get('installed') else '未安装'}"
            )

            has_gta5 = get_file_patch_status(td, "gta5-reshade-redtext")
            self.card_patch_gta5.button.setText("卸载还原" if has_gta5 else "一键安装")
            self.card_patch_gta5.setContent("当前状态：已安装" if has_gta5 else "解决目录权限受限导致插件红字报错")

            has_ace = bool(get_ace_sign_status(td).get("signed"))
            self.card_patch_ace.button.setText("还原未签名" if has_ace else "立即签名")
            self.card_patch_ace.setContent("当前状态：已签名" if has_ace else "为当前目录代理 DLL 补全受信任自签数字签名")

            has_fh6 = get_file_patch_status(td, "fh6-reshade-crash")
            self.card_patch_fh6.button.setText("卸载还原" if has_fh6 else "一键安装")
            self.card_patch_fh6.setContent("当前状态：已安装" if has_fh6 else "仅限 steamclient64.rne 离线版使用")
        else:
            self.btn_refw_uninstall.setEnabled(False)
            self.card_patch_gta5.button.setText("一键安装")
            self.card_patch_ace.button.setText("立即签名")
            self.card_patch_fh6.button.setText("一键安装")

    def _install_reframework(self) -> None:
        if self._refw_cancel_token is not None:
            self._cancel_refw_download()
            return
        if not self.selected_game:
            self.show_warning("未选择游戏", "请先选择目标游戏。")
            return
        gid = self.combo_refw.currentData()
        if not gid:
            self.show_warning("请选择游戏型号", "请在下拉框中选择对应的卡普空 RE 引擎游戏。")
            return
        token = DownloadCancelToken()
        self._refw_cancel_token = token
        self.btn_refw_install.setText("取消下载")
        td = self.selected_game.target_dir
        prefix = self._get_mirror_prefix()
        game_label = self.combo_refw.currentText()
        self.refw_dl_card.start_task("下载并安装 REFramework", f"目标：{game_label}")
        tracker = DownloadSpeedTracker()

        def _worker():
            def _prog(dl: int, total: int):
                spd = tracker.update(dl, total)
                if spd is not None:
                    self._signals.refw_progress.emit(dl, total, spd)

            ok, msg = call_with_optional_cancel(
                install_reframework,
                td, gid, mirror_prefix=prefix, progress_cb=_prog, cancel_check=token,
            )
            self._signals.refw_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _cancel_refw_download(self) -> None:
        token = self._refw_cancel_token
        if token is not None and not token.is_cancelled:
            token.cancel()
            self.refw_dl_card.mark_cancelling()
            self.btn_refw_install.setEnabled(False)
            self.btn_refw_install.setText("取消中...")

    def _on_refw_progress(self, dl: int, total: int, speed: float) -> None:
        if self._refw_cancel_token is None:
            return
        self.refw_dl_card.set_progress(dl, total, speed)
        if total > 0:
            pct = int(min(100, (dl * 100) / total))
            self.lbl_refw_hint.setText(f"REFramework 下载中：{pct}% · 速度 {format_speed_text(speed)}")
        else:
            self.lbl_refw_hint.setText(f"REFramework 下载中：{dl / 1048576:.1f} MB · 速度 {format_speed_text(speed)}")

    def _on_refw_done(self, ok: bool, msg: str) -> None:
        self._refw_cancel_token = None
        self.refw_dl_card.finish_task(hide=True)
        self.btn_refw_install.setEnabled(True)
        self.btn_refw_install.setText("安装 REFramework")
        self._refresh_patches_status()
        if msg == CANCELLED_ERROR_MSG:
            self.show_info("已取消下载", "已取消安装 REFramework。")
        else:
            (self.show_success if ok else self.show_warning)("REFramework", msg)

    def _uninstall_reframework(self) -> None:
        if not self.selected_game:
            return
        ok, msg = uninstall_reframework(self.selected_game.target_dir)
        self._refresh_patches_status()
        (self.show_success if ok else self.show_warning)("REFramework 卸载", msg)

    def _toggle_gta5_patch(self) -> None:
        if not self.selected_game:
            self.show_warning("未选择游戏", "请先选择目标游戏。")
            return
        td = self.selected_game.target_dir
        ok, msg = uninstall_file_patch(td, "gta5-reshade-redtext") if get_file_patch_status(td, "gta5-reshade-redtext") else install_file_patch(td, "gta5-reshade-redtext")
        self._refresh_patches_status()
        (self.show_success if ok else self.show_warning)("GTA5 补丁", msg)

    def _toggle_ace_sign(self) -> None:
        if not self.selected_game:
            self.show_warning("未选择游戏", "请先选择目标游戏。")
            return
        td = self.selected_game.target_dir
        ok, msg = restore_signed_proxy_dlls(td, remove_cert=False) if get_ace_sign_status(td).get("signed") else sign_proxy_dlls_for_ace(td)
        self._refresh_patches_status()
        (self.show_success if ok else self.show_warning)("ACE 数字签名补丁", msg)

    def _toggle_fh6_patch(self) -> None:
        if not self.selected_game:
            self.show_warning("未选择游戏", "请先选择目标游戏。")
            return
        td = self.selected_game.target_dir
        if get_file_patch_status(td, "fh6-reshade-crash"):
            ok, msg = uninstall_file_patch(td, "fh6-reshade-crash")
        else:
            if not has_rne_steamclient(td) and not self.confirm_action(
                "检测到可能为 Steam 正版环境",
                "当前目录未检测到 steamclient64.rne，在 Steam 正版中安装此补丁会导致启动闪退！确定强制安装吗？",
                yes_text="强制安装",
                cancel_text="取消",
            ):
                return
            ok, msg = install_file_patch(td, "fh6-reshade-crash")
        self._refresh_patches_status()
        (self.show_success if ok else self.show_warning)("地平线 6 补丁", msg)

    # ------------------------------------------------------------------
    # Cloud Updater & Mirror Speedtest
    # ------------------------------------------------------------------
    def _get_mirror_prefix(self) -> str:
        cur_id = self.card_mirror.comboBox.currentData() if hasattr(self, "card_mirror") else "auto"
        target_id = self.best_mirror_id if cur_id == "auto" else cur_id
        for m in MIRROR_SOURCES:
            if m["id"] == target_id:
                return m["prefix"]
        return ""

    def start_mirror_speed_test(self) -> None:
        if self.speed_test_worker is not None and self.speed_test_worker.isRunning():
            return
        self.card_speed.button.setEnabled(False)
        self.card_speed.setContent("正在并发测速全部镜像源...")
        test_url = "https://github.com/RankFTW/RHI/releases/download/RHI-2.8.7/RHI-Setup.exe"
        self.speed_test_worker = MirrorSpeedTestWorker(MIRROR_SOURCES, test_url)
        self.speed_test_worker.finished.connect(self._on_speedtest_done)
        self.speed_test_worker.start()

    def _on_speedtest_done(self, results: dict, best_id: str) -> None:
        self.card_speed.button.setEnabled(True)
        self.mirror_speed_results = results or {}
        if best_id:
            self.best_mirror_id = best_id
        lat = self.mirror_speed_results.get(best_id, {}).get("latency", 0)
        self.card_speed.setContent(f"已优选最快节点：{best_id} ({lat} ms)")
        self.show_success("测速完成", f"已锁定最快节点：{best_id} ({lat} ms)")

    def _populate_channel(self, channel: str, combo: ComboBox) -> None:
        local_data = self.model_updater.get_local_versions(channel)
        local_items = local_data.get("versions", [])
        active_tag = local_data.get("active_tag", "builtin")
        local_tags = {it["tag"] for it in local_items}
        remote_items = self._remote_catalogs.get(channel, [])

        combo.blockSignals(True)
        combo.clear()
        for it in local_items:
            mark = " [当前]" if it.get("is_active") else ""
            combo.addItem(f"[本地] {it['label']}{mark}", userData={"kind": "local", "tag": it["tag"]})
        for rel in remote_items:
            tag = rel.get("tag_name", "")
            if tag in local_tags:
                continue
            combo.addItem(f"[云端] {tag}", userData={"kind": "remote", "tag": tag, "release": rel})
        for idx in range(combo.count()):
            d = combo.itemData(idx)
            if isinstance(d, dict) and d.get("tag") == active_tag:
                combo.setCurrentIndex(idx)
                break
        combo.blockSignals(False)

    def _refresh_cloud_combos(self) -> None:
        if not self._cloud_rows:
            return
        for channel, row in self._cloud_rows.items():
            self._populate_channel(channel, row["combo"])

    def _check_channel_online(self, channel: str) -> None:
        prefix = self._get_mirror_prefix()
        self._show_state_tip("正在检查云端版本", f"通道：{channel}")

        def _worker():
            ok, rels, err = self.model_updater.fetch_available_releases(channel, mirror_prefix=prefix, max_results=12)
            self._signals.catalog_ready.emit(channel, ok, rels, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_catalog_ready(self, channel: str, ok: bool, rels: list, err: str) -> None:
        self._finish_state_tip("检查完成" if ok else "检查失败", f"找到 {len(rels)} 个版本" if ok else err[:80])
        row = self._cloud_rows.get(channel)
        if ok:
            self._remote_catalogs[channel] = rels
            self._refresh_cloud_combos()
            if row is not None:
                newest = rels[0] if rels else {}
                row["status"].setText(f"新版 {newest.get('tag_name')}" if newest.get("is_newer") else "已是最新")
            if not self._batch_running:
                self.show_success("云端版本已刷新", f"{channel} 共检索到 {len(rels)} 个版本。")
        else:
            if row is not None:
                row["status"].setText("离线/失败")
            if not self._batch_running:
                self.show_warning("检查更新失败", err or "网络连接超时")

    def _is_cloud_downloading(self) -> bool:
        return bool(self._batch_running or self._active_single_channel is not None)

    def _cancel_cloud_download(self) -> None:
        token = self._active_cancel_token
        if token is not None and not token.is_cancelled:
            token.cancel()
            if hasattr(self, "dl_progress_card"):
                self.dl_progress_card.mark_cancelling()
            if self._active_single_channel and self._active_single_channel in self._cloud_rows:
                row = self._cloud_rows[self._active_single_channel]
                row["btn_apply"].setEnabled(False)
                row["btn_apply"].setText("取消中...")
                row["status"].setText("正在取消...")

    def _apply_or_download_channel(self, channel: str, combo: ComboBox) -> None:
        if self._active_single_channel == channel:
            self._cancel_cloud_download()
            return
        if self._is_cloud_downloading():
            self.show_info("下载进行中", "当前已有云端组件正在更新，请等待完成或先取消。")
            return
        data = combo.currentData()
        if not isinstance(data, dict):
            self._check_channel_online(channel)
            return
        if data.get("kind") == "local":
            ok, msg = self.model_updater.set_active_version(channel, data["tag"])
            self._sync_after_component_change()
            (self.show_success if ok else self.show_warning)("版本切换", msg)
            return

        rel = data.get("release") or {}
        tag = rel.get("tag_name", "")
        row = self._cloud_rows.get(channel)
        title = row["title"] if row else channel
        token = DownloadCancelToken()
        self._active_cancel_token = token
        self._active_single_channel = channel
        self._set_batch_enabled(False, active_single_channel=channel)
        if row is not None:
            row["status"].setText("连接中...")
        self.dl_progress_card.start_task(f"正在更新 {title}", f"目标版本：{tag}")
        prefix = self._get_mirror_prefix()
        tracker = DownloadSpeedTracker()

        def _dl():
            def _prog(dl: int, total: int):
                spd = tracker.update(dl, total)
                if spd is not None:
                    self._signals.download_progress.emit(channel, dl, total, spd)

            ok, msg = call_with_optional_cancel(
                self.model_updater.download_and_activate,
                channel, rel, mirror_prefix=prefix, progress_cb=_prog, cancel_check=token,
            )
            self._signals.download_done.emit(channel, ok, msg)

        threading.Thread(target=_dl, daemon=True).start()

    def _on_cloud_download_progress(self, channel: str, dl: int, total: int, speed: float) -> None:
        if self._active_single_channel != channel:
            return
        self.dl_progress_card.set_progress(dl, total, speed)
        row = self._cloud_rows.get(channel)
        if row is not None:
            if total > 0:
                pct = int(min(100, (dl * 100) / total))
                row["status"].setText(f"{pct}% · {format_speed_text(speed)}")
            else:
                row["status"].setText(f"{dl / 1048576:.1f} MB · {format_speed_text(speed)}")

    def _on_download_done(self, channel: str, ok: bool, msg: str) -> None:
        self._active_single_channel = None
        self._active_cancel_token = None
        self.dl_progress_card.finish_task(hide=True)
        self._set_batch_enabled(True)
        row = self._cloud_rows.get(channel)
        cancelled = (msg == CANCELLED_ERROR_MSG)
        if row is not None:
            row["btn_apply"].setText("应用/下载")
            row["btn_apply"].setEnabled(True)
            row["status"].setText("已取消" if cancelled else ("已激活" if ok else "下载失败"))
        self._sync_after_component_change()
        if cancelled:
            self.show_info("已取消下载", f"已取消更新 {row['title'] if row else channel}。")
        else:
            (self.show_success if ok else self.show_error)("在线升级", msg)

    def _sync_after_component_change(self) -> None:
        """Sync updated base/model versions to the inject tab and the shared game library."""
        self._refresh_plugin_assets()
        self._refresh_cloud_combos()
        try:
            self._refresh_patches_status()
            self._load_cached_games()
        except Exception:
            pass

    def _open_cache_dir(self) -> None:
        try:
            cache_dir = Path(self.model_updater.cache_dir)
            cache_dir.mkdir(parents=True, exist_ok=True)
            os.startfile(str(cache_dir))
        except Exception as exc:
            self.show_error("打开失败", str(exc))

    def _set_batch_enabled(self, enabled: bool, active_single_channel: Optional[str] = None) -> None:
        self.btn_check_all.setEnabled(enabled)
        self.btn_update_all.setEnabled(enabled)
        for ch, row in self._cloud_rows.items():
            row["btn_chk"].setEnabled(enabled)
            row["btn_imp"].setEnabled(enabled)
            if active_single_channel is not None and ch == active_single_channel:
                row["btn_apply"].setEnabled(True)
                row["btn_apply"].setText("取消")
            else:
                row["btn_apply"].setEnabled(enabled)
                if enabled:
                    row["btn_apply"].setText("应用/下载")

    def _check_all_channels(self) -> None:
        prefix = self._get_mirror_prefix()
        self._show_state_tip("正在检查全部云端版本", "3 个底座 + 2 个架构模型并发检查中...")

        def _one(ch):
            ok, rels, err = self.model_updater.fetch_available_releases(ch, mirror_prefix=prefix, max_results=12)
            self._signals.catalog_ready.emit(ch, ok, rels, err)

        for ch, _t in CLOUD_CHANNEL_ROWS:
            threading.Thread(target=_one, args=(ch,), daemon=True).start()

    def _update_all_channels(self) -> None:
        if self._is_cloud_downloading():
            return
        token = DownloadCancelToken()
        self._active_cancel_token = token
        self._batch_running = True
        self._set_batch_enabled(False)
        self.dl_progress_card.start_task("一键全部更新", "正在检查云端最新版本...")
        prefix = self._get_mirror_prefix()
        cache = {k: list(v) for k, v in self._remote_catalogs.items()}
        channel_titles = dict(CLOUD_CHANNEL_ROWS)

        def _worker():
            from concurrent.futures import ThreadPoolExecutor
            ok_n = skip_n = fail_n = 0
            failed: list = []
            cancelled = False
            try:
                channels = [ch for ch, _t in CLOUD_CHANNEL_ROWS]
                missing = [ch for ch in channels if ch not in cache]

                def _fetch(ch):
                    if token.is_cancelled:
                        return ch, (False, [], CANCELLED_ERROR_MSG)
                    self._signals.batch_progress.emit(f"检查云端版本：{channel_titles.get(ch, ch)}")
                    return ch, self.model_updater.fetch_available_releases(ch, mirror_prefix=prefix, max_results=12)

                if missing and not token.is_cancelled:
                    with ThreadPoolExecutor(max_workers=min(5, len(missing))) as ex:
                        for ch, (ok, rels, _err) in ex.map(_fetch, missing):
                            if ok:
                                cache[ch] = rels

                if token.is_cancelled:
                    cancelled = True
                else:
                    todo: list = []
                    for ch in channels:
                        rels = cache.get(ch)
                        if not rels:
                            fail_n += 1
                            failed.append(ch)
                            continue
                        local = self.model_updater.get_local_versions(ch)
                        has_local = bool(local.get("versions"))
                        newest = rels[0]
                        if has_local and not newest.get("is_newer"):
                            skip_n += 1
                            continue
                        todo.append((ch, channel_titles.get(ch, ch), newest))

                    total_steps = len(todo)
                    for step_idx, (ch, ch_title, newest) in enumerate(todo, start=1):
                        if token.is_cancelled:
                            cancelled = True
                            break
                        tag = newest.get("tag_name", "")
                        stage = f"({step_idx}/{total_steps}) 正在更新 {ch_title} → {tag}"
                        self._signals.batch_dl_progress.emit(ch, step_idx, total_steps, stage, 0, 0, 0.0)
                        tracker = DownloadSpeedTracker()

                        def _prog(dl: int, total: int, _ch=ch, _idx=step_idx, _tot=total_steps, _stg=stage, _trk=tracker):
                            spd = _trk.update(dl, total)
                            if spd is not None:
                                self._signals.batch_dl_progress.emit(_ch, _idx, _tot, _stg, dl, total, spd)

                        ok, msg = call_with_optional_cancel(
                            self.model_updater.download_and_activate,
                            ch, newest, mirror_prefix=prefix, progress_cb=_prog, cancel_check=token,
                        )
                        if token.is_cancelled or msg == CANCELLED_ERROR_MSG:
                            cancelled = True
                            break
                        if ok:
                            ok_n += 1
                        else:
                            fail_n += 1
                            failed.append(ch)
            except Exception:
                if token.is_cancelled:
                    cancelled = True
                else:
                    fail_n += 1
            cache["__failed__"] = failed
            cache["__cancelled__"] = cancelled
            self._signals.batch_done.emit(ok_n, skip_n, fail_n, cache)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_batch_progress(self, text: str) -> None:
        if hasattr(self, "dl_progress_card") and self._batch_running:
            self.dl_progress_card.set_indeterminate(text, "正在查询云端发布清单...")

    def _on_batch_dl_progress(
        self, channel: str, step_idx: int, total_steps: int,
        stage: str, dl: int, total: int, speed: float
    ) -> None:
        if not self._batch_running:
            return
        self.dl_progress_card.lbl_title.setText(f"一键全部更新 ({step_idx}/{total_steps})")
        if dl == 0 and total == 0:
            self.dl_progress_card.set_indeterminate(stage, "正在连接下载服务器...")
        else:
            self.dl_progress_card.set_progress(dl, total, speed, stage=stage)
        row = self._cloud_rows.get(channel)
        if row is not None:
            if total > 0:
                pct = int(min(100, (dl * 100) / total))
                row["status"].setText(f"{pct}% · {format_speed_text(speed)}")
            elif dl > 0:
                row["status"].setText(f"{dl / 1048576:.1f} MB · {format_speed_text(speed)}")
            else:
                row["status"].setText("连接中...")

    def _on_batch_done(self, ok_n: int, skip_n: int, fail_n: int, cache: dict) -> None:
        self._batch_running = False
        self._active_cancel_token = None
        cancelled = bool(cache.pop("__cancelled__", False))
        failed_keys = set(cache.pop("__failed__", []))
        self._remote_catalogs.update(cache)
        self.dl_progress_card.finish_task(hide=True)
        self._set_batch_enabled(True)
        for ch, row in self._cloud_rows.items():
            if cancelled and ch not in failed_keys:
                if row["status"].text().endswith(("%", "B/s", "中...")):
                    row["status"].setText("已取消")
            elif ch in failed_keys:
                row["status"].setText("更新失败")
            else:
                row["status"].setText("已是最新")
        self._sync_after_component_change()
        if cancelled:
            self.show_info("已取消更新", f"一键全部更新已取消（已完成 {ok_n} 项）。")
            return
        summary = f"成功 {ok_n} 项 · 已是最新跳过 {skip_n} 项 · 失败 {fail_n} 项"
        (self.show_warning if fail_n else self.show_success)("一键全部更新", summary)

    def _import_local_file(self, channel: Optional[str] = None) -> None:
        fp, _ = QFileDialog.getOpenFileName(
            self, "导入本地 DLSS 5 插件或运行库", "", "DLSS 5 插件/运行库 (*.addon64 *.addon32 *.dll)"
        )
        if not fp:
            return
        if channel:
            pref = channel
        else:
            pref = self._current_nr_channel() if fp.lower().endswith(".dll") else self._current_mode()
        ok, ch, msg = self.model_updater.import_local_file(fp, preferred_channel=pref)
        self._sync_after_component_change()
        (self.show_success if ok else self.show_warning)("本地导入", msg)

    def _reset_builtin_cache(self) -> None:
        if not self.confirm_action("恢复随包内置版本", "确定要清空在线下载与本地导入缓存，恢复为随包内置版本吗？", yes_text="立即恢复", cancel_text="取消"):
            return
        ok, msg = self.model_updater.clear_downloaded_cache()
        self._sync_after_component_change()
        (self.show_success if ok else self.show_warning)("恢复内置版本", msg)

    # ------------------------------------------------------------------
    # StateToolTip & Cleanup
    # ------------------------------------------------------------------
    def _show_state_tip(self, title: str, content: str) -> None:
        self._close_state_tip()
        self._state_tip = StateToolTip(title, content, self.window() or self)
        self._state_tip.move(self._state_tip.getSuitablePos())
        self._state_tip.show()

    def _finish_state_tip(self, title: str, content: str) -> None:
        if self._state_tip is not None:
            self._state_tip.setTitle(title)
            self._state_tip.setContent(content)
            self._state_tip.setState(True)
            self._state_tip = None

    def _close_state_tip(self) -> None:
        if self._state_tip is not None:
            try:
                self._state_tip.close()
            except Exception:
                pass
            self._state_tip = None

    def cleanup(self) -> None:
        self._close_state_tip()
        for tok in (self._active_cancel_token, self._lecram_cancel_token, self._refw_cancel_token):
            if tok is not None:
                try:
                    tok.cancel()
                except Exception:
                    pass
        if self.monitor_worker is not None and self.monitor_worker.isRunning():
            try:
                self.monitor_worker.stop()
                self.monitor_worker.wait(1500)
            except Exception:
                pass
            self.monitor_worker = None
        if self.speed_test_worker is not None and self.speed_test_worker.isRunning():
            try:
                self.speed_test_worker.cancel()
                self.speed_test_worker.wait(500)
            except Exception:
                pass
        super().cleanup()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    page = DLSS5ModulePage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - DLSS 5 神经重构",
        nav_icon=FIF.DEVELOPER_TOOLS,
        nav_text="DLSS 5 神经重构",
    )
    win.show()
    sys.exit(app.exec())
