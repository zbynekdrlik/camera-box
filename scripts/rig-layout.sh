#!/usr/bin/env bash
set -euo pipefail
# scripts/rig-layout.sh -- issue 1569: which cameras belong to which strih, switched as ONE unit.
#
#   separate   each strih has its own venue's cameras (today)
#   joint      every camera is on strih-snv, strih-pp has none
#
# It changes ONLY files in the repository: the camera facts in scripts/strih-boxes/strih-snv.env and
# strih-pp.env, plus the generated scripts/bundle_state_video_nodes.py. It contacts no box and never
# commits. The layout table, the planner and the validation are in scripts/rig_layout.py
# (.claude/rules/rig-layout.md).
#
# Usage:
#   scripts/rig-layout.sh [--root DIR] show                    name the layout, or say it's neither (exit 1)
#   scripts/rig-layout.sh [--root DIR] check                   show + the fact loader + every lookup
#   scripts/rig-layout.sh [--root DIR] marker-lag              ms the layout's picture pin adds to the E2E A/V target
#   scripts/rig-layout.sh [--root DIR] set separate|joint      switch (refused from an unknown state)
#
# --root DIR  the repository root to work on (default: the one this script is in).
# Exit: 0 ok; 1 neither layout, a failed check or a refused / rolled-back switch; 2 usage.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -B "$HERE/rig_layout.py" "$@"
