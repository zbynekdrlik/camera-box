#!/usr/bin/env bash
# scripts/vswitcher-e2e.sh -- issue 1656: the release test of the rig with vswitcher cutting (header below).
set -euo pipefail
#
# recording-e2e.sh drives and records the strih through OBS's websocket. This is the same measurement with vswitcher on
# the strih: the same painter and marker on cam2, the same recording of both boxes, the same decoder and limits, the
# same sound checks (issue 1659). One command, no step by hand:
#   PROBE_BIN_DIR=<the CI tools> CAM_PW=.. STRIH_USER=.. STRIH_PW=.. STREAM_USER=.. STREAM_PW=.. scripts/vswitcher-e2e.sh
# What was chosen on the strih before (OBS or vswitcher) is chosen again at the end, on every exit.
#   SEG=60 ROUNDS=2         seconds per camera and rounds over the cameras of CAMERA_ACTIVE_SET (300 s in all at least)
#   OUTDIR=<new directory>  the evidence; verdict.json has the picture, the sound and vswitcher's own counts
#   PHONES=4                cameramen's phones in the load: `intercom-phone` of scripts/intercom-vswitcher-release.pin on
#                           the stream box. Its key (~/.local/state/intercom-phone/key there) is approved on the strih once.
# Exit: 0 PASS; 1 FAIL or a step that did not work; the lease refused = 1, nothing touched.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for l in camera-set lib/obs-fleet lib/strih-platform lib/stream-lx-verdict lib/rig-lease lib/cambox-offline-ack lib/av-soak \
  lib/rig-test-feed lib/program-audio-tones lib/e2e-production-load; do
  # shellcheck source=/dev/null
  . "$HERE/$l.sh"
done
: "${CAM_PW:?}" "${STRIH_USER:?}" "${STRIH_PW:?}" "${STREAM_USER:?}" "${STREAM_PW:?}"
VB="${PROBE_BIN_DIR:?the directory of recording-verdict and ndi-recv-probe}/recording-verdict"
[ -x "$VB" ] || { echo "ERROR: no recording-verdict in $PROBE_BIN_DIR" >&2; exit 1; }
STRIH="$(obs_fleet_host strih-snv)"; STREAM="$(obs_fleet_host stream-snv)"
# the wrappers that decode on the two boxes read these
export CAM_PW STRIH_USER STRIH_PW STREAM_USER STREAM_PW STRIH_LX_BOX="$STRIH" STREAM_LX_BOX="$STREAM"
SEG="${SEG:-60}"; ROUNDS="${ROUNDS:-2}"; SRC="JXS PGM src"; PAINTER=cam2; MARKERS=/run/rig-qpsk-markers.csv
read -ra CAMS <<<"$CAMERA_ACTIVE_SET"
DUR=$((${#CAMS[@]} * SEG * ROUNDS))
[ "$DUR" -ge 300 ] || { echo "ERROR: ${DUR} s is less than the 300 s of the release test" >&2; exit 1; }
ST="$(date +%m%d%H%M%S)"; OUTDIR="${OUTDIR:-/tmp/vswitcher-e2e-$ST}"; mkdir -p "$OUTDIR"
PHONES="${PHONES:-4}"
[[ "$PHONES" =~ ^[12345678]$ ]] || { echo "ERROR: PHONES=$PHONES: 1 to 8, the hub takes no more from one machine" >&2; exit 1; }
PAINTER_IP="$(camera_resolve "$PAINTER" >/dev/null && echo "$CAMERA_IP")"

strih() { SSHPASS="$STRIH_PW" timeout "${T:-60}" sshpass -e ssh -n -o StrictHostKeyChecking=no -o ConnectTimeout=10 "$STRIH_USER@$STRIH" "$1"; }
cam2() { SSHPASS="$CAM_PW" timeout 60 sshpass -e ssh -n -o StrictHostKeyChecking=no -o ConnectTimeout=10 "root@$PAINTER_IP" "$1"; }
api() { strih "curl -sf -m 5 -X POST -H 'Content-Type: application/json' -d '$2' http://127.0.0.1:8780/api/v1/$1" >/dev/null; }
page() { strih "curl -sf -m 5 http://127.0.0.1:8780/api/v1/$1" >"$OUTDIR/$1-$2.json"; }
cutter() { T=300 strih "XDG_RUNTIME_DIR=/run/user/\$(id -u) strih-cutter $1"; }
say() { echo "[vswitcher-e2e $(date +%T)] $*"; }

leased=0; load=0; tones=0; srec=0; vrec=0; burned=0; code=0; cut=0
restore() {
  local rc=$?
  trap '' INT TERM HUP
  set +e
  [ "$tones" = 0 ] || program_audio_tones_off "$PAINTER_IP" "$OUTDIR"
  [ "$srec" = 0 ] || python3 "$HERE/obs_phase2.py" record --host "$STREAM" --action stop >"$OUTDIR/stream-stop.txt" || rc=1
  [ "$vrec" = 0 ] || api recording '{"active":false}' || rc=1
  [ "$load" = 0 ] || e2e_production_load_stop "$OUTDIR"
  [ "$burned" = 0 ] || python3 "$HERE/obs_burn_filter.py" remove --host "$STREAM" --input "$SRC" | tail -1
  [ "$code" = 0 ] || api measurement-code '{"active":false}' || rc=1
  if [ "$cut" = 1 ]; then cutter obs || { say "OBS IS NOT BACK on the strih: strih-cutter status"; rc=1; }; fi
  [ "$leased" = 0 ] || rig_lease_release "$RID"
  tones=0; srec=0; vrec=0; load=0; burned=0; code=0; cut=0; leased=0
  return "$rc"
}
trap 'restore; exit $?' EXIT
trap 'exit 1' INT TERM HUP

# the phone program, proved by its sha256 before anything of the rig is touched
pin="$HERE/intercom-vswitcher-release.pin"; ptar=intercom-phone-linux-amd64.tar.gz; phone="$OUTDIR/phone"; mkdir -p "$phone"
gh release download "$(sed -n 's/^INTERCOM_RELEASE_TAG=//p' "$pin")" -R zbynekdrlik/intercom -p "$ptar" -D "$phone" --clobber
echo "$(sed -n 's/^INTERCOM_PHONE_SHA256=//p' "$pin")  $phone/$ptar" | sha256sum -c --quiet - || { echo "ERROR: $ptar is not the pinned one" >&2; exit 1; }
tar -xzf "$phone/$ptar" -C "$phone" intercom-phone

RID="vswitcher-e2e-$ST"
RIG_LEASE_RESOURCES=snv-cams,strih-snv,stream-snv rig_lease_acquire camera-box "$RID" "${RIG_LEASE_URL:-https://github.com/zbynekdrlik/camera-box/issues/1656}" \
  "release test with vswitcher" "$(date -u -d "+$((DUR + 900)) sec" +%FT%TZ)" || exit 1
leased=1
export RIG_LEASE_REPO=camera-box RIG_LEASE_RUN_ID="$RID"
python3 "$HERE/obs_phase2.py" rig-busy-check --strih-host "$STRIH" --stream-host "$STREAM"
p="$(cam2 "$(av_soak_painter_probe_cmd "$MARKERS")")"
av_soak_painter_ok "$(av_soak_kv active "$p")" "$(av_soak_kv markers "$p")" "$(av_soak_kv markers2 "$p")" \
  || { echo "ERROR: cam2's test picture or its marker does not run: rig-mode.sh test" >&2; exit 1; }
painter="$(av_soak_kv run_id "$p")"
[ -n "$painter" ] || { echo "ERROR: cam2's painter does not say its run id" >&2; exit 1; }

chosen="$(strih 'systemctl --user is-enabled vswitcher.target 2>/dev/null || true')"
if [ "$chosen" != enabled ]; then
  cut=1; rc=0; cutter vswitcher || rc=$?
  # 4 = it cuts, only a follower (lamps, intercom) did not come along: seen on the page, no reason to measure nothing
  [ "$rc" = 0 ] || [ "$rc" = 4 ] || { echo "ERROR: vswitcher does not cut (rc $rc)" >&2; exit 1; }
fi
b="$(python3 "$HERE/obs_burn_filter.py" check --host "$STREAM" --input "$SRC" || true)"
case "$b" in *burn_on=True*) ;; *) burned=1; python3 "$HERE/obs_burn_filter.py" add --host "$STREAM" --input "$SRC" | tail -1 ;; esac
code=1; api measurement-code '{"active":true}'
api ndi/crew '{"on":true}'
api program "{\"source\":\"${CAMS[0]}\",\"kind\":\"cut\"}"
sleep "${SETTLE_S:-45}"

say "the load of an event, $PHONES phones in it"
load=1; E2E_LOAD_PHONES="$PHONES" E2E_LOAD_PHONE_BIN="$phone/intercom-phone" e2e_production_load_start "$OUTDIR" "$STRIH" "$STREAM" "$PROBE_BIN_DIR" "$((DUR + 600))"
tones=1; program_audio_tones_on "$PAINTER_IP" "$((DUR + 600))"
dante_loss_mark "$HERE" "$OUTDIR" before
page cameras 0; page sound 0; page state 0
srec=1; python3 "$HERE/obs_phase2.py" record --host "$STREAM" --action start
vrec=1; api recording '{"active":true}'
sleep 6; page state 1
file="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["recording"]["file"])' "$OUTDIR/state-1.json")"
[ -n "$file" ] || { echo "ERROR: vswitcher does not record" >&2; exit 1; }

sweep="$(camera_active_sweep_pairs)"; start=""; bounds=()
for _ in $(seq "$ROUNDS"); do for c in "${CAMS[@]}"; do
  api program "{\"source\":\"$c\",\"kind\":\"cut\"}"; n="$(date +%s%N)"; say "cut to $c"
  if [ -z "$start" ]; then start="$n"; else bounds+=("$n"); fi
  sleep "$SEG"
done; done
bounds+=("$(date +%s%N)")
python3 "$HERE/switch_schedule.py" build --sweep "$sweep" --segment-secs "$SEG" --duration "$DUR" --start-ns "$start" \
  --boundaries "$(IFS=,; echo "${bounds[*]}")" >"$OUTDIR/sched.json"
sleep 3
page cameras 1; page sound 1; page state 2
stream_file="$(python3 "$HERE/obs_phase2.py" record --host "$STREAM" --action stop | tail -n 1)"; srec=0
api recording '{"active":false}'; vrec=0
program_audio_tones_off "$PAINTER_IP" "$OUTDIR"; tones=0
dante_loss_mark "$HERE" "$OUTDIR" after
cam2 "$(av_soak_marker_snapshot_cmd "$MARKERS" "$(av_soak_marker_rows "$DUR")")" >"$OUTDIR/markers.csv"
strih 'journalctl --user -u "vswitcher*" --since "-20 min" -p warning -o cat --no-pager | tail -40' >"$OUTDIR/vswitcher-warnings.txt" || true
strih_file="${STRIH_RECORD_DIR:-/srv/_REC}/$file"
say "recorded: $strih_file and $stream_file"
restore || exit 1   # the rig is free now, the decoding below runs at low priority
set -e              # restore had switched it off

n="vswitcher-e2e-$ST"
stream_lx_push_file "$STREAM_USER" "$STREAM_PW" "$STREAM" "$OUTDIR/markers.csv" verdict-out "$n-markers.csv"
stream_lx_push_file "$STREAM_USER" "$STREAM_PW" "$STREAM" "$OUTDIR/sched.json" verdict-out "$n-sched.json"
av_soak_strih_extract_argv a "$HERE/recording-verdict-on-strih-snv.sh" "$VB" verdict-out "$OUTDIR" "$strih_file" 30 "$n-strih.json"
av_soak_stream_lx_extract_argv b "$HERE/recording-verdict-on-stream-snv.sh" "$VB" verdict-out "$OUTDIR" "$stream_file" 30 30 \
  "$painter" "verdict-out/$n-markers.csv" "verdict-out/$n-sched.json" "verdict-out/$n-stream.json"
# shellcheck disable=SC2154  # a, b and m are filled by the builders
{ "${a[@]}" >"$OUTDIR/strih-extract.log" 2>&1 & p1=$!; "${b[@]}" >"$OUTDIR/stream-extract.log" 2>&1 & p2=$!; }
x=0; wait "$p1" || x=$?; y=0; wait "$p2" || y=$?
[ "$x$y" = 00 ] || { tail -n 5 "$OUTDIR/strih-extract.log" "$OUTDIR/stream-extract.log" >&2; echo "ERROR: a recording was not decoded" >&2; exit 1; }
away=""
for c in cam{1..7}; do   # not in this sweep = not judged
  [[ " ${CAMS[*]} " == *" $c "* ]] || away="$away $c"
done
av_soak_merge_argv m "$VB" "$OUTDIR/$n-strih.json" "$OUTDIR/$n-stream.json" 300 30 30 "$painter" "${away# }" "$OUTDIR/sched.json" \
  "$OUTDIR/pixels" "$OUTDIR/verdict.json" "$(rig_test_feed_av_expected_ms)"
# shellcheck disable=SC2154  # m is filled by the builder
"${m[@]}" >"$OUTDIR/merge.log" 2>&1 || true   # its result is overall_pass in the verdict, judged below
program_audio_tones_gate "$HERE" "$STRIH" "$strih_file" "$STREAM" "$stream_file" "$OUTDIR" "$OUTDIR/verdict.json" || true   # judged below
# The sound against the picture in the strih's own file, for vswitcher's soundDelayMs (issue 1656). Reported, not judged:
# its sound comes to the strih another way than to the stream, and nobody has set a limit for it.
copy="$(mktemp -d "$OUTDIR/strih-copy.XXXXXX")"
if SSHPASS="$STRIH_PW" sshpass -e scp -q -l 200000 -o StrictHostKeyChecking=no "$STRIH_USER@$STRIH:$strih_file" "$copy/strih.mkv"; then
  nice -n 19 "$VB" --av-sync "$copy/strih.mkv" --av-marker-log "$OUTDIR/markers.csv" --cam2-run-id "$painter" \
    >"$OUTDIR/strih-av.log" 2>&1 || true
fi
rm -f "$copy/strih.mkv"
say "sound against picture in the strih's file (not judged):"; grep -iE "offset" "$OUTDIR/strih-av.log" | tail -n 3 || echo "  not measured"
python3 "$HERE/vswitcher_e2e_judge.py" "$OUTDIR" "$PHONES" "$DUR" "${CAMS[@]}"
