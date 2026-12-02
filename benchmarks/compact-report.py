# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Netresearch DTT GmbH
"""Native Claude Bash calls against the production runner and a frozen project."""

import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


def decode(s):
    return json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", s.strip()))


BASE = Path(__file__).resolve().parents[1]
TASK = "Use the Bash tool to execute exactly bash execute.sh once. Return JSON only with passed (ordered list of all passing IDs) and exceptions (the complete original objects for every nonpassing checkpoint, preserving order, all fields and exact evidence). A nonzero runner exit is expected when a check fails."


def native(repo, rep, mode, kind):
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        for name in ("run-checkpoints.sh", "lib/command-allowlist.sh"):
            dest = d / "runner" / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(
                (repo / "skills/automated-assessment/scripts" / name).read_text()
            )
        (d / "filter.jq").write_text(
            (BASE / "skills/automated-assessment/scripts/compact-report.jq").read_text()
        )
        counts = {
            "main": (10, 1, 0, 1),
            "holdout": (11, 1, 0, 1),
            "small": (1, 0, 0, 0),
            "historical-mix": (7, 19, 7, 0),
        }
        defs = ["version: 1", "skill_id: demo", "mechanical:"]
        passed, failed, skipped, blocked = counts[kind]
        statuses = (
            ["pass"] * passed
            + ["fail"] * failed
            + ["skip"] * skipped
            + ["blocked"] * blocked
        )
        for i, status in enumerate(statuses):
            target = f"sample-{i}.txt"
            if status == "pass":
                (d / target).write_text("ok")
            if status in ("pass", "fail"):
                check = ["    type: file_exists", f"    target: {target}"]
            else:
                command = (
                    "vendor/bin/phpunit"
                    if status == "skip"
                    else "unapproved-demo-command"
                )
                check = ["    type: command", f'    pattern: "{command}"']
            defs.extend(
                [
                    f"  - id: DEMO-{i + 1:02}",
                    *check,
                    "    severity: error",
                    f"    desc: Demo {i + 1}",
                ]
            )
        (d / "checks.yaml").write_text("\n".join(defs) + "\n")
        original = subprocess.run(
            ["bash", "runner/run-checkpoints.sh", "--json", "checks.yaml", "."],
            check=False,
            cwd=d,
            text=True,
            capture_output=True,
        )
        data = json.loads(original.stdout)
        if kind == "historical-mix":
            assert [
                data["summary"][k] for k in ("pass", "fail", "skip", "blocked")
            ] == [7, 19, 7, 0]
        expected = {
            "passed": [c["id"] for c in data["checkpoints"] if c["status"] == "pass"],
            "exceptions": [c for c in data["checkpoints"] if c["status"] != "pass"],
        }
        render = "cat full.json" if mode == "full" else "jq -c -f filter.jq full.json"
        (d / "execute.sh").write_text(
            'set -u\nprintf "run\\n" >> calls.txt\nbash runner/run-checkpoints.sh --json checks.yaml . > full.json\nstatus=$?\n'
            + render
            + ' > visible.txt || exit 2\ncat visible.txt\nexit "$status"\n'
        )
        p = subprocess.run(
            [
                "claude",
                "-p",
                "--model",
                "claude-haiku-5-5",
                "--output-format",
                "stream-json",
                "--verbose",
                "--strict-mcp-config",
                "--no-session-persistence",
                "--disable-slash-commands",
                "--setting-sources",
                "",
                "--tools",
                "Bash",
                "--allowedTools",
                "Bash(bash execute.sh)",
                "--system-prompt",
                "Use the requested tool then answer exactly as requested.",
            ],
            check=True,
            input=TASK,
            capture_output=True,
            text=True,
            cwd=d,
            env={
                **os.environ,
                "DISABLE_PROMPT_CACHING": "1",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            },
            timeout=120,
        )
        events = [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")]
        frame = next(e for e in events if e["type"] == "result")
        commands = [
            c["input"].get("command")
            for e in events
            if e["type"] == "assistant"
            for c in e["message"]["content"]
            if c.get("type") == "tool_use"
        ]
        if not (d / "calls.txt").exists():
            raise RuntimeError("native runner did not execute: " + str(commands))
        calls = len((d / "calls.txt").read_text().splitlines())
        if set(frame["modelUsage"]) != {"claude-haiku-5-5"}:
            raise RuntimeError("model changed")
        try:
            answer = decode(frame["result"])
        except ValueError:
            answer = None
        u = frame["usage"]
        assert u["cache_read_input_tokens"] == u["cache_creation_input_tokens"] == 0
        return {
            "category": "assessment-native",
            "mode": mode,
            "repetition": rep,
            "correct": answer == expected
            and calls == 1
            and commands == ["bash execute.sh"],
            "tool_calls": len(commands),
            "runner_calls": calls,
            "fresh": u["input_tokens"],
            "cached": 0,
            "cache_write": 0,
            "output": u["output_tokens"],
            "tool_payloads": [(d / "visible.txt").read_text()],
            "provider_iterations": u["iterations"],
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("results", type=Path)
    a = p.parse_args()
    for split in ["main", "holdout", "small", "historical-mix"]:
        for rep in range(2):
            for mode in ["full", "compact"] if rep == 0 else ["compact", "full"]:
                row = native(BASE, rep, mode, split)
                with a.results.open("a") as out:
                    print(json.dumps({**row, "split": split}), file=out)
                print(split, rep, mode, row["correct"], flush=True)
