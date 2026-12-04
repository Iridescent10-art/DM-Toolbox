# -*- coding: utf-8 -*-
"""
DLSS Swapper Style Game Detail & Dual Injection Dialog (GameControl.xaml).
==========================================================================
Clean WinUI 3 / Fluent 2 two-column modal with monochrome vector icons (zero emojis):
  - Left: 210x315 (2:3) poster cover + '自定义封面' + live status readout
  - Right: Name, Target Path (+ Open Folder icon), Multi-Frame Gen 2-col controls,
           DLSS 5 2-col controls
  - Bottom: Monochrome vector icon bar (Launch / Folder / Copy / Favorite / Refresh / Hide) + Close
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, QThread, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    CaptionLabel, ComboBox, FluentIcon as FIF, HorizontalSeparator,
    IndeterminateProgressBar, InfoBar, InfoBarPosition, LineEdit,
    PrimaryPushButton, PushButton, SimpleCardWidget, SmoothScrollArea,
    StrongBodyLabel, TransparentToolButton,
)

from common.dm_ui_core import ModernDialog
from common.fluent_dialogs import FrostedMessageBoxBase
from common.fluent_icons import strip_leading_emoji
from common.game_cover_manager import GameCoverManager
from common.game_library_widget import resolve_dual_game_badges

ROOT_DIR = Path(__file__).resolve().parent.parent
APP2_DIR = ROOT_DIR / "apps" / "app2_mfg"

try:
    from apps.app2_mfg.core.models import BackendType, GameInfo, QualificationStatus
    from apps.app2_mfg.core.game_cache import GameCacheManager
except ModuleNotFoundError:
    from core.models import BackendType, GameInfo, QualificationStatus
    from core.game_cache import GameCacheManager


try:
    from apps.app6_dlss5.engine.graphics_probe import (
        DASHD0GY_HOTKEY_PRESETS,
        DEFAULT_DASHD0GY_VK,
        DEFAULT_OPTISCALER_VK,
        DEFAULT_RESHADE_VK,
        GRAPHICS_API_SPECS,
        OPTISCALER_HOTKEY_PRESETS,
        RESHADE_HOTKEY_PRESETS,
        apply_or_save_hotkey,
        detect_game_graphics_profile,
        get_allowed_proxies,
        load_game_prefs,
        qt_key_event_to_vk,
        resolve_effective_hotkey,
        save_game_prefs,
        vk_to_label,
        write_dashdogy_hotkey,
        write_optiscaler_hotkey,
        write_reshade_hotkey,
    )
except Exception:
    from apps.app6_dlss5.engine.injector import (
        DASHD0GY_HOTKEY_PRESETS,
        DEFAULT_DASHD0GY_VK,
        DEFAULT_OPTISCALER_VK,
        DEFAULT_RESHADE_VK,
        GRAPHICS_API_SPECS,
        OPTISCALER_HOTKEY_PRESETS,
        RESHADE_HOTKEY_PRESETS,
        apply_or_save_hotkey,
        detect_game_graphics_profile,
        get_allowed_proxies,
        load_game_prefs,
        qt_key_event_to_vk,
        resolve_effective_hotkey,
        save_game_prefs,
        vk_to_label,
        write_dashdogy_hotkey,
        write_optiscaler_hotkey,
        write_reshade_hotkey,
    )


class _DialogOpWorker(QThread):
    """Background worker executing file injection/restore without freezing the UI."""

    finished_signal = Signal(bool, str)

    def __init__(self, fn: Callable[[], Tuple[bool, str]], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            ok, msg = self._fn()
            self.finished_signal.emit(bool(ok), str(msg or ""))
        except Exception as exc:
            self.finished_signal.emit(False, str(exc))


class _ProxyGuidePopup(QFrame):
    """Compact frosted-glass quick-reference popover for proxy DLL selection."""

    def __init__(self, is_dark: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._is_dark = bool(is_dark)
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(332)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)

        self._title_lbl = StrongBodyLabel("渲染代理名称速查", self)
        lay.addWidget(self._title_lbl)

        self._body_lbl = QLabel(self)
        self._body_lbl.setWordWrap(True)
        self._body_lbl.setTextFormat(Qt.TextFormat.RichText)
        self._body_lbl.setText(
            "<b>• 默认首选：</b><code>dxgi.dll</code>（适用绝大多数 DX10/11/12 游戏）<br>"
            "<b>• 被拦截/不生效排查顺序：</b><br>"
            "&nbsp;&nbsp;<code>d3d12.dll</code> → <code>d3d11.dll</code> → <code>d3d10.dll</code><br>"
            "<b>• 老接口对应：</b>DX9 用 <code>d3d9.dll</code>、DX8 用 <code>d3d8.dll</code>、"
            "DirectDraw 用 <code>ddraw.dll</code>、OpenGL 用 <code>opengl32.dll</code>、Vulkan 走系统级注册层<br>"
            "<b>• 严禁混用：</b>ReShade 底座<b>不可用 <code>winmm.dll</code> / <code>version.dll</code></b>"
            "（缺导出函数会导致 <code>0xC0000139</code> 闪退，仅 OptiScaler 支持）。"
        )
        lay.addWidget(self._body_lbl)
        self.set_theme(self._is_dark)

    def set_theme(self, is_dark: bool) -> None:
        self._is_dark = bool(is_dark)
        fg = "#E5E7EB" if self._is_dark else "#1F2937"
        title_fg = "#F9FAFB" if self._is_dark else "#111827"
        self._title_lbl.setStyleSheet(f"color: {title_fg}; background: transparent;")
        self._body_lbl.setStyleSheet(
            f"color: {fg}; font-size: 12px; line-height: 1.45; background: transparent;"
        )
        self.update()

    def popup_at(self, anchor: QWidget) -> None:
        self.adjustSize()
        pos = anchor.mapToGlobal(QPoint(anchor.width() - self.width(), anchor.height() + 6))
        screen = QGuiApplication.screenAt(anchor.mapToGlobal(QPoint(0, 0))) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 8, min(pos.x(), avail.right() - self.width() - 8))
            y = pos.y()
            if y + self.height() > avail.bottom() - 8:
                y = anchor.mapToGlobal(QPoint(0, -self.height() - 6)).y()
            pos = QPoint(x, max(avail.top() + 8, y))
        self.move(pos)
        self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        if self._is_dark:
            bg = QColor(24, 27, 34, 236)
            border = QColor(255, 255, 255, 36)
        else:
            bg = QColor(250, 251, 254, 242)
            border = QColor(0, 0, 0, 26)
        painter.fillPath(path, bg)
        painter.setPen(QPen(border, 1.0))
        painter.drawPath(path)


class _DotIndicator(QWidget):
    """Anti-aliased 8x8 status dot indicator without any QSS."""

    def __init__(self, active: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._active = active
        self.setFixedSize(10, 10)

    def set_active(self, active: bool) -> None:
        if self._active != bool(active):
            self._active = bool(active)
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = QColor("#2EC27E") if self._active else QColor("#8A8A8A")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(1, 1, 8, 8)


class GameDetailInjectDialog(FrostedMessageBoxBase):
    """Native Fluent frosted-glass modal for MFG + DLSS 5 dual injection."""

    game_changed = Signal(object)

    def __init__(
        self,
        game: GameInfo,
        is_dark: bool = True,
        focus_section: str = "both",
        dlss5_source_dir: Optional[Path] = None,
        on_open_mfg_preset: Optional[Callable] = None,
        on_open_rhi: Optional[Callable[[GameInfo], None]] = None,
        parent: Optional[QWidget] = None,
    ):
        owned_host = None
        if parent is None:
            host = QApplication.activeWindow()
            if host is None:
                owned_host = QWidget()
                owned_host.resize(1024, 720)
                host = owned_host
        else:
            host = parent.window() if hasattr(parent, "window") else parent
        self._capturing_hotkey_base: Optional[str] = None
        super().__init__(host)
        self._owned_host = owned_host
        self.game = game
        self.is_dark = is_dark
        self.focus_section = focus_section
        self.dlss5_source_dir = dlss5_source_dir
        self._on_open_mfg_preset = on_open_mfg_preset
        self._on_open_rhi = on_open_rhi
        self._dirty = False
        self._updating_ui = False
        self._api_user_overridden = False
        self._detected_api = "dxgi"
        self._detected_bitness = 64
        self._reshade_hotkey_vk = DEFAULT_RESHADE_VK
        self._opti_hotkey_vk = DEFAULT_OPTISCALER_VK
        self._dashdogy_hotkey_vk = DEFAULT_DASHD0GY_VK
        self._hotkey_btns: list[QPushButton] = []
        self._opti_hotkey_btns: list[QPushButton] = []
        self._dashdogy_hotkey_btns: list[QPushButton] = []
        self._capturing_hotkey_base: Optional[str] = None
        self._capture_prev_feedback: str = ""
        self._proxy_popup: Optional[_ProxyGuidePopup] = None
        self._op_worker: Optional[_DialogOpWorker] = None

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        w, h = 840, 640
        if screen:
            avail = screen.availableGeometry()
            w = max(800, min(900, int(avail.width() * 0.72)))
            h = max(600, min(690, int(avail.height() * 0.85)))
        self.widget.setMinimumSize(w, h)
        self.widget.resize(w, h)

        self._build_ui()
        self._apply_frosted_tokens()
        self._refresh_game_state()
        GameCoverManager.instance().cover_ready.connect(self._on_cover_ready)

    def _build_ui(self):
        self.viewLayout.setContentsMargins(20, 18, 20, 12)
        self.viewLayout.setSpacing(10)

        body_row = QHBoxLayout()
        body_row.setSpacing(20)

        # ===== LEFT COLUMN (224px fixed balance matching right cards) =====
        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        left_col.setContentsMargins(0, 0, 0, 0)

        self.lbl_poster = QLabel(self.widget)
        self.lbl_poster.setFixedSize(224, 336)
        self.lbl_poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_col.addWidget(self.lbl_poster)

        self.btn_custom_cover = PushButton("自定义封面", self.widget, FIF.PHOTO)
        self.btn_custom_cover.setFixedSize(224, 32)
        self.btn_custom_cover.clicked.connect(self._pick_custom_cover)
        left_col.addWidget(self.btn_custom_cover)

        self.btn_clear_cover = PushButton("恢复默认封面", self.widget, FIF.CANCEL)
        self.btn_clear_cover.setFixedSize(224, 30)
        self.btn_clear_cover.clicked.connect(self._clear_custom_cover)
        left_col.addWidget(self.btn_clear_cover)

        left_col.addStretch(1)

        self.status_box = SimpleCardWidget(self.widget)
        self.status_box.setFixedWidth(224)
        self.status_box.setBorderRadius(8)
        sb_l = QVBoxLayout(self.status_box)
        sb_l.setContentsMargins(12, 10, 12, 10)
        sb_l.setSpacing(6)

        mfg_row = QHBoxLayout()
        mfg_row.setContentsMargins(0, 0, 0, 0)
        mfg_row.setSpacing(6)
        self.dot_mfg = _DotIndicator(False, self.status_box)
        mfg_row.addWidget(self.dot_mfg, 0, Qt.AlignmentFlag.AlignVCenter)
        self.lbl_live_mfg = StrongBodyLabel("多帧生成: 检测中...", self.status_box)
        self.lbl_live_mfg.setWordWrap(True)
        mfg_row.addWidget(self.lbl_live_mfg, 1)
        sb_l.addLayout(mfg_row)

        d5_row = QHBoxLayout()
        d5_row.setContentsMargins(0, 0, 0, 0)
        d5_row.setSpacing(6)
        self.dot_dlss5 = _DotIndicator(False, self.status_box)
        d5_row.addWidget(self.dot_dlss5, 0, Qt.AlignmentFlag.AlignVCenter)
        self.lbl_live_dlss5 = StrongBodyLabel("DLSS 5: 检测中...", self.status_box)
        self.lbl_live_dlss5.setWordWrap(True)
        d5_row.addWidget(self.lbl_live_dlss5, 1)
        sb_l.addLayout(d5_row)

        self.lbl_live_sl = CaptionLabel("DLSS-G: 检测中...", self.status_box)
        self.lbl_live_sl.setWordWrap(True)
        sb_l.addWidget(self.lbl_live_sl)

        left_col.addWidget(self.status_box)
        body_row.addLayout(left_col, 0)

        # ===== RIGHT COLUMN =====
        scroll = SmoothScrollArea(self.widget)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.enableTransparentBackground()
        self.right_scroll = scroll

        right_widget = QWidget()
        right_widget.setObjectName("DetailRightCanvas")
        right_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        right_widget.setStyleSheet("QWidget#DetailRightCanvas { background: transparent; }")
        rf = QVBoxLayout(right_widget)
        rf.setContentsMargins(0, 0, 4, 0)
        rf.setSpacing(6)

        # Compact Name + Path block
        meta_block = QVBoxLayout()
        meta_block.setContentsMargins(0, 0, 0, 0)
        meta_block.setSpacing(5)
        meta_block.addWidget(CaptionLabel("名称", right_widget))
        self.edit_name = LineEdit(right_widget)
        self.edit_name.setText(self.game.name)
        self.edit_name.setReadOnly(True)
        self.edit_name.setFixedHeight(32)
        meta_block.addWidget(self.edit_name)

        meta_block.addSpacing(3)
        meta_block.addWidget(CaptionLabel("注入目录 / 安装路径", right_widget))
        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        self.edit_path = LineEdit(right_widget)
        self.edit_path.setText(self.game.target_dir or self.game.install_dir or "")
        self.edit_path.setReadOnly(True)
        self.edit_path.setFixedHeight(32)
        self.edit_path.setToolTip(f"主程序: {self.game.exe_path}\n注入目录: {self.game.target_dir}")
        path_row.addWidget(self.edit_path, 1)
        self.btn_open_dir_top = TransparentToolButton(FIF.FOLDER, right_widget)
        self.btn_open_dir_top.setFixedSize(32, 32)
        self.btn_open_dir_top.setToolTip("在资源管理器中打开注入目录")
        self.btn_open_dir_top.clicked.connect(self._open_target_dir)
        path_row.addWidget(self.btn_open_dir_top)
        meta_block.addLayout(path_row)
        rf.addLayout(meta_block)

        # Section A Card: 多帧生成 (MFG) 注入
        self.mfg_card = SimpleCardWidget(right_widget)
        self.mfg_card.setBorderRadius(9)
        mfg_card_lay = QVBoxLayout(self.mfg_card)
        mfg_card_lay.setContentsMargins(14, 10, 14, 10)
        mfg_card_lay.setSpacing(6)
        mfg_card_lay.addWidget(StrongBodyLabel("多帧生成 (MFG) 注入", self.mfg_card))

        mfg_grid = QGridLayout()
        mfg_grid.setHorizontalSpacing(12)
        mfg_grid.setVerticalSpacing(6)
        mfg_grid.setColumnStretch(0, 1)
        mfg_grid.setColumnStretch(1, 1)

        mfg_grid.addWidget(CaptionLabel("多帧生成引擎模式", self.mfg_card), 0, 0)
        mfg_grid.addWidget(CaptionLabel("多帧倍率与参数预设", self.mfg_card), 0, 1)

        self.combo_mfg_backend = self._make_compact_combo(self.mfg_card)
        self.combo_mfg_backend.addItem("智能优选 (推荐)", userData=BackendType.SMART_AUTO)
        self.combo_mfg_backend.addItem("模式 A · dashdogy 通用多帧", userData=BackendType.STANDALONE)
        self.combo_mfg_backend.addItem("模式 B · OptiScaler 跨卡转译", userData=BackendType.OPTISCALER_FSR)
        self.combo_mfg_backend.addItem("模式 C · dlssg_for_sm86 原生", userData=BackendType.DLSSG_SM86)
        self.combo_mfg_backend.addItem("模式 D · MFGAdaUnlock-RenoDX", userData=BackendType.RESHADE_ADDON)
        self.combo_mfg_backend.currentIndexChanged.connect(self._on_mfg_backend_changed)
        mfg_grid.addWidget(self.combo_mfg_backend, 1, 0)

        self.btn_mfg_preset = PushButton("配置倍率与超分预设", self.mfg_card, FIF.SETTING)
        self.btn_mfg_preset.setFixedHeight(32)
        self.btn_mfg_preset.clicked.connect(self._open_mfg_preset_action)
        mfg_grid.addWidget(self.btn_mfg_preset, 1, 1)
        mfg_card_lay.addLayout(mfg_grid)

        (
            self.opti_hk_row_widget,
            self.lbl_opti_hk_tag,
            self._opti_hotkey_btn_group,
            self._opti_hotkey_btns,
            self.btn_opti_hotkey_custom,
            self.btn_opti_hotkey_reset,
        ) = self._build_hotkey_row(
            self.mfg_card,
            "OptiScaler",
            OPTISCALER_HOTKEY_PRESETS,
            DEFAULT_OPTISCALER_VK,
            lambda vk: self._on_base_hotkey_clicked("optiscaler", vk),
            lambda: self._start_hotkey_capture("optiscaler"),
            lambda: self._reset_base_hotkey("optiscaler"),
        )
        mfg_card_lay.addWidget(self.opti_hk_row_widget)

        (
            self.dashdogy_hk_row_widget,
            self.lbl_dashdogy_hk_tag,
            self._dashdogy_hotkey_btn_group,
            self._dashdogy_hotkey_btns,
            self.btn_dashdogy_hotkey_custom,
            self.btn_dashdogy_hotkey_reset,
        ) = self._build_hotkey_row(
            self.mfg_card,
            "dashdogy",
            DASHD0GY_HOTKEY_PRESETS,
            DEFAULT_DASHD0GY_VK,
            lambda vk: self._on_base_hotkey_clicked("dashdogy", vk),
            lambda: self._start_hotkey_capture("dashdogy"),
            lambda: self._reset_base_hotkey("dashdogy"),
        )
        mfg_card_lay.addWidget(self.dashdogy_hk_row_widget)

        (
            self.sm86_hk_hint_widget,
            self.lbl_sm86_hk_tag,
            self.lbl_sm86_hk_desc,
        ) = self._build_hotkey_hint_row(
            self.mfg_card,
            "dlssg_sm86",
            "纯底层原生内核，无游戏内菜单面板",
        )
        mfg_card_lay.addWidget(self.sm86_hk_hint_widget)

        (
            self.reshade_mfg_hk_hint_widget,
            self.lbl_reshade_mfg_hk_tag,
            self.lbl_reshade_mfg_hk_desc,
        ) = self._build_hotkey_hint_row(
            self.mfg_card,
            "ReShade",
            "与下方 ReShade 面板共用呼出键（当前: Home）",
        )
        mfg_card_lay.addWidget(self.reshade_mfg_hk_hint_widget)

        mfg_act = QHBoxLayout()
        mfg_act.setSpacing(10)
        self.btn_inject_mfg = PrimaryPushButton("一键注入多帧生成", self.mfg_card, FIF.PLAY)
        self.btn_inject_mfg.setFixedHeight(34)
        self.btn_inject_mfg.clicked.connect(self._inject_mfg_action)
        mfg_act.addWidget(self.btn_inject_mfg, 3)

        self.btn_restore_mfg = PushButton("还原多帧生成", self.mfg_card, FIF.HISTORY)
        self.btn_restore_mfg.setFixedHeight(34)
        self.btn_restore_mfg.clicked.connect(self._restore_mfg_action)
        mfg_act.addWidget(self.btn_restore_mfg, 2)
        mfg_card_lay.addLayout(mfg_act)
        rf.addWidget(self.mfg_card)

        # Section B Card: DLSS 5 神经重构注入
        self.d5_card = SimpleCardWidget(right_widget)
        self.d5_card.setBorderRadius(9)
        d5_card_lay = QVBoxLayout(self.d5_card)
        d5_card_lay.setContentsMargins(14, 10, 14, 10)
        d5_card_lay.setSpacing(6)

        d5_hdr = QHBoxLayout()
        d5_hdr.setContentsMargins(0, 0, 0, 0)
        d5_hdr.setSpacing(8)
        d5_hdr.addWidget(StrongBodyLabel("DLSS 5 神经重构注入", self.d5_card))
        d5_hdr.addStretch(1)
        self.btn_rhi = None
        if self._on_open_rhi is not None:
            self.btn_rhi = PushButton("RHI", self.d5_card, FIF.DEVELOPER_TOOLS)
            self.btn_rhi.setFixedHeight(28)
            self.btn_rhi.setToolTip("打开 ReShade / RHI 模组底座助手")
            self.btn_rhi.clicked.connect(lambda: self._on_open_rhi(self.game))
            d5_hdr.addWidget(self.btn_rhi)
        d5_card_lay.addLayout(d5_hdr)

        d5_grid = QGridLayout()
        d5_grid.setHorizontalSpacing(12)
        d5_grid.setVerticalSpacing(5)
        d5_grid.setColumnStretch(0, 1)
        d5_grid.setColumnStretch(1, 1)

        d5_grid.addWidget(CaptionLabel("DLSS 5 底座模式", self.d5_card), 0, 0)
        d5_grid.addWidget(CaptionLabel("神经重构模型架构", self.d5_card), 0, 1)

        self.combo_dlss5_mode = self._make_compact_combo(self.d5_card)
        self.combo_dlss5_mode.addItem("模式 B · DLSS5 NR v15.3.0 (默认推荐)", userData="MODE_B")
        self.combo_dlss5_mode.addItem("模式 A · SF PLUS 4.2.0 原生底座", userData="MODE_A")
        self.combo_dlss5_mode.addItem("模式 C · GITC Uplift 2.1.0 全 API", userData="MODE_C")
        d5_grid.addWidget(self.combo_dlss5_mode, 1, 0)

        self.combo_dlss5_arch = self._make_compact_combo(self.d5_card)
        self.combo_dlss5_arch.addItem("自动匹配物理显卡 (推荐)", userData="auto")
        self.combo_dlss5_arch.addItem("RTX 50 系列 (Blackwell)", userData="rtx50")
        self.combo_dlss5_arch.addItem("RTX 20 / 30 / 40 系列", userData="rtx20_30_40")
        d5_grid.addWidget(self.combo_dlss5_arch, 1, 1)

        # Row 2: 图形接口 (带 64/32 位 + 绿色「检测推荐」小标签) | 代理名称 + ? 速查气泡
        api_hdr = QHBoxLayout()
        api_hdr.setContentsMargins(0, 2, 0, 0)
        api_hdr.setSpacing(6)
        api_hdr.addWidget(CaptionLabel("图形接口", self.d5_card))
        self.lbl_bitness_tag = QLabel("64 位", self.d5_card)
        self.lbl_bitness_tag.setFixedHeight(18)
        self.lbl_bitness_tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        api_hdr.addWidget(self.lbl_bitness_tag)
        self.lbl_api_rec_tag = QLabel("检测推荐", self.d5_card)
        self.lbl_api_rec_tag.setFixedHeight(18)
        self.lbl_api_rec_tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        api_hdr.addWidget(self.lbl_api_rec_tag)
        api_hdr.addStretch(1)
        d5_grid.addLayout(api_hdr, 2, 0)

        proxy_hdr = QHBoxLayout()
        proxy_hdr.setContentsMargins(0, 2, 0, 0)
        proxy_hdr.setSpacing(6)
        proxy_hdr.addWidget(CaptionLabel("代理名称", self.d5_card))
        self.btn_proxy_help = QPushButton("?", self.d5_card)
        self.btn_proxy_help.setFixedSize(18, 18)
        self.btn_proxy_help.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_proxy_help.setToolTip("查看渲染代理名称选择指南")
        self.btn_proxy_help.clicked.connect(self._show_proxy_guide_popup)
        proxy_hdr.addWidget(self.btn_proxy_help)
        proxy_hdr.addStretch(1)
        d5_grid.addLayout(proxy_hdr, 2, 1)

        self.combo_graphics_api = self._make_compact_combo(self.d5_card)
        for api_key, spec in GRAPHICS_API_SPECS.items():
            self.combo_graphics_api.addItem(spec["label"], userData=api_key)
        self.combo_graphics_api.currentIndexChanged.connect(self._on_graphics_api_changed)
        d5_grid.addWidget(self.combo_graphics_api, 3, 0)

        self.combo_dlss5_proxy = self._make_compact_combo(self.d5_card)
        self.combo_dlss5_proxy.currentIndexChanged.connect(self._on_proxy_changed)
        d5_grid.addWidget(self.combo_dlss5_proxy, 3, 1)
        d5_card_lay.addLayout(d5_grid)

        # Compact single-row Hook selector (32px height)
        hook_row = QHBoxLayout()
        hook_row.setContentsMargins(0, 2, 0, 0)
        hook_row.setSpacing(10)
        hook_lbl = CaptionLabel("运行挂钩阶段 (Hook)", self.d5_card)
        hook_row.addWidget(hook_lbl, 0)
        self.combo_dlss5_hook = self._make_compact_combo(self.d5_card)
        self.combo_dlss5_hook.addItem("插件默认（不覆盖 · 推荐）", userData="")
        self.combo_dlss5_hook.addItem("之后 (Upscaled)", userData="0")
        self.combo_dlss5_hook.addItem("之前 (Render 渲染前)", userData="1")
        self.combo_dlss5_hook.addItem("后处理前 (Pre-Post)", userData="2")
        self.combo_dlss5_hook.addItem("后处理后 (Post-Process)", userData="3")
        hook_row.addWidget(self.combo_dlss5_hook, 1)
        d5_card_lay.addLayout(hook_row)

        # Compact ReShade Hotkey capsule radio row + 恢复默认 (dedicated to DLSS 5 / ReShade)
        (
            self.reshade_hk_row_widget,
            self.lbl_reshade_hk_tag,
            self._hotkey_btn_group,
            self._hotkey_btns,
            self.btn_hotkey_custom,
            self.btn_hotkey_reset,
        ) = self._build_hotkey_row(
            self.d5_card,
            "ReShade",
            RESHADE_HOTKEY_PRESETS,
            DEFAULT_RESHADE_VK,
            lambda vk: self._on_base_hotkey_clicked("reshade", vk),
            lambda: self._start_hotkey_capture("reshade"),
            lambda: self._reset_base_hotkey("reshade"),
        )
        d5_card_lay.addWidget(self.reshade_hk_row_widget)

        self.lbl_dlss5_xemfg_warn = QLabel("", self.d5_card)
        self.lbl_dlss5_xemfg_warn.setWordWrap(True)
        self.lbl_dlss5_xemfg_warn.setVisible(False)
        d5_card_lay.addWidget(self.lbl_dlss5_xemfg_warn)

        d5_act = QHBoxLayout()
        d5_act.setSpacing(10)
        self.btn_inject_dlss5 = PrimaryPushButton("一键注入 DLSS 5", self.d5_card, FIF.PLAY)
        self.btn_inject_dlss5.setFixedHeight(34)
        self.btn_inject_dlss5.clicked.connect(self._inject_dlss5_action)
        d5_act.addWidget(self.btn_inject_dlss5, 3)

        self.btn_restore_dlss5 = PushButton("还原 DLSS 5", self.d5_card, FIF.DELETE)
        self.btn_restore_dlss5.setFixedHeight(34)
        self.btn_restore_dlss5.clicked.connect(self._restore_dlss5_action)
        d5_act.addWidget(self.btn_restore_dlss5, 2)
        d5_card_lay.addLayout(d5_act)

        self.lbl_op_feedback = CaptionLabel("支持多帧生成与 DLSS 5 自动共存注入，状态将实时同步至游戏库", self.d5_card)
        self.lbl_op_feedback.setWordWrap(True)
        d5_card_lay.addWidget(self.lbl_op_feedback)
        rf.addWidget(self.d5_card)
        rf.addStretch(1)

        scroll.setWidget(right_widget)
        body_row.addWidget(scroll, 1)
        self.viewLayout.addLayout(body_row, 1)

        # Indeterminate Fluent progress bar (hidden when idle, animated during async inject/restore)
        self.op_progress_bar = IndeterminateProgressBar(self.widget)
        self.op_progress_bar.setFixedHeight(4)
        self.op_progress_bar.stop()
        self.op_progress_bar.hide()
        self.viewLayout.addWidget(self.op_progress_bar)

        # ===== Unified Single-Row Footer (separator + 6 quick icon buttons left + Close right) =====
        self.vBoxLayout.insertWidget(1, HorizontalSeparator(self.widget))
        self.yesButton.hide()
        self.buttonLayout.removeWidget(self.yesButton)
        self.buttonLayout.removeWidget(self.cancelButton)
        self.buttonGroup.setFixedHeight(52)
        self.buttonLayout.setContentsMargins(20, 9, 20, 9)
        self.buttonLayout.setSpacing(6)

        self.btn_launch = self._make_footer_icon_btn(FIF.PLAY, "直接启动游戏", self._launch_game)
        self.btn_folder = self._make_footer_icon_btn(FIF.FOLDER, "打开游戏注入目录", self._open_target_dir)
        self.btn_copy = self._make_footer_icon_btn(FIF.COPY, "复制游戏主程序路径", self._copy_exe_path)
        self.btn_fav = self._make_footer_icon_btn(FIF.HEART, "收藏 / 取消收藏", self._toggle_favourite)
        self.btn_refresh = self._make_footer_icon_btn(FIF.SYNC, "重新检测当前游戏注入状态", self._refresh_game_state)
        self.btn_hide = self._make_footer_icon_btn(FIF.VIEW, "在游戏库中隐藏 / 取消隐藏", self._toggle_hidden)
        for b in (self.btn_launch, self.btn_folder, self.btn_copy, self.btn_fav, self.btn_refresh, self.btn_hide):
            self.buttonLayout.addWidget(b)

        self.buttonLayout.addStretch(1)
        self.cancelButton.setText("关闭")
        self.cancelButton.setFixedSize(110, 34)
        try:
            self.cancelButton.clicked.disconnect()
        except Exception:
            pass
        self.cancelButton.clicked.connect(self.accept)
        self.btn_close = self.cancelButton
        self.buttonLayout.addWidget(self.cancelButton)

    @staticmethod
    def _make_compact_combo(parent=None) -> ComboBox:
        cb = ComboBox(parent)
        cb.setMinimumWidth(190)
        cb.setFixedHeight(32)
        cb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return cb

    def _make_footer_icon_btn(self, icon, tooltip: str, slot) -> TransparentToolButton:
        b = TransparentToolButton(icon, self.buttonGroup)
        b.setFixedSize(32, 32)
        b.setIconSize(QSize(16, 16))
        b.setToolTip(tooltip)
        b.clicked.connect(slot)
        return b

    def _refresh_fav_hide_buttons(self):
        self.btn_fav.setToolTip("已收藏，点击取消收藏" if self.game.is_favourite else "收藏此游戏")
        self.btn_fav.setIcon(FIF.HEART if self.game.is_favourite else FIF.PIN)
        if self.game.is_hidden:
            self.btn_hide.setIcon(FIF.HIDE)
            self.btn_hide.setToolTip("取消隐藏此游戏")
        else:
            self.btn_hide.setIcon(FIF.VIEW)
            self.btn_hide.setToolTip("在游戏库中隐藏此游戏")

    def _refresh_poster(self):
        pm = GameCoverManager.instance().render_cover_pixmap(
            self.game, 224, 336, radius=10, is_dark=self.is_dark, trigger_async=True
        )
        self.lbl_poster.setPixmap(pm)
        self.btn_clear_cover.setVisible(bool(self.game.custom_cover_image))

    def _on_cover_ready(self, exe_key: str, _path: str):
        if (self.game.exe_path or "").lower() == exe_key:
            self._refresh_poster()

    def _apply_frosted_tokens(self) -> None:
        super()._apply_frosted_tokens()
        if not hasattr(self, "lbl_bitness_tag"):
            return
        dark = self._effective_is_dark()
        if dark:
            pill_bg = "rgba(255, 255, 255, 0.08)"
            pill_border = "rgba(255, 255, 255, 0.14)"
            pill_fg = "#D1D5DB"
            base_bg = "rgba(96, 165, 250, 0.16)"
            base_fg = "#93C5FD"
            base_border = "rgba(96, 165, 250, 0.35)"
        else:
            pill_bg = "rgba(0, 0, 0, 0.05)"
            pill_border = "rgba(0, 0, 0, 0.12)"
            pill_fg = "#374151"
            base_bg = "rgba(37, 99, 235, 0.10)"
            base_fg = "#1D4ED8"
            base_border = "rgba(37, 99, 235, 0.28)"

        self.lbl_bitness_tag.setStyleSheet(
            f"QLabel {{ background-color: {pill_bg}; border: 1px solid {pill_border}; "
            f"border-radius: 9px; padding: 0 7px; font-size: 11px; color: {pill_fg}; }}"
        )
        self._refresh_api_rec_badge()
        self.btn_proxy_help.setStyleSheet(
            f"QPushButton {{ background-color: {pill_bg}; border: 1px solid {pill_border}; "
            f"border-radius: 9px; font-size: 11px; font-weight: 600; color: {pill_fg}; padding: 0; }}"
            f"QPushButton:hover {{ border-color: {base_border}; color: {base_fg}; }}"
        )
        tag_qss = (
            f"QLabel {{ background-color: {base_bg}; border: 1px solid {base_border}; "
            f"border-radius: 11px; padding: 0 8px; font-size: 11px; font-weight: 600; color: {base_fg}; }}"
        )
        reset_qss = (
            f"QPushButton {{ background-color: {pill_bg}; border: 1px solid {pill_border}; "
            f"border-radius: 13px; padding: 0 9px; font-size: 11px; color: {pill_fg}; }}"
            f"QPushButton:hover:enabled {{ border-color: {base_border}; color: {base_fg}; }}"
            f"QPushButton:disabled {{ opacity: 0.45; }}"
        )
        self.lbl_reshade_hk_tag.setStyleSheet(tag_qss)
        self.lbl_opti_hk_tag.setStyleSheet(tag_qss)
        self.lbl_dashdogy_hk_tag.setStyleSheet(tag_qss)
        self.lbl_sm86_hk_tag.setStyleSheet(tag_qss)
        self.lbl_reshade_mfg_hk_tag.setStyleSheet(tag_qss)
        self.btn_hotkey_reset.setStyleSheet(reset_qss)
        self.btn_opti_hotkey_reset.setStyleSheet(reset_qss)
        self.btn_dashdogy_hotkey_reset.setStyleSheet(reset_qss)
        self._apply_hotkey_pill_styles()
        if hasattr(self, "lbl_dlss5_xemfg_warn"):
            self._refresh_xemfg_dlss5_conflict_banner()
        if self._proxy_popup is not None:
            self._proxy_popup.set_theme(dark)

    def _refresh_api_rec_badge(self) -> None:
        if not hasattr(self, "lbl_api_rec_tag"):
            return
        dark = self._effective_is_dark()
        if not self._api_user_overridden:
            self.lbl_api_rec_tag.setText("检测推荐")
            if dark:
                self.lbl_api_rec_tag.setStyleSheet(
                    "QLabel { background-color: rgba(46, 194, 126, 0.18); "
                    "border: 1px solid rgba(46, 194, 126, 0.40); border-radius: 9px; "
                    "padding: 0 7px; font-size: 11px; color: #34D399; }"
                )
            else:
                self.lbl_api_rec_tag.setStyleSheet(
                    "QLabel { background-color: rgba(16, 185, 129, 0.14); "
                    "border: 1px solid rgba(16, 185, 129, 0.38); border-radius: 9px; "
                    "padding: 0 7px; font-size: 11px; color: #059669; }"
                )
        else:
            self.lbl_api_rec_tag.setText("手动指定")
            if dark:
                self.lbl_api_rec_tag.setStyleSheet(
                    "QLabel { background-color: rgba(255, 255, 255, 0.08); "
                    "border: 1px solid rgba(255, 255, 255, 0.14); border-radius: 9px; "
                    "padding: 0 7px; font-size: 11px; color: #9CA3AF; }"
                )
            else:
                self.lbl_api_rec_tag.setStyleSheet(
                    "QLabel { background-color: rgba(0, 0, 0, 0.05); "
                    "border: 1px solid rgba(0, 0, 0, 0.12); border-radius: 9px; "
                    "padding: 0 7px; font-size: 11px; color: #6B7280; }"
                )

    def _apply_hotkey_pill_styles(self) -> None:
        dark = self._effective_is_dark()
        if dark:
            bg = "rgba(255, 255, 255, 0.06)"
            border = "rgba(255, 255, 255, 0.12)"
            fg = "#E5E7EB"
            hover_b = "rgba(255, 255, 255, 0.28)"
            chk_bg = "rgba(59, 130, 246, 0.30)"
            chk_border = "rgba(96, 165, 250, 0.85)"
            chk_fg = "#FFFFFF"
        else:
            bg = "rgba(255, 255, 255, 0.65)"
            border = "rgba(0, 0, 0, 0.12)"
            fg = "#27272A"
            hover_b = "rgba(0, 0, 0, 0.25)"
            chk_bg = "rgba(37, 99, 235, 0.16)"
            chk_border = "rgba(37, 99, 235, 0.78)"
            chk_fg = "#1E40AF"
        qss = (
            f"QPushButton {{ background-color: {bg}; border: 1px solid {border}; "
            f"border-radius: 13px; padding: 0 9px; font-size: 12px; color: {fg}; }}"
            f"QPushButton:hover {{ border-color: {hover_b}; }}"
            f"QPushButton:checked {{ background-color: {chk_bg}; border: 1px solid {chk_border}; "
            f"color: {chk_fg}; font-weight: 600; }}"
        )
        if dark:
            cap_qss = (
                "QPushButton { background-color: rgba(245, 158, 11, 0.24); "
                "border: 1px solid rgba(251, 191, 36, 0.90); border-radius: 13px; "
                "padding: 0 9px; font-size: 12px; color: #FDE68A; font-weight: 600; }"
            )
        else:
            cap_qss = (
                "QPushButton { background-color: rgba(245, 158, 11, 0.16); "
                "border: 1px solid rgba(217, 119, 6, 0.85); border-radius: 13px; "
                "padding: 0 9px; font-size: 12px; color: #92400E; font-weight: 600; }"
            )
        for btn in (*self._hotkey_btns, *self._opti_hotkey_btns, *self._dashdogy_hotkey_btns):
            btn.setStyleSheet(qss)
        for base_name, c_btn in (
            ("reshade", self.btn_hotkey_custom),
            ("optiscaler", self.btn_opti_hotkey_custom),
            ("dashdogy", self.btn_dashdogy_hotkey_custom),
        ):
            c_btn.setStyleSheet(cap_qss if self._capturing_hotkey_base == base_name else qss)

    def _build_hotkey_row(
        self,
        parent: QWidget,
        tag_text: str,
        presets: list[dict],
        default_vk: int,
        on_pick: Callable[[int], None],
        on_custom: Callable[[], None],
        on_reset: Callable[[], None],
    ):
        row_widget = QWidget(parent)
        row_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        row_widget.setStyleSheet("background: transparent;")
        hk_row = QHBoxLayout(row_widget)
        hk_row.setContentsMargins(0, 2, 0, 2)
        hk_row.setSpacing(5)
        hk_row.addWidget(CaptionLabel("面板快捷键", row_widget))

        tag_lbl = QLabel(tag_text, row_widget)
        tag_lbl.setFixedHeight(22)
        tag_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hk_row.addWidget(tag_lbl)

        btn_group = QButtonGroup(self)
        btn_group.setExclusive(True)
        btns: list[QPushButton] = []
        for item in presets:
            vk = int(item["vk"])
            btn = QPushButton(str(item["label"]), row_widget)
            btn.setCheckable(True)
            btn.setFixedHeight(26)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("vk", vk)
            if vk == default_vk:
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked=False, v=vk, cb=on_pick: cb(v))
            btn_group.addButton(btn, vk)
            hk_row.addWidget(btn)
            btns.append(btn)

        custom_btn = QPushButton("自定义", row_widget)
        custom_btn.setCheckable(True)
        custom_btn.setFixedHeight(26)
        custom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        custom_btn.setProperty("role", "custom_hotkey")
        custom_btn.setToolTip("点击后按下键盘任意键设为面板快捷键（按 Esc 取消）")
        custom_btn.clicked.connect(lambda _checked=False, cb=on_custom: cb())
        hk_row.addWidget(custom_btn)

        hk_row.addStretch(1)
        reset_btn = QPushButton("恢复默认", row_widget)
        reset_btn.setFixedHeight(26)
        reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_btn.clicked.connect(on_reset)
        hk_row.addWidget(reset_btn)
        return row_widget, tag_lbl, btn_group, btns, custom_btn, reset_btn

    def _build_hotkey_hint_row(self, parent: QWidget, tag_text: str, desc_text: str):
        row_widget = QWidget(parent)
        row_widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        row_widget.setStyleSheet("background: transparent;")
        hk_row = QHBoxLayout(row_widget)
        hk_row.setContentsMargins(0, 2, 0, 2)
        hk_row.setSpacing(6)
        hk_row.addWidget(CaptionLabel("面板快捷键", row_widget))

        tag_lbl = QLabel(tag_text, row_widget)
        tag_lbl.setFixedHeight(22)
        tag_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hk_row.addWidget(tag_lbl)

        desc_lbl = CaptionLabel(desc_text, row_widget)
        hk_row.addWidget(desc_lbl, 1)
        return row_widget, tag_lbl, desc_lbl

    def _show_proxy_guide_popup(self) -> None:
        if self._proxy_popup is None:
            self._proxy_popup = _ProxyGuidePopup(self._effective_is_dark(), self)
        else:
            self._proxy_popup.set_theme(self._effective_is_dark())
        self._proxy_popup.popup_at(self.btn_proxy_help)

    def _rebuild_proxy_combo(self, api: str, preferred: Optional[str] = None) -> None:
        prev_guard = self._updating_ui
        self._updating_ui = True
        try:
            self.combo_dlss5_proxy.clear()
            allowed = get_allowed_proxies("reshade", api, self._detected_bitness)
            for val, label in allowed:
                self.combo_dlss5_proxy.addItem(label, userData=val)
            target_idx = 0
            if preferred:
                idx = self.combo_dlss5_proxy.findData(preferred)
                if idx >= 0:
                    target_idx = idx
            if self.combo_dlss5_proxy.count() > 0:
                self.combo_dlss5_proxy.setCurrentIndex(target_idx)
        finally:
            self._updating_ui = prev_guard

    @staticmethod
    def _normalize_hk_base(base: str) -> str:
        b = (base or "").strip().lower()
        if b == "optiscaler":
            return "optiscaler"
        if b == "dashdogy":
            return "dashdogy"
        return "reshade"

    def _hotkey_row_refs(self, base: str):
        base_norm = self._normalize_hk_base(base)
        if base_norm == "optiscaler":
            return (
                DEFAULT_OPTISCALER_VK,
                self._opti_hotkey_btn_group,
                self.btn_opti_hotkey_custom,
                self.btn_opti_hotkey_reset,
                self._opti_hotkey_vk,
            )
        if base_norm == "dashdogy":
            return (
                DEFAULT_DASHD0GY_VK,
                self._dashdogy_hotkey_btn_group,
                self.btn_dashdogy_hotkey_custom,
                self.btn_dashdogy_hotkey_reset,
                self._dashdogy_hotkey_vk,
            )
        return (
            DEFAULT_RESHADE_VK,
            self._hotkey_btn_group,
            self.btn_hotkey_custom,
            self.btn_hotkey_reset,
            self._reshade_hotkey_vk,
        )

    def _update_hotkey_row_selection(self, base: str, vk: int) -> None:
        base_norm = self._normalize_hk_base(base)
        default_vk, group, custom_btn, reset_btn, _ = self._hotkey_row_refs(base_norm)
        vk_int = int(vk)
        if base_norm == "optiscaler":
            self._opti_hotkey_vk = vk_int
        elif base_norm == "dashdogy":
            self._dashdogy_hotkey_vk = vk_int
        else:
            self._reshade_hotkey_vk = vk_int

        btn = group.button(vk_int)
        if btn is not None:
            btn.setChecked(True)
            custom_btn.setChecked(False)
            custom_btn.setText("自定义")
            custom_btn.setToolTip("点击后按下键盘任意键设为面板快捷键（按 Esc 取消）")
        else:
            prev_excl = group.exclusive()
            group.setExclusive(False)
            for b in group.buttons():
                b.setChecked(False)
            group.setExclusive(prev_excl)
            lbl = vk_to_label(vk_int, base_norm)
            custom_btn.setChecked(True)
            custom_btn.setText(f"自定义: {lbl}")
            custom_btn.setToolTip(f"当前已绑定自定义键: {lbl}（点击可重新按键绑定）")

        reset_btn.setEnabled(vk_int != default_vk)
        if base_norm == "reshade" and hasattr(self, "lbl_reshade_mfg_hk_desc"):
            self.lbl_reshade_mfg_hk_desc.setText(
                f"与下方 ReShade 面板共用呼出键（当前: {vk_to_label(vk_int, 'reshade')}）"
            )

    def _sync_hotkey_row(self, base: str) -> None:
        base_norm = self._normalize_hk_base(base)
        vk, _ = resolve_effective_hotkey(self.game.target_dir, base_norm)
        self._update_hotkey_row_selection(base_norm, vk)

    def _start_hotkey_capture(self, base: str) -> None:
        base_norm = self._normalize_hk_base(base)
        if self._capturing_hotkey_base == base_norm:
            self._cancel_hotkey_capture(restore_feedback=True)
            return
        if self._capturing_hotkey_base is not None:
            self._cancel_hotkey_capture(restore_feedback=False)

        self._capturing_hotkey_base = base_norm
        self._capture_prev_feedback = self.lbl_op_feedback.text()
        _, _, custom_btn, _, _ = self._hotkey_row_refs(base_norm)
        custom_btn.setChecked(False)
        custom_btn.setText("请按键...")
        self._apply_hotkey_pill_styles()
        custom_btn.setFocus(Qt.FocusReason.OtherFocusReason)

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self.lbl_op_feedback.setText("正在等待键盘输入：请按下要绑定的快捷键（按 Esc 取消）")

    def _cancel_hotkey_capture(self, restore_feedback: bool = False) -> None:
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        prev_base = self._capturing_hotkey_base
        self._capturing_hotkey_base = None
        if prev_base is not None:
            _, _, _, _, cur_vk = self._hotkey_row_refs(prev_base)
            self._update_hotkey_row_selection(prev_base, cur_vk)
            self._apply_hotkey_pill_styles()
            if restore_feedback and self._capture_prev_feedback:
                self.lbl_op_feedback.setText(self._capture_prev_feedback)

    def eventFilter(self, obj, event):
        cap_base = getattr(self, "_capturing_hotkey_base", None)
        if cap_base is not None:
            etype = event.type()
            if etype == QEvent.Type.KeyPress:
                if event.isAutoRepeat():
                    return True
                if event.key() == int(Qt.Key.Key_Escape):
                    self._cancel_hotkey_capture(restore_feedback=True)
                    return True
                vk = qt_key_event_to_vk(int(event.key()), int(event.nativeVirtualKey()))
                if vk is None:
                    return True
                self._cancel_hotkey_capture(restore_feedback=False)
                self._on_base_hotkey_clicked(cap_base, vk)
                return True
            if etype == QEvent.Type.MouseButtonPress:
                _, _, custom_btn, _, _ = self._hotkey_row_refs(cap_base)
                if obj is not custom_btn:
                    self._cancel_hotkey_capture(restore_feedback=True)
                return False
            if etype == QEvent.Type.WindowDeactivate:
                self._cancel_hotkey_capture(restore_feedback=True)
                return False
        return super().eventFilter(obj, event)

    def _update_opti_hotkey_row_visibility(self) -> None:
        td = Path(self.game.target_dir) if self.game.target_dir else None
        has_opti_ini = bool(td and (td / "OptiScaler.ini").is_file())
        backend = self.combo_mfg_backend.currentData()
        show_opti = (backend == BackendType.OPTISCALER_FSR) or has_opti_ini
        show_dashdogy = (not show_opti) and (backend in (BackendType.STANDALONE, BackendType.SMART_AUTO))
        show_sm86 = (not show_opti) and (backend == BackendType.DLSSG_SM86)
        show_reshade_mfg = (not show_opti) and (backend == BackendType.RESHADE_ADDON)
        self.opti_hk_row_widget.setVisible(show_opti)
        self.dashdogy_hk_row_widget.setVisible(show_dashdogy)
        self.sm86_hk_hint_widget.setVisible(show_sm86)
        self.reshade_mfg_hk_hint_widget.setVisible(show_reshade_mfg)
        if show_reshade_mfg:
            self.lbl_reshade_mfg_hk_desc.setText(
                f"与下方 ReShade 面板共用呼出键（当前: {vk_to_label(self._reshade_hotkey_vk, 'reshade')}）"
            )

    def _is_mode_a_xemfg_standalone_active(self) -> bool:
        td = self.game.target_dir if getattr(self, "game", None) else None
        if not td:
            return False
        try:
            try:
                from apps.app2_mfg.core.ini_sync import IniConfigManager
            except ModuleNotFoundError:
                from core.ini_sync import IniConfigManager
            rev = IniConfigManager.read_mode_a_reverse(td)
            return bool(rev and rev.get("xemfg_standalone"))
        except Exception:
            return False

    def _refresh_xemfg_dlss5_conflict_banner(self) -> None:
        active = self._is_mode_a_xemfg_standalone_active()
        self._mode_a_xemfg_conflict = active
        if not hasattr(self, "lbl_dlss5_xemfg_warn"):
            return
        dark = self._effective_is_dark()
        if dark:
            self.lbl_dlss5_xemfg_warn.setStyleSheet(
                "QLabel { background-color: rgba(245, 158, 11, 0.14); "
                "border: 1px solid rgba(251, 191, 36, 0.45); border-radius: 6px; "
                "padding: 6px 10px; font-size: 12px; color: #FDE68A; }"
            )
        else:
            self.lbl_dlss5_xemfg_warn.setStyleSheet(
                "QLabel { background-color: rgba(245, 158, 11, 0.12); "
                "border: 1px solid rgba(217, 119, 6, 0.45); border-radius: 6px; "
                "padding: 6px 10px; font-size: 12px; color: #92400E; }"
            )
        if active:
            self.lbl_dlss5_xemfg_warn.setText(
                "⚠ 当前目录已开启「模式 A 独立 XeMFG」，其交换链直接接管会拦截 ReShade 呈现，"
                "导致 DLSS 5 面板快捷键无法弹出。如需打开 DLSS 5 面板，请在模式 A 预设中切回原生 DLSS-G，或改用模式 B 共存。"
            )
            self.lbl_dlss5_xemfg_warn.setVisible(True)
        else:
            self.lbl_dlss5_xemfg_warn.setText("")
            self.lbl_dlss5_xemfg_warn.setVisible(False)

    def _on_base_hotkey_clicked(self, base: str, vk: int) -> None:
        if self._updating_ui:
            return
        if self._capturing_hotkey_base is not None:
            self._cancel_hotkey_capture(restore_feedback=False)
        base_norm = self._normalize_hk_base(base)
        vk_int = int(vk)
        self._update_hotkey_row_selection(base_norm, vk_int)

        ok, wrote_live, msg = apply_or_save_hotkey(self.game.target_dir, base_norm, vk_int)
        xemfg_conflict = (base_norm == "reshade") and self._is_mode_a_xemfg_standalone_active()
        self._refresh_xemfg_dlss5_conflict_banner()
        if ok:
            if xemfg_conflict:
                msg = (
                    f"{msg}（注意：当前目录已开启模式 A 独立 XeMFG，会拦截 ReShade "
                    f"导致 DLSS 5 面板无法弹出，请先在模式 A 切回原生 DLSS-G）"
                )
            elif (not self.opti_hk_row_widget.isHidden()) and self._opti_hotkey_vk == self._reshade_hotkey_vk:
                msg = f"{msg}（提示：OptiScaler 与 ReShade 当前快捷键相同，共存建议错开键位）"
            elif (not self.dashdogy_hk_row_widget.isHidden()) and self._dashdogy_hotkey_vk == self._reshade_hotkey_vk:
                msg = f"{msg}（提示：dashdogy 与 ReShade 当前快捷键相同，共存建议错开键位）"
        self.lbl_op_feedback.setText(msg)
        if self.isVisible():
            try:
                if not ok:
                    InfoBar.warning("快捷键修改失败", msg, orient=Qt.Orientation.Horizontal,
                                    position=InfoBarPosition.TOP_RIGHT, duration=3000, parent=self)
                elif xemfg_conflict:
                    InfoBar.warning("DLSS 5 面板与独立 XeMFG 冲突", msg, orient=Qt.Orientation.Horizontal,
                                    position=InfoBarPosition.TOP_RIGHT, duration=5000, parent=self)
                elif wrote_live:
                    InfoBar.success("快捷键已实时更新", msg, orient=Qt.Orientation.Horizontal,
                                    position=InfoBarPosition.TOP_RIGHT, duration=2600, parent=self)
                else:
                    InfoBar.info("已保存键位偏好", msg, orient=Qt.Orientation.Horizontal,
                                 position=InfoBarPosition.TOP_RIGHT, duration=2400, parent=self)
            except Exception:
                pass

    def _reset_base_hotkey(self, base: str) -> None:
        if self._capturing_hotkey_base is not None:
            self._cancel_hotkey_capture(restore_feedback=False)
        base_norm = self._normalize_hk_base(base)
        default_vk, _, _, _, _ = self._hotkey_row_refs(base_norm)
        self._on_base_hotkey_clicked(base_norm, default_vk)

    def _on_graphics_api_changed(self, *_args) -> None:
        if self._updating_ui:
            return
        api = self.combo_graphics_api.currentData() or "dxgi"
        self._api_user_overridden = (api != self._detected_api)
        self._refresh_api_rec_badge()
        self._rebuild_proxy_combo(api)
        save_game_prefs(self.game.target_dir, graphics_api=api, proxy_dll=self.combo_dlss5_proxy.currentData())

    def _on_proxy_changed(self, *_args) -> None:
        if self._updating_ui:
            return
        api = self.combo_graphics_api.currentData() or "dxgi"
        proxy = self.combo_dlss5_proxy.currentData()
        save_game_prefs(self.game.target_dir, graphics_api=api, proxy_dll=proxy)

    def _on_mfg_backend_changed(self, *_args) -> None:
        if self._updating_ui:
            return
        self._update_opti_hotkey_row_visibility()

    def _refresh_game_state(self):
        self._updating_ui = True
        try:
            GameCacheManager.reconcile_patch_state([self.game])
            dual = resolve_dual_game_badges(self.game)
            self._refresh_poster()
            self._refresh_fav_hide_buttons()

            self.dot_mfg.set_active(bool(dual.get("mfg_injected")))
            self.lbl_live_mfg.setText(f"多帧生成: {dual['mfg_text']}")

            self.dot_dlss5.set_active(bool(dual.get("dlss5_injected")))
            self.lbl_live_dlss5.setText(f"DLSS 5: {dual['dlss5_text']}")

            sl_parts = []
            if self.game.streamline_ver:
                sl_parts.append(f"SL {self.game.streamline_ver}")
            if self.game.dlssg_ver:
                sl_parts.append(f"DLSS-G {self.game.dlssg_ver}")
            sl_str = " · ".join(sl_parts) if sl_parts else (
                "原生支持 DLSS-G" if self.game.qualification == QualificationStatus.QUALIFIED else "通用/跨卡转译"
            )
            self.lbl_live_sl.setText(sl_str)

            if self.game.is_patched and self.game.patched_backend:
                b_str = str(self.game.patched_backend).lower()
                target_bt = None
                if "dashdogy" in b_str or "standalone" in b_str:
                    target_bt = BackendType.STANDALONE
                elif "optiscaler" in b_str or "fsr" in b_str:
                    target_bt = BackendType.OPTISCALER_FSR
                elif "dlssg" in b_str or "sm86" in b_str:
                    target_bt = BackendType.DLSSG_SM86
                elif "mavismmg" in b_str or "reshade" in b_str or "adaunlock" in b_str:
                    target_bt = BackendType.RESHADE_ADDON
                if target_bt is not None:
                    idx = self.combo_mfg_backend.findData(target_bt)
                    if idx >= 0:
                        self.combo_mfg_backend.setCurrentIndex(idx)

            d5_raw = dual.get("dlss5_raw") or {}
            det_mode = d5_raw.get("detected_mode")
            if det_mode in ("MODE_A", "MODE_B", "MODE_C"):
                idx = self.combo_dlss5_mode.findData(det_mode)
                if idx >= 0:
                    self.combo_dlss5_mode.setCurrentIndex(idx)

            # Auto-detect PE bitness & graphics API -> link proxy combo
            gfx = detect_game_graphics_profile(self.game.target_dir, self.game.exe_path)
            self._detected_api = gfx.get("api", "dxgi")
            self._detected_bitness = int(gfx.get("bitness") or 64)
            self.lbl_bitness_tag.setText(gfx.get("bitness_label", "64 位"))

            prefs = load_game_prefs(self.game.target_dir)
            manifest = d5_raw.get("manifest_data") if isinstance(d5_raw.get("manifest_data"), dict) else {}
            api_to_use = manifest.get("graphics_api") or self._detected_api
            if api_to_use not in GRAPHICS_API_SPECS:
                api_to_use = self._detected_api
            self._api_user_overridden = (api_to_use != self._detected_api)
            self._refresh_api_rec_badge()

            api_idx = self.combo_graphics_api.findData(api_to_use)
            if api_idx >= 0:
                self.combo_graphics_api.setCurrentIndex(api_idx)

            preferred_proxy = (
                d5_raw.get("active_proxy")
                or manifest.get("proxy_dll")
                or prefs.get("proxy_dll")
            )
            self._rebuild_proxy_combo(api_to_use, preferred=preferred_proxy)

            # Sync all independent Hotkey rows from live .ini or saved preferences
            self._sync_hotkey_row("optiscaler")
            self._sync_hotkey_row("dashdogy")
            self._sync_hotkey_row("reshade")
            self._update_opti_hotkey_row_visibility()
            self._refresh_xemfg_dlss5_conflict_banner()

            self.btn_restore_mfg.setEnabled(bool(self.game.is_patched))
            self.btn_restore_dlss5.setEnabled(bool(dual["dlss5_injected"]))
        finally:
            self._updating_ui = False

    def _check_anticheat(self, action_label: str) -> bool:
        try:
            from common.anti_cheat import detect_anti_cheat
            hit = detect_anti_cheat(self.game.target_dir, self.game.install_dir, self.game.exe_name)
            if hit:
                return ModernDialog.confirm(
                    self,
                    "反作弊风险提示",
                    f"检测到游戏《{self.game.name}》可能包含反作弊保护 ({hit})。\n"
                    f"继续执行【{action_label}】存在被拦截或封号风险，是否仍要继续？",
                    self.is_dark,
                )
        except Exception:
            pass
        return True

    def _open_mfg_preset_action(self):
        backend = self.combo_mfg_backend.currentData()
        mode_map = {
            BackendType.STANDALONE: "A",
            BackendType.OPTISCALER_FSR: "B",
            BackendType.DLSSG_SM86: "C",
            BackendType.RESHADE_ADDON: "D",
        }
        initial_mode = mode_map.get(backend)

        if self._on_open_mfg_preset is not None:
            try:
                self._on_open_mfg_preset(self.game, initial_mode)
                return
            except TypeError:
                self._on_open_mfg_preset(self.game)
                return
        try:
            from apps.app2_mfg.gui_qt import OptiScalerPresetDialog
            dlg = OptiScalerPresetDialog(
                self,
                is_dark=self.is_dark,
                game=self.game,
                initial_mode=initial_mode,
            )
            dlg.exec()
            self._refresh_game_state()
        except Exception as exc:
            ModernDialog.warning(self, "无法打开预设面板", str(exc), self.is_dark)

    def _set_op_busy(self, busy: bool, text: Optional[str] = None) -> None:
        if text is not None:
            self.lbl_op_feedback.setText(text)
        if busy:
            self.op_progress_bar.show()
            self.op_progress_bar.start()
        else:
            self.op_progress_bar.stop()
            self.op_progress_bar.hide()

        for btn in (
            self.btn_inject_mfg,
            self.btn_inject_dlss5,
            self.btn_mfg_preset,
            self.btn_close,
            self.btn_refresh,
        ):
            btn.setEnabled(not busy)
        if busy:
            self.btn_restore_mfg.setEnabled(False)
            self.btn_restore_dlss5.setEnabled(False)

    def _run_async_op(
        self,
        busy_text: str,
        work_fn: Callable[[], Tuple[bool, str]],
        on_done: Callable[[bool, str], None],
    ) -> None:
        if self._op_worker is not None and self._op_worker.isRunning():
            return
        self._set_op_busy(True, busy_text)
        worker = _DialogOpWorker(work_fn, self)
        self._op_worker = worker

        def _handle_done(ok: bool, msg: str) -> None:
            self._op_worker = None
            worker.deleteLater()
            self._set_op_busy(False)
            on_done(ok, msg)

        worker.finished_signal.connect(_handle_done)
        worker.start()

    def accept(self):
        self._cancel_hotkey_capture(restore_feedback=False)
        if self._op_worker is not None and self._op_worker.isRunning():
            self.lbl_op_feedback.setText("正在执行注入/还原操作，请稍候完成后再关闭...")
            return
        super().accept()

    def reject(self):
        self._cancel_hotkey_capture(restore_feedback=False)
        if self._op_worker is not None and self._op_worker.isRunning():
            self.lbl_op_feedback.setText("正在执行注入/还原操作，请稍候完成后再关闭...")
            return
        super().reject()

    def closeEvent(self, event):
        self._cancel_hotkey_capture(restore_feedback=False)
        if self._op_worker is not None and self._op_worker.isRunning():
            self._op_worker.wait(3000)
        super().closeEvent(event)

    def _inject_mfg_action(self):
        if not self._check_anticheat("多帧生成注入"):
            return
        backend = self.combo_mfg_backend.currentData() or BackendType.SMART_AUTO
        opti_vk = self._opti_hotkey_vk
        dashdogy_vk = self._dashdogy_hotkey_vk
        reshade_vk = self._reshade_hotkey_vk

        def _work() -> Tuple[bool, str]:
            try:
                from apps.app2_mfg.core.patcher import PatchEngine
                from apps.app2_mfg.core.updater import ComponentUpdater
            except ModuleNotFoundError:
                from core.patcher import PatchEngine
                from core.updater import ComponentUpdater
            engine = PatchEngine(ComponentUpdater())
            ok, msg = engine.patch_game(self.game, requested_backend=backend)
            if ok and self.game.target_dir:
                td = Path(self.game.target_dir)
                prefs = load_game_prefs(self.game.target_dir)
                if (td / "OptiScaler.ini").is_file():
                    target_vk = prefs.get("optiscaler_vk") or opti_vk
                    if target_vk:
                        write_optiscaler_hotkey(self.game.target_dir, int(target_vk))
                elif (td / "RTX40MFG-UI.ini").is_file() or (td / "RTXMFG-UI.ini").is_file():
                    target_vk = prefs.get("dashdogy_vk") or dashdogy_vk
                    if target_vk:
                        write_dashdogy_hotkey(self.game.target_dir, int(target_vk))
                elif (td / "renodx-mfgunlock.addon64").is_file() and (td / "ReShade.ini").is_file():
                    target_vk = prefs.get("reshade_vk") or reshade_vk
                    if target_vk:
                        write_reshade_hotkey(self.game.target_dir, int(target_vk))
            return ok, msg

        def _done(ok: bool, msg: str) -> None:
            GameCacheManager.reconcile_patch_state([self.game])
            GameCacheManager.update_patch_state(
                self.game.exe_path,
                self.game.is_patched,
                self.game.patched_backend,
                self.game.installed_version,
            )
            self._dirty = True
            self._refresh_game_state()
            self.game_changed.emit(self.game)
            if ok:
                self.lbl_op_feedback.setText(f"多帧生成注入成功：{msg.splitlines()[0] if msg else '已完成'}")
                ModernDialog.success(self, "多帧生成注入成功", msg, self.is_dark)
            else:
                self.lbl_op_feedback.setText(f"多帧生成注入失败：{msg}")
                ModernDialog.error(self, "多帧生成注入失败", msg, self.is_dark)

        self._run_async_op("正在执行多帧生成注入与 DLSS 5 共存校验，请稍候...", _work, _done)

    def _restore_mfg_action(self):
        if not ModernDialog.confirm(
            self,
            "确认还原多帧生成",
            f"确定将《{self.game.name}》的多帧生成补丁安全撤销并还原至官方原版？",
            self.is_dark,
        ):
            return

        def _work() -> Tuple[bool, str]:
            try:
                from apps.app2_mfg.core.rollback import RollbackEngine
            except ModuleNotFoundError:
                from core.rollback import RollbackEngine
            rb = RollbackEngine()
            return rb.rollback(self.game.target_dir, exe_name=self.game.exe_name, clean_all=False)

        def _done(ok: bool, msg: str) -> None:
            GameCacheManager.reconcile_patch_state([self.game])
            GameCacheManager.update_patch_state(
                self.game.exe_path,
                self.game.is_patched,
                self.game.patched_backend,
                self.game.installed_version,
            )
            self._dirty = True
            self._refresh_game_state()
            self.game_changed.emit(self.game)
            if ok:
                self.lbl_op_feedback.setText("多帧生成补丁已安全还原至官方原版")
                ModernDialog.success(self, "还原成功", msg, self.is_dark)
            else:
                self.lbl_op_feedback.setText(f"还原失败：{msg}")
                ModernDialog.warning(self, "还原提示", msg, self.is_dark)

        self._run_async_op("正在安全还原多帧生成补丁（保留 DLSS 5），请稍候...", _work, _done)

    def _inject_dlss5_action(self):
        if not self._check_anticheat("DLSS 5 注入"):
            return
        if self._is_mode_a_xemfg_standalone_active():
            if not ModernDialog.confirm(
                self,
                "模式 A 独立 XeMFG 与 DLSS 5 冲突",
                "检测到当前游戏目录已开启「模式 A 独立 XeMFG」。\n"
                "独立 XeMFG 直接接管 DXGI 交换链后会绕过 ReShade，导致游戏内无法按快捷键打开 DLSS 5 面板。\n\n"
                "建议先在「配置倍率与超分预设」中将模式 A 切回原生 DLSS-G，或改用模式 B 共存。\n"
                "是否仍要继续注入 DLSS 5？",
                self.is_dark,
                ok_text="仍要继续注入",
                cancel_text="取消",
            ):
                return
        mode = self.combo_dlss5_mode.currentData() or "MODE_B"
        gfx_api = self.combo_graphics_api.currentData() or "dxgi"
        proxy = self.combo_dlss5_proxy.currentData() or "auto"
        arch = self.combo_dlss5_arch.currentData() or "auto"
        hook = self.combo_dlss5_hook.currentData() or None
        overlay_vk = self._reshade_hotkey_vk
        save_game_prefs(self.game.target_dir, graphics_api=gfx_api, proxy_dll=proxy)

        def _work() -> Tuple[bool, str]:
            from apps.app6_dlss5.engine.injector import DLSS5Injector, get_plugin_source_dir
            src = str(self.dlss5_source_dir or get_plugin_source_dir())
            return DLSS5Injector.inject(
                target_dir=self.game.target_dir,
                source_dir=src,
                arch_choice=arch,
                hook_point=hook,
                mode=mode,
                proxy_choice=proxy,
                graphics_api=gfx_api,
                overlay_vk=overlay_vk,
                exe_path=self.game.exe_path,
            )

        def _done(ok: bool, msg: str) -> None:
            GameCacheManager.reconcile_patch_state([self.game])
            self._dirty = True
            self._refresh_game_state()
            self.game_changed.emit(self.game)
            if ok:
                self.lbl_op_feedback.setText(f"DLSS 5 注入成功：{msg.splitlines()[0] if msg else '已完成'}")
                ModernDialog.success(self, "DLSS 5 注入成功", msg, self.is_dark)
            else:
                self.lbl_op_feedback.setText(f"DLSS 5 注入失败：{msg}")
                ModernDialog.error(self, "DLSS 5 注入失败", msg, self.is_dark)

        self._run_async_op("正在部署 DLSS 5 底座与神经重构模型，请稍候...", _work, _done)

    def _restore_dlss5_action(self):
        if not ModernDialog.confirm(
            self,
            "确认还原 DLSS 5",
            f"确定卸载《{self.game.name}》的 DLSS 5 插件并保留已有的多帧生成补丁？",
            self.is_dark,
        ):
            return

        def _work() -> Tuple[bool, str]:
            from apps.app6_dlss5.engine.injector import DLSS5Injector
            return DLSS5Injector.restore(self.game.target_dir, preserve_mfg=True)

        def _done(ok: bool, msg: str) -> None:
            GameCacheManager.reconcile_patch_state([self.game])
            self._dirty = True
            self._refresh_game_state()
            self.game_changed.emit(self.game)
            if ok:
                self.lbl_op_feedback.setText("DLSS 5 已安全卸载并还原")
                ModernDialog.success(self, "卸载还原成功", msg, self.is_dark)
            else:
                self.lbl_op_feedback.setText(f"卸载还原失败：{msg}")
                ModernDialog.warning(self, "卸载提示", msg, self.is_dark)

        self._run_async_op("正在卸载还原 DLSS 5 插件，请稍候...", _work, _done)

    def _pick_custom_cover(self):
        img_path, _ = QFileDialog.getOpenFileName(
            self,
            f"为《{self.game.name}》选择自定义封面图 (推荐 2:3 竖版海报)",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not img_path:
            return
        saved = GameCoverManager.instance().import_custom_cover(self.game.exe_path, img_path)
        if saved:
            self.game.custom_cover_image = saved
            GameCacheManager.set_custom_cover(self.game.exe_path, saved)
            self._dirty = True
            self._refresh_poster()
            self.game_changed.emit(self.game)

    def _clear_custom_cover(self):
        self.game.custom_cover_image = None
        GameCacheManager.set_custom_cover(self.game.exe_path, None)
        GameCoverManager.instance().invalidate_game(self.game.exe_path)
        self._dirty = True
        self._refresh_poster()
        self.game_changed.emit(self.game)

    def _launch_game(self):
        if self.game.exe_path and os.path.isfile(self.game.exe_path):
            try:
                subprocess.Popen([self.game.exe_path], cwd=self.game.target_dir or os.path.dirname(self.game.exe_path))
                self.lbl_op_feedback.setText(f"已启动游戏：{self.game.exe_name}")
            except Exception as exc:
                ModernDialog.warning(self, "启动失败", str(exc), self.is_dark)

    def _open_target_dir(self):
        d = self.game.target_dir or self.game.install_dir
        if d and os.path.isdir(d):
            try:
                os.startfile(d)
            except Exception as exc:
                ModernDialog.warning(self, "打开失败", str(exc), self.is_dark)

    def _copy_exe_path(self):
        QApplication.clipboard().setText(self.game.exe_path)
        self.lbl_op_feedback.setText("已复制游戏主程序完整路径到剪贴板")

    def _toggle_favourite(self):
        self.game.is_favourite = not bool(self.game.is_favourite)
        GameCacheManager.set_game_favourite(self.game.exe_path, self.game.is_favourite)
        self._dirty = True
        self._refresh_fav_hide_buttons()
        self.game_changed.emit(self.game)

    def _toggle_hidden(self):
        self.game.is_hidden = not bool(self.game.is_hidden)
        GameCacheManager.set_game_hidden(self.game.exe_path, self.game.is_hidden)
        self._dirty = True
        self._refresh_fav_hide_buttons()
        self.game_changed.emit(self.game)
