"""Windows monitor discovery with stable, device-derived identities."""

from __future__ import annotations

import ctypes
import os
from typing import Any

from .models import MonitorModel


class MonitorError(RuntimeError):
    pass


def _win32() -> tuple[Any, Any]:
    if os.name != "nt":
        raise MonitorError("Monitor operations require Windows.")
    return ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("shcore", use_last_error=True)


def enable_dpi_awareness() -> str:
    user32, _ = _win32()
    set_context = user32.SetProcessDpiAwarenessContext
    set_context.argtypes = [ctypes.c_void_p]
    set_context.restype = ctypes.c_bool
    if set_context(ctypes.c_void_p(-4)):
        return "per-monitor-v2"
    error = ctypes.get_last_error()
    if error == 5:
        return "already-configured"
    raise MonitorError(f"SetProcessDpiAwarenessContext failed (error {error}).")


def enumerate_monitors() -> list[MonitorModel]:
    user32, shcore = _win32()

    class RECT(ctypes.Structure):
        _fields_ = [(field, ctypes.c_long) for field in ("left", "top", "right", "bottom")]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_ulong),
            ("rcMonitor", RECT),
            ("rcWork", RECT),
            ("dwFlags", ctypes.c_ulong),
            ("szDevice", ctypes.c_wchar * 32),
        ]

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("DeviceName", ctypes.c_wchar * 32),
            ("DeviceString", ctypes.c_wchar * 128),
            ("StateFlags", ctypes.c_ulong),
            ("DeviceID", ctypes.c_wchar * 128),
            ("DeviceKey", ctypes.c_wchar * 128),
        ]

    enum_devices = user32.EnumDisplayDevicesW
    enum_devices.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.POINTER(DISPLAY_DEVICEW), ctypes.c_ulong]
    enum_devices.restype = ctypes.c_int
    get_info = user32.GetMonitorInfoW
    get_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFOEXW)]
    get_info.restype = ctypes.c_int
    try:
        get_scale = shcore.GetScaleFactorForMonitor
        get_scale.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        get_scale.restype = ctypes.c_long
    except AttributeError:
        get_scale = None

    monitors: list[MonitorModel] = []
    errors: list[str] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(RECT), ctypes.c_ssize_t
    )

    def callback(handle: int, _hdc: int, _rect: Any, _data: int) -> int:
        try:
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(info)
            if not get_info(handle, ctypes.byref(info)):
                raise MonitorError(f"GetMonitorInfoW failed (error {ctypes.get_last_error()}).")
            device = DISPLAY_DEVICEW()
            device.cb = ctypes.sizeof(device)
            identity: str | None = None
            description = info.szDevice
            if enum_devices(info.szDevice, 0, ctypes.byref(device), 0):
                identity = device.DeviceID or None
                description = device.DeviceString or info.szDevice
            scale: float | None = None
            if get_scale is not None:
                scale_value = ctypes.c_int()
                if get_scale(handle, ctypes.byref(scale_value)) == 0:
                    scale = scale_value.value / 100.0
            bounds, work = info.rcMonitor, info.rcWork
            normalized_device = info.szDevice.casefold()
            normalized_identity = (identity or "").casefold()
            key = f"{normalized_device}|{normalized_identity}" if identity else normalized_device
            monitors.append(
                MonitorModel(
                    stable_key=key,
                    device_name=info.szDevice,
                    description=description,
                    x=bounds.left,
                    y=bounds.top,
                    width=bounds.right - bounds.left,
                    height=bounds.bottom - bounds.top,
                    scale_factor=scale,
                    is_primary=bool(info.dwFlags & 1),
                    work_area={
                        "left": work.left,
                        "top": work.top,
                        "right": work.right,
                        "bottom": work.bottom,
                    },
                    hardware_identity=identity,
                )
            )
            return 1
        except Exception as exc:
            errors.append(str(exc))
            return 0

    enum = user32.EnumDisplayMonitors
    enum.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT), callback_type, ctypes.c_ssize_t]
    enum.restype = ctypes.c_int
    if not enum(None, None, callback_type(callback), 0):
        raise MonitorError(errors[0] if errors else f"EnumDisplayMonitors failed (error {ctypes.get_last_error()}).")
    if not monitors:
        raise MonitorError("Windows did not report any connected monitors.")
    return monitors