# -*- coding: utf-8 -*-
"""
GPU 任务管理器专属 Fluent 自绘可视化控件
========================================
1. StackedMemoryBarWidget: 多段堆叠显存 / 内存占用进度条 (支持悬停明细)
2. MetricSparklineCard: 60 秒历史趋势折线图卡片 (支持深浅色自适应与空值断点)
3. CpuCoreHeatmapBar: 逻辑核心即时负载色块条
"""

from __future__ import annotations

from typing import Iterable, List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from qfluentwidgets import (
    CaptionLabel,
    SimpleCardWidget,
    StrongBodyLabel,
    isDarkTheme,
)


class StackedMemoryBarWidget(QWidget):
    """平滑圆角横向多段堆叠条，用于显存分类占比与 LLM 权重/KV 拆分可视化。"""

    def __init__(self, height: int = 16, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._segments: List[Tuple[float, str, str]] = []
        self._total: float = 1.0
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_data(self, segments: Sequence[Tuple[float, str, str]], total: float) -> None:
        """segments: [(value_bytes, hex_color, label_text), ...]"""
        self._segments = [(max(0.0, float(v)), str(c), str(lbl)) for v, c, lbl in segments if v and v > 0]
        self._total = max(float(total or 0.0), sum(v for v, _, _ in self._segments), 1.0)
        tip_lines = [f"{lbl}: {self._fmt_bytes(v)}" for v, _, lbl in self._segments]
        self.setToolTip("\n".join(tip_lines) if tip_lines else "暂无显存分段数据")
        self.update()

    @staticmethod
    def _fmt_bytes(n: float) -> str:
        if n >= (1 << 30):
            return f"{n / (1 << 30):.2f} GB"
        return f"{n / (1 << 20):.0f} MB"

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if w <= 2 or h <= 2:
            return

        dark = isDarkTheme()
        track_color = QColor(255, 255, 255, 22) if dark else QColor(15, 23, 42, 20)
        border_color = QColor(255, 255, 255, 32) if dark else QColor(15, 23, 42, 28)

        radius = min(h / 2.0, 6.0)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track_color)
        p.drawPath(clip_path)

        p.save()
        p.setClipPath(clip_path)
        x = 0.0
        for val, hex_col, _ in self._segments:
            seg_w = (val / self._total) * w
            if seg_w < 1.5:
                continue
            p.setBrush(QColor(hex_col))
            p.drawRect(QRectF(x, 0.0, seg_w, h))
            x += seg_w
        p.restore()

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(border_color, 1.0))
        p.drawPath(clip_path)


class _SparklineCanvas(QWidget):
    """内部 60 点折线与渐变填充画布。"""

    def __init__(self, color_hex: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._values: List[Optional[float]] = []
        self._max_scale: float = 100.0
        self._color = QColor(color_hex)
        self.setMinimumHeight(44)
        self.setMaximumHeight(54)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_series(self, values: Iterable[Optional[float]], max_scale: float, color_hex: Optional[str] = None) -> None:
        self._values = list(values)[-60:]
        self._max_scale = max(float(max_scale or 1.0), 1e-6)
        if color_hex:
            self._color = QColor(color_hex)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if w <= 4 or h <= 4:
            return

        dark = isDarkTheme()
        grid_col = QColor(255, 255, 255, 18) if dark else QColor(15, 23, 42, 16)
        bg_col = QColor(255, 255, 255, 8) if dark else QColor(15, 23, 42, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg_col)
        p.drawRoundedRect(QRectF(0, 0, w, h), 6, 6)

        # 中线辅助虚线
        p.setPen(QPen(grid_col, 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(2, h * 0.5), QPointF(w - 2, h * 0.5))

        if not self._values:
            return

        n = len(self._values)
        max_pts = max(60, n)
        pad_x = 3.0
        pad_y = 4.0
        usable_w = max(1.0, w - pad_x * 2)
        usable_h = max(1.0, h - pad_y * 2)

        # 右对齐最新采样点
        start_slot = max_pts - n

        def pt_at(slot_idx: int, v: float) -> QPointF:
            x = pad_x + (slot_idx / max(1, max_pts - 1)) * usable_w
            ratio = max(0.0, min(1.0, float(v) / self._max_scale))
            y = pad_y + (1.0 - ratio) * usable_h
            return QPointF(x, y)

        runs: List[List[QPointF]] = []
        cur: List[QPointF] = []
        for idx, val in enumerate(self._values):
            if val is None:
                if cur:
                    runs.append(cur)
                    cur = []
            else:
                cur.append(pt_at(start_slot + idx, val))
        if cur:
            runs.append(cur)

        pen = QPen(self._color, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        for seg in runs:
            if len(seg) == 1:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self._color)
                p.drawEllipse(seg[0], 2.2, 2.2)
                continue

            line_path = QPainterPath(seg[0])
            for pt in seg[1:]:
                line_path.lineTo(pt)

            fill_path = QPainterPath(line_path)
            fill_path.lineTo(QPointF(seg[-1].x(), h - 1.0))
            fill_path.lineTo(QPointF(seg[0].x(), h - 1.0))
            fill_path.closeSubpath()

            grad = QLinearGradient(0, pad_y, 0, h)
            c_top = QColor(self._color)
            c_top.setAlpha(85 if dark else 70)
            c_bot = QColor(self._color)
            c_bot.setAlpha(5)
            grad.setColorAt(0.0, c_top)
            grad.setColorAt(1.0, c_bot)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawPath(fill_path)

            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(pen)
            p.drawPath(line_path)


class _ColorDot(QWidget):
    def __init__(self, color_hex: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._color = QColor(color_hex)
        self.setFixedSize(10, 10)

    def set_color(self, color_hex: str) -> None:
        self._color = QColor(color_hex)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(1, 1, 8, 8)


class MetricSparklineCard(SimpleCardWidget):
    """带标题、当前读数、量程标注与 60s 折线画布的紧凑 Fluent 卡片。"""

    def __init__(self, title: str, color_hex: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMinimumHeight(104)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        self._dot = _ColorDot(color_hex, self)
        top.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignVCenter)

        self.lbl_title = CaptionLabel(title, self)
        top.addWidget(self.lbl_title, 1)

        self.lbl_value = StrongBodyLabel("--", self)
        top.addWidget(self.lbl_value, 0, Qt.AlignmentFlag.AlignRight)
        lay.addLayout(top)

        self.canvas = _SparklineCanvas(color_hex, self)
        lay.addWidget(self.canvas)

        self.lbl_scale = CaptionLabel("", self)
        lay.addWidget(self.lbl_scale)

    def update_metric(
        self,
        title: str,
        values: Iterable[Optional[float]],
        max_scale: float,
        current_text: str,
        scale_text: str = "",
        color_hex: Optional[str] = None,
    ) -> None:
        self.lbl_title.setText(title)
        self.lbl_value.setText(current_text)
        self.lbl_scale.setText(scale_text)
        if color_hex:
            self._dot.set_color(color_hex)
        self.canvas.set_series(values, max_scale, color_hex=color_hex)


class CpuCoreHeatmapBar(QWidget):
    """逻辑核心即时占用条形热图（绿色 <60%，琥珀 60~89%，红色 >=90%）。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cores: List[float] = []
        self.setFixedHeight(26)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_cores(self, per_core: Sequence[float]) -> None:
        self._cores = [max(0.0, min(100.0, float(v))) for v in per_core]
        if self._cores:
            tip = "  ".join(f"T{i}:{v:.0f}%" for i, v in enumerate(self._cores[:32]))
            if len(self._cores) > 32:
                tip += f" … (共 {len(self._cores)} 线程)"
            self.setToolTip(tip)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if not self._cores or w <= 4:
            return

        n = len(self._cores)
        gap = 3.0 if n <= 24 else 2.0
        cell_w = max(3.0, (w - gap * (n - 1)) / n)
        dark = isDarkTheme()
        track_bg = QColor(255, 255, 255, 22) if dark else QColor(15, 23, 42, 18)

        for i, v in enumerate(self._cores):
            x = i * (cell_w + gap)
            if x + cell_w > w + 0.5:
                break
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track_bg)
            p.drawRoundedRect(QRectF(x, 0, cell_w, h), 2.5, 2.5)

            fill_h = max(2.0, (v / 100.0) * h) if v > 0.5 else 2.0
            col = QColor("#EF4444" if v >= 90 else "#F59E0B" if v >= 60 else "#22C55E")
            p.setBrush(col)
            p.drawRoundedRect(QRectF(x, h - fill_h, cell_w, fill_h), 2.5, 2.5)
