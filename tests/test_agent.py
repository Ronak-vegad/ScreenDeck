from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from agent import launcher, main as agent_main, scenes, security, storage, windows
from agent.models import AppEntry, AppKind, MonitorModel, SceneEntry, SceneItem, WindowMode, WindowModel


def _sample_monitors() -> list[MonitorModel]:
    return [
        MonitorModel(
            stable_key="display1|hw1",
            device_name="\\\\.\\DISPLAY1",
            description="Primary Monitor",
            x=0,
            y=0,
            width=1920,
            height=1080,
            scale_factor=1.0,
            is_primary=True,
            work_area={"left": 0, "top": 0, "right": 1920, "bottom": 1040},
            hardware_identity="hw1",
            role="Center",
        ),
        MonitorModel(
            stable_key="display2|hw2",
            device_name="\\\\.\\DISPLAY2",
            description="Left Monitor",
            x=-1920,
            y=0,
            width=1920,
            height=1080,
            scale_factor=1.25,
            is_primary=False,
            work_area={"left": -1920, "top": 0, "right": 0, "bottom": 1040},
            hardware_identity="hw2",
            role="Left",
        ),
    ]


class StorageAndSecurityUnitTests(unittest.TestCase):
    def test_json_store_atomic_roundtrip_and_path_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = storage.JsonStore(Path(tmp))
            self.assertEqual(store.read("missing.json", []), [])
            store.write("apps.json", [{"id": "vscode"}])
            self.assertEqual(store.read("apps.json", []), [{"id": "vscode"}])
            with self.assertRaises(ValueError):
                store.read("../secret.json", [])

    def test_rate_limiter_enforces_limit(self) -> None:
        limiter = security.RateLimiter(limit=2, window_seconds=60)
        limiter.check("100.64.0.10")
        limiter.check("100.64.0.10")
        with self.assertRaises(Exception):
            limiter.check("100.64.0.10")

    def test_tailscale_network_check(self) -> None:
        req_tailscale = SimpleNamespace(client=SimpleNamespace(host="100.100.10.5"))
        req_public = SimpleNamespace(client=SimpleNamespace(host="8.8.8.8"))
        req_loopback = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
        with patch.dict(os.environ, {"SCREENDECK_ALLOW_REMOTE": "1"}):
            security.validate_client_network(req_tailscale)
            security.validate_client_network(req_loopback)
            with self.assertRaises(Exception):
                security.validate_client_network(req_public)

    def test_host_origin_validation_blocks_dns_rebinding(self) -> None:
        bad_req = SimpleNamespace(
            headers={"host": "evil.example.com:8765"},
            client=SimpleNamespace(host="127.0.0.1"),
        )
        with patch.dict(os.environ, {"SCREENDECK_ALLOWED_HOSTS": "pc.tailnet.ts.net"}):
            with self.assertRaises(Exception):
                security.validate_host_origin(bad_req)

        good_req = SimpleNamespace(
            headers={"host": "pc.tailnet.ts.net:8765", "origin": "https://pc.tailnet.ts.net:8765"},
            client=SimpleNamespace(host="100.64.0.5"),
        )
        with patch.dict(os.environ, {"SCREENDECK_ALLOWED_HOSTS": "pc.tailnet.ts.net"}):
            security.validate_host_origin(good_req)


class WindowAndLauncherUnitTests(unittest.TestCase):
    def test_dwm_compensation_expands_outer_bounds(self) -> None:
        self.assertEqual(
            windows.compensate_rect_for_dwm(0, 0, 960, 1040, (7, 0, 7, 7)),
            (-7, 0, 974, 1047),
        )

    def test_reuse_existing_avoids_launching_duplicate_process(self) -> None:
        monitor = _sample_monitors()[0]
        app = AppEntry(
            id="code",
            name="VS Code",
            kind=AppKind.executable,
            target=sys.executable,
            window_class="Chrome_WidgetWin_1",
            process_name="Code.exe",
            reuse_existing=True,
        )
        existing = WindowModel(
            id="101:202:999",
            hwnd=101,
            owner_pid=202,
            process_start_time="999",
            process_name="Code.exe",
            title="ScreenDeck",
            window_class="Chrome_WidgetWin_1",
            monitor_key=monitor.stable_key,
        )
        with (
            patch.object(launcher, "enumerate_windows", return_value=[existing]),
            patch.object(launcher, "_launch_target") as spawn_mock,
            patch.object(launcher, "place_window") as place_mock,
        ):
            result = launcher.launch_and_place(app, monitor, WindowMode.fullscreen, timeout=0.5)
        self.assertTrue(result.success)
        self.assertEqual(result.window_id, "101:202:999")
        spawn_mock.assert_not_called()
        place_mock.assert_called_once_with("101:202:999", monitor, "fullscreen")

    def test_new_window_diff_detects_handoff_pid(self) -> None:
        monitor = _sample_monitors()[1]
        app = AppEntry(
            id="chrome",
            name="Chrome",
            kind=AppKind.url,
            target="https://example.com",
            window_class="Chrome_WidgetWin_1",
            reuse_existing=False,
        )
        before_win = WindowModel(
            id="1:10:1",
            hwnd=1,
            owner_pid=10,
            process_start_time="1",
            process_name="chrome.exe",
            title="Existing Tab",
            window_class="Chrome_WidgetWin_1",
        )
        new_win = WindowModel(
            id="2:10:1",
            hwnd=2,
            owner_pid=10,
            process_start_time="1",
            process_name="chrome.exe",
            title="Example Domain",
            window_class="Chrome_WidgetWin_1",
        )
        with (
            patch.object(launcher, "enumerate_windows", side_effect=[[before_win], [before_win, new_win]]),
            patch.object(launcher, "_launch_target", return_value=999),
            patch.object(launcher, "place_window") as place_mock,
        ):
            result = launcher.launch_and_place(app, monitor, WindowMode.left_half, timeout=1.0)
        self.assertTrue(result.success)
        self.assertEqual(result.launch_pid, 999)
        self.assertEqual(result.window_owner_pid, 10)
        self.assertEqual(result.window_id, "2:10:1")
        place_mock.assert_called_once_with("2:10:1", monitor, "left-half")

    def test_shell_launch_requires_env_opt_in(self) -> None:
        app = AppEntry(id="cmd", name="Echo", kind=AppKind.shell, target="echo hi")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SCREENDECK_ALLOW_SHELL_APPS", None)
            with self.assertRaises(launcher.LaunchError):
                launcher._launch_target(app)

    def test_swap_monitor_contents_rolls_back_on_error(self) -> None:
        monitors = _sample_monitors()
        win_a = WindowModel(
            id="10:1:1", hwnd=10, owner_pid=1, title="A", window_class="X", monitor_key=monitors[0].stable_key
        )
        win_b = WindowModel(
            id="20:2:1", hwnd=20, owner_pid=2, title="B", window_class="X", monitor_key=monitors[1].stable_key
        )
        calls: list[tuple[str, str]] = []

        def fake_move(win_id: str, mon: MonitorModel) -> None:
            calls.append((win_id, mon.stable_key))
            if win_id == "20:2:1" and mon.stable_key == monitors[0].stable_key:
                raise windows.WindowOperationError("Access denied (needs admin)")

        with (
            patch.object(windows, "enumerate_windows", return_value=[win_a, win_b]),
            patch.object(windows, "move_window", side_effect=fake_move),
        ):
            with self.assertRaises(windows.WindowOperationError):
                windows.swap_monitor_contents(monitors[0].stable_key, monitors[1].stable_key, monitors)
        self.assertIn(("10:1:1", monitors[0].stable_key), calls)


class ApiEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = storage.JsonStore(Path(self.temp_dir.name))
        self.tokens: dict[str, str] = {}
        self.monitors = _sample_monitors()
        agent_main.PAIRING_CODES.clear()

        self.patches = [
            patch.object(agent_main, "STORE", self.store),
            patch.dict(os.environ, {"SCREENDECK_ALLOWED_HOSTS": "pc.tailnet.ts.net", "SCREENDECK_ALLOW_REMOTE": "0"}),
            patch.object(security, "store_device_token", side_effect=lambda dev, tok: self.tokens.__setitem__(dev, tok)),
            patch.object(security, "get_device_token", side_effect=lambda dev: self.tokens.get(dev)),
            patch.object(security, "delete_device_token", side_effect=lambda dev: self.tokens.pop(dev, None)),
            patch.object(agent_main.monitors, "enable_dpi_awareness", return_value="mocked"),
            patch.object(agent_main.monitors, "enumerate_monitors", side_effect=lambda: list(self.monitors)),
        ]
        for p in self.patches:
            p.start()
        self.client = TestClient(agent_main.app)

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self.temp_dir.cleanup()

    def _pair_phone(self, name: str = "Pixel 9") -> tuple[str, str]:
        created = self.client.post(
            "/api/admin/pairing-code",
            json={"base_url": "https://pc.tailnet.ts.net:8765", "device_name": name},
            headers={"host": "localhost:8765"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        body = created.json()
        self.assertIn("qr_url", body)

        approved = self.client.post(
            "/api/devices/approve",
            json={"pairing_id": body["pairing_id"], "approve": True},
            headers={"host": "localhost:8765"},
        )
        self.assertEqual(approved.status_code, 200)

        exchanged = self.client.post(
            "/api/pair",
            json={"code": body["pairing_code"]},
            headers={"host": "localhost:8765"},
        )
        self.assertEqual(exchanged.status_code, 200, exchanged.text)
        data = exchanged.json()
        return data["device_id"], data["token"]

    def test_unpaired_rejected_and_revocation_takes_effect_immediately(self) -> None:
        unauth = self.client.get("/api/monitors", headers={"host": "localhost:8765"})
        self.assertEqual(unauth.status_code, 401)

        device_id, token = self._pair_phone()
        auth_headers = {"host": "localhost:8765", "Authorization": f"Bearer {token}"}

        monitors_resp = self.client.get("/api/monitors", headers=auth_headers)
        self.assertEqual(monitors_resp.status_code, 200)
        self.assertEqual(len(monitors_resp.json()), 2)

        revoked = self.client.post(f"/api/admin/devices/{device_id}/revoke", headers={"host": "localhost:8765"})
        self.assertEqual(revoked.status_code, 200)

        after_revoke = self.client.get("/api/monitors", headers=auth_headers)
        self.assertEqual(after_revoke.status_code, 401)

    def test_app_creation_pc_only_and_phone_tile_customization(self) -> None:
        _, token = self._pair_phone()
        auth_headers = {"host": "localhost:8765", "Authorization": f"Bearer {token}"}

        admin_page = self.client.get("/admin", headers={"host": "localhost:8765"})
        self.assertEqual(admin_page.status_code, 200)
        self.assertIn("ScreenDeck — Local PC Admin", admin_page.text)

        created = self.client.post(
            "/api/admin/apps",
            json={
                "id": "python",
                "name": "Python",
                "kind": "executable",
                "target": sys.executable,
                "window_class": "ConsoleWindowClass",
            },
            headers={"host": "localhost:8765"},
        )
        self.assertEqual(created.status_code, 201, created.text)

        renamed = self.client.put(
            "/api/apps/python",
            json={"name": "Python REPL", "icon": "terminal", "order": 2},
            headers=auth_headers,
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["name"], "Python REPL")
        self.assertEqual(renamed.json()["target"], sys.executable)

        # Remote client cannot send extra target fields to PUT /api/apps/{id}.
        forbidden_edit = self.client.put(
            "/api/apps/python",
            json={"target": "calc.exe"},
            headers=auth_headers,
        )
        self.assertEqual(forbidden_edit.status_code, 422)

    def test_scene_mismatch_detection_and_remap(self) -> None:
        _, token = self._pair_phone()
        auth_headers = {"host": "localhost:8765", "Authorization": f"Bearer {token}"}

        self.client.post(
            "/api/admin/apps",
            json={"id": "docs", "name": "Docs", "kind": "url", "target": "https://example.com"},
            headers={"host": "localhost:8765"},
        )
        scene_resp = self.client.post(
            "/api/scenes",
            json={
                "id": "coding",
                "name": "Coding Mode",
                "items": [{"app_id": "docs", "monitor": "display2|hw2", "mode": "left-half"}],
            },
            headers=auth_headers,
        )
        self.assertEqual(scene_resp.status_code, 201)

        # Simulate disconnecting the second monitor.
        self.monitors = [self.monitors[0]]
        run_resp = self.client.post("/api/scenes/coding/run", headers=auth_headers)
        self.assertEqual(run_resp.status_code, 200)
        run_data = run_resp.json()
        self.assertTrue(run_data["needs_remap"])
        self.assertEqual(run_data["missing_monitors"], ["display2|hw2"])

        remap_resp = self.client.post(
            "/api/scenes/coding/remap",
            json={"mapping": {"display2|hw2": "display1|hw1"}},
            headers=auth_headers,
        )
        self.assertEqual(remap_resp.status_code, 200)
        self.assertEqual(remap_resp.json()["items"][0]["monitor"], "display1|hw1")

    def test_websocket_first_message_auth_and_state_push(self) -> None:
        _, token = self._pair_phone()
        sample_win = WindowModel(
            id="55:66:77",
            hwnd=55,
            owner_pid=66,
            process_start_time="77",
            process_name="notepad.exe",
            title="Notes",
            window_class="Notepad",
            monitor_key="display1|hw1",
        )
        with patch.object(agent_main.windows, "enumerate_windows", return_value=[sample_win]):
            with self.client.websocket_connect("/ws", headers={"host": "localhost:8765"}) as ws:
                ws.send_json({"token": token})
                auth_msg = ws.receive_json()
                self.assertEqual(auth_msg["type"], "authenticated")
                state_msg = ws.receive_json()
                self.assertEqual(state_msg["type"], "state")
                self.assertEqual(len(state_msg["monitors"]), 2)
                self.assertEqual(state_msg["windows"][0]["title"], "Notes")


if __name__ == "__main__":
    unittest.main()
