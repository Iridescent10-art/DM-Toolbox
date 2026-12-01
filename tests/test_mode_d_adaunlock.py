# -*- coding: utf-8 -*-
"""模式 D：MFGAdaUnlock-RenoDX（ReShade/RHI 插件）部署与 DLSS 5 共存。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "apps" / "app2_mfg"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core.models import BackendType, GameInfo, QualificationStatus  # noqa: E402
from core.patcher import PatchEngine  # noqa: E402
from core.updater import ComponentUpdater  # noqa: E402


def _make_game(tmp_path: Path) -> GameInfo:
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    exe = game_dir / "game.exe"
    exe.write_bytes(b"MZ" + b"\x00" * 512)
    return GameInfo(
        name="TestGame",
        source="Steam",
        install_dir=str(game_dir),
        target_dir=str(game_dir),
        exe_path=str(exe),
        exe_name="game.exe",
        qualification=QualificationStatus.QUALIFIED,
    )


def test_mode_d_deploys_reshade_addon(tmp_path):
    game = _make_game(tmp_path)
    engine = PatchEngine(updater=ComponentUpdater())
    ok, msg = engine.patch_game(game, requested_backend=BackendType.RESHADE_ADDON)
    assert ok, msg

    td = Path(game.target_dir)
    assert (td / "renodx-mfgunlock.addon64").exists(), "模式 D 必须部署 RenoDX MFG addon"
    assert (td / "dxgi.dll").exists(), "模式 D 必须部署 ReShade 宿主"
    assert (td / "ReShade.ini").exists()


def test_mode_d_addon_survives_dlss5_injection(tmp_path):
    game = _make_game(tmp_path)
    engine = PatchEngine(updater=ComponentUpdater())
    ok, msg = engine.patch_game(game, requested_backend=BackendType.RESHADE_ADDON)
    assert ok, msg

    from apps.app6_dlss5.engine import injector as dlss5
    ok, msg = dlss5.DLSS5Injector.inject(str(Path(game.target_dir)), mode="MODE_A", hook_point="0")
    assert ok, msg

    td = Path(game.target_dir)
    assert (td / "renodx-mfgunlock.addon64").exists(), "DLSS 5 注入不得删除模式 D 插件"
    assert (td / "renodx-dlss.addon64").exists(), "DLSS 5 插件应正常部署"
    ini = (td / "ReShade.ini").read_text(encoding="utf-8", errors="ignore")
    assert "renodx-dlss" in ini.lower() or "loadfromdllmain" in ini.lower()


def test_mode_d_does_not_leak_mode_a_configs_or_force_model_c(tmp_path):
    """模式 D 修补绝不能误落入模式 A 分支写入 RTXMFG-Universal.json (dlssgPreset=3/Model C)。"""
    game = _make_game(tmp_path)
    engine = PatchEngine(updater=ComponentUpdater())
    ok, msg = engine.patch_game(game, requested_backend=BackendType.RESHADE_ADDON)
    assert ok, msg
    assert "模式 D" in msg and "模式 A" not in msg, f"模式 D 修补提示误报为模式 A: {msg}"

    td = Path(game.target_dir)
    for leaked in (
        "RTXMFG-Universal.json",
        "RTXMFG-UI.ini",
        "mfg_unlocker.ini",
        "RTX40MFG-UI.ini",
        ".mfg_coex_backup.json",
    ):
        assert not (td / leaked).exists(), f"模式 D 不应泄漏模式 A 文件: {leaked}"


def test_mode_d_then_dlss5_does_not_deploy_ghost_dashdogy_proxy(tmp_path):
    """先装模式 D 再装 DLSS 5 时，不得误判为模式 A 而静默挂载 MFGUnlocker.dll (winmm/version) 锁死 Model C。"""
    game = _make_game(tmp_path)
    engine = PatchEngine(updater=ComponentUpdater())
    ok, msg = engine.patch_game(game, requested_backend=BackendType.RESHADE_ADDON)
    assert ok, msg

    from apps.app6_dlss5.engine import injector as dlss5
    ok2, msg2 = dlss5.DLSS5Injector.inject(str(Path(game.target_dir)), mode="MODE_A", hook_point="0")
    assert ok2, msg2

    td = Path(game.target_dir)
    assert (td / "renodx-mfgunlock.addon64").exists()
    assert (td / "dxgi.dll").exists()
    for proxy in ("winmm.dll", "version.dll", "dbghelp.dll", "dinput8.dll"):
        assert not (td / proxy).exists(), f"模式 D + DLSS 5 不得部署幽灵代理 {proxy}"
    assert not (td / "RTXMFG-Universal.json").exists(), "模式 D + DLSS 5 不得生成 RTXMFG-Universal.json"
    assert not (td / ".mfg_coex_backup.json").exists(), "模式 D + DLSS 5 不得生成模式 A 共存标记"


def test_mode_d_and_dlss5_self_heal_legacy_leaked_mode_a_and_mode_c(tmp_path):
    """已受旧版 bug 污染的模式 D 目录（残留幽灵 winmm.dll + RTXMFG-Universal.json + dlssg_sm86），重修补或重注入 DLSS 5 时应自动清理。"""
    game = _make_game(tmp_path)
    td = Path(game.target_dir)

    # 模拟旧版泄漏状态：模式 D addon + 幽灵 MFGUnlocker(winmm.dll) + Model C json + 模式 C 残留
    (td / "renodx-mfgunlock.addon64").write_bytes(b"MOCK_RENODX_MFGUNLOCK")
    (td / "winmm.dll").write_bytes(b"MZ" + b"MFGUnlocker" + b"\x00" * 512)
    (td / "RTXMFG-Universal.json").write_text('{"dlssgPreset": 3}', encoding="utf-8")
    (td / "RTXMFG-UI.ini").write_text("[General]\nDLSSGPreset=C\n", encoding="utf-8")
    (td / ".mfg_coex_backup.json").write_text('{"backend": "A", "current_proxy": "winmm.dll", "adapted_for_dlss5": true}', encoding="utf-8")
    (td / "dlssg_sm86.ini").write_text("[DLSSG]\nPreset=C\n", encoding="utf-8")
    (td / "dlssg_sm86").mkdir()
    (td / "dlssg_sm86" / "dummy.txt").write_text("x", encoding="utf-8")

    # 1. DLSS 5 注入时自动自愈，不走 adapt_mode_a_for_dlss5
    from apps.app6_dlss5.engine import injector as dlss5
    ok, msg = dlss5.DLSS5Injector.inject(str(td), mode="MODE_A", hook_point="0")
    assert ok, msg
    assert not (td / "winmm.dll").exists(), "DLSS 5 注入应清理模式 D 目录中的幽灵 MFGUnlocker winmm.dll"
    assert not (td / "RTXMFG-Universal.json").exists(), "DLSS 5 注入应清理模式 D 目录中泄漏的 RTXMFG-Universal.json"
    assert not (td / ".mfg_coex_backup.json").exists()

    # 2. 重新应用模式 D 也应清理残留的 dlssg_sm86（不再把模式 D 误当成模式 C）
    engine = PatchEngine(updater=ComponentUpdater())
    ok2, msg2 = engine.patch_game(game, requested_backend=BackendType.RESHADE_ADDON)
    assert ok2, msg2
    assert not (td / "dlssg_sm86.ini").exists(), "切到模式 D 时必须清理 dlssg_sm86.ini"
    assert not (td / "dlssg_sm86").exists(), "切到模式 D 时必须清理 dlssg_sm86 目录"
    assert not (td / "RTXMFG-Universal.json").exists()


def test_dlss5_uninject_preserves_mode_d_reshade_host(tmp_path):
    """卸载 DLSS 5（保留多帧生成）时，模式 D 的 ReShade dxgi.dll、renodx-mfgunlock.addon64 与 ReShade.ini 必须保留。"""
    game = _make_game(tmp_path)
    td = Path(game.target_dir)
    engine = PatchEngine(updater=ComponentUpdater())
    ok, msg = engine.patch_game(game, requested_backend=BackendType.RESHADE_ADDON)
    assert ok, msg

    from apps.app6_dlss5.engine import injector as dlss5
    ok2, msg2 = dlss5.DLSS5Injector.inject(str(td), mode="MODE_A", hook_point="0")
    assert ok2, msg2

    ok3, msg3 = dlss5.DLSS5Injector.restore(str(td), preserve_mfg=True)
    assert ok3, msg3
    assert (td / "renodx-mfgunlock.addon64").exists(), "保留 MFG 卸载 DLSS 5 后模式 D 插件必须保留"
    assert (td / "dxgi.dll").exists(), "保留 MFG 卸载 DLSS 5 后模式 D 的 ReShade dxgi.dll 必须保留"
    assert (td / "ReShade.ini").exists(), "保留 MFG 卸载 DLSS 5 后模式 D 的 ReShade.ini 必须重建"
    assert not (td / "renodx-dlss.addon64").exists(), "DLSS 5 插件应已卸载"


def test_preset_dialog_save_on_mode_d_does_not_leak_mode_a_configs(tmp_path, monkeypatch):
    """在选中模式 D 游戏时保存参数预设，只同步 ReShade.ini，不得向目录泄漏模式 A/B/C 配置文件。"""
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication(sys.argv)
    import core.optiscaler_config as opti_cfg
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setattr(opti_cfg, "get_preset_config_file", lambda fn="optiscaler_preset.json": cfg_dir / fn)
    try:
        import apps.app2_mfg.core.optiscaler_config as opti_cfg_pkg
        monkeypatch.setattr(opti_cfg_pkg, "get_preset_config_file", lambda fn="optiscaler_preset.json": cfg_dir / fn)
    except Exception:
        pass
    from gui_qt import OptiScalerPresetDialog

    game = _make_game(tmp_path)
    engine = PatchEngine(updater=ComponentUpdater())
    ok, msg = engine.patch_game(game, requested_backend=BackendType.RESHADE_ADDON)
    assert ok, msg

    td = Path(game.target_dir)
    dlg = OptiScalerPresetDialog(game=game, initial_mode="D")
    idx_4x = dlg.combo_d_mult.findData(4)
    if idx_4x >= 0:
        dlg.combo_d_mult.setCurrentIndex(idx_4x)
    dlg._save_and_accept()

    assert not (td / "RTXMFG-Universal.json").exists(), "模式 D 保存预设不得写入 RTXMFG-Universal.json"
    assert not (td / "OptiScaler.ini").exists(), "模式 D 保存预设不得写入 OptiScaler.ini"
    assert not (td / "dlssg_sm86.ini").exists(), "模式 D 保存预设不得写入 dlssg_sm86.ini"
    ini_text = (td / "ReShade.ini").read_text(encoding="utf-8", errors="ignore")
    assert "ForceMultiplier=4" in ini_text, "模式 D 保存预设应同步 ForceMultiplier 到 ReShade.ini"


def test_all_four_modes_abcd_show_patched_status_in_scanner_and_ui(tmp_path):
    """验证模式 A / B / C / D 在扫描器、无清单兜底检测、下拉框标签与状态详情栏中均正确显示『已修补』。"""
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication(sys.argv)
    from core.scanner import GameScanner
    from gui_qt import ModernMFGGUI

    cases = [
        (BackendType.STANDALONE, "dashdogy", "模式A", "模式 A"),
        (BackendType.OPTISCALER_FSR, "optiscaler", "模式B", "模式 B"),
        (BackendType.DLSSG_SM86, "dlssg_sm86", "模式C", "模式 C"),
        (BackendType.RESHADE_ADDON, "mavismmg", "模式D", "模式 D"),
    ]

    class _DummyWin:
        is_dark_mode = False
        _format_backend_short_name = staticmethod(ModernMFGGUI._format_backend_short_name)
        _format_patch_dropdown_tag = ModernMFGGUI._format_patch_dropdown_tag
        _format_game_patch_status = ModernMFGGUI._format_game_patch_status

    dummy = _DummyWin()
    scanner = GameScanner()
    engine = PatchEngine(updater=ComponentUpdater())

    for idx, (backend, expected_val, short_label, full_label) in enumerate(cases):
        case_dir = tmp_path / f"case_{idx}"
        case_dir.mkdir()
        game = _make_game(case_dir)
        td = Path(game.target_dir)
        (td / "sl.interposer.dll").write_bytes(b"MZ" + b"\x00" * 64)
        (td / "nvngx_dlssg.dll").write_bytes(b"MZ" + b"\x00" * 64)

        ok, msg = engine.patch_game(game, requested_backend=backend)
        assert ok, f"{backend} 修补失败: {msg}"

        # 1. Both scanner paths (analyze_game_directory & get_game_info_from_exe) must report is_patched=True
        for scanned in (
            scanner.analyze_game_directory("TestGame", "Steam", str(td)),
            scanner.get_game_info_from_exe(str(td / "game.exe")),
        ):
            assert scanned is not None
            assert scanned.is_patched is True, f"{backend} 扫描后 is_patched 应为 True"
            assert scanned.patched_backend == expected_val, f"{backend} 扫描后端不匹配: {scanned.patched_backend}"

            # 2. Dropdown tag must show [已修补-模式A/B/C/D] for ALL 4 modes
            tag = dummy._format_patch_dropdown_tag(scanned)
            assert tag == f" [已修补-{short_label}]", f"{backend} 下拉标签错误: {tag!r}"

            # 3. Card status line must show 已激活 + 模式 A/B/C/D
            status_text, _ = dummy._format_game_patch_status(scanned)
            assert "已激活" in status_text and full_label in status_text, f"{backend} 状态文案错误: {status_text}"

        # 4. detect_injected_mode fallback (even without manifest) must still detect Mode D/C/B/A
        (td / ".mfg_patch_manifest.json").unlink(missing_ok=True)
        detected = engine.detect_injected_mode(str(td))
        assert detected == expected_val, f"{backend} 无清单兜底检测失败: {detected}"
