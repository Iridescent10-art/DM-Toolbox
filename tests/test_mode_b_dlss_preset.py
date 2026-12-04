# -*- coding: utf-8 -*-
"""
Regression tests for Mode B (OptiScaler) DLSS Super Resolution preset handling:
- Companion RTXMFG-Universal.json sync for MFGUnlocker.asi (DLSS 5 coexistence & standalone)
- Adaptive Transformer fallback when dlss_preset == "Default" in DLSS 5 coexistence
- Reverse sync preserving DLSS preset without resetting to "Default" or polluting Mode A
- Standalone Mode B UseGenericAppIdWithDlss=true & [DLSSD] isolation
- DLSS 5 coexistence lifecycle (inject Mode B -> inject DLSS 5 -> restore DLSS 5 -> rollback Mode B)
"""

import configparser
import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
APP2_DIR = ROOT_DIR / "apps" / "app2_mfg"
for _p in (ROOT_DIR, APP2_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from apps.app6_dlss5.engine.injector import DLSS5Injector
from core.coexistence import restore_mfg_after_dlss5_removal
from core.ini_sync import IniConfigManager
from core.models import BackendType, GameInfo, QualificationStatus
from core.optiscaler_config import DEFAULT_OPTISCALER_PRESET, save_optiscaler_preset
from core.patcher import PatchEngine
from core.rollback import RollbackEngine
from core.updater import ComponentUpdater


def _make_game(base: Path, *, with_dlss5: bool = False) -> tuple[Path, GameInfo]:
    gd = base / "Binaries" / "Win64"
    gd.mkdir(parents=True, exist_ok=True)
    exe = gd / "ShippingGame.exe"
    exe.write_bytes(b"MZ" + b"\x00" * 4096)
    (gd / "sl.interposer.dll").write_bytes(b"mock_sl_interposer" + b"\x00" * 256)
    (gd / "nvngx_dlssg.dll").write_bytes(b"mock_nvngx_dlssg" + b"\x00" * 256)
    (gd / "nvngx_dlss.dll").write_bytes(b"mock_nvngx_dlss" + b"\x00" * 256)
    if with_dlss5:
        (gd / "nvngx_dlssnr.dll").write_bytes(b"mock_dlssnr")
        (gd / "renodx-dlss.addon64").write_bytes(b"mock_renodx_dlss")
        (gd / "dxgi.dll").write_bytes(b"ReShade" + b"\x00" * 1024)
    info = GameInfo(
        name="ShippingGame",
        source="Custom",
        install_dir=str(gd),
        target_dir=str(gd),
        exe_path=str(exe),
        exe_name="ShippingGame.exe",
        qualification=QualificationStatus.QUALIFIED,
    )
    return gd, info


def _prepare_opti_dir(gd: Path) -> None:
    plugins_dir = gd / "OptiScaler" / "plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    (plugins_dir / "MFGUnlocker.asi").write_bytes(b"MFGUnlocker 1.7.2")
    (gd / "OptiScaler.ini").write_text(
        "[FrameGen]\nEnabled=auto\n[DLSS]\nRenderPresetOverride=auto\n[Inputs]\nEnableDlssInputs=auto\n",
        encoding="utf-8",
    )


def _read_ini(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.read(path, encoding="utf-8")
    return cp


@pytest.mark.parametrize(
    "preset_letter,expected_code",
    [("M", 13), ("L", 12), ("K", 11), ("J", 10)],
)
def test_mode_b_dlss5_coexistence_writes_companion_json(tmp_path: Path, preset_letter: str, expected_code: int):
    gd, _ = _make_game(tmp_path, with_dlss5=True)
    _prepare_opti_dir(gd)

    preset = dict(DEFAULT_OPTISCALER_PRESET)
    preset["dlss_preset"] = preset_letter
    preset["interpolation_count"] = 2

    assert IniConfigManager.sync_mode_b_forward(gd, preset, exe_name="ShippingGame.exe") is True

    # OptiScaler.ini keeps DLSS 5 coexistence settings
    cp = _read_ini(gd / "OptiScaler.ini")
    assert cp.get("Inputs", "EnableDlssInputs", fallback="").lower() == "false"
    assert cp.get("DLSS", "RenderPresetOverride", fallback="").lower() == "false"
    assert cp.get("DLSS", "Enabled", fallback="").lower() == "true"

    # Companion RTXMFG-Universal.json carries mandatory MFGUnlocker schema + dlssSrPreset
    u_json = json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert u_json["followGame"] is True
    assert u_json["mode"] == "follow"
    assert u_json["multiplier"] == 3
    assert u_json["dlssgPreset"] == 0
    assert u_json["dlssgDefaults"] == 1
    assert u_json["dlssSrPreset"] == expected_code
    assert u_json["optiScalerUi"] == "optiscaler"

    # Reverse sync recovers the exact Transformer preset instead of resetting to "Default"
    rev = IniConfigManager.read_mode_c_reverse(gd)
    assert rev is not None
    assert rev["dlss_preset"] == preset_letter


@pytest.mark.parametrize(
    "gpu_name,expected_code,expected_letter",
    [
        ("NVIDIA GeForce RTX 4090", 13, "M"),
        ("NVIDIA GeForce RTX 3080", 11, "K"),
    ],
)
def test_mode_b_dlss5_coexistence_default_uses_adaptive_transformer(
    tmp_path: Path, monkeypatch, gpu_name: str, expected_code: int, expected_letter: str
):
    import core.utils as core_utils
    import apps.app2_mfg.core.utils as pkg_utils

    monkeypatch.setattr(core_utils, "get_system_gpu_name", lambda: gpu_name, raising=False)
    monkeypatch.setattr(pkg_utils, "get_system_gpu_name", lambda: gpu_name, raising=False)

    gd, _ = _make_game(tmp_path, with_dlss5=True)
    _prepare_opti_dir(gd)

    preset = dict(DEFAULT_OPTISCALER_PRESET)
    preset["dlss_preset"] = "Default"
    assert IniConfigManager.sync_mode_b_forward(gd, preset, exe_name="ShippingGame.exe") is True

    u_json = json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert u_json["dlssSrPreset"] == expected_code

    rev = IniConfigManager.read_mode_c_reverse(gd)
    assert rev is not None
    assert rev["dlss_preset"] == expected_letter


def test_mode_b_update_changes_companion_and_reverse_sync_isolates_mode_a(tmp_path: Path):
    gd, _ = _make_game(tmp_path, with_dlss5=True)
    _prepare_opti_dir(gd)

    preset = dict(DEFAULT_OPTISCALER_PRESET)
    preset["dlss_preset"] = "M"
    IniConfigManager.sync_mode_b_forward(gd, preset)
    assert json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["dlssSrPreset"] == 13

    # Update setting to K and re-sync
    preset["dlss_preset"] = "K"
    IniConfigManager.sync_mode_b_forward(gd, preset)
    assert json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["dlssSrPreset"] == 11
    assert IniConfigManager.read_mode_c_reverse(gd)["dlss_preset"] == "K"

    # If user picked CNN preset D in coexistence, companion sets 0 and reverse sync does not overwrite with "Default"
    preset["dlss_preset"] = "D"
    IniConfigManager.sync_mode_b_forward(gd, preset)
    assert json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["dlssSrPreset"] == 0
    assert "dlss_preset" not in IniConfigManager.read_mode_c_reverse(gd)

    # Mode A reverse sync must ignore Mode B's companion RTXMFG-Universal.json
    assert IniConfigManager.read_mode_a_reverse(gd) is None
    (gd / ".mfg_patch_manifest.json").write_text(
        json.dumps({"active_backend": "optiscaler"}), encoding="utf-8"
    )
    assert IniConfigManager.read_mode_a_reverse(gd) is None


def test_mode_b_standalone_generic_appid_and_dlssd_isolation(tmp_path: Path):
    gd, _ = _make_game(tmp_path, with_dlss5=False)
    _prepare_opti_dir(gd)

    # Non-default preset K
    preset = dict(DEFAULT_OPTISCALER_PRESET)
    preset["dlss_preset"] = "K"
    assert IniConfigManager.sync_mode_b_forward(gd, preset, exe_name="ShippingGame.exe") is True

    cp = _read_ini(gd / "OptiScaler.ini")
    assert cp.get("Inputs", "EnableDlssInputs", fallback="").lower() == "true"
    assert cp.get("DLSS", "RenderPresetOverride", fallback="").lower() == "true"
    assert cp.get("DLSS", "UseGenericAppIdWithDlss", fallback="").lower() == "true"
    assert cp.get("DLSS", "RenderPresetForAll", fallback="") == "11"
    assert cp.get("DLSSD", "RenderPresetOverride", fallback="").lower() == "false"
    assert cp.get("DLSSD", "RenderPresetForAll", fallback="") == "0"
    assert json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["dlssSrPreset"] == 11

    # Default preset disables override
    preset["dlss_preset"] = "Default"
    assert IniConfigManager.sync_mode_b_forward(gd, preset, exe_name="ShippingGame.exe") is True
    cp_def = _read_ini(gd / "OptiScaler.ini")
    assert cp_def.get("DLSS", "RenderPresetOverride", fallback="").lower() == "false"
    assert cp_def.get("DLSS", "UseGenericAppIdWithDlss", fallback="").lower() == "false"
    assert cp_def.get("DLSS", "RenderPresetForAll", fallback="") == "0"
    assert json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["dlssSrPreset"] == 0
    assert IniConfigManager.read_mode_c_reverse(gd)["dlss_preset"] == "Default"


def test_mode_b_lifecycle_with_dlss5_restore_and_rollback(tmp_path: Path, monkeypatch):
    cfg_dir = tmp_path / "_cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "core.optiscaler_config.get_preset_config_file",
        lambda fn="optiscaler_preset.json": cfg_dir / fn,
        raising=False,
    )
    monkeypatch.setattr(
        "apps.app2_mfg.core.optiscaler_config.get_preset_config_file",
        lambda fn="optiscaler_preset.json": cfg_dir / fn,
        raising=False,
    )
    preset = dict(DEFAULT_OPTISCALER_PRESET)
    preset["dlss_preset"] = "K"
    preset["user_customized_dlss_preset"] = True
    save_optiscaler_preset(preset)

    gd, info = _make_game(tmp_path, with_dlss5=False)
    patcher = PatchEngine(ComponentUpdater())
    ok, msg = patcher.patch_game(info, requested_backend=BackendType.OPTISCALER_FSR)
    assert ok, msg
    assert (gd / "RTXMFG-Universal.json").exists()
    manifest = json.loads((gd / ".mfg_patch_manifest.json").read_text(encoding="utf-8"))
    assert "RTXMFG-Universal.json" in manifest["created_files"]

    # Inject DLSS 5 after Mode B: must classify as Mode B, not Mode A
    ok_d5, msg_d5 = DLSS5Injector.inject(str(gd), arch_choice="rtx20_30_40")
    assert ok_d5, msg_d5
    coex_marker = json.loads((gd / ".mfg_coex_backup.json").read_text(encoding="utf-8"))
    assert coex_marker["backend"] == "B"
    assert json.loads((gd / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["dlssSrPreset"] == 11

    # Uninstall DLSS 5 via restore_mfg_from_dlss5 / DLSS5Injector.restore: must route to Mode B restore
    ok_res, msg_res = DLSS5Injector.restore(str(gd))
    assert ok_res, msg_res
    cp_after = _read_ini(gd / "OptiScaler.ini")
    assert cp_after.get("Inputs", "EnableDlssInputs", fallback="").lower() == "true"
    assert cp_after.get("DLSS", "RenderPresetOverride", fallback="").lower() == "true"
    assert cp_after.get("DLSS", "RenderPresetForAll", fallback="") == "11"

    # Re-test restore_mfg_after_dlss5_removal directly when .mfg_coex_backup.json is missing
    (gd / "dxgi.dll").write_bytes(b"ReShade" + b"\x00" * 1024)
    (gd / "version.dll").write_bytes(b"OptiScaler" + b"\x00" * 1024)
    ok_r2, _ = restore_mfg_after_dlss5_removal(gd, info.exe_path)
    assert ok_r2
    assert (gd / "OptiScaler.ini").exists()

    # Rollback Mode B removes companion RTXMFG-Universal.json cleanly
    ok_rb, msg_rb = RollbackEngine().rollback(str(gd), info.exe_name)
    assert ok_rb, msg_rb
    assert not (gd / "RTXMFG-Universal.json").exists()
    assert not (gd / "OptiScaler.ini").exists()
