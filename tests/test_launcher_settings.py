# -*- coding: utf-8 -*-
"""Unit & headless Qt tests for auto-start and close-to-tray launcher settings."""

from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")
os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

import common.config_manager as _cm
import common.launcher_settings as ls
from launcher.main import DMToolboxWindow


@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    cfg_root = tmp_path / "appdata" / "ToolboxMaster" / "config"
    cfg_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(_cm, "CONFIG_ROOT", cfg_root)
    return cfg_root


def test_launcher_settings_defaults_and_persistence(isolated_config):
    assert ls.get_launcher_settings_file() == isolated_config / "launcher_settings.json"
    cfg = ls.get_launcher_settings()
    assert cfg == {"auto_start": False, "minimize_to_tray_on_close": False}

    assert ls.set_minimize_to_tray_on_close(True) is True
    cfg2 = ls.get_launcher_settings()
    assert cfg2["minimize_to_tray_on_close"] is True
    assert cfg2["auto_start"] is False

    assert ls.set_minimize_to_tray_on_close(False) is True
    assert ls.get_launcher_settings()["minimize_to_tray_on_close"] is False


def test_resolve_autostart_command(tmp_path):
    (tmp_path / "DMBOX.exe").write_bytes(b"MZ")
    (tmp_path / "runtime").mkdir()
    pyw = tmp_path / "runtime" / "pythonw.exe"
    pyw.write_bytes(b"MZ")
    (tmp_path / "launcher").mkdir()
    main_py = tmp_path / "launcher" / "main.py"
    main_py.write_text("# main\n", encoding="utf-8")

    cmd_exe, args_exe, cwd_exe = ls.resolve_autostart_command(tmp_path, prefer_exe=True)
    assert cmd_exe == str(tmp_path / "DMBOX.exe")
    assert args_exe == ""
    assert cwd_exe == str(tmp_path.resolve())

    cmd_py, args_py, cwd_py = ls.resolve_autostart_command(tmp_path, prefer_exe=False)
    assert cmd_py == str(pyw)
    assert args_py == f'-B "{main_py}"'
    assert cwd_py == str(tmp_path.resolve())

    (tmp_path / "DMBOX.exe").unlink()
    cmd_fb, args_fb, _ = ls.resolve_autostart_command(tmp_path, prefer_exe=True)
    assert cmd_fb == str(pyw)
    assert args_fb == f'-B "{main_py}"'


def test_build_task_scheduler_xml_escaping_and_fields():
    xml_str = ls.build_task_scheduler_xml(
        command=r"D:\工具 & 测试\DMBOX.exe",
        arguments='-B "D:\\工具 & 测试\\launcher\\main.py"',
        working_dir=r"D:\工具 & 测试",
        user_id=r"DESKTOP\测试&用户",
    )
    assert xml_str.startswith('<?xml version="1.0" encoding="UTF-16"?>')
    root = ET.fromstring(xml_str.split("\n", 1)[1])
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert root.findtext(".//t:RunLevel", namespaces=ns) == "HighestAvailable"
    assert root.findtext(".//t:DisallowStartIfOnBatteries", namespaces=ns) == "false"
    assert root.findtext(".//t:StopIfGoingOnBatteries", namespaces=ns) == "false"
    assert root.findtext(".//t:ExecutionTimeLimit", namespaces=ns) == "PT0S"
    assert root.findtext(".//t:Command", namespaces=ns) == r"D:\工具 & 测试\DMBOX.exe"
    assert root.findtext(".//t:WorkingDirectory", namespaces=ns) == r"D:\工具 & 测试"
    assert root.findtext(".//t:Principals/t:Principal/t:UserId", namespaces=ns) == r"DESKTOP\测试&用户"


def test_set_auto_start_task_registry_fallback_and_disable(isolated_config, monkeypatch):
    calls = []

    monkeypatch.setattr(ls, "_create_scheduled_task", lambda root_dir=None: (calls.append("create_task") or True, ""))
    monkeypatch.setattr(ls, "_delete_scheduled_task", lambda: calls.append("delete_task") or True)
    monkeypatch.setattr(ls, "_set_registry_run", lambda enabled, root_dir=None: (calls.append(("reg", enabled)) or True, ""))

    ok, msg = ls.set_auto_start(True)
    assert ok is True
    assert "计划任务" in msg
    assert calls == ["create_task", ("reg", False)]
    assert ls.get_launcher_settings()["auto_start"] is True

    calls.clear()
    monkeypatch.setattr(ls, "_create_scheduled_task", lambda root_dir=None: (False, "Access is denied"))
    ok, msg = ls.set_auto_start(True)
    assert ok is True
    assert "登录项" in msg
    assert calls == [("reg", True)]
    assert ls.get_launcher_settings()["auto_start"] is True

    calls.clear()
    ok, msg = ls.set_auto_start(False)
    assert ok is True
    assert calls == ["delete_task", ("reg", False)]
    assert ls.get_launcher_settings()["auto_start"] is False

    # Double failure must NOT persist auto_start=True
    monkeypatch.setattr(ls, "_create_scheduled_task", lambda root_dir=None: (False, "denied"))
    monkeypatch.setattr(ls, "_set_registry_run", lambda enabled, root_dir=None: (False, "reg denied"))
    ok, msg = ls.set_auto_start(True)
    assert ok is False
    assert "reg denied" in msg
    assert ls.get_launcher_settings()["auto_start"] is False


def test_settings_page_defaults_and_failed_autostart_revert(isolated_config, monkeypatch):
    app = QApplication.instance() or QApplication(sys.argv)
    win = DMToolboxWindow()
    try:
        win.show()
        win.navigate_to("settings_page")
        app.processEvents()
        sp = win.pages["settings_page"]

        assert sp.card_auto_start.switchButton.isChecked() is False
        assert sp.card_minimize_to_tray.switchButton.isChecked() is False

        sp.card_minimize_to_tray.setChecked(True)
        app.processEvents()
        assert ls.get_launcher_settings()["minimize_to_tray_on_close"] is True
        assert win._minimize_to_tray_enabled is True

        sp.card_minimize_to_tray.setChecked(False)
        app.processEvents()
        assert ls.get_launcher_settings()["minimize_to_tray_on_close"] is False
        assert win._minimize_to_tray_enabled is False

        import launcher.pages.settings_page as sp_mod
        monkeypatch.setattr(sp_mod, "set_auto_start", lambda enabled: (False, "权限不足"))
        sp.card_auto_start.setChecked(True)
        app.processEvents()
        assert sp.card_auto_start.switchButton.isChecked() is False
        assert ls.get_launcher_settings()["auto_start"] is False
    finally:
        win._force_quit = True
        win.close()
        app.setQuitOnLastWindowClosed(True)
        app.processEvents()


def test_close_to_tray_available_show_and_quit(isolated_config, monkeypatch):
    ls.set_minimize_to_tray_on_close(True)
    tray_events = []
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: tray_events.append("show"))
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: tray_events.append("hide"))
    monkeypatch.setattr(
        QSystemTrayIcon,
        "showMessage",
        lambda self, title, msg, icon=None, ms=0: tray_events.append(("msg", title)),
    )

    app = QApplication.instance() or QApplication(sys.argv)
    win = DMToolboxWindow()
    try:
        win.show()
        win.navigate_to("settings_page")
        app.processEvents()

        # First close should hide to tray without cleaning up pages
        win.close()
        app.processEvents()
        assert win.isVisible() is False
        assert win._tray_icon is not None
        assert win.pages["settings_page"].is_initialized is True
        assert app.quitOnLastWindowClosed() is False
        assert ("msg", "DM工具箱") in tray_events

        # Second close only hides without repeating balloon message
        msg_count = sum(1 for e in tray_events if isinstance(e, tuple) and e[0] == "msg")
        win.show_from_tray()
        app.processEvents()
        assert win.isVisible() is True

        win.close()
        app.processEvents()
        assert win.isVisible() is False
        assert sum(1 for e in tray_events if isinstance(e, tuple) and e[0] == "msg") == msg_count

        quit_called = []
        monkeypatch.setattr(app, "quit", lambda: quit_called.append(True))
        win.quit_application()
        app.processEvents()
        assert win._force_quit is True
        assert win._tray_icon is None
        assert app.quitOnLastWindowClosed() is True
        assert quit_called == [True]
    finally:
        win._force_quit = True
        win.close()
        app.setQuitOnLastWindowClosed(True)
        app.processEvents()


def test_close_to_minimize_when_tray_unavailable(isolated_config, monkeypatch):
    ls.set_minimize_to_tray_on_close(True)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))

    app = QApplication.instance() or QApplication(sys.argv)
    win = DMToolboxWindow()
    try:
        win.show()
        app.processEvents()
        win.close()
        app.processEvents()
        assert win.isMinimized() is True
        assert win._tray_icon is None
    finally:
        win._force_quit = True
        win.close()
        app.setQuitOnLastWindowClosed(True)
        app.processEvents()
