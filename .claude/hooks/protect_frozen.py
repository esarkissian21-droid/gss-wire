#!/usr/bin/env python3
"""PreToolUse hook: stop Claude from changing the frozen forward-test files (added Dec 1 2026).

A sentence in CLAUDE.md is context Claude may not follow; a hook always runs. Exit code 2 blocks the tool call
and shows the message to Claude. digest.py, run by GitHub Actions, still updates the ledger as designed:
this hook only applies inside Claude Code sessions.
"""
import json
import os
import re
import sys

FROZEN = ("forward/rules_frozen.json", "forward/ledger.jsonl")
MESSAGE = ("Blocked: {f} is part of the frozen blind forward test. Never edit it by hand; git history is the proof "
           "nothing changed after the fact. To try new rules, add a new versioned file with its own start week.")

# Shell patterns that can change a file. Harmless redirections such as 2>&1 and 2>/dev/null are removed first.
WRITES = re.compile(r">|\btee\b|\bsed\s+-i|\bperl\s+-i|\brm\b|\bmv\b|\bcp\b|\btruncate\b|\bdd\b|"
                    r"\bgit\s+(checkout|restore|rm|mv)\b|open\([^)]*['\"][wax+]")
HARMLESS = re.compile(r"\d?>&\d|\d?>\s*/dev/null")


def frozen_in(text):
    norm = text.replace("\\", "/")
    return next((f for f in FROZEN if f in norm), None)


def check(event):
    tool = event.get("tool_name", "")
    args = event.get("tool_input") or {}
    if tool == "Bash":
        cmd = args.get("command", "")
        f = frozen_in(cmd)
        if f and WRITES.search(HARMLESS.sub("", cmd)):
            return f
        return None
    path = args.get("file_path") or args.get("notebook_path") or ""
    if path:
        root = os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or os.getcwd()
        rel = os.path.relpath(os.path.realpath(os.path.join(root, path)), os.path.realpath(root))
        return frozen_in(rel.replace(os.sep, "/"))
    return None


if __name__ == "__main__":
    try:
        event = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    hit = check(event)
    if hit:
        print(MESSAGE.format(f=hit), file=sys.stderr)
        sys.exit(2)
    sys.exit(0)
