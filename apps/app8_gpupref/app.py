# -*- coding: utf-8 -*-
"""
App 8 Standalone Runner: 显卡显存分配助手 (GPU Preference & VRAM Optimizer)
========================================================================
遵循 QFluentWidgets (FluentWindow + Win11 Mica + #2EC27E 强调色 + 深/浅主题切换)
既可在当前仓库内独立调试运行，也作为 PyInstaller 单文件 exe 的唯一入口。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

# 兼容 PyInstaller 冻结运行与源码直接运行
if getattr(sys, "frozen", False):
    BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
else:
    BASE_DIR = Path(__file__).resolve().parents[2]
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))

from qfluentwidgets import (
    FluentIcon as FIF,
    FluentWindow,
    NavigationItemPosition,
    Theme,
    isDarkTheme,
    setTheme,
    setThemeColor,
)

from apps.app8_gpupref.fluent_page import GpuPrefPage

ACCENT_COLOR = "#2EC27E"


class GpuPrefStandaloneWindow(FluentWindow):
    """独立运行时的 Win11 Fluent 主窗体（含 Mica 材质与底栏明暗主题切换）。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("显卡显存分配助手 — 双显卡显存优化 (Fluent)")
        self.resize(1160, 760)
        self.setMinimumSize(920, 620)
        self.setMicaEffectEnabled(True)

        # 查找图标（依次兼容仓库与冻结目录）
        for cand in (
            BASE_DIR / "common" / "assets" / "app_icon.png",
            BASE_DIR / "common" / "assets" / "app_icon.ico",
            Path(__file__).resolve().parent / "app_icon.ico",
        ):
            if cand.exists():
                self.setWindowIcon(QIcon(str(cand)))
                break

        setTheme(Theme.AUTO)
        setThemeColor(ACCENT_COLOR)

        self.page = GpuPrefPage(self)
        self.addSubInterface(
            self.page,
            FIF.IOT,
            "显存分配助手",
            NavigationItemPosition.TOP,
        )

        # 底部固定区：明暗主题一键切换（对齐 DM-Toolbox 规范）
        self.navigationInterface.addItem(
            routeKey="toggle_theme",
            icon=FIF.CONSTRACT,
            text="切换明暗主题",
            onClick=self._toggle_theme,
            selectable=False,
            position=NavigationItemPosition.BOTTOM,
        )

        self.page.on_page_entered()

    def _toggle_theme(self) -> None:
        setTheme(Theme.LIGHT if isDarkTheme() else Theme.DARK)

    def closeEvent(self, event) -> None:
        try:
            self.page.cleanup()
        except Exception:
            pass
        super().closeEvent(event)


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("显卡显存分配助手")
    win = GpuPrefStandaloneWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
