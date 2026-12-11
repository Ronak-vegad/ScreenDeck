"""Safe, report-only inventory of Windows monitors and visible top-level windows."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence


class Phase0Error(RuntimeError):
    """Raised when required Windows inventory APIs are unavailable."""


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


@dataclass(frozen=True)
class MonitorInfo:
    stable_key: str
    device_name: str
    description: str
    x: int
    y: int
    width: int
    height: int
    scale_factor: float | None
    is_primary: bool
    work_area: Rect
    hardware_identity: str | None


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    owner_pid: int
    process_start_time: str | None
    process_name: str | None
    title: str
    window_class: str
    metadata_errors: tuple[str, ...]


class MonitorApiError(Phase0Error):
    """Raised inside EnumDisplayMonitors; converted after callback returns."""


class WindowApiError(Phase0Error):
    """Raised inside EnumWindows; converted after callback returns."""


def stable_monitor_key(device_name: str, hardware_identity: str | None) -> str:
    """Create a readable key from device identity, never enumeration position."""
    device = device_name.strip().casefold()
    hardware = (hardware_identity or "").strip().casefold()
    if not device:
        raise ValueError("Monitor device name is required for a stable key")
    return f"{device}|{hardware}" if hardware else device


def enable_per_monitor_dpi_awareness() -> str:
    """Set PROCESS_PER_MONITOR_DPI_AWARE_V2 before geometry calls."""
    if os.name != "nt":
        raise Phase0Error("This inventory script can only run on Windows.")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    set_context = user32.SetProcessDpiAwarenessContext
    set_context.argtypes = [ctypes.c_void_p]
    set_context.restype = ctypes.c_bool
    # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 is the pseudo-handle -4.
    if set_context(ctypes.c_void_p(-4)):
        return "per-monitor-v2"
    error = ctypes.get_last_error()
    if error == 5:  # ERROR_ACCESS_DENIED: awareness may already be fixed by manifest.
        return "already-configured (SetProcessDpiAwarenessContext returned access denied)"
    raise Phase0Error(
        "Could not enable per-monitor DPI awareness "
        f"(SetProcessDpiAwarenessContext error {error})."
    )


def _windows_api() -> tuple[Any, Any, Any]:
    if os.name != "nt":
        raise Phase0Error("Windows APIs are unavailable on this operating system.")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
    return user32, kernel32, shcore


def enumerate_monitors() -> list[MonitorInfo]:
    """Enumerate connected displays, desktop/work bounds, and effective scale."""
    user32, _, shcore = _windows_api()

    class RECT(ctypes.Structure):
        _fields_ = [(name, ctypes.c_long) for name in ("left", "top", "right", "bottom")]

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

    monitors: list[MonitorInfo] = []
    callback_errors: list[str] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(RECT), ctypes.c_ssize_t
    )
    get_info = user32.GetMonitorInfoW
    get_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFOEXW)]
    get_info.restype = ctypes.c_int
    enum_devices = user32.EnumDisplayDevicesW
    enum_devices.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.POINTER(DISPLAY_DEVICEW), ctypes.c_ulong]
    enum_devices.restype = ctypes.c_int

    try:
        get_scale = shcore.GetScaleFactorForMonitor
        get_scale.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        get_scale.restype = ctypes.c_long
    except AttributeError:
        get_scale = None

    def collect(handle: int, _hdc: int, _rect: Any, _data: int) -> int:
        try:
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(info)
            if not get_info(handle, ctypes.byref(info)):
                raise MonitorApiError(
                    f"GetMonitorInfoW failed (error {ctypes.get_last_error()})."
                )
            scale: float | None = None
            if get_scale is not None:
                value = ctypes.c_int()
                if get_scale(handle, ctypes.byref(value)) == 0:
                    scale = value.value / 100.0
            bounds = info.rcMonitor
            work = info.rcWork
            device_name = info.szDevice
            display_device = DISPLAY_DEVICEW()
            display_device.cb = ctypes.sizeof(display_device)
            hardware_identity: str | None = None
            description = device_name
            if enum_devices(device_name, 0, ctypes.byref(display_device), 0):
                description = display_device.DeviceString or device_name
                hardware_identity = display_device.DeviceID or None
            monitors.append(
                MonitorInfo(
                    stable_key=stable_monitor_key(device_name, hardware_identity),
                    device_name=device_name,
                    description=description,
                    x=bounds.left,
                    y=bounds.top,
                    width=bounds.right - bounds.left,
                    height=bounds.bottom - bounds.top,
                    scale_factor=scale,
                    is_primary=bool(info.dwFlags & 1),
                    work_area=Rect(work.left, work.top, work.right, work.bottom),
                    hardware_identity=hardware_identity,
                )
            )
            return 1
        except Exception as exc:
            callback_errors.append(str(exc))
            return 0

    callback = callback_type(collect)
    enum = user32.EnumDisplayMonitors
    enum.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT), callback_type, ctypes.c_ssize_t]
    enum.restype = ctypes.c_int
    if not enum(None, None, callback, 0):
        if callback_errors:
            raise Phase0Error(callback_errors[0])
        raise Phase0Error(f"EnumDisplayMonitors failed (error {ctypes.get_last_error()}).")
    if not monitors:
        raise Phase0Error("Windows returned no connected monitors.")
    return monitors


def enumerate_visible_windows() -> list[WindowInfo]:
    """Collect visible top-level window metadata; never change window state."""
    user32, kernel32, _ = _windows_api()
    process_query_limited_information = 0x1000

    open_process = kernel32.OpenProcess
    open_process.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    open_process.restype = ctypes.c_void_p
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_int
    get_creation_time = kernel32.GetProcessTimes

    class FILETIME(ctypes.Structure):
        _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]

    get_creation_time.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
        ctypes.POINTER(FILETIME),
    ]
    get_creation_time.restype = ctypes.c_int

    try:
        query_image = kernel32.QueryFullProcessImageNameW
        query_image.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        query_image.restype = ctypes.c_int
    except AttributeError:
        query_image = None

    windows: list[WindowInfo] = []
    callback_errors: list[str] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)

    def collect(hwnd: int, _data: int) -> int:
        try:
            if not user32.IsWindowVisible(hwnd):
                return 1
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            title_length = max(0, user32.GetWindowTextLengthW(hwnd))
            title_buffer = ctypes.create_unicode_buffer(title_length + 1)
            user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
            class_buffer = ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(hwnd, class_buffer, len(class_buffer))
            errors: list[str] = []
            process_name: str | None = None
            start_time: str | None = None
            handle = open_process(process_query_limited_information, 0, pid.value)
            if handle:
                try:
                    if query_image is not None:
                        image = ctypes.create_unicode_buffer(32768)
                        image_length = ctypes.c_ulong(len(image))
                        if query_image(handle, 0, image, ctypes.byref(image_length)):
                            process_name = Path(image.value).name
                        else:
                            errors.append(f"process_name_error_{ctypes.get_last_error()}")
                    creation, exit_time, kernel_time, user_time = (FILETIME() for _ in range(4))
                    if get_creation_time(
                        handle,
                        ctypes.byref(creation),
                        ctypes.byref(exit_time),
                        ctypes.byref(kernel_time),
                        ctypes.byref(user_time),
                    ):
                        ticks = (creation.high << 32) | creation.low
                        start_time = str(ticks)
                    else:
                        errors.append(f"process_start_time_error_{ctypes.get_last_error()}")
                finally:
                    close_handle(handle)
            else:
                errors.append(f"open_process_error_{ctypes.get_last_error()}")
            windows.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    owner_pid=pid.value,
                    process_start_time=start_time,
                    process_name=process_name,
                    title=title_buffer.value,
                    window_class=class_buffer.value,
                    metadata_errors=tuple(errors),
                )
            )
            return 1
        except Exception as exc:
            callback_errors.append(str(exc))
            return 0

    callback = callback_type(collect)
    enum = user32.EnumWindows
    enum.argtypes = [callback_type, ctypes.c_ssize_t]
    enum.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    if not enum(callback, 0):
        if callback_errors:
            raise Phase0Error(callback_errors[0])
        raise Phase0Error(f"EnumWindows failed (error {ctypes.get_last_error()}).")
    return windows


def build_report(
    monitors: list[MonitorInfo], windows: list[WindowInfo], dpi_awareness: str
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_mode": "report-only",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dpi_awareness": dpi_awareness,
        "monitors": [asdict(monitor) for monitor in monitors],
        "visible_windows": [asdict(window) for window in windows],
        "active_tests": {
            "app_launch_and_placement": "not_run_report_only_mode",
            "cross_dpi_placement": "not_run_report_only_mode",
            "elevated_window_test": "not_run_report_only_mode",
        },
    }


def format_summary(report: dict[str, Any]) -> str:
    lines = ["ScreenDeck Phase 0 — REPORT ONLY", "", "Monitors:"]
    for monitor in report["monitors"]:
        scale = monitor["scale_factor"]
        scale_text = f"{scale:.0%}" if scale is not None else "unavailable"
        lines.append(
            f"- {monitor['device_name']} [{monitor['stable_key']}]: "
            f"position=({monitor['x']}, {monitor['y']}), "
            f"size={monitor['width']}x{monitor['height']}, scale={scale_text}, "
            f"work=({monitor['work_area']['left']}, {monitor['work_area']['top']}, "
            f"{monitor['work_area']['right']}, {monitor['work_area']['bottom']}), "
            f"primary={monitor['is_primary']}"
        )
    lines.extend(["", f"Visible top-level windows: {len(report['visible_windows'])}"])
    for window in report["visible_windows"]:
        lines.append(
            f"- HWND={window['hwnd']} PID={window['owner_pid']} "
            f"process={window['process_name'] or 'unavailable'} "
            f"class={window['window_class']!r} title={window['title']!r}"
        )
    lines.extend(
        ["", "Active launch/placement, cross-DPI, and elevated-window tests: NOT RUN."]
    )
    return "\n".join(lines)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("phase0-report.json"),
        help="Path for raw JSON report (default: ./phase0-report.json)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        dpi_awareness = enable_per_monitor_dpi_awareness()
        report = build_report(enumerate_monitors(), enumerate_visible_windows(), dpi_awareness)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    except (Phase0Error, OSError, ValueError, AttributeError) as exc:
        print(f"Phase 0 inventory failed: {exc}", file=sys.stderr)
        return 1
    print(format_summary(report))
    print(f"\nRaw JSON report: {args.output.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())