"""A release of this action: its version, which is the invarith release's it names,
and its notes, from `release/` (README.md, Releases; invarith/backend's decision
D56). The release workflow runs it once CI has passed on a push to `main`:

- `release_notes.py commit` prints the commit that last changed
  `release/invarith.json`, at or before the one checked out: the release's commit,
  which the workflow tags, rather than a later one holding other changes; or
  nothing if none did;
- `release_notes.py untagged` prints the version `release/invarith.json` names, but
  nothing if there's no `release/`, or if the repository has its tag, `vX.Y.Z`. It
  fails if the version isn't `X.Y.Z`, or if the tags can't be listed, after
  `ATTEMPTS` tries, so the release workflow stops rather than tag a version again;
- `release_notes.py notes` prints the release's notes: invarith's packages with their
  SHA-256s, and the third-party packages pinned for the CLI and the runtimes, the
  TypeScript runtime's from its npm lockfile, if the release holds it.

`release_notes.py version` prints the version alone, for a person checking
`release/`; the workflow doesn't run it.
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

# A pinned requirement as `uv export` writes it: its name and version, at the start
# of a line.
_PINNED = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", re.MULTILINE)


class NotARelease(Exception):
    """`release/` doesn't name a release. The message says why."""


class TagsUnknown(Exception):
    """The repository's tags couldn't be listed. The message says why."""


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


def notes(directory: Path | None = None) -> str:
    """The release's notes, in GitHub's Markdown."""
    directory = directory or RELEASE
    at = version(directory)
    if at is None:
        raise NotARelease("There's no release/invarith.json.")
    named = json.loads((directory / "invarith.json").read_text())
    packages = (
        named["packages"]
        | named.get("typescript_runtime", {})
        | named.get("java_runtime", {})
        | named.get("csharp_tools", {})
        | named.get("go_tools", {})
    )
    lines = [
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


def untagged(
    directory: Path | None = None,
    remote: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """The version `release/invarith.json` names, if `remote` has no tag `vX.Y.Z` for
    it; None without `release/`, or with the tag. The tags are listed with
    `git ls-remote`, tried again after each of `WAITS` where it fails, and where every
    try fails, as when the remote doesn't answer, it raises `TagsUnknown`, rather
    than take that for a tag that isn't there."""
    at = version(directory)
    if at is None:
        return None
    wanted = f"refs/tags/v{at}"
    failure = ""
    for wait in (*WAITS, None):
        try:
            listed = subprocess.run(
                ["git", "ls-remote", "--tags", remote or REMOTE, wanted],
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
                # A pattern matches the end of a ref's name, so only the whole name
                # counts: refs/tags/x/refs/tags/v0.6.0 isn't v0.6.0.
                refs = {line.split("\t", 1)[-1] for line in listed.stdout.splitlines()}
                return None if wanted in refs else at
            # git's first line says what failed, such as "fatal: unable to access".
            said = listed.stderr.strip().splitlines()
            failure = f"git ls-remote exited {listed.returncode}" + (
                f": {said[0].rstrip('.')}" if said else ""
            )
        if wait is not None:
            sleep(wait)
    raise TagsUnknown(f"The tags couldn't be listed: {failure}.")


def release_commit(at: str = "HEAD", repository: Path | None = None) -> str | None:
    """The commit that last changed `release/invarith.json`, at or before `at`, in
    the repository at `repository`, this checkout's by default; None if none did."""
    found = subprocess.run(
        ["git", "log", "-1", "--format=%H", at, "--", "release/invarith.json"],
        cwd=repository or ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return found.stdout.strip() or None


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["commit"]:
                print(release_commit() or "")
            case ["version"]:
                print(version() or "")
            case ["untagged"]:
                at = version()
                found = untagged()
                if at is None:
                    print("This commit names no release.", file=sys.stderr)
                elif found is None:
                    print(f"v{at} is tagged already.", file=sys.stderr)
                print(found or "")
            case ["notes"]:
                print(notes(), end="")
            case _:
                print(
                    "Usage: release_notes.py commit | version | untagged | notes",
                    file=sys.stderr,
                )
                return 2
    except (NotARelease, TagsUnknown) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
