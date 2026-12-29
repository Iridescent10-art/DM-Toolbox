# -*- coding: utf-8 -*-
"""
后台异步采样与程序发现工作线程 (App 8: 显卡显存分配助手)
======================================================
所有 DXGI / PDH / NVML / AMD 探针、开始菜单扫描、UWP 注册表解析均在独立 QThread 中完成，
主线程仅负责接收信号并渲染 QFluentWidgets 组件，保证界面 60fps 零卡顿。
"""

from __future__ import annotations

import threading
from typing import Dict, List, Optional

from PySide6.QtCore import QThread, Signal

from .core.app_discovery import (
    DiagnosedProcess,
    DiscoveredApp,
    diagnose_running_processes,
    discover_recommended_apps,
    discover_uwp_apps,
    scan_start_menu_apps,
)
from .core.gpu_probe import DualGpuProbe, DualGpuTelemetry
from .core.registry_prefs import read_all_gpu_prefs


class GpuPrefPollWorker(QThread):
    """后台实时双显卡显存与进程诊断采样线程。"""

    sampled = Signal(object, list, dict)  # DualGpuTelemetry, list[DiagnosedProcess], dict[str, str]
    error_occurred = Signal(str)

    def __init__(self, interval: float = 2.0, parent=None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._wakeup = threading.Event()
        self._stop_flag = False
        self._paused = False
        self._suspended = False
        self._interval = max(1.0, float(interval))

    def set_interval(self, seconds: float) -> None:
        with self._lock:
            self._interval = max(1.0, float(seconds))
        self._wakeup.set()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)
        self._wakeup.set()

    def set_suspended(self, suspended: bool) -> None:
        with self._lock:
            self._suspended = bool(suspended)
        self._wakeup.set()

    def request_immediate_sample(self) -> None:
        self._wakeup.set()

    def stop(self) -> None:
        with self._lock:
            self._stop_flag = True
        self._wakeup.set()

    def run(self) -> None:
        probe = DualGpuProbe()
        try:
            # 略等 PDH 计数器建立基线
            self._wakeup.wait(0.25)
            self._wakeup.clear()

            while True:
                with self._lock:
                    if self._stop_flag:
                        break
                    paused = self._paused
                    suspended = self._suspended
                    interval = self._interval

                if not paused and not suspended:
                    try:
                        telemetry = probe.sample()
                        all_prefs = read_all_gpu_prefs()
                        diagnosed = diagnose_running_processes(telemetry.processes, all_prefs)
                        self.sampled.emit(telemetry, diagnosed, all_prefs)
                    except Exception as exc:
                        self.error_occurred.emit(str(exc))

                self._wakeup.wait(interval)
                self._wakeup.clear()
        finally:
            probe.close()


class AppDiscoveryWorker(QThread):
    """后台一次性扫描推荐软件、开始菜单 `.lnk` 与微软商店 UWP 应用。"""

    discovered = Signal(list, list, list, dict)  # recommended, start_menu, uwp, all_prefs
    failed = Signal(str)

    def __init__(
        self,
        running_exes: Optional[List[str]] = None,
        running_aumids: Optional[List[tuple[str, str]]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._running_exes = list(running_exes or [])
        self._running_aumids = list(running_aumids or [])

    def run(self) -> None:
        try:
            all_prefs = read_all_gpu_prefs()
            recommended = discover_recommended_apps(all_prefs, self._running_exes)
            exclude = {item.identifier for item in recommended}
            start_menu = scan_start_menu_apps(all_prefs, exclude_identifiers=exclude)
            uwp = discover_uwp_apps(all_prefs, self._running_aumids)
            self.discovered.emit(recommended, start_menu, uwp, all_prefs)
        except Exception as exc:
            self.failed.emit(str(exc))
