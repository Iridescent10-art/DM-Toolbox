# -*- coding: utf-8 -*-
"""
App 1 Fluent Page: 全硬件配置大师 (hardware_page)
完整保留 apps.app1_hardware.main_window 全部全层级驱动/注册表硬件模拟、小黑盒拦截、
出厂快照备份与无损还原后端逻辑，以 Win11 原生 Fluent SegmentedWidget + SettingCardGroup 重构视图层。
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Dict, Any, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QStackedWidget, QFileDialog, QSizePolicy
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
APP1_DIR = Path(__file__).resolve().parent
for p in (str(ROOT_DIR), str(APP1_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from qfluentwidgets import (
    FluentIcon as FIF,
    SegmentedWidget,
    SimpleCardWidget,
    HeaderCardWidget,
    SettingCardGroup,
    SwitchSettingCard,
    PrimaryPushButton,
    PushButton,
    ComboBox,
    CheckBox,
    LineEdit,
    StrongBodyLabel,
    BodyLabel,
    CaptionLabel,
    InfoBadge,
    StateToolTip,
    MessageBoxBase,
    SubtitleLabel,
)

from dm_ui_core import DMModulePage, DMStandaloneWindow
from common.fluent_dialogs import FrostedMessageBoxBase
from apps.app1_hardware.main_window import (
    load_config,
    save_config,
    execute_hardware_apply,
    execute_hardware_restore,
    detect_system_gpus,
    get_xiaoheihe_base_dir,
    get_xiaoheihe_index_paths,
    apply_xiaoheihe_hook,
    restore_xiaoheihe_hook,
    CPU_BACKUP_FILE,
    GPU_BACKUP_FILE,
    BOARD_PRODUCT_BACKUP_FILE,
    DISK_BACKUP_FILE,
    DEFAULT_REAL_CPU,
    DEFAULT_REAL_GPU,
    DEFAULT_REAL_BOARD_VENDOR,
    DEFAULT_REAL_BOARD_PRODUCT,
    DEFAULT_REAL_DISK_MODEL,
)


class _TextInputDialog(FrostedMessageBoxBase):
    """Native Fluent input dialog for entering custom hardware model names."""

    def __init__(self, title: str, prompt: str, initial: str = "", parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(title, self)
        self.promptLabel = BodyLabel(prompt, self)
        self.promptLabel.setWordWrap(True)
        self.lineEdit = LineEdit(self)
        self.lineEdit.setText(initial)
        self.lineEdit.setClearButtonEnabled(True)
        self.lineEdit.setMinimumWidth(400)

        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.promptLabel)
        self.viewLayout.addWidget(self.lineEdit)
        self.yesButton.setText("确定")
        self.cancelButton.setText("取消")
        self.widget.setMinimumWidth(460)


class _HardwareOpWorker(QThread):
    """Runs hardware apply / restore / heybox hook operations off the UI thread."""
    finished_op = Signal(bool, str, str)  # ok, msg, op_kind

    def __init__(
        self,
        op_kind: str,
        target: Optional[Dict[str, Any]] = None,
        components: Optional[List[str]] = None,
        heybox_dir: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._op_kind = op_kind
        self._target = dict(target or {})
        self._components = list(components) if components else None
        self._heybox_dir = heybox_dir

    def run(self):
        try:
            if self._op_kind == "apply":
                ok, msg = execute_hardware_apply(self._target, components=self._components)
                self.finished_op.emit(ok, msg, self._op_kind)
            elif self._op_kind == "restore":
                ok, msg = execute_hardware_restore()
                if ok:
                    try:
                        from gpu_restore_repair import repair_gpu_descriptors
                        repair_gpu_descriptors()
                    except Exception:
                        pass
                    try:
                        from heybox_helper_ifEO import remove_ifEO
                        remove_ifEO()
                    except Exception:
                        pass
                self.finished_op.emit(ok, msg, self._op_kind)
            elif self._op_kind == "hook_apply":
                ifeo_msg = apply_xiaoheihe_hook(self._heybox_dir or None) or ""
                detail = f"小黑盒拦截器与前端渲染补丁已更新。{(' ' + ifeo_msg) if ifeo_msg else ''}"
                self.finished_op.emit(True, detail, self._op_kind)
            elif self._op_kind == "hook_restore":
                restore_xiaoheihe_hook(self._heybox_dir or None)
                self.finished_op.emit(True, "已还原小黑盒官方原始文件与拦截设置。", self._op_kind)
            elif self._op_kind == "detect_heybox":
                detected = get_xiaoheihe_base_dir()
                self.finished_op.emit(True, detected, self._op_kind)
            else:
                self.finished_op.emit(False, f"未知操作: {self._op_kind}", self._op_kind)
        except Exception as exc:
            self.finished_op.emit(False, str(exc), self._op_kind)


class HardwareModulePage(DMModulePage):
    """DMModulePage for App 1: Full Hardware Config Master."""

    def __init__(self, parent=None):
        super().__init__(
            page_id="hardware_page",
            title="全硬件配置大师",
            subtitle="CPU / GPU / 显存 / 主板 BIOS / 内存 / 硬盘全层级硬件定制，支持分板块即时生效与出厂无损还原",
            parent=parent,
        )
        self.config: Dict[str, Any] = {}
        self._syncing = False
        self._worker: Optional[_HardwareOpWorker] = None
        self._state_tip: Optional[StateToolTip] = None
        self._sub_pages: Dict[str, QWidget] = {}

    def init_ui(self) -> None:
        # Page header actions (max 2)
        self.btn_restore_all = PushButton("一键还原官方硬件", self.header, FIF.HISTORY)
        self.btn_restore_all.clicked.connect(self._on_restore_clicked)
        self.header.add_action(self.btn_restore_all)

        self.btn_apply_all = PrimaryPushButton("应用全套配置", self.header, FIF.ACCEPT)
        self.btn_apply_all.clicked.connect(self._on_apply_all_clicked)
        self.header.add_action(self.btn_apply_all)

        self.config = load_config()

        # Internal SegmentedWidget navigation
        self.pivot = SegmentedWidget(self.view)
        self.sub_stack = QStackedWidget(self.view)
        self.sub_stack.setContentsMargins(0, 0, 0, 0)

        self._add_sub_tab("overview", "总览", self._build_overview_tab())
        self._add_sub_tab("cpu", "CPU", self._build_cpu_tab())
        self._add_sub_tab("gpu", "GPU 显存", self._build_gpu_tab())
        self._add_sub_tab("board", "主板 BIOS", self._build_board_tab())
        self._add_sub_tab("memory", "内存", self._build_memory_tab())
        self._add_sub_tab("disk", "硬盘", self._build_disk_tab())
        self._add_sub_tab("extras", "小黑盒与防护", self._build_extras_tab())

        self.pivot.currentItemChanged.connect(self._switch_tab)
        self.sub_stack.currentChanged.connect(self._on_sub_stack_changed)
        self._switch_tab("overview")

        self.content_layout.addWidget(self.pivot)
        self.content_layout.addWidget(self.sub_stack, 1)

    def _add_sub_tab(self, route_key: str, text: str, widget: QWidget) -> None:
        widget.setObjectName(f"hw_tab_{route_key}")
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

    # ------------------------------------------------------------------
    # Tab 1: Overview (with per-section quick apply & untruncated tooltips)
    # ------------------------------------------------------------------
    def _build_overview_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(16)

        # CPU Card
        cpu_items = list(self.config["presets"]["cpu"]) + ["自定义 CPU 型号..."]
        curr_cpu = self.config["custom_target"].get("cpu_model", "AMD Ryzen 9 9950X3D2 16-Core Processor")
        card_cpu, self.ov_cpu_combo, self.ov_cpu_val = self._create_overview_card(
            title="处理器 CPU",
            subtitle="修改全部逻辑核心 CentralProcessor 与 ACPI 标识",
            items=cpu_items,
            current=curr_cpu,
            on_change=lambda txt: self._sync_cpu(txt, source=self.ov_cpu_combo),
            on_detail=lambda: self._switch_tab("cpu"),
            on_apply=lambda: self._apply_component("cpu"),
            apply_text="单独生效 CPU",
        )
        grid.addWidget(card_cpu, 0, 0)

        # GPU Card
        gpu_items = list(self.config["presets"]["gpu"]) + ["自定义 GPU 型号..."]
        curr_gpu = self.config["custom_target"].get("gpu_model", "NVIDIA GeForce RTX 5090")
        card_gpu, self.ov_gpu_combo, self.ov_gpu_val = self._create_overview_card(
            title="独立显卡 GPU & 显存",
            subtitle="覆盖 DirectX / DXGI / Control\\Video 与显存显示",
            items=gpu_items,
            current=curr_gpu,
            on_change=lambda txt: self._sync_gpu(txt, source=self.ov_gpu_combo),
            on_detail=lambda: self._switch_tab("gpu"),
            on_apply=lambda: self._apply_component("gpu"),
            apply_text="单独生效显卡",
        )
        grid.addWidget(card_gpu, 0, 1)

        # Board Card
        board_presets = self._get_board_presets()
        curr_board = self._current_board_full_text()
        card_board, self.ov_board_combo, self.ov_board_val = self._create_overview_card(
            title="主板 BIOS 与内存",
            subtitle="修改 BaseBoard / SystemManufacturer 及内存参数",
            items=board_presets + ["自定义主板型号..."],
            current=curr_board,
            on_change=lambda txt: self._on_board_combo_selected(txt, source=self.ov_board_combo),
            on_detail=lambda: self._switch_tab("board"),
            on_apply=lambda: self._apply_component("board"),
            apply_text="单独生效主板",
        )
        grid.addWidget(card_board, 1, 0)

        # Disk Card
        disk_items = list(self.config["presets"]["disk"]) + ["自定义硬盘型号..."]
        curr_disk = self.config["custom_target"].get("disk_model", "Samsung SSD 990 PRO 4TB")
        card_disk, self.ov_disk_combo, self.ov_disk_val = self._create_overview_card(
            title="硬盘存储驱动器",
            subtitle="修改 SCSI / NVMe FriendlyName 与总线通道参数",
            items=disk_items,
            current=curr_disk,
            on_change=lambda txt: self._sync_disk(txt, source=self.ov_disk_combo),
            on_detail=lambda: self._switch_tab("disk"),
            on_apply=lambda: self._apply_component("disk"),
            apply_text="单独生效硬盘",
        )
        grid.addWidget(card_disk, 1, 1)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        # Quick Save & Info strip
        bar_card = SimpleCardWidget(page)
        b_lay = QHBoxLayout(bar_card)
        b_lay.setContentsMargins(18, 14, 18, 14)
        b_lay.setSpacing(12)
        lbl_sync = CaptionLabel(
            "配置自动双向同步至 %APPDATA%/ToolboxMaster/config/app1_hardware/config.json 与 C:\\Users\\Public\\Hardware_Config.json",
            bar_card,
        )
        lbl_sync.setWordWrap(True)
        b_lay.addWidget(lbl_sync, 1)

        btn_save = PushButton("一键保存配置", bar_card, FIF.SAVE)
        btn_save.clicked.connect(self._on_save_config_clicked)
        b_lay.addWidget(btn_save)
        lay.addWidget(bar_card)

        lay.addStretch(1)
        return page

    def _create_overview_card(
        self,
        title: str,
        subtitle: str,
        items: List[str],
        current: str,
        on_change,
        on_detail,
        on_apply,
        apply_text: str,
    ):
        card = SimpleCardWidget(self.sub_stack)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        lay.addWidget(StrongBodyLabel(title, card))
        sub = CaptionLabel(subtitle, card)
        sub.setWordWrap(True)
        lay.addWidget(sub)

        # Full untruncated model preview with hover ToolTip
        val_lbl = BodyLabel(current, card)
        val_lbl.setWordWrap(True)
        val_lbl.setToolTip(current)
        lay.addWidget(val_lbl)

        combo = ComboBox(card)
        combo.addItems(items)
        self._ensure_combo_value(combo, current)
        combo.setToolTip(current)
        combo.currentTextChanged.connect(on_change)
        lay.addWidget(combo)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_single = PrimaryPushButton(apply_text, card, FIF.PLAY)
        btn_single.clicked.connect(on_apply)
        btn_row.addWidget(btn_single)

        btn_detail = PushButton("详细配置", card, FIF.RIGHT_ARROW)
        btn_detail.clicked.connect(on_detail)
        btn_row.addWidget(btn_detail)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

        return card, combo, val_lbl

    # ------------------------------------------------------------------
    # Tab 2: CPU
    # ------------------------------------------------------------------
    def _build_cpu_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        card = HeaderCardWidget(page)
        card.setTitle("处理器 CPU 深度定制")
        col = QVBoxLayout()
        col.setSpacing(12)

        col.addWidget(StrongBodyLabel("目标 CPU 型号", card))
        self.cpu_sub_combo = ComboBox(card)
        self.cpu_sub_combo.addItems(list(self.config["presets"]["cpu"]) + ["自定义 CPU 型号..."])
        curr_cpu = self.config["custom_target"].get("cpu_model", "AMD Ryzen 9 9950X3D2 16-Core Processor")
        self._ensure_combo_value(self.cpu_sub_combo, curr_cpu)
        self.cpu_sub_combo.setToolTip(curr_cpu)
        self.cpu_sub_combo.currentTextChanged.connect(lambda v: self._sync_cpu(v, source=self.cpu_sub_combo))
        col.addWidget(self.cpu_sub_combo)

        col.addWidget(StrongBodyLabel("物理核心数 / 逻辑线程数（留空按型号自动推断）", card))
        cores_row = QHBoxLayout()
        cores_row.setSpacing(12)
        self.cpu_cores_edit = LineEdit(card)
        self.cpu_cores_edit.setPlaceholderText("物理核心数，如 16")
        cur_c = self.config["custom_target"].get("cpu_cores", "")
        self.cpu_cores_edit.setText(str(cur_c) if cur_c else "")
        self.cpu_cores_edit.textChanged.connect(self._save_cpu_cores)

        self.cpu_threads_edit = LineEdit(card)
        self.cpu_threads_edit.setPlaceholderText("逻辑线程数，如 32")
        cur_t = self.config["custom_target"].get("cpu_threads", "")
        self.cpu_threads_edit.setText(str(cur_t) if cur_t else "")
        self.cpu_threads_edit.textChanged.connect(self._save_cpu_cores)

        cores_row.addWidget(BodyLabel("核心:", card))
        cores_row.addWidget(self.cpu_cores_edit, 1)
        cores_row.addWidget(BodyLabel("线程:", card))
        cores_row.addWidget(self.cpu_threads_edit, 1)
        col.addLayout(cores_row)

        real_cpu = self.config["current_hardware"].get("detected_cpu", DEFAULT_REAL_CPU)
        lbl_real = CaptionLabel(f"出厂检测真实物理 CPU：{real_cpu}", card)
        lbl_real.setWordWrap(True)
        lbl_real.setToolTip(real_cpu)
        col.addWidget(lbl_real)

        row_btn = QHBoxLayout()
        btn_apply_cpu = PrimaryPushButton("立即单独生效 CPU 定制", card, FIF.PLAY)
        btn_apply_cpu.clicked.connect(lambda: self._apply_component("cpu"))
        row_btn.addWidget(btn_apply_cpu)
        row_btn.addStretch(1)
        col.addLayout(row_btn)

        card.viewLayout.addLayout(col)
        lay.addWidget(card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 3: GPU & VRAM
    # ------------------------------------------------------------------
    def _build_gpu_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        card = HeaderCardWidget(page)
        card.setTitle("独立显卡 GPU 与显存容量定制")
        col = QVBoxLayout()
        col.setSpacing(12)

        col.addWidget(StrongBodyLabel("目标显卡型号", card))
        self.gpu_sub_combo = ComboBox(card)
        self.gpu_sub_combo.addItems(list(self.config["presets"]["gpu"]) + ["自定义 GPU 型号..."])
        curr_gpu = self.config["custom_target"].get("gpu_model", "NVIDIA GeForce RTX 5090")
        self._ensure_combo_value(self.gpu_sub_combo, curr_gpu)
        self.gpu_sub_combo.setToolTip(curr_gpu)
        self.gpu_sub_combo.currentTextChanged.connect(lambda v: self._sync_gpu(v, source=self.gpu_sub_combo))
        col.addWidget(self.gpu_sub_combo)

        col.addWidget(StrongBodyLabel("目标独立显存容量 (DedicatedVideoMemory)", card))
        self.vram_sub_combo = ComboBox(card)
        self.vram_sub_combo.addItems(list(self.config["presets"]["vram"]) + ["自定义显存容量..."])
        curr_vram = f"{self.config['custom_target'].get('gpu_vram_gb', 32)} GB"
        matched_idx = -1
        for i in range(self.vram_sub_combo.count()):
            if curr_vram in self.vram_sub_combo.itemText(i):
                matched_idx = i
                break
        if matched_idx >= 0:
            self.vram_sub_combo.setCurrentIndex(matched_idx)
        else:
            self._ensure_combo_value(self.vram_sub_combo, curr_vram)
        self.vram_sub_combo.setToolTip(self.vram_sub_combo.currentText())
        self.vram_sub_combo.currentTextChanged.connect(self._on_vram_changed)
        col.addWidget(self.vram_sub_combo)

        lbl_vram_tip = CaptionLabel(
            "安全提示：游玩 3A 大作或使用多帧生成 / DLSS 5 时，建议显存容量不超过真实物理显存，避免游戏超额分配纹理触发 TDR 闪退。",
            card,
        )
        lbl_vram_tip.setWordWrap(True)
        col.addWidget(lbl_vram_tip)

        self._detected_gpus: List[Dict[str, Any]] = []
        self._gpu_checkboxes: List[tuple] = []  # [(CheckBox, gpu_dict), ...]

        real_gpu = self.config["current_hardware"].get("detected_gpu", DEFAULT_REAL_GPU)
        self.lbl_real_gpu = CaptionLabel(f"出厂检测真实物理显卡：{real_gpu}", card)
        self.lbl_real_gpu.setWordWrap(True)
        self.lbl_real_gpu.setToolTip(real_gpu)
        col.addWidget(self.lbl_real_gpu)

        row_btn = QHBoxLayout()
        btn_apply_gpu = PrimaryPushButton("立即单独生效显卡与显存定制", card, FIF.PLAY)
        btn_apply_gpu.clicked.connect(lambda: self._apply_component("gpu"))
        row_btn.addWidget(btn_apply_gpu)
        row_btn.addStretch(1)
        col.addLayout(row_btn)

        card.viewLayout.addLayout(col)
        lay.addWidget(card)

        # Card 2: 目标显卡选择（支持自动识别 / 手动单选 / 多选）
        card_sel = HeaderCardWidget(page)
        card_sel.setTitle("生效目标显卡选择（支持手动单选 / 多选）")
        sel_col = QVBoxLayout()
        sel_col.setSpacing(10)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self.gpu_mode_combo = ComboBox(card_sel)
        self.gpu_mode_combo.addItems([
            "自动识别主独立显卡（推荐，避免误改核显）",
            "手动选择显卡（支持单选 / 多选）",
        ])
        curr_mode = str(self.config["custom_target"].get("target_gpu_mode") or "auto").strip().lower()
        self.gpu_mode_combo.setCurrentIndex(1 if curr_mode == "manual" else 0)
        self.gpu_mode_combo.currentIndexChanged.connect(self._on_gpu_mode_changed)
        mode_row.addWidget(self.gpu_mode_combo, 1)

        btn_sel_discrete = PushButton("仅选独显", card_sel)
        btn_sel_discrete.clicked.connect(self._select_discrete_gpus_only)
        mode_row.addWidget(btn_sel_discrete)

        btn_sel_all = PushButton("全选", card_sel)
        btn_sel_all.clicked.connect(self._select_all_gpus)
        mode_row.addWidget(btn_sel_all)

        btn_refresh_gpus = PushButton("刷新列表", card_sel, FIF.SYNC)
        btn_refresh_gpus.clicked.connect(self._refresh_gpu_selector_list)
        mode_row.addWidget(btn_refresh_gpus)
        sel_col.addLayout(mode_row)

        self.gpu_check_layout = QVBoxLayout()
        self.gpu_check_layout.setContentsMargins(4, 2, 4, 2)
        self.gpu_check_layout.setSpacing(6)
        sel_col.addLayout(self.gpu_check_layout)

        self.lbl_gpu_sel_status = CaptionLabel("", card_sel)
        self.lbl_gpu_sel_status.setWordWrap(True)
        sel_col.addWidget(self.lbl_gpu_sel_status)

        card_sel.viewLayout.addLayout(sel_col)
        lay.addWidget(card_sel)

        self._refresh_gpu_selector_list()
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 4: Motherboard BIOS
    # ------------------------------------------------------------------
    def _build_board_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        card = HeaderCardWidget(page)
        card.setTitle("主板 BIOS 厂商与型号定制")
        col = QVBoxLayout()
        col.setSpacing(12)

        col.addWidget(StrongBodyLabel("主板预设型号快速选择（与总览页双向同步）", card))
        self.board_sub_combo = ComboBox(card)
        self.board_sub_combo.addItems(self._get_board_presets() + ["自定义主板型号..."])
        curr_board = self._current_board_full_text()
        self._ensure_combo_value(self.board_sub_combo, curr_board)
        self.board_sub_combo.setToolTip(curr_board)
        self.board_sub_combo.currentTextChanged.connect(
            lambda v: self._on_board_combo_selected(v, source=self.board_sub_combo)
        )
        col.addWidget(self.board_sub_combo)

        col.addWidget(StrongBodyLabel("主板厂商 (BaseBoardManufacturer / SystemManufacturer)", card))
        self.board_vendor_input = LineEdit(card)
        self.board_vendor_input.setText(self.config["custom_target"].get("motherboard_vendor", "ASUSTeK COMPUTER INC."))
        self.board_vendor_input.textChanged.connect(lambda _: self._on_board_inputs_edited(self.board_vendor_input))
        col.addWidget(self.board_vendor_input)

        col.addWidget(StrongBodyLabel("主板产品型号 (BaseBoardProduct / SystemProductName)", card))
        self.board_product_input = LineEdit(card)
        self.board_product_input.setText(self.config["custom_target"].get("motherboard_product", "ROG CROSSHAIR X870E HERO"))
        self.board_product_input.textChanged.connect(lambda _: self._on_board_inputs_edited(self.board_product_input))
        col.addWidget(self.board_product_input)

        row_btn = QHBoxLayout()
        btn_apply_board = PrimaryPushButton("立即单独生效主板 BIOS 定制", card, FIF.PLAY)
        btn_apply_board.clicked.connect(lambda: self._apply_component("board"))
        row_btn.addWidget(btn_apply_board)
        row_btn.addStretch(1)
        col.addLayout(row_btn)

        card.viewLayout.addLayout(col)
        lay.addWidget(card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 5: Memory
    # ------------------------------------------------------------------
    def _build_memory_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        card = HeaderCardWidget(page)
        card.setTitle("内存 DDR5 品牌、容量与频率定制")
        col = QVBoxLayout()
        col.setSpacing(12)

        col.addWidget(StrongBodyLabel("内存颗粒厂商 / 品牌", card))
        self.mem_vendor_combo = ComboBox(card)
        self.mem_vendor_combo.addItems(list(self.config["presets"]["memory_vendor"]) + ["自定义内存品牌..."])
        curr_mv = self.config["custom_target"].get("memory_vendor", "Corsair")
        self._ensure_combo_value(self.mem_vendor_combo, curr_mv)
        self.mem_vendor_combo.setToolTip(curr_mv)
        self.mem_vendor_combo.currentTextChanged.connect(self._on_mem_vendor_changed)
        col.addWidget(self.mem_vendor_combo)

        col.addWidget(StrongBodyLabel("内存料号 / 型号后缀（留空默认显示 Memory）", card))
        self.mem_part_input = LineEdit(card)
        self.mem_part_input.setPlaceholderText("例如 F5-6000J3038F16GX2-TZ5NR")
        self.mem_part_input.setText(str(self.config["custom_target"].get("memory_part_number", "")))
        self.mem_part_input.textChanged.connect(self._on_mem_part_changed)
        col.addWidget(self.mem_part_input)

        col.addWidget(StrongBodyLabel("内存容量与工作频率", card))
        mem_row = QHBoxLayout()
        mem_row.setSpacing(12)

        self.mem_size_combo = ComboBox(card)
        self.mem_size_combo.addItems(list(self.config["presets"]["memory_size"]) + ["自定义内存容量..."])
        curr_ms = f"{self.config['custom_target'].get('memory_size_gb', 64)} GB"
        idx_ms = next((i for i in range(self.mem_size_combo.count()) if curr_ms in self.mem_size_combo.itemText(i)), -1)
        if idx_ms >= 0:
            self.mem_size_combo.setCurrentIndex(idx_ms)
        else:
            self._ensure_combo_value(self.mem_size_combo, curr_ms)
        self.mem_size_combo.currentTextChanged.connect(self._on_mem_size_changed)

        self.mem_clock_combo = ComboBox(card)
        self.mem_clock_combo.addItems(list(self.config["presets"]["memory_clock"]) + ["自定义工作频率..."])
        curr_mc = f"{self.config['custom_target'].get('memory_clock_mhz', 7200)} MHz"
        self._ensure_combo_value(self.mem_clock_combo, curr_mc)
        self.mem_clock_combo.currentTextChanged.connect(self._on_mem_clock_changed)

        mem_row.addWidget(self.mem_size_combo, 1)
        mem_row.addWidget(self.mem_clock_combo, 1)
        col.addLayout(mem_row)

        row_btn = QHBoxLayout()
        btn_apply_mem = PrimaryPushButton("立即单独生效内存定制", card, FIF.PLAY)
        btn_apply_mem.clicked.connect(lambda: self._apply_component("memory"))
        row_btn.addWidget(btn_apply_mem)
        row_btn.addStretch(1)
        col.addLayout(row_btn)

        card.viewLayout.addLayout(col)
        lay.addWidget(card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 6: Disk
    # ------------------------------------------------------------------
    def _build_disk_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        card = HeaderCardWidget(page)
        card.setTitle("硬盘存储驱动器与 PCIe 通道定制")
        col = QVBoxLayout()
        col.setSpacing(12)

        col.addWidget(StrongBodyLabel("目标硬盘型号 (SCSI / NVMe FriendlyName)", card))
        self.disk_sub_combo = ComboBox(card)
        self.disk_sub_combo.addItems(list(self.config["presets"]["disk"]) + ["自定义硬盘型号..."])
        curr_disk = self.config["custom_target"].get("disk_model", "Samsung SSD 990 PRO 4TB")
        self._ensure_combo_value(self.disk_sub_combo, curr_disk)
        self.disk_sub_combo.setToolTip(curr_disk)
        self.disk_sub_combo.currentTextChanged.connect(lambda v: self._sync_disk(v, source=self.disk_sub_combo))
        col.addWidget(self.disk_sub_combo)

        col.addWidget(StrongBodyLabel("硬盘总线类型与 PCIe 速率 / 通道", card))
        link_row = QHBoxLayout()
        link_row.setSpacing(12)

        self.disk_bus_combo = ComboBox(card)
        for lbl, val in [("Auto（保持真实）", ""), ("NVMe", "NVMe"), ("SATA", "SATA")]:
            self.disk_bus_combo.addItem(lbl, userData=val)
        self.disk_gen_combo = ComboBox(card)
        for lbl, val in [("Auto（保持真实）", 0), ("PCIe 3.0", 3), ("PCIe 4.0", 4), ("PCIe 5.0", 5)]:
            self.disk_gen_combo.addItem(lbl, userData=val)
        self.disk_lanes_combo = ComboBox(card)
        for lbl, val in [("Auto（保持真实）", 0), ("x4", 4), ("x2", 2), ("x1", 1)]:
            self.disk_lanes_combo.addItem(lbl, userData=val)

        for combo, key, default in (
            (self.disk_bus_combo, "disk_bus_type", ""),
            (self.disk_gen_combo, "disk_pcie_gen", 0),
            (self.disk_lanes_combo, "disk_pcie_lanes", 0),
        ):
            cur = self.config["custom_target"].get(key, default)
            idx = combo.findData(cur)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.currentIndexChanged.connect(self._on_disk_link_changed)
            link_row.addWidget(combo, 1)
        col.addLayout(link_row)

        real_disk = self.config["current_hardware"].get("disk_model", DEFAULT_REAL_DISK_MODEL)
        lbl_real = CaptionLabel(f"出厂检测真实物理硬盘：{real_disk}", card)
        lbl_real.setWordWrap(True)
        lbl_real.setToolTip(real_disk)
        col.addWidget(lbl_real)

        row_btn = QHBoxLayout()
        btn_apply_disk = PrimaryPushButton("立即单独生效硬盘定制", card, FIF.PLAY)
        btn_apply_disk.clicked.connect(lambda: self._apply_component("disk"))
        row_btn.addWidget(btn_apply_disk)
        row_btn.addStretch(1)
        col.addLayout(row_btn)

        card.viewLayout.addLayout(col)
        lay.addWidget(card)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 7: Heybox Hook & Startup Protection / Snapshots
    # ------------------------------------------------------------------
    def _build_extras_tab(self) -> QWidget:
        page = QWidget(self.sub_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(16)

        # Heybox Hook Card
        card_hb = HeaderCardWidget(page)
        card_hb.setTitle("小黑盒加速器 / 桌面版硬件检测拦截")
        hb_col = QVBoxLayout()
        hb_col.setSpacing(12)

        desc = BodyLabel(
            "支持跨盘符自动探测小黑盒安装目录，应用硬件定制时自动同步 Electron / IFEO 拦截钩子。",
            card_hb,
        )
        desc.setWordWrap(True)
        hb_col.addWidget(desc)

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        self.heybox_path_input = LineEdit(card_hb)
        self.heybox_path_input.setPlaceholderText("正在探测或点击右侧手动指定小黑盒根目录...")
        saved_hb = self.config.get("custom_heybox_dir") or self.config["custom_target"].get("custom_heybox_dir", "")
        self.heybox_path_input.setText(saved_hb)
        self.heybox_path_input.textChanged.connect(self._on_heybox_path_changed)
        path_row.addWidget(self.heybox_path_input, 1)

        btn_browse = PushButton("浏览路径", card_hb, FIF.FOLDER)
        btn_browse.clicked.connect(self._browse_heybox_path)
        path_row.addWidget(btn_browse)

        btn_detect = PushButton("自动探测", card_hb, FIF.SEARCH)
        btn_detect.clicked.connect(self._redetect_heybox_path)
        path_row.addWidget(btn_detect)
        hb_col.addLayout(path_row)

        self.heybox_status_holder = QHBoxLayout()
        self.heybox_status_holder.setContentsMargins(0, 0, 0, 0)
        self.heybox_status_lbl = CaptionLabel("", card_hb)
        self.heybox_status_lbl.setWordWrap(True)
        hb_col.addLayout(self.heybox_status_holder)
        hb_col.addWidget(self.heybox_status_lbl)

        hb_btns = QHBoxLayout()
        hb_btns.setSpacing(8)
        btn_inj = PrimaryPushButton("刷新注入拦截器", card_hb, FIF.SYNC)
        btn_inj.clicked.connect(lambda: self._run_worker("hook_apply", heybox_dir=self.heybox_path_input.text().strip()))
        hb_btns.addWidget(btn_inj)

        btn_res = PushButton("还原小黑盒官方文件", card_hb, FIF.HISTORY)
        btn_res.clicked.connect(lambda: self._run_worker("hook_restore", heybox_dir=self.heybox_path_input.text().strip()))
        hb_btns.addWidget(btn_res)
        hb_btns.addStretch(1)
        hb_col.addLayout(hb_btns)

        card_hb.viewLayout.addLayout(hb_col)
        lay.addWidget(card_hb)

        # Startup protection & snapshots
        grp = SettingCardGroup("系统防还原与出厂快照", page)
        self.sw_startup = SwitchSettingCard(
            FIF.UPDATE,
            "开机自启静默修复计划任务",
            "防止 Windows 重启后刷新 CentralProcessor 注册表（CPU_Model_Fix_On_Startup）",
            parent=grp,
        )
        self.sw_startup.setChecked(bool(self.config["custom_target"].get("enable_startup_fix", True)))
        self.sw_startup.checkedChanged.connect(self._on_startup_toggled)
        grp.addSettingCard(self.sw_startup)
        lay.addWidget(grp)

        card_snap = HeaderCardWidget(page)
        card_snap.setTitle("官方出厂硬件快照状态")
        self.lbl_snapshots = CaptionLabel("", card_snap)
        self.lbl_snapshots.setWordWrap(True)
        card_snap.viewLayout.addWidget(self.lbl_snapshots)
        lay.addWidget(card_snap)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Data Init & Helpers
    # ------------------------------------------------------------------
    def init_data(self) -> None:
        self._refresh_snapshots_label()
        if not self.heybox_path_input.text().strip():
            self._run_worker("detect_heybox", silent_tip=True)
        else:
            self._update_heybox_status_ui(self.heybox_path_input.text().strip())

    def _get_board_presets(self) -> List[str]:
        board_presets = [f"{b['vendor']} {b['product']}".strip() for b in self.config["presets"]["motherboard"]]
        _maxsun = "MAXSUN MS-Terminator B850BKB WIFI"
        return [_maxsun] + [x for x in board_presets if "B850BKB WIFI" not in x]

    def _current_board_full_text(self) -> str:
        v = self.config["custom_target"].get("motherboard_vendor", "ASUSTeK COMPUTER INC.").strip()
        p = self.config["custom_target"].get("motherboard_product", "ROG CROSSHAIR X870E HERO").strip()
        if v and p.lower().startswith(v.lower()):
            return p
        return f"{v} {p}".strip()

    def _ensure_combo_value(self, combo: ComboBox, text: str, preset_key: Optional[str] = None) -> None:
        if not text:
            return
        text = str(text).strip()
        if combo.findText(text) < 0:
            insert_at = combo.count()
            for i in range(combo.count()):
                if combo.itemText(i).startswith("自定义"):
                    insert_at = i
                    break
            combo.insertItem(insert_at, text)
        combo.setCurrentText(text)
        combo.setToolTip(text)
        if preset_key and preset_key in self.config.get("presets", {}):
            plist = self.config["presets"][preset_key]
            if isinstance(plist, list) and text not in plist:
                plist.append(text)
                save_config(self.config)

    def _prompt_custom_text(self, title: str, prompt: str, initial: str) -> Optional[str]:
        dlg = _TextInputDialog(title, prompt, initial, self.window() or self)
        if dlg.exec():
            val = dlg.lineEdit.text().strip()
            return val if val else None
        return None

    # ------------------------------------------------------------------
    # Two-way Sync Handlers
    # ------------------------------------------------------------------
    def _sync_cpu(self, val: str, source=None) -> None:
        if self._syncing or not val:
            return
        val = val.strip()
        curr = self.config["custom_target"].get("cpu_model", DEFAULT_REAL_CPU)
        if val.startswith("自定义"):
            entered = self._prompt_custom_text("自定义 CPU 处理器型号", "请输入完整的 CPU 型号名称：", curr)
            if not entered:
                self._syncing = True
                self._ensure_combo_value(self.ov_cpu_combo, curr)
                self._ensure_combo_value(self.cpu_sub_combo, curr)
                self._syncing = False
                return
            val = entered

        self._syncing = True
        try:
            self.config["custom_target"]["cpu_model"] = val
            save_config(self.config)
            self._ensure_combo_value(self.ov_cpu_combo, val, preset_key="cpu")
            self._ensure_combo_value(self.cpu_sub_combo, val, preset_key="cpu")
            self.ov_cpu_val.setText(val)
            self.ov_cpu_val.setToolTip(val)
        finally:
            self._syncing = False

    def _sync_gpu(self, val: str, source=None) -> None:
        if self._syncing or not val:
            return
        val = val.strip()
        curr = self.config["custom_target"].get("gpu_model", DEFAULT_REAL_GPU)
        if val.startswith("自定义"):
            entered = self._prompt_custom_text("自定义 GPU 显卡型号", "请输入完整的显卡型号名称：", curr)
            if not entered:
                self._syncing = True
                self._ensure_combo_value(self.ov_gpu_combo, curr)
                self._ensure_combo_value(self.gpu_sub_combo, curr)
                self._syncing = False
                return
            val = entered

        self._syncing = True
        try:
            self.config["custom_target"]["gpu_model"] = val
            save_config(self.config)
            self._ensure_combo_value(self.ov_gpu_combo, val, preset_key="gpu")
            self._ensure_combo_value(self.gpu_sub_combo, val, preset_key="gpu")
            self.ov_gpu_val.setText(val)
            self.ov_gpu_val.setToolTip(val)
        finally:
            self._syncing = False

    # ------------------------------------------------------------------
    # Manual / Multi-GPU Selection Handlers
    # ------------------------------------------------------------------
    @staticmethod
    def _format_gpu_checkbox_label(gpu: Dict[str, Any]) -> str:
        role_map = {"discrete": "独显", "integrated": "核显", "virtual": "虚拟", "unknown": "显卡"}
        tag = role_map.get(gpu.get("role", "unknown"), "显卡")
        parts = [f"[{tag}] {gpu.get('name', '未知显卡')}"]
        if gpu.get("pci_pair"):
            parts.append(gpu["pci_pair"])
        vram = int(gpu.get("vram_bytes") or 0)
        if vram > 0:
            gb = vram / (1024 ** 3)
            parts.append(f"{gb:.0f} GB" if gb >= 1.5 else f"{gb:.1f} GB")
        return "  ·  ".join(parts)

    @staticmethod
    def _gpu_selection_payload(gpu: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "pci_pair": gpu.get("pci_pair", ""),
            "pnp_id": gpu.get("pnp_id", ""),
            "name": gpu.get("name", ""),
            "vendor_id": int(gpu.get("vendor_id") or 0),
            "device_id": int(gpu.get("device_id") or 0),
            "class_subkey": gpu.get("class_subkey", ""),
        }

    def _is_gpu_in_saved_selections(self, gpu: Dict[str, Any], saved: List[Any]) -> bool:
        g_pnp = str(gpu.get("pnp_id") or "").upper()
        g_pair = str(gpu.get("pci_pair") or "").upper()
        g_name = str(gpu.get("name") or "").strip().lower()
        for item in saved:
            if isinstance(item, str):
                u = item.upper()
                if (g_pnp and u == g_pnp) or (g_pair and g_pair in u):
                    return True
            elif isinstance(item, dict):
                s_pnp = str(item.get("pnp_id") or "").upper()
                s_pair = str(item.get("pci_pair") or "").upper()
                s_name = str(item.get("name") or "").strip().lower()
                if (s_pnp and g_pnp and s_pnp == g_pnp) or (s_pair and g_pair and s_pair == g_pair) or (s_name and g_name and s_name == g_name):
                    return True
        return False

    def _refresh_gpu_selector_list(self) -> None:
        while self.gpu_check_layout.count():
            item = self.gpu_check_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._gpu_checkboxes = []

        try:
            self._detected_gpus = detect_system_gpus(include_virtual=False)
        except Exception:
            self._detected_gpus = []

        if self._detected_gpus:
            names_txt = " / ".join(g["name"] for g in self._detected_gpus)
            self.lbl_real_gpu.setText(f"本机检测物理显卡：{names_txt}")
            self.lbl_real_gpu.setToolTip(names_txt)

        ct = self.config.get("custom_target", {})
        mode = str(ct.get("target_gpu_mode") or "auto").strip().lower()
        saved_sels = ct.get("target_gpu_selections") or []

        self._syncing = True
        try:
            self.gpu_mode_combo.setCurrentIndex(1 if mode == "manual" else 0)
            if not self._detected_gpus:
                empty_lbl = CaptionLabel("未检测到物理 PCI 显卡，应用时将按自动规则匹配。", self.gpu_mode_combo.parentWidget())
                self.gpu_check_layout.addWidget(empty_lbl)
            else:
                for idx, gpu in enumerate(self._detected_gpus):
                    cb = CheckBox(self._format_gpu_checkbox_label(gpu), self.gpu_mode_combo.parentWidget())
                    cb.setToolTip(gpu.get("pnp_id") or gpu.get("pci_pair") or gpu.get("name", ""))
                    if mode == "manual" and saved_sels:
                        checked = self._is_gpu_in_saved_selections(gpu, saved_sels)
                    else:
                        checked = (idx == 0)
                    cb.setChecked(checked)
                    cb.stateChanged.connect(self._on_gpu_checkbox_toggled)
                    self.gpu_check_layout.addWidget(cb)
                    self._gpu_checkboxes.append((cb, gpu))
        finally:
            self._syncing = False
        self._update_gpu_sel_status_label()

    def _save_gpu_selection_state(self, mode: str) -> None:
        ct = self.config.setdefault("custom_target", {})
        ct["target_gpu_mode"] = mode
        selected_payloads = [self._gpu_selection_payload(g) for cb, g in self._gpu_checkboxes if cb.isChecked()]
        if mode == "manual":
            ct["target_gpu_selections"] = selected_payloads
            ct["target_gpu_instance_paths"] = [p["pnp_id"] for p in selected_payloads if p.get("pnp_id")]
            if selected_payloads and selected_payloads[0].get("pnp_id"):
                ct["target_gpu_instance_path"] = selected_payloads[0]["pnp_id"]
        else:
            ct["target_gpu_selections"] = []
            ct["target_gpu_instance_paths"] = []
            if self._detected_gpus and self._detected_gpus[0].get("pnp_id"):
                ct["target_gpu_instance_path"] = self._detected_gpus[0]["pnp_id"]
        save_config(self.config)
        self._update_gpu_sel_status_label()

    def _update_gpu_sel_status_label(self) -> None:
        mode = "manual" if self.gpu_mode_combo.currentIndex() == 1 else "auto"
        checked_gpus = [g for cb, g in self._gpu_checkboxes if cb.isChecked()]
        if mode == "auto":
            if self._detected_gpus:
                top = self._detected_gpus[0]
                self.lbl_gpu_sel_status.setText(
                    f"当前模式：自动识别主独显 · 将自动锁定「{top['name']}」（点击上方勾选框可直接切换为手动单选 / 多选）。"
                )
            else:
                self.lbl_gpu_sel_status.setText("当前模式：自动识别主独显。")
        else:
            if not checked_gpus:
                self.lbl_gpu_sel_status.setText("当前模式：手动选择 · 尚未勾选任何显卡（应用时将自动回退到主独显）。")
            elif len(checked_gpus) == 1:
                self.lbl_gpu_sel_status.setText(f"当前模式：手动单选 · 仅修改「{checked_gpus[0]['name']}」。")
            else:
                names = "、".join(g["name"] for g in checked_gpus)
                self.lbl_gpu_sel_status.setText(f"当前模式：手动多选（共 {len(checked_gpus)} 张）· 将同时修改：{names}。")

    def _on_gpu_mode_changed(self, index: int) -> None:
        if self._syncing:
            return
        mode = "manual" if index == 1 else "auto"
        if mode == "auto" and self._gpu_checkboxes:
            self._syncing = True
            try:
                for i, (cb, _) in enumerate(self._gpu_checkboxes):
                    cb.setChecked(i == 0)
            finally:
                self._syncing = False
        self._save_gpu_selection_state(mode)

    def _on_gpu_checkbox_toggled(self, _state: int) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            self.gpu_mode_combo.setCurrentIndex(1)
        finally:
            self._syncing = False
        self._save_gpu_selection_state("manual")

    def _select_all_gpus(self) -> None:
        if not self._gpu_checkboxes:
            return
        self._syncing = True
        try:
            self.gpu_mode_combo.setCurrentIndex(1)
            for cb, _ in self._gpu_checkboxes:
                cb.setChecked(True)
        finally:
            self._syncing = False
        self._save_gpu_selection_state("manual")

    def _select_discrete_gpus_only(self) -> None:
        if not self._gpu_checkboxes:
            return
        has_discrete = any(g.get("role") == "discrete" for _, g in self._gpu_checkboxes)
        self._syncing = True
        try:
            self.gpu_mode_combo.setCurrentIndex(1)
            for i, (cb, g) in enumerate(self._gpu_checkboxes):
                cb.setChecked(g.get("role") == "discrete" if has_discrete else (i == 0))
        finally:
            self._syncing = False
        self._save_gpu_selection_state("manual")

    def _sync_disk(self, val: str, source=None) -> None:
        if self._syncing or not val:
            return
        val = val.strip()
        curr = self.config["custom_target"].get("disk_model", DEFAULT_REAL_DISK_MODEL)
        if val.startswith("自定义"):
            entered = self._prompt_custom_text("自定义固态硬盘型号", "请输入完整的硬盘型号名称：", curr)
            if not entered:
                self._syncing = True
                self._ensure_combo_value(self.ov_disk_combo, curr)
                self._ensure_combo_value(self.disk_sub_combo, curr)
                self._syncing = False
                return
            val = entered

        self._syncing = True
        try:
            self.config["custom_target"]["disk_model"] = val
            save_config(self.config)
            self._ensure_combo_value(self.ov_disk_combo, val, preset_key="disk")
            self._ensure_combo_value(self.disk_sub_combo, val, preset_key="disk")
            self.ov_disk_val.setText(val)
            self.ov_disk_val.setToolTip(val)
        finally:
            self._syncing = False

    def _on_board_combo_selected(self, text: str, source=None) -> None:
        if self._syncing or not text:
            return
        text = text.strip()
        curr = self._current_board_full_text()
        if text.startswith("自定义"):
            entered = self._prompt_custom_text(
                "自定义主板厂商与型号",
                "格式如：ASUSTeK COMPUTER INC. ROG MAXIMUS Z790 HERO",
                curr,
            )
            if not entered:
                self._syncing = True
                self._ensure_combo_value(self.ov_board_combo, curr)
                self._ensure_combo_value(self.board_sub_combo, curr)
                self._syncing = False
                return
            text = entered

        for b in self.config["presets"]["motherboard"]:
            if f"{b['vendor']} {b['product']}".strip() == text:
                self._sync_board(b["vendor"], b["product"])
                return
        parts = text.split(" ", 1)
        v, p = (parts[0], parts[1]) if len(parts) == 2 else ("", text)
        if not any(b.get("vendor") == v and b.get("product") == p for b in self.config["presets"]["motherboard"]):
            self.config["presets"]["motherboard"].append({"vendor": v, "product": p})
        self._sync_board(v, p)

    def _on_board_inputs_edited(self, source=None) -> None:
        if self._syncing:
            return
        self._sync_board(self.board_vendor_input.text().strip(), self.board_product_input.text().strip(), source=source)

    def _sync_board(self, vendor: str, product: str, source=None) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            self.config["custom_target"]["motherboard_vendor"] = vendor
            self.config["custom_target"]["motherboard_product"] = product
            save_config(self.config)
            full_text = product if (vendor and product.lower().startswith(vendor.lower())) else f"{vendor} {product}".strip()
            self._ensure_combo_value(self.ov_board_combo, full_text)
            self._ensure_combo_value(self.board_sub_combo, full_text)
            self.ov_board_val.setText(full_text)
            self.ov_board_val.setToolTip(full_text)
            if source is not self.board_vendor_input:
                self.board_vendor_input.blockSignals(True)
                self.board_vendor_input.setText(vendor)
                self.board_vendor_input.blockSignals(False)
            if source is not self.board_product_input:
                self.board_product_input.blockSignals(True)
                self.board_product_input.setText(product)
                self.board_product_input.blockSignals(False)
        finally:
            self._syncing = False

    def _save_cpu_cores(self, *_) -> None:
        def _num(s: str) -> Optional[int]:
            m = re.search(r"\d+", str(s or ""))
            return int(m.group(0)) if m else None
        c = _num(self.cpu_cores_edit.text())
        t = _num(self.cpu_threads_edit.text())
        if c is not None:
            self.config["custom_target"]["cpu_cores"] = c
        else:
            self.config["custom_target"].pop("cpu_cores", None)
        if t is not None:
            self.config["custom_target"]["cpu_threads"] = t
        else:
            self.config["custom_target"].pop("cpu_threads", None)
        save_config(self.config)

    def _on_vram_changed(self, text: str) -> None:
        if not text:
            return
        curr = self.config["custom_target"].get("gpu_vram_gb", 24)
        if text.startswith("自定义"):
            entered = self._prompt_custom_text("自定义独立显存容量", "请输入显存大小 (单位 GB，如 16 / 24 / 32)：", str(curr))
            if entered:
                m = re.search(r"(\d+)", entered)
                gb = int(m.group(1)) if m else curr
                val_str = f"{gb} GB"
                self.vram_sub_combo.blockSignals(True)
                self._ensure_combo_value(self.vram_sub_combo, val_str, preset_key="vram")
                self.vram_sub_combo.blockSignals(False)
                self.config["custom_target"]["gpu_vram_gb"] = gb
                save_config(self.config)
            else:
                self.vram_sub_combo.blockSignals(True)
                self._ensure_combo_value(self.vram_sub_combo, f"{curr} GB")
                self.vram_sub_combo.blockSignals(False)
            return
        m = re.search(r"(\d+)\s*GB", text)
        if m:
            self.config["custom_target"]["gpu_vram_gb"] = int(m.group(1))
            save_config(self.config)
            self.vram_sub_combo.setToolTip(text)

    def _on_mem_vendor_changed(self, text: str) -> None:
        if not text:
            return
        curr = self.config["custom_target"].get("memory_vendor", "Corsair")
        if text.startswith("自定义"):
            entered = self._prompt_custom_text("自定义内存品牌", "请输入内存品牌或颗粒厂商：", curr)
            if entered:
                self.mem_vendor_combo.blockSignals(True)
                self._ensure_combo_value(self.mem_vendor_combo, entered, preset_key="memory_vendor")
                self.mem_vendor_combo.blockSignals(False)
                self.config["custom_target"]["memory_vendor"] = entered
                save_config(self.config)
            else:
                self.mem_vendor_combo.blockSignals(True)
                self._ensure_combo_value(self.mem_vendor_combo, curr)
                self.mem_vendor_combo.blockSignals(False)
            return
        self.config["custom_target"]["memory_vendor"] = text
        save_config(self.config)

    def _on_mem_part_changed(self, text: str) -> None:
        v = text.strip()
        if v:
            self.config["custom_target"]["memory_part_number"] = v
        else:
            self.config["custom_target"].pop("memory_part_number", None)
        save_config(self.config)

    def _on_mem_size_changed(self, text: str) -> None:
        if not text:
            return
        curr = self.config["custom_target"].get("memory_size_gb", 64)
        if text.startswith("自定义"):
            entered = self._prompt_custom_text("自定义内存容量", "请输入容量 (GB，支持小数如 96 / 127.5)：", str(curr))
            if entered:
                m = re.search(r"(\d+(?:\.\d+)?)", entered)
                gb = float(m.group(1)) if m else float(curr)
                gb_v = int(gb) if gb.is_integer() else gb
                val_str = f"{gb_v} GB"
                self.mem_size_combo.blockSignals(True)
                self._ensure_combo_value(self.mem_size_combo, val_str, preset_key="memory_size")
                self.mem_size_combo.blockSignals(False)
                self.config["custom_target"]["memory_size_gb"] = gb_v
                save_config(self.config)
            else:
                self.mem_size_combo.blockSignals(True)
                self._ensure_combo_value(self.mem_size_combo, f"{curr} GB")
                self.mem_size_combo.blockSignals(False)
            return
        m = re.search(r"(\d+(?:\.\d+)?)\s*GB", text)
        if m:
            gb = float(m.group(1))
            self.config["custom_target"]["memory_size_gb"] = int(gb) if gb.is_integer() else gb
            save_config(self.config)

    def _on_mem_clock_changed(self, text: str) -> None:
        if not text:
            return
        curr = self.config["custom_target"].get("memory_clock_mhz", 7200)
        if text.startswith("自定义"):
            entered = self._prompt_custom_text("自定义内存频率", "请输入内存工作频率 (MHz，如 8000)：", str(curr))
            if entered:
                m = re.search(r"(\d+)", entered)
                mhz = int(m.group(1)) if m else curr
                val_str = f"{mhz} MHz"
                self.mem_clock_combo.blockSignals(True)
                self._ensure_combo_value(self.mem_clock_combo, val_str, preset_key="memory_clock")
                self.mem_clock_combo.blockSignals(False)
                self.config["custom_target"]["memory_clock_mhz"] = mhz
                save_config(self.config)
            else:
                self.mem_clock_combo.blockSignals(True)
                self._ensure_combo_value(self.mem_clock_combo, f"{curr} MHz")
                self.mem_clock_combo.blockSignals(False)
            return
        m = re.search(r"(\d+)", text)
        if m:
            self.config["custom_target"]["memory_clock_mhz"] = int(m.group(1))
            save_config(self.config)

    def _on_disk_link_changed(self, *_) -> None:
        self.config["custom_target"]["disk_bus_type"] = self.disk_bus_combo.currentData() or ""
        self.config["custom_target"]["disk_pcie_gen"] = int(self.disk_gen_combo.currentData() or 0)
        self.config["custom_target"]["disk_pcie_lanes"] = int(self.disk_lanes_combo.currentData() or 0)
        save_config(self.config)

    def _on_startup_toggled(self, checked: bool) -> None:
        self.config["custom_target"]["enable_startup_fix"] = bool(checked)
        save_config(self.config)

    def _on_heybox_path_changed(self, text: str) -> None:
        p = text.strip()
        self.config["custom_heybox_dir"] = p
        self.config["custom_target"]["custom_heybox_dir"] = p
        save_config(self.config)
        self._update_heybox_status_ui(p)

    def _browse_heybox_path(self) -> None:
        curr = self.heybox_path_input.text().strip()
        if not curr or not os.path.exists(curr):
            curr = "C:\\"
        selected = QFileDialog.getExistingDirectory(self, "选择小黑盒安装根目录", curr)
        if selected:
            self.heybox_path_input.setText(os.path.normpath(selected))

    def _redetect_heybox_path(self) -> None:
        self.config.pop("custom_heybox_dir", None)
        self.config.get("custom_target", {}).pop("custom_heybox_dir", None)
        save_config(self.config)
        self._run_worker("detect_heybox", silent_tip=False)

    def _update_heybox_status_ui(self, p: str) -> None:
        while self.heybox_status_holder.count():
            item = self.heybox_status_holder.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        if not p or not os.path.exists(p):
            self.heybox_status_holder.addWidget(InfoBadge.warning("未定位到目录", self.view))
            self.heybox_status_holder.addStretch(1)
            self.heybox_status_lbl.setText("提示：指定目录不存在，可点击「浏览路径」或「自动探测」。")
            return
        has_exe = os.path.exists(os.path.join(p, "heyboxacc.exe"))
        has_res = os.path.exists(os.path.join(p, "resources"))
        has_desktop = os.path.isdir(os.path.join(p, "versions")) or os.path.exists(os.path.join(p, "小黑盒.exe"))
        idx_paths = get_xiaoheihe_index_paths(p)
        ifeo_txt = ""
        try:
            from heybox_helper_ifEO import ifEO_status
            ifeo_txt = f"  |  桌面版 IFEO 拦截：{ifEO_status()}"
        except Exception:
            pass
        if has_exe or has_res or has_desktop or idx_paths:
            self.heybox_status_holder.addWidget(InfoBadge.success(f"路径有效 · {len(idx_paths)} 个拦截入口", self.view))
            self.heybox_status_holder.addStretch(1)
            self.heybox_status_lbl.setText(f"已识别小黑盒核心目录：{p}{ifeo_txt}")
        else:
            self.heybox_status_holder.addWidget(InfoBadge.error("目录不匹配", self.view))
            self.heybox_status_holder.addStretch(1)
            self.heybox_status_lbl.setText("警告：该目录下未找到 heyboxacc.exe / resources / versions。")

    def _refresh_snapshots_label(self) -> None:
        lines = [
            f"CPU 快照：{'已备份' if os.path.exists(CPU_BACKUP_FILE) else '未备份'} ({CPU_BACKUP_FILE})",
            f"显卡快照：{'已备份' if os.path.exists(GPU_BACKUP_FILE) else '未备份'} ({GPU_BACKUP_FILE})",
            f"主板快照：{'已备份' if os.path.exists(BOARD_PRODUCT_BACKUP_FILE) else '未备份'} ({BOARD_PRODUCT_BACKUP_FILE})",
            f"硬盘快照：{'已备份' if os.path.exists(DISK_BACKUP_FILE) else '未备份'} ({DISK_BACKUP_FILE})",
        ]
        self.lbl_snapshots.setText("\n".join(lines))

    # ------------------------------------------------------------------
    # Apply / Restore / Save Actions (Background QThread)
    # ------------------------------------------------------------------
    def _on_save_config_clicked(self) -> None:
        save_config(self.config)
        self.show_success("配置已保存", "自定义硬件配置已同步写入 AppData 与公共配置目录。")

    def _on_apply_all_clicked(self) -> None:
        save_config(self.config)
        self._run_worker("apply", target=self.config["custom_target"], components=None, title="正在应用全套硬件配置")

    def _apply_component(self, comp_key: str) -> None:
        names = {"cpu": "CPU 处理器", "gpu": "显卡与显存", "board": "主板 BIOS", "memory": "内存", "disk": "硬盘存储"}
        save_config(self.config)
        self._run_worker(
            "apply",
            target=self.config["custom_target"],
            components=[comp_key],
            title=f"正在单独生效 {names.get(comp_key, comp_key)}",
        )

    def _on_restore_clicked(self) -> None:
        if not self.confirm_action(
            title="确认一键还原官方真实硬件",
            content="确定要从出厂快照恢复真实 CPU / GPU / 显存 / 主板 / 硬盘标识，并移除所有小黑盒拦截器与开机任务吗？",
            yes_text="立即还原",
            cancel_text="取消",
        ):
            return
        self._run_worker("restore", title="正在还原官方真实硬件")

    def _run_worker(
        self,
        op_kind: str,
        target: Optional[Dict[str, Any]] = None,
        components: Optional[List[str]] = None,
        heybox_dir: str = "",
        title: str = "正在执行操作",
        silent_tip: bool = False,
    ) -> None:
        if self._worker is not None and self._worker.isRunning():
            self.show_info("操作进行中", "请等待当前硬件任务完成后再试。")
            return
        if not silent_tip:
            self._close_state_tip()
            self._state_tip = StateToolTip(title, "正在执行底层注册表与驱动同步，请稍候...", self.window() or self)
            self._state_tip.move(self._state_tip.getSuitablePos())
            self._state_tip.show()
            self.btn_apply_all.setEnabled(False)
            self.btn_restore_all.setEnabled(False)

        self._worker = _HardwareOpWorker(op_kind, target=target, components=components, heybox_dir=heybox_dir, parent=self)
        self._worker.finished_op.connect(self._on_worker_done)
        self._worker.start()

    def _on_worker_done(self, ok: bool, msg: str, op_kind: str) -> None:
        self.btn_apply_all.setEnabled(True)
        self.btn_restore_all.setEnabled(True)
        if self._state_tip is not None:
            self._state_tip.setTitle("执行完成" if ok else "执行提示")
            self._state_tip.setContent(msg)
            self._state_tip.setState(True)
            self._state_tip = None

        if op_kind == "detect_heybox":
            if msg:
                self.heybox_path_input.setText(msg)
                self._update_heybox_status_ui(msg)
            return

        if op_kind == "restore" and ok:
            self.config = load_config()
            ct = self.config.get("custom_target", {})
            self._sync_cpu(ct.get("cpu_model", DEFAULT_REAL_CPU))
            self._sync_gpu(ct.get("gpu_model", DEFAULT_REAL_GPU))
            self._sync_board(
                ct.get("motherboard_vendor", DEFAULT_REAL_BOARD_VENDOR),
                ct.get("motherboard_product", DEFAULT_REAL_BOARD_PRODUCT),
            )
            self._sync_disk(ct.get("disk_model", DEFAULT_REAL_DISK_MODEL))
            self.cpu_cores_edit.setText("")
            self.cpu_threads_edit.setText("")
            self._refresh_gpu_selector_list()

        self._refresh_snapshots_label()
        if ok:
            self.show_success("操作成功", msg)
        else:
            self.show_warning("操作提示", msg)

    def _close_state_tip(self) -> None:
        if self._state_tip is not None:
            try:
                self._state_tip.close()
            except Exception:
                pass
            self._state_tip = None

    def cleanup(self) -> None:
        self._close_state_tip()
        if self._worker is not None and self._worker.isRunning():
            try:
                self._worker.quit()
                self._worker.wait(2000)
            except Exception:
                pass
        super().cleanup()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    page = HardwareModulePage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - 全硬件配置大师",
        nav_icon=FIF.ROBOT,
        nav_text="全硬件配置大师",
    )
    win.show()
    sys.exit(app.exec())
