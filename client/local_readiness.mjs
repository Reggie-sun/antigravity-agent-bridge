#!/usr/bin/env node
import { createHash } from "node:crypto";
import { execFile } from "node:child_process";
import { accessSync, constants, readFileSync, statSync } from "node:fs";
import { homedir, userInfo } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const platforms = ["codex", "antigravity", "claude"];
const desktopApps = ["codex", "antigravity"];
const managedDir = path.dirname(fileURLToPath(import.meta.url));

const windowsDiscovery = String.raw`
$ProgressPreference = 'SilentlyContinue'
function Find-Cli($name) {
    $command = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($command) { $command.Source }
}
$storeCodex = $null
$appxFailed = $false
$packagePath = $null
try {
    $package = Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | Select-Object -First 1
    if ($package -and $package.InstallLocation) {
        $packagePath = $package.InstallLocation
        $candidate = Join-Path $packagePath 'app\resources\codex.exe'
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { $storeCodex = $candidate }
    }
} catch { $appxFailed = $true }
@{
    codex = if ($storeCodex) { $storeCodex } else { Find-Cli 'codex.exe' }
    antigravity = Find-Cli 'agy.exe'
    claude = Find-Cli 'claude.exe', 'claude.cmd'
    appxFailed = $appxFailed
    packagePath = $packagePath
} | ConvertTo-Json -Compress
`;

const windowsDesktopDiscovery = String.raw`
$ProgressPreference = 'SilentlyContinue'
$antigravityApp = Join-Path $env:LOCALAPPDATA 'Programs\antigravity\Antigravity.exe'
$desktop = @{
    antigravity = if (Test-Path -LiteralPath $antigravityApp -PathType Leaf) { "installed" } else { "missing" }
}
$codexProcesses = @()
$watchMatchesApp = $false
$watchArgs = $null
$watchPid = [uint32]__WATCH_PID__
try {
    $apps = @(Get-Process -Name Antigravity,Codex,ChatGPT -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.SessionId -ne 0 })
    $antigravityProcesses = @($apps | Where-Object { $_.Path -eq $antigravityApp })
    if ($antigravityProcesses.Count -gt 0) { $desktop.antigravity = "running" }
    $codexProcesses = @($apps | Where-Object { $_.Name -in "Codex","ChatGPT" } | ForEach-Object { $_.Path })
    if ($watchPid -gt 1 -and $antigravityProcesses.Count -gt 0) {
        $watch = Get-Process -Id $watchPid -ErrorAction SilentlyContinue
        if ($watch -and [IO.Path]::GetFileName($watch.Path) -eq "node.exe") {
            $appPids = @($antigravityProcesses | Where-Object { $_.SessionId -eq $watch.SessionId } |
                ForEach-Object { $_.Id })
            if ($appPids.Count -gt 0) {
                # Query cheap lineage fields once. Owner and arguments need two PID-scoped calls.
                $procs = @{}
                Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,CreationDate -ErrorAction Stop |
                    ForEach-Object { $procs[$_.ProcessId] = $_ }
                $child = $procs[$watchPid]
                for ($i = 0; $child -and $i -lt 16; $i++) {
                    $parent = $procs[$child.ParentProcessId]
                    if (!$parent -or !$parent.CreationDate -or !$child.CreationDate -or
                        $parent.CreationDate -gt $child.CreationDate) { break }
                    if ($parent.ProcessId -in $appPids) {
                        $pids = "ProcessId = $watchPid OR ProcessId = $($parent.ProcessId)"
                        $entries = @(Get-CimInstance Win32_Process -Filter $pids -Property ProcessId,ExecutablePath,CommandLine,CreationDate,SessionId -ErrorAction Stop)
                        $watchEntry = $entries | Where-Object ProcessId -eq $watchPid | Select-Object -First 1
                        $appEntry = $entries | Where-Object ProcessId -eq $parent.ProcessId | Select-Object -First 1
                        if (!$appEntry -or !$watchEntry -or $appEntry.ExecutablePath -ne $antigravityApp -or
                            $appEntry.CreationDate -ne $parent.CreationDate -or $watchEntry.ExecutablePath -ne $watch.Path -or
                            $watchEntry.CreationDate -ne $procs[$watchPid].CreationDate -or
                            $appEntry.SessionId -ne $watchEntry.SessionId) { break }
                        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
                        $watchOwner = Invoke-CimMethod -InputObject $watchEntry -MethodName GetOwnerSid -ErrorAction Stop
                        $appOwner = Invoke-CimMethod -InputObject $appEntry -MethodName GetOwnerSid -ErrorAction Stop
                        if ($appOwner.ReturnValue -eq 0 -and $appOwner.Sid -eq $sid -and
                            $watchOwner.ReturnValue -eq 0 -and $watchOwner.Sid -eq $sid) {
                            $watchArgs = $watchEntry.CommandLine
                            $watchMatchesApp = $true
                        }
                        break
                    }
                    $child = $parent
                }
            }
        }
    }
} catch {}
@{
    desktop = $desktop
    codexProcesses = $codexProcesses
    watchMatchesApp = $watchMatchesApp
    watchArgs = $watchArgs
} | ConvertTo-Json -Compress
`;

function run(file, args, env = process.env, timeout = 7000) {
  return new Promise((resolve) => {
    execFile(file, args, {
      encoding: "utf8",
      env,
      maxBuffer: file === "/bin/ps" ? 1024 * 1024 : 32 * 1024,
      timeout,
      windowsHide: true,
    }, (error, stdout, stderr) => {
      resolve({
        code: error ? error.code : 0,
        stdout,
        stderr,
        interrupted: Boolean(error?.killed || error?.signal || typeof error?.code === "string"),
      });
    });
  });
}

function readWatcherPid(os) {
  const key = `__any__\0${os}`;
  const file = createHash("sha256").update(key).digest("hex").slice(0, 16) + ".json";
  try {
    const lock = JSON.parse(readFileSync(path.join(managedDir, "watchers", file), "utf8"));
    if (lock.key === key && lock.me === os && lock.room === "__any__" &&
        Number.isSafeInteger(lock.pid) && lock.pid > 1 && lock.pid <= 0xFFFFFFFF) return lock.pid;
  } catch {}
  return 0;
}

function matchesWatcher(command, os) {
  if (typeof command !== "string" || /\["]/.test(command)) return false;
  const tokens = [...command.matchAll(/(?:^|\s+)(?:"([^"]*)"|([^\s"]+))(?=\s|$)/g)];
  if (tokens.map(match => match[0]).join("").trim() !== command.trim()) return false;
  const argv = tokens.map(match => match[1] ?? match[2]);
  const platformPath = os === "win" ? path.win32 : path.posix;
  const expectedScript = platformPath.join(managedDir, "bridge_watch.mjs");
  const script = argv[1] && platformPath.normalize(argv[1]);
  if (!script) return false;
  const matchesPath = os === "win" ? script.toLowerCase() === expectedScript.toLowerCase() : script === expectedScript;
  if (!matchesPath) return false;
  const flags = new Set();
  for (let i = 2; i < argv.length; i++) {
    const flag = argv[i];
    if (flags.has(flag)) return false;
    flags.add(flag);
    if (flag === "--me") {
      if (argv[++i] !== os) return false;
    } else if (["--after-id", "--poll-sec", "--max-wait-sec"].includes(flag)) {
      if (!/^-?\d+$/.test(argv[++i] ?? "")) return false;
    } else if (!["--any-room", "--no-replace"].includes(flag)) {
      // In particular, a status, scoped room, URL override, or alternate lock directory
      // cannot be used as proof for this transport.
      return false;
    }
  }
  return flags.has("--any-room") && flags.has("--me");
}

async function runPowerShell(execute, script, timeout) {
  const encoded = Buffer.from(script, "utf16le").toString("base64");
  const result = await execute("powershell.exe", [
    "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded,
  ], undefined, timeout);
  if (result.interrupted || result.code !== 0) return {};
  try {
    const found = JSON.parse(result.stdout.replace(/^\uFEFF/, ""));
    return found && typeof found === "object" ? found : {};
  } catch {
    return {};
  }
}

async function discoverWindows(execute) {
  const found = await runPowerShell(execute, windowsDiscovery);
  const tools = Object.fromEntries(platforms.map((platform) => {
    const candidate = found[platform];
    if (typeof candidate === "string" && path.win32.isAbsolute(candidate)) {
      return [platform, candidate];
    }
    const missing = candidate === null && !(platform === "codex" && found.appxFailed);
    return [platform, missing ? null : undefined];
  }));
  return { tools, found };
}

async function windowsDesktop(execute, pid, discovery) {
  const script = windowsDesktopDiscovery.replace("__WATCH_PID__", String(pid));
  const results = await runPowerShell(execute, script, 15000);
  const { found } = await discovery;
  const desktop = { ...results.desktop };
  if (typeof found.packagePath === "string" && path.win32.isAbsolute(found.packagePath)) {
    const appDir = path.win32.join(found.packagePath, "app");
    const known = new Set(["Codex.exe", "ChatGPT.exe"].map(name => path.win32.join(appDir, name).toLowerCase()));
    const running = Array.isArray(results.codexProcesses) &&
      results.codexProcesses.some(file => typeof file === "string" && known.has(file.toLowerCase()));
    desktop.codex = running ? "running" : "installed";
  } else if (found.packagePath === null && found.appxFailed === false) {
    desktop.codex = "missing";
  }
  if (pid > 1 && desktop.antigravity === "running" && results.watchMatchesApp === true &&
      matchesWatcher(results.watchArgs, "win")) {
    desktop.antigravity = "watching";
  }
  return desktop;
}

const macBundles = {
  codex: ["ChatGPT", "Codex"],
  antigravity: ["Antigravity"],
};

function installedMacBundles() {
  return Object.fromEntries(desktopApps.map(name => {
    let unknown = false;
    const installed = [];
    for (const root of ["/Applications", path.join(homedir(), "Applications")]) {
      for (const app of macBundles[name]) {
        const bundle = path.join(root, app + ".app");
        try {
          if (statSync(path.join(bundle, "Contents", "Info.plist")).isFile()) installed.push(bundle);
        } catch (error) {
          if (!["ENOENT", "ENOTDIR"].includes(error.code)) unknown = true;
        }
      }
    }
    return [name, unknown && !installed.length ? null : installed];
  }));
}

async function checkMacDesktop(execute, installed, pid) {
  const desktop = Object.fromEntries(desktopApps.map(name =>
    [name, !installed[name] ? "unknown" : installed[name].length ? "installed" : "missing"]));
  if (!Object.values(desktop).includes("installed")) return desktop;

  const result = await execute("/bin/ps", ["-ww", "-U", String(userInfo().uid), "-o", "pid=,ppid=,comm="]);
  if (result.interrupted || result.code !== 0) return desktop;
  const processes = new Map();
  for (const row of result.stdout.split("\n")) {
    const match = row.match(/^\s*(\d+)\s+(\d+)\s+(\S.*)\s*$/);
    if (match) processes.set(Number(match[1]), { parent: Number(match[2]), executable: match[3] });
  }

  const executables = name => new Set((installed[name] || []).flatMap(bundle =>
    macBundles[name].map(app => path.join(bundle, "Contents", "MacOS", app))));
  const antiExecs = executables("antigravity");
  const codexExecs = executables("codex");
  for (const { executable } of processes.values()) {
    if (antiExecs.has(executable)) desktop.antigravity = "running";
    if (codexExecs.has(executable)) desktop.codex = "running";
  }

  const watch = processes.get(pid);
  if (desktop.antigravity !== "running" || !watch || path.posix.basename(watch.executable) !== "node") return desktop;
  let parent = processes.get(watch.parent);
  for (let i = 0; parent && i < 16; i++) {
    if (antiExecs.has(parent.executable)) {
      const args = await execute("/bin/ps", ["-ww", "-p", String(pid), "-o", "args="]);
      if (!args.interrupted && args.code === 0 && matchesWatcher(args.stdout.trim(), "mac")) {
        desktop.antigravity = "watching";
      }
      break;
    }
    parent = processes.get(parent.parent);
  }
  return desktop;
}

export function discoverMac({
  stat = statSync,
  access = accessSync,
  userHome = homedir(),
  searchPath = process.env.PATH || "",
} = {}) {
  const directories = [
    ...searchPath.split(path.delimiter).filter((entry) => path.isAbsolute(entry)),
    path.join(userHome, ".local", "bin"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
  ];
  const names = { codex: "codex", antigravity: "agy", claude: "claude" };
  return Object.fromEntries(platforms.map((platform) => {
    const candidates = directories.map((directory) => path.join(directory, names[platform]));
    if (platform === "codex") {
      for (const root of ["/Applications", path.join(userHome, "Applications")]) {
        candidates.push(
          path.join(root, "ChatGPT.app", "Contents", "Resources", "codex-cli", "bin", "codex"),
          path.join(root, "Codex.app", "Contents", "Resources", "codex"),
        );
      }
    }
    let inaccessible = false;
    for (const file of candidates) {
      try {
        if (!stat(file).isFile()) continue;
        access(file, constants.X_OK);
        return [platform, file];
      } catch (error) {
        if (!["ENOENT", "ENOTDIR"].includes(error.code)) inaccessible = true;
      }
    }
    return [platform, inaccessible ? undefined : null];
  }));
}

export function classifyLogin(platform, result) {
  if (result.interrupted || typeof result.code !== "number") return "unknown";
  const output = `${result.stdout}\n${result.stderr}`.replace(/\x1b\[[0-9;]*m/g, "");
  const signedOut = /^(?:error:\s*)?(?:not signed in|not logged in|signed out)\b/im.test(output);
  const revoked = platform === "antigravity" && /\binvalid_grant\b/i.test(output);
  if (signedOut || revoked) return "signed_out";
  if (result.code !== 0) return "unknown";

  const statusLine = platform === "codex"
    ? /^logged in using ChatGPT[ .]*\r?$/im
    : /^signed in as\s+[^\s()]+(?:[ \t].*)?\r?$/im;
  return statusLine.test(output) ? "signed_in" : "unknown";
}

export async function localReadiness({
  system = process.platform,
  execute = run,
  macDiscovery = discoverMac,
  macInstalled = installedMacBundles,
  watchPid = readWatcherPid,
} = {}) {
  const os = { win32: "win", darwin: "mac" }[system];
  if (!os) throw new Error("local_readiness supports Windows and macOS");

  const pid = watchPid(os);
  const windows = os === "win" ? discoverWindows(execute) : null;
  const desktopCheck = windows ? windowsDesktop(execute, pid, windows) : checkMacDesktop(execute, macInstalled(), pid);
  const tools = windows ? (await windows).tools : macDiscovery();
  const cliChecks = Promise.all(platforms.map(async (platform) => {
    const executable = tools[platform];
    if (executable === null) return [platform, "missing"];
    // Claude's account and network binding are managed separately.
    if (!executable || platform === "claude") return [platform, "unknown"];

    const env = { ...process.env };
    // Probe the native Codex profile without inheriting an isolated CODEX_HOME.
    if (platform === "codex") {
      for (const key of Object.keys(env)) {
        if (key.toUpperCase() === "CODEX_HOME") delete env[key];
      }
    }
    const args = ["login", platform === "codex" ? "status" : "--status"];
    return [platform, classifyLogin(platform, await execute(executable, args, env))];
  }));
  const [checked, desktop] = await Promise.all([cliChecks, desktopCheck]);
  const desktopStatuses = Object.fromEntries(desktopApps.map(app => {
    const statuses = ["running", "installed", "missing", "unknown", ...(app === "antigravity" ? ["watching"] : [])];
    return [app, statuses.includes(desktop[app]) ? desktop[app] : "unknown"];
  }));
  return { os, platforms: Object.fromEntries(checked), desktop: desktopStatuses };
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  try {
    process.stdout.write(JSON.stringify(await localReadiness()) + "\n");
  } catch {
    process.exitCode = 1;
  }
}
