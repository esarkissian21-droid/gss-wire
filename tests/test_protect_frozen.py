import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, ".claude", "hooks", "protect_frozen.py")


def run(tool, **tool_input):
    event = {"tool_name": tool, "tool_input": tool_input, "cwd": ROOT}
    env = dict(os.environ, CLAUDE_PROJECT_DIR=ROOT)
    p = subprocess.run([sys.executable, HOOK], input=json.dumps(event), capture_output=True, text=True, env=env)
    return p.returncode, p.stderr


class ProtectFrozenHook(unittest.TestCase):
    def test_blocks_edits_to_frozen_files(self):
        for path in ("forward/rules_frozen.json", os.path.join(ROOT, "forward", "ledger.jsonl"),
                     "research/../forward/ledger.jsonl"):
            for tool in ("Edit", "Write", "MultiEdit"):
                code, err = run(tool, file_path=path)
                self.assertEqual(code, 2, (tool, path))
                self.assertIn("frozen", err)

    def test_allows_other_files(self):
        for path in ("forward/state.json", "forward/predictions_v1.json", "forward/rules_v2.json", "README.md"):
            self.assertEqual(run("Write", file_path=path)[0], 0, path)

    def test_blocks_shell_writes(self):
        for cmd in ("echo '{}' >> forward/ledger.jsonl", "sed -i 's/81/80/' forward/rules_frozen.json",
                    "rm forward/ledger.jsonl", "git checkout HEAD~3 -- forward/rules_frozen.json",
                    "cp /tmp/x forward/rules_frozen.json",
                    "python3 -c \"open('forward/ledger.jsonl','w').write('')\""):
            self.assertEqual(run("Bash", command=cmd)[0], 2, cmd)

    def test_allows_shell_reads(self):
        for cmd in ("cat forward/ledger.jsonl", "tail -5 forward/ledger.jsonl 2>&1", "wc -l forward/ledger.jsonl",
                    "git log --oneline -- forward/rules_frozen.json 2>/dev/null",
                    "python3 -c \"print(open('forward/rules_frozen.json').read())\"", "python3 -m pytest -q"):
            self.assertEqual(run("Bash", command=cmd)[0], 0, cmd)


if __name__ == "__main__":
    unittest.main()
