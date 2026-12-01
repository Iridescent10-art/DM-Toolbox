# -*- coding: utf-8 -*-
"""
Headless JXR -> Ultra HDR / PNG conversion backend for DM-Toolbox (app5_jxr).

Directly drives the native `JxrNative.dll` (libultrahdr 1.5.1 + libjpeg-turbo 3.2.0 + WIC JPEG-XR decode)
through ctypes -- the exact same C ABI the original C# `JxrConverter.exe` P/Invokes -- so all engines,
tone-mapping algorithms (libultrahdr / ACES / BT.2446), HDR peak read/override, EXIF/XMP pass-through and
multi-channel gain-map support are preserved 1:1 without launching any external GUI process.

ctypes releases the GIL during native calls, so a Python thread pool gives real parallel conversion.
"""

from __future__ import annotations

import ctypes
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

JXR_DIR = Path(__file__).resolve().parent
NATIVE_DLL_PATH = JXR_DIR / "native" / "JxrNative.dll"

SUPPORTED_EXTENSIONS = {
    ".jxr", ".wdp", ".hdp", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".heic", ".heif",
}

FORMAT_ULTRAHDR = 0
FORMAT_PNG = 1
TONEMAP_NAMES = ["libultrahdr (默认)", "ACES", "BT.2446"]

ERROR_TEXT = {
    0: "成功",
    1: "参数无效",
    2: "COM 初始化失败",
    3: "无法打开文件(文件损坏或不是有效的 JXR 图像)",
    4: "解码失败(文件损坏或无法读取图像数据)",
    5: "无效的色彩配置/不支持的像素格式",
    6: "元数据处理失败",
    7: "Ultra HDR 编码失败",
    8: "输出文件写入失败",
    9: "文件 I/O 错误",
    10: "内存不足",
    11: "内部错误",
}


def describe_error(code: int) -> str:
    return ERROR_TEXT.get(code, f"未知错误({code})")


class JxrConvertOptions(ctypes.Structure):
    _fields_ = [
        ("Quality", ctypes.c_int),
        ("ToneMapMode", ctypes.c_int),
        ("PeakNits", ctypes.c_float),
        ("PreserveMetadata", ctypes.c_int),
        ("MultiChannelGainmap", ctypes.c_int),
        ("Preset", ctypes.c_int),
        ("RewriteOnly", ctypes.c_int),
    ]


class JxrConvertInfo(ctypes.Structure):
    _fields_ = [
        ("Width", ctypes.c_int),
        ("Height", ctypes.c_int),
        ("InputPixelFormat", ctypes.c_wchar * 64),
        ("PeakNitsUsed", ctypes.c_float),
        ("GainMapWidth", ctypes.c_int),
        ("GainMapHeight", ctypes.c_int),
        ("ElapsedMs", ctypes.c_double),
    ]


_dll_lock = threading.Lock()
_dll: Optional[ctypes.WinDLL] = None


def load_native() -> ctypes.WinDLL:
    """Lazily load JxrNative.dll (thread-safe)."""
    global _dll
    with _dll_lock:
        if _dll is not None:
            return _dll
        if not NATIVE_DLL_PATH.exists():
            raise FileNotFoundError(f"未找到原生转换库：{NATIVE_DLL_PATH}")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(NATIVE_DLL_PATH.parent))
            except OSError:
                pass
        dll = ctypes.WinDLL(str(NATIVE_DLL_PATH))
        conv_args = [
            ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.POINTER(JxrConvertOptions),
            ctypes.POINTER(JxrConvertInfo), ctypes.c_wchar_p, ctypes.c_int,
        ]
        for fn in (dll.jxr_convert_to_uhdr, dll.jxr_convert_to_png):
            fn.argtypes = conv_args
            fn.restype = ctypes.c_int
        dll.jxr_get_library_version.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
        dll.jxr_get_library_version.restype = ctypes.c_int
        stat_args = [
            ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.c_wchar_p, ctypes.c_int,
        ]
        for fn in (dll.jxr_uhdr_stat, dll.jxr_hdr_stat):
            fn.argtypes = stat_args
            fn.restype = ctypes.c_int
        _dll = dll
        return dll


def native_available() -> bool:
    return NATIVE_DLL_PATH.exists()


def get_library_version() -> str:
    try:
        dll = load_native()
        buf = ctypes.create_unicode_buffer(128)
        dll.jxr_get_library_version(buf, 128)
        return buf.value
    except Exception:
        return ""


@dataclass
class ConvertParams:
    output_format: int = FORMAT_ULTRAHDR
    tone_map: int = 0
    quality: int = 95
    peak_nits: float = 0.0
    preserve_metadata: bool = True
    multi_channel_gainmap: bool = False


@dataclass
class ConvertResult:
    code: int = -1
    error: str = ""
    width: int = 0
    height: int = 0
    color_space: str = "-"
    peak_nits: float = 0.0
    elapsed_ms: float = 0.0
    output_path: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0

    @property
    def message(self) -> str:
        if self.ok:
            return f"{self.width}x{self.height} · {self.elapsed_ms:.0f} ms"
        base = describe_error(self.code)
        return f"{base}: {self.error}" if self.error else base


def convert_file(input_path: str, output_path: str, params: ConvertParams) -> ConvertResult:
    """Convert a single image synchronously (safe to call from worker threads)."""
    res = ConvertResult(output_path=output_path)
    try:
        dll = load_native()
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        opts = JxrConvertOptions(
            Quality=int(max(1, min(100, params.quality))),
            ToneMapMode=int(params.tone_map),
            PeakNits=float(params.peak_nits),
            PreserveMetadata=1 if params.preserve_metadata else 0,
            MultiChannelGainmap=1 if params.multi_channel_gainmap else 0,
            Preset=0,
            RewriteOnly=0,
        )
        info = JxrConvertInfo()
        err = ctypes.create_unicode_buffer(1024)
        fn = dll.jxr_convert_to_png if params.output_format == FORMAT_PNG else dll.jxr_convert_to_uhdr
        code = fn(str(input_path), str(output_path), ctypes.byref(opts), ctypes.byref(info), err, 1024)
        res.code = int(code)
        res.error = err.value or ""
        res.width = int(info.Width)
        res.height = int(info.Height)
        res.color_space = info.InputPixelFormat or "-"
        res.peak_nits = float(info.PeakNitsUsed)
        res.elapsed_ms = float(info.ElapsedMs)
    except Exception as exc:  # noqa: BLE001
        res.code = 11
        res.error = str(exc)
    return res


def read_hdr_peak(input_path: str) -> Optional[float]:
    """Read HDR max nits via the native stat call (None when unavailable)."""
    try:
        dll = load_native()
        mean, mx, mn = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
        w, h = ctypes.c_int(), ctypes.c_int()
        err = ctypes.create_unicode_buffer(256)
        code = dll.jxr_hdr_stat(str(input_path), ctypes.byref(mean), ctypes.byref(mx), ctypes.byref(mn),
                                ctypes.byref(w), ctypes.byref(h), err, 256)
        return float(mx.value) if code == 0 else None
    except Exception:
        return None


def collect_images(paths: List[str]) -> List[str]:
    """Expand files / folders (recursive) into supported image file paths (de-duplicated, order kept)."""
    out: List[str] = []
    seen = set()
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for root, _dirs, files in os.walk(p):
                for name in sorted(files):
                    fp = Path(root) / name
                    if fp.suffix.lower() in SUPPORTED_EXTENSIONS:
                        key = str(fp).lower()
                        if key not in seen:
                            seen.add(key)
                            out.append(str(fp))
        elif p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS:
            key = str(p).lower()
            if key not in seen:
                seen.add(key)
                out.append(str(p))
    return out


@dataclass
class BatchSummary:
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    cancelled: int = 0
    duration_ms: float = 0.0


class ConversionBatch:
    """
    Background batch runner: N worker threads pull tasks, report per-task status via callbacks,
    and can be stopped safely (running natives finish, queued tasks are cancelled).
    Callbacks are invoked from worker threads -- GUI layers must marshal them with Qt signals.
    """

    def __init__(
        self,
        tasks: List[tuple],            # (row_id, input_path, output_path)
        params: ConvertParams,
        concurrency: int = 1,
        on_started: Optional[Callable[[int], None]] = None,
        on_finished: Optional[Callable[[int, ConvertResult], None]] = None,
        on_done: Optional[Callable[[BatchSummary], None]] = None,
    ):
        self.tasks = list(tasks)
        self.params = params
        self.concurrency = max(1, int(concurrency))
        self.on_started = on_started
        self.on_finished = on_finished
        self.on_done = on_done
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.summary = BatchSummary(total=len(self.tasks))

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._thread = threading.Thread(target=self._run, name="jxr-batch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _worker(self, task: tuple) -> None:
        row_id, src, dst = task
        if self._stop.is_set():
            with self._lock:
                self.summary.cancelled += 1
            if self.on_finished:
                self.on_finished(row_id, ConvertResult(code=-2, error="已取消", output_path=dst))
            return
        if self.on_started:
            self.on_started(row_id)
        res = convert_file(src, dst, self.params)
        with self._lock:
            if res.ok:
                self.summary.succeeded += 1
            else:
                self.summary.failed += 1
        if self.on_finished:
            self.on_finished(row_id, res)

    def _run(self) -> None:
        import time
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="jxr-conv") as pool:
            futures = [pool.submit(self._worker, t) for t in self.tasks]
            for f in futures:
                try:
                    f.result()
                except Exception:
                    pass
        self.summary.duration_ms = (time.perf_counter() - t0) * 1000.0
        if self.on_done:
            self.on_done(self.summary)
