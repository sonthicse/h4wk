"""Chặn sửa nhầm khi chạy make team. Không thay thế sandbox cho Bash."""

import json
import os
import sys
from pathlib import Path

root = os.environ.get("H4WK_TEAM_ROOT")
if not root:
    sys.exit(0)

payload = json.load(sys.stdin)
args = payload["tool_input"]
path = args.get("file_path") or args.get("notebook_path")
tasks = Path(root).resolve() / ".claude/worktrees"
if path:
    target = (Path(payload["cwd"]) / path).resolve()
    if target == tasks / "progress.md":
        sys.exit(0)
    if target.is_relative_to(tasks / "dev"):
        parts = target.relative_to(tasks / "dev").parts
        if len(parts) >= 2 and (tasks / "dev" / parts[0] / ".git").is_file():
            if parts[1] not in {".git", ".claude", "data", "config"} and not any(
                name == ".env" or name.startswith(".env.") for name in parts[1:]
            ):
                sys.exit(0)

print("Use the assigned dev task worktree; do not edit runtime data or secrets.", file=sys.stderr)
sys.exit(2)
