# -*- coding: utf-8 -*-
"""
Game-Specific Compatibility Patches, REFramework Installer & ACE Proxy Signer.
==============================================================================
Implements the optional patches & engine compatibility tools for app6_dlss5:
1. REFramework one-click installer/uninstaller for 20+ Capcom RE Engine games
   (auto-detects game by exe/re_chunk_*.pak, caches per-game dinput8.dll from
   praydog/REFramework v1.5.9.1 or REFramework-nightly with mirror support).
2. GTA5 Enhanced ReShade red-text / read-only INI fix (`xinput1_4.dll` + `DirectStorageFix.asi`).
3. Forza Horizon 6 ReShade crash fix (`version.dll` + `version_rne.dll`).
4. Anti-cheat (ACE / Azur Promilia etc.) local Authenticode proxy DLL signer & restorer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from common.addon_updater_core import CANCELLED_ERROR_MSG, calculate_sha256, call_with_optional_cancel, download_file_resilient
from common.config_manager import get_app_cache_dir

PATCHES_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / "patches"

# ---------------------------------------------------------------------------
# 1. Capcom REFramework Catalog (20+ RE Engine Games)
# ---------------------------------------------------------------------------
REFRAMEWORK_STABLE_TAG = "v1.5.9.1"

REFRAMEWORK_GAMES: List[Dict[str, Any]] = [
    {"id": "MHWILDS", "name": "怪物猎人：荒野 (Monster Hunter Wilds)", "exes": ["monsterhunterwilds.exe"], "zip": "MHWILDS.zip"},
    {"id": "MHRISE", "name": "怪物猎人：崛起 (Monster Hunter Rise)", "exes": ["monsterhunterrise.exe"], "zip": "MHRISE.zip"},
    {"id": "DD2", "name": "龙之信条 2 (Dragon's Dogma 2)", "exes": ["dd2.exe"], "zip": "DD2.zip"},
    {"id": "RE4", "name": "生化危机 4 重制版 (Resident Evil 4)", "exes": ["re4.exe", "bio4.exe"], "zip": "RE4.zip"},
    {"id": "RE2", "name": "生化危机 2 重制版 DX12 (Resident Evil 2)", "exes": ["re2.exe", "bio2.exe"], "zip": "RE2.zip"},
    {"id": "RE2_TDB66", "name": "生化危机 2 重制版 DX11 旧版 (RE2 TDB66)", "exes": [], "zip": "RE2_TDB66.zip"},
    {"id": "RE3", "name": "生化危机 3 重制版 DX12 (Resident Evil 3)", "exes": ["re3.exe", "bio3.exe"], "zip": "RE3.zip"},
    {"id": "RE3_TDB67", "name": "生化危机 3 重制版 DX11 旧版 (RE3 TDB67)", "exes": [], "zip": "RE3_TDB67.zip"},
    {"id": "RE8", "name": "生化危机 8：村庄 (Resident Evil Village)", "exes": ["re8.exe", "bio8.exe"], "zip": "RE8.zip"},
    {"id": "RE7", "name": "生化危机 7 DX12 (Resident Evil 7)", "exes": ["re7.exe", "bio7.exe"], "zip": "RE7.zip"},
    {"id": "RE7_TDB49", "name": "生化危机 7 DX11 旧版 (RE7 TDB49)", "exes": [], "zip": "RE7_TDB49.zip"},
    {"id": "DMC5", "name": "鬼泣 5 (Devil May Cry 5)", "exes": ["devilmaycry5.exe"], "zip": "DMC5.zip"},
    {"id": "SF6", "name": "街头霸王 6 (Street Fighter 6)", "exes": ["streetfighter6.exe"], "zip": "SF6.zip"},
    {"id": "RE9", "name": "生化危机：安魂曲 (Resident Evil Requiem)", "exes": ["re9.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "MHST3", "name": "怪物猎人物语 3 (MH Stories 3)", "exes": ["mhst3.exe", "monsterhunterstories3.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "PRAGMATA", "name": "虚实万象 (PRAGMATA)", "exes": ["pragmata.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "ONIMUSHA2", "name": "鬼武者 2 高清复刻 (Onimusha 2)", "exes": ["onimusha2.exe", "onimusha2hd.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "ONIMUSHAWOTS", "name": "鬼武者：剑之道 (Onimusha WOTS)", "exes": ["onimushawots.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "DRDR", "name": "丧尸围城 豪华复刻版 (DRDR)", "exes": ["drdr.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "KUNITSU", "name": "祇：女神之路 (Kunitsu-Gami)", "exes": ["kunitsugami.exe", "kunitsu-gami.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "APOLLO", "name": "逆转裁判 456 王泥喜精选集 (Apollo Justice)", "exes": ["apollojustice.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "EXOPRIMAL", "name": "原始袭变 (Exoprimal)", "exes": ["exoprimal.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "GHOSTTRICK", "name": "幽灵诡计 (Ghost Trick)", "exes": ["ghosttrick.exe"], "zip": "REFramework.zip", "nightly": True},
    {"id": "GNG", "name": "经典回归 魔界村 (GnG Resurrection)", "exes": ["gng.exe"], "zip": "REFramework.zip", "nightly": True},
]

REFRAMEWORK_UNSUPPORTED_EXES = {"reverse.exe", "re_verse.exe", "capcomarcadestadium.exe", "capcomarcade2ndstadium.exe"}


def looks_like_re_engine(target_dir: str | Path) -> bool:
    """True when `target_dir` contains RE Engine pak chunks (`re_chunk_*.pak`)."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False
    try:
        for p in td.iterdir():
            if p.is_file() and re.match(r"^re_chunk_\d+\.pak$", p.name, re.I):
                return True
    except Exception:
        pass
    return False


def detect_re_engine_game(target_dir: str | Path, exe_name: str = "") -> Dict[str, Any]:
    """Identify RE Engine title from exe name and folder structure."""
    td = Path(target_dir) if target_dir else None
    exe_low = os.path.basename(exe_name).lower() if exe_name else ""
    if not exe_low and td and td.is_dir():
        exes = [p.name.lower() for p in td.glob("*.exe")]
        if exes:
            exe_low = exes[0]

    if exe_low in REFRAMEWORK_UNSUPPORTED_EXES:
        return {"is_re_engine": True, "supported": False, "game_id": None, "game_name": exe_low}

    for g in REFRAMEWORK_GAMES:
        if exe_low and exe_low in g["exes"]:
            return {"is_re_engine": True, "supported": True, "game_id": g["id"], "game_name": g["name"]}

    if td and looks_like_re_engine(td):
        return {"is_re_engine": True, "supported": True, "game_id": None, "game_name": ""}
    return {"is_re_engine": False, "supported": False, "game_id": None, "game_name": ""}


def _is_reframework_dll(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size < 1024 * 1024:
            return False
        with open(path, "rb") as f:
            head = f.read(min(path.stat().st_size, 16 * 1024 * 1024))
        return b"REFramework" in head or b"reframework" in head
    except Exception:
        return False


def get_reframework_status(target_dir: str | Path) -> Dict[str, Any]:
    """Check whether REFramework (`dinput8.dll`) is installed in `target_dir`."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return {"installed": False, "game_id": None, "has_backup": False}

    manifest_f = td / ".dm_refw_manifest.json"
    manifest: Dict[str, Any] = {}
    if manifest_f.is_file():
        try:
            manifest = json.loads(manifest_f.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    dinp = td / "dinput8.dll"
    is_ref = dinp.is_file() and _is_reframework_dll(dinp)
    return {
        "installed": bool(is_ref),
        "game_id": manifest.get("game_id"),
        "game_name": manifest.get("game_name", ""),
        "has_backup": bool(manifest.get("backup_dinput8")),
    }


def _resolve_reframework_cache_dll(game_id: str) -> Optional[Path]:
    """Check bundled assets or AppData cache for a pre-fetched REFramework `dinput8.dll`."""
    bundled = Path(__file__).resolve().parent.parent / "assets" / "reframework" / "stable" / game_id / "dinput8.dll"
    if bundled.is_file():
        return bundled
    cached = get_app_cache_dir("app6_dlss5") / "reframework" / game_id / "dinput8.dll"
    if cached.is_file():
        return cached
    return None


def install_reframework(
    target_dir: str | Path,
    game_id: str,
    mirror_prefix: Optional[str] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """Install REFramework (`dinput8.dll`) for `game_id` into `target_dir` with backup."""
    if cancel_check and cancel_check():
        return False, CANCELLED_ERROR_MSG
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, "目标游戏目录不存在"

    spec = next((g for g in REFRAMEWORK_GAMES if g["id"] == game_id), None)
    if not spec:
        return False, f"未知的 RE 引擎游戏 ID: {game_id}"

    src_dll = _resolve_reframework_cache_dll(game_id)
    if src_dll is None:
        cache_dir = get_app_cache_dir("app6_dlss5") / "reframework" / game_id
        cache_dir.mkdir(parents=True, exist_ok=True)
        zip_name = spec["zip"]
        if spec.get("nightly"):
            url = f"https://github.com/praydog/REFramework-nightly/releases/latest/download/{zip_name}"
        else:
            url = f"https://github.com/praydog/REFramework/releases/download/{REFRAMEWORK_STABLE_TAG}/{zip_name}"

        tmp_zip = cache_dir / zip_name
        ok, err = call_with_optional_cancel(
            download_file_resilient,
            url, tmp_zip, mirror_prefix=mirror_prefix, timeout=60, progress_cb=progress_cb, cancel_check=cancel_check,
        )
        if not ok and not (cancel_check and cancel_check()) and spec.get("nightly"):
            # Fallback to nightly API lookup if /latest/download fails
            from common.addon_updater_core import fetch_github_releases
            ok_r, rels, _ = fetch_github_releases("praydog/REFramework-nightly", mirror_prefix=mirror_prefix, max_results=3)
            if ok_r and rels:
                for a in rels[0].get("assets", []):
                    if a.get("name", "").lower() == "reframework.zip":
                        ok, err = call_with_optional_cancel(
                            download_file_resilient,
                            a["browser_download_url"], tmp_zip, mirror_prefix=mirror_prefix, timeout=60,
                            progress_cb=progress_cb, cancel_check=cancel_check,
                        )
                        break
        if cancel_check and cancel_check():
            tmp_zip.unlink(missing_ok=True)
            return False, CANCELLED_ERROR_MSG
        if not ok:
            return False, f"下载 REFramework ({spec['name']}) 失败: {err}"

        try:
            with zipfile.ZipFile(tmp_zip, "r") as zf:
                zf.extractall(cache_dir)
            tmp_zip.unlink(missing_ok=True)
        except Exception as e:
            return False, f"解压 REFramework 压缩包失败: {e}"

        found = next((p for p in cache_dir.rglob("dinput8.dll") if p.is_file()), None)
        if not found:
            return False, "REFramework 压缩包中未找到 dinput8.dll"
        target_cached = cache_dir / "dinput8.dll"
        if found != target_cached:
            shutil.copy2(found, target_cached)
        src_dll = target_cached

    dest_dll = td / "dinput8.dll"
    backup_dir = td / ".dlss5_backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_rel = ""

    if dest_dll.is_file() and not _is_reframework_dll(dest_dll):
        bak_path = backup_dir / "dinput8.dll.refw_orig"
        if not bak_path.exists():
            shutil.copy2(dest_dll, bak_path)
        backup_rel = str(bak_path)

    shutil.copy2(src_dll, dest_dll)
    manifest = {
        "game_id": game_id,
        "game_name": spec["name"],
        "backup_dinput8": backup_rel,
    }
    (td / ".dm_refw_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return True, f"已为 {spec['name']} 安装 REFramework (dinput8.dll)！\n建议先启动游戏确认正常进入，再注入 DLSS 5。"


def uninstall_reframework(target_dir: str | Path) -> Tuple[bool, str]:
    """Remove REFramework `dinput8.dll` and restore backed-up original file if any."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, "目标游戏目录不存在"

    manifest_f = td / ".dm_refw_manifest.json"
    manifest: Dict[str, Any] = {}
    if manifest_f.is_file():
        try:
            manifest = json.loads(manifest_f.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    dest_dll = td / "dinput8.dll"
    if dest_dll.is_file() and (_is_reframework_dll(dest_dll) or manifest):
        try:
            dest_dll.unlink(missing_ok=True)
        except Exception as e:
            return False, f"删除 dinput8.dll 失败（请确认游戏已完全关闭）: {e}"

    bak = manifest.get("backup_dinput8")
    if bak and os.path.isfile(bak):
        shutil.copy2(bak, dest_dll)
        try:
            Path(bak).unlink(missing_ok=True)
        except Exception:
            pass

    manifest_f.unlink(missing_ok=True)
    return True, "已成功卸载 REFramework 并还原游戏目录。"


# ---------------------------------------------------------------------------
# 2. File-Based Game Patches (GTA5 Enhanced Red-Text Fix / FH6 ReShade Crash)
# ---------------------------------------------------------------------------
GAME_PATCH_SPECS: Dict[str, Dict[str, Any]] = {
    "gta5-reshade-redtext": {
        "id": "gta5-reshade-redtext",
        "title": "GTA5 增强版注入后 ReShade 红字补丁",
        "note": "解决游戏不让改 ini、插件报红字、配置存不下来的问题 (xinput1_4.dll + DirectStorageFix.asi)",
        "dir": "gta5-reshade-redtext",
        "files": ["xinput1_4.dll", "DirectStorageFix.asi"],
        "manifest": ".dm_patch_gta5_redtext.json",
    },
    "fh6-reshade-crash": {
        "id": "fh6-reshade-crash",
        "title": "极限竞速：地平线 6 RNE 离线兼容补丁 (非 Steam 正版)",
        "note": "仅用于使用 steamclient64.rne 的离线/RNE 版本；Steam 正版无需安装（安装会劫持 Steam 句柄导致启动闪退）",
        "dir": "fh6-reshade-crash",
        "files": ["version.dll", "version_rne.dll"],
        "manifest": ".dm_patch_fh6_crash.json",
    },
}


def has_rne_steamclient(target_dir: str | Path) -> bool:
    """Return True only when an RNE offline Steam client DLL (`steamclient64.rne`) exists."""
    td = Path(target_dir) if target_dir else None
    if td and (
        (td / "steamclient64.rne").is_file()
        or (td / "Steam" / "steamclient64.rne").is_file()
    ):
        return True
    try:
        import winreg
        for root_key, sub_key, val_name in [
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        ]:
            try:
                with winreg.OpenKey(root_key, sub_key) as key:
                    val, _ = winreg.QueryValueEx(key, val_name)
                    if val and (Path(str(val)) / "steamclient64.rne").is_file():
                        return True
            except OSError:
                continue
    except Exception:
        pass
    return False


def cleanup_auto_fh6_crash_patch(target_dir: str | Path) -> bool:
    """Remove `fh6-reshade-crash` when it was auto-deployed on a genuine Steam FH6 install.

    On genuine Steam FH6 (no `steamclient64.rne`), the RNE `version.dll` hook
    returns fake HKEY `0x1337` on `Software\\Valve\\Steam\\ActiveProcess` and
    crashes `gameoverlayrenderer64.dll` / `steam_api64.dll` inside `rpcrt4.dll`
    within seconds of startup. Only cleans up patches marked `auto_fh6_crash_patch`
    in `.dlss5_manifest.json` so explicit RNE user installs remain untouched.
    """
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False
    if has_rne_steamclient(td):
        return False
    if not (td / ".dm_patch_fh6_crash.json").is_file():
        return False
    manifest_p = td / ".dlss5_manifest.json"
    if not manifest_p.is_file():
        return False
    try:
        mdata = json.loads(manifest_p.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not mdata.get("auto_fh6_crash_patch"):
        return False
    ok, _ = uninstall_file_patch(td, "fh6-reshade-crash")
    if ok:
        try:
            mdata["auto_fh6_crash_patch"] = False
            manifest_p.write_text(json.dumps(mdata, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return ok


def get_file_patch_status(target_dir: str | Path, patch_id: str) -> bool:
    td = Path(target_dir) if target_dir else None
    spec = GAME_PATCH_SPECS.get(patch_id)
    if not td or not td.is_dir() or not spec:
        return False
    if (td / spec["manifest"]).is_file():
        return True
    return all((td / fn).is_file() for fn in spec["files"])


def install_file_patch(target_dir: str | Path, patch_id: str) -> Tuple[bool, str]:
    td = Path(target_dir) if target_dir else None
    spec = GAME_PATCH_SPECS.get(patch_id)
    if not td or not td.is_dir():
        return False, "目标游戏目录不存在"
    if not spec:
        return False, f"未知补丁 ID: {patch_id}"

    src_dir = PATCHES_ASSETS_DIR / spec["dir"]
    for fn in spec["files"]:
        if not (src_dir / fn).is_file():
            return False, f"补丁资产缺失: {src_dir / fn}"

    migrated_slot: Optional[str] = None
    if patch_id == "fh6-reshade-crash":
        try:
            from apps.app2_mfg.core.coexistence import migrate_fg_proxy_off_version_dll
            migrated_slot = migrate_fg_proxy_off_version_dll(td)
        except Exception:
            migrated_slot = None

    backup_dir = td / ".dlss5_backup" / f"patch_{patch_id}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backed_up: Dict[str, str] = {}

    try:
        from apps.app2_mfg.core.state_cleaner import is_injected_proxy_dll
    except Exception:
        def is_injected_proxy_dll(_p: str) -> bool:
            return False

    try:
        for fn in spec["files"]:
            dst = td / fn
            src = src_dir / fn
            if dst.is_file() and calculate_sha256(dst) != calculate_sha256(src):
                if not is_injected_proxy_dll(str(dst)):
                    bak = backup_dir / fn
                    if not bak.exists():
                        shutil.copy2(dst, bak)
                    backed_up[fn] = str(bak)
            shutil.copy2(src, dst)
        (td / spec["manifest"]).write_text(
            json.dumps({"patch_id": patch_id, "backed_up": backed_up}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        if migrated_slot:
            return True, f"已安装【{spec['title']}】！\n检测到多帧生成代理曾占用 version.dll，已自动无缝迁移至 {migrated_slot} 以避免冲突。"
        return True, f"已安装【{spec['title']}】！"
    except Exception as e:
        return False, f"安装补丁失败（请先关闭游戏）: {e}"


def uninstall_file_patch(target_dir: str | Path, patch_id: str) -> Tuple[bool, str]:
    td = Path(target_dir) if target_dir else None
    spec = GAME_PATCH_SPECS.get(patch_id)
    if not td or not td.is_dir():
        return False, "目标游戏目录不存在"
    if not spec:
        return False, f"未知补丁 ID: {patch_id}"

    manifest_f = td / spec["manifest"]
    backed_up: Dict[str, str] = {}
    if manifest_f.is_file():
        try:
            backed_up = json.loads(manifest_f.read_text(encoding="utf-8")).get("backed_up", {})
        except Exception:
            backed_up = {}

    try:
        for fn in spec["files"]:
            dst = td / fn
            if dst.is_file():
                dst.unlink(missing_ok=True)
            bak = backed_up.get(fn)
            if bak and os.path.isfile(bak):
                shutil.copy2(bak, dst)
        manifest_f.unlink(missing_ok=True)
        return True, f"已卸载【{spec['title']}】并还原原始文件。"
    except Exception as e:
        return False, f"卸载补丁失败（请先关闭游戏）: {e}"


# ---------------------------------------------------------------------------
# 3. Anti-Cheat Proxy DLL Digital Signature Patch (ACE / Azur Promilia etc.)
# ---------------------------------------------------------------------------
PROXY_SIGN_CANDIDATES = ("dxgi.dll", "d3d12.dll", "version.dll", "winmm.dll", "dinput8.dll", "ReShade64.dll")
ACE_CERT_SUBJECT = "CN=DM-Toolbox Local Proxy Signer"
ACE_MANIFEST_NAME = ".dm_patch_ace_sign.json"


def _run_ps_script(ps_code: str, timeout: int = 25) -> Tuple[bool, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", encoding="utf-8-sig", delete=False) as tf:
        tf.write(ps_code)
        ps_path = tf.name
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=0x08000000,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        return res.returncode == 0, out or err
    except Exception as e:
        return False, str(e)
    finally:
        try:
            os.unlink(ps_path)
        except Exception:
            pass


def get_ace_sign_status(target_dir: str | Path) -> Dict[str, Any]:
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return {"signed": False, "files": []}
    manifest_f = td / ACE_MANIFEST_NAME
    if manifest_f.is_file():
        try:
            data = json.loads(manifest_f.read_text(encoding="utf-8"))
            return {"signed": bool(data.get("signed_files")), "files": data.get("signed_files", []), "thumbprint": data.get("thumbprint", "")}
        except Exception:
            pass
    return {"signed": False, "files": []}


def sign_proxy_dlls_for_ace(target_dir: str | Path) -> Tuple[bool, str]:
    """
    Create/install a trusted CurrentUser code-signing certificate and apply
    Authenticode SHA256 signatures to proxy DLLs in `target_dir` (for ACE anti-cheat games).
    """
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, "目标游戏目录不存在"

    targets = [td / name for name in PROXY_SIGN_CANDIDATES if (td / name).is_file()]
    if not targets:
        return False, "当前游戏目录未找到可签名的代理 DLL（请先注入 DLSS 5 或多帧生成）。"

    backup_dir = td / ".dlss5_backup" / "unsigned_proxies"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backed_up: Dict[str, str] = {}
    for t in targets:
        bak = backup_dir / t.name
        if not bak.exists():
            shutil.copy2(t, bak)
        backed_up[t.name] = str(bak)

    targets_json = json.dumps([str(t) for t in targets], ensure_ascii=False)
    ps_script = f"""
$ErrorActionPreference = 'Stop'
$subj = '{ACE_CERT_SUBJECT}'
$cert = Get-ChildItem Cert:\\CurrentUser\\My | Where-Object {{ $_.Subject -eq $subj -and $_.HasPrivateKey }} | Sort-Object NotAfter -Descending | Select-Object -First 1
if (-not $cert) {{
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $subj -CertStoreLocation Cert:\\CurrentUser\\My -NotAfter (Get-Date).AddYears(5)
}}
$thumb = $cert.Thumbprint
$inRoot = Get-ChildItem Cert:\\CurrentUser\\Root | Where-Object {{ $_.Thumbprint -eq $thumb }} | Select-Object -First 1
if (-not $inRoot) {{
    $store = New-Object System.Security.Cryptography.X509Certificates.X509Store('Root', 'CurrentUser')
    $store.Open('ReadWrite')
    try {{ $store.Add($cert) }} finally {{ $store.Close() }}
}}
$files = ConvertFrom-Json @'
{targets_json}
'@
$signed = @()
foreach ($f in $files) {{
    $r = Set-AuthenticodeSignature -FilePath $f -Certificate $cert -HashAlgorithm SHA256
    if ($r.Status -ne 'Valid') {{
        throw "签名校验未通过 ($f): $($r.Status)"
    }}
    $signed += (Split-Path $f -Leaf)
}}
@{{ ok = $true; thumb = $thumb; signed = $signed }} | ConvertTo-Json -Compress
"""
    ok, out = _run_ps_script(ps_script, timeout=35)
    if not ok:
        return False, f"代理 DLL 数字签名失败:\n{out}\n\n（若弹出系统根证书安装确认框，请点击「是」允许信任本机自签证书。）"

    try:
        info = json.loads(out.splitlines()[-1])
    except Exception:
        info = {"thumb": "", "signed": [t.name for t in targets]}

    (td / ACE_MANIFEST_NAME).write_text(
        json.dumps(
            {
                "thumbprint": info.get("thumb", ""),
                "signed_files": info.get("signed", [t.name for t in targets]),
                "backed_up": backed_up,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return True, f"已为代理 DLL ({', '.join(info.get('signed', []))}) 补全受信任数字签名！"


def restore_signed_proxy_dlls(target_dir: str | Path, remove_cert: bool = False) -> Tuple[bool, str]:
    """Restore unsigned original proxy DLLs and optionally remove the local signing cert."""
    td = Path(target_dir) if target_dir else None
    if not td or not td.is_dir():
        return False, "目标游戏目录不存在"

    manifest_f = td / ACE_MANIFEST_NAME
    if not manifest_f.is_file():
        return False, "未检测到本补丁的数字签名记录"

    try:
        data = json.loads(manifest_f.read_text(encoding="utf-8"))
    except Exception:
        data = {}

    for fn, bak_path in data.get("backed_up", {}).items():
        if os.path.isfile(bak_path):
            shutil.copy2(bak_path, td / fn)

    thumb = data.get("thumbprint", "")
    if remove_cert and thumb:
        ps_rm = f"""
$thumb = '{thumb}'
foreach ($loc in @('Root', 'My')) {{
    $st = New-Object System.Security.Cryptography.X509Certificates.X509Store($loc, 'CurrentUser')
    $st.Open('ReadWrite')
    try {{
        foreach ($c in @($st.Certificates | Where-Object {{ $_.Thumbprint -eq $thumb }})) {{ $st.Remove($c) }}
    }} finally {{ $st.Close() }}
}}
"""
        _run_ps_script(ps_rm, timeout=20)

    manifest_f.unlink(missing_ok=True)
    return True, "已还原原始未签名代理 DLL。"
