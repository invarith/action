"""The workflows run what customers' jobs run."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def test_each_workflow_installs_the_uv_bootstrap_sh_pins() -> None:
    """bootstrap.sh installs with the uv it pins in every customer's job, so the
    workflows that run the tests and the release do too, and a later uv that
    behaves otherwise fails CI rather than customers' jobs."""
    pinned = re.search(r"^UV_VERSION=(\S+)$", (ROOT / "bootstrap.sh").read_text(), re.M)
    assert pinned is not None
    found: dict[str, list[str]] = {}
    for workflow in sorted(WORKFLOWS.glob("*.yml")):
        text = workflow.read_text()
        uses = text.count("uses: astral-sh/setup-uv@")
        versions = re.findall(
            r"uses: astral-sh/setup-uv@\S+.*\n\s+with:\n\s+version: \"([^\"]+)\"",
            text,
        )
        assert len(versions) == uses, f"{workflow.name}: a setup-uv without a version"
        found[workflow.name] = versions
    assert found["ci.yml"], "ci.yml sets up uv"
    assert {v for versions in found.values() for v in versions} == {pinned[1]}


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
    passed, at the commit CI checked, so it never tags a commit CI hasn't passed."""
    release = (WORKFLOWS / "release.yml").read_text()
    ci_name = re.search(r"^name: (.+)$", (WORKFLOWS / "ci.yml").read_text(), re.M)
    assert ci_name is not None
    assert re.search(
        r"^on:\n  workflow_run:\n    workflows: \[" + re.escape(ci_name[1]) + r"\]\n"
        r"    types: \[completed\]\n    branches: \[main\]\n\n",
        release,
        re.M,
    )
    assert "\n  push:" not in release
    assert "github.event.workflow_run.conclusion == 'success'" in release
    assert "github.event.workflow_run.event == 'push'" in release
    assert "ref: ${{ github.event.workflow_run.head_sha }}" in release


def test_the_release_tags_the_commit_that_names_it_once_ci_passed_on_it() -> None:
    """It tags the commit that last changed release/invarith.json, not a later
    push's, and only where a CI run of a push passed on that commit."""
    release = (WORKFLOWS / "release.yml").read_text()
    assert "release_notes.py commit" in release
    assert 'git checkout --quiet --detach "$commit"' in release
    assert (
        "actions/workflows/ci.yml/runs?head_sha=$COMMIT&event=push&status=success"
        in release
    )
    assert '--target "$COMMIT"' in release
    assert "GITHUB_SHA" not in release


def test_each_push_to_main_has_a_ci_run_of_its_own() -> None:
    """No push's CI run is cancelled while it waits for another's, so the commit a
    release names gets one."""
    ci = (WORKFLOWS / "ci.yml").read_text()
    assert (
        "group: ${{ github.workflow }}-${{ github.event_name == 'push' && github.sha "
        "|| github.ref }}"
    ) in ci
