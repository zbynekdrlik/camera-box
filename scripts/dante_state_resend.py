#!/usr/bin/env python3
"""issue 1553 (dstack#524): the `resend_from` key of dlink's state file `dante-input.state.toml`.

dstack v0.6.264 asks a source device again for a lost packet when the receiving device's STATE file names it
in `resend_from` (crates/dstack/src/device.rs `DeviceState::resend_from`, read at start on the normal timing
profile). The state file is dlink's: `deny_unknown_fields`, `name` / `rx` / `tx` required, rewritten whole
(temp + rename, no comments) on a controller change. camera-box owns exactly ONE key of it.

  render STATE --name DEV --rx LABEL... [--tx LABEL...] --resend NAMES|none
      prints the file to write on stdout (exit 0), or exits
        10  our own file (it carries HEADER) and the fact is none: remove it (no file = what dlink derives),
        11  the file already is as wanted: leave it alone (never touch the mode / owner of a dlink file),
        12  no file and none: nothing to do,
        1   refused (a symlink, not a regular file, unreadable, not TOML, a shape the line scanner refuses,
            or an edit that would change anything but the key), the reason on stderr.
      No file + a link: the file dlink would derive with no file (name, config_name, rx, tx) + `resend_from`,
      with HEADER first. Our file (HEADER first: dlink's save drops comments) is rendered again from the
      config, so a site relabel still applies. A dlink-owned file gets ONLY the key upserted or removed;
      the result is re-parsed and must equal the old file with only that key changed.
  check STATE --resend NAMES|none
      prints `ok <text>` or `bad <text>` (verify item 9), exit 0.

stdlib only (tomllib reads; the edit is a line edit, verified by re-parsing).
"""
import argparse
import json
import os
import stat
import sys
import tomllib

HEADER = ("# ~/.camera-box/dante-input.state.toml -- created by camera-box setup-strih step 13 (issue 1553) for "
          "resend_from; dlink rewrites it without this line on a Dante Controller change")
KEY = "resend_from"
EXIT_REMOVE, EXIT_UNCHANGED, EXIT_NOTHING = 10, 11, 12


class Refused(Exception):
    pass


def read_state(path):
    """The file's text, or None when absent. Never follows a symlink."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise Refused("%s is a symlink: refused (never written through)" % path)
    if not stat.S_ISREG(st.st_mode):
        raise Refused("%s is not a regular file: refused" % path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        raise Refused("%s: cannot open: %s" % (path, e))
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise Refused("%s is not a regular file: refused" % path)
        data = f.read()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("%s is not UTF-8: refused" % path)


def parse(text, path):
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refused("%s is not TOML (%s): refused, left as it is (dlink refuses it too)" % (path, e))


def names(value):
    return [] if value == "none" else [n.lower() for n in value.split()]


def toml_str(s):
    return json.dumps(s, ensure_ascii=True)   # a JSON string of ASCII is a valid TOML basic string


def toml_list(items):
    return "[" + ", ".join(toml_str(i) for i in items) + "]"


def statements(text):
    """Split TOML text into logical statements: (first line, last line, kind, key). kind = header | key |
    other (blank, comment). A value that spans lines (an array) is one statement. Strings are scanned so a
    bracket inside one never counts; a multi-line string is refused (dlink never writes one)."""
    lines = text.split("\n")
    out = []
    i = 0
    while i < len(lines):
        first = i
        stripped = lines[i].strip()
        if not stripped or stripped.startswith("#"):
            out.append((i, i, "other", None))
            i += 1
            continue
        if stripped.startswith("["):
            out.append((i, i, "header", None))
            i += 1
            continue
        key = stripped.split("=", 1)[0].strip()
        depth = 0
        while True:
            depth = _scan(lines[i], depth)
            if depth == 0 or i + 1 >= len(lines):
                break
            i += 1
        if depth != 0:
            raise Refused("an unterminated value at line %d" % (first + 1))
        out.append((first, i, "key", key))
        i += 1
    return lines, out


def _scan(line, depth):
    j = 0
    while j < len(line):
        c = line[j]
        if line.startswith('"""', j) or line.startswith("'''", j):
            raise Refused("a multi-line string: a shape this tool does not edit")
        if c == '"':
            j += 1
            while j < len(line) and line[j] != '"':
                j += 2 if line[j] == "\\" else 1
            if j >= len(line):
                raise Refused("an unterminated string")
        elif c == "'":
            k = line.find("'", j + 1)
            if k < 0:
                raise Refused("an unterminated string")
            j = k
        elif c == "#":
            break
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        j += 1
    return depth


def upsert(text, value_names):
    """The text with the top-level KEY line dropped and, for a non-empty list, one KEY line put after the
    last top-level key (before the first table header)."""
    lines, stmts = statements(text)
    drop = set()
    last_top = None
    for first, last, kind, key in stmts:
        if kind == "header":
            break
        if kind == "key":
            if key == KEY:
                drop.update(range(first, last + 1))
            else:
                last_top = last
    kept = []
    insert_after = None
    for n, line in enumerate(lines):
        if n in drop:
            continue
        kept.append(line)
        if n == last_top:
            insert_after = len(kept) - 1
    if value_names:
        new = "%s = %s" % (KEY, toml_list(value_names))
        if insert_after is None:
            kept.insert(0, new)
        else:
            kept.insert(insert_after + 1, new)
    return "\n".join(kept)


def fresh(args, value_names):
    return "\n".join([HEADER, "name = %s" % toml_str(args.name), "config_name = %s" % toml_str(args.name),
                      "rx = %s" % toml_list(args.rx), "tx = %s" % toml_list(args.tx or []),
                      "%s = %s" % (KEY, toml_list(value_names))]) + "\n"


def render(args):
    want = names(args.resend)
    text = read_state(args.state)
    if text is None:
        if not want:
            return EXIT_NOTHING, None
        return 0, fresh(args, want)
    old = parse(text, args.state)
    if text.startswith(HEADER + "\n"):
        if not want:
            return EXIT_REMOVE, None
        new = fresh(args, want)
        return (EXIT_UNCHANGED, None) if new == text else (0, new)
    have = old.get(KEY, [])
    if isinstance(have, list) and [str(h).lower() for h in have] == want:
        return EXIT_UNCHANGED, None   # already as wanted, whatever its position or layout: never rewritten
    new = upsert(text, want)
    expected = {k: v for k, v in old.items() if k != KEY}
    if want:
        expected[KEY] = want
    if parse(new, args.state) != expected:
        raise Refused("%s: the edit would change more than %s: refused, left as it is" % (args.state, KEY))
    return (EXIT_UNCHANGED, None) if new == text else (0, new)


def check(args):
    want = names(args.resend)
    try:
        text = read_state(args.state)
        if text is None:
            if want:
                return "bad %s is missing: no link asks again (want %s) -- re-run setup-strih.sh step 13, then restart OBS" % (
                    args.state, " ".join(want))
            return "ok no state file: every link off, as the facts declare"
        got = parse(text, args.state).get(KEY, [])
    except Refused as e:
        return "bad %s" % e
    if not isinstance(got, list) or not all(isinstance(g, str) for g in got):
        return "bad %s: %s is not a list of names" % (args.state, KEY)
    got_set = sorted({g.lower() for g in got})
    if got_set != sorted(set(want)):
        return "bad %s: %s = %s, the facts declare %s -- re-run setup-strih.sh step 13, then restart OBS" % (
            args.state, KEY, " ".join(got) or "(none)", " ".join(want) or "none")
    if want:
        return "ok %s: %s = %s" % (args.state, KEY, " ".join(want))
    return "ok %s: no %s, every link off, as the facts declare" % (args.state, KEY)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("state")
    r.add_argument("--name", required=True)
    r.add_argument("--rx", action="append", required=True)
    r.add_argument("--tx", action="append")
    r.add_argument("--resend", required=True)
    c = sub.add_parser("check")
    c.add_argument("state")
    c.add_argument("--resend", required=True)
    args = p.parse_args(argv)
    if args.cmd == "check":
        print(check(args))
        return 0
    try:
        rc, text = render(args)
    except Refused as e:
        print("dante-state: %s" % e, file=sys.stderr)
        return 1
    if text is not None:
        sys.stdout.write(text)
    return rc


if __name__ == "__main__":
    sys.exit(main())
