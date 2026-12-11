"""ScreenDeck Phase 1 local REST agent."""

from __future__ import annotations

import asyncio
import os
import secrets
import ipaddress
import ssl
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import admin_ui, monitors, pairing, scenes, security, storage, windows
from .launcher import launch_and_place
from .models import (
    AppEntry,
    AppKind,
    AppTileUpdate,
    DeviceModel,
    LaunchRequest,
    PairApprovalRequest,
    PairingCodeCreateRequest,
    PairRequest,
    MonitorModel,
    OperationResult,
    SceneEntry,
    SceneRemapRequest,
    SceneWriteRequest,
    SwapMonitorsRequest,
    WindowActionRequest,
    WindowMode,
)


STORE = storage.JsonStore()
BLOCKING = ThreadPoolExecutor(max_workers=8, thread_name_prefix="screendeck-win32")


async def in_worker(function: Any, *args: Any) -> Any:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(BLOCKING, lambda: function(*args))


def _app_map() -> dict[str, AppEntry]:
    values = STORE.read("apps.json", [])
    return {app.id: app for app in (AppEntry.model_validate(item) for item in values)}


def _save_apps(apps: dict[str, AppEntry]) -> None:
    STORE.write("apps.json", [app.model_dump(mode="json") for app in apps.values()])


def _scene_map() -> dict[str, SceneEntry]:
    values = STORE.read("scenes.json", [])
    return {scene.id: scene for scene in (SceneEntry.model_validate(item) for item in values)}


def _save_scenes(scenes_by_id: dict[str, SceneEntry]) -> None:
    STORE.write("scenes.json", [scene.model_dump(mode="json") for scene in scenes_by_id.values()])


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if os.name == "nt":
        await in_worker(monitors.enable_dpi_awareness)
    yield
    BLOCKING.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="ScreenDeck Agent", version="0.1.0", lifespan=lifespan)
RATE_LIMITER = security.RateLimiter()
PAIRING_CODES: dict[str, dict[str, Any]] = {}
STATIC_DIRECTORY = os.path.join(os.path.dirname(__file__), "static")


@app.middleware("http")
async def request_security(request: Request, call_next: Any):
    try:
        if request.url.path.startswith("/api/") or request.url.path.startswith("/ws"):
            security.validate_host_origin(request)
            security.validate_client_network(request)
            identity = request.client.host if request.client else "unknown"
            RATE_LIMITER.check(identity)
            if request.url.path.startswith("/api/") and request.url.path not in {
                "/api/health",
                "/api/pair",
            } and not request.url.path.startswith("/api/admin/") and not (
                request.url.path == "/api/devices/approve" and request.method == "POST"
            ):
                await _authenticate_http(request)
    except HTTPException as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return await call_next(request)


async def _authenticate_http(request: Request) -> None:
    authorization = request.headers.get("authorization", "")
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="A paired-device Bearer token is required.")
    devices = STORE.read("devices.json", [])
    digest = security.hash_secret(token)
    device = next((entry for entry in devices if entry.get("token_hash") == digest), None)
    if device is None:
        raise HTTPException(status_code=401, detail="Device token is invalid or revoked.")
    try:
        saved_token = security.get_device_token(device["id"])
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if saved_token is None or not secrets.compare_digest(saved_token, token):
        raise HTTPException(status_code=401, detail="Device token is not available in Windows Credential Manager.")
    device["last_seen"] = datetime.now(timezone.utc).isoformat()
    STORE.write("devices.json", devices)


def _admin_loopback(request: Request) -> None:
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(status_code=403, detail="This operation requires local PC approval.")


def _validate_server_certificate() -> tuple[str, str]:
    cert = os.environ.get("SCREENDECK_TLS_CERT")
    key = os.environ.get("SCREENDECK_TLS_KEY")
    if not cert or not key or not os.path.isfile(cert) or not os.path.isfile(key):
        raise RuntimeError("TLS certificate/key are required. Set SCREENDECK_TLS_CERT and SCREENDECK_TLS_KEY.")
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert, key)
    except (OSError, ssl.SSLError) as exc:
        raise RuntimeError(f"TLS certificate/key could not be loaded: {exc}") from exc
    return cert, key


@app.post("/api/pair")
async def exchange_pairing_code(payload: PairRequest) -> dict[str, str]:
    pairing_entry = PAIRING_CODES.get(payload.code)
    now = datetime.now(timezone.utc)
    if (
        not pairing_entry
        or pairing_entry["expires_at"] <= now
        or not pairing_entry.get("approved")
        or (payload.device_name is not None and pairing_entry.get("device_name") != payload.device_name)
    ):
        raise HTTPException(status_code=400, detail="Pairing code is invalid, expired, or not approved on the PC.")
    PAIRING_CODES.pop(payload.code, None)
    token = security.new_token()
    device_id = pairing_entry["device_id"]
    try:
        security.store_device_token(device_id, token)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    devices = STORE.read("devices.json", [])
    for device in devices:
        if device["id"] == device_id:
            device["token_hash"] = security.hash_secret(token)
            device["created_at"] = now.isoformat()
            break
    STORE.write("devices.json", devices)
    return {"device_id": device_id, "token": token}


@app.post("/api/admin/pairing-code")
async def create_pairing_code(request: Request, payload: PairingCodeCreateRequest) -> dict[str, Any]:
    _admin_loopback(request)
    _validate_host_for_admin(request)

    parsed_base = urlsplit(payload.base_url)
    if parsed_base.scheme != "https" or not parsed_base.hostname:
        raise HTTPException(status_code=422, detail="Pairing URL must be a valid HTTPS origin.")
    if parsed_base.hostname not in security._allowed_hosts():
        raise HTTPException(status_code=422, detail="Pairing hostname must be in SCREENDECK_ALLOWED_HOSTS.")
    code = secrets.token_urlsafe(32)
    pairing_id = secrets.token_urlsafe(24)
    PAIRING_CODES[code] = {
        "id": pairing_id,
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=60),
        "approved": False,
        "device_id": None,
        "device_name": payload.device_name,
    }
    qr_url = f"{payload.base_url.rstrip('/')}/?pair_code={quote(code)}&device_name={quote(payload.device_name)}"
    return {
        "pairing_code": code,
        "pairing_id": pairing_id,
        "expires_in_seconds": "60",
        "pair_url": f"{payload.base_url.rstrip('/')}/api/pair",
        "qr_url": qr_url,
        "qr_data_url": pairing.qr_svg_data_url(qr_url),
    }


@app.get("/api/admin/pairing-pending")
async def list_pending_pairing(request: Request) -> list[dict[str, Any]]:
    _require_loopback_admin(request)
    now = datetime.now(timezone.utc)
    expired = [code for code, entry in PAIRING_CODES.items() if entry["expires_at"] <= now]
    for code in expired:
        PAIRING_CODES.pop(code, None)
    return [
        {
            "id": entry["id"],
            "device_name": entry["device_name"],
            "approved": bool(entry.get("approved")),
            "expires_at": entry["expires_at"].isoformat(),
        }
        for entry in PAIRING_CODES.values()
    ]


@app.post("/api/devices/approve")
async def approve_pairing(request: Request, payload: PairApprovalRequest) -> dict[str, str]:
    _admin_loopback(request)
    _validate_host_for_admin(request)
    pairing_entry = next(
        (entry for entry in PAIRING_CODES.values() if entry["id"] == payload.pairing_id), None
    )
    if not pairing_entry or pairing_entry["expires_at"] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=404, detail="Pairing request is absent or expired.")
    if pairing_entry.get("approved"):
        raise HTTPException(status_code=409, detail="Pairing request was already approved.")
    if not payload.approve:
        PAIRING_CODES.pop(next(code for code, entry in PAIRING_CODES.items() if entry is pairing_entry), None)
        return {"status": "rejected", "pairing_id": payload.pairing_id}
    device_id = secrets.token_urlsafe(16)
    pairing_entry["device_id"] = device_id
    pairing_entry["approved"] = True
    devices = STORE.read("devices.json", [])
    devices.append(
        {
            "id": device_id,
            "name": pairing_entry["device_name"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "last_seen": None,
            "token_hash": None,
        }
    )
    STORE.write("devices.json", devices)
    return {"status": "approved", "device_id": device_id}


@app.get("/api/devices", response_model=list[DeviceModel])
async def list_devices() -> list[DeviceModel]:
    return [DeviceModel.model_validate({key: value for key, value in entry.items() if key != "token_hash"})
            for entry in STORE.read("devices.json", [])]


@app.get("/api/admin/devices", response_model=list[DeviceModel])
async def list_devices_local(request: Request) -> list[DeviceModel]:
    _require_loopback_admin(request)
    return await list_devices()


async def _revoke_device(device_id: str) -> dict[str, str]:
    devices = STORE.read("devices.json", [])
    updated = [device for device in devices if device["id"] != device_id]
    if len(updated) == len(devices):
        raise HTTPException(status_code=404, detail="Device not found.")
    STORE.write("devices.json", updated)
    security.delete_device_token(device_id)
    return {"status": "revoked"}


@app.delete("/api/devices/{device_id}")
async def revoke_device(device_id: str) -> dict[str, str]:
    return await _revoke_device(device_id)


@app.post("/api/admin/devices/{device_id}/revoke")
async def revoke_device_local(request: Request, device_id: str) -> dict[str, str]:
    _admin_loopback(request)
    _validate_host_for_admin(request)
    return await _revoke_device(device_id)


@app.post("/api/admin/scenes", response_model=SceneEntry, status_code=201)
async def create_scene_local(request: Request, payload: SceneWriteRequest) -> SceneEntry:
    _admin_loopback(request)
    _validate_host_for_admin(request)
    return await create_scene(SceneEntry(id=secrets.token_urlsafe(12), **payload.model_dump()))


@app.put("/api/admin/scenes/{scene_id}", response_model=SceneEntry)
async def update_scene_local(request: Request, scene_id: str, payload: SceneWriteRequest) -> SceneEntry:
    _admin_loopback(request)
    _validate_host_for_admin(request)
    return await update_scene(scene_id, SceneEntry(id=scene_id, **payload.model_dump()))


@app.delete("/api/admin/scenes/{scene_id}", response_model=OperationResult)
async def delete_scene_local(request: Request, scene_id: str) -> OperationResult:
    _admin_loopback(request)
    _validate_host_for_admin(request)
    return await delete_scene(scene_id)


@app.get("/api/monitors", response_model=list[MonitorModel])
async def get_monitors() -> list[MonitorModel]:
    try:
        found = await in_worker(monitors.enumerate_monitors)
        roles = STORE.read("config.json", {}).get("monitor_roles", {})
        return [monitor.model_copy(update={"role": roles.get(monitor.stable_key, "")}) for monitor in found]
    except monitors.MonitorError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.put("/api/monitors/{monitor_key}/role", response_model=MonitorModel)
async def rename_monitor_role(monitor_key: str, payload: dict[str, str]) -> MonitorModel:
    role = payload.get("role", "").strip()
    if not role or len(role) > 40:
        raise HTTPException(status_code=422, detail="Role must contain 1–40 characters.")
    found = await get_monitors()
    selected = next((monitor for monitor in found if monitor.stable_key == monitor_key), None)
    if selected is None:
        raise HTTPException(status_code=404, detail="Monitor not found.")
    config = STORE.read("config.json", {})
    roles = config.setdefault("monitor_roles", {})
    roles[monitor_key] = role
    STORE.write("config.json", config)
    return selected.model_copy(update={"role": role})


@app.get("/api/windows")
async def get_windows() -> list[dict[str, Any]]:
    monitor_list = await get_monitors()
    return [window.model_dump(mode="json") for window in await in_worker(windows.enumerate_windows, monitor_list)]


@app.get("/api/apps", response_model=list[AppEntry])
async def get_apps() -> list[AppEntry]:
    return sorted(_app_map().values(), key=lambda entry: (entry.order, entry.name.casefold()))


@app.put("/api/apps/{app_id}", response_model=AppEntry)
async def update_app_tile(app_id: str, update: AppTileUpdate) -> AppEntry:
    apps = _app_map()
    existing = apps.get(app_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="App not found.")
    editable = update.model_dump(exclude_unset=True)
    changed = existing.model_copy(update=editable)
    apps[app_id] = changed
    _save_apps(apps)
    return changed


@app.get("/api/scenes", response_model=list[SceneEntry])
async def get_scenes() -> list[SceneEntry]:
    return list(_scene_map().values())


@app.post("/api/scenes", response_model=SceneEntry, status_code=201)
async def create_scene(scene: SceneEntry) -> SceneEntry:
    scenes_by_id = _scene_map()
    if scene.id in scenes_by_id:
        raise HTTPException(status_code=409, detail="Scene id already exists.")
    _validate_scene_apps(scene)
    _validate_scene_monitors(scene, await get_monitors())
    scenes_by_id[scene.id] = scene
    _save_scenes(scenes_by_id)
    return scene


@app.put("/api/scenes/{scene_id}", response_model=SceneEntry)
async def update_scene(scene_id: str, scene: SceneEntry) -> SceneEntry:
    if scene.id != scene_id:
        raise HTTPException(status_code=400, detail="Scene ID in path and body must match.")
    scenes_by_id = _scene_map()
    if scene_id not in scenes_by_id:
        raise HTTPException(status_code=404, detail="Scene not found.")
    _validate_scene_apps(scene)
    _validate_scene_monitors(scene, await get_monitors())
    scenes_by_id[scene_id] = scene
    _save_scenes(scenes_by_id)
    return scene


@app.delete("/api/scenes/{scene_id}", response_model=OperationResult)
async def delete_scene(scene_id: str) -> OperationResult:
    scenes_by_id = _scene_map()
    if scenes_by_id.pop(scene_id, None) is None:
        raise HTTPException(status_code=404, detail="Scene not found.")
    _save_scenes(scenes_by_id)
    return OperationResult(success=True, message="Scene deleted.")


def _validate_scene_apps(scene: SceneEntry) -> None:
    apps = _app_map()
    missing = [item.app_id for item in scene.items if item.app_id not in apps]
    if missing:
        raise HTTPException(status_code=422, detail=f"Scene references unknown apps: {', '.join(missing)}")


def _scene_missing_monitors(scene: SceneEntry, monitor_list: list[MonitorModel]) -> list[str]:
    valid = _monitor_map(monitor_list)
    seen: list[str] = []
    for item in scene.items:
        if item.monitor not in valid and item.monitor not in seen:
            seen.append(item.monitor)
    return seen


def _validate_scene_monitors(scene: SceneEntry, monitor_list: list[MonitorModel]) -> None:
    missing = _scene_missing_monitors(scene, monitor_list)
    if missing:
        raise HTTPException(status_code=422, detail=f"Scene references unknown monitors: {', '.join(missing)}")


def _validate_target_on_admin_pc(app_entry: AppEntry) -> None:
    if app_entry.kind is AppKind.shell:
        if os.environ.get("SCREENDECK_ALLOW_SHELL_APPS") != "1":
            raise HTTPException(
                status_code=403,
                detail="Shell commands are disabled by default; enable only for a trusted PC-local workflow.",
            )
        return
    if app_entry.kind is AppKind.executable:
        executable = os.path.expandvars(app_entry.target)
        if not os.path.isabs(executable) or not os.path.isfile(executable):
            raise HTTPException(status_code=422, detail="Executable target must exist as an absolute path on this PC.")
    if app_entry.kind is AppKind.url:
        if app_entry.browser_path and (not os.path.isabs(app_entry.browser_path) or not os.path.isfile(app_entry.browser_path)):
            raise HTTPException(status_code=422, detail="Configured browser path must exist as an absolute path.")


@app.get("/api/admin/apps", response_model=list[AppEntry])
async def list_apps_local(request: Request) -> list[AppEntry]:
    _require_loopback_admin(request)
    return await get_apps()


@app.post("/api/admin/apps", response_model=AppEntry, status_code=201)
async def create_approved_app(request: Request, app_entry: AppEntry) -> AppEntry:
    """Local-PC-only app registration; never available to remote clients."""
    _require_loopback_admin(request)
    apps = _app_map()
    if app_entry.id in apps:
        raise HTTPException(status_code=409, detail="App id already exists.")
    _validate_target_on_admin_pc(app_entry)
    apps[app_entry.id] = app_entry
    _save_apps(apps)
    return app_entry


@app.put("/api/admin/apps/{app_id}", response_model=AppEntry)
async def replace_approved_app(request: Request, app_id: str, app_entry: AppEntry) -> AppEntry:
    """PC-local full target edit; remote access is rejected by middleware."""
    _require_loopback_admin(request)
    if app_id != app_entry.id:
        raise HTTPException(status_code=400, detail="App id in path and body must match.")
    apps = _app_map()
    if app_id not in apps:
        raise HTTPException(status_code=404, detail="App not found.")
    _validate_target_on_admin_pc(app_entry)
    apps[app_id] = app_entry
    _save_apps(apps)
    return app_entry


@app.delete("/api/admin/apps/{app_id}", response_model=OperationResult)
async def delete_approved_app(request: Request, app_id: str) -> OperationResult:
    _require_loopback_admin(request)
    apps = _app_map()
    if apps.pop(app_id, None) is None:
        raise HTTPException(status_code=404, detail="App not found.")
    _save_apps(apps)
    return OperationResult(success=True, message="Approved app deleted.")


def _require_loopback_admin(request: Request) -> None:
    _admin_loopback(request)
    _validate_host_for_admin(request)


def _validate_host_for_admin(request: Request) -> None:
    security.validate_host_origin(request)


def _monitor_map(monitor_list: list[MonitorModel]) -> dict[str, MonitorModel]:
    mapped = {monitor.stable_key: monitor for monitor in monitor_list}
    mapped.update({monitor.role: monitor for monitor in monitor_list if monitor.role})
    return mapped


@app.post("/api/launch", response_model=OperationResult)
async def launch(request: LaunchRequest) -> OperationResult:
    apps = _app_map()
    target_app = apps.get(request.app_id)
    if target_app is None:
        raise HTTPException(status_code=404, detail="Approved app not found.")
    monitor_list = await get_monitors()
    monitor = _monitor_map(monitor_list).get(request.monitor)
    if monitor is None:
        raise HTTPException(status_code=404, detail="Monitor key/role not found.")
    result = await in_worker(launch_and_place, target_app, monitor, request.mode)
    return OperationResult(success=result.success, message=result.message, data=result.__dict__)


@app.get("/api/scenes/{scene_id}/mismatches")
async def scene_mismatches(scene_id: str) -> dict[str, Any]:
    scene = _scene_map().get(scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found.")
    monitors_list = await get_monitors()
    missing = _scene_missing_monitors(scene, monitors_list)
    return {"scene_id": scene_id, "needs_remap": bool(missing), "missing_monitors": missing}


@app.post("/api/scenes/{scene_id}/remap", response_model=SceneEntry)
async def remap_scene_monitors(scene_id: str, payload: SceneRemapRequest) -> SceneEntry:
    scenes_by_id = _scene_map()
    scene = scenes_by_id.get(scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found.")
    monitors_list = await get_monitors()
    valid = _monitor_map(monitors_list)
    invalid_targets = [target for target in payload.mapping.values() if target not in valid]
    if invalid_targets:
        raise HTTPException(status_code=422, detail=f"Remap targets not connected: {', '.join(invalid_targets)}")
    updated_items = [
        item.model_copy(update={"monitor": payload.mapping.get(item.monitor, item.monitor)})
        for item in scene.items
    ]
    updated_scene = scene.model_copy(update={"items": updated_items})
    _validate_scene_monitors(updated_scene, monitors_list)
    scenes_by_id[scene_id] = updated_scene
    _save_scenes(scenes_by_id)
    return updated_scene


@app.post("/api/scenes/{scene_id}/run")
async def execute_scene(scene_id: str) -> dict[str, Any]:
    scene = _scene_map().get(scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="Scene not found.")
    app_map = _app_map()
    monitors_list = await get_monitors()
    missing = _scene_missing_monitors(scene, monitors_list)
    if missing:
        return {
            "scene_id": scene_id,
            "needs_remap": True,
            "missing_monitors": missing,
            "results": [
                {
                    "app_id": item.app_id,
                    "monitor": item.monitor,
                    "success": False,
                    "error": f"Monitor '{item.monitor}' is disconnected; remap required.",
                }
                for item in scene.items
                if item.monitor in missing
            ],
        }
    result = await in_worker(scenes.run_scene, scene, app_map, _monitor_map(monitors_list))
    return {"scene_id": scene_id, "needs_remap": False, "missing_monitors": [], "results": result}


async def _window_action(window_id: str, action: Any, monitor_key: str | None = None) -> OperationResult:
    if action is windows.move_window:
        if not monitor_key:
            raise HTTPException(status_code=422, detail="A destination monitor is required.")
        monitor_list = await get_monitors()
        monitor = _monitor_map(monitor_list).get(monitor_key)
        if monitor is None:
            raise HTTPException(status_code=404, detail="Destination monitor not found.")
        args = (window_id, monitor)
    else:
        args = (window_id,)
    try:
        await in_worker(action, *args)
    except windows.WindowOperationError as exc:
        raise HTTPException(status_code=403 if "needs admin" in str(exc).lower() else 400, detail=str(exc)) from exc
    return OperationResult(success=True, message="Window action completed.")


@app.post("/api/windows/{window_id}/move", response_model=OperationResult)
async def move_window(window_id: str, payload: WindowActionRequest) -> OperationResult:
    return await _window_action(window_id, windows.move_window, payload.monitor)


@app.post("/api/windows/{window_id}/close", response_model=OperationResult)
async def close_window(window_id: str) -> OperationResult:
    return await _window_action(window_id, windows.close_window)


@app.post("/api/windows/{window_id}/minimize", response_model=OperationResult)
async def minimize_window(window_id: str) -> OperationResult:
    return await _window_action(window_id, windows.minimize_window)


@app.post("/api/windows/{window_id}/maximize", response_model=OperationResult)
async def maximize_window(window_id: str) -> OperationResult:
    return await _window_action(window_id, windows.maximize_window)


@app.post("/api/windows/swap-monitors", response_model=OperationResult)
async def swap_monitors(payload: SwapMonitorsRequest) -> OperationResult:
    monitor_list = await get_monitors()
    monitor_map = _monitor_map(monitor_list)
    first, second = monitor_map.get(payload.first_monitor), monitor_map.get(payload.second_monitor)
    if first is None or second is None:
        raise HTTPException(status_code=404, detail="Both monitor keys/roles must be connected.")
    try:
        moved = await in_worker(
            windows.swap_monitor_contents,
            first.stable_key,
            second.stable_key,
            monitor_list,
        )
    except windows.WindowOperationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OperationResult(success=True, message=f"Swapped {moved} windows.")


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "phase": "3-scenes-and-live-view"}


@app.get("/admin", response_class=HTMLResponse)
async def local_admin_page(request: Request) -> HTMLResponse:
    security.validate_client_network(request)
    _require_loopback_admin(request)
    return HTMLResponse(admin_ui.ADMIN_HTML)


@app.websocket("/ws")
async def websocket_state(websocket: WebSocket) -> None:
    security.validate_host_origin(websocket)
    security.validate_client_network(websocket)
    await websocket.accept()
    try:
        auth = await asyncio.wait_for(websocket.receive_json(), timeout=5.0)
        token = auth.get("token") if isinstance(auth, dict) else None
        if not isinstance(token, str) or not token:
            await websocket.close(code=4401, reason="Token required in first WebSocket message")
            return
        devices = STORE.read("devices.json", [])
        device = next(
            (entry for entry in devices if entry.get("token_hash") == security.hash_secret(token)), None
        )
        if not device:
            await websocket.close(code=4401, reason="Invalid or revoked device token")
            return
        stored = security.get_device_token(device["id"])
        if stored is None or not secrets.compare_digest(stored, token):
            await websocket.close(code=4401, reason="Device token unavailable")
            return
        await websocket.send_json({"type": "authenticated"})
        while True:
            monitor_list = await in_worker(monitors.enumerate_monitors)
            window_list = await in_worker(windows.enumerate_windows, monitor_list)
            await websocket.send_json(
                {
                    "type": "state",
                    "monitors": [item.model_dump(mode="json") for item in monitor_list],
                    "windows": [item.model_dump(mode="json") for item in window_list],
                }
            )
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=1.0)
            except asyncio.TimeoutError:
                pass
    except (WebSocketDisconnect, asyncio.TimeoutError):
        return


if os.path.isdir(STATIC_DIRECTORY):
    app.mount("/", StaticFiles(directory=STATIC_DIRECTORY, html=True), name="phone-ui")


async def _serve_remote_with_local_admin(
    host: str, port: int, admin_port: int, cert: str, key: str
) -> None:
    import uvicorn

    remote_server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=port, ssl_certfile=cert, ssl_keyfile=key)
    )
    admin_server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=admin_port))
    print(f"ScreenDeck Remote HTTPS listening on https://{host}:{port}")
    print(f"ScreenDeck Local PC Admin listening on http://127.0.0.1:{admin_port}/admin")
    await asyncio.gather(remote_server.serve(), admin_server.serve())


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("SCREENDECK_HOST", "127.0.0.1")
    port = int(os.environ.get("SCREENDECK_PORT", "8765"))
    remote = os.environ.get("SCREENDECK_ALLOW_REMOTE") == "1"
    if remote:
        try:
            address = ipaddress.ip_address(host)
        except ValueError as exc:
            raise SystemExit("Remote bind must be a literal Tailscale IPv4 address.") from exc
        if address not in security.TAILSCALE_NET:
            raise SystemExit("Remote bind address must be within Tailscale CGNAT range 100.64.0.0/10.")
        admin_port = int(os.environ.get("SCREENDECK_ADMIN_PORT", str(port + 1)))
        if admin_port == port:
            raise SystemExit("SCREENDECK_ADMIN_PORT must differ from SCREENDECK_PORT.")
        cert, key = _validate_server_certificate()
        asyncio.run(_serve_remote_with_local_admin(host, port, admin_port, cert, key))
    else:
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise SystemExit("Non-remote mode binds to loopback only. Configure Tailscale HTTPS to enable remote access.")
        print(f"ScreenDeck Local Admin listening on http://{host}:{port}/admin")
        uvicorn.run("agent.main:app", host=host, port=port, reload=False)