"""The workflows run what customers' jobs run."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def workflows() -> list[Path]:
    """Every workflow GitHub runs: a .yml or .yaml file in .github/workflows."""
    return sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])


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
