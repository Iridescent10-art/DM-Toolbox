# -*- coding: utf-8 -*-
"""
App 5 Fluent Page: JXR HDR 转换器 (jxr_page)
保留外部独立进程 JxrConverter.exe 启动方式与原始图标，设计为极简 Win11 Fluent 落地页：
- 支持拖拽 .jxr 文件或文件夹直接传参启动 JxrConverter.exe
- 一键打开程序、选择文件/文件夹传参启动、打开输出目录
- 实时展示与工具箱同步后的深浅色主题状态（apps/app5_jxr/settings.json）
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QVBoxLayout, QHBoxLayout, QLabel, QFileDialog
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import (
    FluentIcon as FIF,
    ElevatedCardWidget,
    SettingCardGroup,
    PushSettingCard,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
    StrongBodyLabel,
    BodyLabel,
    CaptionLabel,
    InfoBadge,
)

from dm_ui_core import DMModulePage, DMStandaloneWindow, DM_THEME_SIGNAL
from common.config_manager import get_global_theme

JXR_DIR = Path(__file__).resolve().parent
JXR_EXE = JXR_DIR / "JxrConverter.exe"
JXR_SETTINGS = JXR_DIR / "settings.json"
JXR_ICON_PNG = ROOT_DIR / "common" / "assets" / "jxr_icon.png"
JXR_ICON_ICO = JXR_DIR / "app.ico"


def sync_jxr_theme_setting(effective_theme: Optional[str] = None) -> str:
    """Sync DM-Toolbox effective theme ('dark'/'light') into apps/app5_jxr/settings.json."""
    theme = (effective_theme or get_global_theme()).lower()
    theme = "dark" if theme == "dark" else "light"
    try:
        if JXR_SETTINGS.exists():
            data = json.loads(JXR_SETTINGS.read_text(encoding="utf-8"))
        else:
            data = {}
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


class JXRModulePage(DMModulePage):
    """Minimalist Fluent landing page for external JxrConverter.exe with drag-and-drop launch."""

    def __init__(self, parent=None):
        super().__init__(
            page_id="jxr_page",
            title="JXR HDR 转换器",
            subtitle="将 Windows HDR 截图 (JPEG XR / .jxr) 批量转换为 Ultra HDR JPEG 或 SDR PNG，支持 EXIF/XMP 与 Gainmap 元数据",
            parent=parent,
        )
        self.setAcceptDrops(True)
        self._proc: Optional[subprocess.Popen] = None

    def init_ui(self) -> None:
        # Page header actions (max 2)
        self.btn_open_output = PushButton("打开输出目录", self.header, FIF.FOLDER)
        self.btn_open_output.clicked.connect(self._open_output_dir)
        self.header.add_action(self.btn_open_output)

        self.btn_launch_top = PrimaryPushButton("打开转换器", self.header, FIF.PLAY)
        self.btn_launch_top.clicked.connect(lambda: self.launch_converter([]))
        self.header.add_action(self.btn_launch_top)

        # 1. Hero Drag-and-Drop Launch Card
        self.drop_card = ElevatedCardWidget(self.view)
        self.drop_card.setAcceptDrops(True)
        d_lay = QVBoxLayout(self.drop_card)
        d_lay.setContentsMargins(28, 28, 28, 28)
        d_lay.setSpacing(14)
        d_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Original icon
        self.lbl_icon = QLabel(self.drop_card)
        self.lbl_icon.setFixedSize(64, 64)
        self.lbl_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_src = JXR_ICON_PNG if JXR_ICON_PNG.exists() else JXR_ICON_ICO
        if icon_src.exists():
            pix = QPixmap(str(icon_src)).scaled(
                64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            self.lbl_icon.setPixmap(pix)
        d_lay.addWidget(self.lbl_icon, 0, Qt.AlignmentFlag.AlignCenter)

        title_lbl = SubtitleLabel("拖拽 .jxr 截图或文件夹到此处", self.drop_card)
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d_lay.addWidget(title_lbl)

        desc_lbl = BodyLabel(
            "拖入单个或多个 .jxr 文件 / 包含截图的文件夹后，将直接作为启动参数传递给独立高性能进程 JxrConverter.exe。",
            self.drop_card,
        )
        desc_lbl.setWordWrap(True)
        desc_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d_lay.addWidget(desc_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.btn_launch_main = PrimaryPushButton("启动 JXR HDR 转换器", self.drop_card, FIF.PLAY)
        self.btn_launch_main.clicked.connect(lambda: self.launch_converter([]))
        btn_row.addWidget(self.btn_launch_main)

        self.btn_pick_files = PushButton("选择 .jxr 文件并启动", self.drop_card, FIF.DOCUMENT)
        self.btn_pick_files.clicked.connect(self._pick_files_and_launch)
        btn_row.addWidget(self.btn_pick_files)

        self.btn_pick_folder = PushButton("选择截图文件夹并启动", self.drop_card, FIF.FOLDER_ADD)
        self.btn_pick_folder.clicked.connect(self._pick_folder_and_launch)
        btn_row.addWidget(self.btn_pick_folder)

        d_lay.addLayout(btn_row)

        # Status badge row
        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        status_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_badge_holder = QHBoxLayout()
        self.status_badge_holder.setContentsMargins(0, 0, 0, 0)
        status_row.addLayout(self.status_badge_holder)
        d_lay.addLayout(status_row)

        self.content_layout.addWidget(self.drop_card)

        # 2. Synced Theme & Engine Info Group
        self.grp_info = SettingCardGroup("运行环境与主题同步状态", self.view)

        self.card_theme_sync = PushSettingCard(
            "立即同步主题",
            FIF.BRUSH,
            "主题同步状态",
            "自动与 DM工具箱保持一致",
            parent=self.grp_info,
        )
        self.card_theme_sync.clicked.connect(self._sync_theme_now)
        self.grp_info.addSettingCard(self.card_theme_sync)

        self.card_engine_info = PushSettingCard(
            "定位程序目录",
            FIF.APPLICATION,
            "独立引擎进程",
            str(JXR_EXE),
            parent=self.grp_info,
        )
        self.card_engine_info.clicked.connect(self._open_jxr_dir)
        self.grp_info.addSettingCard(self.card_engine_info)

        self.card_output_info = PushSettingCard(
            "打开输出目录",
            FIF.FOLDER,
            "转换输出目录",
            "读取 settings.json 中...",
            parent=self.grp_info,
        )
        self.card_output_info.clicked.connect(self._open_output_dir)
        self.grp_info.addSettingCard(self.card_output_info)

        self.content_layout.addWidget(self.grp_info)
        self.content_layout.addStretch(1)

        DM_THEME_SIGNAL.theme_changed.connect(self._on_global_theme_changed)

    def init_data(self) -> None:
        self._refresh_status()

    def on_page_entered(self) -> None:
        super().on_page_entered()
        self._refresh_status()

    def _on_global_theme_changed(self, effective_theme: str) -> None:
        sync_jxr_theme_setting(effective_theme)
        self._refresh_status()

    def _sync_theme_now(self) -> None:
        synced = sync_jxr_theme_setting()
        self._refresh_status()
        label = "深色模式 (dark)" if synced == "dark" else "浅色模式 (light)"
        self.show_success("主题已同步", f"已将 {label} 写入 apps/app5_jxr/settings.json")

    def _refresh_status(self) -> None:
        cfg = read_jxr_settings()
        theme_val = str(cfg.get("Theme", get_global_theme())).lower()
        theme_cn = "深色模式 (dark)" if theme_val == "dark" else "浅色模式 (light)"
        self.card_theme_sync.setContent(f"已同步至 settings.json · 当前主题：{theme_cn}")

        out_dir = cfg.get("OutputDirectory") or str(JXR_DIR / "输出")
        self.card_output_info.setContent(str(out_dir))

        while self.status_badge_holder.count():
            item = self.status_badge_holder.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not JXR_EXE.exists():
            badge = InfoBadge.error("未检测到 JxrConverter.exe", self.drop_card)
            self.card_engine_info.setContent(f"缺失程序文件：{JXR_EXE}")
        elif self._proc is not None and self._proc.poll() is None:
            badge = InfoBadge.success(f"转换器运行中 (PID {self._proc.pid})", self.drop_card)
            self.card_engine_info.setContent(f"独立进程已就绪 · {JXR_EXE}")
        else:
            badge = InfoBadge.attension(f"就绪 · 主题已同步 ({'深色' if theme_val == 'dark' else '浅色'})", self.drop_card)
            self.card_engine_info.setContent(f"独立进程已就绪 · {JXR_EXE}")
        self.status_badge_holder.addWidget(badge)

    def launch_converter(self, paths: List[str]) -> None:
        if not JXR_EXE.exists():
            self.show_error("启动失败", f"未找到 JxrConverter.exe：\n{JXR_EXE}")
            return
        sync_jxr_theme_setting()
        cmd = [str(JXR_EXE)] + [str(p) for p in paths if p]
        try:
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(JXR_DIR),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._refresh_status()
            if paths:
                self.show_success("已传参启动 JXR 转换器", f"已传递 {len(paths)} 个文件/文件夹参数 (PID {self._proc.pid})")
            else:
                self.show_success("已启动 JXR HDR 转换器", f"独立进程已启动 (PID {self._proc.pid})")
        except Exception as exc:
            self.show_error("启动异常", str(exc))

    def _pick_files_and_launch(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择一个或多个 JXR HDR 截图文件",
            "",
            "JPEG XR 图像 (*.jxr);;所有文件 (*.*)",
        )
        if files:
            self.launch_converter(files)

    def _pick_folder_and_launch(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择包含 JXR 截图的文件夹")
        if folder:
            self.launch_converter([folder])

    def _open_output_dir(self) -> None:
        cfg = read_jxr_settings()
        out_dir = Path(cfg.get("OutputDirectory") or (JXR_DIR / "输出"))
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer.exe", str(out_dir)])
        except Exception as exc:
            self.show_error("打开目录失败", str(exc))

    def _open_jxr_dir(self) -> None:
        try:
            subprocess.Popen(["explorer.exe", str(JXR_DIR)])
        except Exception as exc:
            self.show_error("打开目录失败", str(exc))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths: List[str] = []
        for url in event.mimeData().urls():
            fp = url.toLocalFile()
            if not fp:
                continue
            p = Path(fp)
            if p.is_dir() or p.suffix.lower() == ".jxr":
                paths.append(str(p))
        if paths:
            self.launch_converter(paths)
        else:
            self.show_warning("文件类型不支持", "请拖入 .jxr 文件或包含 .jxr 截图的文件夹。")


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
