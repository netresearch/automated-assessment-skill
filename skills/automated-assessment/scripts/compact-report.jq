# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Netresearch DTT GmbH
# Preserve a precondition skip report and the complete header from normal runs.
if has("checkpoints") then
  .passed_ids = [.checkpoints[] | select(.status == "pass") | .id]
  | .exceptions = [.checkpoints[] | select(.status != "pass")]
  | del(.checkpoints)
else
  .
end
