#!/usr/bin/env node
/**
 * Zero-dependency unlimited background watcher for antigravity-agent-bridge.
 *
 * Designed for AI agent runtimes with Reactive Wakeup (e.g. Antigravity background run_command):
 * - Runs as a background command with zero LLM token consumption while idle.
 * - Uses Node's native http/https directly so system proxies (Clash / WinINET / HTTP_PROXY) never interfere.
 * - Loops 60s long-polls indefinitely (with automatic retry on transient network drops) and refreshes
 *   peer "waiting" heartbeat on every cycle.
 * - Exits immediately with exit code 0 and prints the received peer messages as JSON to stdout the
 *   moment a new message arrives, waking up the sleeping agent automatically.
 */

import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import os from "node:os";
import path from "node:path";

function parseArgs(argv) {
  const opts = {
    room: "",
    me: "",
    after: 0,
    pollSec: 60,
    maxWaitSec: 0, // 0 = unlimited
    url: "",
    repo: "",
    branch: "",
    task: "",
    includeSelf: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--room" && argv[i + 1]) opts.room = argv[++i];
    else if (arg === "--me" && argv[i + 1]) opts.me = argv[++i];
    else if (arg === "--after" && argv[i + 1]) opts.after = Math.max(0, Number(argv[++i]) || 0);
    else if (arg === "--poll-sec" && argv[i + 1]) opts.pollSec = Math.max(5, Math.min(180, Number(argv[++i]) || 60));
    else if (arg === "--max-wait-sec" && argv[i + 1]) opts.maxWaitSec = Math.max(0, Number(argv[++i]) || 0);
    else if (arg === "--url" && argv[i + 1]) opts.url = argv[++i];
    else if (arg === "--repo" && argv[i + 1]) opts.repo = argv[++i];
    else if (arg === "--branch" && argv[i + 1]) opts.branch = argv[++i];
    else if (arg === "--task" && argv[i + 1]) opts.task = argv[++i];
    else if (arg === "--include-self") opts.includeSelf = true;
    else if (arg === "-h" || arg === "--help") {
      process.stdout.write(
        "Usage: node bridge_watch.mjs --room <room> --me <linux|win> [--after <seq>] [--poll-sec 60] [--max-wait-sec 0] [--repo <repo>] [--branch <branch>] [--task <task>] [--url <url>]\n"
      );
      process.exit(0);
    }
  }
  return opts;
}

function resolveBridgeUrl(explicitUrl) {
  if (explicitUrl && explicitUrl.trim()) return explicitUrl.trim();
  if (process.env.BRIDGE_URL && process.env.BRIDGE_URL.trim()) return process.env.BRIDGE_URL.trim();

  const home = os.homedir();
  const candidates = [
    path.join(home, ".gemini", "config", "mcp_config.json"),
    path.join(home, ".gemini", "antigravity", "mcp_config.json"),
  ];
  for (const cfgPath of candidates) {
    try {
      if (!fs.existsSync(cfgPath)) continue;
      const doc = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
      const srv = doc?.mcpServers?.["agent-bridge"];
      const url = srv?.env?.BRIDGE_URL || srv?.url || srv?.serverUrl;
      if (typeof url === "string" && url.trim()) return url.trim();
    } catch {
      // Try next candidate
    }
  }
  return "";
}

function postJsonRpc(targetUrl, bodyObj, timeoutMs) {
  return new Promise((resolve, reject) => {
    const isHttps = targetUrl.protocol === "https:";
    const transport = isHttps ? https : http;
    const payload = Buffer.from(JSON.stringify(bodyObj), "utf8");
    const req = transport.request(
      {
        protocol: targetUrl.protocol,
        hostname: targetUrl.hostname,
        port: targetUrl.port || (isHttps ? 443 : 80),
        path: targetUrl.pathname + targetUrl.search,
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json, text/event-stream",
          "Content-Length": payload.length,
        },
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => {
          const text = Buffer.concat(chunks).toString("utf8").trim();
          const status = res.statusCode || 0;
          if (status >= 400) {
            reject(new Error(`HTTP ${status}: ${text.slice(0, 200)}`));
            return;
          }
          try {
            resolve(JSON.parse(text));
          } catch (err) {
            reject(new Error(`Invalid JSON response: ${err.message}`));
          }
        });
      }
    );
    req.on("timeout", () => req.destroy(new Error(`HTTP timeout after ${timeoutMs}ms`)));
    req.on("error", reject);
    req.write(payload);
    req.end();
  });
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (!opts.room || !opts.me) {
    process.stderr.write("Error: --room and --me are required\n");
    process.exit(2);
  }
  const urlStr = resolveBridgeUrl(opts.url);
  if (!urlStr) {
    process.stderr.write(
      "Error: could not determine BRIDGE_URL (pass --url, set BRIDGE_URL, or configure agent-bridge in ~/.gemini/config/mcp_config.json)\n"
    );
    process.exit(2);
  }
  const targetUrl = new URL(urlStr);
  const startMs = Date.now();
  let reqId = 1;
  let retryDelayMs = 2000;

  while (true) {
    let callTimeoutSec = opts.pollSec;
    if (opts.maxWaitSec > 0) {
      const elapsedSec = (Date.now() - startMs) / 1000;
      const remainingSec = Math.ceil(opts.maxWaitSec - elapsedSec);
      if (remainingSec <= 0) {
        process.stdout.write(
          JSON.stringify({
            status: "timeout",
            room: opts.room,
            me: opts.me,
            after_seq: opts.after,
            waited_sec: Math.round(elapsedSec),
            messages: [],
          }) + "\n"
        );
        process.exit(0);
      }
      callTimeoutSec = Math.max(1, Math.min(opts.pollSec, remainingSec));
    }

    const toolArgs = {
      room: opts.room,
      me: opts.me,
      after_seq: opts.after,
      timeout_sec: callTimeoutSec,
      include_self: opts.includeSelf,
    };
    if (opts.repo) toolArgs.repo = opts.repo;
    if (opts.branch) toolArgs.branch = opts.branch;
    if (opts.task) toolArgs.task = opts.task;

    try {
      const rpc = await postJsonRpc(
        targetUrl,
        {
          jsonrpc: "2.0",
          id: reqId++,
          method: "tools/call",
          params: {
            name: "bridge_wait",
            arguments: toolArgs,
          },
        },
        (callTimeoutSec + 25) * 1000
      );
      retryDelayMs = 2000;

      if (rpc.error) {
        throw new Error(rpc.error.message || JSON.stringify(rpc.error));
      }
      const text = rpc?.result?.content?.[0]?.text;
      if (!text) {
        throw new Error("Empty tool result from bridge_wait");
      }
      const data = JSON.parse(text);
      if (data.status === "messages" && Array.isArray(data.messages) && data.messages.length > 0) {
        process.stdout.write(JSON.stringify(data, null, 2) + "\n");
        process.exit(0);
      }
      // status === "timeout": immediately loop to refresh heartbeat and continue watching.
    } catch (err) {
      process.stderr.write(`[bridge_watch] transient error (${err.message}); retrying in ${retryDelayMs}ms\n`);
      await sleep(retryDelayMs);
      retryDelayMs = Math.min(10000, retryDelayMs * 2);
    }
  }
}

main().catch((err) => {
  process.stderr.write(`[bridge_watch] fatal: ${err.message}\n`);
  process.exit(1);
});
