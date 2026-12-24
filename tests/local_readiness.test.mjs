import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { classifyLogin, discoverMac, localReadiness } from "../client/local_readiness.mjs";

function completed(code, stdout = "", stderr = "") {
  return { code, stdout, stderr, interrupted: false };
}

test("probes native Windows executables and returns only status values", async () => {
  const packagePath = String.raw`C:\Program Files\WindowsApps\OpenAI.Codex\app\resources\codex.exe`;
  const agyPath = String.raw`C:\Antigravity\agy.exe`;
  const claudePath = String.raw`C:\Claude\claude.cmd`;
  const checked = [];
  const readiness = await localReadiness({
    system: "win32",
    execute: async (file, args, env, timeout) => {
      checked.push(file);
      if (file === "powershell.exe") {
        assert.ok(args.includes("-NonInteractive"));
        const script = Buffer.from(args.at(-1), "base64").toString("utf16le");
        if (script.includes("watchMatchesApp")) {
          assert.equal(timeout, 15000);
          return completed(0, JSON.stringify({ desktop: { antigravity: "running" } }));
        }
        assert.match(script, /Get-AppxPackage -Name OpenAI\.Codex/);
        assert.match(script, /app\\resources\\codex\.exe/);
        return completed(0, JSON.stringify({
          codex: packagePath,
          antigravity: agyPath,
          claude: claudePath,
          packagePath: String.raw`C:\Program Files\WindowsApps\OpenAI.Codex`,
        }));
      }
      if (file === packagePath) {
        assert.deepEqual(args, ["login", "status"]);
        assert.ok(!Object.keys(env).some((key) => key.toUpperCase() === "CODEX_HOME"));
        return completed(0, "", "Logged in using ChatGPT\r\n");
      }
      assert.equal(file, agyPath);
      assert.deepEqual(args, ["login", "--status"]);
      return completed(1, "", "Error: not signed in; run agy login");
    },
  });
  assert.deepEqual(checked, ["powershell.exe", "powershell.exe", packagePath, agyPath]);
  assert.deepEqual(readiness, {
    os: "win",
    platforms: { codex: "signed_in", antigravity: "signed_out", claude: "unknown" },
    desktop: { codex: "installed", antigravity: "running" },
  });
});

test("reports missing tools on macOS without starting a CLI", async () => {
  assert.deepEqual(await localReadiness({
    system: "darwin",
    macDiscovery: () => ({ codex: null, antigravity: null, claude: null }),
    macInstalled: () => ({ codex: [], antigravity: [] }),
    execute: () => assert.fail("no executable to run"),
  }), {
    os: "mac",
    platforms: { codex: "missing", antigravity: "missing", claude: "missing" },
    desktop: { codex: "missing", antigravity: "missing" },
  });
});

test("reports unknown after invalid or interrupted Windows discovery", async () => {
  for (const result of [
    completed(0, "unrecognized"),
    completed(0, "null"),
    { ...completed(0, '{}'), interrupted: true },
  ]) {
    assert.deepEqual((await localReadiness({
      system: "win32",
      execute: async () => result,
    })).platforms, { codex: "unknown", antigravity: "unknown", claude: "unknown" });
  }
});

test("reports an unsuccessful AppX lookup separately from a missing CLI", async () => {
  assert.deepEqual((await localReadiness({
    system: "win32",
    execute: async () => completed(0, JSON.stringify({
      codex: null, antigravity: null, claude: null, appxFailed: true,
    })),
  })).platforms, { codex: "unknown", antigravity: "missing", claude: "missing" });
});

test("accepts an explicit Antigravity login and discards the account label", () => {
  assert.equal(classifyLogin("antigravity", completed(0, "Signed in as test@example.org (Google OAuth).")), "signed_in");
});

test("status must be explicit, usable, and valid for the requested product", () => {
  const success = "Signed in as test@example.org";
  assert.equal(classifyLogin("antigravity", completed(0, "OK")), "unknown");
  assert.equal(classifyLogin("antigravity", completed(0, "Error: unable to verify. Signed in as cached identity")), "unknown");
  assert.equal(classifyLogin("antigravity", completed(1, success)), "unknown");
  assert.equal(classifyLogin("antigravity", { ...completed(0, success), interrupted: true }), "unknown");
  assert.equal(classifyLogin("antigravity", completed(1, "", "Error: TLS handshake timed out")), "unknown");
  assert.equal(classifyLogin("antigravity", completed(1, "", "Error: invalid_grant")), "signed_out");
  assert.equal(classifyLogin("codex", completed(1, "", "Not logged in")), "signed_out");
  assert.equal(classifyLogin("codex", completed(0, "Logged in using an API key")), "unknown");
});


test("requires a managed Windows watcher PID and the exact local all-room arguments", async () => {
  const runProbe = (watchArgs, pid = 42, antigravity = "running") => localReadiness({
    system: "win32",
    watchPid: () => pid,
    execute: async (_file, args) => {
      const script = Buffer.from(args.at(-1), "base64").toString("utf16le");
      if (!script.includes("watchMatchesApp")) {
        return completed(0, JSON.stringify({ codex: null, antigravity: null, claude: null }));
      }
      assert.match(script, /\$appEntry.ExecutablePath -ne \$antigravityApp/);
      assert.match(script, /\$appEntry.SessionId -ne \$watchEntry.SessionId/);
      assert.match(script, /\$watchOwner.Sid -eq \$sid/);
      assert.match(script, /\$appOwner.Sid -eq \$sid/);
      return completed(0, JSON.stringify({
        desktop: { antigravity }, watchMatchesApp: true, watchArgs,
      }));
    },
  });
  const watchPath = path.win32.normalize(fileURLToPath(new URL("../client/bridge_watch.mjs", import.meta.url)));
  const valid = String.raw`"C:\Program Files\nodejs\node.exe" "${watchPath}" --any-room --me "win" --after-id 0`;
  assert.equal((await runProbe(valid)).desktop.antigravity, "watching");
  assert.equal((await runProbe(valid, 0)).desktop.antigravity, "running");
  assert.equal((await runProbe(valid, 42, "installed")).desktop.antigravity, "installed");
  for (const bad of [
    valid.replace('"win"', '"win-codex"'),
    valid.replace("--any-room", "--room apt"),
    valid.replace("bridge_watch.mjs", "wrapper.mjs"),
    valid.replace(watchPath, "evil/bridge_watch.mjs"),
    valid.replace(watchPath, "bridge_watch.mjs"),
    valid + " --me mac",
    valid + " --status",
    valid + " --url https://example.com",
    'node bridge_watch.mjs --task "--any-room --me win"',
    'node -e "bridge_watch.mjs --any-room --me win"',
  ]) {
    assert.equal((await runProbe(bad)).desktop.antigravity, "running");
  }
});

test("detects the Mac desktop separately and checks the watcher ancestry", async () => {
  const processRows = `
     91 1 /Applications/ChatGPT.app/Contents/MacOS/ChatGPT
     92 1 /Applications/Antigravity.app/Contents/MacOS/Antigravity
     93 92 /bin/bash
     94 93 /usr/local/bin/node
     96 1 /Applications/Antigravity IDE.app/Contents/MacOS/Antigravity IDE
     97 96 /usr/local/bin/node
  `;
  const runProbe = (pid, argsOut) => localReadiness({
    system: "darwin",
    macDiscovery: () => ({ codex: null, antigravity: null, claude: null }),
    macInstalled: () => ({ codex: ["/Applications/ChatGPT.app"], antigravity: ["/Applications/Antigravity.app"] }),
    watchPid: () => pid,
    execute: async (file, args) => {
      assert.equal(file, "/bin/ps");
      if (args.includes("pid=,ppid=,comm=")) return completed(0, processRows);
      assert.ok(args.includes(String(pid)));
      return completed(0, argsOut);
    },
  });
  const watchPath = fileURLToPath(new URL("../client/bridge_watch.mjs", import.meta.url));
  const valid = `/usr/local/bin/node "${watchPath}" --any-room --me mac`;
  const result = await runProbe(94, valid);
  assert.deepEqual(result.desktop, { codex: "running", antigravity: "watching" });
  assert.equal(result.platforms.antigravity, "missing");
  assert.equal((await runProbe(97, valid)).desktop.antigravity, "running");
  assert.equal((await runProbe(94, valid.replace("--me mac", "--me win"))).desktop.antigravity, "running");
});


test("discovers the bundled CLI in the official Mac ChatGPT desktop app", () => {
  const cli = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex";
  assert.deepEqual(discoverMac({
    searchPath: "",
    userHome: "/Users/test",
    stat: file => {
      if (file !== cli) throw Object.assign(new Error(), { code: "ENOENT" });
      return { isFile: () => true };
    },
    access: file => assert.equal(file, cli),
  }), { codex: cli, antigravity: null, claude: null });
});


test("returns CLI status when the Windows desktop process query times out", async () => {
  const agy = String.raw`C:\Programs\agy.exe`;
  const result = await localReadiness({
    system: "win32",
    execute: async (file, args) => {
      if (file === agy) return completed(0, "Signed in as test@example.org");
      const script = Buffer.from(args.at(-1), "base64").toString("utf16le");
      return script.includes("watchMatchesApp")
        ? { ...completed(1), interrupted: true }
        : completed(0, JSON.stringify({ codex: null, antigravity: agy, claude: null }));
    },
  });
  assert.equal(result.platforms.antigravity, "signed_in");
  assert.equal(result.desktop.antigravity, "unknown");
});
