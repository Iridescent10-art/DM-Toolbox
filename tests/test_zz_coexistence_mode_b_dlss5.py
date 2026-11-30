# -*- coding: utf-8 -*-
"""
Mode B (OptiScaler / XeFG) x DLSS 5 coexistence contract.

These tests describe the on-disk state the reverse dual-channel topology needs:

  game.exe ──> dxgi.dll            (ReShade 6.8 + RenoDX DLSS-NR addon)
           └─> version.dll         (OptiScaler core, frame generation only)

and the OptiScaler.ini contract that keeps the two pipelines apart. They run on
mock game folders, so they need neither a GPU nor a real game install.

These are pure-logic tests (no Qt). The module name keeps them after the window
tests, which are order-sensitive on this Qt/Python stack.
"""

import configparser
import json
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for _p in (ROOT_DIR, ROOT_DIR / "apps" / "app2_mfg"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from apps.app2_mfg.core import coexistence as coex  # noqa: E402
from apps.app2_mfg.core.ini_sync import IniConfigManager  # noqa: E402

OPTISCALER_TEMPLATE = sorted(
    (ROOT_DIR / "apps/app2_mfg/embedded_components/optiscaler").glob("*/OptiScaler.ini")
)[-1]


def _fake_pe(imports):
    """Minimal PE-like blob whose byte scan exposes the imported proxy names."""
    body = b"".join(name.encode("ascii") + b"\x00\x00" for name in imports)
    return b"MZ" + b"\x00" * 0x3A + (0x40).to_bytes(4, "little") + b"PE\x00\x00" + b"\x00" * 0x3C + body


def _make_mode_b_game(tmp_path: Path, imports=("version.dll", "winmm.dll")) -> Path:
    """Game folder with Mode B standalone (OptiScaler owns dxgi.dll) and DLSS under Streamline/."""
    (tmp_path / "Game.exe").write_bytes(_fake_pe(imports))
    (tmp_path / "Streamline").mkdir()
    (tmp_path / "Streamline" / "nvngx_dlss.dll").write_bytes(b"game nvngx_dlss" + b"\x00" * 64)
    (tmp_path / "Streamline" / "nvngx_dlssg.dll").write_bytes(b"game nvngx_dlssg" + b"\x00" * 64)
    shutil.copy2(OPTISCALER_TEMPLATE, tmp_path / "OptiScaler.ini")
    (tmp_path / "OptiScaler.dll").write_bytes(b"OptiScaler core" + b"\x00" * 32)
    (tmp_path / "dxgi.dll").write_bytes(b"OptiScaler proxy" + b"\x00" * 32)
    (tmp_path / "fakenvapi.dll").write_bytes(b"fakenvapi" + b"\x00" * 8)
    (tmp_path / "fakenvapi.ini").write_bytes(b"[fakenvapi]" + b"\x00" * 8)
    (tmp_path / "ReShade64.dll").write_bytes(b"ReShade64 secondary" + b"\x00" * 8)
    return tmp_path


def _read_ini(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.read(path, encoding="utf-8")
    return cp


def test_find_dlss_runtime_prefers_root_then_streamline_then_nested(tmp_path):
    assert coex.find_dlss_runtime(tmp_path) == {}

    (tmp_path / "Streamline").mkdir()
    (tmp_path / "Streamline" / "nvngx_dlss.dll").write_bytes(b"x")
    assert coex.find_dlss_runtime(tmp_path) == {"nvngx_dlss.dll": r"Streamline\nvngx_dlss.dll"}

    nested = tmp_path / "Engine" / "Binaries" / "ThirdParty" / "NVIDIA"
    nested.mkdir(parents=True)
    (nested / "nvngx_dlssg.dll").write_bytes(b"y")
    found = coex.find_dlss_runtime(tmp_path)
    assert found["nvngx_dlss.dll"] == r"Streamline\nvngx_dlss.dll"
    assert found["nvngx_dlssg.dll"] == r"Engine\Binaries\ThirdParty\NVIDIA\nvngx_dlssg.dll"

    # A root copy always wins over a deeper one.
    (tmp_path / "nvngx_dlss.dll").write_bytes(b"z")
    assert coex.find_dlss_runtime(tmp_path)["nvngx_dlss.dll"] == "nvngx_dlss.dll"


def test_ensure_ngx_core_copies_driver_files_once(tmp_path):
    source = tmp_path / "driver_store" / "nv_dispi.inf_amd64_test"
    source.mkdir(parents=True)
    (source / "nvngx.dll").write_bytes(b"nvngx loader")
    (source / "_nvngx.dll").write_bytes(b"nvngx core")

    game = tmp_path / "game"
    game.mkdir()

    copied = coex.ensure_ngx_core(game, source_dir=source)
    assert sorted(copied) == ["_nvngx.dll", "nvngx.dll"]
    assert (game / "nvngx.dll").read_bytes() == b"nvngx loader"
    assert (game / "_nvngx.dll").read_bytes() == b"nvngx core"

    # Second run must not report (or overwrite) anything that already exists.
    assert coex.ensure_ngx_core(game, source_dir=source) == []


def test_adapt_mode_b_moves_proxy_and_writes_coexistence_contract(tmp_path):
    game = _make_mode_b_game(tmp_path)
    ngx_source = tmp_path / "driver_store"
    ngx_source.mkdir()
    (ngx_source / "nvngx.dll").write_bytes(b"driver nvngx loader")
    (ngx_source / "_nvngx.dll").write_bytes(b"driver nvngx core")

    ok, message = coex.adapt_mode_b_for_dlss5(
        game, game / "Game.exe", ngx_source_dir=ngx_source
    )
    assert ok, message

    # 1. dxgi.dll is vacated for the ReShade host, OptiScaler lands in an imported slot.
    assert not (game / "dxgi.dll").exists()
    assert coex.detect_optiscaler_slot(game) in ("version.dll", "winmm.dll")

    # 2. No second ReShade, no fakenvapi fingerprint spoofing next to DLSS 5.
    assert not (game / "ReShade64.dll").exists()
    assert not (game / "fakenvapi.dll").exists()
    assert not (game / "fakenvapi.ini").exists()

    # 3. OptiScaler stays a pure frame-generation layer that forwards DLSS.
    cp = _read_ini(game / "OptiScaler.ini")
    assert cp.get("Upscalers", "Dx12Upscaler") == "dlss"
    assert cp.get("DLSS", "Enabled").lower() == "true"
    assert cp.get("DLSS", "RenderPresetOverride").lower() == "false"
    assert cp.get("Hooks", "HookOriginalNvngxOnly").lower() == "false"
    assert cp.get("Hooks", "EarlyHooking").lower() == "false"
    assert cp.get("Hooks", "UseNtdllHooks").lower() == "true"
    assert cp.get("OptiFG", "DisableHUDFix").lower() == "true"
    assert cp.get("NvApi", "DisableOTA").lower() == "true"
    assert cp.get("Spoofing", "Vulkan").lower() == "false"
    assert cp.get("Spoofing", "VulkanExtensionSpoofing").lower() == "false"
    assert cp.get("Plugins", "LoadReshade").lower() == "false"
    assert cp.get("Plugins", "LoadAsiPlugins").lower() == "true"
    assert cp.get("FrameGen", "FGInput") == "dlssg"
    assert cp.get("FrameGen", "FGOutput") == "xefg"
    assert cp.get("FrameGen", "PreserveSwapChain").lower() == "true"
    assert cp.get("FrameGen", "SkipResizeBuffers").lower() == "true"
    assert cp.get("FrameGen", "DisableHudless").lower() == "true"
    assert cp.get("XeFG", "IgnoreInitChecks").lower() == "true"
    assert cp.get("XeFG", "InterpolationCount") == "2"  # 3X factory default
    assert cp.get("fakenvapi", "UseFakenvapi").lower() == "false"
    # OptiScaler must not hook the game's NVNGX DLSS call: the DLSS 5 addon owns
    # CreateFeature there, and a competing create returns FAIL_NotInitialized
    # (0xBAD00007), which makes OptiScaler fall back to FSR/XeSS.
    assert cp.get("Inputs", "EnableDlssInputs").lower() == "false"

    # 4. OptiScaler is pointed at the game's real DLSS runtime, not left at auto.
    assert cp.get("Libraries", "NvngxDlssPath") == r"Streamline\nvngx_dlss.dll"
    assert cp.get("Libraries", "NvngxFeaturePath") == "Streamline"

    # 5. The runtime is mirrored at the game root and recorded for a clean rollback.
    assert (game / "nvngx_dlss.dll").is_file()
    marker = json.loads((game / ".mfg_coex_backup.json").read_text(encoding="utf-8"))
    assert marker["adapted_for_dlss5"] is True
    assert set(marker["exposed_root_files"]) == {"nvngx_dlss.dll", "nvngx_dlssg.dll"}

    # 6. The driver NGX core is placed next to the exe: without it nothing
    # initializes NGX once OptiScaler stops hooking DLSS inputs (0xBAD00007 -> black).
    assert (game / "nvngx.dll").read_bytes() == b"driver nvngx loader"
    assert (game / "_nvngx.dll").read_bytes() == b"driver nvngx core"
    assert set(marker["ngx_core_files"]) == {"nvngx.dll", "_nvngx.dll"}


def test_restore_mode_b_removes_exposed_runtime_and_marker(tmp_path):
    game = _make_mode_b_game(tmp_path)
    ngx_source = tmp_path / "driver_store"
    ngx_source.mkdir()
    (ngx_source / "nvngx.dll").write_bytes(b"driver nvngx loader")
    (ngx_source / "_nvngx.dll").write_bytes(b"driver nvngx core")
    ok, message = coex.adapt_mode_b_for_dlss5(
        game, game / "Game.exe", ngx_source_dir=ngx_source
    )
    assert ok, message
    # Pretend DLSS 5 took dxgi.dll.
    (game / "dxgi.dll").write_bytes(b"ReShade 6.8 host" + b"\x00" * 32)

    ok, message = coex.restore_mode_b_from_dlss5(game, game / "Game.exe")
    assert ok, message

    assert coex.detect_optiscaler_slot(game) == "dxgi.dll"
    assert not (game / "nvngx_dlss.dll").exists(), "root copy must not survive uninstall"
    assert not (game / "nvngx_dlssg.dll").exists()
    assert not (game / "nvngx.dll").exists(), "NGX core copy must not survive uninstall"
    assert not (game / "_nvngx.dll").exists()
    assert (game / "Streamline" / "nvngx_dlss.dll").is_file(), "the game's original stays"
    assert not (game / ".mfg_coex_backup.json").exists()


def test_streamline_spoofing_stays_auto_on_pre_ada_cards(monkeypatch, tmp_path):
    import core.utils as core_utils

    monkeypatch.setattr(
        core_utils, "get_system_gpu_name", lambda: "NVIDIA GeForce RTX 3060 Laptop GPU"
    )
    game = _make_mode_b_game(tmp_path)
    (game / ".dlss5_manifest.json").write_text("{}", encoding="utf-8")

    IniConfigManager.sync_mode_b_forward(game, {"dx12_upscaler": "dlss"})

    cp = _read_ini(game / "OptiScaler.ini")
    # Auto keeps Streamline seeing an Ada-class device: without it the in-game
    # DLSS super-resolution entry disappears and XeFG loses its motion vectors.
    assert cp.get("Spoofing", "StreamlineSpoofing") == "auto"
    assert cp.get("Spoofing", "Dxgi") == "auto"
    assert cp.get("fakenvapi", "UseFakenvapi").lower() == "false"


def test_adapt_mode_a_stops_mfg_from_overriding_dlss5_sr_preset(tmp_path):
    """Mode A + DLSS 5: MFG-Unlocker must not fight DLSS 5 for the SR preset.

    The native DLSS feature it would target no longer exists once DLSS 5 owns
    super resolution, so the in-game panel answers "DLSS 拒绝了新预设" and stays
    locked on a stale preset. The coexistence adapter re-syncs the Mode A config:
    panel/SR override off, frame generation untouched.
    """
    game = tmp_path / "game"
    game.mkdir()
    (game / "Game.exe").write_bytes(b"MZ" + b"\x00" * 64)
    # Mode A standalone: dashdogy proxy on dxgi.dll + its config files.
    (game / "dxgi.dll").write_bytes(b"MFGUnlocker proxy" + b"\x00" * 32)
    (game / "RTXMFG-Universal.json").write_text(
        json.dumps({"version": 41, "enableImGui": True, "overlayMenu": True,
                    "dlssSrPreset": 11, "overrideDlssPreset": True}),
        encoding="utf-8",
    )
    (game / "mfg_unlocker.ini").write_text(
        "[General]\nPreset=K\nDLSSPreset=K\nDlssSrPreset=11\nOverrideDlssPreset=1\nEnableImGui=1\nOverlayMenu=true\nMultiplier=3\n",
        encoding="utf-8",
    )
    # DLSS 5 already injected.
    (game / ".dlss5_manifest.json").write_text("{}", encoding="utf-8")

    ok, message = coex.adapt_mode_a_for_dlss5(game, game / "Game.exe")
    assert ok, message
    assert coex.detect_dashdogy_slot(game) in ("version.dll", "winmm.dll", "dinput8.dll")

    data = json.loads((game / "RTXMFG-Universal.json").read_text(encoding="utf-8"))
    assert data["enableImGui"] is False, "panel must stay hidden in coexistence"
    assert data["overlayMenu"] is False
    assert data["dlssSrPreset"] == 11, "user-selected SR preset must still be written (applied at feature creation)"
    assert data["overrideDlssPreset"] is True

    cp = _read_ini(game / "mfg_unlocker.ini")
    assert cp.get("General", "DlssSrPreset") == "11"
    assert cp.get("General", "OverrideDlssPreset") == "1"
    assert cp.get("General", "EnableImGui") == "0"
    # Frame generation settings survive.
    assert cp.get("General", "Multiplier") == "3"


def test_fh6_routes_mode_b_and_c_to_dbghelp_reserving_version_for_crash_patch(monkeypatch, tmp_path):
    """Forza Horizon 6: dxgi=DLSS5, version+version_rne=fh6 crash patch, dbghelp=OptiScaler/sm86."""
    from apps.app6_dlss5.engine.patches import install_file_patch, uninstall_file_patch, get_file_patch_status

    game = tmp_path / "ForzaHorizon6"
    game.mkdir()
    exe = game / "forzahorizon6.exe"
    exe.write_bytes(b"MZ" + b"\x00" * 64)
    (game / "ForzaHorizon6.identity").write_bytes(b"")
    (game / "bink2w64.dll").write_bytes(b"ORIGINAL_BINK")
    (game / "Streamline").mkdir()
    (game / "Streamline" / "nvngx_dlss.dll").write_bytes(b"game dlss")
    (game / "Streamline" / "nvngx_dlssg.dll").write_bytes(b"game dlssg")
    (game / "dxgi.dll").write_bytes(b"OptiScaler core" + b"\x00" * 32)
    (game / "OptiScaler.ini").write_text("[Menu]\nOverlayMenu=true\n", encoding="utf-8")

    # Mock PE imports to match real forzahorizon6.exe (version.dll, dbghelp.dll, bink2w64.dll - NO winmm.dll)
    monkeypatch.setattr(coex, "read_pe_imports", lambda _p: ["dxgi.dll", "d3d12.dll", "version.dll", "dbghelp.dll", "bink2w64.dll"])

    # 1. Mode B adapts onto dbghelp.dll (leaving version.dll free for fh6-reshade-crash)
    ngx_source = tmp_path / "driver_store"
    ngx_source.mkdir()
    (ngx_source / "nvngx.dll").write_bytes(b"driver nvngx loader")
    (ngx_source / "_nvngx.dll").write_bytes(b"driver nvngx core")
    ok, msg = coex.adapt_mode_b_for_dlss5(game, exe, ngx_source_dir=ngx_source)
    assert ok, msg
    assert coex.detect_optiscaler_slot(game) == "dbghelp.dll"
    assert not (game / "version.dll").exists()

    # 2. Install FH6 ReShade crash patch -> occupies version.dll + version_rne.dll cleanly beside dbghelp.dll
    ok_p, msg_p = install_file_patch(game, "fh6-reshade-crash")
    assert ok_p, msg_p
    assert get_file_patch_status(game, "fh6-reshade-crash") is True
    assert coex.detect_optiscaler_slot(game) == "dbghelp.dll"
    assert coex.classify_slot(game, "version.dll") == "foreign"

    # 3. Even if OptiScaler had somehow been on version.dll first, installing crash patch migrates it to dbghelp.dll
    (game / "dbghelp.dll").unlink()
    (game / "version.dll").write_bytes(b"OptiScaler core" + b"\x00" * 32)
    (game / "version_rne.dll").unlink(missing_ok=True)
    (game / ".dm_patch_fh6_crash.json").unlink(missing_ok=True)
    ok_p2, msg_p2 = install_file_patch(game, "fh6-reshade-crash")
    assert ok_p2, msg_p2
    assert coex.detect_optiscaler_slot(game) == "dbghelp.dll"
    assert coex.classify_slot(game, "version.dll") == "foreign"
    assert (game / "version_rne.dll").is_file()

    # Uninstalling the crash patch must NEVER restore an OptiScaler binary over version.dll
    ok_u, _ = uninstall_file_patch(game, "fh6-reshade-crash")
    assert ok_u
    assert not (game / "version.dll").exists()
    assert not (game / "version_rne.dll").exists()

    # 4. Mode C pick slot resolves dbghelp.dll, never clobbering fh6-reshade-crash
    assert coex.pick_fg_proxy_slot(game, exe, backend="dlssg_sm86") == "dbghelp.dll"

    # 5. Mode A migrates to bink2w64Hooked.dll + bink2w64.dll when version.dll is occupied and no winmm.dll exists
    (game / "dbghelp.dll").unlink(missing_ok=True)
    (game / "version.dll").write_bytes(b"MFGUnlocker proxy" + b"\x00" * 32)
    ok_p3, _ = install_file_patch(game, "fh6-reshade-crash")
    assert ok_p3
    assert coex.is_dashdogy_binary(game / "bink2w64.dll")
    assert (game / "bink2w64Hooked.dll").read_bytes() == b"ORIGINAL_BINK"
    assert coex.classify_slot(game, "version.dll") == "foreign"


def test_fh6_steam_does_not_keep_auto_rne_version_dll_and_cleans_legacy_auto_patch(monkeypatch, tmp_path):
    """Genuine Steam FH6 (no steamclient64.rne) must clean auto-deployed RNE version.dll, while preserving explicit RNE installs."""
    from apps.app6_dlss5.engine import patches as dlss5_patches

    game = tmp_path / "ForzaHorizon6"
    game.mkdir()
    (game / "forzahorizon6.exe").write_bytes(b"MZ" + b"\x00" * 64)
    (game / "ForzaHorizon6.identity").write_bytes(b"")

    # Simulate legacy v3.3.15 auto-installed RNE version.dll + manifest marker
    ok_p, _ = dlss5_patches.install_file_patch(game, "fh6-reshade-crash")
    assert ok_p
    assert (game / "version.dll").is_file()
    assert (game / "version_rne.dll").is_file()

    manifest = game / ".dlss5_manifest.json"
    manifest.write_text('{"mode": "MODE_B", "auto_fh6_crash_patch": true}', encoding="utf-8")

    # On genuine Steam (no steamclient64.rne), cleanup heals the broken auto-deployed patch
    monkeypatch.setattr(dlss5_patches, "has_rne_steamclient", lambda _td: False)
    assert dlss5_patches.cleanup_auto_fh6_crash_patch(game) is True
    assert not (game / "version.dll").exists()
    assert not (game / "version_rne.dll").exists()
    assert not (game / ".dm_patch_fh6_crash.json").exists()
    assert '"auto_fh6_crash_patch": false' in manifest.read_text(encoding="utf-8")

    # Explicit manual install (auto_fh6_crash_patch false/absent) or genuine RNE (steamclient64.rne present) is preserved
    ok_p2, _ = dlss5_patches.install_file_patch(game, "fh6-reshade-crash")
    assert ok_p2
    assert dlss5_patches.cleanup_auto_fh6_crash_patch(game) is False
    assert (game / "version.dll").is_file()

    manifest.write_text('{"mode": "MODE_B", "auto_fh6_crash_patch": true}', encoding="utf-8")
    monkeypatch.setattr(dlss5_patches, "has_rne_steamclient", lambda _td: True)
    assert dlss5_patches.cleanup_auto_fh6_crash_patch(game) is False
    assert (game / "version.dll").is_file()
