#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements that act) --
# deliberately NOT `set -euo pipefail`: sourcing runs in the CALLER's shell, and the callers range
# from recording-e2e.sh (`set -euo pipefail`) to the dev1 watchdogs (`set -uo pipefail`, no -e) and
# the Tier-0 harnesses; strict mode here would leak into all of them (the same reason
# ps-encoded.sh / strih-platform.sh carry none). Every public function ALWAYS returns 0.
#
# scripts/lib/strih-log-read.sh -- issue 1360: the ONE platform-resolved reader of the strih OBS
# log, shared by every helper that reads it: qr-align.sh (the floor-aware arrival audit),
# genlock-settle.sh ([4j/8settle]), mv-reverify-escalate.sh (the received= tap, also read by
# frozen-cam-received.sh's [4c/8] gate), ndi-cadence-heal.sh (the cleanup cadence verify) and
# genlock-audit-snapshot.sh (the BEFORE/AFTER genlock-fifo audit tail, filtered locally);
# the MV-fps pair (mv-fps-preflight.sh + mv-fps-alert-watchdog.sh) own a two-platform reader keyed
# on an `os` token and take ONLY the platform decision from here (strih_log_os).
#
# WHY (issue 1360): each helper grew its own Windows-only reader (PowerShell Get-Content of the
# newest %APPDATA%\obs-studio\logs file) before the M4 cut-over moved the strih role to the Linux
# notebook strih-snv; on strih-snv every read came back empty and each consumer fell back fail-open
# (READ_FAIL, "ssh flake/timeout", settle never quiet, the align without its measured arrival floor).
#
# PLATFORM: resolved once per read via strih-platform.sh `strih_platform HOST` (the STRIH_PLATFORM
# env override, else the strih-snv address -> linux, else windows).
#   linux   -> plain ssh running tail / wc / tail -n +N on the NEWEST ~/.config/obs-studio/logs/*.txt
#              (newest by mtime via `ls -t`; the filename carries SPACES, e.g.
#              `2026-09-23 09-23-36.txt`, so it is always used as the quoted "$F"). Every file read
#              runs at nice 19 (issue 1387, owner 1.11.2026: no read may take CPU from a broadcast).
#   windows -> the EXISTING PowerShell command strings, moved here verbatim, sent cmd.exe-proof as
#              `powershell -NoProfile -NonInteractive -EncodedCommand <base64 UTF-16LE>`
#              (ps-encoded.sh; the issue-1258/1259 root cause is a naive -Command whose pipes leak
#              to Win32-OpenSSH's cmd.exe).
#
# TRANSPORT: ONE flat `sshpass -p PW timeout T ssh ...` -- `timeout` sits INSIDE sshpass so a test's
# PATH- or function-stubbed sshpass stays the outermost command (the ci-testing-gotchas stub-bypass
# rule), and the ssh itself is bounded. UserKnownHostsFile=/dev/null: strih-snv's address was the Windows
# STRIH-SNV address before M4, so a stale known_hosts key would otherwise make OpenSSH refuse
# password auth to strih-snv. Any failure (unreachable, auth, no log, timeout) -> EMPTY output,
# return 0 -- every consumer already treats empty as "unread", never as a measurement.
#
# Public API (all: <host> <user> <pw> ... [timeout_s], default STRIH_LOG_READ_TIMEOUT or 20):
#   strih_log_os <host>                                -> linux | win (the mv-fps os-token vocabulary)
#   strih_log_line_count <host> <user> <pw> [t]        -> the newest log's line count
#   strih_log_since_line <host> <user> <pw> <start> [t] -> every line AFTER the first <start> lines
#   strih_log_tail <host> <user> <pw> <n> [t]          -> the newest log's last <n> lines
# Pure builder (no network, unit-testable): strih_log_remote_cmd <linux|windows> <count|since|tail|headtail> [arg]
#   headtail N = the first 600 lines + the last N lines (the rig-health-audit.py read: the launch-time
#   audio-buffering burst lives in the head, the live audit lines in the tail). No bash consumer calls
#   it through strih_log_tail; it exists so the audit's python twin (_obs_log_tail_cmd) is pinned
#   byte-for-byte to ONE command source (tests/python/test_rig_health_audit_strih_lx_1360.py).

_STRIH_LOG_READ_DIR="${BASH_SOURCE[0]%/*}"
command -v strih_platform >/dev/null 2>&1 || . "$_STRIH_LOG_READ_DIR/strih-platform.sh"
command -v ps_encoded_command >/dev/null 2>&1 || . "$_STRIH_LOG_READ_DIR/ps-encoded.sh"

# strih_log_os <host> -> "linux" | "win": strih_platform mapped onto the `os` token the MV-fps
# readers (mv-fps-preflight.sh / mv-fps-alert-watchdog.sh) already switch on.
strih_log_os() {
  case "$(strih_platform "${1:-}")" in
    linux) printf 'linux' ;;
    *) printf 'win' ;;
  esac
}

# strih_log_session_filter_text -> the remote text (after the newest-log selection, `$F` set) of the
# issue-1534 whole-session genlock read: a `#newest<TAB>name<TAB>bytes` header, then the
# `genlock-fifo audit '<input>':` and `jxs-source '<input>': fps=` lines of the WHOLE log with their
# byte offsets (`grep -a -b`, nice 19 + ionice idle: 9-15 ms on the live 11-17 MB logs), each line
# carrying its day (`<offset>:D<day>:<line>`, the awk counts midnights), reduced on
# the box by awk so a multi-day session never ships its lines: per input and kind the first
# K = 40 lines (the 60 s settle at the 5 s cadence; a JPEG XS input also its first 40 from its first
# window with frames, a camera that connects late), every audit line whose
# underruns/relocks changed or whose received went backwards (200 each), every lossy JPEG XS window
# (2000), the last line, and a `#count` line (audit: total lines; jxs: total lines + lossy windows).
# The lossy set = scripts/genlock_session_continuity.py JXS_GATED. mawk-safe (`\047` = a quote).
strih_log_session_filter_text() {
  local prog
  prog="$(cat <<'AWK'
function nm(m,   p, r) { p = index($0, m); if (!p) return ""; r = substr($0, p + length(m)); p = index(r, "\047"); return p ? substr(r, 1, p - 1) : "" }
function fv(k,   i, s) { s = k "="; for (i = 1; i <= NF; i++) if (index($i, s) == 1) return substr($i, length(s) + 1); return "" }
# the day of each line, counted here where EVERY filtered line passes in file order (the printed set is
# sparse, so the decision cannot unwrap midnight from it): a line > 12 h behind the previous one starts
# the next day; one > 12 h ahead (written just before midnight right after one past it) is the day before
function stamp(   c, rest, sod, t, d) {
  c = index($0, ":"); rest = substr($0, c + 1); d = day + 0
  if (rest ~ /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]/) {
    sod = substr(rest, 1, 2) * 3600 + substr(rest, 4, 2) * 60 + substr(rest, 7, 2)
    t = sod + day * 86400
    if (seen && t < last - 43200) { day++; d = day; t += 86400 }
    else if (seen && t > last + 43200) { d = day - 1; t -= 86400 }
    last = t; seen = 1
  }
  return substr($0, 1, c) "D" d ":" rest
}
{
  if (index($0, "genlock-fifo audit \047")) {
    n = nm("genlock-fifo audit \047"); if (n == "") next
    o = stamp()
    ac[n]++; key = fv("underruns") ":" fv("relocks"); r = fv("received") + 0; p = (ac[n] <= K)
    if (!p && key != ak[n] && achg[n] < CAP) { achg[n]++; p = 1 }
    if (!p && r < ar[n] && arst[n] < CAP) { arst[n]++; p = 1 }
    if (p) print o; ak[n] = key; ar[n] = r; al[n] = o
  } else if (index($0, "] jxs-source \047") && index($0, " fps=")) {
    n = nm("] jxs-source \047"); if (n == "") next
    o = stamp()
    jc[n]++; if (jf[n] || fv("frames") + 0 > 0) jf[n]++; p = (jc[n] <= K || (jf[n] > 0 && jf[n] <= K))
    bad = fv("lost_slices") + fv("concealed") + fv("undecodable") + fv("dropped_unread") + fv("foreign") + fv("reopens")
    if (bad > 0) { jb[n]++; if (!p && jbp[n] < JCAP) { jbp[n]++; p = 1 } }
    if (p) print o; jl[n] = o
  }
}
END {
  for (n in al) { print al[n]; printf "#count\taudit\t%d\t0\t%s\n", ac[n], n }
  for (n in jl) { print jl[n]; printf "#count\tjxs\t%d\t%d\t%s\n", jc[n], jb[n] + 0, n }
}
AWK
)"
  # shellcheck disable=SC2016  # expands on the box
  printf '%s' '{ printf "#newest\t%s\t%s\n" "${F##*/}" "$(stat -c %s -- "$F")"; nice -n 19 ionice -c 3 grep -a -b -E "genlock-fifo audit '"'"'|\] jxs-source '"'"'[^'"'"']*'"'"': fps=" -- "$F" | nice -n 19 ionice -c 3 awk -v K=40 -v CAP=200 -v JCAP=2000 '"'"
  printf '%s' "$prog" | sed "s/'/'\"'\"'/g"
  printf '%s' "'"'; }'
}

# strih_log_remote_cmd <platform> <op> [arg] -> stdout: the REMOTE command string for one read, or
# nothing (return 0) for an unknown platform/op or a non-numeric `since` mark. `tail` clamps a
# non-numeric count to 400, `headtail` to 500 (the audit's default) -- never spliced into a remote
# shell/PS payload unvalidated.
strih_log_remote_cmd() {
  local platform="${1:-}" op="${2:-}" arg="${3:-}" n ps
  case "$op" in
    tail) n="$(ps_clamp_numeric "$arg" 400)" ;;
    headtail) n="$(ps_clamp_numeric "$arg" 500)" ;;
    since)
      case "$arg" in '' | *[!0-9]*) return 0 ;; esac
      n="$arg"
      ;;
    count) n="" ;;
    ident | session | dantehead) n="" ;;
    *) return 0 ;;
  esac
  case "$platform" in
    linux)
      local newest='F=$(ls -t ~/.config/obs-studio/logs/*.txt 2>/dev/null | head -1); [ -n "$F" ] && '
      case "$op" in
        # issue 1534: the newest log's name + byte size (a `stat`, never a read) and the whole-session
        # genlock filter (strih_log_session_filter_text). Linux only: a Windows box gets no command.
        ident) printf '%s' "${newest}"'printf "%s\t%s\n" "${F##*/}" "$(stat -c %s -- "$F")"'; return 0 ;;
        session) printf '%s' "${newest}$(strih_log_session_filter_text)"; return 0 ;;
        # issue 1569 (owner 1.12.2026): the log's first Dante start / status lines, numbered -- the OBS
        # start settle the program-audio gate measures its session from (grep -m stops at the head).
        dantehead) printf '%s' "${newest}nice -n 19 grep -a -n -m 60 -e 'dante-input start:' -e 'dante-input status:' \"\$F\""; return 0 ;;
      esac
      case "$op" in
        tail) printf '%s' "${newest}nice -n 19 tail -n ${n} \"\$F\"" ;;
        headtail) printf '%s' "${newest}{ nice -n 19 head -n 600 \"\$F\"; nice -n 19 tail -n ${n} \"\$F\"; }" ;;
        since) printf '%s' "${newest}nice -n 19 tail -n +$((10#$n + 1)) \"\$F\"" ;; # 10#: a zero-padded mark is decimal
        count) printf '%s' "${newest}nice -n 19 wc -l < \"\$F\"" ;;
      esac
      ;;
    windows)
      case "$op" in ident | session | dantehead) return 0 ;; esac
      # Verbatim from the consumers that owned them: count/since = qr-align.sh's Get-ChildItem form;
      # tail = the gc/gci form mv-reverify-escalate.sh + ndi-cadence-heal.sh used; headtail =
      # rig-health-audit.py's _windows_obs_log_tail_cmd PowerShell.
      local newest='Get-ChildItem "$env:APPDATA\obs-studio\logs\*.txt" | Sort-Object LastWriteTime -Descending | Select-Object -First 1'
      case "$op" in
        tail) ps="gc (gci \$env:APPDATA\\obs-studio\\logs\\*.txt | sort LastWriteTime | select -last 1).FullName -Tail $n" ;;
        headtail) ps="\$l = Get-ChildItem \$env:APPDATA\\obs-studio\\logs\\*.txt | Sort-Object LastWriteTime -Descending | Select-Object -First 1; Get-Content \$l.FullName -TotalCount 600; Get-Content \$l.FullName -Tail $n" ;;
        since) ps="Get-Content ($newest) | Select-Object -Skip $n" ;;
        count) ps="(Get-Content ($newest)).Count" ;;
      esac
      local enc
      enc="$(ps_encoded_command "$ps")"
      # An empty encode (iconv/base64 absent) -> no command -> an empty read, never an abort.
      [ -n "$enc" ] || return 0
      printf '%s' "powershell -NoProfile -NonInteractive -EncodedCommand $enc"
      ;;
  esac
  return 0
}

# _strih_log_run <host> <user> <pw> <timeout_s> <remote-cmd> -> the remote command's stdout, or
# nothing. Always returns 0.
_strih_log_run() {
  local host="$1" user="$2" pw="$3" tmo="$4" rcmd="$5"
  [ -n "$host" ] && [ -n "$rcmd" ] || return 0
  case "$tmo" in '' | *[!0-9]*) tmo=20 ;; esac
  sshpass -p "$pw" timeout "$tmo" ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o LogLevel=ERROR -o ConnectTimeout=8 "${user}@${host}" "$rcmd" 2>/dev/null || true
  return 0
}

# _strih_log_read <host> <user> <pw> <op> <arg> <timeout_s> -> resolve the platform, build, run.
_strih_log_read() {
  local host="$1" user="$2" pw="$3" op="$4" arg="$5" tmo="$6" rcmd
  rcmd="$(strih_log_remote_cmd "$(strih_platform "$host")" "$op" "$arg")"
  _strih_log_run "$host" "$user" "$pw" "$tmo" "$rcmd"
}

strih_log_line_count() {
  _strih_log_read "${1:-}" "${2:-}" "${3:-}" count "" "${4:-${STRIH_LOG_READ_TIMEOUT:-20}}"
}

strih_log_since_line() {
  _strih_log_read "${1:-}" "${2:-}" "${3:-}" since "${4:-}" "${5:-${STRIH_LOG_READ_TIMEOUT:-20}}"
}

# issue 1534: the newest log's `name<TAB>bytes` (ident) and the whole-session genlock filter (session).
strih_log_ident() {
  _strih_log_read "${1:-}" "${2:-}" "${3:-}" ident "" "${4:-${STRIH_LOG_READ_TIMEOUT:-20}}"
}

strih_log_session() {
  _strih_log_read "${1:-}" "${2:-}" "${3:-}" session "" "${4:-${STRIH_LOG_READ_TIMEOUT:-20}}"
}

# issue 1569: the newest log's first `dante-input start:` / `status:` lines, `grep -n` numbered (Linux only).
strih_log_dante_head() {
  _strih_log_read "${1:-}" "${2:-}" "${3:-}" dantehead "" "${4:-${STRIH_LOG_READ_TIMEOUT:-20}}"
}

strih_log_tail() {
  _strih_log_read "${1:-}" "${2:-}" "${3:-}" tail "${4:-}" "${5:-${STRIH_LOG_READ_TIMEOUT:-20}}"
}
