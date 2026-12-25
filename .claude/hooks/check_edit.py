"""Runs after Claude edits a file. Exit code 2 sends the problem back to Claude to fix."""
import json
import subprocess
import sys

path = json.load(sys.stdin).get("tool_input", {}).get("file_path", "")
if path.endswith(".py"):
    cmd = [sys.executable, "-m", "ruff", "check", path]
elif path.endswith(("sources.json", "app_settings.json")):
    cmd = [sys.executable, "-m", "json.tool", path]
else:
    sys.exit(0)
result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
if result.returncode:
    print((result.stderr or result.stdout)[-3000:], file=sys.stderr)
    sys.exit(2)
