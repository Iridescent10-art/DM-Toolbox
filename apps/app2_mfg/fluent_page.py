# -*- coding: utf-8 -*-
"""
App 2 Fluent Page: DLSS 多帧生成 (mfg_page)
==========================================
完整保留原有后端引擎与全部边界保护：
- 游戏库共享（GameCacheManager & GameScanner）与 DLSS Swapper 海报墙
- 四核心架构（智能优选 / 模式 A dashdogy / 模式 B OptiScaler / 模式 C dlssg_for_sm86 / 模式 D RenoDX）
- 显卡自适应模型矩阵（RTX 40/50 -> Model M，RTX 20/30 -> Model K / 模式 C）
- DLL 代理槽位隔离（dxgi.dll 归属 DLSS 5，多帧生成自动避让至 version.dll / winmm.dll）
- QFileSystemWatcher 双向实时同步（400ms 防抖与 _suppress_sync 自循环抑制）
- RHI 智能测速与云端组件多版本更新
- 还原前释放 QFileSystemWatcher 句柄，支持多插件共存时选择「彻底清除」或「仅还原多帧生成」
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, QFileSystemWatcher, QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget,
    QFileDialog, QDialog, QSizePolicy
)

CURRENT_DIR = Path(__file__).resolve().parent
ROOT_DIR = CURRENT_DIR.parent.parent
for p in (str(ROOT_DIR), str(CURRENT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from qfluentwidgets import (
    FluentIcon as FIF,
    SegmentedWidget,
    SimpleCardWidget,
    HeaderCardWidget,
    SettingCardGroup,
    PushSettingCard,
    PrimaryPushButton,
    PushButton,
    ComboBox,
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
from common.app_updater import MirrorSpeedTestWorker
from common.addon_updater_core import (
    CANCELLED_ERROR_MSG,
    DownloadCancelToken,
    DownloadSpeedTracker,
    call_with_optional_cancel,
    format_speed_text,
)
from common.fluent_dialogs import DMDownloadProgressCard
from common.game_library_widget import DLSSSwapperGameLibraryWidget
from common.game_detail_dialog import GameDetailInjectDialog
from common.config_manager import detect_vram_overcommit

from apps.app2_mfg.core.models import BackendType, QualificationStatus, GameInfo
from apps.app2_mfg.core.scanner import GameScanner
from apps.app2_mfg.core.game_cache import GameCacheManager
from apps.app2_mfg.core.updater import ComponentUpdater, MIRROR_SOURCES
from apps.app2_mfg.core.patcher import PatchEngine
from apps.app2_mfg.core.rollback import RollbackEngine
from apps.app2_mfg.core.rhi_installer import RHIInstaller
from apps.app2_mfg.core.utils import (
    get_system_gpu_name,
    is_rtx_40_or_newer,
    is_rtx_20_or_30_series,
)
from apps.app2_mfg.core.ini_sync import IniConfigManager
from apps.app2_mfg.core.state_cleaner import is_dlss5_present
from apps.app2_mfg.core.optiscaler_config import (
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
    get_dlssg_sm86_preset_summary,
)


class _MFGSignals(QObject):
    scan_done = Signal(list)
    patch_done = Signal(bool, str, str)  # ok, msg, actual_backend
    rollback_done = Signal(bool, str)
    catalog_ready = Signal(str, bool, list, str)
    comp_download_progress = Signal(str, int, int, float)  # backend_key, dl, total, speed_bps
    comp_download_done = Signal(str, bool, str)
    batch_progress = Signal(str)
    batch_dl_progress = Signal(str, int, int, str, int, int, float)  # key, idx, total_n, stage, dl, total, spd
    batch_done = Signal(int, int, int, dict)  # ok, skipped, failed, refreshed remote cache


class MFGModulePage(DMModulePage):
    """DMModulePage for App 2: Universal Multi-Frame Generation Patcher."""

    def __init__(self, parent=None):
        super().__init__(
            page_id="mfg_page",
            title="DLSS 多帧生成",
            subtitle="通用 DLSS-G / OptiScaler XeFG / dlssg_sm86 / RenoDX 多帧生成注入，支持显卡自适应模型与双向 INI 同步",
            parent=parent,
        )
        self.base_dir = str(CURRENT_DIR)
        self.updater = ComponentUpdater(legacy_root_dir=self.base_dir)
        self.scanner = GameScanner()
        self.patcher = PatchEngine(self.updater)
        self.rollback_engine = RollbackEngine()
        self.rhi = RHIInstaller(cache_dir=str(self.updater.cache_dir))

        self.games: List[GameInfo] = []
        self.selected_game: Optional[GameInfo] = None
        self.detected_gpu_name: str = ""

        self._signals = _MFGSignals(self)
        self._signals.scan_done.connect(self._on_scan_done)
        self._signals.patch_done.connect(self._on_patch_done)
        self._signals.rollback_done.connect(self._on_rollback_done)
        self._signals.catalog_ready.connect(self._on_catalog_ready)
        self._signals.comp_download_progress.connect(self._on_comp_download_progress)
        self._signals.comp_download_done.connect(self._on_comp_download_done)
        self._signals.batch_progress.connect(self._on_batch_progress)
        self._signals.batch_dl_progress.connect(self._on_batch_dl_progress)
        self._signals.batch_done.connect(self._on_batch_done)
        self._batch_running = False
        self._active_cancel_token: Optional[DownloadCancelToken] = None
        self._active_single_backend: Optional[str] = None

        self.speed_test_worker: Optional[MirrorSpeedTestWorker] = None
        self.mirror_speed_results: Dict[str, Any] = {}
        self.best_mirror_id: str = "ghproxy_com"
        self._remote_releases_cache: Dict[str, List[Dict[str, Any]]] = {}
        self._comp_rows: Dict[str, Dict[str, Any]] = {}
        self._scan_cancelled = False
        self._state_tip: Optional[StateToolTip] = None
        self._sub_pages: Dict[str, QWidget] = {}

        # Bi-directional INI synchronization engine (400ms debounce + self-loop suppression)
        self._ini_watcher = QFileSystemWatcher(self)
        self._ini_watcher.fileChanged.connect(self._on_ini_file_changed)
        self._ini_watcher.directoryChanged.connect(self._on_ini_dir_changed)
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(400)
        self._debounce_timer.timeout.connect(self._on_ini_debounce_timeout)
        self._suppress_sync = False

    def init_ui(self) -> None:
        # Page header actions (max 2)
        self.btn_scan = PushButton("扫描游戏库", self.header, FIF.SYNC)
        self.btn_scan.clicked.connect(self._trigger_scan)
        self.header.add_action(self.btn_scan)

        self.btn_patch_top = PrimaryPushButton("一键注入多帧生成", self.header, FIF.PLAY)
        self.btn_patch_top.clicked.connect(self._on_patch_clicked)
        self.header.add_action(self.btn_patch_top)

        # Internal SegmentedWidget
        self.pivot = SegmentedWidget(self.view)
        self.sub_stack = QStackedWidget(self.view)

        self._add_sub_tab("library", "游戏库", self._build_library_tab())
        self._add_sub_tab("inject", "注入与预设", self._build_inject_tab())
        self._add_sub_tab("updates", "组件与测速", self._build_updates_tab())
        self._add_sub_tab("rollback", "备份与还原", self._build_rollback_tab())

        self.pivot.currentItemChanged.connect(self._switch_tab)
        self.sub_stack.currentChanged.connect(self._on_sub_stack_changed)
        self._switch_tab("library")

        self.content_layout.addWidget(self.pivot)
        self.content_layout.addWidget(self.sub_stack, 1)

        DM_THEME_SIGNAL.theme_changed.connect(self._on_theme_changed)

    def _add_sub_tab(self, route_key: str, text: str, widget: QWidget) -> None:
        widget.setObjectName(f"mfg_tab_{route_key}")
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
        if route_key == "rollback":
            self._refresh_rollback_info()
        elif route_key == "updates":
            self._refresh_cache_summary()

    # ------------------------------------------------------------------
    # Tab 1: DLSS Swapper Style Game Library Poster Wall
    # ------------------------------------------------------------------
    def _build_library_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(12)

        self.game_library_widget = DLSSSwapperGameLibraryWidget(
            mode="mfg",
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
    # Tab 2: Injection, Architecture & Adaptive Presets
    # ------------------------------------------------------------------
    def _build_inject_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        # Selected Game Card
        game_card = SimpleCardWidget(page)
        g_lay = QVBoxLayout(game_card)
        g_lay.setContentsMargins(20, 16, 20, 16)
        g_lay.setSpacing(10)

        g_top = QHBoxLayout()
        g_top.addWidget(StrongBodyLabel("当前目标游戏", game_card))
        self.game_badge_holder = QHBoxLayout()
        self.game_badge_holder.setContentsMargins(0, 0, 0, 0)
        g_top.addLayout(self.game_badge_holder)
        g_top.addStretch(1)

        btn_add = PushButton("添加游戏", game_card, FIF.ADD)
        btn_add.clicked.connect(self._add_custom_game_action)
        g_top.addWidget(btn_add)

        btn_proc = PushButton("从进程添加", game_card, FIF.APPLICATION)
        btn_proc.clicked.connect(self._add_from_process_action)
        g_top.addWidget(btn_proc)
        g_lay.addLayout(g_top)

        self.combo_games = ComboBox(game_card)
        self.combo_games.currentIndexChanged.connect(self._on_game_combo_changed)
        g_lay.addWidget(self.combo_games)

        self.lbl_game_dir = CaptionLabel("目标目录：(未选择)", game_card)
        self.lbl_game_dir.setWordWrap(True)
        g_lay.addWidget(self.lbl_game_dir)

        g_actions = QHBoxLayout()
        g_actions.setSpacing(8)
        btn_detail = PrimaryPushButton("打开游戏详情面板", game_card, FIF.GAME)
        btn_detail.clicked.connect(lambda: self._open_game_detail(self.selected_game))
        g_actions.addWidget(btn_detail)

        btn_open_dir = PushButton("打开游戏目录", game_card, FIF.FOLDER)
        btn_open_dir.clicked.connect(self._open_selected_game_dir)
        g_actions.addWidget(btn_open_dir)

        btn_restore = PushButton("一键还原此游戏", game_card, FIF.HISTORY)
        btn_restore.clicked.connect(lambda: self._on_restore_clicked())
        g_actions.addWidget(btn_restore)
        g_actions.addStretch(1)
        g_lay.addLayout(g_actions)
        lay.addWidget(game_card)

        # Engine & Mode Selection Group
        self.grp_engine = SettingCardGroup("核心架构与预设管理", page)

        self.card_backend = DMComboSettingCard(
            FIF.SPEED_HIGH,
            "多帧生成注入架构",
            "根据本机 GPU 与 DLSS 5 共存状态智能选择最佳引擎（支持避让 dxgi.dll）",
            parent=self.grp_engine,
        )
        self.card_backend.comboBox.setMinimumWidth(340)
        self._backend_choices = [
            ("智能优选 (架构与环境自适应)", BackendType.SMART_AUTO),
            ("模式 A · dashdogy 原生多帧解锁器 (Universal 1.7.1)", BackendType.STANDALONE),
            ("模式 B · OptiScaler 跨卡帧生成 (XeSS 2.0 / FSR 3.1)", BackendType.OPTISCALER_FSR),
            ("模式 C · dlssg_for_sm86 原生插帧 (RTX 20/30 首选)", BackendType.DLSSG_SM86),
            ("模式 D · MFGAdaUnlock-RenoDX (ReShade / RHI 插件)", BackendType.RESHADE_ADDON),
        ]
        for label, b_enum in self._backend_choices:
            self.card_backend.comboBox.addItem(label, userData=b_enum)
        self.card_backend.comboBox.currentIndexChanged.connect(self._refresh_preset_summary)
        self.grp_engine.addSettingCard(self.card_backend)

        self.card_presets = PushSettingCard(
            "打开预设面板",
            FIF.SETTING,
            "四引擎参数预设与双向 INI 同步",
            "配置插帧倍率、DLSS Model M/K 预设、代理槽位与热键，支持 400ms 防抖双向同步",
            parent=self.grp_engine,
        )
        self.card_presets.clicked.connect(self._open_preset_dialog)
        self.grp_engine.addSettingCard(self.card_presets)

        self.card_rhi = PushSettingCard(
            "启动 RHI 助手",
            FIF.DEVELOPER_TOOLS,
            "ReShade / RHI 模组底座助手",
            "路径直达复制与 ReShade 底座检测",
            parent=self.grp_engine,
        )
        self.card_rhi.clicked.connect(self._open_rhi_guide)
        self.grp_engine.addSettingCard(self.card_rhi)

        self.card_guide = PushSettingCard(
            "查看对照指南",
            FIF.HELP,
            "游戏内热键与中英文菜单速查",
            "查看模式 A / B / C / D 按键说明与 OptiScaler 逐项中文释义",
            parent=self.grp_engine,
        )
        self.card_guide.clicked.connect(self._open_translation_guide)
        self.grp_engine.addSettingCard(self.card_guide)

        lay.addWidget(self.grp_engine)

        # GPU Adaptive Matrix & Live Sync Summary Card
        self.card_matrix = HeaderCardWidget(page)
        self.card_matrix.setTitle("显卡自适应模型矩阵 & 实时预设摘要")
        m_col = QVBoxLayout()
        m_col.setSpacing(6)
        self.lbl_gpu_matrix = BodyLabel("正在检测物理显卡架构...", self.card_matrix)
        self.lbl_gpu_matrix.setWordWrap(True)
        m_col.addWidget(self.lbl_gpu_matrix)

        self.lbl_coexistence = CaptionLabel("DLL 槽位隔离：dxgi.dll 归属 DLSS 5，多帧生成自动避让至 version.dll / winmm.dll", self.card_matrix)
        self.lbl_coexistence.setWordWrap(True)
        m_col.addWidget(self.lbl_coexistence)

        self.lbl_preset_summary = CaptionLabel("", self.card_matrix)
        self.lbl_preset_summary.setWordWrap(True)
        m_col.addWidget(self.lbl_preset_summary)

        self.card_matrix.viewLayout.addLayout(m_col)
        lay.addWidget(self.card_matrix)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 3: Cloud Components & Mirror Speedtest
    # ------------------------------------------------------------------
    def _build_updates_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        grp_mirror = SettingCardGroup("镜像节点智能测速", page)
        self.card_mirror = DMComboSettingCard(
            FIF.GLOBE,
            "组件下载加速节点",
            "并发测速优选最快节点，断网或限流自动故障转移",
            parent=grp_mirror,
        )
        self.card_mirror.comboBox.setMinimumWidth(280)
        for m in MIRROR_SOURCES:
            self.card_mirror.comboBox.addItem(m["name"], userData=m["id"])
        grp_mirror.addSettingCard(self.card_mirror)

        self.card_speed = PushSettingCard(
            "并发测速优选",
            FIF.SPEED_HIGH,
            "测速并锁定最快镜像",
            "测试 GitHub 与国内高速 CDN 延迟",
            parent=grp_mirror,
        )
        self.card_speed.clicked.connect(self.start_mirror_speed_test)
        grp_mirror.addSettingCard(self.card_speed)
        lay.addWidget(grp_mirror)

        # Component Version Manager Card
        comp_card = HeaderCardWidget(page)
        comp_card.setTitle("多帧生成组件云端更新与版本切换")
        comp_col = QVBoxLayout()
        comp_col.setSpacing(10)

        top_bar = QHBoxLayout()
        self.lbl_cache_summary = CaptionLabel("正在读取本地组件缓存...", comp_card)
        self.lbl_cache_summary.setWordWrap(True)
        top_bar.addWidget(self.lbl_cache_summary, 1)

        self.btn_check_all = PushButton("全部检查更新", comp_card, FIF.UPDATE)
        self.btn_check_all.clicked.connect(self._check_all_components)
        top_bar.addWidget(self.btn_check_all)

        self.btn_update_all = PrimaryPushButton("一键全部更新", comp_card, FIF.DOWNLOAD)
        self.btn_update_all.clicked.connect(self._update_all_components)
        top_bar.addWidget(self.btn_update_all)

        btn_open_cache = PushButton("打开缓存目录", comp_card, FIF.FOLDER)
        btn_open_cache.clicked.connect(self._open_cache_dir)
        top_bar.addWidget(btn_open_cache)
        comp_col.addLayout(top_bar)

        self.dl_progress_card = DMDownloadProgressCard(comp_card)
        self.dl_progress_card.cancelled.connect(self._cancel_active_download)
        comp_col.addWidget(self.dl_progress_card)

        specs = [
            (BackendType.STANDALONE, "模式 A · dashdogy MFG-Unlocker"),
            (BackendType.OPTISCALER_FSR, "模式 B · OptiScaler (XeSS / FSR)"),
            (BackendType.DLSSG_SM86, "模式 C · dlssg_for_sm86"),
            (BackendType.RESHADE_ADDON, "模式 D · RenoDX MFGUnlock"),
            (BackendType.RHI, "RHI · ReShade HDR Installer"),
        ]
        for b_enum, title in specs:
            b_key = b_enum.value
            row_card = SimpleCardWidget(comp_card)
            r_lay = QHBoxLayout(row_card)
            r_lay.setContentsMargins(14, 10, 14, 10)
            r_lay.setSpacing(10)

            lbl_t = StrongBodyLabel(title, row_card)
            lbl_t.setMinimumWidth(240)
            r_lay.addWidget(lbl_t, 2)

            combo_ver = ComboBox(row_card)
            combo_ver.setMinimumWidth(380)
            r_lay.addWidget(combo_ver, 5)

            lbl_st = CaptionLabel("本地就绪", row_card)
            r_lay.addWidget(lbl_st)

            btn_chk = PushButton("检查", row_card)
            btn_chk.clicked.connect(lambda _=False, k=b_key: self._check_single_component(k))
            r_lay.addWidget(btn_chk)

            btn_apply = PrimaryPushButton("应用/下载", row_card)
            btn_apply.clicked.connect(lambda _=False, k=b_key: self._apply_or_download_component(k))
            r_lay.addWidget(btn_apply)

            btn_imp = PushButton("导入", row_card)
            btn_imp.clicked.connect(lambda _=False, k=b_key: self._import_local_component(k))
            r_lay.addWidget(btn_imp)

            self._comp_rows[b_key] = {
                "backend": b_enum,
                "title": title,
                "combo": combo_ver,
                "status": lbl_st,
                "btn_chk": btn_chk,
                "btn_apply": btn_apply,
                "btn_imp": btn_imp,
            }
            comp_col.addWidget(row_card)

        comp_card.viewLayout.addLayout(comp_col)
        lay.addWidget(comp_card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 4: Backup & Lossless Rollback
    # ------------------------------------------------------------------
    def _build_rollback_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        card = HeaderCardWidget(page)
        card.setTitle("修补清单与无损还原中心")
        col = QVBoxLayout()
        col.setSpacing(12)

        self.lbl_rb_game = StrongBodyLabel("当前选中游戏：(未选择)", card)
        self.lbl_rb_game.setWordWrap(True)
        col.addWidget(self.lbl_rb_game)

        self.lbl_rb_manifest = BodyLabel("未检测到修补清单。", card)
        self.lbl_rb_manifest.setWordWrap(True)
        col.addWidget(self.lbl_rb_manifest)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_rb_clean_all = PrimaryPushButton("彻底清除全部并还原官方纯净", card, FIF.DELETE)
        self.btn_rb_clean_all.clicked.connect(lambda: self._on_restore_clicked(force_clean_all=True))
        btn_row.addWidget(self.btn_rb_clean_all)

        self.btn_rb_mfg_only = PushButton("仅还原多帧生成（保留 DLSS 5 底座）", card, FIF.HISTORY)
        self.btn_rb_mfg_only.clicked.connect(lambda: self._on_restore_clicked(force_clean_all=False))
        btn_row.addWidget(self.btn_rb_mfg_only)
        btn_row.addStretch(1)
        col.addLayout(btn_row)

        card.viewLayout.addLayout(col)
        lay.addWidget(card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Lifecycle & Data Loading
    # ------------------------------------------------------------------
    def init_data(self) -> None:
        self.detected_gpu_name = get_system_gpu_name()
        is_40_50 = is_rtx_40_or_newer(self.detected_gpu_name)
        is_20_30 = is_rtx_20_or_30_series(self.detected_gpu_name)

        if is_20_30:
            rec_model = "Preset K (DLSS 4 Transformer) · 默认锁定模式 C (dlssg_for_sm86)"
            # RTX 20/30 auto-select Mode C
            idx_c = next((i for i, (_, b) in enumerate(self._backend_choices) if b == BackendType.DLSSG_SM86), 0)
            self.card_backend.comboBox.setCurrentIndex(idx_c)
        elif is_40_50:
            rec_model = "Preset M (DLSS 4.5 第二代 Transformer) · 智能优选自适应"
        else:
            rec_model = "OptiScaler XeFG / FSR 3.1 跨卡转译 · 智能优选"
        self.lbl_gpu_matrix.setText(f"物理显卡：{self.detected_gpu_name}  |  推荐矩阵：{rec_model}")

        self._load_cached_games()
        self._refresh_preset_summary()
        self._refresh_cache_summary()

    def on_page_entered(self) -> None:
        was_init = self.is_initialized
        super().on_page_entered()
        if was_init:
            self._sync_from_shared_cache()

    def _on_theme_changed(self, effective_theme: str) -> None:
        if self.is_initialized and hasattr(self, "game_library_widget"):
            try:
                self.game_library_widget.apply_theme(effective_theme == "dark")
            except Exception:
                pass

    def _sync_from_shared_cache(self) -> None:
        """Sync game list & last selection shared with app6_dlss5."""
        self._load_cached_games()
        self._refresh_rollback_info()

    def _load_cached_games(self) -> None:
        try:
            cached_games, last_exe = GameCacheManager.get_cached_games()
            self.games = cached_games or []
            GameCacheManager.reconcile_patch_state(self.games)

            self.combo_games.blockSignals(True)
            self.combo_games.clear()
            target_idx = 0
            for i, g in enumerate(self.games):
                tag = f" [已修补·{g.patched_backend}]" if g.is_patched and g.patched_backend else ""
                self.combo_games.addItem(f"[{g.source or '本地'}] {g.name}{tag}", userData=g)
                if last_exe and g.exe_path.lower() == last_exe.lower():
                    target_idx = i
            if self.games:
                self.combo_games.setCurrentIndex(target_idx)
                self.selected_game = self.games[target_idx]
            else:
                self.combo_games.addItem("暂未扫描到游戏，请点击右上角「扫描游戏库」或手动添加", userData=None)
                self.selected_game = None
            self.combo_games.blockSignals(False)

            if hasattr(self, "game_library_widget"):
                sel_exe = self.selected_game.exe_path if self.selected_game else None
                self.game_library_widget.set_games(self.games, sel_exe)
            self._refresh_selected_game_ui()
            self._update_ini_watcher_target()
        except Exception as exc:
            self.show_warning("读取游戏库异常", str(exc))

    def _on_game_combo_changed(self, idx: int) -> None:
        data = self.combo_games.itemData(idx)
        if isinstance(data, GameInfo) or (data is not None and hasattr(data, "exe_path")):
            self.selected_game = data
            GameCacheManager.save_last_selected(data.exe_path)
            if hasattr(self, "game_library_widget"):
                self.game_library_widget.set_selected_game(data.exe_path)
            self._refresh_selected_game_ui()
            self._update_ini_watcher_target()
            self._check_and_sync_from_game_ini(silent=True)

    def _on_library_game_clicked(self, game: GameInfo) -> None:
        self._select_game_by_exe(game.exe_path)
        self._open_game_detail(game)

    def _select_game_by_exe(self, exe_path: str) -> None:
        for i in range(self.combo_games.count()):
            item = self.combo_games.itemData(i)
            if item and getattr(item, "exe_path", "").lower() == exe_path.lower():
                if self.combo_games.currentIndex() != i:
                    self.combo_games.setCurrentIndex(i)
                else:
                    self._on_game_combo_changed(i)
                return

    def _refresh_selected_game_ui(self) -> None:
        while self.game_badge_holder.count():
            item = self.game_badge_holder.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self.selected_game:
            self.lbl_game_dir.setText("目标目录：(未选择)")
            self.game_badge_holder.addWidget(InfoBadge.info("未选择", self.view))
            self.lbl_coexistence.setText("DLL 槽位隔离：dxgi.dll 归属 DLSS 5，多帧生成自动避让至 version.dll / winmm.dll")
            return

        td = self.selected_game.target_dir
        self.lbl_game_dir.setText(f"主程序：{self.selected_game.exe_path}\n目标目录：{td}")
        has_d5 = is_dlss5_present(Path(td))
        if self.selected_game.is_patched:
            self.game_badge_holder.addWidget(
                InfoBadge.success(f"已修补 ({self.selected_game.patched_backend or 'MFG'})", self.view)
            )
        else:
            self.game_badge_holder.addWidget(InfoBadge.info("未修补", self.view))
        if has_d5:
            self.game_badge_holder.addWidget(InfoBadge.attension("DLSS 5 共存 · 槽位隔离已启用", self.view))
            self.lbl_coexistence.setText(
                "检测到当前游戏已部署 DLSS 5 (dxgi.dll)：多帧生成将自动避让至 version.dll / winmm.dll，绝不覆盖 DLSS 5 底座。"
            )
        else:
            self.lbl_coexistence.setText(
                "DLL 槽位隔离就绪：dxgi.dll 保留归属 DLSS 5，多帧生成支持单挂或无冲突双轨共存。"
            )
        self._refresh_rollback_info()

    def _refresh_preset_summary(self) -> None:
        if not hasattr(self, "lbl_preset_summary"):
            return
        mode_a_line = f"模式 A：{get_mode_a_preset_summary()}"
        try:
            if load_mode_a_preset().get("xemfg_standalone"):
                mode_a_line += "（提示：游戏内实时切换 XeSS 倍率需保持工具箱常驻后台）"
        except Exception:
            pass
        self.lbl_preset_summary.setText(
            f"{mode_a_line}\n"
            f"模式 B：{get_preset_summary()}\n"
            f"模式 C：{get_dlssg_sm86_preset_summary()}\n"
            f"模式 D：{get_reshade_preset_summary()}"
        )

    # ------------------------------------------------------------------
    # QFileSystemWatcher Bi-Directional INI Sync (400ms Debounce)
    # ------------------------------------------------------------------
    def _release_ini_watcher(self) -> None:
        try:
            wf = self._ini_watcher.files()
            if wf:
                self._ini_watcher.removePaths(wf)
            wd = self._ini_watcher.directories()
            if wd:
                self._ini_watcher.removePaths(wd)
        except Exception:
            pass

    def _update_ini_watcher_target(self) -> None:
        self._release_ini_watcher()
        if not self.selected_game or not self.selected_game.target_dir:
            return
        target_dir = Path(self.selected_game.target_dir)
        if not target_dir.exists():
            return
        try:
            self._ini_watcher.addPath(str(target_dir))
        except Exception:
            pass
        for name in (
            "OptiScaler.ini",
            "nvngx.ini",
            "ReShade.ini",
            "RTXMFG-UI.ini",
            "mfg_unlocker.ini",
            "RTXMFG-Universal.json",
            "dlssg_sm86.ini",
        ):
            ini_p = target_dir / name
            if ini_p.exists():
                try:
                    self._ini_watcher.addPath(str(ini_p))
                except Exception:
                    pass

    def _on_ini_file_changed(self, _path: str) -> None:
        if self._suppress_sync:
            return
        self._debounce_timer.start(400)

    def _on_ini_dir_changed(self, _path: str) -> None:
        if self._suppress_sync:
            return
        self._update_ini_watcher_target()
        self._debounce_timer.start(400)

    def _on_ini_debounce_timeout(self) -> None:
        self._check_and_sync_from_game_ini(silent=False)

    def _check_and_sync_from_game_ini(self, silent: bool = False) -> None:
        if self._suppress_sync or not self.selected_game or not self.selected_game.target_dir:
            return
        target_dir = Path(self.selected_game.target_dir)
        if not target_dir.exists():
            return

        changed = []
        mode_a = IniConfigManager.read_mode_a_reverse(target_dir)
        if mode_a:
            self._suppress_sync = True
            try:
                IniConfigManager.heal_mode_a_xemfg_streamline(target_dir)
            finally:
                self._suppress_sync = False
            cur_a = load_mode_a_preset()
            diff_a = {k: v for k, v in mode_a.items() if cur_a.get(k) != v}
            if diff_a:
                cur_a.update(diff_a)
                save_mode_a_preset(cur_a)
                changed.append("dashdogy")

        mode_b = IniConfigManager.read_mode_c_reverse(target_dir)
        if mode_b:
            cur_b = load_optiscaler_preset()
            diff_b = {k: v for k, v in mode_b.items() if cur_b.get(k) != v}
            if "dx12_upscaler" in diff_b and diff_b["dx12_upscaler"] in ("xess", "dlss") and not cur_b.get("user_customized_upscaler", False):
                diff_b.pop("dx12_upscaler", None)
            if diff_b:
                cur_b.update(diff_b)
                save_optiscaler_preset(cur_b)
                changed.append("OptiScaler")

        mode_d = IniConfigManager.read_mode_b_reverse(target_dir)
        if mode_d:
            cur_d = load_reshade_preset()
            diff_d = {k: v for k, v in mode_d.items() if cur_d.get(k) != v}
            if diff_d:
                cur_d.update(diff_d)
                save_reshade_preset(cur_d)
                changed.append("RenoDX")

        mode_c = IniConfigManager.read_dlssg_sm86_reverse(target_dir)
        if mode_c:
            cur_c = load_dlssg_sm86_preset()
            diff_c = {k: v for k, v in mode_c.items() if cur_c.get(k) != v}
            if diff_c:
                cur_c.update(diff_c)
                save_dlssg_sm86_preset(cur_c)
                changed.append("dlssg_sm86")

        if changed:
            self._refresh_preset_summary()
            if not silent:
                self.show_info("双向配置实时同步", f"已自动同步游戏内 INI 改动：{' · '.join(changed)}")

    # ------------------------------------------------------------------
    # Game Scan, Add, Detail, Patch & Rollback
    # ------------------------------------------------------------------
    def _trigger_scan(self) -> None:
        self._scan_cancelled = False
        self.btn_scan.setEnabled(False)
        self._show_state_tip("正在扫描游戏库", "正在扫描 Steam / Epic / WeGame 及各磁盘游戏目录...")

        def _worker():
            try:
                games = self.scanner.scan_games()
                if not self._scan_cancelled:
                    self._signals.scan_done.emit(games or [])
            except Exception:
                if not self._scan_cancelled:
                    self._signals.scan_done.emit([])

        threading.Thread(target=_worker, daemon=True).start()

    def _on_scan_done(self, games: list) -> None:
        self.btn_scan.setEnabled(True)
        self._finish_state_tip("扫描完成", f"已识别 {len(games)} 款游戏")
        if games:
            GameCacheManager.save_cache(
                last_selected_exe=self.selected_game.exe_path if self.selected_game else None,
                scanned_games=games,
            )
            self._load_cached_games()
            self.show_success("游戏库扫描完成", f"共识别 {len(games)} 款游戏，已与 DLSS 5 模块同步。")
        else:
            self.show_info("未发现新游戏", "可点击「添加游戏」手动选择游戏主程序 (.exe)。")

    def _add_custom_game_action(self, initial_path: Optional[str] = None) -> None:
        from common.add_game_dialog import AddGameDialog
        dlg = AddGameDialog(is_dark=isDarkTheme(), initial_path=initial_path, parent=self.window() or self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_exe_path:
            self._add_game_by_path(dlg.selected_exe_path, custom_name=dlg.selected_game_name or None)

    def _add_from_process_action(self) -> None:
        from common.process_picker_dialog import RunningProcessPickerDialog
        dlg = RunningProcessPickerDialog(self.window() or self, is_dark=isDarkTheme())
        if dlg.exec() == QDialog.DialogCode.Accepted:
            path = dlg.selected_path()
            if path and os.path.exists(path):
                self._add_game_by_path(path)

    def _add_game_by_path(self, exe_path: str, custom_name: Optional[str] = None) -> None:
        try:
            info = self.scanner.get_game_info_from_exe(exe_path)
            if not info:
                self.show_warning("无法识别", "所选文件不是有效的游戏主程序。")
                return
            if custom_name:
                info.name = custom_name
            GameCacheManager.add_custom_game(info)
            self._load_cached_games()
            self._select_game_by_exe(info.exe_path)
            self.show_success("添加成功", f"已添加游戏：{info.name}")
        except Exception as exc:
            self.show_error("添加失败", str(exc))

    def _open_game_detail(self, game: Optional[GameInfo]) -> None:
        target = game or self.selected_game
        if not target:
            self.show_warning("未选择游戏", "请先选择一款目标游戏。")
            return
        dlg = GameDetailInjectDialog(
            game=target,
            is_dark=isDarkTheme(),
            focus_section="mfg",
            on_open_rhi=lambda _g: self._open_rhi_guide(),
            parent=self.window() or self,
        )
        dlg.game_changed.connect(lambda _g: self._load_cached_games())
        dlg.exec()

    def _open_selected_game_dir(self) -> None:
        if self.selected_game and os.path.exists(self.selected_game.target_dir):
            try:
                os.startfile(self.selected_game.target_dir)
            except Exception as exc:
                self.show_error("打开失败", str(exc))

    def _open_preset_dialog(self) -> None:
        from apps.app2_mfg.gui_qt import OptiScalerPresetDialog
        dlg = OptiScalerPresetDialog(self, is_dark=isDarkTheme(), game=self.selected_game)
        self._suppress_sync = True
        accepted = False
        try:
            if dlg.exec():
                accepted = True
                self._refresh_preset_summary()
                self._update_ini_watcher_target()
                self.show_success("预设已保存", "已更新多帧生成预设并同步写入游戏目录 INI。")
        finally:
            if accepted:
                QTimer.singleShot(800, lambda: setattr(self, "_suppress_sync", False))
            else:
                self._suppress_sync = False

    def _open_rhi_guide(self) -> None:
        from apps.app2_mfg.gui_qt import ModernRHIGuideDialog
        dlg = ModernRHIGuideDialog(
            self.window() or self,
            game_info=self.selected_game,
            rhi_installer=self.rhi,
            is_dark=isDarkTheme(),
        )
        dlg.exec()

    def _open_translation_guide(self) -> None:
        from apps.app2_mfg.gui_qt import ModernTranslationGuideDialog
        dlg = ModernTranslationGuideDialog(self.window() or self, is_dark=isDarkTheme())
        dlg.exec()

    def _on_patch_clicked(self) -> None:
        if not self.selected_game:
            self.show_warning("请先选择游戏", "请在游戏库或下拉列表中选择要修补的游戏。")
            return

        # Anti-cheat preflight check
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

        # VRAM overcommit preflight warning
        vram_warn = detect_vram_overcommit()
        if vram_warn:
            self.show_warning("显存伪装提醒", vram_warn, duration=7000)

        backend = self.card_backend.comboBox.currentData() or BackendType.SMART_AUTO
        game = self.selected_game
        self._suppress_sync = True
        self.btn_patch_top.setEnabled(False)
        self._show_state_tip("正在注入多帧生成补丁", f"目标游戏：{game.name}")

        def _worker():
            try:
                ok, msg = self.patcher.patch_game(game, backend)
                actual = backend.value if hasattr(backend, "value") else str(backend)
                if ok:
                    try:
                        m_path = Path(game.target_dir) / ".mfg_patch_manifest.json"
                        if m_path.exists():
                            actual = json.loads(m_path.read_text(encoding="utf-8")).get("active_backend") or actual
                    except Exception:
                        pass
                self._signals.patch_done.emit(ok, msg, actual)
            except Exception as exc:
                self._signals.patch_done.emit(False, str(exc), "")

        threading.Thread(target=_worker, daemon=True).start()

    def _on_patch_done(self, ok: bool, msg: str, actual_backend: str) -> None:
        self.btn_patch_top.setEnabled(True)
        QTimer.singleShot(800, lambda: setattr(self, "_suppress_sync", False))
        self._finish_state_tip("注入完成" if ok else "注入失败", msg[:90])
        if ok and self.selected_game:
            self.selected_game.is_patched = True
            self.selected_game.patched_backend = actual_backend
            GameCacheManager.update_patch_state(
                self.selected_game.exe_path, True, actual_backend, self.selected_game.installed_version
            )
            self._load_cached_games()
            self.show_success("补丁注入成功", msg)
        else:
            self.show_error("补丁注入失败", msg)

    def _refresh_rollback_info(self) -> None:
        if not hasattr(self, "lbl_rb_game"):
            return
        if not self.selected_game:
            self.lbl_rb_game.setText("当前选中游戏：(未选择)")
            self.lbl_rb_manifest.setText("请先在游戏库中选择目标游戏。")
            self.btn_rb_mfg_only.setVisible(False)
            return

        td = Path(self.selected_game.target_dir)
        self.lbl_rb_game.setText(f"当前选中游戏：{self.selected_game.name} ({td})")
        has_d5 = is_dlss5_present(td)
        self.btn_rb_mfg_only.setVisible(has_d5)

        m_path = td / ".mfg_patch_manifest.json"
        if m_path.exists():
            try:
                data = json.loads(m_path.read_text(encoding="utf-8"))
                files = data.get("deployed_files") or data.get("files") or []
                self.lbl_rb_manifest.setText(
                    f"激活模式：{data.get('active_backend', '未知')}  |  已记录部署文件数：{len(files)}\n"
                    f"DLSS 5 共存检测：{'已共存（支持仅还原多帧生成或全部清理）' if has_d5 else '未共存'}"
                )
            except Exception:
                self.lbl_rb_manifest.setText("检测到修补清单文件，可执行无损还原。")
        else:
            self.lbl_rb_manifest.setText("当前目录未检测到 .mfg_patch_manifest.json 清单，仍可执行深度清理残留。")

    def _on_restore_clicked(self, force_clean_all: Optional[bool] = None) -> None:
        if not self.selected_game:
            self.show_warning("请先选择游戏", "请先选择需要还原的目标游戏。")
            return
        td = Path(self.selected_game.target_dir)
        has_d5 = is_dlss5_present(td)

        if force_clean_all is None:
            if has_d5:
                clean_all = not self.confirm_action(
                    "检测到与 DLSS 5 共存",
                    f"游戏【{self.selected_game.name}】同时安装了 DLSS 5 插件。\n\n"
                    "点击「仅还原多帧生成」保留 DLSS 5 底座；点击「彻底清除全部」清空全部插件与残留。",
                    yes_text="仅还原多帧生成",
                    cancel_text="彻底清除全部",
                )
            else:
                if not self.confirm_action(
                    "确认无损还原",
                    f"确定要还原游戏【{self.selected_game.name}】并清理已注入的多帧生成 DLL 与配置吗？",
                    yes_text="立即还原",
                    cancel_text="取消",
                ):
                    return
                clean_all = True
        else:
            if not self.confirm_action(
                "确认还原操作",
                f"即将对【{self.selected_game.name}】执行{'彻底清除全部' if force_clean_all else '仅还原多帧生成'}，是否继续？",
                yes_text="确认执行",
                cancel_text="取消",
            ):
                return
            clean_all = force_clean_all

        # Release QFileSystemWatcher handles BEFORE rollback!
        self._suppress_sync = True
        self._release_ini_watcher()
        game = self.selected_game
        self._show_state_tip("正在无损还原", f"正在清理并恢复 {game.name} 原始文件...")

        def _worker():
            try:
                ok, msg = self.rollback_engine.rollback(game.target_dir, game.exe_name, clean_all=clean_all)
                if not ok and "未找到修补清单" in msg:
                    ok = True
                    msg = "目标目录已无修补清单，状态已重置为未修补。"
                self._signals.rollback_done.emit(ok, msg)
            except Exception as exc:
                self._signals.rollback_done.emit(False, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_rollback_done(self, ok: bool, msg: str) -> None:
        QTimer.singleShot(800, lambda: setattr(self, "_suppress_sync", False))
        self._finish_state_tip("还原完成" if ok else "还原提示", msg[:90])
        if ok and self.selected_game:
            self.selected_game.is_patched = False
            self.selected_game.patched_backend = None
            self.selected_game.installed_version = None
            GameCacheManager.update_patch_state(self.selected_game.exe_path, False)
            self._load_cached_games()
            self.show_success("无损还原完成", msg)
        else:
            self.show_warning("还原提示", msg)
        self._update_ini_watcher_target()

    # ------------------------------------------------------------------
    # Mirror Speedtest & Component Updates
    # ------------------------------------------------------------------
    def _get_mirror_prefix(self) -> str:
        cur_id = self.card_mirror.comboBox.currentData() or "auto"
        target_id = self.best_mirror_id if cur_id == "auto" else cur_id
        for m in MIRROR_SOURCES:
            if m["id"] == target_id:
                return m["prefix"]
        return ""

    def start_mirror_speed_test(self) -> None:
        if self.speed_test_worker is not None and self.speed_test_worker.isRunning():
            return
        self.card_speed.button.setEnabled(False)
        self.card_speed.setContent("正在并发测试全部 GitHub 镜像延迟...")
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
        self.show_success("测速完成", f"已锁定最快组件加速节点：{best_id} ({lat} ms)")

    def _refresh_cache_summary(self) -> None:
        if not hasattr(self, "lbl_cache_summary"):
            return
        size_mb = self.updater.get_cache_size_bytes() / (1024 * 1024)
        self.lbl_cache_summary.setText(f"组件缓存目录：{self.updater.cache_dir}  |  当前占用：{size_mb:.2f} MB")
        for b_key, row in self._comp_rows.items():
            b_enum: BackendType = row["backend"]
            combo: ComboBox = row["combo"]
            local_info = self.updater.get_cached_versions(b_enum)
            local_items = local_info.get("versions", [])
            active_tag = local_info.get("active_tag", "")
            local_tags = {it["tag"] for it in local_items}
            remote_items = self._remote_releases_cache.get(b_key, [])

            combo.blockSignals(True)
            combo.clear()
            for it in local_items:
                mark = " [当前]" if it.get("is_active") else ""
                lbl = it.get("label") or it.get("tag") or "内置"
                combo.addItem(f"[本地] {lbl}{mark}", userData={"kind": "local", "tag": it["tag"]})
            for rel in remote_items:
                tag = rel.get("tag_name", "")
                if tag in local_tags:
                    continue
                combo.addItem(f"[云端] {tag}", userData={"kind": "remote", "tag": tag, "release": rel})
            if combo.count() == 0:
                combo.addItem("点击「检查」拉取云端版本", userData=None)
            else:
                for idx in range(combo.count()):
                    d = combo.itemData(idx)
                    if isinstance(d, dict) and d.get("tag") == active_tag:
                        combo.setCurrentIndex(idx)
                        break
            combo.blockSignals(False)

    def _is_downloading(self) -> bool:
        return bool(self._batch_running or self._active_single_backend is not None)

    def _set_batch_enabled(self, enabled: bool, active_single_key: Optional[str] = None) -> None:
        self.btn_check_all.setEnabled(enabled)
        self.btn_update_all.setEnabled(enabled)
        for k, row in self._comp_rows.items():
            row["btn_chk"].setEnabled(enabled)
            row["btn_imp"].setEnabled(enabled)
            if active_single_key is not None and k == active_single_key:
                row["btn_apply"].setEnabled(True)
                row["btn_apply"].setText("取消")
            else:
                row["btn_apply"].setEnabled(enabled)
                if enabled:
                    row["btn_apply"].setText("应用/下载")

    def _cancel_active_download(self) -> None:
        token = self._active_cancel_token
        if token is not None and not token.is_cancelled:
            token.cancel()
            if hasattr(self, "dl_progress_card"):
                self.dl_progress_card.mark_cancelling()
            if self._active_single_backend and self._active_single_backend in self._comp_rows:
                row = self._comp_rows[self._active_single_backend]
                row["btn_apply"].setEnabled(False)
                row["btn_apply"].setText("取消中...")
                row["status"].setText("正在取消...")

    def _update_all_components(self) -> None:
        """Background: auto-check (concurrently) if needed, then download every outdated/missing component."""
        if self._is_downloading():
            return
        token = DownloadCancelToken()
        self._active_cancel_token = token
        self._batch_running = True
        self._set_batch_enabled(False)
        self.dl_progress_card.start_task("一键全部更新", "正在检查云端最新版本...")
        prefix = self._get_mirror_prefix()
        rows = [(k, r["backend"], r["title"]) for k, r in self._comp_rows.items()]
        cache = {k: list(v) for k, v in self._remote_releases_cache.items()}

        def _worker():
            from concurrent.futures import ThreadPoolExecutor
            ok_n = skip_n = fail_n = 0
            failed: list = []
            cancelled = False
            try:
                missing = [x for x in rows if x[0] not in cache]

                def _fetch(x):
                    k, b, t = x
                    if token.is_cancelled:
                        return k, (False, [], CANCELLED_ERROR_MSG)
                    self._signals.batch_progress.emit(f"检查云端版本：{t}")
                    return k, self.updater.fetch_available_releases(b, mirror_prefix=prefix, max_results=12)

                if missing and not token.is_cancelled:
                    with ThreadPoolExecutor(max_workers=min(5, len(missing))) as ex:
                        for k, (ok, rels, _err) in ex.map(_fetch, missing):
                            if ok and rels:
                                cache[k] = rels

                if token.is_cancelled:
                    cancelled = True
                else:
                    todo: list = []
                    for k, b, t in rows:
                        rels = cache.get(k)
                        if not rels:
                            fail_n += 1
                            failed.append(k)
                            continue
                        local = self.updater.get_cached_versions(b)
                        has_local = bool(local.get("versions"))
                        newest = rels[0]
                        if has_local and not newest.get("is_newer"):
                            skip_n += 1
                            continue
                        todo.append((k, b, t, newest))

                    total_steps = len(todo)
                    for step_idx, (k, b, t, newest) in enumerate(todo, start=1):
                        if token.is_cancelled:
                            cancelled = True
                            break
                        tag = newest.get("tag_name", "")
                        stage = f"({step_idx}/{total_steps}) 正在更新 {t} → {tag}"
                        self._signals.batch_dl_progress.emit(k, step_idx, total_steps, stage, 0, 0, 0.0)
                        tracker = DownloadSpeedTracker()

                        def _prog(dl: int, total: int, _k=k, _idx=step_idx, _tot=total_steps, _stg=stage, _trk=tracker):
                            spd = _trk.update(dl, total)
                            if spd is not None:
                                self._signals.batch_dl_progress.emit(_k, _idx, _tot, _stg, dl, total, spd)

                        ok, msg = call_with_optional_cancel(
                            self.updater.download_and_cache,
                            b, newest, mirror_prefix=prefix, progress_cb=_prog, cancel_check=token,
                        )
                        if token.is_cancelled or msg == CANCELLED_ERROR_MSG:
                            cancelled = True
                            break
                        if ok:
                            ok_n += 1
                        else:
                            fail_n += 1
                            failed.append(k)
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
        self, backend_key: str, step_idx: int, total_steps: int,
        stage: str, dl: int, total: int, speed: float
    ) -> None:
        if not self._batch_running:
            return
        self.dl_progress_card.lbl_title.setText(f"一键全部更新 ({step_idx}/{total_steps})")
        if dl == 0 and total == 0:
            self.dl_progress_card.set_indeterminate(stage, "正在连接下载服务器...")
        else:
            self.dl_progress_card.set_progress(dl, total, speed, stage=stage)
        row = self._comp_rows.get(backend_key)
        if row:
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
        self._remote_releases_cache.update(cache)
        self.dl_progress_card.finish_task(hide=True)
        self._set_batch_enabled(True)
        for k, row in self._comp_rows.items():
            rels = self._remote_releases_cache.get(k)
            if cancelled and k not in failed_keys:
                row["status"].setText("已取消" if row["status"].text().endswith(("%", "B/s", "中...")) else row["status"].text())
            elif not rels:
                row["status"].setText("离线/失败")
            elif k in failed_keys:
                row["status"].setText("更新失败")
            else:
                row["status"].setText("已是最新")
        self._refresh_cache_summary()
        if cancelled:
            self.show_info("已取消更新", f"一键全部更新已取消（已完成 {ok_n} 项）。")
            return
        summary = f"成功 {ok_n} 项 · 已是最新跳过 {skip_n} 项 · 失败 {fail_n} 项"
        (self.show_warning if fail_n else self.show_success)("一键全部更新", summary)

    def _check_all_components(self) -> None:
        for b_key in self._comp_rows:
            self._check_single_component(b_key)

    def _check_single_component(self, backend_key: str) -> None:
        row = self._comp_rows.get(backend_key)
        if not row:
            return
        row["btn_chk"].setEnabled(False)
        row["status"].setText("检查中...")
        prefix = self._get_mirror_prefix()
        b_enum = row["backend"]

        def _worker():
            ok, rels, err = self.updater.fetch_available_releases(b_enum, mirror_prefix=prefix, max_results=12)
            self._signals.catalog_ready.emit(backend_key, ok, rels, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_catalog_ready(self, backend_key: str, ok: bool, rels: list, err: str) -> None:
        row = self._comp_rows.get(backend_key)
        if not row:
            return
        row["btn_chk"].setEnabled(True)
        if ok and rels:
            self._remote_releases_cache[backend_key] = rels
            newest = rels[0]
            row["status"].setText(f"新版 {newest.get('tag_name')}" if newest.get("is_newer") else "已是最新")
        else:
            row["status"].setText("离线/失败")
        self._refresh_cache_summary()

    def _apply_or_download_component(self, backend_key: str) -> None:
        if self._active_single_backend == backend_key:
            self._cancel_active_download()
            return
        if self._is_downloading():
            self.show_info("下载进行中", "当前已有组件正在更新，请等待完成或先取消。")
            return
        row = self._comp_rows.get(backend_key)
        if not row:
            return
        data = row["combo"].currentData()
        if not isinstance(data, dict):
            self._check_single_component(backend_key)
            return
        b_enum: BackendType = row["backend"]
        if data.get("kind") == "local":
            ok, msg = self.updater.set_active_version(b_enum, data["tag"])
            self._refresh_cache_summary()
            (self.show_success if ok else self.show_warning)("版本切换", msg)
            return

        rel = data.get("release") or {}
        tag = rel.get("tag_name", "")
        token = DownloadCancelToken()
        self._active_cancel_token = token
        self._active_single_backend = backend_key
        self._set_batch_enabled(False, active_single_key=backend_key)
        row["status"].setText("连接中...")
        self.dl_progress_card.start_task(f"正在更新 {row['title']}", f"目标版本：{tag}")
        prefix = self._get_mirror_prefix()
        tracker = DownloadSpeedTracker()

        def _dl():
            def _prog(dl: int, total: int):
                spd = tracker.update(dl, total)
                if spd is not None:
                    self._signals.comp_download_progress.emit(backend_key, dl, total, spd)

            ok, msg = call_with_optional_cancel(
                self.updater.download_and_cache,
                b_enum, rel, mirror_prefix=prefix, progress_cb=_prog, cancel_check=token,
            )
            self._signals.comp_download_done.emit(backend_key, ok, msg)

        threading.Thread(target=_dl, daemon=True).start()

    def _on_comp_download_progress(self, backend_key: str, dl: int, total: int, speed: float) -> None:
        if self._active_single_backend != backend_key:
            return
        row = self._comp_rows.get(backend_key)
        self.dl_progress_card.set_progress(dl, total, speed)
        if row:
            if total > 0:
                pct = int(min(100, (dl * 100) / total))
                row["status"].setText(f"{pct}% · {format_speed_text(speed)}")
            else:
                row["status"].setText(f"{dl / 1048576:.1f} MB · {format_speed_text(speed)}")

    def _on_comp_download_done(self, backend_key: str, ok: bool, msg: str) -> None:
        self._active_single_backend = None
        self._active_cancel_token = None
        self.dl_progress_card.finish_task(hide=True)
        self._set_batch_enabled(True)
        row = self._comp_rows.get(backend_key)
        cancelled = (msg == CANCELLED_ERROR_MSG)
        if row:
            row["btn_apply"].setText("应用/下载")
            row["btn_apply"].setEnabled(True)
            row["status"].setText("已取消" if cancelled else ("已激活" if ok else "下载失败"))
        self._refresh_cache_summary()
        if cancelled:
            self.show_info("已取消下载", f"已取消更新 {row['title'] if row else backend_key}。")
        else:
            (self.show_success if ok else self.show_error)("组件更新", msg)

    def _import_local_component(self, backend_key: str) -> None:
        row = self._comp_rows.get(backend_key)
        if not row:
            return
        fp, _ = QFileDialog.getOpenFileName(self, f"导入本地组件 ({row['title']})", "", "DLL/Addon (*.dll *.addon64)")
        if not fp:
            return
        ok, msg = self.updater.import_local_component(row["backend"], fp)
        self._refresh_cache_summary()
        (self.show_success if ok else self.show_warning)("本地导入", msg)

    def _open_cache_dir(self) -> None:
        try:
            Path(self.updater.cache_dir).mkdir(parents=True, exist_ok=True)
            os.startfile(str(self.updater.cache_dir))
        except Exception as exc:
            self.show_error("打开失败", str(exc))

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
        self._scan_cancelled = True
        if self._active_cancel_token is not None:
            try:
                self._active_cancel_token.cancel()
            except Exception:
                pass
        self._debounce_timer.stop()
        self._release_ini_watcher()
        self._close_state_tip()
        if self.speed_test_worker is not None and self.speed_test_worker.isRunning():
            try:
                self.speed_test_worker.cancel()
                self.speed_test_worker.wait(500)
            except Exception:
                pass
        super().cleanup()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    page = MFGModulePage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - DLSS 多帧生成",
        nav_icon=FIF.SPEED_HIGH,
        nav_text="DLSS 多帧生成",
    )
    win.show()
    sys.exit(app.exec())
