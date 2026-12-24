"""Refresh a fail-closed inventory over existing, authenticated SSH aliases."""
import json
import os
import subprocess
import tempfile
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TARGETS = {"win": "node", "mac": "/usr/local/bin/node"}


def probe(host):
    command = f"{TARGETS[host]} .local/share/antigravity-bridge/account_hub.mjs probe"
    try:
        raw = subprocess.run(
            ["/usr/bin/ssh", "-nT", "-S", "none", "-o", "BatchMode=yes", "-o", "ForwardAgent=no",
             "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8", host, command],
            capture_output=True, timeout=32, check=True,
        ).stdout
        result = json.loads(raw)
        if isinstance(result, dict) and result.get("os") == host and isinstance(result.get("platforms"), dict):
            statuses = {k: v for k, v in result["platforms"].items()
                    if k in ("codex", "antigravity", "claude")
                    and v in ("signed_in", "signed_out", "unknown", "missing")}
            desktop = result.get("desktop")
            if isinstance(desktop, dict):
                statuses["desktop"] = {
                    k: v for k, v in desktop.items() if k in ("codex", "antigravity")
                    and v in ("watching", "installed", "running", "missing", "unknown")
                }
            return statuses
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    print(f"{host} readiness unavailable", file=sys.stderr)
    return {}


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts = dict(zip(TARGETS, pool.map(probe, TARGETS)))
    path = Path.home() / ".local/share/antigravity-bridge/hosts.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        try:
            json.dump(hosts, f)
            f.flush()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
