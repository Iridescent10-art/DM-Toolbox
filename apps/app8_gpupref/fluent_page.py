# -*- coding: utf-8 -*-
"""
App 8 Fluent Page: 显卡显存分配助手 (gpupref_page)
=================================================
基于 QFluentWidgets (PySide6-Fluent-Widgets) 与 gputaskman 识别引擎构建：
1. 双显卡实时遥测卡（自动识别独显 dGPU 与核显 iGPU，过滤软件与虚拟显示器）
2. 实时显存诊断：显示每个运行中进程实际所在显卡、独显/核显显存占用、AI/游戏防误伤徽章、待重启生效提示
3. 推荐日常软件 & 开始菜单应用自动发现（附带真实程序图标）
4. 微软商店 / UWP / MSIX 应用 AUMID 扫描与显卡偏好管理
5. 全部注册表规则无损管理（保留 AutoHDREnable 等键值）、情景模式一键切换与 JSON 备份/恢复

设计完全对齐 DM-Toolbox `AGENT_UI_REFACTOR.md` 规范，支持独立运行，也可零改动并入 `launcher/main.py`。
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QFileInfo, Qt, QTimer
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFileIconProvider,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    MessageBox,
    MessageBoxBase,
    PrimaryPushButton,
    PrimaryPushSettingCard,
    PushButton,
    PushSettingCard,
    RoundMenu,
    SearchLineEdit,
    SegmentedWidget,
    SettingCardGroup,
    SimpleCardWidget,
    SmoothScrollArea,
    StrongBodyLabel,
    TableWidget,
    TitleLabel,
    ToolButton,
    isDarkTheme,
    qconfig,
)

try:
    from dm_ui_core import DMModulePage as _BaseModulePage, DM_THEME_SIGNAL
except Exception:
    DM_THEME_SIGNAL = None

    class _FallbackPageHeader(QWidget):
        def __init__(self, title: str = "", subtitle: str = "", parent: Optional[QWidget] = None):
            super().__init__(parent)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            root = QHBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 4)
            root.setSpacing(16)
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(4)
            self.title_label = TitleLabel(title, self)
            col.addWidget(self.title_label)
            self.subtitle_label = CaptionLabel(subtitle, self)
            self.subtitle_label.setWordWrap(True)
            col.addWidget(self.subtitle_label)
            root.addLayout(col, 1)
            self.actions_layout = QHBoxLayout()
            self.actions_layout.setContentsMargins(0, 0, 0, 0)
            self.actions_layout.setSpacing(8)
            root.addLayout(self.actions_layout)

        def add_action(self, widget: QWidget) -> None:
            self.actions_layout.addWidget(widget)

    class _BaseModulePage(SmoothScrollArea):
        def __init__(
            self,
            page_id: str,
            title: str = "",
            subtitle: str = "",
            parent: Optional[QWidget] = None,
        ):
            super().__init__(parent)
            self.page_id = page_id
            self._page_title = title
            self._page_subtitle = subtitle
            self._initialized = False
            self._cleaned_up = False
            self.setObjectName(page_id)
            self.setWidgetResizable(True)
            self.setFrameShape(QFrame.Shape.NoFrame)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.enableTransparentBackground()

            self.view = QWidget(self)
            self.view.setObjectName(f"{page_id}_view")
            self.view.setAutoFillBackground(False)
            self.view.setStyleSheet(f"QWidget#{page_id}_view {{ background: transparent; }}")
            self.setWidget(self.view)

            self.content_layout = QVBoxLayout(self.view)
            self.content_layout.setContentsMargins(36, 20, 36, 36)
            self.content_layout.setSpacing(20)
            self.content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

            self.header = _FallbackPageHeader(title, subtitle, self.view)
            self.content_layout.addWidget(self.header)

        def ensure_initialized(self) -> None:
            if not self._initialized:
                self._initialized = True
                self.init_ui()
                self.init_data()

        def init_ui(self) -> None:
            pass

        def init_data(self) -> None:
            pass

        def on_page_entered(self) -> None:
            self.ensure_initialized()

        def on_page_left(self) -> None:
            pass

        def cleanup(self) -> None:
            self._cleaned_up = True

        def show_info(self, title: str, content: str, duration: int = 3000) -> None:
            InfoBar.info(title, content, isClosable=True, position=InfoBarPosition.TOP_RIGHT, duration=duration, parent=self.window() or self)

        def show_success(self, title: str, content: str, duration: int = 3000) -> None:
            InfoBar.success(title, content, isClosable=True, position=InfoBarPosition.TOP_RIGHT, duration=duration, parent=self.window() or self)

        def show_warning(self, title: str, content: str, duration: int = 4500) -> None:
            InfoBar.warning(title, content, isClosable=True, position=InfoBarPosition.TOP_RIGHT, duration=duration, parent=self.window() or self)

        def show_error(self, title: str, content: str, duration: int = 5000) -> None:
            InfoBar.error(title, content, isClosable=True, position=InfoBarPosition.TOP_RIGHT, duration=duration, parent=self.window() or self)

        def confirm_action(self, title: str, content: str, yes_text: str = "确定", cancel_text: str = "取消") -> bool:
            box = MessageBox(title, content, self.window() or self)
            box.yesButton.setText(yes_text)
            box.cancelButton.setText(cancel_text)
            return bool(box.exec())


from .core.app_discovery import (
    CATEGORY_LABELS,
    DiagnosedProcess,
    DiscoveredApp,
)
from .core.gpu_probe import DualGpuTelemetry
from .core.process_control import is_restart_allowed, restart_application
from .core.registry_prefs import (
    PREF_DGPU,
    PREF_IGPU,
    PREF_LABELS,
    batch_set_gpu_preferences,
    ensure_baseline_snapshot,
    export_prefs_to_json,
    get_baseline_meta,
    import_prefs_from_json,
    is_uwp_key,
    load_scene_state,
    normalize_identifier,
    parse_extra_tokens,
    parse_gpu_pref,
    read_all_gpu_prefs,
    restore_baseline_snapshot,
    save_scene_state,
    set_gpu_preference,
)
from .widgets import GpuSummaryCard, format_mb
from .worker import AppDiscoveryWorker, GpuPrefPollWorker

ROLE_IDENTIFIER = Qt.ItemDataRole.UserRole + 1
ROLE_EXE_PATH = Qt.ItemDataRole.UserRole + 2
ROLE_IS_PROTECTED = Qt.ItemDataRole.UserRole + 3


def _semantic_color(kind: str) -> QColor:
    dark = isDarkTheme()
    palette = {
        "igpu": QColor("#34D399") if dark else QColor("#0E8A58"),
        "dgpu": QColor("#FBBF24") if dark else QColor("#B45309"),
        "warn": QColor("#F87171") if dark else QColor("#C81E1E"),
        "protected": QColor("#60A5FA") if dark else QColor("#1D4ED8"),
        "muted": QColor("#9CA3AF") if dark else QColor("#6B7280"),
    }
    return palette.get(kind, QColor("#E5E7EB") if dark else QColor("#1F2937"))


def _pref_display(
    pref: Optional[int],
    needs_restart: bool = False,
    actual_gpu: str = "",
) -> Tuple[str, str]:
    base = PREF_LABELS.get(pref, f"自定义 ({pref})")
    if needs_restart:
        return f"{base} · 待重启生效", "warn"
    if pref == PREF_IGPU:
        if actual_gpu in ("igpu", "igpu_hybrid"):
            return f"{base} · 已生效", "igpu"
        return base, "igpu"
    if pref == PREF_DGPU:
        if actual_gpu == "dgpu":
            return f"{base} · 已生效", "dgpu"
        return base, "dgpu"
    return base, "muted"


class GpuPrefPage(_BaseModulePage):
    """显卡显存分配助手主页面（支持独立运行与 DM-Toolbox 侧边栏无缝合并）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(
            page_id="gpupref_page",
            title="显卡显存分配助手",
            subtitle="实时识别独显与核显进程占用，将日常软件分流至核显，为游戏与本地 AI 释放满血独显显存",
            parent=parent,
        )
        self._poll_worker: Optional[GpuPrefPollWorker] = None
        self._disc_worker: Optional[AppDiscoveryWorker] = None
        self._icon_provider = QFileIconProvider()
        self._icon_cache: Dict[str, QIcon] = {}

        self._telemetry: Optional[DualGpuTelemetry] = None
        self._diagnosed: List[DiagnosedProcess] = []
        self._all_prefs: Dict[str, str] = {}
        self._recommended_apps: List[DiscoveredApp] = []
        self._start_menu_apps: List[DiscoveredApp] = []
        self._uwp_apps: List[DiscoveredApp] = []
        self._paused: bool = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def init_ui(self) -> None:
        # 页头高频按钮
        self.btn_ai_mode = PrimaryPushButton(FIF.SPEED_HIGH, "AI / 游戏满血省显存", self)
        self.btn_ai_mode.setToolTip("自动保存原始基准快照，并将检测到的日常高显存软件一键绑定到核显（自动跳过游戏与 AI 引擎）")
        self.btn_ai_mode.clicked.connect(self._on_apply_ai_full_mode)
        self.header.add_action(self.btn_ai_mode)

        self.btn_restore_baseline = PushButton(FIF.HISTORY, "恢复原始快照", self)
        self.btn_restore_baseline.setToolTip("一键回滚到首次优化前自动保存的显卡偏好快照")
        self.btn_restore_baseline.clicked.connect(self._on_restore_baseline)
        self.header.add_action(self.btn_restore_baseline)

        # 双显卡实时遥测卡片行
        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)
        self.card_dgpu = GpuSummaryCard("dgpu", self.view)
        self.card_dgpu.quick_action_clicked.connect(self._on_offload_running_dgpu_everyday)
        self.card_igpu = GpuSummaryCard("igpu", self.view)
        self.card_igpu.quick_action_clicked.connect(self._on_jump_pending_restart)
        cards_row.addWidget(self.card_dgpu, 1)
        cards_row.addWidget(self.card_igpu, 1)
        self.content_layout.addLayout(cards_row)

        # 中部 SegmentedWidget 导航条 + 右侧快捷操作
        nav_row = QHBoxLayout()
        nav_row.setSpacing(12)
        self.pivot = SegmentedWidget(self.view)
        self.pivot.addItem("diag", "实时显存诊断", lambda: self._switch_tab(0))
        self.pivot.addItem("recommended", "推荐与开始菜单", lambda: self._switch_tab(1))
        self.pivot.addItem("uwp", "微软商店应用", lambda: self._switch_tab(2))
        self.pivot.addItem("rules", "全部规则与备份", lambda: self._switch_tab(3))
        self.pivot.setCurrentItem("diag")
        nav_row.addWidget(self.pivot, 0, Qt.AlignmentFlag.AlignLeft)
        nav_row.addStretch(1)

        self.btn_add_exe = PushButton(FIF.ADD, "添加任意 .exe", self.view)
        self.btn_add_exe.clicked.connect(self._on_browse_add_exe)
        nav_row.addWidget(self.btn_add_exe)

        self.btn_pause = ToolButton(FIF.PAUSE, self.view)
        self.btn_pause.setToolTip("暂停 / 继续实时显存监控")
        self.btn_pause.clicked.connect(self._on_toggle_pause)
        nav_row.addWidget(self.btn_pause)

        self.btn_refresh = ToolButton(FIF.SYNC, self.view)
        self.btn_refresh.setToolTip("立即刷新显存监控、进程与规则")
        self.btn_refresh.clicked.connect(self._on_force_refresh)
        nav_row.addWidget(self.btn_refresh)
        self.content_layout.addLayout(nav_row)

        # 4 个主视图栈
        self.stack = QStackedWidget(self.view)
        self.stack.addWidget(self._build_diag_tab())
        self.stack.addWidget(self._build_recommended_tab())
        self.stack.addWidget(self._build_uwp_tab())
        self.stack.addWidget(self._build_rules_tab())
        self.content_layout.addWidget(self.stack, 1)

        # 监听主题变化，动态刷新表格语义文字色
        qconfig.themeChanged.connect(self._rerender_all_tables)
        if DM_THEME_SIGNAL is not None:
            try:
                DM_THEME_SIGNAL.theme_changed.connect(self._rerender_all_tables)
            except Exception:
                pass

    def init_data(self) -> None:
        self._all_prefs = read_all_gpu_prefs()
        self._refresh_snapshot_ui()
        self._render_rules_table()

        if os.environ.get("DM_DISABLE_AUTO_SCAN") == "1":
            return

        # 后台启动实时双卡轮询与程序扫描
        self._start_poll_worker()
        self._start_discovery_worker()

    def on_page_entered(self) -> None:
        super().on_page_entered()
        if self._poll_worker is not None:
            self._poll_worker.set_suspended(False)
            self._poll_worker.request_immediate_sample()

    def on_page_left(self) -> None:
        if self._poll_worker is not None:
            self._poll_worker.set_suspended(True)

    def cleanup(self) -> None:
        super().cleanup()
        if self._poll_worker is not None:
            self._poll_worker.stop()
            self._poll_worker.wait(2500)
            self._poll_worker = None
        if self._disc_worker is not None:
            self._disc_worker.wait(1500)
            self._disc_worker = None

    # ------------------------------------------------------------------
    # Tab Builders
    # ------------------------------------------------------------------

    def _configure_table(self, table: TableWidget, headers: Sequence[str]) -> None:
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(list(headers))
        table.setBorderVisible(True)
        table.setBorderRadius(8)
        table.setWordWrap(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(38)
        table.setMinimumHeight(380)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def _build_diag_tab(self) -> QWidget:
        card = SimpleCardWidget(self.stack)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        # 过滤与搜索栏
        top = QHBoxLayout()
        top.setSpacing(10)
        self.diag_filter = ComboBox(card)
        self.diag_filter.addItems([
            "全部 GPU 进程",
            "仅看占用独显的日常软件（建议迁移）",
            "已配置待重启生效",
            "受保护的 AI 与 3D 游戏",
        ])
        self.diag_filter.setMinimumWidth(240)
        self.diag_filter.currentIndexChanged.connect(self._render_diag_table)
        top.addWidget(self.diag_filter)

        self.diag_search = SearchLineEdit(card)
        self.diag_search.setPlaceholderText("搜索进程名、路径或运行时（如 chrome、basalt、CUDA）...")
        self.diag_search.textChanged.connect(self._render_diag_table)
        top.addWidget(self.diag_search, 1)
        lay.addLayout(top)

        # 批量操作栏
        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_igpu = PrimaryPushButton(FIF.LEAF, "设为核显 (省显存)", card)
        btn_igpu.clicked.connect(lambda: self._apply_pref_to_table(self.diag_table, PREF_IGPU))
        btn_igpu_rst = PushButton(FIF.SYNC, "设为核显并立即重启", card)
        btn_igpu_rst.clicked.connect(lambda: self._apply_pref_to_table(self.diag_table, PREF_IGPU, restart_after=True))
        btn_dgpu = PushButton(FIF.SPEED_HIGH, "设为独显 (高性能)", card)
        btn_dgpu.clicked.connect(lambda: self._apply_pref_to_table(self.diag_table, PREF_DGPU))
        btn_def = PushButton(FIF.CANCEL, "恢复默认", card)
        btn_def.clicked.connect(lambda: self._apply_pref_to_table(self.diag_table, None))
        actions.addWidget(btn_igpu)
        actions.addWidget(btn_igpu_rst)
        actions.addWidget(btn_dgpu)
        actions.addWidget(btn_def)
        actions.addStretch(1)
        self.lbl_diag_hint = CaptionLabel("支持 Ctrl / Shift 多选与右键菜单 · 自动跳过系统/AI/游戏进程保护", card)
        actions.addWidget(self.lbl_diag_hint)
        lay.addLayout(actions)

        self.diag_table = TableWidget(card)
        self._configure_table(
            self.diag_table,
            ["程序", "分类 / 保护", "实际运行显卡", "独显显存", "核显显存", "注册表偏好与生效状态"],
        )
        hdr = self.diag_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.diag_table.customContextMenuRequested.connect(
            lambda pos: self._show_table_context_menu(self.diag_table, pos, allow_restart=True)
        )
        lay.addWidget(self.diag_table, 1)
        return card

    def _build_recommended_tab(self) -> QWidget:
        card = SimpleCardWidget(self.stack)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.rec_source_combo = ComboBox(card)
        self.rec_source_combo.addItems([
            "推荐高显存日常软件",
            "开始菜单自动发现的应用",
            "全部已发现桌面软件",
        ])
        self.rec_source_combo.setMinimumWidth(210)
        self.rec_source_combo.currentIndexChanged.connect(self._render_recommended_table)
        top.addWidget(self.rec_source_combo)

        self.rec_search = SearchLineEdit(card)
        self.rec_search.setPlaceholderText("搜索软件名称、分组或安装路径...")
        self.rec_search.textChanged.connect(self._render_recommended_table)
        top.addWidget(self.rec_search, 1)

        btn_rescan = PushButton(FIF.SYNC, "重新扫描", card)
        btn_rescan.clicked.connect(self._start_discovery_worker)
        top.addWidget(btn_rescan)
        lay.addLayout(top)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_all_rec = PrimaryPushButton(FIF.CHECKBOX, "一键推荐软件全设核显", card)
        btn_all_rec.clicked.connect(self._on_apply_all_recommended)
        btn_sel_igpu = PushButton(FIF.LEAF, "选中设为核显", card)
        btn_sel_igpu.clicked.connect(lambda: self._apply_pref_to_table(self.rec_table, PREF_IGPU))
        btn_sel_rst = PushButton(FIF.SYNC, "设核显并重启", card)
        btn_sel_rst.clicked.connect(lambda: self._apply_pref_to_table(self.rec_table, PREF_IGPU, restart_after=True))
        btn_sel_dgpu = PushButton(FIF.SPEED_HIGH, "选中设为独显", card)
        btn_sel_dgpu.clicked.connect(lambda: self._apply_pref_to_table(self.rec_table, PREF_DGPU))
        btn_sel_def = PushButton(FIF.CANCEL, "恢复默认", card)
        btn_sel_def.clicked.connect(lambda: self._apply_pref_to_table(self.rec_table, None))
        actions.addWidget(btn_all_rec)
        actions.addWidget(btn_sel_igpu)
        actions.addWidget(btn_sel_rst)
        actions.addWidget(btn_sel_dgpu)
        actions.addWidget(btn_sel_def)
        actions.addStretch(1)
        lay.addLayout(actions)

        self.rec_table = TableWidget(card)
        self._configure_table(
            self.rec_table,
            ["软件名称", "分组", "当前绑定", "说明", "可执行路径"],
        )
        hdr = self.rec_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.rec_table.customContextMenuRequested.connect(
            lambda pos: self._show_table_context_menu(self.rec_table, pos, allow_restart=True)
        )
        lay.addWidget(self.rec_table, 1)
        return card

    def _build_uwp_tab(self) -> QWidget:
        card = SimpleCardWidget(self.stack)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.uwp_search = SearchLineEdit(card)
        self.uwp_search.setPlaceholderText("搜索微软商店 / MSIX 应用名称或 AUMID（如 Codex、Armoury Crate）...")
        self.uwp_search.textChanged.connect(self._render_uwp_table)
        top.addWidget(self.uwp_search, 1)

        btn_rescan = PushButton(FIF.SYNC, "重新扫描商店应用", card)
        btn_rescan.clicked.connect(self._start_discovery_worker)
        top.addWidget(btn_rescan)
        lay.addLayout(top)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_igpu = PrimaryPushButton(FIF.LEAF, "设为核显 (省显存)", card)
        btn_igpu.clicked.connect(lambda: self._apply_pref_to_table(self.uwp_table, PREF_IGPU))
        btn_rst = PushButton(FIF.SYNC, "设为核显并重启", card)
        btn_rst.clicked.connect(lambda: self._apply_pref_to_table(self.uwp_table, PREF_IGPU, restart_after=True))
        btn_dgpu = PushButton(FIF.SPEED_HIGH, "设为独显", card)
        btn_dgpu.clicked.connect(lambda: self._apply_pref_to_table(self.uwp_table, PREF_DGPU))
        btn_def = PushButton(FIF.CANCEL, "恢复默认", card)
        btn_def.clicked.connect(lambda: self._apply_pref_to_table(self.uwp_table, None))
        actions.addWidget(btn_igpu)
        actions.addWidget(btn_rst)
        actions.addWidget(btn_dgpu)
        actions.addWidget(btn_def)
        actions.addStretch(1)
        lay.addLayout(actions)

        self.uwp_table = TableWidget(card)
        self._configure_table(
            self.uwp_table,
            ["商店应用名称", "状态 / 来源", "当前绑定", "AUMID (Windows 注册表键)"],
        )
        hdr = self.uwp_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.uwp_table.customContextMenuRequested.connect(
            lambda pos: self._show_table_context_menu(self.uwp_table, pos, allow_restart=True)
        )
        lay.addWidget(self.uwp_table, 1)
        return card

    def _build_rules_tab(self) -> QWidget:
        wrap = QWidget(self.stack)
        wrap.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)

        # 情景快照与备份设置组
        group = SettingCardGroup("情景预设与注册表安全管理", wrap)

        self.card_baseline = PrimaryPushSettingCard(
            "更新基准快照",
            FIF.SAVE,
            "初始基准快照",
            "尚未创建初始快照（首次一键优化时将自动备份）",
            group,
        )
        self.card_baseline.clicked.connect(self._on_save_baseline_now)
        group.addSettingCard(self.card_baseline)

        self.card_export = PushSettingCard(
            "导出 JSON",
            FIF.DOWNLOAD,
            "导出全部显卡偏好备份",
            "将 HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences 完整导出为 JSON 文件",
            group,
        )
        self.card_export.clicked.connect(self._on_export_backup)
        group.addSettingCard(self.card_export)

        self.card_import = PushSettingCard(
            "导入恢复",
            FIF.FOLDER,
            "从备份 JSON 恢复规则",
            "无损写回备份文件中的规则，支持合并写回或完整覆盖",
            group,
        )
        self.card_import.clicked.connect(self._on_import_backup)
        group.addSettingCard(self.card_import)

        self.card_win_settings = PushSettingCard(
            "打开系统设置",
            FIF.SETTING,
            "Windows 原生「显示卡」设置页",
            "快速跳转到系统设置核对同步效果（本工具直接读写同一原生注册表）",
            group,
        )
        self.card_win_settings.clicked.connect(self._on_open_windows_graphics_settings)
        group.addSettingCard(self.card_win_settings)

        lay.addWidget(group)

        # 全部注册表规则卡片
        rules_card = SimpleCardWidget(wrap)
        rlay = QVBoxLayout(rules_card)
        rlay.setContentsMargins(18, 16, 18, 16)
        rlay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.rules_title = StrongBodyLabel("Windows 注册表全部显卡偏好规则", rules_card)
        top.addWidget(self.rules_title)
        top.addStretch(1)
        self.rules_search = SearchLineEdit(rules_card)
        self.rules_search.setPlaceholderText("搜索程序名、路径、AUMID 或 AutoHDREnable...")
        self.rules_search.setMinimumWidth(300)
        self.rules_search.textChanged.connect(self._render_rules_table)
        top.addWidget(self.rules_search)
        rlay.addLayout(top)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_igpu = PrimaryPushButton(FIF.LEAF, "设为核显", rules_card)
        btn_igpu.clicked.connect(lambda: self._apply_pref_to_table(self.rules_table, PREF_IGPU))
        btn_dgpu = PushButton(FIF.SPEED_HIGH, "设为独显", rules_card)
        btn_dgpu.clicked.connect(lambda: self._apply_pref_to_table(self.rules_table, PREF_DGPU))
        btn_def = PushButton(FIF.DELETE, "清除显卡绑定 (保留 AutoHDR)", rules_card)
        btn_def.clicked.connect(lambda: self._apply_pref_to_table(self.rules_table, None))
        actions.addWidget(btn_igpu)
        actions.addWidget(btn_dgpu)
        actions.addWidget(btn_def)
        actions.addStretch(1)
        rlay.addLayout(actions)

        self.rules_table = TableWidget(rules_card)
        self._configure_table(
            self.rules_table,
            ["程序 / 应用", "类型", "显卡偏好", "保留的其他系统键值", "注册表键名 (路径 / AUMID)"],
        )
        hdr = self.rules_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.rules_table.customContextMenuRequested.connect(
            lambda pos: self._show_table_context_menu(self.rules_table, pos, allow_restart=False)
        )
        rlay.addWidget(self.rules_table, 1)
        lay.addWidget(rules_card, 1)
        return wrap

    # ------------------------------------------------------------------
    # Workers & Data Refresh
    # ------------------------------------------------------------------

    def _start_poll_worker(self) -> None:
        if self._poll_worker is not None and self._poll_worker.isRunning():
            return
        self._poll_worker = GpuPrefPollWorker(interval=2.0, parent=self)
        self._poll_worker.sampled.connect(self._on_telemetry_sampled)
        self._poll_worker.error_occurred.connect(self._on_poll_error)
        self._poll_worker.start()

    def _start_discovery_worker(self) -> None:
        if self._disc_worker is not None and self._disc_worker.isRunning():
            return
        running_exes = [d.exe_path for d in self._diagnosed if d.exe_path]
        running_aumids = [(d.name, d.aumid) for d in self._diagnosed if d.is_uwp and d.aumid]
        self._disc_worker = AppDiscoveryWorker(
            running_exes=running_exes,
            running_aumids=running_aumids,
            parent=self,
        )
        self._disc_worker.discovered.connect(self._on_apps_discovered)
        self._disc_worker.failed.connect(lambda err: self.show_warning("扫描提示", f"程序扫描遇到问题：{err}"))
        self._disc_worker.start()

    def _on_telemetry_sampled(
        self,
        telemetry: DualGpuTelemetry,
        diagnosed: List[DiagnosedProcess],
        all_prefs: Dict[str, str],
    ) -> None:
        self._telemetry = telemetry
        self._diagnosed = diagnosed
        self._all_prefs = all_prefs

        # 汇总统计给顶部双卡概览卡片
        offload_items = [d for d in diagnosed if d.recommend_offload]
        offload_mb = sum(d.dgpu_vram_mb for d in offload_items)
        protected_cnt = sum(1 for d in diagnosed if d.category in ("ai", "game"))
        pending_restart_cnt = sum(1 for d in diagnosed if d.needs_restart)
        igpu_rule_cnt = sum(1 for v in all_prefs.values() if parse_gpu_pref(v) == PREF_IGPU)

        self.card_dgpu.update_dgpu(
            telemetry.dgpu,
            offload_count=len(offload_items),
            offload_vram_mb=offload_mb,
            protected_count=protected_cnt,
        )
        self.card_igpu.update_igpu(
            telemetry.igpu,
            igpu_rule_count=igpu_rule_cnt,
            pending_restart_count=pending_restart_cnt,
        )

        self._render_diag_table()
        # 仅在规则页可见或规则数变化时轻量刷新其他表格
        self._sync_discovered_prefs()
        if self.stack.currentIndex() == 3:
            self._render_rules_table()

    def _on_poll_error(self, msg: str) -> None:
        self.lbl_diag_hint.setText(f"采样异常：{msg}")

    def _on_apps_discovered(
        self,
        recommended: List[DiscoveredApp],
        start_menu: List[DiscoveredApp],
        uwp: List[DiscoveredApp],
        all_prefs: Dict[str, str],
    ) -> None:
        self._recommended_apps = recommended
        self._start_menu_apps = start_menu
        self._uwp_apps = uwp
        self._all_prefs = all_prefs
        self._render_recommended_table()
        self._render_uwp_table()
        self._render_rules_table()

    def _sync_discovered_prefs(self) -> None:
        from .core.registry_prefs import lookup_pref, lookup_raw

        for bucket in (self._recommended_apps, self._start_menu_apps, self._uwp_apps):
            for app in bucket:
                app.configured_pref = lookup_pref(self._all_prefs, app.identifier)
                app.raw_value = lookup_raw(self._all_prefs, app.identifier)
        if self.stack.currentIndex() == 1:
            self._render_recommended_table()
        elif self.stack.currentIndex() == 2:
            self._render_uwp_table()

    def _get_exe_icon(self, exe_path: str, is_uwp: bool = False) -> QIcon:
        if exe_path and os.path.isfile(exe_path):
            key = exe_path.lower()
            cached = self._icon_cache.get(key)
            if cached is not None:
                return cached
            icon = self._icon_provider.icon(QFileInfo(exe_path))
            self._icon_cache[key] = icon
            return icon
        return FIF.APPLICATION.icon() if not is_uwp else FIF.TILES.icon()

    # ------------------------------------------------------------------
    # Table Rendering (preserving selection across live refreshes!)
    # ------------------------------------------------------------------

    def _selected_identifiers(self, table: TableWidget) -> set[str]:
        selected: set[str] = set()
        for idx in table.selectionModel().selectedRows():
            item = table.item(idx.row(), 0)
            if item is not None:
                ident = item.data(ROLE_IDENTIFIER)
                if ident:
                    selected.add(str(ident).lower())
        return selected

    def _restore_selection(self, table: TableWidget, selected_keys: set[str]) -> None:
        if not selected_keys:
            return
        sm = table.selectionModel()
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item is not None and str(item.data(ROLE_IDENTIFIER) or "").lower() in selected_keys:
                sm.select(
                    table.model().index(row, 0),
                    sm.SelectionFlag.Select | sm.SelectionFlag.Rows,
                )

    def _rerender_all_tables(self) -> None:
        self._render_diag_table()
        self._render_recommended_table()
        self._render_uwp_table()
        self._render_rules_table()

    def _render_diag_table(self) -> None:
        selected = self._selected_identifiers(self.diag_table)
        scroll_val = self.diag_table.verticalScrollBar().value()

        mode = self.diag_filter.currentIndex()
        q = self.diag_search.text().strip().lower()

        rows: List[DiagnosedProcess] = []
        for d in self._diagnosed:
            if mode == 1 and not d.recommend_offload:
                continue
            if mode == 2 and not d.needs_restart:
                continue
            if mode == 3 and d.category not in ("ai", "game"):
                continue
            if q:
                hay = f"{d.display_name} {d.name} {d.identifier} {' '.join(d.runtimes)} {d.inside}".lower()
                if q not in hay:
                    continue
            rows.append(d)

        self.diag_table.setUpdatesEnabled(False)
        self.diag_table.setRowCount(len(rows))
        for r, d in enumerate(rows):
            proc_suffix = f" ×{len(d.pids)}" if len(d.pids) > 1 else ""
            item0 = QTableWidgetItem(self._get_exe_icon(d.exe_path, d.is_uwp), f"{d.display_name}{proc_suffix}")
            item0.setData(ROLE_IDENTIFIER, d.identifier)
            item0.setData(ROLE_EXE_PATH, d.exe_path)
            item0.setData(ROLE_IS_PROTECTED, d.is_protected)
            tip_lines = [f"标识: {d.identifier}", f"说明: {d.reason}"]
            if d.runtimes:
                tip_lines.append(f"运行时: {', '.join(d.runtimes)}")
            if d.inside:
                tip_lines.append(f"内容: {d.inside}")
            item0.setToolTip("\n".join(tip_lines))
            self.diag_table.setItem(r, 0, item0)

            cat_txt = CATEGORY_LABELS.get(d.category, d.category)
            if d.category == "ai":
                cat_txt += " · 保护"
            elif d.category == "game":
                cat_txt += " · 保护"
            elif d.category == "system":
                cat_txt += " · 锁定"
            elif d.recommend_offload:
                cat_txt += " · 建议迁核显"
            item1 = QTableWidgetItem(cat_txt)
            if d.category in ("ai", "game"):
                item1.setForeground(_semantic_color("protected"))
            elif d.recommend_offload:
                item1.setForeground(_semantic_color("dgpu"))
            elif d.category == "system":
                item1.setForeground(_semantic_color("muted"))
            self.diag_table.setItem(r, 1, item1)

            gpu_map = {
                "dgpu": ("独显 (dGPU)", "dgpu"),
                "igpu": ("核显 (iGPU)", "igpu"),
                "igpu_hybrid": ("核显渲染 (混合输出)", "igpu"),
                "both": ("混合 (独显+核显)", "dgpu"),
                "none": ("空闲 / 极低", "muted"),
            }
            gpu_txt, gpu_col = gpu_map.get(d.actual_gpu, (d.actual_gpu, "muted"))
            item2 = QTableWidgetItem(gpu_txt)
            item2.setForeground(_semantic_color(gpu_col))
            if d.actual_gpu == "igpu_hybrid":
                item2.setToolTip(
                    f"主渲染已成功运行在核显（{format_mb(d.igpu_vram_mb + d.igpu_shared_mb)}）；\n"
                    f"独显上的 {format_mb(d.dgpu_vram_mb)} 仅为显示器跨卡画面输出所需的 WDDM 帧缓冲，属正常现象。"
                )
            self.diag_table.setItem(r, 2, item2)

            dgpu_str = format_mb(d.dgpu_vram_mb) if d.dgpu_vram_mb >= 0.5 else "—"
            item3 = QTableWidgetItem(dgpu_str)
            item3.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if d.dgpu_vram_mb >= 50.0 and d.recommend_offload:
                item3.setForeground(_semantic_color("warn"))
            elif d.actual_gpu == "igpu_hybrid":
                item3.setForeground(_semantic_color("muted"))
                item3.setToolTip("WDDM 跨卡输出缓冲（非主渲染占用）")
            elif d.dgpu_vram_mb >= 1.0:
                item3.setForeground(_semantic_color("dgpu"))
            self.diag_table.setItem(r, 3, item3)

            igpu_parts = []
            if d.igpu_vram_mb >= 0.5:
                igpu_parts.append(f"专用 {format_mb(d.igpu_vram_mb)}")
            if d.igpu_shared_mb >= 1.0:
                igpu_parts.append(f"共享 {format_mb(d.igpu_shared_mb)}")
            item4 = QTableWidgetItem(" + ".join(igpu_parts) if igpu_parts else "—")
            item4.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if igpu_parts:
                item4.setForeground(_semantic_color("igpu"))
                item4.setToolTip(
                    f"核显专用显存: {format_mb(d.igpu_vram_mb)}\n"
                    f"核显共享内存: {format_mb(d.igpu_shared_mb)}"
                )
            self.diag_table.setItem(r, 4, item4)

            pref_txt, pref_col = _pref_display(d.configured_pref, d.needs_restart, d.actual_gpu)
            item5 = QTableWidgetItem(pref_txt)
            item5.setForeground(_semantic_color(pref_col))
            self.diag_table.setItem(r, 5, item5)

        self._restore_selection(self.diag_table, selected)
        self.diag_table.verticalScrollBar().setValue(scroll_val)
        self.diag_table.setUpdatesEnabled(True)

    def _render_recommended_table(self) -> None:
        selected = self._selected_identifiers(self.rec_table)
        mode = self.rec_source_combo.currentIndex()
        q = self.rec_search.text().strip().lower()

        if mode == 0:
            src = self._recommended_apps
        elif mode == 1:
            src = self._start_menu_apps
        else:
            src = self._recommended_apps + self._start_menu_apps

        rows = [
            app for app in src
            if not q or q in f"{app.display_name} {app.group} {app.note} {app.identifier}".lower()
        ]

        self.rec_table.setUpdatesEnabled(False)
        self.rec_table.setRowCount(len(rows))
        for r, app in enumerate(rows):
            item0 = QTableWidgetItem(self._get_exe_icon(app.exe_path, app.is_uwp), app.display_name)
            item0.setData(ROLE_IDENTIFIER, app.identifier)
            item0.setData(ROLE_EXE_PATH, app.exe_path)
            item0.setData(ROLE_IS_PROTECTED, False)
            self.rec_table.setItem(r, 0, item0)

            self.rec_table.setItem(r, 1, QTableWidgetItem(app.group))

            pref_txt, pref_col = _pref_display(app.configured_pref)
            item2 = QTableWidgetItem(pref_txt)
            item2.setForeground(_semantic_color(pref_col))
            self.rec_table.setItem(r, 2, item2)

            self.rec_table.setItem(r, 3, QTableWidgetItem(app.note))
            item4 = QTableWidgetItem(app.identifier)
            item4.setToolTip(app.identifier)
            self.rec_table.setItem(r, 4, item4)

        self._restore_selection(self.rec_table, selected)
        self.rec_table.setUpdatesEnabled(True)

    def _render_uwp_table(self) -> None:
        selected = self._selected_identifiers(self.uwp_table)
        q = self.uwp_search.text().strip().lower()
        rows = [
            app for app in self._uwp_apps
            if not q or q in f"{app.display_name} {app.group} {app.identifier}".lower()
        ]

        self.uwp_table.setUpdatesEnabled(False)
        self.uwp_table.setRowCount(len(rows))
        for r, app in enumerate(rows):
            item0 = QTableWidgetItem(self._get_exe_icon(app.exe_path, True), app.display_name)
            item0.setData(ROLE_IDENTIFIER, app.identifier)
            item0.setData(ROLE_EXE_PATH, app.exe_path)
            item0.setData(ROLE_IS_PROTECTED, False)
            self.uwp_table.setItem(r, 0, item0)

            self.uwp_table.setItem(r, 1, QTableWidgetItem(app.group))

            pref_txt, pref_col = _pref_display(app.configured_pref)
            item2 = QTableWidgetItem(pref_txt)
            item2.setForeground(_semantic_color(pref_col))
            self.uwp_table.setItem(r, 2, item2)

            item3 = QTableWidgetItem(app.identifier)
            item3.setToolTip(app.identifier)
            self.uwp_table.setItem(r, 3, item3)

        self._restore_selection(self.uwp_table, selected)
        self.uwp_table.setUpdatesEnabled(True)

    def _render_rules_table(self) -> None:
        selected = self._selected_identifiers(self.rules_table)
        q = self.rules_search.text().strip().lower()

        entries = sorted(
            self._all_prefs.items(),
            key=lambda kv: (0 if parse_gpu_pref(kv[1]) == PREF_IGPU else 1, Path(kv[0]).name.lower()),
        )
        rows = [
            (k, v) for k, v in entries
            if not q or q in f"{k} {v}".lower()
        ]
        self.rules_title.setText(f"Windows 注册表全部显卡偏好规则（共 {len(self._all_prefs)} 条）")

        self.rules_table.setUpdatesEnabled(False)
        self.rules_table.setRowCount(len(rows))
        for r, (key, raw) in enumerate(rows):
            uwp = is_uwp_key(key)
            disp = key.split("_")[0].split(".")[-1] if uwp else Path(key).stem
            exe = "" if uwp else key
            item0 = QTableWidgetItem(self._get_exe_icon(exe, uwp), disp)
            item0.setData(ROLE_IDENTIFIER, key)
            item0.setData(ROLE_EXE_PATH, exe)
            item0.setData(ROLE_IS_PROTECTED, False)
            self.rules_table.setItem(r, 0, item0)

            self.rules_table.setItem(r, 1, QTableWidgetItem("商店 UWP" if uwp else "Win32 程序"))

            pref = parse_gpu_pref(raw)
            pref_txt, pref_col = _pref_display(pref)
            item2 = QTableWidgetItem(pref_txt)
            item2.setForeground(_semantic_color(pref_col))
            self.rules_table.setItem(r, 2, item2)

            extras = "; ".join(parse_extra_tokens(raw)) or "—"
            self.rules_table.setItem(r, 3, QTableWidgetItem(extras))

            item4 = QTableWidgetItem(key)
            item4.setToolTip(f"{key}\n原始值: {raw}")
            self.rules_table.setItem(r, 4, item4)

        self._restore_selection(self.rules_table, selected)
        self.rules_table.setUpdatesEnabled(True)

    def _refresh_snapshot_ui(self) -> None:
        meta = get_baseline_meta()
        state = load_scene_state()
        if meta.exists:
            scene_tag = "当前：AI / 游戏满血模式" if state.get("active_scene") == "ai_full" else "当前：标准 / 基准状态"
            self.card_baseline.setContent(
                f"已备份初始快照（{meta.created_at}，含 {meta.rule_count} 条原始规则）· {scene_tag}"
            )
            self.btn_restore_baseline.setEnabled(True)
        else:
            self.card_baseline.setContent("尚未创建初始基准快照（首次执行一键省显存时将自动创建）")
            self.btn_restore_baseline.setEnabled(False)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _reload_registry_and_refresh(self) -> None:
        self._all_prefs = read_all_gpu_prefs()
        self._refresh_snapshot_ui()
        self._sync_discovered_prefs()
        self._render_rules_table()
        if self._poll_worker is not None:
            self._poll_worker.request_immediate_sample()

    def _extract_selected_targets(self, table: TableWidget) -> List[Tuple[str, str, str, bool]]:
        targets: List[Tuple[str, str, str, bool]] = []
        seen: set[str] = set()
        for idx in table.selectionModel().selectedRows():
            item = table.item(idx.row(), 0)
            if item is None:
                continue
            ident = str(item.data(ROLE_IDENTIFIER) or "")
            exe = str(item.data(ROLE_EXE_PATH) or "")
            prot = bool(item.data(ROLE_IS_PROTECTED))
            name = item.text()
            if ident and ident.lower() not in seen:
                seen.add(ident.lower())
                targets.append((ident, exe, name, prot))
        return targets

    def _apply_pref_to_table(
        self,
        table: TableWidget,
        pref: Optional[int],
        *,
        restart_after: bool = False,
    ) -> None:
        targets = self._extract_selected_targets(table)
        if not targets:
            self.show_info("未选中程序", "请先在列表中点击选中一个或多个程序。")
            return

        # 若用户把受保护的 AI / 游戏 / 系统进程设为核显，弹出明确防误伤确认
        if pref == PREF_IGPU:
            protected_names = [name for _, _, name, prot in targets if prot]
            if protected_names:
                ok = self.confirm_action(
                    "检测到受保护进程",
                    "以下程序属于【AI 推理 / 3D 游戏 / 系统核心】，强制设为核显可能导致性能大幅下降或异常：\n\n"
                    + "\n".join(f"• {n}" for n in protected_names[:8])
                    + "\n\n确定仍要继续吗？",
                    yes_text="仍要修改",
                    cancel_text="取消",
                )
                if not ok:
                    return

        ensure_baseline_snapshot()
        count = batch_set_gpu_preferences([t[0] for t in targets], pref)
        label = PREF_LABELS.get(pref, "恢复默认")

        if restart_after:
            restartable = [(ident, exe, name) for ident, exe, name, _ in targets if is_restart_allowed(ident, exe)[0]]
            skipped = [name for ident, exe, name, _ in targets if not is_restart_allowed(ident, exe)[0]]
            if restartable:
                msg = "将关闭并重新拉起以下软件以立即释放独显显存（请先保存未保存内容）：\n\n"
                msg += "\n".join(f"• {name}" for _, _, name in restartable[:10])
                if skipped:
                    msg += f"\n\n（已自动跳过 {len(skipped)} 个系统核心或无路径进程）"
                if self.confirm_action("确认立即重启软件", msg, yes_text="立即重启", cancel_text="稍后手动重启"):
                    ok_cnt = 0
                    fail_msgs: List[str] = []
                    for ident, exe, _ in restartable:
                        res = restart_application(ident, exe_path=exe)
                        if res.success:
                            ok_cnt += 1
                        else:
                            fail_msgs.append(res.message)
                    if fail_msgs:
                        self.show_warning("部分软件重启未完成", f"已设置 {count} 项为【{label}】，重启成功 {ok_cnt} 项；提示：{fail_msgs[0]}")
                    else:
                        self.show_success("设置并重启完成", f"已将 {count} 项设为【{label}】，并安全重启了 {ok_cnt} 个软件")
                    self._reload_registry_and_refresh()
                    return

        self.show_success("显卡偏好已更新", f"已将 {count} 个程序设为【{label}】（重启对应软件后生效）")
        self._reload_registry_and_refresh()

    def _on_apply_ai_full_mode(self) -> None:
        """情景预设：AI / 游戏满血省显存模式（推荐日常软件 + 当前占用独显的日常软件全部走核显，跳过 AI/游戏/系统）。"""
        candidate_map: Dict[str, Tuple[str, str]] = {}
        for app in self._recommended_apps:
            candidate_map[app.identifier.lower()] = (app.identifier, app.display_name)
        for d in self._diagnosed:
            if d.recommend_offload and not d.is_protected:
                candidate_map[d.identifier.lower()] = (d.identifier, d.display_name)

        if not candidate_map:
            self.show_info("暂无可迁移日常软件", "未检测到已安装的预设日常软件，也无日常软件占用独显。")
            return

        names = [v[1] for v in candidate_map.values()]
        preview = "\n".join(f"• {n}" for n in names[:14])
        if len(names) > 14:
            preview += f"\n… 等共 {len(names)} 个日常软件"

        if not self.confirm_action(
            "启用「AI / 游戏满血省显存」模式",
            f"将自动保存原始基准快照，并把以下 {len(names)} 个日常软件全部绑定至【核显 / 节能】以释放独显显存：\n\n"
            f"{preview}\n\n"
            "所有已识别的 3D 游戏、本地 AI 推理引擎（如 Basalt / ComfyUI / Ollama）及系统核心进程均会被自动跳过保护。",
            yes_text="一键应用",
            cancel_text="取消",
        ):
            return

        ensure_baseline_snapshot()
        count = batch_set_gpu_preferences([v[0] for v in candidate_map.values()], PREF_IGPU)
        save_scene_state("ai_full", extra={"applied_count": count})
        self.show_success(
            "已启用 AI / 游戏满血省显存模式",
            f"已将 {count} 个日常软件绑定至核显；重启对应软件或下次开机后显存即全部释放给游戏与本地 AI。",
            duration=5000,
        )
        self._reload_registry_and_refresh()

    def _on_offload_running_dgpu_everyday(self) -> None:
        targets = [d for d in self._diagnosed if d.recommend_offload and not d.is_protected]
        if not targets:
            self.show_info("独显已纯净", "当前没有检测到正在占用独显的日常软件。")
            return
        total_mb = sum(d.dgpu_vram_mb for d in targets)
        preview = "\n".join(f"• {d.display_name}（当前占独显 {format_mb(d.dgpu_vram_mb)}）" for d in targets[:12])
        if not self.confirm_action(
            "迁移当前占用独显的日常软件",
            f"发现 {len(targets)} 个日常软件正在占用约 {format_mb(total_mb)} 独显显存：\n\n{preview}\n\n"
            "是否全部绑定到【核显 / 节能】？",
            yes_text="立即绑定核显",
            cancel_text="取消",
        ):
            return
        ensure_baseline_snapshot()
        count = batch_set_gpu_preferences([d.identifier for d in targets], PREF_IGPU)
        self.show_success("已绑定至核显", f"已迁移 {count} 个程序；可在「实时显存诊断」中选中它们一键重启立刻生效。")
        self._reload_registry_and_refresh()

    def _switch_tab(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        if index == 0:
            self._render_diag_table()
        elif index == 1:
            self._render_recommended_table()
        elif index == 2:
            self._render_uwp_table()
        elif index == 3:
            self._render_rules_table()

    def _on_jump_pending_restart(self) -> None:
        self.pivot.setCurrentItem("diag")
        self._switch_tab(0)
        self.diag_filter.setCurrentIndex(2)

    def _on_apply_all_recommended(self) -> None:
        if not self._recommended_apps:
            self.show_info("提示", "未检测到预设日常软件，可切换到「开始菜单」视图或手动添加 .exe。")
            return
        preview = "\n".join(f"• {a.display_name}" for a in self._recommended_apps[:14])
        if not self.confirm_action(
            "一键推荐软件走核显",
            f"将把以下 {len(self._recommended_apps)} 个已安装日常软件绑定到【核显 / 节能】：\n\n{preview}\n\n确认继续吗？",
            yes_text="全部设为核显",
            cancel_text="取消",
        ):
            return
        ensure_baseline_snapshot()
        count = batch_set_gpu_preferences([a.identifier for a in self._recommended_apps], PREF_IGPU)
        self.show_success("批量绑定完成", f"已将 {count} 个常用软件设为核显（重启对应软件或电脑后生效）")
        self._reload_registry_and_refresh()

    def _on_save_baseline_now(self) -> None:
        meta = ensure_baseline_snapshot(force=True)
        self._refresh_snapshot_ui()
        self.show_success("基准快照已更新", f"已保存当前 {meta.rule_count} 条显卡偏好作为新的初始基准快照")

    def _on_restore_baseline(self) -> None:
        meta = get_baseline_meta()
        if not meta.exists:
            self.show_info("暂无快照", "尚未保存初始基准快照，可先在「全部规则与备份」中手动保存。")
            return
        if not self.confirm_action(
            "恢复原始基准快照",
            f"将把注册表显卡偏好恢复到 {meta.created_at} 备份的初始状态（含 {meta.rule_count} 条原始规则）。\n"
            "过程中会自动保留 AutoHDREnable 等非显卡偏好系统键值，确认恢复吗？",
            yes_text="立即恢复",
            cancel_text="取消",
        ):
            return
        try:
            written, cleared = restore_baseline_snapshot()
            self.show_success("已恢复原始快照", f"恢复写回 {written} 条规则，清除新增的 {cleared} 条核显绑定")
            self._reload_registry_and_refresh()
        except Exception as exc:
            self.show_error("恢复失败", str(exc))

    def _on_browse_add_exe(self) -> None:
        exe_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要绑定显卡偏好的程序 (.exe)",
            "",
            "可执行文件 (*.exe);;所有文件 (*.*)",
        )
        if not exe_path:
            return
        norm = normalize_identifier(exe_path)

        dlg = MessageBoxBase(self.window() or self)
        dlg.widget.setMinimumWidth(460)
        dlg.viewLayout.addWidget(StrongBodyLabel("选择显卡偏好", dlg))
        path_lbl = CaptionLabel(norm, dlg)
        path_lbl.setWordWrap(True)
        dlg.viewLayout.addWidget(path_lbl)
        combo = ComboBox(dlg)
        combo.addItems(["核显 / 节能（推荐：释放独显显存）", "独显 / 高性能（游戏与 AI 专用）"])
        combo.setCurrentIndex(0)
        dlg.viewLayout.addWidget(combo)
        dlg.yesButton.setText("确定绑定")
        dlg.cancelButton.setText("取消")

        if not dlg.exec():
            return
        pref = PREF_IGPU if combo.currentIndex() == 0 else PREF_DGPU
        ensure_baseline_snapshot()
        set_gpu_preference(norm, pref)
        self.show_success("已添加规则", f"{Path(norm).name} → {PREF_LABELS[pref]}")
        self._reload_registry_and_refresh()

    def _on_export_backup(self) -> None:
        default_name = f"gpu_prefs_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        out, _ = QFileDialog.getSaveFileName(
            self,
            "导出 Windows 显卡偏好备份",
            default_name,
            "JSON 文件 (*.json)",
        )
        if not out:
            return
        try:
            cnt = export_prefs_to_json(out)
            self.show_success("导出成功", f"已导出 {cnt} 条规则到 {Path(out).name}")
        except Exception as exc:
            self.show_error("导出失败", str(exc))

    def _on_import_backup(self) -> None:
        src, _ = QFileDialog.getOpenFileName(
            self,
            "选择要恢复的显卡偏好备份 JSON",
            "",
            "JSON 文件 (*.json)",
        )
        if not src:
            return
        if not self.confirm_action(
            "确认导入恢复备份",
            f"将从 {Path(src).name} 恢复显卡偏好规则到 Windows 注册表，是否继续？",
            yes_text="确认导入",
            cancel_text="取消",
        ):
            return
        try:
            ensure_baseline_snapshot()
            written, _ = import_prefs_from_json(src, delete_missing=False)
            self.show_success("导入完成", f"已写回 {written} 条规则")
            self._reload_registry_and_refresh()
        except Exception as exc:
            self.show_error("导入失败", str(exc))

    def _on_open_windows_graphics_settings(self) -> None:
        try:
            os.startfile("ms-settings:display-advancedgraphics")
        except Exception as exc:
            self.show_error("打开失败", str(exc))

    def _on_toggle_pause(self) -> None:
        self._paused = not self._paused
        self.btn_pause.setIcon(FIF.PLAY if self._paused else FIF.PAUSE)
        if self._poll_worker is not None:
            self._poll_worker.set_paused(self._paused)
        self.show_info("实时监控", "已暂停实时显存轮询" if self._paused else "已恢复实时显存轮询", duration=2000)

    def _on_force_refresh(self) -> None:
        self._reload_registry_and_refresh()
        self._start_discovery_worker()
        self.show_info("刷新中", "已触发双显卡显存与程序列表刷新", duration=1800)

    def _show_table_context_menu(self, table: TableWidget, pos, *, allow_restart: bool) -> None:
        if not table.selectionModel().selectedRows():
            idx = table.indexAt(pos)
            if idx.isValid():
                table.selectRow(idx.row())
        targets = self._extract_selected_targets(table)
        if not targets:
            return

        menu = RoundMenu(parent=self)
        menu.addAction(Action(FIF.LEAF, "设为核显 / 节能 (省显存)", triggered=lambda: self._apply_pref_to_table(table, PREF_IGPU)))
        if allow_restart:
            menu.addAction(Action(FIF.SYNC, "设为核显并立即重启软件", triggered=lambda: self._apply_pref_to_table(table, PREF_IGPU, restart_after=True)))
        menu.addAction(Action(FIF.SPEED_HIGH, "设为独显 / 高性能", triggered=lambda: self._apply_pref_to_table(table, PREF_DGPU)))
        menu.addAction(Action(FIF.CANCEL, "恢复系统默认", triggered=lambda: self._apply_pref_to_table(table, None)))

        exe_first = targets[0][1]
        if exe_first and os.path.isfile(exe_first):
            menu.addSeparator()
            menu.addAction(
                Action(
                    FIF.FOLDER,
                    "在资源管理器中打开位置",
                    triggered=lambda: subprocess.Popen(["explorer.exe", f"/select,{exe_first}"]),
                )
            )
        menu.exec(table.viewport().mapToGlobal(pos))
