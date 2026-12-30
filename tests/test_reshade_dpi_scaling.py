# -*- coding: utf-8 -*-
"""
Regression tests for ReShade 6.9+ DPI-aware [STYLE] FontScale handling across:
  - common.reshade_style
  - apps.app2_mfg.core.ini_sync.IniConfigManager.sync_legacy_reshade_forward
  - apps.app6_dlss5.engine.injector.ensure_reshade_chinese_ini
  - apps.app2_mfg.core.rhi_installer.RHIInstaller.ensure_rhi_chinese_templates
"""

from __future__ import annotations

import configparser
from pathlib import Path
from unittest import mock

import pytest

from common.reshade_style import (
    RESHADE_DEFAULT_FONT_PATH,
    build_reshade_style_updates,
    compute_reshade_font_scale,
    format_reshade_font_scale,
)


def _read_ini(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(path, encoding="utf-8")
    return cp


@pytest.mark.parametrize(
    "phys_height,dpi_scale,expected",
    [
        (1080, 1.0, 1.0),
        (1080, 1.25, 1.25),
        (1080, 1.5, 1.5),
        (1440, 1.0, 1.5),
        (1440, 1.25, 1.5),
        (1440, 1.75, 1.75),
        (1600, 1.0, 1.5),
        (2160, 1.0, 2.0),
        (2160, 1.5, 2.0),
        (2160, 2.0, 2.0),
        (2880, 1.0, 2.5),
        (4320, 4.0, 3.0),  # clamped at max 3.0
    ],
)
def test_compute_reshade_font_scale_tiers(phys_height, dpi_scale, expected):
    assert compute_reshade_font_scale(phys_height, dpi_scale) == pytest.approx(expected)


def test_build_reshade_style_updates_fresh_4k():
    updates = build_reshade_style_updates(existing_style={}, recommended_scale=2.0)
    assert updates == {
        "Font": RESHADE_DEFAULT_FONT_PATH,
        "EditorFont": RESHADE_DEFAULT_FONT_PATH,
        "FontSize": "13",
        "EditorFontSize": "26",
        "FontScale": "2.000000",
    }


def test_build_reshade_style_updates_heals_stuck_691_scale():
    # ReShade 6.9.1 locks FontScale=1.000000 when a game starts with a small splash window
    stuck = {
        "Font": RESHADE_DEFAULT_FONT_PATH,
        "EditorFont": RESHADE_DEFAULT_FONT_PATH,
        "FontSize": "13",
        "EditorFontSize": "13",
        "FontScale": "1.000000",
    }
    updates = build_reshade_style_updates(existing_style=stuck, recommended_scale=2.0)
    assert updates == {"FontScale": "2.000000"}

    # ReShade 6.9 sentinel 0.000000 is also healed
    sentinel = dict(stuck, FontScale="0.000000")
    updates_zero = build_reshade_style_updates(existing_style=sentinel, recommended_scale=1.5)
    assert updates_zero == {"FontScale": "1.500000"}


def test_build_reshade_style_updates_preserves_user_customization():
    # Custom Ctrl+MouseWheel FontScale (e.g. 1.75 or 0.75) must be preserved
    custom_scale = {
        "Font": r"C:\Windows\Fonts\simhei.ttf",
        "EditorFont": r"C:\Windows\Fonts\simhei.ttf",
        "FontSize": "13",
        "EditorFontSize": "16",
        "FontScale": "1.750000",
    }
    assert build_reshade_style_updates(existing_style=custom_scale, recommended_scale=2.0) == {}

    smaller_custom = dict(custom_scale, FontScale="0.750000")
    assert build_reshade_style_updates(existing_style=smaller_custom, recommended_scale=2.0) == {}

    # Custom FontSize with FontScale=1.000000 (user explicitly sized via FontSize=22) must NOT be overridden
    custom_size = {
        "Font": RESHADE_DEFAULT_FONT_PATH,
        "EditorFont": RESHADE_DEFAULT_FONT_PATH,
        "FontSize": "22",
        "EditorFontSize": "20",
        "FontScale": "1.000000",
    }
    assert build_reshade_style_updates(existing_style=custom_size, recommended_scale=2.0) == {}


def test_ini_sync_writes_style_section_and_heals_stuck_scale(tmp_path: Path):
    from apps.app2_mfg.core.ini_sync import IniConfigManager

    with mock.patch("common.reshade_style.detect_reshade_font_scale", return_value=2.0):
        ok = IniConfigManager.sync_legacy_reshade_forward(tmp_path, {"force_multiplier": 3})
        assert ok

    ini_path = tmp_path / "ReShade.ini"
    cp = _read_ini(ini_path)
    assert cp.get("OVERLAY", "Language") == "zh-CN"
    assert cp.get("OVERLAY", "NoFontScaling") == "0"
    assert cp.get("OVERLAY", "TutorialProgress") == "4"
    assert not cp.has_option("OVERLAY", "FontSize")
    assert not cp.has_option("OVERLAY", "Font")
    assert cp.get("INPUT", "KeyOverlay") == "36,0,0,0"
    assert cp.get("STYLE", "Font") == RESHADE_DEFAULT_FONT_PATH
    assert cp.get("STYLE", "FontSize") == "13"
    assert cp.get("STYLE", "FontScale") == format_reshade_font_scale(2.0)

    # Simulate ReShade 6.9.1 locking FontScale=1.000000 -> next sync heals back to 2.000000
    ini_path.write_text(
        "[INPUT]\nKeyOverlay=119,0,0,0\n\n"
        "[OVERLAY]\nLanguage=zh-CN\n\n"
        "[STYLE]\nFont=C:\\Windows\\Fonts\\msyh.ttc\nFontSize=13\nFontScale=1.000000\n",
        encoding="utf-8",
    )
    with mock.patch("common.reshade_style.detect_reshade_font_scale", return_value=2.0):
        IniConfigManager.sync_legacy_reshade_forward(tmp_path, {"force_multiplier": 4})

    cp2 = _read_ini(ini_path)
    assert cp2.get("STYLE", "FontScale") == "2.000000"
    # Existing custom hotkey in [INPUT] must be preserved
    assert cp2.get("INPUT", "KeyOverlay") == "119,0,0,0"


def test_dlss5_injector_writes_style_section_and_preserves_custom(tmp_path: Path):
    from apps.app6_dlss5.engine.injector import ensure_reshade_chinese_ini

    ini_path = tmp_path / "ReShade.ini"
    with mock.patch("common.reshade_style.detect_reshade_font_scale", return_value=1.5):
        ensure_reshade_chinese_ini(ini_path, mode="MODE_A")

    cp = _read_ini(ini_path)
    assert cp.get("OVERLAY", "Language") == "zh-CN"
    assert cp.get("OVERLAY", "NoFontScaling") == "0"
    assert not cp.has_option("OVERLAY", "FontSize")
    assert cp.get("STYLE", "Font") == RESHADE_DEFAULT_FONT_PATH
    assert cp.get("STYLE", "FontSize") == "13"
    assert cp.get("STYLE", "FontScale") == "1.500000"

    # Second run is idempotent (no blank-line bloat or rewrite)
    before = ini_path.read_text(encoding="utf-8")
    with mock.patch("common.reshade_style.detect_reshade_font_scale", return_value=1.5):
        ensure_reshade_chinese_ini(ini_path, mode="MODE_A")
    assert ini_path.read_text(encoding="utf-8") == before

    # User customizes FontScale to 2.250000 -> must be preserved
    ini_path.write_text(before.replace("FontScale=1.500000", "FontScale=2.250000"), encoding="utf-8")
    with mock.patch("common.reshade_style.detect_reshade_font_scale", return_value=1.5):
        ensure_reshade_chinese_ini(ini_path, mode="MODE_A")
    cp3 = _read_ini(ini_path)
    assert cp3.get("STYLE", "FontScale") == "2.250000"


def test_rhi_installer_migrates_legacy_overlay_fonts_to_style(tmp_path: Path, monkeypatch):
    from apps.app2_mfg.core.rhi_installer import RHIInstaller

    inis_dir = tmp_path / "RHI" / "inis"
    inis_dir.mkdir(parents=True)
    tpl = inis_dir / "reshade.ini"
    tpl.write_text(
        "[GENERAL]\nPerformanceMode=0\n\n"
        "[OVERLAY]\nLanguage=zh-CN\nFont=C:\\Windows\\Fonts\\msyh.ttc\nFontSize=18\nTutorialProgress=4\n\n"
        "[STYLE]\nfontscale=1.000000\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with mock.patch("common.reshade_style.detect_reshade_font_scale", return_value=2.0):
        assert RHIInstaller.ensure_rhi_chinese_templates() is True

    cp = _read_ini(tpl)
    assert cp.get("OVERLAY", "Language") == "zh-CN"
    assert cp.get("OVERLAY", "NoFontScaling") == "0"
    assert not cp.has_option("OVERLAY", "FontSize")
    assert cp.get("STYLE", "Font") == RESHADE_DEFAULT_FONT_PATH
    assert cp.get("STYLE", "FontSize") == "13"
    assert cp.get("STYLE", "FontScale") == "2.000000"
    # Ensure no duplicate case-variant key remains
    style_lines = [
        line.strip().lower()
        for line in tpl.read_text(encoding="utf-8").splitlines()
        if line.strip().lower().startswith("fontscale=")
    ]
    assert len(style_lines) == 1
