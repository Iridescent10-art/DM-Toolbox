# -*- coding: utf-8 -*-
"""
DLSS Swapper WinUI 3 / Fluent 2 Design System & Monochrome Vector Icon Engine.
==============================================================================
Derived directly from beeradmoore/dlss-swapper's WinUI 3 XAML architecture:
  - src/App.xaml          : BackgroundLevel0/1/2 (#202020 / #272727 / #323232 dark,
                            #F3F3F3 / #FFFFFF / #EFEFEF light)
  - src/MainWindow.xaml   : NavigationView (PaneDisplayMode="LeftCompact", 48px
                            expandable to 200px with 3px left accent indicator pill)
  - src/Pages/GameGridPage.xaml : Icon-over-label AppBarButton command bar + MenuFlyout
  - Zero Emoji policy     : Every UI icon is crisp 1.5px stroke monochrome vector geometry
                            rendered cleanly via QPainter at arbitrary DPI.
"""

from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Signal
)
from PySide6.QtGui import (
    QColor, QFont, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap
)
from PySide6.QtWidgets import (
    QApplication, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget
)


# =========================================================================
# 1. Exact DLSS Swapper WinUI 3 Theme Tokens (from src/App.xaml)
# =========================================================================
FLUENT_DARK: Dict[str, str] = {
    "bg0": "#202020",            # Window / NavRail background (BackgroundLevel0)
    "bg1": "#272727",            # Primary content surface / Cards (BackgroundLevel1)
    "bg2": "#323232",            # Elevated inputs / buttons (BackgroundLevel2)
    "hover": "#2D2D2D",          # ButtonHoverBackgroundColor
    "pressed": "#292929",        # ButtonPressedBackgroundColor
    "border": "#363636",         # Subtle WinUI card stroke
    "border_strong": "#454545",  # Control border
    "divider": "rgba(255, 255, 255, 0.08)",
    "text": "#FFFFFF",           # Primary foreground
    "text_sub": "#B3B3B3",       # Secondary foreground
    "text_muted": "#7A7A7A",     # Muted / disabled
    "accent": "#60CDFF",         # WinUI 3 Dark Accent (DLSS Swapper indicator pill)
    "accent_solid": "#0078D4",   # Solid primary button fill
    "accent_hover": "#198CE6",
    "accent_text": "#000000",
    "success": "#6CCB5F",
    "warning": "#FCE100",
    "danger": "#FF99A4",
    "danger_bg": "rgba(239, 68, 68, 0.14)",
    "danger_fg": "#F87171",
}

FLUENT_LIGHT: Dict[str, str] = {
    "bg0": "#F3F3F3",            # Window / NavRail background
    "bg1": "#FFFFFF",            # Primary content surface / Cards
    "bg2": "#F6F6F6",            # Elevated inputs / buttons
    "hover": "#EAEAEA",
    "pressed": "#E0E0E0",
    "border": "#E3E3E3",
    "border_strong": "#D1D1D1",
    "divider": "rgba(0, 0, 0, 0.08)",
    "text": "#1A1A1A",
    "text_sub": "#5C5C5C",
    "text_muted": "#8A8A8A",
    "accent": "#0067C0",         # WinUI 3 Light Accent
    "accent_solid": "#0067C0",
    "accent_hover": "#1975C5",
    "accent_text": "#FFFFFF",
    "success": "#0F7B0F",
    "warning": "#9D5D00",
    "danger": "#C42B1C",
    "danger_bg": "rgba(196, 43, 28, 0.09)",
    "danger_fg": "#C42B1C",
}


def fluent_palette(is_dark: bool) -> Dict[str, str]:
    return FLUENT_DARK if is_dark else FLUENT_LIGHT


_LEADING_EMOJI_RE = re.compile(
    r"^[\s\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u25CF\u25CB\u2605\u2606]+(?:\s+)?"
)


def strip_leading_emoji(text: str) -> str:
    """Remove decorative leading emoji glyphs so controls use crisp vector QIcons instead."""
    return _LEADING_EMOJI_RE.sub("", text or "").strip()


# =========================================================================
# 2. Crisp Monochrome Fluent Vector Icon Engine (24x24 viewBox)
# =========================================================================
_ICON_CACHE: Dict[Tuple[str, str, int, float], QIcon] = {}


def _draw_glyph(p: QPainter, name: str, color: QColor, sz: int, stroke: float = 1.65) -> None:
    """Draw clean Fluent/Lucide-grade 24x24 geometric vector icons scaled to `sz`."""
    s = sz / 24.0
    p.save()
    p.scale(s, s)
    pen = QPen(color, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name == "menu":
        for y in (6.5, 12.0, 17.5):
            p.drawLine(QPointF(4, y), QPointF(20, y))

    elif name == "gamepad":
        body = QPainterPath()
        body.addRoundedRect(QRectF(2.5, 6.5, 19, 11), 5.2, 5.2)
        p.drawPath(body)
        # D-pad left
        p.drawLine(QPointF(6.5, 12), QPointF(10.5, 12))
        p.drawLine(QPointF(8.5, 10), QPointF(8.5, 14))
        # Action dots right
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(15.2, 13.2), 1.1, 1.1)
        p.drawEllipse(QPointF(17.6, 10.8), 1.1, 1.1)

    elif name == "home":
        path = QPainterPath()
        path.moveTo(3.5, 10.5)
        path.lineTo(12, 3.5)
        path.lineTo(20.5, 10.5)
        p.drawPath(path)
        p.drawLine(QPointF(5.5, 9.5), QPointF(5.5, 19.5))
        p.drawLine(QPointF(18.5, 9.5), QPointF(18.5, 19.5))
        p.drawLine(QPointF(5.5, 19.5), QPointF(18.5, 19.5))
        p.drawRect(QRectF(9.8, 13.5, 4.4, 6.0))

    elif name == "library":
        p.drawLine(QPointF(5, 4.5), QPointF(5, 19.5))
        p.drawLine(QPointF(9.5, 4.5), QPointF(9.5, 19.5))
        p.drawLine(QPointF(14, 5), QPointF(18.5, 19.2))

    elif name == "settings":
        p.drawEllipse(QPointF(12, 12), 3.3, 3.3)
        p.drawEllipse(QPointF(12, 12), 7.4, 7.4)
        for i in range(8):
            ang = math.radians(i * 45)
            p.drawLine(
                QPointF(12 + math.cos(ang) * 7.4, 12 + math.sin(ang) * 7.4),
                QPointF(12 + math.cos(ang) * 9.8, 12 + math.sin(ang) * 9.8),
            )

    elif name == "sliders":
        for y, knob_x in ((6.5, 9.0), (12.0, 15.5), (17.5, 10.5)):
            p.drawLine(QPointF(3.5, y), QPointF(knob_x - 2.2, y))
            p.drawLine(QPointF(knob_x + 2.2, y), QPointF(20.5, y))
            p.drawEllipse(QPointF(knob_x, y), 2.1, 2.1)

    elif name == "add":
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.drawLine(QPointF(5, 12), QPointF(19, 12))

    elif name == "minus":
        p.drawLine(QPointF(5, 12), QPointF(19, 12))

    elif name == "refresh":
        p.drawArc(QRectF(4.5, 4.5, 15, 15), 35 * 16, 295 * 16)
        p.drawLine(QPointF(18.5, 5.0), QPointF(19.0, 9.5))
        p.drawLine(QPointF(14.8, 9.0), QPointF(19.0, 9.5))

    elif name == "filter":
        path = QPainterPath()
        path.moveTo(3.5, 5.5)
        path.lineTo(20.5, 5.5)
        path.lineTo(14.0, 13.0)
        path.lineTo(14.0, 19.0)
        path.lineTo(10.0, 17.0)
        path.lineTo(10.0, 13.0)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "grid":
        for x in (4.5, 13.5):
            for y in (4.5, 13.5):
                p.drawRoundedRect(QRectF(x, y, 6.0, 6.0), 1.4, 1.4)

    elif name == "list":
        for y in (6.5, 12.0, 17.5):
            p.drawLine(QPointF(8.5, y), QPointF(20, y))
            p.drawEllipse(QPointF(4.8, y), 0.9, 0.9)

    elif name == "search":
        p.drawEllipse(QPointF(10.5, 10.5), 6.2, 6.2)
        p.drawLine(QPointF(15.2, 15.2), QPointF(20.0, 20.0))

    elif name == "process" or name == "monitor":
        p.drawRoundedRect(QRectF(3, 4.5, 18, 12), 2.0, 2.0)
        p.drawLine(QPointF(8.5, 20), QPointF(15.5, 20))
        p.drawLine(QPointF(12, 16.5), QPointF(12, 20))

    elif name == "cpu":
        p.drawRoundedRect(QRectF(6, 6, 12, 12), 2.0, 2.0)
        p.drawRect(QRectF(9.5, 9.5, 5, 5))
        for pos in (9, 15):
            p.drawLine(QPointF(pos, 3), QPointF(pos, 6))
            p.drawLine(QPointF(pos, 18), QPointF(pos, 21))
            p.drawLine(QPointF(3, pos), QPointF(6, pos))
            p.drawLine(QPointF(18, pos), QPointF(21, pos))

    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3, 6.5)
        path.lineTo(9.5, 6.5)
        path.lineTo(11.5, 8.8)
        path.lineTo(21, 8.8)
        path.lineTo(21, 18.5)
        path.lineTo(3, 18.5)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "copy":
        p.drawRoundedRect(QRectF(8.5, 8.5, 11.5, 11.5), 1.8, 1.8)
        path = QPainterPath()
        path.moveTo(6.5, 15.5)
        path.lineTo(4.5, 15.5)
        path.lineTo(4.5, 4.5)
        path.lineTo(15.5, 4.5)
        path.lineTo(15.5, 6.5)
        p.drawPath(path)

    elif name == "play":
        path = QPainterPath()
        path.moveTo(7, 5)
        path.lineTo(19, 12)
        path.lineTo(7, 19)
        path.closeSubpath()
        p.drawPath(path)

    elif name in ("star", "star_filled"):
        pts = []
        for i in range(10):
            r = 8.8 if i % 2 == 0 else 4.0
            ang = math.radians(i * 36 - 90)
            pts.append(QPointF(12 + r * math.cos(ang), 12 + r * math.sin(ang)))
        path = QPainterPath()
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        path.closeSubpath()
        if name == "star_filled":
            p.setBrush(color)
        p.drawPath(path)

    elif name in ("eye", "eye_off"):
        path = QPainterPath()
        path.moveTo(2.5, 12)
        path.quadTo(12, 4.5, 21.5, 12)
        path.quadTo(12, 19.5, 2.5, 12)
        p.drawPath(path)
        p.drawEllipse(QPointF(12, 12), 2.8, 2.8)
        if name == "eye_off":
            p.drawLine(QPointF(4, 4), QPointF(20, 20))

    elif name == "external_link":
        p.drawLine(QPointF(14, 4.5), QPointF(19.5, 4.5))
        p.drawLine(QPointF(19.5, 4.5), QPointF(19.5, 10))
        p.drawLine(QPointF(10.5, 13.5), QPointF(19.5, 4.5))
        path = QPainterPath()
        path.moveTo(11, 6.5)
        path.lineTo(5, 6.5)
        path.lineTo(5, 19)
        path.lineTo(17.5, 19)
        path.lineTo(17.5, 13)
        p.drawPath(path)

    elif name == "bolt":
        path = QPainterPath()
        path.moveTo(13.5, 3)
        path.lineTo(5.5, 13.5)
        path.lineTo(12, 13.5)
        path.lineTo(10.5, 21)
        path.lineTo(18.5, 10.5)
        path.lineTo(12, 10.5)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "sparkles":
        for cx, cy, r in ((11, 12, 6.5), (18.5, 6, 2.8)):
            path = QPainterPath()
            path.moveTo(cx, cy - r)
            path.quadTo(cx, cy, cx + r, cy)
            path.quadTo(cx, cy, cx, cy + r)
            path.quadTo(cx, cy, cx - r, cy)
            path.quadTo(cx, cy, cx, cy - r)
            p.drawPath(path)

    elif name == "cloud":
        path = QPainterPath()
        path.moveTo(6.5, 18)
        path.lineTo(17.5, 18)
        path.cubicTo(20.5, 18, 21.5, 13.5, 18, 12.5)
        path.cubicTo(17.8, 7.5, 11, 6.2, 8.8, 10.2)
        path.cubicTo(4.5, 10.5, 3.5, 18, 6.5, 18)
        p.drawPath(path)

    elif name == "download":
        p.drawLine(QPointF(12, 4), QPointF(12, 15.5))
        p.drawLine(QPointF(7.5, 11.5), QPointF(12, 16))
        p.drawLine(QPointF(16.5, 11.5), QPointF(12, 16))
        p.drawLine(QPointF(4.5, 19.5), QPointF(19.5, 19.5))

    elif name == "shield":
        path = QPainterPath()
        path.moveTo(12, 3.2)
        path.lineTo(19.5, 6.2)
        path.lineTo(19.5, 12.0)
        path.cubicTo(19.5, 16.5, 15.5, 19.5, 12, 21)
        path.cubicTo(8.5, 19.5, 4.5, 16.5, 4.5, 12.0)
        path.lineTo(4.5, 6.2)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "wrench":
        p.drawLine(QPointF(6, 18), QPointF(14.5, 9.5))
        p.drawArc(QRectF(12.5, 3.5, 7.5, 7.5), -60 * 16, 250 * 16)
        p.drawEllipse(QPointF(5.5, 18.5), 1.6, 1.6)

    elif name == "trash":
        p.drawLine(QPointF(4.5, 6.5), QPointF(19.5, 6.5))
        p.drawLine(QPointF(9, 6.5), QPointF(9, 4.2))
        p.drawLine(QPointF(15, 6.5), QPointF(15, 4.2))
        p.drawLine(QPointF(9, 4.2), QPointF(15, 4.2))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 13.5), 1.5, 1.5)
        p.drawLine(QPointF(10, 10), QPointF(10, 16.5))
        p.drawLine(QPointF(14, 10), QPointF(14, 16.5))

    elif name == "rotate_ccw":
        p.drawArc(QRectF(4.5, 4.5, 15, 15), 145 * 16, -295 * 16)
        p.drawLine(QPointF(5.5, 5.0), QPointF(5.0, 9.5))
        p.drawLine(QPointF(9.2, 9.0), QPointF(5.0, 9.5))

    elif name == "image" or name == "wallpaper":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17, 15), 2.0, 2.0)
        p.drawEllipse(QPointF(8.5, 9.0), 1.4, 1.4)
        path = QPainterPath()
        path.moveTo(4.5, 17.5)
        path.lineTo(10.0, 12.2)
        path.lineTo(13.5, 15.2)
        path.lineTo(16.2, 12.8)
        path.lineTo(19.8, 17.5)
        p.drawPath(path)

    elif name == "check":
        p.drawLine(QPointF(5, 12.5), QPointF(10, 17.5))
        p.drawLine(QPointF(10, 17.5), QPointF(19, 7))

    elif name == "close":
        p.drawLine(QPointF(6, 6), QPointF(18, 18))
        p.drawLine(QPointF(18, 6), QPointF(6, 18))

    elif name == "info":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QPointF(12, 11), QPointF(12, 16.2))
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(12, 8.0), 1.0, 1.0)

    elif name == "warning":
        path = QPainterPath()
        path.moveTo(12, 3.8)
        path.lineTo(20.5, 19.2)
        path.lineTo(3.5, 19.2)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(12, 9.5), QPointF(12, 14.0))
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(12, 16.6), 1.0, 1.0)

    elif name == "layers":
        for dy in (-4.0, 0.5, 5.0):
            path = QPainterPath()
            path.moveTo(12, 7.5 + dy)
            path.lineTo(20, 11.5 + dy)
            path.lineTo(12, 15.5 + dy)
            path.lineTo(4, 11.5 + dy)
            path.closeSubpath()
            p.drawPath(path)

    elif name == "book":
        p.drawRoundedRect(QRectF(4.5, 4, 15, 16), 2.0, 2.0)
        p.drawLine(QPointF(8.5, 4), QPointF(8.5, 20))
        p.drawLine(QPointF(11.5, 9), QPointF(16.5, 9))
        p.drawLine(QPointF(11.5, 13), QPointF(15.5, 13))

    elif name == "sun":
        p.drawEllipse(QPointF(12, 12), 4.0, 4.0)
        for i in range(8):
            ang = math.radians(i * 45)
            p.drawLine(
                QPointF(12 + math.cos(ang) * 6.5, 12 + math.sin(ang) * 6.5),
                QPointF(12 + math.cos(ang) * 9.2, 12 + math.sin(ang) * 9.2),
            )

    elif name == "moon":
        outer = QPainterPath()
        outer.addEllipse(QRectF(4.5, 4.5, 15, 15))
        cut = QPainterPath()
        cut.addEllipse(QRectF(9.5, 2.5, 14, 14))
        p.drawPath(outer.subtracted(cut))

    elif name == "zoom_in":
        p.drawEllipse(QPointF(10.5, 10.5), 6.0, 6.0)
        p.drawLine(QPointF(15.0, 15.0), QPointF(19.8, 19.8))
        p.drawLine(QPointF(8.0, 10.5), QPointF(13.0, 10.5))
        p.drawLine(QPointF(10.5, 8.0), QPointF(10.5, 13.0))

    elif name == "zoom_out":
        p.drawEllipse(QPointF(10.5, 10.5), 6.0, 6.0)
        p.drawLine(QPointF(15.0, 15.0), QPointF(19.8, 19.8))
        p.drawLine(QPointF(8.0, 10.5), QPointF(13.0, 10.5))

    else:
        p.drawEllipse(QPointF(12, 12), 6.5, 6.5)

    p.restore()


def fluent_pixmap(name: str, color: str = "#FFFFFF", size: int = 20, stroke: float = 1.65) -> QPixmap:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _draw_glyph(p, name, QColor(color), size, stroke=stroke)
    p.end()
    return pm


def fluent_icon(name: str, color: Optional[str] = None, is_dark: bool = True, size: int = 18, stroke: float = 1.65) -> QIcon:
    c = color or ("#EAEAEA" if is_dark else "#1F1F1F")
    key = (name, c.lower(), size, stroke)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached
    ico = QIcon(fluent_pixmap(name, c, size=size, stroke=stroke))
    if len(_ICON_CACHE) > 400:
        _ICON_CACHE.clear()
    _ICON_CACHE[key] = ico
    return ico


# =========================================================================
# 3. DLSS Swapper Style Icon-Over-Label AppBarButton (GameGridPage.xaml)
# =========================================================================
class FluentAppBarButton(QToolButton):
    """
    Exact WinUI 3 AppBarButton used in DLSS Swapper's top right command bar:
    monochrome vector icon centered above a clean 11px label, transparent at rest,
    subtle rounded hover fill.
    """

    def __init__(
        self,
        icon_name: str,
        label: str,
        is_dark: bool = True,
        tooltip: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._icon_name = icon_name
        self._is_dark = is_dark
        self.setText(label)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(QSize(18, 18))
        self.setFixedHeight(48)
        self.setMinimumWidth(58)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)
        if tooltip:
            self.setToolTip(tooltip)
        self.apply_theme(is_dark)

    def set_icon_name(self, icon_name: str):
        self._icon_name = icon_name
        self.apply_theme(self._is_dark)

    def apply_theme(self, is_dark: bool):
        self._is_dark = is_dark
        pal = fluent_palette(is_dark)
        self.setIcon(fluent_icon(self._icon_name, pal["text"], size=18))
        self.setStyleSheet(f"""
            QToolButton {{
                background: transparent;
                color: {pal['text_sub']};
                border: 1px solid transparent;
                border-radius: 6px;
                padding: 4px 8px 3px 8px;
                font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
                font-size: 11px;
                font-weight: 500;
            }}
            QToolButton:hover {{
                background-color: {pal['hover']};
                color: {pal['text']};
                border-color: {pal['divider']};
            }}
            QToolButton:pressed {{
                background-color: {pal['pressed']};
            }}
            QToolButton:checked {{
                background-color: {pal['bg2']};
                color: {pal['accent']};
                border-color: {pal['border_strong']};
            }}
            QToolButton::menu-indicator {{
                image: none;
                width: 0px;
            }}
        """)


# =========================================================================
# 4. DLSS Swapper Style Collapsible WinUI 3 NavigationView Rail
# =========================================================================
class _FluentNavItem(QPushButton):
    """Single item in FluentNavRail with authentic 3px left vertical accent indicator pill."""

    def __init__(self, icon_name: str, label: str, tag: int, is_dark: bool = True, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.full_label = label
        self.tag = tag
        self._active = False
        self._expanded = False
        self._is_dark = is_dark
        self.setFixedHeight(38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(label)
        self.setIconSize(QSize(17, 17))
        self._refresh()

    def set_active(self, active: bool):
        if self._active != active:
            self._active = active
            self._refresh()

    def set_expanded(self, expanded: bool):
        self._expanded = expanded
        self._refresh()

    def apply_theme(self, is_dark: bool):
        self._is_dark = is_dark
        self._refresh()

    def _refresh(self):
        pal = fluent_palette(self._is_dark)
        fg = pal["text"] if self._active else pal["text_sub"]
        ico_col = pal["accent"] if self._active else pal["text_sub"]
        self.setIcon(fluent_icon(self.icon_name, ico_col, size=17))
        self.setText(f"  {self.full_label}" if self._expanded else "")
        align = "left" if self._expanded else "center"
        pad_l = "12px" if self._expanded else "0px"
        bg = "rgba(255,255,255,0.08)" if (self._active and self._is_dark) else (
            "rgba(0,0,0,0.06)" if self._active else "transparent"
        )
        hov = "rgba(255,255,255,0.06)" if self._is_dark else "rgba(0,0,0,0.045)"
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: {bg};
                color: {fg};
                border: none;
                border-radius: 6px;
                text-align: {align};
                padding-left: {pad_l};
                font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
                font-size: 13px;
                font-weight: {'600' if self._active else '500'};
            }}
            QPushButton:hover {{
                background-color: {hov};
                color: {pal['text']};
            }}
        """)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._active:
            pal = fluent_palette(self._is_dark)
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal["accent"]))
            # Iconic WinUI 3 3px x 16px vertical accent indicator pill on the left edge
            p.drawRoundedRect(QRectF(0.5, (self.height() - 16) / 2.0, 3.0, 16.0), 1.5, 1.5)
            p.end()


class FluentNavRail(QFrame):
    """
    Authentic DLSS Swapper WinUI 3 NavigationView (PaneDisplayMode="LeftCompact").
    Starts compact (48px icon rail) and expands smoothly to 192px via the top
    hamburger button, with optional footer items pinned at the bottom.
    """

    item_selected = Signal(int)

    def __init__(self, is_dark: bool = True, expanded: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.is_dark = is_dark
        self._expanded = expanded
        self._items: List[_FluentNavItem] = []
        self._active_tag: Optional[int] = None

        self.setObjectName("FluentNavRail")
        self.setFixedWidth(192 if expanded else 50)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(5, 8, 5, 8)
        lay.setSpacing(4)

        self.btn_hamburger = QPushButton()
        self.btn_hamburger.setFixedHeight(36)
        self.btn_hamburger.setIconSize(QSize(16, 16))
        self.btn_hamburger.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_hamburger.setToolTip("展开 / 收起导航栏")
        self.btn_hamburger.clicked.connect(self.toggle_expanded)
        lay.addWidget(self.btn_hamburger)

        self._top_layout = QVBoxLayout()
        self._top_layout.setContentsMargins(0, 2, 0, 0)
        self._top_layout.setSpacing(3)
        lay.addLayout(self._top_layout)

        lay.addStretch(1)

        self._bottom_layout = QVBoxLayout()
        self._bottom_layout.setContentsMargins(0, 0, 0, 0)
        self._bottom_layout.setSpacing(3)
        lay.addLayout(self._bottom_layout)

        self.apply_theme(is_dark)

    def add_item(self, icon_name: str, label: str, tag: int, footer: bool = False) -> _FluentNavItem:
        btn = _FluentNavItem(icon_name, label, tag, is_dark=self.is_dark, parent=self)
        btn.set_expanded(self._expanded)
        btn.clicked.connect(lambda _=False, t=tag: self._on_item_clicked(t))
        self._items.append(btn)
        if footer:
            self._bottom_layout.addWidget(btn)
        else:
            self._top_layout.addWidget(btn)
        if self._active_tag is None:
            self.set_active(tag)
        return btn

    def _on_item_clicked(self, tag: int):
        self.set_active(tag)
        self.item_selected.emit(tag)

    def set_active(self, tag: int):
        self._active_tag = tag
        for it in self._items:
            it.set_active(it.tag == tag)

    def toggle_expanded(self):
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool, animate: bool = True):
        self._expanded = bool(expanded)
        target_w = 192 if self._expanded else 50
        for it in self._items:
            it.set_expanded(self._expanded)
        if animate and self.isVisible():
            try:
                cur_w = self.width() or (50 if self._expanded else 192)
                anim_min = QPropertyAnimation(self, b"minimumWidth", self)
                anim_min.setDuration(180)
                anim_min.setStartValue(cur_w)
                anim_min.setEndValue(target_w)
                anim_min.setEasingCurve(QEasingCurve.Type.OutCubic)

                anim_max = QPropertyAnimation(self, b"maximumWidth", self)
                anim_max.setDuration(180)
                anim_max.setStartValue(cur_w)
                anim_max.setEndValue(target_w)
                anim_max.setEasingCurve(QEasingCurve.Type.OutCubic)

                self._rail_anims = (anim_min, anim_max)
                anim_min.start()
                anim_max.start()
                return
            except Exception:
                pass
        self.setFixedWidth(target_w)

    def apply_theme(self, is_dark: bool, wallpaper_active: bool = False, card_opacity: float = 0.86):
        self.is_dark = is_dark
        pal = fluent_palette(is_dark)
        if wallpaper_active:
            bg = f"rgba(32, 32, 32, {max(card_opacity, 0.62):.2f})" if is_dark else f"rgba(243, 243, 243, {max(card_opacity, 0.68):.2f})"
        else:
            bg = pal["bg0"]
        self.setStyleSheet(f"""
            QFrame#FluentNavRail {{
                background-color: {bg};
                border: none;
                border-right: 1px solid {pal['divider']};
            }}
        """)
        hov = "rgba(255,255,255,0.06)" if is_dark else "rgba(0,0,0,0.045)"
        self.btn_hamburger.setIcon(fluent_icon("menu", pal["text_sub"], size=16))
        self.btn_hamburger.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                border-radius: 6px;
            }}
            QPushButton:hover {{
                background-color: {hov};
            }}
        """)
        for it in self._items:
            it.apply_theme(is_dark)


# =========================================================================
# 5. WinUI 3 / DLSS Swapper Unified Page & SettingsCard Components
#    (Derived from DLSS Swapper SettingsPage.xaml & LibraryPage.xaml)
# =========================================================================
def fluent_page_surface_bg(is_dark: bool, wallpaper_active: bool = False, card_opacity: float = 0.88) -> str:
    """High-readability WinUI 3 content canvas backdrop (crisp even over bright wallpapers)."""
    if not wallpaper_active:
        return FLUENT_DARK["bg1"] if is_dark else FLUENT_LIGHT["bg0"]
    # Keep subtle Mica/Acrylic translucency while guaranteeing crystal-clear text contrast
    op = max(0.84, min(0.96, float(card_opacity)))
    return f"rgba(28, 28, 28, {op:.2f})" if is_dark else f"rgba(243, 243, 243, {op:.2f})"


def fluent_card_surface_bg(is_dark: bool, wallpaper_active: bool = False, card_opacity: float = 0.92) -> str:
    """High-readability WinUI 3 SettingsCard surface fill."""
    if not wallpaper_active:
        return "#2B2B2B" if is_dark else "#FFFFFF"
    op = max(0.90, min(0.97, float(card_opacity) + 0.08))
    return f"rgba(40, 40, 40, {op:.2f})" if is_dark else f"rgba(255, 255, 255, {op:.2f})"


class FluentPageHeader(QWidget):
    """
    WinUI 3 page header (22px bold title + high-contrast 13px subtitle + optional right action slot).
    """

    def __init__(self, title: str, subtitle: str = "", is_dark: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("FluentPageHeader")
        self.is_dark = is_dark
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(12)

        txt_v = QVBoxLayout()
        txt_v.setContentsMargins(0, 0, 0, 0)
        txt_v.setSpacing(4)

        self.lbl_title = QLabel(title, self)
        self.lbl_title.setWordWrap(True)
        txt_v.addWidget(self.lbl_title)

        self.lbl_subtitle = QLabel(subtitle, self)
        self.lbl_subtitle.setWordWrap(True)
        txt_v.addWidget(self.lbl_subtitle)
        if not subtitle:
            self.lbl_subtitle.hide()

        lay.addLayout(txt_v, 1)
        self.right_layout = QHBoxLayout()
        self.right_layout.setContentsMargins(0, 0, 0, 0)
        self.right_layout.setSpacing(8)
        lay.addLayout(self.right_layout)
        self.apply_theme(is_dark)

    def apply_theme(self, is_dark: bool):
        self.is_dark = is_dark
        pal = fluent_palette(is_dark)
        sub_c = "#C6C6C6" if is_dark else "#555555"
        self.lbl_title.setStyleSheet(
            f"font-size: 22px; font-weight: 700; color: {pal['text']}; background: transparent; border: none;"
        )
        self.lbl_subtitle.setStyleSheet(
            f"font-size: 13px; color: {sub_c}; background: transparent; border: none;"
        )


class FluentSectionHeader(QLabel):
    """WinUI 3 section header label (13px SemiBold, crisp spacing)."""

    def __init__(self, text: str, is_dark: bool = True, parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self.setObjectName("FluentSectionHeader")
        self.apply_theme(is_dark)

    def apply_theme(self, is_dark: bool):
        pal = fluent_palette(is_dark)
        self.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {pal['text']}; "
            f"margin-top: 6px; margin-bottom: 2px; background: transparent; border: none;"
        )


class FluentTagChip(QLabel):
    """Compact high-contrast WinUI 3 metadata chip (replaces noisy bullet lists)."""

    def __init__(self, text: str, accent_hex: Optional[str] = None, is_dark: bool = True, parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self.setObjectName("FluentTagChip")
        self._accent = accent_hex
        self.apply_theme(is_dark)

    def apply_theme(self, is_dark: bool):
        if self._accent:
            c = QColor(self._accent)
            bg = f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.16)" if is_dark else f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.10)"
            bd = f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.42)" if is_dark else f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.30)"
            fg = self._accent if is_dark else self._accent
        else:
            bg = "#333333" if is_dark else "#F0F0F0"
            bd = "#454545" if is_dark else "#DCDCDC"
            fg = "#E0E0E0" if is_dark else "#333333"
        self.setStyleSheet(f"""
            QLabel#FluentTagChip {{
                background-color: {bg};
                color: {fg};
                border: 1px solid {bd};
                border-radius: 5px;
                padding: 3px 9px;
                font-size: 11px;
                font-weight: 600;
            }}
        """)


class FluentSettingsCard(QFrame):
    """
    WinUI 3 / DLSS Swapper SettingsCard:
      - High-opacity crisp card background (#2B2B2B dark / #FFFFFF light; >=0.92 over wallpaper)
      - Left 36x36 monochrome icon box or letter badge (A/B/C/D)
      - Crisp Title (14px SemiBold #FFFFFF) + high-contrast Description (12px #C6C6C6)
      - Right-aligned action widget slot (`add_header_widget`)
      - Optional structured body area (`body_layout`) separated by a subtle WinUI hairline divider
    """

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        icon_name: Optional[str] = None,
        badge_text: Optional[str] = None,
        accent_hex: Optional[str] = None,
        is_dark: bool = True,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("FluentSettingsCard")
        self.setProperty("class", "fluent-settings-card")
        self._icon_name = icon_name
        self._badge_text = badge_text
        self._accent = accent_hex
        self._is_dark = is_dark
        self._wallpaper_active = False
        self._chips: List[FluentTagChip] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        # Header row
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(14)

        self.icon_box = QLabel(self)
        self.icon_box.setFixedSize(36, 36)
        self.icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr.addWidget(self.icon_box, 0, Qt.AlignmentFlag.AlignTop)

        txt_v = QVBoxLayout()
        txt_v.setContentsMargins(0, 1, 0, 0)
        txt_v.setSpacing(3)

        self.lbl_title = QLabel(title, self)
        self.lbl_title.setWordWrap(True)
        txt_v.addWidget(self.lbl_title)

        self.lbl_subtitle = QLabel(subtitle, self)
        self.lbl_subtitle.setWordWrap(True)
        txt_v.addWidget(self.lbl_subtitle)
        if not subtitle:
            self.lbl_subtitle.hide()

        self.chips_row = QHBoxLayout()
        self.chips_row.setContentsMargins(0, 4, 0, 0)
        self.chips_row.setSpacing(6)
        self._chips_host = QWidget(self)
        self._chips_host.setStyleSheet("background: transparent; border: none;")
        self._chips_host.setLayout(self.chips_row)
        self._chips_host.hide()
        txt_v.addWidget(self._chips_host)

        hdr.addLayout(txt_v, 1)

        self.header_action_layout = QHBoxLayout()
        self.header_action_layout.setContentsMargins(0, 0, 0, 0)
        self.header_action_layout.setSpacing(8)
        hdr.addLayout(self.header_action_layout, 0)

        root.addLayout(hdr)

        # Divider + optional body
        self._divider = QFrame(self)
        self._divider.setFixedHeight(1)
        self._divider.hide()
        root.addWidget(self._divider)

        self._body_host = QWidget(self)
        self._body_host.setStyleSheet("background: transparent; border: none;")
        self.body_layout = QVBoxLayout(self._body_host)
        self.body_layout.setContentsMargins(0, 2, 0, 0)
        self.body_layout.setSpacing(8)
        self._body_host.hide()
        root.addWidget(self._body_host)

        self.apply_theme(is_dark)

    def add_header_widget(self, w: QWidget):
        self.header_action_layout.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)

    def add_chip(self, text: str, accent_hex: Optional[str] = None) -> FluentTagChip:
        if not self._chips:
            self._chips_host.setVisible(True)
        else:
            # Remove trailing stretch before adding
            cnt = self.chips_row.count()
            if cnt > 0 and self.chips_row.itemAt(cnt - 1).spacerItem() is not None:
                self.chips_row.takeAt(cnt - 1)
        chip = FluentTagChip(text, accent_hex=accent_hex, is_dark=self._is_dark, parent=self._chips_host)
        self._chips.append(chip)
        self.chips_row.addWidget(chip)
        self.chips_row.addStretch(1)
        return chip

    def add_body_widget(self, w: QWidget):
        self._divider.setVisible(True)
        self._body_host.setVisible(True)
        self.body_layout.addWidget(w)

    def add_body_layout(self, lay):
        self._divider.setVisible(True)
        self._body_host.setVisible(True)
        self.body_layout.addLayout(lay)

    def apply_theme(self, is_dark: bool, wallpaper_active: bool = False, card_opacity: float = 0.92):
        self._is_dark = is_dark
        self._wallpaper_active = wallpaper_active
        pal = fluent_palette(is_dark)
        bg = fluent_card_surface_bg(is_dark, wallpaper_active=wallpaper_active, card_opacity=card_opacity)
        bd = "#3A3A3A" if is_dark else "#E3E3E3"
        sub_c = "#C6C6C6" if is_dark else "#555555"

        self.setStyleSheet(f"""
            QFrame#FluentSettingsCard {{
                background-color: {bg};
                border: 1px solid {bd};
                border-radius: 8px;
            }}
        """)
        self.lbl_title.setStyleSheet(
            f"font-size: 14px; font-weight: 700; color: {pal['text']}; background: transparent; border: none;"
        )
        self.lbl_subtitle.setStyleSheet(
            f"font-size: 12px; color: {sub_c}; line-height: 1.45; background: transparent; border: none;"
        )
        self._divider.setStyleSheet(f"background-color: {pal['divider']}; border: none;")

        acc = self._accent or pal["accent"]
        c = QColor(acc)
        ico_bg = f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.16)" if is_dark else f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.11)"
        ico_bd = f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.35)" if is_dark else f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.25)"
        self.icon_box.setStyleSheet(f"""
            QLabel {{
                background-color: {ico_bg};
                color: {acc};
                border: 1px solid {ico_bd};
                border-radius: 8px;
                font-size: 15px;
                font-weight: 800;
            }}
        """)
        if self._badge_text:
            self.icon_box.setPixmap(QPixmap())
            self.icon_box.setText(self._badge_text)
        elif self._icon_name:
            self.icon_box.setText("")
            self.icon_box.setPixmap(fluent_pixmap(self._icon_name, acc, size=18, stroke=1.75))
        else:
            self.icon_box.setVisible(False)

        for chip in self._chips:
            chip.apply_theme(is_dark)


def fluent_button_qss(variant: str = "secondary", is_dark: bool = True) -> str:
    """Unified WinUI 3 button QSS ('primary', 'success', 'secondary', 'danger')."""
    pal = fluent_palette(is_dark)
    if variant == "primary":
        return f"""
            QPushButton {{
                background-color: {pal['accent_solid']};
                color: #FFFFFF;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{ background-color: {pal['accent_hover']}; }}
            QPushButton:pressed {{ background-color: #005A9E; }}
            QPushButton:disabled {{ background-color: #3A3A3A; color: #7A7A7A; }}
        """
    if variant == "success":
        return """
            QPushButton {
                background-color: #2F8F5B;
                color: #FFFFFF;
                border: none;
                border-radius: 6px;
                padding: 7px 16px;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton:hover { background-color: #38A169; }
            QPushButton:pressed { background-color: #26784C; }
            QPushButton:disabled { background-color: #3A3A3A; color: #7A7A7A; }
        """
    if variant == "danger":
        return f"""
            QPushButton {{
                background-color: {pal['danger_bg']};
                color: {pal['danger_fg']};
                border: 1px solid rgba(239, 68, 68, 0.35);
                border-radius: 6px;
                padding: 7px 14px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{ background-color: rgba(239, 68, 68, 0.24); }}
            QPushButton:pressed {{ background-color: rgba(239, 68, 68, 0.34); }}
        """
    # secondary (WinUI 3 standard control button)
    return f"""
        QPushButton {{
            background-color: {pal['bg2']};
            color: {pal['text']};
            border: 1px solid {pal['border_strong']};
            border-radius: 6px;
            padding: 7px 14px;
            font-size: 12px;
            font-weight: 600;
        }}
        QPushButton:hover {{ background-color: {pal['hover']}; border-color: {pal['accent']}; }}
        QPushButton:pressed {{ background-color: {pal['pressed']}; }}
        QPushButton:disabled {{ color: {pal['text_muted']}; }}
    """


# =========================================================================
# 6. Windows Per-Monitor Exact DPI Synchronization (100% / 125% / 150% / 175% / 200%+)
# =========================================================================
def enable_windows_dpi_awareness() -> None:
    """
    Synchronize Qt scaling 1:1 with Windows display scaling across every PC & monitor
    (100%, 125%, 150%, 175%, 200%, 225%, 250%).
    Must be invoked BEFORE instantiating QApplication.
    """
    try:
        if QApplication.instance() is None:
            QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
                Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
    except Exception:
        pass
    try:
        import os
        if os.name == "nt":
            import ctypes
            # Per-Monitor V2 DPI Awareness (-4) -> fallback Per-Monitor V1 (2)
            try:
                ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            except Exception:
                try:
                    ctypes.windll.shcore.SetProcessDpiAwareness(2)
                except Exception:
                    pass
    except Exception:
        pass


# =========================================================================
# 7. DLSS Swapper / WinUI 3 Native Control Stylesheet (ComboBox / LineEdit /
#    RadioButton / CheckBox / Slider / SpinBox — matches GameControl.xaml)
# =========================================================================
def _ensure_fluent_indicator_assets(is_dark: bool) -> Tuple[str, str]:
    """Generate crisp cached PNG assets for WinUI 3 CheckBox checkmark and ComboBox chevron."""
    import tempfile
    from pathlib import Path
    from PySide6.QtGui import QImage

    tag = "dark" if is_dark else "light"
    tmp = Path(tempfile.gettempdir())
    chk_path = tmp / f"dmtb_fluent_chk_{tag}.png"
    chev_path = tmp / f"dmtb_fluent_chev_{tag}.png"

    try:
        if not chk_path.exists():
            img = QImage(32, 32, QImage.Format.Format_ARGB32)
            img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(QColor("#000000" if is_dark else "#FFFFFF"), 3.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawLine(QPointF(7.5, 16.5), QPointF(13.5, 22.5))
            p.drawLine(QPointF(13.5, 22.5), QPointF(24.5, 9.5))
            p.end()
            img.save(str(chk_path))
    except Exception:
        pass

    try:
        if not chev_path.exists():
            img = QImage(32, 20, QImage.Format.Format_ARGB32)
            img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(QColor("#C8C8C8" if is_dark else "#555555"), 2.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawLine(QPointF(8.0, 6.5), QPointF(16.0, 14.0))
            p.drawLine(QPointF(16.0, 14.0), QPointF(24.0, 6.5))
            p.end()
            img.save(str(chev_path))
    except Exception:
        pass

    return chk_path.as_posix(), chev_path.as_posix()


def fluent_controls_qss(is_dark: bool) -> str:
    """
    Authentic DLSS Swapper WinUI 3 control styling:
      - Clean flat ComboBox (#323232 dark / #FFFFFF light, 5px radius, crisp chevron)
      - WinUI 3 TextBox (QLineEdit) with 2px bottom accent line on focus
      - Sleek WinUI 3 RadioButton & CheckBox (ZERO box borders around labels!)
      - Modern thin WinUI 3 Slider with #60CDFF / #0067C0 accent
      - Border-leak protection on QLabel inside cards
    """
    pal = fluent_palette(is_dark)
    chk_url, chev_url = _ensure_fluent_indicator_assets(is_dark)

    ctrl_bg = "#323232" if is_dark else "#FFFFFF"
    ctrl_hover = "#3A3A3A" if is_dark else "#F8F8F8"
    ctrl_pressed = "#2B2B2B" if is_dark else "#F0F0F0"
    ctrl_dis_bg = "#2A2A2A" if is_dark else "#F5F5F5"
    ctrl_bd = "#454545" if is_dark else "#D4D4D4"
    ctrl_bd_top = "#525252" if is_dark else "#CCCCCC"
    popup_bg = "#2C2C2C" if is_dark else "#FFFFFF"
    popup_hov = "rgba(255, 255, 255, 0.08)" if is_dark else "rgba(0, 0, 0, 0.05)"
    radio_ring = "#8F8F8F" if is_dark else "#7A7A7A"
    radio_inner = "#1A1A1A" if is_dark else "#FFFFFF"
    groove_bg = "#4A4A4A" if is_dark else "#D4D4D4"
    thumb_ring = "#323232" if is_dark else "#FFFFFF"

    return f"""
        QLabel {{
            background: transparent;
            border: none;
        }}
        QComboBox {{
            background-color: {ctrl_bg};
            color: {pal['text']};
            border: 1px solid {ctrl_bd};
            border-top-color: {ctrl_bd_top};
            border-radius: 5px;
            padding: 5px 28px 5px 11px;
            min-height: 22px;
            font-size: 12px;
        }}
        QComboBox:hover {{
            background-color: {ctrl_hover};
            border-color: {pal['border_strong']};
        }}
        QComboBox:focus, QComboBox:on {{
            background-color: {ctrl_bg};
            border-color: {ctrl_bd};
            border-bottom: 2px solid {pal['accent']};
        }}
        QComboBox:disabled {{
            background-color: {ctrl_dis_bg};
            color: {pal['text_muted']};
            border-color: {pal['border']};
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 28px;
            border: none;
            background: transparent;
        }}
        QComboBox::down-arrow {{
            image: url("{chev_url}");
            width: 11px;
            height: 7px;
            margin-right: 8px;
        }}
        QComboBox QAbstractItemView {{
            background-color: {popup_bg};
            color: {pal['text']};
            border: 1px solid {ctrl_bd};
            border-radius: 7px;
            padding: 4px;
            outline: none;
            selection-background-color: {pal['accent_solid']};
            selection-color: #FFFFFF;
        }}
        QComboBox QAbstractItemView::item {{
            min-height: 28px;
            padding: 3px 10px;
            border-radius: 5px;
        }}
        QComboBox QAbstractItemView::item:hover {{
            background-color: {popup_hov};
        }}
        QLineEdit, QSpinBox, QDoubleSpinBox {{
            background-color: {ctrl_bg};
            color: {pal['text']};
            border: 1px solid {ctrl_bd};
            border-radius: 5px;
            padding: 5px 10px;
            min-height: 22px;
            font-size: 12px;
            selection-background-color: {pal['accent_solid']};
            selection-color: #FFFFFF;
        }}
        QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
            background-color: {ctrl_hover};
        }}
        QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
            background-color: {ctrl_pressed};
            border-color: {ctrl_bd};
            border-bottom: 2px solid {pal['accent']};
        }}
        QRadioButton {{
            color: {pal['text']};
            background: transparent;
            border: none;
            spacing: 8px;
            padding: 3px 2px;
            font-size: 12px;
        }}
        QRadioButton::indicator {{
            width: 16px;
            height: 16px;
            border-radius: 9px;
            border: 1.5px solid {radio_ring};
            background-color: transparent;
        }}
        QRadioButton::indicator:hover {{
            border-color: {pal['accent']};
        }}
        QRadioButton::indicator:checked {{
            width: 8px;
            height: 8px;
            border-radius: 9px;
            border: 5px solid {pal['accent']};
            background-color: {radio_inner};
        }}
        QCheckBox {{
            color: {pal['text']};
            background: transparent;
            border: none;
            spacing: 8px;
            padding: 3px 2px;
            font-size: 12px;
        }}
        QCheckBox::indicator {{
            width: 16px;
            height: 16px;
            border-radius: 4px;
            border: 1.5px solid {radio_ring};
            background-color: transparent;
        }}
        QCheckBox::indicator:hover {{
            border-color: {pal['accent']};
        }}
        QCheckBox::indicator:checked {{
            border: 1.5px solid {pal['accent']};
            background-color: {pal['accent']};
            image: url("{chk_url}");
        }}
        QSlider::groove:horizontal {{
            border: none;
            height: 4px;
            background: {groove_bg};
            border-radius: 2px;
        }}
        QSlider::sub-page:horizontal {{
            background: {pal['accent']};
            border-radius: 2px;
        }}
        QSlider::handle:horizontal {{
            background: {pal['accent']};
            border: 3px solid {thumb_ring};
            width: 12px;
            height: 12px;
            margin: -7px 0;
            border-radius: 9px;
        }}
        QSlider::handle:horizontal:hover {{
            background: {pal['accent_hover']};
            border-width: 2px;
        }}
    """


# =========================================================================
# 8. DLSS Swapper / WinUI 3 Smooth Transition Animations
# =========================================================================
def animate_page_transition(widget: Optional[QWidget], duration_ms: int = 165) -> None:
    """
    WinUI 3 EntranceNavigationTransitionInfo-style smooth opacity fade-in on page switch.
    Automatically removes QGraphicsOpacityEffect when done so zero DWM/child issues occur.
    """
    if widget is None or not widget.isVisible():
        return
    try:
        # Stop any previous animation on this widget cleanly
        old_anim = getattr(widget, "_fluent_page_anim", None)
        if old_anim is not None:
            try:
                old_anim.stop()
            except Exception:
                pass
        eff = QGraphicsOpacityEffect(widget)
        eff.setOpacity(0.18)
        widget.setGraphicsEffect(eff)

        anim = QPropertyAnimation(eff, b"opacity", widget)
        anim.setDuration(max(80, int(duration_ms)))
        anim.setStartValue(0.18)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _cleanup():
            try:
                if widget.graphicsEffect() is eff:
                    widget.setGraphicsEffect(None)
            except Exception:
                pass

        anim.finished.connect(_cleanup)
        widget._fluent_page_anim = anim
        anim.start()
    except Exception:
        pass


def animate_dialog_entrance(dialog: Optional[QWidget], duration_ms: int = 155) -> None:
    """
    WinUI 3 ContentDialog smooth fade-in transition using native windowOpacity.
    """
    if dialog is None:
        return
    try:
        dialog.setWindowOpacity(0.0)
        anim = QPropertyAnimation(dialog, b"windowOpacity", dialog)
        anim.setDuration(max(80, int(duration_ms)))
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        dialog._fluent_dlg_anim = anim
        anim.start()
    except Exception:
        try:
            dialog.setWindowOpacity(1.0)
        except Exception:
            pass
