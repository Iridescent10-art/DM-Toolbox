# -*- coding: utf-8 -*-
"""
Pure-Python PE Graphics API Probe, Proxy Slot Isolation & INI Hotkey Manager.
==============================================================================
Zero third-party PE/INI dependencies:
  1. Parses PE32 / PE32+ headers, section tables, standard & delay-load import
     directories via `struct` to detect 64/32-bit bitness and graphics API.
  2. Strictly isolates allowed proxy DLL names per engine base (ReShade vs
     OptiScaler) and graphics API, blocking `winmm.dll`/`version.dll` under
     ReShade to prevent `0xC0000139` missing-export crashes.
  3. Performs comment-preserving, in-place hot reads/writes for `ReShade.ini`
     (`[INPUT] KeyOverlay=<VK>,0,0,0`) and `OptiScaler.ini` (`[Menu] ShortcutKey=<VK>`),
     plus per-game preference persistence.
"""

from __future__ import annotations

import json
import os
import re
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union


# =========================================================================
# 1. Graphics API & Proxy Isolation Constants
# =========================================================================

GRAPHICS_API_SPECS: Dict[str, Dict[str, Any]] = {
    "dxgi": {
        "key": "dxgi",
        "label": "DXGI (DX12/11/10)",
        "default_proxy": "dxgi.dll",
    },
    "d3d9": {
        "key": "d3d9",
        "label": "DirectX 9",
        "default_proxy": "d3d9.dll",
    },
    "d3d8": {
        "key": "d3d8",
        "label": "DirectX 8",
        "default_proxy": "d3d8.dll",
    },
    "ddraw": {
        "key": "ddraw",
        "label": "DirectDraw",
        "default_proxy": "ddraw.dll",
    },
    "opengl": {
        "key": "opengl",
        "label": "OpenGL",
        "default_proxy": "opengl32.dll",
    },
    "vulkan": {
        "key": "vulkan",
        "label": "Vulkan",
        "default_proxy": "vulkan_layer",
    },
}

RESHADE_PROXIES_BY_API: Dict[str, List[Tuple[str, str]]] = {
    "dxgi": [
        ("dxgi.dll", "dxgi.dll (默认)"),
        ("d3d12.dll", "d3d12.dll"),
        ("d3d11.dll", "d3d11.dll"),
        ("d3d10.dll", "d3d10.dll"),
    ],
    "d3d9": [("d3d9.dll", "d3d9.dll (默认)")],
    "d3d8": [("d3d8.dll", "d3d8.dll (默认)")],
    "ddraw": [("ddraw.dll", "ddraw.dll (默认)")],
    "opengl": [("opengl32.dll", "opengl32.dll (默认)")],
    "vulkan": [("vulkan_layer", "Vulkan 层（系统级注册）")],
}

RESHADE_FORBIDDEN_PROXIES = frozenset({"winmm.dll", "version.dll"})
RESHADE_COMPAT_PROXIES = frozenset({"auto", "reshade64.dll", "d3d12-reshade64.dll"})

OPTISCALER_SUPPORTED_APIS = frozenset({"dxgi", "vulkan"})
OPTISCALER_PROXIES: List[Tuple[str, str]] = [
    ("dxgi.dll", "dxgi.dll (默认)"),
    ("winmm.dll", "winmm.dll"),
    ("version.dll", "version.dll"),
    ("d3d12.dll", "d3d12.dll"),
    ("d3d11.dll", "d3d11.dll"),
]

# =========================================================================
# 2. Hotkey Presets (ReShade & OptiScaler)
# =========================================================================

DEFAULT_RESHADE_VK = 36  # Home
RESHADE_HOTKEY_PRESETS: List[Dict[str, Any]] = [
    {"vk": 36, "label": "Home", "is_default": True},
    {"vk": 119, "label": "F8", "is_default": False},
    {"vk": 123, "label": "F12", "is_default": False},
    {"vk": 45, "label": "Insert", "is_default": False},
    {"vk": 33, "label": "PgUp", "is_default": False},
]

DEFAULT_OPTISCALER_VK = 45  # Insert
OPTISCALER_HOTKEY_PRESETS: List[Dict[str, Any]] = [
    {"vk": 45, "label": "Insert", "is_default": True},
    {"vk": 36, "label": "Home", "is_default": False},
    {"vk": 35, "label": "End", "is_default": False},
    {"vk": 118, "label": "F7", "is_default": False},
    {"vk": 120, "label": "F9", "is_default": False},
]

DEFAULT_DASHD0GY_VK = 8  # Backspace
DASHD0GY_HOTKEY_PRESETS: List[Dict[str, Any]] = [
    {"vk": 8, "label": "Backspace", "is_default": True},
    {"vk": 45, "label": "Insert", "is_default": False},
    {"vk": 36, "label": "Home", "is_default": False},
    {"vk": 122, "label": "F11", "is_default": False},
    {"vk": 35, "label": "End", "is_default": False},
]

_MODIFIER_VKS = frozenset({16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165})
_MODIFIER_QT_KEYS = frozenset({0x01000020, 0x01000021, 0x01000022, 0x01000023, 0x01001103})

_COMMON_VK_LABELS: Dict[int, str] = {
    8: "Backspace",
    9: "Tab",
    13: "Enter",
    19: "Pause",
    20: "CapsLock",
    32: "Space",
    33: "PgUp",
    34: "PgDn",
    35: "End",
    36: "Home",
    37: "Left",
    38: "Up",
    39: "Right",
    40: "Down",
    44: "PrtSc",
    45: "Insert",
    46: "Delete",
    **{0x30 + i: str(i) for i in range(10)},
    **{0x41 + i: chr(65 + i) for i in range(26)},
    **{96 + i: f"Num{i}" for i in range(10)},
    106: "Num*",
    107: "Num+",
    109: "Num-",
    110: "Num.",
    111: "Num/",
    **{112 + i: f"F{i + 1}" for i in range(24)},
    144: "NumLock",
    145: "ScrollLock",
    186: ";",
    187: "=",
    188: ",",
    189: "-",
    190: ".",
    191: "/",
    192: "`",
    219: "[",
    220: "\\",
    221: "]",
    222: "'",
}

_QT_KEY_TO_VK: Dict[int, int] = {
    0x01000003: 8,    # Backspace
    0x01000001: 9,    # Tab
    0x01000004: 13,   # Return
    0x01000005: 13,   # Enter
    0x01000008: 19,   # Pause
    0x01000024: 20,   # CapsLock
    0x20: 32,         # Space
    0x01000016: 33,   # PageUp
    0x01000017: 34,   # PageDown
    0x01000011: 35,   # End
    0x01000010: 36,   # Home
    0x01000012: 37,   # Left
    0x01000013: 38,   # Up
    0x01000014: 39,   # Right
    0x01000015: 40,   # Down
    0x01000009: 44,   # Print
    0x01000006: 45,   # Insert
    0x01000007: 46,   # Delete
    0x01000025: 144,  # NumLock
    0x01000026: 145,  # ScrollLock
    0x3B: 186,        # ;
    0x3D: 187,        # =
    0x2C: 188,        # ,
    0x2D: 189,        # -
    0x2E: 190,        # .
    0x2F: 191,        # /
    0x60: 192,        # `
    0x7E: 192,        # ~
    0x5B: 219,        # [
    0x5C: 220,        # \
    0x5D: 221,        # ]
    0x27: 222,        # '
    **{0x30 + i: 0x30 + i for i in range(10)},
    **{0x41 + i: 0x41 + i for i in range(26)},
    **{0x01000030 + i: 112 + i for i in range(24)},  # F1-F24
}

_LABEL_TO_VK: Dict[str, int] = {lbl.upper(): vk for vk, lbl in _COMMON_VK_LABELS.items()}
_LABEL_TO_VK.update({
    "VK_BACK": 8,
    "BACK": 8,
    "RETURN": 13,
    "PAGEUP": 33,
    "PAGE_UP": 33,
    "PAGEDOWN": 34,
    "PAGE_DOWN": 34,
    "DEL": 46,
    "INS": 45,
    "TILDE": 192,
    "GRAVE": 192,
})


def qt_key_event_to_vk(qt_key: int, native_vk: int = 0) -> Optional[int]:
    """Convert a Qt KeyPress event (`key()`, `nativeVirtualKey()`) to a Win32 VK code."""
    qk = int(qt_key or 0)
    nvk = int(native_vk or 0)
    if qk == 0x01000000 or nvk == 27:  # Escape
        return None
    if qk in _MODIFIER_QT_KEYS:
        return None
    if 1 <= nvk <= 254:
        if nvk in _MODIFIER_VKS:
            return None
        return nvk
    mapped = _QT_KEY_TO_VK.get(qk)
    if mapped is not None and mapped not in _MODIFIER_VKS:
        return mapped
    return None


def label_to_vk(label_or_vk: Union[str, int, None], default_vk: int = DEFAULT_OPTISCALER_VK) -> int:
    """Resolve a hotkey label (e.g. 'F10', '`', 'Backspace') or numeric VK string into a Win32 VK int."""
    if isinstance(label_or_vk, int):
        return label_or_vk if label_or_vk > 0 else int(default_vk)
    raw = str(label_or_vk or "").strip()
    if not raw or raw.lower() in ("auto", "default", "none"):
        return int(default_vk)
    hit = _LABEL_TO_VK.get(raw.upper())
    if hit is not None:
        return hit
    try:
        vk = int(raw, 0)
        return vk if vk > 0 else int(default_vk)
    except ValueError:
        return int(default_vk)

_IGNORED_EXE_NAMES = {
    "unitycrashhandler64.exe",
    "unitycrashhandler32.exe",
    "crashreport.exe",
    "crashreportclient.exe",
    "crashsight64.exe",
    "unrealcefsubprocess.exe",
    "platformprocess.exe",
    "qtwebengineprocess.exe",
    "cefviewwing.exe",
    "launcher.exe",
    "uninstall.exe",
    "unins000.exe",
    "update.exe",
    "dxsetup.exe",
    "vcredist_x64.exe",
    "vcredist_x86.exe",
    "gitc-uplift-helper64.exe",
    "nr-host64.exe",
}

_SCAN_FALLBACK_GRAPHICS_DLLS = (
    b"dxgi.dll",
    b"d3d12.dll",
    b"d3d11.dll",
    b"d3d10.dll",
    b"d3d10_1.dll",
    b"vulkan-1.dll",
    b"d3d9.dll",
    b"d3d8.dll",
    b"ddraw.dll",
    b"opengl32.dll",
)


# =========================================================================
# 3. Pure-Python PE Header & Import Table Parser
# =========================================================================

def _read_cstr(data: bytes, offset: int, max_len: int = 260) -> str:
    if offset < 0 or offset >= len(data):
        return ""
    end = data.find(b"\x00", offset, min(len(data), offset + max_len))
    if end < 0:
        return ""
    raw = data[offset:end]
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return ""
    if not text or any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in text):
        return ""
    return text


def _rva_to_offset(rva: int, sections: Sequence[Tuple[int, int, int, int]]) -> Optional[int]:
    if rva <= 0:
        return None
    for vaddr, vsize, raw_size, raw_ptr in sections:
        span = max(vsize, raw_size)
        if span > 0 and vaddr <= rva < vaddr + span:
            off = raw_ptr + (rva - vaddr)
            if off >= 0:
                return off
    return None


def parse_pe_header_and_imports(exe_path: Union[str, Path, None]) -> Dict[str, Any]:
    """
    Parse PE32/PE32+ headers and import tables using Python `struct`.
    Reads up to 16 MB for header + section-mapped import parsing (plus bounded
    8 MB ASCII fallback scan if import directory yields no graphics DLLs).
    """
    result: Dict[str, Any] = {
        "valid_pe": False,
        "bitness": None,
        "machine": None,
        "imports": [],
        "delay_imports": [],
        "all_imports": [],
    }
    if not exe_path:
        return result
    p = Path(exe_path)
    if not p.is_file():
        return result

    try:
        with open(p, "rb") as fh:
            data = fh.read(16 * 1024 * 1024)
    except Exception:
        return result

    if len(data) < 0x40 or data[:2] != b"MZ":
        return result

    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew <= 0 or e_lfanew + 24 > len(data):
        return result
    if data[e_lfanew : e_lfanew + 4] != b"PE\x00\x00":
        return result

    coff_off = e_lfanew + 4
    machine, num_sections, _, _, _, opt_size, _ = struct.unpack_from("<HHIIIHH", data, coff_off)
    opt_off = coff_off + 20
    if opt_size < 2 or opt_off + opt_size > len(data):
        return result

    magic = struct.unpack_from("<H", data, opt_off)[0]
    bitness: Optional[int] = None
    if magic == 0x20B:
        bitness = 64
    elif magic == 0x10B:
        bitness = 32
    elif machine in (0x8664, 0xAA64):
        bitness = 64
    elif machine == 0x014C:
        bitness = 32

    if bitness is None:
        return result

    result["valid_pe"] = True
    result["bitness"] = bitness
    result["machine"] = machine

    # ImageBase & DataDirectory offset inside Optional Header
    if magic == 0x20B and opt_size >= 112:
        image_base = struct.unpack_from("<Q", data, opt_off + 24)[0]
        num_rva_and_sizes = struct.unpack_from("<I", data, opt_off + 108)[0]
        dd_off = opt_off + 112
    elif magic == 0x10B and opt_size >= 96:
        image_base = struct.unpack_from("<I", data, opt_off + 28)[0]
        num_rva_and_sizes = struct.unpack_from("<I", data, opt_off + 92)[0]
        dd_off = opt_off + 96
    else:
        return result

    # Section headers follow Optional Header
    sec_table_off = opt_off + opt_size
    sections: List[Tuple[int, int, int, int]] = []
    for i in range(min(num_sections, 96)):
        soff = sec_table_off + i * 40
        if soff + 40 > len(data):
            break
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, soff + 8)
        sections.append((vaddr, vsize, raw_size, raw_ptr))

    def _get_dd(index: int) -> Tuple[int, int]:
        if index >= num_rva_and_sizes:
            return 0, 0
        pos = dd_off + index * 8
        if pos + 8 > opt_off + opt_size or pos + 8 > len(data):
            return 0, 0
        return struct.unpack_from("<II", data, pos)

    imports: List[str] = []
    seen_imp = set()

    # IMAGE_DIRECTORY_ENTRY_IMPORT = 1 (20-byte IMAGE_IMPORT_DESCRIPTOR)
    imp_rva, _ = _get_dd(1)
    imp_off = _rva_to_offset(imp_rva, sections) if imp_rva else None
    if imp_off is not None:
        for i in range(1024):
            desc_off = imp_off + i * 20
            if desc_off + 20 > len(data):
                break
            oft, tds, fwd, name_rva, ft = struct.unpack_from("<IIIII", data, desc_off)
            if oft == 0 and tds == 0 and fwd == 0 and name_rva == 0 and ft == 0:
                break
            if name_rva == 0:
                continue
            name_off = _rva_to_offset(name_rva, sections)
            if name_off is not None:
                dll_name = _read_cstr(data, name_off).lower()
                if dll_name and dll_name not in seen_imp:
                    seen_imp.add(dll_name)
                    imports.append(dll_name)

    # IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT = 13 (32-byte ImgDelayDescr)
    delay_imports: List[str] = []
    seen_delay = set()
    dly_rva, _ = _get_dd(13)
    dly_off = _rva_to_offset(dly_rva, sections) if dly_rva else None
    if dly_off is not None:
        for i in range(512):
            desc_off = dly_off + i * 32
            if desc_off + 32 > len(data):
                break
            attrs, dll_name_val, mod_h, iat, int_rva, bound_iat, unload_iat, ts = struct.unpack_from(
                "<IIIIIIII", data, desc_off
            )
            if attrs == 0 and dll_name_val == 0 and mod_h == 0 and iat == 0:
                break
            if dll_name_val == 0:
                continue
            if attrs & 1:
                name_rva = dll_name_val
            elif dll_name_val >= image_base:
                name_rva = dll_name_val - image_base
            else:
                name_rva = dll_name_val
            name_off = _rva_to_offset(name_rva, sections)
            if name_off is not None:
                dll_name = _read_cstr(data, name_off).lower()
                if dll_name and dll_name not in seen_delay:
                    seen_delay.add(dll_name)
                    delay_imports.append(dll_name)

    all_imports = list(imports)
    for d in delay_imports:
        if d not in seen_imp:
            seen_imp.add(d)
            all_imports.append(d)

    # Bounded byte-scan supplement ONLY when import directory revealed no graphics DLLs (e.g. packed binary)
    if not _classify_api_from_imports(all_imports):
        blob = data[: 8 * 1024 * 1024].lower()
        for token in _SCAN_FALLBACK_GRAPHICS_DLLS:
            if token in blob:
                dll_name = token.decode("ascii")
                if dll_name not in seen_imp:
                    seen_imp.add(dll_name)
                    all_imports.append(dll_name)

    result["imports"] = imports
    result["delay_imports"] = delay_imports
    result["all_imports"] = all_imports
    return result


def _classify_api_from_imports(imports: Sequence[str]) -> Optional[str]:
    lowered = [x.lower() for x in imports]
    # 1. DXGI / DX10 / DX11 / DX12
    for name in lowered:
        if (
            name in ("dxgi.dll", "d3d12.dll", "d3d11.dll", "d3d10.dll", "d3d10_1.dll")
            or name.startswith("d3dx11_")
            or name.startswith("d3dx10_")
        ):
            return "dxgi"
    # 2. Vulkan
    if "vulkan-1.dll" in lowered:
        return "vulkan"
    # 3. DirectX 9
    for name in lowered:
        if name == "d3d9.dll" or name.startswith("d3dx9_"):
            return "d3d9"
    # 4. DirectX 8
    if "d3d8.dll" in lowered:
        return "d3d8"
    # 5. DirectDraw
    if "ddraw.dll" in lowered:
        return "ddraw"
    # 6. OpenGL
    if "opengl32.dll" in lowered:
        return "opengl"
    return None


def _is_native_api_dll_in_dir(dll_path: Path) -> bool:
    """Return True if a DLL in target_dir appears to be a non-ReShade/OptiScaler runtime file."""
    if not dll_path.is_file():
        return False
    try:
        with open(dll_path, "rb") as fh:
            head = fh.read(2 * 1024 * 1024)
        if b"ReShade" in head or b"crosire" in head or b"OptiScaler" in head:
            return False
    except Exception:
        return False
    return True


def _locate_game_exe(target_dir: Optional[Path], exe_path: Optional[Union[str, Path]]) -> Optional[Path]:
    if exe_path:
        ep = Path(exe_path)
        if ep.is_file():
            return ep
    if not target_dir or not target_dir.is_dir():
        return None
    try:
        cands = [
            p
            for p in target_dir.iterdir()
            if p.is_file() and p.suffix.lower() == ".exe" and p.name.lower() not in _IGNORED_EXE_NAMES
        ]
        if not cands:
            cands = [p for p in target_dir.iterdir() if p.is_file() and p.suffix.lower() == ".exe"]
        if cands:
            return max(cands, key=lambda p: p.stat().st_size)
    except Exception:
        pass
    return None


def _detect_api_from_dir_features(td: Path) -> Optional[str]:
    if not td.is_dir():
        return None
    dxgi_markers = ("D3D12Core.dll", "nvngx_dlss.dll", "nvngx_dlssg.dll", "sl.interposer.dll", "sl.common.dll")
    for marker in dxgi_markers:
        if (td / marker).is_file():
            return "dxgi"
    for dx_dll in ("d3d12.dll", "d3d11.dll", "dxgi.dll"):
        if _is_native_api_dll_in_dir(td / dx_dll):
            return "dxgi"
    if (td / "vulkan-1.dll").is_file():
        return "vulkan"
    if _is_native_api_dll_in_dir(td / "d3d9.dll"):
        return "d3d9"
    if _is_native_api_dll_in_dir(td / "d3d8.dll"):
        return "d3d8"
    if _is_native_api_dll_in_dir(td / "ddraw.dll"):
        return "ddraw"
    if _is_native_api_dll_in_dir(td / "opengl32.dll"):
        return "opengl"
    return None


def detect_game_graphics_profile(
    target_dir: Union[str, Path, None],
    exe_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Auto-detect game graphics API (`dxgi`/`d3d9`/`d3d8`/`ddraw`/`opengl`/`vulkan`)
    and PE bitness (`64`/`32`) from main executable PE header + imports + dir features.
    """
    td = Path(target_dir) if target_dir else None
    exe = _locate_game_exe(td, exe_path)

    pe_info = parse_pe_header_and_imports(exe)
    imports = pe_info.get("all_imports") or []

    api = _classify_api_from_imports(imports)
    source = "pe_import" if api else ""

    if not api and td is not None:
        api = _detect_api_from_dir_features(td)
        if api:
            source = "dir_feature"

    if not api:
        api = "dxgi"
        source = "default"

    bitness = pe_info.get("bitness")
    if bitness not in (32, 64):
        hint_str = f"{exe or ''} {td or ''}".lower()
        if any(tok in hint_str for tok in ("win32", "\\x86", "/x86")):
            bitness = 32
        else:
            bitness = 64

    spec = GRAPHICS_API_SPECS[api]
    return {
        "api": api,
        "api_label": spec["label"],
        "bitness": bitness,
        "bitness_label": f"{bitness} 位",
        "source": source,
        "recommended": True,
        "exe_path": str(exe) if exe else None,
        "imports": imports,
        "default_reshade_proxy": spec["default_proxy"],
    }


# =========================================================================
# 4. Proxy Isolation & Conflicting Base Detection
# =========================================================================

def get_allowed_proxies(base: str, graphics_api: str = "dxgi", bitness: int = 64) -> List[Tuple[str, str]]:
    """Return allowed (value, display_label) proxy pairs for the given engine base & API."""
    base_norm = (base or "reshade").strip().lower()
    api_norm = (graphics_api or "dxgi").strip().lower()
    if api_norm not in GRAPHICS_API_SPECS:
        api_norm = "dxgi"

    if base_norm == "optiscaler":
        if bitness != 64 or api_norm not in OPTISCALER_SUPPORTED_APIS:
            return []
        return list(OPTISCALER_PROXIES)

    return list(RESHADE_PROXIES_BY_API.get(api_norm, RESHADE_PROXIES_BY_API["dxgi"]))


def validate_proxy_for_base(
    base: str,
    proxy_name: str,
    graphics_api: Optional[str] = None,
    bitness: int = 64,
    allow_compat: bool = False,
) -> Tuple[bool, str]:
    """
    Strictly validate whether `proxy_name` is permitted for `base` and `graphics_api`.
    Always blocks `winmm.dll` and `version.dll` under ReShade (0xC0000139 guard).
    """
    base_norm = (base or "reshade").strip().lower()
    proxy_clean = (proxy_name or "").strip()
    proxy_low = proxy_clean.lower()

    if not proxy_clean:
        return False, "未指定有效的代理 DLL 名称。"

    if base_norm == "reshade":
        if proxy_low in RESHADE_FORBIDDEN_PROXIES:
            return (
                False,
                f"ReShade 底座严禁使用 {proxy_clean}！"
                f"ReShade 未实现该系统 DLL 的导出函数，写入后游戏启动将直接因缺函数报错闪退 (0xC0000139)。"
                f"请改用图形库代理名（如 dxgi.dll / d3d12.dll / d3d11.dll / d3d10.dll）。",
            )
        if allow_compat and proxy_low in RESHADE_COMPAT_PROXIES:
            return True, ""

        if graphics_api:
            api_norm = graphics_api.strip().lower()
            allowed_vals = {v.lower() for v, _ in get_allowed_proxies("reshade", api_norm, bitness)}
            if proxy_low not in allowed_vals:
                api_label = GRAPHICS_API_SPECS.get(api_norm, {}).get("label", api_norm)
                allowed_txt = "、".join(v for v, _ in get_allowed_proxies("reshade", api_norm, bitness))
                return (
                    False,
                    f"代理名称 {proxy_clean} 与当前图形接口【{api_label}】不匹配（允许：{allowed_txt}）。",
                )
        else:
            all_reshade_vals = {
                v.lower() for items in RESHADE_PROXIES_BY_API.values() for v, _ in items
            }
            if proxy_low not in all_reshade_vals:
                return (
                    False,
                    f"代理名称 {proxy_clean} 不在 ReShade 合法图形代理白名单中。",
                )
        return True, ""

    if base_norm == "optiscaler":
        if bitness != 64:
            return False, "OptiScaler 底座仅支持 64 位游戏（不支持 32 位进程）。"
        if graphics_api and graphics_api.strip().lower() not in OPTISCALER_SUPPORTED_APIS:
            api_label = GRAPHICS_API_SPECS.get(graphics_api.lower(), {}).get("label", graphics_api)
            return False, f"OptiScaler 仅支持 64 位 DX10/11/12 (DXGI) 与 Vulkan，不支持 {api_label}。"
        allowed_opti = {v.lower() for v, _ in OPTISCALER_PROXIES}
        if proxy_low not in allowed_opti:
            allowed_txt = "、".join(v for v, _ in OPTISCALER_PROXIES)
            return False, f"OptiScaler 代理名称仅允许：{allowed_txt}（收到 {proxy_clean}）。"
        return True, ""

    return False, f"未知底座类型: {base}"


def _read_sig_bytes(path: Path) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(4 * 1024 * 1024)
    except Exception:
        return b""


def check_conflicting_base_installed(target_dir: Union[str, Path], target_base: str) -> Tuple[bool, str]:
    """
    Detect whether a mutually exclusive DLSS5/injection engine base
    (ReShade vs OptiScaler) is already installed in `target_dir`.
    Returns `(has_conflict, human_message)`.
    """
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, ""

    target_norm = (target_base or "reshade").strip().lower()

    manifest_file = td / ".dlss5_manifest.json"
    manifest_base = ""
    if manifest_file.is_file():
        try:
            mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
            if isinstance(mdata, dict):
                manifest_base = str(mdata.get("engine_base") or "").strip().lower()
        except Exception:
            pass

    has_optiscaler = (
        manifest_base == "optiscaler"
        or (td / "OptiScaler.ini").is_file()
        or (td / "OptiScaler.dll").is_file()
    )
    if not has_optiscaler:
        for slot in ("dxgi.dll", "winmm.dll", "version.dll", "d3d12.dll", "d3d11.dll"):
            p = td / slot
            if p.is_file():
                sig = _read_sig_bytes(p)
                if b"OptiScaler" in sig or b"libxess" in sig:
                    has_optiscaler = True
                    break

    has_reshade = (
        manifest_base == "reshade"
        or (td / "ReShade.ini").is_file()
        or (td / "ReShade64.dll").is_file()
        or any(td.glob("*.addon64"))
        or any(td.glob("*.addon32"))
    )
    if not has_reshade:
        for slot in ("dxgi.dll", "d3d12.dll", "d3d11.dll", "d3d10.dll", "d3d9.dll", "d3d8.dll", "ddraw.dll", "opengl32.dll"):
            p = td / slot
            if p.is_file():
                sig = _read_sig_bytes(p)
                if b"ReShade" in sig or b"crosire" in sig:
                    has_reshade = True
                    break

    if target_norm == "reshade" and has_optiscaler:
        return (
            True,
            "检测到游戏目录已安装 OptiScaler 引擎，ReShade 与 OptiScaler 两套互斥引擎不能混装切换；请先执行「还原 / 卸载」清理后再重新注入。",
        )
    if target_norm == "optiscaler" and has_reshade:
        return (
            True,
            "检测到游戏目录已安装 ReShade 引擎，OptiScaler 与 ReShade 两套互斥引擎不能混装切换；请先执行「还原 / 卸载」清理后再重新注入。",
        )
    return False, ""


# =========================================================================
# 5. Comment-Preserving INI Hotkey Reader/Writer & Game Preferences
# =========================================================================

_SECTION_HEADER_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(?:[;#].*)?$")


def _parse_vk_value(raw: str, default_vk: Optional[int] = None) -> Optional[int]:
    s = (raw or "").strip()
    if not s:
        return default_vk
    if s.lower() == "auto":
        return default_vk
    first_tok = s.split(",", 1)[0].strip()
    if not first_tok or first_tok.lower() == "auto":
        return default_vk
    try:
        vk = int(first_tok, 0)
        return vk if vk > 0 else None
    except ValueError:
        return None


def _read_ini_key(ini_path: Path, sections: Sequence[str], key: str) -> Optional[str]:
    if not ini_path.is_file():
        return None
    try:
        text = ini_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return None

    key_low = key.lower()
    sec_map: Dict[str, str] = {}
    current_sec = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";") or stripped.startswith("#"):
            continue
        m = _SECTION_HEADER_RE.match(line)
        if m:
            current_sec = m.group(1).strip().lower()
            continue
        if "=" in line:
            k_part, v_part = line.split("=", 1)
            if k_part.strip().lower() == key_low and current_sec not in sec_map:
                sec_map[current_sec] = v_part.strip()

    for sec in sections:
        hit = sec_map.get(sec.lower())
        if hit is not None:
            return hit
    return None


def _update_ini_key_in_place(
    ini_path: Path,
    primary_section: str,
    key: str,
    value: str,
    also_sync_existing_sections: Sequence[str] = (),
) -> Tuple[bool, str]:
    """
    Update `[primary_section] key=value` in an INI file while preserving all
    unrelated sections, keys, comments (`;`/`#`), blank lines, and line endings.
    """
    if ini_path.is_file():
        try:
            raw_text = ini_path.read_text(encoding="utf-8", errors="ignore")
        except PermissionError:
            return False, f"配置文件被占用或只读: {ini_path.name}，请先关闭游戏后重试。"
        except OSError as exc:
            return False, f"读取配置文件失败 ({ini_path.name}): {exc}"
    else:
        raw_text = ""

    newline = "\r\n" if "\r\n" in raw_text else "\n"
    lines = raw_text.splitlines()
    sync_lows = {s.lower() for s in also_sync_existing_sections}
    primary_low = primary_section.lower()
    key_low = key.lower()

    new_lines: List[str] = []
    current_sec = ""
    primary_found = False
    primary_written = False

    def _insert_at_section_tail(target_lines: List[str], kv_line: str) -> None:
        idx = len(target_lines)
        while idx > 0 and not target_lines[idx - 1].strip():
            idx -= 1
        target_lines.insert(idx, kv_line)

    for line in lines:
        m = _SECTION_HEADER_RE.match(line)
        if m:
            if current_sec == primary_low and not primary_written:
                _insert_at_section_tail(new_lines, f"{key}={value}")
                primary_written = True
            current_sec = m.group(1).strip().lower()
            if current_sec == primary_low:
                primary_found = True
            new_lines.append(line)
            continue

        stripped = line.strip()
        if (
            "=" in line
            and not stripped.startswith(";")
            and not stripped.startswith("#")
            and (current_sec == primary_low or current_sec in sync_lows)
        ):
            k_part, _ = line.split("=", 1)
            if k_part.strip().lower() == key_low:
                if current_sec == primary_low:
                    if not primary_written:
                        new_lines.append(f"{k_part.strip()}={value}")
                        primary_written = True
                    # Drop duplicate keys in the primary section cleanly
                    continue
                new_lines.append(f"{k_part.strip()}={value}")
                continue

        new_lines.append(line)

    if current_sec == primary_low and not primary_written:
        _insert_at_section_tail(new_lines, f"{key}={value}")
        primary_written = True

    if not primary_found:
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
        new_lines.append(f"[{primary_section}]")
        new_lines.append(f"{key}={value}")

    out_text = newline.join(new_lines)
    if raw_text.endswith(("\n", "\r\n")) or not raw_text:
        out_text += newline

    try:
        ini_path.parent.mkdir(parents=True, exist_ok=True)
        ini_path.write_text(out_text, encoding="utf-8")
        return True, ""
    except PermissionError:
        return False, f"配置文件被占用或无写权限: {ini_path.name}"
    except OSError as exc:
        return False, f"写入配置文件失败 ({ini_path.name}): {exc}"


def read_reshade_hotkey(target_dir: Union[str, Path]) -> Optional[int]:
    """Read active overlay hotkey VK from `ReShade.ini` (`[INPUT]` -> `KeyOverlay`, fallback `[OVERLAY]`)."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return None
    raw = _read_ini_key(td / "ReShade.ini", ("INPUT", "OVERLAY"), "KeyOverlay")
    if raw is None:
        return None
    return _parse_vk_value(raw, DEFAULT_RESHADE_VK)


def write_reshade_hotkey(target_dir: Union[str, Path], vk: int) -> Tuple[bool, str]:
    """Write `[INPUT] KeyOverlay=<VK>,0,0,0` to `ReShade.ini`, preserving unrelated settings and comments."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, f"目标目录不存在: {target_dir}"
    ini_path = td / "ReShade.ini"
    ok, err = _update_ini_key_in_place(
        ini_path,
        primary_section="INPUT",
        key="KeyOverlay",
        value=f"{int(vk)},0,0,0",
        also_sync_existing_sections=("OVERLAY",),
    )
    if ok:
        nr_ini = td / "nvngx_dlssnr.ini"
        if nr_ini.is_file() and _read_ini_key(nr_ini, ("DLSSNR_Proxy",), "ReShadeKey") is not None:
            _update_ini_key_in_place(
                nr_ini,
                primary_section="DLSSNR_Proxy",
                key="ReShadeKey",
                value=str(int(vk)),
            )
    return ok, err


def read_optiscaler_hotkey(target_dir: Union[str, Path]) -> Optional[int]:
    """
    Read active OptiScaler menu hotkey VK from `OptiScaler.ini`.
    Per upstream/reference OptiScaler.ini, the real section is `[Menu] ShortcutKey`
    (with `[Hotkeys] ShortcutKey` supported as fallback).
    """
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return None
    raw = _read_ini_key(td / "OptiScaler.ini", ("Menu", "Hotkeys"), "ShortcutKey")
    if raw is None:
        return None
    return _parse_vk_value(raw, DEFAULT_OPTISCALER_VK)


def write_optiscaler_hotkey(target_dir: Union[str, Path], vk: int) -> Tuple[bool, str]:
    """Write `[Menu] ShortcutKey=<VK>` to `OptiScaler.ini`, preserving unrelated settings and comments."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, f"目标目录不存在: {target_dir}"
    ini_path = td / "OptiScaler.ini"
    return _update_ini_key_in_place(
        ini_path,
        primary_section="Menu",
        key="ShortcutKey",
        value=str(int(vk)),
        also_sync_existing_sections=("Hotkeys",),
    )


def read_dashdogy_hotkey(target_dir: Union[str, Path]) -> Optional[int]:
    """Read active Mode A (dashdogy) overlay hotkey VK from `RTX40MFG-UI.ini` / `RTXMFG-UI.ini` / `mfg_unlocker.ini`."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return None
    for ini_name, secs in (
        ("RTX40MFG-UI.ini", ("Overlay",)),
        ("RTXMFG-UI.ini", ("General",)),
        ("mfg_unlocker.ini", ("General",)),
    ):
        raw = _read_ini_key(td / ini_name, secs, "ToggleKey")
        if raw is not None:
            vk = _parse_vk_value(raw, DEFAULT_DASHD0GY_VK)
            if vk is not None and vk > 0:
                return vk
    return None


def write_dashdogy_hotkey(target_dir: Union[str, Path], vk: int) -> Tuple[bool, str]:
    """Write Mode A (dashdogy) overlay hotkey VK into `RTX40MFG-UI.ini` and sync sibling Mode A configs."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, f"目标目录不存在: {target_dir}"
    vk_int = int(vk)
    label = vk_to_label(vk_int, "dashdogy")
    is_mode_a_dir = (
        (td / "RTX40MFG-UI.ini").is_file()
        or (td / "RTXMFG-UI.ini").is_file()
        or not (td / "OptiScaler.ini").is_file()
    )

    ok, err = _update_ini_key_in_place(
        td / "RTX40MFG-UI.ini",
        primary_section="Overlay",
        key="ToggleKey",
        value=str(vk_int),
    )
    if not ok:
        return False, err

    for sib_name in ("RTXMFG-UI.ini", "mfg_unlocker.ini"):
        sib_path = td / sib_name
        if sib_path.is_file():
            sib_ok, sib_err = _update_ini_key_in_place(
                sib_path,
                primary_section="General",
                key="ToggleKey",
                value=str(vk_int),
            )
            if not sib_ok:
                return False, sib_err
            _update_ini_key_in_place(
                sib_path,
                primary_section="General",
                key="MenuKey",
                value=label,
            )

    univ_json = td / "RTXMFG-Universal.json"
    if univ_json.is_file() and is_mode_a_dir:
        try:
            u_data = json.loads(univ_json.read_text(encoding="utf-8"))
            if isinstance(u_data, dict):
                u_data["hotkey"] = vk_int
                u_data["menuKey"] = label
                if "xemfgStreamline" in u_data or "xemfgStandalone" in u_data:
                    u_data["xemfgStreamline"] = 0
                    if u_data.get("xemfgStandalone") in (1, True, "1", "true", "True"):
                        u_data["followGame"] = False
                        u_data["mode"] = "fixed"
                univ_json.write_text(json.dumps(u_data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    return True, ""


def vk_to_label(vk: Optional[int], base: str = "reshade") -> str:
    base_norm = (base or "reshade").strip().lower()
    if vk is None:
        if base_norm == "optiscaler":
            return "Insert"
        if base_norm == "dashdogy":
            return "Backspace"
        return "Home"
    if base_norm == "optiscaler":
        presets = OPTISCALER_HOTKEY_PRESETS
    elif base_norm == "dashdogy":
        presets = DASHD0GY_HOTKEY_PRESETS
    else:
        presets = RESHADE_HOTKEY_PRESETS
    for item in presets:
        if int(item["vk"]) == int(vk):
            return str(item["label"])
    if int(vk) in _COMMON_VK_LABELS:
        return _COMMON_VK_LABELS[int(vk)]
    return f"VK {int(vk)}"


def _game_prefs_path() -> Path:
    try:
        from common.config_manager import get_app_config_dir
        return get_app_config_dir("app6_dlss5") / "game_prefs.json"
    except Exception:
        p = Path(os.environ.get("APPDATA", ".")) / "ToolboxMaster" / "config" / "app6_dlss5" / "game_prefs.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


def _norm_dir_key(target_dir: Union[str, Path, None]) -> str:
    if not target_dir:
        return ""
    return os.path.normpath(str(target_dir)).strip().lower()


def load_game_prefs(target_dir: Union[str, Path, None]) -> Dict[str, Any]:
    key = _norm_dir_key(target_dir)
    if not key:
        return {}
    path = _game_prefs_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            entry = data.get(key)
            return dict(entry) if isinstance(entry, dict) else {}
    except Exception:
        pass
    return {}


def save_game_prefs(target_dir: Union[str, Path, None], **kwargs: Any) -> bool:
    key = _norm_dir_key(target_dir)
    if not key:
        return False
    path = _game_prefs_path()
    try:
        data: Dict[str, Any] = {}
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        cur = data.get(key)
        if not isinstance(cur, dict):
            cur = {}
        for k, v in kwargs.items():
            if v is None:
                cur.pop(k, None)
            else:
                cur[k] = v
        data[key] = cur
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception:
        return False


def resolve_effective_hotkey(target_dir: Union[str, Path, None], base: str = "reshade") -> Tuple[int, str]:
    """
    Resolve effective hotkey VK for `target_dir` and `base` (`reshade` / `optiscaler` / `dashdogy`).
    Priority: live `.ini` -> saved per-game preference -> base default.
    Returns `(vk, source)` where `source` is `'ini' | 'pref' | 'default'`.
    """
    base_norm = (base or "reshade").strip().lower()
    if base_norm == "optiscaler":
        default_vk = DEFAULT_OPTISCALER_VK
    elif base_norm == "dashdogy":
        default_vk = DEFAULT_DASHD0GY_VK
    else:
        default_vk = DEFAULT_RESHADE_VK

    if target_dir:
        if base_norm == "optiscaler":
            live_vk = read_optiscaler_hotkey(target_dir)
        elif base_norm == "dashdogy":
            live_vk = read_dashdogy_hotkey(target_dir)
        else:
            live_vk = read_reshade_hotkey(target_dir)
        if live_vk is not None:
            return live_vk, "ini"

        prefs = load_game_prefs(target_dir)
        if base_norm == "optiscaler":
            pref_key = "optiscaler_vk"
        elif base_norm == "dashdogy":
            pref_key = "dashdogy_vk"
        else:
            pref_key = "reshade_vk"
        if pref_key in prefs:
            try:
                vk = int(prefs[pref_key])
                if vk > 0:
                    return vk, "pref"
            except Exception:
                pass

    return default_vk, "default"


def apply_or_save_hotkey(
    target_dir: Union[str, Path, None],
    base: str,
    vk: int,
) -> Tuple[bool, bool, str]:
    """
    Save hotkey preference for the game, and if the target INI already exists
    (game is injected), write it immediately into the INI without reinjection.
    Returns `(ok, wrote_ini_live, message)`.
    """
    base_norm = (base or "reshade").strip().lower()
    vk_int = int(vk)
    label = vk_to_label(vk_int, base_norm)
    if base_norm == "optiscaler":
        pref_key = "optiscaler_vk"
    elif base_norm == "dashdogy":
        pref_key = "dashdogy_vk"
    else:
        pref_key = "reshade_vk"
    save_game_prefs(target_dir, **{pref_key: vk_int})

    td = Path(target_dir) if target_dir else None
    if base_norm == "optiscaler":
        ini_name = "OptiScaler.ini"
        has_live = bool(td and (td / ini_name).is_file())
    elif base_norm == "dashdogy":
        ini_name = "RTX40MFG-UI.ini"
        has_live = bool(td and ((td / "RTX40MFG-UI.ini").is_file() or (td / "RTXMFG-UI.ini").is_file()))
    else:
        ini_name = "ReShade.ini"
        has_live = bool(td and (td / ini_name).is_file())

    if has_live and td is not None:
        if base_norm == "optiscaler":
            ok, err = write_optiscaler_hotkey(td, vk_int)
        elif base_norm == "dashdogy":
            ok, err = write_dashdogy_hotkey(td, vk_int)
        else:
            ok, err = write_reshade_hotkey(td, vk_int)
        if not ok:
            return False, False, err
        return True, True, f"已实时写入 {ini_name}：面板快捷键已设为 {label}（免重装，重启游戏生效）"

    return True, False, f"已保存该游戏的面板快捷键偏好：{label}（注入时自动写入 {ini_name}）"
