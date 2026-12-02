# -*- coding: utf-8 -*-
"""
Windows UIPI (User Interface Privilege Isolation) drag-and-drop bridge for elevated Qt windows.

When DM-Toolbox runs as Administrator (High IL), Windows blocks standard-user Explorer
(Medium IL) OLE IDropTarget drag-and-drop with a forbidden cursor. Revoking Qt's OLE
drop target on the top-level HWND, allowing WM_DROPFILES / WM_COPYDATA / WM_COPYGLOBALDATA
via ChangeWindowMessageFilterEx, enabling DragAcceptFiles, and forwarding WM_DROPFILES
into Qt's normal QDragEnterEvent / QDropEvent chain restores drag-and-drop seamlessly.
"""

from __future__ import annotations

import ctypes
import sys
from typing import List, Optional, Tuple

from PySide6.QtCore import QMimeData, QPoint, QPointF, QTimer, QUrl, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QGuiApplication
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QWidget

WM_COPYGLOBALDATA = 0x0049
WM_COPYDATA = 0x004A
WM_DROPFILES = 0x0233
MSGFLT_ALLOW = 1

if sys.platform == "win32":
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL

    _user32.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    _user32.GetPropW.restype = wintypes.HANDLE

    _user32.ChangeWindowMessageFilterEx.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    _user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL

    _ole32.RevokeDragDrop.argtypes = [wintypes.HWND]
    _ole32.RevokeDragDrop.restype = ctypes.c_long

    _shell32.IsUserAnAdmin.argtypes = []
    _shell32.IsUserAnAdmin.restype = wintypes.BOOL

    _shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    _shell32.DragAcceptFiles.restype = None

    _shell32.DragQueryFileW.argtypes = [
        wintypes.HANDLE,
        wintypes.UINT,
        wintypes.LPWSTR,
        wintypes.UINT,
    ]
    _shell32.DragQueryFileW.restype = wintypes.UINT

    _shell32.DragQueryPoint.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.POINT)]
    _shell32.DragQueryPoint.restype = wintypes.BOOL

    _shell32.DragFinish.argtypes = [wintypes.HANDLE]
    _shell32.DragFinish.restype = None
else:
    _user32 = None
    _ole32 = None
    _shell32 = None


def _is_windows_qpa() -> bool:
    try:
        return QGuiApplication.platformName().lower() == "windows"
    except Exception:
        return False


def is_elevated_windows() -> bool:
    """Return True when running on Windows with Administrator privileges."""
    if sys.platform != "win32" or _shell32 is None:
        return False
    try:
        return bool(_shell32.IsUserAnAdmin())
    except Exception:
        return False


def enable_uipi_file_drop(window: QWidget, force: bool = False) -> bool:
    """Switch a top-level window from OLE drop target to UIPI-compatible WM_DROPFILES."""
    if sys.platform != "win32" or _user32 is None or _ole32 is None or _shell32 is None:
        return False
    if not _is_windows_qpa():
        return False
    if not force and not is_elevated_windows():
        return False

    try:
        hwnd = int(window.winId())
    except Exception:
        return False
    if not hwnd or not _user32.IsWindow(hwnd):
        return False

    try:
        _ole32.RevokeDragDrop(hwnd)
    except Exception:
        pass

    for msg_id in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):
        try:
            _user32.ChangeWindowMessageFilterEx(hwnd, msg_id, MSGFLT_ALLOW, None)
        except Exception:
            pass

    try:
        _shell32.DragAcceptFiles(hwnd, True)
    except Exception:
        return False

    window._uipi_drop_hwnd = hwnd
    return True


def ensure_uipi_file_drop(window: QWidget, force: bool = False) -> bool:
    """Idempotently ensure WM_DROPFILES is active if Qt recreated the HWND or OLE target."""
    if sys.platform != "win32" or _user32 is None or not _is_windows_qpa():
        return False
    if not force and not is_elevated_windows():
        return False

    try:
        hwnd = int(window.winId())
    except Exception:
        return False
    if not hwnd:
        return False

    has_ole = False
    try:
        has_ole = bool(_user32.GetPropW(hwnd, "OleDropTargetInterface"))
    except Exception:
        pass

    if hwnd != getattr(window, "_uipi_drop_hwnd", 0) or has_ole:
        return enable_uipi_file_drop(window, force=force)
    return True


def extract_hdrop_payload(hdrop_int: int) -> Tuple[List[str], Optional[Tuple[int, int]]]:
    """Read dropped file paths and client physical drop coordinates from an HDROP handle."""
    if sys.platform != "win32" or _shell32 is None or not hdrop_int:
        return [], None

    hdrop = wintypes.HANDLE(int(hdrop_int))
    paths: List[str] = []
    client_pt: Optional[Tuple[int, int]] = None
    try:
        count = int(_shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0))
        for idx in range(count):
            length = int(_shell32.DragQueryFileW(hdrop, idx, None, 0))
            if length <= 0:
                continue
            buf = ctypes.create_unicode_buffer(length + 1)
            if _shell32.DragQueryFileW(hdrop, idx, buf, length + 1) > 0 and buf.value:
                paths.append(buf.value)

        pt = wintypes.POINT()
        if _shell32.DragQueryPoint(hdrop, ctypes.byref(pt)):
            client_pt = (int(pt.x), int(pt.y))
    finally:
        try:
            _shell32.DragFinish(hdrop)
        except Exception:
            pass
    return paths, client_pt


def dispatch_dropped_files(
    window: QWidget,
    paths: List[str],
    local_pos: Optional[QPoint] = None,
) -> bool:
    """Synthesize QDragEnterEvent/QDropEvent from dropped file paths to matching Qt drop targets."""
    if not paths or window is None:
        return False

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
    seen_targets = set()

    def _try_deliver(target: Optional[QWidget], pos_in_window: Optional[QPoint]) -> bool:
        if target is None:
            return False
        delivery_target = target
        if isinstance(target, QAbstractScrollArea) and target.viewport() is not None:
            delivery_target = target.viewport()

        tid = id(delivery_target)
        if tid in seen_targets:
            return False
        seen_targets.add(tid)

        if not delivery_target.isVisible() or not delivery_target.acceptDrops():
            return False

        if pos_in_window is not None:
            mapped = delivery_target.mapFrom(window, pos_in_window)
            pt = mapped if delivery_target.rect().contains(mapped) else delivery_target.rect().center()
        else:
            pt = delivery_target.rect().center()

        enter_ev = QDragEnterEvent(
            pt,
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(delivery_target, enter_ev)
        if not enter_ev.isAccepted():
            return False

        drop_ev = QDropEvent(
            QPointF(pt),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(delivery_target, drop_ev)
        return True

    if local_pos is not None:
        cur = window.childAt(local_pos)
        while cur is not None:
            if _try_deliver(cur, local_pos):
                return True
            if cur is window:
                break
            cur = cur.parentWidget()

    active = getattr(window, "_current_page", None)
    if active is not None:
        active = getattr(active, "inner_page", None) or active
    if active is None:
        active = getattr(window, "_page", None)
    if _try_deliver(active, None):
        return True

    return _try_deliver(window, local_pos)


def handle_wm_dropfiles(window: QWidget, event_type, message) -> Optional[Tuple[bool, int]]:
    """Handle Win32 WM_DROPFILES in QWidget.nativeEvent; returns None for all other messages."""
    if sys.platform != "win32":
        return None
    if event_type not in (b"windows_generic_MSG", "windows_generic_MSG"):
        return None
    try:
        msg = wintypes.MSG.from_address(int(message))
    except Exception:
        return None
    if msg.message != WM_DROPFILES:
        return None

    paths, phys_pt = extract_hdrop_payload(msg.wParam)
    local_pos: Optional[QPoint] = None
    if phys_pt is not None:
        try:
            dpr = float(window.devicePixelRatioF() or 1.0)
        except Exception:
            dpr = 1.0
        local_pos = QPoint(int(round(phys_pt[0] / dpr)), int(round(phys_pt[1] / dpr)))

    if paths:
        QTimer.singleShot(
            0,
            lambda w=window, p=list(paths), pos=local_pos: dispatch_dropped_files(w, p, pos),
        )
    return True, 0
