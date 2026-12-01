# -*- coding: utf-8 -*-
"""
Regression tests for:
1. Frosted wallpaper glass dialogs (FrostedMessageBoxBase & GameDetailInjectDialog)
2. Top-right InfoBar titlebar clearance (>= 54px) and non-overlapping vertical stacking
3. Mirror speedtest result formatting (readable names, ms integers, no `?ms`, all-timeout handling)
4. Sidebar gear dot badge + SettingsPage new-version pill highlight state machine
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")
os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from qfluentwidgets import InfoBar, InfoBarPosition, MessageBoxBase

from common.app_updater import APP_UPDATE_SIGNAL, format_speedtest_summary, get_mirror_display_name
from common.fluent_dialogs import FrostedMessageBoxBase
from common.game_detail_dialog import GameDetailInjectDialog
from apps.app2_mfg.core.models import GameInfo, QualificationStatus
from launcher.main import DMToolboxWindow


def test_speedtest_formatting_cases():
    # 1. Normal multi-node results (matching MirrorSpeedTestWorker 'latency' key)
    res_ok = {
        "direct": {"latency": 86, "ok": True},
        "ghproxy_com": {"latency": 142, "ok": True},
        "ghfast": {"latency": -1, "ok": False},
    }
    has_ok, title, detail = format_speedtest_summary(res_ok, "direct")
    assert has_ok is True
    assert "官方直连 (86ms)" in title
    assert "GHProxy 镜像 142ms" in detail
    assert "GHFast 镜像 超时" in detail
    assert "?" not in title and "?" not in detail
    assert "ghproxy_com" not in detail and "ghfast" not in detail

    # 2. All nodes timed out / unavailable
    res_fail = {
        "direct": {"latency": -1, "ok": False},
        "ghproxy_com": {"latency": -1, "ok": False},
    }
    has_ok2, title2, detail2 = format_speedtest_summary(res_fail, "")
    assert has_ok2 is False
    assert "超时" in title2 or "不可用" in title2
    assert "官方直连 超时" in detail2 and "GHProxy 镜像 超时" in detail2
    assert "已优选" not in title2

    assert get_mirror_display_name("direct") == "官方直连"
    assert get_mirror_display_name("ghproxy_com") == "GHProxy 镜像"


def test_frosted_dialogs_and_titlebar_infobar_and_update_badges():
    app = QApplication.instance() or QApplication(sys.argv)
    win = DMToolboxWindow()
    win.show()
    app.processEvents()

    # 1. TopRight InfoBar clearance below 48px FluentTitleBar & vertical stacking without overlap
    from qfluentwidgets.components.widgets.info_bar import TopRightInfoBarManager
    mgr = TopRightInfoBarManager()
    bar1 = InfoBar.info("通知1", "内容1", orient=Qt.Orientation.Horizontal, position=InfoBarPosition.TOP_RIGHT, duration=3000, parent=win)
    bar2 = InfoBar.success("通知2", "内容2", orient=Qt.Orientation.Horizontal, position=InfoBarPosition.TOP_RIGHT, duration=3000, parent=win)
    app.processEvents()
    p1 = mgr._pos(bar1)
    p2 = mgr._pos(bar2)
    assert p1.y() >= 52, f"bar1 overlaps titlebar at y={p1.y()}"
    assert p2.y() >= p1.y() + bar1.height() + 10, f"bar2 ({p2.y()}) overlaps bar1 ({p1.y()}+{bar1.height()})"
    bar1.close()
    bar2.close()

    # 2. Update dot badge on sidebar Settings gear + HomePage banner + SettingsPage pill highlight
    hp = win.home_page
    assert hp.card_update_banner.isHidden()

    win.navigate_to("settings_page")
    app.processEvents()
    sp = win.pages["settings_page"]
    assert not win._settings_nav_badge.isVisible()
    assert not sp.badge_new_version.isVisible()
    assert sp.card_check_update.button.text() == "检查更新"

    dummy_rel = [{"tag_name": "v9.9.9", "name": "Test Release", "published_at": "2026-12-01T00:00:00Z", "body": "## Notes", "assets": []}]
    APP_UPDATE_SIGNAL.update_status_changed.emit("v9.9.9", dummy_rel)
    app.processEvents()
    assert win._settings_nav_badge.isVisible()
    assert not hp.card_update_banner.isHidden()
    assert "v9.9.9" in hp.lbl_update_banner_title.text()
    assert sp.update_status_dot.isVisible()
    assert sp.badge_new_version.isVisible()
    assert "v9.9.9" in sp.badge_new_version.text()
    assert "v9.9.9" in sp.card_check_update.button.text()
    win.navigate_to("home_page")
    app.processEvents()
    assert hp.card_update_banner.isVisible()

    APP_UPDATE_SIGNAL.update_status_changed.emit("", [])
    app.processEvents()
    assert not win._settings_nav_badge.isVisible()
    assert hp.card_update_banner.isHidden()
    win.navigate_to("settings_page")
    app.processEvents()
    assert not sp.update_status_dot.isVisible()
    assert not sp.badge_new_version.isVisible()
    assert sp.card_check_update.button.text() == "检查更新"

    # 3. FrostedMessageBoxBase & GameDetailInjectDialog wallpaper frosted glass surface
    dummy_game = GameInfo("GlassGame", "manual", "C:/tmp", "C:/tmp", "C:/tmp/glass.exe", "glass.exe", QualificationStatus.QUALIFIED)
    dlg = GameDetailInjectDialog(dummy_game, is_dark=True, parent=win)
    assert isinstance(dlg, MessageBoxBase)
    assert isinstance(dlg, FrostedMessageBoxBase)
    assert dlg.widget.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    dlg.show()
    app.processEvents()
    pix = dlg._ensure_frosted_pixmap()
    assert pix is not None and not pix.isNull()
    dlg.close()

    win.close()


def test_auto_update_defaults_settings_and_silent_checker(tmp_path, monkeypatch):
    from PySide6.QtCore import QObject
    import common.app_updater as au

    cfg_path = tmp_path / "updater.json"
    monkeypatch.setattr(au, "UPDATER_CONFIG_FILE", cfg_path)

    cfg = au.get_updater_config()
    assert cfg["auto_check"] is True
    assert cfg["auto_popup_update"] is False

    # SilentUpdateChecker inherits QObject and picks first non-draft/non-prerelease release
    seen = []
    checker = au.SilentUpdateChecker(lambda tag, rels: seen.append((tag, len(rels))))
    assert isinstance(checker, QObject)

    releases = [
        {"tag_name": "v99.0.0-rc1", "draft": False, "prerelease": True},
        {"tag_name": "v98.0.0", "draft": True, "prerelease": False},
        {"tag_name": "v97.1.0", "draft": False, "prerelease": False},
    ]
    checker._on_check_finished(True, releases, "")
    assert seen == [("v97.1.0", 3)]
    saved = au.get_updater_config()
    assert saved["last_checked_tag"] == "v97.1.0"
    assert saved["last_check_time"] > 0

    # SettingsPage exposes both toggles cleanly and persists them
    app = QApplication.instance() or QApplication(sys.argv)
    win = DMToolboxWindow()
    try:
        win.navigate_to("settings_page")
        app.processEvents()
        sp = win.pages["settings_page"]
        assert sp.card_auto_check.switchButton.isChecked() is True
        assert sp.card_auto_popup.switchButton.isChecked() is False

        sp._on_auto_popup_changed(True)
        assert au.get_updater_config()["auto_popup_update"] is True
        sp._on_auto_check_changed(False)
        assert au.get_updater_config()["auto_check"] is False
    finally:
        win.close()
