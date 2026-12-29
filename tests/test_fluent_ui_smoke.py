# -*- coding: utf-8 -*-
"""
Headless UI Smoke Test for DM-Toolbox Win11 Fluent Design Refactor.
Runs under QT_QPA_PLATFORM=offscreen to verify:
1. Main FluentWindow shell mounts all 8 sidebar pages with unique objectNames.
2. Lazy-loading triggers ensure_initialized() on every single page (real DMModulePage subclasses).
3. All internal sub-tabs across hardware_page, mfg_page, and dlss5_page switch cleanly.
4. Dark <-> Light theme toggling works without error and syncs apps/app5_jxr/settings.json.
5. cleanup_all_pages() releases QFileSystemWatcher handles and shuts down with zero exceptions.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")
os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication
from qfluentwidgets import isDarkTheme

from common.config_manager import get_global_theme_mode, set_global_theme
from dm_ui_core import DMModulePage, apply_fluent_theme
from launcher.main import DMToolboxWindow


EXPECTED_ALL_PAGES = [
    "home_page",
    "mfg_page",
    "dlss5_page",
    "hardware_page",
    "autohdr_page",
    "indicator_page",
    "jxr_page",
    "gputaskman_page",
    "gpupref_page",
    "settings_page",
]

EXPECTED_INNER_CLASSES = {
    "mfg_page": "MFGModulePage",
    "dlss5_page": "DLSS5ModulePage",
    "hardware_page": "HardwareModulePage",
    "autohdr_page": "AutoHDRModulePage",
    "indicator_page": "IndicatorModulePage",
    "jxr_page": "JXRModulePage",
    "gputaskman_page": "GpuTaskManagerPage",
    "gpupref_page": "GpuPrefPage",
}


def test_fluent_mainwindow_all_8_pages_smoke(tmp_path=None, monkeypatch=None):
    import tempfile
    if monkeypatch is not None and tmp_path is not None:
        import common.config_manager as _cm
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
        cfg_root = tmp_path / "appdata" / "ToolboxMaster" / "config"
        cfg_root.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(_cm, "CONFIG_ROOT", cfg_root)
    app = QApplication.instance() or QApplication(sys.argv)
    orig_theme_mode = get_global_theme_mode()

    caught_errors = []
    orig_hook = sys.excepthook

    def _capture_exc(exc_type, exc_val, exc_tb):
        caught_errors.append((exc_type, exc_val))
        orig_hook(exc_type, exc_val, exc_tb)

    sys.excepthook = _capture_exc
    win = None
    try:
        win = DMToolboxWindow()
        win.show()
        app.processEvents()
        assert list(win.pages.keys()) == EXPECTED_ALL_PAGES

        # 1. Verify unique objectNames and lazy initialization on switch
        seen_obj_names = set()
        for pid in EXPECTED_ALL_PAGES:
            page = win.pages[pid]
            assert isinstance(page, DMModulePage)
            assert page.objectName() == pid
            assert pid not in seen_obj_names
            seen_obj_names.add(pid)

            assert win.navigate_to(pid), f"Failed to switch to {pid}"
            app.processEvents()
            assert page.is_initialized, f"Page {pid} failed to lazy-initialize"

        # 2. Verify every proxied module loaded its real DMModulePage implementation
        for pid, expected_cls in EXPECTED_INNER_CLASSES.items():
            inner = win.pages[pid].inner_page
            assert inner is not None, f"{pid} inner_page is None"
            assert type(inner).__name__ == expected_cls, (
                f"{pid} expected {expected_cls}, got {type(inner).__name__}"
            )

        # 3. Exercise internal SegmentedWidget sub-tabs
        hw_inner = win.pages["hardware_page"].inner_page
        for tab in ("overview", "cpu", "gpu", "board", "memory", "disk", "extras"):
            hw_inner._switch_tab(tab)
            app.processEvents()

        mfg_inner = win.pages["mfg_page"].inner_page
        for tab in ("library", "inject", "updates", "rollback"):
            mfg_inner._switch_tab(tab)
            app.processEvents()

        dlss5_inner = win.pages["dlss5_page"].inner_page
        for tab in ("library", "inject", "hook_patches", "cloud"):
            dlss5_inner._switch_tab(tab)
            app.processEvents()

        # 3b. Real pivot clicks must switch QStackedWidget (all Pivot/SegmentedWidget pages)
        for inner, keys in (
            (hw_inner, ("overview", "cpu", "gpu", "board", "memory", "disk", "extras")),
            (mfg_inner, ("library", "inject", "updates", "rollback")),
            (dlss5_inner, ("library", "inject", "hook_patches", "cloud")),
        ):
            win.navigate_to(inner.page_id)
            app.processEvents()
            for idx, key in enumerate(keys):
                inner.pivot.widget(key).click()
                app.processEvents()
                assert inner.sub_stack.currentIndex() == idx
                assert inner.sub_stack.currentWidget() is inner._sub_pages[key]
                assert inner.sub_stack.currentWidget().isVisible()

        # 3c. Cloud update toolbars: one-click update buttons + 3 bases + 2 models rows
        from qfluentwidgets import PrimaryPushButton, PushButton
        assert mfg_inner.btn_update_all.text() == "一键全部更新"
        assert isinstance(mfg_inner.btn_update_all, PrimaryPushButton)
        assert type(mfg_inner.btn_check_all) is PushButton
        assert dlss5_inner.btn_update_all.text() == "一键全部更新"
        assert isinstance(dlss5_inner.btn_update_all, PrimaryPushButton)
        assert list(dlss5_inner._cloud_rows.keys()) == [
            "MODE_A", "MODE_B", "MODE_C", "NR_RTX20_30_40", "NR_RTX50",
        ]
        for row in dlss5_inner._cloud_rows.values():
            assert row["combo"].minimumWidth() >= 380
            assert row["btn_chk"].text() == "检查"
            assert row["btn_apply"].text() == "应用/下载"
            assert row["btn_imp"].text() == "导入"
        for row in mfg_inner._comp_rows.values():
            assert row["combo"].minimumWidth() >= 380
        assert "三底座" in dlss5_inner.header.subtitle_text() if hasattr(dlss5_inner.header, "subtitle_text") else True

        # 3d. Embedded JXR workbench page inside DMToolboxWindow
        win.navigate_to("jxr_page")
        app.processEvents()
        jxr_inner = win.pages["jxr_page"].inner_page
        assert jxr_inner.combo_tonemap.count() == 3
        assert 60 <= jxr_inner.slider_quality.value() <= 100
        assert jxr_inner.edit_output.minimumWidth() >= 240
        assert jxr_inner.combo_tonemap.width() == jxr_inner.combo_peak.width() == jxr_inner.combo_conc.width()
        from apps.app5_jxr import engine as jxr_engine
        assert jxr_engine.native_available() and "libultrahdr 1.5.1" in jxr_engine.get_library_version()

        import tempfile
        from PySide6.QtGui import QColor, QImage
        with tempfile.TemporaryDirectory() as td_jxr:
            sample = Path(td_jxr) / "sample.png"
            img = QImage(64, 64, QImage.Format.Format_RGB32)
            img.fill(QColor(180, 120, 60))
            assert img.save(str(sample))
            assert jxr_inner.add_paths([str(sample)]) == 1
            assert jxr_inner.table.rowCount() == 1
            jxr_inner.table.selectRow(0)
            jxr_inner.remove_selected()
            assert jxr_inner.table.rowCount() == 0

        # 3e. All refactored secondary dialogs must be native Fluent MessageBoxBase & survive theme toggles
        from qfluentwidgets import MessageBoxBase
        from apps.app2_mfg.core.models import GameInfo, QualificationStatus
        from apps.app2_mfg.fluent_dialogs import ModernTranslationGuideDialog, OptiScalerPresetDialog
        from common.app_updater import AppUpdateDialog
        from common.fluent_dialogs import AddGameDialog, ModernRHIGuideDialog, RunningProcessPickerDialog
        from common.game_detail_dialog import GameDetailInjectDialog
        from common.game_library_widget import DLSSSwapperGamePickerDialog

        dummy_game = GameInfo("SmokeGame", "manual", "C:/tmp", "C:/tmp", "C:/tmp/smoke.exe", "smoke.exe", QualificationStatus.QUALIFIED)
        dummy_rel = [{"tag_name": "v9.9.9", "name": "Smoke", "published_at": "2026-12-01T00:00:00Z", "body": "## Notes", "assets": [{"name": "DM-BOX.exe", "size": 1024, "browser_download_url": "https://example.com/DM-BOX.exe"}]}]
        dialogs = [
            GameDetailInjectDialog(dummy_game, is_dark=isDarkTheme(), parent=win),
            OptiScalerPresetDialog(win, is_dark=isDarkTheme(), game=dummy_game, initial_mode="B"),
            AddGameDialog(is_dark=isDarkTheme(), parent=win),
            RunningProcessPickerDialog(win, is_dark=isDarkTheme()),
            ModernRHIGuideDialog(win, game_info=dummy_game, is_dark=isDarkTheme()),
            ModernTranslationGuideDialog(win, is_dark=isDarkTheme(), initial_tab=1),
            AppUpdateDialog(win, is_dark=isDarkTheme(), preloaded_releases=dummy_rel),
            DLSSSwapperGamePickerDialog([dummy_game], is_dark=isDarkTheme(), parent=win),
        ]
        for dlg in dialogs:
            assert isinstance(dlg, MessageBoxBase), f"{type(dlg).__name__} must inherit MessageBoxBase"
            dlg.show()
            app.processEvents()
        apply_fluent_theme("light")
        app.processEvents()
        apply_fluent_theme("dark")
        app.processEvents()
        for dlg in dialogs:
            if hasattr(dlg, "speed_test_worker") and dlg.speed_test_worker and dlg.speed_test_worker.isRunning():
                dlg.speed_test_worker.cancel()
                dlg.speed_test_worker.wait(1500)
            dlg.close()
        app.processEvents()

        # 4. Toggle Dark <-> Light theme back and forth & verify app5_jxr settings.json sync
        jxr_settings = ROOT_DIR / "apps" / "app5_jxr" / "settings.json"
        first_dark = isDarkTheme()

        win.toggle_theme()
        app.processEvents()
        second_dark = isDarkTheme()
        assert second_dark != first_dark, "First theme toggle did not flip theme"
        if jxr_settings.exists():
            data = json.loads(jxr_settings.read_text(encoding="utf-8"))
            assert data.get("Theme") == ("dark" if second_dark else "light")

        win.toggle_theme()
        app.processEvents()
        third_dark = isDarkTheme()
        assert third_dark == first_dark, "Second theme toggle did not restore theme"
        if jxr_settings.exists():
            data = json.loads(jxr_settings.read_text(encoding="utf-8"))
            assert data.get("Theme") == ("dark" if third_dark else "light")

        # 5. Cleanup all pages & verify QFileSystemWatcher release
        win.cleanup_all_pages()
        assert not mfg_inner._ini_watcher.files(), "MFG QFileSystemWatcher files not released"
        assert not mfg_inner._ini_watcher.directories(), "MFG QFileSystemWatcher dirs not released"

        win.close()
        app.processEvents()

        assert not caught_errors, f"Uncaught Qt slot exceptions: {caught_errors}"
    finally:
        sys.excepthook = orig_hook
        if win is not None:
            try:
                win.cleanup_all_pages()
                win.close()
            except Exception:
                pass
        # Restore original theme mode so test leaves environment clean
        apply_fluent_theme(orig_theme_mode, save=True)


if __name__ == "__main__":
    test_fluent_mainwindow_all_8_pages_smoke()
    print("FLUENT_UI_HEADLESS_SMOKE_PASS")
