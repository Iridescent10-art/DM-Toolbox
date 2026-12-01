"""
Game Library Local Persistence Cache Manager.
Implements Cache-First + Background Silent Refresh Architecture for instant startup.
"""

import os
import json
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

try:
    from apps.app2_mfg.core.models import GameInfo, QualificationStatus
except ModuleNotFoundError:
    from core.models import GameInfo, QualificationStatus


def get_cache_file() -> Path:
    """Resolve unified path to mfg_game_cache.json in AppData/ToolboxMaster/config."""
    try:
        from common.config_manager import CONFIG_ROOT
        return CONFIG_ROOT / "mfg_game_cache.json"
    except Exception:
        appdata = os.environ.get("APPDATA", str(Path.home()))
        cfg_dir = Path(appdata) / "ToolboxMaster" / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        return cfg_dir / "mfg_game_cache.json"


def _get_fallback_cache_file() -> Path:
    """Check app2_mfg subfolder fallback."""
    try:
        from common.config_manager import get_app_config_path
        return get_app_config_path("app2_mfg", "mfg_game_cache.json")
    except Exception:
        appdata = os.environ.get("APPDATA", str(Path.home()))
        return Path(appdata) / "ToolboxMaster" / "config" / "app2_mfg" / "mfg_game_cache.json"


class GameCacheManager:
    """Manages reading, writing, and merging of cached games and custom games."""

    CACHE_FILE = get_cache_file()

    @classmethod
    def load_cache(cls) -> Dict[str, Any]:
        """Load raw cache dictionary from disk."""
        target_f = get_cache_file()
        fallback_f = _get_fallback_cache_file()

        file_to_read = None
        if target_f.exists():
            file_to_read = target_f
        elif fallback_f.exists():
            file_to_read = fallback_f

        if file_to_read and file_to_read.exists():
            try:
                with open(file_to_read, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception:
                pass

        return {
            "last_selected_exe": "",
            "custom_added_games": [],
            "scanned_games_cache": [],
            "last_scan_timestamp": 0
        }

    @classmethod
    def get_cached_games(cls) -> Tuple[List[GameInfo], Optional[str]]:
        """
        Load cached games for instantaneous startup.
        Returns:
            (all_games: List[GameInfo], last_selected_exe: Optional[str])
        """
        cache = cls.load_cache()
        last_exe = cache.get("last_selected_exe") or None

        games: List[GameInfo] = []
        seen_exes = set()

        # 1. First add custom games (priority)
        for item in cache.get("custom_added_games", []):
            try:
                g = GameInfo.from_dict(item)
                norm = g.exe_path.lower()
                if norm not in seen_exes:
                    seen_exes.add(norm)
                    games.append(g)
            except Exception:
                pass

        # 2. Add scanned library games
        for item in cache.get("scanned_games_cache", []):
            try:
                g = GameInfo.from_dict(item)
                norm = g.exe_path.lower()
                if norm not in seen_exes:
                    seen_exes.add(norm)
                    games.append(g)
            except Exception:
                pass

        # 3. Reconcile the cached patch state with the real on-disk manifest.
        #    A stale custom game used to keep `is_patched=True, patched_backend=optiscaler`
        #    after a successful restore, so the whole UI "jumped back" to Mode C.
        cls.reconcile_patch_state(games)

        # 4. Reconcile game binaries and target directories.
        #    If a cached game points to a root launcher (like REDprelauncher.exe),
        #    upgrade it to point to the real 64-bit binary subfolder (e.g. bin/x64).
        cls.reconcile_game_binaries(games)

        # 5. Apply persistent user metadata (favourite, hidden, custom cover, notes)
        cls.apply_metadata(games, cache)

        return games, last_exe

    @staticmethod
    def apply_metadata(games: List[GameInfo], cache: Optional[Dict[str, Any]] = None) -> None:
        """Overlay persisted DLSS-Swapper-style user metadata (favourite/hidden/custom cover/notes) onto games."""
        if cache is None:
            cache = GameCacheManager.load_cache()
        meta_map = cache.get("game_metadata") or {}
        if not isinstance(meta_map, dict):
            return
        for g in games:
            key = (g.exe_path or "").lower()
            meta = meta_map.get(key)
            if not isinstance(meta, dict):
                continue
            if "is_favourite" in meta:
                g.is_favourite = bool(meta["is_favourite"])
            if "is_hidden" in meta:
                g.is_hidden = bool(meta["is_hidden"])
            if "custom_cover_image" in meta:
                cpath = meta.get("custom_cover_image")
                g.custom_cover_image = cpath if (cpath and os.path.isfile(cpath)) else None
            if "notes" in meta:
                g.notes = str(meta.get("notes") or "")
            if not g.platform_id and meta.get("platform_id"):
                g.platform_id = str(meta["platform_id"])

    @classmethod
    def _write_cache_dict(cls, cache: Dict[str, Any]) -> bool:
        target_f = get_cache_file()
        try:
            target_f.parent.mkdir(parents=True, exist_ok=True)
            with open(target_f, "w", encoding="utf-8") as f:
                json.dump(cache, f, indent=2, ensure_ascii=False)
            return True
        except Exception:
            return False

    @classmethod
    def update_game_metadata(cls, exe_path: str, **updates: Any) -> bool:
        """Persist user metadata fields (is_favourite, is_hidden, custom_cover_image, notes, platform_id)."""
        if not exe_path:
            return False
        norm = exe_path.lower()
        cache = cls.load_cache()
        meta_map = cache.setdefault("game_metadata", {})
        if not isinstance(meta_map, dict):
            meta_map = {}
            cache["game_metadata"] = meta_map
        entry = meta_map.setdefault(norm, {})
        if not isinstance(entry, dict):
            entry = {}
            meta_map[norm] = entry

        allowed = {"is_favourite", "is_hidden", "custom_cover_image", "notes", "platform_id"}
        for k, v in updates.items():
            if k in allowed:
                entry[k] = v

        # Mirror onto cached game dicts as well
        for bucket in ("custom_added_games", "scanned_games_cache"):
            for item in cache.get(bucket, []):
                if str(item.get("exe_path", "")).lower() == norm:
                    for k, v in updates.items():
                        if k in allowed:
                            item[k] = v
        return cls._write_cache_dict(cache)

    @classmethod
    def set_game_favourite(cls, exe_path: str, is_favourite: bool) -> bool:
        return cls.update_game_metadata(exe_path, is_favourite=bool(is_favourite))

    @classmethod
    def set_game_hidden(cls, exe_path: str, is_hidden: bool) -> bool:
        return cls.update_game_metadata(exe_path, is_hidden=bool(is_hidden))

    @classmethod
    def set_custom_cover(cls, exe_path: str, cover_path: Optional[str]) -> bool:
        return cls.update_game_metadata(exe_path, custom_cover_image=cover_path or None)

    @classmethod
    def remove_custom_game(cls, exe_path: str) -> bool:
        """Remove a manually added game from custom_added_games."""
        if not exe_path:
            return False
        norm = exe_path.lower()
        cache = cls.load_cache()
        custom_list = cache.get("custom_added_games", [])
        new_list = [item for item in custom_list if str(item.get("exe_path", "")).lower() != norm]
        if len(new_list) == len(custom_list):
            return False
        cache["custom_added_games"] = new_list
        if str(cache.get("last_selected_exe", "")).lower() == norm:
            cache["last_selected_exe"] = ""
        return cls._write_cache_dict(cache)

    @classmethod
    def get_ui_preferences(cls) -> Dict[str, Any]:
        """Return shared DLSS-Swapper-style library UI preferences."""
        cache = cls.load_cache()
        prefs = cache.get("library_ui_prefs")
        defaults = {
            "view_mode": "grid",       # "grid" | "list"
            "group_by_library": True,  # Group by Favorites + Platform/Library
            "card_width": 152,         # 2:3 card width in px (110..220)
            "show_hidden": False,
        }
        if isinstance(prefs, dict):
            defaults.update({k: v for k, v in prefs.items() if k in defaults})
        return defaults

    @classmethod
    def save_ui_preferences(cls, **prefs: Any) -> bool:
        """Persist shared library UI preferences across app2_mfg and app6_dlss5."""
        cache = cls.load_cache()
        cur = cache.get("library_ui_prefs")
        if not isinstance(cur, dict):
            cur = {}
        allowed = {"view_mode", "group_by_library", "card_width", "show_hidden"}
        for k, v in prefs.items():
            if k in allowed:
                cur[k] = v
        cache["library_ui_prefs"] = cur
        return cls._write_cache_dict(cache)

    @classmethod
    def reconcile_game_binaries(cls, games: List[GameInfo]) -> bool:
        """
        Reconcile game binaries and target directories.
        If a cached game entry points to a launcher (like REDprelauncher.exe or PlayRDR2.exe)
        or has its target_dir at the root instead of the real 64-bit binary subfolder (e.g. bin/x64),
        upgrade it to point to the real binary so DLSS5 and MFG injection paths are 100% correct.
        """
        try:
            from apps.app2_mfg.core.scanner import GameScanner, KNOWN_GAME_NAMES
        except ModuleNotFoundError:
            try:
                from core.scanner import GameScanner, KNOWN_GAME_NAMES
            except ModuleNotFoundError:
                return False

        scanner = GameScanner()
        changed = False

        for game in games:
            try:
                exe_name = (game.exe_name or "").lower()
                is_suspicious_launcher = any(k in exe_name for k in [
                    "redprelauncher", "playrdr2", "systeminfosetupassistant",
                    "prelaunch", "helper", "assistant"
                ])
                root_to_check = game.install_dir if game.install_dir and os.path.isdir(game.install_dir) else None
                if not root_to_check and game.target_dir and os.path.isdir(game.target_dir):
                    root_to_check = game.target_dir

                if root_to_check:
                    better_exe, better_dir = scanner._find_primary_executable_and_dir(root_to_check)
                    if better_exe and better_dir:
                        norm_cur_exe = (game.exe_path or "").lower()
                        norm_better_exe = better_exe.lower()
                        if norm_better_exe != norm_cur_exe or is_suspicious_launcher:
                            game.exe_path = better_exe
                            game.exe_name = os.path.basename(better_exe)
                            game.target_dir = better_dir
                            stem = Path(better_exe).stem.lower()
                            if stem in KNOWN_GAME_NAMES:
                                game.name = KNOWN_GAME_NAMES[stem]
                            changed = True
            except Exception:
                continue

        if changed:
            try:
                cache = cls.load_cache()
                for bucket in ("custom_added_games", "scanned_games_cache"):
                    new_bucket = []
                    for item in cache.get(bucket, []):
                        old_exe = (item.get("exe_path") or "").lower()
                        matched_game = next((g for g in games if (g.exe_path or "").lower() == old_exe or (item.get("target_dir") or "").lower() == (g.install_dir or "").lower() or (item.get("install_dir") or "").lower() == (g.install_dir or "").lower()), None)
                        if matched_game:
                            item["exe_path"] = matched_game.exe_path
                            item["exe_name"] = matched_game.exe_name
                            item["target_dir"] = matched_game.target_dir
                            if matched_game.install_dir:
                                item["install_dir"] = matched_game.install_dir
                            if matched_game.name:
                                item["name"] = matched_game.name
                        new_bucket.append(item)
                    cache[bucket] = new_bucket

                target_f = get_cache_file()
                target_f.parent.mkdir(parents=True, exist_ok=True)
                with open(target_f, "w", encoding="utf-8") as f:
                    json.dump(cache, f, indent=2, ensure_ascii=False)
            except Exception:
                pass

        return changed

    @staticmethod
    def reconcile_patch_state(games: List[GameInfo]) -> None:
        """Trust the on-disk manifest, never the cached is_patched/patched_backend flags."""
        for game in games:
            try:
                target = Path(game.target_dir or "")
                if not game.target_dir or not target.exists():
                    continue
                manifest = target / ".mfg_patch_manifest.json"
                if not manifest.exists():
                    game.is_patched = False
                    game.patched_backend = None
                    game.installed_version = None
                    continue
                with open(manifest, "r", encoding="utf-8") as f:
                    data = json.load(f)
                game.is_patched = True
                game.patched_backend = data.get("active_backend") or game.patched_backend
                game.installed_version = data.get("installed_version") or game.installed_version
            except Exception:
                continue

    @classmethod
    def update_patch_state(
        cls,
        exe_path: str,
        is_patched: bool,
        backend: Optional[str] = None,
        installed_version: Optional[str] = None
    ) -> bool:
        """Persist a patch/restore result immediately so the next startup is correct."""
        if not exe_path:
            return False
        cache = cls.load_cache()
        changed = False
        for bucket in ("custom_added_games", "scanned_games_cache"):
            for item in cache.get(bucket, []):
                if str(item.get("exe_path", "")).lower() != exe_path.lower():
                    continue
                item["is_patched"] = bool(is_patched)
                item["patched_backend"] = backend if is_patched else None
                if installed_version is not None:
                    item["installed_version"] = installed_version
                changed = True
        if not changed:
            return False
        try:
            target_f = get_cache_file()
            target_f.parent.mkdir(parents=True, exist_ok=True)
            with open(target_f, "w", encoding="utf-8") as f:
                json.dump(cache, f, indent=2, ensure_ascii=False)
            return True
        except Exception:
            return False

    @classmethod
    def save_cache(
        cls,
        last_selected_exe: Optional[str] = None,
        custom_games: Optional[List[GameInfo]] = None,
        scanned_games: Optional[List[GameInfo]] = None
    ) -> bool:
        """Persist games and last selection to cache."""
        target_f = get_cache_file()
        cur_cache = cls.load_cache()

        if last_selected_exe is not None:
            cur_cache["last_selected_exe"] = last_selected_exe

        if custom_games is not None:
            cur_cache["custom_added_games"] = [g.to_dict() for g in custom_games]

        if scanned_games is not None:
            cur_cache["scanned_games_cache"] = [g.to_dict() for g in scanned_games]
            cur_cache["last_scan_timestamp"] = int(time.time())

        try:
            target_f.parent.mkdir(parents=True, exist_ok=True)
            with open(target_f, "w", encoding="utf-8") as f:
                json.dump(cur_cache, f, indent=2, ensure_ascii=False)
            return True
        except Exception:
            return False

    @classmethod
    def save_last_selected(cls, exe_path: str):
        """Update just the last selected executable path."""
        if not exe_path:
            return
        cache = cls.load_cache()
        cache["last_selected_exe"] = exe_path
        target_f = get_cache_file()
        try:
            target_f.parent.mkdir(parents=True, exist_ok=True)
            with open(target_f, "w", encoding="utf-8") as f:
                json.dump(cache, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    @classmethod
    def add_custom_game(cls, game: GameInfo):
        """Add or update a user custom picked game into persistent custom list."""
        cache = cls.load_cache()
        custom_list = cache.get("custom_added_games", [])

        # Dedup by exe_path
        norm = game.exe_path.lower()
        new_list = [item for item in custom_list if str(item.get("exe_path", "")).lower() != norm]
        new_list.insert(0, game.to_dict())
        cache["custom_added_games"] = new_list
        cache["last_selected_exe"] = game.exe_path

        target_f = get_cache_file()
        try:
            target_f.parent.mkdir(parents=True, exist_ok=True)
            with open(target_f, "w", encoding="utf-8") as f:
                json.dump(cache, f, indent=2, ensure_ascii=False)
        except Exception:
            pass
