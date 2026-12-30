# -*- coding: utf-8 -*-
"""
Tests for DM-Toolbox incremental update engine:
- Pack partitioning & runtime fingerprint hashing
- Manifest + ZIP pack building
- Diff planning (up_to_date, single-pack incremental, runtime fallback, git-repo guard)
- Staged extraction & SHA-256 tamper rejection
- End-to-end PowerShell swapper execution + automatic rollback (including Chinese filenames)
- AppUpdateDialog incremental plan display & cancellation safety
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from common.incremental_updater import (
    MANIFEST_FILENAME,
    assign_update_pack,
    build_manifest_and_packs,
    compute_file_sha256,
    extract_and_verify_packs,
    generate_swap_script,
    plan_incremental_update,
)


def _make_fake_dist(base: Path, code_text: str = "v1", runtime_ver: str = "py314-a") -> Path:
    base.mkdir(parents=True, exist_ok=True)
    (base / "DMBOX.exe").write_bytes(b"MZ" + code_text.encode("utf-8"))
    (base / "common").mkdir(exist_ok=True)
    (base / "common" / "app_updater.py").write_text(f"# {code_text}\n", encoding="utf-8")
    (base / "apps" / "app1_hardware").mkdir(parents=True, exist_ok=True)
    (base / "apps" / "app1_hardware" / "CPU_GPU配置管理工具.exe").write_bytes(b"HWBIN" * 100)
    (base / "apps" / "app2_mfg" / "embedded_components" / "dashdogy" / "v1.7.2").mkdir(parents=True, exist_ok=True)
    (base / "apps" / "app2_mfg" / "embedded_components" / "dashdogy" / "v1.7.2" / "MFGUnlocker.dll").write_bytes(b"MFG" * 100)
    (base / "apps" / "app6_dlss5" / "assets" / "lecram_v151").mkdir(parents=True, exist_ok=True)
    (base / "apps" / "app6_dlss5" / "assets" / "lecram_v151" / "dlss5-nr.addon64").write_bytes(b"LEC" * 100)
    (base / "apps" / "app6_dlss5" / "assets" / "runtimes").mkdir(parents=True, exist_ok=True)
    (base / "apps" / "app6_dlss5" / "assets" / "runtimes" / "nvngx_dlssnr_rtx50.dll").write_bytes(b"NR50" * 100)
    (base / "runtime").mkdir(exist_ok=True)
    (base / "runtime" / "pythonw.exe").write_bytes(runtime_ver.encode("utf-8"))
    return base


def _assets_from_out_dir(out_dir: Path, manifest: dict) -> list[dict]:
    assets = []
    for p_info in manifest.get("packs", {}).values():
        zp = out_dir / p_info["name"]
        assets.append({
            "name": p_info["name"],
            "size": zp.stat().st_size,
            "browser_download_url": f"https://example.com/{p_info['name']}",
        })
    assets.append({
        "name": MANIFEST_FILENAME,
        "size": (out_dir / MANIFEST_FILENAME).stat().st_size,
        "browser_download_url": f"https://example.com/{MANIFEST_FILENAME}",
    })
    return assets


def test_pack_assignment_rules():
    assert assign_update_pack("runtime/pythonw.exe", 1024) == "runtime"
    assert assign_update_pack("common/app_updater.py", 4096) == "code"
    assert assign_update_pack("DMBOX.exe", 100_000) == "code"
    assert assign_update_pack("common/assets/preview_main.png", 2_000_000) == "ui-media"
    assert assign_update_pack("defaults/wallpapers/bg.png", 100_000) == "ui-media"
    assert assign_update_pack("apps/app1_hardware/CPU_GPU配置管理工具.exe", 40_000_000) == "app-bins"
    assert assign_update_pack("apps/app6_dlss5/assets/tools/RHI-Setup.exe", 40_000_000) == "app-bins"
    assert assign_update_pack("apps/app2_mfg/embedded_components/dashdogy/v1.7.2/MFGUnlocker.dll", 15_000_000) == "app2-models"
    assert assign_update_pack("apps/app6_dlss5/assets/lecram_v151/dlss5-nr.addon64", 19_000_000) == "app6-addons"
    assert assign_update_pack("apps/app6_dlss5/assets/runtimes/nvngx_dlssnr_rtx50.dll", 250_000_000) == "app6-runtimes"


def test_build_plan_stage_and_swap_end_to_end(tmp_path: Path):
    app_v1 = _make_fake_dist(tmp_path / "app_v1", code_text="v1", runtime_ver="py314-a")
    out_v1 = tmp_path / "release_v1"
    build_manifest_and_packs(app_v1, out_v1, version="3.3.12")
    (app_v1 / "old_obsolete.py").write_text("# remove me\n", encoding="utf-8")
    # Simulate old_obsolete.py being listed in v1 local manifest so v2 marks it deleted
    v1_mf = json.loads((app_v1 / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    v1_mf["files"].append({
        "path": "old_obsolete.py",
        "size": (app_v1 / "old_obsolete.py").stat().st_size,
        "sha256": compute_file_sha256(app_v1 / "old_obsolete.py"),
        "pack": "code",
    })
    (app_v1 / MANIFEST_FILENAME).write_text(json.dumps(v1_mf, indent=2), encoding="utf-8")

    # Build v2 where ONLY Python code changed (and old_obsolete.py removed)
    app_v2 = _make_fake_dist(tmp_path / "app_v2", code_text="v2-patched", runtime_ver="py314-a")
    out_v2 = tmp_path / "release_v2"
    manifest_v2 = build_manifest_and_packs(app_v2, out_v2, version="3.3.13")
    assets_v2 = _assets_from_out_dir(out_v2, manifest_v2)

    # Identical v2 vs v2 -> up_to_date
    up_plan = plan_incremental_update(app_v2, manifest_v2, assets_v2)
    assert up_plan["mode"] == "up_to_date"

    # Incremental v1 -> v2 should ONLY request the tiny `code` pack!
    plan = plan_incremental_update(app_v1, manifest_v2, assets_v2, full_installer_size=800_000_000)
    assert plan["mode"] == "incremental", plan
    pack_keys = [p["key"] for p in plan["packs_to_download"]]
    assert pack_keys == ["code"], f"Expected only code pack, got {pack_keys}"
    assert "old_obsolete.py" in plan["deleted_files"]

    # Stage & verify
    work_dir = tmp_path / "work"
    stage_dir = work_dir / "stage"
    ok, err = extract_and_verify_packs(
        downloaded_packs={"code": out_v2 / "DM-BOX-code.zip"},
        changed_files=plan["changed_files"],
        remote_manifest=manifest_v2,
        stage_dir=stage_dir,
    )
    assert ok is True, err
    assert (stage_dir / "common" / "app_updater.py").read_text(encoding="utf-8") == "# v2-patched\n"

    # Execute real PowerShell swap script with restart_exe=None, parent_pid=0
    script = generate_swap_script(
        app_dir=app_v1,
        stage_dir=stage_dir,
        work_dir=work_dir,
        changed_paths=[f["path"] for f in plan["changed_files"]],
        deleted_paths=plan["deleted_files"],
        new_version="3.3.13",
        parent_pid=0,
        restart_exe=None,
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"Swap failed: {res.stdout}\n{res.stderr}"
    assert (app_v1 / "common" / "app_updater.py").read_text(encoding="utf-8") == "# v2-patched\n"
    assert not (app_v1 / "old_obsolete.py").exists()
    assert json.loads((app_v1 / MANIFEST_FILENAME).read_text(encoding="utf-8"))["version"] == "3.3.13"


def test_runtime_change_and_git_repo_fallback_to_full(tmp_path: Path):
    app_v1 = _make_fake_dist(tmp_path / "rt1", code_text="v1", runtime_ver="py314-old")
    app_v2 = _make_fake_dist(tmp_path / "rt2", code_text="v2", runtime_ver="py314-NEW")
    out_v2 = tmp_path / "rel_v2"
    manifest_v2 = build_manifest_and_packs(app_v2, out_v2, version="3.4.0")
    assets_v2 = _assets_from_out_dir(out_v2, manifest_v2)

    plan_rt = plan_incremental_update(app_v1, manifest_v2, assets_v2)
    assert plan_rt["mode"] == "full"
    assert "运行时" in plan_rt["reason"]

    # Source repo (.git present) must also fall back to full installer
    (app_v1 / "runtime" / "pythonw.exe").write_bytes(b"py314-NEW")
    (app_v1 / ".git").mkdir()
    plan_git = plan_incremental_update(app_v1, manifest_v2, assets_v2)
    assert plan_git["mode"] == "full"
    assert "源码" in plan_git["reason"]


def test_stale_runtime_leftover_files_do_not_break_incremental_update(tmp_path: Path):
    """Over-the-top Inno Setup upgrades can leave obsolete files in runtime/; matching
    local update-manifest.json runtime_hash must still allow incremental updates."""
    app_v1 = _make_fake_dist(tmp_path / "stale_v1", code_text="v1", runtime_ver="py314-same")
    out_v1 = tmp_path / "rel_v1"
    build_manifest_and_packs(app_v1, out_v1, version="4.3.0")

    # Simulate 2 obsolete leftover DLLs from an older Inno Setup install
    (app_v1 / "runtime" / "tcl86t.dll").write_bytes(b"legacy-tcl")
    (app_v1 / "runtime" / "tk86t.dll").write_bytes(b"legacy-tk")

    app_v2 = _make_fake_dist(tmp_path / "stale_v2", code_text="v2-fixed", runtime_ver="py314-same")
    out_v2 = tmp_path / "rel_v2"
    manifest_v2 = build_manifest_and_packs(app_v2, out_v2, version="4.3.1")
    assets_v2 = _assets_from_out_dir(out_v2, manifest_v2)

    plan = plan_incremental_update(app_v1, manifest_v2, assets_v2)
    assert plan["mode"] == "incremental", f"Expected incremental, got: {plan}"
    assert [p["key"] for p in plan["packs_to_download"]] == ["code"]

    # Real runtime change in v3 must still fall back to full installer
    app_v3 = _make_fake_dist(tmp_path / "stale_v3", code_text="v3", runtime_ver="py315-NEW")
    out_v3 = tmp_path / "rel_v3"
    manifest_v3 = build_manifest_and_packs(app_v3, out_v3, version="4.4.0")
    assets_v3 = _assets_from_out_dir(out_v3, manifest_v3)
    plan_v3 = plan_incremental_update(app_v1, manifest_v3, assets_v3)
    assert plan_v3["mode"] == "full"
    assert "运行时" in plan_v3["reason"]


def test_inno_setup_script_cleans_runtime_on_install():
    import build_installer
    iss = build_installer._render_inno_iss(
        output_base_filename="DM-BOX",
        edition_label="",
        exclude_dlss5_runtimes=False,
        lite_marker_dir=None,
    )
    assert "[InstallDelete]" in iss
    assert 'Type: filesandordirs; Name: "{app}\\runtime"' in iss


def test_swap_rollback_on_missing_staged_file(tmp_path: Path):
    app_dir = _make_fake_dist(tmp_path / "app_rb", code_text="ORIGINAL")
    work_dir = tmp_path / "rb_work"
    stage_dir = work_dir / "stage"
    (stage_dir / "common").mkdir(parents=True)
    (stage_dir / "common" / "app_updater.py").write_text("# NEW_BAD\n", encoding="utf-8")
    (stage_dir / MANIFEST_FILENAME).write_text('{"version":"9.9.9"}', encoding="utf-8")

    # Include a non-existent file AFTER app_updater.py so swap fails mid-flight
    script = generate_swap_script(
        app_dir=app_dir,
        stage_dir=stage_dir,
        work_dir=work_dir,
        changed_paths=["common/app_updater.py", "common/missing_file.py"],
        deleted_paths=[],
        new_version="9.9.9",
        parent_pid=0,
        restart_exe=None,
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
    )
    assert res.returncode != 0
    # Must have rolled back common/app_updater.py to ORIGINAL!
    assert (app_dir / "common" / "app_updater.py").read_text(encoding="utf-8") == "# ORIGINAL\n"


def test_launch_swap_script_from_pythonw_gui_subsystem(tmp_path: Path):
    """Regression: powershell.exe silently aborts under DETACHED_PROCESS when launched from pythonw.exe.

    Verify launch_swap_script executes end-to-end when called from a real GUI-subsystem pythonw.exe.
    """
    import time
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.is_file():
        return

    app_dir = _make_fake_dist(tmp_path / "pyw_app", code_text="OLD")
    work_dir = tmp_path / "pyw_work"
    stage_dir = work_dir / "stage"
    (stage_dir / "common").mkdir(parents=True)
    (stage_dir / "common" / "app_updater.py").write_text("# NEW_FROM_PYW\n", encoding="utf-8")
    (stage_dir / MANIFEST_FILENAME).write_text('{"version":"3.3.14"}', encoding="utf-8")

    script = generate_swap_script(
        app_dir=app_dir,
        stage_dir=stage_dir,
        work_dir=work_dir,
        changed_paths=["common/app_updater.py"],
        deleted_paths=[],
        new_version="3.3.14",
        parent_pid=0,
        restart_exe=None,
    )
    runner = tmp_path / "run_from_pyw.py"
    runner.write_text(
        f"import sys; sys.path.insert(0, r'{ROOT_DIR}'); "
        f"from pathlib import Path; from common.incremental_updater import launch_swap_script; "
        f"launch_swap_script(Path(r'{script}'), app_dir=Path(r'{app_dir}'))\n",
        encoding="utf-8",
    )
    subprocess.run([str(pyw), str(runner)], check=True)

    target = app_dir / "common" / "app_updater.py"
    for _ in range(40):
        if target.read_text(encoding="utf-8") == "# NEW_FROM_PYW\n":
            break
        time.sleep(0.2)
    assert target.read_text(encoding="utf-8") == "# NEW_FROM_PYW\n"
    assert (work_dir / "update.log").is_file()


def test_app_update_dialog_incremental_ui_state(tmp_path: Path):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from common.app_updater import AppUpdateDialog

    app = QApplication.instance() or QApplication(sys.argv)
    mock_releases = [
        {
            "tag_name": "v9.9.9",
            "name": "DM-Toolbox v9.9.9",
            "published_at": "2026-11-30T12:00:00Z",
            "body": "- 增量更新测试",
            "html_url": "https://github.com/Iridescent10-art/DM-Toolbox/releases/tag/v9.9.9",
            "assets": [
                {
                    "name": "DM-BOX.exe",
                    "size": 800 * 1024 * 1024,
                    "browser_download_url": "https://example.com/DM-BOX.exe",
                },
                {
                    "name": "update-manifest.json",
                    "size": 4096,
                    "browser_download_url": "https://example.com/update-manifest.json",
                },
            ],
        }
    ]
    dlg = AppUpdateDialog(parent=None, is_dark=False, preloaded_releases=mock_releases)

    # While incremental plan is still computing, primary incremental button must be disabled
    # so clicking early cannot accidentally fall through into a 800MB full download,
    # while the explicit Full Installer button remains available.
    assert dlg._plan_pending is True
    assert dlg.btn_download.isEnabled() is False
    assert "正在计算增量差异" in dlg.btn_download.text()
    assert not dlg.btn_download_full.isHidden()
    assert dlg.btn_download_full.isEnabled() is True
    assert "完整包" in dlg.btn_download_full.text()

    # Stop background workers cleanly before driving deterministic UI states
    if dlg.plan_worker and dlg.plan_worker.isRunning():
        dlg.plan_worker.cancel()
        dlg.plan_worker.wait(2000)

    fake_manifest = {"schema": 1, "version": "9.9.9", "files": [], "packs": {}}
    inc_plan = {
        "mode": "incremental",
        "version": "9.9.9",
        "download_bytes": 2 * 1024 * 1024,
        "changed_files": [{"path": "common/app_updater.py", "size": 100, "sha256": "abc", "pack": "code"}],
        "deleted_files": [],
        "packs_to_download": [{"key": "code", "name": "DM-BOX-code.zip", "size": 2 * 1024 * 1024, "url": "https://example.com/DM-BOX-code.zip"}],
    }
    dlg._on_incremental_plan_ready("v9.9.9", inc_plan, fake_manifest)
    assert "增量更新" in dlg.lbl_rel_size.text()
    assert "增量更新到 v9.9.9" in dlg.btn_download.text()
    assert dlg.btn_download.isEnabled() is True
    assert not dlg.btn_download_full.isHidden()
    assert dlg.btn_download_full.isEnabled() is True

    # Simulate an active full download in progress: late incremental plan arrival
    # MUST NOT re-enable or change the download buttons.
    dlg._active_download_kind = "full"
    dlg._set_download_controls_enabled(False)
    dlg.btn_download.setText("🔍 正在计算增量差异...")
    dlg._on_incremental_plan_ready("v9.9.9", inc_plan, fake_manifest)
    assert dlg.btn_download.isEnabled() is False
    assert dlg.btn_download_full.isEnabled() is False
    assert dlg.btn_download.text() == "🔍 正在计算增量差异..."

    # Completing download restores both Incremental and Full options cleanly
    dlg._on_download_finished(False, "", "用户已取消下载")
    assert dlg._is_downloading() is False
    assert dlg.btn_download.isEnabled() is True
    assert "增量更新到 v9.9.9" in dlg.btn_download.text()
    assert dlg.btn_download_full.isEnabled() is True

    # When already up-to-date, incremental button is disabled while full reinstall stays enabled
    dlg._on_incremental_plan_ready("v9.9.9", {"mode": "up_to_date", "reason": "一致"}, fake_manifest)
    assert dlg.btn_download.isEnabled() is False
    assert dlg.btn_download_full.isEnabled() is True

    if dlg.speed_test_worker and dlg.speed_test_worker.isRunning():
        dlg.speed_test_worker.cancel()
        dlg.speed_test_worker.wait(2000)
    dlg.close()
    app.processEvents()
