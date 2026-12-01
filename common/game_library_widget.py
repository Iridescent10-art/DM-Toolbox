# -*- coding: utf-8 -*-
"""
DLSS Swapper Style Shared Game Library & Poster Grid Selector Widget.
=====================================================================
Shared across BOTH:
  - app2_mfg (多帧生成注入 - ModernMFGGUI)
  - app6_dlss5 (DLSS 5 注入 - DLSS5MainWindow)

Faithfully implements beeradmoore/dlss-swapper's game discovery & display UX:
  1. 2:3 Vertical Poster Card Grid View with bottom frosted status overlay bar
  2. Compact List View with 44x66 poster thumbnails
  3. Favorites pinning (★ 收藏 group at top) & Hide/Unhide games
  4. Library Grouping (★ 收藏 / Steam / Epic / GOG / 网易 / WeGame / 本地自定义)
  5. Instant Search, Status/Platform Filtering, Ctrl + Scroll Wheel Card Zoom
  6. Custom Cover Art import & clear via right-click context menu
  7. Live shared theme (Light / Dark / Wallpaper Glass) & GameCacheManager persistence
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction, QColor, QCursor, QFont, QFontMetrics, QGuiApplication,
    QPainter, QPainterPath, QPen, QPixmap
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout,
    QLabel, QLayout, QLineEdit, QMenu, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget
)

from common.game_cover_manager import GameCoverManager
from common.dm_ui_core import SCROLLBAR_DARK_QSS, SCROLLBAR_LIGHT_QSS
from common.fluent_icons import (
    FluentAppBarButton,
    fluent_icon,
    fluent_palette,
    fluent_pixmap,
)

try:
    from apps.app2_mfg.core.models import GameInfo, QualificationStatus
    from apps.app2_mfg.core.game_cache import GameCacheManager
except ModuleNotFoundError:
    from core.models import GameInfo, QualificationStatus
    from core.game_cache import GameCacheManager


# =========================================================================
# 1. Responsive Wrapping FlowLayout (for 2:3 Poster Grid)
# =========================================================================
class FlowLayout(QLayout):
    """Standard Qt responsive flow layout that wraps poster cards cleanly on resize."""

    def __init__(self, parent: Optional[QWidget] = None, margin: int = 0, h_spacing: int = 14, v_spacing: int = 14):
        super().__init__(parent)
        self._items = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def __del__(self):
        while self._items:
            self.takeAt(0)

    def addItem(self, item):
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_height = 0

        for item in self._items:
            w = item.widget()
            if w is not None and not w.isVisible():
                continue
            item_sz = item.sizeHint()
            next_x = x + item_sz.width() + self._h_space
            if next_x - self._h_space > eff.right() + 1 and line_height > 0:
                x = eff.x()
                y = y + line_height + self._v_space
                next_x = x + item_sz.width() + self._h_space
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item_sz))
            x = next_x
            line_height = max(line_height, item_sz.height())

        return y + line_height - rect.y() + m.bottom()


class FlowGridContainer(QWidget):
    """QWidget hosting a FlowLayout with proper height-for-width reporting inside QScrollArea & QStackedWidget."""

    def __init__(self, h_spacing: int = 14, v_spacing: int = 14, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.flow_layout = FlowLayout(self, margin=0, h_spacing=h_spacing, v_spacing=v_spacing)
        sp = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self.flow_layout.heightForWidth(max(120, width))

    def sizeHint(self) -> QSize:
        w = max(self.width(), 320)
        return QSize(w, self.heightForWidth(w))

    def sync_height_for_width(self, avail_width: int):
        w = max(160, int(avail_width))
        h = self.flow_layout.heightForWidth(w)
        if h > 0:
            self.setMinimumHeight(h)
            self.setMaximumHeight(h)
        self.updateGeometry()


# =========================================================================
# 2. Badge Resolution Helpers (MFG vs DLSS 5 context)
# =========================================================================
def _format_mfg_backend_short(backend: Optional[str]) -> str:
    b = str(backend or "").lower()
    if "dashdogy" in b or "standalone" in b:
        return "模式A"
    if "optiscaler" in b or "fsr" in b:
        return "模式B"
    if "dlssg" in b or "sm86" in b:
        return "模式C"
    if "mavismmg" in b or "reshade" in b or "adaunlock" in b:
        return "模式D"
    return "已修补"


def resolve_dual_game_badges(
    game: GameInfo,
    dlss5_status_cache: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Resolve BOTH 多帧生成 (MFG) and DLSS 5 injection statuses for a game so every
    poster card displays both statuses cleanly in its bottom-right status bar.
    """
    # 1. 多帧生成 (MFG) status
    if game.is_patched:
        mfg_short = _format_mfg_backend_short(game.patched_backend)
        mfg_text = mfg_short
        mfg_color = "#34D399"
        mfg_injected = True
    else:
        mfg_text = "未注入"
        mfg_color = "#9CA3AF"
        mfg_injected = False

    # 2. DLSS 5 status
    st = None
    key = (game.target_dir or "").lower()
    if dlss5_status_cache is not None and key in dlss5_status_cache:
        st = dlss5_status_cache[key]
    else:
        try:
            from apps.app6_dlss5.engine.injector import check_game_dlss5_status
            if game.target_dir and os.path.isdir(game.target_dir):
                st = check_game_dlss5_status(game.target_dir)
            else:
                st = {"is_injected": False}
        except Exception:
            st = {"is_injected": False}
        if dlss5_status_cache is not None and key:
            dlss5_status_cache[key] = st

    if st and (st.get("is_injected") or st.get("has_addon")):
        amode = str(st.get("detected_mode") or "").upper()
        if amode == "MODE_A":
            d5_text, d5_color = "模式A", "#34D399"
        elif amode == "MODE_B":
            d5_text, d5_color = "模式B", "#38BDF8"
        elif amode == "MODE_C":
            d5_text, d5_color = "模式C", "#A78BFA"
        else:
            d5_text, d5_color = "已注入", "#34D399"
        d5_injected = True
    else:
        d5_text, d5_color, d5_injected = "未注入", "#9CA3AF", False

    return {
        "mfg_text": mfg_text,
        "mfg_color": mfg_color,
        "mfg_injected": mfg_injected,
        "dlss5_text": d5_text,
        "dlss5_color": d5_color,
        "dlss5_injected": d5_injected,
        "dlss5_raw": st or {},
    }


def resolve_game_badge(
    game: GameInfo,
    mode: str = "mfg",
    dlss5_status_cache: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[str, str, str, bool]:
    """
    Return (left_tag, right_value, accent_hex, is_active_injected) for the DLSS Swapper card overlay bar.
    """
    if mode == "dlss5":
        st = None
        key = (game.target_dir or "").lower()
        if dlss5_status_cache is not None and key in dlss5_status_cache:
            st = dlss5_status_cache[key]
        else:
            try:
                from apps.app6_dlss5.engine.injector import check_game_dlss5_status
                if game.target_dir and os.path.isdir(game.target_dir):
                    st = check_game_dlss5_status(game.target_dir)
                else:
                    st = {"injected": False}
            except Exception:
                st = {"injected": False}
            if dlss5_status_cache is not None and key:
                dlss5_status_cache[key] = st

        if st and (st.get("is_injected") or st.get("has_addon")):
            amode = str(st.get("detected_mode") or "").upper()
            if amode == "MODE_A":
                return ("DLSS 5", "模式A 已注入", "#10B981", True)
            if amode == "MODE_B":
                return ("DLSS 5", "模式B 已注入", "#38BDF8", True)
            if amode == "MODE_C":
                return ("DLSS 5", "模式C 已注入", "#A78BFA", True)
            return ("DLSS 5", "已注入", "#10B981", True)
        if game.is_patched:
            return ("DLSS 5", f"MFG {_format_mfg_backend_short(game.patched_backend)}", "#60A5FA", False)
        if game.qualification == QualificationStatus.QUALIFIED:
            return ("DLSS 5", "DLSS-G 就绪", "#34D399", False)
        return ("DLSS 5", "未注入", "#94A3B8", False)

    # Default: mode == "mfg"
    if game.is_patched:
        short = _format_mfg_backend_short(game.patched_backend)
        return ("MFG", f"已修补 · {short}", "#10B981", True)
    if game.qualification == QualificationStatus.QUALIFIED:
        ver = f" {game.dlssg_ver}" if game.dlssg_ver else ""
        return ("DLSS-G", f"原生支持{ver}"[:13], "#34D399", False)
    if game.qualification == QualificationStatus.MISSING_DLSSG:
        return ("DLSS-G", "仅 Streamline", "#FBBF24", False)
    return ("MFG", "通用/可转译", "#94A3B8", False)


def _source_pill_color(source: str) -> str:
    s = (source or "").lower()
    if "steam" in s:
        return "#1B6CA8"
    if "epic" in s:
        return "#374151"
    if "gog" in s:
        return "#7C3AED"
    if "ubisoft" in s:
        return "#2563EB"
    if "ea" in s:
        return "#DC2626"
    if "网易" in s or "netease" in s:
        return "#B91C1C"
    if "wegame" in s:
        return "#D97706"
    return "#2F8F5B"


# =========================================================================
# 3. DLSS Swapper 2:3 Poster Card (Grid View Item)
# =========================================================================
class GamePosterCard(QWidget):
    """
    Iconic DLSS Swapper 2:3 vertical game poster card:
      - Full-bleed rounded cover art (2:3 aspect ratio)
      - Glowing emerald accent frame + top-right checkmark when selected
      - Top-left translucent platform badge
      - Top-right clickable ★ favorite star toggle
      - Bottom dark frosted overlay bar showing game title + live MFG/DLSS 5 status
    """

    clicked = Signal(object)            # GameInfo
    double_clicked = Signal(object)     # GameInfo
    favourite_toggled = Signal(object)  # GameInfo
    context_menu_requested = Signal(object, QPoint)  # GameInfo, global_pos

    def __init__(
        self,
        game: GameInfo,
        card_width: int = 168,
        mode: str = "mfg",
        is_selected: bool = False,
        is_dark: bool = True,
        badge_info: Optional[Tuple[str, str, str, bool]] = None,
        dual_info: Optional[Dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.game = game
        self.mode = mode
        self._card_w = max(112, min(236, int(card_width)))
        self._card_h = int(round(self._card_w * 1.5))
        self._is_selected = is_selected
        self._is_dark = is_dark
        self._hovered = False
        self._star_hovered = False
        self._badge_info = badge_info or resolve_game_badge(game, mode)
        self._dual_info = dual_info or resolve_dual_game_badges(game)
        self._cover_pm: Optional[QPixmap] = None

        self.setFixedSize(self._card_w + 6, self._card_h + 6)  # +6 for 3px selection frame
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._update_tooltip()
        self.refresh_cover()

    def _update_tooltip(self):
        mfg_txt = self._dual_info.get("mfg_text", "未注入")
        d5_txt = self._dual_info.get("dlss5_text", "未注入")
        fav_txt = "★ 已收藏 | " if self.game.is_favourite else ""
        hid_txt = "[已隐藏] " if self.game.is_hidden else ""
        self.setToolTip(
            f"{hid_txt}{fav_txt}{self.game.name}\n"
            f"平台: {self.game.source}\n"
            f"多帧生成 (MFG): {mfg_txt}\n"
            f"DLSS 5 神经重构: {d5_txt}\n"
            f"主程序: {self.game.exe_path}\n"
            f"单击打开注入配置 · 右键更多操作"
        )

    def set_selected(self, selected: bool):
        if self._is_selected != selected:
            self._is_selected = selected
            self.update()

    def set_theme(self, is_dark: bool):
        if self._is_dark != is_dark:
            self._is_dark = is_dark
            self.refresh_cover()

    def set_badge_info(self, badge_info: Tuple[str, str, str, bool], dual_info: Optional[Dict[str, Any]] = None):
        self._badge_info = badge_info
        if dual_info is not None:
            self._dual_info = dual_info
        self._update_tooltip()
        self.update()

    def refresh_cover(self):
        dpr = max(2.0, float(self.devicePixelRatioF() or 1.0))
        self._cover_pm = GameCoverManager.instance().render_cover_pixmap(
            self.game,
            width=self._card_w,
            height=self._card_h,
            radius=9,
            is_dark=self._is_dark,
            trigger_async=True,
            dpr=dpr,
        )
        self.update()

    def _star_rect(self) -> QRectF:
        # Top-right star pill hitbox inside the poster
        pad = 3
        sz = 26
        return QRectF(pad + self._card_w - sz - 6, pad + 6, sz, sz)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._star_hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):
        in_star = self._star_rect().contains(event.position())
        if in_star != self._star_hovered:
            self._star_hovered = in_star
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._star_rect().contains(event.position()):
                self.favourite_toggled.emit(self.game)
                event.accept()
                return
            self.clicked.emit(self.game)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(self.game, event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if not self._star_rect().contains(event.position()):
                self.double_clicked.emit(self.game)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self.game.is_hidden:
            p.setOpacity(0.38)

        pad = 3
        inner = QRectF(pad, pad, self._card_w, self._card_h)
        outer = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)

        # 1. Outer selection / hover frame (DLSS Swapper WinUI 3 subtle accent frame)
        pal = fluent_palette(self._is_dark)
        if self._is_selected:
            p.setPen(QPen(QColor(pal["accent"]), 2.2))
            p.setBrush(QColor(96, 205, 255, 34) if self._is_dark else QColor(0, 103, 192, 26))
            p.drawRoundedRect(outer, 10.0, 10.0)
        elif self._hovered:
            p.setPen(QPen(QColor(pal["border_strong"]), 1.6))
            p.setBrush(QColor(255, 255, 255, 12) if self._is_dark else QColor(0, 0, 0, 10))
            p.drawRoundedRect(outer, 10.0, 10.0)
        else:
            border_c = QColor(255, 255, 255, 20) if self._is_dark else QColor(0, 0, 0, 22)
            p.setPen(QPen(border_c, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(inner, 8.5, 8.5)

        # 2. Clipped 2:3 poster artwork
        clip = QPainterPath()
        clip.addRoundedRect(inner, 8.0, 8.0)
        p.save()
        p.setClipPath(clip)

        if self._cover_pm is not None and not self._cover_pm.isNull():
            p.drawPixmap(inner, self._cover_pm, QRectF(0, 0, self._cover_pm.width(), self._cover_pm.height()))
        else:
            p.fillRect(inner, QColor("#272727"))

        # Subtle hover brightening sheen
        if self._hovered:
            p.fillRect(inner, QColor(255, 255, 255, 14))

        # 3. Top-right monochrome vector favorite star (only when favorited or hovered)
        if self.game.is_favourite or self._hovered:
            sr = self._star_rect()
            bg_alpha = 210 if self._star_hovered else 155
            p.setBrush(QColor(24, 24, 24, bg_alpha))
            p.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
            p.drawRoundedRect(sr, 6, 6)
            ico_name = "star_filled" if self.game.is_favourite else "star"
            ico_col = "#FCE100" if self.game.is_favourite else "#D4D4D4"
            star_pm = fluent_pixmap(ico_name, ico_col, size=14, stroke=1.7)
            p.drawPixmap(int(sr.x() + (sr.width() - 14) / 2), int(sr.y() + (sr.height() - 14) / 2), star_pm)

        # 4. Hover title toast at top-left so user always sees the exact name on hover
        if self._hovered:
            h_font = QFont("Microsoft YaHei UI", 7, QFont.Weight.Bold)
            p.setFont(h_font)
            fm_h = QFontMetrics(h_font)
            max_tw = self._card_w - 44
            t_elided = fm_h.elidedText(self.game.name, Qt.TextElideMode.ElideRight, max_tw)
            tw = min(max_tw + 10, fm_h.horizontalAdvance(t_elided) + 12)
            t_rect = QRectF(pad + 6, pad + 6, tw, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(10, 12, 18, 195))
            p.drawRoundedRect(t_rect, 5, 5)
            p.setPen(QColor("#F8FAFC"))
            p.drawText(t_rect, Qt.AlignmentFlag.AlignCenter, t_elided)

        # 5. Bottom DLSS Swapper translucent status bar displaying BOTH 多帧生成 & DLSS 5 status
        bar_h = 44 if self._card_w >= 136 else 38
        bar_rect = QRectF(pad, pad + self._card_h - bar_h, self._card_w, bar_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(12, 14, 18, 208))
        p.drawRect(bar_rect)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        p.drawLine(QPoint(int(pad), int(bar_rect.top())), QPoint(int(pad + self._card_w), int(bar_rect.top())))

        row_h = bar_h / 2.0
        lbl_font = QFont("Microsoft YaHei UI", 8 if self._card_w >= 145 else 7, QFont.Weight.Bold)
        val_font = QFont("Microsoft YaHei UI", 8 if self._card_w >= 145 else 7, QFont.Weight.DemiBold)

        mfg_txt = self._dual_info.get("mfg_text", "未注入")
        mfg_col = self._dual_info.get("mfg_color", "#9CA3AF")
        d5_txt = self._dual_info.get("dlss5_text", "未注入")
        d5_col = self._dual_info.get("dlss5_color", "#9CA3AF")

        # Line 1: 多帧生成 (left) ... status (bottom-right)
        r1 = QRectF(pad + 8, bar_rect.top() + 2, self._card_w - 16, row_h - 1)
        p.setFont(lbl_font)
        p.setPen(QColor("#E5E7EB"))
        p.drawText(r1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "多帧生成")
        p.setFont(val_font)
        p.setPen(QColor(mfg_col))
        p.drawText(r1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, mfg_txt)

        # Line 2: DLSS 5 (left) ... status (bottom-right)
        r2 = QRectF(pad + 8, bar_rect.top() + row_h, self._card_w - 16, row_h - 2)
        p.setFont(lbl_font)
        p.setPen(QColor("#E5E7EB"))
        p.drawText(r2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "DLSS 5")
        p.setFont(val_font)
        p.setPen(QColor(d5_col))
        p.drawText(r2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, d5_txt)

        p.restore()
        p.end()


# =========================================================================
# 4. DLSS Swapper Compact List Row (List View Item)
# =========================================================================
class GameListRow(QFrame):
    """DLSS Swapper ListView row with 44x66 2:3 cover thumbnail, title, path & status badge."""

    clicked = Signal(object)
    double_clicked = Signal(object)
    favourite_toggled = Signal(object)
    context_menu_requested = Signal(object, QPoint)

    def __init__(
        self,
        game: GameInfo,
        mode: str = "mfg",
        is_selected: bool = False,
        is_dark: bool = True,
        badge_info: Optional[Tuple[str, str, str, bool]] = None,
        dual_info: Optional[Dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.game = game
        self.mode = mode
        self._is_selected = is_selected
        self._is_dark = is_dark
        self._badge_info = badge_info or resolve_game_badge(game, mode)
        self._dual_info = dual_info or resolve_dual_game_badges(game)

        self.setFixedHeight(74)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 12, 6)
        lay.setSpacing(12)

        # 40x60 2:3 mini cover poster
        self.lbl_thumb = QLabel()
        self.lbl_thumb.setFixedSize(40, 60)
        self.lbl_thumb.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self.lbl_thumb)

        # Title + meta column
        mid = QVBoxLayout()
        mid.setSpacing(3)
        mid.setContentsMargins(0, 2, 0, 2)

        top_line = QHBoxLayout()
        top_line.setSpacing(8)
        self.lbl_name = QLabel(game.name)
        self.lbl_name.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        top_line.addWidget(self.lbl_name)

        self.lbl_src = QLabel(game.source)
        self.lbl_src.setStyleSheet(
            f"background-color: {_source_pill_color(game.source)}; color: #ffffff;"
            "border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700; border: none;"
        )
        top_line.addWidget(self.lbl_src)

        if game.is_hidden:
            lbl_h = QLabel("已隐藏")
            lbl_h.setStyleSheet(
                "background: rgba(148,163,184,0.25); color: #94a3b8; border-radius: 4px;"
                "padding: 1px 6px; font-size: 10px; border: none;"
            )
            top_line.addWidget(lbl_h)

        top_line.addStretch(1)
        mid.addLayout(top_line)

        self.lbl_path = QLabel(game.exe_path)
        self.lbl_path.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        mid.addWidget(self.lbl_path)
        lay.addLayout(mid, 1)

        # Favorite star button (monochrome vector icon, zero emoji)
        self.btn_fav = QPushButton("")
        self.btn_fav.setFixedSize(28, 28)
        self.btn_fav.setIconSize(QSize(15, 15))
        self.btn_fav.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fav.setToolTip("收藏 / 取消收藏")
        self.btn_fav.clicked.connect(lambda: self.favourite_toggled.emit(self.game))
        lay.addWidget(self.btn_fav)

        # Right dual status pills: 多帧生成 + DLSS 5
        self.lbl_badge_mfg = QLabel()
        self.lbl_badge_mfg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.lbl_badge_mfg)

        self.lbl_badge = QLabel()
        self.lbl_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.lbl_badge)

        self._apply_dual_badges()
        self.refresh_cover()
        self._apply_style()

    def _apply_dual_badges(self):
        mfg_txt = self._dual_info.get("mfg_text", "未注入")
        mfg_col = self._dual_info.get("mfg_color", "#9CA3AF")
        d5_txt = self._dual_info.get("dlss5_text", "未注入")
        d5_col = self._dual_info.get("dlss5_color", "#9CA3AF")
        self.lbl_badge_mfg.setText(f"多帧生成: {mfg_txt}")
        self.lbl_badge_mfg.setStyleSheet(
            f"background: rgba(15, 23, 42, 0.72); color: {mfg_col};"
            f"border: 1px solid {mfg_col}; border-radius: 6px; padding: 4px 10px;"
            "font-size: 11px; font-weight: 700;"
        )
        self.lbl_badge.setText(f"DLSS 5: {d5_txt}")
        self.lbl_badge.setStyleSheet(
            f"background: rgba(15, 23, 42, 0.72); color: {d5_col};"
            f"border: 1px solid {d5_col}; border-radius: 6px; padding: 4px 10px;"
            "font-size: 11px; font-weight: 700;"
        )

    def refresh_cover(self):
        pm = GameCoverManager.instance().render_cover_pixmap(
            self.game, 40, 60, radius=5, is_dark=self._is_dark, trigger_async=True
        )
        self.lbl_thumb.setPixmap(pm)

    def set_selected(self, selected: bool):
        if self._is_selected != selected:
            self._is_selected = selected
            self._apply_style()

    def set_theme(self, is_dark: bool):
        self._is_dark = is_dark
        self.refresh_cover()
        self._apply_style()

    def set_badge_info(self, badge_info: Tuple[str, str, str, bool], dual_info: Optional[Dict[str, Any]] = None):
        self._badge_info = badge_info
        if dual_info is not None:
            self._dual_info = dual_info
        self._apply_dual_badges()

    def _apply_style(self):
        pal = fluent_palette(self._is_dark)
        if self._is_selected:
            bg = "rgba(96, 205, 255, 0.14)" if self._is_dark else "rgba(0, 103, 192, 0.09)"
            bd = f"1.5px solid {pal['accent']}"
        else:
            bg = "rgba(255, 255, 255, 0.04)" if self._is_dark else "rgba(0, 0, 0, 0.025)"
            bd = f"1px solid {pal['border']}"
        hbg = pal["hover"]
        txt = pal["text"]
        sub = pal["text_sub"]

        self.setStyleSheet(f"""
            GameListRow {{
                background-color: {bg};
                border: {bd};
                border-radius: 8px;
            }}
            GameListRow:hover {{
                background-color: {hbg};
                border-color: {pal['border_strong']};
            }}
        """)
        self.lbl_name.setStyleSheet(f"color: {txt}; background: transparent; border: none;")
        self.lbl_path.setStyleSheet(f"color: {sub}; background: transparent; border: none;")
        fav_ico = "star_filled" if self.game.is_favourite else "star"
        fav_col = "#FCE100" if self.game.is_favourite else sub
        self.btn_fav.setIcon(fluent_icon(fav_ico, fav_col, size=15))
        self.btn_fav.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                border-radius: 6px;
            }}
            QPushButton:hover {{
                background: {pal['bg2']};
            }}
        """)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.game)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_menu_requested.emit(self.game, event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.game)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


# =========================================================================
# 5. Selected Game 2:3 Poster Thumbnail (for Dashboard / Card 1 Spotlight)
# =========================================================================
class GamePosterThumbnail(QWidget):
    """
    Compact clickable 2:3 poster thumbnail for showcasing the currently selected game
    inside Dashboard Card 1 (app2_mfg) and Spotlight Header (app6_dlss5).
    """

    clicked = Signal()

    def __init__(self, width: int = 78, height: int = 117, mode: str = "mfg", is_dark: bool = True, parent=None):
        super().__init__(parent)
        self._w = width
        self._h = height
        self._mode = mode
        self._is_dark = is_dark
        self._game: Optional[GameInfo] = None
        self._badge: Tuple[str, str, str, bool] = ("MFG" if mode == "mfg" else "DLSS 5", "未选择", "#94A3B8", False)
        self._pm: Optional[QPixmap] = None
        self._hovered = False

        self.setFixedSize(width, height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击打开 DLSS Swapper 风格海报游戏库切换游戏")
        GameCoverManager.instance().cover_ready.connect(self._on_cover_ready)

    def set_theme(self, is_dark: bool):
        self._is_dark = is_dark
        self._refresh_pixmap()

    def set_game(self, game: Optional[GameInfo], badge_info: Optional[Tuple[str, str, str, bool]] = None):
        self._game = game
        if game is not None:
            self._badge = badge_info or resolve_game_badge(game, self._mode)
        else:
            self._badge = ("MFG" if self._mode == "mfg" else "DLSS 5", "未选择", "#94A3B8", False)
        self._refresh_pixmap()

    def _on_cover_ready(self, exe_key: str, _path: str):
        if self._game and (self._game.exe_path or "").lower() == exe_key:
            self._refresh_pixmap()

    def _refresh_pixmap(self):
        if self._game is not None:
            self._pm = GameCoverManager.instance().render_cover_pixmap(
                self._game, self._w, self._h, radius=8, is_dark=self._is_dark, trigger_async=True
            )
        else:
            self._pm = None
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(0.5, 0.5, self._w - 1.0, self._h - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 8.0, 8.0)
        p.save()
        p.setClipPath(clip)

        if self._pm is not None and not self._pm.isNull():
            p.drawPixmap(0, 0, self._pm)
        else:
            p.fillRect(rect, QColor("#1E293B" if self._is_dark else "#E2E8F0"))
            p.setPen(QColor("#94A3B8" if self._is_dark else "#64748B"))
            p.setFont(QFont("Microsoft YaHei UI", 8))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "未选择\n游戏")

        # Bottom mini status strip
        bar_h = 22
        bar = QRectF(0, self._h - bar_h, self._w, bar_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(10, 12, 18, 210))
        p.drawRect(bar)
        _, right_val, acc_hex, _ = self._badge
        p.setPen(QColor(acc_hex))
        f = QFont("Microsoft YaHei UI", 7, QFont.Weight.Bold)
        p.setFont(f)
        elided = QFontMetrics(f).elidedText(right_val, Qt.TextElideMode.ElideRight, self._w - 8)
        p.drawText(bar, Qt.AlignmentFlag.AlignCenter, elided)

        if self._hovered:
            p.fillRect(QRectF(0, 0, self._w, self._h - bar_h), QColor(15, 23, 42, 130))
            p.setPen(QColor("#FFFFFF"))
            p.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold))
            p.drawText(QRectF(0, 0, self._w, self._h - bar_h), Qt.AlignmentFlag.AlignCenter, "切换游戏")

        p.restore()
        # Border
        bd_color = QColor("#2F8F5B") if self._hovered else (QColor(255, 255, 255, 36) if self._is_dark else QColor(0, 0, 0, 28))
        p.setPen(QPen(bd_color, 1.6 if self._hovered else 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 8.0, 8.0)
        p.end()


# =========================================================================
# 6. Complete DLSS Swapper Style Game Library Widget
# =========================================================================
class DLSSSwapperGameLibraryWidget(QWidget):
    """
    Full DLSS Swapper style game showcase & selector widget:
      - Search bar + Status/Platform filter + Group toggle + Grid/List switch + Zoom
      - Ctrl + Mouse Wheel smooth card scaling (110px..220px)
      - Favorites section pinned on top + Library Grouping (Steam / Epic / GOG / etc.)
      - Async Steam/local cover art loading with instant stylized fallback
      - Right-click context menu (Favorite, Custom Cover, Hide, Open Dir, Copy Exe, Remove)
    """

    game_selected = Signal(object)
    game_activated = Signal(object)
    rescan_requested = Signal()
    add_manual_requested = Signal()
    add_process_requested = Signal()
    library_changed = Signal()
    path_dropped = Signal(str)  # Dragged game folder / .exe / .lnk onto poster wall

    def __init__(
        self,
        mode: str = "mfg",
        compact_mode: bool = False,
        show_action_buttons: bool = True,
        is_dark: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.mode = mode
        self.compact_mode = compact_mode
        self.show_action_buttons = show_action_buttons
        self.is_dark = is_dark

        prefs = GameCacheManager.get_ui_preferences()
        self.view_mode: str = prefs.get("view_mode", "grid")
        self.group_by_library: bool = bool(prefs.get("group_by_library", True))
        default_w = 128 if compact_mode else int(prefs.get("card_width", 152))
        self.card_width: int = max(108, min(220, default_w))
        self.show_hidden: bool = bool(prefs.get("show_hidden", False))

        self._games: List[GameInfo] = []
        self._selected_exe: str = ""
        self._cards_by_exe: Dict[str, Any] = {}
        self._grid_containers: List[FlowGridContainer] = []
        self._group_header_labels: List[QLabel] = []
        self._group_sep_lines: List[QFrame] = []
        self._dlss5_status_cache: Dict[str, Dict[str, Any]] = {}

        self._build_ui()
        self.apply_theme(is_dark)
        self.setAcceptDrops(True)

        GameCoverManager.instance().cover_ready.connect(self._on_cover_ready)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                self.path_dropped.emit(local)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8 if self.compact_mode else 10)

        # ---- Authentic DLSS Swapper Single-Row Top Command Bar (GameGridPage.xaml) ----
        # Left: Title | Center: Search | Right: Icon-over-Label AppBarButtons (zero emojis, never crowds)
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(6, 2, 4, 2)
        top_bar.setSpacing(6)

        self.lbl_page_title = QLabel("游戏库")
        self.lbl_page_title.setFont(QFont("Microsoft YaHei UI", 18 if not self.compact_mode else 14, QFont.Weight.DemiBold))
        self.lbl_page_title.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        top_bar.addWidget(self.lbl_page_title)

        top_bar.addSpacing(12)
        top_bar.addStretch(1)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setFixedHeight(32)
        self.search_input.setMinimumWidth(130)
        self.search_input.setMaximumWidth(340)
        self.search_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._search_icon_action = self.search_input.addAction(
            fluent_icon("search", is_dark=self.is_dark, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_input.textChanged.connect(self._rebuild_view)
        top_bar.addWidget(self.search_input, 2)

        top_bar.addStretch(1)

        self._appbar_buttons: List[FluentAppBarButton] = []

        if self.show_action_buttons:
            self.btn_add_manual = FluentAppBarButton("add", "添加游戏", self.is_dark, "手动选择游戏主程序 (.exe)")
            self.btn_add_manual.clicked.connect(self.add_manual_requested.emit)
            top_bar.addWidget(self.btn_add_manual)
            self._appbar_buttons.append(self.btn_add_manual)

            self.btn_refresh = FluentAppBarButton("refresh", "刷新", self.is_dark, "重新扫描本地游戏库")
            self.btn_refresh.clicked.connect(self.rescan_requested.emit)
            top_bar.addWidget(self.btn_refresh)
            self._appbar_buttons.append(self.btn_refresh)

            self.btn_add_proc = FluentAppBarButton("process", "从进程", self.is_dark, "从运行中的进程添加游戏")
            self.btn_add_proc.clicked.connect(self.add_process_requested.emit)
            top_bar.addWidget(self.btn_add_proc)
            self._appbar_buttons.append(self.btn_add_proc)

        # Hidden compatibility controls synced cleanly with WinUI Flyout Menus
        self.combo_filter = QComboBox(self)
        self.combo_filter.hide()
        self.combo_filter.addItem("全部游戏", "all")
        self.combo_filter.addItem("已收藏", "fav")
        self.combo_filter.addItem("已注入多帧生成", "mfg_injected")
        self.combo_filter.addItem("已注入 DLSS 5", "dlss5_injected")
        self.combo_filter.addItem("原生支持 DLSS-G", "qualified")
        self.combo_filter.currentIndexChanged.connect(self._rebuild_view)

        self.btn_group = QPushButton(self)
        self.btn_group.setCheckable(True)
        self.btn_group.setChecked(self.group_by_library)
        self.btn_group.hide()

        self.btn_show_hidden = QPushButton(self)
        self.btn_show_hidden.setCheckable(True)
        self.btn_show_hidden.setChecked(self.show_hidden)
        self.btn_show_hidden.hide()

        self.btn_view_grid = QPushButton(self)
        self.btn_view_grid.setCheckable(True)
        self.btn_view_grid.setChecked(self.view_mode == "grid")
        self.btn_view_grid.hide()

        self.btn_view_list = QPushButton(self)
        self.btn_view_list.setCheckable(True)
        self.btn_view_list.setChecked(self.view_mode == "list")
        self.btn_view_list.hide()

        self.btn_zoom_out = QPushButton(self)
        self.btn_zoom_out.hide()
        self.btn_zoom_in = QPushButton(self)
        self.btn_zoom_in.hide()

        # DLSS Swapper Filter AppBarButton -> Flyout Menu
        self.btn_filter_menu = FluentAppBarButton("filter", "筛选", self.is_dark, "筛选、分组与隐藏选项")
        self.btn_filter_menu.clicked.connect(self._show_filter_flyout)
        top_bar.addWidget(self.btn_filter_menu)
        self._appbar_buttons.append(self.btn_filter_menu)

        # DLSS Swapper ViewType AppBarButton -> Flyout Menu
        self.btn_view_menu = FluentAppBarButton(
            "grid" if self.view_mode == "grid" else "list",
            "视图类型",
            self.is_dark,
            "切换网格/列表视图与缩放海报大小",
        )
        self.btn_view_menu.clicked.connect(self._show_view_flyout)
        top_bar.addWidget(self.btn_view_menu)
        self._appbar_buttons.append(self.btn_view_menu)

        root.addLayout(top_bar)

        # Subtle compact summary caption (never collides)
        self.lbl_summary = QLabel("")
        self.lbl_summary.setFont(QFont("Microsoft YaHei UI", 8))
        self.lbl_summary.setContentsMargins(6, 0, 6, 0)
        self.lbl_summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.lbl_summary.setFixedHeight(16)
        root.addWidget(self.lbl_summary)

        self.lbl_hint = QLabel("")
        self.lbl_hint.setVisible(False)

        # ---- Scrollable Grid / List Area ----
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.viewport().installEventFilter(self)

        self.content_widget = QWidget()
        self.content_widget.setObjectName("DLSSSwapperGridCanvas")
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(6, 6, 8, 12)
        self.content_layout.setSpacing(14)
        self.content_layout.addStretch(1)
        self._sync_all_grid_heights()
        self.content_widget.adjustSize()
        self.scroll_area.setWidget(self.content_widget)

        root.addWidget(self.scroll_area, 1)

    def eventFilter(self, obj, event):
        if obj is self.scroll_area.viewport():
            if event.type() == QEvent.Type.Wheel:
                if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
                    delta = event.angleDelta().y()
                    if delta > 0:
                        self.adjust_card_width(14)
                    elif delta < 0:
                        self.adjust_card_width(-14)
                    return True
            elif event.type() == QEvent.Type.Resize:
                self._sync_all_grid_heights()
        return super().eventFilter(obj, event)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_all_grid_heights()

    def _sync_all_grid_heights(self):
        if not self._grid_containers:
            return
        vp_w = self.scroll_area.viewport().width()
        if vp_w < 120:
            vp_w = max(self.width() - 24, 640)
        avail = max(160, vp_w - 16)
        for gc in self._grid_containers:
            gc.sync_height_for_width(avail)
        self.content_widget.adjustSize()

    def set_games(self, games: List[GameInfo], selected_exe: Optional[str] = None):
        self._games = list(games or [])
        self._dlss5_status_cache.clear()
        if selected_exe is not None:
            self._selected_exe = selected_exe.lower()
        self._refresh_platform_filter_items()
        self._rebuild_view()

    def set_selected_game(self, exe_path: Optional[str]):
        new_key = (exe_path or "").lower()
        if new_key == self._selected_exe:
            return
        old_card = self._cards_by_exe.get(self._selected_exe)
        if old_card is not None:
            old_card.set_selected(False)
        self._selected_exe = new_key
        new_card = self._cards_by_exe.get(self._selected_exe)
        if new_card is not None:
            new_card.set_selected(True)

    def refresh_statuses(self):
        """Re-check on-disk status badges (e.g. right after injecting or restoring)."""
        self._dlss5_status_cache.clear()
        self._rebuild_view()

    def refresh_game_badge(self, game: Optional[GameInfo]):
        """Update a single game's card/row status badge in-place without rebuilding layout."""
        if not game:
            return
        tdir_k = (game.target_dir or "").lower()
        self._dlss5_status_cache.pop(tdir_k, None)
        exe_k = (game.exe_path or "").lower()
        card = self._cards_by_exe.get(exe_k)
        if card is not None and hasattr(card, "set_badge_info"):
            badge = resolve_game_badge(game, self.mode, self._dlss5_status_cache)
            dual = resolve_dual_game_badges(game, self._dlss5_status_cache)
            card.set_badge_info(badge, dual)

    def set_view_mode(self, mode: str):
        if mode not in ("grid", "list"):
            return
        self.view_mode = mode
        self.btn_view_grid.setChecked(mode == "grid")
        self.btn_view_list.setChecked(mode == "list")
        if hasattr(self, "btn_view_menu"):
            self.btn_view_menu.set_icon_name("grid" if mode == "grid" else "list")
        GameCacheManager.save_ui_preferences(view_mode=mode)
        self._rebuild_view()

    def _make_flyout_menu(self) -> QMenu:
        menu = QMenu(self)
        pal = fluent_palette(self.is_dark)
        menu.setStyleSheet(f"""
            QMenu {{
                background-color: {pal['bg1']};
                color: {pal['text']};
                border: 1px solid {pal['border_strong']};
                border-radius: 8px;
                padding: 4px;
                font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
                font-size: 12px;
            }}
            QMenu::item {{
                padding: 6px 14px;
                border-radius: 5px;
            }}
            QMenu::item:selected {{
                background-color: {pal['bg2']};
                color: {pal['accent']};
            }}
            QMenu::separator {{
                height: 1px;
                background: {pal['divider']};
                margin: 4px 8px;
            }}
        """)
        return menu

    def _show_filter_flyout(self):
        menu = self._make_flyout_menu()
        cur_flt = self.combo_filter.currentData() or "all"
        for i in range(self.combo_filter.count()):
            lbl = self.combo_filter.itemText(i)
            val = self.combo_filter.itemData(i)
            act = menu.addAction(lbl)
            act.setCheckable(True)
            act.setChecked(val == cur_flt)
            act.triggered.connect(lambda _=False, idx=i: self.combo_filter.setCurrentIndex(idx))

        menu.addSeparator()
        act_grp = menu.addAction("按游戏平台分组")
        act_grp.setCheckable(True)
        act_grp.setChecked(self.group_by_library)
        act_grp.triggered.connect(self._set_grouping_bool)

        act_hid = menu.addAction("显示已隐藏的游戏")
        act_hid.setCheckable(True)
        act_hid.setChecked(self.show_hidden)
        act_hid.triggered.connect(self._set_show_hidden_bool)

        pos = self.btn_filter_menu.mapToGlobal(QPoint(0, self.btn_filter_menu.height() + 2))
        menu.exec(pos)

    def _show_view_flyout(self):
        menu = self._make_flyout_menu()
        act_g = menu.addAction(fluent_icon("grid", is_dark=self.is_dark, size=14), "网格视图")
        act_g.setCheckable(True)
        act_g.setChecked(self.view_mode == "grid")
        act_g.triggered.connect(lambda: self.set_view_mode("grid"))

        act_l = menu.addAction(fluent_icon("list", is_dark=self.is_dark, size=14), "列表视图")
        act_l.setCheckable(True)
        act_l.setChecked(self.view_mode == "list")
        act_l.triggered.connect(lambda: self.set_view_mode("list"))

        menu.addSeparator()
        act_zi = menu.addAction(fluent_icon("zoom_in", is_dark=self.is_dark, size=14), "放大海报卡片 (Ctrl+滚轮)")
        act_zi.triggered.connect(lambda: self.adjust_card_width(18))
        act_zo = menu.addAction(fluent_icon("zoom_out", is_dark=self.is_dark, size=14), "缩小海报卡片 (Ctrl+滚轮)")
        act_zo.triggered.connect(lambda: self.adjust_card_width(-18))

        pos = self.btn_view_menu.mapToGlobal(QPoint(0, self.btn_view_menu.height() + 2))
        menu.exec(pos)

    def _set_grouping_bool(self, checked: bool):
        self.btn_group.setChecked(bool(checked))
        self._toggle_grouping()

    def _set_show_hidden_bool(self, checked: bool):
        self.btn_show_hidden.setChecked(bool(checked))
        self._toggle_show_hidden()

    def adjust_card_width(self, delta: int):
        new_w = max(108, min(220, self.card_width + delta))
        if new_w != self.card_width:
            self.card_width = new_w
            if not self.compact_mode:
                GameCacheManager.save_ui_preferences(card_width=new_w)
            if self.view_mode == "grid":
                self._rebuild_view()

    def _toggle_grouping(self):
        self.group_by_library = self.btn_group.isChecked()
        self.btn_group.setText("📁 分组" if self.group_by_library else "📑 平铺")
        GameCacheManager.save_ui_preferences(group_by_library=self.group_by_library)
        self._rebuild_view()

    def _toggle_show_hidden(self):
        self.show_hidden = self.btn_show_hidden.isChecked()
        GameCacheManager.save_ui_preferences(show_hidden=self.show_hidden)
        self._rebuild_view()

    def _refresh_platform_filter_items(self):
        cur_data = self.combo_filter.currentData() or "all"
        sources = sorted({(g.source or "本地") for g in self._games})
        self.combo_filter.blockSignals(True)
        self.combo_filter.clear()
        self.combo_filter.addItem("全部游戏", "all")
        self.combo_filter.addItem("已收藏", "fav")
        self.combo_filter.addItem("已注入多帧生成", "mfg_injected")
        self.combo_filter.addItem("已注入 DLSS 5", "dlss5_injected")
        self.combo_filter.addItem("原生支持 DLSS-G", "qualified")
        for s in sources:
            self.combo_filter.addItem(f"平台: {s}", f"src:{s}")
        idx = self.combo_filter.findData(cur_data)
        self.combo_filter.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_filter.blockSignals(False)

    def _filtered_games(self) -> List[GameInfo]:
        q = self.search_input.text().strip().lower()
        flt = self.combo_filter.currentData() or "all"
        out: List[GameInfo] = []
        for g in self._games:
            if g.is_hidden and not self.show_hidden:
                continue
            if q:
                hay = f"{g.name} {g.source} {g.exe_name} {g.exe_path}".lower()
                if q not in hay:
                    continue
            if flt == "fav" and not g.is_favourite:
                continue
            elif flt == "qualified" and g.qualification != QualificationStatus.QUALIFIED:
                continue
            elif flt == "mfg_injected":
                if not g.is_patched:
                    continue
            elif flt == "dlss5_injected":
                dual = resolve_dual_game_badges(g, self._dlss5_status_cache)
                if not dual["dlss5_injected"]:
                    continue
            elif flt == "injected":
                _, _, _, is_inj = resolve_game_badge(g, self.mode, self._dlss5_status_cache)
                if not is_inj:
                    continue
            elif isinstance(flt, str) and flt.startswith("src:"):
                if (g.source or "本地") != flt[4:]:
                    continue
            out.append(g)
        return out

    def _group_games(self, games: List[GameInfo]) -> List[Tuple[str, List[GameInfo]]]:
        """Group games in DLSS Swapper order: ★ 收藏 first, then by library (or flat)."""
        favs = sorted([g for g in games if g.is_favourite], key=lambda x: x.name.lower())
        others = [g for g in games if not g.is_favourite]

        groups: List[Tuple[str, List[GameInfo]]] = []
        if favs:
            groups.append((f"收藏 ({len(favs)})", favs))

        if not self.group_by_library:
            others_sorted = sorted(others, key=lambda x: x.name.lower())
            if others_sorted:
                header = f"全部游戏 ({len(others_sorted)})" if favs else ""
                groups.append((header, others_sorted))
            return groups

        # Platform ordering matching PC gamer priority
        order_pref = ["Steam", "Epic", "GOG", "Ubisoft", "EA", "网易", "WeGame", "手动自定义", "Custom"]
        buckets: Dict[str, List[GameInfo]] = {}
        for g in others:
            src = g.source or "本地游戏"
            buckets.setdefault(src, []).append(g)

        def _sort_key(src_name: str):
            try:
                return (0, order_pref.index(src_name), src_name.lower())
            except ValueError:
                return (1, 999, src_name.lower())

        for src_name in sorted(buckets.keys(), key=_sort_key):
            items = sorted(buckets[src_name], key=lambda x: x.name.lower())
            groups.append((f"{src_name} ({len(items)})", items))
        return groups

    def _clear_content(self):
        self._cards_by_exe.clear()
        self._grid_containers.clear()
        self._group_header_labels.clear()
        self._group_sep_lines.clear()
        while self.content_layout.count():
            item = self.content_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _rebuild_view(self):
        self._clear_content()
        visible = self._filtered_games()
        hidden_cnt = sum(1 for g in self._games if g.is_hidden)
        fav_cnt = sum(1 for g in self._games if g.is_favourite)
        mfg_cnt = sum(1 for g in self._games if g.is_patched)
        d5_cnt = sum(1 for g in self._games if resolve_dual_game_badges(g, self._dlss5_status_cache)["dlss5_injected"])
        extra = f" · 隐藏 {hidden_cnt}" if hidden_cnt else ""
        cnt_str = f"{len(visible)}/{len(self._games)}" if len(visible) != len(self._games) else f"{len(self._games)}"
        self.lbl_summary.setText(f"{cnt_str} 款 · 多帧 {mfg_cnt} · DLSS5 {d5_cnt}")
        self.lbl_summary.setToolTip(
            f"显示 {len(visible)} / 共 {len(self._games)} 款游戏 · 收藏 {fav_cnt} · "
            f"多帧生成已注入 {mfg_cnt} · DLSS 5 已注入 {d5_cnt}{extra}\n"
            f"点击封面打开注入配置面板 · 右键快捷操作 · Ctrl+滚轮缩放海报"
        )

        if not visible:
            empty = QLabel(
                "未找到匹配的游戏。\n"
                "可尝试清空搜索/筛选条件，或点击【刷新】/【添加】导入本地游戏。"
            )
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(
                f"color: {'#94A3B8' if self.is_dark else '#64748B'}; font-size: 13px; padding: 36px;"
            )
            self.content_layout.addWidget(empty)
            self.content_layout.addStretch(1)
            return

        groups = self._group_games(visible)
        hdr_color = "#E2E8F0" if self.is_dark else "#1E293B"
        line_color = "rgba(255,255,255,0.10)" if self.is_dark else "rgba(0,0,0,0.08)"

        for group_title, group_games in groups:
            if group_title:
                hdr_wrap = QWidget()
                hdr_wrap.setStyleSheet("background: transparent;")
                hl = QHBoxLayout(hdr_wrap)
                hl.setContentsMargins(2, 2, 2, 0)
                hl.setSpacing(10)
                lbl_g = QLabel(group_title)
                lbl_g.setFont(QFont("Microsoft YaHei UI", 10 if not self.compact_mode else 9, QFont.Weight.Bold))
                lbl_g.setStyleSheet(f"color: {hdr_color}; background: transparent; border: none;")
                hl.addWidget(lbl_g)
                self._group_header_labels.append(lbl_g)
                sep = QFrame()
                sep.setFrameShape(QFrame.Shape.HLine)
                sep.setStyleSheet(f"background-color: {line_color}; max-height: 1px; border: none;")
                hl.addWidget(sep, 1)
                self._group_sep_lines.append(sep)
                self.content_layout.addWidget(hdr_wrap)

            if self.view_mode == "grid":
                grid_holder = FlowGridContainer(
                    h_spacing=10 if self.compact_mode else 14,
                    v_spacing=10 if self.compact_mode else 14,
                    parent=self.content_widget,
                )
                flow = grid_holder.flow_layout
                for g in group_games:
                    exe_k = (g.exe_path or "").lower()
                    badge = resolve_game_badge(g, self.mode, self._dlss5_status_cache)
                    dual = resolve_dual_game_badges(g, self._dlss5_status_cache)
                    card = GamePosterCard(
                        game=g,
                        card_width=self.card_width,
                        mode=self.mode,
                        is_selected=(exe_k == self._selected_exe),
                        is_dark=self.is_dark,
                        badge_info=badge,
                        dual_info=dual,
                        parent=grid_holder,
                    )
                    card.clicked.connect(self._on_card_clicked)
                    card.double_clicked.connect(self._on_card_double_clicked)
                    card.favourite_toggled.connect(self._on_toggle_favourite)
                    card.context_menu_requested.connect(self._show_card_context_menu)
                    flow.addWidget(card)
                    self._cards_by_exe[exe_k] = card
                self._grid_containers.append(grid_holder)
                self.content_layout.addWidget(grid_holder)
            else:
                list_holder = QWidget(self.content_widget)
                list_holder.setStyleSheet("background: transparent;")
                list_holder.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                lv = QVBoxLayout(list_holder)
                lv.setContentsMargins(0, 0, 0, 0)
                lv.setSpacing(6)
                for g in group_games:
                    exe_k = (g.exe_path or "").lower()
                    badge = resolve_game_badge(g, self.mode, self._dlss5_status_cache)
                    dual = resolve_dual_game_badges(g, self._dlss5_status_cache)
                    row = GameListRow(
                        game=g,
                        mode=self.mode,
                        is_selected=(exe_k == self._selected_exe),
                        is_dark=self.is_dark,
                        badge_info=badge,
                        dual_info=dual,
                        parent=list_holder,
                    )
                    row.clicked.connect(self._on_card_clicked)
                    row.double_clicked.connect(self._on_card_double_clicked)
                    row.favourite_toggled.connect(self._on_toggle_favourite)
                    row.context_menu_requested.connect(self._show_card_context_menu)
                    lv.addWidget(row)
                    self._cards_by_exe[exe_k] = row
                total_h = len(group_games) * 74 + max(0, len(group_games) - 1) * 6
                list_holder.setFixedHeight(total_h)
                self.content_layout.addWidget(list_holder)

        self.content_layout.addStretch(1)
        self._sync_all_grid_heights()
        self.content_widget.adjustSize()

    def _on_card_clicked(self, game: GameInfo):
        self.set_selected_game(game.exe_path)
        self.game_selected.emit(game)

    def _on_card_double_clicked(self, game: GameInfo):
        self.set_selected_game(game.exe_path)
        self.game_selected.emit(game)
        self.game_activated.emit(game)

    def _on_toggle_favourite(self, game: GameInfo):
        game.is_favourite = not bool(game.is_favourite)
        GameCacheManager.set_game_favourite(game.exe_path, game.is_favourite)
        self._rebuild_view()
        self.library_changed.emit()

    def _on_toggle_hidden(self, game: GameInfo):
        game.is_hidden = not bool(game.is_hidden)
        GameCacheManager.set_game_hidden(game.exe_path, game.is_hidden)
        self._rebuild_view()
        self.library_changed.emit()

    def _on_set_custom_cover(self, game: GameInfo):
        img_path, _ = QFileDialog.getOpenFileName(
            self,
            f"为《{game.name}》选择自定义封面图 (推荐 2:3 竖版海报)",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not img_path:
            return
        saved = GameCoverManager.instance().import_custom_cover(game.exe_path, img_path)
        if saved:
            game.custom_cover_image = saved
            GameCacheManager.set_custom_cover(game.exe_path, saved)
            card = self._cards_by_exe.get((game.exe_path or "").lower())
            if card is not None:
                card.refresh_cover()
            self.library_changed.emit()

    def _on_clear_custom_cover(self, game: GameInfo):
        game.custom_cover_image = None
        GameCacheManager.set_custom_cover(game.exe_path, None)
        GameCoverManager.instance().invalidate_game(game.exe_path)
        card = self._cards_by_exe.get((game.exe_path or "").lower())
        if card is not None:
            card.refresh_cover()
        self.library_changed.emit()

    def _on_remove_custom_game(self, game: GameInfo):
        if GameCacheManager.remove_custom_game(game.exe_path):
            self._games = [g for g in self._games if g.exe_path.lower() != game.exe_path.lower()]
            self._rebuild_view()
            self.library_changed.emit()

    def _show_card_context_menu(self, game: GameInfo, global_pos: QPoint):
        menu = self._make_flyout_menu()
        d = self.is_dark

        act_sel = menu.addAction(fluent_icon("sliders", is_dark=d, size=14), "打开注入配置面板")
        act_sel.triggered.connect(lambda: self._on_card_clicked(game))

        act_fav = menu.addAction(
            fluent_icon("star" if game.is_favourite else "star_filled", is_dark=d, size=14),
            "取消收藏" if game.is_favourite else "收藏并置顶",
        )
        act_fav.triggered.connect(lambda: self._on_toggle_favourite(game))

        menu.addSeparator()

        act_cov = menu.addAction(fluent_icon("image", is_dark=d, size=14), "设置自定义封面图...")
        act_cov.triggered.connect(lambda: self._on_set_custom_cover(game))

        if game.custom_cover_image:
            act_clr = menu.addAction(fluent_icon("rotate_ccw", is_dark=d, size=14), "恢复默认封面图")
            act_clr.triggered.connect(lambda: self._on_clear_custom_cover(game))

        act_hid = menu.addAction(
            fluent_icon("eye" if game.is_hidden else "eye_off", is_dark=d, size=14),
            "取消隐藏此游戏" if game.is_hidden else "在游戏库中隐藏",
        )
        act_hid.triggered.connect(lambda: self._on_toggle_hidden(game))

        menu.addSeparator()

        act_dir = menu.addAction(fluent_icon("folder", is_dark=d, size=14), "打开游戏注入目录")
        act_dir.triggered.connect(lambda: self._open_dir(game.target_dir or game.install_dir))

        act_cp = menu.addAction(fluent_icon("copy", is_dark=d, size=14), "复制主程序完整路径")
        act_cp.triggered.connect(lambda: QApplication.clipboard().setText(game.exe_path))

        if game.source in ("手动自定义", "Custom"):
            menu.addSeparator()
            act_rm = menu.addAction(fluent_icon("trash", is_dark=d, size=14), "移除手动添加的游戏")
            act_rm.triggered.connect(lambda: self._on_remove_custom_game(game))

        menu.exec(global_pos)

    @staticmethod
    def _open_dir(path: str):
        if path and os.path.isdir(path):
            try:
                os.startfile(path)
            except Exception:
                pass

    def _on_cover_ready(self, exe_key: str, _cover_path: str):
        card = self._cards_by_exe.get(exe_key)
        if card is not None:
            card.refresh_cover()

    def apply_theme(self, is_dark: bool):
        self.is_dark = is_dark
        pal = fluent_palette(is_dark)

        self.lbl_page_title.setStyleSheet(f"color: {pal['text']}; background: transparent; border: none;")
        self.lbl_summary.setStyleSheet(f"color: {pal['text_muted']}; background: transparent; border: none;")
        self.lbl_hint.setStyleSheet(f"color: {pal['text_muted']}; background: transparent; border: none;")

        if hasattr(self, "_search_icon_action"):
            self._search_icon_action.setIcon(fluent_icon("search", pal["text_muted"], size=14))

        self.search_input.setStyleSheet(f"""
            QLineEdit {{
                background-color: {pal['bg2']};
                color: {pal['text']};
                border: 1px solid {pal['border']};
                border-bottom: 1px solid {pal['border_strong']};
                border-radius: 5px;
                padding: 4px 10px;
                font-size: 12px;
            }}
            QLineEdit:focus {{
                background-color: {pal['bg1']};
                border: 1px solid {pal['border']};
                border-bottom: 2px solid {pal['accent']};
            }}
        """)

        for b in getattr(self, "_appbar_buttons", []):
            b.apply_theme(is_dark)

        sb_qss = SCROLLBAR_DARK_QSS if is_dark else SCROLLBAR_LIGHT_QSS
        self.scroll_area.setStyleSheet(
            sb_qss + "\nQScrollArea, QScrollArea > QWidget, QWidget#DLSSSwapperGridCanvas { background: transparent; border: none; }"
        )
        self.scroll_area.viewport().setStyleSheet("background: transparent;")

        hdr_color = pal["text"]
        line_color = pal["divider"]
        for lbl_g in self._group_header_labels:
            lbl_g.setStyleSheet(f"color: {hdr_color}; background: transparent; border: none;")
        for sep in self._group_sep_lines:
            sep.setStyleSheet(f"background-color: {line_color}; max-height: 1px; border: none;")

        for card in self._cards_by_exe.values():
            card.set_theme(is_dark)


# =========================================================================
# 7. Spacious Modal Game Library Picker Dialog (for DLSS 5 "⤢ 大窗浏览")
# =========================================================================
class DLSSSwapperGamePickerDialog(QDialog):
    """Spacious DLSS Swapper style full-library modal dialog for browsing large game libraries."""

    def __init__(
        self,
        games: List[GameInfo],
        selected_exe: Optional[str] = None,
        mode: str = "dlss5",
        is_dark: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.is_dark = is_dark
        self.picked_game: Optional[GameInfo] = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            w = max(860, min(1160, int(avail.width() * 0.80)))
            h = max(600, min(800, int(avail.height() * 0.82)))
            self.resize(w, h)
            self.move(
                avail.left() + max(0, (avail.width() - w) // 2),
                avail.top() + max(0, (avail.height() - h) // 2),
            )
        else:
            self.resize(980, 680)

        bg = "#1E1F22" if is_dark else "#FFFFFF"
        bd = "#3A3A3A" if is_dark else "#D4D4D4"
        fg = "#F8FAFC" if is_dark else "#111827"
        sub = "#94A3B8" if is_dark else "#64748B"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        card = QFrame()
        card.setStyleSheet(f"QFrame {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 14px; }}")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(20, 16, 20, 16)
        cl.setSpacing(12)

        hdr = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        lbl_t = QLabel("游戏库")
        lbl_t.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {fg}; border: none;")
        lbl_s = QLabel("单击预览选中，双击应用为当前目标游戏 · 支持自定义封面、收藏、分组与滚轮缩放")
        lbl_s.setStyleSheet(f"font-size: 11px; color: {sub}; border: none;")
        title_box.addWidget(lbl_t)
        title_box.addWidget(lbl_s)
        hdr.addLayout(title_box, 1)

        btn_x = QPushButton("")
        btn_x.setIcon(fluent_icon("close", sub, size=14))
        btn_x.setIconSize(QSize(14, 14))
        btn_x.setFixedSize(28, 28)
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; }}"
            "QPushButton:hover { background: rgba(239,68,68,0.16); }"
        )
        btn_x.clicked.connect(self.reject)
        hdr.addWidget(btn_x)
        cl.addLayout(hdr)

        self.library = DLSSSwapperGameLibraryWidget(
            mode=mode,
            compact_mode=False,
            show_action_buttons=False,
            is_dark=is_dark,
            parent=card,
        )
        self.library.set_games(games, selected_exe)
        self.library.game_selected.connect(self._on_selected)
        self.library.game_activated.connect(self._on_activated)
        cl.addWidget(self.library, 1)

        foot = QHBoxLayout()
        self.lbl_picked = QLabel("请选择一款游戏")
        self.lbl_picked.setStyleSheet(f"color: {sub}; font-size: 12px; border: none;")
        foot.addWidget(self.lbl_picked, 1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedHeight(34)
        btn_cancel.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {fg}; border: 1px solid {bd}; border-radius: 6px; padding: 0 18px; }}"
        )
        btn_cancel.clicked.connect(self.reject)
        foot.addWidget(btn_cancel)

        self.btn_confirm = QPushButton("确认选择")
        self.btn_confirm.setFixedHeight(34)
        self.btn_confirm.setEnabled(False)
        self.btn_confirm.setStyleSheet(
            "QPushButton { background-color: #0078D4; color: #FFFFFF; border: none; border-radius: 6px; padding: 0 22px; font-weight: 600; }"
            "QPushButton:hover { background-color: #198CE6; }"
            "QPushButton:disabled { background-color: #555555; }"
        )
        self.btn_confirm.clicked.connect(self.accept)
        foot.addWidget(self.btn_confirm)

        cl.addLayout(foot)
        outer.addWidget(card)

    def _on_selected(self, game: GameInfo):
        self.picked_game = game
        self.lbl_picked.setText(f"已选中: {game.name} ({game.source})")
        self.btn_confirm.setEnabled(True)

    def _on_activated(self, game: GameInfo):
        self.picked_game = game
        self.accept()
