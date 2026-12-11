"""Validated API and persistence models for ScreenDeck."""

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, ConfigDict, Field, model_validator


class WindowMode(str, Enum):
    fullscreen = "fullscreen"
    left_half = "left-half"
    right_half = "right-half"
    centered = "centered"


class AppKind(str, Enum):
    executable = "executable"
    url = "url"
    shell = "shell"


class MonitorModel(BaseModel):
    stable_key: str
    device_name: str
    description: str
    x: int
    y: int
    width: int
    height: int
    scale_factor: float | None
    is_primary: bool
    work_area: dict[str, int]
    hardware_identity: str | None = None
    role: str = ""


class WindowModel(BaseModel):
    id: str
    hwnd: int
    owner_pid: int
    process_start_time: str | None = None
    process_name: str | None = None
    title: str
    window_class: str
    monitor_key: str | None = None
    is_elevated: bool | None = None
    rect: dict[str, int] | None = None


class AppEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=100)
    kind: AppKind
    target: str = Field(min_length=1, max_length=2048)
    icon: str | None = None
    order: int = 0
    window_class: str | None = None
    process_name: str | None = None
    browser_path: str | None = None
    browser_profile: str | None = None
    reuse_existing: bool = True

    @model_validator(mode="after")
    def validate_target(self) -> "AppEntry":
        if self.kind is AppKind.url and not self.target.startswith(("https://", "http://")):
            raise ValueError("URL app targets must use http:// or https://")
        if self.kind is AppKind.shell and not self.target.strip():
            raise ValueError("Shell command target cannot be empty")
        return self


class AppTileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=2048)
    order: int | None = None


class SceneItem(BaseModel):
    app_id: str
    monitor: str = Field(min_length=1)
    mode: WindowMode = WindowMode.fullscreen


class SceneEntry(BaseModel):
    id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=100)
    items: list[SceneItem]


class SceneWriteRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    items: list[SceneItem]


class PairRequest(BaseModel):
    code: str = Field(min_length=16, max_length=128)
    device_name: str | None = Field(default=None, min_length=1, max_length=100)


class SceneRemapRequest(BaseModel):
    mapping: dict[str, str] = Field(min_length=1)


class PairingCodeCreateRequest(BaseModel):
    base_url: str = Field(min_length=8, max_length=512)
    device_name: str = Field(min_length=1, max_length=100)


class PairApprovalRequest(BaseModel):
    pairing_id: str = Field(min_length=16, max_length=128)
    approve: bool


class DeviceModel(BaseModel):
    id: str
    name: str
    created_at: str
    last_seen: str | None = None


class LaunchRequest(BaseModel):
    app_id: str
    monitor: str
    mode: WindowMode = WindowMode.fullscreen


class WindowActionRequest(BaseModel):
    monitor: str | None = None


class SwapMonitorsRequest(BaseModel):
    first_monitor: str
    second_monitor: str


class OperationResult(BaseModel):
    success: bool
    message: str
    data: dict[str, object] | None = None


class ApiError(BaseModel):
    error: str
    detail: str