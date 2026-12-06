import {
  BoxRenderable,
  SelectRenderable,
  SelectRenderableEvents,
  TextRenderable,
  createCliRenderer,
  type KeyEvent,
  type SelectOption,
} from "@opentui/core";

import {
  LINUX_LAB_PACKAGE,
  TERMUX_X11_PACKAGE,
  buildCommand,
  connectWireless,
  discoverWireless,
  formatBridgeError,
  getDevices,
  getDoctor,
  getProfiles,
  getScrcpyVersion,
  getShortcuts,
  launchLinuxLab,
  launchProfile,
  quickLaunch,
  startMirror,
  type BuildCommandResult,
  type ConnectedDevice,
  type DeviceProfile,
  type DiscoveredWirelessDevice,
} from "./bridge.js";

const AUTO_REFRESH_MS = 5_000;

const COLORS = {
  bg: "#0f1117",
  panelBg: "#161b22",
  accent: "#58a6ff",
  accentDim: "#30363d",
  text: "#e6edf3",
  muted: "#8b949e",
  hint: "#79c0ff",
  selectedBg: "#1f6feb",
  selectedText: "#ffffff",
  ok: "#3fb950",
  warn: "#d29922",
  err: "#f85149",
};

type PaneId = "devices" | "profiles";

function formatDeviceOption(device: ConnectedDevice): SelectOption {
  const label = device.nickname || device.model || device.serial;
  const tag = device.kind === "WIRELESS" ? "WIFI" : "USB";
  return {
    name: `[${tag}] ${label}`,
    description: `${device.serial}${device.android ? ` · Android ${device.android}` : ""}`,
    value: device,
  };
}

function formatProfileOption(profile: DeviceProfile): SelectOption {
  const codec = profile.video_codec || "default";
  const target = profile.ip || profile.serial || "manual";
  return {
    name: `${profile.nickname} (${profile.name})`,
    description: `${profile.quality} · ${profile.mode} · ${codec} · ${target}`,
    value: profile,
  };
}

function formatDiscoveredOption(device: DiscoveredWirelessDevice): SelectOption {
  const kind =
    device.service_type === "_adb-tls-pairing._tcp"
      ? "Pairing"
      : device.service_type === "_adb-tls-connect._tcp"
        ? "Connect"
        : "Legacy";
  return {
    name: `${device.name} [${kind}]`,
    description: `${device.ipport} (${device.source})`,
    value: device,
  };
}

function formatCommandPreview(profile: DeviceProfile, result: BuildCommandResult): string {
  const connectionLabel = result.connection || "(auto-detect at launch)";
  const lines = [
    `Profile:     ${profile.nickname} (${result.profile})`,
    `Connection:  ${connectionLabel} [${result.connection_type}]`,
    "",
    "Command:",
    result.command_text,
    "",
    `Arguments (${result.args.length}):`,
    ...result.args.map((arg) => `  ${arg}`),
  ];
  return lines.join("\n");
}

function getSelectedValue<T>(select: SelectRenderable): T | null {
  const opt = select.getSelectedOption();
  if (!opt || opt.value === null || opt.value === undefined) {
    return null;
  }
  return opt.value as T;
}

async function main(): Promise<void> {
  const renderer = await createCliRenderer({
    exitOnCtrlC: false,
    targetFps: 30,
    backgroundColor: COLORS.bg,
  });

  let activePane: PaneId = "devices";
  let overlayOpen = false;
  let refreshInFlight = false;
  let shuttingDown = false;
  let hasSyncedOnce = false;
  let devices: ConnectedDevice[] = [];
  let profiles: DeviceProfile[] = [];

  const rootBox = new BoxRenderable(renderer, {
    id: "root",
    width: "100%",
    height: "100%",
    flexDirection: "column",
    backgroundColor: COLORS.bg,
    padding: 1,
    gap: 1,
  });

  const headerBox = new BoxRenderable(renderer, {
    id: "header",
    width: "100%",
    height: 3,
    border: true,
    borderStyle: "rounded",
    borderColor: COLORS.accent,
    backgroundColor: COLORS.panelBg,
    paddingX: 1,
    justifyContent: "space-between",
    flexDirection: "row",
  });

  const titleText = new TextRenderable(renderer, {
    id: "title",
    content: "ScrCtrl · OpenTUI (Zig + Bun)",
    fg: COLORS.accent,
  });

  const metaText = new TextRenderable(renderer, {
    id: "meta",
    content: "Loading scrcpy...",
    fg: COLORS.muted,
  });

  headerBox.add(titleText);
  headerBox.add(metaText);

  const panesRow = new BoxRenderable(renderer, {
    id: "panes",
    width: "100%",
    flexGrow: 1,
    flexDirection: "row",
    gap: 1,
  });

  const devicesBox = new BoxRenderable(renderer, {
    id: "devices-panel",
    width: "50%",
    height: "100%",
    border: true,
    borderStyle: "rounded",
    borderColor: COLORS.accent,
    title: " Connected Devices (0) ",
    titleColor: COLORS.accent,
    backgroundColor: COLORS.panelBg,
    padding: 1,
    flexDirection: "column",
  });

  const devicesSelect = new SelectRenderable(renderer, {
    id: "devices-select",
    width: "100%",
    flexGrow: 1,
    backgroundColor: COLORS.panelBg,
    textColor: COLORS.text,
    selectedBackgroundColor: COLORS.selectedBg,
    selectedTextColor: COLORS.selectedText,
    descriptionColor: COLORS.muted,
    selectedDescriptionColor: COLORS.text,
    showScrollIndicator: true,
    wrapSelection: true,
    options: [{ name: "Scanning ADB devices...", description: "Press R to refresh", value: null }],
  });
  devicesBox.add(devicesSelect);

  const profilesBox = new BoxRenderable(renderer, {
    id: "profiles-panel",
    width: "50%",
    height: "100%",
    border: true,
    borderStyle: "rounded",
    borderColor: COLORS.accentDim,
    title: " Saved Profiles (0) ",
    titleColor: COLORS.muted,
    backgroundColor: COLORS.panelBg,
    padding: 1,
    flexDirection: "column",
  });

  const profilesSelect = new SelectRenderable(renderer, {
    id: "profiles-select",
    width: "100%",
    flexGrow: 1,
    backgroundColor: COLORS.panelBg,
    textColor: COLORS.text,
    selectedBackgroundColor: COLORS.selectedBg,
    selectedTextColor: COLORS.selectedText,
    descriptionColor: COLORS.muted,
    selectedDescriptionColor: COLORS.text,
    showScrollIndicator: true,
    wrapSelection: true,
    options: [{ name: "Loading profiles...", description: "config/devices.ini", value: null }],
  });
  profilesBox.add(profilesSelect);

  panesRow.add(devicesBox);
  panesRow.add(profilesBox);

  const footerBox = new BoxRenderable(renderer, {
    id: "footer",
    width: "100%",
    height: 4,
    border: true,
    borderStyle: "rounded",
    borderColor: COLORS.accentDim,
    backgroundColor: COLORS.panelBg,
    paddingX: 1,
    flexDirection: "column",
  });

  const statusText = new TextRenderable(renderer, {
    id: "status",
    content: "Ready.",
    fg: COLORS.ok,
  });

  const keysText = new TextRenderable(renderer, {
    id: "keys",
    content:
      "[Tab] Pane  [Enter] Launch  [T] Linux Lab  [X] Termux:X11  [C] Command  [F] WiFi  [L] Quick  [R] Sync  [D] Doctor  [H] Help  [Q] Quit",
    fg: COLORS.hint,
  });

  footerBox.add(statusText);
  footerBox.add(keysText);

  rootBox.add(headerBox);
  rootBox.add(panesRow);
  rootBox.add(footerBox);
  renderer.root.add(rootBox);

  const overlayBox = new BoxRenderable(renderer, {
    id: "overlay",
    position: "absolute",
    left: "10%",
    top: "12%",
    width: "80%",
    height: "76%",
    border: true,
    borderStyle: "double",
    borderColor: COLORS.accent,
    backgroundColor: COLORS.panelBg,
    title: " Info (Esc to close) ",
    titleColor: COLORS.accent,
    padding: 1,
    flexDirection: "column",
    visible: false,
    zIndex: 50,
  });

  const overlayBody = new TextRenderable(renderer, {
    id: "overlay-body",
    content: "",
    fg: COLORS.text,
  });

  const overlaySelect = new SelectRenderable(renderer, {
    id: "overlay-select",
    width: "100%",
    flexGrow: 1,
    backgroundColor: COLORS.panelBg,
    textColor: COLORS.text,
    selectedBackgroundColor: COLORS.selectedBg,
    selectedTextColor: COLORS.selectedText,
    descriptionColor: COLORS.muted,
    selectedDescriptionColor: COLORS.text,
    showScrollIndicator: true,
    visible: false,
    options: [],
  });

  overlayBox.add(overlayBody);
  overlayBox.add(overlaySelect);
  renderer.root.add(overlayBox);

  function setStatus(message: string, color: string = COLORS.ok): void {
    statusText.content = message;
    statusText.fg = color;
  }

  function applyFocus(): void {
    if (overlayOpen) {
      if (overlaySelect.visible) {
        overlaySelect.focus();
      }
      return;
    }
    if (activePane === "devices") {
      devicesBox.borderColor = COLORS.accent;
      devicesBox.titleColor = COLORS.accent;
      profilesBox.borderColor = COLORS.accentDim;
      profilesBox.titleColor = COLORS.muted;
      devicesSelect.focus();
    } else {
      profilesBox.borderColor = COLORS.accent;
      profilesBox.titleColor = COLORS.accent;
      devicesBox.borderColor = COLORS.accentDim;
      devicesBox.titleColor = COLORS.muted;
      profilesSelect.focus();
    }
  }

  function closeOverlay(): void {
    overlayOpen = false;
    overlayBox.visible = false;
    overlaySelect.visible = false;
    applyFocus();
  }

  function openTextOverlay(title: string, body: string): void {
    overlayOpen = true;
    overlayBox.title = ` ${title} (Esc to close) `;
    overlayBody.content = body;
    overlayBody.visible = true;
    overlaySelect.visible = false;
    overlayBox.visible = true;
  }

  function openDiscoverOverlay(found: DiscoveredWirelessDevice[]): void {
    overlayOpen = true;
    overlayBox.title = ` Wireless Discovery (${found.length}) · Enter to connect · Esc to close `;
    overlayBody.visible = false;
    overlaySelect.options = found.map(formatDiscoveredOption);
    overlaySelect.visible = true;
    overlayBox.visible = true;
    overlaySelect.focus();
  }

  let autoRefreshTimer: ReturnType<typeof setInterval> | null = null;

  function shutdown(exitCode: number = 0): void {
    if (shuttingDown) {
      return;
    }
    shuttingDown = true;
    if (autoRefreshTimer !== null) {
      clearInterval(autoRefreshTimer);
      autoRefreshTimer = null;
    }
    try {
      renderer.destroy();
    } catch {
      // Ignore renderer teardown errors during exit
    }
    process.exit(exitCode);
  }

  process.on("SIGINT", () => shutdown(0));
  process.on("SIGTERM", () => shutdown(0));

  async function refreshAll(options: { silent?: boolean } = {}): Promise<void> {
    const silent = options.silent ?? false;
    if (refreshInFlight || shuttingDown) {
      return;
    }
    refreshInFlight = true;
    const prevDeviceCount = devices.length;
    const prevDeviceSerial = getSelectedValue<ConnectedDevice>(devicesSelect)?.serial ?? null;
    const prevProfileName = getSelectedValue<DeviceProfile>(profilesSelect)?.name ?? null;

    if (!silent) {
      setStatus("Refreshing devices and profiles...", COLORS.warn);
    }
    try {
      const [nextDevices, nextProfiles, version] = await Promise.all([
        getDevices(),
        getProfiles(),
        getScrcpyVersion(),
      ]);
      if (shuttingDown) {
        return;
      }
      devices = nextDevices;
      profiles = nextProfiles;

      devicesBox.title = ` Connected Devices (${devices.length}) `;
      devicesSelect.options =
        devices.length > 0
          ? devices.map(formatDeviceOption)
          : [
              {
                name: "No ADB devices connected",
                description: "Plug in USB or press [F] to discover wireless devices (auto-sync 5s)",
                value: null,
              },
            ];
      if (prevDeviceSerial && devices.length > 0) {
        const idx = devices.findIndex((d) => d.serial === prevDeviceSerial);
        if (idx >= 0) {
          devicesSelect.setSelectedIndex(idx);
        }
      }

      profilesBox.title = ` Saved Profiles (${profiles.length}) `;
      profilesSelect.options =
        profiles.length > 0
          ? profiles.map(formatProfileOption)
          : [
              {
                name: "No saved profiles found",
                description: "Run 'py scrcpy_cli.py --add-profile' to add one to config/devices.ini",
                value: null,
              },
            ];
      if (prevProfileName && profiles.length > 0) {
        const idx = profiles.findIndex((p) => p.name === prevProfileName);
        if (idx >= 0) {
          profilesSelect.setSelectedIndex(idx);
        }
      }

      metaText.content = `scrcpy ${version} · ${devices.length} device(s) · ${profiles.length} profile(s) · auto 5s`;
      if (!silent || !hasSyncedOnce) {
        setStatus(`Synced (${devices.length} device(s), ${profiles.length} profile(s)).`, COLORS.ok);
      } else if (devices.length !== prevDeviceCount) {
        setStatus(
          `Auto-synced: ${devices.length} device(s) connected.`,
          devices.length > 0 ? COLORS.ok : COLORS.muted,
        );
      }
      hasSyncedOnce = true;
    } catch (err) {
      setStatus(`Refresh failed: ${formatBridgeError(err)}`, COLORS.err);
    } finally {
      refreshInFlight = false;
      if (!shuttingDown) {
        applyFocus();
      }
    }
  }

  function resolveLinuxTarget(): string | null {
    return activePane === "devices"
      ? (getSelectedValue<ConnectedDevice>(devicesSelect)?.serial ?? null)
      : (getSelectedValue<DeviceProfile>(profilesSelect)?.name ?? null);
  }

  function handleLaunchLinux(label: string, pkg: string): void {
    const target = resolveLinuxTarget();
    if (!target) {
      setStatus(`Select a device or profile first to launch ${label}.`, COLORS.warn);
      return;
    }
    setStatus(`Launching ${label} on ${target}...`, COLORS.warn);
    void launchLinuxLab(target, pkg)
      .then((res) => {
        setStatus(
          res.pid ? `${label} started on ${target} (pid ${res.pid}).` : `${label}: ${res.status}.`,
          COLORS.ok,
        );
      })
      .catch((err) => {
        setStatus(`${label} error: ${formatBridgeError(err)}`, COLORS.err);
      });
  }

  function resolvePreviewProfile(): DeviceProfile | null {
    if (activePane === "profiles") {
      return getSelectedValue<DeviceProfile>(profilesSelect);
    }
    const selectedDevice = getSelectedValue<ConnectedDevice>(devicesSelect);
    if (selectedDevice) {
      const matched = profiles.find(
        (p) =>
          (p.serial && p.serial === selectedDevice.serial) ||
          (selectedDevice.nickname && p.nickname === selectedDevice.nickname),
      );
      if (matched) {
        return matched;
      }
    }
    return null;
  }

  function handlePreviewCommand(): void {
    const profile = resolvePreviewProfile();
    if (!profile) {
      setStatus("Switch to Saved Profiles [Tab] and select a profile to preview its command.", COLORS.warn);
      return;
    }
    setStatus(`Building scrcpy command for '${profile.name}'...`, COLORS.warn);
    void buildCommand(profile.name)
      .then((res) => {
        openTextOverlay(`scrcpy Command: ${profile.nickname}`, formatCommandPreview(profile, res));
        setStatus(`Previewing command for '${profile.nickname}' (${res.args.length} args).`, COLORS.ok);
      })
      .catch((err) => {
        setStatus(`Command preview error: ${formatBridgeError(err)}`, COLORS.err);
      });
  }

  async function handleLaunchDevice(device: ConnectedDevice | null): Promise<void> {
    if (!device) {
      setStatus("No device selected.", COLORS.warn);
      return;
    }
    setStatus(`Starting mirror for ${device.serial}...`, COLORS.warn);
    try {
      const res = await startMirror(device.serial);
      setStatus(
        res.pid ? `Launched mirror for ${device.serial} (pid ${res.pid}).` : `Mirror status: ${res.status}.`,
        COLORS.ok,
      );
    } catch (err) {
      setStatus(`Launch error: ${formatBridgeError(err)}`, COLORS.err);
    }
  }

  async function handleLaunchProfile(profile: DeviceProfile | null): Promise<void> {
    if (!profile) {
      setStatus("No profile selected.", COLORS.warn);
      return;
    }
    setStatus(`Launching profile '${profile.nickname}'...`, COLORS.warn);
    try {
      const res = await launchProfile(profile.name);
      setStatus(
        res.pid ? `Launched '${profile.nickname}' (pid ${res.pid}).` : `Launch status: ${res.status}.`,
        COLORS.ok,
      );
    } catch (err) {
      setStatus(`Launch error: ${formatBridgeError(err)}`, COLORS.err);
    }
  }

  devicesSelect.on(SelectRenderableEvents.ITEM_SELECTED, (_idx: number, opt: SelectOption) => {
    void handleLaunchDevice((opt?.value as ConnectedDevice | null) ?? null);
  });

  profilesSelect.on(SelectRenderableEvents.ITEM_SELECTED, (_idx: number, opt: SelectOption) => {
    void handleLaunchProfile((opt?.value as DeviceProfile | null) ?? null);
  });

  overlaySelect.on(SelectRenderableEvents.ITEM_SELECTED, (_idx: number, opt: SelectOption) => {
    const picked = opt?.value as DiscoveredWirelessDevice | null;
    if (!picked) {
      return;
    }
    closeOverlay();
    if (picked.service_type === "_adb-tls-pairing._tcp") {
      setStatus(`Pairing required for ${picked.ipport}. Run: py scrcpy_cli.py agent pair-wireless ${picked.ipport} <CODE> --confirm`, COLORS.warn);
      return;
    }
    setStatus(`Connecting to ${picked.ipport}...`, COLORS.warn);
    void connectWireless(picked.ipport)
      .then((res) => {
        setStatus(res.success ? `Connected to ${res.serial ?? picked.ipport}.` : `Connect failed: ${res.message}`, res.success ? COLORS.ok : COLORS.err);
        return refreshAll();
      })
      .catch((err) => {
        setStatus(`Connect error: ${formatBridgeError(err)}`, COLORS.err);
      });
  });

  renderer.keyInput.on("keypress", (key: KeyEvent) => {
    if (key.ctrl && key.name === "c") {
      shutdown(0);
      return;
    }
    if (key.name === "escape" && overlayOpen) {
      closeOverlay();
      return;
    }
    if (key.name === "q" && !overlayOpen) {
      shutdown(0);
      return;
    }
    if (overlayOpen) {
      return;
    }
    if (key.name === "tab") {
      activePane = activePane === "devices" ? "profiles" : "devices";
      applyFocus();
      return;
    }
    if (key.name === "r") {
      void refreshAll();
      return;
    }
    if (key.name === "l") {
      setStatus("Quick launching last-used profile...", COLORS.warn);
      void quickLaunch()
        .then((res) => {
          setStatus(res.pid ? `Quick launch started (pid ${res.pid}).` : `Quick launch: ${res.status}.`, COLORS.ok);
        })
        .catch((err) => {
          setStatus(`Quick launch failed: ${formatBridgeError(err)}`, COLORS.err);
        });
      return;
    }
    if (key.name === "f") {
      setStatus("Scanning mDNS for wireless-debuggable devices...", COLORS.warn);
      void discoverWireless()
        .then((found) => {
          if (found.length === 0) {
            setStatus("No wireless-debuggable devices advertised via mDNS.", COLORS.warn);
            return;
          }
          openDiscoverOverlay(found);
        })
        .catch((err) => {
          setStatus(`Discovery error: ${formatBridgeError(err)}`, COLORS.err);
        });
      return;
    }
    if (key.name === "d") {
      setStatus("Running agent doctor...", COLORS.warn);
      void getDoctor()
        .then((doc) => {
          const lines = doc.checks.map((c) => `${c.ok ? "[OK]" : "[FAIL]"} ${c.name}${c.error ? ` - ${c.error}` : ""}`);
          openTextOverlay(`Doctor (${doc.ok ? "ALL OK" : "ISSUES"})`, lines.join("\n"));
          setStatus(`Doctor finished (${doc.ok ? "ok" : "issues"}).`, doc.ok ? COLORS.ok : COLORS.warn);
        })
        .catch((err) => {
          setStatus(`Doctor error: ${formatBridgeError(err)}`, COLORS.err);
        });
      return;
    }
    if (key.name === "t") {
      handleLaunchLinux("Linux Lab", LINUX_LAB_PACKAGE);
      return;
    }
    if (key.name === "x") {
      handleLaunchLinux("Termux:X11", TERMUX_X11_PACKAGE);
      return;
    }
    if (key.name === "c") {
      handlePreviewCommand();
      return;
    }
    if (key.name === "h") {
      void getShortcuts()
        .then((list) => {
          const lines = list.slice(0, 22).map((s) => `${s.shortcuts.join(", ").padEnd(20)} ${s.action}`);
          openTextOverlay("scrcpy Keyboard Shortcuts", lines.join("\n"));
        })
        .catch((err) => {
          setStatus(`Shortcuts error: ${formatBridgeError(err)}`, COLORS.err);
        });
    }
  });

  applyFocus();
  await refreshAll();

  autoRefreshTimer = setInterval(() => {
    if (!overlayOpen && !refreshInFlight && !shuttingDown) {
      void refreshAll({ silent: true });
    }
  }, AUTO_REFRESH_MS);
}

main().catch((err) => {
  console.error("OpenTUI startup failed:", err);
  process.exit(1);
});
