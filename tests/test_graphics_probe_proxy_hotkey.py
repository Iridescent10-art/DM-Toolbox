# -*- coding: utf-8 -*-
"""
Unit & Integration Tests for:
1. Pure-Python `struct` PE32/PE32+ bitness & graphics API detection
2. ReShade vs OptiScaler proxy DLL isolation & 0xC0000139 winmm/version guard
3. Automatic cleanup of previous proxy DLL when switching proxy names
4. Mutually-exclusive base detection (ReShade vs OptiScaler)
5. Comment-preserving INI hot read/write for ReShade.ini & OptiScaler.ini
   plus pre-injection preference persistence & auto-write on inject
6. GameDetailInjectDialog linked graphics API / proxy / guide popup / hotkey pills
"""

from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path
from typing import Sequence

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")
os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")
os.environ.setdefault("DM_OFFLINE_COVERS", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from apps.app6_dlss5.engine.graphics_probe import (
    DASHD0GY_HOTKEY_PRESETS,
    DEFAULT_DASHD0GY_VK,
    DEFAULT_OPTISCALER_VK,
    DEFAULT_RESHADE_VK,
    OPTISCALER_HOTKEY_PRESETS,
    RESHADE_HOTKEY_PRESETS,
    apply_or_save_hotkey,
    check_conflicting_base_installed,
    detect_game_graphics_profile,
    get_allowed_proxies,
    parse_pe_header_and_imports,
    qt_key_event_to_vk,
    read_dashdogy_hotkey,
    read_optiscaler_hotkey,
    read_reshade_hotkey,
    resolve_effective_hotkey,
    validate_proxy_for_base,
    vk_to_label,
    write_dashdogy_hotkey,
    write_optiscaler_hotkey,
    write_reshade_hotkey,
)
from apps.app6_dlss5.engine.injector import (
    DLSS5Injector,
    DLSS5_MANIFEST_FILENAME,
    LOCAL_ASSETS_DIR,
    check_game_dlss5_status,
)


def _build_synthetic_pe(is_64bit: bool, import_dlls: Sequence[str]) -> bytes:
    """Build a minimal spec-valid PE32 or PE32+ binary with a .rdata import directory."""
    buf = bytearray(0x800)
    buf[0:2] = b"MZ"
    e_lfanew = 0x80
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"

    machine = 0x8664 if is_64bit else 0x014C
    opt_size = 240 if is_64bit else 224
    coff_off = e_lfanew + 4
    struct.pack_into("<HHIIIHH", buf, coff_off, machine, 1, 0, 0, 0, opt_size, 0x0022)

    opt_off = coff_off + 20
    magic = 0x20B if is_64bit else 0x10B
    struct.pack_into("<H", buf, opt_off, magic)
    if is_64bit:
        struct.pack_into("<Q", buf, opt_off + 24, 0x140000000)
        struct.pack_into("<I", buf, opt_off + 108, 16)
        dd_off = opt_off + 112
    else:
        struct.pack_into("<I", buf, opt_off + 28, 0x00400000)
        struct.pack_into("<I", buf, opt_off + 92, 16)
        dd_off = opt_off + 96

    rdata_rva = 0x2000
    rdata_raw = 0x400
    desc_bytes_len = (len(import_dlls) + 1) * 20
    # DataDirectory[1] = Import Table
    struct.pack_into("<II", buf, dd_off + 8, rdata_rva, desc_bytes_len)

    # Single section header ".rdata"
    sec_off = opt_off + opt_size
    buf[sec_off : sec_off + 8] = b".rdata\x00\x00"
    struct.pack_into("<IIII", buf, sec_off + 8, 0x1000, rdata_rva, 0x400, rdata_raw)

    str_cursor_rva = rdata_rva + desc_bytes_len
    str_cursor_raw = rdata_raw + desc_bytes_len
    for idx, dll in enumerate(import_dlls):
        raw_name = dll.encode("ascii") + b"\x00"
        struct.pack_into("<IIIII", buf, rdata_raw + idx * 20, 0, 0, 0, str_cursor_rva, 0)
        buf[str_cursor_raw : str_cursor_raw + len(raw_name)] = raw_name
        str_cursor_rva += len(raw_name)
        str_cursor_raw += len(raw_name)

    return bytes(buf)


@pytest.fixture
def isolated_prefs(tmp_path, monkeypatch):
    import common.config_manager as cm
    cfg_dir = tmp_path / "appdata" / "ToolboxMaster" / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(cm, "CONFIG_ROOT", cfg_dir)
    return cfg_dir


@pytest.mark.parametrize(
    "is_64,imports,exp_bitness,exp_api,exp_source",
    [
        (True, ["kernel32.dll", "dxgi.dll", "d3d12.dll"], 64, "dxgi", "pe_import"),
        (True, ["kernel32.dll", "d3d11.dll"], 64, "dxgi", "pe_import"),
        (False, ["kernel32.dll", "d3d9.dll"], 32, "d3d9", "pe_import"),
        (False, ["kernel32.dll", "d3d8.dll"], 32, "d3d8", "pe_import"),
        (False, ["kernel32.dll", "ddraw.dll"], 32, "ddraw", "pe_import"),
        (True, ["kernel32.dll", "opengl32.dll"], 64, "opengl", "pe_import"),
        (True, ["kernel32.dll", "vulkan-1.dll"], 64, "vulkan", "pe_import"),
        (True, ["kernel32.dll", "user32.dll"], 64, "dxgi", "default"),
    ],
)
def test_pe_bitness_and_graphics_api_detection(tmp_path, is_64, imports, exp_bitness, exp_api, exp_source):
    game_dir = tmp_path / f"game_{exp_api}_{exp_bitness}"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe_file = game_dir / "GameMain.exe"
    exe_file.write_bytes(_build_synthetic_pe(is_64, imports))

    pe_parsed = parse_pe_header_and_imports(exe_file)
    assert pe_parsed["valid_pe"] is True
    assert pe_parsed["bitness"] == exp_bitness
    for imp in imports:
        assert imp.lower() in pe_parsed["imports"]

    prof = detect_game_graphics_profile(game_dir, exe_file)
    assert prof["bitness"] == exp_bitness
    assert prof["api"] == exp_api
    assert prof["source"] == exp_source


def test_proxy_whitelist_isolation_and_reshade_winmm_version_guard(tmp_path):
    # ReShade allowed proxies per API
    assert [v for v, _ in get_allowed_proxies("reshade", "dxgi", 64)] == [
        "dxgi.dll", "d3d12.dll", "d3d11.dll", "d3d10.dll"
    ]
    assert [v for v, _ in get_allowed_proxies("reshade", "d3d9", 32)] == ["d3d9.dll"]
    assert [v for v, _ in get_allowed_proxies("reshade", "d3d8", 32)] == ["d3d8.dll"]
    assert [v for v, _ in get_allowed_proxies("reshade", "ddraw", 32)] == ["ddraw.dll"]
    assert [v for v, _ in get_allowed_proxies("reshade", "opengl", 64)] == ["opengl32.dll"]
    assert [v for v, _ in get_allowed_proxies("reshade", "vulkan", 64)] == ["vulkan_layer"]

    # OptiScaler allowed proxies & 64-bit / API restriction
    assert [v for v, _ in get_allowed_proxies("optiscaler", "dxgi", 64)] == [
        "dxgi.dll", "winmm.dll", "version.dll", "d3d12.dll", "d3d11.dll"
    ]
    assert get_allowed_proxies("optiscaler", "dxgi", 32) == []
    assert get_allowed_proxies("optiscaler", "d3d9", 64) == []
    ok_opti, _ = validate_proxy_for_base("optiscaler", "winmm.dll", "dxgi", 64)
    assert ok_opti is True
    ok_opti_bad, _ = validate_proxy_for_base("optiscaler", "d3d10.dll", "dxgi", 64)
    assert ok_opti_bad is False

    # ReShade must strictly reject winmm.dll and version.dll (0xC0000139 crash guard)
    game_dir = tmp_path / "GuardGame"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "GuardGame.exe").write_bytes(_build_synthetic_pe(True, ["dxgi.dll"]))

    for forbidden in ("winmm.dll", "version.dll"):
        ok_val, msg_val = validate_proxy_for_base("reshade", forbidden, "dxgi", 64)
        assert ok_val is False
        assert "0xC0000139" in msg_val

        ok_inj, msg_inj = DLSS5Injector.inject(
            target_dir=str(game_dir),
            source_dir=str(LOCAL_ASSETS_DIR),
            proxy_choice=forbidden,
            mode="MODE_A",
        )
        assert ok_inj is False
        assert "0xC0000139" in msg_inj
        assert not (game_dir / forbidden).exists()
        assert not (game_dir / DLSS5_MANIFEST_FILENAME).exists()


def test_proxy_rename_reinstall_cleans_old_dll_and_mutex_blocks_conflict(tmp_path, isolated_prefs):
    game_dir = tmp_path / "RenameGame"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "Game.exe").write_bytes(_build_synthetic_pe(True, ["dxgi.dll", "d3d12.dll"]))

    # 1. Inject with dxgi.dll
    ok1, _ = DLSS5Injector.inject(
        target_dir=str(game_dir),
        source_dir=str(LOCAL_ASSETS_DIR),
        proxy_choice="dxgi.dll",
        mode="MODE_A",
        graphics_api="dxgi",
    )
    assert ok1 is True
    assert (game_dir / "dxgi.dll").is_file()

    # 2. Switch to d3d12.dll -> dxgi.dll must be removed automatically
    ok2, _ = DLSS5Injector.inject(
        target_dir=str(game_dir),
        source_dir=str(LOCAL_ASSETS_DIR),
        proxy_choice="d3d12.dll",
        mode="MODE_A",
        graphics_api="dxgi",
    )
    assert ok2 is True
    assert (game_dir / "d3d12.dll").is_file()
    assert not (game_dir / "dxgi.dll").exists()

    # 3. Switch to d3d10.dll -> d3d12.dll must be removed automatically
    ok3, _ = DLSS5Injector.inject(
        target_dir=str(game_dir),
        source_dir=str(LOCAL_ASSETS_DIR),
        proxy_choice="d3d10.dll",
        mode="MODE_A",
        graphics_api="dxgi",
    )
    assert ok3 is True
    assert (game_dir / "d3d10.dll").is_file()
    assert not (game_dir / "d3d12.dll").exists()

    manifest = json.loads((game_dir / DLSS5_MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert manifest["engine_base"] == "reshade"
    assert manifest["proxy_dll"] == "d3d10.dll"
    assert check_game_dlss5_status(str(game_dir))["active_proxy"] == "d3d10.dll"

    # 4. Conflicting base check: ReShade installed -> OptiScaler must prompt restore first
    has_conflict, conflict_msg = check_conflicting_base_installed(game_dir, "optiscaler")
    assert has_conflict is True
    assert "还原" in conflict_msg

    # 5. Restore removes d3d10.dll cleanly
    ok_res, _ = DLSS5Injector.restore(str(game_dir))
    assert ok_res is True
    assert not (game_dir / "d3d10.dll").exists()
    assert not (game_dir / DLSS5_MANIFEST_FILENAME).exists()

    # 6. Simulate OptiScaler installed -> ReShade strict mutex blocks without restore
    (game_dir / "OptiScaler.ini").write_text("[Menu]\nShortcutKey=45\n", encoding="utf-8")
    (game_dir / "OptiScaler.dll").write_bytes(b"OptiScaler" + b"\x00" * 64)
    has_conflict2, conflict_msg2 = check_conflicting_base_installed(game_dir, "reshade")
    assert has_conflict2 is True
    assert "还原" in conflict_msg2

    ok_block, msg_block = DLSS5Injector.inject(
        target_dir=str(game_dir),
        source_dir=str(LOCAL_ASSETS_DIR),
        proxy_choice="dxgi.dll",
        mode="MODE_A",
        strict_base_mutex=True,
    )
    assert ok_block is False
    assert "还原" in msg_block


def test_ini_hotkey_hot_rw_preserves_comments_and_pre_inject_prefs(tmp_path, isolated_prefs):
    game_dir = tmp_path / "HotkeyGame"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "Game.exe").write_bytes(_build_synthetic_pe(True, ["dxgi.dll"]))

    # 1. Pre-injection preference saved without creating ReShade.ini prematurely
    ok_pref, wrote_live, _ = apply_or_save_hotkey(game_dir, "reshade", 119)  # F8
    assert ok_pref is True
    assert wrote_live is False
    assert not (game_dir / "ReShade.ini").exists()
    vk_eff, src_eff = resolve_effective_hotkey(game_dir, "reshade")
    assert vk_eff == 119 and src_eff == "pref"

    # Inject -> ReShade.ini automatically gets F8 (119,0,0,0)
    ok_inj, msg_inj = DLSS5Injector.inject(
        target_dir=str(game_dir),
        source_dir=str(LOCAL_ASSETS_DIR),
        proxy_choice="dxgi.dll",
        mode="MODE_A",
    )
    assert ok_inj is True
    assert read_reshade_hotkey(game_dir) == 119
    assert "F8" in msg_inj

    # 2. Hot-edit ReShade.ini while preserving custom comments & unrelated sections
    rs_ini = game_dir / "ReShade.ini"
    rs_ini.write_text(
        "; Top comment must stay\n"
        "[GENERAL]\n"
        "# Keep this comment\n"
        "PerformanceMode=1\n\n"
        "[INPUT]\n"
        "; Keep input comment\n"
        "KeyOverlay=36,0,0,0\n"
        "GamepadNavigation=0\n",
        encoding="utf-8",
    )
    ok_rs, err_rs = write_reshade_hotkey(game_dir, 33)  # PgUp
    assert ok_rs is True and err_rs == ""
    rs_text = rs_ini.read_text(encoding="utf-8")
    assert "; Top comment must stay" in rs_text
    assert "# Keep this comment" in rs_text
    assert "; Keep input comment" in rs_text
    assert "PerformanceMode=1" in rs_text
    assert "GamepadNavigation=0" in rs_text
    assert "KeyOverlay=33,0,0,0" in rs_text
    assert read_reshade_hotkey(game_dir) == 33

    # 3. Hot-edit OptiScaler.ini ([Menu] ShortcutKey) preserving comments & hex/auto support
    opti_ini = game_dir / "OptiScaler.ini"
    opti_ini.write_text(
        "; OptiScaler header comment\n"
        "[Upscalers]\n"
        "Dx12Upscaler=auto\n\n"
        "[Menu]\n"
        "; ShortcutKey comment\n"
        "OverlayMenu=true\n"
        "ShortcutKey=0x2D\n"
        "Scale=1.0\n",
        encoding="utf-8",
    )
    assert read_optiscaler_hotkey(game_dir) == 45  # 0x2D -> Insert (45)

    ok_w, wrote_opti, _ = apply_or_save_hotkey(game_dir, "optiscaler", 36)  # Home
    assert ok_w is True and wrote_opti is True
    opti_text = opti_ini.read_text(encoding="utf-8")
    assert "; OptiScaler header comment" in opti_text
    assert "; ShortcutKey comment" in opti_text
    assert "Dx12Upscaler=auto" in opti_text
    assert "OverlayMenu=true" in opti_text
    assert "Scale=1.0" in opti_text
    assert "ShortcutKey=36" in opti_text
    assert read_optiscaler_hotkey(game_dir) == 36

    # Verify 'auto' resolves to default Insert (45)
    opti_ini.write_text("[Menu]\nShortcutKey=auto\n", encoding="utf-8")
    assert read_optiscaler_hotkey(game_dir) == DEFAULT_OPTISCALER_VK


def test_game_detail_dialog_ui_linkage_popup_and_hotkey_sync(tmp_path, isolated_prefs):
    from PySide6.QtWidgets import QApplication, QWidget
    from apps.app2_mfg.core.models import GameInfo, QualificationStatus
    from common.game_detail_dialog import GameDetailInjectDialog

    app = QApplication.instance() or QApplication(sys.argv)

    game_dir = tmp_path / "Dx9UiGame"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe = game_dir / "OldDx9.exe"
    exe.write_bytes(_build_synthetic_pe(False, ["kernel32.dll", "d3d9.dll"]))
    # Pre-seed ReShade.ini with F12 (123) and OptiScaler.ini with End (35)
    (game_dir / "ReShade.ini").write_text("[INPUT]\nKeyOverlay=123,0,0,0\n", encoding="utf-8")
    (game_dir / "OptiScaler.ini").write_text("[Menu]\nShortcutKey=35\n", encoding="utf-8")

    game = GameInfo(
        name="OldDx9",
        source="manual",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="OldDx9.exe",
        qualification=QualificationStatus.QUALIFIED,
    )

    host = QWidget()
    host.resize(1024, 720)
    host.show()
    dlg = GameDetailInjectDialog(game, is_dark=True, parent=host)
    try:
        # 1. Auto-detected 32-bit DirectX 9 + green '检测推荐' badge + d3d9.dll only
        assert dlg.lbl_bitness_tag.text() == "32 位"
        assert dlg.lbl_api_rec_tag.text() == "检测推荐"
        assert dlg.combo_graphics_api.currentData() == "d3d9"
        assert [dlg.combo_dlss5_proxy.itemData(i) for i in range(dlg.combo_dlss5_proxy.count())] == ["d3d9.dll"]

        # 2. Switching graphics API to DXGI updates badge to '手动指定' and proxy choices to 4 DXGI DLLs (never winmm/version)
        idx_dxgi = dlg.combo_graphics_api.findData("dxgi")
        dlg.combo_graphics_api.setCurrentIndex(idx_dxgi)
        app.processEvents()
        assert dlg.lbl_api_rec_tag.text() == "手动指定"
        dxgi_proxies = [dlg.combo_dlss5_proxy.itemData(i) for i in range(dlg.combo_dlss5_proxy.count())]
        assert dxgi_proxies == ["dxgi.dll", "d3d12.dll", "d3d11.dll", "d3d10.dll"]
        assert "winmm.dll" not in dxgi_proxies and "version.dll" not in dxgi_proxies

        # 3. '?' quick-guide popup opens without error
        dlg.show()
        app.processEvents()
        dlg.btn_proxy_help.click()
        app.processEvents()
        assert dlg._proxy_popup is not None and dlg._proxy_popup.isVisible()
        dlg._proxy_popup.hide()

        # 4. Both independent hotkey rows are visible and reverse-read accurately
        assert dlg.reshade_hk_row_widget.isHidden() is False
        assert dlg.opti_hk_row_widget.isHidden() is False
        assert dlg._hotkey_btn_group.checkedId() == 123
        assert len(dlg._hotkey_btns) == len(RESHADE_HOTKEY_PRESETS)
        assert dlg._opti_hotkey_btn_group.checkedId() == 35
        assert len(dlg._opti_hotkey_btns) == len(OPTISCALER_HOTKEY_PRESETS)

        # Clicking ReShade F8 (119) updates ReShade.ini without disturbing OptiScaler.ini
        btn_f8 = dlg._hotkey_btn_group.button(119)
        assert btn_f8 is not None
        btn_f8.click()
        app.processEvents()
        assert read_reshade_hotkey(game_dir) == 119
        assert read_optiscaler_hotkey(game_dir) == 35

        # Reset ReShade restores Home (36)
        dlg.btn_hotkey_reset.click()
        app.processEvents()
        assert read_reshade_hotkey(game_dir) == DEFAULT_RESHADE_VK

        # 5. Clicking OptiScaler F9 (120) updates OptiScaler.ini [Menu] ShortcutKey=120 independently
        btn_f9 = dlg._opti_hotkey_btn_group.button(120)
        assert btn_f9 is not None
        btn_f9.click()
        app.processEvents()
        assert read_optiscaler_hotkey(game_dir) == 120
        assert read_reshade_hotkey(game_dir) == DEFAULT_RESHADE_VK

        # Reset OptiScaler restores Insert (45)
        dlg.btn_opti_hotkey_reset.click()
        app.processEvents()
        assert read_optiscaler_hotkey(game_dir) == DEFAULT_OPTISCALER_VK

        # 6. Dynamic OptiScaler row visibility when no OptiScaler.ini exists:
        #    hidden under non-OptiScaler backends, shown when choosing Mode B (OptiScaler)
        (game_dir / "OptiScaler.ini").unlink()
        from apps.app2_mfg.core.models import BackendType
        dlg._refresh_game_state()
        app.processEvents()
        assert dlg.opti_hk_row_widget.isHidden() is True
        assert dlg.reshade_hk_row_widget.isHidden() is False

        idx_opti = dlg.combo_mfg_backend.findData(BackendType.OPTISCALER_FSR)
        assert idx_opti >= 0
        dlg.combo_mfg_backend.setCurrentIndex(idx_opti)
        app.processEvents()
        assert dlg.opti_hk_row_widget.isHidden() is False
        assert dlg.reshade_hk_row_widget.isHidden() is False

        idx_standalone = dlg.combo_mfg_backend.findData(BackendType.STANDALONE)
        dlg.combo_mfg_backend.setCurrentIndex(idx_standalone)
        app.processEvents()
        assert dlg.opti_hk_row_widget.isHidden() is True
        assert dlg.reshade_hk_row_widget.isHidden() is False

        # 7. Regression: repeated refresh / backend switching leaves zero orphan buttons at (0, 0)
        from PySide6.QtWidgets import QPushButton as _QtBtn
        dlg.reshade_hk_row_widget.layout().activate()
        dlg.opti_hk_row_widget.layout().activate()
        app.processEvents()
        for row_w, expected_btns in (
            (dlg.reshade_hk_row_widget, dlg._hotkey_btns),
            (dlg.opti_hk_row_widget, dlg._opti_hotkey_btns),
        ):
            row_btns = [x for x in row_w.findChildren(_QtBtn) if type(x) is _QtBtn and not x.isHidden()]
            # Must contain only the 5 preset pills + 1 custom capture button + 1 reset button (never accumulated duplicates)
            assert len(row_btns) == len(expected_btns) + 2
            xs = [b.pos().x() for b in expected_btns]
            assert xs == sorted(xs) and len(set(xs)) == len(expected_btns), (
                f"Hotkey pills overlapped horizontally: {xs}"
            )
        # Ensure neither card has any raw QPushButton sitting at (0, 0)
        for card in (dlg.mfg_card, dlg.d5_card):
            raw_btns = [x for x in card.findChildren(_QtBtn) if type(x) is _QtBtn and x.isVisible()]
            for b in raw_btns:
                pos_in_card = b.mapTo(card, b.rect().topLeft())
                assert pos_in_card.x() > 0 or pos_in_card.y() > 0, (
                    f"Orphan stacked button at (0,0) in {card}: {b.text()}"
                )
    finally:
        dlg.close()
        host.close()
        app.processEvents()


def test_patch_engine_optiscaler_with_dlss5_fh6_coexistence_and_rollback(tmp_path):
    """Regression for FH6 OptiScaler + DLSS 5 coexistence and RollbackEngine preserving DLSS 5."""
    app2_dir = str(ROOT_DIR / "apps" / "app2_mfg")
    if app2_dir not in sys.path:
        sys.path.insert(0, app2_dir)

    from apps.app2_mfg.core.models import BackendType, GameInfo, QualificationStatus
    from apps.app2_mfg.core.patcher import PatchEngine
    from apps.app2_mfg.core.rollback import RollbackEngine
    from apps.app2_mfg.core.updater import ComponentUpdater

    game_dir = tmp_path / "ForzaHorizon6"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe = game_dir / "ForzaHorizon6.exe"
    exe.write_bytes(_build_synthetic_pe(True, ["kernel32.dll", "dxgi.dll", "d3d12.dll"]))
    (game_dir / "sl.interposer.dll").write_bytes(b"MZ" + b"\x00" * 64)
    (game_dir / "nvngx_dlss.dll").write_bytes(b"MZ" + b"\x00" * 64)

    # Pre-installed DLSS 5 (Mode B) with ReShade dxgi.dll + RenoDX preset directory
    reshade_bytes = b"MZ" + b"\x00" * 100 + b"crosire ReShade" + b"\x00" * 512
    (game_dir / "dxgi.dll").write_bytes(reshade_bytes)
    (game_dir / "dlss5-nr.addon64").write_bytes(b"dlss5-nr" + b"\x00" * 64)
    (game_dir / "nvngx_dlssnr.dll").write_bytes(b"nr-runtime" + b"\x00" * 64)
    preset_dir = game_dir / "RenoDX" / "DLSS5" / "Presets"
    preset_dir.mkdir(parents=True, exist_ok=True)
    (preset_dir / "My look.ini").write_text("[RenoDX DLSS5 preset]\nName=My look\n", encoding="utf-8")

    game = GameInfo(
        name="Forza Horizon 6",
        source="Steam",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="ForzaHorizon6.exe",
        qualification=QualificationStatus.QUALIFIED,
    )

    # 1. Passing a string mistakenly must fall back cleanly to ComponentUpdater instead of crashing
    bad_arg_engine = PatchEngine("apps/app2_mfg")  # type: ignore[arg-type]
    assert hasattr(bad_arg_engine.updater, "get_latest_cached_dir")

    # 2. Inject OptiScaler (Mode B) alongside DLSS 5
    engine = PatchEngine(ComponentUpdater())
    ok, msg = engine.patch_game(game, requested_backend=BackendType.OPTISCALER_FSR)
    assert ok is True, f"OptiScaler coexistence injection failed: {msg}"
    assert (game_dir / "OptiScaler.ini").is_file()
    assert (game_dir / "dxgi.dll").read_bytes() == reshade_bytes
    assert (game_dir / "dlss5-nr.addon64").is_file()
    assert (preset_dir / "My look.ini").is_file()
    # OptiScaler must land on a non-dxgi secondary slot
    assert any((game_dir / s).is_file() for s in ("dbghelp.dll", "winmm.dll", "version.dll"))

    # 3. Rollback MFG with clean_all=False must preserve DLSS 5 files and RenoDX presets
    rb_ok, rb_msg = RollbackEngine().rollback(str(game_dir), exe_name="ForzaHorizon6.exe", clean_all=False)
    assert rb_ok is True, f"Rollback failed: {rb_msg}"
    assert not (game_dir / "OptiScaler.ini").exists()
    assert (game_dir / "dxgi.dll").is_file()
    assert (game_dir / "dlss5-nr.addon64").is_file()
    assert (preset_dir / "My look.ini").is_file()


def test_game_detail_dialog_async_progress_bar_and_buttons(tmp_path, isolated_prefs):
    import time
    from PySide6.QtWidgets import QApplication, QWidget
    from qfluentwidgets import IndeterminateProgressBar
    from apps.app2_mfg.core.models import GameInfo, QualificationStatus
    from common.game_detail_dialog import GameDetailInjectDialog

    app = QApplication.instance() or QApplication(sys.argv)
    game_dir = tmp_path / "AsyncUiGame"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe = game_dir / "AsyncGame.exe"
    exe.write_bytes(_build_synthetic_pe(True, ["kernel32.dll", "dxgi.dll"]))

    game = GameInfo(
        name="AsyncGame",
        source="manual",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="AsyncGame.exe",
        qualification=QualificationStatus.QUALIFIED,
    )

    host = QWidget()
    host.resize(1024, 720)
    host.show()
    dlg = GameDetailInjectDialog(game, is_dark=True, parent=host)
    try:
        assert isinstance(dlg.op_progress_bar, IndeterminateProgressBar)
        assert dlg.op_progress_bar.isHidden() is True
        assert dlg.btn_inject_mfg.isEnabled() is True
        assert dlg.btn_inject_dlss5.isEnabled() is True

        done_results = []

        def _slow_work():
            time.sleep(0.15)
            return True, "完成"

        def _on_done(ok, msg):
            done_results.append((ok, msg))

        dlg._run_async_op("正在测试异步进度...", _slow_work, _on_done)
        app.processEvents()
        assert dlg.op_progress_bar.isHidden() is False
        assert dlg.btn_inject_mfg.isEnabled() is False
        assert dlg.btn_inject_dlss5.isEnabled() is False
        assert dlg.btn_close.isEnabled() is False

        deadline = time.time() + 5.0
        while not done_results and time.time() < deadline:
            app.processEvents()
            time.sleep(0.02)

        assert done_results == [(True, "完成")]
        assert dlg.op_progress_bar.isHidden() is True
        assert dlg.btn_inject_mfg.isEnabled() is True
        assert dlg.btn_inject_dlss5.isEnabled() is True
        assert dlg.btn_close.isEnabled() is True
    finally:
        dlg.close()
        host.close()
        app.processEvents()


def test_mode_a_hotkey_save_preserves_coex_winmm_proxy(tmp_path, monkeypatch):
    import json
    from PySide6.QtWidgets import QApplication, QWidget
    import apps.app2_mfg.core.optiscaler_config as opt_cfg
    from apps.app2_mfg.core.models import GameInfo, QualificationStatus
    from apps.app2_mfg.core.ini_sync import IniConfigManager
    from apps.app2_mfg.fluent_dialogs import OptiScalerPresetDialog

    monkeypatch.setattr(opt_cfg, "get_preset_config_file", lambda fn="optiscaler_preset.json": tmp_path / "cfg" / fn)
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)

    game_dir = tmp_path / "yysls_coex"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe = game_dir / "yysls.exe"
    exe.write_bytes(_build_synthetic_pe(True, ["kernel32.dll", "winmm.dll", "d3d11.dll"]))

    reshade_bytes = b"MZ\x90\x00ReShade64 crosire"
    dashdogy_bytes = b"MZ\x90\x00MFGUnlocker RTX40MFG"
    (game_dir / "dxgi.dll").write_bytes(reshade_bytes)
    (game_dir / ".dlss5_manifest.json").write_text(json.dumps({"mode": "B"}), encoding="utf-8")
    (game_dir / "winmm.dll").write_bytes(dashdogy_bytes)
    (game_dir / ".mfg_patch_manifest.json").write_text(
        json.dumps({"active_backend": "dashdogy", "created_files": ["winmm.dll", "RTXMFG-UI.ini"]}),
        encoding="utf-8",
    )
    (game_dir / ".mfg_coex_backup.json").write_text(
        json.dumps({"backend": "A", "original_proxy": "dxgi.dll", "current_proxy": "winmm.dll", "adapted_for_dlss5": True}),
        encoding="utf-8",
    )
    (game_dir / "RTXMFG-Universal.json").write_text(json.dumps({"hotkey": 8, "menuKey": "Backspace"}), encoding="utf-8")

    app = QApplication.instance() or QApplication(sys.argv)
    game = GameInfo(
        name="yysls",
        source="manual",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="yysls.exe",
        qualification=QualificationStatus.QUALIFIED,
        is_patched=True,
        patched_backend="dashdogy",
    )

    host = QWidget()
    host.resize(1024, 720)
    host.show()
    dlg = OptiScalerPresetDialog(host, is_dark=True, game=game, initial_mode="A")
    try:
        idx_f11 = dlg.combo_a_key.findData("F11")
        assert idx_f11 >= 0
        dlg.combo_a_key.setCurrentIndex(idx_f11)
        idx_auto = dlg.combo_a_proxy.findData("auto")
        assert idx_auto >= 0
        dlg.combo_a_proxy.setCurrentIndex(idx_auto)

        dlg._save_and_accept()

        assert (game_dir / "winmm.dll").is_file(), "Mode A winmm.dll must not be deleted on hotkey save!"
        assert (game_dir / "winmm.dll").read_bytes() == dashdogy_bytes
        assert not (game_dir / "version.dll").exists(), "auto mode must keep PE-imported winmm.dll instead of version.dll"
        assert (game_dir / "dxgi.dll").read_bytes() == reshade_bytes
        rtx40 = IniConfigManager.read_ini_sections(game_dir / "RTX40MFG-UI.ini")
        assert rtx40.get("Overlay", {}).get("ToggleKey") == "122"
        rtx_ui = IniConfigManager.read_ini_sections(game_dir / "RTXMFG-UI.ini")
        assert rtx_ui.get("General", {}).get("MenuKey") == "F11"
    finally:
        dlg.close()
        host.close()
        app.processEvents()


def test_mode_a_explicit_proxy_swap_no_self_delete(tmp_path, monkeypatch):
    import json
    from PySide6.QtWidgets import QApplication, QWidget
    import apps.app2_mfg.fluent_dialogs as fd
    import apps.app2_mfg.core.optiscaler_config as opt_cfg
    from apps.app2_mfg.core.models import GameInfo, QualificationStatus
    from apps.app2_mfg.core.updater import ComponentUpdater

    monkeypatch.setattr(opt_cfg, "get_preset_config_file", lambda fn="optiscaler_preset.json": tmp_path / "cfg" / fn)
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)
    # Force _swap_mode_a_proxy to fall back to the already-installed in-dir winmm.dll
    monkeypatch.setattr(ComponentUpdater, "get_latest_cached_file", lambda self, *a, **kw: None)
    monkeypatch.setattr(fd, "ROOT_DIR", tmp_path)

    game_dir = tmp_path / "swap_game"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe = game_dir / "Game.exe"
    exe.write_bytes(_build_synthetic_pe(True, ["kernel32.dll", "winmm.dll"]))

    dashdogy_bytes = b"MZ\x90\x00MFGUnlocker RTX40MFG"
    (game_dir / "winmm.dll").write_bytes(dashdogy_bytes)
    (game_dir / ".mfg_patch_manifest.json").write_text(
        json.dumps({"active_backend": "dashdogy", "created_files": ["winmm.dll", "RTXMFG-UI.ini"]}),
        encoding="utf-8",
    )

    app = QApplication.instance() or QApplication(sys.argv)
    game = GameInfo(
        name="SwapGame",
        source="manual",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="Game.exe",
        qualification=QualificationStatus.QUALIFIED,
        is_patched=True,
        patched_backend="dashdogy",
    )

    host = QWidget()
    dlg = fd.OptiScalerPresetDialog(host, is_dark=True, game=game, initial_mode="A")
    try:
        dlg._swap_mode_a_proxy(str(game_dir), "version.dll")
        assert (game_dir / "version.dll").is_file(), "version.dll must be copied BEFORE deleting winmm.dll!"
        assert (game_dir / "version.dll").read_bytes() == dashdogy_bytes
        assert not (game_dir / "winmm.dll").exists(), "old winmm.dll should be removed after successful copy"
        manifest = json.loads((game_dir / ".mfg_patch_manifest.json").read_text(encoding="utf-8"))
        assert "version.dll" in manifest["created_files"]
        assert "winmm.dll" not in manifest["created_files"]
    finally:
        dlg.close()
        host.close()
        app.processEvents()


def test_qt_key_event_to_vk_and_labels():
    from PySide6.QtCore import Qt

    assert qt_key_event_to_vk(int(Qt.Key.Key_F10)) == 121
    assert qt_key_event_to_vk(int(Qt.Key.Key_F1)) == 112
    assert qt_key_event_to_vk(int(Qt.Key.Key_F24)) == 135
    assert qt_key_event_to_vk(int(Qt.Key.Key_K)) == ord("K")
    assert qt_key_event_to_vk(int(Qt.Key.Key_9)) == ord("9")
    assert qt_key_event_to_vk(int(Qt.Key.Key_QuoteLeft)) == 192
    assert qt_key_event_to_vk(int(Qt.Key.Key_ScrollLock)) == 145
    assert qt_key_event_to_vk(int(Qt.Key.Key_Space)) == 32
    assert qt_key_event_to_vk(int(Qt.Key.Key_F10), native_vk=121) == 121
    assert qt_key_event_to_vk(int(Qt.Key.Key_Escape), native_vk=27) is None
    assert qt_key_event_to_vk(int(Qt.Key.Key_Control), native_vk=17) is None
    assert qt_key_event_to_vk(int(Qt.Key.Key_Shift), native_vk=16) is None
    assert qt_key_event_to_vk(int(Qt.Key.Key_Alt), native_vk=18) is None
    assert qt_key_event_to_vk(int(Qt.Key.Key_Meta), native_vk=91) is None

    assert vk_to_label(121, "reshade") == "F10"
    assert vk_to_label(192, "optiscaler") == "`"
    assert vk_to_label(145, "dashdogy") == "ScrollLock"
    assert vk_to_label(ord("P"), "reshade") == "P"


def test_dashdogy_hotkey_read_write_and_mode_b_isolation(tmp_path, isolated_prefs):
    game_dir = tmp_path / "DashdogyGame"
    game_dir.mkdir(parents=True, exist_ok=True)

    ok_p, live_p, _ = apply_or_save_hotkey(game_dir, "dashdogy", 121)
    assert ok_p is True and live_p is False
    vk_eff, src_eff = resolve_effective_hotkey(game_dir, "dashdogy")
    assert (vk_eff, src_eff) == (121, "pref")

    rtx40_ini = game_dir / "RTX40MFG-UI.ini"
    rtx40_ini.write_text("; Keep header\n[Overlay]\nToggleKey=8\nFirstLaunchMenuShown=1\n", encoding="utf-8")
    rtx_ui = game_dir / "RTXMFG-UI.ini"
    rtx_ui.write_text("[General]\nMenuKey=Backspace\nToggleKey=8\nMultiplier=3\n", encoding="utf-8")
    u_json = game_dir / "RTXMFG-Universal.json"
    u_json.write_text(json.dumps({"hotkey": 8, "menuKey": "Backspace", "multiplier": 3}), encoding="utf-8")

    ok_w, live_w, _ = apply_or_save_hotkey(game_dir, "dashdogy", 192)
    assert ok_w is True and live_w is True
    assert "; Keep header" in rtx40_ini.read_text(encoding="utf-8")
    assert "FirstLaunchMenuShown=1" in rtx40_ini.read_text(encoding="utf-8")
    assert read_dashdogy_hotkey(game_dir) == 192
    assert "MenuKey=`" in rtx_ui.read_text(encoding="utf-8")
    assert json.loads(u_json.read_text(encoding="utf-8"))["hotkey"] == 192

    mode_b_dir = tmp_path / "ModeBDir"
    mode_b_dir.mkdir(parents=True, exist_ok=True)
    (mode_b_dir / "OptiScaler.ini").write_text("[Menu]\nShortcutKey=45\n", encoding="utf-8")
    (mode_b_dir / "RTXMFG-Universal.json").write_text(
        json.dumps({"followGame": True, "mode": "follow", "multiplier": 3, "dlssSrPreset": 13}),
        encoding="utf-8",
    )
    ok_b, err_b = write_dashdogy_hotkey(mode_b_dir, 121)
    assert ok_b is True and err_b == ""
    assert "hotkey" not in json.loads((mode_b_dir / "RTXMFG-Universal.json").read_text(encoding="utf-8"))


def test_game_detail_dialog_custom_capture_and_all_mfg_modes(tmp_path, isolated_prefs):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication, QPushButton as _QtBtn, QWidget
    from apps.app2_mfg.core.models import BackendType, GameInfo, QualificationStatus
    from common.game_detail_dialog import GameDetailInjectDialog

    app = QApplication.instance() or QApplication(sys.argv)

    game_dir = tmp_path / "CustomHotkeyGame"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe = game_dir / "Game.exe"
    exe.write_bytes(_build_synthetic_pe(True, ["kernel32.dll", "dxgi.dll"]))
    (game_dir / "ReShade.ini").write_text("[INPUT]\nKeyOverlay=36,0,0,0\n", encoding="utf-8")
    (game_dir / "RTX40MFG-UI.ini").write_text("[Overlay]\nToggleKey=8\n", encoding="utf-8")

    game = GameInfo(
        name="CustomHotkeyGame",
        source="manual",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="Game.exe",
        qualification=QualificationStatus.QUALIFIED,
    )

    host = QWidget()
    host.resize(1024, 720)
    host.show()
    dlg = GameDetailInjectDialog(game, is_dark=True, parent=host)
    try:
        dlg.show()
        app.processEvents()

        # 1. Under Smart Auto / Mode A (no OptiScaler.ini), dashdogy hotkey row is shown
        assert dlg.dashdogy_hk_row_widget.isHidden() is False
        assert dlg.opti_hk_row_widget.isHidden() is True
        assert dlg.sm86_hk_hint_widget.isHidden() is True
        assert dlg.reshade_mfg_hk_hint_widget.isHidden() is True

        # 2. Click-to-capture on ReShade custom hotkey button: Esc cancels without closing dialog
        dlg.btn_hotkey_custom.click()
        app.processEvents()
        assert dlg._capturing_hotkey_base == "reshade"
        assert dlg.btn_hotkey_custom.text() == "请按键..."

        esc_ev = QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_Escape), Qt.KeyboardModifier.NoModifier)
        app.sendEvent(dlg, esc_ev)
        app.processEvents()
        assert dlg._capturing_hotkey_base is None
        assert dlg.isVisible() is True
        assert read_reshade_hotkey(game_dir) == 36

        # 3. Click-to-capture on ReShade custom button + F10 binds VK 121
        dlg.btn_hotkey_custom.click()
        app.processEvents()
        f10_ev = QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_F10), Qt.KeyboardModifier.NoModifier)
        app.sendEvent(dlg, f10_ev)
        app.processEvents()
        assert dlg._capturing_hotkey_base is None
        assert read_reshade_hotkey(game_dir) == 121
        assert dlg.btn_hotkey_custom.isChecked() is True
        assert dlg.btn_hotkey_custom.text() == "自定义: F10"
        assert dlg._hotkey_btn_group.checkedId() == -1

        dlg.btn_hotkey_reset.click()
        app.processEvents()
        assert read_reshade_hotkey(game_dir) == DEFAULT_RESHADE_VK
        assert dlg.btn_hotkey_custom.isChecked() is False
        assert dlg.btn_hotkey_custom.text() == "自定义"

        # 4. Click-to-capture on dashdogy custom button + Backtick (` -> 192)
        dlg.btn_dashdogy_hotkey_custom.click()
        app.processEvents()
        assert dlg._capturing_hotkey_base == "dashdogy"
        grave_ev = QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_QuoteLeft), Qt.KeyboardModifier.NoModifier)
        app.sendEvent(dlg, grave_ev)
        app.processEvents()
        assert read_dashdogy_hotkey(game_dir) == 192
        assert dlg.btn_dashdogy_hotkey_custom.isChecked() is True
        assert dlg.btn_dashdogy_hotkey_custom.text() == "自定义: `"

        # 5. Switching MFG backends displays the right hotkey row/hint per mode
        dlg.combo_mfg_backend.setCurrentIndex(dlg.combo_mfg_backend.findData(BackendType.OPTISCALER_FSR))
        app.processEvents()
        assert dlg.opti_hk_row_widget.isHidden() is False
        assert dlg.dashdogy_hk_row_widget.isHidden() is True
        assert dlg.sm86_hk_hint_widget.isHidden() is True
        assert dlg.reshade_mfg_hk_hint_widget.isHidden() is True

        dlg.btn_opti_hotkey_custom.click()
        app.processEvents()
        f11_ev = QKeyEvent(QEvent.Type.KeyPress, int(Qt.Key.Key_F11), Qt.KeyboardModifier.NoModifier)
        app.sendEvent(dlg, f11_ev)
        app.processEvents()
        assert dlg._opti_hotkey_vk == 122
        assert dlg.btn_opti_hotkey_custom.text() == "自定义: F11"

        dlg.combo_mfg_backend.setCurrentIndex(dlg.combo_mfg_backend.findData(BackendType.DLSSG_SM86))
        app.processEvents()
        assert dlg.sm86_hk_hint_widget.isHidden() is False
        assert dlg.opti_hk_row_widget.isHidden() is True
        assert dlg.dashdogy_hk_row_widget.isHidden() is True

        dlg.combo_mfg_backend.setCurrentIndex(dlg.combo_mfg_backend.findData(BackendType.RESHADE_ADDON))
        app.processEvents()
        assert dlg.reshade_mfg_hk_hint_widget.isHidden() is False
        assert "Home" in dlg.lbl_reshade_mfg_hk_desc.text()

        dlg._hotkey_btn_group.button(119).click()
        app.processEvents()
        assert "F8" in dlg.lbl_reshade_mfg_hk_desc.text()

        dlg.combo_mfg_backend.setCurrentIndex(dlg.combo_mfg_backend.findData(BackendType.STANDALONE))
        app.processEvents()
        dlg.dashdogy_hk_row_widget.layout().activate()
        app.processEvents()
        d_btns = [x for x in dlg.dashdogy_hk_row_widget.findChildren(_QtBtn) if type(x) is _QtBtn and not x.isHidden()]
        assert len(d_btns) == len(DASHD0GY_HOTKEY_PRESETS) + 2
        assert len(dlg._dashdogy_hotkey_btns) == len(DASHD0GY_HOTKEY_PRESETS)
    finally:
        dlg.close()
        host.close()
        app.processEvents()


def test_game_detail_dialog_warns_mode_a_xemfg_dlss5_conflict(tmp_path, isolated_prefs, monkeypatch):
    from PySide6.QtWidgets import QApplication, QWidget
    from apps.app2_mfg.core.models import GameInfo, QualificationStatus
    import common.game_detail_dialog as gdd

    app = QApplication.instance() or QApplication(sys.argv)

    game_dir = tmp_path / "XemfgConflictGame"
    game_dir.mkdir(parents=True, exist_ok=True)
    exe = game_dir / "Game.exe"
    exe.write_bytes(_build_synthetic_pe(True, ["kernel32.dll", "dxgi.dll"]))
    (game_dir / "ReShade.ini").write_text("[INPUT]\nKeyOverlay=36,0,0,0\n", encoding="utf-8")
    univ_json = game_dir / "RTXMFG-Universal.json"
    univ_json.write_text(
        json.dumps({"xemfgStandalone": 1, "xemfgStreamline": 2, "xemfgFrames": 3}, indent=2),
        encoding="utf-8",
    )
    rtx_ui = game_dir / "RTXMFG-UI.ini"
    rtx_ui.write_text("[XeMFG]\nStandalone=1\nStreamline=2\nFrames=3\n", encoding="utf-8")

    game = GameInfo(
        name="XemfgConflictGame",
        source="manual",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="Game.exe",
        qualification=QualificationStatus.QUALIFIED,
    )

    host = QWidget()
    dlg = gdd.GameDetailInjectDialog(game, is_dark=True, parent=host)
    try:
        assert not dlg.lbl_dlss5_xemfg_warn.isHidden()
        assert "独立 XeMFG" in dlg.lbl_dlss5_xemfg_warn.text()

        dlg._on_base_hotkey_clicked("reshade", 0x77)
        assert read_reshade_hotkey(game_dir) == 119
        assert "独立 XeMFG" in dlg.lbl_op_feedback.text()

        confirm_calls = []

        def fake_confirm(parent, title, message, *args, **kwargs):
            confirm_calls.append((title, message))
            return False

        monkeypatch.setattr(gdd.ModernDialog, "confirm", fake_confirm)
        monkeypatch.setattr(dlg, "_check_anticheat", lambda _label: True)
        dlg._inject_dlss5_action()
        assert len(confirm_calls) == 1
        assert "独立 XeMFG" in confirm_calls[0][0]
        assert dlg._op_worker is None

        univ_json.write_text(
            json.dumps({"xemfgStandalone": 0, "xemfgStreamline": 2, "xemfgFrames": 3}, indent=2),
            encoding="utf-8",
        )
        rtx_ui.write_text("[XeMFG]\nStandalone=0\nStreamline=2\nFrames=3\n", encoding="utf-8")
        dlg._refresh_game_state()
        assert dlg.lbl_dlss5_xemfg_warn.isHidden() is True
    finally:
        dlg.close()
        host.close()
        app.processEvents()
