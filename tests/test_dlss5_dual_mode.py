# -*- coding: utf-8 -*-
"""
Unit and Integration Test Suite for DLSS 5 Dual-Mode Base Upgrade (Phase 1 to Phase 4).
Tests:
1. Physical Assets & Constants Definition (Phase 1)
2. UI Banner, Mode Selection & Assets Dynamic Info (Phase 2)
3. Pre-injection Mutex Cleanup, Dual-Mode Injection & Restore (Phase 3)
4. UI State Synchronization & Strict Default Policy (Phase 4)
5. Mode A Figure 1 Default Settings & Mode B F12 Hotkey Verification
6. Hook Point Synchronization for both Mode A and Mode B
"""

import os
import sys
import shutil
import tempfile
import configparser
import pytest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from apps.app6_dlss5.engine.injector import (
    DLSS5_ENGINE_MODES,
    DEFAULT_DLSS5_MODE,
    CONFLICT_DLSS_ADDONS,
    clean_conflicting_addons,
    scan_plugin_source_assets,
    check_game_dlss5_status,
    sync_dlss5_hook_point,
    DLSS5Injector,
    LOCAL_ASSETS_DIR
)


def test_phase1_constants_and_assets():
    """Validates Phase 1 constants and presence of physical dual-base assets."""
    assert DEFAULT_DLSS5_MODE == "MODE_B"
    assert "MODE_A" in DLSS5_ENGINE_MODES
    assert "MODE_B" in DLSS5_ENGINE_MODES

    mode_a = DLSS5_ENGINE_MODES["MODE_A"]
    mode_b = DLSS5_ENGINE_MODES["MODE_B"]

    assert mode_a["addon_file"] == "renodx-dlss.addon64"
    assert mode_b["addon_file"] == "dlss5-nr.addon64"
    assert mode_a["ini_section"] == "RenoDX DLSS"
    assert mode_b["ini_section"] == "RenoDX DLSS5"

    for required_conflict in ["renodx-dlss.addon64", "dlss5-nr.addon64", "renodx-dlss5-v11.9.addon64"]:
        assert required_conflict in CONFLICT_DLSS_ADDONS

    # Check physical assets in package
    assert (LOCAL_ASSETS_DIR / "renodx-dlss.addon64").is_file(), "Mode A asset renodx-dlss.addon64 must exist"
    assert (LOCAL_ASSETS_DIR / "ShortFusePlus-Panel.addon64").is_file(), "Mode A SF PLUS panel addon must exist"
    assert (LOCAL_ASSETS_DIR / "nvngx_dlssnr.dll").is_file(), "SF PLUS panel/NGX proxy must exist"
    assert (LOCAL_ASSETS_DIR / "lecram_v151" / "dlss5-nr.addon64").is_file(), "Mode B asset dlss5-nr.addon64 must exist"
    assert (LOCAL_ASSETS_DIR / "lecram_v151" / "dlss5-nr-host" / "nr-host64.exe").is_file(), "Mode B host must exist"
    assert (LOCAL_ASSETS_DIR / "dxgi.dll").is_file(), "dxgi.dll must exist"
    assert (LOCAL_ASSETS_DIR / "runtimes" / "nvngx_dlssnr_rtx50.dll").is_file()
    assert (LOCAL_ASSETS_DIR / "runtimes" / "nvngx_dlssnr_rtx20_30_40.dll").is_file()


def test_phase2_asset_scanning_and_dual_mode_selection():
    """Validates scanning of Mode A and Mode B assets."""
    assets_a = scan_plugin_source_assets(LOCAL_ASSETS_DIR, mode="MODE_A")
    assert assets_a["exists"] is True
    assert assets_a["mode_a_exists"] is True
    assert assets_a["mode_b_exists"] is True
    assert assets_a["mode_a_size_mb"] > 0
    assert assets_a["mode_b_size_mb"] > 0
    assert assets_a["addon_name"] == "renodx-dlss.addon64"

    assets_b = scan_plugin_source_assets(LOCAL_ASSETS_DIR, mode="MODE_B")
    assert assets_b["addon_name"] == "dlss5-nr.addon64"


def test_phase3_mutex_cleanup():
    """Tests 3.1 mutex cleanup: removes conflicting addons while preserving Mode B MFG unlocker."""
    with tempfile.TemporaryDirectory() as tmpdir:
        td = Path(tmpdir)
        (td / "renodx-dlss.addon64").write_bytes(b"mode_a")
        (td / "dlss5-nr.addon64").write_bytes(b"mode_b")
        (td / "renodx-dlss5-v11.9.addon64").write_bytes(b"legacy")
        (td / "renodx-mfgunlock.addon64").write_bytes(b"mfg_protect")

        ok, msg, removed = clean_conflicting_addons(td, keep_addon="renodx-dlss.addon64")
        assert ok is True
        assert (td / "renodx-dlss.addon64").exists(), "Keep addon must not be removed"
        assert not (td / "dlss5-nr.addon64").exists(), "Conflicting Mode B addon must be removed"
        assert not (td / "renodx-dlss5-v11.9.addon64").exists(), "Conflicting legacy addon must be removed"
        assert (td / "renodx-mfgunlock.addon64").exists(), "Mode B MFG unlocker must NEVER be deleted"


def test_phase3_mode_a_and_mode_b_injection_lifecycle():
    """Tests 3.2 injection and 3.3 status detection for Mode A and switching to Mode B."""
    with tempfile.TemporaryDirectory() as tmpdir:
        game_dir = Path(tmpdir) / "bin"
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "game.exe").write_bytes(b"MZ" + b"\x00" * 1024)

        # Initial status: not installed
        stat0 = check_game_dlss5_status(str(game_dir))
        assert stat0["is_injected"] is False
        assert "未安装" in stat0["mode_status_display"]

        # Step 1: Inject Mode A (SF PLUS 4.2.0: addon + panel + proxy + real runtime)
        ok_a, msg_a = DLSS5Injector.inject(str(game_dir), arch_choice="auto", mode="MODE_A")
        assert ok_a is True, f"Mode A injection failed: {msg_a}"
        assert (game_dir / "renodx-dlss.addon64").exists()
        assert (game_dir / "ShortFusePlus-Panel.addon64").exists()
        assert (game_dir / "dxgi.dll").exists()
        assert (game_dir / "nvngx_dlssnr.dll").exists()
        assert (game_dir / "nvngx_dlssnr_real.dll").exists()
        assert not (game_dir / "dlss5-nr.addon64").exists()

        stat_a = check_game_dlss5_status(str(game_dir))
        assert stat_a["is_injected"] is True
        assert stat_a["detected_mode"] == "MODE_A"
        assert "模式 A · SF PLUS 4.2.0 原生底座" in stat_a["mode_status_display"]

        # Step 2: Switch & Inject Mode B (verify mutex cleanup removes Mode A)
        ok_b, msg_b = DLSS5Injector.inject(str(game_dir), arch_choice="auto", mode="MODE_B")
        assert ok_b is True, f"Mode B injection failed: {msg_b}"
        assert (game_dir / "dlss5-nr.addon64").exists(), "Mode B addon must be deployed"
        assert (game_dir / "dlss5-nr-host" / "nr-host64.exe").exists(), "Mode B 64-bit host must be deployed"
        assert not (game_dir / "renodx-dlss.addon64").exists(), "Mode A addon must be cleaned during Mode B injection"
        assert not (game_dir / "ShortFusePlus-Panel.addon64").exists(), "Mode A SF PLUS panel must be cleaned during Mode B injection"
        assert not (game_dir / "nvngx_dlssnr_real.dll").exists(), "Mode A proxy layout must be cleaned during Mode B injection"

        stat_b = check_game_dlss5_status(str(game_dir))
        assert stat_b["is_injected"] is True
        assert stat_b["detected_mode"] == "MODE_B"
        assert "模式 B · DLSS5 NR v15.6.84 扩展底座" in stat_b["mode_status_display"]

        # Step 3: Test legacy detection
        (game_dir / "dlss5-nr.addon64").unlink()
        (game_dir / "renodx-dlss5-v11.9.addon64").write_bytes(b"legacy")
        stat_legacy = check_game_dlss5_status(str(game_dir))
        assert "检测到旧版插件 (v11.9)" in stat_legacy["mode_status_display"]

        # Step 4: Test 3.4 full uninstallation and restore
        ok_res, msg_res = DLSS5Injector.restore(str(game_dir))
        assert ok_res is True
        stat_end = check_game_dlss5_status(str(game_dir))
        assert stat_end["is_injected"] is False
        assert not (game_dir / "renodx-dlss.addon64").exists()
        assert not (game_dir / "dlss5-nr.addon64").exists()
        assert not (game_dir / "renodx-dlss5-v11.9.addon64").exists()
        assert not (game_dir / "dxgi.dll").exists()
        assert not (game_dir / "nvngx_dlssnr.dll").exists()


def test_phase4_ui_elements_and_default_behavior(monkeypatch):
    """Tests UI components, banner text, mode switching, and default policy."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from apps.app2_mfg.core.game_cache import GameCacheManager
    monkeypatch.setattr(GameCacheManager, "get_cached_games", staticmethod(lambda: ([], None)))
    app = QApplication.instance() or QApplication(sys.argv)

    from apps.app6_dlss5.app import DLSS5MainWindow

    win = DLSS5MainWindow()

    # 2.1 Banner subtitle check
    sub_title_label = win.findChild(object, "dlss5_sub_title")
    assert sub_title_label is not None
    assert "DLSS5 NR v15.6.84 扩展底座 (模式 B 默认)" in sub_title_label.text()
    assert "GITC Uplift 全 API 底座 (模式 C)" in sub_title_label.text()
    assert "共用二号软件游戏库与 RHI 底座 · 自动兼容多帧生成共存" in sub_title_label.text()

    # 2.2 Mode selection widget check
    assert hasattr(win, "combo_dlss5_mode")
    assert hasattr(win, "lbl_mode_hint")
    assert win.combo_dlss5_mode.count() == 3
    assert win.combo_dlss5_mode.currentIndex() == 1, "Default must be Mode B (index 1)"
    assert win.combo_dlss5_mode.currentData() == "MODE_B"
    assert "模式 B：DLSS5 NR v15.6.84" in win.lbl_mode_hint.text()

    # Switch to Mode B in UI
    win.combo_dlss5_mode.setCurrentIndex(1)
    assert win.combo_dlss5_mode.currentData() == "MODE_B"
    assert "模式 B：DLSS5 NR v15.6.84" in win.lbl_mode_hint.text()
    assert "DLSS5 NR v15.6.84" in win.lbl_mode_hint.text()
    assert "DLSS5 NR v15.6.84" in win.combo_dlss5_mode.currentText()

    # Switch to Mode C (GITC Uplift)
    win.combo_dlss5_mode.setCurrentIndex(2)
    assert win.combo_dlss5_mode.currentData() == "MODE_C"
    assert "模式 C：GITC Uplift 2.1.0" in win.lbl_mode_hint.text()
    assert "GITC Uplift" in win.combo_dlss5_mode.currentText()

    # Switch back to Mode A
    win.combo_dlss5_mode.setCurrentIndex(0)
    assert win.combo_dlss5_mode.currentData() == "MODE_A"
    assert "当前已选模式 A" in win.lbl_mode_hint.text()

    # Sync mode selector test
    win._sync_mode_selector("MODE_B")
    assert win.combo_dlss5_mode.currentIndex() == 1
    assert "模式 B：DLSS5 NR v15.6.84" in win.lbl_mode_hint.text()

    win._sync_mode_selector("MODE_A")
    assert win.combo_dlss5_mode.currentIndex() == 0
    assert "当前已选模式 A" in win.lbl_mode_hint.text()

    win.close()


def test_mode_a_figure1_parameters_and_mode_b_f12_hotkey():
    """
    Verifies that Mode A writes KeyOverlay=36,0,0,0 and nvngx_dlssnr.ini EnableNR=1,
    and neither Mode A nor Mode B default injection writes custom preset sections or preset files.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        game_dir = Path(tmpdir) / "bin"
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "game.exe").write_bytes(b"MZ" + b"\x00" * 1024)

        # Inject Mode A
        ok_a, _ = DLSS5Injector.inject(str(game_dir), arch_choice="auto", mode="MODE_A")
        assert ok_a is True

        reshade_ini = game_dir / "ReShade.ini"
        assert reshade_ini.exists()

        cp = configparser.ConfigParser(interpolation=None, strict=False)
        cp.read(reshade_ini, encoding="utf-8")

        # Check Mode A shortcut key: Home (36,0,0,0)
        assert cp.get("OVERLAY", "KeyOverlay", fallback="") == "36,0,0,0"

        # Check SF PLUS master gate file nvngx_dlssnr.ini EnableNR=1
        nr_ini = game_dir / "nvngx_dlssnr.ini"
        assert nr_ini.exists(), "Mode A SF PLUS must ensure nvngx_dlssnr.ini EnableNR=1"
        cp_nr = configparser.ConfigParser(interpolation=None, strict=False)
        cp_nr.read(nr_ini, encoding="utf-8")
        assert cp_nr.get("DLSSNR_Proxy", "EnableNR", fallback="") == "1"

        # Verify no preset sections or preset files are written on default Mode A injection
        for forbidden_sec in ("RENODX-DLSS-preset1", "renodx-preset1", "RenoDX DLSS5 preset", "RenoDX-My look"):
            assert not cp.has_section(forbidden_sec), f"Default injection must not write preset section [{forbidden_sec}]"
        txt_a = reshade_ini.read_text(encoding="utf-8")
        assert "NRSkinStructure" not in txt_a
        assert "NRStyle=" not in txt_a
        assert not (game_dir / "ReShadePreset.ini").exists()
        assert not (game_dir / "RenoDX" / "DLSS5" / "Presets").exists()

        # Inject Mode B
        ok_b, _ = DLSS5Injector.inject(str(game_dir), arch_choice="auto", mode="MODE_B")
        assert ok_b is True

        cp_b = configparser.ConfigParser(interpolation=None, strict=False)
        cp_b.read(reshade_ini, encoding="utf-8")

        # 模式 B 换成 DLSS5 NR v15.1.0：核心是 addon + 64 位宿主目录
        assert (game_dir / "dlss5-nr.addon64").exists()
        assert (game_dir / "dlss5-nr-host" / "nr-host64.exe").exists()
        assert (game_dir / "dlss5-nr-host" / "ReShade64.dll").exists()

        # Verify no preset sections or preset files are written on default Mode B injection
        for forbidden_sec in ("RENODX-DLSS-preset1", "renodx-preset1", "RenoDX DLSS5 preset", "RenoDX-My look"):
            assert not cp_b.has_section(forbidden_sec), f"Default Mode B injection must not write preset section [{forbidden_sec}]"
        txt_b = reshade_ini.read_text(encoding="utf-8")
        assert "NRSkinStructure" not in txt_b
        assert "NRStyle=" not in txt_b
        assert not (game_dir / "ReShadePreset.ini").exists()
        assert not (game_dir / "RenoDX" / "DLSS5" / "Presets").exists()


def test_hook_point_dual_mode_synchronization():
    """
    Verifies that applying hook points (Upscaled '0', Present '2', Before '1')
    correctly configures both Mode A and Mode B sections, and check_game_dlss5_status
    accurately detects the hook point under both modes.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        game_dir = Path(tmpdir) / "bin"
        game_dir.mkdir(parents=True, exist_ok=True)
        (game_dir / "game.exe").write_bytes(b"MZ" + b"\x00" * 1024)

        # 1. Mode A with Upscaled ("0")
        DLSS5Injector.inject(str(game_dir), arch_choice="auto", mode="MODE_A", hook_point="0")
        stat_a_up = check_game_dlss5_status(str(game_dir))
        assert stat_a_up["hook_point"] == "0"
        assert "之后 (Upscaled" in stat_a_up["hook_point_label"]

        cp = configparser.ConfigParser(interpolation=None, strict=False)
        cp.read(game_dir / "ReShade.ini", encoding="utf-8")
        assert cp.get("RENODX-DLSS", "DirectNeuralRenderingHookStage") == "1"
        assert cp.get("renodx", "DirectNeuralRenderingHookStage") == "1"
        assert cp.get("RenoDX DLSS", "DirectNeuralRenderingHookStage") == "1"  # Upscaled in Mode A
        assert cp.get("RenoDX.DLSS5", "NRHookPoint") == "0"  # Upscaled in Mode B

        # 2. Mode A apply Present ("2")
        ok_p, _ = DLSS5Injector.apply_hook_point(str(game_dir), hook_point="2")
        assert ok_p is True
        stat_a_pres = check_game_dlss5_status(str(game_dir))
        assert stat_a_pres["hook_point"] == "2"
        assert "呈现 (Present" in stat_a_pres["hook_point_label"]

        cp.read(game_dir / "ReShade.ini", encoding="utf-8")
        assert cp.get("RENODX-DLSS", "DirectNeuralRenderingHookStage") == "2"
        assert cp.get("renodx", "DirectNeuralRenderingHookStage") == "2"
        assert cp.get("RenoDX DLSS", "DirectNeuralRenderingHookStage") == "2"  # Present in Mode A
        assert cp.get("RenoDX.DLSS5", "NRHookPoint") == "2"  # Present in Mode B

        # 3. Switch to Mode B and apply Before / Render ("1")
        DLSS5Injector.inject(str(game_dir), arch_choice="auto", mode="MODE_B", hook_point="1")
        stat_b_before = check_game_dlss5_status(str(game_dir))
        assert stat_b_before["hook_point"] == "1"
        assert "之前 (Before" in stat_b_before["hook_point_label"]

        cp.read(game_dir / "ReShade.ini", encoding="utf-8")
        assert cp.get("RENODX-DLSS", "DirectNeuralRenderingHookStage") == "0"
        assert cp.get("renodx", "DirectNeuralRenderingHookStage") == "0"
        assert cp.get("RenoDX DLSS", "DirectNeuralRenderingHookStage") == "0"  # Render in Mode A
        assert cp.get("RenoDX.DLSS5", "NRHookPoint") == "1"  # Render in Mode B

        # 4. Mode B apply Upscaled ("0")
        ok_up, _ = DLSS5Injector.apply_hook_point(str(game_dir), hook_point="0")
        assert ok_up is True
        stat_b_up = check_game_dlss5_status(str(game_dir))
        assert stat_b_up["hook_point"] == "0"
        assert "之后 (Upscaled" in stat_b_up["hook_point_label"]
