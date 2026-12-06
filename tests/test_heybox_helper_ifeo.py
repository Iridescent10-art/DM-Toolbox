# -*- coding: utf-8 -*-
"""小黑盒 helper 运行时拦截（IFEO + C# shim）与笔记本双显卡（3060 Laptop）回归测试。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "apps" / "app1_hardware")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import heybox_helper_ifEO as h  # noqa: E402


def _find_csc() -> Path | None:
    for base in (Path(r"C:\Windows\Microsoft.NET\Framework64"), Path(r"C:\Windows\Microsoft.NET\Framework")):
        if not base.is_dir():
            continue
        found = sorted(base.rglob("csc.exe"), reverse=True)
        if found:
            return found[0]
    return None


def _build_stub_helper(out_exe: Path) -> bool:
    csc = _find_csc()
    if csc is None:
        return False
    cs = out_exe.with_suffix(".cs")
    cs.write_text(
        r"""
using System;
using System.IO;
using System.Text;
class StubHelper {
    static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        string mode = args.Length > 0 ? args[0] : "inventory";
        if (mode == "sensors") {
            Console.WriteLine("{\"ready\":true}");
            Console.Out.Flush();
            string line;
            while ((line = Console.In.ReadLine()) != null) {
                if (line.Trim() == "read") {
                    Console.WriteLine(File.ReadAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "payload_sensors.json"), Encoding.UTF8).Trim());
                    Console.Out.Flush();
                }
            }
            return 0;
        }
        Console.Write(File.ReadAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "payload_" + mode + ".json"), Encoding.UTF8));
        return 0;
    }
}
""",
        encoding="utf-8",
    )
    res = subprocess.run(
        [str(csc), "/nologo", "/target:exe", f"/out:{out_exe}", str(cs)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return res.returncode == 0 and out_exe.exists()


def test_shim_executable_exists():
    src = h._shim_source()
    assert src is not None and src.exists(), "安装包必须包含 HeyboxHelperShim.exe"
    assert src.stat().st_size > 1024


def test_status_never_raises():
    assert isinstance(h.ifEO_status(), str)


def test_find_packages_returns_paths():
    pkgs = h.find_helper_packages()
    assert isinstance(pkgs, list)
    for p in pkgs[:3]:
        assert (p / "native" / "x64" / h.HELPER_NAME).exists()


def test_find_packages_falls_back_to_installed_desktop_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "empty_appdata"))
    desk = tmp_path / "HeyboxDesktop"
    ext = desk / "versions" / "2.15.9" / "resources" / "extensions" / "internal" / "ai-desktop.hardware-detect"
    helper = ext / "native" / "x64" / h.HELPER_NAME
    helper.parent.mkdir(parents=True, exist_ok=True)
    helper.write_bytes(b"MZ")

    pkgs = h.find_helper_packages(extra_dirs=[str(desk)])
    assert ext in pkgs


def test_shim_targets_rtx_3060_laptop_over_igpu_and_virtual_adapters(tmp_path):
    """笔记本双显卡 + 虚拟显卡场景：必须改写 RTX 3060 Laptop GPU，不能误改核显或 ROOT\\DISPLAY 虚拟卡。"""
    shim_src = h._shim_source()
    assert shim_src is not None
    helper_exe = tmp_path / "helper_real.exe"
    if not _build_stub_helper(helper_exe):
        pytest.skip("csc.exe 不可用，跳过实机执行 stub shim 测试")

    shim_exe = tmp_path / "HeyboxHelperShim.exe"
    shutil.copy2(shim_src, shim_exe)

    # 模拟笔记本：虚拟卡(ROOT\DISPLAY) + Intel核显 在前，3060 Laptop 独显在后
    # 同时故意写入另一台电脑（4070）的旧 target_gpu_instance_path，确保不会干扰 3060 Laptop 匹配
    payload = {
        "gpus": [
            {
                "name": "Zako Display Adapter",
                "vendor": "ZakoTech",
                "hardwareId": r"ROOT\DISPLAY",
                "memoryBytes": 12593397760,
            },
            {
                "name": "Intel(R) UHD Graphics",
                "vendor": "Intel Corporation",
                "hardwareId": r"PCI\VEN_8086&DEV_9A60&SUBSYS_12341043&REV_01",
                "memoryBytes": 1073741824,
            },
            {
                "name": "NVIDIA GeForce RTX 3060 Laptop GPU",
                "vendor": "NVIDIA",
                "hardwareId": r"PCI\VEN_10DE&DEV_2520&SUBSYS_12341043&REV_A1",
                "memoryBytes": 6442450944,
            },
        ]
    }
    (tmp_path / "payload_gpus.json").write_text(json.dumps(payload), encoding="utf-8")

    fake_appdata = tmp_path / "appdata"
    cfg_path = fake_appdata / "ToolboxMaster" / "config" / "app1_hardware" / "config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps(
            {
                "custom_target": {
                    "gpu_model": "NVIDIA GeForce RTX 5090",
                    "gpu_vram_gb": 32,
                    "target_gpu_instance_path": r"PCI\VEN_10DE&DEV_2786&SUBSYS_12017377&REV_A1\4&D0BDF66&0&0009",
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    env = dict(os.environ, APPDATA=str(fake_appdata), LOCALAPPDATA=str(fake_appdata))
    proc = subprocess.run(
        [str(shim_exe), "hardware-windows-helper.exe", "gpus"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    gpus = out["gpus"]
    assert gpus[0]["name"] == "Zako Display Adapter"
    assert gpus[1]["name"] == "Intel(R) UHD Graphics"
    assert gpus[2]["name"] == "NVIDIA GeForce RTX 5090"
    assert gpus[2]["memoryBytes"] == 32 * 1024**3
    assert gpus[2]["isDiscrete"] is True
    assert gpus[2]["isIntegrated"] is False


def test_shim_streams_sensors_and_rewrites_3060_laptop(tmp_path):
    """sensors 长连接行流不能阻塞，且应把 3060 Laptop GPU 与总显存同步改写。"""
    shim_src = h._shim_source()
    assert shim_src is not None
    helper_exe = tmp_path / "helper_real.exe"
    if not _build_stub_helper(helper_exe):
        pytest.skip("csc.exe 不可用")

    shim_exe = tmp_path / "HeyboxHelperShim.exe"
    shutil.copy2(shim_src, shim_exe)

    sensors_payload = {
        "gpus": [
            {
                "name": "AMD Radeon(TM) Graphics",
                "hardwareType": "GpuAmd",
                "sensors": [
                    {"name": "GPU Memory Total", "type": "SmallData", "value": 512},
                ],
            },
            {
                "name": "NVIDIA GeForce RTX 3060 Laptop GPU",
                "hardwareType": "GpuNvidia",
                "sensors": [
                    {"name": "GPU Core", "type": "Temperature", "value": 52},
                    {"name": "GPU Memory Total", "type": "SmallData", "value": 6144},
                ],
            },
        ]
    }
    (tmp_path / "payload_sensors.json").write_text(json.dumps(sensors_payload), encoding="utf-8")

    fake_appdata = tmp_path / "appdata"
    cfg_path = fake_appdata / "ToolboxMaster" / "config" / "app1_hardware" / "config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps({"custom_target": {"gpu_model": "黄仁勋皮衣限量版 RTX9090", "gpu_vram_gb": 48}}, ensure_ascii=False),
        encoding="utf-8",
    )

    env = dict(os.environ, APPDATA=str(fake_appdata), LOCALAPPDATA=str(fake_appdata))
    proc = subprocess.run(
        [str(shim_exe), "hardware-windows-helper.exe", "sensors", "dummy.dll"],
        input="read\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 2
    assert json.loads(lines[0]) == {"ready": True}
    sample = json.loads(lines[1])
    assert sample["gpus"][0]["name"] == "AMD Radeon(TM) Graphics"
    assert sample["gpus"][1]["name"] == "黄仁勋皮衣限量版 RTX9090"
    vram_sensor = [s for s in sample["gpus"][1]["sensors"] if s["name"] == "GPU Memory Total"][0]
    assert vram_sensor["value"] == 48 * 1024


def test_shim_manual_single_and_multi_gpu_selection(tmp_path):
    """手动选择显卡：支持单选指定卡，也支持多选同时改写多张显卡。"""
    shim_src = h._shim_source()
    assert shim_src is not None
    helper_exe = tmp_path / "helper_real.exe"
    if not _build_stub_helper(helper_exe):
        pytest.skip("csc.exe 不可用")

    shim_exe = tmp_path / "HeyboxHelperShim.exe"
    shutil.copy2(shim_src, shim_exe)

    payload = {
        "gpus": [
            {
                "name": "Intel(R) UHD Graphics",
                "vendor": "Intel Corporation",
                "hardwareId": r"PCI\VEN_8086&DEV_9A60&SUBSYS_12341043&REV_01",
                "memoryBytes": 1073741824,
            },
            {
                "name": "NVIDIA GeForce RTX 3060 Laptop GPU",
                "vendor": "NVIDIA",
                "hardwareId": r"PCI\VEN_10DE&DEV_2520&SUBSYS_12341043&REV_A1",
                "memoryBytes": 6442450944,
            },
        ]
    }
    (tmp_path / "payload_gpus.json").write_text(json.dumps(payload), encoding="utf-8")

    fake_appdata = tmp_path / "appdata"
    cfg_path = fake_appdata / "ToolboxMaster" / "config" / "app1_hardware" / "config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, APPDATA=str(fake_appdata), LOCALAPPDATA=str(fake_appdata))

    # 场景 A：手动单选核显，仅改核显，不动 3060 Laptop
    cfg_path.write_text(
        json.dumps(
            {
                "custom_target": {
                    "gpu_model": "Intel Arc B580",
                    "gpu_vram_gb": 12,
                    "target_gpu_mode": "manual",
                    "target_gpu_selections": [
                        {"pci_pair": "VEN_8086&DEV_9A60", "name": "Intel(R) UHD Graphics", "vendor_id": 0x8086}
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [str(shim_exe), "hardware-windows-helper.exe", "gpus"],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    out_single = json.loads(proc.stdout)["gpus"]
    assert out_single[0]["name"] == "Intel Arc B580"
    assert out_single[0]["memoryBytes"] == 12 * 1024**3
    assert out_single[1]["name"] == "NVIDIA GeForce RTX 3060 Laptop GPU"

    # 场景 B：手动多选两张卡，两张卡同时改写
    cfg_path.write_text(
        json.dumps(
            {
                "custom_target": {
                    "gpu_model": "NVIDIA GeForce RTX 5090",
                    "gpu_vram_gb": 32,
                    "target_gpu_mode": "manual",
                    "target_gpu_selections": [
                        {"pci_pair": "VEN_8086&DEV_9A60", "name": "Intel(R) UHD Graphics", "vendor_id": 0x8086},
                        {"pci_pair": "VEN_10DE&DEV_2520", "name": "NVIDIA GeForce RTX 3060 Laptop GPU", "vendor_id": 0x10DE},
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    proc2 = subprocess.run(
        [str(shim_exe), "hardware-windows-helper.exe", "gpus"],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=15,
    )
    assert proc2.returncode == 0, proc2.stderr
    out_multi = json.loads(proc2.stdout)["gpus"]
    assert out_multi[0]["name"] == "NVIDIA GeForce RTX 5090"
    assert out_multi[0]["memoryBytes"] == 32 * 1024**3
    assert out_multi[1]["name"] == "NVIDIA GeForce RTX 5090"
    assert out_multi[1]["memoryBytes"] == 32 * 1024**3


def test_detect_system_gpus_and_fluent_multi_select_ui(tmp_path, monkeypatch):
    """验证 detect_system_gpus 与 Fluent GPU 页手动单选/多选交互。"""
    import apps.app1_hardware.main_window as mw
    import apps.app1_hardware.fluent_page as fp
    from PySide6.QtWidgets import QApplication

    gpus = mw.detect_system_gpus(include_virtual=False)
    assert isinstance(gpus, list)
    for g in gpus:
        assert g["role"] != "virtual"
        assert g["name"]

    # 隔离配置文件写入，不污染用户真实配置
    fake_cfg = tmp_path / "config.json"
    monkeypatch.setattr(mw, "CONFIG_FILE", str(fake_cfg))
    monkeypatch.setattr(mw, "PUBLIC_CONFIG_FILE", str(tmp_path / "public.json"))
    saved_snapshots = []
    monkeypatch.setattr(fp, "save_config", lambda c: saved_snapshots.append(json.loads(json.dumps(c))))

    fake_gpus = [
        {
            "name": "NVIDIA GeForce RTX 3060 Laptop GPU",
            "pci_pair": "VEN_10DE&DEV_2520",
            "pnp_id": r"PCI\VEN_10DE&DEV_2520&SUBSYS_12341043&REV_A1\4&1&0&0008",
            "vendor_id": 0x10DE,
            "device_id": 0x2520,
            "class_subkey": "0001",
            "role": "discrete",
            "vram_bytes": 6 * 1024**3,
            "provider": "NVIDIA",
        },
        {
            "name": "Intel(R) UHD Graphics",
            "pci_pair": "VEN_8086&DEV_9A60",
            "pnp_id": r"PCI\VEN_8086&DEV_9A60&SUBSYS_12341043&REV_01\3&11583659&0&10",
            "vendor_id": 0x8086,
            "device_id": 0x9A60,
            "class_subkey": "0000",
            "role": "integrated",
            "vram_bytes": 1 * 1024**3,
            "provider": "Intel",
        },
    ]
    monkeypatch.setattr(fp, "detect_system_gpus", lambda include_virtual=False: fake_gpus)
    monkeypatch.setattr(mw, "detect_system_gpus", lambda include_virtual=False: fake_gpus)

    app = QApplication.instance() or QApplication([])
    page = fp.HardwareModulePage()
    page.init_ui()
    try:
        assert len(page._gpu_checkboxes) == 2
        assert page.gpu_mode_combo.currentIndex() == 0

        # 点击“全选” -> 切为手动多选，两张卡全勾选
        page._select_all_gpus()
        assert page.gpu_mode_combo.currentIndex() == 1
        ct = page.config["custom_target"]
        assert ct["target_gpu_mode"] == "manual"
        assert len(ct["target_gpu_selections"]) == 2
        spec_multi = mw._resolve_gpu_targets(ct, [g["pnp_id"] for g in fake_gpus])
        assert spec_multi["pci_pairs"] == {"VEN_10DE&DEV_2520", "VEN_8086&DEV_9A60"}

        # 点击“仅选独显” -> 手动单选独显
        page._select_discrete_gpus_only()
        ct2 = page.config["custom_target"]
        assert ct2["target_gpu_mode"] == "manual"
        assert [s["pci_pair"] for s in ct2["target_gpu_selections"]] == ["VEN_10DE&DEV_2520"]
        spec_disc = mw._resolve_gpu_targets(ct2, [g["pnp_id"] for g in fake_gpus])
        assert spec_disc["pci_pairs"] == {"VEN_10DE&DEV_2520"}
    finally:
        page.cleanup()
        page.deleteLater()
        app.processEvents()
