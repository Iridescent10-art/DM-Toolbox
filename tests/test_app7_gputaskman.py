# -*- coding: utf-8 -*-
"""
App 7 (GPU 任务管理器 - gputaskman 汉化版) 端到端自动化测试
==============================================================
覆盖：
1. Windows 实时硬件采集引擎 (LiveCollectors + HostSampler)
2. 简体中文本地化字典与四大中文报告格式化器 (快照 / Diff / 汇总 / A-B 对比)
3. 上游兼容 JSON / JSONL 导出、解析、汇总、对比全链路闭环
4. PySide6-Fluent-Widgets 原生页面 (GpuTaskManagerPage) 离屏渲染、LLM 检视、页签切换与清理
5. DM-Toolbox 主启动器、主页卡片、配置中心、壁纸注册表集成校验
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from apps.app7_gputaskman import i18n
from apps.app7_gputaskman.engine import (
    collector,
    compare as cmp_mod,
    diff as diff_mod,
    host as host_mod,
    recovery,
    report as report_mod,
    summary as summary_mod,
)
from apps.app7_gputaskman.engine.dxgi import Adapter
from apps.app7_gputaskman.engine.gguf import GgufInfo
from apps.app7_gputaskman.engine.llm import LlmView, LoggedBuffer, Segment, ServerInfo
from apps.app7_gputaskman.engine.pdh import ProcGpu
from apps.app7_gputaskman.engine.procinfo import MappedModel, ProcDetail
from apps.app7_gputaskman.engine.telemetry import DeviceTelemetry


def _make_synthetic_snapshot(
    taken: float,
    *,
    vram_used: int = 8 << 30,
    proc_vram: int = 6 << 30,
    n_ctx: int = 8192,
) -> collector.Snapshot:
    adapter = Adapter(
        luid=0x123456,
        name="NVIDIA GeForce RTX 4070",
        vendor_id=0x10DE,
        dedicated_vram=12 << 30,
        shared_system=16 << 30,
        software=False,
        pci_address=(1, 0, 0),
    )
    nv = DeviceTelemetry(
        index=0,
        name="NVIDIA GeForce RTX 4070",
        pci_bus="0000:01:00.0",
        driver_model="WDDM",
        mem_total=12 << 30,
        mem_used=vram_used,
        mem_free=(12 << 30) - vram_used,
        util_gpu=68.0,
        util_mem=42.0,
        enc=12.0,
        dec=4.0,
        temp=64.0,
        power_w=175.0,
        power_limit_w=200.0,
        pstate=0,
        sm_clock=2520,
        sm_clock_max=2800,
        mem_clock=10501,
        video_clock=1950,
        pcie_rx_kbs=120 * 1024,
        pcie_tx_kbs=45 * 1024,
        pcie_gen=4,
        pcie_width=16,
        throttle=["sw-power-cap"],
        compute_cap="8.9",
        source="NVML",
    )

    gguf = GgufInfo(
        path=r"C:\models\qwen2.5-7b-instruct-q4_k_m.gguf",
        file_size=4_600_000_000,
        version=3,
        metadata={
            "general.architecture": "qwen2",
            "general.name": "Qwen2.5-7B-Instruct",
            "general.basename": "Qwen2.5-7B-Instruct",
            "general.file_type": 15,
            "qwen2.block_count": 28,
            "qwen2.context_length": 32768,
        },
        n_params=7_600_000_000,
        tensor_bytes=4_400_000_000,
    )
    mapped = MappedModel(
        path=gguf.path,
        size=4_600_000_000,
        resident=None,
        gguf=True,
        sources=["mapped", "cmdline", "api"],
        store_name="qwen2.5:7b",
    )
    sv = ServerInfo(
        kind="llama-server",
        url="http://127.0.0.1:8080",
        n_ctx=n_ctx,
        slots_total=4,
        slots_busy=1,
        gen_tok_s=62.4,
        prompt_tok_s=480.0,
        model_path=gguf.path,
    )
    llm_view = LlmView(
        models=[gguf],
        files=[mapped],
        server=sv,
        server_source="process",
        log=[LoggedBuffer(device="CUDA0", kind="KV buffer", bytes=512 << 20, timestamp="17:00:00", timestamp_epoch=None, timestamp_issue="timezone-unknown")],
        segments=[
            Segment("weights", 4_400_000_000, "weights", exact=False),
            Segment(f"KV cache ({n_ctx:,} ctx, f16) est.", 512 << 20, "kv", exact=False),
            Segment("compute buffers + runtime", max(proc_vram - 4_400_000_000 - (512 << 20), 64 << 20), "runtime"),
        ],
        notes=["KV cost 64 KB/token (f16): 4k ctx = 256 MB, 32k ctx = 2.00 GB."],
        kv_per_token=65536,
        n_ctx=n_ctx,
    )

    llm_row = collector.ProcRow(
        pid=4242,
        name="llama-server.exe",
        kind="LLM",
        gpu=ProcGpu(
            dedicated=proc_vram,
            shared=300 << 20,
            committed=proc_vram + (400 << 20),
            engines={"3d": 5.0, "compute": 60.0},
            available={"dedicated", "shared", "committed", "engine"},
            attributed=True,
        ),
        detail=ProcDetail(
            pid=4242,
            name="llama-server.exe",
            exe=r"C:\llama\llama-server.exe",
            cmdline=["llama-server.exe", "-m", gguf.path, "--api-key", "sk-secret-value-1234"],
            runtimes=["CUDA", "ggml"],
            models=[mapped],
            ports=[8080],
            create_time=taken - 120.0,
        ),
        llm=llm_view,
        gpu_index=0,
        ram=2_100_000_000,
        cpu=14.5,
    )

    game_row = collector.ProcRow(
        pid=9001,
        name="CyberGame.exe",
        kind="3D/game",
        gpu=ProcGpu(
            dedicated=1_200_000_000,
            shared=100 << 20,
            committed=1_350_000_000,
            engines={"3d": 22.0, "copy": 3.0},
            available={"dedicated", "shared", "committed", "engine"},
            attributed=True,
        ),
        detail=ProcDetail(
            pid=9001,
            name="CyberGame.exe",
            exe=r"D:\Games\CyberGame.exe",
            cmdline=["CyberGame.exe", "-dx12"],
            runtimes=["D3D12", "DXGI"],
            create_time=taken - 60.0,
        ),
        gpu_index=0,
        ram=4_200_000_000,
        cpu=18.2,
    )

    return collector.Snapshot(
        taken=taken,
        adapter=adapter,
        adapters=[adapter],
        nv=nv,
        driver="566.14",
        cuda="12.6",
        vram_total=12 << 30,
        vram_used=vram_used,
        shared_used=400 << 20,
        procs=[llm_row, game_row],
        backend="wddm",
    )


def _make_synthetic_host() -> host_mod.HostSample:
    return host_mod.HostSample(
        cpu_pct=34.5,
        per_core=[20.0, 45.0, 62.0, 91.0, 15.0, 30.0, 50.0, 12.0],
        logical=8,
        physical=4,
        ram_total=32 << 30,
        ram_used=18 << 30,
        ram_available=14 << 30,
        swap_total=40 << 30,
        swap_used=20 << 30,
        procs=[
            host_mod.HostProc(pid=9001, name="CyberGame.exe", rss=4_200_000_000, private=4_000_000_000, cpu_pct=18.2),
            host_mod.HostProc(pid=4242, name="llama-server.exe", rss=2_100_000_000, private=2_000_000_000, cpu_pct=14.5),
        ],
    )


def test_engine_live_collection_and_host_sampler():
    hs = host_mod.HostSampler()
    _ = hs.sample()
    live = recovery.LiveCollectors(
        None,
        collector_factory=collector.Collector,
        discover=collector.enumerate_adapters,
    )
    try:
        time.sleep(0.25)
        snaps = live.sample()
        host_sample = hs.sample()
        assert len(snaps) >= 1, "应至少检测到 1 个显示适配器"
        assert host_sample.ram_total > 0
        assert host_sample.logical >= 1
        d = report_mod.to_json_dict(snaps[0], system=host_sample)
        assert "processes" in d and "system" in d
    finally:
        live.close()


def test_i18n_translations_and_reports():
    assert i18n.kind_label_zh("LLM") == "大语言模型"
    assert i18n.kind_label_zh("3D/game") == "3D / 游戏"
    assert i18n.kind_label_zh("compositor") == "桌面合成器"
    assert "API 确认" in i18n.translate_evidence_zh("api, mapped, confirmed")
    assert "模型权重" in i18n.translate_segment_label_zh("weights", "weights")
    assert "KV 缓存" in i18n.translate_segment_label_zh("KV cache (8,192 ctx, f16) est.", "kv")
    assert i18n.translate_throttle_zh(["sw-power-cap", "hw-thermal"]) == ["软件功耗墙", "硬件过热降频"]
    kv_note_zh = i18n.translate_note_zh("KV cost 64 KB/token (f16): 4k ctx = 256 MB, 32k ctx = 2.00 GB.")
    assert "KV 缓存开销" in kv_note_zh and "2.00 GB" in kv_note_zh

    snap = _make_synthetic_snapshot(time.time())
    hs = _make_synthetic_host()
    txt = i18n.format_snapshot_zh(snap, hs)
    assert "NVIDIA GeForce RTX 4070" in txt
    assert "大语言模型" in txt
    assert "qwen2.5:7b" in txt
    assert "qwen2.5-7b-instruct-q4_k_m.gguf" in txt
    assert "系统内存与 CPU 概览" in txt


def test_snapshot_jsonl_roundtrip(tmp_path):
    t0 = time.time()
    s1 = _make_synthetic_snapshot(t0, vram_used=4 << 30, proc_vram=2 << 30, n_ctx=4096)
    s2 = _make_synthetic_snapshot(t0 + 5.0, vram_used=8 << 30, proc_vram=6 << 30, n_ctx=8192)
    hs = _make_synthetic_host()

    p1 = tmp_path / "before.json"
    p2 = tmp_path / "after.json"
    p1.write_text(json.dumps(report_mod.to_json_dict(s1, system=hs), default=str), encoding="utf-8")
    p2.write_text(json.dumps(report_mod.to_json_dict(s2, system=hs), default=str), encoding="utf-8")

    b = diff_mod.load(str(p1))
    a = diff_mod.load(str(p2))
    d = diff_mod.diff(b, a)
    diff_txt = i18n.format_diff_zh(d)
    assert "快照差异对比" in diff_txt
    assert "llama-server.exe" in diff_txt

    j1 = tmp_path / "run_a.jsonl"
    j2 = tmp_path / "run_b.jsonl"
    j1.write_text(
        json.dumps(report_mod.to_json_dict(s1, system=hs), default=str) + "\n"
        + json.dumps(report_mod.to_json_dict(s1, system=hs), default=str) + "\n",
        encoding="utf-8",
    )
    j2.write_text(
        json.dumps(report_mod.to_json_dict(s2, system=hs), default=str) + "\n"
        + json.dumps(report_mod.to_json_dict(s2, system=hs), default=str) + "\n",
        encoding="utf-8",
    )

    samples, skipped = summary_mod.load(str(j2))
    assert len(samples) == 2 and skipped == 0
    sum_txt = i18n.format_summary_zh(summary_mod.summarize(samples, skipped))
    assert "录制文件汇总报告" in sum_txt
    assert "专用显存占用" in sum_txt

    cmp_res = cmp_mod.compare_paths(str(j1), str(j2), threshold_gib=5.0)
    cmp_txt = i18n.format_compare_zh(cmp_res)
    assert "双录制文件 A/B 性能对比" in cmp_txt
    assert "llama-server.exe" in cmp_txt


def test_fluent_page_headless_rendering_and_interactions(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication(sys.argv)
    import apps.app7_gputaskman.fluent_page as fp
    from apps.app7_gputaskman.fluent_page import GpuTaskManagerPage

    cfg_file = tmp_path / "settings.json"
    monkeypatch.setattr(fp, "_settings_path", lambda: cfg_file)

    page = GpuTaskManagerPage()
    # 避免测试期间拉起真实硬件后台线程干扰断言；直接调用 init_ui 并注入样本
    with mock.patch.object(page, "_start_worker", lambda: None):
        page.ensure_initialized()

    t0 = time.time()
    s1 = _make_synthetic_snapshot(t0, vram_used=6 << 30, proc_vram=5 << 30, n_ctx=8192)
    s2 = _make_synthetic_snapshot(t0 + 1.0, vram_used=8 << 30, proc_vram=6 << 30, n_ctx=8192)
    hs = _make_synthetic_host()

    page._on_sampled([s1], hs, "")
    app.processEvents()
    assert page.proc_table.rowCount() == 2
    assert "llama-server.exe" in page.lbl_ins_title.text()
    assert page.ins_llm_box.isVisibleTo(page) or not page.ins_llm_box.isHidden()
    assert page.ins_model_table.rowCount() == 1
    assert "sk-secret-value-1234" not in page.lbl_ins_cmd.text()
    assert "***" in page.lbl_ins_cmd.text()

    # 搜索过滤
    page.edit_search.setText("CyberGame")
    app.processEvents()
    assert page.proc_table.rowCount() == 1
    page.edit_search.clear()
    app.processEvents()
    assert page.proc_table.rowCount() == 2

    # 精简模式切换 & 暂停切换
    page._toggle_slim_mode()
    assert page.btn_slim.text() == "完整模式"
    page._toggle_pause()
    assert page.btn_pause.text() == "继续采样"

    # 切换至 Tab 2 (系统内存与 CPU) & Tab 3 (快照与对比)
    page._switch_tab("system", 1)
    app.processEvents()
    assert page.tbl_top_ram.rowCount() == 2
    assert page.tbl_top_cpu.rowCount() == 2

    page._switch_tab("tools", 2)
    page._capture_baseline_snapshot()
    page._on_sampled([s2], hs, "")
    page._diff_with_current_snapshot()
    assert "快照差异对比" in page.tools_output.toPlainText()

    page.cleanup()


def test_launcher_and_config_integration():
    import launcher.main as lm
    from launcher.pages.home_page import HOME_MODULES
    from common import config_manager, wallpaper_manager

    assert any(m["id"] == "app7_gputaskman" for m in lm.APPS_METADATA)
    assert lm.APP_EXACT_TITLES.get("app7_gputaskman") == "DM工具箱 - GPU 任务管理器"
    assert any(spec[0] == "gputaskman_page" for spec in lm.MODULE_NAV_SPECS)
    assert any(m["page_id"] == "gputaskman_page" for m in HOME_MODULES)
    assert "app7_gputaskman" in wallpaper_manager.SUBAPP_ID_MAP if hasattr(wallpaper_manager, "SUBAPP_ID_MAP") else True
    assert "gpu_taskman" in wallpaper_manager.SUBAPP_TITLES

    cfg_src = (ROOT_DIR / "common" / "config_manager.py").read_text(encoding="utf-8")
    assert cfg_src.count('"app7_gputaskman"') >= 2

    proxy = lm._LazyModuleProxyPage(
        page_id="gputaskman_page",
        title="GPU 任务管理器",
        subtitle="test",
        module_path="apps.app7_gputaskman.fluent_page",
        class_name="GpuTaskManagerPage",
    )
    cls = proxy._resolve_inner_class()
    assert cls is not None and cls.__name__ == "GpuTaskManagerPage"
