import { resolve } from "node:path";

export interface ConnectedDevice {
  serial: string;
  state: string;
  kind: "USB" | "WIRELESS" | string;
  model: string;
  android: string;
  nickname: string;
}

export interface DeviceProfile {
  name: string;
  nickname: string;
  ip: string;
  serial: string;
  quality: string;
  mode: string;
  video_codec: string;
  audio_codec: string;
  render_fit: string;
  window_aspect_ratio_lock: string;
  [key: string]: string;
}

export interface DiscoveredWirelessDevice {
  name: string;
  ipport: string;
  source: string;
  service_type: string;
}

export interface ShortcutEntry {
  category: string;
  action: string;
  shortcuts: string[];
  notes?: string;
}

export interface DoctorCheck {
  name: string;
  ok: boolean;
  path?: string;
  count?: number;
  tool_count?: number;
  error?: string;
}

export interface DoctorResult {
  ok: boolean;
  checks: DoctorCheck[];
}

export interface LaunchResult {
  status: string;
  pid?: number;
  exit_code?: number;
  output?: string;
}

export interface ConnectResult {
  success: boolean;
  message: string;
  serial: string | null;
  output?: string;
}

const REPO_ROOT = resolve(import.meta.dir, "..", "..");
const CLI_PATH = resolve(REPO_ROOT, "scrcpy_cli.py");

let cachedPythonCmd: string[] | null = null;

function resolvePythonCommand(): string[] {
  if (cachedPythonCmd) {
    return cachedPythonCmd;
  }
  const envPython = process.env.SCRCTRL_PYTHON?.trim();
  if (envPython) {
    cachedPythonCmd = [envPython];
    return cachedPythonCmd;
  }
  if (process.platform === "win32" && Bun.which("py")) {
    cachedPythonCmd = ["py"];
    return cachedPythonCmd;
  }
  if (Bun.which("python3")) {
    cachedPythonCmd = ["python3"];
    return cachedPythonCmd;
  }
  if (Bun.which("python")) {
    cachedPythonCmd = ["python"];
    return cachedPythonCmd;
  }
  cachedPythonCmd = [process.platform === "win32" ? "py" : "python3"];
  return cachedPythonCmd;
}

export async function runAgentJson<T>(agentArgs: string[]): Promise<T> {
  const cmd = [...resolvePythonCommand(), CLI_PATH, "agent", ...agentArgs, "--json"];
  const proc = Bun.spawn(cmd, {
    cwd: REPO_ROOT,
    stdout: "pipe",
    stderr: "pipe",
  });

  const [stdout, stderr, exitCode] = await Promise.all([
    new Response(proc.stdout).text(),
    new Response(proc.stderr).text(),
    proc.exited,
  ]);

  if (exitCode !== 0) {
    const detail = (stderr || stdout).trim() || `exit code ${exitCode}`;
    throw new Error(`scrctrl agent ${agentArgs[0] ?? ""} failed: ${detail}`);
  }

  const trimmed = stdout.trim();
  if (!trimmed) {
    throw new Error(`scrctrl agent ${agentArgs[0] ?? ""} returned empty output`);
  }
  return JSON.parse(trimmed) as T;
}

export async function getDevices(): Promise<ConnectedDevice[]> {
  const res = await runAgentJson<{ devices: ConnectedDevice[] }>(["devices"]);
  return res.devices ?? [];
}

export async function getProfiles(): Promise<DeviceProfile[]> {
  const res = await runAgentJson<{ profiles: DeviceProfile[] }>(["profiles"]);
  return res.profiles ?? [];
}

export async function getScrcpyVersion(): Promise<string> {
  const res = await runAgentJson<{ scrcpy: { version: string } }>(["scrcpy-version"]);
  return res.scrcpy?.version ?? "unknown";
}

export async function getDoctor(): Promise<DoctorResult> {
  return runAgentJson<DoctorResult>(["doctor"]);
}

export async function getShortcuts(): Promise<ShortcutEntry[]> {
  const res = await runAgentJson<{ shortcuts: ShortcutEntry[] }>(["scrcpy-shortcuts"]);
  return res.shortcuts ?? [];
}

export async function discoverWireless(): Promise<DiscoveredWirelessDevice[]> {
  const res = await runAgentJson<{ devices: DiscoveredWirelessDevice[] }>(["discover-wireless"]);
  return res.devices ?? [];
}

export async function connectWireless(ipport: string): Promise<ConnectResult> {
  return runAgentJson<ConnectResult>(["connect-wireless", ipport]);
}

export async function launchProfile(profileName: string): Promise<LaunchResult> {
  return runAgentJson<LaunchResult>(["launch-profile", profileName]);
}

export async function startMirror(profileOrSerial: string): Promise<LaunchResult> {
  return runAgentJson<LaunchResult>(["start-mirror", profileOrSerial]);
}

export async function quickLaunch(): Promise<LaunchResult> {
  return runAgentJson<LaunchResult>(["quick-launch"]);
}

export async function launchLinuxLab(profileOrSerial: string): Promise<LaunchResult> {
  return runAgentJson<LaunchResult>(["linux-lab", profileOrSerial]);
}
