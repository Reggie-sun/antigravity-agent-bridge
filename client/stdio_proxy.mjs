#!/usr/bin/env node
/**
 * Zero-dependency MCP stdio -> Streamable HTTP direct proxy.
 * Uses Node's native http/https modules directly so system proxies (WinINET / Clash / HTTP_PROXY / ALL_PROXY)
 * never intercept localhost or Tailscale traffic.
 */

import http from "node:http";
import https from "node:https";
import readline from "node:readline";

const targetUrlStr = (process.env.BRIDGE_URL || process.argv[2] || "").trim();
if (!targetUrlStr) {
  process.stderr.write("BRIDGE_URL env var or argv[2] is required\n");
  process.exit(1);
}

const targetUrl = new URL(targetUrlStr);
const isHttps = targetUrl.protocol === "https:";
const transport = isHttps ? https : http;
const timeoutMs = Number(process.env.BRIDGE_HTTP_TIMEOUT_MS || "280000");

function writeJsonLine(obj) {
  process.stdout.write(JSON.stringify(obj) + "\n");
}

function sendRpcError(id, message) {
  writeJsonLine({
    jsonrpc: "2.0",
    id,
    error: {
      code: -32000,
      message: String(message),
    },
  });
}

function forwardMessage(rawLine) {
  let parsed;
  try {
    parsed = JSON.parse(rawLine);
  } catch (err) {
    process.stderr.write(`[agent-bridge-proxy] invalid JSON from stdin: ${err.message}\n`);
    return;
  }

  const hasId =
    parsed !== null &&
    typeof parsed === "object" &&
    !Array.isArray(parsed) &&
    Object.prototype.hasOwnProperty.call(parsed, "id");

  const payload = Buffer.from(rawLine, "utf8");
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
      res.on("data", (chunk) => chunks.push(chunk));
      res.on("end", () => {
        const bodyText = Buffer.concat(chunks).toString("utf8").trim();
        const status = res.statusCode || 0;

        if (status === 202 || status === 204 || !bodyText) {
          if (hasId && status >= 400) {
            sendRpcError(parsed.id, `Bridge HTTP ${status}`);
          }
          return;
        }

        const contentType = String(res.headers["content-type"] || "").toLowerCase();
        if (status >= 400) {
          if (hasId) {
            sendRpcError(parsed.id, `Bridge HTTP ${status}: ${bodyText.slice(0, 300)}`);
          } else {
            process.stderr.write(`[agent-bridge-proxy] HTTP ${status}: ${bodyText.slice(0, 300)}\n`);
          }
          return;
        }

        if (contentType.includes("text/event-stream")) {
          for (const line of bodyText.split(/\r?\n/)) {
            if (line.startsWith("data:")) {
              const data = line.slice(5).trim();
              if (data) {
                try {
                  writeJsonLine(JSON.parse(data));
                } catch {
                  process.stdout.write(data + "\n");
                }
              }
            }
          }
          return;
        }

        try {
          writeJsonLine(JSON.parse(bodyText));
        } catch (err) {
          if (hasId) {
            sendRpcError(parsed.id, `Invalid JSON from bridge: ${err.message}`);
          } else {
            process.stderr.write(`[agent-bridge-proxy] invalid JSON response: ${err.message}\n`);
          }
        }
      });
    }
  );

  req.on("timeout", () => {
    req.destroy(new Error(`Bridge request timed out after ${timeoutMs}ms`));
  });

  req.on("error", (err) => {
    if (hasId) {
      sendRpcError(parsed.id, `Bridge connection failed: ${err.message}`);
    } else {
      process.stderr.write(`[agent-bridge-proxy] connection error: ${err.message}\n`);
    }
  });

  req.write(payload);
  req.end();
}

const rl = readline.createInterface({
  input: process.stdin,
  crlfDelay: Infinity,
});

rl.on("line", (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  forwardMessage(trimmed);
});
