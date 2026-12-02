# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Netresearch DTT GmbH
"""Compare preselected full and compact JSON views of large checkpoint reports.

The model invokes the same wrapper in both arms. The wrapper selects the view.
These trials measure reading that result and retrieving detail from the saved
report. They do not measure format discovery, /assess routing or text output.
"""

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


def score(expected, answer, directory, mode, tool_results):
    """Require the current runner's report, chosen rendering and delivered payload."""
    raw_file = directory / "full.json"
    shown_file = directory / "visible.txt"
    statuses = (directory / "calls.txt").read_text().splitlines()
    shown = shown_file.read_text() if shown_file.exists() else ""
    payloads = [
        content
        if isinstance(content, str)
        else "\n".join(part["text"] for part in content if part.get("type") == "text")
        for content in tool_results
    ]
    completed = statuses == [
        str(int(any(c["status"] == "fail" for c in expected["exceptions"])))
    ]
    evidence = {
        "one_expected_runner_exit": completed,
        "raw_facts_match": False,
        "selected_view_matches": False,
        "visible_prefix_in_tool_result": bool(shown)
        and any(shown[:192] in item for item in payloads),
    }
    report_error = None
    try:
        raw = json.loads(raw_file.read_text())
        visible = json.loads(shown)
        checkpoints = raw["checkpoints"]
        actual = {
            "passed": [c["id"] for c in checkpoints if c["status"] == "pass"],
            "exceptions": [c for c in checkpoints if c["status"] != "pass"],
        }
        evidence["raw_facts_match"] = actual == expected and raw[
            "checkpoint_file"
        ] == str(directory / "checks.yaml")
        compact = {key: value for key, value in raw.items() if key != "checkpoints"}
        compact.update(passed_ids=actual["passed"], exceptions=actual["exceptions"])
        evidence["selected_view_matches"] = visible == (
            raw if mode == "full" else compact
        )
    except (FileNotFoundError, KeyError, TypeError, ValueError) as error:
        report_error = type(error).__name__
    return {
        "correct": answer == expected and all(evidence.values()),
        "answer_exact": answer == expected,
        "report_error": report_error,
        "run_evidence": evidence,
        "runner_calls": len(statuses),
        "runner_stdout_chars": len(shown.encode("utf-8")),
    }


def run_trial(repo, tag, counts, rep, mode):
    # The oracle and model each run a checkpoint process. Only the model's
    # wrapper writes the raw report, visible report and invocation receipt.
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        expected = setup(repo, directory, counts, tag == "lines-independent")
        return run(repo, directory, tag, expected, rep, mode)


def run(repo, d, tag, expected, rep, mode):
    render = "cat full.json" if mode == "full" else "jq -f filter.jq full.json"
    (d / "execute.sh").write_text(
        'set -u\nbash runner/run-checkpoints.sh --json checks.yaml . >full.json\ns=$?\necho "$s" >> calls.txt\n'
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
        **score(expected, answer, d, mode, tool_results),
        "expected": expected,
        "commands": cmds,
        "answer": answer,
        "raw_answer": frame["result"],
        "tool_calls": len(cmds),
        "fresh": u["input_tokens"],
        "cached": 0,
        "cache_write": 0,
        "output": u["output_tokens"],
        "tool_payloads": tool_results,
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
        for rep in range(2):
            for m in ["full", "compact"] if rep == 0 else ["compact", "full"]:
                row = run_trial(ROOT, tag, counts, rep, m)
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
