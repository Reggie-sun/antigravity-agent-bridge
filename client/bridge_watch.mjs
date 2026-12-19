#!/usr/bin/env node
/**
 * Zero-dependency unlimited background watcher & status CLI for antigravity-agent-bridge.
 *
 * Modes:
 *   1. Single-room watch (default, strict concurrency isolation, replaces prior watcher for same room+me):
 *        node bridge_watch.mjs --room "<room>" --me <linux|win> --after <seq>
 *   2. Global duty watch across ALL rooms (wakes up on any new or existing room):
 *        node bridge_watch.mjs --any-room --me <linux|win> [--after-id <id>]
 *   3. Quick status inspection:
 *        node bridge_watch.mjs --status [open|closed|all] [--json]
 *
 * Designed for AI agent runtimes with Reactive Wakeup (e.g. Antigravity background run_command):
 * - Runs as a background command with zero LLM token consumption while idle.
 * - Uses Node's native http/https directly so system proxies (Clash / WinINET / HTTP_PROXY) never interfere.
 * - Replaces any stale duplicate watcher for the same (room, me) via a local PID lock file.
 * - Loops 60s long-polls indefinitely (auto-reconnecting on transient errors) and refreshes live waiting heartbeat.
 * - Exits immediately with exit code 0 and prints the received peer messages as JSON to stdout the
 *   moment a new message arrives, waking up the sleeping agent automatically.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import os from "node:os";
import path from "node:path";

function parseArgs(argv) {
  const opts = {
    room: "",
    anyRoom: false,
    statusMode: false,
    statusFilter: "open",
    asJson: false,
    me: "",
    after: 0,
    afterId: -1,
    pollSec: 60,
    maxWaitSec: 0, // 0 = unlimited
    replace: true,
    lockDir: "",
    url: "",
    repo: "",
    branch: "",
    task: "",
    includeSelf: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--room" && argv[i + 1]) opts.room = argv[++i];
    else if (arg === "--any-room") opts.anyRoom = true;
    else if (arg === "--status") {
      opts.statusMode = true;
      const next = argv[i + 1];
      if (next && ["open", "closed", "all"].includes(next.toLowerCase())) {
        opts.statusFilter = argv[++i].toLowerCase();
      }
    } else if (arg === "--json") opts.asJson = true;
    else if (arg === "--me" && argv[i + 1]) opts.me = argv[++i];
    else if (arg === "--after" && argv[i + 1]) opts.after = Math.max(0, Number(argv[++i]) || 0);
    else if (arg === "--after-id" && argv[i + 1]) opts.afterId = Number(argv[++i]);
    else if (arg === "--poll-sec" && argv[i + 1]) opts.pollSec = Math.max(5, Math.min(180, Number(argv[++i]) || 60));
    else if (arg === "--max-wait-sec" && argv[i + 1]) opts.maxWaitSec = Math.max(0, Number(argv[++i]) || 0);
    else if (arg === "--no-replace") opts.replace = false;
    else if (arg === "--lock-dir" && argv[i + 1]) opts.lockDir = argv[++i];
    else if (arg === "--url" && argv[i + 1]) opts.url = argv[++i];
    else if (arg === "--repo" && argv[i + 1]) opts.repo = argv[++i];
    else if (arg === "--branch" && argv[i + 1]) opts.branch = argv[++i];
    else if (arg === "--task" && argv[i + 1]) opts.task = argv[++i];
    else if (arg === "--include-self") opts.includeSelf = true;
    else if (arg === "-h" || arg === "--help") {
      process.stdout.write(
        "Usage:\n" +
          "  node bridge_watch.mjs --room <room> --me <linux|win> [--after <seq>] [--poll-sec 60] [--max-wait-sec 0] [--no-replace]\n" +
          "  node bridge_watch.mjs --any-room --me <linux|win> [--after-id <id>] [--poll-sec 60] [--max-wait-sec 0] [--no-replace]\n" +
          "  node bridge_watch.mjs --status [open|closed|all] [--json]\n"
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

function acquireSingleInstanceLock(opts) {
  const lockBase =
    opts.lockDir ||
    process.env.BRIDGE_WATCH_LOCK_DIR ||
    path.join(os.homedir(), ".local", "share", "antigravity-bridge", "watchers");
  try {
    fs.mkdirSync(lockBase, { recursive: true });
  } catch {
    return null;
  }

  const key = `${opts.anyRoom ? "__any__" : opts.room}\0${opts.me}`;
  const digest = crypto.createHash("sha256").update(key).digest("hex").slice(0, 16);
  const lockPath = path.join(lockBase, `${digest}.json`);

  if (opts.replace && fs.existsSync(lockPath)) {
    try {
      const prev = JSON.parse(fs.readFileSync(lockPath, "utf8"));
      const oldPid = Number(prev?.pid || 0);
      if (oldPid > 1 && oldPid !== process.pid && prev?.key === key) {
        try {
          process.kill(oldPid, 0);
          process.kill(oldPid, "SIGTERM");
        } catch {
          // Prior process already exited
        }
      }
    } catch {
      // Ignore corrupt lock file
    }
  }

  const payload = {
    pid: process.pid,
    key,
    room: opts.anyRoom ? "__any__" : opts.room,
    me: opts.me,
    after: opts.anyRoom ? opts.afterId : opts.after,
    started_at: new Date().toISOString(),
  };
  try {
    fs.writeFileSync(lockPath, JSON.stringify(payload) + "\n", "utf8");
  } catch {
    return null;
  }

  const release = () => {
    try {
      if (!fs.existsSync(lockPath)) return;
      const cur = JSON.parse(fs.readFileSync(lockPath, "utf8"));
      if (Number(cur?.pid) === process.pid) {
        fs.unlinkSync(lockPath);
      }
    } catch {
      // Best-effort cleanup
    }
  };
  process.on("exit", release);
  process.on("SIGTERM", () => {
    release();
    process.exit(0);
  });
  process.on("SIGINT", () => {
    release();
    process.exit(0);
  });
  return release;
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

async function runStatus(targetUrl, opts) {
  const rpc = await postJsonRpc(
    targetUrl,
    {
      jsonrpc: "2.0",
      id: 1,
      method: "tools/call",
      params: {
        name: "bridge_list_rooms",
        arguments: { status: opts.statusFilter },
      },
    },
    15000
  );
  if (rpc.error) {
    throw new Error(rpc.error.message || JSON.stringify(rpc.error));
  }
  const text = rpc?.result?.content?.[0]?.text;
  const data = JSON.parse(text || "{}");
  if (opts.asJson) {
    process.stdout.write(JSON.stringify(data, null, 2) + "\n");
    return;
  }
  const gw = Array.isArray(data.global_watchers) ? data.global_watchers : [];
  const rooms = Array.isArray(data.rooms) ? data.rooms : [];
  process.stdout.write(`Bridge Status (filter=${data.status_filter || opts.statusFilter})\n`);
  process.stdout.write(`Global Watchers: ${gw.length ? gw.join(", ") : "(none)"}\n`);
  process.stdout.write(`Rooms (${rooms.length}):\n`);
  if (!rooms.length) {
    process.stdout.write("  (none)\n");
    return;
  }
  for (const r of rooms) {
    const waiting = Array.isArray(r.waiting_peers) && r.waiting_peers.length ? r.waiting_peers.join(",") : "-";
    const preview = String(r.last_preview || "").replace(/\s+/g, " ").slice(0, 80);
    process.stdout.write(
      `  - [${r.status}] ${r.room} | seq=${r.latest_seq} (${r.last_sender || "-"}/${r.last_kind || "-"}) | waiting=[${waiting}]\n`
    );
    if (r.task) process.stdout.write(`      task: ${String(r.task).slice(0, 100)}\n`);
    if (preview) process.stdout.write(`      last: ${preview}\n`);
  }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const urlStr = resolveBridgeUrl(opts.url);
  if (!urlStr) {
    process.stderr.write(
      "Error: could not determine BRIDGE_URL (pass --url, set BRIDGE_URL, or configure agent-bridge in ~/.gemini/config/mcp_config.json)\n"
    );
    process.exit(2);
  }
  const targetUrl = new URL(urlStr);

  if (opts.statusMode) {
    await runStatus(targetUrl, opts);
    process.exit(0);
  }

  if (!opts.me || (!opts.anyRoom && !opts.room)) {
    process.stderr.write("Error: --me and either --room <room> or --any-room are required (or use --status)\n");
    process.exit(2);
  }

  acquireSingleInstanceLock(opts);

  const startMs = Date.now();
  let reqId = 1;
  let retryDelayMs = 2000;
  let globalCursorId = Number.isFinite(opts.afterId) ? opts.afterId : -1;

  while (true) {
    let callTimeoutSec = opts.pollSec;
    if (opts.maxWaitSec > 0) {
      const elapsedSec = (Date.now() - startMs) / 1000;
      const remainingSec = Math.ceil(opts.maxWaitSec - elapsedSec);
      if (remainingSec <= 0) {
        process.stdout.write(
          JSON.stringify({
            status: "timeout",
            mode: opts.anyRoom ? "any-room" : "room",
            room: opts.anyRoom ? "*" : opts.room,
            me: opts.me,
            after_seq: opts.after,
            after_id: globalCursorId,
            waited_sec: Math.round(elapsedSec),
            messages: [],
          }) + "\n"
        );
        process.exit(0);
      }
      callTimeoutSec = Math.max(1, Math.min(opts.pollSec, remainingSec));
    }

    const toolName = opts.anyRoom ? "bridge_wait_any" : "bridge_wait";
    const toolArgs = opts.anyRoom
      ? {
          me: opts.me,
          after_id: globalCursorId,
          timeout_sec: callTimeoutSec,
          include_self: opts.includeSelf,
        }
      : {
          room: opts.room,
          me: opts.me,
          after_seq: opts.after,
          timeout_sec: callTimeoutSec,
          include_self: opts.includeSelf,
          ...(opts.repo ? { repo: opts.repo } : {}),
          ...(opts.branch ? { branch: opts.branch } : {}),
          ...(opts.task ? { task: opts.task } : {}),
        };

    try {
      const rpc = await postJsonRpc(
        targetUrl,
        {
          jsonrpc: "2.0",
          id: reqId++,
          method: "tools/call",
          params: {
            name: toolName,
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
        throw new Error(`Empty tool result from ${toolName}`);
      }
      const data = JSON.parse(text);
      if (opts.anyRoom && typeof data.after_id === "number" && globalCursorId < 0) {
        globalCursorId = data.after_id;
      }
      if (data.status === "messages" && Array.isArray(data.messages) && data.messages.length > 0) {
        process.stdout.write(JSON.stringify(data, null, 2) + "\n");
        process.exit(0);
      }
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
