# -*- coding: utf-8 -*-
"""
Windows DirectX UserGpuPreferences 注册表读写、无损键值保留、情景快照与 JSON 备份恢复。

支持：
1. 传统 Win32 可执行文件路径（如 C:\\...\\chrome.exe）
2. 微软商店 UWP / MSIX 应用 AUMID（如 OpenAI.Codex_2p2nqsd0c76g0!App）
3. 无损保留同一路径下的其他系统键值（如 AutoHDREnable=2097;、AppStatus=0;、SwapEffectUpgradeEnable=1;）
4. 自动基准快照（Baseline）与情景预设（AI/游戏满血模式 <-> 恢复原始快照）
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

if sys.platform == "win32":
    import winreg
else:  # pragma: no cover
    winreg = None  # type: ignore

REG_PATH = r"Software\Microsoft\DirectX\UserGpuPreferences"
GLOBAL_KEY = "DirectXUserGlobalSettings"

PREF_UNSET: Optional[int] = None
PREF_SYSTEM = 0
PREF_IGPU = 1      # 节能 / 核显 (Minimum Power)
PREF_DGPU = 2      # 高性能 / 独显 (High Performance)

PREF_LABELS: Dict[Optional[int], str] = {
    None: "未设置 (系统默认)",
    0: "系统决定",
    1: "核显 / 节能",
    2: "独显 / 高性能",
}


def get_storage_dir() -> Path:
    """统一存储目录：优先与 DM-Toolbox 配置中心 (%APPDATA%/ToolboxMaster/config/app8_gpupref) 对齐。"""
    base: Optional[Path] = None
    try:
        from common.config_manager import get_app_config_dir
        base = Path(get_app_config_dir("app8_gpupref"))
    except Exception:
        appdata = os.environ.get("APPDATA")
        if appdata:
            base = Path(appdata) / "ToolboxMaster" / "config" / "app8_gpupref"
        else:
            base = Path.home() / ".toolbox_master" / "app8_gpupref"
    base.mkdir(parents=True, exist_ok=True)

    # 无缝迁移早期独立版存放在 %APPDATA%/ToolboxMaster/app8_gpupref 下的基准快照
    appdata = os.environ.get("APPDATA")
    if appdata:
        legacy = Path(appdata) / "ToolboxMaster" / "app8_gpupref"
        if legacy.is_dir() and legacy.resolve() != base.resolve():
            for fname in ("baseline_snapshot.json", "scene_state.json"):
                src = legacy / fname
                dst = base / fname
                if src.is_file() and not dst.exists():
                    try:
                        dst.write_bytes(src.read_bytes())
                    except Exception:
                        pass
    return base


def is_uwp_key(identifier: str) -> bool:
    """判断注册表键名是否为 UWP/MSIX AUMID（含 '!' 且不含路径分隔符）。"""
    s = (identifier or "").strip()
    return ("!" in s) and ("\\" not in s) and ("/" not in s) and (":" not in s)


def normalize_identifier(identifier: str) -> str:
    """规范化规则键名：Win32 路径统一为反斜杠标准路径；UWP AUMID 原样保留。"""
    s = (identifier or "").strip().strip('"')
    if not s:
        return ""
    if is_uwp_key(s):
        return s
    return os.path.normpath(s).replace("/", "\\")


def parse_gpu_pref(raw_value: str) -> Optional[int]:
    """从分号分隔的 DirectX 值串中解析 GpuPreference 整数值。"""
    if not raw_value:
        return None
    for part in raw_value.split(";"):
        part = part.strip()
        if part.startswith("GpuPreference="):
            val = part.split("=", 1)[1].strip()
            if val.isdigit():
                return int(val)
    return None


def parse_extra_tokens(raw_value: str) -> List[str]:
    """返回除 GpuPreference= 之外保留的其他键值片段（如 AutoHDREnable=2097）。"""
    if not raw_value:
        return []
    return [
        p.strip()
        for p in raw_value.split(";")
        if p.strip() and not p.strip().startswith("GpuPreference=")
    ]


def update_gpu_pref_string(raw_value: str, new_pref: Optional[int]) -> str:
    """无损更新或移除 GpuPreference，保留 AutoHDREnable 等其他字段。"""
    kept = parse_extra_tokens(raw_value)
    if new_pref is not None:
        kept.insert(0, f"GpuPreference={int(new_pref)}")
    if not kept:
        return ""
    return ";".join(kept) + ";"


def read_all_gpu_prefs(reg_path: str = REG_PATH) -> Dict[str, str]:
    """读取 HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences 中除全局项外的所有规则。"""
    result: Dict[str, str] = {}
    if winreg is None:
        return result
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as key:
            idx = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(key, idx)
                    if name != GLOBAL_KEY and isinstance(val, str):
                        result[name] = val
                    idx += 1
                except OSError:
                    break
    except FileNotFoundError:
        pass
    return result


def find_existing_reg_name(all_prefs: Dict[str, str], identifier: str) -> str:
    """大小写/斜杠不敏感查找注册表中是否已有该程序条目，避免产生重复键。"""
    target_norm = normalize_identifier(identifier)
    target_low = target_norm.lower()
    for existing in all_prefs:
        if normalize_identifier(existing).lower() == target_low:
            return existing
    return target_norm


def lookup_pref(all_prefs: Dict[str, str], identifier: str) -> Optional[int]:
    """查询某程序（路径或 UWP AUMID）当前配置的 GpuPreference。"""
    if not identifier:
        return None
    reg_name = find_existing_reg_name(all_prefs, identifier)
    raw = all_prefs.get(reg_name)
    return parse_gpu_pref(raw) if raw else None


def lookup_raw(all_prefs: Dict[str, str], identifier: str) -> str:
    if not identifier:
        return ""
    reg_name = find_existing_reg_name(all_prefs, identifier)
    return all_prefs.get(reg_name, "")


def set_gpu_preference(
    identifier: str,
    pref: Optional[int],
    *,
    reg_path: str = REG_PATH,
) -> str:
    """设置单个程序（.exe 路径或 UWP AUMID）的显卡偏好，返回最终写入的值串（空串表示已删除）。"""
    if winreg is None:
        raise RuntimeError("Windows registry is only available on Windows")
    norm = normalize_identifier(identifier)
    if not norm:
        raise ValueError("空的程序路径或 AUMID")

    all_prefs = read_all_gpu_prefs(reg_path)
    reg_name = find_existing_reg_name(all_prefs, norm)
    existing_raw = all_prefs.get(reg_name, "")
    new_raw = update_gpu_pref_string(existing_raw, pref)

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ
    ) as key:
        if not new_raw:
            try:
                winreg.DeleteValue(key, reg_name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, reg_name, 0, winreg.REG_SZ, new_raw)
    return new_raw


def batch_set_gpu_preferences(
    identifiers: Iterable[str],
    pref: Optional[int],
    *,
    reg_path: str = REG_PATH,
) -> int:
    """批量写入多个程序的显卡偏好，返回成功更新数量。"""
    count = 0
    seen: set[str] = set()
    for ident in identifiers:
        norm = normalize_identifier(ident)
        if not norm or norm.lower() in seen:
            continue
        seen.add(norm.lower())
        set_gpu_preference(norm, pref, reg_path=reg_path)
        count += 1
    return count


def replace_all_gpu_prefs(
    target_prefs: Dict[str, str],
    *,
    reg_path: str = REG_PATH,
    delete_missing: bool = False,
) -> Tuple[int, int]:
    """
    将字典中的规则写回注册表（用于备份恢复 / 快照回滚）。
    - delete_missing=True 时，会清除当前注册表中多余的 GpuPreference（但仍保留 AutoHDREnable 等非 GPU 键值）。
    返回 (written_count, cleared_count)。
    """
    if winreg is None:
        raise RuntimeError("Windows registry is only available on Windows")

    current = read_all_gpu_prefs(reg_path)
    target_low_map = {normalize_identifier(k).lower(): (k, v) for k, v in target_prefs.items() if k != GLOBAL_KEY}

    written = 0
    cleared = 0
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ
    ) as key:
        if delete_missing:
            for existing_name, existing_raw in current.items():
                if normalize_identifier(existing_name).lower() not in target_low_map:
                    cleaned = update_gpu_pref_string(existing_raw, None)
                    if not cleaned:
                        try:
                            winreg.DeleteValue(key, existing_name)
                        except FileNotFoundError:
                            pass
                    else:
                        winreg.SetValueEx(key, existing_name, 0, winreg.REG_SZ, cleaned)
                    cleared += 1

        for name, val in target_prefs.items():
            if name == GLOBAL_KEY or not isinstance(val, str):
                continue
            reg_name = find_existing_reg_name(current, name)
            winreg.SetValueEx(key, reg_name, 0, winreg.REG_SZ, val)
            written += 1

    return written, cleared


# =========================================================================
# 基准快照与情景模式管理 (Baseline Snapshot & Scene Presets)
# =========================================================================

@dataclass
class SnapshotMeta:
    exists: bool
    created_at: str = ""
    rule_count: int = 0
    path: str = ""


def _baseline_path(storage_dir: Optional[Path] = None) -> Path:
    return (storage_dir or get_storage_dir()) / "baseline_snapshot.json"


def _scene_state_path(storage_dir: Optional[Path] = None) -> Path:
    return (storage_dir or get_storage_dir()) / "scene_state.json"


def get_baseline_meta(storage_dir: Optional[Path] = None) -> SnapshotMeta:
    p = _baseline_path(storage_dir)
    if not p.exists():
        return SnapshotMeta(exists=False, path=str(p))
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        rules = data.get("rules", {}) if isinstance(data, dict) else {}
        return SnapshotMeta(
            exists=True,
            created_at=str(data.get("created_at", "")),
            rule_count=len(rules) if isinstance(rules, dict) else 0,
            path=str(p),
        )
    except Exception:
        return SnapshotMeta(exists=False, path=str(p))


def ensure_baseline_snapshot(
    *,
    force: bool = False,
    reg_path: str = REG_PATH,
    storage_dir: Optional[Path] = None,
) -> SnapshotMeta:
    """若尚无初始基准快照（或 force=True），立即备份当前注册表为初始基准。"""
    p = _baseline_path(storage_dir)
    if p.exists() and not force:
        return get_baseline_meta(storage_dir)
    rules = read_all_gpu_prefs(reg_path)
    payload = {
        "schema": "dm-gpupref-snapshot-v1",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "rules": rules,
    }
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return SnapshotMeta(
        exists=True,
        created_at=payload["created_at"],
        rule_count=len(rules),
        path=str(p),
    )


def restore_baseline_snapshot(
    *,
    reg_path: str = REG_PATH,
    storage_dir: Optional[Path] = None,
) -> Tuple[int, int]:
    """将注册表恢复到初始基准快照状态（无损保留非 GPU 键值）。"""
    p = _baseline_path(storage_dir)
    if not p.exists():
        raise FileNotFoundError("尚未创建初始基准快照")
    data = json.loads(p.read_text(encoding="utf-8"))
    rules = data.get("rules", data) if isinstance(data, dict) else {}
    if not isinstance(rules, dict):
        raise ValueError("基准快照格式损坏")
    res = replace_all_gpu_prefs(rules, reg_path=reg_path, delete_missing=True)
    save_scene_state("baseline", storage_dir=storage_dir)
    return res


def load_scene_state(storage_dir: Optional[Path] = None) -> Dict[str, Any]:
    p = _scene_state_path(storage_dir)
    if not p.exists():
        return {"active_scene": "custom", "updated_at": ""}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"active_scene": "custom", "updated_at": ""}


def save_scene_state(
    scene_name: str,
    *,
    extra: Optional[Dict[str, Any]] = None,
    storage_dir: Optional[Path] = None,
) -> None:
    p = _scene_state_path(storage_dir)
    payload: Dict[str, Any] = {
        "active_scene": scene_name,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if extra:
        payload.update(extra)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def export_prefs_to_json(out_path: str | Path, *, reg_path: str = REG_PATH) -> int:
    rules = read_all_gpu_prefs(reg_path)
    payload = {
        "schema": "dm-gpupref-backup-v1",
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "rules": rules,
    }
    Path(out_path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(rules)


def import_prefs_from_json(
    src_path: str | Path,
    *,
    reg_path: str = REG_PATH,
    delete_missing: bool = False,
) -> Tuple[int, int]:
    """兼容新版 {schema, rules} 与旧版扁平 {path: raw_value} 备份格式。"""
    raw_data = json.loads(Path(src_path).read_text(encoding="utf-8"))
    if not isinstance(raw_data, dict):
        raise ValueError("JSON 备份根节点必须是对象")
    if "rules" in raw_data and isinstance(raw_data["rules"], dict):
        rules = raw_data["rules"]
    else:
        rules = {k: v for k, v in raw_data.items() if isinstance(v, str)}
    return replace_all_gpu_prefs(rules, reg_path=reg_path, delete_missing=delete_missing)
