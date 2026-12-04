# -*- coding: utf-8 -*-
"""
DM-Toolbox 单例锁与后台/托盘窗口唤醒测试
==========================================
验证：
1. SingleInstanceGuard 互斥锁抢占、释放与重复启动拦截；
2. 跨进程信号唤醒 (signal_existing_instance -> listener callback)；
3. DMToolboxWindow 缩到系统托盘后，通过 _WakeBridge 收到跨进程唤醒信号并恢复显示；
4. 真实启动子进程运行 launcher/main.py 时，若主实例已存在则立即退出 (code 0) 并唤醒原实例；
5. DMBOX.cs / DMBOX.exe 包含原生唤醒事件与 PE 头校验。
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from common.single_instance import SingleInstanceGuard, signal_existing_instance
from common import launcher_settings as ls
import launcher.main as lm


def _wait_until(app: QApplication, cond, timeout_ms: int = 4000) -> bool:
    loop = QEventLoop()
    elapsed = {"ms": 0}

    def tick():
        app.processEvents()
        elapsed["ms"] += 30
        if cond() or elapsed["ms"] >= timeout_ms:
            loop.quit()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(30)
    loop.exec()
    timer.stop()
    return bool(cond())


def test_guard_acquire_release_and_cross_process_wake():
    prefix = f"DMTest_{uuid.uuid4().hex[:10]}"
    m_name = rf"Local\{prefix}_Mutex"
    e_name = rf"Local\{prefix}_WakeEvent"

    g1 = SingleInstanceGuard(mutex_name=m_name, wake_event_name=e_name)
    g2 = SingleInstanceGuard(mutex_name=m_name, wake_event_name=e_name)
    woken = threading.Event()
    try:
        assert g1.acquire() is True
        assert g2.acquire() is False
        g1.start_listening(woken.set)

        # 子进程触发唤醒信号
        env = os.environ.copy()
        env["DM_SINGLE_INSTANCE_PREFIX"] = prefix
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, '.'); "
                "from common.single_instance import SingleInstanceGuard, signal_existing_instance; "
                "g = SingleInstanceGuard(); assert not g.acquire(); "
                "assert signal_existing_instance() is True",
            ],
            cwd=str(ROOT_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res.returncode == 0, res.stderr
        assert woken.wait(timeout=2.0), "主实例未在规定时间内收到子进程唤醒信号"
    finally:
        g2.release()
        g1.release()

    # 主实例释放后，新实例应可重新抢占成功
    g3 = SingleInstanceGuard(mutex_name=m_name, wake_event_name=e_name)
    try:
        assert g3.acquire() is True
    finally:
        g3.release()


def test_tray_hidden_window_woken_via_wake_bridge(tmp_path, monkeypatch):
    import common.config_manager as _cm

    cfg_root = tmp_path / "appdata" / "ToolboxMaster" / "config"
    cfg_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(_cm, "CONFIG_ROOT", cfg_root)
    ls.set_minimize_to_tray_on_close(True)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "hide", lambda self: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *a, **kw: None)

    prefix = f"DMTestTray_{uuid.uuid4().hex[:10]}"
    guard = SingleInstanceGuard(
        mutex_name=rf"Local\{prefix}_Mutex",
        wake_event_name=rf"Local\{prefix}_WakeEvent",
    )
    assert guard.acquire() is True

    app = QApplication.instance() or QApplication(sys.argv)
    win = lm.DMToolboxWindow()
    bridge = lm._WakeBridge(win)
    bridge.wake_requested.connect(win.show_from_tray, Qt.ConnectionType.QueuedConnection)
    guard.start_listening(bridge.wake_requested.emit)

    try:
        win.show()
        app.processEvents()
        win.close()
        app.processEvents()
        assert win.isVisible() is False

        # 发送唤醒事件模拟用户再次点击桌面图标
        assert signal_existing_instance(wake_event_name=guard.wake_event_name) is True
        assert _wait_until(app, lambda: win.isVisible(), timeout_ms=3000), "隐藏到托盘的主窗口未被唤醒恢复"
    finally:
        guard.release()
        win._force_quit = True
        win.close()
        app.setQuitOnLastWindowClosed(True)
        app.processEvents()


def test_secondary_launcher_subprocess_exits_and_wakes_primary():
    prefix = f"DMTestLauncher_{uuid.uuid4().hex[:10]}"
    guard = SingleInstanceGuard(
        mutex_name=rf"Local\{prefix}_Mutex",
        wake_event_name=rf"Local\{prefix}_WakeEvent",
    )
    woken = threading.Event()
    assert guard.acquire() is True
    guard.start_listening(woken.set)

    try:
        env = os.environ.copy()
        env["DM_SINGLE_INSTANCE_PREFIX"] = prefix
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["DM_DISABLE_AUTO_UPDATE_CHECK"] = "1"
        t0 = time.monotonic()
        res = subprocess.run(
            [sys.executable, "-B", "launcher/main.py"],
            cwd=str(ROOT_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        elapsed = time.monotonic() - t0
        assert res.returncode == 0, res.stderr
        assert elapsed < 5.0, f"重复启动未快速退出 ({elapsed:.2f}s)"
        assert woken.wait(timeout=2.0), "重复启动 launcher/main.py 未唤醒主实例"
    finally:
        guard.release()


def test_dmbox_native_bootstrapper_contains_wake_logic():
    cs_text = (ROOT_DIR / "DMBOX.cs").read_text(encoding="utf-8")
    assert "DMToolbox_SingleInstance_WakeEvent" in cs_text
    assert "TryWakeExistingInstance" in cs_text
    exe_path = ROOT_DIR / "DMBOX.exe"
    assert exe_path.exists() and exe_path.read_bytes()[:2] == b"MZ"
