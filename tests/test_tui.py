from __future__ import annotations

import unittest
from collections.abc import Iterable
from typing import Any

from scrcpy_manager import Device, ScrcpyManager
from scrcpy_tui import TEXTUAL_AVAILABLE

if TEXTUAL_AVAILABLE:
    from textual.containers import VerticalScroll
    from textual.widgets import Checkbox, Input, Select, Static

    from scrcpy_tui import MainScreen, ScrcpyTuiApp
    from scrcpy_tui_screens import (
        CameraSetupScreen,
        DeviceSelectScreen,
        DiscoverListScreen,
        HelpScreen,
        LaunchOptionsScreen,
        ProfileEditScreen,
        ProfileListScreen,
        QuickAppScreen,
    )


class FakeTuiManager(ScrcpyManager):
    """In-memory ScrcpyManager stub for headless Textual TUI tests."""

    def __init__(
        self,
        *,
        devices: list[Device] | None = None,
        profiles: list[dict[str, str]] | None = None,
    ) -> None:
        self._devices = list(devices or [])
        self._profiles = [dict(p) for p in (profiles or [])]
        self.saved_profiles: list[tuple[str, dict[str, str]]] = []
        self.deleted_profiles: list[str] = []
        self.launch_calls: list[dict[str, Any]] = []
        self.scrcpy_calls: list[list[str]] = []

    def list_devices(self) -> list[Device]:
        return list(self._devices)

    def list_profiles(self) -> list[dict[str, str]]:
        return [dict(p) for p in self._profiles]

    def save_profile(self, profile_name: str, **fields: str) -> None:
        record = {"name": profile_name, **fields}
        self.saved_profiles.append((profile_name, dict(fields)))
        for idx, existing in enumerate(self._profiles):
            if existing["name"] == profile_name:
                self._profiles[idx] = record
                return
        self._profiles.append(record)

    def delete_profile(self, profile_name: str) -> bool:
        self.deleted_profiles.append(profile_name)
        before = len(self._profiles)
        self._profiles = [p for p in self._profiles if p["name"] != profile_name]
        return len(self._profiles) < before

    def auto_connect_profiles(self) -> list[str]:
        return []

    def get_pref_bool(self, key: str, default: bool = False) -> bool:
        if key == "auto_check_updates":
            return False
        return default

    def get_quality_settings(self, preset: str) -> dict[str, str]:
        return {
            "name": preset,
            "video_bitrate": "12M",
            "max_fps": "60",
            "audio_buffer": "10",
            "audio_delay": "30",
            "video_buffer": "20",
            "resolution": "1920x1080",
            "video_codec": "h265",
            "audio_codec": "opus",
            "audio_source": "output",
        }

    def launch_profile(
        self,
        profile_name: str,
        *,
        connection: str | None = None,
        connection_type: str | None = None,
        extra: Iterable[str] = (),
        mode_override: str | None = None,
        quality_override: str | None = None,
        detach: bool = False,
    ) -> int:
        self.launch_calls.append(
            {
                "profile_name": profile_name,
                "connection": connection,
                "connection_type": connection_type,
                "extra": list(extra),
                "mode_override": mode_override,
                "quality_override": quality_override,
                "detach": detach,
            }
        )
        return 0

    def scrcpy(
        self,
        args: Iterable[str],
        *,
        detach: bool = False,
        quiet: bool = False,
    ) -> int:
        del detach, quiet
        self.scrcpy_calls.append(list(args))
        return 0


@unittest.skipUnless(TEXTUAL_AVAILABLE, "textual not installed")
class TuiHeadlessTests(unittest.IsolatedAsyncioTestCase):
    async def test_main_screen_mount_and_help_screen_open_close(self) -> None:
        manager = FakeTuiManager(
            devices=[Device(serial="SER123", state="device", model="MagicPad 3", kind="USB")],
            profiles=[
                {
                    "name": "MagicPad3",
                    "nickname": "MagicPad 3",
                    "ip": "192.168.1.50",
                    "serial": "SER123",
                    "quality": "high",
                    "mode": "mirror",
                }
            ],
        )
        app = ScrcpyTuiApp(manager)

        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, MainScreen)

            # Open HelpScreen via hotkey
            await pilot.press("h")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)

            help_scroll = app.screen.query_one("#help-scroll", VerticalScroll)
            self.assertIsNotNone(help_scroll)
            body = app.screen.query_one(".dialog-body", Static)
            rendered = str(body.render())
            self.assertIn("Linux Lab", rendered)
            self.assertIn("rctrl", rendered)
            self.assertIn("UHID", rendered)

            # Close HelpScreen via Close button
            await pilot.click("#close")
            await pilot.pause()
            self.assertIsInstance(app.screen, MainScreen)

    async def test_profile_edit_roundtrip_window_aspect_ratio_lock_no(self) -> None:
        manager = FakeTuiManager()
        app = ScrcpyTuiApp(manager)
        captured: list[dict[str, str] | None] = []

        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            profile = {
                "name": "TabletOne",
                "nickname": "Tablet One",
                "ip": "192.168.1.40",
                "serial": "",
                "quality": "high",
                "mode": "mirror",
                "window_aspect_ratio_lock": "no",
            }
            app.push_screen(ProfileEditScreen(profile, is_edit=True), captured.append)
            await pilot.pause()

            self.assertIsInstance(app.screen, ProfileEditScreen)
            lock_cb = app.screen.query_one("#window_aspect_ratio_lock", Checkbox)
            self.assertFalse(lock_cb.value)

            await pilot.click("#save")
            await pilot.pause()

        self.assertEqual(len(captured), 1)
        result = captured[0]
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["name"], "TabletOne")
        self.assertEqual(result["window_aspect_ratio_lock"], "no")
        for val in result.values():
            self.assertNotIn("Select.BLANK", val)

    async def test_profile_edit_existing_profile_with_underscore_and_hyphen_id(self) -> None:
        manager = FakeTuiManager()
        app = ScrcpyTuiApp(manager)
        captured: list[dict[str, str] | None] = []

        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            profile = {
                "name": "magicpad_3-lab",
                "nickname": "MagicPad 3 Lab",
                "ip": "192.168.1.50",
                "serial": "",
                "quality": "high",
                "mode": "mirror",
            }
            app.push_screen(ProfileEditScreen(profile), captured.append)
            await pilot.pause()

            self.assertIsInstance(app.screen, ProfileEditScreen)
            id_input = app.screen.query_one("#profile_id", Input)
            self.assertTrue(id_input.disabled)
            self.assertEqual(id_input.value, "magicpad_3-lab")

            await pilot.click("#save")
            await pilot.pause()

        self.assertEqual(len(captured), 1)
        self.assertIsNotNone(captured[0])
        assert captured[0] is not None
        self.assertEqual(captured[0]["name"], "magicpad_3-lab")

    async def test_profile_edit_prefill_with_is_edit_false_keeps_id_editable(self) -> None:
        manager = FakeTuiManager()
        app = ScrcpyTuiApp(manager)
        captured: list[dict[str, str] | None] = []

        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            prefill = {
                "name": "MagicPad3",
                "nickname": "MagicPad 3",
                "ip": "192.168.1.50",
                "serial": "",
                "quality": "balanced",
                "mode": "mirror",
            }
            app.push_screen(ProfileEditScreen(prefill, is_edit=False), captured.append)
            await pilot.pause()

            self.assertIsInstance(app.screen, ProfileEditScreen)
            id_input = app.screen.query_one("#profile_id", Input)
            self.assertFalse(id_input.disabled)
            id_input.value = "MagicPadWork"

            await pilot.click("#save")
            await pilot.pause()

        self.assertEqual(len(captured), 1)
        self.assertIsNotNone(captured[0])
        assert captured[0] is not None
        self.assertEqual(captured[0]["name"], "MagicPadWork")

    async def test_camera_setup_emits_camera_facing_without_camera_id(self) -> None:
        manager = FakeTuiManager()
        app = ScrcpyTuiApp(manager)
        captured: list[list[str] | None] = []

        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            app.push_screen(CameraSetupScreen(), captured.append)
            await pilot.pause()

            self.assertIsInstance(app.screen, CameraSetupScreen)
            app.screen.query_one("#camera_facing", Select).value = "front"
            await pilot.click("#launch")
            await pilot.pause()

        self.assertEqual(len(captured), 1)
        result = captured[0]
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result[0], "camera_balanced")
        self.assertIn("--video-source=camera", result)
        self.assertIn("--camera-facing=front", result)
        self.assertFalse(any(arg.startswith("--camera-id=") for arg in result))

    async def test_launch_options_returns_quality_override_and_extra_without_duplicating_preset(self) -> None:
        profile = {
            "name": "MagicPad3",
            "nickname": "MagicPad 3",
            "ip": "192.168.1.50",
            "serial": "",
            "quality": "balanced",
            "mode": "mirror",
        }
        manager = FakeTuiManager(profiles=[profile])
        app = ScrcpyTuiApp(manager)
        captured: list[tuple[str | None, list[str]] | None] = []

        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            app.push_screen(LaunchOptionsScreen(manager, profile), captured.append)
            await pilot.pause()

            self.assertIsInstance(app.screen, LaunchOptionsScreen)
            app.screen.query_one("#override_quality", Select).value = "ultra"
            app.screen.query_one("#override_video_codec", Select).value = "h265"
            app.screen.query_one("#fullscreen", Checkbox).value = True
            await pilot.click("#launch")
            await pilot.pause()

        self.assertEqual(len(captured), 1)
        result = captured[0]
        self.assertIsNotNone(result)
        assert result is not None
        quality_override, extra = result
        self.assertEqual(quality_override, "ultra")
        self.assertEqual(extra, ["--video-codec=h265", "--fullscreen"])
        self.assertFalse(any(arg.startswith("--video-bit-rate=") for arg in extra))
        self.assertFalse(any(arg.startswith("--max-fps=") for arg in extra))

    async def test_quick_app_and_selection_screens_handle_values_cleanly(self) -> None:
        devices = [
            Device(serial="USB001", state="device", model="Pixel 9", kind="USB"),
            Device(serial="192.168.1.50:5555", state="device", model="MagicPad 3", kind="WIRELESS"),
        ]
        profiles = [
            {
                "name": "MagicPad3",
                "nickname": "MagicPad 3",
                "ip": "192.168.1.50",
                "serial": "",
                "quality": "high",
                "mode": "mirror",
            }
        ]
        manager = FakeTuiManager(devices=devices, profiles=profiles)
        app = ScrcpyTuiApp(manager)

        quickapp_results: list[list[str] | None] = []
        device_results: list[Device | None] = []
        discover_results: list[tuple[ScrcpyManager, str, str, str] | None] = []

        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()

            # QuickAppScreen with virtual display mode
            app.push_screen(QuickAppScreen(), quickapp_results.append)
            await pilot.pause()
            app.screen.query_one("#mode", Select).value = "2"
            app.screen.query_one("#package", Input).value = "com.android.settings"
            app.screen.query_one("#flex_display", Checkbox).value = True
            await pilot.click("#launch")
            await pilot.pause()

            # DeviceSelectScreen selects first row cleanly
            app.push_screen(DeviceSelectScreen(devices, "Pick Device"), device_results.append)
            await pilot.pause()
            await pilot.click("#select")
            await pilot.pause()

            # DiscoverListScreen selects first row cleanly
            items = [("MagicPad3", "192.168.1.50:5555", "adb", "_adb-tls-connect._tcp")]
            app.push_screen(DiscoverListScreen(manager, items), discover_results.append)
            await pilot.pause()
            await pilot.click("#connect")
            await pilot.pause()

            # ProfileListScreen mounts and closes cleanly
            app.push_screen(ProfileListScreen(manager))
            await pilot.pause()
            self.assertIsInstance(app.screen, ProfileListScreen)
            await pilot.click("#close")
            await pilot.pause()

        self.assertEqual(quickapp_results, [["--start-app=com.android.settings", "--new-display", "--flex-display"]])
        self.assertEqual(device_results, [devices[0]])
        self.assertEqual(discover_results, [(manager, "192.168.1.50:5555", "MagicPad3", "_adb-tls-connect._tcp")])


if __name__ == "__main__":
    unittest.main()
