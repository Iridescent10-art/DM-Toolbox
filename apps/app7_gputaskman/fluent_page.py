# -*- coding: utf-8 -*-
"""
App 7 Fluent Page: GPU 任务管理器 (gputaskman_page)
=================================================
基于 shanselman/gputaskman (v0.5.0) 汉化并重构为 DM-Toolbox 原生 Win11 Fluent 页面：
- 多显卡实时监控（NVIDIA NVML / AMD ADL & SMI / Windows WDDM / TCC）
- 60 秒实时趋势折线图（GPU 占用、核心频率、显存、带宽、温度、功耗、编解码）
- 进程级显存 / 共享内存 / 分页估算 / 引擎负载表 + 右键进程管理（结束进程 / 打开位置 / 复制命令行）
- LLM 权重与 KV 缓存拆解透视（GGUF 头解析 + Ollama / llama.cpp / LM Studio / vLLM / Foundry Local）
- 系统内存与多核 CPU 实时监控
- 即时快照导出（兼容上游 JSON Schema + 中文报告）、JSONL 连续录制汇总、前后 Diff 与 A/B 对比
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    ComboBox,
    DoubleSpinBox,
    FluentIcon as FIF,
    InfoBadge,
    LineEdit,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    RoundMenu,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TableWidget,
    TextBrowser,
    isDarkTheme,
)

from common.config_manager import get_app_cache_dir, get_app_config_dir
from common.fluent_dialogs import FrostedMessageBoxBase
from dm_ui_core import DMModulePage, DM_THEME_SIGNAL

from .engine import compare as cmp_mod
from .engine import diff as diff_mod
from .engine import report as report_mod
from .engine import summary as summary_mod
from .engine.collector import ProcRow, Snapshot
from .engine.host import HostSample
from .engine.llm import gb, redact_cmdline
from .engine.nvml import format_metric
from .engine.report import (
    has_engine_counters,
    has_shared_counters,
    has_wddm_counters,
    vram_total_label,
)
from .i18n import (
    CHART_SPECS,
    EXPLAIN_ZH,
    HELP_MARKDOWN_ZH,
    SEG_COLORS,
    SORT_OPTIONS,
    format_compare_zh,
    format_diff_zh,
    format_snapshot_zh,
    format_summary_zh,
    kind_color,
    kind_label_zh,
    translate_evidence_zh,
    translate_inside_zh,
    translate_log_record_zh,
    translate_note_zh,
    translate_segment_label_zh,
    translate_server_gauges_zh,
    translate_throttle_zh,
    translate_vllm_rates_zh,
    vram_label_zh,
)
from .widgets import CpuCoreHeatmapBar, MetricSparklineCard, StackedMemoryBarWidget
from .worker import GpuPollWorker


CRITICAL_SYSTEM_PROCS = {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe",
    "services.exe", "lsass.exe", "winlogon.exe", "dwm.exe", "fontdrvhost.exe",
}

INTERVAL_CHOICES: List[Tuple[str, float]] = [
    ("0.5 秒 / 次", 0.5),
    ("1 秒 / 次 (默认)", 1.0),
    ("2 秒 / 次", 2.0),
    ("5 秒 / 次", 5.0),
]


def _settings_path() -> Path:
    return Path(get_app_config_dir("app7_gputaskman")) / "settings.json"


def _default_output_dir() -> Path:
    d = Path(get_app_cache_dir("app7_gputaskman"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_ui_settings() -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "interval": 1.0,
        "show_all": False,
        "slim_mode": False,
        "chart_idx": -1,
    }
    try:
        p = _settings_path()
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update(data)
    except Exception:
        pass
    return defaults


def save_ui_settings(data: Dict[str, Any]) -> None:
    try:
        p = _settings_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


class _HelpDialog(FrostedMessageBoxBase):
    """GPU 任务管理器原理与数据来源说明弹窗。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.widget.setMinimumWidth(680)
        self.widget.setMaximumWidth(820)

        title = SubtitleLabel("GPU 显存与进程监控原理说明", self)
        self.viewLayout.addWidget(title)

        browser = TextBrowser(self)
        browser.setMinimumHeight(420)
        browser.setOpenExternalLinks(True)
        browser.setMarkdown(HELP_MARKDOWN_ZH)
        self.viewLayout.addWidget(browser)

        self.yesButton.setText("我知道了")
        self.cancelButton.hide()


class _GpuDashboardCard(SimpleCardWidget):
    """单张显卡的实时显存分布、硬件遥测与状态提示卡片。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(8)

        # Header row
        head = QHBoxLayout()
        head.setSpacing(8)
        self.lbl_name = StrongBodyLabel("正在等待显卡采样...", self)
        head.addWidget(self.lbl_name, 0)
        self.lbl_meta = CaptionLabel("", self)
        head.addWidget(self.lbl_meta, 1)

        self.badge_model = InfoBadge.info("WDDM", self)
        self.badge_model.hide()
        head.addWidget(self.badge_model, 0)

        self.badge_state = InfoBadge.warning("已暂停", self)
        self.badge_state.hide()
        head.addWidget(self.badge_state, 0)
        lay.addLayout(head)

        # VRAM stacked bar + summary
        vram_row = QHBoxLayout()
        vram_row.setSpacing(10)
        self.lbl_vram_prefix = BodyLabel("专用显存", self)
        vram_row.addWidget(self.lbl_vram_prefix, 0)
        self.vram_bar = StackedMemoryBarWidget(height=16, parent=self)
        vram_row.addWidget(self.vram_bar, 1)
        self.lbl_vram_total = StrongBodyLabel("-- / --", self)
        vram_row.addWidget(self.lbl_vram_total, 0)
        lay.addLayout(vram_row)

        self.lbl_legend = CaptionLabel("", self)
        self.lbl_legend.setWordWrap(True)
        lay.addWidget(self.lbl_legend)

        self.lbl_telemetry = BodyLabel("", self)
        self.lbl_telemetry.setWordWrap(True)
        lay.addWidget(self.lbl_telemetry)

        self.lbl_detail_row = CaptionLabel("", self)
        self.lbl_detail_row.setWordWrap(True)
        lay.addWidget(self.lbl_detail_row)

        self.lbl_note = CaptionLabel("", self)
        self.lbl_note.setWordWrap(True)
        self.lbl_note.hide()
        lay.addWidget(self.lbl_note)

    def update_snapshot(self, idx: int, s: Snapshot, paused: bool, slim: bool) -> None:
        nv = s.nv
        name = s.adapter.name if s.adapter else (nv.name if nv else f"GPU {idx}")
        self.lbl_name.setText(f"GPU {idx} · {name}")

        if slim:
            self.lbl_meta.setText("")
            self.badge_model.hide()
        else:
            meta_parts = []
            if s.driver:
                meta_parts.append(f"驱动 {s.driver}")
            if s.cuda:
                meta_parts.append(f"CUDA {s.cuda}")
            if nv and nv.pci_bus:
                meta_parts.append(nv.pci_bus)
            self.lbl_meta.setText("  ·  ".join(meta_parts))
            dm = nv.driver_model if nv and nv.driver_model else ""
            if dm:
                self.badge_model.setText(dm)
                self.badge_model.show()
            else:
                self.badge_model.hide()

        throttle_zh = translate_throttle_zh(nv.throttle if nv else None)
        if paused:
            self.badge_state.setText("已暂停")
            self.badge_state.show()
        elif throttle_zh:
            self.badge_state.setText("降频: " + ",".join(throttle_zh))
            self.badge_state.show()
        else:
            self.badge_state.hide()

        # Breakdown by process kind
        by_kind: Dict[str, float] = {}
        for r in s.procs:
            if r.gpu.attributed and "dedicated" in r.gpu.available:
                by_kind[r.kind] = by_kind.get(r.kind, 0.0) + float(r.gpu.dedicated)
        attributed = sum(by_kind.values())
        scale = min(1.0, s.vram_used / attributed) if attributed and s.vram_used is not None else 1.0
        order = sorted(by_kind.items(), key=lambda kv: -kv[1])

        bar_segs: List[Tuple[float, str, str]] = []
        if s.vram_used is not None:
            for k, v in order:
                bar_segs.append((v * scale, kind_color(k), kind_label_zh(k)))
            other = max(float(s.vram_used) - attributed * scale, 0.0)
            if other > 0:
                bar_segs.append((other, "#475569", "未归属显存"))
        self.vram_bar.set_data(bar_segs, float(s.vram_total or 1))

        used_txt = gb(s.vram_used) if s.vram_used is not None else "未知"
        self.lbl_vram_total.setText(f"{used_txt} / {vram_total_label(s)}")

        legend_parts = []
        for k, v in order[:6]:
            legend_parts.append(f"● {kind_label_zh(k)} {gb(v)}")
        if s.vram_used is not None:
            other_raw = max(float(s.vram_used) - attributed * scale, 0.0)
            if other_raw > (32 << 20):
                legend_parts.append(f"● 未归属 {gb(other_raw)}")
            if s.vram_total and s.shared_is_spill:
                free = max(s.vram_total - s.vram_used, 0)
                legend_parts.append(f"空闲 {gb(free)}")
        if s.shared_used is not None and s.shared_used > (64 << 20):
            legend_parts.append(f"共享内存(RAM) {gb(s.shared_used)}")
        if scale < 1.0:
            legend_parts.append("[进度条已按总显存归一化]")
        self.lbl_legend.setText("   ".join(legend_parts) if legend_parts else "暂无进程显存明细")

        # Telemetry rows
        if nv is None:
            self.lbl_telemetry.setText("未获取到设备级硬件遥测（虚拟或未激活的显示适配器）")
            self.lbl_detail_row.hide()
        elif nv.source == "Windows WDDM":
            self.lbl_telemetry.setText(f"GPU 引擎占用：{format_metric(nv.util_gpu, unit='%')}")
            self.lbl_detail_row.setText(translate_note_zh("Windows does not report temperature, power, clocks or PCIe for this GPU."))
            self.lbl_detail_row.show()
        else:
            rx = nv.pcie_rx_kbs / 1024 if nv.pcie_rx_kbs is not None else None
            tx = nv.pcie_tx_kbs / 1024 if nv.pcie_tx_kbs is not None else None
            is_amd = nv.source.startswith("AMD ")
            is_intel = nv.source == "Intel sysfs"
            gpu_lbl = "AMD 核心" if is_amd else ("Intel GT" if is_intel else "GPU 核心")
            t_parts = [
                f"{gpu_lbl} {format_metric(nv.util_gpu, unit='%')}",
                f"显存带宽 {format_metric(nv.util_mem, unit='%')}",
                f"PCIe ↓{format_metric(rx, '.0f')} ↑{format_metric(tx, '.0f')} MB/s",
            ]
            if nv.enc is not None or nv.dec is not None:
                t_parts.append(f"编码 {format_metric(nv.enc, unit='%')} / 解码 {format_metric(nv.dec, unit='%')}")
            if nv.video is not None:
                t_parts.append(f"视频引擎 {format_metric(nv.video, unit='%')}")
            self.lbl_telemetry.setText("   |   ".join(t_parts))

            clk = nv.gfx_clock if is_amd else nv.sm_clock
            clk_lbl = "GFX 频率" if is_amd else ("GT 频率" if is_intel else "SM 频率")
            if slim:
                d_txt = (
                    f"温度 {format_metric(nv.temp, unit='°C')}   ·   "
                    f"功耗 {format_metric(nv.power_w, '.0f')} W   ·   "
                    f"{clk_lbl} {format_metric(clk)} MHz"
                )
            else:
                pstate = f"P{nv.pstate}" if nv.pstate is not None else "P 未知"
                src = f"算力 CC {nv.compute_cap}" if nv.source == "NVML" and nv.compute_cap else nv.source
                d_txt = (
                    f"温度 {format_metric(nv.temp, unit='°C')}   ·   "
                    f"功耗 {format_metric(nv.power_w, '.0f')}/{format_metric(nv.power_limit_w, '.0f')} W   ·   "
                    f"{pstate}   ·   "
                    f"{clk_lbl} {format_metric(clk)}/{format_metric(nv.sm_clock_max)} MHz   ·   "
                    f"显存频率 {format_metric(nv.mem_clock)} MHz   ·   "
                    f"视频频率 {format_metric(nv.video_clock)} MHz   ·   "
                    f"PCIe Gen{format_metric(nv.pcie_gen)} x{format_metric(nv.pcie_width)}   ·   {src}"
                )
            self.lbl_detail_row.setText(d_txt)
            self.lbl_detail_row.show()

        notes = []
        if s.counter_status:
            notes.append(translate_note_zh(s.counter_status))
        if notes:
            self.lbl_note.setText("；".join(notes))
            self.lbl_note.show()
        else:
            self.lbl_note.hide()


class GpuTaskManagerPage(DMModulePage):
    """DM-Toolbox App 7: 原生 Fluent GPU 任务管理器模块页面。"""

    def __init__(self, parent=None):
        super().__init__(
            page_id="gputaskman_page",
            title="GPU 任务管理器",
            subtitle="多显卡实时显存与引擎监控 · 进程资源诊断 · LLM 权重与 KV 缓存深度透视",
            parent=parent,
        )
        self._cfg = load_ui_settings()
        self._worker: Optional[GpuPollWorker] = None
        self._snapshots: List[Snapshot] = []
        self._host_sample: Optional[HostSample] = None
        self._host_error: str = ""
        self._paused: bool = False
        self._slim_mode: bool = bool(self._cfg.get("slim_mode", False))
        self._show_all: bool = bool(self._cfg.get("show_all", False))
        self._chart_idx: int = int(self._cfg.get("chart_idx", -1))
        self._charts_collapsed: bool = False
        self._gpu_filter: int = -1  # -1 = 全部显卡 (单卡自动切 0)
        self._sort_key: str = "vram"
        self._search_text: str = ""
        self._selected_key: Optional[str] = None
        self._row_snapshot_map: Dict[str, Snapshot] = {}
        self._row_obj_map: Dict[str, ProcRow] = {}
        self._gpu_histories: Dict[int, Dict[str, deque]] = {}
        self._host_hist_cpu: deque = deque(maxlen=60)
        self._host_hist_ram: deque = deque(maxlen=60)
        self._diff_baseline: Optional[dict] = None
        self._last_gpu_combo_names: List[str] = []
        self._theme_connected: bool = False

    # ------------------------------------------------------------------ UI 构建

    def init_ui(self) -> None:
        # 顶栏操作按钮 (<=3个保持简洁)
        self.btn_pause = PushButton("暂停采样", self.header, FIF.PAUSE)
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.header.add_action(self.btn_pause)

        self.btn_slim = PushButton(
            "完整模式" if self._slim_mode else "精简模式",
            self.header,
            FIF.FILTER,
        )
        self.btn_slim.clicked.connect(self._toggle_slim_mode)
        self.header.add_action(self.btn_slim)

        self.btn_help = PushButton("原理与帮助", self.header, FIF.HELP)
        self.btn_help.clicked.connect(self._open_help_dialog)
        self.header.add_action(self.btn_help)

        # 分段页签导航
        self.pivot = SegmentedWidget(self.view)
        self.stack = QStackedWidget(self.view)
        self.stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")

        self.tab_live = self._build_live_tab()
        self.tab_system = self._build_system_tab()
        self.tab_tools = self._build_tools_tab()

        self.stack.addWidget(self.tab_live)
        self.stack.addWidget(self.tab_system)
        self.stack.addWidget(self.tab_tools)

        self.pivot.addItem("live", "实时监控与进程分析", onClick=lambda: self._switch_tab("live", 0))
        self.pivot.addItem("system", "系统内存与 CPU", onClick=lambda: self._switch_tab("system", 1))
        self.pivot.addItem("tools", "快照、录制与对比", onClick=lambda: self._switch_tab("tools", 2))
        self.pivot.setCurrentItem("live")

        self.content_layout.addWidget(self.pivot, 0, Qt.AlignmentFlag.AlignLeft)
        self.content_layout.addWidget(self.stack, 1)

    def _switch_tab(self, route: str, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self.pivot.setCurrentItem(route)

    # ------------------------------ Tab 1: 实时监控与进程分析 ------------------------------

    def _build_live_tab(self) -> QWidget:
        page = QWidget(self.stack)
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        # 1. 控制栏卡片
        ctrl_card = SimpleCardWidget(page)
        ctrl_lay = QHBoxLayout(ctrl_card)
        ctrl_lay.setContentsMargins(16, 12, 16, 12)
        ctrl_lay.setSpacing(12)

        ctrl_lay.addWidget(CaptionLabel("显卡：", ctrl_card))
        self.combo_gpu = ComboBox(ctrl_card)
        self.combo_gpu.setMinimumWidth(220)
        self.combo_gpu.addItem("自动检测全部显卡", userData=-1)
        self.combo_gpu.currentIndexChanged.connect(self._on_gpu_filter_changed)
        ctrl_lay.addWidget(self.combo_gpu)

        ctrl_lay.addWidget(CaptionLabel("刷新：", ctrl_card))
        self.combo_interval = ComboBox(ctrl_card)
        for lbl, sec in INTERVAL_CHOICES:
            self.combo_interval.addItem(lbl, userData=sec)
        saved_iv = float(self._cfg.get("interval", 1.0))
        iv_idx = next((i for i, (_, s) in enumerate(INTERVAL_CHOICES) if abs(s - saved_iv) < 0.05), 1)
        self.combo_interval.setCurrentIndex(iv_idx)
        self.combo_interval.currentIndexChanged.connect(self._on_interval_changed)
        ctrl_lay.addWidget(self.combo_interval)

        ctrl_lay.addWidget(CaptionLabel("排序：", ctrl_card))
        self.combo_sort = ComboBox(ctrl_card)
        for key, lbl in SORT_OPTIONS:
            self.combo_sort.addItem(lbl, userData=key)
        self.combo_sort.currentIndexChanged.connect(self._on_sort_changed)
        ctrl_lay.addWidget(self.combo_sort)

        self.edit_search = LineEdit(ctrl_card)
        self.edit_search.setPlaceholderText("搜索进程名 / PID / 模型 / 运行时...")
        self.edit_search.setClearButtonEnabled(True)
        self.edit_search.textChanged.connect(self._on_search_changed)
        ctrl_lay.addWidget(self.edit_search, 1)

        self.switch_show_all = SwitchButton("仅活跃进程", ctrl_card)
        self.switch_show_all.setOnText("显示全部进程")
        self.switch_show_all.setOffText("仅活跃进程")
        self.switch_show_all.setChecked(self._show_all)
        self.switch_show_all.checkedChanged.connect(self._on_show_all_changed)
        ctrl_lay.addWidget(self.switch_show_all)

        lay.addWidget(ctrl_card)

        # 2. GPU 仪表盘容器
        self.gpu_cards_layout = QVBoxLayout()
        self.gpu_cards_layout.setContentsMargins(0, 0, 0, 0)
        self.gpu_cards_layout.setSpacing(10)
        self._gpu_card_pool: List[_GpuDashboardCard] = [_GpuDashboardCard(page)]
        self.gpu_cards_layout.addWidget(self._gpu_card_pool[0])
        lay.addLayout(self.gpu_cards_layout)

        # 3. 60s 趋势折线图卡片
        self.charts_card = SimpleCardWidget(page)
        ch_lay = QVBoxLayout(self.charts_card)
        ch_lay.setContentsMargins(16, 12, 16, 12)
        ch_lay.setSpacing(10)

        ch_head = QHBoxLayout()
        ch_head.setSpacing(10)
        self.lbl_charts_title = StrongBodyLabel("60 秒实时趋势曲线", self.charts_card)
        ch_head.addWidget(self.lbl_charts_title)

        self.combo_chart_mode = ComboBox(self.charts_card)
        self.combo_chart_mode.addItem("全部 8 项指标", userData=-1)
        for i, (_, lbl, _, _, _) in enumerate(CHART_SPECS):
            self.combo_chart_mode.addItem(lbl, userData=i)
        c_idx = self._chart_idx + 1 if -1 <= self._chart_idx < len(CHART_SPECS) else 0
        self.combo_chart_mode.setCurrentIndex(c_idx)
        self.combo_chart_mode.currentIndexChanged.connect(self._on_chart_mode_changed)
        ch_head.addWidget(self.combo_chart_mode)

        self.lbl_charts_note = CaptionLabel("近期 60 秒采样 · 空白表示暂无读数", self.charts_card)
        ch_head.addWidget(self.lbl_charts_note, 1)

        self.btn_toggle_charts = PushButton("收起图表", self.charts_card)
        self.btn_toggle_charts.clicked.connect(self._toggle_charts_collapsed)
        ch_head.addWidget(self.btn_toggle_charts)
        ch_lay.addLayout(ch_head)

        self.charts_grid_host = QWidget(self.charts_card)
        self.charts_grid = QGridLayout(self.charts_grid_host)
        self.charts_grid.setContentsMargins(0, 0, 0, 0)
        self.charts_grid.setHorizontalSpacing(10)
        self.charts_grid.setVerticalSpacing(10)
        self._chart_cards: List[MetricSparklineCard] = []
        for idx, (_, lbl, _, _, col) in enumerate(CHART_SPECS):
            card = MetricSparklineCard(lbl, col, self.charts_grid_host)
            self._chart_cards.append(card)
            self.charts_grid.addWidget(card, idx // 4, idx % 4)
        for c in range(4):
            self.charts_grid.setColumnStretch(c, 1)
        ch_lay.addWidget(self.charts_grid_host)
        lay.addWidget(self.charts_card)

        # 4. 进程资源列表卡片
        proc_card = SimpleCardWidget(page)
        proc_lay = QVBoxLayout(proc_card)
        proc_lay.setContentsMargins(16, 12, 16, 12)
        proc_lay.setSpacing(8)

        proc_bar = QHBoxLayout()
        proc_bar.setSpacing(8)
        self.lbl_proc_summary = StrongBodyLabel("进程显存与引擎负载列表", proc_card)
        proc_bar.addWidget(self.lbl_proc_summary, 1)

        self.btn_open_loc = PushButton("打开所在位置", proc_card, FIF.FOLDER)
        self.btn_open_loc.setEnabled(False)
        self.btn_open_loc.clicked.connect(self._open_selected_location)
        proc_bar.addWidget(self.btn_open_loc)

        self.btn_copy_cmd = PushButton("复制命令行", proc_card, FIF.DOCUMENT)
        self.btn_copy_cmd.setEnabled(False)
        self.btn_copy_cmd.clicked.connect(self._copy_selected_cmdline)
        proc_bar.addWidget(self.btn_copy_cmd)

        self.btn_kill_proc = PushButton("结束进程", proc_card, FIF.CLOSE)
        self.btn_kill_proc.setEnabled(False)
        self.btn_kill_proc.clicked.connect(self._kill_selected_process)
        proc_bar.addWidget(self.btn_kill_proc)
        proc_lay.addLayout(proc_bar)

        self.proc_table = TableWidget(proc_card)
        self.proc_table.setMinimumHeight(290)
        self.proc_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.proc_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.proc_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.proc_table.setBorderVisible(True)
        self.proc_table.setBorderRadius(8)
        self.proc_table.verticalHeader().setVisible(False)
        self.proc_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.proc_table.customContextMenuRequested.connect(self._on_table_context_menu)
        self.proc_table.itemSelectionChanged.connect(self._on_table_selection_changed)

        self._table_cols = [
            "PID", "进程名", "分类", "运行时", "显存", "共享内存", "分页(估)",
            "GPU%", "3D/计算", "复制", "视频", "内存", "CPU%", "GPU", "内部负载 / 模型",
        ]
        self.proc_table.setColumnCount(len(self._table_cols))
        self.proc_table.setHorizontalHeaderLabels(self._table_cols)
        hdr = self.proc_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setStretchLastSection(True)
        col_widths = [64, 150, 96, 120, 82, 82, 78, 56, 62, 54, 54, 76, 56, 46, 260]
        for ci, cw in enumerate(col_widths):
            self.proc_table.setColumnWidth(ci, cw)
        proc_lay.addWidget(self.proc_table)
        lay.addWidget(proc_card)

        # 5. 选中进程深度检视面板 (Inspector)
        self.inspector_card = SimpleCardWidget(page)
        ins_lay = QVBoxLayout(self.inspector_card)
        ins_lay.setContentsMargins(18, 14, 18, 14)
        ins_lay.setSpacing(10)

        ins_head = QHBoxLayout()
        self.lbl_ins_title = StrongBodyLabel("进程详情检视器（在上方列表点击任意进程查看显存/LLM 拆解）", self.inspector_card)
        ins_head.addWidget(self.lbl_ins_title, 1)
        self.badge_ins_kind = InfoBadge.info("", self.inspector_card)
        self.badge_ins_kind.hide()
        ins_head.addWidget(self.badge_ins_kind)
        ins_lay.addLayout(ins_head)

        self.lbl_ins_metrics = BodyLabel("", self.inspector_card)
        self.lbl_ins_metrics.setWordWrap(True)
        self.lbl_ins_metrics.hide()
        ins_lay.addWidget(self.lbl_ins_metrics)

        self.ins_llm_box = QWidget(self.inspector_card)
        self.ins_llm_box.setStyleSheet("background: transparent;")
        llm_lay = QVBoxLayout(self.ins_llm_box)
        llm_lay.setContentsMargins(0, 0, 0, 0)
        llm_lay.setSpacing(8)

        self.ins_seg_bar = StackedMemoryBarWidget(height=15, parent=self.ins_llm_box)
        llm_lay.addWidget(self.ins_seg_bar)

        self.lbl_ins_seg_legend = CaptionLabel("", self.ins_llm_box)
        self.lbl_ins_seg_legend.setWordWrap(True)
        llm_lay.addWidget(self.lbl_ins_seg_legend)

        self.ins_model_table = TableWidget(self.ins_llm_box)
        self.ins_model_table.setFixedHeight(130)
        self.ins_model_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.ins_model_table.verticalHeader().setVisible(False)
        self.ins_model_table.setColumnCount(10)
        self.ins_model_table.setHorizontalHeaderLabels(
            ["类型", "模型名称", "架构", "参数量", "量化", "层数", "训练上下文", "GPU权重(估)", "识别证据", "文件名"]
        )
        self.ins_model_table.horizontalHeader().setStretchLastSection(True)
        llm_lay.addWidget(self.ins_model_table)

        self.lbl_ins_server = BodyLabel("", self.ins_llm_box)
        self.lbl_ins_server.setWordWrap(True)
        self.lbl_ins_server.hide()
        llm_lay.addWidget(self.lbl_ins_server)

        self.ins_llm_box.hide()
        ins_lay.addWidget(self.ins_llm_box)

        self.lbl_ins_notes = BodyLabel("", self.inspector_card)
        self.lbl_ins_notes.setWordWrap(True)
        self.lbl_ins_notes.hide()
        ins_lay.addWidget(self.lbl_ins_notes)

        self.lbl_ins_cmd = CaptionLabel("", self.inspector_card)
        self.lbl_ins_cmd.setWordWrap(True)
        self.lbl_ins_cmd.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_ins_cmd.hide()
        ins_lay.addWidget(self.lbl_ins_cmd)

        lay.addWidget(self.inspector_card)
        return page

    # ------------------------------ Tab 2: 系统内存与 CPU ------------------------------

    def _build_system_tab(self) -> QWidget:
        page = QWidget(self.stack)
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        sys_card = SimpleCardWidget(page)
        sl = QVBoxLayout(sys_card)
        sl.setContentsMargins(18, 14, 18, 14)
        sl.setSpacing(10)

        head = QHBoxLayout()
        self.lbl_sys_title = StrongBodyLabel("系统物理内存与处理器实时状态", sys_card)
        head.addWidget(self.lbl_sys_title, 1)
        self.lbl_sys_cpu_total = StrongBodyLabel("CPU: --", sys_card)
        head.addWidget(self.lbl_sys_cpu_total)
        sl.addLayout(head)

        ram_row = QHBoxLayout()
        ram_row.setSpacing(10)
        ram_row.addWidget(BodyLabel("物理内存", sys_card))
        self.sys_ram_bar = StackedMemoryBarWidget(height=16, parent=sys_card)
        ram_row.addWidget(self.sys_ram_bar, 1)
        self.lbl_sys_ram_text = StrongBodyLabel("-- / --", sys_card)
        ram_row.addWidget(self.lbl_sys_ram_text)
        sl.addLayout(ram_row)

        self.lbl_sys_sub = CaptionLabel("正在采样系统内存与 CPU...", sys_card)
        self.lbl_sys_sub.setWordWrap(True)
        sl.addWidget(self.lbl_sys_sub)

        sl.addWidget(CaptionLabel("各逻辑线程即时负载热力条", sys_card))
        self.cpu_heatmap = CpuCoreHeatmapBar(sys_card)
        sl.addWidget(self.cpu_heatmap)

        hist_row = QHBoxLayout()
        hist_row.setSpacing(12)
        self.card_hist_cpu = MetricSparklineCard("CPU 60 秒趋势", "#22C55E", sys_card)
        self.card_hist_ram = MetricSparklineCard("物理内存 60 秒趋势", "#3B82F6", sys_card)
        hist_row.addWidget(self.card_hist_cpu, 1)
        hist_row.addWidget(self.card_hist_ram, 1)
        sl.addLayout(hist_row)
        lay.addWidget(sys_card)

        # Top RAM & Top CPU tables
        top_row = QHBoxLayout()
        top_row.setSpacing(14)

        ram_card = SimpleCardWidget(page)
        rl = QVBoxLayout(ram_card)
        rl.setContentsMargins(16, 12, 16, 12)
        rl.setSpacing(8)
        rl.addWidget(StrongBodyLabel("系统内存占用排行 (Top 15)", ram_card))
        self.tbl_top_ram = TableWidget(ram_card)
        self.tbl_top_ram.setMinimumHeight(300)
        self.tbl_top_ram.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_top_ram.verticalHeader().setVisible(False)
        self.tbl_top_ram.setColumnCount(4)
        self.tbl_top_ram.setHorizontalHeaderLabels(["PID", "进程名", "工作集内存", "私有提交"])
        self.tbl_top_ram.horizontalHeader().setStretchLastSection(True)
        rl.addWidget(self.tbl_top_ram)
        top_row.addWidget(ram_card, 1)

        cpu_card = SimpleCardWidget(page)
        cl = QVBoxLayout(cpu_card)
        cl.setContentsMargins(16, 12, 16, 12)
        cl.setSpacing(8)
        cl.addWidget(StrongBodyLabel("CPU 占用排行 (Top 15)", cpu_card))
        self.tbl_top_cpu = TableWidget(cpu_card)
        self.tbl_top_cpu.setMinimumHeight(300)
        self.tbl_top_cpu.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_top_cpu.verticalHeader().setVisible(False)
        self.tbl_top_cpu.setColumnCount(4)
        self.tbl_top_cpu.setHorizontalHeaderLabels(["PID", "进程名", "CPU%", "内存占用"])
        self.tbl_top_cpu.horizontalHeader().setStretchLastSection(True)
        cl.addWidget(self.tbl_top_cpu)
        top_row.addWidget(cpu_card, 1)

        lay.addLayout(top_row)
        return page

    # ------------------------------ Tab 3: 快照、录制与对比 ------------------------------

    def _build_tools_tab(self) -> QWidget:
        page = QWidget(self.stack)
        page.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)

        # Card 1: 快照与报告
        snap_card = SimpleCardWidget(page)
        sl = QVBoxLayout(snap_card)
        sl.setContentsMargins(16, 12, 16, 12)
        sl.setSpacing(10)
        sl.addWidget(StrongBodyLabel("1. 即时快照与中文报告（JSON 格式与上游 CLI 完全兼容）", snap_card))

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        row1.addWidget(CaptionLabel("目标显卡：", snap_card))
        self.combo_tools_gpu = ComboBox(snap_card)
        self.combo_tools_gpu.setMinimumWidth(220)
        self.combo_tools_gpu.addItem("GPU 0", userData=0)
        row1.addWidget(self.combo_tools_gpu)

        btn_preview = PrimaryPushButton("生成当前中文报告", snap_card, FIF.SYNC)
        btn_preview.clicked.connect(self._on_preview_snapshot_report)
        row1.addWidget(btn_preview)

        btn_export_json = PushButton("导出 JSON 快照", snap_card, FIF.SAVE)
        btn_export_json.clicked.connect(self._on_export_snapshot_json)
        row1.addWidget(btn_export_json)

        btn_export_txt = PushButton("导出中文 TXT 报告", snap_card, FIF.DOCUMENT)
        btn_export_txt.clicked.connect(self._on_export_snapshot_txt)
        row1.addWidget(btn_export_txt)

        btn_open_dir = PushButton("打开缓存目录", snap_card, FIF.FOLDER)
        btn_open_dir.clicked.connect(lambda: self._open_dir(_default_output_dir()))
        row1.addWidget(btn_open_dir)
        row1.addStretch(1)
        sl.addLayout(row1)
        lay.addWidget(snap_card)

        # Card 2: 连续录制与汇总
        rec_card = SimpleCardWidget(page)
        rl = QVBoxLayout(rec_card)
        rl.setContentsMargins(16, 12, 16, 12)
        rl.setSpacing(10)
        rl.addWidget(StrongBodyLabel("2. 连续录制 (.jsonl) 与运行汇总分析", rec_card))

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.edit_rec_path = LineEdit(rec_card)
        self.edit_rec_path.setText(str(_default_output_dir() / "gpu_record.jsonl"))
        row2.addWidget(self.edit_rec_path, 1)

        btn_pick_rec = PushButton("浏览...", rec_card, FIF.FOLDER)
        btn_pick_rec.clicked.connect(self._pick_record_file)
        row2.addWidget(btn_pick_rec)

        self.btn_record_toggle = PrimaryPushButton("开始录制", rec_card, FIF.PLAY)
        self.btn_record_toggle.clicked.connect(self._toggle_recording)
        row2.addWidget(self.btn_record_toggle)

        btn_summarize = PushButton("导入 .jsonl 生成中文汇总", rec_card, FIF.HISTORY)
        btn_summarize.clicked.connect(self._on_summarize_jsonl)
        row2.addWidget(btn_summarize)
        rl.addLayout(row2)

        self.lbl_rec_status = CaptionLabel("录制状态：未开始（切到工具箱其他页面时录制仍会在后台持续写入）", rec_card)
        rl.addWidget(self.lbl_rec_status)
        lay.addWidget(rec_card)

        # Card 3: Diff & Compare
        cmp_card = SimpleCardWidget(page)
        cl = QVBoxLayout(cmp_card)
        cl.setContentsMargins(16, 12, 16, 12)
        cl.setSpacing(10)
        cl.addWidget(StrongBodyLabel("3. 快照前后差异 (Diff) 与双录制 A/B 对比", cmp_card))

        row3a = QHBoxLayout()
        row3a.setSpacing(10)
        self.btn_cap_base = PushButton("捕获基准快照 A", cmp_card, FIF.PIN if hasattr(FIF, "PIN") else FIF.SAVE)
        self.btn_cap_base.clicked.connect(self._capture_baseline_snapshot)
        row3a.addWidget(self.btn_cap_base)

        self.btn_cap_diff = PrimaryPushButton("捕获当前快照 B 并立即对比", cmp_card, FIF.SEARCH)
        self.btn_cap_diff.clicked.connect(self._diff_with_current_snapshot)
        row3a.addWidget(self.btn_cap_diff)

        btn_diff_files = PushButton("选择两个 .json 快照文件对比", cmp_card, FIF.DOCUMENT)
        btn_diff_files.clicked.connect(self._diff_two_json_files)
        row3a.addWidget(btn_diff_files)

        self.lbl_baseline_hint = CaptionLabel("尚未捕获基准快照 A（适合在启动游戏/加载模型前后一键对比显存增量）", cmp_card)
        row3a.addWidget(self.lbl_baseline_hint, 1)
        cl.addLayout(row3a)

        row3b = QHBoxLayout()
        row3b.setSpacing(10)
        row3b.addWidget(CaptionLabel("显存阈值(GiB)：", cmp_card))
        self.spin_threshold = DoubleSpinBox(cmp_card)
        self.spin_threshold.setRange(0.0, 256.0)
        self.spin_threshold.setSingleStep(1.0)
        self.spin_threshold.setValue(0.0)
        self.spin_threshold.setToolTip("填 0 表示不统计超阈值时长；例如填 10 可对比两组录制中显存超过 10 GiB 的总耗时")
        row3b.addWidget(self.spin_threshold)

        btn_ab_compare = PushButton("选择两份 .jsonl 进行 A/B 对比", cmp_card, FIF.PIE_SINGLE)
        btn_ab_compare.clicked.connect(self._compare_two_jsonl_files)
        row3b.addWidget(btn_ab_compare)

        btn_copy_out = PushButton("复制结果文本", cmp_card, FIF.SAVE_COPY)
        btn_copy_out.clicked.connect(self._copy_tools_output)
        row3b.addWidget(btn_copy_out)
        row3b.addStretch(1)
        cl.addLayout(row3b)
        lay.addWidget(cmp_card)

        # Output viewer
        out_card = SimpleCardWidget(page)
        ol = QVBoxLayout(out_card)
        ol.setContentsMargins(16, 12, 16, 12)
        ol.setSpacing(6)
        ol.addWidget(CaptionLabel("分析报告输出区", out_card))
        self.tools_output = PlainTextEdit(out_card)
        self.tools_output.setReadOnly(True)
        self.tools_output.setMinimumHeight(280)
        font = QFont("Consolas", 10)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.tools_output.setFont(font)
        self.tools_output.setPlainText("点击上方按钮即可生成中文快照报告、录制汇总或前后差异对比结果。")
        ol.addWidget(self.tools_output)
        lay.addWidget(out_card)

        return page

    # ------------------------------------------------------------------ 生命周期

    def init_data(self) -> None:
        if not self._theme_connected:
            try:
                DM_THEME_SIGNAL.theme_changed.connect(self._on_theme_changed)
                self._theme_connected = True
            except Exception:
                pass
        self._start_worker()

    def on_page_entered(self) -> None:
        super().on_page_entered()
        if self._worker is not None:
            self._worker.set_suspended(False)

    def on_page_left(self) -> None:
        if self._worker is not None and not self._worker.is_recording():
            self._worker.set_suspended(True)

    def cleanup(self) -> None:
        if self._theme_connected:
            try:
                DM_THEME_SIGNAL.theme_changed.disconnect(self._on_theme_changed)
            except Exception:
                pass
            self._theme_connected = False
        if self._worker is not None:
            try:
                if self._worker.is_recording():
                    self._worker.stop_recording()
                self._worker.stop()
                self._worker.wait(2500)
            except Exception:
                pass
            self._worker = None
        super().cleanup()

    def _start_worker(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        iv = float(self.combo_interval.currentData() or 1.0)
        self._worker = GpuPollWorker(interval=iv, parent=self)
        self._worker.sampled.connect(self._on_sampled)
        self._worker.status_changed.connect(self._on_worker_status)
        self._worker.recording_updated.connect(self._on_recording_updated)
        self._worker.start()

    def _on_theme_changed(self, *_args) -> None:
        if self._snapshots:
            self._render_all()

    # ------------------------------------------------------------------ 实时数据渲染

    def _on_sampled(self, snapshots: list, host_sample: object, host_error: str) -> None:
        if not snapshots:
            return
        self._snapshots = snapshots
        self._host_sample = host_sample if isinstance(host_sample, HostSample) else None
        self._host_error = host_error or ""

        if self._host_sample is not None:
            self._host_hist_cpu.append(self._host_sample.cpu_pct)
            ram_pct = (self._host_sample.ram_used / self._host_sample.ram_total * 100.0) if self._host_sample.ram_total else None
            self._host_hist_ram.append(ram_pct)

        for idx, snap in enumerate(snapshots):
            self._record_gpu_history(idx, snap)

        self._sync_gpu_selectors(snapshots)
        self._render_all()

    def _on_worker_status(self, msg: str) -> None:
        if msg:
            self.show_warning("采样提示", msg)

    def _record_gpu_history(self, idx: int, snap: Snapshot) -> None:
        hist = self._gpu_histories.get(idx)
        if hist is None:
            hist = {k: deque(maxlen=60) for k, _, _, _, _ in CHART_SPECS}
            self._gpu_histories[idx] = hist
        nv = snap.nv
        hist["util"].append(nv.util_gpu if nv else None)
        clk = (nv.gfx_clock if nv and nv.source.startswith("AMD ") else nv.sm_clock) if nv else None
        hist["clock"].append(clk)
        vram_pct = (snap.vram_used / snap.vram_total * 100.0) if (snap.vram_used is not None and snap.vram_total) else None
        hist["vram"].append(vram_pct)
        hist["bw"].append(nv.util_mem if nv else None)
        hist["temp"].append(nv.temp if nv else None)
        hist["power"].append(nv.power_w if nv else None)
        hist["enc"].append(nv.enc if nv else None)
        hist["dec"].append(nv.dec if nv else None)

    def _sync_gpu_selectors(self, snapshots: List[Snapshot]) -> None:
        names = [
            f"GPU {i}: {s.adapter.name if s.adapter else (s.nv.name if s.nv else 'Unknown')}"
            for i, s in enumerate(snapshots)
        ]
        if names == self._last_gpu_combo_names:
            return
        self._last_gpu_combo_names = names

        cur_filter = self._gpu_filter
        self.combo_gpu.blockSignals(True)
        self.combo_gpu.clear()
        if len(snapshots) > 1:
            self.combo_gpu.addItem(f"全部显卡 ({len(snapshots)})", userData=-1)
        for i, n in enumerate(names):
            self.combo_gpu.addItem(n, userData=i)
        target_idx = 0
        if len(snapshots) == 1:
            self._gpu_filter = 0
            target_idx = 0
        else:
            for ci in range(self.combo_gpu.count()):
                if self.combo_gpu.itemData(ci) == cur_filter:
                    target_idx = ci
                    break
            else:
                self._gpu_filter = -1
        self.combo_gpu.setCurrentIndex(target_idx)
        self.combo_gpu.blockSignals(False)

        cur_tools = self.combo_tools_gpu.currentData()
        self.combo_tools_gpu.blockSignals(True)
        self.combo_tools_gpu.clear()
        for i, n in enumerate(names):
            self.combo_tools_gpu.addItem(n, userData=i)
        t_idx = next((i for i in range(self.combo_tools_gpu.count()) if self.combo_tools_gpu.itemData(i) == cur_tools), 0)
        self.combo_tools_gpu.setCurrentIndex(t_idx)
        self.combo_tools_gpu.blockSignals(False)

    def _active_snapshot_pairs(self) -> List[Tuple[int, Snapshot]]:
        if not self._snapshots:
            return []
        if self._gpu_filter == -1 or not (0 <= self._gpu_filter < len(self._snapshots)):
            return list(enumerate(self._snapshots))
        return [(self._gpu_filter, self._snapshots[self._gpu_filter])]

    def _render_all(self) -> None:
        if not self._snapshots:
            return
        pairs = self._active_snapshot_pairs()
        self._render_gpu_cards(pairs)
        self._render_charts(pairs)
        self._render_process_table(pairs)
        self._render_inspector()
        self._render_system_tab()

    def _render_gpu_cards(self, pairs: List[Tuple[int, Snapshot]]) -> None:
        # 多卡概览时，如果后方虚拟显示器没有任何进程且无设备遥测，仍保持展示（与原版一致）
        needed = max(1, len(pairs))
        while len(self._gpu_card_pool) < needed:
            card = _GpuDashboardCard(self.tab_live)
            self._gpu_card_pool.append(card)
            self.gpu_cards_layout.addWidget(card)
        for i, card in enumerate(self._gpu_card_pool):
            if i < len(pairs):
                gpu_idx, snap = pairs[i]
                card.show()
                card.update_snapshot(gpu_idx, snap, paused=self._paused, slim=self._slim_mode)
            else:
                card.hide()

    def _render_charts(self, pairs: List[Tuple[int, Snapshot]]) -> None:
        if self._charts_collapsed or not pairs:
            return
        # 选择第一张具备硬件遥测的显卡（或用户单选的显卡）来渲染趋势图
        chart_gpu_idx, chart_snap = pairs[0]
        if self._gpu_filter == -1 and len(pairs) > 1:
            for gi, sn in pairs:
                if sn.nv and sn.nv.source != "Windows WDDM":
                    chart_gpu_idx, chart_snap = gi, sn
                    break

        hist = self._gpu_histories.get(chart_gpu_idx, {})
        nv = chart_snap.nv
        gpu_name = chart_snap.adapter.name if chart_snap.adapter else f"GPU {chart_gpu_idx}"
        self.lbl_charts_title.setText(f"60 秒实时趋势曲线 · GPU {chart_gpu_idx} ({gpu_name})")

        # 确定哪些指标卡片可见
        show_indices = list(range(len(CHART_SPECS))) if self._chart_idx == -1 else [self._chart_idx]
        is_amd = bool(nv and nv.source.startswith("AMD "))
        is_intel = bool(nv and nv.source == "Intel sysfs")
        clock_title = "GFX 核心频率" if is_amd else ("GT 核心频率" if is_intel else "SM 核心频率")

        power_max = max((nv.power_limit_w if nv else None) or 0.0, max((v for v in hist.get("power", ()) if v is not None), default=0.0), 1.0)
        clock_max = max((nv.sm_clock_max if nv else None) or 0.0, max((v for v in hist.get("clock", ()) if v is not None), default=0.0), 1.0)
        self.lbl_charts_note.setText(
            f"近期 60 秒采样 · 空白表示暂无读数 · 功耗量程 0–{power_max:.0f} W · 核心频率量程 0–{clock_max:.0f} MHz"
        )

        # 重排网格使单图模式拉满整行
        for i, card in enumerate(self._chart_cards):
            self.charts_grid.removeWidget(card)
            card.setVisible(i in show_indices)

        cols = 1 if len(show_indices) == 1 else 4
        for pos, idx in enumerate(show_indices):
            key, label, unit, default_max, color = CHART_SPECS[idx]
            if key == "clock":
                label = clock_title
                scale = clock_max
            elif key == "power":
                scale = power_max
            else:
                scale = default_max
            vals = list(hist.get(key, ()))
            cur = vals[-1] if vals else None
            cur_txt = format_metric(cur, ".0f", unit)
            scale_txt = f"量程 0–{scale:.0f}{unit.strip()}"
            self._chart_cards[idx].update_metric(label, vals, scale, cur_txt, scale_txt, color)
            self.charts_grid.addWidget(self._chart_cards[idx], pos // cols, pos % cols)

    def _row_sort_key(self, r: ProcRow):
        e = r.gpu.engines
        k = self._sort_key
        if k == "vram":
            return (-(r.gpu.shown_vram if r.gpu.shown_vram is not None else -1), -r.gpu.gpu_pct, r.pid)
        if k == "shared":
            return (-r.gpu.shared, -(r.gpu.shown_vram or 0), r.pid)
        if k == "gpu_pct":
            return (-r.gpu.gpu_pct, -(r.gpu.shown_vram or 0), r.pid)
        if k == "3d":
            return (-(e.get("3d", 0) + e.get("compute", 0)), -r.gpu.gpu_pct, r.pid)
        if k == "copy":
            return (-e.get("copy", 0), -r.gpu.gpu_pct, r.pid)
        if k == "video":
            return (-(e.get("decode", 0) + e.get("encode", 0) + e.get("video", 0)), -r.gpu.gpu_pct, r.pid)
        if k == "ram":
            return (-(r.ram or 0), -(r.gpu.shown_vram or 0), r.pid)
        if k == "cpu":
            return (-(r.cpu if r.cpu is not None else -1.0), -(r.ram or 0), r.pid)
        if k == "pid":
            return (r.pid, r.name.lower())
        return (r.name.lower(), r.pid)

    def _visible_rows(self, pairs: List[Tuple[int, Snapshot]]) -> List[Tuple[int, Snapshot, ProcRow]]:
        out: List[Tuple[int, Snapshot, ProcRow]] = []
        q = self._search_text.strip().lower()
        for gpu_idx, snap in pairs:
            for r in snap.procs:
                if not self._show_all:
                    active = (
                        not r.gpu.attributed
                        or r.gpu.dedicated >= (32 << 20)
                        or r.gpu.gpu_pct >= 1.0
                        or r.gpu.shared >= (64 << 20)
                        or (r.gpu.wddm_dedicated_usage or 0) >= (32 << 20)
                        or (r.gpu.wddm_shared_usage or 0) >= (64 << 20)
                        or r.gpu.paged_out >= (128 << 20)
                        or bool(r.llm)
                    )
                    if not active:
                        continue
                if q:
                    inside_txt = translate_inside_zh(r)
                    hay = f"{r.pid_label} {r.name} {kind_label_zh(r.kind)} {r.runtime} {inside_txt}".lower()
                    if q not in hay:
                        continue
                out.append((gpu_idx, snap, r))
        out.sort(key=lambda item: self._row_sort_key(item[2]))
        return out

    def _render_process_table(self, pairs: List[Tuple[int, Snapshot]]) -> None:
        items = self._visible_rows(pairs)
        multi_gpu = len(pairs) > 1
        self.proc_table.setColumnHidden(13, not multi_gpu)

        self._row_snapshot_map.clear()
        self._row_obj_map.clear()
        for gi, snap, r in items:
            self._row_snapshot_map[r.key] = snap
            self._row_obj_map[r.key] = r

        total_raw = sum(len(sn.procs) for _, sn in pairs)
        self.lbl_proc_summary.setText(
            f"进程显存与引擎负载列表（显示 {len(items)} / 共 {total_raw} 个）"
        )

        # 保存滚动条和选中键，避免每秒刷新跳动
        vscroll = self.proc_table.verticalScrollBar().value()
        keep_key = self._selected_key

        self.proc_table.blockSignals(True)
        self.proc_table.setRowCount(len(items))

        def _item(text: str, align_right: bool = False, color: Optional[str] = None, bold: bool = False) -> QTableWidgetItem:
            it = QTableWidgetItem(text)
            if align_right:
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            else:
                it.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            if color:
                it.setForeground(QColor(color))
            if bold:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            return it

        def _pct_text(v: Optional[float]) -> Tuple[str, bool]:
            if v is None:
                return ("n/a", False)
            return (f"{v:.0f}" if v >= 0.5 else "", v >= 20.0)

        selected_row_idx = -1
        for row_idx, (gpu_idx, snap, r) in enumerate(items):
            if keep_key and r.key == keep_key:
                selected_row_idx = row_idx
            e = r.gpu.engines
            wddm = has_wddm_counters(snap, r)
            engines = has_engine_counters(snap, r)

            sh_txt = ""
            sh_col: Optional[str] = None
            if wddm and "shared" not in r.gpu.available:
                sh_txt = "n/a"
                sh_col = "#94A3B8"
            elif has_shared_counters(snap, r) and r.gpu.shared >= (1 << 20):
                sh_txt = gb(r.gpu.shared)
                if r.gpu.shared >= (256 << 20) and r.kind in ("LLM", "AI") and snap.shared_is_spill:
                    sh_col = "#EF4444"
                else:
                    sh_col = "#EAB308"

            pg_txt = ""
            if wddm and not r.gpu.paged_available:
                pg_txt = "n/a"
            elif wddm and r.gpu.paged_out >= (1 << 20):
                pg_txt = gb(r.gpu.paged_out)

            gpu_t, gpu_b = _pct_text(r.gpu.gpu_pct if engines else None)
            d3_t, d3_b = _pct_text(e.get("3d", 0.0) + e.get("compute", 0.0) if engines else None)
            cp_t, cp_b = _pct_text(e.get("copy", 0.0) if engines else None)
            vd_t, vd_b = _pct_text(e.get("decode", 0.0) + e.get("encode", 0.0) + e.get("video", 0.0) if engines else None)

            ram_txt = gb(r.ram) if r.ram is not None else "n/a"
            if r.ram is None:
                cpu_txt, cpu_b = "n/a", False
            elif r.cpu is None:
                cpu_txt, cpu_b = "…", False
            else:
                cpu_txt, cpu_b = _pct_text(r.cpu)

            inside_txt = translate_inside_zh(r)
            pid_it = _item(r.pid_label, align_right=True, color="#94A3B8" if r.host else None)
            pid_it.setData(Qt.ItemDataRole.UserRole, r.key)

            cells = [
                pid_it,
                _item(r.name, bold=bool(r.llm)),
                _item(kind_label_zh(r.kind), color=kind_color(r.kind)),
                _item(" ".join(r.detail.runtimes[:3]), color="#94A3B8"),
                _item(vram_label_zh(r.gpu), align_right=True, bold=r.gpu.attributed),
                _item(sh_txt, align_right=True, color=sh_col, bold=(sh_col == "#EF4444")),
                _item(pg_txt, align_right=True, color="#94A3B8"),
                _item(gpu_t, align_right=True, bold=gpu_b),
                _item(d3_t, align_right=True, bold=d3_b),
                _item(cp_t, align_right=True, bold=cp_b),
                _item(vd_t, align_right=True, bold=vd_b),
                _item(ram_txt, align_right=True, color="#94A3B8" if r.ram is None else None),
                _item(cpu_txt, align_right=True, bold=cpu_b),
                _item(str(r.gpu_index if r.gpu_index is not None else gpu_idx), align_right=True),
                _item(inside_txt, color="#D946EF" if r.llm else "#94A3B8"),
            ]
            for ci, cell_item in enumerate(cells):
                self.proc_table.setItem(row_idx, ci, cell_item)

        if selected_row_idx >= 0:
            self.proc_table.selectRow(selected_row_idx)
        elif items and self._selected_key is None:
            # 首次自动高亮占用最高的第一个进程，方便立即可见检视详情
            self._selected_key = items[0][2].key
            self.proc_table.selectRow(0)

        self.proc_table.verticalScrollBar().setValue(vscroll)
        self.proc_table.blockSignals(False)
        self._update_proc_action_buttons()

    def _render_inspector(self) -> None:
        r = self._row_obj_map.get(self._selected_key or "")
        s = self._row_snapshot_map.get(self._selected_key or "")
        if r is None or s is None:
            self.lbl_ins_title.setText("进程详情检视器（在上方列表点击任意进程查看显存/LLM 拆解）")
            self.badge_ins_kind.hide()
            self.lbl_ins_metrics.hide()
            self.ins_llm_box.hide()
            self.lbl_ins_notes.hide()
            self.lbl_ins_cmd.hide()
            return

        gpu_lbl = f" · GPU {r.gpu_index}" if r.gpu_index is not None else ""
        self.lbl_ins_title.setText(f"{r.name} (PID {r.pid_label}){gpu_lbl}")
        self.badge_ins_kind.setText(kind_label_zh(r.kind))
        self.badge_ins_kind.show()

        wddm = has_wddm_counters(s, r)
        sh_str = gb(r.gpu.shared) if has_shared_counters(s, r) else "未知"
        pg_str = gb(r.gpu.paged_out) if wddm and r.gpu.paged_available else "未知"
        eng_str = "  ".join(
            f"{ {'3d':'3D','compute':'计算','copy':'复制','decode':'解码','encode':'编码','video':'视频'}.get(k, k) } {v:.0f}%"
            for k, v in r.gpu.engines.items() if v >= 0.5
        ) or ("空闲" if has_engine_counters(s, r) else "未知")
        rt_str = " ".join(r.detail.runtimes) if r.detail.runtimes else "未检测到典型图形/AI运行库"

        self.lbl_ins_metrics.setText(
            f"专用显存：{vram_label_zh(r.gpu)}   |   共享内存(RAM)：{sh_str}   |   "
            f"分页估算：{pg_str}   |   引擎：{eng_str}   |   运行时：{rt_str}"
        )
        self.lbl_ins_metrics.show()

        notes: List[str] = []
        if wddm and r.gpu.paged_out >= (64 << 20):
            notes.append(
                f"提示：已提交 {gb(r.gpu.committed)} 显存中有 {gb(r.gpu.paged_out)} 当前不在常驻集内（估算未常驻，不等同于已写入硬盘换页）。"
            )
        if r.handy:
            if r.handy.selected_model:
                notes.append(f"Handy 已选模型（仅配置记录）：{r.handy.selected_model}")
            if r.handy.last_event:
                notes.append(f"Handy 最近事件：{r.handy.last_event} {r.handy.last_model or ''} @ {r.handy.last_event_local}")

        v = r.llm
        if v:
            self.ins_llm_box.show()
            budget = (r.gpu.shown_vram or 0)
            total = max(budget, sum(x.bytes for x in v.segments), 1)
            segs = [
                (x.bytes, SEG_COLORS.get(x.kind, "#64748B"), translate_segment_label_zh(x.label, x.kind))
                for x in v.segments
            ]
            self.ins_seg_bar.set_data(segs, float(total))
            legend_txt = "   ".join(
                f"■ {translate_segment_label_zh(x.label, x.kind)}：{gb(x.bytes)}"
                for x in v.segments
            )
            self.lbl_ins_seg_legend.setText(legend_txt or "暂无显存段估算数据")

            self.ins_model_table.setVisible(bool(v.models))
            self.ins_model_table.setRowCount(len(v.models))
            for i, g in enumerate(v.models):
                f = v.files[i] if i < len(v.files) else None
                ev = translate_evidence_zh(f.evidence if f else "")
                vals = [
                    kind_label_zh(v.kind_label(i)),
                    v.label(i),
                    g.arch,
                    g.params_label,
                    g.quant,
                    str(g.n_layers or ""),
                    f"{g.ctx_train:,}" if g.ctx_train else "",
                    gb(g.gpu_weight_bytes()),
                    ev,
                    os.path.basename(g.path),
                ]
                for ci, val in enumerate(vals):
                    self.ins_model_table.setItem(i, ci, QTableWidgetItem(val))

            if v.server:
                sv = v.server
                sv_parts = [f"本地推理服务：{sv.kind} ({sv.url})"]
                if v.server_source == "parent":
                    sv_parts.append("经由父进程 API 上报")
                if sv.n_ctx:
                    sv_parts.append(f"上下文 {sv.n_ctx:,}")
                if sv.sleeping:
                    sv_parts.append("【休眠/已卸载状态】")
                if sv.slots_total is not None:
                    busy = "n/a" if sv.slots_busy is None else str(sv.slots_busy)
                    sv_parts.append(f"槽位 {busy}/{sv.slots_total}")
                if sv.gen_tok_s and sv.kind != "vllm":
                    sv_parts.append(f"生成 {sv.gen_tok_s:.1f} tok/s")
                if sv.prompt_tok_s and sv.kind != "vllm":
                    sv_parts.append(f"提示词 {sv.prompt_tok_s:.0f} tok/s")
                extra_lines = []
                if gauges := translate_server_gauges_zh(sv):
                    extra_lines.append(gauges)
                if rates := translate_vllm_rates_zh(sv):
                    extra_lines.append(rates)
                for m in sv.models[:4]:
                    if sv.kind == "lmstudio":
                        extra_lines.append(f"已加载：{m['name']} {m.get('type') or ''} {m.get('quant') or ''} ctx={m.get('ctx') or '?'}")
                    elif sv.kind in ("vllm", "foundry-local"):
                        extra_lines.append(f"API 模型 ID：{m['name']}")
                self.lbl_ins_server.setText("   ·   ".join(sv_parts) + ("\n" + "\n".join(extra_lines) if extra_lines else ""))
                self.lbl_ins_server.show()
            else:
                self.lbl_ins_server.hide()

            if v.log:
                notes.append("模型加载日志记录（运行时上报，非当前实时驻留证明）：")
                for rec in v.log[:5]:
                    notes.append("  " + translate_log_record_zh(rec, r.detail.create_time))
            for f in v.other_files:
                notes.append(f"关联模型文件：{f.store_name or f.path} ({gb(f.size)}, {translate_evidence_zh(f.evidence)})")
            for n in v.notes:
                notes.append("• " + translate_note_zh(n))
        else:
            self.ins_llm_box.hide()
            ex = EXPLAIN_ZH.get(r.kind, "")
            if ex:
                notes.append(ex)
            for m in r.detail.models:
                notes.append(f"模型文件：{m.store_name or m.path} ({gb(m.size)}, {translate_evidence_zh(m.evidence)})")
            if r.detail.candidates:
                notes.append("未检测到正在映射的模型文件，但应用目录中发现以下候选模型（未确认加载）：")
                for m in r.detail.candidates[:4]:
                    notes.append(f"  · {m.store_name or m.path} ({gb(m.size)})")

        if r.detail.ports:
            notes.append("监听端口：" + ", ".join(map(str, r.detail.ports[:8])))

        if notes:
            self.lbl_ins_notes.setText("\n".join(notes))
            self.lbl_ins_notes.show()
        else:
            self.lbl_ins_notes.hide()

        if r.detail.cmdline:
            redacted = " ".join(redact_cmdline(r.detail.cmdline))[:500]
            self.lbl_ins_cmd.setText(f"命令行：{redacted}")
            self.lbl_ins_cmd.show()
        elif r.detail.access_denied:
            self.lbl_ins_cmd.setText("命令行：受保护系统进程，需以管理员身份运行方可查看详细信息。")
            self.lbl_ins_cmd.show()
        else:
            self.lbl_ins_cmd.hide()

    def _render_system_tab(self) -> None:
        h = self._host_sample
        if h is None:
            if self._host_error:
                self.lbl_sys_sub.setText(f"系统内存/CPU 采样暂不可用：{self._host_error}")
            return
        ram_pct = (h.ram_used / h.ram_total * 100.0) if h.ram_total else 0.0
        self.lbl_sys_cpu_total.setText(f"CPU 总占用：{h.cpu_pct:.1f}%")
        self.lbl_sys_ram_text.setText(f"{gb(h.ram_used)} / {gb(h.ram_total)} ({ram_pct:.0f}%)")
        self.sys_ram_bar.set_data([(h.ram_used, "#3B82F6", "已用物理内存")], float(h.ram_total or 1))
        self.lbl_sys_sub.setText(
            f"可用物理内存：{gb(h.ram_available)}   |   "
            f"虚拟内存 (Commit)：{gb(h.swap_used)} / {gb(h.swap_total)}   |   "
            f"处理器：{h.physical or '?'} 物理核心 / {h.logical} 逻辑线程"
            + (f"   |   {h.denied} 个受保护进程无权限读取" if h.denied else "")
        )
        self.cpu_heatmap.set_cores(h.per_core)
        self.card_hist_cpu.update_metric("CPU 60 秒趋势", self._host_hist_cpu, 100.0, f"{h.cpu_pct:.1f}%", "量程 0–100%")
        self.card_hist_ram.update_metric("物理内存 60 秒趋势", self._host_hist_ram, 100.0, f"{ram_pct:.1f}%", f"总计 {gb(h.ram_total)}")

        top_ram = h.top("rss", 15)
        self.tbl_top_ram.blockSignals(True)
        self.tbl_top_ram.setRowCount(len(top_ram))
        for i, p in enumerate(top_ram):
            self.tbl_top_ram.setItem(i, 0, QTableWidgetItem(str(p.pid)))
            self.tbl_top_ram.setItem(i, 1, QTableWidgetItem(p.name))
            self.tbl_top_ram.setItem(i, 2, QTableWidgetItem(gb(p.rss) if p.rss is not None else "n/a"))
            self.tbl_top_ram.setItem(i, 3, QTableWidgetItem(gb(p.private) if p.private is not None else "n/a"))
        self.tbl_top_ram.blockSignals(False)

        top_cpu = h.top("cpu_pct", 15)
        self.tbl_top_cpu.blockSignals(True)
        self.tbl_top_cpu.setRowCount(len(top_cpu))
        for i, p in enumerate(top_cpu):
            self.tbl_top_cpu.setItem(i, 0, QTableWidgetItem(str(p.pid)))
            self.tbl_top_cpu.setItem(i, 1, QTableWidgetItem(p.name))
            self.tbl_top_cpu.setItem(i, 2, QTableWidgetItem(f"{p.cpu_pct:.1f}%" if p.cpu_pct is not None else "…"))
            self.tbl_top_cpu.setItem(i, 3, QTableWidgetItem(gb(p.rss) if p.rss is not None else "n/a"))
        self.tbl_top_cpu.blockSignals(False)

    # ------------------------------------------------------------------ 交互事件

    def _toggle_pause(self) -> None:
        self._paused = not self._paused
        if self._worker is not None:
            self._worker.set_paused(self._paused)
        self.btn_pause.setText("继续采样" if self._paused else "暂停采样")
        self.btn_pause.setIcon(FIF.PLAY if self._paused else FIF.PAUSE)
        self._render_all()

    def _toggle_slim_mode(self) -> None:
        self._slim_mode = not self._slim_mode
        self.btn_slim.setText("完整模式" if self._slim_mode else "精简模式")
        self._cfg["slim_mode"] = self._slim_mode
        save_ui_settings(self._cfg)
        self._render_all()

    def _open_help_dialog(self) -> None:
        dlg = _HelpDialog(self.window() or self)
        dlg.exec()

    def _on_gpu_filter_changed(self, _idx: int) -> None:
        data = self.combo_gpu.currentData()
        self._gpu_filter = int(data) if data is not None else -1
        self._render_all()

    def _on_interval_changed(self, _idx: int) -> None:
        sec = float(self.combo_interval.currentData() or 1.0)
        self._cfg["interval"] = sec
        save_ui_settings(self._cfg)
        if self._worker is not None:
            self._worker.set_interval(sec)

    def _on_sort_changed(self, _idx: int) -> None:
        key = self.combo_sort.currentData()
        if key:
            self._sort_key = str(key)
            self._render_all()

    def _on_search_changed(self, text: str) -> None:
        self._search_text = text or ""
        if self._snapshots:
            pairs = self._active_snapshot_pairs()
            self._render_process_table(pairs)
            self._render_inspector()

    def _on_show_all_changed(self, checked: bool) -> None:
        self._show_all = bool(checked)
        self._cfg["show_all"] = self._show_all
        save_ui_settings(self._cfg)
        if self._snapshots:
            pairs = self._active_snapshot_pairs()
            self._render_process_table(pairs)
            self._render_inspector()

    def _on_chart_mode_changed(self, _idx: int) -> None:
        val = self.combo_chart_mode.currentData()
        self._chart_idx = int(val) if val is not None else -1
        self._cfg["chart_idx"] = self._chart_idx
        save_ui_settings(self._cfg)
        if self._snapshots:
            self._render_charts(self._active_snapshot_pairs())

    def _toggle_charts_collapsed(self) -> None:
        self._charts_collapsed = not self._charts_collapsed
        self.charts_grid_host.setVisible(not self._charts_collapsed)
        self.btn_toggle_charts.setText("展开图表" if self._charts_collapsed else "收起图表")
        if not self._charts_collapsed and self._snapshots:
            self._render_charts(self._active_snapshot_pairs())

    def _on_table_selection_changed(self) -> None:
        row = self.proc_table.currentRow()
        if row >= 0:
            item = self.proc_table.item(row, 0)
            if item is not None:
                self._selected_key = item.data(Qt.ItemDataRole.UserRole)
        self._update_proc_action_buttons()
        self._render_inspector()

    def _update_proc_action_buttons(self) -> None:
        r = self._row_obj_map.get(self._selected_key or "")
        has_local = bool(r is not None and not r.host)
        self.btn_kill_proc.setEnabled(has_local)
        self.btn_open_loc.setEnabled(bool(has_local and r.detail.exe))
        self.btn_copy_cmd.setEnabled(bool(r is not None and r.detail.cmdline))

    def _on_table_context_menu(self, pos) -> None:
        item = self.proc_table.itemAt(pos)
        if item is not None:
            self.proc_table.selectRow(item.row())
        r = self._row_obj_map.get(self._selected_key or "")
        if r is None:
            return
        menu = RoundMenu(parent=self.proc_table)
        act_loc = Action(FIF.FOLDER, "打开所在目录", self)
        act_loc.setEnabled(bool(not r.host and r.detail.exe))
        act_loc.triggered.connect(self._open_selected_location)
        menu.addAction(act_loc)

        act_cmd = Action(FIF.DOCUMENT, "复制命令行（已脱敏）", self)
        act_cmd.setEnabled(bool(r.detail.cmdline))
        act_cmd.triggered.connect(self._copy_selected_cmdline)
        menu.addAction(act_cmd)

        act_pid = Action(FIF.INFO, f"复制 PID ({r.pid})", self)
        act_pid.triggered.connect(lambda: QApplication.clipboard().setText(str(r.pid)))
        menu.addAction(act_pid)

        menu.addSeparator()
        act_kill = Action(FIF.CLOSE, "结束进程", self)
        act_kill.setEnabled(not r.host)
        act_kill.triggered.connect(self._kill_selected_process)
        menu.addAction(act_kill)

        menu.exec(self.proc_table.viewport().mapToGlobal(pos))

    def _open_selected_location(self) -> None:
        r = self._row_obj_map.get(self._selected_key or "")
        if r is None or not r.detail.exe:
            return
        exe = Path(r.detail.exe)
        if exe.exists():
            subprocess.Popen(["explorer.exe", f"/select,{exe}"])
        elif exe.parent.exists():
            self._open_dir(exe.parent)

    def _copy_selected_cmdline(self) -> None:
        r = self._row_obj_map.get(self._selected_key or "")
        if r is None or not r.detail.cmdline:
            return
        txt = " ".join(redact_cmdline(r.detail.cmdline))
        QApplication.clipboard().setText(txt)
        self.show_success("已复制", "已将脱敏后的启动命令行复制到剪贴板。")

    def _kill_selected_process(self) -> None:
        r = self._row_obj_map.get(self._selected_key or "")
        if r is None or r.host:
            return
        if r.name.lower() in CRITICAL_SYSTEM_PROCS:
            self.show_warning("高危系统进程保护", f"「{r.name}」为 Windows 核心系统进程，已禁止直接终止以免系统崩溃。")
            return
        if not self.confirm_action(
            "确认结束进程",
            f"确定要强制结束进程「{r.name}」(PID {r.pid}) 吗？\n未保存的推理或游戏数据将会丢失。",
            yes_text="强制结束",
            cancel_text="取消",
        ):
            return
        import psutil
        try:
            psutil.Process(r.pid).terminate()
            self.show_success("已发送终止信号", f"进程 {r.name} (PID {r.pid}) 正在退出。")
        except psutil.AccessDenied:
            self.show_error("权限不足", f"无法结束 {r.name} (PID {r.pid})，可能需要更高系统权限。")
        except psutil.NoSuchProcess:
            self.show_info("进程已退出", f"进程 {r.name} (PID {r.pid}) 已不存在。")
        except Exception as exc:
            self.show_error("操作失败", str(exc))

    @staticmethod
    def _open_dir(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))

    # ------------------------------------------------------------------ Tab 3: 快照 / 录制 / 对比

    def _target_tools_snapshot(self) -> Optional[Snapshot]:
        if not self._snapshots:
            return None
        idx = self.combo_tools_gpu.currentData()
        if isinstance(idx, int) and 0 <= idx < len(self._snapshots):
            return self._snapshots[idx]
        return self._snapshots[0]

    def _on_preview_snapshot_report(self) -> None:
        snap = self._target_tools_snapshot()
        if snap is None:
            self.show_warning("暂无数据", "请等待首次显卡采样完成。")
            return
        self.tools_output.setPlainText(format_snapshot_zh(snap, self._host_sample))

    def _on_export_snapshot_json(self) -> None:
        snap = self._target_tools_snapshot()
        if snap is None:
            self.show_warning("暂无数据", "请等待首次显卡采样完成。")
            return
        default_name = str(_default_output_dir() / f"gpu_snapshot_{time.strftime('%Y%m%d_%H%M%S')}.json")
        path, _ = QFileDialog.getSaveFileName(self, "导出 JSON 快照", default_name, "JSON 文件 (*.json)")
        if not path:
            return
        payload = report_mod.to_json_dict(snap, system=self._host_sample, system_error=self._host_error or None)
        Path(path).write_text(json.dumps(payload, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
        self.show_success("导出成功", f"JSON 快照已保存至：{path}")

    def _on_export_snapshot_txt(self) -> None:
        snap = self._target_tools_snapshot()
        if snap is None:
            self.show_warning("暂无数据", "请等待首次显卡采样完成。")
            return
        txt = format_snapshot_zh(snap, self._host_sample)
        self.tools_output.setPlainText(txt)
        default_name = str(_default_output_dir() / f"gpu_report_{time.strftime('%Y%m%d_%H%M%S')}.txt")
        path, _ = QFileDialog.getSaveFileName(self, "导出中文文本报告", default_name, "文本文件 (*.txt)")
        if not path:
            return
        Path(path).write_text(txt, encoding="utf-8")
        self.show_success("导出成功", f"中文报告已保存至：{path}")

    def _pick_record_file(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "选择录制输出文件", self.edit_rec_path.text().strip() or str(_default_output_dir()), "JSONL 录制文件 (*.jsonl)"
        )
        if path:
            self.edit_rec_path.setText(path)

    def _toggle_recording(self) -> None:
        if self._worker is None:
            return
        if self._worker.is_recording():
            path, count = self._worker.stop_recording()
            self.btn_record_toggle.setText("开始录制")
            self.btn_record_toggle.setIcon(FIF.PLAY)
            self.show_success("录制已停止", f"已保存 {count} 个采样点至 {path}")
            return

        target = self.edit_rec_path.text().strip()
        if not target:
            target = str(_default_output_dir() / f"gpu_record_{time.strftime('%Y%m%d_%H%M%S')}.jsonl")
            self.edit_rec_path.setText(target)
        gpu_idx = int(self.combo_tools_gpu.currentData() or 0)
        try:
            self._worker.start_recording(target, gpu_index=gpu_idx)
            self.btn_record_toggle.setText("停止录制")
            self.btn_record_toggle.setIcon(FIF.PAUSE)
        except Exception as exc:
            self.show_error("无法启动录制", str(exc))

    def _on_recording_updated(self, active: bool, count: int, elapsed: float, path: str) -> None:
        if active:
            self.lbl_rec_status.setText(f"正在录制中 · 已写入 {count} 个采样点 · 耗时 {elapsed:.0f} 秒 · 文件：{path}")
        else:
            self.lbl_rec_status.setText(f"录制已结束（共 {count} 个采样点）· 文件：{path}")

    def _on_summarize_jsonl(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择录制文件 (.jsonl)", str(_default_output_dir()), "JSONL 录制文件 (*.jsonl);;所有文件 (*.*)"
        )
        if not path:
            return
        try:
            samples, skipped = summary_mod.load(path)
            if not samples:
                self.show_warning("文件为空", "未在该文件中读取到有效采样点。")
                return
            d = summary_mod.summarize(samples, skipped=skipped)
            self.tools_output.setPlainText(format_summary_zh(d))
            self.show_success("汇总完成", f"已解析 {len(samples)} 个采样点。")
        except Exception as exc:
            self.show_error("解析失败", str(exc))

    def _capture_baseline_snapshot(self) -> None:
        snap = self._target_tools_snapshot()
        if snap is None:
            self.show_warning("暂无数据", "请等待首次显卡采样完成。")
            return
        self._diff_baseline = report_mod.to_json_dict(snap, system=self._host_sample)
        gpu_name = self._diff_baseline.get("gpu") or "GPU"
        self.lbl_baseline_hint.setText(
            f"已捕获基准快照 A：{gpu_name} · {time.strftime('%H:%M:%S')}（已用显存 {gb(snap.vram_used or 0)}）"
        )
        self.show_info("已捕获基准 A", "现在可以启动游戏或加载大模型，再点击「捕获当前快照 B 并立即对比」。")

    def _diff_with_current_snapshot(self) -> None:
        if self._diff_baseline is None:
            self.show_warning("缺少基准快照", "请先点击「捕获基准快照 A」。")
            return
        snap = self._target_tools_snapshot()
        if snap is None:
            return
        after = report_mod.to_json_dict(snap, system=self._host_sample)
        try:
            res = diff_mod.diff(self._diff_baseline, after)
            self.tools_output.setPlainText(format_diff_zh(res))
        except Exception as exc:
            self.show_error("对比失败", str(exc))

    def _diff_two_json_files(self) -> None:
        p1, _ = QFileDialog.getOpenFileName(self, "选择变化前快照 (JSON A)", str(_default_output_dir()), "JSON 文件 (*.json)")
        if not p1:
            return
        p2, _ = QFileDialog.getOpenFileName(self, "选择变化后快照 (JSON B)", str(Path(p1).parent), "JSON 文件 (*.json)")
        if not p2:
            return
        try:
            b = diff_mod.load(p1)
            a = diff_mod.load(p2)
            res = diff_mod.diff(b, a)
            self.tools_output.setPlainText(format_diff_zh(res))
        except Exception as exc:
            self.show_error("快照对比失败", str(exc))

    def _compare_two_jsonl_files(self) -> None:
        p1, _ = QFileDialog.getOpenFileName(self, "选择基线录制文件 (Baseline A)", str(_default_output_dir()), "JSONL 文件 (*.jsonl)")
        if not p1:
            return
        p2, _ = QFileDialog.getOpenFileName(self, "选择候选录制文件 (Candidate B)", str(Path(p1).parent), "JSONL 文件 (*.jsonl)")
        if not p2:
            return
        thr = float(self.spin_threshold.value())
        try:
            res = cmp_mod.compare_paths(p1, p2, threshold_gib=thr if thr > 0 else None)
            self.tools_output.setPlainText(format_compare_zh(res))
        except Exception as exc:
            self.show_error("A/B 对比失败", str(exc))

    def _copy_tools_output(self) -> None:
        txt = self.tools_output.toPlainText()
        if txt:
            QApplication.clipboard().setText(txt)
            self.show_success("已复制", "报告文本已复制到剪贴板。")
