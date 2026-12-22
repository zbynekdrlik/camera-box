#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines one function + a guarded sibling-lib source) — matches the
# sibling scripts/lib/*.sh convention (camera-box-restart-verify.sh, cold-cut-step.sh) of
# deliberately NOT setting `set -euo pipefail` here: sourcing runs in the CALLER's shell, and
# recording-e2e.sh (the only caller) already sets it.
#
# scripts/lib/qr-align.sh — #1003 floor-3 per-run camera alignment step, invoked as a BLOCKING
# preflight in scripts/recording-e2e.sh (owner rework mandate 2026-08-20: "zarad ten screenshot
# spread check aj s auto-align do e2e"). This is the #675 sourced-helper pattern: the whole runner
# lives here so recording-e2e.sh's own text gains only a banner + one call line, and the static
# anchor tests that read recording-e2e.sh never see this body.
#
# WHAT it does (all the logic is in scripts/qr_align_pins.py — this is only the bash wiring):
#   simultaneous barrier WS GetSourceScreenshot of every on-air strih input (CAMERA_ALIGN_SET, incl.
#   cam4) -> decode the painter dual-QR -> floor-3 pins from the exact gen_ts_ns delivery delta ->
#   apply (read-back verified) -> RE-MEASURE -> exit 0 iff the frame_id spread <= parity tolerance.
#
# BLOCKING, not report-only: unlike the #ci-testing-gotchas #1133 report-only helpers (which must
# always `return 0`), this step MUST fail the run when it cannot align — the owner's acceptance is
# "ABORT the run with a per-camera named reason if it stays misaligned". So qr_align_run returns the
# aligner's exit code; the caller aborts on non-zero. It is guarded so a genuine failure is a CLEAN
# named return, never a bare `set -e` mid-function abort.
#
# DOMAINS: strih per-source pins ONLY. The stream `NDI 2ME PGM` hold (operator A/V domain) and imag
# 3ms floor are never in the align set, so they are never written.

# issue 1360: the strih OBS-log reads (the post-settle line count + the post-reset audit fetch) go
# through the ONE platform-resolved reader, so a Linux strih (strih-snv) is read over plain ssh.
command -v strih_log_line_count >/dev/null 2>&1 \
  || . "${BASH_SOURCE[0]%/*}/strih-log-read.sh"

# qr_align_run <host> <password>
#   Runs the floor-3 aligner against strih. Sources default to camera_align_ndi_sources_csv (the
#   caller must already have sourced scripts/camera-set.sh — recording-e2e.sh does). Overridable
#   knobs (all optional): QR_ALIGN_SOURCES (explicit CSV), QR_ALIGN_MAX_DELTA_MS,
#   QR_ALIGN_PARITY_TOL_IDS, QR_ALIGN_RETIGHTEN_BUDGET_MS (→ --align-retighten-budget-ms, the issue
#   1168 budget-bound hard-fail budget; a live re-arm seam), QR_ALIGN_EXTRA_ARGS, and the #1160
#   stable-tail bounds QR_ALIGN_ROUNDS (→ the --max-measure-rounds cap) + QR_ALIGN_BUDGET_S
#   (→ --measure-budget-s, the ~150 s wall-clock bound, #1161). The budget is INTERNAL to
#   qr_align_pins.py, so this step needs NO outer `timeout`
#   and recording-e2e.sh is untouched. Returns the aligner's exit code (0 = aligned / already-aligned;
#   non-zero = could not align — the caller ABORTS the run).
qr_align_run() {
  local host="$1" password="${2:-}"
  local here sources rc=0
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"        # scripts/ dir (qr_align_pins.py)
  # Default to the align set MINUS any acked-offline box (#1003 review 🟡): a temporarily wedged/
  # acked on-air camera must not abort the whole run just because it cannot decode a painter QR.
  sources="${QR_ALIGN_SOURCES:-$(camera_align_ndi_sources_excluding_csv "${PREFLIGHT_EXCLUDED_CAMS:-}")}"

  if [ -z "$sources" ]; then
    echo "::error::[qr-align] no align sources — CAMERA_ALIGN_SET is empty and QR_ALIGN_SOURCES unset" >&2
    return 2
  fi
  if [ "$sources" = "${sources#*,}" ]; then   # issue 1643: a phase between cameras needs two of them
    echo "NOTE: [qr-align] one camera in the align set (${sources}) -- nothing to align it with, its pin stays"
    return 0
  fi

  # #1161 TWO-PHASE reset + audit -> each source's TRUE arrival transport floor, so qr_align_pins.py
  # can pin each FASTER camera ABOVE its floor (a pin below the floor is structurally inert —
  # latency = max(pin, transport)). WHY two-phase: the strih genlock audit `latency_ms +
  # mean_head_skew_ms` is the PRESENT AGE (max(pin, transport)); it equals the TRUE transport only
  # while the pin sits BELOW it. Pins PERSIST across runs, so a prior aligned run leaves them elevated
  # and a naive audit would read pin-HELD ages, not transports (review 🔴). PHASE 0: reset every align
  # pin to the floor; settle so the genlock sheds DOWN to the transport; then fetch the audit scoped
  # to ONLY the post-settle log lines (the [4g/8] Correction-2 line-count discipline — never a blind
  # -Tail that averages latency_ms across two pin regimes, review 🟡). The log reads go through the
  # shared platform-resolved reader (scripts/lib/strih-log-read.sh, issue 1360 -- Windows STRIH-SNV
  # or Linux strih-snv), each `timeout`-bounded inside it (review 🔵). Best-effort
  # throughout: any hiccup (standalone call with no reader/PROBE_BIN_DIR/OUTDIR, reset failure,
  # unreachable log, no audit lines) skips --jitter-json and qr_align_pins.py falls back to the
  # inert-prone floor+delta plan with its own loud warning. All on-air strih inputs sit on the
  # always-active Multiview grid, so the audit fires for them continuously — no preview cycling.
  # Override with QR_ALIGN_JITTER_JSON (an explicit pre-computed path) for a manual run or a test;
  # QR_ALIGN_RESET_SETTLE_S (shed) / QR_ALIGN_AUDIT_WINDOW_S (clean-sample accrual) tune the waits.
  local jitter_json="${QR_ALIGN_JITTER_JSON:-}"
  # issue 1367 slice D1b: the raw audit window the jitter JSON was made from rides next to it
  # (--strih-log), so qr_align_pins.py can confirm which inputs run the D1 grid (n2_early= on every
  # line + received ~= N x consumed) and read their present age from the grid twin. An explicit
  # QR_ALIGN_JITTER_JSON takes only an explicit QR_ALIGN_STRIH_LOG (never a stale window of ours).
  local strih_log="${QR_ALIGN_STRIH_LOG:-}"
  if [ -z "$jitter_json" ] && [ -n "${STRIH_USER:-}" ] && [ -n "${PROBE_BIN_DIR:-}" ] \
      && [ -n "${OUTDIR:-}" ] && command -v strih_log_line_count >/dev/null 2>&1; then
    local _log="$OUTDIR/qr-align-strih-${RUN_ID:-$$}.log"
    local _jj="$OUTDIR/qr-align-jitter-${RUN_ID:-$$}.json"
    local _settle="${QR_ALIGN_RESET_SETTLE_S:-15}" _window="${QR_ALIGN_AUDIT_WINDOW_S:-12}"
    local _rrc=0
    # PHASE 0: reset every align pin to the floor (so the audit reads TRUE transports), then settle.
    timeout 120 python3 "$here/qr_align_pins.py" --host "$host" --password "$password" \
      --sources "$sources" --reset-to-floor >&2 || _rrc=$?
    if [ "$_rrc" -eq 0 ]; then
      sleep "$_settle"
      # Mark the log length AFTER the shed, then let clean post-settle audit lines accrue, then fetch
      # ONLY those lines (the shared reader, 60 s / 120 s bounds as before).
      local _start
      # `|| true` guards the substitution (review 🔵) -- a bare invocation under set -e would
      # otherwise abort mid-function on an ssh/pipefail failure.
      _start="$(strih_log_line_count "$host" "$STRIH_USER" "$password" 60 2>/dev/null \
        | tr -d '[:space:]' || true)"
      case "$_start" in
        ''|*[!0-9]*)
          # A failed/garbled count read must NOT degrade to `-Skip 0` = the WHOLE OBS log: that
          # re-mixes the PRE-reset pin-held audit lines the two-phase reset exists to separate,
          # producing regime-mixed garbage floors (review 🟡). Skip the fetch -> floor+delta fallback.
          echo "WARNING: [qr-align] #1161 could not read the post-settle log line count (ssh flake/timeout); skipping the floor-aware audit to avoid a regime-mixed whole-log fetch — falling back to floor+delta." >&2
          ;;
        *)
          sleep "$_window"
          # #1168: bounded (<=2) fetch loop. A source with < MIN_FLOOR_SAMPLES audit samples yields a
          # phantom floor qr_align_pins.py DROPS -> the budget-UNCHECKED fallback (run 34973535496:
          # cam4 had 2 samples in one 12s window). When the first fetch is short, sleep ONE more
          # window (same pin regime -- the pins are still at the floor, align --execute has not run)
          # and re-fetch from the SAME post-reset $_start (now with more accrued lines) BEFORE letting
          # that fallback fire, so a transient thin window is not mistaken for a genuinely-missing
          # floor. Best-effort throughout: any hiccup keeps whatever fetch succeeded.
          # issue 1367 D1b: each try writes its window + report to .part files and promotes BOTH only
          # when both are good, so a failed re-fetch never truncates the window the JSON was made from
          # (--jitter-json and --strih-log always name one matching pair).
          local _try
          for _try in 1 2; do
            if strih_log_since_line "$host" "$STRIH_USER" "$password" "$_start" 120 \
                > "$_log.part" 2>/dev/null && [ -s "$_log.part" ] \
                && "$PROBE_BIN_DIR/genlock-jitter-report" --file "$_log.part" --json > "$_jj.part" 2>/dev/null \
                && [ -s "$_jj.part" ] && mv -f "$_log.part" "$_log" && mv -f "$_jj.part" "$_jj"; then
              jitter_json="$_jj"
              strih_log="$_log"
              # Re-fetch ONCE more if a floor is still missing/phantom (read-only sufficiency check).
              # Bounded (<=2), so an unreadable/invalid jitter-json (--floor-samples-ok exit 2) simply
              # spends the one extra window before the same floor+delta fallback -- harmless.
              if [ "$_try" -lt 2 ] && ! python3 "$here/qr_align_pins.py" --floor-samples-ok \
                  --host "$host" --sources "$sources" --jitter-json "$_jj" --strih-log "$_log"; then
                echo "[qr-align] #1168 arrival-floor audit short on samples for >=1 align source; re-fetching once more (+${_window}s) before the budget-unchecked fallback" >&2
                sleep "$_window"
                continue
              fi
              echo "[qr-align] #1161 post-reset arrival-floor audit fetched -> $_jj (floor-aware plan enabled)" >&2
            else
              rm -f "$_log.part" "$_jj.part"
              echo "WARNING: [qr-align] #1161 could not fetch the post-reset strih genlock audit; the plan falls back to the inert-prone floor+delta — see qr_align_pins.py's own warning." >&2
            fi
            break
          done
          ;;
      esac
    else
      echo "WARNING: [qr-align] #1161 pin reset-to-floor failed (rc=$_rrc); skipping the floor-aware audit — the plan falls back to floor+delta." >&2
    fi
  fi

  local -a args=(--host "$host" --password "$password" --sources "$sources" --execute)
  [ -n "$jitter_json" ] && args+=(--jitter-json "$jitter_json")
  [ -n "$jitter_json" ] && [ -n "$strih_log" ] && args+=(--strih-log "$strih_log")
  # #1209: persist any UNDECODABLE align screenshot's PNG into the run dir, so a reproducible
  # [4i/8align] abort (e.g. cam3 mostly undecodable) can be root-caused from the actual pixels.
  # OUTDIR is recording-e2e's run dir; absent for a standalone/manual call, where persistence is
  # simply off (qr_align_pins.py treats a missing --screenshot-dir as disabled = byte-identical gate).
  [ -n "${OUTDIR:-}" ] && args+=(--screenshot-dir "$OUTDIR")
  # #1160: the measure phase is dynamic (measure-to-a-stable-tail), so QR_ALIGN_ROUNDS is now the
  # hard round CAP, and QR_ALIGN_BUDGET_S the wall-clock bound.
  [ -n "${QR_ALIGN_ROUNDS:-}" ]         && args+=(--max-measure-rounds "$QR_ALIGN_ROUNDS")
  [ -n "${QR_ALIGN_BUDGET_S:-}" ]       && args+=(--measure-budget-s "$QR_ALIGN_BUDGET_S")
  [ -n "${QR_ALIGN_MAX_DELTA_MS:-}" ]   && args+=(--max-delta-ms "$QR_ALIGN_MAX_DELTA_MS")
  [ -n "${QR_ALIGN_PARITY_TOL_IDS:-}" ] && args+=(--parity-tol-ids "$QR_ALIGN_PARITY_TOL_IDS")
  # issue 1168 re-tighten: the BUDGET-BOUND transient budget (a residual above it HARD-FAILs). The
  # python default (45 ms) is the E2E default; this env is a live re-arm seam for the supervisor
  # (LOWER it toward the parity gate as the N=2 quantum improves) with no code change.
  [ -n "${QR_ALIGN_RETIGHTEN_BUDGET_MS:-}" ] && args+=(--align-retighten-budget-ms "$QR_ALIGN_RETIGHTEN_BUDGET_MS")
  # QR_ALIGN_EXTRA_ARGS is an intentional word-split escape hatch for one-off flags.
  # shellcheck disable=SC2206
  [ -n "${QR_ALIGN_EXTRA_ARGS:-}" ]     && args+=(${QR_ALIGN_EXTRA_ARGS})

  # `|| rc=$?` keeps the caller's `set -e` from aborting before we can print the named reason.
  python3 "$here/qr_align_pins.py" "${args[@]}" || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "::error::[qr-align] camera alignment FAILED (rc=$rc) — see the per-camera reason above; the run is ABORTED (owner rework #1003)" >&2
    return "$rc"
  fi
  return 0
}
