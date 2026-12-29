"""

Universal MFG Patcher - Cloud Synchronization and Component Hot-Updater.

"""



import os

import zipfile

import json

import shutil

import subprocess

from pathlib import Path

from typing import Dict, Any, Optional, List, Tuple

from core.models import BackendType

from core.utils import http_get_json, download_file, calculate_sha256, get_app_cache_dir



OPTISCALER_CHANNELS = {

    "nightly": "https://api.github.com/repos/optiscaler/OptiScaler-nightly/releases?per_page=1",

    "stable": "https://api.github.com/repos/optiscaler/OptiScaler/releases/latest"

}

MFG_ADDON_CHANNELS = {
    "official": {"repo": "mavismmg/MFGAdaUnlock-RenoDx", "tag_prefix": None},
    "zexpro_chs": {"repo": "zexprokk/zexpro-addons", "tag_prefix": "mfg-v"},
}



UPSTREAM_REPOS = {
    BackendType.STANDALONE: [
        "https://api.github.com/repos/dashdogy/MFG-Unlocker/releases/latest",
        "https://api.github.com/repos/dashdogy/RTX40MFG-Unlock/releases/latest"
    ],
    BackendType.RESHADE_ADDON: [
        "https://api.github.com/repos/mavismmg/MFGAdaUnlock-RenoDx/releases/latest"
    ],
    BackendType.OPTISCALER_FSR: [
        "https://api.github.com/repos/optiscaler/OptiScaler-nightly/releases?per_page=1",
        "https://api.github.com/repos/optiscaler/OptiScaler/releases/latest"
    ],
    BackendType.DLSSG_SM86: [
        "https://api.github.com/repos/sdli1995/dlssg_for_sm86/releases/latest"
    ],
    BackendType.RHI: [
        "https://api.github.com/repos/RankFTW/RHI/releases/latest"
    ]
}



try:

    from common.app_updater import MIRROR_SOURCES

except Exception:

    MIRROR_SOURCES = [

        {"id": "auto", "name": "⚡ 智能测速优选 (推荐 · 自动检测并选用最快节点)", "prefix": ""},

        {"id": "ghproxy_com", "name": "🚀 GH-Proxy 节点 (国内高速 CDN 加速)", "prefix": "https://gh-proxy.com/"},

        {"id": "ghfast", "name": "⚡ GHFast 节点 (国内高速镜像备用)", "prefix": "https://ghfast.top/"},

        {"id": "ghproxy_net", "name": "🌐 GHProxy 节点 (公共镜像源)", "prefix": "https://ghproxy.net/"},

        {"id": "direct", "name": "🔗 GitHub 官方直连 (适合已开启科学上网 / 全局代理)", "prefix": ""}

    ]



DEFAULT_MIRRORS = {

    "Direct (GitHub)": "",

    "GH-Proxy": "https://gh-proxy.com/",

    "GHProxy": "https://ghproxy.net/",

    "GHFast": "https://ghfast.top/"

}



def _tag_sort_key(tag: str):
    """把 v1.7.1 / 1.7.1 / nightly-20261023 之类标签转成可比较的元组。"""
    import re as _re
    if not tag:
        return (0,)
    text = str(tag).strip().lower().lstrip("v")
    nums = [int(x) for x in _re.findall(r"\d+", text)]
    return tuple(nums) if nums else (0,)


def _is_newer_tag(candidate: str, current: str | None) -> bool:
    """判断 embedded 里的版本是否比本地注册表里的更新。"""
    if not candidate:
        return False
    if not current:
        return True
    try:
        return _tag_sort_key(candidate) > _tag_sort_key(current)
    except Exception:
        return False


class ComponentUpdater:

    def __init__(self, cache_dir: Optional[str] = None, legacy_root_dir: Optional[str] = None):

        if cache_dir is not None:

            c_path = Path(cache_dir)

            # If software root directory was passed, do NOT store cache there

            if (c_path / "gui_qt.py").exists() or (c_path / "main.py").exists() or c_path.name.lower() in ["多帧生成", "dist"]:

                legacy_root_dir = str(c_path)

                self.cache_dir = get_app_cache_dir()

            elif c_path.name.lower() == "cache" and ((c_path.parent / "gui_qt.py").exists() or (c_path.parent / "main.py").exists()):

                legacy_root_dir = str(c_path.parent)

                self.cache_dir = get_app_cache_dir()

            else:

                self.cache_dir = c_path

        else:

            self.cache_dir = get_app_cache_dir()



        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self.versions_file = self.cache_dir / "versions.json"



        # Migrate legacy cache out of software root

        if legacy_root_dir:

            self._migrate_legacy_cache(Path(legacy_root_dir) / "cache")

        # Ensure embedded components are seeded into cache and registry is fully synced

        self._seed_from_embedded()

        self._ensure_registry()

        self._sync_registry_from_disk()



    def _find_embedded_dir(self) -> Optional[Path]:

        """Locates embedded_components folder from multiple potential locations."""

        candidates = [

            Path(__file__).resolve().parent.parent / "embedded_components",

            Path(__file__).resolve().parent.parent.parent.parent / "defaults" / "app2_mfg" / "embedded_components",

            Path(__file__).resolve().parent.parent.parent.parent / "apps" / "app2_mfg" / "embedded_components",

        ]

        for c in candidates:

            if c.exists() and (c / "dashdogy").exists():

                return c

        return None



    def _seed_from_embedded(self):

        """Auto-seed embedded 3 models and tools into cache and synchronize registry."""

        embedded_dir = self._find_embedded_dir()

        if not embedded_dir or not embedded_dir.exists():

            return



        try:

            # 1. Copy directory trees (dashdogy, mavismmg, optiscaler, tools) if not present

            for item in embedded_dir.iterdir():

                if item.name == "versions.json":

                    continue

                target = self.cache_dir / item.name

                if not target.exists():

                    if item.is_dir():

                        shutil.copytree(item, target)

                    elif item.is_file():

                        shutil.copy2(item, target)

                else:

                    if item.is_dir():

                        for sub_f in item.rglob("*"):

                            if sub_f.is_file():

                                rel = sub_f.relative_to(item)

                                target_f = target / rel

                                need_copy = not target_f.exists()

                                if not need_copy and item.name == "tools":

                                    try:

                                        need_copy = target_f.stat().st_size != sub_f.stat().st_size

                                    except Exception:

                                        need_copy = False

                                if need_copy:

                                    target_f.parent.mkdir(parents=True, exist_ok=True)

                                    shutil.copy2(sub_f, target_f)



            # 2. Merge/seed versions.json from embedded versions.json

            emb_versions_f = embedded_dir / "versions.json"

            reg = self.load_registry() if self.versions_file.exists() else {}

            dirty = False



            if emb_versions_f.exists():

                try:

                    with open(emb_versions_f, "r", encoding="utf-8") as f:

                        emb_data = json.load(f)

                    for b_name, b_info in emb_data.items():

                        if b_name not in reg or not reg[b_name].get("cached_versions"):

                            reg[b_name] = b_info

                            dirty = True

                        else:

                            cached = reg[b_name].setdefault("cached_versions", {})

                            for tag, tag_info in b_info.get("cached_versions", {}).items():

                                if tag not in cached:

                                    cached[tag] = tag_info

                                    dirty = True

                            _emb_latest = b_info.get("latest_tag")

                            if _emb_latest and _is_newer_tag(_emb_latest, reg[b_name].get("latest_tag")):

                                reg[b_name]["latest_tag"] = _emb_latest

                                dirty = True

                except Exception:

                    pass



            # 3. Fixup local paths to match current user's cache_dir

            for b_name, b_data in reg.items():

                cached = b_data.get("cached_versions", {})

                for tag, info in cached.items():

                    expected = self.cache_dir / b_name / tag / info.get("file", "")

                    if expected.exists():

                        if info.get("path") != str(expected):

                            info["path"] = str(expected)

                            dirty = True

                        if "dir" in info and info.get("dir") != str(expected.parent):

                            info["dir"] = str(expected.parent)

                            dirty = True



            if dirty or not self.versions_file.exists():

                self.save_registry(reg)



        except Exception:

            pass



    def _sync_registry_from_disk(self):

        """

        Deep-scans cache_dir and registers all discovered backend versions on disk.

        Auto-recovers from corrupted/empty registry or manual folder installations.

        """

        reg = self.load_registry()

        dirty = False



        backends_map = {

            BackendType.STANDALONE.value: {

                "file_patterns": ["MFGUnlocker.dll", "*.dll"],

                "default_name": "MFGUnlocker.dll"

            },

            BackendType.RESHADE_ADDON.value: {

                "file_patterns": ["renodx-mfgunlock.addon64", "*.addon64"],

                "default_name": "renodx-mfgunlock.addon64"

            },

            BackendType.OPTISCALER_FSR.value: {

                "file_patterns": ["OptiScaler.dll"],

                "default_name": "OptiScaler.dll"

            },

            BackendType.DLSSG_SM86.value: {

                "file_patterns": ["version.dll", "dlssg_sm86.ini", "*.dll"],

                "default_name": "version.dll"

            },

            "reshade": {

                "file_patterns": ["ReShade64.dll", "*.dll"],

                "default_name": "ReShade64.dll"

            }

        }



        for b_name, b_cfg in backends_map.items():

            if b_name not in reg:

                reg[b_name] = {"latest_tag": None, "cached_versions": {}}

            b_dir = self.cache_dir / b_name

            if not b_dir.exists() or not b_dir.is_dir():

                continue



            for tag_folder in b_dir.iterdir():

                if not tag_folder.is_dir():

                    continue

                tag_name = tag_folder.name

                matched_file = None

                for pat in b_cfg["file_patterns"]:

                    candidates = list(tag_folder.glob(pat))

                    if candidates:

                        matched_file = candidates[0]

                        break



                if matched_file and matched_file.exists():

                    cached = reg[b_name].setdefault("cached_versions", {})

                    if tag_name not in cached or cached[tag_name].get("path") != str(matched_file):

                        info = {

                            "file": matched_file.name,

                            "path": str(matched_file),

                            "sha256": calculate_sha256(str(matched_file))

                        }

                        if b_name == BackendType.OPTISCALER_FSR.value:

                            info["dir"] = str(tag_folder)

                        cached[tag_name] = info

                        dirty = True



            cached = reg[b_name].get("cached_versions", {})

            current_tag = reg[b_name].get("latest_tag")

            if (not current_tag or current_tag not in cached) and cached:

                reg[b_name]["latest_tag"] = list(cached.keys())[-1]

                dirty = True



        # 6. Check tools / RHI-Setup.exe

        rhi_tools_exe = self.cache_dir / "tools" / "RHI-Setup.exe"

        if rhi_tools_exe.exists():

            b_key = BackendType.RHI.value

            if b_key not in reg:

                reg[b_key] = {"latest_tag": None, "cached_versions": {}}

            cached = reg[b_key].setdefault("cached_versions", {})

            tag_name = reg[b_key].get("latest_tag") or "latest"

            if tag_name not in cached or cached[tag_name].get("path") != str(rhi_tools_exe):

                cached[tag_name] = {

                    "file": "RHI-Setup.exe",

                    "path": str(rhi_tools_exe),

                    "sha256": calculate_sha256(str(rhi_tools_exe))

                }

                reg[b_key]["latest_tag"] = tag_name

                dirty = True



        if dirty:

            self.save_registry(reg)



    def _migrate_legacy_cache(self, legacy_cache: Path):

        """Move legacy cache files out of software root into AppData cache."""

        try:

            if legacy_cache.exists() and legacy_cache.is_dir():

                resolved_legacy = legacy_cache.resolve()

                resolved_target = self.cache_dir.resolve()

                if resolved_legacy != resolved_target:

                    for item in legacy_cache.iterdir():

                        dest = self.cache_dir / item.name

                        if item.is_dir():

                            if not dest.exists():

                                shutil.copytree(item, dest)

                            else:

                                for sub_root, _, files in os.walk(item):

                                    rel = os.path.relpath(sub_root, item)

                                    target_sub = dest / rel

                                    target_sub.mkdir(parents=True, exist_ok=True)

                                    for f in files:

                                        tf = target_sub / f

                                        if not tf.exists():

                                            shutil.copy2(os.path.join(sub_root, f), tf)

                        elif item.is_file():

                            if not dest.exists():

                                shutil.copy2(item, dest)

                    # Remove the old cache from the software root directory

                    shutil.rmtree(legacy_cache, ignore_errors=True)

        except Exception as e:

            pass



    def get_cache_size_bytes(self) -> int:

        """Calculate total bytes occupied by cache directory."""

        total = 0

        if self.cache_dir.exists():

            for root, _, files in os.walk(self.cache_dir):

                for f in files:

                    try:

                        total += os.path.getsize(os.path.join(root, f))

                    except Exception:

                        pass

        return total



    def clear_cache(self) -> Tuple[bool, str, int]:

        """

        Deletes all cached components, downloaded files, and resets versions registry.

        Then automatically restores the built-in 3 core models from embedded assets.

        Returns (success, message, freed_bytes).

        """

        freed = self.get_cache_size_bytes()

        try:

            if self.cache_dir.exists():

                for item in self.cache_dir.iterdir():

                    if item.is_dir():

                        shutil.rmtree(item, ignore_errors=True)

                    elif item.is_file():

                        try:

                            item.unlink()

                        except Exception:

                            pass

            self._seed_from_embedded()

            self._ensure_registry()

            self._sync_registry_from_disk()

            freed_mb = freed / (1024 * 1024)

            return True, f"本地缓存已完全重置，已自动恢复内置 3 大核心组件！", freed

        except Exception as e:

            return False, f"重置缓存失败: {e}", 0



    def _ensure_registry(self):

        if not self.versions_file.exists():

            initial_data = {

                BackendType.STANDALONE: {"latest_tag": None, "cached_versions": {}},

                BackendType.RESHADE_ADDON: {"latest_tag": None, "cached_versions": {}},

                BackendType.OPTISCALER_FSR: {"latest_tag": None, "cached_versions": {}}

            }

            with open(self.versions_file, "w", encoding="utf-8") as f:

                json.dump(initial_data, f, indent=2)



    def load_registry(self) -> Dict[str, Any]:

        try:

            with open(self.versions_file, "r", encoding="utf-8") as f:

                return json.load(f)

        except Exception:

            return {

                BackendType.STANDALONE: {"latest_tag": None, "cached_versions": {}},

                BackendType.RESHADE_ADDON: {"latest_tag": None, "cached_versions": {}},

                BackendType.OPTISCALER_FSR: {"latest_tag": None, "cached_versions": {}}

            }



    def save_registry(self, data: Dict[str, Any]):

        with open(self.versions_file, "w", encoding="utf-8") as f:

            json.dump(data, f, indent=2, ensure_ascii=False)



    def _repo_spec_for_backend(self, backend: BackendType, channel: Optional[str] = None) -> List[Tuple[str, Optional[str]]]:
        """Return [(repo_slug, tag_prefix), ...] for a backend and optional channel."""
        b_key = backend.value if hasattr(backend, "value") else str(backend)
        if b_key == BackendType.STANDALONE.value:
            return [("dashdogy/MFG-Unlocker", None), ("dashdogy/RTX40MFG-Unlock", None)]
        if b_key == BackendType.RESHADE_ADDON.value:
            if channel == "zexpro_chs":
                return [("zexprokk/zexpro-addons", "mfg-v"), ("mavismmg/MFGAdaUnlock-RenoDx", None)]
            return [("mavismmg/MFGAdaUnlock-RenoDx", None), ("zexprokk/zexpro-addons", "mfg-v")]
        if b_key == BackendType.OPTISCALER_FSR.value:
            if channel == "stable":
                return [("optiscaler/OptiScaler", None)]
            if channel == "nightly":
                return [("optiscaler/OptiScaler-nightly", None)]
            return [("optiscaler/OptiScaler-nightly", None), ("optiscaler/OptiScaler", None)]
        if b_key == BackendType.DLSSG_SM86.value:
            return [("sdli1995/dlssg_for_sm86", None)]
        if b_key == BackendType.RHI.value:
            return [("RankFTW/RHI", None)]
        return []

    def fetch_latest_release_info(self, backend: BackendType, mirror_prefix: Optional[str] = None, channel: Optional[str] = None) -> Tuple[bool, Dict[str, Any], str]:

        """Fetch latest GitHub release metadata (with automatic Atom/HTML mirror fallback)."""

        urls = UPSTREAM_REPOS.get(backend, [])

        if (backend == BackendType.OPTISCALER_FSR or str(backend) == BackendType.OPTISCALER_FSR.value) and channel:

            if channel in OPTISCALER_CHANNELS:

                urls = [OPTISCALER_CHANNELS[channel]]

        elif (backend == BackendType.RESHADE_ADDON or str(backend) == BackendType.RESHADE_ADDON.value) and channel == "zexpro_chs":
            # Use zexprokk/zexpro-addons mfg-v* first
            try:
                from common.addon_updater_core import fetch_github_releases
                ok_z, rels_z, err_z = fetch_github_releases("zexprokk/zexpro-addons", tag_prefix="mfg-v", mirror_prefix=mirror_prefix, max_results=6)
                if ok_z and rels_z:
                    return True, rels_z[0], ""
            except Exception:
                pass

        last_error = ""

        for url in urls:

            # 1. Try direct API first

            ok, data, err = http_get_json(url, timeout=10, mirror_prefix=None)

            if ok and data:

                if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict) and "tag_name" in data[0]:

                    return True, data[0], ""

                elif isinstance(data, dict) and "tag_name" in data:

                    return True, data, ""

            # 2. Try with mirror prefix if direct failed

            if mirror_prefix:

                ok, data, err = http_get_json(url, timeout=10, mirror_prefix=mirror_prefix)

                if ok and data:

                    if isinstance(data, list) and len(data) > 0 and isinstance(data[0], dict) and "tag_name" in data[0]:

                        return True, data[0], ""

                    elif isinstance(data, dict) and "tag_name" in data:

                        return True, data, ""

            last_error = err or "Invalid response"

        # 3. Atom + HTML mirror fallback when GitHub API is rate-limited or unreachable
        try:
            from common.addon_updater_core import fetch_github_releases
            for repo_slug, tag_prefix in self._repo_spec_for_backend(backend, channel=channel):
                ok_fb, rels_fb, err_fb = fetch_github_releases(
                    repo=repo_slug,
                    tag_prefix=tag_prefix,
                    mirror_prefix=mirror_prefix,
                    max_results=6,
                )
                if ok_fb and rels_fb:
                    return True, rels_fb[0], ""
                if err_fb:
                    last_error = err_fb
        except Exception:
            pass

        return False, {}, last_error

    def fetch_available_releases(
        self,
        backend: BackendType,
        mirror_prefix: Optional[str] = None,
        channel: Optional[str] = None,
        max_results: int = 12,
    ) -> Tuple[bool, List[Dict[str, Any]], str]:
        """Fetch recent releases for `backend` (API + Atom/HTML fallback) annotated with local cache status."""
        try:
            from common.addon_updater_core import fetch_github_releases, is_newer_version
        except Exception as e:
            return False, [], str(e)

        b_key = backend.value if hasattr(backend, "value") else str(backend)
        reg = self.load_registry()
        b_reg = reg.get(b_key, {})
        cached_map = b_reg.get("cached_versions", {})
        active_tag = b_reg.get("latest_tag")

        specs = self._repo_spec_for_backend(backend, channel=channel)
        if not specs:
            return False, [], "未知组件类型"

        last_err = ""
        for repo_slug, tag_prefix in specs:
            ok, rels, err = fetch_github_releases(
                repo=repo_slug,
                tag_prefix=tag_prefix,
                mirror_prefix=mirror_prefix,
                per_page=25,
                max_results=max_results,
            )
            if ok and rels:
                enriched: List[Dict[str, Any]] = []
                for r in rels:
                    tag = r.get("tag_name", "")
                    assets = r.get("assets", [])
                    # Pick representative asset
                    picked_asset = None
                    for a in assets:
                        an = a.get("name", "").lower()
                        if b_key == BackendType.STANDALONE.value and an.endswith(".zip"):
                            picked_asset = a
                            break
                        if b_key == BackendType.RESHADE_ADDON.value and (an.endswith(".addon64") or "addon" in an):
                            picked_asset = a
                            break
                        if b_key == BackendType.OPTISCALER_FSR.value and (an.endswith(".7z") or an.endswith(".zip")):
                            picked_asset = a
                            break
                        if b_key == BackendType.DLSSG_SM86.value and an.endswith(".zip"):
                            picked_asset = a
                            break
                        if b_key == BackendType.RHI.value and an.endswith(".exe"):
                            picked_asset = a
                            break
                    if not picked_asset and assets:
                        picked_asset = assets[0]
                    enriched.append({
                        "tag_name": tag,
                        "version": r.get("version") or tag,
                        "published_at": r.get("published_at", ""),
                        "body": r.get("body", ""),
                        "assets": assets,
                        "primary_asset_name": picked_asset.get("name", "") if picked_asset else "",
                        "primary_asset_size": picked_asset.get("size", 0) if picked_asset else 0,
                        "primary_asset_sha256": picked_asset.get("sha256", "") if picked_asset else "",
                        "is_cached": tag in cached_map,
                        "is_active": tag == active_tag,
                        "is_newer": is_newer_version(tag, active_tag) if active_tag else True,
                        "repo": repo_slug,
                    })
                return True, enriched, ""
            last_err = err or last_err

        return False, [], last_err or "未获取到发布版本"

    def get_cached_versions(self, backend: BackendType) -> Dict[str, Any]:
        """Return {active_tag, versions: [{tag, file, path, dir, sha256, is_active}]} for a backend."""
        b_key = backend.value if hasattr(backend, "value") else str(backend)
        reg = self.load_registry()
        b_reg = reg.get(b_key, {})
        active_tag = b_reg.get("latest_tag")
        cached = b_reg.get("cached_versions", {})
        items: List[Dict[str, Any]] = []
        for tag, info in cached.items():
            p = info.get("path") or ""
            d = info.get("dir") or ""
            exists = (bool(p) and os.path.exists(p)) or (bool(d) and os.path.exists(d))
            if not exists:
                expected = self.cache_dir / b_key / tag / info.get("file", "")
                if expected.exists():
                    p = str(expected)
                    exists = True
            if exists:
                items.append({
                    "tag": tag,
                    "file": info.get("file", ""),
                    "path": p,
                    "dir": d or (os.path.dirname(p) if p else ""),
                    "sha256": info.get("sha256", ""),
                    "is_active": tag == active_tag,
                })
        try:
            from common.addon_updater_core import parse_version_key
            items.sort(key=lambda x: parse_version_key(x["tag"]), reverse=True)
        except Exception:
            pass
        return {"active_tag": active_tag, "versions": items}

    def set_active_version(self, backend: BackendType, tag: str) -> Tuple[bool, str]:
        """Switch active cached version (`latest_tag`) for `backend` to `tag`."""
        b_key = backend.value if hasattr(backend, "value") else str(backend)
        reg = self.load_registry()
        b_reg = reg.get(b_key)
        if not b_reg or tag not in b_reg.get("cached_versions", {}):
            return False, f"本地缓存中未找到版本 {tag}"
        info = b_reg["cached_versions"][tag]
        p = info.get("path") or ""
        d = info.get("dir") or ""
        if not ((p and os.path.exists(p)) or (d and os.path.exists(d))):
            expected = self.cache_dir / b_key / tag / info.get("file", "")
            if expected.exists():
                info["path"] = str(expected)
            else:
                return False, f"版本 {tag} 对应的本地文件已丢失，请重新下载"
        b_reg["latest_tag"] = tag
        self.save_registry(reg)
        return True, f"已切换 {b_key} 当前使用版本为 {tag}"

    def import_local_component(self, backend: BackendType, file_path: str) -> Tuple[bool, str]:
        """Validate and import a local `.dll` / `.addon64` into app2 cache and activate it."""
        try:
            from common.addon_updater_core import inspect_local_pe_addon
        except Exception as e:
            return False, f"导入校验模块加载失败: {e}"

        info = inspect_local_pe_addon(file_path)
        if not info.get("ok"):
            return False, info.get("error", "无效文件")

        b_key = backend.value if hasattr(backend, "value") else str(backend)
        detected = info.get("channel", "unknown")
        if b_key == BackendType.STANDALONE.value:
            if detected not in ("dashdogy", "unknown") or info["ext"] != ".dll":
                return False, "请选择 dashdogy MFGUnlocker 的 .dll 文件"
            target_filename = "MFGUnlocker.dll"
        elif b_key == BackendType.RESHADE_ADDON.value:
            if detected not in ("mavismmg", "unknown") or info["ext"] != ".addon64":
                return False, "请选择 RenoDX MFGUnlock 的 .addon64 文件"
            target_filename = "renodx-mfgunlock.addon64"
        else:
            return False, "当前模式仅支持导入 dashdogy (.dll) 或 RenoDX MFGUnlock (.addon64)"

        reg = self.load_registry()
        b_reg = reg.setdefault(b_key, {"latest_tag": None, "cached_versions": {}})
        sha = info["sha256"]
        for existing_tag, existing_info in b_reg.get("cached_versions", {}).items():
            if existing_info.get("sha256", "").lower() == sha and existing_info.get("path") and os.path.exists(existing_info["path"]):
                b_reg["latest_tag"] = existing_tag
                self.save_registry(reg)
                return True, f"本地已有相同文件（{existing_tag}），已直接切换激活"

        ver = info["version"]
        tag_name = f"local-{ver}"
        if tag_name in b_reg.get("cached_versions", {}):
            tag_name = f"local-{ver}-{sha[:6]}"

        dest_dir = self.cache_dir / b_key / tag_name
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file = dest_dir / target_filename
        shutil.copy2(file_path, dest_file)

        b_reg["latest_tag"] = tag_name
        b_reg["cached_versions"][tag_name] = {
            "file": target_filename,
            "path": str(dest_file),
            "sha256": sha,
            "source_name": info["file"],
        }
        self.save_registry(reg)
        return True, f"已导入并激活本地版本 {tag_name} ({info['file']})"



    def download_and_cache(self, backend: BackendType, release_data: Dict[str, Any], mirror_prefix: Optional[str] = None, progress_cb: Optional[Any] = None, cancel_check: Optional[Any] = None) -> Tuple[bool, str]:

        """

        Download assets from release_data, unpack if zip, verify and register in cache.

        """

        from common.addon_updater_core import CANCELLED_ERROR_MSG, call_with_optional_cancel

        if cancel_check and cancel_check():

            return False, CANCELLED_ERROR_MSG

        tag_name = release_data.get("tag_name", "unknown")

        assets = release_data.get("assets", [])

        if not assets:

            return False, "Release has no assets."



        target_dir = self.cache_dir / backend.value / tag_name

        target_dir.mkdir(parents=True, exist_ok=True)



        if backend == BackendType.STANDALONE:

            # Look for zip containing DLL or direct DLL asset

            zip_asset = None

            for asset in assets:

                name = asset.get("name", "").lower()

                if name.endswith(".zip"):

                    zip_asset = asset

                    break



            if not zip_asset:

                return False, "Could not find .zip release asset for dashdogy standalone."



            download_url = zip_asset.get("browser_download_url")

            temp_zip = target_dir / "temp_download.zip"

            ok, err = call_with_optional_cancel(download_file, download_url, str(temp_zip), mirror_prefix=mirror_prefix, progress_cb=progress_cb, cancel_check=cancel_check)

            if cancel_check and cancel_check():

                temp_zip.unlink(missing_ok=True)

                return False, CANCELLED_ERROR_MSG

            if not ok:

                return False, f"Failed to download zip: {err}"



            # Extract zip

            try:

                with zipfile.ZipFile(temp_zip, "r") as zf:

                    zf.extractall(target_dir)

            except Exception as e:

                return False, f"Failed to extract zip archive: {e}"

            finally:

                if temp_zip.exists():

                    temp_zip.unlink()



            # Locate MFGUnlocker.dll or RTXMFG.dll

            found_dll = None

            for root, _, files in os.walk(target_dir):

                for f in files:

                    if f.lower() in ["mfgunlocker.dll", "rtxmfg.dll"]:

                        found_dll = Path(root) / f

                        break

                if found_dll:

                    break



            if not found_dll:

                return False, "Archive did not contain MFGUnlocker.dll or RTXMFG.dll"



            final_dll = target_dir / "MFGUnlocker.dll"

            if found_dll != final_dll:

                shutil.copy2(found_dll, final_dll)



            sha256 = calculate_sha256(str(final_dll))

            reg = self.load_registry()

            b_key = backend.value if hasattr(backend, "value") else str(backend)
            if b_key not in reg:
                reg[b_key] = {"latest_tag": None, "cached_versions": {}}

            reg[b_key]["latest_tag"] = tag_name

            reg[b_key]["cached_versions"][tag_name] = {

                "file": "MFGUnlocker.dll",

                "path": str(final_dll),

                "sha256": sha256

            }

            self.save_registry(reg)

            return True, f"Successfully cached {b_key} {tag_name} ({sha256[:8]})"



        elif backend == BackendType.RESHADE_ADDON or str(backend) == BackendType.RESHADE_ADDON.value or (hasattr(backend, "value") and backend.value == BackendType.RESHADE_ADDON.value):

            # Look for renodx-mfgunlock*.addon64

            addon_asset = None

            for asset in assets:

                name = asset.get("name", "").lower()

                if name.endswith(".addon64") or "addon" in name:

                    addon_asset = asset

                    break



            if not addon_asset:

                return False, "Could not find .addon64 release asset for mavismmg."



            download_url = addon_asset.get("browser_download_url")

            final_addon = target_dir / "renodx-mfgunlock.addon64"

            ok, err = call_with_optional_cancel(download_file, download_url, str(final_addon), mirror_prefix=mirror_prefix, progress_cb=progress_cb, cancel_check=cancel_check)

            if cancel_check and cancel_check():

                final_addon.unlink(missing_ok=True)

                return False, CANCELLED_ERROR_MSG

            if not ok:

                return False, f"Failed to download addon: {err}"



            sha256 = calculate_sha256(str(final_addon))

            reg = self.load_registry()

            b_key = BackendType.RESHADE_ADDON.value
            if b_key not in reg:
                reg[b_key] = {"latest_tag": None, "cached_versions": {}}

            reg[b_key]["latest_tag"] = tag_name

            reg[b_key]["cached_versions"][tag_name] = {

                "file": "renodx-mfgunlock.addon64",

                "path": str(final_addon),

                "sha256": sha256,
                "source_name": addon_asset.get("name", "renodx-mfgunlock.addon64"),

            }

            self.save_registry(reg)

            return True, f"Successfully cached {b_key} {tag_name} ({sha256[:8]})"

        elif backend == BackendType.DLSSG_SM86 or str(backend) == BackendType.DLSSG_SM86.value or (hasattr(backend, "value") and backend.value == BackendType.DLSSG_SM86.value):
            zip_asset = None
            for asset in assets:
                name = asset.get("name", "").lower()
                if name.endswith(".zip"):
                    zip_asset = asset
                    break
            if not zip_asset:
                return False, "未能找到 dlssg_for_sm86 发布资产 (.zip)。"

            download_url = zip_asset.get("browser_download_url")
            temp_zip = target_dir / zip_asset.get("name", "dlssg_sm86.zip")
            ok, err = call_with_optional_cancel(download_file, download_url, str(temp_zip), mirror_prefix=mirror_prefix, timeout=60, progress_cb=progress_cb, cancel_check=cancel_check)
            if cancel_check and cancel_check():
                temp_zip.unlink(missing_ok=True)
                return False, CANCELLED_ERROR_MSG
            if not ok:
                return False, f"下载 dlssg_for_sm86 失败: {err}"

            try:
                with zipfile.ZipFile(temp_zip, "r") as zf:
                    zf.extractall(target_dir)
            except Exception as e:
                return False, f"解压 dlssg_for_sm86 归档失败: {e}"
            finally:
                if temp_zip.exists():
                    try:
                        temp_zip.unlink()
                    except Exception:
                        pass

            # Locate folder containing version.dll + dlssg_sm86
            found_ver_dll = None
            for root, _, files in os.walk(target_dir):
                for f in files:
                    if f.lower() == "version.dll":
                        cand = Path(root) / f
                        if (cand.parent / "dlssg_sm86").exists() or (cand.parent / "dlssg_sm86.ini").exists():
                            found_ver_dll = cand
                            break
                if found_ver_dll:
                    break

            if not found_ver_dll:
                for cand in target_dir.rglob("version.dll"):
                    found_ver_dll = cand
                    break

            if not found_ver_dll or not found_ver_dll.exists():
                return False, "dlssg_for_sm86 压缩包内未找到 version.dll！"

            b_key = BackendType.DLSSG_SM86.value
            sha256 = calculate_sha256(str(found_ver_dll))
            reg = self.load_registry()
            if b_key not in reg:
                reg[b_key] = {"latest_tag": None, "cached_versions": {}}
            reg[b_key]["latest_tag"] = tag_name
            reg[b_key]["cached_versions"][tag_name] = {
                "file": "version.dll",
                "path": str(found_ver_dll),
                "dir": str(found_ver_dll.parent),
                "sha256": sha256,
            }
            self.save_registry(reg)
            return True, f"成功缓存 dlssg_for_sm86 {tag_name} ({sha256[:8]})"



        elif backend == BackendType.OPTISCALER_FSR or str(backend) == BackendType.OPTISCALER_FSR.value or (hasattr(backend, "value") and backend.value == BackendType.OPTISCALER_FSR.value):

            archive_asset = None

            for asset in assets:

                name = asset.get("name", "").lower()

                if name.endswith(".7z") or name.endswith(".zip"):

                    archive_asset = asset

                    break



            if not archive_asset:

                return False, "未能找到 OptiScaler 发布资产 (.7z / .zip)。"



            download_url = archive_asset.get("browser_download_url")

            asset_name = archive_asset.get("name", "optiscaler.7z")

            temp_archive = target_dir / asset_name



            ok, err = call_with_optional_cancel(download_file, download_url, str(temp_archive), mirror_prefix=mirror_prefix, progress_cb=progress_cb, cancel_check=cancel_check)

            if cancel_check and cancel_check():

                temp_archive.unlink(missing_ok=True)

                return False, CANCELLED_ERROR_MSG

            if not ok:

                return False, f"下载 OptiScaler 资产失败: {err}"



            # Extract archive using bsdtar

            try:

                if temp_archive.suffix.lower() == ".zip":

                    with zipfile.ZipFile(temp_archive, "r") as zf:

                        zf.extractall(target_dir)

                else:

                    res = subprocess.run(
                        ["tar.exe", "-xf", str(temp_archive), "-C", str(target_dir)],
                        capture_output=True,
                        creationflags=0x08000000 if os.name == "nt" else 0,
                    )

                    if res.returncode != 0:

                        return False, f"解压 OptiScaler 归档失败: {res.stderr.decode('utf-8', errors='ignore')}"

            except Exception as e:

                return False, f"解压 OptiScaler 过程异常: {e}"

            finally:

                if temp_archive.exists():

                    try:

                        temp_archive.unlink()

                    except Exception:

                        pass



            # Locate OptiScaler.dll

            found_dll = None

            for root, _, files in os.walk(target_dir):

                for f in files:

                    if f.lower() == "optiscaler.dll":

                        found_dll = Path(root) / f

                        break

                if found_dll:

                    break



            if not found_dll:

                return False, "OptiScaler 资产归档中未找到 OptiScaler.dll！"



            b_key = BackendType.OPTISCALER_FSR.value

            sha256 = calculate_sha256(str(found_dll))

            reg = self.load_registry()

            if b_key not in reg:

                reg[b_key] = {"latest_tag": None, "cached_versions": {}}

            reg[b_key]["latest_tag"] = tag_name

            reg[b_key]["cached_versions"][tag_name] = {

                "file": "OptiScaler.dll",

                "path": str(found_dll),

                "dir": str(found_dll.parent),

                "sha256": sha256

            }

            self.save_registry(reg)

            return True, f"成功缓存 OptiScaler / FSR 3.1 资产 {tag_name} ({sha256[:8]})"



        elif backend == BackendType.RHI or str(backend) == BackendType.RHI.value or (hasattr(backend, "value") and backend.value == BackendType.RHI.value):

            exe_asset = None

            for asset in assets:

                name = asset.get("name", "").lower()

                if name.endswith(".exe"):

                    exe_asset = asset

                    break



            if not exe_asset:

                return False, "未能找到 RHI 安装包发布资产 (.exe)。"



            download_url = exe_asset.get("browser_download_url")

            tools_dir = self.cache_dir / "tools"

            tools_dir.mkdir(parents=True, exist_ok=True)

            final_exe = tools_dir / "RHI-Setup.exe"



            ok, err = call_with_optional_cancel(download_file, download_url, str(final_exe), mirror_prefix=mirror_prefix, timeout=60, progress_cb=progress_cb, cancel_check=cancel_check)

            if cancel_check and cancel_check():

                final_exe.unlink(missing_ok=True)

                return False, CANCELLED_ERROR_MSG

            if not ok:

                return False, f"下载 RHI 失败: {err}"



            # Auto-seed to embedded_components if available and file is genuine binary (>1MB)

            emb = self._find_embedded_dir()

            if emb and emb.exists() and final_exe.stat().st_size > 1024 * 1024:

                emb_tools = emb / "tools"

                try:

                    emb_tools.mkdir(parents=True, exist_ok=True)

                    shutil.copy2(final_exe, emb_tools / "RHI-Setup.exe")

                except Exception:

                    pass



            sha256 = calculate_sha256(str(final_exe))

            reg = self.load_registry()

            b_key = BackendType.RHI.value

            if b_key not in reg:

                reg[b_key] = {"latest_tag": None, "cached_versions": {}}

            reg[b_key]["latest_tag"] = tag_name

            reg[b_key]["cached_versions"][tag_name] = {

                "file": "RHI-Setup.exe",

                "path": str(final_exe),

                "sha256": sha256

            }

            self.save_registry(reg)

            return True, f"成功缓存 ReShade HDR (RHI) 资产 {tag_name} ({sha256[:8]})"



        return False, "Unsupported backend."



    def get_latest_cached_file(self, backend: BackendType) -> Optional[str]:

        """Returns the local path of the latest cached artifact for the backend."""

        backend_key = backend.value if hasattr(backend, "value") else str(backend)

        if backend_key == BackendType.RHI.value:

            rhi_setup = self.cache_dir / "tools" / "RHI-Setup.exe"

            if rhi_setup.exists():

                return str(rhi_setup)

            emb = self._find_embedded_dir()

            if emb and (emb / "tools" / "RHI-Setup.exe").exists():

                return str(emb / "tools" / "RHI-Setup.exe")



        # 1. Try registry first

        reg = self.load_registry()

        backend_data = reg.get(backend_key, {})

        latest_tag = backend_data.get("latest_tag")

        if not latest_tag:

            versions = backend_data.get("cached_versions", {})

            if versions:

                latest_tag = list(versions.keys())[-1]



        if latest_tag:

            ver_info = backend_data.get("cached_versions", {}).get(latest_tag, {})

            cached_path = ver_info.get("path")

            if cached_path and os.path.exists(cached_path):

                return cached_path

            filename = ver_info.get("file")

            if filename:

                expected_local = self.cache_dir / backend_key / latest_tag / filename

                if expected_local.exists():

                    ver_info["path"] = str(expected_local)

                    self.save_registry(reg)

                    return str(expected_local)



        # 2. Self-heal via disk sync

        self._seed_from_embedded()

        self._sync_registry_from_disk()

        reg = self.load_registry()

        backend_data = reg.get(backend_key, {})

        latest_tag = backend_data.get("latest_tag")

        if not latest_tag:

            versions = backend_data.get("cached_versions", {})

            if versions:

                latest_tag = list(versions.keys())[-1]



        if latest_tag:

            ver_info = backend_data.get("cached_versions", {}).get(latest_tag, {})

            cached_path = ver_info.get("path")

            if cached_path and os.path.exists(cached_path):

                return cached_path

            filename = ver_info.get("file")

            if filename:

                expected_local = self.cache_dir / backend_key / latest_tag / filename

                if expected_local.exists():

                    ver_info["path"] = str(expected_local)

                    self.save_registry(reg)

                    return str(expected_local)



        # 3. Direct disk scan fallback in cache_dir

        b_dir = self.cache_dir / backend_key

        if b_dir.exists():

            for f in b_dir.rglob("*.dll"):

                if backend_key == BackendType.STANDALONE.value and "mfg" in f.name.lower():

                    return str(f)

                elif backend_key == BackendType.OPTISCALER_FSR.value and "optiscaler.dll" == f.name.lower():

                    return str(f)

            for f in b_dir.rglob("*.addon64"):

                if backend_key == BackendType.RESHADE_ADDON.value:

                    return str(f)



        # 4. Embedded fallback: search embedded_components directly

        emb_dir = self._find_embedded_dir()

        if emb_dir and emb_dir.exists():

            emb_b_dir = emb_dir / backend_key

            if emb_b_dir.exists():

                for ef in emb_b_dir.rglob("*"):

                    if ef.is_file():

                        if backend_key == BackendType.STANDALONE.value and ef.suffix.lower() == ".dll":

                            return str(ef)

                        elif backend_key == BackendType.RESHADE_ADDON.value and ef.suffix.lower() == ".addon64":

                            return str(ef)

                        elif backend_key == BackendType.OPTISCALER_FSR.value and ef.name.lower() == "optiscaler.dll":

                            return str(ef)

                        elif backend_key == BackendType.DLSSG_SM86.value and (ef.name.lower() in ("version.dll", "dlssg_sm86.ini") or ef.suffix.lower() == ".dll"):

                            return str(ef)



        return None



    def get_latest_cached_dir(self, backend: BackendType) -> Optional[str]:

        """Returns the folder containing the cached backend assets."""

        b_key = backend.value if hasattr(backend, "value") else str(backend)

        if b_key in (BackendType.DLSSG_SM86.value, "dlssg_sm86"):
            # 1. Prefer active cached version in registry (e.g. online updated 0.4.2+ or switched version)
            try:
                reg = self.load_registry()
                b_data = reg.get(BackendType.DLSSG_SM86.value, {})
                active_tag = b_data.get("latest_tag")
                cached_map = b_data.get("cached_versions", {})
                if active_tag and active_tag in cached_map:
                    v_info = cached_map[active_tag]
                    cand_dir = v_info.get("dir")
                    if cand_dir:
                        cd = Path(cand_dir)
                        if not cd.is_absolute():
                            cd = self.cache_dir / cand_dir
                        if cd.exists() and (cd / "dlssg_sm86").exists():
                            return str(cd)
                    cand_path = v_info.get("path")
                    if cand_path and os.path.exists(cand_path):
                        p = Path(cand_path).parent
                        if (p / "dlssg_sm86").exists():
                            return str(p)
            except Exception:
                pass

            # 2. Fall back to embedded_components
            emb = self._find_embedded_dir()
            if emb:
                for _v in ("v0.4.3-bugfix2", "v0.4.2", "v0.4.0"):
                    cand = emb / "dlssg_sm86" / _v
                    if cand.exists():
                        return str(cand)

            if emb and emb.exists():

                return str(emb)

        f = self.get_latest_cached_file(backend)

        if f and os.path.exists(f):

            return os.path.dirname(f)

        return None



    def get_reshade_framework_dll(self) -> Optional[str]:

        """

        Locates and returns the official ReShade64.dll path with full Add-on Support.

        Multi-tier discovery with auto-caching:

        1. Local cache directory (cache_dir / reshade / 6.9.1 / ReShade64.dll or any cached version)

        2. Embedded components directory (embedded_components / reshade / 6.9.1 / ReShade64.dll)

        3. Auto-extraction from system %LocalAppData%\\RHI cache

        When discovered from external sources, automatically copies to cache and updates registry.

        """

        # Tier 1: Local cache (prefer highest version folder)

        reshade_cache = self.cache_dir / "reshade"

        if reshade_cache.exists():

            for f in sorted(reshade_cache.rglob("ReShade64.dll"), reverse=True):

                if f.is_file() and f.stat().st_size > 4 * 1024 * 1024:

                    return str(f)



        # Tier 2: Embedded components

        emb = self._find_embedded_dir()

        if emb and emb.exists():

            for ef in sorted(emb.rglob("ReShade64.dll"), reverse=True):

                if ef.is_file() and ef.stat().st_size > 4 * 1024 * 1024:

                    dest = self.cache_dir / "reshade" / "6.9.1" / "ReShade64.dll"

                    try:

                        dest.parent.mkdir(parents=True, exist_ok=True)

                        shutil.copy2(ef, dest)

                        return str(dest)

                    except Exception:

                        return str(ef)



        # Tier 3: System %LocalAppData%\RHI cache

        local_app = os.environ.get("LOCALAPPDATA", "")

        if local_app:

            rhi_candidates = [

                Path(local_app) / "RHI" / "reshade" / "ReShade64.dll",

                Path(local_app) / "RHI" / "reshade-nightly" / "ReShade64.dll",

                Path(local_app) / "RHI" / "reshade-normal" / "ReShade64.dll",

            ]

            for cand in rhi_candidates:

                if cand.exists() and cand.stat().st_size > 4 * 1024 * 1024:

                    dest = self.cache_dir / "reshade" / "6.9.1" / "ReShade64.dll"

                    try:

                        dest.parent.mkdir(parents=True, exist_ok=True)

                        shutil.copy2(cand, dest)

                        if emb and emb.exists():

                            emb_dest = emb / "reshade" / "6.9.1" / "ReShade64.dll"

                            emb_dest.parent.mkdir(parents=True, exist_ok=True)

                            shutil.copy2(cand, emb_dest)

                        return str(dest)

                    except Exception:

                        return str(cand)



        return None



