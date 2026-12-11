from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import phase0_spike as spike


class Phase0ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.monitor = spike.MonitorInfo(
            stable_key="\\.\\display1",
            device_name="\\.\\DISPLAY1",
            description="Display 1",
            x=-1920,
            y=0,
            width=1920,
            height=1080,
            scale_factor=1.25,
            is_primary=False,
            work_area=spike.Rect(-1920, 0, 0, 1040),
            hardware_identity=None,
        )
        self.window = spike.WindowInfo(
            hwnd=100,
            owner_pid=200,
            process_start_time=None,
            process_name=None,
            title="Protected window",
            window_class="TestClass",
            metadata_errors=("open_process_error_5",),
        )

    def test_stable_key_uses_device_and_optional_hardware_identity(self) -> None:
        self.assertEqual(spike.stable_monitor_key(" DISPLAY1 ", None), "display1")
        self.assertEqual(
            spike.stable_monitor_key("DISPLAY1", "MONITOR\\ABC"),
            "display1|monitor\\abc",
        )
        with self.assertRaises(ValueError):
            spike.stable_monitor_key("  ", None)

    def test_report_preserves_negative_coordinates_and_work_area(self) -> None:
        report = spike.build_report([self.monitor], [self.window], "per-monitor-v2")
        encoded = json.dumps(report)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["monitors"][0]["x"], -1920)
        self.assertEqual(decoded["monitors"][0]["work_area"]["right"], 0)
        self.assertEqual(decoded["monitors"][0]["scale_factor"], 1.25)
        self.assertEqual(decoded["visible_windows"][0]["metadata_errors"], ["open_process_error_5"])

    def test_report_marks_active_tests_not_run(self) -> None:
        report = spike.build_report([self.monitor], [self.window], "per-monitor-v2")
        self.assertEqual(report["run_mode"], "report-only")
        self.assertTrue(
            all(value == "not_run_report_only_mode" for value in report["active_tests"].values())
        )

    def test_summary_includes_positions_and_no_active_test_claim(self) -> None:
        summary = spike.format_summary(
            spike.build_report([self.monitor], [self.window], "per-monitor-v2")
        )
        self.assertIn("position=(-1920, 0)", summary)
        self.assertIn("Visible top-level windows: 1", summary)
        self.assertIn("tests: NOT RUN", summary)

    def test_default_args_are_report_only_and_main_only_invokes_inventory(self) -> None:
        args = spike.parse_args([])
        self.assertEqual(args.output, Path("phase0-report.json"))
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "report.json"
            with (
                patch.object(spike, "enable_per_monitor_dpi_awareness", return_value="mocked"),
                patch.object(spike, "enumerate_monitors", return_value=[self.monitor]),
                patch.object(spike, "enumerate_visible_windows", return_value=[self.window]),
                patch("builtins.print"),
            ):
                self.assertEqual(spike.main(["--output", str(output)]), 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["run_mode"], "report-only")
            self.assertTrue(
                all(value == "not_run_report_only_mode" for value in payload["active_tests"].values())
            )

    def test_inventory_error_returns_nonzero_without_other_actions(self) -> None:
        with patch.object(
            spike, "enable_per_monitor_dpi_awareness", side_effect=spike.Phase0Error("mock failure")
        ), patch("builtins.print"):
            self.assertEqual(spike.main(["--output", "unused.json"]), 1)


if __name__ == "__main__":
    unittest.main()