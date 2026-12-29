# -*- coding: utf-8 -*-
"""
App 8 (显卡显存分配助手 - app8_gpupref) 端到端自动化回归测试
=============================================================
覆盖：
1. 注册表偏好无损解析与读写（保留 AutoHDREnable / AppStatus、Win32 与 UWP AUMID 兼容）
2. 基准快照与 JSON 备份/恢复（含新旧格式兼容与 delete_missing 安全清理）
3. 双显卡角色识别（过滤虚拟屏 ROOT\\DISPLAY 与软件渲染器，正确区分 AMD/Intel 核显与独显）
4. AI / 3D 游戏 / 系统核心防误伤分类、多进程聚合与“待重启生效”诊断
5. 一键重启安全守卫（严禁重启系统核心进程）
6. 本机只读硬件探测与开始菜单/UWP 扫描实测
7. QFluentWidgets 离屏 UI 渲染、4 页切换、过滤搜索、刷新保选区、明暗主题切换与清理
"""

from __future__ import annotations

import json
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

from PySide6.QtWidgets import QApplication
from qfluentwidgets import Theme, setTheme

from apps.app7_gputaskman.engine.dxgi import Adapter, VENDOR_AMD, VENDOR_INTEL, VENDOR_NVIDIA
from apps.app8_gpupref.app import GpuPrefStandaloneWindow
from apps.app8_gpupref.core import app_discovery as disc
from apps.app8_gpupref.core import gpu_probe as probe_mod
from apps.app8_gpupref.core import process_control as pctrl
from apps.app8_gpupref.core import registry_prefs as reg
from apps.app8_gpupref.fluent_page import GpuPrefPage, ROLE_IDENTIFIER

_APP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _APP
    inst = QApplication.instance()
    if inst is None:
        _APP = QApplication(sys.argv)
        return _APP
    return inst


class TestRegistryPrefs(unittest.TestCase):
    def test_lossless_update_and_parse(self) -> None:
        self.assertEqual(reg.parse_gpu_pref("GpuPreference=1;AutoHDREnable=2097;"), 1)
        self.assertIsNone(reg.parse_gpu_pref("AppStatus=0;AutoHDREnable=2097;"))

        # 添加 GpuPreference 时必须保留 AutoHDREnable 和 AppStatus
        updated = reg.update_gpu_pref_string("AppStatus=0;AutoHDREnable=2097;", 1)
        self.assertEqual(updated, "GpuPreference=1;AppStatus=0;AutoHDREnable=2097;")

        # 覆盖 GpuPreference 时不得重复且保留其余字段
        updated2 = reg.update_gpu_pref_string(updated, 2)
        self.assertEqual(updated2, "GpuPreference=2;AppStatus=0;AutoHDREnable=2097;")

        # 恢复默认时保留 AutoHDREnable，若无其余字段则返回空串
        cleared_keep = reg.update_gpu_pref_string(updated2, None)
        self.assertEqual(cleared_keep, "AppStatus=0;AutoHDREnable=2097;")
        self.assertEqual(reg.update_gpu_pref_string("GpuPreference=1;", None), "")

    def test_uwp_and_path_normalization(self) -> None:
        self.assertTrue(reg.is_uwp_key("OpenAI.Codex_2p2nqsd0c76g0!App"))
        self.assertFalse(reg.is_uwp_key(r"C:\Program Files\Chrome\chrome.exe"))
        self.assertEqual(
            reg.normalize_identifier("C:/game/yysls/yysls.exe"),
            r"C:\game\yysls\yysls.exe",
        )
        self.assertEqual(
            reg.normalize_identifier("OpenAI.Codex_2p2nqsd0c76g0!App"),
            "OpenAI.Codex_2p2nqsd0c76g0!App",
        )

    def test_isolated_registry_roundtrip_and_snapshot(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows only")
        import winreg

        test_reg = r"Software\DMToolbox_Test_App8_GpuPref_Unit"
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_reg)
        except OSError:
            pass

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            try:
                # 预埋带 AutoHDR 的条目
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, test_reg, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.SetValueEx(k, r"C:\Games\demo.exe", 0, winreg.REG_SZ, "AppStatus=0;AutoHDREnable=2097;")

                meta = reg.ensure_baseline_snapshot(reg_path=test_reg, storage_dir=tmp_dir)
                self.assertTrue(meta.exists)
                self.assertEqual(meta.rule_count, 1)

                # 写入 Win32 与 UWP 核显规则
                reg.set_gpu_preference(r"C:\Apps\chrome.exe", reg.PREF_IGPU, reg_path=test_reg)
                reg.set_gpu_preference("OpenAI.Codex_2p2nqsd0c76g0!App", reg.PREF_IGPU, reg_path=test_reg)
                reg.set_gpu_preference(r"C:\Games\demo.exe", reg.PREF_DGPU, reg_path=test_reg)

                cur = reg.read_all_gpu_prefs(test_reg)
                self.assertEqual(reg.lookup_pref(cur, r"c:/apps/chrome.exe"), 1)
                self.assertEqual(reg.lookup_pref(cur, "OpenAI.Codex_2p2nqsd0c76g0!App"), 1)
                self.assertIn("AutoHDREnable=2097", cur[r"C:\Games\demo.exe"])

                # 导出并验证恢复
                backup_file = tmp_dir / "backup.json"
                exported_cnt = reg.export_prefs_to_json(backup_file, reg_path=test_reg)
                self.assertEqual(exported_cnt, 3)

                # 回滚到基准快照：新增的两个应清除，demo.exe 的 AutoHDR 应完好无损
                written, cleared = reg.restore_baseline_snapshot(reg_path=test_reg, storage_dir=tmp_dir)
                self.assertEqual(written, 1)
                self.assertEqual(cleared, 2)
                after = reg.read_all_gpu_prefs(test_reg)
                self.assertNotIn(r"C:\Apps\chrome.exe", after)
                self.assertNotIn("OpenAI.Codex_2p2nqsd0c76g0!App", after)
                self.assertEqual(after.get(r"C:\Games\demo.exe"), "AppStatus=0;AutoHDREnable=2097;")

                # 再导入备份 JSON 恢复 3 条
                w2, _ = reg.import_prefs_from_json(backup_file, reg_path=test_reg)
                self.assertEqual(w2, 3)
                restored = reg.read_all_gpu_prefs(test_reg)
                self.assertEqual(reg.lookup_pref(restored, r"C:\Apps\chrome.exe"), 1)
            finally:
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_reg)
                except OSError:
                    pass


class TestGpuRolesAndClassification(unittest.TestCase):
    def test_classify_dual_gpu_filters_virtual_displays(self) -> None:
        adapters = [
            Adapter(luid=0x10C2F, name="NVIDIA GeForce RTX 4070", vendor_id=VENDOR_NVIDIA, dedicated_vram=12 << 30, shared_system=16 << 30, software=False),
            Adapter(luid=0x13604, name="AMD Radeon(TM) Graphics", vendor_id=VENDOR_AMD, dedicated_vram=486 << 20, shared_system=16 << 30, software=False),
            Adapter(luid=0x268E9, name="Zako Display Adapter", vendor_id=VENDOR_NVIDIA, dedicated_vram=12 << 30, shared_system=16 << 30, software=False, device_instance_id=r"ROOT\DISPLAY\0001"),
            Adapter(luid=0x20715, name="GameViewer Virtual Display Adapter", vendor_id=VENDOR_AMD, dedicated_vram=486 << 20, shared_system=16 << 30, software=False, device_instance_id=r"ROOT\DISPLAY\0000"),
            Adapter(luid=0x14DA3, name="Microsoft Basic Render Driver", vendor_id=0x1414, dedicated_vram=0, shared_system=16 << 30, software=True),
        ]
        physical = probe_mod.filter_physical_adapters(adapters)
        self.assertEqual(len(physical), 2)
        self.assertTrue(probe_mod.is_integrated_adapter(adapters[1]))
        self.assertFalse(probe_mod.is_integrated_adapter(adapters[0]))

        # 使用 IDXGIFactory6 返回的 LUID
        dgpu, igpu = probe_mod.classify_gpu_roles(adapters, min_power_luid=0x13604, high_perf_luid=0x10C2F)
        self.assertIsNotNone(dgpu)
        self.assertIsNotNone(igpu)
        self.assertEqual(dgpu.luid, 0x10C2F)
        self.assertEqual(igpu.luid, 0x13604)

        # 不传 LUID 时启发式兜底也应一致
        dgpu2, igpu2 = probe_mod.classify_gpu_roles(adapters)
        self.assertEqual(dgpu2.luid, 0x10C2F)
        self.assertEqual(igpu2.luid, 0x13604)

    def test_ai_game_system_protection_and_diagnosis(self) -> None:
        # AI 引擎保护
        cat, prot, _ = disc.classify_process("basalt.exe", r"C:\Users\u\Desktop\basalt\bin\basalt.exe")
        self.assertEqual((cat, prot), ("ai", True))

        cat, prot, _ = disc.classify_process("python.exe", r"C:\ComfyUI\python.exe", runtimes=["CUDA", "PyTorch"])
        self.assertEqual((cat, prot), ("ai", True))

        # 游戏保护 vs Steam UI 放行
        cat, prot, _ = disc.classify_process("cs2.exe", r"C:\game\steam\steamapps\common\Counter-Strike\cs2.exe")
        self.assertEqual((cat, prot), ("game", True))

        cat, prot, _ = disc.classify_process("steamwebhelper.exe", r"C:\game\steam\bin\cef\cef.win64\steamwebhelper.exe")
        self.assertEqual((cat, prot), ("everyday", False))

        # 系统进程锁定
        cat, prot, _ = disc.classify_process("dwm.exe", r"C:\Windows\System32\dwm.exe")
        self.assertEqual((cat, prot), ("system", True))

        # 诊断聚合 + 待重启生效检测 + 已迁核显的 WDDM 混合输出不误报
        raw = [
            probe_mod.RawProcGpuUsage(pid=101, name="chrome.exe", kind="browser", exe_path=r"C:\Apps\chrome.exe", dgpu_vram_mb=180.0),
            probe_mod.RawProcGpuUsage(pid=102, name="chrome.exe", kind="browser", exe_path=r"C:\Apps\chrome.exe", dgpu_vram_mb=120.0),
            probe_mod.RawProcGpuUsage(pid=103, name="Antigravity.exe", kind="app", exe_path=r"C:\Apps\Antigravity.exe", dgpu_vram_mb=35.0, igpu_vram_mb=429.0),
            probe_mod.RawProcGpuUsage(pid=104, name="Weixin.exe", kind="app", exe_path=r"C:\Apps\Weixin.exe", dgpu_vram_mb=22.0, igpu_vram_mb=122.0),
            probe_mod.RawProcGpuUsage(pid=105, name="WeChatAppEx.exe", kind="app", exe_path=r"C:\Apps\WeChatAppEx.exe", dgpu_vram_mb=18.0, igpu_vram_mb=0.0),
            probe_mod.RawProcGpuUsage(pid=201, name="basalt.exe", kind="LLM", runtimes=["CUDA"], exe_path=r"C:\AI\basalt.exe", dgpu_vram_mb=7200.0),
        ]
        prefs = {
            r"C:\Apps\chrome.exe": "GpuPreference=1;",
            r"C:\Apps\Antigravity.exe": "GpuPreference=1;",
            r"C:\Apps\Weixin.exe": "GpuPreference=1;",
        }
        with mock.patch.object(disc, "get_process_aumid", return_value=""):
            diag = disc.diagnose_running_processes(raw, prefs)

        by_name = {d.name: d for d in diag}
        # Chrome: 已设核显但 300MB 仍在独显、0MB 在核显 -> 待重启生效，不重复计入“建议迁移”
        chrome = by_name["chrome.exe"]
        self.assertEqual(len(chrome.pids), 2)
        self.assertAlmostEqual(chrome.dgpu_vram_mb, 300.0)
        self.assertTrue(chrome.needs_restart)
        self.assertFalse(chrome.recommend_offload)

        # Antigravity & Weixin: 核显主渲染 + 独显仅留小块 WDDM 输出缓冲 -> 识别为已生效，绝不误报待重启或待迁移
        for migrated in ("Antigravity.exe", "Weixin.exe"):
            m = by_name[migrated]
            self.assertEqual(m.actual_gpu, "igpu_hybrid")
            self.assertFalse(m.needs_restart)
            self.assertFalse(m.recommend_offload)

        # WeChatAppEx: 未设置且纯独显运行 -> 应提示建议迁移
        wmpf = by_name["WeChatAppEx.exe"]
        self.assertTrue(wmpf.recommend_offload)
        self.assertFalse(wmpf.needs_restart)

        basalt = by_name["basalt.exe"]
        self.assertTrue(basalt.is_protected)
        self.assertFalse(basalt.recommend_offload)

    def test_restart_safety_guards(self) -> None:
        ok, _ = pctrl.is_restart_allowed(r"C:\Windows\System32\dwm.exe")
        self.assertFalse(ok)
        ok, _ = pctrl.is_restart_allowed(r"C:\Windows\explorer.exe")
        self.assertFalse(ok)
        ok, _ = pctrl.is_restart_allowed("Microsoft.Windows.ShellExperienceHost_cw5n1h2txyewy!App")
        self.assertFalse(ok)
        ok, _ = pctrl.is_restart_allowed("OpenAI.Codex_2p2nqsd0c76g0!App")
        self.assertTrue(ok)


class TestLiveHardwareReadOnly(unittest.TestCase):
    def test_live_dual_gpu_probe_and_discovery(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows only")
        probe = probe_mod.DualGpuProbe()
        try:
            tel = probe.sample()
        finally:
            probe.close()
        self.assertTrue(tel.dgpu is not None or tel.igpu is not None)
        self.assertEqual(tel.error, "")

        prefs = reg.read_all_gpu_prefs()
        recs = disc.discover_recommended_apps(prefs)
        self.assertIsInstance(recs, list)
        uwp = disc.discover_uwp_apps(prefs)
        self.assertIsInstance(uwp, list)


class TestFluentUiSmoke(unittest.TestCase):
    def test_window_and_page_interactions(self) -> None:
        app = _ensure_qapp()
        win = GpuPrefStandaloneWindow()
        page: GpuPrefPage = win.page

        # 注入合成双卡遥测与发现数据
        tel = probe_mod.DualGpuTelemetry(
            taken_at=1000.0,
            dgpu=probe_mod.GpuDeviceSummary(
                role="dgpu", name="NVIDIA GeForce RTX 4070", vendor="NVIDIA",
                luid=0x10C2F, vram_total_mb=12282.0, vram_used_mb=2400.0,
                shared_used_mb=120.0, shared_total_mb=16384.0,
                temp_c=41.0, util_gpu=18.0, process_count=5,
            ),
            igpu=probe_mod.GpuDeviceSummary(
                role="igpu", name="AMD Radeon(TM) Graphics", vendor="AMD",
                luid=0x13604, vram_total_mb=486.0, vram_used_mb=200.0,
                shared_used_mb=620.0, shared_total_mb=16384.0, process_count=12,
            ),
            has_dual_gpu=True,
        )
        diagnosed = [
            disc.DiagnosedProcess(
                pid=101, pids=[101, 102], name="chrome.exe", display_name="chrome",
                identifier=r"C:\Apps\chrome.exe", exe_path=r"C:\Apps\chrome.exe",
                category="browser", is_protected=False, reason="浏览器",
                actual_gpu="dgpu", dgpu_vram_mb=420.0, configured_pref=1,
                needs_restart=True, recommend_offload=True,
            ),
            disc.DiagnosedProcess(
                pid=202, pids=[202], name="basalt.exe", display_name="basalt",
                identifier=r"C:\AI\basalt.exe", exe_path=r"C:\AI\basalt.exe",
                category="ai", is_protected=True, reason="AI 推理引擎",
                runtimes=["CUDA"], actual_gpu="dgpu", dgpu_vram_mb=7500.0,
                configured_pref=None, needs_restart=False, recommend_offload=False,
            ),
        ]
        prefs = {
            r"C:\Apps\chrome.exe": "GpuPreference=1;",
            r"C:\Games\yysls.exe": "GpuPreference=2;AutoHDREnable=2097;",
            "OpenAI.Codex_2p2nqsd0c76g0!App": "GpuPreference=1;",
        }
        recs = [
            disc.DiscoveredApp(
                display_name="Google Chrome", group="浏览器", note="高显存占用",
                identifier=r"C:\Apps\chrome.exe", exe_path=r"C:\Apps\chrome.exe",
                configured_pref=1, source="preset",
            )
        ]
        uwps = [
            disc.DiscoveredApp(
                display_name="ChatGPT", group="微软商店 / MSIX", note="OpenAI.Codex",
                identifier="OpenAI.Codex_2p2nqsd0c76g0!App", is_uwp=True,
                configured_pref=1, source="uwp",
            )
        ]

        page._on_telemetry_sampled(tel, diagnosed, prefs)
        page._on_apps_discovered(recs, [], uwps, prefs)
        app.processEvents()

        # 验证实时诊断表与过滤
        self.assertEqual(page.diag_table.rowCount(), 2)
        page.diag_table.selectRow(0)
        # 二次刷新时必须保留用户选中项
        page._on_telemetry_sampled(tel, diagnosed, prefs)
        self.assertEqual(len(page.diag_table.selectionModel().selectedRows()), 1)
        self.assertEqual(
            page.diag_table.item(0, 0).data(ROLE_IDENTIFIER),
            r"C:\Apps\chrome.exe",
        )

        # 过滤：仅看占用独显的日常软件 -> 1 行
        page.diag_filter.setCurrentIndex(1)
        self.assertEqual(page.diag_table.rowCount(), 1)
        # 过滤：受保护的 AI 与 3D 游戏 -> 1 行
        page.diag_filter.setCurrentIndex(3)
        self.assertEqual(page.diag_table.rowCount(), 1)
        self.assertEqual(page.diag_table.item(0, 0).data(ROLE_IDENTIFIER), r"C:\AI\basalt.exe")

        # 切换全部 4 个子页面并校验行数
        page._switch_tab(1)
        self.assertEqual(page.rec_table.rowCount(), 1)
        page._switch_tab(2)
        self.assertEqual(page.uwp_table.rowCount(), 1)
        page._switch_tab(3)
        self.assertEqual(page.rules_table.rowCount(), 3)

        # 明暗主题切换无异常
        setTheme(Theme.DARK)
        app.processEvents()
        setTheme(Theme.LIGHT)
        app.processEvents()

        win.close()
        app.processEvents()


class TestDMBoxIntegration(unittest.TestCase):
    def test_launcher_home_config_and_mainwindow_mount(self) -> None:
        import launcher.main as lm
        from launcher.pages.home_page import HOME_MODULES
        from common import wallpaper_manager

        self.assertTrue(any(m["id"] == "app8_gpupref" for m in lm.APPS_METADATA))
        self.assertEqual(lm.APP_EXACT_TITLES.get("app8_gpupref"), "DM工具箱 - 显卡显存分配助手")
        self.assertTrue(any(spec[0] == "gpupref_page" for spec in lm.MODULE_NAV_SPECS))
        self.assertTrue(any(m["page_id"] == "gpupref_page" for m in HOME_MODULES))
        self.assertEqual(wallpaper_manager.APP_ID_MAPPING.get("app8_gpupref"), "gpu_pref")
        self.assertIn("gpu_pref", wallpaper_manager.SUBAPP_TITLES)

        cfg_src = (ROOT_DIR / "common" / "config_manager.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(cfg_src.count('"app8_gpupref"'), 2)

        # 验证 DMToolboxWindow 真实挂载与懒加载切页
        app = _ensure_qapp()
        win = lm.DMToolboxWindow()
        try:
            self.assertIn("gpupref_page", win.pages)
            self.assertTrue(win.navigate_to("gpupref_page"))
            app.processEvents()
            proxy = win.pages["gpupref_page"]
            self.assertTrue(proxy.is_initialized)
            self.assertIsNotNone(proxy.inner_page)
            self.assertEqual(type(proxy.inner_page).__name__, "GpuPrefPage")
            # 切回主页触发生命周期 on_page_left
            self.assertTrue(win.navigate_to("home_page"))
            app.processEvents()
        finally:
            win.cleanup_all_pages()
            win.close()
            app.processEvents()


if __name__ == "__main__":
    unittest.main(verbosity=2)
