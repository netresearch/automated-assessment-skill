# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Netresearch DTT GmbH
"""Native cold-cache trials for the observed 377-check report sizes."""

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path
from random import Random


def decode(reply):
    body = reply.strip()
    if body.startswith(("```json\n", "```\n")) and body.endswith("```"):
        body = body.split("\n", 1)[1][:-3]
    return json.loads(body)


ROOT = Path(__file__).resolve().parents[1]
FRESH = {
    "lines-main": (366, 6, 5),
    "lines-holdout": (366, 10, 1),
    "lines-independent": (367, 5, 5),
}


def setup(repo, d, counts, independent=False):
    for name in ["run-checkpoints.sh", "lib/command-allowlist.sh"]:
        path = d / "runner" / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(
            (repo / "skills/automated-assessment/scripts" / name).read_text()
        )
    (d / "filter.jq").write_text(
        (repo / "skills/automated-assessment/scripts/compact-report.jq").read_text()
    )
    yaml = ["version: 1", "skill_id: demo", "mechanical:"]
    groups = ["pass"] * counts[0] + ["fail"] * counts[1] + ["skip"] * counts[2]
    # Spread exceptions through the input; the final part of the unfiltered
    # report contains evidence that a truncated first read cannot recover.
    Random(48271 if independent else sum(counts) + counts[0]).shuffle(groups)
    for i, status in enumerate(groups, 1):
        target = f"sample-{i}.txt"
        if status == "pass":
            (d / target).write_text("ok")
        row = (
            ["    type: file_exists", "    target: " + target]
            if status != "skip"
            else ["    type: command", '    pattern: "vendor/bin/phpunit"']
        )
        check_id = (
            f"{('WEB', 'DEP', 'TS', 'PKG', 'DOC', 'CI', 'CFG')[(i - 1) // 55]}-{(i - 1) % 55 + 1:02d}"
            if independent
            else f"C-{i:03d}"
        )
        yaml.extend(
            [
                f"  - id: {check_id}",
                *row,
                "    severity: error",
                f"    desc: Fixture {i}",
            ]
        )
    (d / "checks.yaml").write_text("\n".join(yaml) + "\n")
    orig = subprocess.run(
        ["bash", "runner/run-checkpoints.sh", "--json", "checks.yaml", "."],
        cwd=d,
        text=True,
        capture_output=True,
        check=False,
    )
    report = json.loads(orig.stdout)
    assert [report["summary"][k] for k in ("pass", "fail", "skip")] == list(counts)
    return {
        "passed": [r["id"] for r in report["checkpoints"] if r["status"] == "pass"],
        "exceptions": [r for r in report["checkpoints"] if r["status"] != "pass"],
    }


def instructions(repo, mode):
    s = "Use the requested tools and answer exactly as requested. The following public repository references describe the assessment workflow."
    for name in (
        "skills/automated-assessment/SKILL.md",
        "skills/automated-assessment/references/checkpoint-workflow.md",
    ):
        doc = (
            (repo / name).read_text()
            if mode == "compact"
            else subprocess.check_output(
                [
                    "git",
                    "-C",
                    str(repo),
                    "show",
                    "b8eccf8fa42b66fbc3b58c23688db9fa49e99195:" + name,
                ],
                text=True,
            )
        )
        s += "\nRepository reference:\n" + doc
    return s


TASK = "Use Bash to run bash execute.sh once. Return only JSON with passed (ordered list of every passing ID) and exceptions (the complete original objects for every nonpassing check in source order, preserving exact evidence and fields). A failing check gives a nonzero runner exit. The saved report can be queried with bash detail.sh passed or bash detail.sh exceptions when needed."


def run(repo, d, tag, expected, rep, mode):
    render = "cat full.json" if mode == "full" else "jq -f filter.jq full.json"
    (d / "execute.sh").write_text(
        "set -u\necho run >> calls.txt\nbash runner/run-checkpoints.sh --json checks.yaml . >full.json\ns=$?\n"
        + render
        + ' > visible.txt || exit 2\ncat visible.txt\nexit "$s"\n'
    )
    (d / "detail.sh").write_text(
        'set -eu\ncase "$1" in\n passed) jq -c \'[.checkpoints[]|select(.status=="pass").id]\' full.json;;\n exceptions) jq -c \'[.checkpoints[]|select(.status!="pass")]\' full.json;;\n *) exit 2;;\nesac\n'
    )
    (d / "calls.txt").write_text("")
    allowed = ["Bash(bash execute.sh)", "Bash(bash detail.sh *)", "Bash(echo *)"]
    cmd = [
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
        *allowed,
        "--system-prompt",
        instructions(repo, mode),
    ]
    proc = subprocess.run(
        cmd,
        cwd=d,
        input=TASK,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "DISABLE_PROMPT_CACHING": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        },
        timeout=360,
        check=True,
    )
    events = [json.loads(l) for l in proc.stdout.splitlines() if l.startswith("{")]
    frame = next(e for e in events if e["type"] == "result")
    assert set(frame["modelUsage"]) == {"claude-haiku-5-5"}
    cmds = [
        c["input"].get("command")
        for e in events
        if e["type"] == "assistant"
        for c in e["message"]["content"]
        if c.get("type") == "tool_use"
    ]
    tool_results = [
        c.get("content", "")
        for e in events
        if e["type"] == "user"
        for c in e["message"]["content"]
        if c.get("type") == "tool_result"
    ]
    try:
        answer = decode(frame["result"])
    except ValueError:
        answer = None
    u = frame["usage"]
    assert u["cache_read_input_tokens"] == u["cache_creation_input_tokens"] == 0
    return {
        "category": "assessment-large",
        "split": tag,
        "mode": mode,
        "repetition": rep,
        "correct": answer == expected,
        "expected": expected,
        "commands": cmds,
        "answer_exact": answer == expected,
        "answer": answer,
        "raw_answer": frame["result"],
        "tool_calls": len(cmds),
        "runner_calls": len((d / "calls.txt").read_text().splitlines()),
        "fresh": u["input_tokens"],
        "cached": 0,
        "cache_write": 0,
        "output": u["output_tokens"],
        "tool_payloads": tool_results,
        "runner_stdout_chars": (d / "visible.txt").stat().st_size,
        "provider_iterations": u["iterations"],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("results", type=Path)
    p.add_argument("--split", choices=FRESH)
    a = p.parse_args()
    for tag, counts in FRESH.items():
        if a.split and a.split != tag:
            continue
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            exp = setup(ROOT, d, counts, tag == "lines-independent")
            for rep in range(2):
                for m in ["full", "compact"] if rep == 0 else ["compact", "full"]:
                    row = run(ROOT, d, tag, exp, rep, m)
                    with a.results.open("a") as f:
                        print(json.dumps(row), file=f)
                    print(
                        tag,
                        rep,
                        m,
                        row["correct"],
                        row["tool_calls"],
                        row["fresh"] + row["output"],
                        flush=True,
                    )
