# -*- coding: utf-8 -*-
"""
安全的程序重启引擎 (Process Control)
===================================
在修改 Windows 显卡偏好后，允许用户对选中的日常软件执行“设置并立即重启”，
使其立刻从独显迁至核显并释放 VRAM。

安全红线：
1. 严禁重启当前工具自身 (`os.getpid()`)；
2. 严禁重启 Windows 核心系统进程 (`CRITICAL_SYSTEM_EXES`)；
3. 支持 Win32 常规桌面程序（记录 exe/cwd 后优雅退出再脱离重启）；
4. 支持微软商店 UWP / MSIX 应用（通过 `explorer.exe shell:AppsFolder\\<AUMID>` 重新拉起）；
5. 特殊内置子进程（如 `steamwebhelper.exe`）只需终止，宿主 Steam 会自动按新偏好拉起。
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence

import psutil

from .app_discovery import CRITICAL_SYSTEM_EXES, get_process_aumid
from .registry_prefs import is_uwp_key, normalize_identifier

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000

# 仅需结束即可由宿主自动拉起的界面子进程
AUTO_RESPAWN_HELPERS = {
    "steamwebhelper.exe",
    "msedgewebview2.exe",
}


@dataclass
class RestartResult:
    identifier: str
    success: bool
    message: str
    restarted_count: int = 0
    relaunched: bool = False


def is_restart_allowed(identifier: str, exe_path: str = "") -> tuple[bool, str]:
    """检查目标程序是否允许执行一键重启。"""
    exe_name = Path(exe_path or identifier).name.lower() if not is_uwp_key(identifier) else ""
    if exe_name in CRITICAL_SYSTEM_EXES:
        return False, f"{exe_name} 属于系统关键进程，禁止自动重启（请重启电脑生效）"
    if is_uwp_key(identifier):
        low = identifier.lower()
        if any(k in low for k in ("shellexperiencehost", "client.cbs", "runtimebroker", "startmenuexperiencehost")):
            return False, "系统 UWP 组件禁止自动重启"
        return True, ""
    norm = normalize_identifier(exe_path or identifier)
    if not norm or not os.path.isfile(norm):
        return False, "找不到可执行文件路径，无法自动拉起"
    return True, ""


def _find_matching_processes(identifier: str, exe_path: str = "") -> List[psutil.Process]:
    self_pid = os.getpid()
    matches: List[psutil.Process] = []
    uwp = is_uwp_key(identifier)
    target_low = identifier.lower() if uwp else normalize_identifier(exe_path or identifier).lower()

    for proc in psutil.process_iter(["pid", "name"]):
        pid = proc.info.get("pid") or 0
        if pid <= 4 or pid == self_pid:
            continue
        try:
            if uwp:
                aumid = get_process_aumid(pid)
                if aumid and aumid.lower() == target_low:
                    matches.append(proc)
            else:
                p_exe = proc.exe()
                if p_exe and normalize_identifier(p_exe).lower() == target_low:
                    matches.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return matches


def restart_application(
    identifier: str,
    *,
    exe_path: str = "",
    graceful_timeout: float = 3.0,
) -> RestartResult:
    """
    安全重启指定应用（Win32 或 UWP/MSIX）。
    若该应用当前未运行，则直接返回无需重启。
    """
    allowed, reason = is_restart_allowed(identifier, exe_path)
    if not allowed:
        return RestartResult(identifier=identifier, success=False, message=reason)

    procs = _find_matching_processes(identifier, exe_path)
    if not procs:
        return RestartResult(
            identifier=identifier,
            success=True,
            message="该程序当前未运行，下次启动时将自动生效",
            restarted_count=0,
            relaunched=False,
        )

    uwp = is_uwp_key(identifier)
    norm_exe = normalize_identifier(exe_path or identifier) if not uwp else ""
    exe_name = Path(norm_exe).name.lower() if norm_exe else ""

    # 记录主进程工作目录以便重拉
    launch_cwd: Optional[str] = None
    if norm_exe:
        launch_cwd = str(Path(norm_exe).parent)

    # 先发优雅结束信号
    for p in procs:
        try:
            p.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    gone, alive = psutil.wait_procs(procs, timeout=graceful_timeout)
    for p in alive:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    if alive:
        psutil.wait_procs(alive, timeout=1.5)

    terminated_count = len(procs)

    # 宿主自动拉起的网页子进程无需手动启动
    if exe_name in AUTO_RESPAWN_HELPERS:
        return RestartResult(
            identifier=identifier,
            success=True,
            message=f"已关闭 {terminated_count} 个 {exe_name} 进程，宿主程序将自动按新显卡偏好重新拉起",
            restarted_count=terminated_count,
            relaunched=True,
        )

    # 等待内核完全释放进程句柄
    time.sleep(0.35)

    try:
        if uwp:
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{identifier}"],
                creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
        else:
            subprocess.Popen(
                [norm_exe],
                cwd=launch_cwd,
                creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
        return RestartResult(
            identifier=identifier,
            success=True,
            message=f"已重启 {Path(norm_exe).name if norm_exe else identifier}（结束 {terminated_count} 个进程并重新拉起）",
            restarted_count=terminated_count,
            relaunched=True,
        )
    except Exception as exc:
        return RestartResult(
            identifier=identifier,
            success=False,
            message=f"已关闭旧进程，但重新启动失败：{exc}",
            restarted_count=terminated_count,
            relaunched=False,
        )
