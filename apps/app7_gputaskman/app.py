# -*- coding: utf-8 -*-
"""
App 7 Standalone Runner: GPU 任务管理器
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import FluentIcon as FIF

from dm_ui_core import DMStandaloneWindow
from apps.app7_gputaskman.fluent_page import GpuTaskManagerPage


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    page = GpuTaskManagerPage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - GPU 任务管理器",
        nav_icon=FIF.PIE_SINGLE,
        nav_text="GPU 任务管理器",
        width=1220,
        height=780,
    )
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
