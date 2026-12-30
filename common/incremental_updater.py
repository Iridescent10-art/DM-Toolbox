# -*- coding: utf-8 -*-
"""
DM-Toolbox Incremental Application Updater & Manifest Builder.
==============================================================
Provides:
1. Build-time manifest + split-pack ZIP builder (`build_manifest_and_packs`):
   Partitions `dist/DMBOX/` into logical update packs so routine code/UI/patch
   updates download ~1-3 MB (`DM-BOX-code.zip`) instead of the ~770 MB full installer.
2. Client-side SHA-256 diff planner (`plan_incremental_update`):
   Checks `runtime/` integrity and per-file SHA-256 against `update-manifest.json`,
   selects only packs containing modified/missing files, and automatically falls back
   to the full `.exe` installer if `runtime/` changed or delta exceeds threshold.
3. Staged extraction + verification (`extract_and_verify_packs`).
4. Detached UTF-8 PowerShell atomic swapper with backup & rollback
   (`generate_swap_script`, `launch_swap_script`).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

MANIFEST_FILENAME = "update-manifest.json"
LITE_MARKER_REL = "apps/app6_dlss5/assets/runtimes/.lite_edition"
SCHEMA_VERSION = 1

PACK_FILENAMES: Dict[str, str] = {
    "code": "DM-BOX-code.zip",
    "ui-media": "DM-BOX-ui-media.zip",
    "app-bins": "DM-BOX-app-bins.zip",
    "app2-models": "DM-BOX-app2-models.zip",
    "app6-addons": "DM-BOX-app6-addons.zip",
    "app6-runtimes": "DM-BOX-app6-runtimes.zip",
}

PACK_LABELS: Dict[str, str] = {
    "code": "核心程序与界面代码",
    "ui-media": "壁纸与预览媒体资源",
    "app-bins": "工具集二进制组件 (硬件/JXR/RHI)",
    "app2-models": "多帧生成内置模型",
    "app6-addons": "DLSS 5 底座插件与兼容补丁",
    "app6-runtimes": "DLSS 5 神经重构运行库",
}


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def normalize_rel_path(rel_path: str | Path) -> str:
    return str(rel_path).replace("\\", "/").lstrip("./")


def should_ignore_rel_path(rel_path: str) -> bool:
    rel = normalize_rel_path(rel_path)
    low = rel.lower()
    if not low or low == MANIFEST_FILENAME:
        return True
    if low in ("unins000.exe", "unins000.dat"):
        return True
    if low.startswith(".dm_update") or low.startswith(".git/"):
        return True
    parts = low.split("/")
    if "__pycache__" in parts or ".git" in parts:
        return True
    if low.endswith(".pyc") or low.endswith(".pyo"):
        return True
    if low.startswith("apps/app5_jxr/输出/") or low.startswith("apps/app5_jxr/output/") or low.startswith("apps/app5_jxr/outputs/"):
        return True
    if low == LITE_MARKER_REL:
        return True
    return False


def is_lite_install(app_dir: Path) -> bool:
    """Detect whether `app_dir` is a DM-BOX-Lite installation (without bundled DLSS 5 NR runtime DLLs)."""
    root = Path(app_dir)
    if (root / LITE_MARKER_REL).is_file():
        return True
    if not is_packaged_install(root):
        return False
    rt_dir = root / "apps" / "app6_dlss5" / "assets" / "runtimes"
    has_50 = (rt_dir / "nvngx_dlssnr_rtx50.dll").is_file()
    has_40 = (rt_dir / "nvngx_dlssnr_rtx20_30_40.dll").is_file()
    return not has_50 and not has_40


def assign_update_pack(rel_path: str, size_bytes: int = 0) -> str:
    rel = normalize_rel_path(rel_path)
    low = rel.lower()
    if low.startswith("runtime/"):
        return "runtime"
    if low.startswith("apps/app6_dlss5/assets/runtimes/"):
        return "app6-runtimes"
    if low.endswith("/tools/rhi-setup.exe") or low in (
        "apps/app1_hardware/cpu_gpu配置管理工具.exe",
        "apps/app5_jxr/jxrconverter.exe",
    ):
        return "app-bins"
    if low.startswith("apps/app6_dlss5/assets/"):
        return "app6-addons"
    if low.startswith("apps/app2_mfg/embedded_components/"):
        return "app2-models"
    if low.startswith("defaults/wallpapers/") or (low.startswith("common/assets/") and size_bytes > 512 * 1024):
        return "ui-media"
    return "code"


def compute_runtime_hash(runtime_dir: Path) -> str:
    """Compute a deterministic SHA-256 fingerprint across all files in `runtime/`."""
    if not runtime_dir.is_dir():
        return ""
    h = hashlib.sha256()
    entries: List[Tuple[str, int, str]] = []
    for fp in sorted(runtime_dir.rglob("*")):
        if not fp.is_file():
            continue
        rel = normalize_rel_path(fp.relative_to(runtime_dir.parent))
        if should_ignore_rel_path(rel):
            continue
        entries.append((rel, fp.stat().st_size, compute_file_sha256(fp)))
    entries.sort(key=lambda x: x[0])
    for rel, sz, digest in entries:
        h.update(f"{rel}|{sz}|{digest}\n".encode("utf-8"))
    return h.hexdigest().lower()


def is_packaged_install(app_dir: Path) -> bool:
    """Return True when `app_dir` is an installed/staged runtime copy rather than a git checkout."""
    return (app_dir / "runtime" / "pythonw.exe").is_file() and not (app_dir / ".git").exists()


def _safe_rel_target(root: Path, rel_path: str) -> Optional[Path]:
    rel = normalize_rel_path(rel_path)
    if not rel or rel.startswith("/") or ":" in rel.split("/")[0]:
        return None
    target = (root / rel).resolve()
    root_res = root.resolve()
    try:
        target.relative_to(root_res)
    except ValueError:
        return None
    return target


def build_manifest_and_packs(
    dist_dir: Path,
    out_dir: Path,
    version: str,
    min_delta_version: str = "3.3.12",
) -> Dict[str, Any]:
    """
    Scan `dist_dir`, create per-pack ZIPs in `out_dir`, and write `update-manifest.json`
    into BOTH `out_dir` (for GitHub Release upload) and `dist_dir` (bundled in DM-BOX.exe).
    """
    dist_dir = Path(dist_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    runtime_hash = compute_runtime_hash(dist_dir / "runtime")
    file_entries: List[Dict[str, Any]] = []
    pack_buckets: Dict[str, List[Tuple[Path, str]]] = {k: [] for k in PACK_FILENAMES}

    for fp in sorted(dist_dir.rglob("*")):
        if not fp.is_file():
            continue
        rel = normalize_rel_path(fp.relative_to(dist_dir))
        if should_ignore_rel_path(rel):
            continue
        sz = fp.stat().st_size
        pack = assign_update_pack(rel, sz)
        if pack == "runtime":
            continue
        digest = compute_file_sha256(fp)
        file_entries.append({
            "path": rel,
            "size": sz,
            "sha256": digest,
            "pack": pack,
        })
        pack_buckets.setdefault(pack, []).append((fp, rel))

    packs_meta: Dict[str, Dict[str, Any]] = {}
    for pack_key, zip_name in PACK_FILENAMES.items():
        items = pack_buckets.get(pack_key) or []
        if not items:
            continue
        zip_path = out_dir / zip_name
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for src_file, rel in items:
                zf.write(src_file, arcname=rel)
        packs_meta[pack_key] = {
            "name": zip_name,
            "size": zip_path.stat().st_size,
            "sha256": compute_file_sha256(zip_path),
            "file_count": len(items),
        }

    manifest: Dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "version": str(version),
        "min_delta_version": str(min_delta_version),
        "published_at": datetime.now(timezone.utc).isoformat(),
        "runtime_hash": runtime_hash,
        "full_installer": "DM-BOX.exe",
        "packs": packs_meta,
        "files": file_entries,
    }

    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False)
    (out_dir / MANIFEST_FILENAME).write_text(manifest_text, encoding="utf-8")
    (dist_dir / MANIFEST_FILENAME).write_text(manifest_text, encoding="utf-8")
    return manifest


def load_local_manifest(app_dir: Path) -> Optional[Dict[str, Any]]:
    mf = Path(app_dir) / MANIFEST_FILENAME
    if not mf.is_file():
        return None
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _asset_lookup(release_assets: Optional[List[Dict[str, Any]]]) -> Dict[str, Dict[str, Any]]:
    mapping: Dict[str, Dict[str, Any]] = {}
    for a in release_assets or []:
        name = (a.get("name") or "").strip()
        if name:
            mapping[name.lower()] = a
    return mapping


def plan_incremental_update(
    app_dir: Path,
    remote_manifest: Dict[str, Any],
    release_assets: Optional[List[Dict[str, Any]]] = None,
    *,
    allow_source_dir: bool = False,
    full_installer_size: int = 0,
) -> Dict[str, Any]:
    """
    Compare `app_dir` against `remote_manifest` and return an update plan dict:
      - mode: 'incremental' | 'full' | 'up_to_date'
      - reason: human-readable explanation
      - changed_files: list of remote file dicts needing update
      - deleted_files: list of relative paths removed in remote release
      - packs_to_download: list of pack dicts (with key, name, size, sha256, url, label)
      - download_bytes: total compressed bytes to download
      - total_remote_files: int
      - unchanged_files: int
    """
    app_dir = Path(app_dir)
    if not isinstance(remote_manifest, dict) or remote_manifest.get("schema") != SCHEMA_VERSION:
        return {"mode": "full", "reason": "远端清单格式不受支持，将使用完整安装包"}

    remote_files = remote_manifest.get("files")
    remote_packs = remote_manifest.get("packs") or {}
    if not isinstance(remote_files, list) or not isinstance(remote_packs, dict):
        return {"mode": "full", "reason": "远端清单缺少文件索引，将使用完整安装包"}

    if not allow_source_dir and not is_packaged_install(app_dir):
        if (app_dir / ".git").exists():
            return {"mode": "full", "reason": "当前为源码开发环境，避免直接覆盖仓库代码，将使用完整安装包"}
        return {"mode": "full", "reason": "未检测到便携运行时目录，将使用完整安装包"}

    remote_rt_hash = (remote_manifest.get("runtime_hash") or "").lower()
    if remote_rt_hash:
        # Prefer the bundled local update-manifest.json runtime_hash when present and
        # matching: prior Inno Setup over-the-top upgrades can leave harmless obsolete
        # files inside `runtime/`, which would otherwise cause full-directory hashing
        # to falsely flag an unchanged runtime as modified.
        local_manifest = load_local_manifest(app_dir)
        local_manifest_rt_hash = (
            (local_manifest.get("runtime_hash") or "").lower()
            if isinstance(local_manifest, dict)
            else ""
        )
        rt_matches = bool(
            local_manifest_rt_hash
            and local_manifest_rt_hash == remote_rt_hash
            and (app_dir / "runtime" / "pythonw.exe").is_file()
        )
        if not rt_matches:
            local_rt_hash = compute_runtime_hash(app_dir / "runtime")
            rt_matches = (local_rt_hash == remote_rt_hash)
        if not rt_matches:
            return {"mode": "full", "reason": "Python / PySide6 运行时发生变化，需使用完整安装包升级"}

    changed_files: List[Dict[str, Any]] = []
    needed_pack_keys: set[str] = set()
    remote_paths: set[str] = set()
    unchanged_count = 0
    lite_mode = is_lite_install(app_dir)

    for entry in remote_files:
        if not isinstance(entry, dict):
            continue
        rel = normalize_rel_path(entry.get("path", ""))
        if not rel or should_ignore_rel_path(rel):
            continue
        remote_paths.add(rel.lower())
        expected_size = int(entry.get("size") or 0)
        expected_sha = (entry.get("sha256") or "").lower()
        pack_key = entry.get("pack") or assign_update_pack(rel, expected_size)

        # 精简版安装不包含 517 MB 的内置 DLSS 5 模型运行库；增量更新时跳过 app6-runtimes 分片，
        # 避免每次小更新都把 360 MB 运行库强行拉给精简版用户。
        if lite_mode and pack_key == "app6-runtimes":
            unchanged_count += 1
            continue

        target = _safe_rel_target(app_dir, rel)
        if target is None:
            continue
        if target.is_file() and target.stat().st_size == expected_size:
            if not expected_sha or compute_file_sha256(target) == expected_sha:
                unchanged_count += 1
                continue

        changed_files.append({
            "path": rel,
            "size": expected_size,
            "sha256": expected_sha,
            "pack": pack_key,
        })
        needed_pack_keys.add(pack_key)

    deleted_files: List[str] = []
    local_manifest = load_local_manifest(app_dir)
    if local_manifest and isinstance(local_manifest.get("files"), list):
        for old_entry in local_manifest["files"]:
            old_rel = normalize_rel_path(old_entry.get("path", ""))
            if not old_rel or should_ignore_rel_path(old_rel):
                continue
            if old_rel.lower().startswith("runtime/"):
                continue
            if old_rel.lower() not in remote_paths:
                cand = _safe_rel_target(app_dir, old_rel)
                if cand is not None and cand.is_file():
                    deleted_files.append(old_rel)

    if not changed_files and not deleted_files:
        return {
            "mode": "up_to_date",
            "reason": "本地程序文件已与目标版本完全一致，无需下载更新",
            "changed_files": [],
            "deleted_files": [],
            "packs_to_download": [],
            "download_bytes": 0,
            "total_remote_files": len(remote_files),
            "unchanged_files": unchanged_count,
        }

    assets_by_name = _asset_lookup(release_assets)
    packs_to_download: List[Dict[str, Any]] = []
    total_dl_bytes = 0

    for pack_key in sorted(needed_pack_keys):
        p_meta = remote_packs.get(pack_key)
        if not isinstance(p_meta, dict):
            return {"mode": "full", "reason": f"清单缺少更新包定义 ({pack_key})，将使用完整安装包"}
        zip_name = p_meta.get("name") or PACK_FILENAMES.get(pack_key, "")
        asset = assets_by_name.get(zip_name.lower())
        if not asset or not asset.get("browser_download_url"):
            return {"mode": "full", "reason": f"Release 未包含增量包 {zip_name}，将使用完整安装包"}
        sz = int(p_meta.get("size") or asset.get("size") or 0)
        total_dl_bytes += sz
        packs_to_download.append({
            "key": pack_key,
            "label": PACK_LABELS.get(pack_key, pack_key),
            "name": zip_name,
            "size": sz,
            "sha256": (p_meta.get("sha256") or "").lower(),
            "url": asset.get("browser_download_url", ""),
        })

    if full_installer_size > 0 and total_dl_bytes >= int(full_installer_size * 0.85):
        return {
            "mode": "full",
            "reason": "增量差异接近完整包体积，直接使用完整安装包更快",
            "download_bytes": full_installer_size,
        }

    return {
        "mode": "incremental",
        "reason": f"仅需更新 {len(changed_files)} 个文件（{len(packs_to_download)} 个增量包），跳过未变动的运行环境与大模型",
        "version": str(remote_manifest.get("version") or ""),
        "changed_files": changed_files,
        "deleted_files": deleted_files,
        "packs_to_download": packs_to_download,
        "download_bytes": total_dl_bytes,
        "total_remote_files": len(remote_files),
        "unchanged_files": unchanged_count,
    }


def extract_and_verify_packs(
    downloaded_packs: Dict[str, Path],
    changed_files: List[Dict[str, Any]],
    remote_manifest: Dict[str, Any],
    stage_dir: Path,
) -> Tuple[bool, str]:
    """
    Extract ONLY `changed_files` from verified pack ZIPs into `stage_dir`, verify every
    extracted file's size + SHA-256, and write `update-manifest.json` into `stage_dir`.
    """
    stage_dir = Path(stage_dir)
    if stage_dir.exists():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    files_by_pack: Dict[str, List[Dict[str, Any]]] = {}
    for item in changed_files:
        files_by_pack.setdefault(item["pack"], []).append(item)

    try:
        for pack_key, items in files_by_pack.items():
            zip_path = downloaded_packs.get(pack_key)
            if not zip_path or not Path(zip_path).is_file():
                return False, f"缺少已下载的增量包: {pack_key}"
            with zipfile.ZipFile(zip_path, "r") as zf:
                namelist = {normalize_rel_path(n): n for n in zf.namelist()}
                for item in items:
                    rel = normalize_rel_path(item["path"])
                    arcname = namelist.get(rel)
                    if not arcname:
                        return False, f"增量包 {zip_path.name} 中缺少文件: {rel}"
                    dst = _safe_rel_target(stage_dir, rel)
                    if dst is None:
                        return False, f"非法相对路径: {rel}"
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(arcname, "r") as src_f, open(dst, "wb") as out_f:
                        shutil.copyfileobj(src_f, out_f, length=1024 * 1024)

                    exp_sz = int(item.get("size") or 0)
                    exp_sha = (item.get("sha256") or "").lower()
                    if dst.stat().st_size != exp_sz:
                        return False, f"文件大小校验失败: {rel}"
                    if exp_sha and compute_file_sha256(dst) != exp_sha:
                        return False, f"文件 SHA-256 校验失败: {rel}"

        manifest_dst = stage_dir / MANIFEST_FILENAME
        manifest_dst.write_text(json.dumps(remote_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        return True, ""
    except Exception as e:
        return False, f"解包或校验增量文件失败: {e}"


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def generate_swap_script(
    *,
    app_dir: Path,
    stage_dir: Path,
    work_dir: Path,
    changed_paths: Iterable[str],
    deleted_paths: Iterable[str],
    new_version: str,
    parent_pid: int,
    restart_exe: Optional[str] = "DMBOX.exe",
) -> Path:
    """
    Generate a UTF-8 BOM PowerShell script + JSON plan that waits for the running app
    to exit, backs up modified/deleted files, applies staged files, rolls back on any
    error, updates Inno Setup DisplayVersion best-effort, and restarts `DMBOX.exe`.
    """
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    plan_file = work_dir / "swap_plan.json"
    script_file = work_dir / "dm_apply_update.ps1"
    backup_dir = work_dir / "backup"
    err_log = work_dir / "update_error.log"
    run_log = work_dir / "update.log"

    plan_payload = {
        "changed_files": [normalize_rel_path(p) for p in changed_paths] + [MANIFEST_FILENAME],
        "deleted_files": [normalize_rel_path(p) for p in deleted_paths],
        "new_version": str(new_version).lstrip("vV"),
    }
    plan_file.write_text(json.dumps(plan_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    restart_block = ""
    if restart_exe:
        restart_block = f"""
$exePath = Join-Path $AppDir {_ps_quote(restart_exe)}
if (Test-Path -LiteralPath $exePath) {{
    Write-UpdateLog "Starting $exePath"
    Start-Process -FilePath $exePath -WorkingDirectory $AppDir | Out-Null
}}
"""

    ps_script = f"""$ErrorActionPreference = 'Stop'
$AppDir = {_ps_quote(str(Path(app_dir)))}
$StageDir = {_ps_quote(str(Path(stage_dir)))}
$BackupDir = {_ps_quote(str(backup_dir))}
$WorkDir = {_ps_quote(str(work_dir))}
$PlanFile = {_ps_quote(str(plan_file))}
$ErrLog = {_ps_quote(str(err_log))}
$RunLog = {_ps_quote(str(run_log))}
$ParentPid = {int(parent_pid)}
$NewVersion = {_ps_quote(plan_payload['new_version'])}

function Write-UpdateLog([string]$Text) {{
    try {{
        $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
        Add-Content -LiteralPath $RunLog -Value "[$ts] $Text" -Encoding UTF8 -ErrorAction SilentlyContinue
    }} catch {{}}
}}

function Wait-ProcessExit([int]$TargetPid, [int]$MaxSeconds = 30) {{
    for ($i = 0; $i -lt ($MaxSeconds * 4); $i++) {{
        $p = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        if (-not $p) {{ break }}
        Start-Sleep -Milliseconds 250
    }}
}}

Write-UpdateLog "Updater started (ParentPid=$ParentPid, Target=v$NewVersion, AppDir=$AppDir)"

if ($ParentPid -gt 0) {{
    Wait-ProcessExit -TargetPid $ParentPid -MaxSeconds 30
}}

# Also wait briefly for any pythonw.exe / DMBOX.exe still running under $AppDir
$normApp = [System.IO.Path]::GetFullPath($AppDir).TrimEnd('\\').ToLowerInvariant()
for ($w = 0; $w -lt 40; $w++) {{
    $busy = $false
    Get-Process -Name 'DMBOX','pythonw','python' -ErrorAction SilentlyContinue | ForEach-Object {{
        try {{
            $ep = $_.Path
            if ($ep -and [System.IO.Path]::GetFullPath($ep).ToLowerInvariant().StartsWith($normApp + '\\')) {{
                $busy = $true
            }}
        }} catch {{}}
    }}
    if (-not $busy) {{ break }}
    Start-Sleep -Milliseconds 250
}}

$swapped = New-Object System.Collections.Generic.List[string]
$removed = New-Object System.Collections.Generic.List[string]

try {{
    $plan = Get-Content -LiteralPath $PlanFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if (Test-Path -LiteralPath $BackupDir) {{
        Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
    }}
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null

    foreach ($rel in $plan.changed_files) {{
        $winRel = $rel.Replace('/', '\\')
        $src = Join-Path $StageDir $winRel
        $dst = Join-Path $AppDir $winRel
        if (-not (Test-Path -LiteralPath $src)) {{
            throw "Staged file missing: $src"
        }}
        if (Test-Path -LiteralPath $dst) {{
            $bak = Join-Path $BackupDir $winRel
            $bakParent = Split-Path -Path $bak -Parent
            if ($bakParent) {{ New-Item -ItemType Directory -Path $bakParent -Force | Out-Null }}
            Copy-Item -LiteralPath $dst -Destination $bak -Force
        }}
        $dstParent = Split-Path -Path $dst -Parent
        if ($dstParent) {{ New-Item -ItemType Directory -Path $dstParent -Force | Out-Null }}
        Copy-Item -LiteralPath $src -Destination $dst -Force
        $swapped.Add($winRel)
    }}

    foreach ($rel in $plan.deleted_files) {{
        $winRel = $rel.Replace('/', '\\')
        $dst = Join-Path $AppDir $winRel
        if (Test-Path -LiteralPath $dst) {{
            $bak = Join-Path $BackupDir $winRel
            $bakParent = Split-Path -Path $bak -Parent
            if ($bakParent) {{ New-Item -ItemType Directory -Path $bakParent -Force | Out-Null }}
            Copy-Item -LiteralPath $dst -Destination $bak -Force
            Remove-Item -LiteralPath $dst -Force
            $removed.Add($winRel)
        }}
    }}

    # Best-effort sync of Inno Setup Uninstall DisplayVersion
    foreach ($regPath in @(
        'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\DM工具箱_is1',
        'HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\DM工具箱_is1'
    )) {{
        if (Test-Path $regPath) {{
            Set-ItemProperty -Path $regPath -Name 'DisplayVersion' -Value $NewVersion -ErrorAction SilentlyContinue
        }}
    }}

    Write-UpdateLog "Swap completed: $($swapped.Count) updated, $($removed.Count) deleted."
}}
catch {{
    $msg = "Incremental update failed: $($_.Exception.Message)"
    Write-UpdateLog $msg
    Set-Content -LiteralPath $ErrLog -Value $msg -Encoding UTF8 -ErrorAction SilentlyContinue
    # Rollback modified and deleted files
    for ($i = $swapped.Count - 1; $i -ge 0; $i--) {{
        $winRel = $swapped[$i]
        $bak = Join-Path $BackupDir $winRel
        $dst = Join-Path $AppDir $winRel
        try {{
            if (Test-Path -LiteralPath $bak) {{
                Copy-Item -LiteralPath $bak -Destination $dst -Force
            }} elseif (Test-Path -LiteralPath $dst) {{
                Remove-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
            }}
        }} catch {{}}
    }}
    foreach ($winRel in $removed) {{
        $bak = Join-Path $BackupDir $winRel
        $dst = Join-Path $AppDir $winRel
        try {{
            if (Test-Path -LiteralPath $bak) {{
                $dstParent = Split-Path -Path $dst -Parent
                if ($dstParent) {{ New-Item -ItemType Directory -Path $dstParent -Force | Out-Null }}
                Copy-Item -LiteralPath $bak -Destination $dst -Force
            }}
        }} catch {{}}
    }}
{restart_block}
    exit 1
}}

# Cleanup staging/backup directories on success
Remove-Item -LiteralPath $StageDir -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
{restart_block}
exit 0
"""
    script_file.write_text(ps_script, encoding="utf-8-sig")
    return script_file


def _dir_needs_elevation(app_dir: Optional[Path]) -> bool:
    if app_dir is None or sys.platform != "win32":
        return False
    probe = Path(app_dir) / f".dm_write_test_{os.getpid()}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def launch_swap_script(script_file: Path, app_dir: Optional[Path] = None) -> None:
    """Launch the generated PowerShell swapper cleanly from GUI (pythonw.exe) or console Python.

    IMPORTANT: Do NOT use DETACHED_PROCESS when launching powershell.exe from pythonw.exe —
    Windows PowerShell 5.1 exits silently before executing the script under DETACHED_PROCESS
    when the parent GUI subsystem process has no console handles. CREATE_NO_WINDOW with DEVNULL
    std handles works reliably in both python.exe and pythonw.exe.
    """
    args = [
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(script_file),
    ]
    if sys.platform == "win32" and _dir_needs_elevation(app_dir):
        import ctypes
        arg_str = subprocess.list2cmdline(args)
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", arg_str, str(script_file.parent), 0)
        if rc > 32:
            return

    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_NO_WINDOW = 0x08000000
    creation_flags = (CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP) if sys.platform == "win32" else 0
    subprocess.Popen(
        ["powershell.exe", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creation_flags,
    )
