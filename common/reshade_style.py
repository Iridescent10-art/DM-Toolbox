# -*- coding: utf-8 -*-
"""
ReShade 6.9+ DPI-Aware [STYLE] & [OVERLAY] Configuration Helper.
================================================================
Single source of truth for generating and healing ReShade.ini font/scaling
sections across Mode D (MFG Unlock), DLSS 5, and RHI templates.

Why this exists:
1. ReShade reads ``Font``, ``FontSize``, ``FontScale``, ``EditorFont``, and
   ``EditorFontSize`` from ``[STYLE]``, NOT ``[OVERLAY]``.
2. Starting with ReShade 6.9.0/6.9.1 (upstream commit 1174c45), automatic
   high-DPI resolution scaling in ``build_font_atlas()`` only triggers once
   when ``[STYLE] FontScale`` is absent (sentinel ``0.0``) AND ``FontSize``
   is ``13``. If a game initializes with a smaller splash/windowed swapchain
   (``_height < 1440``) before switching to 2K/4K, or if an existing
   ``ReShade.ini`` already contains ``FontScale=1.000000``, ReShade 6.9.1
   permanently locks the overlay and addons (e.g. MFG Unlock 2.1.1) to tiny
   13 px text.

By querying the primary monitor's true physical vertical resolution (via
``EnumDisplaySettingsW``) and Windows system DPI, we write explicit
``[STYLE] FontSize=13`` + ``FontScale=<scale>`` while preserving any
user-customized ``FontSize`` or ``FontScale``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

RESHADE_DEFAULT_FONT_PATH = r"C:\Windows\Fonts\msyh.ttc"
RESHADE_BASE_FONT_SIZE = 13
RESHADE_MIN_FONT_SCALE = 1.0
RESHADE_MAX_FONT_SCALE = 3.0


def _read_windows_display_metrics() -> Tuple[int, float]:
    """
    Return ``(physical_height_px, system_dpi_scale)`` for the primary Windows display.
    Uses ``EnumDisplaySettingsW(ENUM_CURRENT_SETTINGS)`` so the returned physical
    height is accurate even when the calling process is not DPI-aware.
    """
    if os.name != "nt":
        return (1080, 1.0)

    phys_height = 0
    dpi_scale = 1.0

    try:
        import ctypes
        from ctypes import wintypes

        class _DEVMODEW(ctypes.Structure):
            _fields_ = [
                ("dmDeviceName", wintypes.WCHAR * 32),
                ("dmSpecVersion", wintypes.WORD),
                ("dmDriverVersion", wintypes.WORD),
                ("dmSize", wintypes.WORD),
                ("dmDriverExtra", wintypes.WORD),
                ("dmFields", wintypes.DWORD),
                ("dmPositionX", wintypes.LONG),
                ("dmPositionY", wintypes.LONG),
                ("dmDisplayOrientation", wintypes.DWORD),
                ("dmDisplayFixedOutput", wintypes.DWORD),
                ("dmColor", ctypes.c_short),
                ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short),
                ("dmFormName", wintypes.WCHAR * 32),
                ("dmLogPixels", wintypes.WORD),
                ("dmBitsPerPel", wintypes.DWORD),
                ("dmPelsWidth", wintypes.DWORD),
                ("dmPelsHeight", wintypes.DWORD),
                ("dmDisplayFlags", wintypes.DWORD),
                ("dmDisplayFrequency", wintypes.DWORD),
                ("dmICMMethod", wintypes.DWORD),
                ("dmICMIntent", wintypes.DWORD),
                ("dmMediaType", wintypes.DWORD),
                ("dmDitherType", wintypes.DWORD),
                ("dmReserved1", wintypes.DWORD),
                ("dmReserved2", wintypes.DWORD),
                ("dmPanningWidth", wintypes.DWORD),
                ("dmPanningHeight", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        devmode = _DEVMODEW()
        devmode.dmSize = ctypes.sizeof(_DEVMODEW)
        ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
        if user32.EnumDisplaySettingsW(None, ENUM_CURRENT_SETTINGS, ctypes.byref(devmode)):
            if devmode.dmPelsHeight > 0:
                phys_height = int(devmode.dmPelsHeight)

        SM_CYSCREEN = 1
        logical_height = int(user32.GetSystemMetrics(SM_CYSCREEN))
        if phys_height <= 0 and logical_height > 0:
            phys_height = logical_height

        # System DPI scale (Windows 10 1607+ GetDpiForSystem, fallback to GDI LOGPIXELSY)
        try:
            dpi = int(user32.GetDpiForSystem())
            if dpi >= 96:
                dpi_scale = dpi / 96.0
        except Exception:
            try:
                hdc = user32.GetDC(0)
                if hdc:
                    try:
                        LOGPIXELSY = 90
                        dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, LOGPIXELSY))
                        if dpi >= 96:
                            dpi_scale = dpi / 96.0
                    finally:
                        user32.ReleaseDC(0, hdc)
            except Exception:
                pass

        # When running in a DPI-unaware process, GetDpiForSystem() reports 96 while
        # EnumDisplaySettingsW returns true physical pixels and SM_CYSCREEN returns
        # logical pixels; their ratio recovers the true Windows DPI scale.
        if phys_height > 0 and logical_height > 0 and phys_height > logical_height:
            ratio_scale = phys_height / float(logical_height)
            if ratio_scale > dpi_scale:
                dpi_scale = ratio_scale
    except Exception:
        pass

    return (phys_height if phys_height > 0 else 1080, dpi_scale if dpi_scale >= 1.0 else 1.0)


def compute_reshade_font_scale(
    phys_height: int,
    dpi_scale: float = 1.0,
) -> float:
    """
    Compute the recommended ReShade ``[STYLE] FontScale`` quantized to 0.25 steps
    (matching ReShade's own ``Ctrl + MouseWheel`` increment and auto-scale tiers).

    Tiers aligned with ReShade ``runtime_gui.cpp``:
      - ``phys_height >= 2880`` (5K+): base 2.5
      - ``phys_height >= 2160`` (4K):  base 2.0
      - ``phys_height >= 1440`` (2K):  base 1.5
      - otherwise (1080p & below):     base 1.0

    Also respects Windows DPI scaling (e.g. 125%/150% on compact 1080p laptops)
    by taking ``max(res_scale, dpi_scale)``, quantized to 0.25 and clamped to
    ``[1.0, 3.0]``.
    """
    if phys_height >= 2880:
        res_scale = 2.5
    elif phys_height >= 2160:
        res_scale = 2.0
    elif phys_height >= 1440:
        res_scale = 1.5
    else:
        res_scale = 1.0

    raw = max(res_scale, float(dpi_scale or 1.0))
    quantized = round(raw * 4.0) / 4.0
    return max(RESHADE_MIN_FONT_SCALE, min(RESHADE_MAX_FONT_SCALE, quantized))


def detect_reshade_font_scale() -> float:
    """Detect the recommended ReShade ``[STYLE] FontScale`` for the current host display."""
    phys_height, dpi_scale = _read_windows_display_metrics()
    return compute_reshade_font_scale(phys_height, dpi_scale)


def format_reshade_font_scale(scale: float) -> str:
    """Format FontScale identically to ReShade's ``save_config_gui()`` output."""
    return f"{float(scale):.6f}"


def _ci_get(mapping: Optional[Mapping[str, str]], key: str) -> Optional[str]:
    if not mapping:
        return None
    target = key.lower()
    for k, v in mapping.items():
        if str(k).strip().lower() == target:
            return str(v).strip()
    return None


def _parse_float(value: Optional[str]) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_reshade_section_ci(ini_path: Path, section_name: str) -> Dict[str, str]:
    """Read a single INI section from ``ReShade.ini`` (case-insensitive section match)."""
    result: Dict[str, str] = {}
    if not ini_path.exists():
        return result
    target = section_name.strip().lower()
    in_section = False
    try:
        for raw_line in ini_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith(";") or stripped.startswith("#"):
                continue
            if stripped.startswith("[") and "]" in stripped:
                sec = stripped[1:stripped.index("]")].strip().lower()
                in_section = (sec == target)
                continue
            if in_section and "=" in stripped:
                k, v = stripped.split("=", 1)
                result[k.strip()] = v.strip()
    except Exception:
        pass
    return result


def build_reshade_style_updates(
    existing_style: Optional[Mapping[str, str]] = None,
    recommended_scale: Optional[float] = None,
    font_path: str = RESHADE_DEFAULT_FONT_PATH,
) -> Dict[str, str]:
    """
    Build the ``[STYLE]`` section updates for ``ReShade.ini``.

    Behavior:
    - Always ensures Chinese-capable ``Font`` and ``EditorFont`` are set if missing.
    - Keeps ``FontSize=13`` as the baseline when missing so ``FontScale`` maps
      1:1 with ReShade's resolution tiers (13 * 1.5 = 19.5 px on 2K, 13 * 2.0 =
      26 px on 4K). Preserves any user-customized ``FontSize`` (e.g. 18, 24).
    - Sets ``FontScale`` to ``recommended_scale`` when:
        * ``FontScale`` is missing, OR
        * ``FontScale <= 0.01`` (ReShade 6.9 sentinel), OR
        * ``FontScale`` is stuck at ``1.0`` (``abs(val - 1.0) < 0.01``) while
          ``FontSize`` is default (missing or ``~13``) and ``recommended_scale > 1.01``
          (heals the ReShade 6.9.1 small-splash-swapchain / upgrade lock bug).
    - Preserves any custom user ``FontScale`` (e.g. adjusted via Ctrl+MouseWheel).
    """
    scale = float(recommended_scale) if recommended_scale is not None else detect_reshade_font_scale()
    scale = max(RESHADE_MIN_FONT_SCALE, min(RESHADE_MAX_FONT_SCALE, scale))

    existing_font = _ci_get(existing_style, "Font")
    existing_editor_font = _ci_get(existing_style, "EditorFont")
    existing_font_size_raw = _ci_get(existing_style, "FontSize")
    existing_editor_font_size_raw = _ci_get(existing_style, "EditorFontSize")
    existing_font_scale_raw = _ci_get(existing_style, "FontScale")

    existing_font_size = _parse_float(existing_font_size_raw)
    existing_font_scale = _parse_float(existing_font_scale_raw)

    style_updates: Dict[str, str] = {}

    if not existing_font:
        style_updates["Font"] = font_path
    if not existing_editor_font:
        style_updates["EditorFont"] = font_path

    is_default_font_size = (
        existing_font_size is None or abs(existing_font_size - float(RESHADE_BASE_FONT_SIZE)) < 0.5
    )

    if existing_font_size is None:
        style_updates["FontSize"] = str(RESHADE_BASE_FONT_SIZE)

    if existing_editor_font_size_raw is None or existing_editor_font_size_raw == "":
        style_updates["EditorFontSize"] = str(int(round(RESHADE_BASE_FONT_SIZE * scale)))

    should_write_scale = False
    if existing_font_scale is None or existing_font_scale <= 0.01:
        should_write_scale = True
    elif is_default_font_size and abs(existing_font_scale - 1.0) < 0.01 and scale > 1.01:
        # Heal ReShade 6.9.1 stuck 1.0x scaling on 2K/4K / high-DPI monitors
        should_write_scale = True

    if should_write_scale:
        style_updates["FontScale"] = format_reshade_font_scale(scale)

    return style_updates
