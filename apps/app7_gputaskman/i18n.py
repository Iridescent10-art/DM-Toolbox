# -*- coding: utf-8 -*-
"""
gputaskman 简体中文本地化与报告格式化层
=======================================
- 保留上游 engine 模块产出的原始英文/数值 JSON 结构，保证 100% 兼容。
- 提供全部进程分类、识别证据、显存分段、降频原因、图表名称、排序项、
  Windows WDDM/DXGI/NVML/ADL/LLM 提示语、原理帮助文档及四大文本报告的完整汉化。
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .engine.llm import gb, log_buffer_text, server_gauge_text, vllm_rate_text
from .engine.nvml import format_metric
from .engine.pdh import ProcGpu
from .engine.report import (
    WDDM_DEVICE_NOTE,
    has_engine_counters,
    has_shared_counters,
    has_wddm_counters,
    vram_mark,
    vram_total_label,
)

# ---------------------------------------------------------------------------
# 1. 基础映射表 (分类 / 证据 / 显存分段 / 降频 / 引擎 / 排序 / 图表)
# ---------------------------------------------------------------------------

KIND_LABELS_ZH: Dict[str, str] = {
    "LLM": "大语言模型",
    "decision": "决策模型",
    "decision?": "疑似决策模型",
    "embedding": "向量嵌入",
    "speech": "语音模型",
    "diffusion": "扩散生成",
    "AI": "AI 推理",
    "compute": "通用计算",
    "3D/game": "3D / 游戏",
    "video": "视频编解码",
    "browser": "浏览器",
    "app": "桌面应用",
    "compositor": "桌面合成器",
    "kernel": "内核 / 驱动",
    "system": "系统进程",
    "wsl-vm": "WSL 虚拟机",
    "external": "外部进程",
}

KIND_COLORS: Dict[str, str] = {
    "LLM": "#D946EF",
    "decision": "#C084FC",
    "decision?": "#A855F7",
    "embedding": "#E879F9",
    "speech": "#38BDF8",
    "diffusion": "#EC4899",
    "AI": "#8B5CF6",
    "compute": "#F59E0B",
    "3D/game": "#22C55E",
    "video": "#EAB308",
    "browser": "#3B82F6",
    "app": "#06B6D4",
    "compositor": "#64748B",
    "kernel": "#475569",
    "system": "#6B7280",
    "wsl-vm": "#10B981",
    "external": "#94A3B8",
}

EVIDENCE_LABELS_ZH: Dict[str, str] = {
    "api": "API 确认",
    "mapped": "内存映射",
    "cmdline": "启动参数",
    "path-arg": "路径参数",
    "installed": "本地候选",
    "confirmed": "已确认",
}

SEG_LABELS_ZH: Dict[str, str] = {
    "weights": "模型权重",
    "kv": "KV 缓存",
    "compute": "计算缓冲",
    "runtime": "运行时开销",
    "unknown": "未分类显存",
}

SEG_COLORS: Dict[str, str] = {
    "weights": "#D946EF",
    "kv": "#F97316",
    "compute": "#EAB308",
    "runtime": "#64748B",
    "unknown": "#475569",
}

THROTTLE_LABELS_ZH: Dict[str, str] = {
    "app-clocks": "应用限频",
    "sw-power-cap": "软件功耗墙",
    "hw-slowdown": "硬件降频",
    "sw-thermal": "软件温控降频",
    "hw-thermal": "硬件过热降频",
    "power-brake": "电源保护降频",
}

ENGINE_LABELS_ZH: Dict[str, str] = {
    "3d": "3D",
    "compute": "计算",
    "copy": "复制",
    "decode": "解码",
    "encode": "编码",
    "video": "视频",
}

SORT_OPTIONS: List[Tuple[str, str]] = [
    ("vram", "按专用显存 (VRAM) 降序"),
    ("shared", "按共享内存 (RAM) 降序"),
    ("gpu_pct", "按 GPU 总占用降序"),
    ("3d", "按 3D / 计算引擎降序"),
    ("copy", "按复制引擎降序"),
    ("video", "按视频引擎降序"),
    ("ram", "按系统内存 (RAM) 降序"),
    ("cpu", "按 CPU 占用降序"),
    ("pid", "按 PID 升序"),
    ("name", "按进程名排序"),
]

# (key, label, unit, default_max, color)
CHART_SPECS: List[Tuple[str, str, str, float, str]] = [
    ("util", "GPU 核心占用", "%", 100.0, "#22C55E"),
    ("clock", "核心频率", " MHz", 3000.0, "#06B6D4"),
    ("vram", "显存占用率", "%", 100.0, "#D946EF"),
    ("bw", "显存控制器带宽", "%", 100.0, "#3B82F6"),
    ("temp", "核心温度", "°C", 110.0, "#F97316"),
    ("power", "实时功耗", " W", 300.0, "#EAB308"),
    ("enc", "视频编码器", "%", 100.0, "#8B5CF6"),
    ("dec", "视频解码器", "%", 100.0, "#14B8A6"),
]

EXPLAIN_ZH: Dict[str, str] = {
    "wsl-vm": (
        "Windows 视角下的 WSL 虚拟机进程：系统会将所有 Linux 发行版及 WSLg 占用的显存统一记在 "
        "vmwp.exe 名下，因此测得的显存总量精确可靠，但默认无法直接拆分到单个 Linux 进程。"
    ),
    "compositor": (
        "桌面窗口管理器 (DWM)：包含桌面自身后备缓冲区及各显示器的合成画面。"
        "Windows 的“Dedicated Usage”计数器常会将跨进程共享表面重复算给 dwm，本工具优先使用“Local Usage”进行归属统计。"
    ),
    "kernel": "显卡驱动与内核态分配：包含分页缓冲区、显示扫描输出、固件及调度器状态数据。",
    "system": "系统或会话进程持有的显示输出与鼠标光标缓冲区。",
    "browser": (
        "Chromium / Edge 浏览器 GPU 进程：包含网页图块、图片纹理、视频帧、Canvas 与 WebGL/WebGPU 缓冲。"
        "可在浏览器内打开 edge://gpu 或开发者工具 Performance 面板进一步排查。"
    ),
    "3D/game": (
        "游戏与 3D 渲染进程：纹理、网格、帧缓冲与渲染目标。系统只可见不透明缓冲块，"
        "若需查看单个纹理或 Shader 详情，需挂载 PIX 或 RenderDoc 等图形调试器。"
    ),
    "video": "视频硬解码 / 硬编码管线帧缓冲区及色彩转换表面。",
    "compute": (
        "通用 GPU 计算任务（CUDA / OpenCL / DirectCompute / Vulkan）。"
        "详细显存分配分析可使用 NVIDIA Nsight Systems 等性能剖析工具。"
    ),
    "diffusion": "图像/视频扩散生成任务：模型组件从启动参数中识别，底层显存暂不支持按组件精确拆分。",
    "AI": (
        "机器学习推理/训练运行时（张量、工作区缓冲）。PyTorch 可调用 torch.cuda.memory_summary() 查看明细；"
        "ONNX Runtime / DirectML 内存池从进程外部视角为黑盒。"
    ),
    "app": "桌面应用 UI 渲染表面：交换链 (SwapChain)、窗口后备缓冲与位图/字形缓存。",
    "LLM": "本地大语言模型推理/服务进程：支持拆解 GGUF 权重、KV 缓存与本地服务实时指标。",
    "decision": "结构化决策/分类模型推理进程。",
    "decision?": "根据文件名或模型目录推测的疑似决策模型（未读取到完整 GGUF 类型头，仅供参考）。",
    "embedding": "文本/多模态向量嵌入 (Embedding) 模型进程。",
    "speech": "语音识别 / 语音合成 (ASR / TTS) 模型进程。",
    "external": "处于其他 PID 命名空间或隔离环境中的外部 GPU 进程。",
}


# ---------------------------------------------------------------------------
# 2. 字段翻译辅助函数
# ---------------------------------------------------------------------------

def kind_label_zh(kind: str) -> str:
    return KIND_LABELS_ZH.get(kind, kind)


def kind_color(kind: str) -> str:
    return KIND_COLORS.get(kind, "#94A3B8")


def vram_label_zh(g: ProcGpu) -> str:
    if g.shown_vram is None:
        return "未知"
    return gb(g.shown_vram) + vram_mark(g.inferred_by)


def translate_evidence_zh(evidence: str) -> str:
    if not evidence:
        return ""
    parts = [p.strip() for p in evidence.split(",")]
    out = []
    for p in parts:
        if "confirmed" in p:
            p = p.replace("confirmed", "已确认")
        for en, zh in EVIDENCE_LABELS_ZH.items():
            p = re.sub(rf"\b{re.escape(en)}\b", zh, p)
        out.append(p)
    return "，".join(out)


def translate_throttle_zh(reasons: Optional[List[str]]) -> List[str]:
    if not reasons:
        return []
    return [THROTTLE_LABELS_ZH.get(r, r) for r in reasons]


def translate_segment_label_zh(label: str, kind: str) -> str:
    if kind == "weights":
        m = re.match(r"weights \((\d+) files\)", label)
        if m:
            return f"模型权重 ({m.group(1)} 个文件)"
        return "模型权重"
    if kind == "kv":
        m = re.match(r"KV cache \(([^)]+)\) est\.( max)?", label)
        if m:
            suffix = " · 滑动窗口上限" if m.group(2) else ""
            return f"KV 缓存 ({m.group(1)} 估算{suffix})"
        return "KV 缓存 (估算)"
    if label == "compute buffers + runtime":
        return "计算缓冲与运行时开销"
    if label == "KV cache + compute + runtime":
        return "KV 缓存 + 计算缓冲 + 运行时"
    return SEG_LABELS_ZH.get(kind, label)


def translate_inside_zh(row: Any) -> str:
    """为进程表“内部负载 / 模型”列生成全中文一行摘要。"""
    if getattr(row, "handy", None):
        h = row.handy
        if h.last_model:
            name = h.last_model.replace("\\", "/").rsplit("/", 1)[-1]
            return f"Handy 最近记录 ({h.last_event}): {name}"
        if h.selected_model:
            name = h.selected_model.replace("\\", "/").rsplit("/", 1)[-1]
            return f"Handy 已选模型 (未确认常驻): {name}"

    llm = getattr(row, "llm", None)
    if llm and llm.server and llm.server.kind in ("vllm", "foundry-local") and llm.server.models:
        src = "父进程 API" if llm.server_source == "parent" else "本地 API"
        return f"{src} 上报: " + "，".join(m["name"] for m in llm.server.models)

    if llm and llm.models:
        parts = []
        for i, g in enumerate(llm.models):
            if g.kind in ("vision projector", "LoRA adapter"):
                k = "视觉投影器" if g.kind == "vision projector" else "LoRA 适配器"
                parts.append(f"+{k}")
            else:
                parts.append(f"{llm.label(i)} {g.params_label} {g.quant}".strip())
        return "，".join(parts)

    detail = row.detail
    if detail.models:
        models = sorted(detail.models, key=lambda m: not m.has_model_evidence)
        items = []
        for m in models[:2]:
            prefix = "" if m.has_model_evidence else "启动参数(未确认常驻): "
            name = m.store_name or os.path.basename(m.path)
            k = f" ({kind_label_zh(m.kind_label)})" if m.kind_hint else ""
            items.append(f"{prefix}{name}{k}")
        return "，".join(items)

    if detail.candidates:
        items = []
        for m in detail.candidates[:2]:
            name = m.store_name or os.path.basename(m.path)
            k = f" ({kind_label_zh(m.kind_label)})" if m.kind_hint else ""
            items.append(f"{name} {gb(m.size)}{k}")
        return "本地候选(未确认加载): " + "，".join(items)

    return {
        "compositor": "桌面后备缓冲与多屏合成画面",
        "wsl-vm": "WSL 全部分发版与 WSLg 的 GPU 显存总计",
        "external": "其他 PID 命名空间中的进程",
        "kernel": "显卡驱动与内核态分配",
        "browser": "网页纹理、视频帧与 Canvas/WebGL",
        "video": "视频解码 / 编码帧缓冲",
        "3D/game": "3D 纹理、网格与渲染目标",
    }.get(row.kind, "")


def translate_note_zh(note: str) -> str:
    """将上游英文提示/告警/诊断备注准确翻译为简体中文。"""
    if not note:
        return ""
    if note == WDDM_DEVICE_NOTE:
        return "Windows 系统未上报该 GPU 的温度、功耗、核心频率或 PCIe 链路参数。"
    if "Windows fallback " in note:
        m = re.match(r"Windows fallback ([^:]+):", note)
        detail = m.group(1) if m else ""
        return (
            f"Windows 回退计数器 ({detail})：可能包含跨进程共享表面，不计入独占归属总计，也不参与分页估算。"
        )
    if note.startswith("! ") and "SHARED GPU memory" in note:
        m = re.match(r"! ([^ ]+) is in SHARED GPU memory", note)
        sz = m.group(1) if m else ""
        return (
            f"警告：{sz} 数据已落入系统共享内存（通过 PCIe 访问系统 RAM）。"
            "除锁页缓冲外，若因显存不足触发回退，模型推理速度会明显下降。"
        )
    if note.startswith("Weights need ~"):
        m = re.search(r"Weights need ~([^ ]+) but the process holds ([^ ]+) of VRAM", note)
        if m:
            return (
                f"模型权重约需 {m.group(1)}，但该进程当前仅持有 {m.group(2)} 专用显存："
                "可能存在部分层卸载到 CPU、显存分页或分布在另一张显卡上。"
            )
    if note.startswith("No GGUF mapped."):
        return "未检测到内存映射的 GGUF 文件，模型可能以 --no-mmap 方式或非 GGUF 格式加载。"
    if note.startswith("Non-causal encoder"):
        return "非自回归编码器模型：KV 缓存不会随上下文增长，显存主要由权重与计算缓冲构成。"
    if note.startswith("KV cost "):
        m = re.search(r"KV cost ([^:]+): 4k ctx = ([^,]+), 32k ctx = (.+?)\.?$", note)
        if m:
            return f"KV 缓存开销 {m.group(1)}：4K 上下文约 {m.group(2)}，32K 上下文约 {m.group(3)}。"
    if note.startswith("Model is mapped but almost nothing is in VRAM"):
        return "已检测到模型文件映射，但专用显存占用极低：当前可能在纯 CPU 上推理，或运行在另一张显卡上。"
    if note.startswith("Sliding-window attention"):
        m = re.search(r"\((\d+) tokens\)", note)
        tok = m.group(1) if m else "?"
        return f"滑动窗口注意力 ({tok} tokens)：多数层仅保留短窗口 KV，实际 KV 缓存占用会小于上方估算值。"
    if note.startswith("This process's VRAM total is unknown"):
        return "未能读取该进程的精确显存总量，下方分段为基于模型文件头与启动参数的估算值。"
    if note.startswith("vLLM API reported via"):
        return "vLLM API 由进程监听端口上报：模型 ID 不代表本进程独占全部权重、KV 缓存或单卡驻留位置。"
    if note.startswith("vLLM /metrics gauges"):
        return "vLLM /metrics 指标反映整个推理服务引擎状态，其中 KV 池占比基于 vLLM 自管池而非整卡显存。"
    if note.startswith("vLLM token rates"):
        return "vLLM 吞吐速率由相邻两次 /metrics 采样差值计算（提示词速率含前缀缓存命中计数）。"
    if note.startswith("llama-server gauges"):
        return "llama-server 指标为整套服务上报状态；KV 池占比基于服务自管 KV 池而非整卡显存。"
    if note.startswith("Foundry Local API"):
        return "Foundry Local API 仅上报已加载模型 ID（可能包含 CPU/NPU 模型），不包含单模型显存明细。"
    if note.startswith("vLLM process signature only"):
        return "仅检测到 vLLM 进程特征，暂未匹配到本地 API 监听端口。"
    if note.startswith("Foundry Local daemon signature only"):
        return "仅检测到 Foundry Local 后台服务特征，暂无可用模型列表 API。"
    if "sleeping" in note.lower() and "model" in note.lower():
        return f"服务端报告休眠/卸载状态：{note}"
    if note.startswith("Ollama"):
        return note.replace("total", "总大小").replace("on GPU", "位于 GPU").replace(
            "(not matched to this runner)", "(未关联到当前推理子进程)"
        )
    if note.startswith("LM Studio:"):
        return note
    if "PDH" in note or "counter" in note.lower() or "LUID" in note:
        return f"Windows 性能计数器状态：{note}"
    return note


def translate_server_gauges_zh(sv: Any) -> str:
    txt = server_gauge_text(sv)
    if not txt:
        return ""
    return (
        txt.replace("KV pool", "KV 缓存池")
        .replace("requests", "运行中请求")
        .replace("waiting", "排队中")
        .replace("preempted", "被抢占")
    )


def translate_vllm_rates_zh(sv: Any) -> str:
    txt = vllm_rate_text(sv)
    if not txt:
        return ""
    return txt.replace("gen", "生成速率").replace("prompt", "提示词处理")


def translate_log_record_zh(record: Any, process_start: float) -> str:
    raw = log_buffer_text(record, process_start)
    return (
        raw.replace("timestamp unavailable", "时间戳不可用")
        .replace("(has no timezone)", "(无时区信息)")
        .replace("(cannot be converted on this platform)", "(当前平台无法转换时间)")
        .replace("(unparseable timestamp)", "(无法解析时间戳)")
        .replace("(process start time unknown)", "(进程启动时间未知)")
        .replace("(predates this process)", "(早于当前进程启动)")
        .replace(" at ", " @ ")
    )


# ---------------------------------------------------------------------------
# 3. 帮助说明文档 (Markdown)
# ---------------------------------------------------------------------------

HELP_MARKDOWN_ZH = """\
# GPU 显存与进程监控原理说明

按页面右上角 **精简模式 / 完整模式** 可切换显示层级：精简模式隐藏 PCI 总线、驱动细节及部分次要遥测文本，但始终保留实时读数、折线图、进程列表、进程详情与所有关键警告。

## 1. 数据采集来源 (Windows 平台)

| 数据层级 | 采集来源 | 适用范围 |
|---|---|---|
| **硬件设备遥测** | NVIDIA NVML (`nvml.dll`)、AMD ADL / AMD SMI、Intel WDDM | 视显卡厂商与驱动支持情况而定 |
| **进程级显存与引擎负载** | Windows WDDM 性能计数器 (`dxgkrnl` / PDH) | 所有使用 DirectX / Vulkan / CUDA / OpenCL 的进程 |
| **运行库 (Runtime) 识别** | 进程已加载的 DLL 内存映射 (CUDA / HIP / Vulkan / D3D12 / ONNX / PyTorch / ggml 等) | 全部可见进程（受保护系统进程需管理员权限） |
| **模型文件识别** | 进程内存映射文件 + 命令行启动参数 | llama.cpp / Ollama / LM Studio / stable-diffusion.cpp 等 |
| **模型架构与类型** | 解析 GGUF 文件头 + Ollama / LM Studio / Hugging Face 本地仓 + 本地 HTTP API | GGUF 系列及支持本地 API 的服务 |
| **权重 / KV 缓存拆分** | GGUF 元数据精算 + llama.cpp / Ollama 日志 + 本地 API 实时指标 | GGUF / llama.cpp 生态 |

## 2. 模型识别“证据等级”说明

- **API 确认 (`api`)**：推理服务本地 HTTP 接口明确报告正在加载该模型。
- **内存映射 (`mapped`)**：Windows 内存映射表显示该模型文件当前正被进程打开/映射。
- **启动参数 (`cmdline`)**：命令行中显式传入了 `-m` / `--model` 等模型参数。
- **路径参数 (`path-arg`)**：启动参数里出现了模型文件路径，但尚未确认是否加载到显存。
- **本地候选 (`installed`)**：在应用或模型目录中发现的候选模型（不能证明已加载）。
- 当同时满足多个强证据（如 `API 确认` 或 `内存映射` + `启动参数`）时标记为 **已确认**。

## 3. 常见概念与注意事项

- **专用显存 (VRAM) vs 共享内存 (Shared RAM)**：在 Windows WDDM 下，显存不足时系统会将部分缓冲区溢出到共享系统内存（通过 PCIe 读写），AI 推理触发大量共享内存回退会导致生成速度骤降。
- **分页估算 (Paged est.)**：`已提交显存 (Committed) - (Local + Non-Local)` 的差值估算，提示部分已分配内存当前不在常驻集内，但不等同于一定发生了硬盘换页。
- **WDDM 虚拟显示适配器**：如远程桌面、串流虚拟显卡等没有物理硬件传感器，会提示仅显示可用基础计数。
- **隐私安全**：查看进程命令行时，工具会自动将 `--api-key`、`--hf-token`、`--token` 等敏感凭据脱敏替换为 `***`。
"""


# ---------------------------------------------------------------------------
# 4. 四大中文文本报告格式化器 (快照 / 差异 / 录制汇总 / 双录制对比)
# ---------------------------------------------------------------------------

def format_snapshot_zh(s: Any, host_sample: Any = None, limit: int = 40) -> str:
    out: List[str] = []
    nv = s.nv
    name = s.adapter.name if s.adapter else (nv.name if nv else "GPU")
    info = f"  驱动 {s.driver}" if s.driver else ""
    if s.cuda:
        info += f"  CUDA {s.cuda}"
    model = f"  {nv.driver_model}" if nv and nv.driver_model else ""
    bus = f"  {nv.pci_bus}" if nv and nv.pci_bus else ""
    out.append(f"=== {name}{info}{model}{bus} ===")

    used = gb(s.vram_used) if s.vram_used is not None else "未知"
    shared = gb(s.shared_used) if s.shared_used is not None else "未知"
    out.append(f"专用显存: {used} / {vram_total_label(s)}    共享内存 (RAM): {shared}")

    if s.counter_status:
        out.append(translate_note_zh(s.counter_status))
    if nv and nv.source == "Windows WDDM":
        out.append(f"GPU 占用: {format_metric(nv.util_gpu, unit='%')}  ({translate_note_zh(WDDM_DEVICE_NOTE)})")
    elif nv:
        rx = nv.pcie_rx_kbs / 1024 if nv.pcie_rx_kbs is not None else None
        tx = nv.pcie_tx_kbs / 1024 if nv.pcie_tx_kbs is not None else None
        pstate = f"P{nv.pstate}" if nv.pstate is not None else "P 未知"
        throttle = translate_throttle_zh(nv.throttle)
        t_str = f"  降频原因: {','.join(throttle)}" if throttle else ""
        out.append(
            f"GPU {format_metric(nv.util_gpu, unit='%')}  |  显存带宽 {format_metric(nv.util_mem, unit='%')}  |  "
            f"温度 {format_metric(nv.temp, unit='°C')}  |  功耗 {format_metric(nv.power_w, '.0f')}/{format_metric(nv.power_limit_w, '.0f')} W  |  "
            f"{pstate}  |  核心 {format_metric(nv.sm_clock)}/{format_metric(nv.sm_clock_max)} MHz  |  "
            f"显存 {format_metric(nv.mem_clock)} MHz  |  PCIe ↓{format_metric(rx, '.0f')} ↑{format_metric(tx, '.0f')} MB/s{t_str}"
        )

    out.append("")
    shown = s.procs[:limit]
    out.append(f"{'PID':>8}  {'进程名':<24} {'分类':<12} {'专用显存':>10} {'共享内存':>10} {'分页(估)':>10} {'GPU%':>6}  内部负载 / 模型")
    out.append("-" * 108)
    for p in shown:
        wddm = has_wddm_counters(s, p)
        sh = gb(p.gpu.shared) if has_shared_counters(s, p) and p.gpu.shared >= 1 << 20 else ""
        pg = gb(p.gpu.paged_out) if wddm and p.gpu.paged_out >= 1 << 20 else ""
        if wddm and "shared" not in p.gpu.available:
            sh = "N/A"
        if wddm and not p.gpu.paged_available:
            pg = "N/A"
        pct = f"{p.gpu.gpu_pct:.0f}%" if has_engine_counters(s, p) else "n/a"
        out.append(
            f"{p.pid_label:>8}  {p.name[:24]:<24} {kind_label_zh(p.kind):<12} "
            f"{vram_label_zh(p.gpu):>10} {sh:>10} {pg:>10} {pct:>6}  {translate_inside_zh(p)}"
        )

    for p in s.procs:
        if not p.llm:
            continue
        out.append("")
        out.append(f"[{p.name} (PID {p.pid_label})] 显存: {vram_label_zh(p.gpu)}")
        for i, g in enumerate(p.llm.models):
            ev = translate_evidence_zh(p.llm.files[i].evidence if i < len(p.llm.files) else "")
            out.append(
                f"  模型: {p.llm.label(i)}  [{g.arch} · {g.params_label} · {g.quant} · {g.n_layers}层 · 上下文 {g.ctx_train}]"
                f"  ({os.path.basename(g.path)}, 证据: {ev})"
            )
        for seg in p.llm.segments:
            out.append(f"  {gb(seg.bytes):>9}  {translate_segment_label_zh(seg.label, seg.kind)}")
        if p.llm.server:
            sv = p.llm.server
            out.append(
                f"  本地服务: {sv.kind} {sv.url}  ctx={sv.n_ctx or '?'}  "
                f"槽位={sv.slots_busy if sv.slots_busy is not None else '?'}/{sv.slots_total if sv.slots_total is not None else '?'}"
                + (f"  生成={sv.gen_tok_s:.1f} tok/s" if sv.gen_tok_s else "")
            )
        for n in p.llm.notes:
            out.append(f"  • {translate_note_zh(n)}")

    if host_sample is not None:
        out.append("")
        out.append("=== 系统内存与 CPU 概览 ===")
        out.append(
            f"物理内存: {gb(host_sample.ram_used)} / {gb(host_sample.ram_total)} "
            f"(可用 {gb(host_sample.ram_available)})    虚拟内存(Commit): {gb(host_sample.swap_used)} / {gb(host_sample.swap_total)}"
        )
        out.append(
            f"CPU 总占用: {host_sample.cpu_pct:.1f}%  ({host_sample.physical or '?'} 物理核心 / {host_sample.logical} 逻辑线程)"
        )
    return "\n".join(out)


def _fmt_diff_bytes(v: Optional[float]) -> str:
    if v is None:
        return "N/A"
    return gb(v)


def _fmt_diff_signed(v: Optional[float]) -> str:
    if v is None:
        return "N/A"
    if abs(v) < (1 << 20) // 2:
        return "0 MB"
    return ("+" if v >= 0 else "-") + gb(abs(v))


def format_diff_zh(d: dict) -> str:
    """将 engine.diff.diff() 的结果字典格式化为中文对比报告。"""
    device_labels = (
        ("vram_used", "专用显存已用"),
        ("shared_used", "共享内存已用"),
        ("attributed", "已归属到进程"),
        ("unattributed", "未归属显存"),
    )
    match_zh = {"pid": "同PID", "port": "同端口", "name": "同名", "new": "新增", "gone": "已退出"}
    when = f" · 间隔 {d['seconds']} 秒" if d.get("seconds") is not None else ""
    out = [
        f"=== 快照差异对比: {d.get('gpu') or '未知显卡'} ({d.get('backend')}{when}) ===",
        "说明：实测系统计数器独立对比，LLM 运行时估算项单独列出且不计入实测总和。",
    ]
    if d.get("adapter_note"):
        out.append(f"注意：{d['adapter_note']}")

    out += ["", f"{'设备指标 (实测)':<20}{'变化前':>12}{'变化后':>12}{'差值':>12}"]
    out.append("-" * 58)
    for key, label in device_labels:
        c = d["device"][key]
        out.append(f"{label:<20}{_fmt_diff_bytes(c['before']):>12}{_fmt_diff_bytes(c['after']):>12}{_fmt_diff_signed(c['delta']):>12}")

    # 筛选变化 >= 16 MiB 或模型文件变更的进程
    from .engine.diff import _changed, _moved, _pid, NOISE

    procs = [p for p in d["processes"] if _changed(p)]
    out += ["", f"{'进程名':<22}{'PID':>12}  {'状态':<8}{'变化前':>11}{'变化后':>11}{'显存变化':>11}{'共享变化':>11}"]
    out.append("-" * 92)
    for p in procs:
        v, s = p["measured"]["vram_bytes"], p["measured"]["shared_bytes"]
        before = "未列出" if p["match"] == "new" else _fmt_diff_bytes(v["before"])
        after = "未列出" if p["match"] == "gone" else _fmt_diff_bytes(v["after"])
        m_txt = match_zh.get(p["match"], p["match"])
        out.append(
            f"{(p['name'] or '?')[:21]:<22}{_pid(p):>12}  {m_txt:<8}{before:>11}{after:>11}"
            f"{_fmt_diff_signed(v['delta']):>11}{_fmt_diff_signed(s['delta']):>11}"
        )
    if not procs:
        out.append("(没有变化幅度达到 16 MB 以上的进程)")

    for p in procs:
        detail: List[str] = []
        r = p.get("runtime")
        if r:
            n = r["n_ctx"]
            if n["before"] != n["after"]:
                detail.append(f"  上下文长度: {n['before'] if n['before'] is not None else 'N/A'} -> {n['after'] if n['after'] is not None else 'N/A'}")
            for kind, s in r["segments"].items():
                if _moved(s):
                    detail.append(
                        f"  {SEG_LABELS_ZH.get(kind, kind):<10} {_fmt_diff_bytes(s['before']):>10} -> {_fmt_diff_bytes(s['after']):>10}  {_fmt_diff_signed(s['delta'])}"
                    )
        for verb, key in (("新增模型文件", "added"), ("移除模型文件", "removed")):
            for f in p["model_files"][key]:
                detail.append(f"  {verb}: {f['path']}")
        if detail:
            out += ["", f"• {p['name']} (PID {_pid(p)})"] + detail
    return "\n".join(out)


def _fmt_summary_val(v: Any, kind: str) -> str:
    if v is None:
        return "n/a"
    if kind == "bytes":
        return gb(v)
    if kind == "pct":
        return f"{v:.1f}%"
    if kind == "temp":
        return f"{v:.0f} °C"
    return f"{v:.0f} W"


def _fmt_span_zh(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}小时{m:02d}分{s:02d}秒"
    if m:
        return f"{m}分{s:02d}秒"
    return f"{s}秒"


def _fmt_when(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def format_summary_zh(d: dict, top: int = 12) -> str:
    """将 engine.summary.summarize() 的字典格式化为中文录制汇总报告。"""
    metric_label_zh = {
        "VRAM used": "专用显存占用",
        "Shared GPU memory": "共享内存 (RAM)",
        "System RAM used": "系统物理内存",
        "GPU utilization": "GPU 占用率",
        "Memory bandwidth": "显存带宽占用",
        "Encoder": "视频编码器",
        "Decoder": "视频解码器",
        "Temperature": "GPU 温度",
        "Power": "GPU 功耗",
        "CPU utilization": "CPU 占用率",
    }
    out = [f"=== 录制文件汇总报告：共 {d['samples']} 个采样点，分为 {len(d['runs'])} 段运行区间 ==="]
    if d.get("skipped_lines"):
        out.append(f"已跳过 {d['skipped_lines']} 行无法解析的记录。")
    out.append("统计值均基于实际采样数据（缺失读数自动忽略，不计为 0）。")

    for i, r in enumerate(d["runs"], 1):
        total = f" · 总显存 {gb(r['vram_total'])}" if r.get("vram_total") else ""
        out += [
            "",
            f"【区间 {i}】{r.get('gpu') or '未知显卡'} ({r.get('backend')}{total})",
            f"采样数: {r['samples']}  |  时长: {_fmt_span_zh(r['seconds'])}  |  {_fmt_when(r['start'])} ~ {_fmt_when(r['end'])}",
        ]
        if r.get("metrics"):
            out += ["", f"{'指标名称':<22}{'平均值':>12}{'峰值':>12}{'有效样本':>12}"]
            out.append("-" * 60)
            for m in r["metrics"].values():
                lbl = metric_label_zh.get(m["label"], m["label"])
                if m.get("source"):
                    lbl += f" ({m['source']})"
                out.append(
                    f"{lbl[:21]:<22}{_fmt_summary_val(m['avg'], m['unit']):>12}"
                    f"{_fmt_summary_val(m['peak'], m['unit']):>12} {m['readings']:>6}/{r['samples']:<4}"
                )
            vram = r["metrics"].get("vram_used")
            if vram and vram.get("peak_at") is not None:
                out.append(f"显存峰值出现时间: {_fmt_when(vram['peak_at'])}")
        procs = r.get("processes", [])[:top]
        if procs:
            out += ["", f"{'高频/高显存进程 (同名进程求和)':<32}{'峰值显存':>12}{'峰值GPU%':>10}{'出现次数':>10}"]
            out.append("-" * 68)
            for p in procs:
                out.append(
                    f"{p['name'][:31]:<32}{_fmt_summary_val(p['peak_vram_bytes'], 'bytes'):>12}"
                    f"{_fmt_summary_val(p['peak_gpu_pct'], 'pct'):>10} {p['samples_seen']:>5}/{r['samples']:<4}"
                )
    return "\n".join(out)


def _fmt_compare_cell(v: Any, unit: str) -> str:
    if v is None:
        return "n/a"
    if unit == "bytes":
        return gb(v)
    return f"{float(v):.3f}".rstrip("0").rstrip(".") + " 秒"


def _fmt_compare_signed(v: Any, unit: str) -> str:
    if v is None:
        return "n/a"
    if unit == "bytes":
        if gb(abs(v)) == "0 MB":
            return "0 MB"
        return ("+" if v > 0 else "-") + gb(abs(v))
    txt = f"{float(abs(v)):.3f}".rstrip("0").rstrip(".") + " 秒"
    if txt == "0 秒":
        return txt
    return ("+" if v > 0 else "-") + txt


def format_compare_zh(d: dict) -> str:
    """将 engine.compare.compare_paths() 的结果字典格式化为中文 A/B 对比报告。"""
    label_zh = {
        "Peak VRAM used": "峰值显存占用",
        "Average VRAM used": "平均显存占用",
        "Peak shared GPU memory": "峰值共享内存 (RAM)",
        "Peak system RAM used": "峰值系统内存",
    }
    out = ["=== 双录制文件 A/B 性能对比 ==="]
    for w in d.get("warnings", []):
        out.append(f"注意：{w}")
    for role, zh in (("baseline", "基线 A"), ("candidate", "候选 B")):
        run = d[role]
        out.append(
            f"{zh} (区间 {run['run']}): {run.get('gpu') or '未知显卡'} ({run.get('backend')}) · "
            f"{run['samples']} 样本 · {_fmt_span_zh(run['seconds'])}"
        )

    out += ["", f"{'对比指标':<28}{'基线 A':>12}{'候选 B':>12}{'变化量':>12}"]
    out.append("-" * 66)
    for m in d["metrics"]:
        u = m["unit"]
        lbl = label_zh.get(m["label"], m["label"])
        if lbl.startswith("Time above "):
            lbl = lbl.replace("Time above ", "超过阈值时长 ")
        out.append(
            f"{lbl[:27]:<28}{_fmt_compare_cell(m['baseline'], u):>12}"
            f"{_fmt_compare_cell(m['candidate'], u):>12}{_fmt_compare_signed(m['change'], u):>12}"
        )

    groups = d.get("groups", [])
    if not groups:
        out.append("\n两次录制均未检测到进程显存记录。")
        return "\n".join(out)

    out += ["", f"{'进程分组':<28}{'基线峰值':>12}{'候选峰值':>12}{'变化量':>12}  备注"]
    out.append("-" * 76)
    for g in groups:
        side = {"both": "", "baseline": "仅基线存在", "candidate": "仅候选存在"}.get(g["side"], g["side"])
        out.append(
            f"{(g['name'] or '?')[:27]:<28}{_fmt_compare_cell(g['baseline_peak_vram_bytes'], 'bytes'):>12}"
            f"{_fmt_compare_cell(g['candidate_peak_vram_bytes'], 'bytes'):>12}"
            f"{_fmt_compare_signed(g['change_vram_bytes'], 'bytes'):>12}  {side}"
        )
    return "\n".join(out)
