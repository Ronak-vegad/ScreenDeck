"""Win32 visible-window enumeration and guarded window management."""

from __future__ import annotations

import ctypes
import os
import time
from typing import Any

from .models import MonitorModel, WindowModel


class WindowOperationError(RuntimeError):
    """A window action failed or requires a higher-integrity process."""


def _win32() -> tuple[Any, Any, Any]:
    if os.name != "nt":
        raise WindowOperationError("Window operations require Windows.")
    return (
        ctypes.WinDLL("user32", use_last_error=True),
        ctypes.WinDLL("kernel32", use_last_error=True),
        ctypes.WinDLL("dwmapi", use_last_error=True),
    )


class RECT(ctypes.Structure):
    _fields_ = [(field, ctypes.c_long) for field in ("left", "top", "right", "bottom")]


def enumerate_windows(monitors: list[MonitorModel]) -> list[WindowModel]:
    user32, kernel32, _ = _win32()
    open_process = kernel32.OpenProcess
    open_process.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    open_process.restype = ctypes.c_void_p
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_int
    query_image = kernel32.QueryFullProcessImageNameW
    query_image.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    query_image.restype = ctypes.c_int

    class FILETIME(ctypes.Structure):
        _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]

    get_times = kernel32.GetProcessTimes
    get_times.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(FILETIME)] * 4
    get_times.restype = ctypes.c_int
    raw: list[dict[str, Any]] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ssize_t)

    def callback(hwnd: int, _data: int) -> int:
        try:
            if not user32.IsWindowVisible(hwnd):
                return 1
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            title = ctypes.create_unicode_buffer(max(1, user32.GetWindowTextLengthW(hwnd) + 1))
            user32.GetWindowTextW(hwnd, title, len(title))
            window_class = ctypes.create_unicode_buffer(512)
            user32.GetClassNameW(hwnd, window_class, len(window_class))
            process_name: str | None = None
            start_time: str | None = None
            handle = open_process(0x1000, 0, pid.value)
            if handle:
                try:
                    image = ctypes.create_unicode_buffer(32768)
                    image_length = ctypes.c_ulong(len(image))
                    if query_image(handle, 0, image, ctypes.byref(image_length)):
                        process_name = os.path.basename(image.value)
                    creation, exit_time, kernel_time, user_time = (FILETIME() for _ in range(4))
                    if get_times(
                        handle,
                        ctypes.byref(creation),
                        ctypes.byref(exit_time),
                        ctypes.byref(kernel_time),
                        ctypes.byref(user_time),
                    ):
                        start_time = str((creation.high << 32) | creation.low)
                finally:
                    close_handle(handle)
            rect = RECT()
            try:
                _, _, dwmapi = _win32()
                result = dwmapi.DwmGetWindowAttribute(
                    ctypes.c_void_p(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)
                )
                if result != 0 and not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    rect = RECT()
            except AttributeError:
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
            monitor_key = None
            for monitor in monitors:
                area = monitor.work_area
                if (
                    rect.left < area["right"]
                    and rect.right > area["left"]
                    and rect.top < area["bottom"]
                    and rect.bottom > area["top"]
                ):
                    monitor_key = monitor.stable_key
                    break
            raw.append(
                {
                    "hwnd": int(hwnd),
                    "owner_pid": pid.value,
                    "process_start_time": start_time,
                    "process_name": process_name,
                    "title": title.value,
                    "window_class": window_class.value,
                    "monitor_key": monitor_key,
                    "rect": {
                        "left": rect.left,
                        "top": rect.top,
                        "right": rect.right,
                        "bottom": rect.bottom,
                    },
                }
            )
        except Exception:
            # One exiting/inaccessible window must not prevent other windows
            # from being reported. Invalid entries are skipped, not mutated.
            return 1
        return 1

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
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = ctypes.c_int
    enum = user32.EnumWindows
    enum.argtypes = [callback_type, ctypes.c_ssize_t]
    enum.restype = ctypes.c_int
    if not enum(callback_type(callback), 0):
        raise WindowOperationError(f"EnumWindows failed (error {ctypes.get_last_error()}).")
    return [
        WindowModel(
            **item,
            id=f"{item['hwnd']}:{item['owner_pid']}:{item['process_start_time'] or 'unknown'}",
        )
        for item in raw
    ]


def _check_action_error(hwnd: int, result: bool, action: str) -> None:
    if result:
        return
    error = ctypes.get_last_error()
    if error == 5:
        raise WindowOperationError(f"Cannot {action} this window: access denied (likely elevated; needs admin).")
    raise WindowOperationError(f"Could not {action} window {hwnd} (Win32 error {error}).")


def _parse_window_id(window_id: str) -> tuple[int, int, str]:
    try:
        hwnd_text, pid_text, start = window_id.split(":", 2)
        return int(hwnd_text), int(pid_text), start
    except (ValueError, TypeError) as exc:
        raise WindowOperationError("Invalid window id; expected HWND:PID:process-start-time.") from exc


def _validate_window_identity(hwnd: int, pid: int, start: str) -> None:
    user32, kernel32, _ = _win32()
    if not user32.IsWindow(hwnd):
        raise WindowOperationError("Window no longer exists; refresh the live view.")
    current_pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(current_pid))
    if current_pid.value != pid:
        raise WindowOperationError("Window handle was reused; refresh the live view.")
    handle = kernel32.OpenProcess(0x1000, 0, pid)
    if not handle:
        raise WindowOperationError("Cannot validate window owner process; it may have exited or be protected.")
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]

        times = [FILETIME() for _ in range(4)]
        get_times = kernel32.GetProcessTimes
        get_times.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(FILETIME)] * 4
        get_times.restype = ctypes.c_int
        if not get_times(handle, *(ctypes.byref(value) for value in times)):
            raise WindowOperationError("Cannot validate process start time for window action.")
        current_start = str((times[0].high << 32) | times[0].low)
        if start != "unknown" and current_start != start:
            raise WindowOperationError("Window owner process changed; refresh the live view.")
    finally:
        kernel32.CloseHandle(handle)


def _frame_bounds(hwnd: int) -> RECT:
    _, _, dwmapi = _win32()
    bounds = RECT()
    result = dwmapi.DwmGetWindowAttribute(
        ctypes.c_void_p(hwnd), 9, ctypes.byref(bounds), ctypes.sizeof(bounds)
    )
    if result != 0:
        user32, _, _ = _win32()
        if not user32.GetWindowRect(hwnd, ctypes.byref(bounds)):
            raise WindowOperationError(f"Cannot read window bounds (DWM error {result}).")
    return bounds


def _dwm_frame_insets(hwnd: int) -> tuple[int, int, int, int]:
    """Return invisible DWM shadow/border insets (left, top, right, bottom)."""
    user32, _, dwmapi = _win32()
    win_rect = RECT()
    frame_rect = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(win_rect)):
        return (0, 0, 0, 0)
    if dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 9, ctypes.byref(frame_rect), ctypes.sizeof(frame_rect)) != 0:
        return (0, 0, 0, 0)
    return (
        max(0, frame_rect.left - win_rect.left),
        max(0, frame_rect.top - win_rect.top),
        max(0, win_rect.right - frame_rect.right),
        max(0, win_rect.bottom - frame_rect.bottom),
    )


def compensate_rect_for_dwm(
    target_x: int,
    target_y: int,
    target_width: int,
    target_height: int,
    insets: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    """Expand outer SetWindowPos rectangle so DWM extended frame lands flush on target bounds."""
    left_inset, top_inset, right_inset, bottom_inset = insets
    return (
        target_x - left_inset,
        target_y - top_inset,
        target_width + left_inset + right_inset,
        target_height + top_inset + bottom_inset,
    )


def _apply_dwm_placement(user32: Any, hwnd: int, target_x: int, target_y: int, target_width: int, target_height: int) -> None:
    # Move first so the window adopts the target monitor's DPI before recomputing insets and resizing.
    x, y, _, _ = compensate_rect_for_dwm(target_x, target_y, target_width, target_height, _dwm_frame_insets(hwnd))
    if not user32.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0004 | 0x0010 | 0x0001):
        _check_action_error(hwnd, False, "move")
    x, y, width, height = compensate_rect_for_dwm(
        target_x, target_y, target_width, target_height, _dwm_frame_insets(hwnd)
    )
    if not user32.SetWindowPos(hwnd, None, x, y, width, height, 0x0004 | 0x0010 | 0x0200):
        _check_action_error(hwnd, False, "resize")


def move_window(window_id: str, monitor: MonitorModel) -> None:
    hwnd, pid, start = _parse_window_id(window_id)
    _validate_window_identity(hwnd, pid, start)
    user32, _, _ = _win32()
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    frame = _frame_bounds(hwnd)
    width, height = frame.right - frame.left, frame.bottom - frame.top
    x = monitor.work_area["left"] + max(0, (monitor.work_area["right"] - monitor.work_area["left"] - width) // 2)
    y = monitor.work_area["top"] + max(0, (monitor.work_area["bottom"] - monitor.work_area["top"] - height) // 2)
    _apply_dwm_placement(user32, hwnd, x, y, width, height)
    final = _frame_bounds(hwnd)
    if final.left < monitor.work_area["left"] or final.left >= monitor.work_area["right"]:
        raise WindowOperationError("Window did not remain on the requested monitor after placement.")


def place_window(window_id: str, monitor: MonitorModel, mode: str) -> None:
    if mode not in {"fullscreen", "left-half", "right-half", "centered"}:
        raise WindowOperationError(f"Unsupported placement mode: {mode}")
    if mode == "fullscreen":
        move_window(window_id, monitor)
        maximize_window(window_id)
        return
    hwnd, pid, start = _parse_window_id(window_id)
    _validate_window_identity(hwnd, pid, start)
    user32, _, _ = _win32()
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, 9)
    area = monitor.work_area
    left, top, right, bottom = (area[key] for key in ("left", "top", "right", "bottom"))
    work_width, work_height = right - left, bottom - top
    frame = _frame_bounds(hwnd)
    current_width = frame.right - frame.left
    if mode == "left-half":
        x, width = left, work_width // 2
    elif mode == "right-half":
        x, width = left + work_width // 2, work_width - work_width // 2
    else:
        width = min(current_width, work_width)
        x = left + (work_width - width) // 2
    height = work_height if mode in {"left-half", "right-half"} else min(frame.bottom - frame.top, work_height)
    y = top if mode in {"left-half", "right-half"} else top + (work_height - height) // 2
    for _attempt in range(3):
        _apply_dwm_placement(user32, hwnd, x, y, width, height)
        final = _frame_bounds(hwnd)
        if final.left >= left and final.left < right and final.top >= top and final.top < bottom:
            return
        time.sleep(0.05)
    raise WindowOperationError("Window ignored placement after three retries.")


def close_window(window_id: str) -> None:
    hwnd, pid, start = _parse_window_id(window_id)
    _validate_window_identity(hwnd, pid, start)
    user32, _, _ = _win32()
    if not user32.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
        _check_action_error(hwnd, False, "close")


def minimize_window(window_id: str) -> None:
    hwnd, pid, start = _parse_window_id(window_id)
    _validate_window_identity(hwnd, pid, start)
    user32, _, _ = _win32()
    if not user32.ShowWindow(hwnd, 6):  # SW_MINIMIZE; false can mean it was already minimized.
        if not user32.IsIconic(hwnd):
            _check_action_error(hwnd, False, "minimize")


def maximize_window(window_id: str) -> None:
    hwnd, pid, start = _parse_window_id(window_id)
    _validate_window_identity(hwnd, pid, start)
    user32, _, _ = _win32()
    user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE


def swap_monitor_contents(first_key: str, second_key: str, monitors: list[MonitorModel]) -> int:
    monitor_map = {monitor.stable_key: monitor for monitor in monitors}
    first, second = monitor_map.get(first_key), monitor_map.get(second_key)
    if first is None or second is None:
        raise WindowOperationError("Both monitor keys must match connected monitors.")
    if first_key == second_key:
        raise WindowOperationError("Choose two different monitors to swap.")
    windows = enumerate_windows(monitors)
    first_ids = [item.id for item in windows if item.monitor_key == first_key]
    second_ids = [item.id for item in windows if item.monitor_key == second_key]
    moved: list[tuple[str, MonitorModel]] = []
    try:
        for window_id in first_ids:
            move_window(window_id, second)
            moved.append((window_id, first))
        for window_id in second_ids:
            move_window(window_id, first)
            moved.append((window_id, second))
    except WindowOperationError as exc:
        # Best-effort rollback avoids leaving only part of the workspace swapped.
        rollback_errors: list[str] = []
        for window_id, original_monitor in reversed(moved):
            try:
                move_window(window_id, original_monitor)
            except WindowOperationError as rollback_exc:
                rollback_errors.append(str(rollback_exc))
        suffix = f" Rollback errors: {'; '.join(rollback_errors)}" if rollback_errors else ""
        raise WindowOperationError(f"Monitor swap failed: {exc}.{suffix}") from exc
    return len(first_ids) + len(second_ids)