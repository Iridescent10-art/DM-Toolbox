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
    """独立 XeMFG 需保持 xemfgStreamline=0 (Auto) 且保留 2x~6x 倍数，反向同步优先读取 xemfgFrames。"""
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

    # 极端传入 multiplier=1 时 xemfgFrames 也不能低于 2，否则 MFG-Unlocker TryParseControl 会整份拒绝 JSON
    clamp_dir = tmp_path / "clamp_low"
    clamp_dir.mkdir(parents=True, exist_ok=True)
    IniConfigManager.sync_mode_a_forward(clamp_dir, {"multiplier": 1, "xemfg_standalone": True})
    clamp_data = json.loads((clamp_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert clamp_data["xemfgFrames"] == 2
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
    assert data["overrideDlssPreset"] is True
    assert data["dlssSrPreset"] == 13
    assert data["dlssgPreset"] == 3
    ini = (tmp_path / "mfg_unlocker.ini").read_text(encoding="utf-8")
    assert "Streamline=0" in ini


def test_mode_a_ingame_toggle_xemfg_preserves_streamline_auto(tmp_path):
    """默认 DLSS-G 注入后在游戏内面板切换为独立 XeMFG 时，xemfgStreamline 保持 0 (Auto) 避免触发 live move 闪退。"""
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

    after = json.loads(univ_path.read_text(encoding="utf-8"))
    assert after["xemfgStreamline"] == 0
    assert after["xemfgFrames"] == 4

    rev = IniConfigManager.read_mode_a_reverse(tmp_path)
    assert rev is not None
    assert rev["xemfg_standalone"] is True
    assert rev["multiplier"] == 4


def test_heal_mode_a_xemfg_streamline_repairs_legacy_and_skips_mode_b(tmp_path):
    """heal_mode_a_xemfg_streamline 将遗留 xemfgStreamline=2 修复为 0 (Auto)，且跳过模式 B 目录。"""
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


def test_mode_a_xemfg_blocked_under_dlss5_coexistence(tmp_path):
    """DLSS 5 存在时，sync_mode_a_forward 与 adapt_mode_a_for_dlss5 必须强制关闭互斥的 XeMFG。"""
    from core.coexistence import adapt_mode_a_for_dlss5

    # 1. sync_mode_a_forward 检测到 DLSS 5 时强制关闭 xemfgStandalone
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
    assert u_data["xemfgStandalone"] == 0
    assert u_data["overrideDlssPreset"] is True
    assert u_data["dlssSrPreset"] == 13
    ini_text = (dlss5_dir / "mfg_unlocker.ini").read_text(encoding="utf-8")
    assert "Standalone=0" in ini_text

    # 2. 先装模式 A (xemfgStandalone=1)，后装 DLSS 5 时 adapt_mode_a_for_dlss5 必须关闭它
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
    assert adapted_u["xemfgStandalone"] == 0


def test_fluent_preset_dialog_xemfg_dlss5_guard_and_runtime_deploy(tmp_path, monkeypatch):
    """预设面板：存在 DLSS 5 时阻断保存 XeMFG；无 DLSS 5 切到 XeMFG 时自动补齐 RTXMFG-XeSS 运行库。"""
    from PySide6.QtWidgets import QApplication, QWidget
    from core.models import GameInfo, QualificationStatus
    import apps.app2_mfg.fluent_dialogs as fd
    import apps.app2_mfg.core.optiscaler_config as oc

    app = QApplication.instance() or QApplication(sys.argv)
    monkeypatch.setattr(oc, "get_preset_config_file", lambda name="optiscaler_preset.json": tmp_path / "cfg" / name)
    monkeypatch.setattr(fd.ModernDialog, "warning", lambda *a, **kw: None)
    monkeypatch.setattr(fd.ModernDialog, "confirm", lambda *a, **kw: True)

    # Case 1: DLSS 5 存在时选择 XeMFG 保存，必须被阻断并切回 DLSS-G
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
        assert dlg1.preset_a["xemfg_standalone"] is False
        u1 = json.loads((d5_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
        assert u1["xemfgStandalone"] == 0
    finally:
        dlg1.close()

    # Case 2: 纯模式 A 目录原地切换 XeMFG，自动补齐 RTXMFG-XeSS 运行库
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
    finally:
        dlg2.close()
        host.close()
        app.processEvents()
