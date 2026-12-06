# -*- coding: utf-8 -*-
"""小黑盒桌面版 helper 运行时拦截（IFEO + C# shim）。

小黑盒 2.x 的扩展包有内容哈希校验，改 hardware.mjs 会被重新下载；
这里不改任何安装文件，而是给 hardware-windows-helper.exe 注册 IFEO Debugger：
  小黑盒启动 helper 时，Windows 先运行我们的 HeyboxHelperShim.exe
  （参数为原 helper 路径 + 原参数），shim 再运行复制出来的 helper_real.exe，
  拿到 stdout JSON 后按 ToolboxMaster 配置改写硬件字段，再输出给小黑盒。
"""

from __future__ import annotations

import json
import os
import shutil
import time
import winreg
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

HELPER_NAME = "hardware-windows-helper.exe"
SHIM_EXE = "HeyboxHelperShim.exe"
IFEO_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\hardware-windows-helper.exe"
SHIM_ROOT = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "DMBOX" / "heybox-helper"


def _desktop_dirs(extra_dirs: Optional[Iterable[str]] = None) -> List[Path]:
    dirs: List[Path] = []
    if extra_dirs:
        for d in extra_dirs:
            if d:
                p = Path(d)
                if p.exists():
                    dirs.append(p)
    try:
        from heybox_desktop_patch import find_desktop_dirs
        dirs.extend(find_desktop_dirs())
    except Exception:
        pass
    out: List[Path] = []
    seen = set()
    for d in dirs:
        k = str(d).lower()
        if k not in seen:
            seen.add(k)
            out.append(d)
    return out


def find_helper_packages(extra_dirs: Optional[Iterable[str]] = None) -> List[Path]:
    """返回包含 native/x64/hardware-windows-helper.exe 的扩展包目录（优先当前部署目录，回退到安装目录内置扩展）。"""
    found_cached: List[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        root = Path(appdata) / "HeyboxDesktop" / "desktop" / "extension-artifacts" / "v1" / "packages"
        if root.is_dir():
            active_names: List[str] = []
            try:
                state = Path(appdata) / "HeyboxDesktop" / "desktop" / "extension-deployments" / "v1" / "state.json"
                if state.exists():
                    data = json.loads(state.read_text(encoding="utf-8"))
                    for dep in (data.get("deployments") or {}).values():
                        if not isinstance(dep, dict):
                            continue
                        if dep.get("packageId") != "ai-desktop.hardware-detect":
                            continue
                        for rev in dep.get("revisions") or []:
                            if rev.get("revisionId"):
                                active_names.append(str(rev["revisionId"]).split(":")[-1])
            except Exception:
                pass

            def sort_key(p: Path):
                name = p.name
                active = any(name.startswith(n) for n in active_names)
                return (0 if active else 1, -p.stat().st_mtime)

            found_cached = [p for p in root.iterdir() if p.is_dir() and (p / "native" / "x64" / HELPER_NAME).exists()]
            found_cached.sort(key=sort_key)

    # 回退：扫描小黑盒桌面版安装目录内置的 hardware-detect 扩展（兼容未生成缓存或自定义安装路径）
    found_installed: List[Path] = []
    for base in _desktop_dirs(extra_dirs=extra_dirs):
        candidates = [
            base / "resources" / "extensions" / "internal" / "ai-desktop.hardware-detect",
            base,
        ]
        versions = base / "versions"
        if versions.is_dir():
            try:
                for v in versions.iterdir():
                    if v.is_dir():
                        candidates.append(
                            v / "resources" / "extensions" / "internal" / "ai-desktop.hardware-detect"
                        )
            except Exception:
                pass
        for cand in candidates:
            if (cand / "native" / "x64" / HELPER_NAME).exists():
                found_installed.append(cand)
    found_installed.sort(key=lambda p: -p.stat().st_mtime)

    out: List[Path] = []
    seen = set()
    for p in found_cached + found_installed:
        k = str(p.resolve()).lower()
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def _shim_source() -> Optional[Path]:
    here = Path(__file__).resolve().parent
    cand = here / SHIM_EXE
    return cand if cand.exists() else None


def _stage_native_dir(src_native: Path, dst_native: Path, shim_src: Path) -> Path:
    dst_native.mkdir(parents=True, exist_ok=True)
    for item in src_native.iterdir():
        if item.is_file():
            shutil.copy2(item, dst_native / item.name)
    shutil.copy2(src_native / HELPER_NAME, dst_native / "helper_real.exe")
    shim_dst = dst_native / SHIM_EXE
    shutil.copy2(shim_src, shim_dst)
    return shim_dst


def _cleanup_old_slots(keep_dir: Path) -> None:
    if not SHIM_ROOT.exists():
        return
    try:
        for child in SHIM_ROOT.iterdir():
            if child.is_dir() and child.name.startswith("slot_") and child.resolve() != keep_dir.resolve():
                shutil.rmtree(child, ignore_errors=True)
    except Exception:
        pass


def prepare_shim_files(extra_dirs: Optional[Iterable[str]] = None) -> Tuple[Optional[Path], str]:
    """将 helper_real.exe 与 HeyboxHelperShim.exe 部署到公共目录。

    若小黑盒正在运行导致原目录中的 exe 被占用，自动切到新的 slot 目录，避免复制失败。
    """
    pkgs = find_helper_packages(extra_dirs=extra_dirs)
    if not pkgs:
        return None, "未找到小黑盒硬件扩展（请先打开一次小黑盒桌面版）"
    src = _shim_source()
    if not src:
        return None, f"缺少 {SHIM_EXE}，安装包可能不完整"

    src_native = pkgs[0] / "native" / "x64"
    default_native = SHIM_ROOT / "native" / "x64"
    try:
        shim_exe = _stage_native_dir(src_native, default_native, src)
        _cleanup_old_slots(default_native)
        return shim_exe, ""
    except OSError:
        # 正在运行的 sensors 进程可能占用原 helper_real.exe / HeyboxHelperShim.exe，切到新槽位
        slot_dir = SHIM_ROOT / f"slot_{int(time.time() * 1000)}"
        try:
            shim_exe = _stage_native_dir(src_native, slot_dir / "native" / "x64", src)
            _cleanup_old_slots(slot_dir)
            return shim_exe, ""
        except Exception as e:
            return None, f"准备 shim 文件失败: {e}"
    except Exception as e:
        return None, f"准备 shim 文件失败: {e}"


def build_ifeo_reg_add_cmd(shim_exe: Path) -> str:
    return f'reg add "HKLM\\{IFEO_KEY}" /v "Debugger" /t REG_SZ /d "{shim_exe}" /f >nul 2>&1'


def install_ifEO(extra_dirs: Optional[Iterable[str]] = None) -> str:
    """安装/刷新 IFEO 拦截，返回状态描述。调用者需要管理员权限。"""
    shim_exe, err = prepare_shim_files(extra_dirs=extra_dirs)
    if shim_exe is None:
        return err

    try:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, IFEO_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Debugger", 0, winreg.REG_SZ, str(shim_exe))
        return f"已启用运行时拦截: {shim_exe}"
    except PermissionError:
        return "没有管理员权限，无法写入 IFEO（请以管理员身份运行工具箱）"
    except Exception as e:
        return f"写入 IFEO 失败: {e}"


def remove_ifEO() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, IFEO_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "Debugger")
    except FileNotFoundError:
        pass
    except PermissionError:
        return "没有管理员权限，无法移除 IFEO"
    except Exception:
        pass
    try:
        winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, IFEO_KEY)
    except Exception:
        pass
    try:
        if SHIM_ROOT.exists():
            shutil.rmtree(SHIM_ROOT, ignore_errors=True)
    except Exception:
        pass
    return "已关闭小黑盒运行时拦截"


def ifEO_status() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, IFEO_KEY, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, "Debugger")
            return f"运行中: {val}"
    except Exception:
        return "未启用"
