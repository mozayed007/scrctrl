#!/usr/bin/env python3
"""Python-based terminal interface for the scrcpy workspace.

This replaces the brittle batch-control flow with a stdlib-only CLI that
reuses the existing config files and bundled binaries in this folder.
"""

from __future__ import annotations

import configparser
import logging
import os
import shlex
import shutil
import subprocess
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# Configure logging
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Enable debug logging via environment variable
if os.environ.get("SCRCPY_DEBUG"):
    logger.setLevel(logging.DEBUG)


ROOT = Path(__file__).resolve().parent
BIN_DIR = ROOT / "bin"
CONFIG_DIR = ROOT / "config"
ADB_EXE = BIN_DIR / "adb.exe"
SCRCPY_EXE = BIN_DIR / "scrcpy.exe"
DEVICES_INI = CONFIG_DIR / "devices.ini"
QUALITY_INI = CONFIG_DIR / "quality.ini"
LASTUSED_INI = CONFIG_DIR / "lastused.ini"
USERPREFS_INI = CONFIG_DIR / "userprefs.ini"

# Constants
DEFAULT_ADB_PORT = 5555
LINUX_LAB_PACKAGE = "com.android.virtualization.terminal"
DEFAULT_QUALITY = "balanced"
DEFAULT_MODE = "mirror"
NETWORK_INTERFACES = ["wlan0", "wlan1", "eth0", "eth1"]
QUALITY_PRESETS = ["low", "balanced", "high", "ultra", "camera_low", "camera_balanced", "camera_high"]
MODES = ["mirror", "otg", "camera"]
VIDEO_CODECS = ["h264", "h265", "av1"]
AUDIO_CODECS = ["opus", "aac", "flac", "raw"]
AUDIO_SOURCES = [
    "output",
    "playback",
    "mic",
    "mic-unprocessed",
    "mic-camcorder",
    "mic-voice-recognition",
    "mic-voice-communication",
    "voice-call",
    "voice-call-uplink",
    "voice-call-downlink",
    "voice-performance",
]
RENDER_FITS = ["auto", "stretch", "crop", "letterbox"]
ORIENTATIONS = ["0", "90", "180", "270", "flip0", "flip90", "flip180", "flip270"]
RECORD_FORMATS = ["mp4", "mkv", "m4a", "mka", "opus", "aac", "flac", "wav", "raw"]
KEYBOARD_MODES = ["disabled", "sdk", "uhid", "aoa"]
MOUSE_MODES = ["disabled", "sdk", "uhid", "aoa"]
GAMEPAD_MODES = ["disabled", "uhid", "aoa"]
CAMERA_FACINGS = ["front", "back", "external"]
ADB_TIMEOUT = 30  # Seconds to wait for ADB commands
MDNS_TIMEOUT = 10  # Seconds to wait for mDNS discovery


def clear_screen() -> None:
    """Clear the terminal screen using platform-appropriate command."""
    command = "cls" if os.name == "nt" else "clear"
    try:
        subprocess.run(command, shell=True, check=False)
    except Exception:
        # Fallback: print newlines if clear command fails
        print("\n" * 100)


def prompt(message: str, default: str | None = None) -> str:
    """Prompt user for input with optional default.

    Args:
        message: Prompt message to display
        default: Default value if user presses Enter

    Returns:
        User input or default value

    Raises:
        EOFError: If user presses Ctrl+D (EOF)
    """
    suffix = f" [{default}]" if default not in (None, "") else ""
    try:
        value = input(f"{message}{suffix}: ").strip()
    except EOFError:
        print("\n")  # Add newline after Ctrl+D
        raise
    if not value and default is not None:
        return default
    return value


def prompt_yes_no(message: str, default: bool = True) -> bool:
    """Prompt user for yes/no confirmation.

    Args:
        message: Prompt message to display
        default: Default value if user presses Enter

    Returns:
        True for yes, False for no

    Raises:
        EOFError: If user presses Ctrl+D (EOF)
    """
    hint = "Y/n" if default else "y/N"
    try:
        value = input(f"{message} [{hint}]: ").strip().lower()
    except EOFError:
        print("\n")  # Add newline after Ctrl+D
        raise
    if not value:
        return default
    return value in {"y", "yes"}


def press_enter() -> None:
    """Wait for user to press Enter.

    Raises:
        EOFError: If user presses Ctrl+D (EOF)
    """
    try:
        input("\nPress Enter to continue...")
    except EOFError:
        print("\n")
        raise


def sanitize_profile_name(name: str) -> str:
    """Sanitize profile name by keeping only alphanumeric characters.

    Args:
        name: Profile name to sanitize

    Returns:
        Sanitized profile name (max 50 chars, alphanumeric only)
    """
    allowed = []
    for char in name.strip():
        if char.isalnum():
            allowed.append(char)
    result = "".join(allowed) or "Device"
    return result[:50]  # Limit to 50 characters


def normalize_quality_name(name: str) -> str:
    """Normalize quality preset name.

    Args:
        name: Quality preset name to normalize

    Returns:
        Normalized quality preset name in lowercase, or DEFAULT_QUALITY if invalid
    """
    normalized = (name or DEFAULT_QUALITY).strip().lower()
    return normalized if normalized in QUALITY_PRESETS else DEFAULT_QUALITY


def resolution_to_max_size(value: str) -> str:
    text = (value or "").strip().lower()
    if not text:
        return ""
    if "x" in text:
        parts = text.split("x")
        numbers = [part for part in parts if part.isdigit()]
        if numbers:
            return max(numbers, key=int)
    return text


def quote_command(parts: Sequence[str]) -> str:
    """Format command parts as a quoted string for display purposes only.

    Args:
        parts: Command parts to format

    Returns:
        Quoted string representation of the command

    Note:
        This function is for display only and should not be used for command execution.
    """
    return " ".join(shlex.quote(part) for part in parts)


def quality_settings_to_scrcpy_args(
    settings: dict[str, str],
    *,
    include_codec_source: bool = False,
) -> list[str]:
    """Convert quality preset settings into scrcpy command-line flags."""
    args: list[str] = []
    if settings.get("video_bitrate"):
        args.append(f"--video-bit-rate={settings['video_bitrate']}")
    if settings.get("max_fps"):
        args.append(f"--max-fps={settings['max_fps']}")
    if settings.get("audio_buffer"):
        args.append(f"--audio-output-buffer={settings['audio_buffer']}")
    if settings.get("audio_delay"):
        args.append(f"--audio-buffer={settings['audio_delay']}")
    if settings.get("video_buffer"):
        args.append(f"--video-buffer={settings['video_buffer']}")
    if settings.get("resolution"):
        args.append(f"--max-size={resolution_to_max_size(settings['resolution'])}")
    if include_codec_source:
        if settings.get("video_codec"):
            args.append(f"--video-codec={settings['video_codec']}")
        if settings.get("audio_codec"):
            args.append(f"--audio-codec={settings['audio_codec']}")
        if settings.get("audio_source"):
            args.append(f"--audio-source={settings['audio_source']}")
    return args


def is_valid_ipv4(ip: str) -> bool:
    """Validate IPv4 address format.

    Args:
        ip: IP address string to validate

    Returns:
        True if valid IPv4 address, False otherwise
    """
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        return all(0 <= int(part) <= 255 for part in parts)
    except ValueError:
        return False


def is_valid_port(port: str) -> bool:
    """Validate port number.

    Args:
        port: Port number string to validate

    Returns:
        True if valid port (1-65535), False otherwise
    """
    try:
        return 1 <= int(port) <= 65535
    except ValueError:
        return False


def is_valid_camera_id(camera_id: str) -> bool:
    """Validate camera ID.

    Args:
        camera_id: Camera ID string to validate

    Returns:
        True if valid camera ID (non-negative integer), False otherwise
    """
    try:
        return int(camera_id) >= 0
    except ValueError:
        return False


def is_valid_package_name(package_name: str) -> bool:
    """Validate Android package name format.

    Args:
        package_name: Package name to validate

    Returns:
        True if valid package name format, False otherwise
    """
    if not package_name:
        return False
    parts = package_name.split(".")
    if len(parts) < 2:
        return False
    return all(part and part[0].isalpha() and all(ch.isalnum() or ch == "_" for ch in part) for part in parts)


def is_valid_choice(value: str, choices: Iterable[str]) -> bool:
    """Validate a value against a list of allowed choices.

    Args:
        value: Value to validate
        choices: Allowed choices

    Returns:
        True if valid, False otherwise
    """
    return value.strip().lower() in {c.lower() for c in choices}


def is_valid_video_codec(value: str) -> bool:
    """Validate a video codec name."""
    return is_valid_choice(value, VIDEO_CODECS)


def is_valid_audio_codec(value: str) -> bool:
    """Validate an audio codec name."""
    return is_valid_choice(value, AUDIO_CODECS)


def is_valid_audio_source(value: str) -> bool:
    """Validate an audio source name."""
    return is_valid_choice(value, AUDIO_SOURCES)


def is_valid_render_fit(value: str) -> bool:
    """Validate a render fit mode."""
    return is_valid_choice(value, RENDER_FITS)


def is_valid_orientation(value: str) -> bool:
    """Validate an orientation value."""
    return is_valid_choice(value, ORIENTATIONS)


def is_valid_record_format(value: str) -> bool:
    """Validate a recording format."""
    return is_valid_choice(value, RECORD_FORMATS)


def is_valid_new_display(value: str) -> bool:
    """Validate new display specification.

    Args:
        value: New display spec like '1920x1080/160'

    Returns:
        True if valid or empty, False otherwise
    """
    if not value:
        return True
    parts = value.split("/")
    if len(parts) == 2:
        res, dpi = parts
        if not dpi.isdigit() or int(dpi) <= 0:
            return False
    elif len(parts) == 1:
        res = parts[0]
    else:
        return False
    dims = res.split("x")
    if len(dims) != 2:
        return False
    w, h = dims
    return w.isdigit() and h.isdigit() and int(w) > 0 and int(h) > 0


def is_wireless_serial(serial: str) -> bool:
    """Return True if an ADB serial identifies a wireless TCP/mDNS endpoint."""
    return ":" in serial or "._adb-tls-" in serial or "._adb._tcp" in serial


def serial_matches_profile(connected_serial: str, profile_serial: str) -> bool:
    """Return True if a connected ADB serial matches a saved profile's USB serial.

    Matches both direct USB serials (e.g. `ALSFBB5C22000074`) and Android 11+
    mDNS auto-connected serials (`adb-ALSFBB5C22000074-<hash>._adb-tls-connect._tcp`).
    """
    if not connected_serial or not profile_serial:
        return False
    return connected_serial == profile_serial or connected_serial.startswith(f"adb-{profile_serial}-")


def is_profile_bool_yes(value: str) -> bool:
    """Check if a profile boolean string represents 'yes'.

    Args:
        value: Profile field value like '__YES__', 'yes', 'y', 'true'

    Returns:
        True if the value represents yes, False otherwise
    """
    return value.strip().lower() in {"__yes__", "yes", "y", "true", "1", "on"}


@dataclass(frozen=True)
class ProfileField:
    """Schema for a single profile field."""

    name: str
    label: str
    type: Literal["str", "bool", "choice"]
    section: str = ""
    default: str = ""
    choices: tuple[str, ...] = ()
    scrcpy_flag: str | None = None
    preset_key: str | None = None
    bool_style: Literal["positive", "negative"] = "positive"
    mode_excludes: tuple[str, ...] = ()


PROFILE_FIELDS: list[ProfileField] = [
    ProfileField("nickname", "Display name", "str"),
    ProfileField("ip", "IP address", "str"),
    ProfileField("serial", "USB serial", "str"),
    ProfileField("quality", "Quality", "choice", default="balanced", choices=tuple(QUALITY_PRESETS)),
    ProfileField("mode", "Mode", "choice", default="mirror", choices=tuple(MODES)),
    ProfileField(
        "keep_active", "Keep device active", "bool", section="Behavior & Control", scrcpy_flag="--keep-active"
    ),
    ProfileField(
        "background_color", "Background color", "str", section="Display & Window", scrcpy_flag="--background-color"
    ),
    ProfileField(
        "video_codec",
        "Video codec",
        "choice",
        section="Streaming & Codecs",
        choices=tuple(VIDEO_CODECS),
        scrcpy_flag="--video-codec",
        preset_key="video_codec",
    ),
    ProfileField(
        "audio_codec",
        "Audio codec",
        "choice",
        section="Streaming & Codecs",
        choices=tuple(AUDIO_CODECS),
        scrcpy_flag="--audio-codec",
        preset_key="audio_codec",
    ),
    ProfileField(
        "audio_source",
        "Audio source",
        "choice",
        section="Streaming & Codecs",
        choices=tuple(AUDIO_SOURCES),
        scrcpy_flag="--audio-source",
        preset_key="audio_source",
    ),
    ProfileField(
        "render_fit",
        "Render fit",
        "choice",
        section="Display & Window",
        choices=tuple(RENDER_FITS),
        scrcpy_flag="--render-fit",
    ),
    ProfileField("display_id", "Display ID", "str", section="Display & Window", scrcpy_flag="--display-id"),
    ProfileField("crop", "Crop", "str", section="Display & Window", scrcpy_flag="--crop"),
    ProfileField("fullscreen", "Fullscreen", "bool", section="Display & Window", scrcpy_flag="--fullscreen"),
    ProfileField("always_on_top", "Always on top", "bool", section="Display & Window", scrcpy_flag="--always-on-top"),
    ProfileField(
        "window_aspect_ratio_lock",
        "Lock window aspect ratio",
        "bool",
        section="Display & Window",
        default="yes",
        bool_style="negative",
        scrcpy_flag="--no-window-aspect-ratio-lock",
    ),
    ProfileField(
        "orientation",
        "Orientation",
        "choice",
        section="Display & Window",
        choices=tuple(ORIENTATIONS),
        scrcpy_flag="--orientation",
    ),
    ProfileField(
        "keyboard",
        "Keyboard mode",
        "choice",
        section="Input",
        choices=tuple(KEYBOARD_MODES),
        scrcpy_flag="--keyboard",
    ),
    ProfileField("mouse", "Mouse mode", "choice", section="Input", choices=tuple(MOUSE_MODES), scrcpy_flag="--mouse"),
    ProfileField(
        "gamepad",
        "Gamepad mode",
        "choice",
        section="Input",
        choices=tuple(GAMEPAD_MODES),
        scrcpy_flag="--gamepad",
    ),
    ProfileField("shortcut_mod", "Shortcut modifier", "str", section="Input", scrcpy_flag="--shortcut-mod"),
    ProfileField("no_control", "Disable control", "bool", section="Behavior & Control", scrcpy_flag="--no-control"),
    ProfileField(
        "power_off_on_close",
        "Power off on close",
        "bool",
        section="Behavior & Control",
        scrcpy_flag="--power-off-on-close",
    ),
    ProfileField(
        "turn_screen_off", "Turn screen off", "bool", section="Behavior & Control", scrcpy_flag="--turn-screen-off"
    ),
    ProfileField("show_touches", "Show touches", "bool", section="Behavior & Control", scrcpy_flag="--show-touches"),
    ProfileField("no_audio", "Disable audio", "bool", section="Streaming & Codecs", scrcpy_flag="--no-audio"),
    ProfileField("no_window", "Disable window", "bool", section="Display & Window", scrcpy_flag="--no-window"),
    ProfileField(
        "flex_display",
        "Flex display",
        "bool",
        section="Display & Window",
        scrcpy_flag="--flex-display",
        mode_excludes=("otg",),
    ),
    ProfileField(
        "new_display",
        "New display",
        "str",
        section="Display & Window",
        scrcpy_flag="--new-display",
        mode_excludes=("otg",),
    ),
    ProfileField("record", "Record file", "str", section="Recording", scrcpy_flag="--record"),
    ProfileField(
        "record_format",
        "Record format",
        "choice",
        section="Recording",
        choices=tuple(RECORD_FORMATS),
        scrcpy_flag="--record-format",
    ),
    ProfileField("camera_id", "Camera ID", "str", section="Camera", scrcpy_flag="--camera-id"),
    ProfileField(
        "camera_facing",
        "Camera facing",
        "choice",
        section="Camera",
        choices=tuple(CAMERA_FACINGS),
        scrcpy_flag="--camera-facing",
    ),
    ProfileField("camera_size", "Camera size", "str", section="Camera", scrcpy_flag="--camera-size"),
    ProfileField("camera_fps", "Camera FPS", "str", section="Camera", scrcpy_flag="--camera-fps"),
    ProfileField("camera_torch", "Camera torch", "bool", section="Camera", scrcpy_flag="--camera-torch"),
    ProfileField("camera_zoom", "Camera zoom", "str", section="Camera", scrcpy_flag="--camera-zoom"),
]


@dataclass
class Device:
    serial: str
    state: str
    kind: str
    model: str = ""
    android: str = ""
    nickname: str = ""

    @property
    def display_name(self) -> str:
        return self.nickname or self.model or self.serial


@dataclass
class DiscoveredDevice:
    name: str
    ipport: str
    source: str = "mDNS"
    service_type: str = "_adb._tcp"  # _adb._tcp, _adb-tls-pairing._tcp, _adb-tls-connect._tcp


class ScrcpyManager:
    """Main manager class for scrcpy device operations.

    This class provides a Python-based interface for managing Android devices
    with scrcpy, replacing the original batch-file implementation. It handles
    device discovery, profile management, wireless setup, and scrcpy launching.
    """

    def __init__(self, *, require_binaries: bool = True) -> None:
        """Initialize the ScrcpyManager.

        Args:
            require_binaries: If True, verify adb.exe and scrcpy.exe exist on init.

        Raises:
            SystemExit: If require_binaries is True and required binaries are missing
        """
        if require_binaries:
            self.ensure_paths()
        else:
            CONFIG_DIR.mkdir(exist_ok=True)
        self.env = os.environ.copy()
        self.env["PATH"] = str(BIN_DIR) + os.pathsep + self.env.get("PATH", "")

    def ensure_paths(self) -> None:
        """Ensure required binaries and config directory exist.

        Raises:
            SystemExit: If adb.exe or scrcpy.exe are missing from BIN_DIR
        """
        missing = [path.name for path in (ADB_EXE, SCRCPY_EXE) if not path.exists()]
        if missing:
            joined = ", ".join(missing)
            raise SystemExit(f"Missing required binaries in {BIN_DIR}: {joined}")
        CONFIG_DIR.mkdir(exist_ok=True)

    def load_ini(self, path: Path) -> configparser.ConfigParser:
        """Load an INI configuration file.

        Args:
            path: Path to the INI file

        Returns:
            ConfigParser instance with loaded configuration
        """
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str  # type: ignore[method-assign,assignment]
        parser.read(path, encoding="utf-8")
        return parser

    def save_ini(self, parser: configparser.ConfigParser, path: Path) -> None:
        """Save configuration to an INI file.

        Args:
            parser: ConfigParser instance to save
            path: Path to save the INI file

        Raises:
            OSError: If file cannot be written (permissions, disk full, etc.)
        """
        try:
            # Create backup if file exists
            if path.exists():
                backup_path = path.with_suffix(path.suffix + ".bak")
                shutil.copy2(path, backup_path)

            with path.open("w", encoding="utf-8", newline="\n") as handle:
                parser.write(handle)
            logger.debug(f"Saved configuration to {path}")
        except OSError as exc:
            logger.error(f"Failed to save configuration to {path}: {exc}")
            raise

    def get_user_prefs(self) -> configparser.ConfigParser:
        """Get user preferences configuration.

        Returns:
            ConfigParser with user preferences, creates preferences section if missing
        """
        parser = self.load_ini(USERPREFS_INI)
        if not parser.has_section("preferences"):
            parser["preferences"] = {}
        return parser

    def get_pref_bool(self, key: str, default: bool = True) -> bool:
        """Read a boolean preference from userprefs.ini.

        Args:
            key: Preference key name
            default: Default value if missing or invalid

        Returns:
            True/False based on stored value (yes/true/1 vs no/false/0)
        """
        prefs = self.get_user_prefs()
        val = prefs.get("preferences", key, fallback="").strip().lower()
        if val in ("yes", "true", "1", "on"):
            return True
        if val in ("no", "false", "0", "off"):
            return False
        return default

    def auto_connect_profiles(self) -> list[str]:
        """Proactively reconnect saved wireless profiles that are offline.

        Scans all saved profiles with IP addresses and attempts adb connect
        for any whose serial (including mDNS TLS serials) or IP is not currently visible.
        """
        connected_devices = self.list_devices()
        reconnected: list[str] = []
        for profile in self.list_profiles():
            ip = profile.get("ip", "").strip()
            serial = profile.get("serial", "").strip()
            if not ip:
                continue
            target_ip = ip.split(":")[0]
            if any(
                serial_matches_profile(d.serial, serial) or d.serial.split(":")[0] == target_ip
                for d in connected_devices
            ):
                continue
            discovered_port = self.discover_device_port(ip, retries=1)
            target = discovered_port or (ip if ":" in ip else f"{ip}:{DEFAULT_ADB_PORT}")
            success, message, connected_serial = self.connect_wireless(target)
            if success and connected_serial:
                logger.info(f"Auto-connected profile '{profile['name']}' via {target}")
                reconnected.append(profile["name"])
            else:
                logger.debug(f"Auto-connect failed for '{profile['name']}': {message}")
        return reconnected

    def get_quality_config(self) -> configparser.ConfigParser:
        """Get quality presets configuration.

        Returns:
            ConfigParser with quality preset definitions
        """
        return self.load_ini(QUALITY_INI)

    def get_device_profiles(self) -> configparser.ConfigParser:
        """Get device profiles configuration.

        Returns:
            ConfigParser with saved device profiles
        """
        return self.load_ini(DEVICES_INI)

    def get_last_used(self) -> configparser.ConfigParser:
        """Get last used device configuration.

        Returns:
            ConfigParser with last used device info, creates section if missing
        """
        parser = self.load_ini(LASTUSED_INI)
        if not parser.has_section("lastused"):
            parser["lastused"] = {}
        return parser

    def set_last_used(self, profile: str, connection_type: str, connection: str) -> None:
        """Save last used device information.

        Args:
            profile: Profile name that was last used
            connection_type: Type of connection (wireless/USB)
            connection: Connection string (serial or IP:port)
        """
        parser = self.get_last_used()
        parser["lastused"]["profile"] = profile
        parser["lastused"]["connection_type"] = connection_type
        parser["lastused"]["last_connection"] = connection
        parser["lastused"]["timestamp"] = str(int(time.time()))
        self.save_ini(parser, LASTUSED_INI)

    def run(
        self,
        args: Sequence[str],
        *,
        check: bool = False,
        capture_output: bool = True,
        text: bool = True,
        timeout: int | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run a command with configured environment.

        Args:
            args: Command and arguments to run
            check: If True, raise CalledProcessError on non-zero exit
            capture_output: If True, capture stdout/stderr
            text: If True, return output as string
            timeout: Timeout in seconds (None for no timeout)

        Returns:
            CompletedProcess instance with result

        Raises:
            subprocess.TimeoutExpired: If command times out
        """
        try:
            return subprocess.run(
                args,
                cwd=ROOT,
                env=self.env,
                check=check,
                capture_output=capture_output,
                text=text,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            logger.error(f"Command timed out: {' '.join(args)}")
            raise

    def adb(self, *args: str, check: bool = False, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
        """Run an ADB command.

        Args:
            *args: ADB command arguments
            check: If True, raise CalledProcessError on non-zero exit
            timeout: Timeout in seconds (defaults to ADB_TIMEOUT)

        Returns:
            CompletedProcess instance with ADB command result
        """
        if not ADB_EXE.exists():
            raise FileNotFoundError(f"Missing required binary: {ADB_EXE}. Run 'scrctrl update' first.")
        if timeout is None:
            timeout = ADB_TIMEOUT
        return self.run([str(ADB_EXE), *args], check=check, timeout=timeout)

    def scrcpy(
        self,
        args: Sequence[str],
        check: bool = False,
        detach: bool = False,
        quiet: bool = False,
    ) -> int | subprocess.Popen:
        """Run scrcpy with given arguments.

        Args:
            args: Scrcpy command line arguments
            check: If True, raise CalledProcessError on non-zero exit
            detach: If True, launch in background via Popen and return process handle
            quiet: If True and detach is True, suppress child stdout/stderr (prevents MCP stdout corruption)

        Returns:
            Scrcpy process exit code (blocking) or Popen handle (detached)
        """
        if not SCRCPY_EXE.exists():
            raise FileNotFoundError(f"Missing required binary: {SCRCPY_EXE}. Run 'scrctrl update' first.")
        cmd = [str(SCRCPY_EXE), *args]
        if detach:
            if quiet:
                return subprocess.Popen(
                    cmd,
                    cwd=ROOT,
                    env=self.env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            return subprocess.Popen(cmd, cwd=ROOT, env=self.env)
        completed = subprocess.run(cmd, cwd=ROOT, env=self.env, check=check)
        return completed.returncode

    def start_app(self, serial: str, package: str) -> subprocess.CompletedProcess[str]:
        """Launch an Android app on a device via ADB monkey launcher intent."""
        if not is_valid_package_name(package):
            raise ValueError(f"Invalid package name: {package}")
        return self.adb(
            "-s",
            serial,
            "shell",
            "monkey",
            "-p",
            package,
            "-c",
            "android.intent.category.LAUNCHER",
            "1",
        )

    def adb_forward(self, serial: str, local_port: int, remote_port: int) -> tuple[bool, str]:
        """Forward a local TCP port to a remote TCP port on a device via ADB."""
        if isinstance(local_port, bool) or not (1 <= int(local_port) <= 65535):
            raise ValueError(f"Invalid local port: {local_port} (expected 1-65535)")
        if isinstance(remote_port, bool) or not (1 <= int(remote_port) <= 65535):
            raise ValueError(f"Invalid remote port: {remote_port} (expected 1-65535)")
        completed = self.adb("-s", serial, "forward", f"tcp:{int(local_port)}", f"tcp:{int(remote_port)}")
        output = "\n".join(part for part in [completed.stdout, completed.stderr] if part).strip()
        if completed.returncode == 0:
            return True, output or f"Forwarded tcp:{int(local_port)} -> tcp:{int(remote_port)}"
        return False, output or f"adb forward failed (exit {completed.returncode})"

    def adb_shell(self, serial: str, shell_command: Sequence[str]) -> str:
        """Execute a shell command on a device via ADB.

        Args:
            serial: Device serial number
            shell_command: Command and arguments to execute on device

        Returns:
            Command output as stripped string
        """
        completed = self.adb("-s", serial, "shell", *shell_command)
        return (completed.stdout or "").strip()

    def profile_name_for_serial(self, serial: str) -> str | None:
        """Find profile name by device serial number (exact USB or mDNS TLS serial)."""
        profiles = self.get_device_profiles()
        for section in profiles.sections():
            saved_serial = profiles.get(section, "serial", fallback="").strip()
            if serial_matches_profile(serial, saved_serial):
                return section
        return None

    def profile_name_for_ip(self, ip: str) -> str | None:
        """Find profile name by IP address.

        Args:
            ip: IP address to search for

        Returns:
            Profile name if found, None otherwise
        """
        profiles = self.get_device_profiles()
        for section in profiles.sections():
            if profiles.get(section, "ip", fallback="").strip() == ip:
                return section
        return None

    def list_devices(self) -> list[Device]:
        """List all connected ADB devices.

        Returns:
            List of Device objects for all connected devices in 'device' state
        """
        completed = self.adb("devices")
        devices: list[Device] = []
        for raw_line in (completed.stdout or "").splitlines()[1:]:
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            if state != "device":
                continue
            kind = "WIRELESS" if is_wireless_serial(serial) else "USB"
            model = self.adb_shell(serial, ["getprop", "ro.product.model"])
            android = self.adb_shell(serial, ["getprop", "ro.build.version.release"])
            profile_name = self.profile_name_for_serial(serial)
            if not profile_name and ":" in serial:
                profile_name = self.profile_name_for_ip(serial.split(":")[0])
            nickname = ""
            if profile_name:
                profiles = self.get_device_profiles()
                nickname = profiles.get(profile_name, "nickname", fallback="").strip()
            devices.append(
                Device(
                    serial=serial,
                    state=state,
                    kind=kind,
                    model=model or "Unknown",
                    android=android,
                    nickname=nickname,
                )
            )
        return devices

    @staticmethod
    def _profile_from_parser(parser: configparser.ConfigParser, profile_name: str) -> dict[str, str]:
        result: dict[str, str] = {"name": profile_name}
        for field in PROFILE_FIELDS:
            if field.name == "nickname":
                value = parser.get(profile_name, "nickname", fallback=profile_name).strip()
            else:
                value = parser.get(profile_name, field.name, fallback=field.default).strip()
                if field.name == "quality":
                    value = normalize_quality_name(value or DEFAULT_QUALITY)
                elif field.name == "mode" and not value:
                    value = field.default
            result[field.name] = value
        return result

    def list_profiles(self) -> list[dict[str, str]]:
        """List all saved device profiles.

        Returns:
            List of dictionaries containing profile information
        """
        parser = self.get_device_profiles()
        return [self._profile_from_parser(parser, section) for section in parser.sections()]

    def get_profile(self, profile_name: str) -> dict[str, str]:
        """Get a specific device profile.

        Args:
            profile_name: Name of the profile to retrieve

        Returns:
            Dictionary containing profile information

        Raises:
            ValueError: If profile does not exist
        """
        parser = self.get_device_profiles()
        if not parser.has_section(profile_name):
            raise ValueError(f"Profile '{profile_name}' was not found")
        return self._profile_from_parser(parser, profile_name)

    def save_profile(self, profile_name: str, **fields: str) -> None:
        """Save or update a device profile.

        Args:
            profile_name: Unique profile identifier
            **fields: Profile field values (ip, serial, quality, mode, ...)

        Raises:
            ValueError: If profile has neither IP nor serial, or if any field is invalid
        """
        if not fields.get("ip") and not fields.get("serial"):
            raise ValueError("Profile must have either an IP address or serial number")

        new_display = fields.get("new_display", "")
        if new_display and not is_valid_new_display(new_display):
            raise ValueError(f"Invalid new display spec: {new_display}. Expected format like 1920x1080/160")

        canonical_choices: dict[str, dict[str, str]] = {}
        for field in PROFILE_FIELDS:
            if field.choices:
                lookup = {c.lower(): c for c in field.choices}
                canonical_choices[field.name] = lookup
                value = fields.get(field.name, "").strip()
                if value and value.lower() not in lookup:
                    raise ValueError(f"Invalid {field.name}: {value}. Must be one of {field.choices}")

        parser = self.get_device_profiles()
        if not parser.has_section(profile_name):
            parser.add_section(profile_name)

        for field in PROFILE_FIELDS:
            value = fields.get(field.name, "").strip()
            if field.name == "nickname":
                value = value or profile_name
            elif field.name == "quality":
                value = normalize_quality_name(value or DEFAULT_QUALITY)
            elif field.name == "mode":
                value = canonical_choices["mode"].get(value.lower(), DEFAULT_MODE) if value else DEFAULT_MODE
            elif field.choices and value:
                value = canonical_choices[field.name][value.lower()]

            if value:
                parser[profile_name][field.name] = value
            elif parser.has_option(profile_name, field.name):
                parser.remove_option(profile_name, field.name)

        self.save_ini(parser, DEVICES_INI)

    def delete_profile(self, profile_name: str) -> None:
        """Delete a device profile.

        Args:
            profile_name: Name of the profile to delete
        """
        parser = self.get_device_profiles()
        if parser.remove_section(profile_name):
            self.save_ini(parser, DEVICES_INI)

    def get_quality_settings(self, preset: str) -> dict[str, str]:
        """Get quality settings for a preset.

        Args:
            preset: Quality preset name

        Returns:
            Dictionary with quality settings (bitrate, fps, buffer, resolution, codecs)
        """
        parser = self.get_quality_config()
        preset = normalize_quality_name(preset)
        if not parser.has_section(preset):
            preset = DEFAULT_QUALITY
        return {
            "name": preset,
            "video_bitrate": parser.get(preset, "video_bitrate", fallback=""),
            "max_fps": parser.get(preset, "max_fps", fallback=""),
            "audio_buffer": parser.get(preset, "audio_buffer", fallback=""),
            "audio_delay": parser.get(preset, "audio_delay", fallback=""),
            "video_buffer": parser.get(preset, "video_buffer", fallback=""),
            "resolution": parser.get(preset, "resolution", fallback=""),
            "video_codec": parser.get(preset, "video_codec", fallback=""),
            "audio_codec": parser.get(preset, "audio_codec", fallback=""),
            "audio_source": parser.get(preset, "audio_source", fallback=""),
        }

    def build_scrcpy_args(
        self,
        *,
        profile: dict[str, str],
        connection: str,
        connection_type: str,
        mode_override: str | None = None,
        quality_override: str | None = None,
        extra: Iterable[str] = (),
    ) -> list[str]:
        """Build scrcpy command line arguments from profile settings.

        Args:
            profile: Profile dictionary with device settings
            connection: Connection string (serial or IP:port)
            connection_type: Type of connection (wireless/USB)
            mode_override: Optional mode override
            extra: Additional command line arguments

        Returns:
            List of scrcpy command line arguments
        """
        settings = self.get_quality_settings(quality_override or profile["quality"])
        args: list[str] = []
        if connection:
            args.extend(["-s", connection])

        mode = (mode_override or profile.get("mode") or DEFAULT_MODE).strip().lower()
        window_type = connection_type.upper() if connection_type else "DEVICE"
        title = f"scrcpy - {profile['nickname']} ({window_type})"
        args.extend(["--window-title", title])

        # Quality settings from quality.ini
        args.extend(quality_settings_to_scrcpy_args(settings))

        # Mode
        if mode == "otg":
            args.append("--otg")
        elif mode == "camera":
            args.append("--video-source=camera")

        # Profile fields mapped to scrcpy flags
        for field in PROFILE_FIELDS:
            if not field.scrcpy_flag:
                continue
            if field.mode_excludes and mode in field.mode_excludes:
                continue

            value = profile.get(field.name, field.default).strip()
            if not value and field.preset_key:
                value = settings.get(field.preset_key, "").strip()

            if not value:
                continue

            if field.type == "bool":
                if field.bool_style == "positive":
                    if is_profile_bool_yes(value):
                        args.append(field.scrcpy_flag)
                else:
                    if not is_profile_bool_yes(value):
                        args.append(field.scrcpy_flag)
            else:
                args.append(f"{field.scrcpy_flag}={value}")

        args.extend(extra)
        return args

    def connect_wireless(self, ipport: str) -> tuple[bool, str, str | None]:
        """Connect to a wireless device via ADB.

        Args:
            ipport: IP address and port (e.g., "192.168.1.1:5555")

        Returns:
            Tuple of (success: bool, message: str, serial: str | None)
            - success: True if connection succeeded
            - message: Human-readable status message
            - serial: Device serial if connected, None otherwise
        """
        # Validate IP:port format
        if ":" not in ipport:
            return False, f"Invalid format: {ipport} (expected IP:PORT)", None

        ip, port = ipport.rsplit(":", 1)
        if not is_valid_ipv4(ip):
            return False, f"Invalid IP address: {ip}", None
        if not is_valid_port(port):
            return False, f"Invalid port number: {port}", None

        logger.debug(f"Attempting to connect to {ipport}")
        completed = self.adb("connect", ipport)
        output = "\n".join(part for part in [completed.stdout, completed.stderr] if part).strip()
        if output:
            print(output)

        output_lower = output.lower()
        adb_failed = (
            "failed to connect" in output_lower
            or "cannot connect" in output_lower
            or "unable to connect" in output_lower
            or "connection refused" in output_lower
            or "connection timed out" in output_lower
            or "no connection could be made" in output_lower
            or "actively refused" in output_lower
        )

        if completed.returncode != 0 or adb_failed:
            error_msg = output or "Connection failed with unknown error"
            logger.error(f"Failed to connect to {ipport}: {error_msg}")
            return False, error_msg, None

        # Wait for device to be ready
        time.sleep(1)

        # Try to find the connected device
        try:
            for device in self.list_devices():
                if device.serial == ipport or device.serial.startswith(ipport.split(":")[0]):
                    logger.info(f"Successfully connected to {device.serial}")
                    return True, f"Connected to {device.serial}", device.serial
        except Exception as exc:
            logger.error(f"Error listing devices after connection: {exc}")
            return False, f"Connection succeeded but failed to list devices: {exc}", None

        # Fallback: return the original ipport if device not found in list
        logger.warning(f"Connected to {ipport} but device not found in list")
        return True, f"Connected to {ipport}", ipport

    def resolve_profile_connection(self, profile: dict[str, str]) -> tuple[str, str]:
        """Resolve a saved profile to an active ADB serial and connection type.

        Prefers already-connected USB or Android 11+ mDNS TLS devices (zero
        re-pairing), then falls back to mDNS port discovery + wireless connect.
        """
        ip = profile.get("ip", "").strip()
        serial = profile.get("serial", "").strip()
        target_ip = ip.split(":")[0] if ip else ""

        def find_connected() -> tuple[str, str] | None:
            connected_devices = self.list_devices()
            if serial:
                for dev in connected_devices:
                    if serial_matches_profile(dev.serial, serial):
                        return dev.serial, dev.kind.lower()
            if target_ip:
                for dev in connected_devices:
                    if dev.serial.split(":")[0] == target_ip:
                        return dev.serial, "wireless"
            return None

        found = find_connected()
        if found:
            return found

        if ip:
            discovered_port = self.discover_device_port(ip)
            # Re-check connected devices: ADB often auto-connects paired mDNS devices during warmup
            found = find_connected()
            if found:
                return found
            target = discovered_port or (ip if ":" in ip else f"{ip}:{DEFAULT_ADB_PORT}")
            success, message, connected_serial = self.connect_wireless(target)
            if success and connected_serial:
                return connected_serial, "wireless"
            raise RuntimeError(
                f"Failed to connect to {ip}: {message}\n"
                "The device may have rebooted or changed IP. "
                "Check Wireless Debugging on the device or the saved IP in profiles."
            )

        if serial:
            return serial, ("wireless" if is_wireless_serial(serial) else "usb")

        raise RuntimeError(f"Profile '{profile.get('name', '')}' has no usable serial or IP")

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
    ) -> int | subprocess.Popen:
        """Launch scrcpy for a saved profile."""
        profile = self.get_profile(profile_name)

        resolved_connection = connection
        resolved_type = connection_type

        if not resolved_connection:
            resolved_connection, inferred_type = self.resolve_profile_connection(profile)
            resolved_type = resolved_type or inferred_type

        resolved_type = resolved_type or ("wireless" if is_wireless_serial(resolved_connection) else "USB")
        self.set_last_used(profile_name, resolved_type.lower(), resolved_connection)
        args = self.build_scrcpy_args(
            profile=profile,
            connection=resolved_connection,
            connection_type=resolved_type,
            extra=extra,
            mode_override=mode_override,
            quality_override=quality_override,
        )
        if not detach:
            print("\nLaunching scrcpy")
            print(f"Profile:    {profile_name}")
            print(f"Nickname:   {profile['nickname']}")
            print(f"Connection: {resolved_connection}")
            print(f"Type:       {resolved_type}")
            print(f"Quality:    {profile['quality']}")
            if quality_override:
                print(f"Override quality: {quality_override}")
            print(f"Mode:       {profile.get('mode', DEFAULT_MODE)}")
            for field in PROFILE_FIELDS:
                if field.name in ("nickname", "ip", "serial", "quality", "mode"):
                    continue
                value = profile.get(field.name, "")
                if value:
                    if field.type == "bool":
                        print(f"{field.label}: {'yes' if is_profile_bool_yes(value) else 'no'}")
                    else:
                        print(f"{field.label}: {value}")
            print(f"Command:    {quote_command([str(SCRCPY_EXE), *args])}\n")
        return self.scrcpy(args, detach=detach, quiet=quiet)

    def quick_launch(
        self,
        profile_name: str | None = None,
        extra: Iterable[str] = (),
        quality_override: str | None = None,
        detach: bool = False,
        quiet: bool = False,
    ) -> int | subprocess.Popen:
        """Quick launch a profile or the last used device.

        Args:
            profile_name: Optional profile name to launch. If None, launches last used device.
            detach: If True, launch in background without blocking
            quiet: If True and detach is True, suppress child stdout/stderr

        Returns:
            Scrcpy process exit code (blocking) or Popen handle (detached)

        Raises:
            RuntimeError: If no last used profile found or connection fails
        """
        if profile_name:
            return self.launch_profile(
                profile_name,
                extra=extra,
                quality_override=quality_override,
                detach=detach,
                quiet=quiet,
            )

        parser = self.get_last_used()
        last_profile = parser.get("lastused", "profile", fallback="").strip()
        last_connection = parser.get("lastused", "last_connection", fallback="").strip()
        last_type = parser.get("lastused", "connection_type", fallback="wireless").strip()
        if not last_profile:
            raise RuntimeError("No last used profile found. Launch a device once first.")

        if last_type.lower() == "wireless" and last_connection:
            success, message, connected = self.connect_wireless(last_connection)
            if success and connected:
                last_connection = connected
            elif not success:
                raise RuntimeError(f"Failed to reconnect to {last_connection}: {message}")
        return self.launch_profile(
            last_profile,
            connection=last_connection,
            connection_type=last_type,
            extra=extra,
            quality_override=quality_override,
            detach=detach,
            quiet=quiet,
        )

    def detect_devices(self) -> int:
        """Detect and display connected ADB devices.

        Returns:
            0 if devices found, 1 otherwise
        """
        devices = self.list_devices()
        print("\nscrcpy Device Detection\n")
        if not devices:
            print("No devices found.")
            print("Connect a device via USB or run wireless setup/discovery.")
            return 1
        usb_count = sum(1 for device in devices if device.kind == "USB")
        wireless_count = sum(1 for device in devices if device.kind == "WIRELESS")
        print(f"Connected devices: {len(devices)}")
        print(f"USB: {usb_count}  Wireless: {wireless_count}\n")
        for index, device in enumerate(devices, start=1):
            print(f"[{index}] {device.kind}  {device.display_name}")
            print(f"    Serial:   {device.serial}")
            if device.model:
                print(f"    Model:    {device.model}")
            if device.android:
                print(f"    Android:  {device.android}")
            print()
        return 0

    def mdns_discover(self) -> list[DiscoveredDevice]:
        """Discover wireless-debuggable devices via mDNS.

        Returns:
            List of discovered devices with name, IP:port, source, and service type
        """
        try:
            completed = self.adb("mdns", "services", timeout=MDNS_TIMEOUT)
        except subprocess.TimeoutExpired:
            logger.warning("mDNS discovery timed out")
            return []

        results: list[DiscoveredDevice] = []
        for line in (completed.stdout or "").splitlines():
            text = line.strip()
            if not text or text.lower().startswith("list"):
                continue
            parts = text.split()
            if len(parts) < 3:
                logger.debug(f"Skipping malformed mDNS line: {text}")
                continue

            # Format: device_name service_type ip:port
            # Example: adb-EXAMPLE123-lzUn3r _adb-tls-connect._tcp. 192.168.0.176:44845
            device_name = parts[0]
            service_type = parts[1].rstrip(".") if len(parts) > 1 else "_adb._tcp"
            ipport = parts[2] if len(parts) > 2 else ""

            # Validate IP:port format
            if not ipport or ":" not in ipport:
                logger.debug(f"Skipping invalid IP:port in mDNS line: {ipport}")
                continue

            # Extract readable name from device identifier
            name_parts = device_name.split("-")
            name = name_parts[1] if len(name_parts) > 1 else device_name

            results.append(DiscoveredDevice(name=name, ipport=ipport, source="mDNS", service_type=service_type))
        return results

    def pair_device(self, ipport: str, pairing_code: str) -> tuple[bool, str]:
        """Pair with a device using Android 11+ wireless debugging.

        Args:
            ipport: Device IP and pairing port (e.g., "192.168.1.1:37119")
            pairing_code: 6-digit pairing code from device

        Returns:
            Tuple of (success: bool, message: str)
        """
        logger.debug(f"Attempting to pair with {ipport} using code {pairing_code}")
        completed = self.adb("pair", ipport, pairing_code)
        output = "\n".join(part for part in [completed.stdout, completed.stderr] if part).strip()

        if completed.returncode == 0:
            logger.info(f"Successfully paired with {ipport}")
            return True, f"Successfully paired with {ipport}"

        # adb 37.0.0 sometimes throws protocol fault on first pair attempt.
        # Restarting the server and retrying once often resolves it.
        if "protocol fault" in output.lower() or "couldn't read status message" in output.lower():
            print("ADB protocol fault detected. Restarting ADB server and retrying...")
            logger.info("Restarting ADB server due to protocol fault during pairing")
            self.adb("kill-server")
            time.sleep(2)
            self.adb("start-server")
            time.sleep(2)

            completed = self.adb("pair", ipport, pairing_code)
            output = "\n".join(part for part in [completed.stdout, completed.stderr] if part).strip()

            if completed.returncode == 0:
                logger.info(f"Successfully paired with {ipport} after server restart")
                return True, f"Successfully paired with {ipport}"

        error_msg = output or "Pairing failed with unknown error"
        logger.error(f"Failed to pair with {ipport}: {error_msg}")
        return False, error_msg

    def discover_device_port(self, ip: str, *, retries: int = 3, retry_delay: float = 0.8) -> str | None:
        """Discover a device's connection port via mDNS by IP address.

        Retries briefly so cold-started ADB daemons have time to receive mDNS broadcasts.
        """
        target_ip = ip.split(":")[0]
        attempts = max(1, retries)
        for attempt in range(attempts):
            devices = self.mdns_discover()
            for device in devices:
                if device.service_type in ("_adb-tls-connect._tcp", "_adb._tcp"):
                    device_ip = device.ipport.split(":")[0]
                    if device_ip == target_ip:
                        logger.debug(f"Found device {target_ip} at {device.ipport} via mDNS")
                        return device.ipport
            if attempt + 1 < attempts and retry_delay > 0:
                time.sleep(retry_delay)
        return None

    def select_usb_device(self) -> Device:
        """Select a USB device from connected devices.

        Returns:
            Selected Device object

        Raises:
            RuntimeError: If no USB device found or invalid selection
        """
        usb_devices = [device for device in self.list_devices() if device.kind == "USB"]
        if not usb_devices:
            raise RuntimeError("No USB device detected. Connect one and enable USB debugging first.")
        if len(usb_devices) == 1:
            return usb_devices[0]
        print("\nUSB devices:\n")
        for index, device in enumerate(usb_devices, start=1):
            print(f"[{index}] {device.display_name} ({device.serial})")
        choice = prompt("Select device")
        if not choice.isdigit() or not (1 <= int(choice) <= len(usb_devices)):
            raise RuntimeError("Invalid USB device selection.")
        return usb_devices[int(choice) - 1]

    def detect_device_ip(self, serial: str) -> str:
        """Detect the device's IP address by trying multiple methods and interfaces.

        Args:
            serial: Device serial number

        Returns:
            Detected IP address, or empty string if not found
        """
        # Build commands for different network interfaces
        commands = [["ip", "route"]]
        for interface in NETWORK_INTERFACES:
            commands.extend(
                [
                    ["ip", "addr", "show", interface],
                    ["ip", "-f", "inet", "addr", "show", interface],
                ]
            )

        candidates: list[str] = []
        for command in commands:
            try:
                output = self.adb_shell(serial, command)
                for token in output.replace("/", " ").split():
                    if token.count(".") == 3:
                        cleaned = token.strip()
                        if is_valid_ipv4(cleaned):
                            candidates.append(cleaned)
            except Exception as exc:
                logger.debug(f"Command {command} failed: {exc}")
                continue

        # Return first valid IP that's not 0.0.0.0
        for ip in candidates:
            if ip != "0.0.0.0":
                logger.debug(f"Detected IP: {ip}")
                return ip

        logger.warning(f"Could not detect IP for device {serial}")
        return ""

    def shutdown(self) -> int:
        """Disconnect all devices and stop ADB server.

        Returns:
            0 on success
        """
        print("\nADB shutdown\n")
        for command in (["disconnect"], ["usb"], ["kill-server"]):
            completed = self.adb(*command)
            output = "\n".join(part for part in [completed.stdout, completed.stderr] if part).strip()
            print(f"adb {' '.join(command)}")
            if output:
                print(output)
        print("\nAll adb connections closed.")
        return 0

    def launch_connected_device(
        self,
        device: Device,
        detach: bool = False,
    ) -> int | subprocess.Popen:
        """Launch scrcpy for a connected device.

        Args:
            device: Device object to launch
            detach: If True, launch in background without blocking

        Returns:
            Scrcpy process exit code (blocking) or Popen handle (detached)
        """
        profile_name = self.profile_name_for_serial(device.serial)
        if profile_name:
            return self.launch_profile(
                profile_name,
                connection=device.serial,
                connection_type=device.kind,
                detach=detach,
            )

        temp_profile_name = sanitize_profile_name(device.model or device.serial)
        profile = {
            "name": temp_profile_name,
            "nickname": device.display_name,
            "ip": "",
            "serial": device.serial,
            "quality": "balanced",
            "mode": "mirror",
        }
        self.set_last_used(temp_profile_name, device.kind.lower(), device.serial)
        args = self.build_scrcpy_args(
            profile=profile,
            connection=device.serial,
            connection_type=device.kind,
        )
        if not detach:
            print(f"\nCommand: {quote_command([str(SCRCPY_EXE), *args])}\n")
        return self.scrcpy(args, detach=detach)
