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
  connectWireless,
  discoverWireless,
  getDevices,
  getDoctor,
  getProfiles,
  getScrcpyVersion,
  getShortcuts,
  launchLinuxLab,
  launchProfile,
  quickLaunch,
  startMirror,
  type ConnectedDevice,
  type DeviceProfile,
  type DiscoveredWirelessDevice,
} from "./bridge.js";

const COLORS = {
  bg: "#0f1117",
  panelBg: "#161b22",
  accent: "#58a6ff",
  accentDim: "#30363d",
  text: "#e6edf3",
  muted: "#8b949e",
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

async function main(): Promise<void> {
  const renderer = await createCliRenderer({
    exitOnCtrlC: true,
    targetFps: 30,
    backgroundColor: COLORS.bg,
  });

  let activePane: PaneId = "devices";
  let overlayOpen = false;
  let busy = false;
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
      "[Tab] Pane  [Enter] Launch  [T] Linux Lab  [R] Refresh  [F] Discover WiFi  [L] Quick  [D] Doctor  [H] Help  [Q] Quit",
    fg: COLORS.muted,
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

  async function refreshAll(): Promise<void> {
    if (busy) {
      return;
    }
    busy = true;
    setStatus("Refreshing devices and profiles...", COLORS.warn);
    try {
      const [nextDevices, nextProfiles, version] = await Promise.all([
        getDevices(),
        getProfiles(),
        getScrcpyVersion(),
      ]);
      devices = nextDevices;
      profiles = nextProfiles;

      devicesBox.title = ` Connected Devices (${devices.length}) `;
      devicesSelect.options =
        devices.length > 0
          ? devices.map(formatDeviceOption)
          : [{ name: "No devices connected", description: "Connect via USB or press [F] for WiFi discovery", value: null }];

      profilesBox.title = ` Saved Profiles (${profiles.length}) `;
      profilesSelect.options =
        profiles.length > 0
          ? profiles.map(formatProfileOption)
          : [{ name: "No saved profiles", description: "Create one with scrcpy_cli.py", value: null }];

      metaText.content = `scrcpy ${version} · ${devices.length} device(s) · ${profiles.length} profile(s)`;
      setStatus(`Synced (${devices.length} device(s), ${profiles.length} profile(s)).`, COLORS.ok);
    } catch (err) {
      setStatus(`Refresh failed: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
    } finally {
      busy = false;
      applyFocus();
    }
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
      setStatus(`Launch error: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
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
      setStatus(`Launch error: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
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
        setStatus(`Connect error: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
      });
  });

  renderer.keyInput.on("keypress", (key: KeyEvent) => {
    if (key.name === "escape" && overlayOpen) {
      closeOverlay();
      return;
    }
    if (key.name === "q" && !overlayOpen) {
      renderer.destroy();
      process.exit(0);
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
          setStatus(`Quick launch failed: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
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
          setStatus(`Discovery error: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
        });
      return;
    }
    if (key.name === "d") {
      setStatus("Running agent doctor...", COLORS.warn);
      void getDoctor()
        .then((doc) => {
          const lines = doc.checks.map((c) => `${c.ok ? "[OK]" : "[FAIL]"} ${c.name}${c.error ? ` — ${c.error}` : ""}`);
          openTextOverlay(`Doctor (${doc.ok ? "ALL OK" : "ISSUES"})`, lines.join("\n"));
          setStatus(`Doctor finished (${doc.ok ? "ok" : "issues"}).`, doc.ok ? COLORS.ok : COLORS.warn);
        })
        .catch((err) => {
          setStatus(`Doctor error: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
        });
      return;
    }
    if (key.name === "t") {
      const target =
        activePane === "devices"
          ? ((devicesSelect.getSelectedOption()?.value as ConnectedDevice | null)?.serial ?? null)
          : ((profilesSelect.getSelectedOption()?.value as DeviceProfile | null)?.name ?? null);
      if (!target) {
        setStatus("Select a device or profile first to launch Linux Lab.", COLORS.warn);
        return;
      }
      setStatus(`Launching Linux Lab on ${target}...`, COLORS.warn);
      void launchLinuxLab(target)
        .then((res) => {
          setStatus(
            res.pid ? `Linux Lab started on ${target} (pid ${res.pid}).` : `Linux Lab: ${res.status}.`,
            COLORS.ok,
          );
        })
        .catch((err) => {
          setStatus(`Linux Lab error: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
        });
      return;
    }
    if (key.name === "h") {
      void getShortcuts()
        .then((list) => {
          const lines = list.slice(0, 22).map((s) => `${s.shortcuts.join(", ").padEnd(20)} ${s.action}`);
          openTextOverlay("scrcpy Keyboard Shortcuts", lines.join("\n"));
        })
        .catch((err) => {
          setStatus(`Shortcuts error: ${err instanceof Error ? err.message : String(err)}`, COLORS.err);
        });
    }
  });

  applyFocus();
  await refreshAll();
}

main().catch((err) => {
  console.error("OpenTUI startup failed:", err);
  process.exit(1);
});
