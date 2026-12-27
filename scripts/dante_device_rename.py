#!/usr/bin/env python3
"""issue 1570: rename ONE box's OBS program Dante device in place (`strih-obs` -> `strih-pp-obs` / `strih-snv-obs`).

Prints the plan by default and changes nothing. `--apply` changes, `--back` restores what an apply wrote.
The command line comes from the box facts (scripts/lib/dante-device-rename.sh: dante_device_rename_cmd);
never write it by hand. Two parts, one box each time, the home part first and back in the reverse order:

  --part home    as the OBS user (whose HOME the OBS user unit really gets): ~/.camera-box/dante-input.toml,
                 its `name` line only. dlink's saved state (dante-input.state.toml beside it) is READ ONLY.
  --part system  as root (sudo): the seed manifest's `program_audio_dante` label and dtray's device marker +
                 record. Only after the home part (the TOML must already carry the new name).

Before any change, and all of it again right before the write: the hostname, no `obs` process, the OBS user
unit neither active nor activating (unreadable = running), the installed obs release one of ALLOWED_OBS_TAGS,
the HOME OBS gets (home part), every file exactly the expected shape with the old name, and no other place
holding it. One run at a time (a lock held for the whole run, the plan included; the plan creates nothing).
Each changed file is backed up (fsynced, with its journal dirs, before the first write), replaced atomically
with its owner and mode, read back; a failed step or a SIGINT / SIGTERM / SIGHUP restores this run's own files.
A signal is only recorded: the run stops at its next step boundary, never inside a step or a restore. After a
crash (SIGKILL, power) `--back` restores what changed and accepts what did not. Exit codes: 0 done, 1 failed or interrupted and restored, 2 refused or stopped (nothing changed), 3 a restore
failed (the backups kept), 4 bad arguments or an unexpected error. It never starts or stops anything, never runs setup-strih, never touches the network, DHCP, the
intercom, dsync or dlink's state file. Seam: DANTE_RENAME_ROOT (tests) prefixes every absolute path.
"""
import argparse
import fcntl
import hashlib
import json
import os
import pwd
import re
import signal
import subprocess
import sys
import time
import tomllib

# The obs releases whose dante-input dstack read for this rename (plugin.c + config.rs, dlink v0.6.218; the
# same config.rs in v0.4.68; v0.4.82 = commit 91fbaaf, dlink v0.6.264, issue 1570 comment 7558904105: the same
# config path, the state file beside it, the config name winning over a state whose config_name is the old one).
# Another release = ask dstack first.
ALLOWED_OBS_TAGS = ("v0.4.64", "v0.4.68", "v0.4.82")
OBS_RELEASE_FILE = "/opt/obs-genlock/OBS_RELEASE.txt"
WRAPPER = "/usr/local/bin/strih-obs-start.sh"
SEED_MANIFEST = "/opt/camera-box/strih-seed.json"
DTRAY_DEVICES_DIR = "/etc/dstack/devices"
DTRAY_RECORD = "/usr/local/share/dtray/devices"
SYSTEM_JOURNALS = "/var/lib/camera-box/dante-device-rename"   # its parent: setup-strih makes it, the system part may
HOME_JOURNALS = ".camera-box/dante-device-rename"
TOML_REL = ".camera-box/dante-input.toml"
STATE_NAME = "dante-input.state.toml"   # dstack: the default, next to the TOML, when `state_file` is unset
TOML_HEADER = ("# ~/.camera-box/dante-input.toml -- written by camera-box setup-strih step 13 (issue 1485); "
               "every run rewrites it")
TOML_KEYS = {"name", "iface", "network_rate", "rx", "arc_port", "cmc_port", "flows_port", "network_latency_ms",
             "receive_buffer_ms", "tx", "tx_track", "rx_stamp_margin_ms", "rx_work_margin_ms", "subscribe"}
# the home dirs that could hold the device name (the obs collection, dtray's and dlink's own config); logs excluded
SCAN_DIRS = (".camera-box", ".config/obs-studio/basic", ".config/dtray", ".config/dlink")
SCAN_MAX_BYTES = 64 * 1024 * 1024
# a wrapper line that could change the user or HOME OBS starts with
# (its own `sudo -n systemctl restart` of the housekeeping timer runs one command as root, not OBS)
WRAPPER_RISKS = re.compile(r"HOME=|\bsudo\s+(-\S+\s+)*-u\b|\brunuser\b|\bsu\s+-|\bsetpriv\b|\bpkexec\b|"
                           r"\bmachinectl\b|\benv\s+-i\b|\bchroot\b|\bsystemd-run\b")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")


class Refuse(Exception):
    """A precondition failed: nothing (more) is changed."""


class Interrupted(BaseException):
    """A SIGINT / SIGTERM / SIGHUP while files change: this run's files are restored."""


STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


STOP = []   # the stop signals received, in order; the handler only records (never raises mid-step)


def _record(signum, _frame):
    STOP.append(signal.Signals(signum).name)


def stop_point():
    """A step boundary: stop here when a signal came."""
    if STOP:
        raise Interrupted(STOP[0])


def say(msg):
    """Print; a gone terminal (EIO after the ssh session dropped, a closed pipe) never stops the run."""
    try:
        print(msg, flush=True)
    except OSError:
        try:
            fd = os.open(os.devnull, os.O_WRONLY)
            os.dup2(fd, sys.stdout.fileno())
            os.close(fd)
            sys.stdout.flush()
        except (OSError, ValueError):
            pass


def root_path(p):
    return os.environ.get("DANTE_RENAME_ROOT", "") + p


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_bytes(path, what):
    try:
        if os.path.islink(path):
            raise Refuse(f"{what} {path} is a symlink")
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise Refuse(f"{what} {path} cannot be read: {e.strerror}") from None


def run(cmd):
    """(rc, stdout) of CMD; rc 127 when it cannot run. stderr is dropped (it is never needed for a decision)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""
    return r.returncode, r.stdout


def whole_word(name):
    return re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(name) + r"(?![A-Za-z0-9_-])")


# --- the box checks -------------------------------------------------------------------------------------------

def check_host(want):
    rc, out = run(["hostname"])
    got = out.strip()
    if rc != 0 or got != want:
        raise Refuse(f"this is not {want} (hostname reads '{got or '?'}')")
    say(f"OK   hostname {got}")


def check_obs_stopped(user, unit, as_root):
    rc, out = run(["pgrep", "-x", "obs"])
    if rc == 0:
        raise Refuse(f"OBS is running (pgrep -x obs: {' '.join(out.split())}) -- stop it through {unit} first")
    if rc != 1:
        raise Refuse(f"whether OBS runs cannot be read (pgrep rc {rc}): counted as running")
    state = unit_prop(user, unit, "ActiveState", as_root)
    if state not in ("inactive", "failed"):
        raise Refuse(f"the user unit {unit} is '{state or 'unreadable'}' -- only inactive or failed counts as stopped")
    say(f"OK   no obs process, {unit} {state}")


def unit_cmd(user, as_root):
    return ["systemctl", "--user", "-M", f"{user}@"] if as_root else ["systemctl", "--user"]


def unit_prop(user, unit, prop, as_root):
    """One property of the user unit, read on its own (never several at once: the values cannot be told apart)."""
    rc, out = run(unit_cmd(user, as_root) + ["show", unit, "-p", prop, "--value"])
    return out.rstrip("\n") if rc == 0 else None


def check_obs_release():
    path = root_path(OBS_RELEASE_FILE)
    text = read_bytes(path, "the obs release file").decode("utf-8", "replace")
    tags = [line[4:].strip() for line in text.splitlines() if line.startswith("tag=")]
    if len(tags) != 1 or tags[0] not in ALLOWED_OBS_TAGS:
        raise Refuse(f"{path}: the installed obs release is {tags or 'unreadable'}; this rename is checked by dstack for "
                     f"{' / '.join(ALLOWED_OBS_TAGS)} only")
    say(f"OK   obs release {tags[0]} ({path})")
    return tags[0]


def check_home(home, unit):
    """The HOME the OBS user unit really gets is HOME: the unit and its wrapper change neither HOME nor the user."""
    if os.environ.get("HOME") != home:
        raise Refuse(f"this program's HOME is not the passwd home {home} of the user who runs it")
    rc, out = run(["systemctl", "--user", "show-environment"])
    homes = [line[5:] for line in out.splitlines() if line.startswith("HOME=")] if rc == 0 else []
    if homes != [home]:
        raise Refuse("the user manager's HOME is not readable as exactly the passwd home (its value is not printed)")
    load = unit_prop(None, unit, "LoadState", False)
    if load != "loaded":
        raise Refuse(f"the user unit {unit} is '{load or 'unreadable'}', not loaded")
    env = unit_prop(None, unit, "Environment", False)
    if env is None:
        raise Refuse(f"{unit}: Environment cannot be read")
    names = []
    for tok in env.split():
        m = re.match(r"^\"?([A-Za-z_][A-Za-z0-9_]*)=", tok)
        if m:
            names.append(m.group(1))
    if any(n in ("HOME", "USER", "LOGNAME", "XDG_CONFIG_HOME") for n in names):
        raise Refuse(f"{unit}: its Environment sets one of HOME / USER / LOGNAME / XDG_CONFIG_HOME (names: {' '.join(names)})")
    for prop, ok in (("EnvironmentFiles", ("",)), ("UnsetEnvironment", ("",)), ("User", ("",)), ("Group", ("",)),
                     ("RootDirectory", ("",)), ("WorkingDirectory", ("", home, "!" + home, "-" + home, "~", "!~"))):
        v = unit_prop(None, unit, prop, False)
        if v is None or v not in ok:
            what = "unreadable" if v is None else f"set ({v})"
            raise Refuse(f"{unit}: {prop} is {what} -- the HOME OBS gets is not shown")
    ex = unit_prop(None, unit, "ExecStart", False)
    want = f"{{ path={WRAPPER} ; argv[]={WRAPPER} ;"
    if not ex or not ex.startswith(want) or ex.count("path=") != 1:
        raise Refuse(f"{unit}: ExecStart is not exactly {WRAPPER} with no argument")
    text = read_bytes(root_path(WRAPPER), "the OBS wrapper").decode("utf-8", "replace")
    risky = sorted({m.group(0).strip() for line in text.splitlines() if not line.lstrip().startswith("#")
                    for m in WRAPPER_RISKS.finditer(line)})
    if risky:
        raise Refuse(f"{WRAPPER} carries {risky}: the HOME / user OBS starts with is not shown")
    say(f"OK   {unit}: HOME {home} (user manager + passwd), its Environment sets {' '.join(names) or 'nothing'}, "
        f"ExecStart {WRAPPER} changes neither HOME nor the user")


# --- the home part --------------------------------------------------------------------------------------------

def toml_problems(text, old, expect):
    """Why TEXT is not exactly the dante-input.toml with OLD as its name (a list; empty = it is)."""
    probs = []
    lines = text.split("\n")
    if not lines or lines[0] != TOML_HEADER:
        probs.append("its first line is not setup-strih's header")
    names = [i for i, line in enumerate(lines) if re.match(r"^\s*name\s*=", line)]
    if len(names) != 1 or lines[names[0]] != f'name = "{old}"':
        probs.append(f'it has not exactly one line name = "{old}"')
    if any(re.match(r"^\s*state_file\s*=", line) for line in lines):
        probs.append("it sets state_file: the saved state's path is then not proven")
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        return probs + [f"it is not TOML ({e})"]
    extra = sorted(set(doc) - TOML_KEYS)
    if extra:
        probs.append(f"it has keys this rename does not know: {extra}")
    for line in expect:
        if lines.count(line) != 1:
            probs.append(f"it does not carry the facts' line '{line}' exactly once")
    if len(whole_word(old).findall(text)) != 1:
        probs.append(f"the old name {old} is in it more than once")
    return probs


def state_check(path, old):
    """dlink's saved state, read only: (description, fingerprint). Refuse when the new name could lose."""
    if os.path.lexists(path):
        data = read_bytes(path, "dlink's saved state")
        try:
            doc = tomllib.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
            raise Refuse(f"dlink's saved state {path} is unreadable ({e}): ask dstack before the rename") from None
        got = doc.get("config_name")
        if got != old:
            raise Refuse(f"dlink's saved state {path} has config_name {got!r}, not '{old}': the old name could stay or "
                         "another rule applies -- ask dstack; that file is never edited, copied or deleted here")
        return f"present, config_name = '{old}' (the new config name wins at the first start; read only)", \
            state_fingerprint(path)
    return "absent (the config decides the name at the next start; nothing is written then)", (False,)


def scan_others(home, old, skip):
    hits, word = [], whole_word(old)
    for rel in SCAN_DIRS:
        top = os.path.join(home, rel)
        if not os.path.isdir(top):
            continue
        for d, dirs, files in os.walk(top, onerror=lambda e: hits.append(f"{e.filename} (unreadable)")):
            dirs[:] = sorted(x for x in dirs if not (rel == ".camera-box" and x == "dante-device-rename"))
            for f in sorted(files):
                p = os.path.join(d, f)
                if p in skip or os.path.islink(p):
                    continue
                try:
                    if os.path.getsize(p) > SCAN_MAX_BYTES:
                        hits.append(f"{p} (too big to read)")
                        continue
                    with open(p, "rb") as fh:
                        if word.search(fh.read().decode("utf-8", "replace")):
                            hits.append(p)
                except OSError:
                    hits.append(f"{p} (unreadable)")
    return hits


def home_plan(a, home):
    toml = os.path.join(home, TOML_REL)
    state = os.path.join(os.path.dirname(toml), STATE_NAME)
    data = read_bytes(toml, "the device config")
    st = os.lstat(toml)
    if st.st_uid != os.geteuid():
        raise Refuse(f"{toml} is not owned by the user who runs this")
    text = data.decode("utf-8", "replace")
    probs = toml_problems(text, a.old, a.expect)
    if probs:
        raise Refuse(f"{toml} is not the expected file: " + "; ".join(probs))
    others = scan_others(home, a.old, {toml, state})
    if others:
        raise Refuse(f"the old name {a.old} is also in {others}: not a file this rename knows")
    new_text = text.replace(f'name = "{a.old}"', f'name = "{a.new}"', 1)
    desc, fp = state_check(state, a.old)
    say(f"OK   {toml}: name = \"{a.old}\" -> \"{a.new}\", no other line changes")
    tx = [line for line in text.split("\n") if re.match(r"^(tx|tx_track)\s*=", line)]
    say(f"     tx lines (kept as they are): {tx or 'none'}")
    say(f"OK   dlink's saved state {state}: {desc}")
    return [("rewrite", toml, data, new_text.encode())], {"state": (state, fp)}


# --- the system part ------------------------------------------------------------------------------------------

def system_plan(a, home):
    changes = []
    toml = os.path.join(home, TOML_REL)
    if f'\nname = "{a.new}"\n' not in read_bytes(toml, "the device config").decode("utf-8", "replace"):
        raise Refuse(f"{toml} does not carry name = \"{a.new}\" yet: run the home part first")
    seed = root_path(SEED_MANIFEST)
    if os.path.lexists(seed):
        data = read_bytes(seed, "the seed manifest")
        text = data.decode("utf-8", "replace")
        want = f'"program_audio_dante": {{"device": "{a.old}"}}'
        try:
            doc = json.loads(text)
        except ValueError:
            raise Refuse(f"{seed} is not JSON") from None
        if text.count(want) != 1 or len(whole_word(a.old).findall(text)) != 1 \
                or doc.get("program_audio_dante") != {"device": a.old}:
            raise Refuse(f"{seed} does not carry the old name exactly once as {want}")
        new = text.replace(want, f'"program_audio_dante": {{"device": "{a.new}"}}')
        changes.append(("rewrite", seed, data, new.encode()))
        say(f"OK   {seed}: program_audio_dante.device '{a.old}' -> '{a.new}' (a label: the seeder reads only the key)")
    else:
        say(f"OK   {seed}: absent, nothing to change")
    ddir = root_path(DTRAY_DEVICES_DIR)
    marker, nmarker = os.path.join(ddir, a.old + ".device"), os.path.join(ddir, a.new + ".device")
    rec = root_path(DTRAY_RECORD)
    names = None
    if os.path.lexists(rec):
        data = read_bytes(rec, "dtray's record")
        names = data.decode("utf-8", "replace").split("\n")
        if names.count(a.old) != 1 or a.new in names:
            raise Refuse(f"{rec} does not list {a.old} exactly once (or lists {a.new} already)")
        changes.append(("rewrite", rec, data, "\n".join(a.new if n == a.old else n for n in names).encode()))
    if os.path.lexists(nmarker):
        raise Refuse(f"{nmarker} exists already")
    if os.path.lexists(marker):
        if names is None or os.path.islink(marker) or os.path.getsize(marker) != 0:
            raise Refuse(f"{marker} is not an empty marker of ours (dtray's record {rec} lists it)")
        changes.append(("rename", marker, b"", nmarker))
        say(f"OK   dtray: {marker} -> {nmarker}, {rec} names {a.new}")
    elif names is not None:
        raise Refuse(f"{rec} lists {a.old} but {marker} is missing")
    else:
        say("OK   dtray: no marker and no record (dtray not installed): nothing to change")
    return changes, {}


# --- applying and restoring -----------------------------------------------------------------------------------

def write_atomic(path, data, st):
    d = os.path.dirname(path)
    tmp = tmp_name(path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            if os.geteuid() == 0:
                os.fchown(f.fileno(), st.st_uid, st.st_gid)
            os.fchmod(f.fileno(), st.st_mode & 0o7777)
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise
    dfd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def read_back(path, data, st):
    now = os.lstat(path)
    with open(path, "rb") as f:
        got = f.read()
    if got != data or (now.st_mode, now.st_uid, now.st_gid) != (st.st_mode, st.st_uid, st.st_gid):
        raise OSError(f"the read-back of {path} differs (content, owner or mode)")


def fsync_dir(d):
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def tmp_name(path, pid):
    return os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.rename-{pid}")


def clean_strays(changes):
    """A killed run's temp files of exactly these files (`.<name>.rename-<pid>`, a regular file) are removed."""
    for _kind, path, _before, _after in changes:
        d, pat = os.path.dirname(path), re.compile(r"^\." + re.escape(os.path.basename(path)) + r"\.rename-[0-9]+$")
        for f in sorted(os.listdir(d)):
            p = os.path.join(d, f)
            if pat.match(f) and os.path.isfile(p) and not os.path.islink(p):
                os.unlink(p)
                say(f"     removed a killed run's temp file {p}")


def apply(changes, jdir, extra):
    journal, done = {"files": [], "extra": extra, "pid": os.getpid(), "applied": False}, []
    clean_strays(changes)
    os.mkdir(jdir, mode=0o700)
    for kind, path, before, after in changes:
        st = os.lstat(path)
        bak = os.path.join(jdir, f"{len(journal['files'])}.bak")
        with open(bak, "wb") as f:
            f.write(before)
            f.flush()
            os.fsync(f.fileno())
        journal["files"].append({"kind": kind, "path": path, "to": after if kind == "rename" else None,
                                 "backup": bak, "before": sha(before),
                                 "after": sha(before if kind == "rename" else after),
                                 "mode": st.st_mode, "uid": st.st_uid, "gid": st.st_gid})
    write_journal(jdir, journal)
    for d in (jdir, os.path.dirname(jdir), os.path.dirname(os.path.dirname(jdir))):
        fsync_dir(d)   # the backups and the journal survive a power loss before the first write
    try:
        stop_point()
        for kind, path, before, after in changes:
            st = os.lstat(path)
            if kind == "rename":
                done.append((kind, path, before, after, st))   # first: the restore handles a rename that never ran
                os.rename(path, after)
                read_back(after, before, st)
            else:
                done.append((kind, path, before, after, st))
                write_atomic(path, after, st)
                read_back(path, after, st)
            say(f"DONE {path}{' -> ' + after if kind == 'rename' else ''}")
            stop_point()
        journal["applied"] = True
        write_journal(jdir, journal)
    except BaseException as e:
        failed = restore(done)   # before any print: a gone terminal must not cost the restore
        if isinstance(e, Interrupted):
            say(f"INTERRUPTED ({e}) -- this run's files restored")
        elif isinstance(e, OSError):
            say(f"FAIL {e} -- this run's files restored")
        else:
            say(f"ERROR: unexpected {type(e).__name__}: {e} -- this run's files restored")
        if failed:
            say(f"RESTORE FAILED for {failed}: the backups are in {jdir}")
            return 3
        os.rename(jdir, jdir + ".restored")
        say(f"RESTORED: every file is as it was (journal {jdir}.restored)")
        if isinstance(e, (Interrupted, OSError)):
            return 1
        raise
    say(f"APPLIED (journal + backups: {jdir})")
    return 0


def restore(done):
    failed = []
    for kind, path, before, after, st in reversed(done):
        try:
            if kind == "rename":
                if os.path.lexists(after):
                    os.rename(after, path)
                read_back(path, before, st)
            else:
                write_atomic(path, before, st)
                read_back(path, before, st)
            say(f"     restored {path}")
        except OSError as e:
            failed.append(f"{path} ({e})")
    return failed


def write_journal(jdir, journal):
    tmp = os.path.join(jdir, "journal.json.new")
    with open(tmp, "w") as f:
        json.dump(journal, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(jdir, "journal.json"))


def entry_now(e):
    """`changed` (the file is what the run wrote), `unchanged` (still as before it) or None (anything else)."""
    if e["kind"] == "rename":
        at_to, at_path = os.path.lexists(e["to"]), os.path.lexists(e["path"])
        if at_to and not at_path and sha(read_bytes(e["to"], "the changed file")) == e["after"]:
            return "changed"
        if at_path and not at_to and sha(read_bytes(e["path"], "the file")) == e["before"]:
            return "unchanged"
        return None
    now = sha(read_bytes(e["path"], "the changed file"))
    return "changed" if now == e["after"] else "unchanged" if now == e["before"] else None


def go_back(jbase, a):
    runs = sorted(d for d in (os.listdir(jbase) if os.path.isdir(jbase) else [])
                  if d.startswith(a.new + "-") and not d.endswith(".restored"))
    if not runs:
        raise Refuse(f"no journal of an applied rename to {a.new} in {jbase}")
    jdir = os.path.join(jbase, runs[-1])
    try:
        with open(os.path.join(jdir, "journal.json")) as f:
            j = json.load(f)
    except (OSError, ValueError) as e:
        raise Refuse(f"the journal in {jdir} is unreadable ({e})") from None
    complete = bool(j.get("applied"))
    plan = []
    for e in j["files"]:
        now = entry_now(e)
        bak = read_bytes(e["backup"], "the backup")
        if sha(bak) != e["before"]:
            raise Refuse(f"the backup {e['backup']} changed: nothing is restored")
        if now is None or (complete and now != "changed"):
            raise Refuse(f"{e['path']} changed since the rename (neither what it wrote nor what was before): "
                         "nothing is restored")
        if now == "changed":
            plan.append((e, bak))
        else:
            say(f"OK   {e['path']}: never changed by that run")
    if not complete:
        say(f"the run in {jdir} did not complete (killed?): {len(plan)} of {len(j['files'])} file(s) changed, "
            "the rest never were")
    state = j["extra"].get("state")
    if state:
        if state_fingerprint(state[0]) != tuple(state[1]):
            raise Refuse(f"dlink's saved state {state[0]} is not as it was before the rename (OBS may have started "
                         "under the new name): ask dstack before going back")
    for e, bak in plan:
        say(f"PLAN restore {e['path']}" + (f" (from {e['to']})" if e["kind"] == "rename" else ""))
    if not plan:
        say("PLAN nothing to restore")
    if not a.apply_back:
        say("PLAN only: run again with --back --apply to restore")
        return 0
    stop_point()   # the last point a signal stops the way back; the restore itself always completes
    done = [(e["kind"], e["path"], bak, e["to"], os.stat_result((e["mode"], 0, 0, 0, e["uid"], e["gid"], 0, 0, 0, 0)))
            for e, bak in plan]
    failed = restore(done)
    if failed:
        say(f"RESTORE FAILED for {failed}: the backups stay in {jdir}")
        return 3
    for e in j["files"]:   # a killed run's own temp files (its pid in their names)
        tmp = tmp_name(e["path"], j.get("pid"))
        if os.path.lexists(tmp):
            os.unlink(tmp)
            say(f"     removed the killed run's temp file {tmp}")
    os.rename(jdir, jdir + ".restored")
    say("RESTORED")
    return 0


def state_fingerprint(path):
    """dlink's saved state as it is now, read only: (False,) when absent."""
    if not os.path.lexists(path):
        return (False,)
    data = read_bytes(path, "dlink's saved state")
    st = os.stat(path)
    return (True, st.st_size, st.st_mtime_ns, sha(data))


# --- main -----------------------------------------------------------------------------------------------------

class _Args(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(4, f"{self.prog}: error: {message}\n")


def make_dir(path, mode):
    """mkdir PATH with exactly MODE (never the umask's); an existing one (another run made it first) is fine."""
    try:
        os.mkdir(path, mode)
    except FileExistsError:
        return
    os.chmod(path, mode)


def make_jbase(jbase, part):
    """The journal dir of a change. Its parent must exist, except the system part's own /var/lib/camera-box (root's,
    0755, the path setup-strih makes; a box without the intercom hub may lack it). Anything else: refused."""
    parent = os.path.dirname(jbase)
    if not os.path.isdir(parent):
        if part != "system" or parent != root_path(os.path.dirname(SYSTEM_JOURNALS)) \
                or not os.path.isdir(os.path.dirname(parent)):
            raise Refuse(f"{parent} does not exist: not the box this rename knows")
        make_dir(parent, 0o755)
        say(f"     created {parent} (0755, the system part's journal parent)")
    make_dir(jbase, 0o700)


def lock(path, create):
    """An exclusive lock on PATH until main ends (fd kept open); None when PATH is absent and not CREATEd; Refuse
    while another run holds it."""
    try:
        fd = os.open(path, (os.O_RDWR | os.O_CREAT) if create else os.O_RDONLY, 0o600)
    except FileNotFoundError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise Refuse(f"another rename runs on this box (it holds {path})") from None
    return fd


def parse(argv):
    ap = _Args(description=__doc__.split("\n")[0])
    ap.add_argument("--part", choices=("home", "system"), required=True)
    ap.add_argument("--host", required=True, help="the box (its hostname)")
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--obs-user", required=True, help="the OBS user (the system part reads its unit and TOML)")
    ap.add_argument("--unit", default="strih-obs.service")
    ap.add_argument("--expect", action="append", default=[], help="a line the TOML must carry (from the facts)")
    ap.add_argument("--apply", action="store_true", help="change (default: print the plan only)")
    ap.add_argument("--back", action="store_true", help="restore what the last --apply of this part wrote")
    a = ap.parse_args(argv)
    for n in (a.old, a.new):
        if not NAME_RE.match(n) or not n.endswith("-obs"):
            ap.error(f"'{n}' is not a program Dante device name")
    if a.old == a.new:
        ap.error("--old and --new are the same name: nothing to rename")
    a.apply_back = a.back and a.apply
    return a


def main(argv=None):
    a = parse(argv)
    locks = []
    STOP.clear()
    old = {sg: signal.signal(sg, _record) for sg in STOP_SIGNALS}   # from here a signal only stops at a boundary
    try:
        pw = pwd.getpwuid(os.geteuid())
        if a.part == "home":
            if os.geteuid() == 0 or pw.pw_name != a.obs_user:
                raise Refuse(f"the home part runs as the OBS user {a.obs_user} (never root): its HOME is the one OBS gets")
            home = root_path(pw.pw_dir)
        else:
            home = root_path(pwd.getpwnam(a.obs_user).pw_dir)
        as_root = a.part == "system"
        home_jbase = os.path.join(home, HOME_JOURNALS)
        jbase = home_jbase if a.part == "home" else root_path(SYSTEM_JOURNALS)
        say(f"issue 1570: rename the Dante device {a.old} -> {a.new} on {a.host}, {a.part} part"
            f"{' (the way back)' if a.back else ''} -- {'CHANGES' if a.apply else 'plan only, nothing changes'}")
        check_host(a.host)
        stop_point()
        # one run at a time: a change creates the journal dir (its parent must exist: no guessed tree) and the lock;
        # a plan creates nothing and takes the lock only when one exists
        if a.apply:
            make_jbase(jbase, a.part)
        locks.append(lock(os.path.join(jbase, ".lock"), create=a.apply))
        if a.part == "system":   # the home part's lock too, when it ever ran (read only: it is the user's file)
            locks.append(lock(os.path.join(home_jbase, ".lock"), create=False))
        check_obs_stopped(a.obs_user, a.unit, as_root)
        check_obs_release()
        if a.part == "home":
            check_home(pw.pw_dir, a.unit)
        stop_point()
        if a.back:
            if a.part == "home" and os.path.lexists(os.path.join(root_path(DTRAY_DEVICES_DIR), a.new + ".device")):
                raise Refuse("the system part is still applied (dtray's marker of the new name): go back there first")
            return go_back(jbase, a)
        changes, extra = (home_plan if a.part == "home" else system_plan)(a, home)
        if not a.apply:
            say("PLAN only: run again with --apply to change")
            return 0
        if not changes:
            say("nothing to change")
            return 0
        # all of it again right before the write: the box, OBS, the release, HOME, every file and dlink's state
        check_host(a.host)
        check_obs_stopped(a.obs_user, a.unit, as_root)
        check_obs_release()
        if a.part == "home":
            check_home(pw.pw_dir, a.unit)
        again, extra2 = (home_plan if a.part == "home" else system_plan)(a, home)
        if again != changes or extra2 != extra:
            raise Refuse("a file or dlink's saved state changed between the two reads: nothing is changed")
        stop_point()
        return apply(changes, os.path.join(jbase, f"{a.new}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"), extra)
    except Interrupted as e:   # at a boundary before apply: nothing was changed, so a refusal
        say(f"STOPPED ({e}): nothing was changed")
        return 2
    except Refuse as e:
        say(f"REFUSED: {e}")
        return 2
    except Exception as e:   # noqa: BLE001 -- a bug or an unreadable place: its own exit code, never "refused"
        say(f"ERROR: unexpected {type(e).__name__}: {e}")
        return 4
    finally:
        for fd in locks:   # held for the whole run, released only here
            if fd is not None:
                os.close(fd)
        for sg, h in old.items():
            signal.signal(sg, h)


if __name__ == "__main__":
    sys.exit(main())
