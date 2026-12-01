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

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QSizePolicy, QVBoxLayout, QWidget
)
from qfluentwidgets import (
    CaptionLabel, ComboBox, FluentIcon as FIF, HorizontalSeparator, LineEdit,
    PrimaryPushButton, PushButton, SimpleCardWidget,
    SmoothScrollArea, StrongBodyLabel, TransparentToolButton,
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
        super().__init__(host)
        self._owned_host = owned_host
        self.game = game
        self.is_dark = is_dark
        self.focus_section = focus_section
        self.dlss5_source_dir = dlss5_source_dir
        self._on_open_mfg_preset = on_open_mfg_preset
        self._on_open_rhi = on_open_rhi
        self._dirty = False

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        w, h = 840, 580
        if screen:
            avail = screen.availableGeometry()
            w = max(800, min(900, int(avail.width() * 0.72)))
            h = max(560, min(630, int(avail.height() * 0.82)))
        self.widget.setMinimumSize(w, h)
        self.widget.resize(w, h)

        self._build_ui()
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
        mfg_grid.addWidget(self.combo_mfg_backend, 1, 0)

        self.btn_mfg_preset = PushButton("配置倍率与超分预设", self.mfg_card, FIF.SETTING)
        self.btn_mfg_preset.setFixedHeight(32)
        self.btn_mfg_preset.clicked.connect(self._open_mfg_preset_action)
        mfg_grid.addWidget(self.btn_mfg_preset, 1, 1)
        mfg_card_lay.addLayout(mfg_grid)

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
        d5_grid.setVerticalSpacing(6)
        d5_grid.setColumnStretch(0, 1)
        d5_grid.setColumnStretch(1, 1)

        d5_grid.addWidget(CaptionLabel("DLSS 5 底座模式", self.d5_card), 0, 0)
        d5_grid.addWidget(CaptionLabel("渲染代理槽位", self.d5_card), 0, 1)

        self.combo_dlss5_mode = self._make_compact_combo(self.d5_card)
        self.combo_dlss5_mode.addItem("模式 B · DLSS5 NR v15.3.0 (默认推荐)", userData="MODE_B")
        self.combo_dlss5_mode.addItem("模式 A · SF PLUS 4.2.0 原生底座", userData="MODE_A")
        self.combo_dlss5_mode.addItem("模式 C · GITC Uplift 2.1.0 全 API", userData="MODE_C")
        d5_grid.addWidget(self.combo_dlss5_mode, 1, 0)

        self.combo_dlss5_proxy = self._make_compact_combo(self.d5_card)
        try:
            from apps.app6_dlss5.engine.injector import DLSS5_PROXY_SLOTS
            for key, info in DLSS5_PROXY_SLOTS.items():
                short_title = strip_leading_emoji(info["title"].split("—")[0].split("(")[0].strip())
                self.combo_dlss5_proxy.addItem(short_title, userData=key)
        except Exception:
            self.combo_dlss5_proxy.addItem("智能自动推荐", userData="auto")
            self.combo_dlss5_proxy.addItem("dxgi.dll", userData="dxgi.dll")
            self.combo_dlss5_proxy.addItem("d3d12.dll", userData="d3d12.dll")
            self.combo_dlss5_proxy.addItem("d3d11.dll", userData="d3d11.dll")
        d5_grid.addWidget(self.combo_dlss5_proxy, 1, 1)

        d5_grid.addWidget(CaptionLabel("神经重构模型架构", self.d5_card), 2, 0)
        d5_grid.addWidget(CaptionLabel("运行挂钩阶段 (Hook)", self.d5_card), 2, 1)

        self.combo_dlss5_arch = self._make_compact_combo(self.d5_card)
        self.combo_dlss5_arch.addItem("自动匹配物理显卡 (推荐)", userData="auto")
        self.combo_dlss5_arch.addItem("RTX 50 系列 (Blackwell)", userData="rtx50")
        self.combo_dlss5_arch.addItem("RTX 20 / 30 / 40 系列", userData="rtx20_30_40")
        d5_grid.addWidget(self.combo_dlss5_arch, 3, 0)

        self.combo_dlss5_hook = self._make_compact_combo(self.d5_card)
        self.combo_dlss5_hook.addItem("之后 (Upscaled · 推荐)", userData="0")
        self.combo_dlss5_hook.addItem("之前 (Render 渲染前)", userData="1")
        self.combo_dlss5_hook.addItem("后处理前 (Pre-Post)", userData="2")
        self.combo_dlss5_hook.addItem("后处理后 (Post-Process)", userData="3")
        d5_grid.addWidget(self.combo_dlss5_hook, 3, 1)
        d5_card_lay.addLayout(d5_grid)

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

    def _refresh_game_state(self):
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
