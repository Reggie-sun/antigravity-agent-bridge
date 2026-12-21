#!/usr/bin/env bash
set -euo pipefail

# One-command installer for Linux host (server + systemd user service + local Antigravity MCP config)
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="${BRIDGE_INSTALL_DIR:-$HOME/.local/share/antigravity-bridge}"
PORT="${BRIDGE_PORT:-28765}"
NODE_BIN="${NODE_BIN:-$(command -v node || true)}"

if [ -z "$NODE_BIN" ]; then
  echo "Error: node is required for client/stdio_proxy.mjs" >&2
  exit 1
fi

mkdir -p "$INSTALL_DIR"
cp "$REPO_DIR/client/stdio_proxy.mjs" "$INSTALL_DIR/stdio_proxy.mjs"
cp "$REPO_DIR/client/bridge_watch.mjs" "$INSTALL_DIR/bridge_watch.mjs"
chmod +x "$INSTALL_DIR/stdio_proxy.mjs" "$INSTALL_DIR/bridge_watch.mjs"

if command -v uv >/dev/null 2>&1; then
  uv venv "$INSTALL_DIR/.venv" --python 3.11+ >/dev/null 2>&1 || uv venv "$INSTALL_DIR/.venv"
  uv pip install --python "$INSTALL_DIR/.venv/bin/python" -e "$REPO_DIR"
else
  python3 -m venv "$INSTALL_DIR/.venv"
  "$INSTALL_DIR/.venv/bin/pip" install --upgrade pip
  "$INSTALL_DIR/.venv/bin/pip" install -e "$REPO_DIR"
fi

ENV_FILE="$INSTALL_DIR/bridge.env"
if [ ! -f "$ENV_FILE" ]; then
  TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  umask 077
  cat > "$ENV_FILE" <<EOF
BRIDGE_HOST=0.0.0.0
BRIDGE_PORT=$PORT
BRIDGE_DIR=$INSTALL_DIR
BRIDGE_DB=$INSTALL_DIR/bridge.db
BRIDGE_TOKEN=$TOKEN
EOF
  chmod 600 "$ENV_FILE"
  echo "Created $ENV_FILE (mode 600)"
else
  echo "Reusing existing $ENV_FILE"
fi

mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/antigravity-bridge.service" <<EOF
[Unit]
Description=Antigravity Cross-Machine Agent Bridge (MCP Streamable HTTP)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$INSTALL_DIR/.venv/bin/antigravity-bridge
Restart=always
RestartSec=2
TimeoutStopSec=5

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now antigravity-bridge.service
sleep 1
systemctl --user is-active antigravity-bridge.service
curl -fsS "http://127.0.0.1:$PORT/health"
echo ""

python3 - "$ENV_FILE" "$NODE_BIN" "$INSTALL_DIR/stdio_proxy.mjs" "$PORT" <<'PY'
import json, sys
from pathlib import Path

env_file, node_bin, proxy_script, port = sys.argv[1:5]
env = {}
for line in Path(env_file).read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.strip().startswith("#"):
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()

token = env["BRIDGE_TOKEN"]
cfg_path = Path.home() / ".gemini/config/mcp_config.json"
cfg_path.parent.mkdir(parents=True, exist_ok=True)
data = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() and cfg_path.read_text(encoding="utf-8").strip() else {}
servers = data.setdefault("mcpServers", {})
servers["agent-bridge"] = {
    "command": node_bin,
    "args": [proxy_script],
    "env": {"BRIDGE_URL": f"http://127.0.0.1:{port}/mcp/{token}"},
    "timeoutSeconds": 300,
}
cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"Updated {cfg_path} (mcpServers: {list(servers.keys())})")
PY

TS_IP="$( (command -v tailscale >/dev/null 2>&1 && tailscale ip -4 2>/dev/null | head -n 1) || echo '<YOUR_LINUX_TAILSCALE_IP>' )"
echo ""
echo "Linux setup complete!"
echo "Live Dashboard UI: http://127.0.0.1:$PORT/ui/  (Tailscale: http://$TS_IP:$PORT/ui/)"
echo "Next on Windows, run scripts/install-windows.ps1 with:"
echo "  -BridgeUrl \"http://$TS_IP:$PORT/mcp/<BRIDGE_TOKEN_FROM_bridge.env>\""
