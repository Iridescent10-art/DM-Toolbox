# -*- coding: utf-8 -*-
"""
Tests for online model / addon upgrade, Atom+HTML fallback, multi-version switching,
and local PE import across both app2_mfg (多帧生成) and app6_dlss5 (DLSS 5 注入).
"""

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "apps" / "app2_mfg"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from common.addon_updater_core import (
    _parse_expanded_assets_html,
    fetch_github_releases,
    inspect_local_pe_addon,
    is_newer_version,
)
from apps.app2_mfg.core.models import BackendType
from apps.app2_mfg.core.updater import ComponentUpdater
from apps.app6_dlss5.engine.updater import DLSS5ModelUpdater
from apps.app6_dlss5.engine.injector import scan_plugin_source_assets


def _make_fake_pe(payload: bytes) -> bytes:
    """Create a minimal valid MZ+PE header buffer >= 64KB."""
    buf = bytearray(b"MZ" + b"\x00" * 0x3A + (0x80).to_bytes(4, "little"))
    buf.extend(b"\x00" * (0x80 - len(buf)))
    buf.extend(b"PE\x00\x00" + b"\x64\x86" + b"\x00" * 64)
    buf.extend(payload)
    if len(buf) < 64 * 1024:
        buf.extend(b"\x00" * (64 * 1024 - len(buf)))
    return bytes(buf)


class TestOnlineModelUpgrades(unittest.TestCase):
    def test_01_version_comparison_with_prereleases(self):
        self.assertTrue(is_newer_version("lecram-v15.2-dev2", "15.1.0"))
        self.assertFalse(is_newer_version("lecram-v15.1-dev6", "15.1.0"))
        self.assertFalse(is_newer_version("lecram-v14.0-dev4", "15.1.0"))
        self.assertTrue(is_newer_version("v1.7.2", "v1.7.1"))
        self.assertTrue(is_newer_version("0.4.2", "0.4.0"))
        self.assertTrue(is_newer_version("v2.1.0", "1.7.0"))

    def test_02_html_expanded_assets_parser_and_atom_fallback(self):
        sample_html = """
        <ul>
          <li>
            <a href="https://ghfast.top/https://github.com/zexprokk/zexpro-addons/releases/download/lecram-v15.2-dev2/renodx-dlss5-Lecram-v15.2-dev2-Chs.addon64">link</a>
            <span>sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef</span>
            <span>18.3 MB</span>
          </li>
        </ul>
        """
        assets = _parse_expanded_assets_html(sample_html, "zexprokk/zexpro-addons", "lecram-v15.2-dev2")
        self.assertEqual(len(assets), 1)
        self.assertEqual(assets[0]["name"], "renodx-dlss5-Lecram-v15.2-dev2-Chs.addon64")
        self.assertEqual(
            assets[0]["browser_download_url"],
            "https://github.com/zexprokk/zexpro-addons/releases/download/lecram-v15.2-dev2/renodx-dlss5-Lecram-v15.2-dev2-Chs.addon64",
        )
        self.assertEqual(assets[0]["sha256"], "0123456789abcdef" * 4)
        self.assertGreater(assets[0]["size"], 18 * 1024 * 1024)

        sample_atom = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <id>tag:github.com,2008:Repository/1/lecram-v15.2-dev2</id>
            <updated>2026-11-28T10:00:00Z</updated>
            <link href="https://github.com/zexprokk/zexpro-addons/releases/tag/lecram-v15.2-dev2"/>
          </entry>
          <entry>
            <link href="https://github.com/zexprokk/zexpro-addons/releases/tag/mfg-v1.12.0"/>
            <updated>2026-11-27T10:00:00Z</updated>
          </entry>
        </feed>
        """

        def fake_http_get_text(url, timeout=10, headers=None):
            if "api.github.com" in url:
                return False, "", 403, {"x-ratelimit-remaining": "0"}, "HTTP 403: rate limit"
            if url.endswith("releases.atom"):
                return True, sample_atom, 200, {}, ""
            if "expanded_assets/lecram-v15.2-dev2" in url:
                return True, sample_html, 200, {}, ""
            return False, "", 404, {}, "not found"

        with mock.patch("common.addon_updater_core._http_get_text", side_effect=fake_http_get_text):
            ok, rels, err = fetch_github_releases("zexprokk/zexpro-addons", tag_prefix="lecram-v")
        self.assertTrue(ok, err)
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0]["tag_name"], "lecram-v15.2-dev2")
        self.assertEqual(rels[0]["source"], "html-atom")

    def test_03_inspect_local_pe_addon_real_assets(self):
        sf = ROOT_DIR / "apps/app6_dlss5/assets/renodx-dlss.addon64"
        if sf.exists():
            info = inspect_local_pe_addon(sf)
            self.assertTrue(info["ok"])
            self.assertEqual(info["channel"], "shortfuse")

        lec = ROOT_DIR / "apps/app6_dlss5/assets/lecram_v151/dlss5-nr.addon64"
        if lec.exists():
            info = inspect_local_pe_addon(lec)
            self.assertTrue(info["ok"])
            self.assertEqual(info["channel"], "lecram")

        dash = ROOT_DIR / "apps/app2_mfg/embedded_components/dashdogy/v1.7.2/MFGUnlocker.dll"
        if dash.exists():
            info = inspect_local_pe_addon(dash)
            self.assertTrue(info["ok"])
            self.assertEqual(info["channel"], "dashdogy")

        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.addon64"
            bad.write_bytes(b"NOT_A_PE" * 10000)
            info = inspect_local_pe_addon(bad)
            self.assertFalse(info["ok"])

    def test_04_app2_dlssg_sm86_download_and_version_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            updater = ComponentUpdater(cache_dir=tmp)
            updater._find_embedded_dir = lambda: None

            # Create fake dlssg_for_sm86 zip release
            zip_bytes_path = Path(tmp) / "src_dlssg.zip"
            with zipfile.ZipFile(zip_bytes_path, "w") as zf:
                zf.writestr("dlssg-0.4.9/version.dll", _make_fake_pe(b"dlssg_sm86"))
                zf.writestr("dlssg-0.4.9/dlssg_sm86.ini", "[FrameGeneration]\nMaxGeneratedFrames=2\n")
                zf.writestr("dlssg-0.4.9/dlssg_sm86/backend/sm86_backend.dll", _make_fake_pe(b"sm86"))
                zf.writestr("dlssg-0.4.9/dlssg_sm86/kernels/fg_kernels.dll", _make_fake_pe(b"fg"))
                zf.writestr("dlssg-0.4.9/dlssg_sm86/runtime/nvngx_dlssg.dll", _make_fake_pe(b"dlssg"))

            import apps.app2_mfg.core.updater as upd_mod
            orig_dl = upd_mod.download_file
            try:
                def fake_dl(url, dest, mirror_prefix=None, timeout=30, progress_cb=None):
                    Path(dest).parent.mkdir(parents=True, exist_ok=True)
                    Path(dest).write_bytes(zip_bytes_path.read_bytes())
                    return True, ""

                upd_mod.download_file = fake_dl
                ok, msg = updater.download_and_cache(
                    BackendType.DLSSG_SM86,
                    {
                        "tag_name": "0.4.9",
                        "assets": [{"name": "dlssg-release-0.4.9-x64.zip", "browser_download_url": "https://example.com/a.zip"}],
                    },
                )
                self.assertTrue(ok, msg)
                cached_dir = updater.get_latest_cached_dir(BackendType.DLSSG_SM86)
                self.assertIsNotNone(cached_dir)
                self.assertIn("0.4.9", cached_dir)
                self.assertTrue((Path(cached_dir) / "version.dll").exists())

                # Import local MFGUnlocker.dll
                local_dll = Path(tmp) / "MFGUnlocker.dll"
                local_dll.write_bytes(_make_fake_pe(b"MFGUnlocker build=v1.7.9"))
                ok_imp, msg_imp = updater.import_local_component(BackendType.STANDALONE, str(local_dll))
                self.assertTrue(ok_imp, msg_imp)
                versions_info = updater.get_cached_versions(BackendType.STANDALONE)
                self.assertTrue(str(versions_info["active_tag"]).startswith("local-"))
            finally:
                upd_mod.download_file = orig_dl

    def test_05_app6_dlss5_updater_overrides_and_restore_builtin(self):
        with tempfile.TemporaryDirectory() as tmp:
            upd = DLSS5ModelUpdater(cache_dir=tmp)
            self.assertIsNone(upd.get_active_override("MODE_B"))

            # Simulate downloading Lecram v15.2-dev2 addon64
            fake_addon = Path(tmp) / "src_lecram.addon64"
            fake_addon.write_bytes(_make_fake_pe(b"DLSS5-NR Lecram build=v15.2-dev2"))

            def fake_dl_resilient(url, dest_path, mirror_prefix=None, expected_sha256="", timeout=60, progress_cb=None):
                Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
                Path(dest_path).write_bytes(fake_addon.read_bytes())
                return True, ""

            with mock.patch("apps.app6_dlss5.engine.updater.download_file_resilient", side_effect=fake_dl_resilient):
                ok, msg = upd.download_and_activate(
                    "MODE_B",
                    {
                        "tag_name": "lecram-v15.2-dev2",
                        "version": "15.2-dev2",
                        "file": "renodx-dlss5-Lecram-v15.2-dev2-Chs.addon64",
                        "url": "https://example.com/lecram.addon64",
                    },
                )
            self.assertTrue(ok, msg)
            ov = upd.get_active_override("MODE_B")
            self.assertIsNotNone(ov)
            self.assertEqual(ov["tag"], "lecram-v15.2-dev2")

            # Verify scan_plugin_source_assets picks up the override when DLSS5ModelUpdater is used
            with mock.patch("apps.app6_dlss5.engine.updater.DLSS5ModelUpdater", return_value=upd):
                assets = scan_plugin_source_assets(mode="MODE_B")
            self.assertEqual(assets["mode_b_version"], "lecram-v15.2-dev2")
            self.assertTrue(assets["mode_b_path"].endswith("renodx-dlss5-Lecram-v15.2-dev2-Chs.addon64"))

            # Test MODE_A shortfuse_standalone clears SF PLUS panel/proxy
            fake_sf_zip = Path(tmp) / "sf.zip"
            with zipfile.ZipFile(fake_sf_zip, "w") as zf:
                zf.writestr("renodx-dlss.addon64", _make_fake_pe(b"RenoDX DLSS ShortFuse"))

            def fake_dl_sf(url, dest_path, mirror_prefix=None, expected_sha256="", timeout=60, progress_cb=None):
                Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
                Path(dest_path).write_bytes(fake_sf_zip.read_bytes())
                return True, ""

            with mock.patch("apps.app6_dlss5.engine.updater.download_file_resilient", side_effect=fake_dl_sf):
                ok_a, msg_a = upd.download_and_activate(
                    "MODE_A",
                    {
                        "tag_name": "renodx-dlss-SF-26.1101.0001",
                        "version": "26.1101.0001",
                        "file": "renodx-dlss_SF_26.1101.0001.zip",
                        "url": "https://example.com/sf.zip",
                    },
                )
            self.assertTrue(ok_a, msg_a)
            with mock.patch("apps.app6_dlss5.engine.updater.DLSS5ModelUpdater", return_value=upd):
                assets_a = scan_plugin_source_assets(mode="MODE_A")
            self.assertEqual(assets_a["mode_a_version"], "renodx-dlss-SF-26.1101.0001")
            self.assertIsNone(assets_a["mode_a_panel_path"])
            self.assertIsNone(assets_a["nr_proxy_path"])

            # Cross-channel rejection when importing MFGUnlocker into DLSS 5
            mfg_dll = Path(tmp) / "MFGUnlocker.dll"
            mfg_dll.write_bytes(_make_fake_pe(b"MFGUnlocker"))
            ok_bad, _ch_bad, msg_bad = upd.import_local_file(mfg_dll)
            self.assertFalse(ok_bad)
            self.assertIn("app2_mfg", msg_bad)

            # Switch back to builtin
            ok_sw, _ = upd.set_active_version("MODE_B", "builtin")
            self.assertTrue(ok_sw)
            self.assertIsNone(upd.get_active_override("MODE_B"))

    def test_06_gui_widgets_smoke(self):
        from PySide6.QtWidgets import QApplication
        from apps.app2_mfg.gui_qt import ModernMFGGUI
        from apps.app6_dlss5.app import DLSS5MainWindow

        app = QApplication.instance() or QApplication([])

        w2 = ModernMFGGUI()
        try:
            self.assertEqual(set(w2._component_ui_rows.keys()), {"dashdogy", "optiscaler", "dlssg_sm86", "mavismmg", "rhi"})
        finally:
            w2.close()

        w6 = DLSS5MainWindow()
        try:
            for attr in ("combo_mirror", "combo_addon_version", "combo_nr50_version",
                         "btn_check_addon_upd", "btn_apply_addon_upd", "btn_import_local_addon",
                         "btn_reset_builtin_cache"):
                self.assertTrue(hasattr(w6, attr), f"Missing widget: {attr}")
            w6.rb_40.setChecked(True)
            w6._refresh_nr50_version_combo()
            self.assertEqual(w6._current_nr_channel(), "NR_RTX20_30_40")
            self.assertIn("20/30/40", w6.lbl_nr_upd_title.text())
            w6.rb_50.setChecked(True)
            w6._refresh_nr50_version_combo()
            self.assertEqual(w6._current_nr_channel(), "NR_RTX50")
            self.assertIn("RTX 50", w6.lbl_nr_upd_title.text())
            for attr in ("lecram_fg_frame", "chk_lecram_builtin_fg", "btn_prepare_lecram_fg_rt",
                         "card_patches", "combo_refw_game", "btn_refw_install", "btn_patch_gta5",
                         "btn_patch_ace", "btn_patch_fh6"):
                self.assertTrue(hasattr(w6, attr), f"Missing patch/FG widget: {attr}")
        finally:
            w6.close()

    def test_08_lecram_fg_runtime_and_mutual_exclusion(self):
        from apps.app6_dlss5.engine.updater import check_lecram_fg_runtime_status, ensure_lecram_fg_runtime, LECRAM_STREAMLINE_DLLS
        from apps.app6_dlss5.engine.injector import DLSS5Injector

        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp) / "DLSS5-NR" / "runtime"
            st0 = check_lecram_fg_runtime_status(rt)
            self.assertEqual(len(st0["missing_streamline"]), len(LECRAM_STREAMLINE_DLLS))

            # Build fake zips for Streamline, DLSS-G, and DLSS
            def make_zip(names):
                zp = Path(tmp) / (names[0] + ".zip")
                with zipfile.ZipFile(zp, "w") as zf:
                    for n in names:
                        zf.writestr(f"pkg/{n}", _make_fake_pe(n.encode("ascii")))
                return zp.read_bytes()

            z_sl = make_zip(["sl.interposer.dll", "sl.common.dll", "sl.dlss_g.dll", "sl.reflex.dll", "sl.pcl.dll"])
            z_fg = make_zip(["nvngx_dlssg.dll"])
            z_sr = make_zip(["nvngx_dlss.dll"])

            def fake_dl(url, dest_path, mirror_prefix=None, expected_sha256="", timeout=60, progress_cb=None):
                Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
                if "streamline" in url:
                    Path(dest_path).write_bytes(z_sl)
                elif "dlssg" in url:
                    Path(dest_path).write_bytes(z_fg)
                else:
                    Path(dest_path).write_bytes(z_sr)
                return True, ""

            with mock.patch("apps.app6_dlss5.engine.updater.download_file_resilient", side_effect=fake_dl):
                ok_rt, msg_rt = ensure_lecram_fg_runtime(runtime_root=rt)
            self.assertTrue(ok_rt, msg_rt)
            st1 = check_lecram_fg_runtime_status(rt)
            self.assertTrue(st1["ready"])

            # Verify Lecram MODE_B inject enables NRFrameGen=1 when no external MFG is present,
            # and disables NRFrameGen=0 when external MFG (e.g. RTXMFG-UI.ini) IS present!
            game1 = Path(tmp) / "game_lecram_fg"
            game1.mkdir()
            (game1 / "game.exe").write_bytes(_make_fake_pe(b""))
            ok1, m1 = DLSS5Injector.inject(str(game1), mode="MODE_B", arch_choice="rtx20_30_40", lecram_builtin_fg=True)
            self.assertTrue(ok1, m1)
            ini1 = (game1 / "ReShade.ini").read_text(encoding="utf-8")
            self.assertIn("NRFrameGen=1", ini1)
            self.assertTrue((game1 / "dlss5-nr-host" / "nr-host64.exe").is_file())

            game2 = Path(tmp) / "game_with_mfg"
            game2.mkdir()
            (game2 / "game.exe").write_bytes(_make_fake_pe(b""))
            (game2 / "RTXMFG-UI.ini").write_text("[General]\nMultiplier=3\n", encoding="utf-8")
            ok2, m2 = DLSS5Injector.inject(str(game2), mode="MODE_B", arch_choice="rtx20_30_40", lecram_builtin_fg=True)
            self.assertTrue(ok2, m2)
            ini2 = (game2 / "ReShade.ini").read_text(encoding="utf-8")
            self.assertIn("NRFrameGen=0", ini2)

    def test_09_reframework_and_file_patches_lifecycle(self):
        from apps.app6_dlss5.engine.patches import (
            detect_re_engine_game, install_reframework, uninstall_reframework, get_reframework_status,
            install_file_patch, uninstall_file_patch, get_file_patch_status,
        )

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp) / "re4_dir"
            td.mkdir()
            (td / "re4.exe").write_bytes(_make_fake_pe(b""))
            (td / "re_chunk_000.pak").write_bytes(b"PAK")
            (td / "dinput8.dll").write_bytes(b"ORIG_DINPUT8")

            det = detect_re_engine_game(td, "re4.exe")
            self.assertTrue(det["is_re_engine"])
            self.assertEqual(det["game_id"], "RE4")

            # Mock REFramework zip download
            refw_zip = Path(tmp) / "RE4.zip"
            with zipfile.ZipFile(refw_zip, "w") as zf:
                zf.writestr("dinput8.dll", _make_fake_pe(b"REFramework") + b"\x00" * (1100 * 1024))

            def fake_refw_dl(url, dest_path, mirror_prefix=None, expected_sha256="", timeout=60, progress_cb=None):
                Path(dest_path).parent.mkdir(parents=True, exist_ok=True)
                Path(dest_path).write_bytes(refw_zip.read_bytes())
                return True, ""

            with mock.patch("apps.app6_dlss5.engine.patches._resolve_reframework_cache_dll", return_value=None), \
                 mock.patch("apps.app6_dlss5.engine.patches.download_file_resilient", side_effect=fake_refw_dl):
                ok_i, msg_i = install_reframework(td, "RE4")
            self.assertTrue(ok_i, msg_i)
            self.assertTrue(get_reframework_status(td)["installed"])

            ok_u, msg_u = uninstall_reframework(td)
            self.assertTrue(ok_u, msg_u)
            self.assertFalse(get_reframework_status(td)["installed"])
            self.assertEqual((td / "dinput8.dll").read_bytes(), b"ORIG_DINPUT8")

            # GTA5 red-text & FH6 crash patches
            for pid, check_fn in (("gta5-reshade-redtext", "DirectStorageFix.asi"), ("fh6-reshade-crash", "version_rne.dll")):
                ok_p, msg_p = install_file_patch(td, pid)
                self.assertTrue(ok_p, msg_p)
                self.assertTrue(get_file_patch_status(td, pid))
                self.assertTrue((td / check_fn).is_file())
                ok_pu, msg_pu = uninstall_file_patch(td, pid)
                self.assertTrue(ok_pu, msg_pu)
                self.assertFalse(get_file_patch_status(td, pid))
                self.assertFalse((td / check_fn).is_file())

    def test_07_nr_channel_splits_rtx50_vs_rtx20_30_40_tags(self):
        fake_rels = [
            {
                "tag_name": "dlssnr-310.9.16-nvidia",
                "version": "310.9.16",
                "published_at": "2026-11-01T00:00:00Z",
                "body": "",
                "assets": [{"name": "nvngx_dlssnr_310.9.16-nvidia.zip", "browser_download_url": "https://example.com/50.zip", "size": 100, "sha256": ""}],
            },
            {
                "tag_name": "dlssnr-310.9.16",
                "version": "310.9.16",
                "published_at": "2026-11-01T00:00:00Z",
                "body": "",
                "assets": [{"name": "nvngx_dlssnr_310.9.16.zip", "browser_download_url": "https://example.com/40.zip", "size": 100, "sha256": ""}],
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            upd = DLSS5ModelUpdater(cache_dir=tmp)
            with mock.patch("apps.app6_dlss5.engine.updater.fetch_github_releases", return_value=(True, fake_rels, "")):
                ok50, rels50, _ = upd.fetch_available_releases("NR_RTX50")
                ok40, rels40, _ = upd.fetch_available_releases("NR_RTX20_30_40")
            self.assertTrue(ok50 and ok40)
            self.assertEqual([r["tag_name"] for r in rels50], ["dlssnr-310.9.16-nvidia"])
            self.assertEqual([r["tag_name"] for r in rels40], ["dlssnr-310.9.16"])


if __name__ == "__main__":
    unittest.main()
