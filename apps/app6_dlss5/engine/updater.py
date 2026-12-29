# -*- coding: utf-8 -*-
"""
DLSS 5 Neural Reconstruction Plugin & Runtime Model Online Updater.
====================================================================
Brings multi-channel online upgrade, version switching, SHA-256 provenance
deduplication, and local PE addon/runtime import to app6_dlss5:

  - MODE_A (shortfuse): RankFTW/rhi-repo (renodx-dlss-SF-*) + built-in SF PLUS 4.2.0
  - MODE_B (lecram):    zexprokk/zexpro-addons (lecram-v*) + built-in DLSS5 NR v15.6.84
  - MODE_C (uplift):    ghostinthecamera/GITC-Uplift (v*) + built-in GITC Uplift 2.1.0
  - NR_RTX50 (dlssnr):  RankFTW/rhi-repo (dlssnr-*-nvidia) + built-in 310.9.16 runtimes

All downloaded / imported artifacts are isolated inside
`%APPDATA%/ToolboxMaster/cache/app6_dlss5/` and never overwrite `assets/`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from common.addon_updater_core import (
    CANCELLED_ERROR_MSG,
    calculate_sha256,
    call_with_optional_cancel,
    download_file_resilient,
    extract_version_from_tag,
    fetch_github_releases,
    get_pe_file_version,
    inspect_local_pe_addon,
    is_newer_version,
    parse_version_key,
)
from common.config_manager import get_app_cache_dir

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

DLSS5_CHANNEL_SPECS: Dict[str, Dict[str, Any]] = {
    "MODE_A": {
        "key": "MODE_A",
        "title": "模式 A · ShortFuse / SF PLUS 底座",
        "repo": "RankFTW/rhi-repo",
        "tag_prefix": "renodx-dlss-SF-",
        "builtin_version": "4.2.0 (SF PLUS)",
        "builtin_tag": "builtin",
        "asset_kind": "zip_addon",
    },
    "MODE_B": {
        "key": "MODE_B",
        "title": "模式 B · Lecram (DLSS5 NR) 底座",
        "repo": "zexprokk/zexpro-addons",
        "tag_prefix": "lecram-v",
        "builtin_version": "15.6.84",
        "builtin_tag": "builtin",
        "asset_kind": "addon64",
    },
    "MODE_C": {
        "key": "MODE_C",
        "title": "模式 C · GITC Uplift 全 API 底座",
        "repo": "ghostinthecamera/GITC-Uplift",
        "tag_prefix": None,
        "builtin_version": "2.1.0",
        "builtin_tag": "builtin",
        "asset_kind": "zip_uplift",
    },
    "NR_RTX50": {
        "key": "NR_RTX50",
        "title": "RTX 50 神经重构运行库 (nvngx_dlssnr.dll)",
        "repo": "RankFTW/rhi-repo",
        "tag_prefix": "dlssnr-",
        "builtin_version": "310.9.16",
        "builtin_tag": "builtin",
        "asset_kind": "zip_nr",
    },
    "NR_RTX20_30_40": {
        "key": "NR_RTX20_30_40",
        "title": "RTX 20/30/40 社区重构运行库 (nvngx_dlssnr.dll)",
        "repo": "RankFTW/rhi-repo",
        "tag_prefix": "dlssnr-",
        "builtin_version": "310.9.16",
        "builtin_tag": "builtin",
        "asset_kind": "zip_nr",
    },
}


class DLSS5ModelUpdater:
    """Manages cached versions, online upgrades, and local imports for app6_dlss5."""

    def __init__(self, cache_dir: Optional[str | Path] = None):
        if cache_dir is not None:
            self.cache_dir = Path(cache_dir)
        else:
            self.cache_dir = get_app_cache_dir("app6_dlss5")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.registry_file = self.cache_dir / "versions.json"
        self._ensure_registry()

    def _default_registry(self) -> Dict[str, Any]:
        return {
            ch: {"active_tag": "builtin", "cached_versions": {}}
            for ch in DLSS5_CHANNEL_SPECS
        }

    def _ensure_registry(self):
        if not self.registry_file.exists():
            self.save_registry(self._default_registry())

    def load_registry(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.registry_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for ch in DLSS5_CHANNEL_SPECS:
                    data.setdefault(ch, {"active_tag": "builtin", "cached_versions": {}})
                return data
        except Exception:
            pass
        return self._default_registry()

    def save_registry(self, data: Dict[str, Any]):
        self.registry_file.parent.mkdir(parents=True, exist_ok=True)
        self.registry_file.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _builtin_info(self, channel: str) -> Optional[Dict[str, Any]]:
        """Inspect built-in bundled assets for `channel`."""
        if channel == "MODE_A":
            p = ASSETS_DIR / "renodx-dlss.addon64"
            if p.exists():
                return {
                    "tag": "builtin",
                    "version": "4.2.0",
                    "label": "SF PLUS 4.2.0 (随包内置)",
                    "file": p.name,
                    "path": str(p),
                    "dir": str(ASSETS_DIR),
                    "layout": "sf_plus",
                    "builtin": True,
                }
        elif channel == "MODE_B":
            p = ASSETS_DIR / "lecram_v151" / "dlss5-nr.addon64"
            if p.exists():
                return {
                    "tag": "builtin",
                    "version": "15.6.84",
                    "label": "DLSS5 NR v15.6.84 (随包内置)",
                    "file": p.name,
                    "path": str(p),
                    "dir": str(p.parent),
                    "sha256": calculate_sha256(p),
                    "layout": "dlss5_nr_host",
                    "builtin": True,
                }
        elif channel == "MODE_C":
            p = ASSETS_DIR / "gitc_uplift" / "gitc-uplift.addon64"
            if p.exists():
                return {
                    "tag": "builtin",
                    "version": "2.1.0",
                    "label": "GITC Uplift 2.1.0 (随包内置)",
                    "file": p.name,
                    "path": str(p),
                    "dir": str(p.parent),
                    "sha256": calculate_sha256(p),
                    "layout": "gitc_uplift",
                    "builtin": True,
                }
        elif channel == "NR_RTX50":
            p = ASSETS_DIR / "runtimes" / "nvngx_dlssnr_rtx50.dll"
            if p.exists():
                ver = get_pe_file_version(p) or "310.9.16"
                return {
                    "tag": "builtin",
                    "version": ver,
                    "label": f"NVIDIA RTX 50 ({ver} · 随包内置)",
                    "file": p.name,
                    "path": str(p),
                    "dir": str(p.parent),
                    "sha256": calculate_sha256(p),
                    "builtin": True,
                }
        elif channel == "NR_RTX20_30_40":
            p = ASSETS_DIR / "runtimes" / "nvngx_dlssnr_rtx20_30_40.dll"
            if p.exists():
                ver = get_pe_file_version(p) or "310.9.16"
                return {
                    "tag": "builtin",
                    "version": ver,
                    "label": f"RTX 20/30/40 社区版 ({ver} · 随包内置)",
                    "file": p.name,
                    "path": str(p),
                    "dir": str(p.parent),
                    "sha256": calculate_sha256(p),
                    "builtin": True,
                }
        return None

    def get_local_versions(self, channel: str) -> Dict[str, Any]:
        """Return active_tag, active_version, and all local (builtin + cached) versions."""
        reg = self.load_registry()
        ch_reg = reg.get(channel, {"active_tag": "builtin", "cached_versions": {}})
        active_tag = ch_reg.get("active_tag") or "builtin"
        cached = ch_reg.get("cached_versions", {})

        items: List[Dict[str, Any]] = []
        b_info = self._builtin_info(channel)
        if b_info:
            b_info["is_active"] = (active_tag == "builtin")
            items.append(b_info)

        cached_items: List[Dict[str, Any]] = []
        for tag, info in cached.items():
            p = info.get("path") or ""
            if p and os.path.exists(p):
                cached_items.append({
                    "tag": tag,
                    "version": info.get("version") or extract_version_from_tag(tag),
                    "label": info.get("label") or f"{tag} ({info.get('file', '')})",
                    "file": info.get("file", ""),
                    "path": p,
                    "dir": info.get("dir") or os.path.dirname(p),
                    "sha256": info.get("sha256", ""),
                    "layout": info.get("layout", ""),
                    "builtin": False,
                    "is_active": (active_tag == tag),
                })

        cached_items.sort(key=lambda x: parse_version_key(x["version"]), reverse=True)
        items.extend(cached_items)

        # Resolve active item safely (fallback to builtin, else first cached item for Lite edition)
        active_item = next((it for it in items if it.get("is_active")), None)
        if active_item is None:
            if b_info is not None:
                b_info["is_active"] = True
                active_tag = "builtin"
                active_item = b_info
            elif cached_items:
                cached_items[0]["is_active"] = True
                active_tag = cached_items[0]["tag"]
                active_item = cached_items[0]
            else:
                active_tag = ""

        return {
            "active_tag": active_tag,
            "active_version": active_item.get("version", "") if active_item else "",
            "active_item": active_item,
            "versions": items,
        }

    def get_active_override(self, channel: str) -> Optional[Dict[str, Any]]:
        """Return active cached item when user switched away from builtin (or on Lite edition without builtin)."""
        data = self.get_local_versions(channel)
        item = data.get("active_item")
        if item and not item.get("builtin", False):
            return item
        return None

    def set_active_version(self, channel: str, tag: str) -> Tuple[bool, str]:
        """Switch active version for `channel` ('builtin' or a cached tag)."""
        reg = self.load_registry()
        ch_reg = reg.setdefault(channel, {"active_tag": "builtin", "cached_versions": {}})
        if tag == "builtin":
            ch_reg["active_tag"] = "builtin"
            self.save_registry(reg)
            return True, f"已切换 {DLSS5_CHANNEL_SPECS[channel]['title']} 为随包内置版本"

        info = ch_reg.get("cached_versions", {}).get(tag)
        if not info or not info.get("path") or not os.path.exists(info["path"]):
            return False, f"本地缓存中未找到版本 {tag}"
        ch_reg["active_tag"] = tag
        self.save_registry(reg)
        return True, f"已切换 {DLSS5_CHANNEL_SPECS[channel]['title']} 为 {tag}"

    def _pick_release_asset(self, channel: str, assets: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for a in assets:
            name = a.get("name", "").lower()
            if channel == "MODE_A":
                if name.endswith(".zip") or re.match(r"^renodx-dlss.*\.addon64$", name):
                    return a
            elif channel == "MODE_B":
                if name.endswith(".addon64") or (name.endswith(".zip") and "lecram" in name):
                    return a
            elif channel == "MODE_C":
                if re.match(r"^gitc-uplift-.*\.zip$", name) or name.endswith(".addon64"):
                    return a
            elif channel in ("NR_RTX50", "NR_RTX20_30_40"):
                if name.endswith(".zip") or name.endswith(".dll"):
                    return a
        return assets[0] if assets else None

    def fetch_available_releases(
        self,
        channel: str,
        mirror_prefix: Optional[str] = None,
        max_results: int = 12,
    ) -> Tuple[bool, List[Dict[str, Any]], str]:
        """Query GitHub releases (API + Atom/HTML fallback) for `channel`."""
        spec = DLSS5_CHANNEL_SPECS.get(channel)
        if not spec or not spec.get("repo"):
            return False, [], "该通道仅支持本地导入"

        ok, rels, err = fetch_github_releases(
            repo=spec["repo"],
            tag_prefix=spec.get("tag_prefix"),
            mirror_prefix=mirror_prefix,
            per_page=30,
            max_results=max_results,
        )
        if not ok:
            return False, [], err

        local_data = self.get_local_versions(channel)
        local_items = local_data["versions"]
        has_local = bool(local_items)
        local_tags = {it["tag"] for it in local_items}
        local_shas = {it.get("sha256", "").lower() for it in local_items if it.get("sha256")}
        active_ver = (local_data.get("active_version") or "") if has_local else ""

        enriched: List[Dict[str, Any]] = []
        for r in rels:
            tag = r.get("tag_name", "")
            # Split RankFTW/rhi-repo dlssnr-* tags strictly by GPU architecture:
            #   - dlssnr-*-nvidia  -> RTX 50 official NVIDIA runtime
            #   - dlssnr-* (other) -> RTX 20/30/40 community runtime
            if channel == "NR_RTX50" and not tag.lower().endswith("-nvidia"):
                continue
            if channel == "NR_RTX20_30_40" and tag.lower().endswith("-nvidia"):
                continue
            ver = r.get("version") or extract_version_from_tag(tag, spec.get("tag_prefix"))
            asset = self._pick_release_asset(channel, r.get("assets", []))
            if not asset:
                continue
            sha = (asset.get("sha256") or "").lower()
            same_sha = bool(sha and sha in local_shas)
            is_cached = (tag in local_tags) or same_sha
            # Avoid false update when local version is newer (e.g. builtin vs older dev)
            # or when ShortFuse SHA matches local file; on Lite edition (no local model), always mark downloadable.
            newer = (not has_local) or ((not same_sha) and is_newer_version(ver, active_ver))
            if channel == "MODE_A" and has_local and local_data["active_tag"] == "builtin":
                # Built-in is SF PLUS 4.2.0; standard ShortFuse tags use YY.MMDD.build
                # Only treat as newer if its date > 26.1025.0409 or user explicitly inspects list
                newer = (not same_sha) and is_newer_version(ver, "26.1025.0409")

            enriched.append({
                "tag_name": tag,
                "version": ver,
                "published_at": r.get("published_at", ""),
                "body": r.get("body", ""),
                "asset": asset,
                "file": asset.get("name", ""),
                "size": int(asset.get("size") or 0),
                "sha256": sha,
                "url": asset.get("browser_download_url", ""),
                "is_cached": is_cached,
                "is_newer": newer,
                "same_sha": same_sha,
                "warning": "",
            })

        enriched.sort(key=lambda x: parse_version_key(x["version"]), reverse=True)
        return True, enriched, ""

    def download_and_activate(
        self,
        channel: str,
        release_item: Dict[str, Any],
        mirror_prefix: Optional[str] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Tuple[bool, str]:
        """Download selected release for `channel`, extract if needed, verify & activate."""
        if cancel_check and cancel_check():
            return False, CANCELLED_ERROR_MSG
        spec = DLSS5_CHANNEL_SPECS.get(channel)
        if not spec:
            return False, f"未知通道: {channel}"

        tag = release_item.get("tag_name") or "unknown"
        ver = release_item.get("version") or extract_version_from_tag(tag, spec.get("tag_prefix"))
        url = release_item.get("url") or release_item.get("asset", {}).get("browser_download_url", "")
        asset_name = release_item.get("file") or release_item.get("asset", {}).get("name", "download.bin")
        expected_sha = (release_item.get("sha256") or "").lower()

        if not url:
            return False, "发布资产缺少下载地址"

        dest_dir = self.cache_dir / channel.lower() / tag
        dest_dir.mkdir(parents=True, exist_ok=True)
        temp_dl = dest_dir / asset_name

        ok, err = call_with_optional_cancel(
            download_file_resilient,
            url=url,
            dest_path=temp_dl,
            mirror_prefix=mirror_prefix,
            expected_sha256=expected_sha,
            timeout=60,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )
        if cancel_check and cancel_check():
            temp_dl.unlink(missing_ok=True)
            return False, CANCELLED_ERROR_MSG
        if not ok:
            return False, f"下载失败: {err}"

        final_file: Optional[Path] = None
        layout = ""

        try:
            if asset_name.lower().endswith(".zip"):
                with zipfile.ZipFile(temp_dl, "r") as zf:
                    zf.extractall(dest_dir)
                try:
                    temp_dl.unlink(missing_ok=True)
                except Exception:
                    pass

                if channel == "MODE_A":
                    cands = [p for p in dest_dir.rglob("*.addon64") if "panel" not in p.name.lower()]
                    if not cands:
                        return False, "压缩包内未找到 renodx-dlss*.addon64"
                    final_file = dest_dir / "renodx-dlss.addon64"
                    if cands[0] != final_file:
                        shutil.copy2(cands[0], final_file)
                    layout = "shortfuse_standalone"
                elif channel == "MODE_B":
                    cands = list(dest_dir.rglob("*.addon64"))
                    if not cands:
                        return False, "压缩包内未找到 .addon64 插件"
                    final_file = cands[0]
                    layout = "dlss5_nr_host" if (final_file.parent / "dlss5-nr-host").is_dir() else "lecram_addon"
                elif channel == "MODE_C":
                    cands = list(dest_dir.rglob("gitc-uplift*.addon64"))
                    if not cands:
                        return False, "压缩包内未找到 gitc-uplift.addon64"
                    src_addon = cands[0]
                    src_root = src_addon.parent
                    # Normalize canonical filenames in dest_dir
                    final_file = dest_dir / "gitc-uplift.addon64"
                    if src_addon != final_file:
                        shutil.copy2(src_addon, final_file)
                    for p32 in src_root.glob("gitc-uplift*.addon32"):
                        shutil.copy2(p32, dest_dir / "gitc-uplift.addon32")
                        break
                    for ph in src_root.glob("gitc-uplift*helper64*.exe"):
                        shutil.copy2(ph, dest_dir / "gitc-uplift-helper64.exe")
                        break
                    sh_dir = src_root / "Shaders"
                    if sh_dir.is_dir():
                        dst_sh = dest_dir / "Shaders"
                        if dst_sh != sh_dir:
                            shutil.copytree(sh_dir, dst_sh, dirs_exist_ok=True)
                    layout = "gitc_uplift"
                elif channel in ("NR_RTX50", "NR_RTX20_30_40"):
                    cands = list(dest_dir.rglob("nvngx_dlssnr*.dll"))
                    if not cands:
                        return False, "压缩包内未找到 nvngx_dlssnr.dll"
                    target_name = "nvngx_dlssnr_rtx50.dll" if channel == "NR_RTX50" else "nvngx_dlssnr_rtx20_30_40.dll"
                    final_file = dest_dir / target_name
                    if cands[0] != final_file:
                        shutil.copy2(cands[0], final_file)
                    layout = "nr_runtime"
            else:
                final_file = temp_dl
                if channel == "MODE_B":
                    layout = "lecram_addon"
                elif channel == "MODE_A":
                    layout = "shortfuse_standalone"
        except Exception as e:
            return False, f"解压或整理资产失败: {e}"

        if not final_file or not final_file.exists():
            return False, "未在下载产物中找到有效二进制文件"

        sha = calculate_sha256(final_file)
        reg = self.load_registry()
        ch_reg = reg.setdefault(channel, {"active_tag": "builtin", "cached_versions": {}})
        ch_reg["active_tag"] = tag
        ch_reg["cached_versions"][tag] = {
            "version": ver,
            "label": f"{tag} (已下载)",
            "file": final_file.name,
            "path": str(final_file),
            "dir": str(final_file.parent),
            "sha256": sha,
            "layout": layout,
        }
        self.save_registry(reg)
        return True, f"已下载并激活 {spec['title']}: {tag}"

    def import_local_file(
        self,
        file_path: str | Path,
        preferred_channel: Optional[str] = None,
    ) -> Tuple[bool, str, str]:
        """
        Inspect and import a local `.addon64` / `.dll` file into app6_dlss5 cache.
        Returns (ok, resolved_channel, message).
        """
        info = inspect_local_pe_addon(file_path)
        if not info.get("ok"):
            return False, "", info.get("error", "文件校验失败")

        detected = info.get("channel", "unknown")
        # Guard cross-channel mistakes (e.g. importing MFG addon into DLSS 5)
        if detected in ("dashdogy", "mavismmg", "optiscaler"):
            return False, "", "这是多帧生成 (app2_mfg) 的插件文件，请在多帧生成界面中导入。"

        channel_map = {
            "shortfuse": "MODE_A",
            "lecram": "MODE_B",
            "uplift": "MODE_C",
            "dlssnr": preferred_channel if preferred_channel in ("NR_RTX50", "NR_RTX20_30_40") else "NR_RTX50",
        }
        channel = channel_map.get(detected, "")
        if not channel and preferred_channel in DLSS5_CHANNEL_SPECS:
            channel = preferred_channel
        if not channel:
            return False, "", "未能从文件特征中识别所属底座通道（支持 Lecram / ShortFuse / GITC Uplift / nvngx_dlssnr）"

        sha = info["sha256"]
        reg = self.load_registry()
        ch_reg = reg.setdefault(channel, {"active_tag": "builtin", "cached_versions": {}})
        for ex_tag, ex_info in ch_reg.get("cached_versions", {}).items():
            if ex_info.get("sha256", "").lower() == sha and ex_info.get("path") and os.path.exists(ex_info["path"]):
                ch_reg["active_tag"] = ex_tag
                self.save_registry(reg)
                return True, channel, f"本地已有相同文件 ({ex_tag})，已直接激活"

        ver = info["version"]
        tag = f"local-{ver}"
        if tag in ch_reg.get("cached_versions", {}):
            tag = f"local-{ver}-{sha[:6]}"

        dest_dir = self.cache_dir / channel.lower() / tag
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_file = dest_dir / info["file"]
        shutil.copy2(file_path, dest_file)

        layout = {
            "MODE_A": "shortfuse_standalone",
            "MODE_B": "lecram_addon",
            "MODE_C": "gitc_uplift",
            "NR_RTX50": "nr_runtime",
            "NR_RTX20_30_40": "nr_runtime",
        }.get(channel, "")

        ch_reg["active_tag"] = tag
        ch_reg["cached_versions"][tag] = {
            "version": ver,
            "label": f"{tag} (本地导入 · {info['file']})",
            "file": info["file"],
            "path": str(dest_file),
            "dir": str(dest_dir),
            "sha256": sha,
            "layout": layout,
        }
        self.save_registry(reg)
        return True, channel, f"已导入并激活 [{DLSS5_CHANNEL_SPECS[channel]['title']}]: {tag}"

    def clear_downloaded_cache(self) -> Tuple[bool, str]:
        """Clear all downloaded/imported versions and reset all channels to builtin."""
        try:
            for item in self.cache_dir.iterdir():
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                elif item.is_file() and item.name != "versions.json":
                    item.unlink(missing_ok=True)
            self.save_registry(self._default_registry())
            return True, "已清理全部在线下载/导入缓存，并恢复使用整合包内置版本。"
        except Exception as e:
            return False, f"清理缓存失败: {e}"


# =========================================================================
# Lecram Built-in Frame Generation Runtime Manager (%LOCALAPPDATA%\DLSS5-NR\runtime)
# =========================================================================

LECRAM_STREAMLINE_DLLS = (
    "sl.interposer.dll",
    "sl.common.dll",
    "sl.dlss_g.dll",
    "sl.reflex.dll",
    "sl.pcl.dll",
    "nvngx_dlssg.dll",
)


def get_lecram_runtime_root() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "DLSS5-NR" / "runtime"


def seed_lecram_xefg_libs(runtime_root: Optional[Path] = None) -> List[str]:
    """Copy Intel XeFG libraries (libxess_fg.dll / libxell.dll) from bundled OptiScaler if missing."""
    rt = runtime_root or get_lecram_runtime_root()
    rt.mkdir(parents=True, exist_ok=True)
    opti_emb = Path(__file__).resolve().parent.parent.parent / "app2_mfg" / "embedded_components" / "optiscaler"
    cand_optis = sorted(opti_emb.glob("*/OptiScaler"), reverse=True) if opti_emb.is_dir() else []
    opti_src = cand_optis[0] if cand_optis else (opti_emb / "nightly-20261229" / "OptiScaler")
    copied: List[str] = []
    if opti_src.is_dir():
        for name in ("libxess_fg.dll", "libxell.dll"):
            src = opti_src / name
            dst = rt / name
            if src.is_file() and not dst.exists():
                try:
                    shutil.copy2(src, dst)
                    copied.append(name)
                except Exception:
                    pass
    return copied


def check_lecram_fg_runtime_status(runtime_root: Optional[Path] = None) -> Dict[str, Any]:
    """Check whether %LOCALAPPDATA%\\DLSS5-NR\\runtime contains Streamline + DLSS-G + DLSS files."""
    rt = runtime_root or get_lecram_runtime_root()
    sl_base = rt / "streamline"
    dlss_base = rt / "dlss"

    matched_sl_dir: Optional[Path] = None
    best_missing = list(LECRAM_STREAMLINE_DLLS)

    if sl_base.is_dir():
        for sub in sorted(sl_base.iterdir(), reverse=True):
            if not sub.is_dir():
                continue
            missing = [f for f in LECRAM_STREAMLINE_DLLS if not (sub / f).is_file()]
            if len(missing) < len(best_missing) or matched_sl_dir is None:
                matched_sl_dir = sub
                best_missing = missing
            if not missing:
                break

    has_dlss = False
    if dlss_base.is_dir():
        for sub in dlss_base.iterdir():
            if sub.is_dir() and (sub / "nvngx_dlss.dll").is_file():
                has_dlss = True
                break
    # Also check NVIDIA driver NGX store
    if not has_dlss:
        ngx_store = Path(r"C:\ProgramData\NVIDIA\NGX\models")
        if ngx_store.is_dir() and any(ngx_store.rglob("*dlss*")):
            has_dlss = True

    has_xefg = (rt / "libxess_fg.dll").is_file() and (rt / "libxell.dll").is_file()
    ready = (len(best_missing) == 0) and has_dlss
    return {
        "ready": ready,
        "runtime_root": str(rt),
        "streamline_dir": str(matched_sl_dir) if matched_sl_dir else str(sl_base / "2.14.16"),
        "missing_streamline": best_missing,
        "has_dlss": has_dlss,
        "has_xefg": has_xefg,
    }


def ensure_lecram_fg_runtime(
    mirror_prefix: Optional[str] = None,
    runtime_root: Optional[Path] = None,
    progress_cb: Optional[Callable[[str, int, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """
    Download and install Streamline 2.14.16, nvngx_dlssg 310.9.16, and nvngx_dlss 310.9.16
    from RankFTW/rhi-repo into %LOCALAPPDATA%\\DLSS5-NR\\runtime so Lecram's built-in FG works.
    """
    if cancel_check and cancel_check():
        return False, CANCELLED_ERROR_MSG
    rt = runtime_root or get_lecram_runtime_root()
    rt.mkdir(parents=True, exist_ok=True)
    seed_lecram_xefg_libs(rt)

    status = check_lecram_fg_runtime_status(rt)
    if status["ready"]:
        return True, "Lecram 内置多帧生成运行库 (Streamline 2.14.16 + DLSS-G + DLSS) 已完整就绪！"

    sl_dir = rt / "streamline" / "2.14.16"
    sl_dir.mkdir(parents=True, exist_ok=True)
    dlss_dir = rt / "dlss" / "310.9.16"
    dlss_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = get_app_cache_dir("app6_dlss5") / "lecram_fg_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    tasks: List[Tuple[str, str, Path, List[str]]] = []
    if any(f in status["missing_streamline"] for f in ("sl.interposer.dll", "sl.common.dll", "sl.dlss_g.dll", "sl.reflex.dll", "sl.pcl.dll")):
        tasks.append((
            "Streamline 2.14.16",
            "https://github.com/RankFTW/rhi-repo/releases/download/streamline-2.14.16.0-v2/streamline_2.14.16.0-v2.zip",
            sl_dir,
            ["sl.interposer.dll", "sl.common.dll", "sl.dlss_g.dll", "sl.reflex.dll", "sl.pcl.dll"],
        ))
    if "nvngx_dlssg.dll" in status["missing_streamline"]:
        tasks.append((
            "DLSS-G 310.9.16",
            "https://github.com/RankFTW/rhi-repo/releases/download/dlssg-310.9.16/nvngx_dlssg_310.9.16.zip",
            sl_dir,
            ["nvngx_dlssg.dll"],
        ))
    if not (dlss_dir / "nvngx_dlss.dll").is_file() and not status["has_dlss"]:
        tasks.append((
            "DLSS SR 310.9.16",
            "https://github.com/RankFTW/rhi-repo/releases/download/dlss-310.9.16/nvngx_dlss_310.9.16.zip",
            dlss_dir,
            ["nvngx_dlss.dll"],
        ))

    for label, url, target_dir, wanted_names in tasks:
        if cancel_check and cancel_check():
            return False, CANCELLED_ERROR_MSG
        zip_path = tmp_dir / Path(url).name
        def _cb(dl: int, total: int, lbl: str = label):
            if progress_cb:
                progress_cb(lbl, dl, total)
        ok, err = call_with_optional_cancel(
            download_file_resilient,
            url, zip_path, mirror_prefix=mirror_prefix, timeout=60, progress_cb=_cb, cancel_check=cancel_check,
        )
        if cancel_check and cancel_check():
            zip_path.unlink(missing_ok=True)
            return False, CANCELLED_ERROR_MSG
        if not ok:
            return False, f"下载 {label} 失败: {err}"
        try:
            extract_dir = tmp_dir / f"ext_{zip_path.stem}"
            if extract_dir.exists():
                shutil.rmtree(extract_dir, ignore_errors=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)
            wanted_lower = {w.lower(): w for w in wanted_names}
            for f in extract_dir.rglob("*.dll"):
                low = f.name.lower()
                if low in wanted_lower:
                    shutil.copy2(f, target_dir / wanted_lower[low])
            shutil.rmtree(extract_dir, ignore_errors=True)
            zip_path.unlink(missing_ok=True)
        except Exception as e:
            return False, f"解压 {label} 失败: {e}"

    final_status = check_lecram_fg_runtime_status(rt)
    if final_status["ready"]:
        return True, f"已成功部署 Lecram 内置多帧生成运行库至:\n{rt}"
    return False, f"运行库仍缺少文件: {', '.join(final_status['missing_streamline'])}"
