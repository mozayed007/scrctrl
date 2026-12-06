from __future__ import annotations

import unittest
from collections.abc import Iterable

from scrcpy_cli import build_parser
from scrcpy_manager import ScrcpyManager


def quality(name: str) -> dict[str, str]:
    presets = {
        "balanced": {
            "name": "balanced",
            "video_bitrate": "8M",
            "max_fps": "60",
            "audio_buffer": "10",
            "audio_delay": "40",
            "video_buffer": "30",
            "resolution": "",
            "video_codec": "h264",
            "audio_codec": "opus",
            "audio_source": "output",
        },
        "high": {
            "name": "high",
            "video_bitrate": "12M",
            "max_fps": "60",
            "audio_buffer": "10",
            "audio_delay": "30",
            "video_buffer": "20",
            "resolution": "1920x1080",
            "video_codec": "h265",
            "audio_codec": "opus",
            "audio_source": "output",
        },
    }
    return presets[name]


class DummyManager(ScrcpyManager):
    def __init__(self) -> None:
        pass

    def get_quality_settings(self, preset: str) -> dict[str, str]:
        return quality(preset)


class RecordingManager(DummyManager):
    def __init__(self) -> None:
        self.launch_call: dict[str, object] = {}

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
        quiet: bool = False,
    ) -> int:
        self.launch_call = {
            "profile_name": profile_name,
            "connection": connection,
            "connection_type": connection_type,
            "extra": list(extra),
            "mode_override": mode_override,
            "quality_override": quality_override,
            "detach": detach,
            "quiet": quiet,
        }
        return 0


class CliManagerTests(unittest.TestCase):
    def test_quick_parser_accepts_launch_overrides(self) -> None:
        args = build_parser().parse_args(
            [
                "quick",
                "MainPhone",
                "--quality",
                "high",
                "--record-format",
                "raw",
                "--render-fit",
                "stretch",
            ]
        )

        self.assertEqual(args.command, "quick")
        self.assertEqual(args.profile, "MainPhone")
        self.assertEqual(args.quality, "high")
        self.assertEqual(args.record_format, "raw")
        self.assertEqual(args.render_fit, "stretch")

    def test_quick_launch_forwards_extra_and_quality_override(self) -> None:
        manager = RecordingManager()

        result = manager.quick_launch(
            "MainPhone",
            extra=["--no-control"],
            quality_override="high",
            detach=True,
        )

        self.assertEqual(result, 0)
        self.assertEqual(manager.launch_call["profile_name"], "MainPhone")
        self.assertEqual(manager.launch_call["extra"], ["--no-control"])
        self.assertEqual(manager.launch_call["quality_override"], "high")
        self.assertEqual(manager.launch_call["detach"], True)

    def test_quality_override_uses_override_preset_but_keeps_profile_codec_precedence(self) -> None:
        manager = DummyManager()
        profile = {
            "name": "MainPhone",
            "nickname": "Main Phone",
            "quality": "balanced",
            "mode": "mirror",
            "video_codec": "h264",
        }

        args = manager.build_scrcpy_args(
            profile=profile,
            connection="USB123",
            connection_type="USB",
            quality_override="high",
        )

        self.assertIn("--video-bit-rate=12M", args)
        self.assertIn("--max-size=1920", args)
        self.assertIn("--video-codec=h264", args)
        self.assertNotIn("--video-bit-rate=8M", args)
        self.assertNotIn("--video-codec=h265", args)

    def test_validation_helpers_handle_malformed_display_and_underscore_packages(self) -> None:
        from scrcpy_manager import is_valid_new_display, is_valid_package_name

        self.assertFalse(is_valid_new_display("1920x1080x2"))
        self.assertFalse(is_valid_new_display("0x0/0"))
        self.assertTrue(is_valid_new_display("1920x1080/160"))
        self.assertTrue(is_valid_package_name("com.sec.android.app.my_files"))
        self.assertFalse(is_valid_package_name("invalid"))

    def test_discover_device_port_matches_legacy_ip_with_port(self) -> None:
        from scrcpy_manager import DiscoveredDevice

        class MdnsManager(DummyManager):
            def mdns_discover(self) -> list[DiscoveredDevice]:
                return [
                    DiscoveredDevice(
                        name="Pixel",
                        ipport="192.168.1.31:41234",
                        source="mDNS",
                        service_type="_adb-tls-connect._tcp",
                    )
                ]

        manager = MdnsManager()
        self.assertEqual(manager.discover_device_port("192.168.1.31:5555"), "192.168.1.31:41234")

    def test_is_wireless_serial_detects_tcp_and_mdns_tls_serials(self) -> None:
        from scrcpy_manager import is_wireless_serial

        self.assertTrue(is_wireless_serial("192.168.1.6:46555"))
        self.assertTrue(is_wireless_serial("adb-ALSFBB5C22000074-EgfqGh._adb-tls-connect._tcp"))
        self.assertTrue(is_wireless_serial("adb-12345._adb._tcp"))
        self.assertFalse(is_wireless_serial("ALSFBB5C22000074"))

    def test_serial_matches_profile_matches_usb_and_mdns_tls_serials(self) -> None:
        from scrcpy_manager import serial_matches_profile

        self.assertTrue(serial_matches_profile("ALSFBB5C22000074", "ALSFBB5C22000074"))
        self.assertTrue(serial_matches_profile("adb-ALSFBB5C22000074-EgfqGh._adb-tls-connect._tcp", "ALSFBB5C22000074"))
        self.assertFalse(serial_matches_profile("adb-OTHER123-EgfqGh._adb-tls-connect._tcp", "ALSFBB5C22000074"))

    def test_scrcpy_detached_quiet_redirects_stdio_to_devnull(self) -> None:
        import subprocess
        from unittest import mock

        import scrcpy_manager

        manager = DummyManager()
        manager.env = {}
        with (
            mock.patch.object(scrcpy_manager.SCRCPY_EXE.__class__, "exists", return_value=True),
            mock.patch.object(subprocess, "Popen") as popen_mock,
        ):
            manager.scrcpy(["-s", "USB123"], detach=True, quiet=True)
            _, kwargs = popen_mock.call_args
            self.assertEqual(kwargs.get("stdout"), subprocess.DEVNULL)
            self.assertEqual(kwargs.get("stderr"), subprocess.DEVNULL)

    def test_start_app_and_adb_forward_validate_inputs(self) -> None:
        import subprocess

        class AdbRecordingManager(DummyManager):
            def __init__(self) -> None:
                self.calls: list[tuple[str, ...]] = []

            def adb(
                self, *args: str, check: bool = False, timeout: int | None = None
            ) -> subprocess.CompletedProcess[str]:
                del check, timeout
                self.calls.append(args)
                return subprocess.CompletedProcess(list(args), 0, stdout="ok", stderr="")

        manager = AdbRecordingManager()
        with self.assertRaises(ValueError):
            manager.start_app("USB123", "not_a_package")
        res = manager.start_app("USB123", "com.example.app")
        self.assertEqual(res.returncode, 0)
        self.assertEqual(
            manager.calls[-1],
            ("-s", "USB123", "shell", "monkey", "-p", "com.example.app", "-c", "android.intent.category.LAUNCHER", "1"),
        )

        with self.assertRaises(ValueError):
            manager.adb_forward("USB123", 0, 22)
        with self.assertRaises(ValueError):
            manager.adb_forward("USB123", 2222, 70000)
        ok, msg = manager.adb_forward("USB123", 2222, 22)
        self.assertTrue(ok)
        self.assertEqual(msg, "ok")
        self.assertEqual(manager.calls[-1], ("-s", "USB123", "forward", "tcp:2222", "tcp:22"))


if __name__ == "__main__":
    unittest.main()
