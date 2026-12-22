"""Parser of RouterOS `print detail` output for the venue network rules (scripts/netcfg_rules.py). Pure functions.

A read the parser does not understand raises ParseError (or is None for a cut read): UNKNOWN, never "the entry is
gone". The SNV drift check that lived here moved to mikrotik-nlm (issue 1642).
"""
import re
import shlex

END_MARKER = "=== end"
_HEADER = re.compile(r"^\s*(\d+)\s(.*)$")
_KEY = re.compile(r"^[a-z][a-z0-9-]*=")
_FLAG = re.compile(r"^[A-Z*]+$")
# a wrapped `Flags:` legend line holds only `X - NAME;` text: upper case, digits, `* ; , -` and
# spaces (a wrap may cut a name in two); a message or an unnumbered entry has lower case or `=`
_LEGEND_CONT = re.compile(r"^[A-Z0-9 *;,\-]+$")

LEGEND_LINES = 3  # the `Flags:` legend line + at most two wrapped continuation lines


class ParseError(ValueError):
    """The read is not in the shape the parser knows -- report-only UNKNOWN, never DRIFT."""


def _split_sections(raw, required):
    """raw ssh output -> {section: [lines]}, or None when the read did not reach the end marker
    or misses a `required` section (issue 1554: netcfg_rules.py passes its own list)."""
    lines = raw.replace("\r", "").split("\n")
    if END_MARKER not in (ln.strip() for ln in lines):
        return None
    out, cur = {}, None
    for ln in lines:
        s = ln.strip()
        if s.startswith("=== "):
            name = s[4:].strip()
            if name == "end":
                break
            cur = name
            out[cur] = []
            continue
        if cur is not None:
            out[cur].append(ln)
    if any(sec not in out for sec in required):
        return None
    return out


def _entry_blocks(lines):
    """Blank-line separated entry blocks of one `print detail` section.

    The `Flags:` legend (which may itself wrap, at most LEGEND_LINES lines in all) sits directly
    above entry 0 in the same block and is dropped. Any OTHER text before the first `N ...` header
    -- a table printed without index numbers, a message printed instead of the table -- is a shape
    the parser does not know (ParseError), never an empty table; so is a later block that does not
    start with a header. A table with only its legend, or nothing, is empty.
    """
    blocks, cur, pre, started = [], [], [], False
    for ln in lines:
        if not ln.strip():
            if cur:
                blocks.append(cur)
            cur = []
            continue
        if not started:
            if not _HEADER.match(ln):
                pre.append(ln)
                if (not pre[0].startswith("Flags:") or len(pre) > LEGEND_LINES
                        or (len(pre) > 1 and not _LEGEND_CONT.match(ln.strip()))):
                    raise ParseError("text before the first entry: %r" % pre[-1][:60])
                continue  # the legend, or its wrapped continuation
            started = True
        cur.append(ln)
    if cur:
        blocks.append(cur)
    for b in blocks:
        if not _HEADER.match(b[0]):
            raise ParseError("entry block without an index header: %r" % b[0][:60])
    return blocks


def parse_detail(lines):
    """`print detail` lines of one section -> [{"flags": str, "comment": str, "props": dict}].

    RouterOS wraps at 80 columns: an INDENTED line starts a new run of `key=value` tokens, a line
    with NO indent continues the previous one mid-token (a long comment is cut mid-word). RouterOS
    may also indent the rest of a property token cut mid-way (live 28.11.2026: `tagged=...,sfp-` +
    `       sfpplus2 `): an indented line whose first token has no `=` continues the cut token
    (issue 1554). Trailing spaces are no signal: some dumps have them stripped.
    The comment sits on its own `;;; ` line; values are double-quoted when they need it.
    """
    entries = []
    for block in _entry_blocks(lines):
        m = _HEADER.match(block[0])
        joined = [m.group(2)]
        for i, ln in enumerate(block[1:], start=1):
            # only after a PROPERTY line (the header run -- index, flags, a `;;; ` comment and its
            # unindented wrap -- is joined[0]); every property is `key=value`, so an indented line
            # whose first token has no `=` is the rest of a token cut mid-way
            first = ln.split(None, 1)[0] if ln.strip() else ""
            cut = len(joined) > 1 and first != "" and "=" not in first
            if ln[:1].isspace() and not cut:
                joined.append(ln)
            elif ln[:1].isspace():
                joined[-1] += ln.strip()
            else:
                joined[-1] += ln
        text = joined[0]
        flags = []
        rest = text.lstrip()
        while rest:
            word = rest.split(None, 1)[0]
            if word.startswith(";;;") or _KEY.match(word) or not _FLAG.match(word):
                break
            flags.append(word)
            rest = rest[len(word):].lstrip()
        comment = ""
        props_text = " ".join(j.strip() for j in joined[1:])
        if rest.startswith(";;;"):
            comment = rest[3:].strip()
        else:
            props_text = (rest + " " + props_text).strip()
        props = {}
        try:
            tokens = shlex.split(props_text, posix=True)
        except ValueError as exc:
            raise ParseError("unbalanced quote: %s" % exc) from exc
        last = None
        for tok in tokens:
            if "=" in tok:
                k, _, v = tok.partition("=")
                props[k] = v
                last = k
            elif last is not None:
                # print detail prints a value with spaces UNQUOTED (a renamed port:
                # `interface=sfp-sfpplus1 FOH1 audio bridge=...`, issue 1554 6.12.2026):
                # a bare word continues the previous value
                props[last] += " " + tok
        entries.append({"flags": "".join(flags), "comment": comment, "props": props})
    return entries
