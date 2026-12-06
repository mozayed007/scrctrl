import { describe, expect, test } from "bun:test";
import { getDoctor, getProfiles, getScrcpyVersion, getShortcuts } from "./bridge.js";

describe("ScrCtrl OpenTUI Python bridge", () => {
  test("reads saved profiles from scrcpy_cli agent", async () => {
    const profiles = await getProfiles();
    expect(Array.isArray(profiles)).toBe(true);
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
    expect(Array.isArray(doctor.checks)).toBe(true);
    expect(doctor.checks.length).toBeGreaterThan(0);
  });
});
