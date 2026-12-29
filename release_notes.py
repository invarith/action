"""A release of this action: its version, which is the invarith release's it names,
and its notes, from `release/` (README.md, Releases; invarith/backend's decision
D56). The release workflow runs it from `main`'s newest commit, so the script and
the workflow agree, once CI has passed on a push, or when run by hand:

- `release_notes.py commit <commit>` prints the commit that last changed
  `release/invarith.json`, at or before the one given: the release's commit, which
  the workflow tags, rather than a later one holding other changes; or nothing if
  none did. It fails in a shallow history, where it can't tell;
- `release_notes.py on-main <commit>` prints the commit given, in full, if it's on
  `main`'s history and holds `release/invarith.json`, for a release tagged by hand;
- `release_notes.py untagged --release <directory>` prints the version the
  `release/` there names, from the release's commit, but nothing if it names none,
  or if the repository has its tag, `vX.Y.Z`. It fails if the version isn't
  `X.Y.Z`, or if the tags can't be listed, after each of `WAITS`, so the workflow
  stops rather than tag a version again;
- `release_notes.py ci-state` reads, on standard input, GitHub's list of CI's runs of
  a push on the release's commit, and prints `passed`, `running` or `failed`;
- `release_notes.py latest <version>` prints `true` if the version is newer than
  every version tagged, so its release is marked Latest, and `false` otherwise;
- `release_notes.py notes --release <directory>` prints the release's notes:
  first, where the release holds `changelog.md`, its section of invarith's customer
  changelog, what it changes for a customer, then a rule; then invarith's packages
  with their SHA-256s, and the third-party packages pinned for the CLI and the
  runtimes, the TypeScript runtime's from its npm lockfile, if the release holds it.

`version`, `untagged` and `notes` read this checkout's `release/` without
`--release`, and `version` prints the version alone, for a person checking it.
"""

import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parent
RELEASE = ROOT / "release"
# The repository whose tags `untagged` lists: this checkout's remote.
REMOTE = "origin"
# How long `untagged` waits for the tags each time, in seconds, and between tries.
LISTING_TIMEOUT = 60
WAITS: tuple[float, ...] = (5, 15)
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")

# The last invarith release that attaches no `changelog.md`: each one after it does.
LAST_WITHOUT_CHANGELOG = (0, 13, 0)
# A target with a scheme, such as `https:`: an absolute URL.
_SCHEME = r"[A-Za-z][A-Za-z0-9+.-]*:"
# What may come between `(` or `]:` and a target: spaces, and one line break with
# the next line's indent, as Markdown allows.
_GAP = r"[ \t]*(?:\n[ \t]*)?"
# Where a link's or an image's target starts, in Markdown or HTML, if it has no
# scheme: a relative one, such as `../concepts/claims.md` or `#claim-states`. The
# target starts after the gap, `<` or a quote, and any spaces, so a match can't stop
# short of it. An HTML attribute follows a space, a quote or a `/`, inside a tag, so
# `?src=` in a URL is none.
_RELATIVE_TARGET = re.compile(
    rf"\]\({_GAP}<?[ \t]*(?![ \t\n<]|{_SCHEME})"
    rf"|(?<![^\s\"'/])(?:href|src)[ \t]*=[ \t]*[\"']?[ \t]*(?![ \t\"']|{_SCHEME})",
    re.MULTILINE | re.IGNORECASE,
)
# A link reference definition's label: up to a `]` no backslash escapes, over a line
# break but not a blank line. A footnote, `[^1]: ...`, is no definition.
_LABEL = r"\[(?!\^)(?:[^\]\\\n]|\\.|\n(?![ \t]*\n))+\]"
# A link reference definition: its label, then its destination, then the end of the
# line or the start of a title, which may run on. A line whose text after the
# destination is neither, such as `[Note]: the flag is removed.`, is a paragraph.
_DEFINITION = re.compile(
    rf"^ {{0,3}}{_LABEL}:{_GAP}(<[^>\n]*>|[^ \t\n<][^ \t\n]*)"
    r"(?=[ \t]*$|[ \t]+[\"'(])",
    re.MULTILINE,
)
# Code, whose text is never a link: a fenced block, to its closing fence or the end,
# or a code span.
_CODE = re.compile(
    r"^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)|(`+)(?!`).+?(?<!`)\2(?!`)",
    re.MULTILINE | re.DOTALL,
)

# A pinned requirement as `uv export` writes it: its name and version, at the start
# of a line.
_PINNED = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", re.MULTILINE)


class NotARelease(Exception):
    """`release/` doesn't name a release. The message says why."""


class TagsUnknown(Exception):
    """The repository's tags couldn't be listed. The message says why."""


class HistoryUnknown(Exception):
    """The checkout's history can't say which commit is the release's. The message
    says why."""


def version(directory: Path | None = None) -> str | None:
    """The version `release/invarith.json` names, or None without `release/`."""
    named = (directory or RELEASE) / "invarith.json"
    if not named.exists():
        return None
    found: object = json.loads(named.read_text())
    given = (
        cast(dict[str, object], found).get("version")
        if isinstance(found, dict)
        else None
    )
    if not isinstance(given, str) or not VERSION.fullmatch(given):
        raise NotARelease("release/invarith.json's version isn't X.Y.Z.")
    return given


def changelog(directory: Path | None = None) -> str | None:
    """The release's section of invarith's customer changelog, from `changelog.md`,
    without the blank lines at either end, or None for an invarith release up to
    0.13.0 that holds none, as those releases don't attach one.

    Each release after 0.13.0 attaches one, so it's refused without it. So is one
    that links to a relative target, such as another page of the customer changelog's
    docs: on the release's page, and in a pull request in a customer's repository
    that quotes the notes, it would resolve against that page."""
    directory = directory or RELEASE
    at = version(directory)
    attached = directory / "changelog.md"
    text = attached.read_text(encoding="utf-8") if attached.exists() else ""
    section = text.strip("\n")
    if not section.strip():
        if at is not None and _parts(at) > LAST_WITHOUT_CHANGELOG:
            raise NotARelease(
                f"release/changelog.md is missing or empty: invarith {at}'s release "
                "attaches it, with the release's section of the customer changelog."
            )
        return None
    # Code blanked out, keeping its newlines, so a line's number is the file's.
    shown = _CODE.sub(lambda code: re.sub(r"[^\n]", " ", code.group()), section)
    relative = [found.start() for found in _RELATIVE_TARGET.finditer(shown)] + [
        found.start()
        for found in _DEFINITION.finditer(shown)
        if not re.match(_SCHEME, _destination(found.group(1)))
    ]
    if relative:
        before = len(text) - len(text.lstrip("\n"))
        line = before + section.count("\n", 0, min(relative)) + 1
        raise NotARelease(
            f"release/changelog.md's line {line} links to a relative target, which "
            "would resolve against the release's page: the section of invarith's "
            "customer changelog in its notes links to absolute URLs only."
        )
    return section


def notes(directory: Path | None = None) -> str:
    """The release's notes, in GitHub's Markdown, starting with its section of
    invarith's customer changelog where the release holds one, as Dependabot's pull
    requests that move a workflow to the release quote them."""
    directory = directory or RELEASE
    at = version(directory)
    if at is None:
        raise NotARelease("There's no release/invarith.json.")
    changes = changelog(directory)
    named = json.loads((directory / "invarith.json").read_text())
    packages = (
        named["packages"]
        | named.get("typescript_runtime", {})
        | named.get("java_runtime", {})
        | named.get("csharp_tools", {})
        | named.get("go_tools", {})
    )
    lines = [
        # A rule, so the notes' own text doesn't render as the section's last part.
        *([changes, "", "---", ""] if changes else []),
        f"invarith/action v{at} runs invarith {at}: it downloads invarith's "
        "packages below, checks each against its SHA-256, and installs them with "
        "the third-party packages pinned below, each checked against its hashes.",
        "",
        "## invarith's packages",
        "",
        "| Package | SHA-256 |",
        "|---|---|",
        *(f"| `{name}` | `{sha}` |" for name, sha in sorted(packages.items())),
    ]
    if named.get("java_runtime"):
        lines += [
            "",
            "The Java runtime's jar holds its one third-party dependency, ASM, shaded "
            "into it, at the version invarith's build pins, and the Maven extension's "
            "holds none, since the Maven running the build provides its API "
            "(invarith/backend's decision D102).",
        ]
    if named.get("csharp_tools"):
        lines += [
            "",
            "The C# tools' archive holds the C# runtime's assembly, with Lib.Harmony's "
            "beside it, and the C# tools' program, with Mono.Cecil and Roslyn. "
            "invarith's own release notes list each file in it, with its SHA-256, and "
            "give those packages' versions.",
        ]
    if named.get("go_tools"):
        lines += [
            "",
            "The Go tools' archive holds the Go runtime's source, which the project's "
            "own Go compiles, and needs no third-party package. invarith's own "
            "release notes list each file in it, with its SHA-256.",
        ]
    for title, name in (
        ("Pinned for the CLI and the verifier", "cli.txt"),
        ("Pinned for the Python harness runtime", "runtime.txt"),
    ):
        pinned = _PINNED.findall((directory / name).read_text())
        lines += [
            "",
            f"## {title}",
            "",
            "| Package | Version |",
            "|---|---|",
            *(f"| `{package}` | `{at_version}` |" for package, at_version in pinned),
        ]
    lock = directory / "typescript-runtime-lock.json"
    if lock.exists():
        lines += [
            "",
            "## Pinned for the TypeScript runtime",
            "",
            "npm installs each one on the platforms it's for.",
            "",
            "| Package | Version | Platforms |",
            "|---|---|---|",
            *(f"| `{n}` | `{v}` | {where} |" for n, v, where in _locked(lock)),
        ]
    return "\n".join(lines) + "\n"


def _locked(lock: Path) -> list[tuple[str, str, str]]:
    """Each npm package the lockfile pins: its name, its version, and the platforms
    it's for."""
    packages = cast(
        dict[str, dict[str, object]], json.loads(lock.read_text())["packages"]
    )
    found: list[tuple[str, str, str]] = []
    for path, entry in packages.items():
        if not path:
            continue  # the root package, which names the runtime's dependencies
        name = path.rsplit("node_modules/", 1)[-1]
        systems = cast(list[str], entry.get("os", []))
        processors = cast(list[str], entry.get("cpu", []))
        where = " ".join([*systems, *processors]) or "all"
        found.append((name, str(entry["version"]), where))
    return sorted(found)


def _tags(pattern: str, remote: str | None, sleep: Callable[[float], None]) -> set[str]:
    """The names of the remote's refs `git ls-remote --tags` lists for `pattern`,
    tried again after each of `WAITS` where it fails. Where every try fails, as when
    the remote doesn't answer, it raises `TagsUnknown`, rather than take that for no
    tags."""
    failure = ""
    for wait in (*WAITS, None):
        try:
            listed = subprocess.run(
                ["git", "ls-remote", "--tags", remote or REMOTE, pattern],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
                timeout=LISTING_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            failure = f"git ls-remote didn't answer in {LISTING_TIMEOUT} seconds"
        except OSError as error:
            raise TagsUnknown(f"The tags couldn't be listed: {error}.") from None
        else:
            if listed.returncode == 0:
                return {line.split("\t", 1)[-1] for line in listed.stdout.splitlines()}
            # git's first line says what failed, such as "fatal: unable to access".
            said = listed.stderr.strip().splitlines()
            failure = f"git ls-remote exited {listed.returncode}" + (
                f": {said[0].rstrip('.')}" if said else ""
            )
        if wait is not None:
            sleep(wait)
    raise TagsUnknown(f"The tags couldn't be listed: {failure}.")


def untagged(
    directory: Path | None = None,
    remote: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """The version `release/invarith.json` names, if `remote` has no tag `vX.Y.Z` for
    it; None without `release/`, or with the tag. A pattern matches the end of a
    ref's name, so only the whole name counts: refs/tags/x/refs/tags/v0.6.0 isn't
    v0.6.0."""
    at = version(directory)
    if at is None:
        return None
    wanted = f"refs/tags/v{at}"
    return None if wanted in _tags(wanted, remote, sleep) else at


def _destination(written: str) -> str:
    """A definition's destination as written, without the `<` and `>` that enclose
    it, if they do, or the spaces inside them."""
    if written.startswith("<") and written.endswith(">"):
        return written[1:-1].strip(" \t")
    return written


def _parts(given: str) -> tuple[int, ...]:
    return tuple(int(part) for part in given.split("."))


def latest(
    at: str, remote: str | None = None, sleep: Callable[[float], None] = time.sleep
) -> bool:
    """Whether `at` is newer than every version `remote` has a tag `vX.Y.Z` for, so
    its release is the one GitHub shows as Latest, though releases can be created
    out of order, as CI's runs on two releases finish."""
    tagged = [
        name.removeprefix("refs/tags/v")
        for name in _tags("refs/tags/v*", remote, sleep)
        if re.fullmatch(r"refs/tags/v[0-9]+\.[0-9]+\.[0-9]+", name)
    ]
    return all(_parts(at) > _parts(other) for other in tagged if other != at)


def ci_state(runs: object) -> str:
    """`passed` where one of GitHub's listed runs succeeded, `running` where none did
    and one hasn't finished, and `failed` otherwise, none listed included, as for a
    commit whose message asks to skip CI. `runs` is the answer to
    `GET /repos/{owner}/{repo}/actions/workflows/ci.yml/runs`."""
    listed = (
        cast(dict[str, object], runs).get("workflow_runs")
        if isinstance(runs, dict)
        else None
    )
    found = [
        cast(dict[str, object], run)
        for run in (cast(list[object], listed) if isinstance(listed, list) else [])
        if isinstance(run, dict)
    ]
    if any(run.get("conclusion") == "success" for run in found):
        return "passed"
    if any(run.get("status") != "completed" for run in found):
        return "running"
    return "failed"


def _git(repository: Path | None, *arguments: str) -> str:
    """git's standard output, or `HistoryUnknown` with its first line of error."""
    try:
        done = subprocess.run(
            ["git", *arguments],
            cwd=repository or ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as error:
        said = (error.stderr or "").strip().splitlines()
        raise HistoryUnknown(
            f"git {arguments[0]} failed"
            + (f": {said[0].rstrip('.')}" if said else "")
            + "."
        ) from None
    return done.stdout.strip()


def release_commit(at: str = "HEAD", repository: Path | None = None) -> str | None:
    """The commit that last changed `release/invarith.json`, at or before `at`, in
    the repository at `repository`, this checkout's by default; None if none did.
    In a shallow history, `git log` would give the oldest commit it has, so it
    raises `HistoryUnknown` instead."""
    if _git(repository, "rev-parse", "--is-shallow-repository") == "true":
        raise HistoryUnknown(
            "The checkout's history is shallow, so the release's commit can't be "
            "found: check out with fetch-depth 0."
        )
    found = _git(
        repository, "log", "-1", "--format=%H", at, "--", "release/invarith.json"
    )
    return found or None


def on_main(commit: str, repository: Path | None = None) -> str:
    """`commit` in full, if it's in the history of the commit checked out, `main`'s,
    and holds `release/invarith.json`; `HistoryUnknown` or `NotARelease` otherwise."""
    full = _git(repository, "rev-parse", "--verify", f"{commit}^{{commit}}")
    try:
        _git(repository, "merge-base", "--is-ancestor", full, "HEAD")
    except HistoryUnknown:
        raise HistoryUnknown(f"{full} isn't on main's history.") from None
    try:
        _git(repository, "cat-file", "-e", f"{full}:release/invarith.json")
    except HistoryUnknown:
        raise NotARelease(f"{full} holds no release/invarith.json.") from None
    return full


USAGE = (
    "Usage: release_notes.py commit [<commit>] | on-main <commit> | ci-state | "
    "latest <version> | version|untagged|notes [--release <directory>]"
)


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["commit"]:
                print(release_commit() or "")
            case ["commit", at]:
                print(release_commit(at) or "")
            case ["on-main", commit]:
                print(on_main(commit))
            case ["ci-state"]:
                print(ci_state(json.loads(sys.stdin.read())))
            case ["latest", at] if VERSION.fullmatch(at):
                print("true" if latest(at) else "false")
            case ["version"] | ["version", "--release", _]:
                print(version(_directory(argv)) or "")
            case ["untagged"] | ["untagged", "--release", _]:
                directory = _directory(argv)
                at = version(directory)
                found = untagged(directory)
                if at is None:
                    print("This commit names no release.", file=sys.stderr)
                elif found is None:
                    print(f"v{at} is tagged already.", file=sys.stderr)
                print(found or "")
            case ["notes"] | ["notes", "--release", _]:
                print(notes(_directory(argv)), end="")
            case _:
                print(USAGE, file=sys.stderr)
                return 2
    except (NotARelease, TagsUnknown, HistoryUnknown) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def _directory(argv: list[str]) -> Path | None:
    """The directory `--release` names, if it's given."""
    return Path(argv[2]) if len(argv) == 3 else None


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
