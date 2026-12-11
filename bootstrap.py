"""invarith's CI step, after bootstrap.sh has fetched uv: downloads the tools of the
invarith release this action release names, checks them, installs them beside the
project's environment, and runs `invarith check` (README.md; invarith's decisions D10,
D13 and D55).

bootstrap.sh runs it on a Python 3.15 that uv installs, never one it finds in the
checkout or on the PATH, with `-I`, so it reads none of the job's PYTHON variables,
such as PYTHONPATH, nor the user's site-packages, and imports Python's standard
library only. In order:

1. **Which event.** Under `pull_request_target`, it refuses to run: that event runs
   with the base repository's permissions, so it would run a fork's code with them. A
   pull request from a fork, or one whose head repository GitHub no longer has,
   exits here, with a notice, before asking for a token: GitHub gives a fork's
   workflows none, and invarith's App posts a neutral check run saying the pull
   request wasn't verified.
2. **The release** this action release names, from `release/`: `invarith.json`, the
   invarith release's version and each package's SHA-256, and `cli.txt` and
   `runtime.txt`, the third-party packages the tools need, pinned with their hashes.
   A release that holds the TypeScript runtime also lists its npm package in
   `invarith.json`, under `typescript_runtime`, and pins its third-party packages in
   `typescript-runtime-lock.json`, an npm lockfile (invarith's decision D82). One
   that holds the Java tools lists their jars under `java_runtime` (D86). One that
   holds the C# tools lists their archive under `csharp_tools` (D121, D122), and one
   that holds the Go tools, theirs under `go_tools` (D132).
   Under `markers`, it lists the files that make a project need each of those
   runtimes, each a file's name or a pattern of one (D87); a release from before
   markers makes a TypeScript project one with a `package.json` (D84).
3. **The inputs:** the server, the run's time, the project, and its interpreter,
   Node.js, JDK, `dotnet` and `go`. The project needs each runtime the release holds
   one of whose markers is in the project's directory: TypeScript's for a
   `package.json`, the Java tools for a Gradle or Maven build file, the C# tools for
   a project file, a solution or a `global.json`, and the Go tools for a `go.mod` or
   a `go.work`, unless the `skip-languages` input leaves the language out, with a
   notice. A TypeScript project needs its Node.js. A Java project needs its JDK's
   `java`, with a `javac` beside the one any links lead to, a C# project its
   `dotnet`, and a Go project its `go`, if the workflow sets the `java`, `dotnet` or
   `go` input; left at its default, with none found, the language's tools
   aren't installed, with a warning, since the project's build files needn't mean
   its claims are bound in that language. A project that needs another language's
   runtime the step installs needs no interpreter if the `python` input is its
   default and either none is found or the Python runtime can't be installed for it
   (step 6); one that needs none needs an interpreter, as a Python project does, and
   with none, the step stops, saying what it didn't find.
4. **The job's OIDC token,** for invarith's audience, and with it, the Run API's
   short-lived links to the release's packages (`GET /v1/releases/{version}`), of
   which it keeps those of the packages the project needs.
5. **The packages,** each downloaded and checked against the SHA-256 the release
   lists. One the Run API doesn't offer, or lists with another SHA-256, stops here.
6. **The installs,** under `$RUNNER_TEMP/invarith`, never into the project's
   environment:
   - the CLI, the verifier, the core and the adapters in a virtual environment of
     their own, on the Python the CLI needs;
   - the Python harness runtime and its pinned packages in a directory of their own,
     for the project's interpreter, which `invarith check --tools` names;
   - for a TypeScript project, the TypeScript runtime's pinned packages in a
     directory of their own, which `invarith check --typescript-tools` names,
     installed by the npm beside the project's Node.js, or else the job's, from the
     release's lockfile, with `npm ci --ignore-scripts`, and the runtime's package
     unpacked beside them, in `node_modules/@invarith/runtime`;
   - for a Java project, the Java tools' jars in a directory of their own, as
     `runtime.jar` and `maven-extension.jar`, which `invarith check --java-tools`
     names. Then `invarith setup --language java --in-place` asks the project's own
     build, which the workflow has run, for its classpath where it is, on the job's
     PATH and without the job's means of asking for OIDC tokens, since it runs the
     project's build scripts, and for at most the `minutes` input's time. A build
     that can't give it, in that time, leaves each claim bound in Java unknown, with
     a warning, since the project's build files needn't mean its claims are bound in
     Java;
   - for a C# project, the C# tools' archive unpacked in a directory of its own,
     which `invarith check --csharp-tools` names. Then `invarith setup --language
     csharp --in-place` builds the project where the workflow restored and built it,
     without restoring, and records what it built, on the job's PATH with the
     project's `dotnet`'s directory first, as Java's build runs, and for at most the
     `minutes` input's time; one that fails, or runs past it, leaves each claim
     bound in C# unknown, with a warning;
   - for a Go project, the Go tools' archive, the Go runtime's source, unpacked in a
     directory of its own, which `invarith check --go-tools` names. Then `invarith
     setup --language go --in-place` downloads and builds the modules that hold the
     project, with the job's network, and records them, on the job's PATH with the
     project's `go` first, through a directory holding only a link to it, as the
     other builds run, and for at most the
     `minutes` input's time; one that fails, or runs past it, leaves each claim
     bound in Go unknown, with a warning.

   The third-party packages are installed from the release's lists with
   `--require-hashes`, or from its lockfile, which pins each npm package with its
   integrity, and invarith's wheels with `--no-deps`, so nothing is resolved from a
   package index.
7. **`invarith check`,** with the project, its interpreter, Node.js, JDK and
   `dotnet`, the runtimes' directories, the Java classpath, the C# build's record,
   the Go modules' record, with the project's `go` first on the PATH, and the run's
   time, on the job's own PATH, which bootstrap.sh hands on as INVARITH_JOB_PATH. Its
   exit code is the step's.

This script finds the executables the inputs name on that PATH too. bootstrap.sh hands
it the python input as the workflow gave it, so it can tell the input left at its
default, or set to `python`, which is the default, from any other the workflow set.

A token, and a download link, is never printed. Nothing it runs but `invarith check`,
which signs in with them, is given the job's means of asking for OIDC tokens. That
keeps them from what reads its own environment: a process the runner's user runs
could still read them from this script's, or the step's shell's, through /proc. It
exits with 2, saying why, wherever it stops before the check, and with 0 on a pull
request it doesn't verify (step 1).
"""

import hashlib
import http.client
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn, Protocol, TextIO, cast

# The audience the Run API accepts the job's OIDC token for.
AUDIENCE = "https://invarith.ai"

# The Python the CLI's environment is created on.
CLI_PYTHON = "3.15"

# Where plain `http` is allowed for the server: this machine, as for a test stack.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# How long to wait for an answer, in seconds.
TIMEOUT = 60

RELEASE = "invarith.json"
CLI_REQUIREMENTS = "cli.txt"
RUNTIME_REQUIREMENTS = "runtime.txt"
RUNTIME_WHEEL = "invarith_runtime-"
TYPESCRIPT_LOCK = "typescript-runtime-lock.json"
TYPESCRIPT_PACKAGE = "invarith-typescript-runtime-"
# The Java tools' jars, by the start of each one's name, and the name the Java adapter
# takes each by, in the Java tools' directory (invarith's D86).
JAVA_JARS = {
    "invarith-runtime-": "runtime.jar",
    "invarith-maven-extension-": "maven-extension.jar",
}
# The C# tools' archive, by the start of its name: a gzipped tar of the directory
# the C# adapter is given, the runtime's assembly and the tools' program (invarith's
# D121).
CSHARP_TOOLS = "invarith-csharp-tools-"
# The Go tools' archive, by the start of its name: a gzipped tar of the Go runtime's
# source, the directory the Go adapter is given (invarith's D132).
GO_TOOLS = "invarith-go-tools-"

# The `python`, `node`, `java`, `dotnet` and `go` inputs' defaults, as action.yml
# gives them, or as an input left empty means.
DEFAULT_PYTHON = "python"
DEFAULT_NODE = "node"
DEFAULT_JAVA = "java"
DEFAULT_DOTNET = "dotnet"
DEFAULT_GO = "go"

# The npm package the TypeScript runtime's install writes, and what makes a project a
# TypeScript project, in its directory, for a release whose invarith.json names no
# markers (invarith's D84).
PACKAGE_JSON = "package.json"

# The languages, besides Python, whose runtimes a release may hold, in the order
# they're installed, each with its name for people.
LANGUAGES = {"typescript": "TypeScript", "java": "Java", "csharp": "C#", "go": "Go"}


@dataclass(frozen=True)
class Toolchain:
    """What a language whose runtime the step installs for a project's build files
    needs on the runner, for people: what the project has, the toolchain that builds
    and runs it, the action that sets it up, and the input that names it."""

    build: str
    toolchain: str
    setup: str
    named: str


# The languages whose harnesses run on a toolchain the workflow sets up, which the
# step does without, with a warning, when it's left at its default and isn't found.
TOOLCHAINS = {
    "java": Toolchain(
        "a Java build",
        "a JDK",
        "actions/setup-java",
        "the java input to the project's JDK's java",
    ),
    "csharp": Toolchain(
        "a C# project",
        ".NET",
        "actions/setup-dotnet",
        "the dotnet input to the project's dotnet",
    ),
    "go": Toolchain(
        "a Go module or workspace",
        "Go",
        "actions/setup-go",
        "the go input to the project's go",
    ),
}

# The registry the TypeScript runtime's lockfile pins its packages from.
NPM_REGISTRY = "https://registry.npmjs.org/"

# The job's means of asking for OIDC tokens, which nothing this script runs is given
# but `invarith check`, which signs in with them.
TOKEN_VARIABLES = ("ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_ID_TOKEN_REQUEST_TOKEN")


class Stop(Exception):
    """The step can't go on. The message says why, for the person."""


# A request ID in the form invarith's server gives one: 32 lowercase hexadecimal
# digits (its middleware's token_hex(16)). One in another form has nothing to find in
# its logs, so it isn't shown.
REQUEST_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes
    # By lowercase name.
    headers: Mapping[str, str] = field(default_factory=dict[str, str])

    def json(self) -> dict[str, Any]:
        try:
            found: object = json.loads(self.body)
        except ValueError, RecursionError:  # RecursionError: nested too deeply
            return {}
        return cast(dict[str, Any], found) if isinstance(found, dict) else {}


# Sends one GET request: the URL and the headers.
type Fetch = Callable[[str, Mapping[str, str]], Answer]
# The exit code a command gives when it's stopped at its time limit, as coreutils'
# timeout gives.
TIMED_OUT = 124


class Run(Protocol):
    """Runs one command, with an environment if given, and gives its exit code, or
    TIMED_OUT if it's still running after `timeout` seconds, when it's stopped, with
    every process it started."""

    def __call__(
        self,
        command: Sequence[str],
        environment: Mapping[str, str] | None,
        timeout: float | None = None,
    ) -> int: ...


@dataclass(frozen=True)
class Release:
    """What this action release names: the invarith release's version, each
    package's name and SHA-256, and the pinned third-party packages' lists; if it
    holds the TypeScript runtime, its npm package, with its SHA-256, and the lockfile
    that pins its third-party packages; if it holds the Java tools, their jars, with
    their SHA-256s; if it holds the C# or the Go tools, each one's archive, with its
    SHA-256; and the files that make a project need each runtime."""

    version: str
    packages: dict[str, str]
    cli_requirements: Path
    runtime_requirements: Path
    typescript: tuple[str, str] | None = None
    typescript_lock: Path | None = None
    # The Java tools' jars, each with its SHA-256, if the release holds them.
    java: dict[str, str] | None = None
    # The C# tools' archive, with its SHA-256, if the release holds it.
    csharp: tuple[str, str] | None = None
    # The Go tools' archive, with its SHA-256, if the release holds it.
    go: tuple[str, str] | None = None
    # By language, the files whose presence in a project's directory makes the
    # bootstrapper install that language's runtime for it (invarith's D87).
    markers: dict[str, tuple[str, ...]] = field(default_factory=dict[str, Any])


@dataclass(frozen=True)
class Inputs:
    """The action's inputs. `python` is the project's interpreter, or None if it
    wasn't found; `python_given`, `node`, `java`, `dotnet` and `go` are the inputs as
    given, or their defaults; `java_set`, `dotnet_set` and `go_set` are whether the
    workflow set the java, dotnet and go inputs, which action.yml gives as empty if
    it didn't; and `skipped` are the languages the skip-languages input leaves out,
    named in lower case, in whatever case it gives them."""

    server: str
    minutes: str
    project: Path
    python: str | None
    python_given: str
    node: str
    java: str
    java_set: bool = False
    dotnet: str = DEFAULT_DOTNET
    dotnet_set: bool = False
    go: str = DEFAULT_GO
    go_set: bool = False
    skipped: frozenset[str] = frozenset()


def fetch(url: str, headers: Mapping[str, str]) -> Answer:
    """The answer to a GET of `url`, an error status's included, whose caller says
    what the status means, so an error's body that can't be read is left empty. Any
    other answer that can't be had stops the step, naming only the URL's host, never
    the URL, which can be a signed link: an address that isn't valid, a server that
    can't be reached, or an answer cut short or that isn't HTTP. http.client raises
    the last two as its own exceptions, or as an OSError where the connection is
    reset or times out partway through."""
    host = _host(url)
    try:
        request = urllib.request.Request(url, headers=dict(headers))
        response = urllib.request.urlopen(request, timeout=TIMEOUT)
    except urllib.error.HTTPError as error:
        with error:
            try:
                return Answer(error.code, error.read(), _lowercase(error.headers))
            except http.client.HTTPException, OSError:
                return Answer(error.code, b"", _lowercase(error.headers))
    except ValueError, http.client.InvalidURL:
        raise Stop(f"{host}'s address isn't valid") from None
    except (urllib.error.URLError, OSError) as error:
        raise Stop(f"{host} couldn't be reached: {_reason(error)}") from None
    except http.client.HTTPException as error:
        raise Stop(f"{host}'s answer couldn't be read: {_name(error)}") from None
    with response:
        try:
            return Answer(
                response.status, response.read(), _lowercase(response.headers)
            )
        except (http.client.HTTPException, OSError) as error:
            raise Stop(f"{host}'s answer couldn't be read: {_name(error)}") from None


def _lowercase(headers: Any) -> dict[str, str]:
    return {str(name).lower(): str(value) for name, value in headers.items()}


def run(
    command: Sequence[str],
    environment: Mapping[str, str] | None,
    timeout: float | None = None,
) -> int:
    # A command with a time limit runs in a session of its own, so stopping it stops
    # every process it started, such as the build tool `invarith setup` runs, not
    # only its own.
    process = subprocess.Popen(
        list(command),
        env=None if environment is None else dict(environment),
        start_new_session=timeout is not None,
    )
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        return TIMED_OUT


def main(
    environment: Mapping[str, str] = os.environ,
    *,
    send: Fetch = fetch,
    execute: Run = run,
    out: TextIO = sys.stdout,
) -> int:
    try:
        return bootstrap(environment, send=send, execute=execute, out=out)
    except Stop as error:
        print(f"::error title=invarith::{_escaped(str(error))}", file=out)
        return 2
    except OSError as error:
        # A file the step writes, such as on a full disk, or a command it can't start:
        # the tools can't be had, so it stops as for a Stop, saying what failed. The
        # error names at most a local path, never a link, since fetch makes Stops of
        # the network's.
        said = f"The step couldn't go on: {error}"
        print(f"::error title=invarith::{_escaped(said)}", file=out)
        return 2


def bootstrap(
    environment: Mapping[str, str], *, send: Fetch, execute: Run, out: TextIO
) -> int:
    if not from_this_repository(environment, out):
        return 0
    action = Path(_required(environment, "GITHUB_ACTION_PATH"))
    release = read_release(action / "release")
    inputs = read_inputs(environment)
    found = project_languages(release, inputs.project)
    skipped = [language for language in found if language in inputs.skipped]
    languages = tuple(language for language in found if language not in skipped)
    node = project_node(inputs.node, environment) if "typescript" in languages else None
    # By language, why its toolchain, left at its default, wasn't found, so the
    # project is checked without its runtime.
    missing: dict[str, str | None] = {}
    java, missing["java"] = (
        project_java(inputs, environment) if "java" in languages else (None, None)
    )
    dotnet, missing["csharp"] = (
        project_dotnet(inputs, environment) if "csharp" in languages else (None, None)
    )
    go, missing["go"] = (
        project_go(inputs, environment) if "go" in languages else (None, None)
    )
    without = {language: why for language, why in missing.items() if why is not None}
    languages = tuple(language for language in languages if language not in without)
    python = project_python(inputs, languages, out, without=without)
    home = Path(_required(environment, "RUNNER_TEMP")) / "invarith"
    home.mkdir(parents=True, exist_ok=True)
    token = job_token(environment, send)
    wanted = files(release, languages)
    links = release_links(inputs.server, release.version, wanted, token, send)
    downloaded = download(wanted, links, home / "packages", send)
    uv = environment.get("UV") or shutil.which("uv") or "uv"
    install(uv, release, downloaded, home, environment, execute)
    tools = None
    if python is not None:
        # A project that needs another language's runtime needs no Python, so an
        # interpreter left at the default that can't take the runtime, such as one
        # too old, isn't fatal.
        optional = bool(languages) and inputs.python_given == DEFAULT_PYTHON
        tools = install_python(
            uv, release, downloaded, home, python, environment, execute
        )
        if tools is None and without and not optional:
            raise Stop(
                _nothing_to_check(
                    without,
                    f"invarith's Python runtime couldn't be installed for {python} "
                    "either, its message above",
                )
            )
        if tools is None and not optional:
            raise Stop("uv couldn't install the Python runtime; its message is above.")
        if tools is None:
            print(
                f"::notice title=invarith::invarith's Python runtime couldn't be "
                f"installed for {python}, so invarith checks this {_kind(languages)} "
                "project without it, and can't check a claim bound in Python. To "
                "check one, set the python input to the project's interpreter.",
                file=out,
            )
    # Only once the step is known to go on: neither a toolchain nor Python stops it.
    # What the project has is the toolchain's build, such as a Java build, which a
    # Kotlin project's Gradle or Maven build file is too, or else the language's files.
    for language in skipped:
        name = LANGUAGES[language]
        toolchain = TOOLCHAINS.get(language)
        has = toolchain.build if toolchain is not None else f"{name} files"
        print(
            f"::notice title=invarith::The project has {has}, but the "
            f"skip-languages input leaves {name} out, so invarith checks it without "
            f"its {name} runtime, and can't check a claim bound in {name}.",
            file=out,
        )
    for language, why in without.items():
        print(toolchain_warning(language, why), file=out)
    cli = str(home / "cli" / "bin" / "invarith")
    command = [
        cli,
        "--server",
        inputs.server,
        "check",
        "--project",
        str(inputs.project),
    ]
    if python is not None and tools is not None:
        command += ["--python", python, "--tools", str(tools)]
    if node is not None and release.typescript is not None:
        package = downloaded[release.typescript[0]]
        typescript_tools = install_typescript(
            release, package, home, node, environment, execute
        )
        command += ["--node", node.node, "--typescript-tools", str(typescript_tools)]
    if java is not None:
        java_tools = install_java(release, downloaded, home)
        command += ["--java", java, "--java-tools", str(java_tools)]
        classpath = java_classpath(
            cli,
            inputs.project,
            home,
            java_tools,
            inputs.minutes,
            environment,
            execute,
            out,
        )
        if classpath is not None:
            command += ["--java-classpath", str(classpath)]
    if dotnet is not None:
        csharp_tools = install_csharp(release, downloaded, home)
        command += ["--dotnet", dotnet, "--csharp-tools", str(csharp_tools)]
        built = csharp_build(
            cli, inputs.project, home, dotnet, inputs.minutes, environment, execute, out
        )
        if built is not None:
            command += ["--csharp-build", str(built)]
    go_bin = None if go is None else go_directory(home, go)
    if go_bin is not None:
        go_tools = install_go(release, downloaded, home)
        modules = go_modules(
            cli,
            inputs.project,
            home,
            go_bin,
            go_tools,
            inputs.minutes,
            environment,
            execute,
            out,
        )
        command += ["--go-tools", str(go_tools)]
        if modules is not None:
            command += ["--go-modules", str(modules)]
    command += ["--minutes", inputs.minutes]
    print(f"invarith {release.version} is installed; checking.", file=out)
    job = dict(environment)
    job["PATH"] = _job_path(environment)
    if go_bin is not None:
        # A Go harness is built with the `go` first on the PATH, which must be the one
        # the setup built the project, and the standard library's overlays, with.
        job["PATH"] = os.pathsep.join([str(go_bin), job["PATH"]])
    return execute(command, job)


def from_this_repository(environment: Mapping[str, str], out: TextIO) -> bool:
    """Whether to go on: not for `pull_request_target`, which it refuses, nor for a
    pull request from a fork, which it says it doesn't verify."""
    event = environment.get("GITHUB_EVENT_NAME", "")
    if event == "pull_request_target":
        raise Stop(
            "invarith/action must never run under pull_request_target, which would "
            "run a fork's code with this repository's permissions. Run it under "
            "pull_request instead."
        )
    if event != "pull_request":
        return True
    payload = _event(environment)
    pull = _fields(payload.get("pull_request"))
    head = pull.get("head")
    base_repository = _fields(_fields(pull.get("base")).get("repo")).get("id")
    head_repository = _fields(_fields(head).get("repo")).get("id")
    if base_repository is None:
        raise Stop("The pull request's event names no base repository.")
    if head_repository is not None and head_repository == base_repository:
        return True
    print(
        "::notice title=invarith::This pull request comes from a fork, so invarith "
        "doesn't verify it: GitHub gives a fork's workflows no OIDC token. The "
        "default-branch run checks the code once it merges.",
        file=out,
    )
    return False


def read_release(directory: Path) -> Release:
    """The invarith release this action release names, from `release/`."""
    named = directory / RELEASE
    if not named.is_file():
        raise Stop(
            "This commit of invarith/action names no invarith release. Pin the action "
            "to a release tag, invarith/action@vX.Y.Z, or to a release's commit."
        )
    try:
        found = _fields(json.loads(named.read_text()))
    except ValueError, RecursionError:
        raise Stop(f"release/{RELEASE} isn't JSON.") from None
    version = found.get("version")
    listed = _fields(found.get("packages"))
    packages = {
        name: sha
        for name, sha in listed.items()
        if isinstance(sha, str) and len(sha) == 64
    }
    if not isinstance(version, str) or not packages or len(packages) != len(listed):
        raise Stop(f"release/{RELEASE} needs a version and each package's SHA-256.")
    if sum(name.startswith(RUNTIME_WHEEL) for name in packages) != 1:
        raise Stop(f"release/{RELEASE} needs one runtime package.")
    for requirements in (CLI_REQUIREMENTS, RUNTIME_REQUIREMENTS):
        if not (directory / requirements).is_file():
            raise Stop(f"release/{requirements} is missing.")
    typescript: tuple[str, str] | None = None
    lock: Path | None = None
    if "typescript_runtime" in found:
        typescript = _typescript_package(found["typescript_runtime"])
        lock = directory / TYPESCRIPT_LOCK
        if not lock.is_file():
            raise Stop(f"release/{TYPESCRIPT_LOCK} is missing.")
        _package_json(lock.read_text())
    java = _java_jars(found["java_runtime"]) if "java_runtime" in found else None
    csharp = (
        _tools_archive(found["csharp_tools"], CSHARP_TOOLS, "C#", "csharp_tools")
        if "csharp_tools" in found
        else None
    )
    go = (
        _tools_archive(found["go_tools"], GO_TOOLS, "Go", "go_tools")
        if "go_tools" in found
        else None
    )
    held = {
        "typescript": typescript is not None,
        "java": java is not None,
        "csharp": csharp is not None,
        "go": go is not None,
    }
    return Release(
        version=version,
        packages=packages,
        cli_requirements=directory / CLI_REQUIREMENTS,
        runtime_requirements=directory / RUNTIME_REQUIREMENTS,
        typescript=typescript,
        typescript_lock=lock,
        java=java,
        csharp=csharp,
        go=go,
        markers=_markers(found, held),
    )


def _typescript_package(listed: object) -> tuple[str, str]:
    """The TypeScript runtime's npm package, and its SHA-256, as `invarith.json` lists
    it under `typescript_runtime`."""
    entries = list(_fields(listed).items())
    if len(entries) == 1:
        name, sha = entries[0]
        named = name.startswith(TYPESCRIPT_PACKAGE) and name.endswith(".tgz")
        if named and "/" not in name and isinstance(sha, str) and len(sha) == 64:
            return name, sha
    raise Stop(
        f"release/{RELEASE} needs the TypeScript runtime's npm package, and its "
        "SHA-256, under typescript_runtime."
    )


def _java_jars(listed: object) -> dict[str, str]:
    """The Java tools' jars, each with its SHA-256, as `invarith.json` lists them under
    `java_runtime`: one of each, the runtime's and the Maven extension's."""
    jars = _fields(listed)
    named = [
        [
            name
            for name, sha in jars.items()
            if name.startswith(prefix)
            and name.endswith(".jar")
            and "/" not in name
            and isinstance(sha, str)
            and len(sha) == 64
        ]
        for prefix in JAVA_JARS
    ]
    if len(jars) != len(JAVA_JARS) or any(len(names) != 1 for names in named):
        raise Stop(
            f"release/{RELEASE} needs the Java tools' jars, the runtime's and the "
            "Maven extension's, and each one's SHA-256, under java_runtime."
        )
    return {name: cast(str, jars[name]) for (name,) in named}


def _tools_archive(listed: object, prefix: str, name: str, key: str) -> tuple[str, str]:
    """A language's tools' archive, and its SHA-256, as `invarith.json` lists it under
    `key`: one gzipped tar, whose name starts with `prefix`."""
    entries = list(_fields(listed).items())
    if len(entries) == 1:
        archive, sha = entries[0]
        named = archive.startswith(prefix) and archive.endswith(".tar.gz")
        if named and "/" not in archive and isinstance(sha, str) and len(sha) == 64:
            return archive, sha
    raise Stop(
        f"release/{RELEASE} needs the {name} tools' archive, and its SHA-256, under "
        f"{key}."
    )


def _markers(
    found: dict[str, Any], held: Mapping[str, bool]
) -> dict[str, tuple[str, ...]]:
    """By language, the files that make a project need its runtime, as `invarith.json`
    lists them under `markers` (invarith's D87): each a file's name, or a pattern of
    one with `*`, `?` or `[`, as C#'s `*.csproj` is, looked for in the project's
    directory. A release from before markers, such as v0.8.0's, makes a TypeScript
    project one with a package.json (D84). Each runtime the release holds needs its
    markers, and each language with markers needs its runtime."""
    if "markers" in found:
        listed = _fields(found["markers"])
        markers = {
            language: tuple(cast(list[str], files))
            for language, files in listed.items()
            if isinstance(files, list)
            and files
            and all(_file_name(f) for f in cast(list[object], files))
        }
        if len(markers) != len(listed):
            raise Stop(
                f"release/{RELEASE} needs each language's markers, under markers, as "
                "a list of the names of files."
            )
        for language in markers:
            # A runtime dropped from a release whose markers still name it would
            # otherwise leave its projects without it, and without a word.
            if not held.get(language, False):
                raise Stop(
                    f"release/{RELEASE} names markers for {language}, but holds no "
                    "runtime for it."
                )
    else:
        markers = {"typescript": (PACKAGE_JSON,)}
    for language, name in LANGUAGES.items():
        if held[language] and language not in markers:
            raise Stop(
                f"release/{RELEASE} holds the {name} runtime, but names no markers "
                "for it."
            )
    return markers


def _file_name(given: object) -> bool:
    """Whether `given` is a file's name, with no directory in it."""
    return (
        isinstance(given, str)
        and given not in ("", ".", "..")
        and "/" not in given
        and "\\" not in given
    )


def read_inputs(environment: Mapping[str, str]) -> Inputs:
    server = environment.get("INVARITH_SERVER", "").rstrip("/")
    try:
        parsed = urllib.parse.urlsplit(server)
        scheme, host = parsed.scheme, parsed.hostname
    except ValueError:  # such as a bracketed host that isn't an IPv6 address
        scheme, host = "", None
    local = scheme == "http" and host in LOCAL_HOSTS
    if not host or not (scheme == "https" or local):
        raise Stop(
            "The server input must be an https address, or http on this machine."
        )
    minutes = environment.get("INVARITH_MINUTES", "15")
    try:
        if not (math.isfinite(float(minutes)) and float(minutes) > 0):
            raise ValueError
    except ValueError:
        raise Stop("The minutes input must be a number of minutes above 0.") from None
    given = environment.get("INVARITH_PYTHON") or DEFAULT_PYTHON
    project = Path(environment.get("INVARITH_PROJECT", ".")).resolve()
    skipped = frozenset(
        name.lower()
        for name in environment.get("INVARITH_SKIP_LANGUAGES", "")
        .replace(",", " ")
        .split()
    )
    unknown = sorted(skipped - set(LANGUAGES))
    if unknown:
        *others, last = LANGUAGES
        raise Stop(
            f"The skip-languages input names {', '.join(unknown)}, but it can leave "
            f"out only {', '.join(others)} and {last}, the languages whose runtimes "
            "the action installs for a project's build files."
        )
    return Inputs(
        server=server,
        minutes=minutes,
        project=project,
        python=_executable(given, _job_path(environment)),
        python_given=given,
        node=environment.get("INVARITH_NODE") or DEFAULT_NODE,
        java=environment.get("INVARITH_JAVA") or DEFAULT_JAVA,
        java_set=bool(environment.get("INVARITH_JAVA")),
        dotnet=environment.get("INVARITH_DOTNET") or DEFAULT_DOTNET,
        dotnet_set=bool(environment.get("INVARITH_DOTNET")),
        go=environment.get("INVARITH_GO") or DEFAULT_GO,
        go_set=bool(environment.get("INVARITH_GO")),
        skipped=skipped,
    )


def project_languages(release: Release, project: Path) -> tuple[str, ...]:
    """The languages besides Python whose runtimes the project needs, in the order
    they're installed: each whose runtime the release holds, with one of its markers
    in the project's directory (invarith's D84, D86 and D87)."""
    held = {
        "typescript": release.typescript is not None,
        "java": release.java is not None,
        "csharp": release.csharp is not None,
        "go": release.go is not None,
    }
    return tuple(
        language
        for language in LANGUAGES
        if held[language]
        and any(_marked(project, marker) for marker in release.markers[language])
    )


def _marked(project: Path, marker: str) -> bool:
    """Whether the project's directory itself holds a file the marker names: a
    file's name, or, with `*`, `?` or `[`, a pattern of one, such as `*.csproj`."""
    if any(character in marker for character in "*?["):
        return any(path.is_file() for path in project.glob(marker))
    return (project / marker).is_file()


def _kind(languages: Sequence[str]) -> str:
    """What the project is, for people, by the languages besides Python it needs."""
    return " and ".join(LANGUAGES[language] for language in languages)


def project_python(
    inputs: Inputs,
    languages: Sequence[str],
    out: TextIO,
    *,
    without: Mapping[str, str] | None = None,
) -> str | None:
    """The project's interpreter. A project that needs another language's runtime
    needs none if the python input is its default and isn't found: Python's runtime
    isn't installed, and a notice says so (invarith's D84 and D86). A Java or C#
    project whose toolchain wasn't found, `without` saying why, by language, is
    checked as one without that language's build, so it needs an interpreter: with
    none, the step stops, saying that neither the toolchain nor an interpreter was
    found, since either would do."""
    if inputs.python is not None:
        return inputs.python
    if languages and inputs.python_given == DEFAULT_PYTHON:
        print(
            f"::notice title=invarith::No python was found, so invarith checks this "
            f"{_kind(languages)} project without its Python runtime, and can't check "
            "a claim bound in Python. To check one, set the python input to the "
            "project's interpreter.",
            file=out,
        )
        return None
    if without and inputs.python_given == DEFAULT_PYTHON:
        raise Stop(_nothing_to_check(without, "no python was found either"))
    raise Stop(
        f"The project's interpreter, {inputs.python_given}, wasn't found. Set the "
        "python input to the interpreter the project's dependencies are installed "
        "for."
    )


@dataclass(frozen=True)
class Node:
    """The project's Node.js, and the npm that installs the TypeScript runtime for
    it, with `path`, the PATH npm runs with: the Node.js's directory, then the
    job's."""

    node: str
    npm: str
    path: str


def project_node(given: str, environment: Mapping[str, str]) -> Node:
    """The project's Node.js, for a TypeScript project: the node input, found on the
    job's PATH if it's a name, and made absolute if it's a path; and npm, beside it
    or on the job's PATH."""
    node = _executable(given, _job_path(environment))
    if node is None:
        raise Stop(
            "The project is a TypeScript project, so invarith checks it with its "
            f"TypeScript runtime, on the project's Node.js, but {given} wasn't found. "
            "Set up Node.js before the invarith step, such as with "
            "actions/setup-node, or set the node input to the project's Node.js."
        )
    path = os.pathsep.join([os.path.dirname(node), _job_path(environment)])
    npm = shutil.which("npm", path=path)
    if npm is None:
        raise Stop(
            f"npm wasn't found beside the project's Node.js, {node}, or on the job's "
            "PATH, so the TypeScript runtime can't be installed. Set up Node.js with "
            "its npm, such as with actions/setup-node."
        )
    return Node(node=node, npm=npm, path=path)


def project_java(
    inputs: Inputs, environment: Mapping[str, str]
) -> tuple[str | None, str | None]:
    """The project's JDK's `java`, for a Java project, or None and why there's none:
    the java input, found on the job's PATH if it's a name, and made absolute if it's
    a path, with any links it goes through followed, to the JDK's own `java`, which
    needs a `javac` beside it to compile the harnesses (invarith's D86). A link, such
    as `/usr/bin/java`, may lead to one JDK while `/usr/bin/javac` leads to another.

    With the java input left at its default, a project needs no JDK: its build files
    needn't mean its claims are bound in Java, so with none found, the Java tools
    aren't installed, and each claim bound in Java is unknown, which
    `toolchain_warning` says. A java input the workflow sets, even to `java`, must
    be a JDK's."""
    found = _executable(inputs.java, _job_path(environment))
    java = None if found is None else os.path.realpath(found)
    javac = None if java is None else Path(java).with_name("javac")
    if java is not None and javac is not None and _runs(javac):
        return java, None
    if java is None:
        problem = f"{inputs.java} wasn't found"
    else:
        problem = f"there's no javac beside {java}, so it isn't a JDK's java"
    if not inputs.java_set:
        return None, problem
    raise Stop(
        f"The project's JDK, the java input, is {inputs.java}, but {problem}. Set the "
        "java input to the java of the JDK the project builds with."
    )


def project_dotnet(
    inputs: Inputs, environment: Mapping[str, str]
) -> tuple[str | None, str | None]:
    """The project's `dotnet`, for a C# project, or None and why there's none: the
    dotnet input, found on the job's PATH if it's a name, and made absolute if it's a
    path (invarith's D122). Its SDK compiles the harnesses, and it runs them.

    With the dotnet input left at its default, a project needs no `dotnet`, as one
    with Java's build files needs no JDK: its project files needn't mean its claims
    are bound in C#, so with none found, the C# tools aren't installed, and each
    claim bound in C# is unknown, which `toolchain_warning` says. A dotnet input the
    workflow sets, even to `dotnet`, must be found."""
    dotnet = _executable(inputs.dotnet, _job_path(environment))
    if dotnet is not None:
        return dotnet, None
    problem = f"{inputs.dotnet} wasn't found"
    if not inputs.dotnet_set:
        return None, problem
    raise Stop(
        f"The project's dotnet, the dotnet input, is {inputs.dotnet}, but {problem}. "
        "Set the dotnet input to the dotnet the project builds with."
    )


def project_go(
    inputs: Inputs, environment: Mapping[str, str]
) -> tuple[str | None, str | None]:
    """The project's `go`, for a Go project, or None and why there's none: the go
    input, found on the job's PATH if it's a name, and made absolute if it's a path.
    The setup builds the project, and the standard library's overlays, with it, and
    the check its harnesses, with `GOTOOLCHAIN=local`, so it's never another
    toolchain the project's `go` or `toolchain` line names (invarith's D107). The
    setup refuses one older than Go 1.26, or than the project's `go` line, or one
    under a module cache, saying why.

    With the go input left at its default, a project needs no `go`, as one with
    Java's build files needs no JDK: with none found, the Go tools aren't installed,
    and each claim bound in Go is unknown, which `toolchain_warning` says. A go input
    the workflow sets, even to `go`, must be found."""
    go = _executable(inputs.go, _job_path(environment))
    if go is not None:
        return go, None
    problem = f"{inputs.go} wasn't found"
    if not inputs.go_set:
        return None, problem
    raise Stop(
        f"The project's go, the go input, is {inputs.go}, but {problem}. Set the go "
        "input to the go the project builds with."
    )


def toolchain_warning(language: str, problem: str) -> str:
    """The warning for a project checked without a language's tools, for want of its
    toolchain, and why."""
    needed, name = TOOLCHAINS[language], LANGUAGES[language]
    return (
        f"::warning title=invarith::The project has {needed.build}, but {problem}, "
        f"so invarith checks it without its {name} tools, and each claim bound in "
        f"{name} is unknown. To check one, set up {needed.toolchain} before the "
        f"invarith step, such as with {needed.setup}, or set {needed.named}."
    )


def _nothing_to_check(without: Mapping[str, str], nor: str) -> str:
    """Why the step stops for a project none of whose languages' toolchains were
    found, `without` saying why for each, with no Python runtime either, `nor`
    saying why. It names each, so one run says all the project lacks."""
    needed = [TOOLCHAINS[language] for language in without]
    return (
        f"The project has {_both(n.build for n in needed)}, but "
        f"{_both(without.values())}, and {nor}, so invarith has nothing to check it "
        f"on. Set up {_both(n.toolchain for n in needed)} before the invarith step, "
        f"such as with {_both(n.setup for n in needed)}, or set "
        f"{_both(n.named for n in needed)}."
    )


def _both(parts: Iterable[str]) -> str:
    """Each of `parts`, joined with "and"."""
    return " and ".join(parts)


def _runs(path: Path) -> bool:
    """Whether `path` is an executable file."""
    return path.is_file() and os.access(path, os.X_OK)


def job_token(environment: Mapping[str, str], send: Fetch) -> str:
    """A new OIDC token for the job, for invarith's audience."""
    url = environment.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
    bearer = environment.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "")
    if not url or not bearer:
        raise Stop(
            "GitHub gave this job no OIDC token. The job needs `permissions: "
            "id-token: write`."
        )
    joiner = "&" if "?" in url else "?"
    answer = send(
        f"{url}{joiner}audience={urllib.parse.quote(AUDIENCE, safe='')}",
        {"Authorization": f"Bearer {bearer}"},
    )
    value = answer.json().get("value")
    if answer.status != 200 or not isinstance(value, str) or not value:
        raise Stop(f"GitHub's token service answered {answer.status} with no token.")
    return value


def files(release: Release, languages: Sequence[str]) -> dict[str, str]:
    """The release's files to download, each with its SHA-256: its wheels; for a
    TypeScript project, the TypeScript runtime's npm package; for a Java project, the
    Java tools' jars; and for a C# or a Go project, the C# or the Go tools' archive."""
    wanted = dict(release.packages)
    if "typescript" in languages and release.typescript is not None:
        name, sha = release.typescript
        wanted[name] = sha
    if "java" in languages and release.java is not None:
        wanted |= release.java
    if "csharp" in languages and release.csharp is not None:
        name, sha = release.csharp
        wanted[name] = sha
    if "go" in languages and release.go is not None:
        name, sha = release.go
        wanted[name] = sha
    return wanted


def _request(answer: Answer, body: Mapping[str, object]) -> str:
    """The request's ID, which matches its entries in the server's logs, for the
    person to quote, as " (request ID <id>)": from the header the server's middleware
    sets on every answer, or else from an error's body; or nothing, where neither is
    in the server's form."""
    for given in (answer.headers.get("x-request-id"), body.get("request_id")):
        if isinstance(given, str) and REQUEST_ID.fullmatch(given):
            return f" (request ID {given})"
    return ""


def release_links(
    server: str, version: str, wanted: Mapping[str, str], token: str, send: Fetch
) -> dict[str, str]:
    """Each wanted file's download link, from the Run API."""
    answer = send(
        f"{server}/v1/releases/{urllib.parse.quote(version, safe='')}",
        {"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    body = answer.json()
    request = _request(answer, body)
    if answer.status != 200:
        message = body.get("message")
        said = f": {message}" if isinstance(message, str) and message else ""
        raise Stop(
            f"invarith's server answered {answer.status} for release "
            f"{version}{said}{request}"
        )
    listed = body.get("files")
    if not isinstance(listed, list):
        raise Stop(f"invarith's server listed no files for release {version}.{request}")
    offered: dict[str, tuple[str, str]] = {}
    for item in cast(list[object], listed):
        found = _fields(item)
        name, sha, url = found.get("name"), found.get("sha256"), found.get("url")
        if isinstance(name, str) and isinstance(sha, str) and isinstance(url, str):
            offered[name] = (sha, url)
    links: dict[str, str] = {}
    for name, sha in wanted.items():
        if name not in offered:
            raise Stop(f"invarith's server doesn't offer {name}.{request}")
        if offered[name][0] != sha:
            raise Stop(
                f"invarith's server lists another SHA-256 for {name} than this "
                f"action release does.{request}"
            )
        links[name] = offered[name][1]
    return links


def download(
    wanted: Mapping[str, str], links: Mapping[str, str], directory: Path, send: Fetch
) -> dict[str, Path]:
    """Each wanted file, downloaded and checked against its SHA-256, by name."""
    directory.mkdir(parents=True, exist_ok=True)
    found: dict[str, Path] = {}
    for name, sha in sorted(wanted.items()):
        answer = send(links[name], {})
        if answer.status != 200:
            raise Stop(f"{name}'s download answered {answer.status}.")
        if hashlib.sha256(answer.body).hexdigest() != sha:
            raise Stop(f"{name} doesn't match its SHA-256.")
        path = directory / Path(name).name
        path.write_bytes(answer.body)
        found[name] = path
    return found


def install(
    uv: str,
    release: Release,
    downloaded: Mapping[str, Path],
    home: Path,
    environment: Mapping[str, str],
    execute: Run,
) -> None:
    """Install the CLI, the verifier, the core and the adapters, in a virtual
    environment of their own, on a Python uv installs, made afresh each run, since an
    earlier run in the job leaves one, and uv makes none over one without `--clear`.
    uv runs without the job's means of asking for OIDC tokens, since it would build
    a pinned package that has only a source distribution, running its build
    backend."""
    venv = home / "cli"
    wheels = [downloaded[name] for name in sorted(release.packages)]
    others = [str(w) for w in wheels if not w.name.startswith(RUNTIME_WHEEL)]
    cli_python = str(venv / "bin" / "python")
    steps: list[tuple[str, list[str]]] = [
        (
            "the CLI's environment",
            [
                uv,
                "venv",
                "--no-config",
                "--clear",
                "--managed-python",
                "--python",
                CLI_PYTHON,
                str(venv),
            ],
        ),
        (
            "the CLI's pinned packages",
            [
                uv,
                "pip",
                "install",
                "--no-config",
                "--python",
                cli_python,
                "--require-hashes",
                "-r",
                str(release.cli_requirements),
            ],
        ),
        (
            "the CLI",
            [
                uv,
                "pip",
                "install",
                "--no-config",
                "--python",
                cli_python,
                "--no-deps",
                *others,
            ],
        ),
    ]
    for what, command in steps:
        if execute(command, _for_uv(environment)) != 0:
            raise Stop(f"uv couldn't install {what}; its message is above.")


def install_python(
    uv: str,
    release: Release,
    downloaded: Mapping[str, Path],
    home: Path,
    python: str,
    environment: Mapping[str, str],
    execute: Run,
) -> Path | None:
    """Install the Python runtime and its pinned packages, for the project's
    interpreter, and give their directory, or None if uv couldn't, whose message
    says why. An earlier run in the job leaves its runtime there, which uv would take
    as installed without checking its files or this interpreter, so it's removed
    first. uv runs the project's interpreter to install for it, and with it whatever
    the interpreter's site-packages run at startup, such as a dependency's `.pth`
    file, so it runs without the job's means of asking for OIDC tokens."""
    tools = home / "tools"
    _remove(tools)
    runtime = next(
        downloaded[name] for name in release.packages if name.startswith(RUNTIME_WHEEL)
    )
    commands = [
        [
            uv,
            "pip",
            "install",
            "--no-config",
            "--python",
            python,
            "--target",
            str(tools),
            "--require-hashes",
            "-r",
            str(release.runtime_requirements),
        ],
        [
            uv,
            "pip",
            "install",
            "--no-config",
            "--python",
            python,
            "--target",
            str(tools),
            "--no-deps",
            str(runtime),
        ],
    ]
    for command in commands:
        if execute(command, _without_tokens(environment)) != 0:
            return None
    return tools


def install_typescript(
    release: Release,
    package: Path,
    home: Path,
    node: Node,
    environment: Mapping[str, str],
    execute: Run,
) -> Path:
    """Install the TypeScript runtime, for the project's Node.js, and give its
    directory (invarith's D82 and D84): its pinned packages by the npm beside the
    project's Node.js, from the release's lockfile, with `npm ci`, which installs
    exactly those, checks each one's integrity, and, with `--ignore-scripts`, runs
    none of their code; then the runtime's package, unpacked beside them, where `npm
    install` puts a package, once `npm ci` has run, since it empties `node_modules`
    first.

    npm reads none of the job's npm configuration, from its files or its
    environment, such as the registry a workflow's `actions/setup-node` names for
    the project's own packages, which would replace the npm registry in the
    lockfile's URLs, or packages it omits, such as esbuild's binary, an optional
    one. It installs from the npm registry, as the lockfile pins, through the
    job's proxy, if it has one."""
    assert release.typescript_lock is not None
    tools = home / "typescript"
    tools.mkdir(parents=True, exist_ok=True)
    locked = release.typescript_lock.read_text()
    (tools / "package-lock.json").write_text(locked)
    (tools / PACKAGE_JSON).write_text(json.dumps(_package_json(locked), indent=2))
    # npm's user and global configuration files, each empty, and each its own file,
    # since npm refuses to read one file as both.
    config = home / "npm-config"
    config.mkdir(exist_ok=True)
    for name in ("user", "global"):
        (config / name).write_text("")
    npm_environment = {
        name: value
        for name, value in _without_tokens(environment).items()
        if not name.lower().startswith("npm_config_")
    }
    npm_environment |= {
        "PATH": node.path,
        "npm_config_userconfig": str(config / "user"),
        "npm_config_globalconfig": str(config / "global"),
        "npm_config_cache": str(home / "npm"),
        "npm_config_update_notifier": "false",
    }
    command = [
        node.npm,
        "ci",
        "--prefix",
        str(tools),
        "--registry",
        NPM_REGISTRY,
        "--replace-registry-host",
        "never",
        "--ignore-scripts",
        "--no-audit",
        "--no-fund",
    ]
    if execute(command, npm_environment) != 0:
        raise Stop(
            "npm couldn't install the TypeScript runtime's pinned packages; its "
            "message is above."
        )
    unpack(package, tools / "node_modules" / "@invarith" / "runtime")
    return tools


def _package_json(locked: str) -> dict[str, Any]:
    """The `package.json` the lockfile's root package implies: its name and its
    dependencies, which `npm ci` checks the lockfile against."""
    try:
        root = _fields(_fields(json.loads(locked).get("packages")).get(""))
    except ValueError, AttributeError, RecursionError:
        root = {}
    dependencies = _fields(root.get("dependencies"))
    if not dependencies or not all(
        isinstance(version, str) for version in dependencies.values()
    ):
        raise Stop(
            f"release/{TYPESCRIPT_LOCK} isn't an npm lockfile whose root package "
            "names its dependencies."
        )
    return {
        "name": root.get("name") or "invarith-typescript-runtime-dependencies",
        "private": True,
        "dependencies": dependencies,
    }


def install_java(release: Release, downloaded: Mapping[str, Path], home: Path) -> Path:
    """The Java tools, in a directory of their own, never on the project's build path:
    the jars, checked once downloaded, under the names the Java adapter takes them by,
    `runtime.jar` and `maven-extension.jar` (invarith's D86)."""
    tools = home / "java-tools"
    tools.mkdir(parents=True, exist_ok=True)
    for name in release.java or {}:
        prefix = next(p for p in JAVA_JARS if name.startswith(p))
        shutil.copyfile(downloaded[name], tools / JAVA_JARS[prefix])
    return tools


def java_classpath(
    cli: str,
    project: Path,
    home: Path,
    tools: Path,
    minutes: str,
    environment: Mapping[str, str],
    execute: Run,
    out: TextIO,
) -> Path | None:
    """The classpath the project's own build gives, where it is, once the workflow
    has built it: `invarith setup --in-place` records it, and this gives where, or
    None if the build couldn't give it (invarith's D86). The build runs the project's
    build scripts, so it runs on the job's PATH, without the job's means of asking for
    OIDC tokens. A build that fails doesn't stop the step: a project's build files
    needn't mean its claims are bound in Java, which only the run says, so the check
    goes on without the classpath, each claim bound in Java unknown, saying why, and
    a warning says the build failed. So does a build still running after `minutes`,
    the minutes input, which is stopped then, since the input bounds only the
    check."""
    into = home / "java-setup"
    command = [
        cli,
        "setup",
        "--language",
        "java",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(into),
        "--java-tools",
        str(tools),
    ]
    code = _set_up_in_place(
        command, _job_path(environment), minutes, environment, execute
    )
    if code == TIMED_OUT:
        print(
            "::warning title=invarith::The project's Java build didn't give its "
            f"classpath within {minutes} minutes, the minutes input, so it was "
            "stopped. invarith checks the project without it, so each claim bound in "
            "Java is unknown. Build the project before the invarith step, as its CI "
            "does, so the build is up to date.",
            file=out,
        )
        return None
    if code != 0:
        print(
            "::warning title=invarith::The project's Java build couldn't give its "
            "classpath; its message is above. invarith checks the project without it, "
            "so each claim bound in Java is unknown. Build the project before the "
            "invarith step, as its CI does.",
            file=out,
        )
        return None
    return into / "java" / "classpath.json"


def install_csharp(
    release: Release, downloaded: Mapping[str, Path], home: Path
) -> Path:
    """The C# tools, in a directory of their own, never in the project's build: their
    archive, checked once downloaded, unpacked as the directory the C# adapter is
    given, the runtime's assembly with Lib.Harmony's beside it, and the tools'
    program (invarith's D121)."""
    assert release.csharp is not None
    tools = home / "csharp-tools"
    unpack_tools(downloaded[release.csharp[0]], tools)
    return tools


def csharp_build(
    cli: str,
    project: Path,
    home: Path,
    dotnet: str,
    minutes: str,
    environment: Mapping[str, str],
    execute: Run,
    out: TextIO,
) -> Path | None:
    """What the project's own build builds, where it is, once the workflow has
    restored and built it: `invarith setup --language csharp --in-place` builds it
    again, without restoring, and records what it built, and this gives where, or
    None if the build failed (invarith's D122). The build runs the project's MSBuild
    files, so it runs as Java's does, on the job's PATH, with the project's `dotnet`'s
    directory first, and without the job's means of asking for OIDC tokens. A build
    that fails, or is still running after `minutes`, doesn't stop the step, since a
    project's files needn't mean its claims are bound in C#: the check goes on without
    it, each claim bound in C# unknown, and a warning says why."""
    into = home / "csharp-setup"
    command = [
        cli,
        "setup",
        "--language",
        "csharp",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(into),
    ]
    path = os.pathsep.join([os.path.dirname(dotnet), _job_path(environment)])
    code = _set_up_in_place(command, path, minutes, environment, execute)
    if code == TIMED_OUT:
        print(
            "::warning title=invarith::The project's C# build didn't finish within "
            f"{minutes} minutes, the minutes input, so it was stopped. invarith "
            "checks the project without it, so each claim bound in C# is unknown. "
            "Restore and build the project before the invarith step, as its CI does, "
            "so the build is up to date.",
            file=out,
        )
        return None
    if code != 0:
        print(
            "::warning title=invarith::The project's C# build failed; its message is "
            "above. invarith checks the project without it, so each claim bound in "
            "C# is unknown. Restore and build the project before the invarith step, "
            "as its CI does.",
            file=out,
        )
        return None
    return into / "csharp" / "build.json"


def install_go(release: Release, downloaded: Mapping[str, Path], home: Path) -> Path:
    """The Go tools, in a directory of their own, never in the project's module: their
    archive, checked once downloaded, unpacked as the directory the Go adapter is
    given, the Go runtime's source (invarith's D132)."""
    assert release.go is not None
    tools = home / "go-tools"
    unpack_tools(downloaded[release.go[0]], tools)
    return tools


def go_directory(home: Path, go: str) -> Path:
    """A directory holding only a link to the project's `go`, as `go`, which the Go
    setup's PATH, and the check's, start with. The `go`'s own directory might hold
    other tools, such as `/usr/bin` does, which would come first too. Go finds its
    GOROOT from where the link leads."""
    directory = home / "go-bin"
    directory.mkdir(parents=True, exist_ok=True)
    link = directory / "go"
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(go)
    return directory


def go_modules(
    cli: str,
    project: Path,
    home: Path,
    go_bin: Path,
    tools: Path,
    minutes: str,
    environment: Mapping[str, str],
    execute: Run,
    out: TextIO,
) -> Path | None:
    """The modules that hold the project, which `invarith setup --language go
    --in-place` downloads and builds where the project is, with the job's network,
    and records, and this gives where, or None if the build failed. The build
    compiles the project's packages, cgo's C code among them, so it runs as Java's
    and C#'s builds do, on the job's PATH, with the project's `go` first, through
    `go_bin`, a directory holding only a link to it, without the job's means of
    asking for OIDC tokens. A build that fails, or is
    still running after `minutes`, doesn't stop the step, since a project's `go.mod`
    needn't mean its claims are bound in Go: the check goes on without the record,
    each claim bound in Go unknown, and a warning says why."""
    into = home / "go-setup"
    command = [
        cli,
        "setup",
        "--language",
        "go",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(into),
        "--go-tools",
        str(tools),
    ]
    path = os.pathsep.join([str(go_bin), _job_path(environment)])
    code = _set_up_in_place(command, path, minutes, environment, execute)
    if code == TIMED_OUT:
        print(
            "::warning title=invarith::The project's Go build didn't finish within "
            f"{minutes} minutes, the minutes input, so it was stopped. invarith "
            "checks the project without it, so each claim bound in Go is unknown. "
            "Keep Go's module and build caches between runs, as actions/setup-go "
            "does, so the build is up to date.",
            file=out,
        )
        return None
    if code != 0:
        print(
            "::warning title=invarith::The project's Go build failed; its message is "
            "above. invarith checks the project without it, so each claim bound in "
            "Go is unknown.",
            file=out,
        )
        return None
    return into / "go" / "modules.json"


def _set_up_in_place(
    command: Sequence[str],
    path: str,
    minutes: str,
    environment: Mapping[str, str],
    execute: Run,
) -> int:
    """Run an in-place setup, which runs the project's build, on `path`, without the
    job's means of asking for OIDC tokens, for at most `minutes`, and give its exit
    code, or TIMED_OUT."""
    build = _without_tokens(environment)
    build["PATH"] = path
    return execute(command, build, timeout=float(minutes) * 60)


def unpack_tools(archive: Path, into: Path) -> None:
    """A tools' archive's files and directories, extracted into `into`, by their paths
    in it. Anything else in it, such as a link, or a path outside `into`, stops
    here. What an earlier run in the job left in `into` is removed first, so no file
    an earlier release's archive held, and this one doesn't, is left beside its
    files."""
    _remove(into)
    into.mkdir(parents=True)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                if not (member.isfile() or member.isdir()):
                    raise Stop(
                        f"{archive.name} holds {member.name}, which isn't a file or "
                        "a directory."
                    )
                parts = Path(member.name).parts
                if Path(member.name).is_absolute() or ".." in parts:
                    raise Stop(f"{archive.name} holds {member.name}, outside it.")
            tar.extractall(into, members=members, filter="data")
    except (tarfile.TarError, OSError, EOFError, zlib.error) as error:
        raise Stop(f"{archive.name} couldn't be unpacked: {error}") from None


def unpack(package: Path, into: Path) -> None:
    """The npm package's files and directories, which `npm pack` puts under
    `package/`, extracted into `into`, without that prefix. Anything else in it, such
    as a link, stops here."""
    into.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(package, "r:gz") as archive:
            members: list[tarfile.TarInfo] = []
            for member in archive.getmembers():
                name = member.name.removeprefix("./")
                if name in ("package", "package/") and member.isdir():
                    continue
                if not name.startswith("package/"):
                    raise Stop(f"{package.name} holds {member.name}, outside package/.")
                if not (member.isfile() or member.isdir()):
                    raise Stop(
                        f"{package.name} holds {member.name}, which isn't a file or "
                        "a directory."
                    )
                member.name = name.removeprefix("package/")
                if member.name:
                    members.append(member)
            archive.extractall(into, members=members, filter="data")
    except (tarfile.TarError, OSError, EOFError, zlib.error) as error:
        raise Stop(f"{package.name} couldn't be unpacked: {error}") from None


def _remove(directory: Path) -> None:
    """Removes a directory the step writes, and what an earlier run in the job left
    in it, if it's there."""
    try:
        shutil.rmtree(directory)
    except FileNotFoundError:
        pass
    except OSError as error:
        raise Stop(f"{directory} couldn't be removed: {error}") from None


def _without_tokens(environment: Mapping[str, str]) -> dict[str, str]:
    """The environment without the job's means of asking for OIDC tokens."""
    return {k: v for k, v in environment.items() if k not in TOKEN_VARIABLES}


def _for_uv(environment: Mapping[str, str]) -> dict[str, str]:
    """The environment the CLI's installs run uv with: without the job's means of
    asking for OIDC tokens, nor a UV_PYTHON_PREFERENCE, which uv refuses beside
    `--managed-python`."""
    found = _without_tokens(environment)
    found.pop("UV_PYTHON_PREFERENCE", None)
    return found


def _job_path(environment: Mapping[str, str]) -> str:
    """The job's own PATH, which bootstrap.sh hands on as INVARITH_JOB_PATH."""
    return environment.get("INVARITH_JOB_PATH") or environment.get("PATH", "")


def _executable(given: str, path: str) -> str | None:
    """An executable the job names: a name, found on `path`, or a path. Either is
    made absolute, since a name may be found in a relative directory of `path`,
    without following links, since a virtual environment's interpreter is one, or
    collapsing `..`, which after a link would name another file than the one
    checked."""
    found = given if os.sep in given else shutil.which(given, path=path)
    if found is None or not os.access(found, os.X_OK) or os.path.isdir(found):
        return None
    return os.path.join(os.getcwd(), found)


def _event(environment: Mapping[str, str]) -> dict[str, Any]:
    path = environment.get("GITHUB_EVENT_PATH", "")
    try:
        return _fields(json.loads(Path(path).read_text()))
    except OSError, ValueError, RecursionError:
        raise Stop("The workflow's event couldn't be read.") from None


def _required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name, "")
    if not value:
        _missing(name)
    return value


def _missing(name: str) -> NoReturn:
    raise Stop(f"{name} isn't set: invarith/action runs only in a GitHub Actions job.")


def _escaped(text: str) -> str:
    """Text for a workflow command, which GitHub reads to the end of the line."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _fields(value: object) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _host(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).hostname or "The server"
    except ValueError:
        return "The server"


def _reason(error: Exception) -> str:
    reason = getattr(error, "reason", None)
    return str(reason) if reason is not None else _name(error)


def _name(error: Exception) -> str:
    """The error's kind, without its message, which can quote what a server sent."""
    return type(error).__name__


if __name__ == "__main__":
    sys.exit(main())
