# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Windows native frame operations used by the shared Chrome manager."""
from __future__ import annotations

import ctypes
import sys
import weakref
from ctypes import wintypes


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _NccalcsizeParams(ctypes.Structure):
    _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]


_WS_POPUP = 0x80000000
_WS_CAPTION = 0x00C00000
_WS_THICKFRAME = 0x00040000
_WS_SYSMENU = 0x00080000
_WS_MINIMIZEBOX = 0x00020000
_WS_MAXIMIZEBOX = 0x00010000
_WS_OVERLAPPEDWINDOW = (
    _WS_CAPTION | _WS_THICKFRAME | _WS_SYSMENU
    | _WS_MINIMIZEBOX | _WS_MAXIMIZEBOX
)

_WM_NCCALCSIZE = 0x0083
_WM_NCHITTEST = 0x0084
_HTCLIENT = 1
_HTCAPTION = 2
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17
_RESIZE_BORDER = 7


def _native_frame_style(style: int) -> int:
    """Keep the Qt client window while restoring Windows' snap/resize styles."""
    return (int(style) & 0xFFFFFFFF & ~_WS_POPUP) | _WS_OVERLAPPEDWINDOW


def _apply_windows_frame(target, *, user32=None, platform_name=None) -> bool:
    """Add the native overlapped-window styles without changing Qt flags."""
    if (platform_name or sys.platform) != "win32":
        return False
    try:
        if user32 is None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
        get_style = getattr(user32, "GetWindowLongPtrW", None)
        set_style = getattr(user32, "SetWindowLongPtrW", None)
        if get_style is None:
            get_style = user32.GetWindowLongW
        if set_style is None:
            set_style = user32.SetWindowLongW
        hwnd = wintypes.HWND(int(target.winId()))
        try:
            get_style.argtypes = (wintypes.HWND, ctypes.c_int)
            get_style.restype = ctypes.c_ssize_t
            set_style.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
            set_style.restype = ctypes.c_ssize_t
            user32.SetWindowPos.argtypes = (
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            )
            user32.SetWindowPos.restype = wintypes.BOOL
        except AttributeError:
            # Test doubles do not expose ctypes function metadata.
            pass

        current = int(get_style(hwnd, -16)) & 0xFFFFFFFF
        updated = _native_frame_style(current)
        set_style(hwnd, -16, updated)
        frame_changed = (
            0x0001  # SWP_NOSIZE
            | 0x0002  # SWP_NOMOVE
            | 0x0004  # SWP_NOZORDER
            | 0x0010  # SWP_NOACTIVATE
            | 0x0020  # SWP_FRAMECHANGED
        )
        return bool(user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, frame_changed))
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _native_message_hwnd(message) -> int:
    """Read the HWND field exposed by ctypes.wintypes.MSG."""
    return int(message.hWnd or 0)


def _set_maximized_work_area(message, *, user32=None) -> bool:
    """Use the monitor work area as the client rect for maximized windows."""
    try:
        if user32 is None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            user32.IsZoomed.argtypes = (wintypes.HWND,)
            user32.IsZoomed.restype = wintypes.BOOL
            user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
            user32.MonitorFromWindow.restype = wintypes.HANDLE
            user32.GetMonitorInfoW.argtypes = (
                wintypes.HANDLE, ctypes.POINTER(_MonitorInfo),
            )
            user32.GetMonitorInfoW.restype = wintypes.BOOL
        except AttributeError:
            # Test doubles do not expose ctypes function metadata.
            pass

        hwnd = _native_message_hwnd(message)
        if not user32.IsZoomed(hwnd):
            return True
        monitor = user32.MonitorFromWindow(hwnd, 2)  # nearest monitor
        if not monitor:
            return False
        monitor_info = _MonitorInfo()
        monitor_info.cbSize = ctypes.sizeof(monitor_info)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(monitor_info)):
            return False

        if message.wParam:
            params = ctypes.cast(
                int(message.lParam), ctypes.POINTER(_NccalcsizeParams),
            ).contents
            client_rect = params.rgrc[0]
        else:
            client_rect = ctypes.cast(
                int(message.lParam), ctypes.POINTER(wintypes.RECT),
            ).contents
        work_rect = monitor_info.rcWork
        client_rect.left = work_rect.left
        client_rect.top = work_rect.top
        client_rect.right = work_rect.right
        client_rect.bottom = work_rect.bottom
        return True
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _windows_hit_test(window, header, global_pos, QtCore, QtWidgets):
    """Return a Win32 hit-test code for a main window's custom frame."""
    point = window.mapFromGlobal(global_pos)
    bounds = window.rect()
    if not bounds.contains(point):
        return None

    if not window.isMaximized() and not window.isFullScreen():
        x, y = point.x(), point.y()
        left = x < _RESIZE_BORDER
        right = x >= bounds.width() - _RESIZE_BORDER
        top = y < _RESIZE_BORDER
        bottom = y >= bounds.height() - _RESIZE_BORDER
        if top and left:
            return _HTTOPLEFT
        if top and right:
            return _HTTOPRIGHT
        if bottom and left:
            return _HTBOTTOMLEFT
        if bottom and right:
            return _HTBOTTOMRIGHT
        if left:
            return _HTLEFT
        if right:
            return _HTRIGHT
        if top:
            return _HTTOP
        if bottom:
            return _HTBOTTOM

    header_origin = header.mapTo(window, QtCore.QPoint(0, 0))
    header_rect = QtCore.QRect(header_origin, header.size())
    if header_rect.contains(point):
        navigation = getattr(window, "_atlas_navigation_controller", None)
        if navigation is not None and navigation.is_overlay and navigation.overlay.isVisible():
            # The main drawer reparents its toggle out of this header. Keep
            # header presses client-side until it closes, so the moved toggle
            # and outside-dismissal receive clicks instead of native drag input.
            return _HTCLIENT
        for control in header.findChildren(QtWidgets.QAbstractButton):
            if not control.isVisible():
                continue
            control_origin = control.mapToGlobal(QtCore.QPoint(0, 0))
            control_rect = QtCore.QRect(control_origin, control.size())
            if control_rect.contains(global_pos):
                return _HTCLIENT
        return _HTCAPTION
    return _HTCLIENT


def create_native_frame_filter(target, header, target_hwnd, QtCore, QtGui, QtWidgets):
    """Create the Win32 event filter for the already-realized target window."""
    class NativeFrameFilter(QtCore.QAbstractNativeEventFilter):
        def __init__(self):
            super().__init__()
            self.target_ref = weakref.ref(target)
            self.header_ref = weakref.ref(header)
            self.target_hwnd = target_hwnd

        def nativeEventFilter(self, event_type, message):
            active_window = self.target_ref()
            active_header = self.header_ref()
            if active_window is None or active_header is None:
                return False, 0
            try:
                raw_message = ctypes.cast(
                    int(message), ctypes.POINTER(wintypes.MSG),
                ).contents
                if _native_message_hwnd(raw_message) != self.target_hwnd:
                    return False, 0
                if raw_message.message == _WM_NCCALCSIZE:
                    # Keep normal windows fully client-side. Maximized
                    # windows use the monitor work area, in native pixels.
                    if not _set_maximized_work_area(raw_message):
                        return False, 0
                    return True, 0
                if raw_message.message == _WM_NCHITTEST:
                    result = _windows_hit_test(
                        active_window, active_header, QtGui.QCursor.pos(),
                        QtCore, QtWidgets,
                    )
                    if result is not None:
                        return True, int(result)
            except (AttributeError, OSError, TypeError, ValueError):
                return False, 0
            return False, 0

    return NativeFrameFilter()


def _set_dwm_corner_preference(target_hwnd: int, qt_platform_name: str) -> None:
    if qt_platform_name.lower() in {"offscreen", "minimal"}:
        return
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        set_window_attribute = dwmapi.DwmSetWindowAttribute
        corner_preference = wintypes.DWORD(2)  # DWMWCP_ROUND
        set_window_attribute.argtypes = (
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        set_window_attribute.restype = ctypes.c_long
        # Windows versions without this DWM attribute keep their default
        # corners; native-frame startup must still succeed.
        set_window_attribute(
            wintypes.HWND(target_hwnd),
            33,  # DWMWA_WINDOW_CORNER_PREFERENCE
            ctypes.byref(corner_preference),
            ctypes.sizeof(corner_preference),
        )
    except (AttributeError, OSError, TypeError, ValueError):
        pass
