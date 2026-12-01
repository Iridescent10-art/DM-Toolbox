# -*- coding: utf-8 -*-
"""
App 3 Fluent Page: Windows Auto HDR 管理器 (autohdr_page)
完整保留 apps.app3_autohdr.app.AutoHDRManager 注册表读写逻辑与拖拽添加功能，
使用 SearchLineEdit + SettingCardGroup / SwitchSettingCard + Fluent TableWidget + ComboBox 重构视图层。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QHeaderView, QTableWidgetItem, QFileDialog
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qfluentwidgets import (
    FluentIcon as FIF,
    SimpleCardWidget,
    SettingCardGroup,
    SwitchSettingCard,
    PrimaryPushButton,
    PushButton,
    TransparentToolButton,
    SearchLineEdit,
    ComboBox,
    TableWidget,
    StrongBodyLabel,
    CaptionLabel,
    InfoBadge,
    StateToolTip,
)

from dm_ui_core import DMModulePage, DMStandaloneWindow
from common.config_manager import init_app_config
from apps.app3_autohdr.app import (
    AutoHDRManager,
    MODE_DISABLED,
    MODE_8BIT,
    MODE_10BIT,
    VAL_8BIT,
    VAL_10BIT,
)


class _AutoHDRLoadWorker(QThread):
    loaded = Signal(list)

    def run(self):
        apps = AutoHDRManager.list_applications()
        self.loaded.emit(apps)


class _AutoHDRBatchWorker(QThread):
    finished_batch = Signal(int, int, str)

    def __init__(self, apps: List[Dict[str, str]], mode_str: str, parent=None):
        super().__init__(parent)
        self._apps = list(apps)
        self._mode_str = mode_str

    def run(self):
        total = len(self._apps)
        success = 0
        for item in self._apps:
            try:
                AutoHDRManager.save_app(item["key_name"], item["path"], self._mode_str)
                success += 1
            except Exception:
                pass
        self.finished_batch.emit(success, total, self._mode_str)


class AutoHDRModulePage(DMModulePage):
    """DMModulePage for App 3: Windows Auto HDR Force Manager."""

    def __init__(self, parent=None):
        super().__init__(
            page_id="autohdr_page",
            title="Auto HDR 管理器",
            subtitle="为未认证的 DirectX 11/12 游戏强制开启 Windows 10-bit / 8-bit Auto HDR 高动态范围渲染（支持直接拖入 .exe / .lnk）",
            parent=parent,
        )
        self.setAcceptDrops(True)
        self.all_apps: List[Dict[str, str]] = []
        self.filtered_apps: List[Dict[str, str]] = []
        self.config_path = init_app_config(
            "app3_autohdr",
            "settings.json",
            default_dict={"default_mode": "10bit"},
        )
        self._load_worker: Optional[_AutoHDRLoadWorker] = None
        self._batch_worker: Optional[_AutoHDRBatchWorker] = None
        self._state_tip: Optional[StateToolTip] = None
        self._default_10bit = True

    def init_ui(self) -> None:
        # Page header actions (max 2)
        self.btn_refresh = PushButton("刷新注册表", self.header, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.load_data)
        self.header.add_action(self.btn_refresh)

        self.btn_add = PrimaryPushButton("添加游戏 / 程序", self.header, FIF.ADD)
        self.btn_add.clicked.connect(self.on_add_game)
        self.header.add_action(self.btn_add)

        # 1. Default preference card
        self.grp_pref = SettingCardGroup("默认行为", self.view)
        self.sw_default_10bit = SwitchSettingCard(
            FIF.BRIGHTNESS,
            "新添加游戏默认启用 10-bit Auto HDR",
            "开启后添加或拖入游戏时默认写入 10-bit 色深缓冲，关闭则默认使用 8-bit Auto HDR",
            parent=self.grp_pref,
        )
        self.sw_default_10bit.setChecked(True)
        self.sw_default_10bit.checkedChanged.connect(self._on_default_mode_toggled)
        self.grp_pref.addSettingCard(self.sw_default_10bit)
        self.content_layout.addWidget(self.grp_pref)

        # 2. Search & Batch toolbar card
        ctrl_card = SimpleCardWidget(self.view)
        c_lay = QVBoxLayout(ctrl_card)
        c_lay.setContentsMargins(20, 16, 20, 16)
        c_lay.setSpacing(12)

        row1 = QHBoxLayout()
        row1.setSpacing(12)
        self.search_input = SearchLineEdit(ctrl_card)
        self.search_input.setPlaceholderText("搜索已配置的游戏名称或可执行文件路径...")
        self.search_input.textChanged.connect(self.filter_data)
        row1.addWidget(self.search_input, 1)

        self.badge_holder = QHBoxLayout()
        self.badge_holder.setContentsMargins(0, 0, 0, 0)
        self._count_badge = InfoBadge.info("已配置 0 款", ctrl_card)
        self.badge_holder.addWidget(self._count_badge)
        row1.addLayout(self.badge_holder)
        c_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        row2.addWidget(StrongBodyLabel("批量操作：", ctrl_card))

        self.btn_enable_all = PrimaryPushButton("一键全部开启 (10-bit)", ctrl_card, FIF.BRIGHTNESS)
        self.btn_enable_all.setToolTip("把列表中全部已配置游戏统一设为【强制 Auto HDR (10-bit)】")
        self.btn_enable_all.clicked.connect(self.on_enable_all)
        row2.addWidget(self.btn_enable_all)

        self.btn_disable_all = PushButton("一键全部关闭", ctrl_card, FIF.CLOSE)
        self.btn_disable_all.setToolTip("把列表中全部游戏恢复为【未开启 (Disabled)】")
        self.btn_disable_all.clicked.connect(self.on_disable_all)
        row2.addWidget(self.btn_disable_all)

        lbl_hint = CaptionLabel("作用于全部已配置游戏（不受搜索过滤影响），即时写入 HKCU 注册表", ctrl_card)
        lbl_hint.setWordWrap(True)
        row2.addWidget(lbl_hint, 1)
        c_lay.addLayout(row2)

        self.content_layout.addWidget(ctrl_card)

        # 3. Configured games table card
        table_card = SimpleCardWidget(self.view)
        t_lay = QVBoxLayout(table_card)
        t_lay.setContentsMargins(16, 16, 16, 16)
        t_lay.setSpacing(10)

        self.table = TableWidget(table_card)
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setWordWrap(False)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["#", "游戏与程序路径", "Auto HDR 运行模式", "移除"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(TableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(TableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(TableWidget.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(340)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 48)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 240)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 64)

        t_lay.addWidget(self.table)
        self.content_layout.addWidget(table_card, 1)

    def init_data(self) -> None:
        self._load_pref()
        self.load_data()

    def on_page_entered(self) -> None:
        was_init = self.is_initialized
        super().on_page_entered()
        if was_init:
            self.load_data()

    def _load_pref(self) -> None:
        try:
            if self.config_path.exists():
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                self._default_10bit = str(data.get("default_mode", "10bit")).lower() != "8bit"
        except Exception:
            self._default_10bit = True
        self.sw_default_10bit.switchButton.blockSignals(True)
        self.sw_default_10bit.setChecked(self._default_10bit)
        self.sw_default_10bit.switchButton.blockSignals(False)

    def _on_default_mode_toggled(self, checked: bool) -> None:
        self._default_10bit = bool(checked)
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(
                json.dumps({"default_mode": "10bit" if self._default_10bit else "8bit"}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _update_count_badge(self, count: int) -> None:
        while self.badge_holder.count():
            item = self.badge_holder.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        badge = InfoBadge.attension(f"已配置 {count} 款游戏", self.view) if count > 0 else InfoBadge.info("暂无配置", self.view)
        self._count_badge = badge
        self.badge_holder.addWidget(badge)

    def load_data(self) -> None:
        if self._load_worker is not None and self._load_worker.isRunning():
            return
        self._load_worker = _AutoHDRLoadWorker(self)
        self._load_worker.loaded.connect(self._on_loaded)
        self._load_worker.start()

    def _on_loaded(self, apps: List[Dict[str, str]]) -> None:
        self.all_apps = apps
        self._update_count_badge(len(self.all_apps))
        self.filter_data()

    def filter_data(self) -> None:
        keyword = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        if keyword:
            self.filtered_apps = [
                app for app in self.all_apps
                if keyword in app["path"].lower() or keyword in app["key_name"].lower()
            ]
        else:
            self.filtered_apps = list(self.all_apps)
        self.render_table()

    def render_table(self) -> None:
        for r in range(self.table.rowCount()):
            for c in (2, 3):
                old = self.table.cellWidget(r, c)
                if old is not None:
                    self.table.removeCellWidget(r, c)
                    old.setParent(None)
                    old.deleteLater()

        self.table.setRowCount(len(self.filtered_apps))

        for row_idx, app in enumerate(self.filtered_apps):
            key_name = app["key_name"]
            path = app["path"]
            behav = app["behavior"]

            item_num = QTableWidgetItem(str(row_idx + 1))
            item_num.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row_idx, 0, item_num)

            exe_name = os.path.basename(path) if path else "未知程序"
            item_path = QTableWidgetItem(f"{exe_name}  ({path})")
            item_path.setToolTip(path)
            self.table.setItem(row_idx, 1, item_path)

            combo = ComboBox(self.table)
            combo.addItems([MODE_10BIT, MODE_8BIT, MODE_DISABLED])
            if VAL_10BIT in behav:
                combo.setCurrentText(MODE_10BIT)
            elif VAL_8BIT in behav:
                combo.setCurrentText(MODE_8BIT)
            else:
                combo.setCurrentText(MODE_DISABLED)
            combo.currentTextChanged.connect(
                lambda val, k=key_name, p=path: self.on_mode_change(k, p, val)
            )

            combo_wrap = QWidget(self.table)
            c_lay = QHBoxLayout(combo_wrap)
            c_lay.setContentsMargins(6, 4, 6, 4)
            c_lay.addWidget(combo)
            self.table.setCellWidget(row_idx, 2, combo_wrap)

            btn_del = TransparentToolButton(FIF.DELETE, self.table)
            btn_del.setToolTip(f"从注册表移除 {exe_name}")
            btn_del.clicked.connect(lambda _=False, k=key_name, p=path: self.on_delete(k, p))

            del_wrap = QWidget(self.table)
            d_lay = QHBoxLayout(del_wrap)
            d_lay.setContentsMargins(4, 4, 4, 4)
            d_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            d_lay.addWidget(btn_del)
            self.table.setCellWidget(row_idx, 3, del_wrap)

            self.table.setRowHeight(row_idx, 48)

    def on_mode_change(self, key_name: str, path: str, mode_str: str) -> None:
        exe_name = os.path.basename(path) if path else key_name
        try:
            AutoHDRManager.save_app(key_name, path, mode_str)
            # Update in-memory copy
            for item in self.all_apps:
                if item["key_name"] == key_name:
                    item["behavior"] = VAL_10BIT if MODE_10BIT in mode_str else (VAL_8BIT if MODE_8BIT in mode_str else "")
            self.show_success("已写入注册表", f"[{exe_name}] → {mode_str}")
        except Exception as exc:
            self.show_error("写入失败", str(exc))

    def on_delete(self, key_name: str, path: str) -> None:
        exe_name = os.path.basename(path) if path else key_name
        if not self.confirm_action(
            title="确认移除 Auto HDR 配置",
            content=f"确定要从 Windows 注册表中移除游戏【{exe_name}】的强制 Auto HDR 规则吗？\n\n路径：{path}",
            yes_text="确认移除",
            cancel_text="取消",
        ):
            return
        if AutoHDRManager.delete_app(key_name):
            self.load_data()
            self.show_success("已移除配置", f"已删除 {exe_name} 的 Auto HDR 规则。")
        else:
            self.show_error("移除失败", f"未能移除注册表项 {key_name}。")

    def on_enable_all(self) -> None:
        self._start_batch(MODE_10BIT, "一键全部开启 (10-bit)")

    def on_disable_all(self) -> None:
        self._start_batch(MODE_DISABLED, "一键全部关闭")

    def _start_batch(self, mode_str: str, label: str) -> None:
        if not self.all_apps:
            self.show_info("暂无游戏", "当前注册表中还没有已配置的游戏，请先点击「添加游戏 / 程序」。")
            return
        if self._batch_worker is not None and self._batch_worker.isRunning():
            return
        self.btn_enable_all.setEnabled(False)
        self.btn_disable_all.setEnabled(False)
        self._close_state_tip()
        self._state_tip = StateToolTip(
            label,
            f"正在为 {len(self.all_apps)} 款游戏写入 Windows Direct3D 注册表...",
            self.window() or self,
        )
        self._state_tip.move(self._state_tip.getSuitablePos())
        self._state_tip.show()

        self._batch_worker = _AutoHDRBatchWorker(self.all_apps, mode_str, self)
        self._batch_worker.finished_batch.connect(self._on_batch_done)
        self._batch_worker.start()

    def _on_batch_done(self, success: int, total: int, mode_str: str) -> None:
        self.btn_enable_all.setEnabled(True)
        self.btn_disable_all.setEnabled(True)
        if self._state_tip is not None:
            self._state_tip.setTitle("批量应用完成")
            self._state_tip.setContent(f"成功 {success}/{total} · {mode_str}")
            self._state_tip.setState(True)
            self._state_tip = None
        self.load_data()
        if success == total:
            self.show_success("批量设置已生效", f"已将全部 {success} 款游戏设为 {mode_str}")
        else:
            self.show_warning("部分写入失败", f"成功 {success}/{total} 款游戏")

    def on_add_game(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择游戏执行文件或快捷方式",
            "",
            "游戏可执行程序与快捷方式 (*.exe *.lnk);;所有文件 (*.*)",
        )
        if file_path:
            self.add_app_entry(file_path.replace("/", "\\"))

    def add_app_entry(self, full_path: str) -> None:
        for app in self.all_apps:
            if app["path"].lower() == full_path.lower():
                self.show_info("已在列表中", f"无需重复添加：{os.path.basename(full_path)}")
                return
        default_mode = MODE_10BIT if self._default_10bit else MODE_8BIT
        try:
            new_key = AutoHDRManager.find_free_subkey()
            AutoHDRManager.save_app(new_key, full_path, default_mode)
            self.load_data()
            self.show_success("添加成功", f"已为 {os.path.basename(full_path)} 启用 {default_mode}")
        except Exception as exc:
            self.show_error("添加失败", str(exc))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        added = 0
        for url in event.mimeData().urls():
            fp = url.toLocalFile()
            if fp and fp.lower().endswith((".exe", ".lnk")):
                self.add_app_entry(fp.replace("/", "\\"))
                added += 1
        if added > 0:
            self.load_data()

    def _close_state_tip(self) -> None:
        if self._state_tip is not None:
            try:
                self._state_tip.close()
            except Exception:
                pass
            self._state_tip = None

    def cleanup(self) -> None:
        self._close_state_tip()
        for worker in (self._load_worker, self._batch_worker):
            if worker is not None and worker.isRunning():
                try:
                    worker.quit()
                    worker.wait(1500)
                except Exception:
                    pass
        super().cleanup()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    page = AutoHDRModulePage()
    win = DMStandaloneWindow(
        page=page,
        window_title="DM工具箱 - Windows Auto HDR 管理器",
        nav_icon=FIF.BRIGHTNESS,
        nav_text="Auto HDR 管理器",
    )
    win.show()
    sys.exit(app.exec())
