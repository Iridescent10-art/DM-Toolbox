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
from typing import Callable, Optional

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QCursor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget
)

from common.dm_ui_core import ModernDialog, SCROLLBAR_DARK_QSS, SCROLLBAR_LIGHT_QSS
from common.fluent_icons import fluent_icon, fluent_palette, strip_leading_emoji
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


class GameDetailInjectDialog(QDialog):
    """DLSS Swapper GameControl-inspired modal dialog for MFG + DLSS 5 dual injection."""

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
        super().__init__(parent)
        self.game = game
        self.is_dark = is_dark
        self.focus_section = focus_section
        self.dlss5_source_dir = dlss5_source_dir
        self._on_open_mfg_preset = on_open_mfg_preset
        self._on_open_rhi = on_open_rhi
        self._drag_pos: Optional[QPoint] = None
        self._dirty = False

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            w = max(840, min(920, int(avail.width() * 0.76)))
            h = max(600, min(680, int(avail.height() * 0.84)))
            self.resize(w, h)
            self.move(
                avail.left() + max(0, (avail.width() - w) // 2),
                avail.top() + max(0, (avail.height() - h) // 2),
            )
        else:
            self.resize(880, 640)

        self._build_ui()
        self._apply_styles()
        self._refresh_game_state()
        GameCoverManager.instance().cover_ready.connect(self._on_cover_ready)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            from common.fluent_icons import animate_dialog_entrance
            animate_dialog_entrance(self, duration_ms=155)
        except Exception:
            pass

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        self.card = QFrame()
        self.card.setObjectName("GameDetailModalCard")
        card_v = QVBoxLayout(self.card)
        card_v.setContentsMargins(24, 22, 24, 18)
        card_v.setSpacing(16)

        body_row = QHBoxLayout()
        body_row.setSpacing(24)

        # ===== LEFT COLUMN =====
        left_col = QVBoxLayout()
        left_col.setSpacing(10)
        left_col.setContentsMargins(0, 0, 0, 0)

        self.lbl_poster = QLabel()
        self.lbl_poster.setFixedSize(210, 315)
        self.lbl_poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_col.addWidget(self.lbl_poster)

        self.btn_custom_cover = QPushButton("自定义封面")
        self.btn_custom_cover.setFixedSize(210, 34)
        self.btn_custom_cover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_custom_cover.setObjectName("DetailSubBtn")
        self.btn_custom_cover.clicked.connect(self._pick_custom_cover)
        left_col.addWidget(self.btn_custom_cover)

        self.btn_clear_cover = QPushButton("恢复默认封面")
        self.btn_clear_cover.setFixedSize(210, 28)
        self.btn_clear_cover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_cover.setObjectName("DetailGhostBtn")
        self.btn_clear_cover.clicked.connect(self._clear_custom_cover)
        left_col.addWidget(self.btn_clear_cover)

        self.status_box = QFrame()
        self.status_box.setObjectName("DetailStatusBox")
        self.status_box.setFixedWidth(210)
        sb_l = QVBoxLayout(self.status_box)
        sb_l.setContentsMargins(10, 8, 10, 8)
        sb_l.setSpacing(5)

        self.lbl_live_mfg = QLabel("多帧生成: 检测中...")
        self.lbl_live_mfg.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
        self.lbl_live_mfg.setWordWrap(True)
        sb_l.addWidget(self.lbl_live_mfg)

        self.lbl_live_dlss5 = QLabel("DLSS 5: 检测中...")
        self.lbl_live_dlss5.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
        self.lbl_live_dlss5.setWordWrap(True)
        sb_l.addWidget(self.lbl_live_dlss5)

        self.lbl_live_sl = QLabel("DLSS-G: 检测中...")
        self.lbl_live_sl.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_live_sl.setWordWrap(True)
        sb_l.addWidget(self.lbl_live_sl)

        left_col.addWidget(self.status_box)
        left_col.addStretch(1)
        body_row.addLayout(left_col, 0)

        # ===== RIGHT COLUMN =====
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setObjectName("DetailRightScroll")
        self.right_scroll = scroll

        right_widget = QWidget()
        right_widget.setObjectName("DetailRightCanvas")
        rf = QVBoxLayout(right_widget)
        rf.setContentsMargins(0, 0, 8, 4)
        rf.setSpacing(12)

        lbl_name_t = QLabel("名称")
        lbl_name_t.setObjectName("FieldTitle")
        rf.addWidget(lbl_name_t)

        self.edit_name = QLineEdit(self.game.name)
        self.edit_name.setReadOnly(True)
        self.edit_name.setFixedHeight(34)
        rf.addWidget(self.edit_name)

        lbl_path_t = QLabel("注入目录 / 安装路径")
        lbl_path_t.setObjectName("FieldTitle")
        rf.addWidget(lbl_path_t)

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        self.edit_path = QLineEdit(self.game.target_dir or self.game.install_dir)
        self.edit_path.setReadOnly(True)
        self.edit_path.setFixedHeight(34)
        self.edit_path.setToolTip(f"主程序: {self.game.exe_path}\n注入目录: {self.game.target_dir}")
        path_row.addWidget(self.edit_path, 1)

        self.btn_open_dir_top = QPushButton("")
        self.btn_open_dir_top.setFixedSize(36, 34)
        self.btn_open_dir_top.setIconSize(QSize(15, 15))
        self.btn_open_dir_top.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir_top.setToolTip("在资源管理器中打开注入目录")
        self.btn_open_dir_top.setObjectName("DetailIconBtn")
        self.btn_open_dir_top.clicked.connect(self._open_target_dir)
        path_row.addWidget(self.btn_open_dir_top)
        rf.addLayout(path_row)

        # Section A: 多帧生成
        rf.addWidget(self._make_section_divider("多帧生成 (MFG) 注入"))

        mfg_grid = QGridLayout()
        mfg_grid.setHorizontalSpacing(14)
        mfg_grid.setVerticalSpacing(8)
        mfg_grid.setColumnStretch(0, 1)
        mfg_grid.setColumnStretch(1, 1)

        lbl_mfg_mode = QLabel("多帧生成引擎模式")
        lbl_mfg_mode.setObjectName("FieldTitle")
        mfg_grid.addWidget(lbl_mfg_mode, 0, 0)

        lbl_mfg_preset = QLabel("多帧倍率与参数预设")
        lbl_mfg_preset.setObjectName("FieldTitle")
        mfg_grid.addWidget(lbl_mfg_preset, 0, 1)

        self.combo_mfg_backend = self._make_compact_combo()
        self.combo_mfg_backend.addItem("智能优选 (推荐)", BackendType.SMART_AUTO)
        self.combo_mfg_backend.addItem("模式 A · dashdogy 通用多帧", BackendType.STANDALONE)
        self.combo_mfg_backend.addItem("模式 B · OptiScaler 跨卡转译", BackendType.OPTISCALER_FSR)
        self.combo_mfg_backend.addItem("模式 C · dlssg_for_sm86 原生", BackendType.DLSSG_SM86)
        self.combo_mfg_backend.addItem("模式 D · MFGAdaUnlock-RenoDX", BackendType.RESHADE_ADDON)
        mfg_grid.addWidget(self.combo_mfg_backend, 1, 0)

        self.btn_mfg_preset = QPushButton("配置倍率与超分预设")
        self.btn_mfg_preset.setFixedHeight(34)
        self.btn_mfg_preset.setIconSize(QSize(15, 15))
        self.btn_mfg_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mfg_preset.setObjectName("DetailSubBtn")
        self.btn_mfg_preset.clicked.connect(self._open_mfg_preset_action)
        mfg_grid.addWidget(self.btn_mfg_preset, 1, 1)

        mfg_act = QHBoxLayout()
        mfg_act.setSpacing(10)
        self.btn_inject_mfg = QPushButton("一键注入多帧生成")
        self.btn_inject_mfg.setFixedHeight(36)
        self.btn_inject_mfg.setIconSize(QSize(15, 15))
        self.btn_inject_mfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_inject_mfg.clicked.connect(self._inject_mfg_action)
        mfg_act.addWidget(self.btn_inject_mfg, 2)

        self.btn_restore_mfg = QPushButton("还原多帧生成")
        self.btn_restore_mfg.setFixedHeight(36)
        self.btn_restore_mfg.setIconSize(QSize(14, 14))
        self.btn_restore_mfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restore_mfg.setObjectName("DetailSubBtn")
        self.btn_restore_mfg.clicked.connect(self._restore_mfg_action)
        mfg_act.addWidget(self.btn_restore_mfg, 1)
        mfg_grid.addLayout(mfg_act, 2, 0, 1, 2)

        rf.addLayout(mfg_grid)

        # Section B: DLSS 5
        rf.addWidget(self._make_section_divider("DLSS 5 神经重构注入"))

        d5_grid = QGridLayout()
        d5_grid.setHorizontalSpacing(14)
        d5_grid.setVerticalSpacing(8)
        d5_grid.setColumnStretch(0, 1)
        d5_grid.setColumnStretch(1, 1)

        lbl_d5_mode = QLabel("DLSS 5 底座模式")
        lbl_d5_mode.setObjectName("FieldTitle")
        d5_grid.addWidget(lbl_d5_mode, 0, 0)

        lbl_d5_proxy = QLabel("渲染代理槽位")
        lbl_d5_proxy.setObjectName("FieldTitle")
        d5_grid.addWidget(lbl_d5_proxy, 0, 1)

        self.combo_dlss5_mode = self._make_compact_combo()
        self.combo_dlss5_mode.addItem("模式 B · DLSS5 NR v15.3.0 (默认推荐)", "MODE_B")
        self.combo_dlss5_mode.addItem("模式 A · SF PLUS 4.2.0 原生底座", "MODE_A")
        self.combo_dlss5_mode.addItem("模式 C · GITC Uplift 2.1.0 全 API", "MODE_C")
        d5_grid.addWidget(self.combo_dlss5_mode, 1, 0)

        self.combo_dlss5_proxy = self._make_compact_combo()
        try:
            from apps.app6_dlss5.engine.injector import DLSS5_PROXY_SLOTS
            for key, info in DLSS5_PROXY_SLOTS.items():
                short_title = strip_leading_emoji(info["title"].split("—")[0].split("(")[0].strip())
                self.combo_dlss5_proxy.addItem(short_title, key)
        except Exception:
            self.combo_dlss5_proxy.addItem("智能自动推荐", "auto")
            self.combo_dlss5_proxy.addItem("dxgi.dll", "dxgi.dll")
            self.combo_dlss5_proxy.addItem("d3d12.dll", "d3d12.dll")
            self.combo_dlss5_proxy.addItem("d3d11.dll", "d3d11.dll")
        d5_grid.addWidget(self.combo_dlss5_proxy, 1, 1)

        lbl_d5_arch = QLabel("神经重构模型架构")
        lbl_d5_arch.setObjectName("FieldTitle")
        d5_grid.addWidget(lbl_d5_arch, 2, 0)

        lbl_d5_hook = QLabel("运行挂钩阶段 (Hook)")
        lbl_d5_hook.setObjectName("FieldTitle")
        d5_grid.addWidget(lbl_d5_hook, 2, 1)

        self.combo_dlss5_arch = self._make_compact_combo()
        self.combo_dlss5_arch.addItem("自动匹配物理显卡 (推荐)", "auto")
        self.combo_dlss5_arch.addItem("RTX 50 系列 (Blackwell)", "rtx50")
        self.combo_dlss5_arch.addItem("RTX 20 / 30 / 40 系列", "rtx20_30_40")
        d5_grid.addWidget(self.combo_dlss5_arch, 3, 0)

        self.combo_dlss5_hook = self._make_compact_combo()
        self.combo_dlss5_hook.addItem("之后 (Upscaled · 推荐)", "0")
        self.combo_dlss5_hook.addItem("之前 (Render 渲染前)", "1")
        self.combo_dlss5_hook.addItem("后处理前 (Pre-Post)", "2")
        self.combo_dlss5_hook.addItem("后处理后 (Post-Process)", "3")
        d5_grid.addWidget(self.combo_dlss5_hook, 3, 1)

        d5_act = QHBoxLayout()
        d5_act.setSpacing(10)
        self.btn_inject_dlss5 = QPushButton("一键注入 DLSS 5")
        self.btn_inject_dlss5.setFixedHeight(36)
        self.btn_inject_dlss5.setIconSize(QSize(15, 15))
        self.btn_inject_dlss5.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_inject_dlss5.clicked.connect(self._inject_dlss5_action)
        d5_act.addWidget(self.btn_inject_dlss5, 2)

        self.btn_restore_dlss5 = QPushButton("还原 DLSS 5")
        self.btn_restore_dlss5.setFixedHeight(36)
        self.btn_restore_dlss5.setIconSize(QSize(14, 14))
        self.btn_restore_dlss5.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restore_dlss5.setObjectName("DetailSubBtn")
        self.btn_restore_dlss5.clicked.connect(self._restore_dlss5_action)
        d5_act.addWidget(self.btn_restore_dlss5, 1)

        self.btn_rhi = None
        if self._on_open_rhi is not None:
            self.btn_rhi = QPushButton("RHI")
            self.btn_rhi.setFixedHeight(36)
            self.btn_rhi.setIconSize(QSize(14, 14))
            self.btn_rhi.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_rhi.setObjectName("DetailSubBtn")
            self.btn_rhi.setToolTip("打开 ReShade / RHI 模组底座助手")
            self.btn_rhi.clicked.connect(lambda: self._on_open_rhi(self.game))
            d5_act.addWidget(self.btn_rhi)

        d5_grid.addLayout(d5_act, 4, 0, 1, 2)
        rf.addLayout(d5_grid)

        self.lbl_op_feedback = QLabel("支持多帧生成与 DLSS 5 自动共存注入，状态将实时同步至游戏库")
        self.lbl_op_feedback.setWordWrap(True)
        self.lbl_op_feedback.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_op_feedback.setObjectName("DetailFeedback")
        rf.addWidget(self.lbl_op_feedback)
        rf.addStretch(1)

        scroll.setWidget(right_widget)
        body_row.addWidget(scroll, 1)
        card_v.addLayout(body_row, 1)

        # ---- Bottom Footer Icon Bar (exact DLSS Swapper GameControl.xaml) ----
        sep_bot = QFrame()
        sep_bot.setFrameShape(QFrame.Shape.HLine)
        sep_bot.setObjectName("DetailDivider")
        card_v.addWidget(sep_bot)

        foot = QHBoxLayout()
        foot.setSpacing(8)

        self.btn_launch = self._make_footer_icon_btn("play", "直接启动游戏", self._launch_game)
        self.btn_folder = self._make_footer_icon_btn("folder", "打开游戏注入目录", self._open_target_dir)
        self.btn_copy = self._make_footer_icon_btn("copy", "复制游戏主程序路径", self._copy_exe_path)
        self.btn_fav = self._make_footer_icon_btn("star_filled" if self.game.is_favourite else "star", "收藏 / 取消收藏", self._toggle_favourite)
        self.btn_refresh = self._make_footer_icon_btn("refresh", "重新检测当前游戏注入状态", self._refresh_game_state)
        self.btn_hide = self._make_footer_icon_btn("eye_off" if self.game.is_hidden else "eye", "在游戏库中隐藏 / 取消隐藏", self._toggle_hidden)

        for b in (self.btn_launch, self.btn_folder, self.btn_copy, self.btn_fav, self.btn_refresh, self.btn_hide):
            foot.addWidget(b)

        foot.addStretch(1)

        self.btn_close = QPushButton("关闭")
        self.btn_close.setFixedSize(88, 34)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setObjectName("DetailSubBtn")
        self.btn_close.clicked.connect(self.accept)
        foot.addWidget(self.btn_close)

        card_v.addLayout(foot)
        outer.addWidget(self.card)

    @staticmethod
    def _make_compact_combo() -> QComboBox:
        cb = QComboBox()
        cb.setFixedHeight(34)
        cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        cb.setMinimumContentsLength(8)
        cb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        return cb

    def _make_section_divider(self, title: str) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        hl = QHBoxLayout(w)
        hl.setContentsMargins(0, 4, 0, 0)
        hl.setSpacing(10)
        lbl = QLabel(title)
        lbl.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
        lbl.setObjectName("SectionHeader")
        hl.addWidget(lbl)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setObjectName("DetailDivider")
        hl.addWidget(line, 1)
        return w

    def _make_footer_icon_btn(self, icon_name: str, tooltip: str, slot) -> QPushButton:
        b = QPushButton("")
        b.setProperty("fluent_icon_name", icon_name)
        b.setFixedSize(36, 34)
        b.setIconSize(QSize(15, 15))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tooltip)
        b.setObjectName("DetailIconBtn")
        b.clicked.connect(slot)
        return b

    def _apply_styles(self):
        d = self.is_dark
        pal = fluent_palette(d)

        self.card.setStyleSheet(f"""
            QFrame#GameDetailModalCard {{
                background-color: {pal['bg1']};
                border: 1px solid {pal['border_strong']};
                border-radius: 10px;
            }}
            QLabel#FieldTitle {{
                color: {pal['text']};
                font-size: 12px;
                font-weight: 600;
                background: transparent;
                border: none;
            }}
            QLabel#SectionHeader {{
                color: {pal['accent']};
                background: transparent;
                border: none;
            }}
            QLabel#DetailFeedback {{
                color: {pal['text_muted']};
                background: transparent;
                border: none;
            }}
            QFrame#DetailDivider {{
                background-color: {pal['divider']};
                max-height: 1px;
                border: none;
            }}
            QFrame#DetailStatusBox {{
                background-color: {pal['bg0']};
                border: 1px solid {pal['border']};
                border-radius: 6px;
            }}
            QLineEdit {{
                background-color: {pal['bg2']};
                color: {pal['text']};
                border: 1px solid {pal['border_strong']};
                border-radius: 5px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            QComboBox {{
                background-color: {pal['bg2']};
                color: {pal['text']};
                border: 1px solid {pal['border_strong']};
                border-radius: 5px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            QComboBox:hover {{
                border-color: {pal['accent']};
            }}
            QComboBox QAbstractItemView {{
                background-color: {pal['bg1']};
                color: {pal['text']};
                selection-background-color: {pal['accent_solid']};
                selection-color: #FFFFFF;
            }}
            QPushButton#DetailSubBtn, QPushButton#DetailIconBtn {{
                background-color: {pal['bg2']};
                color: {pal['text']};
                border: 1px solid {pal['border_strong']};
                border-radius: 5px;
                font-size: 12px;
                font-weight: 500;
                padding: 4px 12px;
            }}
            QPushButton#DetailSubBtn:hover, QPushButton#DetailIconBtn:hover {{
                background-color: {pal['hover']};
                border-color: {pal['accent']};
            }}
            QPushButton#DetailSubBtn:disabled {{
                color: {pal['text_muted']};
            }}
            QPushButton#DetailGhostBtn {{
                background: transparent;
                color: {pal['text_sub']};
                border: 1px dashed {pal['border_strong']};
                border-radius: 5px;
                font-size: 11px;
            }}
            QPushButton#DetailGhostBtn:hover {{
                color: {pal['text']};
                border-color: {pal['accent']};
            }}
        """)

        # Monochrome vector icons on controls
        self.btn_open_dir_top.setIcon(fluent_icon("external_link", pal["text"], size=15))
        self.btn_mfg_preset.setIcon(fluent_icon("sliders", pal["text"], size=14))
        self.btn_inject_mfg.setIcon(fluent_icon("bolt", "#FFFFFF", size=15))
        self.btn_restore_mfg.setIcon(fluent_icon("rotate_ccw", pal["text"], size=14))
        self.btn_inject_dlss5.setIcon(fluent_icon("sparkles", "#FFFFFF", size=15))
        self.btn_restore_dlss5.setIcon(fluent_icon("trash", pal["text"], size=14))
        if self.btn_rhi is not None:
            self.btn_rhi.setIcon(fluent_icon("wrench", pal["text"], size=14))

        for b in (self.btn_launch, self.btn_folder, self.btn_copy, self.btn_refresh):
            b.setIcon(fluent_icon(b.property("fluent_icon_name"), pal["text"], size=15))

        self.btn_inject_mfg.setStyleSheet("""
            QPushButton {
                background-color: #2F8F5B;
                color: #FFFFFF;
                border: none;
                border-radius: 6px;
                font-size: 12px;
                font-weight: 600;
                padding: 6px 14px;
            }
            QPushButton:hover { background-color: #26784C; }
            QPushButton:pressed { background-color: #1F633F; }
        """)
        self.btn_inject_dlss5.setStyleSheet("""
            QPushButton {
                background-color: #0078D4;
                color: #FFFFFF;
                border: none;
                border-radius: 6px;
                font-size: 12px;
                font-weight: 600;
                padding: 6px 14px;
            }
            QPushButton:hover { background-color: #198CE6; }
            QPushButton:pressed { background-color: #005A9E; }
        """)

        sb_qss = SCROLLBAR_DARK_QSS if d else SCROLLBAR_LIGHT_QSS
        self.right_scroll.setStyleSheet(
            sb_qss + "\nQScrollArea#DetailRightScroll, QWidget#DetailRightCanvas { background: transparent; border: none; }"
        )
        self.right_scroll.viewport().setStyleSheet("background: transparent;")
        self._refresh_fav_hide_buttons()

    def _refresh_fav_hide_buttons(self):
        pal = fluent_palette(self.is_dark)
        if self.game.is_favourite:
            self.btn_fav.setIcon(fluent_icon("star_filled", "#FCE100", size=15))
        else:
            self.btn_fav.setIcon(fluent_icon("star", pal["text"], size=15))
        if self.game.is_hidden:
            self.btn_hide.setIcon(fluent_icon("eye_off", pal["danger_fg"], size=15))
            self.btn_hide.setToolTip("取消隐藏此游戏")
        else:
            self.btn_hide.setIcon(fluent_icon("eye", pal["text"], size=15))
            self.btn_hide.setToolTip("在游戏库中隐藏此游戏")

    def _refresh_poster(self):
        pm = GameCoverManager.instance().render_cover_pixmap(
            self.game, 210, 315, radius=8, is_dark=self.is_dark, trigger_async=True
        )
        self.lbl_poster.setPixmap(pm)
        self.btn_clear_cover.setVisible(bool(self.game.custom_cover_image))

    def _on_cover_ready(self, exe_key: str, _path: str):
        if (self.game.exe_path or "").lower() == exe_key:
            self._refresh_poster()

    def _refresh_game_state(self):
        GameCacheManager.reconcile_patch_state([self.game])
        dual = resolve_dual_game_badges(self.game)
        pal = fluent_palette(self.is_dark)
        self._refresh_poster()
        self._refresh_fav_hide_buttons()

        self.lbl_live_mfg.setText(f"多帧生成: {dual['mfg_text']}")
        self.lbl_live_mfg.setStyleSheet(f"color: {dual['mfg_color']}; background: transparent; border: none;")

        self.lbl_live_dlss5.setText(f"DLSS 5: {dual['dlss5_text']}")
        self.lbl_live_dlss5.setStyleSheet(f"color: {dual['dlss5_color']}; background: transparent; border: none;")

        sl_parts = []
        if self.game.streamline_ver:
            sl_parts.append(f"SL {self.game.streamline_ver}")
        if self.game.dlssg_ver:
            sl_parts.append(f"DLSS-G {self.game.dlssg_ver}")
        sl_str = " · ".join(sl_parts) if sl_parts else (
            "原生支持 DLSS-G" if self.game.qualification == QualificationStatus.QUALIFIED else "通用/跨卡转译"
        )
        self.lbl_live_sl.setText(sl_str)
        self.lbl_live_sl.setStyleSheet(f"color: {pal['text_muted']}; background: transparent; border: none;")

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

        self.btn_restore_mfg.setEnabled(bool(self.game.is_patched))
        self.btn_restore_dlss5.setEnabled(bool(dual["dlss5_injected"]))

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
        except Exception as exc:
            ModernDialog.warning(self, "无法打开预设面板", str(exc), self.is_dark)

    def _inject_mfg_action(self):
        if not self._check_anticheat("多帧生成注入"):
            return
        backend = self.combo_mfg_backend.currentData() or BackendType.SMART_AUTO
        self.lbl_op_feedback.setText("正在执行多帧生成注入，请稍候...")
        QApplication.processEvents()
        try:
            from apps.app2_mfg.core.patcher import PatchEngine
            engine = PatchEngine(str(APP2_DIR))
            ok, msg = engine.patch_game(self.game, requested_backend=backend)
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
        except Exception as exc:
            self.lbl_op_feedback.setText(f"注入异常：{exc}")
            ModernDialog.error(self, "多帧生成注入异常", str(exc), self.is_dark)

    def _restore_mfg_action(self):
        if not ModernDialog.confirm(
            self,
            "确认还原多帧生成",
            f"确定将《{self.game.name}》的多帧生成补丁安全撤销并还原至官方原版？",
            self.is_dark,
        ):
            return
        self.lbl_op_feedback.setText("正在还原多帧生成补丁...")
        QApplication.processEvents()
        try:
            from apps.app2_mfg.core.rollback import RollbackEngine
            rb = RollbackEngine()
            ok, msg = rb.rollback(self.game.target_dir, exe_name=self.game.exe_name, clean_all=False)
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
        except Exception as exc:
            self.lbl_op_feedback.setText(f"还原异常：{exc}")
            ModernDialog.error(self, "还原失败", str(exc), self.is_dark)

    def _inject_dlss5_action(self):
        if not self._check_anticheat("DLSS 5 注入"):
            return
        mode = self.combo_dlss5_mode.currentData() or "MODE_B"
        proxy = self.combo_dlss5_proxy.currentData() or "auto"
        arch = self.combo_dlss5_arch.currentData() or "auto"
        hook = self.combo_dlss5_hook.currentData() or "0"
        self.lbl_op_feedback.setText("正在执行 DLSS 5 插件注入，请稍候...")
        QApplication.processEvents()
        try:
            from apps.app6_dlss5.engine.injector import DLSS5Injector, get_plugin_source_dir
            src = str(self.dlss5_source_dir or get_plugin_source_dir())
            ok, msg = DLSS5Injector.inject(
                target_dir=self.game.target_dir,
                source_dir=src,
                arch_choice=arch,
                hook_point=hook,
                mode=mode,
                proxy_choice=proxy,
            )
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
        except Exception as exc:
            self.lbl_op_feedback.setText(f"DLSS 5 注入异常：{exc}")
            ModernDialog.error(self, "DLSS 5 注入异常", str(exc), self.is_dark)

    def _restore_dlss5_action(self):
        if not ModernDialog.confirm(
            self,
            "确认还原 DLSS 5",
            f"确定卸载《{self.game.name}》的 DLSS 5 插件并保留已有的多帧生成补丁？",
            self.is_dark,
        ):
            return
        self.lbl_op_feedback.setText("正在卸载还原 DLSS 5 插件...")
        QApplication.processEvents()
        try:
            from apps.app6_dlss5.engine.injector import DLSS5Injector
            ok, msg = DLSS5Injector.restore(self.game.target_dir, preserve_mfg=True)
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
        except Exception as exc:
            self.lbl_op_feedback.setText(f"卸载异常：{exc}")
            ModernDialog.error(self, "卸载失败", str(exc), self.is_dark)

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
