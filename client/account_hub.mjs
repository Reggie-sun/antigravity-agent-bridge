#!/usr/bin/env node
// Read-only account status and launcher. Only the existing Bridge client
// needs the credential. Browser URLs contain an origin and device name only.
import { execFileSync, spawn } from "node:child_process";
import { readFileSync, existsSync } from "node:fs";
import { parseEnv } from "node:util";
import { homedir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { localReadiness } from "./local_readiness.mjs";

const device = { linux: "linux", win32: "win", darwin: "mac" }[process.platform];
const dir = fileURLToPath(new URL(".", import.meta.url));

function bridgeOrigin() {
  if (device === "linux") return "http://127.0.0.1:28765";
  const envFile = join(dir, "client.env");
  const saved = existsSync(envFile) ? parseEnv(readFileSync(envFile, "utf8")) : {};
  let address = saved.BRIDGE_URL || process.env.BRIDGE_URL;
  if (!address && device === "win") {
    const cfg = join(homedir(), ".gemini", "config", "mcp_config.json");
    const entry = JSON.parse(readFileSync(cfg, "utf8").replace(/^\uFEFF/, "")).mcpServers["agent-bridge"];
    address = entry.env?.BRIDGE_URL || entry.url || entry.serverUrl;
  }
  const url = new URL(address);
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) throw Error();
  if (url.pathname === "/mcp" && saved.BRIDGE_URL && saved.BRIDGE_TOKEN) {
    url.pathname += "/" + encodeURIComponent(saved.BRIDGE_TOKEN);
  }
  const result = execFileSync(process.execPath, [join(dir, "bridge_watch.mjs"), "--status", "open", "--json"], {
    env: { ...process.env, BRIDGE_URL: url.href }, timeout: 9000, windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"], maxBuffer: 4 * 1024 * 1024,
  });
  if (!Array.isArray(JSON.parse(result).rooms)) throw Error();
  return url.origin;
}

async function main() {
  const action = process.argv[2] || "status";
  if (!device || !["probe", "open", "status", "recommend"].includes(action)) throw Error();
  if (action === "probe") {
    if (device === "linux") throw Error();
    const state = await localReadiness();
    // A local login and an authenticated return path are both necessary.
    try {
      bridgeOrigin();
    } catch {
      await new Promise(resolve => setTimeout(resolve, 1500));
      bridgeOrigin();
    }
    return state;
  }
  const origin = bridgeOrigin();
  const request = async (path, payload) => {
    const response = await fetch(origin + path, {
      signal: AbortSignal.timeout(6000), redirect: "error",
      ...(payload ? { method: "POST", headers: { "X-Bridge-UI": "1", "Content-Type": "application/json" },
        body: JSON.stringify(payload) } : {}),
    });
    if (!response.ok) throw Error();
    return response.json();
  };
  const health = await request("/health");
  if (!health.ok || health.service !== "antigravity-agent-bridge") throw Error();
  if (action === "open") {
    const target = origin + "/ui/?device=" + device;
    const [cmd, ...args] = { linux: ["xdg-open"], mac: ["/usr/bin/open"],
      win: ["rundll32.exe", "url.dll,FileProtocolHandler"] }[device];
    await new Promise((resolve, reject) => {
      const env = { ...process.env };
      delete env.BRIDGE_TOKEN;
      delete env.BRIDGE_URL;
      spawn(cmd, [...args, target], { stdio: "ignore", windowsHide: true, env })
        .on("error", reject).on("exit", code => code === 0 ? resolve() : reject(Error()));
    });
    return;
  }
  if (action === "recommend") {
    const [, , , target, ...parts] = process.argv;
    const task = parts.join(" ").trim();
    if (!task || !["local", "linux"].includes(target)) throw Error();
    const rec = await request("/api/dispatch/recommend", {
      task, target_os: target === "local" ? device : "linux",
    });
    return { device, target: rec.target_os, eligible: rec.eligible, agent: rec.recommended_sender, reason: rec.reason };
  }
  const quota = await request("/api/quota");
  return { device, pool: quota.pool_os, local: quota.host_readiness?.[device],
    desktop: quota.host_desktop?.[device], eligible: quota.os_platforms[device], accounts: quota.platforms.map(
      ({ platform, available_accounts, total_accounts }) => ({ platform, available_accounts, total_accounts })) };
}

try {
  const result = await main();
  if (result) console.log(JSON.stringify(result));
} catch {
  console.error("无法连接或验证账号中枢，请检查 Bridge 配置和网络连接。");
  process.exitCode = 1;
}
