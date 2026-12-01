# -*- coding: utf-8 -*-
"""
DLSS Swapper Style Game Cover Art Resolver, Async Downloader & Local Cache.
===========================================================================
Inspired by beeradmoore/dlss-swapper's 2:3 vertical poster art architecture:
1. Custom user cover art override (persisted & center-cropped to 2:3 400x600)
2. Local disk cache (%APPDATA%/ToolboxMaster/config/game_covers/)
3. Local Steam appcache/librarycache/{appid}_library_600x900.jpg (and new subfolder layout)
4. Local game folder artwork (cover/poster/capsule images)
5. Async non-blocking Steam CDN 2:3 poster fetch for Steam & known AAA titles
6. Stylized 2:3 vertical fallback poster with real Windows .exe icon & deterministic gradient
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Optional, Set, Tuple, Any

from PySide6.QtCore import QFileInfo, QObject, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QRadialGradient
)
from PySide6.QtWidgets import QFileIconProvider

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None

try:
    from PIL import Image
    _HAS_PIL = True
except Exception:
    _HAS_PIL = False


# Curated mapping from lowercase game name / exe stem keywords to Steam AppIDs
# so non-Steam / manually added / domestic installs still get crisp 2:3 covers.
KNOWN_STEAM_APPIDS: Dict[str, str] = {
    "cyberpunk 2077": "1091500",
    "cyberpunk2077": "1091500",
    "赛博朋克 2077": "1091500",
    "黑神话：悟空": "2358720",
    "black myth: wukong": "2358720",
    "black myth wukong": "2358720",
    "b1": "2358720",
    "b1-win64-shipping": "2358720",
    "燕云十六声": "3564740",
    "where winds meet": "3564740",
    "yysls": "3564740",
    "wwm": "3564740",
    "永劫无间": "1203220",
    "naraka: bladepoint": "1203220",
    "naraka": "1203220",
    "巫师 3": "292030",
    "the witcher 3": "292030",
    "witcher3": "292030",
    "荒野大镖客": "1174180",
    "red dead redemption 2": "1174180",
    "rdr2": "1174180",
    "鸣潮": "3513350",
    "wuthering waves": "3513350",
    "wutheringwaves": "3513350",
    "3dmark": "223850",
    "monster hunter wilds": "2246340",
    "怪物猎人：荒野": "2246340",
    "monsterhunterwilds": "2246340",
    "elden ring": "1245620",
    "艾尔登法环": "1245620",
    "eldenring": "1245620",
    "baldur's gate 3": "1086940",
    "博德之门 3": "1086940",
    "bg3": "1086940",
    "ghost of tsushima": "2215430",
    "对马岛之魂": "2215430",
    "hogwarts legacy": "990080",
    "霍格沃茨之遗": "990080",
    "starfield": "1716740",
    "星空": "1716740",
    "forza horizon 5": "1551360",
    "极限竞速：地平线 5": "1551360",
    "grand theft auto v": "271590",
    "gta5": "271590",
    "god of war ragnarok": "2322010",
    "god of war": "1593500",
    "horizon forbidden west": "2420110",
    "spider-man remastered": "1817070",
    "marvel's spider-man 2": "2651280",
    "resident evil 4": "2050650",
    "re4": "2050650",
    "final fantasy xvi": "2515020",
    "ffxvi": "2515020",
    "final fantasy vii rebirth": "2909400",
    "silent hill 2": "2124490",
    "stalker 2": "1643320",
    "s.t.a.l.k.e.r. 2": "1643320",
    "kingdom come: deliverance ii": "1771300",
    "indianajones": "2677660",
    "indiana jones": "2677660",
    "doom: the dark ages": "3017860",
    "clair obscur": "1903340",
    "expedition 33": "1903340",
    "delta force": "2507950",
    "三角洲行动": "2507950",
    "marvel rivals": "2767030",
    "漫威争锋": "2767030",
    "helldivers 2": "553850",
    "palworld": "1623730",
    "幻兽帕鲁": "1623730",
    "control": "870780",
    "metro exodus": "412020",
    "death stranding": "1850570",
    "diablo iv": "2344520",
    "warframe": "230410",
    "destiny 2": "1085660",
    "counter-strike 2": "730",
    "cs2": "730",
    "dota 2": "570",
    "pubg": "578080",
    "apex legends": "1172470",
    "once human": "2139460",
    "七日世界": "2139460",
}

# Rich dark cinematic gradient pairs for stylized fallback 2:3 posters
_FALLBACK_PALETTES = [
    ("#1B3A4B", "#0B192C", "#38BDF8"),  # Deep Ocean
    ("#1E3A2F", "#0D1B15", "#34D399"),  # Emerald Forest
    ("#2E1F47", "#140E24", "#A78BFA"),  # Violet Nebula
    ("#3F2323", "#1A0D0D", "#F87171"),  # Crimson Forge
    ("#3B2F1E", "#19130A", "#FBBF24"),  # Amber Gold
    ("#1E293B", "#0F172A", "#60A5FA"),  # Slate Cobalt
    ("#1A3636", "#0A1A1A", "#2DD4BF"),  # Teal Abyss
    ("#3A1F34", "#170C15", "#F472B6"),  # Magenta Dusk
]


def get_cover_cache_dir() -> Path:
    """Resolve unified cover art cache directory under AppData/ToolboxMaster/config/game_covers."""
    try:
        from common.config_manager import CONFIG_ROOT
        d = CONFIG_ROOT / "game_covers"
    except Exception:
        appdata = os.environ.get("APPDATA", str(Path.home()))
        d = Path(appdata) / "ToolboxMaster" / "config" / "game_covers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stable_game_key(exe_path: str, name: str = "", platform_id: Optional[str] = None) -> str:
    if platform_id and str(platform_id).isdigit():
        return f"steam_{platform_id}"
    raw = (exe_path or name or "unknown").lower().encode("utf-8", errors="ignore")
    return "g_" + hashlib.sha1(raw).hexdigest()[:16]


def _get_steam_install_path() -> Optional[str]:
    if winreg is None:
        return None
    keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
    ]
    for root, subkey in keys:
        try:
            with winreg.OpenKey(root, subkey) as k:
                val, _ = winreg.QueryValueEx(k, "SteamPath")
                if val and os.path.isdir(val):
                    return val
        except Exception:
            continue
    return None


_STEAM_DIR_APPID_INDEX: Optional[Dict[str, str]] = None


def _get_steam_dir_appid_index() -> Dict[str, str]:
    """Build a fast one-time mapping {norm_install_dir: appid} from local Steam appmanifest_*.acf files."""
    global _STEAM_DIR_APPID_INDEX
    if _STEAM_DIR_APPID_INDEX is not None:
        return _STEAM_DIR_APPID_INDEX
    idx: Dict[str, str] = {}
    steam_path = _get_steam_install_path()
    if not steam_path:
        _STEAM_DIR_APPID_INDEX = idx
        return idx

    lib_dirs = [steam_path]
    vdf = os.path.join(steam_path, "steamapps", "libraryfolders.vdf")
    if os.path.isfile(vdf):
        try:
            content = Path(vdf).read_text(encoding="utf-8", errors="ignore")
            for m in re.findall(r'"path"\s+"([^"]+)"', content):
                clean = m.replace(r"\\", "\\")
                if os.path.isdir(clean) and clean not in lib_dirs:
                    lib_dirs.append(clean)
        except Exception:
            pass

    for lib in lib_dirs:
        sa = os.path.join(lib, "steamapps")
        if not os.path.isdir(sa):
            continue
        try:
            for fn in os.listdir(sa):
                if fn.startswith("appmanifest_") and fn.endswith(".acf"):
                    p = os.path.join(sa, fn)
                    try:
                        txt = Path(p).read_text(encoding="utf-8", errors="ignore")
                        aid_m = re.search(r'"appid"\s+"(\d+)"', txt)
                        dir_m = re.search(r'"installdir"\s+"([^"]+)"', txt)
                        if aid_m and dir_m:
                            full = os.path.normpath(os.path.join(sa, "common", dir_m.group(1))).lower()
                            idx[full] = aid_m.group(1)
                    except Exception:
                        continue
        except Exception:
            continue

    _STEAM_DIR_APPID_INDEX = idx
    return idx


def resolve_steam_appid(game: Any) -> Optional[str]:
    """Infer Steam AppID from GameInfo.platform_id, local Steam manifests, steam_appid.txt, or known titles."""
    pid = getattr(game, "platform_id", None)
    if pid and str(pid).strip().isdigit():
        return str(pid).strip()

    # Check local Steam appmanifest index by install_dir / target_dir
    steam_idx = _get_steam_dir_appid_index()
    if steam_idx:
        for d in (getattr(game, "install_dir", ""), getattr(game, "target_dir", "")):
            if d:
                norm = os.path.normpath(d).lower()
                if norm in steam_idx:
                    return steam_idx[norm]
                # Check parent folders (e.g. install_dir/bin/x64)
                for k_dir, aid in steam_idx.items():
                    if norm.startswith(k_dir + os.sep):
                        return aid

    # Check steam_appid.txt in target_dir / install_dir
    for d in (getattr(game, "target_dir", ""), getattr(game, "install_dir", "")):
        if d and os.path.isdir(d):
            p = os.path.join(d, "steam_appid.txt")
            if os.path.isfile(p):
                try:
                    raw = Path(p).read_text(encoding="utf-8", errors="ignore").strip()
                    if raw.isdigit():
                        return raw
                except Exception:
                    pass

    # Match against curated known Steam AppIDs
    name_l = (getattr(game, "name", "") or "").lower().strip()
    exe_stem = Path(getattr(game, "exe_name", "") or getattr(game, "exe_path", "") or "").stem.lower()
    if exe_stem in KNOWN_STEAM_APPIDS:
        return KNOWN_STEAM_APPIDS[exe_stem]
    if name_l in KNOWN_STEAM_APPIDS:
        return KNOWN_STEAM_APPIDS[name_l]
    for kw, appid in KNOWN_STEAM_APPIDS.items():
        if len(kw) >= 3 and (kw in name_l or kw == exe_stem):
            return appid
    return None


def _save_cropped_2x3_cover(src_bytes_or_path: Any, dst_path: Path, target_w: int = 600, target_h: int = 900) -> bool:
    """Save image center-cropped to crisp 2:3 (600x900) JPEG matching Steam/DLSS Swapper geometry."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if _HAS_PIL:
        try:
            import io
            if isinstance(src_bytes_or_path, (bytes, bytearray)):
                im = Image.open(io.BytesIO(src_bytes_or_path))
            else:
                im = Image.open(str(src_bytes_or_path))
            im = im.convert("RGB")
            w, h = im.size
            if w <= 0 or h <= 0:
                return False
            target_ratio = target_w / float(target_h)
            cur_ratio = w / float(h)
            if cur_ratio > target_ratio * 1.05:
                # Wider than 2:3 (e.g. header.jpg): crop horizontally around center
                new_w = int(h * target_ratio)
                left = max(0, (w - new_w) // 2)
                im = im.crop((left, 0, left + new_w, h))
            elif cur_ratio < target_ratio * 0.95:
                # Taller than 2:3: crop vertically around upper-center
                new_h = int(w / target_ratio)
                top = max(0, (h - new_h) // 3)
                im = im.crop((0, top, w, top + new_h))
            im = im.resize((target_w, target_h), Image.Resampling.LANCZOS)
            im.save(str(dst_path), format="JPEG", quality=92, optimize=True)
            return dst_path.is_file() and dst_path.stat().st_size > 512
        except Exception:
            pass

    # Fallback without Pillow: write raw bytes or copy via QPixmap
    try:
        if isinstance(src_bytes_or_path, (bytes, bytearray)):
            dst_path.write_bytes(bytes(src_bytes_or_path))
            return dst_path.is_file() and dst_path.stat().st_size > 512
        pm = QPixmap(str(src_bytes_or_path))
        if not pm.isNull():
            scaled = pm.scaled(target_w, target_h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            x = max(0, (scaled.width() - target_w) // 2)
            y = max(0, (scaled.height() - target_h) // 2)
            cropped = scaled.copy(x, y, min(target_w, scaled.width()), min(target_h, scaled.height()))
            return cropped.save(str(dst_path), "JPG", 92)
    except Exception:
        pass
    return False


class GameCoverManager(QObject):
    """
    Singleton cover art resolver & async fetcher shared between app2_mfg and app6_dlss5.
    Emits `cover_ready(exe_path_lower, local_cover_path)` on the Qt main thread.
    """

    cover_ready = Signal(str, str)

    _instance: Optional["GameCoverManager"] = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._steam_path: Optional[str] = _get_steam_install_path()
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="dm-cover")
        self._in_flight: Set[str] = set()
        self._failed_keys: Set[str] = set()
        self._lock = threading.Lock()
        self._pixmap_cache: Dict[Tuple[str, int, int, int, bool], QPixmap] = {}
        self._icon_provider = QFileIconProvider()
        self._exe_icon_cache: Dict[str, Optional[QPixmap]] = {}

    @classmethod
    def instance(cls) -> "GameCoverManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def invalidate_game(self, exe_path: str) -> None:
        norm = (exe_path or "").lower()
        to_del = [k for k in self._pixmap_cache if k[0] == norm]
        for k in to_del:
            self._pixmap_cache.pop(k, None)
        with self._lock:
            self._failed_keys.discard(norm)

    def resolve_local_cover_path(self, game: Any) -> Optional[str]:
        """Instant 0ms local cover lookup (custom -> disk cache -> Steam librarycache -> game dir)."""
        # 1. Custom cover art override
        custom = getattr(game, "custom_cover_image", None)
        if custom and os.path.isfile(custom):
            return custom

        # 2. Cached cover already stored on disk
        appid = resolve_steam_appid(game)
        cache_dir = get_cover_cache_dir()
        key = _stable_game_key(getattr(game, "exe_path", ""), getattr(game, "name", ""), appid)
        for ext in ("jpg", "png"):
            p = cache_dir / f"{key}_400_600.{ext}"
            if p.is_file() and p.stat().st_size > 512:
                return str(p)

        # 3. Local Steam appcache/librarycache (zero network!)
        if appid and self._steam_path:
            libcache = os.path.join(self._steam_path, "appcache", "librarycache")
            # Collect candidate files with priority score (lower is better)
            scored: list[Tuple[int, str]] = []

            def _score_name(fn_lower: str) -> Optional[int]:
                if not fn_lower.endswith((".jpg", ".jpeg", ".png", ".webp")):
                    return None
                if "blur" in fn_lower or "hero" in fn_lower or "logo" in fn_lower or "icon" in fn_lower:
                    return None
                if "library_600x900" in fn_lower:
                    return 0 if "schinese" in fn_lower else (1 if "2x" in fn_lower else 2)
                if "library_capsule" in fn_lower:
                    return 3 if "schinese" in fn_lower else 4
                if "library_header" in fn_lower:
                    return 10 if "schinese" in fn_lower else 11
                if fn_lower.endswith("header.jpg") or fn_lower.endswith("header.png"):
                    return 12
                return None

            # Classic flat files: {appid}_library_600x900*.jpg / {appid}_header.jpg
            for flat_name in (
                f"{appid}_library_600x900_schinese.jpg",
                f"{appid}_library_600x900.jpg",
                f"{appid}_library_capsule.jpg",
                f"{appid}_header.jpg",
            ):
                p = os.path.join(libcache, flat_name)
                if os.path.isfile(p) and os.path.getsize(p) > 512:
                    sc = _score_name(flat_name.lower())
                    if sc is not None:
                        scored.append((sc, p))

            # Modern Steam subfolder layout: librarycache/{appid}/[hash/]library_600x900*.jpg
            appid_dir = os.path.join(libcache, appid)
            if os.path.isdir(appid_dir):
                try:
                    for root_d, _dirs, files in os.walk(appid_dir):
                        for fn in files:
                            sc = _score_name(fn.lower())
                            if sc is not None:
                                full = os.path.join(root_d, fn)
                                if os.path.getsize(full) > 512:
                                    scored.append((sc, full))
                except Exception:
                    pass

            if scored:
                scored.sort(key=lambda x: x[0])
                return scored[0][1]

        # 4. Local artwork inside game install directory
        install_dir = getattr(game, "install_dir", "") or ""
        if install_dir and os.path.isdir(install_dir):
            for fn in ("cover.jpg", "cover.png", "poster.jpg", "poster.png", "boxart.jpg", "boxart.png"):
                p = os.path.join(install_dir, fn)
                if os.path.isfile(p) and os.path.getsize(p) > 512:
                    return p

        return None

    def request_cover_async(self, game: Any) -> Optional[str]:
        """
        Return local cover path immediately if available; otherwise schedule a non-blocking
        background download from Steam CDN (when AppID is known and network is allowed).
        """
        local = self.resolve_local_cover_path(game)
        if local:
            return local

        if os.environ.get("DM_DISABLE_AUTO_SCAN") == "1" or os.environ.get("DM_OFFLINE_COVERS") == "1":
            return None

        exe_key = (getattr(game, "exe_path", "") or getattr(game, "name", "")).lower()
        appid = resolve_steam_appid(game)
        if not appid or not exe_key:
            return None

        with self._lock:
            if exe_key in self._in_flight or exe_key in self._failed_keys:
                return None
            self._in_flight.add(exe_key)

        cache_dir = get_cover_cache_dir()
        key = _stable_game_key(getattr(game, "exe_path", ""), getattr(game, "name", ""), appid)
        dst_path = cache_dir / f"{key}_400_600.jpg"

        def _worker():
            saved_path: Optional[str] = None
            urls = [
                f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/library_600x900_2x.jpg",
                f"https://steamcdn-a.akamaihd.net/steam/apps/{appid}/library_600x900_2x.jpg",
                f"https://steamcdn-a.akamaihd.net/steam/apps/{appid}/library_600x900.jpg",
                f"https://steamcdn-a.akamaihd.net/steam/apps/{appid}/header.jpg",
            ]
            for url in urls:
                try:
                    req = urllib.request.Request(
                        url,
                        headers={"User-Agent": "DM-Toolbox/1.5 (DLSS-Swapper-CoverFetcher)"},
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        if resp.status == 200:
                            raw = resp.read()
                            if len(raw) > 1024 and _save_cropped_2x3_cover(raw, dst_path):
                                saved_path = str(dst_path)
                                break
                except Exception:
                    continue

            with self._lock:
                self._in_flight.discard(exe_key)
                if not saved_path:
                    self._failed_keys.add(exe_key)

            if saved_path:
                self.invalidate_game(exe_key)
                self.cover_ready.emit(exe_key, saved_path)

        try:
            self._pool.submit(_worker)
        except Exception:
            with self._lock:
                self._in_flight.discard(exe_key)
        return None

    def import_custom_cover(self, exe_path: str, source_image_path: str) -> Optional[str]:
        """Import and center-crop a custom cover image for a game (2:3 400x600)."""
        if not exe_path or not source_image_path or not os.path.isfile(source_image_path):
            return None
        key = _stable_game_key(exe_path)
        dst = get_cover_cache_dir() / f"{key}_custom_400_600.jpg"
        if _save_cropped_2x3_cover(source_image_path, dst):
            self.invalidate_game(exe_path)
            self.cover_ready.emit(exe_path.lower(), str(dst))
            return str(dst)
        return None

    def _get_exe_icon_pixmap(self, exe_path: str, size: int = 48) -> Optional[QPixmap]:
        if not exe_path:
            return None
        norm = exe_path.lower()
        if norm in self._exe_icon_cache:
            return self._exe_icon_cache[norm]
        pm: Optional[QPixmap] = None
        if os.path.isfile(exe_path):
            try:
                ico = self._icon_provider.icon(QFileInfo(exe_path))
                if not ico.isNull():
                    cand = ico.pixmap(size, size)
                    if not cand.isNull():
                        pm = cand
            except Exception:
                pm = None
        self._exe_icon_cache[norm] = pm
        return pm

    def render_cover_pixmap(
        self,
        game: Any,
        width: int,
        height: int,
        radius: int = 10,
        is_dark: bool = True,
        trigger_async: bool = True,
        dpr: float = 0.0,
    ) -> QPixmap:
        """
        Render a razor-sharp HiDPI rounded 2:3 cover QPixmap for a GameInfo.
        Uses Pillow LANCZOS resampling at >=2x devicePixelRatio when available so covers
        stay crystal-clear on 125%/150%/200% Windows scaling just like DLSS Swapper.
        """
        if dpr <= 0.0:
            try:
                from PySide6.QtWidgets import QApplication
                scr = QApplication.primaryScreen()
                dpr = max(2.0, float(scr.devicePixelRatio())) if scr else 2.0
            except Exception:
                dpr = 2.0
        else:
            dpr = max(1.5, min(3.0, float(dpr)))

        dpr_key = int(round(dpr * 100))
        exe_key = (getattr(game, "exe_path", "") or getattr(game, "name", "")).lower()
        cover_path = self.request_cover_async(game) if trigger_async else self.resolve_local_cover_path(game)
        cache_tag = f"{exe_key}|{cover_path or 'fallback'}|{dpr_key}"
        cache_key = (cache_tag, width, height, radius, bool(is_dark))
        cached = self._pixmap_cache.get(cache_key)
        if cached is not None:
            return cached

        phys_w = max(1, int(round(width * dpr)))
        phys_h = max(1, int(round(height * dpr)))

        out = QPixmap(phys_w, phys_h)
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, width, height), radius, radius)
        p.setClipPath(clip)

        drew_image = False
        if cover_path and os.path.isfile(cover_path):
            # Prefer Pillow LANCZOS downsampling at full physical pixels for maximum crispness
            if _HAS_PIL:
                try:
                    with Image.open(cover_path) as im:
                        im = im.convert("RGB")
                        iw, ih = im.size
                        if iw > 0 and ih > 0:
                            target_ratio = phys_w / float(phys_h)
                            cur_ratio = iw / float(ih)
                            if cur_ratio > target_ratio * 1.01:
                                new_w = max(1, int(round(ih * target_ratio)))
                                left = max(0, (iw - new_w) // 2)
                                im = im.crop((left, 0, left + new_w, ih))
                            elif cur_ratio < target_ratio * 0.99:
                                new_h = max(1, int(round(iw / target_ratio)))
                                top = max(0, (ih - new_h) // 3)
                                im = im.crop((0, top, iw, top + new_h))
                            im = im.resize((phys_w, phys_h), Image.Resampling.LANCZOS)
                            raw = im.tobytes("raw", "RGB")
                            qimg = QImage(raw, phys_w, phys_h, phys_w * 3, QImage.Format.Format_RGB888).copy()
                            pm_hi = QPixmap.fromImage(qimg)
                            pm_hi.setDevicePixelRatio(dpr)
                            p.drawPixmap(QRectF(0, 0, width, height), pm_hi, QRectF(0, 0, phys_w, phys_h))
                            drew_image = True
                except Exception:
                    drew_image = False

            if not drew_image:
                src = QPixmap(cover_path)
                if not src.isNull() and src.width() > 0 and src.height() > 0:
                    scaled = src.scaled(
                        phys_w, phys_h,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    sx = max(0, (scaled.width() - phys_w) // 2)
                    sy = max(0, (scaled.height() - phys_h) // 2)
                    p.drawPixmap(QRectF(0, 0, width, height), scaled, QRectF(sx, sy, phys_w, phys_h))
                    drew_image = True

        if not drew_image:
            self._paint_stylized_poster(p, game, width, height)

        p.end()

        # Cap memory cache size gently
        if len(self._pixmap_cache) > 260:
            self._pixmap_cache.clear()
        self._pixmap_cache[cache_key] = out
        return out

    def _paint_stylized_poster(self, p: QPainter, game: Any, width: int, height: int) -> None:
        name = getattr(game, "name", "") or "Game"
        source = getattr(game, "source", "") or ""
        exe_path = getattr(game, "exe_path", "") or ""

        digest = int(hashlib.md5(name.encode("utf-8", errors="ignore")).hexdigest()[:8], 16)
        c_top, c_bot, c_acc = _FALLBACK_PALETTES[digest % len(_FALLBACK_PALETTES)]

        # 1. Cinematic vertical gradient
        grad = QLinearGradient(0, 0, width * 0.4, height)
        grad.setColorAt(0.0, QColor(c_top))
        grad.setColorAt(1.0, QColor(c_bot))
        p.fillRect(0, 0, width, height, grad)

        # 2. Subtle top radial spotlight glow
        glow = QRadialGradient(width * 0.5, height * 0.28, width * 0.85)
        acc_color = QColor(c_acc)
        acc_color.setAlpha(68)
        glow.setColorAt(0.0, acc_color)
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, width, height, glow)

        # 3. Subtle geometric diagonal band
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 10))
        band = QPainterPath()
        band.moveTo(0, height * 0.14)
        band.lineTo(width, 0)
        band.lineTo(width, height * 0.22)
        band.lineTo(0, height * 0.36)
        band.closeSubpath()
        p.drawPath(band)
        p.restore()

        # 4. Centered squircle with real .exe icon (or stylized monogram)
        if width >= 64:
            icon_box = max(34, min(58, int(width * 0.34)))
            ix = (width - icon_box) // 2
            iy = int(height * 0.20)
            p.save()
            p.setBrush(QColor(255, 255, 255, 26))
            p.setPen(QPen(QColor(255, 255, 255, 55), 1.0))
            p.drawRoundedRect(QRectF(ix, iy, icon_box, icon_box), 12, 12)
            exe_pm = self._get_exe_icon_pixmap(exe_path, size=icon_box - 12)
            if exe_pm is not None and not exe_pm.isNull():
                pad = 8
                scaled_ico = exe_pm.scaled(
                    icon_box - pad * 2, icon_box - pad * 2,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                p.drawPixmap(
                    ix + (icon_box - scaled_ico.width()) // 2,
                    iy + (icon_box - scaled_ico.height()) // 2,
                    scaled_ico,
                )
            else:
                p.setPen(QColor("#F8FAFC"))
                mono_font = QFont("Microsoft YaHei UI", max(11, int(icon_box * 0.38)), QFont.Weight.Bold)
                p.setFont(mono_font)
                # First non-space alphanumeric or CJK character
                m = re.search(r"[\w\u4e00-\u9fff]", name)
                ch = m.group(0).upper() if m else "G"
                p.drawText(QRect(ix, iy, icon_box, icon_box), Qt.AlignmentFlag.AlignCenter, ch)
            p.restore()

            # 5. Clean centered title typography
            text_top = iy + icon_box + max(8, int(height * 0.04))
            text_bottom = int(height * 0.74)
            text_rect = QRect(10, text_top, width - 20, max(24, text_bottom - text_top))
            p.save()
            title_font = QFont("Microsoft YaHei UI", max(8, min(11, int(width * 0.068))), QFont.Weight.Bold)
            p.setFont(title_font)
            p.setPen(QColor("#F8FAFC"))
            p.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                name,
            )
            p.restore()
        else:
            # Tiny thumbnail (e.g. 40x60 list row)
            exe_pm = self._get_exe_icon_pixmap(exe_path, size=24)
            if exe_pm is not None and not exe_pm.isNull():
                sc = exe_pm.scaled(22, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                p.drawPixmap((width - sc.width()) // 2, (height - sc.height()) // 2, sc)
            else:
                p.setPen(QColor("#F8FAFC"))
                p.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
                m = re.search(r"[\w\u4e00-\u9fff]", name)
                ch = m.group(0).upper() if m else (source[:1].upper() or "G")
                p.drawText(QRect(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, ch)
