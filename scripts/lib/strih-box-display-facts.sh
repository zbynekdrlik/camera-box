#!/usr/bin/env bash
# airuleset:script-ok source-only lib (one fact validator, sourced by strih-box-facts.sh); strict mode would leak
# into the caller.
#
# issue 1424 (owner 17.12.2026: "nemozme mat takto extremne fail produkcne riesneie, ze ak je vypnuty monitor tak vlastne
# je rig nefunkcny!!!"): STRIH_X_OPERATOR_OUTPUT names the operator monitor's NVIDIA connector. setup-strih step 6 keeps
# it connected for X with a 1920x1080 EDID (scripts/lib/strih-x-display.sh), so OBS takes a fixed HDMI output whether
# that monitor is on at the PC start or not. `none` where the box has no fixed HDMI output or the operator screen is not
# an NVIDIA output (strih-snv's panel is on the iGPU).

# strih_box_x_operator_ok NAME VALUE BACKEND -> 0 iff VALUE is `none`, or one plain non-HDMI connector name on a box whose
# STRIH_HDMI_OUTPUT_BACKEND (BACKEND) is not `none`; else one `strih-box NAME: ...` stderr line, rc 1.
strih_box_x_operator_ok() {
  # the sets spelled out (a bracket RANGE follows the locale), held in locals (one 32+ char literal reads as a secret)
  local LC_ALL=C name="$1" v="$2" upper='ABCDEFGHIJKLMNOPQRSTUVWXYZ' lower='abcdefghijklmnopqrstuvwxyz' digit='0123456789'
  case "$v" in
    none) return 0 ;;
    HDMI* | -* | *- | '' | *[!${upper}${lower}${digit}-]*)
      echo "strih-box ${name}: STRIH_X_OPERATOR_OUTPUT '${v}' must be none or one non-HDMI NVIDIA connector (DP-2)" >&2
      return 1 ;;
  esac
  if [ "$3" = none ]; then
    echo "strih-box ${name}: STRIH_X_OPERATOR_OUTPUT '${v}' needs a fixed HDMI output (STRIH_HDMI_OUTPUT_BACKEND is none)" >&2
    return 1
  fi
  return 0
}
