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
            subtitle="将 Windows HDR 截图 (JPEG XR) 批量转换为 Ultra HDR JPEG 或 SDR PNG · libultrahdr 1.5.1 + libjpeg-turbo 3.2.0",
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
        grid.addWidget(BodyLabel("输出格式", card), 0, 0)
        self.seg_format = SegmentedWidget(card)
        self.seg_format.addItem("uhdr", "Ultra HDR JPEG", onClick=lambda: self._on_format_changed("uhdr"))
        self.seg_format.addItem("png", "PNG (SDR)", onClick=lambda: self._on_format_changed("png"))
        grid.addWidget(self.seg_format, 0, 1)

        grid.addWidget(BodyLabel("Tone Mapping 算法", card), 0, 2)
        self.combo_tonemap = ComboBox(card)
        for name in engine.TONEMAP_NAMES:
            self.combo_tonemap.addItem(name)
        self.combo_tonemap.setMinimumWidth(200)
        self.combo_tonemap.setMaximumWidth(320)
        self.combo_tonemap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.combo_tonemap, 0, 3)

        # Row 1: quality / peak
        grid.addWidget(BodyLabel("JPEG 质量 (Ultra HDR)", card), 1, 0)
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

        grid.addWidget(BodyLabel("HDR 峰值亮度", card), 1, 2)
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

        # Row 2: output dir / concurrency
        grid.addWidget(BodyLabel("输出目录", card), 2, 0)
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

        grid.addWidget(BodyLabel("最大并发数", card), 2, 2)
        self.combo_conc = ComboBox(card)
        self._cpu = max(1, os.cpu_count() or 1)
        for n in range(1, self._cpu + 1):
            self.combo_conc.addItem(f"{n}" + (" (默认)" if n == 1 else ""))
        self.combo_conc.setMinimumWidth(200)
        self.combo_conc.setMaximumWidth(320)
        self.combo_conc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.combo_conc, 2, 3)

        # Row 3: switches
        grid.addWidget(BodyLabel("保留 EXIF / XMP 元数据", card), 3, 0)
        self.sw_meta = SwitchButton(card)
        self.sw_meta.setChecked(True)
        grid.addWidget(self.sw_meta, 3, 1, Qt.AlignmentFlag.AlignLeft)

        grid.addWidget(BodyLabel("多通道增益图", card), 3, 2)
        self.sw_multi = SwitchButton(card)
        grid.addWidget(self.sw_multi, 3, 3, Qt.AlignmentFlag.AlignLeft)

        # Row 4: SDR -> pseudo HDR inverse tone mapping
        lbl_sdr = BodyLabel("SDR 伪 HDR 拉伸", card)
        lbl_sdr.setToolTip("开启后，将普通 SDR 图片的高光平滑拉伸至目标 HDR 峰值亮度（已是 HDR 的 JXR 自动跳过）")
        grid.addWidget(lbl_sdr, 4, 0)
        self.sw_sdr_hdr = SwitchButton(card)
        self.sw_sdr_hdr.setToolTip("将普通 SDR 图片的高光平滑拉伸至 HDR 峰值亮度，生成具备高光层次的 Ultra HDR JPEG")
        grid.addWidget(self.sw_sdr_hdr, 4, 1, Qt.AlignmentFlag.AlignLeft)

        grid.addWidget(BodyLabel("伪 HDR 拉伸强度", card), 4, 2)
        self.combo_sdr_strength = ComboBox(card)
        for name in engine.SDR_STRETCH_NAMES:
            self.combo_sdr_strength.addItem(name)
        self.combo_sdr_strength.setMinimumWidth(200)
        self.combo_sdr_strength.setMaximumWidth(320)
        self.combo_sdr_strength.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        grid.addWidget(self.combo_sdr_strength, 4, 3)

        lay.addLayout(grid)

        self.slider_quality.valueChanged.connect(self._on_quality_changed)
        self.combo_peak.currentIndexChanged.connect(self._on_peak_changed)
        for w in (self.combo_tonemap, self.combo_conc, self.combo_sdr_strength):
            w.currentIndexChanged.connect(self._save_settings)
        self.edit_peak.editingFinished.connect(self._save_settings)
        self.edit_output.editingFinished.connect(self._save_settings)
        self.sw_meta.checkedChanged.connect(lambda _c: self._save_settings())
        self.sw_multi.checkedChanged.connect(lambda _c: self._save_settings())
        self.sw_sdr_hdr.checkedChanged.connect(self._on_sdr_hdr_changed)
        return card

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

    # ------------------------------------------------------------ lifecycle
    def init_data(self) -> None:
        s = self._settings
        self._loading = True
        self.seg_format.setCurrentItem("png" if int(s.get("OutputFormat", 0)) == 1 else "uhdr")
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
        return engine.FORMAT_PNG if self.seg_format.currentRouteKey() == "png" else engine.FORMAT_ULTRAHDR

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
        })
        save_workbench_settings(self._settings)

    def _on_format_changed(self, _key: str) -> None:
        self._apply_format_state()
        self._save_settings()

    def _on_sdr_hdr_changed(self, _checked: bool) -> None:
        self._apply_format_state()
        self._save_settings()

    def _apply_format_state(self) -> None:
        is_uhdr = self._format_value() == engine.FORMAT_ULTRAHDR
        self.slider_quality.setEnabled(is_uhdr)
        self.lbl_quality.setEnabled(is_uhdr)
        self.sw_multi.setEnabled(is_uhdr)
        self.sw_sdr_hdr.setEnabled(is_uhdr)
        self.combo_sdr_strength.setEnabled(is_uhdr and self.sw_sdr_hdr.isChecked())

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
        for w in (self.btn_add_files, self.btn_add_folder, self.btn_remove, self.btn_clear,
                  self.seg_format, self.combo_tonemap, self.slider_quality, self.combo_peak, self.edit_peak,
                  self.edit_output, self.btn_browse, self.combo_conc, self.sw_meta, self.sw_multi,
                  self.sw_sdr_hdr, self.combo_sdr_strength):
            w.setEnabled(not running)
        if not running:
            self._apply_format_state()

    # ---------------------------------------------------------- conversion
    def _make_output_path(self, out_dir: Path, src: str, fmt: int, used: set) -> str:
        suffix = "_sdr.png" if fmt == engine.FORMAT_PNG else "_uhdr.jpg"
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
