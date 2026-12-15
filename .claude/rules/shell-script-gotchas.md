---
paths:
  - "scripts/**/*.sh"
  - "scripts/*.sh"
---

<!-- Moved verbatim from CLAUDE.md (issue 1552). -->

## GOTCHA — a NEW `.sh` file's long header comment must not push `set -euo pipefail` past line 15

`pre-write-script-check.sh` (script-failure-policy.md) blocks a brand-new `.sh` file's `Write` if
`set -euo pipefail` isn't found within the file's first ~15 lines — but this repo's convention for
a new acceptance-gate/guard script (`verify-device.sh`, `clock-offset-guard.sh`, `setup-imag.sh`,
...) is a LONG header comment (checks list, env vars, rationale) BEFORE `set -euo pipefail`, often
80+ lines. Those existing files predate the hook (or were edited incrementally past it); a fresh
`Write` of a NEW file in that style gets hard-blocked (#821, `scripts/verify-imag.sh`'s first
draft). Fix: shebang, a ONE-LINE summary comment pointing at "the extended header below", then
`set -euo pipefail` on/before line ~7, then continue the FULL detailed header comment underneath
it (bash comments work anywhere) — satisfies the hook without shrinking the documentation.

## GOTCHA — a `scripts/lib/*.sh` "_cmd" helper embedded via `$(...)` mid-string gets its trailing newline STRIPPED, gluing it to whatever follows

Several sourced libs (`scripts/lib/v4l2-neutral.sh`, and the same pattern is likely reusable
elsewhere) expose functions that print REMOTE bash TEXT for the caller to embed via
`$(...)` inside a larger ssh command string (e.g. `"...$(some_cmd_fn) more literal text..."`).
**Bash's `$(...)` command substitution UNCONDITIONALLY STRIPS ALL trailing newlines from the
captured output** — a completely standard, well-known behaviour (it's why `$(echo foo)` doesn't
leave a stray blank line), but it is easy to forget when the thing being captured is MULTI-LINE
REMOTE SCRIPT TEXT rather than a simple value. If the helper function's LAST printed statement
relies on its own trailing newline to separate it from whatever literal text the caller
concatenates immediately after the `$(...)` (as `[2/8]`/`[2b/8]` in `recording-e2e.sh` do — the
embedding sits in the MIDDLE of a bigger command string, not at its end), that trailing newline is
gone by the time the text is spliced in, and the function's last command silently swallows
whatever follows as EXTRA ARGUMENTS.

**Live incident (#744/#746, 2026-07-13):** `v4l2_neutral_set_default_cmd`'s last statement was
`v4l2-ctl -d "$V4L2_NEUTRAL_NODE" --get-ctrl=saturation,contrast 2>/dev/null` (no trailing `;`).
Embedded as `"...\n   $(v4l2_neutral_set_default_cmd) \\\n   rm -f /tmp/cbox-burn-cam6.log; ..."`,
the stripped newline glued the two together into ONE command line:
`v4l2-ctl ... --get-ctrl=saturation,contrast 2>/dev/null rm -f /tmp/cbox-burn-cam6.log` — v4l2-ctl
errored `unknown arguments: rm`, and the intended `rm` never ran at all. This reproduced live on a
real gate run (29265311504) and was only caught because the log showed the exact "unknown
arguments: rm" text — a purely LOCAL `bash -n` syntax check on the reconstructed command string
does NOT catch this class of bug (gluing valid-looking tokens onto a command's argv is still
syntactically valid bash; it's a semantic error, not a parse error).

**A subtler variant, if what follows is ALSO a bare `VAR=value` assignment (no command name), not
an external command:** bash then treats the WHOLE glued sequence as a "prefix assignment before a
command" if a real command eventually follows on the same unterminated line — which sets the
variable ONLY in that ONE command's temporary environment, NOT persisting in the calling shell, so
a LATER reference to that variable reads as unset/empty. This is easy to miss because it doesn't
error at all; it just silently produces the wrong (empty/default) value downstream.

**Fix, and the rule going forward for any NEW `_cmd`-style helper meant for mid-string embedding:**
end the function's LAST printed statement with an explicit `;` (e.g.
`'v4l2-ctl -d "$V4L2_NEUTRAL_NODE" --get-ctrl=saturation,contrast 2>/dev/null;'` as the final
`printf` argument) — the literal `;` character survives the newline-strip and correctly terminates
the statement regardless of what the caller concatenates immediately after it, whether that's
another bare assignment, a real command, or nothing at all (a harmless trailing `;` at the very
end of a script is valid bash). **Test this class of bug functionally, not just with `bash -n`:**
reproduce the caller's EXACT embedding shape (a fake stand-in binary on `$PATH` logging its argv +
a marker file a "next" command must remove) and assert the following command actually ran as its
own statement — see `tests/harness_v4l2_neutral_744.rs`'s
`set_default_cmd_embedding_never_glues_the_following_command_746` /
`resolve_node_cmd_embedding_never_glues_the_following_command_746` for the pattern.

## GOTCHA — a numeric env knob with a leading zero is OCTAL in `$(( ))`, and in a function it can skip a guard

`RIG_LEASE_MAX_WAIT_SECS=08` (or `0900`) passes a digits-only `case` check. Then `$(( X / 1 + 2 ))`
fails with `value too great for base (error token is "08")`. In `scripts/rig-busy-gate.sh` that
error inside `rig_lease_acquire_or_wait` ended the FUNCTION, not the script, and the gate went on to
the OBS read WITHOUT the rig lease (exit 43 in the issue-1580 RED run). `[ -lt ]` / `[ -gt ]` compare
in base 10. Only `$(( ))` reads the leading zero as octal.

Fix: after the all-digits check, convert every env-supplied number once, e.g.
`X=$((10#$X))`, or `printf -v "$name" '%d' "$((10#${!name}))"` for a list of knobs. Pin it with a run
that sets the knob to `08` and asserts the guarded path still ran
(`tests/python/test_rig_lease_gate_line_1580.py`). The same trap on a parsed counter:
`.claude/rules/imag-obs-supervision.md`.

## GOTCHA — a function called as `fn || rc=$?` runs its WHOLE body with errexit off (issue 1595)

Bash ignores `set -e` for every command inside a function that is called as part of an `||` / `&&`
list or an `if` condition, all the way down, not only for the call itself. So
`rotate_write "$text" || rc=$?` in a `set -euo pipefail` script would carry on past a failing
`printf > tmp` or `mv` inside `rotate_write` and return 0. A function meant to be called that way
must check each step itself (`a && b && c || return 3`) and say so in a comment
(`rotate_write` in shading's `bkshading-provision-sbc.sh`). The same function called as a bare statement
keeps errexit.

## A backtick in an unquoted heredoc RUNS, also in a comment line (issue 1607)

`cat <<EOF` expands its body, so a comment that quotes a word in backticks is a command substitution. A
backticked `yes` in the cambox-tally drop-in text never ended: each bash buffered 3-4 GB and dev1 froze three
times. In an unquoted heredoc write "word", not a backticked one; `bash -n` and shellcheck do not stop it.
