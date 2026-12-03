# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH
"""Offline regression for benchmark evidence across fresh trial directories."""

import importlib.util
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_benchmark(path):
    spec = importlib.util.spec_from_file_location("benchmark", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load benchmark module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


benchmark = load_benchmark(ROOT / "benchmarks/compact-report.py")


class TrialEvidenceTest(unittest.TestCase):
    def test_isolation_and_missing_or_stale_reports(self):
        directories = []
        reports = {}
        original_run = subprocess.run

        def run_command(args, **kwargs):
            if args[0] != "claude":
                return original_run(args, **kwargs)
            directory = kwargs["cwd"]
            self.assertNotIn(directory, directories)
            self.assertFalse((directory / "full.json").exists())
            self.assertFalse((directory / "visible.txt").exists())
            directories.append(directory)
            attempt = len(directories)
            if attempt in (1, 4):
                completed = original_run(
                    ["bash", "execute.sh"],
                    cwd=directory,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(completed.returncode, 1)
                for name in ("full.json", "visible.txt", "calls.txt"):
                    reports[name] = (directory / name).read_text()
            elif attempt == 3:
                for name, body in reports.items():
                    (directory / name).write_text(body)
            checks = json.loads(reports["full.json"])["checkpoints"]
            answer = {
                "passed": [c["id"] for c in checks if c["status"] == "pass"],
                "exceptions": [c for c in checks if c["status"] != "pass"],
            }
            payload = reports["visible.txt"] if attempt in (1, 3) else ""
            frames = [
                {
                    "type": "user",
                    "message": {
                        "content": [{"type": "tool_result", "content": payload}]
                    },
                },
                {
                    "type": "result",
                    "modelUsage": {"claude-haiku-5-5": {}},
                    "result": json.dumps(answer),
                    "usage": {
                        "input_tokens": 1,
                        "output_tokens": 1,
                        "iterations": [],
                        "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 0,
                    },
                },
            ]
            return subprocess.CompletedProcess(
                args, 0, stdout="\n".join(map(json.dumps, frames))
            )

        with patch.object(benchmark.subprocess, "run", side_effect=run_command):
            valid, empty, stale, undelivered = [
                benchmark.run_trial(ROOT, "lines-main", (1, 1, 1), rep, "compact")
                for rep in range(4)
            ]
        self.assertTrue(valid["correct"])
        self.assertIsNone(valid["report_error"])
        self.assertEqual(empty["report_error"], "FileNotFoundError")
        for row in (empty, stale, undelivered):
            self.assertTrue(row["answer_exact"])
            self.assertFalse(row["correct"])
        self.assertEqual((empty["runner_calls"], empty["runner_stdout_chars"]), (0, 0))
        self.assertFalse(stale["run_evidence"]["raw_facts_match"])
        self.assertFalse(undelivered["run_evidence"]["visible_prefix_in_tool_result"])


class LoadBenchmarkTest(unittest.TestCase):
    def test_a_path_without_a_python_loader_raises_import_error(self):
        path = ROOT / "benchmarks/compact-report.txt"
        with self.assertRaisesRegex(ImportError, "compact-report.txt"):
            load_benchmark(path)


if __name__ == "__main__":
    unittest.main()
