# -*- coding: utf-8 -*-
"""
Native Fluent secondary dialogs for app2_mfg (zero hand-written QSS):
  - ModernTranslationGuideDialog : 4-mode hotkey & OptiScaler Chinese reference guide
  - OptiScalerPresetDialog       : Mode A / B / C / D presets + bi-directional INI sync
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CheckBox, ComboBox, FluentIcon as FIF,
    HorizontalSeparator, MessageBoxBase, PushButton, SegmentedWidget,
    SimpleCardWidget, Slider, SmoothScrollArea, StrongBodyLabel,
    SubtitleLabel, TextBrowser, isDarkTheme,
)

from common.dm_ui_core import ModernDialog
from common.fluent_dialogs import FrostedMessageBoxBase
from apps.app2_mfg.core.ini_sync import IniConfigManager
from apps.app2_mfg.core.models import GameInfo
from apps.app2_mfg.core.optiscaler_config import (
    DEFAULT_DLSSG_SM86_PRESET,
    DEFAULT_MODE_A_PRESET,
    DEFAULT_OPTISCALER_PRESET,
    get_adaptive_default_dlss_preset,
    load_dlssg_sm86_preset,
    load_mode_a_preset,
    load_optiscaler_preset,
    load_reshade_preset,
    save_dlssg_sm86_preset,
    save_mode_a_preset,
    save_optiscaler_preset,
    save_reshade_preset,
)
from apps.app2_mfg.core.utils import get_system_gpu_name, is_amd_gpu

ROOT_DIR = Path(__file__).resolve().parent.parent.parent


def _host_window(parent: Optional[QWidget]):
    if isinstance(parent, QWidget):
        return parent.window() or parent, None
    active = QApplication.activeWindow()
    if active is not None:
        return active, None
    host = QWidget()
    host.resize(1080, 780)
    return host, host


def _make_combo(parent: QWidget) -> ComboBox:
    cb = ComboBox(parent)
    cb.setMinimumWidth(180)
    cb.setFixedHeight(32)
    cb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return cb


def _add_combo_items(combo: ComboBox, items: list) -> None:
    for text, data in items:
        combo.addItem(text, userData=data)


def _style_transparent_scroll_and_stack(stack: QStackedWidget) -> None:
    stack.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")


def _wrap_transparent_scroll(parent_stack: QStackedWidget, inner: QWidget) -> SmoothScrollArea:
    inner.setObjectName("PresetTabInner")
    inner.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    inner.setStyleSheet("QWidget#PresetTabInner { background: transparent; }")
    scroll = SmoothScrollArea(parent_stack)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(inner)
    scroll.enableTransparentBackground()
    scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    scroll.viewport().setStyleSheet("background: transparent;")
    scroll.setStyleSheet(
        "QScrollArea { background: transparent; border: none; }"
        "QScrollBar:vertical { background: transparent; width: 6px; margin: 4px 0; }"
        "QScrollBar::handle:vertical { background: rgba(128, 128, 128, 0.35); border-radius: 3px; min-height: 28px; }"
        "QScrollBar::handle:vertical:hover { background: rgba(128, 128, 128, 0.55); }"
        "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
    )
    return scroll


_DLSS_PRESET_ITEMS = [
    ("Default (直通 · 不覆盖游戏或驱动模型)", "Default"),
    ("Preset M · DLSS 4.5 Transformer (40/50系推荐)", "M"),
    ("Preset L · DLSS 4.5 (高倍超分 / 4K 优化)", "L"),
    ("Preset K · DLSS 4 Transformer (20/30系推荐)", "K"),
    ("Preset J · DLSS 4 (植被与铁丝网细节强化)", "J"),
    ("Preset F · CNN (DLAA 与超性能模式)", "F"),
    ("Preset E · DLSS 3.7 CNN (动静平衡最佳)", "E"),
    ("Preset D · CNN (经典默认档位)", "D"),
    ("Preset C · CNN (高速移动射击游戏)", "C"),
    ("Preset B · CNN (长距离纹理细节)", "B"),
    ("Preset A · CNN (静态画面稳定性)", "A"),
]


class ModernTranslationGuideDialog(FrostedMessageBoxBase):
    """Fluent interactive guide & English-Chinese translation modal (Mode A/B/C/D)."""

    def __init__(self, parent=None, is_dark: Optional[bool] = None, initial_tab: int = 0):
        host, owned = _host_window(parent)
        super().__init__(host)
        self._owned_host = owned
        self.is_dark = isDarkTheme() if is_dark is None else bool(is_dark)

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        w, h = 880, 650
        if screen:
            avail = screen.availableGeometry()
            w = max(820, min(980, int(avail.width() * 0.78)))
            h = max(560, min(740, int(avail.height() * 0.82)))
        self.widget.setMinimumSize(w, h)

        self.viewLayout.addWidget(SubtitleLabel("四大插帧模式使用指南与游戏内中英文对照速查", self))
        sub = CaptionLabel("全插帧方案保姆级教程、按键说明与 OptiScaler 游戏内悬浮菜单逐项中文释义", self)
        sub.setWordWrap(True)
        self.viewLayout.addWidget(sub)

        self.pivot = SegmentedWidget(self)
        self.pivot.setFixedHeight(34)
        self.tabs_stack = QStackedWidget(self)
        _style_transparent_scroll_and_stack(self.tabs_stack)
        specs = [
            ("mode_a", "模式 A · dashdogy (Backspace)", self._html_a()),
            ("mode_b", "模式 B · OptiScaler (Insert)", self._html_b()),
            ("mode_c", "模式 C · dlssg_sm86 (RTX 20/30)", self._html_c()),
            ("mode_d", "模式 D · RenoDX (Home)", self._html_d()),
        ]
        self._keys = [s[0] for s in specs]
        self._tab_labels = [s[1] for s in specs]
        for key, label, html in specs:
            tb = TextBrowser(self.tabs_stack)
            tb.setOpenExternalLinks(True)
            tb.setHtml(html)
            self.tabs_stack.addWidget(tb)
            self.pivot.addItem(key, label, onClick=lambda _c=False, k=key: self._switch(k))
        self.pivot.currentItemChanged.connect(self._switch)
        self.viewLayout.addWidget(self.pivot)
        self.viewLayout.addWidget(self.tabs_stack, 1)

        # Compatibility view for callers inspecting `.tabs.count() / .tabs.tabText(i) / .tabs.currentIndex()`
        self.tabs = self.tabs_stack
        self.tabs.tabText = lambda i: self._tab_labels[i] if 0 <= i < len(self._tab_labels) else ""

        idx = max(0, min(len(self._keys) - 1, int(initial_tab)))
        self._switch(self._keys[idx])

        self.vBoxLayout.insertWidget(1, HorizontalSeparator(self.widget))
        self.buttonGroup.setFixedHeight(54)
        self.buttonLayout.setContentsMargins(24, 10, 24, 10)
        self.yesButton.setText("我知道了")
        self.yesButton.setFixedSize(116, 34)
        self.cancelButton.hide()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._resync_pivot_indicator)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._resync_pivot_indicator)

    def _resync_pivot_indicator(self) -> None:
        try:
            self.pivot._adjustIndicatorPos()
            self.pivot.update()
        except Exception:
            pass

    def _switch(self, key: str) -> None:
        if key not in self._keys:
            return
        idx = self._keys.index(key)
        self.tabs_stack.setCurrentIndex(idx)
        if self.pivot.currentRouteKey() != key:
            self.pivot.setCurrentItem(key)

    @staticmethod
    def _html_a() -> str:
        return """
        <h3>模式 A · dashdogy 独立代理（Backspace）</h3>
        <p><b>适用显卡</b>：NVIDIA RTX 20/30/40/50、AMD Radeon、Intel Arc（全显卡支持；AMD / Intel 默认走 XeSS 多帧生成 XeMFG）。</p>
        <p><b>核心优势</b>：零外部依赖，使用系统级代理 DLL (<code>version.dll</code> 或 <code>winmm.dll</code>) 劫持注入，性能损耗为 0。</p>
        <p><b>游戏内快捷键</b>：按下键盘 <b>【Backspace】</b> 呼出或隐藏内置设置菜单。</p>
        <p><b>开启方式</b>：进入游戏【画质设置】打开【DLSS 帧生成】开关即可。</p>
        """

    @staticmethod
    def _html_b() -> str:
        return """
        <h3>模式 B · OptiScaler 跨卡转译（Insert）</h3>
        <p><b>适用显卡</b>：全架构通用 —— NVIDIA RTX / GTX、AMD Radeon、Intel Arc。</p>
        <p><b>核心使用方法</b>：修补完成后进游戏开启原本灰掉的<b>【DLSS 帧生成】</b>，OptiScaler 底层转译为 <b>Intel XeFG</b> 或 <b>AMD FSR 3.1 FG</b>。</p>
        <p><b>快捷键</b>：按下键盘 <b>【Insert】</b> 呼出悬浮菜单（4K 下可在预设面板把 Menu Scale 调为 <code>2.0x</code>）。</p>
        <hr><h4>游戏内悬浮菜单中英文对照表</h4>
        <table border="1" cellpadding="6" cellspacing="0" width="100%">
          <tr><th>英文原版</th><th>中文释义</th><th>推荐操作</th></tr>
          <tr><td><b>Upscalers</b></td><td>超分辨率算法引擎</td><td>默认继承 DLSS，可切换为 XeSS / FSR。</td></tr>
          <tr><td><b>Frame Generation</b></td><td>帧生成 / 插帧模块</td><td>FG Input 保持 <code>DLSSG</code>，FG Output 选 <code>XeFG</code>（支持多倍插帧）。</td></tr>
          <tr><td><b>Framerate / VRR</b></td><td>帧率与防撕裂锁帧</td><td>可开启 Reflex 并输入刷新率计算 VRR 上限。</td></tr>
          <tr><td><b>Sharpness</b></td><td>RCAS 锐化</td><td>建议 <code>0.300 ~ 0.500</code>。</td></tr>
          <tr><td><b>Save Settings</b></td><td>保存配置</td><td>永久写入游戏目录 <code>OptiScaler.ini</code>。</td></tr>
        </table>
        """

    @staticmethod
    def _html_c() -> str:
        return """
        <h3>模式 C · dlssg_for_sm86 原生插帧（RTX 20/30 系首选）</h3>
        <p><b>核心原理</b>：通过拦截 <code>NVSDK_NGX_D3D12_EvaluateFeature</code> 直接调用原生插帧内核，不挂钩 SwapChain，天然与 DLSS 5 零冲突共存。</p>
        <ul>
          <li><b>独立物理槽位</b>：DLSS 5 独占 <code>dxgi.dll</code>，模式 C 运行于 <code>version.dll</code>；</li>
          <li><b>超分辨率让位</b>：SuperResolution 保持 <code>Off</code>，由 DLSS 5 负责重构、dlssg_sm86 负责插帧；</li>
        </ul>
        <table border="1" cellpadding="6" cellspacing="0" width="100%">
          <tr><th>参数项</th><th>中文释义</th><th>推荐设定</th></tr>
          <tr><td><b>MaxGeneratedFrames</b></td><td>插帧上限</td><td>默认 <code>2</code>(3X) 或 <code>3</code>(4X)。</td></tr>
          <tr><td><b>Optimized</b></td><td>硬件流水线优化</td><td>默认 <code>2</code>（轻量硬件加速）。</td></tr>
          <tr><td><b>Preset</b></td><td>DLSS-G 预设</td><td>Model C (FG Lite 轻量插帧)。</td></tr>
          <tr><td><b>ProxyDll</b></td><td>代理槽位</td><td>默认 <code>version.dll</code>。</td></tr>
        </table>
        """

    @staticmethod
    def _html_d() -> str:
        return """
        <h3>模式 D · MFGAdaUnlock-RenoDX（Home）</h3>
        <p>使用 <code>renodx-mfgunlock.addon64</code>，工具箱自动部署 ReShade 6.8 底座，无需手动装 RHI；可与 DLSS 5 同时加载。</p>
        <p>进游戏按 <b>Home</b> → Add-ons → <b>MFG Unlock</b>，可直接选 3x / 4x / 6x 或开启动态倍率。</p>
        """


class OptiScalerPresetDialog(FrostedMessageBoxBase):
    """
    Native Fluent modal for Mode A / B / C / D presets + bi-directional INI sync.
    Retains all public attributes & slots expected by backend & automated verification tests.
    """

    def __init__(
        self,
        parent=None,
        is_dark: bool = False,
        game: Optional[GameInfo] = None,
        initial_mode: Optional[str] = None,
        *args,
        current_mode: Optional[str] = None,
        mode: Optional[str] = None,
        active_mode: Optional[str] = None,
        **kwargs,
    ):
        if isinstance(parent, str):
            initial_mode = parent
            parent = None

        host, owned = _host_window(parent)
        super().__init__(host)
        self._owned_host = owned
        self.is_dark = isDarkTheme() if is_dark is None else bool(is_dark)
        self.is_dark_mode = self.is_dark
        self.game = game or (parent.selected_game if hasattr(parent, "selected_game") else None)
        self.detected_gpu_name = getattr(parent, "detected_gpu_name", None) or get_system_gpu_name()

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        w, h = 840, 590
        if screen:
            avail = screen.availableGeometry()
            w = max(800, min(900, int(avail.width() * 0.72)))
            h = max(560, min(660, int(avail.height() * 0.84)))
        self.widget.setMinimumSize(w, h)
        self.widget.resize(w, h)

        # Load presets: Mode A (dashdogy), Mode B (OptiScaler), Mode C (dlssg_for_sm86), Mode D (RenoDX)
        self.preset_a = load_mode_a_preset()
        self.preset_b = load_optiscaler_preset()
        self.preset_c = load_dlssg_sm86_preset()
        self.preset_d = load_reshade_preset()
        self.preset_sm86 = self.preset_c

        if self.game and self.game.target_dir:
            disk_a = IniConfigManager.read_mode_a_reverse(self.game.target_dir)
            if disk_a:
                self.preset_a.update(disk_a)
            disk_opti = IniConfigManager.read_mode_c_reverse(self.game.target_dir)
            if disk_opti:
                if disk_opti.get("dx12_upscaler") in ("xess", "dlss") and not self.preset_b.get("user_customized_upscaler", False):
                    disk_opti["dx12_upscaler"] = "auto"
                self.preset_b.update(disk_opti)
            else:
                self.preset_b["dx12_upscaler"] = "auto"
            disk_d = IniConfigManager.read_mode_b_reverse(self.game.target_dir)
            if disk_d:
                self.preset_d.update(disk_d)
            disk_c = IniConfigManager.read_dlssg_sm86_reverse(self.game.target_dir)
            if disk_c:
                self.preset_c.update(disk_c)
        else:
            self.preset_b["dx12_upscaler"] = "auto"

        if not self.preset_b.get("user_customized_upscaler", False):
            self.preset_b["dx12_upscaler"] = "auto"

        # Resolve initial mode tab
        raw_mode = initial_mode or current_mode or mode or active_mode or kwargs.get("initial_tab") or kwargs.get("tab")
        for arg in args:
            if isinstance(arg, str):
                raw_mode = arg
                break

        if not raw_mode and parent and hasattr(parent, "combo_backend") and parent.combo_backend:
            cb_data = parent.combo_backend.currentData()
            cb_str = str(cb_data.value if hasattr(cb_data, "value") else cb_data).lower()
            if "standalone" in cb_str or "dashdogy" in cb_str:
                raw_mode = "A"
            elif "optiscaler" in cb_str or "fsr" in cb_str or "xess" in cb_str:
                raw_mode = "B"
            elif "dlssg" in cb_str or "sm86" in cb_str:
                raw_mode = "C"
            elif "reshade" in cb_str or "mavis" in cb_str:
                raw_mode = "D"

        if not raw_mode and self.game:
            if self.game.patched_backend:
                pb = str(self.game.patched_backend).lower()
                if "standalone" in pb or "dashdogy" in pb:
                    raw_mode = "A"
                elif "optiscaler" in pb or "fsr" in pb or "xess" in pb:
                    raw_mode = "B"
                elif "dlssg" in pb or "sm86" in pb:
                    raw_mode = "C"
                elif "mavismmg" in pb or "reshade" in pb or "adaunlock" in pb:
                    raw_mode = "D"
            elif self.game.target_dir:
                td = Path(self.game.target_dir)
                if (td / "dlssg_sm86.ini").exists() or (td / "dlssg_sm86").exists():
                    raw_mode = "C"
                elif (td / "OptiScaler.ini").exists() or (td / "nvngx.ini").exists():
                    raw_mode = "B"
                elif (td / "RTXMFG-UI.ini").exists() or (td / "mfg_unlocker.ini").exists():
                    raw_mode = "A"

        mode_upper = str(raw_mode or "A").upper().strip()
        if mode_upper.startswith("D") or "MAVIS" in mode_upper or "ADAUNLOCK" in mode_upper:
            target_idx = 3
        elif any(k in mode_upper for k in ["SM86", "DLSSG", "C"]):
            target_idx = 2
        elif any(k in mode_upper for k in ["OPTISCALER", "XESS", "FSR", "B"]):
            target_idx = 1
        else:
            target_idx = 0
        self.initial_tab_index = target_idx

        self._build_ui()
        self._apply_frosted_tokens()

    def _wrap_scroll(self, inner: QWidget) -> SmoothScrollArea:
        return _wrap_transparent_scroll(self.stacked_widget, inner)

    def _apply_frosted_tokens(self) -> None:
        super()._apply_frosted_tokens()
        if not hasattr(self, "lbl_sync_badge"):
            return
        dark = self._effective_is_dark()
        if dark:
            card_bg = "rgba(255, 255, 255, 0.065)"
            card_border = "rgba(255, 255, 255, 0.10)"
            input_bg = "rgba(10, 14, 20, 0.50)"
            input_border = "rgba(255, 255, 255, 0.14)"
            input_hover = "rgba(255, 255, 255, 0.28)"
            sep_col = "rgba(255, 255, 255, 0.10)"
            fg_col = "#F3F4F6"
            sub_col = "#A1A1AA"
            seg_bg = "rgba(255, 255, 255, 0.045)"
            pill_bg = "rgba(255, 255, 255, 0.08)"
            pill_fg = "#D1D5DB"
            sync_bg = "rgba(46, 194, 126, 0.18)"
            sync_border = "rgba(46, 194, 126, 0.42)"
            sync_fg = "#34D399"
        else:
            card_bg = "rgba(255, 255, 255, 0.64)"
            card_border = "rgba(0, 0, 0, 0.08)"
            input_bg = "rgba(255, 255, 255, 0.88)"
            input_border = "rgba(0, 0, 0, 0.12)"
            input_hover = "rgba(0, 0, 0, 0.26)"
            sep_col = "rgba(0, 0, 0, 0.08)"
            fg_col = "#18181B"
            sub_col = "#52525B"
            seg_bg = "rgba(0, 0, 0, 0.04)"
            pill_bg = "rgba(0, 0, 0, 0.06)"
            pill_fg = "#3F3F46"
            sync_bg = "rgba(16, 185, 129, 0.14)"
            sync_border = "rgba(16, 185, 129, 0.38)"
            sync_fg = "#059669"

        self.widget.setStyleSheet(
            f"QFrame#centerWidget {{ background: transparent; border: none; }}"
            f"QFrame#buttonGroup {{ background: transparent; border: none; }}"
            f"QFrame#centerWidget SimpleCardWidget, QFrame#centerWidget ElevatedCardWidget {{"
            f"  background-color: {card_bg}; border: 1px solid {card_border}; border-radius: 10px;"
            f"}}"
            f"QFrame#centerWidget ComboBox, QFrame#centerWidget LineEdit {{"
            f"  background-color: {input_bg}; border: 1px solid {input_border}; border-radius: 6px; color: {fg_col};"
            f"}}"
            f"QFrame#centerWidget ComboBox:hover, QFrame#centerWidget LineEdit:hover {{"
            f"  border: 1px solid {input_hover};"
            f"}}"
            f"QFrame#centerWidget StrongBodyLabel, QFrame#centerWidget SubtitleLabel, QFrame#centerWidget CheckBox {{"
            f"  color: {fg_col}; background: transparent;"
            f"}}"
            f"QFrame#centerWidget CaptionLabel, QFrame#centerWidget BodyLabel {{"
            f"  color: {sub_col}; background: transparent;"
            f"}}"
            f"QFrame#centerWidget SegmentedWidget {{"
            f"  background-color: {seg_bg}; border: 1px solid {card_border}; border-radius: 8px; padding: 2px;"
            f"}}"
            f"QFrame#centerWidget HorizontalSeparator {{"
            f"  background-color: {sep_col}; border: none; max-height: 1px;"
            f"}}"
        )
        if self.game:
            self.lbl_sync_badge.setStyleSheet(
                f"QLabel {{ background-color: {sync_bg}; border: 1px solid {sync_border}; "
                f"border-radius: 11px; padding: 0 10px; font-size: 11px; font-weight: 600; color: {sync_fg}; }}"
            )
        else:
            self.lbl_sync_badge.setStyleSheet(
                f"QLabel {{ background-color: {pill_bg}; border: 1px solid {card_border}; "
                f"border-radius: 11px; padding: 0 10px; font-size: 11px; color: {pill_fg}; }}"
            )
        if hasattr(self, "lbl_sharp_val"):
            self.lbl_sharp_val.setStyleSheet(
                f"QLabel {{ background-color: {pill_bg}; border: 1px solid {card_border}; "
                f"border-radius: 9px; padding: 0 8px; font-size: 11px; font-weight: 600; color: {fg_col}; }}"
            )

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._resync_pivot_indicator)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._resync_pivot_indicator)

    def _resync_pivot_indicator(self) -> None:
        try:
            self.pivot._adjustIndicatorPos()
            self.pivot.update()
        except Exception:
            pass

    def _build_ui(self) -> None:
        self.viewLayout.setContentsMargins(22, 16, 22, 10)
        self.viewLayout.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(10)
        hdr.addWidget(SubtitleLabel("多帧生成引擎预设配置", self))
        hdr.addStretch(1)
        badge_txt = f"已绑定 · {self.game.name}" if self.game else "全局默认预设"
        self.lbl_sync_badge = QLabel(badge_txt, self)
        self.lbl_sync_badge.setFixedHeight(22)
        self.lbl_sync_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self.game:
            self.lbl_sync_badge.setToolTip(f"保存后将双向同步写入 {self.game.target_dir}")
        hdr.addWidget(self.lbl_sync_badge)
        self.viewLayout.addLayout(hdr)

        self._tab_keys = ["mode_a", "mode_b", "mode_c", "mode_d"]
        tab_labels = [
            "模式 A · dashdogy",
            "模式 B · OptiScaler",
            "模式 C · dlssg_sm86",
            "模式 D · RenoDX",
        ]
        tooltips = [
            "模式 A: dashdogy 原生多帧解锁器 (Backspace 菜单)",
            "模式 B: OptiScaler 跨架构转译 (Insert 菜单)",
            "模式 C: dlssg_for_sm86 原生插帧 (RTX 20/30 首选)",
            "模式 D: MFGAdaUnlock-RenoDX (Home 面板)",
        ]
        if 0 <= self.initial_tab_index < len(tooltips):
            tooltips[self.initial_tab_index] += " · 当前正在使用该模式"

        self.pivot = SegmentedWidget(self)
        self.pivot.setFixedHeight(34)
        self.tab_buttons = []
        for idx, (k, text) in enumerate(zip(self._tab_keys, tab_labels)):
            self.pivot.addItem(k, text, onClick=lambda _c=False, i=idx: self.switch_preset_tab(i))
            item = self.pivot.widget(k)
            item.setToolTip(tooltips[idx])
            self.tab_buttons.append(item)
        self.pivot.currentItemChanged.connect(self._on_pivot_key)
        self.viewLayout.addWidget(self.pivot)

        self.stacked_widget = QStackedWidget(self)
        _style_transparent_scroll_and_stack(self.stacked_widget)
        self.tab_widget = self.stacked_widget
        self.tab_widget.tabText = lambda i: self.tab_buttons[i].text()

        self.stacked_widget.addWidget(self._wrap_scroll(self._build_mode_a_tab()))
        self.stacked_widget.addWidget(self._wrap_scroll(self._build_mode_b_tab()))
        self.stacked_widget.addWidget(self._wrap_scroll(self._build_dlssg_sm86_tab()))
        self.stacked_widget.addWidget(self._wrap_scroll(self._build_mode_d_tab()))
        self.stacked_widget.currentChanged.connect(self._on_stack_idx)
        self.viewLayout.addWidget(self.stacked_widget, 1)

        tip = CaptionLabel("保存后立即写入配置文件；若游戏正在运行，请按对应菜单热键重载或重启游戏生效。", self)
        tip.setWordWrap(True)
        self.viewLayout.addWidget(tip)

        # Unified Footer Action Bar (separator + left Reset + right Cancel / Save)
        self.vBoxLayout.insertWidget(1, HorizontalSeparator(self.widget))
        self.buttonGroup.setFixedHeight(54)
        self.buttonLayout.setContentsMargins(22, 10, 22, 10)
        self.buttonLayout.setSpacing(10)

        self.btn_reset = PushButton("恢复默认推荐", self.buttonGroup, FIF.HISTORY)
        self.btn_reset.setFixedHeight(34)
        self.btn_reset.clicked.connect(self._reset_to_defaults)
        self.buttonLayout.insertWidget(0, self.btn_reset)
        self.buttonLayout.insertStretch(1, 1)

        self.cancelButton.setText("取消")
        self.cancelButton.setFixedSize(96, 34)
        self.yesButton.setText("保存配置并同步")
        self.yesButton.setFixedSize(148, 34)
        self.yesButton.clicked.disconnect()
        self.yesButton.clicked.connect(self._save_and_accept)

        self.combo_fg_out.currentIndexChanged.connect(self._on_fg_out_changed)
        self._sync_values_to_ui()
        self.switch_preset_tab(self.initial_tab_index)

    def _on_pivot_key(self, key: str) -> None:
        if key in self._tab_keys:
            self.switch_preset_tab(self._tab_keys.index(key))

    def _on_stack_idx(self, idx: int) -> None:
        if 0 <= idx < len(self._tab_keys):
            key = self._tab_keys[idx]
            if self.pivot.currentRouteKey() != key:
                self.pivot.setCurrentItem(key)

    def switch_preset_tab(self, index: int) -> None:
        if not (0 <= index < self.stacked_widget.count()):
            return
        for i in range(self.stacked_widget.count()):
            w = self.stacked_widget.widget(i)
            pol = QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored
            w.setSizePolicy(pol, pol)
        if self.stacked_widget.currentIndex() != index:
            self.stacked_widget.setCurrentIndex(index)
        key = self._tab_keys[index]
        if self.pivot.currentRouteKey() != key:
            self.pivot.setCurrentItem(key)
        self.stacked_widget.updateGeometry()
        QTimer.singleShot(0, self._resync_pivot_indicator)

    # ------------------------------------------------------------ Tab A
    def _build_mode_a_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 2, 2, 2)
        lay.setSpacing(10)

        c1 = SimpleCardWidget(tab)
        c1.setBorderRadius(9)
        v1 = QVBoxLayout(c1)
        v1.setContentsMargins(16, 12, 16, 12)
        v1.setSpacing(8)
        v1.addWidget(StrongBodyLabel("dashdogy / MFG-Unlocker 核心设定", c1))

        g1 = QGridLayout()
        g1.setHorizontalSpacing(14)
        g1.setVerticalSpacing(6)
        g1.setColumnStretch(0, 1)
        g1.setColumnStretch(1, 1)

        self.combo_a_mult = _make_combo(c1)
        _add_combo_items(self.combo_a_mult, [
            ("2X 双倍帧率 (60Hz~144Hz)", 2),
            ("3X 三倍帧率 (165Hz~240Hz · 推荐)", 3),
            ("4X 四倍帧率 (240Hz+)", 4),
            ("5X 五倍帧率 (300Hz+)", 5),
            ("6X 六倍帧率 (360Hz+)", 6),
        ])
        self.combo_a_preset = _make_combo(c1)
        _add_combo_items(self.combo_a_preset, _DLSS_PRESET_ITEMS)
        self.combo_a_dlssg_preset = _make_combo(c1)
        _add_combo_items(self.combo_a_dlssg_preset, [
            ("Model C · FG Lite 极速多帧 (推荐)", "C"),
            ("Auto · 跟随游戏或驱动默认", "Auto"),
            ("Model B · 完整 UI 重构", "B"),
            ("Model A · 早期标准模型", "A"),
        ])
        self.combo_a_fg_engine = _make_combo(c1)
        _add_combo_items(self.combo_a_fg_engine, [
            ("DLSS-G · NVIDIA 原生多帧 (默认)", "dlssg"),
            ("XeSS / XeMFG · Intel 独立插帧", "xemfg"),
        ])
        self.combo_a_key = _make_combo(c1)
        _add_combo_items(self.combo_a_key, [
            ("Backspace · 退格键 (推荐)", "Backspace"),
            ("F11 · 功能键", "F11"),
            ("Insert · Insert 键", "Insert"),
            ("Home · Home 键", "Home"),
            ("End · End 键", "End"),
        ])
        self.combo_a_proxy = _make_combo(c1)
        _add_combo_items(self.combo_a_proxy, [
            ("Auto · 智能避让 (dxgi / version)", "auto"),
            ("dxgi.dll · 独立运行首选", "dxgi.dll"),
            ("version.dll · DLSS 5 共存推荐", "version.dll"),
            ("winmm.dll · 通用备用槽位", "winmm.dll"),
            ("dinput8.dll · 备用槽位", "dinput8.dll"),
        ])

        pairs = [
            ("强制插帧倍率", self.combo_a_mult, "DLSS 超分预设", self.combo_a_preset),
            ("DLSS-G 帧生成模型", self.combo_a_dlssg_preset, "帧生成内核", self.combo_a_fg_engine),
            ("游戏内菜单快捷键", self.combo_a_key, "代理 DLL 注入槽位", self.combo_a_proxy),
        ]
        for r, (l_lbl, l_cb, r_lbl, r_cb) in enumerate(pairs):
            g1.addWidget(CaptionLabel(l_lbl, c1), r * 2, 0)
            g1.addWidget(CaptionLabel(r_lbl, c1), r * 2, 1)
            g1.addWidget(l_cb, r * 2 + 1, 0)
            g1.addWidget(r_cb, r * 2 + 1, 1)

        v1.addLayout(g1)
        hint = CaptionLabel("单代理 DLL 挂载（默认优先 dxgi.dll；与 DLSS 5 共存时自动避让至 version.dll），不篡改原版文件。", c1)
        hint.setWordWrap(True)
        v1.addWidget(hint)
        lay.addWidget(c1)
        lay.addStretch(1)
        return tab

    # ------------------------------------------------------------ Tab B
    def _build_mode_b_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 2, 2, 2)
        lay.setSpacing(10)

        c1 = SimpleCardWidget(tab)
        c1.setBorderRadius(9)
        v1 = QVBoxLayout(c1)
        v1.setContentsMargins(16, 12, 16, 12)
        v1.setSpacing(8)
        v1.addWidget(StrongBodyLabel("OptiScaler 插帧与菜单设定", c1))

        g1 = QGridLayout()
        g1.setHorizontalSpacing(14)
        g1.setVerticalSpacing(6)
        g1.setColumnStretch(0, 1)
        g1.setColumnStretch(1, 1)

        self.combo_fg_out = _make_combo(c1)
        _add_combo_items(self.combo_fg_out, [
            ("Intel XeFG · 支持 2X~6X (推荐)", "xefg"),
            ("AMD FSR 3.1 FG · 固定 2X", "fsrfg"),
            ("Nukem9 DLSSG-to-FSR3 · 固定 2X", "nukems"),
        ])
        self.combo_mult = _make_combo(c1)
        _add_combo_items(self.combo_mult, [
            ("2X 双倍 (60Hz~144Hz)", 1),
            ("3X 三倍 (165Hz~240Hz · 默认)", 2),
            ("4X 四倍 (240Hz+)", 3),
            ("5X 五倍 (300Hz+)", 4),
            ("6X 六倍 (360Hz+)", 5),
        ])
        self.lbl_mult_hint = CaptionLabel("当前选用 Intel XeSS 2.0 官方插帧。", c1)
        self.lbl_mult_hint.setWordWrap(True)
        self.combo_fg_in = _make_combo(c1)
        _add_combo_items(self.combo_fg_in, [
            ("DLSSG via Streamline (推荐)", "dlssg"),
            ("Nukem's DLSSG (20/30系桥接)", "nukems"),
            ("Auto · 自动匹配渲染流", "auto"),
        ])
        self.combo_c_key = _make_combo(c1)
        _add_combo_items(self.combo_c_key, [
            ("Insert · 官方默认 (推荐)", "Insert"),
            ("Backspace · 适合紧凑配列", "Backspace"),
            ("Home · 经典备用", "Home"),
            ("F11 · 功能键", "F11"),
            ("End · End 键", "End"),
        ])
        self.combo_menu_scale = _make_combo(c1)
        _add_combo_items(self.combo_menu_scale, [
            ("1.0x (1080P 原始大小)", 1.0),
            ("1.5x (2K / 1440P 放大)", 1.5),
            ("2.0x (4K 超清大字 · 默认)", 2.0),
        ])
        self.combo_upscaler = _make_combo(c1)
        _add_combo_items(self.combo_upscaler, [
            ("Auto (自动继承游戏内设定)", "auto"),
            ("Intel XeSS 2.0 (AI 超分)", "xess"),
            ("NVIDIA DLSS (RTX 原生)", "dlss"),
            ("AMD FSR 3.1 (通用超分)", "fsr31"),
        ])

        g1.addWidget(CaptionLabel("插帧输出引擎", c1), 0, 0)
        g1.addWidget(CaptionLabel("插帧倍率", c1), 0, 1)
        g1.addWidget(self.combo_fg_out, 1, 0)
        g1.addWidget(self.combo_mult, 1, 1)
        g1.addWidget(self.lbl_mult_hint, 2, 0, 1, 2)
        g1.addWidget(CaptionLabel("插帧输入通道", c1), 3, 0)
        g1.addWidget(CaptionLabel("游戏内菜单快捷键", c1), 3, 1)
        g1.addWidget(self.combo_fg_in, 4, 0)
        g1.addWidget(self.combo_c_key, 4, 1)
        g1.addWidget(CaptionLabel("游戏内菜单缩放", c1), 5, 0)
        g1.addWidget(CaptionLabel("DirectX 12 超分", c1), 5, 1)
        g1.addWidget(self.combo_menu_scale, 6, 0)
        g1.addWidget(self.combo_upscaler, 6, 1)

        v1.addLayout(g1)
        lay.addWidget(c1)

        c2 = SimpleCardWidget(tab)
        c2.setBorderRadius(9)
        v2 = QVBoxLayout(c2)
        v2.setContentsMargins(16, 12, 16, 12)
        v2.setSpacing(8)
        v2.addWidget(StrongBodyLabel("超分预设与画质增强", c2))

        g2 = QGridLayout()
        g2.setHorizontalSpacing(14)
        g2.setVerticalSpacing(6)
        g2.setColumnStretch(0, 1)
        g2.setColumnStretch(1, 1)
        self.combo_c_preset = _make_combo(c2)
        _add_combo_items(self.combo_c_preset, _DLSS_PRESET_ITEMS)
        self.chk_c_unlock_mfg = CheckBox("启用 MFG-Unlocker 多帧解锁 (3X/4X)", c2)
        g2.addWidget(CaptionLabel("DLSS 超分预设", c2), 0, 0)
        g2.addWidget(CaptionLabel("多帧解锁扩展", c2), 0, 1)
        g2.addWidget(self.combo_c_preset, 1, 0)
        g2.addWidget(self.chk_c_unlock_mfg, 1, 1, Qt.AlignmentFlag.AlignVCenter)
        v2.addLayout(g2)

        sharp_top = QHBoxLayout()
        sharp_top.setSpacing(8)
        self.chk_rcas = CheckBox("启用 AMD RCAS 对比度自适应锐化", c2)
        sharp_top.addWidget(self.chk_rcas, 1)
        self.lbl_sharp_val = QLabel("0.00", c2)
        self.lbl_sharp_val.setFixedHeight(20)
        self.lbl_sharp_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sharp_top.addWidget(self.lbl_sharp_val)
        v2.addLayout(sharp_top)

        s_row = QHBoxLayout()
        s_row.setSpacing(10)
        s_row.addWidget(CaptionLabel("平滑 0.0", c2))
        self.slider_sharp = Slider(Qt.Orientation.Horizontal, c2)
        self.slider_sharp.setRange(0, 100)
        self.slider_sharp.setSingleStep(5)
        self.slider_sharp.valueChanged.connect(lambda val: self.lbl_sharp_val.setText(f"{val / 100.0:.2f}"))
        s_row.addWidget(self.slider_sharp, 1)
        s_row.addWidget(CaptionLabel("锐利 1.0", c2))
        v2.addLayout(s_row)

        lay.addWidget(c2)
        lay.addStretch(1)
        return tab

    # ------------------------------------------------------------ Tab C
    def _build_dlssg_sm86_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 2, 2, 2)
        lay.setSpacing(10)

        c1 = SimpleCardWidget(tab)
        c1.setBorderRadius(9)
        v1 = QVBoxLayout(c1)
        v1.setContentsMargins(16, 12, 16, 12)
        v1.setSpacing(8)
        v1.addWidget(StrongBodyLabel("dlssg_for_sm86 原生插帧核心设定 (RTX 20/30 首选)", c1))

        g1 = QGridLayout()
        g1.setHorizontalSpacing(14)
        g1.setVerticalSpacing(6)
        g1.setColumnStretch(0, 1)
        g1.setColumnStretch(1, 1)

        self.combo_sm86_mult = _make_combo(c1)
        _add_combo_items(self.combo_sm86_mult, [
            ("4X 四倍 (生成 3 帧 · 240Hz+)", 3),
            ("3X 三倍 (生成 2 帧 · 165~240Hz)", 2),
            ("2X 双倍 (生成 1 帧 · 60~144Hz)", 1),
            ("6X 六倍 (生成 5 帧 · sl.dlss_g ≥ 2.11.1)", 5),
        ])
        self.combo_sm86_opt = _make_combo(c1)
        _add_combo_items(self.combo_sm86_opt, [
            ("2 · 轻量硬件加速 (推荐)", 2),
            ("1 · 严格精确保真", 1),
            ("3 · 激进超频加速", 3),
            ("0 · 关闭额外加速", 0),
        ])
        self.combo_sm86_preset = _make_combo(c1)
        _add_combo_items(self.combo_sm86_preset, [
            ("Model C · FG Lite 轻量插帧 (推荐)", "C"),
            ("Model B · UI 重组模式", "B"),
            ("Model A · 原生标准", "A"),
        ])
        self.combo_sm86_engine = _make_combo(c1)
        _add_combo_items(self.combo_sm86_engine, [
            ("DLSS · NVIDIA 原生内核 (推荐)", "DLSS"),
            ("Auto · 智能调度", "Auto"),
            ("XeSS · Intel XeSSFG 内核", "XeSS"),
        ])
        for r, (l_lbl, l_cb, r_lbl, r_cb) in enumerate((
            ("插帧目标上限", self.combo_sm86_mult, "硬件流水线优化", self.combo_sm86_opt),
            ("DLSS-G 模型预设", self.combo_sm86_preset, "插帧调度内核", self.combo_sm86_engine),
        )):
            g1.addWidget(CaptionLabel(l_lbl, c1), r * 2, 0)
            g1.addWidget(CaptionLabel(r_lbl, c1), r * 2, 1)
            g1.addWidget(l_cb, r * 2 + 1, 0)
            g1.addWidget(r_cb, r * 2 + 1, 1)
        v1.addLayout(g1)
        lay.addWidget(c1)

        c2 = SimpleCardWidget(tab)
        c2.setBorderRadius(9)
        v2 = QVBoxLayout(c2)
        v2.setContentsMargins(16, 12, 16, 12)
        v2.setSpacing(8)
        v2.addWidget(StrongBodyLabel("DLSS 5 共存隔离与运行时配置", c2))

        g2 = QGridLayout()
        g2.setHorizontalSpacing(14)
        g2.setVerticalSpacing(6)
        g2.setColumnStretch(0, 1)
        g2.setColumnStretch(1, 1)

        self.combo_sm86_sr = _make_combo(c2)
        _add_combo_items(self.combo_sm86_sr, [
            ("Off · 让位 DLSS 5 神经重构 (推荐)", "Off"),
            ("M-INT8 · 预设 M INT8", "M-INT8"),
            ("L-INT8 · 预设 L INT8", "L-INT8"),
            ("M-FP16 · 预设 M FP16", "M-FP16"),
            ("L-FP16 · 预设 L FP16", "L-FP16"),
        ])
        self.combo_sm86_proxy = _make_combo(c2)
        _add_combo_items(self.combo_sm86_proxy, [
            ("version.dll · 避让 DLSS 5 (推荐)", "version.dll"),
            ("winmm.dll · 广泛兼容", "winmm.dll"),
            ("dbghelp.dll · 备选槽位", "dbghelp.dll"),
            ("dinput8.dll · 备选槽位", "dinput8.dll"),
        ])
        self.combo_sm86_log = _make_combo(c2)
        _add_combo_items(self.combo_sm86_log, [
            ("2 · 状态与警告 (默认推荐)", 2),
            ("1 · 完整诊断日志", 1),
            ("0 · 完全静默", 0),
        ])
        note = CaptionLabel("双通道隔离：DLSS 5 独占 dxgi.dll，dlssg_for_sm86 运行于 version.dll。", c2)
        note.setWordWrap(True)

        g2.addWidget(CaptionLabel("超分辨率托管", c2), 0, 0)
        g2.addWidget(CaptionLabel("代理 DLL 槽位", c2), 0, 1)
        g2.addWidget(self.combo_sm86_sr, 1, 0)
        g2.addWidget(self.combo_sm86_proxy, 1, 1)
        g2.addWidget(CaptionLabel("运行日志级别", c2), 2, 0)
        g2.addWidget(CaptionLabel("共存说明", c2), 2, 1)
        g2.addWidget(self.combo_sm86_log, 3, 0)
        g2.addWidget(note, 3, 1, Qt.AlignmentFlag.AlignVCenter)
        v2.addLayout(g2)
        lay.addWidget(c2)
        lay.addStretch(1)
        return tab

    # ------------------------------------------------------------ Tab D
    def _build_mode_d_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 2, 2, 2)
        lay.setSpacing(10)

        card = SimpleCardWidget(tab)
        card.setBorderRadius(9)
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)
        c_lay.addWidget(StrongBodyLabel("模式 D · MFGAdaUnlock-RenoDX（ReShade / RHI 插件）", card))
        intro = CaptionLabel(
            "使用 renodx-mfgunlock.addon64 解锁 RTX 40 系 3x~6x 多帧生成，与 DLSS 5 共用 ReShade 底座；进游戏按 Home → Add-ons → MFG Unlock。",
            card,
        )
        intro.setWordWrap(True)
        c_lay.addWidget(intro)

        g_d = QGridLayout()
        g_d.setHorizontalSpacing(14)
        g_d.setVerticalSpacing(6)
        g_d.setColumnStretch(0, 1)
        g_d.setColumnStretch(1, 1)
        g_d.addWidget(CaptionLabel("强制插帧倍率", card), 0, 0)
        self.combo_d_mult = _make_combo(card)
        self.combo_d_mult.addItem("Auto · 跟随游戏或驱动默认", userData=0)
        for n in (2, 3, 4, 5, 6):
            self.combo_d_mult.addItem(f"{n}X {'(推荐)' if n == 3 else ''}".strip(), userData=n)
        g_d.addWidget(self.combo_d_mult, 1, 0)
        c_lay.addLayout(g_d)

        chk_row = QHBoxLayout()
        chk_row.setSpacing(18)
        self.chk_d_dynamic = CheckBox("Dynamic MFG（动态倍率，跟随目标帧率）", card)
        chk_row.addWidget(self.chk_d_dynamic)
        self.chk_d_hdr = CheckBox("HDR / UI 重组兼容（RenoDX HDR 场景）", card)
        self.chk_d_hdr.setChecked(True)
        chk_row.addWidget(self.chk_d_hdr)
        chk_row.addStretch(1)
        c_lay.addLayout(chk_row)

        lay.addWidget(card)
        lay.addStretch(1)
        return tab

    # ---------------------------------------------------------- data sync
    def _set_combo(self, combo: ComboBox, val, fallback: int = 0) -> None:
        idx = combo.findData(val)
        combo.setCurrentIndex(idx if idx >= 0 else fallback)

    def _sync_values_to_ui(self) -> None:
        # Mode A
        self._set_combo(self.combo_a_mult, int(self.preset_a.get("multiplier", 3)))
        gpu_name = getattr(self, "detected_gpu_name", None) or get_system_gpu_name()
        adaptive = get_adaptive_default_dlss_preset(gpu_name)
        a_preset = self.preset_a.get("dlss_preset") if self.preset_a.get("user_customized_dlss_preset") else adaptive
        if not a_preset or str(a_preset).strip() in ("0", "", "none", "None"):
            a_preset = adaptive
        idx_ap = self.combo_a_preset.findData(a_preset)
        if idx_ap < 0:
            idx_ap = max(0, self.combo_a_preset.findData(adaptive))
        self.combo_a_preset.setCurrentIndex(idx_ap)
        self._set_combo(self.combo_a_dlssg_preset, str(self.preset_a.get("dlssg_preset", "C")).strip(),
                        max(0, self.combo_a_dlssg_preset.findData("C")))
        self._set_combo(self.combo_a_fg_engine, "xemfg" if self.preset_a.get("xemfg_standalone") else "dlssg")
        a_key = str(self.preset_a.get("menu_key", "Backspace")).strip() or "Backspace"
        if self.combo_a_key.findData(a_key) < 0:
            self.combo_a_key.addItem(f"{a_key} (自定义)", a_key)
        self._set_combo(self.combo_a_key, a_key)
        self._set_combo(self.combo_a_proxy, str(self.preset_a.get("proxy_dll", "auto")).lower())

        # Mode D
        self._set_combo(self.combo_d_mult, int(self.preset_d.get("force_multiplier", 3)))
        self.chk_d_dynamic.setChecked(bool(self.preset_d.get("dynamic_mfg", 0)))
        self.chk_d_hdr.setChecked(bool(self.preset_d.get("hdr_ui_recomposition", 1)))

        # Mode B (OptiScaler; reads self.preset_b / self.preset_c compat)
        src_b = self.preset_b
        self._set_combo(self.combo_fg_out, src_b.get("fg_output", "xefg"))
        self._set_combo(self.combo_mult, int(src_b.get("interpolation_count", 2)))
        self._set_combo(self.combo_fg_in, src_b.get("fg_input", "dlssg"))
        self._set_combo(self.combo_upscaler, src_b.get("dx12_upscaler", "auto"))
        c_preset = str(src_b.get("dlss_preset", "K"))
        if c_preset.strip() in ("0", "", "none", "None"):
            c_preset = "K"
        self._set_combo(self.combo_c_preset, c_preset, max(0, self.combo_c_preset.findData("K")))
        c_key = str(src_b.get("menu_key", "Insert")).strip() or "Insert"
        if self.combo_c_key.findData(c_key) < 0:
            self.combo_c_key.addItem(f"{c_key} (自定义)", c_key)
        self._set_combo(self.combo_c_key, c_key)
        try:
            scale_val = max(1.0, min(2.0, float(src_b.get("menu_scale", 2.0))))
        except (TypeError, ValueError):
            scale_val = 2.0
        self._set_combo(self.combo_menu_scale, scale_val, self.combo_menu_scale.count() - 1)
        self.chk_rcas.setChecked(bool(src_b.get("rcas_enabled", False)))
        self.chk_c_unlock_mfg.setChecked(bool(src_b.get("unlock_mfg", False)))
        val = int(round(float(src_b.get("rcas_sharpness", 0.0)) * 100))
        self.slider_sharp.setValue(val)
        self.lbl_sharp_val.setText(f"{val / 100.0:.2f}")
        self._on_fg_out_changed()

        # Mode C (dlssg_for_sm86)
        self._set_combo(self.combo_sm86_mult, int(self.preset_sm86.get("max_generated_frames", 1)))
        self._set_combo(self.combo_sm86_opt, int(self.preset_sm86.get("optimized", 2)))
        self._set_combo(self.combo_sm86_preset, str(self.preset_sm86.get("dlssg_preset", "C")))
        self._set_combo(self.combo_sm86_engine, str(self.preset_sm86.get("engine", "DLSS")))
        self._set_combo(self.combo_sm86_sr, str(self.preset_sm86.get("super_resolution_mode", "Off")))
        self._set_combo(self.combo_sm86_proxy, str(self.preset_sm86.get("proxy_dll", "version.dll")))
        self._set_combo(self.combo_sm86_log, int(self.preset_sm86.get("logging_level", 2)))

    def _on_fg_out_changed(self) -> None:
        cur_out = self.combo_fg_out.currentData()
        xefg_max = None
        if self.game and getattr(self.game, "target_dir", None):
            try:
                xefg_max = IniConfigManager.detect_xefg_max_interpolations(self.game.target_dir)
            except Exception:
                xefg_max = None
        if cur_out == "xefg":
            self.combo_mult.setEnabled(True)
            if xefg_max is not None and xefg_max <= 1:
                self.lbl_mult_hint.setText("实机检测到本机 XeFG 上限为 2X；需要 3X/4X 请用模式 A 或模式 D。")
            elif xefg_max is not None and xefg_max >= 2:
                self.lbl_mult_hint.setText(f"实机检测到本机 XeFG 最高支持 {xefg_max + 1}X 插帧，保存时自动写入合法值。")
            else:
                self.lbl_mult_hint.setText("XeFG 支持 2X / 3X / 4X+，保存时按实机能力自动写入 InterpolationCount。")
        else:
            self.combo_mult.setCurrentIndex(0)
            self.combo_mult.setEnabled(False)
            self.lbl_mult_hint.setText("FSR 3.1 / Nukem9 通道固定为 2X 双倍插帧 (已锁定为 2X)。")

    def _reset_to_defaults(self) -> None:
        self.preset_a = dict(DEFAULT_MODE_A_PRESET)
        self.preset_b = dict(DEFAULT_OPTISCALER_PRESET)
        self.preset_c = dict(DEFAULT_DLSSG_SM86_PRESET)
        self.preset_sm86 = self.preset_c
        self._sync_values_to_ui()

    def _warn_xess_dlss5_conflict(self) -> None:
        if not self.preset_a.get("xemfg_standalone"):
            return
        game = getattr(self, "game", None)
        target = getattr(game, "target_dir", None) if game else None
        if not target:
            return
        try:
            from core.state_cleaner import is_dlss5_present
            if not is_dlss5_present(Path(target)):
                return
        except Exception:
            return
        ModernDialog.warning(
            self,
            "XeSS 与 DLSS 5 不能同时注入",
            "当前游戏目录里仍有 DLSS 5 神经重构，XeSS / XeMFG 与 DLSS 5 互斥。请先卸载其中一方。",
            self.is_dark_mode,
        )

    def _save_and_accept(self) -> None:
        self.preset_a["multiplier"] = self.combo_a_mult.currentData()
        self.preset_a["dlss_preset"] = self.combo_a_preset.currentData()
        self.preset_a["user_customized_dlss_preset"] = True
        self.preset_a["dlssg_preset"] = self.combo_a_dlssg_preset.currentData()
        want_xemfg = self.combo_a_fg_engine.currentData() == "xemfg"
        if want_xemfg and self.game and getattr(self.game, "target_dir", None):
            try:
                from apps.app2_mfg.core.state_cleaner import is_dlss5_present
                if is_dlss5_present(Path(self.game.target_dir)):
                    ModernDialog.warning(
                        self,
                        "XeSS 与 DLSS 5 不能同时注入",
                        "检测到当前游戏目录已部署 DLSS 5 神经重构。\n\n"
                        "模式 A 的 XeSS / XeMFG 会直接接管 DXGI 交换链，与 DLSS 5 底座互斥且同时启用会直接闪退。\n"
                        "已为您自动切换回 DLSS-G；若需使用 XeMFG，请先卸载 DLSS 5 或改用模式 B（OptiScaler）。",
                        self.is_dark_mode,
                    )
                    self._set_combo(self.combo_a_fg_engine, "dlssg")
                    want_xemfg = False
            except Exception:
                pass
        if want_xemfg:
            try:
                is_amd = is_amd_gpu(getattr(self, "detected_gpu_name", None) or get_system_gpu_name())
            except Exception:
                is_amd = False
            if not is_amd:
                keep = ModernDialog.confirm(
                    self,
                    "XeSS / XeMFG 独立插帧提示",
                    "XeMFG 独立插帧（Intel XeSS Frame Generation）在 NVIDIA 显卡上属于实验性功能：\n\n"
                    "• 必须在游戏设置中开启【DLSS 帧生成】提供输入（未开启会因无输入直接闪退）；\n"
                    "• 必须关闭游戏自带的【XeSS 帧生成 / FSR 帧生成】（同时开启会争夺交换链导致闪退）；\n"
                    "• 工具箱会自动部署 RTXMFG-XeSS 运行库到游戏目录。\n\n"
                    "确定继续使用 XeSS / XeMFG 内核吗？",
                    self.is_dark_mode,
                    ok_text="仍要使用",
                    cancel_text="改用 DLSS-G",
                )
                if not keep:
                    self._set_combo(self.combo_a_fg_engine, "dlssg")
                    want_xemfg = False
        self.preset_a["xemfg_standalone"] = want_xemfg
        self.preset_a["menu_key"] = self.combo_a_key.currentData()
        self.preset_a["proxy_dll"] = self.combo_a_proxy.currentData()
        save_mode_a_preset(self.preset_a)

        self.preset_b["fg_output"] = self.combo_fg_out.currentData()
        self.preset_b["interpolation_count"] = self.combo_mult.currentData()
        self.preset_b["fg_input"] = self.combo_fg_in.currentData()
        self.preset_b["dx12_upscaler"] = self.combo_upscaler.currentData()
        self.preset_b["user_customized_upscaler"] = self.combo_upscaler.currentData() != "auto"
        self.preset_b["dlss_preset"] = self.combo_c_preset.currentData()
        self.preset_b["user_customized_dlss_preset"] = True
        self.preset_b["menu_key"] = self.combo_c_key.currentData()
        self.preset_b["menu_scale"] = float(self.combo_menu_scale.currentData())
        self.preset_b["rcas_enabled"] = self.chk_rcas.isChecked()
        self.preset_b["rcas_sharpness"] = round(self.slider_sharp.value() / 100.0, 2)
        self.preset_b["unlock_mfg"] = self.chk_c_unlock_mfg.isChecked()
        save_optiscaler_preset(self.preset_b)

        self.preset_d["force_multiplier"] = int(self.combo_d_mult.currentData() or 0)
        self.preset_d["dynamic_mfg"] = 1 if self.chk_d_dynamic.isChecked() else 0
        self.preset_d["hdr_ui_recomposition"] = 1 if self.chk_d_hdr.isChecked() else 0
        save_reshade_preset(self.preset_d)

        self.preset_c["max_generated_frames"] = self.combo_sm86_mult.currentData()
        self.preset_c["optimized"] = self.combo_sm86_opt.currentData()
        self.preset_c["dlssg_preset"] = self.combo_sm86_preset.currentData()
        self.preset_c["engine"] = self.combo_sm86_engine.currentData()
        self.preset_c["super_resolution_mode"] = self.combo_sm86_sr.currentData()
        self.preset_c["proxy_dll"] = self.combo_sm86_proxy.currentData()
        self.preset_c["logging_level"] = self.combo_sm86_log.currentData()
        save_dlssg_sm86_preset(self.preset_c)

        if self.game and self.game.target_dir:
            td = Path(self.game.target_dir)
            active_b = ""
            mf_p = td / ".mfg_patch_manifest.json"
            if mf_p.is_file():
                try:
                    active_b = str(json.loads(mf_p.read_text(encoding="utf-8")).get("active_backend", "")).lower()
                except Exception:
                    active_b = ""
            if not active_b and getattr(self.game, "patched_backend", None):
                active_b = str(self.game.patched_backend).lower()

            if active_b in ("mavismmg", "reshade_addon") or (not active_b and (td / "renodx-mfgunlock.addon64").exists()):
                IniConfigManager.sync_legacy_reshade_forward(td, self.preset_d)
            elif active_b in ("optiscaler", "optiscaler_fsr") or (not active_b and ((td / "OptiScaler.ini").exists() or (td / "OptiScaler.dll").exists())):
                IniConfigManager.sync_mode_b_forward(td, self.preset_b, exe_name=self.game.exe_name)
            elif active_b in ("dlssg_sm86", "sm86") or (not active_b and ((td / "dlssg_sm86.ini").exists() or (td / "dlssg_sm86").exists())):
                IniConfigManager.sync_dlssg_sm86_forward(td, self.preset_c, exe_name=self.game.exe_name)
                self._swap_dlssg_sm86_proxy(str(td), self.combo_sm86_proxy.currentData())
            elif active_b in ("dashdogy", "standalone") or (not active_b and ((td / "RTXMFG-Universal.json").exists() or (td / "RTXMFG-UI.ini").exists())):
                if self.preset_a.get("xemfg_standalone"):
                    try:
                        from apps.app2_mfg.core.patcher import ensure_mode_a_xess_runtimes
                        ensure_mode_a_xess_runtimes(str(td))
                    except Exception:
                        pass
                IniConfigManager.sync_mode_a_forward(td, self.preset_a)
                self._swap_mode_a_proxy(str(td), self.combo_a_proxy.currentData())

        self.accept()

    def _swap_mode_a_proxy(self, target_dir: str, new_proxy: str) -> None:
        if not target_dir or not os.path.exists(target_dir):
            return
        td = Path(target_dir)
        manifest_p = td / ".mfg_patch_manifest.json"
        is_mode_a = False
        if manifest_p.exists():
            try:
                b_str = json.loads(manifest_p.read_text(encoding="utf-8")).get("active_backend", "").lower()
                is_mode_a = ("standalone" in b_str or "dashdogy" in b_str)
            except Exception:
                pass
        if not is_mode_a:
            return
        try:
            from apps.app2_mfg.core.state_cleaner import is_dlss5_present, is_dashdogy_dll_file
            from apps.app2_mfg.core.updater import ComponentUpdater
            from apps.app2_mfg.core.models import BackendType
        except ImportError:
            from core.state_cleaner import is_dlss5_present, is_dashdogy_dll_file
            from core.updater import ComponentUpdater
            from core.models import BackendType

        has_dlss5 = is_dlss5_present(td)
        valid_proxies = ["dxgi.dll", "version.dll", "winmm.dll", "dbghelp.dll", "dinput8.dll"]
        existing_proxies = [
            p for p in valid_proxies
            if (td / p).exists() and is_dashdogy_dll_file(str(td / p)) and not (p == "dxgi.dll" and has_dlss5)
        ]

        raw = (new_proxy or "auto").strip().lower()
        if raw == "auto":
            if existing_proxies:
                target_name = existing_proxies[0]
            elif has_dlss5:
                resolved = ""
                try:
                    try:
                        from apps.app2_mfg.core.coexistence import pick_fg_proxy_slot
                    except ImportError:
                        from core.coexistence import pick_fg_proxy_slot
                    exe_p = getattr(self.game, "exe_path", None) if getattr(self, "game", None) else None
                    cand_slot = pick_fg_proxy_slot(str(td), exe_p, backend="dashdogy")
                    if cand_slot and cand_slot.lower() in valid_proxies and cand_slot.lower() != "dxgi.dll":
                        resolved = cand_slot.lower()
                except Exception:
                    resolved = ""
                target_name = resolved or "version.dll"
            else:
                target_name = "dxgi.dll"
        elif has_dlss5 and raw == "dxgi.dll":
            if existing_proxies:
                target_name = existing_proxies[0]
            else:
                resolved = ""
                try:
                    try:
                        from apps.app2_mfg.core.coexistence import pick_fg_proxy_slot
                    except ImportError:
                        from core.coexistence import pick_fg_proxy_slot
                    exe_p = getattr(self.game, "exe_path", None) if getattr(self, "game", None) else None
                    cand_slot = pick_fg_proxy_slot(str(td), exe_p, backend="dashdogy")
                    if cand_slot and cand_slot.lower() in valid_proxies and cand_slot.lower() != "dxgi.dll":
                        resolved = cand_slot.lower()
                except Exception:
                    resolved = ""
                target_name = resolved or "version.dll"
        elif raw in valid_proxies:
            target_name = raw
        else:
            target_name = existing_proxies[0] if existing_proxies else ("version.dll" if has_dlss5 else "dxgi.dll")

        target_path = td / target_name
        already_installed = target_path.exists() and is_dashdogy_dll_file(str(target_path))

        if not already_installed:
            source_dll = ComponentUpdater().get_latest_cached_file(BackendType.STANDALONE)
            if not source_dll or not os.path.exists(source_dll):
                emb = ROOT_DIR / "apps" / "app2_mfg" / "embedded_components" / "dashdogy" / "v1.7.2" / "MFGUnlocker.dll"
                if emb.exists():
                    source_dll = str(emb)
            if (not source_dll or not os.path.exists(source_dll)) and existing_proxies:
                source_dll = str(td / existing_proxies[0])
            if not source_dll or not os.path.exists(source_dll):
                return

            try:
                if os.path.abspath(source_dll) != os.path.abspath(str(target_path)):
                    shutil.copy2(source_dll, target_path)
            except Exception:
                return
            if not target_path.exists():
                return

        for p in valid_proxies:
            if p == target_name or (p == "dxgi.dll" and has_dlss5):
                continue
            cand = td / p
            if cand.exists() and is_dashdogy_dll_file(str(cand)):
                try:
                    cand.unlink()
                except Exception:
                    pass

        if manifest_p.exists():
            try:
                mdata = json.loads(manifest_p.read_text(encoding="utf-8"))
                created = [x for x in mdata.get("created_files", []) if x.lower() not in valid_proxies]
                if target_name not in created:
                    created.insert(0, target_name)
                mdata["created_files"] = created
                manifest_p.write_text(json.dumps(mdata, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass

        coex_p = td / ".mfg_coex_backup.json"
        if coex_p.exists():
            try:
                cdata = json.loads(coex_p.read_text(encoding="utf-8"))
                if isinstance(cdata, dict):
                    cdata["current_proxy"] = target_name
                    coex_p.write_text(json.dumps(cdata, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass

    def _swap_dlssg_sm86_proxy(self, target_dir: str, new_proxy: str) -> None:
        if not target_dir or not os.path.exists(target_dir):
            return
        td = Path(target_dir)
        if not (td / "dlssg_sm86.ini").exists() and not (td / "dlssg_sm86").exists():
            return
        try:
            from apps.app2_mfg.core.state_cleaner import (
                is_dlss5_present,
                is_reshade_dll_file,
                is_dlssg_sm86_dll_file,
                is_injected_proxy_dll,
            )
            from apps.app2_mfg.core.updater import ComponentUpdater
            from apps.app2_mfg.core.models import BackendType
        except ImportError:
            from core.state_cleaner import (
                is_dlss5_present,
                is_reshade_dll_file,
                is_dlssg_sm86_dll_file,
                is_injected_proxy_dll,
            )
            from core.updater import ComponentUpdater
            from core.models import BackendType

        has_dlss5 = is_dlss5_present(td)
        valid_proxies = ["version.dll", "winmm.dll", "dbghelp.dll", "dinput8.dll", "d3d12.dll", "dxgi.dll"]
        target_name = (new_proxy or "version.dll").strip().lower()
        if target_name not in valid_proxies or (has_dlss5 and target_name == "dxgi.dll"):
            target_name = "version.dll"

        source_dir = ComponentUpdater().get_latest_cached_dir(BackendType.DLSSG_SM86)
        if not source_dir or not os.path.exists(source_dir):
            for _v in ("v0.4.2", "v0.4.0"):
                emb = ROOT_DIR / "apps" / "app2_mfg" / "embedded_components" / "dlssg_sm86" / _v
                if emb.exists():
                    source_dir = str(emb)
                    break
        if not source_dir or not os.path.exists(source_dir):
            return

        src_p = os.path.join(source_dir, target_name)
        if not os.path.exists(src_p):
            alt_p = os.path.join(source_dir, "alternatives", target_name)
            if os.path.exists(alt_p):
                src_p = alt_p
            else:
                src_p = os.path.join(source_dir, "version.dll")
                target_name = "version.dll"
        if not src_p or not os.path.exists(src_p):
            return

        dest_p = td / target_name
        if not (dest_p.exists() and is_dlssg_sm86_dll_file(str(dest_p))):
            try:
                shutil.copy2(src_p, str(dest_p))
            except Exception:
                return
            if not dest_p.exists():
                return

        for p in valid_proxies:
            if p == target_name:
                continue
            cand = td / p
            if cand.exists():
                if p == "dxgi.dll" and has_dlss5 and is_reshade_dll_file(str(cand)):
                    continue
                if is_injected_proxy_dll(str(cand)) or (p != "dxgi.dll" and is_reshade_dll_file(str(cand))):
                    try:
                        cand.unlink(missing_ok=True)
                    except Exception:
                        pass

        manifest_p = td / ".mfg_patch_manifest.json"
        if manifest_p.exists():
            try:
                mdata = json.loads(manifest_p.read_text(encoding="utf-8"))
                mdata["created_files"] = [x for x in mdata.get("created_files", []) if x.lower() not in valid_proxies] + [target_name]
                manifest_p.write_text(json.dumps(mdata, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
