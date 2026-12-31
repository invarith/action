"""The rulesets in .github/rulesets protect what they say they do."""

import json
from pathlib import Path
from typing import Any

RULESETS = Path(__file__).resolve().parent.parent / ".github" / "rulesets"


def ruleset(name: str) -> dict[str, Any]:
    return json.loads((RULESETS / name).read_text(encoding="utf-8"))


def test_the_release_tags_can_t_be_moved_or_deleted() -> None:
    """Customers pin the action to a release tag, so no one can update or delete
    one, not even with the key that creates each new tag: the ruleset that lets it
    is another, since a ruleset's bypass covers all its rules."""
    tags = ruleset("action-tags.json")
    assert tags["target"] == "tag"
    assert tags["enforcement"] == "active"
    assert tags["bypass_actors"] == []
    assert tags["conditions"]["ref_name"]["include"] == ["refs/tags/v*"]
    assert tags["conditions"]["ref_name"]["exclude"] == []
    kinds = {rule["type"] for rule in tags["rules"]}
    assert kinds == {"update", "deletion"}


def test_only_a_deploy_key_creates_a_release_tag() -> None:
    """The release workflow's key is the repository's one deploy key. The workflow's
    own token can't do instead: every workflow has it, one on a branch included."""
    creation = ruleset("action-tag-creation.json")
    assert creation["target"] == "tag"
    assert creation["enforcement"] == "active"
    assert creation["bypass_actors"] == [
        {"actor_id": None, "actor_type": "DeployKey", "bypass_mode": "always"}
    ]
    tags = ruleset("action-tags.json")
    assert creation["conditions"] == tags["conditions"]
    assert creation["name"] != tags["name"]
    assert creation["rules"] == [{"type": "creation"}]


def test_no_branch_is_named_as_a_release() -> None:
    """A workflow's `uses:` takes a branch's name as it takes a tag's, so a branch
    named as a version that isn't released yet would run in its place."""
    branches = ruleset("action-release-branches.json")
    assert branches["target"] == "branch"
    assert branches["enforcement"] == "active"
    assert branches["bypass_actors"] == []
    assert branches["conditions"]["ref_name"]["include"] == ["refs/heads/v[0-9]*"]
    assert branches["conditions"]["ref_name"]["exclude"] == []
    assert branches["rules"] == [{"type": "creation"}]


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
