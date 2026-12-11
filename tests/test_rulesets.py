"""The rulesets in .github/rulesets protect what they say they do."""

import json
from pathlib import Path
from typing import Any

RULESETS = Path(__file__).resolve().parent.parent / ".github" / "rulesets"


def ruleset(name: str) -> dict[str, Any]:
    return json.loads((RULESETS / name).read_text(encoding="utf-8"))


def test_the_release_tags_can_t_be_moved_or_deleted() -> None:
    """Customers pin the action to a release tag, so no one can update or delete
    one, while the release workflow can still create each new tag."""
    tags = ruleset("action-tags.json")
    assert tags["target"] == "tag"
    assert tags["enforcement"] == "active"
    assert tags["bypass_actors"] == []
    assert tags["conditions"]["ref_name"]["include"] == ["refs/tags/v*"]
    assert tags["conditions"]["ref_name"]["exclude"] == []
    kinds = {rule["type"] for rule in tags["rules"]}
    assert kinds == {"update", "deletion"}


def test_main_takes_only_what_passed_ci() -> None:
    main = ruleset("action-main.json")
    assert main["target"] == "branch"
    assert main["enforcement"] == "active"
    assert main["bypass_actors"] == []
    assert main["conditions"]["ref_name"]["include"] == ["~DEFAULT_BRANCH"]
    assert main["conditions"]["ref_name"]["exclude"] == []
    (checks,) = [r for r in main["rules"] if r["type"] == "required_status_checks"]
    # From GitHub Actions only (its app ID), so a commit status of the same name
    # posted through the statuses API doesn't count.
    required = checks["parameters"]["required_status_checks"]
    assert required == [{"context": "All jobs passed", "integration_id": 15368}]
