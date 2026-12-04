# -*- coding: utf-8 -*-
"""
DM-Toolbox Windows 单例进程守护与跨进程唤醒模块
================================================
零外部依赖（不依赖 PySide6.QtNetwork），基于 Win32 命名互斥体 (Mutex) 与
自动重置事件 (Auto-Reset Event) 实现：
1. 确保桌面仅存在一个主程序实例；
2. 当用户再次点击桌面快捷方式 / DMBOX.exe / 一键启动脚本时，
   立即唤醒正在后台或最小化在系统托盘中的原主窗口并将其置顶恢复；
3. 支持通过 SDDL 安全描述符放行低/中/高完整性级别 (Admin <-> Standard) 之间的事件唤醒。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys
import threading
import time
from typing import Callable, Optional

_PREFIX = os.environ.get("DM_SINGLE_INSTANCE_PREFIX") or "DMToolbox_SingleInstance"
DEFAULT_MUTEX_NAME = rf"Local\{_PREFIX}_Mutex"
DEFAULT_WAKE_EVENT_NAME = rf"Local\{_PREFIX}_WakeEvent"

ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0x00000000
ASFW_ANY = 0xFFFFFFFF

# 允许 Administrators (BA) 与所有交互式登录用户 (IU) 触发 SetEvent，并标记 Medium Mandatory Label
_WAKE_EVENT_SDDL = "D:(A;;0x001F0003;;;BA)(A;;0x0002;;;IU)S:(ML;;NW;;;ME)"


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    class _SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", wintypes.BOOL),
        ]

    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE

    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateEventW.restype = wintypes.HANDLE

    _kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenEventW.restype = wintypes.HANDLE

    _kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.SetEvent.restype = wintypes.BOOL

    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]
    _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL

    _user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    _user32.AllowSetForegroundWindow.restype = wintypes.BOOL


def _resolve_names(
    mutex_name: Optional[str] = None,
    wake_event_name: Optional[str] = None,
) -> tuple[str, str]:
    prefix = os.environ.get("DM_SINGLE_INSTANCE_PREFIX") or "DMToolbox_SingleInstance"
    return (
        mutex_name or rf"Local\{prefix}_Mutex",
        wake_event_name or rf"Local\{prefix}_WakeEvent",
    )


def signal_existing_instance(
    wake_event_name: Optional[str] = None,
    retries: int = 8,
    delay: float = 0.04,
) -> bool:
    """唤醒正在运行的 DM-Toolbox 实例，返回是否成功发送唤醒信号。"""
    if sys.platform != "win32":
        return False

    _, ev_name = _resolve_names(wake_event_name=wake_event_name)
    try:
        _user32.AllowSetForegroundWindow(ASFW_ANY)
    except Exception:
        pass

    for attempt in range(max(1, retries)):
        h_event = _kernel32.OpenEventW(EVENT_MODIFY_STATE, False, ev_name)
        if h_event:
            try:
                _kernel32.SetEvent(h_event)
            finally:
                _kernel32.CloseHandle(h_event)
            return True
        if attempt + 1 < retries:
            time.sleep(delay)
    return False


class SingleInstanceGuard:
    """Win32 命名互斥体单例守卫 + 后台事件唤醒监听器。"""

    def __init__(
        self,
        mutex_name: Optional[str] = None,
        wake_event_name: Optional[str] = None,
    ) -> None:
        m_name, e_name = _resolve_names(mutex_name, wake_event_name)
        self.mutex_name = m_name
        self.wake_event_name = e_name
        self._mutex_handle: Optional[int] = None
        self._wake_event_handle: Optional[int] = None
        self._listener_thread: Optional[threading.Thread] = None
        self._stopping = False

    def acquire(self) -> bool:
        """尝试抢占主实例互斥体；若已有实例运行则返回 False。"""
        if sys.platform != "win32":
            return True
        if self._mutex_handle:
            return True

        ctypes.set_last_error(0)
        h_mutex = _kernel32.CreateMutexW(None, False, self.mutex_name)
        err = ctypes.get_last_error()
        if not h_mutex:
            return True

        if err == ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(h_mutex)
            return False

        self._mutex_handle = int(h_mutex)
        self._wake_event_handle = self._create_wake_event()
        return True

    def _create_wake_event(self) -> Optional[int]:
        sd_ptr = ctypes.c_void_p()
        sa_ptr = None
        sa = None
        try:
            ok = _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                _WAKE_EVENT_SDDL,
                1,  # SDDL_REVISION_1
                ctypes.byref(sd_ptr),
                None,
            )
            if ok and sd_ptr.value:
                sa = _SECURITY_ATTRIBUTES(
                    nLength=ctypes.sizeof(_SECURITY_ATTRIBUTES),
                    lpSecurityDescriptor=sd_ptr.value,
                    bInheritHandle=False,
                )
                sa_ptr = ctypes.byref(sa)
        except Exception:
            sd_ptr = ctypes.c_void_p()
            sa_ptr = None

        try:
            h_event = _kernel32.CreateEventW(sa_ptr, False, False, self.wake_event_name)
            return int(h_event) if h_event else None
        finally:
            if sd_ptr.value:
                try:
                    _kernel32.LocalFree(sd_ptr)
                except Exception:
                    pass

    def start_listening(self, callback: Callable[[], None]) -> None:
        """启动守护线程监听后续实例的唤醒信号。"""
        if sys.platform != "win32" or not self._wake_event_handle:
            return
        if self._listener_thread is not None and self._listener_thread.is_alive():
            return

        self._stopping = False

        def _loop() -> None:
            h_event = self._wake_event_handle
            while not self._stopping and h_event:
                res = _kernel32.WaitForSingleObject(h_event, 500)
                if self._stopping:
                    break
                if res == WAIT_OBJECT_0:
                    try:
                        callback()
                    except Exception:
                        pass

        t = threading.Thread(target=_loop, name="DMToolboxWakeListener", daemon=True)
        self._listener_thread = t
        t.start()

    def release(self) -> None:
        """幂等释放监听器线程、唤醒事件句柄与互斥体句柄。"""
        self._stopping = True
        if sys.platform == "win32" and self._wake_event_handle:
            try:
                _kernel32.SetEvent(self._wake_event_handle)
            except Exception:
                pass
        if self._listener_thread is not None:
            try:
                self._listener_thread.join(timeout=1.0)
            except Exception:
                pass
            self._listener_thread = None
        if sys.platform == "win32":
            if self._wake_event_handle:
                try:
                    _kernel32.CloseHandle(self._wake_event_handle)
                except Exception:
                    pass
                self._wake_event_handle = None
            if self._mutex_handle:
                try:
                    _kernel32.CloseHandle(self._mutex_handle)
                except Exception:
                    pass
                self._mutex_handle = None
