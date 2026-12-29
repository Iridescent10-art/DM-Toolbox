# -*- coding: utf-8 -*-
"""
双显卡识别与实时显存遥测引擎 (GPU Probe)
========================================
复用 apps/app7_gputaskman/engine (DXGI + PDH + NVML/AMD SMI/ADL + ProcInspector)，并增强：
1. 调用 Windows 原生 IDXGIFactory6::EnumAdapterByGpuPreference 精确获取系统指定的
   「节能显卡 (MinPower / iGPU)」与「高性能显卡 (HighPerf / dGPU)」LUID，不再靠猜；
2. 过滤软件渲染器 (Microsoft Basic Render Driver) 与虚拟显示驱动 (ROOT\\DISPLAY\\*)；
3. 同时采集 dGPU 与 iGPU 的实时显存、温度、功耗、占用与每个进程的逐卡显存归属。
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Ensure workspace root is importable for apps.app7_gputaskman.engine
_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from apps.app7_gputaskman.engine.collector import (
    Collector,
    ProcRow,
    Snapshot,
    enumerate_adapters,
)
from apps.app7_gputaskman.engine.dxgi import (
    VENDOR_AMD,
    VENDOR_INTEL,
    VENDOR_NVIDIA,
    VENDOR_QUALCOMM,
    Adapter,
)

MiB = 1 << 20
GiB = 1 << 30

# DXGI_GPU_PREFERENCE constants
DXGI_GPU_PREFERENCE_UNSPECIFIED = 0
DXGI_GPU_PREFERENCE_MINIMUM_POWER = 1
DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE = 2


class _GUID(ctypes.Structure):
    _fields_ = [
        ("d1", wintypes.DWORD),
        ("d2", wintypes.WORD),
        ("d3", wintypes.WORD),
        ("d4", ctypes.c_ubyte * 8),
    ]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", wintypes.UINT),
        ("DeviceId", wintypes.UINT),
        ("SubSysId", wintypes.UINT),
        ("Revision", wintypes.UINT),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _LUID),
        ("Flags", wintypes.UINT),
    ]


_IID_IDXGIFactory6 = _GUID(
    0xC1B6694F, 0xFF09, 0x44A9,
    (ctypes.c_ubyte * 8)(0xB0, 0x3C, 0x77, 0x90, 0x0A, 0x0A, 0x1D, 0x17),
)
_IID_IDXGIAdapter1 = _GUID(
    0x29038F61, 0x3839, 0x4626,
    (ctypes.c_ubyte * 8)(0x91, 0xFD, 0x08, 0x68, 0x79, 0x01, 0x1A, 0x05),
)


def _vcall(obj: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


def query_dxgi_preference_luids() -> Tuple[Optional[int], Optional[int]]:
    """
    通过 IDXGIFactory6::EnumAdapterByGpuPreference 查询 Windows 原生判定的
    (min_power_luid, high_perf_luid)。
    """
    if sys.platform != "win32":
        return None, None
    try:
        dxgi = ctypes.WinDLL("dxgi")
        fac = ctypes.c_void_p()
        hr = dxgi.CreateDXGIFactory1(ctypes.byref(_IID_IDXGIFactory6), ctypes.byref(fac))
        if hr != 0 or not fac.value:
            return None, None
        try:
            enum_pref = _vcall(
                fac, 29, ctypes.c_long,
                wintypes.UINT, wintypes.UINT,
                ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
            )
            results: Dict[int, Optional[int]] = {
                DXGI_GPU_PREFERENCE_MINIMUM_POWER: None,
                DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE: None,
            }
            for pref in (DXGI_GPU_PREFERENCE_MINIMUM_POWER, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE):
                # 跳过软件渲染器，取第一个物理适配器
                for idx in range(8):
                    ad = ctypes.c_void_p()
                    hr2 = enum_pref(fac, idx, pref, ctypes.byref(_IID_IDXGIAdapter1), ctypes.byref(ad))
                    if hr2 != 0 or not ad.value:
                        break
                    try:
                        desc = _DESC1()
                        _vcall(ad, 10, ctypes.c_long, ctypes.POINTER(_DESC1))(ad, ctypes.byref(desc))
                        is_software = bool(desc.Flags & 2)  # DXGI_ADAPTER_FLAG_SOFTWARE
                        if not is_software:
                            luid = (int(desc.AdapterLuid.HighPart) << 32) | (int(desc.AdapterLuid.LowPart) & 0xFFFFFFFF)
                            results[pref] = luid
                            break
                    finally:
                        _vcall(ad, 2, wintypes.ULONG)(ad)
            return (
                results[DXGI_GPU_PREFERENCE_MINIMUM_POWER],
                results[DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE],
            )
        finally:
            _vcall(fac, 2, wintypes.ULONG)(fac)
    except Exception:
        return None, None


def is_integrated_adapter(adapter: Adapter) -> bool:
    """准确识别 Intel / AMD Ryzen APU / Qualcomm 核显（弥补上游仅判断 Intel/Qualcomm 的缺口）。"""
    if adapter.software or adapter.root_display:
        return False
    if adapter.integrated_gpu:
        return True
    name_low = (adapter.name or "").lower()
    # AMD Ryzen 核显常见特征：dedicated <= 2 GiB 且 shared > dedicated，或名为 Radeon(TM) Graphics / Vega
    if adapter.vendor_id == VENDOR_AMD:
        if adapter.dedicated_vram <= (2 * GiB) and adapter.shared_system > adapter.dedicated_vram:
            if any(k in name_low for k in ("radeon(tm) graphics", "radeon graphics", "vega", "780m", "760m", "680m", "660m", "890m", "880m")):
                return True
            if adapter.dedicated_vram <= (1 * GiB):
                return True
    if adapter.vendor_id in (VENDOR_INTEL, VENDOR_QUALCOMM):
        if adapter.dedicated_vram <= (1 * GiB) and adapter.shared_system > adapter.dedicated_vram:
            return True
    return False


def filter_physical_adapters(adapters: List[Adapter]) -> List[Adapter]:
    """过滤软件渲染器和虚拟显示器 (ROOT\\DISPLAY\\*)，仅保留真实物理显卡。"""
    return [a for a in adapters if not a.software and not a.root_display]


def classify_gpu_roles(
    adapters: List[Adapter],
    min_power_luid: Optional[int] = None,
    high_perf_luid: Optional[int] = None,
) -> Tuple[Optional[Adapter], Optional[Adapter]]:
    """
    从物理显卡列表中确定 (dgpu, igpu)。
    优先采用 Windows IDXGIFactory6 的真实偏好判定，再用显存/核显启发式兜底。
    """
    physical = filter_physical_adapters(adapters)
    if not physical:
        return None, None

    by_luid = {a.luid: a for a in physical}
    dgpu: Optional[Adapter] = by_luid.get(high_perf_luid) if high_perf_luid is not None else None
    igpu: Optional[Adapter] = by_luid.get(min_power_luid) if min_power_luid is not None else None

    if len(physical) == 1:
        only = physical[0]
        if is_integrated_adapter(only):
            return None, only
        return only, None

    # 兜底或当 Windows 返回同一个 LUID 时（例如单显插口配置异常），按显存与核显属性区分
    if dgpu is None or igpu is None or dgpu.luid == igpu.luid:
        igpus = [a for a in physical if is_integrated_adapter(a)]
        dgpus = [a for a in physical if not is_integrated_adapter(a)]
        if dgpus:
            dgpu = max(dgpus, key=lambda a: (a.vendor_id == VENDOR_NVIDIA, a.dedicated_vram))
        else:
            dgpu = max(physical, key=lambda a: a.dedicated_vram)
        remaining = [a for a in physical if a.luid != dgpu.luid]
        if igpus:
            igpu = min(igpus, key=lambda a: a.dedicated_vram)
        elif remaining:
            igpu = min(remaining, key=lambda a: a.dedicated_vram)
        else:
            igpu = None

    return dgpu, igpu


@dataclass
class GpuDeviceSummary:
    role: str                    # "dgpu" | "igpu"
    name: str
    vendor: str
    luid: int
    vram_total_mb: float
    vram_used_mb: float
    shared_used_mb: float
    shared_total_mb: float
    temp_c: Optional[float] = None
    power_w: Optional[float] = None
    power_limit_w: Optional[float] = None
    util_gpu: Optional[float] = None
    driver: str = ""
    process_count: int = 0

    @property
    def vram_free_mb(self) -> float:
        return max(0.0, self.vram_total_mb - self.vram_used_mb)

    @property
    def vram_pct(self) -> float:
        if self.vram_total_mb <= 0:
            return 0.0
        return min(100.0, max(0.0, self.vram_used_mb / self.vram_total_mb * 100.0))


@dataclass
class RawProcGpuUsage:
    pid: int
    name: str
    kind: str
    runtimes: List[str] = field(default_factory=list)
    inside: str = ""
    exe_path: str = ""
    cmdline: List[str] = field(default_factory=list)
    dgpu_vram_mb: float = 0.0
    dgpu_shared_mb: float = 0.0
    dgpu_pct: float = 0.0
    igpu_vram_mb: float = 0.0
    igpu_shared_mb: float = 0.0
    igpu_pct: float = 0.0

    @property
    def on_dgpu(self) -> bool:
        return self.dgpu_vram_mb >= 1.0 or self.dgpu_pct >= 0.5

    @property
    def on_igpu(self) -> bool:
        return self.igpu_vram_mb >= 1.0 or self.igpu_shared_mb >= 16.0 or self.igpu_pct >= 0.5

    @property
    def actual_gpu(self) -> str:
        if self.on_dgpu and self.on_igpu:
            return "both"
        if self.on_dgpu:
            return "dgpu"
        if self.on_igpu:
            return "igpu"
        return "none"


@dataclass
class DualGpuTelemetry:
    taken_at: float
    dgpu: Optional[GpuDeviceSummary]
    igpu: Optional[GpuDeviceSummary]
    processes: List[RawProcGpuUsage] = field(default_factory=list)
    has_dual_gpu: bool = False
    error: str = ""


def _summarize_snapshot(snap: Snapshot, role: str) -> GpuDeviceSummary:
    ad = snap.adapter
    nv = snap.nv
    vram_total = (snap.vram_total or (ad.dedicated_vram if ad else 0)) / MiB
    vram_used = (
        (nv.mem_used if (nv and nv.mem_used is not None) else snap.vram_used) or 0
    ) / MiB
    shared_used = (snap.shared_used or 0) / MiB
    shared_total = (ad.shared_system if ad else 0) / MiB
    return GpuDeviceSummary(
        role=role,
        name=ad.name if ad else (nv.name if nv else "Unknown GPU"),
        vendor=ad.vendor if ad else "",
        luid=ad.luid if ad else 0,
        vram_total_mb=vram_total,
        vram_used_mb=vram_used,
        shared_used_mb=shared_used,
        shared_total_mb=shared_total,
        temp_c=nv.temp if nv else None,
        power_w=nv.power_w if nv else None,
        power_limit_w=nv.power_limit_w if nv else None,
        util_gpu=nv.util_gpu if nv else None,
        driver=snap.driver or "",
        process_count=len(snap.procs),
    )


class DualGpuProbe:
    """
    同时跟踪物理独显 (dGPU) 与核显 (iGPU) 的轻量采样器。
    复用了 gputaskman 的 Collector（DXGI + PDH + NVML/AMD + ProcInspector），
    并在同一个快照周期里将两张卡上的进程占用按 PID 合并。
    """

    def __init__(self) -> None:
        self._dgpu_collector: Optional[Collector] = None
        self._igpu_collector: Optional[Collector] = None
        self._dgpu_adapter: Optional[Adapter] = None
        self._igpu_adapter: Optional[Adapter] = None
        self._initialized = False

    def _init_collectors(self) -> None:
        adapters = enumerate_adapters()
        min_luid, high_luid = query_dxgi_preference_luids()
        dgpu, igpu = classify_gpu_roles(adapters, min_luid, high_luid)
        self._dgpu_adapter = dgpu
        self._igpu_adapter = igpu

        # 按 ordered_adapters 索引映射回 Collector(gpu_index=...)
        from apps.app7_gputaskman.engine.collector import ordered_adapters

        ordered = ordered_adapters(adapters)
        luid_to_idx = {a.luid: i for i, a in enumerate(ordered)}

        if dgpu is not None and dgpu.luid in luid_to_idx:
            self._dgpu_collector = Collector(gpu_index=luid_to_idx[dgpu.luid])
        if igpu is not None and igpu.luid in luid_to_idx:
            self._igpu_collector = Collector(gpu_index=luid_to_idx[igpu.luid])
        self._initialized = True

    def sample(self) -> DualGpuTelemetry:
        if not self._initialized:
            self._init_collectors()

        now = time.time()
        dgpu_snap: Optional[Snapshot] = None
        igpu_snap: Optional[Snapshot] = None
        errors: List[str] = []

        if self._dgpu_collector is not None:
            try:
                dgpu_snap = self._dgpu_collector.sample()
            except Exception as exc:
                errors.append(f"独显采样失败: {exc}")

        if self._igpu_collector is not None:
            try:
                igpu_snap = self._igpu_collector.sample()
            except Exception as exc:
                errors.append(f"核显采样失败: {exc}")

        dgpu_sum = _summarize_snapshot(dgpu_snap, "dgpu") if dgpu_snap is not None else None
        igpu_sum = _summarize_snapshot(igpu_snap, "igpu") if igpu_snap is not None else None

        by_pid: Dict[int, RawProcGpuUsage] = {}

        def _merge_proc(row: ProcRow, is_dgpu: bool) -> None:
            if row.host or row.pid <= 4:
                return
            entry = by_pid.get(row.pid)
            if entry is None:
                entry = RawProcGpuUsage(
                    pid=row.pid,
                    name=row.name,
                    kind=row.kind,
                    runtimes=list(row.detail.runtimes) if row.detail else [],
                    inside=row.inside,
                    exe_path=(row.detail.exe if row.detail else "") or "",
                    cmdline=list(row.detail.cmdline) if (row.detail and row.detail.cmdline) else [],
                )
                by_pid[row.pid] = entry
            else:
                if not entry.exe_path and row.detail and row.detail.exe:
                    entry.exe_path = row.detail.exe
                if not entry.runtimes and row.detail and row.detail.runtimes:
                    entry.runtimes = list(row.detail.runtimes)
                if not entry.inside and row.inside:
                    entry.inside = row.inside

            ded_mb = (
                row.gpu.dedicated
                if (row.gpu.dedicated or 0) > 0
                else (row.gpu.wddm_dedicated_usage or 0)
            ) / MiB
            shr_mb = (
                row.gpu.shared
                if (row.gpu.shared or 0) > 0
                else (row.gpu.wddm_shared_usage or 0)
            ) / MiB
            pct = float(row.gpu.gpu_pct or 0.0)
            if is_dgpu:
                entry.dgpu_vram_mb = max(entry.dgpu_vram_mb, ded_mb)
                entry.dgpu_shared_mb = max(entry.dgpu_shared_mb, shr_mb)
                entry.dgpu_pct = max(entry.dgpu_pct, pct)
            else:
                entry.igpu_vram_mb = max(entry.igpu_vram_mb, ded_mb)
                entry.igpu_shared_mb = max(entry.igpu_shared_mb, shr_mb)
                entry.igpu_pct = max(entry.igpu_pct, pct)

        if dgpu_snap is not None:
            for row in dgpu_snap.procs:
                _merge_proc(row, True)
        if igpu_snap is not None:
            for row in igpu_snap.procs:
                _merge_proc(row, False)

        procs = sorted(
            by_pid.values(),
            key=lambda p: (p.dgpu_vram_mb, p.igpu_vram_mb + p.igpu_shared_mb * 0.25),
            reverse=True,
        )

        return DualGpuTelemetry(
            taken_at=now,
            dgpu=dgpu_sum,
            igpu=igpu_sum,
            processes=procs,
            has_dual_gpu=(dgpu_sum is not None and igpu_sum is not None),
            error="; ".join(errors),
        )

    def close(self) -> None:
        for col in (self._dgpu_collector, self._igpu_collector):
            if col is not None:
                try:
                    col.close()
                except Exception:
                    pass
        self._dgpu_collector = None
        self._igpu_collector = None
        self._initialized = False
