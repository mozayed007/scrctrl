from __future__ import annotations

import configparser
import contextlib
import io
import json
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from subprocess import CompletedProcess, Popen
from typing import Any

from scrcpy_agent import AgentService, AndroidComputer
from scrcpy_capabilities import parse_help_options, recommend_recipe, validate_scrcpy_args
from scrcpy_cli import build_parser, run_agent_command
from scrcpy_manager import Device, ScrcpyManager
from scrcpy_mcp import ScrcpyMcpServer


class FakeProcess:
    pid = 12345


class FakeManager(ScrcpyManager):
    def __init__(self) -> None:
        self.adb_calls: list[tuple[str, ...]] = []
        self.run_calls: list[list[str]] = []
        self.scrcpy_calls: list[tuple[list[str], bool, bool]] = []
        self.shell_outputs: list[str] = []

    def list_devices(self) -> list[Device]:
        return [Device(serial="USB123", state="device", kind="USB", model="Pixel", android="15")]

    def get_profile(self, profile_name: str) -> dict[str, str]:
        if profile_name != "MainPhone":
            raise ValueError(f"Profile '{profile_name}' was not found")
        return {
            "name": "MainPhone",
            "nickname": "Main Phone",
            "ip": "",
            "serial": "USB123",
            "quality": "balanced",
            "mode": "mirror",
            "video_codec": "",
            "audio_codec": "",
            "audio_source": "",
            "render_fit": "",
            "window_aspect_ratio_lock": "yes",
        }

    def list_profiles(self) -> list[dict[str, str]]:
        return [self.get_profile("MainPhone")]

    def get_quality_settings(self, preset: str) -> dict[str, str]:
        return {
            "name": preset,
            "video_bitrate": "8M",
            "max_fps": "60",
            "audio_buffer": "10",
            "audio_delay": "40",
            "video_buffer": "30",
            "resolution": "",
            "video_codec": "h264",
            "audio_codec": "opus",
            "audio_source": "output",
        }

    def get_quality_config(self) -> configparser.ConfigParser:
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str  # type: ignore[method-assign,assignment]
        parser["balanced"] = {"video_bitrate": "8M", "max_fps": "60"}
        return parser

    def get_last_used(self) -> configparser.ConfigParser:
        parser = configparser.ConfigParser(interpolation=None)
        parser["lastused"] = {"profile": "MainPhone", "connection_type": "usb", "last_connection": "USB123"}
        return parser

    def run(
        self,
        args: Sequence[str],
        *,
        check: bool = False,
        capture_output: bool = True,
        text: bool = True,
        timeout: int | None = None,
    ) -> CompletedProcess[Any]:
        del check, capture_output, timeout
        self.run_calls.append(list(args))
        for flag in ("--list-apps", "--list-cameras", "--list-camera-sizes", "--list-displays", "--list-encoders"):
            if flag in args:
                return CompletedProcess(args, 0, stdout=f"{flag} output\nitem.one\n", stderr="")
        stdout: bytes | str = b"\x89PNG\r\n" if not text else ""
        return CompletedProcess(args, 0, stdout=stdout, stderr=b"" if not text else "")

    def adb(self, *args: str, check: bool = False, timeout: int | None = None) -> CompletedProcess[str]:
        del check, timeout
        self.adb_calls.append(args)
        if "cat" in args:
            return CompletedProcess(
                list(args),
                0,
                stdout='<hierarchy><node text="OK" resource-id="button_ok" class="android.widget.Button" bounds="[0,0][10,10]" clickable="true" enabled="true" /></hierarchy>',
                stderr="",
            )
        return CompletedProcess(list(args), 0, stdout="ok", stderr="")

    def adb_shell(self, serial: str, shell_command: Sequence[str]) -> str:
        del serial, shell_command
        if self.shell_outputs:
            return self.shell_outputs.pop(0)
        return "mCurrentFocus=Window{u0 com.example.app/.MainActivity}"

    def scrcpy(
        self, args: Sequence[str], check: bool = False, detach: bool = False, quiet: bool = False
    ) -> int | Popen[Any]:
        del check
        self.scrcpy_calls.append((list(args), detach, quiet))
        if detach:
            return FakeProcess()  # type: ignore[return-value]
        return 0


class AgentServiceTests(unittest.TestCase):
    def test_build_scrcpy_command_returns_json_safe_command(self) -> None:
        service = AgentService(FakeManager())

        result = service.build_scrcpy_command("MainPhone", quality_override="balanced", extra=["--no-control"])

        self.assertEqual(result["profile"], "MainPhone")
        self.assertEqual(result["connection"], "USB123")
        self.assertIn("--video-bit-rate=8M", result["args"])
        self.assertIn("--no-control", result["args"])
        self.assertIn("command_text", result)

    def test_scrcpy_catalog_exposes_known_shortcuts_and_recipes(self) -> None:
        service = AgentService(FakeManager())

        shortcuts = service.list_scrcpy_shortcuts()["shortcuts"]
        recipes = service.list_scrcpy_recipes()["recipes"]

        flattened = {shortcut for item in shortcuts for shortcut in item["shortcuts"]}
        self.assertIn("MOD+q", flattened)
        self.assertIn("MOD+f", flattened)
        self.assertIn("MOD+h", flattened)
        self.assertIn("MOD+b", flattened)
        self.assertIn("MOD+v", flattened)
        self.assertIn("MOD+t", flattened)
        self.assertIn("virtual-app", {item["name"] for item in recipes})

    def test_scrcpy_recipe_substitutes_package_and_command(self) -> None:
        result = recommend_recipe("virtual-app", package="org.videolan.vlc")

        self.assertIn("--start-app=org.videolan.vlc", result["args"])
        self.assertIn("--new-display", result["args"])

    def test_validate_scrcpy_args_accepts_known_and_rejects_unknown(self) -> None:
        known = {"--no-control", "--new-display", "--start-app"}

        accepted = validate_scrcpy_args(
            ["--no-control", "--new-display", "--start-app=org.videolan.vlc"], known_options=known
        )
        rejected = validate_scrcpy_args(["--not-real", "plain-value"], known_options=known)

        self.assertTrue(accepted["ok"])
        self.assertFalse(rejected["ok"])
        self.assertEqual(len(rejected["errors"]), 2)

    def test_parse_help_options_detects_local_style_options(self) -> None:
        options = parse_help_options("    --list-apps\n    --new-display[=[<width>x<height>][/<dpi>]]\n")

        self.assertIn("--list-apps", options)
        self.assertIn("--new-display", options)

    def test_launch_app_app_only_uses_monkey(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)

        result = service.launch_app("USB123", "com.example.app", mode="app_only")

        self.assertEqual(result["status"], "completed")
        self.assertEqual(manager.adb_calls[-1][:6], ("-s", "USB123", "shell", "monkey", "-p", "com.example.app"))

    def test_scrcpy_list_tools_use_scrcpy_safe_list_flags(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)

        result = service.list_apps("USB123")

        self.assertEqual(result["returncode"], 0)
        self.assertIn("item.one", result["lines"])
        self.assertIn("--list-apps", manager.run_calls[-1])

    def test_android_computer_translates_actions(self) -> None:
        manager = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            computer = AndroidComputer(manager, "USB123", Path(tmp))

            screenshot = computer.screenshot()
            ui = computer.dump_ui()
            tap = computer.tap(10, 20)
            typed = computer.type_text("hello world")
            key = computer.keyevent("back")

        self.assertTrue(Path(screenshot["path"]).name.endswith(".png"))
        self.assertEqual(ui["node_count"], 1)
        self.assertEqual(tap["status"], "completed")
        self.assertEqual(typed["adb_text"], "hello%sworld")
        self.assertEqual(key["keyevent"], "KEYCODE_BACK")
        self.assertIn("exec-out", manager.run_calls[0])

    def test_policy_blocks_observe_only_control(self) -> None:
        service = AgentService(FakeManager())
        session = service.android_session_start("USB123", "inspect only", observe_only=True)["session"]

        result = service.android_tap(session["session_id"], 1, 2)

        self.assertEqual(result["status"], "blocked")
        self.assertIn("observe-only", result["reason"])

    def test_policy_requires_approval_for_risky_text_and_approval_executes(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)
        session = service.android_session_start(
            "USB123",
            "test app",
            allowed_packages=["com.example.app"],
        )["session"]

        result = service.android_type_text(session["session_id"], "delete account")
        self.assertEqual(result["status"], "approval_required")

        approved = service.approve_action(session["session_id"], result["approval_id"])

        self.assertEqual(approved["result"]["status"], "completed")
        self.assertEqual(manager.adb_calls[-1][-2:], ("text", "delete%saccount"))

    def test_policy_blocks_package_outside_allowlist(self) -> None:
        service = AgentService(FakeManager())
        session = service.android_session_start(
            "USB123",
            "test app",
            allowed_packages=["com.example.app"],
        )["session"]

        result = service.android_start_app(session["session_id"], "com.other.app")

        self.assertEqual(result["status"], "blocked")
        self.assertIn("outside the session allowlist", result["reason"])

    def test_persistent_session_loads_in_new_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "sessions"
            first = AgentService(FakeManager(), artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            session = first.android_session_start("USB123", "persist this session")["session"]

            second = AgentService(FakeManager(), artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            result = second.android_tap(session["session_id"], 5, 6)

            session_path = session_dir / f"{session['session_id']}.json"
            self.assertTrue(session_path.exists())
            self.assertEqual(result["result"]["status"], "completed")
            self.assertEqual(result["session"]["session_id"], session["session_id"])
            self.assertGreaterEqual(len(result["session"]["action_log"]), 2)

    def test_persistent_pending_approval_executes_in_new_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "sessions"
            first = AgentService(FakeManager(), artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            session = first.android_session_start("USB123", "persist approval", allowed_packages=["com.example.app"])[
                "session"
            ]
            approval = first.android_type_text(session["session_id"], "delete account")

            manager = FakeManager()
            second = AgentService(manager, artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            result = second.approve_action(session["session_id"], approval["approval_id"])

            self.assertEqual(result["result"]["status"], "completed")
            self.assertEqual(manager.adb_calls[-1][-2:], ("text", "delete%saccount"))

    def test_persistent_session_refreshes_current_package_before_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "sessions"
            first = AgentService(FakeManager(), artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            session = first.android_session_start("USB123", "persist allowlist", allowed_packages=["com.example.app"])[
                "session"
            ]

            manager = FakeManager()
            manager.shell_outputs = ["mCurrentFocus=Window{u0 com.other.app/.MainActivity}"]
            second = AgentService(manager, artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            result = second.android_tap(session["session_id"], 5, 6)

            self.assertEqual(result["status"], "blocked")
            self.assertIn("com.other.app", result["reason"])
            self.assertFalse(manager.adb_calls)

    def test_allowlisted_control_blocks_when_current_package_is_unknown(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)
        session = service.android_session_start("USB123", "unknown package", allowed_packages=["com.example.app"])[
            "session"
        ]
        manager.shell_outputs = ["", "", ""]

        result = service.android_tap(session["session_id"], 5, 6)

        self.assertEqual(result["status"], "blocked")
        self.assertIn("unknown", result["reason"])
        self.assertFalse(manager.adb_calls)

    def test_approve_action_rechecks_allowlist_before_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "sessions"
            first = AgentService(FakeManager(), artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            session = first.android_session_start("USB123", "persist approval", allowed_packages=["com.example.app"])[
                "session"
            ]
            approval = first.android_type_text(session["session_id"], "delete account")

            manager = FakeManager()
            manager.shell_outputs = ["mCurrentFocus=Window{u0 com.other.app/.MainActivity}"]
            second = AgentService(manager, artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            result = second.approve_action(session["session_id"], approval["approval_id"])

            self.assertEqual(result["status"], "blocked")
            self.assertIn("com.other.app", result["reason"])
            self.assertFalse(manager.adb_calls)

    def test_session_id_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            service = AgentService(FakeManager(), session_dir=Path(tmp) / "sessions")

            with self.assertRaises(ValueError):
                service.android_tap("..\\outside", 1, 2)

    def test_missing_persistent_session_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            service = AgentService(FakeManager(), session_dir=Path(tmp) / "sessions")

            with self.assertRaises(ValueError):
                service.android_tap("missing-session", 1, 2)


class AgentCliTests(unittest.TestCase):
    def test_agent_parser_accepts_build_command(self) -> None:
        args = build_parser().parse_args(
            ["agent", "build-command", "MainPhone", "--quality", "high", "--extra=--no-control", "--json"]
        )

        self.assertEqual(args.command, "agent")
        self.assertEqual(args.agent_command, "build-command")
        self.assertEqual(args.profile_name, "MainPhone")
        self.assertEqual(args.quality, "high")
        self.assertEqual(args.extra, ["--no-control"])

    def test_agent_parser_accepts_all_expanded_commands(self) -> None:
        cases = [
            (["agent", "doctor", "--json"], {"agent_command": "doctor", "json": True}),
            (["agent", "scrcpy-version", "--json"], {"agent_command": "scrcpy-version", "json": True}),
            (["agent", "scrcpy-features", "--json"], {"agent_command": "scrcpy-features", "json": True}),
            (["agent", "scrcpy-options", "--json"], {"agent_command": "scrcpy-options", "json": True}),
            (["agent", "scrcpy-shortcuts", "--json"], {"agent_command": "scrcpy-shortcuts", "json": True}),
            (["agent", "scrcpy-recipes", "--json"], {"agent_command": "scrcpy-recipes", "json": True}),
            (
                ["agent", "scrcpy-recipe", "virtual-app", "--package", "org.videolan.vlc", "--json"],
                {"agent_command": "scrcpy-recipe", "name": "virtual-app", "package": "org.videolan.vlc"},
            ),
            (
                ["agent", "validate-scrcpy-args", "--json", "--", "--no-control", "--new-display"],
                {"agent_command": "validate-scrcpy-args", "args": ["--", "--no-control", "--new-display"]},
            ),
            (["agent", "list-apps", "USB123", "--json"], {"agent_command": "list-apps", "serial": "USB123"}),
            (["agent", "list-cameras", "USB123", "--json"], {"agent_command": "list-cameras", "serial": "USB123"}),
            (
                ["agent", "list-camera-sizes", "USB123", "--json"],
                {"agent_command": "list-camera-sizes", "serial": "USB123"},
            ),
            (["agent", "list-displays", "USB123", "--json"], {"agent_command": "list-displays", "serial": "USB123"}),
            (["agent", "list-encoders", "USB123", "--json"], {"agent_command": "list-encoders", "serial": "USB123"}),
            (["agent", "discover-wireless", "--json"], {"agent_command": "discover-wireless", "json": True}),
            (
                ["agent", "connect-wireless", "192.168.1.2:5555", "--json"],
                {"agent_command": "connect-wireless", "ipport": "192.168.1.2:5555"},
            ),
            (
                ["agent", "pair-wireless", "192.168.1.2:37199", "123456", "--json"],
                {"agent_command": "pair-wireless", "ipport": "192.168.1.2:37199", "pairing_code": "123456"},
            ),
            (["agent", "shutdown-adb", "--json"], {"agent_command": "shutdown-adb", "json": True}),
            (
                ["agent", "launch-profile", "MainPhone", "--quality", "high", "--extra=--no-control", "--json"],
                {
                    "agent_command": "launch-profile",
                    "profile_name": "MainPhone",
                    "quality": "high",
                    "extra": ["--no-control"],
                },
            ),
            (
                ["agent", "quick-launch", "MainPhone", "--foreground", "--json"],
                {"agent_command": "quick-launch", "profile_name": "MainPhone", "foreground": True},
            ),
            (
                ["agent", "launch-app", "USB123", "com.example.app", "--mode", "app_only", "--json"],
                {"agent_command": "launch-app", "serial": "USB123", "package": "com.example.app", "mode": "app_only"},
            ),
            (
                ["agent", "start-mirror", "USB123", "--json"],
                {"agent_command": "start-mirror", "profile_or_serial": "USB123"},
            ),
            (
                ["agent", "screenshot", "session-1", "--include-base64", "--json"],
                {"agent_command": "screenshot", "session_id": "session-1", "include_base64": True},
            ),
            (["agent", "dump-ui", "session-1", "--json"], {"agent_command": "dump-ui", "session_id": "session-1"}),
            (["agent", "tap", "session-1", "10", "20", "--json"], {"agent_command": "tap", "x": 10, "y": 20}),
            (
                ["agent", "swipe", "session-1", "1", "2", "3", "4", "--duration-ms", "100", "--json"],
                {"agent_command": "swipe", "x1": 1, "y1": 2, "x2": 3, "y2": 4, "duration_ms": 100},
            ),
            (["agent", "type-text", "session-1", "hello", "--json"], {"agent_command": "type-text", "text": "hello"}),
            (["agent", "keyevent", "session-1", "back", "--json"], {"agent_command": "keyevent", "key": "back"}),
            (
                ["agent", "start-app", "session-1", "com.example.app", "--json"],
                {"agent_command": "start-app", "package": "com.example.app"},
            ),
            (["agent", "wait", "session-1", "0.1", "--json"], {"agent_command": "wait", "seconds": 0.1}),
            (
                ["agent", "approve", "session-1", "approval-1", "--json"],
                {"agent_command": "approve", "approval_id": "approval-1"},
            ),
        ]

        for argv, expected in cases:
            with self.subTest(case=argv):
                args = build_parser().parse_args(argv)
                self.assertEqual(args.command, "agent")
                for field, value in expected.items():
                    self.assertEqual(getattr(args, field), value)

    def test_run_agent_command_dispatches_control_to_service(self) -> None:
        service = AgentService(FakeManager())
        session = service.android_session_start("USB123", "tap from cli")["session"]
        args = build_parser().parse_args(["agent", "tap", session["session_id"], "7", "8", "--json"])

        with contextlib.redirect_stdout(io.StringIO()):
            result = run_agent_command(args, service)

        self.assertEqual(result, 0)
        self.assertEqual(service.sessions[session["session_id"]].action_log[-1].action, "tap")

    def test_run_agent_command_dispatches_launch_to_service(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)
        args = build_parser().parse_args(["agent", "launch-app", "USB123", "com.example.app", "--mode", "app_only"])

        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            result = run_agent_command(args, service)

        payload = json.loads(stdout.getvalue())
        self.assertEqual(result, 0)
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(manager.adb_calls[-1][:6], ("-s", "USB123", "shell", "monkey", "-p", "com.example.app"))

    def test_run_agent_command_dispatches_scrcpy_catalog_to_service(self) -> None:
        service = AgentService(FakeManager())
        args = build_parser().parse_args(["agent", "scrcpy-recipe", "virtual-app", "--package", "org.videolan.vlc"])

        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            result = run_agent_command(args, service)

        self.assertEqual(result, 0)
        self.assertIn("org.videolan.vlc", stdout.getvalue())

    def test_run_agent_command_dispatches_doctor_to_injected_callable(self) -> None:
        args = build_parser().parse_args(["agent", "doctor"])

        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            result = run_agent_command(args, doctor_func=lambda: {"ok": True, "checks": []})

        payload = json.loads(stdout.getvalue())
        self.assertEqual(result, 0)
        self.assertTrue(payload["ok"])


class McpServerTests(unittest.TestCase):
    def test_tools_list_exposes_android_session_start(self) -> None:
        server = ScrcpyMcpServer(AgentService(FakeManager()))

        response = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

        names = {tool["name"] for tool in response["result"]["tools"]}  # type: ignore[index]
        self.assertIn("android_session_start", names)
        self.assertIn("build_scrcpy_command", names)

    def test_tool_call_returns_json_text(self) -> None:
        server = ScrcpyMcpServer(AgentService(FakeManager()))

        response = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "get_profile", "arguments": {"profile_name": "MainPhone"}},
            }
        )

        content = response["result"]["content"][0]["text"]  # type: ignore[index]
        payload = json.loads(content)
        self.assertEqual(payload["profile"]["name"], "MainPhone")

    def test_scrcpy_resources_and_tools_return_catalog_data(self) -> None:
        server = ScrcpyMcpServer(AgentService(FakeManager()))

        resource = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "resources/read",
                "params": {"uri": "scrctrl://scrcpy/shortcuts"},
            }
        )
        tool = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "validate_scrcpy_args", "arguments": {"args": ["--no-control"]}},
            }
        )

        shortcut_payload = json.loads(resource["result"]["contents"][0]["text"])  # type: ignore[index]
        tool_payload = json.loads(tool["result"]["content"][0]["text"])  # type: ignore[index]
        flattened = {shortcut for item in shortcut_payload["shortcuts"] for shortcut in item["shortcuts"]}
        self.assertIn("MOD+q", flattened)
        self.assertTrue(tool_payload["ok"])

    def test_mcp_handle_rejects_non_dict_and_ignores_notifications(self) -> None:
        server = ScrcpyMcpServer(AgentService(FakeManager()))

        invalid = server.handle(["not", "a", "dict"])
        notif = server.handle({"jsonrpc": "2.0", "method": "notifications/cancelled"})

        self.assertEqual(invalid["error"]["code"], -32600)  # type: ignore[index]
        self.assertIsNone(notif)

    def test_mcp_error_does_not_leak_traceback(self) -> None:
        server = ScrcpyMcpServer(AgentService(FakeManager()))

        response = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "resources/read",
                "params": {"uri": "scrctrl://profiles/DoesNotExist"},
            }
        )

        self.assertIn("error", response)  # type: ignore[operator]
        self.assertNotIn("data", response["error"])  # type: ignore[index]


class HardeningRegressionTests(unittest.TestCase):
    def test_type_text_escapes_shell_metachars_and_rejects_newlines(self) -> None:
        manager = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            computer = AndroidComputer(manager, "USB123", Path(tmp))
            result = computer.type_text("a; $(id)")
            self.assertEqual(result["adb_text"], r"a\;%s\$\(id\)")
            with self.assertRaises(ValueError):
                computer.type_text("line1\nline2")

    def test_keyevent_rejects_shell_injection(self) -> None:
        manager = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            computer = AndroidComputer(manager, "USB123", Path(tmp))
            with self.assertRaises(ValueError):
                computer.keyevent("KEYCODE_HOME; pm uninstall com.example.app")

    def test_wireless_serial_artifact_filenames_are_sanitized(self) -> None:
        manager = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            computer = AndroidComputer(manager, "192.168.1.31:5555", Path(tmp))
            shot = computer.screenshot()
            ui = computer.dump_ui()
            shot_path = Path(shot["path"])
            ui_path = Path(ui["path"])
            self.assertEqual(shot_path.parent, Path(tmp))
            self.assertEqual(ui_path.parent, Path(tmp))
            self.assertNotIn(":", shot_path.name)
            self.assertNotIn(":", ui_path.name)

    def test_current_foreground_package_prefers_focused_window_over_systemui(self) -> None:
        manager = FakeManager()
        manager.shell_outputs = [
            "Window #0 com.android.systemui/StatusBar\nmCurrentFocus=Window{u0 com.example.app/.MainActivity}"
        ]
        with tempfile.TemporaryDirectory() as tmp:
            computer = AndroidComputer(manager, "USB123", Path(tmp))
            self.assertEqual(computer.current_foreground_package(), "com.example.app")

    def test_wait_clamps_negative_seconds(self) -> None:
        manager = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            computer = AndroidComputer(manager, "USB123", Path(tmp))
            result = computer.wait(-2.5)
            self.assertEqual(result["seconds"], 0.0)

    def test_top_level_risky_actions_require_confirmation(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)

        with self.assertRaises(ValueError):
            service.pair_wireless("not-an-ip", "123456")
        with self.assertRaises(ValueError):
            service.pair_wireless("192.168.1.31:37119", "abc")

        pair_gate = service.pair_wireless("192.168.1.31:37119", "123456")
        shutdown_gate = service.shutdown_adb()
        risky_launch_gate = service.launch_app("USB123", "com.android.settings", mode="app_only")

        self.assertEqual(pair_gate["status"], "approval_required")
        self.assertEqual(shutdown_gate["status"], "approval_required")
        self.assertEqual(risky_launch_gate["status"], "approval_required")
        self.assertEqual(manager.adb_calls, [])

        confirmed_launch = service.launch_app("USB123", "com.android.settings", mode="app_only", confirm=True)
        self.assertEqual(confirmed_launch["status"], "completed")

    def test_risky_text_uses_word_boundaries_and_redacts_action_log(self) -> None:
        manager = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "sessions"
            service = AgentService(manager, artifact_dir=Path(tmp) / "artifacts", session_dir=session_dir)
            session = service.android_session_start(
                "USB123",
                "check text policy",
                allowed_packages=["com.example.app"],
            )["session"]

            # Substrings inside benign words should not trigger approval
            benign = service.android_type_text(session["session_id"], "display preset swallow")
            self.assertEqual(benign["result"]["status"], "completed")

            # Whole risky word should trigger approval
            risky = service.android_type_text(session["session_id"], "my secret password")
            self.assertEqual(risky["status"], "approval_required")

            # Persisted session log must redact raw text
            saved = json.loads((session_dir / f"{session['session_id']}.json").read_text(encoding="utf-8"))
            type_entries = [entry for entry in saved["action_log"] if entry["action"] == "type_text"]
            self.assertTrue(type_entries)
            for entry in type_entries:
                self.assertEqual(entry["details"]["text"], "[REDACTED]")
                self.assertNotIn("password", json.dumps(entry["details"]))

    def test_offline_agent_and_mcp_work_without_binaries(self) -> None:
        from unittest import mock

        import scrcpy_manager

        with tempfile.TemporaryDirectory() as tmp:
            missing_bin = Path(tmp) / "missing"
            with (
                mock.patch.object(scrcpy_manager, "ADB_EXE", missing_bin / "adb.exe"),
                mock.patch.object(scrcpy_manager, "SCRCPY_EXE", missing_bin / "scrcpy.exe"),
            ):
                service = AgentService(artifact_dir=Path(tmp) / "artifacts")
                caps = service.capabilities()
                shortcuts = service.list_scrcpy_shortcuts()
                server = ScrcpyMcpServer(service)
                init_resp = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
                tools_resp = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})

                self.assertEqual(caps["name"], "ScrCtrl Agent")
                self.assertTrue(shortcuts["shortcuts"])
                self.assertIn("result", init_resp)  # type: ignore[operator]
                self.assertTrue(tools_resp["result"]["tools"])  # type: ignore[index]

    def test_launch_linux_lab_builds_uhid_flex_display_command(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)

        result = service.launch_linux_lab("USB123")

        self.assertEqual(result["package"], "com.android.virtualization.terminal")
        self.assertEqual(result["serial"], "USB123")
        self.assertIn("--keyboard=uhid", result["args"])
        self.assertIn("--mouse=uhid", result["args"])
        self.assertIn("--flex-display", result["args"])
        self.assertIn("--shortcut-mod=rctrl", result["args"])
        self.assertIn("--start-app=com.android.virtualization.terminal", result["args"])
        self.assertEqual(manager.scrcpy_calls[-1][1], True)
        self.assertEqual(manager.scrcpy_calls[-1][2], True)

    def test_validate_scrcpy_args_accepts_two_token_flags_and_scrctrl_emitted_flags(self) -> None:
        accepted = validate_scrcpy_args(
            [
                "-s",
                "USB123",
                "--window-title",
                "scrcpy - Main Phone (USB)",
                "--video-buffer=20",
                "--audio-buffer=30",
                "--audio-output-buffer=10",
                "--render-fit=letterbox",
                "--orientation=90",
                "--keep-active",
                "--background-color=#234567",
                "--power-off-on-close",
                "--no-window-aspect-ratio-lock",
                "--camera-ar=16:9",
                "--print-fps",
                "--disable-screensaver",
                "--no-vd-system-decorations",
            ]
        )
        self.assertTrue(accepted["ok"], accepted["errors"])

        missing_val = validate_scrcpy_args(["-s", "--no-control"])
        self.assertFalse(missing_val["ok"])

        stray_after_bool = validate_scrcpy_args(["--no-control", "stray-token"])
        self.assertFalse(stray_after_bool["ok"])

    def test_validate_scrcpy_args_cli_strips_trailing_json_flag(self) -> None:
        service = AgentService(FakeManager())
        args = build_parser().parse_args(
            ["agent", "validate-scrcpy-args", "--", "-s", "USB123", "--no-control", "--json"]
        )

        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            rc = run_agent_command(args, service)

        payload = json.loads(stdout.getvalue())
        self.assertEqual(rc, 0)
        self.assertTrue(payload["ok"], payload["errors"])
        self.assertEqual(payload["args"], ["-s", "USB123", "--no-control"])

    def test_action_log_and_ui_nodes_are_capped(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)
        session = service.android_session_start("USB123", "cap test")["session"]
        session_id = session["session_id"]

        for idx in range(215):
            service.android_tap(session_id, idx, idx)

        self.assertEqual(len(service.sessions[session_id].action_log), 200)
        self.assertEqual(service.sessions[session_id].action_log[-1].details, {"x": 214, "y": 214})

        many_nodes_xml = (
            "<hierarchy>" + "".join(f'<node text="item-{i}" clickable="true" />' for i in range(300)) + "</hierarchy>"
        )
        nodes, truncated = AndroidComputer._summarize_ui_nodes(many_nodes_xml)
        self.assertEqual(len(nodes), 250)
        self.assertTrue(truncated)

        small_nodes, small_truncated = AndroidComputer._summarize_ui_nodes('<hierarchy><node text="one" /></hierarchy>')
        self.assertEqual(len(small_nodes), 1)
        self.assertFalse(small_truncated)

    def test_dump_ui_uses_unique_tmp_path_and_cleans_up(self) -> None:
        manager = FakeManager()
        with tempfile.TemporaryDirectory() as tmp:
            computer = AndroidComputer(manager, "USB123", Path(tmp))
            result = computer.dump_ui()

        self.assertEqual(result["truncated"], False)
        dump_call = manager.adb_calls[0]
        rm_call = manager.adb_calls[-1]
        self.assertTrue(dump_call[-1].startswith("/data/local/tmp/scrctrl-ui-"))
        self.assertEqual(rm_call, ("-s", "USB123", "shell", "rm", "-f", dump_call[-1]))

    def test_forward_port_service_cli_and_mcp(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)

        result = service.forward_port("MainPhone", 2222, 22)
        self.assertTrue(result["success"])
        self.assertEqual(result["serial"], "USB123")
        self.assertEqual(manager.adb_calls[-1], ("-s", "USB123", "forward", "tcp:2222", "tcp:22"))

        args = build_parser().parse_args(["agent", "forward-port", "USB123", "8080", "80", "--json"])
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            rc = run_agent_command(args, service)
        cli_payload = json.loads(stdout.getvalue())
        self.assertEqual(rc, 0)
        self.assertTrue(cli_payload["success"])
        self.assertEqual(manager.adb_calls[-1], ("-s", "USB123", "forward", "tcp:8080", "tcp:80"))

        server = ScrcpyMcpServer(service)
        mcp_resp = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "tools/call",
                "params": {
                    "name": "forward_port",
                    "arguments": {"profile_or_serial": "USB123", "local_port": 3000, "remote_port": 3000},
                },
            }
        )
        mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])  # type: ignore[index]
        self.assertTrue(mcp_payload["success"])

        with self.assertRaises(ValueError):
            service.forward_port("USB123", 0, 22)

    def test_agent_detached_launches_pass_quiet_true(self) -> None:
        manager = FakeManager()
        service = AgentService(manager)

        service.launch_app("USB123", "com.example.app", mode="mirror", detach=True)
        self.assertEqual(manager.scrcpy_calls[-1][2], True)

        service.start_mirror("USB123", detach=True)
        self.assertEqual(manager.scrcpy_calls[-1][2], True)


if __name__ == "__main__":
    unittest.main()
