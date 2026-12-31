"""The workflows run what customers' jobs run."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from release_notes import notes

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
# git with none of the machine's settings, and an identity to commit as.
ISOLATED = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
}


def workflows() -> list[Path]:
    """Every workflow GitHub runs: a .yml or .yaml file in .github/workflows."""
    return sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])


def jobs(text: str) -> dict[str, str]:
    """Each of a workflow's jobs, by its ID, as written, to the next job's ID."""
    after = text[text.index("\njobs:\n") + len("\njobs:\n") :]
    parts = re.split(r"^  ([\w-]+):\n", after, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def setup_uv_versions(text: str) -> list[str | None]:
    """The uv version each setup-uv step names, None for a step that names none:
    the step runs from its `uses:` to the next step or job."""
    found: list[str | None] = []
    for step in re.finditer(r"uses:\s*['\"]?astral-sh/setup-uv@", text, re.IGNORECASE):
        line_end = text.find("\n", step.end())
        rest = text[line_end + 1 :] if line_end >= 0 else ""
        end = re.search(r"^[ \t]*- |^\S", rest, re.MULTILINE)
        body = rest[: end.start()] if end else rest
        named = re.search(r"^\s+version:\s*['\"]?([^'\"\s#]+)", body, re.MULTILINE)
        found.append(named[1] if named else None)
    return found


def test_setup_uv_versions_are_read_from_each_step() -> None:
    text = """
    steps:
      - name: uv
        uses: "Astral-sh/setup-uv@abc" # v10
        with:
          enable-cache: true
          version: 0.13.7
      - uses: astral-sh/setup-uv@abc
      - run: echo
        with:
          version: "9.9.9"
"""
    assert setup_uv_versions(text) == ["0.13.7", None]


def test_each_workflow_installs_the_uv_bootstrap_sh_pins() -> None:
    """bootstrap.sh installs with the uv it pins in every customer's job, so the
    workflows that run the tests and the release do too, and a later uv that
    behaves otherwise fails CI rather than customers' jobs. pyproject.toml's
    required-version is no older, so a developer's uv is never older than CI's."""
    pinned = re.search(r"^UV_VERSION=(\S+)$", (ROOT / "bootstrap.sh").read_text(), re.M)
    assert pinned is not None
    found = {path.name: setup_uv_versions(path.read_text()) for path in workflows()}
    assert found["ci.yml"], "ci.yml sets up uv"
    assert {v for versions in found.values() for v in versions} == {pinned[1]}, found
    assert (
        f'required-version = ">={pinned[1]}"' in (ROOT / "pyproject.toml").read_text()
    )


def test_ci_fails_a_real_install_s_test_whose_tools_are_missing() -> None:
    """CI's pytest step sets the variable under which a test that installs for real
    fails, rather than skips, where uv, node or npm is missing
    (tests/test_bootstrap.py, `missing`)."""
    ci = (WORKFLOWS / "ci.yml").read_text()
    assert re.search(
        r"- run: uv run pytest -q\n\s+env:\n\s+INVARITH_TESTS_REQUIRE_TOOLS: \"1\"\n",
        ci,
    )


def test_the_release_runs_once_ci_has_passed_on_a_push_to_main() -> None:
    """The release workflow runs after CI, not beside it, on a push's run that
    passed, or by hand from main, so it never tags a commit CI hasn't passed."""
    release = (WORKFLOWS / "release.yml").read_text()
    ci_name = re.search(r"^name: (.+)$", (WORKFLOWS / "ci.yml").read_text(), re.M)
    assert ci_name is not None
    assert re.search(
        r"^on:\n  workflow_run:\n    workflows: \[" + re.escape(ci_name[1]) + r"\]\n"
        r"    types: \[completed\]\n    branches: \[main\]\n  workflow_dispatch:\n",
        release,
        re.M,
    )
    assert "\n  push:" not in release
    assert "github.event.workflow_run.conclusion == 'success'" in release
    assert "github.event.workflow_run.event == 'push'" in release
    assert (
        "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
        in release
    )


def test_the_release_reads_the_release_s_commit_with_main_s_script() -> None:
    """It checks out main's newest commit, whose release_notes.py is the workflow's,
    with all its history, and reads the release's commit's release/ with it, so an
    older commit's script, which may lack a command, never runs."""
    release = (WORKFLOWS / "release.yml").read_text()
    checkout = re.search(
        r"uses: actions/checkout@\S+.*\n(\s+with:\n(?:\s{10}.*\n)+)", release
    )
    assert checkout is not None
    assert "fetch-depth: 0" in checkout[1]
    assert "ref:" not in checkout[1]
    assert 'release_notes.py commit "$CHECKED"' in release
    assert 'git archive "$commit" release | tar -x -C "$RUNNER_TEMP/at"' in release
    assert 'release_notes.py unreleased --release "$RELEASE"' in release
    assert 'release_notes.py notes --release "$RELEASE"' in release
    assert "git checkout" not in release


def test_the_release_tags_the_commit_that_names_it_once_ci_passed_on_it() -> None:
    """It tags the commit that last changed release/invarith.json, not a later
    push's, only where a CI run of a push passed on that commit, waits where one is
    still running."""
    release = (WORKFLOWS / "release.yml").read_text()
    assert (
        "actions/workflows/ci.yml/runs?head_sha=$COMMIT&event=push&per_page=100"
        in release
    )
    assert "release_notes.py ci-state" in release
    assert "if: needs.find.outputs.passed == 'true'" in jobs(release)["release"]
    assert "passed: ${{ steps.ci.outputs.passed }}" in jobs(release)["find"]
    assert "COMMIT: ${{ needs.find.outputs.commit }}" in jobs(release)["release"]
    assert "GITHUB_SHA" not in release


def test_only_the_release_job_can_read_the_key() -> None:
    """The deploy key that creates release tags is a secret of the environment
    `release`, which only main's runs can use. One job of one workflow names it, and
    runs nothing but GitHub's own checkout and its own steps, so no other action or
    script runs where the key is. The job that runs the repository's script has a
    token that writes nothing."""
    named = {
        (path.name, name)
        for path in workflows()
        for name, job in jobs(path.read_text()).items()
        if "secrets." in job or re.search(r"^    environment:", job, re.M)
    }
    assert named == {("release.yml", "release")}
    found = jobs((WORKFLOWS / "release.yml").read_text())
    assert set(found) == {"find", "release"}
    release = found["release"]
    assert "    environment:\n      name: release\n" in release
    assert "ssh-key: ${{ secrets.RELEASE_TAG_KEY }}" in release
    assert re.findall(r"uses: (\S+)@", release) == ["actions/checkout"]
    assert ".py" not in release
    assert "uv " not in release
    permissions = re.search(
        r"^    permissions:\n((?:      .*\n)+)", found["find"], re.M
    )
    assert permissions is not None
    assert "write" not in permissions[1]


def test_the_release_job_is_given_what_the_first_one_found() -> None:
    """Each value the release job tags and publishes is the output it's named after,
    and each output comes from the step that finds it. Without one, the job would
    tag `v`, or publish a release with no notes."""
    found = jobs((WORKFLOWS / "release.yml").read_text())
    outputs = re.search(r"^    outputs:\n((?:      .*\n)+)", found["find"], re.M)
    assert outputs is not None
    assert outputs[1].splitlines() == [
        "      commit: ${{ steps.commit.outputs.commit }}",
        "      version: ${{ steps.version.outputs.version }}",
        "      passed: ${{ steps.ci.outputs.passed }}",
        "      notes: ${{ steps.notes.outputs.notes }}",
    ]
    given = re.findall(
        r"^ +([\w-]+): \$\{\{ (needs\..*|secrets\..*) \}\}$", found["release"], re.M
    )
    assert given == [
        ("COMMIT", "needs.find.outputs.commit"),
        ("VERSION", "needs.find.outputs.version"),
        ("HELD", "secrets.RELEASE_TAG_KEY != ''"),
        ("ref", "needs.find.outputs.commit"),
        ("ssh-key", "secrets.RELEASE_TAG_KEY"),
        ("NOTES", "needs.find.outputs.notes"),
    ]
    # No deployment is recorded, which would say the action was deployed.
    assert "      name: release\n      deployment: false\n" in found["release"]


def git(at: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=at, env=ISOLATED, check=True, capture_output=True
    ).stdout.decode()


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A clone with two commits, of a bare repository, its origin."""
    git(tmp_path, "init", "--quiet", "--bare", "origin")
    git(tmp_path, "clone", "--quiet", "origin", "checkout")
    at = tmp_path / "checkout"
    for message in ("release", "later"):
        git(at, "commit", "--quiet", "--allow-empty", "-m", message)
    git(at, "push", "--quiet", "origin", "HEAD:refs/heads/main")
    return at


def run_step(name: str, at: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Runs a step of the release workflow as GitHub does, with bash -e."""
    release = (WORKFLOWS / "release.yml").read_text()
    named = re.search(rf"^      (?:- |  )name: {re.escape(name)}\n", release, re.M)
    assert named is not None
    step = release[named.end() :]
    written = re.search(
        r"^        run: (?:\|\n((?:          .*\n)+)|(.+)\n)", step, re.M
    )
    assert written is not None
    return subprocess.run(
        ["bash", "-e", "-c", written[1] or written[2]],
        cwd=at,
        env={**ISOLATED, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_release_run_again_goes_on_where_it_stopped(checkout: Path) -> None:
    """The tag is pushed before the GitHub release is made, so a run may stop between
    the two. Run again, the push finds the tag at the commit and changes nothing,
    and the release is made. A tag at another commit stops it."""
    commit = git(checkout, "rev-parse", "HEAD~1").strip()
    listed = ""
    for _ in range(2):
        pushed = run_step("Tags the release", checkout, COMMIT=commit, VERSION="0.6.0")
        assert pushed.returncode == 0, pushed.stderr
        listed = git(checkout, "ls-remote", "origin", "refs/tags/*")
        assert listed == f"{commit}\trefs/tags/v0.6.0\n"
    later = git(checkout, "rev-parse", "HEAD").strip()
    refused = run_step("Tags the release", checkout, COMMIT=later, VERSION="0.6.0")
    assert refused.returncode != 0
    assert "already exists" in refused.stderr
    assert git(checkout, "ls-remote", "origin", "refs/tags/*") == listed


def commands(tmp_path: Path, **scripts: str) -> str:
    """A PATH whose first directory holds a shell script for each command given."""
    directory = tmp_path / "bin"
    directory.mkdir()
    for name, script in scripts.items():
        (directory / name).write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        (directory / name).chmod(0o755)
    return f"{directory}{os.pathsep}{os.environ['PATH']}"


@pytest.mark.parametrize(
    ("version", "latest"), [("0.9.0", "false"), ("0.10.0", "true"), ("0.11.0", "true")]
)
def test_the_github_release_has_the_notes_and_needs_the_tag(
    checkout: Path, tmp_path: Path, version: str, latest: str
) -> None:
    """The notes come through as they were written, whatever a shell would make of
    them, and gh makes the release only where its tag is there. It's Latest only where
    no newer version is tagged, whether or not the checkout has this one's tag yet:
    CI's runs on two releases can finish out of order. A tag that isn't a release's,
    such as a prerelease's, doesn't count."""
    for tag in ("v0.9.0", "v0.10.0", "v0.12.0-rc1", "x/v9.9.9", "other"):
        git(checkout, "tag", tag)
    text = "invarith/action\n\n| `a` | $HOME `id` \\n %s |"
    made = run_step(
        "Makes its GitHub release",
        checkout,
        PATH=commands(tmp_path, gh='printf "%s\\n" "$@" > "$RUNNER_TEMP/given"'),
        RUNNER_TEMP=str(tmp_path),
        VERSION=version,
        NOTES=text,
    )
    assert made.returncode == 0, made.stderr
    given = (tmp_path / "given").read_text().splitlines()
    assert given[:4] == ["release", "create", f"v{version}", "--verify-tag"]
    assert [value for value in given if "latest" in value] == [f"--latest={latest}"]
    assert (tmp_path / "notes.md").read_text() == text + "\n"


# The workflow's `uv run --no-project --python 3.15`, with this Python instead.
UV = f'shift 4; exec "{sys.executable}" "$@"'


@pytest.mark.parametrize(
    ("released", "output"),
    [("v0.5.0", "version=0.6.0\n"), ("v0.5.0\nv0.6.0", "")],
    ids=["not released", "released"],
)
def test_a_version_is_released_by_its_github_release(
    tmp_path: Path, released: str, output: str
) -> None:
    """The first job finds a version to release only where GitHub lists no release of
    it. A draft isn't one."""
    (tmp_path / "release").mkdir()
    (tmp_path / "release" / "invarith.json").write_text('{"version": "0.6.0"}')
    (tmp_path / "output").touch()
    found = run_step(
        "Finds the version release/ names, if it isn't released yet",
        ROOT,
        PATH=commands(tmp_path, uv=UV, gh=f"echo '{released}'"),
        RUNNER_TEMP=str(tmp_path),
        GITHUB_REPOSITORY="invarith/action",
        GITHUB_OUTPUT=str(tmp_path / "output"),
        RELEASE=str(tmp_path / "release"),
    )
    assert found.returncode == 0, found.stderr
    assert (tmp_path / "output").read_text() == output
    workflow = (WORKFLOWS / "release.yml").read_text()
    assert "--jq '.[] | select(.draft | not) | .tag_name'" in workflow


def test_the_release_stops_where_its_releases_can_t_be_listed(tmp_path: Path) -> None:
    """A listing that fails isn't taken for one with no release."""
    failed = run_step(
        "Finds the version release/ names, if it isn't released yet",
        ROOT,
        PATH=commands(tmp_path, uv=UV, gh="exit 1"),
        RUNNER_TEMP=str(tmp_path),
        GITHUB_REPOSITORY="invarith/action",
        GITHUB_OUTPUT=str(tmp_path / "output"),
        RELEASE=str(ROOT / "release"),
    )
    assert failed.returncode == 1
    assert not (tmp_path / "output").exists()


def test_the_notes_reach_the_release_job_whole(tmp_path: Path) -> None:
    """They're an output of many lines, between two lines of a delimiter the notes
    can't hold, as GitHub reads one."""
    written = run_step(
        "Writes the release's notes",
        ROOT,
        PATH=commands(tmp_path, uv=UV),
        RUNNER_TEMP=str(tmp_path),
        GITHUB_OUTPUT=str(tmp_path / "output"),
        RELEASE=str(ROOT / "release"),
    )
    assert written.returncode == 0, written.stderr
    first, rest = (tmp_path / "output").read_text().split("\n", 1)
    end = first.removeprefix("notes<<")
    assert re.fullmatch(r"end-[0-9a-f]{32}", end)
    assert rest == f"{notes(ROOT / 'release')}{end}\n"


def test_the_release_stops_without_its_key(checkout: Path) -> None:
    """Without the key, git would push with the workflow's own token, which the
    ruleset refuses in words that don't mention the key."""
    name = "Checks the environment holds the key"
    assert run_step(name, checkout, HELD="true").returncode == 0
    missing = run_step(name, checkout, HELD="false")
    assert missing.returncode == 1
    assert "RELEASE_TAG_KEY" in missing.stdout


def test_no_release_run_is_cancelled_while_it_waits() -> None:
    """With queue: max, a run waits its turn rather than be cancelled by the next,
    so no release is left out for another's run."""
    release = (WORKFLOWS / "release.yml").read_text()
    assert re.search(
        r"^concurrency:\n  group: release\n  cancel-in-progress: false\n  queue: max\n",
        release,
        re.M,
    )


def test_each_push_to_main_has_a_ci_run_of_its_own() -> None:
    """No push's CI run is cancelled while it waits for another's, so the commit a
    release names gets one."""
    ci = (WORKFLOWS / "ci.yml").read_text()
    assert (
        "group: ${{ github.workflow }}-${{ github.event_name == 'push' && github.sha "
        "|| github.ref }}"
    ) in ci
