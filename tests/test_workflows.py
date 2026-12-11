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
