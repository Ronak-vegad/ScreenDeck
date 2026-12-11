"""Scene validation and independent per-item launch results."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .launcher import LaunchResult, launch_and_place
from .models import AppEntry, MonitorModel, SceneEntry


def run_scene(
    scene: SceneEntry,
    apps: dict[str, AppEntry],
    monitors: dict[str, MonitorModel],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    jobs: dict[Any, tuple[str, str]] = {}
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(scene.items)))) as executor:
        for item in scene.items:
            app = apps.get(item.app_id)
            monitor = monitors.get(item.monitor)
            if not app:
                results.append({"app_id": item.app_id, "success": False, "error": "App not found."})
            elif not monitor:
                results.append({"app_id": item.app_id, "success": False, "error": "Monitor key/role not found."})
            else:
                future = executor.submit(launch_and_place, app, monitor, item.mode)
                jobs[future] = (item.app_id, item.monitor)
        for future in as_completed(jobs):
            app_id, monitor_key = jobs[future]
            try:
                result: LaunchResult = future.result()
                results.append({"app_id": app_id, "monitor": monitor_key, **result.__dict__})
            except Exception as exc:
                results.append({"app_id": app_id, "monitor": monitor_key, "success": False, "error": str(exc)})
    return results