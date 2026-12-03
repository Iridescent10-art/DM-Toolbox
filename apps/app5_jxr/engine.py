# -*- coding: utf-8 -*-
"""
Headless JXR -> Ultra HDR / 16-bit HDR PNG / SDR PNG conversion backend for DM-Toolbox (app5_jxr).

Drives the native `JxrNative.dll` (libultrahdr 1.5.1 + libjpeg-turbo 3.2.0 + WIC JPEG-XR decode)
through ctypes, supporting:
- Fast native pipeline (`jxr_convert_to_uhdr` / `jxr_convert_to_png`)
- Full `libultrahdr 1.5.1` C API encoding (independent gainmap quality, scale factor, gamma,
  min/max content boost, target display peak brightness, quality/realtime preset)
- W3C PNG Third Edition (2025) 16-bit Rec.2020 PQ HDR PNG (`cICP` + `mDCV` + `cLLI` + `eXIf`)
- NumPy-vectorized SDR-to-HDR highlight expansion, exposure/saturation/white-level & resize.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import struct
import threading
import time
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import numpy as np

JXR_DIR = Path(__file__).resolve().parent
NATIVE_DLL_PATH = JXR_DIR / "native" / "JxrNative.dll"

SUPPORTED_EXTENSIONS = {
    ".jxr", ".wdp", ".hdp", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif",
}

FORMAT_ULTRAHDR = 0
FORMAT_PNG = 1
FORMAT_HDR_PNG = 2

TONEMAP_NAMES = ["libultrahdr (默认)", "ACES", "BT.2446"]
SDR_STRETCH_NAMES = ["柔和自然 (推荐)", "标准均衡", "强烈高光", "自定义微调…"]
SDR_STRETCH_PRESETS = (
    (0.45, 2.20),  # soft: preserves SDR midtones, smooth highlight bloom
    (0.30, 1.80),  # balanced: noticeable HDR lift on bright areas
    (0.18, 1.45),  # strong: aggressive highlight expansion
)

ENCODE_PRESET_NAMES = ["最佳画质 (默认)", "极速实时"]
GAINMAP_SCALE_OPTIONS = [
    (4, "1/4 (默认 · 省体积)"),
    (2, "1/2 (均衡)"),
    (1, "1/1 (全分辨率 · 无光晕)"),
]
MAX_BOOST_OPTIONS = [
    (0.0, "自动 (不限制)"),
    (2.0, "2.0x (柔和)"),
    (4.0, "4.0x (标准)"),
    (6.0, "6.0x (明亮)"),
    (8.0, "8.0x (强烈)"),
    (12.0, "12.0x (极限)"),
]
TARGET_PEAK_OPTIONS = [
    (0.0, "自动 (默认)"),
    (400.0, "400 nit"),
    (600.0, "600 nit"),
    (1000.0, "1000 nit"),
    (1600.0, "1600 nit"),
    (4000.0, "4000 nit"),
]
SDR_WHITE_OPTIONS = [
    (80.0, "80 nit (Windows scRGB 默认)"),
    (100.0, "100 nit (BT.709 标准)"),
    (203.0, "203 nit (ITU BT.2408 现代标准)"),
]
RESIZE_OPTIONS = [
    (0, "保持原尺寸"),
    (3840, "最长边 ≤ 3840 (4K)"),
    (2560, "最长边 ≤ 2560 (2K)"),
    (1920, "最长边 ≤ 1920 (1080p)"),
]

# libultrahdr 1.5.1 C API enums
UHDR_IMG_FMT_32bppRGBA8888 = 3
UHDR_IMG_FMT_64bppRGBAHalfFloat = 4
UHDR_CG_BT_709 = 0
UHDR_CT_LINEAR = 0
UHDR_CT_SRGB = 3
UHDR_CR_FULL_RANGE = 1
UHDR_HDR_IMG = 0
UHDR_SDR_IMG = 1
UHDR_BASE_IMG = 2
UHDR_GAIN_MAP_IMG = 3
UHDR_USAGE_REALTIME = 0
UHDR_USAGE_BEST_QUALITY = 1

_SRGB_TO_LINEAR_LUT = np.array(
    [
        (i / 255.0) / 12.92 if (i / 255.0) <= 0.04045 else (((i / 255.0) + 0.055) / 1.055) ** 2.4
        for i in range(256)
    ],
    dtype=np.float32,
)

# ITU-R BT.709 -> BT.2020 linear RGB matrix (ITU-R BT.2087)
_BT709_TO_BT2020 = np.array(
    [
        [0.6274039, 0.3292830, 0.0433131],
        [0.0690973, 0.9195404, 0.0113623],
        [0.0163914, 0.0880133, 0.8955953],
    ],
    dtype=np.float32,
)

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


class UhdrErrorInfo(ctypes.Structure):
    _fields_ = [
        ("error_code", ctypes.c_int),
        ("has_detail", ctypes.c_int),
        ("detail", ctypes.c_char * 256),
    ]


class UhdrRawImage(ctypes.Structure):
    _fields_ = [
        ("fmt", ctypes.c_int),
        ("cg", ctypes.c_int),
        ("ct", ctypes.c_int),
        ("range", ctypes.c_int),
        ("w", ctypes.c_uint),
        ("h", ctypes.c_uint),
        ("planes", ctypes.c_void_p * 3),
        ("stride", ctypes.c_uint * 3),
    ]


class UhdrCompressedImage(ctypes.Structure):
    _fields_ = [
        ("data", ctypes.c_void_p),
        ("data_sz", ctypes.c_size_t),
        ("capacity", ctypes.c_size_t),
        ("cg", ctypes.c_int),
        ("ct", ctypes.c_int),
        ("range", ctypes.c_int),
    ]


class UhdrMemBlock(ctypes.Structure):
    _fields_ = [
        ("data", ctypes.c_void_p),
        ("data_sz", ctypes.c_size_t),
        ("capacity", ctypes.c_size_t),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        u = uuid.UUID(s)
        return cls(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


_CLSID_WICImagingFactory = _GUID.from_str("{CACAF262-9370-4615-A13B-9F5539DA4C0A}")
_IID_IWICImagingFactory = _GUID.from_str("{EC5EC8A9-C395-4314-9C77-54D7A935FF70}")
_GUID_WIC128RGBAFloat = _GUID.from_str("{6FDDC324-4E03-4BFE-B185-3D77768DC91B}")
_GUID_WIC64RGBAHalf = _GUID.from_str("{6FDDC324-4E03-4BFE-B185-3D77768DC93A}")

_WIC_PF_NAMES = {
    "6fddc324-4e03-4bfe-b185-3d77768dc91b": "128bppRGBAFloat (scRGB)",
    "6fddc324-4e03-4bfe-b185-3d77768dc93a": "64bppRGBAHalf (scRGB)",
    "6fddc324-4e03-4bfe-b185-3d77768dc93b": "64bppPRGBAHalf (scRGB)",
    "6fddc324-4e03-4bfe-b185-3d77768dc942": "48bppRGBHalf (scRGB)",
    "6fddc324-4e03-4bfe-b185-3d77768dc91c": "32bppRGBA1010102",
    "6fddc324-4e03-4bfe-b185-3d77768dc914": "32bppBGRA",
    "6fddc324-4e03-4bfe-b185-3d77768dc90d": "24bppRGB",
    "6fddc324-4e03-4bfe-b185-3d77768dc90c": "24bppBGR",
}


def _guid_to_str(g: _GUID) -> str:
    b = (
        struct.pack(">IHH", g.Data1, g.Data2, g.Data3)
        + bytes(g.Data4)
    )
    return str(uuid.UUID(bytes=b))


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

        # libultrahdr 1.5.1 C API encoder/decoder bindings
        dll.is_uhdr_image.argtypes = [ctypes.c_void_p, ctypes.c_int]
        dll.is_uhdr_image.restype = ctypes.c_int

        dll.uhdr_create_encoder.argtypes = []
        dll.uhdr_create_encoder.restype = ctypes.c_void_p
        dll.uhdr_release_encoder.argtypes = [ctypes.c_void_p]
        dll.uhdr_release_encoder.restype = None
        dll.uhdr_enc_set_raw_image.argtypes = [ctypes.c_void_p, ctypes.POINTER(UhdrRawImage), ctypes.c_int]
        dll.uhdr_enc_set_raw_image.restype = UhdrErrorInfo
        dll.uhdr_enc_set_quality.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        dll.uhdr_enc_set_quality.restype = UhdrErrorInfo
        dll.uhdr_enc_set_gainmap_scale_factor.argtypes = [ctypes.c_void_p, ctypes.c_int]
        dll.uhdr_enc_set_gainmap_scale_factor.restype = UhdrErrorInfo
        dll.uhdr_enc_set_gainmap_gamma.argtypes = [ctypes.c_void_p, ctypes.c_float]
        dll.uhdr_enc_set_gainmap_gamma.restype = UhdrErrorInfo
        dll.uhdr_enc_set_min_max_content_boost.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float]
        dll.uhdr_enc_set_min_max_content_boost.restype = UhdrErrorInfo
        dll.uhdr_enc_set_target_display_peak_brightness.argtypes = [ctypes.c_void_p, ctypes.c_float]
        dll.uhdr_enc_set_target_display_peak_brightness.restype = UhdrErrorInfo
        dll.uhdr_enc_set_using_multi_channel_gainmap.argtypes = [ctypes.c_void_p, ctypes.c_int]
        dll.uhdr_enc_set_using_multi_channel_gainmap.restype = UhdrErrorInfo
        dll.uhdr_enc_set_preset.argtypes = [ctypes.c_void_p, ctypes.c_int]
        dll.uhdr_enc_set_preset.restype = UhdrErrorInfo
        dll.uhdr_enc_set_exif_data.argtypes = [ctypes.c_void_p, ctypes.POINTER(UhdrMemBlock)]
        dll.uhdr_enc_set_exif_data.restype = UhdrErrorInfo
        dll.uhdr_encode.argtypes = [ctypes.c_void_p]
        dll.uhdr_encode.restype = UhdrErrorInfo
        dll.uhdr_get_encoded_stream.argtypes = [ctypes.c_void_p]
        dll.uhdr_get_encoded_stream.restype = ctypes.POINTER(UhdrCompressedImage)

        dll.uhdr_create_decoder.argtypes = []
        dll.uhdr_create_decoder.restype = ctypes.c_void_p
        dll.uhdr_release_decoder.argtypes = [ctypes.c_void_p]
        dll.uhdr_release_decoder.restype = None
        dll.uhdr_dec_set_image.argtypes = [ctypes.c_void_p, ctypes.POINTER(UhdrCompressedImage)]
        dll.uhdr_dec_set_image.restype = UhdrErrorInfo
        dll.uhdr_dec_set_out_img_format.argtypes = [ctypes.c_void_p, ctypes.c_int]
        dll.uhdr_dec_set_out_img_format.restype = UhdrErrorInfo
        dll.uhdr_dec_set_out_color_transfer.argtypes = [ctypes.c_void_p, ctypes.c_int]
        dll.uhdr_dec_set_out_color_transfer.restype = UhdrErrorInfo
        dll.uhdr_dec_probe.argtypes = [ctypes.c_void_p]
        dll.uhdr_dec_probe.restype = UhdrErrorInfo
        dll.uhdr_decode.argtypes = [ctypes.c_void_p]
        dll.uhdr_decode.restype = UhdrErrorInfo
        dll.uhdr_get_decoded_image.argtypes = [ctypes.c_void_p]
        dll.uhdr_get_decoded_image.restype = ctypes.POINTER(UhdrRawImage)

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
    sdr_to_hdr: bool = False
    sdr_stretch_strength: int = 0
    # Ultra HDR advanced encoding
    encode_preset: int = 0            # 0 = best quality, 1 = realtime
    gainmap_scale: int = 4            # 4 (1/4), 2 (1/2), 1 (1/1)
    gainmap_quality: int = 95         # 60..100 (0 = follow base quality)
    gainmap_gamma: float = 1.0        # 0.50..2.00
    max_content_boost: float = 0.0    # 0.0 = auto, else max HDR headroom multiplier
    target_display_peak: float = 0.0  # 0.0 = auto, else nits (203..10000)
    # Color & geometry adjustments (all formats)
    exposure_ev: float = 0.0          # -1.5..+1.5 EV
    saturation: float = 1.0           # 0.70..1.50
    sdr_white_nits: float = 80.0      # 80 / 100 / 203
    max_dimension: int = 0            # 0 = original, else max(w, h)
    # SDR-to-HDR fine tuning (used when sdr_stretch_strength == 3, or blur always)
    sdr_knee: float = 0.45            # 0.10..0.80
    sdr_gamma: float = 2.20           # 1.00..3.00
    sdr_blur: int = 2                 # 0..8 px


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


def _is_hdr_source(input_path: str) -> bool:
    """Return True if the source file already carries HDR luminance (> 85 nit)."""
    peak = read_hdr_peak(input_path)
    if peak is not None and peak > 85.0:
        return True
    if Path(input_path).suffix.lower() in (".jpg", ".jpeg"):
        try:
            dll = load_native()
            mean, mx, mn = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
            w, h = ctypes.c_int(), ctypes.c_int()
            err = ctypes.create_unicode_buffer(256)
            code = dll.jxr_uhdr_stat(
                str(input_path), ctypes.byref(mean), ctypes.byref(mx), ctypes.byref(mn),
                ctypes.byref(w), ctypes.byref(h), err, 256,
            )
            if code == 0 and mx.value > 85.0:
                return True
        except Exception:
            pass
    return False


def _load_sdr_rgb_image(input_path: str):
    """Decode any SDR image to oriented RGB PIL.Image (with Qt fallback for HEIC/HEIF)."""
    from PIL import Image, ImageOps

    try:
        with Image.open(input_path) as raw_im:
            im = ImageOps.exif_transpose(raw_im)
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
                return Image.alpha_composite(bg, rgba).convert("RGB")
            return im.convert("RGB")
    except Exception:
        from PySide6.QtGui import QImage, QImageReader

        reader = QImageReader(str(input_path))
        reader.setAutoTransform(True)
        qimg = reader.read()
        if qimg.isNull():
            raise RuntimeError(f"无法解码 SDR 图像：{reader.errorString() or input_path}")
        qimg = qimg.convertToFormat(QImage.Format.Format_RGB888)
        w, h = qimg.width(), qimg.height()
        bpl = qimg.bytesPerLine()
        raw = bytes(qimg.constBits())[: h * bpl]
        return Image.frombytes("RGB", (w, h), raw, "raw", "RGB", bpl, 1)


def _extract_exif_bytes(input_path: str) -> Optional[bytes]:
    """Best-effort raw EXIF byte extraction via Pillow."""
    try:
        from PIL import Image

        with Image.open(input_path) as im:
            exif = im.info.get("exif")
            if isinstance(exif, (bytes, bytearray)) and len(exif) >= 6:
                return bytes(exif)
    except Exception:
        pass
    return None


def _com_call(ptr: ctypes.c_void_p, vtbl_idx: int, restype, argtypes, *args):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[vtbl_idx])
    return fn(ptr, *args)


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr:
        _com_call(ptr, 2, wintypes.ULONG, [])


def _decode_wic_scrgb(input_path: str) -> Tuple[np.ndarray, str]:
    """Decode any WIC-supported image (JXR/WDP/HDP/TIFF/PNG/JPG/...) to linear scRGB float32 (H,W,3)."""
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    hr_init = ole32.CoInitializeEx(None, 0x0)  # COINIT_MULTITHREADED
    should_uninit = hr_init in (0, 1)  # S_OK or S_FALSE; ignore RPC_E_CHANGED_MODE (0x80010106)
    factory = ctypes.c_void_p()
    decoder = ctypes.c_void_p()
    frame = ctypes.c_void_p()
    conv = ctypes.c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_WICImagingFactory), None, 1,
            ctypes.byref(_IID_IWICImagingFactory), ctypes.byref(factory),
        )
        if hr != 0:
            raise RuntimeError(f"WIC factory failed: 0x{hr & 0xFFFFFFFF:08X}")
        hr = _com_call(
            factory, 3, ctypes.c_long,
            [wintypes.LPCWSTR, ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)],
            str(input_path), None, 0x80000000, 0, ctypes.byref(decoder),
        )
        if hr != 0:
            raise RuntimeError(f"WIC open failed: 0x{hr & 0xFFFFFFFF:08X}")
        hr = _com_call(decoder, 13, ctypes.c_long, [wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)], 0, ctypes.byref(frame))
        if hr != 0:
            raise RuntimeError(f"WIC GetFrame failed: 0x{hr & 0xFFFFFFFF:08X}")
        w, h = wintypes.UINT(), wintypes.UINT()
        hr = _com_call(frame, 3, ctypes.c_long, [ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)], ctypes.byref(w), ctypes.byref(h))
        if hr != 0:
            raise RuntimeError(f"WIC GetSize failed: 0x{hr & 0xFFFFFFFF:08X}")
        pf = _GUID()
        hr = _com_call(frame, 4, ctypes.c_long, [ctypes.POINTER(_GUID)], ctypes.byref(pf))
        pf_label = _WIC_PF_NAMES.get(_guid_to_str(pf).lower(), "WIC Linear scRGB") if hr == 0 else "WIC Linear scRGB"

        hr = _com_call(factory, 10, ctypes.c_long, [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(conv))
        if hr != 0:
            raise RuntimeError(f"WIC CreateFormatConverter failed: 0x{hr & 0xFFFFFFFF:08X}")
        hr = _com_call(
            conv, 8, ctypes.c_long,
            [ctypes.c_void_p, ctypes.POINTER(_GUID), wintypes.DWORD, ctypes.c_void_p, ctypes.c_double, wintypes.DWORD],
            frame, ctypes.byref(_GUID_WIC128RGBAFloat), 0, None, 0.0, 0,
        )
        if hr != 0:
            raise RuntimeError(f"WIC FormatConverter failed: 0x{hr & 0xFFFFFFFF:08X}")
        arr = np.empty((h.value, w.value, 4), dtype=np.float32)
        hr = _com_call(
            conv, 7, ctypes.c_long,
            [ctypes.c_void_p, wintypes.UINT, wintypes.UINT, ctypes.c_void_p],
            None, w.value * 16, arr.nbytes, arr.ctypes.data,
        )
        if hr != 0:
            raise RuntimeError(f"WIC CopyPixels failed: 0x{hr & 0xFFFFFFFF:08X}")
        return np.ascontiguousarray(arr[:, :, :3]), pf_label
    finally:
        _com_release(conv)
        _com_release(frame)
        _com_release(decoder)
        _com_release(factory)
        if should_uninit:
            ole32.CoUninitialize()


def _decode_uhdr_scrgb(dll: ctypes.WinDLL, raw_bytes: bytes) -> Optional[np.ndarray]:
    """Decode an existing Ultra HDR JPEG to linear scRGB float32 (1.0 = 80 nit)."""
    buf = (ctypes.c_ubyte * len(raw_bytes)).from_buffer_copy(raw_bytes)
    if not dll.is_uhdr_image(ctypes.addressof(buf), len(raw_bytes)):
        return None
    dec = dll.uhdr_create_decoder()
    if not dec:
        return None
    try:
        comp = UhdrCompressedImage(
            data=ctypes.addressof(buf),
            data_sz=len(raw_bytes),
            capacity=len(raw_bytes),
            cg=-1, ct=-1, range=-1,
        )
        if dll.uhdr_dec_set_image(dec, ctypes.byref(comp)).error_code != 0:
            return None
        if dll.uhdr_dec_set_out_img_format(dec, UHDR_IMG_FMT_64bppRGBAHalfFloat).error_code != 0:
            return None
        if dll.uhdr_dec_set_out_color_transfer(dec, UHDR_CT_LINEAR).error_code != 0:
            return None
        if dll.uhdr_dec_probe(dec).error_code != 0:
            return None
        if dll.uhdr_decode(dec).error_code != 0:
            return None
        raw_ptr = dll.uhdr_get_decoded_image(dec)
        if not raw_ptr:
            return None
        raw = raw_ptr.contents
        w, h = int(raw.w), int(raw.h)
        stride_px = int(raw.stride[0]) if raw.stride[0] else w
        total_elems = h * stride_px * 4
        arr_u16 = np.ctypeslib.as_array(
            ctypes.cast(raw.planes[0], ctypes.POINTER(ctypes.c_uint16)),
            shape=(total_elems,),
        )
        fp16 = arr_u16.view(np.float16).reshape((h, stride_px, 4))[:, :w, :3]
        # libultrahdr UHDR_CT_LINEAR uses 1.0 = 203 nit -> normalize to scRGB 1.0 = 80 nit
        return np.ascontiguousarray(fp16.astype(np.float32) * (203.0 / 80.0))
    finally:
        dll.uhdr_release_decoder(dec)


def _decode_to_linear_scrgb(
    input_path: str,
    preserve_metadata: bool = True,
) -> Tuple[np.ndarray, str, Optional[bytes]]:
    """Decode any supported image to linear scRGB float32 (H,W,3) where 1.0 = 80 nit."""
    exif_bytes = _extract_exif_bytes(input_path) if preserve_metadata else None
    suffix = Path(input_path).suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        try:
            dll = load_native()
            raw_bytes = Path(input_path).read_bytes()
            uhdr_rgb = _decode_uhdr_scrgb(dll, raw_bytes)
            if uhdr_rgb is not None:
                return uhdr_rgb, "Ultra HDR JPEG (scRGB)", exif_bytes
        except Exception:
            pass
    try:
        rgb, pf_label = _decode_wic_scrgb(input_path)
        return np.maximum(rgb, 0.0), pf_label, exif_bytes
    except Exception:
        im = _load_sdr_rgb_image(input_path)
        arr_u8 = np.asarray(im, dtype=np.uint8)
        return _SRGB_TO_LINEAR_LUT[arr_u8], "sRGB 24bppRGB", exif_bytes


def _write_scrgb_planar_tiff(path: Path, width: int, height: int, rf, gf, bf) -> None:
    """Write a minimal uncompressed 128bppRGBAFloat (PlanarConfiguration=2) scRGB TIFF."""
    from PIL import Image

    plane_bytes = width * height * 4
    af_bytes = Image.new("F", (width, height), 1.0).tobytes("raw", "F")
    raw = rf.tobytes("raw", "F") + gf.tobytes("raw", "F") + bf.tobytes("raw", "F") + af_bytes

    n_entries = 11
    bps_off = 8 + 2 + n_entries * 12 + 4
    so_off = bps_off + 8
    sc_off = so_off + 16
    sf_off = sc_off + 16
    data_off = sf_off + 8
    entries = (
        (256, 4, 1, width),
        (257, 4, 1, height),
        (258, 3, 4, bps_off),
        (259, 3, 1, 1),
        (262, 3, 1, 2),
        (273, 4, 4, so_off),
        (277, 3, 1, 4),
        (278, 4, 1, height),
        (279, 4, 4, sc_off),
        (284, 3, 1, 2),
        (339, 3, 4, sf_off),
    )
    header = bytearray(struct.pack("<2sHIH", b"II", 42, 8, n_entries))
    for tag, typ, cnt, val in entries:
        header += struct.pack("<HHII", tag, typ, cnt, val)
    header += struct.pack(
        "<I4H4I4I4H",
        0,
        32, 32, 32, 32,
        data_off, data_off + plane_bytes, data_off + 2 * plane_bytes, data_off + 3 * plane_bytes,
        plane_bytes, plane_bytes, plane_bytes, plane_bytes,
        3, 3, 3, 3,
    )
    with open(path, "wb") as fp:
        fp.write(header)
        fp.write(raw)


def _apply_sdr_to_hdr_stretch(
    rgb_lin: np.ndarray,
    target_peak: float,
    sdr_white_nits: float,
    strength_idx: int,
    custom_knee: float,
    custom_gamma: float,
    blur_radius: int,
) -> np.ndarray:
    """Apply vectorized inverse tone mapping (highlight expansion) on linear SDR [0,1] RGB."""
    from PIL import Image, ImageFilter

    idx = int(strength_idx)
    if 0 <= idx < len(SDR_STRETCH_PRESETS):
        knee, gamma = SDR_STRETCH_PRESETS[idx]
    else:
        knee = max(0.05, min(0.90, float(custom_knee)))
        gamma = max(0.50, min(4.00, float(custom_gamma)))

    clipped = np.clip(rgb_lin, 0.0, 1.0)
    lum_y = 0.2126 * clipped[:, :, 0] + 0.7152 * clipped[:, :, 1] + 0.0722 * clipped[:, :, 2]
    mx_c = np.max(clipped, axis=2)
    h_metric = 0.65 * lum_y + 0.35 * mx_c

    blur = max(0, min(16, int(blur_radius)))
    if blur > 0:
        h_u8 = np.clip(h_metric * 255.0, 0.0, 255.0).astype(np.uint8)
        h_blur = np.asarray(Image.fromarray(h_u8, mode="L").filter(ImageFilter.BoxBlur(blur)), dtype=np.float32) / 255.0
        h_smooth = 0.6 * h_metric + 0.4 * h_blur
    else:
        h_smooth = h_metric

    max_mult = max(1.0, float(target_peak) / max(1.0, float(sdr_white_nits)))
    inv_span = 1.0 / max(1e-5, 1.0 - knee)
    t = np.clip((h_smooth - knee) * inv_span, 0.0, 1.0)
    gain = 1.0 + (max_mult - 1.0) * (t ** gamma)
    return np.ascontiguousarray(rgb_lin * gain[:, :, None], dtype=np.float32)


def _apply_color_adjust(rgb_nits: np.ndarray, exposure_ev: float, saturation: float) -> np.ndarray:
    """Apply exposure compensation (EV) and saturation scaling in linear nit space."""
    out = np.maximum(rgb_nits, 0.0)
    if abs(float(exposure_ev)) > 1e-4:
        out = out * np.float32(2.0 ** float(exposure_ev))
    sat = float(saturation)
    if abs(sat - 1.0) > 1e-4:
        lum = (0.2126 * out[:, :, 0] + 0.7152 * out[:, :, 1] + 0.0722 * out[:, :, 2])[:, :, None]
        out = np.maximum(lum + (out - lum) * np.float32(sat), 0.0)
    return np.ascontiguousarray(out, dtype=np.float32)


def _resize_hdr_rgb(rgb: np.ndarray, max_dim: int) -> np.ndarray:
    """Resize linear RGB float32 array keeping even dimensions when max(w, h) > max_dim."""
    if max_dim <= 0:
        return rgb
    h, w = rgb.shape[:2]
    longest = max(h, w)
    if longest <= max_dim:
        return rgb
    from PIL import Image

    scale = float(max_dim) / float(longest)
    nw = max(2, int(round(w * scale)) & ~1)
    nh = max(2, int(round(h * scale)) & ~1)
    channels = [
        np.asarray(Image.fromarray(rgb[:, :, c], mode="F").resize((nw, nh), Image.Resampling.LANCZOS), dtype=np.float32)
        for c in range(3)
    ]
    return np.ascontiguousarray(np.maximum(np.stack(channels, axis=2), 0.0), dtype=np.float32)


def _linear_to_srgb_u8(rgb_lin: np.ndarray) -> np.ndarray:
    x = np.clip(rgb_lin, 0.0, 1.0)
    srgb = np.where(x <= 0.0031308, x * 12.92, 1.055 * (np.maximum(x, 1e-12) ** (1.0 / 2.4)) - 0.055)
    return np.clip(np.rint(srgb * 255.0), 0.0, 255.0).astype(np.uint8)


def _tonemap_to_sdr_rgba8(
    rgb_nits: np.ndarray,
    tone_map: int,
    peak_nits: float,
    sdr_white_nits: float,
) -> np.ndarray:
    """Tone-map linear nits RGB -> sRGB RGBA8 uint8 (ACES / BT.2446 / Reinhard)."""
    ref = max(1.0, float(sdr_white_nits))
    x = np.maximum(rgb_nits / ref, 0.0)
    if int(tone_map) == 1:
        # Narkowicz ACES filmic
        sdr_lin = np.clip((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0)
    elif int(tone_map) == 2:
        # BT.2446-style luminance shoulder + log compression
        y = np.maximum(0.2126 * x[:, :, 0] + 0.7152 * x[:, :, 1] + 0.0722 * x[:, :, 2], 0.0)
        p_norm = max(2.0, float(peak_nits) / ref)
        y_tm = np.log1p(y * 1.6) / np.log1p(p_norm * 1.6)
        scale = np.where(y > 1e-6, np.clip(y_tm, 0.0, 1.0) / np.maximum(y, 1e-6), 0.0)
        sdr_lin = np.clip(x * scale[:, :, None], 0.0, 1.0)
    else:
        # Luminance-preserving Reinhard
        y = np.maximum(0.2126 * x[:, :, 0] + 0.7152 * x[:, :, 1] + 0.0722 * x[:, :, 2], 0.0)
        y_tm = y / (1.0 + y)
        scale = np.where(y > 1e-6, y_tm / np.maximum(y, 1e-6), 0.0)
        sdr_lin = np.clip(x * scale[:, :, None], 0.0, 1.0)

    rgb_u8 = _linear_to_srgb_u8(sdr_lin)
    h, w = rgb_u8.shape[:2]
    rgba = np.empty((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb_u8
    rgba[:, :, 3] = 255
    return np.ascontiguousarray(rgba)


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def _encode_hdr_png(
    rgb_nits: np.ndarray,
    output_path: str,
    peak_nits: float,
    exif_bytes: Optional[bytes] = None,
) -> Tuple[float, int, int]:
    """Encode linear BT.709 nits RGB into a W3C PNG Third Edition 16-bit Rec.2020 PQ HDR PNG."""
    h, w = rgb_nits.shape[:2]
    rgb2020 = np.clip(np.einsum("hwc,dc->hwd", rgb_nits, _BT709_TO_BT2020), 0.0, 10000.0)

    max_cll = float(np.max(rgb2020)) if rgb2020.size else 0.0
    max_fall = float(np.mean(np.max(rgb2020, axis=2))) if rgb2020.size else 0.0

    # SMPTE ST 2084 (PQ) OETF
    l_norm = np.clip(rgb2020 / 10000.0, 0.0, 1.0)
    m1 = np.float32(2610.0 / 16384.0)
    m2 = np.float32(2523.0 / 4096.0 * 128.0)
    c1 = np.float32(3424.0 / 4096.0)
    c2 = np.float32(2413.0 / 4096.0 * 32.0)
    c3 = np.float32(2392.0 / 4096.0 * 32.0)
    lm1 = np.power(l_norm, m1, dtype=np.float32)
    pq = np.power((c1 + c2 * lm1) / (1.0 + c3 * lm1), m2, dtype=np.float32)
    u16_be = np.clip(np.rint(pq * 65535.0), 0.0, 65535.0).astype(">u2")

    # Build filtered scanlines (filter type 0 per row)
    row_bytes = w * 6
    scanlines = np.empty((h, 1 + row_bytes), dtype=np.uint8)
    scanlines[:, 0] = 0
    scanlines[:, 1:] = u16_be.view(np.uint8).reshape((h, row_bytes))
    idat_payload = zlib.compress(scanlines.tobytes(), level=6)

    ihdr = struct.pack(">IIBBBBB", w, h, 16, 2, 0, 0, 0)
    # cICP: primaries=9 (BT.2020), transfer=16 (PQ/ST.2084), matrix=0 (RGB), full_range=1
    cicp = b"\x09\x10\x00\x01"
    # mDCV: BT.2020 mastering display primaries (0.00002 units) + D65 white + max/min lum (0.0001 nit)
    master_peak = max(float(peak_nits), max_cll, 1000.0)
    mdcv = struct.pack(
        ">HHHHHHHHII",
        35400, 14600,  # R (0.708, 0.292)
        8500, 39850,   # G (0.170, 0.797)
        6550, 2300,    # B (0.131, 0.046)
        15635, 16450,  # W D65 (0.3127, 0.3290)
        int(round(min(master_peak, 10000.0) * 10000.0)),
        50,            # 0.005 nit min
    )
    clli = struct.pack(
        ">II",
        int(round(min(max_cll, 10000.0) * 10000.0)),
        int(round(min(max_fall, 10000.0) * 10000.0)),
    )

    chunks = [
        b"\x89PNG\r\n\x1a\n",
        _png_chunk(b"IHDR", ihdr),
        _png_chunk(b"cICP", cicp),
        _png_chunk(b"mDCV", mdcv),
        _png_chunk(b"cLLI", clli),
    ]
    if exif_bytes:
        raw_exif = exif_bytes[6:] if exif_bytes.startswith(b"Exif\x00\x00") else exif_bytes
        if len(raw_exif) >= 8:
            chunks.append(_png_chunk(b"eXIf", raw_exif))
    chunks.append(_png_chunk(b"IDAT", idat_payload))
    chunks.append(_png_chunk(b"IEND", b""))

    Path(output_path).write_bytes(b"".join(chunks))
    return max_cll, w, h


def _encode_uhdr_direct(
    dll: ctypes.WinDLL,
    rgb_nits: np.ndarray,
    output_path: str,
    params: ConvertParams,
    effective_peak: float,
    exif_bytes: Optional[bytes] = None,
) -> Tuple[int, int]:
    """Encode linear BT.709 nits RGB via libultrahdr 1.5.1 C API with full advanced options."""
    h, w = rgb_nits.shape[:2]
    hdr_fp16 = np.empty((h, w, 4), dtype=np.float16)
    # libultrahdr UHDR_CT_LINEAR expects 1.0 = 203 nit
    hdr_fp16[:, :, :3] = (rgb_nits / np.float32(203.0)).astype(np.float16)
    hdr_fp16[:, :, 3] = np.float16(1.0)
    hdr_fp16 = np.ascontiguousarray(hdr_fp16)

    raw_hdr = UhdrRawImage(
        fmt=UHDR_IMG_FMT_64bppRGBAHalfFloat,
        cg=UHDR_CG_BT_709,
        ct=UHDR_CT_LINEAR,
        range=UHDR_CR_FULL_RANGE,
        w=w,
        h=h,
    )
    raw_hdr.planes[0] = hdr_fp16.ctypes.data
    raw_hdr.stride[0] = w

    sdr_rgba = None
    raw_sdr = None
    if int(params.tone_map) in (1, 2):
        sdr_rgba = _tonemap_to_sdr_rgba8(rgb_nits, params.tone_map, effective_peak, params.sdr_white_nits)
        raw_sdr = UhdrRawImage(
            fmt=UHDR_IMG_FMT_32bppRGBA8888,
            cg=UHDR_CG_BT_709,
            ct=UHDR_CT_SRGB,
            range=UHDR_CR_FULL_RANGE,
            w=w,
            h=h,
        )
        raw_sdr.planes[0] = sdr_rgba.ctypes.data
        raw_sdr.stride[0] = w

    enc = dll.uhdr_create_encoder()
    if not enc:
        raise RuntimeError("uhdr_create_encoder failed")

    exif_buf = None
    try:
        err = dll.uhdr_enc_set_raw_image(enc, ctypes.byref(raw_hdr), UHDR_HDR_IMG)
        if err.error_code != 0:
            raise RuntimeError(err.detail.decode("utf-8", "ignore") or "set HDR image failed")

        if raw_sdr is not None:
            err = dll.uhdr_enc_set_raw_image(enc, ctypes.byref(raw_sdr), UHDR_SDR_IMG)
            if err.error_code != 0:
                raise RuntimeError(err.detail.decode("utf-8", "ignore") or "set SDR image failed")

        base_q = int(max(1, min(100, params.quality)))
        gm_q = int(max(1, min(100, params.gainmap_quality if params.gainmap_quality > 0 else base_q)))
        dll.uhdr_enc_set_quality(enc, base_q, UHDR_BASE_IMG)
        dll.uhdr_enc_set_quality(enc, gm_q, UHDR_GAIN_MAP_IMG)

        scale = max(1, min(128, int(params.gainmap_scale)))
        dll.uhdr_enc_set_gainmap_scale_factor(enc, scale)

        gm_gamma = float(max(0.1, min(5.0, params.gainmap_gamma)))
        dll.uhdr_enc_set_gainmap_gamma(enc, gm_gamma)

        dll.uhdr_enc_set_using_multi_channel_gainmap(enc, 1 if params.multi_channel_gainmap else 0)
        dll.uhdr_enc_set_preset(
            enc,
            UHDR_USAGE_REALTIME if int(params.encode_preset) == 1 else UHDR_USAGE_BEST_QUALITY,
        )

        if float(params.target_display_peak) > 0.0:
            t_peak = float(max(203.0, min(10000.0, params.target_display_peak)))
            err = dll.uhdr_enc_set_target_display_peak_brightness(enc, t_peak)
            if err.error_code != 0:
                raise RuntimeError(err.detail.decode("utf-8", "ignore") or "set target peak failed")

        if float(params.max_content_boost) > 0.0:
            err = dll.uhdr_enc_set_min_max_content_boost(enc, 1.0, float(max(1.0, params.max_content_boost)))
            if err.error_code != 0:
                raise RuntimeError(err.detail.decode("utf-8", "ignore") or "set content boost failed")

        if params.preserve_metadata and exif_bytes:
            exif_buf = (ctypes.c_ubyte * len(exif_bytes)).from_buffer_copy(exif_bytes)
            mb = UhdrMemBlock(
                data=ctypes.addressof(exif_buf),
                data_sz=len(exif_bytes),
                capacity=len(exif_bytes),
            )
            dll.uhdr_enc_set_exif_data(enc, ctypes.byref(mb))

        err = dll.uhdr_encode(enc)
        if err.error_code != 0:
            raise RuntimeError(err.detail.decode("utf-8", "ignore") or "uhdr_encode failed")

        stream_ptr = dll.uhdr_get_encoded_stream(enc)
        if not stream_ptr:
            raise RuntimeError("uhdr_get_encoded_stream returned null")
        out_bytes = ctypes.string_at(stream_ptr.contents.data, stream_ptr.contents.data_sz)
        Path(output_path).write_bytes(out_bytes)
        return w, h
    finally:
        dll.uhdr_release_encoder(enc)


def _needs_advanced_pipeline(params: ConvertParams, use_sdr_stretch: bool) -> bool:
    if params.output_format == FORMAT_HDR_PNG:
        return True
    if use_sdr_stretch:
        return True
    if abs(float(params.exposure_ev)) > 1e-4 or abs(float(params.saturation) - 1.0) > 1e-4:
        return True
    if abs(float(params.sdr_white_nits) - 80.0) > 1e-4 or int(params.max_dimension) > 0:
        return True
    if params.output_format == FORMAT_ULTRAHDR:
        if int(params.gainmap_scale) != 4:
            return True
        if int(params.gainmap_quality) > 0 and int(params.gainmap_quality) != int(params.quality):
            return True
        if abs(float(params.gainmap_gamma) - 1.0) > 1e-4:
            return True
        if float(params.max_content_boost) > 0.0 or float(params.target_display_peak) > 0.0:
            return True
    return False


def convert_file(input_path: str, output_path: str, params: ConvertParams) -> ConvertResult:
    """Convert a single image synchronously (safe to call from worker threads)."""
    res = ConvertResult(output_path=output_path)
    try:
        dll = load_native()
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        use_sdr_stretch = (
            params.output_format in (FORMAT_ULTRAHDR, FORMAT_HDR_PNG)
            and bool(params.sdr_to_hdr)
            and not _is_hdr_source(input_path)
        )

        if not _needs_advanced_pipeline(params, use_sdr_stretch):
            opts = JxrConvertOptions(
                Quality=int(max(1, min(100, params.quality))),
                ToneMapMode=int(params.tone_map),
                PeakNits=float(params.peak_nits),
                PreserveMetadata=1 if params.preserve_metadata else 0,
                MultiChannelGainmap=1 if params.multi_channel_gainmap else 0,
                Preset=int(params.encode_preset),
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
            return res

        t0 = time.perf_counter()
        rgb_scrgb, pf_label, exif_bytes = _decode_to_linear_scrgb(input_path, preserve_metadata=params.preserve_metadata)
        rgb_scrgb = _resize_hdr_rgb(rgb_scrgb, int(params.max_dimension))
        sdr_white = max(1.0, float(params.sdr_white_nits))

        if use_sdr_stretch:
            effective_peak = float(params.peak_nits) if float(params.peak_nits) > 0.0 else 1000.0
            rgb_stretched = _apply_sdr_to_hdr_stretch(
                rgb_scrgb,
                target_peak=effective_peak,
                sdr_white_nits=sdr_white,
                strength_idx=params.sdr_stretch_strength,
                custom_knee=params.sdr_knee,
                custom_gamma=params.sdr_gamma,
                blur_radius=params.sdr_blur,
            )
            rgb_nits = rgb_stretched * np.float32(sdr_white)
        else:
            rgb_nits = rgb_scrgb * np.float32(sdr_white)
            max_src_nits = float(np.max(rgb_nits)) if rgb_nits.size else sdr_white
            if float(params.peak_nits) > 0.0 and max_src_nits > float(params.peak_nits):
                rgb_nits = rgb_nits * np.float32(float(params.peak_nits) / max_src_nits)
                effective_peak = float(params.peak_nits)
            else:
                effective_peak = float(params.peak_nits) if float(params.peak_nits) > 0.0 else max(max_src_nits, sdr_white)

        rgb_nits = _apply_color_adjust(rgb_nits, params.exposure_ev, params.saturation)

        if params.output_format == FORMAT_HDR_PNG:
            max_cll, w, h = _encode_hdr_png(
                rgb_nits, output_path, peak_nits=effective_peak,
                exif_bytes=exif_bytes if params.preserve_metadata else None,
            )
            res.code = 0
            res.width, res.height = w, h
            res.color_space = "sRGB → 伪HDR (16-bit HDR PNG)" if use_sdr_stretch else "Rec.2020 PQ (16-bit HDR PNG)"
            res.peak_nits = effective_peak if use_sdr_stretch else max_cll
        elif params.output_format == FORMAT_PNG:
            from PIL import Image

            rgba_u8 = _tonemap_to_sdr_rgba8(rgb_nits, params.tone_map, effective_peak, sdr_white)
            im_out = Image.fromarray(rgba_u8[:, :, :3], mode="RGB")
            save_kw = {}
            if params.preserve_metadata and exif_bytes:
                save_kw["exif"] = exif_bytes
            im_out.save(output_path, format="PNG", **save_kw)
            res.code = 0
            res.height, res.width = rgba_u8.shape[:2]
            res.color_space = f"{pf_label} → SDR PNG"
            res.peak_nits = effective_peak
        else:
            w, h = _encode_uhdr_direct(
                dll, rgb_nits, output_path, params, effective_peak,
                exif_bytes=exif_bytes if params.preserve_metadata else None,
            )
            res.code = 0
            res.width, res.height = w, h
            res.color_space = "sRGB → 伪HDR (scRGB)" if use_sdr_stretch else f"{pf_label} (高级编码)"
            res.peak_nits = effective_peak

        res.elapsed_ms = (time.perf_counter() - t0) * 1000.0
    except Exception as exc:  # noqa: BLE001
        res.code = 7 if params.output_format == FORMAT_ULTRAHDR else 11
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
