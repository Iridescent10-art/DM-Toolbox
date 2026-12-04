# -*- coding: utf-8 -*-
"""Launcher behavior settings: Windows auto-start & close-to-tray persistence."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

import common.config_manager as _config_manager

AUTOSTART_TASK_NAME = "DM-Toolbox-AutoStart"
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_REG_VALUE = "DM-Toolbox"

DEFAULT_LAUNCHER_SETTINGS: Dict[str, Any] = {
    "auto_start": False,
    "minimize_to_tray_on_close": False,
}


def get_launcher_settings_file() -> Path:
    """Resolve launcher_settings.json dynamically via config_manager.CONFIG_ROOT."""
    return Path(_config_manager.CONFIG_ROOT) / "launcher_settings.json"


def get_launcher_settings() -> Dict[str, Any]:
    """Load launcher behavior preferences; both toggles default to False."""
    cfg = dict(DEFAULT_LAUNCHER_SETTINGS)
    settings_file = get_launcher_settings_file()
    if settings_file.exists():
        try:
            with open(settings_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg["auto_start"] = bool(data.get("auto_start", False))
                cfg["minimize_to_tray_on_close"] = bool(
                    data.get("minimize_to_tray_on_close", False)
                )
        except Exception:
            pass
    return cfg


def save_launcher_settings(cfg: Dict[str, Any]) -> bool:
    """Persist launcher behavior preferences to launcher_settings.json."""
    merged = dict(DEFAULT_LAUNCHER_SETTINGS)
    if isinstance(cfg, dict):
        merged["auto_start"] = bool(cfg.get("auto_start", False))
        merged["minimize_to_tray_on_close"] = bool(
            cfg.get("minimize_to_tray_on_close", False)
        )
    settings_file = get_launcher_settings_file()
    try:
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        with open(settings_file, "w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False


def set_minimize_to_tray_on_close(enabled: bool) -> bool:
    """Persist the minimize-to-tray-on-close setting."""
    cfg = get_launcher_settings()
    cfg["minimize_to_tray_on_close"] = bool(enabled)
    return save_launcher_settings(cfg)


def resolve_autostart_command(
    root_dir: Optional[Path] = None, prefer_exe: bool = True
) -> Tuple[str, str, str]:
    """Return (command, arguments, working_dir) for launching DM-Toolbox."""
    root = (
        Path(root_dir).resolve()
        if root_dir is not None
        else Path(__file__).resolve().parent.parent
    )
    exe_path = root / "DMBOX.exe"
    if prefer_exe and exe_path.exists():
        return str(exe_path), "", str(root)

    runtime_pyw = root / "runtime" / "pythonw.exe"
    if runtime_pyw.exists():
        py_exe = runtime_pyw
    else:
        sibling_pyw = Path(sys.executable).with_name("pythonw.exe")
        py_exe = sibling_pyw if sibling_pyw.exists() else Path(sys.executable)

    main_script = root / "launcher" / "main.py"
    return str(py_exe), f'-B "{main_script}"', str(root)


def build_task_scheduler_xml(
    command: str, arguments: str, working_dir: str, user_id: str
) -> str:
    """Build Windows Task Scheduler XML v1.2 for silent elevated logon startup."""
    esc_cmd = escape(str(command or ""))
    esc_args = escape(str(arguments or ""))
    esc_dir = escape(str(working_dir or ""))
    esc_user = escape(str(user_id or "").strip())

    user_line = f"      <UserId>{esc_user}</UserId>\n" if esc_user else ""
    principal_user_line = f"      <UserId>{esc_user}</UserId>\n" if esc_user else ""
    args_line = f"      <Arguments>{esc_args}</Arguments>\n" if esc_args else ""

    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <Triggers>\n"
        "    <LogonTrigger>\n"
        "      <Enabled>true</Enabled>\n"
        f"{user_line}"
        "    </LogonTrigger>\n"
        "  </Triggers>\n"
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        f"{principal_user_line}"
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>HighestAvailable</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <AllowHardTerminate>true</AllowHardTerminate>\n"
        "    <StartWhenAvailable>false</StartWhenAvailable>\n"
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>\n"
        "    <IdleSettings>\n"
        "      <StopOnIdleEnd>false</StopOnIdleEnd>\n"
        "      <RestartOnIdle>false</RestartOnIdle>\n"
        "    </IdleSettings>\n"
        "    <AllowStartOnDemand>true</AllowStartOnDemand>\n"
        "    <Enabled>true</Enabled>\n"
        "    <Hidden>false</Hidden>\n"
        "    <RunOnlyIfIdle>false</RunOnlyIfIdle>\n"
        "    <WakeToRun>false</WakeToRun>\n"
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n"
        "    <Priority>7</Priority>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{esc_cmd}</Command>\n"
        f"{args_line}"
        f"      <WorkingDirectory>{esc_dir}</WorkingDirectory>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def _current_windows_user_id() -> str:
    username = (os.environ.get("USERNAME") or "").strip()
    domain = (os.environ.get("USERDOMAIN") or "").strip()
    if domain and username:
        return f"{domain}\\{username}"
    return username


def _schtasks_run(args: List[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["schtasks.exe", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _query_scheduled_task() -> bool:
    if sys.platform != "win32":
        return False
    try:
        res = _schtasks_run(["/Query", "/TN", AUTOSTART_TASK_NAME])
        return res.returncode == 0
    except Exception:
        return False


def _delete_scheduled_task() -> bool:
    if sys.platform != "win32":
        return True
    try:
        res = _schtasks_run(["/Delete", "/TN", AUTOSTART_TASK_NAME, "/F"])
        return res.returncode == 0
    except Exception:
        return False


def _create_scheduled_task(root_dir: Optional[Path] = None) -> Tuple[bool, str]:
    if sys.platform != "win32":
        return False, "仅支持 Windows 系统"
    cmd, arguments, working_dir = resolve_autostart_command(
        root_dir=root_dir, prefer_exe=True
    )
    xml_content = build_task_scheduler_xml(
        command=cmd,
        arguments=arguments,
        working_dir=working_dir,
        user_id=_current_windows_user_id(),
    )
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="dmbox_autostart_", suffix=".xml")
        os.close(fd)
        tmp_path = Path(tmp_name)
        tmp_path.write_text(xml_content, encoding="utf-16")
        res = _schtasks_run(
            ["/Create", "/TN", AUTOSTART_TASK_NAME, "/XML", str(tmp_path), "/F"]
        )
        if res.returncode == 0:
            return True, ""
        err = (res.stderr or res.stdout or "").strip() or f"schtasks 返回码 {res.returncode}"
        return False, err
    except Exception as exc:
        return False, str(exc)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


def _query_registry_run() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_REG_VALUE)
            return bool(str(val or "").strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def _set_registry_run(
    enabled: bool, root_dir: Optional[Path] = None
) -> Tuple[bool, str]:
    if sys.platform != "win32":
        return (True, "") if not enabled else (False, "仅支持 Windows 系统")
    try:
        import winreg

        if enabled:
            # Always register pythonw.exe (never requireAdministrator DMBOX.exe, which Windows skips in Run)
            cmd, arguments, _ = resolve_autostart_command(
                root_dir=root_dir, prefer_exe=False
            )
            value = f'"{cmd}" {arguments}'.strip()
            with winreg.CreateKey(
                winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH
            ) as key:
                winreg.SetValueEx(
                    key, AUTOSTART_REG_VALUE, 0, winreg.REG_SZ, value
                )
            return True, ""
        else:
            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    AUTOSTART_REG_PATH,
                    0,
                    winreg.KEY_SET_VALUE,
                ) as key:
                    winreg.DeleteValue(key, AUTOSTART_REG_VALUE)
            except FileNotFoundError:
                pass
            return True, ""
    except Exception as exc:
        return False, str(exc)


def is_system_autostart_registered() -> bool:
    """Return True if either the Task Scheduler job or HKCU Run entry is present."""
    return _query_scheduled_task() or _query_registry_run()


def set_auto_start(
    enabled: bool, root_dir: Optional[Path] = None
) -> Tuple[bool, str]:
    """Enable or disable Windows logon auto-start and persist the setting."""
    cfg = get_launcher_settings()
    if enabled:
        ok_task, task_err = _create_scheduled_task(root_dir=root_dir)
        if ok_task:
            _set_registry_run(False)
            cfg["auto_start"] = True
            save_launcher_settings(cfg)
            return True, "已开启开机自动启动（系统计划任务）"

        ok_reg, reg_err = _set_registry_run(True, root_dir=root_dir)
        if ok_reg:
            cfg["auto_start"] = True
            save_launcher_settings(cfg)
            return True, "已开启开机自动启动（当前用户登录项）"

        err_msg = reg_err or task_err or "无法注册开机自启"
        return False, err_msg

    _delete_scheduled_task()
    _set_registry_run(False)
    cfg["auto_start"] = False
    save_launcher_settings(cfg)
    return True, "已关闭开机自动启动"
