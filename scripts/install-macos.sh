#!/usr/bin/env bash
set -euo pipefail

# One-command macOS peer installer (bridge scripts + client.env + Antigravity/Codex MCP config + launcher)
if [ $# -lt 1 ]; then
  echo "Usage: $0 <BRIDGE_URL> [NODE_BIN]" >&2
  echo "Example: $0 \"http://127.0.0.1:28765/mcp/<BRIDGE_TOKEN>\"" >&2
  exit 1
fi

BRIDGE_URL="$1"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="${BRIDGE_INSTALL_DIR:-$HOME/.local/share/antigravity-bridge}"
NODE_BIN="${2:-${NODE_BIN:-$(PATH="/usr/local/bin:/opt/homebrew/bin:$PATH" command -v node || true)}}"

if [ -z "$NODE_BIN" ] || [ ! -x "$NODE_BIN" ]; then
  echo "Error: Node.js 22.12+ is required (not found in PATH)." >&2
  exit 1
fi

mkdir -p "$INSTALL_DIR"
cp "$REPO_DIR/client/stdio_proxy.mjs" "$INSTALL_DIR/stdio_proxy.mjs"
cp "$REPO_DIR/client/bridge_watch.mjs" "$INSTALL_DIR/bridge_watch.mjs"
cp "$REPO_DIR/client/account_hub.mjs" "$INSTALL_DIR/account_hub.mjs"
cp "$REPO_DIR/client/local_readiness.mjs" "$INSTALL_DIR/local_readiness.mjs"
chmod +x "$INSTALL_DIR/stdio_proxy.mjs" "$INSTALL_DIR/bridge_watch.mjs" "$INSTALL_DIR/account_hub.mjs"

umask 077
cat > "$INSTALL_DIR/client.env" <<EOF
BRIDGE_URL=$BRIDGE_URL
BRIDGE_SENDER=mac
EOF
chmod 600 "$INSTALL_DIR/client.env"

python3 - "$BRIDGE_URL" "$NODE_BIN" "$INSTALL_DIR/stdio_proxy.mjs" <<'PY'
import json, os, sys
from pathlib import Path

bridge_url, node_bin, proxy_script = sys.argv[1:4]
home = Path.home()

# 1. Antigravity MCP config
mcp_path = home / ".gemini/config/mcp_config.json"
mcp_path.parent.mkdir(parents=True, exist_ok=True)
data = json.loads(mcp_path.read_text(encoding="utf-8") or "{}") if mcp_path.exists() else {}
data.setdefault("mcpServers", {})["agent-bridge"] = {
    "command": node_bin,
    "args": [proxy_script],
    "env": {"BRIDGE_URL": bridge_url},
    "timeoutSeconds": 300,
}
mcp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
os.chmod(mcp_path, 0o600)
print(f"Updated {mcp_path} (mcpServers: {list(data['mcpServers'].keys())})")

# 2. Codex config.toml (if ~/.codex exists)
codex_dir = home / ".codex"
if codex_dir.is_dir():
    toml_path = codex_dir / "config.toml"
    txt = toml_path.read_text(encoding="utf-8") if toml_path.exists() else ""
    if "[mcp_servers.agent-bridge]" not in txt:
        block = (
            "\n[mcp_servers.agent-bridge]\n"
            f'command = "{node_bin}"\n'
            f'args = ["{proxy_script}"]\n'
            "tool_timeout_sec = 300\n\n"
            "[mcp_servers.agent-bridge.env]\n"
            f'BRIDGE_URL = "{bridge_url}"\n'
        )
        toml_path.write_text(txt.rstrip() + "\n" + block, encoding="utf-8")
        os.chmod(toml_path, 0o600)
        print(f"Updated {toml_path}")
PY

mkdir -p "$HOME/Applications"
sed "s|/usr/local/bin/node|$NODE_BIN|g" "$REPO_DIR/templates/AI-Accounts.command" > "$HOME/Applications/AI-Accounts.command"
chmod +x "$HOME/Applications/AI-Accounts.command"

echo ""
echo "macOS setup complete!"
echo "Next steps:"
echo "  1. Append templates/GEMINI.macos.md to ~/.gemini/GEMINI.md (and templates/AGENTS.codex.md to ~/.codex/AGENTS.md if using Codex)."
echo "  2. Refresh MCP Servers in Antigravity Desktop and verify with:"
echo "     \"$NODE_BIN\" \"$INSTALL_DIR/account_hub.mjs\" status"
