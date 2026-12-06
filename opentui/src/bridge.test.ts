import { describe, expect, test } from "bun:test";
import {
  LINUX_LAB_PACKAGE,
  TERMUX_X11_PACKAGE,
  buildCommand,
  formatBridgeError,
  getDevices,
  getDoctor,
  getProfiles,
  getScrcpyVersion,
  getShortcuts,
} from "./bridge.js";

describe("ScrCtrl OpenTUI Python bridge", () => {
  test("reads connected devices from scrcpy_cli agent", async () => {
    const devices = await getDevices();
    expect(Array.isArray(devices)).toBe(true);
    for (const device of devices) {
      expect(typeof device.serial).toBe("string");
      expect(typeof device.state).toBe("string");
      expect(typeof device.kind).toBe("string");
    }
  });

  test("reads saved profiles from scrcpy_cli agent", async () => {
    const profiles = await getProfiles();
    expect(Array.isArray(profiles)).toBe(true);
    for (const profile of profiles) {
      expect(typeof profile.name).toBe("string");
      expect(typeof profile.nickname).toBe("string");
    }
  });

  test("reads scrcpy shortcuts catalog", async () => {
    const shortcuts = await getShortcuts();
    expect(shortcuts.length).toBeGreaterThan(5);
    expect(shortcuts.some((s) => s.shortcuts.includes("MOD+q"))).toBe(true);
  });

  test("reads bundled scrcpy version", async () => {
    const version = await getScrcpyVersion();
    expect(typeof version).toBe("string");
    expect(version.length).toBeGreaterThan(0);
  });

  test("runs agent doctor", async () => {
    const doctor = await getDoctor();
    expect(typeof doctor.ok).toBe("boolean");
    expect(Array.isArray(doctor.checks)).toBe(true);
    expect(doctor.checks.length).toBeGreaterThan(0);
  });

  test("builds scrcpy command for an existing profile (skips if none saved)", async () => {
    const profiles = await getProfiles();
    const first = profiles[0];
    if (!first) {
      return;
    }
    const built = await buildCommand(first.name);
    expect(built.profile).toBe(first.name);
    expect(Array.isArray(built.args)).toBe(true);
    expect(Array.isArray(built.command)).toBe(true);
    expect(built.command.length).toBeGreaterThan(0);
    expect(typeof built.command_text).toBe("string");
    expect(built.command_text.length).toBeGreaterThan(0);
  });

  test("formats clean errors when buildCommand fails for unknown profile", async () => {
    await expect(buildCommand("__scrctrl_missing_profile__")).rejects.toThrow(/not found/i);
  });

  test("exports expected Linux Lab package identifiers and formats errors cleanly", () => {
    expect(LINUX_LAB_PACKAGE).toBe("com.android.virtualization.terminal");
    expect(TERMUX_X11_PACKAGE).toBe("com.termux.x11");
    expect(formatBridgeError(new Error("line1\n  line2\tline3"))).toBe("line1 line2 line3");
    const longMsg = "x".repeat(300);
    const formatted = formatBridgeError(longMsg);
    expect(formatted.length).toBe(220);
    expect(formatted.endsWith("...")).toBe(true);
  });
});
