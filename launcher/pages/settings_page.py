# -*- coding: utf-8 -*-
"""
DM-Toolbox 数据与设置页 (settings_page)
收拢原主页顶栏与底栏所有全局功能：
- 外观设置（跟随系统 / 浅色 / 深色，同步写入 app5_jxr/settings.json）与 Win11 Mica 材质开关
- 缓存占用统计与「打开数据中心」(%APPDATA%/ToolboxMaster/)
- 「还原与清理」（先统一调用所有已加载页面 cleanup() 释放句柄与监听，再清缓存并从 defaults/ 还原）
- 智能测速优选与「检查更新」
- 关于、存储规范、开源致谢与反作弊免责声明
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional, List, Dict, Any, Callable

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QVBoxLayout, QHBoxLayout, QWidget, QFileDialog

from qfluentwidgets import (
    FluentIcon as FIF,
    InfoBadge,
    SettingCard,
    SettingCardGroup,
    PushSettingCard,
    PrimaryPushSettingCard,
    SwitchSettingCard,
    HeaderCardWidget,
    BodyLabel,
    CaptionLabel,
    Slider,
    StateToolTip,
    HyperlinkButton,
    isDarkTheme,
)

from dm_ui_core import DMModulePage, DMComboSettingCard, apply_fluent_theme, DM_THEME_SIGNAL
from common.config_manager import (
    TOOLBOX_ROOT,
    get_total_cache_size_mb,
    get_global_theme_mode,
    reset_all_data,
)
from common.launcher_settings import (
    get_launcher_settings,
    is_system_autostart_registered,
    save_launcher_settings,
    set_auto_start,
    set_minimize_to_tray_on_close,
)
from common.wallpaper_manager import (
    GLOBAL_WALLPAPER_NOTIFIER,
    USER_WALLPAPERS_DIR,
    cleanup_unused_wallpapers,
    import_user_wallpaper,
    list_available_wallpapers,
    load_wallpaper_config,
    save_wallpaper_config,
)
from common.app_updater import (
    APP_UPDATE_SIGNAL,
    MIRROR_SOURCES,
    format_speedtest_summary,
    get_updater_config,
    save_updater_config,
    MirrorSpeedTestWorker,
    show_update_dialog,
)
from common.version import APP_NAME, APP_VERSION, GITHUB_WEB_RELEASES

ROOT_DIR = Path(__file__).resolve().parent.parent.parent


class _ResetDataWorker(QThread):
    finished_result = Signal(bool, str, float)

    def __init__(self, defaults_dir: Path, parent=None):
        super().__init__(parent)
        self._defaults_dir = defaults_dir

    def run(self):
        try:
            cleanup_unused_wallpapers()
            ok, msg, freed_mb = reset_all_data(self._defaults_dir)
            self.finished_result.emit(ok, msg, freed_mb)
        except Exception as exc:
            self.finished_result.emit(False, f"重置数据时发生异常: {exc}", 0.0)


class _WallpaperTintSettingCard(SettingCard):
    """Native Fluent SettingCard hosting an inline horizontal Slider and live % label."""

    tintChanged = Signal(int)

    def __init__(self, icon, title: str, content: str, parent=None):
        super().__init__(icon, title, content, parent)
        self.slider = Slider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(0, 90)
        self.slider.setFixedWidth(180)

        self.value_label = BodyLabel("60%", self)
        self.value_label.setFixedWidth(42)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.hBoxLayout.addWidget(self.slider, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(8)
        self.hBoxLayout.addWidget(self.value_label, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)

        self.slider.valueChanged.connect(self._on_val)

    def _on_val(self, val: int) -> None:
        self.value_label.setText(f"{val}%")
        self.tintChanged.emit(val)

    def set_percent(self, pct: int) -> None:
        clamped = max(0, min(90, int(pct)))
        self.slider.blockSignals(True)
        self.slider.setValue(clamped)
        self.value_label.setText(f"{clamped}%")
        self.slider.blockSignals(False)


class _UpdateStatusDot(QWidget):
    """Anti-aliased inline status dot displayed next to new-version pill in SettingsPage."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FF4D4F"))
        painter.drawEllipse(1, 1, 8, 8)


class SettingsPage(DMModulePage):
    """Global Data Center, Updater, Theme & About Settings Page."""

    def __init__(
        self,
        cleanup_pages_callback: Optional[Callable[[], None]] = None,
        parent=None,
    ):
        super().__init__(
            page_id="settings_page",
            title="数据与设置",
            subtitle="管理全局外观主题、启动与窗口行为、AppData 数据中心、智能测速镜像、云端更新与合规声明",
            parent=parent,
        )
        self._cleanup_pages_callback = cleanup_pages_callback
        self._preloaded_releases: List[Dict[str, Any]] = []
        self._pending_update_tag: str = ""
        self._reset_worker: Optional[_ResetDataWorker] = None
        self._speed_worker: Optional[MirrorSpeedTestWorker] = None
        self._state_tip: Optional[StateToolTip] = None
        self._syncing_theme_combo = False
        self._syncing_wallpaper_ui = False
        self._syncing_launcher_prefs = False
        self._signals_connected = False
        self._wallpaper_choices: List[Dict[str, Any]] = []
        self._tint_save_timer = QTimer(self)
        self._tint_save_timer.setSingleShot(True)
        self._tint_save_timer.setInterval(200)
        self._tint_save_timer.timeout.connect(self._commit_wallpaper_tint)

    def set_preloaded_releases(self, latest_tag: str, releases: Optional[List[Dict[str, Any]]] = None) -> None:
        if releases is not None:
            self._preloaded_releases = list(releases)
        self._pending_update_tag = str(latest_tag or "").strip()
        self._apply_update_badge_ui()

    def _apply_update_badge_ui(self) -> None:
        if not self.is_initialized or not hasattr(self, "card_check_update"):
            return
        tag = self._pending_update_tag
        if tag:
            if hasattr(self, "update_status_dot"):
                self.update_status_dot.show()
            if hasattr(self, "badge_new_version"):
                self.badge_new_version.setText(f"发现新版本 {tag}")
                self.badge_new_version.show()
            self.card_check_update.setContent(
                f"检测到官方新版本 {tag}（当前 v{APP_VERSION}），点击查看更新日志并一键升级"
            )
            self.card_check_update.button.setText(f"立即升级 {tag}")
        else:
            if hasattr(self, "update_status_dot"):
                self.update_status_dot.hide()
            if hasattr(self, "badge_new_version"):
                self.badge_new_version.hide()
            self.card_check_update.setContent(
                "检查 GitHub 官方发布的最新版本，支持增量热更新与完整安装包升级"
            )
            self.card_check_update.button.setText("检查更新")

    def init_ui(self) -> None:
        # =====================================================================
        # 1. 外观与主题
        # =====================================================================
        self.grp_appearance = SettingCardGroup("外观与主题", self.view)

        self._theme_modes = [("auto", "跟随系统"), ("light", "浅色模式"), ("dark", "深色模式")]
        self.card_theme = DMComboSettingCard(
            FIF.BRUSH,
            "应用主题",
            "统一切换主窗体与所有模块页面主题，并自动同步至 JXR HDR 转换器",
            texts=[label for _, label in self._theme_modes],
            parent=self.grp_appearance,
        )
        self.card_theme.currentIndexChanged.connect(self._on_theme_combo_changed)
        self.grp_appearance.addSettingCard(self.card_theme)

        self.card_mica = SwitchSettingCard(
            FIF.TRANSPARENT,
            "Windows 11 原生 Mica 材质",
            "关闭自定义壁纸后生效；在 Win11 上启用半透明云母背景，Win10 自动降级为 Fluent 纯色背景",
            parent=self.grp_appearance,
        )
        self.card_mica.setChecked(True)
        self.card_mica.checkedChanged.connect(self._on_mica_toggled)
        self.grp_appearance.addSettingCard(self.card_mica)

        self.card_wallpaper_enable = SwitchSettingCard(
            FIF.PHOTO,
            "启用背景壁纸",
            "以 Cover 模式全屏铺满窗口底层，通过预渲染缓存绘制以保障界面 60fps 流畅度",
            parent=self.grp_appearance,
        )
        self.card_wallpaper_enable.checkedChanged.connect(self._on_wallpaper_toggled)
        self.grp_appearance.addSettingCard(self.card_wallpaper_enable)

        self.card_wallpaper_preset = DMComboSettingCard(
            FIF.PALETTE,
            "壁纸选择 (预设 / 本地导入)",
            "切换内置 4K 预设或已持久化到 AppData 的自定义图片",
            texts=[],
            parent=self.grp_appearance,
        )
        self.card_wallpaper_preset.currentIndexChanged.connect(self._on_wallpaper_preset_changed)
        self.grp_appearance.addSettingCard(self.card_wallpaper_preset)

        self.card_wallpaper_import = PushSettingCard(
            "导入本地图片",
            FIF.FOLDER_ADD,
            "导入本地自定义壁纸",
            f"支持 PNG / JPG / WEBP / BMP，导入后将复制持久化到 {USER_WALLPAPERS_DIR}",
            parent=self.grp_appearance,
        )
        self.card_wallpaper_import.clicked.connect(self._on_import_wallpaper_clicked)
        self.grp_appearance.addSettingCard(self.card_wallpaper_import)

        self.card_wallpaper_tint = _WallpaperTintSettingCard(
            FIF.BRIGHTNESS,
            "背景遮罩浓度 (可读性保护)",
            "实时调节壁纸上方半透明遮罩浓度（默认 60%，避免明亮背景干扰前景文字阅读）",
            parent=self.grp_appearance,
        )
        self.card_wallpaper_tint.tintChanged.connect(self._on_wallpaper_tint_changed)
        self.grp_appearance.addSettingCard(self.card_wallpaper_tint)

        self.content_layout.addWidget(self.grp_appearance)

        # =====================================================================
        # 1.5 启动与窗口行为
        # =====================================================================
        self.grp_behavior = SettingCardGroup("启动与窗口行为", self.view)

        self.card_auto_start = SwitchSettingCard(
            FIF.POWER_BUTTON,
            "开机自动启动",
            "默认关闭；开启后将在 Windows 登录时自动启动 DM工具箱（优先通过系统计划任务以管理员权限静默自启）",
            parent=self.grp_behavior,
        )
        self.card_auto_start.setChecked(False)
        self.card_auto_start.checkedChanged.connect(self._on_auto_start_changed)
        self.grp_behavior.addSettingCard(self.card_auto_start)

        self.card_minimize_to_tray = SwitchSettingCard(
            FIF.MINIMIZE,
            "关闭后最小化软件",
            "默认关闭；开启后点击右上角关闭按钮将最小化到系统托盘后台运行，可通过托盘图标恢复或右键彻底退出",
            parent=self.grp_behavior,
        )
        self.card_minimize_to_tray.setChecked(False)
        self.card_minimize_to_tray.checkedChanged.connect(self._on_minimize_to_tray_changed)
        self.grp_behavior.addSettingCard(self.card_minimize_to_tray)

        self.content_layout.addWidget(self.grp_behavior)

        # =====================================================================
        # 2. 数据中心与清理
        # =====================================================================
        self.grp_data = SettingCardGroup("数据中心与清理", self.view)

        self.card_data_dir = PushSettingCard(
            "打开数据中心",
            FIF.FOLDER,
            "AppData 独立存储目录",
            f"路径: {TOOLBOX_ROOT} · 缓存占用计算中...",
            parent=self.grp_data,
        )
        self.card_data_dir.clicked.connect(self._open_data_center)
        self.grp_data.addSettingCard(self.card_data_dir)

        self.card_reset = PushSettingCard(
            "还原与清理",
            FIF.DELETE,
            "还原默认设置与清理缓存",
            "先安全释放全部已加载模块的句柄与文件监听，再清空缓存并从 defaults/ 还原出厂配置",
            parent=self.grp_data,
        )
        self.card_reset.clicked.connect(self._on_reset_clicked)
        self.grp_data.addSettingCard(self.card_reset)

        self.content_layout.addWidget(self.grp_data)

        # =====================================================================
        # 3. 更新与镜像测速
        # =====================================================================
        self.grp_update = SettingCardGroup("版本更新与镜像优选", self.view)

        self.card_mirror = DMComboSettingCard(
            FIF.GLOBE,
            "下载加速节点",
            "选择 GitHub Release 与组件下载首选镜像源",
            texts=[m["name"] for m in MIRROR_SOURCES],
            parent=self.grp_update,
        )
        self.card_mirror.comboBox.setMinimumWidth(280)
        self.card_mirror.currentIndexChanged.connect(self._on_mirror_changed)
        self.grp_update.addSettingCard(self.card_mirror)

        self.card_auto_check = SwitchSettingCard(
            FIF.SYNC,
            "启动时自动检查更新",
            "默认开启；打开软件后自动在后台检测 GitHub 最新版本，发现新版将在主页顶部与右上角提示",
            parent=self.grp_update,
        )
        self.card_auto_check.checkedChanged.connect(self._on_auto_check_changed)
        self.grp_update.addSettingCard(self.card_auto_check)

        self.card_auto_popup = SwitchSettingCard(
            FIF.UPDATE,
            "发现新版本时自动弹出更新窗口",
            "开启后启动检测到新版本时直接弹出升级窗口（默认关闭，仅以横幅和通知条提示）",
            parent=self.grp_update,
        )
        self.card_auto_popup.checkedChanged.connect(self._on_auto_popup_changed)
        self.grp_update.addSettingCard(self.card_auto_popup)

        self.card_speedtest = PushSettingCard(
            "立即测速优选",
            FIF.SPEED_HIGH,
            "智能测速优选节点",
            "并发探测全部 GitHub 镜像与直连延迟，自动切换至最快可用节点",
            parent=self.grp_update,
        )
        self.card_speedtest.clicked.connect(self._on_speedtest_clicked)
        self.grp_update.addSettingCard(self.card_speedtest)

        self.card_check_update = PrimaryPushSettingCard(
            "检查更新",
            FIF.UPDATE,
            f"当前版本 v{APP_VERSION}",
            "检查 GitHub 官方发布的最新版本，支持增量热更新与完整安装包升级",
            parent=self.grp_update,
        )
        self.update_status_dot = _UpdateStatusDot(self.card_check_update)
        self.badge_new_version = InfoBadge.error("", self.card_check_update)
        self.badge_new_version.hide()
        btn_idx = self.card_check_update.hBoxLayout.indexOf(self.card_check_update.button)
        if btn_idx >= 0:
            self.card_check_update.hBoxLayout.insertWidget(
                btn_idx, self.update_status_dot, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.card_check_update.hBoxLayout.insertSpacing(btn_idx + 1, 6)
            self.card_check_update.hBoxLayout.insertWidget(
                btn_idx + 2, self.badge_new_version, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.card_check_update.hBoxLayout.insertSpacing(btn_idx + 3, 10)
        self.card_check_update.clicked.connect(self._on_check_update_clicked)
        self.grp_update.addSettingCard(self.card_check_update)
        self._apply_update_badge_ui()

        self.content_layout.addWidget(self.grp_update)

        # =====================================================================
        # 4. 关于、开源致谢与反作弊免责声明
        # =====================================================================
        self.card_about = HeaderCardWidget(self.view)
        self.card_about.setTitle(f"关于 {APP_NAME} v{APP_VERSION} · 开源致谢与免责声明")

        about_col = QVBoxLayout()
        about_col.setContentsMargins(0, 0, 0, 0)
        about_col.setSpacing(10)

        lbl_storage = BodyLabel(
            "存储规范：全部用户配置文件统一保存在 %APPDATA%/ToolboxMaster/config/（按模块分目录隔离），"
            "临时下载与组件缓存保存在 %APPDATA%/ToolboxMaster/cache/，程序本体与数据完全解耦。",
            self.card_about,
        )
        lbl_storage.setWordWrap(True)
        about_col.addWidget(lbl_storage)

        lbl_credits = CaptionLabel(
            "开源致谢：基于 PySide6 与 PySide6-Fluent-Widgets 构建原生 Win11 Fluent 界面，参考 DLSS Swapper 的极简交互哲学；"
            "感谢 OptiScaler、RenoDX、dlssg-to-fsr3、Intel XeSS / AMD FSR 社区与所有开源贡献者。",
            self.card_about,
        )
        lbl_credits.setWordWrap(True)
        about_col.addWidget(lbl_credits)

        lbl_disclaimer = CaptionLabel(
            "反作弊与合规免责声明：本工具箱中的多帧生成、DLSS 5 神经重构、硬件配置模拟等功能仅限单机游戏研究、画面调试与个人学习使用。"
            "严禁在带有内核级反作弊（如 Vanguard、EAC、BattlEye、ACE、Ricochet 等）的联机竞技游戏中注入任何第三方 DLL 或篡改硬件标识，"
            "因违规使用导致的封禁或系统异常由使用者自行承担。",
            self.card_about,
        )
        lbl_disclaimer.setWordWrap(True)
        about_col.addWidget(lbl_disclaimer)

        link_row = QHBoxLayout()
        link_row.setContentsMargins(0, 4, 0, 0)
        btn_repo = HyperlinkButton(GITHUB_WEB_RELEASES, "访问 GitHub Releases 项目主页", self.card_about, FIF.LINK)
        link_row.addWidget(btn_repo)
        link_row.addStretch(1)
        about_col.addLayout(link_row)

        self.card_about.viewLayout.addLayout(about_col)
        self.content_layout.addWidget(self.card_about)

        self.content_layout.addStretch(1)

        DM_THEME_SIGNAL.theme_changed.connect(self._sync_theme_selection)
        DM_THEME_SIGNAL.theme_changed.connect(self._sync_tint_slider_only)
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.connect(self._on_external_wallpaper_changed)
        self._signals_connected = True

    def init_data(self) -> None:
        self._sync_theme_selection()
        self._load_wallpaper_prefs()
        self._load_launcher_prefs()
        self._refresh_cache_size()
        self._load_updater_prefs()

    def on_page_entered(self) -> None:
        super().on_page_entered()
        self._sync_theme_selection()
        self._load_wallpaper_prefs()
        self._load_launcher_prefs()
        self._refresh_cache_size()
        self._load_updater_prefs()

    def _sync_theme_selection(self, *_args) -> None:
        if not self.is_initialized or not hasattr(self, "card_theme"):
            return
        mode = get_global_theme_mode()
        idx = next((i for i, (k, _) in enumerate(self._theme_modes) if k == mode), 2)
        self._syncing_theme_combo = True
        try:
            self.card_theme.comboBox.setCurrentIndex(idx)
        finally:
            self._syncing_theme_combo = False

    def _on_theme_combo_changed(self, index: int) -> None:
        if self._syncing_theme_combo:
            return
        if 0 <= index < len(self._theme_modes):
            mode = self._theme_modes[index][0]
            apply_fluent_theme(mode, save=True)

    def _on_mica_toggled(self, checked: bool) -> None:
        win = self.window()
        if win is not None and hasattr(win, "set_mica_preference"):
            try:
                win.set_mica_preference(bool(checked))
                return
            except Exception:
                pass
        if win is not None and hasattr(win, "setMicaEffectEnabled"):
            try:
                win.setMicaEffectEnabled(bool(checked))
            except Exception:
                pass

    def _on_external_wallpaper_changed(self, *_args) -> None:
        self._load_wallpaper_prefs()

    def _sync_tint_slider_only(self, *_args) -> None:
        if not self.is_initialized or not hasattr(self, "card_wallpaper_tint"):
            return
        cfg = load_wallpaper_config("launcher")
        val = cfg.get("tint_opacity_dark", 0.60) if isDarkTheme() else cfg.get("tint_opacity_light", 0.55)
        self.card_wallpaper_tint.set_percent(int(round(float(val) * 100)))

    def _load_wallpaper_prefs(self) -> None:
        if not self.is_initialized or not hasattr(self, "card_wallpaper_enable"):
            return
        self._syncing_wallpaper_ui = True
        try:
            cfg = load_wallpaper_config("launcher")
            enabled = bool(cfg.get("enabled", True))
            self.card_wallpaper_enable.setChecked(enabled)

            choices = list_available_wallpapers()
            self._wallpaper_choices = choices
            labels = [c["name"] for c in choices]

            cur_path = str(cfg.get("cached_image_path", ""))
            cur_preset_id = str(cfg.get("preset_id", ""))
            selected_idx = -1
            if not enabled:
                for i, c in enumerate(choices):
                    if c.get("id") == "none":
                        selected_idx = i
                        break
            else:
                for i, c in enumerate(choices):
                    if c.get("id") == "none":
                        continue
                    if cur_preset_id and c["id"] == cur_preset_id:
                        selected_idx = i
                        break
                    rpath = c.get("resolved_path") or ""
                    if cur_path and (c["path"] == cur_path or (rpath and Path(rpath).name == Path(cur_path).name)):
                        selected_idx = i
                        break
            if selected_idx < 0 and choices:
                selected_idx = 0

            self.card_wallpaper_preset.set_items(labels, max(0, selected_idx))
            val = cfg.get("tint_opacity_dark", 0.60) if isDarkTheme() else cfg.get("tint_opacity_light", 0.55)
            self.card_wallpaper_tint.set_percent(int(round(float(val) * 100)))
        finally:
            self._syncing_wallpaper_ui = False

    def _on_wallpaper_toggled(self, checked: bool) -> None:
        if self._syncing_wallpaper_ui:
            return
        cfg = load_wallpaper_config("launcher")
        cfg["enabled"] = bool(checked)
        if checked and (cfg.get("preset_id") == "none" or not cfg.get("cached_image_path")):
            first = next((c for c in self._wallpaper_choices if not c.get("is_none")), None)
            if first is not None:
                cfg["preset_id"] = first["id"]
                cfg["source_hash"] = first.get("source_hash", first["id"])
                cfg["source_path"] = first["name"]
                cfg["cached_image_path"] = first["path"]
        save_wallpaper_config(cfg, "launcher")
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.emit("launcher")

    def _on_wallpaper_preset_changed(self, index: int) -> None:
        if self._syncing_wallpaper_ui:
            return
        if not (0 <= index < len(self._wallpaper_choices)):
            return
        choice = self._wallpaper_choices[index]
        cfg = load_wallpaper_config("launcher")
        if choice.get("is_none") or choice.get("id") == "none":
            cfg["enabled"] = False
            cfg["preset_id"] = "none"
        else:
            cfg["enabled"] = True
            cfg["preset_id"] = choice["id"]
            cfg["source_hash"] = choice.get("source_hash", choice["id"])
            cfg["source_path"] = choice["name"]
            cfg["cached_image_path"] = choice["path"]
        save_wallpaper_config(cfg, "launcher")
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.emit("launcher")

    def _on_import_wallpaper_clicked(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self.window() or self,
            "选择本地壁纸图片",
            str(Path.home() / "Pictures"),
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if not file_path:
            return
        ok, msg, meta = import_user_wallpaper(file_path)
        if not ok:
            self.show_error("导入壁纸失败", msg)
            return
        cfg = load_wallpaper_config("launcher")
        cfg["enabled"] = True
        cfg["preset_id"] = meta["preset_id"]
        cfg["source_hash"] = meta["source_hash"]
        cfg["source_path"] = meta["source_path"]
        cfg["cached_image_path"] = meta["cached_image_path"]
        save_wallpaper_config(cfg, "launcher")
        self._load_wallpaper_prefs()
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.emit("launcher")
        self.show_success("壁纸导入成功", f"已持久化保存到 {USER_WALLPAPERS_DIR}")

    def _on_wallpaper_tint_changed(self, pct: int) -> None:
        if self._syncing_wallpaper_ui:
            return
        win = self.window()
        if win is not None and hasattr(win, "preview_wallpaper_tint"):
            try:
                win.preview_wallpaper_tint(pct / 100.0)
            except Exception:
                pass
        self._tint_save_timer.start()

    def _commit_wallpaper_tint(self) -> None:
        if not self.is_initialized or not hasattr(self, "card_wallpaper_tint"):
            return
        pct = self.card_wallpaper_tint.slider.value()
        alpha = round(max(0.0, min(0.90, pct / 100.0)), 2)
        cfg = load_wallpaper_config("launcher")
        if isDarkTheme():
            cfg["tint_opacity_dark"] = alpha
        else:
            cfg["tint_opacity_light"] = alpha
        save_wallpaper_config(cfg, "launcher")
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.emit("launcher")

    def _load_launcher_prefs(self) -> None:
        if not self.is_initialized or not hasattr(self, "card_auto_start"):
            return
        cfg = get_launcher_settings()
        auto_start = bool(cfg.get("auto_start", False))
        if auto_start and not is_system_autostart_registered():
            auto_start = False
            cfg["auto_start"] = False
            save_launcher_settings(cfg)
        minimize_to_tray = bool(cfg.get("minimize_to_tray_on_close", False))

        self._syncing_launcher_prefs = True
        try:
            self.card_auto_start.switchButton.blockSignals(True)
            self.card_auto_start.setChecked(auto_start)
            self.card_auto_start.switchButton.blockSignals(False)

            self.card_minimize_to_tray.switchButton.blockSignals(True)
            self.card_minimize_to_tray.setChecked(minimize_to_tray)
            self.card_minimize_to_tray.switchButton.blockSignals(False)
        finally:
            self._syncing_launcher_prefs = False

    def _on_auto_start_changed(self, checked: bool) -> None:
        if self._syncing_launcher_prefs:
            return
        ok, msg = set_auto_start(bool(checked))
        if ok:
            self.show_success("开机自启已更新", msg)
            return
        self._syncing_launcher_prefs = True
        try:
            self.card_auto_start.switchButton.blockSignals(True)
            self.card_auto_start.setChecked(not bool(checked))
            self.card_auto_start.switchButton.blockSignals(False)
        finally:
            self._syncing_launcher_prefs = False
        self.show_error("开机自启设置失败", msg)

    def _on_minimize_to_tray_changed(self, checked: bool) -> None:
        if self._syncing_launcher_prefs:
            return
        enabled = bool(checked)
        set_minimize_to_tray_on_close(enabled)
        win = self.window()
        if win is not None and hasattr(win, "set_minimize_to_tray"):
            try:
                win.set_minimize_to_tray(enabled)
            except Exception:
                pass

    def _refresh_cache_size(self) -> None:
        try:
            mb = get_total_cache_size_mb()
            self.card_data_dir.setContent(f"路径: {TOOLBOX_ROOT} · 当前缓存占用 {mb:.2f} MB")
        except Exception:
            self.card_data_dir.setContent(f"路径: {TOOLBOX_ROOT}")

    def _load_updater_prefs(self) -> None:
        cfg = get_updater_config()
        mirror_id = cfg.get("mirror_id", "auto")
        idx = next((i for i, m in enumerate(MIRROR_SOURCES) if m["id"] == mirror_id), 0)
        self.card_mirror.comboBox.blockSignals(True)
        self.card_mirror.comboBox.setCurrentIndex(idx)
        self.card_mirror.comboBox.blockSignals(False)

        self.card_auto_check.switchButton.blockSignals(True)
        self.card_auto_check.setChecked(bool(cfg.get("auto_check", True)))
        self.card_auto_check.switchButton.blockSignals(False)

        self.card_auto_popup.switchButton.blockSignals(True)
        self.card_auto_popup.setChecked(bool(cfg.get("auto_popup_update", False)))
        self.card_auto_popup.switchButton.blockSignals(False)

    def _on_mirror_changed(self, index: int) -> None:
        if 0 <= index < len(MIRROR_SOURCES):
            cfg = get_updater_config()
            cfg["mirror_id"] = MIRROR_SOURCES[index]["id"]
            cfg["use_mirror"] = (cfg["mirror_id"] != "direct")
            save_updater_config(cfg)

    def _on_auto_check_changed(self, checked: bool) -> None:
        cfg = get_updater_config()
        cfg["auto_check"] = bool(checked)
        save_updater_config(cfg)
        if checked and not self._pending_update_tag:
            win = self.window()
            if win is not None and hasattr(win, "start_background_update_check"):
                try:
                    win.start_background_update_check()
                except Exception:
                    pass

    def _on_auto_popup_changed(self, checked: bool) -> None:
        cfg = get_updater_config()
        cfg["auto_popup_update"] = bool(checked)
        save_updater_config(cfg)

    def _open_data_center(self) -> None:
        try:
            TOOLBOX_ROOT.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["explorer.exe", str(TOOLBOX_ROOT)])
        except Exception as exc:
            self.show_error("打开目录失败", str(exc))

    def _on_reset_clicked(self) -> None:
        confirmed = self.confirm_action(
            title="确认还原默认设置与清理缓存",
            content=(
                "该操作将依次执行以下清理流程：\n"
                "1. 安全调用所有已加载模块的 cleanup() 释放文件监听与后台线程；\n"
                "2. 清空 %APPDATA%/ToolboxMaster/ 下的临时缓存、日志与下载；\n"
                "3. 从 defaults/ 目录重新恢复初始默认配置。\n\n"
                "注意：重置后所有自定义配置将被恢复为默认值，此操作不可撤销。"
            ),
            yes_text="立即清理并还原",
            cancel_text="取消",
        )
        if not confirmed:
            return

        if self._reset_worker is not None and self._reset_worker.isRunning():
            return

        # Step 1: Release handles & QFileSystemWatchers on all loaded pages FIRST
        if callable(self._cleanup_pages_callback):
            try:
                self._cleanup_pages_callback()
            except Exception:
                pass

        self.card_reset.button.setEnabled(False)
        self._close_state_tip()
        self._state_tip = StateToolTip("正在还原与清理", "正在清空缓存并从 defaults/ 还原默认配置...", self.window() or self)
        self._state_tip.move(self._state_tip.getSuitablePos())
        self._state_tip.show()

        self._reset_worker = _ResetDataWorker(ROOT_DIR / "defaults", self)
        self._reset_worker.finished_result.connect(self._on_reset_finished)
        self._reset_worker.start()

    def _on_reset_finished(self, ok: bool, msg: str, freed_mb: float) -> None:
        self.card_reset.button.setEnabled(True)
        if self._state_tip is not None:
            self._state_tip.setTitle("还原完成" if ok else "还原遇到问题")
            self._state_tip.setContent(msg)
            self._state_tip.setState(True)
            self._state_tip = None
        if ok:
            try:
                if is_system_autostart_registered():
                    set_auto_start(False)
            except Exception:
                pass
            win = self.window()
            if win is not None and hasattr(win, "set_minimize_to_tray"):
                try:
                    win.set_minimize_to_tray(False)
                except Exception:
                    pass
        self._refresh_cache_size()
        self._sync_theme_selection()
        self._load_wallpaper_prefs()
        self._load_launcher_prefs()
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.emit("launcher")
        if ok:
            self.show_success("清理与还原成功", f"已释放 {freed_mb:.2f} MB 空间并恢复默认配置。")
        else:
            self.show_error("清理失败", msg)

    def _on_speedtest_clicked(self) -> None:
        if self._speed_worker is not None and self._speed_worker.isRunning():
            return
        self.card_speedtest.button.setEnabled(False)
        self._close_state_tip()
        self._state_tip = StateToolTip("正在测速优选", "正在并发检测 GitHub 镜像节点延迟...", self.window() or self)
        self._state_tip.move(self._state_tip.getSuitablePos())
        self._state_tip.show()

        test_url = f"https://api.github.com/repos/Iridescent10-art/DM-Toolbox/releases"
        self._speed_worker = MirrorSpeedTestWorker(MIRROR_SOURCES, test_url)
        self._speed_worker.finished.connect(self._on_speedtest_finished)
        self._speed_worker.start()

    def _on_speedtest_finished(self, results: dict, best_id: str) -> None:
        self.card_speedtest.button.setEnabled(True)
        # Dismiss progress StateToolTip cleanly so only one result notification appears
        self._close_state_tip()

        has_ok, title, detail = format_speedtest_summary(results, best_id)
        if has_ok:
            ok_entries = [
                (mid, info)
                for mid, info in (results or {}).items()
                if isinstance(info, dict) and info.get("ok")
            ]
            win_id = best_id if (best_id and best_id in dict(ok_entries)) else (
                min(ok_entries, key=lambda x: x[1].get("latency", 999999))[0] if ok_entries else ""
            )
            if win_id:
                cfg = get_updater_config()
                cfg["mirror_id"] = win_id
                cfg["use_mirror"] = (win_id != "direct")
                save_updater_config(cfg)
                self._load_updater_prefs()
            self.show_success(title, detail, duration=4500)
        else:
            self.show_warning(title, detail, duration=5500)

    def _on_check_update_clicked(self) -> None:
        try:
            show_update_dialog(parent=self.window() or self, preloaded_releases=self._preloaded_releases)
        except Exception as exc:
            self.show_error("检查更新失败", f"无法打开更新器窗口: {exc}")

    def _close_state_tip(self) -> None:
        if self._state_tip is not None:
            try:
                self._state_tip.close()
            except Exception:
                pass
            self._state_tip = None

    def cleanup(self) -> None:
        self._tint_save_timer.stop()
        if getattr(self, "_signals_connected", False):
            self._signals_connected = False
            for sig, slot in (
                (DM_THEME_SIGNAL.theme_changed, self._sync_theme_selection),
                (DM_THEME_SIGNAL.theme_changed, self._sync_tint_slider_only),
                (GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed, self._on_external_wallpaper_changed),
            ):
                try:
                    sig.disconnect(slot)
                except Exception:
                    pass
        self._close_state_tip()
        if self._speed_worker is not None and self._speed_worker.isRunning():
            try:
                if hasattr(self._speed_worker, "cancel"):
                    self._speed_worker.cancel()
                self._speed_worker.quit()
                self._speed_worker.wait(1500)
            except Exception:
                pass
        if self._reset_worker is not None and self._reset_worker.isRunning():
            try:
                self._reset_worker.quit()
                self._reset_worker.wait(1500)
            except Exception:
                pass
        super().cleanup()
