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
    "settings_page",
]

EXPECTED_INNER_CLASSES = {
    "mfg_page": "MFGModulePage",
    "dlss5_page": "DLSS5ModulePage",
    "hardware_page": "HardwareModulePage",
    "autohdr_page": "AutoHDRModulePage",
    "indicator_page": "IndicatorModulePage",
    "jxr_page": "JXRModulePage",
}


def test_fluent_mainwindow_all_8_pages_smoke():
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
