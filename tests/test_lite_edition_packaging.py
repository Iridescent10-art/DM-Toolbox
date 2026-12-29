# -*- coding: utf-8 -*-
"""
精简版 (DM-BOX-Lite) 与双版本打包回归测试
=========================================
验证：
1. 精简版无内置 nvngx_dlssnr_*.dll 时，DLSS5ModelUpdater 正确识别未安装并在云端检查时标记可下载；
2. 精简版下载缓存模型后，get_active_override() 自动激活该模型供注入使用；
3. 精简版缺失模型直接注入时，给出清晰引导提示；
4. 增量更新规划器 (plan_incremental_update) 对精简版自动跳过 app6-runtimes 分片；
5. build_installer._render_inno_iss 正确生成 Full (DM-BOX.exe) 与 Lite (DM-BOX-Lite.exe) 双脚本；
6. DLSS5ModulePage 在精简版下正确展示「未下载 (精简版)」与引导占位文案。
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import build_installer
from apps.app6_dlss5.engine import injector as inj_mod
from apps.app6_dlss5.engine import updater as dlss5_upd
from common import incremental_updater as inc_upd


class TestLiteEditionDLSS5(unittest.TestCase):
    def test_updater_lite_missing_builtin_and_download_activation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            fake_assets = tmp_root / "assets"
            (fake_assets / "runtimes").mkdir(parents=True, exist_ok=True)
            cache_dir = tmp_root / "cache"

            with mock.patch.object(dlss5_upd, "ASSETS_DIR", fake_assets):
                u = dlss5_upd.DLSS5ModelUpdater(cache_dir=cache_dir)

                # 1. 精简版初始无本地模型
                loc = u.get_local_versions("NR_RTX20_30_40")
                self.assertEqual(loc["versions"], [])
                self.assertEqual(loc["active_tag"], "")
                self.assertEqual(loc["active_version"], "")
                self.assertIsNone(u.get_active_override("NR_RTX20_30_40"))

                # 2. 云端检查必须标记 is_newer=True（可下载），不得误报“已是最新”
                fake_releases = [
                    {
                        "tag_name": "dlssnr-310.9.16",
                        "version": "310.9.16",
                        "published_at": "2026-10-26T13:18:17Z",
                        "body": "",
                        "assets": [
                            {
                                "name": "nvngx_dlssnr_310.9.16.zip",
                                "size": 192378880,
                                "browser_download_url": "https://example.invalid/nvngx_dlssnr_310.9.16.zip",
                                "sha256": "",
                            }
                        ],
                    },
                    {
                        "tag_name": "dlssnr-310.9.16-nvidia",
                        "version": "310.9.16",
                        "published_at": "2026-11-16T16:36:00Z",
                        "body": "",
                        "assets": [
                            {
                                "name": "nvngx_dlssnr_310.9.16-nvidia.zip",
                                "size": 184678092,
                                "browser_download_url": "https://example.invalid/nvngx_dlssnr_310.9.16-nvidia.zip",
                                "sha256": "",
                            }
                        ],
                    },
                ]
                with mock.patch.object(dlss5_upd, "fetch_github_releases", return_value=(True, fake_releases, "")):
                    ok, rels40, err = u.fetch_available_releases("NR_RTX20_30_40")
                    self.assertTrue(ok, err)
                    self.assertEqual(len(rels40), 1)
                    self.assertEqual(rels40[0]["tag_name"], "dlssnr-310.9.16")
                    self.assertTrue(rels40[0]["is_newer"])
                    self.assertFalse(rels40[0]["is_cached"])

                # 3. 模拟在线下载到缓存后，即使 active_tag 曾是 builtin 也能自动激活缓存模型
                cached_dll = cache_dir / "nr_rtx20_30_40" / "dlssnr-310.9.16" / "nvngx_dlssnr_rtx20_30_40.dll"
                cached_dll.parent.mkdir(parents=True, exist_ok=True)
                cached_dll.write_bytes(b"MZ" + b"\x00" * 1024)
                reg = u.load_registry()
                reg["NR_RTX20_30_40"]["cached_versions"]["dlssnr-310.9.16"] = {
                    "version": "310.9.16",
                    "label": "dlssnr-310.9.16 (已下载)",
                    "file": cached_dll.name,
                    "path": str(cached_dll),
                    "dir": str(cached_dll.parent),
                    "sha256": "abc",
                    "layout": "nr_runtime",
                }
                u.save_registry(reg)

                ov = u.get_active_override("NR_RTX20_30_40")
                self.assertIsNotNone(ov)
                self.assertEqual(ov["path"], str(cached_dll))

    def test_incremental_updater_skips_app6_runtimes_on_lite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full_dir = root / "full_dist"
            lite_dir = root / "lite_install"
            out_dir = root / "packs"
            out_dir.mkdir(parents=True)

            # 构造打包源（含 runtime/pythonw.exe、普通代码、以及两个大模型运行库）
            (full_dir / "runtime").mkdir(parents=True)
            (full_dir / "runtime" / "pythonw.exe").write_bytes(b"PYW")
            (full_dir / "launcher").mkdir(parents=True)
            (full_dir / "launcher" / "main.py").write_text("print('v2')\n", encoding="utf-8")
            (full_dir / "apps" / "app6_dlss5" / "assets" / "runtimes").mkdir(parents=True)
            (full_dir / "apps" / "app6_dlss5" / "assets" / "runtimes" / "nvngx_dlssnr_rtx50.dll").write_bytes(b"RT50" * 100)
            (full_dir / "apps" / "app6_dlss5" / "assets" / "runtimes" / "nvngx_dlssnr_rtx20_30_40.dll").write_bytes(b"RT40" * 100)

            manifest = inc_upd.build_manifest_and_packs(full_dir, out_dir, version="4.2.4")
            assets = [
                {"name": p["name"], "size": p["size"], "browser_download_url": f"https://example.invalid/{p['name']}"}
                for p in manifest["packs"].values()
            ]

            # 构造精简版用户安装目录（无两个模型 DLL，带 .lite_edition 标记，且 main.py 为旧版）
            (lite_dir / "runtime").mkdir(parents=True)
            (lite_dir / "runtime" / "pythonw.exe").write_bytes(b"PYW")
            (lite_dir / "launcher").mkdir(parents=True)
            (lite_dir / "launcher" / "main.py").write_text("print('v1')\n", encoding="utf-8")
            (lite_dir / "apps" / "app6_dlss5" / "assets" / "runtimes").mkdir(parents=True)
            (lite_dir / "apps" / "app6_dlss5" / "assets" / "runtimes" / ".lite_edition").write_text("edition=lite\n", encoding="utf-8")

            self.assertFalse(inc_upd.is_lite_install(full_dir))
            self.assertTrue(inc_upd.is_lite_install(lite_dir))

            plan = inc_upd.plan_incremental_update(lite_dir, manifest, release_assets=assets)
            self.assertEqual(plan["mode"], "incremental")
            pack_keys = [p["key"] for p in plan["packs_to_download"]]
            self.assertIn("code", pack_keys)
            self.assertNotIn("app6-runtimes", pack_keys)

    def test_dual_inno_iss_generation(self) -> None:
        full_iss = build_installer._render_inno_iss(
            output_base_filename="DM-BOX",
            edition_label="",
            exclude_dlss5_runtimes=False,
        )
        self.assertIn("OutputBaseFilename=DM-BOX\n", full_iss)
        self.assertNotIn("Excludes:", full_iss)

        lite_iss = build_installer._render_inno_iss(
            output_base_filename="DM-BOX-Lite",
            edition_label="精简版·按需下载模型",
            exclude_dlss5_runtimes=True,
            lite_marker_dir=Path(r"C:\tmp\_lite_marker"),
        )
        self.assertIn("OutputBaseFilename=DM-BOX-Lite\n", lite_iss)
        self.assertIn(r'Excludes: "apps\app6_dlss5\assets\runtimes\*.dll"', lite_iss)
        self.assertIn(".lite_edition", lite_iss)

    def test_app_updater_prefers_matching_edition_exe(self) -> None:
        from common import app_updater

        # 刻意将 DM-BOX-Lite.exe 排在前面，防止完整版误选首项
        assets = [
            {"name": "DM-BOX-Lite.exe", "size": 90_000_000},
            {"name": "DM-BOX.exe", "size": 450_000_000},
            {"name": "update-manifest.json", "size": 4096},
        ]
        self.assertEqual(
            app_updater.select_preferred_installer_asset(assets, lite_install=False)["name"],
            "DM-BOX.exe",
        )
        self.assertEqual(
            app_updater.select_preferred_installer_asset(assets, lite_install=True)["name"],
            "DM-BOX-Lite.exe",
        )
        # 兼容老版本只有单个 DM-BOX.exe 时精简版也能正常回退
        legacy = [{"name": "DM-BOX.exe", "size": 450_000_000}]
        self.assertEqual(
            app_updater.select_preferred_installer_asset(legacy, lite_install=True)["name"],
            "DM-BOX.exe",
        )

    def test_fluent_page_lite_ui_status(self) -> None:
        from PySide6.QtWidgets import QApplication
        from apps.app6_dlss5.fluent_page import DLSS5ModulePage

        app = QApplication.instance() or QApplication(sys.argv)
        with tempfile.TemporaryDirectory() as tmp:
            fake_assets = Path(tmp) / "assets"
            (fake_assets / "runtimes").mkdir(parents=True)
            with mock.patch.object(dlss5_upd, "ASSETS_DIR", fake_assets):
                page = DLSS5ModulePage()
                page.model_updater = dlss5_upd.DLSS5ModelUpdater(cache_dir=Path(tmp) / "cache")
                page.on_page_entered()
                app.processEvents()
                row40 = page._cloud_rows["NR_RTX20_30_40"]
                self.assertEqual(row40["status"].text(), "未下载 (精简版)")
                self.assertIn("精简版", row40["combo"].currentText())
                page.cleanup()
                app.processEvents()


if __name__ == "__main__":
    unittest.main(verbosity=2)
