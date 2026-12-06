import { existsSync } from "node:fs";
import { dirname, resolve } from "node:path";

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

export const LINUX_LAB_PACKAGE = "com.android.virtualization.terminal";
export const TERMUX_X11_PACKAGE = "com.termux.x11";
export const DEFAULT_AGENT_TIMEOUT_MS = 20_000;

export interface BuildCommandResult {
  profile: string;
  connection: string;
  connection_type: string;
  args: string[];
  command: string[];
  command_text: string;
}

export interface RunAgentOptions {
  timeoutMs?: number;
}

export interface LaunchResult {
  status: string;
  pid?: number;
  exit_code?: number;
  output?: string;
  serial?: string;
  package?: string;
  args?: string[];
}

export interface ConnectResult {
  success: boolean;
  message: string;
  serial: string | null;
  output?: string;
}

export function resolveRepoRoot(): string {
  const candidates: string[] = [];
  const envRoot = process.env.SCRCTRL_ROOT?.trim();
  if (envRoot) {
    candidates.push(resolve(envRoot));
  }
  const cwd = process.cwd();
  candidates.push(cwd, resolve(cwd, ".."), resolve(cwd, "..", ".."));
  const execDir = dirname(process.execPath);
  candidates.push(execDir, resolve(execDir, ".."), resolve(execDir, "..", ".."));
  if (!import.meta.dir.startsWith("$bunfs")) {
    candidates.push(resolve(import.meta.dir, "..", ".."));
  }
  for (const dir of candidates) {
    if (existsSync(resolve(dir, "scrcpy_cli.py"))) {
      return dir;
    }
  }
  return resolve(import.meta.dir, "..", "..");
}

const REPO_ROOT = resolveRepoRoot();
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

export function formatBridgeError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  const compact = raw.replace(/\s+/g, " ").trim();
  return compact.length > 220 ? `${compact.slice(0, 217)}...` : compact;
}

function formatAgentErrorDetail(raw: string, exitCode: number): string {
  const trimmed = raw.trim();
  if (!trimmed) {
    return `exit code ${exitCode}`;
  }
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (typeof parsed === "object" && parsed !== null && "error" in parsed && typeof parsed.error === "string") {
      return parsed.error.trim() || `exit code ${exitCode}`;
    }
  } catch {
    // Non-JSON stderr/stdout; fall through to text formatting
  }
  if (trimmed.includes("Traceback (most recent call last):")) {
    const lines = trimmed
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
    const lastLine = lines[lines.length - 1];
    if (lastLine) {
      return lastLine;
    }
  }
  const singleLine = trimmed.replace(/\s+/g, " ");
  return singleLine.length > 220 ? `${singleLine.slice(0, 217)}...` : singleLine;
}

export async function runAgentJson<T>(agentArgs: string[], options?: RunAgentOptions): Promise<T> {
  const subcommand = agentArgs[0] ?? "command";
  const timeoutMs = options?.timeoutMs ?? DEFAULT_AGENT_TIMEOUT_MS;
  const cmd = [...resolvePythonCommand(), CLI_PATH, "agent", ...agentArgs, "--json"];
  const proc = Bun.spawn(cmd, {
    cwd: REPO_ROOT,
    stdout: "pipe",
    stderr: "pipe",
  });

  let timer: ReturnType<typeof setTimeout> | undefined;

  const timeoutPromise = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => {
      try {
        proc.kill();
      } catch {
        // Ignore if process already exited
      }
      reject(new Error(`scrctrl agent ${subcommand} timed out after ${timeoutMs}ms`));
    }, timeoutMs);
  });

  try {
    const [stdout, stderr, exitCode] = await Promise.race([
      Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
        proc.exited,
      ]),
      timeoutPromise,
    ]);

    if (exitCode !== 0) {
      const detail = formatAgentErrorDetail(stderr || stdout, exitCode);
      throw new Error(`scrctrl agent ${subcommand} failed: ${detail}`);
    }

    const trimmed = stdout.trim();
    if (!trimmed) {
      throw new Error(`scrctrl agent ${subcommand} returned empty output`);
    }
    try {
      return JSON.parse(trimmed) as T;
    } catch {
      throw new Error(`scrctrl agent ${subcommand} returned invalid JSON`);
    }
  } finally {
    if (timer !== undefined) {
      clearTimeout(timer);
    }
  }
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

export async function launchProfile(
  profileName: string,
  options: { quality?: string; extra?: string[] } = {},
): Promise<LaunchResult> {
  const args = ["launch-profile", profileName];
  if (options.quality) {
    args.push("--quality", options.quality);
  }
  for (const flag of options.extra ?? []) {
    args.push("--extra", flag);
  }
  return runAgentJson<LaunchResult>(args);
}

export async function pairWireless(ipport: string, pairingCode: string): Promise<{ success: boolean; message: string }> {
  return runAgentJson<{ success: boolean; message: string }>(["pair-wireless", ipport, pairingCode, "--confirm"]);
}

export async function launchApp(
  serial: string,
  pkg: string,
  mode: "mirror" | "virtual" | "app_only" = "virtual",
): Promise<LaunchResult> {
  const args = ["launch-app", serial, pkg, "--mode", mode];
  if (mode === "virtual") {
    args.push("--flex-display");
  }
  return runAgentJson<LaunchResult>(args);
}

export async function forwardPort(
  profileOrSerial: string,
  localPort: number,
  remotePort: number,
): Promise<{ success: boolean; local: string; remote: string; message: string }> {
  return runAgentJson<{ success: boolean; local: string; remote: string; message: string }>([
    "forward-port",
    profileOrSerial,
    String(localPort),
    String(remotePort),
  ]);
}

export async function shutdownAdb(): Promise<{ exit_code: number; output?: string }> {
  return runAgentJson<{ exit_code: number; output?: string }>(["shutdown-adb", "--confirm"]);
}

export async function startMirror(profileOrSerial: string): Promise<LaunchResult> {
  return runAgentJson<LaunchResult>(["start-mirror", profileOrSerial]);
}

export async function quickLaunch(): Promise<LaunchResult> {
  return runAgentJson<LaunchResult>(["quick-launch"]);
}

export async function buildCommand(profileName: string): Promise<BuildCommandResult> {
  return runAgentJson<BuildCommandResult>(["build-command", profileName]);
}

export async function launchLinuxLab(profileOrSerial: string, pkg?: string): Promise<LaunchResult> {
  const args = ["linux-lab", profileOrSerial];
  const trimmedPkg = pkg?.trim();
  if (trimmedPkg) {
    args.push("--package", trimmedPkg);
  }
  return runAgentJson<LaunchResult>(args);
}
