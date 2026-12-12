"""Read-only Git supplement to declared changes. Never store or print source."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
import os
from pathlib import Path
import subprocess

from .change_scope import classify


def _git(root: Path, *args: str, missing: int | None = None) -> bytes:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "-c", "core.fsmonitor=false", *args],
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        )
    except OSError:
        if missing == 128:  # Initial discovery can also run on hosts without Git.
            return b""
        raise ValueError("Git unavailable for change comparison") from None
    if result.returncode == missing:
        return b""
    if result.returncode:
        raise ValueError("Cannot compare the worktree with the task baseline")
    return result.stdout


def git_root(cwd: Path) -> Path | None:
    raw = _git(cwd, "rev-parse", "--show-toplevel", missing=128).rstrip(b"\r\n")
    return Path(os.fsdecode(raw)).resolve() if raw else None


def change_counts(path: str, removed: list[str], added: list[str]) -> Counter[str]:
    marks: Counter[str] = Counter()
    scopes = classify(path, removed, added)
    if scopes:
        for sign, lines in (("-", removed), ("+", added)):
            for line in lines:
                for scope in scopes & classify(path, [], [line]):
                    digest = sha256(line.strip().encode("utf-8")).hexdigest()
                    marks[f"{sign}{scope}:{digest}"] += 1
    return marks


def change_marks(path: str, removed: list[str], added: list[str]) -> set[str]:
    """Signed fingerprints for a declared patch, using the same format as Git."""
    return set(change_counts(path, removed, added))


def _files(root: Path, head: str | None) -> dict[str, str | None]:
    # The raw records supply original object IDs without parsing quoted patch paths.
    paths = ["--", ".", ":(exclude).harness"]
    names = _git(root, "ls-files", "-z", "--others", "--exclude-standard", *paths)
    if not head:
        names += _git(root, "ls-files", "-z", "--cached", *paths)
    files = {os.fsdecode(name): None for name in names.split(b"\0") if name}
    if head:
        records = iter(_git(root, "diff", "--raw", "-z", "--no-abbrev", "--no-renames",
                            "--no-ext-diff", "--no-textconv", "--ignore-submodules=all",
                            head, *paths).split(b"\0")[:-1])
        for header, name in zip(records, records):
            mode, _, oid, _, _ = header.split()
            files[os.fsdecode(name)] = oid.decode("ascii") if mode.startswith(b":100") else None
    return files


def _lines(data: bytes) -> list[str]:
    return [] if b"\0" in data else data.decode("utf-8", errors="replace").splitlines()


def _working_lines(file: Path) -> list[str]:
    if file.is_symlink() or file.resolve() != file or not file.is_file():
        return []
    with file.open("rb") as stream:
        prefix = stream.read(8192)
        return [] if b"\0" in prefix else _lines(prefix + stream.read())


def _diff(root: Path, head: str | None) -> dict[str, Counter[str]]:
    current = {}
    for path, oid in _files(root, head).items():
        file = root / path
        if ".harness" in file.relative_to(root).parts:
            continue
        old = _lines(_git(root, "cat-file", "blob", oid)) if oid else []
        new = _working_lines(file)
        # Cancel identical lines, including moves, before classifying the remainder.
        before, after = Counter(old), Counter(new)
        marks = change_counts(path, list((before - after).elements()), list((after - before).elements()))
        if marks:
            current[path] = marks
    return current


def baseline(cwd: Path) -> dict | None:
    root = git_root(cwd)
    if not root:
        return None
    head = _git(root, "rev-parse", "--verify", "-q", "HEAD", missing=1).strip().decode("ascii") or None
    return {"head": head, "dirty": _diff(root, head)}


def changed_counts(cwd: Path, snapshot: dict) -> dict[str, Counter[str]]:
    root = git_root(cwd)
    if not root:
        raise ValueError("Task Git worktree unavailable")
    current = _diff(root, snapshot["head"])
    dirty = snapshot["dirty"]
    changes = {}
    for path in current.keys() | dirty.keys():
        before, after = Counter(dirty.get(path, {})), current.get(path, Counter())
        # Undoing an initial local edit is itself a change in the opposite direction.
        marks = after - before
        for key, count in (before - after).items():
            marks[("+" if key[0] == "-" else "-") + key[1:]] += count
        if marks:
            changes[path] = marks
    return changes


def changed_marks(cwd: Path, snapshot: dict) -> dict[str, set[str]]:
    return {path: set(counts) for path, counts in changed_counts(cwd, snapshot).items()}


def changed_controls(cwd: Path, snapshot: dict) -> dict[str, set[str]]:
    return {path: {key[1:].split(":", 1)[0] for key in marks}
            for path, marks in changed_marks(cwd, snapshot).items()}
