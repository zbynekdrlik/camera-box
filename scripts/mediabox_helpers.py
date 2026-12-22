#!/usr/bin/env python3
"""The helper bundle for dcontroller's rig tree (issue 1599, dcontroller issue 259 point 5).

  mediabox_helpers.py derive [--commit REV]
        print the files the bundle must hold (the content of scripts/mediabox-helpers.txt)
  mediabox_helpers.py check [--commit REV]
        rc 1 + one line per problem: a listed file that does not exist, a reference that leaves the
        list, a helper the rig needs that is not listed, an unanswered run-time file name
  mediabox_helpers.py build --commit REV --out DIR [--tag vX.Y.Z]
        write mediabox-helpers.tar.gz, mediabox-helpers.tar.gz.sha256, mediabox-helpers.manifest.json

Without --commit the tracked files of the working tree are read; build reads a commit only, so the same
commit gives the same bytes. The bundle keeps the repo's relative paths and carries the manifest as
MEDIABOX-HELPERS.json: version, commit, sha256 + mode of every file, and what is NOT in it.

The box side is every file a box entry point reaches; every other script at the top of scripts/ is the
rig's. The bundle is each box-side file a rig script references, closed over references. The rules and
their exceptions are the rows of scripts/mediabox-helpers-boundary.txt (its header explains them).
"""
import argparse
import fnmatch
import gzip
import hashlib
import io
import json
import posixpath
import re
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mediabox_helper_refs import Tree, dynamic_refs, refs_of  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
LIST = "scripts/mediabox-helpers.txt"
BOUNDARY = "scripts/mediabox-helpers-boundary.txt"
BUNDLE = "mediabox-helpers.tar.gz"
MANIFEST = "mediabox-helpers.manifest.json"
INNER_MANIFEST = "MEDIABOX-HELPERS.json"
ROW_FIELDS = {"box": 2, "also": 4, "outside": 4, "built": 4, "checkout": 3, "login": 3}
# a credential by its shape; never allowed, no row excuses it
SECRET_SHAPES = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*\n\s*[A-Za-z0-9+/=]{16}|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_\w{30,}"
    r"|\bsk-[A-Za-z0-9_-]{20,}|\bAKIA[A-Z0-9]{16}\b|\bxox[abprs]-[\w-]{10,}|\bcfat_\w{20,}"
    r"|discord(?:app)?\.com/api/webhooks/\d+/[\w-]+|\b[MN][A-Za-z\d]{23}\.[\w-]{6}\.[\w-]{27,}")
# a password written as a default or a literal argument; only a file with a `login` row may hold one
_PW = r"\b\w*(?:PASS|PASSWORD|PASSWD|PW|SECRET|TOKEN)"
LOGIN_SHAPES = re.compile(
    r"\$\{" + _PW + r":?-([A-Za-z0-9][^}\s$]{3,})\}|environ\.get\([\"']" + _PW + r"[\"'],\s*[\"']([^\"']+)[\"']"
    r"|^\s*(?:export\s+|readonly\s+)?" + _PW + r"=[\"']?([A-Za-z0-9][\w!@#%^*.-]{3,})[\"']?\s*(?:#.*)?$"
    r"|sshpass\s+-p\s*[\"']?([A-Za-z0-9][\w!@#%^*.-]*)", re.M)


class BundleError(Exception):
    """A reason not to build; its text is for the log."""


def git(*args, repo=REPO):
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if done.returncode:
        raise BundleError(f"git {' '.join(args)} failed: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def parse_list(text):
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def parse_boundary(text):
    """{kind: [fields]} of the `kind | field | ...` rows; BundleError on a row that is not one."""
    rows = {kind: [] for kind in ROW_FIELDS}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = [f.strip() for f in line.split(" | ")]
        if len(fields) != ROW_FIELDS.get(fields[0]) or not all(fields):
            raise BundleError(f"{BOUNDARY}:{number}: not a row of {sorted(ROW_FIELDS)}: {line!r}")
        rows[fields[0]].append(fields[1:])
    return rows


class Bundle:
    """The list, the boundary and the reference graph of one tree."""

    def __init__(self, tree):
        self.tree = tree
        for needed in (LIST, BOUNDARY):
            if needed not in tree.paths:
                raise BundleError(f"{needed} does not exist")
        self.listed = parse_list(tree.text(LIST))
        self.rows = parse_boundary(tree.text(BOUNDARY))
        self.outside = {path: (owner, why) for path, owner, why in self.rows["outside"]}
        self._refs = {}

    def refs(self, path):
        if path not in self._refs:
            self._refs[path] = refs_of(self.tree, path)
        return self._refs[path]

    def closure(self, roots):
        queue = list(roots)
        seen = set(queue)
        while queue:
            for hit in self.refs(queue.pop()):
                if hit not in seen and hit not in self.outside:
                    seen.add(hit)
                    queue.append(hit)
        return seen

    def derive(self):
        """The files the bundle must hold, sorted."""
        entries = [p for p in self.tree.paths
                   if posixpath.dirname(p) == "scripts" and p.endswith((".sh", ".py")) and p not in self.outside]
        globs = [pattern for pattern, in self.rows["box"]]
        box = self.closure(p for p in entries if any(fnmatch.fnmatchcase(p, g) for g in globs))
        rig = self.closure(p for p in entries if p not in box) - box
        also = {path for path, _, _ in self.rows["also"] if path in self.tree.paths}
        return sorted(self.closure({hit for p in rig for hit in self.refs(p) if hit in box} | also))

    def needed_by(self, outside):
        return sorted(p for p in self.listed if p in self.tree.paths and outside in self.refs(p))

    def problems(self):
        """One line per reason this tree's list is not a closed, honest bundle."""
        out, listed = [], set(self.listed)
        if self.listed != sorted(listed):
            out.append(f"{LIST}: keep the paths sorted, each once")
        for path in sorted(listed - self.tree.paths):
            out.append(f"{LIST}: {path} does not exist")
        present = sorted(listed & self.tree.paths)
        for path in present:
            if path in self.outside:
                out.append(f"{LIST}: {path} is {self.outside[path][0]}'s ({BOUNDARY}), never in the bundle")
            for hit, number in sorted(self.refs(path).items()):
                if hit not in listed and hit not in self.outside:
                    out.append(f"{path}:{number}: needs {hit}, which is not in {LIST}")
        derived = self.derive()
        for path in derived:
            if path not in listed:
                out.append(f"{LIST}: add {path} (a rig script, or a helper one uses, needs it)")
        for path in sorted(set(present) - set(derived)):
            out.append(f"{LIST}: drop {path} (no rig script needs it)")
        out += self._row_problems(present)
        return out

    def _row_problems(self, present):
        out = []
        answered = {path: count for path, count, _ in self.rows["built"]}
        checkout = {path for path, _ in self.rows["checkout"]}
        for path in present:
            built = dynamic_refs(self.tree, path)
            if str(len(built)) != answered.pop(path, "0"):
                out.append(f"{BOUNDARY}: {path} builds {len(built)} repo file names at run time; say in its `built` "
                           "row which files they are: " + "; ".join(f"{n}: {text[:90]}" for n, text in built))
            uses_git = path.endswith(".sh") and re.search(r"^[^#\n]*\bgit\b[^\n]* (?:show|archive|fetch|ls-tree) ",
                                                          self.tree.text(path), re.M)
            if bool(uses_git) != (path in checkout):
                out.append(f"{BOUNDARY}: {path} {'reads' if uses_git else 'no longer reads'} the repo through git: "
                           f"{'add' if uses_git else 'drop'} its `checkout` row")
        for path in sorted(set(answered) | (checkout - set(present))):
            out.append(f"{BOUNDARY}: the row of {path} answers for a file that is not in the bundle")
        for path in sorted(self.outside):
            if path not in self.tree.paths:
                out.append(f"{BOUNDARY}: the outside file {path} does not exist")
        for path, _, _ in self.rows["also"]:
            if path not in self.tree.paths:
                out.append(f"{BOUNDARY}: the also file {path} does not exist")
        return out + self._secret_problems(present)

    def _secret_problems(self, present):
        out, known = [], {path for path, _ in self.rows["login"]}
        for path in present:
            text = self.tree.text(path)
            if SECRET_SHAPES.search(text):
                out.append(f"{path}: holds a credential; a bundle never carries one")
            literal = LOGIN_SHAPES.search(text)
            if bool(literal) != (path in known):
                out.append(f"{path}: " + ("writes a login's password in the text (add a `login` row or read it "
                                          "from the environment)" if literal else "its `login` row is stale"))
        return out


def working_tree(repo=REPO):
    paths = [p for p in git("ls-files", "-z", repo=repo).decode().split("\0") if p and (Path(repo) / p).is_file()]
    return Tree(paths, lambda p: (Path(repo) / p).read_text(encoding="utf-8", errors="replace"))


def commit_tree(rev, repo=REPO):
    """(Tree, {path: git mode}, read(path) -> bytes) of REV, read from git alone."""
    modes, blobs, cache = {}, {}, {}
    for entry in git("ls-tree", "-r", "-z", rev, repo=repo).decode().split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            modes[path], _, blobs[path] = meta.split()

    def read(path):
        if path not in cache:
            cache[path] = git("cat-file", "blob", blobs[path], repo=repo)
        return cache[path]

    return Tree(modes, lambda p: read(p).decode("utf-8", errors="replace")), modes, read


def version_of(cargo_toml):
    section = cargo_toml.split("[workspace.package]", 1)
    found = len(section) == 2 and re.search(r'^version\s*=\s*"(\d+\.\d+\.\d+)"', section[1].split("\n[", 1)[0], re.M)
    if not found:
        raise BundleError("Cargo.toml has no clean [workspace.package] version")
    return found.group(1)


def build(rev, out, tag=None, repo=REPO):
    """Write the three assets of REV's bundle into OUT; returns the manifest dict."""
    commit = git("rev-parse", "--verify", f"{rev}^{{commit}}", repo=repo).decode().strip()
    when = int(git("show", "-s", "--format=%ct", commit, repo=repo))
    tree, modes, read = commit_tree(commit, repo)
    version = version_of(tree.text("Cargo.toml"))
    if tag is not None and tag != f"v{version}":
        raise BundleError(f"the tag {tag} is not v{version}, the version of commit {commit[:10]}")
    bundle = Bundle(tree)
    problems = bundle.problems()
    if problems:
        raise BundleError("\n".join(problems))
    files = []
    for path in bundle.listed:
        if modes[path] not in ("100644", "100755"):
            raise BundleError(f"{path}: git mode {modes[path]} is not a plain file")
        files.append({"path": path, "mode": modes[path][2:], "sha256": hashlib.sha256(read(path)).hexdigest()})
    manifest = {
        "bundle": "mediabox-helpers", "source": "zbynekdrlik/camera-box", "version": version, "commit": commit,
        "files": files,
        "not_in_the_bundle": [{"path": path, "owner": owner, "why": why, "needed_by": bundle.needed_by(path)}
                              for path, (owner, why) in sorted(bundle.outside.items())],
        "needs_a_checkout": [{"path": path, "why": why} for path, why in bundle.rows["checkout"]],
        "default_logins": [{"path": path, "why": why} for path, why in bundle.rows["login"]],
    }
    text = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode()
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        members = [(INNER_MANIFEST, 0o644, text)]
        members += [(f["path"], int(f["mode"], 8), read(f["path"])) for f in files]
        for name, mode, data in members:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), mode, when
            tar.addfile(info, io.BytesIO(data))
    squeezed = io.BytesIO()  # GzipFile, not gzip.compress: that one's header differs between Python versions
    with gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=squeezed, mtime=0) as stream:
        stream.write(raw.getvalue())
    packed = squeezed.getvalue()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / BUNDLE).write_bytes(packed)
    (out / f"{BUNDLE}.sha256").write_text(f"{hashlib.sha256(packed).hexdigest()}  {BUNDLE}\n", encoding="utf-8")
    (out / MANIFEST).write_bytes(text)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("derive", "check"):
        sub.add_parser(name).add_argument("--commit")
    make = sub.add_parser("build")
    make.add_argument("--commit", required=True)
    make.add_argument("--out", required=True)
    make.add_argument("--tag")
    args = parser.parse_args(argv)
    try:
        if args.action == "build":
            made = build(args.commit, args.out, args.tag)
            print(f"{BUNDLE}: v{made['version']} of {made['commit']}, {len(made['files'])} files, "
                  f"{(Path(args.out) / BUNDLE).stat().st_size} bytes")
            return 0
        bundle = Bundle(commit_tree(args.commit)[0] if args.commit else working_tree())
        if args.action == "derive":
            print("\n".join(bundle.derive()))
            return 0
        problems = bundle.problems()
    except BundleError as error:
        print(f"mediabox-helpers: {error}", file=sys.stderr)
        return 1
    for line in problems:
        print(f"mediabox-helpers: {line}", file=sys.stderr)
    if not problems:
        print(f"mediabox-helpers: {len(bundle.listed)} files, closed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
