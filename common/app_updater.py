# -*- coding: utf-8 -*-
"""
DM-Toolbox - Cloud Application Updater & GitHub Release Manager.
Provides checking for updates, selecting releases, background silent checks on startup,
intelligent multi-source mirror speed testing with auto-selection, automatic failover
during downloads, safe cancellation handling to prevent crashes, and launching the setup wizard.
"""

import os
import sys
import time
import json
import re
import urllib.request
import urllib.error
import subprocess
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple, Callable, Union

from PySide6.QtCore import Qt, QThread, Signal, QSize
from PySide6.QtGui import QIcon, QPixmap, QFont, QColor
from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QComboBox, QTextBrowser, QProgressBar,
    QCheckBox, QFrame, QSizePolicy, QApplication
)

from common.version import (
    APP_NAME, APP_VERSION, GITHUB_OWNER, GITHUB_REPO,
    GITHUB_API_RELEASES, GITHUB_WEB_RELEASES
)
from common.config_manager import CONFIG_ROOT, CACHE_ROOT, get_global_theme
from common.ui_theme import ModernDialog
from common.incremental_updater import (
    MANIFEST_FILENAME,
    compute_file_sha256,
    extract_and_verify_packs,
    generate_swap_script,
    launch_swap_script,
    plan_incremental_update,
)

APP_ROOT = Path(__file__).resolve().parent.parent
UPDATER_CONFIG_FILE = CONFIG_ROOT / "updater.json"

MIRROR_SOURCES = [
    {
        "id": "auto",
        "name": "智能测速优选 (推荐 · 自动检测并选用最快节点)",
        "prefix": ""
    },
    {
        "id": "ghproxy_com",
        "name": "GH-Proxy 节点 (国内高速 CDN 加速)",
        "prefix": "https://gh-proxy.com/"
    },
    {
        "id": "ghfast",
        "name": "GHFast 节点 (国内高速镜像备用)",
        "prefix": "https://ghfast.top/"
    },
    {
        "id": "ghproxy_net",
        "name": "GHProxy 节点 (公共镜像源)",
        "prefix": "https://ghproxy.net/"
    },
    {
        "id": "direct",
        "name": "GitHub 官方直连 (适合已开启科学上网 / 全局代理)",
        "prefix": ""
    }
]


def get_updater_config() -> Dict[str, Any]:
    """Load updater preferences, defaults to auto_check=True, mirror_id='auto'."""
    defaults = {
        "auto_check": True,
        "mirror_id": "auto",
        "use_mirror": True,
        "last_checked_tag": "",
        "last_check_time": 0
    }
    if UPDATER_CONFIG_FILE.exists():
        try:
            with open(UPDATER_CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    defaults.update(data)
                    # Legacy migration: if older config had 'ghproxy' or 'ghproxy_net', recommend 'auto'
                    if defaults.get("mirror_id") in ("ghproxy", "ghproxy_net"):
                        defaults["mirror_id"] = "auto"
                    elif "use_mirror" in data and "mirror_id" not in data:
                        defaults["mirror_id"] = "auto" if data.get("use_mirror", True) else "direct"
        except Exception:
            pass
    return defaults


def save_updater_config(cfg: Dict[str, Any]) -> bool:
    """Save updater preferences."""
    try:
        UPDATER_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(UPDATER_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False


def parse_version_tuple(v_str: str) -> Tuple[int, ...]:
    """Parse version string like 'v1.2.12' or '1.2.12.0' into comparable tuple of ints."""
    clean = re.sub(r'^[vV]', '', str(v_str).strip())
    parts = []
    for p in clean.split('.'):
        m = re.match(r'^\d+', p)
        if m:
            parts.append(int(m.group(0)))
        else:
            break
    return tuple(parts) if parts else (0, 0, 0)


def markdown_to_html(md_text: str, is_dark: bool = False) -> str:
    """Converts release note markdown syntax into clean styled HTML."""
    if not md_text:
        return "<p style='color: #888;'>暂无版本更新说明</p>"

    text = md_text.replace("\r\n", "\n")
    lines = text.split("\n")
    html_lines = []

    text_color = "#E5E5E5" if is_dark else "#2A2B2C"
    h_color = "#8FE3B0" if is_dark else "#16A34A"
    sub_color = "#94A3B8" if is_dark else "#64748B"
    code_bg = "#2D3748" if is_dark else "#F1F5F9"

    for line in lines:
        s = line.strip()
        if not s:
            html_lines.append("<div style='height: 6px;'></div>")
            continue

        # Headers
        if s.startswith("### "):
            html_lines.append(f"<h3 style='margin: 8px 0 4px 0; font-size: 14px; font-weight: 700; color: {h_color};'>{s[4:]}</h3>")
            continue
        elif s.startswith("## "):
            html_lines.append(f"<h2 style='margin: 10px 0 6px 0; font-size: 15px; font-weight: 800; color: {h_color};'>{s[3:]}</h2>")
            continue
        elif s.startswith("# "):
            html_lines.append(f"<h1 style='margin: 12px 0 8px 0; font-size: 16px; font-weight: 800; color: {h_color};'>{s[2:]}</h1>")
            continue

        # Blockquote
        if s.startswith("> "):
            html_lines.append(f"<blockquote style='margin: 4px 0; padding-left: 10px; border-left: 3px solid {h_color}; color: {sub_color}; font-size: 12px;'>{s[2:]}</blockquote>")
            continue

        # Horizontal rule
        if s in ("---", "***", "___"):
            border_color = "#3A3A3A" if is_dark else "#E5E5E5"
            html_lines.append(f"<hr style='border: none; border-top: 1px solid {border_color}; margin: 8px 0;'/>")
            continue

        # Bullet list
        if s.startswith("- ") or s.startswith("* "):
            content = s[2:]
            content = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', content)
            content = re.sub(r'`(.+?)`', rf'<code style="background-color: {code_bg}; padding: 1px 4px; border-radius: 4px; font-family: Consolas, monospace;">\1</code>', content)
            html_lines.append(f"<div style='margin: 3px 0; padding-left: 14px; color: {text_color}; font-size: 12.5px; line-height: 1.5;'>• {content}</div>")
            continue

        # Numbered list
        m_num = re.match(r'^(\d+)\.\s+(.*)', s)
        if m_num:
            num = m_num.group(1)
            content = m_num.group(2)
            content = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', content)
            content = re.sub(r'`(.+?)`', rf'<code style="background-color: {code_bg}; padding: 1px 4px; border-radius: 4px; font-family: Consolas, monospace;">\1</code>', content)
            html_lines.append(f"<div style='margin: 3px 0; padding-left: 14px; color: {text_color}; font-size: 12.5px; line-height: 1.5;'><b>{num}.</b> {content}</div>")
            continue

        # Normal text with bold and inline code
        content = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', s)
        content = re.sub(r'`(.+?)`', rf'<code style="background-color: {code_bg}; padding: 1px 4px; border-radius: 4px; font-family: Consolas, monospace;">\1</code>', content)
        html_lines.append(f"<p style='margin: 3px 0; color: {text_color}; font-size: 12.5px; line-height: 1.5;'>{content}</p>")

    return "".join(html_lines)


class CheckUpdateWorker(QThread):
    """Asynchronous background worker to check GitHub Releases with multi-source fallback."""
    finished = Signal(bool, list, str)

    def __init__(self):
        super().__init__()
        self._cancelled = False

    def cancel(self):
        """Stop before the next mirror attempt; used when the app shuts down."""
        self._cancelled = True

    def run(self):
        urls = [
            GITHUB_API_RELEASES,
            f"https://gh-proxy.com/{GITHUB_API_RELEASES}",
            f"https://ghfast.top/{GITHUB_API_RELEASES}",
            f"https://ghproxy.net/{GITHUB_API_RELEASES}"
        ]
        headers = {
            "User-Agent": "DM-Toolbox-Updater",
            "Accept": "application/vnd.github.v3+json"
        }

        last_err = ""
        for url in urls:
            if self._cancelled:
                return
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=5) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        if isinstance(data, list) and len(data) > 0:
                            self.finished.emit(True, data, "")
                            return
            except urllib.error.HTTPError as e:
                last_err = f"HTTP {e.code}: {e.reason}"
            except Exception as e:
                last_err = str(e)

        self.finished.emit(False, [], last_err or "网络连接超时，无法访问 GitHub 接口")


class MirrorSpeedTestWorker(QThread):
    """
    Asynchronously measures ping latency & availability to all candidate mirror sources concurrently.
    Emits node_tested(mirror_id, latency_ms, ok) and finished(results_dict, best_mirror_id).
    """
    node_tested = Signal(str, int, bool)
    finished = Signal(dict, str)

    def __init__(self, mirrors: List[Dict[str, Any]], test_asset_url: str):
        super().__init__()
        self.mirrors = mirrors
        self.test_asset_url = test_asset_url
        self._is_cancelled = False
        self._active_resps = []

    def cancel(self):
        self._is_cancelled = True
        for r in getattr(self, "_active_resps", []):
            try:
                r.close()
            except Exception:
                pass

    def run(self):
        from concurrent.futures import ThreadPoolExecutor, as_completed
        results = {}

        def _test_single(m):
            if self._is_cancelled:
                return m["id"], -1, False
            prefix = m["prefix"]
            url = f"{prefix}{self.test_asset_url}" if prefix else self.test_asset_url
            t0 = time.time()
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Range": "bytes=0-100"}
            )
            try:
                with urllib.request.urlopen(req, timeout=2.2) as resp:
                    self._active_resps.append(resp)
                    if resp.status in (200, 206):
                        lat = int((time.time() - t0) * 1000)
                        return m["id"], lat, True
            except Exception:
                pass
            return m["id"], -1, False

        testable = [m for m in self.mirrors if m["id"] != "auto"]
        executor = ThreadPoolExecutor(max_workers=min(len(testable), 6))
        try:
            future_to_mirror = {executor.submit(_test_single, m): m for m in testable}
            for fut in as_completed(future_to_mirror):
                if self._is_cancelled:
                    break
                try:
                    m_id, lat, ok = fut.result()
                    results[m_id] = {"latency": lat, "ok": ok}
                    self.node_tested.emit(m_id, lat, ok)
                except Exception:
                    pass
        finally:
            executor.shutdown(wait=False)

        # Determine best mirror (lowest latency among ok=True)
        best_id = "ghproxy_com"
        best_lat = 999999
        for m_id, data in results.items():
            if data["ok"] and 0 <= data["latency"] < best_lat:
                best_lat = data["latency"]
                best_id = m_id

        if not self._is_cancelled:
            self.finished.emit(results, best_id)


class DownloadInstallerWorker(QThread):
    """
    Asynchronous background worker for downloading DM-BOX installer with speed & progress reporting.
    Supports candidate download URLs with automatic seamless failover to fallback mirrors.
    """
    progress = Signal(int, int, float)  # downloaded, total, speed_bytes_per_sec
    status_msg = Signal(str)            # status text updates (e.g. automatic failover notifications)
    finished = Signal(bool, str, str)   # success, output_path, error_msg

    def __init__(self, candidate_urls: Any, dest_path: str, mirror_prefix: str = "", expected_size: int = 0):
        super().__init__()
        if isinstance(candidate_urls, str):
            if mirror_prefix:
                p = mirror_prefix.rstrip('/')
                u = candidate_urls.lstrip('/')
                self.candidate_urls = [f"{p}/{u}"]
            else:
                self.candidate_urls = [candidate_urls]
        else:
            self.candidate_urls = list(candidate_urls)

        self.dest_path = dest_path
        self.expected_size = int(expected_size or 0)
        self._is_cancelled = False
        self._active_resp = None

    def cancel(self):
        self._is_cancelled = True
        if self._active_resp:
            try:
                self._active_resp.close()
            except Exception:
                pass

    def run(self):
        dest_file = Path(self.dest_path)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        temp_file = dest_file.with_suffix(".tmp")

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }

        last_err = ""
        total_candidates = len(self.candidate_urls)

        for idx, target_url in enumerate(self.candidate_urls):
            if self._is_cancelled:
                self.finished.emit(False, "", "用户已取消下载")
                return

            if idx > 0:
                self.status_msg.emit(f"正在自动无缝切换至备用镜像节点 ({idx + 1}/{total_candidates})...")

            try:
                req = urllib.request.Request(target_url, headers=headers)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    self._active_resp = resp
                    content_len = resp.headers.get("Content-Length")
                    total_bytes = int(content_len) if content_len and content_len.isdigit() else 0

                    with open(temp_file, "wb") as f_out:
                        downloaded = 0
                        last_time = time.time()
                        last_downloaded = 0

                        while True:
                            if self._is_cancelled:
                                f_out.close()
                                if temp_file.exists():
                                    try:
                                        temp_file.unlink()
                                    except Exception:
                                        pass
                                self.finished.emit(False, "", "用户已取消下载")
                                return

                            chunk = resp.read(65536)
                            if not chunk:
                                break

                            f_out.write(chunk)
                            downloaded += len(chunk)

                            now = time.time()
                            elapsed = now - last_time
                            if elapsed >= 0.25:
                                speed = (downloaded - last_downloaded) / elapsed
                                self.progress.emit(downloaded, total_bytes, speed)
                                last_time = now
                                last_downloaded = downloaded

                        if downloaded > 0:
                            self.progress.emit(downloaded, max(total_bytes, downloaded), 0.0)

                # Verification: exact size when known, else > 1MB
                actual_sz = temp_file.stat().st_size if temp_file.exists() else 0
                if self.expected_size > 0:
                    size_ok = (actual_sz == self.expected_size)
                else:
                    size_ok = (actual_sz > 1024 * 1024)

                if size_ok:
                    if dest_file.exists():
                        try:
                            dest_file.unlink()
                        except Exception:
                            pass
                    temp_file.rename(dest_file)
                    self.finished.emit(True, str(dest_file), "")
                    return
                else:
                    last_err = (
                        f"下载文件不完整 ({actual_sz} / {self.expected_size} 字节)"
                        if self.expected_size > 0
                        else "下载文件不完整或大小异常"
                    )
                    if temp_file.exists():
                        temp_file.unlink(missing_ok=True)
            except Exception as e:
                last_err = str(e)
                if temp_file.exists():
                    try:
                        temp_file.unlink()
                    except Exception:
                        pass
                if self._is_cancelled:
                    self.finished.emit(False, "", "用户已取消下载")
                    return
                continue

        # If all candidates failed
        self.finished.emit(False, "", f"所有镜像源及直连均连接失败: {last_err}")


class PlanIncrementalUpdateWorker(QThread):
    """Fetches remote `update-manifest.json` and computes incremental diff plan."""
    finished = Signal(str, dict, dict)  # tag, plan_dict, remote_manifest

    def __init__(
        self,
        tag: str,
        manifest_urls: List[str],
        app_dir: Path,
        release_assets: List[Dict[str, Any]],
        full_exe_size: int = 0,
    ):
        super().__init__()
        self.tag = tag
        self.manifest_urls = list(manifest_urls)
        self.app_dir = Path(app_dir)
        self.release_assets = list(release_assets)
        self.full_exe_size = int(full_exe_size or 0)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        headers = {"User-Agent": "DM-Toolbox-Updater"}
        remote_manifest: Optional[Dict[str, Any]] = None
        last_err = ""
        for url in self.manifest_urls:
            if self._cancelled:
                return
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=5) as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read().decode("utf-8"))
                        if isinstance(data, dict) and data.get("files") is not None:
                            remote_manifest = data
                            break
            except Exception as e:
                last_err = str(e)

        if self._cancelled:
            return
        if not remote_manifest:
            self.finished.emit(
                self.tag,
                {"mode": "full", "reason": f"未能拉取增量清单 ({last_err or '超时'})，将使用完整安装包"},
                {},
            )
            return

        plan = plan_incremental_update(
            app_dir=self.app_dir,
            remote_manifest=remote_manifest,
            release_assets=self.release_assets,
            full_installer_size=self.full_exe_size,
        )
        if not self._cancelled:
            self.finished.emit(self.tag, plan, remote_manifest)


class DownloadIncrementalWorker(QThread):
    """Downloads required incremental pack ZIPs with mirror failover, SHA-256 checks, and staging."""
    progress = Signal(int, int, float)
    status_msg = Signal(str)
    finished = Signal(bool, str, str)  # success, work_dir, error_msg

    def __init__(
        self,
        packs_with_candidates: List[Dict[str, Any]],
        changed_files: List[Dict[str, Any]],
        remote_manifest: Dict[str, Any],
        work_dir: Path,
    ):
        super().__init__()
        self.packs = packs_with_candidates
        self.changed_files = changed_files
        self.remote_manifest = remote_manifest
        self.work_dir = Path(work_dir)
        self._is_cancelled = False
        self._active_resp = None

    def cancel(self):
        self._is_cancelled = True
        if self._active_resp:
            try:
                self._active_resp.close()
            except Exception:
                pass

    def run(self):
        packs_dir = self.work_dir / "packs"
        stage_dir = self.work_dir / "stage"
        packs_dir.mkdir(parents=True, exist_ok=True)
        total_all = sum(int(p.get("size") or 0) for p in self.packs)
        completed_bytes = 0
        downloaded_paths: Dict[str, Path] = {}
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

        for p_idx, pack in enumerate(self.packs):
            if self._is_cancelled:
                self.finished.emit(False, "", "用户已取消下载")
                return

            pack_key = pack["key"]
            pack_name = pack["name"]
            expected_sha = (pack.get("sha256") or "").lower()
            expected_sz = int(pack.get("size") or 0)
            dest_zip = packs_dir / pack_name
            temp_zip = dest_zip.with_suffix(".tmp")

            # Reuse already-verified cached pack ZIP if present
            if dest_zip.is_file() and (not expected_sz or dest_zip.stat().st_size == expected_sz):
                if not expected_sha or compute_file_sha256(dest_zip) == expected_sha:
                    downloaded_paths[pack_key] = dest_zip
                    completed_bytes += expected_sz or dest_zip.stat().st_size
                    self.progress.emit(completed_bytes, max(total_all, completed_bytes), 0.0)
                    continue

            candidates = pack.get("candidate_urls") or []
            self.status_msg.emit(f"⬇正在下载增量包 ({p_idx + 1}/{len(self.packs)}): {pack.get('label', pack_name)}")
            ok_pack = False
            last_err = ""

            for u_idx, target_url in enumerate(candidates):
                if self._is_cancelled:
                    self.finished.emit(False, "", "用户已取消下载")
                    return
                if u_idx > 0:
                    self.status_msg.emit(f"{pack_name} 正在切换备用镜像节点 ({u_idx + 1}/{len(candidates)})...")
                try:
                    req = urllib.request.Request(target_url, headers=headers)
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        self._active_resp = resp
                        with open(temp_zip, "wb") as f_out:
                            pack_dl = 0
                            last_t = time.time()
                            last_dl = 0
                            while True:
                                if self._is_cancelled:
                                    f_out.close()
                                    temp_zip.unlink(missing_ok=True)
                                    self.finished.emit(False, "", "用户已取消下载")
                                    return
                                chunk = resp.read(65536)
                                if not chunk:
                                    break
                                f_out.write(chunk)
                                pack_dl += len(chunk)
                                now = time.time()
                                if now - last_t >= 0.2:
                                    spd = (pack_dl - last_dl) / (now - last_t)
                                    self.progress.emit(completed_bytes + pack_dl, max(total_all, completed_bytes + pack_dl), spd)
                                    last_t = now
                                    last_dl = pack_dl

                    if expected_sz and temp_zip.stat().st_size != expected_sz:
                        last_err = f"{pack_name} 大小不匹配"
                        temp_zip.unlink(missing_ok=True)
                        continue
                    if expected_sha and compute_file_sha256(temp_zip) != expected_sha:
                        last_err = f"{pack_name} SHA-256 校验失败"
                        temp_zip.unlink(missing_ok=True)
                        continue

                    if dest_zip.exists():
                        dest_zip.unlink(missing_ok=True)
                    temp_zip.rename(dest_zip)
                    downloaded_paths[pack_key] = dest_zip
                    completed_bytes += expected_sz or dest_zip.stat().st_size
                    ok_pack = True
                    break
                except Exception as e:
                    last_err = str(e)
                    temp_zip.unlink(missing_ok=True)
                    if self._is_cancelled:
                        self.finished.emit(False, "", "用户已取消下载")
                        return

            if not ok_pack:
                self.finished.emit(False, "", f"增量包 {pack_name} 下载校验失败: {last_err}")
                return

        self.status_msg.emit("正在解包并逐文件校验 SHA-256...")
        ok_stage, stage_err = extract_and_verify_packs(
            downloaded_packs=downloaded_paths,
            changed_files=self.changed_files,
            remote_manifest=self.remote_manifest,
            stage_dir=stage_dir,
        )
        if not ok_stage:
            self.finished.emit(False, "", stage_err)
            return

        self.finished.emit(True, str(self.work_dir), "")


class AppUpdateDialog(QDialog):
    """
    Modern Fluent Dialog for DM-Toolbox Application Updates.
    Allows viewing all GitHub releases, selecting any target release, intelligent mirror speed testing,
    auto-selection, automatic failover, and crash-proof cancellation.
    """
    def __init__(self, parent=None, is_dark: Optional[bool] = None, preloaded_releases: Optional[List[Dict[str, Any]]] = None):
        super().__init__(parent)
        if is_dark is None:
            self.is_dark = (get_global_theme() == "dark")
        else:
            self.is_dark = is_dark

        self.setWindowTitle("DM工具箱 - 软件更新")
        self.setFixedSize(740, 660)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._drag_pos = None

        self.updater_cfg = get_updater_config()
        self.releases_data: List[Dict[str, Any]] = preloaded_releases or []
        self.selected_release: Optional[Dict[str, Any]] = None
        self.selected_asset: Optional[Dict[str, Any]] = None
        self.selected_manifest_asset: Optional[Dict[str, Any]] = None
        self.incremental_plan: Optional[Dict[str, Any]] = None
        self.remote_manifest: Dict[str, Any] = {}

        self.download_worker: Optional[DownloadInstallerWorker] = None
        self.inc_download_worker: Optional[DownloadIncrementalWorker] = None
        self.plan_worker: Optional[PlanIncrementalUpdateWorker] = None
        self.fetch_worker: Optional[CheckUpdateWorker] = None
        self._plan_pending: bool = False
        self._active_download_kind: Optional[str] = None
        self.downloaded_installer_path: Optional[str] = None

        self.speed_test_worker: Optional[MirrorSpeedTestWorker] = None
        self.mirror_speed_results: Dict[str, Dict[str, Any]] = {}
        self.best_mirror_id: str = "ghproxy_com"

        self._init_ui()
        self._apply_style()

        if self.releases_data:
            self._on_releases_fetched(True, self.releases_data, "")
        else:
            self._start_fetch_releases()

        # Initiate background mirror speed test
        self.start_mirror_speed_test()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() < 56:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        try:
            from common.fluent_icons import animate_dialog_entrance
            animate_dialog_entrance(self, duration_ms=155)
        except Exception:
            pass

    def _init_ui(self):
        from common.fluent_icons import fluent_icon, fluent_pixmap
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)

        self._root_card = QFrame(self)
        self._root_card.setObjectName("UpdateDialogRoot")
        outer.addWidget(self._root_card)

        main_layout = QVBoxLayout(self._root_card)
        main_layout.setContentsMargins(22, 18, 22, 18)
        main_layout.setSpacing(12)

        # 0. Frameless WinUI 3 Title Row
        top_bar = QHBoxLayout()
        top_bar.setSpacing(10)
        ico_top = QLabel(self._root_card)
        ico_top.setPixmap(fluent_pixmap("cloud", "#60CDFF" if self.is_dark else "#0067C0", size=18))
        top_bar.addWidget(ico_top)
        lbl_win_title = QLabel("软件在线更新", self._root_card)
        lbl_win_title.setStyleSheet("font-size: 14px; font-weight: 700; background: transparent; border: none;")
        top_bar.addWidget(lbl_win_title)
        top_bar.addStretch()
        self.btn_top_close = QPushButton(self._root_card)
        self.btn_top_close.setObjectName("TopCloseBtn")
        self.btn_top_close.setIcon(fluent_icon("close", "#B3B3B3" if self.is_dark else "#555555", size=14))
        self.btn_top_close.setFixedSize(30, 30)
        self.btn_top_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_top_close.clicked.connect(self._on_close_clicked)
        top_bar.addWidget(self.btn_top_close)
        main_layout.addLayout(top_bar)

        # 1. Header Card (App Icon, Title, Current Version)
        h_card = QFrame(self._root_card)
        h_card.setObjectName("HeaderCard")
        h_layout = QHBoxLayout(h_card)
        h_layout.setContentsMargins(14, 12, 14, 12)
        h_layout.setSpacing(12)

        icon_lbl = QLabel(h_card)
        icon_lbl.setFixedSize(40, 40)
        app_icon_p = Path(__file__).resolve().parent / "assets" / "app_icon.png"
        if app_icon_p.exists():
            icon_lbl.setPixmap(QPixmap(str(app_icon_p)).scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        h_layout.addWidget(icon_lbl)

        title_vbox = QVBoxLayout()
        title_vbox.setSpacing(2)
        lbl_app_name = QLabel(f"{APP_NAME} · 版本管理", h_card)
        lbl_app_name.setStyleSheet("font-size: 15px; font-weight: 700; background: transparent; border: none;")
        self.lbl_current_ver = QLabel(f"当前安装版本: v{APP_VERSION}", h_card)
        self.lbl_current_ver.setStyleSheet(f"font-size: 12px; color: {'#B8B8B8' if self.is_dark else '#555555'}; background: transparent; border: none;")
        title_vbox.addWidget(lbl_app_name)
        title_vbox.addWidget(self.lbl_current_ver)
        h_layout.addLayout(title_vbox, 1)

        # Status badge
        self.badge_status = QLabel("正在检查最新版本...", h_card)
        self.badge_status.setStyleSheet("font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 6px;")
        h_layout.addWidget(self.badge_status)
        main_layout.addWidget(h_card)

        # 2. Release Selection Row
        ver_row = QHBoxLayout()
        ver_row.setSpacing(10)
        lbl_sel = QLabel("选择更新版本:", self._root_card)
        lbl_sel.setObjectName("StrongLabel")
        lbl_sel.setFixedWidth(92)
        ver_row.addWidget(lbl_sel)

        self.combo_versions = QComboBox(self._root_card)
        self.combo_versions.setMinimumHeight(34)
        self.combo_versions.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.combo_versions.currentIndexChanged.connect(self._on_version_selected)
        ver_row.addWidget(self.combo_versions, 1)

        self.btn_refresh = QPushButton("重新检查", self._root_card)
        self.btn_refresh.setIcon(fluent_icon("refresh", "#EAEAEA" if self.is_dark else "#1F1F1F", size=14))
        self.btn_refresh.setMinimumHeight(34)
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(self._start_fetch_releases)
        ver_row.addWidget(self.btn_refresh)

        main_layout.addLayout(ver_row)

        # 3. Release Metadata Row (Date & Size — never clips)
        self.meta_box = QHBoxLayout()
        self.meta_box.setSpacing(14)
        self.lbl_rel_date = QLabel("发布时间: --", self._root_card)
        self.lbl_rel_date.setStyleSheet(f"font-size: 12px; color: {'#C6C6C6' if self.is_dark else '#555555'};")
        self.lbl_rel_size = QLabel("安装包大小: --", self._root_card)
        self.lbl_rel_size.setStyleSheet(f"font-size: 12px; color: {'#C6C6C6' if self.is_dark else '#555555'};")
        self.lbl_rel_size.setWordWrap(True)
        self.meta_box.addWidget(self.lbl_rel_date, 0)
        self.meta_box.addWidget(self.lbl_rel_size, 1)
        main_layout.addLayout(self.meta_box)

        # 4. Changelog Text Area
        lbl_notes = QLabel("版本更新日志与特性", self._root_card)
        lbl_notes.setObjectName("StrongLabel")
        main_layout.addWidget(lbl_notes)

        self.text_notes = QTextBrowser(self._root_card)
        self.text_notes.setOpenExternalLinks(True)
        self.text_notes.setMinimumHeight(145)
        main_layout.addWidget(self.text_notes, 1)

        # 5. Mirror Sources & Settings Card
        settings_card = QFrame(self._root_card)
        settings_card.setObjectName("SettingsCard")
        s_layout = QVBoxLayout(settings_card)
        s_layout.setContentsMargins(14, 12, 14, 12)
        s_layout.setSpacing(8)

        mirror_row = QHBoxLayout()
        mirror_row.setSpacing(8)
        lbl_mirror = QLabel("下载加速镜像源:", settings_card)
        lbl_mirror.setObjectName("StrongLabel")
        lbl_mirror.setFixedWidth(112)
        mirror_row.addWidget(lbl_mirror)

        self.combo_mirror = QComboBox(settings_card)
        self.combo_mirror.setMinimumHeight(32)
        self.combo_mirror.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for m in MIRROR_SOURCES:
            self.combo_mirror.addItem(m["name"], m["id"])

        saved_mirror_id = self.updater_cfg.get("mirror_id", "auto")
        idx_m = self.combo_mirror.findData(saved_mirror_id)
        if idx_m >= 0:
            self.combo_mirror.setCurrentIndex(idx_m)
        self.combo_mirror.currentIndexChanged.connect(self._on_mirror_selection_changed)
        mirror_row.addWidget(self.combo_mirror, 1)

        self.btn_speed_test = QPushButton("重新测速", settings_card)
        self.btn_speed_test.setIcon(fluent_icon("bolt", "#EAEAEA" if self.is_dark else "#1F1F1F", size=13))
        self.btn_speed_test.setFixedWidth(104)
        self.btn_speed_test.setMinimumHeight(32)
        self.btn_speed_test.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_speed_test.setToolTip("重新对所有镜像加速节点发起并行测速，并自动优选最快节点")
        self.btn_speed_test.clicked.connect(self.start_mirror_speed_test)
        mirror_row.addWidget(self.btn_speed_test)
        s_layout.addLayout(mirror_row)

        self.lbl_mirror_status = QLabel("正在自动测试各镜像源延迟并优选最快可用节点...", settings_card)
        self.lbl_mirror_status.setStyleSheet(f"font-size: 12px; color: {'#6CCB5F' if self.is_dark else '#0F7B0F'}; font-weight: 600;")
        s_layout.addWidget(self.lbl_mirror_status)

        auto_row = QHBoxLayout()
        self.chk_auto_check = QCheckBox("每次开启软件自动在后台检查更新（发现新版将在主页顶部提示）", settings_card)
        self.chk_auto_check.setChecked(self.updater_cfg.get("auto_check", True))
        self.chk_auto_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_auto_check.stateChanged.connect(self._save_options)
        auto_row.addWidget(self.chk_auto_check)
        auto_row.addStretch()
        s_layout.addLayout(auto_row)

        main_layout.addWidget(settings_card)

        # 6. Download Progress Bar Area (Hidden by default)
        self.progress_frame = QFrame(self._root_card)
        self.progress_frame.setVisible(False)
        p_layout = QVBoxLayout(self.progress_frame)
        p_layout.setContentsMargins(0, 4, 0, 4)
        p_layout.setSpacing(6)

        self.lbl_progress = QLabel("准备下载...", self.progress_frame)
        self.lbl_progress.setStyleSheet("font-size: 12px; font-weight: 600;")
        p_layout.addWidget(self.lbl_progress)

        self.bar_download = QProgressBar(self.progress_frame)
        self.bar_download.setRange(0, 100)
        self.bar_download.setValue(0)
        self.bar_download.setMinimumHeight(8)
        self.bar_download.setMaximumHeight(8)
        self.bar_download.setTextVisible(False)
        p_layout.addWidget(self.bar_download)
        main_layout.addWidget(self.progress_frame)

        # 7. Bottom Action Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_web = QPushButton("Release 网页", self._root_card)
        self.btn_web.setIcon(fluent_icon("external_link", "#EAEAEA" if self.is_dark else "#1F1F1F", size=14))
        self.btn_web.setMinimumHeight(36)
        self.btn_web.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_web.setToolTip("在浏览器中打开 GitHub Release 发布页面")
        self.btn_web.clicked.connect(self._open_web_releases)
        btn_row.addWidget(self.btn_web)

        btn_row.addStretch()

        self.btn_download_full = QPushButton("完整包安装", self._root_card)
        self.btn_download_full.setMinimumHeight(36)
        self.btn_download_full.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_download_full.setVisible(False)
        self.btn_download_full.clicked.connect(self._start_full_download)
        btn_row.addWidget(self.btn_download_full)

        self.btn_download = QPushButton("立即下载安装", self._root_card)
        self.btn_download.setIcon(fluent_icon("download", "#FFFFFF", size=14))
        self.btn_download.setObjectName("PrimaryButton")
        self.btn_download.setMinimumHeight(36)
        self.btn_download.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self._start_download)
        btn_row.addWidget(self.btn_download)

        self.btn_close = QPushButton("关闭", self._root_card)
        self.btn_close.setMinimumHeight(36)
        self.btn_close.setMinimumWidth(76)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self._on_close_clicked)
        btn_row.addWidget(self.btn_close)

        main_layout.addLayout(btn_row)

    def _save_options(self):
        self.updater_cfg["mirror_id"] = self.combo_mirror.currentData()
        self.updater_cfg["auto_check"] = self.chk_auto_check.isChecked()
        save_updater_config(self.updater_cfg)

    def _get_mirror_name(self, mirror_id: str) -> str:
        for m in MIRROR_SOURCES:
            if m["id"] == mirror_id:
                # Return clean short title
                name = m["name"]
                m_clean = re.sub(r'\s*\(.*?\)', '', name).strip()
                return m_clean
        return mirror_id

    def _on_mirror_selection_changed(self):
        self._save_options()
        cur_id = self.combo_mirror.currentData()
        if cur_id == "auto":
            best_info = self.mirror_speed_results.get(self.best_mirror_id, {})
            lat = best_info.get("latency", 0)
            self.lbl_mirror_status.setText(f"智能测速优选已锁定最快可用节点: [{self._get_mirror_name(self.best_mirror_id)}] (延迟 {lat}ms · 即开即下)")
        elif cur_id in self.mirror_speed_results:
            info = self.mirror_speed_results[cur_id]
            if info.get("ok"):
                self.lbl_mirror_status.setText(f"当前手动指定节点 [{self._get_mirror_name(cur_id)}] 连接正常 (延迟 {info['latency']}ms)")
            else:
                self.lbl_mirror_status.setText(f"当前手动指定节点不可用或超时！下载时将自动无缝故障转移至备用可用节点")

    def start_mirror_speed_test(self):
        """Starts asynchronous concurrent testing of all candidate mirrors."""
        if self.speed_test_worker and self.speed_test_worker.isRunning():
            return

        test_url = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/v{APP_VERSION}/DM-BOX.exe"
        if self.selected_asset and self.selected_asset.get("browser_download_url"):
            test_url = self.selected_asset["browser_download_url"]

        self.btn_speed_test.setEnabled(False)
        self.lbl_mirror_status.setText("正在自动测试各镜像源延迟并优选最快可用节点...")

        self.speed_test_worker = MirrorSpeedTestWorker(MIRROR_SOURCES, test_url)
        self.speed_test_worker.node_tested.connect(self._on_speed_test_node_tested)
        self.speed_test_worker.finished.connect(self._on_speed_test_finished)
        self.speed_test_worker.start()

    def _on_speed_test_node_tested(self, mirror_id: str, latency: int, ok: bool):
        idx = self.combo_mirror.findData(mirror_id)
        if idx >= 0:
            base_m = next((m for m in MIRROR_SOURCES if m["id"] == mirror_id), None)
            if base_m:
                clean_name = re.sub(r'\s*\(.*?\)', '', base_m["name"]).strip()
                if ok:
                    tag = "极速" if latency <= 600 else "良好" if latency <= 1500 else "较慢"
                    self.combo_mirror.setItemText(idx, f"{clean_name} ({latency}ms · {tag})")
                else:
                    self.combo_mirror.setItemText(idx, f"{clean_name} (连接超时/不可用)")

    def _on_speed_test_finished(self, results: dict, best_id: str):
        self.mirror_speed_results = results
        self.best_mirror_id = best_id
        self.btn_speed_test.setEnabled(True)

        best_info = results.get(best_id, {})
        best_lat = best_info.get("latency", 0)

        # Update auto option text
        idx_auto = self.combo_mirror.findData("auto")
        if idx_auto >= 0:
            self.combo_mirror.setItemText(idx_auto, f"智能测速优选 (已自动优选: {self._get_mirror_name(best_id)} · {best_lat}ms)")

        # Update status message
        cur_id = self.combo_mirror.currentData()
        if cur_id == "auto":
            self.lbl_mirror_status.setText(f"测速完成！智能优选已锁定最快可用节点: [{self._get_mirror_name(best_id)}] (延迟 {best_lat}ms · 即开即下)")
        elif cur_id in results and results[cur_id].get("ok"):
            self.lbl_mirror_status.setText(f"当前手动指定节点 [{self._get_mirror_name(cur_id)}] 连接正常 (延迟 {results[cur_id]['latency']}ms)")
        else:
            self.lbl_mirror_status.setText(f"当前手动指定节点不可用！下载时将自动无缝故障转移至可用节点: [{self._get_mirror_name(best_id)}]")

    def _get_download_candidate_urls(self, download_url: str) -> List[str]:
        cur_id = self.combo_mirror.currentData()
        candidates = []

        def make_url(prefix: str) -> str:
            if not prefix:
                return download_url
            return f"{prefix.rstrip('/')}/{download_url.lstrip('/')}"

        # 1. If user explicitly selected a specific mirror (and not auto), put it first
        if cur_id != "auto":
            for m in MIRROR_SOURCES:
                if m["id"] == cur_id and m["id"] != "auto":
                    candidates.append(make_url(m["prefix"]))
                    break

        # 2. Add best mirror from speed test
        best_m = next((m for m in MIRROR_SOURCES if m["id"] == self.best_mirror_id), None)
        if best_m:
            url = make_url(best_m["prefix"])
            if url not in candidates:
                candidates.append(url)

        # 3. Add other working mirrors sorted by lowest latency
        tested_ok = [
            (m_id, data["latency"])
            for m_id, data in self.mirror_speed_results.items()
            if data.get("ok") and m_id != cur_id and m_id != self.best_mirror_id
        ]
        tested_ok.sort(key=lambda x: x[1])
        for m_id, _ in tested_ok:
            m = next((item for item in MIRROR_SOURCES if item["id"] == m_id), None)
            if m:
                url = make_url(m["prefix"])
                if url not in candidates:
                    candidates.append(url)

        # 4. Add any remaining defined mirrors as fallback
        for m in MIRROR_SOURCES:
            if m["id"] != "auto":
                url = make_url(m["prefix"])
                if url not in candidates:
                    candidates.append(url)

        # 5. Always ensure direct GitHub download URL is in the fallback list
        if download_url not in candidates:
            candidates.append(download_url)

        return candidates

    def _apply_style(self):
        from common.fluent_icons import fluent_controls_qss, fluent_palette
        pal = fluent_palette(self.is_dark)
        bg_color = pal["bg0"]
        card_bg = "#2B2B2B" if self.is_dark else "#FFFFFF"
        card_border = "#3A3A3A" if self.is_dark else "#E3E3E3"
        text_color = pal["text"]

        if self.is_dark:
            self.badge_status.setStyleSheet(
                "color: #6CCB5F; background-color: rgba(108, 203, 95, 0.14); "
                "border: 1px solid rgba(108, 203, 95, 0.30); padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 700;"
            )
        else:
            self.badge_status.setStyleSheet(
                "color: #0F7B0F; background-color: #ECFDF5; "
                "border: 1px solid #A7F3D0; padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 700;"
            )

        self.setStyleSheet(
            fluent_controls_qss(self.is_dark) + f"""
            QFrame#UpdateDialogRoot {{
                background-color: {bg_color};
                border: 1px solid {pal['border_strong']};
                border-radius: 10px;
                color: {text_color};
                font-family: 'Microsoft YaHei UI', 'Segoe UI', sans-serif;
            }}
            QFrame#HeaderCard, QFrame#SettingsCard {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 8px;
            }}
            QLabel {{
                color: {text_color};
                background: transparent;
                border: none;
            }}
            QLabel#StrongLabel {{
                font-size: 12px;
                font-weight: 700;
                color: {text_color};
            }}
            QTextBrowser {{
                background-color: {card_bg};
                color: {text_color};
                border: 1px solid {card_border};
                border-radius: 8px;
                padding: 12px;
            }}
            QPushButton {{
                background-color: {pal['bg2']};
                color: {text_color};
                border: 1px solid {pal['border_strong']};
                border-radius: 6px;
                padding: 6px 14px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: {pal['hover']};
                border-color: {pal['accent']};
            }}
            QPushButton#TopCloseBtn {{
                background: transparent;
                border: none;
                border-radius: 6px;
                padding: 0px;
            }}
            QPushButton#TopCloseBtn:hover {{
                background-color: #C42B1C;
            }}
            QProgressBar {{
                background-color: {'#383838' if self.is_dark else '#E3E3E3'};
                border: none;
                border-radius: 4px;
            }}
            QProgressBar::chunk {{
                background-color: {pal['accent']};
                border-radius: 4px;
            }}
            QPushButton#PrimaryButton {{
                background-color: {pal['accent_solid']};
                color: #FFFFFF;
                border: none;
                font-weight: 600;
            }}
            QPushButton#PrimaryButton:hover {{
                background-color: {pal['accent_hover']};
            }}
            QPushButton#PrimaryButton:disabled {{
                background-color: {'#383838' if self.is_dark else '#D8D8D8'};
                color: {pal['text_muted']};
            }}
        """
        )

    def _start_fetch_releases(self):
        self.btn_refresh.setEnabled(False)
        self.badge_status.setText("正在查询 GitHub Releases...")
        self.badge_status.setStyleSheet("color: #EAB308; background-color: #713F12; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;" if self.is_dark else "color: #D97706; background-color: #FEF3C7; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;")

        self.fetch_worker = CheckUpdateWorker()
        self.fetch_worker.finished.connect(self._on_releases_fetched)
        self.fetch_worker.start()

    def _on_releases_fetched(self, success: bool, releases: list, err: str):
        self.btn_refresh.setEnabled(True)
        if not success or not releases:
            self.badge_status.setText("获取失败")
            self.badge_status.setStyleSheet("color: #EF4444; background-color: #450A0A; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;" if self.is_dark else "color: #DC2626; background-color: #FEE2E2; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;")
            self.text_notes.setHtml(f"<p style='color: #EF4444;'><b>获取版本列表失败:</b> {err}</p><p>请检查网络连接或稍后点击『重新检查』。</p>")
            return

        self.releases_data = releases
        self.combo_versions.blockSignals(True)
        self.combo_versions.clear()

        latest_rel = releases[0]
        latest_tag = latest_rel.get("tag_name", "")
        has_new = parse_version_tuple(latest_tag) > parse_version_tuple(APP_VERSION)

        if has_new:
            self.badge_status.setText(f"发现新版本 ({latest_tag})")
            self.badge_status.setStyleSheet("color: #FBBF24; background-color: #78350F; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;" if self.is_dark else "color: #B45309; background-color: #FEF3C7; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;")
        else:
            self.badge_status.setText(f"已是最新版本 (v{APP_VERSION})")
            self.badge_status.setStyleSheet("color: #8FE3B0; background-color: #1E3A2F; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;" if self.is_dark else "color: #16A34A; background-color: #DCFCE7; padding: 4px 10px; border-radius: 8px; font-size: 12px; font-weight: 700;")

        for idx, r in enumerate(releases):
            tag = r.get("tag_name", "Unknown")
            name = r.get("name", "")
            display_text = f"{tag}"
            if idx == 0:
                display_text += " (最新)"
            if name and name != tag:
                display_text += f" · {name}"
            self.combo_versions.addItem(display_text, r)

        self.combo_versions.blockSignals(False)

        # Select top release by default
        if self.combo_versions.count() > 0:
            self.combo_versions.setCurrentIndex(0)
            self._on_version_selected(0)

    def _is_downloading(self) -> bool:
        return self._active_download_kind is not None

    def _set_download_controls_enabled(self, enabled: bool):
        self.btn_refresh.setEnabled(enabled)
        self.combo_versions.setEnabled(enabled)
        self.combo_mirror.setEnabled(enabled)
        self.btn_speed_test.setEnabled(enabled)
        self.btn_close.setText("关闭" if enabled else "取消下载")
        if not enabled:
            self.btn_download.setEnabled(False)
            self.btn_download_full.setEnabled(False)
        else:
            self._refresh_action_buttons()

    def _refresh_action_buttons(self):
        """Update primary & full-installer action buttons cleanly without racing downloads."""
        if self._is_downloading():
            return

        if not self.selected_release:
            self.btn_download.setEnabled(False)
            self.btn_download.setText("暂无可用版本")
            self.btn_download_full.setVisible(False)
            return

        tag = self.selected_release.get("tag_name", "")
        has_exe = bool(self.selected_asset)
        exe_mb = (self.selected_asset.get("size", 0) / (1024 * 1024)) if has_exe else 0.0
        plan = self.incremental_plan

        if self._plan_pending:
            self.btn_download.setEnabled(False)
            self.btn_download.setText("🔍 正在计算增量差异...")
            self.btn_download.setToolTip("正在对比本地文件与目标版本清单，计算完成后可启用增量更新")
            if has_exe:
                self.btn_download_full.setVisible(True)
                self.btn_download_full.setEnabled(True)
                self.btn_download_full.setText(f"完整包安装 ({exe_mb:.1f} MB)")
                self.btn_download_full.setToolTip("不等待增量检测，直接下载完整 DM-BOX.exe 安装包进行全量更新")
            else:
                self.btn_download_full.setVisible(False)
            return

        if plan and plan.get("mode") == "incremental":
            inc_mb = max(0.01, plan.get("download_bytes", 0) / (1024 * 1024))
            changed_n = len(plan.get("changed_files") or [])
            pack_names = ", ".join(p.get("name", "") for p in (plan.get("packs_to_download") or []))
            self.btn_download.setEnabled(True)
            self.btn_download.setText(f"增量更新到 {tag} (~{inc_mb:.2f} MB)")
            self.btn_download.setToolTip(f"仅下载 {changed_n} 个差异文件 ({pack_names})，校验 SHA-256 后自动热替换")
            if has_exe:
                self.btn_download_full.setVisible(True)
                self.btn_download_full.setEnabled(True)
                self.btn_download_full.setText(f"完整包安装 ({exe_mb:.1f} MB)")
                self.btn_download_full.setToolTip("改用完整 DM-BOX.exe 安装向导进行全量覆盖安装")
            else:
                self.btn_download_full.setVisible(False)
            return

        if plan and plan.get("mode") == "up_to_date":
            self.btn_download.setEnabled(False)
            self.btn_download.setText(f"已同步 {tag} (无需增量)")
            self.btn_download.setToolTip(plan.get("reason", "本地文件已与目标版本完全一致"))
            if has_exe:
                self.btn_download_full.setVisible(True)
                self.btn_download_full.setEnabled(True)
                self.btn_download_full.setText(f"完整包重装 ({exe_mb:.1f} MB)")
                self.btn_download_full.setToolTip("如需修复或全新覆盖，可下载完整 DM-BOX.exe 安装包")
            else:
                self.btn_download_full.setVisible(False)
            return

        # Full-only fallback (release lacks manifest, or runtime changed / delta too large)
        self.btn_download_full.setVisible(False)
        if has_exe:
            self.btn_download.setEnabled(True)
            cmp_target = parse_version_tuple(tag)
            cmp_cur = parse_version_tuple(APP_VERSION)
            if cmp_target > cmp_cur:
                self.btn_download.setText(f"完整包更新到 {tag} ({exe_mb:.1f} MB)")
            elif cmp_target == cmp_cur:
                self.btn_download.setText(f"完整包重装 {tag} ({exe_mb:.1f} MB)")
            else:
                self.btn_download.setText(f"完整包回退到 {tag} ({exe_mb:.1f} MB)")
            self.btn_download.setToolTip((plan or {}).get("reason") or "下载完整 DM-BOX.exe 安装向导")
        else:
            self.btn_download.setEnabled(False)
            self.btn_download.setText("暂无可用安装程序")
            self.btn_download.setToolTip("")

    def _on_version_selected(self, index: int):
        if index < 0 or index >= len(self.releases_data):
            return

        release = self.combo_versions.itemData(index)
        if not release:
            return

        self.selected_release = release
        tag = release.get("tag_name", "")
        pub_at = release.get("published_at", "")
        if pub_at:
            pub_at = pub_at.replace("T", " ").replace("Z", "")
        self.lbl_rel_date.setText(f"发布时间: <b>{pub_at}</b>")

        # Find DM-BOX.exe and update-manifest.json assets
        assets = release.get("assets", [])
        installer_asset = None
        manifest_asset = None
        for a in assets:
            a_name = a.get("name", "").lower()
            if installer_asset is None and a_name.endswith(".exe"):
                installer_asset = a
            elif a_name == MANIFEST_FILENAME:
                manifest_asset = a

        self.selected_asset = installer_asset
        self.selected_manifest_asset = manifest_asset
        self.incremental_plan = None
        self.remote_manifest = {}
        self._plan_pending = False

        if self.plan_worker and self.plan_worker.isRunning():
            self.plan_worker.cancel()

        exe_mb = (installer_asset.get("size", 0) / (1024 * 1024)) if installer_asset else 0.0
        if installer_asset:
            self.lbl_rel_size.setText(f"安装包: <b>{installer_asset.get('name')}</b> ({exe_mb:.2f} MB)")
        else:
            self.lbl_rel_size.setText("安装包: <span style='color: #EF4444;'>未随此版本提供 exe</span>")

        # If release includes incremental manifest, asynchronously compute file diff plan
        if manifest_asset and manifest_asset.get("browser_download_url"):
            self._plan_pending = True
            if installer_asset:
                self.lbl_rel_size.setText(f"🔍 正在计算增量差异... (完整包 {exe_mb:.2f} MB)")
            else:
                self.lbl_rel_size.setText("🔍 正在计算增量差异...")
            manifest_urls = self._get_download_candidate_urls(manifest_asset["browser_download_url"])
            self.plan_worker = PlanIncrementalUpdateWorker(
                tag=tag,
                manifest_urls=manifest_urls,
                app_dir=APP_ROOT,
                release_assets=assets,
                full_exe_size=int(installer_asset.get("size") or 0) if installer_asset else 0,
            )
            self.plan_worker.finished.connect(self._on_incremental_plan_ready)
            self.plan_worker.start()

        self._refresh_action_buttons()

        # Render release notes
        body = release.get("body", "")
        html = markdown_to_html(body, is_dark=self.is_dark)
        self.text_notes.setHtml(html)

    def _on_incremental_plan_ready(self, tag: str, plan: dict, remote_manifest: dict):
        if not self.selected_release or self.selected_release.get("tag_name") != tag:
            return
        self._plan_pending = False
        self.incremental_plan = plan
        self.remote_manifest = remote_manifest or {}
        exe_mb = (self.selected_asset.get("size", 0) / (1024 * 1024)) if self.selected_asset else 0.0
        mode = plan.get("mode", "full")

        if mode == "incremental":
            inc_mb = max(0.01, plan.get("download_bytes", 0) / (1024 * 1024))
            changed_n = len(plan.get("changed_files") or [])
            self.lbl_rel_size.setText(
                f"增量更新: <b>约 {inc_mb:.2f} MB</b> ({changed_n} 个差异文件 · 完整包 {exe_mb:.2f} MB)"
            )
        elif mode == "up_to_date":
            self.lbl_rel_size.setText(
                f"文件一致: <b>本地已与 {tag} 完全同步</b> (完整包 {exe_mb:.2f} MB)"
            )
        else:
            reason = plan.get("reason", "")
            if self.selected_asset:
                self.lbl_rel_size.setText(
                    f"安装包: <b>{self.selected_asset.get('name')}</b> ({exe_mb:.2f} MB) · {reason}"
                )

        # Guard: if a full download was already started explicitly, never re-enable/mutate buttons!
        if not self._is_downloading():
            self._refresh_action_buttons()

    def _start_download(self):
        if self._is_downloading():
            return
        if self._plan_pending:
            return
        if self.incremental_plan and self.incremental_plan.get("mode") == "incremental":
            self._start_incremental_download()
            return
        if self.incremental_plan and self.incremental_plan.get("mode") == "up_to_date":
            return
        self._start_full_download()

    def _start_full_download(self):
        if self._is_downloading():
            return

        if not self.selected_asset:
            ModernDialog.warning(self, "无法下载", "当前选中的版本没有可用的安装包资产 (DM-BOX.exe)。")
            return

        download_url = self.selected_asset.get("browser_download_url")
        if not download_url:
            ModernDialog.warning(self, "下载失败", "安装包下载链接无效。")
            return

        if self._plan_pending and self.plan_worker and self.plan_worker.isRunning():
            self._plan_pending = False
            self.plan_worker.cancel()

        tag = self.selected_release.get("tag_name", "update")
        target_dir = CACHE_ROOT / "updates"
        target_dir.mkdir(parents=True, exist_ok=True)
        dest_path = str(target_dir / f"DM-BOX-{tag}.exe")
        expected_sz = int(self.selected_asset.get("size") or 0)

        # Switch UI to downloading state
        self._active_download_kind = "full"
        self.progress_frame.setVisible(True)
        self.bar_download.setValue(0)
        self.lbl_progress.setText("正在连接下载服务器获取完整安装包...")
        self._set_download_controls_enabled(False)

        candidate_urls = self._get_download_candidate_urls(download_url)
        self.download_worker = DownloadInstallerWorker(candidate_urls, dest_path, expected_size=expected_sz)
        self.download_worker.progress.connect(self._on_download_progress)
        self.download_worker.status_msg.connect(self._on_download_status_msg)
        self.download_worker.finished.connect(self._on_download_finished)
        self.download_worker.start()

    def _on_download_status_msg(self, msg: str):
        self.lbl_progress.setText(f"<span style='color: #F59E0B;'>{msg}</span>")

    def _on_download_progress(self, downloaded: int, total: int, speed: float):
        if total > 0:
            pct = int((downloaded / total) * 100)
            self.bar_download.setValue(pct)
            dl_mb = downloaded / (1024 * 1024)
            tot_mb = total / (1024 * 1024)
            spd_mb = speed / (1024 * 1024)
            self.lbl_progress.setText(f"正在下载: <b>{dl_mb:.1f} MB / {tot_mb:.1f} MB</b> ({pct}%) · 速度: <b>{spd_mb:.2f} MB/s</b>")
        else:
            dl_mb = downloaded / (1024 * 1024)
            self.lbl_progress.setText(f"正在下载: <b>{dl_mb:.1f} MB</b>")

    def _on_download_finished(self, success: bool, file_path: str, err: str):
        self._active_download_kind = None
        self._set_download_controls_enabled(True)

        if not success:
            if err == "用户已取消下载":
                self.lbl_progress.setText("⏹下载已取消。可随时重新点击更新。")
                return
            self.lbl_progress.setText(f"<span style='color: #EF4444;'>下载失败: {err}</span>")
            warn_msg = f"更新安装包下载中断:\n{err}\n\n建议尝试点击『重新测速』或切换不同镜像源后重试。"
            ModernDialog.warning(self, "下载失败", warn_msg)
            return

        self.lbl_progress.setText("完整安装包下载完成！校验通过。")
        self.bar_download.setValue(100)
        self.downloaded_installer_path = file_path

        # Prompt user to launch installer
        confirm = ModernDialog.confirm(
            parent=self,
            title="更新已就绪",
            message="DM工具箱 最新版本安装包已下载完成！\n\n是否立即启动安装向导以完成覆盖更新？",
            bullet_items=[
                f"安装包路径: {file_path}",
                "启动安装向导后，当前 DM工具箱 将自动退出以释放所有文件占用",
                "您的个人设置与扫描缓存将 100% 自动无损保留"
            ],
            confirm_text="立即安装更新",
            cancel_text="稍后手动安装",
            icon_type="info"
        )

        if confirm:
            try:
                CREATE_NEW_PROCESS_GROUP = 0x00000200
                DETACHED_PROCESS = 0x00000008
                creation_flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
                subprocess.Popen([file_path], creationflags=creation_flags)
                self.accept()
                QApplication.quit()
            except Exception as e:
                ModernDialog.warning(self, "启动安装向导失败", f"无法自动启动安装程序:\n{e}\n\n请手动双击运行该文件:\n{file_path}")

    def _start_incremental_download(self):
        if self._is_downloading():
            return
        plan = self.incremental_plan or {}
        packs_raw = plan.get("packs_to_download") or []
        if not packs_raw:
            ModernDialog.warning(self, "增量信息异常", "未找到可下载的增量包，请重试或选择完整包安装。")
            return

        tag = self.selected_release.get("tag_name", "update")
        work_dir = CACHE_ROOT / "updates" / f"inc-{tag}"
        packs_prepared = []
        for p in packs_raw:
            item = dict(p)
            item["candidate_urls"] = self._get_download_candidate_urls(p["url"])
            packs_prepared.append(item)

        self._active_download_kind = "incremental"
        self.progress_frame.setVisible(True)
        self.bar_download.setValue(0)
        self.lbl_progress.setText("正在连接下载服务器获取增量补丁包...")
        self._set_download_controls_enabled(False)

        self.inc_download_worker = DownloadIncrementalWorker(
            packs_with_candidates=packs_prepared,
            changed_files=plan.get("changed_files") or [],
            remote_manifest=self.remote_manifest,
            work_dir=work_dir,
        )
        self.inc_download_worker.progress.connect(self._on_download_progress)
        self.inc_download_worker.status_msg.connect(self._on_download_status_msg)
        self.inc_download_worker.finished.connect(self._on_incremental_download_finished)
        self.inc_download_worker.start()

    def _on_incremental_download_finished(self, success: bool, work_dir_str: str, err: str):
        self._active_download_kind = None
        self._set_download_controls_enabled(True)

        if not success:
            if err == "用户已取消下载":
                self.lbl_progress.setText("⏹增量下载已取消。可随时重新点击更新。")
                return
            self.lbl_progress.setText(f"<span style='color: #EF4444;'>增量更新失败: {err}</span>")
            ModernDialog.warning(self, "增量更新失败", f"增量包下载或校验失败:\n{err}\n\n建议点击『重新测速』后重试，或直接使用完整包安装。")
            return

        self.lbl_progress.setText("增量补丁下载并校验通过！")
        self.bar_download.setValue(100)

        plan = self.incremental_plan or {}
        changed_paths = [f["path"] for f in (plan.get("changed_files") or [])]
        deleted_paths = list(plan.get("deleted_files") or [])
        new_ver = plan.get("version") or self.selected_release.get("tag_name", "")

        confirm = ModernDialog.confirm(
            parent=self,
            title="增量更新已就绪",
            message="增量补丁已完成 SHA-256 校验，是否立即重启并应用更新？",
            bullet_items=[
                f"更新版本: v{str(new_ver).lstrip('vV')}（替换 {len(changed_paths)} 个文件，清理 {len(deleted_paths)} 个旧文件）",
                "主程序将自动退出并完成原子替换（失败自动回滚备份），随后重新启动",
                "您的个人设置、游戏列表与模型缓存 100% 无损保留",
            ],
            confirm_text="立即应用并重启",
            cancel_text="稍后应用",
            icon_type="info",
        )
        if confirm:
            try:
                work_dir = Path(work_dir_str)
                script_file = generate_swap_script(
                    app_dir=APP_ROOT,
                    stage_dir=work_dir / "stage",
                    work_dir=work_dir,
                    changed_paths=changed_paths,
                    deleted_paths=deleted_paths,
                    new_version=new_ver,
                    parent_pid=os.getpid(),
                )
                launch_swap_script(script_file, app_dir=APP_ROOT)
                self.accept()
                QApplication.quit()
            except Exception as e:
                ModernDialog.warning(self, "应用增量更新失败", f"无法启动自动替换脚本:\n{e}")

    def _on_close_clicked(self):
        # If currently downloading, clicking "取消下载" cancels the download without closing dialog
        if self.download_worker and self.download_worker.isRunning():
            self.lbl_progress.setText("⏳ 正在取消下载...")
            self.download_worker.cancel()
            return
        if self.inc_download_worker and self.inc_download_worker.isRunning():
            self.lbl_progress.setText("⏳ 正在取消增量下载...")
            self.inc_download_worker.cancel()
            return
        self.close()

    def closeEvent(self, event):
        # Disconnect worker signals to prevent C++ deleted object crashes on close
        for w in (self.download_worker, self.inc_download_worker):
            if not w:
                continue
            for sig in (w.progress, w.status_msg, w.finished):
                try:
                    sig.disconnect()
                except Exception:
                    pass
            if w.isRunning():
                w.cancel()
                w.wait(2500)

        for w in (self.plan_worker, self.fetch_worker):
            if not w:
                continue
            try:
                w.finished.disconnect()
            except Exception:
                pass
            if w.isRunning():
                w.cancel()
                w.wait(1500)

        if hasattr(self, "speed_test_worker") and self.speed_test_worker:
            try:
                self.speed_test_worker.node_tested.disconnect()
            except Exception:
                pass
            try:
                self.speed_test_worker.finished.disconnect()
            except Exception:
                pass
            if self.speed_test_worker.isRunning():
                self.speed_test_worker.cancel()
                self.speed_test_worker.wait(2500)

        super().closeEvent(event)

    def _open_web_releases(self):
        import webbrowser
        target_url = GITHUB_WEB_RELEASES
        if self.selected_release and self.selected_release.get("html_url"):
            target_url = self.selected_release["html_url"]
        webbrowser.open(target_url)


def show_update_dialog(parent=None, preloaded_releases: Optional[List[Dict[str, Any]]] = None) -> None:
    """Convenience helper to show the update dialog modally."""
    dlg = AppUpdateDialog(parent=parent, preloaded_releases=preloaded_releases)
    dlg.exec()


class SilentUpdateChecker:
    """
    Non-blocking silent update checker for software startup.
    Runs silently in the background and calls callback only when a newer release is found.
    """
    def __init__(self, callback_on_update_found: Callable[[str, List[Dict[str, Any]]], None]):
        self.callback = callback_on_update_found
        self.worker: Optional[CheckUpdateWorker] = None

    def start_check(self):
        cfg = get_updater_config()
        if not cfg.get("auto_check", True):
            return

        self.worker = CheckUpdateWorker()
        self.worker.finished.connect(self._on_check_finished)
        self.worker.start()

    def stop(self, timeout_ms: int = 3000):
        """Cancel a running background check and wait briefly for the thread to exit.

        Without this the QThread can still be running when the window is torn down,
        which crashes the process at shutdown ("QThread: Destroyed while thread is
        still running").
        """
        worker = self.worker
        if worker is None:
            return
        try:
            worker.cancel()
            if worker.isRunning():
                worker.wait(timeout_ms)
        except Exception:
            pass

    def _on_check_finished(self, success: bool, releases: list, err: str):
        if not success or not releases:
            return

        latest_rel = releases[0]
        latest_tag = latest_rel.get("tag_name", "")
        if parse_version_tuple(latest_tag) > parse_version_tuple(APP_VERSION):
            try:
                self.callback(latest_tag, releases)
            except Exception:
                pass
