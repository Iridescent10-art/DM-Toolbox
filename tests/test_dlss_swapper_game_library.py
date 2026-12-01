# -*- coding: utf-8 -*-
"""
Automated test suite for the DLSS Swapper style Game Library & Cover Art system
shared across app2_mfg (多帧生成注入) and app6_dlss5 (DLSS 5 注入).
"""

import os
import sys
from pathlib import Path

os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")
os.environ.setdefault("DM_OFFLINE_COVERS", "1")

import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "apps" / "app2_mfg"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from apps.app2_mfg.core.models import GameInfo, QualificationStatus
from apps.app2_mfg.core.game_cache import GameCacheManager
from common.game_cover_manager import GameCoverManager, resolve_steam_appid
from common.game_library_widget import (
    DLSSSwapperGameLibraryWidget,
    GamePosterCard,
    GameListRow,
    resolve_game_badge,
)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    return app


@pytest.fixture
def isolated_cache(tmp_path, monkeypatch):
    cache_file = tmp_path / "mfg_game_cache.json"
    cover_dir = tmp_path / "game_covers"
    cover_dir.mkdir(parents=True, exist_ok=True)
    import apps.app2_mfg.core.game_cache as gc_pkg
    import core.game_cache as gc_flat
    for mod in (gc_pkg, gc_flat):
        monkeypatch.setattr(mod, "get_cache_file", lambda: cache_file)
        monkeypatch.setattr(mod, "_get_fallback_cache_file", lambda: cache_file)
    monkeypatch.setattr("common.game_cover_manager.get_cover_cache_dir", lambda: cover_dir)
    return cache_file, cover_dir


def _sample_games(tmp_path: Path):
    g1_dir = tmp_path / "Cyberpunk2077" / "bin" / "x64"
    g1_dir.mkdir(parents=True, exist_ok=True)
    g1_exe = g1_dir / "Cyberpunk2077.exe"
    g1_exe.write_bytes(b"MZ" + b"\x00" * 32)

    g2_dir = tmp_path / "yysls" / "Engine" / "Binaries" / "Win64r"
    g2_dir.mkdir(parents=True, exist_ok=True)
    g2_exe = g2_dir / "yysls.exe"
    g2_exe.write_bytes(b"MZ" + b"\x00" * 32)

    g3_dir = tmp_path / "Wukong" / "b1" / "Binaries" / "Win64"
    g3_dir.mkdir(parents=True, exist_ok=True)
    g3_exe = g3_dir / "b1-Win64-Shipping.exe"
    g3_exe.write_bytes(b"MZ" + b"\x00" * 32)
    # Simulate DLSS 5 Mode B injected in g3
    (g3_dir / "dlss5-nr.addon64").write_bytes(b"addon")
    (g3_dir / "dxgi.dll").write_bytes(b"crosire reshade")

    return [
        GameInfo(
            name="赛博朋克 2077 (Cyberpunk 2077)",
            source="Steam",
            install_dir=str(tmp_path / "Cyberpunk2077"),
            target_dir=str(g1_dir),
            exe_path=str(g1_exe),
            exe_name=g1_exe.name,
            qualification=QualificationStatus.QUALIFIED,
            streamline_ver="2.7.2",
            dlssg_ver="310.2.1",
            is_patched=True,
            patched_backend="dashdogy",
            platform_id="1091500",
        ),
        GameInfo(
            name="燕云十六声 (Where Winds Meet)",
            source="网易",
            install_dir=str(tmp_path / "yysls"),
            target_dir=str(g2_dir),
            exe_path=str(g2_exe),
            exe_name=g2_exe.name,
            qualification=QualificationStatus.QUALIFIED,
            is_patched=False,
        ),
        GameInfo(
            name="黑神话：悟空 (Black Myth: Wukong)",
            source="Steam",
            install_dir=str(tmp_path / "Wukong"),
            target_dir=str(g3_dir),
            exe_path=str(g3_exe),
            exe_name=g3_exe.name,
            qualification=QualificationStatus.QUALIFIED,
            is_patched=False,
            platform_id="2358720",
        ),
    ]


def test_cover_manager_appid_and_custom_crop(qapp, isolated_cache, tmp_path):
    _, cover_dir = isolated_cache
    games = _sample_games(tmp_path)

    # Known & explicit Steam AppID resolution
    assert resolve_steam_appid(games[0]) == "1091500"
    assert resolve_steam_appid(games[1]) == "3564740"
    assert resolve_steam_appid(games[2]) == "2358720"

    # Stylized fallback poster renders crisp HiDPI 2:3 pixmap
    mgr = GameCoverManager.instance()
    pm = mgr.render_cover_pixmap(games[1], 150, 225, radius=9, is_dark=True, trigger_async=False)
    assert not pm.isNull()
    assert pm.devicePixelRatio() >= 2.0
    dip = pm.deviceIndependentSize()
    assert int(round(dip.width())) == 150 and int(round(dip.height())) == 225

    # Custom cover import center-crops wide image into crisp 600x900 (2:3)
    src_img = tmp_path / "wide_banner.png"
    Image.new("RGB", (1200, 600), (40, 120, 90)).save(src_img)
    saved = mgr.import_custom_cover(games[1].exe_path, str(src_img))
    assert saved and os.path.isfile(saved)
    with Image.open(saved) as im:
        assert im.size == (600, 900)


def test_metadata_persistence_favourite_hidden_cover(isolated_cache, tmp_path):
    games = _sample_games(tmp_path)
    GameCacheManager.save_cache(last_selected_exe=games[0].exe_path, scanned_games=games)

    assert GameCacheManager.set_game_favourite(games[1].exe_path, True)
    assert GameCacheManager.set_game_hidden(games[2].exe_path, True)

    loaded, last_exe = GameCacheManager.get_cached_games()
    assert last_exe == games[0].exe_path
    by_exe = {g.exe_path.lower(): g for g in loaded}
    assert by_exe[games[1].exe_path.lower()].is_favourite is True
    assert by_exe[games[2].exe_path.lower()].is_hidden is True

    # UI preferences round-trip
    GameCacheManager.save_ui_preferences(view_mode="list", group_by_library=False, card_width=176, show_hidden=True)
    prefs = GameCacheManager.get_ui_preferences()
    assert prefs["view_mode"] == "list"
    assert prefs["group_by_library"] is False
    assert prefs["card_width"] == 176
    assert prefs["show_hidden"] is True


def test_library_widget_grid_list_filter_zoom_and_selection(qapp, isolated_cache, tmp_path):
    games = _sample_games(tmp_path)
    games[1].is_favourite = True
    games[2].is_hidden = True

    w = DLSSSwapperGameLibraryWidget(mode="dlss5", compact_mode=False, is_dark=True)
    w.set_games(games, selected_exe=games[0].exe_path)

    # Hidden game excluded by default
    assert len(w._cards_by_exe) == 2
    assert games[2].exe_path.lower() not in w._cards_by_exe

    # Show hidden brings it back
    w.btn_show_hidden.setChecked(True)
    w._toggle_show_hidden()
    assert len(w._cards_by_exe) == 3

    # Verify DLSS 5 status badge accurately detects injected Mode B on g3
    left_tag, right_val, _, is_inj = resolve_game_badge(games[2], mode="dlss5")
    assert left_tag == "DLSS 5"
    assert "模式B" in right_val
    assert is_inj is True

    # Grid mode renders GamePosterCard with 2:3 aspect ratio
    w.set_view_mode("grid")
    card = w._cards_by_exe[games[0].exe_path.lower()]
    assert isinstance(card, GamePosterCard)
    assert card._card_h == int(round(card._card_w * 1.5))

    # Zoom scales width & maintains 2:3 ratio
    old_w = w.card_width
    w.adjust_card_width(16)
    assert w.card_width == old_w + 16
    card2 = w._cards_by_exe[games[0].exe_path.lower()]
    assert card2._card_w == w.card_width

    # List mode renders GameListRow
    w.set_view_mode("list")
    row = w._cards_by_exe[games[0].exe_path.lower()]
    assert isinstance(row, GameListRow)

    # Search filter narrows items
    w.search_input.setText("燕云")
    assert len(w._cards_by_exe) == 1
    assert games[1].exe_path.lower() in w._cards_by_exe
    w.search_input.setText("")

    # Clicking emits game_selected
    picked = []
    w.game_selected.connect(picked.append)
    w._on_card_clicked(games[1])
    assert len(picked) == 1 and picked[0].exe_path == games[1].exe_path
    w.close()


def test_app2_mfg_and_app6_dlss5_integration(qapp, isolated_cache, tmp_path):
    games = _sample_games(tmp_path)
    GameCacheManager.save_cache(last_selected_exe=games[0].exe_path, scanned_games=games)

    from apps.app2_mfg.gui_qt import ModernMFGGUI
    from apps.app6_dlss5.app import DLSS5MainWindow

    # 1. app2_mfg (多帧生成注入) — defaults to flat DLSS Swapper Game Library (page 1)
    mfg = ModernMFGGUI()
    assert hasattr(mfg, "game_library_widget")
    assert hasattr(mfg, "selected_game_poster")
    assert hasattr(mfg, "btn_open_poster_wall")
    assert mfg.stacked_widget.currentIndex() == 1
    assert len(mfg.game_library_widget._cards_by_exe) == 3

    mfg._on_library_game_activated(games[1])
    assert mfg.stacked_widget.currentIndex() == 0
    assert mfg.selected_game.exe_path.lower() == games[1].exe_path.lower()
    assert games[1].exe_name in mfg.lbl_game_path.text()
    mfg.close()

    # 2. app6_dlss5 (DLSS 5 注入) — defaults to flat DLSS Swapper Game Library (page 0)
    dlss5 = DLSS5MainWindow()
    assert hasattr(dlss5, "game_library_widget")
    assert hasattr(dlss5, "main_stack")
    assert dlss5.main_stack.currentIndex() == 0
    assert len(dlss5.game_library_widget._cards_by_exe) == 3

    # Selecting updates spotlight, combo_games, and labels
    dlss5._on_library_game_selected(games[2])
    assert dlss5.selected_game.exe_path.lower() == games[2].exe_path.lower()
    assert games[2].exe_name in dlss5.lbl_game_path.text()

    # Switching between flat Library (0) and Advanced Panel (1)
    dlss5.switch_main_view(1)
    assert dlss5.main_stack.currentIndex() == 1
    dlss5.switch_main_view(0)
    assert dlss5.main_stack.currentIndex() == 0
    dlss5.close()


def test_game_detail_inject_dialog_dual_status(qapp, isolated_cache, tmp_path):
    from common.game_detail_dialog import GameDetailInjectDialog
    from common.game_library_widget import resolve_dual_game_badges

    games = _sample_games(tmp_path)
    GameCacheManager.save_cache(last_selected_exe=games[0].exe_path, scanned_games=games)

    # Check dual badge readout: g0 has MFG Mode A, g2 has DLSS 5 Mode B
    d0 = resolve_dual_game_badges(games[0])
    assert d0["mfg_injected"] is True and d0["mfg_text"] == "模式A"
    assert d0["dlss5_injected"] is False and d0["dlss5_text"] == "未注入"

    d2 = resolve_dual_game_badges(games[2])
    assert d2["mfg_injected"] is False
    assert d2["dlss5_injected"] is True and d2["dlss5_text"] == "模式B"

    # Build Image 2 detail modal for g2
    dlg = GameDetailInjectDialog(games[2], is_dark=True)
    assert dlg.edit_name.text() == games[2].name
    assert dlg.edit_path.text() == games[2].target_dir
    assert "模式B" in dlg.lbl_live_dlss5.text()
    assert dlg.combo_dlss5_mode.currentData() == "MODE_B"
    assert dlg.btn_restore_dlss5.isEnabled() is True
    assert dlg.btn_restore_mfg.isEnabled() is False

    # Favorite toggle persists immediately & uses monochrome vector icon (zero emoji)
    dlg._toggle_favourite()
    assert games[2].is_favourite is True
    assert dlg.btn_fav.text() == ""
    assert not dlg.btn_fav.icon().isNull()

    # Verify MFG Preset opener invokes OptiScalerPresetDialog cleanly without error
    called = []

    def _fake_preset_cb(g, initial_mode=None):
        called.append((g.name, initial_mode))

    dlg._on_open_mfg_preset = _fake_preset_cb
    from apps.app2_mfg.core.models import BackendType
    idx_b = dlg.combo_mfg_backend.findData(BackendType.OPTISCALER_FSR)
    dlg.combo_mfg_backend.setCurrentIndex(idx_b)
    dlg._open_mfg_preset_action()
    assert called == [(games[2].name, "B")]

    # Also verify direct OptiScalerPresetDialog instantiation via game= kwarg works
    from apps.app2_mfg.gui_qt import OptiScalerPresetDialog
    pdlg = OptiScalerPresetDialog(dlg, is_dark=True, game=games[2], initial_mode="B")
    assert pdlg is not None
    pdlg.close()
    dlg.close()


def test_zero_stray_popup_windows_on_mfg_startup(isolated_cache, tmp_path, monkeypatch):
    """Regression test: constructing ModernMFGGUI must never pop up stray QLabel/widget top-level windows."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QWidget
    monkeypatch.setenv("DM_DISABLE_AUTO_SCAN", "1")
    games = _sample_games(tmp_path)
    GameCacheManager.save_cache(last_selected_exe=games[0].exe_path, scanned_games=games)

    stray_shows = []

    class _ShowSpy(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
                stray_shows.append(type(obj).__name__)
            return False

    spy = _ShowSpy()
    app = QApplication.instance()
    app.installEventFilter(spy)
    try:
        from apps.app2_mfg.gui_qt import ModernMFGGUI
        mfg = ModernMFGGUI()
        app.processEvents()
        # Before mfg.show(), ZERO top-level windows should have been shown
        assert stray_shows == [], f"Unexpected stray popup windows during init: {stray_shows}"
        # Engine page must contain all 4 modes (A, B, C, D)
        assert len(getattr(mfg, "_engine_cfg_buttons", [])) == 4
        mfg.close()
    finally:
        app.removeEventFilter(spy)


def test_smart_folder_auto_find_exe_and_add_game_dialog(tmp_path):
    """Verify zeXPro-inspired root-folder recursive main EXE auto-discovery & AddGameDialog."""
    from common.add_game_dialog import find_game_exe_candidates, resolve_smart_game_path, AddGameDialog

    game_root = tmp_path / "BlackMythWukong"
    (game_root / "Engine" / "Binaries" / "Win64").mkdir(parents=True)
    (game_root / "b1" / "Binaries" / "Win64").mkdir(parents=True)

    # Create junk/helper exes and the real UE5 Shipping exe + DLSS dll
    (game_root / "unins000.exe").write_bytes(b"MZ" + b"\x00" * (200 * 1024))
    (game_root / "Engine" / "Binaries" / "Win64" / "CrashReportClient.exe").write_bytes(b"MZ" + b"\x00" * (400 * 1024))
    (game_root / "Launcher.exe").write_bytes(b"MZ" + b"\x00" * (1200 * 1024))
    real_exe = game_root / "b1" / "Binaries" / "Win64" / "b1-Win64-Shipping.exe"
    real_exe.write_bytes(b"MZ" + b"\x00" * (2000 * 1024))
    (game_root / "b1" / "Binaries" / "Win64" / "nvngx_dlss.dll").write_bytes(b"DLSS")

    cands = find_game_exe_candidates(str(game_root))
    assert len(cands) >= 1
    assert cands[0]["exe_name"] == "b1-Win64-Shipping.exe"
    assert all("unins000" not in c["exe_name"].lower() for c in cands)
    assert all("crashreport" not in c["exe_name"].lower() for c in cands)
    assert "UE Shipping" in cands[0]["tags"]
    assert "DLSS" in cands[0]["tags"]

    best, all_cands, gname = resolve_smart_game_path(str(game_root))
    assert best and os.path.samefile(best, real_exe)
    assert gname == "BlackMythWukong"

    dlg = AddGameDialog(is_dark=True, initial_path=str(game_root))
    assert dlg.selected_exe_path and os.path.samefile(dlg.selected_exe_path, real_exe)
    assert dlg.edit_game_name.text() == "BlackMythWukong"
    assert dlg.btn_confirm.isEnabled() is True
    dlg.close()
