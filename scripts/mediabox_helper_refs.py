#!/usr/bin/env python3
"""The repo files a script sources, imports, runs or reads (issue 1599, the helper bundle).

Read from the text, never by running it. `refs_of(tree, path)` returns {repo path: first line}.

Shell (.sh):
- `$VAR/lib/x.sh`, `${BASH_SOURCE[0]%/*}/x.sh`, `$(dirname ...)/x.py`: a path under an expansion is a
  reference wherever it stands. A directory expansion known from the file itself (VAR = its own
  directory) picks between two files of the same name; an unknown one keeps every candidate.
- `scripts/x.sh`, `x.py` with no expansion: a reference when it is a shell word of its own (a list, an
  argument, `printf 'x.py'`) or an interpreter runs it. Inside a sentence (a quoted string with a
  blank, a here-document) it is text for a person.
- a unit's bare name (`X_UNIT=x.service`): the unit on a box, unless the file builds `systemd/$unit`
  paths; then it names the repo's unit file (or its `.in` template).
- `import x` / `from x import` in an embedded Python program.
- an absolute literal path (/usr/local/bin/x.sh) is a file on a box, never this repo's.
- a directory of fact files (scripts/strih-boxes) under an expansion = every file in it.
Python (.py): imports at any depth, and string constants that name a repo file: the whole constant, or
a word of it when an interpreter runs it. Docstrings and prose constants are text.
A .txt list names files word by word (scripts/shading-release-boxes.txt). Other files carry none.

`dynamic_refs(tree, path)` lists the lines whose file name is built at run time, so no reader can
resolve them: the bundle's boundary file must answer for each one (scripts/mediabox_helpers.py).
"""
import ast
import posixpath
import re

EXTENSIONS = (".sh", ".py", ".pin", ".txt", ".env", ".json", ".toml", ".tsv", ".conf", ".in",
              ".service", ".timer", ".ps1", ".c", ".cpp", ".h", ".hpp", ".png", ".svg", ".ahk", ".example",
              ".target", ".path", ".control", ".md", ".rules", ".link", ".slice")
# a unit's bare name is the unit on a box (`systemctl restart x.service`), never the file
UNIT_EXTENSIONS = (".service", ".timer", ".target", ".path", ".slice")
_PATH = re.compile(r"(?P<pre>[/~]?)(?P<path>(?:\.\./)*[\w@-][\w.@-]*(?:/[\w@.-]+)*)")
_IMPORT = re.compile(r"^\s*(?:import|from)\s+([\w., ]+?)(?:\s+import\b.*|\s+as\b.*|\s*(?:#.*)?)$")
_INLINE_IMPORT = re.compile(r"(?:^|[\"';]\s*)(?:import|from)\s+(\w+)")
_RUNNER = re.compile(r"\b(?:bash|sh|python3?|source|exec)\s+(?:-\S+\s+)*[\"']?$")
_SELF_DIR = re.compile(
    r"\b(\w+)=[\"']?\$\(cd\s+(?:--\s+)?\"?\$\(dirname\s+(?:--\s+)?\"?(?:\$\(readlink -f \")?"
    r"\$\{BASH_SOURCE\[0\](?::-\$0)?\}\"?\)?\"?\)((?:/\.\.)*)\"?[^)]*\)([/\w.-]*)")
_SELF_INLINE = re.compile(r"(?:\$\{BASH_SOURCE\[0\]%/\*\}|\$\(dirname\s+(?:--\s+)?\"?\$\{BASH_SOURCE\[0\](?::-\$0)?\}\"?\))$")
_VAR_TAIL = re.compile(r"\$\{?(\w+)\}?\"?$")
# `${X:-` masks its opener alone: the default after it may be a path (`${OBS_PY:-$HERE/obs_phase2.py}`)
_EXPANSION = re.compile(r"\$\{\w+:?[-=]|\$\{[^{}]*\}|\$\w+")
_HEREDOC = re.compile(r"<<-?\s*[\"'\\]?(\w+)[\"']?")
# a file name built from a variable, in a place that is the repo's: `$X/systemd/$UNIT`, `scripts/$f`,
# `$HERE/$f` (HERE known from the file), `.../$name.env`
_BUILT = re.compile(r"(?:^|[\s\"'=\x01)])/?(?:\.\./)*(?:scripts|systemd)/(?:[\w.-]+/)*\x01")
_BUILT_NAME = re.compile(r"/[\w.-]*\x01+[\w.-]*\.(?:sh|py|env)\b")
_VALUE = r"(?:^|[\s;])(?:local\s+|readonly\s+|export\s+)?%s=[\"']?(?:\$\{\w+:-)?([\w@.-]+\.\w+)"
_LOOP = r"\bfor\s+%s\s+in\s+([^;]*)"


class Tree:
    """The repo's tracked files: `paths` (repo-relative, '/') and `read(path) -> text`."""

    def __init__(self, paths, read):
        self.paths = set(paths)
        self._read = read
        self.by_name = {}
        self.dirs = {}
        for path in sorted(self.paths):
            self.by_name.setdefault(posixpath.basename(path), []).append(path)
            self.dirs.setdefault(posixpath.dirname(path), []).append(path)

    def text(self, path):
        return self._read(path)

    def matching(self, tail):
        """The repo paths TAIL can name: the path itself, or a file under scripts/ that ends with it.

        Outside scripts/ only the full path counts: `$dir/obs-plugins/x.so` or `$units/x.service` is a
        file installed on a box, `$ROOT/systemd/x.service` is the repo's."""
        return [p for p in self.by_name.get(posixpath.basename(tail), ())
                if p == tail or p.startswith("scripts/") and p.endswith("/" + tail)]


def _scan_quotes(line, quote):
    """(LINE without its comment, [(start, end, has a blank)] of its quoted parts, the quote left open).

    QUOTE is the quote the line before left open: such a part spans lines, so it is a sentence."""
    spans, opened, i = [], 0, 0
    carried = quote is not None
    while i < len(line):
        ch = line[i]
        if ch == "\\" and quote != "'":
            i += 2
            continue
        if quote is None and ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i], spans, None
        if quote is None and ch in "\"'":
            quote, opened, carried = ch, i, False
        elif ch == quote:
            spans.append((opened, i, carried or bool(re.search(r"\s", line[opened + 1:i]))))
            quote = None
        i += 1
    if quote is not None:
        spans.append((opened, len(line), True))
    return line, spans, quote


def _self_dirs(text, path):
    """{variable: repo directory} for the variables this file sets from its own location."""
    here, out = posixpath.dirname(path), {}
    for name, ups, tail in _SELF_DIR.findall(text):
        where = posixpath.normpath(posixpath.join(here, ups.lstrip("/") or ".", tail.lstrip("/") or "."))
        out.setdefault(name, set()).add("" if where == "." else where)
    return {name: next(iter(dirs)) for name, dirs in out.items() if len(dirs) == 1}


def _masked(line):
    """LINE with every `$X` / `${X}` blanked by as many \\x01, so a variable's name is never read as a path."""
    return _EXPANSION.sub(lambda m: "\x01" * len(m.group()), line.replace("%s/", "\x01\x01/"))


def _shell_hits(tree, path, line, dirs, sentences, units):
    """The repo files LINE references. SENTENCES: the (start, end) parts that are text for a person.
    UNITS: this file builds `systemd/$unit` paths, so a unit's bare name is one of those files."""
    masked = _masked(line)
    for m in _PATH.finditer(masked):
        tail, start = m.group("path").rstrip("."), m.start()
        if m.group("pre") == "/" and re.search(r"[\x01)]\"?$", masked[:start]):
            clean, ups = re.sub(r"^(?:\.\./)+", "", tail), tail.count("../")
            head, base = line[:start], None
            var = _VAR_TAIL.search(head)
            if _SELF_INLINE.search(head):
                base = posixpath.dirname(path)
            elif var and var.group(1) in dirs:
                base = dirs[var.group(1)]
            if base is not None:
                exact = posixpath.normpath(posixpath.join(base, "../" * ups, clean))
                if exact in tree.paths:
                    yield exact
                    continue
                if exact in tree.dirs and exact.startswith("scripts/") and exact != "scripts/lib":
                    yield from tree.dirs[exact]
                    continue
            yield from tree.matching(clean)
            if "/" not in clean or clean.startswith("scripts/"):
                for where, files in tree.dirs.items():
                    if where.startswith("scripts/") and where != "scripts/lib" \
                            and (where == clean or where.endswith("/" + clean)):
                        yield from files
        elif m.group("pre"):
            continue
        elif tail.endswith(EXTENSIONS):
            if not _RUNNER.search(line[:start]) and any(a <= start < b for a, b in sentences):
                continue
            if "/" not in tail and tail.endswith(UNIT_EXTENSIONS):
                if units:
                    yield from tree.matching("systemd/" + tail) + tree.matching("systemd/" + tail + ".in")
                continue
            if start and masked[start - 1] in "/.\x01":
                continue
            yield from tree.matching(tail)


def _module(tree, name, path):
    """The repo file `import NAME` loads: beside the importer first, else the one scripts/ file."""
    beside = posixpath.join(posixpath.dirname(path), name + ".py")
    if beside in tree.paths:
        return [beside]
    return [p for p in ("scripts/" + name + ".py",) if p in tree.paths]


def _shell_lines(text):
    """(number, line without comment, its sentence parts) of every line that is not only a comment."""
    heredoc = quote = None
    for number, raw in enumerate(text.splitlines(), 1):
        if heredoc:
            if raw.strip() == heredoc:
                heredoc = None
            elif raw.strip() and not raw.lstrip().startswith("#"):
                yield number, raw, [(0, len(raw))]
            continue
        if raw.lstrip().startswith("#") or raw == "}":
            quote = None if raw == "}" else quote
            continue
        line, spans, quote = _scan_quotes(raw, quote)
        if not line.strip():
            continue
        yield number, line, [(a, b) for a, b, blank in spans if blank]
        opened = _HEREDOC.search(line)
        if opened:
            heredoc = opened.group(1)


def _shell_refs(tree, path, text):
    dirs, out = _self_dirs(text, path), {}
    built = list(_built_names(tree, path, text))
    units = any("systemd/" in line for _, line, _ in built)
    for number, line, sentences in _shell_lines(text):
        for hit in _shell_hits(tree, path, line, dirs, sentences, units):
            out.setdefault(hit, number)
        names = []
        whole = _IMPORT.match(line)
        if whole:
            names = [n.split(" as ")[0].strip().split(".")[0] for n in whole.group(1).split(",")]
        names += _INLINE_IMPORT.findall(line)
        names += [n for part in re.findall(r"[\"';]\s*import\s+([\w, ]+)", line) for n in re.split(r"[, ]+", part)]
        for name in filter(None, names):
            for hit in _module(tree, name, path):
                out.setdefault(hit, number)
    for number, _, files in built:
        for hit in files:
            out.setdefault(hit, number)
    return out


def _python_refs(tree, path, text):
    out, root = {}, ast.parse(text, path)
    prose = {id(n.value) for n in ast.walk(root)
             if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    # a bare directory name is a reference where it is joined to a path (`SCRIPTS / "strih-boxes"`) or
    # holds a '-' (a fact directory's name; "strih" alone is a word)
    joined = {id(n.right) for n in ast.walk(root) if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div)}
    joined |= {id(a) for n in ast.walk(root) if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Attribute) and n.func.attr == "join" for a in n.args}
    for node in ast.walk(root):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module.split(".")[0]]
        for name in names:
            for hit in _module(tree, name, path):
                out.setdefault(hit, node.lineno)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in prose:
            value = node.value
            if not re.search(r"\s", value):
                tails = [value] if not value.startswith(("/", "~")) else []
                tails = [t for t in tails if "/" in t or not t.endswith(UNIT_EXTENSIONS)]
            else:
                tails = [m.group("path") for m in _PATH.finditer(value) if _RUNNER.search(value[:m.start()])]
            for tail in tails:
                if tail.endswith(EXTENSIONS):
                    for hit in tree.matching(re.sub(r"^(?:\.{1,2}/)+", "", tail)):
                        out.setdefault(hit, node.lineno)
                elif tail.startswith("scripts/") or id(node) in joined or "-" in tail:
                    where = tail if tail.startswith("scripts/") else "scripts/" + tail
                    for hit in tree.dirs.get(where, []) if where != "scripts/lib" else []:
                        out.setdefault(hit, node.lineno)
    return out


def refs_of(tree, path):
    """{repo path: the first line of PATH that references it}, PATH itself left out."""
    if path.endswith(".sh"):
        out = _shell_refs(tree, path, tree.text(path))
    elif path.endswith(".py"):
        out = _python_refs(tree, path, tree.text(path))
    elif path.endswith(".txt"):
        out = {hit: number for number, raw in enumerate(tree.text(path).splitlines(), 1)
               for word in raw.split("#")[0].split() if word.endswith(EXTENSIONS) for hit in tree.matching(word)}
    else:
        out = {}
    out.pop(path, None)
    return out


def _values(tree, text, name):
    """The repo files the variable NAME is set to in TEXT (a literal, its default, a `for` list)."""
    words = re.findall(_VALUE % name, text, re.M)
    words += [w.strip("\"'") for part in re.findall(_LOOP % name, text.replace("\\\n", " ")) for w in part.split()]
    return [hit for w in words for hit in tree.matching(w) + tree.matching("systemd/" + w)]


def _built_names(tree, path, text):
    """(number, line, the repo files its variable is set to) of the lines that build a repo file name."""
    dirs = _self_dirs(text, path)
    for number, line, sentences in _shell_lines(text):
        masked = _masked(line)
        ends = [m.end() - 1 for m in _BUILT.finditer(masked)]
        ends += [masked.index("\x01", m.start()) for m in _BUILT_NAME.finditer(masked)]
        ends += [m.end() - 1 for name in dirs
                 for m in re.finditer(r"\$\{?%s\}?/(?:[\w.-]+/)*[\w.-]*\$" % name, line)]
        for at in sorted(set(ends)):
            absolute = re.search(r"(?:^|[\s\"'=])/(?:etc|usr|run|var|tmp|opt|home)/[^\s\"']*$", line[:at])
            if absolute or ".config/" in line[:at] or any(a <= at < b for a, b in sentences):
                continue
            var = re.match(r"\$\{?(\w+)", line[at:])
            yield number, line.strip(), _values(tree, text, var.group(1)) if var else []


def dynamic_refs(tree, path):
    """[(line number, text)] of the file names PATH builds at run time and nothing in it resolves."""
    text, out = tree.text(path), []
    if path.endswith(".sh"):
        out = [(number, line) for number, line, files in _built_names(tree, path, text) if not files]
    elif path.endswith(".py"):
        for node in ast.walk(ast.parse(text, path)):
            if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[-1], ast.Constant) \
                    and re.search(r"\.(?:sh|py|env)$", str(node.values[-1].value)) and len(node.values) > 1 \
                    and not any(re.search(r"\s", str(v.value)) for v in node.values if isinstance(v, ast.Constant)):
                out.append((node.lineno, text.splitlines()[node.lineno - 1].strip()))
    return sorted(set(out))
