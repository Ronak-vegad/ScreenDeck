"""Approved-app launcher with top-level window snapshot/diff detection."""

from __future__ import annotations

import os
import subprocess
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path

from .models import AppEntry, AppKind, MonitorModel, WindowMode
from .windows import WindowOperationError, enumerate_windows, place_window


class LaunchError(RuntimeError):
    pass


@dataclass(frozen=True)
class LaunchResult:
    app_id: str
    success: bool
    message: str
    window_id: str | None = None
    launch_pid: int | None = None
    window_owner_pid: int | None = None
    window_class: str | None = None
    elapsed_seconds: float | None = None
    retries: int = 0


def _launch_target(app: AppEntry) -> int | None:
    if app.kind is AppKind.shell:
        if os.environ.get("SCREENDECK_ALLOW_SHELL_APPS") != "1":
            raise LaunchError("Shell-command launch is PC-admin only and requires SCREENDECK_ALLOW_SHELL_APPS=1.")
        return subprocess.Popen(app.target, shell=True).pid
    if app.kind is AppKind.executable:
        target = Path(app.target).expanduser()
        if not target.is_absolute() or not target.exists():
            raise LaunchError(f"Executable does not exist or is not an absolute path: {target}")
        return subprocess.Popen([str(target)], shell=False).pid

    browser = app.browser_path or ""
    if browser:
        browser_path = Path(browser).expanduser()
        if not browser_path.is_absolute() or not browser_path.exists():
            raise LaunchError(f"Configured browser does not exist: {browser}")
        command = [str(browser_path), "--new-window"]
        if app.browser_profile:
            command.append(f"--profile-directory={app.browser_profile}")
        command.append(app.target)
        return subprocess.Popen(command, shell=False).pid
    webbrowser.open_new(app.target)
    return None


def _matches(app: AppEntry, window: object) -> bool:
    if getattr(window, "window_class", None) == "":
        return False
    if app.window_class and getattr(window, "window_class", "").casefold() != app.window_class.casefold():
        return False
    if app.process_name and (getattr(window, "process_name", "") or "").casefold() != app.process_name.casefold():
        return False
    return bool(app.window_class or app.process_name)


def _place_and_result(
    app: AppEntry,
    target_window: object,
    monitor: MonitorModel,
    mode: WindowMode,
    launch_pid: int | None,
    started: float,
    retries: int,
    success_message: str,
) -> LaunchResult:
    try:
        place_window(target_window.id, monitor, mode.value)
    except WindowOperationError as exc:
        return LaunchResult(
            app.id,
            False,
            str(exc),
            target_window.id,
            launch_pid,
            target_window.owner_pid,
            target_window.window_class,
            time.perf_counter() - started,
            retries,
        )
    return LaunchResult(
        app.id,
        True,
        success_message,
        target_window.id,
        launch_pid,
        target_window.owner_pid,
        target_window.window_class,
        time.perf_counter() - started,
        retries,
    )


def launch_and_place(app: AppEntry, monitor: MonitorModel, mode: WindowMode, timeout: float = 8.0) -> LaunchResult:
    started = time.perf_counter()
    before_windows = enumerate_windows([monitor])
    if app.reuse_existing:
        existing = [window for window in before_windows if _matches(app, window)]
        if existing:
            return _place_and_result(
                app,
                existing[0],
                monitor,
                mode,
                None,
                started,
                0,
                "Existing window reused and placed.",
            )

    before = {window.id for window in before_windows}
    launch_pid = _launch_target(app)
    deadline = started + timeout
    retries = 0
    while time.perf_counter() < deadline:
        retries += 1
        windows = enumerate_windows([monitor])
        new_matches = [window for window in windows if window.id not in before and _matches(app, window)]
        if new_matches:
            return _place_and_result(
                app,
                new_matches[0],
                monitor,
                mode,
                launch_pid,
                started,
                retries,
                "Window launched and placed.",
            )
        time.sleep(0.2)
    return LaunchResult(
        app.id,
        False,
        f"No matching window appeared within {timeout:.1f} seconds. Configure a matching class/process signature.",
        launch_pid=launch_pid,
        elapsed_seconds=time.perf_counter() - started,
        retries=retries,
    )