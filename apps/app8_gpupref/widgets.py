# -*- coding: utf-8 -*-
"""
QFluentWidgets 原生复合卡片组件 (App 8: 显卡显存分配助手)
======================================================
严格遵循 DM-Toolbox Win11 Fluent Design 规范：
- 零手写卡片/边框/按钮 QSS，全部基于 qfluentwidgets 原生控件
- 深浅主题自动适配，杜绝硬编码前景/背景色
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon as FIF,
    InfoBadge,
    ProgressBar,
    PushButton,
    SimpleCardWidget,
    StrongBodyLabel,
)

from .core.gpu_probe import GpuDeviceSummary


def format_mb(mb: float) -> str:
    if mb >= 1024.0:
        return f"{mb / 1024.0:.2f} GB"
    return f"{mb:.0f} MB"


class GpuSummaryCard(SimpleCardWidget):
    """单张显卡（独显或核显）实时显存与分流状态概览卡。"""

    quick_action_clicked = Signal()

    def __init__(self, role: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._role = role  # "dgpu" | "igpu"

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)

        # 第一行：显卡名 + 角色徽章
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        default_title = "独立显卡 (检测中...)" if role == "dgpu" else "核显 / 节能显卡 (检测中...)"
        self.lbl_name = StrongBodyLabel(default_title, self)
        top_row.addWidget(self.lbl_name, 1)

        if role == "dgpu":
            self.role_badge = InfoBadge.info("高性能 · 独显", self)
        else:
            self.role_badge = InfoBadge.success("节能 · 核显", self)
        top_row.addWidget(self.role_badge, 0, Qt.AlignmentFlag.AlignRight)
        root.addLayout(top_row)

        # 第二行：核心显存数值 + 硬件遥测
        self.lbl_metrics = BodyLabel("正在读取 Windows WDDM / DXGI 显存计数器...", self)
        root.addWidget(self.lbl_metrics)

        # 第三行：Fluent 原生进度条
        self.vram_bar = ProgressBar(self)
        self.vram_bar.setRange(0, 100)
        self.vram_bar.setValue(0)
        root.addWidget(self.vram_bar)

        # 第四行：诊断徽章 + 快捷操作按钮
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        self.diag_badge_host = QHBoxLayout()
        self.diag_badge_host.setContentsMargins(0, 0, 0, 0)
        self.diag_badge_host.setSpacing(6)
        self._diag_badge: Optional[QWidget] = None
        bottom_row.addLayout(self.diag_badge_host, 0)

        self.lbl_sub = CaptionLabel("", self)
        self.lbl_sub.setWordWrap(True)
        bottom_row.addWidget(self.lbl_sub, 1)

        self.btn_quick = PushButton(FIF.SEND, "迁移独显日常软件", self)
        self.btn_quick.clicked.connect(self.quick_action_clicked)
        self.btn_quick.hide()
        bottom_row.addWidget(self.btn_quick, 0, Qt.AlignmentFlag.AlignRight)

        root.addLayout(bottom_row)

    def _set_diag_badge(self, level: str, text: str) -> None:
        if self._diag_badge is not None:
            self.diag_badge_host.removeWidget(self._diag_badge)
            self._diag_badge.deleteLater()
            self._diag_badge = None
        if not text:
            return
        if level == "success":
            badge = InfoBadge.success(text, self)
        elif level == "warning":
            badge = InfoBadge.warning(text, self)
        elif level == "attension":
            badge = InfoBadge.attension(text, self)
        elif level == "error":
            badge = InfoBadge.error(text, self)
        else:
            badge = InfoBadge.info(text, self)
        self._diag_badge = badge
        self.diag_badge_host.addWidget(badge)

    def update_dgpu(
        self,
        gpu: Optional[GpuDeviceSummary],
        *,
        offload_count: int = 0,
        offload_vram_mb: float = 0.0,
        protected_count: int = 0,
    ) -> None:
        if gpu is None:
            self.lbl_name.setText("未检测到独立显卡")
            self.lbl_metrics.setText("当前系统未枚举到独立物理显卡")
            self.vram_bar.setValue(0)
            self._set_diag_badge("info", "单卡模式")
            self.lbl_sub.setText("游戏与 AI 均在默认显卡运行")
            self.btn_quick.hide()
            return

        self.lbl_name.setText(gpu.name)
        parts = [
            f"显存 {format_mb(gpu.vram_used_mb)} / {format_mb(gpu.vram_total_mb)} ({gpu.vram_pct:.0f}%)",
            f"可用 {format_mb(gpu.vram_free_mb)}",
        ]
        if gpu.temp_c is not None:
            parts.append(f"{gpu.temp_c:.0f}°C")
        if gpu.util_gpu is not None:
            parts.append(f"3D {gpu.util_gpu:.0f}%")
        parts.append(f"{gpu.process_count} 个进程")
        self.lbl_metrics.setText("  ·  ".join(parts))
        self.vram_bar.setValue(int(round(gpu.vram_pct)))

        if offload_count > 0:
            self._set_diag_badge("warning", f"可释放 ~{format_mb(offload_vram_mb)}")
            self.lbl_sub.setText(f"发现 {offload_count} 个日常软件正在占用独显")
            self.btn_quick.setText(f"迁移这 {offload_count} 个软件至核显")
            self.btn_quick.show()
        else:
            self._set_diag_badge("success", "独显纯净")
            extra = f"（已自动保护 {protected_count} 个 AI/游戏进程）" if protected_count > 0 else "无日常软件抢占独显"
            self.lbl_sub.setText(extra)
            self.btn_quick.hide()

    def update_igpu(
        self,
        gpu: Optional[GpuDeviceSummary],
        *,
        igpu_rule_count: int = 0,
        pending_restart_count: int = 0,
    ) -> None:
        if gpu is None:
            self.lbl_name.setText("未检测到独立核显 / 第二显卡")
            self.lbl_metrics.setText("若主板 BIOS 关闭了核显，请先在 BIOS 开启 iGPU Multi-Monitor")
            self.vram_bar.setValue(0)
            self._set_diag_badge("warning", "无双卡环境")
            self.lbl_sub.setText("仍可管理注册表规则，但需开启核显后才能分流")
            self.btn_quick.hide()
            return

        self.lbl_name.setText(gpu.name)
        parts = [
            f"专用 {format_mb(gpu.vram_used_mb)} / {format_mb(gpu.vram_total_mb)}",
            f"共享内存 {format_mb(gpu.shared_used_mb)}",
            f"承载 {gpu.process_count} 个进程",
        ]
        self.lbl_metrics.setText("  ·  ".join(parts))
        # 核显主要吃共享内存，用专用占比展示基础负载
        self.vram_bar.setValue(int(round(gpu.vram_pct)))

        if pending_restart_count > 0:
            self._set_diag_badge("attension", f"{pending_restart_count} 个待重启生效")
            self.lbl_sub.setText(f"已绑定 {igpu_rule_count} 条核显规则 · 重启对应软件后显存立刻释放")
            self.btn_quick.setText("查看待重启进程")
            self.btn_quick.show()
        else:
            self._set_diag_badge("success", f"已绑定 {igpu_rule_count} 条核显规则")
            self.lbl_sub.setText("日常软件分流至核显后仅使用系统共享内存，不消耗独显 VRAM")
            self.btn_quick.hide()
