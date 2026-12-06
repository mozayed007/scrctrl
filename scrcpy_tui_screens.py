#!/usr/bin/env python3
"""Textual TUI modal screens for scrcpy Device Manager."""

from __future__ import annotations

from scrcpy_manager import (
    AUDIO_CODECS,
    PROFILE_FIELDS,
    QUALITY_PRESETS,
    VIDEO_CODECS,
    Device,
    ScrcpyManager,
    is_profile_bool_yes,
    is_valid_camera_id,
    is_valid_new_display,
    is_valid_package_name,
    sanitize_profile_name,
)

try:
    from textual.app import ComposeResult
    from textual.containers import Horizontal, VerticalScroll
    from textual.screen import ModalScreen
    from textual.widgets import (
        Button,
        Checkbox,
        DataTable,
        Input,
        Select,
        Static,
    )

    TEXTUAL_AVAILABLE = True
except ImportError:
    TEXTUAL_AVAILABLE = False

if TEXTUAL_AVAILABLE:

    def _selected_row_index(table: DataTable, count: int) -> int | None:
        """Return the selected row index if it is within [0, count), else None."""
        row = table.cursor_row
        if row is None or not (0 <= row < count):
            return None
        return row

    def _select_str(widget: Select) -> str:
        """Return a Select widget's string value, or '' when blank."""
        value = widget.value
        return "" if value == Select.BLANK else str(value)

    class MessageScreen(ModalScreen[None]):
        """Modal screen to display a message with an OK button."""

        def __init__(self, message: str, title: str = "Message") -> None:
            self.message_text = message
            self.title_text = title
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static(self.title_text, classes="dialog-title")
            yield Static(self.message_text, classes="dialog-body")
            yield Button("OK", id="ok", variant="primary")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "ok":
                self.dismiss()

    class ConfirmScreen(ModalScreen[bool]):
        """Modal screen for yes/no confirmation."""

        def __init__(self, message: str, title: str = "Confirm") -> None:
            self.message_text = message
            self.title_text = title
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static(self.title_text, classes="dialog-title")
            yield Static(self.message_text, classes="dialog-body")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Yes", id="yes", variant="success")
                yield Button("No", id="no", variant="error")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "yes":
                self.dismiss(True)
            elif event.button.id == "no":
                self.dismiss(False)

    class PairingScreen(ModalScreen[str | None]):
        """Modal screen to enter a pairing code."""

        def __init__(self, device_name: str, ipport: str) -> None:
            self.device_name = device_name
            self.ipport = ipport
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static(f"Pairing with {self.device_name}", classes="dialog-title")
            yield Static(
                f"Address: {self.ipport}\nEnter pairing code from device (4-8 digits):",
                classes="dialog-body",
            )
            yield Input(placeholder="e.g. 046882", id="pairing_code")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Pair", id="pair", variant="primary")
                yield Button("Cancel", id="cancel", variant="default")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "pair":
                code = self.query_one("#pairing_code", Input).value.strip()
                if code and code.isdigit() and 4 <= len(code) <= 8:
                    self.dismiss(code)
                else:
                    self.app.notify("Invalid code. Must be 4-8 digits.", severity="error")
            elif event.button.id == "cancel":
                self.dismiss(None)

    class ProfileEditScreen(ModalScreen[dict[str, str] | None]):
        """Modal screen to add or edit a device profile."""

        def __init__(self, profile: dict[str, str] | None = None, *, is_edit: bool | None = None) -> None:
            self.profile = profile or {}
            self.is_edit = bool(self.profile.get("name")) if is_edit is None else is_edit
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static("Edit Profile" if self.is_edit else "Add Profile", classes="dialog-title")
            yield Static("Profile ID (letters and numbers only)", classes="label")
            yield Input(value=self.profile.get("name", ""), id="profile_id", disabled=self.is_edit)

            with VerticalScroll(id="profile-edit-scroll"):
                current_section = ""
                for field in PROFILE_FIELDS:
                    if field.section and field.section != current_section:
                        current_section = field.section
                        yield Static(f"> {field.section}", classes="section-header")

                    if field.type == "bool":
                        val = is_profile_bool_yes(self.profile.get(field.name, field.default))
                        yield Checkbox(field.label, value=val, id=field.name)
                    elif field.type == "choice":
                        yield Static(field.label, classes="label")
                        choices = [("", "")] + [(c, c) for c in field.choices]
                        current_val = self.profile.get(field.name, field.default)
                        if current_val not in field.choices:
                            current_val = field.default if field.default in field.choices else ""
                        yield Select(choices, value=current_val, id=field.name)
                    else:
                        yield Static(field.label, classes="label")
                        placeholder = {
                            "background_color": "#234567",
                            "new_display": "1920x1080/160",
                            "crop": "1080:1920:0:0",
                        }.get(field.name, "")
                        yield Input(
                            value=self.profile.get(field.name, field.default),
                            placeholder=placeholder,
                            id=field.name,
                        )

            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", id="save", variant="primary")
                yield Button("Cancel", id="cancel", variant="default")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "cancel":
                self.dismiss(None)
            elif event.button.id == "save":
                profile_id = self.query_one("#profile_id", Input).value.strip()
                if not profile_id:
                    self.app.notify("Profile ID is required.", severity="error")
                    return
                if not self.is_edit and sanitize_profile_name(profile_id) != profile_id:
                    self.app.notify("Profile ID can only contain letters and numbers.", severity="error")
                    return

                result: dict[str, str] = {"name": profile_id}
                for field in PROFILE_FIELDS:
                    if field.type == "bool":
                        bool_widget = self.query_one(f"#{field.name}", Checkbox)
                        if bool_widget.value:
                            result[field.name] = "yes"
                        else:
                            result[field.name] = "no" if field.bool_style == "negative" else ""
                    elif field.type == "choice":
                        choice_widget = self.query_one(f"#{field.name}", Select)
                        result[field.name] = _select_str(choice_widget)
                    else:
                        text_widget = self.query_one(f"#{field.name}", Input)
                        result[field.name] = text_widget.value.strip()

                if not result.get("ip") and not result.get("serial"):
                    self.app.notify("Profile must have either an IP or serial.", severity="error")
                    return
                new_display = result.get("new_display", "")
                if new_display and not is_valid_new_display(new_display):
                    self.app.notify("New display must look like 1920x1080 or 1920x1080/160.", severity="error")
                    return

                self.dismiss(result)

    class HelpScreen(ModalScreen[None]):
        """Modal screen showing scrcpy keyboard shortcuts."""

        def compose(self) -> ComposeResult:
            yield Static("scrcpy Keyboard Shortcuts", classes="dialog-title")
            with VerticalScroll(id="help-scroll"):
                yield Static(
                    "MOD = Left Alt or Left Super (Windows key)\n\n"
                    "Navigation:\n"
                    "  MOD + h     Home\n"
                    "  MOD + b     Back\n"
                    "  MOD + s     App Switcher (Recent Apps)\n"
                    "  MOD + n     Notifications\n"
                    "  MOD + m     Menu\n\n"
                    "Display:\n"
                    "  MOD + f / F11    Fullscreen\n"
                    "  MOD + g          Resize 1:1\n"
                    "  MOD + w          Remove black borders\n"
                    "  MOD + r          Rotate device\n"
                    "  MOD + p          Power button\n"
                    "  MOD + o          Turn screen off\n"
                    "  MOD + Shift + o  Turn screen on\n\n"
                    "Volume:\n"
                    "  MOD + Up     Volume Up\n"
                    "  MOD + Down   Volume Down\n\n"
                    "Clipboard (Android 7+):\n"
                    "  MOD + c     Copy\n"
                    "  MOD + x     Cut\n"
                    "  MOD + v     Paste\n"
                    "  MOD + Shift+v  Paste as key events\n\n"
                    "Mouse (in scrcpy window):\n"
                    "  Right-click     Back (or Power on)\n"
                    "  Middle-click    Home\n"
                    "  4th button      App Switcher\n"
                    "  5th button      Notifications\n\n"
                    "Gestures:\n"
                    "  Ctrl+drag       Pinch-to-zoom\n"
                    "  Shift+drag      Tilt (2-finger scroll)\n"
                    "  Ctrl+Shift+drag Horizontal tilt\n\n"
                    "Window:\n"
                    "  MOD + q     Quit scrcpy\n"
                    "  MOD + i     FPS counter\n"
                    "  MOD + z     Pause display\n"
                    "  MOD + Shift+z  Unpause\n\n"
                    "Linux Lab ([T]):\n"
                    "  Launches Android Linux Terminal (AVF) in a resizable 1920x1080/160\n"
                    "  virtual display with UHID keyboard/mouse and MOD = Right Ctrl (rctrl)\n"
                    "  so Left Alt / Super pass through cleanly to the Linux VM.\n",
                    classes="dialog-body",
                )
            with Horizontal(classes="dialog-buttons"):
                yield Button("Close", id="close", variant="primary")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "close":
                self.dismiss()

    class LaunchOptionsScreen(ModalScreen[tuple[str | None, list[str]] | None]):
        """Modal screen for one-off launch overrides without editing the profile."""

        def __init__(self, manager: ScrcpyManager, profile: dict[str, str]) -> None:
            self.manager = manager
            self.profile = profile
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static(f"Launch Options: {self.profile['nickname']}", classes="dialog-title")
            yield Static("Override quality for this launch", classes="label")
            qualities = [("Profile default", "")] + [(q, q) for q in QUALITY_PRESETS if not q.startswith("camera_")]
            yield Select(qualities, value="", id="override_quality")
            yield Static("Override video codec", classes="label")
            vcodecs = [("Profile default", "")] + [(c, c) for c in VIDEO_CODECS]
            yield Select(vcodecs, value="", id="override_video_codec")
            yield Static("Override audio codec", classes="label")
            acodecs = [("Profile default", "")] + [(c, c) for c in AUDIO_CODECS]
            yield Select(acodecs, value="", id="override_audio_codec")
            yield Checkbox("Fullscreen", value=False, id="fullscreen")
            yield Checkbox("Always on top", value=False, id="always_on_top")
            yield Checkbox("Disable screensaver", value=False, id="disable_screensaver")
            yield Checkbox("Turn screen off", value=False, id="turn_screen_off")
            yield Checkbox("Print FPS", value=False, id="print_fps")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Launch", id="launch", variant="primary")
                yield Button("Cancel", id="cancel", variant="default")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "cancel":
                self.dismiss(None)
            elif event.button.id == "launch":
                extra: list[str] = []
                q_val = _select_str(self.query_one("#override_quality", Select))
                quality_override = q_val or None
                vc_val = _select_str(self.query_one("#override_video_codec", Select))
                if vc_val:
                    extra.append(f"--video-codec={vc_val}")
                ac_val = _select_str(self.query_one("#override_audio_codec", Select))
                if ac_val:
                    extra.append(f"--audio-codec={ac_val}")
                if self.query_one("#fullscreen", Checkbox).value:
                    extra.append("--fullscreen")
                if self.query_one("#always_on_top", Checkbox).value:
                    extra.append("--always-on-top")
                if self.query_one("#disable_screensaver", Checkbox).value:
                    extra.append("--disable-screensaver")
                if self.query_one("#turn_screen_off", Checkbox).value:
                    extra.append("--turn-screen-off")
                if self.query_one("#print_fps", Checkbox).value:
                    extra.append("--print-fps")
                self.dismiss((quality_override, extra))

    class CameraSetupScreen(ModalScreen[list[str] | None]):
        """Modal screen for camera mode options."""

        def __init__(self) -> None:
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static("Camera Mode Setup", classes="dialog-title")
            yield Static("Camera ID (0=back, 1=front)", classes="label")
            yield Input(value="0", id="camera_id")
            yield Static("Camera facing", classes="label")
            facings = [("Auto (first)", ""), ("Back", "back"), ("Front", "front"), ("External", "external")]
            yield Select(facings, value="", id="camera_facing")
            yield Static("Aspect Ratio", classes="label")
            ratios = [("16:9", "1"), ("4:3", "2"), ("1:1", "3"), ("Native", "4")]
            yield Select(ratios, value="1", id="aspect")
            yield Static("Quality", classes="label")
            qualities = [
                ("Low (640x480, 2Mbps)", "1"),
                ("Balanced (720p, 4Mbps)", "2"),
                ("High (1080p, 8Mbps)", "3"),
            ]
            yield Select(qualities, value="2", id="quality")
            yield Static("Camera FPS (leave empty for device default)", classes="label")
            yield Input(placeholder="30", id="camera_fps")
            yield Checkbox("High-speed capture mode", value=False, id="camera_high_speed")
            yield Checkbox("Torch on start", value=False, id="camera_torch")
            yield Static("Zoom level (1.0=default, leave empty)", classes="label")
            yield Input(placeholder="1.0", id="zoom")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Launch", id="launch", variant="primary")
                yield Button("Cancel", id="cancel", variant="default")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "cancel":
                self.dismiss(None)
            elif event.button.id == "launch":
                args: list[str] = ["--video-source=camera"]
                facing = _select_str(self.query_one("#camera_facing", Select))
                if facing:
                    args.append(f"--camera-facing={facing}")
                else:
                    camera_id = self.query_one("#camera_id", Input).value.strip() or "0"
                    if not is_valid_camera_id(camera_id):
                        self.app.notify("Camera ID must be a non-negative integer.", severity="error")
                        return
                    args.append(f"--camera-id={camera_id}")
                aspect_map = {"1": "16:9", "2": "4:3", "3": "1:1"}
                aspect_val = _select_str(self.query_one("#aspect", Select))
                if aspect_val in aspect_map:
                    args.append(f"--camera-ar={aspect_map[aspect_val]}")
                quality_val = _select_str(self.query_one("#quality", Select))
                quality_map = {"1": "camera_low", "2": "camera_balanced", "3": "camera_high"}
                preset = quality_map.get(quality_val, "camera_balanced")
                fps = self.query_one("#camera_fps", Input).value.strip()
                if fps:
                    if not fps.isdigit() or int(fps) <= 0:
                        self.app.notify("Camera FPS must be a positive integer.", severity="error")
                        return
                    args.append(f"--camera-fps={fps}")
                if self.query_one("#camera_high_speed", Checkbox).value:
                    args.append("--camera-high-speed")
                if self.query_one("#camera_torch", Checkbox).value:
                    args.append("--camera-torch")
                zoom = self.query_one("#zoom", Input).value.strip()
                if zoom:
                    try:
                        if float(zoom) <= 0:
                            raise ValueError
                    except ValueError:
                        self.app.notify("Camera zoom must be a positive number.", severity="error")
                        return
                    args.append(f"--camera-zoom={zoom}")
                self.dismiss([preset, *args])

    class DeviceSelectScreen(ModalScreen[Device | None]):
        """Modal screen to select one connected device."""

        def __init__(self, devices: list[Device], title: str = "Select Device") -> None:
            self.devices = devices
            self.title_text = title
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static(self.title_text, classes="dialog-title")
            table: DataTable = DataTable(id="device-select-table")
            table.add_columns("#", "Name", "Type", "Serial", "Model")
            table.cursor_type = "row"
            table.zebra_stripes = True
            for index, device in enumerate(self.devices, 1):
                table.add_row(str(index), device.display_name, device.kind, device.serial, device.model or "Unknown")
            yield table
            with Horizontal(classes="dialog-buttons"):
                yield Button("Select", id="select", variant="primary")
                yield Button("Cancel", id="cancel", variant="default")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "cancel":
                self.dismiss(None)
            elif event.button.id == "select":
                table = self.query_one("#device-select-table", DataTable)
                row = _selected_row_index(table, len(self.devices))
                if row is None:
                    self.app.notify("Select a device.", severity="error")
                    return
                self.dismiss(self.devices[row])

    class QuickAppScreen(ModalScreen[list[str] | None]):
        """Modal screen for quick app launcher."""

        def __init__(self) -> None:
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static("Quick App Launcher", classes="dialog-title")
            yield Static("Launch mode", classes="label")
            modes = [
                ("Mirror + Launch app", "1"),
                ("Virtual display + Launch app", "2"),
                ("Launch app only", "3"),
            ]
            yield Select(modes, value="1", id="mode")
            yield Static("Package name (e.g. com.android.settings)", classes="label")
            yield Input(placeholder="com.android.settings", id="package")
            yield Checkbox("Keep device active", value=False, id="keep_active")
            yield Static("Virtual display options (Virtual display mode only)", classes="section-header")
            yield Static("Virtual display spec (e.g. 1920x1080/160)", classes="label")
            yield Input(placeholder="Leave empty for default size", id="new_display_spec")
            yield Checkbox("Flex display (resizable)", value=False, id="flex_display")
            yield Checkbox("No system decorations", value=False, id="no_vd_decorations")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Launch", id="launch", variant="primary")
                yield Button("Cancel", id="cancel", variant="default")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "cancel":
                self.dismiss(None)
            elif event.button.id == "launch":
                package = self.query_one("#package", Input).value.strip()
                if not package:
                    self.app.notify("Package name is required.", severity="error")
                    return
                if not is_valid_package_name(package):
                    self.app.notify("Package name must look like com.example.app.", severity="error")
                    return
                mode_val = _select_str(self.query_one("#mode", Select)) or "1"
                if mode_val == "3":
                    self.dismiss(["__ADB_START_APP__", package])
                    return
                args: list[str] = [f"--start-app={package}"]
                if mode_val == "2":
                    display_spec = self.query_one("#new_display_spec", Input).value.strip()
                    if display_spec:
                        if not is_valid_new_display(display_spec):
                            self.app.notify(
                                "Virtual display must look like 1920x1080 or 1920x1080/160.", severity="error"
                            )
                            return
                        args.append(f"--new-display={display_spec}")
                    else:
                        args.append("--new-display")
                    if self.query_one("#flex_display", Checkbox).value:
                        args.append("--flex-display")
                    if self.query_one("#no_vd_decorations", Checkbox).value:
                        args.append("--no-vd-system-decorations")
                if self.query_one("#keep_active", Checkbox).value:
                    args.append("--keep-active")
                self.dismiss(args)

    class DiscoverListScreen(ModalScreen[tuple[ScrcpyManager, str, str, str] | None]):
        """Modal screen to select a discovered wireless device."""

        def __init__(self, manager: ScrcpyManager, items: list[tuple[str, str, str, str]]) -> None:
            self.manager = manager
            self.items = items
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static("Discovered Devices", classes="dialog-title")
            table: DataTable = DataTable(id="discover-table")
            table.add_columns("#", "Name", "Address", "Type", "Source")
            table.cursor_type = "row"
            table.zebra_stripes = True
            type_labels = {
                "_adb-tls-pairing._tcp": "Pairing",
                "_adb-tls-connect._tcp": "Connect",
                "_adb._tcp": "Legacy",
            }
            for i, (name, ipport, source, service_type) in enumerate(self.items, 1):
                type_label = type_labels.get(service_type, service_type)
                table.add_row(str(i), name, ipport, type_label, source)
            yield table
            with Horizontal(classes="dialog-buttons"):
                yield Button("Pair / Connect", id="connect", variant="primary")
                yield Button("Cancel", id="cancel", variant="default")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "cancel":
                self.dismiss(None)
            elif event.button.id == "connect":
                table = self.query_one("#discover-table", DataTable)
                row = _selected_row_index(table, len(self.items))
                if row is None:
                    self.app.notify("Select a device to connect.", severity="error")
                    return
                name, ipport, _source, service_type = self.items[row]
                self.dismiss((self.manager, ipport, name, service_type))

    class ProfileListScreen(ModalScreen[None]):
        """Screen to manage profiles (list, add, edit, delete)."""

        def __init__(self, manager: ScrcpyManager) -> None:
            self.manager = manager
            super().__init__()

        def compose(self) -> ComposeResult:
            yield Static("Profile Manager", classes="dialog-title")
            table: DataTable = DataTable(id="profile-table")
            table.add_columns("#", "Name", "IP", "Serial", "Quality", "Mode", "Video", "Audio", "Fit")
            table.cursor_type = "row"
            table.zebra_stripes = True
            yield table
            with Horizontal(classes="dialog-buttons"):
                yield Button("Add", id="add", variant="primary")
                yield Button("Edit", id="edit", variant="warning")
                yield Button("Delete", id="delete", variant="error")
                yield Button("Close", id="close", variant="default")

        def on_mount(self) -> None:
            self._refresh()

        def _refresh(self) -> None:
            table = self.query_one("#profile-table", DataTable)
            table.clear()
            profiles = self.manager.list_profiles()
            for i, p in enumerate(profiles, 1):
                table.add_row(
                    str(i),
                    p["nickname"],
                    p.get("ip", ""),
                    p.get("serial", ""),
                    p["quality"],
                    p.get("mode", "mirror"),
                    p.get("video_codec") or "default",
                    p.get("audio_codec") or "default",
                    p.get("render_fit", ""),
                )

        def on_button_pressed(self, event: Button.Pressed) -> None:
            bid = event.button.id
            if bid == "close":
                self.dismiss()
            elif bid == "add":
                self.app.push_screen(ProfileEditScreen(), self._on_profile_saved)
            elif bid == "edit":
                table = self.query_one("#profile-table", DataTable)
                profiles = self.manager.list_profiles()
                row = _selected_row_index(table, len(profiles))
                if row is None:
                    self.app.notify("Select a profile to edit.", severity="error")
                    return
                self.app.push_screen(ProfileEditScreen(profiles[row]), self._on_profile_saved)
            elif bid == "delete":
                table = self.query_one("#profile-table", DataTable)
                profiles = self.manager.list_profiles()
                row = _selected_row_index(table, len(profiles))
                if row is None:
                    self.app.notify("Select a profile to delete.", severity="error")
                    return
                target = profiles[row]
                self.app.push_screen(
                    ConfirmScreen(f"Delete profile '{target['name']}'?", "Delete"),
                    lambda confirmed: self._on_delete(confirmed, target["name"]),
                )

        def _on_profile_saved(self, result: dict[str, str] | None) -> None:
            if result is None:
                return
            try:
                name = result.pop("name")
                self.manager.save_profile(name, **result)
                self.app.notify(f"Profile '{name}' saved")
                self._refresh()
            except Exception as exc:
                self.app.push_screen(MessageScreen(str(exc), "Save Error"))

        def _on_delete(self, confirmed: bool | None, name: str) -> None:
            if confirmed:
                self.manager.delete_profile(name)
                self.app.notify(f"Deleted '{name}'")
                self._refresh()
