# -*- coding: utf-8 -*-
"""
DM Wallpaper and Acrylic Readability Protection Engine.
======================================================
Strictly adheres to DM-Toolbox storage decoupling rules:
- Global Configuration: %APPDATA%/ToolboxMaster/config/wallpaper_config.json
- Sub-App Override:     %APPDATA%/ToolboxMaster/config/<SubAppName>/wallpaper_override.json
- Cache Storage:        %APPDATA%/ToolboxMaster/cache/wallpapers/

Features:
1. High-speed pre-scaled & pre-blurred image cache (max 2560x1440, WebP/PNG).
2. AspectFill background rendering with DWM rounded-corner clipping.
3. Dark / Light theme tint overlay layer (protection for readability).
4. Full JXR HDR screenshot support via native WIC conversion.
5. Source deletion fault tolerance (cached base image permanently preserved).
6. Cross-process / cross-window real-time synchronization.
"""

import os
import sys
import json
import time
import shutil
import hashlib
import weakref
import subprocess
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, Union, List

from PySide6.QtCore import (
    Qt, QObject, Signal, QTimer, QRect, QRectF, QPoint, QSize,
    QFileSystemWatcher, QThread
)
from PySide6.QtGui import (
    QPixmap, QImage, QImageReader, QPainter, QColor, QPen, QBrush, QPainterPath,
    QFont, QIcon, QCursor, QGuiApplication
)
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QSlider, QSpinBox, QProgressBar, QRadioButton, QButtonGroup, QFileDialog, QFrame,
    QMessageBox, QGraphicsDropShadowEffect, QApplication, QSizePolicy
)

# Root directory resolution
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from common.config_manager import (
    TOOLBOX_ROOT, resolve_toolbox_root, CACHE_ROOT, CONFIG_ROOT,
    get_global_theme, set_global_theme, register_reset_hook
)

# Dedicated storage paths in AppData
USER_WALLPAPERS_DIR = TOOLBOX_ROOT / "wallpapers"
WALLPAPERS_CACHE_DIR = CACHE_ROOT / "wallpapers"
GLOBAL_WALLPAPER_CONFIG_PATH = CONFIG_ROOT / "wallpaper_config.json"

SUPPORTED_WALLPAPER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

BUILTIN_WALLPAPER_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "shimanqian_4k",
        "name": "祀满潜 · 4K 原画 (3840×2160)",
        "path": "assets/wallpapers/shimanqian_4k.webp",
        "source_hash": "shimanqian_4k",
        "default_tint_dark": 0.60,
        "default_tint_light": 0.55,
    },
]

# App ID / SubApp name normalization mappings
APP_ID_MAPPING = {
    "launcher": "launcher",
    "main": "launcher",
    "app1_hardware": "hardware_master",
    "hardware_master": "hardware_master",
    "app2_mfg": "dlss_mfg",
    "dlss_mfg": "dlss_mfg",
    "app3_autohdr": "auto_hdr",
    "auto_hdr": "auto_hdr",
    "app4_dlss": "upscale_hud",
    "upscale_hud": "upscale_hud",
    "app5_jxr": "jxr_converter",
    "jxr_converter": "jxr_converter",
    "app6_dlss5": "dlss5_injector",
    "dlss5_injector": "dlss5_injector",
    "app7_gputaskman": "gpu_taskman",
    "gpu_taskman": "gpu_taskman",
    "app8_gpupref": "gpu_pref",
    "gpu_pref": "gpu_pref",
}

SUBAPP_TITLES = {
    "launcher": "DM工具箱 (主程序)",
    "hardware_master": "全硬件配置大师",
    "dlss_mfg": "DLSS多帧生成补丁",
    "auto_hdr": "Windows Auto HDR 管理器",
    "upscale_hud": "全架构超分与插帧指示器",
    "jxr_converter": "JXR HDR 转换器",
    "dlss5_injector": "DLSS 5 插件一键注入",
    "gpu_taskman": "GPU 任务管理器",
    "gpu_pref": "显卡显存分配助手",
}

DEFAULT_WALLPAPER_CONFIG = {
    "enabled": True,
    "sync_mode": "unified",  # "unified" | "main_only" | "per_app"
    "preset_id": "shimanqian_4k",
    "source_hash": "shimanqian_4k",
    "source_path": "内置预设 · 祀满潜 (4K)",
    "cached_image_path": "assets/wallpapers/shimanqian_4k.webp",
    "blur_radius": 0,
    "tint_opacity_dark": 0.60,
    "tint_opacity_light": 0.55,
    "card_opacity": 0.50,
    "scale_mode": "aspect_fill",
    "subapp_overrides": {
        "hardware_master": {"enabled": True, "cached_image_path": ""},
        "dlss_mfg": {"enabled": True, "cached_image_path": ""},
        "auto_hdr": {"enabled": True, "cached_image_path": ""},
        "upscale_hud": {"enabled": True, "cached_image_path": ""},
        "jxr_converter": {"enabled": True, "cached_image_path": ""},
        "dlss5_injector": {"enabled": True, "cached_image_path": ""},
    }
}


def ensure_wallpaper_dirs():
    """Ensure wallpapers cache and user custom wallpaper directories exist in %APPDATA%/ToolboxMaster."""
    try:
        USER_WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
        WALLPAPERS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_ROOT.mkdir(parents=True, exist_ok=True)

        # Auto-seed default wallpaper assets if missing in cache
        defaults_wp_dir = ROOT_DIR / "defaults" / "wallpapers"
        if defaults_wp_dir.exists():
            for wp_file in defaults_wp_dir.iterdir():
                if wp_file.is_file():
                    target_f = WALLPAPERS_CACHE_DIR / wp_file.name
                    if not target_f.exists():
                        try:
                            shutil.copy2(wp_file, target_f)
                        except Exception:
                            pass

        # Auto-seed default wallpaper config if missing in config
        if not GLOBAL_WALLPAPER_CONFIG_PATH.exists():
            defaults_wp_cfg = ROOT_DIR / "defaults" / "wallpaper_config.json"
            if defaults_wp_cfg.exists():
                try:
                    shutil.copy2(defaults_wp_cfg, GLOBAL_WALLPAPER_CONFIG_PATH)
                except Exception:
                    pass
            else:
                try:
                    with open(GLOBAL_WALLPAPER_CONFIG_PATH, "w", encoding="utf-8") as f:
                        json.dump(DEFAULT_WALLPAPER_CONFIG, f, indent=2, ensure_ascii=False)
                except Exception:
                    pass
    except Exception:
        pass


ensure_wallpaper_dirs()


def normalize_subapp_id(app_id: Optional[str]) -> str:
    """Normalize any app string into official schema key."""
    if not app_id:
        return "launcher"
    return APP_ID_MAPPING.get(app_id.lower(), app_id.lower())


def get_subapp_override_path(subapp_id: str) -> Path:
    """Returns path to subapp override config: %APPDATA%/ToolboxMaster/config/<SubAppName>/wallpaper_override.json"""
    normalized = normalize_subapp_id(subapp_id)
    return CONFIG_ROOT / normalized / "wallpaper_override.json"


def resolve_cached_image_path(path_str: str) -> Optional[Path]:
    """Expands %APPDATA%, relative preset paths (assets/defaults), or user wallpapers and verifies existence."""
    if not path_str:
        return None
    expanded = os.path.expandvars(str(path_str))
    p = Path(expanded)
    if p.is_absolute() and p.exists():
        return p

    # Relative project preset path (e.g., assets/wallpapers/shimanqian_4k.webp or defaults/wallpapers/...)
    if not p.is_absolute():
        rel_root = ROOT_DIR / p
        if rel_root.exists():
            return rel_root

    # User persistent wallpapers directory (%APPDATA%/ToolboxMaster/wallpapers/)
    user_f = USER_WALLPAPERS_DIR / p.name
    if user_f.exists():
        return user_f

    # Cache wallpapers directory (%APPDATA%/ToolboxMaster/cache/wallpapers/)
    cache_f = WALLPAPERS_CACHE_DIR / p.name
    if cache_f.exists():
        return cache_f

    # Built-in assets/defaults fallbacks by basename
    assets_f = ROOT_DIR / "assets" / "wallpapers" / p.name
    if assets_f.exists():
        return assets_f

    defaults_f = ROOT_DIR / "defaults" / "wallpapers" / p.name
    if defaults_f.exists():
        try:
            WALLPAPERS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(defaults_f, cache_f)
            return cache_f
        except Exception:
            return defaults_f

    return p if p.exists() else None


def list_available_wallpapers() -> List[Dict[str, Any]]:
    """Return all built-in presets and user-imported persistent wallpapers."""
    ensure_wallpaper_dirs()
    items: List[Dict[str, Any]] = []
    seen_paths = set()

    for preset in BUILTIN_WALLPAPER_PRESETS:
        resolved = resolve_cached_image_path(preset["path"])
        if resolved and resolved.exists():
            items.append({
                "id": preset["id"],
                "name": preset["name"],
                "path": preset["path"],
                "resolved_path": str(resolved),
                "source_hash": preset.get("source_hash", preset["id"]),
                "default_tint_dark": preset.get("default_tint_dark", 0.60),
                "default_tint_light": preset.get("default_tint_light", 0.55),
                "is_custom": False,
            })
            seen_paths.add(str(resolved.resolve()).lower())

    if USER_WALLPAPERS_DIR.exists():
        user_files = [
            f for f in USER_WALLPAPERS_DIR.iterdir()
            if f.is_file() and f.suffix.lower() in SUPPORTED_WALLPAPER_EXTS
        ]
        user_files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        for uf in user_files:
            canon = str(uf.resolve()).lower()
            if canon in seen_paths:
                continue
            seen_paths.add(canon)
            display_stem = uf.stem
            # Strip prefix "custom_<12hex>_" for clean UI label when present
            if display_stem.startswith("custom_") and len(display_stem) > 20 and display_stem[19] == "_":
                display_stem = display_stem[20:]
            items.append({
                "id": f"custom:{uf.name}",
                "name": f"自定义 · {display_stem}",
                "path": f"%APPDATA%/ToolboxMaster/wallpapers/{uf.name}",
                "resolved_path": str(uf),
                "source_hash": uf.stem[:12],
                "default_tint_dark": 0.60,
                "default_tint_light": 0.55,
                "is_custom": True,
            })

    items.append({
        "id": "none",
        "name": "无壁纸 (纯色 / Mica)",
        "path": "",
        "resolved_path": "",
        "source_hash": "",
        "default_tint_dark": 0.20,
        "default_tint_light": 0.20,
        "is_custom": False,
        "is_none": True,
    })

    return items


def import_user_wallpaper(source_file: Union[str, Path]) -> Tuple[bool, str, Dict[str, Any]]:
    """Copy a local image (png/jpg/webp/bmp) into %APPDATA%/ToolboxMaster/wallpapers/ for persistence."""
    ensure_wallpaper_dirs()
    src = Path(source_file)
    if not src.exists() or not src.is_file():
        return False, "所选图片文件不存在。", {}
    ext = src.suffix.lower()
    if ext not in SUPPORTED_WALLPAPER_EXTS:
        return False, f"不支持的图片格式 {ext}，仅支持 png/jpg/webp/bmp。", {}

    try:
        data = src.read_bytes()
        short_hash = hashlib.sha256(data).hexdigest()[:12]
        clean_stem = "".join(
            ch if (ch.isalnum() or ch in ("-", "_", " ")) else "_"
            for ch in src.stem
        ).strip() or "wallpaper"
        dest_name = f"custom_{short_hash}_{clean_stem[:48]}{ext}"
        dest = USER_WALLPAPERS_DIR / dest_name
        if not dest.exists():
            shutil.copy2(src, dest)
        stored_rel = f"%APPDATA%/ToolboxMaster/wallpapers/{dest_name}"
        return True, "已持久化导入到本地壁纸目录", {
            "preset_id": f"custom:{dest_name}",
            "source_hash": short_hash,
            "source_path": dest_name,
            "cached_image_path": stored_rel,
            "resolved_path": str(dest),
        }
    except Exception as exc:
        return False, f"导入壁纸失败: {exc}", {}


# Windows that watch the wallpaper config for cross-process hot reload. A factory
# reset rewrites those entries, so every live watcher is re-attached afterwards.
_CONFIG_WATCHERS: "weakref.WeakSet" = weakref.WeakSet()


def register_config_watcher(watcher: QFileSystemWatcher) -> None:
    """Track a widget's config watcher so a factory reset can re-attach its paths."""
    try:
        _CONFIG_WATCHERS.add(watcher)
    except TypeError:
        pass


def refresh_config_watchers() -> None:
    """Re-add the config dir/file watch paths that a factory reset invalidated."""
    for watcher in list(_CONFIG_WATCHERS):
        try:
            watched = set(watcher.files()) | set(watcher.directories())
            for target in (GLOBAL_WALLPAPER_CONFIG_PATH.parent, GLOBAL_WALLPAPER_CONFIG_PATH):
                if target.exists() and str(target) not in watched:
                    watcher.addPath(str(target))
                    watched.add(str(target))
        except RuntimeError:
            # The C++ object is already gone (window closed); nothing to re-attach.
            pass
        except Exception:
            pass


register_reset_hook(refresh_config_watchers)


def load_wallpaper_config(subapp_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Self-healing loader for wallpaper configuration.
    Supports global and sub-app override hierarchy.
    """
    ensure_wallpaper_dirs()
    norm_id = normalize_subapp_id(subapp_id)

    # 1. Load global config
    cfg = json.loads(json.dumps(DEFAULT_WALLPAPER_CONFIG))
    if GLOBAL_WALLPAPER_CONFIG_PATH.exists():
        try:
            with open(GLOBAL_WALLPAPER_CONFIG_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    cfg.update(loaded)
                    # Merge subapp_overrides ensuring keys exist
                    if "subapp_overrides" in loaded and isinstance(loaded["subapp_overrides"], dict):
                        for k, v in DEFAULT_WALLPAPER_CONFIG["subapp_overrides"].items():
                            if k not in cfg["subapp_overrides"]:
                                cfg["subapp_overrides"][k] = v
        except Exception:
            pass

    # 2. Check sync_mode routing for subapps
    sync_mode = cfg.get("sync_mode", "unified")

    if norm_id != "launcher":
        if sync_mode == "main_only":
            # Disabled for all child windows
            cfg["enabled"] = False
            return cfg

        elif sync_mode == "per_app":
            # Check for dedicated override file in %APPDATA%/ToolboxMaster/config/<subapp>/wallpaper_override.json
            override_file = get_subapp_override_path(norm_id)
            if override_file.exists():
                try:
                    with open(override_file, "r", encoding="utf-8") as f:
                        ov = json.load(f)
                        if isinstance(ov, dict):
                            cfg.update(ov)
                            return cfg
                except Exception:
                    pass
            # Check in-memory subapp_overrides
            overrides = cfg.get("subapp_overrides", {})
            if norm_id in overrides and overrides[norm_id].get("enabled", False):
                cfg.update(overrides[norm_id])
                cfg["enabled"] = True
            else:
                cfg["enabled"] = False
            return cfg

    return cfg


def save_wallpaper_config(config: Dict[str, Any], subapp_id: Optional[str] = None):
    """
    Saves wallpaper configuration to %APPDATA%/ToolboxMaster/.
    If subapp_id is specified in 'per_app' mode, writes to the subapp's override file.
    """
    ensure_wallpaper_dirs()
    norm_id = normalize_subapp_id(subapp_id)
    sync_mode = config.get("sync_mode", "unified")

    # If saving dedicated override in per_app mode
    if norm_id != "launcher" and sync_mode == "per_app":
        override_file = get_subapp_override_path(norm_id)
        override_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(override_file, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

        # Also update global config's subapp_overrides entry
        global_cfg = load_wallpaper_config("launcher")
        if "subapp_overrides" not in global_cfg:
            global_cfg["subapp_overrides"] = {}
        global_cfg["subapp_overrides"][norm_id] = {
            "enabled": config.get("enabled", False),
            "cached_image_path": config.get("cached_image_path", ""),
            "blur_radius": config.get("blur_radius", 15),
            "tint_opacity_dark": config.get("tint_opacity_dark", 0.68),
            "tint_opacity_light": config.get("tint_opacity_light", 0.72),
            "card_opacity": config.get("card_opacity", 0.80),
        }
        try:
            with open(GLOBAL_WALLPAPER_CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(global_cfg, f, indent=2, ensure_ascii=False)
        except Exception:
            pass
        return

    # Normal save to global config
    try:
        with open(GLOBAL_WALLPAPER_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


def convert_jxr_to_png(jxr_path: Union[str, Path], output_png_path: Union[str, Path]) -> bool:
    """
    Converts a Windows HDR Screenshot (.jxr / JPEG-XR) to SDR PNG using Windows WIC via PowerShell.
    """
    cmd = [
        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
        f"""
        try {{
            Add-Type -AssemblyName PresentationCore
            $src = [System.IO.Path]::GetFullPath('{str(jxr_path).replace("'", "''")}')
            $dst = [System.IO.Path]::GetFullPath('{str(output_png_path).replace("'", "''")}')
            $decoder = [System.Windows.Media.Imaging.WmpBitmapDecoder]::new([System.Uri]::new($src), [System.Windows.Media.Imaging.BitmapCreateOptions]::None, [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad)
            $encoder = [System.Windows.Media.Imaging.PngBitmapEncoder]::new()
            $encoder.Frames.Add($decoder.Frames[0])
            $fs = [System.IO.FileStream]::new($dst, [System.IO.FileMode]::Create)
            $encoder.Save($fs)
            $fs.Close()
            exit 0
        }} catch {{
            exit 1
        }}
        """
    ]
    try:
        ret = subprocess.run(cmd, capture_output=True, timeout=10)
        return ret.returncode == 0 and Path(output_png_path).exists()
    except Exception:
        return False


def process_and_cache_wallpaper(
    source_file_path: Union[str, Path],
    blur_radius: int = 15,
    progress_callback = None
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Pre-processes wallpaper image into AppData cache with async progress:
    1. Handles .jxr / .png / .jpg / .webp / .bmp.
    2. Computes content hash for caching.
    3. Resizes to max 2560x1440 while keeping aspect ratio.
    4. Caches base image as bg_{hash}_base.png for permanent source-deletion fault tolerance.
    5. Pre-generates blurred image as bg_{hash}_blur{blur_radius}.png with hierarchical acceleration.
    """
    ensure_wallpaper_dirs()
    src = Path(source_file_path)
    if not src.exists():
        return False, f"源壁纸文件不存在: {src}", {}

    if progress_callback:
        progress_callback(10, "正在读取图片源文件...")

    try:
        from PIL import Image, ImageFilter

        temp_converted = None
        # Handle JXR
        if src.suffix.lower() == ".jxr":
            if progress_callback:
                progress_callback(20, "正在通过 Windows 原生 WIC 解码 HDR 图像...")
            temp_converted = WALLPAPERS_CACHE_DIR / f"temp_jxr_{int(time.time()*1000)}.png"
            if not convert_jxr_to_png(src, temp_converted):
                if temp_converted.exists():
                    temp_converted.unlink(missing_ok=True)
                return False, "JXR HDR 解码失败，请确认文件完整或使用标准 PNG/JPG 图片。", {}
            img_file_to_open = temp_converted
        else:
            img_file_to_open = src

        if progress_callback:
            progress_callback(35, "正在解析图像色彩与分辨率...")

        # Open and convert to RGBA
        with Image.open(img_file_to_open) as im:
            img = im.convert("RGBA")

        if temp_converted and temp_converted.exists():
            temp_converted.unlink(missing_ok=True)

        if progress_callback:
            progress_callback(50, "正在生成 2560×1440 超清壁纸底图缓存...")

        # Scale to max 3840x2160 (4K UHD) while preserving native quality for <= 4K
        max_w, max_h = 2560, 1440
        w, h = img.size
        scale = min(max_w / w, max_h / h, 1.0)
        if scale < 1.0:
            new_w = max(1, int(w * scale))
            new_h = max(1, int(h * scale))
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # Compute hash
        img_bytes = img.tobytes()
        source_hash = hashlib.sha256(img_bytes).hexdigest()[:12]

        # 1. Save base image for slider adjustments (compress_level=1 for 10x faster saving)
        base_cached_file = WALLPAPERS_CACHE_DIR / f"bg_{source_hash}_base.png"
        img.save(base_cached_file, format="PNG", compress_level=1)

        # 2. Pre-generate blurred image with hierarchical acceleration
        if progress_callback:
            progress_callback(75, f"正在计算 {blur_radius}px 毛玻璃模糊预渲染...")

        blurred_cached_file = WALLPAPERS_CACHE_DIR / f"bg_{source_hash}_blur{blur_radius}.png"
        if blur_radius > 0:
            cur_w, cur_h = img.size
            if blur_radius > 6:
                small_w = max(1, cur_w // 2)
                small_h = max(1, cur_h // 2)
                small = img.resize((small_w, small_h), Image.Resampling.BILINEAR)
                blurred = small.filter(ImageFilter.GaussianBlur(radius=blur_radius / 2.0))
                blurred_img = blurred.resize((cur_w, cur_h), Image.Resampling.BILINEAR)
            else:
                blurred_img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
            blurred_img.save(blurred_cached_file, format="PNG", compress_level=1)
        else:
            shutil.copy2(base_cached_file, blurred_cached_file)

        if progress_callback:
            progress_callback(100, "壁纸解析完成，点击「完成」应用生效")

        result_data = {
            "source_hash": source_hash,
            "source_path": str(src),
            "base_image_path": str(base_cached_file),
            "cached_image_path": str(blurred_cached_file),
            "blur_radius": blur_radius,
        }
        return True, "壁纸预处理与缓存生成完成", result_data

    except Exception as e:
        return False, f"处理壁纸图片时发生异常: {e}", {}


def generate_blur_from_cache(source_hash: str, blur_radius: int) -> Optional[Path]:
    """
    Generates or fetches cached blur file from the cached base image.
    Ultra-fast (<50ms) and 100% resilient if source file was deleted from desktop.
    """
    ensure_wallpaper_dirs()
    target_blur_file = WALLPAPERS_CACHE_DIR / f"bg_{source_hash}_blur{blur_radius}.png"
    if target_blur_file.exists():
        return target_blur_file

    base_file = WALLPAPERS_CACHE_DIR / f"bg_{source_hash}_base.png"
    if not base_file.exists():
        return None

    try:
        from PIL import Image, ImageFilter
        with Image.open(base_file) as im:
            img = im.convert("RGBA")

        if blur_radius > 0:
            cur_w, cur_h = img.size
            if blur_radius > 6:
                small_w = max(1, cur_w // 2)
                small_h = max(1, cur_h // 2)
                small = img.resize((small_w, small_h), Image.Resampling.BILINEAR)
                blurred = small.filter(ImageFilter.GaussianBlur(radius=blur_radius / 2.0))
                blurred_img = blurred.resize((cur_w, cur_h), Image.Resampling.BILINEAR)
            else:
                blurred_img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
            blurred_img.save(target_blur_file, format="PNG", compress_level=1)
        else:
            shutil.copy2(base_file, target_blur_file)

        return target_blur_file
    except Exception:
        return None


def cleanup_unused_wallpapers() -> int:
    """
    Cleans all wallpaper cache files not currently in use by global or subapp configs.
    Returns the number of deleted files.
    """
    ensure_wallpaper_dirs()
    active_hashes = set()

    # Always preserve the default system wallpaper
    if DEFAULT_WALLPAPER_CONFIG.get("source_hash"):
        active_hashes.add(DEFAULT_WALLPAPER_CONFIG["source_hash"])
    active_hashes.add("51a11db7f98b")
    active_hashes.add("1d529e28b4d9")

    # Collect hashes from global config
    cfg = load_wallpaper_config("launcher")
    if cfg.get("source_hash"):
        active_hashes.add(cfg["source_hash"])

    # Collect from subapps
    for sub in DEFAULT_WALLPAPER_CONFIG["subapp_overrides"].keys():
        sub_cfg = load_wallpaper_config(sub)
        if sub_cfg.get("source_hash"):
            active_hashes.add(sub_cfg["source_hash"])

    deleted_count = 0
    try:
        for f in WALLPAPERS_CACHE_DIR.iterdir():
            if f.is_file():
                # Check if file belongs to any active hash
                keep = False
                for h in active_hashes:
                    if h and h in f.name:
                        keep = True
                        break
                if not keep:
                    try:
                        f.unlink(missing_ok=True)
                        deleted_count += 1
                    except Exception:
                        pass
    except Exception:
        pass

    return deleted_count


def get_wallpaper_cache_size_bytes() -> int:
    """Returns size of %APPDATA%/ToolboxMaster/cache/wallpapers/ in bytes."""
    if not WALLPAPERS_CACHE_DIR.exists():
        return 0
    total = 0
    for root, _, files in os.walk(WALLPAPERS_CACHE_DIR):
        for f in files:
            fp = Path(root) / f
            try:
                total += fp.stat().st_size
            except Exception:
                pass
    return total


def load_source_wallpaper_image(image_path: Union[str, Path]) -> Optional[QImage]:
    """Decode an image file once into an ARGB32_Premultiplied QImage for fast resizing/caching."""
    p = Path(image_path)
    if not p.exists():
        return None
    reader = QImageReader(str(p))
    reader.setAutoTransform(True)
    img = reader.read()
    if img.isNull():
        return None
    if img.format() != QImage.Format.Format_ARGB32_Premultiplied:
        img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    return img


def compose_wallpaper_pixmap(
    source_image: Optional[QImage],
    width: int,
    height: int,
    is_dark: bool,
    tint_dark: float,
    tint_light: float,
    dpr: float = 1.0,
) -> Optional[QPixmap]:
    """
    Pre-render a Cover-scaled (aspect_fill) + theme-tinted QPixmap sized to (width, height, dpr).
    Intended to be cached by the host window so paintEvent performs only a single drawPixmap blit.
    """
    if source_image is None or source_image.isNull() or width <= 0 or height <= 0:
        return None
    dpr = max(1.0, float(dpr or 1.0))
    pw = max(1, int(round(width * dpr)))
    ph = max(1, int(round(height * dpr)))

    scaled = source_image.scaled(
        pw, ph,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    crop_x = max(0, (scaled.width() - pw) // 2)
    crop_y = max(0, (scaled.height() - ph) // 2)
    cropped = scaled.copy(crop_x, crop_y, pw, ph)

    result = QPixmap(pw, ph)
    result.fill(QColor(16, 17, 22) if is_dark else QColor(246, 248, 252))

    painter = QPainter(result)
    painter.drawImage(0, 0, cropped)

    raw_tint = tint_dark if is_dark else tint_light
    alpha = int(max(0.0, min(0.95, float(raw_tint))) * 255)
    if is_dark:
        tint_col = QColor(14, 16, 21, alpha)
    else:
        tint_col = QColor(246, 248, 252, alpha)
    if alpha > 0:
        painter.fillRect(0, 0, pw, ph, tint_col)
    painter.end()

    result.setDevicePixelRatio(dpr)
    return result


_BLURRED_WALLPAPER_CACHE: Dict[Tuple[str, float, int], QImage] = {}


def get_cached_blurred_wallpaper_qimage(
    image_path: Union[str, Path],
    blur_radius: int = 28,
) -> Optional[QImage]:
    """
    Decode and Gaussian-blur a wallpaper once (capped <= 1920px wide for speed),
    caching the QImage in memory so dialogs never blur per-frame.
    """
    p = Path(image_path)
    if not p.exists():
        return None
    try:
        mtime = float(p.stat().st_mtime)
    except Exception:
        mtime = 0.0
    radius = max(12, min(48, int(blur_radius)))
    cache_key = (str(p.resolve()), mtime, radius)
    cached = _BLURRED_WALLPAPER_CACHE.get(cache_key)
    if cached is not None and not cached.isNull():
        return cached

    qimg: Optional[QImage] = None
    try:
        from PIL import Image, ImageFilter
        with Image.open(p) as pil_im:
            im = pil_im.convert("RGBA")
            if im.width > 1920:
                new_h = max(1, int(round(im.height * (1920.0 / im.width))))
                im = im.resize((1920, new_h), Image.Resampling.BILINEAR)
            blurred = im.filter(ImageFilter.GaussianBlur(radius=radius))
            raw = blurred.tobytes("raw", "RGBA")
            tmp = QImage(raw, blurred.width, blurred.height, blurred.width * 4, QImage.Format.Format_RGBA8888)
            qimg = tmp.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied).copy()
    except Exception:
        qimg = load_source_wallpaper_image(p)

    if qimg is None or qimg.isNull():
        return None

    if len(_BLURRED_WALLPAPER_CACHE) >= 3:
        _BLURRED_WALLPAPER_CACHE.clear()
    _BLURRED_WALLPAPER_CACHE[cache_key] = qimg
    return qimg


def compose_frosted_dialog_pixmap(
    blurred_image: Optional[QImage],
    host_width: int,
    host_height: int,
    crop_x: int,
    crop_y: int,
    dialog_w: int,
    dialog_h: int,
    is_dark: bool,
    tint_dark: float,
    tint_light: float,
    corner_radius: float = 12.0,
    dpr: float = 1.0,
) -> Optional[QPixmap]:
    """
    Render a 12px rounded frosted-glass surface aligned to `(crop_x, crop_y)` within
    the host window (`host_width x host_height`), overlaid with a dark/light glass
    mask and 1px highlight stroke. Falls back to translucent Fluent frosted glass
    when no wallpaper is active.
    """
    if dialog_w <= 0 or dialog_h <= 0:
        return None
    dpr = max(1.0, float(dpr or 1.0))
    pw = max(1, int(round(dialog_w * dpr)))
    ph = max(1, int(round(dialog_h * dpr)))

    result = QPixmap(pw, ph)
    result.fill(Qt.GlobalColor.transparent)

    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    clip_path = QPainterPath()
    clip_path.addRoundedRect(QRectF(0.0, 0.0, float(pw), float(ph)), corner_radius * dpr, corner_radius * dpr)
    painter.setClipPath(clip_path)

    if blurred_image is not None and not blurred_image.isNull():
        painter.fillRect(0, 0, pw, ph, QColor(14, 16, 20) if is_dark else QColor(246, 248, 252))
        ref_w = max(dialog_w, host_width) * dpr
        ref_h = max(dialog_h, host_height) * dpr
        img_w = float(blurred_image.width())
        img_h = float(blurred_image.height())
        if img_w > 0 and img_h > 0:
            scale = max(ref_w / img_w, ref_h / img_h)
            draw_w = img_w * scale
            draw_h = img_h * scale
            origin_x = (ref_w - draw_w) * 0.5 - (crop_x * dpr)
            origin_y = (ref_h - draw_h) * 0.5 - (crop_y * dpr)
            painter.drawImage(QRectF(origin_x, origin_y, draw_w, draw_h), blurred_image)

        if is_dark:
            veil_alpha = int(max(168, min(230, 152 + float(tint_dark) * 84)))
            veil_color = QColor(20, 24, 28, veil_alpha)
        else:
            veil_alpha = int(max(188, min(238, 174 + float(tint_light) * 80)))
            veil_color = QColor(246, 248, 252, veil_alpha)
        painter.fillRect(0, 0, pw, ph, veil_color)
    else:
        fallback = QColor(28, 31, 37, 234) if is_dark else QColor(248, 250, 252, 242)
        painter.fillRect(0, 0, pw, ph, fallback)

    # 1px crisp inner highlight border
    painter.setClipping(False)
    border_col = QColor(255, 255, 255, 31) if is_dark else QColor(0, 0, 0, 22)
    pen = QPen(border_col, max(1.0, dpr))
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    half = 0.5 * dpr
    painter.drawRoundedRect(
        QRectF(half, half, pw - dpr, ph - dpr),
        max(1.0, corner_radius * dpr - half),
        max(1.0, corner_radius * dpr - half),
    )
    painter.end()

    result.setDevicePixelRatio(dpr)
    return result


# =========================================================================
# AspectFill Wallpaper Painter Engine
# =========================================================================

def render_wallpaper_background(
    painter: QPainter,
    rect: QRect,
    pixmap: Optional[QPixmap],
    is_dark: bool,
    tint_dark: float,
    tint_light: float,
    border_radius: int = 0
):
    """
    High-performance AspectFill wallpaper renderer with theme protection tint overlay.
    - Layer 1: Scaled & centered cropped pixmap filling the rect.
    - Layer 2: Theme protective tint overlay:
        Dark:  rgba(18, 18, 22, tint_dark)
        Light: rgba(242, 244, 248, tint_light)
    """
    if not pixmap or pixmap.isNull():
        # Fallback to pure solid background
        bg_col = QColor("#292929" if is_dark else "#F5F5F5")
        if border_radius > 0:
            path = QPainterPath()
            path.addRoundedRect(QRectF(rect), border_radius, border_radius)
            painter.fillPath(path, bg_col)
        else:
            painter.fillRect(rect, bg_col)
        return

    W = rect.width()
    H = rect.height()
    if W <= 0 or H <= 0:
        return

    img_w = pixmap.width()
    img_h = pixmap.height()
    if img_w <= 0 or img_h <= 0:
        return

    # Calculate AspectFill geometry
    img_ratio = img_w / float(img_h)
    target_ratio = W / float(H)

    if target_ratio > img_ratio:
        draw_w = W
        draw_h = int(W / img_ratio)
        offset_x = 0
        offset_y = (H - draw_h) // 2
    else:
        draw_h = H
        draw_w = int(H * img_ratio)
        offset_x = (W - draw_w) // 2
        offset_y = 0

    target_rect = QRect(rect.x() + offset_x, rect.y() + offset_y, draw_w, draw_h)

    # Theme Tint Color
    if is_dark:
        alpha = int(max(0.1, min(1.0, tint_dark)) * 255)
        tint_col = QColor(16, 17, 22, alpha)
    else:
        alpha = int(max(0.1, min(1.0, tint_light)) * 255)
        tint_col = QColor(246, 248, 252, alpha)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    if border_radius > 0:
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(rect), border_radius, border_radius)
        painter.setClipPath(clip_path)
    else:
        painter.setClipRect(rect)

    # Layer 1: Wallpaper
    painter.drawPixmap(target_rect, pixmap)

    # Layer 2: Theme Tint Protection Mask
    painter.fillRect(rect, tint_col)

    painter.restore()


# =========================================================================
# QSS Style Generator for Acrylic Translucency Protection
# =========================================================================

def get_acrylic_qss_styles(is_dark: bool, card_opacity: float, has_wallpaper: bool) -> Dict[str, str]:
    """
    Generates QSS snippets for cards, titlebar, and footerbar.
    When wallpaper is enabled, uses exact rgba specifications from dm.md:
      Dark:
        Cards & bars: rgba(32, 34, 40, card_opacity)
        Border:       1px solid rgba(255, 255, 255, 0.08)
      Light:
        Cards & bars: rgba(255, 255, 255, card_opacity)
        Border:       1px solid rgba(0, 0, 0, 0.06)
    When wallpaper is disabled, falls back to solid design system defaults.
    """
    # Readability floor: below ~0.62 the wallpaper shines through the text and
    # the card reads as "fully transparent" on bright wallpapers.
    card_op = max(0.50, min(1.0, card_opacity))

    if not has_wallpaper:
        # Default solid styling
        if is_dark:
            return {
                "card": "background-color: #2A2B2C; border: 1px solid #3A3A3A; border-radius: 14px;",
                "card_hover": "border: 1px solid #3E9E69;",
                "titlebar": "background-color: #2A2B2C; border-bottom: 1px solid #3A3A3A;",
                "footerbar": "background-color: #2A2B2C; border-top: 1px solid #3A3A3A;",
            }
        else:
            return {
                "card": "background-color: #FFFFFF; border: 1px solid #E5E5E5; border-radius: 14px;",
                "card_hover": "border: 1px solid #2F8F5B;",
                "titlebar": "background-color: #FFFFFF; border-bottom: 1px solid #E5E5E5;",
                "footerbar": "background-color: #FFFFFF; border-top: 1px solid #E5E5E5;",
            }

    # Translucent acrylic protection styles
    if is_dark:
        bg_rgba = f"rgba(32, 34, 40, {card_op:.2f})"
        border_rgba = "rgba(255, 255, 255, 0.08)"
        return {
            "card": f"background-color: {bg_rgba}; border: 1px solid {border_rgba}; border-radius: 14px;",
            "card_hover": "border: 1px solid #3E9E69;",
            "titlebar": f"background-color: {bg_rgba}; border-bottom: 1px solid {border_rgba};",
            "footerbar": f"background-color: {bg_rgba}; border-top: 1px solid {border_rgba};",
        }
    else:
        bg_rgba = f"rgba(255, 255, 255, {card_op:.2f})"
        border_rgba = "rgba(0, 0, 0, 0.06)"
        return {
            "card": f"background-color: {bg_rgba}; border: 1px solid {border_rgba}; border-radius: 14px;",
            "card_hover": "border: 1px solid #2F8F5B;",
            "titlebar": f"background-color: {bg_rgba}; border-bottom: 1px solid {border_rgba};",
            "footerbar": f"background-color: {bg_rgba}; border-top: 1px solid {border_rgba};",
        }


# =========================================================================
# Cross-Window / Cross-Process Event Bus & File Watcher
# =========================================================================

class WallpaperNotifier(QObject):
    """Event bus for in-process window sync."""
    wallpaper_changed = Signal(str)  # emitted with subapp_id


GLOBAL_WALLPAPER_NOTIFIER = WallpaperNotifier()


# =========================================================================
# Custom Wallpaper Configuration & Settings Dialog (DMWallpaperDialog)
# =========================================================================

class WallpaperImportWorker(QThread):
    progress = Signal(int, str)
    finished = Signal(bool, str, dict)

    def __init__(self, file_path: str, blur_radius: int):
        super().__init__()
        self.file_path = file_path
        self.blur_radius = blur_radius

    def run(self):
        def cb(pct, msg):
            self.progress.emit(pct, msg)

        ok, msg, res = process_and_cache_wallpaper(
            self.file_path,
            blur_radius=self.blur_radius,
            progress_callback=cb
        )
        self.finished.emit(ok, msg, res)


class DMWallpaperDialog(QDialog):
    """
    DM Wallpaper Settings Dialog:
    - Asynchronous file importer with live progress feedback
    - Instant slider & spinbox adjustment with keyboard numerical input
    - Multi-stage progress bar
    - Click "完成" (Done) to apply changes, zero lag while tweaking
    - Scope options (unified, main_only, per_app)
    - One-click restore defaults
    """
    def __init__(self, parent=None, subapp_id: str = "launcher"):
        super().__init__(parent)
        self.subapp_id = normalize_subapp_id(subapp_id)
        self.is_dark = (get_global_theme() == "dark")
        self.config = load_wallpaper_config(self.subapp_id)
        self.draft_config = json.loads(json.dumps(self.config))
        self._import_worker: Optional[WallpaperImportWorker] = None

        self.setWindowTitle("自定义壁纸与毛玻璃设置")
        self.setFixedSize(540, 720)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._init_ui()
        self._load_config_to_ui()
        self._apply_dialog_theme()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 50:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and hasattr(self, "_drag_pos"):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def _init_ui(self):
        # Container
        self.container = QFrame(self)
        self.container.setObjectName("DialogContainer")
        self.container.setGeometry(0, 0, 540, 720)

        main_layout = QVBoxLayout(self.container)
        main_layout.setContentsMargins(24, 18, 24, 20)
        main_layout.setSpacing(12)

        # 1. Custom Title Bar
        title_bar = QHBoxLayout()
        title_bar.setSpacing(8)

        from common.fluent_icons import fluent_icon, fluent_pixmap
        lbl_icon = QLabel()
        lbl_icon.setPixmap(fluent_pixmap("wallpaper", "#60CDFF" if self.is_dark else "#0067C0", size=20))
        lbl_icon.setStyleSheet("font-size: 18px;")
        title_bar.addWidget(lbl_icon)

        self.lbl_title = QLabel("自定义壁纸与毛玻璃保护设置")
        self.lbl_title.setStyleSheet("font-size: 16px; font-weight: bold;")
        title_bar.addWidget(self.lbl_title)
        title_bar.addStretch()

        btn_close = QPushButton(self.container)
        btn_close.setIcon(fluent_icon("close", "#B3B3B3" if self.is_dark else "#555555", size=14))
        btn_close.setFixedSize(30, 30)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.setStyleSheet("""
            QPushButton { border: none; background: transparent; border-radius: 6px; }
            QPushButton:hover { background-color: #C42B1C; }
        """)
        btn_close.clicked.connect(self.reject)
        title_bar.addWidget(btn_close)
        main_layout.addLayout(title_bar)

        # 2. Thumbnail Preview Card (scoped objectName so child QLabels NEVER inherit borders!)
        self.preview_card = QFrame(self.container)
        self.preview_card.setObjectName("WallpaperPreviewCard")
        self.preview_card.setFixedHeight(124)
        preview_layout = QVBoxLayout(self.preview_card)
        preview_layout.setContentsMargins(14, 12, 14, 12)
        preview_layout.setSpacing(4)

        self.lbl_preview_info = QLabel("当前未启用自定义壁纸", self.preview_card)
        self.lbl_preview_info.setStyleSheet("font-size: 13px; font-weight: 700; background: transparent; border: none;")
        preview_layout.addWidget(self.lbl_preview_info)

        self.lbl_preview_path = QLabel("使用系统默认主题背景", self.preview_card)
        self.lbl_preview_path.setStyleSheet(f"font-size: 12px; color: {'#B8B8B8' if self.is_dark else '#555555'}; background: transparent; border: none;")
        self.lbl_preview_path.setWordWrap(True)
        preview_layout.addWidget(self.lbl_preview_path)
        preview_layout.addStretch()

        # Import & Clear Buttons
        btn_box = QHBoxLayout()
        btn_box.setSpacing(10)

        from common.fluent_icons import fluent_button_qss
        self.btn_select = QPushButton("选择本地壁纸...", self.preview_card)
        self.btn_select.setIcon(fluent_icon("folder", "#FFFFFF", size=14))
        self.btn_select.setFixedHeight(32)
        self.btn_select.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select.setStyleSheet(fluent_button_qss("primary", self.is_dark))
        self.btn_select.clicked.connect(self._select_wallpaper_file)
        btn_box.addWidget(self.btn_select)

        self.btn_clear = QPushButton("清除壁纸", self.preview_card)
        self.btn_clear.setIcon(fluent_icon("trash", "#F87171", size=14))
        self.btn_clear.setFixedHeight(32)
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.setStyleSheet(fluent_button_qss("danger", self.is_dark))
        self.btn_clear.clicked.connect(self._clear_wallpaper)
        btn_box.addWidget(self.btn_clear)
        btn_box.addStretch()

        preview_layout.addLayout(btn_box)
        main_layout.addWidget(self.preview_card)

        # 2.5 Progress Feedback Card (New!)
        self.progress_card = QFrame()
        self.progress_card.setObjectName("ProgressCard")
        self.progress_card.setFixedHeight(50)
        progress_layout = QVBoxLayout(self.progress_card)
        progress_layout.setContentsMargins(12, 6, 12, 6)
        progress_layout.setSpacing(4)

        self.lbl_progress_status = QLabel("就绪")
        self.lbl_progress_status.setStyleSheet("font-size: 11px; font-weight: 600; color: #69DB9B;")
        progress_layout.addWidget(self.lbl_progress_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(6)
        progress_layout.addWidget(self.progress_bar)

        self.progress_card.setVisible(False)
        main_layout.addWidget(self.progress_card)

        # 3. Parameters Adjustment Sliders & SpinBoxes
        sliders_box = QVBoxLayout()
        sliders_box.setSpacing(10)

        # Blur row (0-40)
        self.slider_blur, self.spin_blur = self._create_slider_row(
            sliders_box, "毛玻璃模糊度 (0 ~ 40 px):", 0, 40, " px"
        )
        # Dark tint row (20% - 95%)
        self.slider_tint_dark, self.spin_tint_dark = self._create_slider_row(
            sliders_box, "深色遮罩浓度 (20% ~ 95%):", 20, 95, " %"
        )
        # Light tint row (20% - 95%)
        self.slider_tint_light, self.spin_tint_light = self._create_slider_row(
            sliders_box, "浅色遮罩浓度 (20% ~ 95%):", 20, 95, " %"
        )
        # Card opacity row (50% - 100%)
        self.slider_card, self.spin_card = self._create_slider_row(
            sliders_box, "卡片不透明度 (50% ~ 100%):", 50, 100, " %"
        )
        main_layout.addLayout(sliders_box)

        # 4. Scope Radios
        scope_group_box = QFrame()
        scope_group_box.setObjectName("ScopeBox")
        scope_layout = QVBoxLayout(scope_group_box)
        scope_layout.setContentsMargins(12, 8, 12, 8)
        scope_layout.setSpacing(5)

        lbl_scope = QLabel("壁纸生效范围：")
        lbl_scope.setStyleSheet("font-size: 13px; font-weight: 700;")
        scope_layout.addWidget(lbl_scope)

        self.btn_group_scope = QButtonGroup(self)
        self.radio_unified = QRadioButton("全局统一壁纸（主程序与 6 个子软件同步生效）")
        self.radio_main_only = QRadioButton("仅主程序生效")
        self.radio_per_app = QRadioButton("允许各子软件单独设置壁纸")

        self.btn_group_scope.addButton(self.radio_unified, 1)
        self.btn_group_scope.addButton(self.radio_main_only, 2)
        self.btn_group_scope.addButton(self.radio_per_app, 3)

        scope_layout.addWidget(self.radio_unified)
        scope_layout.addWidget(self.radio_main_only)
        scope_layout.addWidget(self.radio_per_app)

        main_layout.addWidget(scope_group_box)
        main_layout.addStretch()

        # 5. Bottom Buttons (WinUI 3)
        bottom_bar = QHBoxLayout()
        self.btn_restore = QPushButton("一键恢复默认", self.container)
        self.btn_restore.setIcon(fluent_icon("rotate_ccw", "#B8B8B8" if self.is_dark else "#555555", size=14))
        self.btn_restore.setFixedHeight(34)
        self.btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_restore.setStyleSheet(fluent_button_qss("secondary", self.is_dark))
        self.btn_restore.clicked.connect(self._restore_defaults)
        bottom_bar.addWidget(self.btn_restore)
        bottom_bar.addStretch()

        self.btn_ok = QPushButton("完成", self.container)
        self.btn_ok.setFixedSize(96, 34)
        self.btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ok.setStyleSheet(fluent_button_qss("primary", self.is_dark))
        self.btn_ok.clicked.connect(self._apply_and_close)
        bottom_bar.addWidget(self.btn_ok)
        main_layout.addLayout(bottom_bar)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            from common.fluent_icons import animate_dialog_entrance
            animate_dialog_entrance(self, duration_ms=155)
        except Exception:
            pass

    def _create_slider_row(self, parent_layout, label_text: str, min_v: int, max_v: int, suffix: str):
        row = QVBoxLayout()
        row.setSpacing(4)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)

        lbl = QLabel(label_text, self.container)
        lbl.setStyleSheet("font-size: 12px; font-weight: 600; background: transparent; border: none;")
        top.addWidget(lbl)
        top.addStretch()

        spin = QSpinBox(self.container)
        spin.setRange(min_v, max_v)
        spin.setSuffix(suffix)
        spin.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        spin.setCursor(Qt.CursorShape.IBeamCursor)
        top.addWidget(spin)
        row.addLayout(top)

        slider = QSlider(Qt.Orientation.Horizontal, self.container)
        slider.setRange(min_v, max_v)
        slider.setCursor(Qt.CursorShape.PointingHandCursor)

        # Bi-directional sync without feedback loop (instant zero-lag response)
        def on_slider_val(v):
            if spin.value() != v:
                spin.blockSignals(True)
                spin.setValue(v)
                spin.blockSignals(False)

        def on_spin_val(v):
            if slider.value() != v:
                slider.blockSignals(True)
                slider.setValue(v)
                slider.blockSignals(False)

        slider.valueChanged.connect(on_slider_val)
        spin.valueChanged.connect(on_spin_val)

        row.addWidget(slider)
        parent_layout.addLayout(row)
        return slider, spin

    def _load_config_to_ui(self):
        cfg = self.draft_config
        enabled = cfg.get("enabled", False)
        cached_path = resolve_cached_image_path(cfg.get("cached_image_path", ""))

        if enabled and cached_path and cached_path.exists():
            self.lbl_preview_info.setText("已启用自定义壁纸")
            src_name = Path(cfg.get("source_path", "本地壁纸")).name or "已缓存壁纸"
            self.lbl_preview_path.setText(f"来源: {src_name} ({cached_path.name})")
            self.btn_clear.setEnabled(True)
        else:
            self.lbl_preview_info.setText("当前未启用壁纸")
            self.lbl_preview_path.setText("点击下方按钮导入 PNG / JPG / WEBP / BMP / JXR 壁纸")
            self.btn_clear.setEnabled(False)

        # Set sliders & spinboxes
        blur = int(cfg.get("blur_radius", 18))
        self.slider_blur.setValue(blur)
        self.spin_blur.setValue(blur)

        td = int(cfg.get("tint_opacity_dark", 0.76) * 100)
        self.slider_tint_dark.setValue(td)
        self.spin_tint_dark.setValue(td)

        tl = int(cfg.get("tint_opacity_light", 0.80) * 100)
        self.slider_tint_light.setValue(tl)
        self.spin_tint_light.setValue(tl)

        co = int(cfg.get("card_opacity", 0.86) * 100)
        self.slider_card.setValue(co)
        self.spin_card.setValue(co)

        # Set scope
        scope = cfg.get("sync_mode", "unified")
        if scope == "unified":
            self.radio_unified.setChecked(True)
        elif scope == "main_only":
            self.radio_main_only.setChecked(True)
        elif scope == "per_app":
            self.radio_per_app.setChecked(True)

    def _apply_dialog_theme(self):
        from common.fluent_icons import fluent_controls_qss, fluent_palette
        pal = fluent_palette(self.is_dark)
        bg = pal["bg0"]
        border = "#3A3A3A" if self.is_dark else "#E3E3E3"
        card_bg = "#2B2B2B" if self.is_dark else "#FFFFFF"
        text_c = pal["text"]
        spin_c = pal["accent"]

        self.container.setStyleSheet(
            fluent_controls_qss(self.is_dark) + f"""
            QFrame#DialogContainer {{
                background-color: {bg};
                border: 1px solid {pal['border_strong']};
                border-radius: 10px;
            }}
            QLabel {{
                color: {text_c};
                background: transparent;
                border: none;
            }}
            QFrame#WallpaperPreviewCard, QFrame#ScopeBox, QFrame#ProgressCard {{
                background-color: {card_bg};
                border: 1px solid {border};
                border-radius: 8px;
            }}
            QProgressBar {{
                background-color: {"#383838" if self.is_dark else "#E3E3E3"};
                border: none;
                border-radius: 3px;
                height: 6px;
            }}
            QProgressBar::chunk {{
                background-color: {spin_c};
                border-radius: 3px;
            }}
            QSpinBox {{
                background-color: {pal['bg2']};
                color: {spin_c};
                font-size: 12px;
                font-weight: 700;
                border: 1px solid {pal['border_strong']};
                border-radius: 5px;
                padding: 2px 18px 2px 8px;
                min-width: 78px;
                max-width: 88px;
            }}
            QSpinBox::up-button, QSpinBox::down-button {{
                width: 16px;
                background: transparent;
                border-left: 1px solid {border};
            }}
            QSpinBox:hover, QSpinBox:focus {{
                border-color: {spin_c};
            }}
        """
        )

    def _select_wallpaper_file(self):
        filter_str = "壁纸图像 (*.png *.jpg *.jpeg *.webp *.bmp *.jxr);;所有文件 (*.*)"
        file_path, _ = QFileDialog.getOpenFileName(self, "选择壁纸图片", "", filter_str)
        if not file_path:
            return

        blur_val = self.slider_blur.value()

        # Show progress card & state
        self.progress_card.setVisible(True)
        self.progress_bar.setValue(10)
        self.lbl_progress_status.setText("正在分析图片源文件...")
        self.btn_select.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.btn_ok.setEnabled(False)

        self._import_worker = WallpaperImportWorker(file_path, blur_radius=blur_val)
        self._import_worker.progress.connect(self._on_import_progress)
        self._import_worker.finished.connect(self._on_import_finished)
        self._import_worker.start()

    def _on_import_progress(self, pct: int, msg: str):
        self.progress_bar.setValue(pct)
        self.lbl_progress_status.setText(msg)

    def _on_import_finished(self, ok: bool, msg: str, res: dict):
        self.btn_select.setEnabled(True)
        self.btn_ok.setEnabled(True)

        if not ok:
            self.progress_bar.setValue(0)
            self.lbl_progress_status.setText(f"导入失败: {msg}")
            QMessageBox.warning(self, "导入壁纸失败", msg)
            return

        self.draft_config["enabled"] = True
        self.draft_config["source_hash"] = res["source_hash"]
        self.draft_config["source_path"] = res["source_path"]
        self.draft_config["cached_image_path"] = res["cached_image_path"]
        self.draft_config["blur_radius"] = self.slider_blur.value()

        self.lbl_preview_info.setText("已选择新壁纸（待应用）")
        src_name = Path(res.get("source_path", "本地壁纸")).name or "本地壁纸"
        cached_name = Path(res.get("cached_image_path", "")).name
        self.lbl_preview_path.setText(f"来源: {src_name} ({cached_name})")
        self.btn_clear.setEnabled(True)

        self.progress_bar.setValue(100)
        self.lbl_progress_status.setText("壁纸解析完成，可调整参数后点击右下角「完成」应用生效")

    def _clear_wallpaper(self):
        self.draft_config["enabled"] = False
        self.lbl_preview_info.setText("已标记清除壁纸（点击右下角「完成」应用生效）")
        self.lbl_preview_path.setText("保存后将恢复为纯色主题背景")
        self.btn_clear.setEnabled(False)
        self.progress_card.setVisible(True)
        self.progress_bar.setValue(100)
        self.lbl_progress_status.setText("已关闭壁纸，请点击「完成」应用生效")

    def _restore_defaults(self):
        self.draft_config = json.loads(json.dumps(DEFAULT_WALLPAPER_CONFIG))
        self._load_config_to_ui()
        self.progress_card.setVisible(True)
        self.progress_bar.setValue(100)
        self.lbl_progress_status.setText("已恢复为默认预设，请点击「完成」应用生效")

    def _apply_and_close(self):
        self.btn_ok.setEnabled(False)
        self.btn_select.setEnabled(False)
        self.btn_clear.setEnabled(False)

        blur_val = self.slider_blur.value()
        tint_dark_val = round(self.slider_tint_dark.value() / 100.0, 2)
        tint_light_val = round(self.slider_tint_light.value() / 100.0, 2)
        card_op_val = round(self.slider_card.value() / 100.0, 2)

        self.draft_config["blur_radius"] = blur_val
        self.draft_config["tint_opacity_dark"] = tint_dark_val
        self.draft_config["tint_opacity_light"] = tint_light_val
        self.draft_config["card_opacity"] = card_op_val

        if self.radio_unified.isChecked():
            self.draft_config["sync_mode"] = "unified"
        elif self.radio_main_only.isChecked():
            self.draft_config["sync_mode"] = "main_only"
        elif self.radio_per_app.isChecked():
            self.draft_config["sync_mode"] = "per_app"

        # If enabled and has source_hash, ensure blurred file exists
        if self.draft_config.get("enabled") and self.draft_config.get("source_hash"):
            source_hash = self.draft_config["source_hash"]
            target_blur_file = WALLPAPERS_CACHE_DIR / f"bg_{source_hash}_blur{blur_val}.png"
            if not target_blur_file.exists():
                self.progress_card.setVisible(True)
                self.progress_bar.setValue(40)
                self.lbl_progress_status.setText(f"正在生成 {blur_val}px 毛玻璃预渲染...")
                QApplication.processEvents()

                new_path = generate_blur_from_cache(source_hash, blur_val)
                if new_path:
                    self.draft_config["cached_image_path"] = str(new_path)
            else:
                self.draft_config["cached_image_path"] = str(target_blur_file)

        self.progress_card.setVisible(True)
        self.progress_bar.setValue(85)
        self.lbl_progress_status.setText("正在保存配置并同步到所有窗口...")
        QApplication.processEvents()

        # Save configuration
        self.config = json.loads(json.dumps(self.draft_config))
        save_wallpaper_config(self.config, self.subapp_id)

        # Notify all windows
        GLOBAL_WALLPAPER_NOTIFIER.wallpaper_changed.emit(self.subapp_id)

        self.progress_bar.setValue(100)
        self.lbl_progress_status.setText("应用成功")
        QApplication.processEvents()

        QTimer.singleShot(200, self.accept)


def main():
    import sys
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    subapp_id = sys.argv[1] if len(sys.argv) > 1 else None
    dlg = DMWallpaperDialog(subapp_id=subapp_id)
    dlg.exec()


if __name__ == "__main__":
    main()

