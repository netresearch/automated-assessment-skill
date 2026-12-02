#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Netresearch DTT GmbH
set -euo pipefail

filter="$(dirname "$0")/../skills/automated-assessment/scripts/compact-report.jq"
report='{"summary":{"total":5},"gated_out_ids":["G"],"checkpoints":[
  {"id":"P1","status":"pass","evidence":"one"},
  {"id":"F","status":"fail","evidence":"a\nb","severity":"error"},
  {"id":"P2","status":"pass","evidence":"two"},
  {"id":"B","status":"blocked","evidence":"command refused","fix_skill":"test"},
  {"id":"S","status":"skip","evidence":"missing tool"}]}'
compact=$(jq -ec -f "$filter" <<<"$report")
jq -en --argjson source "$report" --argjson compact "$compact" '
  ($compact | del(.exceptions,.passed_ids)) == ($source | del(.checkpoints)) and
  $compact.passed_ids == ["P1","P2"] and
  $compact.exceptions == [$source.checkpoints[1,3,4]]' >/dev/null

skip='{"checkpoint_file":"demo.yaml","skill_id":"demo","status":"skipped","reason":"missing precondition"}'
[[ "$(jq -ec -f "$filter" <<<"$skip")" == "$skip" ]]
jq -ec -f "$filter" <<<'{"checkpoints":[]}' | jq -e '.passed_ids == [] and .exceptions == []' >/dev/null
python3 "$(dirname "$0")/test_compact_report_benchmark.py"
