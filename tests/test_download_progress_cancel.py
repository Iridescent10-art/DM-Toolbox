# -*- coding: utf-8 -*-
"""
Tests for download progress bar, speed display, and cancellation across:
- common.addon_updater_core (DownloadCancelToken, DownloadSpeedTracker, download_file_resilient)
- apps.app2_mfg.fluent_page (MFGModulePage single & batch updates)
- apps.app6_dlss5.fluent_page (DLSS5ModulePage single, batch, Lecram RT, REFramework)
- common.fluent_dialogs (DMDownloadProgressCard) & common.ui_theme (ModernProgressDialog)
"""

import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

os.environ.setdefault("DM_DISABLE_AUTO_SCAN", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
for p in (ROOT_DIR, ROOT_DIR / "apps" / "app2_mfg"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from PySide6.QtWidgets import QApplication

from common.addon_updater_core import (
    CANCELLED_ERROR_MSG,
    DownloadCancelToken,
    DownloadSpeedTracker,
    download_file_resilient,
    format_download_progress,
    format_speed_text,
)
from common.fluent_dialogs import DMDownloadProgressCard
from common.ui_theme import ModernProgressDialog


def _make_fake_pe(payload: bytes) -> bytes:
    buf = bytearray(b"MZ" + b"\x00" * 0x3A + (0x80).to_bytes(4, "little"))
    buf.extend(b"\x00" * (0x80 - len(buf)))
    buf.extend(b"PE\x00\x00" + b"\x64\x86" + b"\x00" * 64)
    buf.extend(payload)
    if len(buf) < 64 * 1024:
        buf.extend(b"\x00" * (64 * 1024 - len(buf)))
    return bytes(buf)


def test_speed_and_progress_formatting():
    assert format_speed_text(500) == "500 B/s"
    assert format_speed_text(512 * 1024) == "512 KB/s"
    assert format_speed_text(2.5 * 1024 * 1024) == "2.50 MB/s"

    pct, txt = format_download_progress(5 * 1024 * 1024, 10 * 1024 * 1024, 2 * 1024 * 1024)
    assert pct == 50
    assert "5.0 MB / 10.0 MB (50%)" in txt
    assert "2.00 MB/s" in txt

    pct0, txt0 = format_download_progress(3 * 1024 * 1024, 0, 500 * 1024)
    assert pct0 == 0
    assert "3.0 MB" in txt0
    assert "500 KB/s" in txt0

    trk = DownloadSpeedTracker(min_interval=0.05)
    first_spd = trk.update(1024, 10240)
    assert first_spd is not None and first_spd >= 0
    assert trk.update(2048, 10240) is None
    time.sleep(0.06)
    spd = trk.update(10240, 10240)
    assert spd is not None and spd > 0
    # Reset when downloaded shrinks for next file
    spd2 = trk.update(512, 512, force=True)
    assert spd2 is not None


def test_download_file_resilient_cancel_stops_immediately():
    token = DownloadCancelToken()
    attempts = []

    class FakeResp:
        status = 200
        headers = {"Content-Length": str(65536 * 10)}

        def __init__(self):
            self.reads = 0

        def read(self, n):
            self.reads += 1
            if self.reads == 2:
                token.cancel()
            if self.reads > 10:
                return b""
            return b"A" * n

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=30):
        attempts.append(req.full_url)
        return FakeResp()

    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "test.bin"
        with mock.patch("common.addon_updater_core.urllib.request.urlopen", side_effect=fake_urlopen):
            ok, err = download_file_resilient(
                "https://github.com/example/repo/releases/download/v1/a.bin",
                dest,
                cancel_check=token,
            )
        assert not ok
        assert err == CANCELLED_ERROR_MSG
        assert len(attempts) == 1  # Must not try fallback mirrors after user cancels
        assert not dest.exists()
        assert not (dest.with_name(dest.name + ".part")).exists()


def test_fluent_download_progress_card_and_modern_progress_dialog():
    app = QApplication.instance() or QApplication([])

    card = DMDownloadProgressCard()
    assert not card.isVisible()
    card.start_task("测试下载", "阶段 1")
    assert card.isVisible()
    assert card.bar_indet.isVisible()

    card.set_progress(5 * 1024 * 1024, 10 * 1024 * 1024, 2 * 1024 * 1024, stage="正在下载组件")
    assert card.bar_det.isVisible()
    assert not card.bar_indet.isVisible()
    assert card.bar_det.value() == 50
    assert card.lbl_percent.text() == "50%"
    assert "2.00 MB/s" in card.lbl_detail.text()

    # Unknown total switches back to indeterminate while keeping speed text
    card.set_progress(2 * 1024 * 1024, 0, 1024 * 1024)
    assert card.bar_indet.isVisible()
    assert "1.00 MB/s" in card.lbl_detail.text()

    cancelled_hits = []
    card.cancelled.connect(lambda: cancelled_hits.append(True))
    card.btn_cancel.click()
    assert len(cancelled_hits) == 1
    assert not card.btn_cancel.isEnabled()
    assert card.btn_cancel.text() == "正在取消..."

    card.finish_task(hide=True)
    assert not card.isVisible()
    assert card.btn_cancel.isEnabled()
    assert card.btn_cancel.text() == "取消下载"

    dlg = ModernProgressDialog(title="测试", cancelable=True, defer_close_on_cancel=True)
    assert dlg.btn_cancel_op is not None
    assert dlg.btn_cancel_op.text() == "取消下载"
    dlg_cancel_hits = []
    dlg.cancel_requested.connect(lambda: dlg_cancel_hits.append(True))
    dlg.btn_cancel_op.click()
    assert len(dlg_cancel_hits) == 1
    assert dlg.btn_cancel_op.text() == "正在取消..."
    dlg.finish(False, "已取消下载", CANCELLED_ERROR_MSG)
    assert not dlg.btn_cancel_op.isVisible()
    dlg.close()
    app.processEvents()


def test_mfg_fluent_page_progress_and_cancel():
    app = QApplication.instance() or QApplication([])
    from apps.app2_mfg.fluent_page import MFGModulePage

    page = MFGModulePage()
    page.init_ui()
    page.show()
    page._switch_tab("updates")
    app.processEvents()
    assert hasattr(page, "dl_progress_card")
    assert not page.dl_progress_card.isVisible()

    # Simulate batch update ("一键全部更新") with controllable download and cancel
    started_ev = threading.Event()
    allow_finish_ev = threading.Event()

    fake_rels = [{
        "tag_name": "v9.9.9",
        "is_newer": True,
        "assets": [{"name": "test.zip", "browser_download_url": "https://example.com/test.zip"}],
    }]

    def fake_fetch(b, mirror_prefix="", max_results=12):
        return True, fake_rels, ""

    def fake_dl(b, rel, mirror_prefix=None, progress_cb=None, cancel_check=None):
        started_ev.set()
        if progress_cb:
            progress_cb(5 * 1024 * 1024, 10 * 1024 * 1024)
        for _ in range(50):
            if cancel_check and cancel_check():
                return False, CANCELLED_ERROR_MSG
            if allow_finish_ev.is_set():
                break
            time.sleep(0.02)
        return (False, CANCELLED_ERROR_MSG) if (cancel_check and cancel_check()) else (True, "ok")

    page.updater.fetch_available_releases = fake_fetch
    page.updater.download_and_cache = fake_dl

    page._update_all_components()
    assert page.dl_progress_card.isVisible()
    assert started_ev.wait(timeout=3.0)
    time.sleep(0.2)
    app.processEvents()
    assert page.dl_progress_card.bar_det.value() == 50
    assert "B/s" in page.dl_progress_card.lbl_detail.text()

    # Cancel batch update via the progress card button
    page.dl_progress_card.btn_cancel.click()
    deadline = time.time() + 3.0
    while page._batch_running and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()

    assert not page._batch_running
    assert not page.dl_progress_card.isVisible()
    assert page.btn_update_all.isEnabled()

    # Single component download & cancel
    started_ev.clear()
    row = page._comp_rows["dashdogy"]
    row["combo"].addItem("[云端] v9.9.9", userData={"kind": "remote", "tag": "v9.9.9", "release": fake_rels[0]})
    row["combo"].setCurrentIndex(row["combo"].count() - 1)
    page._apply_or_download_component("dashdogy")
    assert page.dl_progress_card.isVisible()
    assert row["btn_apply"].text() == "取消"
    assert started_ev.wait(timeout=3.0)
    time.sleep(0.2)
    app.processEvents()
    assert page.dl_progress_card.bar_det.value() == 50
    assert "50%" in row["status"].text()
    assert "B/s" in row["status"].text()

    row["btn_apply"].click()
    deadline = time.time() + 3.0
    while page._is_downloading() and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()

    assert not page._is_downloading()
    assert not page.dl_progress_card.isVisible()
    assert row["btn_apply"].text() == "应用/下载"
    assert row["status"].text() == "已取消"
    page.close()
    page.cleanup()


def test_dlss5_fluent_page_progress_and_cancel():
    app = QApplication.instance() or QApplication([])
    from apps.app6_dlss5.fluent_page import DLSS5ModulePage

    page = DLSS5ModulePage()
    page.init_ui()
    page.show()
    app.processEvents()
    assert hasattr(page, "dl_progress_card")
    assert hasattr(page, "lecram_dl_card")
    assert hasattr(page, "refw_dl_card")

    started_ev = threading.Event()

    def fake_lecram(mirror_prefix=None, runtime_root=None, progress_cb=None, cancel_check=None):
        started_ev.set()
        if progress_cb:
            progress_cb("Streamline 2.14.16", 2 * 1024 * 1024, 8 * 1024 * 1024)
        for _ in range(50):
            if cancel_check and cancel_check():
                return False, CANCELLED_ERROR_MSG
            time.sleep(0.02)
        return True, "ok"

    with mock.patch("apps.app6_dlss5.fluent_page.ensure_lecram_fg_runtime", side_effect=fake_lecram):
        page._prepare_lecram_rt()
        app.processEvents()
        assert page.lecram_dl_card.isVisible()
        assert started_ev.wait(timeout=3.0)
        time.sleep(0.2)
        app.processEvents()
        assert page.lecram_dl_card.bar_det.value() == 25
        assert "B/s" in page.lecram_dl_card.lbl_detail.text()
        page.lecram_dl_card.btn_cancel.click()
        deadline = time.time() + 3.0
        while page._lecram_cancel_token is not None and time.time() < deadline:
            app.processEvents()
            time.sleep(0.02)
        app.processEvents()

    assert page._lecram_cancel_token is None
    assert not page.lecram_dl_card.isVisible()
    assert page.card_lecram_rt.button.text() == "一键补齐运行库"

    # Test cloud channel batch update cancel
    page._switch_tab("cloud")
    app.processEvents()
    started_ev.clear()
    fake_rels = [{
        "tag_name": "v9.9.9",
        "is_newer": True,
        "url": "https://example.com/a.zip",
        "file": "a.zip",
    }]
    page.model_updater.fetch_available_releases = lambda ch, mirror_prefix=None, max_results=12: (True, fake_rels, "")

    def fake_model_dl(ch, rel, mirror_prefix=None, progress_cb=None, cancel_check=None):
        started_ev.set()
        if progress_cb:
            progress_cb(3 * 1024 * 1024, 6 * 1024 * 1024)
        for _ in range(50):
            if cancel_check and cancel_check():
                return False, CANCELLED_ERROR_MSG
            time.sleep(0.02)
        return True, "ok"

    page.model_updater.download_and_activate = fake_model_dl
    page._update_all_channels()
    app.processEvents()
    assert page.dl_progress_card.isVisible()
    assert started_ev.wait(timeout=3.0)
    time.sleep(0.2)
    app.processEvents()
    assert page.dl_progress_card.bar_det.value() == 50
    assert "B/s" in page.dl_progress_card.lbl_detail.text()
    page.dl_progress_card.btn_cancel.click()
    deadline = time.time() + 3.0
    while page._batch_running and time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()

    assert not page._batch_running
    assert not page.dl_progress_card.isVisible()
    assert page.btn_update_all.isEnabled()

    # Test REFramework cancel
    page._switch_tab("hook_patches")
    app.processEvents()
    with tempfile.TemporaryDirectory() as tmp:
        from apps.app2_mfg.core.models import GameInfo, QualificationStatus
        page.selected_game = GameInfo("RE4", "manual", tmp, tmp, str(Path(tmp) / "re4.exe"), "re4.exe", QualificationStatus.QUALIFIED)
        idx = page.combo_refw.findData("RE4")
        page.combo_refw.setCurrentIndex(idx)
        started_ev.clear()

        def fake_refw(td, gid, mirror_prefix=None, progress_cb=None, cancel_check=None):
            started_ev.set()
            if progress_cb:
                progress_cb(1024 * 1024, 4 * 1024 * 1024)
            for _ in range(50):
                if cancel_check and cancel_check():
                    return False, CANCELLED_ERROR_MSG
                time.sleep(0.02)
            return True, "ok"

        with mock.patch("apps.app6_dlss5.fluent_page.install_reframework", side_effect=fake_refw):
            page._install_reframework()
            app.processEvents()
            assert page.refw_dl_card.isVisible()
            assert page.btn_refw_install.text() == "取消下载"
            assert started_ev.wait(timeout=3.0)
            time.sleep(0.2)
            app.processEvents()
            assert page.refw_dl_card.bar_det.value() == 25
            assert "B/s" in page.refw_dl_card.lbl_detail.text()
            page.refw_dl_card.btn_cancel.click()
            deadline = time.time() + 3.0
            while page._refw_cancel_token is not None and time.time() < deadline:
                app.processEvents()
                time.sleep(0.02)
            app.processEvents()

        assert page._refw_cancel_token is None
        assert not page.refw_dl_card.isVisible()
        assert page.btn_refw_install.text() == "安装 REFramework"

    page.close()
    page.cleanup()
