# -*- coding: utf-8 -*-
"""
App 5 Fluent Page: JXR HDR 转换器 (jxr_page) —— 内嵌原生 Fluent 批量转换工作台。

不再启动外部 JxrConverter.exe，也不硬嵌旧窗口：直接由本页面驱动无头后端 (apps/app5_jxr/engine.py，
ctypes 调用原生 JxrNative.dll：libultrahdr 1.5.1 + libjpeg-turbo 3.2.0)，由后台线程池按并发数静默转换，
实时回传每张图的状态 / 色彩空间 / HDR 峰值 / 错误详情，支持随时「停止」。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QAbstractItemView,
    QSizePolicy, QStackedWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    LineEdit,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    SegmentedWidget,
    SimpleCardWidget,
    Slider,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TableWidget,
    ToolTipFilter,
    ToolTipPosition,
)

from dm_ui_core import DMModulePage, DMStandaloneWindow, DM_THEME_SIGNAL
from common.config_manager import get_global_theme, get_app_config_dir
from apps.app5_jxr import engine

JXR_DIR = Path(__file__).resolve().parent
JXR_EXE = JXR_DIR / "JxrConverter.exe"          # legacy standalone exe (kept, no longer launched by this page)
JXR_SETTINGS = JXR_DIR / "settings.json"        # legacy file, still receives the synced Theme value
JXR_ICON_PNG = ROOT_DIR / "common" / "assets" / "jxr_icon.png"
JXR_ICON_ICO = JXR_DIR / "app.ico"

PEAK_PRESETS = [0.0, 1000.0, 1500.0, 2000.0, 4000.0, 10000.0]
PEAK_LABELS = [
    "自动 (读取JXR元数据，无则按1000)",
    "1000 nit", "1500 nit", "2000 nit", "4000 nit", "10000 nit",
    "自定义数值…",
]
STATUS_TEXT = {"pending": "待处理", "processing": "处理中", "ok": "成功", "failed": "失败", "cancelled": "已取消"}


def sync_jxr_theme_setting(effective_theme: Optional[str] = None) -> str:
    """Sync DM-Toolbox effective theme ('dark'/'light') into apps/app5_jxr/settings.json."""
    theme = (effective_theme or get_global_theme()).lower()
    theme = "dark" if theme == "dark" else "light"
    try:
        data = json.loads(JXR_SETTINGS.read_text(encoding="utf-8")) if JXR_SETTINGS.exists() else {}
        data["Theme"] = theme
        JXR_SETTINGS.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return theme


def read_jxr_settings() -> dict:
    try:
        if JXR_SETTINGS.exists():
            return json.loads(JXR_SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _config_file() -> Path:
    return Path(get_app_config_dir("app5_jxr")) / "settings.json"


def load_workbench_settings() -> Dict[str, Any]:
    """Persisted workbench settings: %APPDATA%/ToolboxMaster/config/app5_jxr/settings.json."""
    defaults: Dict[str, Any] = {
        "OutputDirectory": "",
        "OutputFormat": 0,
        "ToneMapMode": 0,
        "Quality": 95,
        "PeakNits": 0.0,
        "PreserveMetadata": True,
        "MultiChannelGainmap": False,
        "SdrToHdr": False,
        "SdrStretchStrength": 0,
        "Concurrency": 1,
        # Advanced parameters
        "EncodePreset": 0,
        "GainmapScale": 4,
        "GainmapQuality": 95,
        "GainmapGamma": 1.0,
        "MaxContentBoost": 0.0,
        "TargetDisplayPeak": 0.0,
        "ExposureEv": 0.0,
        "Saturation": 1.0,
        "SdrWhiteNits": 80.0,
        "MaxDimension": 0,
        "SdrKnee": 0.45,
        "SdrGamma": 2.20,
        "SdrBlur": 2,
    }
    legacy = read_jxr_settings()
    for k in defaults:
        if k in legacy and k != "OutputDirectory":
            defaults[k] = legacy[k]
    defaults["OutputDirectory"] = legacy.get("OutputDirectory", "") or ""
    try:
        cfg = _config_file()
        if cfg.exists():
            defaults.update(json.loads(cfg.read_text(encoding="utf-8")))
    except Exception:
        pass
    if not defaults["OutputDirectory"] or "\ufffd" in defaults["OutputDirectory"]:
        defaults["OutputDirectory"] = str(JXR_DIR / "输出")
    return defaults


def save_workbench_settings(data: Dict[str, Any]) -> None:
    try:
        cfg = _config_file()
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _attach_tip(tip: str, *widgets) -> None:
    """Attach a Fluent hover tooltip with readable duration to one or more widgets."""
    for w in widgets:
        if w is not None:
            w.setToolTip(tip)
            w.setToolTipDuration(12000)
            w.installEventFilter(ToolTipFilter(w, showDelay=250, position=ToolTipPosition.TOP))


def _size_text(n: int) -> str:
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.1f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


class _BatchSignals(QObject):
    started = Signal(int)
    finished = Signal(int, object)
    done = Signal(object)


class _DropTable(TableWidget):
    """TableWidget forwarding external file / folder drops to a callback."""

    def __init__(self, on_paths, parent=None):
        super().__init__(parent)
        self._on_paths = on_paths
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile()]
        if paths:
            self._on_paths(paths)
            event.acceptProposedAction()


class _EmptyDropHint(SimpleCardWidget):
    def __init__(self, on_paths, parent=None):
        super().__init__(parent)
        self._on_paths = on_paths
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(6)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t = SubtitleLabel("拖拽 .jxr 截图 / 图片文件或文件夹到此处", self)
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(t)
        d = CaptionLabel("支持 JXR / WDP / HDP / PNG / JPG / BMP / TIFF / WEBP / HEIC，文件夹将递归扫描；也可使用上方「添加文件」「添加文件夹」", self)
        d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d.setWordWrap(True)
        lay.addWidget(d)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile()]
        if paths:
            self._on_paths(paths)
            event.acceptProposedAction()


class JXRModulePage(DMModulePage):
    """Embedded native Fluent batch conversion workbench (no external process)."""

    COLS = ["文件名", "大小", "状态", "色彩空间", "HDR 峰值", "详情 / 错误"]

    def __init__(self, parent=None):
        super().__init__(
            page_id="jxr_page",
            title="JXR HDR 转换器",
            subtitle="Ultra HDR JPEG (ISO 21496-1) / 16-bit HDR PNG (cICP/PQ) / SDR PNG · libultrahdr 1.5.1",
            parent=parent,
        )
        self.setAcceptDrops(True)
        self._items: List[Dict[str, Any]] = []
        self._batch: Optional[engine.ConversionBatch] = None
        self._signals = _BatchSignals(self)
        self._signals.started.connect(self._on_task_started)
        self._signals.finished.connect(self._on_task_finished)
        self._signals.done.connect(self._on_batch_done)
        self._settings = load_workbench_settings()
        self._loading = True
        self._syncing_sdr_curve = False

    # ------------------------------------------------------------------ UI
    def init_ui(self) -> None:
        self.btn_stop = PushButton("停止", self.header, FIF.CLOSE)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_conversion)
        self.header.add_action(self.btn_stop)

        self.btn_start = PrimaryPushButton("开始转换", self.header, FIF.PLAY)
        self.btn_start.clicked.connect(self.start_conversion)
        self.header.add_action(self.btn_start)

        self.content_layout.setSpacing(14)
        self.content_layout.addWidget(self._build_settings_card())
        self.content_layout.addWidget(self._build_queue_card(), 1)

        DM_THEME_SIGNAL.theme_changed.connect(self._on_global_theme_changed)

    def _build_settings_card(self) -> QWidget:
        card = SimpleCardWidget(self.view)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)
        lay.addWidget(StrongBodyLabel("转换参数", card))

        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 0)
        grid.setColumnStretch(3, 2)

        # Row 0: output format / tone mapping
        lbl_fmt = BodyLabel("输出格式", card)
        grid.addWidget(lbl_fmt, 0, 0)
        self.seg_format = SegmentedWidget(card)
        self.seg_format.addItem("uhdr", "Ultra HDR JPEG", onClick=lambda: self._on_format_changed("uhdr"))
        self.seg_format.addItem("hdr_png", "HDR PNG (16-bit)", onClick=lambda: self._on_format_changed("hdr_png"))
        self.seg_format.addItem("png", "PNG (SDR)", onClick=lambda: self._on_format_changed("png"))
        grid.addWidget(self.seg_format, 0, 1)

        _attach_tip(
            "选择转换后的文件格式：\n"
            "• Ultra HDR JPEG：体积小、兼容性最好（日常分享首选）\n"
            "• HDR PNG (16-bit)：无损真 HDR 母版（后期/存档）\n"
            "• PNG (SDR)：普通 8-bit SDR 图（老设备/全平台通用）",
            lbl_fmt,
        )
        _attach_tip(
            "【Ultra HDR JPEG（日常分享首选）】\n"
            "普通 JPEG 底图 + 隐藏 HDR 增益图（ISO 21496-1 国际标准）。\n"
            "• 支持 HDR 的显示器 / iPhone (iOS 18+) / 安卓 / Chrome / Win 照片可自动点亮高光\n"
            "• 不支持 HDR 的旧软件会自动显示为正常 SDR 图，不会发灰\n"
            "• 文件体积最小（几 MB）",
            self.seg_format.widget("uhdr"),
        )
        _attach_tip(
            "【HDR PNG (16-bit)（无损母版 / 后期推荐）】\n"
            "W3C PNG 第三版原生 16-bit Rec.2020 PQ 无损真 HDR 图像（含 cICP/mDCV/cLLI）。\n"
            "• 零有损压缩，完整保留全部高光动态范围与广色域\n"
            "• 体积较大（4K 图约 20–50 MB）；部分老旧看图器打开可能偏暗或发灰",
            self.seg_format.widget("hdr_png"),
        )
        _attach_tip(
            "【PNG (SDR)（普通 8-bit 通用图）】\n"
            "通过 Tone Mapping 把 HDR 高光压缩为标准 8-bit sRGB PNG。\n"
            "• 任何设备、聊天软件、旧网页打开颜色完全一致，绝不发灰\n"
            "• 会丢弃超过 SDR 白点的 HDR 高光亮度信息",
            self.seg_format.widget("png"),
        )

        lbl_tm = BodyLabel("Tone Mapping 算法", card)
        grid.addWidget(lbl_tm, 0, 2)
        self.combo_tonemap = ComboBox(card)
        for name in engine.TONEMAP_NAMES:
            self.combo_tonemap.addItem(name)
        self.combo_tonemap.setMinimumWidth(200)
        self.combo_tonemap.setMaximumWidth(320)
        self.combo_tonemap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.combo_tonemap, 0, 3)
        _attach_tip(
            "决定如何把 HDR 高光压缩到 SDR 底图（影响普通屏幕观感与 Ultra HDR 兼容底图）：\n"
            "• libultrahdr (默认)：Google 原生 Reinhard 映射，色彩还原最稳\n"
            "• ACES：电影级高光滚降，高光过渡柔和有胶片感\n"
            "• BT.2446：广电标准对数肩部压缩，亮部细节保留更多\n"
            "（选择 HDR PNG (16-bit) 时直接保留真 HDR，不使用此算法）",
            lbl_tm, self.combo_tonemap,
        )

        # Row 1: quality / peak
        lbl_q = BodyLabel("JPEG 质量 (Ultra HDR)", card)
        grid.addWidget(lbl_q, 1, 0)
        q_row = QHBoxLayout()
        q_row.setSpacing(8)
        self.slider_quality = Slider(Qt.Orientation.Horizontal, card)
        self.slider_quality.setRange(60, 100)
        self.slider_quality.setValue(95)
        q_row.addWidget(self.slider_quality, 1)
        self.lbl_quality = BodyLabel("95", card)
        self.lbl_quality.setMinimumWidth(32)
        q_row.addWidget(self.lbl_quality)
        grid.addLayout(q_row, 1, 1)
        _attach_tip(
            "Ultra HDR JPEG 基础图像的压缩质量（60–100）。\n"
            "数值越高画质越锐利、渐变色带越少，但文件体积越大；日常推荐 90–95。",
            lbl_q, self.slider_quality, self.lbl_quality,
        )

        lbl_peak = BodyLabel("HDR 峰值亮度", card)
        grid.addWidget(lbl_peak, 1, 2)
        p_row = QHBoxLayout()
        p_row.setSpacing(8)
        self.combo_peak = ComboBox(card)
        for label in PEAK_LABELS:
            self.combo_peak.addItem(label)
        self.combo_peak.setMinimumWidth(200)
        self.combo_peak.setMaximumWidth(320)
        self.combo_peak.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        p_row.addWidget(self.combo_peak, 1)
        self.edit_peak = LineEdit(card)
        self.edit_peak.setPlaceholderText("203 – 10000")
        self.edit_peak.setFixedWidth(100)
        self.edit_peak.setVisible(False)
        p_row.addWidget(self.edit_peak)
        grid.addLayout(p_row, 1, 3)
        _attach_tip(
            "指定或覆盖图像的 HDR 最大峰值亮度（单位 nit）：\n"
            "• 自动：优先读取源 JXR 的实测峰值；若无元数据或开启伪 HDR 拉伸则按 1000 nit\n"
            "• 手动/自定义（203–10000）：可限制过曝峰值或匹配你的显示器（如 1000 / 1500 nit）",
            lbl_peak, self.combo_peak, self.edit_peak,
        )

        # Row 2: output dir / concurrency
        lbl_out = BodyLabel("输出目录", card)
        grid.addWidget(lbl_out, 2, 0)
        o_row = QHBoxLayout()
        o_row.setSpacing(8)
        self.edit_output = LineEdit(card)
        self.edit_output.setMinimumWidth(240)
        self.edit_output.setMaximumWidth(16777215)
        self.edit_output.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        o_row.addWidget(self.edit_output, 1)
        self.btn_browse = PushButton("浏览", card, FIF.FOLDER)
        self.btn_browse.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_browse.clicked.connect(self._browse_output)
        o_row.addWidget(self.btn_browse)
        self.btn_open_out = PushButton("打开", card, FIF.LINK)
        self.btn_open_out.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_open_out.clicked.connect(self._open_output_dir)
        o_row.addWidget(self.btn_open_out)
        grid.addLayout(o_row, 2, 1)
        _attach_tip(
            "转换结果保存目录（自动追加 _uhdr.jpg / _hdr.png / _sdr.png 后缀，不会覆盖原文件）。",
            lbl_out, self.edit_output,
        )
        _attach_tip("选择转换结果的保存文件夹", self.btn_browse)
        _attach_tip("在资源管理器中打开输出文件夹", self.btn_open_out)

        lbl_conc = BodyLabel("最大并发数", card)
        grid.addWidget(lbl_conc, 2, 2)
        self.combo_conc = ComboBox(card)
        self._cpu = max(1, os.cpu_count() or 1)
        for n in range(1, self._cpu + 1):
            self.combo_conc.addItem(f"{n}" + (" (默认)" if n == 1 else ""))
        self.combo_conc.setMinimumWidth(200)
        self.combo_conc.setMaximumWidth(320)
        self.combo_conc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.combo_conc, 2, 3)
        _attach_tip(
            "批量转换时同时处理的图片线程数。\n"
            "调高可显著加快多图转换速度，但会占用更多 CPU 与内存。",
            lbl_conc, self.combo_conc,
        )

        # Row 3: switches
        lbl_meta = BodyLabel("保留 EXIF / XMP 元数据", card)
        grid.addWidget(lbl_meta, 3, 0)
        self.sw_meta = SwitchButton(card)
        self.sw_meta.setChecked(True)
        grid.addWidget(self.sw_meta, 3, 1, Qt.AlignmentFlag.AlignLeft)
        _attach_tip(
            "将原图的拍摄时间、相机参数、游戏截图信息（EXIF / XMP）保留到输出文件中；\n"
            "关闭可略微减小文件体积并去除隐私信息。",
            lbl_meta, self.sw_meta,
        )

        lbl_multi = BodyLabel("多通道增益图", card)
        grid.addWidget(lbl_multi, 3, 2)
        self.sw_multi = SwitchButton(card)
        grid.addWidget(self.sw_multi, 3, 3, Qt.AlignmentFlag.AlignLeft)
        _attach_tip(
            "• 关闭（默认 · 单通道灰度）：文件更小、各软件/系统兼容性最佳\n"
            "• 开启（RGB 三通道）：独立记录红绿蓝高光增益，霓虹灯/魔法光效等高饱和高光色彩更饱满，但增益图体积略增",
            lbl_multi, self.sw_multi,
        )

        # Row 4: SDR -> pseudo HDR inverse tone mapping
        lbl_sdr = BodyLabel("SDR 伪 HDR 拉伸", card)
        grid.addWidget(lbl_sdr, 4, 0)
        self.sw_sdr_hdr = SwitchButton(card)
        grid.addWidget(self.sw_sdr_hdr, 4, 1, Qt.AlignmentFlag.AlignLeft)
        _attach_tip(
            "将普通 SDR 图片（PNG / JPG / WEBP / HEIC）的亮部高光平滑拉伸至 HDR 峰值亮度。\n"
            "已自带 HDR 亮度的 JXR / Ultra HDR 原图会自动识别并跳过，无需担心重复拉伸。",
            lbl_sdr, self.sw_sdr_hdr,
        )

        lbl_sdr_strength = BodyLabel("伪 HDR 拉伸强度", card)
        grid.addWidget(lbl_sdr_strength, 4, 2)
        self.combo_sdr_strength = ComboBox(card)
        for name in engine.SDR_STRETCH_NAMES:
            self.combo_sdr_strength.addItem(name)
        self.combo_sdr_strength.setMinimumWidth(200)
        self.combo_sdr_strength.setMaximumWidth(320)
        self.combo_sdr_strength.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.combo_sdr_strength, 4, 3)
        _attach_tip(
            "控制普通 SDR 图片拉亮高光的幅度：\n"
            "• 柔和自然 (推荐)：保护肤色与中间调，仅提亮真正的高光\n"
            "• 标准均衡：高光冲击感更明显\n"
            "• 强烈高光：大范围提亮亮部\n"
            "• 自定义微调…：在下方高级参数中手调阈值/曲线/柔化时自动切换为此项",
            lbl_sdr_strength, self.combo_sdr_strength,
        )

        lay.addLayout(grid)

        # Collapsible Advanced Parameters bar + panel
        adv_bar = QHBoxLayout()
        adv_bar.setSpacing(8)
        self.btn_toggle_adv = PushButton("展开高级参数（增益图 / 色彩 / 伪 HDR 曲线 / 缩放）", card, FIF.CHEVRON_DOWN_MED)
        self.btn_toggle_adv.clicked.connect(self._toggle_advanced_panel)
        _attach_tip("展开或收起 Ultra HDR 增益图、曝光饱和度、伪 HDR 曲线与尺寸缩放等精细参数", self.btn_toggle_adv)
        adv_bar.addWidget(self.btn_toggle_adv)
        self.btn_reset_adv = PushButton("恢复默认", card, FIF.SYNC)
        self.btn_reset_adv.setVisible(False)
        self.btn_reset_adv.clicked.connect(self._reset_advanced_defaults)
        _attach_tip("将所有高级参数恢复为出厂推荐默认值", self.btn_reset_adv)
        adv_bar.addWidget(self.btn_reset_adv)
        adv_bar.addStretch(1)
        lay.addLayout(adv_bar)

        self.adv_panel = self._build_advanced_panel(card)
        self.adv_panel.setVisible(False)
        lay.addWidget(self.adv_panel)

        self.slider_quality.valueChanged.connect(self._on_quality_changed)
        self.combo_peak.currentIndexChanged.connect(self._on_peak_changed)
        self.combo_sdr_strength.currentIndexChanged.connect(self._on_sdr_strength_changed)
        for w in (self.combo_tonemap, self.combo_conc):
            w.currentIndexChanged.connect(self._save_settings)
        self.edit_peak.editingFinished.connect(self._save_settings)
        self.edit_output.editingFinished.connect(self._save_settings)
        self.sw_meta.checkedChanged.connect(lambda _c: self._save_settings())
        self.sw_multi.checkedChanged.connect(lambda _c: self._save_settings())
        self.sw_sdr_hdr.checkedChanged.connect(self._on_sdr_hdr_changed)
        return card

    def _make_slider_row(self, parent: QWidget, min_v: int, max_v: int, init_v: int, width: int = 56):
        row = QHBoxLayout()
        row.setSpacing(8)
        sld = Slider(Qt.Orientation.Horizontal, parent)
        sld.setRange(min_v, max_v)
        sld.setValue(init_v)
        lbl = BodyLabel("", parent)
        lbl.setMinimumWidth(width)
        row.addWidget(sld, 1)
        row.addWidget(lbl)
        return row, sld, lbl

    def _make_adv_combo(self, parent: QWidget, options) -> ComboBox:
        cb = ComboBox(parent)
        for val, text in options:
            cb.addItem(text, userData=val)
        cb.setMinimumWidth(200)
        cb.setMaximumWidth(320)
        cb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return cb

    def _build_advanced_panel(self, parent: QWidget) -> QWidget:
        panel = QWidget(parent)
        g = QGridLayout(panel)
        g.setContentsMargins(0, 6, 0, 2)
        g.setHorizontalSpacing(20)
        g.setVerticalSpacing(8)
        g.setColumnStretch(1, 3)
        g.setColumnStretch(3, 2)

        sec1 = CaptionLabel("── Ultra HDR 增益图与编码（Ultra HDR JPEG）", panel)
        g.addWidget(sec1, 0, 0, 1, 4)

        lbl_preset = BodyLabel("编码速度预设", panel)
        g.addWidget(lbl_preset, 1, 0)
        self.combo_enc_preset = ComboBox(panel)
        for idx, name in enumerate(engine.ENCODE_PRESET_NAMES):
            self.combo_enc_preset.addItem(name, userData=idx)
        self.combo_enc_preset.setMinimumWidth(200)
        self.combo_enc_preset.setMaximumWidth(320)
        g.addWidget(self.combo_enc_preset, 1, 1)
        _attach_tip(
            "控制 libultrahdr 编码速度与画质的权衡：\n"
            "• 最佳画质 (默认)：浮点精度计算增益图，层次最细腻\n"
            "• 极速实时：使用快速查找表加速编码，适合大批量图片",
            lbl_preset, self.combo_enc_preset,
        )

        lbl_gm_scale = BodyLabel("增益图分辨率", panel)
        g.addWidget(lbl_gm_scale, 1, 2)
        self.combo_gm_scale = self._make_adv_combo(panel, engine.GAINMAP_SCALE_OPTIONS)
        g.addWidget(self.combo_gm_scale, 1, 3)
        _attach_tip(
            "隐藏 HDR 增益图相对于原图的缩小倍数：\n"
            "• 1/4 (默认 · 省体积)：标准 Ultra HDR 比例，体积小\n"
            "• 1/2 (均衡)：兼顾细节与体积\n"
            "• 1/1 (全分辨率)：适合高对比字幕、UI、锐利发光边缘，彻底消除高光光晕",
            lbl_gm_scale, self.combo_gm_scale,
        )

        lbl_gmq = BodyLabel("增益图质量", panel)
        g.addWidget(lbl_gmq, 2, 0)
        r_gmq, self.slider_gm_quality, self.lbl_gm_quality = self._make_slider_row(panel, 60, 100, 95, 42)
        self.lbl_gm_quality.setText("95")
        g.addLayout(r_gmq, 2, 1)
        _attach_tip(
            "独立控制隐藏 HDR 增益图的 JPEG 压缩质量（60–100）。\n"
            "平时可与底图一致（95）；适当调低（如 80）可省体积，调高可减少高光梯度色带。",
            lbl_gmq, self.slider_gm_quality, self.lbl_gm_quality,
        )

        lbl_gmg = BodyLabel("增益图 Gamma", panel)
        g.addWidget(lbl_gmg, 2, 2)
        r_gmg, self.slider_gm_gamma, self.lbl_gm_gamma = self._make_slider_row(panel, 50, 200, 100, 48)
        self.lbl_gm_gamma.setText("1.00")
        g.addLayout(r_gmg, 2, 3)
        _attach_tip(
            "增益图数值编码的 Gamma 曲线（0.50–2.00，默认 1.00 线性对数）：\n"
            "• > 1.0：把更多精度分配给高光区\n"
            "• < 1.0：把更多精度分配给暗部/中间调过渡",
            lbl_gmg, self.slider_gm_gamma, self.lbl_gm_gamma,
        )

        lbl_boost = BodyLabel("最大提亮倍率", panel)
        g.addWidget(lbl_boost, 3, 0)
        self.combo_max_boost = self._make_adv_combo(panel, engine.MAX_BOOST_OPTIONS)
        g.addWidget(self.combo_max_boost, 3, 1)
        _attach_tip(
            "限制 HDR 相对 SDR 底图的最大提亮倍率（Headroom 上限）：\n"
            "• 自动：不限制，按原始 HDR 峰值编码\n"
            "• 2.0x–4.0x：限制极端高光亮度，防止在手机/OLED 屏幕上刺眼或剪裁",
            lbl_boost, self.combo_max_boost,
        )

        lbl_tpeak = BodyLabel("目标显示峰值", panel)
        g.addWidget(lbl_tpeak, 3, 2)
        self.combo_target_peak = self._make_adv_combo(panel, engine.TARGET_PEAK_OPTIONS)
        g.addWidget(self.combo_target_peak, 3, 3)
        _attach_tip(
            "告知 libultrahdr 编码器主要面向的显示设备峰值亮度（nit）。\n"
            "通常保持「自动 (默认)」即可；若主要在 400/600 nit 屏上观看可手动指定对应档位。",
            lbl_tpeak, self.combo_target_peak,
        )

        sec2 = CaptionLabel("── 画面色彩与输出尺寸（全格式通用）", panel)
        g.addWidget(sec2, 4, 0, 1, 4)

        lbl_exp = BodyLabel("曝光补偿", panel)
        g.addWidget(lbl_exp, 5, 0)
        r_exp, self.slider_exposure, self.lbl_exposure = self._make_slider_row(panel, -15, 15, 0, 56)
        self.lbl_exposure.setText("0.0 EV")
        g.addLayout(r_exp, 5, 1)
        _attach_tip(
            "在线性亮度空间整体调节画面曝光（-1.5 ~ +1.5 EV）。\n"
            "游戏截图偏暗时可加 +0.3 ~ +0.5 EV，过亮则减负值。",
            lbl_exp, self.slider_exposure, self.lbl_exposure,
        )

        lbl_sat = BodyLabel("色彩饱和度", panel)
        g.addWidget(lbl_sat, 5, 2)
        r_sat, self.slider_saturation, self.lbl_saturation = self._make_slider_row(panel, 70, 150, 100, 52)
        self.lbl_saturation.setText("1.00x")
        g.addLayout(r_sat, 5, 3)
        _attach_tip(
            "调节画面色彩鲜艳度（0.70x ~ 1.50x，默认 1.00x 原色）。\n"
            "Tone Mapping 或拉高光后觉得发白泛灰时，可适当微增至 1.05x–1.15x。",
            lbl_sat, self.slider_saturation, self.lbl_saturation,
        )

        lbl_white = BodyLabel("SDR 参考白点", panel)
        g.addWidget(lbl_white, 6, 0)
        self.combo_sdr_white = self._make_adv_combo(panel, engine.SDR_WHITE_OPTIONS)
        g.addWidget(self.combo_sdr_white, 6, 1)
        _attach_tip(
            "定义 scRGB 1.0 对应的物理基准亮度（nit）：\n"
            "• 80 nit：Windows 桌面与游戏 JXR 截图标准（默认）\n"
            "• 100 nit：传统 BT.709 视频标准\n"
            "• 203 nit：ITU BT.2408 现代 HDR 漫反射白标准（SDR 图片转换后整体更亮）",
            lbl_white, self.combo_sdr_white,
        )

        lbl_resize = BodyLabel("输出尺寸限制", panel)
        g.addWidget(lbl_resize, 6, 2)
        self.combo_resize = self._make_adv_combo(panel, engine.RESIZE_OPTIONS)
        g.addWidget(self.combo_resize, 6, 3)
        _attach_tip(
            "按长边等比例高质量缩放（Lanczos 算法）；仅当原图大于所选分辨率时才缩小，不会放大模糊。",
            lbl_resize, self.combo_resize,
        )

        sec3 = CaptionLabel("── SDR 伪 HDR 高光曲线微调（开启伪 HDR 时生效）", panel)
        g.addWidget(sec3, 7, 0, 1, 4)

        lbl_knee = BodyLabel("高光起始阈值", panel)
        g.addWidget(lbl_knee, 8, 0)
        r_knee, self.slider_sdr_knee, self.lbl_sdr_knee = self._make_slider_row(panel, 10, 80, 45, 48)
        self.lbl_sdr_knee.setText("0.45")
        g.addLayout(r_knee, 8, 1)
        _attach_tip(
            "决定从多亮的像素开始向上拉伸高光（Knee 0.10–0.80）：\n"
            "• 数值越高（如 0.45–0.60）：越保护暗部、人脸与中间调不发亮，只拉最亮的高光\n"
            "• 数值越低（如 0.18–0.30）：更多中亮区域会被一起拉入 HDR 范围",
            lbl_knee, self.slider_sdr_knee, self.lbl_sdr_knee,
        )

        lbl_gam = BodyLabel("曲线陡峭度", panel)
        g.addWidget(lbl_gam, 8, 2)
        r_gam, self.slider_sdr_gamma, self.lbl_sdr_gamma = self._make_slider_row(panel, 100, 300, 220, 48)
        self.lbl_sdr_gamma.setText("2.20")
        g.addLayout(r_gam, 8, 3)
        _attach_tip(
            "控制高光提亮曲线的坡度（Gamma 1.00–3.00）：\n"
            "• 数值越大（如 2.20–2.80）：过渡更平缓，仅最亮高光冲高\n"
            "• 数值越小（如 1.20–1.60）：亮部提亮更快、HDR 感更激进",
            lbl_gam, self.slider_sdr_gamma, self.lbl_sdr_gamma,
        )

        lbl_blr = BodyLabel("高光柔化半径", panel)
        g.addWidget(lbl_blr, 9, 0)
        r_blr, self.slider_sdr_blur, self.lbl_sdr_blur = self._make_slider_row(panel, 0, 8, 2, 48)
        self.lbl_sdr_blur.setText("2 px")
        g.addLayout(r_blr, 9, 1)
        _attach_tip(
            "对高光检测权重做轻微模糊的像素半径（0–8 px，默认 2 px）：\n"
            "适当柔化可消除亮斑边缘断层与噪点放大；设为 0 可保留极细小锐利高光点。",
            lbl_blr, self.slider_sdr_blur, self.lbl_sdr_blur,
        )

        # Wire advanced signals
        for cb in (
            self.combo_enc_preset, self.combo_gm_scale, self.combo_max_boost,
            self.combo_target_peak, self.combo_sdr_white, self.combo_resize,
        ):
            cb.currentIndexChanged.connect(self._save_settings)

        self.slider_gm_quality.valueChanged.connect(
            lambda v: (self.lbl_gm_quality.setText(str(v)), self._save_settings())
        )
        self.slider_gm_gamma.valueChanged.connect(
            lambda v: (self.lbl_gm_gamma.setText(f"{v / 100.0:.2f}"), self._save_settings())
        )
        self.slider_exposure.valueChanged.connect(
            lambda v: (self.lbl_exposure.setText(f"{v / 10.0:+.1f} EV" if v else "0.0 EV"), self._save_settings())
        )
        self.slider_saturation.valueChanged.connect(
            lambda v: (self.lbl_saturation.setText(f"{v / 100.0:.2f}x"), self._save_settings())
        )
        for sld in (self.slider_sdr_knee, self.slider_sdr_gamma, self.slider_sdr_blur):
            sld.valueChanged.connect(self._on_sdr_curve_slider_changed)

        return panel

    def _build_queue_card(self) -> QWidget:
        card = SimpleCardWidget(self.view)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.btn_add_files = PushButton("添加文件", card, FIF.DOCUMENT)
        self.btn_add_files.clicked.connect(self._pick_files)
        bar.addWidget(self.btn_add_files)
        self.btn_add_folder = PushButton("添加文件夹", card, FIF.FOLDER_ADD)
        self.btn_add_folder.clicked.connect(self._pick_folder)
        bar.addWidget(self.btn_add_folder)
        self.btn_remove = PushButton("移除选中", card, FIF.REMOVE)
        self.btn_remove.clicked.connect(self.remove_selected)
        bar.addWidget(self.btn_remove)
        self.btn_clear = PushButton("清空列表", card, FIF.DELETE)
        self.btn_clear.clicked.connect(self.clear_queue)
        bar.addWidget(self.btn_clear)
        bar.addStretch(1)
        self.lbl_progress = StrongBodyLabel("已处理 0 / 0", card)
        bar.addWidget(self.lbl_progress)
        lay.addLayout(bar)

        self.progress = ProgressBar(card)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        lay.addWidget(self.progress)

        self.stack = QStackedWidget(card)
        self.empty_hint = _EmptyDropHint(self.add_paths, self.stack)
        self.table = _DropTable(self.add_paths, self.stack)
        self.table.setColumnCount(len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.stack.addWidget(self.empty_hint)
        self.stack.addWidget(self.table)
        self.stack.setMinimumHeight(200)
        lay.addWidget(self.stack, 1)
        return card

    def _select_combo_data(self, cb: ComboBox, target_val, default_idx: int = 0) -> None:
        idx = cb.findData(target_val)
        if idx < 0 and isinstance(target_val, float):
            for i in range(cb.count()):
                d = cb.itemData(i)
                if d is not None and abs(float(d) - float(target_val)) < 1e-3:
                    idx = i
                    break
        cb.setCurrentIndex(idx if idx >= 0 else default_idx)

    # ------------------------------------------------------------ lifecycle
    def init_data(self) -> None:
        s = self._settings
        self._loading = True
        fmt = int(s.get("OutputFormat", 0))
        fmt_key = "png" if fmt == engine.FORMAT_PNG else ("hdr_png" if fmt == engine.FORMAT_HDR_PNG else "uhdr")
        self.seg_format.setCurrentItem(fmt_key)
        self.combo_tonemap.setCurrentIndex(max(0, min(2, int(s.get("ToneMapMode", 0)))))
        self.slider_quality.setValue(max(60, min(100, int(s.get("Quality", 95)))))
        self.lbl_quality.setText(str(self.slider_quality.value()))
        peak = float(s.get("PeakNits", 0.0) or 0.0)
        if peak in PEAK_PRESETS:
            self.combo_peak.setCurrentIndex(PEAK_PRESETS.index(peak))
        else:
            self.combo_peak.setCurrentIndex(len(PEAK_LABELS) - 1)
            self.edit_peak.setText(f"{peak:g}")
        self.edit_peak.setVisible(self.combo_peak.currentIndex() == len(PEAK_LABELS) - 1)
        self.edit_output.setText(str(s.get("OutputDirectory", "")))
        conc = max(1, min(self._cpu, int(s.get("Concurrency", 1))))
        self.combo_conc.setCurrentIndex(conc - 1)
        self.sw_meta.setChecked(bool(s.get("PreserveMetadata", True)))
        self.sw_multi.setChecked(bool(s.get("MultiChannelGainmap", False)))
        self.sw_sdr_hdr.setChecked(bool(s.get("SdrToHdr", False)))
        self.combo_sdr_strength.setCurrentIndex(
            max(0, min(len(engine.SDR_STRETCH_NAMES) - 1, int(s.get("SdrStretchStrength", 0))))
        )

        # Advanced settings
        self._select_combo_data(self.combo_enc_preset, int(s.get("EncodePreset", 0)))
        self._select_combo_data(self.combo_gm_scale, int(s.get("GainmapScale", 4)))
        gmq = max(60, min(100, int(s.get("GainmapQuality", 95))))
        self.slider_gm_quality.setValue(gmq)
        self.lbl_gm_quality.setText(str(gmq))
        gmg = max(50, min(200, int(round(float(s.get("GainmapGamma", 1.0)) * 100))))
        self.slider_gm_gamma.setValue(gmg)
        self.lbl_gm_gamma.setText(f"{gmg / 100.0:.2f}")
        self._select_combo_data(self.combo_max_boost, float(s.get("MaxContentBoost", 0.0)))
        self._select_combo_data(self.combo_target_peak, float(s.get("TargetDisplayPeak", 0.0)))

        exp_i = max(-15, min(15, int(round(float(s.get("ExposureEv", 0.0)) * 10))))
        self.slider_exposure.setValue(exp_i)
        self.lbl_exposure.setText(f"{exp_i / 10.0:+.1f} EV" if exp_i else "0.0 EV")
        sat_i = max(70, min(150, int(round(float(s.get("Saturation", 1.0)) * 100))))
        self.slider_saturation.setValue(sat_i)
        self.lbl_saturation.setText(f"{sat_i / 100.0:.2f}x")
        self._select_combo_data(self.combo_sdr_white, float(s.get("SdrWhiteNits", 80.0)))
        self._select_combo_data(self.combo_resize, int(s.get("MaxDimension", 0)))

        self._syncing_sdr_curve = True
        try:
            knee_i = max(10, min(80, int(round(float(s.get("SdrKnee", 0.45)) * 100))))
            gam_i = max(100, min(300, int(round(float(s.get("SdrGamma", 2.20)) * 100))))
            blr_i = max(0, min(8, int(s.get("SdrBlur", 2))))
            self.slider_sdr_knee.setValue(knee_i)
            self.lbl_sdr_knee.setText(f"{knee_i / 100.0:.2f}")
            self.slider_sdr_gamma.setValue(gam_i)
            self.lbl_sdr_gamma.setText(f"{gam_i / 100.0:.2f}")
            self.slider_sdr_blur.setValue(blr_i)
            self.lbl_sdr_blur.setText(f"{blr_i} px")
        finally:
            self._syncing_sdr_curve = False

        self._loading = False
        self._apply_format_state()
        self._refresh_progress()
        sync_jxr_theme_setting()

    def on_page_entered(self) -> None:
        super().on_page_entered()
        if not engine.native_available():
            self.show_error("缺少原生转换库", f"未找到 {engine.NATIVE_DLL_PATH}")

    def cleanup(self) -> None:
        if self._batch is not None:
            try:
                self._batch.stop()
                self._batch.join(3.0)
            except Exception:
                pass
            self._batch = None
        super().cleanup()

    def _on_global_theme_changed(self, effective_theme: str) -> None:
        sync_jxr_theme_setting(effective_theme)

    # ----------------------------------------------------------- settings
    def _format_value(self) -> int:
        key = self.seg_format.currentRouteKey()
        if key == "png":
            return engine.FORMAT_PNG
        if key == "hdr_png":
            return engine.FORMAT_HDR_PNG
        return engine.FORMAT_ULTRAHDR

    def _peak_value(self) -> Optional[float]:
        idx = self.combo_peak.currentIndex()
        if idx < len(PEAK_PRESETS):
            return PEAK_PRESETS[idx]
        try:
            v = float(self.edit_peak.text().strip())
        except ValueError:
            return None
        return v if 203.0 <= v <= 10000.0 else None

    def _gather_params(self) -> Optional[engine.ConvertParams]:
        peak = self._peak_value()
        if peak is None:
            self.show_warning("峰值亮度无效", "自定义 HDR 峰值亮度请输入 203 – 10000 之间的数值。")
            return None
        return engine.ConvertParams(
            output_format=self._format_value(),
            tone_map=self.combo_tonemap.currentIndex(),
            quality=self.slider_quality.value(),
            peak_nits=peak,
            preserve_metadata=self.sw_meta.isChecked(),
            multi_channel_gainmap=self.sw_multi.isChecked(),
            sdr_to_hdr=self.sw_sdr_hdr.isChecked(),
            sdr_stretch_strength=self.combo_sdr_strength.currentIndex(),
            encode_preset=int(self.combo_enc_preset.currentData() or 0),
            gainmap_scale=int(self.combo_gm_scale.currentData() or 4),
            gainmap_quality=self.slider_gm_quality.value(),
            gainmap_gamma=self.slider_gm_gamma.value() / 100.0,
            max_content_boost=float(self.combo_max_boost.currentData() or 0.0),
            target_display_peak=float(self.combo_target_peak.currentData() or 0.0),
            exposure_ev=self.slider_exposure.value() / 10.0,
            saturation=self.slider_saturation.value() / 100.0,
            sdr_white_nits=float(self.combo_sdr_white.currentData() or 80.0),
            max_dimension=int(self.combo_resize.currentData() or 0),
            sdr_knee=self.slider_sdr_knee.value() / 100.0,
            sdr_gamma=self.slider_sdr_gamma.value() / 100.0,
            sdr_blur=self.slider_sdr_blur.value(),
        )

    def _save_settings(self, *_args) -> None:
        if self._loading:
            return
        peak = self._peak_value()
        self._settings.update({
            "OutputDirectory": self.edit_output.text().strip(),
            "OutputFormat": self._format_value(),
            "ToneMapMode": self.combo_tonemap.currentIndex(),
            "Quality": self.slider_quality.value(),
            "PeakNits": peak if peak is not None else 0.0,
            "PreserveMetadata": self.sw_meta.isChecked(),
            "MultiChannelGainmap": self.sw_multi.isChecked(),
            "SdrToHdr": self.sw_sdr_hdr.isChecked(),
            "SdrStretchStrength": self.combo_sdr_strength.currentIndex(),
            "Concurrency": self.combo_conc.currentIndex() + 1,
            "EncodePreset": int(self.combo_enc_preset.currentData() or 0),
            "GainmapScale": int(self.combo_gm_scale.currentData() or 4),
            "GainmapQuality": self.slider_gm_quality.value(),
            "GainmapGamma": round(self.slider_gm_gamma.value() / 100.0, 2),
            "MaxContentBoost": float(self.combo_max_boost.currentData() or 0.0),
            "TargetDisplayPeak": float(self.combo_target_peak.currentData() or 0.0),
            "ExposureEv": round(self.slider_exposure.value() / 10.0, 1),
            "Saturation": round(self.slider_saturation.value() / 100.0, 2),
            "SdrWhiteNits": float(self.combo_sdr_white.currentData() or 80.0),
            "MaxDimension": int(self.combo_resize.currentData() or 0),
            "SdrKnee": round(self.slider_sdr_knee.value() / 100.0, 2),
            "SdrGamma": round(self.slider_sdr_gamma.value() / 100.0, 2),
            "SdrBlur": self.slider_sdr_blur.value(),
        })
        save_workbench_settings(self._settings)

    def _toggle_advanced_panel(self) -> None:
        expanded = not self.adv_panel.isVisible()
        self.adv_panel.setVisible(expanded)
        self.btn_reset_adv.setVisible(expanded)
        if expanded:
            self.btn_toggle_adv.setText("收起高级参数")
            self.btn_toggle_adv.setIcon(FIF.UP)
        else:
            self.btn_toggle_adv.setText("展开高级参数（增益图 / 色彩 / 伪 HDR 曲线 / 缩放）")
            self.btn_toggle_adv.setIcon(FIF.CHEVRON_DOWN_MED)

    def _reset_advanced_defaults(self) -> None:
        self._loading = True
        self._syncing_sdr_curve = True
        try:
            self.combo_enc_preset.setCurrentIndex(0)
            self.combo_gm_scale.setCurrentIndex(0)
            self.slider_gm_quality.setValue(95)
            self.lbl_gm_quality.setText("95")
            self.slider_gm_gamma.setValue(100)
            self.lbl_gm_gamma.setText("1.00")
            self.combo_max_boost.setCurrentIndex(0)
            self.combo_target_peak.setCurrentIndex(0)
            self.slider_exposure.setValue(0)
            self.lbl_exposure.setText("0.0 EV")
            self.slider_saturation.setValue(100)
            self.lbl_saturation.setText("1.00x")
            self.combo_sdr_white.setCurrentIndex(0)
            self.combo_resize.setCurrentIndex(0)
            if self.combo_sdr_strength.currentIndex() == 3:
                self.combo_sdr_strength.setCurrentIndex(0)
            self.slider_sdr_knee.setValue(45)
            self.lbl_sdr_knee.setText("0.45")
            self.slider_sdr_gamma.setValue(220)
            self.lbl_sdr_gamma.setText("2.20")
            self.slider_sdr_blur.setValue(2)
            self.lbl_sdr_blur.setText("2 px")
        finally:
            self._syncing_sdr_curve = False
            self._loading = False
        self._save_settings()

    def _on_sdr_strength_changed(self, idx: int) -> None:
        if self._syncing_sdr_curve:
            return
        if 0 <= idx < len(engine.SDR_STRETCH_PRESETS):
            knee, gamma = engine.SDR_STRETCH_PRESETS[idx]
            self._syncing_sdr_curve = True
            try:
                self.slider_sdr_knee.setValue(int(round(knee * 100)))
                self.lbl_sdr_knee.setText(f"{knee:.2f}")
                self.slider_sdr_gamma.setValue(int(round(gamma * 100)))
                self.lbl_sdr_gamma.setText(f"{gamma:.2f}")
                self.slider_sdr_blur.setValue(2)
                self.lbl_sdr_blur.setText("2 px")
            finally:
                self._syncing_sdr_curve = False
        self._save_settings()

    def _on_sdr_curve_slider_changed(self, *_args) -> None:
        self.lbl_sdr_knee.setText(f"{self.slider_sdr_knee.value() / 100.0:.2f}")
        self.lbl_sdr_gamma.setText(f"{self.slider_sdr_gamma.value() / 100.0:.2f}")
        self.lbl_sdr_blur.setText(f"{self.slider_sdr_blur.value()} px")
        if not self._syncing_sdr_curve and not self._loading:
            self._syncing_sdr_curve = True
            try:
                if self.combo_sdr_strength.currentIndex() != 3:
                    self.combo_sdr_strength.setCurrentIndex(3)
            finally:
                self._syncing_sdr_curve = False
        self._save_settings()

    def _on_format_changed(self, _key: str) -> None:
        self._apply_format_state()
        self._save_settings()

    def _on_sdr_hdr_changed(self, _checked: bool) -> None:
        self._apply_format_state()
        self._save_settings()

    def _apply_format_state(self) -> None:
        fmt = self._format_value()
        is_uhdr = fmt == engine.FORMAT_ULTRAHDR
        is_hdr_out = fmt in (engine.FORMAT_ULTRAHDR, engine.FORMAT_HDR_PNG)
        sdr_on = is_hdr_out and self.sw_sdr_hdr.isChecked()

        self.combo_tonemap.setEnabled(fmt != engine.FORMAT_HDR_PNG)
        self.slider_quality.setEnabled(is_uhdr)
        self.lbl_quality.setEnabled(is_uhdr)
        self.sw_multi.setEnabled(is_uhdr)
        self.sw_sdr_hdr.setEnabled(is_hdr_out)
        self.combo_sdr_strength.setEnabled(sdr_on)

        for w in (
            self.combo_enc_preset, self.combo_gm_scale, self.slider_gm_quality,
            self.lbl_gm_quality, self.slider_gm_gamma, self.lbl_gm_gamma,
            self.combo_max_boost, self.combo_target_peak,
        ):
            w.setEnabled(is_uhdr)
        for w in (
            self.slider_sdr_knee, self.lbl_sdr_knee,
            self.slider_sdr_gamma, self.lbl_sdr_gamma,
            self.slider_sdr_blur, self.lbl_sdr_blur,
        ):
            w.setEnabled(sdr_on)

    def _on_quality_changed(self, v: int) -> None:
        self.lbl_quality.setText(str(v))
        self._save_settings()

    def _on_peak_changed(self, idx: int) -> None:
        is_custom = idx == len(PEAK_LABELS) - 1
        self.edit_peak.setVisible(is_custom)
        if is_custom and not self.edit_peak.text().strip():
            self.edit_peak.setText("1000")
        self._save_settings()

    def _browse_output(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", self.edit_output.text() or str(JXR_DIR))
        if d:
            self.edit_output.setText(d)
            self._save_settings()

    def _open_output_dir(self) -> None:
        out = Path(self.edit_output.text().strip() or (JXR_DIR / "输出"))
        try:
            out.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer.exe", str(out)])
        except Exception as exc:
            self.show_error("打开目录失败", str(exc))

    # -------------------------------------------------------------- queue
    def _pick_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择 HDR / 图像文件", "",
            "支持的所有图片 (*.jxr *.wdp *.hdp *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.heic *.heif);;所有文件 (*.*)",
        )
        if files:
            self.add_paths(files)

    def _pick_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择包含 HDR 截图的文件夹")
        if folder:
            self.add_paths([folder])

    def add_paths(self, paths: List[str]) -> int:
        if self._batch is not None and self._batch.running:
            self.show_warning("正在转换", "请先停止或等待当前批次完成后再添加文件。")
            return 0
        existing = {it["path"].lower() for it in self._items}
        added = 0
        for fp in engine.collect_images([str(p) for p in paths]):
            if fp.lower() in existing:
                continue
            try:
                size = os.path.getsize(fp)
            except OSError:
                size = 0
            self._items.append({
                "path": fp, "size": size, "status": "pending",
                "color": "-", "peak": "-", "detail": "", "output": "",
            })
            existing.add(fp.lower())
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._write_row(row)
            added += 1
        if not added and paths:
            self.show_warning("没有可添加的文件", "未发现受支持的图片 (JXR / PNG / JPG / BMP / TIFF / WEBP / HEIC) 或文件已在队列中。")
        self._refresh_progress()
        return added

    def _write_row(self, row: int) -> None:
        it = self._items[row]
        vals = [
            Path(it["path"]).name, _size_text(it["size"]), STATUS_TEXT.get(it["status"], it["status"]),
            it["color"], it["peak"], it["detail"],
        ]
        for col, text in enumerate(vals):
            cell = self.table.item(row, col)
            if cell is None:
                cell = QTableWidgetItem()
                self.table.setItem(row, col, cell)
            cell.setText(text)
            if col == 0:
                cell.setToolTip(it["path"])
            if col == 5:
                cell.setToolTip(it["detail"])

    def remove_selected(self) -> None:
        if self._batch is not None and self._batch.running:
            return
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
            del self._items[r]
        self._refresh_progress()

    def clear_queue(self) -> None:
        if self._batch is not None and self._batch.running:
            return
        self._items.clear()
        self.table.setRowCount(0)
        self._refresh_progress()

    def _processed_count(self) -> int:
        return sum(1 for it in self._items if it["status"] in ("ok", "failed", "cancelled"))

    def _refresh_progress(self) -> None:
        total = len(self._items)
        done = self._processed_count()
        self.lbl_progress.setText(f"已处理 {done} / {total}")
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.stack.setCurrentWidget(self.table if total else self.empty_hint)

    def _set_running_ui(self, running: bool) -> None:
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        for w in (
            self.btn_add_files, self.btn_add_folder, self.btn_remove, self.btn_clear,
            self.seg_format, self.combo_tonemap, self.slider_quality, self.combo_peak, self.edit_peak,
            self.edit_output, self.btn_browse, self.combo_conc, self.sw_meta, self.sw_multi,
            self.sw_sdr_hdr, self.combo_sdr_strength, self.btn_reset_adv,
            self.combo_enc_preset, self.combo_gm_scale, self.slider_gm_quality, self.slider_gm_gamma,
            self.combo_max_boost, self.combo_target_peak,
            self.slider_exposure, self.slider_saturation, self.combo_sdr_white, self.combo_resize,
            self.slider_sdr_knee, self.slider_sdr_gamma, self.slider_sdr_blur,
        ):
            w.setEnabled(not running)
        if not running:
            self._apply_format_state()

    # ---------------------------------------------------------- conversion
    def _make_output_path(self, out_dir: Path, src: str, fmt: int, used: set) -> str:
        if fmt == engine.FORMAT_PNG:
            suffix = "_sdr.png"
        elif fmt == engine.FORMAT_HDR_PNG:
            suffix = "_hdr.png"
        else:
            suffix = "_uhdr.jpg"
        stem = Path(src).stem
        cand = out_dir / f"{stem}{suffix}"
        n = 1
        while str(cand).lower() in used:
            n += 1
            cand = out_dir / f"{stem}_{n}{suffix}"
        used.add(str(cand).lower())
        return str(cand)

    def start_conversion(self) -> bool:
        if self._batch is not None and self._batch.running:
            return False
        if not self._items:
            self.show_warning("队列为空", "请先添加或拖入 .jxr / 图片文件。")
            return False
        if not engine.native_available():
            self.show_error("缺少原生转换库", f"未找到 {engine.NATIVE_DLL_PATH}")
            return False
        params = self._gather_params()
        if params is None:
            return False
        out_dir = Path(self.edit_output.text().strip() or (JXR_DIR / "输出"))
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self.show_error("输出目录不可用", str(exc))
            return False
        self._save_settings()

        used: set = set()
        tasks = []
        for row, it in enumerate(self._items):
            it.update(status="pending", detail="", color="-", peak="-")
            it["output"] = self._make_output_path(out_dir, it["path"], params.output_format, used)
            self._write_row(row)
            tasks.append((row, it["path"], it["output"]))
        self._refresh_progress()

        self._batch = engine.ConversionBatch(
            tasks, params, self.combo_conc.currentIndex() + 1,
            on_started=lambda r: self._signals.started.emit(r),
            on_finished=lambda r, res: self._signals.finished.emit(r, res),
            on_done=lambda s: self._signals.done.emit(s),
        )
        self._set_running_ui(True)
        self._batch.start()
        return True

    def stop_conversion(self) -> None:
        if self._batch is not None and self._batch.running:
            self._batch.stop()
            self.btn_stop.setEnabled(False)
            self.show_info("正在停止", "正在进行的图片处理完成后将安全中止剩余任务。")

    def _on_task_started(self, row: int) -> None:
        if 0 <= row < len(self._items):
            self._items[row]["status"] = "processing"
            self._write_row(row)

    def _on_task_finished(self, row: int, res: engine.ConvertResult) -> None:
        if not (0 <= row < len(self._items)):
            return
        it = self._items[row]
        if res.code == -2:
            it["status"] = "cancelled"
            it["detail"] = "已取消"
        elif res.ok:
            it["status"] = "ok"
            it["detail"] = f"{res.width}x{res.height} · {res.elapsed_ms:.0f} ms → {Path(res.output_path).name}"
        else:
            it["status"] = "failed"
            it["detail"] = res.message
        it["color"] = res.color_space or "-"
        it["peak"] = f"{res.peak_nits:.0f} nit" if res.peak_nits > 0 else "-"
        self._write_row(row)
        self._refresh_progress()

    def _on_batch_done(self, summary: engine.BatchSummary) -> None:
        self._set_running_ui(False)
        self._refresh_progress()
        msg = (f"成功 {summary.succeeded} · 失败 {summary.failed} · 已取消 {summary.cancelled} · "
               f"耗时 {summary.duration_ms / 1000:.1f} s")
        if summary.failed:
            self.show_warning("批量转换完成（含失败项）", msg)
        else:
            self.show_success("批量转换完成", msg)

    # ----------------------------------------------------------- drag&drop
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile()]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    page = JXRModulePage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - JXR HDR 转换器",
        nav_icon=FIF.PHOTO,
        nav_text="JXR HDR 转换器",
        icon_path=JXR_ICON_PNG if JXR_ICON_PNG.exists() else None,
    )
    win.show()
    sys.exit(app.exec())
