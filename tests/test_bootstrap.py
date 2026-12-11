"""bootstrap.py: which events it verifies, the release it names, the job's token, the
Run API's links, the downloads and their checks, the installs and `invarith check`,
for a Python project, a TypeScript one, a Java one, built with Gradle or Maven, a C#
one, with a project file or a solution, and a Go one, a module or a workspace.

Most tests stand in for the network and for the commands it runs. The last ones run
it for real, with uv, with npm for a TypeScript project, with the Java tools' jars
for a Java project, and with the C# and the Go tools' archives for a C# and a Go
project, against a
stand-in for the Run API on this machine that serves small wheels, npm packages,
jars and archives built here, so they need no package index. The CLI they install
stands in for invarith's, recording how its setup and its check were run, so no Java,
C# or Go project is built."""

import base64
import gc
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
import warnings
import zipfile
from collections.abc import Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NoReturn, cast

import pytest

import bootstrap
from bootstrap import AUDIENCE, Answer

VERSION = "0.6.0"
TOKEN_URL = "https://token.actions.example/token?run=1"
JOB_BEARER = "job-bearer"
OIDC = "oidc-token-value"
SERVER = "https://invarith.example"
BASE, FORK = 1296269, 5551212


# Packages


def wheel(
    directory: Path,
    name: str,
    files: Mapping[str, str],
    *,
    version: str = VERSION,
    scripts: Mapping[str, str] | None = None,
) -> Path:
    """A wheel, as an installer reads one: its files, its metadata and its RECORD."""
    info = f"{name}-{version}.dist-info"
    entries = dict(files)
    entries[f"{info}/METADATA"] = (
        f"Metadata-Version: 2.1\nName: {name.replace('_', '-')}\nVersion: {version}\n"
    )
    entries[f"{info}/WHEEL"] = (
        "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
        "Tag: py3-none-any\n"
    )
    if scripts:
        entries[f"{info}/entry_points.txt"] = "[console_scripts]\n" + "".join(
            f"{script} = {target}\n" for script, target in scripts.items()
        )
    record: list[str] = []
    for path, content in entries.items():
        data = content.encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest())
        record.append(f"{path},sha256={digest.rstrip(b'=').decode()},{len(data)}")
    record.append(f"{info}/RECORD,,")
    entries[f"{info}/RECORD"] = "\n".join(record) + "\n"
    path = directory / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for name_in, content in entries.items():
            archive.writestr(name_in, content)
    return path


# The CLI stands in for invarith's: it records how it was run, `invarith setup` beside
# the rest, and exits as asked, `invarith setup` with FAKE_SETUP_EXIT, or 0.
FAKE_CLI = """import json, os, sys

def main():
    record, exit = os.environ["FAKE_RECORD"], "FAKE_EXIT"
    if sys.argv[1:2] == ["setup"]:
        record, exit = record + ".setup", "FAKE_SETUP_EXIT"
    with open(record, "w") as out:
        json.dump(
            {
                "argv": sys.argv[1:],
                "path": os.environ["PATH"],
                "token": "ACTIONS_ID_TOKEN_REQUEST_URL" in os.environ,
            },
            out,
        )
    return int(os.environ.get(exit, "0"))
"""


def npm_package(path: Path, files: Mapping[str, str]) -> Path:
    """An npm package, as `npm pack` packs one: its files under `package/`."""
    with tarfile.open(path, "w:gz") as archive:
        for name, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(f"package/{name}")
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
    return path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def integrity(path: Path) -> str:
    """An npm lockfile's integrity for a package."""
    return (
        "sha512-"
        + base64.b64encode(hashlib.sha512(path.read_bytes()).digest()).decode()
    )


def pinned(wheel_path: Path) -> str:
    """A pinned requirement on a wheel on this machine, in requirements format."""
    name = wheel_path.name.split("-")[0].replace("_", "-")
    return (
        f"{name} @ {wheel_path.resolve().as_uri()} \\\n"
        f"    --hash=sha256:{sha256(wheel_path)}\n"
    )


@dataclass
class Release:
    """An action release, with the packages it names, built here: its wheels, the
    TypeScript runtime's npm package, if it holds one, the Java tools' jars, if it
    holds them, and the C# and the Go tools' archives, if it holds them."""

    action: Path
    packages: dict[str, Path]
    typescript: dict[str, Path] = field(default_factory=dict[str, Path])
    java: dict[str, Path] = field(default_factory=dict[str, Path])
    csharp: dict[str, Path] = field(default_factory=dict[str, Path])
    go: dict[str, Path] = field(default_factory=dict[str, Path])

    @property
    def offered(self) -> dict[str, Path]:
        """What the Run API offers of the release."""
        return self.packages | self.typescript | self.java | self.csharp | self.go


def release(tmp_path: Path) -> Release:
    """The action's directory, with `release/` naming a release of small wheels: the
    core, the CLI, the runtime, and one third-party package each list pins."""
    built = tmp_path / "built"
    built.mkdir()
    packages = {
        p.name: p
        for p in (
            wheel(built, "invarith_core", {"invarith_core/__init__.py": ""}),
            wheel(
                built,
                "invarith_cli",
                {"invarith_cli/__init__.py": "", "invarith_cli/main.py": FAKE_CLI},
                scripts={"invarith": "invarith_cli.main:main"},
            ),
            wheel(built, "invarith_runtime", {"invarith_runtime/__init__.py": ""}),
        )
    }
    dependency = wheel(
        built, "pinned_dep", {"pinned_dep/__init__.py": "VALUE = 1\n"}, version="1.0"
    )
    action = tmp_path / "action"
    directory = action / "release"
    directory.mkdir(parents=True)
    (directory / "invarith.json").write_text(
        json.dumps(
            {
                "version": VERSION,
                "packages": {n: sha256(p) for n, p in packages.items()},
            }
        )
    )
    (directory / "cli.txt").write_text(pinned(dependency))
    (directory / "runtime.txt").write_text(pinned(dependency))
    return Release(action, packages)


TYPESCRIPT_RUNTIME = f"invarith-typescript-runtime-{VERSION}.tgz"

# The pinned npm package's install script, which writes a file if it runs.
INSTALL_SCRIPT = "node -e \"require('fs').writeFileSync('install-script-ran', '')\""


def with_typescript(given: Release, tmp_path: Path) -> Release:
    """The release, holding the TypeScript runtime: its npm package, built here, under
    `typescript_runtime`, and `typescript-runtime-lock.json`, which pins one npm
    package, a tarball on this machine, with an install script."""
    built = tmp_path / "built"
    runtime = npm_package(
        built / TYPESCRIPT_RUNTIME,
        {
            "package.json": json.dumps(
                {
                    "name": "@invarith/runtime",
                    "version": VERSION,
                    "type": "module",
                    "exports": {".": "./dist/index.js"},
                    "dependencies": {"pinned-npm-dep": "1.0.0"},
                }
            ),
            "dist/index.js": f'export const VERSION = "{VERSION}";\n',
        },
    )
    dependency = npm_package(
        built / "pinned-npm-dep-1.0.0.tgz",
        {
            "package.json": json.dumps(
                {
                    "name": "pinned-npm-dep",
                    "version": "1.0.0",
                    "type": "module",
                    "main": "index.js",
                    "scripts": {"install": INSTALL_SCRIPT},
                }
            ),
            "index.js": "export const VALUE = 1;\n",
        },
    )
    directory = given.action / "release"
    named = json.loads((directory / "invarith.json").read_text())
    named["typescript_runtime"] = {TYPESCRIPT_RUNTIME: sha256(runtime)}
    (directory / "invarith.json").write_text(json.dumps(named))
    root = {"pinned-npm-dep": "1.0.0"}
    lock = {
        "name": "invarith-typescript-runtime-dependencies",
        "lockfileVersion": 3,
        "requires": True,
        "packages": {
            "": {
                "name": "invarith-typescript-runtime-dependencies",
                "dependencies": root,
            },
            "node_modules/pinned-npm-dep": {
                "version": "1.0.0",
                "resolved": f"file:{dependency.resolve()}",
                "integrity": integrity(dependency),
                "hasInstallScript": True,
            },
        },
    }
    (directory / "typescript-runtime-lock.json").write_text(json.dumps(lock, indent=2))
    return Release(
        given.action, given.packages, {TYPESCRIPT_RUNTIME: runtime}, given.java
    )


RUNTIME_JAR = f"invarith-runtime-{VERSION}.jar"
MAVEN_EXTENSION_JAR = f"invarith-maven-extension-{VERSION}.jar"
# Java's markers, as invarith's Java adapter names them: the Gradle and Maven build
# files.
JAVA_MARKERS = [
    "settings.gradle",
    "settings.gradle.kts",
    "build.gradle",
    "build.gradle.kts",
    "pom.xml",
]


def with_java(
    given: Release, tmp_path: Path, markers: Mapping[str, list[str]] | None = None
) -> Release:
    """The release, holding the Java tools: their jars, built here, under
    `java_runtime`, and each language's markers, under `markers`: by default, Java's,
    and TypeScript's if the release holds its runtime."""
    built = tmp_path / "built"
    jars: dict[str, Path] = {}
    for name in (RUNTIME_JAR, MAVEN_EXTENSION_JAR):
        (built / name).write_bytes(f"the {name} jar".encode())
        jars[name] = built / name
    directory = given.action / "release"
    named = json.loads((directory / "invarith.json").read_text())
    named["java_runtime"] = {name: sha256(path) for name, path in jars.items()}
    if markers is None:
        markers = {"java": JAVA_MARKERS}
        if given.typescript:
            markers = {**markers, "typescript": ["package.json"]}
    named["markers"] = dict(markers)
    (directory / "invarith.json").write_text(json.dumps(named))
    return Release(given.action, given.packages, given.typescript, jars)


def typescript_project(tmp_path: Path) -> Path:
    """A TypeScript project: one with a package.json."""
    project = tmp_path / "shop"
    project.mkdir()
    (project / "package.json").write_text('{"type": "module"}\n')
    return project


def java_project(tmp_path: Path, build: str) -> Path:
    """A small Java project, built with Gradle or Maven: its build files and a class."""
    project = tmp_path / "shop"
    (project / "src" / "main" / "java" / "shop").mkdir(parents=True)
    (project / "src" / "main" / "java" / "shop" / "Line.java").write_text(
        "package shop;\n\npublic record Line(long cents) {}\n"
    )
    if build == "gradle":
        (project / "settings.gradle.kts").write_text('rootProject.name = "shop"\n')
        (project / "build.gradle.kts").write_text("plugins { java }\n")
    else:
        (project / "pom.xml").write_text(
            "<project><modelVersion>4.0.0</modelVersion><groupId>shop</groupId>"
            "<artifactId>shop</artifactId><version>1</version></project>\n"
        )
    return project


# The Kotlin release a Kotlin project's build names, as invarith/backend's Kotlin
# fixture does. The tests never build one.
KOTLIN = "2.4.21"


def kotlin_project(tmp_path: Path, build: str) -> Path:
    """A small Kotlin project on the JVM, built with Gradle's Kotlin JVM plugin or
    Maven's kotlin-maven-plugin: its build files and a class. Its build files are
    Java's markers, as for any project built with Gradle or Maven, and invarith reads
    its Kotlin with the Java tools (invarith/backend's decision D106)."""
    project = tmp_path / "shop"
    (project / "src" / "main" / "kotlin" / "shop").mkdir(parents=True)
    (project / "src" / "main" / "kotlin" / "shop" / "Line.kt").write_text(
        "package shop\n\ndata class Line(val cents: Long)\n"
    )
    if build == "gradle":
        (project / "settings.gradle.kts").write_text('rootProject.name = "shop"\n')
        (project / "build.gradle.kts").write_text(
            f'plugins {{ kotlin("jvm") version "{KOTLIN}" }}\n'
        )
    else:
        (project / "pom.xml").write_text(
            "<project><modelVersion>4.0.0</modelVersion><groupId>shop</groupId>"
            "<artifactId>shop</artifactId><version>1</version><build>"
            "<sourceDirectory>src/main/kotlin</sourceDirectory><plugins><plugin>"
            "<groupId>org.jetbrains.kotlin</groupId>"
            "<artifactId>kotlin-maven-plugin</artifactId>"
            f"<version>{KOTLIN}</version></plugin></plugins></build></project>\n"
        )
    return project


def job_bin(tmp_path: Path, *names: str) -> Path:
    """A directory on the job's PATH, holding executables with these names."""
    directory = tmp_path / "job-bin"
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        executable = directory / name
        executable.write_text("#!/bin/sh\n")
        executable.chmod(0o755)
    return directory


# The network, stood in for


@dataclass
class Network:
    """GitHub's token service and invarith's server, as `send` reaches them."""

    release: Release
    calls: list[tuple[str, dict[str, str]]] = field(default_factory=list[Any])
    answers: dict[str, Answer] = field(default_factory=dict[str, Answer])

    def __call__(self, url: str, headers: Mapping[str, str]) -> Answer:
        self.calls.append((url, dict(headers)))
        if url in self.answers:
            return self.answers[url]
        if url.startswith(TOKEN_URL):
            assert url == f"{TOKEN_URL}&audience=https%3A%2F%2Finvarith.ai"
            assert headers["Authorization"] == f"Bearer {JOB_BEARER}"
            return Answer(200, json.dumps({"value": OIDC}).encode())
        if url == f"{SERVER}/v1/releases/{VERSION}":
            assert headers["Authorization"] == f"Bearer {OIDC}"
            files = [
                {
                    "name": name,
                    "sha256": sha256(path),
                    "size": path.stat().st_size,
                    "url": f"https://storage.example/{name}?signature=secret",
                }
                for name, path in self.release.offered.items()
            ]
            return Answer(
                200, json.dumps({"version": VERSION, "files": files}).encode()
            )
        prefix = "https://storage.example/"
        if url.startswith(prefix):
            name = url.removeprefix(prefix).split("?")[0]
            return Answer(200, self.release.offered[name].read_bytes())
        return Answer(404, b"{}")


@dataclass
class Commands:
    """The commands it runs, each answered with `exits`'s code, or 0, and the time
    limit each was given."""

    run: list[tuple[list[str], Mapping[str, str] | None]] = field(
        default_factory=list[Any]
    )
    exits: dict[str, int] = field(default_factory=dict[str, int])
    timeouts: list[float | None] = field(default_factory=list[float | None])

    def __call__(
        self,
        command: Sequence[str],
        environment: Mapping[str, str] | None,
        timeout: float | None = None,
    ) -> int:
        self.run.append((list(command), environment))
        self.timeouts.append(timeout)
        for mark, code in self.exits.items():
            if mark in command:
                return code
        return 0


def environment(tmp_path: Path, given: Release, **changes: str) -> dict[str, str]:
    """A push's job, with the action's inputs, as action.yml and bootstrap.sh give
    them."""
    event = tmp_path / "event.json"
    if not event.exists():
        event.write_text("{}")
    found: dict[str, str] = {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_ACTION_PATH": str(given.action),
        "RUNNER_TEMP": str(tmp_path / "runner"),
        "ACTIONS_ID_TOKEN_REQUEST_URL": TOKEN_URL,
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN": JOB_BEARER,
        "INVARITH_SERVER": SERVER,
        "INVARITH_MINUTES": "15",
        "INVARITH_PROJECT": str(tmp_path),
        "INVARITH_PYTHON": sys.executable,
        "INVARITH_JOB_PATH": "/job/bin:/usr/bin",
        "PATH": "/uv/python/bin:/job/bin:/usr/bin",
        "UV": "uv",
    }
    found.update(changes)
    return found


def pull_request(tmp_path: Path, head: int | None) -> str:
    """A pull request event's payload, from `head`'s repository, or from one GitHub
    no longer has."""
    event = tmp_path / "event.json"
    repository = None if head is None else {"id": head, "full_name": "mona/shop"}
    event.write_text(
        json.dumps(
            {
                "pull_request": {
                    "number": 7,
                    "head": {"sha": "b" * 40, "repo": repository},
                    "base": {"ref": "main", "repo": {"id": BASE}},
                }
            }
        )
    )
    return str(event)


def bootstrapped(
    variables: Mapping[str, str], network: Network, commands: Commands
) -> tuple[int, str]:
    out = io.StringIO()
    code = bootstrap.main(variables, send=network, execute=commands, out=out)
    return code, out.getvalue()


@pytest.fixture
def given(tmp_path: Path) -> Release:
    return release(tmp_path)


# Which events


@pytest.mark.parametrize("head", [FORK, None], ids=["a fork", "a deleted fork"])
def test_a_pull_request_from_a_fork_isn_t_verified(
    tmp_path: Path, given: Release, head: int | None
) -> None:
    """It exits before asking for a token, which GitHub wouldn't give, with a
    notice."""
    variables = environment(
        tmp_path,
        given,
        GITHUB_EVENT_NAME="pull_request",
        GITHUB_EVENT_PATH=pull_request(tmp_path, head),
    )
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0
    assert said.startswith(
        "::notice title=invarith::This pull request comes from a fork"
    )
    assert (network.calls, commands.run) == ([], [])


def test_a_pull_request_from_the_repository_itself(
    tmp_path: Path, given: Release
) -> None:
    variables = environment(
        tmp_path,
        given,
        GITHUB_EVENT_NAME="pull_request",
        GITHUB_EVENT_PATH=pull_request(tmp_path, BASE),
    )
    commands = Commands()
    code, _ = bootstrapped(variables, Network(given), commands)
    assert code == 0
    assert "check" in commands.run[-1][0]


def test_pull_request_target_is_refused(tmp_path: Path, given: Release) -> None:
    variables = environment(tmp_path, given, GITHUB_EVENT_NAME="pull_request_target")
    network = Network(given)
    code, said = bootstrapped(variables, network, Commands())
    assert code == 2
    assert "must never run under pull_request_target" in said
    assert network.calls == []


def test_an_event_without_its_base_repository(tmp_path: Path, given: Release) -> None:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"head": {"repo": {"id": FORK}}}}))
    variables = environment(
        tmp_path, given, GITHUB_EVENT_NAME="pull_request", GITHUB_EVENT_PATH=str(event)
    )
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert "names no base repository" in said


# The release


def test_a_commit_that_names_no_release(tmp_path: Path, given: Release) -> None:
    shutil.rmtree(given.action / "release")
    code, said = bootstrapped(environment(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert "names no invarith release" in said
    assert "invarith/action@vX.Y.Z" in said
    assert "invarith/action@v" in said


@pytest.mark.parametrize(
    "broken",
    ["not json", "no runtime", "a short checksum", "no cli.txt"],
)
def test_a_release_that_isn_t_whole(
    tmp_path: Path, given: Release, broken: str
) -> None:
    directory = given.action / "release"
    named = json.loads((directory / "invarith.json").read_text())
    if broken == "not json":
        (directory / "invarith.json").write_text("{")
    elif broken == "no runtime":
        named["packages"] = {
            n: s for n, s in named["packages"].items() if "runtime" not in n
        }
        (directory / "invarith.json").write_text(json.dumps(named))
    elif broken == "a short checksum":
        name = next(iter(named["packages"]))
        named["packages"][name] = "abc"
        (directory / "invarith.json").write_text(json.dumps(named))
    else:
        (directory / "cli.txt").unlink()
    code, said = bootstrapped(environment(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert "::error title=invarith::release/" in said


# The inputs


@pytest.mark.parametrize(
    ("server", "allowed"),
    [
        ("https://invarith.example", True),
        ("http://localhost:8000", True),
        ("http://127.0.0.1:8000", True),
        ("http://invarith.example", False),
        ("invarith.example", False),
        ("", False),
        ("https://[::1", False),
        ("https://[invarith]/", False),
    ],
)
def test_the_server_is_https_or_this_machine(
    tmp_path: Path, given: Release, server: str, allowed: bool
) -> None:
    variables = environment(tmp_path, given, INVARITH_SERVER=server)
    if allowed:
        assert bootstrap.read_inputs(variables).server == server
    else:
        with pytest.raises(bootstrap.Stop, match="https address"):
            bootstrap.read_inputs(variables)


@pytest.mark.parametrize("minutes", ["0", "-3", "soon", "nan", "inf", "1e999"])
def test_minutes_above_0(tmp_path: Path, given: Release, minutes: str) -> None:
    variables = environment(tmp_path, given, INVARITH_MINUTES=minutes)
    with pytest.raises(bootstrap.Stop, match="minutes"):
        bootstrap.read_inputs(variables)


def test_an_interpreter_that_isn_t_there(tmp_path: Path, given: Release) -> None:
    variables = environment(
        tmp_path, given, INVARITH_PYTHON=str(tmp_path / "no-python")
    )
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert "wasn't found" in said


def test_an_interpreter_by_name_is_found_on_the_job_s_path(
    tmp_path: Path, given: Release
) -> None:
    """Not on the PATH uv gives what it runs, which has uv's own Python first."""
    job = tmp_path / "job-bin"
    job.mkdir()
    interpreter = job / "python-project"
    interpreter.write_text("#!/bin/sh\n")
    interpreter.chmod(0o755)
    variables = environment(
        tmp_path,
        given,
        INVARITH_PYTHON="python-project",
        INVARITH_JOB_PATH=str(job),
    )
    assert bootstrap.read_inputs(variables).python == str(interpreter)


def test_an_interpreter_in_a_relative_directory_of_the_job_s_path(
    tmp_path: Path, given: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It's made absolute, as a path the input gives is, so it names the same file
    wherever the check runs it."""
    monkeypatch.chdir(tmp_path)
    interpreter = job_bin(tmp_path, "python-project") / "python-project"
    variables = environment(
        tmp_path, given, INVARITH_PYTHON="python-project", INVARITH_JOB_PATH="job-bin"
    )
    assert bootstrap.read_inputs(variables).python == str(interpreter)


def test_an_interpreter_s_path_through_a_link_names_the_file_checked(
    tmp_path: Path, given: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`..` after a link to a directory goes up from where the link points, so the
    path is kept as given, not collapsed to name another file, or none."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "shop" / "app").mkdir(parents=True)
    (tmp_path / "app").symlink_to(tmp_path / "shop" / "app")
    interpreter = job_bin(tmp_path / "shop", "python") / "python"
    variables = environment(tmp_path, given, INVARITH_PYTHON="app/../job-bin/python")
    found = bootstrap.read_inputs(variables).python
    assert found is not None
    assert os.path.isabs(found)
    assert os.path.samefile(found, interpreter)


# bootstrap.sh's tools, stood in for: curl and sha256sum, which fetch uv and check it;
# tar, which unpacks it, copying the directory UNPACKED names; and uname, which names
# the runner.
SHELL_TOOLS = {
    "curl": 'while [ $# -gt 0 ]; do [ "$1" = --output ] && : > "$2"; shift; done',
    "sha256sum": "cat > /dev/null",
    "tar": (
        'while [ $# -gt 0 ]; do [ "$1" = --directory ] && into="$2"; shift; done\n'
        'cp -R "$UNPACKED" "$into/"'
    ),
    "uname": '[ "$1" = -s ] && echo Linux || echo x86_64',
}


# A stand-in for the uv bootstrap.sh unpacks: it records each command it's given, with
# the job's bearer for OIDC tokens and the uv settings bootstrap.sh keeps from it, as
# far as it has them, and finds its own Python, STAND_IN_PYTHON, where it's asked to.
STAND_IN_UV = """#!/bin/sh
printf '%s|%s|%s|%s|%s\\n' "${ACTIONS_ID_TOKEN_REQUEST_TOKEN-unset}" \\
  "${UV_PYTHON_PREFERENCE-unset}" "${UV_PYTHON_DOWNLOADS-unset}" \\
  "${UV_PYTHON_CACHE_DIR-unset}" "$*" >> "$RUNNER_TEMP/uv"
[ "$1 $2" = "python find" ] && echo "$RUNNER_TEMP/python3.15"
exit 0
"""
# A stand-in for the Python it finds, which records what it runs, with the bearer and
# the uv it's given, and writes the python input it's given.
STAND_IN_PYTHON = """#!/bin/sh
printf '%s|%s|%s\\n' "${ACTIONS_ID_TOKEN_REQUEST_TOKEN-unset}" "${UV-unset}" "$*" \\
  >> "$RUNNER_TEMP/ran"
printf %s "${INVARITH_PYTHON-unset}" > "$RUNNER_TEMP/python"
"""


def stand_in_python(tmp_path: Path) -> None:
    """STAND_IN_PYTHON, where STAND_IN_UV finds it."""
    runner = tmp_path / "runner"
    runner.mkdir(exist_ok=True)
    (runner / "python3.15").write_text(STAND_IN_PYTHON)
    (runner / "python3.15").chmod(0o755)


def bootstrap_sh(
    tmp_path: Path,
    uv: str,
    action: Path,
    environment: Mapping[str, str],
    cwd: Path | None = None,
) -> Path:
    """Run bootstrap.sh from `action`, with `environment` and its tools stood in for,
    unpacking `uv`, a script or a copy of a real uv, and give the runner's temporary
    directory."""
    tools = tmp_path / "shell-tools"
    tools.mkdir()
    for name, script in SHELL_TOOLS.items():
        (tools / name).write_text(f"#!/bin/sh\n{script}\n")
        (tools / name).chmod(0o755)
    unpacked = tmp_path / "archive" / "uv-x86_64-unknown-linux-gnu"
    unpacked.mkdir(parents=True)
    if Path(uv).is_file():
        shutil.copy2(uv, unpacked / "uv")
    else:
        (unpacked / "uv").write_text(uv)
        (unpacked / "uv").chmod(0o755)
    runner = tmp_path / "runner"
    runner.mkdir(exist_ok=True)
    subprocess.run(
        [cast(str, shutil.which("bash")), str(action / "bootstrap.sh")],
        cwd=cwd or tmp_path,
        env={
            **environment,
            "PATH": f"{tools}:{environment.get('PATH', '/usr/bin:/bin')}",
            "RUNNER_TEMP": str(runner),
            "GITHUB_ACTION_PATH": str(action),
            "UNPACKED": str(unpacked),
        },
        check=True,
    )
    return runner


@pytest.mark.parametrize(
    "python", ["python", ".venv/bin/python"], ids=["a name", "a path"]
)
def test_bootstrap_sh_gives_the_python_input_as_the_workflow_gave_it(
    tmp_path: Path, python: str
) -> None:
    """Even where the job's PATH has it, so that bootstrap.py, which finds it on the
    job's PATH itself, can tell the input left at its default from one the workflow
    set, as a project that needs another language's runtime needs no Python
    (invarith's D86)."""
    job = job_bin(tmp_path, "python")
    job_bin(tmp_path / ".venv", "python").rename(tmp_path / ".venv" / "bin")
    action = Path(bootstrap.__file__).parent
    stand_in_python(tmp_path)
    runner = bootstrap_sh(
        tmp_path,
        STAND_IN_UV,
        action,
        {"PATH": f"{job}:/usr/bin:/bin", "INVARITH_PYTHON": python},
    )
    assert (runner / "python").read_text() == python


@pytest.mark.parametrize(
    ("fails", "said"),
    [
        ("mkdir", "The step's directory under RUNNER_TEMP couldn't be made"),
        ("tar", "couldn't be unpacked under RUNNER_TEMP"),
    ],
)
def test_bootstrap_sh_stops_with_2_where_it_can_t_write(
    tmp_path: Path, fails: str, said: str
) -> None:
    """A RUNNER_TEMP that can't hold the step's directory, or uv's archive that can't
    be unpacked in it, as on a full disk: with 2 and why, not with 1, or tar's own
    exit code, and nothing said."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, script in {**SHELL_TOOLS, "tar": "exit 2"}.items():
        (tools / name).write_text(f"#!/bin/sh\n{script}\n")
        (tools / name).chmod(0o755)
    runner = tmp_path / "runner"
    if fails == "mkdir":
        runner.write_text("")
    else:
        runner.mkdir()
    action = Path(bootstrap.__file__).parent
    done = subprocess.run(
        [cast(str, shutil.which("bash")), str(action / "bootstrap.sh")],
        cwd=tmp_path,
        env={
            "PATH": f"{tools}:/usr/bin:/bin",
            "RUNNER_TEMP": str(runner),
            "GITHUB_ACTION_PATH": str(action),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 2
    assert "::error title=invarith::" in done.stdout
    assert said in done.stdout


def test_bootstrap_sh_runs_bootstrap_py_on_the_python_uv_installs(
    tmp_path: Path,
) -> None:
    """uv installs a Python 3.15 of its own, without writing it outside the step's
    directory, finds it, skipping any virtual environment and any Python it didn't
    install, and bootstrap.py runs on it, by its path, with `-I`. The install and the
    find aren't given the job's means of asking for OIDC tokens, nor the job's uv
    settings that would refuse `--managed-python`, stop the download or put it
    elsewhere. Only bootstrap.py, which asks for the job's token, is given the
    bearer, with the uv to install with."""
    action = Path(bootstrap.__file__).parent
    stand_in_python(tmp_path)
    runner = bootstrap_sh(
        tmp_path,
        STAND_IN_UV,
        action,
        {
            "ACTIONS_ID_TOKEN_REQUEST_URL": TOKEN_URL,
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": JOB_BEARER,
            "UV_PYTHON_PREFERENCE": "only-system",
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_PYTHON_CACHE_DIR": "/elsewhere",
        },
    )
    assert (runner / "uv").read_text().splitlines() == [
        "unset|unset|unset|unset|"
        "python install --no-config --no-bin --no-progress 3.15",
        "unset|unset|never|/elsewhere|"
        "python find --no-config --no-project --system --managed-python 3.15",
    ]
    uv = runner / "invarith" / "uv-x86_64-unknown-linux-gnu" / "uv"
    assert (runner / "ran").read_text().splitlines() == [
        f"{JOB_BEARER}|{uv}|-I {action}/bootstrap.py"
    ]


# The token and the links


def test_no_oidc_token(tmp_path: Path, given: Release) -> None:
    variables = environment(tmp_path, given)
    del variables["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert "id-token: write" in said


def test_the_token_service_gives_none(tmp_path: Path, given: Release) -> None:
    network = Network(given)
    network.answers[f"{TOKEN_URL}&audience=https%3A%2F%2Finvarith.ai"] = Answer(
        500, b""
    )
    code, said = bootstrapped(environment(tmp_path, given), network, Commands())
    assert code == 2
    assert "token service answered 500" in said


def test_the_server_refuses(tmp_path: Path, given: Release) -> None:
    """Its message is passed on, escaped for the workflow command it's in."""
    network = Network(given)
    network.answers[f"{SERVER}/v1/releases/{VERSION}"] = Answer(
        403,
        json.dumps(
            {"error": "forbidden", "message": "No App installation.\n100% sure."}
        ).encode(),
    )
    code, said = bootstrapped(environment(tmp_path, given), network, Commands())
    assert code == 2
    assert said == (
        "::error title=invarith::invarith's server answered 403 for release 0.6.0: "
        "No App installation.%0A100%25 sure.\n"
    )


REQUEST = "a" * 32


@pytest.mark.parametrize(
    ("body", "headers", "shown"),
    [
        (
            {"message": "Something broke.", "request_id": REQUEST},
            {},
            f": Something broke. (request ID {REQUEST})",
        ),
        (
            {"message": "Something broke."},
            {"x-request-id": REQUEST},
            f": Something broke. (request ID {REQUEST})",
        ),
        ({"request_id": REQUEST}, {}, f" (request ID {REQUEST})"),
        (
            {"message": "Something broke.", "request_id": "proxy-123"},
            {},
            ": Something broke.",
        ),
        (
            {"message": "Something broke.", "request_id": "a" * 33},
            {},
            ": Something broke.",
        ),
        (
            {"message": "Something broke.", "request_id": REQUEST + "\n"},
            {},
            ": Something broke.",
        ),
        (
            {"message": "Something broke.", "request_id": "A" * 32},
            {},
            ": Something broke.",
        ),
        (
            {"message": "Something broke.", "request_id": "g" * 32},
            {},
            ": Something broke.",
        ),
    ],
    ids=[
        "the body's",
        "the header's",
        "with no message",
        "not the server's",
        "too long",
        "with a line break",
        "uppercase",
        "not hexadecimal",
    ],
)
def test_the_server_s_refusal_names_its_request(
    tmp_path: Path,
    given: Release,
    body: dict[str, object],
    headers: dict[str, str],
    shown: str,
) -> None:
    """The request's ID, which matches its entries in the server's logs, follows the
    message, from the answer's header or else its body, where it's in the server's
    form, so the person can quote it."""
    network = Network(given)
    network.answers[f"{SERVER}/v1/releases/{VERSION}"] = Answer(
        500, json.dumps({"error": "internal", **body}).encode(), headers
    )
    code, said = bootstrapped(environment(tmp_path, given), network, Commands())
    assert code == 2
    assert said == (
        f"::error title=invarith::invarith's server answered 500 for release 0.6.0"
        f"{shown}\n"
    )


@pytest.mark.parametrize("files", [None, 5, "x"])
def test_an_answer_that_lists_no_files(
    tmp_path: Path, given: Release, files: object
) -> None:
    """A release's answer whose files aren't a list stops the step, saying so, with
    the request's ID, rather than end it in a traceback."""
    network = Network(given)
    network.answers[f"{SERVER}/v1/releases/{VERSION}"] = Answer(
        200, json.dumps({"files": files}).encode(), {"x-request-id": REQUEST}
    )
    code, said = bootstrapped(environment(tmp_path, given), network, Commands())
    assert code == 2
    assert said == (
        "::error title=invarith::invarith's server listed no files for release "
        f"0.6.0. (request ID {REQUEST})\n"
    )


def test_a_package_not_offered_names_the_request(
    tmp_path: Path, given: Release
) -> None:
    """After a 200, whose body has no request ID, the header's names the request."""
    network = Network(given)
    network.answers[f"{SERVER}/v1/releases/{VERSION}"] = Answer(
        200, json.dumps({"files": []}).encode(), {"x-request-id": REQUEST}
    )
    code, said = bootstrapped(environment(tmp_path, given), network, Commands())
    assert code == 2
    assert re.search(rf"doesn't offer \S+\. \(request ID {REQUEST}\)\n\Z", said)


def test_a_package_the_server_doesn_t_offer(tmp_path: Path, given: Release) -> None:
    named = given.action / "release" / "invarith.json"
    found = json.loads(named.read_text())
    found["packages"]["invarith_verifier-0.6.0-py3-none-any.whl"] = "a" * 64
    named.write_text(json.dumps(found))
    code, said = bootstrapped(environment(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert "doesn't offer invarith_verifier-0.6.0-py3-none-any.whl" in said


def test_the_server_lists_another_checksum(tmp_path: Path, given: Release) -> None:
    named = given.action / "release" / "invarith.json"
    found = json.loads(named.read_text())
    name = next(n for n in found["packages"] if n.startswith("invarith_core"))
    found["packages"][name] = "f" * 64
    named.write_text(json.dumps(found))
    code, said = bootstrapped(environment(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert f"another SHA-256 for {name}" in said


def test_a_file_the_step_can_t_write_stops_it(tmp_path: Path, given: Release) -> None:
    """As a full disk would: with 2, and what failed, escaped for the workflow command
    it's in, not a traceback and 1, which is the exit code of a run that failed."""
    runner = tmp_path / "run%ner"
    (runner / "invarith" / "packages" / sorted(given.packages)[0]).mkdir(parents=True)
    variables = environment(tmp_path, given, RUNNER_TEMP=str(runner))
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert said.startswith("::error title=invarith::The step couldn't go on: ")
    assert "run%25ner" in said
    assert "run%ner" not in said


def test_a_command_the_step_can_t_start_stops_it(
    tmp_path: Path, given: Release
) -> None:
    variables = environment(tmp_path, given, UV=str(tmp_path / "no-uv"))
    out = io.StringIO()
    code = bootstrap.main(
        variables, send=Network(given), execute=bootstrap.run, out=out
    )
    assert code == 2
    assert out.getvalue().startswith(
        "::error title=invarith::The step couldn't go on: "
    )
    assert str(tmp_path / "no-uv") in out.getvalue()


def test_an_answer_nested_too_deeply(tmp_path: Path, given: Release) -> None:
    """Python's JSON decoder gives up on it with a RecursionError, which the step
    reads as an answer with nothing in it."""
    network = Network(given)
    network.answers[f"{TOKEN_URL}&audience=https%3A%2F%2Finvarith.ai"] = Answer(
        200, b"[" * 100_000
    )
    code, said = bootstrapped(environment(tmp_path, given), network, Commands())
    assert code == 2
    assert "token service answered 200 with no token" in said


@pytest.mark.parametrize("unpacker", ["unpack", "unpack_tools"])
def test_an_archive_cut_short_can_t_be_unpacked(tmp_path: Path, unpacker: str) -> None:
    """Its gzip stream ends early, which Python reports as an EOFError, not a
    tarfile error."""
    archive = tools_archive(
        tmp_path / "cut.tar.gz", {"package/random.txt": secrets.token_hex(100_000)}
    )
    archive.write_bytes(archive.read_bytes()[: archive.stat().st_size // 2])
    with pytest.raises(bootstrap.Stop, match="couldn't be unpacked"):
        getattr(bootstrap, unpacker)(archive, tmp_path / "into")


def test_a_download_that_doesn_t_match(tmp_path: Path, given: Release) -> None:
    """The server's list matches the release, but the file downloaded doesn't."""
    network = Network(given)
    name = next(n for n in given.packages if n.startswith("invarith_cli"))
    network.answers[f"https://storage.example/{name}?signature=secret"] = Answer(
        200, b"something else"
    )
    commands = Commands()
    code, said = bootstrapped(environment(tmp_path, given), network, commands)
    assert code == 2
    assert f"{name} doesn't match its SHA-256" in said
    assert commands.run == []


def test_a_download_that_fails(tmp_path: Path, given: Release) -> None:
    network = Network(given)
    name = next(n for n in given.packages if n.startswith("invarith_core"))
    network.answers[f"https://storage.example/{name}?signature=secret"] = Answer(
        403, b""
    )
    code, said = bootstrapped(environment(tmp_path, given), network, Commands())
    assert code == 2
    assert f"{name}'s download answered 403" in said


def test_no_token_or_link_is_printed(tmp_path: Path, given: Release) -> None:
    network = Network(given)
    name = next(n for n in given.packages if n.startswith("invarith_core"))
    network.answers[f"https://storage.example/{name}?signature=secret"] = Answer(
        500, b""
    )
    _, said = bootstrapped(environment(tmp_path, given), network, Commands())
    for secret in (OIDC, JOB_BEARER, "signature=secret", "storage.example"):
        assert secret not in said


# The installs and the check


def test_what_it_installs_and_runs(tmp_path: Path, given: Release) -> None:
    """The CLI's environment on the CLI's Python, which uv installs, its pinned
    packages with hashes, invarith's wheels without dependencies; the runtime and its
    pinned packages for the project's interpreter, in a directory of their own; then
    the check, on the job's PATH. Only the check, which signs in with them, is given
    the job's means of asking for OIDC tokens: uv runs the project's interpreter to
    install the runtime for it, and with it whatever its site-packages run at
    startup."""
    commands = Commands()
    variables = environment(tmp_path, given, UV_PYTHON_PREFERENCE="only-system")
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0
    assert said == "invarith 0.6.0 is installed; checking.\n"
    home = tmp_path / "runner" / "invarith"
    cli_python = str(home / "cli" / "bin" / "python")
    release_dir = given.action / "release"
    packages = home / "packages"
    others = sorted(str(packages / n) for n in given.packages if "runtime" not in n)
    runtime = next(str(packages / n) for n in given.packages if "runtime" in n)
    tools = str(home / "tools")
    assert [command for command, _ in commands.run] == [
        [
            "uv",
            "venv",
            "--no-config",
            "--clear",
            "--managed-python",
            "--python",
            "3.15",
            str(home / "cli"),
        ],
        [
            "uv",
            "pip",
            "install",
            "--no-config",
            "--python",
            cli_python,
            "--require-hashes",
            "-r",
            str(release_dir / "cli.txt"),
        ],
        [
            "uv",
            "pip",
            "install",
            "--no-config",
            "--python",
            cli_python,
            "--no-deps",
            *others,
        ],
        [
            "uv",
            "pip",
            "install",
            "--no-config",
            "--python",
            sys.executable,
            "--target",
            tools,
            "--require-hashes",
            "-r",
            str(release_dir / "runtime.txt"),
        ],
        [
            "uv",
            "pip",
            "install",
            "--no-config",
            "--python",
            sys.executable,
            "--target",
            tools,
            "--no-deps",
            runtime,
        ],
        [
            str(home / "cli" / "bin" / "invarith"),
            "--server",
            SERVER,
            "check",
            "--project",
            str(tmp_path),
            "--python",
            sys.executable,
            "--tools",
            tools,
            "--minutes",
            "15",
        ],
    ]
    check_environment = commands.run[-1][1]
    assert check_environment is not None
    assert check_environment["PATH"] == "/job/bin:/usr/bin"
    assert check_environment["ACTIONS_ID_TOKEN_REQUEST_TOKEN"] == JOB_BEARER
    for command, install_environment in commands.run[:-1]:
        assert install_environment is not None, command
        assert not set(bootstrap.TOKEN_VARIABLES) & set(install_environment), command
    # uv refuses it beside the CLI's environment's `--managed-python`.
    for command, cli_environment in commands.run[:3]:
        assert cli_environment is not None, command
        assert "UV_PYTHON_PREFERENCE" not in cli_environment, command


def test_an_install_that_fails(tmp_path: Path, given: Release) -> None:
    commands = Commands(exits={"--require-hashes": 1})
    code, said = bootstrapped(environment(tmp_path, given), Network(given), commands)
    assert code == 2
    assert "uv couldn't install the CLI's pinned packages" in said
    assert not any("check" in command for command, _ in commands.run)


def test_the_check_s_exit_code_is_the_step_s(tmp_path: Path, given: Release) -> None:
    commands = Commands(exits={"check": 1})
    code, _ = bootstrapped(environment(tmp_path, given), Network(given), commands)
    assert code == 1


# A TypeScript project


def typescript_job(tmp_path: Path, given: Release, **changes: str) -> dict[str, str]:
    """A push's job for a TypeScript project, with Node.js and npm on its PATH."""
    found = environment(
        tmp_path,
        given,
        INVARITH_PROJECT=str(typescript_project(tmp_path)),
        INVARITH_JOB_PATH=str(job_bin(tmp_path, "node", "npm")),
    )
    found.update(changes)
    return found


def test_a_typescript_project(tmp_path: Path, given: Release) -> None:
    """For a project with a package.json, the TypeScript runtime's npm package is
    downloaded and checked with the wheels; its pinned packages are installed by the
    npm beside the project's Node.js, from the release's lockfile, from the npm
    registry, with install scripts off, npm's cache beside them, and without the
    job's means of asking for OIDC tokens or its npm configuration; the runtime is
    unpacked beside them; and the check is given the Node.js and the runtime's
    directory."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(
        tmp_path,
        given,
        npm_config_registry="https://npm.example/",
        NPM_CONFIG_USERCONFIG=str(tmp_path / "setup-node.npmrc"),
    )
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    home = tmp_path / "runner" / "invarith"
    tools = home / "typescript"
    job = tmp_path / "job-bin"
    assert f"https://storage.example/{TYPESCRIPT_RUNTIME}?signature=secret" in [
        url for url, _ in network.calls
    ]
    [(npm, npm_environment)] = [
        (command, env) for command, env in commands.run if "ci" in command
    ]
    assert npm == [
        str(job / "npm"),
        "ci",
        "--prefix",
        str(tools),
        "--registry",
        "https://registry.npmjs.org/",
        "--replace-registry-host",
        "never",
        "--ignore-scripts",
        "--no-audit",
        "--no-fund",
    ]
    assert npm_environment is not None
    assert npm_environment["PATH"] == f"{job}:{job}"
    assert {
        name: value
        for name, value in npm_environment.items()
        if name.lower().startswith("npm_config_")
    } == {
        "npm_config_userconfig": str(home / "npm-config" / "user"),
        "npm_config_globalconfig": str(home / "npm-config" / "global"),
        "npm_config_cache": str(home / "npm"),
        "npm_config_update_notifier": "false",
    }
    assert (home / "npm-config" / "user").read_text() == ""
    assert (home / "npm-config" / "global").read_text() == ""
    assert "ACTIONS_ID_TOKEN_REQUEST_URL" not in npm_environment
    assert "ACTIONS_ID_TOKEN_REQUEST_TOKEN" not in npm_environment
    locked = (given.action / "release" / "typescript-runtime-lock.json").read_text()
    assert (tools / "package-lock.json").read_text() == locked
    assert json.loads((tools / "package.json").read_text()) == {
        "name": "invarith-typescript-runtime-dependencies",
        "private": True,
        "dependencies": {"pinned-npm-dep": "1.0.0"},
    }
    runtime = tools / "node_modules" / "@invarith" / "runtime"
    assert sorted(p.relative_to(runtime).as_posix() for p in runtime.rglob("*")) == [
        "dist",
        "dist/index.js",
        "package.json",
    ]
    check, _ = commands.run[-1]
    assert check[check.index("--python") : check.index("--minutes")] == [
        "--python",
        sys.executable,
        "--tools",
        str(home / "tools"),
        "--node",
        str(job / "node"),
        "--typescript-tools",
        str(tools),
    ]


def test_a_project_without_a_package_json(tmp_path: Path, given: Release) -> None:
    """It isn't a TypeScript project: the release's TypeScript runtime isn't
    downloaded or installed, and it needs no Node.js."""
    given = with_typescript(given, tmp_path)
    network, commands = Network(given), Commands()
    code, said = bootstrapped(environment(tmp_path, given), network, commands)
    assert code == 0, said
    assert not any(TYPESCRIPT_RUNTIME in url for url, _ in network.calls)
    assert not any("ci" in command for command, _ in commands.run)
    assert "--node" not in commands.run[-1][0]


def test_a_release_without_the_typescript_runtime(
    tmp_path: Path, given: Release
) -> None:
    """A release made before TypeScript support, such as 0.7.0, installs nothing for
    TypeScript, even for a project with a package.json, and needs no Node.js."""
    variables = environment(
        tmp_path, given, INVARITH_PROJECT=str(typescript_project(tmp_path))
    )
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert "--node" not in commands.run[-1][0]


def test_a_typescript_project_s_node_input(tmp_path: Path, given: Release) -> None:
    """A path, made absolute, without following links: a link to Node.js stays the
    link. npm is looked for beside the path given, then on the job's PATH."""
    given = with_typescript(given, tmp_path)
    elsewhere = tmp_path / "node-26" / "bin"
    elsewhere.mkdir(parents=True)
    for name in ("node", "npm"):
        (elsewhere / name).write_text("#!/bin/sh\n")
        (elsewhere / name).chmod(0o755)
    linked = tmp_path / "node-link"
    linked.symlink_to(elsewhere / "node")
    variables = typescript_job(tmp_path, given, INVARITH_NODE=str(linked))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    check = commands.run[-1][0]
    assert check[check.index("--node") + 1] == str(linked)
    [npm] = [command for command, _ in commands.run if "ci" in command]
    assert npm[0] == str(tmp_path / "job-bin" / "npm")
    assert npm[0] != str(elsewhere / "npm")


def test_npm_beside_the_project_s_node(tmp_path: Path, given: Release) -> None:
    given = with_typescript(given, tmp_path)
    elsewhere = tmp_path / "node-26" / "bin"
    elsewhere.mkdir(parents=True)
    for name in ("node", "npm"):
        (elsewhere / name).write_text("#!/bin/sh\n")
        (elsewhere / name).chmod(0o755)
    variables = typescript_job(tmp_path, given, INVARITH_NODE=str(elsewhere / "node"))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    [(npm, npm_environment)] = [
        (command, env) for command, env in commands.run if "ci" in command
    ]
    assert npm[0] == str(elsewhere / "npm")
    assert npm_environment is not None
    assert npm_environment["PATH"].startswith(f"{elsewhere}:")


def test_a_typescript_project_without_node(tmp_path: Path, given: Release) -> None:
    """It stops before asking for a token, saying how to set up Node.js."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(tmp_path, given, INVARITH_NODE="node-99")
    network = Network(given)
    code, said = bootstrapped(variables, network, Commands())
    assert code == 2
    assert "node-99 wasn't found" in said
    assert "actions/setup-node" in said
    assert network.calls == []


def test_a_typescript_project_without_npm(tmp_path: Path, given: Release) -> None:
    """It stops before asking for a token, as without Node.js."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(
        tmp_path, given, INVARITH_JOB_PATH=str(job_bin(tmp_path / "x", "node"))
    )
    network = Network(given)
    code, said = bootstrapped(variables, network, Commands())
    assert code == 2
    assert "npm wasn't found beside the project's Node.js" in said
    assert network.calls == []


def test_a_typescript_project_with_neither_node_nor_python(
    tmp_path: Path, given: Release
) -> None:
    """It says only that Node.js wasn't found, not that it would check the project
    without Python."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(
        tmp_path,
        given,
        INVARITH_PYTHON="python",
        INVARITH_JOB_PATH=str(job_bin(tmp_path / "x")),
    )
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert said.startswith(
        "::error title=invarith::The project is a TypeScript project"
    )
    assert "::notice" not in said


def test_a_typescript_project_needs_no_python(tmp_path: Path, given: Release) -> None:
    """With the python input at its default, and no python found, Python's runtime
    isn't installed, a notice says so, and the check isn't given an interpreter."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(tmp_path, given, INVARITH_PYTHON="python")
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert said.startswith("::notice title=invarith::No python was found")
    assert not any("--target" in command for command, _ in commands.run)
    check = commands.run[-1][0]
    assert "--python" not in check
    assert "--tools" not in check
    assert "--typescript-tools" in check


@pytest.mark.parametrize(
    ("project", "python"),
    [("typescript", "python3.99"), ("python", "python")],
    ids=["set for a TypeScript project", "the default for a Python project"],
)
def test_an_interpreter_the_project_needs(
    tmp_path: Path, given: Release, project: str, python: str
) -> None:
    """One the workflow sets must be found, as must the default for a project that
    isn't a TypeScript project."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(tmp_path, given, INVARITH_PYTHON=python)
    if project == "python":
        variables["INVARITH_PROJECT"] = str(tmp_path)
    network = Network(given)
    code, said = bootstrapped(variables, network, Commands())
    assert code == 2
    assert f"The project's interpreter, {python}, wasn't found" in said
    assert network.calls == []


def test_a_typescript_project_s_python_that_can_t_take_the_runtime(
    tmp_path: Path, given: Release
) -> None:
    """With the python input at its default, a python uv can't install the runtime
    for, such as one older than it supports, is like none found: a notice says so,
    and the check isn't given an interpreter."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(
        tmp_path,
        given,
        INVARITH_PYTHON="python",
        INVARITH_JOB_PATH=str(job_bin(tmp_path, "node", "npm", "python")),
    )
    commands = Commands(exits={"--target": 1})
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert said.startswith(
        "::notice title=invarith::invarith's Python runtime couldn't be installed for "
        f"{tmp_path / 'job-bin' / 'python'}"
    )
    check = commands.run[-1][0]
    assert "--python" not in check
    assert "--tools" not in check
    assert "--typescript-tools" in check


@pytest.mark.parametrize(
    "project", ["python", "typescript"], ids=["a Python project", "python set"]
)
def test_a_python_that_can_t_take_the_runtime(
    tmp_path: Path, given: Release, project: str
) -> None:
    """For a project that isn't a TypeScript project, or a python the workflow sets,
    it stops."""
    given = with_typescript(given, tmp_path)
    variables = typescript_job(tmp_path, given)
    if project == "python":
        variables["INVARITH_PROJECT"] = str(tmp_path)
    commands = Commands(exits={"--target": 1})
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 2
    assert "uv couldn't install the Python runtime" in said
    assert not any("check" in command for command, _ in commands.run)


def test_npm_fails(tmp_path: Path, given: Release) -> None:
    given = with_typescript(given, tmp_path)
    commands = Commands(exits={"ci": 1})
    code, said = bootstrapped(typescript_job(tmp_path, given), Network(given), commands)
    assert code == 2
    assert "npm couldn't install the TypeScript runtime's pinned packages" in said
    assert not any("check" in command for command, _ in commands.run)


@pytest.mark.parametrize(
    "broken",
    ["two packages", "a short checksum", "another name", "no lockfile"],
)
def test_a_release_s_typescript_runtime_that_isn_t_whole(
    tmp_path: Path, given: Release, broken: str
) -> None:
    given = with_typescript(given, tmp_path)
    directory = given.action / "release"
    named = json.loads((directory / "invarith.json").read_text())
    if broken == "two packages":
        named["typescript_runtime"]["invarith-typescript-runtime-0.5.0.tgz"] = "a" * 64
    elif broken == "a short checksum":
        named["typescript_runtime"][TYPESCRIPT_RUNTIME] = "abc"
    elif broken == "another name":
        named["typescript_runtime"] = {"left-pad-1.3.0.tgz": "a" * 64}
    else:
        (directory / "typescript-runtime-lock.json").unlink()
    (directory / "invarith.json").write_text(json.dumps(named))
    code, said = bootstrapped(environment(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert "::error title=invarith::release/" in said


def test_a_lockfile_without_its_root_package(tmp_path: Path, given: Release) -> None:
    """It's found with the rest of the release, before asking for a token."""
    given = with_typescript(given, tmp_path)
    lock = given.action / "release" / "typescript-runtime-lock.json"
    lock.write_text(json.dumps({"lockfileVersion": 3, "packages": {}}))
    network = Network(given)
    code, said = bootstrapped(typescript_job(tmp_path, given), network, Commands())
    assert code == 2
    assert "isn't an npm lockfile whose root package names its dependencies" in said
    assert network.calls == []


def _with_member(path: Path, member: tarfile.TarInfo, data: bytes = b"") -> None:
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo("package/package.json")
        info.size = 2
        archive.addfile(info, io.BytesIO(b"{}"))
        archive.addfile(member, io.BytesIO(data) if member.isfile() else None)


@pytest.mark.parametrize(
    ("member", "said"),
    [
        ("link", "which isn't a file or a directory"),
        ("outside", "outside package/"),
        ("parent", "couldn't be unpacked"),
    ],
)
def test_an_npm_package_that_can_t_be_unpacked(
    tmp_path: Path, member: str, said: str
) -> None:
    """Only its files and directories, under package/, and only into its
    directory."""
    package = tmp_path / TYPESCRIPT_RUNTIME
    if member == "link":
        info = tarfile.TarInfo("package/dist")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc"
        _with_member(package, info)
    else:
        name = "dist/index.js" if member == "outside" else "package/../../escaped.js"
        info = tarfile.TarInfo(name)
        info.size = 1
        _with_member(package, info, b"x")
    into = tmp_path / "tools" / "node_modules" / "@invarith" / "runtime"
    with pytest.raises(bootstrap.Stop, match=said):
        bootstrap.unpack(package, into)
    assert not list(tmp_path.rglob("escaped.js"))


# A Java project


def java_job(
    tmp_path: Path,
    given: Release,
    build: str = "gradle",
    language: str = "java",
    **changes: str,
) -> dict[str, str]:
    """A push's job for a Java project, or a Kotlin one, built with Gradle or Maven,
    with a JDK's java and javac on its PATH."""
    made = kotlin_project if language == "kotlin" else java_project
    found = environment(
        tmp_path,
        given,
        INVARITH_PROJECT=str(made(tmp_path, build)),
        INVARITH_JOB_PATH=str(job_bin(tmp_path, "java", "javac")),
    )
    found.update(changes)
    return found


@pytest.mark.parametrize("language", ["java", "kotlin"])
@pytest.mark.parametrize("build", ["gradle", "maven"])
def test_a_java_project(
    tmp_path: Path, given: Release, build: str, language: str
) -> None:
    """For a project with a Gradle or Maven build file, the Java tools' jars are
    downloaded and checked with the wheels, and put in a directory of their own as
    `runtime.jar` and `maven-extension.jar`. Once the runtimes are installed, the
    project's own build gives its classpath where it is, through `invarith setup
    --in-place`, on the job's PATH, without the job's means of asking for OIDC tokens;
    then the check is given the project's java, the Java tools and the classpath. A
    Kotlin project on the JVM, built with Gradle's Kotlin JVM plugin or Maven's
    kotlin-maven-plugin, is one too: invarith reads its Kotlin with the Java tools."""
    given = with_java(given, tmp_path)
    variables = java_job(tmp_path, given, build, language)
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    downloaded = {url.split("?")[0] for url, _ in network.calls}
    for jar in (RUNTIME_JAR, MAVEN_EXTENSION_JAR):
        assert f"https://storage.example/{jar}" in downloaded
    home = tmp_path / "runner" / "invarith"
    project = tmp_path / "shop"
    java_tools = home / "java-tools"
    assert {p.name: p.read_bytes() for p in java_tools.iterdir()} == {
        "runtime.jar": given.java[RUNTIME_JAR].read_bytes(),
        "maven-extension.jar": given.java[MAVEN_EXTENSION_JAR].read_bytes(),
    }
    cli = str(home / "cli" / "bin" / "invarith")
    (setup, setup_environment), (check, _) = commands.run[-2:]
    assert setup == [
        cli,
        "setup",
        "--language",
        "java",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(home / "java-setup"),
        "--java-tools",
        str(java_tools),
    ]
    assert setup_environment is not None
    assert setup_environment["PATH"] == str(tmp_path / "job-bin")
    assert "ACTIONS_ID_TOKEN_REQUEST_URL" not in setup_environment
    assert "ACTIONS_ID_TOKEN_REQUEST_TOKEN" not in setup_environment
    assert setup_environment["GITHUB_EVENT_NAME"] == "push"  # the job's, otherwise
    # The minutes input bounds the build, as it bounds the check; nothing else is.
    assert commands.timeouts[-2] == 15 * 60
    assert set(commands.timeouts[:-2] + commands.timeouts[-1:]) == {None}
    assert check == [
        cli,
        "--server",
        SERVER,
        "check",
        "--project",
        str(project),
        "--python",
        sys.executable,
        "--tools",
        str(home / "tools"),
        "--java",
        str(tmp_path / "job-bin" / "java"),
        "--java-tools",
        str(java_tools),
        "--java-classpath",
        str(home / "java-setup" / "java" / "classpath.json"),
        "--minutes",
        "15",
    ]


def test_a_project_without_a_java_build(tmp_path: Path, given: Release) -> None:
    """Without one of Java's markers in the project's directory, as in one holding
    only Java sources, nothing is downloaded or installed for Java, and no JDK is
    needed."""
    given = with_java(given, tmp_path)
    project = java_project(tmp_path, "gradle")
    for name in ("settings.gradle.kts", "build.gradle.kts"):
        (project / name).unlink()
    variables = environment(tmp_path, given, INVARITH_PROJECT=str(project))
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert not any(".jar" in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)
    assert "--java" not in commands.run[-1][0]


def test_the_markers_are_the_release_s(tmp_path: Path, given: Release) -> None:
    """A project needs the Java tools for a file the release names as one of Java's
    markers, whatever it is, and not for a build file it doesn't name."""
    given = with_java(given, tmp_path, {"java": ["build.sbt"]})
    variables = java_job(tmp_path, given, "maven")
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert "--java" not in commands.run[-1][0]
    (tmp_path / "shop" / "build.sbt").write_text("")
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert "--java" in commands.run[-1][0]


@pytest.mark.parametrize(
    ("markers", "problem"),
    [
        ({}, "holds the Java runtime, but names no"),
        (
            {"java": JAVA_MARKERS, "typescript": ["package.json"]},
            "names markers for typescript, but holds no runtime for it",
        ),
        ({"java": []}, "as a list of the names of files"),
        ({"java": "pom.xml"}, "as a list of the names of files"),
        ({"java": ["../pom.xml"]}, "as a list of the names of files"),
        ({"java": ["app/pom.xml"]}, "as a list of the names of files"),
        ({"java": [""]}, "as a list of the names of files"),
        (None, "holds the Java runtime, but names no markers"),
    ],
    ids=[
        "none for Java",
        "for a runtime it doesn't hold",
        "empty",
        "not a list",
        "up",
        "down",
        "blank",
        "no markers",
    ],
)
def test_a_release_s_markers_that_can_t_be_used(
    tmp_path: Path,
    given: Release,
    markers: dict[str, object] | None,
    problem: str,
) -> None:
    """Each runtime the release holds needs its markers, each a file's name, which is
    looked for in the project's directory itself; and each language with markers
    needs its runtime, since a runtime dropped from a release that still names its
    markers would leave its projects without it, and without a word."""
    given = with_java(given, tmp_path)
    named_path = given.action / "release" / "invarith.json"
    named = json.loads(named_path.read_text())
    if markers is None:
        del named["markers"]
    else:
        named["markers"] = markers
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(java_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert problem in said


@pytest.mark.parametrize(
    "change",
    ["one jar", "another jar too", "two runtime jars", "a short checksum", "a path"],
)
def test_a_release_s_java_runtime_that_isn_t_whole(
    tmp_path: Path, given: Release, change: str
) -> None:
    given = with_java(given, tmp_path)
    named_path = given.action / "release" / "invarith.json"
    named = json.loads(named_path.read_text())
    jars = named["java_runtime"]
    if change == "one jar":
        del jars[MAVEN_EXTENSION_JAR]
    elif change == "another jar too":
        jars["invarith-other-0.6.0.jar"] = "1" * 64
    elif change == "a short checksum":
        jars[RUNTIME_JAR] = "1" * 63
    elif change == "two runtime jars":
        del jars[MAVEN_EXTENSION_JAR]
        jars[f"invarith-runtime-{VERSION}-all.jar"] = "1" * 64
    else:
        jars[f"invarith-runtime-{VERSION}/x.jar"] = jars.pop(RUNTIME_JAR)
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(java_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert "needs the Java tools' jars" in said


def test_a_java_project_s_java_input(tmp_path: Path, given: Release) -> None:
    """The java input, a path, is made absolute, and runs the harnesses, with the
    javac beside it."""
    given = with_java(given, tmp_path)
    jdk = job_bin(tmp_path / "jdk-21", "java", "javac")
    variables = java_job(tmp_path, given, INVARITH_JAVA=os.path.relpath(jdk / "java"))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    check = commands.run[-1][0]
    assert check[check.index("--java") + 1] == str(jdk / "java")


def test_a_java_project_without_java(tmp_path: Path, given: Release) -> None:
    """With the java input at its default and no java found, the project's build files
    needn't mean its claims are bound in Java: a warning says so, the Java tools aren't
    downloaded or installed, and the check isn't given them. A java input the workflow
    sets must be found."""
    given = with_java(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = java_job(tmp_path, given, INVARITH_JOB_PATH=str(empty))
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert said.startswith(
        "::warning title=invarith::The project has a Java build, but java wasn't "
        "found, so invarith checks it without its Java tools"
    )
    assert not any(".jar" in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)
    assert "--java" not in commands.run[-1][0]
    variables["INVARITH_JAVA"] = "java-21"
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert "The project's JDK, the java input, is java-21, but java-21 wasn't" in said


def test_a_jre_s_java_isn_t_a_jdk_s(tmp_path: Path, given: Release) -> None:
    """A java with no javac beside it can't compile the harnesses, though a javac is
    elsewhere on the PATH, which may be another JDK's, as when `/usr/bin/java` and
    `/usr/bin/javac` are links to two JDKs: each link is followed. At the java
    input's default, a warning says so, and the Java tools aren't installed; a java
    input the workflow sets must be a JDK's."""
    given = with_java(given, tmp_path)
    jre = job_bin(tmp_path / "jre", "java")
    jdk = job_bin(tmp_path / "jdk", "javac")
    links = tmp_path / "usr-bin"
    links.mkdir()
    (links / "java").symlink_to(jre / "java")
    (links / "javac").symlink_to(jdk / "javac")
    variables = java_job(tmp_path, given, INVARITH_JOB_PATH=str(links))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert f"but there's no javac beside {jre / 'java'}, so it isn't a JDK's" in said
    assert "--java" not in commands.run[-1][0]
    variables["INVARITH_JAVA"] = str(links / "java")
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert f"there's no javac beside {jre / 'java'}" in said


def test_a_java_by_a_link_runs_as_the_jdk_s(tmp_path: Path, given: Release) -> None:
    """A java found by a link, such as `/usr/bin/java`, is given to the check as the
    JDK's own, which the link leads to, so its javac is the JDK's too."""
    given = with_java(given, tmp_path)
    jdk = job_bin(tmp_path / "jdk-21", "java", "javac")
    links = tmp_path / "usr-bin"
    links.mkdir()
    (links / "java").symlink_to(jdk / "java")
    variables = java_job(tmp_path, given, INVARITH_JOB_PATH=str(links))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    check = commands.run[-1][0]
    assert check[check.index("--java") + 1] == str(jdk / "java")


def test_a_java_project_needs_no_python(tmp_path: Path, given: Release) -> None:
    """With the python input at its default, and no python found, Python's runtime
    isn't installed, a notice says so, and the check isn't given an interpreter."""
    given = with_java(given, tmp_path)
    variables = java_job(tmp_path, given, INVARITH_PYTHON="python")
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert said.startswith(
        "::notice title=invarith::No python was found, so invarith checks this Java "
        "project without its Python runtime"
    )
    assert not any("--target" in command for command, _ in commands.run)
    check = commands.run[-1][0]
    assert "--python" not in check
    assert "--java-tools" in check


def test_a_java_project_s_python_that_can_t_take_the_runtime(
    tmp_path: Path, given: Release
) -> None:
    """With the python input at its default, a python uv can't install the runtime for
    is like none found, for a Java project as for a TypeScript one."""
    given = with_java(given, tmp_path)
    variables = java_job(
        tmp_path,
        given,
        INVARITH_PYTHON="python",
        INVARITH_JOB_PATH=str(job_bin(tmp_path, "java", "javac", "python")),
    )
    commands = Commands(exits={"--target": 1})
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert said.startswith(
        "::notice title=invarith::invarith's Python runtime couldn't be installed for "
        f"{tmp_path / 'job-bin' / 'python'}, so invarith checks this Java project"
    )
    check = commands.run[-1][0]
    assert "--python" not in check
    assert "--java-tools" in check


def test_a_project_with_both_a_package_json_and_a_java_build(
    tmp_path: Path, given: Release
) -> None:
    """It needs both runtimes, each installed, and the check is given both."""
    given = with_java(with_typescript(given, tmp_path), tmp_path)
    variables = java_job(
        tmp_path,
        given,
        INVARITH_JOB_PATH=str(job_bin(tmp_path, "java", "javac", "node", "npm")),
        INVARITH_PYTHON="python",
    )
    (tmp_path / "shop" / "package.json").write_text('{"type": "module"}\n')
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert "checks this TypeScript and Java project" in said
    check = commands.run[-1][0]
    assert "--typescript-tools" in check
    assert "--java-classpath" in check


def test_a_java_build_that_runs_past_its_time(tmp_path: Path, given: Release) -> None:
    """A build still running after the minutes input's time is stopped, and the step
    goes on, as for a build that can't give its classpath, with a warning that says
    so."""
    given = with_java(given, tmp_path)
    variables = java_job(tmp_path, given, INVARITH_MINUTES="2.5")
    commands = Commands(exits={"setup": bootstrap.TIMED_OUT})
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert commands.timeouts[-2] == 150
    assert (
        "::warning title=invarith::The project's Java build didn't give its classpath "
        "within 2.5 minutes, the minutes input, so it was stopped." in said
    )
    check = commands.run[-1][0]
    assert "--java-tools" in check
    assert "--java-classpath" not in check


def test_a_command_is_stopped_at_its_time_limit(tmp_path: Path) -> None:
    """`run` gives TIMED_OUT for a command still running at its time limit, which it
    stops with every process it started, as `invarith setup` starts the build's, so
    none goes on beside the check; and a command's own exit code otherwise."""
    started = tmp_path / "started"
    command = ["sh", "-c", f'sleep 30 & echo $! > "{started}"; wait']
    assert bootstrap.run(command, None, timeout=0.5) == bootstrap.TIMED_OUT
    child = int(started.read_text())
    # A signal is delivered as the kernel gets to it, so the child may take a moment
    # to die once `run` returns: soon, it's gone, or a zombie no process has reaped
    # yet, and not running.
    deadline = time.monotonic() + 10
    while _process_state(child) not in (None, "Z"):
        assert time.monotonic() < deadline, f"{child} is still running"
        time.sleep(0.01)
    assert bootstrap.run(["sh", "-c", "exit 3"], None) == 3


def _process_state(pid: int) -> str | None:
    """A process's state, as /proc gives it, such as "R" or "Z", or None if it's
    gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[1].split()[0]
    except FileNotFoundError:
        return None


def test_a_java_input_set_to_java_must_be_a_jdk_s(
    tmp_path: Path, given: Release
) -> None:
    """action.yml gives the java input as empty when the workflow doesn't set it, so
    one the workflow sets to `java`, its default's name, must be a JDK's, as any other
    it sets must, and isn't taken as left at its default."""
    given = with_java(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = java_job(tmp_path, given, INVARITH_JOB_PATH=str(empty))
    for left in ({}, {"INVARITH_JAVA": ""}):
        code, said = bootstrapped(variables | left, Network(given), Commands())
        assert code == 0, said
        assert "::warning title=invarith::The project has a Java build" in said
    variables["INVARITH_JAVA"] = "java"
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert "The project's JDK, the java input, is java, but java wasn't found" in said


def test_a_java_project_without_a_jdk_or_python(tmp_path: Path, given: Release) -> None:
    """Without a JDK, a Java project is checked as one without a Java build, which
    needs an interpreter: with neither, the step stops, saying no JDK was found, not
    only the interpreter, and without first warning that it goes on."""
    given = with_java(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = java_job(
        tmp_path, given, INVARITH_JOB_PATH=str(empty), INVARITH_PYTHON="python"
    )
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 2
    assert said == (
        "::error title=invarith::The project has a Java build, but java wasn't "
        "found, and no python was found either, so invarith has nothing to check it "
        "on. Set up a JDK before the invarith step, such as with actions/setup-java, "
        "or set the java input to the project's JDK's java.\n"
    )
    assert commands.run == []


def test_a_java_project_without_a_jdk_and_a_python_too_old(
    tmp_path: Path, given: Release
) -> None:
    """Without a JDK, and with a python the Python runtime can't be installed for, as
    with none, the step stops, saying no JDK was found, without first warning that it
    goes on."""
    given = with_java(given, tmp_path)
    without_jdk = job_bin(tmp_path / "no-jdk", "python")
    python = without_jdk / "python"
    variables = java_job(
        tmp_path, given, INVARITH_JOB_PATH=str(without_jdk), INVARITH_PYTHON="python"
    )
    commands = Commands(exits={"--target": 1})
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 2
    assert said == (
        "::error title=invarith::The project has a Java build, but java wasn't "
        f"found, and invarith's Python runtime couldn't be installed for {python} "
        "either, its message above, so invarith has nothing to check it on. Set up a "
        "JDK before the invarith step, such as with actions/setup-java, or set the "
        "java input to the project's JDK's java.\n"
    )
    assert not any("check" in command for command, _ in commands.run)


@pytest.mark.parametrize("language", ["java", "kotlin"])
def test_skip_languages_leaves_java_out(
    tmp_path: Path, given: Release, language: str
) -> None:
    """With `skip-languages: java`, a project with a Java build, such as a Python one
    with a Gradle build for another part of its repository, is checked without the
    Java tools: none are downloaded, its build isn't run, no JDK is needed, and a
    notice says so. So is a Kotlin project, whose Kotlin the Java tools read."""
    given = with_java(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = java_job(
        tmp_path,
        given,
        language=language,
        INVARITH_JOB_PATH=str(empty),
        INVARITH_SKIP_LANGUAGES="java",
    )
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert said.startswith(
        "::notice title=invarith::The project has a Java build, but the "
        "skip-languages input leaves Java out, so invarith checks it without its "
        "Java runtime, and can't check a claim bound in Java.\n"
    )
    assert "::warning" not in said
    assert not any(".jar" in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)
    assert not any(a.startswith("--java") for a in commands.run[-1][0])


def test_skip_languages_takes_spaces_and_commas(tmp_path: Path, given: Release) -> None:
    """Languages are separated by spaces or commas, in any case, and one the project
    has no files of is left out without a word."""
    given = with_java(with_typescript(given, tmp_path), tmp_path)
    job = java_job(tmp_path, given)
    for skipped in ("typescript, java", "java typescript", "Java,TypeScript"):
        variables = job | {"INVARITH_SKIP_LANGUAGES": skipped}
        commands = Commands()
        code, said = bootstrapped(variables, Network(given), commands)
        assert code == 0, said
        assert "leaves Java out" in said
        assert "leaves TypeScript out" not in said  # the project has no package.json
        check = commands.run[-1][0]
        assert "--java-tools" not in check
        assert "--typescript-tools" not in check


def test_skip_languages_says_so_only_once_the_step_goes_on(
    tmp_path: Path, given: Release
) -> None:
    """A project that leaves out its only other language is checked as a Python
    project, so with no `python`, the step stops, without first saying it goes on
    without the language's runtime."""
    given = with_java(given, tmp_path)
    variables = java_job(
        tmp_path,
        given,
        INVARITH_JOB_PATH=str(job_bin(tmp_path / "empty")),
        INVARITH_PYTHON="python",
        INVARITH_SKIP_LANGUAGES="java",
    )
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert said == (
        "::error title=invarith::The project's interpreter, python, wasn't found. "
        "Set the python input to the interpreter the project's dependencies are "
        "installed for.\n"
    )


@pytest.mark.parametrize("skipped", ["python", "kotlin", "java, Kotlin"])
def test_skip_languages_names_only_languages_it_can_leave_out(
    tmp_path: Path, given: Release, skipped: str
) -> None:
    given = with_java(given, tmp_path)
    variables = java_job(tmp_path, given, INVARITH_SKIP_LANGUAGES=skipped)
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 2
    assert "The skip-languages input names" in said
    assert "but it can leave out only typescript, java, csharp and go" in said
    assert commands.run == []


def test_a_java_build_that_can_t_give_its_classpath(
    tmp_path: Path, given: Release
) -> None:
    """The step goes on without the classpath, since the project's build files needn't
    mean its claims are bound in Java: the check is given the Java tools, so each claim
    bound in Java is unknown, saying why, and a warning says the build failed."""
    given = with_java(given, tmp_path)
    commands = Commands(exits={"setup": 1})
    code, said = bootstrapped(java_job(tmp_path, given), Network(given), commands)
    assert code == 0, said
    assert "::warning title=invarith::The project's Java build couldn't give" in said
    check = commands.run[-1][0]
    assert "check" in check
    assert "--java-tools" in check
    assert "--java-classpath" not in check


# C# projects


CSHARP_TOOLS = f"invarith-csharp-tools-{VERSION}.tar.gz"
# C#'s markers, as invarith's C# adapter names them: project files and solutions, as
# patterns of a file's name, and global.json.
CSHARP_MARKERS = ["*.csproj", "*.sln", "*.slnx", "global.json"]
# The C# tools' files, as the C# adapter reads them.
CSHARP_FILES = {
    "Invarith.Runtime.dll": "the runtime",
    "invarith-harmony/0Harmony.dll": "Lib.Harmony",
    "invarith-tools/Invarith.Tools.dll": "the tools' program",
}


def tools_archive(path: Path, files: Mapping[str, str]) -> Path:
    """A gzipped tar of `files`, by their paths, each directory before what it holds,
    as invarith's release writes a tools' archive."""
    directories = sorted(
        {
            "/".join(name.split("/")[:end])
            for name in files
            for end in range(1, name.count("/") + 1)
        }
    )
    with tarfile.open(path, "w:gz") as archive:
        for name in directories:
            member = tarfile.TarInfo(name)
            member.type = tarfile.DIRTYPE
            member.mode = 0o755
            archive.addfile(member)
        for name, content in sorted(files.items()):
            data = content.encode()
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.mode = 0o644
            archive.addfile(member, io.BytesIO(data))
    return path


def with_csharp(
    given: Release, tmp_path: Path, markers: Mapping[str, list[str]] | None = None
) -> Release:
    """The release, holding the C# tools: their archive, built here, under
    `csharp_tools`, and each language's markers, under `markers`: by default, C#'s,
    and those of each other runtime the release holds."""
    built = tmp_path / "built"
    archive = tools_archive(built / CSHARP_TOOLS, CSHARP_FILES)
    directory = given.action / "release"
    named = json.loads((directory / "invarith.json").read_text())
    named["csharp_tools"] = {CSHARP_TOOLS: sha256(archive)}
    if markers is None:
        markers = {**named.get("markers", {}), "csharp": CSHARP_MARKERS}
        if given.typescript and "typescript" not in markers:
            markers = {**markers, "typescript": ["package.json"]}
    named["markers"] = dict(markers)
    (directory / "invarith.json").write_text(json.dumps(named))
    return Release(
        given.action,
        given.packages,
        given.typescript,
        given.java,
        {CSHARP_TOOLS: archive},
        given.go,
    )


def csharp_project(tmp_path: Path, kind: str) -> Path:
    """A small C# project: a class, and a project file, a solution beside it, or only
    a global.json, in its directory."""
    project = tmp_path / "shop"
    project.mkdir(parents=True, exist_ok=True)
    (project / "Line.cs").write_text(
        "namespace Shop;\n\npublic record Line(long Cents);\n"
    )
    if kind == "project":
        (project / "Shop.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk" />\n')
    elif kind == "solution":
        (project / "Shop.sln").write_text("Microsoft Visual Studio Solution File\n")
    else:
        (project / "global.json").write_text('{"sdk": {"version": "10.0.100"}}\n')
    return project


def csharp_job(
    tmp_path: Path, given: Release, kind: str = "project", **changes: str
) -> dict[str, str]:
    """A push's job for a C# project, with a dotnet on its PATH."""
    found = environment(
        tmp_path,
        given,
        INVARITH_PROJECT=str(csharp_project(tmp_path, kind)),
        INVARITH_JOB_PATH=str(job_bin(tmp_path, "dotnet")),
    )
    found.update(changes)
    return found


@pytest.mark.parametrize("kind", ["project", "solution", "global.json"])
def test_a_csharp_project(tmp_path: Path, given: Release, kind: str) -> None:
    """For a project with a project file, a solution or a global.json, the C# tools'
    archive is downloaded and checked with the wheels, and unpacked in a directory of
    its own. Once the runtimes are installed, the project's own build builds it where
    it is, through `invarith setup --in-place`, on the job's PATH with the dotnet's
    directory first, without the job's means of asking for OIDC tokens, for at most
    the minutes input's time; then the check is given the project's dotnet, the C#
    tools and the build's record."""
    given = with_csharp(given, tmp_path)
    variables = csharp_job(tmp_path, given, kind)
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    downloaded = {url.split("?")[0] for url, _ in network.calls}
    assert f"https://storage.example/{CSHARP_TOOLS}" in downloaded
    home = tmp_path / "runner" / "invarith"
    project = tmp_path / "shop"
    csharp_tools = home / "csharp-tools"
    assert {
        p.relative_to(csharp_tools).as_posix(): p.read_text()
        for p in csharp_tools.rglob("*")
        if p.is_file()
    } == CSHARP_FILES
    cli = str(home / "cli" / "bin" / "invarith")
    (setup, setup_environment), (check, _) = commands.run[-2:]
    assert setup == [
        cli,
        "setup",
        "--language",
        "csharp",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(home / "csharp-setup"),
    ]
    job_path = str(tmp_path / "job-bin")
    assert setup_environment is not None
    assert setup_environment["PATH"] == f"{job_path}:{job_path}"
    assert "ACTIONS_ID_TOKEN_REQUEST_URL" not in setup_environment
    assert "ACTIONS_ID_TOKEN_REQUEST_TOKEN" not in setup_environment
    assert setup_environment["GITHUB_EVENT_NAME"] == "push"  # the job's, otherwise
    assert commands.timeouts[-2] == 15 * 60
    assert set(commands.timeouts[:-2] + commands.timeouts[-1:]) == {None}
    assert check == [
        cli,
        "--server",
        SERVER,
        "check",
        "--project",
        str(project),
        "--python",
        sys.executable,
        "--tools",
        str(home / "tools"),
        "--dotnet",
        str(tmp_path / "job-bin" / "dotnet"),
        "--csharp-tools",
        str(csharp_tools),
        "--csharp-build",
        str(home / "csharp-setup" / "csharp" / "build.json"),
        "--minutes",
        "15",
    ]


def test_a_project_without_a_csharp_build(tmp_path: Path, given: Release) -> None:
    """A pattern among C#'s markers matches a file in the project's directory itself:
    not a directory of that name, nor a file in a directory below. Without a match,
    as in a project holding only C# sources, nothing is downloaded or installed for
    C#, and no dotnet is needed."""
    given = with_csharp(given, tmp_path)
    project = csharp_project(tmp_path, "project")
    (project / "Shop.csproj").unlink()
    (project / "Old.csproj").mkdir()
    (project / "src").mkdir()
    (project / "src" / "Shop.csproj").write_text("<Project />\n")
    variables = environment(tmp_path, given, INVARITH_PROJECT=str(project))
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert not any(CSHARP_TOOLS in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)
    assert "--dotnet" not in commands.run[-1][0]


@pytest.mark.parametrize(
    "change",
    ["two archives", "a short checksum", "a path", "not a gzipped tar", "another name"],
)
def test_a_release_s_csharp_tools_that_aren_t_whole(
    tmp_path: Path, given: Release, change: str
) -> None:
    given = with_csharp(given, tmp_path)
    named_path = given.action / "release" / "invarith.json"
    named = json.loads(named_path.read_text())
    sha = named["csharp_tools"][CSHARP_TOOLS]
    named["csharp_tools"] = {
        "two archives": {CSHARP_TOOLS: sha, "invarith-csharp-tools-0.7.0.tar.gz": sha},
        "a short checksum": {CSHARP_TOOLS: sha[:10]},
        "a path": {f"x/{CSHARP_TOOLS}": sha},
        "not a gzipped tar": {f"invarith-csharp-tools-{VERSION}.zip": sha},
        "another name": {f"invarith-tools-{VERSION}.tar.gz": sha},
    }[change]
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(csharp_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert "needs the C# tools' archive, and its SHA-256, under csharp_tools" in said


@pytest.mark.parametrize(
    ("holds", "markers", "problem"),
    [
        (True, {}, "holds the C# runtime, but names no markers for it"),
        (False, {"csharp": CSHARP_MARKERS}, "names markers for csharp, but holds no"),
        (True, {"csharp": ["src/*.csproj"]}, "as a list of the names of files"),
    ],
    ids=["none for C#", "C#'s without its runtime", "a pattern below"],
)
def test_a_release_s_csharp_markers_that_can_t_be_used(
    tmp_path: Path,
    given: Release,
    holds: bool,
    markers: dict[str, object],
    problem: str,
) -> None:
    named_path = given.action / "release" / "invarith.json"
    if holds:
        given = with_csharp(given, tmp_path)
    named = json.loads(named_path.read_text())
    named["markers"] = markers
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(csharp_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert problem in said


def test_a_csharp_project_s_dotnet_input(tmp_path: Path, given: Release) -> None:
    """The dotnet input names the project's dotnet, by a path, which the check is
    given, and whose directory comes first on the build's PATH, so the in-place build
    runs with it."""
    given = with_csharp(given, tmp_path)
    dotnet = job_bin(tmp_path / "dotnet-10", "dotnet") / "dotnet"
    variables = csharp_job(tmp_path, given, INVARITH_DOTNET=str(dotnet))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    (_, setup_environment), (check, _) = commands.run[-2:]
    assert setup_environment is not None
    assert setup_environment["PATH"].split(":")[0] == str(dotnet.parent)
    assert check[check.index("--dotnet") + 1] == str(dotnet)


def test_a_csharp_project_without_dotnet(tmp_path: Path, given: Release) -> None:
    """With the dotnet input at its default and no dotnet found, the project's files
    needn't mean its claims are bound in C#: a warning says so, the C# tools aren't
    downloaded or installed, and the check isn't given them. A dotnet input the
    workflow sets must be found."""
    given = with_csharp(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = csharp_job(tmp_path, given, INVARITH_JOB_PATH=str(empty))
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert said.startswith(
        "::warning title=invarith::The project has a C# project, but dotnet wasn't "
        "found, so invarith checks it without its C# tools, and each claim bound in "
        "C# is unknown. To check one, set up .NET before the invarith step, such as "
        "with actions/setup-dotnet, or set the dotnet input to the project's dotnet."
    )
    assert not any(CSHARP_TOOLS in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)
    assert "--dotnet" not in commands.run[-1][0]
    variables["INVARITH_DOTNET"] = "dotnet-10"
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert (
        "The project's dotnet, the dotnet input, is dotnet-10, but dotnet-10 wasn't "
        "found" in said
    )


def test_a_csharp_project_without_dotnet_or_python(
    tmp_path: Path, given: Release
) -> None:
    """With neither a dotnet nor an interpreter, invarith has nothing to check the
    project on, so the step stops, saying either would do, before asking for a
    token."""
    given = with_csharp(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = csharp_job(
        tmp_path, given, INVARITH_JOB_PATH=str(empty), INVARITH_PYTHON="python"
    )
    network = Network(given)
    code, said = bootstrapped(variables, network, Commands())
    assert code == 2
    assert (
        "The project has a C# project, but dotnet wasn't found, and no python was "
        "found either, so invarith has nothing to check it on. Set up .NET" in said
    )
    assert network.calls == []


def test_a_csharp_project_needs_no_python(tmp_path: Path, given: Release) -> None:
    """With the python input at its default and none found, a C# project is checked
    without its Python runtime, with a notice."""
    given = with_csharp(given, tmp_path)
    variables = csharp_job(tmp_path, given, INVARITH_PYTHON="python")
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert (
        "::notice title=invarith::No python was found, so invarith checks this C# "
        in said
    )
    check = commands.run[-1][0]
    assert "--python" not in check
    assert "--csharp-tools" in check


def test_a_csharp_project_without_dotnet_and_a_python_too_old(
    tmp_path: Path, given: Release
) -> None:
    """With no dotnet, and a Python the runtime can't be installed for, there's
    nothing to check the project on, so the step stops, saying so in C#'s terms."""
    given = with_csharp(given, tmp_path)
    empty = job_bin(tmp_path / "no-dotnet", "python")
    variables = csharp_job(
        tmp_path, given, INVARITH_JOB_PATH=str(empty), INVARITH_PYTHON="python"
    )
    code, said = bootstrapped(
        variables, Network(given), Commands(exits={"--target": 1})
    )
    assert code == 2
    assert (
        "The project has a C# project, but dotnet wasn't found, and invarith's Python "
        f"runtime couldn't be installed for {empty / 'python'} either, its message "
        "above, so invarith has nothing to check it on. Set up .NET before the "
        "invarith step, such as with actions/setup-dotnet, or set the dotnet input to "
        "the project's dotnet." in said
    )


def test_a_project_without_a_jdk_dotnet_or_python(
    tmp_path: Path, given: Release
) -> None:
    """With a Java build and a C# project, and neither toolchain nor an interpreter,
    the step stops naming both toolchains, so one run says all the project lacks."""
    given = with_csharp(with_java(given, tmp_path), tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = csharp_job(
        tmp_path, given, INVARITH_JOB_PATH=str(empty), INVARITH_PYTHON="python"
    )
    (tmp_path / "shop" / "pom.xml").write_text("<project />\n")
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert (
        "The project has a Java build and a C# project, but java wasn't found and "
        "dotnet wasn't found, and no python was found either, so invarith has nothing "
        "to check it on. Set up a JDK and .NET before the invarith step, such as with "
        "actions/setup-java and actions/setup-dotnet, or set the java input to the "
        "project's JDK's java and the dotnet input to the project's dotnet." in said
    )


def test_a_csharp_build_that_fails(tmp_path: Path, given: Release) -> None:
    """The step goes on without the build's record, since the project's files needn't
    mean its claims are bound in C#: the check is given the C# tools, so each claim
    bound in C# is unknown, saying why, and a warning says the build failed."""
    given = with_csharp(given, tmp_path)
    commands = Commands(exits={"setup": 1})
    code, said = bootstrapped(csharp_job(tmp_path, given), Network(given), commands)
    assert code == 0, said
    assert "::warning title=invarith::The project's C# build failed" in said
    check = commands.run[-1][0]
    assert "--csharp-tools" in check
    assert "--csharp-build" not in check


def test_a_csharp_build_that_runs_past_its_time(tmp_path: Path, given: Release) -> None:
    given = with_csharp(given, tmp_path)
    commands = Commands(exits={"setup": bootstrap.TIMED_OUT})
    variables = csharp_job(tmp_path, given, INVARITH_MINUTES="2")
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert commands.timeouts[-2] == 2 * 60
    assert (
        "::warning title=invarith::The project's C# build didn't finish within 2 "
        "minutes, the minutes input, so it was stopped." in said
    )
    assert "--csharp-build" not in commands.run[-1][0]


def test_skip_languages_leaves_csharp_out(tmp_path: Path, given: Release) -> None:
    """With `skip-languages: csharp`, a project with a C# project file is checked
    without the C# tools: none are downloaded, its build isn't run, no dotnet is
    needed, and a notice says so."""
    given = with_csharp(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = csharp_job(
        tmp_path, given, INVARITH_JOB_PATH=str(empty), INVARITH_SKIP_LANGUAGES="CSharp"
    )
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert said.startswith(
        "::notice title=invarith::The project has a C# project, but the skip-languages "
        "input leaves C# out, so invarith checks it without its C# runtime, and "
        "can't check a claim bound in C#.\n"
    )
    assert not any(CSHARP_TOOLS in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)


def test_a_project_with_both_a_java_build_and_a_csharp_project(
    tmp_path: Path, given: Release
) -> None:
    """Each runtime is installed, and each build run, Java's first, and the check is
    given both."""
    given = with_csharp(with_java(given, tmp_path), tmp_path)
    variables = csharp_job(tmp_path, given)
    (tmp_path / "shop" / "pom.xml").write_text("<project />\n")
    variables["INVARITH_JOB_PATH"] = str(job_bin(tmp_path, "dotnet", "java", "javac"))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    setups = [command for command, _ in commands.run if "setup" in command]
    assert [command[command.index("--language") + 1] for command in setups] == [
        "java",
        "csharp",
    ]
    check = commands.run[-1][0]
    assert "--java-classpath" in check
    assert "--csharp-build" in check


@pytest.mark.parametrize(
    "member",
    ["a link", "an absolute path", "a path up", "a device"],
)
def test_a_csharp_tools_archive_that_can_t_be_unpacked(
    tmp_path: Path, given: Release, member: str
) -> None:
    """The archive holds only files and directories, each inside it: anything else
    stops the step, and nothing is extracted."""
    given = with_csharp(given, tmp_path)
    archive = given.csharp[CSHARP_TOOLS]
    entry = tarfile.TarInfo(
        {
            "a link": "Invarith.Runtime.dll.link",
            "an absolute path": "/etc/invarith",
            "a path up": "../outside.dll",
            "a device": "device",
        }[member]
    )
    if member == "a link":
        entry.type, entry.linkname = tarfile.SYMTYPE, "/etc/passwd"
    elif member == "a device":
        entry.type = tarfile.CHRTYPE
    _with_member(archive, entry)
    named_path = given.action / "release" / "invarith.json"
    named = json.loads(named_path.read_text())
    named["csharp_tools"] = {CSHARP_TOOLS: sha256(archive)}
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(csharp_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert f"{CSHARP_TOOLS} holds" in said
    assert not (tmp_path / "outside.dll").exists()


# Go projects


GO_TOOLS = f"invarith-go-tools-{VERSION}.tar.gz"
# Go's markers, as invarith's Go adapter names them.
GO_MARKERS = ["go.mod", "go.work"]
# A few of the Go tools' files, the runtime's source, as the Go adapter reads them.
GO_FILES = {
    "go.mod": "module invarith.ai/runtime\n",
    "harness.go": "package invarith\n",
    "cmd/invarith-stdoverlay/main.go": "package main\n",
}


def with_go(
    given: Release, tmp_path: Path, markers: Mapping[str, list[str]] | None = None
) -> Release:
    """The release, holding the Go tools: their archive, built here, under `go_tools`,
    and each language's markers, under `markers`: by default, Go's, and those of
    each other runtime the release holds."""
    built = tmp_path / "built"
    built.mkdir(exist_ok=True)
    archive = tools_archive(built / GO_TOOLS, GO_FILES)
    directory = given.action / "release"
    named = json.loads((directory / "invarith.json").read_text())
    named["go_tools"] = {GO_TOOLS: sha256(archive)}
    if markers is None:
        markers = {**named.get("markers", {}), "go": GO_MARKERS}
        if given.typescript and "typescript" not in markers:
            markers = {**markers, "typescript": ["package.json"]}
    named["markers"] = dict(markers)
    (directory / "invarith.json").write_text(json.dumps(named))
    return Release(
        given.action,
        given.packages,
        given.typescript,
        given.java,
        given.csharp,
        {GO_TOOLS: archive},
    )


def go_project(tmp_path: Path, kind: str) -> Path:
    """A small Go project: a package, and a go.mod, or only a go.work, in its
    directory."""
    project = tmp_path / "shop"
    project.mkdir(parents=True, exist_ok=True)
    (project / "line.go").write_text(
        "package shop\n\ntype Line struct{ Cents int64 }\n"
    )
    if kind == "module":
        (project / "go.mod").write_text("module example.com/shop\n\ngo 1.26\n")
    else:
        (project / "go.work").write_text("go 1.26\n\nuse ./shop\n")
    return project


def go_job(
    tmp_path: Path, given: Release, kind: str = "module", **changes: str
) -> dict[str, str]:
    """A push's job for a Go project, with a go on its PATH."""
    found = environment(
        tmp_path,
        given,
        INVARITH_PROJECT=str(go_project(tmp_path, kind)),
        INVARITH_JOB_PATH=str(job_bin(tmp_path, "go")),
    )
    found.update(changes)
    return found


@pytest.mark.parametrize("kind", ["module", "workspace"])
def test_a_go_project(tmp_path: Path, given: Release, kind: str) -> None:
    """For a project with a go.mod or a go.work, the Go tools' archive is downloaded
    and checked with the wheels, and unpacked in a directory of its own. Once the
    runtimes are installed, the modules that hold the project are downloaded and
    built where it is, through `invarith setup --in-place`, given the Go tools, on
    the job's PATH with the go's directory first, without the job's means of asking
    for OIDC tokens, for at most the minutes input's time; then the check is given
    the Go tools and the modules' record, with the same go first on its PATH."""
    given = with_go(given, tmp_path)
    variables = go_job(tmp_path, given, kind)
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    downloaded = {url.split("?")[0] for url, _ in network.calls}
    assert f"https://storage.example/{GO_TOOLS}" in downloaded
    home = tmp_path / "runner" / "invarith"
    project = tmp_path / "shop"
    go_tools = home / "go-tools"
    assert {
        p.relative_to(go_tools).as_posix(): p.read_text()
        for p in go_tools.rglob("*")
        if p.is_file()
    } == GO_FILES
    cli = str(home / "cli" / "bin" / "invarith")
    (setup, setup_environment), (check, check_environment) = commands.run[-2:]
    assert setup == [
        cli,
        "setup",
        "--language",
        "go",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(home / "go-setup"),
        "--go-tools",
        str(go_tools),
    ]
    # The go comes first through a directory holding only a link to it, so nothing
    # else in its own directory comes first too.
    go_bin = home / "go-bin"
    assert [p.name for p in go_bin.iterdir()] == ["go"]
    assert (go_bin / "go").readlink() == tmp_path / "job-bin" / "go"
    job_path = str(tmp_path / "job-bin")
    assert setup_environment is not None
    assert setup_environment["PATH"] == f"{go_bin}:{job_path}"
    assert "ACTIONS_ID_TOKEN_REQUEST_URL" not in setup_environment
    assert "ACTIONS_ID_TOKEN_REQUEST_TOKEN" not in setup_environment
    assert setup_environment["GITHUB_EVENT_NAME"] == "push"  # the job's, otherwise
    assert commands.timeouts[-2] == 15 * 60
    assert set(commands.timeouts[:-2] + commands.timeouts[-1:]) == {None}
    assert check == [
        cli,
        "--server",
        SERVER,
        "check",
        "--project",
        str(project),
        "--python",
        sys.executable,
        "--tools",
        str(home / "tools"),
        "--go-tools",
        str(go_tools),
        "--go-modules",
        str(home / "go-setup" / "go" / "modules.json"),
        "--minutes",
        "15",
    ]
    assert check_environment is not None
    assert check_environment["PATH"] == f"{go_bin}:{job_path}"


def test_a_project_without_a_go_module(tmp_path: Path, given: Release) -> None:
    """Without a go.mod or a go.work in the project's directory itself, as in one
    holding only Go sources, or a module below it, nothing is downloaded or
    installed for Go, and no go is needed."""
    given = with_go(given, tmp_path)
    project = go_project(tmp_path, "module")
    (project / "go.mod").unlink()
    (project / "tools").mkdir()
    (project / "tools" / "go.mod").write_text("module example.com/tools\n")
    variables = environment(tmp_path, given, INVARITH_PROJECT=str(project))
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert not any(GO_TOOLS in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)
    assert "--go-tools" not in commands.run[-1][0]


@pytest.mark.parametrize(
    "change", ["two archives", "a short checksum", "a path", "another name"]
)
def test_a_release_s_go_tools_that_aren_t_whole(
    tmp_path: Path, given: Release, change: str
) -> None:
    given = with_go(given, tmp_path)
    named_path = given.action / "release" / "invarith.json"
    named = json.loads(named_path.read_text())
    sha = named["go_tools"][GO_TOOLS]
    named["go_tools"] = {
        "two archives": {GO_TOOLS: sha, "invarith-go-tools-0.7.0.tar.gz": sha},
        "a short checksum": {GO_TOOLS: sha[:10]},
        "a path": {f"x/{GO_TOOLS}": sha},
        "another name": {CSHARP_TOOLS: sha},
    }[change]
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(go_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert "needs the Go tools' archive, and its SHA-256, under go_tools" in said


@pytest.mark.parametrize(
    ("holds", "markers", "problem"),
    [
        (True, {}, "holds the Go runtime, but names no markers for it"),
        (False, {"go": GO_MARKERS}, "names markers for go, but holds no"),
    ],
    ids=["none for Go", "Go's without its runtime"],
)
def test_a_release_s_go_markers_that_can_t_be_used(
    tmp_path: Path,
    given: Release,
    holds: bool,
    markers: dict[str, object],
    problem: str,
) -> None:
    named_path = given.action / "release" / "invarith.json"
    if holds:
        given = with_go(given, tmp_path)
    named = json.loads(named_path.read_text())
    named["markers"] = markers
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(go_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert problem in said


def test_a_go_project_s_go_input(tmp_path: Path, given: Release) -> None:
    """The go input names the project's go, by a path, which comes first on the
    build's PATH and on the check's, through a link, so both build with it."""
    given = with_go(given, tmp_path)
    go = job_bin(tmp_path / "go-1.26", "go") / "go"
    variables = go_job(tmp_path, given, INVARITH_GO=str(go))
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    (_, setup_environment), (_, check_environment) = commands.run[-2:]
    assert setup_environment is not None
    assert check_environment is not None
    go_bin = tmp_path / "runner" / "invarith" / "go-bin"
    assert (go_bin / "go").readlink() == go
    assert setup_environment["PATH"].split(":")[0] == str(go_bin)
    assert check_environment["PATH"].split(":")[0] == str(go_bin)


def test_a_go_project_without_go(tmp_path: Path, given: Release) -> None:
    """With the go input at its default and no go found, the project's go.mod needn't
    mean its claims are bound in Go: a warning says so, the Go tools aren't
    downloaded or installed, and the check isn't given them. A go input the workflow
    sets must be found."""
    given = with_go(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = go_job(tmp_path, given, INVARITH_JOB_PATH=str(empty))
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert said.startswith(
        "::warning title=invarith::The project has a Go module or workspace, but go "
        "wasn't found, "
        "so invarith checks it without its Go tools, and each claim bound in Go is "
        "unknown. To check one, set up Go before the invarith step, such as with "
        "actions/setup-go, or set the go input to the project's go."
    )
    assert not any(GO_TOOLS in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)
    assert "--go-tools" not in commands.run[-1][0]
    variables["INVARITH_GO"] = "go1.26"
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 2
    assert "The project's go, the go input, is go1.26, but go1.26 wasn't found" in said


def test_a_go_project_without_go_or_python(tmp_path: Path, given: Release) -> None:
    given = with_go(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = go_job(
        tmp_path, given, INVARITH_JOB_PATH=str(empty), INVARITH_PYTHON="python"
    )
    network = Network(given)
    code, said = bootstrapped(variables, network, Commands())
    assert code == 2
    assert (
        "The project has a Go module or workspace, but go wasn't found, and no python "
        "was found "
        "either, so invarith has nothing to check it on. Set up Go before the "
        "invarith step, such as with actions/setup-go, or set the go input to the "
        "project's go." in said
    )
    assert network.calls == []


def test_a_go_project_needs_no_python(tmp_path: Path, given: Release) -> None:
    given = with_go(given, tmp_path)
    variables = go_job(tmp_path, given, INVARITH_PYTHON="python")
    commands = Commands()
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert (
        "::notice title=invarith::No python was found, so invarith checks this Go "
        in said
    )
    check = commands.run[-1][0]
    assert "--python" not in check
    assert "--go-tools" in check


def test_a_go_build_that_fails(tmp_path: Path, given: Release) -> None:
    """The step goes on without the modules' record, since a go.mod needn't mean the
    project's claims are bound in Go: the check is given the Go tools, so each claim
    bound in Go is unknown, saying why, and a warning says the build failed."""
    given = with_go(given, tmp_path)
    commands = Commands(exits={"setup": 1})
    code, said = bootstrapped(go_job(tmp_path, given), Network(given), commands)
    assert code == 0, said
    assert "::warning title=invarith::The project's Go build failed" in said
    check = commands.run[-1][0]
    assert "--go-tools" in check
    assert "--go-modules" not in check


def test_a_go_build_that_runs_past_its_time(tmp_path: Path, given: Release) -> None:
    given = with_go(given, tmp_path)
    commands = Commands(exits={"setup": bootstrap.TIMED_OUT})
    variables = go_job(tmp_path, given, INVARITH_MINUTES="3")
    code, said = bootstrapped(variables, Network(given), commands)
    assert code == 0, said
    assert commands.timeouts[-2] == 3 * 60
    assert (
        "::warning title=invarith::The project's Go build didn't finish within 3 "
        "minutes, the minutes input, so it was stopped." in said
    )
    assert "--go-modules" not in commands.run[-1][0]


def test_skip_languages_leaves_go_out(tmp_path: Path, given: Release) -> None:
    given = with_go(given, tmp_path)
    empty = job_bin(tmp_path / "empty")
    variables = go_job(
        tmp_path, given, INVARITH_JOB_PATH=str(empty), INVARITH_SKIP_LANGUAGES="go"
    )
    network, commands = Network(given), Commands()
    code, said = bootstrapped(variables, network, commands)
    assert code == 0, said
    assert said.startswith(
        "::notice title=invarith::The project has a Go module or workspace, but the "
        "skip-languages "
        "input leaves Go out, so invarith checks it without its Go runtime, and "
        "can't check a claim bound in Go.\n"
    )
    assert not any(GO_TOOLS in url for url, _ in network.calls)
    assert not any("setup" in command for command, _ in commands.run)


def test_a_go_tools_archive_that_can_t_be_unpacked(
    tmp_path: Path, given: Release
) -> None:
    given = with_go(given, tmp_path)
    archive = given.go[GO_TOOLS]
    entry = tarfile.TarInfo("harness.go.link")
    entry.type, entry.linkname = tarfile.SYMTYPE, "/etc/passwd"
    _with_member(archive, entry)
    named_path = given.action / "release" / "invarith.json"
    named = json.loads(named_path.read_text())
    named["go_tools"] = {GO_TOOLS: sha256(archive)}
    named_path.write_text(json.dumps(named))
    code, said = bootstrapped(go_job(tmp_path, given), Network(given), Commands())
    assert code == 2
    assert f"{GO_TOOLS} holds harness.go.link, which isn't a file" in said


# Answers that can't be read, over HTTP on this machine


class Unreadable(BaseHTTPRequestHandler):
    """Answers the client can't read in full, as the path asks: a body, or an error
    status's body, that closes the connection short of its Content-Length, or one
    that resets it there, or a status line that isn't HTTP."""

    def do_GET(self) -> None:
        if self.path == "/not-http":
            self.wfile.write(b"NOT HTTP\r\n\r\n")
            return
        self.send_response(503 if self.path == "/error-cut-short" else 200)
        self.send_header("Content-Length", "100")
        self.end_headers()
        self.wfile.write(b"0123456789")
        if self.path == "/reset":
            # Closing with a zero linger sends a reset, not the end of the stream.
            linger = struct.pack("ii", 1, 0)
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            self.connection.close()

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.mark.parametrize(
    "path",
    ["/cut-short", "/reset", "/not-http"],
    ids=["a body cut short", "a body reset", "not HTTP"],
)
def test_an_answer_that_can_t_be_read_stops_the_step(path: str) -> None:
    """As a server that can't be reached does, so the step exits with 2 and says why,
    rather than with 1, a failed claim's code, and a traceback. http.client raises
    the first and the last as its own exceptions, which aren't OSErrors, and the
    server was reached for each."""
    with (
        serving(Unreadable) as address,
        pytest.raises(bootstrap.Stop, match=r"127\.0\.0\.1's answer couldn't be read"),
    ):
        bootstrap.fetch(f"{address}{path}", {})


def test_an_error_status_whose_body_can_t_be_read() -> None:
    """Its status is given, with no body, so the caller says what the status means;
    and the answer is closed, not left to the garbage collector."""
    with (
        serving(Unreadable) as address,
        warnings.catch_warnings(record=True) as caught,
    ):
        warnings.simplefilter("always", ResourceWarning)
        answer = bootstrap.fetch(f"{address}/error-cut-short", {})
        gc.collect()
    assert (answer.status, answer.body) == (503, b"")
    assert not [w for w in caught if issubclass(w.category, ResourceWarning)]


@pytest.mark.parametrize(
    "url",
    [
        "files/runtime.whl?X-Goog-Signature=secret",
        "https://a..b/runtime.whl?X-Goog-Signature=secret",
        "https://invarith.example:port/runtime.whl?X-Goog-Signature=secret",
    ],
    ids=["no scheme", "a host IDNA can't encode", "a port that isn't a number"],
)
def test_an_address_that_isn_t_valid_stops_the_step(url: str) -> None:
    """Without asking anyone, and naming only the host, since the address can be a
    signed download link, which is never printed."""
    with pytest.raises(bootstrap.Stop, match="address isn't valid") as stopped:
        bootstrap.fetch(url, {})
    assert "secret" not in str(stopped.value)


# For real: uv, and a stand-in for the Run API on this machine


class Served(BaseHTTPRequestHandler):
    """GitHub's token service and invarith's server, over HTTP on this machine."""

    release: Release

    def do_GET(self) -> None:
        port = cast(tuple[str, int], self.server.server_address)[1]
        if self.path.startswith("/token?"):
            assert self.path.endswith("audience=https%3A%2F%2Finvarith.ai")
            self.answer(200, json.dumps({"value": OIDC}).encode())
        elif self.path == f"/v1/releases/{VERSION}":
            assert self.headers["Authorization"] == f"Bearer {OIDC}"
            files = [
                {
                    "name": name,
                    "sha256": sha256(path),
                    "size": path.stat().st_size,
                    "url": f"http://127.0.0.1:{port}/files/{name}",
                }
                for name, path in self.release.offered.items()
            ]
            self.answer(200, json.dumps({"version": VERSION, "files": files}).encode())
        elif self.path.startswith("/files/"):
            self.answer(
                200,
                self.release.offered[self.path.removeprefix("/files/")].read_bytes(),
            )
        else:
            self.answer(404, b"{}")

    def answer(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@contextmanager
def serving(handler: type[BaseHTTPRequestHandler]) -> Generator[str]:
    """A server on this machine, answering with `handler`, at the address it gives."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def served_release(given: Release) -> Generator[str]:
    """The stand-in for GitHub's token service and invarith's server, serving the
    release, at the address it gives."""
    with serving(type("Handler", (Served,), {"release": given})) as address:
        yield address


@pytest.fixture
def served(given: Release) -> Iterator[str]:
    with served_release(given) as address:
        yield address


# Set in CI, so a test that installs for real fails where what it needs is missing,
# rather than skip and pass with the install untested (.github/workflows/ci.yml).
REQUIRE_TOOLS = "INVARITH_TESTS_REQUIRE_TOOLS"


def required() -> bool:
    """Whether `REQUIRE_TOOLS` is `1`, as CI sets it."""
    return os.environ.get(REQUIRE_TOOLS) == "1"


def missing(reason: str) -> NoReturn:
    """Skip a test whose tools aren't on the PATH, or fail it where `REQUIRE_TOOLS`
    is set."""
    if required():
        pytest.fail(f"{reason}, and {REQUIRE_TOOLS} is set")
    pytest.skip(reason)


def pinned_uv() -> str:
    """The uv version bootstrap.sh pins, which every customer's job installs with."""
    script = (Path(bootstrap.__file__).resolve().parent / "bootstrap.sh").read_text()
    found = re.search(r"^UV_VERSION=(\S+)$", script, re.MULTILINE)
    assert found is not None
    return found[1]


def test_a_missing_tool_skips_a_test_unless_ci_requires_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(REQUIRE_TOOLS, raising=False)
    with pytest.raises(pytest.skip.Exception):
        missing("uv isn't on the PATH")
    monkeypatch.setenv(REQUIRE_TOOLS, "0")
    with pytest.raises(pytest.skip.Exception):
        missing("uv isn't on the PATH")
    monkeypatch.setenv(REQUIRE_TOOLS, "1")
    # A skip raised here would skip this test, not fail it, so any outcome is caught.
    with pytest.raises(BaseException, match="INVARITH_TESTS_REQUIRE_TOOLS") as raised:
        missing("uv isn't on the PATH")
    assert raised.type is pytest.fail.Exception


# The settings for reaching the network, which a real install passes on to uv.
PASSED_ON = {
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
}


def for_real(tmp_path: Path, given: Release, address: str) -> dict[str, str]:
    uv = shutil.which("uv")
    if uv is None:
        missing("uv isn't on the PATH")
    if required():
        # In CI, the tests install with the uv customers' jobs do, whatever
        # setup-uv's inputs do.
        said = subprocess.run(
            [uv, "--version"], capture_output=True, text=True, check=True
        ).stdout.split()
        if said[1:2] != [pinned_uv()]:
            pytest.fail(f"uv on the PATH is {' '.join(said)}, not {pinned_uv()}")
    return environment(
        tmp_path,
        given,
        ACTIONS_ID_TOKEN_REQUEST_URL=f"{address}/token?run=1",
        INVARITH_SERVER=address,
        INVARITH_JOB_PATH=os.environ["PATH"],
        PATH=os.environ["PATH"],
        UV=uv,
        FAKE_RECORD=str(tmp_path / "record.json"),
        FAKE_EXIT="1",
        HOME=os.environ.get("HOME", str(tmp_path)),
        # As a job's environment passes them on: where uv keeps its Pythons and its
        # cache, and how it reaches the network.
        **{
            name: value
            for name, value in os.environ.items()
            if name.startswith("UV_") or name in PASSED_ON
        },
    )


def test_the_tools_installed_and_checked(
    tmp_path: Path, given: Release, served: str
) -> None:
    """The packages downloaded and checked, installed beside the project's
    environment with their pinned packages, and the check run, whose exit code is
    the step's."""
    variables = for_real(tmp_path, given, served)
    out = io.StringIO()
    code = bootstrap.main(variables, out=out)
    assert code == 1, out.getvalue()
    home = tmp_path / "runner" / "invarith"
    recorded = json.loads((tmp_path / "record.json").read_text())
    assert recorded["argv"] == [
        "--server",
        served,
        "check",
        "--project",
        str(tmp_path),
        "--python",
        sys.executable,
        "--tools",
        str(home / "tools"),
        "--minutes",
        "15",
    ]
    assert recorded["path"] == variables["INVARITH_JOB_PATH"]
    assert {p.name for p in (home / "tools").iterdir()} >= {
        "invarith_runtime",
        "pinned_dep",
    }
    site = next((home / "cli" / "lib").glob("python*/site-packages"))
    assert (site / "pinned_dep").is_dir()
    assert (site / "invarith_core").is_dir()


@pytest.mark.parametrize("language", ["python", "typescript", "java", "csharp", "go"])
def test_a_second_run_in_the_job(tmp_path: Path, given: Release, language: str) -> None:
    """A job can run the action again, on the same runner, as one that checks two
    projects does: the second run installs over what the first left under
    $RUNNER_TEMP/invarith, each language's runtime or tools included, and runs the
    check too."""
    with_language = {
        "typescript": with_typescript,
        "java": with_java,
        "csharp": with_csharp,
        "go": with_go,
    }.get(language)
    if with_language is not None:
        given = with_language(given, tmp_path)
    with served_release(given) as address:
        if language == "typescript":
            variables = typescript_for_real(tmp_path, given, address)
        else:
            variables = for_real(tmp_path, given, address)
        if language == "java":
            variables["INVARITH_PROJECT"] = str(java_project(tmp_path, "gradle"))
            jdk = job_bin(tmp_path / "jdk", "java", "javac")
            variables["INVARITH_JAVA"] = str(jdk / "java")
        elif language == "csharp":
            variables["INVARITH_PROJECT"] = str(csharp_project(tmp_path, "project"))
            variables["INVARITH_DOTNET"] = str(
                job_bin(tmp_path / "sdk", "dotnet") / "dotnet"
            )
        elif language == "go":
            variables["INVARITH_PROJECT"] = str(go_project(tmp_path, "module"))
            variables["INVARITH_GO"] = str(job_bin(tmp_path / "sdk", "go") / "go")
        records: list[dict[str, Any]] = []
        for run in ("first", "second"):
            out = io.StringIO()
            code = bootstrap.main(variables, out=out)
            assert code == 1, f"the {run} run: {out.getvalue()}"
            assert "::warning" not in out.getvalue(), f"the {run} run"
            recorded = sorted(tmp_path.glob("record.json*"))
            records.append({p.name: json.loads(p.read_text()) for p in recorded})
            for path in recorded:
                path.unlink()
    # The second run's setup and check were run as the first's were.
    assert records[0] == records[1]


@pytest.mark.parametrize("language", ["csharp", "go"])
def test_a_second_run_leaves_nothing_of_the_first(
    tmp_path: Path, given: Release, language: str
) -> None:
    """What an earlier run in the job left of the Python runtime, and of the C# or Go
    tools, is removed before they're installed: uv would take the runtime as
    installed without checking its files or the interpreter, and unpacking an archive
    leaves the files an earlier release's held that this one doesn't."""
    if language == "csharp":
        given = with_csharp(given, tmp_path)
        variables = csharp_job(tmp_path, given)
    else:
        given = with_go(given, tmp_path)
        variables = go_job(tmp_path, given)
    home = tmp_path / "runner" / "invarith"
    left = [home / "tools" / "left.py", home / f"{language}-tools" / "left.txt"]
    for path in left:
        path.parent.mkdir(parents=True)
        path.write_text("an earlier run's\n")
    code, said = bootstrapped(variables, Network(given), Commands())
    assert code == 0, said
    assert [path for path in left if path.exists()] == []
    assert (home / f"{language}-tools").is_dir()


def test_a_pinned_package_with_another_hash_isn_t_installed(
    tmp_path: Path, given: Release, served: str
) -> None:
    """Nothing is installed but at the hash the release pins."""
    pins = given.action / "release" / "cli.txt"
    pins.write_text(
        "\n".join(
            line if "--hash" not in line else "    --hash=sha256:" + "0" * 64
            for line in pins.read_text().splitlines()
        )
        + "\n"
    )
    out = io.StringIO()
    code = bootstrap.main(for_real(tmp_path, given, served), out=out)
    assert code == 2
    assert "uv couldn't install the CLI's pinned packages" in out.getvalue()


def typescript_for_real(tmp_path: Path, given: Release, address: str) -> dict[str, str]:
    node, npm = shutil.which("node"), shutil.which("npm")
    if node is None or npm is None:
        missing("node and npm aren't on the PATH")
    variables = for_real(tmp_path, given, address)
    variables["INVARITH_PROJECT"] = str(typescript_project(tmp_path))
    return variables


def found_nowhere(name: str, *rest: object) -> None:
    """A stand-in for shutil.which on a PATH that has nothing."""


@pytest.mark.parametrize("helper", ["for_real", "typescript_for_real"])
def test_a_real_install_s_test_fails_without_its_tools_where_ci_requires_them(
    tmp_path: Path, given: Release, monkeypatch: pytest.MonkeyPatch, helper: str
) -> None:
    """Without uv, or node and npm, on the PATH, the helpers every real install's
    test goes through skip it, and fail it where CI sets `REQUIRE_TOOLS`."""
    set_up = {"for_real": for_real, "typescript_for_real": typescript_for_real}[helper]
    monkeypatch.setattr(shutil, "which", found_nowhere)
    monkeypatch.delenv(REQUIRE_TOOLS, raising=False)
    with pytest.raises(pytest.skip.Exception):
        set_up(tmp_path, given, "http://127.0.0.1:1")
    monkeypatch.setenv(REQUIRE_TOOLS, "1")
    # A skip raised here would skip this test, not fail it, so any outcome is caught.
    with pytest.raises(BaseException, match="on the PATH") as raised:
        set_up(tmp_path, given, "http://127.0.0.1:1")
    assert raised.type is pytest.fail.Exception


def test_a_real_install_runs_on_bootstrap_sh_s_uv_where_ci_requires_it(
    tmp_path: Path, given: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where CI sets `REQUIRE_TOOLS`, a uv other than the one bootstrap.sh pins
    fails the test, whatever installed it."""
    other = tmp_path / "bin" / "uv"
    other.parent.mkdir()
    other.write_text("#!/bin/sh\necho 'uv 99.0.0 (abc 2099-01-01)'\n")
    other.chmod(0o755)

    def found_there(name: str, *rest: object) -> str:
        return str(other)

    monkeypatch.setattr(shutil, "which", found_there)
    monkeypatch.setenv(REQUIRE_TOOLS, "1")
    with pytest.raises(pytest.fail.Exception, match=r"uv 99\.0\.0 .*, not "):
        for_real(tmp_path, given, "http://127.0.0.1:1")
    monkeypatch.delenv(REQUIRE_TOOLS)
    assert for_real(tmp_path, given, "http://127.0.0.1:1")["UV"] == str(other)


# bootstrap.py, stood in for: it records the Python it runs on, and whether it was
# given the job's bearer for OIDC tokens.
STAND_IN_BOOTSTRAP = """import json, os, sys
with open(os.path.join(os.environ["RUNNER_TEMP"], "ran.json"), "w") as f:
    json.dump({
        "executable": sys.executable,
        "venv": sys.prefix != sys.base_prefix,
        "bearer": os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN"),
    }, f)
"""


def test_bootstrap_sh_never_runs_the_project_s_python(
    tmp_path: Path, given: Release
) -> None:
    """With the real uv, beside a project whose .venv is on Python 3.15, built on the
    very Python uv installs for the step, bootstrap.py runs on uv's Python, not the
    .venv's, and nothing runs the .venv's interpreter, so nothing its site-packages
    run at startup, such as a dependency's .pth file, runs in the step. Asked only
    for 3.15, uv would take the .venv, even with `--managed-python`. Nor does a
    UV_PYTHON_PREFERENCE, which uv refuses beside `--managed-python`, stop the step,
    or the job's PYTHONPATH put a module of the checkout's before the standard
    library's. 3.15 is installed in the step's own directory of Pythons, under
    tmp_path, before the step runs, as a second run in a job finds it, with its
    download kept in uv's cache for the next run; nothing is written in uv's own
    directory of Pythons, whose links to each release an install rewrites."""
    uv = for_real(tmp_path, given, "http://127.0.0.1:1")["UV"]
    cache = subprocess.run(
        [uv, "cache", "dir"], capture_output=True, text=True, check=True
    ).stdout.strip()
    pythons = tmp_path / "runner" / "invarith" / "python"
    own = {
        **{k: v for k, v in os.environ.items() if k != "UV_PYTHON_PREFERENCE"},
        "UV_PYTHON_INSTALL_DIR": str(pythons),
        "UV_PYTHON_CACHE_DIR": str(Path(cache) / "python-downloads"),
    }
    subprocess.run(
        [uv, "python", "install", "--no-config", "--no-bin", "--no-progress", "3.15"],
        env=own,
        check=True,
    )
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run(
        [
            uv,
            "venv",
            "--no-config",
            "--quiet",
            "--managed-python",
            "--python",
            "3.15",
            str(checkout / ".venv"),
        ],
        env=own,
        check=True,
    )
    probe = tmp_path / "probe.txt"
    (
        checkout / ".venv" / "lib" / "python3.15" / "site-packages" / "probe.pth"
    ).write_text(
        f"import os; open({str(probe)!r}, 'a').write("
        "os.environ.get('ACTIONS_ID_TOKEN_REQUEST_TOKEN', '-') + '\\n')\n"
    )
    action = tmp_path / "stand-in-action"
    action.mkdir()
    shutil.copy2(Path(bootstrap.__file__).parent / "bootstrap.sh", action)
    (action / "bootstrap.py").write_text(STAND_IN_BOOTSTRAP)
    # A module of the checkout's that the job's PYTHONPATH would put before the
    # standard library's.
    shadow = checkout / "json.py"
    shadow.write_text(f"open({str(tmp_path / 'shadowed')!r}, 'w').close()\n")
    inherited = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("UV_") and name != "VIRTUAL_ENV"
    }
    runner = bootstrap_sh(
        tmp_path,
        uv,
        action,
        {
            **inherited,
            "ACTIONS_ID_TOKEN_REQUEST_URL": TOKEN_URL,
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": JOB_BEARER,
            "UV_PYTHON_PREFERENCE": "only-system",
            "PYTHONPATH": str(checkout),
        },
        cwd=checkout,
    )
    ran = json.loads((runner / "ran.json").read_text())
    assert ran["venv"] is False
    assert Path(ran["executable"]).resolve().is_relative_to(pythons.resolve())
    assert ran["bearer"] == JOB_BEARER
    assert not probe.exists()
    assert not (tmp_path / "shadowed").exists()


def test_the_typescript_runtime_installed_and_checked(
    tmp_path: Path, given: Release
) -> None:
    """npm installs the pinned package from the lockfile, running none of its install
    scripts, and reading none of the job's npm configuration, the runtime is
    unpacked beside it, where Node.js imports it from, and the check is given
    both."""
    given = with_typescript(given, tmp_path)
    npmrc = tmp_path / "job.npmrc"
    npmrc.write_text("dry-run=true\n")
    with served_release(given) as address:
        variables = typescript_for_real(tmp_path, given, address)
        # The job's npm configuration, which would install nothing, isn't read.
        variables |= {"NPM_CONFIG_USERCONFIG": str(npmrc), "npm_config_dry_run": "true"}
        out = io.StringIO()
        code = bootstrap.main(variables, out=out)
    assert code == 1, out.getvalue()
    tools = tmp_path / "runner" / "invarith" / "typescript"
    recorded = json.loads((tmp_path / "record.json").read_text())
    node = shutil.which("node")
    assert recorded["argv"][-6:] == [
        "--node",
        node,
        "--typescript-tools",
        str(tools),
        "--minutes",
        "15",
    ]
    assert (tools / "node_modules" / "pinned-npm-dep" / "index.js").is_file()
    assert not list(tools.rglob("install-script-ran"))
    imported = subprocess.run(
        [
            str(node),
            "--input-type=module",
            "--eval",
            'import { VERSION } from "@invarith/runtime"; console.log(VERSION);',
        ],
        cwd=tools,
        capture_output=True,
        text=True,
        check=True,
    )
    assert imported.stdout.strip() == VERSION


def test_a_pinned_npm_package_with_another_integrity_isn_t_installed(
    tmp_path: Path, given: Release
) -> None:
    given = with_typescript(given, tmp_path)
    lock_path = given.action / "release" / "typescript-runtime-lock.json"
    lock = json.loads(lock_path.read_text())
    lock["packages"]["node_modules/pinned-npm-dep"]["integrity"] = (
        "sha512-" + base64.b64encode(b"0" * 64).decode()
    )
    lock_path.write_text(json.dumps(lock))
    with served_release(given) as address:
        out = io.StringIO()
        code = bootstrap.main(typescript_for_real(tmp_path, given, address), out=out)
    assert code == 2
    assert "npm couldn't install the TypeScript runtime's pinned packages" in (
        out.getvalue()
    )


@pytest.mark.parametrize(
    ("language", "build"),
    [("java", "gradle"), ("kotlin", "maven")],
)
def test_the_java_tools_installed_and_checked(
    tmp_path: Path, given: Release, language: str, build: str
) -> None:
    """For a small Java project, the jars downloaded from the stand-in for the Run API
    and checked, installed beside the project's environment, then the CLI's setup run
    in place, without the job's means of asking for OIDC tokens, and the check run
    with the classpath it recorded. So for a small Kotlin project, whose Kotlin the
    Java tools read, built with Maven where the Java one is built with Gradle. Which
    language and build the project has changes none of it, as test_a_java_project
    shows for each."""
    given = with_java(given, tmp_path)
    made = kotlin_project if language == "kotlin" else java_project
    with served_release(given) as address:
        variables = for_real(tmp_path, given, address)
        project = made(tmp_path, build)
        jdk = job_bin(tmp_path / "jdk", "java", "javac")
        variables["INVARITH_PROJECT"] = str(project)
        variables["INVARITH_JAVA"] = str(jdk / "java")
        out = io.StringIO()
        code = bootstrap.main(variables, out=out)
    assert code == 1, out.getvalue()
    home = tmp_path / "runner" / "invarith"
    java_tools = home / "java-tools"
    assert (java_tools / "runtime.jar").read_bytes() == (
        given.java[RUNTIME_JAR].read_bytes()
    )
    assert (java_tools / "maven-extension.jar").read_bytes() == (
        given.java[MAVEN_EXTENSION_JAR].read_bytes()
    )
    setup = json.loads((tmp_path / "record.json.setup").read_text())
    assert setup["argv"] == [
        "setup",
        "--language",
        "java",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(home / "java-setup"),
        "--java-tools",
        str(java_tools),
    ]
    assert setup["path"] == variables["INVARITH_JOB_PATH"]
    assert setup["token"] is False
    check = json.loads((tmp_path / "record.json").read_text())
    assert check["argv"][check["argv"].index("--java") :] == [
        "--java",
        str(jdk / "java"),
        "--java-tools",
        str(java_tools),
        "--java-classpath",
        str(home / "java-setup" / "java" / "classpath.json"),
        "--minutes",
        "15",
    ]
    assert check["token"] is True  # the check starts the run with it


def test_the_csharp_tools_installed_and_checked(tmp_path: Path, given: Release) -> None:
    """For a small C# project, the archive downloaded from the stand-in for the Run API
    and checked, unpacked beside the project's environment, then the CLI's setup run
    in place, without the job's means of asking for OIDC tokens, and the check run
    with the record it wrote."""
    given = with_csharp(given, tmp_path)
    with served_release(given) as address:
        variables = for_real(tmp_path, given, address)
        project = csharp_project(tmp_path, "project")
        dotnet = job_bin(tmp_path / "sdk", "dotnet") / "dotnet"
        variables["INVARITH_PROJECT"] = str(project)
        variables["INVARITH_DOTNET"] = str(dotnet)
        out = io.StringIO()
        code = bootstrap.main(variables, out=out)
    assert code == 1, out.getvalue()
    home = tmp_path / "runner" / "invarith"
    csharp_tools = home / "csharp-tools"
    for name, content in CSHARP_FILES.items():
        assert (csharp_tools / name).read_text() == content
    setup = json.loads((tmp_path / "record.json.setup").read_text())
    assert setup["argv"] == [
        "setup",
        "--language",
        "csharp",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(home / "csharp-setup"),
    ]
    assert setup["path"] == f"{dotnet.parent}:{variables['INVARITH_JOB_PATH']}"
    assert setup["token"] is False
    check = json.loads((tmp_path / "record.json").read_text())
    assert check["argv"][check["argv"].index("--dotnet") :] == [
        "--dotnet",
        str(dotnet),
        "--csharp-tools",
        str(csharp_tools),
        "--csharp-build",
        str(home / "csharp-setup" / "csharp" / "build.json"),
        "--minutes",
        "15",
    ]
    assert check["token"] is True  # the check starts the run with it


def test_the_go_tools_installed_and_checked(tmp_path: Path, given: Release) -> None:
    """For a small Go module, the archive downloaded from the stand-in for the Run API
    and checked, unpacked beside the project's environment, then the CLI's setup run
    in place, without the job's means of asking for OIDC tokens, and the check run
    with the record it wrote, both with the project's go first on the PATH."""
    given = with_go(given, tmp_path)
    with served_release(given) as address:
        variables = for_real(tmp_path, given, address)
        project = go_project(tmp_path, "module")
        go = job_bin(tmp_path / "sdk", "go") / "go"
        variables["INVARITH_PROJECT"] = str(project)
        variables["INVARITH_GO"] = str(go)
        out = io.StringIO()
        code = bootstrap.main(variables, out=out)
    assert code == 1, out.getvalue()
    home = tmp_path / "runner" / "invarith"
    go_tools = home / "go-tools"
    for name, content in GO_FILES.items():
        assert (go_tools / name).read_text() == content
    setup = json.loads((tmp_path / "record.json.setup").read_text())
    assert setup["argv"] == [
        "setup",
        "--language",
        "go",
        "--in-place",
        "--project",
        str(project),
        "--into",
        str(home / "go-setup"),
        "--go-tools",
        str(go_tools),
    ]
    go_bin = home / "go-bin"
    assert setup["path"] == f"{go_bin}:{variables['INVARITH_JOB_PATH']}"
    assert setup["token"] is False
    check = json.loads((tmp_path / "record.json").read_text())
    assert check["argv"][check["argv"].index("--go-tools") :] == [
        "--go-tools",
        str(go_tools),
        "--go-modules",
        str(home / "go-setup" / "go" / "modules.json"),
        "--minutes",
        "15",
    ]
    assert check["path"] == f"{go_bin}:{variables['INVARITH_JOB_PATH']}"
    assert check["token"] is True  # the check starts the run with it


def test_the_audience() -> None:
    """The Run API accepts the job's token for this audience only."""
    assert AUDIENCE == "https://invarith.ai"
