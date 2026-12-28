"""action.yml's inputs."""

import re
from pathlib import Path

ACTION = Path(__file__).resolve().parents[1] / "action.yml"


def test_the_server_defaults_to_invarith_s_own_name() -> None:
    """The step talks to invarith's server at its own name, api.invarith.ai, which
    invarith/backend serves through a load balancer (its decision D209), not at
    the Cloud Run address it has besides."""
    server = re.search(
        r"\n  server:\n(?:    .*\n|      .*\n)*?    default: (\S+)\n",
        ACTION.read_text(),
    )
    assert server is not None
    assert server.group(1) == "https://api.invarith.ai"
