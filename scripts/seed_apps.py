"""Register ScreenDeck's initial app presets into %APPDATA%/ScreenDeck/apps.json."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.models import AppEntry, AppKind
from agent.storage import JsonStore


PRESET_APPS: list[dict[str, object]] = [
    {
        "id": "notepad",
        "name": "Notepad",
        "kind": "executable",
        "target": r"C:\Windows\System32\notepad.exe",
        "icon": "app",
        "order": 0,
        "window_class": "Notepad",
        "process_name": "notepad.exe",
        "reuse_existing": True,
    },
    {
        "id": "antigravity-ide",
        "name": "Antigravity IDE",
        "kind": "executable",
        "target": r"D:\Programs\Antigravity IDE\Antigravity IDE.exe",
        "icon": "code",
        "order": 1,
        "window_class": "Chrome_WidgetWin_1",
        "process_name": "Antigravity IDE.exe",
        "reuse_existing": True,
    },
    {
        "id": "cursor",
        "name": "Cursor",
        "kind": "executable",
        "target": r"D:\Programs\Cursor\cursor\Cursor.exe",
        "icon": "code",
        "order": 2,
        "window_class": "Chrome_WidgetWin_1",
        "process_name": "Cursor.exe",
        "reuse_existing": True,
    },
    {
        "id": "chrome-zone-a",
        "name": "Chrome (Zone A)",
        "kind": "url",
        "target": "https://www.google.com",
        "icon": "globe",
        "order": 3,
        "window_class": "Chrome_WidgetWin_1",
        "process_name": "chrome.exe",
        "browser_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "browser_profile": "Profile 18",
        "reuse_existing": False,
    },
    {
        "id": "chrome-ronak",
        "name": "Chrome (Ronak)",
        "kind": "url",
        "target": "https://www.google.com",
        "icon": "globe",
        "order": 4,
        "window_class": "Chrome_WidgetWin_1",
        "process_name": "chrome.exe",
        "browser_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "browser_profile": "Profile 1",
        "reuse_existing": False,
    },
    {
        "id": "chrome-work",
        "name": "Chrome (Work)",
        "kind": "url",
        "target": "https://www.google.com",
        "icon": "globe",
        "order": 5,
        "window_class": "Chrome_WidgetWin_1",
        "process_name": "chrome.exe",
        "browser_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "browser_profile": "Profile 6",
        "reuse_existing": False,
    },
    {
        "id": "chrome-bvm",
        "name": "Chrome (BVM)",
        "kind": "url",
        "target": "https://www.google.com",
        "icon": "globe",
        "order": 6,
        "window_class": "Chrome_WidgetWin_1",
        "process_name": "chrome.exe",
        "browser_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "browser_profile": "Profile 2",
        "reuse_existing": False,
    },
    {
        "id": "folder-screendesk",
        "name": "Screendesk Folder",
        "kind": "shell",
        "target": 'explorer.exe "E:\\Screendesk"',
        "icon": "folder",
        "order": 7,
        "window_class": "CabinetWClass",
        "process_name": "explorer.exe",
        "reuse_existing": False,
    },
    {
        "id": "folder-e-drive",
        "name": "E Drive",
        "kind": "shell",
        "target": "explorer.exe E:\\",
        "icon": "folder",
        "order": 8,
        "window_class": "CabinetWClass",
        "process_name": "explorer.exe",
        "reuse_existing": False,
    },
    {
        "id": "lenovo-vantage",
        "name": "Lenovo Vantage",
        "kind": "shell",
        "target": r"explorer.exe shell:AppsFolder\E046963F.LenovoCompanion_k1h2ywk1493x8!App",
        "icon": "app",
        "order": 9,
        "window_class": "ApplicationFrameWindow",
        "process_name": "ApplicationFrameHost.exe",
        "reuse_existing": False,
    },
    {
        "id": "settings",
        "name": "Settings",
        "kind": "shell",
        "target": "explorer.exe ms-settings:",
        "icon": "app",
        "order": 10,
        "window_class": "ApplicationFrameWindow",
        "process_name": "ApplicationFrameHost.exe",
        "reuse_existing": False,
    },
    {
        "id": "riot-client",
        "name": "Riot Client",
        "kind": "executable",
        "target": r"E:\Riot Games\Riot Client\Riot Client.exe",
        "icon": "app",
        "order": 11,
        "window_class": None,
        "process_name": "Riot Client.exe",
        "reuse_existing": True,
    },
    {
        "id": "valorant",
        "name": "VALORANT",
        "kind": "shell",
        "target": '"E:\\Riot Games\\Riot Client\\RiotClientServices.exe" --launch-product=valorant --launch-patchline=live',
        "icon": "app",
        "order": 12,
        "window_class": None,
        "process_name": "VALORANT-Win64-Shipping.exe",
        "reuse_existing": True,
    },
]


def seed_apps(store: JsonStore | None = None, *, dry_run: bool = False, once: bool = False) -> int:
    """Validate and merge PRESET_APPS into apps.json, returning the total count."""
    target_store = None if dry_run else (store or JsonStore())
    marker = target_store.directory / ".seeded_apps_v1" if target_store else None
    if once and marker is not None and marker.exists():
        return len(target_store.read("apps.json", []))

    validated: list[AppEntry] = []
    for raw in PRESET_APPS:
        entry = AppEntry.model_validate(raw)
        if not dry_run:
            if entry.kind is AppKind.executable and not Path(entry.target).is_file():
                print(f"Skipping missing executable {entry.id}: {entry.target}")
                continue
            if entry.kind is AppKind.url and entry.browser_path and not Path(entry.browser_path).is_file():
                print(f"Skipping missing browser_path for {entry.id}: {entry.browser_path}")
                continue
        validated.append(entry)

    if dry_run:
        return len(validated)

    assert target_store is not None and marker is not None

    existing = {
        item["id"]: AppEntry.model_validate(item)
        for item in target_store.read("apps.json", [])
    }
    for entry in validated:
        existing[entry.id] = entry

    ordered = sorted(existing.values(), key=lambda item: (item.order, item.name.casefold()))
    target_store.write("apps.json", [item.model_dump(mode="json") for item in ordered])
    marker.write_text("seeded\n", encoding="utf-8")
    return len(ordered)


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    once = "--once" in sys.argv
    count = seed_apps(dry_run=dry_run, once=once)
    mode = "Dry-run validated" if dry_run else "Configured"
    print(f"{mode} {count} apps.")


if __name__ == "__main__":
    main()
