<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
<!-- SPDX-FileCopyrightText: Netresearch DTT GmbH -->

# Architecture

## System Overview

The automated-assessment skill provides systematic project compliance verification against all installed Netresearch skills. It combines scripted mechanical checks with LLM-powered subjective reviews.

## Components

### Checkpoint Engine (`skills/automated-assessment/scripts/run-checkpoints.sh`)

Bash script that parses checkpoint YAML definitions and executes mechanical checks (file existence, content matching, regex, JSON path, command execution). Returns structured JSON results.

### Checkpoint Definitions (`skills/automated-assessment/assets/*.yaml`)

YAML files defining checkpoints per skill domain. Each file declares preconditions, mechanical checks, and LLM review prompts. Schema documented in `skills/automated-assessment/references/checkpoints-schema.md`.

### LLM Review Rubrics (`skills/automated-assessment/assets/llm-rubric-*.md`)

Markdown rubrics that guide LLM agents during subjective quality reviews. Grouped by domain (repo-health, security, code-quality, etc.).

### Add-Checkpoints Skill (`skills/add-checkpoints/`)

Helper skill for creating new checkpoint definitions in other skill repos.

## Data Flow

```
/assess command
  -> Discover installed skills with checkpoints.yaml
  -> Evaluate preconditions (skip non-matching project types)
  -> Run mechanical checks via run-checkpoints.sh
  -> Spawn parallel LLM agents for subjective reviews
  -> Aggregate results into structured JSON report
```

## Key Design Decisions

- **Two-tier verification**: Mechanical checks catch deterministic issues; LLM reviews handle subjective quality assessments.
- **Preconditions**: Each checkpoint file can declare conditions to skip irrelevant skills (e.g., PHP-only checks skip Node projects).
- **Domain batching**: LLM reviews are grouped by domain to reduce context switching and improve review quality.
- **Optional view of saved JSON reports.** For large reports with many passing
  checks, callers can choose a compact view that retains passing IDs and full
  exception records. The saved JSON supplies individual passing evidence.
  The [native benchmark](../benchmarks/compact-report.py) compares reading
  these two preselected JSON views and the follow-up calls each requires.

### Why the compact view emits one passing ID per line

**Status** Accepted in [PR #161](https://github.com/netresearch/automated-assessment-skill/pull/161).

An earlier candidate put all passing IDs on one line. In two large, pass-heavy
fixtures replayed twice, the full JSON yielded four exact final answers in four
attempts and the single-line view yielded three. The saved tool result for
the missed answer contained all 367 passing IDs in order and all ten complete
exception records. The final answer itself was not retained, so the specific
mismatch and its cause are unknown. All four subsequent diagnostic repeats
matched exactly.

The shipped view keeps one passing ID per line. In the original comparison
against full JSON, both views produced six exact answers in six attempts,
including a held-out fixture with seven ID prefixes. Fresh input plus output
across those attempts was 316,375 tokens for full JSON and 193,551 for the
shipped view. These trials measured preselected views and follow-up calls.
They did not pair the two compact layouts directly.
[Trial results](https://github.com/netresearch/automated-assessment-skill/pull/161)
and [benchmark](../benchmarks/compact-report.py).

Revisit if a report consumer needs all passing IDs in a single line, or if a
change in how a model tool displays long lines affects a documented report
task. Compare the candidate directly with the shipped layout on held-out
large reports and retain each delivered tool result and final answer. Adopt
the candidate for that use case if it reproduces every passing ID in order
and every complete exception at lower total cost including follow-up reads.
