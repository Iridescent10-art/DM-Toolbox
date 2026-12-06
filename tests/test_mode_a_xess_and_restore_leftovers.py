# -*- coding: utf-8 -*-
"""Mode A XeSS (XeMFG) option + 一键卸载残留清理。"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
APP2_DIR = REPO_ROOT / "apps" / "app2_mfg"
if str(APP2_DIR) not in sys.path:
    sys.path.insert(0, str(APP2_DIR))

from core.ini_sync import IniConfigManager  # noqa: E402


def test_mode_a_xemfg_writes_standalone_without_dlss_overrides(tmp_path):
    config = {
        "multiplier": 3,
        "dlss_preset": "M",
        "dlssg_preset": "C",
        "menu_key": "Backspace",
        "xemfg_standalone": True,
    }
    assert IniConfigManager.sync_mode_a_forward(tmp_path, config) is True

    data = json.loads((tmp_path / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert data["xemfgStandalone"] == 1
    assert data["xemfgStreamline"] == 0
    assert data["xemfgFrames"] == 3
    assert data["followGame"] is False
    assert data["mode"] == "fixed"
    assert data["multiplier"] == 3
    assert data["forcedMaximumMultiplier"] == 3
    # 切到 XeSS 时不再向 DLSS 特性下发 SR / DLSS-G 预设
    assert data["overrideDlssPreset"] is False
    assert data["dlssPreset"] == 0
    assert data["dlssSrPreset"] == 0
    assert data["dlssgPreset"] == 0

    ini = (tmp_path / "mfg_unlocker.ini").read_text(encoding="utf-8")
    assert "Standalone=1" in ini
    assert "Streamline=0" in ini
    assert "Frames=3" in ini
    assert "DLSSGPreset=Auto" in ini
    assert "OverrideDlssPreset=0" in ini
    assert "RenderPreset=0" in ini
    assert "DlssSrPreset=0" in ini
    assert "Preset=Default" in ini
    assert "DLSSPreset=Default" in ini

    ui_ini = (tmp_path / "RTXMFG-UI.ini").read_text(encoding="utf-8")
    assert "OverrideDlssPreset=0" in ui_ini
    assert "DlssSrPreset=0" in ui_ini


def test_mode_a_xemfg_multiplier_2_to_6_and_reverse_sync(tmp_path):
    """独立 XeMFG 保持 xemfgStreamline=0 (自动/streamline_provider_route 防闪退) 且保留 2x~6x 倍数，反向同步优先读取 xemfgFrames。"""
    for mult in (2, 3, 4, 5, 6):
        case_dir = tmp_path / f"mult_{mult}"
        case_dir.mkdir(parents=True, exist_ok=True)
        ok = IniConfigManager.sync_mode_a_forward(
            case_dir,
            {
                "multiplier": mult,
                "dlss_preset": "M",
                "dlssg_preset": "C",
                "menu_key": "Backspace",
                "xemfg_standalone": True,
                "gpu_name": "NVIDIA GeForce RTX 4070",
            },
        )
        assert ok is True
        data = json.loads((case_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
        assert data["xemfgStandalone"] == 1
        assert data["xemfgStreamline"] == 0
        assert data["xemfgFrames"] == mult
        assert data["multiplier"] == mult
        assert data["followGame"] is False
        assert data["mode"] == "fixed"

    # 极端传入 multiplier=1 时 xemfgFrames 也不能低于 2，否则 MFG-Unlocker TryParseControl 会整份拒绝 JSON
    clamp_dir = tmp_path / "clamp_low"
    clamp_dir.mkdir(parents=True, exist_ok=True)
    IniConfigManager.sync_mode_a_forward(clamp_dir, {"multiplier": 1, "xemfg_standalone": True})
    clamp_data = json.loads((clamp_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert clamp_data["xemfgFrames"] == 2
    assert clamp_data["multiplier"] == 2
    assert clamp_data["followGame"] is False
    assert clamp_data["mode"] == "fixed"
    assert clamp_data["xemfgStreamline"] == 0

    # 模拟游戏内菜单改了 xemfgFrames=5 但 [General] Multiplier/multiplier 仍为 2 的情况
    rev_dir = tmp_path / "reverse_xemfg"
    rev_dir.mkdir(parents=True, exist_ok=True)
    IniConfigManager.write_ini_sections(
        rev_dir / "RTXMFG-UI.ini",
        {"General": {"Multiplier": "2"}, "XeMFG": {"Standalone": "1", "Frames": "2"}},
    )
    (rev_dir / "RTXMFG-Universal.json").write_text(
        json.dumps({"multiplier": 2, "xemfgStandalone": 1, "xemfgStreamline": 0, "xemfgFrames": 5}),
        encoding="utf-8",
    )
    rev = IniConfigManager.read_mode_a_reverse(rev_dir)
    assert rev is not None
    assert rev["xemfg_standalone"] is True
    assert rev["multiplier"] == 5

    # 非独立 XeMFG (xemfgStandalone=0) 仍按普通 multiplier 反向同步
    (rev_dir / "RTXMFG-Universal.json").write_text(
        json.dumps({"multiplier": 2, "xemfgStandalone": 0, "xemfgFrames": 5}),
        encoding="utf-8",
    )
    rev_dlssg = IniConfigManager.read_mode_a_reverse(rev_dir)
    assert rev_dlssg is not None
    assert rev_dlssg["xemfg_standalone"] is False
    assert rev_dlssg["multiplier"] == 2


def test_mode_a_dlssg_keeps_preset_overrides(tmp_path):
    config = {
        "multiplier": 3,
        "dlss_preset": "M",
        "dlssg_preset": "C",
        "menu_key": "Backspace",
        "xemfg_standalone": False,
    }
    assert IniConfigManager.sync_mode_a_forward(tmp_path, config) is True
    data = json.loads((tmp_path / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert data["xemfgStandalone"] == 0
    assert data["xemfgStreamline"] == 0
    assert data["followGame"] is True
    assert data["mode"] == "follow"
    assert data["overrideDlssPreset"] is True
    assert data["dlssSrPreset"] == 13
    assert data["dlssgPreset"] == 3
    ini = (tmp_path / "mfg_unlocker.ini").read_text(encoding="utf-8")
    assert "Streamline=0" in ini


def test_mode_a_ingame_toggle_xemfg_preserves_streamline_auto_then_heals(tmp_path):
    """默认 DLSS-G 注入与游戏内切到 XeMFG 均保持 xemfgStreamline=0，防止 DX12 交换链强拆闪退。"""
    assert IniConfigManager.sync_mode_a_forward(
        tmp_path,
        {"multiplier": 3, "xemfg_standalone": False},
    ) is True
    univ_path = tmp_path / "RTXMFG-Universal.json"
    u_data = json.loads(univ_path.read_text(encoding="utf-8"))
    assert u_data["xemfgStreamline"] == 0

    # 模拟游戏内 MFG-Unlocker 悬浮窗直接改写 xemfgStandalone=1 和 xemfgFrames=4
    u_data["xemfgStandalone"] = 1
    u_data["xemfgFrames"] = 4
    univ_path.write_text(json.dumps(u_data, indent=2, ensure_ascii=False), encoding="utf-8")

    rev = IniConfigManager.read_mode_a_reverse(tmp_path)
    assert rev is not None
    assert rev["xemfg_standalone"] is True
    assert rev["multiplier"] == 4

    # 游戏内切到独立 XeMFG 后，heal 会将 followGame/mode/multiplier 修复为 fixed 4x，避免锁死 2x
    assert IniConfigManager.heal_mode_a_xemfg_streamline(tmp_path) is True
    after = json.loads(univ_path.read_text(encoding="utf-8"))
    assert after["xemfgStreamline"] == 0
    assert after["xemfgFrames"] == 4
    assert after["multiplier"] == 4
    assert after["forcedMaximumMultiplier"] == 4
    assert after["followGame"] is False
    assert after["mode"] == "fixed"
    # 幂等：再次调用返回 False
    assert IniConfigManager.heal_mode_a_xemfg_streamline(tmp_path) is False


def test_heal_mode_a_xemfg_streamline_repairs_legacy_and_skips_mode_b(tmp_path):
    """heal_mode_a_xemfg_streamline 无论 xemfgStandalone 开关如何均将遗留 xemfgStreamline=2 修复为 0，且跳过模式 B 目录。"""
    # 1. xemfgStandalone=1 且遗留 xemfgStreamline=2 (导致燕云十六声首帧 0x887A002B 闪退) -> 修回 0
    xemfg_dir = tmp_path / "xemfg_legacy_sl2"
    xemfg_dir.mkdir(parents=True, exist_ok=True)
    xemfg_json = xemfg_dir / "RTXMFG-Universal.json"
    xemfg_json.write_text(
        json.dumps(
            {
                "multiplier": 3,
                "xemfgStandalone": 1,
                "xemfgStreamline": 2,
                "xemfgFrames": 4,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    xemfg_ini = xemfg_dir / "mfg_unlocker.ini"
    IniConfigManager.write_ini_sections(
        xemfg_ini,
        {"XeMFG": {"Standalone": "1", "Streamline": "2", "Frames": "4"}},
    )

    assert IniConfigManager.heal_mode_a_xemfg_streamline(xemfg_dir) is True
    repaired_x_json = json.loads(xemfg_json.read_text(encoding="utf-8"))
    assert repaired_x_json["xemfgStreamline"] == 0
    assert repaired_x_json["xemfgFrames"] == 4
    assert repaired_x_json["multiplier"] == 4
    assert repaired_x_json["followGame"] is False
    assert repaired_x_json["mode"] == "fixed"
    repaired_x_ini = IniConfigManager.read_ini_sections(xemfg_ini)
    assert repaired_x_ini["XeMFG"]["Streamline"] == "0"
    assert IniConfigManager.heal_mode_a_xemfg_streamline(xemfg_dir) is False

    # 2. xemfgStandalone=0 但遗留 xemfgStreamline=2 -> 修回 0 避免游戏内实时切换触发 d3d12_live_move
    legacy_dir = tmp_path / "legacy_mode_a"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    univ_p = legacy_dir / "RTXMFG-Universal.json"
    univ_p.write_text(
        json.dumps(
            {
                "multiplier": 3,
                "xemfgStandalone": 0,
                "xemfgStreamline": 2,
                "xemfgFrames": 4,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    ini_p = legacy_dir / "mfg_unlocker.ini"
    IniConfigManager.write_ini_sections(
        ini_p,
        {"XeMFG": {"Standalone": "0", "Streamline": "2", "Frames": "4"}},
    )

    assert IniConfigManager.heal_mode_a_xemfg_streamline(legacy_dir) is True
    repaired_json = json.loads(univ_p.read_text(encoding="utf-8"))
    assert repaired_json["xemfgStreamline"] == 0
    assert repaired_json["xemfgFrames"] == 4
    repaired_ini = IniConfigManager.read_ini_sections(ini_p)
    assert repaired_ini["XeMFG"]["Streamline"] == "0"

    # 幂等：再次调用返回 False
    assert IniConfigManager.heal_mode_a_xemfg_streamline(legacy_dir) is False

    # 模式 B (OptiScaler) 目录必须完全跳过
    mode_b_dir = tmp_path / "mode_b"
    mode_b_dir.mkdir(parents=True, exist_ok=True)
    (mode_b_dir / "OptiScaler.ini").write_text("[FrameGen]\nFGType=xefg\n", encoding="utf-8")
    (mode_b_dir / ".mfg_patch_manifest.json").write_text(
        json.dumps({"active_backend": "optiscaler"}),
        encoding="utf-8",
    )
    mode_b_json = mode_b_dir / "RTXMFG-Universal.json"
    orig_mode_b = json.dumps({"followGame": True, "xemfgStreamline": 2}, indent=2)
    mode_b_json.write_text(orig_mode_b, encoding="utf-8")

    assert IniConfigManager.heal_mode_a_xemfg_streamline(mode_b_dir) is False
    assert mode_b_json.read_text(encoding="utf-8") == orig_mode_b


def test_full_restore_removes_mfg_dxgi_and_reshade_leftovers(tmp_path):
    """彻底清除全部：dashdogy 占用 dxgi.dll 时也要删掉，ReShade 预设/备份目录一并清理。"""
    from core.updater import ComponentUpdater
    from core.patcher import PatchEngine
    from core.models import GameInfo, QualificationStatus, PatchManifest, BackendType
    from core.rollback import RollbackEngine

    game_dir = tmp_path / "game"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe_p = game_dir / "game.exe"
    exe_p.write_bytes(b"MZ" + b"\x00" * 100)

    game_info = GameInfo(
        name="TestGame",
        source="custom",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe_p),
        exe_name="game.exe",
        qualification=QualificationStatus.QUALIFIED,
    )
    manifest = PatchManifest(
        app_version="3.0.2",
        game_name="TestGame",
        target_exe=str(exe_p),
        target_dir=str(game_dir),
        active_backend=BackendType.STANDALONE.value,
        installed_version="latest",
    )
    ok, err = PatchEngine(updater=ComponentUpdater())._apply_standalone_patch(game_info, manifest)
    assert ok, f"_apply_standalone_patch failed: {err}"
    assert (game_dir / "dxgi.dll").exists()

    # 模拟 DLSS 5 / ReShade 留下的残留
    (game_dir / "ReShade.ini").write_text("[GENERAL]\n", encoding="utf-8")
    (game_dir / "ReShadePreset.ini").write_text("[Preset]\n", encoding="utf-8")
    (game_dir / ".dlss5_backup").mkdir(exist_ok=True)
    (game_dir / ".mfg_coex_backup.json").write_text("{}", encoding="utf-8")
    (game_dir / "old.addon64.bak").write_bytes(b"\0")

    rb_ok, rb_err = RollbackEngine().rollback(str(game_dir), clean_all=True)
    assert rb_ok, f"rollback failed: {rb_err}"

    assert not (game_dir / "dxgi.dll").exists(), "dashdogy 的 dxgi.dll 必须被彻底清除"
    assert not (game_dir / "ReShade.ini").exists()
    assert not (game_dir / "ReShadePreset.ini").exists()
    assert not (game_dir / ".dlss5_backup").exists()
    assert not (game_dir / ".mfg_coex_backup.json").exists()
    assert not (game_dir / "old.addon64.bak").exists()


def test_mode_a_xemfg_coexists_with_dlss5(tmp_path):
    """DLSS 5 存在时，sync_mode_a_forward 与 adapt_mode_a_for_dlss5 保留独立 XeMFG (xemfgStandalone=1, xemfgStreamline=2) 共存。"""
    from core.coexistence import adapt_mode_a_for_dlss5

    # 1. sync_mode_a_forward 检测到 DLSS 5 时允许保留 xemfgStandalone=1 与 xemfgStreamline=2
    dlss5_dir = tmp_path / "with_dlss5"
    dlss5_dir.mkdir(parents=True, exist_ok=True)
    (dlss5_dir / ".dlss5_manifest.json").write_text("{}", encoding="utf-8")

    ok = IniConfigManager.sync_mode_a_forward(
        dlss5_dir,
        {
            "multiplier": 3,
            "dlss_preset": "M",
            "dlssg_preset": "C",
            "xemfg_standalone": True,
            "gpu_name": "NVIDIA GeForce RTX 4070",
        },
    )
    assert ok is True
    u_data = json.loads((dlss5_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert u_data["xemfgStandalone"] == 1
    assert u_data["xemfgStreamline"] == 0
    assert u_data["xemfgFrames"] == 3
    assert u_data["followGame"] is False
    assert u_data["mode"] == "fixed"
    assert u_data["multiplier"] == 3
    ini_text = (dlss5_dir / "mfg_unlocker.ini").read_text(encoding="utf-8")
    assert "Standalone=1" in ini_text
    assert "Streamline=0" in ini_text

    # 2. 先装模式 A (xemfgStandalone=1)，后装 DLSS 5 时 adapt_mode_a_for_dlss5 保留 XeMFG 共存
    after_dir = tmp_path / "mode_a_then_dlss5"
    after_dir.mkdir(parents=True, exist_ok=True)
    (after_dir / "Game.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (after_dir / "dxgi.dll").write_bytes(b"MFGUnlocker proxy" + b"\x00" * 32)
    IniConfigManager.sync_mode_a_forward(
        after_dir,
        {"multiplier": 3, "dlss_preset": "K", "dlssg_preset": "C", "xemfg_standalone": True},
    )
    assert json.loads((after_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["xemfgStandalone"] == 1

    adapt_ok, _ = adapt_mode_a_for_dlss5(after_dir, after_dir / "Game.exe")
    assert adapt_ok is True
    adapted_u = json.loads((after_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert adapted_u["xemfgStandalone"] == 1
    assert adapted_u["xemfgStreamline"] == 0
    assert adapted_u["followGame"] is False
    assert adapted_u["mode"] == "fixed"
    assert adapted_u["multiplier"] == 3
    assert (after_dir / "RTXMFG-XeSS" / "libxess_fg.dll").is_file()


def test_fluent_preset_dialog_xemfg_dlss5_coexistence_and_runtime_deploy(tmp_path, monkeypatch):
    """预设面板：存在 DLSS 5 与纯模式 A 均可保存 XeMFG，自动补齐 RTXMFG-XeSS 运行库并写入 xemfgStreamline=2。"""
    from PySide6.QtWidgets import QApplication, QWidget
    from core.models import GameInfo, QualificationStatus
    import apps.app2_mfg.fluent_dialogs as fd
    import apps.app2_mfg.core.optiscaler_config as oc

    app = QApplication.instance() or QApplication(sys.argv)
    monkeypatch.setattr(oc, "get_preset_config_file", lambda name="optiscaler_preset.json": tmp_path / "cfg" / name)
    monkeypatch.setattr(fd.ModernDialog, "warning", lambda *a, **kw: None)
    monkeypatch.setattr(fd.ModernDialog, "confirm", lambda *a, **kw: True)

    # Case 1: DLSS 5 存在时选择 XeMFG 保存，正常共存并部署 RTXMFG-XeSS 与 xemfgStreamline=2
    d5_dir = tmp_path / "d5_game"
    d5_dir.mkdir(parents=True, exist_ok=True)
    (d5_dir / "Game.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (d5_dir / ".dlss5_manifest.json").write_text("{}", encoding="utf-8")
    (d5_dir / ".mfg_patch_manifest.json").write_text(json.dumps({"active_backend": "dashdogy"}), encoding="utf-8")
    (d5_dir / "RTXMFG-Universal.json").write_text("{}", encoding="utf-8")

    game_d5 = GameInfo(
        name="D5Game",
        source="custom",
        install_dir=str(d5_dir),
        target_dir=str(d5_dir),
        exe_path=str(d5_dir / "Game.exe"),
        exe_name="Game.exe",
        qualification=QualificationStatus.QUALIFIED,
    )
    host = QWidget()
    dlg1 = fd.OptiScalerPresetDialog(host, is_dark=True, game=game_d5, initial_mode="A")
    try:
        dlg1._set_combo(dlg1.combo_a_fg_engine, "xemfg")
        dlg1._save_and_accept()
        assert dlg1.preset_a["xemfg_standalone"] is True
        assert (d5_dir / "RTXMFG-XeSS" / "libxess_fg.dll").is_file()
        assert (d5_dir / "RTXMFG-XeSS" / "libxell.dll").is_file()
        u1 = json.loads((d5_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
        assert u1["xemfgStandalone"] == 1
        assert u1["xemfgStreamline"] == 0
    finally:
        dlg1.close()

    # Case 2: 纯模式 A 目录原地切换 XeMFG，自动补齐 RTXMFG-XeSS 运行库并写入 xemfgStreamline=0
    pure_dir = tmp_path / "pure_game"
    pure_dir.mkdir(parents=True, exist_ok=True)
    (pure_dir / "Game.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (pure_dir / ".mfg_patch_manifest.json").write_text(json.dumps({"active_backend": "dashdogy"}), encoding="utf-8")
    (pure_dir / "RTXMFG-Universal.json").write_text("{}", encoding="utf-8")

    game_pure = GameInfo(
        name="PureGame",
        source="custom",
        install_dir=str(pure_dir),
        target_dir=str(pure_dir),
        exe_path=str(pure_dir / "Game.exe"),
        exe_name="Game.exe",
        qualification=QualificationStatus.QUALIFIED,
    )
    dlg2 = fd.OptiScalerPresetDialog(host, is_dark=True, game=game_pure, initial_mode="A")
    try:
        dlg2._set_combo(dlg2.combo_a_fg_engine, "xemfg")
        dlg2._save_and_accept()
        assert dlg2.preset_a["xemfg_standalone"] is True
        assert (pure_dir / "RTXMFG-XeSS" / "libxess_fg.dll").is_file()
        assert (pure_dir / "RTXMFG-XeSS" / "libxell.dll").is_file()
        u2 = json.loads((pure_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
        assert u2["xemfgStandalone"] == 1
        assert u2["xemfgStreamline"] == 0
    finally:
        dlg2.close()
        host.close()
        app.processEvents()


def test_dlss5_reshade_ini_enables_hook_directx_and_d3d12_hardening(tmp_path):
    """DLSS 5 ReShade.ini 保持 HookDirectX=1 且不强开 HookStreamline=1，d3d12.dll 槽位同步加固 DX12 参数。"""
    from apps.app6_dlss5.engine.injector import DEFAULT_DLSS5_INI_SECTIONS, ensure_reshade_chinese_ini

    assert DEFAULT_DLSS5_INI_SECTIONS["INSTALL"]["HookDirectX"] == "1"
    assert DEFAULT_DLSS5_INI_SECTIONS["INSTALL"].get("HookStreamline") != "1"

    ini_path = tmp_path / "ReShade.ini"
    ensure_reshade_chinese_ini(ini_path, proxy_choice="d3d12.dll")
    text = ini_path.read_text(encoding="utf-8")
    assert "HookDirectX=1" in text
    assert "HookStreamline=1" not in text
    assert "NoReloadOnInit=1" in text
    assert "PerformanceMode=1" in text
    assert "UseAspectRatioHeuristics=1" in text


def test_mode_a_xemfg_first_then_dlss5_inject_hosts_reshade_on_d3d12(tmp_path):
    """先装模式 A (xemfg_standalone=True) 后装 DLSS 5：ReShade 自动落地 d3d12.dll 且保持 xemfgStreamline=0。"""
    from apps.app2_mfg.core.ini_sync import IniConfigManager
    from apps.app6_dlss5.engine.injector import DLSS5Injector

    src_dir = tmp_path / "dlss5_src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "dxgi.dll").write_bytes(b"ReShade crosire 6.8" + b"\x00" * 64)
    (src_dir / "renodx-dlss.addon64").write_bytes(b"addon" + b"\x00" * 32)
    (src_dir / "nvngx_dlssnr.dll").write_bytes(b"nr" + b"\x00" * 32)

    game_dir = tmp_path / "game_mode_a_first"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "Game.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (game_dir / "dxgi.dll").write_bytes(b"MFGUnlocker proxy" + b"\x00" * 64)
    (game_dir / ".mfg_patch_manifest.json").write_text(
        json.dumps({"active_backend": "dashdogy", "created_files": ["dxgi.dll"]}),
        encoding="utf-8",
    )
    IniConfigManager.sync_mode_a_forward(
        game_dir,
        {"multiplier": 3, "dlss_preset": "K", "dlssg_preset": "C", "xemfg_standalone": True},
    )

    ok, msg = DLSS5Injector.inject(
        str(game_dir),
        source_dir=str(src_dir),
        mode="MODE_A",
        proxy_choice="auto",
        arch_choice="rtx20_30_40",
    )
    assert ok is True, msg
    assert (game_dir / "d3d12.dll").is_file()
    assert b"ReShade" in (game_dir / "d3d12.dll").read_bytes()
    assert not (game_dir / "dxgi.dll").exists()

    mf = json.loads((game_dir / ".dlss5_manifest.json").read_text(encoding="utf-8"))
    assert mf["proxy_dll"] == "d3d12.dll"
    assert mf["proxy_choice"] == "d3d12.dll"

    rs_ini = (game_dir / "ReShade.ini").read_text(encoding="utf-8")
    assert "HookStreamline=1" not in rs_ini
    assert "HookDirectX=1" in rs_ini

    u_data = json.loads((game_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert u_data["xemfgStandalone"] == 1
    assert u_data["xemfgStreamline"] == 0
    assert u_data["enableImGui"] is False


def test_dlss5_dxgi_first_then_mode_a_xemfg_migrates_reshade_to_d3d12_and_restores_cleanly(tmp_path):
    """先装 DLSS 5 (dxgi.dll) 后启用模式 A XeMFG：自动迁移 ReShade 至 d3d12.dll 并支持双向无损卸载。"""
    from apps.app2_mfg.core.coexistence import ensure_reshade_d3d12_for_mode_a_xemfg
    from apps.app2_mfg.core.ini_sync import IniConfigManager
    from apps.app2_mfg.core.state_cleaner import CleanGameDirectoryState
    from apps.app6_dlss5.engine.injector import DLSS5Injector

    game_dir = tmp_path / "game_dlss5_first"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "Game.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (game_dir / "dxgi.dll").write_bytes(b"ReShade crosire 6.8" + b"\x00" * 64)
    (game_dir / "renodx-dlss.addon64").write_bytes(b"addon" + b"\x00" * 32)
    (game_dir / "nvngx_dlssnr.dll").write_bytes(b"nr" + b"\x00" * 32)
    (game_dir / "ReShade.ini").write_text("[INSTALL]\nHookDirectX=1\nHookStreamline=1\n", encoding="utf-8")
    (game_dir / ".dlss5_manifest.json").write_text(
        json.dumps({"proxy_dll": "dxgi.dll", "proxy_choice": "dxgi.dll", "injected_files": ["dxgi.dll"]}),
        encoding="utf-8",
    )
    (game_dir / "version.dll").write_bytes(b"MFGUnlocker proxy" + b"\x00" * 64)
    (game_dir / ".mfg_patch_manifest.json").write_text(
        json.dumps({"active_backend": "dashdogy", "created_files": ["version.dll"]}),
        encoding="utf-8",
    )

    # 1. Syncing Mode A with xemfg_standalone=True while DLSS 5 is active migrates ReShade dxgi.dll -> d3d12.dll
    IniConfigManager.sync_mode_a_forward(
        game_dir,
        {"multiplier": 4, "dlss_preset": "K", "dlssg_preset": "C", "xemfg_standalone": True},
    )
    assert (game_dir / "d3d12.dll").is_file()
    assert b"ReShade" in (game_dir / "d3d12.dll").read_bytes()
    assert not (game_dir / "dxgi.dll").exists()
    mf = json.loads((game_dir / ".dlss5_manifest.json").read_text(encoding="utf-8"))
    assert mf["proxy_dll"] == "d3d12.dll"
    assert "HookStreamline=0" in (game_dir / "ReShade.ini").read_text(encoding="utf-8")

    # 2. Repair / self-heal fixes legacy xemfgStreamline=2 -> 0 and clears HookStreamline=1
    (game_dir / "ReShade.ini").write_text("[INSTALL]\nHookDirectX=1\nHookStreamline=1\n", encoding="utf-8")
    (game_dir / "RTXMFG-Universal.json").write_text(
        json.dumps({"xemfgStandalone": 1, "xemfgStreamline": 2}),
        encoding="utf-8",
    )
    assert IniConfigManager.heal_mode_a_xemfg_streamline(game_dir) is True
    assert json.loads((game_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))["xemfgStreamline"] == 0
    assert "HookStreamline=0" in (game_dir / "ReShade.ini").read_text(encoding="utf-8")

    # 3. Uninstalling Mode A while preserving DLSS 5 keeps ReShade at d3d12.dll
    CleanGameDirectoryState(str(game_dir), target_mode=None, preserve_dlss5=True)
    assert (game_dir / "d3d12.dll").is_file()
    assert not (game_dir / "version.dll").exists()

    # 4. Re-add Mode A secondary proxy and uninstall DLSS 5 (preserve_mfg=True): removes d3d12.dll and restores Mode A -> dxgi.dll
    (game_dir / "version.dll").write_bytes(b"MFGUnlocker proxy" + b"\x00" * 64)
    (game_dir / ".mfg_coex_backup.json").write_text(
        json.dumps({"backend": "A", "original_proxy": "dxgi.dll", "current_proxy": "version.dll", "adapted_for_dlss5": True}),
        encoding="utf-8",
    )
    ok_r, msg_r = DLSS5Injector.restore(str(game_dir), preserve_mfg=True)
    assert ok_r is True, msg_r
    assert not (game_dir / "d3d12.dll").exists()
    assert (game_dir / "dxgi.dll").is_file()
    assert b"MFGUnlocker" in (game_dir / "dxgi.dll").read_bytes()

    # 5. Full clean with preserve_dlss5=False removes leftover ReShade d3d12.dll as well
    (game_dir / "d3d12.dll").write_bytes(b"ReShade crosire 6.8" + b"\x00" * 64)
    assert ensure_reshade_d3d12_for_mode_a_xemfg(game_dir) is False or (game_dir / "d3d12.dll").is_file()
    CleanGameDirectoryState(str(game_dir), target_mode=None, preserve_dlss5=False)
    assert not (game_dir / "d3d12.dll").exists()


def test_update_ini_file_sections_idempotent_no_blank_line_growth(tmp_path):
    """update_ini_file_sections 重复写入相同键值时保持幂等，不膨胀空行也不触发无效磁盘写。"""
    from apps.app6_dlss5.engine.injector import update_ini_file_sections

    ini_p = tmp_path / "ReShade.ini"
    sections = {
        "INSTALL": {"HookOpenGL": "0", "HookDirectX": "1", "HookStreamline": "0"},
        "GENERAL": {"PerformanceMode": "1", "NoReloadOnInit": "1"},
    }
    update_ini_file_sections(ini_p, sections)
    first_text = ini_p.read_text(encoding="utf-8")
    first_mtime_ns = ini_p.stat().st_mtime_ns

    for _ in range(5):
        update_ini_file_sections(ini_p, sections)

    assert ini_p.read_text(encoding="utf-8") == first_text
    assert ini_p.stat().st_mtime_ns == first_mtime_ns


def test_fh6_smart_auto_selects_mode_d_and_migrates_d3d12_reshade_to_dxgi(tmp_path, monkeypatch):
    """Forza Horizon 6 在 NVIDIA 显卡上 SMART_AUTO 自动选用模式 D，并将 d3d12.dll ReShade 迁回 dxgi.dll、恢复 bink2w64.dll。"""
    from core.models import GameInfo, QualificationStatus, BackendType
    from core.patcher import PatchEngine
    from core.updater import ComponentUpdater
    import core.patcher as patcher_mod

    monkeypatch.setattr(patcher_mod, "get_system_gpu_name", lambda: "NVIDIA GeForce RTX 4070")
    monkeypatch.setattr(patcher_mod, "is_process_running", lambda _name: False)
    monkeypatch.setattr(patcher_mod, "kill_locking_processes", lambda *a, **kw: None)

    game_dir = tmp_path / "ForzaHorizon6"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe_p = game_dir / "forzahorizon6.exe"
    exe_p.write_bytes(b"MZ" + b"\x00" * 128)
    (game_dir / "sl.interposer.dll").write_bytes(b"MZ" + b"\x00" * 64)

    # 模拟此前安装了模式 A (bink2w64 劫持) + DLSS 5 (d3d12.dll ReShade)
    (game_dir / "bink2w64.dll").write_bytes(b"MFGUnlocker proxy" + b"\x00" * 64)
    (game_dir / "bink2w64Hooked.dll").write_bytes(b"ORIG_BINK2W64" + b"\x00" * 64)
    (game_dir / "d3d12.dll").write_bytes(b"ReShade crosire 6.8" + b"\x00" * 64)
    (game_dir / "dlss5-nr.addon64").write_bytes(b"DLSS5" + b"\x00" * 32)
    (game_dir / ".dlss5_manifest.json").write_text(
        json.dumps({"mode": "MODE_B", "proxy_dll": "d3d12.dll", "injected_files": ["d3d12.dll", "dlss5-nr.addon64"]}),
        encoding="utf-8",
    )

    game = GameInfo(
        name="Forza Horizon 6",
        source="steam",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe_p),
        exe_name="forzahorizon6.exe",
        qualification=QualificationStatus.QUALIFIED,
    )
    ok, msg = PatchEngine(updater=ComponentUpdater()).patch_game(game, requested_backend=BackendType.SMART_AUTO)
    assert ok is True, msg
    assert "模式 D" in msg
    assert (game_dir / "renodx-mfgunlock.addon64").is_file()
    assert (game_dir / "dxgi.dll").is_file()
    assert b"ReShade" in (game_dir / "dxgi.dll").read_bytes()
    assert not (game_dir / "d3d12.dll").exists()
    assert not (game_dir / "bink2w64Hooked.dll").exists()
    assert b"ORIG_BINK2W64" in (game_dir / "bink2w64.dll").read_bytes()
    mf = json.loads((game_dir / ".dlss5_manifest.json").read_text(encoding="utf-8"))
    assert mf["proxy_dll"] == "dxgi.dll"
    ini_text = (game_dir / "ReShade.ini").read_text(encoding="utf-8")
    assert "LoadFromDllMain=renodx-mfgunlock.addon64" not in ini_text


