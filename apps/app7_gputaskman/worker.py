# -*- coding: utf-8 -*-
"""
后台实时采样与 JSONL 录制线程 (GpuPollWorker)
===========================================
所有 DXGI / PDH / NVML / ADL / HostSampler 系统调用均严格在工作线程中执行，
杜绝阻塞 PySide6 主 UI 线程。支持：
- 动态调整采样间隔 (0.5s / 1s / 2s / 5s)
- 暂停采样 / 离页自动休眠 (录制中除外)
- 实时写入与上游 CLI 100% 兼容的 JSONL 录制文件
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Optional, TextIO

from PySide6.QtCore import QThread, Signal

from .engine.collector import Collector, enumerate_adapters
from .engine.host import HostSample, HostSampler
from .engine.recovery import LiveCollectors
from .engine.report import to_json_dict


class GpuPollWorker(QThread):
    """后台多显卡与系统内存轮询线程。"""

    sampled = Signal(list, object, str)  # snapshots, host_sample, host_error
    status_changed = Signal(str)
    recording_updated = Signal(bool, int, float, str)  # active, count, elapsed_sec, path

    def __init__(self, interval: float = 1.0, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._wakeup = threading.Event()
        self._stop_flag = False
        self._paused = False
        self._suspended = False
        self._interval = max(0.3, float(interval))

        # JSONL recording state
        self._rec_file: Optional[TextIO] = None
        self._rec_path: str = ""
        self._rec_gpu_index: int = 0
        self._rec_count: int = 0
        self._rec_started_at: float = 0.0

    def set_interval(self, seconds: float) -> None:
        with self._lock:
            self._interval = max(0.3, float(seconds))
        self._wakeup.set()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)
        self._wakeup.set()

    def set_suspended(self, suspended: bool) -> None:
        with self._lock:
            self._suspended = bool(suspended)
        self._wakeup.set()

    def is_recording(self) -> bool:
        with self._lock:
            return self._rec_file is not None

    def start_recording(self, path: str, gpu_index: int = 0) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fh = open(target, "a", encoding="utf-8")
        with self._lock:
            if self._rec_file is not None:
                try:
                    self._rec_file.close()
                except Exception:
                    pass
            self._rec_file = fh
            self._rec_path = str(target)
            self._rec_gpu_index = int(gpu_index)
            self._rec_count = 0
            self._rec_started_at = time.monotonic()
            self._suspended = False
        self.recording_updated.emit(True, 0, 0.0, str(target))
        self._wakeup.set()

    def stop_recording(self) -> tuple[str, int]:
        with self._lock:
            fh = self._rec_file
            path = self._rec_path
            count = self._rec_count
            elapsed = time.monotonic() - self._rec_started_at if self._rec_started_at else 0.0
            self._rec_file = None
            self._rec_path = ""
            self._rec_count = 0
            self._rec_started_at = 0.0
        if fh is not None:
            try:
                fh.flush()
                fh.close()
            except Exception:
                pass
        self.recording_updated.emit(False, count, elapsed, path)
        return path, count

    def stop(self) -> None:
        with self._lock:
            self._stop_flag = True
        self._wakeup.set()

    def _write_record_sample(
        self, snapshots: list, host_sample: Optional[HostSample], host_error: str
    ) -> None:
        with self._lock:
            fh = self._rec_file
            if fh is None:
                return
            idx = self._rec_gpu_index
            if not snapshots:
                return
            snap = snapshots[idx] if 0 <= idx < len(snapshots) else snapshots[0]
            payload = to_json_dict(snap, system=host_sample, system_error=host_error or None)
            try:
                fh.write(json.dumps(payload, default=str, ensure_ascii=False) + "\n")
                fh.flush()
                self._rec_count += 1
                cnt = self._rec_count
                elapsed = time.monotonic() - self._rec_started_at
                rec_path = self._rec_path
            except Exception:
                return
        self.recording_updated.emit(True, cnt, elapsed, rec_path)

    def run(self) -> None:
        host_sampler: Optional[HostSampler] = None
        host_error = ""
        try:
            host_sampler = HostSampler()
            host_sampler.sample()  # prime CPU delta
        except Exception as exc:
            host_error = str(exc)

        live: Optional[LiveCollectors] = None
        try:
            live = LiveCollectors(
                gpu_index=None,
                collector_factory=Collector,
                discover=enumerate_adapters,
            )
            # 略微等待让 WDDM 速率计数器完成首次基线间隔
            self._wakeup.wait(0.35)
            self._wakeup.clear()

            while True:
                with self._lock:
                    if self._stop_flag:
                        break
                    paused = self._paused
                    suspended = self._suspended
                    recording = self._rec_file is not None
                    interval = self._interval

                if not paused and (not suspended or recording):
                    try:
                        snapshots = live.sample()
                        host_sample: Optional[HostSample] = None
                        cur_host_err = host_error
                        if host_sampler is not None:
                            try:
                                host_sample = host_sampler.sample()
                                cur_host_err = ""
                            except Exception as exc:
                                cur_host_err = str(exc)

                        self._write_record_sample(snapshots, host_sample, cur_host_err)
                        self.sampled.emit(snapshots, host_sample, cur_host_err)
                    except Exception as exc:
                        self.status_changed.emit(f"采样异常: {exc}")

                self._wakeup.wait(interval)
                self._wakeup.clear()
        finally:
            self.stop_recording()
            if live is not None:
                try:
                    live.close()
                except Exception:
                    pass
