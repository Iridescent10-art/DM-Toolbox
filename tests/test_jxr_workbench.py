# -*- coding: utf-8 -*-
"""JXR headless backend (ctypes -> JxrNative.dll) + embedded Fluent workbench tests (offscreen)."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DM_DISABLE_AUTO_UPDATE_CHECK", "1")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from apps.app5_jxr import engine

pytestmark = pytest.mark.skipif(not engine.native_available(), reason="JxrNative.dll missing")


def _make_sample_png(path: Path, w: int = 128, h: int = 64) -> None:
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor(190, 110, 40))
    assert img.save(str(path))


def _wait_until(app, cond, timeout_ms: int = 20000) -> bool:
    loop = QEventLoop()
    waited = {"t": 0}

    def tick():
        waited["t"] += 50
        if cond() or waited["t"] >= timeout_ms:
            loop.quit()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(50)
    loop.exec()
    timer.stop()
    return cond()


def test_native_version_and_all_tonemaps(tmp_path):
    app = QApplication.instance() or QApplication(sys.argv)
    assert "libultrahdr 1.5.1" in engine.get_library_version()
    src = tmp_path / "s.png"
    _make_sample_png(src)
    for fmt, ext in ((engine.FORMAT_ULTRAHDR, "jpg"), (engine.FORMAT_PNG, "png")):
        for tm in (0, 1, 2):
            res = engine.convert_file(
                str(src), str(tmp_path / f"o_{fmt}_{tm}.{ext}"),
                engine.ConvertParams(output_format=fmt, tone_map=tm, quality=90, peak_nits=1000),
            )
            assert res.ok, res.message
            assert Path(res.output_path).exists() and Path(res.output_path).stat().st_size > 0
            assert res.width == 128 and res.height == 64


def test_batch_runner_parallel_and_stop(tmp_path):
    app = QApplication.instance() or QApplication(sys.argv)
    srcs = []
    for i in range(6):
        p = tmp_path / f"s{i}.png"
        _make_sample_png(p)
        srcs.append(p)
    results = {}
    done = {}
    batch = engine.ConversionBatch(
        [(i, str(p), str(tmp_path / "out" / f"{i}.jpg")) for i, p in enumerate(srcs)],
        engine.ConvertParams(), concurrency=3,
        on_finished=lambda r, res: results.__setitem__(r, res),
        on_done=lambda s: done.setdefault("s", s),
    )
    batch.start()
    batch.join(30)
    assert done["s"].succeeded == 6 and done["s"].failed == 0
    assert all(r.ok for r in results.values())

    # stop before anything runs -> every task is cancelled safely
    batch2 = engine.ConversionBatch(
        [(i, str(p), str(tmp_path / "out2" / f"{i}.jpg")) for i, p in enumerate(srcs)],
        engine.ConvertParams(), concurrency=1,
    )
    batch2.stop()
    batch2.start()
    batch2.join(30)
    assert batch2.summary.cancelled == 6 and batch2.summary.succeeded == 0

    # invalid file -> failure with detail, no exception
    bad = tmp_path / "bad.jxr"
    bad.write_bytes(b"not a jxr")
    res = engine.convert_file(str(bad), str(tmp_path / "bad.jpg"), engine.ConvertParams())
    assert not res.ok and res.message


def test_jxr_page_workbench_end_to_end(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication(sys.argv)
    import common.config_manager as _cm
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    cfg_root = tmp_path / "appdata" / "ToolboxMaster" / "config"
    cfg_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(_cm, "CONFIG_ROOT", cfg_root)
    from qfluentwidgets import (
        ComboBox, LineEdit, PrimaryPushButton, PushButton, SegmentedWidget, Slider, SwitchButton, TableWidget,
    )
    from dm_ui_core import apply_fluent_theme
    from apps.app5_jxr import fluent_page as fp

    page = fp.JXRModulePage()
    page.ensure_initialized()
    page.resize(1100, 800)
    page.show()
    app.processEvents()

    assert isinstance(page.btn_start, PrimaryPushButton) and page.btn_start.text() == "开始转换"
    assert isinstance(page.btn_stop, PushButton) and page.btn_stop.text() == "停止"
    assert isinstance(page.seg_format, SegmentedWidget)
    assert isinstance(page.combo_tonemap, ComboBox) and page.combo_tonemap.count() == 3
    assert isinstance(page.slider_quality, Slider)
    assert (page.slider_quality.minimum(), page.slider_quality.maximum(), page.slider_quality.value()) == (60, 100, 95)
    assert isinstance(page.combo_peak, ComboBox) and page.combo_peak.count() == 7
    assert isinstance(page.edit_output, LineEdit)
    assert isinstance(page.sw_meta, SwitchButton) and isinstance(page.sw_multi, SwitchButton)
    assert isinstance(page.sw_sdr_hdr, SwitchButton) and isinstance(page.combo_sdr_strength, ComboBox)
    assert page.combo_sdr_strength.count() == len(engine.SDR_STRETCH_NAMES)
    assert not page.combo_sdr_strength.isEnabled()
    assert isinstance(page.table, TableWidget) and page.table.columnCount() == 6
    assert page.combo_conc.count() == max(1, os.cpu_count() or 1)

    # Quality slider & SDR-to-HDR controls follow output format / switch state
    page.sw_sdr_hdr.setChecked(True)
    app.processEvents()
    assert page.combo_sdr_strength.isEnabled()
    page.seg_format.setCurrentItem("png")
    page._on_format_changed("png")
    assert not page.slider_quality.isEnabled()
    assert not page.sw_sdr_hdr.isEnabled() and not page.combo_sdr_strength.isEnabled()
    page.seg_format.setCurrentItem("uhdr")
    page._on_format_changed("uhdr")
    assert page.slider_quality.isEnabled()
    assert page.sw_sdr_hdr.isEnabled() and page.combo_sdr_strength.isEnabled()
    page.sw_sdr_hdr.setChecked(False)
    app.processEvents()
    assert not page.combo_sdr_strength.isEnabled()

    # Custom peak shows the numeric box
    page.combo_peak.setCurrentIndex(6)
    assert not page.edit_peak.isHidden()
    page.edit_peak.setText("1200")
    assert page._peak_value() == 1200.0
    page.combo_peak.setCurrentIndex(0)

    # Queue: add files + folder (recursive), remove, clear
    imgs = tmp_path / "imgs"
    (imgs / "sub").mkdir(parents=True)
    files = []
    for i, d in enumerate((imgs, imgs, imgs / "sub")):
        p = d / f"w{i}.png"
        _make_sample_png(p)
        files.append(p)
    assert page.add_paths([str(files[0])]) == 1
    assert page.add_paths([str(imgs)]) == 2          # folder scan skips the already queued file
    assert page.table.rowCount() == 3 and page.stack.currentWidget() is page.table
    page.table.selectRow(0)
    page.remove_selected()
    assert page.table.rowCount() == 2
    page.clear_queue()
    assert page.table.rowCount() == 0 and page.stack.currentWidget() is page.empty_hint
    page.add_paths([str(imgs)])
    assert page.table.rowCount() == 3

    # Convert with real native backend
    out_dir = tmp_path / "out"
    page.edit_output.setText(str(out_dir))
    page.combo_conc.setCurrentIndex(min(1, page.combo_conc.count() - 1))
    assert page.start_conversion()
    assert not page.btn_start.isEnabled() and page.btn_stop.isEnabled()
    assert _wait_until(app, lambda: page._batch is not None and not page._batch.running and page._processed_count() == 3)
    app.processEvents()
    assert [it["status"] for it in page._items] == ["ok"] * 3
    assert len(list(out_dir.glob("*_uhdr.jpg"))) == 3
    assert page.btn_start.isEnabled() and not page.btn_stop.isEnabled()
    assert page.lbl_progress.text() == "已处理 3 / 3"
    assert page.table.item(0, 2).text() == "成功" and page.table.item(0, 3).text() != ""

    # Settings persisted into %APPDATA%/ToolboxMaster/config/app5_jxr/settings.json
    cfg = fp._config_file()
    assert "ToolboxMaster" in str(cfg) and cfg.exists()

    # Theme switch while page is shown
    apply_fluent_theme("light")
    app.processEvents()
    apply_fluent_theme("dark")
    app.processEvents()

    page.cleanup()
    page.close()


def test_jxr_drag_and_drop_events_and_uipi_dispatch(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication(sys.argv)
    import common.config_manager as _cm
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    cfg_root = tmp_path / "appdata" / "ToolboxMaster" / "config"
    cfg_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(_cm, "CONFIG_ROOT", cfg_root)

    from PySide6.QtCore import QMimeData, QPoint, QUrl, Qt
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent
    from common.win_drop_fix import dispatch_dropped_files
    from launcher.main import DMToolboxWindow

    imgs = []
    for i in range(5):
        p = tmp_path / f"drop_{i}.png"
        _make_sample_png(p)
        imgs.append(p)

    win = DMToolboxWindow()
    win.resize(1200, 800)
    win.show()
    win.navigate_to("jxr_page")
    app.processEvents()

    page = win.pages["jxr_page"].inner_page
    assert page is not None

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(imgs[0]))])
    for target in (page.empty_hint, page.table.viewport(), page.viewport()):
        ev_enter = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(target, ev_enter)
        ev_move = QDragMoveEvent(QPoint(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(target, ev_move)
        assert ev_enter.isAccepted(), f"dragEnter rejected on {type(target).__name__}"
        assert ev_move.isAccepted(), f"dragMove rejected on {type(target).__name__}"

    pt_empty = page.empty_hint.mapTo(win, page.empty_hint.rect().center())
    assert dispatch_dropped_files(win, [str(imgs[0])], pt_empty)
    app.processEvents()
    assert len(page._items) == 1
    assert page.stack.currentWidget() is page.table

    pt_table = page.table.viewport().mapTo(win, page.table.viewport().rect().center())
    assert dispatch_dropped_files(win, [str(imgs[1])], pt_table)
    app.processEvents()
    assert len(page._items) == 2

    pt_header = page.header.mapTo(win, page.header.rect().center())
    assert dispatch_dropped_files(win, [str(imgs[2])], pt_header)
    assert len(page._items) == 3

    assert dispatch_dropped_files(win, [str(imgs[3])], None)
    assert len(page._items) == 4

    prev_out = page.edit_output.text()
    pt_edit = page.edit_output.mapTo(win, page.edit_output.rect().center())
    assert dispatch_dropped_files(win, [str(imgs[4])], pt_edit)
    assert page.edit_output.text() == prev_out
    assert len(page._items) == 5

    page.cleanup()
    win.close()


def test_sdr_to_hdr_inverse_tonemapping(tmp_path):
    import ctypes
    from PIL import Image

    app = QApplication.instance() or QApplication(sys.argv)
    grad = Image.new("RGB", (256, 32))
    px = grad.load()
    for x in range(256):
        for y in range(32):
            px[x, y] = (x, x, x)
    src = tmp_path / "sdr_grad.png"
    grad.save(src)

    dll = engine.load_native()

    def _stat_uhdr(path: Path):
        mean, mx, mn = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
        w, h = ctypes.c_int(), ctypes.c_int()
        err = ctypes.create_unicode_buffer(256)
        code = dll.jxr_uhdr_stat(str(path), ctypes.byref(mean), ctypes.byref(mx), ctypes.byref(mn), ctypes.byref(w), ctypes.byref(h), err, 256)
        assert code == 0, err.value
        return float(mean.value), float(mx.value), float(mn.value)

    # Without SDR->HDR stretch: remains near SDR white (~80 nit)
    out_plain = tmp_path / "plain_uhdr.jpg"
    res_plain = engine.convert_file(
        str(src), str(out_plain),
        engine.ConvertParams(output_format=engine.FORMAT_ULTRAHDR, peak_nits=1000.0, sdr_to_hdr=False),
    )
    assert res_plain.ok, res_plain.message
    _, mx_plain, _ = _stat_uhdr(out_plain)
    assert mx_plain < 100.0

    # With SDR->HDR stretch across all 3 strength presets: highlights expand into HDR while darks stay anchored
    means = []
    for strength in (0, 1, 2):
        out_hdr = tmp_path / f"stretched_{strength}.jpg"
        res_hdr = engine.convert_file(
            str(src), str(out_hdr),
            engine.ConvertParams(
                output_format=engine.FORMAT_ULTRAHDR,
                peak_nits=0.0,  # auto defaults to 1000 nit for SDR
                sdr_to_hdr=True,
                sdr_stretch_strength=strength,
            ),
        )
        assert res_hdr.ok, res_hdr.message
        assert res_hdr.color_space == "sRGB → 伪HDR (scRGB)"
        assert res_hdr.peak_nits == 1000.0
        mean_v, max_v, min_v = _stat_uhdr(out_hdr)
        assert max_v > 800.0, f"expected HDR peak > 800 nit, got {max_v}"
        assert min_v < 5.0, f"expected blacks anchored near 0 nit, got {min_v}"
        means.append(mean_v)
    assert means[0] < means[1] < means[2]

    # Existing HDR source (128bppRGBAFloat scRGB FP32 > 85 nit) skips synthetic stretch
    hdr_tif = tmp_path / "real_hdr.tif"
    rf = Image.new("F", (64, 32), 12.5)
    engine._write_scrgb_planar_tiff(hdr_tif, 64, 32, rf, rf, rf)
    assert engine._is_hdr_source(str(hdr_tif))
    out_skip = tmp_path / "hdr_skipped.jpg"
    res_skip = engine.convert_file(
        str(hdr_tif), str(out_skip),
        engine.ConvertParams(output_format=engine.FORMAT_ULTRAHDR, peak_nits=1000.0, sdr_to_hdr=True),
    )
    assert res_skip.ok, res_skip.message
    assert res_skip.color_space != "sRGB → 伪HDR (scRGB)"


def _parse_png_chunks(data: bytes):
    import struct

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    chunks = []
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        tag = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        chunks.append((tag, payload))
        pos += 12 + length
        if tag == b"IEND":
            break
    return chunks


def test_hdr_png_third_edition_chunks_and_decode(tmp_path):
    import struct
    import zlib
    from PIL import Image

    # 1) Real scRGB FP32 HDR TIFF -> 16-bit Rec.2020 PQ HDR PNG
    hdr_tif = tmp_path / "hdr_src.tif"
    rf = Image.new("F", (48, 32), 12.5)  # 12.5 * 80 = 1000 nit
    gf = Image.new("F", (48, 32), 6.25)
    bf = Image.new("F", (48, 32), 1.25)
    engine._write_scrgb_planar_tiff(hdr_tif, 48, 32, rf, gf, bf)
    out_hdr_png = tmp_path / "out_hdr.png"
    res1 = engine.convert_file(
        str(hdr_tif), str(out_hdr_png),
        engine.ConvertParams(output_format=engine.FORMAT_HDR_PNG, preserve_metadata=True),
    )
    assert res1.ok, res1.message
    assert res1.width == 48 and res1.height == 32
    assert "HDR PNG" in res1.color_space
    chunks = dict(_parse_png_chunks(out_hdr_png.read_bytes()))
    w, h, bd, ct, *_ = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    assert (w, h, bd, ct) == (48, 32, 16, 2)
    assert chunks[b"cICP"] == b"\x09\x10\x00\x01"
    assert len(chunks[b"mDCV"]) == 24
    assert len(chunks[b"cLLI"]) == 8
    max_cll, max_fall = struct.unpack(">II", chunks[b"cLLI"])
    # BT.709 (1000, 500, 100) nit -> Rec.2020 R channel ≈ 796.38 nit
    assert 790 * 10000 < max_cll < 805 * 10000 and max_fall > 0
    raw_scan = zlib.decompress(chunks[b"IDAT"])
    assert len(raw_scan) == 32 * (1 + 48 * 6)

    # 2) SDR image with sdr_to_hdr=True -> 16-bit HDR PNG
    sdr_src = tmp_path / "sdr.png"
    _make_sample_png(sdr_src, 64, 48)
    out_sdr_hdr_png = tmp_path / "sdr_to_hdr.png"
    res2 = engine.convert_file(
        str(sdr_src), str(out_sdr_hdr_png),
        engine.ConvertParams(
            output_format=engine.FORMAT_HDR_PNG,
            peak_nits=1200.0,
            sdr_to_hdr=True,
            sdr_stretch_strength=3,
            sdr_knee=0.2,
            sdr_gamma=1.5,
            sdr_blur=1,
        ),
    )
    assert res2.ok, res2.message
    assert res2.color_space == "sRGB → 伪HDR (16-bit HDR PNG)"
    assert res2.peak_nits == 1200.0


def test_advanced_uhdr_parameters_and_resize(tmp_path):
    import ctypes
    from PIL import Image

    src = tmp_path / "big_sdr.png"
    im = Image.new("RGB", (128, 96))
    px = im.load()
    for x in range(128):
        for y in range(96):
            px[x, y] = (min(255, x * 2), min(255, y * 2), 180)
    im.save(src)

    dll = engine.load_native()
    for tm in (0, 1, 2):
        out_jpg = tmp_path / f"adv_tm{tm}.jpg"
        res = engine.convert_file(
            str(src), str(out_jpg),
            engine.ConvertParams(
                output_format=engine.FORMAT_ULTRAHDR,
                tone_map=tm,
                quality=92,
                peak_nits=1000.0,
                multi_channel_gainmap=True,
                sdr_to_hdr=True,
                sdr_stretch_strength=3,
                encode_preset=1,
                gainmap_scale=1,
                gainmap_quality=82,
                gainmap_gamma=1.25,
                max_content_boost=5.0,
                target_display_peak=600.0,
                exposure_ev=0.3,
                saturation=1.15,
                sdr_white_nits=203.0,
                max_dimension=64,
                sdr_knee=0.25,
                sdr_gamma=1.6,
                sdr_blur=3,
            ),
        )
        assert res.ok, res.message
        assert max(res.width, res.height) <= 64
        blob = out_jpg.read_bytes()
        assert b"urn:iso:std:iso:ts:21496:-1" in blob
        assert b"hdrgm:" in blob

        mean, mx, mn = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
        w, h = ctypes.c_int(), ctypes.c_int()
        err = ctypes.create_unicode_buffer(256)
        rc = dll.jxr_uhdr_stat(str(out_jpg), ctypes.byref(mean), ctypes.byref(mx), ctypes.byref(mn),
                               ctypes.byref(w), ctypes.byref(h), err, 256)
        assert rc == 0 and mx.value > 200.0


def test_jxr_page_advanced_panel_and_hdr_png_ui(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication(sys.argv)
    import common.config_manager as _cm
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    cfg_root = tmp_path / "appdata" / "ToolboxMaster" / "config"
    cfg_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(_cm, "CONFIG_ROOT", cfg_root)
    from apps.app5_jxr import fluent_page as fp

    page = fp.JXRModulePage()
    page.ensure_initialized()
    page.resize(1100, 800)
    page.show()
    app.processEvents()

    # Advanced panel starts collapsed; toggle expands and shows Reset button
    assert page.adv_panel.isHidden()
    assert page.btn_reset_adv.isHidden()
    for seg_key in ("uhdr", "hdr_png", "png"):
        assert page.seg_format.widget(seg_key).toolTip()
    for w in (
        page.combo_tonemap, page.slider_quality, page.combo_peak, page.combo_conc,
        page.sw_meta, page.sw_multi, page.sw_sdr_hdr, page.combo_sdr_strength,
        page.combo_enc_preset, page.combo_gm_scale, page.slider_gm_quality,
        page.slider_gm_gamma, page.combo_max_boost, page.combo_target_peak,
        page.slider_exposure, page.slider_saturation, page.combo_sdr_white,
        page.combo_resize, page.slider_sdr_knee, page.slider_sdr_gamma, page.slider_sdr_blur,
    ):
        assert w.toolTip()
    page.btn_toggle_adv.click()
    app.processEvents()
    assert not page.adv_panel.isHidden()
    assert not page.btn_reset_adv.isHidden()

    # Format switching to hdr_png disables JPEG/gainmap/tonemap, keeps SDR-to-HDR enabled
    page.sw_sdr_hdr.setChecked(True)
    page.seg_format.setCurrentItem("hdr_png")
    page._on_format_changed("hdr_png")
    assert page._format_value() == engine.FORMAT_HDR_PNG
    assert not page.combo_tonemap.isEnabled()
    assert not page.slider_quality.isEnabled()
    assert not page.combo_gm_scale.isEnabled()
    assert page.sw_sdr_hdr.isEnabled()
    assert page.slider_sdr_knee.isEnabled()

    # Curve slider automatically switches preset combo to custom (index 3)
    page.slider_sdr_knee.setValue(25)
    app.processEvents()
    assert page.combo_sdr_strength.currentIndex() == 3
    params = page._gather_params()
    assert params is not None
    assert params.output_format == engine.FORMAT_HDR_PNG
    assert abs(params.sdr_knee - 0.25) < 1e-6

    # Reset restores defaults
    page.slider_exposure.setValue(8)
    page.combo_gm_scale.setCurrentIndex(2)
    page._reset_advanced_defaults()
    assert page.slider_exposure.value() == 0
    assert page.combo_gm_scale.currentIndex() == 0
    assert page.combo_sdr_strength.currentIndex() == 0

    # Collapse again
    page.btn_toggle_adv.click()
    app.processEvents()
    assert page.adv_panel.isHidden()

    page.cleanup()
    page.close()

