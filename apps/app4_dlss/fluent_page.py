# -*- coding: utf-8 -*-
"""
App 4 Fluent Page: 超分与插帧指示器 (indicator_page)
完整复用 apps.app4_dlss.app 后端注册表与真实游戏目录 INI 读写逻辑，
以原生 Win11 Fluent SettingCardGroup / SwitchSettingCard / HeaderCardWidget 重构视图层。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QVBoxLayout, QHBoxLayout, QGridLayout, QHeaderView, QTableWidgetItem
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import (
    FluentIcon as FIF,
    SimpleCardWidget,
    HeaderCardWidget,
    SettingCardGroup,
    SwitchSettingCard,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    BodyLabel,
    CaptionLabel,
    InfoBadge,
    TableWidget,
    StateToolTip,
)

from dm_ui_core import DMModulePage, DMStandaloneWindow
from apps.app4_dlss.app import (
    get_dlss_indicator_status,
    set_dlss_indicator_status,
    get_xess_fsr_status,
    set_xess_fsr_status,
    get_mfg_hud_status,
    set_mfg_hud_status,
    get_reshade_overlay_status,
    set_reshade_overlay_status,
    find_all_optiscaler_inis,
    find_all_reshade_inis,
    get_known_game_dirs,
    get_game_display_name,
)


class _IndicatorProbeWorker(QThread):
    probed = Signal(dict)

    def __init__(self, force_refresh: bool = False, parent=None):
        super().__init__(parent)
        self._force_refresh = force_refresh

    def run(self):
        game_dirs = get_known_game_dirs(force_refresh=self._force_refresh)
        opti_inis = find_all_optiscaler_inis()
        reshade_inis = find_all_reshade_inis()
        active_dir = game_dirs[0] if game_dirs else None
        data = {
            "dlss": get_dlss_indicator_status(),
            "xess": get_xess_fsr_status(),
            "mfg": get_mfg_hud_status(),
            "reshade": get_reshade_overlay_status(),
            "opti_names": [get_game_display_name(p.parent) for p in opti_inis],
            "reshade_names": [get_game_display_name(p.parent) for p in reshade_inis],
            "active_name": get_game_display_name(active_dir) if active_dir else "",
            "active_has_c": bool(active_dir and (active_dir / "OptiScaler.ini").exists()),
        }
        self.probed.emit(data)


class _IndicatorActionWorker(QThread):
    action_done = Signal(bool, str, bool)  # ok, message, is_batch

    def __init__(self, target: str, enabled: bool, parent=None):
        super().__init__(parent)
        self._target = target
        self._enabled = enabled

    def run(self):
        if self._target == "all":
            results: List[Tuple[bool, str]] = [
                set_dlss_indicator_status(self._enabled),
                set_xess_fsr_status(self._enabled),
                set_mfg_hud_status(self._enabled),
                set_reshade_overlay_status(self._enabled),
            ]
            failed = [msg for ok_, msg in results if not ok_]
            ok_cnt = len(results) - len(failed)
            verb = "开启" if self._enabled else "关闭"
            if failed:
                self.action_done.emit(
                    ok_cnt > 0,
                    f"已{verb}可用指示器 ({ok_cnt}/{len(results)})：{'；'.join(failed)}",
                    True,
                )
            else:
                self.action_done.emit(True, f"已成功{verb}全部 4 项超分与插帧指示器。", True)
            return

        handlers = {
            "dlss": set_dlss_indicator_status,
            "xess": set_xess_fsr_status,
            "mfg": set_mfg_hud_status,
            "reshade": set_reshade_overlay_status,
        }
        fn = handlers.get(self._target)
        if fn is None:
            self.action_done.emit(False, "未知指示器类型", False)
            return
        ok, msg = fn(self._enabled)
        self.action_done.emit(ok, msg, False)


class IndicatorModulePage(DMModulePage):
    """DMModulePage for App 4: Upscaling & Frame Generation HUD Indicators."""

    def __init__(self, parent=None):
        super().__init__(
            page_id="indicator_page",
            title="超分与插帧指示器",
            subtitle="支持 NVIDIA DLSS、OptiScaler 性能叠加、帧生成 Full 双 FPS 与 ReShade 帧率监控，仅作用于真实游戏目录",
            parent=parent,
        )
        self._probe_worker: Optional[_IndicatorProbeWorker] = None
        self._action_worker: Optional[_IndicatorActionWorker] = None
        self._state_tip: Optional[StateToolTip] = None
        self._syncing_switches = False
        self._poll_timer: Optional[QTimer] = None

    def init_ui(self) -> None:
        # Page header actions (max 2)
        self.btn_refresh = PushButton("刷新检测", self.header, FIF.SYNC)
        self.btn_refresh.clicked.connect(lambda: self.refresh_statuses(force=True))
        self.header.add_action(self.btn_refresh)

        self.btn_enable_all = PrimaryPushButton("一键全部开启", self.header, FIF.PLAY)
        self.btn_enable_all.clicked.connect(lambda: self._run_action("all", True))
        self.header.add_action(self.btn_enable_all)

        # 1. Master status summary card
        summary_card = SimpleCardWidget(self.view)
        s_lay = QVBoxLayout(summary_card)
        s_lay.setContentsMargins(20, 16, 20, 16)
        s_lay.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)
        top_row.addWidget(StrongBodyLabel("全架构屏幕水印总控", summary_card))

        self.badge_holder = QHBoxLayout()
        self.badge_holder.setContentsMargins(0, 0, 0, 0)
        self._master_badge = InfoBadge.info("检测中", summary_card)
        self.badge_holder.addWidget(self._master_badge)
        top_row.addLayout(self.badge_holder)
        top_row.addStretch(1)

        self.btn_disable_all = PushButton("一键全部关闭", summary_card, FIF.CLOSE)
        self.btn_disable_all.clicked.connect(lambda: self._run_action("all", False))
        top_row.addWidget(self.btn_disable_all)
        s_lay.addLayout(top_row)

        self.lbl_targets = CaptionLabel("正在扫描真实游戏目录...", summary_card)
        self.lbl_targets.setWordWrap(True)
        s_lay.addWidget(self.lbl_targets)

        self.content_layout.addWidget(summary_card)

        # 2. Four independent indicator SwitchSettingCards
        self.grp_switches = SettingCardGroup("独立指示器分项开关", self.view)

        self.sw_dlss = SwitchSettingCard(
            FIF.DEVELOPER_TOOLS,
            "NVIDIA DLSS 官方超分水印",
            "注册表 ShowDlssIndicator=1024 · 左下角显示 DLSS 版本、渲染分辨率与 Preset 档位",
            parent=self.grp_switches,
        )
        self.sw_dlss.checkedChanged.connect(lambda v: self._on_switch_toggled("dlss", v))
        self.grp_switches.addSettingCard(self.sw_dlss)

        self.sw_xess = SwitchSettingCard(
            FIF.SPEED_HIGH,
            "OptiScaler 性能叠加（超分引擎 / 分辨率 / FPS）",
            "写入游戏 OptiScaler.ini 的 [Menu] ShowFps，左上角显示超分引擎与渲染→输出分辨率",
            parent=self.grp_switches,
        )
        self.sw_xess.checkedChanged.connect(lambda v: self._on_switch_toggled("xess", v))
        self.grp_switches.addSettingCard(self.sw_xess)

        self.sw_mfg = SwitchSettingCard(
            FIF.VIEW,
            "帧生成 Full 叠加（判断 2X / 3X / 4X 倍率）",
            "升级 OptiScaler 叠加为 Full 模式：显示实时/插帧后双 FPS、FG 管线与 Reflex 延迟",
            parent=self.grp_switches,
        )
        self.sw_mfg.checkedChanged.connect(lambda v: self._on_switch_toggled("mfg", v))
        self.grp_switches.addSettingCard(self.sw_mfg)

        self.sw_reshade = SwitchSettingCard(
            FIF.GAME,
            "ReShade 帧率监控（需已安装 ReShade 底座）",
            "写入游戏 ReShade.ini 的 [OVERLAY] ShowFPS / ShowFrameTime，顶角显示 FPS 与帧时间",
            parent=self.grp_switches,
        )
        self.sw_reshade.checkedChanged.connect(lambda v: self._on_switch_toggled("reshade", v))
        self.grp_switches.addSettingCard(self.sw_reshade)

        self.content_layout.addWidget(self.grp_switches)

        # 3. Clean Upscaling & Refresh-Rate Reference Guide
        self.card_guide = HeaderCardWidget(self.view)
        self.card_guide.setTitle("超分比例与插帧刷新率匹配速查指南")

        guide_col = QVBoxLayout()
        guide_col.setContentsMargins(0, 0, 0, 0)
        guide_col.setSpacing(14)

        guide_col.addWidget(StrongBodyLabel("超分辨率档位与渲染比例", self.card_guide))
        tbl_upscale = TableWidget(self.card_guide)
        tbl_upscale.setBorderVisible(True)
        tbl_upscale.setBorderRadius(8)
        tbl_upscale.setWordWrap(False)
        tbl_upscale.setRowCount(5)
        tbl_upscale.setColumnCount(3)
        tbl_upscale.setHorizontalHeaderLabels(["超分档位", "渲染比例", "适用场景"])
        tbl_upscale.verticalHeader().setVisible(False)
        tbl_upscale.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        tbl_upscale.setSelectionMode(TableWidget.SelectionMode.NoSelection)
        upscale_rows = [
            ("DLAA (深度学习抗锯齿)", "100%", "原生物理分辨率，仅应用神经网络抗锯齿"),
            ("Quality (质量模式)", "66.7%", "画质极高，接近或超越原生画质"),
            ("Balanced (平衡模式)", "58.0%", "画质与帧率平衡，适合 2K / 4K 分辨率"),
            ("Performance (性能模式)", "50.0%", "显著提升帧率，适合高刷竞技或 4K"),
            ("Ultra Performance (超高性能)", "33.3%", "8K 分辨率或追求极致帧率使用"),
        ]
        for r, row_vals in enumerate(upscale_rows):
            for c, val in enumerate(row_vals):
                tbl_upscale.setItem(r, c, QTableWidgetItem(val))
            tbl_upscale.setRowHeight(r, 36)
        tbl_upscale.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        tbl_upscale.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        tbl_upscale.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        tbl_upscale.setFixedHeight(222)
        guide_col.addWidget(tbl_upscale)

        guide_col.addWidget(StrongBodyLabel("插帧倍率与显示器刷新率匹配建议", self.card_guide))
        tbl_fg = TableWidget(self.card_guide)
        tbl_fg.setBorderVisible(True)
        tbl_fg.setBorderRadius(8)
        tbl_fg.setWordWrap(False)
        tbl_fg.setRowCount(3)
        tbl_fg.setColumnCount(3)
        tbl_fg.setHorizontalHeaderLabels(["插帧倍率", "推荐显示器刷新率", "防撕裂与流畅度建议"])
        tbl_fg.verticalHeader().setVisible(False)
        tbl_fg.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        tbl_fg.setSelectionMode(TableWidget.SelectionMode.NoSelection)
        fg_rows = [
            ("2X 双倍插帧", "120Hz ~ 144Hz", "基础 60 FPS → 最终 120 FPS，输入延迟与流畅度最佳平衡"),
            ("3X 三倍插帧", "165Hz ~ 180Hz", "基础 60 FPS → 最终 180 FPS，突破 144Hz 瓶颈，推荐 3A 大作"),
            ("4X ~ 6X 极致插帧", "240Hz ~ 360Hz", "基础 60 FPS → 最终 240~360 FPS，高刷电竞屏丝滑首选"),
        ]
        for r, row_vals in enumerate(fg_rows):
            for c, val in enumerate(row_vals):
                tbl_fg.setItem(r, c, QTableWidgetItem(val))
            tbl_fg.setRowHeight(r, 36)
        tbl_fg.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        tbl_fg.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        tbl_fg.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        tbl_fg.setFixedHeight(150)
        guide_col.addWidget(tbl_fg)

        self.card_guide.viewLayout.addLayout(guide_col)
        self.content_layout.addWidget(self.card_guide)
        self.content_layout.addStretch(1)

        # Auto-refresh timer (active only while user is viewing this page)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(3000)
        self._poll_timer.timeout.connect(lambda: self.refresh_statuses(force=False))

    def init_data(self) -> None:
        self.refresh_statuses(force=True)

    def on_page_entered(self) -> None:
        super().on_page_entered()
        if self._poll_timer is not None and not self._poll_timer.isActive():
            self._poll_timer.start()
        self.refresh_statuses(force=False)

    def on_page_left(self) -> None:
        if self._poll_timer is not None and self._poll_timer.isActive():
            self._poll_timer.stop()

    def refresh_statuses(self, force: bool = False) -> None:
        if self._probe_worker is not None and self._probe_worker.isRunning():
            return
        self._probe_worker = _IndicatorProbeWorker(force_refresh=force, parent=self)
        self._probe_worker.probed.connect(self._apply_probe_data)
        self._probe_worker.start()

    def _set_master_badge(self, active_count: int) -> None:
        while self.badge_holder.count():
            item = self.badge_holder.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        if active_count == 4:
            badge = InfoBadge.success("全部已开启 (4/4)", self.view)
        elif active_count == 0:
            badge = InfoBadge.info("已全部关闭 (0/4)", self.view)
        else:
            badge = InfoBadge.warning(f"部分开启 ({active_count}/4)", self.view)
        self._master_badge = badge
        self.badge_holder.addWidget(badge)

    def _apply_probe_data(self, data: Dict[str, Any]) -> None:
        s_dlss = bool(data.get("dlss"))
        s_xess = bool(data.get("xess"))
        s_mfg = bool(data.get("mfg"))
        s_reshade = bool(data.get("reshade"))
        opti_names: List[str] = data.get("opti_names") or []
        reshade_names: List[str] = data.get("reshade_names") or []
        active_name: str = data.get("active_name") or ""
        active_has_c: bool = bool(data.get("active_has_c"))

        self._syncing_switches = True
        try:
            self.sw_dlss.setChecked(s_dlss)
            self.sw_xess.setChecked(s_xess)
            self.sw_mfg.setChecked(s_mfg)
            self.sw_reshade.setChecked(s_reshade)
        finally:
            self._syncing_switches = False

        # Dynamic usability descriptions
        self.sw_dlss.setContent(
            "可用：注册表级 ShowDlssIndicator=1024，对所有支持 DLSS 的游戏生效"
        )
        if active_has_c:
            self.sw_xess.setContent(f"可用：当前游戏「{active_name}」已部署模式 C，可正常显示超分与 FPS 叠加")
            self.sw_mfg.setContent(f"可用：当前游戏「{active_name}」支持 Full 双 FPS 与 FG 管线叠加")
        elif opti_names:
            self.sw_xess.setContent(f"提示：检测到 {len(opti_names)} 个模式 C 游戏，但当前游戏未部署（请用模式 C 修补）")
            self.sw_mfg.setContent("提示：需当前游戏部署模式 C 并开启性能叠加")
        else:
            self.sw_xess.setContent("未检测到模式 C 游戏目录，请先在「DLSS 多帧生成」中部署模式 C")
            self.sw_mfg.setContent("未检测到模式 C 游戏目录，需先部署模式 C 并开启性能叠加")

        if reshade_names:
            self.sw_reshade.setContent(f"可用：已检测到 {len(reshade_names)} 个已安装 ReShade 底座的游戏目录")
        else:
            self.sw_reshade.setContent("未检测到 ReShade 底座，请先在「DLSS 多帧生成」模式 B / RHI 中安装")

        # Real target directory summary
        parts = []
        if opti_names:
            tail = f" 等 {len(opti_names)} 个" if len(opti_names) > 3 else ""
            parts.append(f"OptiScaler → {'、'.join(opti_names[:3])}{tail}")
        if reshade_names:
            tail = f" 等 {len(reshade_names)} 个" if len(reshade_names) > 3 else ""
            parts.append(f"ReShade → {'、'.join(reshade_names[:3])}{tail}")
        if parts:
            txt = "真实写入目标：" + "；".join(parts)
            if active_name and not active_has_c:
                txt += f"（当前游戏「{active_name}」未部署模式 C）"
            self.lbl_targets.setText(txt)
        else:
            self.lbl_targets.setText("未检测到已部署 OptiScaler / ReShade 的游戏目录：可先单独使用 NVIDIA DLSS 注册表水印")

        active_count = sum(1 for v in (s_dlss, s_xess, s_mfg, s_reshade) if v)
        self._set_master_badge(active_count)

    def _on_switch_toggled(self, target: str, enabled: bool) -> None:
        if self._syncing_switches:
            return
        self._run_action(target, enabled)

    def _run_action(self, target: str, enabled: bool) -> None:
        if self._action_worker is not None and self._action_worker.isRunning():
            return
        self._set_controls_enabled(False)
        if target == "all":
            self._close_state_tip()
            verb = "开启" if enabled else "关闭"
            self._state_tip = StateToolTip(
                f"正在一键{verb}",
                "正在同步写入 NVIDIA 注册表与真实游戏目录配置文件...",
                self.window() or self,
            )
            self._state_tip.move(self._state_tip.getSuitablePos())
            self._state_tip.show()

        self._action_worker = _IndicatorActionWorker(target, enabled, self)
        self._action_worker.action_done.connect(self._on_action_done)
        self._action_worker.start()

    def _on_action_done(self, ok: bool, msg: str, is_batch: bool) -> None:
        self._set_controls_enabled(True)
        if self._state_tip is not None:
            self._state_tip.setTitle("操作完成" if ok else "部分操作未生效")
            self._state_tip.setContent(msg)
            self._state_tip.setState(True)
            self._state_tip = None

        if ok:
            self.show_success("指示器已更新", msg)
        else:
            self.show_warning("提示", msg)
        self.refresh_statuses(force=True)

    def _set_controls_enabled(self, enabled: bool) -> None:
        for w in (self.btn_enable_all, self.btn_disable_all, self.btn_refresh,
                  self.sw_dlss, self.sw_xess, self.sw_mfg, self.sw_reshade):
            w.setEnabled(enabled)

    def _close_state_tip(self) -> None:
        if self._state_tip is not None:
            try:
                self._state_tip.close()
            except Exception:
                pass
            self._state_tip = None

    def cleanup(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
        self._close_state_tip()
        for worker in (self._probe_worker, self._action_worker):
            if worker is not None and worker.isRunning():
                try:
                    worker.quit()
                    worker.wait(1500)
                except Exception:
                    pass
        super().cleanup()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    page = IndicatorModulePage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - 超分与插帧指示器",
        nav_icon=FIF.VIEW,
        nav_text="超分与插帧指示器",
    )
    win.show()
    sys.exit(app.exec())
